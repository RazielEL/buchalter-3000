import io
import itertools
import json
import re
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path

import openpyxl
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent.parent))
from app import OCR_EXTRA, create_app
import app as module

H = {"X-Buchalter": "1"}
SHADE = itertools.count()  # każdy obrazek inny, bo powtórki są zatrzymywane


@pytest.fixture
def env(tmp_path):
    return create_app(tmp_path / "d", tmp_path / "c").test_client(), tmp_path / "d"


def img(fmt="JPEG", size=(800, 600), **kw):
    b = io.BytesIO()
    im = Image.new("RGB", size, "red")
    n = next(SHADE)
    for bit in range(10):  # duże bloki, żeby przetrwały kompresję JPEG
        im.paste("white" if n >> bit & 1 else "black", (bit * 16, 0, bit * 16 + 16, 16))
    im.save(b, fmt, **kw)
    b.seek(0)
    return b


def add(c, folder="", n=1, fmt="JPEG"):
    r = c.post("/api/wpisy", headers=H, data={"folder": folder, "zdjecia": [(img(fmt), f"{i}.x") for i in range(n)]})
    assert r.status_code == 201, r.json
    return r.json


def put(c, i, **body):
    return c.put(f"/api/wpisy/{i}", headers=H, json=body)


def ls(c, **q):
    return c.get("/api/lista", query_string=q).json


def test_flow_and_search(env):
    c, d = env
    c.post("/api/foldery", headers=H, json={"sciezka": "Kuchnia/Chleb"})
    e = add(c)
    assert ls(c)["opisac"] == 1
    assert put(c, e["id"], tekst="Chleb żółty\npiec 400F 20min", baza="").status_code == 200
    assert put(c, e["id"], folder="Kuchnia/Chleb").status_code == 200
    s = ls(c)
    assert s["opisac"] == 0 and s["foldery"][0] == {"sciezka": "Kuchnia", "ile": 1}
    for q in ("chleb", "ZOLTY 400f", "żółty", "kuchnia"):
        assert len(ls(c, q=q)["wpisy"]) == 1, q
    assert ls(c, q="bułka")["wpisy"] == []
    entry = next((d / "wpisy/Kuchnia/Chleb").iterdir())
    assert "Chleb żółty" in entry.name and (entry / "notatka.md").read_text("utf-8").endswith("20min")


def test_conflict_keeps_note(env):
    c, _ = env
    i = add(c)["id"]
    put(c, i, tekst="A", baza="")
    assert put(c, i, tekst="B", baza="").status_code == 409
    assert c.get(f"/api/wpisy/{i}").json["tekst"] == "A"


def test_trash_restore_purge(env):
    c, d = env
    c.post("/api/foldery", headers=H, json={"sciezka": "Paragony"})
    i = add(c, "Paragony")["id"]
    assert c.delete("/api/foldery?sciezka=Paragony", headers=H).status_code == 409
    c.delete(f"/api/wpisy/{i}", headers=H)
    assert (ls(c)["wszystkie"], ls(c)["kosz"]) == (0, 1)
    assert c.delete("/api/foldery?sciezka=Paragony", headers=H).status_code == 200
    c.post(f"/api/wpisy/{i}/przywroc", headers=H)
    assert ls(c)["wpisy"][0]["folder"] == "Paragony"
    assert c.delete(f"/api/wpisy/{i}?na_zawsze", headers=H).status_code == 404
    c.delete(f"/api/wpisy/{i}", headers=H)
    assert c.delete(f"/api/wpisy/{i}?na_zawsze", headers=H).status_code == 200
    assert not list((d / "kosz").iterdir())


def test_empty_trash(env):
    c, d = env
    kept, old, restored, late = (add(c)["id"] for _ in range(4))
    for i in (old, restored, late):
        c.delete(f"/api/wpisy/{i}", headers=H)
    c.post(f"/api/wpisy/{restored}/przywroc", headers=H)
    # aktywny wpis na liście nie może zniknąć, a to, czego na niej nie ma, zostaje w koszu
    assert c.delete("/api/kosz", headers=H, json={"wpisy": [old, restored, kept]}).status_code == 200
    assert {e["id"] for e in ls(c)["wpisy"]} == {kept, restored}
    assert [e["id"] for e in ls(c, widok="kosz")["wpisy"]] == [late]
    assert c.delete("/api/kosz", headers=H, json={}).status_code == 400
    assert c.delete("/api/kosz", json={"wpisy": [late]}).status_code == 403
    assert len(list((d / "kosz").iterdir())) == 1


def test_photos(env):
    c, _ = env
    e = add(c, n=2)
    assert e["zdjecia"] == ["01.jpg", "02.jpg"]
    r = c.post(f"/api/wpisy/{e['id']}/zdjecia", headers=H, data={"zdjecia": [(img("PNG"), "a.png")]})
    assert r.json["zdjecia"][-1] == "03.png"
    exif = Image.Exif(); exif[0x0112] = 6
    r = c.post("/api/wpisy", headers=H, data={"zdjecia": [(img(exif=exif), "obrocone.jpg")]}).json
    out = Image.open(io.BytesIO(c.get(f"/api/wpisy/{r['id']}/zdjecia/01.jpg?r=mini").data))
    assert out.height > out.width


