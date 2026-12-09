"""Offline Apple catalog discovery regressions: Spotify code and matching untouched."""
import threading
from pathlib import Path
import zipfile

import pytest

import apple_music_source as apple
import spotify_online_provider as online
import spotify_source as spotify
from apple_recording_provider import (
    AppleMusicRecordingProvider, _catalog_candidate, _duration_ms)
from music_matcher import rank_matches

PLAYLIST = ("https://music.apple.com/de/playlist/christmas-lofi-beats-xmas-"
            "winter-holidays-a-lofi-christmas/pl.u-GgA5YbBto9xylxj")
TITLES = ["Soulful Holidays", "Comfort Night",
          "Home for Christmas", "Delightful Times"]
VIDEOS = ["AbCdEfGhI12", "AbCdEfGhI13", "AbCdEfGhI14", "AbCdEfGhI15"]


def track(title, artist="Holiday Lo-Fi Collective"):
    return {
        "title": title, "artist": artist, "album": "Christmas Lo-Fi",
        "duration_ms": 126000, "metadata_source": "apple-public",
        "url": "https://music.apple.com/de/song/1234567890",
        "thumbnail": "",
    }


def music_row(title, artist, video_id, **extra):
    return {
        "resultType": "song",
        "videoId": video_id, "title": title,
        "artists": [{"name": artist}],
        "album": {"name": "Christmas Lo-Fi"},
        "duration_seconds": 126, **extra,
    }


class FakeMusic:
    def __init__(self, mapping=None):
        self.mapping = mapping or {}
        self.calls = []

    def search(self, query, filter, limit, ignore_spelling):
        self.calls.append((query, filter))
        return self.mapping.get((query, filter), [])


@pytest.mark.parametrize("title,video", list(zip(TITLES, VIDEOS)))
def test_holiday_lofi_track_auto_discovered_from_credited_music_catalog(
        monkeypatch, title, video):
    details = track(title)
    client = FakeMusic({
        (f"{details['artist']} {title}", "songs"):
            [music_row(title, details["artist"], video)]
    })
    provider = AppleMusicRecordingProvider(music_client_factory=lambda: client)
    # Catalog search must not fall back to unhelpful "official audio" query.
    monkeypatch.setattr(online.YoutubeMatchProvider, "search_candidates",
                        lambda *_: (_ for _ in ()).throw(
                            AssertionError("catalog match should skip YouTube fallback")))
    candidates = provider.search_candidates(details, 40)
    assert len(candidates) == 1
    assert candidates[0]["id"] == "yt:" + video
    assert candidates[0]["artist"] == details["artist"]
    assert candidates[0]["duration_ms"] == 126000
    assert rank_matches(details, candidates)["status"] == "auto"
    assert provider.eligible_ids == {"yt:" + video}
    assert len(client.calls) == 1


def test_title_only_ytmusic_query_recovers_unindexed_artist_title_search(
        monkeypatch):
    details = track("Comfort Night")
    query = details["title"]
    client = FakeMusic({
        (query, "songs"): [music_row(query, details["artist"], VIDEOS[0])]
    })
    provider = AppleMusicRecordingProvider(music_client_factory=lambda: client)
    monkeypatch.setattr(online.YoutubeMatchProvider, "search_candidates",
                        lambda *_: (_ for _ in ()).throw(
                            AssertionError("title-only music catalog match was missed")))
    output = provider.search_candidates(details, 40)
    assert output[0]["id"] == "yt:" + VIDEOS[0]
    assert (query, "songs") in client.calls


def test_wrong_artist_track_and_long_duration_never_auto_download():
    reference = track("Soulful Holidays")
    wrong_artist = music_row("Soulful Holidays", "Completely Different",
                             VIDEOS[0])
    assert _catalog_candidate(wrong_artist, reference, "songs") is None
    wrong_version = music_row("Soulful Holidays (Live)",
                              reference["artist"], VIDEOS[0])
    result = _catalog_candidate(wrong_version, reference, "songs")
    assert result is not None
    assert rank_matches(reference, [result])["status"] == "rejected"
    long_audio = music_row("Soulful Holidays", reference["artist"],
                           VIDEOS[0], duration_seconds=380)
    result = _catalog_candidate(long_audio, reference, "songs")
    assert rank_matches(reference, [result])["status"] == "rejected"


def test_uncredited_song_not_fabricated_from_apple_artist():
    reference = track("Soulful Holidays")
    row = music_row("Soulful Holidays", reference["artist"], VIDEOS[0])
    row["artists"] = []
    assert _catalog_candidate(row, reference, "songs") is None
    row["artists"] = [{"name": "Other Artist"}]
    assert _catalog_candidate(row, reference, "songs") is None
    row["artists"] = [{"name": reference["artist"]}]
    row["videoId"] = "invalid-id"
    assert _catalog_candidate(row, reference, "songs") is None


