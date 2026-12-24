"""Pick and remove single things (logos, watermarks, shapes, text lines) from PDF pages.

A page is a program that paints one thing after another. PageScan runs that program
far enough to know where each picture, drawing and piece of text lands, and which bytes
paint it. Removing something deletes just those bytes, so whatever lies above or below
it stays exactly as it was. Nothing is covered up.

Rects and quads are in PyMuPDF's unrotated page coordinates.
"""

import hashlib
import math
import re

import pymupdf

IDENT = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
MAX_DEPTH = 8           # nested form XObjects
SEE_THROUGH = 0.95      # opacity below this counts as see-through


# ------------------------------------------------------------ PDF syntax
class Name(str):
    """A PDF name, kept as written (without the slash)."""


class Ref(int):
    """An indirect reference."""


class Op(str):
    """A content stream operator (or true / false / null)."""


_TOKEN = re.compile(
    rb"[\x00\t\n\x0c\r ]*(?:%[^\r\n]*[\x00\t\n\x0c\r ]*)*"
    rb"(?:(?P<num>[+-]*(?:\d+\.?\d*|\.\d+)(?:-\d*)?(?=[\x00\t\n\x0c\r ()<>\[\]{}/%A-Za-z'\"+.-]|$))"
    rb"|(?P<name>/[^\x00\t\n\x0c\r ()<>\[\]{}/%]*)"
    rb"|(?P<str>\((?:[^()\\]|\\.)*\))"
    rb"|(?P<punct><<|>>|\[|\]|\(|\{|\})"
    rb"|(?P<hex><[^<>]*>)"
    rb"|(?P<op>[^\x00\t\n\x0c\r ()<>\[\]{}/%]+)"
    rb"|(?P<bad>[^\x00\t\n\x0c\r ]))", re.S)
_ESC = re.compile(rb"\\([0-7]{1,3}|\r\n|.)", re.S)
_ESC_MAP = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f",
            b"\n": b"", b"\r": b"", b"\r\n": b""}


def _unescape(raw):
    def sub(m):
        g = m.group(1)
        if g[:1] in b"01234567":
            return bytes([int(g, 8) & 255])
        return _ESC_MAP.get(g, g)
    return _ESC.sub(sub, raw) if b"\\" in raw else raw


def _unhex(raw):
    h = re.sub(rb"[^0-9A-Fa-f]", b"", raw)
    return bytes.fromhex((h + b"0" * (len(h) % 2)).decode())


def _number(raw):
    try:
        return float(raw)
    except ValueError:  # e.g. "--5" or "12-3", which readers accept
        m = re.search(rb"-?(?:\d+\.?\d*|\.\d+)", raw)
        return float(m.group()) if m else 0.0


def _tokens(data, pos=0):
    """(kind, value, start, end) for each token."""
    match = _TOKEN.match
    while True:
        m = match(data, pos)
        if not m:
            return
        kind = m.lastgroup
        raw, start, pos = m.group(kind), m.start(kind), m.end()
        if kind == "num":
            yield "val", _number(raw), start, pos
        elif kind == "name":
            yield "val", Name(raw[1:].decode("latin-1")), start, pos
        elif kind == "str":
            yield "val", _unescape(raw[1:-1]), start, pos
        elif kind == "hex":
            yield "val", _unhex(raw), start, pos
        elif kind == "op":
            if raw == b"ID":  # inline image: the bytes up to EI are not tokens
                end = _inline_end(data, pos)
                yield "op", Op("ID"), start, end
                pos = end
            else:
                yield "op", Op(raw.decode("latin-1")), start, pos
        elif raw == b"(":  # string with brackets inside it
            depth, i = 1, pos
            while i < len(data) and depth:
                c = data[i]
                if c == 92:
                    i += 1
                elif c == 40:
                    depth += 1
                elif c == 41:
                    depth -= 1
                i += 1
            yield "val", _unescape(data[pos:i - 1]), start, i
            pos = i
        elif kind == "punct":
            yield raw.decode(), None, start, pos


def _inline_end(data, pos):
    """Offset of the EI that ends an inline image whose data starts at pos."""
    for m in re.compile(rb"[\x00\t\n\x0c\r ]EI(?=[\x00\t\n\x0c\r /]|$)").finditer(data, pos):
        tail = data[m.end():m.end() + 12]
        if all(c in (9, 10, 12, 13) or 32 <= c < 127 for c in tail):
            return m.start() + 1
    return len(data)


def _operations(data):
    """(operator, operands, start, end) for a content stream."""
    stack, args, begin = [], [], None
    for kind, val, start, end in _tokens(data):
        if begin is None:
            begin = start
        if kind == "val":
            args.append(val)
        elif kind in ("[", "<<"):
            stack.append((kind, args))
            args = []
        elif kind in ("]", ">>"):
            if stack:
                opener, outer = stack.pop()
                outer.append(args if opener == "[" else _pairs(args))
                args = outer
        elif kind == "op":
            if val in ("true", "false", "null"):
                args.append(val)
                continue
            if stack:  # broken array: recover at the operator
                args, stack = stack[0][1] + [args], []
            yield val, args, begin, end
            args, begin = [], None


def _pairs(items):
    return {str(k): v for k, v in zip(items[::2], items[1::2])}


