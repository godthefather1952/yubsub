"""Offline end-to-end tests for manual Apple Music review and skipped-track retry."""
import threading
import zipfile
from pathlib import Path

import app
import spotify_source as spotify
from spotify_online_provider import YoutubeMatchProvider


URL = "https://music.apple.com/de/playlist/christmas-lofi-beats-xmas-winter-holidays-a-lofi-christmas/pl.u-GgA5YbBto9xylxj"
GOOD = "yt:AbCdEfGhI12"
AMBIGUOUS = "yt:AbCdEfGhI13"


def catalog():
    return {"title": "Test Holiday Mix", "tracks": [
        {"url": "https://music.apple.com/de/song/1234567890", "title": "Glitter",
         "artist": "Winter Signals", "album": "Winter", "duration_ms": 180000,
         "thumbnail": "", "metadata_source": "apple-public"},
        {"url": "https://music.apple.com/de/song/1234567891", "title": "Soft Lights",
         "artist": "Winter Signals", "album": "Winter", "duration_ms": 180000,
         "thumbnail": "", "metadata_source": "apple-public"}]}


class FakeSource:
    fetched = []
    def metadata(self, *_):
        return catalog()
    def search_candidates(self, track, maximum):
        base = {"title": track["title"], "artist": track["artist"],
                "album": track["album"], "duration_ms": track["duration_ms"]}
        if track["title"] == "Glitter":
            return [dict(base, id=GOOD)]
        return [dict(base, id=GOOD), dict(base, id=AMBIGUOUS)]
    def fetch_candidate(self, cid, dest, stopped):
        self.fetched.append(cid)
        Path(dest).write_bytes(b"GENERATED_AUDIO_SOURCE")


def job(folder):
    folder.mkdir()
    return dict(source="apple_music", mode="playlist", url=URL,
                directory=str(folder), format="mp3", quality="192",
                metadata=False, tagged=[], artwork=[], status="queued",
                stop=threading.Event(), total=0, done=0, succeeded=0,
                track_percent=0, failed=[], current="", archive=None, error=None)


def test_retry_only_skips_and_preserves_previous_audio(monkeypatch, tmp_path):
    FakeSource.fetched = []
    monkeypatch.setattr(spotify.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    monkeypatch.setattr(spotify, "transcode",
                        lambda source, target, fmt, quality: Path(target).write_bytes(
                            b"MP3_TEST_" + Path(source).read_bytes()))
    first = job(tmp_path / "first")
    spotify.run_spotify_job(first, provider_factory=FakeSource)
    assert first["status"] == "complete", first["error"]
    assert first["succeeded"] == 1
    assert first["failed_indices"] == [2]
    assert first["review"]["2"]["candidates"][0]["id"] in (GOOD, AMBIGUOUS)
    first_archive = Path(first["archive"]).read_bytes()
    with zipfile.ZipFile(first["archive"]) as previous:
        first_audio = previous.read("001 - Glitter.mp3")

    second = job(tmp_path / "retry")
    second["retry_from"] = first
    second["match_overrides"] = {"2": AMBIGUOUS}
    spotify.run_spotify_job(second, provider_factory=FakeSource)
    assert second["status"] == "complete", second["error"]
    assert second["succeeded"] == 2
    assert second["failed_indices"] == []
    assert FakeSource.fetched == [GOOD, AMBIGUOUS]
    with zipfile.ZipFile(second["archive"]) as merged:
        assert set(merged.namelist()) == {"001 - Glitter.mp3", "002 - Soft Lights.mp3"}
        assert merged.read("001 - Glitter.mp3") == first_audio
    assert Path(first["archive"]).read_bytes() == first_archive


def test_review_choices_are_not_silently_accepted():
    from spotify_source import match_track
    result = match_track(FakeSource(), catalog()["tracks"][1])
    assert result["status"] == "review"
    assert result["best"] is not None


def test_retry_endpoint_rejects_unoffered_recordings(monkeypatch, tmp_path):
    class StubThread:
        def __init__(self, target, args, daemon):
            self.target, self.args = target, args
        def start(self):
            pass
    monkeypatch.setattr(app.threading, "Thread", StubThread)
    original = job(tmp_path / "original")
    original.update(id="a" * 32, status="complete", title="Test Holiday Mix",
                    failed_indices=[2], entries=catalog()["tracks"],
                    review={"2": {"index": 2, "title": "Soft Lights",
                                   "artist": "Winter Signals",
                                   "candidates": [{"id": AMBIGUOUS, "title": "Soft Lights",
                                                   "artist": "Winter Signals", "score": 98}]}})
    archive = Path(original["directory"]) / "old.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("001 - Glitter.mp3", b"VALID")
    original["archive"] = str(archive)
    original["succeeded"] = 1
    monkeypatch.setitem(app.JOBS, original["id"], original)
    client = app.app.test_client()
    base = {"source": "apple_music", "mode": "playlist", "format": "mp3",
            "url": URL, "retry_from": original["id"]}
    invalid = client.post("/api/jobs", json={**base, "match_overrides": {"2": "yt:WRONGID1234"}})
    assert invalid.status_code == 400
    valid = client.post("/api/jobs", json={**base, "match_overrides": {"2": AMBIGUOUS}})
    assert valid.status_code == 202, valid.json
    spawned = valid.json["id"]
    assert app.JOBS[spawned]["match_overrides"] == {"2": AMBIGUOUS}
    app.JOBS[spawned]["stop"].set()


def test_all_review_playlist_finishes_with_retryable_report(monkeypatch, tmp_path):
    """All uncertain results must yield review options instead of a fatal error."""
    class NeedsReview(FakeSource):
        def search_candidates(self, track, maximum):
            return [dict(id=GOOD, title=track["title"], artist=track["artist"],
                         duration_ms=180000, album=track["album"], review_only=True)]

    monkeypatch.setattr(spotify.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    first = job(tmp_path / "all_review")
    spotify.run_spotify_job(first, provider_factory=NeedsReview)
    assert first["status"] == "complete", first["error"]
    assert first["succeeded"] == 0
    assert first["failed_indices"] == [1, 2]
    assert len(first["review"]) == 2
    with zipfile.ZipFile(first["archive"]) as archive:
        assert archive.namelist() == ["skipped-tracks.txt"]
        assert "Manual confirmation" in archive.read("skipped-tracks.txt").decode() or "Verify YouTube" in archive.read("skipped-tracks.txt").decode()
