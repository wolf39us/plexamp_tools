"""Album-level ordered genre tagging for supported audio files."""

import os
import shutil
import sqlite3
import json
from datetime import datetime
from pathlib import Path

SUPPORTED_EXTS = {".flac", ".mp3", ".m4a"}
GENRE_FIELDS = {"primary", "subgenre", "style"}

try:
    from mutagen import File as MutagenFile
except ImportError:
    MutagenFile = None


def _init_db(db_path):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(path), timeout=30) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS completed_albums (path TEXT PRIMARY KEY, completed_at TEXT DEFAULT CURRENT_TIMESTAMP)")
        conn.execute("CREATE TABLE IF NOT EXISTS album_scan_cache (path TEXT PRIMARY KEY, signature TEXT NOT NULL, payload TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS album_scan_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS saved_genre_values (field TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY (field, value))")


def get_saved_genre_values(db_path):
    _init_db(db_path)
    values = {field: [] for field in GENRE_FIELDS}
    with sqlite3.connect(str(db_path), timeout=30) as conn:
        for field, value in conn.execute("SELECT field, value FROM saved_genre_values"):
            if field in values:
                values[field].append(value)
    for field in values:
        values[field].sort(key=str.casefold)
    return values


def remember_genre_values(db_path, values):
    _init_db(db_path)
    with sqlite3.connect(str(db_path), timeout=30) as conn:
        for field in GENRE_FIELDS:
            value = str((values or {}).get(field, "")).strip()
            if value:
                conn.execute("INSERT OR IGNORE INTO saved_genre_values (field, value) VALUES (?, ?)", (field, value))


def save_genre_value(db_path, field, value):
    field, value = str(field or ""), str(value or "").strip()
    if field not in GENRE_FIELDS or not value:
        return {"ok": False, "error": "Choose a genre field and enter a value."}
    _init_db(db_path)
    with sqlite3.connect(str(db_path), timeout=30) as conn:
        cursor = conn.execute("INSERT OR IGNORE INTO saved_genre_values (field, value) VALUES (?, ?)", (field, value))
        added = cursor.rowcount > 0
    return {"ok": True, "added": added}


def rename_saved_genre_value(db_path, field, old_value, new_value):
    field, old_value, new_value = str(field or ""), str(old_value or "").strip(), str(new_value or "").strip()
    if field not in GENRE_FIELDS or not old_value or not new_value:
        return {"ok": False, "error": "Choose a saved value and enter its replacement."}
    _init_db(db_path)
    with sqlite3.connect(str(db_path), timeout=30) as conn:
        exists = conn.execute("SELECT 1 FROM saved_genre_values WHERE field = ? AND value = ?", (field, old_value)).fetchone()
        if not exists:
            return {"ok": False, "error": "Saved value not found."}
        conn.execute("INSERT OR IGNORE INTO saved_genre_values (field, value) VALUES (?, ?)", (field, new_value))
        conn.execute("DELETE FROM saved_genre_values WHERE field = ? AND value = ?", (field, old_value))
    return {"ok": True}


def delete_saved_genre_value(db_path, field, value):
    field, value = str(field or ""), str(value or "").strip()
    if field not in GENRE_FIELDS or not value:
        return {"ok": False, "error": "Choose a saved value to remove."}
    _init_db(db_path)
    with sqlite3.connect(str(db_path), timeout=30) as conn:
        conn.execute("DELETE FROM saved_genre_values WHERE field = ? AND value = ?", (field, value))
    return {"ok": True}


def _completed_paths(db_path):
    _init_db(db_path)
    with sqlite3.connect(str(db_path), timeout=30) as conn:
        return {row[0] for row in conn.execute("SELECT path FROM completed_albums")}


def _audio_files(folder):
    return sorted(
        (p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS),
        key=lambda p: p.name.casefold(),
    )


def _folder_signature(files):
    parts = []
    for path in files:
        stat = path.stat()
        parts.append(f"{path.name}:{stat.st_size}:{stat.st_mtime_ns}")
    return "\n".join(parts)


def get_cached_albums(db_path):
    """Return saved album metadata with current track paths for local previews."""
    _init_db(db_path)
    with sqlite3.connect(str(db_path), timeout=30) as conn:
        rows = conn.execute("SELECT payload FROM album_scan_cache").fetchall()
        last_scan = conn.execute("SELECT value FROM album_scan_state WHERE key = 'last_scan'").fetchone()
        done = {row[0] for row in conn.execute("SELECT path FROM completed_albums")}
    albums = [json.loads(row[0]) for row in rows]
    for album in albums:
        album["done"] = album["path"] in done
        album_path = Path(album["path"])
        try:
            album["tracks"] = [
                {"path": str(path), "name": path.name}
                for path in _audio_files(album_path)
            ]
        except OSError:
            album["tracks"] = []
    albums.sort(key=lambda item: item["relative_path"].casefold())
    return {"albums": albums, "has_cache": bool(last_scan), "last_scan": last_scan[0] if last_scan else None}


