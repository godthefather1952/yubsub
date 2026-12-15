"""Spotify metadata and cover-art regression tests — no external HTTP calls."""
import wave
from pathlib import Path

import pytest
from mutagen.id3 import ID3

import music_metadata as mm
import spotify_online_provider as online
import spotify_source as spotify


SPOTIFY_TAGS = {
    "title": "Neon Example", "artist": "Original Artist",
    "album": "Real Spotify Album", "release_date": "2023-06-16",
    "track_number": 2, "metadata_source": "spotify-embed",
    "thumbnail": "https://i.scdn.co/image/verified-cover",
}


@pytest.fixture
def spotify_image(monkeypatch):
    payload = b"\xff\xd8\xff" + b"spotify_art_fixture"
    calls = []
    def only_cover(url, purpose, limit):
        calls.append((url, purpose))
        assert purpose == "spotify"
        assert url == SPOTIFY_TAGS["thumbnail"]
        return payload
    monkeypatch.setattr(mm, "_fetch", only_cover)
    monkeypatch.setattr(mm, "_musicbrainz_match", lambda *_: (_ for _ in ()).throw(
        AssertionError("Spotify album must never be replaced by a MusicBrainz release")))
    monkeypatch.setattr(mm, "_youtube_art", lambda *_: (_ for _ in ()).throw(
        AssertionError("YouTube art must not overwrite available Spotify art")))
    return payload, calls


def test_spotify_cover_host_is_explicitly_allowlisted():
    assert mm._permitted("https://i.scdn.co/image/cover123", "spotify")
    assert mm._permitted("https://image-cdn.spotifycdn.com/cover.jpg", "spotify")
    assert mm._permitted("https://image-cdn-fa.spotifycdn.com/image/cover.jpg", "spotify")
    for url in ("http://i.scdn.co/image/cover",
                "https://i.scdn.co.evil.example/private",
                "https://127.0.0.1/private",
                "https://example.com/cover"):
        assert not mm._permitted(url, "spotify")


def test_spotify_mp3_has_exact_album_artist_year_track_and_cover(tmp_path, spotify_image):
    mp3 = tmp_path / "spotify.mp3"
    mp3.write_bytes(b"\x00" * 64)
    result = mm.tag_mp3(mp3, SPOTIFY_TAGS, SPOTIFY_TAGS)
    tags = ID3(mp3)
    assert str(tags["TIT2"]) == SPOTIFY_TAGS["title"]
    assert str(tags["TPE1"]) == SPOTIFY_TAGS["artist"]
    assert str(tags["TALB"]) == SPOTIFY_TAGS["album"]
    assert str(tags["TDRC"]) == "2023"
    assert str(tags["TRCK"]) == "2"
    assert tags.getall("APIC")[0].data == spotify_image[0]
    assert result["art_source"] == "spotify"
    assert spotify_image[1][0][1] == "spotify"


def test_spotify_flac_tags_and_cover(monkeypatch, spotify_image):
    import mutagen.flac
    class FakeFLAC(dict):
        def __init__(self):
            super().__init__()
            self.pictures = []
        def clear_pictures(self):
            self.pictures.clear()
        def add_picture(self, picture):
            self.pictures.append(picture)
        def save(self):
            pass
    media = FakeFLAC()
    monkeypatch.setattr(mutagen.flac, "FLAC", lambda *_: media)
    result = mm.tag_flac("unused.flac", SPOTIFY_TAGS, SPOTIFY_TAGS)
    assert media["title"] == ["Neon Example"]
    assert media["album"] == ["Real Spotify Album"]
    assert media["date"] == ["2023"]
    assert media["tracknumber"] == ["2"]
    assert media.pictures[0].data == spotify_image[0]
    assert result["art_source"] == "spotify"


def test_spotify_wav_embeds_cover_and_album(tmp_path, spotify_image):
    path = tmp_path / "spotify.wav"
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(8000)
        writer.writeframes(b"\x00\x00" * 1000)
    result = mm.tag_wav(path, SPOTIFY_TAGS, SPOTIFY_TAGS)
    from mutagen.wave import WAVE
    tags = WAVE(path).tags
    assert str(tags["TALB"]) == "Real Spotify Album"
    assert str(tags["TPE1"]) == "Original Artist"
    assert tags.getall("APIC")[0].data == spotify_image[0]
    assert result["art_source"] == "spotify"


def test_embed_parser_uses_individual_track_album_and_cover():
    track_url = "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
    entity = {
        "name": "Neon Example", "artists": [{"name": "Original Artist"}],
        "albumOfTrack": {
            "name": "Real Spotify Album",
            "coverArt": {"sources": [{"url": "https://i.scdn.co/image/verified-cover"}]},
        }, "duration": 211000, "trackNumber": 2, "releaseDate": "2023-06-16"
    }
    parsed = online.parse_entity(entity, track_url, "single", 1)["tracks"][0]
    normalized = spotify.normalize_preview({"title": "Neon Example",
        "tracks":[parsed]}, track_url, "single", 1)["tracks"][0]
    assert normalized["album"] == "Real Spotify Album"
    assert normalized["thumbnail"] == SPOTIFY_TAGS["thumbnail"]
    assert normalized["track_number"] == 2
    assert normalized["release_date"] == "2023-06-16"


def test_spotify_match_auto_selects_ambiguous_compatible_candidates():
    class Provider:
        def search_candidates(self, track, maximum):
            return [
                {"id": "yt:abcdefghijk", "title": "Neon Example",
                 "artist": "Original Artist", "duration_ms":211000},
                {"id": "yt:abcdefghijl", "title": "Neon Example",
                 "artist": "Original Artist", "duration_ms":211000},
            ]
    track = {"title":"Neon Example","artist":"Original Artist","duration_ms":211000}
    ranked = spotify.match_track(Provider(), track)
    assert ranked["status"] == "auto"
    assert spotify.select_match(ranked)["id"] in ("yt:abcdefghijk", "yt:abcdefghijl")


