"""25 free songs, then a one-time unlock key checked offline."""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import app as backend
import make_unlock_keys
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
    values.update(buy_url="https://example.com/buy", unlock_public_key=public_text(signer))
    monkeypatch.setattr(trial, "settings", lambda: values)
    monkeypatch.setattr(trial.sys, "frozen", True, raising=False)
    monkeypatch.setattr(trial, "state_path", lambda: tmp_path / "state" / "trial.json")
    monkeypatch.setattr(trial, "_unsaved", None)
    backend.JOBS.clear()
    return SimpleNamespace(signer=signer, values=values, state=tmp_path / "state" / "trial.json",
                           client=backend.app.test_client())


def test_off_until_the_owner_finishes_setup_and_never_from_source(shop, monkeypatch):
    assert trial.status()["active"] is True
    for name in ("buy_url", "unlock_public_key"):
        kept, shop.values[name] = shop.values[name], ""
        assert trial.status() == {"active": False} and trial.songs_left() is None
        shop.values[name] = kept
    shop.values["buy_url"] = "http://example.com/buy"
    assert trial.active() is False
    shop.values["buy_url"] = "https://example.com/buy"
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


def test_a_genuine_key_unlocks_for_good(shop):
    trial.count(25)
    key = make_unlock_keys.make_key(shop.signer)
    wrapped = " " + key[:40].lower() + "\n" + key[40:] + " "   # As an email may show it.
    response = shop.client.post("/api/trial/unlock", json={"key": wrapped})
    assert response.status_code == 200 and response.json["unlocked"] is True
    assert trial.songs_left() is None
    shop.values["revoked_keys"] = [trial.read_key(key)[0]]
    assert trial.songs_left() == 0


@pytest.mark.parametrize("bad", ["", "YUBSUB-", "hello", None, 7, ["x"], "YUBSUB-" + "A" * 116,
                                 "YUBSUB-" + "é" * 20])
def test_other_text_is_refused(shop, bad):
    assert shop.client.post("/api/trial/unlock", json={"key": bad}).status_code == 400
    assert trial.status()["unlocked"] is False


def test_changed_or_foreign_keys_are_refused(shop):
    key = make_unlock_keys.make_key(shop.signer)
    changed = key[:12] + ("A" if key[12] != "A" else "B") + key[13:]
    assert trial.read_key(changed) is None
    assert trial.read_key(make_unlock_keys.make_key(Ed25519PrivateKey.generate())) is None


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
    trial.unlock(make_unlock_keys.make_key(shop.signer))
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


@pytest.fixture
def folder(monkeypatch, tmp_path):
    """The owner's key folder, before the first run."""
    settings = tmp_path / "trial.json"
    values = json.loads((ROOT / "trial.json").read_text())
    values.update(unlock_public_key="", revoked_keys=[])
    settings.write_text(json.dumps(values))
    monkeypatch.setattr(make_unlock_keys, "SETTINGS", settings)
    monkeypatch.setattr(make_unlock_keys, "FOLDER", tmp_path / "keys")
    monkeypatch.setattr(trial, "settings", lambda: json.loads(settings.read_text()))
    return tmp_path / "keys"


def test_key_maker_creates_and_revokes(folder):
    make_unlock_keys.main(["create", "3"])
    keys = next(folder.glob("keys-*.txt")).read_text().split()
    assert len({trial.read_key(key) for key in keys} - {None}) == 3
    if os.name == "posix":
        assert (folder / "private-key.txt").stat().st_mode & 0o077 == 0
    make_unlock_keys.main(["revoke", keys[0]])
    assert [bool(trial.working_key(key)) for key in keys] == [False, True, True]
    # Losing the private key must never silently replace it.
    (folder / "private-key.txt").unlink()
    with pytest.raises(SystemExit):
        make_unlock_keys.main(["create", "1"])


def test_customer_list_gives_each_person_their_own_key(folder, tmp_path, capsys):
    make_unlock_keys.main(["add", " Sam@Example.com ", "paid"])
    make_unlock_keys.main(["add", "kim@example.com", "free"])
    sam, kim = make_unlock_keys.read_customers()
    assert (sam["email"], sam["type"], kim["type"]) == ("sam@example.com", "paid", "free")
    assert trial.working_key(sam["key"])[1] == "sam@example.com"
    assert kim["key"] in capsys.readouterr().out
    # A bulk import keeps existing keys, and one bad line changes nothing.
    people = tmp_path / "people.csv"
    people.write_text("email,type\nsam@example.com,free\nnew+1@example.co.uk,paid\n")
    make_unlock_keys.main(["import", str(people)])
    listed = make_unlock_keys.read_customers()
    assert [p["email"] for p in listed] == ["sam@example.com", "kim@example.com", "new+1@example.co.uk"]
    assert (listed[0]["key"], listed[0]["type"]) == (sam["key"], "free")
    for bad in ("ok@example.com,paid\nnot-an-email,paid\n", "ok@example.com,gift\n",
                "=cmd()@example.com,paid\n", "ok@example.com\n", ""):
        people.write_text(bad)
        with pytest.raises(SystemExit):
            make_unlock_keys.main(["import", str(people)])
        assert make_unlock_keys.read_customers() == listed
    make_unlock_keys.main(["cancel", "sam@example.com"])
    assert trial.working_key(sam["key"]) is None and trial.working_key(kim["key"])
    make_unlock_keys.main(["add", "sam@example.com", "paid"])
    assert trial.working_key(make_unlock_keys.read_customers()[-1]["key"])[1] == "sam@example.com"
    if os.name == "posix":
        assert (folder / "customers.csv").stat().st_mode & 0o077 == 0


def test_app_shows_whose_key_it_is_and_the_email_cannot_be_swapped(shop):
    assert trial.status()["email"] == ""
    key = make_unlock_keys.make_key(shop.signer, "sam@example.com")
    response = shop.client.post("/api/trial/unlock", json={"key": key})
    assert (response.json["unlocked"], response.json["email"]) == (True, "sam@example.com")
    raw = base64.b32decode(key.split("-", 1)[1] + "=" * (-len(key.split("-", 1)[1]) % 8))
    forged = base64.b32encode(raw.replace(b"sam@", b"kim@")).decode().rstrip("=")
    assert trial.read_key("YUBSUB-" + forged) is None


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
