"""The drawings and tables of a standard as pictures, cut out of the page they are printed on.

An answer that relies on "Figure 101" or "Table 5" shows the original under its text, on the page and in the PDF
report. No model is involved: the title is looked up in the text of the pages and the picture is cut from the page
itself, so it is always exactly what the standard prints. When a cut is not certain, the whole page is shown.

Everything is made once, after a document is indexed, and kept in data/figures/<document>/: index.json (which clause
refers to what, and where it is printed) and one PNG per picture.
"""
from __future__ import annotations

import functools
import hashlib
import io
import json
import re
import shutil
import threading
from pathlib import Path
from typing import Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np
import pymupdf as fitz
from PIL import Image
from scipy import ndimage

from . import config, pdf_extract

VERSION = 1
DPI = 200      # of the pictures; a page is measured at half of it
MAX_PARTS = 8  # pages of one table
FOLDER = config.DATA_DIR / "figures"

_NUMBER = r"(?:[A-Z]{1,2}\.?)?\d+(?:\.\d+)*[a-z]?(?![\w-])"
_WORD = r"(Fig(?:ures?|s?\.)|Tables?)"
_CITED = _NUMBER.replace(r"[\w-]", r"[A-Za-z0-9]|-\w")  # in the text it may end in the mark of italics: "Table 9_ ."
_REFERENCE = re.compile(rf"(?<![A-Za-z]){_WORD}\s*({_CITED})")
_NEXT = re.compile(rf"\s*(,|and|or|to|&|–)\s*({_CITED})")
_LINK = re.compile(r"[\s,_*()]*(?:and|or|to|&|–)?[\s_*(]*")
_ELSEWHERE = re.compile(r"[\s_*)]*(?:[a-z]\)\s*)?(?:of|in|from)\s+(?:the\s+)?(?:(?:BS|EN|DIN)\s+)*"
                        r"(?:(?:IEC|ISO|CISPR|EN|HD|ASTM|UL|ITU|CIE)\b[^\d\n]{0,12}(\d[\d-]*)|(Part\s*1)\b)")
_TITLE = re.compile(rf"^\W{{0,6}}{_WORD}\s*({_NUMBER})\W{{0,3}}?\s*(?:[–—:-]+\s*(?=\S)|(?=\((?:cont|conc|\d+\s*(?:of|/)\s*\d))|$)(.*)$", re.I)
_LEADER = re.compile(r"\.{5,}|…|(?:\. ){4,}")
# The same title as the reader of Windows sees it: dashes and dots are lost, digits are read as letters ("Table RS").
_SEEN_TITLE = re.compile(r"^\W{0,6}(Fig(?:ure|\.)|Table)\s*((?:[A-Z]{1,2}\s?[.,]?\s?)?[\dIlOoSBZ]{1,4}(?:\s?[.,]\s?[\dIlOoSBZ]{1,3})*[a-z]?)"
                         r"(?=$|[\s–—:(.-])(?:\W{0,3}[–—-].*|\W{0,3}(?-i:[A-Z0-9(]).*|\W*)$", re.I)
_HEADING = re.compile(r"^(?:(?:[A-Z]{1,2}\.)?\d+(?:\.\d+)+\s+\S|[A-Z]{1,2}\.\d+\s+[A-Z]|\d{1,2}\s+[A-Z][a-z]{3,}|Annex\s+[A-Z]{1,2}\b)")
_RUNNING = re.compile(r"©|\bIEC[\s:]*\d{4,5}|\bEN\s+(?:IEC\s+)?\d{4,5}|^\W?[–-]\s*\d{1,3}\s*[–-]|\bCISPR\s*\d", re.I)
_LOOK_ALIKE = str.maketrans("ILOSBZ", "110582")

PICTURE_NAME = re.compile(r"(?:figure|table)-(?:[A-Z]{1,2}\.?)?\d{1,4}(?:\.\d{1,3})*[a-z]?-p\d{1,4}-\d")

Box = Tuple[int, int, int, int]  # left, top, right, bottom, in points of the measured page


class Line(NamedTuple):
    """A printed line and its place on the measured page."""
    x0: float
    y0: float
    x1: float
    y1: float
    text: str


# ---------------------------------------------------------------------------
# What a clause refers to, and where it is printed
# ---------------------------------------------------------------------------
def _key(word: str, number: str) -> str:
    number = re.sub(r"^0(?=\.\d)", "O", number.strip().rstrip("."))  # a scan reads "Figure O.1" as "Figure 0.1"
    return ("table-" if word[0] in "tT" else "figure-") + number


