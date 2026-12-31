"""Free songs, then a Gumroad subscription or a personal key from the owner."""
import base64
import json
import os
import re
import shutil
import ssl
import sys
import tempfile
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "keymaker")]
import app as backend
import cancel_key
import keymaker
import spotify_source
import trial

PLAYLIST = {"url": "https://www.youtube.com/playlist?list=PL1234567890", "mode": "playlist"}


def public_text(key):
    return base64.b64encode(key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()


@pytest.fixture
def shop(monkeypatch, tmp_path):
    """A packaged app with the trial switched on."""
    signer = Ed25519PrivateKey.generate()
    values = json.loads((ROOT / "trial.json").read_text())
    values.update(unlock_public_key=public_text(signer), gumroad_product_id="product==",
                  revoked_keys=[], test_setup=False,
                  free_songs=25, subscriptions_paused=False, whop_verify_url="")

    def no_network(*_, **__):
        raise OSError("tests never use the network")
    monkeypatch.setattr(trial, "urlopen", no_network)
    monkeypatch.setattr(trial, "settings", lambda: values)
    monkeypatch.setattr(trial.sys, "frozen", True, raising=False)
    monkeypatch.setattr(trial, "state_path", lambda: tmp_path / "state" / "trial.json")
    monkeypatch.setattr(trial, "_unsaved", None)
    backend.JOBS.clear()
    return SimpleNamespace(signer=signer, values=values, state=tmp_path / "state" / "trial.json",
                           client=backend.app.test_client())


def lifetime(shop, email="kim@example.com"):
    return keymaker.make_key(shop.signer, email, None)


def test_off_until_the_owner_finishes_setup_and_never_from_source(shop, monkeypatch):
    assert trial.status()["active"] is True
    for name, empty in (("gumroad_product_id", ""), ("unlock_public_key", ""), ("plans", []),
                        ("plans", [{"url": "http://example.com"}])):
        kept, shop.values[name] = shop.values[name], empty
        assert trial.status() == {"active": False} and trial.songs_left() is None
        shop.values[name] = kept
    monkeypatch.setattr(trial.sys, "frozen", False)
    assert trial.active() is False


def test_count_survives_restarts_and_stops_new_jobs_at_zero(shop):
    trial.count(20)
    assert json.loads(shop.state.read_text())["used"] == 20
    assert trial.songs_left() == 5
    trial.count(5)
    response = shop.client.post("/api/jobs", json=PLAYLIST)
    assert response.status_code == 402 and "free songs" in response.json["error"]
    assert backend.JOBS == {}


def test_a_genuine_key_unlocks_for_life(shop):
    trial.count(25)
    key = lifetime(shop)
    wrapped = " " + key[:40].lower() + "\n" + key[40:] + " "   # As an email may show it.
    response = shop.client.post("/api/trial/unlock", json={"key": wrapped})
    assert response.status_code == 200 and response.json["unlocked"] is True
    assert (response.json["email"], response.json["ends"]) == ("kim@example.com", "")
    assert trial.songs_left(ask=True) is None        # And without any network.
    shop.values["revoked_keys"] = [trial.read_key(key).id]
    assert trial.songs_left() == 0 and trial.status()["notice"] == "This key was cancelled."


def test_a_key_with_an_end_date_works_through_that_day(shop, monkeypatch):
    ends = date.today() + timedelta(days=30)
    assert trial.unlock(keymaker.make_key(shop.signer, "sam@example.com", ends)) is None
    trial.count(3)                                   # Not counted while unlocked.

    class Later(date):
        offset = 30

        @classmethod
        def today(cls):
            return date.today() + timedelta(days=cls.offset)
    monkeypatch.setattr(trial, "date", Later)
    assert trial.status()["unlocked"] is True and str(ends.year) in trial.status()["ends"]
    Later.offset = 31
    now = trial.status()
    assert (now["unlocked"], now["left"]) == (False, 25) and "ended on" in now["notice"]


@pytest.mark.parametrize("bad", ["", "YUBSUB-", "hello", None, 7, ["x"], "YUBSUB-" + "A" * 136,
                                 "YUBSUB-" + "é" * 20])
def test_other_text_is_refused(shop, bad):
    assert shop.client.post("/api/trial/unlock", json={"key": bad}).status_code == 400
    assert trial.status()["unlocked"] is False


def test_changed_foreign_or_unnamed_keys_are_refused(shop):
    key = lifetime(shop)
    changed = key[:12] + ("A" if key[12] != "A" else "B") + key[13:]
    assert trial.read_key(changed) is None
    assert trial.read_key(keymaker.make_key(
        Ed25519PrivateKey.generate(), "kim@example.com", None)) is None
    assert trial.read_key(keymaker.make_key(shop.signer, "", None)) is None
    # Neither the name nor the end date can be edited.
    raw = base64.b32decode(key.split("-", 1)[1] + "=" * (-len(key.split("-", 1)[1]) % 8))
    for forged in (raw.replace(b"kim@", b"sam@"), raw[:9] + b"\x01" + raw[10:]):
        assert forged != raw
        assert trial.read_key("YUBSUB-" + base64.b32encode(forged).decode().rstrip("=")) is None


class Gumroad:
    """Answers the way Gumroad's own code does (api/v2/licenses_controller.rb)."""
    KEY = "ABCD1234-ABCD1234-ABCD1234-ABCD1234"

    def __init__(self):
        self.asked, self.online, self.known = 0, True, True
        self.purchase = {"email": "buyer@example.com", "recurrence": "monthly",
                         "subscription_id": "abc_123==", "refunded": False,
                         "subscription_ended_at": None, "subscription_cancelled_at": None,
                         "subscription_failed_at": None}

    def __call__(self, text):
        self.asked += 1
        if not self.online:
            raise OSError("no network")
        if text != self.KEY or not self.known:
            return 404, {"success": False, "message": "That license does not exist."}
        return 200, {"success": True, "uses": 0, "purchase": self.purchase}


@pytest.fixture
def gumroad(shop, monkeypatch):
    seller = Gumroad()
    monkeypatch.setattr(trial, "_ask_gumroad", seller)
    seller.clock = time.time()
    monkeypatch.setattr(trial.time, "time", lambda: seller.clock)
    trial.count(25)
    return seller


def stamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat().replace("+00:00", "Z")


def test_a_subscription_unlocks_and_is_checked_once_a_day(shop, gumroad):
    response = shop.client.post("/api/trial/unlock", json={"key": " " + gumroad.KEY + "\n"})
    now = response.json
    assert (now["unlocked"], now["kind"], now["email"], now["check_due"]) == (
        True, "subscription", "buyer@example.com", False)
    assert now["manage_url"] == "https://gumroad.com/subscriptions/abc_123==/manage"
    gumroad.clock += trial.DAY + 1
    assert shop.client.get("/api/trial").json["check_due"] is True
    assert shop.client.post("/api/trial/refresh").json["check_due"] is False
    assert gumroad.asked == 2


def test_a_cancelled_subscription_lasts_until_the_paid_time_ends(shop, gumroad):
    trial.unlock(gumroad.KEY)
    ends = gumroad.clock + 10 * trial.DAY
    gumroad.purchase["subscription_cancelled_at"] = stamp(ends)
    trial.refresh()
    assert trial.status()["unlocked"] is True and trial.status()["ends"]
    gumroad.online = False                           # The date still counts offline.
    gumroad.clock = ends - 5
    trial.refresh()
    gumroad.clock = ends + 1
    assert trial.status()["notice"] == "Your subscription has ended."
    assert trial.songs_left() == 0
    # Subscribing again brings the same key back.
    gumroad.online = True
    gumroad.purchase["subscription_cancelled_at"] = None
    assert trial.songs_left(ask=True) is None


@pytest.mark.parametrize("change", [
    {"subscription_failed_at": "2026-01-01T00:00:00Z"}, {"subscription_ended_at": "2026-01-01"},
    {"refunded": True}, {"refunded": "true"}, {"chargebacked": True}])
def test_failed_ended_and_refunded_subscriptions_stop(shop, gumroad, change):
    trial.unlock(gumroad.KEY)
    gumroad.purchase.update(change)
    trial.refresh()
    assert trial.songs_left() == 0
    assert trial.unlock(gumroad.KEY) == "Your subscription has ended."


def test_a_key_gumroad_no_longer_accepts_stops(shop, gumroad):
    trial.unlock(gumroad.KEY)
    gumroad.known = False
    trial.refresh()
    assert trial.status()["notice"] == "Your subscription has ended."


def test_a_week_offline_is_fine_and_then_it_asks_to_reconnect(shop, gumroad):
    trial.unlock(gumroad.KEY)
    gumroad.online = False
    gumroad.clock += 7 * trial.DAY
    trial.refresh()
    assert trial.status()["unlocked"] is True
    gumroad.clock += 2 * trial.DAY
    now = trial.status()
    assert (now["unlocked"], now["reconnect"], now["notice"]) == (False, True, trial.RECONNECT)
    response = shop.client.post("/api/jobs", json=PLAYLIST)
    assert response.status_code == 402 and response.json["error"] == trial.RECONNECT
    gumroad.clock -= 30 * trial.DAY                  # Setting the clock back does not help.
    assert trial.status()["unlocked"] is False
    gumroad.online = True
    assert trial.songs_left(ask=True) is None


@pytest.mark.parametrize("answer", [(500, {"success": False}), (429, {"success": False}), (404, []),
                                    (200, {}), (200, {"success": True, "purchase": {
                                        "subscription_ended_at": "soon"}})])
def test_an_unclear_answer_never_ends_a_subscription(shop, gumroad, monkeypatch, answer):
    trial.unlock(gumroad.KEY)
    before = trial.status()
    monkeypatch.setattr(trial, "_ask_gumroad", lambda _: answer)
    trial.refresh()
    assert trial.status() == before


def test_buying_while_offline_says_so_and_nonsense_is_never_sent(shop, gumroad):
    gumroad.online = False
    assert "Check your internet" in trial.unlock(gumroad.KEY)
    gumroad.online, gumroad.asked = True, 0
    assert "didn't work" in trial.unlock("my key is & hello") and gumroad.asked == 0
    assert "didn't work" in trial.unlock("AAAA1111-BBBB2222") and gumroad.asked == 1
    # Everyone who got an earlier version has a Payhip key in this shape.
    assert trial.unlock("WTKP4-66NL5-HMKQW-GFSCZ") == "Payhip keys are no longer eligible. Subscribe to get a new key." and gumroad.asked == 1


def test_the_request_gumroad_receives(shop, monkeypatch):
    sent = []

    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def read(self, _): return json.dumps({"success": True, "purchase": Gumroad().purchase}).encode()
    monkeypatch.setattr(trial, "urlopen", lambda request, **options: sent.append((request, options)) or Response())
    assert trial.unlock(Gumroad.KEY) is None
    (request, options), = sent
    assert (request.full_url, request.get_method()) == (trial.GUMROAD, "POST")
    assert request.data == (b"product_id=product%3D%3D&license_key=" + Gumroad.KEY.encode()
                            + b"&increment_uses_count=false")
    assert options["context"].verify_mode == ssl.CERT_REQUIRED and options["timeout"] <= 10


def test_pretend_subscriptions_exist_only_in_test_copies(shop):
    assert "Check your internet" in trial.unlock("TEST-MONTHLY")
    shop.values.update(test_setup=True, gumroad_product_id="")
    assert trial.unlock("TEST-ENDED") == "Your subscription has ended."
    assert "didn't work" in trial.unlock("TEST-OTHER")
    assert trial.unlock("TEST-CANCELLED") is None and trial.status()["ends"]
    assert trial.unlock("TEST-YEARLY") is None and trial.status()["plan"] == "yearly"


def test_updating_from_an_older_version_starts_the_same_trial(shop):
    # Versions before the trial left no count behind, so the first look is a fresh trial.
    assert not shop.state.exists()
    now = trial.status()
    assert (now["unlocked"], now["left"]) == (False, 25)


def make_job(limit, mode="playlist"):
    return dict(id="j", source="youtube", mode=mode, format="mp3", quality="192", metadata=False,
                url=PLAYLIST["url"], directory=tempfile.mkdtemp(prefix="yubsub_"),
                stop=threading.Event(), status="queued", title="", current="", total=0, done=0,
                succeeded=0, track_percent=0, failed=[], free_limit=limit, error=None,
                archive=None, finished=None)


@pytest.fixture
def youtube(monkeypatch):
    """Ten songs. The second one always fails."""
    entries = [{"id": "video%06d" % n, "title": "Song %d" % n} for n in range(1, 11)]
    tried = []

    class Reader:
        def __init__(self, options): pass
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def extract_info(self, *_, **__): return {"title": "Mix", "entries": entries}

    def download(video_id, options):
        tried.append(video_id)
        if video_id.endswith("02"):
            raise RuntimeError("private")
        Path(options["outtmpl"].replace("%(ext)s", "mp3").replace("%%", "%")).write_bytes(b"audio")
    monkeypatch.setattr(backend.yt_dlp, "YoutubeDL", Reader)
    monkeypatch.setattr(backend, "download_video", download)
    monkeypatch.setattr(backend.shutil, "which", lambda name: "/bin/" + name)
    return tried


def test_playlist_stops_when_free_songs_run_out(shop, youtube):
    trial.count(22)
    job = make_job(trial.songs_left())
    backend.run_job(job)
    assert job["status"] == "complete", job["error"]
    # The failed song did not use up a free one.
    assert (job["succeeded"], len(youtube), job["total"], trial.songs_left()) == (3, 4, 10, 0)
    shutil.rmtree(job["directory"])


def test_cancelled_jobs_are_free_and_unlocked_jobs_have_no_limit(shop, youtube):
    job = make_job(trial.songs_left())
    job["stop"].set()
    backend.run_job(job)
    assert job["status"] == "cancelled" and trial.songs_left() == 25
    trial.unlock(lifetime(shop))
    job = make_job(trial.songs_left())
    backend.run_job(job)
    assert job["succeeded"] == 9 and json.loads(shop.state.read_text())["used"] == 0
    shutil.rmtree(job["directory"])


def test_spotify_playlists_have_the_same_limit(shop, monkeypatch):
    url = "https://open.spotify.com/playlist/" + "a" * 22
    tracks = [{"title": "Song %d" % n, "artist": "A", "album": "", "duration": 1, "thumbnail": "",
               "url": "https://open.spotify.com/track/" + str(n) * 22} for n in range(1, 7)]
    monkeypatch.setattr(spotify_source, "get_provider", lambda *a, **k: SimpleNamespace(
        metadata=lambda *_: {}), raising=False)
    monkeypatch.setattr(spotify_source, "normalize_preview",
                        lambda *_: {"title": "Mix", "mode": "playlist", "tracks": tracks})
    monkeypatch.setattr(spotify_source, "match_track", lambda *_: {"reason": ""})
    monkeypatch.setattr(spotify_source, "select_match", lambda *_: {"artist": "A"})
    monkeypatch.setattr(spotify_source, "_fetch_ranked_audio", lambda *a: a[1])
    monkeypatch.setattr(spotify_source, "transcode", lambda src, out, *_: out.write_bytes(b"audio"))
    monkeypatch.setattr(spotify_source.shutil, "which", lambda name: "/bin/" + name)
    trial.count(21)
    job = dict(make_job(trial.songs_left()), source="spotify", url=url)
    spotify_source.run_spotify_job(job)
    assert job["status"] == "complete", job["error"]
    assert (job["succeeded"], trial.songs_left()) == (4, 0)
    shutil.rmtree(job["directory"])


def test_cancelling_needs_only_the_key(shop, tmp_path, monkeypatch):
    settings = tmp_path / "trial.json"
    settings.write_text(json.dumps(shop.values))
    monkeypatch.setattr(trial, "settings", trial.settings)      # Put back afterwards.
    assert cancel_key.cancel(lifetime(shop), settings).email == "kim@example.com"
    cancel_key.cancel(lifetime(shop), settings)
    assert len(json.loads(settings.read_text())["revoked_keys"]) == 1
    assert trial.key_problem(trial.read_key(lifetime(shop))) == "This key was cancelled."
    with pytest.raises(SystemExit):
        cancel_key.cancel("YUBSUB-NOPE", settings)


def test_the_test_setup_can_never_be_released(shop, monkeypatch):
    shop.values["test_setup"] = True
    monkeypatch.setenv("GITHUB_REF", "refs/pull/40/merge")
    trial.self_test()
    for ref in ("refs/heads/main", "refs/heads/release/v0.11.0"):
        monkeypatch.setenv("GITHUB_REF", ref)
        with pytest.raises(AssertionError):
            trial.self_test()
    shop.values["test_setup"] = False
    trial.self_test()


def test_every_build_bundles_the_settings():
    for script in ("windows-app/build_windows.ps1", "mac-app/build_macos.sh",
                   "chromeos-app/build_linux.sh"):
        text = (ROOT / script).read_text(encoding="utf-8")
        assert re.search(r"trial\.json[;:]\.", text) and "cryptography" in text, script


def test_the_released_settings_sell_on_whop_and_give_35_songs():
    values = json.loads((ROOT / "trial.json").read_text())
    assert (values["free_songs"], values["subscriptions_paused"]) == (35, False)
    assert [plan["url"].rsplit("/", 1) for plan in values["plans"]] == [
        ["https://whop.com/checkout", "plan_KV9NesAGGl6jp"],
        ["https://whop.com/checkout", "plan_k9lh4O3yslU4U"]]
    assert values["whop_verify_url"] and values["gumroad_product_id"]   # Both kinds of key.


def test_paused_shows_no_plans_and_never_sends_anyone_to_pay(shop):
    shop.values.update(subscriptions_paused=True, free_songs=35)
    trial.count(25)                                  # Used up the old, smaller trial.
    now = trial.status()
    assert (now["active"], now["paused"], now["plans"], now["left"]) == (True, True, [], 10)
    trial.count(10)
    response = shop.client.post("/api/jobs", json=PLAYLIST)
    assert response.status_code == 402
    for text in (response.json["error"], trial.unlock("WTKP4-66NL5-HMKQW-GFSCZ")):
        assert "currently paused" in text and "ubscribe" not in text
    trial.self_test()


def test_paused_keeps_existing_subscribers_and_personal_keys(shop, gumroad):
    shop.values["subscriptions_paused"] = True
    assert trial.unlock(gumroad.KEY) is None
    ends = gumroad.clock + 300 * trial.DAY           # Cancelled, with most of a year paid.
    gumroad.purchase["subscription_cancelled_at"] = stamp(ends)
    trial.refresh()
    assert trial.songs_left() is None and trial.status()["ends"]
    gumroad.clock = ends - 5
    assert trial.songs_left(ask=True) is None
    gumroad.clock = ends + 1
    assert trial.status()["unlocked"] is False
    assert trial.unlock(lifetime(shop)) is None and trial.songs_left() is None


WHOP_KEY = "WHOP-AB12-CD34-EF56"


@pytest.fixture
def whop(shop, monkeypatch):
    """The owner's server, answering for one Whop key."""
    shop.values["whop_verify_url"] = "https://server.example/whop-license-verify"
    server = SimpleNamespace(answer={"known": True, "active": True, "ends": None,
                                     "plan": "yearly"}, asked=[], online=True)

    class Response(SimpleNamespace):
        status = 200
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def read(self, _): return json.dumps(server.answer).encode()

    def urlopen(request, **_):
        assert request.full_url == shop.values["whop_verify_url"]
        server.asked.append(json.loads(request.data)["key"])
        if not server.online:
            raise trial.HTTPError(request.full_url, 503, "down", {}, None)
        return Response()
    monkeypatch.setattr(trial, "urlopen", urlopen)
    return server


def test_a_whop_key_unlocks_and_ends_when_the_paid_time_does(shop, whop):
    trial.count(25)
    assert trial.unlock(WHOP_KEY) is None and whop.asked == [WHOP_KEY]
    now = trial.status()
    assert (now["unlocked"], now["kind"], now["plan"]) == (True, "subscription", "yearly")
    assert now["manage_url"].startswith("https://whop.com/")
    whop.answer["ends"] = (datetime.now(timezone.utc) + timedelta(days=20)).isoformat()
    trial.refresh()
    assert trial.status()["unlocked"] and trial.status()["ends"]
    whop.answer["ends"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    trial.refresh()
    assert trial.status()["unlocked"] is False


@pytest.mark.parametrize("answer", [{"known": False}, {"known": True, "active": False}])
def test_an_unknown_or_ended_whop_key_is_refused(shop, whop, answer):
    whop.answer = answer
    assert trial.unlock(WHOP_KEY) and trial.status()["unlocked"] is False


def test_a_whop_outage_never_looks_like_an_ended_subscription(shop, whop):
    assert trial.unlock(WHOP_KEY) is None
    whop.online = False
    trial.refresh()
    assert trial.status()["unlocked"] is True
    whop.online = True
    for odd in ([], {}, {"known": True}, {"error": "x"}):
        whop.answer = odd
        trial.refresh()
        assert trial.status()["unlocked"] is True


def test_adding_whop_leaves_gumroad_subscribers_and_personal_keys_alone(shop, gumroad):
    assert trial.unlock(gumroad.KEY) is None
    state = json.loads(shop.state.read_text())
    del state["sub"]["shop"]                         # As saved by v0.11.3.
    shop.state.write_text(json.dumps(state))
    shop.values["whop_verify_url"] = "https://server.example/whop-license-verify"
    asked = gumroad.asked
    trial.refresh()
    assert gumroad.asked == asked + 1 and trial.status()["unlocked"] is True
    assert trial.unlock(gumroad.KEY) is None and trial.unlock(lifetime(shop)) is None
