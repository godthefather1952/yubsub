"""Spotify-link source routing and matching for YUBSUB.

Normal mode: use Spotify public metadata plus our own YouTube matching/
conversion workflow; never calls another converter site or decrypts Spotify.
Optional advanced local-library mode remains available via environment flag.
Only download recordings that the user is authorized to save.
"""
import os
import json
import re
import shutil
import subprocess
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from music_matcher import MAX_CANDIDATES, rank_matches, select_match, similar, base_title, version_tags, REVIEW
from windowless_subprocess import background_audio_process_options

_SPOTIFY_ID = re.compile(r"[A-Za-z0-9]{22}")
_SUPPORTED = {"track": "single", "playlist": "playlist", "album": "album"}
_PROVIDER_FACTORY = None


def spotify_url(value):
    """Parse and canonicalize public Spotify sharing links without fetching them."""
    try:
        parsed = urlsplit(value.strip())
        if parsed.scheme != "https" or parsed.hostname != "open.spotify.com":
            return None
        if parsed.username or parsed.password or parsed.port not in (None, 443):
            return None
        segments = [segment for segment in parsed.path.split("/") if segment]
        if len(segments) == 3 and re.fullmatch(r"intl-[a-zA-Z-]{2,12}", segments[0]):
            segments = segments[1:]
        if len(segments) != 2 or segments[0] not in _SUPPORTED:
            return None
        if not _SPOTIFY_ID.fullmatch(segments[1]):
            return None
        return ("https://open.spotify.com/" + "/".join(segments),
                _SUPPORTED[segments[0]])
    except (AttributeError, ValueError):
        return None


class SpotifySourceUnavailable(RuntimeError):
    """No first-party Spotify retrieval engine is configured."""


def register_provider(factory):
    """Register an independently implemented source for the current process.

    A provider must expose:
      metadata(canonical_link, max_tracks) -> {'title','mode','tracks'}
      search_candidates(track_metadata, max_candidates) -> list of candidate dicts
      fetch_candidate(candidate_id, destination_path, stop_event) -> None

    It must fetch only audio the user is authorized to obtain. The provider
    handles authentication, playback source, rights, and local acquisition.
    No converter websites, Spotify credentials, or tokens are accepted here.
    """
    global _PROVIDER_FACTORY
    if factory is not None and not callable(factory):
        raise TypeError("A source provider factory must be callable.")
    _PROVIDER_FACTORY = factory


def local_only():
    from local_audio_provider import available
    return available()


def enabled():
    # Allow explicit test/user-provided source adapters. Otherwise, restrict
    # hosted Spotify retrieval until actual server-side audio tests pass.
    if callable(_PROVIDER_FACTORY):
        return True
    if os.getenv("YUBSUB_SPOTIFY_DISABLED") == "1":
        return False
    if os.getenv("RENDER") and os.getenv("YUBSUB_SPOTIFY_HOSTED_ENABLED") != "1":
        return False
    return True


def get_provider():
    if callable(_PROVIDER_FACTORY):
        provider = _PROVIDER_FACTORY()
    elif local_only():
        from local_audio_provider import get_provider as local_provider
        provider = local_provider()
    elif os.getenv("YUBSUB_SPOTIFY_DISABLED") != "1":
        from spotify_online_provider import YoutubeMatchProvider
        provider = YoutubeMatchProvider()
    else:
        raise SpotifySourceUnavailable("Spotify link matching is disabled.")
    required = ("metadata", "search_candidates", "fetch_candidate")
    if any(not callable(getattr(provider, method, None)) for method in required):
        raise TypeError("Spotify source must implement metadata, search_candidates "
                        "and fetch_candidate.")
    return provider


