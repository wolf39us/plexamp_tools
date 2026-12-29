import os
import re
import json
import time
import shutil
import sqlite3
import tempfile
import subprocess
import urllib.request
import urllib.parse
import urllib.error
from pathlib import Path

# Supported audio extensions
AUDIO_EXTENSIONS = {".flac", ".mp3", ".m4a"}

# Regex patterns
DELUXE_REGEX = re.compile(
    r"\b(deluxe|bonus|remaster(ed)?|anniversary|expanded|special edition|box set|collector|edition|live at|live in)\b",
    re.IGNORECASE,
)
CLEAN_TITLE_REGEX = re.compile(
    r"(\s*[\(\[\{]\s*(?:deluxe|bonus|remaster(?:ed)?|\d{4}\s*remaster|expanded|special\s*edition|anniversary|collector(?:'s)?\s*edition|disc\s*\d+|bonus\s*tracks?)[^\)\]\}]*[\)\]\}])",
    re.IGNORECASE,
)

# English-speaking countries priority ranking
COUNTRY_PRIORITY = {
    "US": 100,  # United States (User explicitly requested closest to USA)
    "GB": 85,   # United Kingdom
    "CA": 80,   # Canada
    "AU": 75,   # Australia
    "NZ": 70,   # New Zealand
    "IE": 65,   # Ireland
    "XW": 50,   # Worldwide
    "XE": 40,   # Europe
}

MB_USER_AGENT = "PlexampMusicToolkit/1.0.0 ( https://github.com/wolf39us/plexamp_scripts )"
MB_LAST_REQUEST_TIME = 0.0


def _rate_limited_mb_get(url, max_retries=4):
    """
    Polite rate-limited GET request to MusicBrainz API.
    Enforces at least 1.1s spacing and handles HTTP 503 backoff.
    """
    global MB_LAST_REQUEST_TIME
    headers = {"User-Agent": MB_USER_AGENT, "Accept": "application/json"}

    for attempt in range(max_retries):
        elapsed = time.time() - MB_LAST_REQUEST_TIME
        if elapsed < 1.15:
            time.sleep(1.15 - elapsed)

        req = urllib.request.Request(url, headers=headers)
        try:
            MB_LAST_REQUEST_TIME = time.time()
            with urllib.request.urlopen(req, timeout=12) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    return data
        except urllib.error.HTTPError as e:
            if e.code == 503:
                retry_after = int(e.headers.get("Retry-After", 2))
                time.sleep(retry_after + (attempt * 0.75))
            elif e.code in (404, 400):
                return None
            else:
                time.sleep(1.0 + attempt)
        except Exception:
            time.sleep(1.0 + attempt)

    return None


def _deezer_get(url):
    """GET request to Deezer API."""
    headers = {"User-Agent": "PlexampMusicToolkit/1.0", "Accept": "application/json"}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8"))
    except Exception:
        pass
    return None


def init_db(db_path):
    """Initialize SQLite database for cached metadata queries and tag backups."""
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS release_cache (
        cache_key TEXT PRIMARY KEY,
        provider TEXT NOT NULL,
        data_json TEXT NOT NULL,
        cached_at REAL NOT NULL
    );
    """)
    conn.execute("""
    CREATE TABLE IF NOT EXISTS tag_backups (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_path TEXT NOT NULL,
        album_path TEXT NOT NULL,
        backup_file TEXT NOT NULL,
        original_tags_json TEXT NOT NULL,
        applied_tags_json TEXT NOT NULL,
        status TEXT NOT NULL,
        created_at REAL NOT NULL
    );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_backup_album ON tag_backups(album_path);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_backup_file ON tag_backups(file_path);")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS ignored_release_albums (
        album_path TEXT PRIMARY KEY,
        artist TEXT NOT NULL DEFAULT '',
        album TEXT NOT NULL DEFAULT '',
        ignored_at REAL NOT NULL
    );
    """)
    conn.execute("""
    CREATE TABLE IF NOT EXISTS latest_release_scan (
        state_id INTEGER PRIMARY KEY CHECK (state_id = 1),
        scan_id TEXT NOT NULL,
        data_json TEXT NOT NULL,
        saved_at REAL NOT NULL
    );
    """)
    conn.commit()
    return conn


def save_latest_scan_result(db_conn, scan_id, result):
    db_conn.execute(
        """
        INSERT OR REPLACE INTO latest_release_scan (state_id, scan_id, data_json, saved_at)
        VALUES (1, ?, ?, ?)
        """,
        (scan_id, json.dumps(result), time.time()),
    )
    db_conn.commit()


def get_latest_scan_result(db_conn):
    row = db_conn.execute(
        "SELECT scan_id, data_json, saved_at FROM latest_release_scan WHERE state_id = 1"
    ).fetchone()
    if not row:
        return None
    try:
        return {"scan_id": row[0], "result": json.loads(row[1]), "saved_at": row[2]}
    except (TypeError, json.JSONDecodeError):
        return None


def get_ignored_release_albums(db_conn):
    rows = db_conn.execute(
        "SELECT album_path, artist, album, ignored_at FROM ignored_release_albums ORDER BY artist, album"
    ).fetchall()
    return [
        {"album_path": row[0], "artist": row[1], "album": row[2], "ignored_at": row[3]}
        for row in rows
    ]


def ignore_release_album(db_conn, album_path, artist="", album=""):
    path = str(Path(album_path).resolve())
    db_conn.execute(
        "INSERT OR REPLACE INTO ignored_release_albums (album_path, artist, album, ignored_at) VALUES (?, ?, ?, ?)",
        (path, artist or "", album or "", time.time()),
    )
    state = get_latest_scan_result(db_conn)
    if state:
        result = state["result"]
        old_count = len(result.get("albums", []))
        result["albums"] = [
            item for item in result.get("albums", [])
            if str(Path(item.get("album_dir", "")).resolve()) != path
        ]
        if len(result["albums"]) != old_count:
            result["problem_count"] = len(result["albums"])
            result["ignored_count"] = result.get("ignored_count", 0) + 1
            save_latest_scan_result(db_conn, state["scan_id"], result)
    db_conn.commit()
    return {"ok": True, "album_path": path}


def unignore_release_album(db_conn, album_path):
    path = str(Path(album_path).resolve())
    cursor = db_conn.execute("DELETE FROM ignored_release_albums WHERE album_path = ?", (path,))
    db_conn.commit()
    return {"ok": cursor.rowcount > 0, "album_path": path}


def remove_applied_albums_from_latest_scan(db_conn, scan_id, album_dirs):
    """Remove successfully applied albums from the saved actionable result set."""
    state = get_latest_scan_result(db_conn)
    if not state or state["scan_id"] != scan_id:
        return 0

    applied_paths = {str(Path(path).resolve()) for path in album_dirs}
    result = state["result"]
    albums = result.get("albums", [])
    remaining = [a for a in albums if str(Path(a.get("album_dir", "")).resolve()) not in applied_paths]
    removed = len(albums) - len(remaining)
    if not removed:
        return 0

    result["albums"] = remaining
    result["problem_count"] = len(remaining)
    result["clean_albums"] = result.get("clean_albums", 0) + removed
    result["applied_count"] = result.get("applied_count", 0) + removed
    save_latest_scan_result(db_conn, scan_id, result)
    return removed


def clean_album_title(title):
    """Strip deluxe, remaster, or edition brackets/parentheses from an album title."""
    if not title:
        return ""
    cleaned = CLEAN_TITLE_REGEX.sub("", title).strip()
    return cleaned if cleaned else title.strip()


def _tag_text(value):
    """Normalize ffprobe/metaflac tag values for comparisons and display."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple, set)):
        values = sorted(value, key=str) if isinstance(value, set) else value
        return "; ".join(str(item).strip() for item in values if item is not None and str(item).strip())
    return str(value).strip()


