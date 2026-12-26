# TrickPDF

A lightweight PDFGear-style PDF editor for Windows.

## Features

**View and find**
- Open / view PDFs (drag & drop), page thumbnails, bookmarks panel, zoom, fit width, go to page (Ctrl+G)
- **Ctrl+F** find with live highlights (match case, whole word, F3 / Shift+F3)
- Open recent files, new blank PDF (Ctrl+N), print (Ctrl+P)

**Edit text**
- **✏ Edit Text** (Ctrl+T, or double-click any text): click a paragraph and type. The whole paragraph
  opens for editing, and when you press Enter the text flows over its lines again the way the
  original program laid it out: same width, line spacing and alignment (including justified text),
  in the text's own font, size and colour. Shift+Enter starts a new line; Esc cancels.
  A small change that fits on its line leaves every other word exactly where it was.
  The edited text still searches and copies as normal text.
- **Letters the document's font doesn't include**: PDFs often carry only the letters they use.
  TrickPDF takes a new letter from the same font installed in Windows. If that font isn't
  installed, it asks you to choose the font file (and remembers it), so the letter is still in the
  exact same font.
- If the new text needs more lines than the paragraph has and would run into what's below it,
  TrickPDF asks before applying it.
- **Delete this / Delete all**: actually removes the matched text from the PDF (Ctrl+Shift+Delete)
- **Replace all**: swap a word or phrase for new text, in the original font
- **Highlight all**: add real highlight annotations to every match
- Remove a list of words everywhere in one go

**Remove logos and watermarks**
- **✂ Remove Logo** (Ctrl+Shift+L): point at a logo, watermark, picture, drawing or line of text and
  it's marked in red; click to remove it. Or drag a box around several pieces.
- If things overlap, pick which one from the list. Remove only that one, every copy on the page, the
  same spot on every page, or every copy in the document (or just the pages you type).
- The thing itself is deleted from the page, so text above or below a watermark stays as it was.
- On a scanned page the logo is part of the picture: drag a box and choose **Wipe this area** to
  fill it with the colour around it. Text inside that box goes too.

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
- Merge PDFs and images (PNG, JPG…) into one PDF, in any order; split a PDF (every N pages, each page, or custom ranges)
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
From the **Releases** page (built automatically on every push to `main`):

- **TrickPDF-Setup.exe** (recommended): installs TrickPDF like any Windows app, with a Start menu
  entry, its own taskbar icon you can pin, an optional desktop shortcut, and "Open with" for PDF
  files. Uninstall it from Settings → Apps.
- **TrickPDF.exe**: a portable copy that runs without installing. It takes a few seconds to start.

Windows may say "Windows protected your PC" because the app isn't signed: choose **More info**,
then **Run anyway**.

TrickPDF keeps itself up to date: it looks for a new build when it starts and every few hours,
downloads it in the background and installs it when you close the app (or straight away with
**Restart and update**). Turn this off, or check by hand, in the **More** menu. If it's installed
for all users, it only installs when you press the button, since Windows asks for an administrator.

## Run from source
```
pip install -r requirements.txt
python trickpdf.py [file.pdf]
```

Note: PyMuPDF is AGPL-licensed. That's fine for personal and in-house use; get a commercial PyMuPDF licence before you sell this app.
