"""No-network tests for frictionless YouTube Music catalog matching."""
import threading
import zipfile
from pathlib import Path

from music_matcher import rank_matches, select_match
from ytmusic_catalog import catalog_candidates
import spotify_source as spotify

TRACK = {"title": "Glitter", "artist": "Winter Signals",
         "album": "Winter Lo-Fi", "duration_ms": 182000, "metadata_source": "apple-public"}
VIDEO = "AbCdEfGhI12"


def row(**updates):
    result = {"videoId": VIDEO, "resultType": "song", "title": "Glitter",
              "artists": [{"name": "Winter Signals", "id": "UCmusic"}],
              "album": {"name": "Winter Lo-Fi"}, "duration_seconds": 182,
              "isExplicit": False}
    result.update(updates)
    return result


class FakeMusic:
    calls = []
    def search(self, query, filter, limit, ignore_spelling):
        self.calls.append(filter)
        if filter == "songs":
            return [row()]
        return []


def test_actual_ytmusic_artist_and_album_are_preserved():
    FakeMusic.calls = []
    candidates = catalog_candidates(TRACK, 30, client_factory=FakeMusic)
    assert len(candidates) == 1
    assert candidates[0]["id"] == "yt:" + VIDEO
    assert candidates[0]["artist"] == "Winter Signals"
    assert candidates[0]["album"] == "Winter Lo-Fi"
    assert candidates[0]["duration_ms"] == 182000
    assert candidates[0]["catalog_song"] is True
    assert FakeMusic.calls == ["songs", "videos"]


def test_catalog_song_is_auto_approved_without_manual_review():
    choice = rank_matches(TRACK, catalog_candidates(TRACK, 30, client_factory=FakeMusic))
    assert choice["status"] == "auto"
    assert select_match(choice)["id"] == "yt:" + VIDEO


def test_two_identical_credited_catalog_songs_have_deterministic_auto_choice():
    other = dict(row(), videoId="AbCdEfGhI13")
    song_candidates = [
        {"id": "yt:" + entry["videoId"], "title": entry["title"],
         "artist": "Winter Signals", "album": "Winter Lo-Fi",
         "duration_ms": 182000, "catalog_song": True}
        for entry in (row(), other)]
    match = rank_matches(TRACK, song_candidates)
    assert match["margin"] == 0
    assert match["status"] == "auto"
    assert select_match(match) is not None


def test_catalog_cannot_fabricate_missing_or_different_artist():
    class NoCredits:
        def search(self, *args, **kwargs):
            return [row(artists=[])]
    class WrongArtist:
        def search(self, *args, **kwargs):
            return [row(artists=[{"name": "Completely Different Artist"}])]
    assert catalog_candidates(TRACK, 20, client_factory=NoCredits) == []
    assert catalog_candidates(TRACK, 20, client_factory=WrongArtist) == []


def test_uncredited_flat_music_hits_remain_unapproved():
    uncertain = {"id": "yt:" + VIDEO, "title": "Glitter",
                 "artist": "Winter Signals", "duration_ms": 182000,
                 "review_only": True}
    decision = rank_matches(TRACK, [uncertain])
    assert decision["status"] == "review"
    assert select_match(decision) is None


def test_wrong_duration_and_remix_never_auto_select():
    for candidate in (
        {"id": "yt:" + VIDEO, "title": "Glitter", "artist": "Winter Signals",
         "duration_ms": 290000, "catalog_song": True},
        {"id": "yt:" + VIDEO, "title": "Glitter (Remix)", "artist": "Winter Signals",
         "duration_ms": 182000, "catalog_song": True},
        {"id": "yt:" + VIDEO, "title": "Glitter", "artist": "Different Artist",
         "duration_ms": 182000, "catalog_song": True},
    ):
        result = rank_matches(TRACK, [candidate])
        assert result["status"] != "auto"
        assert select_match(result) is None


