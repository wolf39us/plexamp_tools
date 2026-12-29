"""Shazam catalog recognition through the open-source SongRec CLI."""

import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

COMPARE_FIELDS = ("ARTIST", "TITLE", "ALBUM", "DATE", "ISRC")


def _tag_value(tags, key):
    value = tags.get(key)
    if isinstance(value, list):
        return "; ".join(str(part).strip() for part in value if str(part).strip())
    return str(value).strip() if value is not None else ""


def _normalize_tag(value):
    return " ".join(str(value or "").casefold().split())


def compare_tags(current, proposed):
    """Return differences for Shazam identity fields, excluding genre."""
    differences = []
    for key in COMPARE_FIELDS:
        suggestion = _tag_value(proposed, key)
        if not suggestion:
            continue
        existing = _tag_value(current, key)
        existing_norm, suggestion_norm = _normalize_tag(existing), _normalize_tag(suggestion)
        if key == "DATE" and len(existing_norm) >= 4 and len(suggestion_norm) >= 4 and existing_norm[:4] == suggestion_norm[:4]:
            existing_is_year = len(existing_norm) == 4 or existing_norm[4:5] == "-"
            suggested_is_year = len(suggestion_norm) == 4 or suggestion_norm[4:5] == "-"
            if existing_is_year and suggested_is_year:
                continue
        if existing_norm != suggestion_norm:
            differences.append({"field": key, "current": existing, "suggested": suggestion})
    return differences


def _first_value(data, *keys):
    if not isinstance(data, dict):
        return None
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return value
    return None


def _extract_song(data):
    """Normalize SongRec/Shazam JSON variants to a compact song record."""
    if not isinstance(data, dict):
        return None
    track = data.get("track") if isinstance(data.get("track"), dict) else data
    title = _first_value(track, "title", "trackName", "name")
    artist = _first_value(track, "subtitle", "artist", "artistName", "performer")
    if not artist:
        artists = track.get("artists")
        if isinstance(artists, list) and artists:
            artist = artists[0].get("name") if isinstance(artists[0], dict) else str(artists[0])
    if not title and not artist:
        return None
    url = _first_value(track, "url", "shareUrl", "webUrl")
    if not url and isinstance(track.get("share"), dict):
        url = _first_value(track["share"], "href", "shareUrl", "shareurl")
    tags = {}
    if artist:
        tags["ARTIST"] = artist
    if title:
        tags["TITLE"] = title
    if track.get("isrc"):
        tags["ISRC"] = str(track["isrc"])
    genres = track.get("genres")
    if isinstance(genres, dict) and genres.get("primary"):
        tags["GENRE"] = str(genres["primary"])
    year = None
    album = None
    for section in track.get("sections", []) if isinstance(track.get("sections"), list) else []:
        for metadata in section.get("metadata", []) if isinstance(section, dict) else []:
            if not isinstance(metadata, dict):
                continue
            field = str(metadata.get("title", "")).strip().casefold()
            value = str(metadata.get("text", "")).strip()
            if field == "album" and value:
                album = album or value
            elif field in ("released", "release date", "year") and value:
                year = year or value[:10]
    if album:
        tags["ALBUM"] = album
    if year:
        tags["DATE"] = year
    return {"title": title or "Unknown title", "artist": artist or "Unknown artist", "url": url, "tags": tags}


def identify_with_shazam(file_path):
    """Recognize one audio file against Shazam using SongRec, if installed."""
    executable = shutil.which("songrec")
    if not executable:
        return {
            "ok": False,
            "error": "Shazam recognition needs SongRec. On CachyOS/Arch, install it with: sudo pacman -S songrec",
        }

    try:
        result = subprocess.run(
            [executable, "recognize", "--json", str(file_path)],
            capture_output=True,
            text=True,
            timeout=90,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "Shazam recognition timed out."}
    except OSError as error:
        return {"ok": False, "error": f"Could not start SongRec: {error}"}

    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"SongRec exited with code {result.returncode}"
        return {"ok": False, "error": detail[-1200:]}

    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "error": result.stderr.strip() or "SongRec returned an unreadable response."}

    candidates = []
    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict):
        # SongRec's Shazam response has a top-level `matches` array of timing
        # hits plus a separate top-level `track` object with the identity.
        # Prefer that track before treating `matches` as song records.
        records = [payload] if _extract_song(payload) else (payload.get("songs") or payload.get("matches") or [])
    else:
        records = []
    for record in records:
        song = _extract_song(record)
        if song:
            candidates.append(song)
    if not candidates:
        return {"ok": True, "matches": [], "provider": "Shazam"}
    return {"ok": True, "matches": candidates[:5], "provider": "Shazam"}


