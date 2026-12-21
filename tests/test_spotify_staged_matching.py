"""Regression coverage for the Spotify online staged matcher (no network)."""
import unittest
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
        self.assertEqual(len(calls), 3)
        self.assertEqual(decision["status"], "missing")
        self.assertIn("artist evidence", decision["reason"])
        self.assertFalse(provider.eligible_ids)


if __name__ == "__main__":
    unittest.main()
