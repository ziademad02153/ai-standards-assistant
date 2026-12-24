"""Thin async/sync wrappers around the Ollama HTTP API.

We talk to the native Ollama endpoints directly (no extra SDK) so we have full
control over streaming, request options and error handling.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Generator, List

import httpx

from . import config


class OllamaError(RuntimeError):
    """Raised when the Ollama server is unreachable or returns an error."""


def _client(timeout: float = config.HTTP_TIMEOUT) -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(timeout, connect=min(timeout, 10)), trust_env=False)


def _check(r: httpx.Response) -> None:
    """raise_for_status() with the reason the server gives ("model requires more system memory ...")."""
    if not r.is_success:
        try:
            said = json.loads(r.read())["error"]
        except (ValueError, KeyError, TypeError):
            said = r.reason_phrase
        raise httpx.HTTPStatusError(f"{r.status_code} {said}", request=r.request, response=r)


def _missing(models: List[str]) -> List[str]:
    """The models of the settings that are not installed. The server lists each with its version; a name without one means ':latest'."""
    def full(name: str) -> str:
        name = name.lower().removeprefix("registry.ollama.ai/").removeprefix("library/")
        return name if ":" in name.rsplit("/", 1)[-1] else f"{name}:latest"
    there = {full(m) for m in models}
    return [m for m in (config.CHAT_MODEL, config.EMBED_MODEL, config.OCR_MODEL) if full(m) not in there]


def health() -> dict:
    """Return model availability info for the UI status pill."""
    try:
        with _client(5) as c:
            r = c.get(f"{config.OLLAMA_HOST}/api/tags")
            r.raise_for_status()
            models = [m.get("name") or "" for m in r.json().get("models", [])]
        return {
            "online": True,
            "host": config.OLLAMA_HOST,
            "chat_model": config.CHAT_MODEL,
            "embed_model": config.EMBED_MODEL,
            "models": models,
            "missing": _missing(models),
        }
    except Exception as exc:  # noqa: BLE001 - surface any failure to UI
        return {
            "online": False,
            "host": config.OLLAMA_HOST,
            "chat_model": config.CHAT_MODEL,
            "embed_model": config.EMBED_MODEL,
            "missing": [],
            "error": str(exc),
        }


def embed(texts: List[str]) -> List[List[float]]:
    """Embed a batch of texts with the configured embedding model."""
    if not texts:
        return []
    payload = {"model": config.EMBED_MODEL, "input": texts}
    try:
        with _client() as c:
            r = c.post(f"{config.OLLAMA_HOST}/api/embed", json=payload)
            _check(r)
            data = r.json()
    except Exception as exc:  # noqa: BLE001
        raise OllamaError(f"Embedding failed against {config.OLLAMA_HOST}: {exc}") from exc

    embeddings = data.get("embeddings")
    if not embeddings:
        # Some older Ollama builds return a single vector under "embedding".
        single = data.get("embedding")
        if single:
            embeddings = [single]
    if not embeddings or len(embeddings) != len(texts):
        raise OllamaError("Embedding response did not match the number of inputs")
    return embeddings


def chat_stream(messages: List[dict], options: dict | None = None) -> Generator[str, None, None]:
    """Stream assistant tokens from the chat model.

    Yields incremental text deltas as they arrive. The server can stop in the middle of an answer (it is shared
    and can run out of memory): it then sends an error line, or just closes the connection. That is reported
    as an error, so that half an answer is never taken for the whole one.
    """
    payload = {
        "model": config.CHAT_MODEL,
        "messages": messages,
        "stream": True,
        "options": options or config.CHAT_OPTIONS,
    }
    if not config.ENABLE_THINKING:
        # Ask Qwen3 to skip its reasoning trace and answer directly.
        payload["think"] = False

    complete = False
    try:
        with _client() as c:
            with c.stream("POST", f"{config.OLLAMA_HOST}/api/chat", json=payload) as r:
                _check(r)
                for line in r.iter_lines():
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except ValueError:
                        continue
                    if chunk.get("error"):
                        raise OllamaError(f"The model server stopped while it was writing: {str(chunk['error'])[:200]}")
                    delta = (chunk.get("message") or {}).get("content")
                    if delta:
                        yield delta
                    if chunk.get("done"):
                        complete = True
                        break
    except httpx.HTTPError as exc:
        raise OllamaError(f"Chat streaming failed against {config.OLLAMA_HOST}: {exc}") from exc
    if not complete:
        raise OllamaError("The model server closed the connection before the answer was complete")


def chat_once(messages: List[dict], model: str | None = None,
              options: dict | None = None, json_mode: bool = False) -> str:
    """One-shot (non-streaming) chat completion. Used by the QA judge.

    Returns the assistant's full text response.
    """
    payload = {
        "model": model or config.CHAT_MODEL,
        "messages": messages,
        "stream": False,
        "options": options or {"temperature": 0.0, "num_ctx": config.QA_NUM_CTX},
    }
    if json_mode:
        # Ask Ollama to constrain output to a JSON object.
        payload["format"] = "json"
    if not config.ENABLE_THINKING:
        payload["think"] = False

    try:
        with _client() as c:
            r = c.post(f"{config.OLLAMA_HOST}/api/chat", json=payload)
            _check(r)
            data = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise OllamaError(f"Chat request failed against {config.OLLAMA_HOST}: {exc}") from exc

    return (data.get("message") or {}).get("content", "")


_warm_lock = threading.Lock()
_warm = {"at": 0.0}


def warm_up() -> None:
    """Have the server load the models now, in the background. After a few idle minutes it drops them from its
    memory, and loading them again takes about a minute: better while the user is still typing the question."""
    with _warm_lock:
        if time.time() - _warm["at"] < 60:
            return
        _warm["at"] = time.time()

    def load() -> None:
        try:
            with _client(120) as c:
                running = {m.get("name") for m in c.get(f"{config.OLLAMA_HOST}/api/ps").json().get("models", [])}
                if config.CHAT_MODEL not in running:  # an empty chat only loads the model
                    c.post(f"{config.OLLAMA_HOST}/api/chat", json={
                        "model": config.CHAT_MODEL, "messages": [], "options": {"num_ctx": config.CHAT_OPTIONS["num_ctx"]}})
                if config.EMBED_MODEL not in running:
                    c.post(f"{config.OLLAMA_HOST}/api/embed", json={"model": config.EMBED_MODEL, "input": ["ready"]})
        except (httpx.HTTPError, ValueError):
            pass  # only a head start: the question itself reports a server that is down

    threading.Thread(target=load, name="warm-up", daemon=True).start()
