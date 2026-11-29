# YUBSUB 0.6 — Independent Spotify source (development)

YUBSUB must **not** rely on SpotMate or other converter sites. The Spotify
integration is designed as a first-party, locally controlled source adapter
that shares YUBSUB's existing MP3, FLAC, WAV, tagging, progress, and ZIP code.

## What's built

- Spotify share-link validation and automatic source selection in the UI.
- Spotify song, album and playlist interface with preview component.
- Backend source routing separated from the existing YouTube worker.
- `spotify_source.py`: first-party provider contract, normalized track
  metadata, cancellation, file validation, FFmpeg conversion, archive handling.
- Register a source engine using
  `spotify_source.register_provider(YourSourceFactory)`, where the provider
  implements:
  `metadata(spotify_url, max_tracks)` and
  `fetch_track(track_url, destination, stop_event)`.
- The provider is **not yet implemented**. Spotify UI shows unavailable
  until a real independent audio retrieval mechanism is configured.
  Spotify jobs return HTTP 503 rather than deceptively completing.
- The YouTube download engine and v0.5.1 production releases are unchanged.

## What still needs building

A reliable independent provider must:
1. Obtain track metadata and allowed audio source through a supported
   authenticated or user-controlled mechanism, not another downloader site.
2. Deliver a real playable local audio file to `fetch_track`.
3. Preserve the exact recording and avoid quality claims beyond the source.
4. Work across macOS, Windows and Linux/ChromeOS, or clearly distinguish
   platform-specific capabilities.
5. Honor cancellation and error reporting without breaking YouTube jobs.

Spotify's streaming audio is protected and isn't offered as MP3/WAV/FLAC
through its normal developer interface. This PR does not decrypt streams,
bypass access controls or promise Spotify downloads. Use audio that the user
is authorized to access and save.

## Release gate

The mocked source contract is testable immediately, but this should **not**
be merged and advertised as a working Spotify downloader until a real
first-party provider is implemented and tested on the target operating
systems. This is a development PR, not an update to installed YUBSUB apps.