def _between(first: str, last: str) -> List[str]:
    """"Figure 12 to Figure 19" means every figure in between as well."""
    a, b = re.fullmatch(r"(\D*)(\d+)", first), re.fullmatch(r"(\D*)(\d+)", last)
    if not a or not b or a.group(1) != b.group(1) or not 1 < int(b.group(2)) - int(a.group(2)) <= 12:
        return []
    return [f"{a.group(1)}{n}" for n in range(int(a.group(2)) + 1, int(b.group(2)))]


def _plain(row: str) -> str:
    return re.sub(r"<[^>]{1,40}>", "", row).strip().strip("*#_|> ").strip()


def references(text: str) -> List[Tuple[str, str]]:
    """The figures and tables a clause points to, in the order of its text, each with the standard it belongs to
    ("" is this one). The titles printed inside the clause are not references."""
    text = "\n".join(r for r in text.split("\n") if not ((m := _TITLE.match(_plain(r))) and m.group(3)))
    found: List[Tuple[str, str]] = []
    group: List[str] = []
    end = -1

    def close(where: str) -> None:
        found.extend((k, where) for k in group if (k, where) not in found)
        group.clear()

    def add(word: str, number: str, to: bool) -> None:
        if to and group:
            group.extend(_key(word, n) for n in _between(group[-1].split("-", 1)[1], number))
        group.append(_key(word, number))

    for m in _REFERENCE.finditer(text):
        gap = text[end:m.start()] if end >= 0 else "?"
        if not _LINK.fullmatch(gap):
            close("")
        add(m.group(1), m.group(2), bool(re.search(r"\bto\b|–", gap)))
        end = m.end()
        while m.group(1).lower() in ("figures", "tables") and (more := _NEXT.match(text, end)):  # "Figures 9 and 10"
            add(m.group(1), more.group(2), more.group(1) in ("to", "–"))
            end = more.end()
        if other := _ELSEWHERE.match(text, end):
            close("part 1" if other.group(2) else other.group(1).rstrip("-"))
            end = -1
    close("")
    return found


def references_of(clauses: Iterable[Tuple[str, str]], tables: Iterable[str]) -> Dict[str, List[Tuple[str, str]]]:
    """What each clause refers to. A table that no clause refers to belongs to the clause that it is printed in, as in
    an annex that is one table."""
    clauses = list(clauses)
    found: Dict[str, List[Tuple[str, str]]] = {}
    for number, text in clauses:
        own = found.setdefault(number.casefold(), [])
        own += [r for r in references(text) if r not in own]
    alone = set(tables) - {key for refs in found.values() for key, where in refs if not where}
    for number, text in clauses:
        own = found[number.casefold()]
        for row in text.split("\n"):
            m = _TITLE.match(_plain(row))
            if m and m.group(3) and (_key(m.group(1), m.group(2)), "") not in own and _key(m.group(1), m.group(2)) in alone:
                own.append((_key(m.group(1), m.group(2)), ""))
    return {number: refs for number, refs in found.items() if refs}


def titles(texts: Sequence[str]) -> Dict[str, Dict[int, str]]:
    """The title of every figure and table on the pages (1 = first) that print it, as {page: title}; lists of contents
    do not count."""
    named: Dict[str, Dict[int, str]] = {}
    bare: Dict[str, Dict[int, str]] = {}  # a number that stands alone on its line: used when no title is found
    for n, text in enumerate(texts, 1):
        rows = [_plain(r) for r in text.split("\n")]
        if sum(bool(_LEADER.search(r)) for r in rows) >= 4:
            continue
        for r in rows:
            m = _TITLE.match(r) if len(r) < 300 and not _LEADER.search(r) else None
            if m:
                name = _plain(m.group(3)).strip("*_ ")
                (named if name else bare).setdefault(_key(m.group(1), m.group(2)), {}).setdefault(n, name)
    # a page that only prints titles which are printed on other pages too is a list of contents without dots
    on_page: Dict[int, List[str]] = {}
    for key, pages in named.items():
        for n in pages:
            on_page.setdefault(n, []).append(key)
    lists = {n for n, keys in on_page.items() if len(keys) >= 4 and all(len(named[k]) > 1 for k in keys)}
    return {**bare, **{k: {n: t for n, t in pages.items() if n not in lists} or pages for k, pages in named.items()}}


def copies(pages: Iterable[int]) -> List[List[int]]:
    """The places a title is printed at: pages that follow each other are one table, others are another version of it
    (an annex often prints a table of the standard again, with changes)."""
    groups: List[List[int]] = []
    for n in sorted(pages):
        if groups and n == groups[-1][-1] + 1:
            groups[-1].append(n)
        else:
            groups.append([n])
    return groups


