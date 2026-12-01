"""Adversarial recording-matching tests; independent of audio providers."""
import pytest

from music_matcher import (AUTO, REVIEW, base_title, normalize, primary_artist,
                           rank_matches, select_match, version_tags)

REFERENCE = {
    "title": "Midnight City", "artist": "M83", "album": "Hurry Up, We're Dreaming",
    "duration_ms": 243300, "isrc": "FR8L11100112", "explicit": False,
}


def candidate(cid="library:01", **kwargs):
    data = dict(id=cid, title="Midnight City", artist="M83",
                album="Hurry Up, We're Dreaming",
                duration_ms=243200, isrc="FR8L11100112", explicit=False,
                codec="flac", source="owned-library")
    data.update(kwargs)
    return data


def test_normalized_unicode_and_versions():
    assert normalize("Beyoncé & JAY-Z") == "beyonce and jay z"
    assert base_title("Song (feat. Someone)") == "song"
    assert base_title("Song - Live at Madison Square Garden") == "song"
    assert base_title("Love (Radio Edit)") == "love"
    assert "live" not in version_tags("Live Forever")
    assert "live" in version_tags("Live Forever (Live at Wembley)")
    assert primary_artist("Tyler, The Creator") == "tyler the creator"
    assert primary_artist("M83 feat. Someone") == "m83"


def test_exact_isrc_and_correct_recording_auto_approve():
    decision = rank_matches(REFERENCE, [candidate()])
    assert decision["status"] == "auto"
    assert decision["confidence"] >= AUTO
    assert select_match(decision)["id"] == "library:01"


def test_no_automatic_match_on_missing_duration_without_isrc():
    ref = {k:v for k,v in REFERENCE.items() if k not in ("duration_ms", "isrc")}
    row = candidate(isrc=None, duration_ms=None)
    result = rank_matches(ref, [row])
    assert result["status"] == "review"
    assert result["confidence"] >= REVIEW
    assert select_match(result) is None
    assert select_match(result, "library:01")["id"] == "library:01"


@pytest.mark.parametrize("alternate", [
    {"title": "Midnight City (Live)"},
    {"title": "Midnight City - Acoustic"},
    {"title": "Midnight City (Extended Remix)"},
    {"title": "Midnight City (Instrumental)"},
    {"title": "Midnight City (Remastered 2024)"},
    {"title": "Midnight City (Radio Edit)"},
    {"title": "Midnight City (Demo)"},
    {"title": "Midnight City (Cover)"},
    {"title": "Midnight City (Sped Up)"},
    {"title": "Midnight City (Taylor's Version)"},
    {"explicit": True},
    {"isrc": "GBAYE6800011"},
    {"duration_ms": 285000},
    {"artist": "The Beatles"},
])
def test_wrong_recording_never_automatically_selected(alternate):
    result=rank_matches(REFERENCE, [candidate(**alternate)])
    assert result["status"] == "rejected"
    assert select_match(result) is None
    assert result["candidates"][0]["rejected"]


def test_versions_match_each_other():
    ref = {**REFERENCE, "title":"Midnight City (Live)", "isrc":None}
    live = candidate(title="Midnight City - Live", isrc=None)
    result = rank_matches(ref, [live])
    assert result["status"] == "auto"


def test_close_tie_requires_manual_selection():
    ref={**REFERENCE, "isrc":None}
    first=candidate("local:one", isrc=None, codec="mp3")
    second=candidate("local:two", isrc=None, codec="flac")
    result=rank_matches(ref,[first, second])
    assert result["status"] == "review"
    assert result["margin"] == 0
    assert select_match(result) is None
    assert select_match(result,"local:one")["id"]=="local:one"


def test_same_isrc_two_sources_prioritizes_metadata_match_before_format():
    first=candidate("local:flac", codec="flac")
    second=candidate("local:mp3", codec="mp3")
    result=rank_matches(REFERENCE,[second,first])
    assert result["status"] == "auto"
    assert result["best"]["id"] == "local:flac"


def test_duration_discrepancy_restricts_even_identical_isrc():
    row=candidate(duration_ms=253000)
    result=rank_matches(REFERENCE,[row])
    assert result["status"] == "review"
    assert select_match(result) is None


def test_unsupported_overrides_never_bypass_hard_rejection():
    bad=candidate("library:bad", title="Midnight City (Remix)")
    good=candidate("library:good", isrc=None, album="Greatest Hits", duration_ms=None)
    ranked=rank_matches(REFERENCE,[bad,good])
    with pytest.raises(ValueError):
        select_match(ranked,"library:bad")
    with pytest.raises(ValueError):
        select_match(ranked,"https://malicious.invalid/audio")
    with pytest.raises(ValueError):
        select_match(ranked,"library:missing")


def test_no_compatible_candidate_and_duplicates():
    none=rank_matches(REFERENCE, [])
    assert none["status"]=="missing"
    invalid=rank_matches(REFERENCE,[{"id":"bad / id","title":"Midnight City"}])
    assert invalid["status"]=="missing"
    dedup=rank_matches(REFERENCE,[candidate("id:one"),candidate("id:one")])
    assert len(dedup["candidates"])==1


def test_score_is_heuristic_not_popularity():
    one=candidate("local:one", bitrate=64, view_count=999999999,
                  likes=100000, popularity=100)
    two=candidate("local:two", bitrate=320, popularity=5)
    decision=rank_matches(REFERENCE,[one,two])
    assert decision["candidates"][0]["score"]==decision["candidates"][1]["score"]


def test_valid_review_cannot_choose_rejected_candidate():
    ref={**REFERENCE,"duration_ms":None,"isrc":None}
    good=candidate("valid",duration_ms=None,isrc=None)
    bad=candidate("wrong",title="Midnight City (Instrumental)",duration_ms=None,isrc=None)
    choice=rank_matches(ref,[bad,good])
    assert choice["status"]=="review"
    assert select_match(choice,"valid")["id"]=="valid"
    with pytest.raises(ValueError):
        select_match(choice,"wrong")
