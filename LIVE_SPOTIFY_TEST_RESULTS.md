# YUBSUB 0.6 — live Spotify-to-audio verification (2026-11-29)

## Result

**Partially verified; NOT release-ready.** Both tested operating systems can
identify Spotify songs and search YouTube for plausible matches, but **YouTube
refused the audio request from GitHub-hosted runners** with a bot-check / sign-in
challenge. No actual YouTube-derived MP3 was created.

The YUBSUB audio converter *can* process a real remotely downloaded, explicitly
Creative Commons-licensed MP3 from its creator's site. This separate success
does not establish that Spotify→YouTube downloads work on GitHub-hosted servers.

## Reproducible live checks

Spotify public shared URLs:

- Rick Astley, Never Gonna Give You Up:
  https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT
- Kevin MacLeod, Carefree:
  https://open.spotify.com/track/3DaGnKmAAmyZGIbC0KjmxT

License source for Carefree (CC BY 4.0, attribution required):
https://www.incompetech.com/music/royalty-free/index.html?isrc=USUAN1400037

| Check | Ubuntu GitHub Actions | macOS GitHub Actions |
|---|---|---|
| Spotify public embed identifies Rick Astley track | PASS; title/artist/duration correct | PASS |
| Spotify public embed identifies Carefree | PASS; 205,139 ms | PASS; 205,139 ms |
| YouTube search finds Carefree matching recordings | PASS; best heuristic score 98 | PASS; best score 98 |
| Recording choice automatically unambiguous | NO; result was review | NO; result was review |
| YouTube audio download | **FAIL: 'Sign in to confirm you're not a bot'** | **FAIL: same YouTube block** |
| Artist-authorized direct download, Carefree MP3 | PASS; 6,566,713 bytes | PASS; 6,566,713 bytes |
| FFmpeg converts that source into playable PCM WAV | PASS; 36,186,844 bytes | PASS; 36,186,844 bytes |

GitHub Actions evidence:

- Linux live smoke: https://github.com/godthefather1952/yubsub/actions/runs/46231946018
- macOS live smoke: https://github.com/godthefather1952/yubsub/actions/runs/46232076227
- Initial Linux smoke: https://github.com/godthefather1952/yubsub/actions/runs/46231821508

Reports include stage results, match IDs, error categories and media metrics.
**No downloaded audio files were uploaded to GitHub.**

## What was demonstrated

1. Spotify's current public embed format is compatible with the parser on
   the tested links and returns usable artist/title/duration.
2. yt-dlp can perform a live YouTube search and return plausible recording
   candidates. The matching score 98/100 is a **heuristic**, not a measured
   probability that audio matches the Spotify master.
3. YouTube search ordering and number of apparent duplicates vary; the
   conservative matcher sometimes requires manual review. Do not claim
   'always one click' yet.
4. Downloading from an artist-authorized independent origin and converting
   that audio to WAV works over the internet on Linux and macOS.
5. No successful YouTube audio download was observed from the cloud runners.
   This is likely an IP/reputation or session authorization restriction,
   not an audio codec failure. It does **not prove** all desktop networks
   will be blocked, but neither does it prove they'll work.

## Remaining acceptance gate

Test the actual desktop v0.6 development build on a normal user network with
a track the tester has permission to download. Verify: Spotify link detected;
correct title/artist/version; YouTube match; successful media retrieval; playable
MP3/FLAC/WAV; metadata; cancellation and errors; and actual song identity.

If the local YouTube download reports the same sign-in/bot challenge, the app
must show a clear actionable failure; do not silently choose another unrelated
track or claim success. A licensed audio-source arrangement may be required for
reliable hosted-web downloads. **Do not treat missing permissions as something
to bypass with stolen cookies, CAPTCHA evasion, or rotating proxies.**

The two live test workflows are available via manual GitHub Actions dispatch,
rather than mandatory merge checks on every push.

**PR #20 remains separate; public v0.5.1 is unchanged.**
