"""Free songs first, then a subscription. Desktop apps only.

Two things unlock the app:

* A subscription bought on Whop or, before that, on Gumroad. The app checks the
  buyer's license key once a day and keeps working for a week without internet.
  Gumroad is asked directly. Whop is asked through the owner's own small server
  (supabase/functions/whop-license-verify), which holds the Whop API key.
* A personal key the owner made for one named person (keymaker/keymaker.py).
  It is signed with the owner's private key, checked here offline, and lasts for
  life or until the date the owner chose.

Settings are in trial.json. The trial stays off until they are complete, so a
build can never lock people out without giving them a way to pay.
"""
import base64
import json
import logging
import os
import re
import sys
import threading
import time
from collections import namedtuple
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

import secure_web

CONTEXT = b"YUBSUB-UNLOCK-V2\n"
PREFIX = "YUBSUB"
ID_BYTES = 8
DATE_BYTES = 2                   # Days after FIRST_DAY. Zero means for life.
FIRST_DAY = date(2020, 1, 1)
SIGNATURE_BYTES = 64

GUMROAD = "https://api.gumroad.com/v2/licenses/verify"
WHOP_MANAGE = "https://whop.com/@me/settings/memberships/"
GUMROAD_KEY = r"[A-Fa-f0-9]{8}(-[A-Fa-f0-9]{8}){3}"
RECONNECT = "Connect to the internet so YUBSUB can check your subscription."
DAY = 24 * 60 * 60
OFFLINE = 8 * DAY                # Always leaves a full week after a daily check.

Key = namedtuple("Key", "id email ends")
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


def _link(value):
    parts = urlsplit(value)
    return parts.scheme == "https" and bool(parts.hostname)


def active():
    """True only in a packaged app whose owner has finished the setup."""
    now = settings()
    return bool(getattr(sys, "frozen", False) and _public_key()
                and now["plans"] and all(_link(plan["url"]) for plan in now["plans"])
                and (not now.get("whop_verify_url") or _link(now["whop_verify_url"]))
                and (now["gumroad_product_id"] or now.get("test_setup")))


def paused():
    """True while nobody can start a new subscription. Existing ones still work."""
    return bool(settings().get("subscriptions_paused"))


# Personal keys, made by the owner and checked offline.

def read_key(text):
    """A genuine personal key as Key(id, email, ends), or None.

    Ignores spaces and case. It may still be expired or cancelled.
    """
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    compact = re.sub(r"[\s-]+", "", str(text)).upper()
    if not compact.startswith(PREFIX) or len(compact) > 600:
        return None
    body = compact[len(PREFIX):]
    try:
        raw = base64.b32decode(body + "=" * (-len(body) % 8))
        signed, signature = raw[:-SIGNATURE_BYTES], raw[-SIGNATURE_BYTES:]
        start = ID_BYTES + DATE_BYTES
        if len(signed) <= start:     # Every key belongs to a named person.
            return None
        Ed25519PublicKey.from_public_bytes(_public_key()).verify(signature, CONTEXT + signed)
        days = int.from_bytes(signed[ID_BYTES:start], "big")
        return Key(signed[:ID_BYTES].hex(), signed[start:].decode("ascii"),
                   FIRST_DAY + timedelta(days=days) if days else None)
    except (ValueError, InvalidSignature):
        return None


def key_problem(key):
    """Why a genuine key does not unlock the app, or an empty string."""
    if key.id in settings()["revoked_keys"]:
        return "This key was cancelled."
    if key.ends and date.today() > key.ends:
        return "Your free access ended on " + _day(key.ends) + "."
    return ""


def _day(value):
    return f"{value:%B} {value.day}, {value.year}"


# Subscriptions, bought on Whop or Gumroad and checked online.

def _test_answer(text):
    """A pretend Gumroad for test copies. The release build refuses test_setup."""
    known = {"TEST-MONTHLY": "monthly", "TEST-YEARLY": "yearly", "TEST-CANCELLED": "monthly",
             "TEST-ENDED": "monthly"}
    if text not in known:
        return None
    ends = {"TEST-CANCELLED": 3, "TEST-ENDED": -1}.get(text)
    return 200, {"success": True, "purchase": {
        "email": "subscriber@example.com", "recurrence": known[text],
        "subscription_ended_at": None, "subscription_failed_at": None,
        "subscription_cancelled_at": ends and
        (datetime.now(timezone.utc) + timedelta(days=ends)).isoformat()}}


