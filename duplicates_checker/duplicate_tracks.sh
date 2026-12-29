
#!/usr/bin/env bash
set -Eeuo pipefail

# ============================================================
# MUSIC DUPLICATE FINDER / CLEANER
# ============================================================
#
# Usage:
#   ./duplicate_tracks.sh
#   ./duplicate_tracks.sh --override
#
# Features:
#   - Recursive scan across ALL music folders
#   - Live scan progress and current filename
#   - SQLite metadata cache (incremental scanning)
#   - Reuses metadata when file size + mtime are unchanged
#   - Fuzzy Artist and Title matching
#   - Ignores feat / ft / featuring suffixes
#   - Duration tolerance: 10 seconds
#   - FLAC size tolerance: 5 MiB
#   - Interactive numbered deletion menu
#   - Remembers KEEP decisions
#   - --override revisits remembered groups
#   - Protects the final remaining copy
#
# Database:
#   ./duplicate_decisions.sqlite3
#
# ============================================================

exec python3 -u - "$@" <<'PY'

import os
import sys
import re
import json
import hashlib
import sqlite3
import subprocess
import argparse
import unicodedata
import shutil
from pathlib import Path
from difflib import SequenceMatcher
from collections import defaultdict
from datetime import datetime

# ============================================================
# INTERACTIVE TERMINAL INPUT
# ============================================================

def input_from_terminal(prompt):
    try:
        with open("/dev/tty", "w", buffering=1) as terminal_out:
            terminal_out.write(prompt)
            terminal_out.flush()

        with open("/dev/tty", "r") as terminal_in:
            return terminal_in.readline().strip()

    except OSError as exc:
        raise RuntimeError(
            "Cannot access interactive terminal (/dev/tty). "
            "Run this script directly from a terminal."
        ) from exc

# ============================================================
# CONFIGURATION
# ============================================================

MUSIC_ROOT = Path("/mnt/data/media/music")

ARTIST_THRESHOLD = 0.78
TITLE_THRESHOLD = 0.90

DURATION_TOLERANCE = 10.0
FLAC_SIZE_TOLERANCE = 5 * 1024 * 1024

AUDIO_EXTENSIONS = {
    ".flac", ".mp3", ".m4a", ".aac",
    ".ogg", ".opus", ".wav",
}

# Both cache and decisions live in launch directory
DB_PATH = Path.cwd() / "duplicate_decisions.sqlite3"

# Show a progress update every N files
PROGRESS_INTERVAL = 1

# ============================================================
# ARGUMENTS
# ============================================================

parser = argparse.ArgumentParser(
    description="Interactive music duplicate finder"
)

parser.add_argument(
    "--override",
    "-f",
    action="store_true",
    help="Revisit previously remembered groups"
)

args = parser.parse_args()

if not MUSIC_ROOT.is_dir():
    sys.exit(f"ERROR: Directory not found: {MUSIC_ROOT}")

if not shutil.which("ffprobe"):
    sys.exit("ERROR: ffprobe not found. Install FFmpeg first.")

# ============================================================
# DATABASE
# ============================================================

db = sqlite3.connect(DB_PATH)

db.execute("""
CREATE TABLE IF NOT EXISTS group_decisions (
    group_key TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    answer TEXT NOT NULL,
    decided_at TEXT DEFAULT CURRENT_TIMESTAMP
)
""")

db.execute("""
CREATE TABLE IF NOT EXISTS scan_cache (
    path TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    metadata TEXT,
    scanned_at TEXT DEFAULT CURRENT_TIMESTAMP
)
""")

db.commit()

# ============================================================
# NORMALIZATION
# ============================================================

def normalize(value):

    value = unicodedata.normalize("NFKD", value)

    value = "".join(
        c for c in value
        if not unicodedata.combining(c)
    )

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


# ============================================================
# SIMILARITY
# ============================================================

def similarity(a, b):

    if not a or not b:
        return 0.0

    if a == b:
        return 1.0

    return SequenceMatcher(None, a, b).ratio()


# ============================================================
# READ AUDIO METADATA
# ============================================================

