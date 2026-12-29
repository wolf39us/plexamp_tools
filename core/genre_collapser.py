"""Plex genre catalog and locally stored, case-insensitive collapse rules."""
import json
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from functools import lru_cache
from datetime import datetime, timezone
from pathlib import Path
from core.genre_normalization import simplify_targets


def _name(value):
    if not isinstance(value, str):
        raise ValueError("Genre names must be text")
    value = value.strip()
    if not value or len(value) > 200 or any(ord(c) < 32 for c in value):
        raise ValueError("Genre names must contain 1–200 printable characters")
    return value


def _key(value):
    return value.strip().casefold()


def _container(config, path, params=None):
    base = config.get("url", "").rstrip("/")
    if not base or not config.get("token"):
        raise ValueError("Configure the Plex URL and token in Settings first")
    url = base + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={
        "Accept": "application/json", "X-Plex-Token": config["token"],
    })
    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read()
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        root = ET.fromstring(raw)
        container = dict(root.attrib)
        container["Directory"] = [dict(node.attrib) for node in root.findall("Directory")]
        items = []
        for node in root:
            if node.tag in ("Artist", "Album", "Track"):
                item = dict(node.attrib)
                item["Genre"] = [dict(tag.attrib) for tag in node.findall("Genre")]
                item["Media"] = [{"Part": [dict(part.attrib) for part in media.findall("Part")]}
                                 for media in node.findall("Media")]
                items.append(item)
        container["Metadata"] = items
        data = {"MediaContainer": container}
    if not isinstance(data, dict) or not isinstance(data.get("MediaContainer"), dict):
        raise ValueError("Plex returned an unexpected response")
    return data["MediaContainer"]


def _pages(config, path, params, item_key):
    start = 0
    seen_pages = set()
    while True:
        query = dict(params)
        query.update({"X-Plex-Container-Start": start, "X-Plex-Container-Size": 500})
        container = _container(config, path, query)
        items = container.get(item_key, [])
        if item_key not in container and int(container.get("size", 0)):
            raise ValueError(f"Plex omitted {item_key} from a nonempty page")
        if not isinstance(items, list):
            raise ValueError("Plex returned an unexpected list")
        signature = tuple(str(item.get("ratingKey") or item.get("key") or item.get("title")) for item in items)
        if items and signature in seen_pages:
            raise ValueError("Plex repeated a page before pagination finished")
        seen_pages.add(signature)
        yield items, start, container.get("totalSize")
        start += len(items)
        total = container.get("totalSize")
        if not items and total is not None and start < int(total):
            raise ValueError("Plex returned an incomplete page before the reported total")
        if not items or (total is not None and start >= int(total)):
            break
        if total is None and len(items) < 500:
            break


def _genre_pages(config, section_id, media_type=None):
    params = {} if media_type is None else {"type": media_type}
    for items, _, _ in _pages(config, f"/library/sections/{section_id}/genre", params, "Directory"):
        for item in items:
            title = item.get("title") or item.get("tag")
            if title:
                yield _name(title)


def fetch_catalog(config, progress=None, track_pages=None):
    """Combine the genre filters with Genre tags on every returned music item."""
    sections = _container(config, "/library/sections").get("Directory", [])
    music = [s for s in sections if s.get("type") == "artist"]
    if not music:
        raise ValueError("No music libraries were returned by Plex")
    catalog = {}
    warnings = []

    def report(message):
        if progress:
            progress(message)

    def add(name, section_name):
        name = _name(name)
        entry = catalog.setdefault(name, {"name": name, "libraries": set()})
        entry["libraries"].add(section_name)

    for section in music:
        section_id = str(section.get("key", ""))
        if not re.fullmatch(r"[0-9]+", section_id):
            raise ValueError("Plex returned an invalid music library ID")
        section_name = section.get("title") or section_id
        report(f"Reading genre lists from {section_name}")
        for media_type in (None, 8, 9, 10):
            try:
                for name in _genre_pages(config, section_id, media_type):
                    add(name, section_name)
            except urllib.error.HTTPError as error:
                if media_type is not None and error.code in (400, 404, 405, 422):
                    error.close()
                    warnings.append(f"{section_name}: genre filter type {media_type} is unavailable.")
                    continue
                raise
        for media_type, label in ((8, "artists"), (9, "albums"), (10, "tracks")):
            report(f"Reading {label} from {section_name}")
            try:
                for items, start, total in _pages(config, f"/library/sections/{section_id}/all",
                                                  {"type": media_type}, "Metadata"):
                    if media_type == 10 and track_pages is not None:
                        track_pages.setdefault(section_id, []).append((items, start, total))
                    for item in items:
                        for genre in item.get("Genre", []):
                            name = genre.get("tag") or genre.get("title")
                            if name:
                                add(name, section_name)
                    count = start + len(items)
                    report(f"{section_name} · {label} · {count}" + (f" / {total}" if total is not None else ""))
            except urllib.error.HTTPError as error:
                if error.code in (400, 404, 405, 422):
                    error.close()
                    if media_type == 10 and track_pages is not None:
                        track_pages.pop(section_id, None)
                    warnings.append(f"{section_name}: {label} metadata query is unavailable.")
                else:
                    raise
    return {"genres": sorted(
        ({"name": item["name"], "libraries": sorted(item["libraries"])} for item in catalog.values()),
        key=lambda item: (_key(item["name"]), item["name"]),
    ), "warnings": warnings}


