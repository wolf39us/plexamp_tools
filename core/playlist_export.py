"""Read-only snapshots of Plex audio playlists, including smart playlists."""
import csv
import io
import json
import re
import zipfile
from pathlib import PurePosixPath

from core.playlist_moods import _id, _pages

FORMATS = {
    "m3u": "audio/x-mpegurl",
    "m3u8": "application/vnd.apple.mpegurl",
    "csv": "text/csv; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
    "json": "application/json; charset=utf-8",
}


def playlists(config):
    if not config.get("url") or not config.get("token"):
        raise ValueError("Configure Plex in Settings first.")
    results = []
    for item in _pages(config, "/playlists", {"playlistType": "audio"}):
        if item.get("playlistType") != "audio" or item.get("radio", False) in (True, "1", "true"):
            continue
        results.append({"id": _id(item["ratingKey"]), "title": item.get("title") or "Untitled",
                        "count": item.get("leafCount"), "smart": item.get("smart") in (True, "1", "true")})
    return sorted(results, key=lambda row: row["title"].casefold())


def _line(value):
    return " ".join(str(value or "").splitlines()).strip()


def _cell(value):
    # Spreadsheet apps may interpret text starting with an operator as a formula.
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _path(item, config, mode):
    path = next((part["file"] for media in item.get("Media") or []
                 for part in media.get("Part") or [] if part.get("file")), "")
    if not path or any(c in path for c in "\r\n\x00") or "://" in path:
        return ""
    if mode == "plex":
        return path
    root = config.get("plex_root")
    if not root:
        return ""
    try:
        relative = PurePosixPath(path.replace("\\", "/")).relative_to(root.replace("\\", "/"))
    except ValueError:
        return ""
    if ".." in relative.parts or not relative.parts:
        return ""
    if mode == "relative":
        return "./" + str(relative)
    return str(PurePosixPath(config["host_root"]) / relative)


def _render(config, playlist, fmt, mode):
    output = io.StringIO(newline="")
    playable = fmt in ("m3u", "m3u8")
    if playable:
        output.write("#EXTM3U\n")
    fields = ["position", "artist", "title", "album", "duration_seconds", "plex_id"]
    if mode != "none":
        fields.append("path")
    if fmt == "csv":
        output.write("\ufeff")
        writer = csv.writer(output)
        writer.writerow(fields)
    rows = []
    count = skipped = 0
    for number, item in enumerate(_pages(config, f"/playlists/{playlist['id']}/items"), 1):
        if item.get("type") != "track":
            skipped += 1
            continue
        artist = _line(item.get("originalTitle") or item.get("grandparentTitle"))
        title = _line(item.get("title")) or "Untitled"
        label = f"{artist} - {title}" if artist else title
        seconds = int(item["duration"]) // 1000 if item.get("duration") is not None else None
        row = {"position": number, "artist": artist, "title": title, "album": _line(item.get("parentTitle")),
               "duration_seconds": seconds, "plex_id": str(item.get("ratingKey") or "")}
        if mode != "none":
            row["path"] = _path(item, config, mode)
        if playable:
            if not row["path"] or row["path"].startswith("#"):
                skipped += 1
                continue
            output.write(f"#EXTINF:{seconds if seconds is not None else -1},{label}\n{row['path']}\n")
        elif fmt == "csv":
            writer.writerow(_cell(row[key]) for key in fields)
        elif fmt == "txt":
            output.write(label + "\n")
        else:
            rows.append(row)
        count += 1
    if fmt == "json":
        json.dump({"playlist": playlist["title"], "tracks": rows}, output, ensure_ascii=False, indent=2)
    return output.getvalue().encode("utf-8"), count, skipped


def _filename(title, fmt, used):
    stem = re.sub(r'[^\w .()-]', '_', title).strip(' .')[:60] or 'Playlist'
    if re.fullmatch(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])', stem, re.I):
        stem = '_' + stem
    name = f"{stem}.{fmt}"
    n = 2
    while name.casefold() in used:
        name = f"{stem} ({n}).{fmt}"
        n += 1
    used.add(name.casefold())
    return name


def export(config, body):
    fmt = body.get("format")
    ids = body.get("playlist_ids")
    if not isinstance(fmt, str) or fmt not in FORMATS or not isinstance(ids, list) or not ids:
        raise ValueError("Select playlists and an export format.")
    selected = list(dict.fromkeys(_id(key) for key in ids))
    playable = fmt in ("m3u", "m3u8")
    mode = body.get("paths", "plex" if playable else "none")
    if mode not in ("plex", "relative", "host", "none") or (playable and mode == "none"):
        raise ValueError("Choose a valid path format.")
    if fmt == "txt":
        mode = "none"
    catalog = {p["id"]: p for p in playlists(config)}
    if not all(key in catalog for key in selected):
        raise ValueError("An audio playlist is unavailable. Refresh the list and try again.")
    used = set()
    multiple = len(selected) > 1
    archive = io.BytesIO()
    total = skipped = 0

    def build(key):
        playlist = catalog[key]
        name = _filename(playlist["title"], fmt, used)
        return name, _render(config, playlist, fmt, mode)

    if multiple:
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            for key in selected:
                name, (data, count, missed) = build(key)
                bundle.writestr(name, data)
                total += count
                skipped += missed
        filename, mime, payload = "Plex playlists.zip", "application/zip", archive.getvalue()
    else:
        filename, (payload, total, skipped) = build(selected[0])
        mime = FORMATS[fmt]
    if not total and skipped:
        raise ValueError("No usable track paths. Check your Plex root mapping or export a track list as CSV or TXT.")
    return filename, mime, payload, total, skipped
