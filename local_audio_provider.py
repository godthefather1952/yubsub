"""First-party, user-controlled audio catalog for YUBSUB's recording matcher.

Only reads files inside an explicitly configured local music directory. Spotify
share links identify recordings; they never provide audio or credentials.
Metadata can be imported from a local manifest. For an individual public Spotify
track, optional official oEmbed can supply its title but NOT detailed metadata.
Spotify album/playlist track lists require a locally supplied manifest.
"""
import hashlib
import json
import os
import re
import shutil
import threading
import time
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from mutagen import File as MutagenFile

import secure_web
from music_matcher import base_title, normalize, primary_artist, isrc as valid_isrc

EXTENSIONS = {".mp3", ".flac", ".wav", ".m4a", ".ogg", ".opus", ".aif", ".aiff"}
MAX_FILES = 10000
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_COPY_BYTES = 400 * 1024 * 1024
CACHE_SECONDS = 45
_CACHE = {}
_CACHE_LOCK = threading.Lock()


def library_root():
    """Only opt-in directories. Never expose host data from Render/cloud workers."""
    if os.getenv("RENDER") or os.getenv("YUBSUB_ALLOW_REMOTE_LIBRARY"):
        return None
    raw = os.getenv("YUBSUB_LOCAL_LIBRARY_DIR", "").strip()
    if not raw:
        return None
    try:
        path = Path(raw).expanduser().resolve(strict=True)
        if path.is_dir() and path != Path.home() and path != path.parent:
            return path
    except (OSError, ValueError):
        pass
    return None


def available():
    return library_root() is not None


def _tag_value(tags, *keys):
    if not tags:
        return ""
    for key in keys:
        value = tags.get(key)
        if value is None:
            continue
        if hasattr(value, "text"):
            value = value.text
        if isinstance(value, (list, tuple)):
            value = value[0] if value else ""
        if isinstance(value, bytes):
            value = value.decode("utf-8", "replace")
        result = str(value).strip()
        if result:
            return result[:230]
    return ""


def _metadata_for_file(path):
    """Return trusted local tags, not unverified filenames as artist claims."""
    try:
        audio = MutagenFile(str(path))
        if audio is None or audio.info is None:
            return None
        duration = getattr(audio.info, "length", None)
        if not isinstance(duration, (float, int)) or not 0 < duration < 86400:
            return None
        tags = audio.tags
        name = _tag_value(tags, "title", "TITLE", "TIT2", "\u00a9nam")
        artist = _tag_value(tags, "artist", "ARTIST", "TPE1", "\u00a9ART")
        album = _tag_value(tags, "album", "ALBUM", "TALB", "\u00a9alb")
        code = _tag_value(tags, "isrc", "ISRC", "TSRC", "TXXX:ISRC",
                          "----:com.apple.iTunes:ISRC")
        if not name:
            name = path.stem[:230]
        if not artist:
            # A filename split is a *hint* only; duration/ID3 data remain real.
            parts = path.stem.split(" - ", 1)
            if len(parts) == 2:
                artist, name = parts[0][:230], parts[1][:230]
        if not artist or not name:
            return None
        return dict(title=name, artist=artist, album=album,
                    isrc=code, duration_ms=round(duration * 1000),
                    codec=path.suffix.lower().lstrip("."), source="local-library")
    except (ValueError, OSError, TypeError):
        return None


def _valid_file(path, root):
    """Never index symlink paths or files outside the opted-in root."""
    if path.is_symlink() or not path.is_file():
        return False
    try:
        return path.resolve(strict=True).is_relative_to(root)
    except (OSError, ValueError):
        return False


def _scan(root):
    rows, lookup = [], {}
    count = 0
    for basedir, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not (Path(basedir) / d).is_symlink())
        for name in sorted(names):
            path = Path(basedir) / name
            if path.suffix.lower() not in EXTENSIONS or not _valid_file(path, root):
                continue
            count += 1
            if count > MAX_FILES:
                return rows, lookup
            metadata = _metadata_for_file(path)
            if metadata is None:
                continue
            relative = path.relative_to(root).as_posix()
            candidate_id = "local:" + hashlib.sha256(relative.encode("utf-8")).hexdigest()[:32]
            metadata["id"] = candidate_id
            rows.append(metadata)
            lookup[candidate_id] = path
    return rows, lookup


