"""Preview and remove low-rated tracks from selected regular Plex audio playlists."""
from core import playlist_moods


def _settings(settings):
    if not isinstance(settings, dict):
        raise ValueError("Invalid playlist cleanup settings")
    try:
        if "max_stars" in settings:
            threshold = float(settings["max_stars"])
        else:
            # Older saved settings used Plex's 0–10 API value.
            threshold = float(settings.get("max_rating", 4.0)) / 2
    except (TypeError, ValueError):
        raise ValueError("Star threshold must be a number between 0 and 5")
    if not 0 <= threshold <= 5:
        raise ValueError("Star threshold must be between 0 and 5")
    ids = settings.get("enabled_playlist_ids", [])
    if not isinstance(ids, list):
        raise ValueError("Choose one or more playlists")
    return threshold, {playlist_moods._id(value) for value in ids}


def _rating(item):
    value = item.get("userRating")
    if value is None:
        return None
    try:
        return float(value) / 2
    except (TypeError, ValueError):
        return None


def preview(config, settings):
    threshold, enabled = _settings(settings)
    if not enabled:
        raise ValueError("Select at least one playlist")
    playlists = {item["id"]: item for item in playlist_moods.list_playlists(config)}
    result = []
    total_matches = 0
    total_unrated = 0
    for playlist_id in sorted(enabled, key=lambda value: (playlists.get(value, {}).get("title", "").casefold(), value)):
        playlist = playlists.get(playlist_id)
        if not playlist:
            result.append({"id": playlist_id, "title": "Missing playlist", "error": "Playlist was not found or is not a regular audio playlist", "matches": []})
            continue
        matches = []
        unrated = 0
        for item in playlist_moods._pages(config, f"/playlists/{playlist_id}/items"):
            if item.get("type") != "track" or item.get("sourceURI"):
                continue
            rating = _rating(item)
            if rating is None:
                unrated += 1
            elif rating <= threshold:
                item_id = item.get("playlistItemID")
                if item_id is None:
                    raise ValueError(f"Plex did not provide a playlist item ID for {item.get('title', 'a matching track')}")
                matches.append({
                    "playlist_item_id": str(item_id),
                    "id": str(item.get("ratingKey", "")),
                    "title": item.get("title", "Untitled"),
                    "artist": item.get("grandparentTitle", ""),
                    "album": item.get("parentTitle", ""),
                    "rating": rating,
                })
        total_matches += len(matches)
        total_unrated += unrated
        result.append({"id": playlist_id, "title": playlist["title"], "count": playlist["count"],
                       "unrated": unrated, "matches": matches})
    return {"threshold_stars": threshold, "playlists": result, "total_matches": total_matches,
            "total_unrated": total_unrated}


def remove_matches(config, settings, progress=None, expected=None):
    plan = preview(config, settings)
    actual = sorted((playlist["id"], item["playlist_item_id"])
                    for playlist in plan["playlists"] for item in playlist.get("matches", []))
    if expected is not None:
        requested = sorted((playlist_moods._id(item["playlist_id"]), str(item["playlist_item_id"]))
                           for item in expected)
        if actual != requested:
            raise ValueError("Playlist contents or ratings changed after preview. Preview again before removing tracks.")
    removed = 0
    errors = []
    eligible = [p for p in plan["playlists"] if p.get("matches")]
    total = sum(len(p["matches"]) for p in eligible)
    finished = 0
    for playlist in plan["playlists"]:
        if playlist.get("error") or not playlist.get("matches"):
            continue
        ids = [item["playlist_item_id"] for item in playlist["matches"]]
        for start in range(0, len(ids), 100):
            batch = ids[start:start + 100]
            try:
                if progress:
                    progress(f"Removing tracks from {playlist['title']}")
                playlist_moods._request(
                    config, f"/playlists/{playlist['id']}/items",
                    {"playlistItemID": ",".join(batch)}, method="DELETE")
                removed += len(batch)
                finished += len(batch)
                if progress:
                    progress(f"Removed {finished} of {total} tracks")
            except Exception as error:
                errors.append({"playlist": playlist["title"], "error": str(error), "count": len(batch)})
                finished += len(batch)
                if progress:
                    progress(f"Processed {finished} of {total} tracks")
    return {"removed": removed, "errors": errors, "threshold_stars": plan["threshold_stars"],
            "matched": plan["total_matches"], "unrated": plan["total_unrated"]}
