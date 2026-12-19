"""Offline SoundCloud source and metadata regression checks."""
import shutil
import subprocess
import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1
from mutagen.flac import FLAC
from mutagen.wave import WAVE
import app
import soundcloud_source as sc
from soundcloud_source import soundcloud_url, soundcloud_track_url, clear_album

def test_soundcloud_url_boundaries():
    assert soundcloud_url("https://soundcloud.com/artist/song?si=abc", "single") == "https://soundcloud.com/artist/song"
    assert soundcloud_url("https://soundcloud.com/artist/sets/playlist", "playlist")
    for url in ("http://soundcloud.com/artist/song", "https://soundcloud.com.evil.test/artist/song",
                "https://user@soundcloud.com/artist/song", "https://soundcloud.com:444/artist/song",
                "https://soundcloud.com/artist/sets", "https://soundcloud.com/discover/song",
                "https://soundcloud.com/artist/sets/playlist"):
        assert soundcloud_url(url, "single") is None
    assert soundcloud_track_url({"id": "1234"}) == "https://api.soundcloud.com/tracks/1234"
    assert soundcloud_track_url({"url": "https://evil.test/track"}) is None

@pytest.mark.parametrize("link,mode", [
    ("https://soundcloud.com/artist/track?si=abc", "single"),
    ("https://m.soundcloud.com/artist/sets/collection?utm_source=clipboard", "playlist"),
    ("https://on.soundcloud.com/AbC123?si=abc", None),
    ("https://soundcloud.com/discover/sets/personalized-tracks::listener:123456789", "playlist"),
    ("https://m.soundcloud.com/discover/sets/personalized-tracks%3A%3Alistener%3a123456789?si=abc", "playlist"),
    ("https://soundcloud.com/discover/sets/weekly::listener", "playlist"),
    ("https://soundcloud.com/discover/sets/charts-top:all-music:de", "playlist"),
])
def test_share_input(link, mode):
    canonical, inferred = sc.soundcloud_input(link)
    assert inferred == mode
    assert "?" not in canonical


@pytest.mark.parametrize("link", [
    "https://on.soundcloud.com.evil.test/AbC123",
    "https://user@on.soundcloud.com/AbC123",
    "http://on.soundcloud.com/AbC123",
    "https://on.soundcloud.com:444/AbC123",
    "https://on.soundcloud.com/AbC123/extra",
    "https://soundcloud.com/artist/sets/private/s-secret",
    "https://soundcloud.com/discover/sets",
    "https://soundcloud.com/discover/sets/related::listener:123/s-secret",
    "https://soundcloud.com/discover/sets/related%2Flistener",
    "https://soundcloud.com/artist/sets/unrecognized:slug",
    "https://soundcloud.com.evil.test/discover/sets/weekly::listener",
])
def test_share_input_rejects_unsafe_or_unsupported_urls(link):
    assert sc.soundcloud_input(link) is None


def test_discover_encoded_share_target(monkeypatch):
    monkeypatch.setattr(sc, "_short_redirect", lambda _: "https://soundcloud.com/discover/sets/personalized-tracks%3A%3Alistener%3A123456789")
    assert sc.resolve_soundcloud_input("https://on.soundcloud.com/AbC123") == (
        "https://soundcloud.com/discover/sets/personalized-tracks::listener:123456789", "playlist")


@pytest.mark.parametrize("destination,mode", [
    ("https://soundcloud.com/artist/track?si=abc", "single"),
    ("https://m.soundcloud.com/artist/sets/collection?si=abc", "playlist"),
    ("https://soundcloud.com/discover/sets/personalized-tracks::listener:123456789", "playlist"),
])
def test_resolve_share_link(monkeypatch, destination, mode):
    requests = []
    def redirect(url):
        requests.append(url)
        return destination
    monkeypatch.setattr(sc, "_short_redirect", redirect)
    result, inferred = sc.resolve_soundcloud_input("https://on.soundcloud.com/AbC123?si=abc")
    assert inferred == mode
    assert result == "https://soundcloud.com" + sc.urlsplit(destination).path
    assert requests == ["https://on.soundcloud.com/AbC123"]


@pytest.mark.parametrize("destination", [
    "http://127.0.0.1/admin",
    "https://example.com/whatever",
    "https://on.soundcloud.com.evil.test/AbC123",
    "https://soundcloud.com/artist/sets/private/s-secret",
    "https://on.soundcloud.com/AbC123",
    None,
])
def test_share_redirect_rejects_unsafe_destination_or_loop(monkeypatch, destination):
    requests = []
    def redirect(url):
        requests.append(url)
        return destination
    monkeypatch.setattr(sc, "_short_redirect", redirect)
    with pytest.raises(ValueError, match="Could not open"):
        sc.resolve_soundcloud_input("https://on.soundcloud.com/AbC123")
    assert requests == ["https://on.soundcloud.com/AbC123"]


