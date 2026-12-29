"""Read regular Plex audio playlists and edit track moods in Plex metadata."""
import json
import re
import urllib.parse
import urllib.request


def _request(config, path, params=None, method="GET"):
    url = config["url"].rstrip("/") + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, method=method, headers={
        "Accept": "application/json", "X-Plex-Token": config["token"],
    })
    with urllib.request.urlopen(req, timeout=30) as response:
        data = response.read()
    return json.loads(data) if data and method == "GET" else {}


def _container(data):
    return data.get("MediaContainer", {})


def _id(value):
    value = str(value)
    if not re.fullmatch(r"[0-9]+", value):
        raise ValueError("Invalid Plex ID")
    return value


def _regular_audio(item):
    false_values = (False, 0, "0", "false")
    return (item.get("playlistType") == "audio"
            and item.get("smart") in false_values
            and item.get("radio", False) in false_values)


def _pages(config, path, params=None):
    start = 0
    while True:
        query = dict(params or {})
        query.update({"X-Plex-Container-Start": start, "X-Plex-Container-Size": 200})
        container = _container(_request(config, path, query))
        items = container.get("Metadata", [])
        yield from items
        start += len(items)
        total = container.get("totalSize")
        if not items or (total is not None and start >= int(total)):
            break
        if total is None and len(items) < 200:
            break


def list_playlists(config):
    return [{"id": str(p["ratingKey"]), "title": p.get("title", "Untitled"),
             "count": p.get("leafCount", 0)}
            for p in _pages(config, "/playlists", {"playlistType": "audio"})
            if _regular_audio(p) and p.get("ratingKey")]


def playlist_tracks(config, playlist_id):
    playlist_id = _id(playlist_id)
    meta = _container(_request(config, f"/playlists/{playlist_id}")).get("Metadata", [])
    if not meta or not _regular_audio(meta[0]):
        raise ValueError("Select a non-smart audio playlist")
    tracks = {}
    for item in _pages(config, f"/playlists/{playlist_id}/items"):
        if item.get("type") != "track" or item.get("sourceURI") or not item.get("ratingKey"):
            continue
        key = _id(item["ratingKey"])
        tracks.setdefault(key, {"id": key, "title": item.get("title", "Untitled"),
                               "artist": item.get("grandparentTitle", ""),
                               "album": item.get("parentTitle", "")})
    return list(tracks.values())


def read_track(config, key):
    key = _id(key)
    container = _container(_request(config, f"/library/metadata/{key}"))
    items = container.get("Metadata", [])
    if not items or items[0].get("type") != "track" or str(items[0].get("ratingKey")) != key:
        raise ValueError("Plex item is not a local track")
    item = items[0]
    section = item.get("librarySectionID") or container.get("librarySectionID")
    return item, _id(section)


def clean_moods(values):
    if not isinstance(values, list) or not values or len(values) > 30:
        raise ValueError("Enter between 1 and 30 moods")
    result = []
    seen = set()
    for value in values:
        if not isinstance(value, str):
            raise ValueError("Mood must be text")
        value = value.strip()
        if not value or len(value) > 100 or any(ord(c) < 32 for c in value):
            raise ValueError("Each mood must contain 1–100 printable characters")
        if value.casefold() not in seen:
            result.append(value)
            seen.add(value.casefold())
    return result


def track_moods(item):
    return [m["tag"] for m in item.get("Mood", []) if m.get("tag")]


def set_track_moods(config, key, section, moods):
    params = {"type": 10, "id": _id(key), "mood.locked": 1}
    params.update({f"mood[{i}].tag.tag": mood for i, mood in enumerate(moods)})
    _request(config, f"/library/sections/{_id(section)}/all", params, method="PUT")
