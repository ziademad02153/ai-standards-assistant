"""FastAPI application for PhotonX.

Serves the React interface (frontend/, built into frontend/dist) and a JSON API covering:
  * auth (login, me)
  * admin taxonomy management (country/category/subcategory/test + files)
  * RAG ingestion (admin uploads standards PDFs -> clauses -> embeddings)
  * chats scoped by the user's selected parameters, with answers prepared as background jobs
  * per-user chat history
"""
from __future__ import annotations

import asyncio
import gc
import hashlib
import json
import mimetypes
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from . import auth, config, database as db, figures, jobs, memory, ollama_client, qa, rag, vector_store
from .database import now
from .plain_math import arabic_order, is_arabic, plain_math

# Windows lets other programs decide what a .js or .css file is; with a wrong entry the browser refuses the interface.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")

app = FastAPI(title="PhotonX", version="1.0.0",
              docs_url="/docs" if config.API_DOCS else None, redoc_url=None,
              openapi_url="/openapi.json" if config.API_DOCS else None)

# The site and the API share one address, so no other site is allowed to call the API (no CORS headers),
# to show the site inside its own page, or to run scripts in it.
_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
        "font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; "
        "frame-ancestors 'self'")


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    response = await call_next(request)
    if not request.url.path.startswith(("/docs", "/openapi.json")):  # the developer pages load outside scripts
        response.headers["Content-Security-Policy"] = _CSP
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


@app.exception_handler(OverflowError)
async def _number_too_big(request: Request, exc: OverflowError):
    return JSONResponse(status_code=404, content={"detail": "Not found"})  # an id larger than the database can hold


def _text(payload: dict, key: str, limit: int, label: Optional[str] = None, strip: bool = True) -> str:
    """A text field of a request: '' when missing; a clear message when it is not text or too long."""
    value = payload.get(key)
    if value is None:
        return ""
    label = label or key.capitalize()
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail=f"{label} must be text")
    value = value.strip() if strip else value
    if len(value) > limit:
        raise HTTPException(status_code=400, detail=f"{label} must be {limit} characters or fewer")
    return value


@app.on_event("startup")
def _startup() -> None:
    db.init()
    resumed = jobs.resume_all()  # answers that were being prepared when the server stopped continue
    if resumed:
        print(f"[jobs] resumed {resumed} interrupted answer(s)")
    _prepare_figures()


@app.on_event("startup")
async def _cut_connections_do_no_harm() -> None:
    """On Windows a browser that closes a page while it loads leaves a long error text in the server window. And a connection
    that is cut in the moment it comes in (a network scan does that) makes Python close the port: the site would run on, but
    never answer anybody again. Here the next connection is taken instead."""
    loop = asyncio.get_running_loop()

    def cut(exc) -> bool:  # the other side has ended the connection
        return isinstance(exc, (ConnectionResetError, ConnectionAbortedError)) or getattr(exc, "winerror", 0) in (64, 1236, 10057)

    def handler(running, context: dict) -> None:
        if not cut(context.get("exception")):
            running.default_exception_handler(context)
    loop.set_exception_handler(handler)

    port = getattr(loop, "_proactor", None)  # the part of Python that takes the connections on Windows
    if port:
        take = port.accept

        async def accept(listener):
            while True:
                try:
                    return await take(listener)
                except OSError as exc:
                    if listener.fileno() == -1:  # the site is being closed
                        raise
                    await asyncio.sleep(0 if cut(exc) else .5)
        port.accept = lambda listener: asyncio.ensure_future(accept(listener))


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
def _user_view(user: dict) -> dict:
    return {"id": user["id"], "username": user["username"], "role": user["role"],
            "permissions": auth.permissions_of(user)}


