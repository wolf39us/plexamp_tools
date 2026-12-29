import os
import urllib.parse
import urllib.request
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from datetime import datetime, timedelta

def test_connection(plex_url, plex_token):
    """
    Test connection to Plex server and return server info + library sections.
    """
    plex_url = plex_url.rstrip("/")
    headers = {
        "Accept": "application/json",
        "X-Plex-Token": plex_token,
    }
    
    # Check server identity
    identity_url = f"{plex_url}/identity"
    try:
        req = urllib.request.Request(identity_url, headers=headers)
        with urllib.request.urlopen(req, timeout=8) as response:
            pass
    except Exception as e:
        return {"ok": False, "error": f"Failed to connect to Plex: {str(e)}"}

    # Fetch sections
    sections_url = f"{plex_url}/library/sections"
    try:
        req = urllib.request.Request(sections_url, headers=headers)
        with urllib.request.urlopen(req, timeout=8) as response:
            content = response.read().decode("utf-8")
            data = json.loads(content)
            directories = data.get("MediaContainer", {}).get("Directory", [])
            sections = []
            for d in directories:
                sections.append({
                    "id": d.get("key"),
                    "title": d.get("title"),
                    "type": d.get("type"),
                    "agent": d.get("agent"),
                    "scanner": d.get("scanner"),
                })
            return {
                "ok": True,
                "sections": sections,
                "server_url": plex_url,
            }
    except Exception as e:
        # Fallback to XML parsing if JSON isn't returned
        try:
            req = urllib.request.Request(sections_url, headers={"X-Plex-Token": plex_token})
            with urllib.request.urlopen(req, timeout=8) as response:
                tree = ET.fromstring(response.read())
                sections = []
                for d in tree.findall("Directory"):
                    sections.append({
                        "id": d.get("key"),
                        "title": d.get("title"),
                        "type": d.get("type"),
                    })
                return {"ok": True, "sections": sections, "server_url": plex_url}
        except Exception as e2:
            return {"ok": False, "error": f"Connected, but failed to fetch sections: {str(e2)}"}


def refresh_full_library(plex_url, plex_token, section_id):
    """Trigger a refresh of the entire music library."""
    plex_url = plex_url.rstrip("/")
    url = f"{plex_url}/library/sections/{section_id}/refresh"
    params = urllib.parse.urlencode({"X-Plex-Token": plex_token})
    full_url = f"{url}?{params}"
    
    try:
        req = urllib.request.Request(full_url, method="GET")
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status == 200:
                return {"ok": True, "message": "Full library refresh initiated successfully."}
            return {"ok": False, "error": f"Plex returned HTTP {resp.status}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def scan_recent_modified_artists(host_root, minutes):
    """Find artist folders containing files modified within the last N minutes."""
    host_path = Path(host_root)
    if not host_path.is_dir():
        return []

    cutoff = datetime.now() - timedelta(minutes=minutes)
    cutoff_ts = cutoff.timestamp()
    
    artists = set()
    for root, dirs, files in os.walk(host_path):
        for f in files:
            fp = Path(root) / f
            try:
                mtime = fp.stat().st_mtime
                if mtime >= cutoff_ts:
                    rel = fp.relative_to(host_path)
                    parts = rel.parts
                    if parts:
                        artists.add(parts[0])
            except OSError:
                continue
    return sorted(list(artists))


def refresh_artist(plex_url, plex_token, section_id, plex_root, artist_name):
    """Trigger an incremental refresh for a single artist path."""
    plex_url = plex_url.rstrip("/")
    plex_root = plex_root.rstrip("/")
    artist_path = f"{plex_root}/{artist_name}"
    
    params = urllib.parse.urlencode({
        "path": artist_path,
        "X-Plex-Token": plex_token,
    })
    url = f"{plex_url}/library/sections/{section_id}/refresh?{params}"
    
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=15) as resp:
            return {"ok": resp.status == 200, "artist": artist_name, "path": artist_path, "status": resp.status}
    except Exception as e:
        return {"ok": False, "artist": artist_name, "path": artist_path, "error": str(e)}
