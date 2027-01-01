"""BUCHALTER 3000 - zdjęcie, notatka, folder. Bez bazy danych: prawdą są pliki na dysku.

DATA_DIR/wpisy/<folder>/<podfolder>/2026-12-26 2142 Chleb [a1b2c3d4]/{01.jpg, notatka.md}
DATA_DIR/kosz/<wpis>/
DATA_DIR/haslo.txt - wspólne hasło; wpisane zwykłym tekstem apka sama zamienia na hash
DATA_DIR/ustawienia.json - przełączniki (domyślnie wszystko wyłączone)
DATA_DIR/osoby.json - domownicy do podpisywania wpisów (to nie są konta)
DATA_DIR/jezyki-ocr/*.traineddata - dodatkowe języki OCR, pobrane w Ustawieniach albo wrzucone ręcznie
"""
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import unicodedata
import urllib.request
import zipfile
import zlib
from array import array
from datetime import date, datetime, timedelta
from pathlib import Path

import openpyxl
import pypdfium2 as pdfium
import xlrd
from flask import Flask, abort, jsonify, request, send_file, send_from_directory, session
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener
from werkzeug.security import check_password_hash, generate_password_hash

register_heif_opener()

NOTE = "notatka.md"
OCR = ".ocr.json"  # {plik: {"tekst": ..., "jezyki": "pol+eng"}}; tylko do szukania
OCR_BUILTIN = {"pol": "pl", "eng": "en"}
OCR_URL = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/{}.traineddata"
OCR_EXTRA = {  # kod Tesseracta: (kod języka, rozmiar, sha256)
    "spa": ("es", 2294433, "6f2e04d02774a18f01bed44b1111f2cd7f3ba7ac9dc4373cd3f898a40ea6b464"),
    "ukr": ("uk", 3825102, "d59e53e2bded32f4445f124b4b00240fcac7e8044c003ab822ccb94f0b3db59b"),
    "deu": ("de", 1525436, "19d219bbb6672c869d20a9636c6816a81eb9a71796cb93ebe0cb1530e2cdb22d"),
    "fra": ("fr", 1130365, "ced037562e8c80c13122dece28dd477d399af80911a28791a66a63ac1e3445ca"),
    "ita": ("it", 2701314, "b8f89e1e785118dac4d51ae042c029a64edb5c3ee42ef73027a6d412748d8827"),
    "por": ("pt", 1982756, "c4932b937207a9514b7514d518b931a99938c02a28a5a5a553f8599ed58b7deb"),
    "nld": ("nl", 6050296, "ced0e5e046a84c908a6aa7accbef9a232c4a5d9a8276691b81c6ee64d02963f6"),
    "ces": ("cs", 3795684, "934bcaf97ef3348413263331131c9fa7f55f30db333c711929c124fb635f7e1b"),
    "slk": ("sk", 4427661, "fbcc400a9c74c6a13d922fcb1211b655d1b165387b675ed75cd2dbd756b974a5"),
    "lit": ("lt", 3154896, "1e383df5b055583bc01cb5764ecdf74c540753f2cb3f8205e7105361da4bc989"),
    "ron": ("ro", 2376323, "9adfde6b51ba4b97efd10ea37c3070fd3fc2bad7815e81f5c3c198cd96216cc9"),
    "hun": ("hu", 5296273, "35067e7cfe102dcdc953f9a758fdfaa6296b17a1ee6d874ee780fa306430b9fb"),
    "swe": ("sv", 4167034, "f7304988d41f833efebcc2d529df54b1903ecebbc3da1faabd19a0fddd4fe586"),
    "tur": ("tr", 4550554, "7393381111e1152420fc4092cb44eef4237580d21b92bf30d7d221aad192c6b7"),
    "vie": ("vi", 531275, "79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1"),
    "rus": ("ru", 3861738, "e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225"),
}
NAMES = ".nazwy.json"  # {plik: oryginalna nazwa bez rozszerzenia}; tylko dokumenty, bo nazwy zdjęć nic nie mówią
TURNS = ".obrot.json"  # {plik: 90|180|270}; oryginał zostaje nietknięty
AUTHOR = ".autor"  # id osoby z osoby.json
ARCHIVE = ".archiwum"  # pusty znacznik: wpis widać tylko w Archiwum i w szukaniu; folder zostaje bez zmian
DISMISSED = ".nie-duplikaty.json"  # [[sha256, sha256], ...]: pary plików, które mają zostać
ORIGIN = ".folder"  # w koszu: skąd pochodzi wpis
ENTRY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{4}) ?(.*)\[([0-9a-f]{8})\]$")
PHOTO_RE = re.compile(r"^\d{2,}\.(jpg|png|webp|gif|heic|pdf|txt|xls|xlsx|xlsm|zip)$")
EXCEL = (".xls", ".xlsx", ".xlsm")
LISTED = (*EXCEL, ".zip")  # w podglądzie wyciąg z zawartości, a oryginał tylko do pobrania
TEXTUAL = (".txt", *LISTED)  # pokazywane jako tekst: bez obrazka, obracania i OCR
FORMATS = {"JPEG": "jpg", "MPO": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif", "HEIF": "heic"}
SIZES = {"mini": 480, "duze": 2200}
PDF_PAGES = 100  # tyle stron podglądu; oryginał zostaje cały
TXT_LIMIT = 1024 * 1024
SHEET_ROWS, SHEET_COLS = 5000, 50  # tyle z każdego arkusza czytamy do szukania
SHEET_PREVIEW = 200  # tyle wierszy podglądu; oryginał zostaje cały
SHEET_LIMIT = 100 * 1024 * 1024  # większych po rozpakowaniu nie czytamy, tylko przechowujemy
ZIP_NAMES, ZIP_PREVIEW = 5000, 200  # tyle nazw z ZIP-a do szukania i w podglądzie
PDF_LOCK = threading.Lock()  # pdfium nie działa w wielu wątkach naraz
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


FULL_DATE_RE = re.compile(r"\b(?:((?:19|20)\d\d)[-./](\d\d)[-./](\d\d)|(\d\d)[-./](\d\d)[-./]((?:19|20)\d\d))\b")


def signature(text):
    """Skrót treści do porównań: (słowa, liczby, daty) jako posortowane sumy, ok. 0,5 KB na dokument."""
    text = fold(text)
    dates = {f"{y or y2}-{m or m2}-{d or d2}" for y, m, d, d2, m2, y2 in FULL_DATE_RE.findall(text)}
    numbers = {re.sub(r"\D", ".", n) for n in re.findall(r"\d+(?:[.,:/-]\d+)*", text)}
    return tuple(array("I", sorted({zlib.crc32(x.encode()) for x in part}))
                 for part in (re.findall(r"[^\W\d_]{3,}", text), numbers, dates))


def overlap(a, b):
    return len(a & b) / (len(a | b) or 1)


def alike(a, b):
    """Czy dwie sygnatury (jako zbiory) to ten sam dokument. OCR myli litery, więc słowa mogą się trochę różnić.
    Liczby prawie nie: paragony z jednego sklepu różnią się tylko nimi."""
    (words, numbers, dates), (words2, numbers2, dates2) = a, b
    if min(len(words) + len(numbers), len(words2) + len(numbers2)) < 10:
        return False  # za mało tekstu, żeby zgadywać
    if dates - dates2 and dates2 - dates:
        return False  # np. rachunki z dwóch miesięcy
    if not numbers and not numbers2:
        return overlap(words, words2) >= .8
    small, big = sorted((len(numbers), len(numbers2)))
    return small >= .8 * big and overlap(numbers, numbers2) >= .8 and overlap(words, words2) >= .6


def download(code):
    """Pobiera model języka z repo Tesseracta i sprawdza jego sumę kontrolną."""
    _, size, digest = OCR_EXTRA[code]
    with urllib.request.urlopen(OCR_URL.format(code), timeout=30) as response:
        body = response.read(size + 1)
    if hashlib.sha256(body).hexdigest() != digest:
        raise ValueError("zła suma kontrolna")
    return body


def pdf_pages(path):
    with PDF_LOCK, pdfium.PdfDocument(path) as pdf:
        return len(pdf)


def pdf_image(path, page, size):
    with PDF_LOCK, pdfium.PdfDocument(path) as pdf:
        sheet = pdf[page - 1]
        return sheet.render(scale=size / max(sheet.get_size())).to_pil()


def pdf_text(path, read_image):
    """Tekst zapisany w PDF-ie, a dla stron będących skanem: OCR obrazu strony (bez read_image: pomijane)."""
    out = []
    for page in range(1, min(pdf_pages(path), PDF_PAGES) + 1):
        with PDF_LOCK, pdfium.PdfDocument(path) as pdf:
            text = pdf[page - 1].get_textpage().get_text_bounded()
        if read_image and len(text.strip()) < 20:
            scan = path.with_name(path.name + ".png")
            try:
                pdf_image(path, page, 2500).save(scan)
                text = read_image(scan)
            finally:
                scan.unlink(missing_ok=True)
        out.append("\n".join(line.strip() for line in text.splitlines() if line.strip()))
    return "\n".join(out)


def txt_text(path):
    """Treść pliku .txt. Stary Notatnik zapisywał po polsku w cp1250, nowszy w UTF-8 albo UTF-16."""
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16", "replace")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1250", "replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def is_txt(path):
    text = txt_text(path)
    return bool(text.strip()) and not re.search(r"[\x00-\x08\x0e-\x1f]", text)  # znaki sterujące: to plik binarny


def is_excel(path):
    """Stary .xls (i plik z hasłem) to kontener OLE, nowy .xlsx to ZIP z katalogiem xl/."""
    with path.open("rb") as f:
        if f.read(8) == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            return True
    try:
        with zipfile.ZipFile(path) as z:
            return any(n.startswith("xl/") for n in z.namelist())
    except zipfile.BadZipFile:
        return False


def cell_text(value):
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.15g}"  # 1200.0 -> 1200, 0.30000000000000004 -> 0.3
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d" if value.time() == datetime.min.time() else "%Y-%m-%d %H:%M")
    return " ".join(str(value).split())


