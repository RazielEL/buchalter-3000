import io
import json
import re
import sys
import time
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent.parent))
from app import OCR_EXTRA, create_app
import app as module

H = {"X-Buchalter": "1"}


@pytest.fixture
def env(tmp_path):
    return create_app(tmp_path / "d", tmp_path / "c").test_client(), tmp_path / "d"


def img(fmt="JPEG", size=(800, 600), **kw):
    b = io.BytesIO()
    Image.new("RGB", size, "red").save(b, fmt, **kw)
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
