"""Spotify album-art pipeline: trusted fallbacks and 100-track export regression.

All Spotify/MusicBrainz/YouTube responses are mocked; the 100-song test writes
real WAV containers and verifies actual ID3 artwork after exporting each one.
"""
import json
import threading
import wave
import zipfile
from pathlib import Path

import mutagen.flac
import pytest

import app as backend
import music_metadata as mm
import spotify_online_provider as online
import spotify_source as spotify


JPEG = b"\xff\xd8\xff" + b"verified-test-cover"
PLAYLIST = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"


def track_data(title="First Song", artist="Artist One", album="Album One",
               thumbnail="https://i.scdn.co/image/cover-1"):
    return {"title": title, "artist": artist, "album": album,
            "thumbnail": thumbnail, "metadata_source": "spotify-embed",
            "release_date": "2022-06-12", "track_number": 1}


def write_wav(path):
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\0\0" * 1000)


def test_reopen_mp3_flac_wav_and_report_artwork_accuracy(tmp_path, monkeypatch):
    monkeypatch.setattr(mm, "_fetch",
                        lambda url, purpose, limit: JPEG if purpose == "spotify" else None)
    monkeypatch.setattr(mm, "_musicbrainz_match", lambda *args: None)

    mp3 = tmp_path / "example.mp3"
    mp3.write_bytes(b"\0" * 64)
    result = mm.tag_audio(mp3, "mp3", track_data(), track_data())
    assert result["art_embedded"] and result["art_source"] == "spotify"
    assert mm.verify_embedded_art(mp3, "mp3") == (True, "")
    from mutagen.id3 import ID3
    assert str(ID3(mp3)["TALB"]) == "Album One"

    class FakeFLAC(dict):
        def __init__(self):
            super().__init__()
            self.pictures = []
        def add_picture(self, picture):
            self.pictures.append(picture)
        def clear_pictures(self):
            self.pictures.clear()
        def save(self):
            pass

    flac = FakeFLAC()
    monkeypatch.setattr(mutagen.flac, "FLAC", lambda path: flac)
    result = mm.tag_audio("song.flac", "flac", track_data(), track_data())
    assert result["art_embedded"] and result["art_source"] == "spotify"
    assert mm.verify_embedded_art("song.flac", "flac") == (True, "")
    assert flac["album"] == ["Album One"]

    wav = tmp_path / "example.wav"
    write_wav(wav)
    result = mm.tag_audio(wav, "wav", track_data(), track_data())
    assert result["art_embedded"] and result["art_source"] == "spotify"
    assert mm.verify_embedded_art(wav, "wav") == (True, "")
    from mutagen.wave import WAVE
    assert str(WAVE(wav).tags["TALB"]) == "Album One"

    missing = tmp_path / "without-cover.wav"
    write_wav(missing)
    no_art = track_data(thumbnail="")
    result = mm.tag_audio(missing, "wav", no_art, no_art)
    assert result["art_embedded"] is False
    assert result["art_source"] is None
    assert "No verified album cover" in result["art_reason"]
    assert mm.verify_embedded_art(missing, "wav")[0] is False


def test_verified_release_group_fallback_only_for_matching_album(monkeypatch):
    correct_group = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    other_group = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    seen = []
    monkeypatch.setattr(mm, "_spotify_art", lambda *args: (None, None))
    monkeypatch.setattr(mm, "_musicbrainz_match", lambda *args: {
        "title": "First Song", "artist": "Artist One", "album": "Unrelated",
        "release_ids": [], "release_info": [],
        "release_group_info": [
            {"id": other_group, "title": "Unrelated"},
            {"id": correct_group, "title": "Album One"},
        ],
    })

    def fetch(url, purpose, limit):
        seen.append((url, purpose))
        return JPEG if correct_group in url else None

    monkeypatch.setattr(mm, "_fetch", fetch)
    monkeypatch.setattr(mm, "_youtube_art", lambda *_: (
        (_ for _ in ()).throw(AssertionError("Unverified YouTube artwork"))))
    image, source = mm._select_art({}, {}, None, True, {
        "title": "First Song", "artist": "Artist One", "album": "Album One"})
    assert image == ("image/jpeg", JPEG)
    assert source == "coverartarchive"
    assert seen == [(
        "https://coverartarchive.org/release-group/" + correct_group + "/front-250",
        "artwork",
    )]


