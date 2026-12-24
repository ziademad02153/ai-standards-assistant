"""Fractions and root signs of a PDF with real text.

The bar of a fraction and the roof of a root are drawn as lines, not written as characters. A text reader therefore gives
"R 2 - R 1 (k + t 1)" with "R 1" on the next line, and "divided by 3" where the page prints the root of 3. Here such a
formula is read from the places of its characters and strokes. It goes into the text only where the text has exactly the
same characters; everywhere else the text stays as it is."""
from __future__ import annotations

import re
from collections import Counter
from typing import List, Optional, Tuple

# Characters of the "Symbol" font that some PDFs give as private codes: no reader and no search knows them.
SYMBOL_FONT = {0xF000 + code: char for code, char in {
    0x2B: "+", 0x2D: "\u2212", 0x3C: "<", 0x3D: "=", 0x3E: ">", 0x40: "\u2245", 0x44: "\u0394", 0x46: "\u03a6", 0x51: "\u0398",
    0x53: "\u03a3", 0x57: "\u03a9", 0x61: "\u03b1", 0x62: "\u03b2", 0x64: "\u03b4", 0x65: "\u03b5", 0x66: "\u03c6", 0x67: "\u03b3",
    0x68: "\u03b7", 0x6C: "\u03bb", 0x6D: "\u03bc", 0x6E: "\u03bd", 0x70: "\u03c0", 0x71: "\u03b8", 0x72: "\u03c1", 0x73: "\u03c3",
    0x74: "\u03c4", 0x77: "\u03c9", 0xA3: "\u2264", 0xA5: "\u221e", 0xB0: "\u00b0", 0xB1: "\u00b1", 0xB3: "\u2265", 0xB4: "\u00d7",
    0xB7: "\u2022", 0xB8: "\u00f7", 0xB9: "\u2260", 0xBB: "\u2248", 0xD6: "\u221a", 0xD7: "\u00b7"}.items()}

_JUNK = re.compile(r"<!--.*?-->|<br\s*/?>|</?su[bp]>")


class _Item:
    """A character of the page, or a finished fraction or root, with its place."""

    def __init__(self, tex: str, x0: float, x1: float, middle: float, base: float, size: float, half: float, plain: str):
        self.tex, self.x0, self.x1, self.middle, self.base, self.size, self.half, self.plain = \
            tex, x0, x1, middle, base, size, half, plain


def _characters(page) -> List[_Item]:
    found = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            if abs(line["dir"][0]) < 0.99:
                continue  # printed sideways
            for span in line["spans"]:
                for ch in span["chars"]:
                    c, size = ch["c"].translate(SYMBOL_FONT), span["size"]
                    if c.strip():
                        x0, _, x1, _ = ch["bbox"]
                        base = ch["origin"][1]
                        found.append(_Item(c, x0, x1, base - 0.3 * size, base, size, 0.35 * size, c))
    return found


def _strokes(page) -> List[Tuple[str, float, float, float, float]]:
    """("bar" or "root", x0, x1, y, height of the root) of the short level lines that belong to no table or frame."""
    level, upright, rising = [], [], []

    def line(ax: float, ay: float, bx: float, by: float) -> None:
        dx, dy = abs(ax - bx), abs(ay - by)
        if dy <= 0.6 and dx >= 4:
            level.append((min(ax, bx), max(ax, bx), (ay + by) / 2))
        elif dx <= 0.6 and dy >= 4:
            upright.append(((ax + bx) / 2, min(ay, by), max(ay, by)))
        elif dy >= 5 and dx <= 0.8 * dy:
            low, top = ((ax, ay), (bx, by)) if ay > by else ((bx, by), (ax, ay))
            if top[0] > low[0]:
                rising.append((top[0], top[1], dy))

    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l":
                line(item[1].x, item[1].y, item[2].x, item[2].y)
            elif item[0] == "re":
                r = item[1]
                if r.height <= 1.3:
                    line(r.x0, (r.y0 + r.y1) / 2, r.x1, (r.y0 + r.y1) / 2)
                elif r.width <= 1.3:
                    line((r.x0 + r.x1) / 2, r.y0, (r.x0 + r.x1) / 2, r.y1)
                else:
                    upright += [(r.x0, r.y0, r.y1), (r.x1, r.y0, r.y1)]
    found = []
    for x0, x1, y in sorted(set(level), key=lambda s: s[1] - s[0]):
        if x1 - x0 > 300 or any(x0 - 2 <= vx <= x1 + 2 and top - 2 <= y <= end + 2 for vx, top, end in upright):
            continue
        if any(k[1] <= x0 + 1 and k[2] >= x1 - 1 and abs(k[3] - y) < 2.5 for k in found):
            continue  # the same stroke drawn twice
        root = next((high for rx, ry, high in rising if abs(rx - x0) < 1.2 and abs(ry - y) < 1.2), 0.0)
        found.append(("root" if root else "bar", x0, x1, y, root))
    return found