def test_download_zip(env):
    c, d = env
    raw = [img().getvalue(), img("PNG").getvalue()]
    r = c.post("/api/wpisy", headers=H, data={"zdjecia": [(io.BytesIO(b), "x") for b in raw]})
    i, url = r.json["id"], f"/api/wpisy/{r.json['id']}/zip"

    def fetch():
        r = c.get(url)
        assert r.status_code == 200 and r.mimetype == "application/zip" and r.content_length == len(r.data)
        return r, zipfile.ZipFile(io.BytesIO(r.data))

    _, z = fetch()
    assert z.namelist() == ["01.jpg", "02.png"]  # bez notatki nie ma pustego pliku
    note = "Szkoda: auto/płot\nnr 123"
    put(c, i, tekst=note, baza="")
    put(c, i, data="2026-12-12")
    c.post(f"/api/wpisy/{i}/obroc", headers=H, json={"plik": "01.jpg"})
    r, z = fetch()
    assert z.testzip() is None and z.namelist() == ["01.jpg", "02.png", "Szkoda auto płot.txt"]
    assert [z.read(n) for n in z.namelist()[:2]] == raw  # oryginały co do bajta
    assert z.read("Szkoda auto płot.txt").decode("utf-8").strip() == note
    assert "attachment" in r.headers["Content-Disposition"] and "2026-12-12" in r.headers["Content-Disposition"]
    assert not list((d / ".tmp").iterdir())
    assert c.get("/api/wpisy/00000000/zip").status_code == 404
    c.put("/api/haslo", headers=H, json={"nowe": "tajne"})
    assert c.application.test_client().get(url).status_code == 401


def test_heic(env):
    c, _ = env
    e = add(c, fmt="HEIF")
    assert e["zdjecia"] == ["01.heic"]
    assert c.get(f"/api/wpisy/{e['id']}/zdjecia/01.heic?r=duze").mimetype == "image/jpeg"


def test_rejects(env):
    c, d = env
    r = c.post("/api/wpisy", headers=H, data={"zdjecia": [(img(), "ok.jpg"), (io.BytesIO(b"<svg/>"), "x.jpg")]})
    assert r.status_code == 400 and ls(c)["wszystkie"] == 0 and not list((d / ".tmp").iterdir())
    assert c.post("/api/foldery", json={"sciezka": "x"}).status_code == 403
    for bad in ("../x", "a/../../x", ".ukryty", "a:b"):
        assert c.post("/api/foldery", headers=H, json={"sciezka": bad}).status_code == 400, bad


def test_rename_folder(env):
    c, _ = env
    c.post("/api/foldery", headers=H, json={"sciezka": "A/B"})
    add(c, "A/B")
    assert c.put("/api/foldery", headers=H, json={"sciezka": "A", "nowa": "A/B/C"}).status_code == 400
    assert c.put("/api/foldery", headers=H, json={"sciezka": "A", "nowa": "Z"}).status_code == 200
    assert ls(c)["wpisy"][0]["folder"] == "Z/B"


def exif_img(when):
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0x9003] = when
    return img(exif=exif)


def test_dates(env):
    c, _ = env
    e = c.post("/api/wpisy", headers=H, data={"zdjecia": [(exif_img("2025:03:07 14:05:00"), "a.jpg")]}).json
    assert e["data"] == "2025-03-07 14:05"
    put(c, e["id"], tekst="Paragon 20 min", baza="")
    assert put(c, e["id"], data="2024-12-26").json["data"] == "2024-12-26 14:05"
    hits = ("grudzień", "26 grudnia", "26 GRUDNIA 2024", "26.12", "26.12.2024", "12.2024", "2024-12", "2024", "paragon grudzień", "20 min")
    for q in hits:
        assert len(ls(c, q=q)["wpisy"]) == 1, q
    for q in ("marzec", "25 grudnia", "27.12", "2025", "26.12.2025", "24", "paragon maj"):
        assert ls(c, q=q)["wpisy"] == [], q
    for bad in ("2024-02-30", "0002-01-01", "x", None):
        assert put(c, e["id"], data=bad).status_code == 400, bad
    fresh = add(c)
    assert len(ls(c, q="dzisiaj")["wpisy"]) == 1 and ls(c, q="wczoraj")["wpisy"] == []
    bad = c.post("/api/wpisy", headers=H, data={"zdjecia": [(exif_img("0000:00:00 00:00:00"), "a.jpg")]}).json
    assert bad["data"][:10] == fresh["data"][:10]


def login(c, password):
    return c.post("/api/logowanie", headers=H, json={"haslo": password}).status_code


def test_password(env):
    c, d = env
    e = add(c)
    assert c.put("/api/haslo", headers=H, json={"nowe": "abc"}).status_code == 400
    assert c.put("/api/haslo", headers=H, json={"nowe": "tajne"}).status_code == 200
    assert "tajne" not in (d / "haslo.txt").read_text() and (d / "haslo.txt").stat().st_mode & 0o777 == 0o600
    assert c.get("/api/lista").status_code == 200
    other = c.application.test_client()
    for url in ("/api/lista", f"/api/wpisy/{e['id']}", f"/api/wpisy/{e['id']}/zdjecia/01.jpg?r=org"):
        assert other.get(url).status_code == 401, url
    assert other.post("/api/foldery", headers=H, json={"sciezka": "x"}).status_code == 401
    assert other.put("/api/haslo", headers=H, json={"nowe": "wlamanie"}).status_code == 401
    assert (login(other, "zle"), login(other, "tajne")) == (403, 200)
    assert other.get("/api/lista").status_code == 200
    assert c.put("/api/haslo", headers=H, json={"obecne": "zle", "nowe": "nowe1"}).status_code == 403
    assert c.put("/api/haslo", headers=H, json={"obecne": "tajne", "nowe": "nowe1"}).status_code == 200
    assert (c.get("/api/lista").status_code, other.get("/api/lista").status_code) == (200, 401)
    c.post("/api/wyloguj", headers=H)
    assert c.get("/api/lista").status_code == 401


def test_password_from_file(env):
    c, d = env
    (d / "haslo.txt").write_text("żółty chleb\n", "utf-8")
    assert c.get("/api/lista").status_code == 401
    assert (d / "haslo.txt").read_text().startswith("scrypt:")
    assert login(c, "żółty chleb") == 200 and c.get("/api/lista").status_code == 200
    again = create_app(d, d.parent / "c").test_client()
    again.set_cookie("buchalter", c.get_cookie("buchalter").value)
    assert again.get("/api/lista").status_code == 200  # sesja przeżywa restart


