"""YUBSUB's self-operated Spotify-link -> YouTube recording matching source.

No SpotMate, paid converter endpoint, Spotify developer token, or local library.
Spotify is used for PUBLIC *metadata only*. Audio originates from independently
available YouTube results via YUBSUB's existing yt-dlp dependency.
Downloading is permitted only for audio the user is authorized to save.
"""
import json
import os
import re
import unicodedata
from threading import Lock
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import yt_dlp

import secure_web
from music_matcher import (base_title, normalize, primary_artist, similar,
                           rank_online_matches, MAX_CANDIDATES, MAX_ONLINE_CANDIDATES,
                           version_tags, seconds, TAGS)

_SPOTIFY_ID = re.compile(r"[A-Za-z0-9]{22}\Z")
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}\Z")
_META_LIMIT = 3 * 1024 * 1024
_AUDIO_LIMIT = 350 * 1024 * 1024
_MAX_SEARCH = 15
_LABELS = re.compile(
    r"(?:\s*[\(\[]\s*(?:official\s+)?(?:audio|music\s+video|video|mv|"
    r"lyric(?:s)?(?:\s+video)?|visuali[sz]er)\s*[\)\]]|\s+[-–—]\s+"
    r"official\s+(?:audio|music\s+video|video|mv|visuali[sz]er))\s*$", re.I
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
    with urlopen(request, timeout=16, context=secure_web.context()) as response:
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


def _artist_credits(value):
    # Never split a textual artist name on commas or ampersands.
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(name for item in value[:12] if (name := _artist(item))))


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


def _album_text(value):
    if not isinstance(value, str):
        return ""
    value = value.strip()
    # An album identifier or URL is not an album name.
    if not value or value.startswith(("https://", "http://", "spotify:")):
        return ""
    return value[:230]


def _album_name(entity):
    for key in ("album", "albumOfTrack", "release", "inAlbum"):
        value = entity.get(key)
        if isinstance(value, dict):
            for obj in (value, value.get("data")):
                if isinstance(obj, dict) and (name := _album_text(obj.get("name") or obj.get("title"))):
                    return name
        elif isinstance(value, str):
            if (name := _album_text(value)) and not _SPOTIFY_ID.fullmatch(name):
                return name
    for key in ("albumName", "album_name", "albumTitle"):
        if name := _album_text(entity.get(key)):
            return name
    return ""


def _spotify_album_link(value):
    from spotify_source import spotify_url
    if not isinstance(value, str):
        return ""
    value = value.strip()
    matched = re.fullmatch(r"(?:spotify:album:)?([A-Za-z0-9]{22})", value)
    if matched:
        return "https://open.spotify.com/album/" + matched.group(1)
    parsed = spotify_url(value)
    return parsed[0] if parsed and parsed[1] == "album" else ""


def _album_link(entity):
    for field in ("album", "albumOfTrack", "release", "inAlbum", "albumUri", "albumId", "albumUrl"):
        value = entity.get(field)
        if isinstance(value, dict):
            for obj in (value, value.get("data")):
                if isinstance(obj, dict):
                    for key in ("uri", "url", "@id", "id"):
                        if link := _spotify_album_link(obj.get(key)):
                            return link
        elif link := _spotify_album_link(value):
            return link
    return ""


class _TrackPage(HTMLParser):
    """Read explicit structured public track metadata; never execute scripts."""
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.canonical = ""
        self.scripts = []
        self._parts = None

    def handle_starttag(self, name, attrs):
        fields = dict(attrs)
        if name == "meta":
            key = fields.get("property") or fields.get("name")
            if key and fields.get("content"):
                self.meta.setdefault(key.lower(), fields["content"])
        elif name == "link" and fields.get("rel", "").lower() == "canonical":
            self.canonical = fields.get("href", "")
        elif name == "script" and fields.get("type", "").lower() == "application/ld+json":
            self._parts = []

    def handle_data(self, data):
        if self._parts is not None:
            self._parts.append(data)

    def handle_endtag(self, name):
        if name == "script" and self._parts is not None:
            self.scripts.append("".join(self._parts))
            self._parts = None


