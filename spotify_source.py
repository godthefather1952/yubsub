"""Spotify URL parsing and replaceable audio-provider adapter for YUBSUB.

The optional SpotMate provider uses the website's public-facing conversion flow
without Spotify developer credentials. SpotMate is an unaffiliated service:
its endpoints can change and availability/rights are not guaranteed. Disable
it by leaving YUBSUB_SPOTMATE_ENABLED unset; the YouTube workflow is unchanged.
No Spotify stream decryption or DRM bypass is implemented.
"""
import http.cookiejar
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, Request, build_opener

_SPOTIFY_ID = re.compile(r"[A-Za-z0-9]{22}")
_SUPPORTED = {"track": "single", "playlist": "playlist", "album": "album"}
_MAX_RESPONSE = 2 * 1024 * 1024
_MAX_SOURCE = max(5, int(os.getenv("MAX_SPOTIFY_SOURCE_MB", "350"))) * 1024**2


def spotify_url(value):
    """Return (canonical URL, mode), rejecting credentials, hosts and fragments."""
    try:
        parsed = urlsplit(value.strip())
        if parsed.scheme != "https" or parsed.hostname != "open.spotify.com":
            return None
        if parsed.username or parsed.password or parsed.port not in (None, 443):
            return None
        segments = [part for part in parsed.path.split("/") if part]
        if len(segments) == 3 and re.fullmatch(r"intl-[a-zA-Z-]{2,12}", segments[0]):
            segments = segments[1:]
        if len(segments) != 2 or segments[0] not in _SUPPORTED or not _SPOTIFY_ID.fullmatch(segments[1]):
            return None
        return ("https://open.spotify.com/" + "/".join(segments), _SUPPORTED[segments[0]])
    except (AttributeError, ValueError):
        return None


def enabled():
    return os.getenv("YUBSUB_SPOTMATE_ENABLED", "").strip().lower() in ("1", "true", "yes")


class _CSRFMeta(HTMLParser):
    def __init__(self):
        super().__init__()
        self.token = ""
    def handle_starttag(self, tag, attrs):
        if tag.lower() != "meta":
            return
        fields = dict(attrs)
        if fields.get("name") == "csrf-token":
            self.token = fields.get("content", "")