def _tex(items: List[_Item], plain_scripts: bool = False) -> str:
    """The items from left to right; small ones above or below the line as exponent or index."""
    items = sorted(items, key=lambda i: i.x0)
    size = max(i.size for i in items)
    normal = [i for i in items if i.size > 0.85 * size]
    base = Counter(round(i.base, 1) for i in normal).most_common(1)[0][0]
    out, before, level = "", None, ""
    for item in items:
        small = item.size <= 0.85 * size
        now = "_" if small and item.base > base + 0.05 * size else "^" if small and item.base < base - 0.2 * size else ""
        if level and now != level:
            out += "}"
        gap = before is not None and item.x0 - before.x1 > 0.18 * size
        if now and now != level:
            out = out.rstrip() + now + "{"
        elif gap and not (level and now == level):
            out += " "
        out += item.tex
        before, level = item, now
    out += "}" if level else ""
    if plain_scripts:
        out = re.sub(r"[_^]\{([^{}]*)\}", r"\1", out)
    return re.sub(r"(?<=\u0394) (?=[A-Za-z])", "", out).strip()


def _is_underline(items: List[_Item], part: List[_Item], x0: float, x1: float) -> bool:
    """The characters at a stroke belong to a longer line of text: some of its words are underlined or struck out."""
    size = max(i.size for i in part)
    base = Counter(round(i.base, 1) for i in part if i.size > 0.85 * size).most_common(1)[0][0]
    left, right = min(i.x0 for i in part), max(i.x1 for i in part)
    return any(abs(i.base - base) <= 0.15 * size and (0 <= left - i.x1 <= 0.7 * size or 0 <= i.x0 - right <= 0.7 * size)
               for i in items if not x0 - 1.5 <= (i.x0 + i.x1) / 2 <= x1 + 1.5)


def _join(items: List[_Item], strokes: list) -> Tuple[List[_Item], List[_Item]]:
    """(items with every fraction and root made into one item, those new items)."""
    made: List[_Item] = []
    for kind, x0, x1, y, high in strokes:
        inside = [i for i in items if x0 - 1.5 <= (i.x0 + i.x1) / 2 <= x1 + 1.5]
        if kind == "root":
            under = [i for i in inside if y < i.middle < y + max(high, 8)]
            if not under:
                continue
            tex = f"\\sqrt{{{_tex(under)}}}"
            size = max(i.size for i in under)
            base = max(i.base for i in under if i.size > 0.85 * size)
            new = _Item(tex, x0 - 7, x1, base - 0.3 * size, base, size, base - y, "".join(i.plain for i in sorted(under, key=lambda i: i.x0)))
        else:
            def touching(side: List[_Item]) -> List[_Item]:
                """What stands directly at the bar, and what belongs to the same line of characters."""
                near = [i for i in side if abs(i.middle - y) - i.half <= 0.75 * i.size]
                return [i for i in side if near and min(abs(i.middle - k.middle) for k in near) <= 0.75 * max(i.size, near[0].size)]

            over, under = touching([i for i in inside if i.middle < y]), touching([i for i in inside if i.middle > y])
            if not over or not under or _is_underline(items, over, x0, x1) or _is_underline(items, under, x0, x1):
                continue
            used = set(map(id, over + under))
            size = max(i.size for i in over + under)
            beside = [i for i in items if id(i) not in used and abs(i.middle - y) <= 0.45 * size
                      and min(abs(i.x1 - x0), abs(i.x0 - x1)) <= 3 * size]
            if not beside:
                continue  # an underlined word: nothing stands at the height of the line itself
            size = max(i.size for i in beside)
            new = _Item(f"\\frac{{{_tex(over)}}}{{{_tex(under)}}}", x0, x1, y, Counter(round(i.base, 1) for i in beside).most_common(1)[0][0],
                        size, max([y - min(i.middle - i.half for i in over), max(i.middle + i.half for i in under) - y]),
                        "".join(i.plain for i in over + under))
            under = over + under
        gone = set(map(id, under))
        items = [i for i in items if id(i) not in gone] + [new]
        made = [m for m in made if id(m) not in gone] + [new]
    return items, made


