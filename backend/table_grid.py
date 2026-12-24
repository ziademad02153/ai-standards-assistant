"""Tables with merged or empty cells on scanned pages.

The page reader handles a plain table well, but where one cell covers several rows ("Motor-operated
appliances" next to two limits) it puts limits next to the wrong product. The ruled lines are in the picture,
so the table is redrawn without merged cells: every column gets a name, every cell stands once, with a dash in its
other places, and the program repeats its words there. That reading is checked against the picture cell by cell: what
is filled, how much is printed in it, and what the first reading had.
"""
from __future__ import annotations

import functools
import re
from itertools import groupby
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

DARK = 140       # grey level below which a pixel counts as printed text
LIGHT = 190      # the thin strokes of a small character, such as the arms of a "+"
LINE = 205       # table lines are often a thin light grey
MAX_WIDEN = 2.2   # a cell over several columns is written into the first of them unless that makes it far too wide

_DASH = np.full((14, 22), 255, np.uint8)  # an empty cell; left empty, the reader skips it and shifts the row
_DASH[6:9, 2:20] = 0


def _runs(dark: np.ndarray, length: int) -> List[Tuple[float, int, int]]:
    """Straight printed lines of at least `length` pixels: (y, x0, x1). Pass the transpose for vertical ones."""
    if dark.shape[1] <= length:
        return []
    total = np.cumsum(np.pad(dark.astype(np.int32), ((0, 0), (1, 0))), axis=1)
    full = (total[:, length:] - total[:, :-length]) >= 0.97 * length
    merged: List[List[int]] = []
    for y in np.nonzero(full.any(axis=1))[0]:
        x = np.nonzero(full[y])[0]
        cut = np.nonzero(np.diff(x) > 12)[0]
        for a, b in zip(np.r_[x[0], x[cut + 1]], np.r_[x[cut], x[-1]]):
            y0, x0, x1 = int(y), int(a), int(b) + length
            for m in reversed(merged[-60:]):
                if y0 - m[1] <= 3 and x0 < m[3] and x1 > m[2]:
                    m[1], m[2], m[3] = y0, min(m[2], x0), max(m[3], x1)
                    break
            else:
                merged.append([y0, y0, x0, x1])
    return [((a + b) / 2, c, d) for a, b, c, d in merged if b - a <= 12]


def _cluster(values: List[float], gap: int = 12) -> List[float]:
    groups: List[List[float]] = []
    for v in sorted(values):
        if groups and v - groups[-1][-1] <= gap:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [sum(g) / len(g) for g in groups]


def _root(parent: List[int], i: int) -> int:
    while parent[i] != i:
        i = parent[i]
    return i


def _tables(dark: np.ndarray, least: int = 3) -> List[Tuple[List[float], List[float], List[List[int]]]]:
    """Every ruled table: row edges, column edges, and for each grid square the cell it belongs to."""
    hor = _runs(dark, 90)

    # a short upright line is a table line when both its ends touch a horizontal line, or when one end does
    # and it stands exactly under a longer one; the stem of a letter does neither
    def ends(line: Tuple[float, int, int]) -> int:
        return sum(any(abs(y - e) <= 7 and a - 8 <= line[0] <= b + 8 for y, a, b in hor) for e in line[1:])

    upright = _runs(dark.T, 22)
    ver = [v for v in upright if v[2] - v[1] >= 60 or ends(v) == 2]
    known = [v[0] for v in ver]
    ver += [v for v in upright if v not in ver and v[2] - v[1] >= 26 and ends(v)
            and any(abs(v[0] - x) <= 4 for x in known)]
    lines = [("h", *h) for h in hor] + [("v", *v) for v in ver]
    parent = list(range(len(lines)))
    for i, h in enumerate(lines[:len(hor)]):
        for j, v in enumerate(lines[len(hor):], start=len(hor)):
            if v[2] - 8 <= h[1] <= v[3] + 8 and h[2] - 8 <= v[1] <= h[3] + 8:
                parent[_root(parent, i)] = _root(parent, j)
    groups: Dict[int, List[tuple]] = {}
    for i, line in enumerate(lines):
        groups.setdefault(_root(parent, i), []).append(line)

    found = []
    for group in groups.values():
        h = [g[1:] for g in group if g[0] == "h"]
        v = [g[1:] for g in group if g[0] == "v"]
        # a vertical line that starts inside a row splits it: a sentence on top, its values below
        ys = _cluster([y for y, _, _ in h] + [e for _, a, b in v for e in (a, b)])
        xs = _cluster([x for x, _, _ in v])
        rows, cols = len(ys) - 1, len(xs) - 1
        if len(h) < least or rows < 2 or cols < 2 or rows * cols > 1500:
            continue
        cell = list(range(rows * cols))
        start = [[c for c in range(cols)] for _ in range(rows)]  # first column of the cell each square is in
        for r in range(rows):
            my = (ys[r] + ys[r + 1]) / 2
            for c in range(1, cols):
                if not any(abs(x - xs[c]) <= 12 and a - 4 <= my <= b + 4 for x, a, b in v):
                    start[r][c] = start[r][c - 1]
                    cell[_root(cell, r * cols + c)] = _root(cell, r * cols + c - 1)
        for r in range(rows - 1):
            for c in range(cols):
                mx = (xs[c] + xs[c + 1]) / 2
                # a wide sentence above separate values is a row of its own, even with no line between them
                same = [k for k in range(cols) if start[r][k] == start[r][c]] == \
                       [k for k in range(cols) if start[r + 1][k] == start[r + 1][c]]
                if same and not any(abs(y - ys[r + 1]) <= 12 and a - 4 <= mx <= b + 4 for y, a, b in h):
                    cell[_root(cell, (r + 1) * cols + c)] = _root(cell, r * cols + c)
        found.append((ys, xs, [[_root(cell, r * cols + c) for c in range(cols)] for r in range(rows)]))
    return sorted(found, key=lambda t: t[0][0])


