"""TrickPDF - a lightweight PDFGear-style PDF editor.

Features
- Open / view PDFs (drag & drop), thumbnails, zoom, page navigation
- Edit Text: change any text in place, in its own font, size and colour;
  whole paragraphs reflow across their lines (written into the page, not on top)
- Ctrl+F find with live highlights, next / previous
- Delete matches (true removal of the text, not a white box on top),
  delete current match, replace matches with new text, highlight matches
- Remove Logo / Mark: click a logo, watermark, picture or line (or drag a box) and
  remove just that, once or on every page, without touching what is around it
- Extract text (whole document, page range, or only the lines that match
  a search) into a separate .txt / .docx / .md document
- Page tools: rotate, delete, extract pages to new PDF, merge PDFs,
  export pages as images, images -> PDF, compress, password protect
- Annotate toolbar: highlight, underline, strike-through, sticky notes,
  text boxes, rectangles, ellipses, arrows, freehand drawing, stamps, erase
- Page Tools: watermark, header & footer, page numbers, split PDF,
  insert blank page / another PDF, rotate left
- Drag thumbnails to reorder pages; right-click a thumbnail for page actions
- Updates itself: finds new builds, downloads them and installs them
- Undo (Ctrl+Z), Save (Ctrl+S), Save As
"""

import datetime
import difflib
import faulthandler
import html
import io
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import traceback
import zipfile
from types import SimpleNamespace

import pymupdf

import pdfobjects
import updater
from PySide6.QtCore import (Qt, QBuffer, QByteArray, QIODevice, QPointF, QRectF,
                            QSettings, QSize, QTimer)
from PySide6.QtGui import (QAction, QActionGroup, QColor, QFontDatabase, QIcon, QImage,
                           QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF, QShortcut, QTransform)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QColorDialog, QDialog,
    QDialogButtonBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem,
    QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressDialog, QPushButton, QComboBox,
    QRadioButton,
    QScrollArea, QSizePolicy, QSplitter, QStatusBar, QTabWidget, QToolBar,
    QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QSpinBox,
)

APP_NAME = "TrickPDF"
VERSION = "2.5.1"
MAX_UNDO = 25
MAX_UNDO_BYTES = 300 * 1024 * 1024  # undo keeps whole copies of the file: big files get fewer steps
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp")
IMAGE_FILTER = "*" + " *".join(IMAGE_EXT)

# (key, toolbar label, tooltip) for the Annotate toolbar
ANNOT_TOOLS = [
    ("browse", "🖐 Browse", "Scroll and read (double-click text or an annotation to edit it)"),
    ("select", "➤ Select", "Drag an annotation to move it; double-click to edit or delete it"),
    ("edittext", "✏ Edit Text", "Click any text to change it, in its own font, size and colour; paragraphs reflow"),
    ("remove", "✂ Remove Logo", "Click a logo, watermark, picture or line to remove it, or drag a box around it"),
    ("highlight", "🖍 Highlight", "Drag across text to highlight it"),
    ("underline", "U̲nderline", "Drag across text to underline it"),
    ("strike", "S̶trike", "Drag across text to strike it through"),
    ("note", "🗒 Note", "Click to add a sticky note"),
    ("textbox", "T Text box", "Click (or drag a box) and type text onto the page"),
    ("rect", "▭ Box", "Drag to draw a rectangle"),
    ("ellipse", "◯ Ellipse", "Drag to draw an ellipse"),
    ("arrow", "↗ Arrow", "Drag to draw an arrow"),
    ("ink", "✎ Draw", "Draw freehand"),
    ("stamp", "🔖 Stamp", "Click to place the stamp chosen below"),
    ("sign", "✍ Sign", "Click (or drag a box) to place your signature"),
    ("image", "🖼 Image", "Click (or drag a box) to place a picture"),
    ("erase", "⌫ Erase", "Click an annotation to remove it"),
]
DEFAULT_COLORS = {"highlight": (255, 220, 0), "underline": (47, 111, 235),
                  "note": (255, 200, 0)}
# Stamps are bordered FreeText annotations: PDF /Stamp annotations lose their
# shape when turned to match a rotated page. The stamp box is editable.
STAMPS = ["APPROVED", "DRAFT", "CONFIDENTIAL", "FINAL", "NOT APPROVED", "FOR COMMENT",
          "RECEIVED", "PAID", "VOID", "COPY", "SIGN HERE", "TOP SECRET"]
# Header/footer slots: key = (t|b)(l|c|r)
HF_SLOTS = [("tl", "Header left"), ("tc", "Header centre"), ("tr", "Header right"),
            ("bl", "Footer left"), ("bc", "Footer centre"), ("br", "Footer right")]

STYLE = """
QWidget { background:#1e1f24; color:#e6e6e6; font-size:13px; }
QToolBar { background:#26282e; border:none; padding:4px; spacing:4px; }
QToolButton { padding:6px 10px; border-radius:6px; }
QToolButton:hover { background:#3a3d46; }
QToolButton:checked { background:#2f6feb; color:white; }
QToolBar#annotate QToolButton { padding:5px 7px; min-width:84px; }
QPushButton { background:#33363e; border:1px solid #444852; padding:5px 12px; border-radius:6px; }
QPushButton:hover { background:#3f434d; }
QPushButton#danger { background:#b3261e; border-color:#d03a30; color:white; font-weight:600; }
QPushButton#danger:hover { background:#cc3328; }
QPushButton#accent { background:#2f6feb; border-color:#4b84f0; color:white; }
QLineEdit, QSpinBox, QComboBox { background:#2a2c33; border:1px solid #444852; padding:5px; border-radius:6px; }
QListWidget { background:#23252b; border:none; }
QListWidget::item:selected { background:#2f6feb; border-radius:6px; }
QScrollArea { background:#15161a; border:none; }
QStatusBar { background:#26282e; }
#findbar { background:#26282e; border-bottom:1px solid #3a3d46; }
#updatebar { background:#1f3a6e; }
#updatebar QLabel { background:transparent; }
#page { background:white; }
"""


# ----------------------------------------------------------------- helpers
def pix_to_qimage(pix):
    fmt = QImage.Format_RGBA8888 if pix.alpha else QImage.Format_RGB888
    return QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy()