def scan_albums(music_dir, db_path=None, progress_cb=None, full_rescan=False):
    """Refresh album metadata, optionally clearing cached tags and rereading every album."""
    root = Path(music_dir).resolve()
    if not root.is_dir():
        return {"albums": [], "error": f"Music directory not found: {root}"}

    album_folders = []
    for current, dirs, files in os.walk(root):
        dirs.sort(key=str.casefold)
        if any(Path(name).suffix.lower() in SUPPORTED_EXTS for name in files):
            album_folders.append(Path(current))

    cached_rows = []
    if db_path:
        _init_db(db_path)
        with sqlite3.connect(str(db_path), timeout=30) as conn:
            if full_rescan:
                conn.execute("DELETE FROM album_scan_cache")
                conn.commit()
            cached_rows = conn.execute("SELECT path, signature, payload FROM album_scan_cache").fetchall()
    cached = {row[0]: (row[1], json.loads(row[2])) for row in cached_rows}
    albums = []
    cache_updates = []
    refreshed_count = 0
    reused_count = 0
    completed = _completed_paths(db_path) if db_path else set()
    for index, folder in enumerate(album_folders):
        files = _audio_files(folder)
        signature = _folder_signature(files)
        try:
            relative = str(folder.relative_to(root))
        except ValueError:
            continue
        cached_entry = cached.get(str(folder))
        if cached_entry and cached_entry[0] == signature:
            album = cached_entry[1]
            reused_count += 1
            scan_status = "Reusing saved tags"
        else:
            refreshed_count += 1
            scan_status = "Reading changed album"
            tags = []
            for path in files:
                genres = []
                if MutagenFile is not None:
                    try:
                        audio = MutagenFile(str(path), easy=True)
                        raw = audio.get("genre", []) if audio and audio.tags else []
                        genres = [str(value) for value in (raw if isinstance(raw, (list, tuple)) else [raw]) if value]
                    except Exception:
                        pass
                tags.append(genres)
            common = tags[0] if tags else []
            uniform = all(values == common for values in tags)
            album = {
                "path": str(folder), "relative_path": relative,
                "name": folder.name, "artist": folder.parent.name if folder.parent != root else "",
                "track_count": len(files),
                "genres": common if uniform else [], "uniform_genres": uniform,
            }
        album = {**album, "done": str(folder) in completed}
        album.setdefault("tracks", [{"path": str(path), "name": path.name} for path in files])
        albums.append(album)
        if db_path:
            cache_updates.append((str(folder), signature, json.dumps({k: v for k, v in album.items() if k != "done"})))
        if progress_cb:
            progress_cb(index + 1, len(album_folders), relative, scan_status)
    if db_path:
        with sqlite3.connect(str(db_path), timeout=30) as conn:
            current_paths = {str(folder) for folder in album_folders}
            for stale_path in cached.keys() - current_paths:
                conn.execute("DELETE FROM album_scan_cache WHERE path = ?", (stale_path,))
            conn.executemany("INSERT OR REPLACE INTO album_scan_cache (path, signature, payload) VALUES (?, ?, ?)", cache_updates)
            conn.execute("INSERT OR REPLACE INTO album_scan_state (key, value) VALUES ('last_scan', CURRENT_TIMESTAMP)")
            conn.commit()
    return {
        "albums": sorted(albums, key=lambda item: item["relative_path"].casefold()),
        "refreshed": refreshed_count,
        "reused": reused_count,
    }