def test_login_limit(env):
    c, d = env
    (d / "haslo.txt").write_text("dobre")
    assert [login(c, "zle") for _ in range(11)] == [403] * 10 + [429]


def wait_ocr(c):
    for _ in range(100):
        s = c.get("/api/ustawienia").json
        if s["odczytane"] == s["zdjecia"]:
            return
        time.sleep(.05)
    raise AssertionError("OCR nie skończył")


def test_ocr_toggle(tmp_path):
    calls = []

    def reader(path, langs, models):
        calls.append(path)
        if len(calls) == 2:
            raise RuntimeError("zepsute zdjęcie")
        return "x ae\nPreheat oven to 400°F\nŻytni"

    c = create_app(tmp_path / "d", tmp_path / "c", reader).test_client()
    e = add(c)
    put(c, e["id"], tekst="Chleb", baza="")
    time.sleep(.2)
    assert not calls and ls(c, q="oven")["wpisy"] == [] and c.get("/api/ustawienia").json["ocr"] is False
    assert c.put("/api/ustawienia", headers=H, json={"ocr": "tak"}).status_code == 400
    assert c.put("/api/ustawienia", headers=H, json={"ocr": True}).json["ocr"] is True
    wait_ocr(c)
    hit = ls(c, q="chleb OVEN 400")["wpisy"][0]
    assert hit["na_zdjeciu"] == "Preheat oven to 400°F" and hit["skrot"] == ""
    assert len(ls(c, q="zytni")["wpisy"]) == 1 and ls(c, q="ae")["wpisy"] == []
    assert "na_zdjeciu" not in ls(c, q="chleb")["wpisy"][0]
    assert c.get(f"/api/wpisy/{e['id']}").json["tekst"] == "Chleb"
    put(c, e["id"], tekst="Bułka", baza="Chleb")  # zmiana nazwy folderu wpisu nie gubi wyniku
    add(c)
    wait_ocr(c)
    assert len(calls) == 2 and len(ls(c, q="oven")["wpisy"]) == 1
    c.put("/api/ustawienia", headers=H, json={"ocr": False})
    assert ls(c, q="oven")["wpisy"] == []
    add(c)
    time.sleep(.2)
    assert len(calls) == 2
    c.put("/api/ustawienia", headers=H, json={"ocr": True})
    wait_ocr(c)
    assert len(calls) == 3 and not list((tmp_path / "d/.tmp").iterdir())


def test_dates_in_all_languages(env):
    c, _ = env
    put(c, add(c)["id"], data="2026-12-26")
    for q in ("December 26, 2026", "26 December", "26 de diciembre de 2026", "diciembre de 2026", "26 грудня 2026",
              "Грудень", "12/26", "12/26/2026", "26/12/2026"):
        assert len(ls(c, q=q)["wpisy"]) == 1, q
    for q in ("December 25", "26 de enero", "26 січня", "лютий", "12/25"):
        assert ls(c, q=q)["wpisy"] == [], q


def test_translations():
    root = Path(__file__).parent.parent
    source = (root / "static/i18n.js").read_text("utf-8")
    texts = json.loads(source[source.index("{\n"):source.index("\n};") + 2])
    for key, values in texts.items():
        assert len(values) == 3 and all(values), key
        for value in values:
            assert sorted(re.findall(r"\{\d\}", value)) == sorted(re.findall(r"\{\d\}", key)), value
    used = {k.replace("\\n", "\n") for k in re.findall(r"\bt\('([^']+)'", (root / "static/app.js").read_text("utf-8"))}
    server = (root / "app.py").read_text("utf-8")
    used |= set(re.findall(r'fail\(\d+, "([^"]+)"', server)) | set(re.findall(r'text = "([^"]+)"\n', server))
    assert len(used) > 80 and used == set(texts), used ^ set(texts)


def test_ocr_languages(tmp_path, monkeypatch):
    calls = []

    def reader(path, langs, models):
        calls.append((langs, sorted(p.stem for p in models.iterdir() if p.stem == "spa")))
        return "horno" if "spa" in langs else "homo"

    d = tmp_path / "d"
    c = create_app(d, tmp_path / "c", reader).test_client()
    e = add(c)
    entry = next((d / "wpisy").iterdir())
    (entry / ".ocr.json").write_text('{"01.jpg": "stary format"}')  # z wersji 1.2
    c.put("/api/ustawienia", headers=H, json={"ocr": True})
    assert len(ls(c, q="stary")["wpisy"]) == 1 and not calls

    def offline(code):
        raise OSError("brak sieci")

    monkeypatch.setattr(module, "download", offline)
    assert c.post("/api/jezyki-ocr", headers=H, json={"kod": "spa"}).status_code == 502
    monkeypatch.setattr(module, "download", lambda code: b"model")
    for bad in ("../x", "eng", None):
        assert c.post("/api/jezyki-ocr", headers=H, json={"kod": bad}).status_code == 400
    s = c.post("/api/jezyki-ocr", headers=H, json={"kod": "spa"}).json
    assert [x["jezyk"] for x in s["jezyki"]] == ["pl", "en", "es"] and "spa" not in [x["kod"] for x in s["do_pobrania"]]
    wait_ocr(c)
    assert calls == [("pol+eng+spa", ["spa"])] and len(ls(c, q="horno")["wpisy"]) == 1
    assert c.delete("/api/jezyki-ocr?kod=eng", headers=H).status_code == 404
    assert c.delete("/api/jezyki-ocr?kod=spa", headers=H).status_code == 200
    wait_ocr(c)
    assert calls[-1] == ("pol+eng", []) and ls(c, q="horno")["wpisy"] == []
    assert not list((d / "jezyki-ocr").iterdir()) and len(OCR_EXTRA) == 16


def test_download_checks_hash(monkeypatch):
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(b"podmieniony"))
    with pytest.raises(ValueError):
        module.download("spa")


