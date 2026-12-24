"""Authentication helpers: password hashing + JWT tokens + FastAPI dependency."""
from __future__ import annotations

import hashlib
import threading
import time
from typing import Dict, List, Optional

import bcrypt
import jwt
from fastapi import Depends, Header, HTTPException

from . import config, database as db


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


MIN_PASSWORD = 8


def _password_mark(user: dict) -> str:
    """Changes with the password, so a password reset ends every session opened with the old one."""
    return hashlib.sha256(user["password_hash"].encode("utf-8")).hexdigest()[:16]


def create_token(user: dict) -> str:
    payload = {
        "pw": _password_mark(user),
        "sub": str(user["id"]),
        "username": user["username"],
        "role": user["role"],
        "exp": time.time() + config.TOKEN_TTL_HOURS * 3600,
    }
    return jwt.encode(payload, config.JWT_SECRET, algorithm=config.JWT_ALGORITHM)


def _decode(token: str) -> dict:
    try:
        return jwt.decode(token, config.JWT_SECRET, algorithms=[config.JWT_ALGORITHM])
    except jwt.PyJWTError as exc:  # expired / invalid
        raise HTTPException(status_code=401, detail=f"Invalid or expired token: {exc}")


def get_current_user(authorization: Optional[str] = Header(default=None)) -> dict:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token = authorization.split(" ", 1)[1].strip()
    data = _decode(token)
    user = db.q1("SELECT * FROM users WHERE id = ?", int(data["sub"]))
    if not user:
        raise HTTPException(status_code=401, detail="User no longer exists")
    if data.get("pw") != _password_mark(user):
        raise HTTPException(status_code=401, detail="The password was changed. Please sign in again.")
    return user


# ---------------------------------------------------------------------------
# Wrong passwords: a pause after a few tries, per account and computer (so nobody can lock
# somebody else's account from another computer), plus a wider limit per computer.
# ---------------------------------------------------------------------------
LOCK_SECONDS = 300
_TRIES = {"account": 5, "computer": 30}
_failed: Dict[tuple, List[float]] = {}
_failed_lock = threading.Lock()


def _keys(username: str, ip: str) -> List[tuple]:
    return [("account", username.casefold(), ip), ("computer", ip)]


def login_wait(username: str, ip: str) -> int:
    """Seconds this computer must wait before the next try (0 = go ahead)."""
    t = time.time()
    with _failed_lock:
        for key in [k for k, v in _failed.items() if t - v[-1] > LOCK_SECONDS]:
            del _failed[key]
        return max([int(LOCK_SECONDS - (t - _failed[k][-1])) + 1 for k in _keys(username, ip)
                    if len(_failed.get(k, [])) >= _TRIES[k[0]]] or [0])


def login_failed(username: str, ip: str) -> None:
    with _failed_lock:
        for k in _keys(username, ip):
            _failed.setdefault(k, []).append(time.time())


def login_succeeded(username: str, ip: str) -> None:
    with _failed_lock:
        _failed.pop(_keys(username, ip)[0], None)


_NO_USER_HASH = bcrypt.hashpw(b"no such user", bcrypt.gensalt()).decode("utf-8")


def check_login(username: str, password: str) -> Optional[dict]:
    """The user, or None. An unknown name takes as long as a wrong password, so names cannot be guessed."""
    user = db.q1("SELECT * FROM users WHERE username = ? COLLATE NOCASE ORDER BY username = ? DESC", username, username)
    ok = verify_password(password, user["password_hash"] if user else _NO_USER_HASH)
    return user if user and ok else None


# ---------------------------------------------------------------------------
# What an admin may do in the library (switches on the super admin's Users page)
# ---------------------------------------------------------------------------
PERMISSIONS = {"add_rag": "add", "update_rag": "update", "remove_rag": "remove"}


def permissions_for_role(role: str) -> dict:
    return {key: role in {"admin", "super_admin"} for key in PERMISSIONS}


def permissions_of(user: dict) -> dict:
    if user["role"] == "super_admin":
        return permissions_for_role("super_admin")
    raw = user.get("permissions")
    if isinstance(raw, str):
        raw = db.loads(raw)
    raw = raw if isinstance(raw, dict) and user["role"] == "admin" else {}
    return {key: raw.get(key) is True for key in PERMISSIONS}


def require_permission(key: str):
    def check(user: dict = Depends(require_admin)) -> dict:
        if not permissions_of(user)[key]:
            raise HTTPException(status_code=403, detail=f"Your account may not {PERMISSIONS[key]} documents. Ask the super admin to allow it.")
        return user
    return check


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user.get("role") not in {"admin", "super_admin"}:
        raise HTTPException(status_code=403, detail="Admin privileges required")
    return user


def require_admin_only(user: dict = Depends(get_current_user)) -> dict:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required")
    return user


def require_super_admin(user: dict = Depends(get_current_user)) -> dict:
    if user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super admin privileges required")
    return user
