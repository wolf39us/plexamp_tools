"""Find duplicate Plex album entries and safely cycle matching local folders."""
import json
import os
import re
import sqlite3
import time
import urllib.parse
import urllib.request
from collections import Counter
from contextlib import closing
from core.config import get_abs_path
from pathlib import Path


def normalize(value):
    return " ".join((value or "").casefold().split())


def album_key(artist, title):
    artist = normalize(artist)
    if artist.endswith(", the"):
        artist = "the " + artist[:-5].strip()
    return artist, normalize(title).replace("’", "'").replace(".", "")


def folder_key(counts, artist, title):
    key = album_key(artist, title)
    # Prefer the exact artist. Some folders include an extra leading article.
    if key not in counts and key[0].startswith("the "):
        return key[0][4:], key[1]
    return key


def ignored_folders(config, folders=None, ignore=True):
    """Remember exact, case-sensitive folders independently per library and root."""
    root, archive = paths(config)
    scope = (str(root), str(config.get("section_id", "")))
    db = get_abs_path("plex_duplicate_refresh/ignored.sqlite3")
    if folders is None and not db.exists():
        return []
    if folders is not None:
        if not isinstance(folders, list) or not folders:
            raise ValueError("Select at least one album folder")
        for folder in folders:
            if not isinstance(folder, str) or str(Path(folder)) != folder:
                raise ValueError("Invalid album folder")
            if ignore:
                source, _ = checked_paths(root, archive, folder)
                if not source.is_dir():
                    raise ValueError("Album folder missing. Scan again.")
    db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db)) as connection, connection:
        connection.execute("""CREATE TABLE IF NOT EXISTS ignored (
            root TEXT, section TEXT, folder TEXT, PRIMARY KEY(root, section, folder))""")
        if folders:
            sql = ("INSERT OR IGNORE INTO ignored VALUES (?, ?, ?)" if ignore else
                   "DELETE FROM ignored WHERE root=? AND section=? AND folder=?")
            connection.executemany(sql, [(*scope, folder) for folder in folders])
        return [row[0] for row in connection.execute(
            "SELECT folder FROM ignored WHERE root=? AND section=? ORDER BY folder COLLATE NOCASE", scope)]


def album_title(folder):
    return re.sub(r"^\d{4}\s*-\s*", "", folder)


def _request(config, path, params=None):
    url = config["url"].rstrip("/") + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={
        "Accept": "application/json", "X-Plex-Token": config["token"],
    })
    with urllib.request.urlopen(req, timeout=30) as response:
        return response.read()


def _section(config):
    section = str(config.get("section_id", ""))
    if not section.isdigit():
        raise ValueError("Configure a valid Plex music section ID")
    if not config.get("url") or not config.get("token"):
        raise ValueError("Configure the Plex URL and token first")
    return section


def album_counts(config):
    section = _section(config)
    counts = Counter()
    start = 0
    while True:
        raw = _request(config, f"/library/sections/{section}/all", {
            "type": 9, "X-Plex-Container-Start": start, "X-Plex-Container-Size": 1000,
        })
        container = json.loads(raw).get("MediaContainer")
        if not isinstance(container, dict):
            raise ValueError("Plex returned an invalid album response")
        albums = container.get("Metadata", [])
        if not albums and int(container.get("totalSize", container.get("size", 0))) > 0:
            raise ValueError("Plex returned an incomplete album response")
        for album in albums:
            if album.get("type") == "album":
                counts[album_key(album.get("parentTitle"), album.get("title"))] += 1
        start += len(albums)
        total = container.get("totalSize")
        if not albums or (total is not None and start >= int(total)):
            break
        if total is None and len(albums) < 1000:
            break
    return counts


def scan(config):
    root, archive = paths(config)
    counts = album_counts(config)
    ignored = set(ignored_folders(config))
    local_counts = Counter()
    candidates = []
    for artist in sorted(root.iterdir(), key=lambda p: p.name.casefold()):
        if artist.is_symlink() or not artist.is_dir():
            continue
        for album in sorted(artist.iterdir(), key=lambda p: p.name.casefold()):
            if album.is_symlink() or not album.is_dir():
                continue
            title = album_title(album.name)
            key = folder_key(counts, artist.name, title)
            count = counts[key]
            if count > 1:
                local_counts[key] += 1
                relative = str(album.relative_to(root))
                if relative in ignored:
                    continue
                dest = archive / relative
                candidates.append({"relative": relative, "artist": artist.name, "album": title,
                                   "count": count, "archive_exists": os.path.lexists(dest)})
    for row in candidates:
        row["matching_folders"] = local_counts[folder_key(counts, row["artist"], row["album"])]
    return {"candidates": candidates, "duplicate_combinations": sum(n > 1 for n in counts.values()),
            "root": str(root), "archive": str(archive)}


