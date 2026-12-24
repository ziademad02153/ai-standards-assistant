"""ChromaDB vector store wrapper with metadata filtering."""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import chromadb

from . import config


@dataclass
class Clause:
    """A single standards clause ready for embedding/storage."""
    doc_id: str
    number: str
    title: str
    text: str
    page: int
    references: List[str] = field(default_factory=list)
    embedding: List[float] = field(default_factory=list)


def _claim_index():
    """Keep the index for this program alone. A second program that opens it, even only to read, can damage
    the files on disk, and the site then stops without a message the next time it writes to them."""
    handle = open(f"{config.CHROMA_DIR}.lock", "a+")
    try:
        if sys.platform == "win32":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit("RAGURA is already running on this computer. Use the open one, or close it first.") from None
    return handle  # held until this program ends, however it ends


_index_lock = _claim_index()
_client = chromadb.PersistentClient(path=str(config.CHROMA_DIR))
_collection = _client.get_or_create_collection(
    name=config.CHROMA_COLLECTION,
    metadata={"hnsw:space": "cosine"},
)


_PART_RE = re.compile(r"\s+\(part\s+\d+\)\s*$", re.IGNORECASE)
_STOPWORDS = frozenset(
    "a an the of in on at to for and or is are be shall should must may with by from as it its this that "
    "these those not no any all what which when where how does do can".split()
)
_TOKEN_RE = re.compile(r"[a-zA-Z0-9؀-ۿ]+(?:[.\-][a-zA-Z0-9]+)*")
_bm25_cache: Dict[str, Dict] = {}  # scope-key -> prebuilt BM25 index
_STATE = {"version": 0}  # bumped on every write so cached indexes are rebuilt


def base_number(number: str) -> str:
    """'11.8 (part 2)' -> '11.8'."""
    return _PART_RE.sub("", number or "").strip()


def _word_stem(word: str) -> str:
    """One form for "supply, supplied, supplies", "voltage, voltages", "winding, windings"."""
    if word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    for suf in ("ing", "ed"):
        if word.endswith(suf) and len(word) - len(suf) >= 4 and not word.endswith("eed"):
            word = word[: -len(suf)]
            break
    if len(word) > 4 and word.endswith("e"):
        word = word[:-1]
    return word[:-1] + "i" if len(word) > 4 and word.endswith("y") else word


def tokenize(text: str) -> List[str]:
    """Lowercase tokens; dotted clause numbers stay whole; light English stemming."""
    out: List[str] = []
    for tok in _TOKEN_RE.findall((text or "").lower()):
        if tok in _STOPWORDS:
            continue
        out.append(_word_stem(tok) if tok.isalpha() and tok.isascii() and len(tok) > 4 else tok)
    return out


def _touch() -> None:
    _STATE["version"] += 1
    _bm25_cache.clear()


def _meta(metadata: Dict, clause: Clause) -> Dict:
    return {
        "doc_id": clause.doc_id,
        "clause_number": clause.number,
        "base_number": base_number(clause.number),
        "title": clause.title or "",
        "page": clause.page,
        "source_file": metadata.get("source_file", ""),
        "country": metadata.get("country", ""),
        "category": metadata.get("category", ""),
        "subcategory": metadata.get("subcategory", ""),
        "test": metadata.get("test", ""),
        "standard": metadata.get("standard", ""),
        "standard_label": metadata.get("standard_label", ""),
        "references": ",".join(clause.references),
    }


def add_clauses(clauses: List[Clause], metadata: Dict) -> None:
    if not clauses:
        return
    ids, embeddings, metadatas, documents = [], [], [], []
    for idx, c in enumerate(clauses):
        ids.append(f"{c.doc_id}::{idx}::{c.number}")
        embeddings.append(c.embedding)
        metadatas.append(_meta(metadata, c))
        documents.append(c.text)
    _collection.add(
        ids=ids,
        embeddings=embeddings,
        metadatas=metadatas,
        documents=documents,
    )
    _touch()