def apply_album_genres(music_dir, album_dir, genres, backup_dir, db_path=None, genre_values=None):
    """Back up and apply an ordered genre list to every supported track in one album folder."""
    root = Path(music_dir).resolve()
    album = Path(album_dir).resolve()
    if album == root or root not in album.parents:
        return {"ok": False, "error": "Choose an album folder inside the configured music directory."}
    if not album.is_dir():
        return {"ok": False, "error": "Album folder not found."}
    clean_genres = [str(value).strip() for value in genres if str(value).strip()]
    if not clean_genres:
        return {"ok": False, "error": "Enter at least one genre value."}
    if MutagenFile is None:
        return {"ok": False, "error": "Mutagen is required to edit audio tags."}
    files = _audio_files(album)
    if not files:
        return {"ok": False, "error": "No supported audio files were found in this album folder."}

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup_root = Path(backup_dir) / stamp
    backups = []
    changed = []
    try:
        for path in files:
            audio = MutagenFile(str(path), easy=True)
            if audio is None:
                raise RuntimeError(f"Unsupported or unreadable audio file: {path.name}")
            if audio.tags is None:
                audio.add_tags()
            backup = backup_root / path.relative_to(root)
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup)
            backups.append((path, backup))
            audio["genre"] = list(clean_genres)
            audio.save()
            changed.append(path)

            check = MutagenFile(str(path), easy=True)
            written = check.get("genre", []) if check and check.tags else []
            written = list(written) if isinstance(written, (list, tuple)) else [written]
            if written != clean_genres:
                raise RuntimeError(f"Genre verification failed for {path.name}")
    except Exception as exc:
        rollback_errors = []
        for path, backup in reversed(backups):
            try:
                shutil.copy2(backup, path)
            except Exception as rollback_exc:
                rollback_errors.append(f"{path.name}: {rollback_exc}")
        message = str(exc)
        if rollback_errors:
            message += "; rollback errors: " + "; ".join(rollback_errors)
        return {"ok": False, "error": message, "backups": str(backup_root)}

    if db_path:
        _init_db(db_path)
        with sqlite3.connect(str(db_path), timeout=30) as conn:
            conn.execute("INSERT OR REPLACE INTO completed_albums (path, completed_at) VALUES (?, CURRENT_TIMESTAMP)", (str(album),))
            signature = _folder_signature(files)
            payload = {
                "path": str(album), "relative_path": str(album.relative_to(root)),
                "name": album.name, "artist": album.parent.name if album.parent != root else "",
                "track_count": len(files),
                "genres": clean_genres, "uniform_genres": True,
            }
            conn.execute("INSERT OR REPLACE INTO album_scan_cache (path, signature, payload) VALUES (?, ?, ?)",
                         (str(album), signature, json.dumps(payload)))
        remember_genre_values(db_path, genre_values)
    return {"ok": True, "updated_files": len(changed), "genres": clean_genres, "backups": str(backup_root)}


def apply_artist_genres(music_dir, album_dir, genres, backup_dir, db_path=None, genre_values=None):
    """Apply one ordered genre list to every supported track below the selected album's artist folder."""
    root = Path(music_dir).resolve()
    selected_album = Path(album_dir).resolve()
    artist_dir = selected_album.parent
    if artist_dir == root or root not in artist_dir.parents or not artist_dir.is_dir():
        return {"ok": False, "error": "Could not determine a valid artist folder inside the configured music directory."}
    clean_genres = [str(value).strip() for value in genres if str(value).strip()]
    if not clean_genres:
        return {"ok": False, "error": "Enter at least one genre value."}
    if MutagenFile is None:
        return {"ok": False, "error": "Mutagen is required to edit audio tags."}

    files = []
    for current, dirs, names in os.walk(artist_dir):
        dirs.sort(key=str.casefold)
        files.extend(Path(current) / name for name in names if Path(name).suffix.lower() in SUPPORTED_EXTS)
    files.sort(key=lambda path: str(path).casefold())
    if not files:
        return {"ok": False, "error": "No supported audio files were found under this artist folder."}

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup_root = Path(backup_dir) / stamp
    backups = []
    try:
        for path in files:
            audio = MutagenFile(str(path), easy=True)
            if audio is None:
                raise RuntimeError(f"Unsupported or unreadable audio file: {path.name}")
            if audio.tags is None:
                audio.add_tags()
            backup = backup_root / path.relative_to(root)
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup)
            backups.append((path, backup))
            audio["genre"] = list(clean_genres)
            audio.save()
            check = MutagenFile(str(path), easy=True)
            written = check.get("genre", []) if check and check.tags else []
            written = list(written) if isinstance(written, (list, tuple)) else [written]
            if written != clean_genres:
                raise RuntimeError(f"Genre verification failed for {path.name}")
    except Exception as exc:
        rollback_errors = []
        for path, backup in reversed(backups):
            try:
                shutil.copy2(backup, path)
            except Exception as rollback_exc:
                rollback_errors.append(f"{path.name}: {rollback_exc}")
        message = str(exc)
        if rollback_errors:
            message += "; rollback errors: " + "; ".join(rollback_errors)
        return {"ok": False, "error": message, "backups": str(backup_root)}

    album_files = {}
    for path in files:
        album_files.setdefault(path.parent, []).append(path)
    if db_path:
        _init_db(db_path)
        with sqlite3.connect(str(db_path), timeout=30) as conn:
            for album, album_tracks in album_files.items():
                conn.execute("INSERT OR REPLACE INTO completed_albums (path, completed_at) VALUES (?, CURRENT_TIMESTAMP)", (str(album),))
                payload = {
                    "path": str(album), "relative_path": str(album.relative_to(root)),
                    "name": album.name, "artist": album.parent.name if album.parent != root else "",
                    "track_count": len(album_tracks), "genres": clean_genres, "uniform_genres": True,
                }
                conn.execute("INSERT OR REPLACE INTO album_scan_cache (path, signature, payload) VALUES (?, ?, ?)",
                             (str(album), _folder_signature(album_tracks), json.dumps(payload)))
        remember_genre_values(db_path, genre_values)
    return {
        "ok": True, "updated_files": len(files), "updated_albums": len(album_files),
        "genres": clean_genres, "backups": str(backup_root), "artist": artist_dir.name,
    }
