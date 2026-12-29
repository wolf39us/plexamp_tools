"""Browse Plex tracks and explicitly apply reviewed genre tags to local files."""
import hashlib
import json
import re
import shutil
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from core import genre_collapser as gc

try:
    from mutagen import File as MutagenFile
except ImportError:
    MutagenFile = None

EXTENSIONS = {".flac", ".mp3", ".m4a"}


def _root(config):
    root = Path(config["music_dir"]).resolve()
    host = Path(config["plex"].get("host_root") or "").resolve()
    if not root.is_dir() or not host.is_dir() or (host != root and root not in host.parents):
        raise ValueError("Host Root must be inside the configured music directory")
    return root, host


def _local_path(plex_path, config):
    root, host = _root(config)
    plex_root = PurePosixPath(config["plex"].get("plex_root") or "")
    path = PurePosixPath(plex_path)
    if not plex_root.is_absolute() or not path.is_absolute():
        return None
    try:
        relative = path.relative_to(plex_root)
    except ValueError:
        return None
    if not relative.parts or ".." in relative.parts:
        return None
    local = (host / str(relative)).resolve()
    if root not in local.parents or host not in local.parents or local.suffix.lower() not in EXTENSIONS:
        return None
    return local


def _db(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30)
    conn.execute("""CREATE TABLE IF NOT EXISTS tracks (
        id TEXT PRIMARY KEY, title TEXT, artist TEXT, album TEXT, plex_path TEXT,
        local_path TEXT, plex_genres TEXT)""")
    conn.execute("CREATE TABLE IF NOT EXISTS reviews (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
    conn.commit()
    return conn


def scan_tracks(db_path, config, progress=None, track_pages=None):
    _root(config)
    sections = gc._container(config["plex"], "/library/sections").get("Directory", [])
    sections = [s for s in sections if s.get("type") == "artist"]
    if not sections:
        raise ValueError("No music libraries were returned by Plex")
    rows = []
    for section in sections:
        section_id = str(section.get("key", ""))
        if not re.fullmatch(r"[0-9]+", section_id):
            raise ValueError("Plex returned an invalid library ID")
        pages = (track_pages or {}).get(section_id)
        if pages is None:
            pages = gc._pages(config["plex"], f"/library/sections/{section_id}/all", {"type": 10}, "Metadata")
        for items, start, total in pages:
            for track in items:
                for media in track.get("Media", []):
                    for part in media.get("Part", []):
                        plex_path = part.get("file")
                        if not plex_path:
                            continue
                        local = _local_path(plex_path, config)
                        key = hashlib.sha256((section_id + "\0" + str(track.get("ratingKey")) + "\0" + plex_path).encode()).hexdigest()
                        genres = [g.get("tag") or g.get("title") for g in track.get("Genre", [])]
                        rows.append((key, track.get("title", ""), track.get("grandparentTitle", ""),
                                     track.get("parentTitle", ""), plex_path,
                                     str(local) if local and local.is_file() else None,
                                     json.dumps([g for g in genres if g])))
            if progress:
                progress(f"{section.get('title', section_id)} · {start + len(items)}" +
                         (f" / {total}" if total is not None else "") + " tracks")
    with closing(_db(db_path)) as conn, conn:
        conn.execute("DELETE FROM tracks")
        conn.executemany("INSERT OR REPLACE INTO tracks VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    return {"count": len({r[0] for r in rows}), "local": len({r[0] for r in rows if r[5]})}


def _read_genres(path):
    if MutagenFile is None:
        raise ValueError("Install Mutagen to read and write file tags")
    audio = MutagenFile(str(path), easy=True)
    if audio is None:
        raise ValueError("Unsupported audio file")
    return list(audio.get("genre", [])) if audio.tags else []


def _reviews(conn):
    return {key: json.loads(payload) for key, payload in conn.execute("SELECT id, payload FROM reviews")}


def _save_review(db_path, key, review):
    with closing(_db(db_path)) as conn, conn:
        if review is None:
            conn.execute("DELETE FROM reviews WHERE id = ?", (key,))
        else:
            conn.execute("INSERT OR REPLACE INTO reviews VALUES (?, ?)", (key, json.dumps(review)))


def _suggestion(source, rules, limit):
    return gc.collapse_genres(source, rules, limit)


def _review_status(current, review, suggestion):
    if not review or (review.get("approved") is None and review.get("applied") is None):
        return "needs_review"
    expected = review.get("applied") if review.get("applied") is not None else review.get("approved_current")
    if expected is not None and current != expected:
        return "external_change"
    if review.get("suggested") != suggestion:
        return "mapping_changed"
    if review.get("approved") is not None:
        return "approved"
    if review.get("applied") is not None:
        return "updated"
    return "needs_review"


def track_page(db_path, config, rules, limit, query="", offset=0, size=50, status="all"):
    _root(config)
    offset = max(0, int(offset))
    size = max(1, min(100, int(size)))
    pattern = "%" + query + "%"
    with closing(_db(db_path)) as conn:
        reviews = _reviews(conn)
        where = "WHERE title LIKE ? OR artist LIKE ? OR album LIKE ? OR plex_path LIKE ?"
        rows = conn.execute("SELECT id, title, artist, album, plex_path, local_path, plex_genres FROM tracks " +
                            where + " ORDER BY artist, album, title, id", (pattern,) * 4).fetchall()

    def matches(row):
        review = reviews.get(row[0])
        changed = bool(review and (review.get("applied") is not None or review.get("approved") is not None)
                       and (review.get("suggested") != _suggestion(review["source"], rules, limit)
                            or len(review.get("approved") or []) > limit))
        if status == "approved":
            return bool(review and review.get("approved") is not None and not changed)
        if status == "updated":
            return bool(review and review.get("applied") is not None and not changed
                        and review.get("approved") is None)
        if status == "mapping_changed":
            return changed
        if status == "needs_review":
            return not review or (review.get("approved") is None and review.get("applied") is None)
        return True

    if status != "all":
        rows = [row for row in rows if matches(row)]
    total = len(rows)
    tracks = []
    for key, title, artist, album, plex_path, local, plex_genres in rows[offset:offset + size]:
        current, proposed, source, omitted, error, review_status = [], [], [], [], None, "unavailable"
        try:
            path = _local_path(plex_path, config)
            if not local or path is None or str(path) != local or not path.is_file():
                raise ValueError("Local file unavailable")
            current = _read_genres(path)
            review = reviews.get(key)
            source = review["source"] if review else current
            details = gc.collapse_details(source, rules, limit)
            suggestion = details["genres"]
            omitted = details["omitted"]
            review_status = _review_status(current, review, suggestion)
            if review_status == "approved" and len(review["approved"]) > limit:
                review_status = "mapping_changed"
            if review_status == "approved":
                proposed = review["approved"]
            elif review_status == "updated":
                proposed = current
            else:
                proposed = suggestion
        except Exception as exc:
            error = str(exc)
        tracks.append({"id": key, "title": title, "artist": artist, "album": album,
                       "path": local or plex_path, "plex_genres": json.loads(plex_genres),
                       "current": current, "source": source, "proposed": proposed, "omitted": omitted,
                       "status": review_status, "error": error})
    return {"tracks": tracks, "total": total, "offset": offset, "size": size}


def _checked_file(plex_path, config):
    path = _local_path(plex_path, config)
    if path is None or not path.is_file():
        raise ValueError("Local file unavailable or outside the music directory")
    return path


def _signature(path):
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def _write_manifest(folder, manifest):
    temp = folder / "manifest.tmp"
    temp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    temp.replace(folder / "manifest.json")


def _records(db_path):
    with closing(_db(db_path)) as conn:
        return ({row[0]: row[1] for row in conn.execute("SELECT id, plex_path FROM tracks")}, _reviews(conn))


def _clean_genres(genres, limit):
    if not isinstance(genres, list) or not 1 <= len(genres) <= limit:
        raise ValueError(f"Enter between 1 and {limit} genres for this track")
    genres = [gc._name(v) for v in genres]
    if len({v.casefold() for v in genres}) != len(genres):
        raise ValueError("Duplicate genres are not allowed")
    return genres


def approve_tracks(db_path, config, rules, limit, selections, progress=None):
    """Store reviewed proposals without modifying audio files."""
    if not isinstance(selections, list) or not 1 <= len(selections) <= 100:
        raise ValueError("Select between 1 and 100 tracks")
    records, reviews = _records(db_path)
    results = []
    for index, selection in enumerate(selections):
        if progress:
            progress(f"Approving track {index + 1} / {len(selections)}")
        key = selection.get("id")
        try:
            path = _checked_file(records[key], config)
            current = _read_genres(path)
            if current != selection.get("original"):
                raise ValueError("File genres changed since preview; reload the track")
            review = reviews.get(key, {})
            expected = review.get("applied") if review.get("applied") is not None else review.get("approved_current")
            if expected is not None and current != expected:
                raise ValueError("File changed outside the editor; use current tags as source first")
            genres = _clean_genres(selection.get("genres"), limit)
            source = review.get("source", current)
            review = {**review, "source": source, "approved": genres, "approved_current": current,
                      "suggested": _suggestion(source, rules, limit)}
            _save_review(db_path, key, review)
            reviews[key] = review
            results.append({"id": key, "status": "approved"})
        except Exception as exc:
            results.append({"id": key, "status": "error", "error": str(exc)})
    return {"results": results}


def rebase_track(db_path, config, key):
    """Use externally edited file tags as the new mapping source."""
    records, _ = _records(db_path)
    path = _checked_file(records[key], config)
    _save_review(db_path, key, {"source": _read_genres(path)})
    return {"results": [{"id": key, "status": "rebased"}]}


def _write_genres(path, genres):
    audio = MutagenFile(str(path), easy=True)
    if audio is None:
        raise ValueError("Unsupported audio file")
    if audio.tags is None:
        if not genres:
            return
        audio.add_tags()
    if genres:
        audio["genre"] = genres
    elif "genre" in audio:
        del audio["genre"]
    audio.save()
    if _read_genres(path) != genres:
        raise ValueError("Genre verification failed")


def apply_tracks(db_path, backup_root, config, rules, limit, keys, progress=None, group=None):
    if MutagenFile is None:
        raise ValueError("Install Mutagen to write file tags")
    if not isinstance(keys, list) or not 1 <= len(keys) <= 100:
        raise ValueError("Select between 1 and 100 approved tracks")
    records, reviews = _records(db_path)
    batch = uuid.uuid4().hex
    folder = Path(backup_root) / batch
    folder.mkdir(parents=True, exist_ok=False)
    manifest = {"id": batch, "created": datetime.now(timezone.utc).isoformat(),
                "format": "genres-v1", "group": group, "files": []}
    _write_manifest(folder, manifest)
    results = []
    used = set()
    for index, key in enumerate(keys):
        if progress:
            progress(f"Applying track {index + 1} / {len(keys)}")
        entry = path = None
        try:
            if key not in records:
                raise ValueError("Track is no longer in the catalog")
            review = reviews.get(key)
            if not review or review.get("approved") is None:
                raise ValueError("Track must be approved before applying")
            path = _checked_file(records[key], config)
            if str(path) in used:
                raise ValueError("Duplicate file selection")
            used.add(str(path))
            current = _read_genres(path)
            if current != review["approved_current"]:
                raise ValueError("File genres changed since approval; reload the track")
            if _suggestion(review["source"], rules, limit) != review["suggested"]:
                raise ValueError("Mapping changed since approval; review and approve again")
            genres = _clean_genres(review["approved"], limit)
            if current == genres:
                _save_review(db_path, key, {**review, "applied": current, "approved": None, "approved_current": None})
                results.append({"id": key, "status": "unchanged"})
                continue
            # Persist the genre values before changing the file. No audio copy is made.
            entry = {"id": key, "path": str(path), "plex_path": records[key],
                     "status": "backed_up", "original": current, "genres": genres, "prior_review": review}
            manifest["files"].append(entry)
            _write_manifest(folder, manifest)
            _write_genres(path, genres)
            entry["status"] = "applied"
            _write_manifest(folder, manifest)
            _save_review(db_path, key, {**review, "applied": genres, "approved": None, "approved_current": None})
            results.append({"id": key, "status": "applied"})
        except Exception as exc:
            if entry and path:
                try:
                    if _read_genres(path) != entry["original"]:
                        _write_genres(path, entry["original"])
                    entry["status"] = "restored_after_error"
                    _save_review(db_path, key, entry["prior_review"])
                except Exception as restore_error:
                    entry["status"] = "restore_failed"
                    exc = ValueError(f"{exc}; genre restore failed: {restore_error}")
                _write_manifest(folder, manifest)
            results.append({"id": key, "status": "error", "error": str(exc)})
    return {"batch": batch, "results": results}


def _manifests(backup_root):
    root = Path(backup_root)
    if not root.is_dir():
        return []
    result = []
    for path in root.glob("*/manifest.json"):
        try:
            result.append((path.parent, json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError, KeyError):
            continue
    return result


def list_backups(backup_root):
    manifests = _manifests(backup_root)
    groups = {data["id"]: {"id": data["id"], "created": data["created"], "count": 0}
              for _, data in manifests if data.get("kind") == "group"}
    result = []
    for _, data in manifests:
        if data.get("kind") == "group":
            continue
        count = sum(f["status"] in ("applied", "backed_up", "restore_failed") for f in data.get("files", []))
        if data.get("group") in groups:
            groups[data["group"]]["count"] += count
        elif count:
            result.append({"id": data["id"], "created": data["created"], "count": count})
    result.extend(group for group in groups.values() if group["count"])
    return sorted(result, key=lambda x: x["created"], reverse=True)


def restore_batch(db_path, backup_root, config, batch, progress=None):
    if not isinstance(batch, str) or not re.fullmatch(r"[0-9a-f]{32}", batch):
        raise ValueError("Invalid backup batch")
    folder = Path(backup_root) / batch
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("kind") == "group":
        children = sorted(((path, data) for path, data in _manifests(backup_root) if data.get("group") == batch),
                          key=lambda item: item[1]["created"], reverse=True)
        results = []
        for path, data in children:
            results.extend(restore_batch(db_path, backup_root, config, data["id"], progress)["results"])
        return {"batch": batch, "results": results}
    results = []
    for entry in manifest["files"]:
        if entry["status"] not in ("applied", "backed_up", "restore_failed"):
            continue
        if progress:
            progress("Restoring " + Path(entry["path"]).name)
        try:
            path = _checked_file(entry["plex_path"], config)
            if str(path) != entry["path"]:
                raise ValueError("File location changed")
            if manifest.get("format") == "genres-v1":
                current = _read_genres(path)
                if current != entry["genres"] and current != entry["original"]:
                    raise ValueError("Genres changed after the batch; inspect this track manually")
                _write_genres(path, entry["original"])
            else:
                # Older batches used full-file backups.
                if not entry.get("signature") or _signature(path) != entry["signature"]:
                    raise ValueError("File changed after the batch; restore manually if needed")
                name = entry["backup"]
                if Path(name).name != name:
                    raise ValueError("Invalid backup filename")
                shutil.copy2(folder / name, path)
            if entry.get("id"):
                _save_review(db_path, entry["id"], entry.get("prior_review"))
            entry["status"] = "restored"
            results.append({"path": str(path), "status": "restored"})
        except Exception as exc:
            results.append({"path": entry["path"], "status": "error", "error": str(exc)})
        _write_manifest(folder, manifest)
    return {"batch": batch, "results": results}


def bulk_apply(db_path, backup_root, config, rules, limit, progress=None):
    """Approve and apply every eligible changed track in resumable backup batches."""
    group = uuid.uuid4().hex
    folder = Path(backup_root) / group
    folder.mkdir(parents=True, exist_ok=False)
    _write_manifest(folder, {"id": group, "kind": "group", "created": datetime.now(timezone.utc).isoformat()})
    offset = 0
    counts = {"applied": 0, "unchanged": 0, "skipped": 0, "errors": 0}
    errors = []
    seen_paths = set()
    while True:
        if progress:
            progress(f"Processing tracks {offset} · {counts['applied']} applied")
        page = track_page(db_path, config, rules, limit, offset=offset, size=100)
        selections = []
        for row in page["tracks"]:
            if row["error"] or row["status"] in ("external_change", "unavailable") or row["path"] in seen_paths:
                counts["skipped"] += 1
                continue
            seen_paths.add(row["path"])
            if row["status"] == "updated" or row["current"] == row["proposed"] or not row["proposed"]:
                counts["unchanged"] += 1
                continue
            selections.append({"id": row["id"], "original": row["current"], "genres": row["proposed"]})
        if selections:
            approval = approve_tracks(db_path, config, rules, limit, selections)
            keys = [r["id"] for r in approval["results"] if r["status"] == "approved"]
            failures = [r for r in approval["results"] if r["status"] == "error"]
            counts["errors"] += len(failures)
            errors.extend(failures[:max(0, 50 - len(errors))])
            if keys:
                applied = apply_tracks(db_path, backup_root, config, rules, limit, keys, group=group)
                for result in applied["results"]:
                    if result["status"] in ("applied", "unchanged"):
                        counts[result["status"]] += 1
                    else:
                        counts["errors"] += 1
                        if len(errors) < 50:
                            errors.append(result)
        offset += len(page["tracks"])
        if offset >= page["total"] or not page["tracks"]:
            break
    return {"batch": group, "counts": counts, "errors": errors, "processed": offset}
