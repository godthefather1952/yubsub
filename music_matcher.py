"""Independent multi-signal recording matcher. No network or download services.

Confidence is a heuristic matching score, not a calibrated probability.
Ambiguous matches require an explicit choice; incompatible recordings are blocked.
"""
import re
import unicodedata
from difflib import SequenceMatcher

AUTO = 93
REVIEW = 72
MAX_CANDIDATES = 40
ID_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,160}$")
ISRC_PATTERN = re.compile(r"[A-Z]{2}[A-Z0-9]{3}[0-9]{7}$")
TAG_PATTERNS = {
    "live": r"\blive\b|\blive at\b",
    "remix": r"\bremix\b|\brework\b|\bbootleg\b",
    "instrumental": r"\binstrumental\b|\bkaraoke\b",
    "acoustic": r"\bacoustic\b|\bunplugged\b",
    "radio": r"\bradio edit\b|\bsingle edit\b",
    "extended": r"\bextended\b|\bclub mix\b",
    "demo": r"\bdemo\b",
    "cover": r"\bcover\b|\btribute\b",
    "remaster": r"\bremaster(?:ed)?\b",
    "rerecorded": r"\bre recorded\b|\bre recording\b|\btaylors version\b",
    "sped_up": r"\bsped up\b|\bnightcore\b",
    "slowed": r"\bslowed\b",
    "clean": r"\bclean\b|\bcensored\b",
}
TAGS = {k: re.compile(v) for k, v in TAG_PATTERNS.items()}
BRACKETS = re.compile(r"\(([^)]{1,120})\)|\[([^\]]{1,120})\]")
TAIL = re.compile(r"\s+[-–—]\s+(.+)$")
FEAT = re.compile(r"\b(?:feat|ft|featuring)\.?\s+.+", re.I)


def normalize(value):
    value = unicodedata.normalize("NFKD", str(value or "")[:600].casefold())
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = value.replace("&", " and ").replace("+", " and ")
    value = value.replace("\u2019", "").replace("'", "").replace(chr(96), "")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", value)).strip()


def version_tags(title, version=None):
    title = str(title or "")
    pieces = [a or b for a, b in BRACKETS.findall(title)]
    tail = TAIL.search(title)
    if tail:
        pieces.append(tail.group(1))
    if version:
        pieces.append(str(version))
    return {k for p in pieces for k, pattern in TAGS.items()
            if pattern.search(normalize(p))}


def base_title(title):
    title = str(title or "")
    def strip_if_version(match):
        p = match.group(1) or match.group(2)
        return " " if FEAT.search(p) or version_tags("(" + p + ")") else match.group(0)
    title = BRACKETS.sub(strip_if_version, title)
    tail = TAIL.search(title)
    if tail and (FEAT.search(tail.group(1)) or version_tags(" - " + tail.group(1))):
        title = title[:tail.start()]
    title = re.sub(r"\s+\b(?:feat|ft|featuring)\.?\s+.*$", "", title, flags=re.I)
    return normalize(title)


def primary_artist(value):
    if isinstance(value, dict):
        value = value.get("name")
    if isinstance(value, list):
        first = value[0] if value else ""
        value = first.get("name") if isinstance(first, dict) else first
    # Keep comma/& within official artist names ("Tyler, The Creator",
    # "Earth, Wind & Fire"); only cut explicit guest-credit clauses.
    value = re.split(r"\s+(?:feat\.?|ft\.?|featuring|with)\s+",
                     str(value or ""), maxsplit=1, flags=re.I)[0]
    return normalize(value)


def similar(a, b):
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    a_tokens, b_tokens = set(a.split()), set(b.split())
    jaccard = len(a_tokens & b_tokens) / len(a_tokens | b_tokens)
    return min(1.0, 0.66 * SequenceMatcher(None, a, b).ratio() + 0.34 * jaccard)


def isrc(item):
    val = re.sub(r"[^A-Za-z0-9]", "", str(item.get("isrc") or "")).upper()
    return val if ISRC_PATTERN.fullmatch(val) else None


def seconds(item):
    raw = item.get("duration_ms")
    if raw is None and item.get("duration_seconds") is not None:
        try:
            raw = float(item["duration_seconds"]) * 1000
        except (TypeError, ValueError):
            return None
    try:
        result = float(raw) / 1000
        return round(result, 2) if 0 < result < 86400 else None
    except (TypeError, ValueError):
        return None


