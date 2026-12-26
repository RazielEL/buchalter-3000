"""BUCHALTER 3000 - zdjęcie, notatka, folder. Bez bazy danych: prawdą są pliki na dysku.

DATA_DIR/wpisy/<folder>/<podfolder>/2026-12-26 2142 Chleb [a1b2c3d4]/{01.jpg, notatka.md}
DATA_DIR/kosz/<wpis>/
DATA_DIR/haslo.txt - wspólne hasło; wpisane zwykłym tekstem apka sama zamienia na hash
DATA_DIR/ustawienia.json - przełączniki (domyślnie wszystko wyłączone)
"""
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file, send_from_directory, session
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener
from werkzeug.security import check_password_hash, generate_password_hash

register_heif_opener()

NOTE = "notatka.md"
OCR = ".ocr.json"  # tekst odczytany ze zdjęć {plik: tekst}; tylko do szukania
ORIGIN = ".folder"  # w koszu: skąd pochodzi wpis
ENTRY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{4}) ?(.*)\[([0-9a-f]{8})\]$")
PHOTO_RE = re.compile(r"^\d{2,}\.(jpg|png|webp|gif|heic)$")
FORMATS = {"JPEG": "jpg", "MPO": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif", "HEIF": "heic"}
SIZES = {"mini": 480, "duze": 2200}
MIN_PASSWORD = 4
OPEN_API = {"/api/sesja", "/api/logowanie"}


def fold(text):
    """Do szukania: bez wielkości liter i polskich znaków (ł nie rozkłada się w Unicode)."""
    text = unicodedata.normalize("NFKD", text.casefold().replace("ł", "l"))
    return "".join(c for c in text if not unicodedata.combining(c))


MONTHS = {fold(name): i for i, names in enumerate((
    "styczeń stycznia styczniu january enero січень січня січні",
    "luty lutego lutym february febrero лютий лютого лютому",
    "marzec marca marcu march marzo березень березня березні",
    "kwiecień kwietnia kwietniu april abril квітень квітня квітні",
    "maj maja maju may mayo травень травня травні",
    "czerwiec czerwca czerwcu june junio червень червня червні",
    "lipiec lipca lipcu july julio липень липня липні",
    "sierpień sierpnia sierpniu august agosto серпень серпня серпні",
    "wrzesień września wrześniu september septiembre вересень вересня вересні",
    "październik października październiku october octubre жовтень жовтня жовтні",
    "listopad listopada listopadzie november noviembre листопад листопада листопаді",
    "grudzień grudnia grudniu december diciembre грудень грудня грудні"), 1) for name in names.split()}
ANY_MONTH = "(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + ")"
DAY_MONTH_RE = re.compile(rf"\b(\d{{1,2}})\s+(?:de\s+)?{ANY_MONTH}\b")
MONTH_DAY_RE = re.compile(r"\b(january|february|march|april|may|june|july|august|september|october|november|december)"
                          r"\s+(\d{1,2})\b,?")
MONTH_DE_RE = re.compile(rf"\b{ANY_MONTH}\s+de\s+(?=\d{{4}}\b)")  # "diciembre de 2026"
TODAY = {fold(w) for w in ("dziś", "dzisiaj", "today", "hoy", "сьогодні")}
YESTERDAY = {fold(w) for w in ("wczoraj", "yesterday", "ayer", "вчора")}


def date_test(word):
    """Słowo wyglądające na datę -> funkcja sprawdzająca "RRRR-MM-DD"; inaczej None."""
    if word in TODAY or word in YESTERDAY:
        day = (date.today() - timedelta(days=word in YESTERDAY)).isoformat()
        return lambda d: d == day
    if word in MONTHS:
        return lambda d: int(d[5:7]) == MONTHS[word]
    if re.fullmatch(r"(19|20)\d\d(-\d\d){0,2}", word):
        return lambda d: d.startswith(word)
    m = re.fullmatch(r"(\d{1,2})([./])(\d{1,2})(?:[./](\d{4}))?\.?", word)
    if m:
        a, b = int(m[1]), int(m[3])
        pairs = [(a, b)] + ([(b, a)] if m[2] == "/" else [])  # 12/26 to zapis amerykański
        ends = {f"{month:02d}-{day:02d}" for day, month in pairs if 1 <= day <= 31 and 1 <= month <= 12}
        if ends:
            return lambda d: d[5:] in ends and m[4] in (None, d[:4])
    m = re.fullmatch(r"(\d{1,2})[./]((?:19|20)\d\d)", word)
    if m and 1 <= int(m[1]) <= 12:
        return lambda d: d.startswith(f"{m[2]}-{int(m[1]):02d}")
    return None