# ---------------------------------------------------------------------------
# One page, measured
# ---------------------------------------------------------------------------
def _read(pdf_path: str, index: int) -> Tuple[Image.Image, List[Line]]:
    """The picture of a page, the right way up, and its lines."""
    with pdf_extract.FITZ_LOCK, fitz.open(pdf_path) as doc:
        page = doc[index]
        scan = pdf_extract.needs_ocr(page)
        rows = [] if scan else [(l, text) for b in page.get_text("dict")["blocks"] for l in b.get("lines", [])
                                if (text := "".join(s["text"] for s in l["spans"]).strip())]

        def direction(line: Dict) -> float:
            return (fitz.Point(line["dir"]) * page.rotation_matrix - fitz.Point(0, 0) * page.rotation_matrix).y

        long = [direction(l) for l, text in rows if len(text) > 12]
        if sum(abs(d) > 0.9 for d in long) > 0.6 * len(long):  # a wide table printed along the page
            page.set_rotation((page.rotation + (90 if sum(long) < 0 else 270)) % 360)
        pixmap = page.get_pixmap(dpi=DPI, colorspace=fitz.csRGB, alpha=False)
        picture = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
        lines = [Line(*(v * DPI / 144 for v in fitz.Rect(l["bbox"]) * page.rotation_matrix), text) for l, text in rows]
    if scan:
        picture, lines = _read_scan(picture)
    return picture, sorted(lines, key=lambda l: (l.y0, l.x0))


def _read_scan(picture: Image.Image) -> Tuple[Image.Image, List[Line]]:
    """The lines of a scanned page, which is turned first when it is printed sideways."""
    def read(img: Image.Image) -> Tuple[int, Image.Image, List[Line]]:
        seen = pdf_extract._read_picture(img)
        w, h = img.width / 2, img.height / 2
        return pdf_extract._readable(seen), img, [Line(l.left * w, l.top * h, l.right * w, l.bottom * h, str(l)) for l in seen]

    count, _, lines = read(picture)
    if count < 25:
        best = max((read(picture.transpose(way)) for way in (Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_270)), key=lambda r: r[0])
        if best[0] >= max(15, 3 * count):
            return best[1], best[2]
    return picture, lines