def test_people(env):
    c, d = env
    assert ls(c)["osoby"] == []

    def person(name, color="#2f7dd1"):
        return c.post("/api/osoby", headers=H, json={"nazwa": name, "kolor": color})

    ola, jan = person(" Ola ").json, person("Jan").json
    assert ola["nazwa"] == "Ola"
    assert [person(*x).status_code for x in (("ola",), ("",), ("x" * 31,), ("Ewa", "red;"))] == [409, 400, 400, 400]
    r = c.post("/api/wpisy", headers=H, data={"autor": ola["id"], "zdjecia": [(img(), "a.jpg")]}).json
    assert r["autor"] == ola["id"]
    put(c, r["id"], tekst="Paragon", baza="")
    other = add(c)
    assert other["autor"] == ""
    for q in ("ola", "ola paragon", "OLA"):
        assert [e["id"] for e in ls(c, q=q)["wpisy"]] == [r["id"]], q
    assert ls(c, q="jan")["wpisy"] == []
    assert [p["ile"] for p in ls(c)["osoby"]] == [1, 0]
    assert put(c, other["id"], autor="nieznany").status_code == 404
    assert put(c, other["id"], autor=jan["id"]).json["autor"] == jan["id"]
    assert [e["id"] for e in ls(c, widok="osoba", osoba=jan["id"])["wpisy"]] == [other["id"]]
    assert c.put(f"/api/osoby/{jan['id']}", headers=H, json={"nazwa": "Janek", "kolor": "#000000"}).status_code == 200
    assert c.put("/api/osoby/brak", headers=H, json={"nazwa": "Z", "kolor": "#000000"}).status_code == 404
    assert len(ls(c, q="janek")["wpisy"]) == 1
    bad = c.post("/api/wpisy", headers=H, data={"autor": "../x", "zdjecia": [(img(), "a.jpg")]})
    assert bad.status_code == 404 and ls(c)["wszystkie"] == 2 and not list((d / ".tmp").iterdir())
    put(c, other["id"], autor="")
    assert ls(c)["osoby"][1]["ile"] == 0
    c.delete(f"/api/osoby/{ola['id']}", headers=H)
    assert ls(c)["wszystkie"] == 2 and ls(c, q="ola")["wpisy"] == []


