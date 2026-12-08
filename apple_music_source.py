"""Public Apple Music link and track-list reader for YUBSUB.

Apple Music is a *metadata* source, never an audio extraction source. The
recording matcher and audio processing are independent and must only process
recordings users have permission to save.

Uses public page data for playlists and Apple's documented, credential-free
iTunes Search/Lookup API for catalog songs and albums. No MusicKit tokens,
Apple account credentials, page JavaScript, or protected media are accessed.
"""
import json
import re
from html.parser import HTMLParser
from threading import Lock
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

from music_matcher import base_title, normalize, similar

_APPLE_HOST = "music.apple.com"
_MAX_HTML = 5 * 1024 * 1024
_MAX_JSON = 2 * 1024 * 1024
_ID = re.compile(r"\d{4,20}\Z")
_PLAYLIST_ID = re.compile(r"(?:pl|p)\.[A-Za-z0-9_-]+\Z")
_COUNTRY = re.compile(r"[a-zA-Z]{2}\Z")


def apple_music_url(link):
    """Return (canonical_url, single|album|playlist) for a public share link."""
    try:
        u = urlsplit(str(link).strip())
        if (u.scheme != "https" or u.hostname != _APPLE_HOST
                or u.username or u.password or u.port not in (None, 443)):
            return None
        parts = [part for part in u.path.split("/") if part]
        if len(parts) < 3 or not _COUNTRY.fullmatch(parts[0]):
            return None
        country, kind = parts[0].lower(), parts[1]
        ident = parts[-1]
        if kind == "playlist" and _PLAYLIST_ID.fullmatch(ident):
            return "https://" + _APPLE_HOST + "/" + "/".join(
                [country] + parts[1:]), "playlist"
        if kind in ("album", "song") and _ID.fullmatch(ident):
            query = parse_qs(u.query, keep_blank_values=False)
            song_id = (query.get("i") or [""])[0]
            if kind == "song" or song_id:
                if song_id and not _ID.fullmatch(song_id):
                    return None
                return ("https://" + _APPLE_HOST + "/" +
                        "/".join([country] + parts[1:]) +
                        (("?i=" + song_id) if song_id else ""), "single")
            return "https://" + _APPLE_HOST + "/" + "/".join(
                [country] + parts[1:]), "album"
    except (ValueError, AttributeError, TypeError):
        return None
    return None


def _country(link):
    return urlsplit(link).path.strip("/").split("/")[0].lower()


def _request(url, host, limit):
    """Block arbitrary hosts and redirects before parsing remote metadata."""
    target = urlsplit(url)
    if target.scheme != "https" or target.hostname != host:
        raise ValueError("Untrusted Apple metadata URL")
    request = Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; YUBSUB metadata reader)",
        "Accept-Language": "en-US,en;q=0.8",
        "Accept": "application/json,text/html",
    })
    with urlopen(request, timeout=12) as response:
        redirected = urlsplit(response.geturl())
        if redirected.scheme != "https" or redirected.hostname != host:
            raise ValueError("Unexpected Apple metadata redirect")
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Apple metadata response is too large")
    return data


def _lookup(ident, country, *, album=False):
    """Documented public iTunes lookup: song and album metadata only."""
    if not _ID.fullmatch(str(ident)) or not _COUNTRY.fullmatch(country):
        raise ValueError("Invalid Apple catalog identifier")
    query = {"id": str(ident), "country": country, "entity": "song", "limit": "200" if album else "2"}
    payload = _request("https://itunes.apple.com/lookup?" + urlencode(query),
                       "itunes.apple.com", _MAX_JSON)
    result = json.loads(payload)
    return result.get("results", []) if isinstance(result, dict) else []


def _clean(v):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:230]


