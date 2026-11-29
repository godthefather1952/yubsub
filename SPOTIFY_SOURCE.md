# YUBSUB 0.6 — Independent music matching and local audio retrieval

**Status: development PR #20, not released.**

YUBSUB now has a real **first-party local audio catalog**, **recording
matcher**, **secure file retrieval**, and a Spotify-link user interface.
It does not use SpotMate, Spotify stream ripping, DRM decryption, or a third-
party converter website. It can process audio **already owned or licensed by
the user**, not arbitrary music from Spotify's streaming catalog.

## Connect your audio library on a desktop app

1. Create the following folder:

   - macOS: ~/Music/YUBSUB Library
   - Windows: %USERPROFILE%\Music\YUBSUB Library
   - ChromeOS Linux: ~/Music/YUBSUB Library

2. Copy audio you have permission to use into this folder (subfolders are
   supported). MP3, FLAC, WAV, M4A, OGG, Opus and AIFF can be indexed.
   Files must have **track title and artist metadata**, or a recognizable
   "Artist - Track Name" filename. For best results, include embedded ISRC
   and release/album metadata.
3. Restart YUBSUB. The desktop launchers enable the local library only when
   this folder already exists; no other personal folders are scanned.
4. Paste a Spotify track URL. The built-in Spotify public oEmbed service can
   resolve a basic track title without developer credentials. Because the
   public response may omit artist, duration and ISRC, YUBSUB will show a
   **manual review** option for an otherwise exact title match; it will not
   silently choose audio from incomplete metadata.
5. To get precise verified matches and to import albums/playlists, create a
   JSON metadata manifest in the same directory as the audio files.

For custom folders or advanced setup, set the environment variable
YUBSUB_LOCAL_LIBRARY_DIR to an existing directory before launching YUBSUB.
The public Render/web installation **does not** get access to your local
library. The local library API only accepts loopback requests with an
allowed same-origin browser context.

## Manifest: yubsub-spotify.json

The built-in Spotify oEmbed endpoint is useful for the basic public display
title, but does **not** expose a reliable complete playlist or album track
listing. For playlist/album imports, YUBSUB uses a local manifest, which
you may prepare from a playlist export or your own catalog. For example:

    {
      "tracks": {
        "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT": {
          "title": "Example Recording",
          "artist": "Example Artist",
          "album": "Example Album",
          "duration_ms": 219000,
          "isrc": "USABC2300123",
          "explicit": false
        },
        "https://open.spotify.com/track/0Lr4kGOYn9l83EjuK6cZFQ": {
          "title": "Second Recording",
          "artist": "Second Artist",
          "duration_ms": 185000
        }
      },
      "collections": {
        "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M": {
          "title": "My Playlist",
          "tracks": [
            "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT",
            "https://open.spotify.com/track/0Lr4kGOYn9l83EjuK6cZFQ"
          ]
        },
        "https://open.spotify.com/album/5uStDUB4nlmItpz2AYlFtd": {
          "title": "Example Album",
          "tracks": [
            "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
          ]
        }
      }
    }

These Spotify links are **sample placeholders**. Replace the IDs and metadata
with the actual links to recordings in your authorized library. You cannot
obtain audio from Spotify merely by listing a link in this manifest.
Metadata from the manifest is used to identify local files; manifest keys
are not filesystem paths.

## How the catalog and matcher work

- The catalog scans only a dedicated opted-in folder and ignores symlinks.
- Mutagen reads actual duration, title, artist, album and ISRC tags, with a
  strict file-count and size limit. It assigns opaque local IDs instead of
  revealing filesystem paths in the UI.
- music_matcher.py ranks available recordings by normalized title, artist,
  ISRC, duration and album, and rejects wrong versions (live, remixes, edits,
  clean/explicit, demos, acoustic, rerecorded, instrumentals and covers).
- Automatic matches require strong corroborating evidence and an unambiguous
  score. A title-only Spotify preview **always** requires manual approval.
- The backend **rechecks** any manual selection against a fresh match before
  copying the corresponding file; the submitted ID is never interpreted as
  a filepath or media URL.
- Audio is copied from the local folder with cancellation and byte limits,
  then the existing FFmpeg pipeline transcodes to MP3/FLAC/WAV and packages
  playlists into ZIPs.
- The catalog cache refreshes every 45 seconds or upon app restart.

The 0–100 matching score is a ranking heuristic, not a measured probability
of correctness. No claim of Spotify's original compressed or lossless
stream quality is made when audio comes from other sources.

## First-party provider interface

Other independently built and authorized audio catalogs can be added later
without changing YUBSUB's UI or conversion job API by implementing:

    metadata(spotify_url, max_tracks)
    search_candidates(track_metadata, max_candidates)
    fetch_candidate(opaque_candidate_id, destination_path, cancel_event)

and registering the provider with
spotify_source.register_provider(YourProviderFactory).

## Important limitations and release criteria

- This is a **local-library workflow**, not general Spotify streaming-audio
  downloading. The Spotify share URL identifies a recording; the audio comes
  from the user's own library. There is no third-party converter dependency.
- Albums and playlists need an exported manifest of their tracks. Spotify's
  basic public oEmbed response alone cannot provide this information.
- This development PR must pass the current Python regression suite and
  desktop builds before any merge. Live tests with actual user-owned audio on
  Mac, Windows and Chromebook are recommended before version 0.6 is released.
- Production YUBSUB 0.5.1 remains unchanged.