def parse_object(text):
    """Python value of a PDF object's source."""
    stack, args = [], []
    for kind, val, _, _ in _tokens(text.encode("latin-1", "replace")):
        if kind == "val":
            args.append(val)
        elif kind in ("[", "<<"):
            stack.append((kind, args))
            args = []
        elif kind in ("]", ">>") and stack:
            opener, outer = stack.pop()
            outer.append(args if opener == "[" else _pairs(args))
            args = outer
        elif kind == "op":
            if val == "R" and len(args) >= 2:
                args[-2:] = [Ref(int(args[-2]))]
            else:
                args.append(val)
    return args[0] if args else None


def write_object(v):
    """PDF source of a value from parse_object."""
    if isinstance(v, Ref):
        return f"{int(v)} 0 R"
    if isinstance(v, Name):
        return "/" + v
    if isinstance(v, str):
        return str(v)
    if isinstance(v, bytes):
        return "<" + v.hex() + ">"
    if isinstance(v, dict):
        return "<<" + " ".join(f"/{k} {write_object(x)}" for k, x in v.items()) + ">>"
    if isinstance(v, (list, tuple)):
        return "[" + " ".join(write_object(x) for x in v) + "]"
    if v is None:
        return "null"
    return _num(v)


def _num(v):
    return f"{v:.6f}".rstrip("0").rstrip(".") if v != int(v) else str(int(v))


# --------------------------------------------------------------- geometry
def _mul(m, n):
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D,
            e * A + f * C + E, e * B + f * D + F)


def _pt(m, x, y):
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def _bounds(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _meet(a, b):
    if a is None or b is None:
        return a or b
    return (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))


def _join(rects):
    rects = list(rects)
    return (min(r[0] for r in rects), min(r[1] for r in rects),
            max(r[2] for r in rects), max(r[3] for r in rects))


def _area(r):
    return max(r[2] - r[0], 0.5) * max(r[3] - r[1], 0.5)


def _in_quad(q, x, y, pad=1.5):
    """Is the point in the convex quad (corners in order), give or take `pad`?"""
    turn = sum(q[i][0] * q[(i + 1) % 4][1] - q[(i + 1) % 4][0] * q[i][1] for i in range(4))
    s = 1 if turn >= 0 else -1
    for i in range(4):
        (x0, y0), (x1, y1) = q[i], q[(i + 1) % 4]
        n = math.hypot(x1 - x0, y1 - y0)
        if n > 1e-6 and s * ((x1 - x0) * (y - y0) - (y1 - y0) * (x - x0)) / n < -pad:
            return False
    return True


# ------------------------------------------------------------------ fonts
class _Font:
    """Character widths and Unicode of a page font."""

    def __init__(self, store, spec):
        get = store.get
        self.name = re.sub(r"^[A-Z]{6}\+", "", str(get(spec.get("BaseFont")) or ""))
        self.wide = get(spec.get("Subtype")) == "Type0"
        self.unit, self.default, self.widths, self.base = 0.001, 500.0, {}, None
        if self.wide:
            kids = get(spec.get("DescendantFonts")) or [{}]
            kid = get(kids[0]) or {}
            dw = get(kid.get("DW"))
            self.default = dw if isinstance(dw, float) else 1000.0
            w, i = get(kid.get("W")) or [], 0
            while i + 1 < len(w):
                first, nxt = get(w[i]), get(w[i + 1])
                if isinstance(nxt, list):
                    for k, x in enumerate(nxt):
                        self.widths[int(first) + k] = get(x)
                    i += 2
                elif i + 2 < len(w):
                    x = get(w[i + 2])
                    for c in range(int(first), min(int(nxt), int(first) + 65535) + 1):
                        self.widths[c] = x
                    i += 3
                else:
                    break
        else:
            first = int(get(spec.get("FirstChar")) or 0)
            w = get(spec.get("Widths"))
            if w:
                self.widths = {first + k: get(x) for k, x in enumerate(w)}
                missing = get((get(spec.get("FontDescriptor")) or {}).get("MissingWidth"))
                self.default = missing if isinstance(missing, float) else 0.0
            else:  # one of the 14 standard fonts
                low = self.name.lower()
                bold, slant = "bold" in low, "italic" in low or "oblique" in low
                fam = ("co" if "cour" in low else "ti" if "times" in low else
                       "he" if "symbol" not in low and "zapf" not in low else "")
                code = {"co": ["cour", "cobo", "coit", "cobi"], "ti": ["tiro", "tibo", "tiit", "tibi"],
                        "he": ["helv", "hebo", "heit", "hebi"]}.get(fam, [
                            "symb" if "symbol" in low else "zadb"] * 4)[bold + 2 * slant]
                self.base = pymupdf.Font(code)
            if get(spec.get("Subtype")) == "Type3":
                m = get(spec.get("FontMatrix")) or [0.001]
                self.unit = abs(get(m[0])) or 0.001
        self.unicode = {}
        tu = spec.get("ToUnicode")
        if isinstance(tu, Ref):
            try:
                self._read_unicode(store.doc.xref_stream(tu) or b"")
            except Exception:  # only the label of the text suffers
                pass

    def _read_unicode(self, cmap):
        def text(h):
            return _unhex(h).decode("utf-16-be", "ignore")
        for block in re.findall(rb"beginbfchar(.*?)endbfchar", cmap, re.S):
            for a, b in re.findall(rb"<([^>]*)>\s*<([^>]*)>", block):
                self.unicode[int(re.sub(rb"\s", b"", a), 16)] = text(b)
        for block in re.findall(rb"beginbfrange(.*?)endbfrange", cmap, re.S):
            for a, b, one, many in re.findall(
                    rb"<([^>]*)>\s*<([^>]*)>\s*(?:<([^>]*)>|\[([^\]]*)\])", block):
                lo, hi = int(a, 16), min(int(b, 16), int(a, 16) + 65535)
                if many:
                    for k, h in enumerate(re.findall(rb"<([^>]*)>", many)[:hi - lo + 1]):
                        self.unicode[lo + k] = text(h)
                elif one:
                    t = text(one)
                    for c in range(lo, hi + 1):
                        if t:
                            self.unicode[c] = t[:-1] + chr(min(ord(t[-1]) + c - lo, 0x10FFFF))

    def codes(self, raw):
        if self.wide:
            return [raw[i] << 8 | raw[i + 1] for i in range(0, len(raw) - 1, 2)]
        return list(raw)

    def width(self, code):
        if self.base is not None:
            ch = bytes([code]).decode("cp1252", "replace")
            return self.base.glyph_advance(ord(ch))
        w = self.widths.get(code, self.default)
        return (w if isinstance(w, (int, float)) else self.default) * self.unit

    def text(self, code):
        if code in self.unicode:
            return self.unicode[code]
        return "\ufffd" if self.wide else bytes([code]).decode("cp1252", "replace")


