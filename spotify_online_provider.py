"""YUBSUB's self-operated Spotify-link -> YouTube recording matching source.

No SpotMate, paid converter endpoint, Spotify developer token, or local library.
Spotify is used for PUBLIC *metadata only*. Audio originates from independently
available YouTube results via YUBSUB's existing yt-dlp dependency.
Downloading is permitted only for audio the user is authorized to save.
"""
import json
import os
import re
from threading import Lock
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote_plus
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import yt_dlp

from music_matcher import base_title, normalize, primary_artist, similar, rank_matches
from ytmusic_catalog import catalog_candidates

_SPOTIFY_ID = re.compile(r"[A-Za-z0-9]{22}\Z")
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}\Z")
_META_LIMIT = 3 * 1024 * 1024
_AUDIO_LIMIT = 350 * 1024 * 1024
_MAX_SEARCH = 15
_LABELS = re.compile(
    r"\s*[\(\[]\s*(?:official\s+)?(?:audio|music\s+video|video|lyric(?:s)?(?:\s+video)?|"
    r"visualizer|official\s+visualizer)\s*[\)\]]\s*$", re.I
)


class _NextPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.recording = False
        self.parts = []

    def handle_starttag(self, name, attrs):
        fields = dict(attrs)
        if name == "script" and fields.get("id") == "__NEXT_DATA__":
            self.recording = True

    def handle_data(self, data):
        if self.recording:
            self.parts.append(data)

    def handle_endtag(self, name):
        if name == "script":
            self.recording = False


def _read_https(url, allowed_path, limit=_META_LIMIT):
    parsed_host = "https://open.spotify.com" + allowed_path
    if not url.startswith(parsed_host):
        raise ValueError("Unsupported Spotify metadata address.")
    request = Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; YUBSUB/0.6)",
        "Accept": "text/html,application/json",
    })
    with urlopen(request, timeout=16) as response:
        # Never follow a Spotify metadata redirect to an arbitrary host.
        if response.url.split("?", 1)[0] != url.split("?", 1)[0]:
            raise ValueError("Unexpected Spotify redirect.")
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError("Spotify metadata page is too large.")
    return body


def parse_embed(html_text):
    """Parse first-party Spotify embed JSON, not executable page JavaScript."""
    parser = _NextPage()
    parser.feed(html_text)
    if not parser.parts:
        raise ValueError("Public Spotify embed metadata could not be read.")
    data = json.loads("".join(parser.parts))
    entity = (((data.get("props") or {}).get("pageProps") or {}).get("state") or {}).get("data") or {}
    entity = entity.get("entity")
    if not isinstance(entity, dict):
        raise ValueError("Spotify did not include a usable music entity.")
    return entity


def _artist(artists):
    if isinstance(artists, str):
        return artists.strip()[:230]
    if isinstance(artists, dict):
        return str(artists.get("name") or "").strip()[:230]
    if isinstance(artists, list):
        # The primary artist is our strongest cross-platform identification
        # signal. Secondary credits are handled by normalized title/version.
        first = artists[0] if artists else ""
        return str(first.get("name") if isinstance(first, dict) else first).strip()[:230]
    return ""


def _cover(entity):
    """Use a track's release art rather than a playlist's generic cover."""
    for candidate in (entity, entity.get("album") or {}, entity.get("albumOfTrack") or {}):
        if not isinstance(candidate, dict):
            continue
        cover = candidate.get("coverArt") or candidate.get("images") or {}
        sources = cover.get("sources", []) if isinstance(cover, dict) else cover
        if isinstance(sources, list):
            for item in sources:
                if isinstance(item, dict) and item.get("url"):
                    return str(item["url"])[:1024]
        thumbnail = candidate.get("thumbnail_url") or candidate.get("image")
        if isinstance(thumbnail, str) and thumbnail.startswith("https://"):
            return thumbnail[:1024]
    return ""


def _album_name(entity):
    for key in ("album", "albumOfTrack", "release"):
        value = entity.get(key)
        if isinstance(value, dict):
            name = value.get("name") or value.get("title")
            if name:
                return str(name).strip()[:230]
        if isinstance(value, str) and value.strip():
            return value.strip()[:230]
    return str(entity.get("albumName") or "").strip()[:230]


