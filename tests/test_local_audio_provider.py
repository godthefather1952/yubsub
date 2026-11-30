"""End-to-end local audio catalog integration; generated audio is test-owned."""
import json
import threading
import wave
from pathlib import Path

import pytest
from mutagen.wave import WAVE
from mutagen.id3 import TIT2, TPE1, TALB, TSRC

import app
import local_audio_provider as local
import spotify_source as spotify

TRACK = "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
SECOND = "https://open.spotify.com/track/0Lr4kGOYn9l83EjuK6cZFQ"
PLAYLIST = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"
ALBUM = "https://open.spotify.com/album/5uStDUB4nlmItpz2AYlFtd"


def make_wav(path, title, artist, album="Owned Album", isrc="USABC2300123"):
    with wave.open(str(path), "wb") as sample:
        sample.setnchannels(1)
        sample.setsampwidth(2)
        sample.setframerate(8000)
        sample.writeframes(b"\0\0" * 8000)
    tagged = WAVE(str(path))
    tagged.add_tags()
    tagged.tags.add(TIT2(encoding=3, text=[title]))
    tagged.tags.add(TPE1(encoding=3, text=[artist]))
    tagged.tags.add(TALB(encoding=3, text=[album]))
    tagged.tags.add(TSRC(encoding=3, text=[isrc]))
    tagged.save()
    return path


def save_manifest(root):
    data = {
        "tracks": {
            TRACK: {"title":"Original Recording", "artist":"Test Artist",
                    "album":"Owned Album", "duration_ms":1000, "isrc":"USABC2300123"},
            SECOND: {"title":"Second Recording", "artist":"Second Artist",
                     "album":"Owned Album", "duration_ms":1000, "isrc":"USABC2300124"},
        },
        "collections": {
            PLAYLIST: {"title":"My Saved Playlist", "tracks":[TRACK, SECOND]},
            ALBUM: {"title":"My Saved Album", "tracks":[TRACK, SECOND]},
        },
    }
    (root / "yubsub-spotify.json").write_text(json.dumps(data), encoding="utf-8")
    return data


@pytest.fixture
def music_folder(tmp_path, monkeypatch):
    root = tmp_path / "YUBSUB Library"
    root.mkdir()
    make_wav(root / "one.wav", "Original Recording", "Test Artist")
    make_wav(root / "two.wav", "Second Recording", "Second Artist",
             isrc="USABC2300124")
    save_manifest(root)
    monkeypatch.setenv("YUBSUB_LOCAL_LIBRARY_DIR", str(root))
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.delenv("YUBSUB_ALLOW_REMOTE_LIBRARY", raising=False)
    monkeypatch.setattr(spotify, "_PROVIDER_FACTORY", None)
    local.reset_cache()
    yield root
    local.reset_cache()


def test_real_wav_tags_are_indexed_and_have_opaque_ids(music_folder):
    provider = local.get_provider()
    assert len(provider.records) == 2
    assert all(row["id"].startswith("local:") for row in provider.records)
    assert all("/" not in row["id"] for row in provider.records)
    assert all("path" not in row for row in provider.records)
    sample = provider.records[0]
    assert sample["duration_ms"] == 1000
    assert sample["codec"] == "wav"
    assert sample["album"] == "Owned Album"
    assert sample["isrc"] in {"USABC2300123", "USABC2300124"}


@pytest.mark.parametrize("link,mode,count",[
    (TRACK, "single", 1), (ALBUM, "album", 2), (PLAYLIST, "playlist", 2)])
def test_real_provider_joins_manifest_to_audio_catalog(music_folder, link, mode, count):
    provider = local.get_provider()
    info = provider.metadata(link, 10)
    assert len(info["tracks"]) == count
    assert info["tracks"][0]["metadata_source"] == "user-manifest"
    result = spotify.preview(link, 10, include_matches=True)
    assert result["mode"] == mode
    for track in result["tracks"]:
        assert track["match"]["status"] == "auto"
        assert track["match"]["best"]["id"].startswith("local:")
        assert track["match"]["confidence"] >= 93


def test_bounded_audio_fetch_copies_actual_file(music_folder, tmp_path):
    provider = local.get_provider()
    match = provider.search_candidates(provider.metadata(TRACK, 1)["tracks"][0], 10)
    assert len(match) == 1
    output = tmp_path / "copied.source"
    provider.fetch_candidate(match[0]["id"], output, threading.Event())
    assert output.read_bytes() == (music_folder / "one.wav").read_bytes()
    assert output.stat().st_size > 16000
    with pytest.raises(ValueError):
        provider.fetch_candidate("local:" + "0"*32, tmp_path / "unknown.source",
                                 threading.Event())


def test_worker_fetches_real_owned_source_and_packages_zip(music_folder, tmp_path, monkeypatch):
    # Real source bytes + tags are retrieved; deterministic transcoder stub
    # isolates job-state and ZIP packaging from system FFmpeg installation.
    monkeypatch.setattr(spotify.shutil, "which", lambda cmd:"/usr/bin/"+cmd)
    def verified_transcode(source, output, fmt, bitrate):
        assert Path(source).read_bytes().startswith(b"RIFF")
        Path(output).write_bytes(b"ENCODED_TEST_ONLY")
    monkeypatch.setattr(spotify, "transcode", verified_transcode)
    folder = tmp_path / "output"
    folder.mkdir()
    job = dict(source="spotify", mode="playlist", format="mp3", url=PLAYLIST,
        directory=str(folder), stop=threading.Event(), quality="192",
        metadata=False, tagged=[], status="queued", title="", current="",
        total=0, done=0, succeeded=0, track_percent=0, failed=[],
        error=None, archive=None, finished=None, match_overrides={})
    spotify.run_spotify_job(job)
    assert job["status"] == "complete", job["error"]
    assert job["succeeded"] == 2
    import zipfile
    with zipfile.ZipFile(job["archive"]) as z:
        assert len(z.namelist()) == 2
        assert all(z.read(n) == b"ENCODED_TEST_ONLY" for n in z.namelist())


