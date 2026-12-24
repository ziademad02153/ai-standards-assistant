"""PDF -> per-page Markdown text, in parallel.

Kept free of heavy imports (no ChromaDB / Ollama) on purpose: worker processes
import this module, and each one must start fast and must not open the vector DB.

Speed notes (measured on a 212-page standard): pymupdf4llm's layout analysis costs
~1 s/page and is what keeps table rows intact, so it stays on. Pages are
extracted in groups of 8 (one call per group is ~1.8x faster than one per page).
Extra worker processes are optional (PHOTONX_EXTRACT_WORKERS) but did not help.
"""
from __future__ import annotations

import functools
import os
import re
import subprocess
import tempfile
import threading
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from typing import TYPE_CHECKING, Callable, List, Optional, Sequence, Tuple

if TYPE_CHECKING:
    import numpy as np

import pymupdf as fitz

try:
    import pymupdf4llm  # type: ignore
except ImportError:  # optional: falls back to plain text
    pymupdf4llm = None

from . import config, formula_text

OCR_THRESHOLD = 80
GROUP_SIZE = 8  # pages per work unit
FITZ_LOCK = threading.RLock()  # PyMuPDF must not be used by two threads at once: every use inside the site holds this
_BUNDLED_TESSERACT = Path(__file__).resolve().parent.parent / "tesseract-ocr" / "tesseract.exe"


def _toc_title(title: str) -> str:
    # Some PDFs store bookmark titles with octal escapes ('Fran\\347ais' for 'Français').
    title = re.sub(r"\\(\d{3})", lambda m: chr(int(m.group(1), 8)), title or "")
    return title.strip().casefold()


_EN_WORDS = frozenset("the of and to in is for be shall with or on by as are this that which".split())
_FR_WORDS = frozenset("le la les des du de et est pour doit sont dans une un par sur au aux qui".split())


def _page_language(text: str) -> str:
    """'en', 'fr' or '' (too little text to tell), from common function words."""
    words = re.findall(r"[a-zàâçéèêëîïôûùüÿœ]+", text.casefold())
    if len(words) < 40 or is_garbled(text):
        return ""
    en = sum(w in _EN_WORDS for w in words)
    fr = sum(w in _FR_WORDS for w in words)
    if en == fr:
        return ""
    return "en" if en > fr else "fr"


def _language_range(doc: "fitz.Document") -> Tuple[int, int]:
    """Bilingual IEC PDFs without bookmarks: drop a French block at the end or start."""
    return _english_part([_page_language(doc.load_page(i).get_text("text") or "") for i in range(doc.page_count)])


def _english_part(langs: List[str]) -> Tuple[int, int]:
    known = [(i, l) for i, l in enumerate(langs) if l]
    # Decide only when most pages are readable text (scanned or broken-text PDFs give too
    # few known pages, and a guess from a handful of pages could drop real content).
    if len(known) < 0.6 * len(langs) or not any(l == "fr" for _, l in known):
        return 0, len(langs)

    def mostly_fr(items) -> bool:
        return len(items) >= 5 and sum(l == "fr" for _, l in items) >= 0.8 * len(items)

    start, end = 0, len(langs)
    for k in range(1, len(known)):  # first page from which the rest is French
        if known[k][1] == "fr" and mostly_fr(known[k:]) and not mostly_fr(known[:k]):
            end = known[k][0]
            break
    for k in range(len(known) - 1, 0, -1):  # last page up to which everything is French
        if known[k - 1][1] == "fr" and mostly_fr(known[:k]) and known[k][0] < end:
            start = known[k][0]
            break
    return start, end


def preferred_page_range(doc: "fitz.Document") -> Tuple[int, int]:
    """The English part of the PDF: the clean English section of IEC commented-version
    and bilingual PDFs (from bookmarks, else from the language of the pages)."""
    toc = doc.get_toc(simple=True)
    start_page, end_page = 0, doc.page_count
    found = False
    for _level, title, one_based_page in toc:
        if _toc_title(title) in {"international standard", "english"}:
            start_page = max(0, one_based_page - 1)
            found = True
            break
    for _level, title, one_based_page in toc:
        if one_based_page - 1 > start_page and _toc_title(title) in {"français", "francais"}:
            end_page = max(start_page, one_based_page - 1)
            found = True
            break
    if found:
        return start_page, end_page
    return _language_range(doc)


def ocr_page(page: "fitz.Page") -> str:
    configured = os.environ.get("PHOTONX_TESSERACT_CMD", "").strip()
    executable = Path(configured) if configured else _BUNDLED_TESSERACT
    if not configured and not executable.is_file():
        return ""
    command = str(executable) if configured else str(executable.resolve())
    try:
        pixmap = page.get_pixmap(dpi=300)
        with tempfile.TemporaryDirectory() as temp_dir:
            image_path = Path(temp_dir) / "page.png"
            output_base = Path(temp_dir) / "page"
            pixmap.save(str(image_path))
            subprocess.run(
                [command, str(image_path), str(output_base), "--oem", "1", "--psm", "6", "-l", "eng"],
                cwd=str(executable.parent) if not configured else None,
                check=True, capture_output=True, timeout=60,
            )
            return output_base.with_suffix(".txt").read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        print(f"Warning: OCR executable or output was not found for {command}; page skipped.")
    except subprocess.TimeoutExpired:
        print(f"Warning: Tesseract timed out while reading a PDF page with {command}.")
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or b"").decode("utf-8", errors="replace").strip()
        print(f"Warning: Tesseract could not read a PDF page: {detail or exc.returncode}")
    except OSError as exc:
        print(f"Warning: OCR could not be run for a PDF page: {exc}")
    return ""


_STOP = _EN_WORDS | _FR_WORDS


def is_garbled(text: str) -> bool:
    """A text layer that exists but is unreadable (broken font encoding, e.g. 'afr]pfSramfSd')."""
    words = re.findall(r"[A-Za-zÀ-ÿ]+", text)
    if len(words) < 60:
        return False
    stop = sum(w.casefold() in _STOP for w in words) / len(words)
    odd = sum(1 for ch in text if not (ch.isascii() or ch.isalpha() or ch.isspace() or ch in "°±×–—’‘“”µΩ≤≥·•€§")) / max(len(text), 1)
    clusters = sum(bool(re.search(r"[bcdfghjklmnpqrstvwxz]{5,}", w.casefold())) for w in words) / len(words)
    return stop < 0.02 and (odd > 0.03 or clusters > 0.08)


def is_scan_with_hidden_text(page: "fitz.Page") -> bool:
    """A scanned page image with someone else's OCR laid invisibly over it. That hidden text looks fine
    but misreads values ('7 min' printed as '1 min' on the page), so the image itself is read instead."""
    area = abs(page.rect.get_area()) or 1
    if not any(abs(fitz.Rect(i["bbox"]).get_area()) > 0.7 * area for i in page.get_image_info()):
        return False
    total = hidden = 0
    for span in page.get_texttrace():
        total += len(span["chars"])
        hidden += len(span["chars"]) if span["type"] == 3 else 0
    return total > 0 and hidden > 0.8 * total