@pytest.mark.parametrize("playlist_url", [
    "https://soundcloud.com/artist/sets/collection",
    "https://soundcloud.com/discover/sets/personalized-tracks::listener:123456789",
])
def test_short_share_resolves_in_worker(monkeypatch, playlist_url):
    requests = []
    def redirect(url):
        requests.append(url)
        return playlist_url
    class EmptyPlaylist:
        def __init__(self, options):
            assert options["extract_flat"] == "in_playlist"
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def extract_info(self, url, download=False):
            assert url == playlist_url
            return {"entries": []}
    monkeypatch.setattr(sc, "_short_redirect", redirect)
    monkeypatch.setattr(app.shutil, "which", lambda name: name)
    monkeypatch.setattr(app.yt_dlp, "YoutubeDL", EmptyPlaylist)
    class NoRunThread:
        def __init__(self, *args, **kwargs): pass
        def start(self): pass
    monkeypatch.setattr(app.threading, "Thread", NoRunThread)
    client = app.app.test_client()
    response = client.post("/api/jobs", json={
        "source": "soundcloud", "mode": "single", "url": "https://on.soundcloud.com/AbC123"})
    assert response.status_code == 202
    assert requests == []  # no network in API request
    job = app.JOBS.pop(response.json["id"])
    try:
        app.run_job(job)
        assert job["mode"] == "playlist"
        assert job["url"] == playlist_url
        assert requests == ["https://on.soundcloud.com/AbC123"]
        assert "Playlist is empty" in job["error"]
    finally:
        shutil.rmtree(job["directory"], ignore_errors=True)


@pytest.mark.parametrize("playlist_url,canonical", [
    ("https://soundcloud.com/artist/sets/playlist", "https://soundcloud.com/artist/sets/playlist"),
    ("https://soundcloud.com/discover/sets/personalized-tracks::listener:123456789",
     "https://soundcloud.com/discover/sets/personalized-tracks::listener:123456789"),
    ("https://soundcloud.com/discover/sets/personalized-tracks%3A%3Alistener%3A123456789",
     "https://soundcloud.com/discover/sets/personalized-tracks::listener:123456789"),
])
def test_soundcloud_api(monkeypatch, playlist_url, canonical):
    class NoRunThread:
        def __init__(self, *args, **kwargs): pass
        def start(self): pass
    monkeypatch.setattr(app.threading, "Thread", NoRunThread)
    client = app.app.test_client()
    assert client.get("/api/sources").json["soundcloud"] is True
    assert client.post("/api/jobs", json={"source": "soundcloud", "mode": "single",
                                        "url": "https://evil.test/artist/song"}).status_code == 400
    result = client.post("/api/jobs", json={"source": "soundcloud", "mode": "single",
                                          "url": playlist_url})
    assert result.status_code == 202
    job = app.JOBS.pop(result.json["id"])
    try:
        assert job["mode"] == "playlist"
        assert job["url"] == canonical
    finally:
        shutil.rmtree(job["directory"])

@pytest.mark.parametrize("fmt", ["mp3", "flac", "wav"])
def test_album_removal_preserves_other_tags(tmp_path, fmt):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg required")
    path = tmp_path / ("track." + fmt)
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.2",
                    "-metadata", "album=Playlist Name", "-metadata", "title=Track",
                    "-metadata", "artist=Artist", str(path)], check=True)
    if fmt == "wav":
        wav = WAVE(path)
        if wav.tags is None:
            wav.add_tags()
        for frame, value in [(TALB, "Playlist Name"), (TIT2, "Track"), (TPE1, "Artist")]:
            wav.tags.add(frame(encoding=3, text=[value]))
        wav.save()
    clear_album(path, fmt)
    if fmt == "flac":
        tags = FLAC(path)
        assert "album" not in tags
        assert tags["title"] == ["Track"]
        assert tags["artist"] == ["Artist"]
    else:
        tags = ID3(path) if fmt == "mp3" else WAVE(path).tags
        assert not tags.getall("TALB")
        assert str(tags["TIT2"]) == "Track"
        assert str(tags["TPE1"]) == "Artist"
    if fmt == "wav":
        assert b"IPRD" not in path.read_bytes()
