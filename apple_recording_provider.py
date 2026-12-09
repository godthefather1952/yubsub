"""YouTube Music *recording* discovery for Apple Music metadata links.

AppleMusicProvider remains metadata-only. This provider subclasses YUBSUB's
existing first-party YouTube downloader, preserving Spotify's behavior.
Catalog discovery uses public YouTube Music search metadata only; the existing
yt-dlp fetch, matching, transcode, tagging and ZIP pipeline remain unchanged.
"""
import logging
import re

from music_matcher import base_title, normalize, primary_artist, rank_matches, similar
from spotify_online_provider import YoutubeMatchProvider


_LOG = logging.getLogger(__name__)
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}\Z")


def _duration_ms(row):
    seconds = row.get("duration_seconds")
    if isinstance(seconds, (int, float)) and not isinstance(seconds, bool):
        if 0 < seconds < 86400:
            return round(seconds * 1000)
    duration = row.get("duration")
    if not isinstance(duration, str):
        return None
    chunks = duration.split(":")
    if len(chunks) not in (2, 3) or not all(p.isdigit() for p in chunks):
        return None
    value = 0
    for chunk in chunks:
        value = value * 60 + int(chunk)
    return value * 1000 if 0 < value < 86400 else None


def _catalog_candidate(row, track, category):
    """Use real catalog credits; never substitute expected artist metadata."""
    if not isinstance(row, dict):
        return None
    video_id = row.get("videoId")
    if not isinstance(video_id, str) or not _VIDEO_ID.fullmatch(video_id):
        return None
    if row.get("resultType") != ("song" if category == "songs" else "video"):
        return None
    title = str(row.get("title") or "").strip()
    expected_title = str(track.get("title") or "").strip()
    if not title or not expected_title:
        return None
    if similar(base_title(title), base_title(expected_title)) < .74:
        return None
    artists = row.get("artists")
    if not isinstance(artists, list):
        return None
    credited = [entry["name"].strip() for entry in artists
                if isinstance(entry, dict) and isinstance(entry.get("name"), str)
                and entry["name"].strip()]
    if not credited:
        return None
    reference_artist = primary_artist(track.get("artist"))
    if not reference_artist:
        return None
    # The first artist is generally the primary performer. Multi-artist Apple
    # credits can instead align more closely with the full Music catalog list.
    choices = [credited[0], ", ".join(credited)]
    actual_artist = max(
        choices, key=lambda value: similar(reference_artist, primary_artist(value)))
    if similar(reference_artist, primary_artist(actual_artist)) < .66:
        return None
    album = row.get("album")
    album_name = album.get("name") if isinstance(album, dict) else ""
    candidate = {
        "id": "yt:" + video_id,
        "title": title[:230],
        "artist": actual_artist[:230],
        "album": str(album_name or "")[:230],
        "duration_ms": _duration_ms(row),
        "source": "YouTube Music",
    }
    explicit = row.get("isExplicit")
    if isinstance(explicit, bool):
        candidate["explicit"] = explicit
    return candidate


class AppleMusicRecordingProvider(YoutubeMatchProvider):
    """Apple-only metadata search upgrade; identical audio downloader to Spotify."""

    def __init__(self, music_client_factory=None):
        super().__init__()
        self.music_client_factory = music_client_factory
        self.music_diagnostics = {}

    def _music_search(self, track, max_candidates):
        title = str(track.get("title") or "").strip()
        artist = str(track.get("artist") or "").strip()
        album = str(track.get("album") or "").strip()
        if not title or not artist:
            return []
        factory = self.music_client_factory
        if factory is None:
            try:
                from ytmusicapi import YTMusic
                factory = YTMusic
            except ImportError:
                self.music_diagnostics["error"] = "YouTube Music catalog library missing"
                return []
        try:
            music = factory()
        except Exception as exc:
            self.music_diagnostics["error"] = type(exc).__name__
            _LOG.warning("Apple YouTube Music catalog initialization failed: %s", exc)
            return []
        # A broad, bounded fallback search catches independent releases that
        # lack 'official audio' text in their YouTube titles.
        searches = [
            ("songs", f"{artist} {title}"),
            ("songs", f"{title} {artist}"),
            ("songs", f"{title} {album} {artist}" if album else ""),
            ("songs", title),
            ("videos", f"{artist} {title}"),
        ]
        seen_queries = set()
        output = []
        seen = set()
        cap = max(1, min(int(max_candidates), 40))
        for category, query in searches:
            query = query.strip()
            signature = (category, normalize(query))
            if not query or signature in seen_queries:
                continue
            seen_queries.add(signature)
            self.music_diagnostics["queries"] = len(seen_queries)
            try:
                rows = music.search(query, filter=category, limit=20, ignore_spelling=True)
            except Exception as exc:
                self.music_diagnostics["errors"] = self.music_diagnostics.get("errors", 0) + 1
                _LOG.warning("Apple YouTube Music catalog search unavailable: %s", exc)
                continue
            if not isinstance(rows, list):
                continue
            self.music_diagnostics["raw_results"] += len(rows)
            for row in rows:
                candidate = _catalog_candidate(row, track, category)
                if candidate and candidate["id"] not in seen:
                    output.append(candidate)
                    seen.add(candidate["id"])
                if len(output) >= cap:
                    break
            # Existing Spotify matching rules determine if the catalog data is
            # already sufficient; don't run additional expensive queries then.
            if output and rank_matches(track, output)["status"] in ("auto", "review"):
                break
            if len(output) >= cap:
                break
        return output

    def search_candidates(self, track, max_candidates):
        self.music_diagnostics = {"queries": 0, "errors": 0, "raw_results": 0}
        catalog = self._music_search(track, max_candidates)
        if catalog:
            decision = rank_matches(track, catalog)
            if decision.get("best") and decision["status"] in ("auto", "review"):
                # Keep eligible IDs scoped to the current track. The inherited
                # fetcher only accepts IDs returned by this current search.
                self.eligible_ids.clear()
                self.eligible_ids.update(item["id"] for item in catalog)
                self.last_search_diagnostics = {
                    **self.music_diagnostics, "music_catalog_candidates": len(catalog),
                    "verified_candidates": len(catalog),
                }
                return catalog
        # Spotify's original search and download code are reused unchanged.
        # The fallback owns the eligible ID set after its own search.
        fallback = super().search_candidates(track, max_candidates)
        self.last_search_diagnostics = {
            **getattr(self, "last_search_diagnostics", {}),
            "music_catalog_candidates": len(catalog),
            "music_searches": self.music_diagnostics["queries"],
            "music_errors": self.music_diagnostics["errors"],
        }
        return fallback