def _song(item, canonical, album="", cover=""):
    title = str(item.get("name") or item.get("title") or "").strip()[:230]
    artist = _artist(item.get("artists") or item.get("artist") or item.get("subtitle"))
    duration = item.get("duration") if item.get("duration") is not None else item.get("durationMs")
    try:
        duration_ms = int(duration) if duration is not None else None
        if duration_ms is not None and not 0 < duration_ms < 86400000:
            duration_ms = None
    except (ValueError, TypeError, OverflowError):
        duration_ms = None
    explicit = item.get("isExplicit")
    if not isinstance(explicit, bool):
        explicit = item.get("explicit")
    return {
        "url": canonical, "title": title, "artist": artist,
        "album": _album_name(item) or album,
        "duration_ms": duration_ms, "explicit": explicit if isinstance(explicit, bool) else None,
        "thumbnail": _cover(item) or cover,
        "isrc": str(item.get("isrc") or "")[:25],
        "track_number": item.get("trackNumber") or item.get("track_number"),
        "release_date": item.get("releaseDate") or item.get("release_date"),
        "metadata_source": "spotify-embed" if artist else "spotify-oembed",
    }


def parse_entity(entity, link, mode, maximum):
    from spotify_source import spotify_url
    cover = _cover(entity)
    if mode == "single":
        song = _song(entity, link, album=_album_name(entity), cover=cover)
        if not song["title"]:
            raise ValueError("Spotify song has no title.")
        return {"title": song["title"], "tracks": [song]}

    rows = entity.get("trackList") or []
    if not isinstance(rows, list):
        raise ValueError("Spotify returned an unsupported track list.")
    album = str(entity.get("name") or "")[:230] if mode == "album" else ""
    result = []
    for row in rows[:maximum]:
        if not isinstance(row, dict):
            continue
        uri = row.get("uri") or row.get("id") or ""
        matched = re.fullmatch(r"spotify:track:([A-Za-z0-9]{22})", str(uri))
        if matched:
            song_url = "https://open.spotify.com/track/" + matched.group(1)
        elif isinstance(uri, str) and (parsed := spotify_url(uri)) and parsed[1] == "single":
            song_url = parsed[0]
        else:
            continue
        # A playlist's cover represents the *collection*, never the release
        # containing this song. Look up each song's own Spotify track art.
        song = _song(row, song_url, album=album,
                     cover=cover if mode == "album" else "")
        if mode == "playlist" and song["thumbnail"] == cover:
            # A playlist row can repeat the collection image as if it were
            # per-track art. Only the resolved track/album cover may survive.
            song["thumbnail"] = ""
        if song["title"] and song["artist"]:
            result.append(song)
    if not result:
        raise ValueError(
            "Could not read this Spotify album or playlist. Try a single song link.")
    return {"title": str(entity.get("name") or "Spotify collection")[:230],
            "tracks": result}


def _oembed(canonical):
    from spotify_source import spotify_url
    parsed = spotify_url(canonical)
    if not parsed or parsed[1] != "single":
        raise ValueError("Only individual tracks can use the metadata fallback.")
    url = "https://open.spotify.com/oembed?" + urlencode({"url": canonical})
    data = json.loads(_read_https(url, "/oembed", limit=128 * 1024))
    if not isinstance(data, dict) or data.get("provider_name") != "Spotify":
        raise ValueError("Spotify could not identify this track.")
    title = str(data.get("title") or "")[:230]
    if not title:
        raise ValueError("Spotify did not provide a track name.")
    return {"title": title, "tracks": [{
        "url": canonical, "title": title, "artist": "", "album": "",
        "duration_ms": None, "isrc": "", "thumbnail": str(
            data.get("thumbnail_url") or "")[:1024],
        "metadata_source": "spotify-oembed",
    }]}


def _clean_youtube_title(title, reference_artist):
    """Identify a credited artist from common YouTube title conventions.

    The uploader name alone is never proof of the recording artist.
    Support both Artist - Song and Song - Artist without taking another
    artist's upload as the desired recording.
    """
    title = _LABELS.sub("", str(title or "").strip()).strip()
    splits = re.split(r"\s+[-–—]\s+", title, maxsplit=1)
    if len(splits) == 2 and reference_artist:
        artist_key = normalize(reference_artist)
        if normalize(splits[0]) == artist_key:
            return splits[1], splits[0]
        if normalize(splits[1]) == artist_key:
            return splits[0], splits[1]
    return title, ""


