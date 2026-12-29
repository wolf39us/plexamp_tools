"""Shared scan inventory, metadata-only backups and reversible moves."""
import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path

from core import genre_tracks
from core.config import get_abs_path

WRITE_LOCK = threading.RLock()


def db():
    conn = sqlite3.connect(get_abs_path("library.sqlite3"), timeout=30)
    conn.execute("CREATE TABLE IF NOT EXISTS state(root TEXT, name TEXT, data TEXT, PRIMARY KEY(root,name))")
    conn.execute("CREATE TABLE IF NOT EXISTS tags(path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, genres TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS trash(id TEXT PRIMARY KEY, root TEXT, relative TEXT, removed REAL)")
    return conn


def state(name, cfg, data=None):
    root = str(Path(cfg["music_dir"]).resolve())
    with closing(db()) as conn, conn:
        if data is not None:
            conn.execute("INSERT OR REPLACE INTO state VALUES(?,?,?)", (root, name, json.dumps(data)))
            return data
        row = conn.execute("SELECT data FROM state WHERE root=? AND name=?", (root, name)).fetchone()
        return json.loads(row[0]) if row else {}


def invalidate(cfg):
    with WRITE_LOCK:
        scan = state("scan", cfg)
        state("scan", cfg, dict(scan, dirty=True, revision=time.time_ns()))


def needs_refresh(cfg, tool):
    scan = state("scan", cfg)
    revision = scan.get("revision")
    if scan.get("dirty") and revision and state(tool, cfg).get("revision") != revision:
        return {"revision": revision}
    return None


def discover(cfg, check):
    root = Path(cfg["music_dir"]).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Music directory not found")

    def failed(exc):
        raise exc

    entries = []
    for folder, dirs, names in os.walk(root, onerror=failed):
        check()
        dirs.sort(key=str.casefold)
        entries.append((folder, dirs, [n for n in names if not (Path(folder) / n).is_symlink()]))
    return entries


def index_tags(entries, full, progress):
    from core.album_genres import SUPPORTED_EXTS
    with closing(db()) as conn, conn:
        old = {} if full else {p: (size, stamp, data) for p, size, stamp, data in conn.execute("SELECT * FROM tags")}
        rows = []
        tags = {}
        for i, (folder, _, files) in enumerate(entries):
            if i % 20 == 0:
                progress(i / len(entries))
            for name in files:
                path = Path(folder) / name
                if path.suffix.lower() not in SUPPORTED_EXTS:
                    continue
                key = str(path)
                stat = path.stat()
                signature = (stat.st_size, stat.st_mtime_ns)
                if key in old and old[key][:2] == signature:
                    raw = old[key][2]
                else:
                    try:
                        raw = json.dumps(genre_tracks._read_genres(path))
                    except Exception:
                        continue
                tags[key] = json.loads(raw)
                rows.append((key, *signature, raw))
        conn.execute("DELETE FROM tags")
        conn.executemany("INSERT INTO tags VALUES(?,?,?,?)", rows)
        return tags


def checked(root, raw):
    path = Path(raw)
    if path.is_symlink() or path.resolve() != path or root not in path.parents:
        raise ValueError("Choose a file or folder inside the configured music library")
    return path


def remove(cfg, path):
    root = Path(cfg["music_dir"]).resolve()
    path = checked(root, path)
    if not path.is_file():
        raise ValueError("File no longer exists")
    if not cfg.get("recycle"):
        path.unlink()
        return
    folder = root.parent / ".plexamp-trash"
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink():
        raise ValueError("Invalid recycle bin")
    item = uuid.uuid4().hex
    with closing(db()) as conn, conn:
        conn.execute("INSERT INTO trash VALUES(?,?,?,?)", (item, str(root), str(path.relative_to(root)), time.time()))
    try:
        path.rename(folder / item)
    except OSError:
        with closing(db()) as conn, conn:
            conn.execute("DELETE FROM trash WHERE id=?", (item,))
        raise ValueError("Recycle move failed. Use a writable parent folder on the same filesystem.")


def trash_list(cfg):
    root = Path(cfg["music_dir"]).resolve()
    with closing(db()) as conn:
        return [{"id": key, "name": name, "removed": ts} for key, name, ts in conn.execute(
            "SELECT id,relative,removed FROM trash WHERE root=? ORDER BY removed DESC", (str(root),))]