class _Page:
    """What the cuts need to know about a page: its text column, its running header and the ink that is not text."""

    def __init__(self, picture: Image.Image, lines: List[Line]) -> None:
        self.picture, self.lines = picture, lines
        grey = np.asarray(picture.convert("L"))
        self.h, self.w = grey.shape[0] // 2, grey.shape[1] // 2
        small = grey[:2 * self.h, :2 * self.w].reshape(self.h, 2, self.w, 2)
        self.dark = small.min(axis=(1, 3)) < 165
        self.ink = self.dark | _tinted(small.max(axis=(1, 3)) < 238)
        long = [l for l in lines if len(l.text) >= 45]
        self.left = min(0.12 * self.w, float(np.percentile([l.x0 for l in long], 20)) if long else self.w)
        self.right = max(0.88 * self.w, float(np.percentile([l.x1 for l in long], 80)) if long else 0)
        self.top = max((l.y1 for l in lines if self.running(l) and l.y0 < 0.5 * self.h), default=2)
        self.bottom = min((l.y0 for l in lines if self.running(l) and l.y0 > 0.5 * self.h), default=0.97 * self.h)
        cover = np.zeros_like(self.ink)
        for l in lines:
            cover[max(0, int(l.y0) - 2):int(l.y1) + 3, max(0, int(l.x0) - 3):int(l.x1) + 4] = True
        free = self.ink & ~cover
        free[:, :max(0, int(self.left - 0.05 * self.w))] = False
        free[:, int(self.right + 0.05 * self.w):] = False
        marks, _count = ndimage.label(free, np.ones((3, 3)))
        for k, (ys, xs) in enumerate(ndimage.find_objects(marks), 1):  # dust, and the bars that mark a change
            tall, wide = ys.stop - ys.start, xs.stop - xs.start
            if max(tall, wide) < 6 or (wide < 5 and (xs.start > self.right - 2 or xs.stop < self.left + 2)):
                free[ys, xs][marks[ys, xs] == k] = False
        self.free = free
        self.frames = _frames(self)

    def running(self, l: Line) -> bool:
        return len(l.text) < 90 and (l.y0 < 0.09 * self.h or l.y1 > 0.93 * self.h) and bool(_RUNNING.search(l.text) or re.fullmatch(r"\W*\d{1,3}\W*", l.text))

    def title(self, l: Line) -> str:
        """The key of the title that this line prints, or ""."""
        m = _SEEN_TITLE.match(l.text)
        if not m or not (re.search(r"\d", m.group(2)) or m.group(2).isupper()):
            return ""
        return _fold(_key(m.group(1), m.group(2)))

    @functools.cached_property
    def titles(self) -> List[Tuple[str, Line]]:
        """The titles on this page with their keys. The reader often gives the number and the name as two lines."""
        found = []
        for l in self.lines:
            if key := self.title(l):
                for r in sorted(self.lines, key=lambda r: r.x0):
                    if r.x0 >= l.x1 - 12 and r.x0 - l.x1 < 0.05 * self.w and min(l.y1, r.y1) - max(l.y0, r.y0) > 0.5 * (l.y1 - l.y0) and not self.title(r):
                        l = Line(l.x0, min(l.y0, r.y0), r.x1, max(l.y1, r.y1), f"{l.text} {r.text}")
                found.append((key, l))
        return found

    def titled(self, key: str) -> List[Line]:
        """The lines that print this title, best first: with its name, and not the start of a sentence ("Table 5. The")."""
        found = [l for k, l in self.titles if k == _fold(key)]
        return sorted(found, key=lambda l: (bool(re.search(r"\d\s*\.\s+[A-Z]", l.text)), len(l.text) < len(key) + 5))

    def body(self, l: Line) -> bool:
        """A line of the running text: as wide as the column, or a clause heading at its left edge."""
        if l.x1 - l.x0 >= 0.72 * (self.right - self.left) and len(l.text.split()) >= 7:
            return True
        return l.x0 < self.left + 0.03 * self.w and bool(_HEADING.match(l.text))

    def drawn(self, a: float, b: float) -> bool:
        """Is there ink that is not text between these two heights?"""
        return bool(self.free[max(0, int(a)):max(0, int(b))].any())

    @functools.cached_property
    def drawings(self) -> List[Box]:
        """The ink that is not text, from top to bottom; parts that stand close together are one drawing."""
        near = ndimage.binary_dilation(self.free, np.ones((int(0.02 * self.h) | 1, int(0.03 * self.w) | 1)))
        marks, _count = ndimage.label(near)
        boxes = []
        for k, (ys, xs) in enumerate(ndimage.find_objects(marks), 1):
            own = self.free[ys, xs] & (marks[ys, xs] == k)
            rows, cols = np.flatnonzero(own.any(axis=1)), np.flatnonzero(own.any(axis=0))
            boxes.append((xs.start + int(cols[0]), ys.start + int(rows[0]), xs.start + int(cols[-1]) + 1, ys.start + int(rows[-1]) + 1))
        return sorted(boxes, key=lambda b: b[1])

    def end_of(self, line: Line, centred: bool) -> float:
        """Where a title or a paragraph ends that goes on over the next lines."""
        end, high, middle = line.y1, max(8.0, line.y1 - line.y0), (line.x0 + line.x1) / 2
        for l in self.lines:
            if l.y0 > line.y0 + 0.5 * high and -0.5 * high < l.y0 - end < 0.75 * high and not _HEADING.match(l.text) and not self.title(l) \
                    and (abs((l.x0 + l.x1) / 2 - middle) < 0.06 * self.w if centred else l.x0 < self.left + 0.05 * self.w) \
                    and not self.drawn(end + 1, l.y0 - 1):
                end = max(end, l.y1)
        return end

    def trimmed(self, y0: float, y1: float, x0: Optional[float] = None, x1: Optional[float] = None) -> Optional[Box]:
        """The inked part of these rows, with a small edge that does not touch the lines above and below."""
        a, b = max(0, int(y0)), min(self.h, int(y1) + 1)
        part = self.ink[a:b]
        rows = np.flatnonzero(part[:, int(self.left - 0.02 * self.w):int(self.right + 0.02 * self.w)].any(axis=1))
        if not len(rows):
            return None
        if x0 is None or x1 is None:  # a drawing may be wider than the text; what is printed along the edge of the page is not part of it
            cols = np.flatnonzero(part.any(axis=0))
            inside = cols[(cols >= self.left - 0.02 * self.w) & (cols <= self.right + 0.02 * self.w)]
            x0, x1 = inside[0], inside[-1]
            for c in cols[cols < x0][::-1]:
                x0 = c if x0 - c < 0.025 * self.w else x0
            for c in cols[cols > x1]:
                x1 = c if c - x1 < 0.025 * self.w else x1
        first, last, edge = a + int(rows[0]), a + int(rows[-1]), 6
        above = max((l.y1 for l in self.lines if l.y1 <= first + 2 and l.y1 < y0 + 2), default=0)
        below = min((l.y0 for l in self.lines if l.y0 >= last - 2 and l.y0 > y1 - 2), default=self.h)
        return (max(0, int(x0) - edge), max(0, min(first, max(first - edge, int(above) + 1))),
                min(self.w, int(x1) + edge + 1), min(self.h, max(last + 1, min(last + edge, int(below) - 1))))


