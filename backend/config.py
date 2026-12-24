"""Central configuration for PhotonX.

All paths are resolved relative to the workspace root so the app is portable.
Environment variables, or the same names in the file .env, override the important runtime values.
"""
from __future__ import annotations

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
BACKEND_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = BACKEND_DIR.parent
# The site: the React interface in frontend/, built by `npm run build` into frontend/dist.
FRONTEND_DIR = WORKSPACE_ROOT / "frontend" / "dist"
DATA_DIR = WORKSPACE_ROOT / "data"
UPLOAD_DIR = WORKSPACE_ROOT / "uploads"
CHROMA_DIR = DATA_DIR / "chroma"

DB_PATH = DATA_DIR / "photonx.db"

for _p in (DATA_DIR, UPLOAD_DIR, CHROMA_DIR):
    _p.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# Security
# ---------------------------------------------------------------------------
# Used to sign JWT session tokens. Never a value written in the code: env var, or a random
# secret created once on this machine and kept in data/ (outside the served frontend).
def _jwt_secret() -> str:
    env = os.environ.get("PHOTONX_JWT_SECRET")
    if env:
        return env
    path = DATA_DIR / ".jwt_secret"
    if path.exists() and path.read_text(encoding="utf-8").strip():
        return path.read_text(encoding="utf-8").strip()
    import secrets
    value = secrets.token_urlsafe(48)
    path.write_text(value, encoding="utf-8")
    return value


JWT_SECRET = _jwt_secret()
JWT_ALGORITHM = "HS256"
TOKEN_TTL_HOURS = int(os.environ.get("PHOTONX_TOKEN_TTL_HOURS", "72"))

# ---------------------------------------------------------------------------
# Ollama server
# ---------------------------------------------------------------------------
# The address of the server in use stands in the file .env (see .env.example) or in the environment.
OLLAMA_HOST = os.environ.get("PHOTONX_OLLAMA_HOST", "http://localhost:11434").rstrip("/")

CHAT_MODEL = os.environ.get("PHOTONX_CHAT_MODEL", "qwen3.5:35b-a3b")
EMBED_MODEL = os.environ.get("PHOTONX_EMBED_MODEL", "bge-m3:latest")
OCR_MODEL = os.environ.get("PHOTONX_OCR_MODEL", "deepseek-ocr:latest")  # reads scanned pages

# Set PHOTONX_ENABLE_THINKING=1 to enable model thinking where supported.
ENABLE_THINKING = os.environ.get("PHOTONX_ENABLE_THINKING", "0") == "1"

# Generation defaults tuned for grounded, citation-focused standards Q&A.
CHAT_OPTIONS = {
    "temperature": 0.2,
    "top_p": 0.9,
    "num_ctx": int(os.environ.get("PHOTONX_NUM_CTX", "32768")),
}

# ---------------------------------------------------------------------------
# QA Gate: every answer is checked against its clauses before it is shown
# ---------------------------------------------------------------------------
# A score of 0-100 says how well the answer is supported by the retrieved
# clauses. Below the threshold it is corrected (see QA_REVISE).
QA_ENABLED = os.environ.get("PHOTONX_QA_ENABLED", "1") == "1"
# "fast" = instant check without a model (cited clauses + numbers must exist in the context).
# "llm"  = also ask the judge model (slow, and it is the same model that wrote the answer).
QA_MODE = os.environ.get("PHOTONX_QA_MODE", "fast")
# If the check finds a wrong value/clause, silently let the model correct the answer once.
QA_REVISE = os.environ.get("PHOTONX_QA_REVISE", "1") == "1"
QA_THRESHOLD = int(os.environ.get("PHOTONX_QA_THRESHOLD", "95"))  # 0-100
# Judge model (defaults to the chat model; can be a different one).
QA_MODEL = os.environ.get("PHOTONX_QA_MODEL", CHAT_MODEL)
# If true, low-score answers are hidden/blocked; default just warns + shows score.
QA_AUTO_REJECT = os.environ.get("PHOTONX_QA_AUTO_REJECT", "0") == "1"

# The API pages (/docs) list every service, so they are off unless a developer asks for them.
API_DOCS = os.environ.get("PHOTONX_API_DOCS", "0") == "1"

# Largest PDF the admin can upload.
MAX_UPLOAD_MB = int(os.environ.get("PHOTONX_MAX_UPLOAD_MB", "200"))

HTTP_TIMEOUT = float(os.environ.get("PHOTONX_HTTP_TIMEOUT", "300"))

# ---------------------------------------------------------------------------
# RAG / chunking parameters
# ---------------------------------------------------------------------------
CHROMA_COLLECTION = "photonx_clauses"

