"""Spotify failures shown to users stay about the song."""
import threading

import pytest

import app
import spotify_source

SPOTIFY_ID = "1" * 22
PLAYABLE_ERROR = "ERROR: [youtube] abcdefghijk: Video unavailable. This video is private"


class Provider:
    def __init__(self, error, metadata_error=None):
        self.error, self.metadata_error = error, metadata_error

    def metadata(self, url, maximum):
        if self.metadata_error:
            raise RuntimeError(self.metadata_error)
        return {"title": "Set", "tracks": [{
            "url": "https://open.spotify.com/track/" + SPOTIFY_ID,
            "title": "My Song", "artist": "Artist", "duration_ms": 180000}]}

    def search_candidates(self, track, maximum):
        return [{"id": "yt:abcdefghijk", "title": "My Song", "artist": "Artist",
                 "duration_ms": 180000}]

    def fetch_candidate(self, candidate_id, destination, stopped):
        raise RuntimeError(self.error)


def run(tmp_path, monkeypatch, mode, provider):
    monkeypatch.setattr(spotify_source.shutil, "which", lambda name: name)
    kind = "track" if mode == "single" else "playlist"
    folder = tmp_path / mode
    folder.mkdir()
    job = dict(id="x", directory=str(folder), url=f"https://open.spotify.com/{kind}/{SPOTIFY_ID}",
               mode=mode, source="spotify", format="mp3", quality="192", metadata=True,
               stop=threading.Event(), status="queued", title="", current="", total=0, done=0,
               succeeded=0, track_percent=0, failed=[], error=None, archive=None, finished=None)
    spotify_source.run_spotify_job(job, lambda: provider)
    return job


@pytest.mark.parametrize("mode,label,error", [
    ("single", "My Song: Song failed", "Song failed."),
    ("playlist", "001 - My Song: Song failed", "No songs could be downloaded."),
])
@pytest.mark.parametrize("cause", [
    PLAYABLE_ERROR, "failed to extract any player response", "HTTP Error 429: Too Many Requests"])
def test_failed_song_message(tmp_path, monkeypatch, mode, label, error, cause):
    job = run(tmp_path, monkeypatch, mode, Provider(cause))
    assert job["status"] == "error"
    assert job["failed"] == [label]
    assert job["error"] == error


def test_job_level_errors(tmp_path, monkeypatch):
    blocked = run(tmp_path, monkeypatch, "playlist", Provider("", "HTTP Error 429"))
    assert blocked["error"] == "Spotify download failed."
    useful = run(tmp_path, monkeypatch, "single", Provider("", "Spotify page unavailable"))
    assert useful["error"] == "Spotify page unavailable"


def test_youtube_keeps_its_detailed_error():
    assert "YouTube" in app.readable_error("failed to extract any player response")
