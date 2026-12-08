"""Offline Apple Music metadata adapter and Spotify-matcher reuse tests."""
import json
import threading
import wave
import zipfile
from pathlib import Path

import pytest

import app
import apple_music_source as apple
import music_metadata as mm
import spotify_source as spotify

ALBUM = "https://music.apple.com/us/album/lover/1468058165"
SONG = ALBUM + "?i=1468058169"
PLAYLIST = "https://music.apple.com/us/playlist/todays-hits/pl.f4d106fed2bd41149aaacabb233eb5eb"
HYPHENATED_PLAYLIST = "https://music.apple.com/de/playlist/christmas-lofi-beats-xmas-winter-holidays-a-lofi-christmas/pl.u-GgA5YbBto9xylxj"


def _itunes(track_id, title="First Song", artist="Artist One", album="Test Album"):
    return {"wrapperType": "track", "kind": "song", "trackId": int(track_id),
            "trackName": title, "artistName": artist,
            "collectionName": album, "trackTimeMillis": 201000,
            "artworkUrl100": "https://is1-ssl.mzstatic.com/image/100x100bb.jpg"}


def _page(items):
    data = [{"data": {"seoData": {"schemaContent": {"name": "Public Mix"}},
                      "sections": [{"items": [{"title": "An ad"}]},
                                   {"items": items}]}}]
    return '<script type="application/json" id="serialized-server-data">' + json.dumps(data) + '</script>'


def test_apple_music_url_classification_and_security():
    assert apple.apple_music_url(SONG) == (SONG, "single")
    assert apple.apple_music_url(ALBUM) == (ALBUM, "album")
    assert apple.apple_music_url(PLAYLIST) == (PLAYLIST, "playlist")
    assert apple.apple_music_url(HYPHENATED_PLAYLIST) == (HYPHENATED_PLAYLIST, "playlist")
    assert apple.apple_music_url("https://music.apple.com/GB/song/example/1234567890") == (
        "https://music.apple.com/gb/song/example/1234567890", "single")
    for bad in (
        "http://music.apple.com/us/album/lover/1468058165",
        "https://music.apple.com.evil.test/us/album/lover/1468058165",
        "https://music.apple.com:88/us/album/lover/1468058165",
        "https://user:pass@music.apple.com/us/album/lover/1468058165",
        "https://music.apple.com/us/artist/someone/1468058165",
        "https://music.apple.com/us/album/lover/1468058165?i=invalid",
    ):
        assert apple.apple_music_url(bad) is None


def test_public_playlist_reads_titles_artists_albums_and_order():
    items = [
        {"id": "track-lockup-1234567890", "title": "First Song", "artistName": "Artist One",
         "duration": "3:11", "tertiaryLinks": [{"title": "First Album"}]},
        {"id": "track-lockup-1234567891", "title": "Second Song",
         "artistName": "Simon & Garfunkel", "duration": 200000,
         "tertiaryLinks": [{"title": "Second Album"}]},
        {"title": "Recommendation", "type": "playlist", "artistName": "A Curator"},
        {"id": "track-lockup-1234567890", "title": "First Song",
         "artistName": "Artist One", "duration": "3:11"},
    ]
    output = apple._parse_playlist_page(_page(items), PLAYLIST, 50)
    assert output["title"] == "Public Mix"
    assert [x["title"] for x in output["tracks"]] == [
        "First Song", "Second Song", "First Song"]
    assert [x["artist"] for x in output["tracks"]] == [
        "Artist One", "Simon & Garfunkel", "Artist One"]
    assert output["tracks"][0]["album"] == "First Album"
    assert output["tracks"][0]["duration_ms"] == 191000
    assert output["tracks"][1]["duration_ms"] == 200000
    assert len(apple._parse_playlist_page(_page(items), PLAYLIST, 2)["tracks"]) == 2