# Candidate pool size to pull from the vector store before reranking/packing.
RETRIEVAL_TOP_K = 40
# Fraction of num_ctx reserved for retrieved clauses (rest for prompt + answer).
CONTEXT_BUDGET_RATIO = 0.65
# Hard cap on clauses sent to the chat model. A focused context (≈12 best
# clauses) beats dumping 40: small local models get lost in long contexts.
# Hybrid search: keyword (BM25) hits count a bit less than semantic ones when fused.
RRF_KEYWORD_WEIGHT = float(os.environ.get("PHOTONX_RRF_KEYWORD_WEIGHT", "0.6"))
# A clause gets extra weight when the question names the section it belongs to ("heating test" -> 11 Heating).
# Measured on 108 questions: 0.33-0.4 is best (right clause among the first three: 93 -> 99), 1.0 is too much.
SECTION_WEIGHT = float(os.environ.get("PHOTONX_SECTION_WEIGHT", "0.35"))
# When the question names a section, its best clauses get this many places in the context even if the search ranks them low.
SECTION_SLOTS = int(os.environ.get("PHOTONX_SECTION_SLOTS", "3"))
# Inside a named section the words of the asked detail ("voltage", "supplied") decide which of its clauses is meant.
DETAIL_KEYWORD_WEIGHT = float(os.environ.get("PHOTONX_DETAIL_KEYWORD_WEIGHT", "4"))
# Cross-references: follow the references of the top XREF_SOURCES hits and keep XREF_SLOTS of them in the context.
XREF_SOURCES = int(os.environ.get("PHOTONX_XREF_SOURCES", "5"))
XREF_SLOTS = int(os.environ.get("PHOTONX_XREF_SLOTS", "6"))
MAX_CONTEXT_CLAUSES = int(os.environ.get("PHOTONX_MAX_CONTEXT_CLAUSES", "16"))
# Rewrite the question into standalone English search queries before retrieval
# (fixes Arabic-vs-English matching and follow-up questions). Costs one fast call.
QUERY_REWRITE = os.environ.get("PHOTONX_QUERY_REWRITE", "1") == "1"
# LLM rerank of the candidate pool. OFF by default: on our 28-question test it added
# ~35 s per question and no recall (rewrite alone: 28/28 in ~7 s).
RERANK_ENABLED = os.environ.get("PHOTONX_RERANK", "0") == "1"
RERANK_POOL = 24            # candidates shown to the reranker
RERANK_SNIPPET_CHARS = 500  # chars of each candidate shown to the reranker
# Context window for the QA judge (must fit the whole clause context).
QA_NUM_CTX = int(os.environ.get("PHOTONX_QA_NUM_CTX", str(CHAT_OPTIONS["num_ctx"])))
# Target / hard limits for clause chunk sizes (characters). bge-m3 handles long
# inputs, so keep whole clauses together; only very long ones are split.
CHUNK_TARGET = 2500
CHUNK_MAX = 3500
CHUNK_OVERLAP = 120

# ---------------------------------------------------------------------------
# Default seed taxonomy (used on first run so the UI is not empty)
# ---------------------------------------------------------------------------
SEED_TAXONOMY = {
    "country": ["Egypt", "Saudi Arabia", "UAE"],
    "category": ["Household Appliances", "IT Equipment", "Lighting"],
    "subcategory": ["Cookers", "Laptops", "LED Lamps"],
    # "test" is a *test type* (thermal, vibration, ...), NOT a standard like IEC.
    # The standard itself is the uploaded PDF document.
    "test": ["Thermal", "Vibration", "EMC", "Ingress Protection", "Abnormal Operation"],
}

# ---------------------------------------------------------------------------
# First super admin (created on the first run)
# ---------------------------------------------------------------------------
DEFAULT_ADMIN_USERNAME = "admin"
FIRST_PASSWORD_FILE = DATA_DIR / "first-admin-password.txt"


def new_first_password() -> str:
    """The password of that account: PHOTONX_ADMIN_PASSWORD, or a random one that is kept in FIRST_PASSWORD_FILE until
    it is changed on the Users page. Never one written in the code."""
    chosen = os.environ.get("PHOTONX_ADMIN_PASSWORD")
    if chosen:
        return chosen
    import secrets
    password = secrets.token_urlsafe(9)
    FIRST_PASSWORD_FILE.write_text(password, encoding="utf-8")
    print(f"First sign-in: user {DEFAULT_ADMIN_USERNAME}, password in {FIRST_PASSWORD_FILE}")
    return password


def kept_first_password() -> str:
    return FIRST_PASSWORD_FILE.read_text(encoding="utf-8").strip() if FIRST_PASSWORD_FILE.is_file() else ""