def _open_rows(grey: np.ndarray, ys: List[float], xs: List[float], cells: List[List[int]]
               ) -> Tuple[List[float], List[List[int]], Dict[int, Optional[Tuple[int, int, int, int]]]]:
    """A box that holds several rows without a line between them ("18.00", "18.15", "18.30" under each other, the values of
    each beside it): every printed row becomes a row of the table and every value goes into the column of the heading over
    it. Returns the new row edges, the cells, and where the new cells are printed (None: nothing there)."""
    same = [r for r in range(1, len(cells)) if cells[r] == cells[r - 1]]  # one printed row, not two
    ys, cells = [y for r, y in enumerate(ys) if r not in same], [row for r, row in enumerate(cells) if r not in same]
    rows, cols = len(cells), len(cells[0])
    place: Dict[int, Optional[Tuple[int, int, int, int]]] = {}
    new_ys, out, free = [ys[0]], [], 1 + max(i for row in cells for i in row)
    for r, row in enumerate(cells):
        names = _text_lines(grey, ys[r], ys[r + 1], xs[0], xs[1])
        tall = {i for k in (r - 1, r + 1) if 0 <= k < rows for i in cells[k]}  # they go on in the row above or below
        edge = {i: (xs[row.index(i)], xs[cols - row[::-1].index(i)]) for i in dict.fromkeys(row[1:]) if i not in tall}
        lines = {i: _text_lines(grey, ys[r], ys[r + 1], *e) for i, e in edge.items()}
        beside = [y for found in lines.values() for y, _ in found]
        gap = min((b[0] - a[0] for a, b in zip(names, names[1:])), default=0)
        # names of the same width ("18.00", "18.15") or a value beside every name: rows, and not the lines of a sentence
        short = names and max(w for _, w in names) <= min(1.12 * min(w for _, w in names), 4 * gap)
        listed = len(names) >= 3 and len(lines) >= 2 and all(len(found) == len(names) for found in lines.values()) \
            and all(w <= 0.6 * (edge[i][1] - edge[i][0]) for i, found in lines.items() for _, w in found)
        if not (short or listed) or row[0] in tall or row[0] == row[1] or not (beside or place) \
                or any(min(abs(y - n) for n, _ in names) > 0.3 * gap for y in beside):
            new_ys.append(ys[r + 1])
            out.append(row)
            continue
        edges = [ys[r]] + [(a[0] + b[0]) / 2 for a, b in zip(names, names[1:])] + [ys[r + 1]]
        for k in range(len(names)):
            y0, y1 = int(edges[k]) + (5 if not k else 0), int(edges[k + 1]) - (4 if k == len(names) - 1 else 0)
            line = list(row)
            for i in [i for i in dict.fromkeys(row) if i not in tall]:
                c0, c1 = row.index(i), cols - 1 - row[::-1].index(i)
                x0, x1 = int(xs[c0]), int(xs[c1 + 1]) + 1
                ink = (grey[y0:y1, x0:x1] < LIGHT).any(axis=0)
                for edge in (slice(0, 8), slice(-8, None)):  # the lines beside it are no text
                    ink[edge] &= (grey[y0:y1, x0:x1][:, edge] < LINE).mean(axis=0) < 0.8
                dark = np.nonzero(ink)[0]
                cut = np.nonzero(np.diff(dark) > max(6, 0.3 * gap))[0]
                words = [(x0 + int(a), x0 + int(b)) for a, b in zip(np.r_[dark[0], dark[cut + 1]], np.r_[dark[cut], dark[-1]])] if len(dark) else []
                for c in range(c0, c1 + 1):
                    here = [w for w in words if xs[c] <= sum(w) / 2 < xs[c + 1]]
                    line[c], free = free, free + 1
                    place[line[c]] = (y0, y1, max(here[0][0] - 1, 0), here[-1][1] + 2) if here else None
            new_ys.append(edges[k + 1])
            out.append(line)
    return new_ys, out, place


Cell = Tuple[int, int, np.ndarray, bool]


@functools.lru_cache(maxsize=None)
def _name(column: int) -> np.ndarray:
    """The picture of a column's name: C1, C2, C3, ..."""
    import pymupdf as fitz

    with fitz.open() as doc:
        page = doc.new_page(width=60, height=24)
        page.insert_text((6, 17), f"C{column + 1}", fontsize=10, fontname="hebo")
        pix = page.get_pixmap(dpi=200, colorspace=fitz.csGRAY)
    shown = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
    y, x = np.nonzero(shown < LIGHT)
    return shown[y.min():y.max() + 1, x.min():x.max() + 1]


def _close_up(cell: np.ndarray) -> np.ndarray:
    """A cell without its wide gaps: "> 630        and        \u2264 800" is one value, not three columns, and a unit printed
    far below its heading is no row of its own."""
    def without(blank: np.ndarray, most: int) -> List[int]:
        gap, keep = 0, []
        for n, empty in enumerate(blank):
            gap = gap + 1 if empty else 0
            if gap <= most:
                keep.append(n)
        return keep

    cell = cell[:, without(~(cell < LINE).any(axis=0), 26)]
    return cell[without(~(cell < LINE).any(axis=1), 12)]


