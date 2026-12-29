
#!/usr/bin/env python3

import argparse
import csv
import re
import json
import subprocess
from pathlib import Path

try:
    from mutagen import File as MutagenFile
except ImportError:
    MutagenFile = None


# Expected filename format: 01 - Song Title.flac
FILENAME_PATTERN = re.compile(r"^\s*(\d+)\s+-\s+")

# Supports track tags such as 7 or 7/12
TRACK_PATTERN = re.compile(r"^\s*(\d+)")


# Only scan these audio formats.
SUPPORTED_EXTENSIONS = {".flac", ".mp3"}


def get_track_number_mutagen(path):
    """Read embedded track number using mutagen if available."""
    if MutagenFile is None:
        return None
    try:
        audio = MutagenFile(path, easy=True)
        if audio is None or audio.tags is None:
            return None
        value = audio.get("tracknumber")
        if not value:
            return None
        if isinstance(value, (list, tuple)):
            value = value[0] if value else None
        if value is None:
            return None
        match = TRACK_PATTERN.match(str(value))
        return int(match.group(1)) if match else None
    except Exception:
        return None


def get_track_number_native(path):
    """Read track number using metaflac (for FLAC) or ffprobe as fallback."""
    ext = path.suffix.lower()
    if ext == ".flac":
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


def get_track_number(path):
    """Read the embedded track number from an audio file."""
    if MutagenFile is not None:
        val = get_track_number_mutagen(path)
        if val is not None:
            return val
    return get_track_number_native(path)


def check_file(path):
    """Compare the filename track number with the embedded tag."""

    filename_match = FILENAME_PATTERN.match(path.name)

    if not filename_match:
        return {
            "file": str(path),
            "filename_track": "",
            "tag_track": "",
            "status": "UNRECOGNIZED FILENAME",
        }

    filename_track = int(filename_match.group(1))

    try:
        tag_track = get_track_number(path)
    except Exception as exc:
        return {
            "file": str(path),
            "filename_track": filename_track,
            "tag_track": "",
            "status": f"READ ERROR: {exc}",
        }

    if tag_track is None:
        status = "MISSING TRACK TAG"
    elif filename_track != tag_track:
        status = "MISMATCH"
    else:
        status = "OK"

    return {
        "file": str(path),
        "filename_track": filename_track,
        "tag_track": "" if tag_track is None else tag_track,
        "status": status,
    }


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Compare filename track numbers with embedded "
            "audio tags in FLAC and MP3 files."
        )
    )

    parser.add_argument(
        "directory",
        help="Root directory of the music library to scan",
    )

    parser.add_argument(
        "--all",
        action="store_true",
        help="Include matching files in the CSV report",
    )

    parser.add_argument(
        "--output",
        default="track_number_report.csv",
        help="CSV report path (default: track_number_report.csv)",
    )

    args = parser.parse_args()

    root = Path(args.directory)

    if not root.is_dir():
        parser.error(f"Not a directory: {root}")

    results = []
    scanned = 0
    issue_count = 0

    for path in root.rglob("*"):
        if not path.is_file():
            continue

        # Skip LRC files and all non-FLAC/MP3 files.
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue

        scanned += 1
        result = check_file(path)

        if result["status"] != "OK":
            issue_count += 1

            print(
                f'{result["status"]}: {path} '
                f'(filename={result["filename_track"]}, '
                f'tag={result["tag_track"]})'
            )

        if args.all or result["status"] != "OK":
            results.append(result)

    output = Path(args.output)

    with output.open(
        "w",
        newline="",
        encoding="utf-8-sig",
    ) as csvfile:
        fields = [
            "file",
            "filename_track",
            "tag_track",
            "status",
        ]

        writer = csv.DictWriter(
            csvfile,
            fieldnames=fields,
        )

        writer.writeheader()
        writer.writerows(results)

    print()
    print(f"Audio files scanned: {scanned}")
    print(f"Files with issues: {issue_count}")
    print(f"CSV report: {output.resolve()}")


if __name__ == "__main__":
    main()