def _public_https(url):
    """Reject arbitrary local or internal hosts, IP literals and credentials."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Invalid HTTPS audio URL.")
    if parsed.port not in (None, 443):
        raise ValueError("Nonstandard audio ports are unsupported.")
    host = parsed.hostname.rstrip(".")
    if host.endswith((".local", ".internal", ".localhost")) or host == "localhost":
        raise ValueError("Local audio URLs are blocked.")
    try:
        ipaddress.ip_address(host)
        raise ValueError("Audio URLs cannot use IP literal hosts.")
    except ValueError as ex:
        if "Audio URLs cannot" in str(ex):
            raise
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{1,251}[A-Za-z0-9]", host):
        raise ValueError("Invalid audio host.")
    for entry in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(entry[4][0]).is_global:
            raise ValueError("Private or reserved download addresses are blocked.")
    return url


class _SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _public_https(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()[:230]


def _artist(value):
    if isinstance(value, list):
        return ", ".join(_text(x.get("name") if isinstance(x, dict) else x)
                         for x in value if x)[:230]
    if isinstance(value, dict):
        return _text(value.get("name"))
    return _text(value)


def _tracks(metadata, canonical, mode, limit):
    """Normalize provider-specific track/album/playlist payloads to our schema."""
    if not isinstance(metadata, dict):
        raise ValueError("Source returned invalid music metadata.")
    if mode == "single":
        rows = [metadata]
    else:
        group = metadata.get("tracks") or {}
        rows = group.get("items", []) if isinstance(group, dict) else group
        if not isinstance(rows, list):
            raise ValueError("Spotify track listing is unavailable.")
    entries = []
    for row in rows[:limit]:
        if not isinstance(row, dict):
            continue
        track = row.get("track") or row
        if not isinstance(track, dict):
            continue
        url = ((track.get("external_urls") or {}).get("spotify")
               if isinstance(track.get("external_urls"), dict) else None)
        raw_id = track.get("id")
        if not url and isinstance(raw_id, str) and _SPOTIFY_ID.fullmatch(raw_id):
            url = "https://open.spotify.com/track/" + raw_id
        parsed = spotify_url(url or "")
        if not parsed or parsed[1] != "single":
            if mode == "single":
                parsed = (canonical, "single")
            else:
                continue
        album = track.get("album") or {}
        album_name = _text(album.get("name")) if isinstance(album, dict) else _text(album)
        cover = album.get("images") if isinstance(album, dict) else None
        artwork = (cover[0].get("url") if isinstance(cover, list) and cover and
                   isinstance(cover[0], dict) else "")
        name = _text(track.get("name") or track.get("title"))
        if not name:
            continue
        entries.append(dict(url=parsed[0], title=name,
                            artist=_artist(track.get("artists") or track.get("artist")),
                            album=album_name, thumbnail=artwork))
    if not entries:
        raise ValueError("No usable tracks were returned by the audio provider.")
    return entries


class SpotMateProvider:
    """Optional provider; swap without changing the YUBSUB job API or interface."""
    origin = "https://spotmate.online"

    def __init__(self):
        self.opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()),
                                   _SafeRedirect())
        self.token = None

    def _send(self, path, payload=None):
        headers = {"User-Agent": "YUBSUB/0.6 (Spotify source adapter)",
                   "Accept": "application/json" if payload is not None else "text/html",
                   "Referer": self.origin + "/",
                   "Origin": self.origin}
        if payload is not None:
            if not self.token:
                raise RuntimeError("Spotify provider session was not initialized.")
            headers.update({"Content-Type": "application/json",
                            "X-CSRF-TOKEN": self.token})
        raw = json.dumps(payload).encode() if payload is not None else None
        request = Request(self.origin + path, data=raw, headers=headers,
                          method="POST" if payload is not None else "GET")
        with self.opener.open(request, timeout=20) as response:
            data = response.read(_MAX_RESPONSE + 1)
        if len(data) > _MAX_RESPONSE:
            raise ValueError("Spotify provider response was too large.")
        return data

    def connect(self):
        parser = _CSRFMeta()
        parser.feed(self._send("/").decode("utf-8", errors="replace"))
        if not parser.token:
            raise RuntimeError("Spotify provider session is unavailable.")
        self.token = parser.token

    def metadata(self, spotify_link, max_tracks=100):
        if not self.token:
            self.connect()
        details = json.loads(self._send("/getTrackData",
                                       {"spotify_url": spotify_link}))
        canonical, mode = spotify_url(spotify_link) or (None, None)
        if not canonical:
            raise ValueError("Invalid Spotify link.")
        tracks = _tracks(details, canonical, mode, max_tracks)
        return dict(title=_text(details.get("name") or details.get("title") or
                                ("Spotify Track" if mode == "single" else "Spotify Collection")),
                    mode=mode, tracks=tracks)

    def convert(self, canonical_track_url):
        if spotify_url(canonical_track_url) is None or not canonical_track_url.startswith(
                "https://open.spotify.com/track/"):
            raise ValueError("The provider only accepts individual Spotify track URLs.")
        if not self.token:
            self.connect()
        result = json.loads(self._send("/convert", {"urls": canonical_track_url}))
        if not isinstance(result, dict):
            raise RuntimeError("Provider returned invalid conversion details.")
        link = result.get("url") or result.get("download_url")
        if not isinstance(link, str) or not link.startswith("https://"):
            raise RuntimeError("Provider did not return a usable audio download.")
        return link


def fetch_audio(url, destination, stopped, max_bytes=_MAX_SOURCE):
    """Bounded HTTPS download with redirect checks and no arbitrary local paths."""
    _public_https(url)
    opener = build_opener(_SafeRedirect())
    headers = {"User-Agent": "YUBSUB/0.6", "Accept": "audio/*,application/octet-stream"}
    with opener.open(Request(url, headers=headers), timeout=30) as response:
        _public_https(response.url)
        kind = response.headers.get("Content-Type", "").lower().split(";")[0]
        if kind.startswith("text/") or kind in ("application/json", "text/html"):
            raise ValueError("Provider returned a webpage rather than audio.")
        size = int(response.headers.get("Content-Length", "0") or 0)
        if size > max_bytes:
            raise ValueError("Source audio exceeds the configured limit.")
        total = 0
        with open(destination, "wb") as out:
            while True:
                if stopped.is_set():
                    raise InterruptedError("cancelled")
                block = response.read(64 * 1024)
                if not block:
                    break
                total += len(block)
                if total > max_bytes:
                    raise ValueError("Source audio exceeded the configured limit.")
                out.write(block)
    if not total:
        raise ValueError("Provider delivered an empty audio file.")
    return total


def transcode(source, target, fmt, bitrate):
    """Reuse YUBSUB's installed FFmpeg for all output formats."""
    codec = {"mp3": ["-c:a", "libmp3lame", "-b:a", str(bitrate) + "k"],
             "flac": ["-c:a", "flac"],
             "wav": ["-c:a", "pcm_s16le"]}[fmt]
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
               "-y", "-i", str(source), "-map", "0:a:0", "-vn",
               *codec, str(target)]
    try:
        subprocess.run(command, check=True, timeout=180, capture_output=True)
    except subprocess.CalledProcessError as exc:
        raise RuntimeError("Source audio could not be converted.") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Audio conversion timed out.") from exc
    if not target.is_file() or target.stat().st_size <= 0:
        raise RuntimeError("Audio provider did not produce playable audio.")