def needs_ocr(page: "fitz.Page") -> bool:
    """The page has no text of its own that can be used: it is read as a picture."""
    plain = page.get_text("text") or ""
    return len(plain.strip()) < OCR_THRESHOLD or is_garbled(plain) or is_scan_with_hidden_text(page)


class OcrUnavailable(RuntimeError):
    """The model server cannot be reached: indexing must stop, not save a standard with missing pages."""


# Scanned pages are read by a vision OCR model on the Ollama server (no local install needed).
OCR_MODEL = config.OCR_MODEL
# Plain OCR keeps tables as Markdown tables (measured: faster than the grounding prompt,
# which glued table cells together).
OCR_PROMPT = "<image>\nFree OCR."
_OCR_TAGS = re.compile(r"<\|ref\|>(.*?)<\|/ref\|>\s*<\|det\|>.*?<\|/det\|>", re.S)


# Real tags only: "700 W <P <= 1 000 W | P> 1 000 W" is a table heading, not a tag.
_HTML_TAG = re.compile(
    r"</?(?:table|thead|tbody|tfoot|tr|td|th|caption|br|hr|p|b|i|u|em|strong|sub|sup|div|span|center|img|figure|"
    r"figcaption|ul|ol|li|h[1-6])(?:\s+[a-z-]+\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+))*\s*/?>")


def _clean_ocr(raw: str) -> str:
    text = _OCR_TAGS.sub(lambda m: m.group(1) if m.group(1).strip() not in {"image", "figure"} else "", raw or "")
    text = re.sub(r"<\|/?(?:ref|det|grounding)\|>", "", text)
    text = re.sub(r"^\w+\[\[\d+, ?\d+, ?\d+, ?\d+\]\]\s*$", "", text, flags=re.M)  # layout boxes
    text = _HTML_TAG.sub("", text)
    text = re.sub(r"\\[()\[\]]", "", text)  # LaTeX delimiters \( \) around units
    text = re.sub(r"(?<!\\)\\ |(?<=\d)\\,(?=\d{3}(?!\d))", " ", text)  # "4\ 000" and "4\,000" are 4 000
    text = re.sub(r"(?<=\d)-\s(?=\d)", "-", text)  # '61000- 4- 2' -> '61000-4-2' 
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def ocr_page_vision(page: "fitz.Page") -> str:
    """OCR one page image with the server's vision model; '' if the model could not read this page.
    Some tables make the model repeat itself until the server gives up; the same page at another
    picture size is then read correctly."""
    if is_blank(page):
        return ""
    best = ""
    for side in (1600, 1900, 1300):
        text = _ocr_picture(page, side)
        short = drop_repeats(text)
        if text.strip() and short == text:
            return text
        if best:
            return max(best, short, key=len)  # stuck twice: a page of drawings. What it read before is kept, once
        best = short
    return best


def _is_stuck(text: str) -> bool:
    """The reader is writing the same piece over and over at the end of `text`."""
    tail = re.sub(r"[ \t]+", " ", text[-6000:])
    end = tail[-30:]
    if len(tail) >= 800 and not re.search(r"\w", tail[-800:]):
        return True  # only empty cells
    before = tail.rfind(end, 0, -1)
    period = len(tail) - 30 - before
    if before < 0 or period > 1300:
        return False
    # a heading repeated for nine product sizes is still a real table
    size = max(10 * period, 700) if period <= 300 else 3 * period
    return len(tail) >= size + period and tail[-size:] == tail[-size - period:-period]


def drop_repeats(text: str) -> str:
    """`text` without the endless repeats the reader sometimes adds on pages full of drawings."""
    text = re.sub(r"(\S.{0,398}?)\1{8,}", lambda m: m.group(1) if len(m.group(0)) >= 600 and re.search(r"\w", m.group(1))
                  else m.group(0), text)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.split("\n")]
    out, original, i = [], text.split("\n"), 0
    while i < len(lines):
        for period in range(1, 26):
            n = i
            while n + period < len(lines) and lines[n + period] == lines[n]:
                n += 1
            if n - i >= (7 if period < 5 else 3) * period and any(re.search(r"\w", ln) for ln in lines[i:i + period]):
                out += original[i:i + period]
                i = n + period
                break
        else:
            out.append(original[i])
            i += 1
    return "\n".join(out)


def is_blank(page: "fitz.Page") -> bool:
    """Nothing printed on the page (a faint watermark does not count)."""
    pix = page.get_pixmap(dpi=40, colorspace=fitz.csGRAY)
    return sum(1 for v in pix.samples if v < 128) < 0.0001 * pix.width * pix.height


def _ocr_picture(page: "fitz.Page", side: int) -> str:
    """One try: the page as a picture whose long side is `side` pixels."""
    zoom = min(2.5, side / max(page.rect.width, page.rect.height))
    return _ocr_png(page.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).tobytes("png"), page.number + 1)


def _ocr_png(png: bytes, page_label: int) -> str:
    import base64
    import json
    import time
    import urllib.error
    import urllib.request

    body = json.dumps({
        "model": OCR_MODEL, "prompt": OCR_PROMPT, "stream": True,
        "images": [base64.b64encode(png).decode()],
        "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 6000},
    }).encode()
    # Like ollama_client: asked directly, never through an internet proxy that Windows may have on a company computer
    ask = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
    for wait in (5, 20, 60, 180, 300, None):  # the server is shared: an outage of some minutes must not end the indexing
        req = urllib.request.Request(f"{config.OLLAMA_HOST}/api/generate", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            parts: List[str] = []
            try:  # a stuck server takes a call and never answers it; this one it answers at once, whatever it is reading
                ask(f"{config.OLLAMA_HOST}/api/version", timeout=15).close()
            except urllib.error.HTTPError as exc:
                raise OSError(f"the AI server is not ready: {exc!r}") from exc
            with ask(req, timeout=600) as r:
                for row in r:
                    reply = json.loads(row)
                    if reply.get("error"):
                        print(f"Warning: vision OCR failed for page {page_label}: {reply['error']}")
                        return ""
                    parts.append(reply.get("response", ""))
                    if reply.get("done"):
                        return _clean_ocr("".join(parts))
                    if len(parts) % 40 == 0 and _is_stuck("".join(parts)):
                        return _clean_ocr("".join(parts))  # closing the connection stops the server too
            raise OSError("the reply was cut")
        except urllib.error.HTTPError as exc:  # the server answered: only this page failed
            print(f"Warning: vision OCR failed for page {page_label}: {exc!r}")
            return ""
        except (OSError, ValueError) as exc:  # connection lost, timeout or a cut reply
            print(f"Warning: model server not reachable while reading page {page_label}: {exc!r}")
            if wait is None:
                raise OcrUnavailable(
                    f"The AI server stopped answering at page {page_label}. The pages read so far are kept; "
                    "press Reindex to continue.") from exc
            time.sleep(wait)
    return ""


def _grey_picture(page: "fitz.Page") -> "np.ndarray":
    import numpy as np

    pix = page.get_pixmap(dpi=200, colorspace=fitz.csGRAY)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]