@contextmanager
def _connect(db_path):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        with conn:
            conn.execute("CREATE TABLE IF NOT EXISTS collapser_state (id INTEGER PRIMARY KEY CHECK(id = 1), catalog TEXT NOT NULL, synced_at TEXT, warnings TEXT NOT NULL)")
            conn.execute("CREATE TABLE IF NOT EXISTS collapse_rules (source_key TEXT PRIMARY KEY, source TEXT NOT NULL, target TEXT NOT NULL)")
            columns = {row[1] for row in conn.execute("PRAGMA table_info(collapse_rules)")}
            if "targets_json" not in columns:
                conn.execute("ALTER TABLE collapse_rules ADD COLUMN targets_json TEXT")
            conn.execute("CREATE TABLE IF NOT EXISTS collapser_settings (id INTEGER PRIMARY KEY CHECK(id = 1), max_outputs INTEGER NOT NULL)")
            conn.execute("INSERT OR IGNORE INTO collapser_settings (id, max_outputs) VALUES (1, 3)")
            settings_columns = {row[1] for row in conn.execute("PRAGMA table_info(collapser_settings)")}
            if "mapping_version" not in settings_columns:
                conn.execute("ALTER TABLE collapser_settings ADD COLUMN mapping_version INTEGER NOT NULL DEFAULT 1")
            version = conn.execute("SELECT mapping_version FROM collapser_settings WHERE id = 1").fetchone()[0]
            if version < 2:
                # Preserve the previous chained rules as final, ordered genre lists.
                old_rules = _rules(conn)
                old_mapping = _mapping(old_rules)
                for rule in old_rules:
                    targets = _legacy_expand(rule["source"], old_mapping)
                    conn.execute("UPDATE collapse_rules SET target = ?, targets_json = ? WHERE source_key = ?",
                                 (targets[0], json.dumps(targets), _key(rule["source"])))
                conn.execute("UPDATE collapser_settings SET mapping_version = 2 WHERE id = 1")
        with conn:
            yield conn
    finally:
        conn.close()


def _rules(conn):
    return [{"source": source, "targets": json.loads(targets) if targets else [target]}
            for source, target, targets in conn.execute(
                "SELECT source, target, targets_json FROM collapse_rules ORDER BY source_key")]


def _limit(conn):
    return conn.execute("SELECT max_outputs FROM collapser_settings WHERE id = 1").fetchone()[0]


def _mapping(rules):
    return {_key(rule["source"]): rule["targets"] for rule in rules}


def _legacy_expand(name, mapping, trail=()):
    """Resolve rules created before ordered primary and subgenre mappings."""
    key = _key(name)
    if key in trail or len(trail) >= 500:
        raise ValueError("Invalid legacy mapping chain")
    if key not in mapping:
        return [name]
    result = []
    seen = set()
    for target in mapping[key]:
        for value in _legacy_expand(target, mapping, trail + (key,)):
            if _key(value) not in seen:
                result.append(value)
                seen.add(_key(value))
    return result


def _validate(rules, limit):
    for rule in rules:
        if not rule["targets"] or len(rule["targets"]) > 10:
            raise ValueError(f"Mapping for {rule['source']} must contain between 1 and 10 genres")


@lru_cache(maxsize=1)
def _seed():
    return json.loads(Path(__file__).with_name("genre_mapping_seed.json").read_text(encoding="utf-8"))


