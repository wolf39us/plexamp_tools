import os
import re
import csv
import json
import shutil
import tempfile
import subprocess
import sqlite3
from pathlib import Path

FILENAME_PATTERN = re.compile(r"^\s*(\d+)\s+-\s+")
TRACK_PATTERN = re.compile(r"^\s*(\d+)")
SUPPORTED_EXTS = {".flac", ".mp3", ".m4a"}

try:
    from mutagen import File as MutagenFile
except ImportError:
    MutagenFile = None


def get_track_number(path):
    """Read track number tag from file using mutagen, metaflac, or ffprobe."""
    if MutagenFile is not None:
        try:
            audio = MutagenFile(path, easy=True)
            if audio and audio.tags:
                val = audio.get("tracknumber")
                if isinstance(val, (list, tuple)) and val:
                    val = val[0]
                if val:
                    m = TRACK_PATTERN.match(str(val))
                    if m:
                        return int(m.group(1))
        except Exception:
            pass

    ext = path.suffix.lower()
    if ext == ".flac" and shutil.which("metaflac"):
        try:
            res = subprocess.run(
                ["metaflac", "--show-tag=TRACKNUMBER", str(path)],
                capture_output=True,
                text=True,
                timeout=10,
            )
            for line in res.stdout.splitlines():
                if "=" in line:
                    val = line.split("=", 1)[1].strip()
                    m = TRACK_PATTERN.match(val)
                    if m:
                        return int(m.group(1))
        except Exception:
            pass

    if shutil.which("ffprobe"):
        try:
            res = subprocess.run(
                [
                    "ffprobe",
                    "-v", "error",
                    "-show_entries", "format_tags:stream_tags",
                    "-of", "json",
                    str(path)
                ],
                capture_output=True,
                text=True,
                timeout=10
            )
            if res.returncode == 0:
                data = json.loads(res.stdout)
                tags = {}
                for k, v in data.get("format", {}).get("tags", {}).items():
                    tags[k.lower()] = v
                for s in data.get("streams", []):
                    for k, v in s.get("tags", {}).items():
                        tags[k.lower()] = v
                val = tags.get("tracknumber") or tags.get("track") or tags.get("trck")
                if val:
                    m = TRACK_PATTERN.match(str(val))
                    if m:
                        return int(m.group(1))
        except Exception:
            pass

    return None


def get_ignored_track_files(db_path):
    """Return the remembered skip list as canonical absolute paths."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path), timeout=30) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS ignored_files (
                path TEXT PRIMARY KEY,
                ignored_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        rows = conn.execute("SELECT path FROM ignored_files").fetchall()
    return {row[0] for row in rows}


def ignore_track_file(file_path, db_path):
    """Remember a track file that should be excluded from future audits."""
    path = str(Path(file_path).resolve())
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path), timeout=30) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS ignored_files (
                path TEXT PRIMARY KEY,
                ignored_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("INSERT OR IGNORE INTO ignored_files (path) VALUES (?)", (path,))
    return {"ok": True, "path": path}


def restore_track_file(file_path, db_path):
    """Remove a file from the remembered skip list."""
    path = str(Path(file_path).resolve())
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path), timeout=30) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS ignored_files (
                path TEXT PRIMARY KEY,
                ignored_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("DELETE FROM ignored_files WHERE path = ?", (path,))
    return {"ok": True, "path": path}


def scan_track_numbers(music_dir, include_ok=False, progress_callback=None, ignored_paths=None):
    """Scan music directory for track number issues."""
    music_path = Path(music_dir)
    if not music_path.is_dir():
        return {"items": [], "error": f"Directory not found: {music_dir}"}

    items = []
    scanned = 0
    issues = 0
    ignored_paths = ignored_paths or set()

    # Collect files first
    files_to_scan = []
    for root, dirs, files in os.walk(music_path):
        for f in files:
            fp = Path(root) / f
            if fp.suffix.lower() in SUPPORTED_EXTS:
                files_to_scan.append(fp)

    total_files = len(files_to_scan)

    for i, path in enumerate(files_to_scan):
        scanned += 1
        m = FILENAME_PATTERN.match(path.name)
        filename_track = int(m.group(1)) if m else None

        if str(path.resolve()) in ignored_paths:
            items.append({
                "path": str(path),
                "filename": path.name,
                "relative_path": str(path.relative_to(music_path)),
                "filename_track": filename_track,
                "tag_track": None,
                "status": "SKIPPED",
            })
            if progress_callback and (i % 50 == 0 or i == total_files - 1):
                progress_callback(scanned, total_files, issues)
            continue
        
        status = "OK"
        tag_track = None

        if filename_track is None:
            status = "UNRECOGNIZED FILENAME"
        else:
            tag_track = get_track_number(path)
            if tag_track is None:
                status = "MISSING TRACK TAG"
            elif filename_track != tag_track:
                status = "MISMATCH"

        if status != "OK":
            issues += 1

        if include_ok or status != "OK":
            items.append({
                "path": str(path),
                "filename": path.name,
                "relative_path": str(path.relative_to(music_path)),
                "filename_track": filename_track,
                "tag_track": tag_track,
                "status": status,
            })

        if progress_callback and (i % 50 == 0 or i == total_files - 1):
            progress_callback(scanned, total_files, issues)

    return {
        "scanned": scanned,
        "issues": issues,
        "items": items,
    }


def fix_track_tag(file_path, new_track_number):
    """Write the specified track number into the audio file tag."""
    p = Path(file_path)
    if not p.is_file():
        return {"ok": False, "error": "File does not exist"}

    ext = p.suffix.lower()
    if ext == ".flac":
        try:
            res = subprocess.run(
                [
                    "metaflac",
                    "--remove-tag=TRACKNUMBER",
                    f"--set-tag=TRACKNUMBER={int(new_track_number)}",
                    str(p)
                ],
                capture_output=True,
                text=True,
                timeout=15
            )
            if res.returncode == 0:
                return {"ok": True, "path": str(p), "new_track": new_track_number}
            return {"ok": False, "error": res.stderr.strip() or "metaflac failed"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # Fallback using ffmpeg
    if shutil.which("ffmpeg"):
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            cmd = [
                "ffmpeg", "-y", "-i", str(p),
                "-metadata", f"track={int(new_track_number)}",
                "-c", "copy", str(tmp_path)
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if res.returncode == 0 and tmp_path.exists() and tmp_path.stat().st_size > 0:
                shutil.move(str(tmp_path), str(p))
                return {"ok": True, "path": str(p), "new_track": new_track_number}
            return {"ok": False, "error": res.stderr.strip() or "ffmpeg failed"}
        except Exception as e:
            return {"ok": False, "error": str(e)}
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    return {"ok": False, "error": "No tag writer available for this file type"}