class Redrawn:
    """A table drawn again: `rows` holds the cells of every row as (first column, last column, picture of the content, filled)."""

    def __init__(self, rows: List[List[Cell]], width: List[int]):
        self.rows, self.width = rows, width

    def once(self, only: Optional[List[int]] = None) -> List[List[Cell]]:
        """The rows (or those with these numbers) with every cell only where it stands first and a dash in its other places.
        A heading repeated over many columns makes the reader lose count and go on repeating it."""
        seen, out = set(), []
        for line in self.rows if only is None else [self.rows[n] for n in only]:
            out.append([])
            for a, b, p, full in line:
                out[-1].append((a, b, _DASH, False) if full and id(p) in seen else (a, b, p, full))
                seen.add(id(p))
        return out

    def picture(self, only: Optional[List[int]] = None) -> np.ndarray:
        """These rows under a first row that gives every column a name of its own."""
        names = [(c, c, _name(c), True) for c in range(len(self.width))]
        shown = [names] + self.once(only)
        left = np.r_[0, np.cumsum([max(w, name[2].shape[1] + 16) for w, name in zip(self.width, names)])] + 10
        height = [max(p.shape[0] for _, _, p, _ in line) + 16 for line in shown]
        top = np.r_[0, np.cumsum(height)] + 10
        out = np.full((int(top[-1]) + 12, int(left[-1]) + 12), 255, np.uint8)
        for n, line in enumerate(shown):
            out[top[n]:top[n] + 2, left[0]:left[-1]] = 0
            for a, b, p, _ in line:
                space = int(left[b + 1] - left[a])
                x = int(left[a]) + max(6, (space - p.shape[1]) // 2)
                y = int(top[n]) + (height[n] - p.shape[0]) // 2 + 1
                out[y:y + p.shape[0], x:x + p.shape[1]] = np.minimum(out[y:y + p.shape[0], x:x + p.shape[1]], p)
                out[top[n]:top[n + 1], left[a]:left[a] + 2] = 0
            out[top[n]:top[n + 1], left[-1]:left[-1] + 2] = 0
        out[top[-1]:top[-1] + 2, left[0]:left[-1] + 2] = 0
        return out


def _redraw(grey: np.ndarray, ys: List[float], xs: List[float], cells: List[List[int]]) -> Optional[Redrawn]:
    """The same table without merged rows; None when no cell covers several rows of values."""
    ys, cells, place = _open_rows(grey, ys, xs, cells)
    rows, cols = len(cells), len(cells[0])
    box: Dict[int, List[int]] = {}
    for r in range(rows):
        for c in range(cols):
            b = box.setdefault(cells[r][c], [r, r, c, c])
            b[0], b[1], b[2], b[3] = min(b[0], r), max(b[1], r), min(b[2], c), max(b[3], c)
    keep = [r for r in range(rows) if len(set(cells[r])) > 1]  # a cell over the whole width is a note, not a row
    if len(keep) < 2:
        return None
    merged = any(b[1] > b[0] and b[3] - b[2] + 1 < cols for b in box.values())

    def content(i: int) -> np.ndarray:
        if place.get(i, 0) is None:
            return _DASH
        r0, r1, c0, c1 = box[i]
        y0, y1, x0, x1 = place.get(i) or (int(ys[r0]) + 5, int(ys[r1 + 1]) - 4, int(xs[c0]) + 5, int(xs[c1 + 1]) - 4)
        part = grey[y0:y1, x0:x1]
        ink = part < (LIGHT if i in place else DARK)
        if not ink.any():
            return _DASH
        y, x = np.nonzero(ink.any(axis=1))[0], np.nonzero(ink.any(axis=0))[0]
        return _close_up(part[max(0, y[0] - 2):y[-1] + 3, max(0, x[0] - 2):x[-1] + 3])

    def blank_at(i: int, c: int) -> bool:
        """Two values in one wide cell with a clear gap where the heading above has its column line."""
        r0, r1, c0, c1 = box[i]
        rows_ = slice(int(ys[r0]) + 5, int(ys[r1 + 1]) - 4)
        ink = (grey[rows_, int(xs[c0]) + 5:int(xs[c1 + 1]) - 4] < DARK).any(axis=0)
        at = int(xs[c]) - int(xs[c0]) - 5
        return not ink[max(0, at - 12):at + 12].any() and ink[:at].any() and ink[at:].any()

    for i in [i for i, b in box.items() if b[3] > b[2]]:  # give each value its own column
        r0, r1, c0, c1 = box[i]
        cuts = [c for c in range(c0 + 1, c1 + 1) if blank_at(i, c)]
        for a, b in zip([c0] + cuts, cuts + [c1 + 1]):
            if cuts:
                new = max(box) + 1
                box[new] = [r0, r1, a, b - 1]
                for r in range(r0, r1 + 1):
                    cells[r][a:b] = [new] * (b - a)

    pic = {i: content(i) for i in {i for r in keep for i in cells[r]}}
    empty = {i for i, picture in pic.items() if picture is _DASH}
    if not merged and not any(empty & set(cells[r]) and len(set(cells[r]) - empty) > 1 for r in keep):
        return None  # a plain table: the first reading is fine
    if any(_runs(p < LINE, 70) or _runs((p < LINE).T, 45) for p in pic.values()):
        return None  # a line inside a cell: the grid was not understood, leave this table alone
    width = [max(int(xs[c + 1] - xs[c]), 40) for c in range(cols)]
    drawn = list(width)  # only the first column of a wide cell has to hold its words
    plan = []
    for r in keep:
        line, c = [], 0
        while c < cols:
            i, last = cells[r][c], c
            while last + 1 < cols and cells[r][last + 1] == i:
                last += 1
            wide = pic[i].shape[1] + 16
            if last > c and all(wide <= MAX_WIDEN * width[k] for k in range(c, last + 1)):
                drawn[c] = max(drawn[c], wide)
                for k in range(c, last + 1):
                    width[k] = max(width[k], wide)
                    line.append((i, k, k))
            else:
                line.append((i, c, last))
            c = last + 1
        plan.append(line)
    if sum(max(pic[i].shape[0] for i, _, _ in line) + 16 for line in plan) + 10 > 2.5 * (ys[-1] - ys[0]) \
            or sum(width) + 10 > 2.5 * (xs[-1] - xs[0]):
        return None  # boxes of a drawing, not a table

    def filled(i: int) -> bool:
        """Something is printed in the cell, and it is not just a dash."""
        inked = np.nonzero((pic[i] < LIGHT).any(axis=1))[0]
        return i not in empty and inked[-1] - inked[0] >= 6

    return Redrawn([[(a, b, pic[i], filled(i)) for i, a, b in line] for line in plan], drawn)


def merged_tables(grey: np.ndarray) -> List[Tuple[float, float, Redrawn]]:
    """The tables with merged or empty cells: where each stands on the page (top and bottom, 0 to 1), and drawn again."""
    drawn = [(t[0][0] / len(grey), t[0][-1] / len(grey), _redraw(grey, *t)) for t in _tables(grey < LINE)]
    return [d for d in drawn if d[2] is not None]


def _numbers(text: str) -> List[str]:
    text = re.sub(r"\\[,; ]", " ", text)
    text = re.sub(r"[_^]\{?[^\s|{}]*\}?|[A-Za-z)][\dA-Za-z()]*\d", " ", text)  # CH_2F_2, R32: names, not values
    text = re.sub(r"(?<=\d)[ \u00a0,](?=\d{3}(?!\d))", "", text)
    return [n.replace(".", ",") for n in re.findall(r"\d+(?:[.,]\d+)?", text)]


def _words(text: str) -> set:
    return set(re.findall(r"[a-z]{3,}|\d+", re.sub(r"\\[a-z]+", " ", text.lower())))


def _blocks(lines: List[str]) -> List[Tuple[int, int]]:
    out, start = [], None
    for n, line in enumerate(lines + [""]):
        if line.lstrip().startswith("|"):
            start = n if start is None else start
        elif start is not None:
            out.append((start, n))
            start = None
    return out


_NOTHING = re.compile(r"[\s\u2014\u2013\u2212_.-]*")


def _fit(said: List[str], line: List[Cell]) -> Optional[List[str]]:
    """The cells of one row as they were read, each put into the columns where the picture has it; None when they do not fit."""
    if [not _NOTHING.fullmatch(c) for c in said] == [full for a, b, _, full in line for _ in range(a, b + 1)]:
        return said
    values, count = [c for c in said if not _NOTHING.fullmatch(c)], sum(full for _, _, _, full in line)
    if len(values) != count:
        values = [text for text, _ in groupby(values)]  # a wide cell was written into each of its columns
    if len(values) != count:
        return None
    return [cell for a, b, _, full in line for cell in [values.pop(0) if full else "\u2014"] * (b - a + 1)]


def _beside(found: List[List[str]], printed: List[List[Cell]]) -> List[Optional[List[str]]]:
    """The rows of a reading beside the rows of the picture, None where one does not fit. The reader writes the lines of a
    high cell as rows of their own ("Working voltage", then "V"); they are put together again."""
    def together(rows: List[List[str]]) -> List[str]:
        return [" ".join(c for c in cell if not _NOTHING.fullmatch(c)) or cell[0] for cell in zip(*rows)]

    def filled(row: List[str]) -> int:
        return sum(not _NOTHING.fullmatch(c) for c in row)

    spare = len(found) - len(printed)
    best: Dict[int, Tuple[float, List[Optional[List[str]]]]] = {0: (0.0, [])}  # rows of the reading used up: cost, result
    for n, line in enumerate(printed):
        lines_printed = 1 + max(p.shape[0] for _, _, p, _ in line) // 26
        options: Dict[int, Tuple[float, List[Optional[List[str]]]]] = {}
        for used, (cost, done) in best.items():
            for k in range(1, min(4 if len(printed) > 1 else 20, lines_printed, 1 + spare - (used - n)) + 1):
                rows = found[used:used + k]
                if len({len(row) for row in rows}) != 1:
                    continue
                row = together(rows) if k > 1 else rows[0]
                said = _fit(row, line)
                price = cost + (20 if said is None else (said != row) + 0.5 * (filled(rows[0]) < max(map(filled, rows))))
                if used + k not in options or price < options[used + k][0]:
                    options[used + k] = (price, done + [said])
        best = options
    return best[len(found)][1] if len(found) in best else [None] * len(printed)


_MARKED = re.compile(r"([<>\u2264\u2265]?\s*\d[\d ,.]*?)\s*(?:\^\{?)?((?<=[\d\s^{])[a-z](?:, ?[a-z])*)\}?")

Texts = Dict[int, Tuple[str, np.ndarray]]  # what stands in a cell and its picture, by the picture's id


def _extent(p: np.ndarray, axis: int) -> int:
    at = (p < DARK).any(axis=axis).nonzero()[0]
    return int(at[-1] - at[0] + 1) if len(at) else 0


def _digit_height(texts: Texts) -> float:
    """How high a digit is printed in this table; 0 when it holds too few plain numbers to tell."""
    high = []
    for text, p in texts.values():
        marked = _MARKED.fullmatch(text)
        if re.fullmatch(r"\d+", marked.group(1).strip() if marked else text):
            high.append(_extent(p, 1))
    return float(np.median([h for h in high if h <= 1.3 * sorted(high)[1]])) if len(high) >= 4 else 0.0


def _printed_marks(texts: Texts, digit: float) -> None:
    """Takes away footnote marks that are not printed: where many numbers have a "c" behind them, the reader writes one
    behind every number. A mark takes room beside its number, or a line of its own below it."""
    import pymupdf as fitz

    def size(text: str) -> float:
        return fitz.get_text_length(re.sub("[\u2264\u2265]", "<", text), "helv", 1)

    for i, (text, p) in texts.items():
        marked = _MARKED.fullmatch(text)
        if marked and _extent(p, 1) < 1.6 * digit:
            number, printed = marked.group(1).strip(), _extent(p, 0) * 0.72 / digit  # Helvetica: a digit is 0.72 of the size
            if printed < size(number) + 0.3 * size(marked.group(2)):  # half of what the small mark would need
                texts[i] = (number, p)


def _over(said: List[str], a: int, b: int) -> str:
    """The words of the cell over the columns `a` to `b`: the same in each of them, or one part in each ("kWh", "l/min")."""
    return said[a] if len(set(said[a:b + 1])) == 1 else " ".join(said[a:b + 1])


def _printed_lines(p: np.ndarray) -> List[Tuple[int, int]]:
    """The lines of text in the picture of a cell: (first row of pixels, last one)."""
    lines = [list(ys) for inked, ys in groupby(range(len(p)), key=lambda y: bool((p[y] < DARK).any())) if inked]
    return [(ys[0], ys[-1]) for ys in lines if len(ys) >= 5]


def _misread(texts: Texts) -> set:
    """The cells in which much more or much less is printed than was read: the reader leaves out a line of a high cell, or
    writes it into the row above or below. The printed width of the words tells, measured by the other cells."""
    import pymupdf as fitz

    def inked(line: np.ndarray) -> float:
        """The width of a line of text; the words of "> 50   and   \u2264 150" are printed far apart."""
        x = (line < DARK).any(axis=0).nonzero()[0]
        return float(np.minimum(np.diff(x), 0.4 * len(line)).sum()) + 1

    share: Dict[int, float] = {}
    odd = set()
    for i, (text, p) in texts.items():
        lines = _printed_lines(p)
        n = len(lines)  # "200 175 150" where four lines are printed
        if n > 2 and not _values(text, n) and (_values(text, n - 1) or _values(text, n + 1)):
            odd.add(i)
        printed = sum(inked(p[a:b + 1]) for a, b in lines)
        said = fitz.get_text_length(_shown(text), "helv", 1)
        if printed and (said >= 3 or printed >= 3 * max(b - a + 1 for a, b in lines)):
            share[i] = printed / max(said, 0.3)
    usual = float(np.median(list(share.values()))) if len(share) >= 3 else 0.0
    return odd | {i for i, s in share.items() if usual and not 0.72 <= s / usual <= 1.28}


def _read_cells(table: Redrawn, read: Callable[[np.ndarray], str]) -> Optional[Tuple[Texts, List[List[str]]]]:
    """The words of every cell and the rows as they were read. Where a value, an empty cell or a whole row was left out or
    written twice, these rows are read once more in small portions. None when some rows still do not fit the picture."""
    count = len(table.rows)
    fits: List[Optional[List[str]]] = [None] * count
    texts: Texts = {}

    def look(shown: List[int]) -> List[Tuple[int, Optional[List[str]], Texts]]:
        found = [[c.replace("**", "").strip() for c in re.sub(r"^\||\|$", "", ln.strip()).split("|")]
                 for ln in read(table.picture(shown)).split("\n")
                 if ln.lstrip().startswith("|") and not re.fullmatch(r"[\s|:-]*--[\s|:-]*", ln)]
        if found and all(re.fullmatch(r"\W*C ?\d+\W*", c) for c in found[0]):
            found = found[1:]  # without the names of the columns
        drawn = table.once(shown)
        return [(r, said, {id(p): (_over(said, a, b), p) for a, b, p, full in line if full} if said else {})
                for r, line, said in zip(shown, drawn, _beside(found, drawn))]

    for n, (size, most) in enumerate(((count, count), (8, 40), (3, 12), (1, 6))):
        wrong = [r for r in range(count) if fits[r] is None]
        if n and count <= size and len(wrong) == count:
            continue  # the same picture once more
        for shown in (wrong[k:k + size] for k in range(0, len(wrong) if len(wrong) <= most else 0, size)):
            for r, said, cells in look(shown):
                fits[r] = said
                texts.update(cells)
        if n and wrong and fits.count(None) == len(wrong):
            break  # smaller portions do not help: a drawing made of boxes, or rows without lines between them
    if not all(fits):
        return None
    odd = _misread(texts)
    wrong = [r for r, line in enumerate(table.once()) if any(id(p) in odd for _, _, p, full in line if full)]
    for r in wrong if len(wrong) <= 8 else []:  # a row by itself cannot lose a line to its neighbours
        [(_, said, cells)] = look([r])
        if said and len(_misread({**texts, **cells}) & set(cells)) < len(odd & set(cells)):
            fits[r] = said
            texts.update(cells)
    return None if len(_misread(texts)) > 0.1 * len(texts) else (texts, [f for f in fits if f])


def _checked(table: Redrawn, read: Callable[[np.ndarray], str]) -> Optional[List[str]]:
    """The lines of a table as they are read from its picture, None when no reading fits it."""
    cells = _read_cells(table, read)
    if cells is None:
        return None
    texts, rows = cells
    digit = _digit_height(texts)
    if digit:
        _printed_marks(texts, digit)
        half = [p for text, p in texts.values() if re.fullmatch(r"\d+", text) and _extent(p, 1) >= 1.6 * digit]
        if 0 < len(half) <= 80:  # a number with something below it that was not read: these cells by themselves
            half += [_DASH] * (-len(half) % 8)
            grid = [[(c, c, p, p is not _DASH) for c, p in enumerate(half[k:k + 8])] for k in range(0, len(half), 8)]
            again = _read_cells(Redrawn(grid, [max(p.shape[1] for p in half) + 40] * 8), read)
            for i, (text, p) in (again[0] if again else {}).items():
                marked = _MARKED.fullmatch(text)
                texts[i] = (text, p) if marked and marked.group(1).strip() == texts[i][0] else texts[i]
    lines = []
    for line, said in zip(table.rows, rows):
        words = [texts[id(p)][0] if full and len(set(said[a:b + 1])) == 1 else said[c] or "\u2014"
                 for a, b, p, full in line for c in range(a, b + 1)]
        lines.append("| " + " | ".join(words) + " |")
    return lines[:1] + ["|" + "---|" * len(table.width)] + lines[1:]


def _printed_words(text: str) -> set:
    """Words, values and codes in a form in which two readers agree: "H03Z1Z1-F" is also read as "H03ZIZI-F"."""
    text = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}(?!\d))", "", re.sub(r"\\[A-Za-z]+|\\[ ,]|[_^{}*]", " ", text))
    return {re.sub("[il]", "1", w.casefold()) for w in re.findall(r"\w*\d[\w-]*\w|\d|[A-Za-z]{4,}", text)}


