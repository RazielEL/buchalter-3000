# Buchalter 3000

Zdjęcie, notatka, folder. Prosta apka webowa na własny serwer.

*A tiny self-hosted web app: upload a photo, write a note next to it, find it later. No database, just files. The UI speaks Polish, English, Spanish and Ukrainian.*

![Zdjęcie i notatka obok siebie](docs/wpis.png)

![Lista wpisów według miesięcy](docs/lista.png)

1. Dodaj zdjęcie z telefonu albo komputera.
2. Czeka w „Do opisania”, aż dopiszesz notatkę.
3. Znajdź je później, wpisując dowolne słowo z notatki.

## Start

```sh
git clone https://github.com/RazielEL/buchalter-3000.git && cd buchalter-3000
cp .env.example .env   # strefa czasowa
mkdir -p dane          # właściciel: uid 1000
docker compose up -d --build
```

Apka działa na porcie 8091. Używaj jej tylko w sieci domowej albo przez VPN: bez HTTPS hasło idzie siecią otwartym tekstem.

## Hasło

Jedno dla wszystkich. Ustawisz je i zmienisz w apce: **Ustawienia**. Dopóki go nie ma, apka jest otwarta.

Można też wpisać je zwykłym tekstem do `dane/haslo.txt`. Działa od razu, a przy pierwszym wejściu apka zamieni tekst na hash.
Zapomniane hasło: wpisz tam nowe. Pusty plik albo jego brak oznacza apkę bez hasła.

## Szukanie po dacie

`grudzień`, `26 grudnia`, `26.12`, `26.12.2026`, `12.2026`, `2026-12`, `2026`, `wczoraj`; także z tekstem: `paragon grudzień`.
Data wpisu pochodzi ze zdjęcia (EXIF) i można ją zmienić.

## Tekst ze zdjęć (OCR)

Domyślnie wyłączony. Włączysz go w **Ustawieniach**: apka odczyta w tle tekst ze zdjęć (polski i angielski) i będzie go przeszukiwać.
Działa w tym samym kontenerze (Tesseract), nic nie wysyła na zewnątrz i nie zmienia notatek. Wynik leży obok zdjęcia w `.ocr.json`.

## Języki

Polski, English, Español, Українська. Na start apka bierze język przeglądarki, a w **Ustawieniach** zmienisz go osobno dla każdego urządzenia.
Tłumaczenia są w `static/i18n.js`.

## Dane

Nie ma bazy danych. Foldery w apce to foldery na dysku:

```
dane/wpisy/Kuchnia/Chleb/2026-12-26 1759 Chleb – pieczenie [e4044f6e]/
    01.jpg
    notatka.md
```

Backup to kopia katalogu `dane/`. Nie usuwaj kodu w nawiasie `[...]` z nazwy wpisu, bo po nim apka go rozpoznaje.

## Testy

```sh
pip install -r requirements.txt pytest && pytest
```

## Licencja

[MIT](LICENSE)
