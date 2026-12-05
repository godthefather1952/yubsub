"""Offline first-party Spotify source contract tests; no third-party calls."""
import threading
import zipfile
from pathlib import Path

import pytest

import app
import spotify_source as spotify

TRACK = "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
PLAYLIST = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"
ALBUM = "https://open.spotify.com/album/5uStDUB4nlmItpz2AYlFtd"


def test_spotify_link_normalization():
    assert spotify.spotify_url(TRACK + "?si=123") == (TRACK, "single")
    assert spotify.spotify_url(PLAYLIST) == (PLAYLIST, "playlist")
    assert spotify.spotify_url(ALBUM) == (ALBUM, "album")
    assert spotify.spotify_url(
        "https://open.spotify.com/intl-en/track/4cOdK2wGLETKBW3PvgPWqT"
    ) == (TRACK, "single")
    for bad in (
        "http://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT",
        "https://open.spotify.com.evil.test/track/4cOdK2wGLETKBW3PvgPWqT",
        "https://user:pass@open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT",
        "https://open.spotify.com:81/track/4cOdK2wGLETKBW3PvgPWqT",
        "https://open.spotify.com/track/not-an-id",
        "https://open.spotify.com/artist/4cOdK2wGLETKBW3PvgPWqT",
    ):
        assert spotify.spotify_url(bad) is None


def test_preview_normalizes_only_valid_tracks():
    result = spotify.normalize_preview({
        "title": "A Collection",
        "tracks": [
            {"url": TRACK, "title": "A Song", "artist": "Artist",
             "album": "Album", "thumbnail": "https://images.example/cover.jpg"},
            {"url": "https://attacker.invalid/audio", "title": "Ignore Me"},
        ]
    }, ALBUM, "album", 5)
    assert result["mode"] == "album"
    assert result["title"] == "A Collection"
    assert result["tracks"] == [{
        "url": TRACK, "title": "A Song", "artist": "Artist",
        "album": "Album", "thumbnail": "https://images.example/cover.jpg",
        "duration_ms": None, "isrc": "", "version": "", "explicit": None,
        "metadata_source": "", "release_date": "", "track_number": None,
    }]
    with pytest.raises(ValueError):
        spotify.normalize_preview({"tracks": []}, ALBUM, "album", 10)


def test_independent_provider_registration_and_preview(monkeypatch):
    monkeypatch.setattr(spotify, "_PROVIDER_FACTORY", None)
    monkeypatch.setenv("YUBSUB_SPOTIFY_DISABLED", "1")
    assert not spotify.enabled()
    with pytest.raises(spotify.SpotifySourceUnavailable):
        spotify.get_provider()
    with pytest.raises(TypeError):
        spotify.register_provider("not callable")
    class FirstPartySource:
        def metadata(self, link, max_tracks):
            return {"title": "Demo", "tracks": [{"url": link, "title": "Test"}]}
        def search_candidates(self, track, maximum):
            return [{"id":"demo:track", "title":track["title"], "artist":"Owner",
                     "duration_ms":180000}]
        def fetch_candidate(self, cid, destination, stop):
            Path(destination).write_bytes(b"DEMO")
    spotify.register_provider(FirstPartySource)
    try:
        assert spotify.enabled()
        assert spotify.preview(TRACK, 10)["tracks"][0]["title"] == "Test"
    finally:
        spotify.register_provider(None)
    assert not spotify.enabled()


def test_disabled_spotify_source_blocks_jobs_but_not_youtube(monkeypatch):
    monkeypatch.setenv("YUBSUB_SPOTIFY_DISABLED", "1")
    monkeypatch.setattr(spotify, "_PROVIDER_FACTORY", None)
    client = app.app.test_client()
    assert client.get("/api/sources").json == {
        "youtube": True, "spotify": False, "apple_music": True,
        "spotify_mode": "disabled"}
    assert client.post("/api/spotify/preview", json={"url": TRACK}).status_code == 503
    assert client.post("/api/jobs", json={
        "source": "spotify", "mode": "single", "url": TRACK}).status_code == 503
    assert client.post("/api/jobs", json={
        "source": "youtube", "mode": "single", "url": TRACK}).status_code == 400


def make_job(folder, mode):
    link = {"single": TRACK, "playlist": PLAYLIST, "album": ALBUM}[mode]
    return dict(id="spotify-" + mode, source="spotify", mode=mode,
                format="mp3", url=link, directory=str(folder),
                stop=threading.Event(), quality="192", metadata=False, tagged=[],
                status="queued", title="", current="", total=0,
                done=0, succeeded=0, track_percent=0,
                failed=[], error=None, archive=None, finished=None)


@pytest.mark.parametrize("mode,count", [
    ("single", 1), ("playlist", 2), ("album", 2)])