def _ask_gumroad(text):
    """(HTTP status, answer). Raises OSError or ValueError without a real answer."""
    if settings().get("test_setup"):
        answer = _test_answer(text)
        if answer or not settings()["gumroad_product_id"]:
            return answer or (404, {"success": False})
    form = urlencode({"product_id": settings()["gumroad_product_id"], "license_key": text,
                      "increment_uses_count": "false"}).encode()
    request = Request(GUMROAD, data=form, headers={"User-Agent": "YUBSUB"})
    try:
        with urlopen(request, timeout=8, context=secure_web.context()) as response:
            return response.status, json.loads(response.read(200_000))
    except HTTPError as error:
        return error.code, json.loads(error.read(200_000))


def _moment(value):
    when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()


def _shop(text):
    """Which shop made this key. Gumroad's keys have a fixed shape."""
    if not settings().get("whop_verify_url") or re.fullmatch(GUMROAD_KEY, text) or (
            settings().get("test_setup") and text.startswith("TEST-")):
        return "gumroad"
    return "whop"


def check_subscription(text, shop=None):
    """What the shop says now: a dict to save, or None if it has no such key.

    Raises OSError or ValueError when there is no clear answer. That must never
    be mistaken for an ended subscription.
    """
    return _check_whop(text) if (shop or _shop(text)) == "whop" else _check_gumroad(text)


def _check_whop(text):
    url = settings().get("whop_verify_url")
    if not url:
        raise ValueError("Whop is not set up")
    request = Request(url, data=json.dumps({"key": text}).encode(),
                      headers={"User-Agent": "YUBSUB", "Content-Type": "application/json"})
    # Anything but a plain 200 raises HTTPError, which is an OSError.
    with urlopen(request, timeout=10, context=secure_web.context()) as response:
        answer = json.loads(response.read(20_000))
    if not isinstance(answer, dict) or not isinstance(answer.get("known"), bool):
        raise ValueError("Unexpected answer about a Whop key")
    if not answer["known"]:
        return None
    if not isinstance(answer.get("active"), bool):
        raise ValueError("Unexpected answer about a Whop key")
    return {"key": text, "shop": "whop", "checked": time.time(),
            "ends": 0 if not answer["active"] else
            _moment(answer["ends"]) if answer.get("ends") else None,
            "email": "", "plan": str(answer.get("plan") or "")[:20], "manage": WHOP_MANAGE}


def _check_gumroad(text):
    """What Gumroad says now: a dict to save, or None if it has no such key.

    Raises OSError or ValueError when there is no clear answer. That must never
    be mistaken for an ended subscription.
    """
    status, answer = _ask_gumroad(text)
    if not isinstance(answer, dict) or not isinstance(answer.get("success"), bool):
        raise ValueError("Unexpected answer from Gumroad")
    if not answer["success"]:
        if status != 404:
            raise ValueError("Gumroad could not check the key")
        return None
    purchase = answer.get("purchase") or {}
    # A cancelled subscription carries the date its paid time runs out, which is
    # usually still ahead. The other two dates are when it stopped.
    stops = [_moment(purchase[name]) for name in (
        "subscription_ended_at", "subscription_failed_at", "subscription_cancelled_at")
        if purchase.get(name)]
    reversed_payment = any(str(purchase.get(name)).lower() == "true"
                           for name in ("refunded", "chargebacked"))
    identity = str(purchase.get("subscription_id") or "")
    return {"key": text, "shop": "gumroad", "checked": time.time(),
            "ends": 0 if reversed_payment else min(stops) if stops else None,
            "email": str(purchase.get("email") or "")[:254],
            "plan": str(purchase.get("recurrence") or "")[:20],
            "manage": "https://gumroad.com/subscriptions/" + identity + "/manage"
            if re.fullmatch(r"[A-Za-z0-9_=-]{1,64}", identity) else settings()["manage_url"]}


def subscription_problem(sub):
    """Why a saved subscription does not unlock the app, or an empty string."""
    now = time.time()
    if sub["ends"] is not None and now >= sub["ends"]:
        return "Your subscription has ended."
    # A clock set back must not make an old check look recent.
    if not -DAY < now - sub["checked"] < OFFLINE:
        return RECONNECT
    return ""


def _check_due(sub):
    return bool(sub) and (not 0 <= time.time() - sub["checked"] < DAY
                          or bool(subscription_problem(sub)))