def _listed(table: Redrawn, new: List[str]) -> bool:
    """Whether a row holds values under each other in two or more columns: rows without a line between them. The first
    reading keeps them apart ("basic insulation only | 800 | 1 000"), the redrawn table has them all in one cell."""
    for line, row in zip(table.rows, new[:1] + new[2:]):
        said = [c.strip() for c in row.strip()[1:-1].split("|")]
        counts = [len(_printed_lines(p)) for a, _, p, full in line if a and full]
        texts = [said[a] for a, _, _, full in line if a and full]
        if sum(n > 1 and bool(_values(text, n)) for n, text in zip(counts, texts)) >= 2:
            return True
    return False


def replace_merged_tables(text: str, grey: np.ndarray, read: Callable[[np.ndarray], str],
                          left_out: Optional[List[Tuple[float, float, str]]] = None,
                          printed: Callable[[float, float], str] = lambda top, bottom: "") -> str:
    """`text` with its merged-cell tables read again from the redrawn picture. A new reading is taken only when it
    fills exactly the cells that are filled in the picture and still has the words of the first reading that the second
    reader sees there too (`printed`: its words between two heights of the page), so that nothing gets lost and nothing is
    made up. A table that `text` does not have at all is added to `left_out`: (top, bottom, table), without the table when
    no reading fits it."""
    left_out = [] if left_out is None else left_out
    if "|" not in text:
        return text
    done: List[str] = []  # the tables that were read again
    tables = merged_tables(grey)
    for top, bottom, redrawn in tables:
        lines = text.split("\n")
        new = _checked(redrawn, read)
        if new is None:
            print("ingest: a table with merged cells was kept as first read (the second reading does not fit it)")
            left_out.append((top, bottom, ""))
            continue
        words = _words("\n".join(new))
        best = max((s for s in _blocks(lines) if "\n".join(lines[s[0]:s[1]]) not in done),
                   key=lambda s: len(words & _words("\n".join(lines[s[0]:s[1]]))), default=None)
        if best is None:
            left_out.append((top, bottom, "\n".join(new)))
            continue
        old = lines[best[0]:best[1]]
        single = [ln for ln in old if len([c for c in ln.strip(" |").split("|") if c.strip()]) == 1]
        notes = [ln for ln in single if len(re.findall(r"[A-Za-z]{2,}", ln)) >= 6]
        table = [ln for ln in old if ln not in notes]
        if len(words & _words("\n".join(table))) < 0.6 * len(_words("\n".join(table))):
            left_out.append((top, bottom, "\n".join(new)))  # another table, or a drawing made of boxes
            continue
        extra = [ln.strip(" |") for ln in single if len(re.findall(r"[A-Za-z]{2,}", ln)) >= 2 and not _words(ln) <= words]
        new = _whole_cells(new, table)
        had, there = _printed_words("\n".join(table)), printed(top, bottom)
        now = _printed_words("\n".join(new + extra))
        if _listed(redrawn, new) and not {w for w in now - had if re.search(r"\d", w)}:
            continue  # the first reading has all these values, and each in a row of its own
        lost = (had & _printed_words(there) if there else had) - now
        beside = sum(a < bottom and top < b for a, b, _ in tables) > 1  # the first reading may have several tables in one
        if len(lost) > 1 and not beside:
            print(f"ingest: a table with merged cells was kept as first read (the second reading has lost {sorted(lost)[:6]})")
            continue
        done.append("\n".join(new))
        text = "\n".join(lines[:best[0]] + new + ([""] + extra if extra else []) + lines[best[1]:])
    return text