def test_worker_accepts_owned_source_audio_without_converter_sites(
        monkeypatch, tmp_path, mode, count):
    monkeypatch.setattr(spotify.shutil, "which", lambda executable: "/usr/bin/" + executable)
    monkeypatch.setattr(spotify, "transcode",
        lambda src, target, fmt, quality: Path(target).write_bytes(b"VALID_TEST_AUDIO"))
    class OwnedAudioSource:
        def metadata(self, link, max_tracks):
            return {"title": "Owned Collection", "tracks": [
                {"url": TRACK, "title": "Song " + str(n),
                 "artist": "Owner", "album": "Studio", "duration_ms":180000}
                for n in range(count)]}
        def search_candidates(self, track, maximum):
            return [{"id":"owned:"+track["title"].replace(" ","_"),
                     "title":track["title"], "artist":"Owner",
                     "album":"Studio", "duration_ms":180000, "codec":"flac"}]
        def fetch_candidate(self, candidate_id, destination, stopped):
            Path(destination).write_bytes(b"OWNED_TEST_SOURCE_AUDIO")
    folder = tmp_path / mode
    folder.mkdir()
    job = make_job(folder, mode)
    spotify.run_spotify_job(job, provider_factory=OwnedAudioSource)
    assert job["status"] == "complete", job["error"]
    assert job["succeeded"] == count
    if mode == "single":
        assert Path(job["archive"]).suffix == ".mp3"
        assert Path(job["archive"]).read_bytes() == b"VALID_TEST_AUDIO"
    else:
        with zipfile.ZipFile(job["archive"]) as archive:
            assert len(archive.namelist()) == count
            assert archive.namelist()[0].startswith("001 - Song 0")


def test_cancelled_job_removes_partial_files(monkeypatch, tmp_path):
    monkeypatch.setattr(spotify.shutil, "which", lambda exe: "/usr/bin/" + exe)
    class OwnedAudioSource:
        def metadata(self, link, max_tracks):
            return {"title": "Demo", "tracks": [{"url": TRACK, "title": "A Song",
                     "artist":"Singer", "duration_ms":180000}]}
        def search_candidates(self, track, maximum):
            return [{"id":"local:one", "title":"A Song", "artist":"Singer",
                     "duration_ms":180000}]
        def fetch_candidate(self, candidate_id, destination, stopped):
            Path(destination).write_bytes(b"PARTIAL")
            raise InterruptedError("cancelled")
    folder = tmp_path / "cancel"
    folder.mkdir()
    job = make_job(folder, "single")
    spotify.run_spotify_job(job, provider_factory=OwnedAudioSource)
    assert job["status"] == "cancelled"
    assert not folder.exists()


def test_no_external_converter_dependency_or_tokens():
    src = (Path(__file__).resolve().parents[1] / "spotify_source.py").read_text()
    assert "spotmate" not in src.lower()
    assert "getTrackData" not in src
    assert "csrf-token" not in src
    assert "_PROVIDER_FACTORY" in src
    assert "fetch_candidate" in src
    assert "search_candidates" in src
    assert "rank_matches" in src



def test_flask_preview_exposes_verified_catalog_match_and_rejects_forged_choice(monkeypatch):
    monkeypatch.setattr(spotify, "_PROVIDER_FACTORY", None)
    class OwnedCatalog:
        def metadata(self, link, maximum):
            return {"title":"Library",
                    "tracks":[{"url":TRACK, "title":"A Song",
                               "artist":["Owner", {"name":"Guest"}],
                               "album":"Studio", "isrc":"USABC2300123",
                               "duration_ms":180000}]}
        def search_candidates(self, track, maximum):
            return [{"id":"owned:recording1", "title":"A Song",
                     "artist":"Owner, Guest", "album":"Studio",
                     "isrc":"USABC2300123", "duration_ms":180000}]
        def fetch_candidate(self, candidate_id, dest, stopped):
            Path(dest).write_bytes(b"DEMO_AUDIO")
    spotify.register_provider(OwnedCatalog)
    try:
        client=app.app.test_client()
        response=client.post("/api/spotify/preview",
            json={"url":TRACK, "include_matches":True})
        assert response.status_code==200,response.json
        track=response.json["tracks"][0]
        assert track["artist"]=="Owner, Guest"
        assert track["match"]["status"]=="auto"
        assert track["match"]["best"]["id"]=="owned:recording1"
        invalid=client.post("/api/jobs",json={
            "source":"spotify","url":TRACK,"mode":"single",
            "match_overrides":{TRACK:"https://untrusted.invalid/file"}})
        assert invalid.status_code==400
        assert "selection" in invalid.json["error"].lower()
    finally:
        spotify.register_provider(None)


def test_source_tabs_and_copies_stay_in_sync():
    root = Path(__file__).resolve().parents[1]
    website = (root / "index.html").read_text()
    desktop = (root / "static" / "index.html").read_text()
    assert website == desktop
    assert 'name="source" value="spotify"' in website
    assert 'name="mode" value="album"' in website
    assert "/api/spotify/preview" in website
    assert "source:jobSource" in website