def excel_rows(path):
    """Kolejne arkusze jako (nazwa, wiersze). Z formuł bierze ostatnio zapisany wynik."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist()) > SHEET_LIMIT:
                raise ValueError("za duży do podglądu")
        with path.open("rb") as f:  # otwarty plik, bo openpyxl nie zna ścieżek bez rozszerzenia
            book = openpyxl.load_workbook(f, read_only=True, data_only=True)
            for sheet in book.worksheets:
                sheet.reset_dimensions()  # niektóre programy zapisują tu błędny rozmiar
                yield sheet.title, sheet.iter_rows(max_row=SHEET_ROWS, max_col=SHEET_COLS, values_only=True)
        return

    def value(book, cell):
        if cell.ctype == xlrd.XL_CELL_DATE:
            try:
                return xlrd.xldate_as_datetime(cell.value, book.datemode)
            except (ValueError, OverflowError):
                return cell.value
        if cell.ctype == xlrd.XL_CELL_BOOLEAN:
            return bool(cell.value)
        if cell.ctype == xlrd.XL_CELL_ERROR:
            return xlrd.error_text_from_code.get(cell.value, "")
        return cell.value

    if path.stat().st_size > SHEET_LIMIT:
        raise ValueError("za duży do podglądu")
    with xlrd.open_workbook(path, on_demand=True, ragged_rows=True, logfile=io.StringIO()) as book:
        for i, name in enumerate(book.sheet_names()):
            sheet = book.sheet_by_index(i)
            yield name, ([value(book, c) for c in sheet.row(r)[:SHEET_COLS]] for r in range(min(sheet.nrows, SHEET_ROWS)))
            book.unload_sheet(i)


def excel_text(path):
    """(arkusze do podglądu, tekst do szukania). Pusto, gdy pliku nie da się przeczytać, np. ma hasło."""
    sheets, text = [], []
    try:
        for name, source in excel_rows(path):
            rows = []
            for row in source:
                row = [cell_text(v) for v in row]
                while row and not row[-1]:
                    row.pop()
                if row:
                    rows.append(row)
            if rows:
                sheets.append({"nazwa": name, "wiersze": rows[:SHEET_PREVIEW], "wiecej": len(rows) > SHEET_PREVIEW})
                text += [name, *("\t".join(row) for row in rows)]
    except Exception:  # biblioteki zgłaszają tu bardzo różne błędy; sam plik i tak przechowujemy
        return [], ""
    return sheets, "\n".join(text)


def zip_list(path):
    """Pliki w ZIP-ie jako (nazwa, rozmiar), bez rozpakowywania. Działa też dla ZIP-a z hasłem."""
    for encoding in ("utf-8", "cp852"):  # macOS nie oznacza UTF-8, a starszy Windows zapisuje polskie nazwy w cp852
        try:
            with zipfile.ZipFile(path, metadata_encoding=encoding) as z:
                return [(i.filename, i.file_size) for i in z.infolist()
                        if not i.is_dir() and not i.filename.startswith("__MACOSX/")]
        except UnicodeDecodeError:
            continue
    return []


def zip_text(path):
    """(spis do podglądu, nazwy do szukania), tak jak excel_text."""
    try:
        files = zip_list(path)
    except Exception:  # uszkodzony już na dysku; plik i tak można pobrać
        files = []
    return ({"pliki": files[:ZIP_PREVIEW], "ile": len(files), "bajty": sum(size for _, size in files)},
            "\n".join(name for name, _ in files[:ZIP_NAMES]))


def is_zip(path):
    try:
        with path.open("rb") as f:
            if f.read(2) != b"PK":
                return False
        zip_list(path)
        return True
    except Exception:
        return False


def file_type(path):
    """Rozszerzenie rozpoznane po zawartości albo None."""
    try:
        with path.open("rb") as f:
            if b"%PDF-" in f.read(1024):
                return "pdf" if pdf_pages(path) else None
        with Image.open(path) as im:
            im.load()
            return FORMATS.get(im.format)
    except Exception:
        return None


def tesseract(path, langs, models):
    """models: katalog na dowiązania, bo Tesseract czyta języki tylko z jednego miejsca."""
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("L")
        im.thumbnail((2500, 2500))
        png = io.BytesIO()
        im.save(png, "PNG", compress_level=1)
    run = subprocess.run(["nice", "tesseract", "-", "-", "--tessdata-dir", str(models), "-l", langs], input=png.getvalue(), timeout=120,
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
    people_file = data / "osoby.json"
    dismissed_file, check = data / DISMISSED, threading.Event()
    digests = {}  # klucz pliku -> sha256
    tables = {}  # klucz pliku -> wynik excel_text albo zip_text
    twins = {"pary": {}}  # (klucz, klucz) -> "plik" | "tresc"; liczone w tle przez twin_loop
    extra_dir, models = data / "jezyki-ocr", cache / "tessdata"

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
    def read_note(entry, name=NOTE):
        path = entry / name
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

    def read_table(path):
        key = file_key(path)
        if key not in tables:
            tables[key] = (zip_text if path.suffix == ".zip" else excel_text)(path)
        return tables[key]

    def read_txt(entry, name):
        path = entry / name
        if name.endswith(LISTED):
            return read_table(path)[1]
        st = path.stat()
        hit = notes.get(str(path))
        if not hit or hit[:2] != (st.st_mtime_ns, st.st_size):
            hit = notes[str(path)] = (st.st_mtime_ns, st.st_size, txt_text(path))
        return hit[2]

    def read_ocr(entry):
        path = entry / OCR
        try:
            st = path.stat()
            hit = notes.get(str(path))
            if not hit or hit[:2] != (st.st_mtime_ns, st.st_size):
                hit = notes[str(path)] = (st.st_mtime_ns, st.st_size, dict({
                    k: v if isinstance(v, dict) else {"tekst": v, "jezyki": "pol+eng"}  # str: format z 1.2
                    for k, v in json.loads(path.read_text("utf-8")).items()}))
            return hit[2]
        except (FileNotFoundError, ValueError, AttributeError):
            return {}

    def ocr_on():
        try:
            return bool(reader) and json.loads(settings_file.read_text("utf-8")).get("ocr") is True
        except (FileNotFoundError, ValueError, AttributeError):
            return False

    def ocr_extra():
        return sorted(p.stem for p in extra_dir.glob("*.traineddata")
                      if re.fullmatch(r"\w+", p.stem) and p.stem not in OCR_BUILTIN)

    def ocr_langs():
        return "+".join([*OCR_BUILTIN, *ocr_extra()])

    def link_models():
        shutil.rmtree(models, ignore_errors=True)
        models.mkdir()
        for source in [*Path("/usr/share/tesseract-ocr").glob("*/tessdata/*.traineddata"), *extra_dir.glob("*.traineddata")]:
            if not (models / source.name).exists():
                (models / source.name).symlink_to(source)

    def ocr_missing():
        """Zdjęcia nieczytane albo czytane przy innym zestawie języków."""
        with lock:
            langs = ocr_langs()
            return [(p, n) for p, _ in scan()[1] for n in photos(p)
                    if not n.endswith(TEXTUAL) and read_ocr(p).get(n, {}).get("jezyki") != langs]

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
                    langs = ocr_langs()
                    try:
                        with lock:  # kopia, bo w trakcie wpis może zmienić nazwę albo folder
                            shutil.copyfile(entry / name, work)
                            turn = read_turns(entry).get(name, 0)
                            link_models()
                        def read_image(path):
                            if not turn:
                                return str(reader(path, langs, models))
                            upright = path.with_name(path.name + ".obrot.png")
                            try:
                                with Image.open(path) as im:
                                    ImageOps.exif_transpose(im).rotate(-turn, expand=True).save(upright)
                                return str(reader(upright, langs, models))
                            finally:
                                upright.unlink(missing_ok=True)

                        text = pdf_text(work, read_image) if name.endswith(".pdf") else read_image(work)
                    except FileNotFoundError:
                        continue
                    except Exception as error:  # zostaje stary wynik (albo pusty), żeby nie próbować w kółko
                        app.logger.warning("OCR %s/%s: %s", entry_id, name, error)
                        text = None
                    finally:
                        work.unlink(missing_ok=True)
                    with lock:
                        for path, _ in scan()[1]:
                            if path.name.endswith(f"[{entry_id}]") and read_turns(path).get(name, 0) == turn:
                                part, known = path / ".ocr.tmp", read_ocr(path)
                                if text is None:
                                    text = known.get(name, {}).get("tekst", "")
                                known = {**known, name: {"tekst": text, "jezyki": langs}}
                                known = {k: v for k, v in known.items() if (path / k).is_file()}  # mogło zostać wydzielone
                                part.write_text(json.dumps(known, ensure_ascii=False), "utf-8")
                                os.replace(part, path / OCR)
                                check.set()
            except Exception:
                app.logger.exception("OCR przerwany, ponowię za minutę")
                time.sleep(60)
                wake.set()

    # ---- duplikaty ----
    def file_key(path):
        """Tożsamość pliku, która przeżywa zmianę nazwy i folderu wpisu."""
        st = path.stat()
        return st.st_ino, st.st_mtime_ns, st.st_size

    def digest(path):
        key = file_key(path)
        if key not in digests:
            with path.open("rb") as f:
                digests[key] = hashlib.file_digest(f, "sha256").hexdigest()
        return digests[key]

    def repeats(added):
        """Które z właśnie dodanych plików już mamy (także w koszu) albo są wybrane dwa razy."""
        sizes, new, out = {p.stat().st_size for p in added}, set(added), {}
        known = [(p, bin_) for bin_, found in ((False, scan()[1]), (True, scan_trash())) for p, _ in found]
        same_size = [(entry / n, bin_) for entry, bin_ in known for n in photos(entry)
                     if entry / n not in new and (entry / n).stat().st_size in sizes]
        for path, bin_ in same_size:
            for i, fresh in enumerate(added):
                if i not in out and fresh.stat().st_size == path.stat().st_size and digest(fresh) == digest(path):
                    day, _, _, entry_id = ENTRY_RE.match(path.parent.name).groups()
                    out[i] = {"pozycja": i, "id": entry_id, "tytul": title_of(read_note(path.parent)), "data": day, "kosz": bin_,
                              "archiwum": archived(path.parent)}
        for i, fresh in enumerate(added):
            if i not in out and any(fresh.stat().st_size == p.stat().st_size and digest(fresh) == digest(p) for p in added[:i]):
                out[i] = {"pozycja": i, "id": None}
        return [out[i] for i in sorted(out)]

    def refuse_repeats(added):
        """Odpowiedź 409, gdy pliki się powtarzają; None, gdy można dodawać."""
        found = repeats(added)
        if found and request.form.get("mimo_to") != "1":
            return jsonify(duplikaty=found), 409
        dismiss([(digest(added[x["pozycja"]]),) * 2 for x in found])  # świadoma kopia nie wraca jako ostrzeżenie
        return None

    def read_dismissed():
        try:
            return {tuple(pair) for pair in json.loads(dismissed_file.read_text("utf-8"))}
        except (FileNotFoundError, ValueError, TypeError):
            return set()

    def dismiss(pairs):
        old = read_dismissed()
        new = old | {tuple(sorted(pair)) for pair in pairs}
        if new != old:
            write_secret(dismissed_file, json.dumps(sorted(new)))

    def find_twins(known, pairs):
        """Porównuje nowe pliki z resztą. known: klucz -> (suma tekstu, sygnatura) z poprzedniego razu."""
        with lock:
            use_ocr, files = ocr_on(), {}
            for entry, _ in scan()[1]:
                seen = read_ocr(entry) if use_ocr else {}
                for name in photos(entry):
                    if name.endswith(".zip"):  # kolejne kopie tego samego mają te same nazwy, więc liczy się tylko identyczny plik
                        files[file_key(entry / name)] = entry / name, ""
                        continue
                    text = read_txt(entry, name) if name.endswith(TEXTUAL) else seen.get(name, {}).get("tekst")
                    files[file_key(entry / name)] = entry / name, text
        now, fresh = {}, set()
        for key, (path, text) in files.items():
            old = known.get(key)
            if text is None and path.suffix == ".pdf":  # bez OCR zostaje tekst zapisany w samym PDF-ie
                if old and old[0] == "pdf":
                    now[key] = old
                    continue
                work = tmp / f"dup-{secrets.token_hex(4)}"
                try:
                    with lock:
                        shutil.copyfile(path, work)
                    text = pdf_text(work, None)
                except FileNotFoundError:
                    raise
                except Exception as error:
                    app.logger.warning("Tekst z PDF %s: %s", path.name, error)
                    text = ""
                finally:
                    work.unlink(missing_ok=True)
                version = "pdf"
            else:
                version = zlib.crc32((text or "").encode())
            if old and old[0] == version:
                now[key] = old
            else:
                now[key] = version, signature(text or "")
                fresh.add(key)
        pairs = {pair: kind for pair, kind in pairs.items() if not fresh & set(pair) and set(pair) <= now.keys()}
        if fresh:
            sizes, sets = {}, {}
            for key in now:
                sizes.setdefault(key[2], []).append(key)
                if len(now[key][1][0]) + len(now[key][1][1]) >= 10:
                    sets[key] = tuple(map(frozenset, now[key][1]))
            for a in fresh:
                for b in sizes[a[2]]:
                    if a != b and not (b in fresh and b < a) and digest(files[a][0]) == digest(files[b][0]):
                        pairs[min(a, b), max(a, b)] = "plik"
                for b in sets if a in sets else ():
                    if a != b and not (b in fresh and b < a) and alike(sets[a], sets[b]):
                        pairs.setdefault((min(a, b), max(a, b)), "tresc")
            for key in {k for pair in pairs for k in pair}:
                digest(files[key][0])  # policzone tutaj, żeby lista nie czekała
        return now, pairs

    def twin_loop():
        known = {}
        while True:
            check.wait()
            check.clear()
            try:
                known, twins["pary"] = find_twins(known, twins["pary"])
            except FileNotFoundError:  # wpis zmienił nazwę w trakcie
                time.sleep(.2)
                check.set()
            except Exception:
                app.logger.exception("Szukanie duplikatów przerwane, ponowię za minutę")
                time.sleep(60)
                check.set()

    def twin_groups(entries):
        """Grupy powtórek: [(rodzaj, [(wpis, folder, plik), ...])], bez odrzuconych i bez plików z kosza."""
        pairs = twins["pary"]
        if not pairs:
            return []
        wanted, where = {k for pair in pairs for k in pair}, {}
        for entry, folder in entries:
            for name in photos(entry):
                key = file_key(entry / name)
                if key in wanted:
                    where[key] = entry, folder, name
        dismissed, group_of = read_dismissed(), {}
        for (a, b), kind in pairs.items():
            if a not in where or b not in where or where[a][0] == where[b][0]:
                continue
            if tuple(sorted((digest(where[a][0] / where[a][2]), digest(where[b][0] / where[b][2])))) in dismissed:
                continue
            left, right = group_of.get(a, ({a}, set())), group_of.get(b, ({b}, set()))
            joined = left[0] | right[0], left[1] | right[1] | {kind}
            for key in joined[0]:
                group_of[key] = joined
        unique = {id(g): g for g in group_of.values()}.values()
        return [("plik" if kinds == {"plik"} else "tresc", [where[k] for k in sorted(keys, key=lambda k: k[1])])
                for keys, kinds in sorted(unique, key=lambda g: max(k[1] for k in g[0]), reverse=True)]

    def read_turns(entry):
        try:
            return dict(json.loads(read_note(entry, TURNS) or "{}"))
        except (ValueError, TypeError):
            return {}

    def read_names(entry):
        try:
            return dict(json.loads(read_note(entry, NAMES) or "{}"))
        except (ValueError, TypeError):
            return {}

    def save_names(entry, added, files):
        names = {k: v for k, v in read_names(entry).items() if (entry / k).is_file()}
        for path, file in zip(added, files):
            stem = safe_name(re.split(r"[/\\]", file.filename or "")[-1].rpartition(".")[0], 100)
            if stem and path.name.endswith((".pdf", *TEXTUAL)):
                names[path.name] = stem
            else:
                names.pop(path.name, None)
        if names != read_names(entry):
            write_json(entry, NAMES, names)

    def write_json(entry, name, value):
        part = entry / f"{name}.tmp"
        part.write_text(json.dumps(value, ensure_ascii=False), "utf-8")
        os.replace(part, entry / name)

    def read_people():
        try:
            return json.loads(people_file.read_text("utf-8"))
        except FileNotFoundError:
            return []

    def person_fields(body, people, person_id=None):
        name = " ".join(str(body.get("nazwa") or "").split())
        if not 1 <= len(name) <= 30:
            fail(400, "Podaj imię (do 30 znaków).")
        if any(fold(p["nazwa"]) == fold(name) and p["id"] != person_id for p in people):
            fail(409, "Taka osoba już jest.")
        if not re.fullmatch(r"#[0-9a-f]{6}", str(body.get("kolor"))):
            fail(400, "Nieprawidłowy kolor.")
        return {"nazwa": name, "kolor": body["kolor"]}

    def set_author(entry, person_id):
        if not person_id:
            (entry / AUTHOR).unlink(missing_ok=True)
        elif any(p["id"] == person_id for p in read_people()):
            (entry / AUTHOR).write_text(person_id, "utf-8")
        else:
            fail(404, "Nie ma takiej osoby.")

    def archived(entry):
        return (entry / ARCHIVE).is_file()

    def set_archived(entry, value):
        if value:
            (entry / ARCHIVE).touch()
        else:
            (entry / ARCHIVE).unlink(missing_ok=True)

    def write_note(entry, text, name=NOTE):
        part = entry / ".notatka.tmp"
        with part.open("w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(part, entry / name)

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
            "data": f"{day} {hour[:2]}:{hour[2:]}", "archiwum": archived(entry),
            "do_opisania": not text.strip() and not archived(entry),  # w Archiwum opis nie jest potrzebny
            "autor": read_note(entry, AUTHOR).strip(),
            "skrot": rest.lstrip("# ").removeprefix(title).strip()[:180],
        }
        stats = [(n, (entry / n).stat()) for n in out["zdjecia"]]  # v w adresie zdjęcia odświeża pamięć przeglądarki
        out["dodano"] = stats[0][1].st_mtime if stats else 0  # kolejność wpisów z tej samej minuty
        out["v"] = zlib.crc32(repr([(n, s.st_mtime_ns, s.st_size) for n, s in stats] + [read_turns(entry)]).encode())
        names = read_names(entry)
        if out["zdjecia"] and (first := out["zdjecia"][0]).endswith(TEXTUAL):  # miniatura na liście
            out["nazwa"] = f"{names[first]}{Path(first).suffix}" if first in names else ""
            out["podglad"] = read_txt(entry, first).strip()[:400] or names.get(first, first)
        if full:
            out["teksty"] = {n: read_txt(entry, n) for n in out["zdjecia"] if n.endswith(".txt")}
            tables = {n: read_table(entry / n) for n in out["zdjecia"] if n.endswith(LISTED)}
            out["arkusze"] = {n: sheets for n, (sheets, _) in tables.items() if n.endswith(EXCEL)}
            out["spisy"] = {n: content for n, (content, _) in tables.items() if n.endswith(".zip")}
            out["teksty"] |= {n: content[:1500] or names.get(n, n) for n, (_, content) in tables.items()}  # do porównań
            out["nazwy"] = names
            out["tekst"] = text
            out["strony"] = {n: min(pdf_pages(entry / n), PDF_PAGES) for n in out["zdjecia"] if n.endswith(".pdf")}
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
                if (file.filename or "").lower().endswith(".zip"):  # bez file_type: PDF w środku wygląda jak zwykły PDF
                    ext = "zip" if is_zip(part) else None
                else:
                    ext = file_type(part)
                if not ext and (file.filename or "").lower().endswith(".txt"):
                    if part.stat().st_size > TXT_LIMIT:
                        fail(400, "Za duży plik TXT (limit 1 MB).")
                    ext = "txt" if is_txt(part) else None
                elif not ext and (file.filename or "").lower().endswith(EXCEL) and is_excel(part):
                    ext = file.filename.lower().rpartition(".")[2]
                if not ext:
                    fail(400, "Nie da się otworzyć tego pliku: {0}", file.filename)
                target = entry / f"{i:02d}.{ext}"
                os.replace(part, target)
                added[-1] = target
            return added
        except BaseException:
            for path in added:
                path.unlink(missing_ok=True)
            raise

    def rename_entry(entry, parent, day=None):
        """Nazwa katalogu wynika z daty i tytułu notatki."""
        old_day, hour, _, entry_id = ENTRY_RE.match(entry.name).groups()
        name = safe_name(title_of(read_note(entry)))
        target = parent / f"{day or old_day} {hour} {name + ' ' if name else ''}[{entry_id}]"
        if target != entry:
            notes.pop(str(entry / NOTE), None)
            os.rename(entry, target)
        return target

    def move_file(source, name, target):
        """Przenosi zdjęcie do innego wpisu razem z odczytanym z niego tekstem."""
        number = max([int(n.split(".")[0]) for n in photos(target)] or [0]) + 1
        fresh = f"{number:02d}.{name.split('.')[1]}"
        os.rename(source / name, target / fresh)
        for read, file in ((read_ocr, OCR), (read_turns, TURNS), (read_names, NAMES)):
            left, right = dict(read(source)), dict(read(target))
            if name in left:
                right[fresh] = left.pop(name)
                write_json(target, file, right)
                write_json(source, file, left)

    def split_off(entry, name):
        """Nowy wpis z jednym plikiem: ta sama data, folder, osoba i Archiwum, bez notatki."""
        day, hour, _, _ = ENTRY_RE.match(entry.name).groups()
        fresh = entry.parent / f"{day} {hour} [{secrets.token_hex(4)}]"
        fresh.mkdir()
        if (entry / AUTHOR).is_file():
            shutil.copyfile(entry / AUTHOR, fresh / AUTHOR)
        set_archived(fresh, archived(entry))
        move_file(entry, name, fresh)
        return fresh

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
        if response.mimetype != "application/pdf":  # przeglądarkowy podgląd PDF ma własne zasoby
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
            total = sum(not n.endswith(TEXTUAL) for p, _ in scan()[1] for n in photos(p))
        extra = ocr_extra()
        tags = {**OCR_BUILTIN, **{code: tag for code, (tag, _, _) in OCR_EXTRA.items()}}
        return jsonify(
            ocr=ocr_on(), ocr_dostepny=bool(reader), zdjecia=total, odczytane=total - len(ocr_missing()),
            jezyki=[{"kod": c, "jezyk": tags.get(c, c), "staly": c in OCR_BUILTIN} for c in [*OCR_BUILTIN, *extra]],
            do_pobrania=[{"kod": c, "jezyk": t, "mb": round(n / 1e6, 1)} for c, (t, n, _) in OCR_EXTRA.items() if c not in extra])

    @app.post("/api/jezyki-ocr")
    def add_language():
        code = request.get_json().get("kod")
        if code not in OCR_EXTRA:
            fail(400, "Nie znam takiego języka.")
        part = tmp / secrets.token_hex(8)
        try:
            part.write_bytes(download(code))
            extra_dir.mkdir(exist_ok=True)
            os.replace(part, extra_dir / f"{code}.traineddata")
        except (OSError, ValueError) as error:
            app.logger.warning("Język OCR %s: %s", code, error)
            part.unlink(missing_ok=True)
            fail(502, "Nie udało się pobrać języka. Sprawdź, czy serwer ma internet.")
        wake.set()
        return get_settings()

    @app.delete("/api/jezyki-ocr")
    def remove_language():
        code = request.args.get("kod")
        if code not in ocr_extra():
            fail(404, "Nie znam takiego języka.")
        (extra_dir / f"{code}.traineddata").unlink(missing_ok=True)
        wake.set()
        return get_settings()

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
        check.set()
        return get_settings()

    @app.post("/api/osoby")
    def add_person():
        with lock:
            people = read_people()
            person = {"id": secrets.token_hex(4), **person_fields(request.get_json(), people)}
            write_secret(people_file, json.dumps([*people, person], ensure_ascii=False, indent=1))
        return jsonify(person), 201

    @app.put("/api/osoby/<person_id>")
    def edit_person(person_id):
        with lock:
            people = read_people()
            person = next((p for p in people if p["id"] == person_id), None) or fail(404, "Nie ma takiej osoby.")
            person.update(person_fields(request.get_json(), people, person_id))
            write_secret(people_file, json.dumps(people, ensure_ascii=False, indent=1))
        return jsonify(person)

    @app.delete("/api/osoby/<person_id>")
    def remove_person(person_id):  # wpisy zostają; podpis bez osoby po prostu się nie pokazuje
        with lock:
            left = [p for p in read_people() if p["id"] != person_id]
            write_secret(people_file, json.dumps(left, ensure_ascii=False, indent=1))
        return jsonify(ok=True)

    @app.get("/api/lista")
    def listing():
        view, folder = request.args.get("widok", "wszystkie"), request.args.get("folder", "")
        terms = parse_query(request.args.get("q", ""))
        seen = ocr_on() and terms

        def load(path, where):
            found = [x["tekst"] for x in read_ocr(path).values()] if seen else []
            if terms:  # nazwy, TXT i Excela przeszukujemy zawsze, bo nie wymagają OCR
                found += [*read_names(path).values(), *(read_txt(path, n) for n in photos(path) if n.endswith(TEXTUAL))]
            return describe(path, where), read_note(path), "\n".join(found)

        with lock:
            folders, raw = scan()
            entries = [load(p, f) for p, f in raw]
            binned = [load(p, f) for p, f in scan_trash()]
            people = read_people()
            repeated = len(twin_groups(raw))
        names = {p["id"]: p["nazwa"] for p in people}
        active = [x for x in entries if not x[0]["archiwum"]]
        stored = [x for x in entries if x[0]["archiwum"]]
        counts = dict.fromkeys(folders, 0)
        for e, _, _ in active:
            parts = e["folder"].split("/") if e["folder"] else []
            for i in range(len(parts)):
                counts["/".join(parts[: i + 1])] += 1
        chosen = {"kosz": binned, "archiwum": stored}.get(view, entries if terms else active)
        if terms:  # szukanie obejmuje wszystkie foldery i Archiwum
            found = []
            for e, text, photo_text in chosen:
                text, day = "\n".join((text, e["folder"], names.get(e["autor"], ""))), e["data"][:10]
                if matches(terms, text, day, photo_text):
                    if not matches(terms, text, day):  # pokaż linijkę ze zdjęcia, która trafiła
                        words = [w for w, _ in terms if w not in fold(text)]
                        e["na_zdjeciu"] = max(photo_text.splitlines(), key=lambda x: sum(w in fold(x) for w in words))[:140]
                    found.append((e, text, photo_text))
            chosen = found
        elif view == "opisac":
            chosen = [x for x in chosen if x[0]["do_opisania"]]
        elif view == "osoba":
            chosen = [x for x in chosen if x[0]["autor"] == request.args.get("osoba")]
        elif view == "folder":
            chosen = [x for x in chosen if x[0]["folder"] == folder or x[0]["folder"].startswith(folder + "/")]
        result = sorted((e for e, _, _ in chosen), key=lambda e: (e["data"], e["dodano"], e["id"]), reverse=True)
        if terms:  # najpierw tytuł, potem notatka i tekst ze zdjęcia; Archiwum na końcu
            result.sort(key=lambda e: (e["archiwum"], 2 if "na_zdjeciu" in e else not matches(terms, e["tytul"], e["data"][:10])))
        return jsonify(
            wpisy=result, foldery=[{"sciezka": k, "ile": v} for k, v in counts.items()],
            osoby=[{**p, "ile": sum(e["autor"] == p["id"] for e, _, _ in active)} for p in people],
            wszystkie=len(active), opisac=sum(e["do_opisania"] for e, _, _ in active), archiwum=len(stored), kosz=len(binned), duplikaty=repeated)

    @app.get("/api/duplikaty")
    def list_twins():
        with lock:
            return jsonify(grupy=[
                {"rodzaj": kind, "wpisy": [{**describe(entry, folder, True), "plik": name} for entry, folder, name in items]}
                for kind, items in twin_groups(scan()[1])])

    @app.post("/api/duplikaty")
    def keep_twins():
        """"To nie duplikat": pliki [[id wpisu, nazwa], ...] z jednej grupy nie będą już zgłaszane razem."""
        with lock:
            sums = []
            for entry_id, name in request.get_json().get("pliki") or []:
                entry, _ = find(entry_id)
                if name not in photos(entry):
                    fail(404, "Nie ma takiego zdjęcia.")
                sums.append(digest(entry / name))
            dismiss([(a, b) for i, a in enumerate(sums) for b in sums[:i]])
        return jsonify(ok=True)

    @app.post("/api/wpisy")
    def create():
        files = request.files.getlist("zdjecia")
        if not files:
            fail(400, "Brak zdjęcia.")
        entry_id = secrets.token_hex(4)
        stage = tmp / entry_id
        stage.mkdir()
        try:
            added = add_photos(stage, files)
            when = taken_at(stage / photos(stage)[0])
            with lock:
                parent = folder_path(request.form.get("folder"))
                set_author(stage, request.form.get("autor"))
                set_archived(stage, request.form.get("archiwum") == "1")
                if refusal := refuse_repeats(added):
                    return refusal
                save_names(stage, added, files)
                entry = parent / f"{when:%Y-%m-%d %H%M} [{entry_id}]"
                os.rename(stage, entry)
                wake.set()
                check.set()
                folder = "" if parent == root else parent.relative_to(root).as_posix()
                return jsonify(describe(entry, folder, True)), 201
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    @app.get("/api/wpisy/<entry_id>")
    def get_entry(entry_id):
        with lock:
            return jsonify(describe(*find(entry_id, "kosz" in request.args), True))

    @app.get("/api/wpisy/<entry_id>/zip")
    def download_entry(entry_id):
        """Oryginały i notatka w jednym archiwum. Na dysku, nie w pamięci, bo wpis może mieć setki MB."""
        out = tempfile.TemporaryFile(dir=tmp)
        try:
            with lock:
                entry, _ = find(entry_id)
                text = read_note(entry)
                title = safe_name(title_of(text))
                # bez kompresji: zdjęcia i PDF-y już są skompresowane
                with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED, strict_timestamps=False) as archive:
                    names, used = read_names(entry), set()
                    for name in photos(entry):
                        label = f"{names[name]}{Path(name).suffix}" if name in names else name
                        if label.casefold() in used:  # dwa pliki o tej samej nazwie
                            label = f"{name.split('.')[0]} {label}"
                        used.add(label.casefold())
                        archive.write(entry / name, label)
                    if text.strip():
                        label = f"{title or 'notatka'}.txt"
                        archive.writestr(f"notatka {label}" if label.casefold() in used else label, text)
            size = out.tell()
            out.seek(0)
            response = send_file(out, mimetype="application/zip", as_attachment=True,
                                 download_name=f"{entry.name[:10]} {title or entry_id}.zip")
            response.content_length = size
            return response
        except BaseException:
            out.close()
            raise

    @app.post("/api/wpisy/<entry_id>/zdjecia")
    def more_photos(entry_id):
        files = request.files.getlist("zdjecia")
        with lock:
            entry, folder = find(entry_id)
            added = add_photos(entry, files)
            if refusal := refuse_repeats(added):
                for path in added:
                    path.unlink()
                return refusal
            save_names(entry, added, files)
            wake.set()
            check.set()
            return jsonify(describe(entry, folder, True))

    @app.put("/api/wpisy/<entry_id>")
    def update(entry_id):
        body = request.get_json()
        with lock:
            entry, folder = find(entry_id)
            parent = entry.parent
            day = None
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
            if "autor" in body:
                set_author(entry, body["autor"])
            if "archiwum" in body:
                set_archived(entry, body["archiwum"] is True)
            if "folder" in body:
                parent = folder_path(body["folder"])
            target = rename_entry(entry, parent, day)
            folder = "" if parent == root else parent.relative_to(root).as_posix()
            return jsonify(describe(target, folder, True))

    @app.put("/api/wpisy/<entry_id>/zdjecia/<name>")
    def edit_txt(entry_id, name):
        """Nowa treść pliku TXT. Zapisuje w UTF-8, także gdy oryginał był w cp1250 albo UTF-16."""
        body = request.get_json()
        text = str(body.get("tekst") or "").replace("\r\n", "\n")
        with lock:
            entry, _ = find(entry_id)
            if name not in photos(entry) or not name.endswith(".txt"):
                fail(404, "Nie ma takiego pliku TXT.")
            if len(text.encode("utf-8", "replace")) > TXT_LIMIT:
                fail(400, "Za duży plik TXT (limit 1 MB).")
            current = read_txt(entry, name)
            if text != current:
                if body.get("baza") != current:
                    fail(409, "Plik zmienił się w innym oknie.")
                write_note(entry, text, name)
                check.set()
        return jsonify(ok=True)

    @app.post("/api/wpisy/<entry_id>/rozdziel")
    def split(entry_id):
        """Wydziela jeden plik albo, bez podania pliku, wszystkie poza pierwszym."""
        name = request.get_json().get("plik")
        with lock:
            entry, folder = find(entry_id)
            files = photos(entry)
            if len(files) < 2:
                fail(400, "Ten wpis ma tylko jeden plik.")
            if name is not None and name not in files:
                fail(404, "Nie ma takiego zdjęcia.")
            for item in [name] if name else files[1:]:
                split_off(entry, item)
            return jsonify(describe(entry, folder, True))

    @app.post("/api/wpisy/<entry_id>/obroc")
    def turn_photo(entry_id):
        name = request.get_json().get("plik")
        with lock:
            entry, folder = find(entry_id)
            if name not in photos(entry) or name.endswith(TEXTUAL):
                fail(404, "Nie ma takiego zdjęcia.")
            turns = read_turns(entry)
            write_json(entry, TURNS, {**turns, name: (turns.get(name, 0) + 90) % 360})
            texts = dict(read_ocr(entry))
            if texts.pop(name, None):  # po obróceniu warto przeczytać jeszcze raz
                write_json(entry, OCR, texts)
                wake.set()
            return jsonify(describe(entry, folder, True))

    @app.delete("/api/wpisy/<entry_id>/zdjecia/<name>")
    def delete_photo(entry_id, name):
        """Plik trafia do kosza jako osobny wpis, więc można go przywrócić."""
        with lock:
            entry, folder = find(entry_id)
            if name not in photos(entry):
                fail(404, "Nie ma takiego zdjęcia.")
            if len(photos(entry)) < 2:
                fail(400, "Ten wpis ma tylko jeden plik.")
            gone = split_off(entry, name)
            (gone / ORIGIN).write_text(folder, "utf-8")
            os.rename(gone, trash / gone.name)
            return jsonify(describe(entry, folder, True))

    @app.post("/api/polacz")
    def merge():
        """Dokłada pliki i notatki kolejnych wpisów do pierwszego. Data, folder i osoba zostają z pierwszego."""
        ids = request.get_json().get("wpisy")
        if not isinstance(ids, list) or len(ids) < 2 or len({str(i) for i in ids}) != len(ids):
            fail(400, "Wybierz co najmniej dwa wpisy.")
        with lock:
            (target, folder), *others = [find(i) for i in ids]
            texts = [t for t in (read_note(p).strip() for p in [target, *(p for p, _ in others)]) if t]
            write_note(target, "\n\n".join(texts))
            for source, _ in others:
                for name in photos(source):
                    move_file(source, name, target)
                for name in (NOTE, OCR, AUTHOR, TURNS, NAMES, ARCHIVE):
                    (source / name).unlink(missing_ok=True)
                try:
                    source.rmdir()
                except OSError:  # ktoś dołożył tam własne pliki: nie kasujemy ich
                    os.rename(source, trash / source.name)
            target = rename_entry(target, target.parent)
            wake.set()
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

    @app.delete("/api/kosz")
    def empty_trash():
        """Usuwa na zawsze podane wpisy z kosza. Lista z przeglądarki, żeby nie skasować czegoś, co doszło w międzyczasie."""
        ids = request.get_json().get("wpisy")
        if not isinstance(ids, list):
            fail(400, "Coś poszło nie tak.")
        with lock:
            for entry, _ in scan_trash():
                entry_id = ENTRY_RE.match(entry.name)[4]
                if entry_id in ids:
                    shutil.rmtree(entry)
                    shutil.rmtree(cache / entry_id, ignore_errors=True)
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
            check.set()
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
        if "pobierz" in request.args:  # oryginał co do bajta, pod nazwą, po której da się go poznać
            label = read_names(entry).get(name) or safe_name(title_of(read_note(entry))) or f"{entry_id}-{source.stem}"
            return send_file(source, as_attachment=True, download_name=f"{label}{source.suffix}")
        if name.endswith(".txt"):  # zawsze jako zwykły tekst w UTF-8, żeby przeglądarka pokazała polskie znaki
            return app.response_class(txt_text(source), mimetype="text/plain")
        is_pdf = name.endswith(".pdf")
        if size not in SIZES or name.endswith(LISTED):
            label = read_names(entry).get(name)
            return send_file(source, as_attachment=not is_pdf, download_name=f"{label}{source.suffix}" if label else f"{entry_id}-{name}")
        page = request.args.get("strona", 1, int) if is_pdf else 1
        if is_pdf and not 1 <= page <= min(pdf_pages(source), PDF_PAGES):
            fail(404, "Nie ma takiego zdjęcia.")
        turn = read_turns(entry).get(name, 0)
        ready = cache / entry_id / f"{name}.{source.stat().st_mtime_ns}.{page}.{turn}.{size}.jpg"
        if not ready.is_file():
            ready.parent.mkdir(exist_ok=True)
            part = ready.with_name(f".{secrets.token_hex(6)}")
            with pdf_image(source, page, SIZES[size]) if is_pdf else Image.open(source) as im:
                im.draft("RGB", (SIZES[size], SIZES[size]))
                im = ImageOps.exif_transpose(im)
                if turn:
                    im = im.rotate(-turn, expand=True)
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
            inside = [p for p, _ in scan()[1] if path in p.parents]
            if inside and all(archived(p) for p in inside):  # na liście folder wygląda na pusty
                fail(409, "W tym folderze są wpisy z Archiwum. Najpierw przenieś je gdzie indziej.")
            if any(files for _, _, files in os.walk(path)) or inside:
                fail(409, "Folder nie jest pusty. Najpierw przenieś z niego wpisy.")
            for directory, _, _ in os.walk(path, topdown=False):
                os.rmdir(directory)
        return jsonify(ok=True)

    check.set()
    threading.Thread(target=twin_loop, daemon=True).start()
    if reader:
        wake.set()
        threading.Thread(target=ocr_loop, daemon=True).start()
    return app


if __name__ == "__main__":
    from waitress import serve
    serve(create_app(), host="0.0.0.0", port=int(os.environ.get("PORT", 3000)), threads=8,
          max_request_body_size=310 * 1024 * 1024)