def _whole_cells(new: List[str], old: List[str]) -> List[str]:
    """`new` with the end of a cell that only the first reading has ("2 \u00d7 m1" was "2 \u00d7 m1 (non-fixed appliance)")."""
    known = {c.strip() for ln in old for c in ln.strip().strip("|").split("|")}

    def whole(cell: str) -> str:
        said = cell.strip()
        longer = [k for k in known if len(said) >= 8 and k.startswith(said) and re.match(r"\W+[A-Za-z]{3}", k[len(said):])]
        return cell.replace(said, longer[0]) if len(longer) == 1 and said not in known else cell

    return ["|".join(map(whole, ln.split("|"))) for ln in new]


# ---- headings of several rows -------------------------------------------------------------------------------
# "Working voltage | Creepage distance", "V | mm", "1 | 2 | 3", "I | II | IIIa/IIIb | I | II | IIIa/IIIb" above rows
# of eight values: read line by line, nothing says which value belongs to pollution degree 2, material group I.
# The ruled lines do. The words stay those of the page reader; the picture only says which columns they stand over.

_RANGE_FROM = re.compile(r"^(?:>|\u2265|\\geq?|\\ge)\s*[\d\s.,]+$")
_RANGE_TO = re.compile(r"^(?:<|\u2264|\\leq?|\\le)\s*[\d\s.,]+")
_NOTE_ROW = re.compile(r"^(?:\*\*)?(?:NOTE\b|[a-z]\)?(?:\*\*)?\s+[A-Z\d])")