def _tinted(light: np.ndarray) -> np.ndarray:
    """Areas with a tone, such as photographs; not the tint of the whole paper or of a strip along its edge."""
    marks, _count = ndimage.label(ndimage.binary_opening(light, np.ones((12, 12))))
    h, w = light.shape
    keep = [0] + [int(ys.start > 3 and xs.start > 3 and ys.stop < h - 3 and xs.stop < w - 3) for ys, xs in ndimage.find_objects(marks)]
    return np.asarray(keep, dtype=bool)[marks]


def _fold(key: str) -> str:
    """Letters that a reader takes for digits, and the other way round, count as the same; dots are often lost."""
    word, number = key.split("-", 1)
    return f"{word}-{re.sub(r'[ .,]', '', number).upper().translate(_LOOK_ALIKE)}"


# ---------------------------------------------------------------------------
# The cuts
# ---------------------------------------------------------------------------
def _drawing_above(page: _Page, end: float) -> Optional[Tuple[float, bool]]:
    """Where the drawing starts that stands above this height, and whether it is the first thing on the page.

    Every drawing has its title under it: all drawings since the title before belong together, also with a few lines of
    explanation between them. What stands above them is the running text."""
    floor = page.top
    for key, l in page.titles:
        if l.y1 <= end - 2 and re.search(r"[–—-]\s*(?:\w|$)|\w{4,}\W+\w{4,}\s*$|\(\d", l.text):  # with its name: "Table 16" alone stands in a flow chart
            table = _table_under(page, l) if key.startswith("table-") else None
            floor = max(floor, table[3] if table else page.end_of(l, centred=True))
    drawings = [b for b in page.drawings if b[1] >= floor - 2 and b[1] < end - 2]
    for b in drawings:
        across = b[2] - b[0] > 0.65 * page.w and b[3] - b[1] < 0.07 * page.h and page.ink[b[1]:b[3], b[0]:b[2]].mean() > 0.7
        rest = b[1] < page.top + 0.08 * page.h and _is_table(page, b) and any(o[1] > b[3] and o[3] - o[1] > 0.05 * page.h for o in drawings)
        if across or rest:  # an advertisement of a download site, or the end of a table of the page before
            floor = b[3]
    drawings = [b for b in drawings if b[1] >= floor - 2]
    large = [b for b in drawings if b[3] - b[1] >= 0.03 * page.h]
    if not large:
        return None
    top = large[-1][1]
    for b in sorted(drawings, key=lambda b: -b[3]):
        if b[1] < top:
            lines = [l for l in page.lines if b[3] - 2 <= l.y0 and l.y1 <= top + 2]
            text = sum(map(page.body, lines))
            if text > 4 or any(_HEADING.match(l.text) and page.body(l) for l in lines):
                break
            if top - b[3] <= 0.012 * page.h or b[3] - b[1] >= (0.045 if text else 0.02) * page.h:  # else a stray mark
                top = b[1]
    above = sorted((l for l in page.lines if l.y0 >= floor - 1 and l.y1 <= top + 4 and not _RUNNING.search(l.text)), key=lambda l: -l.y1)
    plain = not any(page.body(l) for l in above)
    if floor == page.top and plain and top - floor < 0.1 * page.h:
        return min([top] + [l.y0 for l in above] + [b[1] for b in drawings]), True
    first = floor == page.top and (plain or sum(map(page.body, above)) <= 4 and not any(_HEADING.match(l.text) for l in above))
    for l in above:  # "Dimensions in millimetres", or the "a)" of the first of several drawings
        at_edge = l.x0 < page.left + 0.04 * page.w and not re.match(r"[a-z]\)", l.text)
        if len(l.text) >= 45 or at_edge or top - l.y1 > 0.03 * page.h or re.search(r"[.;,]$", l.text) or _HEADING.match(l.text):
            break
        top = min(top, l.y0)
    return top, first


def _cut_figure(page: _Page, key: str) -> Tuple[Optional[Box], bool]:
    """From the first line of the drawing down to its title, and whether it may have started on the page before."""
    best: Tuple[Optional[Box], bool] = (None, False)
    for title in page.titled(key):
        found = _drawing_above(page, title.y0)
        if found:
            box = page.trimmed(found[0], page.end_of(title, centred=True))
            if box and (not best[0] or box[3] - box[1] > best[0][3] - best[0][1]):
                best = box, found[1]
        elif not best[0] and not any(page.body(l) for l in page.lines if l.y1 < title.y0):
            best = None, True  # the title is the first line of the page: the drawing is on the page before
    return best