def read_metadata(filepath):

    try:

        result = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-show_entries",
                "format=duration:format_tags:"
                "stream=codec_type,duration:stream_tags",
                "-of", "json",
                str(filepath)
            ],
            capture_output=True,
            text=True,
            timeout=30
        )

        if result.returncode != 0:
            return None

        data = json.loads(result.stdout)

        tags = {}

        format_data = data.get("format", {})

        for key, value in format_data.get("tags", {}).items():
            tags[key.lower()] = value

        audio_streams = [
            s for s in data.get("streams", [])
            if s.get("codec_type") == "audio"
        ]

        for stream in audio_streams:
            for key, value in stream.get("tags", {}).items():
                tags[key.lower()] = value

        artist = (
            tags.get("artist")
            or tags.get("album_artist")
            or tags.get("albumartist")
            or ""
        )

        title = tags.get("title", "")

        if normalize_artist(str(artist)) in (
            "various artists", "various"
        ):
            artist = ""

        duration = None

        raw_duration = format_data.get("duration")

        if raw_duration is not None:
            duration = float(raw_duration)

        if duration is None and audio_streams:
            raw_duration = audio_streams[0].get("duration")

            if raw_duration is not None:
                duration = float(raw_duration)

        if not artist or not title or duration is None:
            return None

        stat = filepath.stat()

        return {
            "artist": str(artist),
            "title": str(title),
            "artist_norm": normalize_artist(str(artist)),
            "title_norm": normalize_title(str(title)),
            "duration": duration,
            "size": stat.st_size,
            "extension": filepath.suffix.lower(),
            "path": str(filepath),
        }

    except Exception as exc:

        print(f"\nWARNING: Could not read {filepath}: {exc}")
        return None


# ============================================================
# COLLECT FILE LIST
# ============================================================

print()
print(f"Music directory: {MUSIC_ROOT}")
print(f"Database:        {DB_PATH}")
print(f"Override mode:   {args.override}")
print()

print("Discovering audio files...", flush=True)

audio_files = []

for root, dirs, files in os.walk(MUSIC_ROOT):

    dirs.sort()
    files.sort()

    for filename in files:

        filepath = Path(root) / filename

        if filepath.suffix.lower() in AUDIO_EXTENSIONS:
            audio_files.append(filepath)

total = len(audio_files)

print(f"Found {total:,} audio files.")
print()

# ============================================================
# INCREMENTAL METADATA SCANNING
# ============================================================

tracks = []

scanned = 0
cached = 0
failed = 0

seen_paths = set()

print("Scanning music files...", flush=True)
print()

for filepath in audio_files:

    scanned += 1

    path_string = str(filepath)
    seen_paths.add(path_string)

    try:
        stat = filepath.stat()
    except OSError as exc:
        print(f"\nWARNING: Cannot stat {filepath}: {exc}")
        failed += 1
        continue

    cached_row = db.execute(
        """
        SELECT size, mtime_ns, metadata
        FROM scan_cache
        WHERE path = ?
        """,
        (path_string,)
    ).fetchone()

    metadata = None

    if (
        cached_row
        and cached_row[0] == stat.st_size
        and cached_row[1] == stat.st_mtime_ns
    ):

        cached += 1

        if cached_row[2]:
            try:
                metadata = json.loads(cached_row[2])
            except Exception:
                metadata = None

    else:

        # Show the file currently being scanned
        print(
            f"[{scanned:,}/{total:,}] SCANNING: {filepath}",
            flush=True
        )

        metadata = read_metadata(filepath)

        serialized = (
            json.dumps(metadata)
            if metadata else None
        )

        db.execute(
            """
            INSERT INTO scan_cache
                (path, size, mtime_ns, metadata)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(path) DO UPDATE SET
                size = excluded.size,
                mtime_ns = excluded.mtime_ns,
                metadata = excluded.metadata,
                scanned_at = CURRENT_TIMESTAMP
            """,
            (
                path_string,
                stat.st_size,
                stat.st_mtime_ns,
                serialized
            )
        )

        db.commit()

    if metadata:

        tracks.append(metadata)

    else:

        failed += 1

        print(
            f"[{scanned:,}/{total:,}] SKIPPED: {filepath}",
            flush=True
        )

    if scanned % PROGRESS_INTERVAL == 0:

        print(
            f"\rProgress: {scanned:,}/{total:,} | "
            f"Cached: {cached:,} | "
            f"New/changed: {scanned - cached:,} | "
            f"Usable: {len(tracks):,} | "
            f"Skipped: {failed:,}",
            end="",
            flush=True
        )

