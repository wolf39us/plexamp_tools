"""Playlist sorting, quality review, bitrate audit, and M3U export for Plex."""
import random
import re
from pathlib import Path

def server(config):
    try:
        from plexapi.server import PlexServer
    except ImportError as error:
        raise RuntimeError("Playlist Organizer needs the plexapi package. Install the updated requirements.txt and restart.") from error
    if not config.get("url") or not config.get("token"):
        raise ValueError("Configure the Plex URL and token in Settings first")
    return PlexServer(config["url"].rstrip("/"), config["token"])


def playlists(config):
    result = []
    for item in server(config).playlists():
        if getattr(item, "smart", False) or getattr(item, "radio", False):
            continue
        result.append({"id": str(item.ratingKey), "title": item.title,
                       "type": item.playlistType, "count": len(item.items())})
    return sorted(result, key=lambda row: row["title"].casefold())


def _playlist(config, playlist_id):
    if not str(playlist_id).isdigit():
        raise ValueError("Invalid playlist ID")
    plex = server(config)
    playlist = plex.fetchItem(int(playlist_id))
    if not hasattr(playlist, "items") or not hasattr(playlist, "moveItem") or getattr(playlist, "smart", False):
        raise ValueError("Select a regular Plex playlist")
    return plex, playlist


def _item(item):
    media = (getattr(item, "media", None) or [None])[0]
    return {"id": str(getattr(item, "ratingKey", "")), "title": getattr(item, "title", "Untitled"),
            "artist": getattr(item, "originalTitle", None) or getattr(item, "grandparentTitle", ""),
            "album": getattr(item, "parentTitle", ""),
            "codec": getattr(media, "audioCodec", "") if media else "",
            "bitrate": getattr(media, "bitrate", None) if media else None,
            "duration": getattr(item, "duration", 0) or 0,
            "path": next((part.file for part in getattr(media, "parts", []) if getattr(part, "file", None)), "") if media else ""}


def bitrate_audit(config, playlist_id=None):
    plex = server(config)
    tracks = []
    if playlist_id:
        _, selected = _playlist(config, playlist_id)
        if getattr(selected, "playlistType", "") != "audio":
            raise ValueError("Select an audio playlist for bitrate review")
        items_by_source = [selected.items()]
    else:
        items_by_source = [section.search(libtype="track") for section in plex.library.sections()
                           if getattr(section, "type", "") in ("artist", "music")]
    for items in items_by_source:
        for item in items:
            if getattr(item, "type", "") != "track":
                continue
            row = _item(item)
            if row["codec"].lower() == "mp3" and row["bitrate"] and row["bitrate"] < 320 or row["codec"].lower() == "aac" and row["bitrate"] and row["bitrate"] < 256:
                tracks.append(row)
    return {"count": len(tracks), "tracks": tracks}


def upgrade_preview(config, playlist_id):
    plex, playlist = _playlist(config, playlist_id)
    if getattr(playlist, "playlistType", "") != "audio":
        raise ValueError("Quality upgrades are available for audio playlists")
    replacements = []
    for item in playlist.items():
        source = _item(item)
        codec = source["codec"].lower()
        bitrate = source["bitrate"] or 0
        low = (codec == "mp3" and bitrate < 320) or (codec in ("aac", "m4a") and bitrate < 256)
        if not low:
            continue
        artist = source["artist"]
        search = plex.library.search(title=re.sub(r"[^\w\s]", "", source["title"]),
                                     artist=re.sub(r"[^\w\s]", "", artist), libtype="track")
        candidates = []
        for candidate in search:
            row = _item(candidate)
            if (candidate.ratingKey != item.ratingKey and row["bitrate"] and row["bitrate"] > bitrate
                    and artist and artist.casefold() in row["artist"].casefold()):
                candidates.append((candidate, row))
        candidates.sort(key=lambda pair: pair[1]["bitrate"] or 0, reverse=True)
        if candidates:
            replacement, best = candidates[0]
            replacements.append({"source_id": str(item.ratingKey), "replacement_id": str(replacement.ratingKey),
                                 "source": source, "replacement": best})
    return {"playlist_id": str(playlist.ratingKey), "title": playlist.title,
            "replacements": replacements, "count": len(replacements)}


