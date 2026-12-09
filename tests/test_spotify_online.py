"""Offline integration tests for paste-Spotify-link -> automatic matched audio.

All Spotify/YouTube network operations are mocked in this test module.
"""
import json
import threading
from pathlib import Path

import pytest

import app
import spotify_source
import spotify_online_provider as online

TRACK="https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
PLAYLIST="https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"
SONG_ID="4cOdK2wGLETKBW3PvgPWqT"
VIDEO_ID="dQw4w9WgXcQ"


def embed(entity):
    payload={"props":{"pageProps":{"state":{"data":{"entity":entity}}}}}
    return ("<html><script id=\"__NEXT_DATA__\" type=\"application/json\">"
            +json.dumps(payload)+"</script></html>").encode()


def track_entity():
    return {
        "type":"track", "name":"Never Gonna Give You Up",
        "artists":[{"name":"Rick Astley"}], "duration":212000,
        "isExplicit":False, "coverArt":{"sources":[{"url":"https://i.scdn.co/image/cover"}]}
    }


def test_public_embed_metadata_single_track(monkeypatch):
    monkeypatch.setattr(online, "_read_https", lambda *args, **kwargs:embed(track_entity()))
    source=online.YoutubeMatchProvider()
    result=source.metadata(TRACK,10)
    assert result["title"]=="Never Gonna Give You Up"
    row=result["tracks"][0]
    assert row["artist"]=="Rick Astley"
    assert row["duration_ms"]==212000
    assert row["metadata_source"]=="spotify-embed"


def test_public_embed_album_playlist_without_manifest(monkeypatch):
    entity={"name":"Greatest Songs","trackList":[
        {"uri":"spotify:track:"+SONG_ID,"title":"Never Gonna Give You Up",
         "subtitle":"Rick Astley","duration":212000},
        {"uri":"spotify:track:0VjIjW4GlUZAMYd2vXMi3b","title":"Blinding Lights",
         "subtitle":"The Weeknd","duration":200000},
    ]}
    monkeypatch.setattr(online, "_read_https", lambda *args, **kwargs:embed(entity))
    provider=online.YoutubeMatchProvider()
    result=provider.metadata(PLAYLIST,10)
    assert len(result["tracks"])==2
    assert result["tracks"][0]["url"]==TRACK
    assert result["tracks"][1]["artist"]=="The Weeknd"


def test_public_embed_rejects_missing_entity():
    with pytest.raises(ValueError):
        online.parse_embed("<html>No Spotify entity</html>")
    with pytest.raises(ValueError):
        online.parse_embed('<script id="__NEXT_DATA__">{"props":{}}</script>')


def test_normalized_youtube_audio_candidates_require_artist():
    ref="Rick Astley"
    first=online._youtube_candidate({
        "id":VIDEO_ID,"title":"Rick Astley - Never Gonna Give You Up (Official Audio)",
        "channel":"Rick Astley - Topic","duration":212,
    },ref)
    assert first["title"]=="Never Gonna Give You Up"
    assert first["artist"]=="Rick Astley"
    assert first["duration_ms"]==212000
    assert first["id"]=="yt:"+VIDEO_ID
    assert online._youtube_candidate({
        "id":"4cOdK2wGLET", "title":"Never Gonna Give You Up",
        "channel":"Random Uploads","duration":212,
    },ref) is None


def test_search_produces_verified_matches_without_external_converter(monkeypatch):
    class FakeYoutubeDL:
        def __init__(self, options):
            self.options=options
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def extract_info(self, url, download=False):
            assert url.startswith("ytsearch")
            assert "Rick Astley" in url
            return {"entries":[
                {"id":VIDEO_ID, "title":"Rick Astley - Never Gonna Give You Up (Official Audio)",
                 "channel":"Rick Astley - Topic", "duration":212},
                {"id":"dQw4w9WgXa", "title":"Never Gonna Give You Up (Live)",
                 "channel":"Rick Astley - Topic", "duration":240},
                {"id":"dQw4w9WgXb", "title":"Never Gonna Give You Up (Official Audio)",
                 "channel":"Someone Else - Topic", "duration":212},
            ]}
    monkeypatch.setattr(online.yt_dlp, "YoutubeDL", FakeYoutubeDL)
    monkeypatch.setattr(online, "catalog_candidates", lambda *_: [])
    source=online.YoutubeMatchProvider()
    track={"url":TRACK, "title":"Never Gonna Give You Up",
           "artist":"Rick Astley", "duration_ms":212000}
    decision=spotify_source.match_track(source,track)
    assert decision["status"]=="auto"
    assert decision["best"]["id"]=="yt:"+VIDEO_ID
    assert decision["best"]["score"] >= 93
    assert "yt:"+VIDEO_ID in source.eligible_ids


def test_download_uses_our_yt_dlp_and_bounded_output(monkeypatch,tmp_path):
    class FakeYoutubeDL:
        def __init__(self,options):
            self.options=options
        def __enter__(self):
            return self
        def __exit__(self,*args):
            return False
        def download(self,urls):
            assert urls==["https://www.youtube.com/watch?v="+VIDEO_ID]
            path=Path(self.options["outtmpl"].replace("%(ext)s","webm"))
            path.write_bytes(b"MOCKED_AUTHORIZED_AUDIO")
            return 0
    monkeypatch.setattr(online.yt_dlp, "YoutubeDL",FakeYoutubeDL)
    source=online.YoutubeMatchProvider()
    source.eligible_ids.add("yt:"+VIDEO_ID)
    dest=tmp_path/"track.source"
    source.fetch_candidate("yt:"+VIDEO_ID,dest,threading.Event())
    assert dest.read_bytes()==b"MOCKED_AUTHORIZED_AUDIO"
    assert not list(tmp_path.glob("track.source.*"))
    with pytest.raises(ValueError):
        source.fetch_candidate("yt:123456789ab",tmp_path/"bad.source",threading.Event())


