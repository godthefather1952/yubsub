"""Spotify-link source routing and matching for YUBSUB.

Normal mode: use Spotify public metadata plus our own YouTube matching/
conversion workflow; never calls another converter site or decrypts Spotify.
Optional advanced local-library mode remains available via environment flag.
Only download recordings that the user is authorized to save.
"""
import os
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
    result = rank_matches(track, candidates)
    if result["status"] == "missing":
        diagnostic = getattr(provider, "last_search_diagnostics", None) or {}
        if diagnostic.get("errors") and not diagnostic.get("raw_results"):
            result["reason"] = "YouTube searches failed or returned no usable data"
        elif diagnostic.get("raw_results") and not diagnostic.get("verified_candidates"):
            result["reason"] = "Search results lacked verified track/artist credits"
        else:
            result["reason"] = "No YouTube recording candidates were found"
    elif result["status"] == "rejected":
        rejected = result.get("candidates") or []
        if rejected:
            reasons = rejected[0].get("reasons") or []
            result["reason"] = ("Candidate rejected: " + ", ".join(reasons[:3])
                                if reasons else "Candidates failed recording confidence checks")
    # Preserve previously released Spotify behavior while Apple Music
    # ambiguous results require review instead of guessing a recording.
    if result["status"] == "review" and track.get("metadata_source") != "apple-public":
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
        is_apple = job.get("source") == "apple_music"
        if is_apple:
            from apple_music_source import (
                AppleMusicProvider, apple_music_url, normalize_apple_preview)
        if provider_factory is not None:
            provider = provider_factory()
        elif is_apple:
            provider = AppleMusicProvider()
        else:
            provider = get_provider()
        if not shutil.which("ffmpeg"):
            raise RuntimeError("FFmpeg is not installed.")
        audio_format = job["format"]
        max_track = {"mp3": backend.MAX_TRACK,
                     "flac": backend.MAX_FLAC_TRACK,
                     "wav": backend.MAX_WAV_TRACK}[audio_format]
        backend.update(job, status="reading")
        parsed = (apple_music_url(job["url"]) if is_apple else spotify_url(job["url"]))
        if not parsed or parsed[1] != job["mode"]:
            raise ValueError("Music URL does not match the requested mode.")
        if job.get("retry_from"):
            previous = job["retry_from"]
            result = {"title": previous["title"], "tracks": previous["entries"]}
        else:
            raw = provider.metadata(parsed[0], backend.MAX_TRACKS)
            result = (normalize_apple_preview(raw, parsed[0], parsed[1], backend.MAX_TRACKS)
                      if is_apple else
                      normalize_preview(raw, parsed[0], parsed[1], backend.MAX_TRACKS))
        entries = result["tracks"]
        choices = job.get("match_overrides", {})
        retry_from = job.get("retry_from")
        previous = retry_from if isinstance(retry_from, dict) else None
        if previous is not None:
            entries = previous["entries"]
            indices = list(previous["failed_indices"])
        else:
            indices = list(range(1, len(entries) + 1))
        title = backend.safe_name(result["title"], "Spotify collection")
        backend.update(job, status="downloading", title=title, total=len(indices),
                       entries=entries, failed_indices=[], review={})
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
        total_size = 0
        for position, index in enumerate(indices):
            track = entries[index - 1]
            backend.check_cancel(job)
            name = backend.safe_name(track["title"], "Track " + str(index))
            label = name if job["mode"] == "single" else f"{index:03d} - {name}"
            backend.update(job, done=position, current=name, track_percent=0)
            source = folder / (label + ".source")
            output = folder / (label + "." + audio_format)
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
                if ranked.get("status") == "review":
                    options = [dict(id=row["id"], title=row["title"], artist=row["artist"],
                                    score=row["score"]) for row in ranked.get("candidates", [])
                               if not row.get("rejected") and row.get("score", 0) >= REVIEW
                               and str(row.get("id", "")).startswith("yt:")]
                    if options:
                        with backend.LOCK:
                            job["review"][str(index)] = {"index": index,
                                "title": track["title"], "artist": track["artist"],
                                "candidates": options}
                choice = choices.get(str(index))
                selected = select_match(ranked, choice)
                if selected is None:
                    raise ValueError("No compatible recording found: " + ranked["reason"])
                # The match score is internal ranking data, not download
                # progress. Keep the live status as the song title only.
                backend.update(job, current=name)
                provider.fetch_candidate(selected["id"], source, job["stop"])
                backend.check_cancel(job)
                if not source.is_file() or source.stat().st_size == 0:
                    raise ValueError("The audio source returned an empty track.")
                transcode(source, output, audio_format, job["quality"])
                backend.check_cancel(job)
                size = output.stat().st_size
                if size > max_track:
                    raise ValueError("Track exceeded the output size limit.")
                if (total_size + size + (Path(previous["archive"]).stat().st_size if previous else 0)) > backend.MAX_TOTAL:
                    output.unlink(missing_ok=True)
                    with backend.LOCK:
                        job["failed"].append(label + ": archive size limit reached")
                        job["failed_indices"].append(index)
                    break
                art_report = {"title": name, "embedded": False,
                              "source": None, "reason": ""}
                if job.get("metadata", True):
                    try:
                        # Source-catalog art is authoritative for metadata;
                        # never substitute unrelated YouTube/playlist imagery.
                        details = {
                            "title": track["title"],
                            "artist": track["artist"] or selected.get("artist", ""),
                            "album": track["album"], "thumbnail": track["thumbnail"],
                            "release_date": track.get("release_date"),
                            "track_number": track.get("track_number"),
                            "metadata_source": track.get("metadata_source") or (
                                "apple-public" if is_apple else "spotify-embed"),
                        }
                        tagged = backend.tag_audio(output, audio_format, details, details)
                        if not isinstance(tagged, dict):
                            tagged = {}
                        art_report["embedded"] = tagged.get("art_embedded") is True
                        art_report["source"] = tagged.get("art_source")
                        if not art_report["embedded"]:
                            art_report["reason"] = tagged.get("art_reason") or (
                                "Cover not verified in output audio" if art_report["source"]
                                else "No verified source or MusicBrainz cover available")
                        with backend.LOCK:
                            job.setdefault("tagged", []).append(tagged)
                    except Exception as exc:
                        art_report["reason"] = "Audio tagging failed: " + backend.readable_error(exc)[:130]
                        backend.app.logger.warning("Audio tagging failed: %s", exc)
                else:
                    art_report["reason"] = "Metadata tagging disabled"
                with backend.LOCK:
                    job["review"].pop(str(index), None)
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
                with backend.LOCK:
                    job["failed"].append(label + ": " + backend.readable_error(exc))
                    job["failed_indices"].append(index)
                output.unlink(missing_ok=True)
            finally:
                source.unlink(missing_ok=True)
                backend.update(job, done=position + 1, track_percent=0)
        backend.check_cancel(job)
        if not ready and previous is None and not job.get("review"):
            first = job["failed"][0] if job["failed"] else "No available audio."
            raise RuntimeError("No authorized audio tracks could be processed. " + first)
        # An all-review playlist is a valid user-action checkpoint, not a
        # conversion failure. Publish a skipped-track report ZIP so the user
        # can review candidates and retry without discarding the playlist.
        if not ready and job["mode"] == "single":
            first = job["failed"][0] if job["failed"] else "Recording needs review."
            raise RuntimeError(first)
        if job["mode"] == "single":
            backend.update(job, status="complete", archive=str(ready[0]),
                           current="", finished=time.time(), track_percent=100)
            return
        backend.update(job, status="zipping",
                       current="Packaging " + audio_format.upper() + " files")
        archive = folder / (title + ".zip")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED,
                             allowZip64=True) as bundle:
            if previous is not None:
                # Copy already successful audio without downloading or transcoding it.
                # Keep the original archive untouched for rollback.
                with zipfile.ZipFile(previous["archive"], "r") as prior:
                    for member in prior.infolist():
                        if member.is_dir() or not member.filename.lower().endswith("." + audio_format):
                            continue
                        if member.file_size > max_track:
                            raise ValueError("Existing archive track exceeds the size limit")
                        with prior.open(member, "r") as existing, bundle.open(member.filename, "w", force_zip64=True) as target:
                            shutil.copyfileobj(existing, target, length=1024 * 1024)
            for path in ready:
                backend.check_cancel(job)
                bundle.write(path, path.name)
            if job["failed"]:
                bundle.writestr("skipped-tracks.txt",
                                "\n".join(job["failed"]) + "\n")
            missing = [item for item in job.get("artwork", [])
                       if not item["embedded"]]
            if missing:
                # Preserve per-song reasons after the ephemeral job expires.
                bundle.writestr("missing-artwork.txt", "\n".join(
                    item["title"] + ": " + item["reason"] for item in missing) + "\n")
        for path in ready:
            path.unlink(missing_ok=True)
        if previous is not None:
            backend.update(job, succeeded=previous.get("succeeded", 0) + len(ready))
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
