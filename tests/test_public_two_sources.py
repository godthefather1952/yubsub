"""Only YouTube and Spotify may be exposed in the public product."""
from pathlib import Path
import app
import spotify_source

ROOT = Path(__file__).resolve().parents[1]

def test_api_rejects_removed_music_source():
    client = app.app.test_client()
    sources = client.get("/api/sources")
    assert sources.status_code == 200
    assert "apple_music" not in sources.json
    assert sources.json["youtube"] is True
    assert client.post("/api/jobs", json={
        "source": "apple_music", "mode": "playlist",
        "url": "https://music.apple.com/us/playlist/example/pl.example"}).status_code == 400
    assert client.post("/api/apple-music/preview", json={
        "url": "https://music.apple.com/us/song/song/1234567890"}).status_code == 404

def test_web_and_desktop_no_apple_music_controls():
    ui = (ROOT / "index.html").read_text()
    assert ui == (ROOT / "static/index.html").read_text()
    for marker in ("apple_music", "Apple Music", "music.apple.com", "/api/apple-music/preview"):
        assert marker not in ui
    assert 'value="spotify"' in ui
    assert 'value="youtube"' in ui
    assert "v0.10.0" in ui

def test_spotify_auto_approval_and_formats():
    class Provider:
        def search_candidates(self, track, maximum):
            return [{"id": "yt:AbCdEfGhI12", "title": track["title"],
                     "artist": track["artist"], "duration_ms": track["duration_ms"]}]
    match = spotify_source.match_track(Provider(), {
        "title": "Known Song", "artist": "Known Artist", "duration_ms": 120000})
    assert match["status"] == "auto"
    assert spotify_source.select_match(match)["id"] == "yt:AbCdEfGhI12"
    assert {"mp3", "flac", "wav"}.issubset(app.AUDIO_FORMATS)

def test_platform_versions():
    assert [(ROOT / d / "VERSION").read_text().strip()
            for d in ("mac-app", "windows-app", "chromeos-app")] == ["0.10.0"] * 3
    assert "v0.10.0" in (ROOT / "mac_app.py").read_text()
    assert "v0.10.0" in (ROOT / "chromeos_app.py").read_text()