def test_automatic_online_mode_requires_no_local_music_folder(monkeypatch):
    monkeypatch.delenv("YUBSUB_LOCAL_LIBRARY_DIR",raising=False)
    monkeypatch.delenv("YUBSUB_SPOTIFY_DISABLED",raising=False)
    monkeypatch.setattr(spotify_source,"_PROVIDER_FACTORY",None)
    assert spotify_source.enabled()
    assert isinstance(spotify_source.get_provider(),online.YoutubeMatchProvider)
    client=app.app.test_client()
    sources=client.get("/api/sources")
    assert sources.json["spotify"] is True
    assert sources.json["spotify_mode"]=="automatic_match"
    other=client.get("/api/sources",environ_overrides={"REMOTE_ADDR":"192.0.2.10"})
    assert other.json["spotify"] is True


def test_oembed_fallback_auto_selects_strong_title_match_without_prompt(monkeypatch):
    def fake_metadata(url,allowed_path,limit=online._META_LIMIT):
        if "/embed/" in url:
            raise ValueError("Embed temporarily unavailable")
        return json.dumps({"provider_name":"Spotify","title":"Never Gonna Give You Up",
                           "thumbnail_url":"https://example.com/art.jpg"}).encode()
    monkeypatch.setattr(online, "_read_https",fake_metadata)
    provider=online.YoutubeMatchProvider()
    record=provider.metadata(TRACK,10)["tracks"][0]
    assert record["metadata_source"]=="spotify-oembed"
    provider.search_candidates=lambda record,max_candidates: [{
        "id":"yt:"+VIDEO_ID,"title":"Never Gonna Give You Up",
        "artist":"Rick Astley","duration_ms":212000}]
    result=spotify_source.match_track(provider,record)
    assert result["status"]=="auto"
    assert spotify_source.select_match(result)["id"]=="yt:"+VIDEO_ID


def test_playlist_tracks_get_distinct_real_album_art_not_playlist_picture(monkeypatch):
    """Playlist art cannot masquerade as the art of two different albums."""
    first_id = SONG_ID
    second_id = "0VjIjW4GlUZAMYd2vXMi3b"
    playlist_art = "https://i.scdn.co/image/playlistart"
    a_art = "https://i.scdn.co/image/album-rick"
    b_art = "https://i.scdn.co/image/album-weeknd"
    playlist_data = {
        "name": "My Mix",
        "coverArt": {"sources": [{"url": playlist_art}]},
        "trackList": [
            {"uri": "spotify:track:" + first_id,
             "title": "Never Gonna Give You Up", "subtitle": "Rick Astley",
             "duration": 212000},
            {"uri": "spotify:track:" + second_id,
             "title": "Blinding Lights", "subtitle": "The Weeknd",
             "duration": 200000},
        ]
    }
    individual = {
        first_id: {"name": "Never Gonna Give You Up", "artists": [{"name": "Rick Astley"}],
                   "album": {"name": "Whenever You Need Somebody",
                             "coverArt": {"sources": [{"url": a_art}]}}},
        second_id: {"name": "Blinding Lights", "artists": [{"name": "The Weeknd"}],
                    "album": {"name": "After Hours",
                              "coverArt": {"sources": [{"url": b_art}]}}},
    }
    hits = []
    def fetch(url, *args, **kwargs):
        hits.append(url)
        if "/embed/playlist/" in url:
            return embed(playlist_data)
        if "/embed/track/" in url:
            return embed(individual[url.rsplit("/", 1)[-1]])
        raise AssertionError("Unexpected Spotify request: " + url)
    monkeypatch.setattr(online, "_read_https", fetch)
    provider = online.YoutubeMatchProvider()
    result = provider.metadata(PLAYLIST, 10)
    result["tracks"] = [provider.resolve_track(item) for item in result["tracks"]]
    assert len(result["tracks"]) == 2
    assert [t["album"] for t in result["tracks"]] == [
        "Whenever You Need Somebody", "After Hours"]
    assert [t["thumbnail"] for t in result["tracks"]] == [a_art, b_art]
    assert all(t["thumbnail"] != playlist_art for t in result["tracks"])
    assert sum("/embed/track/" in hit for hit in hits) == 2


def test_playlist_art_is_never_fallback_when_individual_track_unavailable(monkeypatch):
    art = "https://i.scdn.co/image/playlist-cover"
    entry = {"name": "Mix", "coverArt": {"sources": [{"url": art}]},
             "trackList": [{"uri": "spotify:track:" + SONG_ID,
                             "title": "Never Gonna Give You Up",
                             "subtitle": "Rick Astley"}]}
    def fetch(url, *args, **kwargs):
        if "/embed/playlist/" in url:
            return embed(entry)
        raise ValueError("Track info unavailable")
    monkeypatch.setattr(online, "_read_https", fetch)
    provider = online.YoutubeMatchProvider()
    output = provider.metadata(PLAYLIST, 10)
    output["tracks"] = [provider.resolve_track(item) for item in output["tracks"]]
    assert output["tracks"][0]["thumbnail"] == ""
    assert output["tracks"][0]["album"] == ""