# ------------------------------------------------------------------ store
class Store:
    """Parsed objects of one document, shared by its page scans."""

    def __init__(self, doc):
        self.doc = doc
        self._objects, self._fonts, self._digests = {}, {}, {}
        self._ops = {}

    def get(self, v):
        for _ in range(20):
            if not isinstance(v, Ref):
                break
            if v not in self._objects:
                try:
                    self._objects[v] = parse_object(self.doc.xref_object(v, compressed=True))
                except Exception:
                    self._objects[v] = None
            v = self._objects[v]
        return None if isinstance(v, Op) and v == "null" else v

    def dict(self, v):
        v = self.get(v)
        return v if isinstance(v, dict) else {}

    def font(self, v):
        key = int(v) if isinstance(v, Ref) else id(v)
        if key not in self._fonts:
            try:
                self._fonts[key] = _Font(self, self.dict(v)), v
            except Exception:
                self._fonts[key] = _Font(self, {"BaseFont": Name("Helvetica")}), v
        return self._fonts[key][0]

    def digest(self, xref):
        if xref not in self._digests:
            try:
                raw = self.doc.xref_stream_raw(xref) or b""
            except Exception:
                raw = b""
            self._digests[xref] = hashlib.md5(raw).hexdigest()
        return self._digests[xref]

    def form_ops(self, xref):
        if xref not in self._ops:
            data = self.doc.xref_stream(xref) or b""
            self._ops[xref] = data, list(_operations(data))
        return self._ops[xref]

    def page_resources(self, page):
        node = Ref(page.xref)
        for _ in range(50):
            d = self.dict(node)
            if "Resources" in d:
                return self.dict(d["Resources"])
            node = d.get("Parent")
            if node is None:
                break
        return {}


# ------------------------------------------------------------------- scan
class Item:
    """One thing painted on the page."""
    __slots__ = ("kind", "rect", "quad", "sig", "stream", "ops", "patch", "boxes", "opacity",
                 "color", "angle", "size", "text", "hidden", "xref", "order", "flow")

    def __init__(self, kind, rect, quad, sig, stream, ops, **kw):
        self.kind, self.rect, self.quad, self.sig = kind, rect, quad, sig
        self.stream, self.ops = stream, ops   # where it is painted: _Stream, operation indexes
        self.patch = b""                      # bytes that keep the text after it in place
        self.boxes = ()                       # the forms / artifact blocks it is in
        self.opacity, self.color, self.angle, self.size = 1.0, None, 0.0, 0.0
        self.text, self.hidden, self.xref, self.order, self.flow = "", False, 0, 0, None
        for k, v in kw.items():
            setattr(self, k, v)

    @property
    def light(self):
        """How light its colour is, 0 (black) to 1 (white)."""
        c = self.color
        if not c:
            return 0.0
        if len(c) == 1:
            return c[0]
        if len(c) == 3:
            return 0.3 * c[0] + 0.59 * c[1] + 0.11 * c[2]
        if len(c) == 4:
            return max(0.0, 1 - c[3] - 0.3 * c[0] - 0.59 * c[1] - 0.11 * c[2])
        return 0.0

    @property
    def markish(self):
        """Does it look like a watermark: see-through, slanted, or big pale text?"""
        if any(b.kind == "watermark" for b in self.boxes):
            return True
        if self.kind == "annot":
            return self.text == "Watermark"
        if self.opacity < SEE_THROUGH:
            return True
        if self.kind != "text":
            return False
        slant = abs(self.angle) % 90
        return 3 < slant < 87 or (self.size >= 28 and 0.6 < self.light < 0.99)


class _Box:
    """A form XObject or marked block that holds several items."""

    def __init__(self, kind):
        self.kind = kind   # "form", "artifact" or "watermark"
        self.items = []


