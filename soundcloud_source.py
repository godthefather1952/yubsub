"""SoundCloud source validation and album-free authorized downloads."""
import http.client
import re
import struct
from urllib.parse import urljoin, urlsplit
from mutagen.id3 import ID3, ID3NoHeaderError
from mutagen.flac import FLAC
from mutagen.wave import WAVE

_SLUG = r"[A-Za-z0-9_-]+"
_RESERVED = {"discover", "stream", "search", "you", "charts", "upload", "settings",
             "sets", "tracks", "likes", "reposts", "albums", "popular-tracks"}

def soundcloud_url(raw, mode):
    try:
        u = urlsplit(raw.strip())
        if (u.scheme != "https" or u.hostname not in
                ("soundcloud.com", "www.soundcloud.com", "m.soundcloud.com") or
                u.username is not None or u.password is not None or u.port not in (None, 443)):
            return None
        # Discover/recommendation sets have colon-delimited slugs and use
        # the reserved "discover" uploader. Only allow the specific set route,
        # not other Discover pages, private tokens, or arbitrary paths.
        if mode == "playlist":
            discover_path = re.sub(r"%3a", ":", u.path, flags=re.IGNORECASE)
            if re.fullmatch(r"/discover/sets/[A-Za-z0-9_-][A-Za-z0-9_:-]{0,255}/?", discover_path):
                return "https://soundcloud.com" + discover_path.rstrip("/")
        pattern = rf"/({_SLUG})/sets/({_SLUG})/?" if mode == "playlist" else (
            rf"/({_SLUG})/({_SLUG})/?" if mode == "single" else "")
        m = re.fullmatch(pattern, u.path) if pattern else None
        if not m or m.group(1).lower() in _RESERVED or m.group(2).lower() in _RESERVED:
            return None
        return "https://soundcloud.com" + u.path.rstrip("/")
    except (ValueError, AttributeError):
        return None

def soundcloud_input(raw):
    """Return a canonical public URL and its mode, or a short URL and no mode."""
    for mode in ("playlist", "single"):
        canonical = soundcloud_url(raw, mode)
        if canonical:
            return canonical, mode
    try:
        u = urlsplit(raw.strip())
        if (u.scheme == "https" and u.hostname == "on.soundcloud.com" and
                u.username is None and u.password is None and u.port in (None, 443) and
                re.fullmatch(r"/[A-Za-z0-9_-]{1,128}/?", u.path)):
            return "https://on.soundcloud.com" + u.path.rstrip("/"), None
    except (ValueError, AttributeError):
        pass
    return None


def _short_redirect(url):
    # Only connect to SoundCloud's own share host. Do not let an HTTP library
    # follow redirects to arbitrary hosts or internal network addresses.
    conn = http.client.HTTPSConnection("on.soundcloud.com", timeout=5)
    try:
        conn.request("GET", urlsplit(url).path, headers={
            "User-Agent": "Mozilla/5.0", "Accept": "text/html"})
        response = conn.getresponse()
        if response.status in (301, 302, 303, 307, 308):
            return response.getheader("Location")
        return None
    finally:
        conn.close()


def resolve_soundcloud_input(raw):
    """Resolve at most three share redirects; stop at a validated public URL."""
    match = soundcloud_input(raw)
    seen = set()
    for _ in range(4):
        if not match:
            break
        link, mode = match
        if mode:
            return link, mode
        if link in seen or len(seen) >= 3:
            break
        seen.add(link)
        try:
            location = _short_redirect(link)
            match = soundcloud_input(urljoin(link, location)) if location else None
        except (OSError, http.client.HTTPException, ValueError):
            break
    raise ValueError("Could not open this SoundCloud share link. Try the full public track or playlist URL.")


def soundcloud_track_url(entry):
    for key in ("webpage_url", "url"):
        canonical = soundcloud_url(entry.get(key) or "", "single")
        if canonical:
            return canonical
    track_id = str(entry.get("id") or "")
    if re.fullmatch(r"[0-9]{1,20}", track_id):
        return "https://api.soundcloud.com/tracks/" + track_id
    for key in ("url", "webpage_url"):
        m = re.fullmatch(r"https://api(?:-v2)?\.soundcloud\.com/tracks/([0-9]{1,20})", str(entry.get(key) or ""))
        if m:
            return "https://api.soundcloud.com/tracks/" + m.group(1)
    return None

def soundcloud_options(**extra):
    return dict(quiet=True, no_warnings=True, no_color=True, socket_timeout=25,
                retries=2, fragment_retries=2, extractor_retries=1, **extra)

def _clear_riff_album(path):
    # Strip FFmpeg's RIFF LIST/INFO album field without changing audio bytes.
    with open(path, "r+b") as f:
        header = f.read(12)
        if len(header) != 12 or header[:4] != b"RIFF" or header[8:] != b"WAVE":
            raise ValueError("Unsupported WAV container")
        limit = min(struct.unpack_from("<I", header, 4)[0] + 8, f.seek(0, 2))
        pos = 12
        while pos + 8 <= limit:
            f.seek(pos)
            name, size = struct.unpack("<4sI", f.read(8))
            end = pos + 8 + size
            if end > limit:
                raise ValueError("Invalid WAV chunk")
            if name == b"LIST" and size >= 4 and f.read(4) == b"INFO":
                sub = pos + 12
                while sub + 8 <= end:
                    f.seek(sub)
                    field, length = struct.unpack("<4sI", f.read(8))
                    next_sub = sub + 8 + length + (length & 1)
                    if next_sub > end:
                        raise ValueError("Invalid WAV INFO chunk")
                    if field == b"IPRD":
                        f.seek(sub)
                        f.write(b"JUNK")
                    sub = next_sub
            pos = end + (size & 1)

def clear_album(path, audio_format):
    """Remove Album without transcoding or deleting other metadata."""
    if audio_format == "mp3":
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            return
        tags.delall("TALB")
        tags.save(path, v1=0, v2_version=3)
    elif audio_format == "flac":
        audio = FLAC(path)
        if "album" in audio:
            del audio["album"]
            audio.save()
    elif audio_format == "wav":
        audio = WAVE(path)
        if audio.tags is not None:
            audio.tags.delall("TALB")
            audio.save()
        _clear_riff_album(path)
    else:
        raise ValueError("Unsupported audio format")