def delete_document(doc_id: str) -> None:
    _collection.delete(where={"doc_id": doc_id})
    _touch()


def update_scope(doc_id: str, metadata: Dict) -> int:
    """Re-scope an existing document's clauses in place (no re-embedding).

    Updates country/category/subcategory/test (+ source_file) on every clause of
    the document while preserving clause_number/title/page/references/embeddings.
    Returns the number of clauses updated.
    """
    got = _collection.get(where={"doc_id": doc_id}, include=["metadatas"])
    ids = got.get("ids") or []
    metas = got.get("metadatas") or []
    if not ids:
        return 0
    new_metas = []
    for md in metas:
        md = dict(md)
        for key in ("country", "category", "subcategory", "test"):
            md[key] = metadata.get(key, "") or ""
        if metadata.get("source_file"):
            md["source_file"] = metadata["source_file"]
        new_metas.append(md)
    _collection.update(ids=ids, metadatas=new_metas)
    _touch()
    return len(ids)


def get_document(doc_id: str) -> List[Dict]:
    """All stored pieces of one document, in their original order."""
    got = _collection.get(where={"doc_id": doc_id}, include=["metadatas", "documents"])
    rows = [
        {"id": i, "meta": m, "text": d}
        for i, m, d in zip(got.get("ids") or [], got.get("metadatas") or [], got.get("documents") or [])
    ]

    def order(r: Dict) -> int:
        try:
            return int(r["id"].split("::")[1])
        except (IndexError, ValueError):
            return 0

    rows.sort(key=order)
    return rows


def set_references(ids: List[str], references: List[List[str]], extra: Optional[Dict] = None) -> None:
    """Rewrite the 'references' field (plus optional extra fields) of stored pieces; no re-embedding."""
    got = _collection.get(ids=ids, include=["metadatas"])
    by_id = dict(zip(got.get("ids") or [], got.get("metadatas") or []))
    new_metas = []
    for i, refs in zip(ids, references):
        md = dict(by_id.get(i) or {})
        md["references"] = ",".join(refs)
        md.update(extra or {})
        new_metas.append(md)
    _collection.update(ids=ids, metadatas=new_metas)
    _touch()


# A file can cover several tests, so the test is not matched on the clause metadata:
# the caller passes metadata["doc_ids"] = the product's documents that cover the test.
SCOPE_KEYS = ("country", "category", "subcategory")


def _where_filter(metadata: Dict, clause_number: Optional[str] = None) -> Optional[Dict]:
    """Build ChromaDB `where` filter from taxonomy metadata (document-level keys only)."""
    conditions = []
    doc_ids = metadata.get("doc_ids")
    for key in SCOPE_KEYS:
        # A file can be valid in several countries (stored as "Egypt, UAE"): when the
        # caller already chose the documents by country, do not match it again here.
        if key == "country" and doc_ids is not None:
            continue
        val = metadata.get(key)
        if val:
            conditions.append({key: {"$eq": val}})
    if doc_ids is not None:
        doc_ids = sorted(set(doc_ids))
        if len(doc_ids) == 1:
            conditions.append({"doc_id": {"$eq": doc_ids[0]}})
        elif doc_ids:
            conditions.append({"doc_id": {"$in": doc_ids}})
        else:  # no document covers this selection: match nothing
            conditions.append({"doc_id": {"$eq": "__none__"}})
    if clause_number is not None:
        conditions.append({"clause_number": {"$eq": clause_number}})
    if len(conditions) == 1:
        return conditions[0]
    if len(conditions) > 1:
        return {"$and": conditions}
    return None


def _format_hit(doc_id: str, md: Dict, text: str, distance: float = 0.0) -> Dict:
    return {
        "id": doc_id,
        "number": md.get("clause_number", "?"),
        "title": md.get("title", ""),
        "page": md.get("page", 0),
        "source_file": md.get("source_file", ""),
        "doc_id": md.get("doc_id", ""),
        "test": md.get("test", ""),
        "standard": md.get("standard", ""),
        "standard_label": md.get("standard_label", ""),
        "references": [r for r in (md.get("references", "") or "").split(",") if r],
        "text": text,
        "distance": distance,
    }