def get_state(db_path):
    with _connect(db_path) as conn:
        row = conn.execute("SELECT catalog, synced_at, warnings FROM collapser_state WHERE id = 1").fetchone()
        genres = json.loads(row[0]) if row else []
        rules = _rules(conn)
        limit = _limit(conn)
        mapping = _mapping(rules)
        groups = {}
        for genre in genres:
            targets = mapping.get(_key(genre["name"]), [genre["name"]])
            primary, *secondary = targets
            group = groups.setdefault(_key(primary), {"primary": primary, "genres": [], "entries": []})
            group["genres"].append(genre["name"])
            group["entries"].append({"source": genre["name"], "subgenres": secondary})
        return {"genres": genres, "synced_at": row[1] if row else None,
                "warnings": json.loads(row[2]) if row else [], "rules": rules, "max_outputs": limit,
                "resolved_rules": {rule["source"]: rule["targets"] for rule in rules},
                "taxonomy": _seed()["taxonomy"],
                "groups": sorted(groups.values(), key=lambda group: _key(group["primary"]))}


def sync_catalog(db_path, config, progress=None, track_pages=None):
    result = fetch_catalog(config, progress) if track_pages is None else fetch_catalog(config, progress, track_pages)
    if progress:
        progress("Saving catalog")
    with _connect(db_path) as conn:
        conn.execute("INSERT OR REPLACE INTO collapser_state VALUES (1, ?, ?, ?)", (
            json.dumps(result["genres"]), datetime.now(timezone.utc).isoformat(), json.dumps(result["warnings"])))
    return get_state(db_path)


def set_limit(db_path, limit):
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10:
        raise ValueError("Choose a limit between 1 and 10")
    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _validate(_rules(conn), limit)
        conn.execute("UPDATE collapser_settings SET max_outputs = ? WHERE id = 1", (limit,))
    return get_state(db_path)


def save_rules(db_path, sources, targets):
    if isinstance(targets, str):
        targets = [targets]
    if not isinstance(targets, list) or not targets:
        raise ValueError("Enter at least one primary genre")
    clean_targets = []
    seen = set()
    for target in targets:
        target = _name(target)
        if _key(target) not in seen:
            clean_targets.append(target)
            seen.add(_key(target))
    if not isinstance(sources, list) or not sources or len(sources) > 10000:
        raise ValueError("Select at least one source genre")
    sources = [_name(source) for source in sources]
    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        limit = _limit(conn)
        if len(clean_targets) > 10:
            raise ValueError("A mapping can contain at most 10 genres")
        rules = {_key(rule["source"]): rule for rule in _rules(conn)}
        for source in sources:
            rules[_key(source)] = {"source": source, "targets": clean_targets}
        _validate(list(rules.values()), limit)
        for key, rule in rules.items():
            conn.execute("INSERT OR REPLACE INTO collapse_rules (source_key, source, target, targets_json) VALUES (?, ?, ?, ?)",
                         (key, rule["source"], rule["targets"][0], json.dumps(rule["targets"])))
    return get_state(db_path)


def delete_rule(db_path, source):
    source = _name(source)
    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        remaining = [rule for rule in _rules(conn) if _key(rule["source"]) != _key(source)]
        _validate(remaining, _limit(conn))
        conn.execute("DELETE FROM collapse_rules WHERE source_key = ?", (_key(source),))
    return get_state(db_path)


def simplify_saved_rules(db_path):
    """Normalize known output aliases in place, retaining source labels."""
    changed = 0
    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        for rule in _rules(conn):
            targets = simplify_targets(rule["targets"])
            if targets != rule["targets"]:
                conn.execute("UPDATE collapse_rules SET target = ?, targets_json = ? WHERE source_key = ?",
                             (targets[0], json.dumps(targets), _key(rule["source"])))
                changed += 1
    return {"changed": changed, "state": get_state(db_path)}


def import_seed(db_path):
    """Add missing starter rules while retaining all locally edited rules."""
    seed = _seed()["rules"]
    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        limit = _limit(conn)
        existing = {_key(rule["source"]) for rule in _rules(conn)}
        additions = [rule for rule in seed if _key(rule["source"]) not in existing]
        _validate(additions, limit)
        for rule in additions:
            conn.execute("INSERT INTO collapse_rules (source_key, source, target, targets_json) VALUES (?, ?, ?, ?)",
                         (_key(rule["source"]), rule["source"], rule["targets"][0], json.dumps(rule["targets"])))
    return {"added": len(additions), "state": get_state(db_path)}


