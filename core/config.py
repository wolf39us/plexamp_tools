import json
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("PLEXAMP_DATA_DIR", str(BASE_DIR))).resolve()
CONFIG_PATH = DATA_DIR / "config.json"

DEFAULT_CONFIG = {
    "music_dir": "/mnt/data/media/music",
    "plex": {
        "url": "",
        "token": "",
        "section_id": 5,
        "host_root": "/mnt/data/media/music/",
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
            "playlistorganizer": True, "releasedates": True, "sidecars": True,
            "plex": True, "plexdups": True, "history": True,
        },
        "dashboard": {
            "libraryscan": True, "duplicates": True, "genrecollapser": True, "albumgenres": True,
            "playlistrating": True, "playlistmoods": True, "audioid": True,
            "playlistorganizer": True, "releasedates": True, "sidecars": True,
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
                    cfg[k] = v
                elif isinstance(v, dict) and isinstance(cfg[k], dict):
                    for subk, subv in v.items():
                        if subk not in cfg[k]:
                            cfg[k][subk] = subv
            return cfg
    except Exception:
        return DEFAULT_CONFIG.copy()


def save_config(cfg):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def get_abs_path(relative_or_abs):
    p = Path(relative_or_abs)
    if p.is_absolute():
        return p
    return (DATA_DIR / p).resolve()