def query_similar(
    query_embedding: List[float],
    metadata: Dict,
    top_k: int = 6,
    clause_number: Optional[str] = None,
) -> List[Dict]:
    """Vector search filtered by the user's selected taxonomy parameters."""
    kwargs: Dict = {
        "query_embeddings": [query_embedding],
        "n_results": top_k,
        "include": ["metadatas", "documents", "distances"],
    }
    where = _where_filter(metadata, clause_number)
    if where:
        kwargs["where"] = where

    res = _collection.query(**kwargs)
    metadatas = (res.get("metadatas") or [[]])[0]
    documents = (res.get("documents") or [[]])[0]
    distances = (res.get("distances") or [[]])[0]
    ids = (res.get("ids") or [[]])[0]
    return [
        _format_hit(ids[i], metadatas[i], documents[i], distances[i])
        for i in range(len(metadatas))
    ]


def _bm25_index(metadata: Dict) -> Optional[Dict]:
    """Build (or reuse) a BM25 index over the clauses in the selected scope."""
    key = "|".join(f"{k}={metadata.get(k) or ''}" for k in SCOPE_KEYS)
    if metadata.get("doc_ids") is not None:
        key += "|docs=" + ",".join(sorted(set(metadata["doc_ids"])))
    idx = _bm25_cache.get(key)
    if idx is not None:
        return idx
    kwargs: Dict = {"include": ["metadatas", "documents"]}
    where = _where_filter(metadata)
    if where:
        kwargs["where"] = where
    res = _collection.get(**kwargs)
    ids = res.get("ids") or []
    if not ids:
        return None
    metadatas = res.get("metadatas") or []
    documents = res.get("documents") or []
    from collections import Counter

    tfs, lens, df = [], [], Counter()
    for i, text in enumerate(documents):
        md = metadatas[i]
        # Clause number + title are repeated so they weigh more than body text.
        head = f"{md.get('clause_number', '')} {md.get('title', '')} "
        toks = tokenize(head * 2 + text)
        tf = Counter(toks)
        tfs.append(tf)
        lens.append(len(toks))
        for t in tf:
            df[t] += 1
    idx = {
        "ids": ids, "metadatas": metadatas, "documents": documents,
        "tfs": tfs, "lens": lens, "df": df,
        "avgdl": sum(lens) / max(len(lens), 1),
    }
    _bm25_cache[key] = idx
    return idx


def rare_words(words, metadata: Dict, share: float = 0.03) -> set:
    """Those of the words that stand in hardly any clause of the selection: "protector", unlike "motor"."""
    idx = _bm25_index(metadata)
    if not idx:
        return set(words)
    most = max(5, share * len(idx["ids"]))
    return {w for w in words if all(idx["df"].get(t, 0) <= most for t in tokenize(w))}


def scope_overview(metadata: Dict) -> Dict:
    """Documents and top-level sections (e.g. '19 Abnormal operation') in the selected scope."""
    idx = _bm25_index(metadata)
    if not idx:
        return {"doc_ids": [], "sections": [], "standards": {}}
    if "overview" not in idx:
        docs, sections, seen, standards, names = [], [], set(), {}, {}
        for md in idx["metadatas"]:
            d = md.get("doc_id", "")
            if d and d not in docs:
                docs.append(d)
                standards[d] = md.get("standard", "")
            num = base_number(md.get("clause_number", ""))
            title = (md.get("title") or "").strip()
            top = re.fullmatch(r"\d{1,2}|Annex [A-Z]{1,2}", num)
            if top and title:
                names.setdefault(d, {}).setdefault(num, title)
            if top and title and num not in seen:
                seen.add(num)
                sections.append({"number": num, "title": title})
        idx["overview"] = {"doc_ids": docs, "sections": sections, "standards": standards, "names": names}
    return idx["overview"]