def extract_flac_tags(file_path):
    """Extract all Vorbis tags from a FLAC file using metaflac."""
    tags = {}
    raw_lines = []
    try:
        res = subprocess.run(
            ["metaflac", "--export-tags-to=-", str(file_path)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                if "=" in line:
                    raw_lines.append(line)
                    k, v = line.split("=", 1)
                    k_upper = k.strip().upper()
                    v_strip = v.strip()
                    if k_upper not in tags:
                        tags[k_upper] = v_strip
                    elif isinstance(tags[k_upper], list):
                        tags[k_upper].append(v_strip)
                    else:
                        tags[k_upper] = [tags[k_upper], v_strip]
    except Exception:
        pass
    return tags, raw_lines


def extract_audio_tags(file_path):
    """Extract tags from FLAC, MP3, or M4A."""
    p = Path(file_path)
    ext = p.suffix.lower()
    if ext == ".flac":
        tags, raw_lines = extract_flac_tags(p)
        return tags, raw_lines

    # Fallback using ffprobe
    tags = {}
    raw_lines = []
    try:
        res = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-show_entries", "format_tags:stream_tags",
                "-of", "json",
                str(p),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode == 0:
            data = json.loads(res.stdout)
            fmt_tags = data.get("format", {}).get("tags", {})
            for k, v in fmt_tags.items():
                tags[k.upper()] = v
                raw_lines.append(f"{k}={v}")
    except Exception:
        pass
    return tags, raw_lines


def scan_album(album_dir):
    """
    Inspect all audio tracks in an album directory.
    Returns aggregated metadata and diagnosis of date issues or split MBIDs.
    """
    album_path = Path(album_dir)
    if not album_path.is_dir():
        return None

    audio_files = []
    for f in sorted(album_path.iterdir()):
        if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS:
            audio_files.append(f)

    if not audio_files:
        return None

    tracks_data = []
    album_names = set()
    artist_names = set()
    album_mbids = set()
    release_group_ids = set()
    dates = set()
    orig_dates = set()
    years = set()
    orig_years = set()
    countries = set()

    for f in audio_files:
        tags, _ = extract_audio_tags(f)
        artist = _tag_text(tags.get("ALBUMARTIST") or tags.get("ARTIST"))
        album = _tag_text(tags.get("ALBUM")) or album_path.name
        d = _tag_text(tags.get("DATE"))
        od = _tag_text(tags.get("ORIGINALDATE"))
        y = _tag_text(tags.get("YEAR"))
        oy = _tag_text(tags.get("ORIGINALYEAR"))
        mbid = _tag_text(tags.get("MUSICBRAINZ_ALBUMID"))
        rgid = _tag_text(tags.get("MUSICBRAINZ_RELEASEGROUPID"))
        recording_id = _tag_text(tags.get("MUSICBRAINZ_TRACKID"))
        acoustid_id = _tag_text(tags.get("ACOUSTID_ID"))
        country = _tag_text(tags.get("RELEASECOUNTRY"))

        if album:
            album_names.add(album)
        if artist:
            artist_names.add(artist)
        if mbid:
            album_mbids.add(mbid)
        if rgid:
            release_group_ids.add(rgid)
        if d:
            dates.add(d)
        if od:
            orig_dates.add(od)
        if y:
            years.add(y)
        if oy:
            orig_years.add(oy)
        if country:
            countries.add(country)

        tracks_data.append({
            "path": str(f),
            "filename": f.name,
            "artist": artist,
            "album": album,
            "date": d,
            "orig_date": od,
            "year": y,
            "orig_year": oy,
            "mbid": mbid,
            "rgid": rgid,
            "recording_id": recording_id,
            "acoustid_id": acoustid_id,
            "country": country,
        })

    # Pick representative values
    rep_artist = sorted(list(artist_names))[0] if artist_names else album_path.parent.name
    rep_album = sorted(list(album_names))[0] if album_names else album_path.name
    rep_date = sorted(list(dates))[0] if dates else ""
    rep_orig_date = sorted(list(orig_dates))[0] if orig_dates else ""
    rep_year = sorted(list(years))[0] if years else ""
    rep_orig_year = sorted(list(orig_years))[0] if orig_years else ""
    rep_rgid = sorted(list(release_group_ids))[0] if release_group_ids else ""

    # Detect issues
    has_split_mbids = len(album_mbids) > 1
    has_mixed_album_tags = len(album_names) > 1
    has_date_mismatch = False

    # Check if dates differ from original dates
    if rep_date and rep_orig_date and rep_date[:4] != rep_orig_date[:4]:
        has_date_mismatch = True
    elif rep_year and rep_orig_year and rep_year[:4] != rep_orig_year[:4]:
        has_date_mismatch = True
    elif rep_date and rep_date.startswith("0001"):
        has_date_mismatch = True
    elif not rep_date and rep_orig_date:
        has_date_mismatch = True

    # Check track-level date inconsistencies
    if len(dates) > 1 or len(years) > 1:
        has_date_mismatch = True

    is_problematic = has_split_mbids or has_date_mismatch or has_mixed_album_tags

    return {
        "album_dir": str(album_path),
        "artist": rep_artist,
        "album": rep_album,
        "track_count": len(audio_files),
        "dates": sorted(list(dates)),
        "orig_dates": sorted(list(orig_dates)),
        "years": sorted(list(years)),
        "orig_years": sorted(list(orig_years)),
        "current_date": rep_date,
        "current_orig_date": rep_orig_date,
        "current_year": rep_year or (rep_date[:4] if rep_date else ""),
        "current_orig_year": rep_orig_year or (rep_orig_date[:4] if rep_orig_date else ""),
        "album_mbids": sorted(list(album_mbids)),
        "release_group_id": rep_rgid,
        "countries": sorted(list(countries)),
        "has_split_mbids": has_split_mbids,
        "has_mixed_album_tags": has_mixed_album_tags,
        "has_date_mismatch": has_date_mismatch,
        "is_problematic": is_problematic,
        "tracks": tracks_data,
    }


def query_canonical_musicbrainz(artist, album, release_group_id=None, db_conn=None,
                                allow_title_search=True):
    """
    Return the first official standard studio-album release in the US, falling
    back to the earliest English-speaking market represented in MusicBrainz.
    Release-group first-release-date is deliberately not used: it can describe
    an earlier non-US release or an album track's single release.
    """
    clean_alb = clean_album_title(album)
    cache_key = f"mb-studio-market-v4:{release_group_id or ''}:{artist}:{clean_alb}:{int(allow_title_search)}"

    if db_conn:
        row = db_conn.execute(
            "SELECT data_json FROM release_cache WHERE cache_key = ?", (cache_key,)
        ).fetchone()
        if row:
            try:
                return json.loads(row[0])
            except Exception:
                pass

    def norm_title(value):
        return re.sub(r"[^a-z0-9]+", "", (value or "").casefold())

    def artist_matches(group):
        expected = norm_title(artist)
        phrases = [group.get("artist-credit-phrase") or ""]
        credits = group.get("artist-credit") or []
        phrases.extend(
            entry.get("name") or (entry.get("artist") or {}).get("name") or ""
            for entry in credits if isinstance(entry, dict)
        )
        return any(norm_title(phrase) == expected for phrase in phrases if phrase)

    def is_studio_album(group):
        excluded_types = {"Compilation", "Live", "Remix", "Soundtrack"}
        return (
            (group.get("primary-type") or "").casefold() == "album"
            and not set(group.get("secondary-types") or []).intersection(excluded_types)
        )

    groups = []
    # A track's tagged release-group ID can point to a single or EP. Keep it
    # only if it is itself a matching studio album; otherwise find the album
    # by its folder title and credited artist.
    if release_group_id:
        rg_url = f"https://musicbrainz.org/ws/2/release-group/{urllib.parse.quote(release_group_id)}?inc=artists&fmt=json"
        rg_data = _rate_limited_mb_get(rg_url)
        if rg_data:
            groups.append(rg_data)

    matching_groups = [
        group for group in groups
        if is_studio_album(group)
        and norm_title(group.get("title")) == norm_title(clean_alb)
        and artist_matches(group)
    ]

    if not matching_groups:
        if not allow_title_search:
            return None
        q = f'artist:"{artist}" AND releasegroup:"{clean_alb}"'
        url = f"https://musicbrainz.org/ws/2/release-group/?query={urllib.parse.quote(q)}&fmt=json"
        data = _rate_limited_mb_get(url)
        if not data or not data.get("release-groups"):
            # Fallback broader query
            q_broad = f"{artist} {clean_alb}"
            url_broad = f"https://musicbrainz.org/ws/2/release-group/?query={urllib.parse.quote(q_broad)}&fmt=json"
            data = _rate_limited_mb_get(url_broad)
            if not data or not data.get("release-groups"):
                return None

        search_groups = data.get("release-groups", []) if data else []
        matching_groups = [
            group for group in search_groups
            if is_studio_album(group)
            and norm_title(group.get("title")) == norm_title(clean_alb)
            and artist_matches(group)
        ]

    if not matching_groups:
        return None

    chosen_rg = matching_groups[0]
    rgid = chosen_rg.get("id")
    if not rgid:
        return None

    # Fetch all releases in this Release Group (up to 100)
    rel_url = f"https://musicbrainz.org/ws/2/release?release-group={rgid}&limit=100&fmt=json"
    rel_data = _rate_limited_mb_get(rel_url)
    releases = rel_data.get("releases", []) if rel_data else []

    scored_releases = []
    for r in releases:
        status = (r.get("status") or "").lower()
        if status != "official":
            # Strongly penalize non-official
            status_penalty = -200
        else:
            status_penalty = 50

        title = r.get("title") or ""
        disambig = r.get("disambiguation") or ""
        country = r.get("country") or ""
        r_date = r.get("date") or ""

        # Penalize deluxe / remaster / bonus
        is_deluxe = bool(DELUXE_REGEX.search(disambig) or DELUXE_REGEX.search(title))
        deluxe_penalty = -120 if is_deluxe else 60

        # English-speaking countries score
        country_score = COUNTRY_PRIORITY.get(country, 15)

        # Only use dates for actual preferred-market, official, non-deluxe
        # releases. Prefer US over GB/CA/AU/NZ/IE; worldwide/Europe are not
        # substitutes for a dated English-speaking market release.
        if status == "official" and r_date and country in {"US", "GB", "CA", "AU", "NZ", "IE"} and not is_deluxe:
            scored_releases.append((country_score, r_date, r))

    scored_releases.sort(key=lambda item: (-item[0], item[1]))
    best_release = scored_releases[0][2] if scored_releases else None

    if not best_release:
        return None

    # Canonical date is the selected album release's date, never the release
    # group's global first-release-date.
    canon_date = best_release.get("date") if best_release else ""
    canon_release_id = best_release["id"] if best_release else None
    canon_country = best_release.get("country") if best_release else "US"

    canon_year = canon_date[:4] if canon_date else ""

    res = {
        "provider": "musicbrainz",
        "release_group_id": rgid,
        "release_id": canon_release_id,
        "canonical_date": canon_date,
        "canonical_year": canon_year,
        "country": canon_country,
        "disambiguation": best_release.get("disambiguation", "") if best_release else "",
        "release_title": best_release.get("title", album) if best_release else album,
        "first_release_date": canon_date,
        "candidate_count": len(releases),
    }

    if db_conn:
        db_conn.execute(
            """
            INSERT OR REPLACE INTO release_cache (cache_key, provider, data_json, cached_at)
            VALUES (?, 'musicbrainz', ?, ?)
            """,
            (cache_key, json.dumps(res), time.time()),
        )
        db_conn.commit()

    return res


def query_musicbrainz_recording_original(recording_id, db_conn=None):
    """Return the earliest official release for a tagged MusicBrainz recording."""
    cache_key = f"mb-recording:{recording_id}"
    if db_conn:
        row = db_conn.execute(
            "SELECT data_json FROM release_cache WHERE cache_key = ?", (cache_key,)
        ).fetchone()
        if row:
            try:
                return json.loads(row[0])
            except Exception:
                pass

    url = f"https://musicbrainz.org/ws/2/recording/{urllib.parse.quote(recording_id)}?inc=releases&fmt=json"
    data = _rate_limited_mb_get(url)
    if not data:
        return None

    first_date = data.get("first-release-date") or ""
    releases = [r for r in data.get("releases", []) if r.get("date")]
    if not first_date and releases:
        first_date = min(r["date"] for r in releases)
    if not first_date:
        return None

    candidates = [r for r in releases if r.get("date", "")[:4] == first_date[:4]]
    official = [r for r in candidates if (r.get("status") or "").lower() == "official"]
    if official:
        candidates = official
    candidates.sort(
        key=lambda r: (
            COUNTRY_PRIORITY.get(r.get("country") or "", 0),
            r.get("date") == first_date,
        ),
        reverse=True,
    )
    best = candidates[0] if candidates else {}
    release_group = best.get("release-group") or {}
    result = {
        "provider": "musicbrainz recording",
        "canonical_date": first_date,
        "canonical_year": first_date[:4],
        "release_id": best.get("id"),
        "release_group_id": release_group.get("id"),
        "country": best.get("country") or "US",
        "release_title": best.get("title") or data.get("title") or "",
        "recording_id": recording_id,
    }
    if db_conn:
        db_conn.execute(
            "INSERT OR REPLACE INTO release_cache (cache_key, provider, data_json, cached_at) VALUES (?, 'musicbrainz_recording', ?, ?)",
            (cache_key, json.dumps(result), time.time()),
        )
        db_conn.commit()
    return result


def query_musicbrainz_group_first_date(release_group_id, db_conn=None):
    """Fetch only a release group's first date for low-cost date validation."""
    cache_key = f"mb-group-date:{release_group_id}"
    if db_conn:
        row = db_conn.execute(
            "SELECT data_json FROM release_cache WHERE cache_key = ?", (cache_key,)
        ).fetchone()
        if row:
            try:
                return json.loads(row[0])
            except Exception:
                pass

    url = f"https://musicbrainz.org/ws/2/release-group/{urllib.parse.quote(release_group_id)}?fmt=json"
    data = _rate_limited_mb_get(url)
    first_date = data.get("first-release-date") or "" if data else ""
    if not first_date:
        return None
    result = {
        "provider": "musicbrainz release group",
        "canonical_date": first_date,
        "canonical_year": first_date[:4],
        "release_group_id": release_group_id,
        "release_title": data.get("title", ""),
    }
    if db_conn:
        db_conn.execute(
            "INSERT OR REPLACE INTO release_cache (cache_key, provider, data_json, cached_at) VALUES (?, 'musicbrainz_group_date', ?, ?)",
            (cache_key, json.dumps(result), time.time()),
        )
        db_conn.commit()
    return result


def query_musicbrainz_release_group_for_release(release_id, db_conn=None):
    """Resolve a release's release-group ID for consistent MBID updates."""
    cache_key = f"mb-release-group:{release_id}"
    if db_conn:
        row = db_conn.execute(
            "SELECT data_json FROM release_cache WHERE cache_key = ?", (cache_key,)
        ).fetchone()
        if row:
            try:
                return json.loads(row[0])
            except Exception:
                pass

    url = f"https://musicbrainz.org/ws/2/release/{urllib.parse.quote(release_id)}?inc=release-groups&fmt=json"
    data = _rate_limited_mb_get(url)
    group = data.get("release-group") if data else None
    if not group or not group.get("id"):
        return None
    result = {"release_group_id": group["id"], "release_group_title": group.get("title", "")}
    if db_conn:
        db_conn.execute(
            "INSERT OR REPLACE INTO release_cache (cache_key, provider, data_json, cached_at) VALUES (?, 'musicbrainz_release_group', ?, ?)",
            (cache_key, json.dumps(result), time.time()),
        )
        db_conn.commit()
    return result


def cross_check_album_original_date(album_info, db_conn=None):
    """Check the tagged date against the market release of the studio album."""
    # Recording and release-group first dates may belong to a single, so use
    # the folder's album title and require a matching studio-album group.
    result = query_canonical_musicbrainz(
        album_info["artist"], album_info["album"],
        release_group_id=album_info.get("release_group_id"), db_conn=db_conn,
        allow_title_search=album_info.get("track_count", 0) > 1,
    )
    matched_by = result.get("matched_by") if result else None
    if not result:
        result = query_acoustid_studio_album(album_info, db_conn=db_conn)
    if result and result.get("canonical_date"):
        result["matched_by"] = result.get("matched_by") or matched_by or "MusicBrainz studio album market release"
        return result
    return None


def query_acoustid_studio_album(album_info, db_conn=None):
    """Use a fingerprint to find the tagged studio album, never a single/compilation."""
    tracks = album_info.get("tracks") or []
    if not tracks or not tracks[0].get("path"):
        return None
    try:
        from core.acoustid import identify_track

        identified = identify_track(tracks[0]["path"])
        if not identified.get("ok"):
            return None
        for match in identified.get("matches", []):
            try:
                if float(match.get("score", 0)) < 0.8:
                    continue
            except (TypeError, ValueError):
                continue
            for group in match.get("release_groups", []):
                if (group.get("type") or "").casefold() != "album":
                    continue
                if set(group.get("secondary_types") or []).intersection(
                    {"Compilation", "Live", "Remix", "Soundtrack"}
                ):
                    continue
                if clean_album_title(group.get("title") or "").casefold() != clean_album_title(album_info["album"]).casefold():
                    continue
                result = query_canonical_musicbrainz(
                    album_info["artist"], album_info["album"],
                    release_group_id=group.get("id"), db_conn=db_conn,
                    allow_title_search=False,
                )
                if result:
                    result["matched_by"] = "AcoustID fingerprint → MusicBrainz studio album"
                    result["acoustid_score"] = match.get("score")
                    return result
    except Exception:
        return None
    return None


def query_canonical_deezer(artist, album, db_conn=None):
    """
    Query Deezer for canonical album release date.
    Filters out compilations and deluxe editions.
    """
    clean_alb = clean_album_title(album)
    cache_key = f"deezer-studio-v2:{artist}:{clean_alb}"

    if db_conn:
        row = db_conn.execute(
            "SELECT data_json FROM release_cache WHERE cache_key = ?", (cache_key,)
        ).fetchone()
        if row:
            try:
                return json.loads(row[0])
            except Exception:
                pass

    q = f'artist:"{artist}" album:"{clean_alb}"'
    url = f"https://api.deezer.com/search/album?q={urllib.parse.quote(q)}"
    data = _deezer_get(url)
    if not data or not data.get("data"):
        # Fallback broader query
        q_broad = f"{artist} {clean_alb}"
        url_broad = f"https://api.deezer.com/search/album?q={urllib.parse.quote(q_broad)}"
        data = _deezer_get(url_broad)
        if not data or not data.get("data"):
            return None

    albums = data.get("data", [])
    # Filter out compilations and deluxe
    def normalized(value):
        return re.sub(r"[^a-z0-9]+", "", (value or "").casefold())

    clean_candidates = []
    for a in albums:
        if a.get("record_type") != "album":
            continue
        title = a.get("title") or ""
        credited_artist = (a.get("artist") or {}).get("name") or ""
        if (
            DELUXE_REGEX.search(title)
            or normalized(title) != normalized(clean_alb)
            or normalized(credited_artist) != normalized(artist)
        ):
            continue
        clean_candidates.append(a)

    if not clean_candidates:
        return None
    target = clean_candidates[0]
    album_id = target.get("id")

    # Fetch detailed album info
    detail_url = f"https://api.deezer.com/album/{album_id}"
    detail = _deezer_get(detail_url)
    if not detail:
        detail = target

    release_date = detail.get("release_date") or ""
    res = {
        "provider": "deezer",
        "deezer_id": album_id,
        "canonical_date": release_date,
        "canonical_year": release_date[:4] if release_date else "",
        "country": "US",
        "release_title": detail.get("title", album),
        "label": detail.get("label", ""),
        "upc": detail.get("upc", ""),
    }

    if db_conn:
        db_conn.execute(
            """
            INSERT OR REPLACE INTO release_cache (cache_key, provider, data_json, cached_at)
            VALUES (?, 'deezer', ?, ?)
            """,
            (cache_key, json.dumps(res), time.time()),
        )
        db_conn.commit()

    return res


def resolve_canonical_album(album_info, preferred_provider="smart", db_conn=None):
    """
    Resolve the canonical release metadata for an album using the preferred provider:
    - 'smart' (default): Queries Deezer for ultra-reliable original release dates,
      and queries MusicBrainz (or AcoustID) for canonical Release IDs (MBIDs) and
      Release Group IDs. If both have dates, chooses the earliest valid release date
      to eliminate remaster date jumps while unifying split release IDs.
    - 'deezer': Deezer-first, enriches with MBIDs.
    - 'musicbrainz': MusicBrainz-first, falls back to AcoustID, then Deezer.
    """
    artist = album_info["artist"]
    album = album_info["album"]
    rgid = album_info.get("release_group_id")
    is_single_track = album_info.get("track_count", 0) == 1
    allow_title_search = not is_single_track

    deezer_res = None
    mb_res = None

    if preferred_provider in ("smart", "hybrid", "deezer"):
        mb_res = query_canonical_musicbrainz(
            artist, album, release_group_id=rgid, db_conn=db_conn,
            allow_title_search=allow_title_search,
        )
        if not mb_res:
            mb_res = query_acoustid_studio_album(album_info, db_conn=db_conn)
        if not is_single_track:
            deezer_res = query_canonical_deezer(artist, album, db_conn=db_conn)
    else:
        # MusicBrainz primary
        mb_res = query_canonical_musicbrainz(
            artist, album, release_group_id=rgid, db_conn=db_conn,
            allow_title_search=allow_title_search,
        )
        if not mb_res:
            mb_res = query_acoustid_studio_album(album_info, db_conn=db_conn)
        if not mb_res and not is_single_track:
            deezer_res = query_canonical_deezer(artist, album, db_conn=db_conn)

    # Intelligently combine Deezer date and MusicBrainz release group / release ID
    if deezer_res and mb_res:
        d_date = deezer_res.get("canonical_date") or ""
        d_year = deezer_res.get("canonical_year") or (d_date[:4] if d_date else "")
        m_date = mb_res.get("canonical_date") or ""
        m_year = mb_res.get("canonical_year") or (m_date[:4] if m_date else "")

        chosen_date = d_date or m_date
        chosen_year = d_year or m_year

        # MusicBrainz now identifies a specific official studio-album release
        # in the preferred market. Keep that date authoritative; Deezer's
        # catalog date may be global or refer to a different edition.
        if m_date:
            chosen_date = m_date
            chosen_year = m_year or m_date[:4]

        res = {
            "provider": "smart (deezer+musicbrainz)",
            "canonical_date": chosen_date,
            "canonical_year": chosen_year,
            "release_id": mb_res.get("release_id"),
            "release_group_id": mb_res.get("release_group_id"),
            "country": mb_res.get("country") or "US",
            "release_title": mb_res.get("release_title") or deezer_res.get("release_title") or album,
            "disambiguation": mb_res.get("disambiguation", ""),
            "deezer_id": deezer_res.get("deezer_id"),
        }
    elif deezer_res:
        local_mbid = album_info["album_mbids"][0] if album_info.get("album_mbids") else None
        res = {
            "provider": "deezer",
            "canonical_date": deezer_res.get("canonical_date"),
            "canonical_year": deezer_res.get("canonical_year"),
            "release_id": local_mbid,
            "release_group_id": rgid,
            "country": "US",
            "release_title": deezer_res.get("release_title", album),
            "disambiguation": "",
            "deezer_id": deezer_res.get("deezer_id"),
        }
    elif mb_res:
        res = mb_res
    else:
        res = None

    return res


def scan_library(music_dir, target_artist=None, target_album=None):
    """Walk library and return album directories containing audio files."""
    music_path = Path(music_dir)
    if not music_path.is_dir():
        return []

    album_dirs = []
    for root, dirs, files in os.walk(music_path):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        has_audio = any(f.lower().endswith(tuple(AUDIO_EXTENSIONS)) for f in files)
        if has_audio:
            p = Path(root)
            try:
                rel = p.relative_to(music_path)
                parts = rel.parts
            except ValueError:
                parts = ()

            if target_artist and (len(parts) == 0 or target_artist.lower() not in parts[0].lower()):
                continue
            if target_album and (len(parts) < 2 or target_album.lower() not in parts[-1].lower()):
                continue

            album_dirs.append(p)

    return sorted(album_dirs)


def audit_library_albums(
    music_dir,
    db_path,
    backup_dir=None,
    provider="smart",
    target_artist=None,
    target_album=None,
    resolve=True,
    apply=False,
    progress_cb=None,
    cross_check_original_dates=True,
    cancel_cb=None, entries=None, full_rescan=False,
):
    """
    Audit library for split releases and remaster date jumps.
    Optionally resolves canonical metadata and applies updates with backups.
    """
    conn = init_db(db_path)
    if entries is None:
        album_dirs = scan_library(music_dir, target_artist=target_artist, target_album=target_album)
    else:
        album_dirs = [Path(p) for p, _, names in entries if any(Path(n).suffix.lower() in AUDIO_EXTENSIONS for n in names)
                      and not any(part.startswith(".") for part in Path(p).relative_to(music_dir).parts)]
        conn.execute("CREATE TABLE IF NOT EXISTS audit_index(path TEXT PRIMARY KEY, signature TEXT, data TEXT)")
        if full_rescan:
            conn.execute("DELETE FROM audit_index")
            conn.commit()
    all_total = len(album_dirs)
    ignored_paths = {
        str(Path(item["album_path"]).resolve())
        for item in get_ignored_release_albums(conn)
    }
    ignored_count = sum(str(Path(path).resolve()) in ignored_paths for path in album_dirs)
    album_dirs = [path for path in album_dirs if str(Path(path).resolve()) not in ignored_paths]
    total = len(album_dirs)

    problematic_albums = []
    clean_count = 0
    applied_count = 0
    modified_artists = set()
    cross_checked_count = 0
    cross_check_mismatch_count = 0

    for idx, ad in enumerate(album_dirs):
        if cancel_cb:
            cancel_cb()
        if entries is None:
            info = scan_album(ad)
        else:
            from core.album_genres import _audio_files, _folder_signature
            signature = _folder_signature(_audio_files(ad))
            saved = conn.execute("SELECT data FROM audit_index WHERE path=? AND signature=?", (str(ad), signature)).fetchone()
            if saved:
                info = json.loads(saved[0])
            else:
                info = scan_album(ad)
                conn.execute("INSERT OR REPLACE INTO audit_index VALUES(?,?,?)", (str(ad), signature, json.dumps(info)))
                if idx % 100 == 0:
                    conn.commit()
        if not info:
            continue

        if resolve and cross_check_original_dates and not info.get("has_mixed_album_tags"):
            cross_check = cross_check_album_original_date(info, db_conn=conn)
            if cross_check:
                cross_checked_count += 1
                tagged_original = info.get("current_orig_date") or info.get("current_date") or ""
                cross_year = cross_check.get("canonical_year") or (cross_check.get("canonical_date") or "")[:4]
                tagged_year = tagged_original[:4] if tagged_original else ""
                info["original_date_cross_check"] = cross_check
                # This feature repairs later reissue/remaster tags. A provider
                # date later than the library's existing original date is not
                # evidence that the library date is wrong (for example, a live
                # recording MBID attached to a studio track).
                try:
                    provider_is_earlier = bool(tagged_year and cross_year and int(tagged_year) > int(cross_year))
                except ValueError:
                    provider_is_earlier = False

                if provider_is_earlier:
                    info["has_date_mismatch"] = True
                    info["has_original_date_mismatch"] = True
                    info["is_problematic"] = True
                    cross_check_mismatch_count += 1

                    if cross_check.get("provider") == "musicbrainz release group":
                        canonical = query_canonical_musicbrainz(
                            info["artist"], info["album"],
                            release_group_id=info.get("release_group_id"),
                            db_conn=conn,
                        ) or cross_check.copy()
                        canonical["canonical_date"] = cross_check["canonical_date"]
                        canonical["canonical_year"] = cross_year
                    else:
                        canonical = cross_check.copy()
                    info["canonical"] = canonical

        if info["is_problematic"]:
            if resolve and not info.get("canonical") and not info.get("has_mixed_album_tags"):
                canonical = resolve_canonical_album(info, preferred_provider=provider, db_conn=conn)
                info["canonical"] = canonical
                if apply and canonical and backup_dir:
                    apply_res = apply_canonical_metadata(str(ad), canonical, music_dir, backup_dir, db_conn=conn)
                    info["applied"] = apply_res
                    if apply_res.get("ok"):
                        applied_count += 1
                        modified_artists.add(info["artist"])

            problematic_albums.append(info)
        else:
            clean_count += 1

        if progress_cb and (idx % 5 == 0 or idx == total - 1):
            progress_cb({
                "total": total,
                "scanned": idx + 1,
                "clean": clean_count,
                "problematic": len(problematic_albums),
                "applied": applied_count,
                "cross_checked": cross_checked_count,
                "cross_check_mismatches": cross_check_mismatch_count,
                "current_album": f"{info['artist']} - {info['album']}",
            })

    conn.commit()
    conn.close()
    return {
        "total_albums": all_total,
        "clean_albums": clean_count,
        "problem_count": len(problematic_albums),
        "ignored_count": ignored_count,
        "applied_count": applied_count,
        "cross_checked_count": cross_checked_count,
        "cross_check_mismatch_count": cross_check_mismatch_count,
        "modified_artists": sorted(list(modified_artists)),
        "albums": problematic_albums,
    }


def create_file_tag_backup(file_path, music_dir, backup_dir, db_conn=None):
    """
    Create a backup of a file's pre-modification tags.
    For FLAC: uses `metaflac --export-tags-to=<backup_path>`.
    For MP3/M4A: dumps tags to a JSON backup file.
    Stores the backup record in SQLite database.
    """
    fp = Path(file_path)
    music_p = Path(music_dir)
    try:
        rel = fp.relative_to(music_p)
    except ValueError:
        rel = fp.name

    bak_p = Path(backup_dir) / f"{rel}.tags.bak"
    bak_p.parent.mkdir(parents=True, exist_ok=True)

    tags, raw_lines = extract_audio_tags(fp)
    ext = fp.suffix.lower()

    if ext == ".flac":
        subprocess.run(
            ["metaflac", f"--export-tags-to={str(bak_p)}", str(fp)],
            check=True,
            capture_output=True,
            timeout=15,
        )
    else:
        with open(bak_p, "w", encoding="utf-8") as f:
            json.dump(tags, f, indent=2)

    return str(bak_p), tags


def apply_canonical_metadata(album_dir, canonical_data, music_dir, backup_dir, db_conn=None):
    """
    Safely backup and apply canonical metadata across all audio files in an album:
    - Standardizes DATE to canonical date
    - Standardizes YEAR to canonical year
    - Standardizes ORIGINALDATE to canonical date
    - Standardizes ORIGINALYEAR to canonical year
    - Standardizes MUSICBRAINZ_ALBUMID to canonical release ID (eliminating split albums!)
    - Standardizes MUSICBRAINZ_RELEASEGROUPID (if available)
    - Standardizes RELEASECOUNTRY to canonical country (e.g. US)
    """
    album_p = Path(album_dir)
    if not album_p.is_dir():
        return {"ok": False, "error": f"Directory not found: {album_dir}"}

    music_root = Path(music_dir).resolve()
    album_resolved = album_p.resolve()
    try:
        album_relative = album_resolved.relative_to(music_root)
    except ValueError:
        return {"ok": False, "error": "Album directory is outside the configured music library"}
    if any(part.startswith(".") for part in album_relative.parts):
        return {"ok": False, "error": "Album directory is inside a hidden library folder and is excluded from tag updates"}

    audio_files = []
    for f in sorted(album_p.iterdir()):
        if not f.is_symlink() and f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS:
            audio_files.append(f)

    if not audio_files:
        return {"ok": False, "error": "No supported audio files found"}

    canon_date = canonical_data.get("canonical_date")
    canon_year = canonical_data.get("canonical_year") or (canon_date[:4] if canon_date else "")
    canon_mbid = canonical_data.get("release_id")
    canon_rgid = canonical_data.get("release_group_id")
    canon_country = canonical_data.get("country") or "US"

    applied_files = 0
    changed_files = 0
    errors = []

    for fp in audio_files:
        ext = fp.suffix.lower()
        try:
            if ext not in {".flac", ".mp3", ".m4a"}:
                errors.append(f"{fp.name}: unsupported audio format")
                continue
            if ext in (".mp3", ".m4a") and not shutil.which("ffmpeg"):
                errors.append(f"{fp.name}: ffmpeg is required to write tags for this format")
                continue

            # 1. Backup pre-modification tags
            bak_path, original_tags = create_file_tag_backup(fp, music_dir, backup_dir, db_conn)
            expected_tags = {
                "DATE": canon_date,
                "YEAR": canon_year,
                "ORIGINALDATE": canon_date,
                "ORIGINALYEAR": canon_year,
                "MUSICBRAINZ_ALBUMID": canon_mbid,
                "MUSICBRAINZ_RELEASEGROUPID": canon_rgid,
                "RELEASECOUNTRY": canon_country,
            }
            if ext == ".flac":
                # In Vorbis comments YEAR is treated as a DATE alias by the
                # FLAC tooling in this environment. Writing both creates two
                # DATE entries, so the canonical DATE is the single year/date
                # field for FLAC files.
                expected_tags.pop("YEAR", None)
            changed = any(
                expected not in (None, "") and _tag_text(original_tags.get(key)) != str(expected)
                for key, expected in expected_tags.items()
            )

            # 2. Apply tags
            if ext == ".flac":
                cmd = ["metaflac"]
                if canon_date:
                    cmd.extend(["--remove-tag=DATE", f"--set-tag=DATE={canon_date}"])
                    cmd.extend(["--remove-tag=ORIGINALDATE", f"--set-tag=ORIGINALDATE={canon_date}"])
                if canon_year:
                    cmd.append("--remove-tag=YEAR")
                    cmd.extend(["--remove-tag=ORIGINALYEAR", f"--set-tag=ORIGINALYEAR={canon_year}"])
                if canon_mbid:
                    cmd.extend(["--remove-tag=MUSICBRAINZ_ALBUMID", f"--set-tag=MUSICBRAINZ_ALBUMID={canon_mbid}"])
                if canon_rgid:
                    cmd.extend(["--remove-tag=MUSICBRAINZ_RELEASEGROUPID", f"--set-tag=MUSICBRAINZ_RELEASEGROUPID={canon_rgid}"])
                if canon_country:
                    cmd.extend(["--remove-tag=RELEASECOUNTRY", f"--set-tag=RELEASECOUNTRY={canon_country}"])

                cmd.append(str(fp))
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
                if res.returncode != 0:
                    errors.append(f"{fp.name}: {res.stderr.strip() or 'metaflac error'}")
                    continue
            elif ext in (".mp3", ".m4a") and shutil.which("ffmpeg"):
                with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
                    tmp_path = Path(tmp.name)
                try:
                    cmd = ["ffmpeg", "-y", "-i", str(fp)]
                    if canon_date:
                        cmd.extend(["-metadata", f"date={canon_date}"])
                        cmd.extend(["-metadata", f"originaldate={canon_date}"])
                    if canon_year:
                        cmd.extend(["-metadata", f"year={canon_year}"])
                        cmd.extend(["-metadata", f"originalyear={canon_year}"])
                    if canon_mbid:
                        cmd.extend(["-metadata", f"MusicBrainz Album Id={canon_mbid}"])
                    if canon_rgid:
                        cmd.extend(["-metadata", f"MusicBrainz Release Group Id={canon_rgid}"])
                    if canon_country:
                        cmd.extend(["-metadata", f"RELEASECOUNTRY={canon_country}"])
                    cmd.extend(["-c", "copy", str(tmp_path)])
                    res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
                    if res.returncode == 0 and tmp_path.exists() and tmp_path.stat().st_size > 0:
                        shutil.move(str(tmp_path), str(fp))
                    else:
                        errors.append(f"{fp.name}: {res.stderr.strip() or 'ffmpeg error'}")
                        continue
                finally:
                    if tmp_path.exists():
                        try:
                            tmp_path.unlink()
                        except OSError:
                            pass

            # Confirm the muxer actually persisted every canonical field requested.
            written_tags, _ = extract_audio_tags(fp)
            mismatches = []
            for key, expected in expected_tags.items():
                if expected in (None, ""):
                    continue
                actual = _tag_text(written_tags.get(key))
                if expected not in actual.split("; "):
                    mismatches.append(f"{key}: expected {expected!r}, got {actual or '<missing>'!r}")
            if mismatches:
                errors.append(f"{fp.name}: tag verification failed ({'; '.join(mismatches)})")
                continue

            # Record in SQLite database
            applied_summary = {
                "DATE": canon_date,
                "YEAR": canon_year,
                "ORIGINALDATE": canon_date,
                "ORIGINALYEAR": canon_year,
                "MUSICBRAINZ_ALBUMID": canon_mbid,
                "MUSICBRAINZ_RELEASEGROUPID": canon_rgid,
                "RELEASECOUNTRY": canon_country,
            }

            if db_conn:
                db_conn.execute(
                    """
                    INSERT INTO tag_backups
                        (file_path, album_path, backup_file, original_tags_json, applied_tags_json, status, created_at)
                    VALUES (?, ?, ?, ?, ?, 'APPLIED', ?)
                    """,
                    (
                        str(fp),
                        str(album_p),
                        bak_path,
                        json.dumps(original_tags),
                        json.dumps(applied_summary),
                        time.time(),
                    ),
                )
                db_conn.commit()

            applied_files += 1
            if changed:
                changed_files += 1

        except Exception as e:
            errors.append(f"{fp.name}: {str(e)}")

    return {
        "ok": len(errors) == 0,
        "album_dir": str(album_p),
        "total_files": len(audio_files),
        "applied_files": applied_files,
        "changed_files": changed_files,
        "errors": errors,
        "canonical": canonical_data,
    }


def restore_file_tags(file_path, backup_file):
    """Restore a file's tags from its backup file."""
    fp = Path(file_path)
    bp = Path(backup_file)
    if not fp.is_file() or not bp.is_file():
        return False

    ext = fp.suffix.lower()
    if ext == ".flac":
        res = subprocess.run(
            ["metaflac", "--remove-all-tags", f"--import-tags-from={str(bp)}", str(fp)],
            capture_output=True,
            timeout=15,
        )
        return res.returncode == 0
    elif ext in (".mp3", ".m4a") and shutil.which("ffmpeg") and bp.suffix == ".bak":
        try:
            with open(bp, "r", encoding="utf-8") as f:
                tags = json.load(f)
            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
                tmp_path = Path(tmp.name)
            cmd = ["ffmpeg", "-y", "-i", str(fp)]
            for k, v in tags.items():
                if isinstance(v, list):
                    v = "; ".join(str(x) for x in v)
                cmd.extend(["-metadata", f"{k}={v}"])
            cmd.extend(["-c", "copy", str(tmp_path)])
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if res.returncode == 0 and tmp_path.exists() and tmp_path.stat().st_size > 0:
                shutil.move(str(tmp_path), str(fp))
                return True
            return False
        except Exception:
            return False
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
    return False


def restore_album_backups(album_dir, db_conn):
    """Restore all files in an album to their backed-up pre-modification tags."""
    album_p = str(Path(album_dir).resolve())
    rows = db_conn.execute(
        """
        SELECT id, file_path, backup_file
        FROM tag_backups
        WHERE album_path = ? AND status = 'APPLIED'
        ORDER BY id DESC
        """,
        (album_p,),
    ).fetchall()

    if not rows:
        return {"ok": False, "error": "No applied backups found for this album"}

    restored = 0
    failed = 0
    for bid, fp, bp in rows:
        if Path(fp).resolve().parent == Path(album_p) and not Path(fp).is_symlink() and restore_file_tags(fp, bp):
            db_conn.execute("UPDATE tag_backups SET status = 'RESTORED' WHERE id = ?", (bid,))
            restored += 1
        else:
            failed += 1

    db_conn.commit()
    return {"ok": failed == 0, "restored": restored, "failed": failed}


def list_album_backups(db_conn, limit=100):
    """List recent backup records grouped by album."""
    rows = db_conn.execute(
        """
        SELECT album_path, status, COUNT(id) as file_count, MAX(created_at) as latest_backup
        FROM tag_backups
        GROUP BY album_path
        ORDER BY latest_backup DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()

    backups = []
    for r in rows:
        backups.append({
            "album_path": r[0],
            "album_name": Path(r[0]).name,
            "artist_name": Path(r[0]).parent.name,
            "status": r[1],
            "file_count": r[2],
            "latest_backup": r[3],
        })
    return backups
