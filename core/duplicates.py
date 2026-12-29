import os
import sys
import re
import json
import sqlite3
import hashlib
import unicodedata
import subprocess
from pathlib import Path
from difflib import SequenceMatcher
from collections import defaultdict
from datetime import datetime

AUDIO_EXTENSIONS = {
    ".flac", ".mp3", ".m4a", ".aac",
    ".ogg", ".opus", ".wav",
}


def normalize(value):
    if not value:
        return ""
    value = unicodedata.normalize("NFKD", str(value))
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = value.lower()
    value = re.sub(r"[^\w\s]", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def remove_featured(value):
    return re.sub(
        r"\s+(feat(?:uring)?|ft)\.?\s+.*$",
        "",
        value or "",
        flags=re.IGNORECASE
    )


def normalize_artist(value):
    return normalize(remove_featured(value))


def normalize_title(value):
    return normalize(remove_featured(value))


def similarity(a, b):
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def init_db(db_path):
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS group_decisions (
        group_key TEXT PRIMARY KEY,
        fingerprint TEXT NOT NULL,
        answer TEXT NOT NULL,
        decided_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    """)
    conn.execute("""
    CREATE TABLE IF NOT EXISTS scan_cache (
        path TEXT PRIMARY KEY,
        size INTEGER NOT NULL,
        mtime_ns INTEGER NOT NULL,
        metadata TEXT,
        scanned_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    """)
    conn.commit()
    return conn


def read_audio_metadata(filepath):
    """Extract metadata and stream properties using ffprobe."""
    try:
        res = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-show_entries",
                "format=duration,size,bit_rate:format_tags:"
                "stream=codec_name,codec_type,sample_rate,bits_per_raw_sample,bit_rate,duration:stream_tags",
                "-of", "json",
                str(filepath)
            ],
            capture_output=True,
            text=True,
            timeout=25
        )
        if res.returncode != 0:
            return None

        data = json.loads(res.stdout)
        tags = {}
        fmt = data.get("format", {})
        for k, v in fmt.get("tags", {}).items():
            tags[k.lower()] = v

        streams = data.get("streams", [])
        audio_stream = None
        for s in streams:
            if s.get("codec_type") == "audio":
                audio_stream = s
                for k, v in s.get("tags", {}).items():
                    tags[k.lower()] = v
                break

        artist = (
            tags.get("artist")
            or tags.get("album_artist")
            or tags.get("albumartist")
            or ""
        )
        title = tags.get("title", "")
        album = tags.get("album", "")

        if normalize_artist(str(artist)) in ("various artists", "various"):
            artist = ""

        duration = None
        raw_dur = fmt.get("duration")
        if raw_dur is not None:
            try:
                duration = float(raw_dur)
            except ValueError:
                pass

        if duration is None and audio_stream:
            raw_dur = audio_stream.get("duration")
            if raw_dur is not None:
                try:
                    duration = float(raw_dur)
                except ValueError:
                    pass

        if not artist or not title or duration is None:
            return None

        stat = Path(filepath).stat()
        codec = audio_stream.get("codec_name", "").upper() if audio_stream else filepath.suffix.replace(".", "").upper()
        sample_rate = audio_stream.get("sample_rate") if audio_stream else None
        bits = audio_stream.get("bits_per_raw_sample") if audio_stream else None
        bitrate = fmt.get("bit_rate") or (audio_stream.get("bit_rate") if audio_stream else None)

        return {
            "artist": str(artist),
            "title": str(title),
            "album": str(album),
            "artist_norm": normalize_artist(str(artist)),
            "title_norm": normalize_title(str(title)),
            "duration": round(duration, 3),
            "size": stat.st_size,
            "extension": filepath.suffix.lower(),
            "codec": codec,
            "sample_rate": sample_rate,
            "bits": bits,
            "bitrate": int(bitrate) if bitrate and str(bitrate).isdigit() else None,
            "path": str(filepath),
        }
    except Exception:
        return None


def scan_audio_library(music_dir, db_path, progress_cb=None, full_rescan=False, entries=None):
    """
    Scan music files and update the SQLite metadata cache.

    A full rescan clears cached file metadata first and rereads every audio file.
    Remembered duplicate decisions are stored separately and are preserved.
    """
    music_path = Path(music_dir)
    if not music_path.is_dir():
        return {"error": f"Directory not found: {music_dir}"}

    conn = init_db(db_path)
    if full_rescan:
        conn.execute("DELETE FROM scan_cache")
        conn.commit()

    # Discover files
    audio_files = []
    for root, _, files in entries if entries is not None else os.walk(music_path):
        for f in files:
            p = Path(root) / f
            if p.suffix.lower() in AUDIO_EXTENSIONS:
                audio_files.append(p)

    total = len(audio_files)
    scanned = 0
    cached = 0
    failed = 0
    tracks = []
    seen_paths = set()

    for i, fp in enumerate(audio_files):
        scanned += 1
        path_str = str(fp)
        seen_paths.add(path_str)

        try:
            stat = fp.stat()
        except OSError:
            failed += 1
            continue

        cached_row = conn.execute(
            "SELECT size, mtime_ns, metadata FROM scan_cache WHERE path = ?",
            (path_str,)
        ).fetchone()

        metadata = None
        if cached_row and cached_row[0] == stat.st_size and cached_row[1] == stat.st_mtime_ns:
            cached += 1
            if cached_row[2]:
                try:
                    metadata = json.loads(cached_row[2])
                except Exception:
                    metadata = None
        else:
            metadata = read_audio_metadata(fp)
            serialized = json.dumps(metadata) if metadata else None
            conn.execute(
                """
                INSERT INTO scan_cache (path, size, mtime_ns, metadata)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    size = excluded.size,
                    mtime_ns = excluded.mtime_ns,
                    metadata = excluded.metadata,
                    scanned_at = CURRENT_TIMESTAMP
                """,
                (path_str, stat.st_size, stat.st_mtime_ns, serialized)
            )
            if scanned % 100 == 0:
                conn.commit()

        if metadata:
            tracks.append(metadata)
        else:
            failed += 1

        if progress_cb and (i % 25 == 0 or i == total - 1):
            progress_cb({
                "phase": "full_rescan" if full_rescan else "scan",
                "total": total,
                "scanned": scanned,
                "cached": cached,
                "usable": len(tracks),
                "failed": failed,
                "current_file": fp.name,
            })

    stale = {row[0] for row in conn.execute("SELECT path FROM scan_cache")} - seen_paths
    conn.executemany("DELETE FROM scan_cache WHERE path=?", ((p,) for p in stale))
    conn.commit()
    conn.close()

    return {
        "total": total,
        "scanned": scanned,
        "cached": cached,
        "usable": len(tracks),
        "failed": failed,
        "tracks": tracks,
    }


def group_identity(group):
    paths = sorted(t["path"] for t in group)
    return hashlib.sha256("\n".join(paths).encode()).hexdigest()


def group_fingerprint(group):
    data = []
    for t in sorted(group, key=lambda x: x["path"]):
        data.append({
            "path": t["path"],
            "size": t.get("size", 0),
            "artist": t.get("artist", ""),
            "title": t.get("title", ""),
            "duration": t.get("duration", 0),
        })
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def get_duplicate_groups(db_path, config_options=None):
    """
    Calculate duplicate candidate groups using cached tracks and filter against remembered decisions.
    """
    if config_options is None:
        config_options = {}

    artist_threshold = config_options.get("artist_threshold", 0.78)
    title_threshold = config_options.get("title_threshold", 0.90)
    duration_tolerance = config_options.get("duration_tolerance", 10.0)
    flac_size_tolerance = config_options.get("flac_size_tolerance_mb", 5.0) * 1024 * 1024

    conn = init_db(db_path)
    rows = conn.execute("SELECT metadata, size, mtime_ns FROM scan_cache WHERE metadata IS NOT NULL").fetchall()
    
    tracks = []
    track_stats = {}
    for m, size, stamp in rows:
        try:
            d = json.loads(m)
            if d and "duration" in d and "path" in d:
                # The cache can outlive files that were moved or deleted. Only
                # consider live files for duplicate matching; a missing stat
                # is the same condition shown as Modified: N/A in the UI.
                path = d["path"]
                try:
                    stat = Path(path).stat()
                except OSError:
                    continue
                if not Path(path).is_file():
                    continue
                if (stat.st_size, stat.st_mtime_ns) != (size, stamp):
                    continue
                tracks.append(d)
                track_stats[path] = stat
        except Exception:
            pass

    # Read decisions
    decision_rows = conn.execute("SELECT group_key, fingerprint, answer FROM group_decisions").fetchall()
    decisions = {row[0]: {"fingerprint": row[1], "answer": row[2]} for row in decision_rows}
    conn.close()

    tracks.sort(key=lambda t: t["duration"])
    parent = list(range(len(tracks)))

    def find_root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra = find_root(a)
        rb = find_root(b)
        if ra != rb:
            parent[rb] = ra

    def compare(a, b):
        if abs(a["duration"] - b["duration"]) > duration_tolerance:
            return False
        if similarity(a["artist_norm"], b["artist_norm"]) < artist_threshold:
            return False
        if similarity(a["title_norm"], b["title_norm"]) < title_threshold:
            return False
        if a.get("extension") == ".flac" and b.get("extension") == ".flac":
            if abs(a.get("size", 0) - b.get("size", 0)) > flac_size_tolerance:
                return False
        return True

    for i, a in enumerate(tracks):
        j = i + 1
        while j < len(tracks):
            b = tracks[j]
            if b["duration"] - a["duration"] > duration_tolerance:
                break
            if compare(a, b):
                union(i, j)
            j += 1

    components = defaultdict(list)
    for i, track in enumerate(tracks):
        components[find_root(i)].append(track)

    raw_groups = [g for g in components.values() if len(g) > 1]
    raw_groups.sort(key=lambda g: (g[0]["artist_norm"], g[0]["title_norm"]))

    enriched_groups = []
    for g in raw_groups:
        gid = group_identity(g)
        fp = group_fingerprint(g)
        decision = decisions.get(gid)
        is_remembered_keep = (decision is not None and decision["fingerprint"] == fp and decision["answer"] == "KEEP")

        enriched_tracks = []
        for t in g:
            p = Path(t["path"])
            stat = track_stats[t["path"]]
            mtime_str = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")

            enriched_tracks.append({
                "path": t["path"],
                "filename": p.name,
                "folder": str(p.parent),
                "artist": t.get("artist", ""),
                "title": t.get("title", ""),
                "album": t.get("album", p.parent.name),
                "duration": t.get("duration", 0),
                "size": t.get("size", 0),
                "size_mb": round(t.get("size", 0) / (1024 * 1024), 2),
                "extension": t.get("extension", p.suffix.lower()),
                "codec": t.get("codec", p.suffix.replace(".", "").upper()),
                "sample_rate": t.get("sample_rate"),
                "bits": t.get("bits"),
                "bitrate": t.get("bitrate"),
                "modified": mtime_str,
                "exists": True,
            })

        enriched_groups.append({
            "group_id": gid,
            "fingerprint": fp,
            "artist": g[0]["artist"],
            "title": g[0]["title"],
            "tracks": enriched_tracks,
            "status": "KEEP" if is_remembered_keep else "PENDING",
            "is_remembered": is_remembered_keep,
        })

    return enriched_groups


def delete_duplicate_file(file_path, db_path, cfg):
    """Safely delete one duplicate file and remove it from scan_cache."""
    p = Path(file_path)
    if not p.is_file():
        return {"ok": False, "error": f"File does not exist: {file_path}"}

    try:
        from core.library import remove
        remove(cfg, p)
        conn = init_db(db_path)
        conn.execute("DELETE FROM scan_cache WHERE path = ?", (str(p),))
        conn.commit()
        conn.close()
        return {"ok": True, "deleted": str(p)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def remember_keep_group(group_id, fingerprint, db_path):
    """Record KEEP decision in SQLite."""
    conn = init_db(db_path)
    conn.execute(
        """
        INSERT INTO group_decisions (group_key, fingerprint, answer)
        VALUES (?, ?, 'KEEP')
        ON CONFLICT(group_key) DO UPDATE SET
            fingerprint = excluded.fingerprint,
            answer = 'KEEP',
            decided_at = CURRENT_TIMESTAMP
        """,
        (group_id, fingerprint)
    )
    conn.commit()
    conn.close()
    return {"ok": True, "group_id": group_id}


def forget_decision(group_id, db_path):
    """Remove decision from SQLite so the group is revisited."""
    conn = init_db(db_path)
    conn.execute("DELETE FROM group_decisions WHERE group_key = ?", (group_id,))
    conn.commit()
    conn.close()
    return {"ok": True, "group_id": group_id}
