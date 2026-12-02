"""Networked Spotify-link matching + real audio retrieval smoke test.

Run manually via:
  python scripts/live_spotify_smoke.py

Uses Spotify's publicly shared metadata and the Creative Commons-licensed
Kevin MacLeod composition "Carefree". Downloads ephemeral test audio, checks
it with FFprobe and discards it. No audio or credentials are uploaded.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from music_matcher import rank_matches, select_match
from spotify_source import match_track, transcode
from spotify_online_provider import YoutubeMatchProvider

SPOTIFY_IDENTIFICATION = "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
SPOTIFY_CREATIVE_COMMONS = "https://open.spotify.com/track/3DaGnKmAAmyZGIbC0KjmxT"
REPORT = ROOT / "live-smoke-result.json"
CHECKS = []
START = time.monotonic()


def record(name, ok, details=None, error=None):
    row = {"step": name, "ok": bool(ok), "elapsed_seconds": round(time.monotonic()-START,1)}
    if details is not None:
        row["details"] = details
    if error is not None:
        row["error"] = str(error)[:1200]
    CHECKS.append(row)
    print("[PASS]" if ok else "[FAIL]", name, json.dumps(row, ensure_ascii=False),flush=True)
    REPORT.write_text(json.dumps({"checks": CHECKS},indent=2)+"\n",encoding="utf-8")


def attempt(name, fn):
    try:
        value=fn()
        record(name,True,details=value[1] if isinstance(value,tuple) else value)
        return value[0] if isinstance(value,tuple) else value
    except Exception as exc:
        record(name,False,error=f"{type(exc).__name__}: {exc}")
        return None


def metadata(link, label):
    def perform():
        source=YoutubeMatchProvider()
        data=source.metadata(link,1)
        if not data.get("tracks"):
            raise RuntimeError("Spotify provided no track data")
        item=data["tracks"][0]
        if not item.get("title"):
            raise RuntimeError("Spotify returned empty song title")
        return (item, {"title": item["title"],"artist": item.get("artist"),
            "duration_ms": item.get("duration_ms"),
            "metadata_source":item.get("metadata_source")})
    return attempt(label, perform)


def main():
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        record("audio_tools",False,error="Missing ffmpeg or ffprobe")
        return 1
    record("audio_tools",True,details={"ffmpeg":shutil.which("ffmpeg"),
                                      "ffprobe":shutil.which("ffprobe")})
    first=metadata(SPOTIFY_IDENTIFICATION,"spotify_identification_rick_astley")
    cc=metadata(SPOTIFY_CREATIVE_COMMONS,"spotify_identification_carefree")
    if cc is not None:
        def search():
            provider=YoutubeMatchProvider()
            ranked=match_track(provider,cc)
            details={"status":ranked["status"],
                     "confidence":ranked["confidence"],
                     "reason":ranked.get("reason"),
                     "top":[{k:c.get(k) for k in ("id","title","artist","score","rejected","reasons")}
                            for c in ranked.get("candidates",[])[:5]]}
            if ranked["status"] not in ("auto","review"):
                raise RuntimeError("No compatible YouTube recording: "+str(details))
            return ((provider,ranked),details)
        ready=attempt("live_youtube_search_and_rank",search)
        if ready:
            provider,ranked=ready
            def download():
                chosen=select_match(ranked)
                if chosen is None:
                    # Test runner may explicitly review only the highest-scoring
                    # compatible, clearly identified CC-licensed work.
                    best=ranked.get("best")
                    if not best or best.get("score",0)<72:
                        raise RuntimeError("Could not confirm a suitable recording")
                    chosen=select_match(ranked,best["id"])
                    decision="reviewed"
                else:
                    decision="automatic"
                with tempfile.TemporaryDirectory(prefix="yubsub-live-") as tmp:
                    origin=Path(tmp)/"carefree.source"
                    output=Path(tmp)/"carefree.mp3"
                    provider.fetch_candidate(chosen["id"],origin,__import__("threading").Event())
                    if not origin.is_file() or origin.stat().st_size<1000:
                        raise RuntimeError("Source audio was empty")
                    size=origin.stat().st_size
                    transcode(origin,output,"mp3",192)
                    process=subprocess.run(
                        ["ffprobe","-v","error","-select_streams","a:0",
                         "-show_entries","stream=codec_name,duration,bit_rate",
                         "-of","json",str(output)],
                        check=True,text=True,capture_output=True,timeout=15)
                    streams=json.loads(process.stdout).get("streams",[])
                    if not streams or streams[0].get("codec_name")!="mp3":
                        raise RuntimeError("Output lacks a playable MP3 audio stream")
                    duration=float(streams[0].get("duration") or 0)
                    if duration<30:
                        raise RuntimeError("Unexpectedly short MP3: "+str(duration))
                    return {"choice":decision,"id":chosen["id"],
                            "matched_title":chosen["title"],
                            "source_bytes":size,"mp3_bytes":output.stat().st_size,
                            "mp3_seconds":round(duration,1),
                            "sha256":hashlib.sha256(output.read_bytes()).hexdigest()}
            attempt("real_audio_download_and_ffprobe",download)

    # Compare the YouTube-IP denial with an authorized direct audio source.
    # Kevin MacLeod provides Carefree under CC BY 4.0 from Incompetech;
    # source is https://incompetech.com/music/royalty-free/index.html?isrc=USUAN1400037
    # and this download is for diagnostics only, not a fallback for every song.
    def licensed_origin_test():
        address="https://incompetech.com/music/royalty-free/mp3-royaltyfree/Carefree.mp3"
        request=Request(address,headers={"User-Agent":"YUBSUB/0.6 live smoke",
                                         "Accept":"audio/mpeg,*/*"})
        with tempfile.TemporaryDirectory(prefix="yubsub-origin-test-") as tmp:
            source=Path(tmp)/"carefree.mp3"
            with urlopen(request,timeout=25) as response:
                actual=response.url
                if not (actual.startswith("https://incompetech.com/") or
                        actual.startswith("https://www.incompetech.com/")):
                    raise RuntimeError("Unexpected media download redirect: "+actual[:160])
                total=0
                with open(source,"wb") as out:
                    while True:
                        chunk=response.read(65536)
                        if not chunk:break
                        total+=len(chunk)
                        if total>16*1024*1024:
                            raise ValueError("Licensed test audio exceeds limit")
                        out.write(chunk)
            if total<1000:
                raise RuntimeError("Licensed file download was empty")
            output=Path(tmp)/"carefree-converted.wav"
            transcode(source,output,"wav",192)
            process=subprocess.run(
                ["ffprobe","-v","error","-select_streams","a:0",
                 "-show_entries","stream=codec_name,duration",
                 "-of","json",str(output)],check=True,
                capture_output=True,text=True,timeout=15)
            streams=json.loads(process.stdout).get("streams",[])
            if not streams or streams[0].get("codec_name")!="pcm_s16le":
                raise RuntimeError("Output WAV has no playable PCM audio")
            return {"source":"artist-owned Creative Commons library",
                    "source_bytes":total,
                    "wav_bytes":output.stat().st_size,
                    "codec":streams[0]["codec_name"]}
    attempt("authorized_direct_audio_download_and_ffprobe",licensed_origin_test)
    return 0 if CHECKS and all(x["ok"] for x in CHECKS) else 1


if __name__=="__main__":
    sys.exit(main())
