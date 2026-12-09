"""Apple-only adapter regression: Spotify matching and download code stay shared."""
import threading
import zipfile
from pathlib import Path

import apple_music_source as apple
import spotify_online_provider as online
import spotify_source as spotify


PLAYLIST = (
    "https://music.apple.com/de/playlist/"
    "christmas-lofi-beats-xmas-winter-holidays-a-lofi-christmas/"
    "pl.u-GgA5YbBto9xylxj"
)


def track(n):
    return {
        "url": f"https://music.apple.com/de/song/{1234567890+n}",
        "title": f"Holiday Track {n}",
        "artist": "Original Artist",
        "album": "Holiday Album",
        "thumbnail": "",
        "duration_ms": 180000,
        "metadata_source": "apple-public",
    }


def test_real_hyphenated_apple_playlist_link_supported_without_looser_hosts():
    assert apple.apple_music_url(PLAYLIST) == (PLAYLIST, "playlist")
    assert apple.apple_music_url(PLAYLIST.replace("music.apple.com/", "music.apple.com.evil/")) is None


def test_apple_adapter_does_not_own_audio_matching_or_downloading():
    provider = apple.AppleMusicProvider()
    assert callable(provider.metadata)
    assert callable(provider.resolve_track)
    assert not hasattr(provider, "search_candidates")
    assert not hasattr(provider, "fetch_candidate")


def test_102_apple_entries_keep_original_order_and_spotify_style_fields():
    songs = [track(i) for i in range(1, 103)]
    normalized = apple.normalize_apple_preview(
        {"title": "Christmas LoFi", "tracks": songs},
        PLAYLIST, "playlist", 200)
    assert len(normalized["tracks"]) == 102
    assert normalized["tracks"][0]["title"] == "Holiday Track 1"
    assert normalized["tracks"][-1]["title"] == "Holiday Track 102"
    for item in normalized["tracks"]:
        assert item["metadata_source"] == "apple-public"
        assert item["artist"] == "Original Artist"
        assert item["duration_ms"] == 180000
        assert {"title", "artist", "album", "duration_ms",
                "thumbnail", "url", "isrc", "track_number"}.issubset(item)


def test_apple_feeds_unchanged_spotify_matcher_and_audio_pipeline(monkeypatch, tmp_path):
    songs = [track(1), track(2)]
    calls = {"search": [], "download": [], "metadata": 0}

    def apple_metadata(self, link, max_tracks):
        calls["metadata"] += 1
        assert link == PLAYLIST
        return {"title": "Christmas LoFi", "tracks": songs}

    def matching(self, song, maximum):
        calls["search"].append(song["title"])
        # These are the same verified candidate fields that Spotify passes
        # to music_matcher.rank_matches; no Apple-specific approval step.
        return [{
            "id": "yt:" + ("AbCdEfGhI12" if song["title"].endswith("1")
                           else "AbCdEfGhI13"),
            "title": song["title"], "artist": song["artist"],
            "album": song["album"], "duration_ms": song["duration_ms"],
        }]

    def fetch(self, candidate_id, destination, stopped):
        calls["download"].append(candidate_id)
        Path(destination).write_bytes(b"AUTHORIZED_TEST_AUDIO")

    monkeypatch.setattr(apple.AppleMusicProvider, "metadata", apple_metadata)
    monkeypatch.setattr(apple.AppleMusicProvider, "resolve_track", lambda self, song: song)
    # Unit tests must be offline; test catalog search separately.
    from apple_recording_provider import AppleMusicRecordingProvider
    monkeypatch.setattr(AppleMusicRecordingProvider, "_music_search",
                        lambda self, item, limit: [])
    monkeypatch.setattr(online.YoutubeMatchProvider, "search_candidates", matching)
    monkeypatch.setattr(online.YoutubeMatchProvider, "fetch_candidate", fetch)
    monkeypatch.setattr(spotify.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    monkeypatch.setattr(
        spotify, "transcode",
        lambda source, target, audio_format, quality:
            Path(target).write_bytes(b"SIMULATED_MP3"),
    )
    folder = tmp_path / "playlist"
    folder.mkdir()
    job = {
        "source": "apple_music", "mode": "playlist", "url": PLAYLIST,
        "directory": str(folder), "format": "mp3", "quality": "192",
        "metadata": False, "tagged": [], "artwork": [], "status": "queued",
        "stop": threading.Event(), "total": 0, "done": 0,
        "failed": [], "current": "", "succeeded": 0,
        "track_percent": 0, "archive": None, "error": None,
    }
    spotify.run_spotify_job(job)
    assert job["status"] == "complete", job["error"]
    assert job["succeeded"] == 2
    assert job["failed"] == []
    assert calls["metadata"] == 1
    assert calls["search"] == ["Holiday Track 1", "Holiday Track 2"]
    assert calls["download"] == ["yt:AbCdEfGhI12", "yt:AbCdEfGhI13"]
    with zipfile.ZipFile(job["archive"]) as archive:
        assert archive.namelist() == [
            "001 - Holiday Track 1.mp3", "002 - Holiday Track 2.mp3"]