def paths(config):
    root_value = config.get("host_root")
    if not root_value or not Path(root_value).is_absolute():
        raise ValueError("Set an absolute Host Root in Settings")
    root = Path(root_value).resolve()
    if not root.is_dir() or root == Path(root.anchor):
        raise ValueError("Host Root must be an existing music directory")
    archive = Path(config.get("duplicate_archive") or root.with_name(root.name + ".archive"))
    if not archive.is_absolute():
        raise ValueError("Archive path must be absolute")
    archive = archive.resolve()
    if archive == root or root in archive.parents or archive in root.parents:
        raise ValueError("Archive and music directories must be separate")
    return root, archive


def checked_paths(root, archive, relative):
    rel = Path(relative)
    if rel.is_absolute() or len(rel.parts) != 2 or any(p in (".", "..") for p in rel.parts):
        raise ValueError("Expected an artist/album folder")
    src, dest = root / rel, archive / rel
    for path, base in ((src, root), (dest, archive)):
        if path.resolve() != path or base not in path.parents:
            raise ValueError("Symlinked or out-of-root folders cannot be processed")
    return src, dest


def refresh(config):
    _request(config, f"/library/sections/{_section(config)}/refresh")


def _wait_count(config, key, expected, seconds, log):
    deadline = time.monotonic() + seconds
    while True:
        count = album_counts(config)[key]
        if count == expected:
            return True, count
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False, count
        log(f"Waiting for Plex count {expected}; currently {count}")
        time.sleep(min(2, remaining))


def write_journal(journal, root, archive, relative):
    journal.parent.mkdir(parents=True, exist_ok=True)
    temp = journal.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as f:
        json.dump({"root": str(root), "archive": str(archive), "relative": relative}, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, journal)


def recover(config, journal):
    if not journal.exists():
        raise ValueError("No pending recovery record")
    data = json.loads(journal.read_text(encoding="utf-8"))
    root, archive = paths(config)
    if data["root"] != str(root) or data["archive"] != str(archive):
        raise ValueError("Configured paths differ from the recovery record")
    src, dest = checked_paths(root, archive, data["relative"])
    if dest.is_dir() and not os.path.lexists(src):
        os.rename(dest, src)
    elif not (src.is_dir() and not os.path.lexists(dest)):
        raise ValueError("Recovery needs manual review because folder locations conflict")
    journal.unlink()
    refresh(config)
    return data["relative"]


def fix_one(config, relative, journal, log=lambda message: None):
    if journal.exists():
        raise ValueError("A pending recovery record must be resolved first")
    root, archive = paths(config)
    src, dest = checked_paths(root, archive, relative)
    if not src.is_dir() or os.path.lexists(dest):
        raise ValueError("Source missing or archive destination already exists")
    if str(src.relative_to(root)) in ignored_folders(config):
        return "skipped", "Folder is on the ignore list"
    counts = album_counts(config)
    key = folder_key(counts, src.parent.name, album_title(src.name))
    count = counts[key]
    if count < 2:
        return "skipped", f"Only {count} Plex entries remain"
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Recheck after creating the archive parent.
    checked_paths(root, archive, relative)
    write_journal(journal, root, archive, relative)
    moved = False
    try:
        os.rename(src, dest)
        moved = True
        log(f"Archived {relative}")
        refresh(config)
        gone, count = _wait_count(config, key, 0, 30, log)
    finally:
        # Always restore before returning, including on Plex errors.
        if moved:
            if os.path.lexists(src):
                raise RuntimeError(f"Restore blocked by existing source. Recovery record: {journal}")
            os.rename(dest, src)
            log(f"Restored {relative}")
        if src.is_dir() and not os.path.lexists(dest):
            journal.unlink(missing_ok=True)
        else:
            raise RuntimeError(f"Folder needs recovery. Recovery record: {journal}")
        if moved:
            refresh(config)
    if not gone:
        return "skipped", f"Removal not verified within 30 seconds (count {count}); folder restored"
    restored, count = _wait_count(config, key, 1, 120, log)
    if restored:
        return "success", "Plex reports one entry after restoration"
    return "failed", f"Expected one Plex entry after restoration, found {count}"