def grade(reference, candidate):
    if not isinstance(candidate, dict):
        return None
    cid = candidate.get("id")
    if not isinstance(cid, str) or not ID_PATTERN.fullmatch(cid):
        return None
    ts = similar(base_title(reference.get("title")), base_title(candidate.get("title")))
    artist_a = primary_artist(reference.get("artist") or reference.get("artists"))
    artist_b = primary_artist(candidate.get("artist") or candidate.get("artists"))
    ars = similar(artist_a, artist_b)
    issues = []
    if ts < 0.48:
        issues.append("Different track title")
    if ars < 0.56:
        issues.append("Different primary artist")
    versions = version_tags(reference.get("title"), reference.get("version")) ^ version_tags(
        candidate.get("title"), candidate.get("version"))
    if versions:
        issues.append("Recording version mismatch: " + ", ".join(sorted(versions)))
    code_a, code_b = isrc(reference), isrc(candidate)
    exact_isrc = bool(code_a and code_b and code_a == code_b)
    if code_a and code_b and not exact_isrc:
        issues.append("Different ISRC")
    dur_a, dur_b = seconds(reference), seconds(candidate)
    gap, dur_score = None, 0
    if dur_a is not None and dur_b is not None:
        gap = abs(dur_a - dur_b)
        if gap > max(12, 0.06 * dur_a):
            issues.append("Duration mismatch")
        elif gap <= 1.5:
            dur_score = 15
        elif gap <= 3.5:
            dur_score = 12
        elif gap <= 6:
            dur_score = 7
        elif gap <= 10:
            dur_score = 2
    clean_a, clean_b = reference.get("explicit"), candidate.get("explicit")
    if isinstance(clean_a, bool) and isinstance(clean_b, bool) and clean_a != clean_b:
        issues.append("Clean/explicit edition mismatch")
    alb_a, alb_b = normalize(reference.get("album")), normalize(candidate.get("album"))
    alb_points = 3 if not alb_a or not alb_b else 5 * similar(alb_a, alb_b)
    score = min(100, round(45 * ts + 30 * ars + dur_score + alb_points +
                           (0 if versions else 5) + (15 if exact_isrc else 0)))
    fmt = normalize(candidate.get("codec") or candidate.get("format"))
    quality = {"flac": 3, "alac": 3, "wav": 3, "opus": 2, "aac": 2, "mp3": 1}.get(fmt, 0)
    return {
        "id": cid, "title": str(candidate.get("title") or "")[:230],
        "artist": str(candidate.get("artist") or "")[:230],
        "source": str(candidate.get("source") or "")[:100],
        "score": score, "rejected": bool(issues), "reasons": issues,
        "isrc_exact": exact_isrc, "duration_gap": gap,
        "title_similarity": round(ts, 3), "artist_similarity": round(ars, 3),
        "artist_known": bool(artist_a and artist_b), "quality_rank": quality,
        "review_only": bool(candidate.get("review_only")),
        "catalog_song": bool(candidate.get("catalog_song")),
    }


def rank_matches(reference, candidates, limit=5):
    """Rank at most 40 candidates; only an unambiguous match gets auto approval."""
    if not isinstance(reference, dict) or not isinstance(candidates, (tuple, list)):
        raise TypeError("Expected metadata and a list of audio candidates.")
    seen, scored = set(), []
    for candidate in candidates[:MAX_CANDIDATES]:
        row = grade(reference, candidate)
        if row and row["id"] not in seen:
            seen.add(row["id"])
            scored.append(row)
    scored.sort(key=lambda r: (not r["rejected"], r["score"],
                               r["catalog_song"], r["quality_rank"], r["id"]), reverse=True)
    compatible = [row for row in scored if not row["rejected"]]
    if not compatible:
        return {"status": "rejected" if scored else "missing", "confidence": 0,
                "best": None, "candidates": scored[:limit],
                "reason": "No compatible recording"}
    best = compatible[0]
    second = compatible[1] if len(compatible) > 1 else None
    margin = best["score"] - second["score"] if second else 100
    same_recording = bool(second and best["isrc_exact"] and second["isrc_exact"]
                          and best["title_similarity"] >= .93
                          and second["title_similarity"] >= .93)
    if same_recording:
        margin = 100
    # Even matching ISRC metadata must not auto-approve a 10-second mismatch.
    evidence = best["artist_known"] and (
        (best["duration_gap"] is not None and best["duration_gap"] <= 3.5)
        or (best["isrc_exact"] and best["duration_gap"] is None))
    # Public YouTube Music "Songs" results carry separately sourced artist,
    # title, version and duration metadata. Two effectively identical catalog
    # uploads should not force ordinary users through a review screen.
    trusted_catalog = (
        best.get("catalog_song") and not best["review_only"]
        and best["score"] >= AUTO
        and best["title_similarity"] >= .97
        and best["artist_similarity"] >= .94
        and best["duration_gap"] is not None
        and best["duration_gap"] <= 3.5
    )
    # Do not infer authorization or recording identity from title alone.
    if trusted_catalog:
        status, reason = "auto", "Verified YouTube Music catalog song match"
    elif not best.get("review_only") and best["score"] >= AUTO and evidence and margin >= 8:
        status, reason = "auto", "Strong unambiguous recording match"
    elif best["score"] >= REVIEW:
        status, reason = "review", ("Verify YouTube Music recording before download"
                                    if best.get("review_only") else "Manual confirmation required")
    else:
        status, reason = "rejected", "No candidate reached the review threshold"
    return {"status": status, "confidence": best["score"], "margin": margin,
            "best": best if status != "rejected" else None,
            "candidates": scored[:limit], "reason": reason}


def select_match(ranked, choice=None):
    """Explicit selections are checked against freshly ranked candidate IDs."""
    if choice is not None:
        if not isinstance(choice, str) or not ID_PATTERN.fullmatch(choice):
            raise ValueError("Invalid recording selection.")
        for row in ranked.get("candidates", []):
            if row["id"] == choice and not row["rejected"] and row["score"] >= REVIEW:
                return row
        raise ValueError("Selected recording is incompatible or no longer available.")
    if ranked.get("status") == "auto":
        return ranked["best"]
    return None
