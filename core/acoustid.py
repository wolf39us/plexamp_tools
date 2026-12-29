"""
AcoustID & Chromaprint audio fingerprinting and metadata lookup integration.
Provides fast fingerprint generation via `fpcalc` and resolution against the AcoustID API.
"""

import json
import logging
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from core.config import load_config

logger = logging.getLogger(__name__)

ACOUSTID_API_URL = "https://api.acoustid.org/v2/lookup"
DEFAULT_USER_AGENT = "PlexampMusicToolkit/1.0.0 (https://github.com/wolf39us/plexamp_scripts)"
_LOOKUP_LOCK = threading.Lock()
_LAST_LOOKUP_AT = 0.0
_LOOKUP_BACKOFF_UNTIL = 0.0
_LOOKUP_BACKOFF_SECONDS = 2.0


def get_acoustid_api_key():
    """Retrieve AcoustID API key from configuration."""
    cfg = load_config()
    return cfg.get("acoustid", {}).get("api_key", "").strip()


def get_acoustid_user_key():
    """Retrieve the optional AcoustID user key used for lookup attribution."""
    cfg = load_config()
    return cfg.get("acoustid", {}).get("user_key", "").strip()


def fingerprint_file(file_path):
    """
    Generate audio fingerprint using Chromaprint's `fpcalc` CLI tool.
    Returns dict with 'duration' (float) and 'fingerprint' (str), or None on failure.
    """
    path = Path(file_path)
    if not path.is_file():
        logger.error("Audio file does not exist: %s", file_path)
        return None

    try:
        res = subprocess.run(
            ["fpcalc", "-json", str(path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if res.returncode != 0:
            logger.error("fpcalc failed with exit code %s: %s", res.returncode, res.stderr)
            return None

        data = json.loads(res.stdout)
        duration = float(data.get("duration", 0))
        fingerprint = data.get("fingerprint", "")
        if duration <= 0 or not fingerprint:
            return None

        return {
            "duration": duration,
            "fingerprint": fingerprint,
        }
    except Exception as e:
        logger.error("Error fingerprinting file %s: %s", file_path, e)
        return None


def lookup_acoustid(duration, fingerprint, api_key=None, meta="recordings+releasegroups+releases+compress"):
    """
    Query AcoustID API for matching recordings and release groups.
    """
    key = api_key or get_acoustid_api_key()
    if not key:
        return {"error": "AcoustID API key is not configured"}

    params = {
        "client": key,
        "duration": int(round(duration)),
        "fingerprint": fingerprint,
        "meta": meta,
        "format": "json",
    }

    # AcoustID treats `+` as the separator between requested metadata fields.
    # urlencode escapes plus signs by default (`%2B`), which can return match
    # IDs without the recordings/release groups requested by the client.
    meta = params.pop("meta")
    query = urllib.parse.urlencode(params)
    query += "&meta=" + urllib.parse.quote(meta, safe="+")
    url = f"{ACOUSTID_API_URL}?{query}"
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "application/json",
    }
    user_key = get_acoustid_user_key()
    if user_key:
        headers["Acoustid-User-Key"] = user_key

    req = urllib.request.Request(url, headers=headers)
    try:
        global _LAST_LOOKUP_AT, _LOOKUP_BACKOFF_UNTIL, _LOOKUP_BACKOFF_SECONDS
        with _LOOKUP_LOCK:
            now = time.monotonic()
            wait = max(0.34 - (now - _LAST_LOOKUP_AT), _LOOKUP_BACKOFF_UNTIL - now)
            if wait > 0:
                time.sleep(wait)
            _LAST_LOOKUP_AT = time.monotonic()
            with urllib.request.urlopen(req, timeout=15) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8"))
                    if payload.get("status") == "ok":
                        _LOOKUP_BACKOFF_SECONDS = 2.0
                        return {"ok": True, "results": payload.get("results", [])}
                    return {"ok": False, "error": payload.get("error", {}).get("message", "AcoustID API error")}
                return {"ok": False, "error": f"HTTP status {resp.status}"}
    except urllib.error.HTTPError as e:
        if e.code == 429:
            with _LOOKUP_LOCK:
                _LOOKUP_BACKOFF_UNTIL = time.monotonic() + _LOOKUP_BACKOFF_SECONDS
                _LOOKUP_BACKOFF_SECONDS = min(_LOOKUP_BACKOFF_SECONDS * 2, 60.0)
        try:
            err_data = json.loads(e.read().decode("utf-8"))
            err_msg = err_data.get("error", {}).get("message", str(e))
        except Exception:
            err_msg = str(e)
        return {"ok": False, "error": f"AcoustID HTTP {e.code}: {err_msg}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def identify_track(file_path, api_key=None):
    """
    High-level helper: Fingerprint file and query AcoustID to identify the track.
    Returns best matches with MusicBrainz recording and release group IDs.
    """
    fp_res = fingerprint_file(file_path)
    if not fp_res:
        return {"ok": False, "error": f"Failed to calculate audio fingerprint for {file_path}"}

    lookup_res = lookup_acoustid(fp_res["duration"], fp_res["fingerprint"], api_key=api_key)
    if not lookup_res.get("ok"):
        return lookup_res

    results = lookup_res.get("results", [])
    matches = []

    for r in results:
        score = r.get("score", 0)
        acoustid_id = r.get("id")
        recordings = r.get("recordings", [])
        for rec in recordings:
            rec_id = rec.get("id")
            title = rec.get("title")
            artists = [a.get("name") for a in rec.get("artists", []) if a.get("name")]
            artist_str = ", ".join(artists) if artists else ""
            release_groups = rec.get("releasegroups", [])

            rg_list = []
            for rg in release_groups:
                rg_list.append({
                    "id": rg.get("id"),
                    "title": rg.get("title"),
                    "type": rg.get("type"),
                    "secondary_types": rg.get("secondarytypes", []),
                })

            matches.append({
                "score": score,
                "acoustid": acoustid_id,
                "recording_id": rec_id,
                "title": title,
                "artist": artist_str,
                "release_groups": rg_list,
            })

    # Sort matches by score descending
    matches.sort(key=lambda m: m["score"], reverse=True)

    return {
        "ok": True,
        "duration": fp_res["duration"],
        "matches": matches,
    }
