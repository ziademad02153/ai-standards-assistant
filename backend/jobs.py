"""Answer jobs: an answer is prepared by a background worker, not by the browser connection.

The job and its steps live in the database, so closing the tab, losing the network or restarting
the server does not lose the work: the page re-attaches to the job, and a job that was interrupted
by a server restart is started again at start-up. While the model server (Ollama) is unreachable the
job waits and retries by itself.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Dict, List, Optional

from . import config, database as db, memory, ollama_client, qa, rag
from .database import now

RETRY_EVERY = 15          # seconds between attempts while the model server is unreachable
GIVE_UP_AFTER = 3600      # seconds of waiting after which the job is reported as failed

ACTIVE = ("running", "waiting")

_live: set = set()
_live_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Job record
# ---------------------------------------------------------------------------
def view(row: Optional[dict]) -> Optional[dict]:
    """The job as the page needs it: steps with their seconds, the running one counted up to now."""
    if not row:
        return None
    t = now()
    steps = []
    for s in db.loads(row["steps"]) or []:
        sec = s.get("seconds")
        steps.append({"name": s["name"], "seconds": sec if sec is not None else round(t - s["started"], 1),
                      "done": sec is not None})
    finished = row["finished"]
    return {
        "id": row["id"],
        "chat_id": row["chat_id"],
        "question": row["question"],
        "status": row["status"],
        "steps": steps,
        "error": row["error"],
        "elapsed": round((finished or t) - row["started"], 1),
        "message_id": row["message_id"],
    }


def get(job_id: int) -> Optional[dict]:
    return db.q1("SELECT * FROM answer_jobs WHERE id = ?", job_id)


def active_for_chat(chat_id: int) -> Optional[dict]:
    """The job the chat page should show: one that is working, or one that failed and awaits a retry."""
    return db.q1(
        "SELECT * FROM answer_jobs WHERE chat_id = ? AND status IN ('running','waiting','error')"
        " ORDER BY id DESC LIMIT 1", chat_id)


def _save(job_id: int, **fields) -> None:
    cols = ", ".join(f"{k} = ?" for k in fields)
    db.ex(f"UPDATE answer_jobs SET {cols} WHERE id = ?", *fields.values(), job_id)


# ---------------------------------------------------------------------------
# Start / resume
# ---------------------------------------------------------------------------
def create(chat_id: int, user_id: int, question: str, metadata: Dict) -> int:
    # An earlier failed attempt is dismissed: the user has moved on with a new question.
    db.ex("UPDATE answer_jobs SET status = 'dismissed' WHERE chat_id = ? AND status = 'error'", chat_id)
    job_id = db.ex(
        "INSERT INTO answer_jobs (chat_id, user_id, question, metadata, status, steps, started, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        chat_id, user_id, question, db.dumps(metadata), "running", "[]", now(), now(),
    )
    start(job_id)
    return job_id


def start(job_id: int) -> None:
    with _live_lock:
        if job_id in _live:
            return
        _live.add(job_id)
    threading.Thread(target=_run, args=(job_id,), name=f"answer-job-{job_id}", daemon=True).start()


def retry(job_id: int) -> None:
    _save(job_id, status="running", error=None, steps="[]", begun=0, started=now(), finished=None, updated_at=now())
    start(job_id)


def resume_all() -> int:
    """At server start: every job that was working when the server stopped is started again. One whose work has begun four
    times and never came to an end is left to the user: it may be the very thing that ends the server."""
    db.ex("UPDATE answer_jobs SET status = 'error', error = ?, finished = ?, updated_at = ?"
          " WHERE status IN ('running','waiting') AND begun > 3",
          "This answer was cut off several times because the site was restarted.", now(), now())
    rows = db.q("SELECT id FROM answer_jobs WHERE status IN ('running','waiting')")
    for r in rows:
        _save(r["id"], status="running", error=None, steps="[]", started=now(), updated_at=now())
        start(r["id"])
    return len(rows)


# ---------------------------------------------------------------------------
# The pipeline
# ---------------------------------------------------------------------------
class ChatDeleted(Exception):
    """The user deleted the chat (or the account was deleted) while its answer was being prepared."""


def _run(job_id: int) -> None:
    try:
        _pipeline(job_id)
    except ChatDeleted:
        db.ex("DELETE FROM answer_jobs WHERE id = ?", job_id)
    except Exception as exc:  # noqa: BLE001 - reported on the job, never lost
        _save(job_id, status="error", error=str(exc)[:500], finished=now(), updated_at=now())
        print(f"[jobs] job {job_id} failed: {exc!r}")
    finally:
        with _live_lock:
            _live.discard(job_id)


# The model sometimes speaks about its own input ("the provided context"), which means nothing to an engineer.
_FOUND_IN = re.compile(r"\b(clauses?|text|excerpts?)( found)? in the (?:(?:provided|available|retrieved)\s+)?context\b", re.I)
# "was found in the provided clause text of IEC 60335-2-40" is "was found in IEC 60335-2-40" for the reader.
_TEXT_OF = re.compile(
    r"(\bfound\s+)?\bin\s+(?:the\s+|this\s+|any\s+)?(?:(?:provided|available|retrieved|given)\s+(?:clause\s+)?(?:context|text|excerpts?|clauses)"
    r"|(?:clause\s+)?(?:context|text|excerpts?|clauses)\s+(?:provided|available|retrieved|found|given))\s+(?:of|from|in)\s+(?:the\s+)?"
    r"(?=(?:EN\s+|BS\s+)*(?:IEC|EN|ISO|CISPR|BS)\b)", re.I)
_PROVIDED = re.compile(r"\bthe\s+provided\s+(selection|set|list)(?:\s+of\s+(?:clauses|standards|documents))?\b", re.I)
_INPUT_WORDS = re.compile(
    r"\b(?:the\s+)?(?:provided|available|retrieved)\s+(?:(context|text|excerpts?)|(clauses))\b"
    r"|\bthe\s+context\b(?!\s+of\b)", re.I)


_NUMBERS = r"\d+(?:\s*(?:,|and|to|-|–|و)\s*\d+)*"
_TABLE_IN_PIECE = re.compile(r"\[((?:Table|Figure)\s+[A-Z]*\.?\d+)\b[^\[\]]*\bpieces?\s+" + _NUMBERS + r"[^\[\]]*\]", re.I)
_PIECE = re.compile(
    r"\s*\[[^\[\]]*\bcontext pieces?\b[^\[\]]*\]"
    r"|\s*\((?:(?:in|from|see|continued),?\s+)?(?:the\s+)?(?:context\s+)?pieces?\s+" + _NUMBERS + r"\)"
    r"|,?\s+(?:in|from|of)\s+(?:the\s+)?context\s+pieces?\s+" + _NUMBERS, re.I)


_TABLE_CITE = re.compile(r"\[(\s*(?:Tables?|Figures?)\s+[A-Z]{0,2}\.?\d[^\[\]]*)\]", re.I)
_TABLE_NAME = re.compile(r"\b(Table|Figure)s?\s+((?:[A-Z]{1,2}\.)?\d+(?:\.\d+)*)\b", re.I)


def _cite_tables(text: str, hits: List[Dict]) -> str:
    """"[Table 3 - Load profile M]" names a table but no clause, so the reader cannot open it. The clause that
    holds the table is named with it: "[8, Table 3]"."""
    def holder(name: str) -> str:
        caption = re.compile(rf"(?mi)^\W*{re.escape(name)}\s*[\u2010-\u2015:-]")
        found = {(h.get("doc_id"), rag.vs_base(h["number"])) for h in hits
                 if not h.get("outline") and caption.search(h.get("text", ""))}
        return found.pop()[1] if len(found) == 1 else ""

    def swap(m: "re.Match") -> str:
        inner = m.group(1)
        if re.search(r"\bAnnex\b|\bClause\b", inner, re.I) or qa._cited(m.group(0)):  # the clause is already there
            return m.group(0)
        inner = re.sub(r"(?i)\b(Table|Figure)s?\s+(\d+)\s*(?:,|and|&)\s*(\d+)\b", r"\1 \2, \1 \3", inner)  # "Tables 5 and 6"
        tables = list(dict.fromkeys(f"{kind.capitalize()} {num}" for kind, num in _TABLE_NAME.findall(inner)))
        groups: Dict[str, List[str]] = {}
        for t in tables:
            groups.setdefault(holder(t), []).append(t)
        return " ".join("[" + ", ".join(([clause] if clause else []) + names) + "]" for clause, names in groups.items()) or m.group(0)
    return _TABLE_CITE.sub(swap, text)


_CITED_TWICE = re.compile(r"(\[[^\[\]\n]{1,60}\])(?:(?:\s*(?:,|;|،|and|و)\s*|\s*)\1)+")
_BARE_CLOSING_LINE = re.compile(r"(?im)^(\W*clauses used\W*?:[\s*_]*)([^\[\]\n]+)$")
_CLOSING_LINE = re.compile(r"(?im)^(\W*clauses used\W*?:\W*?)(\[.+)$")


def _cite_once(text: str) -> str:
    """"[8] and [8]": two pieces of one long clause, which are the same clause for the reader. So is "[5.7 Addition]"."""
    text = re.sub(r"(?i)\[((?:[A-Z]{1,2}\.)?\d+(?:\.\d+)*) (?:addition|modification|replacement)\]", r"[\1]", text)
    text = _CITED_TWICE.sub(r"\1", text)
    def tidy(m: "re.Match") -> str:
        listed = re.findall(r"\[[^\[\]]+\]", m.group(2))
        rest = re.sub(r"\[[^\[\]]+\]|[\s,;.،]|\band\b|و", "", m.group(2))
        return m.group(1) + ", ".join(dict.fromkeys(listed)) if not rest else m.group(0)

    def bracket(m: "re.Match") -> str:  # "Clauses used: 16.2, 13.2" -> "[16.2], [13.2]"
        named = [t.strip(" .*_") for t in re.split(r"[,;،]|\band\b", m.group(2))]
        return m.group(1) + ", ".join(f"[{t}]" for t in dict.fromkeys(named)) if all(qa._CITE.match(t) for t in named) else m.group(0)
    return _CLOSING_LINE.sub(tidy, _BARE_CLOSING_LINE.sub(bracket, text))


# "في السياق", "في النص المقدم"; "في سياق الاختبار" and "في هذا السياق" are ordinary Arabic.
_GIVEN_AR = r"(?:المقدمة|المقدم|المتاحة|المتاح|المرفقة|المرفق|المعطاة|المعطى|المتوفرة|المتوفر|الحالي)"
_INPUT_WORDS_AR = re.compile(
    rf"(?<!هذا )(?<![\u0621-\u064a])(و?)(?:(?:بنود|نصوص|نص)\s+)?"
    rf"(?:السياق(?:\s+{_GIVEN_AR})?|(?:النص|النصوص|البنود|المستندات|الوثائق)\s+{_GIVEN_AR})(?![\u0621-\u064a])")


def _reader_wording(text: str) -> str:
    def swap(m: "re.Match") -> str:
        out = "the clauses found" if m.group(2) else "the clause text found"
        return out[0].upper() + out[1:] if m.group(0)[0].isupper() else out
    text = _TABLE_IN_PIECE.sub(r"(\1)", text)  # "[Table 3 summary in context piece 2]" -> "(Table 3)"
    text = _TEXT_OF.sub(lambda m: "found in " if m.group(1) else "in the clauses found in ", text)
    text = _PROVIDED.sub(r"this \1", _FOUND_IN.sub(r"\1 found", text))  # "the clauses found in the provided context"
    text = _INPUT_WORDS_AR.sub(r"\1البنود التي تم العثور عليها", text)
    return _INPUT_WORDS.sub(swap, _PIECE.sub("", text))


def _pipeline(job_id: int) -> None:
    job = get(job_id)
    question = job["question"]
    metadata = db.loads(job["metadata"]) or {}
    chat_id = job["chat_id"]
    steps: List[dict] = []

    def flush() -> None:
        _save(job_id, steps=db.dumps(steps), updated_at=now())

    def close_running() -> None:
        for s in steps:
            if s["seconds"] is None:
                s["seconds"] = round(now() - s["started"], 1)

    def still_wanted() -> None:
        if not db.q1("SELECT id FROM chats WHERE id = ?", chat_id):
            raise ChatDeleted()

    def begin(name: str) -> None:
        still_wanted()
        close_running()
        if not steps:
            db.ex("UPDATE answer_jobs SET begun = begun + 1 WHERE id = ?", job_id)  # see resume_all
        for i, s in enumerate(steps):  # a retried step starts again; the steps after it are redone
            if s["name"] == name:
                del steps[i:]
                break
        steps.append({"name": name, "started": now(), "seconds": None})
        flush()

    def attempt(fn):
        """Run one stage; while the model server is down, wait and try again."""
        waited_since = None
        while True:
            still_wanted()
            server = ollama_client.health()
            absent = [m for m in server["missing"] if m != config.OCR_MODEL]  # that one is only for new standards
            try:
                if not server["online"]:  # a stuck server takes the call and never answers it
                    raise ollama_client.OllamaError("The AI server does not answer")
                if absent:
                    raise ollama_client.OllamaError(f"The AI server works, but this model is not installed on it: {', '.join(absent)}.")
                result = fn()
                if waited_since is not None:
                    _save(job_id, status="running", error=None, updated_at=now())
                return result
            except ollama_client.OllamaError as exc:
                if waited_since is None:  # once per pause, for the log
                    print(f"[jobs] job {job_id} waits for the AI server: {exc} {server.get('error', '')}")
                waited_since = waited_since or now()
                if now() - waited_since > GIVE_UP_AFTER:
                    raise
                _save(job_id, status="waiting", updated_at=now(),
                      error=f"{exc} The answer continues by itself as soon as it is there." if absent else
                      "The AI server is busy or not reachable right now. The answer continues by itself as soon as it is back.")
                time.sleep(RETRY_EVERY)

    history = db.q("SELECT role, content FROM messages WHERE chat_id = ? ORDER BY created_at DESC LIMIT 6", chat_id)[::-1]
    if history and history[-1]["role"] == "user" and history[-1]["content"] == question:
        history = history[:-1]

    hits = attempt(lambda: rag.retrieve(question, metadata, history, on_step=begin))
    sources = rag.format_sources(hits)
    messages = rag.build_messages(question, hits, history, memory.relevant_corrections(metadata), metadata)

    begin("Writing the answer")

    def write() -> tuple:
        parts, checked = [], now()
        for piece in ollama_client.chat_stream(messages):
            parts.append(piece)
            if now() - checked > 2:  # a deleted chat frees the model server at once
                still_wanted()
                checked = now()
        return rag.split_evidence("".join(parts))
    evidence, full_answer = attempt(write)
    if not full_answer:
        evidence, full_answer = attempt(write)
        if not full_answer:
            raise RuntimeError("The AI server returned an empty answer.")

    print(f"[jobs] job {job_id} answered from: {evidence[:400]!r}")
    qa_result = None
    if config.QA_ENABLED and full_answer.strip():
        begin("Checking the citations")

        def check():
            return qa.check_and_fix(question, full_answer, hits, metadata, evidence=evidence)
        try:
            full_answer, qa_result = attempt(check)
        except ollama_client.OllamaError:
            qa_result = None  # never block the answer if the checker is down

    full_answer = _cite_once(_reader_wording(_cite_tables(full_answer, hits)))
    # A "Clauses used: None ..." line adds nothing for the reader when no clause applied.
    full_answer = re.sub(r"\n*[*_]*Clauses used:?[*_]*\s*(None|N/A|-)\b[^\n]*\s*$", "", full_answer.rstrip(), flags=re.I)
    close_running()
    still_wanted()
    message_id = db.ex(
        "INSERT INTO messages (chat_id, role, content, sources, qa, steps, created_at) VALUES (?,?,?,?,?,?,?)",
        chat_id, "assistant", full_answer, db.dumps(sources),
        db.dumps(qa_result) if qa_result else None,
        db.dumps([{"name": s["name"], "seconds": s["seconds"]} for s in steps]), now(),
    )
    _save(job_id, status="done", steps=db.dumps(steps), message_id=message_id, finished=now(),
          error=None, updated_at=now())
