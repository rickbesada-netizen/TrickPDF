"""TrickPDF - a lightweight PDFGear-style PDF editor.

Features
- Open / view PDFs (drag & drop), thumbnails, zoom, page navigation
- Ctrl+F find with live highlights, next / previous
- Delete matches (true removal of the text, not a white box on top),
  delete current match, replace matches with new text, highlight matches
- Extract text (whole document, page range, or only the lines that match
  a search) into a separate .txt / .docx / .md document
- Page tools: rotate, delete, extract pages to new PDF, merge PDFs,
  export pages as images, images -> PDF, compress, password protect
- Undo (Ctrl+Z), Save (Ctrl+S), Save As
"""
import os
import sys

import pymupdf
from PySide6.QtCore import Qt, QSize, QTimer, QRectF
from PySide6.QtGui import (QAction, QColor, QIcon, QImage, QKeySequence,
                           QPainter, QPixmap, QShortcut)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMessageBox, QPushButton, QComboBox,
    QScrollArea, QSplitter, QStatusBar, QToolBar, QVBoxLayout, QWidget,
    QSpinBox)

APP_NAME = "TrickPDF"
VERSION = "1.0.0"
MAX_UNDO = 25

STYLE = """
QWidget { background:#1e1f24; color:#e6e6e6; font-size:13px; }
QToolBar { background:#26282e; border:none; padding:4px; spacing:4px; }
QToolButton { padding:6px 10px; border-radius:6px; }
QToolButton:hover { background:#3a3d46; }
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
    else:
        md = ext == ".md"
        with open(path, "w", encoding="utf-8") as f:
            f.write(("# " if md else "") + title + "\n\n")
            for heading, text in blocks:
                if heading:
                    f.write(("## " + heading) if md else ("===== " + heading + " ====="))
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


# ------------------------------------------------------------- page widget
class PageWidget(QLabel):
    def __init__(self, viewer, index):
        super().__init__()
        self.viewer = viewer
        self.index = index
        self.rendered_zoom = None
        self.setObjectName("page")
        self.setAlignment(Qt.AlignCenter)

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

        self._build_ui()
        self._update_actions()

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
        self.a_merge = act("➕ Merge", self.merge_dialog)

        more = tb.addAction("More ▾")
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        self.a_img_export = menu.addAction("Export pages as images…", self.export_images)
        menu.addAction("Images → PDF…", self.images_to_pdf)
        self.a_compress = menu.addAction("Compress / optimise…", self.compress)
        self.a_protect = menu.addAction("Password protect…", self.protect)
        self.a_unprotect = menu.addAction("Remove password…", self.unprotect)
        self.a_wm = menu.addAction("Remove text everywhere (list of words)…", self.bulk_delete_dialog)
        menu.addSeparator()
        menu.addAction(f"About {APP_NAME}", lambda: QMessageBox.about(
            self, APP_NAME, f"{APP_NAME} {VERSION}\nA lightweight PDF editor."))
        more.setMenu(menu)
        btn = tb.widgetForAction(more)
        btn.setPopupMode(btn.ToolButtonPopupMode.InstantPopup)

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
        from PySide6.QtWidgets import QSizePolicy
        self.findbar.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.findbar.hide()
        QShortcut(QKeySequence("Escape"), self, activated=self.hide_find)
        QShortcut(QKeySequence("F3"), self, activated=self.next_match)
        QShortcut(QKeySequence("Shift+F3"), self, activated=self.prev_match)
        QShortcut(QKeySequence("Ctrl+Shift+Delete"), self, activated=self.delete_all)

        # ---- body
        self.thumbs = QListWidget()
        self.thumbs.setIconSize(QSize(110, 150))
        self.thumbs.setMaximumWidth(170)
        self.thumbs.setSpacing(6)
        self.thumbs.currentRowChanged.connect(self.go_to_page)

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

        split = QSplitter()
        split.addWidget(self.thumbs)
        split.addWidget(self.scroll)
        split.setStretchFactor(1, 1)

        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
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
                  self.a_delpage, self.a_pages, self.a_merge, self.a_img_export,
                  self.a_compress, self.a_protect, self.a_unprotect, self.a_wm):
            a.setEnabled(has)
        self.a_undo.setEnabled(bool(self.undo_stack))
        name = os.path.basename(self.path) if self.path else "Untitled"
        self.setWindowTitle(f"{'• ' if self.dirty else ''}{name} — {APP_NAME}" if has else APP_NAME)

    # ----------------------------------------------------------- drag/drop
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls()]
        pdfs = [f for f in files if f.lower().endswith(".pdf")]
        if pdfs:
            self.open_file(pdfs[0])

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
        f, _ = QFileDialog.getOpenFileName(self, "Open PDF", "", "PDF files (*.pdf);;All files (*)")
        if f:
            self.open_file(f)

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
        if not doc.is_pdf:  # e.g. XPS/EPUB/images -> convert
            doc = pymupdf.open("pdf", doc.convert_to_pdf())
        self.doc = doc
        self.path = path
        self.dirty = False
        self.undo_stack.clear()
        self.clear_search()
        self.rebuild()
        QTimer.singleShot(0, self.fit_width)
        self.status.showMessage(f"Opened {os.path.basename(path)} — {len(doc)} pages", 4000)

    def _save_to(self, path):
        try:
            kw = dict(garbage=3, deflate=True)
            if self.password:
                kw.update(encryption=pymupdf.PDF_ENCRYPT_AES_256,
                          user_pw=self.password, owner_pw=self.password)
            if path == self.path and os.path.exists(path):
                tmp = path + ".trickpdf.tmp"
                self.doc.save(tmp, **kw)
                self.doc.close()
                os.replace(tmp, path)
                self.doc = pymupdf.open(path)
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
        if self.maybe_save():
            e.accept()
        else:
            e.ignore()

    # ---------------------------------------------------------------- undo
    def snapshot(self):
        self.undo_stack.append(self.doc.tobytes())
        if len(self.undo_stack) > MAX_UNDO:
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
        self._update_actions()

    def _render_thumbs_chunk(self):
        if not self.doc:
            return
        end = min(self._thumb_next + 8, len(self.doc), self.thumbs.count())
        for i in range(self._thumb_next, end):
            page = self.doc[i]
            s = 110 / max(page.rect.width, 1)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(s, s), alpha=False)
            pm = QPixmap.fromImage(pix_to_qimage(pix))
            icon = QIcon(pm)
            icon.addPixmap(pm, QIcon.Selected)
            self.thumbs.item(i).setIcon(icon)
        self._thumb_next = end
        if end < min(len(self.doc), self.thumbs.count()):
            QTimer.singleShot(5, self._render_thumbs_chunk)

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
        for p in self.pages:
            y = p.y()
            if y + p.height() >= top - margin and y <= bottom + margin:
                p.render()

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
            self.scroll.verticalScrollBar().setValue(self.pages[i].y() - 10)

    def set_zoom(self, z):
        if not self.doc:
            return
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
            self.set_zoom(w / self.doc[0].rect.width)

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
            f"Remove all {n} occurrence(s) of “{q}” from {len(self.matches_by_page)} page(s)?\n\n"
            "The text is removed from the PDF itself (you can Undo with Ctrl+Z before saving).",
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
        if QMessageBox.question(self, "Replace all",
                                f"Replace {n} occurrence(s) of “{self.find_edit.text()}” with “{rep}”?"
                                ) != QMessageBox.Yes:
            return
        self.snapshot()
        self._redact(self.matches, replacement=rep)
        self.changed()
        self.run_search()
        self.status.showMessage(f"Replaced {n} occurrence(s)", 5000)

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
            pages = parse_ranges(rng.text(), n)
        if not pages:
            QMessageBox.warning(self, APP_NAME, "No valid pages selected.")
            return
        blocks = []
        empty = 0
        for p in pages:
            pg = self.doc[p]
            t = pg.get_text("text", sort=True) if not layout.isChecked() else \
                self._layout_text(pg)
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

    # ---------------------------------------------------------- page tools
    def rotate_page(self):
        p = self.current_page()
        if p is None:
            return
        self.snapshot()
        page = self.doc[p]
        page.set_rotation((page.rotation + 90) % 360)
        self.changed()

    def _ask_pages(self, title, default):
        txt, ok = QInputDialog.getText(self, title, f"Pages (1-{len(self.doc)}), e.g. 1-3, 5:",
                                       text=default)
        return parse_ranges(txt, len(self.doc)) if ok else None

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
        files, _ = QFileDialog.getOpenFileNames(self, "Choose PDFs to add to the end", "",
                                                "PDF files (*.pdf)")
        if not files:
            return
        self.snapshot()
        for f in files:
            try:
                with pymupdf.open(f) as other:
                    self.doc.insert_pdf(other)
            except Exception as ex:
                QMessageBox.warning(self, APP_NAME, f"Skipped {f}:\n{ex}")
        self.changed()
        self.status.showMessage(f"Merged {len(files)} file(s)", 4000)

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
        files, _ = QFileDialog.getOpenFileNames(self, "Choose images", "",
                                                "Images (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp)")
        if not files:
            return
        out = pymupdf.open()
        for f in files:
            with pymupdf.open(f) as img:
                out.insert_pdf(pymupdf.open("pdf", img.convert_to_pdf()))
        f, _ = QFileDialog.getSaveFileName(self, "Save PDF", "images.pdf", "PDF files (*.pdf)")
        if f:
            out.save(f)
            if QMessageBox.question(self, APP_NAME, "Open the new PDF?") == QMessageBox.Yes \
                    and self.maybe_save():
                self.open_file(f)

    def compress(self):
        f, _ = QFileDialog.getSaveFileName(self, "Save compressed copy",
                                           (os.path.splitext(self.path or "doc")[0]) + " (compressed).pdf",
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


def open_externally(path):
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa
    elif sys.platform == "darwin":
        os.system(f'open "{path}"')
    else:
        os.system(f'xdg-open "{path}" >/dev/null 2>&1 &')


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyleSheet(STYLE)
    w = MainWindow()
    w.show()
    if len(sys.argv) > 1 and os.path.exists(sys.argv[1]):
        w.open_file(sys.argv[1])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