@app.post("/api/auth/login")
def login(payload: dict, request: Request):
    username = _text(payload, "username", 200)
    password = _text(payload, "password", 200, strip=False)
    ip = request.client.host if request.client else ""
    wait = auth.login_wait(username, ip)
    if wait:
        minutes = -(-wait // 60)
        raise HTTPException(status_code=429, detail=f"Too many wrong attempts. Try again in {minutes} minute{'s' if minutes > 1 else ''}.")
    user = auth.check_login(username, password)
    if not user:
        auth.login_failed(username, ip)
        raise HTTPException(status_code=401, detail="Invalid username or password")
    auth.login_succeeded(username, ip)
    return {"token": auth.create_token(user), "user": _user_view(user)}


@app.get("/api/auth/me")
def me(user: dict = Depends(auth.get_current_user)):
    return _user_view(user)


def _normalize_permissions(raw, role: str = "user") -> dict:
    """The three switches as booleans; an admin created without any gets the admin defaults."""
    if isinstance(raw, str):
        raw = db.loads(raw)
    if not isinstance(raw, dict):
        return auth.permissions_for_role(role)
    return {key: raw.get(key) is True for key in auth.PERMISSIONS}


def _new_password(payload: dict) -> str:
    password = _text(payload, "password", 72, strip=False)  # bcrypt reads 72 bytes at most
    if len(password) < auth.MIN_PASSWORD:
        raise HTTPException(status_code=400, detail=f"Password must be at least {auth.MIN_PASSWORD} characters")
    if len(password.encode("utf-8")) > 72:
        raise HTTPException(status_code=400, detail="Password is too long")
    return password


# ---------------------------------------------------------------------------
# Admin — User Management
# ---------------------------------------------------------------------------
@app.get("/api/admin/users")
def list_users(admin: dict = Depends(auth.require_super_admin)):
    rows = db.q(
        "SELECT id, username, role, permissions, created_at FROM users ORDER BY created_at DESC"
    )
    first = db.q1("SELECT password_hash FROM users WHERE username = ?", config.DEFAULT_ADMIN_USERNAME)
    kept = config.kept_first_password()
    return {
        "items": [
            {
                "id": row["id"],
                "username": row["username"],
                "role": row["role"],
                "permissions": _normalize_permissions(row["permissions"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ],
        # The account made on the first run still has the password it was made with.
        "default_password": bool(first and kept and auth.verify_password(kept, first["password_hash"])),
    }


@app.post("/api/admin/users")
def create_user(payload: dict, admin: dict = Depends(auth.require_super_admin)):
    username = _text(payload, "username", 60)
    role = _text(payload, "role", 20) or "user"
    if len(username) < 3:
        raise HTTPException(status_code=400, detail="Username must be at least 3 characters")
    password = _new_password(payload)
    if role not in {"user", "admin"}:
        raise HTTPException(status_code=400, detail="Role must be 'user' or 'admin'")
    permissions = _normalize_permissions(payload.get("permissions"), role)
    if db.q1("SELECT id FROM users WHERE username = ? COLLATE NOCASE", username):
        raise HTTPException(status_code=409, detail="Username already taken")

    user_id = db.ex(
        "INSERT INTO users (username, password_hash, role, permissions, created_at) VALUES (?,?,?,?,?)",
        username,
        auth.hash_password(password),
        role,
        json.dumps(permissions),
        now(),
    )
    return {"ok": True, "id": user_id, "role": role, "permissions": permissions}


@app.delete("/api/admin/users/{user_id}")
def delete_user(user_id: int, admin: dict = Depends(auth.require_super_admin)):
    if user_id == admin["id"]:
        raise HTTPException(status_code=400, detail="Cannot delete your own account")
    if not db.q1("SELECT id FROM users WHERE id = ?", user_id):
        raise HTTPException(status_code=404, detail="User not found")
    db.ex("DELETE FROM users WHERE id = ?", user_id)
    for chat in db.q("SELECT id FROM chats WHERE user_id = ?", user_id):
        _delete_chat(chat["id"])  # nobody could open them any more; feedback stays, it carries the name
    return {"ok": True}


@app.patch("/api/admin/users/{user_id}/role")
def update_user_role(user_id: int, payload: dict, admin: dict = Depends(auth.require_super_admin)):
    """Change a user's role (user/admin/super_admin) without touching the password."""
    if user_id == admin["id"]:
        raise HTTPException(status_code=400, detail="Cannot change your own role")
    new_role = _text(payload, "role", 20)
    if new_role not in ("user", "admin", "super_admin"):
        raise HTTPException(status_code=400, detail="Role must be 'user', 'admin', or 'super_admin'")
    if new_role == "super_admin" and admin["role"] != "super_admin":
        raise HTTPException(status_code=403, detail="Only super admin can grant super admin access")
    target = db.q1("SELECT * FROM users WHERE id = ?", user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if new_role != target["role"]:  # the switches start at the defaults of the new role
        db.ex("UPDATE users SET role = ?, permissions = ? WHERE id = ?",
              new_role, json.dumps(auth.permissions_for_role(new_role)), user_id)
    return {"ok": True, "role": new_role}


@app.patch("/api/admin/users/{user_id}/password")
def reset_user_password(user_id: int, payload: dict, admin: dict = Depends(auth.require_super_admin)):
    """Super admin password reset without deleting the user or their chats. Every session of that
    user ends; a super admin who changes their own password gets a new token and stays signed in."""
    password = _new_password(payload)
    target = db.q1("SELECT username FROM users WHERE id = ?", user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    db.ex("UPDATE users SET password_hash = ? WHERE id = ?", auth.hash_password(password), user_id)
    if target["username"] == config.DEFAULT_ADMIN_USERNAME and password != config.kept_first_password():
        config.FIRST_PASSWORD_FILE.unlink(missing_ok=True)  # it is of no use any more
    out = {"ok": True}
    if user_id == admin["id"]:
        out["token"] = auth.create_token(db.q1("SELECT * FROM users WHERE id = ?", user_id))
    return out


@app.patch("/api/admin/users/{user_id}/permissions")
def update_user_permissions(user_id: int, payload: dict, admin: dict = Depends(auth.require_super_admin)):
    if not db.q1("SELECT id FROM users WHERE id = ?", user_id):
        raise HTTPException(status_code=404, detail="User not found")
    permissions = _normalize_permissions(payload.get("permissions"))
    db.ex("UPDATE users SET permissions = ? WHERE id = ?", json.dumps(permissions), user_id)
    return {"ok": True, "permissions": permissions}


@app.get("/api/status")
def status(admin: dict = Depends(auth.require_super_admin)):
    """Ollama health for the status line of the super admin."""
    return ollama_client.health()


# ---------------------------------------------------------------------------
# Feedback / Suggestions
# ---------------------------------------------------------------------------
@app.post("/api/feedback")
def create_feedback(payload: dict, user: dict = Depends(auth.get_current_user)):
    kind = _text(payload, "type", 40).lower() or "suggestion"
    if kind not in {"feedback", "suggestion", "wrong_answer", "bug"}:
        kind = "suggestion"
    title = _text(payload, "title", 120)
    message = _text(payload, "message", 5000)
    if not message:
        raise HTTPException(status_code=400, detail="Feedback or suggestion text is required")

    feedback_id = db.ex(
        "INSERT INTO feedback (user_id, username, type, title, message, created_at) VALUES (?,?,?,?,?,?)",
        user["id"], user["username"], kind, title or None, message, now(),
    )
    return {"ok": True, "id": feedback_id, "type": kind}


@app.get("/api/feedback/my")
def my_feedback(user: dict = Depends(auth.get_current_user)):
    rows = db.q(
        "SELECT * FROM feedback WHERE user_id = ? AND deleted_at IS NULL ORDER BY created_at DESC",
        user["id"],
    )
    return {
        "items": [
            {
                "id": row["id"],
                "type": row["type"],
                "title": row["title"],
                "message": row["message"],
                "admin_reply": row["admin_reply"],
                "read": bool(row["read_at"]),
                "created_at": row["created_at"],
                "read_at": row["read_at"],
                "replied_at": row["replied_at"],
            }
            for row in rows
        ]
    }


@app.get("/api/feedback")
def list_feedback(admin: dict = Depends(auth.require_admin)):
    rows = db.q(
        "SELECT * FROM feedback WHERE deleted_at IS NULL ORDER BY read_at IS NOT NULL, created_at DESC"
    )
    return {
        "items": [
            {
                "id": row["id"],
                "user_id": row["user_id"],
                "username": row["username"],
                "type": row["type"],
                "title": row["title"],
                "message": row["message"],
                "admin_reply": row["admin_reply"],
                "read": bool(row["read_at"]),
                "created_at": row["created_at"],
                "read_at": row["read_at"],
                "replied_at": row["replied_at"],
            }
            for row in rows
        ]
    }


@app.get("/api/feedback/unread-count")
def unread_feedback_count(admin: dict = Depends(auth.require_admin)):
    row = db.q1("SELECT COUNT(*) AS c FROM feedback WHERE read_at IS NULL AND deleted_at IS NULL")
    return {"count": row["c"] if row else 0}


@app.post("/api/feedback/{feedback_id}/read")
def mark_feedback_read(feedback_id: int, admin: dict = Depends(auth.require_admin)):
    if not db.q1("SELECT id FROM feedback WHERE id = ? AND deleted_at IS NULL", feedback_id):
        raise HTTPException(status_code=404, detail="Feedback item not found")
    db.ex("UPDATE feedback SET read_at = ? WHERE id = ? AND read_at IS NULL", now(), feedback_id)
    return {"ok": True}


@app.post("/api/feedback/{feedback_id}/reply")
def reply_to_feedback(feedback_id: int, payload: dict, admin: dict = Depends(auth.require_admin)):
    message = _text(payload, "message", 5000, "Reply")
    if not message:
        raise HTTPException(status_code=400, detail="Reply text is required")
    if not db.q1("SELECT id FROM feedback WHERE id = ? AND deleted_at IS NULL", feedback_id):
        raise HTTPException(status_code=404, detail="Feedback item not found")

    db.ex(
        "UPDATE feedback SET admin_reply = ?, replied_at = ?, read_at = ? WHERE id = ?",
        message,
        now(),
        now(),
        feedback_id,
    )
    return {"ok": True, "reply": message}


@app.delete("/api/feedback/{feedback_id}")
def delete_feedback(feedback_id: int, admin: dict = Depends(auth.require_admin)):
    if not db.q1("SELECT id FROM feedback WHERE id = ?", feedback_id):
        raise HTTPException(status_code=404, detail="Feedback item not found")
    db.ex("UPDATE feedback SET deleted_at = ? WHERE id = ?", now(), feedback_id)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Taxonomy (admin manages the selection lists)
# ---------------------------------------------------------------------------
VALID_TYPES = {"country", "category", "subcategory", "test"}


@app.get("/api/taxonomy")
def get_taxonomy(user: dict = Depends(auth.get_current_user)):
    """Return the selection lists for building the cascading dropdowns."""
    out = {t: [] for t in VALID_TYPES}
    for row in db.q("SELECT * FROM taxonomy ORDER BY name"):
        if row["type"] in out:
            out[row["type"]].append({"id": row["id"], "name": row["name"]})
    return out


@app.get("/api/scopes/available")
def available_scopes(user: dict = Depends(auth.get_current_user)):
    """Every (country, category, subcategory, test) that has at least one indexed standard, so the
    dashboard only offers selections that can be answered."""
    combos = set()
    for r in db.q("SELECT country, category, subcategory, test FROM files WHERE ingested=1"):
        if not r["category"] or not r["subcategory"]:
            continue
        for c in parse_countries(r["country"]):
            for t in parse_tests(r["test"]):
                if c and t:
                    combos.add((c, r["category"], r["subcategory"], t))
    keys = ("country", "category", "subcategory", "test")
    return {"scopes": [dict(zip(keys, c)) for c in sorted(combos)]}


@app.post("/api/taxonomy")
def add_taxonomy_item(payload: dict, admin: dict = Depends(auth.require_admin)):
    t = _text(payload, "type", 20)
    name = _text(payload, "name", 80)
    if t not in VALID_TYPES:
        raise HTTPException(status_code=400, detail="Invalid taxonomy type")
    if not name:
        raise HTTPException(status_code=400, detail="Name is required")
    existing = db.q1("SELECT name FROM taxonomy WHERE type=? AND name=? COLLATE NOCASE", t, name)
    if existing:  # "egypt" next to "Egypt" would split the library in two
        raise HTTPException(status_code=409, detail=f'"{existing["name"]}" is already in the list')
    new_id = db.ex(
        "INSERT INTO taxonomy (type, name, created_at) VALUES (?,?,?)", t, name, now()
    )
    return {"id": new_id, "name": name}


@app.delete("/api/taxonomy/{item_id}")
def delete_taxonomy_item(item_id: int, admin: dict = Depends(auth.require_admin)):
    if not db.q1("SELECT id FROM taxonomy WHERE id = ?", item_id):
        raise HTTPException(status_code=404, detail="Item not found")
    db.ex("DELETE FROM taxonomy WHERE id = ?", item_id)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Files (standards PDFs managed by admin)
# ---------------------------------------------------------------------------
def parse_tests(value) -> List[str]:
    """A file can cover several test types. Stored as a JSON list in files.test;
    older rows hold one plain name. Accepts a list, a JSON list or a single name."""
    if isinstance(value, list):
        items = value
    else:
        value = str(value or "").strip()
        if value.startswith("["):
            try:
                items = json.loads(value)
            except ValueError:
                items = [value]
        else:
            items = [value] if value else []
    out: List[str] = []
    for v in items:
        v = str(v).strip()
        if v and v not in out:
            out.append(v)
    return out


# A standard can be valid in several countries: files.country holds a JSON list
# (older rows hold one plain name), parsed the same way as the tests.
parse_countries = parse_tests


def scope_doc_ids(country: str, category: str, subcategory: str, test: str) -> List[str]:
    """Indexed documents for this product, valid in this country, that cover the selected test."""
    rows = db.q(
        "SELECT * FROM files WHERE ingested=1 AND category=? AND subcategory=?",
        category, subcategory,
    )
    return [_doc_id_of(r) for r in rows
            if country in parse_countries(r["country"])
            and (not test or test in parse_tests(r["test"]))]


def _file_row(r: dict) -> dict:
    tests = parse_tests(r["test"])
    countries = parse_countries(r["country"])
    return {
        "id": r["id"],
        "filename": r["filename"],
        "size": r["size"],
        "country": ", ".join(countries),
        "countries": countries,
        "category": r["category"],
        "subcategory": r["subcategory"],
        "test": ", ".join(tests),
        "tests": tests,
        "clauses": r["clauses"],
        "pages_total": r.get("pages_total"),
        "pages_empty": json.loads(r["pages_empty"]) if r.get("pages_empty") else [],
        "ingested": bool(r["ingested"]),
        "created_at": r["created_at"],
    }


@app.get("/api/files")
def list_files(user: dict = Depends(auth.get_current_user)):
    rows = db.q("SELECT * FROM files ORDER BY created_at DESC")
    return {"files": [_file_row(r) for r in rows]}


@app.post("/api/files/upload")
async def upload_files(
    country: str = Form(""),
    category: str = Form(""),
    subcategory: str = Form(""),
    test: str = Form(""),
    files: List[UploadFile] = File(...),
    admin: dict = Depends(auth.require_permission("add_rag")),
):
    """Admin uploads one or more standards PDFs for a selection.

    All files share the same Country/Category/Sub Category/Test so they can be
    embedded and searched together under that option.
    """
    tests = parse_tests(test)
    test = json.dumps(tests, ensure_ascii=False)
    countries = parse_countries(country)
    country = json.dumps(countries, ensure_ascii=False)
    if not (countries and category and subcategory and tests):
        raise HTTPException(
            status_code=400,
            detail="Select all four parameters (Country, Category, Sub Category, Test Type) before uploading.",
        )
    uploaded, duplicates, skipped = [], [], []
    max_bytes = config.MAX_UPLOAD_MB * 1024 * 1024
    known = _scope_hashes(countries, category, subcategory)
    for file in files:
        name = Path((file.filename or "").replace("\\", "/")).name  # never a path sent by the browser
        if not name.lower().endswith(".pdf"):
            skipped.append({"filename": name, "reason": "not a PDF"})
            continue
        doc_id = uuid.uuid4().hex[:16]
        safe_name = f"{doc_id}_{name}"
        dest = config.UPLOAD_DIR / safe_name
        size = 0
        first = True
        too_big = not_pdf = False
        digest = hashlib.sha256()
        # Stream to disk in 1 MB pieces: no whole-file copy in memory.
        with open(dest, "wb") as out:
            while True:
                piece = await file.read(1024 * 1024)
                if not piece:
                    break
                if first:
                    first = False
                    if not piece.startswith(b"%PDF"):
                        not_pdf = True
                        break
                size += len(piece)
                if size > max_bytes:
                    too_big = True
                    break
                digest.update(piece)
                out.write(piece)
        problem = (f"larger than {config.MAX_UPLOAD_MB} MB" if too_big
                   else "not a real PDF" if not_pdf or size == 0 else _pdf_problem(dest))
        if problem:
            dest.unlink(missing_ok=True)
            skipped.append({"filename": name, "reason": problem})
            continue
        sha = digest.hexdigest()
        if sha in known:  # the very same PDF is already in this product's library
            dest.unlink(missing_ok=True)
            duplicates.append({"filename": name, "existing": known[sha]})
            continue
        file_id = db.ex(
            "INSERT INTO files (filename, stored_path, size, country, category, subcategory, test, uploaded_by, clauses, ingested, created_at, sha256)"
            " VALUES (?,?,?,?,?,?,?,?,?,0,?,?)",
            name, str(dest), size, country, category, subcategory, test,
            admin["id"], 0, now(), sha,
        )
        known[sha] = name
        uploaded.append({"id": file_id, "doc_id": doc_id, "filename": name, "size": size})

    if not uploaded:
        reasons = [f"{d['filename']} (already uploaded for this selection)" for d in duplicates] \
            + [f"{d['filename']} ({d['reason']})" for d in skipped]
        raise HTTPException(status_code=409 if duplicates else 400,
                            detail="Nothing was uploaded: " + (", ".join(reasons) or "no files were sent"))
    return {"uploaded": uploaded, "count": len(uploaded), "duplicates": duplicates, "skipped": skipped}


def _pdf_problem(path: Path) -> str:
    """Why this PDF can never be indexed ('' if it can be opened)."""
    import pymupdf as fitz
    from . import pdf_extract
    try:
        with pdf_extract.FITZ_LOCK, fitz.open(str(path)) as pdf:
            if pdf.needs_pass:
                return "password-protected: remove the password first"
            return "" if pdf.page_count else "it has no pages"
    except Exception:  # noqa: BLE001 - whatever the reason, the file cannot be read
        return "damaged, it cannot be opened"


def _scope_hashes(countries: List[str], category: str, subcategory: str) -> Dict[str, str]:
    """sha256 -> filename of the PDFs already in this product's library for any of these
    countries (older rows are hashed once, on first need, and the hash is saved)."""
    out: Dict[str, str] = {}
    rows = db.q("SELECT * FROM files WHERE category=? AND subcategory=?", category, subcategory)
    rows = [r for r in rows if set(parse_countries(r["country"])) & set(countries)]
    for r in rows:
        sha = r["sha256"]
        if not sha:
            try:
                h = hashlib.sha256()
                with open(r["stored_path"], "rb") as fh:
                    for block in iter(lambda: fh.read(1024 * 1024), b""):
                        h.update(block)
                sha = h.hexdigest()
                db.ex("UPDATE files SET sha256=? WHERE id=?", sha, r["id"])
            except OSError:
                continue
        out[sha] = r["filename"]
    return out


def _doc_id_of(row: dict) -> str:
    return Path(row["stored_path"]).name.split("_")[0]


# Indexing runs in a background thread so the browser never waits on one long
# HTTP request, and the UI can poll real progress. One file is indexed at a time
# (the GPU/CPU are shared); others wait in "queued".
_jobs: Dict[int, dict] = {}
_jobs_lock = threading.Lock()
_ingest_slot = threading.Semaphore(1)
# stage -> (percent at start, percent at end, label)
_STAGES = {
    "queued": (0, 0, "Waiting in queue"),
    "extract": (0, 55, "Reading PDF pages"),
    "split": (55, 57, "Detecting clauses"),
    "embed": (57, 97, "Embedding clauses"),
    "store": (97, 100, "Saving to knowledge base"),
}


def _snapshot(job: dict) -> dict:
    snap = {k: job.get(k) for k in
            ("file_id", "filename", "state", "stage", "percent", "done", "total",
             "clauses", "error", "timings", "reindex", "pages_empty")}
    snap["label"] = _STAGES.get(job.get("stage"), (0, 0, ""))[2]
    started = job.get("started")
    end = job.get("finished") or time.time()
    snap["elapsed"] = round(end - started, 1) if started else 0
    pct = job.get("percent") or 0
    snap["eta"] = round(snap["elapsed"] / pct * (100 - pct), 0) if job.get("state") == "running" and pct >= 3 else None
    return snap


def _run_job(file_id: int) -> None:
    job = _jobs[file_id]
    with _ingest_slot:
        job.update(state="running", stage="extract", started=time.time())
        try:
            _index_file(file_id, job)
        except Exception as exc:  # noqa: BLE001 - whatever happens, the job ends with a message
            job.update(state="error", error=_index_error(file_id, job, exc), finished=time.time())
            print(f"Indexing failed for file {file_id}: {exc!r}")


def _index_file(file_id: int, job: dict) -> None:
    row = db.q1("SELECT * FROM files WHERE id = ?", file_id)
    if not row:
        raise ValueError("File not found")
    doc_id = _doc_id_of(row)
    metadata = {
        "source_file": row["filename"],
        "country": ", ".join(parse_countries(row["country"])),
        "category": row["category"] or "",
        "subcategory": row["subcategory"] or "",
        "test": ", ".join(parse_tests(row["test"])),
    }

    def on_progress(stage: str, done: int, total: int) -> None:
        lo, hi, _ = _STAGES[stage]
        frac = (done / total) if total else 1.0
        job.update(stage=stage, done=done, total=total, percent=round(lo + (hi - lo) * frac, 1))

    # A document that is indexed again stays searchable: ingest_pdf replaces its old index at the very end.
    count = rag.ingest_pdf(row["stored_path"], doc_id, metadata, on_progress)
    ptotal, pempty = getattr(rag.ingest_pdf, "last_pages", (None, []))
    db.ex("UPDATE files SET clauses=?, ingested=1, pages_total=?, pages_empty=? WHERE id=?",
          count, ptotal, json.dumps(pempty), file_id)
    try:  # self-check against the PDF itself; never fail the upload because of it
        from . import validate
        rep = validate.validate_document(row["stored_path"], doc_id)
        validate.save_report(doc_id, rep)
        print(validate.summarize(rep, row["filename"]))
    except Exception as exc:  # noqa: BLE001
        print(f"Validation report failed for file {file_id}: {exc!r}")
    job.update(state="done", percent=100, clauses=count, pages_empty=pempty,
               timings={k: round(v, 1) for k, v in getattr(rag.ingest_pdf, "last_timings", {}).items()},
               finished=time.time())
    _prepare_figures(fresh=doc_id)


def _prepare_figures(fresh: str = "") -> None:
    """The drawings and tables of the standards are cut out in the background: those that are missing, and those of a
    document that has just been indexed (fresh)."""
    def documents() -> List[tuple]:
        return [(_doc_id_of(r), r["stored_path"]) for r in db.q("SELECT * FROM files WHERE ingested = 1 ORDER BY id")]

    def clauses(doc_id: str) -> List[tuple]:
        return [(str(r["meta"].get("base_number") or r["meta"].get("clause_number") or ""), r["text"] or "") for r in vector_store.get_document(doc_id)]

    figures.catch_up(documents, clauses, fresh)


def _index_error(file_id: int, job: dict, exc: Exception) -> str:
    """What the admin reads about a failed indexing, after making sure no half-built index is left."""
    row = db.q1("SELECT * FROM files WHERE id = ?", file_id)
    if row and job.get("stage") == "store":  # it failed while the old index was being replaced
        rag.remove_document(_doc_id_of(row))
        db.ex("UPDATE files SET ingested=0, clauses=0 WHERE id=?", file_id)
        row = None
    msg = str(exc) or exc.__class__.__name__
    if "encrypted" in msg.lower():
        msg = "This PDF is password-protected. Remove the password and upload it again."
    elif "Failed to open file" in msg or "cannot open" in msg.lower():
        msg = "This PDF cannot be opened. It may be damaged."
    return msg + (" The previous index is still in use." if row and row["ingested"] else "")


def _start_job(row: dict, reindex: bool) -> dict:
    file_id = row["id"]
    with _jobs_lock:
        old = _jobs.get(file_id)
        if old and old["state"] in ("queued", "running"):
            return _snapshot(old)
        now_t = time.time()
        for k in [k for k, j in _jobs.items() if j.get("finished") and now_t - j["finished"] > 3600]:
            del _jobs[k]  # forget finished jobs after an hour
        _jobs[file_id] = {"file_id": file_id, "filename": row["filename"], "state": "queued",
                          "stage": "queued", "percent": 0, "done": 0, "total": 0,
                          "reindex": reindex, "started": now_t}
        threading.Thread(target=_run_job, args=(file_id,), daemon=True).start()
        return _snapshot(_jobs[file_id])


@app.get("/api/documents/{doc_id}/page/{page}")
def document_page(doc_id: str, page: int, user: dict = Depends(auth.get_current_user)):
    """PNG of one PDF page, so a user can look at a drawing a cited clause refers to.
    `page` uses the same numbering as the sources list (relative to the indexed part of the PDF)."""
    if not re.fullmatch(r"[0-9a-f]{8,32}", doc_id):
        raise HTTPException(status_code=400, detail="Bad document id")
    row = db.q1("SELECT * FROM files WHERE stored_path LIKE ?", f"%{doc_id}_%")
    if not row or not Path(row["stored_path"]).is_file():
        raise HTTPException(status_code=404, detail="Document not found")
    import pymupdf as fitz
    from . import pdf_extract
    with pdf_extract.FITZ_LOCK, fitz.open(row["stored_path"]) as pdf:
        offset, _end = pdf_extract.preferred_page_range(pdf)
        idx = offset + page - 1
        if page < 1 or idx >= pdf.page_count:
            raise HTTPException(status_code=404, detail="Page out of range")
        png = pdf.load_page(idx).get_pixmap(dpi=110).tobytes("png")
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/documents/{doc_id}/figures/{name}")
def document_figure(doc_id: str, name: str, user: dict = Depends(auth.get_current_user)):
    """PNG of one drawing or table, cut out of the page it is printed on (names come with the sources of an answer)."""
    if not re.fullmatch(r"[0-9a-f]{8,32}", doc_id) or not figures.PICTURE_NAME.fullmatch(name):
        raise HTTPException(status_code=400, detail="Bad picture name")
    path = figures.FOLDER / doc_id / f"{name}.png"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Picture not found")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/files/{file_id}/report")
def file_report(file_id: int, admin: dict = Depends(auth.require_super_admin)):
    """Internal quality report of an indexed file (not shown in the UI)."""
    row = db.q1("SELECT * FROM files WHERE id = ?", file_id)
    if not row:
        raise HTTPException(status_code=404, detail="File not found")
    from . import validate
    report = validate.load_report(_doc_id_of(row))
    if report is None:
        raise HTTPException(status_code=404, detail="No report yet - re-index the file to create one")
    return report


@app.post("/api/files/{file_id}/ingest")
def ingest_file(file_id: int, admin: dict = Depends(auth.require_permission("add_rag"))):
    """Start indexing a not-yet-indexed document (returns immediately; poll /progress)."""
    row = db.q1("SELECT * FROM files WHERE id = ?", file_id)
    if not row:
        raise HTTPException(status_code=404, detail="File not found")
    if row["ingested"]:
        return {"state": "done", "clauses": row["clauses"], "message": "Already ingested", "ok": True}
    return _start_job(row, reindex=False)


@app.post("/api/files/{file_id}/reindex")
def reindex_file(file_id: int, admin: dict = Depends(auth.require_permission("update_rag"))):
    """Rebuild a document's clauses and embeddings (returns immediately; poll /progress)."""
    row = db.q1("SELECT * FROM files WHERE id = ?", file_id)
    if not row:
        raise HTTPException(status_code=404, detail="File not found")
    return _start_job(row, reindex=True)


@app.get("/api/files/{file_id}/progress")
def ingest_progress(file_id: int, admin: dict = Depends(auth.require_admin)):
    job = _jobs.get(file_id)
    return _snapshot(job) if job else {"state": "idle", "file_id": file_id}


@app.get("/api/jobs")
def list_jobs(admin: dict = Depends(auth.require_admin)):
    """Active and recently finished indexing jobs (lets the UI resume after a reload)."""
    return {"jobs": [_snapshot(j) for j in list(_jobs.values())]}


@app.post("/api/files/{file_id}/scope")
def set_file_scope(file_id: int, payload: dict, admin: dict = Depends(auth.require_permission("update_rag"))):
    """Assign/re-assign a document's selection scope (fixes 'unscoped' docs).

    Updates the DB row and the vector metadata in place — no re-embedding needed.
    """
    row = db.q1("SELECT * FROM files WHERE id = ?", file_id)
    if not row:
        raise HTTPException(status_code=404, detail="File not found")
    countries = parse_countries(payload.get("countries") if payload.get("countries") is not None
                                else payload.get("country"))
    category = _text(payload, "category", 80)
    subcategory = _text(payload, "subcategory", 80)
    tests = parse_tests(payload.get("tests") if payload.get("tests") is not None else payload.get("test"))
    test = json.dumps(tests, ensure_ascii=False)
    if not (countries and category and subcategory and tests):
        raise HTTPException(status_code=400, detail="All four parameters are required")

    db.ex(
        "UPDATE files SET country=?, category=?, subcategory=?, test=? WHERE id=?",
        json.dumps(countries, ensure_ascii=False), category, subcategory, test, file_id,
    )
    metadata = {
        "source_file": row["filename"],
        "country": ", ".join(countries), "category": category,
        "subcategory": subcategory, "test": ", ".join(tests),
    }
    updated = vector_store.update_scope(_doc_id_of(row), metadata)
    return {"ok": True, "updated": updated}


@app.delete("/api/files/{file_id}")
def delete_file(file_id: int, admin: dict = Depends(auth.require_permission("remove_rag"))):
    row = db.q1("SELECT * FROM files WHERE id = ?", file_id)
    if not row:
        raise HTTPException(status_code=404, detail="File not found")
    job = _jobs.get(file_id)
    if job and job["state"] in ("queued", "running"):
        raise HTTPException(status_code=409, detail="This document is being indexed. Wait for it to finish.")
    # The PDF goes first: if Windows still holds it open, nothing is removed and the admin is told.
    for attempt in range(10):
        try:
            Path(row["stored_path"]).unlink(missing_ok=True)
            break
        except OSError:
            if attempt == 9:
                raise HTTPException(status_code=409, detail="The PDF is open in another program. Close it and delete again.")
            gc.collect()  # releases a page picture or a check of this PDF that has just finished
            time.sleep(0.3)
    from . import validate
    doc_id = _doc_id_of(row)
    rag.remove_document(doc_id)
    (validate.REPORT_DIR / f"{doc_id}.json").unlink(missing_ok=True)
    figures.remove(doc_id)
    db.ex("DELETE FROM files WHERE id = ?", file_id)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Chat sessions (per user)
# ---------------------------------------------------------------------------
def _session_row(r: dict) -> dict:
    return {
        "id": r["id"],
        "country": r["country"],
        "category": r["category"],
        "subcategory": r["subcategory"],
        "test": r["test"],
        "title": r["title"] or "New verification",
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    }


def _chat_meta(chat_id: int, user_id: int) -> dict:
    row = db.q1("SELECT * FROM chats WHERE id = ? AND user_id = ?", chat_id, user_id)
    if not row:
        raise HTTPException(status_code=404, detail="Chat not found")
    return row


@app.post("/api/chats")
def create_chat(payload: dict, user: dict = Depends(auth.get_current_user)):
    """Create a chat for the selected parameters."""
    country, category, subcategory, test = (_text(payload, k, 80) for k in ("country", "category", "subcategory", "test"))

    if not (country and category and subcategory and test):
        raise HTTPException(status_code=400, detail="All four parameters are required")
    # A file can cover several tests; the chat may use every file that covers this one.
    if not scope_doc_ids(country, category, subcategory, test):
        raise HTTPException(status_code=400, detail="No indexed standard for this selection yet")
    ollama_client.warm_up()  # a question follows: the models are loaded meanwhile

    chat_id = db.ex(
        "INSERT INTO chats (user_id, country, category, subcategory, test, title, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        user["id"], country, category, subcategory, test, "New verification", now(), now(),
    )
    return _session_row(db.q1("SELECT * FROM chats WHERE id = ?", chat_id))


@app.get("/api/chats")
def list_chats(user: dict = Depends(auth.get_current_user)):
    rows = db.q("SELECT * FROM chats WHERE user_id = ? ORDER BY updated_at DESC", user["id"])
    return {"chats": [_session_row(r) for r in rows]}


@app.get("/api/chats/{chat_id}")
def get_chat(chat_id: int, user: dict = Depends(auth.get_current_user)):
    row = _chat_meta(chat_id, user["id"])
    msgs = db.q("SELECT * FROM messages WHERE chat_id = ? ORDER BY created_at", chat_id)
    standards: List[str] = []
    if not msgs:  # shown on the empty chat: the standards the answers will come from
        try:
            ids = scope_doc_ids(row["country"], row["category"], row["subcategory"], row["test"])
            idx = vector_store._bm25_index({"doc_ids": ids}) if ids else None
            if idx:
                standards = sorted({md.get("standard_label") or md.get("standard") or ""
                                    for md in idx["metadatas"]} - {""})
        except Exception:  # noqa: BLE001 - informative only
            standards = []
    return {
        "chat": _session_row(row),
        "standards": standards,
        "messages": [
            {
                "id": m["id"],
                "role": m["role"],
                "content": m["content"],
                "sources": figures.attach(db.loads(m["sources"]) or []),
                "qa": db.loads(m["qa"]),
                "steps": db.loads(m["steps"]) or [],
                "created_at": m["created_at"],
            }
            for m in msgs
        ],
        "job": jobs.view(jobs.active_for_chat(chat_id)),
    }


@app.patch("/api/chats/{chat_id}")
def rename_chat(chat_id: int, payload: dict, user: dict = Depends(auth.get_current_user)):
    _chat_meta(chat_id, user["id"])
    title = _text(payload, "title", 500)
    if not title:
        raise HTTPException(status_code=400, detail="Chat title is required")
    db.ex("UPDATE chats SET title = ?, updated_at = ? WHERE id = ?", title[:80], now(), chat_id)
    return {"ok": True, "title": title[:80]}


@app.delete("/api/chats/{chat_id}")
def delete_chat(chat_id: int, user: dict = Depends(auth.get_current_user)):
    _chat_meta(chat_id, user["id"])
    _delete_chat(chat_id)
    return {"ok": True}


def _delete_chat(chat_id: int) -> None:
    """The chat goes first: an answer still being prepared for it notices and stops (see jobs.py)."""
    db.ex("DELETE FROM chats WHERE id = ?", chat_id)
    db.ex("DELETE FROM messages WHERE chat_id = ?", chat_id)
    db.ex("DELETE FROM answer_jobs WHERE chat_id = ?", chat_id)


# ---------------------------------------------------------------------------
# Correction Memory (learned rules)
# ---------------------------------------------------------------------------
@app.get("/api/corrections")
def get_corrections(user: dict = Depends(auth.get_current_user)):
    return {"corrections": memory.list_corrections()}


@app.post("/api/corrections")
def create_correction(payload: dict, user: dict = Depends(auth.require_admin)):
    text = _text(payload, "text", 2000)
    scope = payload.get("scope") if isinstance(payload.get("scope"), dict) else {}
    source = _text(payload, "source", 2000)
    try:
        row = memory.add_correction(text, scope, source, user["id"])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return row


@app.patch("/api/corrections/{cid}")
def toggle_correction(cid: int, payload: dict, user: dict = Depends(auth.require_admin)):
    memory.set_active(cid, bool(payload.get("active", True)))
    return {"ok": True}


@app.delete("/api/corrections/{cid}")
def remove_correction(cid: int, user: dict = Depends(auth.require_admin)):
    memory.delete_correction(cid)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Chat prompt commands
# ---------------------------------------------------------------------------
@app.get("/api/commands")
def list_commands(user: dict = Depends(auth.get_current_user)):
    rows = db.q("SELECT id, title, prompt, created_at FROM commands ORDER BY title COLLATE NOCASE")
    return {"commands": rows}


@app.post("/api/commands")
def create_command(payload: dict, admin: dict = Depends(auth.require_admin_only)):
    title = payload.get("title")
    prompt = payload.get("prompt")
    if not isinstance(title, str) or not title.strip():
        raise HTTPException(status_code=400, detail="Command name is required")
    if not isinstance(prompt, str) or not prompt.strip():
        raise HTTPException(status_code=400, detail="Command prompt is required")
    title = title.strip()
    prompt = prompt.strip()
    if len(title) > 80:
        raise HTTPException(status_code=400, detail="Command name must be 80 characters or fewer")
    if len(prompt) > 8000:
        raise HTTPException(status_code=400, detail="Command prompt must be 8000 characters or fewer")

    command_id = db.ex(
        "INSERT INTO commands (title, prompt, created_by, created_at) VALUES (?,?,?,?)",
        title, prompt, admin["id"], now(),
    )
    return db.q1(
        "SELECT id, title, prompt, created_at FROM commands WHERE id = ?", command_id
    )


@app.delete("/api/commands/{command_id}")
def delete_command(command_id: int, admin: dict = Depends(auth.require_admin_only)):
    if not db.q1("SELECT id FROM commands WHERE id = ?", command_id):
        raise HTTPException(status_code=404, detail="Command not found")
    db.ex("DELETE FROM commands WHERE id = ?", command_id)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Answers: prepared by a background job (see jobs.py) that survives a closed tab, a lost network
# and a server restart. The page asks, then follows the job.
# ---------------------------------------------------------------------------
@app.post("/api/warm-up")
def warm_up(user: dict = Depends(auth.get_current_user)):
    """The user started to type a question: the AI server gets its models ready meanwhile."""
    ollama_client.warm_up()
    return {"ok": True}


@app.post("/api/chats/{chat_id}/ask")
def ask_chat(chat_id: int, payload: dict, user: dict = Depends(auth.get_current_user)):
    chat = _chat_meta(chat_id, user["id"])
    question = _text(payload, "question", 4000)
    if not question:
        raise HTTPException(status_code=400, detail="Question is required")
    working = db.q1("SELECT id FROM answer_jobs WHERE chat_id = ? AND status IN ('running','waiting')", chat_id)
    if working:
        raise HTTPException(status_code=409, detail="An answer is still being prepared for this chat")

    metadata = {
        "country": chat["country"] or "",
        "category": chat["category"] or "",
        "subcategory": chat["subcategory"] or "",
        "test": chat["test"] or "",
    }
    # Search only the documents of this product that cover the chat's test.
    metadata["doc_ids"] = scope_doc_ids(metadata["country"], metadata["category"],
                                        metadata["subcategory"], metadata["test"])

    db.ex(
        "INSERT INTO messages (chat_id, role, content, sources, created_at) VALUES (?,?,?,?,?)",
        chat_id, "user", question, None, now(),
    )
    if (chat["title"] or "New verification") == "New verification":
        title = question if len(question) <= 60 else question[:60].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"
        db.ex("UPDATE chats SET title=?, updated_at=? WHERE id=?", title, now(), chat_id)
    else:
        db.ex("UPDATE chats SET updated_at=? WHERE id=?", now(), chat_id)

    job_id = jobs.create(chat_id, user["id"], question, metadata)
    return {"job": jobs.view(jobs.get(job_id))}


def _own_job(job_id: int, user: dict) -> dict:
    row = jobs.get(job_id)
    if not row or not db.q1("SELECT id FROM chats WHERE id = ? AND user_id = ?", row["chat_id"], user["id"]):
        raise HTTPException(status_code=404, detail="Job not found")
    return row


@app.get("/api/jobs/{job_id}")
def get_job(job_id: int, user: dict = Depends(auth.get_current_user)):
    return {"job": jobs.view(_own_job(job_id, user))}


@app.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: int, user: dict = Depends(auth.get_current_user)):
    row = _own_job(job_id, user)
    if row["status"] != "error":
        raise HTTPException(status_code=409, detail="Only a failed answer can be retried")
    jobs.retry(job_id)
    return {"job": jobs.view(jobs.get(job_id))}


# ---------------------------------------------------------------------------
# Excel export of a chat (a real .xlsx: wide wrapped columns, so every answer is readable)
# ---------------------------------------------------------------------------
def _plain_answer(md: str) -> str:
    """Answer text for a spreadsheet cell: markdown marks removed, tables as 'a | b | c' lines."""
    import re
    out = []
    for line in plain_math(md).splitlines():
        if re.match(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$", line):
            continue  # table separator row
        if line.strip().startswith("|"):
            line = " | ".join(c.strip() for c in line.strip().strip("|").split("|"))
        line = re.sub(r"^\s{0,3}#{1,6}\s*", "", line)
        line = re.sub(r"^(\s*)[-*]\s+", r"\1• ", line)
        line = re.sub(r"(\*\*|__)(.+?)\1", r"\2", line)
        line = re.sub(r"`([^`]*)`", r"\1", line)
        out.append(line.rstrip())
    return arabic_order(re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip())


@app.get("/api/chats/{chat_id}/export.xlsx")
def export_chat_xlsx(chat_id: int, user: dict = Depends(auth.get_current_user)):
    import io
    import re

    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Alignment, Font, PatternFill

    chat = _chat_meta(chat_id, user["id"])
    msgs = db.q("SELECT * FROM messages WHERE chat_id = ? ORDER BY created_at, id", chat_id)
    pairs, question = [], ""
    for m in msgs:
        if m["role"] == "user":
            question = m["content"]
        elif m["content"]:
            pairs.append((question, m))
            question = ""
    if not pairs:
        raise HTTPException(status_code=400, detail="Nothing to export yet: ask a question first")

    wb = Workbook()
    ws = wb.active
    ws.title = "Answers"
    head = ["No.", "Question", "Answer", "Clauses used", "Country", "Category", "Product", "Test type"]
    widths = [6, 38, 90, 28, 14, 18, 22, 20]
    ws.append(head)
    for col, w in enumerate(widths, start=1):
        c = ws.cell(row=1, column=col)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0086C4")
        c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[c.column_letter].width = w
    ws.freeze_panes = "A2"
    for i, (q, m) in enumerate(pairs, start=1):
        cited = qa._cited(m["content"])
        used, seen = [], set()
        for src in db.loads(m["sources"]) or []:
            base = re.sub(r"\s*\(part\s+\d+\)\s*$", "", str(src.get("clause") or ""), flags=re.I).strip().casefold()
            label = str(src.get("clause") or "")
            std = src.get("standard") or ""
            key = (std, base)
            if base in cited and key not in seen:
                seen.add(key)
                used.append(f"{label} ({std})" if std else label)
        row = [arabic_order(q), _plain_answer(m["content"]), "\n".join(used),
               chat["country"], chat["category"], chat["subcategory"], chat["test"]]
        ws.append([i] + [ILLEGAL_CHARACTERS_RE.sub("", str(v or ""))[:32000] for v in row])
        for c in ws[ws.max_row][1:]:
            c.data_type = "s"  # text that starts with "=" stays text, never a formula
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=True, readingOrder=2 if is_arabic(str(c.value or "")) else 0)

    buf = io.BytesIO()
    wb.save(buf)
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="chat.xlsx"'},
    )


# ---------------------------------------------------------------------------
# Static SPA: the built React interface (frontend/dist). Its files under /assets carry a content
# hash in their names; index.html names the current ones, so it is never cached.
# ---------------------------------------------------------------------------
@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def unknown_service(rest: str):
    raise HTTPException(status_code=404, detail="No such service")


@app.get("/{full_path:path}")
def serve_spa(full_path: str):
    index = config.FRONTEND_DIR / "index.html"
    root = config.FRONTEND_DIR.resolve()
    # Only files inside the frontend folder. "\\computer\share" and "//computer/share" are folders of another computer to
    # Windows, and resolve() would already call that computer: such an address is sorted out before.
    inside = bool(full_path) and not full_path.startswith("/") and not re.search(r"[\\:\x00]", full_path)
    target = (root / full_path).resolve() if inside else root
    if inside and target.is_relative_to(root) and target.is_file():
        return FileResponse(str(target))
    if index.exists():
        return FileResponse(str(index), headers={"Cache-Control": "no-cache"})
    return {"detail": "The API is running, but the interface is not built yet. Run `npm run build` in the project folder."}


if __name__ == "__main__":
    import os

    import uvicorn

    port = int(os.environ.get("PORT", "8900"))
    uvicorn.run("backend.main:app", host="0.0.0.0", port=port, reload=True)