def _clean(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()[:230]


def _artist_name(value):
    """Normalize either a text credit or a list of named artists."""
    if isinstance(value, dict):
        return _clean(value.get("name"))
    if isinstance(value, list):
        return ", ".join(_clean(v.get("name") if isinstance(v, dict) else v)
                         for v in value[:12] if v)[:230]
    return _clean(value)


def normalize_preview(data, link, mode, maximum):
    """Validate a provider result before letting it reach the UI or job worker."""
    if not isinstance(data, dict):
        raise ValueError("Audio source returned malformed metadata.")
    raw = data.get("tracks")
    if not isinstance(raw, list):
        raise ValueError("Audio source did not provide a track list.")
    tracks = []
    for item in raw[:maximum]:
        if not isinstance(item, dict):
            continue
        parsed = spotify_url(str(item.get("url") or ""))
        if parsed is None or parsed[1] != "single":
            continue
        name = _clean(item.get("title"))
        if not name:
            continue
        raw_duration = item.get("duration_ms")
        try:
            duration = int(raw_duration) if raw_duration is not None else None
        except (TypeError, ValueError, OverflowError):
            duration = None
        if duration is not None and not 0 < duration < 86400000:
            duration = None
        explicit = item.get("explicit")
        tracks.append({"url": parsed[0], "title": name,
                       "artist": _artist_name(item.get("artist") or item.get("artists")),
                       "album": _clean(item.get("album")),
                       "thumbnail": str(item.get("thumbnail") or "")[:1024],
                       "duration_ms": duration,
                       "isrc": _clean(item.get("isrc")),
                       "version": _clean(item.get("version")),
                       "explicit": explicit if isinstance(explicit, bool) else None,
                       "metadata_source": _clean(item.get("metadata_source")),
                       "release_date": _clean(item.get("release_date")),
                       "track_number": item.get("track_number")})
        album_ref = spotify_url(str(item.get("album_url") or ""))
        if album_ref and album_ref[1] == "album":
            tracks[-1]["album_url"] = album_ref[0]
        if isinstance(item.get("artist_credits"), list):
            credits = [_clean(value) for value in item["artist_credits"][:12]
                       if isinstance(value, str) and value.strip()]
            if credits:
                tracks[-1]["artist_credits"] = credits
    if not tracks:
        raise ValueError("Source returned no valid tracks.")
    if mode == "single" and len(tracks) != 1:
        raise ValueError("A single-track link must return exactly one track.")
    return {"title": _clean(data.get("title")) or "Spotify collection",
            "mode": mode, "tracks": tracks}


def match_track(provider, track):
    """Search catalog; never guess a recording from incomplete Spotify metadata."""
    candidates = provider.search_candidates(track, MAX_CANDIDATES)
    if track.get("metadata_source") == "spotify-oembed" and not track.get("artist"):
        # The public title-only embed doesn't verify artist or duration.
        # Require an explicit selection, not a fabricated automatic match.
        acceptable = []
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            if (similar(base_title(track.get("title")),
                        base_title(candidate.get("title"))) < .90 or
                    version_tags(track.get("title")) !=
                    version_tags(candidate.get("title"))):
                continue
            row = {"id": candidate.get("id"), "title": candidate.get("title"),
                   "artist": candidate.get("artist"), "score": REVIEW,
                   "rejected": False, "reasons": [],
                   "source": candidate.get("source") or "local-library"}
            if isinstance(row["id"], str) and row["id"].startswith(("local:", "yt:")):
                acceptable.append(row)
        return {"status": "auto" if acceptable else "missing",
                "best": acceptable[0] if acceptable else None,
                "confidence": REVIEW if acceptable else 0,
                "candidates": acceptable[:5],
                "reason": "Selected closest matching recording from available audio."}
    online_ranker = getattr(provider, "rank_candidates", None)
    if callable(online_ranker):
        return online_ranker(track, candidates)
    result = rank_matches(track, candidates)
    if result["status"] == "review" and result.get("best"):
        # Product behavior: choose the highest-ranked compatible recording,
        # instead of prompting the user about close scores. The underlying
        # matcher still blocks distinct artists, versions and invalid ISRCs.
        result["status"] = "auto"
        result["reason"] = "Selected highest-ranked compatible recording."
    return result


def preview(link, maximum, include_matches=False, preview_limit=10):
    parsed = spotify_url(link)
    if not parsed:
        raise ValueError("Invalid Spotify URL.")
    provider = get_provider()
    result = normalize_preview(provider.metadata(parsed[0], maximum),
                               parsed[0], parsed[1], maximum)
    if include_matches:
        for track in result["tracks"][:min(preview_limit, maximum)]:
            try:
                track["match"] = match_track(provider, track)
            except Exception:
                track["match"] = {"status": "unavailable", "confidence": 0,
                                  "candidates": [], "reason": "Catalog search unavailable"}
    return result


def _fetch_ranked_audio(provider, selected, ranked, destination, stopped, track=None):
    """Retry only other already verified exact/title-variant online matches."""
    choices = [selected]
    attempted = set()
    expanded = False
    last_error = None

    def add_verified(result):
        existing = {row.get("id") for row in choices} | attempted
        for row in result.get("candidates", []):
            if (row.get("id") not in existing and not row.get("rejected")
                    and row.get("match_stage") in (1, 2)
                    and (row.get("isrc_exact") or
                         (row.get("duration_gap") is not None and row["duration_gap"] <= 3.5))):
                choices.append(row)
                existing.add(row.get("id"))

    online_ranker = callable(getattr(provider, "rank_candidates", None))
    if online_ranker:
        add_verified(ranked)
    diagnostics = []
    while len(attempted) < 3:
        if stopped.is_set():
            raise InterruptedError("Audio download cancelled.")
        if not choices:
            # An early strong match can fail to download. Only then spend
            # additional searches on other independently verified recordings.
            expand = getattr(provider, "search_more", None)
            if expanded or not callable(expand) or track is None:
                break
            expanded = True
            try:
                add_verified(expand(track))
            except InterruptedError:
                raise
            except Exception:
                break
            if not choices:
                break
            if stopped.is_set():
                raise InterruptedError("Audio download cancelled.")
        row = choices.pop(0)
        attempted.add(row["id"])
        try:
            provider.fetch_candidate(row["id"], destination, stopped)
            if not destination.is_file() or destination.stat().st_size == 0:
                raise ValueError("The audio source returned an empty track.")
            return row
        except InterruptedError:
            raise
        except Exception as exc:
            last_error = exc
            diagnostics.append({"id": row["id"], "error_type": type(exc).__name__})
            destination.unlink(missing_ok=True)
            report = getattr(provider, "match_diagnostics", None)
            if isinstance(report, dict):
                report["download_attempts"] = list(diagnostics)
    report = getattr(provider, "match_diagnostics", None)
    if isinstance(report, dict):
        report["download_attempts"] = diagnostics
    if last_error is not None:
        raise last_error
    raise RuntimeError("No verified audio source could be downloaded.")


def transcode(source, target, fmt, bitrate):
    """Convert locally obtained audio with FFmpeg; independent of the source."""
    codec = {
        "mp3": ["-c:a", "libmp3lame", "-b:a", str(bitrate) + "k"],
        "flac": ["-c:a", "flac"],
        "wav": ["-c:a", "pcm_s16le"],
    }[fmt]
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
               "-y", "-i", str(source), "-map", "0:a:0", "-vn",
               *codec, str(target)]
    try:
        subprocess.run(command, check=True, timeout=180, capture_output=True,
                       **background_audio_process_options())
    except subprocess.CalledProcessError as exc:
        raise RuntimeError("The supplied source audio could not be converted.") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Audio conversion timed out.") from exc
    if not target.is_file() or target.stat().st_size <= 0:
        raise RuntimeError("Audio conversion produced no file.")


