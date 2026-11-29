# YUBSUB 0.6 — Independent recording matcher (development)

YUBSUB has **no SpotMate or third-party converter-service dependency**. The
Spotify source interface and a first-party recording-matching engine are
separate from the production YouTube workflow.

## Matching engine: music_matcher.py

The ranking engine is pure Python and has no network or Spotify credentials.
It accepts **reference track metadata** and **candidate recordings from an
authorized, separately configured source catalog**. Its job is to choose the
correct recording, not an approximately similar song.

Matching signals and safeguards:

- **ISRC**, when available, is a strong recording identifier. Two conflicting
  valid ISRCs block a match. Matching ISRCs never override contradictory
  versions, widely different durations, or different artists.
- **Title similarity** combines normalized Unicode text, token overlap, and
  sequence similarity. Parenthetical version descriptors and feature credits
  are compared separately.
- **Artist**, with conservative handling of primary and guest credits.
- **Duration**, with soft penalties and a hard mismatch boundary. Missing
  duration will not automatically pass without matching ISRC evidence.
- **Version exclusions:** live, remix, instrumental, karaoke, acoustic, demo,
  cover, radio edit, extended, remastered, rerecorded, sped up, slowed and
  clean recordings are not silently substituted for different versions.
- **Explicit/clean flags** block contradictory editions when supplied.
- **Album** supports confidence, but it isn't an absolute requirement because
  songs appear on singles, reissues and compilations.
- **Audio format** affects tie-breaking *only after identity*. Bitrate or
  popularity never overrides recording identity.

Decisions:
- auto: strong, unambiguous and corroborated recording; use without review.
- review: plausible candidate(s) that need an explicit selection.
- rejected: no candidate meets the minimum evidence score.
- missing: no usable candidate in the configured catalog.

**The 0–100 score is a heuristic, NOT a calibrated probability.**
Conservative thresholds are 93 for auto and 72 for review. Unit tests cover
version collisions, ISRC and duration conflicts, ties, and untrusted IDs.

## Provider interface

A separately configured *first-party* provider implements the following
three methods and is registered with spotify_source.register_provider():

    metadata(spotify_url, max_tracks) -> {
        "title": "Collection",
        "tracks": [{
            "url": "https://open.spotify.com/track/...",
            "title": "Song", "artist": "Artist",
            "album": "Album", "duration_ms": 213000,
            "isrc": "USABC2300123", "explicit": False
        }]
    }

    search_candidates(track_metadata, max_candidates) -> [
        {"id": "local:recording-123", "title": "Song",
         "artist": "Artist", "album": "Album",
         "duration_ms": 213000, "isrc": "USABC2300123",
         "codec": "flac", "source": "owned-library"}
    ]

    fetch_candidate(candidate_id, destination_path, stop_event) -> None

Candidate IDs are opaque catalog keys, **never arbitrary audio URLs**.
The separate source adapter handles authentication and acquisition of audio
the user is authorized to save. The server re-searches and revalidates any
manual candidate choice before audio retrieval.

Without a configured provider, Spotify reports unavailable (HTTP 503).
Neither music_matcher.py nor the UI decrypt Spotify streams or borrow another
downloader's backend.

## User experience

- Spotify links auto-switch YUBSUB to track/album/playlist modes.
- Available providers can show ranked matches for the first 10 tracks in
  previews, avoiding excessive catalog requests.
- The high-confidence auto match proceeds. Ambiguous matches require review
  and can be skipped.
- The backend checks selected candidates again when the job starts.
- Playlist jobs record unmatched tracks in the skipped-tracks.txt manifest.
- MP3/FLAC/WAV, metadata, cancellation and ZIP handling reuse existing code.

## Release criteria

This is a **development PR**. An independently implemented metadata and
authorized audio provider still needs to be attached and tested against real
recordings before the Spotify source can be called functional. Live v0.5.1
remains unchanged.
