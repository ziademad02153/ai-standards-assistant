"""What the first reader of a scanned page left out.

The vision model reads sentences and tables very well, but it skips some short lines: the title of a table, the list of
symbols printed beside their pictures, the key under a drawing. A second reader sees those lines, with weaker spelling.
Here the two are compared: which lines are missing and where they belong in the text. Only text is handled here; reading
a strip of the page again is done by the caller (pdf_extract)."""
from __future__ import annotations

import bisect
import difflib
import re
import unicodedata
from collections import Counter
from typing import List, Optional, Tuple

_TOKEN = re.compile(r"[A-Za-z]{2,}|\d+(?:[.,\-]\d+)*")
# Running header, page number, copyright and licence lines: printed on every page, never part of the text.
_HEADER = re.compile(r"\u00a9|@ ?(?:IEC|ISO|CENELEC|20\d\d)|\b0 IEC\b|\((?:E|F|en|fr)\)\s*$|:\d{4}[^a-z]*$|^[\W\d]*$|all rights|registered trade"
                     r"|licen[sc]ed (?:copy|to)|uncontrolled|\bISBN\b|\bICS \d|^\W*IEC\W*$|^\W*IEC \d{4}/\d{2}\W*$", re.I)
_TITLE = re.compile(r"^\W*(Table|Figure)\s+((?:[A-Z]{1,2}\.\s?)?)([\dIlO]{1,3})([a-z]?)\s*[\u2014\u2013-]\s*(\S.*)$")


def _words(text: str) -> List[str]:
    text = re.sub(r"\\[A-Za-z]+|</?(?:br|su[bp]|[biu])\s*/?>|[*_{}$]", " ", unicodedata.normalize("NFKC", text))  # "CH₃" is CH3
    return [w.casefold() for w in _TOKEN.findall(text)]


def lost_lines(text: str, lines: List[str]) -> List[int]:
    """The numbers of the `lines` (as the second reader sees them) that `text` does not have."""
    have = _words(text)
    known, digits = set(have), re.sub(r"\D", "", text)
    pairs = set(zip(have, have[1:])) | set(zip(have, have[2:]))
    long_words = [w for w in known if len(w) >= 4]

    def unknown(word: str) -> bool:
        if word in known:
            return False
        if word[0].isdigit():
            return re.sub(r"\D", "", word) not in digits
        return not difflib.get_close_matches(word, long_words, 1, 0.78)  # "pnnted" is "printed" read badly

    lost = []
    for number, line in enumerate(lines):
        if _HEADER.search(line):
            continue
        words = _words(line)
        real = [w for w in words if len(w) >= 3 or w[0].isdigit()]
        gone = [w for w in real if unknown(w)]
        near = list(zip(words, words[1:]))
        code = any(re.fullmatch(r"\d{4,}-\d+[\d-]*", w) for w in gone)  # "[symbol IEC 60417-5172"
        apart = len(words) >= 6 and sum(p in pairs for p in near) <= 0.34 * len(near)
        if code or (sum(map(len, gone)) >= 8 and len(gone) >= 0.5 * len(real)) or (apart and len(gone) < len(real)):
            lost.append(number)
    return lost


def _height(lines: List[str], number: int) -> float:
    """How far down the page a line is printed (plain lines without a place are taken in their order)."""
    return getattr(lines[number], "top", number / 100)


def places(text: str, lines: List[str]) -> List[Optional[int]]:
    """Where each line starts in `text`; None when it is not found. A line that is there more than once (the heading row
    of three tables) is told apart by the order on the paper: the longest chain of lines that keeps this order counts."""
    spots: List[Tuple[int, int]] = []
    for n in sorted(range(len(lines)), key=lambda n: _height(lines, n)):  # the second reader goes column by column
        words = re.findall(r"\w+", lines[n])
        begins = r"(?:^|\|)[^\w\n]*" if len(words) < 5 else ""  # a short line is a cell or a title, not the middle of a sentence
        for some in (words[:7], words[:4]):
            if len("".join(some)) >= 9 and not _HEADER.search(lines[n]):
                phrase = r"[\W_]{1,12}".join(map(re.escape, some))
                there = [m.start(1) for m in re.finditer(rf"{begins}({phrase})", text, re.I | re.M)]
                if there:
                    spots += [(n, at) for at in reversed(there)]
                    break
    ends: List[int] = []  # ends[k]: the earliest end of a chain of k + 1 lines
    last: List[int] = []
    before: List[Optional[int]] = []
    for k, (_, at) in enumerate(spots):
        length = bisect.bisect_left(ends, at)
        before.append(last[length - 1] if length else None)
        ends[length:length + 1], last[length:length + 1] = [at], [k]
    found: List[Optional[int]] = [None] * len(lines)
    k = last[-1] if last else None
    while k is not None:
        found[spots[k][0]] = spots[k][1]
        k = before[k]
    return found


