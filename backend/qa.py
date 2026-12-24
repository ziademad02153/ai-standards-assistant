"""QA Gate — a second-pass verifier for standards answers.

After an answer is written, its clause numbers and values are compared with the
clauses it was written from (PHOTONX_QA_MODE=fast, no model needed). An answer
that scores below QA_THRESHOLD goes back to the chat model with the problems
found, and the corrected text is checked again.

With PHOTONX_QA_MODE=llm a judge model scores the answer as well and returns
    {"score": 0-100, "grounded": bool, "issues": [...], "verdict": "..."}
If its reply is not valid JSON, the check falls back to citation coverage (do
the clauses the answer cites exist in the context?).
"""
from __future__ import annotations

import json
import re
from typing import Dict, List

from . import config, ollama_client, rag

JUDGE_SYSTEM = """You are a strict QA auditor for a compliance-standards assistant.
You are given the CLAUSE CONTEXT that was supplied to the assistant, and the
ASSISTANT ANSWER. Your job is to judge whether the answer is FULLY grounded in
that context — no invented requirements, no wrong clause citations.

Audit checklist:
1. HALLUCINATION — flag any requirement/claim NOT supported by the context.
2. CITATION ACCURACY — flag any cited clause number that is not in the context.
3. OVERREACH — flag advice that goes beyond what the context states.

Scoring: 100 = every claim is supported and all citations are correct.
Deduct heavily for invented requirements or wrong citations.

Return ONLY a JSON object, no prose, exactly this shape:
{"score": <integer 0-100>, "grounded": <true|false>,
 "issues": ["<specific unsupported claim or wrong citation>", ...],
 "verdict": "<one short sentence>"}"""