class _Stream:
    """One run of a content stream: the page's, or a form XObject painted from `parent`."""

    def __init__(self, data, ops, res, xref=0, parent=None, op=None, name=None):
        self.data, self.ops, self.res, self.xref = data, ops, res, xref
        self.parent, self.op, self.name = parent, op, name
        self.items = []
        self.kids = []


_PAINT = {"f", "F", "f*", "B", "B*", "b", "b*", "S", "s", "n"}
_FILLS = {"f", "F", "f*", "B", "B*", "b", "b*"}


class PageScan:
    """Everything painted on a page."""

    def __init__(self, store, page):
        self.store = store
        self.pno = page.number
        r = page.rect * page.derotation_matrix
        self.bounds = (r.x0, r.y0, r.x1, r.y1)
        self.page_area = _area(self.bounds)
        self.items = []
        self.boxes = []
        data = page.read_contents() or b""
        self.root = _Stream(data, list(_operations(data)), store.page_resources(page))
        self._run(self.root, {
            "ctm": self._to_page(page), "clip": self.bounds, "fill": (0.0,),
            "stroke": (0.0,), "ca": 1.0, "CA": 1.0, "font": None, "size": 0.0, "Tc": 0.0,
            "Tw": 0.0, "Tz": 1.0, "TL": 0.0, "Ts": 0.0, "Tr": 0, "lw": 1.0}, (), 0)
        self._annots(page)
        for i, it in enumerate(self.items):
            it.order = i
            for b in it.boxes:
                b.items.append(it)
        self.boxes = [b for b in self.boxes if b.items]
        self.groups = self._cluster()
        self._group_of = {id(it): g for g in self.groups for it in g}
        self._by_sig = {}
        for it in self.items:
            self._by_sig.setdefault(it.sig, []).append(it)

    def _to_page(self, page):
        """PDF units -> unrotated page coordinates (page.transformation_matrix is off for
        pages that are both rotated and cropped)."""
        crop, top = page.cropbox, page.mediabox.y1
        u = (self.bounds[2] - self.bounds[0]) / crop.width if crop.width else 1.0  # /UserUnit
        return (u, 0.0, 0.0, -u, -crop.x0 * u, (top - crop.y0) * u)

    # ---- running the page
    def _add(self, kind, quad, sig, stream, ops, gs, boxes, **kw):
        rect = _meet(_bounds(quad), gs["clip"])
        if rect[2] < rect[0] or rect[3] < rect[1]:
            return None  # clipped away: not visible
        it = Item(kind, rect, quad, sig, stream, ops, **kw)
        it.boxes = boxes
        self.items.append(it)
        stream.items.append(it)
        return it

    @staticmethod
    def _unit_quad(m):
        return [_pt(m, 0, 0), _pt(m, 1, 0), _pt(m, 1, 1), _pt(m, 0, 1)]

    @staticmethod
    def _tint(gs, cs, args):
        nums = tuple(round(a, 3) for a in args if isinstance(a, float))
        if cs == "ink" and len(nums) == 1:  # spot colour: 1 is full ink
            return (round(1 - nums[0], 3),)
        return nums or None

    def _run(self, st, gs, boxes, depth):
        store, res = self.store, st.res
        xobjects, fonts = store.dict(res.get("XObject")), store.dict(res.get("Font"))
        states, spaces = store.dict(res.get("ExtGState")), store.dict(res.get("ColorSpace"))
        stack, marks = [], []
        base = boxes
        pts, path_ops, shape, cur, clip_next = [], [], [], None, False
        tm = lm = IDENT
        block = 0
        fill_cs = stroke_cs = None
        inline = None

        def space(name):
            v = store.get(spaces.get(str(name)))
            kind = store.get(v[0]) if isinstance(v, list) and v else None
            return "ink" if kind in ("Separation", "DeviceN") else None

        for i, (op, a, start, end) in enumerate(st.ops):
            try:
                if op == "q":
                    stack.append(dict(gs))
                elif op == "Q":
                    if stack:
                        gs = stack.pop()
                elif op == "cm":
                    gs["ctm"] = _mul(tuple(a[-6:]), gs["ctm"])
                # paths
                elif op in ("m", "l", "c", "v", "y"):
                    pts += [_pt(gs["ctm"], a[k], a[k + 1]) for k in range(0, len(a) - 1, 2)]
                    path_ops.append(i)
                    shape.append(op)
                elif op == "re":
                    x, y, w, h = a[-4:]
                    pts += [_pt(gs["ctm"], *p) for p in ((x, y), (x + w, y), (x + w, y + h), (x, y + h))]
                    path_ops.append(i)
                    shape.append(op)
                elif op == "h":
                    path_ops.append(i)
                elif op in ("W", "W*"):
                    clip_next = True
                elif op in _PAINT:
                    if pts:
                        x0, y0, x1, y1 = _bounds(pts)
                        if op != "n":
                            filled = op in _FILLS
                            if op not in ("f", "F", "f*"):  # it has an outline
                                c = gs["ctm"]
                                w = gs["lw"] * math.sqrt(abs(c[0] * c[3] - c[1] * c[2])) / 2
                                x0, y0, x1, y1 = x0 - w, y0 - w, x1 + w, y1 + w
                            col = gs["fill"] if filled else gs["stroke"]
                            quad = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
                            # A path that also sets the clip must stay, unpainted.
                            it = self._add("path", quad,
                                           ("path", op, col, len(pts), hash(tuple(shape))),
                                           st, [i] if clip_next else path_ops + [i], gs, boxes,
                                           opacity=gs["ca"] if filled else gs["CA"], color=col)
                            if it and clip_next:
                                it.patch = b"n"
                        if clip_next:
                            gs["clip"] = _meet(gs["clip"], _bounds(pts))
                    pts, path_ops, shape, clip_next = [], [], [], False
                # colour and state
                elif op == "w":
                    gs["lw"] = a[-1]
                elif op in ("g", "rg", "k"):
                    gs["fill"], fill_cs = self._tint(gs, None, a), None
                elif op in ("G", "RG", "K"):
                    gs["stroke"], stroke_cs = self._tint(gs, None, a), None
                elif op == "cs":
                    fill_cs, gs["fill"] = space(a[-1]), (0.0,)
                elif op == "CS":
                    stroke_cs, gs["stroke"] = space(a[-1]), (0.0,)
                elif op in ("sc", "scn"):
                    gs["fill"] = self._tint(gs, fill_cs, a)
                elif op in ("SC", "SCN"):
                    gs["stroke"] = self._tint(gs, stroke_cs, a)
                elif op == "gs":
                    d = store.dict(states.get(str(a[-1])))
                    for k in ("ca", "CA"):
                        v = store.get(d.get(k))
                        if isinstance(v, float):
                            gs[k] = v
                    v = store.get(d.get("Font"))
                    if isinstance(v, list) and len(v) == 2:
                        gs["font"], gs["size"] = store.font(v[0]), store.get(v[1])
                # text
                elif op == "BT":
                    tm = lm = IDENT
                    block += 1
                elif op == "Tf":
                    f = fonts.get(str(a[-2]))
                    gs["font"] = store.font(f) if f is not None else None
                    gs["size"] = a[-1]
                elif op in ("Tc", "Tw", "TL", "Ts"):
                    gs[op] = a[-1]
                elif op == "Tz":
                    gs["Tz"] = a[-1] / 100
                elif op == "Tr":
                    gs["Tr"] = int(a[-1])
                elif op in ("Td", "TD"):
                    if op == "TD":
                        gs["TL"] = -a[-1]
                    tm = lm = _mul((1, 0, 0, 1, a[-2], a[-1]), lm)
                elif op == "Tm":
                    tm = lm = tuple(a[-6:])
                elif op == "T*":
                    tm = lm = _mul((1, 0, 0, 1, 0, -gs["TL"]), lm)
                elif op in ("Tj", "TJ", "'", '"'):
                    before = b""
                    if op in ("'", '"'):
                        if op == '"':
                            gs["Tw"], gs["Tc"] = a[-3], a[-2]
                            before = f"{_num(a[-3])} Tw {_num(a[-2])} Tc ".encode()
                        before += b"T* "
                        tm = lm = _mul((1, 0, 0, 1, 0, -gs["TL"]), lm)
                    parts = a[-1] if op == "TJ" else [a[-1]]
                    tm = self._show(st, i, gs, parts, tm, boxes, before, block)
                # pictures and forms
                elif op == "Do":
                    ref = xobjects.get(str(a[-1]))
                    d = store.dict(ref)
                    kind = store.get(d.get("Subtype"))
                    if kind == "Image":
                        xref = int(ref)
                        self._add("image", self._unit_quad(gs["ctm"]),
                                  ("image", store.digest(xref)), st, [i], gs, boxes,
                                  opacity=gs["ca"], xref=xref)
                    elif kind == "Form" and depth < MAX_DEPTH:
                        self._form(st, i, str(a[-1]), int(ref), d, gs, boxes, depth)
                elif op == "sh":
                    c = gs["clip"]
                    quad = [(c[0], c[1]), (c[2], c[1]), (c[2], c[3]), (c[0], c[3])]
                    self._add("path", quad, ("shade",), st, [i], gs, boxes, opacity=gs["ca"])
                elif op == "BI":
                    inline = i
                elif op == "ID":
                    inline = i if inline is None else inline
                elif op == "EI" and inline is not None:
                    s = st.ops[inline][2]
                    self._add("image", self._unit_quad(gs["ctm"]),
                              ("image", hashlib.md5(st.data[s:end]).hexdigest()),
                              st, list(range(inline, i + 1)), gs, boxes, opacity=gs["ca"])
                    inline = None
                # marked blocks
                elif op in ("BMC", "BDC"):
                    marks.append(boxes)
                    if a and a[0] == "Artifact":
                        props = a[1] if op == "BDC" and len(a) > 1 else {}
                        if isinstance(props, Name):
                            props = store.dict(store.dict(res.get("Properties")).get(str(props)))
                        wm = isinstance(props, dict) and store.get(props.get("Subtype")) == "Watermark"
                        b = _Box("watermark" if wm else "artifact")
                        self.boxes.append(b)
                        boxes = boxes + (b,)
                elif op == "EMC":
                    boxes = marks.pop() if marks else base
            except (IndexError, TypeError, ValueError, OverflowError):
                continue  # a damaged operation paints nothing we can offer

    def _form(self, st, i, name, xref, d, gs, boxes, depth):
        store = self.store
        chain = st
        while chain:
            if chain.xref == xref:
                return  # a form that paints itself
            chain = chain.parent
        data, ops = store.form_ops(xref)
        inner = dict(gs)
        m = store.get(d.get("Matrix"))
        if isinstance(m, list) and len(m) == 6:
            inner["ctm"] = _mul(tuple(store.get(x) for x in m), gs["ctm"])
        bb = store.get(d.get("BBox"))
        if isinstance(bb, list) and len(bb) == 4:
            x0, y0, x1, y1 = (store.get(x) for x in bb)
            inner["clip"] = _meet(gs["clip"], _bounds(
                [_pt(inner["ctm"], *p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]))
        res = store.dict(d["Resources"]) if "Resources" in d else st.res
        box = _Box("form")
        self.boxes.append(box)
        kid = _Stream(data, ops, res, xref, st, i, name)
        st.kids.append(kid)
        self._run(kid, inner, boxes + (box,), depth + 1)

    def _show(self, st, i, gs, parts, tm, boxes, before, block):
        """Record a text-showing operation; returns the text matrix after it."""
        font, size, tz = gs["font"], gs["size"], gs["Tz"]
        tx, text = 0.0, []
        for p in parts:
            if isinstance(p, bytes) and font:
                for c in font.codes(p):
                    space = c == 32 and (not font.wide)
                    tx += (font.width(c) * size + gs["Tc"] + (gs["Tw"] if space else 0)) * tz
                    text.append(font.text(c))
            elif isinstance(p, float):
                tx -= p / 1000 * size * tz
                if p < -180:
                    text.append(" ")
        m = _mul(tm, gs["ctm"])
        lo, hi = gs["Ts"] - 0.22 * size, gs["Ts"] + 0.85 * size
        quad = [_pt(m, 0, lo), _pt(m, tx, lo), _pt(m, tx, hi), _pt(m, 0, hi)]
        words = re.sub(r"\s+", " ", "".join(text))
        if words.strip():
            real = abs(size) * math.hypot(m[2], m[3])
            angle = math.degrees(math.atan2(-m[1], m[0]))
            it = self._add("text", quad,
                           ("text", words.strip(), font.name, round(real), round(angle), gs["fill"]),
                           st, [i], gs, boxes, opacity=gs["ca"], color=gs["fill"], angle=angle,
                           size=real, text=words, hidden=gs["Tr"] in (3, 7),
                           flow=(_pt(m, 0, 0), _pt(m, tx, 0), block))
            if it:
                unit = size * tz
                it.patch = before + (f"[{_num(-tx * 1000 / unit)}] TJ".encode() if unit else b"")
        return _mul((1, 0, 0, 1, tx, 0), tm)

    def _annots(self, page):
        for an in page.annots() or ():
            if an.type[1] in ("Popup", "Widget", "Link", "Redact"):
                continue
            r = an.rect
            quad = [(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)]
            kind, ref = self.store.doc.xref_get_key(an.xref, "AP/N")
            look = self.store.digest(int(ref.split()[0])) if kind == "xref" else ""
            it = Item("annot", _bounds(quad), quad, ("annot", an.type[1], look), None, [],
                      xref=an.xref, text=an.type[1])
            self.items.append(it)

    # ---- putting pieces together
    def _cluster(self):
        """Lists of items that read as one thing: a line of text, a drawing, a picture."""
        groups, line = [], None
        paths = []
        for it in self.items:
            if it.hidden:
                continue
            if it.kind == "text":
                if line and self._continues(line[-1], it):
                    line.append(it)
                else:
                    line = [it]
                    groups.append(line)
                continue
            line = None
            if it.kind == "path":
                if _area(it.rect) > self.page_area / 2:
                    groups.append([it])
                else:
                    paths.append(it)
            else:
                groups.append([it])
        lead = {id(p): p for p in paths}

        def find(p):
            while lead[id(p)] is not p:
                lead[id(p)] = lead[id(lead[id(p)])]
                p = lead[id(p)]
            return p

        for p, q in zip(paths, paths[1:]):  # letters of a see-through word drawn as shapes
            if (p.opacity < SEE_THROUGH and p.opacity == q.opacity and p.color == q.color
                    and self._gap(p.rect, q.rect) < 0.8 * max(p.rect[2] - p.rect[0], p.rect[3] - p.rect[1],
                                                              q.rect[2] - q.rect[0], q.rect[3] - q.rect[1])):
                lead[id(find(q))] = find(p)
        active, checks = [], 0
        for p in sorted(paths, key=lambda p: p.rect[0]):
            active = [q for q in active if q.rect[2] + 5 >= p.rect[0]]
            checks += len(active)
            if checks > 2_000_000:
                break  # a map or chart with endless shapes: leave the rest single
            for q in active:
                if (q.rect[1] - 5 <= p.rect[3] and p.rect[1] - 5 <= q.rect[3]
                        and (p.opacity < SEE_THROUGH) == (q.opacity < SEE_THROUGH)):
                    lead[id(find(p))] = find(q)
            active.append(p)
        found = {}
        for p in paths:
            found.setdefault(id(find(p)), []).append(p)
        for g in found.values():
            if len(g) > 1 and _area(_join(p.rect for p in g)) > self.page_area * 0.6:
                groups += [[p] for p in g]
            else:
                groups.append(g)
        return groups

    @staticmethod
    def _gap(a, b):
        return math.hypot(max(b[0] - a[2], a[0] - b[2], 0), max(b[1] - a[3], a[1] - b[3], 0))

    @staticmethod
    def _continues(p, q):
        if (p.stream is not q.stream or abs(p.angle - q.angle) > 1 or p.boxes != q.boxes
                or (p.opacity < SEE_THROUGH) != (q.opacity < SEE_THROUGH)):
            return False
        t = math.radians(p.angle)
        dx, dy = q.flow[0][0] - p.flow[1][0], q.flow[0][1] - p.flow[1][1]
        along = dx * math.cos(t) - dy * math.sin(t)
        across = dx * math.sin(t) + dy * math.cos(t)
        size = max(p.size, q.size)
        return abs(across) < 0.4 * size and -0.6 * size < along < 1.6 * size

    # ---- choosing
    def at(self, point):
        """Things under a point, best guess first. Each is a list of items."""
        x, y = point
        hits = [it for it in self.items if not it.hidden
                and it.rect[0] - 1.5 <= x <= it.rect[2] + 1.5
                and it.rect[1] - 1.5 <= y <= it.rect[3] + 1.5 and _in_quad(it.quad, x, y)]
        # A click between the letters of a word drawn as shapes, or inside a logo
        for g in self.groups:
            if g[0].kind == "path" and 1 < len(g):
                r = _join(p.rect for p in g)
                if r[0] <= x <= r[2] and r[1] <= y <= r[3] and _area(r) < self.page_area / 2:
                    hits.append(g[0])
        found, seen = [], set()

        def offer(items, whole):
            key = frozenset(id(it) for it in items)
            if key in seen:
                return
            seen.add(key)
            area = _area(_join(it.rect for it in items))
            if all(it.markish for it in items):
                rank = 0
            elif whole and area < self.page_area * 0.4:
                rank = 1
            else:
                rank = 2
            found.append(((rank, not whole, area, -items[-1].order), items))

        shown = sum(1 for it in self.items if not it.hidden)
        for it in reversed(hits[-60:]):
            offer(self._group_of.get(id(it), [it]), False)
            for b in it.boxes:
                items = [k for k in b.items if not k.hidden]
                if not (len(items) > 10 and len(items) > 0.95 * shown):
                    offer(items, True)
        found.sort(key=lambda f: f[0])
        return [items for _, items in found[:12]]

    def inside(self, rect):
        """Items that lie (nearly) wholly in a rect."""
        out = []
        for it in self.items:
            if it.hidden:
                continue
            r = (it.rect[0] - .3, it.rect[1] - .3, it.rect[2] + .3, it.rect[3] + .3)
            m = _meet(r, rect)
            if m[2] > m[0] and m[3] > m[1] and (m[2] - m[0]) * (m[3] - m[1]) >= 0.85 * (
                    (r[2] - r[0]) * (r[3] - r[1])):
                out.append(it)
        return out

    def pictures_under(self, rect):
        """Does a picture reach into the rect without lying wholly in it (e.g. a scan)?"""
        whole = {id(it) for it in self.inside(rect)}
        for it in self.items:
            if it.kind == "image" and id(it) not in whole:
                m = _meet(it.rect, rect)
                if m[2] - m[0] > 2 and m[3] - m[1] > 2:
                    return True
        return False

    def split(self, items):
        """The items sorted into the things they belong to."""
        out = {}
        for it in items:
            out.setdefault(id(self._group_of.get(id(it), it)), []).append(it)
        return list(out.values())

    def copies(self, group):
        """Every place on this page where the group (from any page) appears.

        Returns [(moved, items)]; moved is the distance from where the original sits.
        """
        sigs = {}
        for it in group:
            sigs[it.sig] = sigs.get(it.sig, 0) + 1
        if any(len(self._by_sig.get(s, ())) < n for s, n in sigs.items()):
            return []
        anchor = min(group, key=lambda it: len(self._by_sig[it.sig]))
        out, used = [], set()
        for start in self._by_sig[anchor.sig]:
            dx, dy = start.rect[0] - anchor.rect[0], start.rect[1] - anchor.rect[1]
            if len(group) == 1:
                a, b = anchor.rect, start.rect
                if anchor.kind == "image" or (abs((a[2] - a[0]) - (b[2] - b[0])) < 1.5
                                              and abs((a[3] - a[1]) - (b[3] - b[1])) < 1.5):
                    resized = max(abs(b[2] - a[2] - dx), abs(b[3] - a[3] - dy))
                    out.append((max(math.hypot(dx, dy), resized), [start]))
                continue
            got, taken = [], set()
            for it in group:
                want = tuple(v + d for v, d in zip(it.rect, (dx, dy, dx, dy)))
                hit = next((c for c in self._by_sig[it.sig] if id(c) not in taken and id(c) not in used
                            and all(abs(p - q) < 1.5 for p, q in zip(c.rect, want))), None)
                if hit is None:
                    break
                taken.add(id(hit))
                got.append(hit)
            else:
                used |= taken
                out.append((math.hypot(dx, dy), got))
        return out


def describe(items):
    """A few words for a person: what is this?"""
    r = _join(it.rect for it in items)
    size = f"{r[2] - r[0]:.0f} × {r[3] - r[1]:.0f} pt"
    kinds = {it.kind for it in items}
    mark = all(it.markish for it in items)
    if kinds == {"text"}:
        t = re.sub(r"\s+", " ", " ".join(it.text.strip() for it in items)
                   if len(items) > 1 and any(len(it.text.strip()) > 1 for it in items)
                   else "".join(it.text for it in items)).strip()
        if "\ufffd" in t:
            t = ""
        t = f" “{t[:40]}{'…' if len(t) > 40 else ''}”" if t else f" ({size})"
        return ("Watermark text" if mark else "Text") + t
    if kinds == {"image"}:
        n = "Picture" if len(items) == 1 else f"{len(items)} pictures"
        return f"{'See-through p' + n[1:] if mark and len(items) == 1 else n} ({size})"
    if kinds == {"annot"}:
        return f"{items[0].text} annotation ({size})" if len(items) == 1 else f"{len(items)} annotations"
    if kinds == {"path"}:
        return f"{'Watermark shape' if mark else 'Drawing / logo' if len(items) > 1 else 'Shape'} ({size})"
    return f"{'Watermark' if mark else 'Whole group'}: pictures, shapes and text ({size})"


# ---------------------------------------------------------------- removing
class Remover:
    """Deletes items from pages. Forms shared with other pages are copied first."""

    def __init__(self, store):
        self.store, self.doc = store, store.doc
        self._made = {}

    def remove(self, scan, items):
        page = self.doc[scan.pno]
        gone = {id(it) for it in items}
        for it in items:
            if it.kind == "annot":
                page.delete_annot(page.load_annot(it.xref))
        if any(it.kind != "annot" for it in items):
            data, res = self._edit(scan.root, gone)
            xref = self.doc.get_new_xref()
            self.doc.update_object(xref, "<<>>")
            self.doc.update_stream(xref, data)
            self.doc.xref_set_key(page.xref, "Contents", f"{xref} 0 R")
            if res is not None:
                self.doc.xref_set_key(page.xref, "Resources", write_object(res))

    def _touched(self, st, gone):
        return any(id(it) in gone for it in st.items) or any(self._touched(k, gone) for k in st.kids)

    def _empty(self, st, gone):
        return all(id(it) in gone for it in st.items) and all(self._empty(k, gone) for k in st.kids)

    def _edit(self, st, gone):
        """(new stream bytes, new resources or None) without the items in `gone`."""
        store = self.store
        cuts = {}  # operation index -> replacement
        for it in st.items:
            if id(it) in gone:
                for k in it.ops:
                    cuts[k] = b""
                cuts[it.ops[-1]] = it.patch
        renamed = {}
        for kid in st.kids:
            if not self._touched(kid, gone):
                continue
            if self._empty(kid, gone):
                cuts[kid.op] = b""
                continue
            data, res = self._edit(kid, gone)
            key = (kid.xref, hashlib.md5(data).digest(), write_object(res) if res else "")
            if key not in self._made:
                self._made[key] = self._copy_form(kid, data, res)
            new = self._made[key]
            name = f"TpFm{new}"
            renamed[name] = Ref(new)
            cuts[kid.op] = f"/{name} Do".encode()
        out, pos = [], 0
        for k in sorted(cuts):
            _, _, start, end = st.ops[k]
            out += [st.data[pos:start], cuts[k], b" "]
            pos = end
        out.append(st.data[pos:])
        # Let go of pictures nothing paints any more, so saving drops them from the file.
        old = store.dict(st.res.get("XObject"))
        left = {str(a[-1]) for k, (op, a, _, _) in enumerate(st.ops)
                if op == "Do" and a and k not in cuts}
        dropped = {str(st.ops[k][1][-1]) for k in cuts if st.ops[k][0] == "Do"} - left
        # A form without resources of its own borrows these names: keep them all then.
        if any("Resources" not in store.dict(Ref(kid.xref)) for kid in st.kids):
            dropped = set()
        if not renamed and not dropped:
            return b"".join(out), None
        res = dict(st.res)
        res["XObject"] = {**{k: v for k, v in old.items() if k not in dropped}, **renamed}
        return b"".join(out), res

    def _copy_form(self, kid, data, res):
        d = dict(self.store.dict(Ref(kid.xref)))
        for k in ("Length", "Filter", "DecodeParms"):
            d.pop(k, None)
        if res is not None:
            d["Resources"] = res
        xref = self.doc.get_new_xref()
        self.doc.update_object(xref, write_object(d))
        self.doc.update_stream(xref, data)
        return xref


def blank_area(page, rect):
    """Wipe an area, scanned picture included, filling it with the colour around it."""
    r = pymupdf.Rect(rect) & (page.rect * page.derotation_matrix)
    if r.is_empty:
        return False
    ring = (pymupdf.Rect(r) + (-3, -3, 3, 3)) * page.rotation_matrix
    pix = page.get_pixmap(clip=ring, alpha=False, colorspace=pymupdf.csRGB)
    edge = [pix.pixel(x, y) for x in range(pix.width) for y in (0, pix.height - 1)]
    edge += [pix.pixel(x, y) for y in range(pix.height) for x in (0, pix.width - 1)]
    fill = tuple(sorted(p[c] for p in edge)[len(edge) // 2] / 255 for c in range(3)) if edge else (1, 1, 1)
    page.add_redact_annot(r, fill=fill, cross_out=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                          graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    return True