def parse_query(text):
    """Lista (słowo, test daty). "26 grudnia" to jedna data, a nie liczba i miesiąc."""
    text = MONTH_DE_RE.sub(r"\1 ", fold(text))
    text = DAY_MONTH_RE.sub(lambda m: f"{m[1]}.{MONTHS[m[2]]}", text)
    text = MONTH_DAY_RE.sub(lambda m: f"{m[2]}.{MONTHS[m[1]]}", text)
    return [(w, date_test(w)) for w in text.split()]


def matches(terms, text, day, seen=""):
    """seen: tekst ze zdjęcia. Pełen śmieci, więc krótkie słowa (poza liczbami) go nie przeszukują."""
    text, seen = fold(text), fold(seen)
    return all(w in text or (test and test(day)) or (w in seen and (len(w) > 2 or w.isdigit()))
               for w, test in terms)


def tesseract(path):
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("L")
        im.thumbnail((2500, 2500))
        png = io.BytesIO()
        im.save(png, "PNG", compress_level=1)
    run = subprocess.run(["nice", "tesseract", "-", "-", "-l", "pol+eng"], input=png.getvalue(), timeout=120,
                         capture_output=True, check=True, env={**os.environ, "OMP_THREAD_LIMIT": "2"})
    lines = (" ".join(line.split()) for line in run.stdout.decode("utf-8", "replace").splitlines())
    return "\n".join(line for line in lines if line)


def taken_at(path):
    """Kiedy zrobiono zdjęcie (EXIF), a gdy nie wiadomo: teraz."""
    now = datetime.now()
    try:
        with Image.open(path) as im:
            when = datetime.strptime(im.getexif().get_ifd(0x8769)[0x9003], "%Y:%m:%d %H:%M:%S")
        if datetime(1990, 1, 1) < when < now + timedelta(days=1):
            return when
    except Exception:
        pass
    return now


def title_of(text):
    for line in text.splitlines():
        line = line.strip().lstrip("#").strip()
        if line:
            return line[:120]
    return ""


def safe_name(text, limit=60):
    text = re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|\[\]]', " ", text)
    return re.sub(r"\s+", " ", text)[:limit].strip(" .")