def _letters(text: str) -> str:
    return re.sub(r"[\W_]", "", _JUNK.sub(" ", text))


def _sentence_root(text: str, line: List[_Item], root: _Item) -> Optional[str]:
    """`text` with the root sign in front of its number; the words printed around it show the place."""
    left = _letters("".join(i.plain for i in line if i.x1 <= root.x0 + 8))[-30:]
    right = _letters("".join(i.plain for i in line if i.x0 >= root.x1 - 1))[:15]
    inner = _letters(root.plain)
    if len(left) < 6 or not inner:
        return None

    def spread(letters: str) -> str:
        return r"(?:[\W_]|<[^>]{1,20}>){0,12}?".join(map(re.escape, letters))

    places = list(re.finditer(rf"(?P<left>{spread(left)})(?P<gap>[\W_]{{1,12}}?)(?P<in>{spread(inner)})"
                              + (rf"(?=[\W_]{{0,12}}{spread(right)})" if right else ""), text))
    if len(places) != 1:
        return None
    what = root.tex[len("\\sqrt{"):-1]
    if not re.fullmatch(r"\w+(?:[.,]\d+)?", what):
        what = "(" + re.sub(r"[_^]\{([^{}]*)\}", r"\1", what) + ")"
    return text[:places[0].start("in")] + "\u221a" + what + text[places[0].end("in"):]


def _whole_formula(text: str, line: List[_Item]) -> Optional[str]:
    """`text` with the formula in place of the lines that hold exactly its characters."""
    want = Counter(_letters("".join(i.plain for i in line)))
    if sum(want.values()) < 3:
        return None
    rows, best = text.split("\n"), None
    have = [Counter(_letters(r)) for r in rows]
    for first in range(len(rows)):
        total: Counter = Counter()
        for last in range(first, min(len(rows), first + 14)):
            total += have[last]
            if total == want and have[first] and (best is None or last - first < best[1] - best[0]):
                best = (first, last)
            if sum(total.values()) >= sum(want.values()):
                break
    if best is None or any(rows[r].lstrip().startswith("|") for r in range(best[0], best[1] + 1)):
        return None
    first, last = best
    if "Start of picture text" in "".join(rows[max(0, first - 1):first]) and "End of picture text" in rows[min(last + 1, len(rows) - 1)]:
        first, last = first - 1, last + 1
    return "\n".join(rows[:first] + ["$" + _tex(line) + "$"] + rows[last + 1:])


def write_formulas(text: str, page) -> str:
    """`text` (Markdown of the page) with the fractions and roots of the page written out."""
    strokes = _strokes(page)
    if not strokes or len(strokes) > 80:
        return text
    items, made = _join(_characters(page), strokes)
    done: set = set()
    for item in sorted(made, key=lambda i: (round(i.middle), i.x0)):
        if id(item) in done:
            continue
        line = sorted((i for i in items if abs(i.base - item.base) <= 0.6 * item.size or i is item), key=lambda i: i.x0)
        together = [i for i in line if any(i is m for m in made)]
        done |= set(map(id, together))
        words = re.findall(r"[^\W\d_]{4,}", _tex([i for i in line if not any(i is m for m in made)] or [item]))
        new = None
        if not words:
            new = _whole_formula(text, line)
        elif all(m.tex.startswith("\\sqrt") for m in together):
            new = text
            for root in together:
                new = new and _sentence_root(new, line, root)
        if new:
            text = new
        else:
            print(f"Warning: formula on page {page.number + 1} kept as read: {_tex(line)[:120]!r}")
    return text