def collapse_details(values, rules, limit=3):
    """Rank mapped genres across the whole track and return the capped result."""
    if not isinstance(values, list) or len(values) > 10000:
        raise ValueError("Provide a list of genre names")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10:
        raise ValueError("Choose a limit between 1 and 10")
    _validate(rules, limit)
    mapping = _mapping(rules)
    primaries = {}
    secondaries = {}
    seen_sources = set()
    for index, value in enumerate(values):
        value = _name(value)
        source_key = _key(value)
        if source_key in seen_sources:
            continue
        seen_sources.add(source_key)
        targets = mapping.get(source_key, [value])
        primary = targets[0]
        pkey = _key(primary)
        entry = primaries.setdefault(pkey, {"name": primary, "votes": 0, "first": index, "mapped": False})
        entry["votes"] += 1
        entry["mapped"] = entry["mapped"] or source_key in mapping
        children = secondaries.setdefault(pkey, {})
        for child in targets[1:]:
            ckey = _key(child)
            if ckey == pkey:
                continue
            child_entry = children.setdefault(ckey, {"name": child, "votes": 0, "first": index})
            child_entry["votes"] += 1

    if not primaries:
        return {"genres": [], "omitted": []}

    def primary_rank(item):
        key, entry = item
        return (-entry["votes"], -int(entry["mapped"]), entry["first"], key)

    def child_rank(item):
        key, entry = item
        return (-entry["votes"], entry["first"], key)

    selected = []
    selected_keys = set()
    selected_parents = set()

    def add(key, name, parent=False):
        if key in selected_keys or len(selected) >= limit:
            return False
        selected.append(name)
        selected_keys.add(key)
        if parent:
            selected_parents.add(key)
        return True

    # Keep the strongest primary and, when space permits, its strongest subgenre.
    top_key, top = min(primaries.items(), key=primary_rank)
    add(top_key, top["name"], parent=True)
    if limit > 1 and secondaries.get(top_key):
        child_key, child = min(secondaries[top_key].items(), key=child_rank)
        add(child_key, child["name"])

    while len(selected) < limit:
        candidates = []
        for key, entry in primaries.items():
            if key not in selected_keys:
                candidates.append(((-entry["votes"], 0, -int(entry["mapped"]), entry["first"], key),
                                   key, entry["name"], True))
        for parent in selected_parents:
            for key, entry in secondaries.get(parent, {}).items():
                if key not in selected_keys:
                    candidates.append(((-entry["votes"], 1, 0, entry["first"], key),
                                       key, entry["name"], False))
        if not candidates:
            break
        _, key, name, parent = min(candidates, key=lambda item: item[0])
        add(key, name, parent)

    omitted = {}
    for key, entry in primaries.items():
        if key not in selected_keys:
            omitted.setdefault(key, entry["name"])
    for children in secondaries.values():
        for key, entry in children.items():
            if key not in selected_keys:
                omitted.setdefault(key, entry["name"])
    return {"genres": selected, "omitted": list(omitted.values())}


def collapse_genres(values, rules, limit=3):
    return collapse_details(values, rules, limit)["genres"]


def library_stats(config):
    section_id = int(config["section_id"])
    sections = _container(config, "/library/sections").get("Directory", [])
    section = next((s for s in sections if str(s.get("key")) == str(section_id)
                    and s.get("type") == "artist"), None)
    if not section:
        raise ValueError("Choose a music library in Settings")
    stats = {"library": section.get("title", "Music")}
    path = f"/library/sections/{section_id}/all"
    for key, kind in (("artists", 8), ("albums", 9), ("tracks", 10)):
        page = _container(config, path, {"type": kind, "X-Plex-Container-Start": 0,
                                         "X-Plex-Container-Size": 1})
        total = page.get("totalSize")
        stats[key] = int(total) if total is not None else sum(
            len(items) for items, _, _ in _pages(config, path, {"type": kind}, "Metadata"))
    genres = set()
    for kind in (None, 8, 9, 10):
        try:
            genres.update(name.casefold() for name in _genre_pages(config, section_id, kind))
        except urllib.error.HTTPError as exc:
            if kind is None or exc.code not in (400, 404, 405, 422):
                raise
            exc.close()
            for items, _, _ in _pages(config, path, {"type": kind}, "Metadata"):
                genres.update(str(g.get("tag") or g.get("title")).strip().casefold()
                              for item in items for g in item.get("Genre", []) if g.get("tag") or g.get("title"))
    stats["genres"] = len(genres)
    return stats
