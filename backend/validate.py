"""Self-check of an indexed standard against its own PDF (works for any standard).

Three independent checks, each reported as numbers the admin can read:
  1. toc:        numbered entries of the PDF's own table of contents that are missing from the index.
  2. values:     numbers-with-units found by a plain text extraction of the PDF that are missing from the index.
  3. references: "see clause X" style references whose target clause is not in the index.
Nothing here calls a model, so it is fast and deterministic.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict

from . import config, pdf_extract, vector_store as vs

_UNITS = r"mA|kV|V|A|Nm|N|mm|cm|J|Hz|K|°C|W|kW|kg|µF|min|mT|kPa"
_VALUE = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s?(" + _UNITS + r")(?![A-Za-z])")
REPORT_DIR = config.DATA_DIR / "reports"


def validate_document(pdf_path: str, doc_id: str) -> Dict:
    import pymupdf as fitz  # already a dependency of the extractor

    res = vs._collection.get(where={"doc_id": doc_id}, include=["metadatas", "documents"])
    metas, docs = res["metadatas"], res["documents"]
    if not metas:
        return {"error": "document not indexed"}
    numbered = [m for m in metas if m.get("base_number") not in (None, "front-matter")]
    have = {str(m["base_number"]).casefold() for m in numbered}
    pages = [m.get("page") for m in numbered if isinstance(m.get("page"), int)]
    first, last = (min(pages), max(pages)) if pages else (1, 10**6)

    with pdf_extract.FITZ_LOCK, fitz.open(pdf_path) as doc:  # closed at once: Windows cannot delete a PDF that is still open
        return _check(doc, metas, docs, numbered, have, first, last)


def _check(doc, metas, docs, numbered, have, first, last) -> Dict:
    # Stored page numbers count from the first page the extractor used (it skips the commented/duplicate
    # half of bilingual or redline PDFs), so map them back to real PDF pages before comparing.
    offset, _end = pdf_extract.preferred_page_range(doc)
    report: Dict = {"clauses_indexed": len(metas), "pdf_pages_checked": [offset + first, min(offset + last, doc.page_count)]}

    # 1) table of contents
    toc_nums = []
    for _lvl, title, pg in doc.get_toc():
        m = re.match(r"^(\d+(?:\.\d+)*)\s", title)
        a = re.match(r"^Annex\s+([A-Z]{1,2})\b", title, re.I)
        if m:
            toc_nums.append(m.group(1).casefold())
        elif a:
            toc_nums.append("annex " + a.group(1).casefold())
    miss = [n for n in toc_nums if n not in have]
    report["toc"] = {"entries": len(toc_nums), "missing": miss[:50],
                     "coverage_pct": round(100 * (1 - len(miss) / len(toc_nums)), 1) if toc_nums else None}

    # 2) numbers with units: plain extraction vs index text
    blob = re.sub(r"\s+", "", " ".join(docs).replace(",", "."))
    total, found, missing = 0, 0, []
    for pg in range(offset + first - 1, min(offset + last, doc.page_count)):
        for num, unit in set(_VALUE.findall(doc[pg].get_text())):
            total += 1
            if (num.replace(",", ".") + unit) in blob:
                found += 1
            else:
                missing.append({"page": pg + 1, "value": f"{num} {unit}"})
    report["values"] = {"in_pdf": total, "found": found, "missing": missing[:60],
                        "coverage_pct": round(100 * found / total, 1) if total else None}

    # 3) cross references
    refs = bad = 0
    bad_list = []
    for m in numbered:
        for r in [x.strip() for x in (m.get("references") or "").split(",") if x.strip()]:
            refs += 1
            if vs.base_number(r).casefold() not in have:
                bad += 1
                bad_list.append({"from": m["clause_number"], "to": r})
    report["references"] = {"total": refs, "target_missing": bad_list[:60],
                            "coverage_pct": round(100 * (1 - bad / refs), 1) if refs else None}
    return report


def save_report(doc_id: str, report: Dict) -> None:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / f"{doc_id}.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")


def load_report(doc_id: str):
    p = REPORT_DIR / f"{doc_id}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def summarize(report: Dict, filename: str, warn_below: float = 95.0) -> str:
    """One-line log message; flags a file whose coverage is low so we notice it in the server log."""
    if report.get("error"):
        return f"[VALIDATION] {filename}: {report['error']}"
    parts = []
    low = []
    for key in ("toc", "values", "references"):
        pct = (report.get(key) or {}).get("coverage_pct")
        parts.append(f"{key}={pct}%")
        if pct is not None and pct < warn_below and key != "references":
            low.append(key)
    flag = f"  <-- LOW COVERAGE ({', '.join(low)}): check this file" if low else ""
    return f"[VALIDATION] {filename}: {report['clauses_indexed']} clauses, " + ", ".join(parts) + flag