def _neighbours(text: str, lines: List[str], number: int) -> Tuple[Optional[int], Optional[int]]:
    """Where the nearest lines printed above and below line `number` stand in `text`."""
    here = _height(lines, number)
    known = [(_height(lines, n), at) for n, at in enumerate(places(text, lines)) if at is not None and n != number]
    above, below = [k for k in known if k[0] < here - 0.004], [k for k in known if k[0] > here + 0.004]
    return (max(above)[1] if above else None), (min(below)[1] if below else None)


def _table_spot(text: str, lines: List[str], number: int) -> int:
    """Where the title of a table belongs: above the first table that follows the text printed over the title."""
    above, below = _neighbours(text, lines, number)
    at, before = 0, ""
    for row in text.split("\n"):
        if row.startswith("|") and not before.startswith("|") and (above is None or at > above):
            if below is None or at <= below:
                return at
            break
        at, before = at + len(row) + 1, row
    return spot_for(text, lines, number)


def spot_for(text: str, lines: List[str], number: int) -> int:
    """Where line `number` belongs in `text`: at the start of the line, or of the whole table, that is printed after it."""
    following = _neighbours(text, lines, number)[1]
    if following is None:
        return len(text)
    at = text.rfind("\n", 0, following) + 1
    while text.startswith("|", at) and at > 0:  # not into the middle of a table
        above = text.rfind("\n", 0, at - 1) + 1
        if not text.startswith("|", above):
            break
        at = above
    return at


def insert(text: str, piece: str, at: int) -> str:
    before, after = text[:at].rstrip("\n"), text[at:].lstrip("\n")
    return "\n\n".join(part for part in (before, piece.strip(), after) if part.strip())


def put_titles_back(text: str, lines: List[str]) -> str:
    """"Table 2 \u2013 Signal ports": titles the second reader sees and `text` does not have, each above its own table."""
    seen = [(n, m) for n, m in ((n, _TITLE.match(ln.strip("\ufeff \t"))) for n, ln in enumerate(lines)) if m]
    if len(seen) > 6 or any(re.search(r"\.{4,}|\s\d{1,3}$", m.group(5)) for _, m in seen):
        return text  # the list of contents
    done = 0  # titles keep the order in which they are printed
    for number, m in sorted(seen, key=lambda s: _height(lines, s[0])):
        kind, annex = m.group(1), m.group(2).replace(" ", "")
        count = re.sub(r"[Il]", "1", m.group(3)).replace("O", "0") + m.group(4)  # "Table C.I" is C.1
        if re.search(rf"{kind}\s+{re.escape(annex + count)}(?![\d.])\W{{0,4}}(?:\([^)\n]*\)\s*)?[\u2014\u2013:-]", text):
            continue
        words = _words(m.group(5))
        if len(words) < 2 and len(m.group(5)) < 8:
            continue
        title = m.group(5).strip()
        here = _height(lines, number)
        under = [n for n in range(len(lines)) if 0.004 < _height(lines, n) - here < 0.025 and re.match(r"[a-z]", lines[n])]
        if under and under[0] in lost_lines(text, lines):
            title += " " + lines[under[0]]  # a long title goes on in the next line
        title = f"{kind} {annex}{count} \u2013 {title}"
        text = insert(text, title, max(done, (_table_spot if kind == "Table" else _after)(text, lines, number)))
        done = text.rfind(title) + len(title)
    return text


