"""Offline Spotify adapter and UI regression suite. No third-party requests."""
import io
import json
import threading
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import app
import spotify_source as spotify


def test_spotify_link_normalization():
    raw="https://open.spotify.com/intl-en/track/4cOdK2wGLETKBW3PvgPWqT?si=123"
    assert spotify.spotify_url(raw)==(
        "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT", "single")
    assert spotify.spotify_url("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M") == (
        "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M", "playlist")
    assert spotify.spotify_url("https://open.spotify.com/album/5uStDUB4nlmItpz2AYlFtd") == (
        "https://open.spotify.com/album/5uStDUB4nlmItpz2AYlFtd", "album")
    for url in (
        "http://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT",
        "https://open.spotify.com.evil.com/track/4cOdK2wGLETKBW3PvgPWqT",
        "https://user:pass@open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT",
        "https://open.spotify.com:81/track/4cOdK2wGLETKBW3PvgPWqT",
        "https://open.spotify.com/track/not-an-id",
        "https://open.spotify.com/artist/4cOdK2wGLETKBW3PvgPWqT",
    ):
        assert spotify.spotify_url(url) is None


def test_provider_track_and_album_metadata():
    track_id="4cOdK2wGLETKBW3PvgPWqT"
    data={"name":"Release", "tracks":{"items":[
        {"track":{"id":track_id,"name":"A Song","artists":[{"name":"Someone"}],
                  "album":{"name":"Album","images":[{"url":"https://example.com/cover.jpg"}]}}}]}}
    result=spotify._tracks(data,
        "https://open.spotify.com/album/5uStDUB4nlmItpz2AYlFtd","album",10)
    assert result==[{"url":"https://open.spotify.com/track/"+track_id,
        "title":"A Song","artist":"Someone","album":"Album",
        "thumbnail":"https://example.com/cover.jpg"}]


def test_csrf_session_and_provider_response(monkeypatch):
    provider=spotify.SpotMateProvider()
    calls=[]
    def fake_send(path,payload=None):
        calls.append((path,payload))
        if path=="/":return b'<html><meta name="csrf-token" content="testtoken"></html>'
        if path=="/getTrackData":
            return json.dumps({"name":"Example",
                "id":"4cOdK2wGLETKBW3PvgPWqT",
                "artists":[{"name":"Someone"}]}).encode()
        if path=="/convert":
            return b'{"url":"https://media.example.net/example.mp3"}'
        raise AssertionError(path)
    monkeypatch.setattr(provider,"_send",fake_send)
    link="https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
    result=provider.metadata(link)
    assert provider.token=="testtoken"
    assert result["tracks"][0]["title"]=="Example"
    assert provider.convert(link)=="https://media.example.net/example.mp3"
    assert [v[0] for v in calls]==["/","/getTrackData","/convert"]


def test_provider_missing_is_explicit_and_youtube_is_unaffected(monkeypatch):
    monkeypatch.delenv("YUBSUB_SPOTMATE_ENABLED",raising=False)
    client=app.app.test_client()
    assert client.get("/api/sources").json=={
        "youtube": True, "spotify":False, "spotify_mode":"disabled"}
    link="https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
    assert client.post("/api/spotify/preview",json={"url":link}).status_code==503
    assert client.post("/api/jobs",json={
        "source":"spotify","mode":"single","url":link}).status_code==503
    assert client.post("/api/jobs",json={
        "source":"youtube","mode":"single","url":link}).status_code==400


def _job(root,mode):
    return dict(id="spotify-"+mode,source="spotify",mode=mode,format="mp3",
        url=("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
             if mode=="single" else
             "https://open.spotify.com/album/5uStDUB4nlmItpz2AYlFtd"
             if mode=="album" else
             "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"),
        directory=str(root),stop=threading.Event(),quality="192",
        metadata=False,tagged=[],status="queued",title="",current="",total=0,
        done=0,succeeded=0,track_percent=0,failed=[],error=None,
        archive=None,finished=None)


@pytest.mark.parametrize("mode,count", [("single",1),("playlist",2),("album",2)])
def test_spotify_worker_reuses_single_zip_and_format_flows(monkeypatch,tmp_path,mode,count):
    monkeypatch.setenv("YUBSUB_SPOTMATE_ENABLED","1")
    monkeypatch.setattr(spotify.shutil,"which",lambda executable:"/usr/bin/"+executable)
    monkeypatch.setattr(spotify,"fetch_audio",
        lambda url,path,stopped:Path(path).write_bytes(b"FAKE_AUDIO"))
    monkeypatch.setattr(spotify,"transcode",
        lambda source,target,fmt,bitrate:Path(target).write_bytes(b"FAKE_MP3"))
    class FakeProvider:
        def metadata(self,url,max_tracks):
            return {"title":"Test Collection","mode":mode,"tracks":[
                {"url":"https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT",
                 "title":"Song "+str(n),"artist":"Someone","album":"Studio"}
                for n in range(count)]}
        def convert(self,url):
            return "https://media.example.net/sample.mp3"
    root=tmp_path/mode
    root.mkdir()
    job=_job(root,mode)
    spotify.run_spotify_job(job,provider_factory=FakeProvider)
    assert job["status"]=="complete",job["error"]
    assert job["succeeded"]==count
    if mode=="single":
        assert Path(job["archive"]).suffix==".mp3"
        assert Path(job["archive"]).read_bytes()==b"FAKE_MP3"
    else:
        with zipfile.ZipFile(job["archive"]) as archive:
            assert len(archive.namelist())==count
            assert archive.namelist()[0].startswith("001 - Song 0")
            assert archive.read(archive.namelist()[0])==b"FAKE_MP3"


def test_cancelling_spotify_job_leaves_no_downloaded_audio(monkeypatch,tmp_path):
    monkeypatch.setenv("YUBSUB_SPOTMATE_ENABLED","1")
    monkeypatch.setattr(spotify.shutil,"which",lambda exe:"/usr/bin/"+exe)
    class Provider:
        def metadata(self,url,max_tracks):
            return {"title":"Test","mode":"single","tracks":[{
                "url":url,"title":"Song","artist":"Singer","album":"Album"}]}
        def convert(self,url):
            raise InterruptedError("cancelled")
    root=tmp_path/"cancelled"
    root.mkdir()
    job=_job(root,"single")
    spotify.run_spotify_job(job,provider_factory=Provider)
    assert job["status"]=="cancelled"
    assert not root.exists()


def test_unsafe_source_urls_are_rejected():
    for url in (
        "http://127.0.0.1/file.mp3",
        "https://127.0.0.1/file.mp3",
        "https://localhost/file.mp3",
        "https://admin:pass@example.com/file.mp3",
        "https://example.com:8080/audio.mp3",
    ):
        with pytest.raises(ValueError):
            spotify._public_https(url)


def test_source_tabs_and_copies_stay_in_sync():
    root=Path(__file__).resolve().parents[1]
    a=(root/"index.html").read_text()
    b=(root/"static"/"index.html").read_text()
    assert a==b
    assert 'name="source" value="spotify"' in a
    assert 'name="mode" value="album"' in a
    assert "/api/spotify/preview" in a
    assert "source:jobSource" in a
    assert "spotifyAvailable" in a