def test_oembed_supplies_album_cover_when_track_embed_omits_it(monkeypatch):
    track_id = "4cOdK2wGLETKBW3PvgPWqT"
    calls = []

    def fetch(url, allowed_path, limit=online._META_LIMIT):
        calls.append(url)
        if "/embed/track/" in url:
            data = {"props": {"pageProps": {"state": {"data": {"entity": {
                "name": "First Song", "artists": [{"name": "Artist One"}],
                "album": {"name": "Album One"},
            }}}}}}
            return ('<script id="__NEXT_DATA__">' + json.dumps(data) +
                    '</script>').encode()
        if "/oembed?" in url:
            return json.dumps({
                "provider_name": "Spotify", "title": "First Song - Artist One",
                "thumbnail_url": "https://i.scdn.co/image/oembed-cover",
            }).encode()
        raise AssertionError("Unexpected metadata request: " + url)

    monkeypatch.setattr(online, "_read_https", fetch)
    source = online.YoutubeMatchProvider()
    row = {"url": "https://open.spotify.com/track/" + track_id,
           "title": "First Song", "artist": "Artist One",
           "album": "", "thumbnail": ""}
    resolved = source.resolve_track(row)
    assert resolved["album"] == "Album One"
    assert resolved["thumbnail"] == "https://i.scdn.co/image/oembed-cover"
    assert len(calls) == 2
    assert source.resolve_track(row) == resolved
    assert len(calls) == 2  # Cache keyed by canonical Spotify track ID.


def test_100_song_mixed_album_playlist_has_verified_96_of_100_covers(
        tmp_path, monkeypatch):
    """Every track is attempted; no global metadata deadline drops late songs."""
    count = 100
    # Desktop apps set MAX_TRACKS=200; CI's default server cap is lower.
    monkeypatch.setattr(backend, "MAX_TRACKS", 200)
    visited = []
    spy = {"active": 0, "peak": 0}
    lock = threading.Lock()

    class FakeProvider:
        def metadata(self, link, maximum):
            return {"title": "100 Song Art Test", "tracks": [
                {"url": "https://open.spotify.com/track/" + str(i).zfill(22),
                 "title": "Song " + str(i), "artist": "Artist " + str(i),
                 "album": "", "thumbnail": "",
                 "metadata_source": "spotify-embed"}
                for i in range(1, count + 1)]}

        def resolve_track(self, row):
            with lock:
                spy["active"] += 1
                spy["peak"] = max(spy["peak"], spy["active"])
            try:
                number = int(row["url"].rsplit("/", 1)[-1])
                visited.append(number)
                return {**row,
                        "album": "Album " + str(number // 10),
                        "thumbnail": "https://i.scdn.co/image/cover-" + str(number)}
            finally:
                with lock:
                    spy["active"] -= 1

        def fetch_candidate(self, ident, destination, stop):
            Path(destination).write_bytes(b"test-authorized-source")

    def transcode(source, target, fmt, bitrate):
        assert fmt == "wav"
        write_wav(target)

    def cover(url, purpose, limit):
        if purpose != "spotify":
            return None
        index = int(url.rsplit("-", 1)[-1])
        return JPEG if index % 25 else None

    monkeypatch.setattr(spotify.shutil, "which", lambda name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(spotify, "match_track", lambda provider, row: {
        "status": "auto", "best": {
            "id": "yt:abcdefghijk", "artist": row["artist"], "score": 98},
        "reason": "Automatic match", "candidates": [],
    })
    monkeypatch.setattr(spotify, "transcode", transcode)
    monkeypatch.setattr(mm, "_fetch", cover)
    monkeypatch.setattr(mm, "_musicbrainz_match", lambda *args: None)

    folder = tmp_path / "job"
    folder.mkdir()
    job = {
        "id": "100-song-artwork-regression", "source": "spotify",
        "directory": str(folder), "url": PLAYLIST,
        "mode": "playlist", "format": "wav", "quality": "192",
        "metadata": True, "stop": threading.Event(), "status": "queued",
        "total": 0, "done": 0, "failed": [], "tagged": [], "artwork": [],
        "current": "", "succeeded": 0, "track_percent": 0,
        "archive": None, "error": None,
    }
    spotify.run_spotify_job(job, provider_factory=FakeProvider)
    assert job["status"] == "complete", job.get("error")
    assert job["succeeded"] == count and job["done"] == count
    assert len(visited) == count and set(visited) == set(range(1, count + 1))
    assert spy["peak"] <= 4
    assert sum(x["embedded"] for x in job["artwork"]) == 96
    assert sum(not x["embedded"] for x in job["artwork"]) == 4
    assert all(x["reason"] for x in job["artwork"] if not x["embedded"])

    backend.JOBS[job["id"]] = job
    try:
        response = backend.app.test_client().get("/api/jobs/" + job["id"])
        assert response.status_code == 200
        data = response.json
        assert data["art_embedded_count"] == 96
        assert data["art_unavailable_count"] == 4
        assert len(data["missing_artwork"]) == 4
    finally:
        backend.JOBS.pop(job["id"], None)

    with zipfile.ZipFile(job["archive"]) as archive:
        files = archive.namelist()
        assert len([name for name in files if name.endswith(".wav")]) == 100
        assert "missing-artwork.txt" in files
        report = archive.read("missing-artwork.txt").decode("utf-8")
        for number in (25, 50, 75, 100):
            assert "Song " + str(number) + ": " in report
        assert report.count("No verified album cover") == 4

        # Confirm artwork survived archiving, not merely the in-memory tags.
        path = tmp_path / "unpacked-track.wav"
        path.write_bytes(archive.read("001 - Song 1.wav"))
        assert mm.verify_embedded_art(path, "wav") == (True, "")