def apply_identified_tags(file_path, tags, music_dir, backup_root, clear_other_tags=False):
    """Back up then apply only the selected Shazam-proposed tags to one file."""
    allowed = {"ARTIST", "TITLE", "ALBUM", "DATE", "GENRE", "ISRC"}
    selected = {
        str(key).upper(): str(value).strip()
        for key, value in (tags or {}).items()
        if str(key).upper() in allowed and value not in (None, "")
    }
    if any(len(value) > 512 for value in selected.values()):
        return {"ok": False, "error": "Tag values must be 512 characters or fewer."}
    if not selected:
        return {"ok": False, "error": "Select at least one non-empty tag to apply."}

    path = Path(file_path)
    ext = path.suffix.lower()
    if ext not in {".flac", ".mp3", ".m4a"}:
        return {"ok": False, "error": "Tag writing is supported for FLAC, MP3, and M4A files."}

    from core.release_dates import create_file_tag_backup, extract_audio_tags, restore_file_tags

    preserved_genres = []
    if clear_other_tags and "GENRE" not in selected:
        current_tags, _ = extract_audio_tags(path)
        genre = current_tags.get("GENRE")
        if isinstance(genre, list):
            preserved_genres = [str(value).strip() for value in genre if str(value).strip()]
        elif genre not in (None, ""):
            preserved_genres = [str(genre).strip()]

    backup_dir = Path(backup_root) / str(time.time_ns())
    try:
        backup_path, _ = create_file_tag_backup(path, music_dir, backup_dir)
    except Exception as error:
        return {"ok": False, "error": f"Could not back up current tags; no tags were changed: {error}"}

    try:
        if ext == ".flac":
            command = ["metaflac"]
            if clear_other_tags:
                command.append("--remove-all-tags")
            tags_to_write = dict(selected)
            if "GENRE" not in selected and preserved_genres:
                tags_to_write["GENRE"] = preserved_genres[0]
            for key, value in tags_to_write.items():
                if not clear_other_tags:
                    command.append(f"--remove-tag={key}")
                if key == "GENRE" and "GENRE" not in selected and preserved_genres:
                    command.extend(f"--set-tag=GENRE={genre_value}" for genre_value in preserved_genres)
                else:
                    command.append(f"--set-tag={key}={value}")
            command.append(str(path))
            result = subprocess.run(command, capture_output=True, text=True, timeout=20)
            if result.returncode != 0:
                restored = restore_file_tags(path, backup_path)
                detail = result.stderr.strip() or "metaflac failed"
                if not restored:
                    detail += f"; restore the original tags from {backup_path}"
                return {"ok": False, "error": detail, "backup_path": backup_path}
        else:
            if not shutil.which("ffmpeg"):
                return {"ok": False, "error": "ffmpeg is required to write tags to MP3 and M4A files.", "backup_path": backup_path}
            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as temp_file:
                temp_path = Path(temp_file.name)
            try:
                command = ["ffmpeg", "-y", "-i", str(path)]
                if clear_other_tags:
                    command.extend(["-map", "0", "-map_metadata", "-1"])
                aliases = {"ARTIST": "artist", "TITLE": "title", "ALBUM": "album", "DATE": "date", "GENRE": "genre", "ISRC": "isrc"}
                tags_to_write = dict(selected)
                if "GENRE" not in selected and preserved_genres:
                    tags_to_write["GENRE"] = "; ".join(preserved_genres)
                for key, value in tags_to_write.items():
                    command.extend(["-metadata", f"{aliases[key]}={value}"])
                command.extend(["-c", "copy", str(temp_path)])
                result = subprocess.run(command, capture_output=True, text=True, timeout=60)
                if result.returncode != 0 or not temp_path.exists() or temp_path.stat().st_size == 0:
                    return {"ok": False, "error": result.stderr.strip()[-1200:] or "ffmpeg failed", "backup_path": backup_path}
                shutil.move(str(temp_path), str(path))
            finally:
                if temp_path.exists():
                    temp_path.unlink()

        written, _ = extract_audio_tags(path)
        mismatches = []
        for key, expected in selected.items():
            actual = written.get(key)
            if isinstance(actual, list):
                actual = "; ".join(str(value) for value in actual)
            if str(actual or "").casefold() != expected.casefold():
                mismatches.append(f"{key}: expected {expected!r}, got {actual or '<missing>'!r}")
        if mismatches:
            restored = restore_file_tags(path, backup_path)
            suffix = " Original tags were restored." if restored else f" Restore them from {backup_path}."
            return {"ok": False, "error": "Tag verification failed: " + "; ".join(mismatches) + suffix, "backup_path": backup_path}
        return {"ok": True, "path": str(path), "applied": selected, "backup_path": backup_path}
    except Exception as error:
        return {"ok": False, "error": str(error), "backup_path": backup_path}