def refresh():
    """Check the saved subscription. Being offline changes nothing."""
    with LOCK:
        saved = _load()["sub"]
    if not active() or not saved:
        return
    try:
        found = check_subscription(saved["key"], saved["shop"])
    except (OSError, ValueError, TypeError, OverflowError) as error:
        log.warning("Could not check the subscription: %s", type(error).__name__)
        return
    with LOCK:
        state = _load()
        if state["sub"] and state["sub"]["key"] == saved["key"]:
            # The shop no longer accepts the key: refunded, removed or expired.
            state["sub"] = found or dict(saved, checked=time.time(), ends=0)
            _save(state)


# What this computer has used and unlocked.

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
    empty = {"used": 0, "key": "", "sub": None}
    try:
        saved = json.loads(state_path().read_text(encoding="utf-8"))
        state = dict(empty, used=max(0, int(saved["used"])), key=str(saved.get("key") or ""))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return empty
    try:
        sub = saved["sub"]
        # Copies from before Whop saved no shop: theirs are all Gumroad keys.
        state["sub"] = {"key": str(sub["key"]),
                        "shop": "whop" if sub.get("shop") == "whop" else "gumroad",
                        "checked": float(sub["checked"]),
                        "ends": None if sub["ends"] is None else float(sub["ends"]),
                        **{name: str(sub.get(name) or "") for name in ("email", "plan", "manage")}}
    except (KeyError, TypeError, ValueError):
        pass
    return state


def status():
    if not active():
        return {"active": False}
    with LOCK:
        state = _load()
    now = settings()
    result = {"active": True, "unlocked": False, "kind": "", "email": "", "ends": "", "plan": "",
              "manage_url": "", "notice": "", "reconnect": False,
              "check_due": _check_due(state["sub"]),
              "free": now["free_songs"], "left": max(0, now["free_songs"] - state["used"]),
              "paused": paused(), "plans": [] if paused() else now["plans"]}
    key, sub = read_key(state["key"]) if state["key"] else None, state["sub"]
    if key:
        result["notice"] = key_problem(key)
        if not result["notice"]:
            return dict(result, unlocked=True, kind="key", email=key.email,
                        ends=_day(key.ends) if key.ends else "")
    if sub:
        result.update(notice=subscription_problem(sub), manage_url=sub["manage"])
        result["reconnect"] = result["notice"] == RECONNECT
        if not result["notice"]:
            result.update(unlocked=True, kind="subscription", email=sub["email"], plan=sub["plan"],
                          ends=_day(datetime.fromtimestamp(sub["ends"])) if sub["ends"] else "")
    return result


def songs_left(ask=False):
    """How many songs may still be converted. None means no limit.

    ask=True checks a subscription first when that could change the answer.
    """
    now = status()
    if ask and now["active"] and now["check_due"]:
        if now["unlocked"]:
            threading.Thread(target=refresh, daemon=True).start()
        else:
            refresh()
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
    text = str(text).strip()
    wrong = "That key didn't work. Check it and try again."
    if re.sub(r"[\s-]+", "", text).upper().startswith(PREFIX):
        key = read_key(text)
        problem = key_problem(key) if key else wrong
        change = {"key": text}
    else:
        if re.fullmatch(r"[A-Za-z0-9]{5}(-[A-Za-z0-9]{5}){3}", text):
            return "Payhip keys are no longer eligible. " + (   # From Payhip.
                "New subscriptions are currently paused." if paused() else
                "Subscribe to get a new key.")
        if not re.fullmatch(r"[A-Za-z0-9-]{8,80}", text):
            return wrong
        try:
            sub = check_subscription(text)
        except (OSError, ValueError, TypeError, OverflowError) as error:
            log.warning("Could not check a new subscription: %s", type(error).__name__)
            return "Check your internet and try again."
        problem = subscription_problem(sub) if sub else wrong
        change = {"key": "", "sub": sub}
    if problem:
        return problem
    with LOCK:
        _save(dict(_load(), **change))
    return None


def self_test():
    """Packaged-app check: settings are bundled and both kinds of key can be checked."""
    settings()
    secure_web.context()
    if _public_key():
        assert read_key(PREFIX + "A" * 136) is None
        assert active(), "Fill in the plan links and gumroad_product_id in trial.json"
        # GitHub sets GITHUB_REF. Test keys and test links must never be released.
        releasing = os.environ.get("GITHUB_REF", "").startswith(
            ("refs/heads/main", "refs/heads/release/"))
        assert not (releasing and settings().get("test_setup")), \
            "trial.json still has the test setup"