def _repair_tables(page: "fitz.Page", text: str) -> str:
    """Tables of a scanned page: every value in the column it is printed in, one heading row that fits the columns,
    one row for each printed line of limits (see table_grid)."""
    if "|" not in text:
        return text
    from . import table_grid

    picture = functools.lru_cache(maxsize=1)(lambda: _grey_picture(page))
    try:
        text = table_grid.values_in_their_columns(table_grid.join_broken_rows(text), picture)
        return table_grid.split_stacked_rows(table_grid.straight_headings(text, picture))
    except Exception as exc:  # noqa: BLE001 - the text as it was read is still there
        print(f"Warning: tables of page {page.number + 1} kept as read: {exc!r}")
        return text


def _reread_merged_tables(page: "fitz.Page", text: str, seen: List[PrintedLine], left_out: List[Tuple[float, float, str]]) -> str:
    """Tables with merged cells are read a second time from a picture without merged cells (see table_grid)."""
    if text.count("\n|") < 2:
        return text
    from . import table_grid

    grey = _grey_picture(page)

    def read(picture: "np.ndarray") -> str:
        """The table as the vision model reads it. When it fills the whole picture, the model sometimes writes all its words
        in one line without cells; with a white margin around it, the same table is read as a table."""
        import numpy as np

        said = ""
        for shown in (picture, np.pad(picture, 60, constant_values=255)):
            h, w = shown.shape
            said = _ocr_png(fitz.Pixmap(fitz.csGRAY, w, h, shown.tobytes(), 0).tobytes("png"), page.number + 1)
            if re.search(r"(?m)^\s*\|", said):
                break
        return said

    def printed(top: float, bottom: float) -> str:
        return " ".join(ln for ln in seen if top - 0.005 <= ln.top and ln.bottom <= bottom + 0.005)

    try:
        return table_grid.replace_merged_tables(text, grey, read, left_out, printed)
    except OcrUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - the first reading is still there
        print(f"Warning: merged tables of page {page.number + 1} kept as first read: {exc!r}")
        return text


def _read_lost_lines(page: "fitz.Page", text: str, seen: List[PrintedLine], tables: Sequence[Tuple[float, float, str]] = ()) -> str:
    """Lines the vision model left out (a table's title, a list of symbols, the key of a drawing) and the second reader
    sees: the strip of the page that holds them is read once more by itself and put where it is printed (see lost_lines).
    `tables`: the tables of the page that the vision model only wrote when it was shown them alone."""
    from . import lost_lines

    try:
        text = lost_lines.code_lists(text, seen)
        for top, bottom, table in tables:
            text = lost_lines.add_table(text, table, seen, top, bottom)
        text = lost_lines.put_titles_back(text, seen)
        for top, bottom, numbers in lost_lines.strips(lost_lines.lost_lines(text, seen), seen):
            sheet = page.rect
            strip = fitz.Rect(sheet.x0, sheet.y0 + (top - 0.012) * sheet.height, sheet.x1, sheet.y0 + (bottom + 0.012) * sheet.height)
            zoom = min(3.0, 1600 / max(strip.width, strip.height))
            piece = drop_repeats(_ocr_png(page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=strip).tobytes("png"), page.number + 1))
            text = lost_lines.put_back(text, piece, seen, numbers)
        return text
    except OcrUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - the first reading is still there
        print(f"Warning: lost lines of page {page.number + 1} not read again: {exc!r}")
        return text


def _exact_tables(page: "fitz.Page", text: str) -> str:
    """Ruled tables of a PDF with real text, written from the lines and words of the PDF itself (see table_text)."""
    from . import table_text

    try:
        return table_text.exact_tables(text, page)
    except Exception as exc:  # noqa: BLE001 - the first reading is still there
        print(f"Warning: tables of page {page.number + 1} kept as first read: {exc!r}")
        return text


class PrintedLine(str):
    """A line as the second reader sees it, with the place where it is printed (0 = top or left edge of the picture,
    1 = bottom or right edge)."""
    top = bottom = left = right = 0.0


def _picture_text(text: str) -> str:
    """The words inside a drawing on one line, without the codes the layout reader writes around them."""
    text = re.sub(r"(?s)<!-- Start of picture text -->(.*?)<!-- End of picture text -->",
                  lambda m: re.sub(r"\s*(?:<br>\s*)+(?=\S)", "; ", m.group(1)).replace("<br>", ""), text)
    return re.sub(r"<!-- (?:Start|End) of picture text -->", "", text)


def _drawn_formulas(page: "fitz.Page", text: str) -> str:
    """Fractions and roots of a PDF with real text, whose bars are drawn as lines (see formula_text)."""
    try:
        return formula_text.write_formulas(text, page)
    except Exception as exc:  # noqa: BLE001 - the first reading is still there
        print(f"Warning: formulas of page {page.number + 1} kept as first read: {exc!r}")
        return text


def _second_reader(page: "fitz.Page") -> List[PrintedLine]:
    """The page's lines as read by the reader built into Windows; [] where it is not available."""
    return _read_picture(page.get_pixmap(dpi=200, colorspace=fitz.csGRAY)) if os.name == "nt" else []


def _read_picture(pixmap: "fitz.Pixmap") -> List[PrintedLine]:
    """The lines of a picture (of this library or of Pillow), read by Windows."""
    if os.name != "nt":
        return []
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            picture = Path(temp_dir).resolve() / "page.png"
            pixmap.save(str(picture))
            run = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                 str(Path(__file__).with_name("winocr.ps1")), "-Picture", str(picture)],
                capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = []
        for row in run.stdout.decode("utf-8", errors="replace").splitlines() if run.returncode == 0 else []:
            *place, text = row.lstrip("\ufeff").split("\t", 4)
            top, bottom, left, right = map(int, place)
            line = PrintedLine(text)
            line.top, line.bottom = top / pixmap.height, bottom / pixmap.height
            line.left, line.right = left / pixmap.width, right / pixmap.width
            lines.append(line)
        return lines
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Warning: second reader not available: {exc!r}")
        return []


def _readable(lines: List[str]) -> int:
    """How many words and decimal numbers were recognised."""
    return len(re.findall(r"(?<![A-Za-z])[A-Za-z]{4,}(?![A-Za-z])|(?<!\d)\d+[.,]\d+(?!\d)", "\n".join(lines)))


