# YUBSUB Desktop v0.6.1 — Spotify Link Matching (Release Candidate)

**Pre-release for manual desktop testing; not the latest stable release.**

## New in 0.6.1
- Spotify links now automatically choose the strongest compatible recording, with no confirmation or candidate-selection prompts.
- Spotify album and cover metadata are embedded in MP3/FLAC/WAV where metadata is available. WAV artwork visibility may vary by player.

## New
- Paste a Spotify track link; YUBSUB identifies the song and searches for a matching YouTube recording with the existing yt-dlp download engine.
- Strong, unambiguous recordings can be selected automatically. Ambiguous versions require manual review; unmatched tracks are reported.
- Album and playlist links are supported when their public Spotify embed exposes a usable track list.
- The same conversion studio continues to support direct YouTube links, MP3, FLAC, WAV, ZIP files, track metadata and cover art.
- No Spotify developer account, local library, converter website or SpotMate integration is required for the standard flow.

## Critical beta limitations
- **This does not download original Spotify streaming audio.** It uses independently available YouTube audio, which may differ in mix, mastering and quality.
- Live Spotify metadata and YouTube search tests passed, but on Linux and macOS GitHub-hosted networks, YouTube rejected actual audio retrieval with a sign-in/bot challenge.
- It has **not yet been proven end-to-end on a normal user's desktop connection**. A downloaded file is never guaranteed.
- Use only music and recordings you have permission to save. Respect the terms and rights of the audio source.
- This is a **testing build, not a signed automatic updater release**. Existing signed update feeds remain pointed at the official stable releases.

## Fallback
The last confirmed stable version is **v0.5.1**, and its release tags and assets remain unchanged:
- macOS: https://github.com/godthefather1952/yubsub/releases/tag/mac-app-v0.5.1
- Windows: https://github.com/godthefather1952/yubsub/releases/tag/windows-v0.5.1
- ChromeOS: https://github.com/godthefather1952/yubsub/releases/tag/chromeos-v0.5.1

Restore that version manually if a beta install does not work for you.

See `LIVE_SPOTIFY_TEST_RESULTS.md` for recorded live verification and `RELEASE_CANDIDATE.md` for remaining acceptance criteria.