print()
print()

# Remove entries for files that no longer exist
print("Cleaning stale cache entries...", flush=True)

cursor = db.execute(
    "SELECT path FROM scan_cache"
)

cached_paths = [
    row[0] for row in cursor.fetchall()
]

stale_paths = [
    path for path in cached_paths
    if path not in seen_paths
]

if stale_paths:

    db.executemany(
        "DELETE FROM scan_cache WHERE path = ?",
        [(path,) for path in stale_paths]
    )

    db.commit()

print(f"Removed {len(stale_paths):,} stale cache entries.")
print()

print(f"Total audio files:       {total:,}")
print(f"Cached metadata reused:  {cached:,}")
print(f"New/changed files:       {scanned - cached:,}")
print(f"Usable metadata:         {len(tracks):,}")
print(f"Skipped files:           {failed:,}")
print()

# ============================================================
# MATCHING
# ============================================================

print("Finding probable duplicates...", flush=True)
print()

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


def compare_tracks(a, b):

    if abs(a["duration"] - b["duration"]) > DURATION_TOLERANCE:
        return False

    if similarity(
        a["artist_norm"],
        b["artist_norm"]
    ) < ARTIST_THRESHOLD:
        return False

    if similarity(
        a["title_norm"],
        b["title_norm"]
    ) < TITLE_THRESHOLD:
        return False

    if (
        a["extension"] == ".flac"
        and b["extension"] == ".flac"
    ):

        if abs(a["size"] - b["size"]) > FLAC_SIZE_TOLERANCE:
            return False

    return True


comparisons = 0
matches = 0

for i, a in enumerate(tracks):

    j = i + 1

    while j < len(tracks):

        b = tracks[j]

        if b["duration"] - a["duration"] > DURATION_TOLERANCE:
            break

        comparisons += 1

        if compare_tracks(a, b):
            union(i, j)
            matches += 1

        j += 1

    if i % 250 == 0:

        print(
            f"\rComparing tracks: {i:,}/{len(tracks):,} | "
            f"Candidate comparisons: {comparisons:,} | "
            f"Matches: {matches:,}",
            end="",
            flush=True
        )

print()
print()

# ============================================================
# BUILD DUPLICATE GROUPS
# ============================================================

components = defaultdict(list)

for i, track in enumerate(tracks):
    components[find_root(i)].append(track)


duplicate_groups = [
    group
    for group in components.values()
    if len(group) > 1
]

duplicate_groups.sort(
    key=lambda group: (
        group[0]["artist_norm"],
        group[0]["title_norm"]
    )
)

print(f"Found {len(duplicate_groups):,} possible duplicate groups.")
print()

# ============================================================
# GROUP FINGERPRINTS
# ============================================================

def group_identity(group):

    paths = sorted(
        track["path"] for track in group
    )

    return hashlib.sha256(
        "\n".join(paths).encode()
    ).hexdigest()


def group_fingerprint(group):

    data = []

    for track in sorted(group, key=lambda t: t["path"]):

        stat = Path(track["path"]).stat()

        data.append({
            "path": track["path"],
            "size": stat.st_size,
            "mtime": stat.st_mtime_ns,
            "artist": track["artist"],
            "title": track["title"],
            "duration": track["duration"],
        })

    return hashlib.sha256(
        json.dumps(data, sort_keys=True).encode()
    ).hexdigest()


# ============================================================
# DISPLAY
# ============================================================