def test_no_prompt_in_spotify_desktop_ui():
    root=Path(__file__).resolve().parents[1]
    body=(root/"static/index.html").read_text()
    assert "Choose the correct recording from the options below" not in body
    assert "REVIEW REQUIRED" not in body
    assert "Skip unless I choose a recording" not in body
    assert "include_matches:false" in body
    assert "metadata:jobSource===\"spotify\"||el(\"metadata\").checked" in body
    assert body == (root/"index.html").read_text()



def test_spotify_job_always_forwards_album_and_art_without_user_choice(monkeypatch, tmp_path):
    import threading
    import app as backend

    class OwnedSource:
        def metadata(self, url, maximum):
            return {"title": "Neon Example",
                    "tracks": [{**SPOTIFY_TAGS,
                                "url": "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT",
                                "duration_ms": 211000}]}
        def search_candidates(self, track, maximum):
            # Identical recordings yield a score tie: do not ask the user.
            return [
                {"id": "yt:abcdefghijk", "title": "Neon Example",
                 "artist": "Original Artist", "duration_ms": 211000},
                {"id": "yt:abcdefghijl", "title": "Neon Example",
                 "artist": "Original Artist", "duration_ms": 211000},
            ]
        def fetch_candidate(self, chosen, destination, stopped):
            Path(destination).write_bytes(b"AUDIO SOURCE")

    received = []
    monkeypatch.setattr(spotify.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    monkeypatch.setattr(spotify, "transcode",
        lambda src, dest, fmt, bitrate: Path(dest).write_bytes(b"AUDIO OUTPUT"))
    monkeypatch.setattr(backend, "tag_audio",
        lambda path, fmt, entry, detail: received.append(dict(detail)) or {"art_source": "spotify"})
    folder = tmp_path / "job"
    folder.mkdir()
    job = {"directory": str(folder), "url":
           "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT",
           "mode": "single", "format": "mp3", "quality": "192", "metadata": True,
           "stop": threading.Event(), "status": "queued", "total": 0,
           "done": 0, "failed": [], "tagged": [], "current": "",
           "succeeded": 0, "track_percent": 0, "archive": None, "error": None}
    spotify.run_spotify_job(job, provider_factory=OwnedSource)
    assert job["status"] == "complete", job.get("error")
    assert received[0]["title"] == "Neon Example"
    assert received[0]["artist"] == "Original Artist"
    assert received[0]["album"] == "Real Spotify Album"
    assert received[0]["thumbnail"] == SPOTIFY_TAGS["thumbnail"]
    assert received[0]["release_date"] == "2023-06-16"
    assert received[0]["metadata_source"] == "spotify-embed"



def test_spotify_playlist_progress_shows_song_title_without_match_score(monkeypatch, tmp_path):
    """Matching confidence is internal; users see only the current song title."""
    import threading
    import app as backend

    songs = [
        ("4cOdK2wGLETKBW3PvgPWqT", "First Song", "Artist One"),
        ("0VjIjW4GlUZAMYd2vXMi3b", "Second Song", "Artist Two"),
    ]

    class FakeSource:
        def metadata(self, url, maximum):
            return {"title": "Test Spotify playlist", "tracks": [
                {"url": "https://open.spotify.com/track/" + ident,
                 "title": title, "artist": artist, "album": "An Album",
                 "thumbnail": "", "metadata_source": "spotify-embed"}
                for ident, title, artist in songs
            ]}

        def fetch_candidate(self, candidate_id, destination, stopped):
            Path(destination).write_bytes(b"test audio source")

    monkeypatch.setattr(spotify.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    monkeypatch.setattr(spotify, "match_track", lambda provider, track: {
        "status": "auto",
        "best": {"id": "yt:abcdefghijk", "score": 98},
        "confidence": 98, "candidates": [],
    })
    monkeypatch.setattr(spotify, "transcode", lambda source, target, fmt, bitrate:
                        Path(target).write_bytes(b"test converted audio"))

    events = []
    actual_update = backend.update

    def capture_update(job, **changes):
        if "current" in changes:
            events.append(changes["current"])
        return actual_update(job, **changes)

    monkeypatch.setattr(backend, "update", capture_update)

    folder = tmp_path / "playlist"
    folder.mkdir()
    job = {"directory": str(folder),
           "url": "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M",
           "mode": "playlist", "format": "mp3", "quality": "192",
           "metadata": False, "stop": threading.Event(), "status": "queued",
           "total": 0, "done": 0, "failed": [], "tagged": [], "current": "",
           "succeeded": 0, "track_percent": 0, "archive": None, "error": None}
    spotify.run_spotify_job(job, provider_factory=FakeSource)
    assert job["status"] == "complete", job.get("error")
    assert "First Song" in events and "Second Song" in events
    assert not any(value.startswith("Matched ") or "(98/100)" in value
                   for value in events)
    assert job["succeeded"] == 2


def test_spotify_download_button_does_not_say_matching():
    root = Path(__file__).resolve().parents[1]
    html = (root / "static/index.html").read_text(encoding="utf-8")
    assert '(jobSource==="spotify"||jobSource==="soundcloud")?"DOWNLOADING…"' in html
    assert 'MATCHING & DOWNLOADING…' not in html
    assert html == (root / "index.html").read_text(encoding="utf-8")
