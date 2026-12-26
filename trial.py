"""Free songs first, then a one-time unlock. Desktop apps only.

Settings are in trial.json. The trial stays off until both buy_url and
unlock_public_key are filled in, so a build can never lock people out without
giving them a way to pay. Unlock keys are signed with the owner's private key
(scripts/make_unlock_keys.py) and checked here offline: there is no server.

Everyone gets the same trial, including people updating from an older version.
"""
import base64
import json
import logging
import os
import re
import sys
import threading
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

CONTEXT = b"YUBSUB-UNLOCK-V1\n"
PREFIX = "YUBSUB"
ID_BYTES = 8
SIGNATURE_BYTES = 64

log = logging.getLogger(__name__)
LOCK = threading.RLock()
_unsaved = None  # Used only while the state file cannot be written.


@lru_cache(maxsize=1)
def settings():
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return json.loads((root / "trial.json").read_text(encoding="utf-8"))


def _public_key():
    try:
        raw = base64.b64decode(settings()["unlock_public_key"], validate=True)
    except ValueError:
        return None
    return raw if len(raw) == 32 else None


def active():
    """True only in a packaged app whose owner has finished the setup."""
    buy = urlsplit(settings()["buy_url"])
    return bool(getattr(sys, "frozen", False) and _public_key()
                and buy.scheme == "https" and buy.hostname)


def read_key(text):
    """(ID, email) from a genuine unlock key, or None. Ignores spaces and case.

    A key holds 8 random bytes, the customer's email if it was made for one
    person, and the owner's signature over both.
    """
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    compact = re.sub(r"[\s-]+", "", str(text)).upper()
    if not compact.startswith(PREFIX) or len(compact) > 600:
        return None
    body = compact[len(PREFIX):]
    try:
        raw = base64.b32decode(body + "=" * (-len(body) % 8))
        if len(raw) < ID_BYTES + SIGNATURE_BYTES:
            return None
        signed, signature = raw[:-SIGNATURE_BYTES], raw[-SIGNATURE_BYTES:]
        Ed25519PublicKey.from_public_bytes(_public_key()).verify(signature, CONTEXT + signed)
        return signed[:ID_BYTES].hex(), signed[ID_BYTES:].decode("ascii")
    except (ValueError, InvalidSignature):
        return None


def working_key(text):
    """Like read_key, but a cancelled key counts as no key."""
    found = read_key(text) if text else None
    return found if found and found[0] not in settings()["revoked_keys"] else None


def state_path():
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "YUBSUB"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "YUBSUB"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "yubsub"
    return base / "trial.json"


def _save(state):
    global _unsaved
    path = state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".part")
        temporary.write_text(json.dumps(state), encoding="utf-8")
        os.replace(temporary, path)
        _unsaved = None
    except OSError:
        log.exception("Could not save the trial")
        _unsaved = state


def _load():
    if _unsaved is not None:
        return dict(_unsaved)
    try:
        state = json.loads(state_path().read_text(encoding="utf-8"))
        return {"used": max(0, int(state["used"])), "key": str(state.get("key") or "")}
    except (OSError, ValueError, KeyError, TypeError):
        return {"used": 0, "key": ""}


def status():
    if not active():
        return {"active": False}
    with LOCK:
        state = _load()
    free = settings()["free_songs"]
    key = working_key(state["key"])
    return {"active": True, "unlocked": bool(key), "email": key[1] if key else "",
            "free": free, "left": max(0, free - state["used"]),
            "price": settings()["price"], "buy_url": settings()["buy_url"]}


def songs_left():
    """How many songs may still be converted. None means no limit."""
    now = status()
    return now["left"] if now["active"] and not now["unlocked"] else None


def count(songs):
    """Record finished songs. Failed and cancelled ones are never counted."""
    if songs_left() is None:
        return
    with LOCK:
        state = _load()
        state["used"] += songs
        _save(state)


def unlock(text):
    """Save a key. Returns an error message, or None when it worked."""
    if not working_key(text):
        return "That key didn't work. Copy the whole key you were sent and try again."
    with LOCK:
        state = _load()
        state["key"] = str(text).strip()
        _save(state)
    return None


def self_test():
    """Packaged-app check: settings are bundled and keys can be verified."""
    settings()
    if _public_key():
        assert read_key(PREFIX + "A" * 116) is None
        assert active(), "Fill in buy_url in trial.json"
        # GitHub sets GITHUB_REF. A test key or test link must never be released.
        releasing = os.environ.get("GITHUB_REF", "").startswith(
            ("refs/heads/main", "refs/heads/release/"))
        assert not (releasing and settings().get("test_setup")), \
            "trial.json still has the test key and test payment link"