def run_spotify_job(job, provider_factory=SpotMateProvider):
    """Independent Spotify worker; existing YouTube worker is unchanged."""
    import app as backend

    folder = Path(job["directory"])
    try:
        if not enabled():
            raise RuntimeError("Spotify audio provider is not enabled.")
        if not shutil.which("ffmpeg"):
            raise RuntimeError("FFmpeg is not installed.")
        fmt = job["format"]
        max_track = {"mp3": backend.MAX_TRACK,
                     "flac": backend.MAX_FLAC_TRACK,
                     "wav": backend.MAX_WAV_TRACK}[fmt]
        backend.update(job, status="reading")
        provider = provider_factory()
        data = provider.metadata(job["url"], backend.MAX_TRACKS)
        if data["mode"] != job["mode"]:
            raise ValueError("Spotify link does not match the selected mode.")
        entries = data["tracks"]
        title = backend.safe_name(data["title"], "Spotify collection")
        backend.update(job, status="downloading", title=title, total=len(entries))
        files = []
        total_bytes = 0
        for index, entry in enumerate(entries, 1):
            backend.check_cancel(job)
            name = backend.safe_name(entry["title"], "Track " + str(index))
            label = name if job["mode"] == "single" else f"{index:03d} - {name}"
            backend.update(job, done=index-1, current=name, track_percent=0)
            raw = folder / (label + ".source")
            output = folder / (label + "." + fmt)
            try:
                media_url = provider.convert(entry["url"])
                backend.check_cancel(job)
                fetch_audio(media_url, raw, job["stop"])
                backend.check_cancel(job)
                transcode(raw, output, fmt, job["quality"])
                backend.check_cancel(job)
                if output.stat().st_size > max_track:
                    raise ValueError("Track exceeded the output size limit.")
                if total_bytes + output.stat().st_size > backend.MAX_TOTAL:
                    output.unlink(missing_ok=True)
                    job["failed"].append(label + ": archive size limit reached")
                    break
                if job.get("metadata", True):
                    try:
                        details = {"title": name, "artist": entry["artist"],
                                   "album": entry["album"]}
                        tagged = backend.tag_audio(output, fmt, details, details)
                        with backend.LOCK:
                            job["tagged"].append(tagged)
                    except Exception as exc:
                        backend.app.logger.warning("Spotify audio tagging failed: %s", exc)
                files.append(output)
                total_bytes += output.stat().st_size
                backend.update(job, succeeded=len(files))
            except InterruptedError:
                raise
            except Exception as exc:
                backend.app.logger.warning("Spotify track failed: %s", exc)
                with backend.LOCK:
                    job["failed"].append(label + ": " + backend.readable_error(exc))
                output.unlink(missing_ok=True)
            finally:
                raw.unlink(missing_ok=True)
                backend.update(job, done=index, track_percent=0)
        backend.check_cancel(job)
        if not files:
            raise RuntimeError("No Spotify tracks could be downloaded. " +
                               (job["failed"][0] if job["failed"] else "Provider unavailable."))
        if job["mode"] == "single":
            backend.update(job, status="complete", archive=str(files[0]),
                           current="", finished=time.time(), track_percent=100)
            return
        backend.update(job, status="zipping", current="Packaging " + fmt.upper() + " files")
        archive = folder / (title + ".zip")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED, allowZip64=True) as bundle:
            for audio in files:
                backend.check_cancel(job)
                bundle.write(audio, audio.name)
            if job["failed"]:
                bundle.writestr("skipped-tracks.txt", "\n".join(job["failed"]) + "\n")
        for audio in files:
            audio.unlink(missing_ok=True)
        backend.update(job, status="complete", archive=str(archive),
                       current="", finished=time.time(), track_percent=100)
    except InterruptedError:
        backend.update(job, status="cancelled", current="", finished=time.time())
    except Exception as exc:
        backend.update(job, status="error", current="", finished=time.time(),
                       error=backend.readable_error(exc))
    finally:
        if job["status"] != "complete":
            shutil.rmtree(folder, ignore_errors=True)