def test_nested_live_apple_playlist_shape_and_artwork_template():
    """Apple web page data is nested in data lists, unlike earlier fixtures."""
    album_art = (
        "https://is1-ssl.mzstatic.com/image/thumb/Music221/v4/aa/sample.jpg/"
        "{w}x{h}bb.{f}")
    data = [{"data": [{"intent": {"$kind": "PlaylistDetailPageIntent"},
                       "data": {"sections": [
                           {"items": [{"id": "playlist-detail-header", "title": "Fresh Mix"}]},
                           {"items": [{
                               "id": "track-lockup - pl.f4d106fed2bd41149aaacabb233eb5eb - 6796864754",
                               "title": "BbY WOW",
                               "subtitleLinks": [{"title": "KAROL G"},
                                                 {"title": "Judeline"},
                                                 {"title": "rusowsky"}],
                               "duration": 225835,
                               "tertiaryLinks": [{"title": "Sample Album"}],
                               "artwork": {"dictionary": {"url": album_art}},
                               "contentDescriptor": {
                                   "kind": "song",
                                   "identifiers": {"storeAdamID": "6796864754"}},
                           }]}]}}]}]
    html = ('<script type="application/json" id="serialized-server-data">'
            + json.dumps(data) + '</script>')
    result = apple._parse_playlist_page(html, PLAYLIST, 50)
    assert result["title"] == "Fresh Mix"
    assert len(result["tracks"]) == 1
    track = result["tracks"][0]
    assert track["title"] == "BbY WOW"
    assert track["artist"] == "KAROL G, Judeline, rusowsky"
    assert track["album"] == "Sample Album"
    assert track["duration_ms"] == 225835
    assert track["url"].endswith("/6796864754")
    assert track["thumbnail"].endswith("/600x600bb.jpg")


def test_private_or_invalid_apple_playlist_fails_cleanly():
    with pytest.raises(ValueError, match="public tracklist"):
        apple._parse_playlist_page("<html>no metadata</html>", PLAYLIST, 10)
    with pytest.raises(ValueError, match="private"):
        apple._parse_playlist_page(_page([]), PLAYLIST, 10)


def test_itunes_song_and_album_lookup_without_credentials(monkeypatch):
    received = []
    def fetch(url, host, limit):
        received.append((url, host))
        if "id=1468058169" in url:
            return json.dumps({"results": [_itunes("1468058169")]}).encode()
        return json.dumps({"results": [
            {"wrapperType": "collection", "collectionId": 1468058165,
             "collectionName": "Test Album"},
            _itunes("1468058169"), _itunes("1468058170", "Second Song"),
        ]}).encode()
    monkeypatch.setattr(apple, "_request", fetch)
    provider = apple.AppleMusicProvider()
    song = provider.metadata(SONG, 10)
    album = provider.metadata(ALBUM, 10)
    assert [x["title"] for x in song["tracks"]] == ["First Song"]
    assert [x["title"] for x in album["tracks"]] == ["First Song", "Second Song"]
    assert song["tracks"][0]["metadata_source"] == "apple-public"
    assert album["title"] == "Test Album"
    assert all(host == "itunes.apple.com" for _, host in received)


def test_itunes_enrichment_is_cached_and_requires_exact_artist(monkeypatch):
    received = []
    def fetch(url, host, limit):
        received.append(url)
        return json.dumps({"results": [_itunes("1468058169")]}).encode()
    monkeypatch.setattr(apple, "_request", fetch)
    provider = apple.AppleMusicProvider()
    item = {"url": "https://music.apple.com/us/song/1468058169",
            "title": "First Song", "artist": "Artist One",
            "album": "", "thumbnail": ""}
    one = provider.resolve_track(item)
    two = provider.resolve_track(item)
    assert one["album"] == "Test Album"
    assert one["thumbnail"].startswith("https://is1-ssl.mzstatic.com/")
    assert two == one and len(received) == 1
    wrong_artist = {**item, "artist": "Different Performer"}
    assert provider.resolve_track(wrong_artist)["album"] == ""