def create_app(data_dir=None, cache_dir=None, reader=None):
    reader = reader or (tesseract if shutil.which("tesseract") else None)
    data = Path(data_dir or os.environ.get("DATA_DIR", "data")).resolve()
    cache = Path(cache_dir or os.environ.get("CACHE_DIR", "cache")).resolve()
    root, trash, tmp = data / "wpisy", data / "kosz", data / ".tmp"
    for d in (root, trash, tmp, cache):
        d.mkdir(parents=True, exist_ok=True)
    lock = threading.RLock()
    notes = {}  # ścieżka -> (mtime_ns, rozmiar, tekst)

    app = Flask(__name__, static_folder="static", static_url_path="/static")
    app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024
    app.json.ensure_ascii = False
    password_file, key_file = data / "haslo.txt", data / ".klucz-sesji"
    failures = []  # czasy ostatnich błędnych haseł
    settings_file, wake = data / "ustawienia.json", threading.Event()

    def write_secret(path, text):
        part = tmp / secrets.token_hex(8)
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            f.write(text + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(part, path)

    if not key_file.is_file():
        write_secret(key_file, secrets.token_hex(32))
    app.config.update(  # osobna nazwa: ciasteczka są wspólne dla wszystkich portów serwera
        SECRET_KEY=key_file.read_text("utf-8").strip(), SESSION_COOKIE_NAME="buchalter",
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
        PERMANENT_SESSION_LIFETIME=timedelta(days=365))

    def password_hash():
        """Aktualny hash albo "" bez hasła. Zwykły tekst w pliku od razu zamienia na hash."""
        with lock:
            try:
                value = password_file.read_text("utf-8-sig").strip()
            except FileNotFoundError:
                return ""
            if value and not re.fullmatch(r"scrypt:\d+:\d+:\d+\$[^$]+\$[0-9a-f]+", value):
                value = generate_password_hash(value)
                write_secret(password_file, value)
            return value

    def stamp(hashed):  # zmiana hasła wylogowuje wszystkie urządzenia
        return hashlib.sha256(hashed.encode()).hexdigest()

    def log_in(hashed):
        session.permanent = True
        session["h"] = stamp(hashed)

    def logged_in(hashed):
        return not hashed or secrets.compare_digest(session.get("h", ""), stamp(hashed))

    def verify(hashed, password):
        now = time.monotonic()
        with lock:
            failures[:] = [t for t in failures if now - t < 60]
            if len(failures) >= 10:
                fail(429, "Za dużo prób. Odczekaj minutę.")
            failures.append(now)
        if not check_password_hash(hashed, str(password or "").strip()):
            fail(403, "Złe hasło.")
        with lock:
            failures.clear()

    def fail(code, message, arg=""):
        response = jsonify(blad=message.format(arg), szablon=message, arg=arg)  # szablon tłumaczy przeglądarka
        response.status_code = code
        abort(response)

    # ---- dysk ----
    def read_note(entry):
        path = entry / NOTE
        try:
            st = path.stat()
        except FileNotFoundError:
            return ""
        hit = notes.get(str(path))
        if hit and hit[:2] == (st.st_mtime_ns, st.st_size):
            return hit[2]
        text = path.read_text(encoding="utf-8", errors="replace")
        notes[str(path)] = (st.st_mtime_ns, st.st_size, text)
        return text

    def read_ocr(entry):
        path = entry / OCR
        try:
            st = path.stat()
            hit = notes.get(str(path))
            if not hit or hit[:2] != (st.st_mtime_ns, st.st_size):
                hit = notes[str(path)] = (st.st_mtime_ns, st.st_size, dict(json.loads(path.read_text("utf-8"))))
            return hit[2]
        except (FileNotFoundError, ValueError, TypeError):
            return {}

    def ocr_on():
        try:
            return bool(reader) and json.loads(settings_file.read_text("utf-8")).get("ocr") is True
        except (FileNotFoundError, ValueError, AttributeError):
            return False

    def ocr_missing():
        with lock:
            return [(p, n) for p, _ in scan()[1] for n in photos(p) if n not in read_ocr(p)]

    def ocr_loop():
        """Jedno zdjęcie naraz, w tle. Wyłączenie działa od następnego zdjęcia."""
        while True:
            wake.wait()
            wake.clear()
            try:
                while ocr_on() and (todo := ocr_missing()):
                    entry, name = todo[0]
                    entry_id = ENTRY_RE.match(entry.name)[4]
                    work = tmp / f"ocr-{entry_id}"
                    try:
                        with lock:  # kopia, bo w trakcie wpis może zmienić nazwę albo folder
                            shutil.copyfile(entry / name, work)
                        text = str(reader(work))
                    except FileNotFoundError:
                        continue
                    except Exception as error:  # zapisujemy pusty wynik, żeby nie próbować w kółko
                        app.logger.warning("OCR %s/%s: %s", entry_id, name, error)
                        text = ""
                    finally:
                        work.unlink(missing_ok=True)
                    with lock:
                        for path, _ in scan()[1]:
                            if path.name.endswith(f"[{entry_id}]"):
                                part = path / ".ocr.tmp"
                                part.write_text(json.dumps({**read_ocr(path), name: text}, ensure_ascii=False), "utf-8")
                                os.replace(part, path / OCR)
            except Exception:
                app.logger.exception("OCR przerwany, ponowię za minutę")
                time.sleep(60)
                wake.set()

    def write_note(entry, text):
        part = entry / ".notatka.tmp"
        with part.open("w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(part, entry / NOTE)

    def scan():
        """Zwraca (foldery, wpisy); wpis = (ścieżka, folder)."""
        folders, entries = [], []

        def walk(directory, rel):
            for item in sorted(os.scandir(directory), key=lambda e: fold(e.name)):
                if not item.is_dir(follow_symlinks=False) or item.name.startswith("."):
                    continue
                if ENTRY_RE.match(item.name):
                    entries.append((Path(item.path), rel))
                else:
                    path = f"{rel}/{item.name}" if rel else item.name
                    folders.append(path)
                    walk(item.path, path)

        walk(root, "")
        return folders, entries

    def scan_trash():
        out = []
        for path in trash.iterdir():
            if path.is_dir() and ENTRY_RE.match(path.name):
                origin = path / ORIGIN
                out.append((path, origin.read_text("utf-8") if origin.is_file() else ""))
        return out

    def find(entry_id, in_trash=False):
        for path, folder in scan_trash() if in_trash else scan()[1]:
            if path.name.endswith(f"[{entry_id}]"):
                return path, folder
        fail(404, "Nie ma takiego wpisu.")

    def photos(entry):
        return sorted(p.name for p in entry.iterdir() if PHOTO_RE.match(p.name))

    def describe(entry, folder, full=False):
        day, hour, _, entry_id = ENTRY_RE.match(entry.name).groups()
        text = read_note(entry)
        title = title_of(text)
        rest = " ".join(text.split())
        out = {
            "id": entry_id, "folder": folder, "tytul": title, "zdjecia": photos(entry),
            "data": f"{day} {hour[:2]}:{hour[2:]}", "do_opisania": not text.strip(),
            "skrot": rest.lstrip("# ").removeprefix(title).strip()[:180],
        }
        if full:
            out["tekst"] = text
        return out

    def folder_path(value, must_exist=True):
        parts = [p for p in str(value or "").split("/") if p]
        for part in parts:
            if part != safe_name(part, 80) or part.startswith(".") or ENTRY_RE.match(part):
                fail(400, "Ta nazwa folderu ma niedozwolone znaki.")
        path = root.joinpath(*parts)
        if must_exist and not path.is_dir():
            fail(404, "Nie ma takiego folderu.")
        return path

    def add_photos(entry, files):
        start = max([int(n.split(".")[0]) for n in photos(entry)] or [0])
        added = []
        try:
            for i, file in enumerate(files, start + 1):
                part = tmp / secrets.token_hex(8)
                added.append(part)
                file.save(part)
                try:
                    with Image.open(part) as im:
                        ext = FORMATS.get(im.format)
                        im.load()
                except Exception:
                    ext = None
                if not ext:
                    fail(400, "To nie jest obsługiwane zdjęcie: {0}", file.filename)
                target = entry / f"{i:02d}.{ext}"
                os.replace(part, target)
                added[-1] = target
        except BaseException:
            for path in added:
                path.unlink(missing_ok=True)
            raise

    # ---- API ----
    @app.before_request
    def guard():
        # Obca strona nie wyśle tego nagłówka bez zgody CORS, której nie dajemy.
        if request.method not in ("GET", "HEAD") and request.headers.get("X-Buchalter") != "1":
            fail(403, "Brak nagłówka X-Buchalter.")
        if request.path.startswith("/api/") and request.path not in OPEN_API and not logged_in(password_hash()):
            fail(401, "Podaj hasło.")

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data: blob:"
        if "Cache-Control" not in response.headers or request.path.startswith("/api/lista"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.errorhandler(413)
    def too_big(_):
        text = "Za duży plik (limit 300 MB na raz)."
        return jsonify(blad=text, szablon=text, arg=""), 413

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.get("/zdrowie")
    def health():
        return "ok"

    @app.get("/api/sesja")
    def session_state():
        hashed = password_hash()
        return jsonify(haslo=bool(hashed), zalogowany=logged_in(hashed))

    @app.post("/api/logowanie")
    def login():
        hashed = password_hash()
        if hashed:
            verify(hashed, request.get_json().get("haslo"))
            log_in(hashed)
        return jsonify(ok=True)

    @app.post("/api/wyloguj")
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.put("/api/haslo")
    def change_password():
        body = request.get_json()
        new = str(body.get("nowe") or "").strip()
        if len(new) < MIN_PASSWORD:
            fail(400, "Za krótkie hasło. Minimum znaków: {0}.", MIN_PASSWORD)
        hashed = password_hash()
        if hashed:
            verify(hashed, body.get("obecne"))
        fresh = generate_password_hash(new)
        with lock:
            if password_hash() != hashed:
                fail(409, "Hasło właśnie zmieniono gdzie indziej.")
            write_secret(password_file, fresh)
        log_in(fresh)
        return jsonify(ok=True)

    @app.get("/api/ustawienia")
    def get_settings():
        with lock:
            total = sum(len(photos(p)) for p, _ in scan()[1])
        return jsonify(ocr=ocr_on(), ocr_dostepny=bool(reader), zdjecia=total, odczytane=total - len(ocr_missing()))

    @app.put("/api/ustawienia")
    def put_settings():
        value = request.get_json().get("ocr")
        if not isinstance(value, bool):
            fail(400, "Nieprawidłowe ustawienie.")
        if value and not reader:
            fail(400, "Na tym serwerze nie ma programu tesseract.")
        with lock:
            write_secret(settings_file, json.dumps({"ocr": value}))
        wake.set()
        return get_settings()

    @app.get("/api/lista")
    def listing():
        view, folder = request.args.get("widok", "wszystkie"), request.args.get("folder", "")
        terms = parse_query(request.args.get("q", ""))
        seen = ocr_on() and terms

        def load(path, where):
            return describe(path, where), read_note(path), "\n".join(read_ocr(path).values()) if seen else ""

        with lock:
            folders, raw = scan()
            entries = [load(p, f) for p, f in raw]
            binned = [load(p, f) for p, f in scan_trash()]
        counts = dict.fromkeys(folders, 0)
        for e, _, _ in entries:
            parts = e["folder"].split("/") if e["folder"] else []
            for i in range(len(parts)):
                counts["/".join(parts[: i + 1])] += 1
        chosen = binned if view == "kosz" else entries
        if terms:  # szukanie obejmuje wszystkie foldery
            found = []
            for e, text, photo_text in chosen:
                text, day = text + "\n" + e["folder"], e["data"][:10]
                if matches(terms, text, day, photo_text):
                    if not matches(terms, text, day):  # pokaż linijkę ze zdjęcia, która trafiła
                        words = [w for w, _ in terms if w not in fold(text)]
                        e["na_zdjeciu"] = max(photo_text.splitlines(), key=lambda x: sum(w in fold(x) for w in words))[:140]
                    found.append((e, text, photo_text))
            chosen = found
        elif view == "opisac":
            chosen = [x for x in chosen if x[0]["do_opisania"]]
        elif view == "folder":
            chosen = [x for x in chosen if x[0]["folder"] == folder or x[0]["folder"].startswith(folder + "/")]
        result = sorted((e for e, _, _ in chosen), key=lambda e: (e["data"], e["id"]), reverse=True)
        if terms:  # najpierw tytuł, potem notatka, na końcu tekst ze zdjęcia
            result.sort(key=lambda e: 2 if "na_zdjeciu" in e else not matches(terms, e["tytul"], e["data"][:10]))
        return jsonify(
            wpisy=result, foldery=[{"sciezka": k, "ile": v} for k, v in counts.items()],
            wszystkie=len(entries), opisac=sum(e["do_opisania"] for e, _, _ in entries), kosz=len(binned))

    @app.post("/api/wpisy")
    def create():
        files = request.files.getlist("zdjecia")
        if not files:
            fail(400, "Brak zdjęcia.")
        entry_id = secrets.token_hex(4)
        stage = tmp / entry_id
        stage.mkdir()
        try:
            add_photos(stage, files)
            when = taken_at(stage / photos(stage)[0])
            with lock:
                parent = folder_path(request.form.get("folder"))
                entry = parent / f"{when:%Y-%m-%d %H%M} [{entry_id}]"
                os.rename(stage, entry)
                wake.set()
                folder = "" if parent == root else parent.relative_to(root).as_posix()
                return jsonify(describe(entry, folder, True)), 201
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    @app.get("/api/wpisy/<entry_id>")
    def get_entry(entry_id):
        with lock:
            return jsonify(describe(*find(entry_id, "kosz" in request.args), True))

    @app.post("/api/wpisy/<entry_id>/zdjecia")
    def more_photos(entry_id):
        files = request.files.getlist("zdjecia")
        with lock:
            entry, folder = find(entry_id)
            add_photos(entry, files)
            wake.set()
            return jsonify(describe(entry, folder, True))

    @app.put("/api/wpisy/<entry_id>")
    def update(entry_id):
        body = request.get_json()
        with lock:
            entry, folder = find(entry_id)
            parent = entry.parent
            day, hour, _, _ = ENTRY_RE.match(entry.name).groups()
            if "data" in body:
                try:
                    day = datetime.strptime(str(body["data"]), "%Y-%m-%d").strftime("%Y-%m-%d")
                    if not 1900 <= int(day[:4]) <= 2100:
                        raise ValueError
                except ValueError:
                    fail(400, "Nieprawidłowa data.")
            if "tekst" in body:
                text = str(body["tekst"]).replace("\r\n", "\n")
                current = read_note(entry).replace("\r\n", "\n")
                if body.get("baza") != current and text != current:
                    fail(409, "Notatka zmieniła się w innym oknie.")
                write_note(entry, text)
            if "folder" in body:
                parent = folder_path(body["folder"])
            name = safe_name(title_of(read_note(entry)))
            target = parent / f"{day} {hour} {name + ' ' if name else ''}[{entry_id}]"
            if target != entry:
                notes.pop(str(entry / NOTE), None)
                os.rename(entry, target)
            folder = "" if parent == root else parent.relative_to(root).as_posix()
            return jsonify(describe(target, folder, True))

    @app.delete("/api/wpisy/<entry_id>")
    def delete(entry_id):
        with lock:
            if "na_zawsze" in request.args:
                entry, _ = find(entry_id, True)
                shutil.rmtree(entry)
                shutil.rmtree(cache / entry_id, ignore_errors=True)
            else:
                entry, folder = find(entry_id)
                (entry / ORIGIN).write_text(folder, "utf-8")
                os.rename(entry, trash / entry.name)
        return jsonify(ok=True)

    @app.post("/api/wpisy/<entry_id>/przywroc")
    def restore(entry_id):
        with lock:
            entry, folder = find(entry_id, True)
            parent = folder_path(folder, must_exist=False)
            parent.mkdir(parents=True, exist_ok=True)
            os.rename(entry, parent / entry.name)
            (parent / entry.name / ORIGIN).unlink(missing_ok=True)
            wake.set()
        return jsonify(ok=True)

    @app.get("/api/wpisy/<entry_id>/zdjecia/<name>")
    def photo(entry_id, name):
        size = request.args.get("r", "duze")
        if not PHOTO_RE.match(name):
            fail(404, "Nie ma takiego zdjęcia.")
        with lock:
            entry, _ = find(entry_id, "kosz" in request.args)
        source = entry / name
        if not source.is_file():
            fail(404, "Nie ma takiego zdjęcia.")
        if size not in SIZES:
            return send_file(source, as_attachment=True, download_name=f"{entry_id}-{name}")
        ready = cache / entry_id / f"{name}.{size}.jpg"
        if not ready.is_file():
            ready.parent.mkdir(exist_ok=True)
            part = ready.with_name(f".{secrets.token_hex(6)}")
            with Image.open(source) as im:
                im.draft("RGB", (SIZES[size], SIZES[size]))
                im = ImageOps.exif_transpose(im)
                im.thumbnail((SIZES[size], SIZES[size]))
                if im.mode != "RGB":
                    rgba = im.convert("RGBA")
                    im = Image.new("RGB", rgba.size, "white")
                    im.paste(rgba, mask=rgba.getchannel("A"))
                im.save(part, "JPEG", quality=85)
            os.replace(part, ready)
        response = send_file(ready, mimetype="image/jpeg")
        response.headers["Cache-Control"] = "private, max-age=31536000, immutable"
        return response

    @app.post("/api/foldery")
    def make_folder():
        with lock:
            path = folder_path(request.get_json().get("sciezka"), must_exist=False)
            if path == root:
                fail(400, "Podaj nazwę folderu.")
            if path.exists():
                fail(409, "Taki folder już jest.")
            path.mkdir(parents=True)
        return jsonify(ok=True), 201

    @app.put("/api/foldery")
    def rename_folder():
        body = request.get_json()
        with lock:
            old, new = folder_path(body.get("sciezka")), folder_path(body.get("nowa"), must_exist=False)
            if root in (old, new) or old in new.parents:
                fail(400, "Nieprawidłowa nazwa folderu.")
            if new.exists():
                fail(409, "Taki folder już jest.")
            new.parent.mkdir(parents=True, exist_ok=True)
            os.rename(old, new)
        return jsonify(ok=True)

    @app.delete("/api/foldery")
    def delete_folder():
        with lock:
            path = folder_path(request.args.get("sciezka"))
            if path == root:
                fail(400, "Podaj folder.")
            if any(files for _, _, files in os.walk(path)) or any(path in p.parents for p, _ in scan()[1]):
                fail(409, "Folder nie jest pusty. Najpierw przenieś z niego wpisy.")
            for directory, _, _ in os.walk(path, topdown=False):
                os.rmdir(directory)
        return jsonify(ok=True)

    if reader:
        wake.set()
        threading.Thread(target=ocr_loop, daemon=True).start()
    return app


if __name__ == "__main__":
    from waitress import serve
    serve(create_app(), host="0.0.0.0", port=int(os.environ.get("PORT", 3000)), threads=8,
          max_request_body_size=310 * 1024 * 1024)
