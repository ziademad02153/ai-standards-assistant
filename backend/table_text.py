"""Tables of PDFs with real text.

The page reader guesses the columns from the gaps between words, so it cuts headings in two ("Rated c | urrent
of a | ppliance"), breaks words that stand between two rows and joins neighbouring columns. The ruled lines and
the exact place of every character are in the PDF: here each ruled cell is filled with the text printed in it.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Dict, List, NamedTuple, Optional, Tuple

import numpy as np

from .table_grid import LINE, _blocks, _tables

DPI = 200
SCALE = DPI / 72

_BULLET = re.compile(r"^(?:[\u2013\u2014\u2022\-]\s|<sup>|NOTE\b)")
_GOES_ON = re.compile(r"^(?:[a-z]|\([A-Za-z])")  # "supplementary insulation", "(whichever is the": the same sentence
_FOOTNOTE = re.compile(r"^[a-z]\s+[A-Z\d]")       # "a For motor-operated appliances, ..."
# "IEC 60335-1", "Table 3", "1 000", "75 °C" are never broken at the end of a line
_TIED = re.compile(r"(?:IEC|ISO|EN|BS|CISPR|[Tt]able|[Ff]igure|[Aa]nnex|[Cc]lass|[Cc]lause|[Ss]ubclause|[Tt]ype|"
                   r"[\u2264\u2265<>\u00b1=+\u2212]+|[\u2264\u2265<>\u00b1+\u2212\u2013-]?\d[\d.,]*)")


_RANGE = re.compile(r"(?:[\u2264\u2265<>]\s?)?\d[\d\s.,]*(?:(?:and|to)\s*[\u2264\u2265<>]?\s?\d[\d\s.,]*)?")  # "> 50 and \u2264 150"


class _Line(NamedTuple):
    y: float      # height on the page
    text: str
    room: float   # space left behind it in its cell
    first: float  # width of its first word


Cells = Dict[int, List[_Line]]


def _plain(text: str) -> str:
    """Letters, digits and the signs that change a value; spaces and markup do not count."""
    return re.sub(r"[^\w\u2264\u2265<>\u00b1\u00b0%\u03a9+]|_", "", re.sub(r"</?su[pb]>|<br>", "", text)).lower()


def _join(parts: List[str]) -> str:
    """Lines of one sentence; "Sub-" above "clause" is one word."""
    out = ""
    for part in parts:
        out += ("" if not out or re.search(r"(?:[a-zA-Z]-|/)$", out) and re.match(r"[A-Za-z]", part) else " ") + part
    return out


def _printed_cells(page, ys: List[float], xs: List[float], cells: List[List[int]]) -> Cells:
    """The lines of text printed in each cell of the grid, raised characters marked."""
    parts: Dict[int, List[list]] = {}
    m = tuple(page.rotation_matrix) if page.rotation else (1, 0, 0, 1, 0, 0)  # as shown, not as stored

    def shown(x: float, y: float) -> Tuple[float, float]:
        return (x * m[0] + y * m[2] + m[4], x * m[1] + y * m[3] + m[5]) if page.rotation else (x, y)

    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            now, piece = None, None
            along, down = (line["dir"][0] * m[k] + line["dir"][1] * m[k + 2] for k in (0, 1))
            upright = abs(along) < 0.5  # a heading turned by 90 degrees
            for span in line["spans"]:
                most = 0
                for ch in span["chars"]:
                    a, b = shown(*ch["bbox"][:2]), shown(*ch["bbox"][2:])
                    (x0, x1), (y0, y1), origin = sorted((a[0], b[0])), sorted((a[1], b[1])), shown(*ch["origin"])
                    height = (y0 + y1) / 2 if upright else origin[1] - 0.3 * span["size"]
                    r = int(np.searchsorted(ys, height * SCALE)) - 1
                    c = int(np.searchsorted(xs, (x0 + x1) / 2 * SCALE)) - 1
                    if not (0 <= r < len(cells) and 0 <= c < len(cells[0])):
                        now = None
                        continue
                    start, end, level = x0, x1, origin[1]
                    if upright:
                        turn = 1 if down < 0 else -1
                        start, end = sorted((-turn * y0, -turn * y1))
                        level = turn * origin[0]
                    if cells[r][c] != now:
                        now, piece, most = cells[r][c], [level, start, end, "", y0, y1, 0], 0
                        parts.setdefault(now, []).append(piece)
                    piece[2], most = end, most + 1
                    if most > piece[6]:  # the height of the line is that of its longest part, not of a raised letter
                        piece[0], piece[4], piece[5], piece[6] = level, y0, y1, most
                    raised = span["flags"] & 1 and not ch["c"].isspace()
                    piece[3] += f"<sup>{ch['c']}</sup>" if raised else ch["c"]
    edge: Dict[int, List[int]] = {}
    for row in cells:
        for c, i in enumerate(row):
            b = edge.setdefault(i, [c, c])
            b[0], b[1] = min(b[0], c), max(b[1], c)
    out: Cells = {}
    for cell, pieces in parts.items():
        lines: List[List[list]] = []
        for piece in sorted(p for p in pieces if p[3].strip()):
            # the raised letter of a footnote stands higher than its line, but still beside it
            home = next((ln for ln in lines if any(abs(p[0] - piece[0]) < 3 or min(p[5], piece[5]) - max(p[4], piece[4])
                                                   > 0.5 * min(p[5] - p[4], piece[5] - piece[4]) for p in ln)), None)
            if home:
                home.append(piece)
            else:
                lines.append([piece])
        left, right = xs[edge[cell][0]] / SCALE, xs[edge[cell][1] + 1] / SCALE
        out[cell] = []
        for line_pieces in lines:
            y = max(line_pieces, key=lambda p: len(p[3]))[0]
            texts = sorted((p[1], p[2], p[3]) for p in line_pieces)
            joined, end = "", None
            for x0, x1, text in texts:
                joined, end = joined + (" " if end is not None and x0 - end > 0.8 else "") + text, x1
            joined = re.sub(r"\s+", " ", joined.replace("</sup><sup>", "").replace("|", "/")).strip().replace("</sup> <sup>", " ")
            start, width = texts[0][0], texts[-1][1] - texts[0][0]
            centred = start - left > 8 and abs((start - left) - (right - start - width)) < 4
            room = right - left - 10 - width if centred else right - 5 - start - width
            words, n = re.sub(r"</?sup>", "", joined).split(), 1
            while n < len(words) and _TIED.fullmatch(words[n - 1]):
                n += 1
            out[cell].append(_Line(y, joined, room, width * len(" ".join(words[:n])) / max(len(" ".join(words)), 1)))
    return out


class _Entry(NamedTuple):
    first: float  # height of its first line
    last: float
    text: str
    level: bool   # a value of another column stands beside it


def _entries(lines: List[_Line], beside: List[float], label: bool = False) -> List[_Entry]:
    """The lines of one cell put together into its entries. A line whose first word had no room on the line above
    only goes on with the same sentence. `beside`: the heights of the values in the columns to the right; a second
    one starts a second entry. `label`: the first column and notes, which are mostly sentences."""
    out: List[_Entry] = []
    step = min((b.y - a.y for a, b in zip(lines, lines[1:])), default=0)
    for n, line in enumerate(lines):
        level = any(abs(line.y - b) < 2.5 for b in beside)
        if out:
            last, entry, goes_on = lines[n - 1], out[-1], bool(_GOES_ON.match(line.text))
            fits = line.first + 3 <= last.room - (15 if goes_on and not label else 2)
            if _BULLET.match(line.text) or _RANGE.fullmatch(entry.text) and _RANGE.match(line.text):
                new = True
            elif not label:
                new = not line.text.startswith("(") and (fits or level and entry.level
                                                         or not goes_on and not re.search(r"[A-Za-z]{2}", last.text))
            elif re.fullmatch(r"\d+(?:\.\d+)*\.?", entry.text) and re.match(r"[A-Z]", line.text):
                new = False  # "1.1" above "Registers"
            else:
                new = level and entry.level and (fits or not goes_on) \
                    or not goes_on and (fits or last.text.endswith(":") or line.y - last.y > 1.3 * step) \
                    or not beside and bool(_FOOTNOTE.match(line.text)) and last.text.endswith(".")
            if not new:
                out[-1] = _Entry(entry.first, line.y, _join([entry.text, line.text]), entry.level or level)
                continue
        out.append(_Entry(line.y, line.y, line.text, level))
    return out


def _split_row(cells: List[List[_Line]]) -> List[List[str]]:
    """A ruled row that holds a list: labels one below the other, each with its values beside it. One row for
    each label; a single row, as printed, when it is not clear which value belongs to which label."""
    values: List[List[_Entry]] = []
    for lines in reversed(cells[1:]):  # a list is read together with the last list to its right
        beside = values[0] if values and len(values[0]) > 1 and all(len(v) < 2 for v in values[1:]) else []
        values.insert(0, _entries(lines, [e.first for e in beside]))
    columns = [_entries(cells[0], [e.first for column in values for e in column], label=True)] + values
    several = [k for k, column in enumerate(columns) if len(column) > 1]
    whole = [["<br>".join(e.text for e in column) for column in [_entries(cells[0], [], label=True)] + values]]
    if len(several) < 2:
        return whole
    key = max(several, key=lambda k: len(columns[k]))
    names = columns[key]
    if any(e.first < names[0].first - 6 for column in columns[key + 1:] for e in column[:1]):  # "a | b" above the first label
        names = [_Entry(min(c[0].first for c in columns[key + 1:] if c), names[0].first - 7, "", False)] + names
    rows = [[""] * len(cells) for _ in names]
    middle = (names[0].first + names[-1].last) / 2
    for k, column in enumerate(columns):
        starts = []
        if len(column) == 1 and abs((column[0].first + column[0].last) / 2 - middle) < 4:
            for row in rows:  # one value in the middle of the list stands for all of it
                row[k] = column[0].text
            continue
        for entry in column:
            far = sorted((max(entry.first - name.last, name.first - entry.last, 0), abs(entry.first - name.first), n)
                         for n, name in enumerate(names))
            distance, height, here = far[0]
            if k < key:  # "DC fault" beside the first of its measures
                if len(column) > 1 and height > 3:
                    return whole
            elif distance > 6 or (far[1][0] < 3 and height > 2.5) or rows[here][k]:
                return whole
            else:
                rows[here][k] = entry.text
            starts.append(here)
        for n in range(len(names)) if k < key and column else ():
            rows[n][k] = next((e.text for e, at in zip(reversed(column), reversed(starts)) if at <= n), "" if len(column) > 1 else column[0].text)
    return rows


def _heading_above(page, xs: List[float]) -> Optional[List[str]]:
    """The heading of a table that goes on from the page before: its columns are the same."""
    if not page.number:
        return None
    before = page.parent[page.number - 1]
    for table in reversed(_grids(before)):
        if len(table[1]) == len(xs) and max(abs(a - b) for a, b in zip(table[1], xs)) < 12:
            written = _written(before, *table)
            return written[1][0] if written else None
    return None


def _grids(page) -> List[Tuple[List[float], List[float], List[List[int]]]]:
    pix = page.get_pixmap(dpi=DPI, colorspace="gray")
    grey = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
    return _tables(grey < LINE, least=2)


def _written(page, ys: List[float], xs: List[float], cells: List[List[int]], open_top: bool = False
             ) -> Optional[Tuple[List[str], List[List[str]], List[str], List[int]]]:
    """(lines above, rows, notes, printed row each row is from) of one ruled table; the first row is the heading.
    None when it is no table."""
    same = [r for r in range(1, len(cells)) if cells[r] == cells[r - 1]]  # not a row of its own
    ys, cells = [y for r, y in enumerate(ys) if r not in same], [row for r, row in enumerate(cells) if r not in same]
    count, cols = len(cells), len(cells[0])
    printed = _printed_cells(page, ys, xs, cells)
    span: Dict[int, List[int]] = {}
    for r in range(count):
        for i in cells[r]:
            span.setdefault(i, [r, r])[1] = r
    text = {i: _join([ln.text for ln in printed.get(i, [])]) for i in span}

    def lonely(r: int) -> bool:
        """Only one cell with text, over most of the width: a note, not a row of values."""
        filled = [i for i in dict.fromkeys(cells[r]) if text[i]]
        return len(set(cells[r])) == 1 or len(filled) == 1 and cells[r].count(filled[0]) > cols / 2 and len(text[filled[0]].split()) > 5

    body = [r for r in range(count) if not lonely(r)]
    if not body:
        return None
    first, last = body[0], body[-1]
    above = [text[cells[r][0]] for r in range(first) if text[cells[r][0]]]
    rows: List[List[str]] = []
    source: List[int] = [-1]
    heading = _heading_above(page, xs) if open_top else None
    if heading:
        rows.append(heading)
        start = first
    else:
        start = first + 1
        while start < last:  # rows under the first one that still belong to the heading
            ids = cells[start]
            own = "".join(text[i] for i in set(ids) if span[i][0] == start)
            shared = sum(span[i][0] < start for i in ids)
            words = bool(own) and not re.search(r"\d", own)
            divided = any(len({i for i, up in zip(ids, cells[start - 1]) if up == wide}) > 1 for wide in cells[start - 1])
            numbered = [text[i] for i in dict.fromkeys(cells[start - 1])] == [str(n + 1) for n in range(len(set(cells[start - 1])))]
            if span[ids[0]][0] < start or shared > cols / 2 or words and (divided or not text[ids[0]]) or numbered:
                start += 1
            else:
                break
        if start > last or start - first > 6:
            return None
        top: List[List[str]] = [[] for _ in range(cols)]
        for r in range(first, start):
            for c, i in enumerate(cells[r]):
                if text[i] and text[i] not in top[c]:
                    top[c].append(text[i])
        rows.append([" \u2013 ".join(t) for t in top])
    done = start
    for r in range(start, last + 1):
        ids = cells[r]
        if r < done:
            continue
        # a cell over several ruled rows that holds a list: its lines are the rows
        lists = [i for i in ids if span[i][1] > r and span[i][0] >= start and len(_entries(printed.get(i, []), [])) > 1]
        if lists:
            done = max(span[i][1] for i in lists) + 1
            block = [list(dict.fromkeys(cells[k][c] for k in range(r, done))) for c in range(cols)]
            if done > last + 1 or len({i for column in block for i in column}) < sum(map(len, block)):
                return None
            parts = _split_row([[ln for i in column for ln in printed.get(i, [])] for column in block])
            if len(parts) < 2:
                return None
            rows += parts
            source += [r] * len(parts)
            continue
        if lonely(r):
            said = next((text[i] for i in ids if text[i]), "")
            if said:
                rows.append([said] + [""] * (cols - 1))
                source.append(r)
            continue
        own = [i for i in dict.fromkeys(ids) if span[i] == [r, r]]
        parts = _split_row([printed.get(i, []) for i in own]) if own else [[]]
        for part in parts:
            entry = dict(zip(own, part))
            line = []
            for c, i in enumerate(ids):
                said = entry.get(i, "" if span[i][0] < start and not heading else text[i])
                line.append(said if c == 0 or ids[c - 1] != i or len(said) <= 40 else "")
            rows.append(line)
            source.append(r)
    notes = [e.text for r in range(last + 1, count) for i in dict.fromkeys(cells[r]) for e in _entries(printed.get(i, []), [], label=True)]
    return above, rows, notes, source


def exact_tables(text: str, page) -> str:
    """`text` (one page as Markdown) with its ruled tables written again from the lines and words of the PDF.
    A table is only replaced by one with the same characters and with the numbers of each row still together."""
    if not _blocks(text.split("\n")):
        return text
    for ys, xs, cells in _grids(page):
        # no line above the first row: the table goes on from the page before
        written = _written(page, ys, xs, cells, open_top=_open_top(page, ys, xs))
        if written is None:
            continue
        above, rows, notes, source = written
        own = Counter(_plain("".join(ln.text for lines in _printed_cells(page, ys, xs, cells).values() for ln in lines)))
        lines = text.split("\n")
        for a, b in _blocks(lines):
            rest = Counter(_plain("\n".join(lines[a:b])))
            rest.subtract(own)
            rest.update(_plain("".join(above + notes)))  # what the old table holds besides the rows themselves
            kept = []
            for note in above + notes:
                need = Counter(_plain(note))
                if sum(max(0, n - rest[ch]) for ch, n in need.items()) <= 2:
                    kept.append(note)
                    rest.subtract(need)
            if sum(map(abs, rest.values())) > max(2, 0.01 * sum(own.values())):
                continue
            # digits, not numbers: the old table may have cut 32 into 3 | 2
            ours = [_digits("".join(row)) for row in rows] + [_digits("".join(kept))]
            printed = [_digits("".join("".join(row) for row, at in zip(rows, source) if at == r)) for r in set(source)]
            if any(all(_digits(line) - row for row in (ours + printed if "<br>" in line else ours)) for line in lines[a:b]):
                continue
            table = ["|" + "|".join(row) + "|" for row in rows]
            table.insert(1, "|" + "---|" * len(rows[0]))
            top, below = [k for k in kept if k in above], [k for k in kept if k not in above]
            text = "\n".join(lines[:a] + (top + [""] if top else []) + table + ([""] + below if below else []) + lines[b:])
            break
    return text


def _digits(text: str) -> Counter:
    return Counter(re.findall(r"[\d\u2264\u2265\u00b1]", text))


def _open_top(page, ys: List[float], xs: List[float]) -> bool:
    """No line is printed above the first row."""
    clip = (xs[0] / SCALE, ys[0] / SCALE - 3, xs[-1] / SCALE, ys[0] / SCALE + 3)
    pix = page.get_pixmap(dpi=DPI, colorspace="gray", clip=clip)
    grey = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
    return not ((grey < LINE).mean(axis=1) > 0.8).any()