def test_verified_apple_art_tags_existing_wav_without_youtube_thumbnail(tmp_path, monkeypatch):
    content = b"\xff\xd8\xff" + b"apple-image"
    monkeypatch.setattr(mm, "_fetch",
                        lambda url, purpose, limit: content if purpose == "apple" else None)
    monkeypatch.setattr(mm, "_musicbrainz_match", lambda *_: None)
    path = tmp_path / "audio.wav"
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(bytes(2000))
    details = {**_itunes("1468058169"), "title": "First Song",
               "artist": "Artist One", "album": "Test Album",
               "thumbnail": "https://is1-ssl.mzstatic.com/image/a.jpg",
               "metadata_source": "apple-public"}
    tagged = mm.tag_audio(path, "wav", details, details)
    assert tagged["art_source"] == "apple"
    assert tagged["art_embedded"] is True
    assert mm.verify_embedded_art(path, "wav") == (True, "")
    assert mm._permitted("https://is1-ssl.mzstatic.com/image/a.jpg", "apple")
    assert not mm._permitted("https://is1-ssl.mzstatic.com.evil.invalid/a", "apple")


def test_apple_album_mode_not_reset_by_source_switch():
    """Album mode must survive Apple source selection on the hidden mode panel."""
    from pathlib import Path
    ui = (Path(__file__).resolve().parents[1] / "static/index.html").read_text()
    assert 'if(!catalog && selectedMode()==="album") modeRadios[0].checked=true;' in ui
    assert 'name="source" value="apple_music"' in ui
    assert 'const target=(kind==="track"||kind==="song"||(apple&&kind==="album"&&u.searchParams.has("i")))?"single":kind;' in ui


def test_v070_desktop_versions_and_stable_ui_label():
    """All platforms must publish a new tag; never overwrite stable v0.6.2."""
    root = Path(__file__).resolve().parents[1]
    for version_file in ("windows-app/VERSION", "mac-app/VERSION",
                         "chromeos-app/VERSION"):
        assert (root / version_file).read_text().strip() == "0.7.0"
    html = (root / "static/index.html").read_text()
    assert 'content="v0.7.0"' in html
    assert '>v0.7.0</span>' in html
    assert 'v0.6.2 BETA' not in html
    assert html == (root / "index.html").read_text()


def test_apple_music_preview_api_and_invalid_job():
    client = app.app.test_client()
    assert client.get("/api/sources").json["apple_music"] is True
    assert client.post("/api/apple-music/preview", json={"url": "https://other.example/"}).status_code == 400
    assert client.post("/api/jobs", json={
        "source": "apple_music", "mode": "playlist", "url": SONG}).status_code == 400


def test_apple_playlist_reuses_matching_and_zip_worker(tmp_path, monkeypatch):
    """No Apple streaming audio: all audio bytes in this test are generated."""
    class FakeProvider:
        def metadata(self, url, maximum):
            return {"title": "Test Apple Mix", "tracks": [
                {"url": "https://music.apple.com/us/song/1234567890",
                 "title": "Original Track", "artist": "Original Artist",
                 "album": "Recorded Album", "thumbnail": "",
                 "metadata_source": "apple-public"}]}
        def resolve_track(self, track):
            return track
        def fetch_candidate(self, candidate_id, destination, stop):
            Path(destination).write_bytes(b"GENERATED_TEST_SOURCE")
    def make_wav(source, target, fmt, bitrate):
        with wave.open(str(target), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(8000)
            audio.writeframes(bytes(2000))
    monkeypatch.setattr(spotify.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    monkeypatch.setattr(spotify, "match_track", lambda provider, track: {
        "status": "auto", "best": {
            "id": "yt:abcdefghijk", "score": 98, "artist": track["artist"]}})
    monkeypatch.setattr(spotify, "transcode", make_wav)
    monkeypatch.setattr(mm, "_musicbrainz_match", lambda *args: None)
    folder = tmp_path / "job"
    folder.mkdir()
    job = {"source": "apple_music", "mode": "playlist", "url": PLAYLIST,
           "directory": str(folder), "format": "wav", "quality": "192",
           "metadata": True, "tagged": [], "artwork": [], "status": "queued",
           "stop": threading.Event(), "total": 0, "done": 0,
           "failed": [], "current": "", "succeeded": 0,
           "track_percent": 0, "archive": None, "error": None}
    spotify.run_spotify_job(job, provider_factory=FakeProvider)
    assert job["status"] == "complete", job["error"]
    assert job["succeeded"] == 1
    assert job["artwork"][0]["title"] == "Original Track"
    with zipfile.ZipFile(job["archive"]) as archive:
        assert "001 - Original Track.wav" in archive.namelist()