def _track_page_album(html, track):
    from spotify_source import spotify_url
    parser = _TrackPage()
    parser.feed(html)
    canonical = track["url"]
    verified = any((parsed := spotify_url(url)) and parsed == (canonical, "single")
                   for url in (parser.canonical, parser.meta.get("og:url", "")))
    # JSON-LD MusicRecording entities can contain an exact MusicAlbum name or
    # an album identifier. Reject unrelated recording nodes and collection data.
    for script in parser.scripts:
        try:
            nodes = [json.loads(script)]
        except (ValueError, TypeError):
            continue
        for _ in range(200):
            if not nodes:
                break
            node = nodes.pop()
            if isinstance(node, list):
                nodes.extend(node[:100])
                continue
            if not isinstance(node, dict):
                continue
            if "@graph" in node:
                nodes.append(node["@graph"])
            types = node.get("@type") or []
            if isinstance(types, str):
                types = [types]
            if "MusicRecording" not in types:
                continue
            identifier = node.get("url") or node.get("@id")
            node_verified = False
            if identifier and isinstance(identifier, str):
                parsed = spotify_url(identifier)
                if parsed:
                    if parsed != (canonical, "single"):
                        continue
                    node_verified = True
                elif identifier.startswith("spotify:track:"):
                    if identifier.rsplit(":", 1)[-1] != canonical.rsplit("/", 1)[-1]:
                        continue
                    node_verified = True
            if not (verified or node_verified):
                continue
            if not node.get("name") or similar(base_title(node["name"]), base_title(track.get("title"))) < .85:
                continue
            if name := _album_name(node):
                return name, ""
            if link := _album_link(node):
                return "", link
    if verified:
        # The Open Graph music:album field is an album link, not a title.
        return (_album_text(parser.meta.get("music:album:name")),
                _spotify_album_link(parser.meta.get("music:album")))
    return "", ""


def _album_from_link(link):
    link = _spotify_album_link(link)
    if not link:
        return ""
    album_id = link.rsplit("/", 1)[-1]
    try:
        entity = parse_embed(_read_https("https://open.spotify.com/embed/album/" + album_id,
                                         "/embed/").decode("utf-8", "replace"))
        kind = entity.get("type") or entity.get("__typename")
        if kind and str(kind).casefold() != "album":
            return ""
        value = entity.get("uri") or entity.get("id")
        if value and (actual := _spotify_album_link(str(value))) and actual != link:
            return ""
        return _album_text(entity.get("name") or entity.get("title"))
    except (ValueError, OSError, TypeError, KeyError, json.JSONDecodeError):
        # First-party oEmbed can expose the album title if the embed is absent.
        try:
            url = "https://open.spotify.com/oembed?" + urlencode({"url": link})
            data = json.loads(_read_https(url, "/oembed", limit=128 * 1024))
            if isinstance(data, dict) and data.get("provider_name") == "Spotify":
                return _album_text(data.get("title"))
        except (ValueError, OSError, TypeError, KeyError, json.JSONDecodeError):
            pass
    return ""