def _turn_upright(page: "fitz.Page") -> List[str]:
    """Turns a page printed sideways (wide tables) the right way up, in memory only, and returns its lines as
    the second reader sees them. Read sideways, the vision model invents a table that is not there."""
    lines = _second_reader(page)
    count, start = _readable(lines), page.rotation
    if count >= 25 or os.name != "nt" or is_blank(page):
        return lines
    turned = {}
    for angle in (90, 270):
        page.set_rotation((start + angle) % 360)
        turned[angle] = _second_reader(page)
    best = max(turned, key=lambda a: _readable(turned[a]))
    if _readable(turned[best]) < max(15, 3 * count):
        page.set_rotation(start)
        return lines
    page.set_rotation((start + best) % 360)
    return turned[best]


def _stacked_places(page: "fitz.Page") -> List[Tuple[float, float, float, float]]:
    """Where a scanned page shows two small numbers on top of each other within a line of text (+4 over 0): ink
    that stands out above and below the characters on both sides of it. (top, bottom, end of the character
    before it, right) in points: the signs stand between that character and the numbers."""
    import numpy as np
    from scipy import ndimage

    scale = 2.0
    pm = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY)
    ink = np.frombuffer(pm.samples, np.uint8).reshape(pm.h, pm.stride)[:, :pm.w] < 150
    found = ndimage.find_objects(ndimage.label(ink, structure=np.ones((3, 3)))[0])
    if not found:
        return []
    boxes = np.array([(ys.start, ys.stop, xs.start, xs.stop) for ys, xs in found], float) / scale
    high, wide = boxes[:, 1] - boxes[:, 0], boxes[:, 3] - boxes[:, 2]
    stacks = [tuple(b) for b in boxes[(high > 11) & (high < 16.2) & (wide > 2.5) & (wide < 12)]]  # the two touch
    small = boxes[(high > 2.8) & (high < 8.6) & (wide > 1) & (wide < 9)]
    for a in small:
        gap = small[:, 0] - a[1]
        shared = np.minimum(small[:, 3], a[3]) - np.maximum(small[:, 2], a[2])
        for b in small[(gap > -0.8) & (gap < 4) & (shared > 0.5 * np.minimum(small[:, 3] - small[:, 2], a[3] - a[2]))]:
            if 11 < b[1] - a[0] < 16.2 and abs((b[1] - b[0]) - (a[1] - a[0])) < 1.6:
                stacks.append((a[0], b[1], min(a[2], b[2]), max(a[3], b[3])))
    text = boxes[(high > 4.4) & (high < 10) & (wide > 1.5) & (wide < 12)]
    centre = (text[:, 0] + text[:, 1]) / 2
    places: List[Tuple[float, float, float, float]] = []
    seen: List[Tuple[float, float]] = []
    for top, bottom, left, right in stacks:
        line = (np.abs(centre - (top + bottom) / 2) < 2.6) & (text[:, 0] > top + 0.8) & (text[:, 1] < bottom - 0.8)
        before, after = left - text[line][:, 3], text[line][:, 2] - right
        near = before[(before > -0.5) & (before < 17)]
        if near.size and ((after > -0.5) & (after < 17)).any() and not any(abs(t - top) < 4 and abs(x - left) < 9 for t, x in seen):
            seen.append((top, left))
            places.append((float(top), float(bottom), float(left - near.min()), float(right)))
    return places


def _number_after(read: str, before: str) -> Tuple[str, str]:
    """(sign, digits) that stand right after `before` in a reading: ("... temperature -5 oc;", "... temperature") gives
    ("\u2212", "5"); ("", "") when the reading does not start with those words."""
    want = _norm(before)
    end = next((i for i in range(len(read) + 1) if _norm(read[:i]) == want), None) if len(want) >= 6 else None
    m = None if end is None else re.match(r"\s*([+\-\u2212\u2013\u2014]?)\s?([\dOo]{1,3}(?:[.,]\d+)?)(?!\S)", read[end:])
    return (re.sub(r"[-\u2013\u2014]", "\u2212", m.group(1)), re.sub(r"[Oo]", "0", m.group(2))) if m else ("", "")