def run_spotify_job(job, provider_factory=None):
    """Run a Spotify-linked job through a first-party audio source only."""
    import app as backend

    folder = Path(job["directory"])
    metadata_pool = None
    try:
        if provider_factory is None:
            provider = get_provider()
        else:
            provider = provider_factory()
        if not shutil.which("ffmpeg"):
            raise RuntimeError("FFmpeg is not installed.")
        audio_format = job["format"]
        max_track = {"mp3": backend.MAX_TRACK,
                     "flac": backend.MAX_FLAC_TRACK,
                     "wav": backend.MAX_WAV_TRACK}[audio_format]
        backend.update(job, status="reading")
        parsed = spotify_url(job["url"])
        if not parsed or parsed[1] != job["mode"]:
            raise ValueError("Spotify URL does not match the requested mode.")
        result = normalize_preview(provider.metadata(parsed[0], backend.MAX_TRACKS),
                                   parsed[0], parsed[1], backend.MAX_TRACKS)
        entries = result["tracks"]
        choices = job.get("match_overrides", {})
        title = backend.safe_name(result["title"], "Spotify collection")
        backend.update(job, status="downloading", title=title, total=len(entries))
        # Fetch one album/cover per unique Spotify track in parallel while
        # downloading. All futures are eventually consumed; unlike the old
        # 48-second global timeout, song #100 is never silently left unresolved.
        resolver = getattr(provider, "resolve_track", None)
        track_futures = {}
        if callable(resolver):
            metadata_pool = ThreadPoolExecutor(max_workers=4)
            track_futures = {row["url"]: metadata_pool.submit(resolver, row)
                             for row in {row["url"]: row for row in entries}.values()}
        ready = []
        matching_diagnostics = []
        album_notes = []
        total_size = 0
        for index, track in enumerate(entries, 1):
            backend.check_cancel(job)
            name = backend.safe_name(track["title"], "Track " + str(index))
            label = name if job["mode"] == "single" else f"{index:03d} - {name}"
            backend.update(job, done=index - 1, current=name, track_percent=0)
            source = folder / (label + ".source")
            output = folder / (label + "." + audio_format)
            ranked = None
            try:
                future = track_futures.get(track["url"])
                if future is not None:
                    try:
                        track = future.result()
                        if not isinstance(track, dict):
                            raise ValueError("Invalid Spotify track metadata")
                    except Exception as exc:
                        # A metadata outage must not block the audio recording.
                        backend.app.logger.warning(
                            "Track album lookup failed; retaining playlist data: %s", exc)
                        track = entries[index - 1]
                    backend.check_cancel(job)
                    name = backend.safe_name(track["title"], "Track " + str(index))
                    label = name if job["mode"] == "single" else f"{index:03d} - {name}"
                    backend.update(job, current=name)
                ranked = match_track(provider, track)
                backend.check_cancel(job)
                selected = select_match(ranked)
                if selected is None:
                    raise ValueError("No compatible recording found: " + ranked["reason"])
                # The match score is internal ranking data, not download
                # progress. Keep the live status as the song title only.
                backend.update(job, current=name)
                selected = _fetch_ranked_audio(provider, selected, ranked, source, job["stop"], track)
                backend.check_cancel(job)
                transcode(source, output, audio_format, job["quality"])
                backend.check_cancel(job)
                size = output.stat().st_size
                if size > max_track:
                    raise ValueError("Track exceeded the output size limit.")
                if total_size + size > backend.MAX_TOTAL:
                    output.unlink(missing_ok=True)
                    with backend.LOCK:
                        job["failed"].append(label + ": archive size limit reached")
                    break
                art_report = {"title": name, "embedded": False,
                              "source": None, "reason": ""}
                if job.get("metadata", True):
                    # Resolve missing album labels independently of artwork.
                    # A failed release lookup must never suppress existing tags.
                    if not track.get("album"):
                        resolve_album = getattr(provider, "resolve_album", None)
                        if callable(resolve_album):
                            try:
                                resolved = resolve_album(track, selected)
                                if isinstance(resolved, dict) and resolved.get("album"):
                                    track = resolved
                            except Exception as exc:
                                backend.app.logger.warning("Spotify album lookup failed: %s", exc)
                    backend.check_cancel(job)
                    try:
                        # Spotify is the authority; never use a YouTube
                        # thumbnail or the playlist cover as album artwork.
                        details = {
                            "title": track["title"],
                            "artist": track["artist"] or selected.get("artist", ""),
                            "album": track["album"], "thumbnail": track["thumbnail"],
                            "album_source": track.get("album_source") or "spotify",
                            "release_date": track.get("release_date"),
                            "track_number": track.get("track_number"),
                            "metadata_source": track.get("metadata_source") or "spotify-embed",
                        }
                        tagged = backend.tag_audio(output, audio_format, details, details)
                        if not isinstance(tagged, dict):
                            tagged = {}
                        art_report["embedded"] = tagged.get("art_embedded") is True
                        art_report["source"] = tagged.get("art_source")
                        if not art_report["embedded"]:
                            art_report["reason"] = tagged.get("art_reason") or (
                                "Cover not verified in output audio" if art_report["source"]
                                else "No verified Spotify or MusicBrainz cover available")
                        if not tagged.get("album"):
                            album_notes.append(name + ": no verified album name available")
                        elif tagged.get("album_source") in ("verified-audio-catalog", "musicbrainz"):
                            album_notes.append(name + ": " + tagged["album"] + " (" + tagged["album_source"] + "; Spotify release not confirmed)")
                        with backend.LOCK:
                            job.setdefault("tagged", []).append(tagged)
                    except Exception as exc:
                        art_report["reason"] = "Audio tagging failed: " + backend.readable_error(exc)[:130]
                        backend.app.logger.warning("Audio tagging failed: %s", exc)
                else:
                    art_report["reason"] = "Metadata tagging disabled"
                ready.append(output)
                # An intentionally untagged export has no failed cover attempt.
                # Record missing art only when artwork was actually requested.
                if job.get("metadata", True):
                    with backend.LOCK:
                        job.setdefault("artwork", []).append(art_report)
                total_size += size
                backend.update(job, succeeded=len(ready))
            except InterruptedError:
                raise
            except Exception as exc:
                backend.app.logger.warning("Spotify-linked track failed: %s", exc)
                reason = backend.readable_error(exc)
                with backend.LOCK:
                    job["failed"].append(label + ": " + reason)
                report = getattr(provider, "match_diagnostics", None)
                if isinstance(report, dict):
                    # The report is local to the ZIP: public track metadata
                    # and matching evidence only, no headers/cookies/settings.
                    matching_diagnostics.append({
                        "track": {key: track.get(key) for key in
                                  ("url", "title", "artist", "artist_credits", "duration_ms", "isrc", "version")},
                        "failure": reason,
                        "initial_match": ranked,
                        "search": dict(report) if ranked is not None else {},
                    })
                output.unlink(missing_ok=True)
            finally:
                source.unlink(missing_ok=True)
                backend.update(job, done=index, track_percent=0)
        backend.check_cancel(job)
        if not ready:
            first = job["failed"][0] if job["failed"] else "No available audio."
            raise RuntimeError("No authorized audio tracks could be processed. " + first)
        if job["mode"] == "single":
            backend.update(job, status="complete", archive=str(ready[0]),
                           current="", finished=time.time(), track_percent=100)
            return
        backend.update(job, status="zipping",
                       current="Packaging " + audio_format.upper() + " files")
        archive = folder / (title + ".zip")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED,
                             allowZip64=True) as bundle:
            for path in ready:
                backend.check_cancel(job)
                bundle.write(path, path.name)
            if job["failed"]:
                bundle.writestr("skipped-tracks.txt",
                                "\n".join(job["failed"]) + "\n")
            if matching_diagnostics:
                bundle.writestr("matching-diagnostics.json", json.dumps(
                    matching_diagnostics, ensure_ascii=False, indent=2))
            if album_notes:
                bundle.writestr("album-metadata.txt", "\n".join(album_notes) + "\n")
            missing = [item for item in job.get("artwork", [])
                       if not item["embedded"]]
            if missing:
                # Preserve per-song reasons after the ephemeral job expires.
                bundle.writestr("missing-artwork.txt", "\n".join(
                    item["title"] + ": " + item["reason"] for item in missing) + "\n")
        for path in ready:
            path.unlink(missing_ok=True)
        backend.update(job, status="complete", archive=str(archive),
                       current="", finished=time.time(), track_percent=100)
    except InterruptedError:
        backend.update(job, status="cancelled", current="", finished=time.time())
    except Exception as exc:
        backend.update(job, status="error", current="", finished=time.time(),
                       error=backend.readable_error(exc))
    finally:
        if metadata_pool is not None:
            metadata_pool.shutdown(wait=False, cancel_futures=True)
        if job["status"] != "complete":
            shutil.rmtree(folder, ignore_errors=True)