def text_pdf(*pages):
    """Najmniejszy PDF z prawdziwym tekstem; pusta strona udaje skan."""
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objects = ["<</Type/Catalog/Pages 2 0 R>>", f"<</Type/Pages/Count {len(pages)}/Kids[{kids}]>>",
               "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    for i, text in enumerate(pages):
        body = f"BT /F1 24 Tf 40 700 Td ({text}) Tj ET"
        objects.append(f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents {5 + 2 * i} 0 R/Resources<</Font<</F1 3 0 R>>>>>>")
        objects.append(f"<</Length {len(body)}>>stream\n{body}\nendstream")
    out, offsets = "%PDF-1.4\n", []
    for i, item in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj{item}endobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    return io.BytesIO((out + f"trailer<</Size {len(objects) + 1}/Root 1 0 R>>\nstartxref\n{xref}\n%%EOF").encode())


def up(c, *files, **form):
    return c.post("/api/wpisy", headers=H, data={**form, "zdjecia": [(f, f"{i}") for i, f in enumerate(files)]})


def test_pdf(tmp_path):
    seen = []

    def reader(path, langs, models):
        seen.append(Image.open(path).size)
        return "tekst ze skanu"

    c = create_app(tmp_path / "d", tmp_path / "c", reader).test_client()
    e = up(c, text_pdf("Invoice number 2026 total 99.50", "")).json
    assert e["zdjecia"] == ["01.pdf"] and e["strony"] == {"01.pdf": 2}
    url = f"/api/wpisy/{e['id']}/zdjecia/01.pdf"
    for page in (1, 2):
        r = c.get(f"{url}?r=duze&strona={page}")
        assert r.mimetype == "image/jpeg" and Image.open(io.BytesIO(r.data)).height == 2200
    assert c.get(f"{url}?r=mini&strona=3").status_code == 404 and c.get(f"{url}?r=mini&strona=0").status_code == 404
    r = c.get(f"{url}?r=org")
    assert r.data.startswith(b"%PDF") and r.mimetype == "application/pdf" and "attachment" not in r.headers["Content-Disposition"]
    assert up(c, io.BytesIO(b"%PDF-1.4 zepsuty")).status_code == 400 and ls(c)["wszystkie"] == 1
    c.put("/api/ustawienia", headers=H, json={"ocr": True})
    wait_ocr(c)
    assert len(seen) == 1 and max(seen[0]) == 2500  # OCR tylko dla strony bez tekstu
    assert len(ls(c, q="invoice 99.50")["wpisy"]) == 1 and len(ls(c, q="skanu")["wpisy"]) == 1
    assert not list((tmp_path / "d/.tmp").iterdir())


def color(c, e, name):
    return Image.open(io.BytesIO(c.get(f"/api/wpisy/{e['id']}/zdjecia/{name}?r=mini").data)).getpixel((5, 5))


def test_split_and_merge(tmp_path):
    c = create_app(tmp_path / "d", tmp_path / "c", lambda p, *_: "%d-%d-%d" % Image.open(p).convert("RGB").getpixel((5, 5))).test_client()
    c.post("/api/foldery", headers=H, json={"sciezka": "Dom"})
    ola = c.post("/api/osoby", headers=H, json={"nazwa": "Ola", "kolor": "#000000"}).json["id"]

    def solid(rgb):
        b = io.BytesIO()
        Image.new("RGB", (60, 60), rgb).save(b, "PNG")
        b.seek(0)
        return b

    e = up(c, *(solid((v, v, v)) for v in (10, 90, 170, 250)), folder="Dom", autor=ola).json
    put(c, e["id"], tekst="Umowa", baza="")
    put(c, e["id"], data="2026-01-02")
    c.put("/api/ustawienia", headers=H, json={"ocr": True})
    wait_ocr(c)

    def split(i, **body):
        return c.post(f"/api/wpisy/{i}/rozdziel", headers=H, json=body)

    def close(rgb, v):
        return all(abs(x - v) < 5 for x in rgb)

    assert close(color(c, e, "04.png"), 250)
    left = split(e["id"], plik="04.png").json
    assert left["zdjecia"] == ["01.png", "02.png", "03.png"] and left["tekst"] == "Umowa" and left["v"] != e["v"]
    new = next(x for x in ls(c)["wpisy"] if x["id"] != e["id"])
    assert (new["folder"], new["autor"], new["data"][:10], new["do_opisania"]) == ("Dom", ola, "2026-01-02", True)
    assert [x["id"] for x in ls(c, q="250-250")["wpisy"]] == [new["id"]]  # odczytany tekst idzie za plikiem
    more = c.post(f"/api/wpisy/{e['id']}/zdjecia", headers=H, data={"zdjecia": [(solid((130,) * 3), "x")]}).json
    assert more["zdjecia"][-1] == "04.png" and close(color(c, e, "04.png"), 130)  # ten sam numer, nowe zdjęcie
    assert split(e["id"], plik="09.png").status_code == 404 and split(new["id"]).status_code == 400

    put(c, new["id"], tekst="Strona druga", baza="")
    assert [c.post("/api/polacz", headers=H, json={"wpisy": x}).status_code for x in ([e["id"]], [e["id"]] * 2, None, [e["id"], "brak"])] == [400, 400, 400, 404]
    done = c.post("/api/polacz", headers=H, json={"wpisy": [new["id"], e["id"]]}).json
    assert done["id"] == new["id"] and done["tekst"] == "Strona druga\n\nUmowa" and len(done["zdjecia"]) == 5
    assert ls(c)["wszystkie"] == 1 and close(color(c, done, "01.png"), 250) and close(color(c, done, "02.png"), 10)
    split(done["id"])
    s = ls(c)
    assert s["wszystkie"] == 5 and s["opisac"] == 4 and all(len(x["zdjecia"]) == 1 for x in s["wpisy"])
    wait_ocr(c)
    assert len(ls(c, q="250-250")["wpisy"]) == 1


def test_merge_keeps_foreign_files(env):
    c, d = env
    a, b = add(c), add(c)
    folder = next(p for p in (d / "wpisy").iterdir() if b["id"] in p.name)
    (folder / "moje.txt").write_text("ważne")
    c.post("/api/polacz", headers=H, json={"wpisy": [a["id"], b["id"]]})
    assert (d / "kosz" / folder.name / "moje.txt").read_text() == "ważne"


def test_rotate_and_delete_photo(tmp_path):
    seen = []

    def reader(path, *_):
        seen.append(Image.open(path).size)
        return "napis"

    d = tmp_path / "d"
    c = create_app(d, tmp_path / "c", reader).test_client()
    c.put("/api/ustawienia", headers=H, json={"ocr": True})
    e = up(c, img(), text_pdf("")).json
    wait_ocr(c)
    source = next((d / "wpisy").iterdir()) / "01.jpg"
    before, url = source.read_bytes(), f"/api/wpisy/{e['id']}"

    def size(i, name):
        return Image.open(io.BytesIO(c.get(f"/api/wpisy/{i}/zdjecia/{name}?r=mini").data)).size

    assert size(e["id"], "01.jpg") == (480, 360)
    turned = c.post(f"{url}/obroc", headers=H, json={"plik": "01.jpg"}).json
    assert size(e["id"], "01.jpg") == (360, 480) and turned["v"] != e["v"] and source.read_bytes() == before
    wait_ocr(c)
    assert seen[-1] == (600, 800)
    c.post(f"{url}/obroc", headers=H, json={"plik": "02.pdf"})
    w, h = size(e["id"], "02.pdf")
    assert w > h
    assert c.post(f"{url}/obroc", headers=H, json={"plik": "../x"}).status_code == 404
    c.post(f"{url}/rozdziel", headers=H, json={"plik": "01.jpg"})
    new = next(x for x in ls(c)["wpisy"] if x["id"] != e["id"])
    assert size(new["id"], "01.jpg") == (360, 480)  # obrót idzie za plikiem
    assert c.delete(f"{url}/zdjecia/02.pdf", headers=H).status_code == 400
    c.post("/api/polacz", headers=H, json={"wpisy": [e["id"], new["id"]]})
    assert size(e["id"], "03.jpg") == (360, 480)
    assert c.delete(f"{url}/zdjecia/02.pdf", headers=H).json["zdjecia"] == ["03.jpg"]
    gone = ls(c, widok="kosz")["wpisy"]
    assert len(gone) == 1 and gone[0]["zdjecia"] == ["01.pdf"]
    c.post(f"/api/wpisy/{gone[0]['id']}/przywroc", headers=H)
    assert ls(c)["wszystkie"] == 2 and ls(c)["kosz"] == 0


def test_same_minute_order(env):
    c, _ = env
    ids = []
    for _ in range(6):
        ids.append(add(c)["id"])
        put(c, ids[-1], data="2026-05-05")
        time.sleep(.02)
    entries = [e for e in ls(c)["wpisy"]]
    minutes = {e["data"] for e in entries}
    if len(minutes) == 1:  # zegar mógł akurat przeskoczyć na następną minutę
        assert [e["id"] for e in entries] == ids[::-1]


def test_txt(tmp_path):
    d = tmp_path / "d"
    c = create_app(d, tmp_path / "c", lambda *_: "napis").test_client()

    def send(raw, name="notatki.TXT"):
        return c.post("/api/wpisy", headers=H, data={"zdjecia": [(io.BytesIO(raw), name)]})

    text = "Umowa najmu\nKaucja: żółć 1200"
    e = send(text.encode("cp1250")).json
    assert e["zdjecia"] == ["01.txt"] and e["teksty"] == {"01.txt": text} and e["do_opisania"]
    assert next((d / "wpisy").iterdir()).joinpath("01.txt").read_bytes() == text.encode("cp1250")  # oryginał nietknięty
    assert send(text.encode("utf-16")).json["teksty"]["01.txt"] == text
    assert send(text.replace("\n", "\r\n").encode("utf-8-sig")).json["teksty"]["01.txt"] == text
    hits = ls(c, q="kaucja zolc")["wpisy"]  # szukanie działa bez włączonego OCR
    assert len(hits) == 3 and hits[0]["na_zdjeciu"] == "Kaucja: żółć 1200" and hits[0]["podglad"] == text
    r = c.get(f"/api/wpisy/{e['id']}/zdjecia/01.txt?r=org")
    assert r.mimetype == "text/plain" and r.get_data(as_text=True) == text
    page = send(b"<script>alert(1)</script>").json
    assert c.get(f"/api/wpisy/{page['id']}/zdjecia/01.txt").mimetype == "text/plain"
    for raw, name in ((b"\x00\x01\x02", "a.txt"), (b" \n", "a.txt"), (b"tekst", "a.jpg"), (b"a" * (1024 * 1024 + 1), "a.txt")):
        assert send(raw, name).status_code == 400, name
    assert c.post(f"/api/wpisy/{e['id']}/obroc", headers=H, json={"plik": "01.txt"}).status_code == 404
    c.put("/api/ustawienia", headers=H, json={"ocr": True})
    s = c.get("/api/ustawienia").json
    assert s["zdjecia"] == s["odczytane"] == 0  # TXT nie trafia do OCR
    other = add(c)
    done = c.post("/api/polacz", headers=H, json={"wpisy": [other["id"], e["id"]]}).json
    assert done["zdjecia"] == ["01.jpg", "02.txt"] and done["teksty"] == {"02.txt": text}


def test_edit_txt(env):
    c, d = env
    raw = "Żółw\r\nstara".encode("cp1250")
    e = c.post("/api/wpisy", headers=H, data={"zdjecia": [(io.BytesIO(raw), "Lista zakupów.txt"), (img(), "a.jpg")]}).json
    url = f"/api/wpisy/{e['id']}/zdjecia/01.txt"
    r = c.get(url + "?r=org&pobierz")
    assert r.data == raw and "attachment" in r.headers["Content-Disposition"] and "Lista%20zakup%C3%B3w.txt" in r.headers["Content-Disposition"]

    def edit(text, base, url=url):
        return c.put(url, headers=H, json={"tekst": text, "baza": base}).status_code

    assert edit("# Żółw\n**nowa**", "Żółw\nstara") == 200
    assert next((d / "wpisy").iterdir()).joinpath("01.txt").read_bytes() == "# Żółw\n**nowa**".encode()
    assert len(ls(c, q="nowa")["wpisy"]) == 1 and not ls(c, q="stara")["wpisy"]
    assert edit("inna", "Żółw\nstara") == 409 and edit("# Żółw\n**nowa**", "cokolwiek") == 200
    assert edit("a" * (1024 * 1024 + 1), "# Żółw\n**nowa**") == 400
    assert edit("x", "", url.replace("01.txt", "02.jpg")) == 404 and edit("x", "", url.replace("01.txt", "notatka.md")) == 404
    assert c.get(f"/api/wpisy/{e['id']}").json["teksty"]["01.txt"] == "# Żółw\n**nowa**"


def test_download_single(env):
    c, _ = env
    raw = img().getvalue()
    e = c.post("/api/wpisy", headers=H, data={"zdjecia": [(io.BytesIO(raw), "IMG_1.jpg")]}).json
    url = f"/api/wpisy/{e['id']}/zdjecia/01.jpg?r=org&pobierz"
    assert f"{e['id']}-01.jpg" in c.get(url).headers["Content-Disposition"]
    put(c, e["id"], tekst="Paragon: Lidl", baza="")
    r = c.get(url)
    assert r.data == raw and "Paragon Lidl.jpg" in r.headers["Content-Disposition"]


def twins(c, n):
    """Czeka, aż wątek w tle znajdzie n grup."""
    for _ in range(100):
        if ls(c)["duplikaty"] == n:
            return c.get("/api/duplikaty").json["grupy"]
        time.sleep(.05)
    raise AssertionError(f"grup: {ls(c)['duplikaty']}, a nie {n}")


def send(c, *raws, url="/api/wpisy", **form):
    return c.post(url, headers=H, data={"zdjecia": [(io.BytesIO(r), "a.txt" if r[:1] != b"\xff" else "a.jpg") for r in raws], **form})


def test_repeated_file(env):
    c, d = env
    a, b, x = (img().getvalue() for _ in range(3))
    first = send(c, a).json
    put(c, first["id"], tekst="Chleb", baza="")
    r = send(c, b, a)
    assert r.status_code == 409 and len(ls(c)["wpisy"]) == 1 and not list((d / ".tmp").iterdir())
    assert r.json["duplikaty"] == [{"pozycja": 1, "id": first["id"], "tytul": "Chleb", "data": first["data"][:10], "kosz": False, "archiwum": False}]
    assert send(c, b, b).json["duplikaty"] == [{"pozycja": 1, "id": None}]
    url = f"/api/wpisy/{first['id']}/zdjecia"
    assert send(c, x, a, url=url).status_code == 409
    assert c.get(f"/api/wpisy/{first['id']}").json["zdjecia"] == ["01.jpg"]  # nic nie zostało dołożone
    assert send(c, x, url=url).json["zdjecia"] == ["01.jpg", "02.jpg"]
    c.delete(f"/api/wpisy/{first['id']}", headers=H)
    assert send(c, a).json["duplikaty"][0]["kosz"] is True
    assert send(c, a, mimo_to="1").status_code == 201
    c.post(f"/api/wpisy/{first['id']}/przywroc", headers=H)
    time.sleep(.3)
    twins(c, 0)  # świadomie dodana kopia nie jest zgłaszana


RECEIPT = """Sklep pod Lipą, ulica Kwiatowa, Warszawa
Paragon fiskalny {day} wydruk {no}
Mleko 3.49 Chleb żytni 6.99 Masło 7.89
Suma 18.37 podatek 3.44 karta płatnicza
Dziękujemy zapraszamy ponownie kasa 77"""


def test_similar_text(env):
    c, d = env
    text = RECEIPT.format(day="2026-12-03", no=5012)
    ids = [send(c, t.encode()).json["id"] for t in (
        text, text.replace("Kwiatowa", "Kwiat0wa") + "\n", RECEIPT.format(day="2026-12-10", no=5077), "Suma 18.37")]
    send(c, b"Suma 18.37 ")  # za krótkie, żeby zgadywać
    group, = twins(c, 1)
    assert group["rodzaj"] == "tresc" and [e["id"] for e in group["wpisy"]] == ids[:2]
    c.delete(f"/api/wpisy/{ids[1]}", headers=H)
    twins(c, 0)
    c.post(f"/api/wpisy/{ids[1]}/przywroc", headers=H)
    group, = twins(c, 1)
    put(c, ids[0], tekst="Zakupy", baza="")  # zmiana nazwy katalogu nic nie gubi
    twins(c, 1)
    files = [[e["id"], e["plik"]] for e in group["wpisy"]]
    assert c.post("/api/duplikaty", headers=H, json={"pliki": [["00000000", "01.txt"]]}).status_code == 404
    assert c.post("/api/duplikaty", headers=H, json={"pliki": files}).status_code == 200
    twins(c, 0)
    again = create_app(d, d.parent / "c").test_client()  # po restarcie też nie wraca
    time.sleep(.3)
    twins(again, 0)


def test_old_repeats_and_ocr(tmp_path):
    d = tmp_path / "d"
    raw = img().getvalue()
    for i in range(3):  # wrzucone, zanim apka umiała ostrzegać
        entry = d / f"wpisy/2026-12-27 120{i} [0000000{i}]"
        entry.mkdir(parents=True)
        (entry / "01.jpg").write_bytes(raw)
    c = create_app(d, tmp_path / "c", lambda *_: RECEIPT.format(day="2026-12-03", no=5012)).test_client()
    group, = twins(c, 1)
    assert group["rodzaj"] == "plik" and len(group["wpisy"]) == 3
    c.delete("/api/wpisy/00000001", headers=H)
    c.delete("/api/wpisy/00000002", headers=H)
    twins(c, 0)
    add(c)  # inne zdjęcie tego samego
    c.put("/api/ustawienia", headers=H, json={"ocr": True})
    group, = twins(c, 1)
    assert group["rodzaj"] == "tresc" and len(group["wpisy"]) == 2
    c.put("/api/ustawienia", headers=H, json={"ocr": False})
    twins(c, 0)


def xlsx(*sheets):
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, rows in sheets:
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    b = io.BytesIO()
    book.save(b)
    return b.getvalue()


def test_excel(tmp_path):
    d = tmp_path / "d"
    c = create_app(d, tmp_path / "c", lambda *_: "napis").test_client()

    def send(*files, url="/api/wpisy"):
        return c.post(url, headers=H, data={"zdjecia": [(io.BytesIO(raw), name) for raw, name in files]})

    # jeden PDF i dziewięć Exceli w jednym wpisie
    books = [(xlsx(("Styczeń", [["Prąd", 1200.0, None], [], [datetime(2026, 1, 5), i + .1 + .2]]), ("Pusty", [])), f"Koszty {i}.XLSX") for i in range(8)]
    old = (Path(__file__).parent / "stary.xls").read_bytes()
    files = [(text_pdf("Umowa").getvalue(), "Umowa najmu.pdf"), *books, (old, "Żółte.xls")]
    r = send(*files)
    assert r.status_code == 201, r.json
    e = r.json
    assert e["zdjecia"] == ["01.pdf", *(f"{i:02d}.xlsx" for i in range(2, 10)), "10.xls"]
    assert e["arkusze"]["02.xlsx"] == [{"nazwa": "Styczeń", "wiersze": [["Prąd", "1200"], ["2026-01-05", "0.3"]], "wiecej": False}]
    assert e["arkusze"]["10.xls"][0]["wiersze"] == [["Żarówka", "12.5"], ["2026-12-05", "1200"]]
    url = f"/api/wpisy/{e['id']}"
    z = zipfile.ZipFile(io.BytesIO(c.get(f"{url}/zip").data))
    assert [(z.read(n), n.lower()) for n in z.namelist()] == [(raw, name.lower()) for raw, name in files]
    for q in ("zarowka", "prad 1200", "koszty 3"):  # treść i nazwa pliku, bez OCR
        assert [x["id"] for x in ls(c, q=q)["wpisy"]] == [e["id"]], q
    r = c.get(f"{url}/zdjecia/02.xlsx")
    assert r.data == books[0][0] and "Koszty 0.xlsx" in r.headers["Content-Disposition"] and "attachment" in r.headers["Content-Disposition"]
    assert c.post(f"{url}/obroc", headers=H, json={"plik": "02.xlsx"}).status_code == 404
    c.put("/api/ustawienia", headers=H, json={"ocr": True})
    assert c.get("/api/ustawienia").json["zdjecia"] == 1  # tylko PDF trafia do OCR

    # nazwa idzie za plikiem przy wydzielaniu i łączeniu, a powtórka nazwy nie nadpisuje pliku w ZIP-ie
    assert "03.xlsx" not in c.post(f"{url}/rozdziel", headers=H, json={"plik": "03.xlsx"}).json["nazwy"]
    part = next(x for x in ls(c)["wpisy"] if x["id"] != e["id"])
    assert part["podglad"].startswith("Styczeń\nPrąd\t1200")
    other = send((xlsx(("A", [["inne"]])), "Koszty 1.xlsx")).json
    done = c.post("/api/polacz", headers=H, json={"wpisy": [other["id"], part["id"]]}).json
    assert done["nazwy"] == {"01.xlsx": "Koszty 1", "02.xlsx": "Koszty 1"}
    z = zipfile.ZipFile(io.BytesIO(c.get(f"/api/wpisy/{done['id']}/zip").data))
    assert z.namelist() == ["Koszty 1.xlsx", "02 Koszty 1.xlsx"]

    # plik z hasłem (kontener OLE) przechowujemy bez podglądu; udawany Excel odpada
    locked = send((b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600, "tajne.xlsx")).json
    assert locked["arkusze"] == {"01.xlsx": []} and locked["podglad"] == "tajne"
    for raw in (b"<table></table>", b"PK\x03\x04zepsuty"):
        assert send((raw, "a.xls")).status_code == 400
    big = send((xlsx(("A", [[i] for i in range(300)])), "big.xlsx")).json["arkusze"]["01.xlsx"][0]
    assert len(big["wiersze"]) == 200 and big["wiecej"]


def zipped(*files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:  # bez kompresji, jak nasz własny "Pobierz wszystko"
        for name, raw in files:
            z.writestr(name, raw)
    return b.getvalue()


def test_archive(env):
    c, d = env
    c.post("/api/foldery", headers=H, json={"sciezka": "Auto"})
    kept, i = add(c)["id"], add(c, "Auto", n=2)["id"]
    put(c, kept, tekst="Umowa nowa", baza="")
    assert ls(c)["opisac"] == 1
    assert put(c, i, archiwum=True).json["folder"] == "Auto"
    s = ls(c)
    assert [e["id"] for e in s["wpisy"]] == [kept]
    assert (s["wszystkie"], s["opisac"], s["archiwum"], s["foldery"][0]["ile"]) == (1, 0, 1, 0)
    assert ls(c, widok="folder", folder="Auto")["wpisy"] == ls(c, widok="opisac")["wpisy"] == []
    assert [e["id"] for e in ls(c, widok="archiwum")["wpisy"]] == [i]
    # szukanie znajduje też archiwum, ale na końcu; w Archiwum szuka tylko tam
    put(c, i, tekst="Umowa stara", baza="")
    assert [e["id"] for e in ls(c, q="umowa")["wpisy"]] == [kept, i]
    assert [e["id"] for e in ls(c, q="umowa", widok="archiwum")["wpisy"]] == [i]
    r = c.delete("/api/foldery?sciezka=Auto", headers=H)
    assert r.status_code == 409 and "Archiwum" in r.json["blad"]
    # wydzielona strona i powrót z kosza zostają w archiwum
    c.post(f"/api/wpisy/{i}/rozdziel", headers=H, json={"plik": "02.jpg"})
    assert ls(c)["archiwum"] == 2 and ls(c)["wszystkie"] == 1
    c.delete(f"/api/wpisy/{i}", headers=H)
    c.post(f"/api/wpisy/{i}/przywroc", headers=H)
    assert ls(c)["archiwum"] == 2
    # łączenie: decyduje pierwszy wpis, a po dołączonym nie zostaje katalog
    c.post("/api/polacz", headers=H, json={"wpisy": [kept, i]})
    assert (ls(c)["wszystkie"], ls(c)["archiwum"], ls(c)["kosz"]) == (1, 1, 0)
    other = ls(c, widok="archiwum")["wpisy"][0]["id"]
    put(c, other, archiwum=False)
    assert (ls(c)["wszystkie"], ls(c)["archiwum"], ls(c)["opisac"]) == (2, 0, 1)


def test_zip(env):
    c, d = env
    pdf = text_pdf("Umowa najmu mieszkania").getvalue()
    raw = zipped(("umowa.pdf", pdf), ("zdjęcia/", b""), ("zdjęcia/płot.jpg", b"x" * 10), ("__MACOSX/._a", b""))
    r = c.post("/api/wpisy", headers=H, data={"archiwum": "1", "zdjecia": [(io.BytesIO(raw), "Stary dysk.ZIP")]})
    assert r.status_code == 201, r.json
    e = r.json
    assert e["zdjecia"] == ["01.zip"] and e["archiwum"] and not e["do_opisania"] and e["nazwa"] == "Stary dysk.zip"
    assert e["spisy"]["01.zip"] == {"pliki": [["umowa.pdf", len(pdf)], ["zdjęcia/płot.jpg", 10]], "ile": 2, "bajty": len(pdf) + 10}
    assert ls(c)["wpisy"] == []
    for q in ("plot", "stary dysk"):
        assert [x["id"] for x in ls(c, q=q)["wpisy"]] == [e["id"]], q
    url = f"/api/wpisy/{e['id']}"
    for size in ("org", "duze"):
        r = c.get(f"{url}/zdjecia/01.zip?r={size}")
        assert r.data == raw and "attachment" in r.headers["Content-Disposition"]
    assert zipfile.ZipFile(io.BytesIO(c.get(f"{url}/zip").data)).read("Stary dysk.zip") == raw
    # ten sam plik jest zatrzymywany, uszkodzony i udawany odpadają
    r = c.post("/api/wpisy", headers=H, data={"zdjecia": [(io.BytesIO(raw), "b.zip")]})
    assert r.status_code == 409 and r.json["duplikaty"][0]["archiwum"]
    for bad in (raw[:-30], b"PK\x03\x04zepsuty", b"tekst"):
        assert c.post("/api/wpisy", headers=H, data={"zdjecia": [(io.BytesIO(bad), "a.zip")]}).status_code == 400


def test_zip_polish_names(tmp_path):
    for encoding in ("utf-8", "cp852"):  # bez znacznika UTF-8 w nagłówku
        name = "żółw.txt".encode(encoding)
        path = tmp_path / "a.zip"
        path.write_bytes(zipped(("X" * len(name), b"1")).replace(b"X" * len(name), name))
        assert module.zip_list(path) == [("żółw.txt", 1)], encoding