def _scan_tolerances(page: "fitz.Page") -> List[Tuple[str, str, str]]:
    """Tolerances of a scanned page: (words before, "+4", "0"). Both readers take the two small numbers for one, or
    leave them out; so each of the two is put into the line by itself, in normal size, and read there."""
    import numpy as np
    from scipy import ndimage

    def pixels(x0: float, y0: float, x1: float, y1: float, dpi: int) -> "np.ndarray":
        pm = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY, clip=fitz.Rect(x0, y0, x1, y1))
        return np.frombuffer(pm.samples, np.uint8).reshape(pm.h, pm.stride)[:, :pm.w]

    def cut(*where) -> "np.ndarray":
        """This part of the page without the empty space at its sides, thin strokes as dark as thick ones."""
        part = pixels(*where)
        used = np.where(part.min(axis=0) < 140)[0]
        part = part[:, max(0, used[0] - 1):used[-1] + 2] if used.size else part[:, :1]
        return (np.clip((part.astype(float) - 60) / 150, 0, 1) ** 2 * 255).astype(np.uint8)

    def read(parts: list, gap: int) -> str:
        high = max(p.shape[0] for p in parts)
        picture, x = np.full((high + 120, sum(p.shape[1] + gap for p in parts) + 80), 255, np.uint8), 40
        for part in parts:
            y = 60 + (high - part.shape[0]) // 2
            picture[y:y + part.shape[0], x:x + part.shape[1]] = part
            x += part.shape[1] + gap
        lines = _read_picture(fitz.Pixmap(fitz.csGRAY, picture.shape[1], picture.shape[0], picture.tobytes(), False))
        return " ".join(ln.strip("\ufeff \t") for ln in lines).strip()

    def printed_sign(*where) -> str:
        """The sign in front of the number by its shape: the reader leaves out a thin one. The upright stroke of a
        faint plus only shows when light grey counts as ink too, so the tallest shape found decides."""
        part, shapes = pixels(*where, 300), [0.0]
        for grey in (140, 190, 215):
            ink = [(xs.start * 0.24, (xs.stop - xs.start) * 0.24, (ys.stop - ys.start) * 0.24)
                   for ys, xs in ndimage.find_objects(ndimage.label(part < grey, structure=np.ones((3, 3)))[0])]
            number = max((x for x, wide, high in ink if high > 4.4), default=0)
            shapes += [high / wide for x, wide, high in ink if x < number - 1 and 2 < wide < 5.6 and high < 5]
        return "+" if 0.7 < max(shapes) < 1.4 else "\u2212" if 0 < max(shapes) < 0.45 else ""

    found = []
    for top, bottom, left, right in _stacked_places(page):
        middle, results = (top + bottom) / 2, []
        halves = [(left + 0.4, top - 0.7, right + 0.6, middle + 0.1), (left + 0.4, middle - 0.1, right + 0.6, bottom + 0.7)]
        signs = [printed_sign(*half) for half in halves]
        for dpi, gap in ((200, 8), (300, 14), (240, 9)):  # this reader is sensitive to the size of the picture
            line, unit = cut(36, top - 3, left + 0.4, bottom + 3, dpi), cut(right + 0.6, top - 3, right + 24, bottom + 3, dpi)
            before, numbers = read([line], gap), []
            for half, sign in zip(halves, signs):
                seen, digits = _number_after(read([line, cut(*half, dpi * 5 // 4), unit], gap), before)
                numbers.append((seen or sign) + digits if digits and (not seen or not sign or seen == sign) else "")
            if all(numbers) and _is_tolerance(*numbers):
                results.append((before, *numbers))
        if results and len({r[1:] for r in results}) == 1:
            found.append(results[0])
    return found


def _is_tolerance(top: str, bottom: str) -> bool:
    """+4 over 0: at least one has a sign, and the upper one is the higher one ("\u22121 over 2" is a fraction)."""
    def value(number: str) -> float:
        return float(re.sub(r"[\u2212\u2013]", "-", number).replace(",", "."))
    return any(n[0] in "+-\u2212\u2013" for n in (top, bottom)) and value(top) > value(bottom)


def write_scan_tolerances(page: "fitz.Page", text: str) -> str:
    """Puts the tolerances of a scanned page into its text, "... temperature (+0 / \u22125) \u00b0C"."""
    try:
        for before, top, bottom in _scan_tolerances(page):
            for length in (20, 45):  # more words only where the last few come twice ("... ambient temperature")
                tail = r"[\W_]*".join(re.findall(r"[^\W_]", before)[-length:])
                spots = list(re.finditer(rf"(?P<left>{tail})(?P<junk>[\s\d_*$+\-\u2212\u2013^{{}}/().,]{{0,40}}?)(?P<unit>\u00b0\s?C|\\?%|(?:K|mm|cm|m|kV|V|mA|A|W|Hz|N|kPa|Pa|s|min|h)\b)", text))
                if len(spots) < 2:
                    break
            if len(spots) != 1:
                print(f"Warning: tolerance not placed on page {page.number + 1}: {before[-40:]!r} {top} / {bottom}")
                continue
            spot = spots[0]
            if [n.replace("-", "\u2212") for n in re.findall(r"[+\-\u2212\u2013]?\d+(?:[.,]\d+)?", spot.group("junk"))][-2:] != [top, bottom]:
                text = f"{text[:spot.end('left')]} ({top} / {bottom}) {text[spot.start('unit'):]}"
        return text
    except Exception as exc:  # noqa: BLE001 - a repair must never break extraction
        print(f"Warning: tolerances on page {page.number + 1} not checked: {exc!r}")
        return text


def missed_text(text: str, lines: List[str]) -> List[str]:
    """Sentences a second reader sees on the page that `text` does not have. The vision model keeps only
    the title of some drawings and leaves out the notes printed around them."""
    def words(t: str) -> List[str]:
        return [w.casefold() for w in re.findall(r"[A-Za-z]{4,}", re.sub(r"\\[a-z]+", " ", t))]

    known = words(text)
    have, pairs, out, run = set(known), set(zip(known, known[1:])), [], []

    def missing(w: List[str]) -> bool:
        """Most of the words are not on the page, or the words are there but never next to each other."""
        near = list(zip(w, w[1:]))
        return sum(x in have for x in w) < 0.5 * len(w) or (len(near) >= 4 and sum(x in pairs for x in near) < 0.2 * len(near))

    def close() -> None:
        joined = " ".join(run)
        # Whole sentences only: a loose table cell from the weaker reader could bring a wrong number.
        sentence = re.search(r"\b(?:is|are|has|have|shall|should|may|can|must|will|appl(?:y|ies))\b", joined, re.I)
        if sentence and any(len(words(ln)) >= 5 for ln in run) and len(re.findall(r"[A-Za-z]{2,}", joined)) >= 8:
            out.append(joined)
        run.clear()

    for line in (ln.strip() for ln in lines):
        w = words(line)
        if (w and missing(w)) or (run and not w and len(line) > 3):
            line = re.sub(r"\b[Oo], ?(?=\d)", "0,", line)  # "O, 7 mm" is 0,7 mm
            run.append(re.sub(r"\bI (?=(?:mm|cm|m|kHz|MHz|min|s|h)\b)", "1 ", line))  # "I m" is 1 m
        else:
            close()
    close()
    return [t for t in out if not re.search(r"all rights|registered trade|licen[sc]ed copy", t, re.I)
            and not re.search(r"[a-z]\d+[a-z]", t)]  # "responsi01e": the picture was too poor for this reader


def drawing_text(text: str, lines: List[str]) -> str:
    """The words inside a drawing (a flow chart's boxes, the labels of a test set-up) when `text` holds
    little more than the drawing's title; '' for an ordinary page."""
    def words(t: str) -> List[str]:
        return [w.casefold() for w in re.findall(r"[A-Za-z]{3,}", t)]

    have = set(words(text))
    seen = words(" ".join(lines))
    lost = sum(w not in have for w in seen)
    if lost < 12 or lost < 0.4 * len(seen):
        return ""
    boxes = [ln.strip() for ln in lines if any(w not in have for w in words(ln)) and ln.strip() != "IEC"
             and not re.search(r"©|@ ?IEC|0 IEC|\bIEC \d{4}$|[a-z]\d+[a-z]", ln)]
    return "Words printed inside the drawing on this page (their order may differ): " + " / ".join(boxes)


def annex_heading(text: str, lines: List[str]) -> str:
    """'Annex ZG' when the second reader sees it at the top of the page and `text` does not have it: the vision
    model leaves out a heading printed next to an amendment mark. Without the heading, everything after it
    would be counted as part of the annex before."""
    top = [ln.strip("\ufeff \t") for ln in lines if ln.strip("\ufeff \t")][:6]
    for line, following in zip(top, top[1:]):
        m = re.match(r"^\W*((?:National )?Annex ([A-Z]{1,2}))\W*$", line)
        if m and re.match(r"^\W*(?:normative|informative)\W*$", following) \
                and not re.search(rf"^\W*(?:National )?Annex {m.group(2)}\b", text, re.M | re.I):
            return m.group(1)
    return ""


def _ocr_cache_path(cache_key: str, page_no: int) -> Optional[Path]:
    if not cache_key:
        return None
    return config.DATA_DIR / "ocr_cache" / cache_key / f"{page_no}.md"


def spaced_thousands(text: str, lines: List[str]) -> str:
    """"1,000 MHz" where the page prints "1 000": the comma is the decimal sign of these standards, so it stays only
    where the second reader sees it too ("3,605 kWh")."""
    number, read = re.compile(r"(?<![\d,.])[1-9]\d{0,2}(?:,\d{3})+(?![\d,])"), " ".join(lines)

    def seen(value: str, mark: str) -> bool:
        return bool(re.search(r"(?<![\d.,])" + mark.join(value.split(",")) + r"(?!\d)", read))

    values = set(number.findall(text))
    spaced = {v for v in values if seen(v, r"\s?") and not seen(v, r"\s?[.,]\s?")}
    if spaced and not any(seen(v, r"\s?[.,]\s?") for v in values):
        spaced = values
    return number.sub(lambda m: m.group().replace(",", " ") if m.group() in spaced else m.group(), text)


_UNIT = r"\s?(?:[mk\u00b5\u03bc]?m|[kM]?Hz|[mk]?[VAW]|kg|g|kWh|Nm|N|Pa|K|\u00b0C|%|s|min|h|times)\b"


def printed_decimals(text: str, lines: List[str]) -> str:
    """"0.15 MHz" where the page prints "0,15": a value in a table or before a unit gets the sign that the second reader
    sees in it, or in the other values of the page when it did not read this one. Clause numbers are left alone."""
    read = " ".join(lines)
    number = r"(?<![\w.,-])(\d+)\.(\d+)(?![\d.])"
    values = [re.compile(number + ("" if row.lstrip().startswith("|") else rf"(?={_UNIT})")) for row in text.split("\n")]

    @functools.lru_cache(maxsize=None)
    def commas(whole: str, part: str) -> int:
        """How much more often the number is seen with a comma than with a point."""
        with_comma, with_point = (len(re.findall(rf"(?<![\d.,]){whole}\s?{re.escape(mark)}\s?{part}(?!\d)", read)) for mark in ",.")
        return with_comma - with_point

    found = [commas(*m.groups()) for row, value in zip(text.split("\n"), values) for m in value.finditer(row)]
    page = sum(n > 0 for n in found) >= 2 and not any(n < 0 for n in found)

    def printed(m: "re.Match") -> str:
        more = commas(*m.groups())
        return f"{m.group(1)},{m.group(2)}" if more > 0 or (page and more == 0) else m.group()

    return "\n".join(value.sub(printed, row) for row, value in zip(text.split("\n"), values))


def ocr_cached(page: "fitz.Page", cache_key: str, page_no: int) -> str:
    """OCR is slow (seconds per page): results are kept per PDF content + page, so
    re-indexing, or the same PDF in another product, never OCRs a page twice."""
    path = _ocr_cache_path(cache_key, page_no)
    if path and path.is_file():
        return path.read_text(encoding="utf-8")
    seen = _turn_upright(page)
    text = ocr_page(page) or ocr_page_vision(page)
    if text.strip() and _page_language(text) != "fr":
        left_out: List[Tuple[float, float, str]] = []
        text = _reread_merged_tables(page, text, seen, left_out)
        text = _read_lost_lines(page, text, seen, left_out)
        text = "\n\n".join(filter(None, [annex_heading(text, seen), text, *missed_text(text, seen)]))
        text = "\n\n".join(filter(None, [text, drawing_text(text, seen)]))
        text = printed_decimals(spaced_thousands(write_scan_tolerances(page, text), seen), seen)
    if path and text.strip():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return text


def extract_group(pdf_path: str, page_numbers: List[int], cache_key: str = "") -> List[Tuple[int, str]]:
    """Extract one group of 0-based pages. Runs inside a worker process.

    A page with no usable text layer (scanned image, a broken font encoding, or a hidden OCR layer
    of unknown quality) is read by OCR instead."""
    done: dict[int, str] = {}
    with fitz.open(pdf_path) as doc:
        for page_no in page_numbers:
            page = doc.load_page(page_no)
            plain = page.get_text("text") or ""
            unusable = is_garbled(plain) or is_scan_with_hidden_text(page)
            if unusable or len(plain.strip()) < OCR_THRESHOLD:
                ocr_text = ocr_cached(page, cache_key, page_no)
                if unusable or len(ocr_text.strip()) > len(plain.strip()):
                    # "class 0I" (zero, capital i) is read as 01 or 0l; there is no such class.
                    ocr_text = re.sub(r"\b([Cc]lass(?:es)?\s+0)[1l]\b", r"\1I", ocr_text)
                    done[page_no] = _pair_ocr_values(_repair_tables(page, ocr_text))
        rest = [p for p in page_numbers if p not in done]  # layout analysis only where the text layer is used
        texts: Optional[List[str]] = None
        if rest and pymupdf4llm is not None:
            try:
                chunks = pymupdf4llm.to_markdown(doc, pages=rest, page_chunks=True, show_progress=False)
                if len(chunks) == len(rest):
                    texts = [(c.get("text", "") or "").translate(formula_text.SYMBOL_FONT) for c in chunks]
            except Exception:  # noqa: BLE001 - fall back to plain text below
                texts = None
        for i, page_no in enumerate(rest):
            page = doc.load_page(page_no)
            if texts is None:
                done[page_no] = (page.get_text("text") or "").translate(formula_text.SYMBOL_FONT)
            else:
                text = _drawn_formulas(page, _write_tolerances(page, _rejoin_value_list(page, texts[i])))
                text = _picture_text(_exact_tables(page, text))
                done[page_no] = text + figure_labels(page, text)
    return [(p, done[p]) for p in page_numbers]


# "- for class II appliances ........ 0,25 mA": a list with its values in a second column. Readers of both
# kinds sometimes print the labels first and the values after them, so a value ends up next to the wrong
# label (0,25 mA under "class 0"). Both repairs below only act when nothing can get lost.
_UNIT = r"(?:mA|kV|mV|V|A|Nm|N|mm|cm|m|J|kHz|MHz|Hz|K|\u00b0C|kW|W|kg|g|ms|min|s|h|%|kPa|MPa|Pa|mT)"
_BARE_VALUE = re.compile(rf"^[\u2264\u2265<>]?\s*\d+(?:[.,]\d+)?\s*{_UNIT}(?:\s+(?:peak|rms))?\s*[;,.]?$")
_STARTS_WITH_VALUE = re.compile(rf"^[\u2264\u2265<>]?\s*\d+(?:[.,]\d+)?\s*{_UNIT}(?![A-Za-z])")
_DASHES = r"\u2013\u2014\u2022\-"  # written for use inside a regex [...]


def _plain_line(line: str) -> str:
    return re.sub(rf"^[\s{_DASHES}]+", "", re.sub(r"<[^>]+>|[*_`#]", "", line)).strip()


def _value_items(page: "fitz.Page") -> List[List[Tuple[str, str]]]:
    """Lists of (label, value) as printed: dash items whose value starts in a second column."""
    rows: List[list] = []
    for w in sorted(page.get_text("words"), key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        yc = (w[1] + w[3]) / 2
        if rows and abs(rows[-1][0] - yc) < 3:
            rows[-1][1].append(w)
        else:
            rows.append([yc, [w]])
    lists: List[List[Tuple[str, str]]] = []
    items: List[dict] = []
    last_y = None

    def close() -> None:
        nonlocal items
        if sum(1 for it in items if it["value"]) >= 2:
            lists.append([(" ".join(it["label"]), " ".join(it["value"])) for it in items])
        items = []

    for yc, words in rows:
        words.sort(key=lambda w: w[0])
        height = max(w[3] - w[1] for w in words)
        if last_y is not None and yc - last_y > 2.2 * height:
            close()
        last_y = yc
        if words[0][4] in ("\u2013", "\u2014", "\u2022", "-") and len(words) > 1:
            split = next((i for i in range(2, len(words)) if words[i][0] - words[i - 1][2] >= 14
                          and _STARTS_WITH_VALUE.match(" ".join(w[4] for w in words[i:]))), None)
            if split is None:
                items.append({"x": words[1][0], "col": None, "label": [w[4] for w in words[1:]], "value": []})
            else:
                items.append({"x": words[1][0], "col": words[split][0], "label": [w[4] for w in words[1:split]],
                              "value": [w[4] for w in words[split:]]})
        elif items and words[0][0] >= items[-1]["x"] - 2:  # second line of the label and/or of the value
            col = items[-1]["col"]
            for w in words:
                items[-1]["value" if col and w[0] >= col - 2 else "label"].append(w[4])
        else:
            close()
    close()
    return lists


def _rejoin_value_list(page: "fitz.Page", md: str) -> str:
    """Rewrite a two-column list from the positions on the page, if the Markdown tore it apart."""
    try:
        lines = md.splitlines()
        if not any(_BARE_VALUE.match(_plain_line(ln)) for ln in lines if not ln.lstrip().startswith("|")):
            return md
        for items in _value_items(page):
            want = sorted(_norm("".join(a + b for a, b in items)))
            starts = [i for i, ln in enumerate(lines) if _norm(_plain_line(ln)) and
                      _norm(items[0][0]).startswith(_norm(_plain_line(ln))[:20])]
            for start in starts:
                got = ""
                for end in range(start, min(start + 6 * len(items) + 6, len(lines))):
                    got += _norm(_plain_line(lines[end]))
                    if len(got) >= len(want):
                        break
                if sorted(got) == want:  # exactly the same characters, only in the printed order
                    lines[start:end + 1] = [f"- {a}: {b}" if b else f"- {a}" for a, b in items]
                    break
        return "\n".join(lines)
    except Exception:  # noqa: BLE001 - a repair must never break extraction
        return md


_SMALL_NUMBER = re.compile(r"\s*\d+(?:[.,]\d+)?\s*")
_SMALL_SIGN = re.compile(r"\s*[+\-\u2212\u2013]\s*")
_MARKS = r"(?:<[^>\n]+>|[_*\s])*"


def _stacked_tolerances(page: "fitz.Page") -> List[Tuple[str, str, str, str]]:
    """Tolerances printed as two small numbers on top of each other, "t" with +4 over 0 and then "\u00b0C":
    (words before, "+4", "0", what follows). Two numbers without any sign are a fraction and stay as they are."""
    spans = [(s["text"], s["size"], s["origin"][1], s["bbox"][0], s["bbox"][2])
             for b in page.get_text("dict")["blocks"] for ln in b.get("lines", []) for s in ln["spans"] if s["text"].strip()]
    small = [s for s in spans if _SMALL_NUMBER.fullmatch(s[0])]
    signs = [s for s in spans if _SMALL_SIGN.fullmatch(s[0])]
    found = []
    for up, size, y, x0, x1 in small:
        for low, size2, y2, a0, a1 in small:
            if not 4 < y2 - y < 1.6 * size or abs(a0 - x0) > 3 or abs(size2 - size) > 0.7:
                continue
            line = [s for s in spans if s[1] > 1.1 * size and y + 1 < s[2] < y2 - 1]  # the text between the two
            before = [s for s in line if -1 <= min(x0, a0) - s[4] < 3 * size]
            after = [s for s in line if -1 <= s[3] - max(x1, a1) < 2 * size]

            def signed(number: str, at: float) -> str:
                own = [s[0].strip() for s in signs if abs(s[2] - at) < 1.5 and -1 <= x0 - s[4] < size]
                return (own[0] if own else "") + number.strip()
            top, bottom = signed(up, y), signed(low, y2)
            if before and after and _is_tolerance(top, bottom):
                right = sorted((s for s in line if s[3] >= after[0][3] - 1), key=lambda s: s[3])
                found.append((before[-1][0].strip(), top, bottom, "".join(s[0] for s in right[:3]).strip()))
    return found


def _write_tolerances(page: "fitz.Page", md: str) -> str:
    """"t +4 over 0 \u00b0C" reaches the Markdown as "t + 40 \u00b0C", another value altogether. It is written "t (+4 / 0) \u00b0C"."""
    try:
        for before, top, bottom, after in _stacked_tolerances(page):
            words = re.findall(r"\w+", before)[-4:]
            unit = re.match(r"\S+?(?=[;,.]*(?:\s|$))", after)
            if len(words) < 2 or not unit:
                continue
            left = r"[\W_]+".join(map(re.escape, words))
            right = _MARKS.join(map(re.escape, unit.group(0)))
            spot = re.search(rf"(?P<left>{left})(?P<mark>_?)(?P<junk>(?:<[^>\n]+>|[\d_*+\-\u2212\u2013 ]){{1,60}}?){_MARKS}{right}(?:</su[pb]>)?", md)
            if not spot:
                print(f"Warning: tolerance not placed on page {page.number + 1}: {before[-40:]!r} {top} / {bottom} {after!r}")
                continue
            start, junk = md[:spot.start()], re.sub(r"<[^>]+>", "", spot.group("junk"))
            number = re.sub(r"\D", "", top)
            if number not in re.sub(r"\D", "", junk) or re.sub(r"\D", "", junk) == re.sub(r"\D", "", bottom):
                # The upper number was taken for the end of the line above, which cuts the sentence in two.
                start = re.sub(rf"(?<=[a-z]) {re.escape(number)}_?\s*\n+(?:- )?_?(?=[a-z][^\n]*$)", " ", start)
                start = re.sub(rf"(?m)^[+\-\u2212\u2013]\s*{re.escape(number)}\s+(?=[^\n]*\Z)", "", start)
            rest = re.sub(r"^([;,.]?)_?</su[pb]>", r"\1", md[spot.end():])
            md = f"{start}{spot.group('left')}{spot.group('mark')} ({top} / {bottom}) {unit.group(0)}{rest}"
        return md
    except Exception as exc:  # noqa: BLE001 - a repair must never break extraction
        print(f"Warning: tolerances on page {page.number + 1} not checked: {exc!r}")
        return md


def _pair_ocr_values(text: str) -> str:
    """OCR of the same kind of list: N dash items without an ending, then N lines that hold their values."""
    lines = text.splitlines()
    out: List[str] = []
    i = 0
    while i < len(lines):
        labels, j = [], i
        while j < len(lines) and re.match(rf"^\s*[{_DASHES}]\s+\S", lines[j]) and not re.search(r"[.;:,]\s*$", lines[j]):
            labels.append(lines[j].rstrip())
            j += 1
        k = j
        while k < len(lines) and not lines[k].strip():
            k += 1
        values = [ln.strip() for ln in lines[k:k + len(labels)]]
        after = lines[k + len(labels)].strip() if k + len(labels) < len(lines) else ""
        if (len(labels) >= 2 and len(values) == len(labels) and all(values) and not after
                and any(_BARE_VALUE.match(v) for v in values)
                and not any(re.match(rf"^[{_DASHES}|#]", v) for v in values)
                and all(re.search(r"[;,.]$", v) for v in values)):
            out += [f"{a}: {b}" for a, b in zip(labels, values)]
            i = k + len(labels)
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


_VALUE_LINE = re.compile(r"\d\s?(?:mA|kV|V|A|Nm|N|mm|cm|J|Hz|K|\u00b0C|W|kW|kg|\u00b5F|min|mT|kPa)(?![A-Za-z])")


def _norm(t: str) -> str:
    return re.sub(r"[\W_]+", "", t).casefold()


def _recover_value_lines(raw: str, md_text: str) -> str:
    """Sentence-like lines that carry a number with a unit but are missing from the Markdown.

    The layout extractor occasionally drops a paragraph or NOTE; a value lost that way would make
    answers wrong without any warning. Short lines (table cells) are ignored to avoid noise."""
    have = _norm(re.sub(r"</?su[pb]>", "", md_text))
    out: List[str] = []
    for ln in raw.splitlines():
        t = ln.strip()
        if len(t) >= 25 and _VALUE_LINE.search(t) and _norm(t) not in have and t not in out:
            out.append(t)
    if not out:
        return ""
    return "\n\n" + "\n".join(out[:40]) + "\n"


_FIGURE_CAPTION = re.compile(r"\bFig(?:ure|\.)\s*[A-Z]{0,2}\.?\d+", re.IGNORECASE)


def figure_labels(page: "fitz.Page", md_text: str) -> str:
    """Text printed inside drawings (dimensions, values, labels).

    The layout extractor skips text that sits inside a picture. A plain text pass still sees it, so on pages
    that carry a figure caption we append the short labels the Markdown does not already contain.
    """
    try:
        raw = (page.get_text("text") or "").translate(formula_text.SYMBOL_FONT)
        recovered = _recover_value_lines(raw, md_text)
        if not _FIGURE_CAPTION.search(raw):
            return recovered
        have = re.sub(r"[\s*_`|]+", "", md_text)
        labels: List[str] = []
        for ln in raw.splitlines():
            t = ln.strip()
            if re.fullmatch(r"[\W\d]{0,3}\d{1,3}[\W]{0,3}|\d+(?:\.\d+)+", t):
                continue  # page numbers and bare clause numbers are not figure labels
            if 0 < len(t) <= 30 and re.search(r"\d", t) and re.sub(r"[\s*_`|]+", "", t) not in have and t not in labels:
                labels.append(t)
        if not labels:
            return recovered
        return recovered + f"\n\n[Figure labels (text inside drawings) on page {page.number + 1}: " + "; ".join(labels[:80]) + "]\n"
    except Exception:  # noqa: BLE001 - never break extraction because of figures
        return ""


def english_pages(texts: List[str]) -> Tuple[int, int]:
    """The English part [first, last) of the pages as read. A scan has no text to tell its language from
    before it is read, so the French half of a scanned bilingual standard shows up only here."""
    return _english_part([_page_language(t or "") for t in texts])


_CHINESE = re.compile(r"[\u3400-\u9fff]")
_ADVERT = "(Only an advertisement of the download site is printed on this page.)"


def without_banners(texts: List[str]) -> List[str]:
    """The pages without the Chinese lines that a download site prints over an English standard."""
    if not 0 < sum(len(_CHINESE.findall(t)) for t in texts) < 0.1 * sum(len(re.findall(r"[^\W\d_]", t)) for t in texts):
        return texts
    kept = ["\n".join(ln for ln in t.split("\n") if len(_CHINESE.findall(ln)) < max(2, 0.3 * len(re.sub(r"\s", "", ln)))) for t in texts]
    return [new if new == old or len(new.strip()) >= 20 else f"{new.strip()}\n{_ADVERT}".strip() for new, old in zip(kept, texts)]


def unread_pages(pdf_path: str, texts: List[str]) -> List[int]:
    """1-based numbers of the pages that gave no text although something is printed on them."""
    with FITZ_LOCK, fitz.open(pdf_path) as doc:
        start, _ = preferred_page_range(doc)
        return [i + 1 for i, t in enumerate(texts)
                if len((t or "").strip()) < 20 and not is_blank(doc[start + i])]


def extract_pages(
    pdf_path: str,
    progress: Optional[Callable[[int, int], None]] = None,
    workers: Optional[int] = None,
) -> List[str]:
    """Return page texts (English section only). progress(done_pages, total_pages)."""
    with FITZ_LOCK, fitz.open(pdf_path) as doc:
        start, end = preferred_page_range(doc)
        pages = list(range(start, end))
        pictures = {p for p in pages if needs_ocr(doc[p])}
    import hashlib
    digest = hashlib.sha256()
    with open(pdf_path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    cache_key = digest.hexdigest()[:32]
    total = len(pages)
    if total == 0:
        return []
    groups: List[List[int]] = []
    for i in range(0, total, GROUP_SIZE):
        block = pages[i : i + GROUP_SIZE]
        groups += [[p] for p in block if p in pictures]  # slow ones: the progress moves with every page
        groups += [text_pages] if (text_pages := [p for p in block if p not in pictures]) else []
    # Default 1 (serial). pymupdf4llm's neural layout engine already uses every CPU
    # core, so extra processes only compete (measured: 6 workers were slower than 1).
    workers = workers or int(os.environ.get("PHOTONX_EXTRACT_WORKERS", "1"))

    results: dict[int, str] = {}
    done = 0
    if progress:
        progress(0, total)

    def _collect(rows: List[Tuple[int, str]]) -> None:
        nonlocal done
        for page_no, text in rows:
            results[page_no] = text
        done += len(rows)
        if progress:
            progress(done, total)

    # Always in a program of its own: the PDF library must not run in two threads at once (a user may open a
    # page while a file is being read), and a broken PDF that crashes it must not take the site down.
    for attempt in (1, 2):
        todo = [g for g in groups if g[0] not in results]
        pool = ProcessPoolExecutor(max_workers=max(1, workers))
        try:
            for fut in as_completed([pool.submit(extract_group, pdf_path, g, cache_key) for g in todo]):
                _collect(fut.result())
            break
        except BrokenProcessPool:
            if attempt == 2:
                raise RuntimeError("The PDF reader stopped twice on this file. The PDF may be damaged.") from None
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
    return without_banners([results[p] for p in pages])
