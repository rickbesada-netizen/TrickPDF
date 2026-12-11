# TrickPDF

A lightweight PDFGear-style PDF editor for Windows.

## Features
- Open / view PDFs (drag & drop), page thumbnails, zoom, fit width
- **Ctrl+F** find with live highlights (match case, whole word, F3 / Shift+F3)
- **Delete this / Delete all**: actually removes the matched text from the PDF (Ctrl+Shift+Delete)
- **Replace all**: swap a word or phrase for new text
- **Highlight all**: add real highlight annotations to every match
- **Extract text**: whole document, current page or a page range → .docx / .txt / .md
- **Extract matches**: every line containing your search → separate document, grouped by page
- Remove a list of words everywhere in one go
- Rotate, delete and extract pages, merge PDFs
- Export pages as PNG, images → PDF, compress, password protect / remove password
- Undo (Ctrl+Z), Save (Ctrl+S), Save As

## Download
Grab `TrickPDF.exe` from the **Releases** page (built automatically on every push to `main`).

## Run from source
```
pip install -r requirements.txt
python trickpdf.py [file.pdf]
```

Note: PyMuPDF is AGPL-licensed. That's fine for personal and in-house use; get a commercial PyMuPDF licence before you sell this app.
