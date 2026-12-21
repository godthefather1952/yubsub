"""Spotify release-name recovery (offline; no provider network calls)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import spotify_online_provider as online
import spotify_source

TRACK = "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
ALBUM = "https://open.spotify.com/album/1or1EVymKizDf9IovJURHD"


def recording(album="", **kwargs):
    return dict(url=TRACK, title="Girl Like You", artist="Toro y Moi",
                album=album, duration_ms=223000, thumbnail="https://i.scdn.co/image/cover",
                metadata_source="spotify-embed", **kwargs)


def embed(entity):
    return ('<script id="__NEXT_DATA__">' + json.dumps(
        {"props":{"pageProps":{"state":{"data":{"entity":entity}}}}}) + '</script>').encode()


class SpotifyAlbumTests(unittest.TestCase):
    def test_nested_album_name_and_reference_survive_normalization(self):
        entity = {"name":"Girl Like You","artists":[{"name":"Toro y Moi"}],
                  "albumOfTrack":{"data":{"name":"Boo Boo","uri":"spotify:album:1or1EVymKizDf9IovJURHD"}}}
        song = online._song(entity, TRACK)
        self.assertEqual(song["album"], "Boo Boo")
        self.assertEqual(song["album_url"], ALBUM)
        song = online._song(dict(entity, albumOfTrack=ALBUM), TRACK)
        self.assertEqual(song["album"], "")
        self.assertEqual(song["album_url"], ALBUM)
        result = spotify_source.normalize_preview({"title":"Girl Like You","tracks":[song]}, TRACK, "single", 1)
        self.assertEqual(result["tracks"][0]["album_url"], ALBUM)

    def test_direct_spotify_track_page_album(self):
        page = '<script type="application/ld+json">' + json.dumps({
            "@type":"MusicRecording","url":TRACK,"name":"Girl Like You",
            "inAlbum":{"@type":"MusicAlbum","name":"Boo Boo","url":ALBUM}}) + '</script>'
        self.assertEqual(online._track_page_album(page, recording()), ("Boo Boo", ""))
        provider = online.YoutubeMatchProvider()
        with patch.object(online,"_read_https",return_value=page.encode()):
            result = provider.resolve_album(recording(), {})
        self.assertEqual(result["album"],"Boo Boo")
        self.assertEqual(result["album_source"],"spotify-release")
        self.assertEqual(result["thumbnail"],recording()["thumbnail"])

    def test_wrong_track_and_playlist_title_never_become_album(self):
        wrong = '<script type="application/ld+json">' + json.dumps({
            "@type":"MusicRecording","url":"https://open.spotify.com/track/0VjIjW4GlUZAMYd2vXMi3b",
            "name":"Girl Like You","inAlbum":{"name":"Wrong Album"}}) + '</script>'
        self.assertEqual(online._track_page_album(wrong, recording()), ("",""))
        page = '<meta property="og:url" content="' + TRACK + '"><meta property="og:title" content="My Playlist">'
        self.assertEqual(online._track_page_album(page, recording()), ("",""))

    def test_track_page_album_link_resolves_first_party_release(self):
        calls=[]
        def fetch(url, *args, **kwargs):
            calls.append(url)
            if url==TRACK:
                return ('<meta property="og:url" content="'+TRACK+'">'
                        '<meta property="music:album" content="'+ALBUM+'">').encode()
            if url.endswith("/embed/album/1or1EVymKizDf9IovJURHD"):
                return embed({"type":"album","name":"Boo Boo","uri":"spotify:album:1or1EVymKizDf9IovJURHD"})
            raise AssertionError(url)
        with patch.object(online,"_read_https",side_effect=fetch):
            result=online.YoutubeMatchProvider().resolve_album(recording(),{})
        self.assertEqual(result["album"],"Boo Boo")
        self.assertEqual(len(calls),2)

    def test_existing_spotify_album_never_overwritten(self):
        with patch.object(online,"_read_https",side_effect=AssertionError("unneeded lookup")):
            result=online.YoutubeMatchProvider().resolve_album(recording("Original Spotify Release"),{})
        self.assertEqual(result["album"],"Original Spotify Release")

    def test_verified_catalog_fallback_requires_same_recording(self):
        provider=online.YoutubeMatchProvider()
        provider.eligible_ids.add("yt:abcdefghijk")
        selected={"id":"yt:abcdefghijk","match_stage":1}
        detail={"id":"abcdefghijk","title":"Girl Like You","track":"Girl Like You",
                "artist":"Toro y Moi","album":"Boo Boo","channel":"Toro y Moi - Topic","duration":223}
        class FakeDownloader:
            def __init__(self, options): pass
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def extract_info(self, url, download=False):
                return detail
        with patch.object(online,"_read_https",side_effect=OSError("no public page")), \
             patch.object(online.yt_dlp,"YoutubeDL",FakeDownloader):
            resolved=provider.resolve_album(recording(),selected)
            self.assertEqual(resolved["album"],"Boo Boo")
            self.assertEqual(resolved["album_source"],"verified-audio-catalog")
            detail["duration"]=260
            self.assertEqual(provider.resolve_album(recording(),selected)["album"],"")
            detail["duration"]=223
            detail["title"]="Girl Like You (Remix)"
            self.assertEqual(provider.resolve_album(recording(),selected)["album"],"")

    def test_mp3_album_and_cover_are_both_reopened_from_file(self):
        from mutagen.id3 import ID3
        import music_metadata as mm
        artwork = b"\xff\xd8\xffverified-test-cover"
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"recording.mp3"
            path.write_bytes(b"\0"*64)
            row = dict(recording("Boo Boo"), album_source="spotify-release")
            with patch.object(mm,"_fetch",return_value=artwork), \
                 patch.object(mm,"_musicbrainz_match",return_value=None):
                report=mm.tag_audio(path,"mp3",row,row)
            tags=ID3(path)
            self.assertEqual(str(tags["TALB"]),"Boo Boo")
            self.assertTrue(tags.getall("APIC"))
            self.assertTrue(report["art_embedded"])
            self.assertEqual(report["album_source"],"spotify-release")


if __name__ == "__main__":
    unittest.main()
