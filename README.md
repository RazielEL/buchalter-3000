# Buchalter 3000

A photo, a note, a folder. That's it.

A tiny self-hosted web app for things you want to find later: receipts, labels, warranty cards, cooking instructions. Snap a photo, write a line about it, search for it next month.

> **Why?** I threw away the bread packaging. Again. Then I burned the bread, because the instructions were on the packaging. Now they're on my phone.

![A photo with its note](docs/entry.png)

![All entries, grouped by month](docs/list.png)

## What it does

- **Upload from any browser.** Phone camera, gallery, drag and drop, or paste. HEIC works too.
- **PDFs**, with a preview of every page next to your note.
- **Text files** (`.txt`), always searchable and editable in the app. Headings, bold, italics and lists use simple Markdown, with a cheat sheet above the editor.
- **Excel files** (`.xls`, `.xlsx`, `.xlsm`), shown as tables and always searchable. File names are kept, also in the ZIP.
- **ZIP files**, kept whole. You see the list of files inside, and search finds their names.
- **Archive** for things you keep just in case. They stay out of the main list and the "To describe" queue, but search still finds them. Files added while the Archive is open go straight there.
- **Several pages, one entry.** Upload many files and choose: one document or separate entries. Changed your mind? Split off a page, or merge entries one set after another without leaving the list.
- **Rotate or remove** a single page. Photos and PDFs are never re-encoded, and removed pages go to the trash.
- **Download an entry**: a single file as it is, several files as a ZIP with your note, ready to send to an insurer.
- **"To describe" queue.** No time to write now? The photo waits for you there. Go through a big batch one by one: describe, skip or trash, and the next one opens.
- **Search as you type.** Finds words in notes and folder names, ignores accents, and understands dates: `december`, `12/26`, `26.12.2026`, `yesterday`.
- **Duplicate warning.** Adding a file you already have? The app asks first. Another photo of the same receipt shows up under **Duplicates** once OCR has read it. Nothing is removed without you.
- **Folders** and subfolders, only if you want them. **Trash** with restore, emptied only when you say so.
- **No database.** Your folders in the app are real folders on disk.
- **One shared password**, optional.
- **Who added it.** Add the people in your home, give each a color, and pick who uses which device. Search by name too. Labels only, not accounts.
- **English, Polish, Spanish and Ukrainian** interface.
- **Search text inside photos** (OCR), off by default.

What it doesn't do, on purpose: tags, accounts, dashboards, statistics, mobile apps.

## Install

You need Docker with Compose.

```sh
git clone https://github.com/RazielEL/buchalter-3000.git
cd buchalter-3000
cp .env.example .env    # set your time zone
mkdir -p dane           # must be writable by uid 1000
docker compose up -d --build
```

Open `http://your-server:8091`.

Use it on your home network or over a VPN. The app speaks plain HTTP, so put it behind an HTTPS reverse proxy if you need more than that.

**Update:** `git pull && docker compose up -d --build`

## Password

There is none until you set one in **Settings → Password**. Until then, anyone on your network can open the app.

You can also type a password in plain text into `dane/haslo.txt`. It works right away, and the app replaces it with a hash on the next visit. Forgot it? Type a new one there. An empty or missing file means no password.

## Search text in photos (OCR)

Turn it on in **Settings → Preferences**. The app then reads your photos in the background and includes that text in search. Your notes are never changed and photos never leave your server.

Polish and English are built in. To add another language, pick it in **Settings → Preferences**. The app downloads it once from the [Tesseract project](https://github.com/tesseract-ocr/tessdata_fast) and re-reads your photos.

Language not on the list, or no internet on the server? Put its `.traineddata` file into `dane/jezyki-ocr/` and restart the container.

## Your data

Everything lives in `dane/`. Back up that one directory.

```
dane/wpisy/Kitchen/Bread/2026-12-26 1759 Bread – baking [e4044f6e]/
    01.jpg         the photo (or 01.pdf, 01.txt, 01.xlsx, 01.zip)
    notatka.md     your note
    .autor         who added it, if you use names
    .archiwum      empty marker, if the entry is in the Archive
    .nazwy.json    original names of documents
    .obrot.json    rotation, if you turned a page
    .ocr.json      text read from the photo, if OCR is on
```

`dane/.nie-duplikaty.json` remembers the pairs you marked as not duplicates.

You can browse it without the app. Just keep the code in `[...]`: that is how the app recognizes an entry.

## Development

```sh
pip install -r requirements.txt pytest
pytest
python app.py    # http://localhost:3000
```

Python, Flask and plain JavaScript, no build step. The source strings and comments are in Polish; translations are in `static/i18n.js`.

## License

[MIT](LICENSE)