def test_missing_duration_does_not_auto_approve_catalog_entry():
    decision = rank_matches(TRACK, [{
        "id": "yt:" + VIDEO, "title": "Glitter",
        "artist": "Winter Signals", "catalog_song": True}])
    assert decision["status"] != "auto"


def test_catalog_error_falls_back_without_failing_playlist():
    class ErrorMusic:
        def search(self, *args, **kwargs):
            raise RuntimeError("Music public metadata unavailable")
    assert catalog_candidates(TRACK, 20, client_factory=ErrorMusic) == []


def test_catalog_auto_song_completes_playlist_without_ui_review(monkeypatch, tmp_path):
    import app as backend
    class OwnedAudio:
        def metadata(self, *_):
            return {"title": "Holiday Mix", "tracks": [{
                **TRACK, "url": "https://music.apple.com/de/song/1234567890",
                "thumbnail": ""}]}
        def search_candidates(self, song, maximum):
            return catalog_candidates(song, maximum, client_factory=FakeMusic)
        def fetch_candidate(self, candidate_id, path, stopped):
            assert candidate_id == "yt:" + VIDEO
            Path(path).write_bytes(b"TEST_SOURCE_ONLY")

    monkeypatch.setattr(spotify.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    monkeypatch.setattr(spotify, "transcode",
                        lambda src, target, fmt, bitrate:
                        Path(target).write_bytes(b"TEST_MP3_AUDIO_ONLY"))
    folder = tmp_path / "automatic"
    folder.mkdir()
    job = {"source": "apple_music", "mode": "playlist",
           "url": "https://music.apple.com/de/playlist/holiday/pl.u-GgA5YbBto9xylxj",
           "directory": str(folder), "format": "mp3", "quality": "192",
           "metadata": False, "tagged": [], "artwork": [], "status": "queued",
           "stop": threading.Event(), "total": 0, "done": 0, "succeeded": 0,
           "track_percent": 0, "failed": [], "current": "",
           "archive": None, "error": None}
    spotify.run_spotify_job(job, provider_factory=OwnedAudio)
    assert job["status"] == "complete", job["error"]
    assert job["succeeded"] == 1
    assert job["review"] == {}
    with zipfile.ZipFile(job["archive"]) as bundle:
        assert bundle.namelist() == ["001 - Glitter.mp3"]
    ui = (Path(__file__).resolve().parents[1] / "static/index.html").read_text()
    assert 'if(jobSource==="apple_music"){el("review-panel").hidden=true;}' in ui


def test_provider_auto_catalog_fast_path_skips_unnecessary_searches(monkeypatch):
    import spotify_online_provider as online

    class UnexpectedYouTubeRequest:
        def __init__(self, *_):
            raise AssertionError("A verified catalog song should not trigger additional searches")

    candidates = catalog_candidates(TRACK, 20, client_factory=FakeMusic)
    monkeypatch.setattr(online, "catalog_candidates", lambda *_: candidates)
    monkeypatch.setattr(online.yt_dlp, "YoutubeDL", UnexpectedYouTubeRequest)
    provider = online.YoutubeMatchProvider()
    resolved = provider.search_candidates(TRACK, 20)
    assert resolved == candidates
    assert "yt:" + VIDEO in provider.eligible_ids
    assert provider.last_search_diagnostics["music_catalog_candidates"] == 1
    assert provider.last_search_diagnostics["queries"] == 0


def test_credited_guest_artist_does_not_block_primary_artist_auto_match():
    class GuestMusic:
        def search(self, query, filter, limit, ignore_spelling):
            if filter != "songs":
                return []
            return [row(artists=[{"name": "Winter Signals"}, {"name": "Guest Producer"}])]
    matches = catalog_candidates(TRACK, 20, client_factory=GuestMusic)
    assert len(matches) == 1
    assert matches[0]["artist"] == "Winter Signals"
    assert rank_matches(TRACK, matches)["status"] == "auto"
