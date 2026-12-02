"""YUBSUB 0.6.2 Spotify album-art and background-process regressions.

All Spotify and music catalog calls are mocked: tests are deterministic/offline.
"""
import json
import subprocess

from mutagen.id3 import APIC, ID3

import music_metadata as mm
import spotify_online_provider as online
from windowless_subprocess import background_audio_process_options


FIRST = "4cOdK2wGLETKBW3PvgPWqT"
SECOND = "0VjIjW4GlUZAMYd2vXMi3b"
PLAYLIST = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"
PLAYLIST_COVER = "https://i.scdn.co/image/playlist-pic"


def _embed(entity):
    data = {"props": {"pageProps": {"state": {"data": {"entity": entity}}}}}
    return ("<script id=\"__NEXT_DATA__\" type=\"application/json\">"
            + json.dumps(data) + "</script>").encode()


def _playlist():
    return {"name": "Mixed Albums",
            "coverArt": {"sources": [{"url": PLAYLIST_COVER}]},
            "trackList": [
                {"uri": "spotify:track:" + FIRST, "title": "Song A",
                 "subtitle": "Artist A", "coverArt": {
                     "sources": [{"url": PLAYLIST_COVER}]}},
                {"uri": "spotify:track:" + SECOND, "title": "Song B",
                 "subtitle": "Artist B"},
                {"uri": "spotify:track:" + FIRST, "title": "Song A",
                 "subtitle": "Artist A"},
            ]}


def test_playlist_art_never_survives_a_copied_row_image():
    rows = online.parse_entity(_playlist(), PLAYLIST, "playlist", 20)["tracks"]
    assert len(rows) == 3
    assert all(row["thumbnail"] != PLAYLIST_COVER for row in rows)


def test_individual_album_art_is_cached_by_spotify_track_id(monkeypatch):
    calls = []
    track_entities = {
        FIRST: {"name": "Song A", "artists": [{"name": "Artist A"}],
                "album": {"name": "First Album",
                          "coverArt": {"sources": [
                              {"url": "https://i.scdn.co/image/album-a"}]}}},
        SECOND: {"name": "Song B", "artists": [{"name": "Artist B"}],
                 "album": {"name": "Second Album",
                           "coverArt": {"sources": [
                               {"url": "https://i.scdn.co/image/album-b"}]}}},
    }

    def fetch(url, *args, **kwargs):
        calls.append(url)
        if "/embed/playlist/" in url:
            return _embed(_playlist())
        if "/embed/track/" in url:
            return _embed(track_entities[url.rsplit("/", 1)[-1]])
        raise AssertionError("Unexpected network request " + url)

    monkeypatch.setattr(online, "_read_https", fetch)
    provider = online.YoutubeMatchProvider()
    first = [provider.resolve_track(item)
             for item in provider.metadata(PLAYLIST, 10)["tracks"]]
    second = [provider.resolve_track(item)
              for item in provider.metadata(PLAYLIST, 10)["tracks"]]

    assert [t["album"] for t in first] == [
        "First Album", "Second Album", "First Album"]
    assert [t["thumbnail"] for t in second] == [
        "https://i.scdn.co/image/album-a",
        "https://i.scdn.co/image/album-b",
        "https://i.scdn.co/image/album-a"]
    assert sum("/embed/track/" in url for url in calls) == 2


def test_missing_spotify_cover_matches_only_the_real_album(monkeypatch):
    monkeypatch.setattr(mm, "_spotify_art", lambda *_: (None, None))
    monkeypatch.setattr(mm, "_musicbrainz_match", lambda *_: {
        "title": "Song A", "artist": "Artist A", "album": "Wrong Album",
        "release_ids": ["00000000-0000-0000-0000-000000000001"],
        "release_info": [
            {"id": "00000000-0000-0000-0000-000000000001",
             "title": "Wrong Album"},
            {"id": "00000000-0000-0000-0000-000000000002",
             "title": "First Album"},
        ],
    })
    seen = []
    def cover(ids):
        seen.append(ids)
        return (("image/jpeg", b"correct-cover"), "coverartarchive")
    monkeypatch.setattr(mm, "_cover_art", cover)
    monkeypatch.setattr(mm, "_youtube_art", lambda *_:
                        (_ for _ in ()).throw(AssertionError("YouTube fallback")))
    tags = {"title": "Song A", "artist": "Artist A", "album": "First Album"}
    art, source = mm._select_art({}, {}, None, True, tags)
    assert (art, source) == (("image/jpeg", b"correct-cover"), "coverartarchive")
    assert seen == [["00000000-0000-0000-0000-000000000002"]]


def test_missing_spotify_album_match_never_uses_youtube_art(monkeypatch):
    monkeypatch.setattr(mm, "_spotify_art", lambda *_: (None, None))
    monkeypatch.setattr(mm, "_musicbrainz_match", lambda *_: {
        "title": "Song A", "artist": "Artist A", "album": "Wrong Album",
        "release_ids": ["00000000-0000-0000-0000-000000000001"],
        "release_info": [{"id": "00000000-0000-0000-0000-000000000001",
                          "title": "Wrong Album"}],
    })
    monkeypatch.setattr(mm, "_cover_art", lambda *_:
                        (_ for _ in ()).throw(AssertionError("Wrong release")))
    monkeypatch.setattr(mm, "_youtube_art", lambda *_:
                        (_ for _ in ()).throw(AssertionError("YouTube fallback")))
    assert mm._select_art({}, {}, None, True, {
        "title": "Song A", "artist": "Artist A", "album": "First Album"
    }) == (None, None)


def test_spotify_missing_art_clears_old_mp3_cover(tmp_path, monkeypatch):
    mp3 = tmp_path / "old-cover.mp3"
    mp3.write_bytes(b"\\x00" * 32)
    old = ID3()
    old.add(APIC(encoding=3, mime="image/jpeg", type=3,
                 desc="Old YouTube thumbnail", data=b"bad-cover"))
    old.save(mp3)
    monkeypatch.setattr(mm, "_spotify_art", lambda *_: (None, None))
    monkeypatch.setattr(mm, "_musicbrainz_match", lambda *_: None)
    metadata = {"title": "Song A", "artist": "Artist A", "album": "First Album",
                "metadata_source": "spotify-embed", "thumbnail": ""}
    result = mm.tag_mp3(mp3, metadata, metadata)
    assert not ID3(mp3).getall("APIC")
    assert result["art_source"] is None


def test_windows_hidden_process_options_keep_console_suppressed(monkeypatch):
    class FakeStartupInfo:
        def __init__(self):
            self.dwFlags = 0
            self.wShowWindow = -1
    monkeypatch.setattr(subprocess, "STARTUPINFO", FakeStartupInfo, raising=False)
    monkeypatch.setattr(subprocess, "STARTF_USESHOWWINDOW", 1, raising=False)
    monkeypatch.setattr(subprocess, "SW_HIDE", 0, raising=False)
    options = background_audio_process_options(is_windows=True)
    assert options["creationflags"] & 0x08000000
    assert options["startupinfo"].dwFlags & 1
    assert options["startupinfo"].wShowWindow == 0
    assert background_audio_process_options(is_windows=False) == {}