def section_outline(metadata: Dict, section: str) -> List[Dict]:
    """Every subclause of one top-level section (e.g. all of '19') in the selected scope, per
    document and in document order: number, title and the first sentence of its text."""
    idx = _bm25_index(metadata)
    if not idx:
        return []
    rows = []
    for i, (cid, md, text) in enumerate(zip(idx["ids"], idx["metadatas"], idx["documents"])):
        num = base_number(md.get("clause_number", ""))
        if top_section(num) != section or num == section:
            continue
        try:
            order = int(cid.split("::")[1])
        except (IndexError, ValueError):
            order = i
        flat = " ".join((text or "").split())
        amend = re.match(r"\W*(Addition|Modification|Replacement)\s*:\s*", flat, re.I)
        if amend:  # "Addition: The ... " -> "Addition - The ..." (the sentence after the keyword)
            rest = re.split(r"(?<=[.;])\s", flat[amend.end():], maxsplit=1)[0]
            first = f"{amend.group(1).capitalize()} - {rest}" if rest else amend.group(1).capitalize()
        else:
            first = re.split(r"(?<=[.:;])\s", flat, maxsplit=1)[0]
        rows.append({"doc_id": md.get("doc_id", ""), "order": order, "number": num,
                     "title": (md.get("title") or "").strip(), "first": first[:220],
                     "standard": md.get("standard_label") or md.get("standard", "")})
    rows.sort(key=lambda r: (r["doc_id"], r["order"]))
    out, seen = [], set()
    for r in rows:
        key = (r["doc_id"], r["number"])
        if key not in seen:  # one line per clause ('(part 2)' pieces share the number)
            seen.add(key)
            out.append(r)
    return out


def top_section(number: str) -> str:
    """'19.11.2' -> '19', 'B.7.1' -> 'Annex B', 'Annex R' -> 'Annex R'."""
    num = base_number(number)
    if num.lower().startswith("annex"):
        return num
    m = re.match(r"([A-Z]{1,2})\.\d", num)
    if m:
        return f"Annex {m.group(1)}"
    return num.split(".")[0]


def query_keyword(question: str, metadata: Dict, top_k: int = 20) -> List[Dict]:
    """BM25 keyword/clause-number search over scoped clauses (index is cached)."""
    import math

    q_terms = set(tokenize(question))
    if not q_terms:
        return []
    idx = _bm25_index(metadata)
    if not idx:
        return []
    n_docs = len(idx["ids"])
    k1, b = 1.5, 0.75
    scored = []
    for i, tf in enumerate(idx["tfs"]):
        dl = idx["lens"][i]
        score = 0.0
        for term in q_terms:
            freq = tf.get(term)
            if not freq:
                continue
            d = idx["df"][term]
            idf = math.log((n_docs - d + 0.5) / (d + 0.5) + 1.0)
            score += idf * (freq * (k1 + 1)) / (freq + k1 * (1 - b + b * dl / max(idx["avgdl"], 1)))
        if score > 0:
            scored.append((score, i))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [
        _format_hit(idx["ids"][i], idx["metadatas"][i], idx["documents"][i], distance=0.0)
        for _, i in scored[:top_k]
    ]


def get_by_number(numbers: List[str], metadata: Dict, doc_id: Optional[str] = None) -> List[Dict]:
    """Exact lookup of clauses (including their '(part N)' pieces) by clause number.
    With doc_id, only that document is searched."""
    nums = sorted({base_number(n) for n in numbers if n})
    if not nums:
        return []
    conds: List[Dict] = [{"base_number": {"$in": nums}}]
    where = _where_filter(metadata)
    if where:
        conds.append(where)
    if doc_id:
        conds.append({"doc_id": {"$eq": doc_id}})
    cond = conds[0] if len(conds) == 1 else {"$and": conds}
    res = _collection.get(where=cond, include=["metadatas", "documents"])
    ids = res.get("ids") or []
    metadatas = res.get("metadatas") or []
    documents = res.get("documents") or []
    hits = [_format_hit(ids[i], metadatas[i], documents[i]) for i in range(len(ids))]
    hits.sort(key=lambda h: (h["number"]))
    return hits