def _youtube_candidate(raw, artist):
    if not isinstance(raw, dict):
        return None
    video_id = raw.get("id")
    if not isinstance(video_id, str) or not _VIDEO_ID.fullmatch(video_id):
        return None
    title, parsed_artist = _clean_youtube_title(raw.get("title"), artist)
    channel = str(raw.get("channel") or raw.get("uploader") or "")
    channel_artist = re.sub(r"\s*-\s*Topic$", "", channel, flags=re.I)
    if channel_artist.lower().endswith("vevo"):
        channel_artist = channel_artist[:-4]
    trusted_artist = ""
    if parsed_artist:
        trusted_artist = parsed_artist
    elif artist and normalize(channel_artist) == normalize(artist):
        trusted_artist = artist
    elif artist and raw.get("artist") and normalize(raw["artist"]) == normalize(artist):
        trusted_artist = artist
    elif not artist and channel.endswith(" - Topic") and channel_artist:
        trusted_artist = channel_artist
    # Never infer the desired performer merely because a search query
    # mentioned their name; uploads without matching evidence are excluded.
    if not trusted_artist:
        return None
    duration = raw.get("duration")
    try:
        duration_ms = round(float(duration) * 1000) if duration is not None else None
    except (ValueError, TypeError):
        duration_ms = None
    if duration_ms is not None and (duration_ms <= 0 or duration_ms > 86400000):
        duration_ms = None
    return {
        "id": "yt:" + video_id, "title": title[:230],
        "artist": trusted_artist[:230], "album": "",
        "duration_ms": duration_ms, "codec": "",
        "source": "YouTube", "channel": channel[:230],
    }


def _enrich_playlist_track(track):
    """Resolve each song's own release metadata; never use playlist cover art.

    On failed Spotify metadata fetch, leave the existing per-song fields.
    The tagger can use a separately verified release-art fallback.
    """
    url = track["url"]
    ident = url.rsplit("/", 1)[-1]
    if not _SPOTIFY_ID.fullmatch(ident):
        return track
    embed_url = "https://open.spotify.com/embed/track/" + ident
    try:
        entity = parse_embed(
            _read_https(embed_url, "/embed/").decode("utf-8", "replace"))
        details = parse_entity(entity, url, "single", 1)["tracks"][0]
    except (ValueError, OSError, TypeError, KeyError, json.JSONDecodeError):
        # Public Spotify embed HTML may change. Official public oEmbed still
        # supplies a per-track thumbnail even if album fields are unavailable.
        try:
            details = _oembed(url)["tracks"][0]
        except (ValueError, OSError, TypeError, KeyError, json.JSONDecodeError):
            return track
    # A changed embed template can accidentally return a collection page.
    # Never attach its cover to a different song.
    if details.get("title") and similar(base_title(details["title"]),
                                         base_title(track["title"])) < .85:
        return track
    if not details.get("thumbnail"):
        # Public Spotify oEmbed may expose a cover even when the embed entity
        # omits image data. Request it for this exact track ID, not the playlist.
        try:
            fallback = _oembed(url)["tracks"][0]
            title = normalize(base_title(track["title"]))
            oembed_title = normalize(base_title(fallback["title"]))
            if (title and (title in oembed_title or oembed_title in title)
                    and fallback.get("thumbnail")):
                details["thumbnail"] = fallback["thumbnail"]
        except (ValueError, OSError, TypeError, KeyError, json.JSONDecodeError):
            pass
    result = dict(track)
    for key in ("album", "thumbnail", "release_date", "track_number", "isrc"):
        if details.get(key):
            result[key] = details[key]
    if details.get("artist"):
        result["artist"] = details["artist"]
    if details.get("title"):
        result["title"] = details["title"]
    return result


