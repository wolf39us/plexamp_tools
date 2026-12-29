import copy
import tempfile
import json
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("PLEXAMP_DATA_DIR", str(BASE_DIR))).resolve()
CONFIG_PATH = DATA_DIR / "config.json"

DEFAULT_CONFIG = {
    "music_dir": "/data/media/music",
    "plex": {
        "url": "",
        "token": "",
        "section_id": 5,
        "host_root": "/data/media/music/",
        "plex_root": "/data/media/music/",
        "recent_minutes": 30,
    },
    "acoustid": {
        "api_key": "",
        "user_key": "",
    },
    "duplicates": {
        "artist_threshold": 0.78,
        "title_threshold": 0.90,
        "duration_tolerance": 10.0,
        "flac_size_tolerance_mb": 5.0,
        "db_path": "duplicates_checker/duplicate_decisions.sqlite3",
    },
    "playlist_rating_cleanup": {
        "max_stars": 2.0,
        "enabled_playlist_ids": [],
    },
    "ui_customization": {
        "sidebar": {
            "duplicates": True, "genrecollapser": True, "albumgenres": True,
            "playlistrating": True, "playlistmoods": True, "audioid": True,
            "playlistorganizer": True, "playlistexport": True, "releasedates": True, "sidecars": True,
            "plex": True, "plexdups": True, "history": True,
        },
        "dashboard": {
            "libraryscan": True, "duplicates": True, "genrecollapser": True, "albumgenres": True,
            "playlistrating": True, "playlistmoods": True, "audioid": True,
            "playlistorganizer": True, "playlistexport": True, "releasedates": True, "sidecars": True,
            "plex": True, "plexdups": True, "history": True,
        },
    },
    "release_dates": {
        "preferred_provider": "smart",
        "filter_deluxe_compilations": True,
        "backup_dir": "release_dates/backups",
        "db_path": "release_dates/release_dates.sqlite3",
        "auto_refresh_plex": True,
    },
    "server": {
        "host": "127.0.0.1",
        "port": 8484,
    },
}


def load_config():
    if not CONFIG_PATH.exists():
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        cfg["music_dir"] = os.environ.get("PLEXAMP_MUSIC_DIR", cfg["music_dir"])
        cfg["plex"]["host_root"] = cfg["music_dir"]
        save_config(cfg)
        return cfg

    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
            # Merge with defaults in case of missing keys
            for k, v in DEFAULT_CONFIG.items():
                if k not in cfg:
                    cfg[k] = copy.deepcopy(v)
                elif isinstance(v, dict) and isinstance(cfg[k], dict):
                    for subk, subv in v.items():
                        if subk not in cfg[k]:
                            cfg[k][subk] = subv
            return cfg
    except Exception:
        raise ValueError("Cannot read config.json")


def save_config(cfg):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=DATA_DIR, delete=False, encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(f.name, CONFIG_PATH)


def get_abs_path(relative_or_abs):
    p = Path(relative_or_abs)
    if p.is_absolute():
        return p
    return (DATA_DIR / p).resolve()


def public_config():
    cfg = load_config()
    for section, key in (("plex", "token"), ("acoustid", "api_key"), ("acoustid", "user_key")):
        cfg[section][key + "_saved"] = bool(cfg[section].pop(key, ""))
    return cfg


def update_settings(body):
    cfg = load_config()
    if "music_dir" in body:
        root = Path(body["music_dir"])
        if not root.is_absolute() or root.resolve() == Path("/"):
            raise ValueError("Specify an absolute music folder")
        cfg["music_dir"] = str(root)
    if "recycle" in body:
        cfg["recycle"] = body["recycle"] is True
    plex = body.get("plex", {})
    url = plex.get("url", cfg["plex"]["url"]).rstrip("/")
    if url and not url.startswith(("http://", "https://")):
        raise ValueError("Use an HTTP or HTTPS Plex URL")
    if url != cfg["plex"]["url"].rstrip("/") and not plex.get("token"):
        if url and cfg["plex"]["token"]:
            raise ValueError("Enter a Plex token for the new server")
        cfg["plex"]["token"] = ""
    for section in ("plex", "acoustid", "duplicates", "ui_customization"):
        for key, value in body.get(section, {}).items():
            if key == "db_path" or (key not in DEFAULT_CONFIG[section] and key != "duplicate_archive"):
                continue
            if key in ("api_key", "user_key", "token") and not value:
                continue
            cfg[section][key] = value
    save_config(cfg)