def test_music_catalog_timeout_falls_back_to_unchanged_spotify_provider(
        monkeypatch):
    class Unavailable:
        def search(self, **kwargs):
            raise OSError("YouTube Music unavailable")
    provider = AppleMusicRecordingProvider(music_client_factory=Unavailable)
    called = []
    def fallback(self, details, maximum):
        called.append((details["title"], maximum))
        self.eligible_ids = {"yt:" + VIDEOS[1]}
        return [{"id": "yt:" + VIDEOS[1], "title": details["title"],
                 "artist": details["artist"], "duration_ms": 126000}]
    monkeypatch.setattr(online.YoutubeMatchProvider, "search_candidates", fallback)
    rows = provider.search_candidates(track("Comfort Night"), 40)
    assert called == [("Comfort Night", 40)]
    assert rows[0]["id"] == "yt:" + VIDEOS[1]
    assert provider.music_diagnostics["errors"] >= 1


def test_duration_conversions():
    assert _duration_ms({"duration_seconds": 126}) == 126000
    assert _duration_ms({"duration": "2:06"}) == 126000
    assert _duration_ms({"duration": "1:02:06"}) == 3726000
    assert _duration_ms({"duration": "unknown"}) is None


def test_four_apple_tracks_complete_automatically_without_review(
        monkeypatch, tmp_path):
    songs = [{**track(name), "url": f"https://music.apple.com/de/song/{1234567890+i}"}
             for i, name in enumerate(TITLES)]
    clients = {title: FakeMusic({
        (f"{songs[i]['artist']} {title}", "songs"):
            [music_row(title, songs[i]["artist"], VIDEOS[i])]
    }) for i, title in enumerate(TITLES)}

    def from_catalog(self, item, maximum):
        # This exercises the exact Apple-only provider used by the worker.
        self.music_client_factory = lambda: clients[item["title"]]
        return AppleMusicRecordingProvider.search_candidates(self, item, maximum)

    def source_metadata(self, link, maximum):
        assert link == PLAYLIST
        return {"title": "Christmas Lo-Fi", "tracks": songs}

    def fetch(self, candidate_id, destination, stopped):
        Path(destination).write_bytes(b"AUTHORIZED_TEST_TRACK")

    monkeypatch.setattr(apple.AppleMusicProvider, "metadata", source_metadata)
    monkeypatch.setattr(apple.AppleMusicProvider, "resolve_track",
                        lambda self, item: item)
    monkeypatch.setattr(AppleMusicRecordingProvider, "music_client_factory", None,
                        raising=False)
    # Avoid patching subclass.search_candidates recursively.
    monkeypatch.setattr(AppleMusicRecordingProvider, "_music_search",
                        lambda self, item, limit: [
                            music_row(item["title"], item["artist"],
                                      VIDEOS[TITLES.index(item["title"])]) and
                            _catalog_candidate(
                                music_row(item["title"], item["artist"],
                                          VIDEOS[TITLES.index(item["title"])]),
                                item, "songs")])
    monkeypatch.setattr(online.YoutubeMatchProvider, "fetch_candidate", fetch)
    monkeypatch.setattr(spotify.shutil, "which", lambda *_: "/usr/bin/ffmpeg")
    monkeypatch.setattr(spotify, "transcode",
                        lambda source, target, audio_format, bitrate:
                            Path(target).write_bytes(b"SIMULATED_MP3"))

    folder = tmp_path / "output"
    folder.mkdir()
    job = {
        "source": "apple_music", "mode": "playlist", "url": PLAYLIST,
        "directory": str(folder), "format": "mp3", "quality": "192",
        "metadata": False, "tagged": [], "artwork": [], "status": "queued",
        "stop": threading.Event(), "total": 0, "done": 0, "succeeded": 0,
        "track_percent": 0, "failed": [], "current": "",
        "archive": None, "error": None,
    }
    spotify.run_spotify_job(job)
    assert job["status"] == "complete", job["error"]
    assert job["succeeded"] == 4
    assert job["failed"] == []
    with zipfile.ZipFile(job["archive"]) as result:
        assert result.namelist() == [f"{i:03d} - {title}.mp3"
                                     for i, title in enumerate(TITLES, 1)]


def test_real_comfort_night_dual_artist_credits_match_without_review():
    # Public Apple Music metadata credits sunday museum and Jowally, 2:09.
    original = track("Comfort Night", "sunday museum, Jowally")
    original["duration_ms"] = 129000
    row = music_row("Comfort Night", "sunday museum", VIDEOS[1],
                    duration_seconds=129)
    row["artists"] = [{"name": "sunday museum"}, {"name": "Jowally"}]
    result = _catalog_candidate(row, original, "songs")
    assert result["artist"] == "sunday museum, Jowally"
    assert result["duration_ms"] == 129000
    assert rank_matches(original, [result])["status"] == "auto"