def _text_lines(grey: np.ndarray, y0: float, y1: float, x0: float, x1: float) -> List[Tuple[float, int]]:
    """(height on the page, width) of every line of text printed in a cell."""
    ink = grey[int(y0) + 5:int(y1) - 4, int(x0) + 5:int(x1) - 4] < DARK
    rows = np.nonzero(ink.any(axis=1))[0]
    if not len(rows):
        return []
    cut = np.nonzero(np.diff(rows) > 3)[0]
    runs = [[int(a), int(b)] for a, b in zip(np.r_[rows[0], rows[cut + 1]], np.r_[rows[cut], rows[-1]])]
    lines: List[List[int]] = []
    for a, b in runs:  # the dot of an i or a raised letter is part of the line beside it
        if lines and (b - a < 8 or lines[-1][1] - lines[-1][0] < 8) and a - lines[-1][1] < 10:
            lines[-1][1] = b
        else:
            lines.append([a, b])
    out = []
    for a, b in lines:
        inked = ink[a:b + 1].any(axis=0)
        if b - a < 8 and inked.mean() > 0.9:
            continue  # the edge of a thick table line
        across = np.nonzero(inked)[0]
        out.append((int(y0) + 5 + (a + b) / 2, int(across[-1] - across[0] + 1)))
    return out


def _shown(text: str) -> str:
    """The characters a reader sees: no markup."""
    text = re.sub(r"\\(?:leq?|geq?|times|mu|pm|circ)\b", "x", text)
    return re.sub(r"\s+", " ", re.sub(r"\\[a-z]+|[*_^{}$\\]", "", text)).strip()


def _place_heading(levels: List[List[Tuple[int, int]]], order: Dict[int, tuple], rows: List[List[str]],
                   missing: Callable[[int], Optional[int]]) -> Optional[Tuple[float, int, Dict[int, str]]]:
    """Which printed heading cell the words of the first `rows` stand in: (error, rows used, text of each cell).
    `levels`: the lines of text of the heading from top to bottom, each as [(cell, width)]. One row of the reader
    takes one or more of these lines; the widths tell which of the possible ways is the right one.
    `missing`: how far the rows that remain are from what is printed below the heading, None when they cannot be it."""
    total = sum(w for level in levels for _, w in level)
    found: List[Tuple[float, int, Dict[int, str]]] = []

    def go(i: int, j: int, taken: List[Tuple[int, str, int]]) -> None:
        if i == len(levels):
            if missing(j) is not None:
                size = total / max(sum(len(_shown(t)) for _, t, _ in taken), 1)
                place: Dict[int, str] = {}
                for cell, said, _ in taken:
                    place[cell] = f"{place[cell]} {said}" if cell in place else said
                found.append((sum(abs(w - size * len(_shown(t))) for _, t, w in taken) / total, j, place))
            return
        full = [c for c in rows[j] if c] if j < len(rows) else []
        once = [c for n, c in enumerate(full) if not n or c != full[n - 1]]  # a wide cell written over each column
        width: Dict[int, int] = {}
        for k in range(i, len(levels) if full else i):
            for cell, w in levels[k]:
                width[cell] = width.get(cell, 0) + w
            if len(width) > len(full):
                break
            for said in ([full] if len(once) == len(full) else [full, once]):
                if len(width) == len(said):
                    go(k + 1, j + 1, taken + [(c, t, width[c]) for c, t in zip(sorted(width, key=lambda n: order[n]), said)])

    go(0, 0, [])
    best = min(found, key=lambda f: (int(f[0] / 0.08), missing(f[1]), f[0]), default=None)
    while best:  # "K | h" under the names of the columns still belongs to them
        units = [f for f in found if f[1] == best[1] + 1 and f[0] <= 0.35] if _units(rows[best[1]]) else []
        if not units:
            break
        best = min(units)
    return best


def _units(row: List[str]) -> bool:
    """"V | mm" or " | K"; a word in the first cell alone is the title of the rows below it."""
    return (len(row) == 1 or any(row[1:])) and not re.search(r"\d", "".join(row)) and max(len(_shown(c)) for c in row) <= 8


def _levels(found: List[Tuple[float, int, int]]) -> List[List[Tuple[int, int]]]:
    """Lines of text (height, cell, width) that stand beside each other, from top to bottom."""
    out: List[List[Tuple[int, int]]] = []
    last = -99.0
    for y, cell, width in sorted(found):
        if y - last > 9:
            out.append([])
            last = y
        out[-1].append((cell, width))
    return out