def _manifest(root):
    """Manifest cannot name audio paths. It only maps Spotify URLs to metadata."""
    path = root / "yubsub-spotify.json"
    if not path.is_file() or path.is_symlink():
        return {"tracks": {}, "collections": {}}
    if path.stat().st_size > MAX_MANIFEST_BYTES:
        raise ValueError("Spotify metadata manifest is too large.")
    data = json.loads(path.read_text("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Spotify metadata manifest must be a JSON object.")
    tracks, collections = data.get("tracks", {}), data.get("collections", {})
    if not isinstance(tracks, dict) or not isinstance(collections, dict):
        raise ValueError("Spotify metadata manifest has invalid track collections.")
    return {"tracks": tracks, "collections": collections}


def _oembed_track(canonical):
    """Spotify's documented public embed metadata, without Web API credentials.

    oEmbed identifies the song but may not include an artist or duration.
    That incomplete data must never produce a trusted automatic match.
    """
    query = urlencode({"url": canonical})
    request = Request("https://open.spotify.com/oembed?" + query,
                      headers={"User-Agent": "YUBSUB/0.6", "Accept": "application/json"})
    with urlopen(request, timeout=8, context=secure_web.context()) as response:
        if response.url.split("?", 1)[0] != "https://open.spotify.com/oembed":
            raise ValueError("Unexpected Spotify metadata redirect.")
        body = response.read(65537)
    if len(body) > 65536:
        raise ValueError("Spotify metadata response too large.")
    data = json.loads(body)
    if not isinstance(data, dict) or data.get("provider_name") != "Spotify":
        raise ValueError("Invalid Spotify metadata.")
    title = str(data.get("title") or "").strip()[:230]
    if not title:
        raise ValueError("Spotify did not identify this track.")
    return {"url": canonical, "title": title, "artist": "",
            "album": "", "duration_ms": None, "isrc": "", "version": "",
            "thumbnail": str(data.get("thumbnail_url") or "")[:1024],
            "metadata_source": "spotify-oembed"}


def _normalize_track(item, canonical):
    from spotify_source import spotify_url
    if not isinstance(item, dict):
        raise ValueError("Track metadata must be an object.")
    result = {"url": canonical}
    for key in ("title", "artist", "album", "isrc", "version", "thumbnail"):
        result[key] = str(item.get(key) or "")[:230 if key != "thumbnail" else 1024]
    if not result["title"] or not result["artist"]:
        raise ValueError("Track metadata needs a title and artist.")
    try:
        duration = int(item["duration_ms"]) if item.get("duration_ms") is not None else None
    except (TypeError, ValueError):
        raise ValueError("Invalid track duration.")
    result["duration_ms"] = duration if duration is None or 0 < duration < 86400000 else None
    result["explicit"] = item.get("explicit") if isinstance(item.get("explicit"), bool) else None
    result["metadata_source"] = "user-manifest"
    return result


class LocalAudioProvider:
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir() or self.root == self.root.parent:
            raise ValueError("Music catalog must be a dedicated directory.")
        self.records, self.paths = _scan(self.root)
        self.manifest = _manifest(self.root)

    def metadata(self, link, max_tracks):
        from spotify_source import spotify_url
        parsed = spotify_url(link)
        if not parsed:
            raise ValueError("Invalid Spotify share URL.")
        canonical, mode = parsed
        tracks = self.manifest["tracks"]
        if mode == "single":
            info = tracks.get(canonical)
            if info is None:
                info = _oembed_track(canonical)
            else:
                info = _normalize_track(info, canonical)
            return {"title": info["title"], "tracks": [info]}
        info = self.manifest["collections"].get(canonical)
        if not isinstance(info, dict) or not isinstance(info.get("tracks"), list):
            raise ValueError(
                "Spotify album/playlist details need a yubsub-spotify.json track manifest.")
        result = []
        for value in info["tracks"][:max_tracks]:
            if isinstance(value, str):
                item = tracks.get(value)
                link_for_track = value
            elif isinstance(value, dict):
                link_for_track = value.get("url")
                item = value
            else:
                continue
            p = spotify_url(link_for_track) if isinstance(link_for_track, str) else None
            if not p or p[1] != "single":
                continue
            result.append(_normalize_track(item, p[0]))
        if not result:
            raise ValueError("No valid tracks found in the Spotify manifest.")
        return {"title": str(info.get("title") or "Spotify collection")[:230],
                "tracks": result}

    def search_candidates(self, track, maximum):
        """Metadata-first local search. No public search or other converter service."""
        title = base_title(track.get("title"))
        artist = primary_artist(track.get("artist"))
        code = valid_isrc(track)
        prelim = []
        for item in self.records:
            local_title = base_title(item["title"])
            if code and valid_isrc(item) == code:
                priority = 10
            else:
                left, right = set(title.split()), set(local_title.split())
                overlap = len(left & right) / max(1, len(left | right))
                ratio = SequenceMatcher(None, title, local_title).ratio()
                # A generic shared word (e.g. "Recording") is not evidence
                # that two distinct titles should be search candidates.
                if ratio < 0.72 and overlap < 0.75:
                    continue
                if not artist and title != local_title:
                    continue
                priority = ratio + 0.5 * SequenceMatcher(
                    None, artist, primary_artist(item["artist"])).ratio()
            prelim.append((priority, item))
        prelim.sort(key=lambda row: (row[0], row[1]["id"]), reverse=True)
        return [dict(metadata) for _, metadata in prelim[:min(maximum, 40)]]

    def fetch_candidate(self, candidate_id, destination, stopped):
        """Copy indexed authorized audio, never open a user-provided filesystem path."""
        if not isinstance(candidate_id, str) or candidate_id not in self.paths:
            raise ValueError("Unknown or expired local recording ID.")
        src = self.paths[candidate_id]
        if not _valid_file(src, self.root):
            raise ValueError("Audio file is missing or has moved outside the library.")
        if src.stat().st_size > MAX_COPY_BYTES:
            raise ValueError("Audio source exceeds safe copy limit.")
        dest = Path(destination)
        copied = 0
        try:
            with open(src, "rb") as input_file, open(dest, "xb") as output_file:
                while True:
                    if stopped.is_set():
                        raise InterruptedError("cancelled")
                    chunk = input_file.read(64 * 1024)
                    if not chunk:
                        break
                    copied += len(chunk)
                    if copied > MAX_COPY_BYTES:
                        raise ValueError("Audio source exceeds safe copy limit.")
                    output_file.write(chunk)
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        if not copied:
            dest.unlink(missing_ok=True)
            raise ValueError("Local recording is empty.")


def get_provider():
    root = library_root()
    if root is None:
        raise RuntimeError("Local music library is not configured.")
    stamp = time.monotonic()
    with _CACHE_LOCK:
        cached = _CACHE.get(root)
        if cached and stamp - cached[0] < CACHE_SECONDS:
            return cached[1]
        provider = LocalAudioProvider(root)
        _CACHE.clear()
        _CACHE[root] = (stamp, provider)
        return provider


def reset_cache():
    with _CACHE_LOCK:
        _CACHE.clear()