def _started_before(page: _Page, least: float) -> Optional[Box]:
    """The drawing at the end of this page when it has no title there: it goes on, or has its title, on the next one."""
    found = _drawing_above(page, page.h)
    if not found:
        return None
    large = [b for b in page.drawings if b[3] - b[1] >= least * page.h and b[2] - b[0] >= 0.15 * page.w and b[1] >= found[0] - 2]
    if not large or _is_table(page, large[-1]):
        return None
    under = [l for l in page.lines if l.y0 >= large[-1][3] - 2 and l.y1 <= page.bottom]
    if sum(map(page.body, under)) > 4 or any(_HEADING.match(l.text) and page.body(l) for l in under):
        return None
    end = large[-1][3]
    for l in under:
        end = max(end, l.y1) if l.y0 - end < 0.06 * page.h else end
    return page.trimmed(found[0], min(end, page.bottom - 1))


def _frames(page: _Page) -> List[Box]:
    """Everything that is ruled: tables, and single lines across the page."""
    rules = ndimage.binary_opening(page.dark, np.ones((1, 34))) | ndimage.binary_opening(page.dark, np.ones((20, 1)))
    marks, _count = ndimage.label(ndimage.binary_dilation(rules, np.ones((5, 5))), np.ones((3, 3)))
    boxes = [(xs.start + 2, ys.start + 2, xs.stop - 2, ys.stop - 2) for ys, xs in ndimage.find_objects(marks)]
    return sorted((b for b in boxes if b[2] - b[0] > 0.12 * page.w), key=lambda b: b[1])


def _is_table(page: _Page, box: Box) -> bool:
    """Three or more lines from one side to the other, and nothing else than straight lines."""
    part = page.dark[box[1]:box[3], box[0]:box[2]]
    level, upright = ndimage.binary_opening(part, np.ones((1, 34))), ndimage.binary_opening(part, np.ones((20, 1)))
    full = ndimage.binary_dilation(level, np.ones((3, 1))).sum(axis=1) > 0.9 * (box[2] - box[0])
    rest = page.free[box[1]:box[3], box[0]:box[2]] & ~ndimage.binary_dilation(level | upright, np.ones((5, 5)))
    marks, _count = ndimage.label(rest, np.ones((3, 3)))
    return ndimage.label(full)[1] >= 3 and sum(max(ys.stop - ys.start, xs.stop - xs.start) >= 12 for ys, xs in ndimage.find_objects(marks)) <= 2


def _grown(page: _Page, frame: Box) -> Box:
    """The whole table: it may be printed in two halves side by side, and without upright lines it is a set of rules of
    the same width."""
    x0, y0, x1, y1 = frame
    for b in page.frames:
        if b[1] <= y1 and b[3] >= y0 and (b[0] <= x1 and b[2] >= x0 or (abs(b[1] - y0) < 0.015 * page.h and max(b[0] - x1, x0 - b[2]) < 0.1 * page.w)):
            x0, y0, x1, y1 = min(x0, b[0]), min(y0, b[1]), max(x1, b[2]), max(y1, b[3])
        elif b[1] > y1 and abs(b[0] - x0) < 0.015 * page.w and abs(b[2] - x1) < 0.015 * page.w \
                and not any(y1 - 2 <= l.y0 and l.y1 <= b[1] + 4 and (page.title(l) or (_HEADING.match(l.text) and l.x0 < x0 + 4)) for l in page.lines):
            y1 = b[3]
    return x0, y0, x1, y1


def _table_under(page: _Page, title: Line) -> Optional[Box]:
    """The ruled frame that starts right under this title."""
    end = page.end_of(title, centred=True)
    near = [b for b in page.frames if b[2] - b[0] > 0.2 * page.w and title.y0 - 2 <= b[1] <= end + 0.09 * page.h]
    box = _grown(page, near[0]) if near else None
    return box if box and box[3] - box[1] >= 0.015 * page.h else None


def _cut_table(page: _Page, key: str) -> Optional[Box]:
    """From its title down to the last line of its frame."""
    for title in page.titled(key):
        if box := _table_under(page, title):
            return page.trimmed(title.y0 - 2, box[3] + 2, min(box[0], title.x0), max(box[2], title.x1))
    return None


