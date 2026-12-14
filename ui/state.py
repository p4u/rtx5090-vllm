"""Persistent UI state — a single JSON file under ui/data/.

Holds everything that must survive a UI-container restart:
  tokens          the API tokens gating the OpenAI proxy (/v1/*); see tokens.py
  upstream_key    the model container's own API key; only the UI knows it, so
                  every client goes through the proxy
  session_secret  signs the login session cookies (persisted so sessions
                  survive UI restarts)
  overrides       per-model launch-flag overrides set from the details drawer,
                  e.g. {"gemma4": {"max_model_len": 131072, "extra_args": []}}
  last_model      last key launched from the UI (informational)
  serve_bind      where the next model launch binds (API access panel)

Writes are atomic (tmp + os.replace) and 0600, since the file holds secrets.
VLLM_UI_DATA_DIR moves the data dir (tests point it at a scratch dir).
"""

import json
import os
import secrets
import threading
from pathlib import Path

import tokens

DATA_DIR = Path(os.environ.get("VLLM_UI_DATA_DIR")
                or Path(__file__).resolve().parent / "data")
STATE_FILE = DATA_DIR / "state.json"
BACKUP_FILE = DATA_DIR / "state.json.bak-pre-tokens"
LAUNCH_LOG = DATA_DIR / "launch.log"

_lock = threading.Lock()


class StateError(RuntimeError):
    """state.json exists but cannot be used; it is never replaced silently."""


def _default_state() -> dict:
    return {
        "upstream_key": secrets.token_urlsafe(32),
        "tokens": [],
        "session_secret": secrets.token_urlsafe(32),
        "overrides": {},
        "last_model": None,
    }


def _write_private(path: Path, data: bytes, exclusive: bool = False) -> None:
    flags = os.O_WRONLY | os.O_CREAT | (os.O_EXCL if exclusive else os.O_TRUNC)
    # A buffered file: os.write() can write short on a full disk without raising.
    with os.fdopen(os.open(path, flags, 0o600), "wb") as f:
        os.fchmod(f.fileno(), 0o600)  # O_CREAT keeps the mode of a stale file
        f.write(data)


def _load_locked() -> dict:
    try:
        raw = STATE_FILE.read_bytes()
    except FileNotFoundError:
        raw = None
    except OSError as e:
        raise StateError(f"{STATE_FILE}: unreadable ({e}); fix or move it away") from e
    state = {}
    if raw is not None:
        try:
            state = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise StateError(f"{STATE_FILE}: not valid JSON ({e}); fix or move it away") from e
        if not isinstance(state, dict):
            raise StateError(f"{STATE_FILE}: not a JSON object; fix or move it away")
    changed = False
    if "tokens" not in state:
        # One-time migration from the single api_token.
        if raw is not None and not BACKUP_FILE.exists():
            _write_private(BACKUP_FILE, raw, exclusive=True)
        old = state.pop("api_token", None)
        state["tokens"] = [tokens.new_token("default (migrated)", secret=old) if old
                           else tokens.new_token("default")]
        changed = True
    if not isinstance(state["tokens"], list):
        raise StateError(f"{STATE_FILE}: 'tokens' is not a list; fix or move it away")
    for k, v in _default_state().items():
        if k not in state:
            state[k] = v
            changed = True
    if changed:
        _save_locked(state)
    return state


def load() -> dict:
    with _lock:
        return _load_locked()


def save(state: dict) -> None:
    with _lock:
        _save_locked(state)


def _save_locked(state: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".json.tmp")
    _write_private(tmp, (json.dumps(state, indent=2) + "\n").encode())
    os.replace(tmp, STATE_FILE)


def mutate(fn) -> dict:
    """Read-modify-write under one lock acquisition. fn edits the state in place;
    if it raises, nothing is saved. Returns the saved state."""
    with _lock:
        state = _load_locked()
        fn(state)
        _save_locked(state)
        return state


def update(**kwargs) -> dict:
    """Set top-level keys and save; returns the new state."""
    return mutate(lambda st: st.update(kwargs))
