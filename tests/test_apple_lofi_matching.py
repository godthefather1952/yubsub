"""Regression coverage for independent-musician YouTube recording searches."""
from music_matcher import rank_matches
from spotify_online_provider import YoutubeMatchProvider, _youtube_candidate


def test_independent_artist_title_credit_can_identify_song():
    row = {"id": "AbCdEfGhI12", "title": "Glitter - Winter Signals",
           "channel": "LoFi Curators", "duration": 182}
    result = _youtube_candidate(row, "Winter Signals")
    assert result["title"] == "Glitter"
    assert result["artist"] == "Winter Signals"
    assert result["duration_ms"] == 182000


def test_unrelated_curator_without_track_credit_is_not_trusted():
    row = {"id": "AbCdEfGhI12", "title": "Holiday Relaxing Mix",
           "channel": "LoFi Curators", "duration": 182}
    assert _youtube_candidate(row, "Winter Signals") is None


def test_wrong_version_still_rejected():
    result = rank_matches(
        {"title": "Glitter", "artist": "Winter Signals", "duration_ms": 182000},
        [{"id": "yt:AbCdEfGhI12", "title": "Glitter (Remix)",
          "artist": "Winter Signals", "duration_ms": 182000}])
    assert result["status"] == "rejected"


def test_alternate_search_finds_independent_track(monkeypatch):
    import spotify_online_provider as online
    import app

    attempts = []

    class FakeYoutubeDL:
        def __init__(self, options):
            self.options = options
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def extract_info(self, query, download=False):
            attempts.append(query)
            if query.endswith("official audio"):
                return {"entries": []}
            if query.endswith(" topic"):
                return {"entries": []}
            return {"entries": [{"id": "AbCdEfGhI12",
                                  "title": "Glitter - Winter Signals",
                                  "channel": "LoFi Curators", "duration": 182}]}

    monkeypatch.setattr(online.yt_dlp, "YoutubeDL", FakeYoutubeDL)
    monkeypatch.setattr(app, "yt_options", lambda **kwargs: kwargs)
    provider = YoutubeMatchProvider()
    results = provider.search_candidates(
        {"title": "Glitter", "artist": "Winter Signals"}, 15)
    assert len(results) == 1
    assert results[0]["artist"] == "Winter Signals"
    assert len(attempts) == 3
    assert provider.last_search_diagnostics == {
        "queries": 3, "raw_results": 1, "verified_candidates": 1, "errors": 0,
        "detail_checks": 0}


def test_search_failure_does_not_prevent_fallback(monkeypatch):
    import spotify_online_provider as online
    import app

    class FakeYoutubeDL:
        def __init__(self, options):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def extract_info(self, query, download=False):
            if query.endswith("official audio"):
                raise RuntimeError("Temporary search failure")
            return {"entries": [{"id": "AbCdEfGhI12", "title": "Winter Signals - Glitter",
                                 "channel": "Independent Upload", "duration": 182}]}

    monkeypatch.setattr(online.yt_dlp, "YoutubeDL", FakeYoutubeDL)
    monkeypatch.setattr(app, "yt_options", lambda **kwargs: kwargs)
    provider = YoutubeMatchProvider()
    assert len(provider.search_candidates(
        {"title": "Glitter", "artist": "Winter Signals"}, 15)) == 1
    assert provider.last_search_diagnostics["errors"] == 1


def test_flat_search_missing_artist_uses_bounded_video_metadata(monkeypatch):
    import spotify_online_provider as online
    import app

    detail_urls = []
    class FakeYoutubeDL:
        def __init__(self, options):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def extract_info(self, query, download=False):
            if query.startswith("ytsearch"):
                return {"entries": [{"id": "AbCdEfGhI12", "title": "Glitter",
                                     "channel": "Mixed Chill Channel"}]}
            detail_urls.append(query)
            return {"id": "AbCdEfGhI12", "title": "Glitter",
                    "artist": "Winter Signals", "track": "Glitter",
                    "duration": 182, "channel": "Mixed Chill Channel"}

    monkeypatch.setattr(online.yt_dlp, "YoutubeDL", FakeYoutubeDL)
    monkeypatch.setattr(app, "yt_options", lambda **kwargs: kwargs)
    provider = YoutubeMatchProvider()
    results = provider.search_candidates({"title": "Glitter", "artist": "Winter Signals"}, 15)
    assert [row["id"] for row in results] == ["yt:AbCdEfGhI12"]
    assert detail_urls == ["https://www.youtube.com/watch?v=AbCdEfGhI12"]
    assert provider.last_search_diagnostics["detail_checks"] == 1


def test_detailed_search_without_artist_evidence_still_fails_closed(monkeypatch):
    import spotify_online_provider as online
    import app

    class FakeYoutubeDL:
        def __init__(self, options): pass
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def extract_info(self, query, download=False):
            if query.startswith("ytsearch"):
                return {"entries": [{"id": "AbCdEfGhI12",
                                     "title": "Winter Playlist", "channel": "Other Channel"}]}
            return {"id": "AbCdEfGhI12", "title": "Winter Playlist",
                    "channel": "Other Channel", "duration": 182}

    monkeypatch.setattr(online.yt_dlp, "YoutubeDL", FakeYoutubeDL)
    monkeypatch.setattr(app, "yt_options", lambda **kwargs: kwargs)
    provider = YoutubeMatchProvider()
    assert provider.search_candidates({"title": "Glitter", "artist": "Winter Signals"}, 15) == []