def _goes_on(page: _Page, width: int) -> Optional[Box]:
    """The rest of a table at the top of the next page, printed there without its title."""
    start = next((b for b in page.frames if b[2] - b[0] > 0.2 * page.w), None)
    if not start or start[1] > page.top + 0.18 * page.h:
        return None
    x0, y0, x1, y1 = _grown(page, start)
    above = "".join(l.text for l in page.lines if page.top + 1 < l.y0 and l.y1 <= y0 + 2)
    if y1 - y0 < 0.03 * page.h or abs((x1 - x0) - width) > 0.05 * page.w or len(above) > 12 or page.dark[y0:y1, x0:x1].mean() > 0.3:
        return None
    return page.trimmed(y0 - 2, y1 + 2, x0, x1)


class Part(NamedTuple):
    """One picture of a figure or table: the page it is on, whether it is a cut or the whole page, and the picture."""
    page: int
    exact: bool
    picture: Image.Image


def cut(pdf_path: str, first: int, last: int, key: str, pages: Sequence[int]) -> List[Part]:
    """The pictures of one figure or table: one, or one for every page that it goes over. pages are those that print its
    title; first and last are the English part of the PDF."""
    parts: List[Part] = []
    loaded = functools.lru_cache(maxsize=None)(lambda n: _Page(*_read(pdf_path, first + n - 1)))

    def add(n: int, box: Optional[Box]) -> None:
        page = loaded(n)
        place = box or page.trimmed(page.top + 1, page.bottom - 1) or (0, 0, page.w, page.h)
        parts.append(Part(n, bool(box), page.picture.crop(tuple(2 * v for v in place))))

    if key.startswith("figure-"):
        for n in pages:
            page = loaded(n)
            box, before = _cut_figure(page, key)
            flowing = page.top < 0.02 * page.h  # a web page as PDF: no running header, and drawings are cut anywhere
            if before and not parts and n > 1 and (start := _started_before(loaded(n - 1), 0.03 if flowing else 0.06)):
                add(n - 1, start)
                if box:
                    add(n, page.trimmed(page.top + 1, box[3] - 6))
            else:
                add(n, box)
        return parts
    n, width = pages[0], 0
    while len(parts) < MAX_PARTS:
        page = loaded(n)
        box = _cut_table(page, key) or (_goes_on(page, width) if parts else None)
        if not box and n not in pages:
            break
        add(n, box)
        n += 1
        if n not in pages and (not box or first + n > last or any(l.y0 > box[3] and l.y1 < page.bottom for l in page.lines)):
            break
        width = box[2] - box[0] - 13 if box else width
    return parts


