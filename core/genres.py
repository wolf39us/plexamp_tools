import os
import re
import sqlite3
import shutil
import tempfile
import subprocess
from pathlib import Path

GENRE_SPLIT_REGEX = re.compile(r"[,|\\]")

def get_signature(path):
    """File signature matching the bash script format '%s:%y'."""
    try:
        stat = Path(path).stat()
        return f"{stat.st_size}:{int(stat.st_mtime)}"
    except OSError:
        return None


def init_db(db_path):
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS scans (
        path TEXT PRIMARY KEY,
        signature TEXT NOT NULL
    );
    """)
    conn.commit()
    return conn


def extract_flac_genres(file_path):
    """Read all GENRE tags from a FLAC file using metaflac."""
    try:
        res = subprocess.run(
            ["metaflac", "--show-tag=GENRE", str(file_path)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        genres = []
        for line in res.stdout.splitlines():
            if "=" in line:
                val = line.split("=", 1)[1].strip()
                if val:
                    genres.append(val)
        return genres
    except Exception:
        return []


def needs_genre_split(genre_list):
    """Check if any genre in the list contains comma or backslash delimiters."""
    for g in genre_list:
        if "," in g or "\\" in g:
            return True
    return False


def split_genres(genre_list):
    """Split comma or backslash-separated genres while preserving forward slashes."""
    new_genres = []
    for g in genre_list:
        parts = GENRE_SPLIT_REGEX.split(g)
        for p in parts:
            p_clean = p.strip()
            if p_clean and p_clean not in new_genres:
                new_genres.append(p_clean)
    return new_genres


def create_backup(file_path, music_dir, backup_dir):
    """Create a backup of the original FLAC file in backup_dir."""
    rel = Path(file_path).relative_to(Path(music_dir))
    bak_path = Path(backup_dir) / f"{rel}.genre-fix.bak"
    bak_path.parent.mkdir(parents=True, exist_ok=True)
    
    if bak_path.exists():
        # Check if identical
        if bak_path.stat().st_size == Path(file_path).stat().st_size:
            return str(bak_path)
    shutil.copy2(file_path, bak_path)
    return str(bak_path)


def apply_genre_fix(file_path, new_genres, music_dir, backup_dir):
    """
    Safely backup, remove old GENRE tags, apply new tags, and verify.
    """
    p = Path(file_path)
    if not p.is_file():
        return {"ok": False, "error": "File not found"}

    bak_path = create_backup(file_path, music_dir, backup_dir)

    cmd = ["metaflac", "--remove-tag=GENRE"]
    for g in new_genres:
        cmd.append(f"--set-tag=GENRE={g}")
    cmd.append(str(p))

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        if res.returncode != 0:
            # Restore backup
            shutil.copy2(bak_path, file_path)
            return {"ok": False, "error": res.stderr.strip() or "metaflac failed"}

        # Verify
        written = extract_flac_genres(file_path)
        if sorted(written) != sorted(new_genres):
            shutil.copy2(bak_path, file_path)
            return {"ok": False, "error": "Verification failed; restored original file."}

        return {"ok": True, "backup": bak_path}
    except Exception as e:
        shutil.copy2(bak_path, file_path)
        return {"ok": False, "error": str(e)}


def scan_genres_library(music_dir, db_path, backup_dir, apply_changes=False, rescan=False, progress_cb=None):
    """
    Scan library for FLAC files needing genre fixes.
    """
    music_path = Path(music_dir)
    if not music_path.is_dir():
        return {"error": f"Directory not found: {music_dir}"}

    conn = init_db(db_path)
    if rescan:
        conn.execute("DELETE FROM scans")
        conn.commit()

    # Load cache
    cursor = conn.execute("SELECT path, signature FROM scans")
    cache = {row[0]: row[1] for row in cursor.fetchall()}

    # Collect flac files
    flac_files = []
    for root, _, files in os.walk(music_path):
        for f in files:
            if f.lower().endswith(".flac"):
                flac_files.append(Path(root) / f)

    total = len(flac_files)
    scanned = 0
    skipped = 0
    clean = 0
    found_issues = []
    fixed = 0
    errors = 0

    batch_updates = []

    for i, fp in enumerate(flac_files):
        path_str = str(fp)
        sig = get_signature(path_str)
        if not sig:
            errors += 1
            continue

        if not rescan and path_str in cache and cache[path_str] == sig:
            skipped += 1
            continue

        scanned += 1
        current_genres = extract_flac_genres(path_str)

        if not needs_genre_split(current_genres):
            clean += 1
            batch_updates.append((path_str, sig))
        else:
            new_genres = split_genres(current_genres)
            issue = {
                "path": path_str,
                "relative_path": str(fp.relative_to(music_path)),
                "before": current_genres,
                "after": new_genres,
                "status": "DETECTED",
            }

            if apply_changes:
                result = apply_genre_fix(path_str, new_genres, music_dir, backup_dir)
                if result.get("ok"):
                    fixed += 1
                    issue["status"] = "REPAIRED"
                    issue["backup"] = result.get("backup")
                    new_sig = get_signature(path_str)
                    if new_sig:
                        batch_updates.append((path_str, new_sig))
                else:
                    errors += 1
                    issue["status"] = f"FAILED: {result.get('error')}"

            found_issues.append(issue)

        if len(batch_updates) >= 100:
            conn.executemany("INSERT OR REPLACE INTO scans (path, signature) VALUES (?, ?)", batch_updates)
            conn.commit()
            batch_updates = []

        if progress_cb and (i % 20 == 0 or i == total - 1):
            progress_cb({
                "total": total,
                "processed": i + 1,
                "scanned": scanned,
                "skipped": skipped,
                "clean": clean,
                "needing_repair": len(found_issues),
                "fixed": fixed,
                "errors": errors,
                "current_file": fp.name,
            })

    if batch_updates:
        conn.executemany("INSERT OR REPLACE INTO scans (path, signature) VALUES (?, ?)", batch_updates)
        conn.commit()

    conn.close()

    return {
        "total": total,
        "scanned": scanned,
        "skipped": skipped,
        "clean": clean,
        "needing_repair": len(found_issues),
        "fixed": fixed,
        "errors": errors,
        "issues": found_issues,
    }


def list_backups(backup_dir):
    """List all available FLAC backups in the backup directory."""
    bdir = Path(backup_dir)
    if not bdir.is_dir():
        return []
    
    backups = []
    for root, _, files in os.walk(bdir):
        for f in files:
            if f.endswith(".genre-fix.bak"):
                fp = Path(root) / f
                try:
                    stat = fp.stat()
                    backups.append({
                        "path": str(fp),
                        "name": f,
                        "relative_path": str(fp.relative_to(bdir)),
                        "size": stat.st_size,
                        "created": stat.st_mtime,
                    })
                except OSError:
                    pass
    return sorted(backups, key=lambda x: x["created"], reverse=True)


def restore_backup(backup_path, music_dir):
    """Restore a backup file to its original location in music_dir."""
    bp = Path(backup_path)
    if not bp.is_file():
        return {"ok": False, "error": "Backup file not found"}

    # Calculate target file path
    # Backup filename format: <relative_path>.genre-fix.bak
    name = bp.name
    if not name.endswith(".genre-fix.bak"):
        return {"ok": False, "error": "Not a recognized genre-fix backup file"}

    # Relative path from backup_dir root
    rel_bak = bp.relative_to(bp.parents[len(bp.parts) - bp.parts.index("backups") - 1])
    orig_rel = str(rel_bak)[:-len(".genre-fix.bak")]
    target = Path(music_dir) / orig_rel

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(bp, target)
        return {"ok": True, "restored_path": str(target)}
    except Exception as e:
        return {"ok": False, "error": str(e)}
