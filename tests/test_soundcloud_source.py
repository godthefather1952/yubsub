"""Offline SoundCloud source and metadata regression checks."""
import shutil
import subprocess
import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1
from mutagen.flac import FLAC
from mutagen.wave import WAVE
import app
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

def test_soundcloud_api(monkeypatch):
    class NoRunThread:
        def __init__(self, *args, **kwargs): pass
        def start(self): pass
    monkeypatch.setattr(app.threading, "Thread", NoRunThread)
    client = app.app.test_client()
    assert client.get("/api/sources").json["soundcloud"] is True
    assert client.post("/api/jobs", json={"source": "soundcloud", "mode": "single",
                                        "url": "https://evil.test/artist/song"}).status_code == 400
    result = client.post("/api/jobs", json={"source": "soundcloud", "mode": "playlist",
                                          "url": "https://soundcloud.com/artist/sets/playlist"})
    assert result.status_code == 202
    job = app.JOBS.pop(result.json["id"])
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