# ---------------------------------------------------------------------------
# What is kept of a document
# ---------------------------------------------------------------------------
def _save(picture: Image.Image, path: Path) -> None:
    colours = np.asarray(picture).astype(np.int16)
    data = io.BytesIO()
    if (colours.max(axis=2) - colours.min(axis=2)).max() >= 24:
        picture.save(data, "PNG", optimize=True)
    else:  # 16 greys are enough for print, and a third of the size
        greys = Image.fromarray(((np.asarray(picture.convert("L")).astype(np.int16) + 8) // 17).astype(np.uint8), "P")
        greys.putpalette([level * 17 for level in range(16) for _ in range(3)])
        greys.save(data, "PNG", optimize=True, bits=4)
    path.write_bytes(data.getvalue())  # in one go: an answer on the screen may be asking for it


def _page_texts(pdf_path: str) -> Tuple[int, List[str]]:
    """The first page of the English part and the texts of its pages; a scan that was indexed has them in its cache."""
    digest = hashlib.sha256()
    with open(pdf_path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    with pdf_extract.FITZ_LOCK, fitz.open(pdf_path) as doc:
        first, last = pdf_extract.preferred_page_range(doc)
    texts = []
    for n in range(first, last):
        with pdf_extract.FITZ_LOCK, fitz.open(pdf_path) as doc:  # page by page, so that a user can open one meanwhile
            text = None if pdf_extract.needs_ocr(doc[n]) else doc[n].get_text()
        if text is None:
            cached = pdf_extract._ocr_cache_path(digest.hexdigest()[:32], n)
            text = cached.read_text(encoding="utf-8") if cached and cached.is_file() else ""
        texts.append(text)
    a, b = pdf_extract.english_pages(texts)
    return first, [t if a <= i < b else "" for i, t in enumerate(texts)]


def prepare(doc_id: str, pdf_path: str, clauses: Iterable[Tuple[str, str]]) -> Dict:
    """Finds and cuts out every figure and table of an indexed document; clauses are (number, text). This takes seconds
    for a PDF with text and a few minutes for a scan. What was kept before stays in use until all is ready."""
    folder = FOLDER / doc_id
    folder.mkdir(parents=True, exist_ok=True)
    first, texts = _page_texts(pdf_path)
    named = titles(texts)
    known = references_of(clauses, [k for k in named if k.startswith("table-")])
    pictures: Dict[str, List[Dict]] = {}
    for key, pages in named.items():
        for places in copies(pages):
            try:
                parts = cut(pdf_path, first, first + len(texts), key, places)
            except Exception as exc:  # noqa: BLE001 - the page of the reference can still be opened
                print(f"Warning: {key} of {doc_id} was not cut out: {exc!r}")
                continue
            entry = {"page": places[0], "title": pages[places[0]], "parts": []}
            for n, part in enumerate(parts, 1):
                name = f"{key}-p{places[0]}-{n}"
                _save(part.picture, folder / f"{name}.png")
                entry["parts"].append({"name": name, "page": part.page, "w": part.picture.width, "h": part.picture.height, "exact": part.exact})
            pictures.setdefault(key, []).append(entry)
    index = {"version": VERSION, "clauses": known, "pictures": pictures}
    fresh = folder / "index.new"
    fresh.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    fresh.replace(folder / "index.json")
    names = {p["name"] for entries in pictures.values() for e in entries for p in e["parts"]}
    for old in folder.glob("*.png"):
        if old.stem not in names:
            old.unlink(missing_ok=True)
    return index


def remove(doc_id: str) -> None:
    shutil.rmtree(FOLDER / doc_id, ignore_errors=True)


def index_of(doc_id: str) -> Optional[Dict]:
    """What is kept of a document; None until it is ready."""
    path = FOLDER / doc_id / "index.json"
    try:
        found = _read_index(str(path), path.stat().st_mtime_ns)
    except (OSError, ValueError):
        return None
    return found if found.get("version") == VERSION else None


@functools.lru_cache(maxsize=64)
def _read_index(path: str, _changed: int) -> Dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# The pictures of an answer
# ---------------------------------------------------------------------------
def _part_1(standard: str) -> str:
    """"60335-1" for "IEC 60335-2-24:2020": the general part that a particular requirement adds to."""
    m = re.search(r"\b(\d{5})-2-\d+", standard)
    return f"{m.group(1)}-1" if m else ""


def attach(sources: Sequence[Dict]) -> List[Dict]:
    """The clauses of an answer, each with the figures and tables its text refers to. A particular standard also refers
    to tables of its Part 1: they are taken from the Part 1 that is among the sources of the same answer."""
    general = {}
    for s in sources:
        if m := re.search(r"\b(\d{5}-1)\b", s.get("standard") or ""):
            general.setdefault(m.group(1), s.get("doc_id"))
    out = []
    for s in sources:
        doc_id, found = s.get("doc_id") or "", []
        index = index_of(doc_id) if doc_id else None
        clause = re.sub(r"\s*\(part\s+\d+\)\s*$", "", str(s.get("clause") or ""), flags=re.I).strip().casefold()
        part_1 = _part_1(s.get("standard") or "")
        for key, where in (index or {}).get("clauses", {}).get(clause, []):
            home, book = doc_id, index
            entries = book["pictures"].get(key) or book["pictures"].get(key.rstrip("abcdefgh")) if not where else None
            if not entries and part_1 and (not where or where in ("part 1", part_1)) and general.get(part_1):
                home = general[part_1]
                entries = (index_of(home) or {}).get("pictures", {}).get(key)
            if not entries:
                continue
            entry = min(entries, key=lambda e: abs(e["page"] - (s.get("page") or 0)) if home == doc_id else e["page"])
            word, number = key.split("-", 1)
            picture = {"id": f"{home}/{entry['parts'][0]['name']}", "label": f"{word.capitalize()} {number}", "title": entry["title"], "doc_id": home,
                       "standard": next((o.get("standard") for o in sources if o.get("doc_id") == home), ""), "parts": entry["parts"]}
            if picture["id"] not in {f["id"] for f in found}:
                found.append(picture)
        out.append({**s, "figures": found} if found else dict(s))
    return out


# ---------------------------------------------------------------------------
# Kept up to date in the background
# ---------------------------------------------------------------------------
_catching_up = threading.Lock()


def catch_up(documents, clauses_of, fresh: str = "") -> None:
    """Prepares the documents that are not ready yet, and the one that has just been indexed (fresh), one at a time.
    documents() gives (doc_id, pdf path) and clauses_of(doc_id) the (number, text) of its clauses."""
    def run() -> None:
        with _catching_up:
            for doc_id, pdf_path in documents():
                if (doc_id != fresh and index_of(doc_id)) or not Path(pdf_path).is_file():
                    continue
                try:
                    prepare(doc_id, pdf_path, clauses_of(doc_id))
                except Exception as exc:  # noqa: BLE001 - the site works without the pictures
                    print(f"Warning: the figures of {doc_id} are not ready: {exc!r}")

    threading.Thread(target=run, daemon=True).start()