def restore(cfg, item):
    root = Path(cfg["music_dir"]).resolve()
    with closing(db()) as conn, conn:
        row = conn.execute("SELECT relative FROM trash WHERE id=? AND root=?", (item, str(root))).fetchone()
        if not row:
            raise ValueError("Unknown item")
        target = checked(root, root / row[0])
        source = root.parent / ".plexamp-trash" / item
        if source.resolve() != source or not source.is_file() or target.exists():
            raise ValueError("Missing item or occupied destination")
        target.parent.mkdir(parents=True, exist_ok=True)
        source.rename(target)
        conn.execute("DELETE FROM trash WHERE id=?", (item,))
    invalidate(cfg)


def album_batches():
    return sorted([p.parent.name for p in get_abs_path("album_genres/backups").glob("*/genres.json")], reverse=True)


def write_album(root, files, genres, folder):
    before = {str(checked(root, p).relative_to(root)): genre_tracks._read_genres(p) for p in files}
    folder.mkdir(parents=True, exist_ok=False)
    with (folder / "genres.json").open("x") as f:
        json.dump({"root": str(root), "before": before, "after": genres}, f)
        f.flush()
        os.fsync(f.fileno())
    changed = []
    try:
        for p in files:
            if before[str(p.relative_to(root))] != genres:
                changed.append(p)
                genre_tracks._write_genres(p, genres)
    except Exception as exc:
        errors = []
        for p in reversed(changed):
            try:
                genre_tracks._write_genres(p, before[str(p.relative_to(root))])
            except Exception:
                errors.append(str(p))
        if errors:
            raise ValueError(f"{exc}. Check rollback for {errors}") from exc
        raise


def restore_album(cfg, batch):
    if batch not in album_batches():
        raise ValueError("Unknown backup")
    root = Path(cfg["music_dir"]).resolve()
    data = json.loads((get_abs_path("album_genres/backups") / batch / "genres.json").read_text())
    if str(root) != data["root"]:
        raise ValueError("Music folder changed")
    pending = []
    for name, original in data["before"].items():
        p = checked(root, root / name)
        current = genre_tracks._read_genres(p)
        if current == original:
            continue
        if current != data["after"]:
            raise ValueError(f"Genres changed since this edit on {name}")
        pending.append((p, original))
    invalidate(cfg)
    for p, original in pending:
        genre_tracks._write_genres(p, original)


def impact(cfg, state_data, proposal):
    """Compare actual collapse outputs, using pre-edit sources for reviewed tracks."""
    from collections import Counter
    from functools import lru_cache
    from core import genre_collapser as gc
    root = Path(cfg["music_dir"]).resolve()
    rules = state_data["rules"]
    limit = state_data["max_outputs"]
    mapping = gc._mapping(rules)
    sources = {gc._key(gc._name(name)) for name in proposal.get("sources", [])}
    targets = [gc._name(target) for target in proposal.get("targets", [])]
    after = dict(mapping)
    if targets:
        after.update({key: targets for key in sources})
    else:
        for key in sources:
            after.pop(key, None)
    proposed = [{"source": k, "targets": v} for k, v in after.items()]

    @lru_cache(maxsize=8192)
    def collapse(values, edited=False):
        return gc.collapse_genres(list(values), proposed if edited else rules, limit) if values else []

    refresh = needs_refresh(cfg, "genres")
    if refresh:
        entries = discover(cfg, lambda: None)
        index_tags(entries, False, lambda _: None)
        state("genres", cfg, refresh)
    with closing(db()) as conn:
        tags = dict(conn.execute("SELECT path,genres FROM tags"))
    with closing(genre_tracks._db(get_abs_path("genre_collapser/tracks.sqlite3"))) as conn:
        reviews = genre_tracks._reviews(conn)
        rows = conn.execute("SELECT id, local_path, title, artist FROM tracks WHERE local_path IS NOT NULL").fetchall()
    changed = stale = matched = available = 0
    counts, examples = Counter(), []
    for key, path, title, artist in rows:
        if not Path(path).is_relative_to(root):
            continue
        review = reviews.get(key, {})
        if "source" in review:
            source = review["source"]
        elif path in tags:
            source = json.loads(tags[path])
        else:
            continue
        available += 1
        keys = {gc._key(v) for v in source if v.strip()}
        counts.update(keys)
        values = tuple(v for v in source if v.strip())
        if review.get("approved") is not None or review.get("applied") is not None:
            stale += int(review.get("suggested") != collapse(values) or len(review.get("approved") or []) > limit)
        if not sources.intersection(keys):
            continue
        matched += 1
        before, result = collapse(values), collapse(values, True)
        if before != result:
            changed += 1
            if len(examples) < 4:
                examples.append(f"{artist} — {title} · {', '.join(before)} → {', '.join(result)}")
    return {"counts": counts, "available": available, "matched": matched, "changed": changed,
            "stale": stale, "examples": examples, "dirty": state("scan", cfg).get("dirty", False)}