def upgrade_apply(config, playlist_id, expected):
    _, playlist = _playlist(config, playlist_id)
    current = {str(item.ratingKey): item for item in playlist.items()}
    if not isinstance(expected, list) or any(str(row.get("source_id")) not in current for row in expected):
        raise ValueError("Playlist contents changed after preview. Preview upgrades again.")
    replacements = []
    sources = []
    for row in expected:
        source = current[str(row["source_id"])]
        if (_item(source)["bitrate"] or 0) != (row.get("source", {}).get("bitrate") or 0):
            raise ValueError("A source track changed after preview. Preview upgrades again.")
        replacement = server(config).fetchItem(int(row["replacement_id"]))
        check = _item(replacement)
        if (check["bitrate"] or 0) <= (_item(source)["bitrate"] or 0):
            raise ValueError("A replacement is no longer higher quality. Preview again.")
        sources.append(source)
        replacements.append(replacement)
    if sources:
        playlist.removeItems(sources)
        playlist.addItems(replacements)
    return {"title": playlist.title, "count": len(sources)}


def sort_preview(config, playlist_id, key, reverse=False, secondary=""):
    allowed = {"title", "titleSort", "originalTitle", "grandparentTitle", "parentTitle", "year", "originallyAvailableAt", "shuffle"}
    if key not in allowed or secondary not in allowed | {""}:
        raise ValueError("Unsupported sort field")
    _, playlist = _playlist(config, playlist_id)
    original = playlist.items()
    if key == "shuffle":
        ordered = list(original)
        random.SystemRandom().shuffle(ordered)
    else:
        def value(item, field):
            return str(getattr(item, field, None) or "").casefold()
        ordered = sorted(original, key=lambda item: value(item, secondary)) if secondary else list(original)
        ordered = sorted(ordered, key=lambda item: value(item, key), reverse=bool(reverse))
    return {"playlist_id": str(playlist.ratingKey), "title": playlist.title,
            "before": [_item(item) for item in original], "after": [_item(item) for item in ordered],
            "order": [str(getattr(item, "playlistItemID", None) or item.ratingKey) for item in ordered]}


def sort_apply(config, playlist_id, expected_order):
    _, playlist = _playlist(config, playlist_id)
    current = playlist.items()
    current_order = [str(getattr(item, "playlistItemID", None) or item.ratingKey) for item in current]
    if not isinstance(expected_order, list) or sorted(current_order) != sorted(str(v) for v in expected_order):
        raise ValueError("Playlist contents changed after preview. Preview the sort again.")
    by_id = {str(getattr(item, "playlistItemID", None) or item.ratingKey): item for item in current}
    ordered = [by_id[str(key)] for key in expected_order]
    previous = None
    for item in ordered:
        playlist.moveItem(item, after=previous)
        previous = item
    return {"title": playlist.title, "count": len(ordered)}


def export_m3u(config, playlist_id):
    _, playlist = _playlist(config, playlist_id)
    lines = ["#EXTM3U"]
    skipped = 0
    for item in playlist.items():
        paths = [part.file for media in getattr(item, "media", []) for part in getattr(media, "parts", []) if getattr(part, "file", None)]
        if not paths:
            skipped += 1
            continue
        artist = getattr(item, "originalTitle", None) or getattr(item, "grandparentTitle", None)
        title = f"{artist} - {item.title}" if artist else item.title
        lines.append(f"#EXTINF:{int((getattr(item, 'duration', 0) or 0) / 1000)},{title}")
        lines.extend(paths)
    return {"filename": re.sub(r"[^\w. -]", "_", playlist.title).strip() + ".m3u",
            "content": "\n".join(lines) + "\n", "skipped": skipped, "count": len(lines) // 2}