def _straighten(rows: List[List[str]], grey: np.ndarray, ys: List[float], xs: List[float], cells: List[List[int]]
                ) -> Optional[Tuple[float, List[List[str]]]]:
    """(error, rows) of a table with its heading in one row and as many cells in every row as the ruled lines show."""
    same = [r for r in range(1, len(cells)) if cells[r] == cells[r - 1]]
    ys, cells = [y for r, y in enumerate(ys) if r not in same], [row for r, row in enumerate(cells) if r not in same]
    keep, cols = [r for r in range(len(cells)) if len(set(cells[r])) > 1], len(cells[0])
    if len(keep) < 2 or not (grey[int(ys[keep[0]]) - 4:int(ys[keep[0]]) + 5, int(xs[0]):int(xs[-1])] < LINE).mean(axis=1).max() > 0.8:
        return None  # no line above its first row: it goes on from the page before
    box: Dict[int, List[int]] = {}
    for r in range(len(cells)):
        for c in range(cols):
            b = box.setdefault(cells[r][c], [r, r, c, c])
            b[0], b[1], b[2], b[3] = min(b[0], r), max(b[1], r), min(b[2], c), max(b[3], c)
    printed = {i: _text_lines(grey, ys[b[0]], ys[b[1] + 1], xs[b[2]], xs[b[3] + 1]) for i, b in box.items()}
    count, first = len(rows), keep[0]

    def below(start: int) -> int:
        """The first row under the heading: not joined with the row above, and something stands in its first cell."""
        while start < len(cells) and (any(a == b for a, b in zip(cells[start], cells[start - 1])) or not printed[cells[start][0]]):
            start += 1
        return start

    def heading(start: int) -> Optional[Tuple[float, int, List[str]]]:
        """(error, rows of the reader used, the words over each column) for a heading of the rows first..start - 1."""
        body = [r for r in keep if r >= start]
        if not body:
            return None
        most = len(_levels([(y, i, w) for i in {i for r in body for i in cells[r]} for y, w in printed[i]]))
        least = len({cells[r][0] for r in body})

        def missing(used: int) -> Optional[int]:
            left = count - used
            return min(abs(left - len(body)), abs(left - most)) if least <= left <= most else None

        top = list(dict.fromkeys(i for r in range(first, start) for i in cells[r]))
        order = {i: (box[i][2], box[i][0]) for i in top}
        ways = [_levels([(y, i, w) for i in top for y, w in printed[i]])]
        tall = [i for i in top if box[i][1] > box[i][0]]
        if tall:  # words in the middle of a tall cell are often read together with the first line beside them
            low = sorted((y, i, w) for i in top if i not in tall for y, w in printed[i])
            at = [y for n, (y, _, _) in enumerate(low) if not n or y - low[n - 1][0] > 9]
            moved = []
            for i in tall:
                here = [y for y in at if y > ys[box[i][0]]]
                moved += [(here[n] if n < len(here) else 9000 + 30 * n, i, w) for n, (_, w) in enumerate(printed[i])]
            ways.append(_levels(low + moved))
        placed = [w for w in (_place_heading(way, order, rows[:8], missing) for way in ways if len(way) <= 9) if w]
        over = [list(dict.fromkeys(cells[r][c] for r in range(first, start))) for c in range(cols)]
        if placed and min(w[0] for w in placed) <= 0.35:
            off, used, said = min(placed, key=lambda w: w[0])
            return off, used, [" \u2013 ".join(dict.fromkeys(said[i] for i in ids if said.get(i))) for ids in over]
        # every line of the heading was read in its column, with the name of the first column again or nothing before it
        used = next((n for n, row in enumerate(rows) if row[0] not in ("", rows[0][0])), count)
        if 1 < used < 7 and missing(used) is not None and all(len(row) == cols for row in rows[:used]):
            names = [""] * cols
            for row in rows[:used]:
                for c, said in enumerate(row):
                    if said and said not in names[c].split(" \u2013 "):
                        names[c] += (" " if _units([said]) else " \u2013 ") * bool(names[c]) + said
            return 0.3, used, names
        return None

    start = below(first + 1)
    head = heading(start)
    if start < len(cells) and any(len({i for i, up in zip(cells[start], cells[start - 1]) if up == wide}) > 1
                                  for wide in set(cells[start - 1])):  # its wide cells are divided one row further down
        deeper = heading(below(start + 1))
        if deeper and not re.search(r"\d", "".join(rows[deeper[1] - 1])):
            start, head = below(start + 1), deeper
    if not head:
        return None
    off, used, names = head
    body, out = [r for r in keep if r >= start], [names]
    exact = count - used == len(body)  # row for row what the lines show
    for n, row in enumerate(rows[used:]):
        row = list(row)
        while len(row) > cols and _RANGE_FROM.match(_shown(row[0]).replace("x", "\u2265")) and _RANGE_TO.match(_shown(row[1]).replace("x", "\u2264")):
            row[:2] = [f"{row[0]} and {row[1]}"]  # "> 630 and \u2264 800" was read as two cells
        if len(row) < cols and not any(row[1:]):
            row += [""] * (cols - len(row))
        elif len(row) < cols and exact:  # an empty cell was left out
            filled, words = [i for i in dict.fromkeys(cells[body[n]]) if printed[i]], [c for c in row if c]
            if len(filled) == len(words):
                row = [dict(zip(filled, words)).get(i, "") for i in cells[body[n]]]
        if len(row) != cols:
            return None
        out.append(row)
    if exact:  # a cell over several rows is written on each of them
        for i in {i for r in body for i in cells[r] if box[i][1] > box[i][0] and box[i][0] >= start}:
            at = [n for n, r in enumerate(body, start=1) if i in cells[r]]
            words = " ".join(dict.fromkeys(out[n][box[i][2]] for n in at if out[n][box[i][2]]))
            for n in at:
                for c in range(box[i][2], box[i][3] + 1):
                    out[n][c] = words
    return off, out


_ONE_VALUE = re.compile(r"(?:[\u2264\u2265<>\u00b1+\u2212\u2013-]\s?)?(?:0|[1-9]\d*)(?:[ \u00a0]\d{3})*(?:[.,]\d+)?"
                        r"(?: to (?:0|[1-9]\d*)(?:[ \u00a0]\d{3})*(?:[.,]\d+)?)?(?: [a-d])?")


def _values(cell: str, count: int) -> List[str]:
    """`cell` cut into exactly `count` values or ranges; [] when there is no way, or more than one."""
    words = cell.split()
    ways: List[List[str]] = []

    def go(at: int, taken: List[str]) -> None:
        if at == len(words) and len(taken) == count:
            ways.append(taken)
        for end in range(at + 1, len(words) + 1) if len(taken) < count else ():
            if _ONE_VALUE.fullmatch(" ".join(words[at:end])):
                go(end, taken + [" ".join(words[at:end])])

    if len(words) <= 20:
        go(0, [])
    return ways[0] if len(ways) == 1 else []