def test_unverified_oembed_requires_an_explicit_audio_choice(music_folder, monkeypatch):
    monkeypatch.setattr(local, "_oembed_track", lambda canonical: {
        "url":canonical, "title":"Original Recording", "artist":"",
        "album":"", "metadata_source":"spotify-oembed"})
    manifest = music_folder / "yubsub-spotify.json"
    info = json.loads(manifest.read_text())
    del info["tracks"][TRACK]
    manifest.write_text(json.dumps(info))
    local.reset_cache()
    result = spotify.preview(TRACK, 10, include_matches=True)
    assert result["tracks"][0]["match"]["status"] == "review"
    assert result["tracks"][0]["match"]["best"]["id"].startswith("local:")
    assert spotify.select_match(result["tracks"][0]["match"]) is None
    selected_id = result["tracks"][0]["match"]["best"]["id"]
    assert spotify.select_match(result["tracks"][0]["match"], selected_id)["id"] == selected_id


def test_remote_web_requests_cannot_access_local_files(music_folder):
    client = app.app.test_client()
    assert client.get("/api/sources").json["spotify"]
    assert client.get("/api/sources", environ_overrides={
        "REMOTE_ADDR": "192.0.2.10"}).json["spotify"] is False
    assert client.post("/api/spotify/preview", json={"url":TRACK},
        environ_overrides={"REMOTE_ADDR":"192.0.2.10"}).status_code == 403
    assert client.post("/api/spotify/preview", json={"url":TRACK},
        headers={"Origin":"https://evil.example"}).status_code == 403
    assert client.post("/api/spotify/preview", json={"url":TRACK},
        headers={"Origin":"http://127.0.0.1:5051"}).status_code == 200


def test_cloud_never_exposes_local_library(music_folder, monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("YUBSUB_SPOTIFY_HOSTED_ENABLED", raising=False)
    assert not local.available()
    # Hosted audio retrieval was blocked in live CI. Do not advertise
    # Spotify downloads on Render until explicitly verified/enabled.
    sources = app.app.test_client().get("/api/sources").json
    assert sources["spotify"] is False
    assert sources["spotify_mode"] == "disabled"


def test_hosted_spotify_requires_explicit_opt_in(music_folder, monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("YUBSUB_SPOTIFY_HOSTED_ENABLED", "1")
    assert not local.available()
    sources = app.app.test_client().get("/api/sources").json
    assert sources["spotify"] is True
    assert sources["spotify_mode"] == "automatic_match"


def test_symlink_outside_library_is_ignored(music_folder, tmp_path):
    outside = make_wav(tmp_path/"private.wav", "Private Recording", "Private Artist")
    shortcut = music_folder/"linked.wav"
    try:
        shortcut.symlink_to(outside)
    except (NotImplementedError, OSError):
        pytest.skip("No symlink privileges on platform")
    local.reset_cache()
    provider = local.get_provider()
    assert len(provider.records) == 2
    assert not any(row["title"]=="Private Recording" for row in provider.records)


def test_expired_path_or_cancelled_copy_cannot_expose_audio(music_folder, tmp_path):
    provider = local.get_provider()
    match = provider.search_candidates(provider.metadata(TRACK, 1)["tracks"][0], 10)
    stopped = threading.Event()
    stopped.set()
    target = tmp_path/"cancelled"
    with pytest.raises(InterruptedError):
        provider.fetch_candidate(match[0]["id"], target, stopped)
    assert not target.exists()
    (music_folder/"one.wav").unlink()
    with pytest.raises(ValueError):
        provider.fetch_candidate(match[0]["id"], target, threading.Event())
    assert not target.exists()


def test_manifest_cannot_be_used_to_read_an_arbitrary_host_path(music_folder):
    info = save_manifest(music_folder)
    info["tracks"][TRACK]["url"] = "/etc/passwd"
    (music_folder/"yubsub-spotify.json").write_text(json.dumps(info))
    local.reset_cache()
    provider = local.get_provider()
    assert provider.metadata(TRACK,1)["tracks"][0]["url"] == TRACK



def test_real_ffmpeg_single_track_api_download_when_available(music_folder):
    """Prove the complete API path without fake files or simulated encoding."""
    import shutil
    import time
    from mutagen import File as MutagenFile

    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg unavailable in this Python runner")
    client = app.app.test_client()
    response = client.post("/api/jobs", json={
        "source":"spotify", "url":TRACK, "mode":"single",
        "format":"mp3", "quality":"192", "metadata":False,
    })
    assert response.status_code == 202, response.json
    jid = response.json["id"]
    end = time.monotonic() + 20
    result = None
    while time.monotonic() < end:
        result = client.get("/api/jobs/" + jid).json
        if result["status"] in {"complete", "error", "cancelled"}:
            break
        time.sleep(0.1)
    assert result and result["status"] == "complete", result
    download = client.get("/api/jobs/" + jid + "/download")
    assert download.status_code == 200
    assert download.mimetype == "audio/mpeg"
    # ID3 and MP3 frame sync vary: the output must be decoded by Mutagen.
    from io import BytesIO
    from mutagen.mp3 import MP3
    encoded = MP3(BytesIO(download.data))
    assert encoded.info.length > 0.5
    assert len(download.data) > 1000
