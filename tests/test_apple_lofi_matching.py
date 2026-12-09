"""Offline discovery tests: YouTube Music songs/videos and conservative review."""
from music_matcher import rank_matches, select_match
from spotify_online_provider import YoutubeMatchProvider, _youtube_candidate

TRACK = {"title": "Glitter", "artist": "Winter Signals", "duration_ms": 182000}
VID = "AbCdEfGhI12"


def test_credited_artist_on_independent_channel():
    row = {"id": VID, "title": "Glitter - Winter Signals",
           "channel": "LoFi Curators", "duration": 182}
    candidate = _youtube_candidate(row, "Winter Signals")
    assert candidate["title"] == "Glitter"
    assert candidate["artist"] == "Winter Signals"


def test_unrelated_curator_never_verified():
    assert _youtube_candidate(
        {"id": VID, "title": "Holiday Relaxing Mix",
         "channel": "Curator", "duration": 182}, "Winter Signals") is None


def test_wrong_version_still_rejected():
    result = rank_matches(TRACK, [{
        "id": "yt:" + VID, "title": "Glitter (Remix)",
        "artist": TRACK["artist"], "duration_ms": 182000}])
    assert result["status"] == "rejected"


def _mock(monkeypatch, music_songs, details=None, youtube=None, music_videos=None):
    import spotify_online_provider as online
    import app

    requested = []
    details = details or {}
    youtube = youtube or []
    music_videos = music_videos or []
    class FakeYoutubeDL:
        def __init__(self, options): pass
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def extract_info(self, query, download=False):
            requested.append(query)
            if "music.youtube.com/search" in query and query.endswith("#songs"):
                return {"entries": music_songs}
            if "music.youtube.com/search" in query and query.endswith("#videos"):
                return {"entries": music_videos}
            if query.startswith("ytsearch"):
                return {"entries": youtube}
            return details.get(query.rsplit("=", 1)[-1], {})

    monkeypatch.setattr(online.yt_dlp, "YoutubeDL", FakeYoutubeDL)
    monkeypatch.setattr(online, "catalog_candidates", lambda *_: [])
    monkeypatch.setattr(app, "yt_options", lambda **kwargs: kwargs)
    return requested


def test_direct_music_song_discovery_and_strict_manual_review(monkeypatch):
    requested = _mock(monkeypatch, [{
        "id": VID, "title": "Glitter", "channel": "Unknown Distribution",
        "duration": 182,
    }])
    provider = YoutubeMatchProvider()
    candidates = provider.search_candidates(TRACK, 20)
    assert any("music.youtube.com/search" in q and "#songs" in q for q in requested)
    assert len(candidates) == 1
    assert candidates[0]["review_only"] is True
    result = rank_matches(TRACK, candidates)
    assert result["status"] == "review"
    assert select_match(result) is None
    assert select_match(result, "yt:" + VID)["id"] == "yt:" + VID


def test_music_metadata_verifies_artist_without_manual_review(monkeypatch):
    _mock(monkeypatch, [{
        "id": VID, "title": "Winter Signals - Glitter",
        "channel": "Winter Signals - Topic", "duration": 182,
    }])
    provider = YoutubeMatchProvider()
    candidates = provider.search_candidates(TRACK, 20)
    assert candidates[0].get("review_only") is None
    assert rank_matches(TRACK, candidates)["status"] == "auto"


def test_wrong_music_search_song_not_a_candidate(monkeypatch):
    _mock(monkeypatch, [{
        "id": VID, "title": "Completely Different Song",
        "channel": "Unrelated Channel", "duration": 182,
    }])
    provider = YoutubeMatchProvider()
    assert provider.search_candidates(TRACK, 20) == []


def test_music_discovery_duration_mismatch_not_auto_selected(monkeypatch):
    _mock(monkeypatch, [{
        "id": VID, "title": "Glitter", "channel": "Unknown Channel",
        "duration": 298,
    }])
    assert YoutubeMatchProvider().search_candidates(TRACK, 20) == []


def test_video_detail_can_recover_missing_flat_artist(monkeypatch):
    requested = _mock(monkeypatch, [], {
        VID: {"id": VID, "title": "Glitter", "track": "Glitter",
              "artist": "Winter Signals", "channel": "Other Channel", "duration": 182}
    }, youtube=[{"id": VID, "title": "Glitter", "channel": "Other Channel"}])
    provider = YoutubeMatchProvider()
    candidates = provider.search_candidates(TRACK, 20)
    assert candidates[0]["artist"] == "Winter Signals"
    assert provider.last_search_diagnostics["detail_checks"] >= 1
    assert any(q.endswith(VID) for q in requested)


def test_missing_artist_metadata_is_not_fabricated_from_standard_youtube(monkeypatch):
    _mock(monkeypatch, [], youtube=[
        {"id": VID, "title": "Glitter", "channel": "Other Channel", "duration": 182}])
    assert YoutubeMatchProvider().search_candidates(TRACK, 20) == []