class YoutubeMatchProvider:
    """First-party metadata + yt-dlp matching; no proprietary downloader API."""
    def __init__(self):
        self.eligible_ids = set()
        self._track_metadata_cache = {}
        self._track_metadata_lock = Lock()

    def _cached_playlist_track(self, track):
        """Reuse track metadata by Spotify ID across repeated playlist entries."""
        track_id = track["url"].rsplit("/", 1)[-1]
        with self._track_metadata_lock:
            cached = self._track_metadata_cache.get(track_id)
        if cached is not None:
            return dict(cached)
        enriched = _enrich_playlist_track(track)
        # Don't indefinitely cache a transient Spotify network failure.
        if enriched != track:
            with self._track_metadata_lock:
                self._track_metadata_cache[track_id] = dict(enriched)
        return enriched

    def resolve_track(self, track):
        """Resolve one Spotify ID's album details; failures never abort audio.

        The download worker prefetches these with four bounded workers and
        waits for every item as it is downloaded, without a global deadline.
        """
        return self._cached_playlist_track(track)

    def metadata(self, link, max_tracks):
        from spotify_source import spotify_url
        parsed = spotify_url(link)
        if not parsed:
            raise ValueError("Invalid Spotify link.")
        canonical, mode = parsed
        ident = canonical.rsplit("/", 1)[-1]
        if not _SPOTIFY_ID.fullmatch(ident):
            raise ValueError("Invalid Spotify identifier.")
        embed = "https://open.spotify.com/embed/" + (
            "track" if mode == "single" else mode) + "/" + ident
        try:
            entity = parse_embed(_read_https(embed, "/embed/").decode("utf-8", "replace"))
            result = parse_entity(entity, canonical, mode, max_tracks)
            # Keep playlist previews fast: individual album lookups happen
            # during the download worker, rather than waiting 48 seconds and
            # silently skipping later tracks in a long playlist.
            return result
        except (ValueError, OSError, json.JSONDecodeError):
            # Public oEmbed is an official fallback for individual tracks.
            if mode == "single":
                return _oembed(canonical)
            raise

    def search_candidates(self, track, max_candidates):
        """Discover via YouTube Music's Songs and Videos tabs AND regular YouTube.

        Preserve low-confidence YouTube Music discoveries for *manual review*,
        never automatically infer artist identity from the user's query.
        """
        title = str(track.get("title") or "").strip()
        artist = str(track.get("artist") or "").strip()
        if not title:
            return []
        terms = (artist + " " + title).strip()
        searches = [
            ("music_songs", "https://music.youtube.com/search?q=" + quote_plus(terms) + "#songs"),
            ("music_videos", "https://music.youtube.com/search?q=" + quote_plus(terms) + "#videos"),
            ("youtube", "ytsearch15:" + terms),
            ("youtube", "ytsearch15:" + terms + " official audio"),
            ("youtube", "ytsearch15:" + title + " " + artist + " topic"),
        ]
        from app import yt_options
        options = yt_options(skip_download=True, extract_flat="in_playlist",
                             ignoreerrors=True, playlistend=20, socket_timeout=18)
        self.eligible_ids.clear()
        diagnostics = {"queries": 0, "raw_results": 0,
                       "verified_candidates": 0, "errors": 0,
                       "detail_checks": 0, "music_results": 0,
                       "review_candidates": 0}
        output, seen, unresolved = [], set(), []
        cap = min(40, max(1, int(max_candidates)))
        # Search YouTube Music's actual Songs catalog first. Unlike flat
        # yt-dlp results, this exposes artist credits and song duration so
        # compatible recordings can be selected without a review prompt.
        catalog = catalog_candidates(track, min(cap, 24))
        for row in catalog:
            if row["id"] not in seen:
                output.append(row)
                seen.add(row["id"])
                self.eligible_ids.add(row["id"])
        diagnostics["music_catalog_candidates"] = len(catalog)
        # Fast path: once YouTube Music has independently confirmed the
        # credited song, don't spend five additional YouTube searches only to
        # collect uncredited duplicates and create an artificial score tie.
        if catalog and rank_matches(track, catalog)["status"] == "auto":
            diagnostics["verified_candidates"] = len(output)
            diagnostics["review_candidates"] = 0
            self.last_search_diagnostics = diagnostics
            return output

        def consider(raw, from_music=False):
            if not isinstance(raw, dict):
                return None
            vid = raw.get("id")
            if not isinstance(vid, str) or not _VIDEO_ID.fullmatch(vid):
                return None
            verified = _youtube_candidate(raw, artist)
            if verified:
                return verified
            # Music discovery is evidence that a video might be the recording,
            # not proof of performer. Offer high-title-confidence matches for
            # manual selection only, never automatic download.
            if not from_music or not artist:
                return None
            raw_title = str(raw.get("track") or raw.get("title") or "")
            title_key = base_title(title)
            clean_title, _ = _clean_youtube_title(raw_title, artist)
            if max(similar(title_key, base_title(clean_title)),
                   similar(title_key, base_title(raw_title))) < .90:
                return None
            duration = raw.get("duration")
            try:
                duration_ms = round(float(duration) * 1000) if duration is not None else None
            except (ValueError, TypeError, OverflowError):
                duration_ms = None
            original_ms = track.get("duration_ms")
            if duration_ms and original_ms:
                try:
                    if abs(duration_ms - int(original_ms)) > max(12000, int(original_ms) * .06):
                        return None
                except (ValueError, TypeError):
                    pass
            return {"id": "yt:" + vid, "title": clean_title[:230],
                    "artist": artist[:230], "album": "", "duration_ms": duration_ms,
                    "source": "YouTube Music", "review_only": True}

        with yt_dlp.YoutubeDL(options) as downloader:
            for kind, query in searches:
                diagnostics["queries"] += 1
                try:
                    listing = downloader.extract_info(query, download=False)
                except Exception:
                    diagnostics["errors"] += 1
                    continue
                rows = listing.get("entries") if isinstance(listing, dict) else None
                for raw in rows or []:
                    diagnostics["raw_results"] += 1
                    if kind.startswith("music"):
                        diagnostics["music_results"] += 1
                    candidate = consider(raw, kind.startswith("music"))
                    if candidate and candidate["id"] not in seen:
                        seen.add(candidate["id"])
                        output.append(candidate)
                        self.eligible_ids.add(candidate["id"])
                    elif candidate and not candidate.get("review_only"):
                        # A later verified artist credit upgrades a previously
                        # unverified music result for the same video.
                        for i, previous in enumerate(output):
                            if previous["id"] == candidate["id"] and previous.get("review_only"):
                                output[i] = candidate
                                break
                    elif isinstance(raw, dict) and _VIDEO_ID.fullmatch(str(raw.get("id") or "")):
                        # Rank likely song hits instead of only looking at
                        # whichever six happen to appear first in the search.
                        proposed = str(raw.get("title") or "")
                        score = max(similar(base_title(title), base_title(proposed)),
                                    .95 if base_title(title) in base_title(proposed)
                                    and base_title(title) else 0)
                        unresolved.append((score, raw["id"], kind.startswith("music")))
                    if len(output) >= cap:
                        break
                if len(output) >= cap:
                    break
            for _, vid, from_music in sorted(unresolved, reverse=True):
                if len(output) >= cap or diagnostics["detail_checks"] >= 12:
                    break
                if "yt:" + vid in seen:
                    continue
                diagnostics["detail_checks"] += 1
                try:
                    detail = downloader.extract_info(
                        "https://www.youtube.com/watch?v=" + vid, download=False)
                    if not isinstance(detail, dict):
                        continue
                    detailed = dict(detail, id=vid)
                    song = detailed.get("track")
                    if song and normalize(song) == normalize(title):
                        detailed["title"] = str(song)
                    candidate = consider(detailed, from_music)
                    if candidate and candidate["id"] not in seen:
                        seen.add(candidate["id"])
                        output.append(candidate)
                        self.eligible_ids.add(candidate["id"])
                except Exception:
                    diagnostics["errors"] += 1
        diagnostics["verified_candidates"] = len(output)
        diagnostics["review_candidates"] = sum(bool(x.get("review_only")) for x in output)
        self.last_search_diagnostics = diagnostics
        return output

    def fetch_candidate(self, candidate_id, destination, stopped):
        if not isinstance(candidate_id, str) or candidate_id not in self.eligible_ids:
            raise ValueError("Recording was not verified in this search.")
        video_id = candidate_id.removeprefix("yt:")
        if not _VIDEO_ID.fullmatch(video_id):
            raise ValueError("Invalid audio recording identifier.")
        path = Path(destination)
        if path.exists():
            raise ValueError("Target output already exists.")
        template = str(path) + ".%(ext)s"
        def progress(info):
            if stopped.is_set():
                raise InterruptedError("Audio download cancelled.")
        from app import yt_options, download_video, player_response_error
        options = yt_options(
            format="bestaudio/best", outtmpl=template, noplaylist=True,
            max_filesize=_AUDIO_LIMIT, socket_timeout=25,
            retries=3, fragment_retries=3, progress_hooks=[progress],
            overwrites=False,
        )
        try:
            if stopped.is_set():
                raise InterruptedError("Audio download cancelled.")
            try:
                download_video(video_id, options)
            except InterruptedError:
                raise
            except Exception as exc:
                if not player_response_error(exc):
                    raise
                alternate = dict(options, extractor_args={
                    "youtube": {"player_client": ["web", "mweb", "tv"]}
                })
                download_video(video_id, alternate)
            produced = [f for f in path.parent.glob(path.name + ".*")
                        if f.is_file() and not f.is_symlink()
                        and f.suffix.lower() not in (".part", ".ytdl")]
            if len(produced) != 1:
                raise RuntimeError("The audio source did not produce one track.")
            if not 0 < produced[0].stat().st_size <= _AUDIO_LIMIT:
                raise RuntimeError("The matching audio source exceeded the size limit.")
            produced[0].replace(path)
        finally:
            for file in path.parent.glob(path.name + ".*"):
                if file.is_file() and not file.is_symlink():
                    file.unlink(missing_ok=True)
