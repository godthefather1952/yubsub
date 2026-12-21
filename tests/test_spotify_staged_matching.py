"""Regression coverage for the Spotify online staged matcher (no network)."""
import unittest
import json
import zipfile
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

from music_matcher import normalize, rank_online_matches, select_match
import spotify_online_provider as online
import spotify_source


def track(title="Wonderful Song", artist="Singer", duration=180000, **kwargs):
    return dict(title=title, artist=artist, duration_ms=duration, **kwargs)


def candidate(title="Wonderful Song", artist="Singer", duration=180000, cid="yt:abcdefghijk", **kwargs):
    return dict(id=cid, title=title, artist=artist, duration_ms=duration, **kwargs)


class StagedMatchingTests(unittest.TestCase):
    def test_unicode(self):
        for title, artist in [("夜に駆ける", "ヨアソビ"), ("Мой мир", "Земфира"),
                              ("بداية", "فنان"), ("노래", "가수")]:
            self.assertTrue(normalize(title))
            result = rank_online_matches(track(title, artist), [candidate(title, artist)])
            self.assertEqual(result["status"], "auto")
            self.assertEqual(result["best"]["match_stage"], 1)
        self.assertEqual(normalize("Beyoncé"), "beyonce")
        self.assertNotEqual(normalize("ヨ"), normalize("ョ"))
        self.assertNotEqual(normalize("ガ"), normalize("カ"))
        self.assertNotEqual(normalize("й"), normalize("и"))

    def test_unicode_wrong_artist_is_not_the_same(self):
        self.assertIsNone(online._youtube_candidate(
            {"id": "abcdefghijk", "title": "夜に駆ける", "channel": "別人 - Topic",
             "duration": 180}, "ヨアソビ"))
        self.assertEqual(rank_online_matches(track("同じ歌", "歌手"),
                         [candidate("同じ歌", "別人")])["status"], "rejected")
        self.assertIsNone(online._youtube_candidate(
            {"id": "abcdefghijk", "title": "Song", "channel": "???"},
            "!!!"))

    def test_credits_and_presentation_labels(self):
        row = online._youtube_candidate(
            {"id": "abcdefghijk", "title": "Singer (feat. Guest) - Wonderful Song [Official MV]",
             "channel": "Singer - Topic", "duration": 180}, "Singer")
        self.assertEqual(row["title"], "Wonderful Song")
        decision = rank_online_matches(track("Wonderful Song (feat. Guest)"), [row])
        self.assertEqual(decision["best"]["match_stage"], 2)
        self.assertEqual(select_match(decision)["id"], row["id"])
        self.assertEqual(rank_online_matches(track("Wonderful Song"),
                         [candidate("Wonderful Song（Official Audio）")])["best"]["match_stage"], 2)

    def test_duration_backed_aliases_and_typo(self):
        for title, alternative in [("夜の歌 (Night Song)", "Night Song"),
                                   ("Wonderful Song", "Wonderfull Song"),
                                   ("Wonderful Song", "WonderfulSong")]:
            decision = rank_online_matches(track(title), [candidate(alternative)])
            self.assertEqual(decision["status"], "auto", (title, alternative, decision))
            self.assertEqual(decision["best"]["match_stage"], 3)
            missing = rank_online_matches(track(title), [candidate(alternative, duration=None)])
            self.assertEqual(missing["status"], "rejected")
            gap = rank_online_matches(track(title), [candidate(alternative, duration=185000)])
            self.assertEqual(gap["status"], "rejected")

    def test_hard_conflicts_still_block(self):
        for row in [
            candidate("Wonderful Song (Live)"),
            candidate("Wonderful Song (Remix)"),
            candidate("Wonderful Song (Cover)"),
            candidate("Wonderful Song (Sped Up)"),
            candidate("Wonderful Song (Slowed)"),
            candidate("Wonderful Song (Instrumental)"),
            candidate("Wonderful Song（Live）"),
            candidate(artist="Wrong Singer"),
            candidate(duration=215000),
            candidate(isrc="GBAYE6800011"),
            candidate(explicit=True),
        ]:
            result = rank_online_matches(track(isrc="USABC2300123", explicit=False), [row])
            self.assertEqual(result["status"], "rejected", row)
            self.assertIsNone(select_match(result))
        self.assertEqual(rank_online_matches(track("Wonderful Song Part 1"),
                         [candidate("Wonderful Song Part 2")])["status"], "rejected")

    def test_exact_candidate_beats_loose_candidate(self):
        result = rank_online_matches(track(),
            [candidate("Wonderfull Song"), candidate(cid="yt:12345678901")])
        self.assertEqual(result["best"]["id"], "yt:12345678901")

    def test_retries_without_official_audio_and_deduplicates(self):
        calls = []
        class FakeDownloader:
            def __init__(self, options): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def extract_info(self, query, download=False):
                calls.append(query)
                wrong = {"id":"12345678901", "title":"Wonderful Song (Live)",
                         "channel":"Singer - Topic", "duration":180}
                right = {"id":"abcdefghijk", "title":"Wonderful Song",
                         "channel":"Singer - Topic", "duration":180}
                return {"entries":[wrong, wrong] if len(calls) == 1 else [wrong, right]}
        with patch.object(online.yt_dlp, "YoutubeDL", FakeDownloader):
            provider = online.YoutubeMatchProvider()
            decision = spotify_source.match_track(provider, track())
        self.assertEqual(len(calls), 2)
        self.assertIn("official audio", calls[0])
        self.assertNotIn("official audio", calls[1])
        self.assertEqual(decision["best"]["id"], "yt:abcdefghijk")
        self.assertEqual(len(decision["candidates"]), 2)

    def test_search_error_reasons_and_bounds(self):
        calls = []
        class FakeDownloader:
            def __init__(self, options): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def extract_info(self, query, download=False):
                calls.append(query)
                return {"entries":[{"id":"abcdefghijk","title":"Wonderful Song",
                                    "channel":"Unrelated Artist","duration":180}]}
        with patch.object(online.yt_dlp, "YoutubeDL", FakeDownloader):
            provider = online.YoutubeMatchProvider()
            decision = spotify_source.match_track(provider, track())
        self.assertEqual(sum(call.startswith("ytsearch") for call in calls), 4)
        self.assertLessEqual(sum(call.startswith("https://") for call in calls), 4)
        self.assertEqual(decision["status"], "missing")
        self.assertIn("artist evidence", decision["reason"])
        self.assertFalse(provider.eligible_ids)


    def test_full_metadata_recovers_artist_and_decorated_title(self):
        calls = []
        class FakeDownloader:
            def __init__(self, options): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def extract_info(self, query, download=False):
                calls.append(query)
                row = {"id":"abcdefghijk", "title":"Wonderful Song - official release",
                       "channel":"Label", "duration":180}
                if query.startswith("ytsearch"):
                    return {"entries":[row]}
                return dict(row, track="Wonderful Song", artist="Singer")
        with patch.object(online.yt_dlp, "YoutubeDL", FakeDownloader):
            provider = online.YoutubeMatchProvider()
            result = spotify_source.match_track(provider, track())
        self.assertEqual(result["status"], "auto", result)
        self.assertEqual(result["best"]["id"], "yt:abcdefghijk")
        self.assertEqual(sum(call.startswith("https://") for call in calls), 1)

    def test_structured_track_cannot_hide_version(self):
        row = online._youtube_candidate(
            {"id":"abcdefghijk", "title":"Wonderful Song (Remix)",
             "channel":"Label", "track":"Wonderful Song", "artist":"Singer", "duration":180}, "Singer")
        self.assertEqual(rank_online_matches(track(), [row])["status"], "rejected")

    def test_collaborator_credit_needs_matching_duration(self):
        ref = track(artist_credits=["Singer", "Collaborator"])
        row = online._candidate_for_track(
            {"id":"abcdefghijk", "title":"Wonderful Song", "channel":"Collaborator - Topic",
             "duration":180}, ref)
        decision = rank_online_matches(ref, [row])
        self.assertEqual(decision["status"], "auto")
        self.assertEqual(decision["best"]["match_stage"], 2)
        self.assertEqual(rank_online_matches(ref, [dict(row, duration_ms=190000)])["status"], "rejected")
        self.assertEqual(rank_online_matches(ref, [dict(row, duration_ms=None)])["status"], "rejected")
        self.assertEqual(rank_online_matches(track(), [row])["status"], "rejected")
        metadata = online._song({"name":"Wonderful Song", "artists":[{"name":"Singer"},
                                {"name":"Collaborator"}]}, "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")
        self.assertEqual(metadata["artist_credits"], ["Singer", "Collaborator"])

    def test_artist_after_title_and_japanese_brackets(self):
        row = online._youtube_candidate(
            {"id":"abcdefghijk", "title":"Wonderful Song | Singer【Official MV】",
             "channel":"Label", "duration":180}, "Singer")
        self.assertEqual(row["title"], "Wonderful Song")
        self.assertEqual(rank_online_matches(track(), [row])["status"], "auto")
        self.assertEqual(rank_online_matches(track(), [candidate("Wonderful Song【Remix】")])["status"], "rejected")

    def test_failed_audio_source_retries_only_compatible_alternative(self):
        class FakeProvider:
            rank_candidates = lambda *args: None
            def __init__(self): self.attempts = []
            def fetch_candidate(self, ident, path, stopped):
                self.attempts.append(ident)
                if ident == "yt:abcdefghijk":
                    path.write_bytes(b"partial")
                    raise RuntimeError("The audio source did not produce one track.")
                path.write_bytes(b"authorized test audio")
        first = candidate()
        second = candidate(cid="yt:12345678901")
        wrong = candidate(cid="yt:00000000000", title="Wonderful Song (Remix)")
        decision = rank_online_matches(track(), [first, second, wrong])
        provider = FakeProvider()
        # Force first ID irrespective of equal-scoring sort order.
        with tempfile.TemporaryDirectory() as directory:
            dest = Path(directory) / "song.source"
            first_row = next(row for row in decision["candidates"] if row["id"] == first["id"])
            selected = spotify_source._fetch_ranked_audio(provider, first_row, decision,
                                                           dest, threading.Event())
            self.assertEqual(selected["id"], second["id"])
            self.assertEqual(provider.attempts, [first["id"], second["id"]])
            self.assertEqual(dest.read_bytes(), b"authorized test audio")


    def test_preserves_legacy_third_query_before_topic_fallback(self):
        calls = []
        class FakeDownloader:
            def __init__(self, options): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def extract_info(self, query, download=False):
                calls.append(query)
                if query.endswith(":Wonderful Song Singer"):
                    return {"entries":[{"id":"abcdefghijk","title":"Wonderful Song",
                                        "channel":"Singer - Topic","duration":180}]}
                return {"entries":[]}
        with patch.object(online.yt_dlp, "YoutubeDL", FakeDownloader):
            provider = online.YoutubeMatchProvider()
            result = spotify_source.match_track(provider, track())
        self.assertEqual(result["status"], "auto")
        self.assertEqual(len(calls), 3)

    def test_late_topic_match_survives_candidate_cap_and_report_is_public(self):
        calls = []
        class FakeDownloader:
            def __init__(self, options): self.options = options
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def extract_info(self, query, download=False):
                calls.append(query)
                if query.endswith(" topic"):
                    return {"entries":[{"id":"abcdefghijk","title":"Wonderful Song",
                                        "channel":"Singer - Topic","duration":180,
                                        "cookies":"DO_NOT_COPY","url":"https://secret"}]}
                return {"entries":[{"id":f"vid{len(calls)*100+i:08d}","title":"Unrelated Title "+str(i),
                                    "channel":"Singer - Topic","duration":180}
                                   for i in range(self.options["playlistend"])]}
        with patch.object(online.yt_dlp, "YoutubeDL", FakeDownloader):
            provider = online.YoutubeMatchProvider()
            result = spotify_source.match_track(provider, track())
        self.assertEqual(result["status"], "auto", result)
        self.assertEqual(result["best"]["id"], "yt:abcdefghijk")
        self.assertEqual(len(calls), 4)
        self.assertNotIn("DO_NOT_COPY", str(provider.match_diagnostics))
        self.assertNotIn("https://secret", str(provider.match_diagnostics))

    def test_brackets_and_percent_in_download_filename_are_literal(self):
        def fake_download(video_id, options):
            target = Path(options["outtmpl"].replace("%%", "%").replace("%(ext)s", "webm"))
            target.write_bytes(b"authorized test audio")
        provider = online.YoutubeMatchProvider()
        provider.eligible_ids.add("yt:abcdefghijk")
        with tempfile.TemporaryDirectory() as directory, patch("app.download_video", fake_download):
            dest = Path(directory) / "Red Sex (Re-Strung) [feat. Guest] 100%.source"
            provider.fetch_candidate("yt:abcdefghijk", dest, threading.Event())
            self.assertEqual(dest.read_bytes(), b"authorized test audio")
            self.assertEqual(list(Path(directory).iterdir()), [dest])

    def test_researches_after_only_candidate_download_fails(self):
        class FakeProvider:
            rank_candidates = lambda *args: None
            def __init__(self):
                self.attempts = []
                self.expansions = 0
                self.match_diagnostics = {}
            def fetch_candidate(self, ident, path, stopped):
                self.attempts.append(ident)
                if ident == "yt:abcdefghijk":
                    raise RuntimeError("No audio")
                path.write_bytes(b"authorized audio")
            def search_more(self, source_track):
                self.expansions += 1
                return rank_online_matches(source_track,
                    [candidate(cid="yt:12345678901"), candidate(title="Wonderful Song (Remix)",cid="yt:00000000000")])
        provider = FakeProvider()
        source_track = track()
        decision = rank_online_matches(source_track, [candidate()])
        with tempfile.TemporaryDirectory() as directory:
            dest = Path(directory) / "track.source"
            result = spotify_source._fetch_ranked_audio(provider, decision["best"], decision,
                        dest, threading.Event(), source_track)
        self.assertEqual(result["id"], "yt:12345678901")
        self.assertEqual(provider.expansions, 1)
        self.assertEqual(provider.attempts, ["yt:abcdefghijk", "yt:12345678901"])

    def test_spotify_duration_object(self):
        item = {"name":"Wonderful Song","artist":"Singer","duration":{"totalMilliseconds":180000}}
        self.assertEqual(online._song(item,"https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")["duration_ms"],180000)

    def test_playlist_archive_includes_diagnostics_for_failed_track_only(self):
        class FakeProvider:
            def __init__(self): self.match_diagnostics = {}
            def metadata(self, link, max_tracks):
                return {"title":"Test Collection","tracks":[
                    dict(track("Wonderful Song"), url="https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"),
                    dict(track("Missing Song"), url="https://open.spotify.com/track/0VjIjW4GlUZAMYd2vXMi3b")]}
            def search_candidates(self, reference, max_candidates):
                self.match_diagnostics = {"queries":[{"query":reference["title"]}], "results":[]}
                return [candidate("Wonderful Song")]
            def rank_candidates(self, reference, candidates):
                return rank_online_matches(reference, candidates)
            def fetch_candidate(self, ident, destination, stopped):
                destination.write_bytes(b"authorized test audio")
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "job"
            folder.mkdir()
            job = dict(id="diagnostics-test", source="spotify", mode="playlist",
                format="mp3", url="https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M",
                directory=str(folder), stop=threading.Event(), quality="192", metadata=False,
                tagged=[], status="queued", title="", current="", total=0, done=0,
                succeeded=0, track_percent=0, failed=[], error=None, archive=None, finished=None)
            with patch.object(spotify_source.shutil,"which",return_value="/usr/bin/ffmpeg"), \
                 patch.object(spotify_source,"transcode",side_effect=lambda src,dest,*args:dest.write_bytes(b"audio")):
                spotify_source.run_spotify_job(job, provider_factory=FakeProvider)
            self.assertEqual(job["status"],"complete",job.get("error"))
            with zipfile.ZipFile(job["archive"]) as archive:
                report = json.loads(archive.read("matching-diagnostics.json"))
                self.assertEqual(len(report),1)
                self.assertEqual(report[0]["track"]["title"],"Missing Song")
                self.assertEqual(report[0]["search"]["queries"][0]["query"],"Missing Song")
                self.assertIn("skipped-tracks.txt",archive.namelist())


if __name__ == "__main__":
    unittest.main()