def _extract_json(text: str) -> Dict | None:
    """Best-effort extraction of a JSON object from model output."""
    if not text:
        return None
    # Strip code fences if present.
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?|```$", "", cleaned, flags=re.MULTILINE).strip()
    # Find the first {...} block.
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    snippet = cleaned[start : end + 1]
    try:
        data = json.loads(snippet)
        if isinstance(data, dict):
            return data
    except ValueError:
        return None
    return None


def _heuristic_score(answer: str, hits: List[Dict]) -> Dict:
    """Fallback when the judge can't return JSON.

    Approximate grounding by checking that clause numbers cited in the answer
    actually exist among the retrieved context clauses.
    """
    context_numbers = set()
    for h in hits:
        number = str(h.get("number", "")).strip()
        base_number = re.sub(r"\s+\(part\s+\d+\)\s*$", "", number, flags=re.IGNORECASE)
        context_numbers.add(number)
        context_numbers.add(base_number)
        if base_number.casefold().startswith("annex "):
            context_numbers.add("Annex " + base_number.split()[-1].upper())
    # Clause-like tokens in the answer, e.g. 7.3, 11.8, Annex A.
    cited = set(re.findall(r"\b\d{1,2}(?:\.\d{1,3}){1,4}\b", answer))
    cited |= set(re.findall(r"Annex\s+[A-Z]", answer, flags=re.IGNORECASE))
    if not cited:
        # No citations to verify — neutral-mid score.
        return {"score": 60, "grounded": False,
                "issues": ["No clause citations found to verify against context."],
                "verdict": "Heuristic check (judge unavailable): no citations detected."}
    bad = [c for c in cited if c not in context_numbers]
    ratio = 1 - (len(bad) / max(len(cited), 1))
    score = int(round(ratio * 100))
    issues = [f"Cited clause {c} not present in retrieved context." for c in bad]
    return {
        "score": score,
        "grounded": not bad,
        "issues": issues,
        "verdict": "Heuristic check (judge unavailable): citation coverage only.",
    }


_AR_DIGITS = str.maketrans("\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669", "0123456789")
_UNITS = r"mA|kV|V|A|Nm|N|mm|cm|m|J|Hz|kHz|K|\u00b0C|\u00b0|W|kW|kg|g|\u00b5F|\u03bcF|uF|min|s|h|%|mT|bar|kPa|Pa"
_VALUE = re.compile(r"(?<![^\W_])(?<![.,])(\d+(?:[.,]\d+)?)[\s_*]*(" + _UNITS + r")(?![A-Za-z])")  # also in italics: _3,5 mA_


def _values(text: str) -> set:
    """Numbers that carry a unit in the text, e.g. '0,35 mA' -> '0.35'. Comma/dot decimals unified."""
    text = (text or "").translate(_AR_DIGITS)
    return {_norm_num(num) for num, _unit in _VALUE.findall(text)}


def _supported_numbers(context: str) -> set:
    """Numbers the context really states as a value: followed by a unit, or alone in a table cell."""
    context = (context or "").translate(_AR_DIGITS)
    ok = _values(context)
    ok |= {_norm_num(m) for m in re.findall(
        r"(?<=\|)[\s_*]*[\u2264\u2265<>]?\s*_?(\d+(?:[.,]\d+)?)[\s_*]*(?=\|)", context)}
    return ok


def _norm_num(num: str) -> str:
    num = num.replace(",", ".")
    return num.rstrip("0").rstrip(".") if "." in num else num


_ANY_NUM = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)?")
_CITE = re.compile(r"^(?:annex\s+[a-z]{1,3}(?:\.\d+)*|[a-z]{1,2}(?:\.\d+)+|\d+(?:\.(?:\d+|z[a-z]?\d+))*[a-z]?)$", re.I)
# "19.7 Addition", "11.8 (part 2)" and "19.1 (IEC 60335-2-24)" are the clauses 19.7, 11.8 and 19.1.
_CITE_TAIL = re.compile(r"(?:\s*\(.*|\s+(?:addition|modification|replacement|note)\b.*|(?<=\d)\s+[a-z]\)?)$", re.I)


def _cited(answer: str) -> set:
    """Clause numbers cited inside [brackets], e.g. [30.2.2, 7.1] -> {'30.2.2', '7.1'}."""
    out = set()
    for group in re.findall(r"\[([^\]]{1,80})\]", answer):
        for tok in re.split(r"[,;]", group):
            tok = _CITE_TAIL.sub("", tok.strip())
            if _CITE.match(tok):
                out.add(tok.casefold())
    return out


_STOPWORDS = set("""what which when where how does do is are the a an of for to in on at by with and or
from that this these those be been being shall should must can may test tests tested testing carried out
requirement requirements required appliance appliances standard clause clauses according per its their
value values limit limits give list explain about under used use using than other also any all each""".split())
_SENT = re.compile(r"(?<=[.;:])\s+(?=[A-Z(])|\n+")
_CLAUSE_REF = re.compile(r"\b(?:\d+(?:\.\d+)+|Annex\s+[A-Z]{1,2})\b")


def _stem(word: str) -> str:
    w = word.casefold().strip("-")
    for suf in ("ies", "es", "s"):
        if len(w) > 5 and w.endswith(suf):
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w


def _terms(text: str) -> set:
    # Hyphenated words count as their parts: "motor-compressor" must match "motor compressors".
    return {_stem(w) for w in re.findall(r"[A-Za-z]{4,}", text or "")} - _STOPWORDS


def _base(num: str) -> str:
    return re.sub(r"\s*\(part\s+\d+\)\s*$", "", str(num or ""), flags=re.I).strip()


def _on_subject(text: str, specific: set) -> str:
    """The sentences of a clause that are about the question's subject (not its first 300 characters)."""
    return " ".join(s.strip() for s in _SENT.split(text or "") if _terms(s) & specific)


_EXCEPTION = re.compile(r"\b(?:unless|except(?:ion)?s?|other than|however|instead|not applicable|does not apply|do not apply|need not)\b", re.I)


def find_gaps(question: str, answer: str, hits: List[Dict], limit: int = 4, evidence: str = "") -> List[str]:
    """Completeness check (no model). Finds requirements the answer left out although they are
    in the context and about the same subject as the question:
      (a) a sentence of a cited clause that names a value or another clause the answer never mentions;
      (b) a clause of the same section and document as a cited clause that the answer never cites.
    'Same subject' = the sentence/clause uses a term of the question that is specific in the
    context (present in at most 70% of the retrieved clauses), e.g. 'compressor' but not 'motor'."""
    hits = [h for h in hits if not h.get("outline")]  # the section outline is a list, not a clause
    q_terms = _terms(question)
    if not q_terms or not hits:
        return []
    doc_terms = [_terms(h.get("text", "")) for h in hits]
    specific = {t for t in q_terms if 0 < sum(t in d for d in doc_terms) <= max(2, int(0.7 * len(hits)))}
    if not specific:
        return []
    cited = _cited(answer)
    ans = answer.translate(_AR_DIGITS)
    ans_vals, ans_cf = _values(ans), ans.casefold()
    by_base: Dict[tuple, List[Dict]] = {}
    for h in hits:
        by_base.setdefault((h.get("doc_id"), _base(h["number"])), []).append(h)
    # Only the sections the question is really about (those of the best retrieved clauses): a gap in a
    # clause the answer mentions in passing would pull the answer off topic.
    main = {(h.get("doc_id"), _base(h["number"]).split(".")[0]) for h in hits[:3]}
    cited_keys = [k for k in by_base if k[1].casefold() in cited and (k[0], k[1].split(".")[0]) in main]
    answering = _cited(evidence)  # known exactly: the clauses whose sentences answer the question
    if answering:
        cited_keys = [k for k in by_base if k[1].casefold() in cited & answering]
    gaps: List[str] = []
    # (a) omitted conditions inside the clauses the answer relies on.
    for key in cited_keys:
        if any(re.match(r"\W*replacement", h.get("change_text", ""), re.I) for h in by_base[key]):
            continue  # general text that the product's own standard has replaced
        text = " ".join(h.get("text", "") for h in by_base[key])
        for sent in _SENT.split(text):
            # Next to the sentences that answer the question only an exception is worth another rewrite: every other
            # value of the same clause (batteries, printed circuit boards ...) only makes the answer longer.
            if not (_terms(sent) & specific) or (answering and not _EXCEPTION.search(sent)):
                continue
            refs = [r for r in _CLAUSE_REF.findall(sent) if r.casefold() not in ans_cf and r != key[1]]
            vals = [v for v in _values(sent) if v not in ans_vals]
            if refs or vals:
                gaps.append(f"Clause {key[1]} also says: \"{sent.strip()[:300]}\" - this is not in the answer.")
                break
    # (b) related clauses of the same section that the answer skipped.
    sections = {(k[0], k[1].split(".")[0]) for k in cited_keys} if not answering else set()
    for (doc, num), parts in by_base.items():
        if num.casefold() in cited or (doc, num.split(".")[0]) not in sections:
            continue
        text = _on_subject(" ".join(p.get("text", "") for p in parts), specific)
        # One shared word ("marked") does not make it the same subject: a UV lamp marking has no place in an
        # answer about the pressure marking. Most of the question's own words must be there.
        if 2 * len(_terms(text) & specific) <= len(specific):
            continue
        if text and (_values(text) or re.search(r"\b(?:shall|not applicable)\b", text, re.I)):
            what = f" (it modifies {parts[0]['modifies']})" if parts[0].get("modifies") else ""
            gaps.append(f"Clause {num} ({parts[0].get('standard_label') or parts[0].get('source_file', '')}){what} "
                        f"also states a requirement on this subject: \"{text[:600]}\" - the answer does not mention it.")
    return gaps[:limit]


_STANDARD = r"(?:(?:EN|BS)\s+)*(?:IEC|EN|ISO|CISPR|BS)\s+[\d][\d/.-]*\d(?::\d{4})?"
_NUMBER = r"(?:Annex\s+[A-Z]{1,2}|(?:[A-Z]{1,2}\.)?\d+(?:\.(?:\d+|Z[A-Z]?\d+))*)"
_CLAUSE_WORD = r"(?:(?:sub)?clauses?|section)"
_LONG_CITE = re.compile(
    rf"(?P<std>{_STANDARD})\s*[,:]?\s+(?:{_CLAUSE_WORD}\s+)?(?P<num>{_NUMBER})(?:\s*\([^()]*\))?"
    rf"|(?:{_CLAUSE_WORD}\s+)?(?P<num2>{_NUMBER})\s+(?:of|in|from)\s+(?P<std2>{_STANDARD})"
    rf"|{_CLAUSE_WORD}\s+(?P<num3>{_NUMBER})(?:\s*\([^()]*\))?", re.I)


def plain_citations(text: str, hits: List[Dict]) -> str:
    """"[EN IEC 60335-2-80:2024 clause 11.7]" -> "[11.7 (EN IEC 60335-2-80:2024)]" and "[clause 11.7]" -> "[11.7]", the
    form that the page turns into a link. The clause of a standard outside the selection keeps its wording: it must
    not be taken for the clause with that number of the selected standard."""
    def bare(standard: str) -> str:
        return re.sub(r"(?i)^(?:(?:EN|BS)\s+)*|:\d{4}$", "", " ".join(standard.split())).casefold()
    known = {bare(h.get(k) or "") for h in hits for k in ("standard", "standard_label")} - {""}

    def token(t: str) -> str:
        m = _LONG_CITE.fullmatch(t.strip())
        if not m:
            return t.strip()
        standard, number = m.group("std") or m.group("std2"), m.group("num") or m.group("num2") or m.group("num3")
        if standard and bare(standard) not in known:
            return t.strip()
        return f"{number} ({' '.join(standard.split())})" if standard else number

    def cite(m: "re.Match") -> str:
        inner = re.sub(rf"({_STANDARD})\s*,\s*(?={_NUMBER}|{_CLAUSE_WORD}\s)", r"\1 ", m.group(1), flags=re.I)  # "[IEC 60335-1:2023, 11.7]"
        return "[" + "; ".join(token(t) for t in re.split(r";", inner)) + "]" if ";" in inner else \
            "[" + ", ".join(token(t) for t in re.split(r",(?!\d)", inner)) + "]"
    return re.sub(r"\[([^\[\]\n]{6,160})\]", lambda m: cite(m) if re.search(rf"{_STANDARD}|{_CLAUSE_WORD}\s", m.group(1), re.I) else m.group(0), text)


_CITED_TEXT = re.compile(r"([^\[\]\n]*)((?:\[[^\]\n]{1,80}\][\s,;\u060c]*)+)")


def _misplaced_values(answer: str, hits: List[Dict], metadata: Dict = None) -> List[str]:
    """Values written next to a clause that does not contain them ("0,35 mA [16.2]" when 0,35 mA is the
    limit of 13.2). Only what comes right before a citation is compared, and before a value is reported
    the whole clause (all its parts and subclauses) is read again from the index."""
    from . import vector_store as vs
    texts: Dict[str, str] = {}
    for h in hits:
        if not h.get("outline"):
            base = _base(h["number"]).casefold()
            texts[base] = texts.get(base, "") + "\n" + h.get("text", "")

    def numbers(base: str) -> set:
        text = " ".join(t for b, t in texts.items() if b == base or b.startswith(base + "."))
        return {_norm_num(m) for m in _ANY_NUM.findall(text.translate(_AR_DIGITS).replace("_", " ").replace("*", " "))}

    out: List[str] = []
    for said, cites in _CITED_TEXT.findall(answer.translate(_AR_DIGITS)):
        bases = _cited(cites)
        if not bases or not all(b in texts for b in bases):
            continue
        wrong = {v for v in _values(said) if not any(v in numbers(b) for b in bases)}
        if not wrong:
            continue
        try:  # a long clause is stored in parts, and only some of them may have been retrieved
            stored = [("Annex " + b[6:].strip().upper()) if b.startswith("annex") else b.upper() for b in bases]
            for h in vs.get_by_number(sorted(bases) + stored, metadata or {}):
                texts[_base(h["number"]).casefold()] += "\n" + h.get("text", "")
        except Exception:  # noqa: BLE001 - no lookup, no accusation
            continue
        for v in sorted(v for v in wrong if not any(v in numbers(b) for b in bases)):
            real = [b for b in texts if v in numbers(b)][:3]
            if real:  # a value found nowhere is reported by the other check
                out.append(f"The value {v} is written with clause {', '.join(sorted(bases))}, which does not contain it. "
                           f"It comes from clause {', '.join(real)}: correct the value or the clause.")
    return list(dict.fromkeys(out))


_QUANTITY = re.compile(r"(?P<voltage>voltages?|[\u0621-\u064a]*\u062c\u0647\u062f[\u0621-\u064a]*)"
                       r"|(?P<power>power|input|[\u0621-\u064a]*\u0642\u062f\u0631[\u0629\u062a][\u0621-\u064a]*)"
                       r"|(?P<current>currents?|[\u0621-\u064a]*\u062a\u064a\u0627\u0631[\u0621-\u064a]*)", re.I)


_ARABIC_UNIT = re.compile(r"\s*(?:%|مللي|ميلي|مل|[أا]مبير|[فڤ]ولت|وات|واط|مم|سم|متر|درج|ثاني|ثوان|دقيق|دقائق|ساع|نيوتن|كجم|كغم|كيلو|جول|هرتز|باسكال|بار\b)")


def _wrong_quantity(answer: str, hits: List[Dict]) -> List[str]:
    """"1,15 times rated power input" that became "the rated voltage multiplied by 1,15". The number stands in the
    clause, so the other checks see nothing wrong. Compared is what a factor multiplies, here and in the clauses."""
    uses: Dict[str, Dict[str, tuple]] = {}
    for h in hits:
        text = "" if h.get("outline") else re.sub(r"[*_]+", "", h.get("text", ""))
        for m in re.finditer(r"(?<![\w.,])(\d[.,]\d+)\s*(?:times|x|\u00d7)(?=\W)", text):
            q = _QUANTITY.search(text, m.end(), m.end() + 70)
            said = " ".join(text[max(0, m.start() - 60):m.end() + 70].split())
            uses.setdefault(_norm_num(m.group(1)), {}).setdefault(q.lastgroup if q else "", (_base(h["number"]), said))
    out: List[str] = []
    text = re.sub(r"[*_]+", "", answer.translate(_AR_DIGITS))
    for m in re.finditer(r"(?<![\w.,])\d[.,]\d+(?![.,]?\d)", text):
        use = uses.get(_norm_num(m.group(0)))
        if not use or "" in use or _VALUE.match(text, m.start()) or _ARABIC_UNIT.match(text, m.end()):
            continue
        before = re.split(r"[\n\]]", text[max(0, m.start() - 45):m.start()])[-1]
        after = re.split(r"[\n\[]", text[m.end():m.end() + 45])[0]
        near = {q.lastgroup for q in (*list(_QUANTITY.finditer(before))[-1:], *list(_QUANTITY.finditer(after))[:1])}
        if near and not near & set(use):
            quantity, (clause, said) = next(iter(use.items()))
            out.append(f"The answer applies the factor {m.group(0)} to a {' and a '.join(sorted(near))}, but in clause {clause} it belongs to "
                       f"the {quantity}: \"... {said} ...\". Correct that statement, and the direct answer if it rests on it.")
    return list(dict.fromkeys(out))


def repair_citations(answer: str, hits: List[Dict], metadata: Dict = None) -> str:
    """A statement copied from clause 2.2.1 but written with [2.3.1] gets its own number back, without the
    model. Done only when it is beyond doubt: hardly any word of the statement is in the cited clause
    (read whole from the index), nearly all of them are in one other retrieved clause, and at least two
    statements of the answer say the same (a single one may just be a clause that was read badly)."""
    from . import vector_store as vs
    texts: Dict[str, str] = {}
    names: Dict[str, str] = {}
    for h in hits:
        if not h.get("outline"):
            base = _base(h["number"]).casefold()
            names.setdefault(base, _base(h["number"]))
            texts[base] = texts.get(base, "") + "\n" + h.get("text", "") + " " + (h.get("title") or "")
    words = {b: _terms(t) for b, t in texts.items()}
    body, tail = answer, ""
    closing = re.search(r"(?im)^\W*clauses used\b", answer)
    if closing:
        body, tail = answer[:closing.start()], answer[closing.start():]

    def share(terms: set, base: str) -> float:
        return len(terms & words[base]) / len(terms)

    votes: Dict[tuple, int] = {}
    for said, cites in _CITED_TEXT.findall(body):
        bases, terms = _cited(cites), _terms(said)
        own = next(iter(bases), "")
        if len(bases) != 1 or len(terms) < 5 or own not in words or share(terms, own) > 0.3:
            continue
        others = [b for b in words if not (b + ".").startswith(own + ".") and not own.startswith(b + ".")]
        best = max(others, key=lambda b: share(terms, b), default=None)
        if best and share(terms, best) >= 0.8:
            votes[(own, best)] = votes.get((own, best), 0) + 1
    moved: Dict[str, str] = {}
    for (own, best), count in votes.items():
        if count < 2:
            continue
        try:  # the cited clause as a whole: only some of its parts may have been retrieved
            for h in vs.get_by_number([names[own]], metadata or {}):
                words[own] |= _terms(h.get("text", ""))
        except Exception:  # noqa: BLE001 - no lookup, no change
            continue
        words[own] = words[own].union(*(w for b, w in words.items() if b.startswith(own + ".")))
        moved[own] = best

    def check(m) -> str:
        said, cites = m.group(1), m.group(2)
        bases, terms = _cited(cites), _terms(said)
        own = next(iter(bases), "")
        if len(bases) != 1 or own not in moved or len(terms) < 2 or share(terms, own) > 0.35 or share(terms, moved[own]) < 0.8:
            return m.group(0)
        return said + re.sub(re.escape(own), names[moved[own]], cites, count=1, flags=re.I)

    fixed = _CITED_TEXT.sub(check, body) if moved else body
    if fixed == body:
        return answer
    left = _cited(fixed)
    for old, new in moved.items():
        if old not in left:  # nothing rests on the old clause any more: the wording and the closing line follow
            fixed = re.sub(rf"(?i)(\bclause\s+){re.escape(old)}(?![\d.]*\d)", lambda m, n=names[new]: m.group(1) + n, fixed)
            tail = "" if not tail else re.sub(rf"(?i)\[{re.escape(old)}\]", "" if f"[{names[new]}]".casefold() in tail.casefold() else f"[{names[new]}]", tail)
        elif tail and f"[{names[new]}]".casefold() not in tail.casefold():
            tail = tail.rstrip() + f", [{names[new]}]"
    tail = re.sub(r":\s*,\s*", ": ", re.sub(r"(,\s*){2,}", ", ", tail)).rstrip(" ,")
    print(f"[QA] clause numbers corrected: {moved}")
    return fixed + tail


def _fast_check(question: str, answer: str, hits: List[Dict], metadata: Dict = None, evidence: str = "") -> Dict:
    """No-model check. (1) every clause cited in [brackets] must be one of the
    retrieved clauses. (2) every number-with-unit in the answer must appear
    somewhere in the retrieved text (tables put the unit in another cell, so
    only the number is compared). Instant and deterministic."""
    have = set()
    for h in hits:
        n = re.sub(r"\s*\(part\s+\d+\)\s*$", "", str(h.get("number", "")), flags=re.I).strip().casefold()
        have.add(n)
    cited = sorted(c for c in _cited(answer) if c not in have and ("." in c or c.startswith("annex")))
    bad_cites = []
    if cited:
        try:
            from . import vector_store as vs
            stored = [("Annex " + c[6:].strip().upper()) if c.startswith("annex") else c.upper() for c in cited]
            found = {vs.base_number(h["number"]).casefold() for h in vs.get_by_number(cited + stored, metadata or {})}
            bad_cites = [c for c in cited if vs.base_number(c).casefold() not in found]
        except Exception:  # noqa: BLE001 - if the lookup fails, do not flag
            bad_cites = []
    ctx_nums = _supported_numbers(rag.build_context_block(hits)) | _values(question) \
        | {_norm_num(m) for m in _ANY_NUM.findall(question.translate(_AR_DIGITS))}
    missing = sorted(v for v in _values(answer) if v not in ctx_nums)
    issues = [f"Cited clause {c} does not exist in the indexed standard." for c in bad_cites]
    issues += [f"The value {v} appears in the answer but not in the retrieved clauses." for v in missing]
    misplaced = _misplaced_values(answer, hits, metadata) + _wrong_quantity(answer, hits)
    issues += misplaced
    score = max(0, min(100, 100 - 15 * len(bad_cites) - 10 * len(missing) - 10 * len(misplaced)))
    return {
        "score": score,
        "grounded": not issues,
        "issues": issues,
        "gaps": find_gaps(question, answer, hits, evidence=evidence),
        "verdict": "Instant check: all cited clauses and values appear in the retrieved text." if not issues
                   else "Instant check: some cited clauses or values were not found in the retrieved text.",
    }


def verify_answer(question: str, answer: str, hits: List[Dict], metadata: Dict = None, evidence: str = "") -> Dict:
    """Verify the answer; return a normalized verdict dict.

    Default mode is the instant no-model check (config.QA_MODE == "fast").
    Set PHOTONX_QA_MODE=llm to also use the judge model.
    """
    if config.QA_MODE != "llm":
        data = _fast_check(question, answer, hits, metadata, evidence)
        score = data["score"]
        return {"score": score, "grounded": data["grounded"], "passed": score >= config.QA_THRESHOLD,
                "threshold": config.QA_THRESHOLD, "issues": data["issues"], "gaps": data["gaps"],
                "verdict": data["verdict"]}
    context = rag.build_context_block(hits)
    user = (
        f"CLAUSE CONTEXT:\n{context}\n\n"
        f"---\nQUESTION:\n{question}\n\n"
        f"---\nASSISTANT ANSWER:\n{answer}\n"
    )
    messages = [
        {"role": "system", "content": JUDGE_SYSTEM},
        {"role": "user", "content": user},
    ]

    try:
        raw = ollama_client.chat_once(messages, model=config.QA_MODEL, json_mode=True)
        data = _extract_json(raw)
    except ollama_client.OllamaError:
        data = None

    if not data:
        data = _heuristic_score(answer, hits)

    # Normalize + clamp.
    try:
        score = int(data.get("score", 0))
    except (TypeError, ValueError):
        score = 0
    score = max(0, min(100, score))
    grounded = bool(data.get("grounded", score >= config.QA_THRESHOLD))
    issues = data.get("issues") or []
    if not isinstance(issues, list):
        issues = [str(issues)]
    verdict = str(data.get("verdict") or "").strip() or "QA verification complete."

    return {
        "score": score,
        "grounded": grounded,
        "passed": score >= config.QA_THRESHOLD,
        "threshold": config.QA_THRESHOLD,
        "issues": issues,
        "verdict": verdict,
    }


REVISE_SYSTEM = """You are a meticulous editor for a standards-verification assistant.
You get the CLAUSE CONTEXT, the ANSWER that was written from it, and a list of PROBLEMS found in the answer.
Rewrite the answer so that every problem is fixed:
- a value or clause number not found in the context: replace it with the one the context actually states,
  or, if the context does not state it, remove that claim or say it is not specified in the provided clauses;
- a requirement the answer left out: if it really applies to what the question asks, add it in the right
  place, worded from the context, with its clause number in brackets (and its standard if several are used);
  if it does not apply to the question, leave it out.
Keep every correct statement of the answer (do not drop or reword what was already right).
Keep the same language, structure, formatting and bracketed clause citations, and keep the
"Clauses used:" line up to date. Add nothing that is not in the context.
Output ONLY the corrected answer text."""


_NAMES = re.compile(r"\[[^\]]*\]|\b(?:IEC|EN|ISO|CISPR|BS)\b[\w /.:+-]*\d|\b(?:Table|Figure|Clause|Subclause|Annex|Note)s?\s+[\w.]+", re.I)


DIRECT_SYSTEM = """You write the direct answer to an engineer's question about a technical standard: one or two complete
sentences in the language of the question, using only the text of the standard given to you. The first words are the
subject. Give the values, units and formulas exactly as written, with the clause number in brackets after what it
supports, e.g. [11.4]. No introduction, no heading, no list, no LaTeX. Output only these sentences."""


def _numbers(text: str) -> set:
    """The numbers of a text without those that are part of a name ([19.7], Table 3, IEC 60335-1)."""
    return {_norm_num(n) for n in _ANY_NUM.findall(_NAMES.sub(" ", text.translate(_AR_DIGITS)))}


def _off_evidence(answer: str, evidence: str) -> bool:
    """The first paragraph is the direct answer. When it names no clause and has none of the numbers of the
    sentence that answers the question, it speaks of something else ("at rated voltage" for "0.94 to 1.06 times")
    or of nothing in particular ("it depends on the method")."""
    first = answer.strip().split("\n\n", 1)[0]
    wanted = _numbers(evidence)
    return bool(wanted and _cited(evidence) and not _cited(first) and not wanted & _numbers(first))


def direct_from_evidence(question: str, answer: str, evidence: str) -> str:
    """The answer with its first paragraph written again from the sentence that answers the question."""
    if not _off_evidence(answer, evidence):
        return answer
    first = ollama_client.chat_once(
        [{"role": "system", "content": DIRECT_SYSTEM},
         {"role": "user", "content": f"TEXT OF THE STANDARD:\n{evidence[:2500]}\n\nQUESTION:\n{question}\n\n{rag.arabic_terms(question, evidence)}".strip()}],
        model=config.CHAT_MODEL).strip()
    if not first or "\n\n" in first or _off_evidence(first, evidence):
        return answer
    print(f"[QA] first paragraph written again from: {evidence[:200]!r}")
    rest = answer.strip().split("\n\n", 1)[1:]
    return "\n\n".join([first, *rest])


_NOTHING_FOUND = re.compile(r"\bno (?:sub)?clause\b|\bnot (?:specified|found|given|stated|defined|covered)\b"
                            r"|لا (?:يوجد|توجد)|لم (?:يتم|يرد|ترد|يحدد|تحدد|أجد)|غير (?:مذكور|محدد|موجود)", re.I)


def cite_direct_answer(answer: str, evidence: str) -> str:
    """The direct answer names the clause it comes from, so that the reader can open it at once. When the model
    forgot it, it is the clause of the copied sentence with the same value, or the only clause that was copied; without
    copied sentences, the clause of the detail below with the same value."""
    first, gap, rest = answer.strip().partition("\n\n")
    if _cited(first) or "\n" in first or first.endswith(":") or _NOTHING_FOUND.search(first):
        return answer
    lines = []
    for line in (evidence if _cited(evidence) else rest).splitlines():
        named = [_CITE_TAIL.sub("", c.strip()) for m in re.findall(r"\[([^\]\n]{1,80})\]", line) for c in re.split(r"[,;]", m)]
        lines.append((_numbers(line), [c for c in named if _CITE.match(c)]))
    wanted = _numbers(first)
    best = max((len(numbers & wanted) for numbers, clauses in lines if clauses), default=0)
    same = [c for numbers, clauses in lines if best and len(numbers & wanted) == best for c in clauses]
    every = [c for _, clauses in lines for c in clauses]
    found = list(dict.fromkeys(same)) or (list(dict.fromkeys(every)) if len(set(every)) == 1 else [])
    if not 0 < len(found) <= 2:
        return answer
    text, dot = (first[:-1], first[-1]) if first[-1] in ".\u06d4" else (first, "")
    return f"{text} {', '.join(f'[{c}]' for c in found)}{dot}{gap}{rest}"


MISSING_SYSTEM = """You complete an engineer's overview of one section of a technical standard. Write one bullet point for each
subclause you are given, in the language of the question: the number in brackets, e.g. "* [19.101]", then in one or two
lines what it requires or tests for the product, with its main values exactly as written. No introduction, no heading, no
LaTeX. Output only the bullet points."""
_CLOSING = re.compile(r"(?im)^\W*clauses used\b.*$")


def complete_section(question: str, answer: str, hits: List[Dict], metadata: Dict = None) -> str:
    """"Explain clause 19": every subclause of the section belongs in the answer. In a long list the model leaves some
    out, so those that are missing are written in one small call and put at the end of the answer."""
    if not rag.whole_section(question, metadata or {}):
        return answer
    wanted = [n for _, numbers in rag.section_checklist(hits) for n in numbers]
    missing = [n for n in wanted if not re.search(rf"(?<![\w.]){re.escape(n)}(?!\d)", answer)]
    clauses = [h for h in hits if not h.get("outline")
               and any(_base(h["number"]) == n or _base(h["number"]).startswith(n + ".") for n in missing)]
    if not missing or not clauses:
        return answer
    context = rag.build_context_block(clauses)[:24000]
    product = (metadata or {}).get("subcategory") or "the selected product"
    more = ollama_client.chat_once(
        [{"role": "system", "content": MISSING_SYSTEM},
         {"role": "user", "content": f"TEXT OF THE STANDARD:\n{context}\n\n{rag.arabic_terms(question, context)}\n\nPRODUCT: {product}\n"
                                     f"QUESTION: {question}\nSUBCLAUSES: {', '.join(missing)}\n{rag.language_rule(question)}"}],
        model=config.CHAT_MODEL).strip()
    if not _cited(more):
        return answer
    print(f"[QA] subclauses added to the overview: {', '.join(missing)}")
    end = _CLOSING.search(answer)
    head, tail = (answer[:end.start()].rstrip(), "\n\n" + answer[end.start():].lstrip()) if end else (answer.rstrip(), "")
    return f"{head}\n\n{more}{tail}"


def check_and_fix(question: str, answer: str, hits: List[Dict], metadata: Dict = None, rounds: int = 2, evidence: str = ""):
    """The silent quality loop of the app: check, correct, check again (at most `rounds` corrections).
    A correction is kept only if it is not worse. Returns (answer, qa_result)."""
    answer, evidence = plain_citations(answer, hits), plain_citations(evidence, hits)
    answer = cite_direct_answer(direct_from_evidence(question, answer, evidence), evidence)
    answer = repair_citations(complete_section(question, answer, hits, metadata), hits, metadata)
    result = verify_answer(question, answer, hits, metadata, evidence)
    first = None
    for turn in range(rounds):
        # Left-out conditions are offered once; only a wrong value or clause is worth a second rewrite (~40 s).
        problems = (result["issues"] if not result["passed"] else []) + (result.get("gaps", []) if turn == 0 else [])
        if not problems or not config.QA_REVISE:
            break
        try:
            fixed = revise(question, answer, hits, problems, metadata)
        except ollama_client.OllamaError:
            if result["passed"]:
                break  # only left-out details: the answer stands as it is
            raise      # a wrong value or clause: the job waits for the server and corrects it then
        if fixed == answer:
            break
        fixed = repair_citations(plain_citations(fixed, hits), hits, metadata)
        again = verify_answer(question, fixed, hits, metadata, evidence)
        # A corrected value or clause counts more than a detail left out along the way.
        more_gaps = len(again.get("gaps", [])) > len(result.get("gaps", []))
        if again["score"] < result["score"] or (again["score"] == result["score"] and more_gaps):
            break
        first = first or problems
        print(f"[QA] revised answer: {result['score']} -> {again['score']}; was: {problems}")
        answer, result = fixed, again
    if first:
        result["revised"] = True
        result["first_issues"] = first
    return answer, result


def revise(question: str, answer: str, hits: List[Dict], issues: List[str], metadata: Dict = None) -> str:
    """One silent correction pass. Returns the corrected answer, or the original if the reply is unusable."""
    context = rag.build_context_block(hits)
    scope = "\n".join(t for t in (rag.scope_block(metadata, hits), rag.arabic_terms(question, context)) if t)
    user = (f"CLAUSE CONTEXT:\n{context}\n\n---\n{scope}\n\nQUESTION:\n{question}\n\n---\nANSWER:\n{answer}\n\n---\n"
            "PROBLEMS:\n" + "\n".join(f"- {i}" for i in issues))
    fixed = ollama_client.chat_once(
        [{"role": "system", "content": REVISE_SYSTEM}, {"role": "user", "content": user}],
        model=config.CHAT_MODEL,
    ).strip()
    # Sanity: a real correction keeps most of the answer and its references; never swap in an empty or tiny reply.
    usable = len(fixed) >= 0.5 * len(answer) and (_cited(fixed) or not _cited(answer))
    return fixed if usable else answer