def _after(text: str, lines: List[str], number: int) -> int:
    """The end of the paragraph printed before line `number` (the title of a drawing stands under it)."""
    above = _neighbours(text, lines, number)[0]
    if above is None:
        return spot_for(text, lines, number)
    end = text.find("\n\n", above)
    return len(text) if end < 0 else end


_CODE_LIST = re.compile(r"\\begin\{(array|tabular)\}\s*(?:\{[^{}]*\})?(?=(?:(?!\\end\{\1\}).)*\\text)(.*?)(?:\\end\{\1\}|\Z)", re.S)


def code_lists(text: str, lines: List[str]) -> str:
    """A list in two columns ("[symbol IEC 60417-5019] protective earth") that the vision model wrote as LaTeX code, first
    all symbols and then all meanings. The heights of the printed lines tell which meaning belongs to which symbol."""
    blocks = list(_CODE_LIST.finditer(text))
    if not blocks:
        return text
    cells = [[re.sub(r"\s+", " ", re.sub(r"\\[A-Za-z]+|[{}]", " ", cell)).strip() for cell in row.split("&")]
             for block in blocks for row in re.split(r"\\\\|\n", block.group(2))]
    before, after = text[:blocks[0].start()], text[blocks[-1].end():]
    over, under = places(before, lines), places(after, lines)
    first = max((_height(lines, n) for n, at in enumerate(over) if at is not None), default=0.0)
    end = min((_height(lines, n) for n, at in enumerate(under) if at is not None and _height(lines, n) > first), default=1.0)
    items: List[List[int]] = []
    bottom = 0.0
    for n in sorted((n for n in range(len(lines)) if first < _height(lines, n) < end), key=lambda n: _height(lines, n)):
        if not items or _height(lines, n) - bottom > 0.008:  # a white line is printed between two entries
            items.append([])
        items[-1].append(n)
        bottom = max(bottom, getattr(lines[n], "bottom", _height(lines, n)))
    known = [cell for row in cells for cell in row if cell]
    spelled = {word for cell in known for word in cell.split()}

    def spelling(word: str) -> str:
        """The word as the vision model read it, never with another number."""
        same = [w for w in spelled if re.sub(r"\D", "", w) == re.sub(r"\D", "", word)]
        return word if word in spelled else (difflib.get_close_matches(word, same, 1, 0.8) or [word])[0]

    def complete(columns: List[str]) -> List[str]:
        """The entry with what only the vision model saw: the small mark in front ("3N"), "NOTE 1" and not "NOTE I"."""
        plain = lambda s: re.sub(r"\b[il]\b", "1", " ".join(re.findall(r"\w+", s)), flags=re.I)
        for row in (list(filter(None, row)) for row in cells):
            if plain(" ".join(row)) == plain(" ".join(columns)):
                return columns if len(columns) >= len(row) and "I" not in " ".join(columns).split() else [" ".join(row)]
            if len(row) > 1 and row[1] in columns and re.fullmatch(r"\w{1,3}", row[0]) and row[0] not in columns:
                return [row[0], *columns]
        return columns

    rows = []
    for item in items:
        columns: List[str] = []
        height = 2.0
        for n in sorted(item):  # the second reader goes column by column
            here = _height(lines, n)
            columns[-1:] = [f"{columns[-1]} {lines[n]}"] if here > height else [*columns[-1:], str(lines[n])]
            height = here
        rows.append(" \u2013 ".join(complete([" ".join(map(spelling, c.split())) for c in columns])))
    have = set(_words(" ".join(rows)))
    if not known or sum(w in have for c in known for w in _words(c)) < 0.9 * sum(len(_words(c)) for c in known):
        rows = [" | ".join(filter(None, row)) for row in cells if any(row)]  # as the model wrote it, without the code
    return "\n\n".join(part for part in (before.rstrip(), "\n".join(rows), after.lstrip()) if part)


def _values(text: str) -> List[str]:
    """The numbers of two and more digits, without their separators: both readers write "0,105" and "1 000" their own way."""
    text = re.sub(r"(?<=\d)(?:[ \u00a0\u202f]|\\[,; ])(?=\d{3}(?!\d))", "", text)
    found = [re.sub(r"\D", "", n) for n in re.findall(r"(?<![A-Za-z\d])\d+(?:[.,]\d+)*(?![A-Za-z\d])", text)]
    return [n for n in found if len(n) >= 2]