def format_duration(seconds):

    minutes = int(seconds // 60)
    remaining = seconds % 60

    return f"{minutes}:{remaining:05.2f}"


def display_group(group):

    print()
    print("=" * 75)
    print("POSSIBLE DUPLICATES")
    print("=" * 75)

    print(f"Artist: {group[0]['artist']}")
    print(f"Title:  {group[0]['title']}")

    print("-" * 75)

    for i, track in enumerate(group, 1):

        filepath = Path(track["path"])
        stat = filepath.stat()

        try:

            output = subprocess.run(
                ["stat", "-c", "%w", str(filepath)],
                capture_output=True,
                text=True,
                timeout=5
            )

            created = output.stdout.strip()

            if not created or created == "-":
                created = "N/A"

        except Exception:
            created = "N/A"

        modified = datetime.fromtimestamp(
            stat.st_mtime
        ).strftime("%Y-%m-%d %H:%M:%S")

        size_mb = track["size"] / (1024 * 1024)

        print()
        print(f"[{i}]")
        print(f"Artist:   {track['artist']}")
        print(f"Title:    {track['title']}")
        print(f"Duration: {format_duration(track['duration'])}")
        print(f"Size:     {size_mb:.2f} MiB")
        print(f"Created:  {created}")
        print(f"Modified: {modified}")
        print(f"File:     {track['path']}")

    print()
    print("-" * 75)


# ============================================================
# INTERACTIVE MENU
# ============================================================

DELETED = 0
KEPT = 0
SKIPPED = 0
REMEMBERED = 0
GROUP_COUNT = 0

for group in duplicate_groups:

    group_key = group_identity(group)
    fingerprint = group_fingerprint(group)

    if not args.override:

        result = db.execute(
            """
            SELECT answer
            FROM group_decisions
            WHERE group_key = ?
            AND fingerprint = ?
            """,
            (group_key, fingerprint)
        ).fetchone()

        if result and result[0] == "KEEP":

            print(
                f"REMEMBERED: Keeping {len(group)} files - "
                f"{group[0]['artist']} / {group[0]['title']}"
            )

            REMEMBERED += 1
            continue

    GROUP_COUNT += 1

    remaining = list(group)

    while len(remaining) > 1:

        display_group(remaining)

        print("OPTIONS")
        print("-" * 75)

        for i in range(len(remaining)):
            print(f"  {i + 1}) Delete file #{i + 1}")

        print()
        print("  K) Keep all remaining files (remember)")
        print("  S) Skip for now (ask again next time)")
        print("  Q) Quit")
        print()

        choice = input_from_terminal("Your choice: ").strip().lower()

        if choice in ("k", "keep"):

            current_key = group_identity(remaining)
            current_fingerprint = group_fingerprint(remaining)

            db.execute(
                """
                INSERT INTO group_decisions
                    (group_key, fingerprint, answer)
                VALUES (?, ?, 'KEEP')
                ON CONFLICT(group_key) DO UPDATE SET
                    fingerprint = excluded.fingerprint,
                    answer = 'KEEP',
                    decided_at = CURRENT_TIMESTAMP
                """,
                (current_key, current_fingerprint)
            )

            db.commit()

            print("REMEMBERED: Keeping remaining files.")

            KEPT += len(remaining)
            break

        elif choice in ("s", "skip"):

            print("SKIPPED: Will ask again next time.")
            SKIPPED += 1
            break

        elif choice in ("q", "quit"):

            print()
            print("Exiting.")

            db.close()
            sys.exit(0)

        elif choice.isdigit() and 1 <= int(choice) <= len(remaining):

            index = int(choice) - 1
            selected = remaining[index]

            print()
            print("SELECTED FOR DELETION:")
            print(selected["path"])
            print()

            confirm = input_from_terminal(
            "Are you absolutely sure? [y/N]: "
            ).strip().lower()

            if confirm not in ("y", "yes"):
                print("Deletion cancelled.")
                continue

            try:

                os.remove(selected["path"])

                print(f"DELETED: {selected['path']}")

                # Remove deleted file from metadata cache
                db.execute(
                    "DELETE FROM scan_cache WHERE path = ?",
                    (selected["path"],)
                )
                db.commit()

                remaining.pop(index)
                DELETED += 1

            except Exception as exc:
                print(f"ERROR deleting file: {exc}")

        else:
            print("Invalid selection.")

    if len(remaining) == 1:

        print()
        print("PROTECTED: Last remaining copy.")
        print(remaining[0]["path"])


# ============================================================
# SUMMARY
# ============================================================

print()
print("=" * 75)
print("SCAN COMPLETE")
print("=" * 75)

print(f"Duplicate groups reviewed: {GROUP_COUNT}")
print(f"Files deleted:             {DELETED}")
print(f"Files kept:                {KEPT}")
print(f"Groups skipped:            {SKIPPED}")
print(f"Remembered groups:         {REMEMBERED}")
print(f"Metadata cache entries:    {len(tracks)}")

print("=" * 75)

print()
print(f"Database: {DB_PATH}")
print()

db.close()

PY