def _song(item, canonical, album="", cover=""):
    title = str(item.get("name") or item.get("title") or "").strip()[:230]
    artist = _artist(item.get("artists") or item.get("artist") or item.get("subtitle"))
    duration = item.get("duration") if item.get("duration") is not None else item.get("durationMs")
    if isinstance(duration, dict):
        duration = duration.get("totalMilliseconds") or duration.get("milliseconds")
    try:
        duration_ms = int(duration) if duration is not None else None
        if duration_ms is not None and not 0 < duration_ms < 86400000:
            duration_ms = None
    except (ValueError, TypeError, OverflowError):
        duration_ms = None
    explicit = item.get("isExplicit")
    if not isinstance(explicit, bool):
        explicit = item.get("explicit")
    credits = _artist_credits(item.get("artists"))
    album_link = _album_link(item)
    return {
        "url": canonical, "title": title, "artist": artist,
        **({"artist_credits": credits} if credits else {}),
        **({"album_url": album_link} if album_link else {}),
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


def _same_artist(left, right):
    a, b = primary_artist(left), primary_artist(right)
    return bool(a and b and a == b)


def _clean_youtube_title(title, reference_artist):
    title = unicodedata.normalize("NFKC", str(title or "")).translate(str.maketrans("【】", "[]")).strip()
    while (cleaned := _LABELS.sub("", title).strip()) != title:
        title = cleaned
    # Preserve version descriptors. Split only an artist prefix corroborated
    # by the reference, including explicit guest credits and Unicode names.
    splits = re.split(r"\s+[-–—|]\s+|\s*:\s+", title, maxsplit=1)
    if len(splits) == 2:
        if not reference_artist or _same_artist(splits[0], reference_artist):
            return splits[1], splits[0]
        if _same_artist(splits[1], reference_artist):
            return splits[0], splits[1]
    bracket = re.match(r"^\[([^\]]+)\]\s*(.+)$", title)
    if bracket and _same_artist(bracket.group(1), reference_artist):
        return bracket.group(2), bracket.group(1)
    return title, ""


def _youtube_candidate(raw, artist):
    if not isinstance(raw, dict):
        return None
    video_id = raw.get("id")
    if not isinstance(video_id, str) or not _VIDEO_ID.fullmatch(video_id):
        return None
    title, parsed_artist = _clean_youtube_title(raw.get("title"), artist)
    channel = str(raw.get("channel") or raw.get("uploader") or "")
    channel_artist = re.sub(r"\s*-\s*Topic$|\s+Official(?:\s+Artist\s+Channel)?$",
                            "", channel, flags=re.I)
    if channel_artist.lower().endswith("vevo"):
        channel_artist = channel_artist[:-4]
    raw_credits = _artist_credits(raw.get("artists"))
    credited = next((name for name in raw_credits if _same_artist(name, artist)),
                    _artist(raw.get("artists") or raw.get("artist")))
    trusted_artist = ""
    # If the source supplies an explicit conflicting credit, never relabel it
    # as the requested artist, even if the video title looks similar.
    if artist and credited and not _same_artist(credited, artist):
        # A textual multi-artist credit can include collaborators. Accept
        # that format only with independent channel/prefix corroboration.
        first_credit = re.split(r"\s*(?:,|&|\+)\s*|\s+x\s+", credited, maxsplit=1, flags=re.I)
        if (len(first_credit) != 2 or not _same_artist(first_credit[0], artist)
                or not (parsed_artist or _same_artist(channel_artist, artist))):
            return None
    if parsed_artist:
        trusted_artist = parsed_artist
    elif _same_artist(channel_artist, artist) or _same_artist(credited, artist):
        trusted_artist = artist
        # Collaborative upload prefix: cut it only when the (already verified)
        # primary artist is followed by a clear credit delimiter.
        split = re.split(r"\s+[-–—]\s+", title, maxsplit=1)
        if len(split) == 2:
            prefix = re.split(r"\s*(?:,|&|\+)\s*|\s+x\s+", split[0], maxsplit=1, flags=re.I)
            if len(prefix) == 2 and _same_artist(prefix[0], artist):
                title = split[1]
    elif not artist and channel.endswith(" - Topic") and channel_artist:
        trusted_artist = channel_artist
    if not trusted_artist:
        return None
    # Full extractor results sometimes supply an unambiguous catalog track
    # title independently of the decorated video title. Never hide a version
    # conflict declared by the actual video.
    structured_title = raw.get("track")
    if (isinstance(structured_title, str) and _same_artist(credited, artist)
            and not (version_tags(title) - version_tags(structured_title))
            and not ({k for k, rule in TAGS.items() if rule.search(normalize(title))}
                     - {k for k, rule in TAGS.items() if rule.search(normalize(structured_title))})):
        title = structured_title
    try:
        duration = raw.get("duration")
        duration_ms = round(float(duration) * 1000) if duration is not None else None
    except (ValueError, TypeError, OverflowError):
        duration_ms = None
    if duration_ms is not None and (duration_ms <= 0 or duration_ms > 86400000):
        duration_ms = None
    return {
        "id": "yt:" + video_id, "title": title[:230],
        "artist": trusted_artist[:230], "album": str(raw.get("album") or "")[:230],
        "duration_ms": duration_ms, "codec": "",
        "isrc": str(raw.get("isrc") or "")[:25],
        "explicit": raw.get("explicit") if isinstance(raw.get("explicit"), bool) else None,
        "source": "YouTube", "channel": channel[:230],
    }


def _candidate_for_track(raw, track):
    artist = str(track.get("artist") or "")
    credits = track.get("artist_credits") or []
    names = [artist] + [name for name in credits[:12] if isinstance(name, str)]
    for name in dict.fromkeys(names):
        candidate = _youtube_candidate(raw, name)
        if candidate:
            return candidate
    return None


def _diagnostic_row(raw):
    """Only public music metadata; never copy extractor URLs, cookies or keys."""
    return {"id": str(raw.get("id") or "")[:20],
            "title": str(raw.get("title") or "")[:230],
            "channel": str(raw.get("channel") or raw.get("uploader") or "")[:230],
            "artist": _artist(raw.get("artists") or raw.get("artist")),
            "track": str(raw.get("track") or "")[:230],
            "duration_seconds": seconds({"duration_seconds": raw.get("duration")})}


def _detail_priority(raw, track):
    """Shortlist metadata-only lookups, never authorize a download here."""
    if not isinstance(raw, dict) or not _VIDEO_ID.fullmatch(str(raw.get("id") or "")):
        return None
    title = str(raw.get("title") or "")
    wanted = base_title(track.get("title"))
    visible = base_title(title)
    if not wanted or not visible:
        return None
    # Exclude clearly incompatible durations before expensive lookups.
    reference_duration = seconds(track)
    raw_duration = seconds({"duration_seconds": raw.get("duration")})
    if reference_duration is not None and raw_duration is not None:
        if abs(reference_duration - raw_duration) > max(12, .06 * reference_duration):
            return None
    # A title that includes the requested track as a complete word sequence
    # is worth inspecting; metadata verification still happens after lookup.
    contained = (" " + wanted + " ") in (" " + visible + " ")
    similarity = similar(wanted, visible)
    if contained or similarity >= .65:
        return (int(contained), similarity)
    return None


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
    for key in ("album", "album_url", "thumbnail", "release_date", "track_number", "isrc"):
        if details.get(key):
            result[key] = details[key]
    if details.get("artist"):
        result["artist"] = details["artist"]
    if details.get("artist_credits"):
        result["artist_credits"] = details["artist_credits"]
    if details.get("title"):
        result["title"] = details["title"]
    # A per-track Spotify entity is more authoritative than its playlist row.
    if details.get("duration_ms"):
        result["duration_ms"] = details["duration_ms"]
    if isinstance(details.get("explicit"), bool):
        result["explicit"] = details["explicit"]
    return result


class YoutubeMatchProvider:
    """First-party metadata + yt-dlp matching; no proprietary downloader API."""
    def __init__(self):
        self.eligible_ids = set()
        self._search_reason = ""
        self.match_diagnostics = {}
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

    def rank_candidates(self, track, candidates):
        result = rank_online_matches(track, candidates)
        self.match_diagnostics["ranked"] = rank_online_matches(
            track, candidates, limit=MAX_ONLINE_CANDIDATES)["candidates"]
        if not candidates and self._search_reason:
            result["reason"] = self._search_reason
        return result

    def search_more(self, track):
        candidates = self.search_candidates(track, MAX_CANDIDATES, exhaustive=True)
        return self.rank_candidates(track, candidates)

    def search_candidates(self, track, max_candidates, exhaustive=False):
        title, artist = str(track.get("title") or ""), str(track.get("artist") or "")
        self.eligible_ids.clear()
        self._search_reason = ""
        self.match_diagnostics = {"queries": [], "results": [], "detail_results": []}
        if not title or max_candidates <= 0:
            return []
        maximum = min(MAX_CANDIDATES, max_candidates)
        original = (artist + " " + title).strip()
        # Preserve the original query variants before adding a Topic fallback.
        # Four bounded searches, then verify the best candidates.
        collaborators = [name for name in track.get("artist_credits", [])
                         if isinstance(name, str) and not _same_artist(name, artist)]
        topic_query = ((collaborators[0] if collaborators else artist) + " "
                       + base_title(title) + " topic").strip()
        simplified = (primary_artist(artist) + " " + base_title(title)).strip()
        legacy_query = (simplified if normalize(simplified) != normalize(original)
                        else (title + " " + artist).strip())
        queries = list(dict.fromkeys([
            original + " official audio", original, legacy_query, topic_query,
        ]))
        from app import yt_options
        output, seen, raw_results = [], set(), {}
        raw_count, search_errors = 0, 0
        for index, query in enumerate(queries):
            count = min(_MAX_SEARCH if index < 2 else 10, maximum)
            query_report = {"query": query, "results": 0}
            self.match_diagnostics["queries"].append(query_report)
            options = yt_options(skip_download=True, extract_flat="in_playlist",
                                 ignoreerrors=True, playlistend=count, socket_timeout=18)
            try:
                with yt_dlp.YoutubeDL(options) as downloader:
                    listing = downloader.extract_info(
                        "ytsearch" + str(count) + ":" + query, download=False)
                    results = list(listing.get("entries") or []) if isinstance(listing, dict) else []
            except (yt_dlp.utils.DownloadError, OSError):
                search_errors += 1
                query_report["unavailable"] = True
                continue
            query_report["results"] = len(results[:count])
            for raw in results[:count]:
                if not isinstance(raw, dict):
                    continue
                raw_count += 1
                if _VIDEO_ID.fullmatch(str(raw.get("id") or "")):
                    raw_results.setdefault(raw["id"], raw)
                parsed = _candidate_for_track(raw, track)
                if parsed and parsed["id"] not in seen:
                    output.append(parsed)
                    seen.add(parsed["id"])
            if artist:
                best = rank_online_matches(track, output).get("best")
                if (not exhaustive and best and best["match_stage"] == 1 and
                        (best["isrc_exact"] or (best["duration_gap"] is not None
                         and best["duration_gap"] <= 3.5))):
                    break
            elif output and not exhaustive:
                # Preserve the existing title-only oEmbed behavior.
                break
        # Flat search entries often omit artist and track metadata. Query at
        # most four promising individual videos without downloading audio,
        # and re-rank only the verified results. Do not penalize easy matches.
        decision = rank_online_matches(track, output) if artist else {}
        if artist and decision.get("status") != "auto":
            shortlist = [(priority, video_id) for video_id, raw in raw_results.items()
                         if (priority := _detail_priority(raw, track)) is not None]
            shortlist.sort(reverse=True)
            for _, video_id in shortlist[:4]:
                try:
                    options = yt_options(skip_download=True, noplaylist=True,
                                         extract_flat=False, ignoreerrors=True,
                                         socket_timeout=12, retries=1, extractor_retries=0)
                    with yt_dlp.YoutubeDL(options) as downloader:
                        detail = downloader.extract_info(
                            "https://www.youtube.com/watch?v=" + video_id, download=False)
                except (yt_dlp.utils.DownloadError, OSError):
                    continue
                if not isinstance(detail, dict) or detail.get("id") != video_id:
                    continue
                self.match_diagnostics["detail_results"].append(_diagnostic_row(detail))
                parsed = _candidate_for_track(detail, track)
                output = [row for row in output if row["id"] != "yt:" + video_id]
                if parsed:
                    # Put enriched results first so the 40-row rank cap
                    # cannot drop a recovered recording.
                    output.insert(0, parsed)
                decision = rank_online_matches(track, output)
                if decision.get("status") == "auto":
                    break
        self.match_diagnostics["results"] = [_diagnostic_row(raw) for raw in raw_results.values()]
        if not output:
            self._search_reason = ("Search returned no results" if not raw_count else
                                   "Search results lacked matching artist evidence")
            if search_errors and not raw_count:
                self._search_reason = "Audio search unavailable or returned no results"
        if artist:
            self.match_diagnostics["all_ranked"] = rank_online_matches(
                track, output, limit=MAX_ONLINE_CANDIDATES)["candidates"]
        if artist and len(output) > maximum:
            ranked = rank_online_matches(track, output, limit=maximum)
            ids = {row["id"] for row in ranked["candidates"]}
            output = [row for row in output if row["id"] in ids]
        output = output[:maximum]
        self.eligible_ids.update(row["id"] for row in output)
        return output

    def resolve_album(self, track, selected):
        """Recover missing album names from first-party Spotify release metadata.

        A verified catalog release from the selected recording is the last
        resort; never use a playlist, uploader or video title as the album.
        """
        if track.get("album"):
            return track
        album = _album_from_link(track.get("album_url"))
        if not album:
            from spotify_source import spotify_url
            parsed = spotify_url(track.get("url", ""))
            if parsed and parsed[1] == "single":
                try:
                    page = _read_https(parsed[0], "/track/").decode("utf-8", "replace")
                    album, link = _track_page_album(page, track)
                    if not album and link:
                        album = _album_from_link(link)
                except (ValueError, OSError, TypeError, KeyError, json.JSONDecodeError):
                    pass
        if album:
            return dict(track, album=album, album_source="spotify-release")
        # For a recording that passed the matcher, the structured music
        # fields can identify its release even when Spotify omits this data.
        # This is not a claim that the two platforms use the same edition.
        candidate_id = selected.get("id", "")
        video_id = candidate_id.removeprefix("yt:")
        if (candidate_id not in self.eligible_ids or not _VIDEO_ID.fullmatch(video_id)
                or selected.get("match_stage") not in (1, 2)):
            return track
        try:
            from app import yt_options
            options = yt_options(skip_download=True, noplaylist=True, extract_flat=False,
                                 ignoreerrors=True, socket_timeout=12, retries=1, extractor_retries=0)
            with yt_dlp.YoutubeDL(options) as downloader:
                detail = downloader.extract_info(
                    "https://www.youtube.com/watch?v=" + video_id, download=False)
            if not isinstance(detail, dict) or detail.get("id") != video_id:
                return track
            candidate = _candidate_for_track(detail, track)
            structured_title = detail.get("track") or (candidate or {}).get("title")
            credited = _artist(detail.get("artists") or detail.get("artist"))
            credits = [track.get("artist")] + list(track.get("artist_credits") or [])
            if (not candidate or not structured_title or not credited
                    or not any(_same_artist(credited, name) for name in credits)
                    or base_title(structured_title) != base_title(track.get("title"))):
                return track
            best = rank_online_matches(track, [candidate]).get("best")
            if (best and best["match_stage"] in (1, 2) and best["duration_gap"] is not None
                    and best["duration_gap"] <= 3.5):
                if album := _album_text(detail.get("album")):
                    return dict(track, album=album, album_source="verified-audio-catalog")
        except (yt_dlp.utils.DownloadError, OSError, ValueError, TypeError):
            pass
        return track

    def fetch_candidate(self, candidate_id, destination, stopped):
        if not isinstance(candidate_id, str) or candidate_id not in self.eligible_ids:
            raise ValueError("Recording was not verified in this search.")
        video_id = candidate_id.removeprefix("yt:")
        if not _VIDEO_ID.fullmatch(video_id):
            raise ValueError("Invalid audio recording identifier.")
        path = Path(destination)
        if path.exists():
            raise ValueError("Target output already exists.")
        # yt-dlp interprets percent signs in templates, and pathlib.glob
        # interprets brackets as patterns. Treat the user's filename literally.
        template = str(path).replace("%", "%%") + ".%(ext)s"
        def produced_files():
            return [f for f in path.parent.iterdir()
                    if f.name.startswith(path.name + ".")
                    and f.is_file() and not f.is_symlink()]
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
            produced = [f for f in produced_files()
                        if f.suffix.lower() not in (".part", ".ytdl")]
            if len(produced) != 1:
                raise RuntimeError("The audio source did not produce one track.")
            if not 0 < produced[0].stat().st_size <= _AUDIO_LIMIT:
                raise RuntimeError("The matching audio source exceeded the size limit.")
            produced[0].replace(path)
        finally:
            for file in produced_files():
                file.unlink(missing_ok=True)