_UNREAD = "(A table or a drawing with values is printed here that could not be read reliably. Look up its values on this page of the PDF.)"


def add_table(text: str, table: str, lines: list, top: float, bottom: float) -> str:
    """`text` with a `table` it does not have, printed between `top` and `bottom` of the page (0 to 1), where the second
    reader sees its numbers too. An empty `table`: there is one, but its reading does not fit what is printed."""
    def rows(said: str) -> List[str]:
        return [re.sub(r"[.,]", "", " ".join(_words(r))) for r in said.split("\n") if r.lstrip().startswith("|") and _words(r)]

    inside = " ".join(lines[n] for n in range(len(lines)) if top - 0.005 <= _height(lines, n) <= bottom + 0.005)
    printed, have, mine = Counter(_values(inside)), set(rows(text)), rows(table)
    if table and (sum((printed & Counter(_values(table))).values()) < 6 or sum(r in have for r in mine) > 0.5 * len(mine)):
        return text
    if not table and sum((printed - Counter(_values(text))).values()) < max(6, 0.4 * sum(printed.values())):
        return text
    table = table or _UNREAD
    known = [(_height(lines, n), at) for n, at in enumerate(places(text, lines)) if at is not None]
    above, below = [k for k in known if k[0] < top], [k for k in known if k[0] > bottom]
    if above:  # after the paragraph or table that is printed over it
        end = re.compile(r"\n\s*\n").search(text, max(above)[1])
        return insert(text, table, end.start() if end else len(text))
    return insert(text, table, text.rfind("\n", 0, min(below)[1]) + 1 if below else 0)


def strips(lost: List[int], lines: list) -> List[Tuple[float, float, List[int]]]:
    """The strips of the page to read again, at most four: lost lines printed close together, as (top, bottom, lines).
    Every line knows its place (.top and .bottom, 0 to 1)."""
    found: List[Tuple[float, float, List[int]]] = []
    for n in sorted(lost, key=lambda k: lines[k].top):
        top, bottom = lines[n].top, lines[n].bottom
        if found and top - found[-1][1] < 0.08:
            found[-1] = (found[-1][0], max(bottom, found[-1][1]), found[-1][2] + [n])
        else:
            found.append((top, bottom, [n]))

    def worth_it(numbers: List[int]) -> bool:
        """One short word next to a drawing is not worth a reading of its own."""
        return len(numbers) >= 2 or len(_words(lines[numbers[0]])) >= 5 or bool(re.search(r"\d{4,}-\d|\u00b1", lines[numbers[0]]))

    return [s for s in found if worth_it(s[2])][:4]


def put_back(text: str, piece: str, lines: List[str], numbers: List[int]) -> str:
    """`text` with `piece`, the new reading of the strip that holds the lost lines `numbers`. A piece without those lines
    (the model sees a drawing and says nothing about it) changes nothing."""
    printed = _words(" ".join(lines))
    rows = [r for r in piece.split("\n") if r.strip() and (r.lstrip().startswith("|") or (  # "Make": a stroke taken for a word
        not _HEADER.search(r) and any(difflib.get_close_matches(w, printed, 1, 0.78) for w in _words(r) if w[0].isalpha())))]
    if not rows or len(lost_lines("\n".join(rows), [lines[n] for n in numbers])) > 0.5 * len(numbers):
        return text
    there = " ".join(_words(text))
    for words in (_words(r)[:4] for r in rows if r.lstrip().startswith("|")):
        if len(words) >= 3 and " ".join(words) in there:
            return text  # a part of a table that is there: without its heading it would only confuse
    if sum(r.strip().casefold() in ("yes", "no") for r in rows) >= 2:
        rows = ["Words printed inside the drawing on this page (their order may differ): " + " / ".join(r.strip() for r in rows)]
    lowest = max(numbers, key=lambda n: _height(lines, n))
    return insert(text, "\n".join(r.rstrip() for r in rows), spot_for(text, lines, lowest))