def _duration(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        n = int(v)
        return n if n > 1000 else n * 1000 if n > 0 else None
    if isinstance(v, str):
        if v.isdecimal():
            return _duration(int(v))
        parts = v.strip().split(":")
        if 2 <= len(parts) <= 3 and all(p.isdecimal() for p in parts):
            seconds = 0
            for p in parts:
                seconds = seconds * 60 + int(p)
            return seconds * 1000
    return None


def _art(url):
    """Keep only directly supplied Apple artwork URLs (no playlist art)."""
    if not isinstance(url, str):
        return ""
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not re.fullmatch(r"is\d+-ssl\.mzstatic\.com", host):
        return ""
    # Apple page JSON exposes an artwork template; turn it into a static
    # rendition only after the host is checked. No arbitrary URL rewriting.
    url = url.replace("{w}x{h}bb.{f}", "600x600bb.jpg")
    return url[:1024] if "{" not in url else ""


def _itunes_track(item, country):
    if not isinstance(item, dict) or item.get("wrapperType") != "track":
        return None
    ident = item.get("trackId")
    if item.get("kind") not in (None, "song") or not _ID.fullmatch(str(ident)):
        return None
    title, artist = _clean(item.get("trackName")), _clean(item.get("artistName"))
    if not title or not artist:
        return None
    return {
        "url": f"https://music.apple.com/{country}/song/{ident}",
        "title": title, "artist": artist, "album": _clean(item.get("collectionName")),
        "duration_ms": _duration(item.get("trackTimeMillis")),
        "thumbnail": _art(item.get("artworkUrl100")),
        "track_number": item.get("trackNumber"),
        "release_date": _clean(item.get("releaseDate")),
        "isrc": _clean(item.get("isrc")),
        "metadata_source": "apple-public",
    }


class _ServerData(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("id") == "serialized-server-data":
            self.active = True

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self.active = False


def _track_id(item):
    for v in (item.get("playParams"), item.get("playParameters"), item):
        if not isinstance(v, dict):
            continue
        for key in ("id", "adamId", "songId", "trackId"):
            raw = str(v.get(key) or "")
            if _ID.fullmatch(raw):
                return raw
    for key in ("url", "href"):
        link = item.get(key)
        if isinstance(link, str):
            u = urlsplit(link)
            value = (parse_qs(u.query).get("i") or [""])[0]
            if _ID.fullmatch(value):
                return value
            if _ID.fullmatch(u.path.rstrip("/").split("/")[-1]):
                return u.path.rstrip("/").split("/")[-1]
    match = re.search(r"(\d{8,20})", str(item.get("id") or ""))
    return match.group(1) if match else ""


def _playlist_item(item, country, index, playlist_id):
    if not isinstance(item, dict):
        return None
    title = _clean(item.get("title") or item.get("name"))
    credits = item.get("subtitleLinks") or []
    artist = _clean(item.get("artistName") or (
        ", ".join(str(c.get("title")) for c in credits
                  if isinstance(c, dict) and c.get("title"))
        if isinstance(credits, list) else ""))
    if not title or not artist:
        return None
    # The server also renders non-track cards; only accept a track-shaped row.
    ident = _track_id(item)
    kind = str(item.get("type") or item.get("id") or "").lower()
    if not ident and "track" not in kind and "song" not in kind and "duration" not in item:
        return None
    links = item.get("tertiaryLinks") or []
    album = _clean(links[0].get("title")) if (isinstance(links, list) and links
             and isinstance(links[0], dict)) else _clean(item.get("albumName"))
    cover = item.get("artwork") or {}
    if isinstance(cover, dict):
        cover = cover.get("url") or (cover.get("dictionary") or {}).get("url") or ""
    return {
        "url": f"https://music.apple.com/{country}/song/{ident}" if ident else
               f"apple-track:{playlist_id}:{index}",
        "title": title, "artist": artist, "album": album,
        "duration_ms": _duration(item.get("duration")),
        "thumbnail": _art(cover),
        "track_number": item.get("trackNumber"),
        "metadata_source": "apple-public",
    }


def _parse_playlist_page(html, canonical, maximum):
    parser = _ServerData()
    parser.feed(html)
    if not parser.parts:
        raise ValueError("Apple Music did not expose a public tracklist")
    payload = json.loads("".join(parser.parts))
    pages = payload if isinstance(payload, list) else [payload]
    country = _country(canonical)
    playlist_id = urlsplit(canonical).path.rstrip("/").split("/")[-1]
    def sections_from(node):
        # Apple currently wraps the useful page data in multiple data/list
        # envelopes. Walk these only; never traverse individual media items.
        if isinstance(node, list):
            for entry in node:
                yield from sections_from(entry)
        elif isinstance(node, dict):
            if isinstance(node.get("sections"), list):
                yield node
            else:
                yield from sections_from(node.get("data"))

    for data in sections_from(pages):
        seo = ((data.get("seoData") or {}).get("schemaContent") or {})
        title = _clean(seo.get("name") or data.get("title"))
        sections = data.get("sections") or []
        if not title and sections:
            first = (sections[0].get("items") or []) if isinstance(sections[0], dict) else []
            if first and isinstance(first[0], dict):
                title = _clean(first[0].get("title"))
        title = title or "Apple Music playlist"
        for section in sections:
            if not isinstance(section, dict):
                continue
            raw = section.get("items") or []
            if not isinstance(raw, list):
                continue
            tracks = []
            for idx, item in enumerate(raw):
                row = _playlist_item(item, country, idx, playlist_id)
                if row:
                    tracks.append(row)
                if len(tracks) >= maximum:
                    break
            if tracks:
                return {"title": title, "tracks": tracks}
    raise ValueError("Apple Music playlist is private or has no accessible tracklist")


class AppleMusicProvider:
    """Public Apple metadata adapter + YUBSUB's existing authorized YouTube matcher."""
    def __init__(self):
        from spotify_online_provider import YoutubeMatchProvider
        self._source = YoutubeMatchProvider()
        self._cache = {}
        self._cache_lock = Lock()

    def metadata(self, link, max_tracks):
        parsed = apple_music_url(link)
        if not parsed:
            raise ValueError("Invalid Apple Music URL")
        canonical, mode = parsed
        country = _country(canonical)
        if mode == "playlist":
            html = _request(canonical, _APPLE_HOST, _MAX_HTML).decode("utf-8", "replace")
            return _parse_playlist_page(html, canonical, max_tracks)
        u = urlsplit(canonical)
        ident = (parse_qs(u.query).get("i") or [""])[0] or u.path.rstrip("/").split("/")[-1]
        result = _lookup(ident, country, album=mode == "album")
        tracks = [_itunes_track(item, country) for item in result]
        tracks = [item for item in tracks if item][:max_tracks]
        if mode == "single":
            tracks = [item for item in tracks if item["url"].endswith("/" + ident)]
        if not tracks:
            raise ValueError("Apple catalog link has no accessible tracks")
        album_title = next((_clean(item.get("collectionName"))
             for item in result if isinstance(item, dict) and item.get("wrapperType") == "collection"), "")
        return {"title": tracks[0]["title"] if mode == "single" else
                album_title or tracks[0]["album"] or "Apple Music album",
                "tracks": tracks}

    def resolve_track(self, track):
        """Enrich track-specific album/art using its catalog ID when missing."""
        url = str(track.get("url") or "")
        parsed = apple_music_url(url)
        if not parsed or parsed[1] != "single":
            return track
        ident = parsed[0].split("?", 1)[0].rstrip("/").split("/")[-1]
        if not _ID.fullmatch(ident):
            return track
        if track.get("thumbnail") and track.get("album"):
            return track
        key = (ident, normalize(track.get("title")), normalize(track.get("artist")))
        with self._cache_lock:
            cached = self._cache.get(key)
        if cached is not None:
            return {**track, **cached}
        try:
            values = _lookup(ident, _country(url))
            candidate = next((_itunes_track(item, _country(url)) for item in values
                              if isinstance(item, dict) and str(item.get("trackId")) == ident), None)
            if (candidate and similar(base_title(candidate["title"]),
                                      base_title(track["title"])) >= .85 and
                    normalize(candidate["artist"]) == normalize(track["artist"])):
                fields = {k: candidate[k] for k in
                          ("album", "thumbnail", "release_date", "isrc", "track_number")
                          if candidate.get(k)}
                with self._cache_lock:
                    self._cache[key] = fields
                return {**track, **fields}
        except (ValueError, OSError, json.JSONDecodeError):
            pass
        return track

    def search_candidates(self, track, max_candidates):
        candidates = self._source.search_candidates(track, max_candidates)
        self.last_search_diagnostics = getattr(self._source, "last_search_diagnostics", None)
        return candidates

    def fetch_candidate(self, candidate_id, destination, stopped):
        return self._source.fetch_candidate(candidate_id, destination, stopped)


def normalize_apple_preview(data, canonical, mode, maximum):
    if not isinstance(data, dict) or not isinstance(data.get("tracks"), list):
        raise ValueError("Apple Music returned malformed metadata")
    result = []
    for item in data["tracks"][:maximum]:
        if not isinstance(item, dict) or not item.get("title") or not item.get("artist"):
            continue
        result.append({
            "url": str(item.get("url") or "")[:300],
            "title": _clean(item.get("title")), "artist": _clean(item.get("artist")),
            "album": _clean(item.get("album")),
            "thumbnail": _art(item.get("thumbnail")),
            "duration_ms": _duration(item.get("duration_ms")),
            "metadata_source": "apple-public",
            "release_date": _clean(item.get("release_date")),
            "track_number": item.get("track_number"),
            "isrc": _clean(item.get("isrc")),
        })
    if not result or (mode == "single" and len(result) != 1):
        raise ValueError("Apple Music returned no valid song metadata")
    return {"title": _clean(data.get("title")) or "Apple Music",
            "mode": mode, "tracks": result}
