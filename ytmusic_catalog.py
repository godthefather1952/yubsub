"""YouTube Music public catalog discovery for automatic recording matching.

Search records explicitly identify the credited artist, unlike flat YouTube
video listings. The catalog is metadata-only: actual audio remains yt-dlp.
Nothing here approves a download without downstream recording checks.
"""
import re
from music_matcher import base_title, primary_artist, similar

_VIDEO = re.compile(r"[A-Za-z0-9_-]{11}\Z")


def _milliseconds(row):
    duration = row.get("duration_seconds")
    if isinstance(duration, (int, float)) and 0 < duration < 86400:
        return round(duration * 1000)
    value = row.get("duration")
    if not isinstance(value, str):
        return None
    parts = value.split(":")
    if len(parts) not in (2, 3) or not all(part.isdigit() for part in parts):
        return None
    seconds = 0
    for item in parts:
        seconds = seconds * 60 + int(item)
    return seconds * 1000 if 0 < seconds < 86400 else None


def catalog_candidates(track, max_candidates, client_factory=None):
    """Return artist-credited YouTube Music songs/videos, without guessing artists.

    Falls back to ordinary YouTube search if the public catalog is unavailable.
    Only true Songs-section records carry catalog_song and may receive the
    high-evidence automatic approval rule in music_matcher.py.
    """
    title = str(track.get("title") or "").strip()
    artist = str(track.get("artist") or "").strip()
    if not title or not artist:
        return []
    if client_factory is None:
        try:
            from ytmusicapi import YTMusic
        except ImportError:
            return []
        client_factory = YTMusic
    try:
        client = client_factory()
    except Exception:
        return []
    limit = max(1, min(int(max_candidates), 40))
    query = (artist + " " + title).strip()
    out, seen = [], set()
    for category in ("songs", "videos"):
        try:
            rows = client.search(query, filter=category, limit=min(limit, 20),
                                 ignore_spelling=True)
        except Exception:
            continue
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or row.get("resultType") not in ("song", "video"):
                continue
            video_id = row.get("videoId")
            if not isinstance(video_id, str) or not _VIDEO.fullmatch(video_id):
                continue
            raw_artists = row.get("artists")
            if not isinstance(raw_artists, list):
                continue
            credits = [str(a["name"]).strip() for a in raw_artists
                       if isinstance(a, dict) and isinstance(a.get("name"), str)
                       and a["name"].strip()]
            if not credits:
                continue
            song_title = str(row.get("title") or "").strip()
            # Use real catalog credits, not the user's expected artist.
            if (similar(base_title(title), base_title(song_title)) < .70 or
                    similar(primary_artist(artist), primary_artist(credits[0])) < .63):
                continue
            duration = _milliseconds(row)
            album = row.get("album")
            album_name = str(album.get("name") or "") if isinstance(album, dict) else ""
            # Keep an exact multi-artist credit when Apple identifies the
            # same collaboration; otherwise compare the primary credited
            # performer without penalizing extra guest artists.
            full_credits = ", ".join(credits)
            comparison = full_credits if similar(
                primary_artist(artist), primary_artist(full_credits)) >= .90 else credits[0]
            candidate = {
                "id": "yt:" + video_id, "title": song_title[:230],
                "artist": comparison[:230], "album": album_name[:230],
                "duration_ms": duration,
                "source": "YouTube Music",
                "catalog_song": category == "songs" and row["resultType"] == "song",
                "catalog_video": category == "videos",
            }
            if isinstance(row.get("isExplicit"), bool):
                candidate["explicit"] = row["isExplicit"]
            if candidate["id"] not in seen:
                out.append(candidate)
                seen.add(candidate["id"])
            elif candidate["catalog_song"]:
                for i, prior in enumerate(out):
                    if prior["id"] == candidate["id"]:
                        out[i] = candidate
                        break
            if len(out) >= limit:
                break
        if len(out) >= limit:
            break
    return out