def write_text_document(path, title, blocks):
    """blocks: list of (heading, text). Writes .txt, .md or .docx."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".docx":
        try:
            import docx  # python-docx
        except ImportError:
            raise RuntimeError("python-docx is not installed; save as .txt instead")
        d = docx.Document()
        d.add_heading(title, level=1)
        for heading, text in blocks:
            if heading:
                d.add_heading(heading, level=2)
            for line in text.splitlines():
                d.add_paragraph(line)
        d.save(path)
        return
    md = ext == ".md"
    with open(path, "w", encoding="utf-8") as f:
        f.write(("# " if md else "") + title + "\n\n")
        for heading, text in blocks:
            if heading:
                f.write("## " + heading if md else "===== " + heading + " =====")
                f.write("\n\n")
            f.write(text.rstrip() + "\n\n")


def parse_ranges(spec, count):
    """'1-3,5,8-' -> zero-based page list."""
    pages = []
    for part in spec.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            a = int(a) if a else 1
            b = int(b) if b else count
            pages.extend(range(a - 1, b))
        else:
            pages.append(int(part) - 1)
    return [p for p in dict.fromkeys(pages) if 0 <= p < count]


def split_groups(mode, count, every, spec):
    """Page groups for Split PDF: 0 = every N pages, 1 = each page, 2 = 'a-b; c-d' ranges."""
    if mode == 0:
        return [list(range(i, min(i + every, count))) for i in range(0, count, every)]
    if mode == 1:
        return [[i] for i in range(count)]
    return [g for g in (parse_ranges(part, count) for part in spec.split(";")) if g]


def fill_tokens(template, page, total, name):
    today = datetime.date.today().isoformat()
    return (template.replace("{page}", str(page)).replace("{total}", str(total))
            .replace("{date}", today).replace("{name}", name))


def put_text(page, point, text, fontsize, color, opacity=1.0, angle=0.0):
    """Write text at a point given as seen on screen (rotated page), upright for the reader.

    PyMuPDF places page content in unrotated page coordinates, so the point is
    derotated and the text counter-rotated by the page's /Rotate.
    `angle` turns the text counter-clockwise, in degrees, as seen on screen.
    """
    pt = pymupdf.Point(point) * page.derotation_matrix
    morph = (pt, pymupdf.Matrix(angle)) if angle else None  # positive = anticlockwise on screen
    page.insert_text(pt, text, fontsize=fontsize, fontname="helv", color=color,
                     fill_opacity=opacity, rotate=page.rotation, morph=morph)


def add_watermark(page, text, fontsize, color, opacity, angle):
    """Centre `text` on the page, turned `angle` degrees counter-clockwise."""
    a = math.radians(angle)
    along = pymupdf.Point(math.cos(a), -math.sin(a))
    down = pymupdf.Point(math.sin(a), math.cos(a))
    w = pymupdf.get_text_length(text, fontname="helv", fontsize=fontsize)
    r = page.rect
    centre = pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
    start = centre - along * (w / 2) + down * (fontsize * 0.35)
    put_text(page, start, text, fontsize, color, opacity, angle)


def add_header_footer(page, texts, fontsize, margin, color):
    """texts: {slot key: already-filled text}; positions are as seen on screen."""
    W, H = page.rect.width, page.rect.height
    for key, t in texts.items():
        if not t:
            continue
        w = pymupdf.get_text_length(t, fontname="helv", fontsize=fontsize)
        x = {"l": margin, "c": (W - w) / 2, "r": W - margin - w}[key[1]]
        y = margin + fontsize if key[0] == "t" else H - margin
        put_text(page, (x, y), t, fontsize, color)


def line_quads(page, rect):
    """One quad per text line, covering the words that touch rect (unrotated coordinates)."""
    sel = pymupdf.Rect(rect.x0 - 1, rect.y0 - 1, rect.x1 + 1, rect.y1 + 1)
    lines = {}
    for x0, y0, x1, y1, _, block, line, _ in page.get_text("words"):
        r = pymupdf.Rect(x0, y0, x1, y1)
        if r.intersects(sel):
            key = (block, line)
            lines[key] = lines[key] | r if key in lines else r
    return [r.quad for r in lines.values()]


def annot_at(page, point):
    """xref of the topmost annotation under an on-screen point, or None."""
    hit = None
    for an in page.annots():
        if point in an.rect * page.rotation_matrix:
            hit = an.xref
    return hit


MOVABLE_BY_RECT = ("Square", "Circle", "FreeText", "Text", "Stamp", "FileAttachment")


def move_annot(page, annot, dx, dy):
    """Shift an annotation by (dx, dy) unrotated page units.

    Returns False for text markup (highlight/underline/strike), which belongs to its text.
    """
    kind = annot.type[1]
    if kind in MOVABLE_BY_RECT:
        annot.set_rect(annot.rect + (dx, dy, dx, dy))
        return True
    if kind not in ("Ink", "Line"):
        return False
    # MuPDF gives these no settable Rect: recreate them at the new place.
    colors, border, opacity = annot.colors, annot.border, annot.opacity
    content, verts, ends = annot.info.get("content", ""), annot.vertices, annot.line_ends
    page.delete_annot(annot)
    if kind == "Ink":
        new = page.add_ink_annot([[(x + dx, y + dy) for x, y in stroke] for stroke in verts])
    else:
        (x0, y0), (x1, y1) = verts[:2]
        new = page.add_line_annot((x0 + dx, y0 + dy), (x1 + dx, y1 + dy))
        if ends:
            new.set_line_ends(*ends)
    new.set_colors(stroke=colors.get("stroke") or None, fill=colors.get("fill") or None)
    if border.get("width"):
        new.set_border(width=border["width"])
    if opacity is not None and 0 <= opacity < 1:
        new.set_opacity(opacity)
    if content:
        new.set_info(content=content)
    new.update()
    return True


def crop_page(page, left, top, right, bottom):
    """Crop margins (points, as seen on screen). False if nothing would be left."""
    r = page.rect
    vis = pymupdf.Rect(r.x0 + left, r.y0 + top, r.x1 - right, r.y1 - bottom)
    if vis.is_empty or vis.width < 10 or vis.height < 10:
        return False
    box = vis * page.derotation_matrix
    off = page.cropbox.tl  # page coordinates start at the current crop box
    page.set_cropbox(pymupdf.Rect(box.x0 + off.x, box.y0 + off.y, box.x1 + off.x, box.y1 + off.y))
    return True


# -------------------------------------------------------------- text editing
# Text is edited in place: its characters are removed from the page content
# (not covered up) and written again in the same font, size and colour.
# A paragraph is the run of evenly spaced, aligned, full lines around the one
# clicked. A change that fits its own line keeps every other character exactly
# where it was; otherwise the text reflows from that line on, over the
# paragraph's own width, line pitch and alignment (justified lines may squeeze
# spaces a little), with letters spaced the way the document spaces them.
# Letters the PDF's copy of a font lacks come from every other copy of that font
# in the document, then the installed font, then a font file the person chooses.
BASE14 = {"helvetica": "helv", "helveticabold": "hebo", "helveticaitalic": "heit",
          "helveticabolditalic": "hebi", "timesroman": "tiro", "timesbold": "tibo",
          "timesitalic": "tiit", "timesbolditalic": "tibi", "courier": "cour",
          "courierbold": "cobo", "courieritalic": "coit", "courierbolditalic": "cobi",
          "symbol": "symb", "zapfdingbats": "zadb"}
# Span flags (PyMuPDF) and character flags (MuPDF)
F_ITALIC, F_SERIF, F_MONO, F_BOLD = 2, 4, 8, 16
CF_FILLED, CF_STROKED = 16, 32
_system_fonts = None


def data_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, APP_NAME)


def font_key(name):
    """Comparable font name: 'ABCDEF+TimesNewRomanPS-BoldMT' and
    'Times New Roman Bold' both give 'timesnewromanbold'."""
    n = re.sub(r"^[A-Z]{6}\+", "", name or "").lower()
    n = re.sub(r"[^a-z0-9]", "", n).replace("oblique", "italic")
    n = re.sub(r"(psmt|mt)$", "", n)
    n = re.sub(r"ps(bold|italic|bolditalic)?$", r"\1", n)
    return re.sub(r"(regular|normal|book)$", "", n)


def load_font_files():
    """Font files the person chose for fonts that are not installed: font_key -> path."""
    try:
        with open(os.path.join(data_dir(), "fontfiles.json"), encoding="utf-8") as fh:
            saved = json.load(fh)
        return {k: v for k, v in saved.items() if isinstance(v, str) and os.path.isfile(v)}
    except (OSError, ValueError, AttributeError):
        return {}


def save_font_files(files):
    try:
        os.makedirs(data_dir(), exist_ok=True)
        with open(os.path.join(data_dir(), "fontfiles.json"), "w", encoding="utf-8") as fh:
            json.dump(files, fh, indent=1)
    except OSError:  # remembered for this session only
        pass


def _font_dirs():
    if sys.platform.startswith("win"):
        dirs = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")]
        if os.environ.get("LOCALAPPDATA"):
            dirs.append(os.path.join(os.environ["LOCALAPPDATA"], "Microsoft", "Windows", "Fonts"))
        return dirs
    if sys.platform == "darwin":
        return ["/System/Library/Fonts", "/Library/Fonts", os.path.expanduser("~/Library/Fonts")]
    return ["/usr/share/fonts", "/usr/local/share/fonts", os.path.expanduser("~/.local/share/fonts")]


def system_fonts():
    """font_key -> installed font file. Indexed once, then cached on disk."""
    global _system_fonts
    if _system_fonts is not None:
        return _system_fonts
    files = []
    for d in _font_dirs():
        for root, _, names in os.walk(d):
            for n in names:
                if n.lower().endswith((".ttf", ".otf", ".ttc")):
                    p = os.path.join(root, n)
                    try:
                        files.append((p, os.path.getsize(p)))
                    except OSError:
                        pass
    sig = f"{len(files)}:{sum(s for _, s in files)}"
    cache = os.path.join(data_dir(), "fonts.json")
    try:
        with open(cache, encoding="utf-8") as fh:
            saved = json.load(fh)
        if saved.get("sig") == sig:
            _system_fonts = saved["fonts"]
            return _system_fonts
    except (OSError, ValueError, AttributeError, KeyError):
        pass
    fonts = {}
    for p, _ in sorted(files):
        try:
            fonts.setdefault(font_key(pymupdf.Font(fontfile=p).name), p)
        except Exception:  # unreadable or unsupported font file
            continue
    _system_fonts = fonts
    try:
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        with open(cache, "w", encoding="utf-8") as fh:
            json.dump({"sig": sig, "fonts": fonts}, fh)
    except OSError:
        pass
    return fonts


class FontSource:
    """A font text can be written in: its metrics, and how to put it on a page."""

    def __init__(self, font, alias, buffer=None, subset=False, label=""):
        self.font = font
        self.alias = alias      # resource name, or a Base-14 code when buffer is None
        self.buffer = buffer
        self.subset = subset
        self.label = label

    def covers(self, ch):
        if ch.isspace():
            return True
        if self.buffer is None and self.alias not in ("symb", "zadb"):
            try:  # Base-14 text is written in WinAnsi encoding
                ch.encode("cp1252")
            except UnicodeEncodeError:
                return False
        if not self.font.has_glyph(ord(ch)):
            return False
        # a subset can keep a character in its map but drop the drawing
        return not self.subset or not self.font.glyph_bbox(ord(ch)).is_empty

    def has_space(self):
        return bool(self.font.has_glyph(32))

    def width(self, text, size):
        # MuPDF writes the widths of an embedded font as whole thousandths of an
        # em, cut off rather than rounded; text is placed by those widths.
        if self.buffer is None:
            return self.font.text_length(text, fontsize=size)
        return sum(int(self.font.glyph_advance(ord(c)) * 1000 + 1e-6) for c in text) * size / 1000

    def install(self, page):
        if self.buffer is None:
            return
        page.insert_font(fontname=self.alias, fontbuffer=self.buffer)
        # MuPDF's own character map can name a lookalike (U+00AD for '-', U+00A0
        # for a space) when one glyph serves several characters; copy and search
        # then fail. Give the font a map that prefers the plain character. This
        # must happen before anything reads the font: MuPDF caches the map.
        doc = page.parent
        for f in page.get_fonts(full=True):
            if f[4] == self.alias:
                kind, val = doc.xref_get_key(f[0], "ToUnicode")
                if kind == "xref":
                    doc.update_stream(int(val.split()[0]), self.tounicode())
                else:
                    tu = doc.get_new_xref()
                    doc.update_object(tu, "<<>>")
                    doc.update_stream(tu, self.tounicode(), new=True)
                    doc.xref_set_key(f[0], "ToUnicode", f"{tu} 0 R")

    def tounicode(self):
        best = {}
        for cp in self.font.valid_codepoints():
            gid = self.font.has_glyph(cp)
            if gid and (gid not in best or cp < best[gid]) and not 0xD800 <= cp < 0xE000:
                best[gid] = cp
        items = sorted(best.items())
        out = [b"/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
               b"/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
               b"/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
               b"1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"]
        for i in range(0, len(items), 100):
            chunk = items[i:i + 100]
            out.append(b"%d beginbfchar\n" % len(chunk))
            out += [b"<%04X> <%s>\n" % (g, chr(cp).encode("utf-16-be").hex().upper().encode())
                    for g, cp in chunk]
            out.append(b"endbfchar\n")
        out.append(b"endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n")
        return b"".join(out)


class _Pen:
    """Lays text along a baseline in the fonts chosen for each span and collects
    what to write. Positions are (u, v): u along the line, v across it.

    Letters are spaced the way the document itself spaces them: the program
    that made a PDF rounds glyph widths its own way (Word, for one, sets letters
    slightly tighter than the font says), so the spacing is learned from the
    text already there, and text is written in runs whose font spacing stays
    within 0.02 pt of it."""

    TOLERANCE = 0.02

    def __init__(self, te, space_w=None):
        self.te, self.space_w = te, space_w
        self.ops, self.missing, self._cands = [], {}, {}
        self.adv, self.ratio = {}, {}

    def cands(self, span):
        if id(span) not in self._cands:
            self._cands[id(span)] = self.te.candidates(span)
        return self._cands[id(span)]

    @staticmethod
    def _key(span):
        return span["font"], round(span["size"], 2)

    def learn(self, rows):
        """Learn letter spacing from horizontal rows of the document's own text."""
        samples, ratios = {}, {}
        for row in rows:
            if not TextEditor.horizontal(row):
                continue
            cs = [(c, s) for s in row["spans"] for c in s["chars"]]
            gaps = []
            for (c, s), (n, _) in zip(cs, cs[1:]):
                if abs(n["origin"][1] - c["origin"][1]) > 0.01:
                    continue
                meas = n["origin"][0] - c["origin"][0]
                src = self.te.pieces(c["c"], s, self.cands(s), None)[0][1]
                nat = src.width(c["c"], s["size"])
                if nat <= 0 or abs(meas - nat) > 0.25 * s["size"]:
                    continue
                gaps.append((c["c"], s, meas, nat))
            sp = sorted(m / n for ch, _, m, n in gaps if ch == " ")
            stretched = bool(sp) and sp[len(sp) // 2] > 1.08  # justified: spaces are not natural
            for ch, s, meas, nat in gaps:
                if ch == " " and stretched:
                    continue
                samples.setdefault(self._key(s) + (ch,), []).append(meas)
                if ch != " ":
                    ratios.setdefault(self._key(s), []).append(meas / nat)
        def average(v):  # the writer spreads its rounding over the letters
            mid = sorted(v)[len(v) // 2]
            near = [x for x in v if abs(x - mid) <= 0.1 * abs(mid) + 0.05]
            return sum(near) / len(near)
        self.adv = {k: average(v) for k, v in samples.items()}
        self.ratio = {k: average(v) for k, v in ratios.items()}
        return self

    def _advance(self, ch, src, span):
        k = self._key(span)
        if k + (ch,) in self.adv:
            return self.adv[k + (ch,)]
        return src.width(ch, span["size"]) * self.ratio.get(k, 1.0)

    def _space(self, src, span):
        if src.has_space():
            return self._advance(" ", src, span)
        k = self._key(span) + (" ",)
        return self.adv.get(k) or self.space_w or 0.25 * span["size"]

    def _walk(self, u, v, text, span, record):
        size = span["size"]
        for piece, src in self.te.pieces(text, span, self.cands(span), self.missing if record else None):
            run, start, natural = "", u, 0.0
            for ch in piece:
                if ch == " " and not src.has_space():
                    if record and run:
                        self.ops.append((start, v, run, src, span))
                    run = ""
                    u += self._space(src, span)
                    continue
                if not run:
                    start, natural = u, 0.0
                elif abs(start + natural - u) > self.TOLERANCE:
                    if record:
                        self.ops.append((start, v, run, src, span))
                    run, start, natural = "", u, 0.0
                run += ch
                natural += src.width(ch, size)
                u += self._advance(ch, src, span)
            if record and run:
                self.ops.append((start, v, run, src, span))
        return u

    def width(self, text, span):
        return self._walk(0.0, 0.0, text, span, False)

    def write(self, u, v, text, span):
        """Write text from u; returns where it ends."""
        return self._walk(u, v, text, span, True)


class TextEditor:
    """Edits text in one document in its own fonts: single lines, and whole
    paragraphs that reflow across their lines."""

    def __init__(self, doc, font_files=None):
        self.doc = doc
        self.font_files = font_files if font_files is not None else {}  # font_key -> file chosen
        self._fonts = {}
        self._doc_fonts = None

    def forget_fonts(self):
        self._fonts, self._doc_fonts = {}, None

    # --- reading text
    @staticmethod
    def lines(page):
        out = []
        for b in page.get_text("rawdict")["blocks"]:
            if b["type"] == 0:
                out += [l for l in b["lines"] if TextEditor.line_text(l).strip()]
        return out

    @staticmethod
    def line_text(line):
        return "".join(c["c"] for s in line["spans"] for c in s["chars"])

    @staticmethod
    def horizontal(line):
        dx, dy = line["dir"]
        return abs(dx - 1) < 1e-3 and abs(dy) < 1e-3

    @staticmethod
    def rows(page):
        """Text lines, with pieces that sit next to each other on one baseline
        joined into one row (PDF writers often split a line into pieces)."""
        lines = TextEditor.lines(page)
        flat = [l for l in lines if TextEditor.horizontal(l)]

        def base(l):
            return l["spans"][0]["chars"][0]["origin"][1]

        def size(l):
            return max(s["size"] for s in l["spans"])

        flat.sort(key=lambda l: (base(l), l["bbox"][0]))
        out = []
        for l in flat:
            cur = out[-1] if out else None
            if (cur is not None and abs(base(l) - base(cur)) < 0.2 * size(l)
                    and abs(size(l) - size(cur)) <= 0.3 * size(l)
                    and -0.5 <= l["bbox"][0] - cur["bbox"][2] < 1.2 * size(l)):
                spans = list(cur["spans"])
                gap = l["bbox"][0] - cur["bbox"][2]
                if (gap > 0.15 * size(l) and not TextEditor.line_text(cur).endswith(" ")
                        and not TextEditor.line_text(l).startswith(" ")):
                    b = cur["bbox"]
                    spans.append(dict(spans[-1], chars=[{
                        "c": " ", "origin": (b[2], base(cur)),
                        "bbox": (b[2], b[1], l["bbox"][0], b[3])}]))
                r = pymupdf.Rect(cur["bbox"]) | pymupdf.Rect(l["bbox"])
                out[-1] = {"dir": (1.0, 0.0), "bbox": tuple(r), "spans": spans + list(l["spans"])}
            else:
                out.append(l)
        return out + [l for l in lines if not TextEditor.horizontal(l)]

    @staticmethod
    def line_at(lines, point, margin=2):
        """The line under point (unrotated page coordinates); the smallest wins."""
        best, area = None, None
        for line in lines:
            r = pymupdf.Rect(line["bbox"])
            hit = pymupdf.Rect(r.x0 - margin, r.y0 - 1, r.x1 + margin, r.y1 + 1)
            if hit.contains(point) and (best is None or r.get_area() < area):
                best, area = line, r.get_area()
        return best

    @staticmethod
    def char_index(line, point):
        """Index of the character boundary nearest to point along the line."""
        dx, dy = line["dir"]
        chars = [c for s in line["spans"] for c in s["chars"]]
        pos = point.x * dx + point.y * dy
        for i, c in enumerate(chars):
            b = c["bbox"]
            mid = (b[0] + b[2]) / 2 * dx + (b[1] + b[3]) / 2 * dy
            if pos < mid:
                return i
        return len(TextEditor.line_text(line).rstrip())

    # --- paragraphs
    @staticmethod
    def geom(row):
        chars = [c for s in row["spans"] for c in s["chars"]]
        vis = [i for i, c in enumerate(chars) if not c["c"].isspace()]
        first = chars[vis[0]]
        fw_end = first["bbox"][2]
        for c in chars[vis[0]:]:
            if c["c"].isspace():
                break
            fw_end = c["bbox"][2]
        return SimpleNamespace(left=first["bbox"][0], right=chars[vis[-1]]["bbox"][2],
                               base=chars[0]["origin"][1], size=max(s["size"] for s in row["spans"]),
                               fw=fw_end - first["bbox"][0])

    @staticmethod
    def paragraph_at(rows, row):
        """The rows of the paragraph that row belongs to, top to bottom: rows of
        one size, evenly spaced and aligned, where each row is full (the next
        row's first word would not have fitted on it)."""
        if not TextEditor.horizontal(row):
            return [row]
        geo = {id(r): TextEditor.geom(r) for r in rows if TextEditor.horizontal(r)}
        g0 = geo[id(row)]
        size, sp = g0.size, 0.28 * g0.size
        para = [row]
        step = [None]

        def extent(extra=None):
            gs = [geo[id(r)] for r in para] + ([extra] if extra else [])
            return min(g.left for g in gs), max(g.right for g in gs)

        def near(ref, below):
            gr = geo[id(ref)]
            L, R = extent()
            found = []
            for r in rows:
                g = geo.get(id(r))
                if g is None or any(r is x for x in para) or abs(g.size - size) > 0.15 * size:
                    continue
                if min(R, g.right) - max(L, g.left) <= 0.3 * min(R - L, g.right - g.left):
                    continue
                if (g.base > gr.base + 0.3 * size) if below else (g.base < gr.base - 0.3 * size):
                    found.append(r)
            if not found:
                return None
            return (min if below else max)(found, key=lambda r: geo[id(r)].base)

        def spaced(a, b):
            gap = geo[id(b)].base - geo[id(a)].base
            return gap <= 1.8 * size and (step[0] is None or abs(gap - step[0]) <= 0.25 * size)

        def aligned(g, ref_left, ref):
            return (abs(g.left - ref_left) <= 0.5 * size
                    or abs((g.left + g.right) - (ref.left + ref.right)) <= 3
                    or abs(g.right - ref.right) <= 1)

        while True:  # downwards
            cur = para[-1]
            nxt = near(cur, True)
            if nxt is None or not spaced(cur, nxt):
                break
            gc, gn = geo[id(cur)], geo[id(nxt)]
            rest_left = geo[id(para[1])].left if len(para) > 1 else gn.left
            first_indent = len(para) == 1 and 0 < gc.left - gn.left <= 4 * size
            if not (aligned(gn, rest_left, gc) or first_indent):
                break
            L, R = extent(gn)
            if (gc.right - gc.left) + sp + gn.fw <= (R - L) - 0.5 and not first_indent and \
                    gc.right + sp + gn.fw <= R - 0.5:
                break  # cur is a short last line
            step[0] = step[0] or gn.base - gc.base
            para.append(nxt)
        while True:  # upwards
            top = para[0]
            prv = near(top, False)
            if prv is None or not spaced(prv, top):
                break
            gt, gp = geo[id(top)], geo[id(prv)]
            rest_left = geo[id(para[1])].left if len(para) > 1 else gt.left
            if gt.left > rest_left + 0.5 * size:
                break  # top is an indented first line
            indented = 0 < gp.left - rest_left <= 4 * size
            if not (aligned(gp, rest_left, gt) or indented):
                break
            L, R = extent(gp)
            if gp.right + sp + gt.fw <= R - 0.5:
                break  # prv is the short last line of an earlier paragraph
            step[0] = step[0] or gt.base - gp.base
            para.insert(0, prv)
            if indented:
                break
        return para

    @staticmethod
    def styled(rows):
        """(character, span) for each character of the paragraph's text, and the
        index each row starts at. Rows join with a space, or directly after a hyphen."""
        out, starts = [], []
        for r in rows:
            cs = [(c["c"], s) for s in r["spans"] for c in s["chars"]]
            while cs and cs[-1][0].isspace():
                cs.pop()
            if out and out[-1][0] not in ("-", "\xad"):
                out.append((" ", out[-1][1]))
            starts.append(len(out))
            out += cs
        return out, starts

    @staticmethod
    def paragraph_text(rows):
        return "".join(c for c, _ in TextEditor.styled(rows)[0])

    # --- fonts
    def _cached(self, key, make):
        if key not in self._fonts:
            try:
                self._fonts[key] = make()
            except Exception:  # a font MuPDF cannot load or embed
                self._fonts[key] = None
        return self._fonts[key]

    def _embedded(self, xref):
        def make():
            _, ext, _, buf = self.doc.extract_font(xref)
            if not buf or ext == "n/a":
                return None
            return FontSource(pymupdf.Font(fontbuffer=buf), f"TPe{xref}", buf, subset=True,
                              label="the document's own font")
        return self._cached(("embedded", xref), make)

    def _doc_font_xrefs(self, key):
        """Every embedded copy of a font in the document: PDF writers often split
        one font into several subsets, each holding different letters."""
        if self._doc_fonts is None:
            found = {}
            for pno in range(len(self.doc)):
                for f in self.doc.get_page_fonts(pno, full=True):
                    xs = found.setdefault(font_key(f[3]), [])
                    if f[0] not in xs:
                        xs.append(f[0])
            self._doc_fonts = found
        return self._doc_fonts.get(key, [])

    def _system(self, key):
        path = self.font_files.get(key) or system_fonts().get(key)
        if not path:
            return None

        def make():
            with open(path, "rb") as fh:
                buf = fh.read()
            alias = "TPs" + re.sub(r"[^A-Za-z0-9]", "", os.path.basename(path))[:24]
            font = pymupdf.Font(fontbuffer=buf)
            return FontSource(font, alias, buf, label=re.sub(r" Regular$", "", font.name))
        return self._cached(("system", path), make)

    def _standard(self, code):
        return self._cached(("standard", code), lambda: FontSource(pymupdf.Font(code), code, label=code))

    def candidates(self, span):
        """Fonts that look exactly like the span's font, best first."""
        key = font_key(span["font"])
        out = [self._embedded(x) for x in self._doc_font_xrefs(key)]
        out.append(self._system(key))
        if key in BASE14:
            out.append(self._standard(BASE14[key]))
        return [s for s in out if s]

    # wide-coverage fonts tried, in order, for characters no closer font has
    WIDE = ("arialunicodems", "segoeui", "segoeuisymbol", "microsoftyahei", "yugothic",
            "malgungothic", "nirmalaui", "segoeuiemoji")

    def substitute(self, span, ch):
        """The closest common font that has ch, for characters the span's own font lacks."""
        fl = span["flags"]
        style = ("bold" if fl & F_BOLD else "") + ("italic" if fl & F_ITALIC else "")
        family, std = (("couriernew", "co") if fl & F_MONO else
                       ("timesnewroman", "ti") if fl & F_SERIF else ("arial", "he"))
        codes = {"he": ["helv", "hebo", "heit", "hebi"], "ti": ["tiro", "tibo", "tiit", "tibi"],
                 "co": ["cour", "cobo", "coit", "cobi"]}[std]
        chain = [self._system(family + style), self._system(family),
                 self._standard(codes[(1 if fl & F_BOLD else 0) + (2 if fl & F_ITALIC else 0)])]
        chain += [self._system(k) for k in self.WIDE]
        chain = [s for s in chain if s]
        return next((s for s in chain if s.covers(ch)), chain[0])

    def pieces(self, text, span, cands, missing):
        """Split text into [text, FontSource] runs, in one font where possible.
        Characters no matching font has are recorded in missing (if given)."""
        for s in cands:
            if all(s.covers(c) for c in text):
                return [[text, s]]
        pieces = []
        for c in text:
            s = next((s for s in cands if s.covers(c)), None)
            if s is None:
                s = self.substitute(span, c)
                if missing is not None:
                    key = font_key(span["font"])
                    info = missing.setdefault(span["font"], {
                        "chars": set(), "sub": s.label, "key": key,
                        # PDF readers draw a standard font with their own copy, so it needs no file
                        "installed": key in BASE14 or self._system(key) is not None})
                    info["chars"].add(c)
            if pieces and pieces[-1][1] is s:
                pieces[-1][0] += c
            else:
                pieces.append([c, s])
        return pieces

    @staticmethod
    def _result(redact, writes, direction, pen, overflow=False):
        warnings = [f"“{''.join(sorted(i['chars']))}” is not in {font}, so it was written in {i['sub']}."
                    for font, i in pen.missing.items()]
        return {"redact": redact, "writes": writes, "dir": direction, "missing": pen.missing,
                "warnings": warnings, "overflow": overflow}

    @staticmethod
    def _dots(chars):
        """Tiny redaction squares at character centres: removes exactly those characters."""
        out = []
        for c in chars:
            b = c["bbox"]
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            out.append(pymupdf.Rect(cx - 0.15, cy - 0.15, cx + 0.15, cy + 0.15))
        return out

    # --- editing one line
    def plan(self, page, line, new_text):
        """What to remove and write so the line reads new_text, or None if unchanged."""
        chars = [(c, s) for s in line["spans"] for c in s["chars"]]
        core = "".join(c["c"] for c, _ in chars).rstrip()
        n = len(core)
        new = new_text.replace("\n", " ").rstrip()
        if new == core or not n:
            return None
        p = 0
        while p < min(n, len(new)) and core[p] == new[p]:
            p += 1
        q = 0
        while q < min(n, len(new)) - p and core[n - 1 - q] == new[len(new) - 1 - q]:
            q += 1
        dx, dy = line["dir"]
        ax, ay = chars[0][0]["origin"]

        def u(c):
            return (c["origin"][0] - ax) * dx + (c["origin"][1] - ay) * dy

        spaces = sorted((c["bbox"][2] - c["bbox"][0]) * abs(dx) + (c["bbox"][3] - c["bbox"][1]) * abs(dy)
                        for c, _ in chars if c["c"] == " ")
        pen = _Pen(self, spaces[len(spaces) // 2] if spaces else None).learn([line])

        def runs(seq, delta):
            """Write original characters at their own positions (moved by delta),
            one run per stretch the font's own spacing reproduces."""
            run, reach = [], 0.0
            for c, s in seq + [(None, None)]:
                if run:
                    reach += pen.width(run[-1][0]["c"], run[-1][1])
                    if c is None or s is not run[-1][1] or abs(u(c) - u(run[0][0]) - reach) > 0.02:
                        pen.write(u(run[0][0]) + delta, 0, "".join(x["c"] for x, _ in run), run[0][1])
                        run, reach = [], 0.0
                if c is not None:
                    run.append((c, s))

        def exact(seq):
            return all(any(all(f.covers(c["c"]) for c, sp in seq if sp is s) for f in pen.cands(s))
                       for s in {id(s): s for _, s in seq}.values())

        if p < n:
            start, style = u(chars[p][0]), chars[p][1]
        else:  # typing at the end of the line
            last, style = chars[n - 1]
            start = u(last) + pen.width(last["c"], style)
        # The unchanged start is written again too, so the line stays one line for
        # search and copy, unless its font cannot be reproduced exactly.
        first = 0 if exact(chars[:p]) else p
        runs(chars[first:p], 0)
        end = pen.write(start, 0, new[p:len(new) - q], style) if len(new) - q > p else start
        if q:
            runs(chars[n - q:n], end - u(chars[n - q][0]))
        writes = [(pymupdf.Point(ax + uu * dx, ay + uu * dy), t, src, span)
                  for uu, _, t, src, span in pen.ops]
        return self._result(self._dots([c for c, _ in chars[first:]]), writes, (dx, dy), pen)

    # --- editing a paragraph
    @staticmethod
    def alignment(rows, geo, pen):
        if len(rows) < 2:
            return "left"
        R = max(g.right for g in geo)
        lefts, rights = [g.left for g in geo], [g.right for g in geo]

        def stretched(row):
            """Word gaps wider than the font's space: justified text."""
            cs = [(c, s) for s in row["spans"] for c in s["chars"]]
            ratios = []
            for (c, s), (nxt, _) in zip(cs, cs[1:]):
                natural = pen.width(" ", s)
                if c["c"] == " " and not nxt["c"].isspace() and natural > 0:
                    ratios.append((nxt["origin"][0] - c["origin"][0]) / natural)
            ratios.sort()
            return bool(ratios) and ratios[len(ratios) // 2] > 1.08

        if all(abs(g.right - R) <= 1.0 for g in geo[:-1]) and any(stretched(r) for r in rows[:-1]):
            return "justify"
        centres = [(a + b) / 2 for a, b in zip(lefts, rights)]
        if max(centres) - min(centres) <= 1.5 and max(lefts) - min(lefts) > 2:
            return "center"
        if max(rights) - min(rights) <= 1.0 and max(lefts) - min(lefts) > 2:
            return "right"
        return "left"

    def _right_edge(self, page, rows, geo, pen, align):
        """Where the paragraph's lines wrap. Each full line ends before it, and the
        next line's first word would have crossed it; within that range a margin
        matching the left one is the likeliest."""
        lo = max(g.right for g in geo)
        if align != "left":
            return lo
        hi = min(g.right + pen.width(" ", r["spans"][-1]) + n.fw
                 for g, n, r in zip(geo, geo[1:], rows))
        if hi <= lo:
            return lo
        mirror = page.cropbox.width - min(g.left for g in geo)
        return mirror if lo <= mirror < hi else (lo + hi) / 2

    def plan_paragraph(self, page, rows, new_text):
        """What to remove and write so the paragraph reads new_text (a line break
        starts a new line). Text reflows over the paragraph's own lines, width and
        alignment; rows the change does not reach are left exactly as they were.
        None if unchanged."""
        old_styled, starts = self.styled(rows)
        old = "".join(c for c, _ in old_styled)
        new = "\n".join(part.rstrip() for part in new_text.replace("\r", "").split("\n")).strip(" \n")
        if new == old:
            return None
        if len(rows) == 1 and not self.horizontal(rows[0]):
            return self.plan(page, rows[0], new.replace("\n", " "))
        geo = [self.geom(r) for r in rows]
        spaces = sorted(c["bbox"][2] - c["bbox"][0] for r in rows for s in r["spans"]
                        for c in s["chars"] if c["c"] == " ")
        pen = _Pen(self, spaces[len(spaces) // 2] if spaces else None).learn(rows)
        align = self.alignment(rows, geo, pen)
        width_of = page.cropbox.width
        if len(rows) > 1:
            L, R = min(g.left for g in geo[1:]), self._right_edge(page, rows, geo, pen, align)
        else:  # one line: it may grow to the page's margin on the other side
            L, R = geo[0].left, max(geo[0].right, width_of - geo[0].left)
        p = 0
        while p < min(len(old), len(new)) and old[p] == new[p]:
            p += 1
        q = 0
        while q < min(len(old), len(new)) - p and old[-1 - q] == new[-1 - q]:
            q += 1
        ri = max(i for i, s in enumerate(starts) if s <= p)
        end_old = len(old) - q
        re_ = max(i for i, s in enumerate(starts) if s <= max(p, end_old - 1))
        row_len = (starts[ri + 1] - 1 if ri + 1 < len(rows) and old_styled[starts[ri + 1] - 1][0] == " "
                   else starts[ri + 1] if ri + 1 < len(rows) else len(old)) - starts[ri]

        # A change inside one left-aligned row that still fits, and does not let the
        # next row's first word move up, keeps every other character where it is.
        mid = new[p:len(new) - q]
        if ri == re_ and "\n" not in mid and align == "left" and end_old - starts[ri] <= row_len:
            style = old_styled[p][1] if p < len(old) else old_styled[-1][1]
            removed = sum(pen.width(c, s) for c, s in old_styled[p:end_old])
            new_right = geo[ri].right + (pen.width(mid, style) if mid else 0) - removed
            pulls = ri + 1 < len(rows) and new_right + 0.28 * geo[ri].size + geo[ri + 1].fw <= R - 0.5
            if new_right <= R + 0.5 and not pulls:
                a, b = p - starts[ri], end_old - starts[ri]
                row_text = old[starts[ri]:starts[ri] + row_len]
                one = self.plan(page, rows[ri], row_text[:a] + mid + row_text[b:])
                if one:
                    return one
        return self._reflow(page, rows, geo, pen, old_styled, starts, new, q, ri, align, L, R)

    def _reflow(self, page, rows, geo, pen, old_styled, starts, new, q, ri, align, L, R):
        old = "".join(c for c, _ in old_styled)
        s0 = starts[ri]
        old_tail, tail = old_styled[s0:], new[s0:]
        styles = [None] * len(tail)
        sm = difflib.SequenceMatcher(None, "".join(c for c, _ in old_tail), tail, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                for k in range(j2 - j1):
                    styles[j1 + k] = old_tail[i1 + k][1]
            elif tag in ("replace", "insert"):
                src = old_tail[i1] if tag == "replace" or i1 == 0 else old_tail[i1 - 1]
                for k in range(j1, j2):
                    styles[k] = src[1]
        styles = [s or old_tail[-1][1] for s in styles]

        # words: (start, end) in tail; a None entry is a forced line break
        items = []
        for m in re.finditer(r"\n|[^ \n]+", tail):
            items.append(None if m.group() == "\n" else (m.start(), m.end()))

        def word_width(a, b):
            w, k = 0.0, a
            while k < b:
                j = k
                while j < b and styles[j] is styles[k]:
                    j += 1
                w += pen.width(tail[k:j], styles[k])
                k = j
            return w

        def space_width(k):
            s = styles[k - 1] if k > 0 else styles[0]
            return pen.width(" ", s)

        sizes = [g.size for g in geo]
        step = (sorted(b.base - a.base for a, b in zip(geo, geo[1:]))[(len(geo) - 1) // 2]
                if len(geo) > 1 else 1.2 * max(sizes))
        first_left = geo[0].left

        def baseline(row):
            return geo[row].base if row < len(rows) else geo[-1].base + (row - len(rows) + 1) * step

        # lay the words into lines
        # justified text may squeeze its spaces a little to fit a word, as Word and TeX do
        squeeze = 0.9 if align == "justify" else 1.0
        lines, cur, cur_w, row, after_break = [], [], 0.0, ri, False
        left = geo[ri].left
        converged = None
        idx = 0
        while idx < len(items):
            it = items[idx]
            if it is None:
                lines.append((row, left, cur, True))
                row, cur, cur_w, after_break = row + 1, [], 0.0, True
                left = first_left
                idx += 1
                continue
            a, b = it
            ww = word_width(a, b)
            gap = space_width(a) if cur else 0.0
            if cur and left + cur_w + (gap * squeeze) + ww > R + 0.5:
                lines.append((row, left, cur, False))
                row, cur, cur_w, after_break = row + 1, [], 0.0, False
                left = L if len(rows) > 1 else geo[0].left
                # the rest is unchanged text starting where an old row started: stop
                old_at = s0 + a + (len(old) - len(new))
                if (row < len(rows) and s0 + a >= len(new) - q and old_at == starts[row]
                        and abs(left - geo[row].left) < 0.5):
                    converged = row
                    break
                continue
            cur.append((a, b, ww))
            cur_w += gap * squeeze + ww
            idx += 1
        if converged is None and cur:
            lines.append((row, left, cur, True))
        last_row = converged if converged is not None else len(rows)

        # write them
        for row, left, words, ends in lines:
            v = baseline(row)
            natural = sum(w for _, _, w in words) + sum(space_width(a) for a, _, _ in words[1:])
            x, extra = left, 0.0
            if align == "center":
                x = (L + R) / 2 - natural / 2
            elif align == "right":
                x = R - natural
            elif align == "justify" and len(words) > 1 and (not ends or natural > R - left):
                extra = (R - left - natural) / (len(words) - 1)
            for n_, (a, b, ww) in enumerate(words):
                if n_:
                    x += space_width(a) + extra
                k = a
                while k < b:
                    j = k
                    while j < b and styles[j] is styles[k]:
                        j += 1
                    pen.write(x + word_width(a, k), v, tail[k:j], styles[k])
                    k = j
                x += ww
        writes = [(pymupdf.Point(u, v), t, src, span) for u, v, t, src, span in pen.ops]
        redact = self._dots([c for r in rows[ri:last_row] for s in r["spans"] for c in s["chars"]])

        # new lines below the paragraph must not run into what is there
        overflow = False
        extra_rows = [(row, left, words) for row, left, words, _ in lines if row >= len(rows)]
        if extra_rows:
            mine = {tuple(round(v, 1) for v in r["bbox"]) for r in rows}
            others = [pymupdf.Rect(r["bbox"]) for r in self.rows(page)
                      if tuple(round(v, 1) for v in r["bbox"]) not in mine]
            others += [pymupdf.Rect(i["bbox"]) for i in page.get_image_info()]
            box = pymupdf.Rect(min(g.left for g in geo), min(pymupdf.Rect(r["bbox"]).y0 for r in rows),
                               max(g.right for g in geo), max(pymupdf.Rect(r["bbox"]).y1 for r in rows))
            for d in page.get_drawings():
                rect = pymupdf.Rect(d["rect"])
                if not rect.contains(box):  # a frame around the paragraph is not in the way
                    others.append(rect)
            top_size = max(sizes)
            for row, left, words in extra_rows:
                v = baseline(row)
                area = pymupdf.Rect(L, v - 0.8 * top_size, R, v + 0.2 * top_size)
                if v + 0.2 * top_size > page.cropbox.height or any(area.intersects(o) for o in others):
                    overflow = True
        return self._result(redact, writes, (1.0, 0.0), pen, overflow)

    # --- writing
    def apply(self, page, plans):
        plans = [pl for pl in plans if pl]
        if not plans:
            return []
        for pl in plans:
            for r in pl["redact"]:
                page.add_redact_annot(r, fill=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        installed = {f[4] for f in page.get_fonts(full=True)}  # e.g. from an earlier edit
        for pl in plans:
            dx, dy = pl["dir"]
            angle = math.degrees(math.atan2(-dy, dx))
            right = round(angle / 90) * 90
            for pt, text, src, span in pl["writes"]:
                if src.alias not in installed:
                    src.install(page)
                    installed.add(src.alias)
                c = span["color"]
                cf = span.get("char_flags", CF_FILLED)
                kw = dict(fontsize=span["size"], fontname=src.alias,
                          color=((c >> 16 & 255) / 255, (c >> 8 & 255) / 255, (c & 255) / 255),
                          render_mode=(2 if cf & CF_FILLED and cf & CF_STROKED else 0 if cf & CF_FILLED
                                       else 1 if cf & CF_STROKED else 3))
                if kw["render_mode"] in (1, 2):
                    kw["fill"] = kw["color"]
                if span.get("alpha", 255) < 255:
                    kw["fill_opacity"] = span["alpha"] / 255
                if abs(angle - right) < 0.5:
                    kw["rotate"] = int(right) % 360
                else:
                    kw["morph"] = (pt, pymupdf.Matrix(math.degrees(math.atan2(dy, dx))))
                page.insert_text(pt, text, **kw)
        self._doc_fonts = None  # the page now holds fonts it did not before
        return [w for pl in plans for w in pl["warnings"]]

    def edit_line(self, page, line, new_text):
        """Make one line read new_text. Returns warnings about substituted fonts."""
        return self.apply(page, [self.plan(page, line, new_text)])

    def edit_paragraph(self, page, rows, new_text):
        """Make a paragraph read new_text. Returns warnings about substituted fonts."""
        return self.apply(page, [self.plan_paragraph(page, rows, new_text)])


def _xlsx_col(n):
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


_XML_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_NUMBER = re.compile(r"-?\d{1,14}(\.\d+)?")


def write_xlsx(path, sheets):
    """Write a minimal Excel workbook. sheets: [(name, rows)], rows of cell values."""
    from xml.sax.saxutils import escape, quoteattr
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    ns = "http://schemas.openxmlformats.org"
    used, names = set(), []
    for name, _ in sheets:  # Excel: <= 31 chars, unique, no []:*?/\
        base = re.sub(r"[\[\]:*?/\\]", " ", name)[:28] or "Sheet"
        n, k = base, 2
        while n.lower() in used:
            n, k = f"{base} {k}", k + 1
        used.add(n.lower())
        names.append(n)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", head +
                   f'<Types xmlns="{ns}/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                             for i in range(len(sheets))) + "</Types>")
        z.writestr("_rels/.rels", head + f'<Relationships xmlns="{ns}/package/2006/relationships">'
                   f'<Relationship Id="rId1" Type="{ns}/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                   "</Relationships>")
        z.writestr("xl/workbook.xml", head + f'<workbook xmlns="{ns}/spreadsheetml/2006/main" '
                   f'xmlns:r="{ns}/officeDocument/2006/relationships"><sheets>'
                   + "".join(f'<sheet name={quoteattr(n)} sheetId="{i + 1}" r:id="rId{i + 1}"/>'
                             for i, n in enumerate(names)) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", head + f'<Relationships xmlns="{ns}/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i + 1}" Type="{ns}/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i + 1}.xml"/>'
                             for i in range(len(sheets))) + "</Relationships>")
        for i, (_, rows) in enumerate(sheets):
            out = []
            for r, row in enumerate(rows, 1):
                cells = []
                for c, v in enumerate(row):
                    ref = f"{_xlsx_col(c)}{r}"
                    v = "" if v is None else _XML_BAD.sub("", str(v))
                    if _NUMBER.fullmatch(v.strip()):
                        cells.append(f'<c r="{ref}"><v>{v.strip()}</v></c>')
                    elif v:
                        cells.append(f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(v)}</t></is></c>')
                out.append(f'<row r="{r}">{"".join(cells)}</row>')
            z.writestr(f"xl/worksheets/sheet{i + 1}.xml", head + f'<worksheet xmlns="{ns}/spreadsheetml/2006/main">'
                       f'<sheetData>{"".join(out)}</sheetData></worksheet>')


def pdf_tables(doc, pages):
    """[(sheet name, rows)] for every table PyMuPDF finds."""
    sheets = []
    for p in pages:
        for k, tab in enumerate(doc[p].find_tables().tables, 1):
            rows = tab.extract()
            if rows:
                sheets.append((f"Page {p + 1} table {k}", rows))
    return sheets


def pdf_to_docx(doc, path, pages):
    """Rebuild text (with size, bold, italic, colour) and images as an editable Word file."""
    import docx
    from docx.shared import Inches, Pt, RGBColor
    out = docx.Document()
    for n, pno in enumerate(pages):
        page = doc[pno]
        if n:
            out.add_page_break()
        blocks = page.get_text("dict", sort=True)["blocks"]
        if not any(b["type"] == 0 for b in blocks):  # scanned page: keep it as a picture
            png = page.get_pixmap(dpi=150).tobytes("png")
            out.add_picture(io.BytesIO(png), width=Inches(6.0))
            continue
        for b in blocks:
            if b["type"] == 1:
                try:
                    data = b["image"]
                    if b.get("ext") not in ("png", "jpeg", "jpg", "gif", "bmp", "tiff"):
                        data = pymupdf.Pixmap(data).tobytes("png")
                    width = min(6.0, max(0.3, (b["bbox"][2] - b["bbox"][0]) / 72))
                    out.add_picture(io.BytesIO(data), width=Inches(width))
                except Exception:
                    pass  # an image format Word cannot take; the text still converts
                continue
            para = out.add_paragraph()
            for li, line in enumerate(b["lines"]):
                if li:
                    para.add_run(" ")
                for s in line["spans"]:
                    run = para.add_run(s["text"])
                    run.font.size = Pt(max(6, round(s["size"])))
                    run.bold = bool(s["flags"] & 16)
                    run.italic = bool(s["flags"] & 2)
                    c = s["color"]
                    run.font.color.rgb = RGBColor((c >> 16) & 255, (c >> 8) & 255, c & 255)
    out.save(path)


def pdf_to_html(doc, path, pages):
    body = "\n".join(doc[p].get_text("html") for p in pages)
    with open(path, "w", encoding="utf-8") as f:
        f.write("<!DOCTYPE html>\n<html><head><meta charset='utf-8'><title>"
                f"{html.escape(os.path.basename(path))}</title></head>\n"
                f"<body style='background:#888'>\n{body}\n</body></html>\n")


def text_to_html(text):
    paras = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    return "<body>" + "".join(f"<p>{html.escape(p).replace(chr(10), '<br/>')}</p>" for p in paras) + "</body>"


def html_to_pdf(markup, path, paper="a4"):
    """Lay out HTML onto as many pages as needed (PyMuPDF Story)."""
    mb = pymupdf.paper_rect(paper)
    where = mb + (54, 54, -54, -54)
    writer = pymupdf.DocumentWriter(path)
    story = pymupdf.Story(markup, user_css="body { font-family: sans-serif; font-size: 11pt; }")
    more = 1
    while more:
        dev = writer.begin_page(mb)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()


OFFICE_EXT = {".doc", ".docx", ".rtf", ".odt", ".xls", ".xlsx", ".ods", ".csv",
              ".ppt", ".pptx", ".odp"}
# Paths reach PowerShell through environment variables, never through the script text.
_OFFICE_PS = {
    "word": "$a = New-Object -ComObject Word.Application; $a.Visible = $false; try { "
            "$d = $a.Documents.Open($env:TP_SRC, $false, $true); $d.ExportAsFixedFormat($env:TP_DST, 17); "
            "$d.Close($false) } finally { $a.Quit() }",
    "excel": "$a = New-Object -ComObject Excel.Application; $a.Visible = $false; $a.DisplayAlerts = $false; try { "
             "$b = $a.Workbooks.Open($env:TP_SRC, 0, $true); $b.ExportAsFixedFormat(0, $env:TP_DST); "
             "$b.Close($false) } finally { $a.Quit() }",
    "powerpoint": "$a = New-Object -ComObject PowerPoint.Application; try { "
                  "$p = $a.Presentations.Open($env:TP_SRC, $true, $false, $false); $p.SaveAs($env:TP_DST, 32); "
                  "$p.Close() } finally { $a.Quit() }",
}


def find_soffice():
    for c in (shutil.which("soffice"), r"C:\Program Files\LibreOffice\program\soffice.exe",
              r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
              "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        if c and os.path.exists(c):
            return c
    return None


def office_to_pdf(src, dst):
    """Convert an Office file with LibreOffice, or Microsoft Office on Windows. Raises RuntimeError."""
    ext = os.path.splitext(src)[1].lower()
    soffice = find_soffice()
    if soffice:
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", tmp, src],
                           capture_output=True, timeout=300)
            made = os.path.join(tmp, os.path.splitext(os.path.basename(src))[0] + ".pdf")
            if not os.path.exists(made):
                raise RuntimeError("LibreOffice could not convert this file.")
            shutil.move(made, dst)
        return
    if not sys.platform.startswith("win"):
        raise RuntimeError("Converting Office files needs LibreOffice (free) installed.")
    app = ("excel" if ext in (".xls", ".xlsx", ".ods", ".csv") else
           "powerpoint" if ext in (".ppt", ".pptx", ".odp") else "word")
    env = dict(os.environ, TP_SRC=os.path.abspath(src), TP_DST=os.path.abspath(dst))
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _OFFICE_PS[app]],
                       env=env, capture_output=True, text=True, timeout=300,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if not os.path.exists(dst):
        detail = (r.stderr or r.stdout).strip().splitlines()
        raise RuntimeError("Microsoft Office or LibreOffice is needed to convert this file."
                           + (f"\n\n{detail[0]}" if detail else ""))


def find_tessdata():
    """Folder with Tesseract language files, or None. PyMuPDF has the OCR engine built in."""
    try:
        found = pymupdf.get_tessdata()
        if found and os.path.isdir(found):
            return found
    except Exception:
        pass
    for c in (os.environ.get("TESSDATA_PREFIX"), r"C:\Program Files\Tesseract-OCR\tessdata",
              r"C:\Program Files (x86)\Tesseract-OCR\tessdata", "/usr/share/tesseract-ocr/5/tessdata",
              "/opt/homebrew/share/tessdata", "/usr/local/share/tessdata"):
        if c and os.path.isdir(c):
            return c
    return None


def ocr_pages(doc, pages, language, tessdata, dpi=300):
    """New PDF of the pages as images with an invisible, searchable OCR text layer."""
    out = pymupdf.open()
    for p in pages:
        pix = doc[p].get_pixmap(dpi=dpi)
        with pymupdf.open("pdf", pix.pdfocr_tobytes(language=language, tessdata=tessdata)) as one:
            out.insert_pdf(one)
    return out


def image_size(data):
    img = QImage.fromData(data)
    return (img.width(), img.height()) if not img.isNull() else None


def app_settings():
    return QSettings("TrickPDF", "TrickPDF")


def drop_row(view, pos, horizontal):
    """Row a drop at `pos` lands in front of (count = after the last row)."""
    idx = view.indexAt(pos)
    if not idx.isValid():
        return view.count()
    c = view.visualRect(idx).center()
    after = pos.x() > c.x() if horizontal else pos.y() > c.y()
    return idx.row() + (1 if after else 0)


def rgb(qcolor):
    return (qcolor.redF(), qcolor.greenF(), qcolor.blueF())


class ColorButton(QPushButton):
    """A push button showing a colour swatch; clicking it opens a colour picker."""

    def __init__(self, color, title="Choose colour"):
        super().__init__()
        self.title = title
        self.set_color(QColor(color))
        self.clicked.connect(self._pick)

    def set_color(self, color):
        self.color = color
        pm = QPixmap(16, 16)
        pm.fill(color)
        self.setIcon(QIcon(pm))

    def _pick(self):
        c = QColorDialog.getColor(self.color, self, self.title)
        if c.isValid():
            self.set_color(c)


class ThumbList(QListWidget):
    """Page thumbnails. Dropping a dragged thumbnail calls on_move(src, dst)."""

    def __init__(self, on_move):
        super().__init__()
        self.on_move = on_move
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)

    def dropEvent(self, e):
        src = self.currentRow()
        dst = drop_row(self, e.position().toPoint(), horizontal=False)
        # The document is reordered and the list rebuilt from it; Qt must not move items itself.
        e.setDropAction(Qt.IgnoreAction)
        e.accept()
        if src >= 0:
            QTimer.singleShot(0, lambda: self.on_move(src, dst))


class OrganizerList(QListWidget):
    """Grid of pages; dropping moves the selected items (the order is applied on OK)."""

    def __init__(self):
        super().__init__()
        self.setViewMode(QListView.IconMode)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Snap)
        self.setWrapping(True)
        self.setSpacing(10)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)

    def dropEvent(self, e):
        rows = sorted(self.row(i) for i in self.selectedItems())
        dst = drop_row(self, e.position().toPoint(), horizontal=True)
        e.setDropAction(Qt.IgnoreAction)
        e.accept()
        self.move_rows(rows, dst)

    def move_rows(self, rows, dst):
        """Move the items at rows (sorted) so they sit in front of row dst."""
        items = [self.takeItem(r) for r in reversed(rows)][::-1]
        dst -= sum(1 for r in rows if r < dst)
        for k, it in enumerate(items):
            self.insertItem(dst + k, it)
        self.clearSelection()
        for it in items:
            it.setSelected(True)


def can_combine(path):
    return path.lower().endswith((".pdf",) + IMAGE_EXT)


def in_name_order(files):
    """File windows list selections in odd orders; by name, photo 2 comes before photo 10."""
    return sorted(files, key=lambda f: [(0, int(t), "") if t.isdigit() else (1, 0, t)
                                        for t in re.findall(r"[0-9]+|[^0-9]+", os.path.basename(f).lower())])


def load_as_pdf(path, password=None):
    """Open a PDF or picture as a PDF document. Pictures bigger than A4 are fitted onto it."""
    doc = pymupdf.open(path)
    if doc.is_pdf:
        if doc.needs_pass and not doc.authenticate(password or ""):
            doc.close()
            raise PermissionError("it is password protected")
        if not len(doc):
            raise ValueError("it has no pages")
        return doc
    with doc:
        src = pymupdf.open("pdf", doc.convert_to_pdf())
    out = pymupdf.open()
    for i in range(len(src)):
        r = src[i].rect
        long, short = max(r.width, r.height), min(r.width, r.height)
        k = min(1, 842 / long, 595 / short)
        page = out.new_page(width=r.width * k, height=r.height * k)
        page.show_pdf_page(page.rect, src, i)
    return out


class CombineDialog(QDialog):
    """Choose PDFs and pictures and put them in order. The open PDF, if any, is one of the rows."""

    def __init__(self, parent, current=None, files=()):
        super().__init__(parent)
        self.setWindowTitle("Combine PDFs and images")
        self.resize(620, 440)
        lay = QVBoxLayout(self)
        tip = QLabel("Add PDFs and pictures. They are joined from top to bottom; drag to reorder.")
        tip.setStyleSheet("color:#aaa;")
        lay.addWidget(tip)
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.currentRowChanged.connect(lambda _: self._refresh())
        self.list.model().rowsMoved.connect(lambda *_: self._refresh())
        lay.addWidget(self.list)
        row = QHBoxLayout()
        self.buttons = {}
        for key, text, slot in (("add", "➕ Add files…", self.choose),
                                ("up", "▲ Up", lambda: self.move_current(-1)),
                                ("down", "▼ Down", lambda: self.move_current(1)),
                                ("remove", "Remove", self.remove)):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, slot=slot: slot())
            row.addWidget(b)
            self.buttons[key] = b
        row.addStretch()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = bb.button(QDialogButtonBox.Ok)
        self.ok.setText("Combine")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        row.addWidget(bb)
        lay.addLayout(row)
        if current:
            self._append(current, None)
        self.add_files(files)
        self._refresh()

    def _append(self, label, data):
        it = QListWidgetItem(label)
        it.setData(Qt.UserRole, data)  # None: the open PDF
        it.setFlags(it.flags() & ~Qt.ItemIsDropEnabled)
        self.list.addItem(it)

    def _refresh(self):
        r, it = self.list.currentRow(), self.list.currentItem()
        self.buttons["up"].setEnabled(r > 0)
        self.buttons["down"].setEnabled(0 <= r < self.list.count() - 1)
        self.buttons["remove"].setEnabled(it is not None and it.data(Qt.UserRole) is not None)
        self.ok.setEnabled(any(f is not None for f in self.order()))

    def choose(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Choose PDFs and images", "",
                                                f"PDFs and images (*.pdf {IMAGE_FILTER})")
        self.add_files(files)

    def add_files(self, files):
        problems = []
        for f in in_name_order(files):
            password = None
            while True:
                try:
                    with load_as_pdf(f, password) as doc:
                        n = len(doc)
                    self._append(f"{os.path.basename(f)}   ({n} page{'s' if n != 1 else ''})",
                                 [f, password])
                except PermissionError as ex:
                    if "password" in str(ex):
                        password, ok = QInputDialog.getText(
                            self, "Password", f"Password for {os.path.basename(f)}:", QLineEdit.Password)
                        if ok and password:
                            continue
                    problems.append(f"{os.path.basename(f)}: {ex}")
                except Exception as ex:
                    problems.append(f"{os.path.basename(f)}: {ex}")
                break
        self._refresh()
        if problems:
            QMessageBox.warning(self, APP_NAME, "Could not add:\n" + "\n".join(problems))

    def move_current(self, delta):
        r = self.list.currentRow()
        if r < 0 or not 0 <= r + delta < self.list.count():
            return
        self.list.insertItem(r + delta, self.list.takeItem(r))
        self.list.setCurrentRow(r + delta)

    def remove(self):
        it = self.list.currentItem()
        if it is not None and it.data(Qt.UserRole) is not None:
            self.list.takeItem(self.list.row(it))
        self._refresh()

    def order(self):
        """[path, password] of each row from top to bottom; None is the open PDF."""
        return [self.list.item(r).data(Qt.UserRole) for r in range(self.list.count())]


class PageOrganizer(QDialog):
    """Organize pages: drag to reorder, select to rotate or delete. Nothing changes until OK."""

    def __init__(self, parent, doc):
        super().__init__(parent)
        self.doc = doc
        self.setWindowTitle("Organize pages")
        self.resize(940, 660)
        lay = QVBoxLayout(self)
        tip = QLabel("Drag pages to reorder them. Ctrl/Shift-click to select several.")
        tip.setStyleSheet("color:#aaa;")
        lay.addWidget(tip)
        self.list = OrganizerList()
        self.list.setIconSize(QSize(130, 170))
        for i in range(len(doc)):
            it = QListWidgetItem(self._icon(i, 0), str(i + 1))
            it.setData(Qt.UserRole, i)
            it.setData(Qt.UserRole + 1, 0)
            self.list.addItem(it)
        lay.addWidget(self.list)
        row = QHBoxLayout()
        for text, slot in (("⟲ Rotate left", lambda: self.rotate(-90)),
                           ("⟳ Rotate right", lambda: self.rotate(90)),
                           ("🗑 Delete", self.delete), ("Reverse order", self.reverse)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        row.addWidget(bb)
        lay.addLayout(row)

    def _icon(self, i, extra):
        page = self.doc[i]
        s = 130 / max(page.rect.width, page.rect.height * 130 / 170, 1)
        pm = QPixmap.fromImage(pix_to_qimage(page.get_pixmap(matrix=pymupdf.Matrix(s, s), alpha=False)))
        return QIcon(pm.transformed(QTransform().rotate(extra)) if extra else pm)

    def rotate(self, delta):
        for it in self.list.selectedItems():
            r = (it.data(Qt.UserRole + 1) + delta) % 360
            it.setData(Qt.UserRole + 1, r)
            it.setIcon(self._icon(it.data(Qt.UserRole), r))

    def delete(self):
        sel = self.list.selectedItems()
        if len(sel) >= self.list.count():
            QMessageBox.warning(self, APP_NAME, "A PDF must keep at least one page.")
            return
        for it in sel:
            self.list.takeItem(self.list.row(it))

    def reverse(self):
        items = [self.list.takeItem(0) for _ in range(self.list.count())]
        for it in reversed(items):
            self.list.addItem(it)

    def result_pages(self):
        """[(original page index, extra rotation)] in the new order."""
        return [(self.list.item(r).data(Qt.UserRole), self.list.item(r).data(Qt.UserRole + 1))
                for r in range(self.list.count())]


class SignatureCanvas(QWidget):
    """White pad that records pen strokes."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(520, 200)
        self.setCursor(Qt.CrossCursor)
        self.strokes = []

    def mousePressEvent(self, e):
        self.strokes.append([e.position()])
        self.update()

    def mouseMoveEvent(self, e):
        if self.strokes:
            self.strokes[-1].append(e.position())
            self.update()

    def clear(self):
        self.strokes = []
        self.update()

    def _draw(self, p, offset=QPointF(0, 0)):
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(20, 30, 90), 2.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        for s in self.strokes:
            if len(s) == 1:
                p.drawPoint(s[0] - offset)
            else:
                path = QPainterPath(s[0] - offset)
                for q in s[1:]:
                    path.lineTo(q - offset)
                p.drawPath(path)

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("white"))
        p.setPen(QPen(QColor(200, 200, 200), 1, Qt.DashLine))
        p.drawLine(30, self.height() - 45, self.width() - 30, self.height() - 45)
        self._draw(p)
        p.end()

    def to_png(self):
        """Transparent PNG cropped to the ink, or None if nothing was drawn."""
        pts = [q for s in self.strokes for q in s]
        if not pts:
            return None
        x0 = min(q.x() for q in pts) - 4
        y0 = min(q.y() for q in pts) - 4
        w = int(max(q.x() for q in pts) - x0 + 5)
        h = int(max(q.y() for q in pts) - y0 + 5)
        scale = 3  # draw larger so the signature stays sharp when printed
        img = QImage(w * scale, h * scale, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.scale(scale, scale)
        self._draw(p, QPointF(x0, y0))
        p.end()
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "PNG")
        return bytes(ba)


class SignaturePad(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Your signature")
        self.png = None
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Sign with your mouse, pen or finger:"))
        self.canvas = SignatureCanvas()
        lay.addWidget(self.canvas)
        row = QHBoxLayout()
        clear = QPushButton("Clear")
        clear.clicked.connect(self.canvas.clear)
        load = QPushButton("Use an image…")
        load.clicked.connect(self._load)
        row.addWidget(clear)
        row.addWidget(load)
        row.addStretch()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        row.addWidget(bb)
        lay.addLayout(row)

    def _load(self):
        f, _ = QFileDialog.getOpenFileName(self, "Signature image", "",
                                           "Images (*.png *.jpg *.jpeg *.bmp)")
        if f:
            with open(f, "rb") as fh:
                data = fh.read()
            if image_size(data):
                self.png = data
                self.accept()

    def _ok(self):
        self.png = self.canvas.to_png()
        if self.png:
            self.accept()


class ParagraphEdit(QPlainTextEdit):
    """The box a paragraph of PDF text is edited in, laid over the paragraph.
    Text wraps as it will on the page. Enter or clicking elsewhere applies the
    change, Shift+Enter starts a new line, Esc cancels."""

    def __init__(self, page_widget, viewer, doc, index, rows):
        super().__init__(page_widget)
        self.viewer, self.doc, self.index, self.rows = viewer, doc, index, rows
        self.original = TextEditor.paragraph_text(rows)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTabChangesFocus(True)

    def text(self):
        return self.toPlainText()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.viewer.finish_text_edit(False)
            return
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            if e.modifiers() & Qt.ShiftModifier:
                self.insertPlainText("\n")
            else:
                self.viewer.finish_text_edit(True)
            return
        super().keyPressEvent(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        if e.reason() != Qt.PopupFocusReason:  # the right-click menu keeps editing
            QTimer.singleShot(0, lambda: self.viewer._editor is self and self.viewer.finish_text_edit(True))


# ------------------------------------------------------------- page widget
class PageWidget(QLabel):
    def __init__(self, viewer, index):
        super().__init__()
        self.viewer = viewer
        self.index = index
        self.rendered_zoom = None
        self._drag = None
        self._sel = None
        self._hover = None  # on-screen rect of the text line under the mouse (Edit Text)
        self._picked = ()    # on-screen outlines of what Remove Logo points at or has chosen
        self.setObjectName("page")
        self.setAlignment(Qt.AlignCenter)
        self.setMouseTracking(True)
        self.setCursor(viewer.tool_cursor())

    def _page_point(self, e):
        z = self.viewer.zoom
        return (e.position().x() / z, e.position().y() / z)

    # --- annotation input: points are collected in widget pixels
    def mousePressEvent(self, e):
        if not self.viewer.tool or e.button() != Qt.LeftButton:
            return super().mousePressEvent(e)
        if self.viewer.tool == "edittext":
            self.viewer.begin_text_edit(self.index, self._page_point(e))
            return
        if self.viewer.tool == "select":
            z = self.viewer.zoom
            self._sel = self.viewer.annot_screen_rect(self.index, (e.position().x() / z,
                                                                   e.position().y() / z))
            if self._sel is None:
                return
        self._drag = [e.position()]
        self.update()

    def mouseDoubleClickEvent(self, e):
        if self.viewer.tool in (None, "select") and e.button() == Qt.LeftButton:
            pt = self._page_point(e)
            if not self.viewer.edit_annot_at(self.index, pt) and self.viewer.tool is None:
                self.viewer.begin_text_edit(self.index, pt)
        else:
            super().mouseDoubleClickEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag is None:
            if self.viewer.tool == "edittext":
                r = self.viewer.text_line_rect(self.index, self._page_point(e))
                if r != self._hover:
                    self._hover = r
                    self.update()
            elif self.viewer.tool == "remove":
                self.set_picked(self.viewer.object_outline(self.index, self._page_point(e)))
            return super().mouseMoveEvent(e)
        if self.viewer.tool == "ink":
            self._drag.append(e.position())
        else:
            self._drag[1:] = [e.position()]
        self.update()

    def mouseReleaseEvent(self, e):
        if self._drag is None:
            return super().mouseReleaseEvent(e)
        pts = self._drag
        if self.viewer.tool != "ink":
            pts = [pts[0], e.position()]
        self._drag = None
        self.update()
        z = self.viewer.zoom
        self.viewer.annotate(self.index, [(p.x() / z, p.y() / z) for p in pts])

    def set_picked(self, shapes):
        if shapes != self._picked:
            self._picked = shapes
            self.update()

    def leaveEvent(self, e):
        if self.viewer.tool == "remove" and not self.viewer.removing:
            self.set_picked(())
        if self._hover is not None:
            self._hover = None
            self.update()
        super().leaveEvent(e)

    def paintEvent(self, e):
        super().paintEvent(e)
        if self._hover is not None and self.viewer.tool == "edittext":
            p = QPainter(self)
            p.setPen(QPen(QColor(47, 111, 235), 1, Qt.DashLine))
            p.setBrush(QColor(47, 111, 235, 28))
            p.drawRect(self._hover)
            p.end()
        if self._picked:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor(217, 48, 37), 1.5))
            p.setBrush(QColor(217, 48, 37, 45))
            for shape in self._picked:
                p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in shape]))
            p.end()
        if not self._drag or len(self._drag) < 2:
            return
        tool = self.viewer.tool
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(self.viewer.tool_color(), 2)
        a, b = self._drag[0], self._drag[-1]
        if tool == "ink":
            path = QPainterPath(a)
            for q in self._drag[1:]:
                path.lineTo(q)
            p.setPen(pen)
            p.drawPath(path)
        elif tool == "arrow":
            p.setPen(pen)
            p.drawLine(a, b)
        elif tool == "select":
            pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.drawRect(self._sel.translated(b - a))
        else:
            pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            r = QRectF(a, b).normalized()
            p.drawEllipse(r) if tool == "ellipse" else p.drawRect(r)
        p.end()

    def set_placeholder(self, w, h):
        self.setFixedSize(int(w), int(h))
        self.clear()
        self.rendered_zoom = None

    def render(self, force=False):
        v = self.viewer
        if not force and self.rendered_zoom == v.zoom:
            return
        page = v.doc[self.index]
        pix = page.get_pixmap(matrix=pymupdf.Matrix(v.zoom, v.zoom), alpha=False)
        img = pix_to_qimage(pix)
        hits = v.matches_by_page.get(self.index, [])
        if hits:
            p = QPainter(img)
            for gi, r in hits:
                r = r * page.rotation_matrix  # search rects are unrotated; the image is not
                cur = gi == v.current_match
                p.fillRect(QRectF(r.x0 * v.zoom, r.y0 * v.zoom,
                                  r.width * v.zoom, r.height * v.zoom),
                           QColor(255, 120, 0, 150) if cur else QColor(255, 220, 0, 110))
            p.end()
        self.setPixmap(QPixmap.fromImage(img))
        self.setFixedSize(img.width(), img.height())
        self.rendered_zoom = v.zoom


# ------------------------------------------------------------- main window
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1300, 860)
        self.setAcceptDrops(True)

        self.doc = None
        self.path = None
        self.password = None
        self.dirty = False
        self.zoom = 1.3
        self.undo_stack = []
        self.pages = []
        self.matches = []          # list of (page_index, Rect)
        self.matches_by_page = {}  # page -> [(global_index, Rect)]
        self.current_match = -1
        self.last_query = ""
        self.tool = None
        self.tool_colors = {k: QColor(*DEFAULT_COLORS.get(k, (220, 40, 40)))
                            for k, _, _ in ANNOT_TOOLS}
        self._te = None              # TextEditor of the open document
        self._line_cache = {}        # page index -> text rows and paragraphs
        self._editor = None          # open ParagraphEdit
        self._font_files = load_font_files()  # font name -> font file the person chose
        self._fonts_written = False  # text edits embedded fonts: trim them on save
        self._qt_families = {}
        self._objects = None         # pdfobjects.Store of the open document
        self._scans = {}             # page index -> PageScan
        self.removing = False        # the Remove Logo dialog is open

        self._build_ui()
        self._update_actions()

        self._asked_update = False   # the person pressed Check for updates: always answer
        self._updating = False       # an install has started; the app is closing
        self.updater = updater.Updater(VERSION, data_dir(), self)
        self.updater.ready.connect(self._update_ready)
        self.updater.available.connect(self._update_available)
        self.updater.current.connect(self._update_current)
        self.updater.failed.connect(self._update_failed)
        self.updater.progress.connect(self._update_progress)
        self._update_timer = QTimer(self, interval=4 * 3600 * 1000, timeout=self._auto_check)

    # ---------------------------------------------------------------- UI
    def _build_ui(self):
        tb = QToolBar("Main")
        tb.setMovable(False)
        tb.setIconSize(QSize(18, 18))
        self.addToolBar(tb)

        def act(text, slot, shortcut=None, tip=None):
            a = QAction(text, self)
            a.triggered.connect(slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.setToolTip(tip or text)
            tb.addAction(a)
            return a

        self.a_open = act("📂 Open", self.open_dialog, "Ctrl+O")
        self.a_save = act("💾 Save", self.save, "Ctrl+S")
        self.a_saveas = act("Save As", self.save_as, "Ctrl+Shift+S")
        self.a_undo = act("↶ Undo", self.undo, "Ctrl+Z")
        tb.addSeparator()
        self.a_find = act("🔍 Find", self.show_find, "Ctrl+F")
        self.a_extract = act("📄 Extract Text", self.extract_text_dialog, "Ctrl+E")
        tb.addSeparator()
        self.a_zout = act("−", lambda: self.set_zoom(self.zoom / 1.2), "Ctrl+-", "Zoom out")
        self.zoom_label = QLabel(" 130% ")
        tb.addWidget(self.zoom_label)
        self.a_zin = act("+", lambda: self.set_zoom(self.zoom * 1.2), "Ctrl+=", "Zoom in")
        self.a_fit = act("Fit", self.fit_width, "Ctrl+0", "Fit width")
        tb.addSeparator()
        self.a_rotate = act("⟳ Rotate", self.rotate_page, "Ctrl+R", "Rotate current page")
        self.a_delpage = act("🗑 Delete Page", self.delete_pages_dialog)
        self.a_pages = act("Extract Pages", self.extract_pages_dialog)
        self.a_merge = act("➕ Merge", self.merge_dialog, None, "Combine PDFs and images into one PDF")

        self.doc_only = []  # menu actions that need an open document

        def menu_act(menu, text, slot, shortcut=None, needs_doc=True):
            a = menu.addAction(text, slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
                self.addAction(a)  # shortcuts of menu actions work while the menu is closed
            if needs_doc:
                self.doc_only.append(a)
            return a

        def drop_menu(label):
            a = tb.addAction(label)
            m = QMenu(self)
            a.setMenu(m)
            tb.widgetForAction(a).setPopupMode(QToolButton.InstantPopup)
            return a, m

        self.a_tools, tmenu = drop_menu("🧰 Page Tools ▾")
        menu_act(tmenu, "Organize pages…", self.organize_pages, "Ctrl+Shift+O")
        tb.removeAction(self.a_pages)  # room on the main bar for Edit Text
        self.a_pages.setText("Extract pages to a new PDF…")
        tmenu.addAction(self.a_pages)
        menu_act(tmenu, "Watermark…", self.watermark_dialog)
        menu_act(tmenu, "Remove logo / watermark (click it)",
                 lambda: self.set_tool("remove"), "Ctrl+Shift+L")
        menu_act(tmenu, "Header && footer…", self.header_footer_dialog)
        menu_act(tmenu, "Page numbers…", self.page_numbers_dialog)
        menu_act(tmenu, "Crop pages…", self.crop_dialog)
        tmenu.addSeparator()
        menu_act(tmenu, "Split PDF…", self.split_dialog)
        menu_act(tmenu, "Insert blank page after current", self.insert_blank_page)
        menu_act(tmenu, "Insert PDF after current page…", self.insert_pdf_here)
        menu_act(tmenu, "Duplicate current page", self.duplicate_page)
        menu_act(tmenu, "Rotate current page left", self.rotate_left)
        tmenu.addSeparator()
        menu_act(tmenu, "Bookmark current page…", self.add_bookmark, "Ctrl+D")
        menu_act(tmenu, "Flatten annotations…", self.flatten_annotations)

        self.a_convert, cmenu = drop_menu("🔄 Convert ▾")
        menu_act(cmenu, "PDF → Word (.docx)…", self.convert_to_word)
        menu_act(cmenu, "PDF → Excel (tables)…", self.convert_to_excel)
        menu_act(cmenu, "PDF → HTML…", self.convert_to_html)
        menu_act(cmenu, "PDF → Text / Markdown…", self.extract_text_dialog)
        self.a_img_export = menu_act(cmenu, "PDF → Images…", self.export_images)
        cmenu.addSeparator()
        menu_act(cmenu, "Word / Excel / PowerPoint / Text / HTML → PDF…", self.create_pdf_from_file,
                 needs_doc=False)
        menu_act(cmenu, "Images → PDF…", self.images_to_pdf, needs_doc=False)
        cmenu.addSeparator()
        menu_act(cmenu, "Make scanned PDF searchable (OCR)…", self.ocr_dialog)

        more, menu = drop_menu("More ▾")
        menu_act(menu, "New blank PDF", self.new_document, "Ctrl+N", needs_doc=False)
        self.recent_menu = menu.addMenu("Open recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        self.recent_menu.triggered.connect(lambda a: self._open_recent(a.data()))
        menu_act(menu, "Print…", self.print_dialog, "Ctrl+P")
        menu_act(menu, "Go to page…", self.go_to_page_dialog, "Ctrl+G")
        menu.addSeparator()
        menu_act(menu, "Document properties…", self.properties_dialog)
        menu_act(menu, "Attachments…", self.attachments_dialog)
        self.a_compress = menu_act(menu, "Compress / optimise…", self.compress)
        self.a_protect = menu_act(menu, "Password protect…", self.protect)
        self.a_unprotect = menu_act(menu, "Remove password…", self.unprotect)
        self.a_wm = menu_act(menu, "Remove text everywhere (list of words)…", self.bulk_delete_dialog)
        menu.addSeparator()
        menu.addAction("Check for updates…", self.check_updates)
        self.a_autoupdate = menu.addAction("Update automatically")
        self.a_autoupdate.setCheckable(True)
        self.a_autoupdate.setChecked(app_settings().value("autoupdate", True, type=bool))
        self.a_autoupdate.setToolTip("Download new versions and install them when TrickPDF closes")
        self.a_autoupdate.toggled.connect(self._autoupdate_changed)
        menu.addAction(f"About {APP_NAME}", lambda: QMessageBox.about(
            self, APP_NAME, f"{APP_NAME} {VERSION}\nA lightweight PDF editor."))

        # --- annotate toolbar (right-hand column)
        at = QToolBar("Annotate")
        at.setObjectName("annotate")
        at.setMovable(False)
        self.addToolBar(Qt.RightToolBarArea, at)
        self.annot_bar = at
        self.tool_group = QActionGroup(self)
        self.tool_actions = {}
        for key, label, tip in ANNOT_TOOLS:
            a = QAction(label, self)
            a.setCheckable(True)
            a.setToolTip(tip)
            a.setData(key)
            self.tool_group.addAction(a)
            at.addAction(a)
            self.tool_actions[key] = a
        self.tool_actions["browse"].setChecked(True)
        self.tool_group.triggered.connect(lambda a: self.set_tool(a.data()))
        self.tool_actions["edittext"].setShortcut(QKeySequence("Ctrl+T"))
        tb.insertAction(self.a_extract, self.tool_actions["edittext"])  # also on the main bar
        at.addSeparator()
        self.color_btn = ColorButton(self.tool_color(), "Annotation colour")
        self.color_btn.setToolTip("Colour for the selected tool")
        self.color_btn.clicked.connect(self._store_tool_color)
        at.addWidget(self.color_btn)
        at.addWidget(QLabel("Line width"))
        self.width_spin = QSpinBox()
        self.width_spin.setRange(1, 20)
        self.width_spin.setValue(2)
        at.addWidget(self.width_spin)
        at.addWidget(QLabel("Text size"))
        self.font_spin = QSpinBox()
        self.font_spin.setRange(6, 72)
        self.font_spin.setValue(12)
        at.addWidget(self.font_spin)
        at.addWidget(QLabel("Stamp"))
        self.stamp_combo = QComboBox()
        self.stamp_combo.setEditable(True)
        self.stamp_combo.setToolTip("Pick a stamp or type your own text")
        self.stamp_combo.addItems(STAMPS)
        at.addWidget(self.stamp_combo)
        sig = QPushButton("Signature…")
        sig.setToolTip("Draw or load the signature the Sign tool places")
        sig.clicked.connect(self.edit_signature)
        at.addWidget(sig)

        # ---- find bar
        self.findbar = QWidget()
        self.findbar.setObjectName("findbar")
        fl = QHBoxLayout(self.findbar)
        fl.setContentsMargins(10, 6, 10, 6)
        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("Find word or phrase…")
        self.find_edit.setMinimumWidth(260)
        self.find_edit.returnPressed.connect(self.find_or_next)
        self.find_edit.textChanged.connect(lambda: self._find_timer.start(250))
        self._find_timer = QTimer(self, singleShot=True, timeout=self.run_search)
        self.case_cb = QCheckBox("Match case")
        self.word_cb = QCheckBox("Whole word")
        self.case_cb.toggled.connect(self.run_search)
        self.word_cb.toggled.connect(self.run_search)
        self.count_label = QLabel("")
        prev_b = QPushButton("▲"); prev_b.clicked.connect(self.prev_match)
        next_b = QPushButton("▼"); next_b.clicked.connect(self.next_match)
        self.replace_edit = QLineEdit()
        self.replace_edit.setPlaceholderText("Replace with (optional)")
        self.replace_edit.setMinimumWidth(170)
        rep_b = QPushButton("Replace all"); rep_b.clicked.connect(self.replace_all)
        hl_b = QPushButton("Highlight all"); hl_b.clicked.connect(self.highlight_all)
        ex_b = QPushButton("Extract matches"); ex_b.clicked.connect(self.extract_matches)
        del1 = QPushButton("Delete this"); del1.clicked.connect(self.delete_current)
        delall = QPushButton("Delete all"); delall.setObjectName("danger")
        delall.clicked.connect(self.delete_all)
        close_b = QPushButton("✕"); close_b.clicked.connect(self.hide_find)
        for w in (self.find_edit, self.case_cb, self.word_cb, prev_b, next_b,
                  self.count_label):
            fl.addWidget(w)
        fl.addStretch()
        for w in (self.replace_edit, rep_b, hl_b, ex_b, del1, delall, close_b):
            fl.addWidget(w)
        self.findbar.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.findbar.hide()
        QShortcut(QKeySequence("Escape"), self, activated=self.on_escape)
        QShortcut(QKeySequence("F3"), self, activated=self.next_match)
        QShortcut(QKeySequence("Shift+F3"), self, activated=self.prev_match)
        QShortcut(QKeySequence("Ctrl+Shift+Delete"), self, activated=self.delete_all)

        # ---- body
        self.thumbs = ThumbList(self.move_page)
        self.thumbs.setIconSize(QSize(110, 150))
        self.thumbs.setMaximumWidth(170)
        self.thumbs.setSpacing(6)
        self.thumbs.setToolTip("Drag to reorder pages · right-click for page actions")
        self.thumbs.currentRowChanged.connect(self.go_to_page)
        self.thumbs.setContextMenuPolicy(Qt.CustomContextMenu)
        self.thumbs.customContextMenuRequested.connect(self._thumb_menu)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.page_host = QWidget()
        self.page_host.setStyleSheet("background:#15161a;")
        self.page_layout = QVBoxLayout(self.page_host)
        self.page_layout.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.page_layout.setSpacing(14)
        self.scroll.setWidget(self.page_host)
        self.scroll.verticalScrollBar().valueChanged.connect(self._on_scroll)

        self.empty = QLabel("Drop a PDF here, or press Ctrl+O to open one")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setStyleSheet("color:#888; font-size:18px; background:#15161a;")
        self.page_layout.addWidget(self.empty)

        self.outline = QTreeWidget()
        self.outline.setHeaderHidden(True)
        self.outline.setToolTip("Click to jump · right-click to add, rename or delete")
        self.outline.itemClicked.connect(lambda it, _c: self.go_to_page(it.data(0, Qt.UserRole)))
        self.outline.setContextMenuPolicy(Qt.CustomContextMenu)
        self.outline.customContextMenuRequested.connect(self._outline_menu)
        self.side = QTabWidget()
        self.side.addTab(self.thumbs, "Pages")
        self.side.addTab(self.outline, "Bookmarks")
        self.side.setMaximumWidth(210)

        split = QSplitter()
        split.addWidget(self.side)
        split.addWidget(self.scroll)
        split.setStretchFactor(1, 1)

        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        self.updatebar = QWidget()
        self.updatebar.setObjectName("updatebar")
        self.updatebar.setAttribute(Qt.WA_StyledBackground)
        ul = QHBoxLayout(self.updatebar)
        ul.setContentsMargins(12, 6, 10, 6)
        self.update_label = QLabel("")
        self.update_btn = QPushButton("Restart and update")
        self.update_btn.setObjectName("accent")
        self.update_btn.clicked.connect(self.update_now)
        later = QPushButton("Later")
        later.clicked.connect(self.updatebar.hide)
        ul.addWidget(self.update_label)
        ul.addStretch()
        ul.addWidget(self.update_btn)
        ul.addWidget(later)
        self.updatebar.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.updatebar.hide()
        cl.addWidget(self.updatebar)
        cl.addWidget(self.findbar)
        cl.addWidget(split)
        self.setCentralWidget(central)

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.page_status = QLabel("")
        self.status.addPermanentWidget(self.page_status)

    def _update_actions(self):
        has = self.doc is not None
        for a in (self.a_save, self.a_saveas, self.a_find, self.a_extract,
                  self.a_zout, self.a_zin, self.a_fit, self.a_rotate,
                  self.a_delpage, self.a_pages, self.a_img_export,
                  self.a_compress, self.a_protect, self.a_unprotect, self.a_wm,
                  self.a_tools, *self.doc_only):
            a.setEnabled(has)
        self.annot_bar.setEnabled(has)
        self.tool_actions["edittext"].setEnabled(has)
        self.a_undo.setEnabled(bool(self.undo_stack))
        name = os.path.basename(self.path) if self.path else "Untitled"
        self.setWindowTitle(f"{'• ' if self.dirty else ''}{name} — {APP_NAME}"
                            if has else APP_NAME)

    # ----------------------------------------------------------- drag/drop
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls()]
        files = [f for f in files if can_combine(f)]
        if len(files) == 1 and files[0].lower().endswith(".pdf"):
            if self.maybe_save():
                self.open_file(files[0])
        elif files:  # let the drop finish before a dialog opens
            QTimer.singleShot(0, lambda: self.combine(files))

    # ------------------------------------------------------------- file io
    def maybe_save(self):
        if not self.dirty:
            return True
        r = QMessageBox.question(self, APP_NAME, "Save changes to this PDF?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save()
        return r == QMessageBox.Discard

    def open_dialog(self):
        if not self.maybe_save():
            return
        files, _ = QFileDialog.getOpenFileNames(
            self, "Open (select several to combine them)", "",
            f"PDFs and images (*.pdf {IMAGE_FILTER});;PDF files (*.pdf);;All files (*)")
        if len(files) == 1:
            self.open_file(files[0])
        elif files:
            self.combine(files, fresh=True)

    def open_file(self, path):
        try:
            doc = pymupdf.open(path)
        except Exception as ex:
            QMessageBox.critical(self, APP_NAME, f"Could not open file:\n{ex}")
            return
        self.password = None
        if doc.needs_pass:
            pw, ok = QInputDialog.getText(self, "Password", "This PDF is password protected:",
                                          QLineEdit.Password)
            if not ok or not doc.authenticate(pw):
                QMessageBox.warning(self, APP_NAME, "Wrong password.")
                return
            self.password = pw
        original = path
        if not doc.is_pdf:  # e.g. XPS/EPUB/images -> convert
            try:
                doc = pymupdf.open("pdf", doc.convert_to_pdf())
            except Exception as ex:
                QMessageBox.critical(self, APP_NAME, f"Could not open file:\n{ex}")
                return
            path = None  # Save must ask for a name, not write a PDF over the picture
        self.doc = doc
        self.path = path
        self.dirty = False
        self.undo_stack.clear()
        self.clear_search()
        self.rebuild()
        QTimer.singleShot(0, self.fit_width)
        self._add_recent(original)
        self.status.showMessage(f"Opened {os.path.basename(original)} — {len(doc)} pages", 4000)

    def _save_to(self, path):
        self.finish_text_edit(True)
        try:
            if self._fonts_written:
                # edited text embedded whole fonts; keep only the characters used
                try:
                    self.doc.subset_fonts()
                except Exception:  # the file is only larger
                    pass
                self._fonts_written = False
                self._te = None
            kw = dict(garbage=3, deflate=True)
            if self.password:
                kw.update(encryption=pymupdf.PDF_ENCRYPT_AES_256,
                          user_pw=self.password, owner_pw=self.password)
            if path == self.path and os.path.exists(path):
                tmp = path + ".trickpdf.tmp"
                self.doc.save(tmp, **kw)
                self.doc.close()
                try:
                    os.replace(tmp, path)
                    self.doc = pymupdf.open(path)
                except OSError as ex:  # e.g. open in another program: keep the work open
                    with open(tmp, "rb") as fh:
                        self.doc = pymupdf.open("pdf", fh.read())
                    if self.password:
                        self.doc.authenticate(self.password)
                    os.remove(tmp)
                    self.rebuild(keep_scroll=True)
                    raise RuntimeError("The file is in use by another program or cannot be "
                                       "changed. Close it there and try again, or use Save As. "
                                       f"Your changes are still open here.\n\n{ex}") from ex
                if self.password:
                    self.doc.authenticate(self.password)
                self.rebuild(keep_scroll=True)
            else:
                self.doc.save(path, **kw)
                self.path = path
        except Exception as ex:
            QMessageBox.critical(self, APP_NAME, f"Save failed:\n{ex}")
            return False
        self.dirty = False
        self._update_actions()
        self._add_recent(path)
        self.status.showMessage(f"Saved {path}", 4000)
        return True

    def save(self):
        if not self.doc:
            return False
        if not self.path:
            return self.save_as()
        return self._save_to(self.path)

    def save_as(self):
        if not self.doc:
            return False
        f, _ = QFileDialog.getSaveFileName(self, "Save PDF as", self.path or "document.pdf",
                                           "PDF files (*.pdf)")
        if not f:
            return False
        if not f.lower().endswith(".pdf"):
            f += ".pdf"
        return self._save_to(f)

    def closeEvent(self, e):
        if not self._updating and not self.maybe_save():
            e.ignore()
            return
        e.accept()
        self._install_on_close()

    # ------------------------------------------------------------- updates
    def start_updates(self):
        """Look for updates shortly after starting, then every few hours."""
        self._update_timer.start()
        QTimer.singleShot(3000, self._auto_check)

    def _auto_check(self):
        if self.a_autoupdate.isChecked() and self.updater.kind and not self.updater.file:
            self.updater.check()

    def _autoupdate_changed(self, on):
        app_settings().setValue("autoupdate", on)
        if on:
            self._auto_check()

    def check_updates(self):
        self._asked_update = True
        if self.updater.file:
            self._update_ready(self.updater.version)
            return
        self.updater.check()
        self.status.showMessage("Checking for updates…", 10000)

    def _update_progress(self, percent):
        if self._asked_update:
            self.status.showMessage(f"Downloading the update… {percent}%", 10000)

    def _update_ready(self, version):
        self._asked_update = False
        self.status.clearMessage()
        self.update_label.setText(
            f"TrickPDF {version} is ready."
            + (" It installs when you close TrickPDF, or right now:" if self._can_install_on_close()
               else ""))
        self.update_btn.setText("Restart and update")
        self.updatebar.show()

    def _update_available(self, version):
        """Newer build, but this copy (e.g. run from source) can't replace itself."""
        self._asked_update = False
        self.status.clearMessage()
        self.update_label.setText(f"TrickPDF {version} is available.")
        self.update_btn.setText("Open the download page")
        self.updatebar.show()

    def _update_current(self):
        if self._asked_update:
            self._asked_update = False
            self.status.clearMessage()
            QMessageBox.information(self, APP_NAME, f"You have the newest version ({VERSION}).")

    def _update_failed(self, why):
        if self._asked_update:  # background checks stay quiet, e.g. when offline
            self._asked_update = False
            self.status.clearMessage()
            QMessageBox.warning(self, APP_NAME, f"Could not get the update:\n{why}")

    def update_now(self):
        """Save, install the update and start again with the same PDF."""
        if not self.updater.file:
            open_externally(updater.RELEASES)
            return
        if updater.others_running():
            QMessageBox.information(self, APP_NAME, "Close the other TrickPDF windows first, "
                                    "then press Restart and update again.")
            return
        if not self.maybe_save():
            return
        try:
            self.updater.install(relaunch=True, document=self.path)
        except Exception as ex:
            QMessageBox.warning(
                self, APP_NAME, f"The update could not be installed:\n{ex}\n\n"
                f"You can download it yourself from\n{updater.RELEASES}")
            return
        self._updating = True
        self.close()
        QApplication.quit()

    def _can_install_on_close(self):
        # An install for all users asks for an administrator: only when told to update.
        return self.a_autoupdate.isChecked() and not (
            self.updater.kind == "installed" and updater.for_everyone())

    def _install_on_close(self):
        if (self._updating or not self.updater.file or not self._can_install_on_close()
                or QApplication.instance().isSavingSession()  # Windows is shutting down
                or updater.others_running()):
            return
        self._updating = True
        try:
            self.updater.install(relaunch=False)
        except Exception:  # stays on this version; the next start tries again
            pass

    # ---------------------------------------------------------------- undo
    def snapshot(self):
        self._push_undo(self.doc.tobytes())

    def _push_undo(self, data):
        self.undo_stack.append(data)
        while len(self.undo_stack) > 1 and (len(self.undo_stack) > MAX_UNDO or
                                            sum(map(len, self.undo_stack)) > MAX_UNDO_BYTES):
            self.undo_stack.pop(0)

    def changed(self):
        self.dirty = True
        self.rebuild(keep_scroll=True)

    def undo(self):
        if not self.undo_stack:
            return
        data = self.undo_stack.pop()
        self.doc = pymupdf.open("pdf", data)
        self.dirty = True
        self.rebuild(keep_scroll=True)
        if self.find_edit.text():
            self.run_search()
        self.status.showMessage("Undone", 2000)

    # ------------------------------------------------------------- viewing
    def rebuild(self, keep_scroll=False):
        self.finish_text_edit(True)  # an open editing box belongs to a page widget
        self._line_cache = {}
        self._objects = None
        pos = self.scroll.verticalScrollBar().value()
        for p in self.pages:
            p.setParent(None)
            p.deleteLater()
        self.pages = []
        self.empty.setVisible(self.doc is None)
        self.thumbs.blockSignals(True)
        self.thumbs.clear()
        if self.doc:
            for i in range(len(self.doc)):
                pw = PageWidget(self, i)
                r = self.doc[i].rect
                pw.set_placeholder(r.width * self.zoom, r.height * self.zoom)
                self.page_layout.addWidget(pw, 0, Qt.AlignHCenter)
                self.pages.append(pw)
                item = QListWidgetItem(str(i + 1))
                item.setTextAlignment(Qt.AlignHCenter)
                self.thumbs.addItem(item)
        self.thumbs.blockSignals(False)
        self._thumb_next = 0
        QTimer.singleShot(0, self._render_thumbs_chunk)
        if keep_scroll:
            QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(pos))
        QTimer.singleShot(10, self._render_visible)
        self._load_outline()
        self._update_actions()

    def _render_thumbs_chunk(self):
        if not self.doc:
            return
        end = min(self._thumb_next + 8, len(self.doc), self.thumbs.count())
        for i in range(self._thumb_next, end):
            self.thumbs.item(i).setIcon(self._thumb_icon(i))
        self._thumb_next = end
        if end < min(len(self.doc), self.thumbs.count()):
            QTimer.singleShot(5, self._render_thumbs_chunk)

    def _thumb_icon(self, i):
        page = self.doc[i]
        s = 110 / max(page.rect.width, 1)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(s, s), alpha=False)
        pm = QPixmap.fromImage(pix_to_qimage(pix))
        icon = QIcon(pm)
        icon.addPixmap(pm, QIcon.Selected)
        return icon

    def page_changed(self, index):
        """Refresh one page after an in-place edit (no rebuild of the page list)."""
        self._line_cache.pop(index, None)
        self._objects = None
        self.dirty = True
        self._update_actions()
        if index < len(self.pages):
            self.pages[index].render(force=True)
        if index < self.thumbs.count():
            self.thumbs.item(index).setIcon(self._thumb_icon(index))

    def _on_scroll(self):
        self._render_visible()
        cur = self.current_page()
        if cur is not None:
            self.thumbs.blockSignals(True)
            self.thumbs.setCurrentRow(cur)
            self.thumbs.blockSignals(False)
            self.page_status.setText(f"Page {cur + 1} / {len(self.doc)}  ")

    def _render_visible(self):
        if not self.pages:
            return
        top = self.scroll.verticalScrollBar().value()
        bottom = top + self.scroll.viewport().height()
        margin = self.scroll.viewport().height()
        # Positions are added up: right after a rebuild the layout has not placed the pages
        # yet, and p.y() would make every page look visible.
        y = self.page_layout.contentsMargins().top()
        for p in self.pages:
            h = p.height()
            if y + h >= top - margin and y <= bottom + margin:
                p.render()
            elif p.rendered_zoom is not None and (y + h < top - 4 * margin or y > bottom + 4 * margin):
                p.clear()  # far away: free its picture (it keeps its size)
                p.rendered_zoom = None
            y += h + self.page_layout.spacing()

    def current_page(self):
        if not self.pages:
            return None
        mid = self.scroll.verticalScrollBar().value() + self.scroll.viewport().height() // 3
        for p in self.pages:
            if p.y() + p.height() + 7 >= mid:
                return p.index
        return self.pages[-1].index

    def go_to_page(self, i):
        if 0 <= i < len(self.pages):
            for p in self.pages:  # after a rebuild: place new pages now, not a moment later
                if p.isHidden():
                    p.show()
            self.page_layout.activate()
            QApplication.sendPostedEvents(self.page_host)
            QApplication.sendPostedEvents(self.scroll)
            self.page_host.resize(self.page_host.width(), max(self.page_host.height(),
                                                              self.page_layout.sizeHint().height()))
            self.scroll.verticalScrollBar().setValue(self.pages[i].y() - 10)

    def set_zoom(self, z):
        if not self.doc:
            return
        self.finish_text_edit(True)
        cur = self.current_page() or 0
        self.zoom = max(0.25, min(z, 6.0))
        self.zoom_label.setText(f" {int(self.zoom * 100)}% ")
        for p in self.pages:
            r = self.doc[p.index].rect
            p.set_placeholder(r.width * self.zoom, r.height * self.zoom)
        QTimer.singleShot(0, lambda: (self.go_to_page(cur), self._render_visible()))

    def fit_width(self):
        if self.doc and len(self.doc):
            w = self.scroll.viewport().width() - 40
            self.set_zoom(w / self.doc[self.current_page() or 0].rect.width)

    def refresh_highlights(self, pages=None):
        for p in self.pages:
            if pages is None or p.index in pages:
                p.render(force=True)

    # -------------------------------------------------------------- search
    def show_find(self):
        if not self.doc:
            return
        self.findbar.show()
        self.find_edit.setFocus()
        self.find_edit.selectAll()

    def hide_find(self):
        if self.findbar.isVisible():
            self.findbar.hide()
            self.clear_search()
            self.refresh_highlights()

    def clear_search(self):
        self.matches, self.matches_by_page, self.current_match = [], {}, -1
        self.count_label.setText("")

    def search_doc(self, query, case=False, whole=False):
        """Return list of (page_index, Rect) for every occurrence."""
        out = []
        if not query:
            return out
        for pno in range(len(self.doc)):
            page = self.doc[pno]
            for r in page.search_for(query):
                if case and query not in page.get_textbox(r):
                    continue
                if whole and not self._is_whole_word(page, r, query):
                    continue
                out.append((pno, r))
        return out

    @staticmethod
    def _is_whole_word(page, r, query):
        exact = page.get_textbox(r)
        wide = page.get_textbox(pymupdf.Rect(r.x0 - r.height, r.y0, r.x1 + r.height, r.y1))
        i = wide.lower().find(exact.lower())
        if i < 0:
            return True
        before = wide[i - 1] if i > 0 else " "
        after = wide[i + len(exact)] if i + len(exact) < len(wide) else " "
        return not (before.isalnum() or after.isalnum())

    def run_search(self):
        if not self.doc:
            return
        q = self.find_edit.text()
        self.last_query = q
        old_pages = set(self.matches_by_page)
        self.matches = self.search_doc(q, self.case_cb.isChecked(), self.word_cb.isChecked())
        self.matches_by_page = {}
        for gi, (pno, r) in enumerate(self.matches):
            self.matches_by_page.setdefault(pno, []).append((gi, r))
        self.current_match = 0 if self.matches else -1
        self._update_count()
        self.refresh_highlights(old_pages | set(self.matches_by_page))
        if self.matches:
            self._goto_match()

    def _update_count(self):
        if not self.find_edit.text():
            self.count_label.setText("")
        elif not self.matches:
            self.count_label.setText("<span style='color:#ff7b72'>No matches</span>")
        else:
            pages = len(self.matches_by_page)
            self.count_label.setText(f"{self.current_match + 1} of {len(self.matches)} "
                                     f"({pages} page{'s' if pages != 1 else ''})")

    def find_or_next(self):
        if self.find_edit.text() != self.last_query:
            self.run_search()
        else:
            self.next_match()

    def _goto_match(self):
        if self.current_match < 0:
            return
        pno, r = self.matches[self.current_match]
        p = self.pages[pno]
        self.refresh_highlights(set(self.matches_by_page))
        r = r * self.doc[pno].rotation_matrix
        y = p.y() + int(r.y0 * self.zoom) - self.scroll.viewport().height() // 3
        self.scroll.verticalScrollBar().setValue(max(0, y))
        self._update_count()

    def next_match(self):
        if self.matches:
            self.current_match = (self.current_match + 1) % len(self.matches)
            self._goto_match()

    def prev_match(self):
        if self.matches:
            self.current_match = (self.current_match - 1) % len(self.matches)
            self._goto_match()

    # ------------------------------------------------- delete / replace text
    def _redact(self, hits, replacement=None):
        """Truly remove the text under each rect (and optionally write new text)."""
        by_page = {}
        for pno, r in hits:
            by_page.setdefault(pno, []).append(r)
        for pno, rects in by_page.items():
            page = self.doc[pno]
            for r in rects:
                if replacement:
                    fs = max(4, min(r.height * 0.78, 40))
                    page.add_redact_annot(r, text=replacement, fontsize=fs,
                                          fill=(1, 1, 1), text_color=(0, 0, 0),
                                          align=pymupdf.TEXT_ALIGN_LEFT)
                else:
                    page.add_redact_annot(r, fill=False)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                                  graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)

    def delete_current(self):
        if self.current_match < 0:
            return
        self.snapshot()
        idx = self.current_match
        self._redact([self.matches[idx]])
        self.changed()
        self.run_search()
        if self.matches:
            self.current_match = min(idx, len(self.matches) - 1)
            self._goto_match()
        self.status.showMessage("Deleted 1 match", 3000)

    def delete_all(self):
        if not self.matches:
            if self.findbar.isVisible():
                self.status.showMessage("Nothing to delete — search for something first", 3000)
            return
        n, q = len(self.matches), self.find_edit.text()
        r = QMessageBox.warning(
            self, "Delete all matches",
            f"Remove all {n} occurrence(s) of “{q}” from {len(self.matches_by_page)} page(s)?"
            "\n\nThe text is removed from the PDF itself (you can Undo with Ctrl+Z before saving).",
            QMessageBox.Yes | QMessageBox.Cancel)
        if r != QMessageBox.Yes:
            return
        self.snapshot()
        self._redact(self.matches)
        self.changed()
        self.run_search()
        self.status.showMessage(f"Deleted {n} occurrence(s) of “{q}”", 5000)

    def replace_all(self):
        rep = self.replace_edit.text()
        if not self.matches:
            return
        if not rep:
            return self.delete_all()
        n = len(self.matches)
        if QMessageBox.question(
                self, "Replace all",
                f"Replace {n} occurrence(s) of “{self.find_edit.text()}” with “{rep}”?"
        ) != QMessageBox.Yes:
            return
        self.snapshot()
        try:
            left, warnings = self._replace_in_lines(self.matches, self.find_edit.text(), rep)
        except Exception as ex:  # leave the document as it was
            self.doc = pymupdf.open("pdf", self.undo_stack.pop())
            self.rebuild(keep_scroll=True)
            QMessageBox.warning(self, APP_NAME, f"Replace failed:\n{ex}")
            return
        if left:  # a phrase split over two lines: plain replacement text
            self._redact(left, replacement=rep)
        self.changed()
        self.run_search()
        note = f" ({len(left)} split over lines were written in a standard font)" if left else ""
        self.status.showMessage(f"Replaced {n} occurrence(s){note}. " + " ".join(dict.fromkeys(warnings)),
                                8000)

    def _replace_in_lines(self, hits, query, rep):
        """Replace matches inside their own lines, in the line's own font.
        Returns (hits that span lines and could not be done so, font warnings)."""
        pat = re.escape(query)
        if self.word_cb.isChecked():
            pat = rf"(?<!\w){pat}(?!\w)"
        rx = re.compile(pat, 0 if self.case_cb.isChecked() else re.IGNORECASE)
        te = self.text_editor()
        by_page, left, warnings = {}, [], []
        for pno, r in hits:
            by_page.setdefault(pno, []).append(r)
        for pno, rects in by_page.items():
            page = self.doc[pno]
            plans, done = [], set()
            for line in TextEditor.lines(page):
                lr = pymupdf.Rect(line["bbox"])
                mine = {i for i, r in enumerate(rects) if i not in done and
                        lr.contains(pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2))}
                if not mine:
                    continue
                new, k = rx.subn(lambda m: rep, TextEditor.line_text(line))
                if k:
                    plans.append(te.plan(page, line, new))
                    done |= mine
            warnings += te.apply(page, plans)
            self._fonts_written = self._fonts_written or bool(plans)
            left += [(pno, r) for i, r in enumerate(rects) if i not in done]
        return left, warnings

    def highlight_all(self):
        if not self.matches:
            return
        self.snapshot()
        for pno, r in self.matches:
            self.doc[pno].add_highlight_annot(r)
        self.changed()
        self.status.showMessage(f"Highlighted {len(self.matches)} match(es)", 3000)

    def bulk_delete_dialog(self):
        text, ok = QInputDialog.getMultiLineText(
            self, "Remove text everywhere",
            "Words or phrases to remove from every page (one per line):")
        if not ok or not text.strip():
            return
        terms = [t for t in (x.strip() for x in text.splitlines()) if t]
        hits = []
        for t in terms:
            hits += self.search_doc(t)
        if not hits:
            QMessageBox.information(self, APP_NAME, "None of those were found.")
            return
        if QMessageBox.warning(self, APP_NAME, f"Remove {len(hits)} occurrence(s) of "
                               f"{len(terms)} term(s)?", QMessageBox.Yes | QMessageBox.Cancel
                               ) != QMessageBox.Yes:
            return
        self.snapshot()
        self._redact(hits)
        self.changed()
        if self.find_edit.text():
            self.run_search()
        self.status.showMessage(f"Removed {len(hits)} occurrence(s)", 5000)

    # --------------------------------------------------------- extraction
    def extract_text_dialog(self):
        if not self.doc:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Extract text")
        form = QFormLayout(dlg)
        scope = QComboBox()
        scope.addItems(["All pages", "Current page", "Page range…"])
        rng = QLineEdit()
        rng.setPlaceholderText("e.g. 1-3, 5, 9-")
        rng.setEnabled(False)
        scope.currentIndexChanged.connect(lambda i: rng.setEnabled(i == 2))
        headers = QCheckBox("Add “Page N” headings")
        headers.setChecked(True)
        layout = QCheckBox("Keep original layout (columns/spacing)")
        form.addRow("Pages:", scope)
        form.addRow("Range:", rng)
        form.addRow(headers)
        form.addRow(layout)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if not dlg.exec():
            return
        n = len(self.doc)
        if scope.currentIndex() == 0:
            pages = list(range(n))
        elif scope.currentIndex() == 1:
            pages = [self.current_page() or 0]
        else:
            pages = self._pages_from(rng.text(), empty_means_all=False)
        if not pages:
            QMessageBox.warning(self, APP_NAME, "No valid pages selected.")
            return
        blocks = []
        empty = 0
        for p in pages:
            pg = self.doc[p]
            t = (pg.get_text("text", sort=True) if not layout.isChecked()
                 else self._layout_text(pg))
            if not t.strip():
                empty += 1
            blocks.append((f"Page {p + 1}" if headers.isChecked() else None, t))
        self._save_text(blocks, "text")
        if empty == len(pages):
            QMessageBox.information(self, APP_NAME, "No selectable text was found. "
                                    "This PDF is probably scanned images (needs OCR).")

    @staticmethod
    def _layout_text(page):
        try:
            return page.get_text("text", flags=pymupdf.TEXT_PRESERVE_WHITESPACE, sort=True)
        except Exception:
            return page.get_text()

    def extract_matches(self):
        """Write every line containing the search term to a separate document."""
        q = self.find_edit.text().strip()
        if not q or not self.matches:
            return
        blocks = []
        for pno in sorted(self.matches_by_page):
            page = self.doc[pno]
            lines = []
            for b in page.get_text("dict")["blocks"]:
                for line in b.get("lines", []):
                    txt = "".join(s["text"] for s in line["spans"])
                    hay = txt if self.case_cb.isChecked() else txt.lower()
                    needle = q if self.case_cb.isChecked() else q.lower()
                    if needle in hay:
                        lines.append(txt.strip())
            if not lines:  # phrase spans lines – fall back to rect text
                lines = [page.get_textbox(r + (-200, -2, 200, 2)).strip()
                         for _, r in self.matches_by_page[pno]]
            blocks.append((f"Page {pno + 1}", "\n".join(dict.fromkeys(lines))))
        self._save_text(blocks, f"matches for “{q}”")

    def _save_text(self, blocks, what):
        base = os.path.splitext(os.path.basename(self.path or "document"))[0]
        f, flt = QFileDialog.getSaveFileName(
            self, "Save extracted text", f"{base} - extracted.docx",
            "Word document (*.docx);;Text file (*.txt);;Markdown (*.md)")
        if not f:
            return
        if not os.path.splitext(f)[1]:
            f += ".docx" if "docx" in flt else ".md" if ".md" in flt else ".txt"
        try:
            write_text_document(f, f"{base} — {what}", blocks)
        except Exception as ex:
            QMessageBox.critical(self, APP_NAME, str(ex))
            return
        self.status.showMessage(f"Extracted {what} → {f}", 6000)
        if QMessageBox.question(self, APP_NAME, "Text extracted. Open the file now?") == QMessageBox.Yes:
            open_externally(f)

    # ----------------------------------------------------------- page tools
    # Slots connected to actions take no extra parameters: Qt passes `checked`
    # to any parameter they declare.
    def rotate_page(self):
        self._rotate(self.current_page(), 90)

    def rotate_left(self):
        self._rotate(self.current_page(), -90)

    def _rotate(self, p, delta):
        if p is None:
            return
        self.snapshot()
        page = self.doc[p]
        page.set_rotation((page.rotation + delta) % 360)
        self.changed()

    def _pages_from(self, spec, empty_means_all=True):
        """Zero-based pages for a range text; [] (after telling the user) if it is invalid."""
        n = len(self.doc)
        if not spec.strip():
            return list(range(n)) if empty_means_all else []
        try:
            return parse_ranges(spec, n)
        except ValueError:
            QMessageBox.warning(self, APP_NAME,
                                f"“{spec}” is not a valid page range. Use e.g. 1-3, 5, 9-")
            return []

    def _ask_pages(self, title, default):
        txt, ok = QInputDialog.getText(self, title, f"Pages (1-{len(self.doc)}), e.g. 1-3, 5:",
                                       text=default)
        return self._pages_from(txt, empty_means_all=False) if ok else None

    def delete_pages_dialog(self):
        cur = (self.current_page() or 0) + 1
        pages = self._ask_pages("Delete pages", str(cur))
        if not pages:
            return
        if len(pages) >= len(self.doc):
            QMessageBox.warning(self, APP_NAME, "A PDF must keep at least one page.")
            return
        self.snapshot()
        self.doc.delete_pages(pages)
        self.clear_search()
        self.changed()
        self.status.showMessage(f"Deleted {len(pages)} page(s)", 3000)

    def extract_pages_dialog(self):
        pages = self._ask_pages("Extract pages to new PDF", f"1-{len(self.doc)}")
        if not pages:
            return
        f, _ = QFileDialog.getSaveFileName(self, "Save pages as", "pages.pdf", "PDF files (*.pdf)")
        if not f:
            return
        out = pymupdf.open()
        for p in pages:
            out.insert_pdf(self.doc, from_page=p, to_page=p)
        out.save(f, garbage=3, deflate=True)
        self.status.showMessage(f"Saved {len(pages)} page(s) to {f}", 5000)

    def merge_dialog(self):
        self.combine()

    def combine(self, files=(), fresh=False):
        """Join PDFs and pictures, before or after the open PDF or into a new one
        (when nothing is open, or fresh)."""
        self.finish_text_edit(True)
        current = None
        if self.doc and not fresh:
            n = len(self.doc)
            name = os.path.basename(self.path) if self.path else "Untitled"
            current = f"{name}   (open now, {n} page{'s' if n != 1 else ''})"
        dlg = CombineDialog(self, current, files)
        if not files:
            dlg.choose()
            if not any(dlg.order()):
                return
        if not dlg.exec():
            return
        order = dlg.order()
        if any(order):
            _, err = self._busy(self._combine, order)
            if err:
                QMessageBox.critical(self, APP_NAME, f"Could not combine the files:\n{err}")

    def _combine(self, order):
        fresh = None not in order  # the open PDF is not one of the rows
        # Work on a copy, so a file that fails half way leaves the open PDF as it was.
        before = None if fresh else self.doc.tobytes()
        out = pymupdf.open() if fresh else pymupdf.open("pdf", before)
        at, first, added = 0, None, 0
        for entry in order:
            if entry is None:
                at = len(out)
                continue
            with load_as_pdf(*entry) as src:
                try:
                    n = len(src)
                    out.insert_pdf(src, start_at=at if at < len(out) else -1)
                except Exception as ex:
                    raise RuntimeError(f"{os.path.basename(entry[0])}: {ex}") from ex
            first = at if first is None else first
            at += n
            added += n
        if fresh:
            self.path = self.password = None
            self.undo_stack.clear()
        else:
            self._push_undo(before)
        self.doc = out
        self._pages_reordered(first, f"Combined: added {added} page(s). Now {len(out)} pages. "
                              "Save to keep it.")
        if fresh:
            QTimer.singleShot(0, self.fit_width)

    def export_images(self):
        d = QFileDialog.getExistingDirectory(self, "Folder to save page images")
        if not d:
            return
        dpi, ok = QInputDialog.getInt(self, "Image quality", "DPI:", 150, 50, 600)
        if not ok:
            return
        base = os.path.splitext(os.path.basename(self.path or "page"))[0]
        for i, page in enumerate(self.doc):
            page.get_pixmap(dpi=dpi).save(os.path.join(d, f"{base}_p{i + 1}.png"))
        self.status.showMessage(f"Exported {len(self.doc)} images to {d}", 5000)

    def images_to_pdf(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "Choose images", "",
            f"Images ({IMAGE_FILTER})")
        if not files:
            return
        out, skipped = pymupdf.open(), []
        for f in in_name_order(files):
            try:
                with load_as_pdf(f) as img:
                    out.insert_pdf(img)
            except Exception as ex:
                skipped.append(f"{os.path.basename(f)}: {ex}")
        if skipped:
            QMessageBox.warning(self, APP_NAME, "Could not read:\n" + "\n".join(skipped))
        if not len(out):
            return
        f, _ = QFileDialog.getSaveFileName(self, "Save PDF", "images.pdf", "PDF files (*.pdf)")
        if f:
            out.save(f)
            if QMessageBox.question(self, APP_NAME, "Open the new PDF?") == QMessageBox.Yes:
                if self.maybe_save():
                    self.open_file(f)

    def compress(self):
        f, _ = QFileDialog.getSaveFileName(
            self, "Save compressed copy",
            os.path.splitext(self.path or "doc")[0] + " (compressed).pdf",
            "PDF files (*.pdf)")
        if not f:
            return
        before = len(self.doc.tobytes())
        tmp = pymupdf.open("pdf", self.doc.tobytes())
        try:
            tmp.rewrite_images(dpi_threshold=160, dpi_target=120, quality=70)
        except Exception:
            pass
        tmp.subset_fonts()
        tmp.save(f, garbage=4, deflate=True, clean=True)
        after = os.path.getsize(f)
        QMessageBox.information(self, APP_NAME,
                                f"Saved: {before / 1024:.0f} KB → {after / 1024:.0f} KB")

    def protect(self):
        pw, ok = QInputDialog.getText(self, "Password protect", "New password:", QLineEdit.Password)
        if ok and pw:
            self.password = pw
            self.dirty = True
            self._update_actions()
            self.status.showMessage("Password will be applied when you save", 4000)

    def unprotect(self):
        self.password = None
        self.dirty = True
        self._update_actions()
        self.status.showMessage("Password will be removed when you save", 4000)

    # ------------------------------------------------------------ annotate
    def tool_color(self):
        return self.tool_colors.get(self.tool or "browse")

    def _store_tool_color(self):
        if self.tool:
            self.tool_colors[self.tool] = self.color_btn.color

    def tool_cursor(self):
        return {None: Qt.ArrowCursor, "edittext": Qt.IBeamCursor}.get(self.tool, Qt.CrossCursor)

    def set_tool(self, key):
        self.finish_text_edit(True)
        self.tool = None if key == "browse" else key
        self.tool_actions[key].setChecked(True)
        for p in self.pages:
            p.setCursor(self.tool_cursor())
            if p._hover is not None:
                p._hover = None
                p.update()
            p.set_picked(())
        self.color_btn.set_color(self.tool_color())
        self.color_btn.setEnabled(self.tool not in (None, "erase", "select", "sign", "image", "edittext",
                                               "remove"))
        if self.tool:
            self.status.showMessage(f"{self.tool_actions[key].toolTip()}  ·  Esc to stop", 6000)

    def on_escape(self):
        if self._editor:
            self.finish_text_edit(False)
        elif self.tool:
            self.set_tool("browse")
        else:
            self.hide_find()

    # ------------------------------------------------------------- edit text
    def text_editor(self):
        if self._te is None or self._te.doc is not self.doc:
            self._te = TextEditor(self.doc, self._font_files)
            self._line_cache = {}
        return self._te

    def _page_text(self, index):
        self.text_editor()
        if index not in self._line_cache:
            self._line_cache[index] = {"rows": TextEditor.rows(self.doc[index]), "paras": {}}
        return self._line_cache[index]

    def page_lines(self, index):
        """The text rows of a page (cached until the page changes)."""
        return self._page_text(index)["rows"]

    def _paragraph_under(self, index, point):
        """(page, paragraph rows, row) at an on-screen page point; rows None if no text is there."""
        page = self.doc[index]
        cache = self._page_text(index)
        row = TextEditor.line_at(cache["rows"], pymupdf.Point(point) * page.derotation_matrix)
        if row is None:
            return page, None, None
        if id(row) not in cache["paras"]:
            cache["paras"][id(row)] = TextEditor.paragraph_at(cache["rows"], row)
        return page, cache["paras"][id(row)], row

    @staticmethod
    def _rows_rect(rows):
        r = pymupdf.Rect(rows[0]["bbox"])
        for row in rows[1:]:
            r |= pymupdf.Rect(row["bbox"])
        return r

    def text_line_rect(self, index, point):
        """On-screen rect (widget pixels) of the paragraph under point, or None."""
        if not self.doc:
            return None
        page, para, _ = self._paragraph_under(index, point)
        if para is None:
            return None
        r = self._rows_rect(para) * page.rotation_matrix
        z = self.zoom
        return QRectF(r.x0 * z - 2, r.y0 * z - 1, r.width * z + 4, r.height * z + 2)

    def _qt_family(self, span):
        """A Qt font family that looks like the span's font, for the editing box."""
        key = font_key(span["font"])
        if key not in self._qt_families:
            fam = None
            path = self._font_files.get(key) or system_fonts().get(key)
            if path:
                fid = QFontDatabase.addApplicationFont(path)
                fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
                fam = fams[0] if fams else None
            fl = span["flags"]
            self._qt_families[key] = fam or ("Courier New" if fl & F_MONO else
                                             "Times New Roman" if fl & F_SERIF else "Arial")
        return self._qt_families[key]

    def begin_text_edit(self, index, point):
        """Open an editing box over the paragraph of text at an on-screen page point."""
        self.finish_text_edit(True)
        if not self.doc or index >= len(self.pages):
            return False
        page, para, row = self._paragraph_under(index, point)
        if para is None:
            self.status.showMessage("There is no text there. To add new text, use the Text box tool.", 5000)
            return False
        pt = pymupdf.Point(point) * page.derotation_matrix
        styled, starts = TextEditor.styled(para)
        k = next(i for i, r in enumerate(para) if r is row)
        at = min(starts[k] + TextEditor.char_index(row, pt), len(styled))
        span = styled[min(at, len(styled) - 1)][1]
        z = self.zoom
        ed = ParagraphEdit(self.pages[index], self, self.doc, index, para)
        bold = "bold" if span["flags"] & F_BOLD else "normal"
        italic = "italic" if span["flags"] & F_ITALIC else "normal"
        px = max(6, round(span["size"] * z))
        ed.setStyleSheet(
            f"QPlainTextEdit {{ background:white; color:#{span['color']:06x}; border:1px solid #2f6feb;"
            f" border-radius:0; padding:0; font-family:'{self._qt_family(span)}'; font-size:{px}px;"
            f" font-weight:{bold}; font-style:{italic}; selection-background-color:#9cc0ff;"
            f" selection-color:black; }}")
        ed.document().setDocumentMargin(1)
        ed.setPlainText(ed.original)
        r = self._rows_rect(para) * page.rotation_matrix
        one = len(para) == 1
        ed.setLineWrapMode(QPlainTextEdit.NoWrap if one else QPlainTextEdit.WidgetWidth)
        frame = 2 * ed.frameWidth() + 4

        def fit():
            fm = ed.fontMetrics()
            if one:
                w = max(fm.horizontalAdvance(line) for line in (ed.text().split("\n") or [""]))
                ed.resize(max(int(r.width * z) + 8, w + px + 12),
                          max(int(r.height * z) + 4, ed.text().count("\n") * fm.lineSpacing()
                              + fm.lineSpacing() + frame))
            else:
                ed.resize(int(r.width * z) + 8 + frame, ed.height())
                lines = max(1, int(ed.document().size().height()))
                ed.resize(ed.width(), max(int(r.height * z) + 4, lines * fm.lineSpacing() + frame))
        ed.textChanged.connect(fit)
        ed.move(int(r.x0 * z) - 4, int(r.y0 * z) - 3)
        fit()
        cur = ed.textCursor()
        cur.setPosition(min(at, len(ed.original)))
        ed.setTextCursor(cur)
        ed.show()
        QTimer.singleShot(0, fit)  # the document lays out once shown
        ed.setFocus()
        self._editor = ed
        self.status.showMessage("Type your change · Enter to apply · Shift+Enter for a new line · Esc to cancel",
                                8000)
        return True

    def finish_text_edit(self, commit=True):
        ed, self._editor = self._editor, None
        if ed is None:
            return
        new = ed.text()
        ed.hide()
        ed.deleteLater()
        if commit and ed.doc is self.doc and new.strip() != ed.original.strip():
            self.apply_text_edit(ed.index, ed.rows, new)

    def _resolve_fonts(self, page, rows, new):
        """Plan the edit. Where the PDF's copy of a font lacks a typed letter and the
        font is not installed, ask for its font file rather than use a lookalike.
        Returns the plan, or None if the person cancelled."""
        te = self.text_editor()
        asked = set()
        while True:
            plan = te.plan_paragraph(page, rows, new)
            if plan is None:
                return None
            todo = [(font, i) for font, i in plan["missing"].items()
                    if not i["installed"] and i["key"] not in asked]
            if not todo:
                return plan
            font, info = todo[0]
            asked.add(info["key"])
            name = re.sub(r"^[A-Z]{6}\+", "", font)
            letters = "".join(sorted(info["chars"]))
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Question)
            box.setWindowTitle("Font needed")
            box.setText(f"“{letters}” is not in the copy of {name} inside this PDF, "
                        f"and {name} is not installed on this computer.")
            box.setInformativeText(f"To match the document exactly, choose the {name} font file "
                                   f"(.ttf or .otf). TrickPDF remembers it for next time.\n\n"
                                   f"Otherwise it is written in {info['sub']}, which looks similar "
                                   f"but not identical.")
            choose = box.addButton("Choose font file…", QMessageBox.AcceptRole)
            box.addButton(f"Use {info['sub']}", QMessageBox.DestructiveRole)
            cancel = box.addButton(QMessageBox.Cancel)
            box.setDefaultButton(choose)
            box.exec()
            if box.clickedButton() is cancel:
                return None
            if box.clickedButton() is not choose:
                continue
            path, _ = QFileDialog.getOpenFileName(self, f"Choose the {name} font file",
                                                  os.path.expanduser("~"),
                                                  "Fonts (*.ttf *.otf *.ttc);;All files (*)")
            if not path:
                asked.discard(info["key"])
                continue
            try:
                chosen = pymupdf.Font(fontfile=path)
            except Exception as ex:
                QMessageBox.warning(self, APP_NAME, f"That file is not a font TrickPDF can use:\n{ex}")
                asked.discard(info["key"])
                continue
            if font_key(chosen.name) != info["key"] and QMessageBox.question(
                    self, "Font needed", f"That file is {chosen.name}, not {name}. Use it anyway?"
            ) != QMessageBox.Yes:
                asked.discard(info["key"])
                continue
            self._font_files[info["key"]] = path
            save_font_files(self._font_files)
            self._qt_families.pop(info["key"], None)
            te.forget_fonts()

    def apply_text_edit(self, index, rows, new):
        """Make a paragraph read `new`, reflowed in its own fonts. True if the page changed."""
        page = self.doc[index]
        try:
            plan = self._resolve_fonts(page, rows, new)
        except Exception as ex:
            QMessageBox.warning(self, APP_NAME, f"That text could not be changed:\n{ex}")
            return False
        if plan is None:
            return False
        if plan["overflow"] and QMessageBox.question(
                self, "Text no longer fits",
                "The new text needs more lines than the paragraph has, and the extra lines would "
                "run into what is below them or off the page.\n\nApply it anyway?"
        ) != QMessageBox.Yes:
            return False
        self.snapshot()
        try:
            warnings = self.text_editor().apply(page, [plan])
        except Exception as ex:  # leave the document as it was
            self.doc = pymupdf.open("pdf", self.undo_stack.pop())
            self._te = None
            self.rebuild(keep_scroll=True)
            QMessageBox.warning(self, APP_NAME, f"That text could not be changed:\n{ex}")
            return False
        self._fonts_written = True
        self._line_cache.pop(index, None)
        self.page_changed(index)
        if warnings:
            self.status.showMessage(" ".join(warnings), 10000)
        else:
            self.status.showMessage("Text changed · Ctrl+Z to undo", 3000)
        return True

    def annotate(self, index, pts):
        """Add the current tool's annotation. pts are on-screen page points (zoom removed)."""
        tool = self.tool
        if not tool or not self.doc:
            return
        page = self.doc[index]
        m = page.derotation_matrix
        vis = [pymupdf.Point(x, y) for x, y in pts]
        a, b = vis[0] * m, vis[-1] * m
        vrect = pymupdf.Rect(vis[0], vis[-1]).normalize()
        tiny = vrect.width < 5 and vrect.height < 5
        if tool == "erase":
            return self._erase_at(index, vis[0])
        if tool == "remove":
            return self.pick_objects(index, vis[0], None if tiny else vrect)
        if tool == "select":
            if not tiny:
                self._move_annot(index, vis[0], vis[-1])
            return
        if tool in ("sign", "image"):
            return self._place_image(index, tool, vis[0], None if tiny else vrect)
        if tool in ("rect", "ellipse", "arrow") and tiny:
            return
        if tool == "ink" and len(vis) < 2:
            return
        text = None
        if tool in ("note", "textbox"):
            text, ok = QInputDialog.getMultiLineText(
                self, "Sticky note" if tool == "note" else "Text box", "Text:")
            if not ok or not text.strip():
                return
        col = rgb(self.tool_color())
        width = self.width_spin.value()
        self.snapshot()
        try:
            annot = None
            if tool in ("highlight", "underline", "strike"):
                add = {"highlight": page.add_highlight_annot,
                       "underline": page.add_underline_annot,
                       "strike": page.add_strikeout_annot}[tool]
                quads = line_quads(page, pymupdf.Rect(a, b).normalize())
                if not quads:
                    raise ValueError("drag across some text")
                annot = add(quads)
                annot.set_colors(stroke=col)
                annot.update()
            elif tool in ("rect", "ellipse"):
                add = page.add_rect_annot if tool == "rect" else page.add_circle_annot
                annot = add(vrect * m)
                annot.set_colors(stroke=col)
                annot.set_border(width=width)
                annot.update()
            elif tool == "arrow":
                annot = page.add_line_annot(a, b)
                annot.set_colors(stroke=col, fill=col)
                annot.set_border(width=width)
                annot.set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_CLOSED_ARROW)
                annot.update()
            elif tool == "ink":
                annot = page.add_ink_annot([[tuple(p * m) for p in vis]])
                annot.set_colors(stroke=col)
                annot.set_border(width=width)
                annot.update()
            elif tool == "note":
                annot = page.add_text_annot(a, text)
                annot.set_colors(stroke=col)
                annot.update()
            elif tool == "textbox":
                fs = self.font_spin.value()
                if tiny:
                    lines = text.splitlines() or [""]
                    w = max(pymupdf.get_text_length(t, fontname="helv", fontsize=fs)
                            for t in lines) + fs
                    vrect = pymupdf.Rect(vis[0], vis[0] + (w, fs * 1.25 * len(lines) + fs))
                page.add_freetext_annot(vrect * m, text, fontsize=fs, text_color=col,
                                        rotate=page.rotation)
            elif tool == "stamp":
                label = self.stamp_combo.currentText().strip().upper() or STAMPS[0]
                unit = pymupdf.get_text_length(label, fontname="helv", fontsize=1) + 1.2
                if tiny:
                    fs = 20
                    c = vis[0]
                    w, h = unit * fs, fs * 1.9
                    vrect = pymupdf.Rect(c.x - w / 2, c.y - h / 2, c.x + w / 2, c.y + h / 2)
                else:
                    fs = max(6, min(vrect.height / 1.9, vrect.width / unit))
                # Without rich text, the border is drawn in the text colour.
                page.add_freetext_annot(vrect * m, label, fontsize=fs, text_color=col,
                                        border_width=2,
                                        align=pymupdf.TEXT_ALIGN_CENTER, rotate=page.rotation)
        except Exception as ex:
            self.undo_stack.pop()
            self._update_actions()
            self.status.showMessage(f"Nothing added: {ex}", 5000)
            return
        self.page_changed(index)

    def _erase_at(self, index, point):
        """Delete the topmost annotation under an on-screen point."""
        page = self.doc[index]
        hit = annot_at(page, point)
        if hit is None:
            self.status.showMessage("No annotation there", 3000)
            return
        self.snapshot()
        page.delete_annot(page.load_annot(hit))
        self.page_changed(index)

    # ---------------------------------------------- remove logos / watermarks
    def object_scan(self, index, keep=True):
        """What is painted on a page (cached until the document changes)."""
        if self._objects is None or self._objects.doc is not self.doc:
            self._objects, self._scans = pdfobjects.Store(self.doc), {}
        if index in self._scans:
            return self._scans[index]
        scan = pdfobjects.PageScan(self._objects, self.doc[index])
        if keep:
            if len(self._scans) >= 30:
                self._scans.pop(next(iter(self._scans)))
            self._scans[index] = scan
        return scan

    def _outlines(self, index, items):
        """On-screen corners (widget pixels) of each item."""
        m, z = self.doc[index].rotation_matrix, self.zoom
        out = []
        for it in items[:400]:
            r = pymupdf.Rect(it.rect)
            quad = it.quad if it.kind in ("text", "image") else (r.tl, r.tr, r.br, r.bl)
            pts = [pymupdf.Point(p) * m for p in quad]
            out.append(tuple((p.x * z, p.y * z) for p in pts))
        return tuple(out)

    def object_outline(self, index, point):
        """Outline of what a click at an on-screen page point would pick."""
        if not self.doc:
            return ()
        page = self.doc[index]
        try:
            found = self.object_scan(index).at(pymupdf.Point(point) * page.derotation_matrix)
        except Exception:  # a damaged page: nothing to offer
            return ()
        return self._outlines(index, found[0]) if found else ()

    def object_choices(self, index, point, vrect=None):
        """[(label, items or None, area or None)] for a click, or a dragged box."""
        page = self.doc[index]
        m = page.derotation_matrix
        scan = self.object_scan(index)
        if vrect is None:
            return [(pdfobjects.describe(g), g, None) for g in scan.at(point * m)]
        box = vrect * m
        area = (box.x0, box.y0, box.x1, box.y1)
        items = scan.inside(area)
        out, seen = [], set()

        def offer(label, some):
            key = frozenset(id(i) for i in some)
            if some and key not in seen:
                seen.add(key)
                out.append((label, some, None))

        marks = [i for i in items if i.markish]
        if len(marks) < len(items):
            offer("Only the watermark: " + pdfobjects.describe(marks) if marks else "", marks)
        groups = scan.split(items)
        offer(pdfobjects.describe(items) if len(groups) == 1 else "Everything in the box", items)
        offer("Only pictures and drawings", [i for i in items if i.kind != "text"])
        offer("Only text", [i for i in items if i.kind == "text"])
        for g in groups[:8]:
            offer(pdfobjects.describe(g), g)
        if scan.pictures_under(area):
            out.append(("Wipe this area of the scan or picture", None, area))
        return out

    @staticmethod
    def _object_copies(scan, groups):
        """(items in the same place, all items) on a page that match the chosen groups."""
        same, every, copies = {}, {}, 0
        for g in groups:
            # A lone rule or box beside other things is too common to look for elsewhere.
            plain = len(groups) > 1 and len(g) < 3 and all(i.kind == "path" for i in g)
            found = scan.copies(g)
            if not plain:
                copies = max(copies, len(found))
            for moved, items in found:
                if moved < 2:
                    same.update((id(i), i) for i in items)
                if moved < 2 or not plain:
                    every.update((id(i), i) for i in items)
        return list(same.values()), list(every.values()), copies

    def _search_objects(self, index, choices):
        """For each choice: {page: (found in the same place, number of copies)}."""
        scan = self.object_scan(index)
        groups = [scan.split(items) if items else None for _, items, _ in choices]
        out = [{} for _ in choices]
        n = len(self.doc)
        bar = QProgressDialog("Looking for it on the other pages…", "Skip", 0, n, self)
        bar.setWindowModality(Qt.WindowModal)
        bar.setMinimumDuration(700)
        for p in range(n):
            bar.setValue(p)
            if bar.wasCanceled():
                break
            try:
                here = self.object_scan(p, keep=n <= 30)
            except Exception:
                continue
            for k, g in enumerate(groups):
                if g:
                    same, every, copies = self._object_copies(here, g)
                    if every:
                        out[k][p] = (bool(same), copies)
            if len(self._objects._ops) > 64:
                self._objects._ops.clear()
        bar.reset()
        bar.deleteLater()
        return out

    def pick_objects(self, index, point, vrect=None):
        """Remove Logo: ask what exactly to remove at a place, and where else."""
        widget = self.pages[index]
        try:
            choices = self.object_choices(index, point, vrect)
        except Exception as ex:
            self.status.showMessage(f"This page could not be read: {ex}", 6000)
            return
        if not choices:
            self.status.showMessage("Nothing to remove there. Click right on the logo, "
                                    "or drag a box around all of it", 5000)
            return
        self.removing = True
        try:
            found = self._search_objects(index, choices)
            answer = self._ask_removal(index, choices, found)
        finally:
            self.removing = False
            widget.set_picked(())
        if answer:
            (_, items, area), scope, pages = answer
            self.remove_objects(index, items, area, scope, pages)

    def _ask_removal(self, index, choices, found):
        """Dialog; returns (choice, scope, pages) or None."""
        widget = self.pages[index]
        dlg = QDialog(self)
        dlg.setWindowTitle("Remove logo / watermark")
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel("Remove what is marked in red on the page:"))
        what = QComboBox()
        what.setObjectName("what")
        what.addItems([c[0] for c in choices])
        lay.addWidget(what)
        if len(choices) > 1:
            lay.addWidget(QLabel("Not the right thing? Pick another from the list above."))
        radios = {k: QRadioButton() for k in ("one", "page", "same", "every")}
        for k, r in radios.items():
            r.setObjectName(k)
            lay.addWidget(r)
        only = QLineEdit()
        only.setObjectName("pages")
        only.setPlaceholderText("On all pages (or e.g. 1-3, 5)")
        lay.addWidget(only)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        go = QPushButton("Remove")
        go.setObjectName("danger")
        go.setDefault(True)
        bb.addButton(go, QDialogButtonBox.AcceptRole)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)

        def show(k):
            _, items, area = choices[k]
            n = len(self.doc)
            radios["one"].setText("Only this one")
            if items is None:
                m, z = self.doc[index].rotation_matrix, self.zoom
                r = pymupdf.Rect(area)
                pts = [q * m for q in (r.tl, r.tr, r.br, r.bl)]
                widget.set_picked((tuple((p.x * z, p.y * z) for p in pts),))
                same, copies, here = n, n, 1
                radios["same"].setText(f"The same area on every page ({n} pages)")
            else:
                widget.set_picked(self._outlines(index, items))
                same = sum(1 for s, _ in found[k].values() if s)
                copies = sum(c for _, c in found[k].values())
                here = found[k].get(index, (True, 1))[1]
                radios["same"].setText(f"In the same place on every page it's on ({same} pages)")
            radios["page"].setText(f"All {here} copies on this page")
            radios["every"].setText(f"Every copy in the document ({copies} on "
                                    f"{len(found[k])} pages)")
            shown = {"one": True, "page": here > 1, "same": same > 1,
                     "every": items is not None and copies > same and len(found[k]) > 1}
            for key, r in radios.items():
                r.setVisible(shown[key])
            # A repeated logo or watermark is normally wanted gone from every page.
            repeats = items and same > 1 and all(i.markish or i.kind != "text" for i in items)
            radios["same" if repeats else "one"].setChecked(True)
            only.setVisible(shown["same"] or shown["every"])

        def scope_changed():
            only.setEnabled(radios["same"].isChecked() or radios["every"].isChecked())

        for r in radios.values():
            r.toggled.connect(scope_changed)
        what.currentIndexChanged.connect(show)
        show(0)
        scope_changed()
        dlg.adjustSize()
        # Beside the page's right edge, so what is marked stays in view.
        corner = self.mapToGlobal(self.rect().bottomRight())
        dlg.move(max(0, corner.x() - dlg.width() - 130), max(0, corner.y() - dlg.height() - 90))
        if not dlg.exec():
            return None
        scope = next(k for k, r in radios.items() if r.isChecked())
        pages = self._pages_from(only.text()) if scope in ("same", "every") else [index]
        return (choices[what.currentIndex()], scope, pages) if pages else None

    def remove_objects(self, index, items, area, scope, pages):
        """Remove the chosen items (or wipe an area) from this page or several."""
        groups = self.object_scan(index).split(items) if items else None
        self.snapshot()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        done = []
        try:
            remover = pdfobjects.Remover(self._objects) if items else None
            for p in pages:
                if items is None:
                    if pdfobjects.blank_area(self.doc[p], area):
                        done.append(p)
                    continue
                if scope == "one":
                    gone, scan = items, self.object_scan(p)
                else:
                    scan = self.object_scan(p, keep=False)
                    same, every, _ = self._object_copies(scan, groups)
                    gone = same if scope == "same" else every
                    if p == index:  # what was clicked always goes
                        gone = list({id(i): i for i in gone + items}.values())
                if gone:
                    remover.remove(scan, gone)
                    done.append(p)
        except Exception as ex:  # leave the document as it was
            self.doc = pymupdf.open("pdf", self.undo_stack.pop())
            self.rebuild(keep_scroll=True)
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, APP_NAME, f"That could not be removed:\n{ex}")
            return False
        QApplication.restoreOverrideCursor()
        if not done:
            self.undo_stack.pop()
            self._update_actions()
            self.status.showMessage("It isn't on those pages", 5000)
            return False
        if len(done) == 1:
            self.page_changed(done[0])
        else:
            self.changed()
        if self.find_edit.text():
            self.run_search()
        where = f"page {done[0] + 1}" if len(done) == 1 else f"{len(done)} pages"
        self.status.showMessage(f"Removed from {where} · Ctrl+Z to undo", 6000)
        return True

    # ------------------------------------------ watermark / header / split
    def _run_form(self, title, rows):
        """Show a small form dialog; rows are (label or None, widget). True on OK."""
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        form = QFormLayout(dlg)
        for label, widget in rows:
            if label is None:
                form.addRow(widget)
            else:
                form.addRow(label, widget)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        return bool(dlg.exec())

    def _spin(self, lo, hi, value, suffix=""):
        s = QSpinBox()
        s.setRange(lo, hi)
        s.setValue(value)
        s.setSuffix(suffix)
        return s

    def watermark_dialog(self):
        if not self.doc:
            return
        text = QLineEdit("CONFIDENTIAL")
        size = self._spin(8, 300, 60)
        opacity = self._spin(5, 100, 25, " %")
        angle = self._spin(-90, 90, 45, "°")
        color = ColorButton(QColor(128, 128, 128), "Watermark colour")
        rng = QLineEdit()
        rng.setPlaceholderText("All pages (or e.g. 1-3, 5)")
        if not self._run_form("Add watermark", [
                ("Text:", text), ("Font size:", size), ("Opacity:", opacity),
                ("Angle:", angle), ("Colour:", color), ("Pages:", rng)]):
            return
        if not text.text().strip():
            return
        pages = self._pages_from(rng.text())
        if not pages:
            return
        self.snapshot()
        for p in pages:
            add_watermark(self.doc[p], text.text(), size.value(), rgb(color.color),
                          opacity.value() / 100, angle.value())
        self.changed()
        self.status.showMessage(f"Watermarked {len(pages)} page(s)", 4000)

    def header_footer_dialog(self):
        self._header_footer({})

    def page_numbers_dialog(self):
        self._header_footer({"bc": "{page} / {total}"}, title="Add page numbers")

    def _header_footer(self, preset, title="Add header & footer"):
        if not self.doc:
            return
        box = QWidget()
        grid = QGridLayout(box)
        grid.setContentsMargins(0, 0, 0, 0)
        edits = {}
        for n, (key, label) in enumerate(HF_SLOTS):
            e = QLineEdit(preset.get(key, ""))
            e.setPlaceholderText(label)
            grid.addWidget(e, n // 3, n % 3)
            edits[key] = e
        hint = QLabel("Use {page}, {total}, {date} and {name} (file name).")
        hint.setStyleSheet("color:#999;")
        size = self._spin(6, 48, 10)
        margin = self._spin(5, 144, 28, " pt")
        first = self._spin(0, 99999, 1)
        color = ColorButton(QColor(0, 0, 0), "Text colour")
        rng = QLineEdit()
        rng.setPlaceholderText("All pages (or e.g. 2-)")
        if not self._run_form(title, [
                (None, box), (None, hint), ("Font size:", size), ("Margin:", margin),
                ("First number:", first), ("Colour:", color), ("Pages:", rng)]):
            return
        templates = {k: e.text() for k, e in edits.items() if e.text().strip()}
        if not templates:
            return
        pages = self._pages_from(rng.text())
        if not pages:
            return
        name = os.path.splitext(os.path.basename(self.path or "document"))[0]
        total = first.value() + len(pages) - 1
        self.snapshot()
        for n, p in enumerate(pages):
            texts = {k: fill_tokens(t, first.value() + n, total, name)
                     for k, t in templates.items()}
            add_header_footer(self.doc[p], texts, size.value(), margin.value(), rgb(color.color))
        self.changed()
        self.status.showMessage(f"Added to {len(pages)} page(s)", 4000)

    def split_dialog(self):
        if not self.doc:
            return
        n = len(self.doc)
        mode = QComboBox()
        mode.addItems(["Every N pages", "Each page as its own file", "Custom ranges"])
        every = self._spin(1, max(1, n), 1)
        ranges = QLineEdit()
        ranges.setPlaceholderText("e.g. 1-3; 4-10; 11-   (one file per part)")
        ranges.setEnabled(False)
        mode.currentIndexChanged.connect(lambda i: (every.setEnabled(i == 0),
                                                    ranges.setEnabled(i == 2)))
        if not self._run_form("Split PDF", [("Split:", mode), ("N:", every),
                                            ("Ranges:", ranges)]):
            return
        try:
            groups = split_groups(mode.currentIndex(), n, every.value(), ranges.text())
        except ValueError:
            groups = []
        if not groups:
            QMessageBox.warning(self, APP_NAME, "No valid pages to split. Use e.g. 1-3; 4-10")
            return
        d = QFileDialog.getExistingDirectory(self, "Folder for the split files")
        if not d:
            return
        base = os.path.splitext(os.path.basename(self.path or "document"))[0]
        if mode.currentIndex() == 1:
            names = [f"{base}_page{g[0] + 1}.pdf" for g in groups]
        else:
            names = [f"{base}_part{k + 1}.pdf" for k in range(len(groups))]
        files = [os.path.join(d, f) for f in names]
        existing = [f for f in files if os.path.exists(f)]
        if existing and QMessageBox.question(
                self, APP_NAME, f"{len(existing)} file(s) with these names already exist "
                f"in that folder. Replace them?") != QMessageBox.Yes:
            return
        for g, f in zip(groups, files):
            out = pymupdf.open()
            for p in g:
                out.insert_pdf(self.doc, from_page=p, to_page=p)
            out.save(f, garbage=3, deflate=True)
            out.close()
        self.status.showMessage(f"Split into {len(files)} file(s) in {d}", 6000)

    def insert_blank_page(self):
        if self.doc:
            self._insert_blank_after(self.current_page() or 0)

    def _insert_blank_after(self, i):
        r = self.doc[i].rect
        self.snapshot()
        self.doc.new_page(pno=i + 1, width=r.width, height=r.height)
        self._pages_reordered(i + 1, f"Inserted a blank page after page {i + 1}")

    def insert_pdf_here(self):
        if self.doc:
            self._insert_pdf_after(self.current_page() or 0)

    def _insert_pdf_after(self, i):
        f, _ = QFileDialog.getOpenFileName(self, "Choose a PDF to insert", "", "PDF files (*.pdf)")
        if not f:
            return
        try:
            other = pymupdf.open(f)
        except Exception as ex:
            QMessageBox.warning(self, APP_NAME, f"Could not open {f}:\n{ex}")
            return
        with other:
            if other.needs_pass:
                QMessageBox.warning(self, APP_NAME, "That PDF is password protected. Open it "
                                    "in TrickPDF, remove the password, save, then insert it.")
                return
            added = len(other)
            self.snapshot()
            self.doc.insert_pdf(other, start_at=i + 1)
        self._pages_reordered(i + 1, f"Inserted {added} page(s) after page {i + 1}")

    def _delete_page_at(self, i):
        if len(self.doc) < 2:
            QMessageBox.warning(self, APP_NAME, "A PDF must keep at least one page.")
            return
        self.snapshot()
        self.doc.delete_page(i)
        self._pages_reordered(min(i, len(self.doc) - 1), f"Deleted page {i + 1}")

    def move_page(self, src, dst):
        """Move page src in front of page dst (dst == page count moves it to the end)."""
        if not self.doc or dst in (src, src + 1):
            return
        self.snapshot()
        self.doc.move_page(src, dst if dst < len(self.doc) else -1)
        new = dst if dst < src else dst - 1
        self._pages_reordered(new, f"Moved page {src + 1} to position {new + 1}")

    def _pages_reordered(self, show, message):
        """Page numbers changed: drop stale search hits, rebuild, show page `show`."""
        self.clear_search()
        self.changed()
        QTimer.singleShot(20, lambda: self.go_to_page(show))
        self.status.showMessage(message, 4000)

    def _thumb_menu(self, pos):
        item = self.thumbs.itemAt(pos)
        if item is None or not self.doc:
            return
        i = self.thumbs.row(item)
        m = QMenu(self)
        m.addAction("Rotate right", lambda: self._rotate(i, 90))
        m.addAction("Rotate left", lambda: self._rotate(i, -90))
        m.addSeparator()
        m.addAction("Insert blank page after", lambda: self._insert_blank_after(i))
        m.addAction("Insert PDF after…", lambda: self._insert_pdf_after(i))
        m.addAction("Duplicate page", lambda: self._duplicate_page(i))
        m.addSeparator()
        m.addAction("Delete page", lambda: self._delete_page_at(i))
        m.exec(self.thumbs.mapToGlobal(pos))

    # ------------------------------------------------- select / edit / images
    def annot_screen_rect(self, index, point):
        """On-screen rect (widget pixels) of the annotation under point, or None."""
        page = self.doc[index]
        xref = annot_at(page, pymupdf.Point(point))
        if xref is None:
            return None
        r = page.load_annot(xref).rect * page.rotation_matrix
        z = self.zoom
        return QRectF(r.x0 * z, r.y0 * z, r.width * z, r.height * z)

    def _move_annot(self, index, start, end):
        page = self.doc[index]
        xref = annot_at(page, start)
        if xref is None:
            return
        m = page.derotation_matrix
        d = end * m - start * m
        self.snapshot()
        if not move_annot(page, page.load_annot(xref), d.x, d.y):
            self.undo_stack.pop()
            self._update_actions()
            self.status.showMessage("Highlights, underlines and strike-throughs stay on their text. "
                                    "Erase and redo them instead.", 6000)
            return
        self.page_changed(index)

    def edit_annot_at(self, index, point):
        """Edit the annotation under point. False if there is none."""
        page = self.doc[index]
        xref = annot_at(page, pymupdf.Point(point))
        if xref is None:
            return False
        annot = page.load_annot(xref)
        kind = annot.type[1]
        stroke = annot.colors.get("stroke") or (1, 0, 0)
        content = QPlainTextEdit(annot.info.get("content", ""))
        content.setMinimumSize(320, 90)
        color = ColorButton(QColor.fromRgbF(*stroke[:3]), "Annotation colour")
        opacity = self._spin(5, 100, int(round((annot.opacity if 0 <= annot.opacity <= 1 else 1) * 100)), " %")
        delete = QCheckBox("Delete this annotation")
        label = "Text:" if kind == "FreeText" else "Comment:"
        if not self._run_form(f"Edit {kind} annotation", [(label, content), ("Colour:", color),
                                                         ("Opacity:", opacity), (None, delete)]):
            return True
        self.snapshot()
        page = self.doc[index]
        annot = page.load_annot(xref)
        if delete.isChecked():
            page.delete_annot(annot)
        else:
            col = rgb(color.color)
            annot.set_info(content=content.toPlainText())
            annot.set_opacity(opacity.value() / 100)
            if kind == "FreeText":
                annot.update(text_color=col)
            else:
                annot.set_colors(stroke=col)
                annot.update()
        self.page_changed(index)
        return True

    def signature_png(self, ask=True):
        data = app_settings().value("signature")
        if data:
            return bytes(data)
        return self.edit_signature() if ask else None

    def edit_signature(self):
        pad = SignaturePad(self)
        if not pad.exec() or not pad.png:
            return None
        app_settings().setValue("signature", QByteArray(pad.png))
        self.status.showMessage("Signature saved. Choose ✍ Sign and click where it goes.", 5000)
        return pad.png

    def _place_image(self, index, tool, point, vrect):
        """Insert the signature or a chosen picture as page content at an on-screen place."""
        if tool == "sign":
            data, max_w = self.signature_png(), 170
        else:
            f, _ = QFileDialog.getOpenFileName(self, "Choose a picture", "",
                                               "Images (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp)")
            if not f:
                return
            with open(f, "rb") as fh:
                data = fh.read()
            max_w = 260
        size = image_size(data) if data else None
        if not size:
            if data:
                QMessageBox.warning(self, APP_NAME, "That picture could not be read.")
            return
        if vrect is None:
            w = min(max_w, size[0])
            h = w * size[1] / size[0]
            vrect = pymupdf.Rect(point.x - w / 2, point.y - h / 2, point.x + w / 2, point.y + h / 2)
        page = self.doc[index]
        self.snapshot()
        try:
            page.insert_image(vrect * page.derotation_matrix, stream=data, rotate=page.rotation)
        except Exception as ex:
            self.undo_stack.pop()
            self._update_actions()
            QMessageBox.warning(self, APP_NAME, f"Could not place the picture:\n{ex}")
            return
        self.page_changed(index)

    # ------------------------------------------------------- more page tools
    def organize_pages(self):
        if not self.doc:
            return
        dlg = PageOrganizer(self, self.doc)
        if not dlg.exec():
            return
        result = dlg.result_pages()
        if result == [(i, 0) for i in range(len(self.doc))]:
            return
        self.snapshot()
        self.doc.select([p for p, _ in result])
        for i, (_, extra) in enumerate(result):
            if extra:
                pg = self.doc[i]
                pg.set_rotation((pg.rotation + extra) % 360)
        self._pages_reordered(0, f"Pages organized ({len(result)} pages)")

    def crop_dialog(self):
        if not self.doc:
            return
        spins = {k: self._spin(0, 2000, 0, " pt") for k in ("left", "top", "right", "bottom")}
        rng = QLineEdit()
        rng.setPlaceholderText("All pages (or e.g. 1-3, 5)")
        hint = QLabel("Margins to cut off each side, as the page appears on screen (72 pt = 1 inch).")
        hint.setWordWrap(True)
        rows = [(None, hint)] + [(f"{k.title()}:", s) for k, s in spins.items()] + [("Pages:", rng)]
        if not self._run_form("Crop pages", rows):
            return
        vals = [spins[k].value() for k in ("left", "top", "right", "bottom")]
        if not any(vals):
            return
        pages = self._pages_from(rng.text())
        if not pages:
            return
        self.snapshot()
        done = sum(crop_page(self.doc[p], *vals) for p in pages)
        if not done:
            self.undo_stack.pop()
            self._update_actions()
            QMessageBox.warning(self, APP_NAME, "Those margins would leave nothing of the page.")
            return
        self.changed()
        self.status.showMessage(f"Cropped {done} page(s)", 4000)

    def duplicate_page(self):
        if self.doc:
            self._duplicate_page(self.current_page() or 0)

    def _duplicate_page(self, i):
        self.snapshot()
        self.doc.fullcopy_page(i, i + 1 if i + 1 < len(self.doc) else -1)
        self._pages_reordered(i + 1, f"Duplicated page {i + 1}")

    def flatten_annotations(self):
        if not self.doc:
            return
        if QMessageBox.question(self, APP_NAME, "Make all annotations and form fields a fixed part "
                                "of the pages? They can no longer be edited (Undo still works "
                                "until you close the file).") != QMessageBox.Yes:
            return
        self.snapshot()
        self.doc.bake(annots=True, widgets=True)
        self.changed()
        self.status.showMessage("Annotations flattened", 4000)

    # ------------------------------------------------------------ bookmarks
    def _load_outline(self):
        self.outline.clear()
        if not self.doc:
            return
        parents = {0: self.outline.invisibleRootItem()}
        for k, (level, title, page, *_) in enumerate(self.doc.get_toc(simple=False)):
            parent = parents.get(level - 1, self.outline.invisibleRootItem())
            it = QTreeWidgetItem(parent, [title])
            it.setData(0, Qt.UserRole, max(0, page - 1))
            it.setData(0, Qt.UserRole + 1, k)
            parents[level] = it
        self.outline.expandToDepth(0)

    def add_bookmark(self):
        if not self.doc:
            return
        cur = self.current_page() or 0
        title, ok = QInputDialog.getText(self, "Add bookmark", "Bookmark title:", text=f"Page {cur + 1}")
        if not ok or not title.strip():
            return
        toc = self.doc.get_toc(simple=False)
        at = next((k for k, e in enumerate(toc) if e[0] == 1 and e[2] > cur + 1), len(toc))
        toc.insert(at, [1, title.strip(), cur + 1])
        self._set_toc(toc, f"Bookmarked page {cur + 1}")
        self.side.setCurrentWidget(self.outline)

    def _set_toc(self, toc, message):
        self.snapshot()
        self.doc.set_toc(toc)
        self.dirty = True
        self._update_actions()
        self._load_outline()
        self.status.showMessage(message, 3000)

    def _outline_menu(self, pos):
        if not self.doc:
            return
        it = self.outline.itemAt(pos)
        m = QMenu(self)
        m.addAction("Bookmark current page…", self.add_bookmark)
        if it is not None:
            k = it.data(0, Qt.UserRole + 1)
            m.addAction("Rename…", lambda: self._rename_bookmark(k))
            m.addAction("Delete", lambda: self._delete_bookmark(k))
        m.exec(self.outline.mapToGlobal(pos))

    def _rename_bookmark(self, k):
        toc = self.doc.get_toc(simple=False)
        title, ok = QInputDialog.getText(self, "Rename bookmark", "Title:", text=toc[k][1])
        if ok and title.strip():
            toc[k][1] = title.strip()
            self._set_toc(toc, "Bookmark renamed")

    def _delete_bookmark(self, k):
        toc = self.doc.get_toc(simple=False)
        end = k + 1
        while end < len(toc) and toc[end][0] > toc[k][0]:  # its sub-bookmarks go too
            end += 1
        del toc[k:end]
        self._set_toc(toc, "Bookmark deleted")

    def go_to_page_dialog(self):
        if not self.doc:
            return
        n, ok = QInputDialog.getInt(self, "Go to page", f"Page (1-{len(self.doc)}):",
                                    (self.current_page() or 0) + 1, 1, len(self.doc))
        if ok:
            self.go_to_page(n - 1)

    # ------------------------------------------------------------- convert
    def _ask_save(self, title, suffix, filt):
        base = os.path.splitext(os.path.basename(self.path or "document"))[0]
        f, _ = QFileDialog.getSaveFileName(self, title, base + suffix, filt)
        if f and not os.path.splitext(f)[1]:
            f += os.path.splitext(suffix)[1]
        return f

    def _converted(self, f, what):
        self.status.showMessage(f"{what} → {f}", 6000)
        if QMessageBox.question(self, APP_NAME, f"{what} done. Open the file now?") == QMessageBox.Yes:
            open_externally(f)

    def _busy(self, fn, *args):
        """Run a slow step with a wait cursor; returns (result, error message)."""
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            return fn(*args), None
        except Exception as ex:
            return None, str(ex) or type(ex).__name__
        finally:
            QApplication.restoreOverrideCursor()

    def convert_to_word(self):
        if not self.doc:
            return
        f = self._ask_save("Save as Word document", ".docx", "Word document (*.docx)")
        if not f:
            return
        _, err = self._busy(pdf_to_docx, self.doc, f, range(len(self.doc)))
        if err:
            QMessageBox.critical(self, APP_NAME, f"Conversion failed:\n{err}")
            return
        self._converted(f, "PDF → Word")

    def convert_to_excel(self):
        if not self.doc:
            return
        sheets, err = self._busy(pdf_tables, self.doc, range(len(self.doc)))
        if err or not sheets:
            QMessageBox.information(self, APP_NAME, err or "No tables were found in this PDF. "
                                    "(Tables need ruling lines or clear columns of selectable text.)")
            return
        f = self._ask_save("Save tables as Excel workbook", ".xlsx", "Excel workbook (*.xlsx)")
        if not f:
            return
        _, err = self._busy(write_xlsx, f, sheets)
        if err:
            QMessageBox.critical(self, APP_NAME, f"Could not write the workbook:\n{err}")
            return
        self._converted(f, f"{len(sheets)} table(s) → Excel")

    def convert_to_html(self):
        if not self.doc:
            return
        f = self._ask_save("Save as web page", ".html", "Web page (*.html)")
        if not f:
            return
        _, err = self._busy(pdf_to_html, self.doc, f, range(len(self.doc)))
        if err:
            QMessageBox.critical(self, APP_NAME, f"Conversion failed:\n{err}")
            return
        self._converted(f, "PDF → HTML")

    def create_pdf_from_file(self):
        src, _ = QFileDialog.getOpenFileName(
            self, "Choose a file to turn into a PDF", "",
            "Documents (*.doc *.docx *.rtf *.odt *.xls *.xlsx *.ods *.csv *.ppt *.pptx *.odp "
            "*.txt *.md *.html *.htm);;All files (*)")
        if not src:
            return
        ext = os.path.splitext(src)[1].lower()
        dst, _ = QFileDialog.getSaveFileName(self, "Save PDF as",
                                             os.path.splitext(src)[0] + ".pdf", "PDF files (*.pdf)")
        if not dst:
            return
        if ext in OFFICE_EXT:
            _, err = self._busy(office_to_pdf, src, dst)
        elif ext in (".txt", ".md", ".html", ".htm"):
            with open(src, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            markup = text if ext in (".html", ".htm") else text_to_html(text)
            _, err = self._busy(html_to_pdf, markup, dst)
        else:
            err = f"TrickPDF cannot convert {ext or 'this kind of'} files."
        if err:
            QMessageBox.critical(self, APP_NAME, f"Conversion failed:\n{err}")
            return
        if QMessageBox.question(self, APP_NAME, "PDF created. Open it now?") == QMessageBox.Yes \
                and self.maybe_save():
            self.open_file(dst)

    def ocr_dialog(self):
        if not self.doc:
            return
        tessdata = find_tessdata()
        if not tessdata:
            QMessageBox.information(
                self, APP_NAME,
                "OCR needs the free Tesseract language files, which are not installed.\n\n"
                "Install Tesseract OCR for Windows (from github.com/UB-Mannheim/tesseract/wiki), "
                "then try again. TrickPDF looks in C:\\Program Files\\Tesseract-OCR\\tessdata "
                "or the folder named by TESSDATA_PREFIX.")
            return
        langs = sorted(os.path.splitext(f)[0] for f in os.listdir(tessdata) if f.endswith(".traineddata"))
        lang = QComboBox()
        lang.addItems(langs or ["eng"])
        lang.setEditable(True)
        if "eng" in langs:
            lang.setCurrentText("eng")
        rng = QLineEdit()
        rng.setPlaceholderText("All pages (or e.g. 1-3, 5)")
        hint = QLabel("Makes a new, searchable copy. Pages become images with hidden text, "
                      "so use this for scanned PDFs.")
        hint.setWordWrap(True)
        if not self._run_form("Make searchable (OCR)", [(None, hint), ("Language:", lang),
                                                       ("Pages:", rng)]):
            return
        pages = self._pages_from(rng.text())
        if not pages:
            return
        f = self._ask_save("Save searchable PDF", " (OCR).pdf", "PDF files (*.pdf)")
        if not f:
            return
        out, err = self._busy(ocr_pages, self.doc, pages, lang.currentText().strip() or "eng", tessdata)
        if err:
            QMessageBox.critical(self, APP_NAME, f"OCR failed:\n{err}")
            return
        out.save(f, garbage=3, deflate=True)
        if QMessageBox.question(self, APP_NAME, "Searchable PDF saved. Open it now?") == QMessageBox.Yes \
                and self.maybe_save():
            self.open_file(f)

    # ------------------------------------------------------------- document
    def new_document(self):
        if not self.maybe_save():
            return
        doc = pymupdf.open()
        doc.new_page(width=595, height=842)  # A4
        self.doc, self.path, self.password, self.dirty = doc, None, None, True
        self.undo_stack.clear()
        self.clear_search()
        self.rebuild()
        QTimer.singleShot(0, self.fit_width)
        self.status.showMessage("New blank PDF. Add pages, text and pictures, then Save As.", 5000)

    def _add_recent(self, path):
        s = app_settings()
        recent = [p for p in (s.value("recent") or []) if p != path]
        s.setValue("recent", [path] + recent[:9])

    def _fill_recent_menu(self):
        self.recent_menu.clear()
        recent = [p for p in (app_settings().value("recent") or []) if os.path.exists(p)]
        for p in recent:
            a = self.recent_menu.addAction(os.path.basename(p))
            a.setData(p)
            a.setToolTip(p)
        if not recent:
            self.recent_menu.addAction("(none yet)").setEnabled(False)

    def _open_recent(self, path):
        if path and self.maybe_save():
            self.open_file(path)

    def print_dialog(self):
        if not self.doc:
            return
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        printer = QPrinter(QPrinter.HighResolution)
        dlg = QPrintDialog(printer, self)
        dlg.setMinMax(1, len(self.doc))
        dlg.setOption(QPrintDialog.PrintCurrentPage, True)
        if dlg.exec() != QDialog.Accepted:
            return
        n = len(self.doc)
        rng = printer.printRange()
        if rng == QPrinter.PageRange:
            pages = list(range(max(1, printer.fromPage()) - 1, min(n, printer.toPage())))
        elif rng == QPrinter.CurrentPage:
            pages = [self.current_page() or 0]
        else:
            pages = list(range(n))
        _, err = self._busy(self.print_to, printer, pages)
        if err:
            QMessageBox.critical(self, APP_NAME, f"Printing failed:\n{err}")
        else:
            self.status.showMessage(f"Sent {len(pages)} page(s) to the printer", 4000)

    def print_to(self, printer, pages):
        """Render pages onto a QPrinter, fitted to the paper and turned to match its shape."""
        painter = QPainter()
        if not painter.begin(printer):
            raise RuntimeError("The printer could not be started.")
        try:
            dpi = min(printer.resolution(), 300)
            for k, p in enumerate(pages):
                if k:
                    printer.newPage()
                img = pix_to_qimage(self.doc[p].get_pixmap(dpi=dpi, alpha=False))
                area = QRectF(painter.viewport())
                if (img.width() > img.height()) != (area.width() > area.height()):
                    img = img.transformed(QTransform().rotate(90))
                s = min(area.width() / img.width(), area.height() / img.height())
                w, h = img.width() * s, img.height() * s
                painter.drawImage(QRectF(area.x() + (area.width() - w) / 2,
                                         area.y() + (area.height() - h) / 2, w, h), img)
        finally:
            painter.end()

    def properties_dialog(self):
        if not self.doc:
            return
        md = self.doc.metadata or {}
        fields = {k: QLineEdit(md.get(k) or "") for k in ("title", "author", "subject", "keywords")}
        size = os.path.getsize(self.path) if self.path and os.path.exists(self.path) else None
        page = self.doc[self.current_page() or 0].rect
        info = QLabel(
            f"Pages: {len(self.doc)}\n"
            f"File size: {f'{size / 1024:,.0f} KB' if size is not None else 'not saved yet'}\n"
            f"Format: {md.get('format') or 'PDF'}"
            f"{' · encrypted' if md.get('encryption') or self.password else ''}\n"
            f"This page: {page.width / 72 * 25.4:.0f} × {page.height / 72 * 25.4:.0f} mm\n"
            f"Created by: {md.get('creator') or '—'} · {md.get('producer') or '—'}")
        info.setStyleSheet("color:#aaa;")
        rows = [(f"{k.title()}:", e) for k, e in fields.items()] + [(None, info)]
        if not self._run_form("Document properties", rows):
            return
        new = {k: e.text() for k, e in fields.items()}
        if all((md.get(k) or "") == v for k, v in new.items()):
            return
        self.snapshot()
        keep = {k: v for k, v in md.items() if k not in ("format", "encryption")}
        self.doc.set_metadata({**keep, **new})
        self.dirty = True
        self._update_actions()
        self.status.showMessage("Properties updated (saved with the file)", 4000)

    def attachments_dialog(self):
        if not self.doc:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Attachments")
        lay = QVBoxLayout(dlg)
        lst = QListWidget()
        lay.addWidget(lst)

        def refresh():
            lst.clear()
            for name in self.doc.embfile_names():
                info = self.doc.embfile_info(name)
                lst.addItem(f"{name}  ({(info.get('size') or 0) / 1024:,.1f} KB)")
                lst.item(lst.count() - 1).setData(Qt.UserRole, name)

        def add():
            files, _ = QFileDialog.getOpenFileNames(dlg, "Attach files")
            if not files:
                return
            self.snapshot()
            names = set(self.doc.embfile_names())
            for f in files:
                base, name, k = os.path.basename(f), os.path.basename(f), 2
                while name in names:
                    root, ext = os.path.splitext(base)
                    name, k = f"{root} ({k}){ext}", k + 1
                with open(f, "rb") as fh:
                    self.doc.embfile_add(name, fh.read(), filename=base)
                names.add(name)
            self.dirty = True
            refresh()

        def selected():
            it = lst.currentItem()
            return it.data(Qt.UserRole) if it else None

        def save_one():
            name = selected()
            if not name:
                return
            f, _ = QFileDialog.getSaveFileName(dlg, "Save attachment", name)
            if f:
                with open(f, "wb") as fh:
                    fh.write(self.doc.embfile_get(name))

        def remove():
            name = selected()
            if name and QMessageBox.question(dlg, APP_NAME, f"Remove “{name}” from the PDF?") == QMessageBox.Yes:
                self.snapshot()
                self.doc.embfile_del(name)
                self.dirty = True
                refresh()

        row = QHBoxLayout()
        for text, slot in (("Add…", add), ("Save as…", save_one), ("Remove", remove)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(dlg.accept)
        row.addWidget(close)
        lay.addLayout(row)
        refresh()
        dlg.resize(460, 300)
        dlg.exec()
        self._update_actions()


def open_externally(path):
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa
    elif sys.platform == "darwin":
        os.system(f'open "{path}"')
    else:
        os.system(f'xdg-open "{path}" >/dev/null 2>&1 &')


# ------------------------------------------------------------- app identity
APP_ID = "TrickPDF.TrickPDF"  # Windows groups taskbar buttons and pins by this
ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


def draw_icon(size):
    """The app icon, drawn: a page with a T on a blue tile."""
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    s = size / 256
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0, QColor("#3b82f6"))
    grad.setColorAt(1, QColor("#5b21b6"))
    p.setBrush(grad)
    p.drawRoundedRect(QRectF(8 * s, 8 * s, 240 * s, 240 * s), 52 * s, 52 * s)
    page = QPainterPath()
    for i, (x, y) in enumerate([(64, 36), (158, 36), (198, 76), (198, 220), (64, 220)]):
        (page.lineTo if i else page.moveTo)(x * s, y * s)
    page.closeSubpath()
    p.setBrush(QColor("white"))
    p.drawPath(page)
    fold = QPainterPath()
    fold.moveTo(158 * s, 36 * s)
    fold.lineTo(158 * s, 76 * s)
    fold.lineTo(198 * s, 76 * s)
    fold.closeSubpath()
    p.setBrush(QColor("#c7d2fe"))
    p.drawPath(fold)
    p.setBrush(QColor("#1d4ed8"))
    p.drawRect(QRectF(88 * s, 98 * s, 86 * s, 24 * s))
    p.drawRect(QRectF(119 * s, 98 * s, 24 * s, 88 * s))
    p.setBrush(QColor("#ef4444"))
    p.drawRoundedRect(QRectF(88 * s, 196 * s, 86 * s, 10 * s), 5 * s, 5 * s)
    p.end()
    return img


def app_icon():
    icon = QIcon()
    for n in ICON_SIZES:
        icon.addPixmap(QPixmap.fromImage(draw_icon(n)))
    return icon


def write_ico(path):
    """Write the icon as a Windows .ico (PNG images, one per size)."""
    images = []
    for n in ICON_SIZES:
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        draw_icon(n).save(buf, "PNG")
        images.append((n, bytes(buf.data())))
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = len(head) + 16 * len(images)
    entries, data = b"", b""
    for n, png in images:
        entries += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    with open(path, "wb") as fh:
        fh.write(head + entries + data)


def self_test():
    """Checks that a packaged build can render, edit and save. 0 = all good."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Total due: 100 USD", fontname="helv", fontsize=12)
    te = TextEditor(doc)
    te.edit_line(page, te.lines(page)[0], "Total due: 2,450 USD")
    ok = "Total due: 2,450 USD" in page.get_text()
    page.get_pixmap()
    add_watermark(page, "SAMPLE", 60, (.5, .5, .5), .3, 45)
    store = pdfobjects.Store(doc)
    scan = pdfobjects.PageScan(store, page)
    pdfobjects.Remover(store).remove(scan, [i for i in scan.items if i.markish])
    left = doc[0].get_text()
    ok = ok and "SAMPLE" not in left and "Total due" in left
    pymupdf.open("pdf", doc.tobytes())
    system_fonts()
    ok = ok and updater.version_key("2.10.0") > updater.version_key("2.9.9", 50)
    ok = ok and not draw_icon(32).isNull()
    with tempfile.TemporaryDirectory() as d:  # a picture and a PDF combine
        png = os.path.join(d, "icon.png")
        ok = ok and draw_icon(64).save(png)
        with load_as_pdf(png) as pic:
            doc.insert_pdf(pic)
        ok = ok and len(doc) == 2
    return 0 if ok else 1


def update_test(window, updated):
    """Drives one real update: press the button when it is ready, then report and quit."""
    log = os.environ["TRICKPDF_UPDATE_TEST"]

    def note(text):
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")

    if updated:
        note(f"updated {window.path or ''}")
        QTimer.singleShot(1500, QApplication.quit)
        return
    note("started")
    window.updater.failed.connect(lambda why: note(f"failed {why}"))
    if os.environ.get("TRICKPDF_UPDATE_ON_CLOSE"):
        window.updater.ready.connect(lambda _v: window.close())
    else:
        window.updater.ready.connect(lambda _v: window.update_now())


def catch_errors():
    """Tell the person about an unexpected error (and log it) instead of failing silently."""
    log = os.path.join(data_dir(), "errors.log")
    showing = []

    def hook(kind, value, tb):
        text = "".join(traceback.format_exception(kind, value, tb))
        try:
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(f"--- {datetime.datetime.now():%Y-%m-%d %H:%M:%S} TrickPDF {VERSION}\n{text}\n")
        except OSError:
            pass
        if showing or QApplication.instance() is None:
            return
        showing.append(1)
        try:
            QMessageBox.warning(None, APP_NAME, "Something went wrong with that action, but TrickPDF "
                                f"is still running.\n\n{value or kind.__name__}\n\nDetails: {log}")
        finally:
            showing.clear()

    sys.excepthook = hook
    try:  # hard crashes leave a trace too; the file stays open for the life of the app
        os.makedirs(data_dir(), exist_ok=True)
        catch_errors.file = open(os.path.join(data_dir(), "crash.log"), "a", encoding="utf-8")
        faulthandler.enable(catch_errors.file)
    except (OSError, ValueError):
        pass


def main():
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except (ImportError, AttributeError, OSError):
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(VERSION)
    app.setOrganizationName(APP_NAME)
    if "--self-test" in sys.argv:
        try:
            sys.exit(self_test())
        except Exception:
            sys.exit(2)
    if "--write-icon" in sys.argv:
        write_ico(sys.argv[sys.argv.index("--write-icon") + 1])
        return
    try:  # dark window frames and native controls to match the dark app (Qt 6.8+)
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    except AttributeError:
        pass
    app.setStyle("Fusion")
    app.setWindowIcon(app_icon())
    app.setStyleSheet(STYLE)
    catch_errors()
    updated = "--updated" in sys.argv
    if not updated and updater.install_kind() == "installed" and updater.being_installed():
        QMessageBox.information(None, APP_NAME, "TrickPDF is being updated. "
                                "Open it again in a few seconds.")
        return
    updater.mark_running()
    updater.clean_portable()
    w = MainWindow()
    w.show()
    w.start_updates()
    if updated:
        w.status.showMessage(f"Updated to TrickPDF {VERSION}", 10000)
    files = [a for a in sys.argv[1:] if not a.startswith("--")]
    if files and os.path.exists(files[0]):
        w.open_file(files[0])
    if os.environ.get("TRICKPDF_UPDATE_TEST"):  # the GitHub build's update test
        update_test(w, updated)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
