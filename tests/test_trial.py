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
    shop.values["revoked_keys"] = [trial.key_id(key)]
    assert trial.songs_left() == 0


@pytest.mark.parametrize("bad", ["", "YUBSUB-", "hello", None, 7, ["x"], "YUBSUB-" + "A" * 116,
                                 "YUBSUB-" + "é" * 20])
def test_other_text_is_refused(shop, bad):
    assert shop.client.post("/api/trial/unlock", json={"key": bad}).status_code == 400
    assert trial.status()["unlocked"] is False


def test_changed_or_foreign_keys_are_refused(shop):
    key = make_unlock_keys.make_key(shop.signer)
    changed = key[:12] + ("A" if key[12] != "A" else "B") + key[13:]
    assert trial.key_id(changed) is None
    assert trial.key_id(make_unlock_keys.make_key(Ed25519PrivateKey.generate())) is None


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
    trial.count(21)
    job = dict(make_job(trial.songs_left()), source="spotify", url=url)
    spotify_source.run_spotify_job(job)
    assert job["status"] == "complete", job["error"]
    assert (job["succeeded"], trial.songs_left()) == (4, 0)
    shutil.rmtree(job["directory"])


def test_key_maker_creates_and_revokes(monkeypatch, tmp_path):
    settings = tmp_path / "trial.json"
    settings.write_text((ROOT / "trial.json").read_text())
    values = json.loads(settings.read_text())
    values["unlock_public_key"] = ""
    settings.write_text(json.dumps(values))
    folder = tmp_path / "keys"
    monkeypatch.setattr(make_unlock_keys, "SETTINGS", settings)
    monkeypatch.setattr(make_unlock_keys, "FOLDER", folder)
    monkeypatch.setattr(trial, "settings", lambda: json.loads(settings.read_text()))
    make_unlock_keys.main(["create", "3"])
    keys = next(folder.glob("keys-*.txt")).read_text().split()
    assert len({trial.key_id(key) for key in keys} - {None}) == 3
    if os.name == "posix":
        assert (folder / "private-key.txt").stat().st_mode & 0o077 == 0
    make_unlock_keys.main(["revoke", keys[0]])
    assert [trial._key_works(key) for key in keys] == [False, True, True]
    # Losing the private key must never silently replace it.
    (folder / "private-key.txt").unlink()
    with pytest.raises(SystemExit):
        make_unlock_keys.main(["create", "1"])


def test_every_build_bundles_the_settings():
    for script in ("windows-app/build_windows.ps1", "mac-app/build_macos.sh",
                   "chromeos-app/build_linux.sh"):
        text = (ROOT / script).read_text(encoding="utf-8")
        assert re.search(r"trial\.json[;:]\.", text) and "cryptography" in text, script
