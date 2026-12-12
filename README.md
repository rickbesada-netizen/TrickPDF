# TrickPDF

A lightweight PDFGear-style PDF editor for Windows.

## Features

**View and find**
- Open / view PDFs (drag & drop), page thumbnails, bookmarks panel, zoom, fit width, go to page (Ctrl+G)
- **Ctrl+F** find with live highlights (match case, whole word, F3 / Shift+F3)
- Open recent files, new blank PDF (Ctrl+N), print (Ctrl+P)

**Edit text**
- **Delete this / Delete all**: actually removes the matched text from the PDF (Ctrl+Shift+Delete)
- **Replace all**: swap a word or phrase for new text
- **Highlight all**: add real highlight annotations to every match
- Remove a list of words everywhere in one go

**Annotate** (tool column on the right)
- Highlight, underline, strike-through, sticky notes, text boxes
- Rectangles, ellipses, arrows, freehand drawing
- Stamps (Approved, Draft, Confidential… or your own text)
- **Sign**: draw your signature once, then click to place it
- Place pictures, erase annotations
- **Select**: drag an annotation to move it; double-click to change its text, colour or opacity, or delete it
- Flatten annotations into the page

**Pages**
- Organize pages (Ctrl+Shift+O): a grid to drag pages into order, rotate, delete or reverse
- Drag thumbnails to reorder; right-click a thumbnail to rotate, duplicate, insert or delete
- Rotate, delete, extract, duplicate and crop pages; insert blank pages or another PDF
- Merge PDFs, split a PDF (every N pages, each page, or custom ranges)
- Watermark, header & footer, page numbers ({page}, {total}, {date}, {name})
- Bookmarks: add, rename, delete

**Convert**
- PDF → Word (.docx), Excel (tables, .xlsx), HTML, text / Markdown, PNG images
- Word / Excel / PowerPoint → PDF (uses Microsoft Office or LibreOffice if installed)
- Text / HTML → PDF, images → PDF
- **OCR**: make a scanned PDF searchable (needs the free [Tesseract OCR](https://github.com/UB-Mannheim/tesseract/wiki) language files)
- **Extract text**: whole document, current page or a page range → .docx / .txt / .md
- **Extract matches**: every line containing your search → separate document, grouped by page

**Document**
- Compress, password protect / remove password
- Document properties (title, author, subject, keywords), file attachments
- Undo (Ctrl+Z), Save (Ctrl+S), Save As

## Download
Grab `TrickPDF.exe` from the **Releases** page (built automatically on every push to `main`).

## Run from source
```
pip install -r requirements.txt
python trickpdf.py [file.pdf]
```

Note: PyMuPDF is AGPL-licensed. That's fine for personal and in-house use; get a commercial PyMuPDF licence before you sell this app.