def split_stacked_rows(text: str) -> str:
    """"30 to 230 230 to 1 000 | 30 37" is two printed lines read as one row: each range gets a row with its own limit."""
    lines: List[str] = []
    for line in text.split("\n"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.lstrip().startswith("|") else []
        count = max((c.split().count("to") for c in cells if re.fullmatch(r"[\d\s.,to]+", c)), default=0)
        parts = [_values(c, count) for c in cells] if count > 1 else []
        if sum(map(bool, parts)) > 1:
            lines += ["|" + "|".join(p[n] if p else c for p, c in zip(parts, cells)) + "|" for n in range(count)]
        else:
            lines.append(line)
    return "\n".join(lines)


def join_broken_rows(text: str) -> str:
    """A cell written over several lines ("| 7.12.8 | **Denmark**", "The pressure shall be ... |") in one row again."""
    lines, out, n = text.split("\n"), [], 0
    wide = 0  # cells in the heading of the table
    while n < len(lines):
        row, end = lines[n].strip(), n
        if row.startswith("|") and not row.endswith("|"):
            end = next((k for k in range(n + 1, min(n + 40, len(lines))) if lines[k].strip().endswith("|")), n)
            part = [ln.strip() for ln in lines[n:end + 1]]
            joined = " ".join(p for p in part if p)
            if any(p.startswith("|") for p in part[1:]) or joined.count("|") != wide:
                end = n
        out.append(joined if end > n else lines[n])
        if row.startswith("|") and row.endswith("|"):
            wide = row.count("|")
        n = end + 1
    return "\n".join(out)


def _printed_columns(rows: List[List[str]], grey: np.ndarray, ys: List[float], xs: List[float], cells: List[List[int]]
                     ) -> Tuple[float, List[Optional[Dict[int, int]]]]:
    """For every row of the reader, {column: width} of what is printed on its lines of the page; None where that is
    not clear. The rows are laid over the printed lines so that filled cells and lengths of text fit best."""
    box: Dict[int, List[int]] = {}
    for r, row in enumerate(cells):
        for c, i in enumerate(row):
            b = box.setdefault(i, [r, r, c, c])
            b[0], b[1], b[2], b[3] = min(b[0], r), max(b[1], r), min(b[2], c), max(b[3], c)
    printed = {i: _text_lines(grey, ys[b[0]], ys[b[1] + 1], xs[b[2]], xs[b[3] + 1]) for i, b in box.items()}
    lines: List[Tuple[int, Dict[int, int]]] = []  # (ruled row, width of the text in each of its cells)
    for r, row in enumerate(cells):
        if len(set(row)) > 1:
            here = [(y, i, w) for i in dict.fromkeys(row) for y, w in printed[i] if ys[r] <= y < ys[r + 1]]
            lines += [(r, dict(level)) for level in _levels(here)]
    shown = [[len(_shown(c)) if not _NOTHING.fullmatch(c) else 0 for c in row] for row in rows]
    if not lines or not any(map(any, shown)):
        return 9.0, [None] * len(rows)
    size = min(16.0, max(5.0, sum(w for _, d in lines for w in d.values()) / sum(map(sum, shown))))

    def off(said: List[int], ink: Dict[int, int], r: int) -> float:
        error = 0.0
        for i in dict.fromkeys(cells[r]):
            if box[i][1] == box[i][0]:  # a cell over several rows may be written on any of them
                length, width = size * max(said[box[i][2]:box[i][3] + 1]), ink.get(i, 0)
                if (length > 0) != (width > 0):
                    error += 1
                elif width:
                    error += 0.3 * abs(length - width) / max(length, width)
        return error

    best: Dict[Tuple[int, int], Tuple[float, Optional[Tuple[int, int]]]] = {(0, 0): (0.0, None)}

    def offer(state: Tuple[int, int], error: float, come_from: Tuple[int, int]) -> None:
        if state not in best or error < best[state][0]:
            best[state] = (error, come_from)

    for n in range(len(lines) + 1):
        for j in range(len(rows) + 1):
            if (n, j) not in best:
                continue
            error = best[n, j][0]
            if n < len(lines):
                offer((n + 1, j), error + 0.9 * len(lines[n][1]), (n, j))
            if j < len(rows):
                offer((n, j + 1), error + 0.9 * sum(map(bool, shown[j])), (n, j))
                ink: Dict[int, int] = {}
                for k in range(n, min(len(lines), n + 16)):
                    if lines[k][0] != lines[n][0]:
                        break
                    for i, w in lines[k][1].items():
                        ink[i] = ink.get(i, 0) + w
                    offer((k + 1, j + 1), error + off(shown[j], ink, lines[n][0]), (n, j))
    state, out = (len(lines), len(rows)), [None] * len(rows)
    total = best[state][0]
    while state != (0, 0):
        n, j = best[state][1]
        if state[1] > j and state[0] > n:
            ink = {}
            for _, level in lines[n:state[0]]:
                for i, w in level.items():
                    ink[i] = ink.get(i, 0) + w
            if all(box[i][1] == box[i][0] and box[i][2] == box[i][3] for i in cells[lines[n][0]]):  # nothing merged here
                out[j] = {box[i][2]: w for i, w in ink.items()}
        state = (n, j)
    return total / len(rows), out


def values_in_their_columns(text: str, picture: Callable[[], np.ndarray]) -> str:
    """"\u00b11 K | \u00b11 K | (empty)" where the page prints "\u00b11 K | (empty) | \u00b11 K": with an empty cell in the row the reader
    sometimes puts a value one column too early. The ink in the ruled cells shows where each value stands."""
    lines = text.split("\n")
    blocks = [(a, b) for a, b in _blocks(lines) if b - a > 2 and re.search(r"\|\s*\|", "\n".join(lines[a:b]))]
    if not blocks:
        return text
    grey = picture()
    tables = _tables(grey < LINE, 2)
    for a, b in blocks:
        at = [n for n in range(a, b) if not re.fullmatch(r"[|:\-\s]+", lines[n])]
        rows = [[c.strip() for c in lines[n].strip().strip("|").split("|")] for n in at]
        cols = len(rows[0])
        full = [n for n, row in enumerate(rows) if len(row) == cols]
        tries = [_printed_columns([rows[n] for n in full], grey, *table) for table in tables if len(table[2][0]) == cols]
        if not tries:
            continue
        error, printed = min(tries, key=lambda t: t[0])
        if error > 1:
            continue  # another table
        for n, ink in zip(full, printed):
            said = [(c, words) for c, words in enumerate(rows[n]) if words]
            if not ink or n == 0 or len(said) != len(ink) or [c for c, _ in said] == sorted(ink):
                continue
            new = [""] * cols
            for (_, words), c in zip(said, sorted(ink)):
                new[c] = words
            lines[at[n]] = "|" + "|".join(new) + "|"
    return "\n".join(lines)


def straight_headings(text: str, picture: Callable[[], np.ndarray]) -> str:
    """`text` (one scanned page as Markdown) with the headings of its ruled tables in one row: over each column
    everything that is printed above it. No word is added or lost; a table that does not fit its lines is left alone."""
    lines = text.split("\n")
    todo = []
    for a, b in _blocks(lines):
        rows = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in lines[a:b]]
        rows = [row for row in rows if not all(re.fullmatch(r":?-+:?", c) for c in row)]
        notes: List[str] = []
        while rows and _NOTE_ROW.match(rows[-1][0]) and (not any(rows[-1][1:]) or len(" ".join(rows[-1]).split()) > 5):
            notes = [c for c in rows.pop() if c] + notes
        if len(rows) > 2 and (len({len(row) for row in rows}) > 1 or not rows[1][0] and any(rows[1]) or _units(rows[1])):
            todo.append((a, b, rows, notes))
    if not todo:
        return text
    grey = picture()
    tables = _tables(grey < LINE, 2)
    for a, b, rows, notes in reversed(todo):
        tries = [t for t in ((_straighten(rows, grey, *table), n) for n, table in enumerate(tables)) if t[0]]
        if not tries:
            continue
        (_, new), n = min(tries, key=lambda t: t[0][0])
        if new == rows:
            continue
        old = "\n".join(lines[a:b])
        table = ["|" + "|".join(row) + "|" for row in new]
        table.insert(1, "|" + "---|" * len(new[0]))
        written = "\n".join(table + notes)
        if set(_numbers(old)) - set(_numbers(written)) or _words(old) - _words(written):
            continue
        tables = tables[:n]
        lines[a:b] = table + ([""] + notes if notes else [])
    return "\n".join(lines)
