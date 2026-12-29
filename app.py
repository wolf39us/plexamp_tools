#!/usr/bin/env python3
"""
Plexamp Music Toolkit - Local Application Server
Unified GUI & Engine for Music Library Management & Plex Synchronization
"""

import os
import sys
import json
import time
import urllib.parse
import mimetypes
import threading
import uuid
import urllib.request
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

# Import core modules
from core.config import load_config, save_config, get_abs_path
from core.duplicates import (
    get_duplicate_groups,
    scan_audio_library,
    delete_duplicate_file,
    remember_keep_group,
    forget_decision,
)
from core.album_genres import (
    scan_albums as scan_genre_albums,
    get_cached_albums as get_cached_genre_albums,
    get_saved_genre_values,
    save_genre_value,
    rename_saved_genre_value,
    delete_saved_genre_value,
    apply_album_genres,
    apply_artist_genres,
)
from core.sidecars import (
    scan_orphaned_sidecars,
    scan_empty_directories,
    delete_files,
    delete_empty_directories,
)
from core.release_dates import (
    init_db as release_dates_init_db,
    save_latest_scan_result as rd_save_latest_scan_result,
    get_latest_scan_result as rd_get_latest_scan_result,
    remove_applied_albums_from_latest_scan as rd_remove_applied_albums,
    get_ignored_release_albums as rd_get_ignored_release_albums,
    ignore_release_album as rd_ignore_release_album,
    unignore_release_album as rd_unignore_release_album,
    scan_album as rd_scan_album,
    resolve_canonical_album as rd_resolve_canonical_album,
    apply_canonical_metadata as rd_apply_canonical_metadata,
    restore_album_backups as rd_restore_album_backups,
    restore_file_tags as rd_restore_file_tags,
    list_album_backups as rd_list_album_backups,
    audit_library_albums as rd_audit_library_albums,
    extract_audio_tags as rd_extract_audio_tags,
)
from core.plex import (
    test_connection as plex_test_connection,
    refresh_full_library as plex_refresh_full,
    scan_recent_modified_artists,
    refresh_artist as plex_refresh_artist,
)
from core.shazam import apply_identified_tags, compare_tags, identify_with_shazam
from core.release_dates import extract_audio_tags, restore_file_tags
from core import playlist_moods
from core import playlist_rating_cleanup
from core import playlist_organizer
from core import genre_collapser
from core import genre_tracks
from core import plex_duplicate_refresh as duplicate_refresh
from core.history import (
    record_job_start,
    record_job_finish,
    get_last_runs,
    get_history,
    get_job,
    clear_history,
    list_schedules,
    create_schedule,
    set_schedule_enabled,
    delete_schedule,
    get_due_schedules,
    update_schedule_attempt,
)

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
ASSETS_DIR = BASE_DIR / "assets"

# Background task manager
TASKS = {}
TASK_LOCK = threading.Lock()
DUPLICATE_REFRESH_LOCK = threading.Lock()
DUPLICATE_SCAN_LOCK = threading.Lock()
GLOBAL_LIBRARY_SCAN_LOCK = threading.Lock()
ALBUM_GENRE_SCAN_LOCK = threading.Lock()
RELEASE_DATES_SCAN_LOCK = threading.Lock()
GENRE_CATALOG_LOCK = threading.Lock()
GENRE_TRACK_LOCK = threading.Lock()
DUPLICATE_REFRESH_JOURNAL = get_abs_path("plex_duplicate_refresh/pending.json")
TASK_CANCEL_EVENTS = {}


class TaskCancelled(Exception):
    pass


def register_task(task_id, name, tool="unknown", debug=False):
    with TASK_LOCK:
        # Keep the in-memory task cache bounded. Completed results are persisted
        # in history.sqlite3 and can be fetched there when needed.
        completed = [tid for tid, task in TASKS.items() if task["status"] != "running"]
        for old_id in completed[:-19]:
            TASKS.pop(old_id, None)
        TASKS[task_id] = {
            "id": task_id,
            "tool": tool,
            "name": name,
            "status": "running",
            "progress": 0,
            "message": "Starting...",
            "started_at": time.time(),
            "completed_at": None,
            "data": None,
            "logs": [],
            "debug": bool(debug),
            "cancel_requested": False,
        }
        TASK_CANCEL_EVENTS[task_id] = threading.Event()
    try:
        record_job_start(task_id, tool, name)
    except Exception as e:
        print(f"Error recording job start: {e}")


def update_task(task_id, progress=None, message=None, log_line=None, data=None, verbose=False):
    with TASK_LOCK:
        if task_id in TASKS:
            t = TASKS[task_id]
            if progress is not None:
                t["progress"] = progress
            if message is not None:
                t["message"] = message
            if data is not None:
                t["data"] = data
            if log_line and (not verbose or t.get("debug")):
                t["logs"].append(f"[{time.strftime('%H:%M:%S')}] {log_line}")
                if len(t["logs"]) > 500:
                    t["logs"].pop(0)


def complete_task(task_id, data=None, error=None, summary=None, cancelled=False):
    with TASK_LOCK:
        if task_id in TASKS:
            t = TASKS[task_id]
            status = "cancelled" if cancelled else ("error" if error else "completed")
            t["status"] = status
            t["completed_at"] = time.time()
            if cancelled:
                t["message"] = "Cancelled"
                t["logs"].append(f"[{time.strftime('%H:%M:%S')}] Job cancelled")
                summary = summary or "Cancelled by user"
            elif error:
                t["message"] = f"Error: {error}"
                t["logs"].append(f"[{time.strftime('%H:%M:%S')}] ERROR: {error}")
                if not summary:
                    summary = f"Failed: {error}"
            else:
                t["progress"] = 100
                t["message"] = "Completed successfully."
                if not summary:
                    summary = "Completed successfully."
            if data is not None:
                t["data"] = data

            try:
                record_job_finish(task_id, status, summary, details=data, logs=t["logs"], completed_at=t["completed_at"])
            except Exception as e:
                print(f"Error recording job finish: {e}")
            TASK_CANCEL_EVENTS.pop(task_id, None)


def is_cancel_requested(task_id):
    with TASK_LOCK:
        event = TASK_CANCEL_EVENTS.get(task_id)
        return bool(event and event.is_set())


def check_task_cancelled(task_id):
    if is_cancel_requested(task_id):
        raise TaskCancelled("Job cancelled by user")


def request_task_cancel(task_id):
    with TASK_LOCK:
        task = TASKS.get(task_id)
        event = TASK_CANCEL_EVENTS.get(task_id)
        if not task or task.get("status") != "running" or not event:
            return False
        event.set()
        task["cancel_requested"] = True
        task["message"] = "Cancellation requested; stopping at the next safe checkpoint..."
        return True


def dispatch_scheduled_scan(schedule):
    tool = schedule["tool"]
    options = dict(schedule.get("options") or {})
    options["debug"] = schedule.get("debug", False)
    if tool == "duplicates":
        path, payload = "/api/duplicates/scan", options
    elif tool == "releasedates":
        path, payload = "/api/releasedates/scan", {
            "provider": options.get("provider", "smart"),
            "cross_check_original_dates": options.get("cross_check_original_dates", True),
            "resolve": True,
            "debug": options["debug"],
        }
    elif tool == "sidecars":
        path, payload = "/api/sidecars/scan", options
    elif tool == "plex_recent":
        path, payload = "/api/plex/refresh_recent", options
    else:
        raise ValueError(f"Unsupported scheduled scan: {tool}")

    cfg = load_config()
    address = f"http://127.0.0.1:{int(cfg['server'].get('port', 8484))}{path}"
    request = urllib.request.Request(
        address,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok") or not result.get("task_id"):
        raise RuntimeError(result.get("error") or "Scan did not start")
    return result["task_id"]


def schedule_runner():
    while True:
        try:
            for schedule in get_due_schedules():
                with TASK_LOCK:
                    already_running = any(
                        task.get("status") == "running" and task.get("tool") == schedule["tool"]
                        for task in TASKS.values()
                    )
                if already_running:
                    update_schedule_attempt(
                        schedule["id"], error="Deferred: another scan of this type is running",
                        retry_seconds=60,
                    )
                    continue
                try:
                    task_id = dispatch_scheduled_scan(schedule)
                    update_schedule_attempt(schedule["id"], task_id=task_id)
                except Exception as error:
                    update_schedule_attempt(schedule["id"], error=str(error), retry_seconds=300)
        except Exception as error:
            print(f"Schedule runner error: {error}")
        time.sleep(15)


class AppRequestHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Suppress noisy standard request logging
        pass

    def send_json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def parse_json_body(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length == 0:
                return {}
            body = self.rfile.read(length).decode("utf-8")
            return json.loads(body)
        except Exception:
            return {}

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        # Static assets
        if path == "/" or path == "/index.html":
            return self.serve_file(WEB_DIR / "index.html", "text/html")
        elif path.startswith("/assets/"):
            rel = path[len("/assets/"):]
            return self.serve_file(ASSETS_DIR / rel)
        elif (WEB_DIR / path.lstrip("/")).is_file():
            return self.serve_file(WEB_DIR / path.lstrip("/"))

        # API Endpoints
        if path == "/api/status":
            return self.handle_get_status()
        elif path == "/api/config":
            return self.send_json(load_config())
        elif path == "/api/audioid/files":
            return self.handle_audioid_files()
        elif path == "/api/tasks":
            with TASK_LOCK:
                tasks = list(TASKS.values())
                latest_completed_id = next((t["id"] for t in reversed(tasks) if t["status"] != "running"), None)
                # Large scan results belong in history details. Polling every
                # 1.5s should return full logs/results only for active work and
                # the newest completion needed by the UI.
                response = []
                for task in tasks:
                    if task["status"] == "running" or task["id"] == latest_completed_id:
                        response.append(task)
                    else:
                        response.append({k: v for k, v in task.items() if k not in ("data", "logs")})
                return self.send_json(response)
        elif path.startswith("/api/tasks/"):
            tid = path.split("/")[-1]
            with TASK_LOCK:
                t = TASKS.get(tid)
                if t:
                    return self.send_json(t)
                return self.send_json({"error": "Task not found"}, 404)
        elif path == "/api/schedules":
            return self.send_json({"schedules": list_schedules()})
        elif path == "/api/plex-duplicate-refresh/status":
            return self.send_json({"pending": DUPLICATE_REFRESH_JOURNAL.exists(),
                                   "busy": DUPLICATE_REFRESH_LOCK.locked()})
        elif path == "/api/plex-duplicate-refresh/scan":
            try:
                return self.send_json(duplicate_refresh.scan(load_config()["plex"]))
            except Exception as error:
                return self.send_json({"error": str(error)}, 400)
        elif path == "/api/genre-collapser/tracks":
            try:
                state = genre_collapser.get_state(get_abs_path("genre_collapser/catalog.sqlite3"))
                result = genre_tracks.track_page(
                    get_abs_path("genre_collapser/tracks.sqlite3"), load_config(), state["rules"], state["max_outputs"],
                    query=query.get("q", [""])[0], offset=int(query.get("offset", [0])[0]),
                    status=query.get("status", ["all"])[0])
                return self.send_json(result)
            except Exception as error:
                return self.send_json({"error": str(error)}, 400)
        elif path == "/api/genre-collapser/backups":
            return self.send_json({"backups": genre_tracks.list_backups(get_abs_path("genre_collapser/backups"))})
        elif path == "/api/genre-collapser":
            return self.send_json(genre_collapser.get_state(get_abs_path("genre_collapser/catalog.sqlite3")))
        elif path == "/api/playlist-rating-cleanup":
            cfg = load_config()
            return self.send_json({"settings": cfg.get("playlist_rating_cleanup", {})})
        elif path == "/api/playlist-rating-cleanup/playlists":
            try:
                return self.send_json({"playlists": playlist_moods.list_playlists(load_config()["plex"])})
            except Exception as error:
                return self.send_json({"error": str(error)}, 502)
        elif path == "/api/playlist-moods/playlists":
            try:
                return self.send_json({"playlists": playlist_moods.list_playlists(load_config()["plex"])})
            except Exception as error:
                return self.send_json({"error": str(error)}, 502)
        elif path == "/api/playlist-organizer/playlists":
            try:
                return self.send_json({"playlists": playlist_organizer.playlists(load_config()["plex"])})
            except Exception as error:
                return self.send_json({"error": str(error)}, 502)
        elif path == "/api/playlist-moods/tracks":
            try:
                tracks = playlist_moods.playlist_tracks(load_config()["plex"], query.get("id", [""])[0])
                return self.send_json({"tracks": tracks})
            except Exception as error:
                return self.send_json({"error": str(error)}, 400)
        elif path == "/api/duplicates/groups":
            return self.handle_get_duplicate_groups()
        elif path == "/api/album-genres/albums":
            return self.send_json(get_cached_genre_albums(get_abs_path("album_genres/album_genres.sqlite3")))
        elif path == "/api/album-genres/values":
            return self.send_json({"values": get_saved_genre_values(get_abs_path("album_genres/album_genres.sqlite3"))})
        elif path == "/api/releasedates/backups":
            cfg = load_config()
            rel_cfg = cfg.get("release_dates", {})
            db_path = get_abs_path(rel_cfg.get("db_path", "release_dates/release_dates.sqlite3"))
            conn = release_dates_init_db(db_path)
            backups = rd_list_album_backups(conn)
            return self.send_json({"backups": backups})
        elif path == "/api/releasedates/results":
            return self.handle_releasedates_results()
        elif path == "/api/releasedates/ignored":
            cfg = load_config()
            rel_cfg = cfg.get("release_dates", {})
            db_path = get_abs_path(rel_cfg.get("db_path", "release_dates/release_dates.sqlite3"))
            conn = release_dates_init_db(db_path)
            ignored = rd_get_ignored_release_albums(conn)
            conn.close()
            return self.send_json({"ignored": ignored})
        elif path == "/api/history":
            limit = int(query.get("limit", [100])[0])
            tool = query.get("tool", [None])[0]
            return self.send_json({"history": get_history(limit=limit, tool=tool)})
        elif path == "/api/history/last_runs":
            return self.send_json({"last_runs": get_last_runs()})
        elif path.startswith("/api/history/"):
            job_id = path.split("/")[-1]
            job = get_job(job_id)
            if job:
                return self.send_json(job)
            return self.send_json({"error": "Job not found"}, 404)
        elif path == "/api/stream":
            return self.handle_stream_audio(query)

        self.send_json({"error": "Endpoint not found"}, 404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        body = self.parse_json_body()

        if path == "/api/config":
            cfg = load_config()
            for k, v in body.items():
                if isinstance(v, dict) and k in cfg and isinstance(cfg[k], dict):
                    cfg[k].update(v)
                else:
                    cfg[k] = v
            save_config(cfg)
            return self.send_json({"ok": True, "config": cfg})

        elif path == "/api/service/restart":
            self.send_json({"ok": True, "message": "Restarting the local service…"})
            restart_timer = threading.Timer(0.8, restart_application)
            restart_timer.daemon = True
            restart_timer.start()
            return

        elif path == "/api/history/clear":
            tool = body.get("tool")
            clear_history(tool)
            return self.send_json({"ok": True})

        elif path == "/api/tasks/cancel":
            task_id = body.get("task_id")
            if not task_id:
                return self.send_json({"ok": False, "error": "Missing task ID"}, 400)
            if not request_task_cancel(task_id):
                return self.send_json({"ok": False, "error": "Job is no longer running"}, 409)
            return self.send_json({"ok": True, "message": "Cancellation requested"})

        elif path == "/api/schedules":
            tool = body.get("tool")
            allowed_tools = {"duplicates", "releasedates", "sidecars", "plex_recent"}
            try:
                interval_minutes = int(body.get("interval_minutes", 0))
            except (TypeError, ValueError):
                interval_minutes = 0
            if tool not in allowed_tools:
                return self.send_json({"ok": False, "error": "Choose a supported scan"}, 400)
            if interval_minutes < 60 or interval_minutes > 43200:
                return self.send_json({"ok": False, "error": "Repeat interval must be between 1 hour and 30 days"}, 400)
            options = body.get("options") or {}
            if tool == "releasedates":
                options = {
                    "provider": options.get("provider", "smart"),
                    "cross_check_original_dates": bool(options.get("cross_check_original_dates", True)),
                }
            schedule_id = create_schedule(tool, interval_minutes, options, debug=body.get("debug", False))
            return self.send_json({"ok": True, "schedule_id": schedule_id})

        elif path == "/api/schedules/toggle":
            schedule_id = body.get("schedule_id")
            enabled = bool(body.get("enabled"))
            if not schedule_id or not set_schedule_enabled(schedule_id, enabled):
                return self.send_json({"ok": False, "error": "Schedule not found"}, 404)
            return self.send_json({"ok": True})

        elif path == "/api/schedules/delete":
            schedule_id = body.get("schedule_id")
            if not schedule_id or not delete_schedule(schedule_id):
                return self.send_json({"ok": False, "error": "Schedule not found"}, 404)
            return self.send_json({"ok": True})

        elif path == "/api/library/full-scan":
            return self.handle_global_library_scan(body)
        elif path == "/api/duplicates/scan":
            return self.handle_start_duplicates_scan(body)
        elif path == "/api/duplicates/delete":
            return self.handle_duplicate_delete(body)
        elif path == "/api/duplicates/keep":
            return self.handle_duplicate_keep(body)
        elif path == "/api/duplicates/forget":
            return self.handle_duplicate_forget(body)

        elif path in ("/api/genre-collapser/tracks/scan", "/api/genre-collapser/tracks/apply",
                      "/api/genre-collapser/tracks/restore", "/api/genre-collapser/tracks/approve",
                      "/api/genre-collapser/tracks/rebase", "/api/genre-collapser/tracks/bulk"):
            return self.handle_genre_track_job(path.rsplit("/", 1)[-1], body)
        elif path == "/api/genre-collapser/sync":
            return self.handle_genre_catalog_sync()
        elif path in ("/api/genre-collapser/rules", "/api/genre-collapser/settings", "/api/genre-collapser/seed", "/api/genre-collapser/simplify",
                      "/api/genre-collapser/delete", "/api/genre-collapser/preview"):
            db_path = get_abs_path("genre_collapser/catalog.sqlite3")
            try:
                if path.endswith("/rules"):
                    result = genre_collapser.save_rules(db_path, body.get("sources"), body.get("targets"))
                elif path.endswith("/seed"):
                    result = genre_collapser.import_seed(db_path)
                elif path.endswith("/simplify"):
                    result = genre_collapser.simplify_saved_rules(db_path)
                elif path.endswith("/settings"):
                    result = genre_collapser.set_limit(db_path, body.get("max_outputs"))
                elif path.endswith("/delete"):
                    result = genre_collapser.delete_rule(db_path, body.get("source"))
                else:
                    state = genre_collapser.get_state(db_path)
                    result = genre_collapser.collapse_details(
                        body.get("genres"), state["rules"], state["max_outputs"])
                return self.send_json(result)
            except ValueError as error:
                return self.send_json({"error": str(error)}, 400)
            except Exception as error:
                return self.send_json({"error": f"Could not complete genre request: {error}"}, 502)
        elif path == "/api/playlist-rating-cleanup/settings":
            cfg = load_config()
            try:
                settings = body.get("settings", {})
                playlist_rating_cleanup._settings(settings)
                cfg["playlist_rating_cleanup"] = {
                    "max_stars": (float(settings["max_stars"]) if "max_stars" in settings
                                  else float(settings.get("max_rating", 4.0)) / 2),
                    "enabled_playlist_ids": sorted(set(str(v) for v in settings.get("enabled_playlist_ids", []))),
                }
                save_config(cfg)
                return self.send_json({"ok": True, "settings": cfg["playlist_rating_cleanup"]})
            except Exception as error:
                return self.send_json({"error": str(error)}, 400)
        elif path == "/api/playlist-organizer/preview":
            try:
                cfg = load_config()
                if body.get("action") == "sort":
                    return self.send_json(playlist_organizer.sort_preview(
                        cfg["plex"], body.get("playlist_id"), body.get("key", "title"),
                        body.get("reverse", False), body.get("secondary", "")))
                if body.get("action") == "bitrate":
                    return self.send_json(playlist_organizer.bitrate_audit(cfg["plex"], body.get("playlist_id") or None))
                if body.get("action") == "upgrade":
                    return self.send_json(playlist_organizer.upgrade_preview(cfg["plex"], body.get("playlist_id")))
                if body.get("action") == "export":
                    return self.send_json(playlist_organizer.export_m3u(cfg["plex"], body.get("playlist_id")))
                raise ValueError("Choose an organizer action")
            except Exception as error:
                return self.send_json({"error": str(error)}, 400)
        elif path == "/api/playlist-organizer/sort":
            try:
                result = playlist_organizer.sort_apply(load_config()["plex"], body.get("playlist_id"), body.get("order"))
                return self.send_json({"ok": True, **result})
            except Exception as error:
                return self.send_json({"error": str(error)}, 400)
        elif path == "/api/playlist-organizer/upgrade":
            try:
                result = playlist_organizer.upgrade_apply(
                    load_config()["plex"], body.get("playlist_id"), body.get("replacements"))
                return self.send_json({"ok": True, **result})
            except Exception as error:
                return self.send_json({"error": str(error)}, 400)
        elif path == "/api/playlist-rating-cleanup/preview":
            try:
                cfg = load_config()
                return self.send_json(playlist_rating_cleanup.preview(cfg["plex"], body.get("settings", cfg.get("playlist_rating_cleanup", {}))))
            except Exception as error:
                return self.send_json({"error": str(error)}, 400)
        elif path == "/api/playlist-rating-cleanup/apply":
            try:
                cfg = load_config()
                settings = body.get("settings", cfg.get("playlist_rating_cleanup", {}))
                plan = playlist_rating_cleanup.preview(cfg["plex"], settings)
                if any(p.get("error") for p in plan["playlists"]):
                    raise ValueError("A selected playlist is missing. Refresh playlists and update the selection.")
                if plan["total_matches"] < 1:
                    raise ValueError("The preview found no rated tracks to remove.")
            except Exception as error:
                return self.send_json({"error": str(error)}, 400)
            task_id = f"playlistrating-{uuid.uuid4().hex}"
            register_task(task_id, "Playlist Rating Cleanup", tool="playlistrating")
            def worker():
                try:
                    result = playlist_rating_cleanup.remove_matches(
                        cfg["plex"], settings,
                        lambda message: (check_task_cancelled(task_id), update_task(task_id, message=message)),
                        expected=body.get("expected"))
                    complete_task(task_id, data=result,
                                  error=f"{len(result['errors'])} playlist request(s) failed" if result["errors"] else None,
                                  summary=f"Removed {result['removed']} low-rated playlist items")
                except TaskCancelled:
                    complete_task(task_id, cancelled=True, summary="Cleanup cancelled")
                except Exception as error:
                    complete_task(task_id, error=str(error))
            threading.Thread(target=worker, daemon=True).start()
            return self.send_json({"ok": True, "task_id": task_id, "matched": plan["total_matches"]})
        elif path == "/api/playlist-moods/apply":
            return self.handle_playlist_moods_apply(body)
        elif path == "/api/plex-duplicate-refresh/run":
            return self.handle_duplicate_refresh_run(body)
        elif path == "/api/plex-duplicate-refresh/recover":
            if not DUPLICATE_REFRESH_LOCK.acquire(blocking=False):
                return self.send_json({"error": "A duplicate refresh is running"}, 409)
            try:
                relative = duplicate_refresh.recover(load_config()["plex"], DUPLICATE_REFRESH_JOURNAL)
                return self.send_json({"ok": True, "relative": relative})
            except Exception as error:
                return self.send_json({"error": str(error)}, 400)
            finally:
                DUPLICATE_REFRESH_LOCK.release()
        elif path == "/api/album-genres/apply":
            cfg = load_config()
            apply_function = apply_artist_genres if body.get("artist_wide") else apply_album_genres
            result = apply_function(
                cfg["music_dir"], body.get("album_dir", ""), body.get("genres", []),
                get_abs_path("album_genres/backups"), get_abs_path("album_genres/album_genres.sqlite3"),
                body.get("genre_values", {}),
            )
            return self.send_json(result, 200 if result.get("ok") else 400)
        elif path == "/api/album-genres/values/rename":
            result = rename_saved_genre_value(
                get_abs_path("album_genres/album_genres.sqlite3"), body.get("field"),
                body.get("old_value"), body.get("new_value"),
            )
            return self.send_json(result, 200 if result.get("ok") else 400)
        elif path == "/api/album-genres/values/save":
            result = save_genre_value(
                get_abs_path("album_genres/album_genres.sqlite3"), body.get("field"), body.get("value"),
            )
            if result.get("ok"):
                result["values"] = get_saved_genre_values(get_abs_path("album_genres/album_genres.sqlite3"))
            return self.send_json(result, 200 if result.get("ok") else 400)
        elif path == "/api/album-genres/values/delete":
            result = delete_saved_genre_value(
                get_abs_path("album_genres/album_genres.sqlite3"), body.get("field"), body.get("value"),
            )
            return self.send_json(result, 200 if result.get("ok") else 400)
        elif path == "/api/album-genres/scan":
            return self.handle_album_genres_scan(body)

        elif path == "/api/audioid/identify":
            return self.handle_audioid_identify(body)
        elif path == "/api/audioid/apply-tags":
            return self.handle_audioid_apply_tags(body)
        elif path == "/api/audioid/restore-tags":
            return self.handle_audioid_restore_tags(body)

        elif path == "/api/releasedates/scan":
            return self.handle_releasedates_scan(body)
        elif path == "/api/releasedates/apply":
            return self.handle_releasedates_apply(body)
        elif path == "/api/releasedates/restore":
            return self.handle_releasedates_restore(body)
        elif path == "/api/releasedates/ignore":
            return self.handle_releasedates_ignore(body)
        elif path == "/api/releasedates/unignore":
            return self.handle_releasedates_unignore(body)

        elif path == "/api/sidecars/scan":
            return self.handle_sidecars_scan(body)
        elif path == "/api/sidecars/scan-empty-dirs":
            return self.handle_empty_directories_scan(body)
        elif path == "/api/sidecars/delete":
            return self.handle_sidecars_delete(body)
        elif path == "/api/sidecars/delete_dirs":
            return self.handle_sidecars_delete_dirs(body)

        elif path == "/api/plex/test":
            cfg = load_config()
            plex_url = body.get("url") or cfg["plex"]["url"]
            plex_token = body.get("token") or cfg["plex"]["token"]
            res = plex_test_connection(plex_url, plex_token)
            return self.send_json(res)
        elif path == "/api/plex/refresh_full":
            return self.handle_plex_refresh_full()
        elif path == "/api/plex/refresh_recent":
            return self.handle_plex_refresh_recent(body)

        self.send_json({"error": "Endpoint not found"}, 404)

    # ---------------- Handlers ----------------

    def handle_duplicate_refresh_run(self, body):
        relatives = body.get("folders")
        if (not isinstance(relatives, list) or not relatives or
                not all(isinstance(p, str) for p in relatives) or len(set(relatives)) != len(relatives)):
            return self.send_json({"error": "Select one or more distinct folders"}, 400)
        if not DUPLICATE_REFRESH_LOCK.acquire(blocking=False):
            return self.send_json({"error": "A duplicate refresh is already running"}, 409)
        if DUPLICATE_REFRESH_JOURNAL.exists():
            DUPLICATE_REFRESH_LOCK.release()
            return self.send_json({"error": "Resolve the pending recovery record first"}, 409)
        config = load_config()["plex"]
        task_id = f"plex-duplicate-refresh-{uuid.uuid4().hex}"
        register_task(task_id, "Plex Duplicate Album Refresh", tool="plex_duplicate_refresh")

        def worker():
            results = []
            try:
                for index, relative in enumerate(relatives):
                    check_task_cancelled(task_id)
                    update_task(task_id, message=f"Processing {relative}", log_line=f"Processing {relative}")
                    def log(message):
                        update_task(task_id, log_line=message, message=message)
                    status, message = duplicate_refresh.fix_one(config, relative, DUPLICATE_REFRESH_JOURNAL, log)
                    results.append({"relative": relative, "status": status, "message": message})
                    update_task(task_id, progress=round((index + 1) * 100 / len(relatives)),
                                log_line=f"{status.upper()}: {relative} — {message}", data={"results": results})
                counts = {s: sum(r["status"] == s for r in results) for s in ("success", "skipped", "failed")}
                complete_task(task_id, data={"results": results},
                              error="Some folders failed verification" if counts["failed"] else None,
                              summary=f"Success {counts['success']}, skipped {counts['skipped']}, failed {counts['failed']}")
            except TaskCancelled:
                complete_task(task_id, cancelled=True, data={"results": results})
            except Exception as error:
                complete_task(task_id, error=str(error), data={"results": results})
            finally:
                DUPLICATE_REFRESH_LOCK.release()

        threading.Thread(target=worker, daemon=True).start()
        return self.send_json({"ok": True, "task_id": task_id})

    def handle_genre_track_job(self, action, body):
        if not GENRE_TRACK_LOCK.acquire(blocking=False):
            return self.send_json({"error": "A genre track job is already running"}, 409)
        task_id = f"genre-tracks-{uuid.uuid4().hex}"
        register_task(task_id, "Genre tracks · " + action, tool="genrecollapser")
        config = load_config()
        db_path = get_abs_path("genre_collapser/tracks.sqlite3")
        backup_root = get_abs_path("genre_collapser/backups")

        def worker():
            def progress(message):
                check_task_cancelled(task_id)
                update_task(task_id, message=message)
            try:
                state = genre_collapser.get_state(get_abs_path("genre_collapser/catalog.sqlite3"))
                if action == "scan":
                    result = genre_tracks.scan_tracks(db_path, config, progress)
                elif action == "approve":
                    result = genre_tracks.approve_tracks(db_path, config, state["rules"], state["max_outputs"],
                                                         body.get("tracks"), progress)
                elif action == "apply":
                    result = genre_tracks.apply_tracks(db_path, backup_root, config, state["rules"],
                                                       state["max_outputs"], body.get("ids"), progress)
                elif action == "bulk":
                    result = genre_tracks.bulk_apply(db_path, backup_root, config, state["rules"],
                                                     state["max_outputs"], progress)
                elif action == "rebase":
                    result = genre_tracks.rebase_track(db_path, config, body.get("id"))
                else:
                    result = genre_tracks.restore_batch(db_path, backup_root, config, body.get("batch"), progress)
                complete_task(task_id, data=result, summary=f"Genre track {action} finished")
            except TaskCancelled:
                complete_task(task_id, cancelled=True, summary="Stopped; completed file changes remain backed up")
            except Exception as error:
                complete_task(task_id, error=str(error))
            finally:
                GENRE_TRACK_LOCK.release()

        threading.Thread(target=worker, daemon=True).start()
        return self.send_json({"ok": True, "task_id": task_id})

    def handle_genre_catalog_sync(self):
        if not GENRE_CATALOG_LOCK.acquire(blocking=False):
            return self.send_json({"error": "A genre catalog scan is already running"}, 409)
        task_id = f"genre-catalog-{uuid.uuid4().hex}"
        register_task(task_id, "Plex genre catalog", tool="genrecollapser")
        config = load_config()["plex"]
        db_path = get_abs_path("genre_collapser/catalog.sqlite3")

        def worker():
            def progress(message):
                check_task_cancelled(task_id)
                update_task(task_id, message=message)
            try:
                state = genre_collapser.sync_catalog(db_path, config, progress)
                complete_task(task_id, data={"count": len(state["genres"])},
                              summary=f"Collected {len(state['genres'])} genres")
            except TaskCancelled:
                complete_task(task_id, cancelled=True)
            except Exception as error:
                complete_task(task_id, error=str(error))
            finally:
                GENRE_CATALOG_LOCK.release()

        threading.Thread(target=worker, daemon=True).start()
        return self.send_json({"ok": True, "task_id": task_id})

    def handle_playlist_moods_apply(self, body):
        try:
            moods = playlist_moods.clean_moods(body.get("moods"))
            mode = body.get("mode", "add")
            if mode not in ("add", "replace"):
                raise ValueError("Invalid mood mode")
            playlist_id = body.get("playlist_id", "")
            config = load_config()["plex"]
            tracks = playlist_moods.playlist_tracks(config, playlist_id)
            if not tracks:
                raise ValueError("Playlist has no local tracks")
        except Exception as error:
            return self.send_json({"error": str(error)}, 400)

        task_id = f"playlist-moods-{uuid.uuid4().hex}"
        register_task(task_id, "Playlist Track Moods", tool="playlistmoods")

        def worker():
            changed = skipped = 0
            errors = []
            backup = get_abs_path(f"playlist_moods/backups/{task_id}.jsonl")
            try:
                backup.parent.mkdir(parents=True, exist_ok=True)
                with backup.open("x", encoding="utf-8") as snapshot:
                    for index, track in enumerate(tracks):
                        check_task_cancelled(task_id)
                        try:
                            item, section = playlist_moods.read_track(config, track["id"])
                            old = playlist_moods.track_moods(item)
                            new = list(old) if mode == "add" else []
                            for mood in moods:
                                if mood.casefold() not in {v.casefold() for v in new}:
                                    new.append(mood)
                            if [v.casefold() for v in old] == [v.casefold() for v in new]:
                                skipped += 1
                            else:
                                snapshot.write(json.dumps({"id": track["id"], "section": section,
                                                           "title": track["title"], "moods": old}) + "\n")
                                snapshot.flush()
                                playlist_moods.set_track_moods(config, track["id"], section, new)
                                updated, _ = playlist_moods.read_track(config, track["id"])
                                if {v.casefold() for v in playlist_moods.track_moods(updated)} != {v.casefold() for v in new}:
                                    raise ValueError("Plex did not confirm the requested moods")
                                changed += 1
                        except Exception as error:
                            errors.append({"id": track["id"], "title": track["title"], "error": str(error)})
                        update_task(task_id, progress=round((index + 1) * 100 / len(tracks)),
                                    message=f"Processed {index + 1}/{len(tracks)} tracks")
                result = {"changed": changed, "skipped": skipped, "errors": errors, "backup": str(backup)}
                complete_task(task_id, data=result, error=f"{len(errors)} track(s) failed" if errors else None,
                              summary=f"Updated {changed}, unchanged {skipped}, failed {len(errors)}. Snapshot: {backup}")
            except TaskCancelled:
                complete_task(task_id, cancelled=True, data={"changed": changed, "skipped": skipped,
                                                             "errors": errors, "backup": str(backup)})
            except Exception as error:
                complete_task(task_id, error=str(error))

        threading.Thread(target=worker, daemon=True).start()
        return self.send_json({"ok": True, "task_id": task_id, "count": len(tracks)})

    def handle_album_genres_scan(self, body=None):
        if not ALBUM_GENRE_SCAN_LOCK.acquire(blocking=False):
            return self.send_json({"error": "An album genre scan is already running"}, 409)
        cfg = load_config()
        task_id = f"albumgenres-scan-{int(time.time())}"
        register_task(task_id, "Album Genres Scan", tool="albumgenres", debug=bool((body or {}).get("debug", False)))

        def worker():
            try:
                music_dir = cfg["music_dir"]
                update_task(task_id, progress=2, message="Finding album folders…", log_line=f"Scanning {music_dir}")

                def on_progress(processed, total, relative, scan_status):
                    check_task_cancelled(task_id)
                    fraction = processed / total if total else 1
                    update_task(task_id, progress=5 + round(fraction * 90),
                                message=f"{scan_status} {processed}/{total}: {relative}",
                                log_line=f"{scan_status}: {relative}", verbose=True)

                result = scan_genre_albums(
                    music_dir, get_abs_path("album_genres/album_genres.sqlite3"), progress_cb=on_progress
                )
                if result.get("error"):
                    complete_task(task_id, error=result["error"], summary=f"Album scan failed: {result['error']}")
                else:
                    complete_task(task_id, data=result, summary=(
                        f"Found {len(result.get('albums', []))} album(s); refreshed {result.get('refreshed', 0)}, "
                        f"reused {result.get('reused', 0)} cached"
                    ))
            except TaskCancelled:
                complete_task(task_id, cancelled=True)
            except Exception as error:
                complete_task(task_id, error=str(error), summary=f"Album scan failed: {error}")
            finally:
                ALBUM_GENRE_SCAN_LOCK.release()

        threading.Thread(target=worker, daemon=True).start()
        return self.send_json({"ok": True, "task_id": task_id})

    def handle_get_status(self):
        cfg = load_config()
        music_path = Path(cfg["music_dir"])
        dup_db = get_abs_path(cfg["duplicates"]["db_path"])

        dup_cache_count = 0
        if dup_db.is_file():
            try:
                import sqlite3
                c = sqlite3.connect(str(dup_db))
                dup_cache_count = c.execute("SELECT count(*) FROM scan_cache").fetchone()[0]
                c.close()
            except Exception:
                pass

        last_runs = get_last_runs()
        return self.send_json({
            "ok": True,
            "music_dir": str(music_path),
            "music_dir_exists": music_path.is_dir(),
            "duplicates_cache_count": dup_cache_count,
            "plex_url": cfg["plex"]["url"],
            "plex_configured": bool(cfg["plex"]["token"] and cfg["plex"]["url"]),
            "last_runs": last_runs,
        })

    def handle_get_duplicate_groups(self):
        cfg = load_config()
        db_path = get_abs_path(cfg["duplicates"]["db_path"])
        groups = get_duplicate_groups(db_path, cfg["duplicates"])
        return self.send_json({
            "total_groups": len(groups),
            "pending_groups": len([g for g in groups if not g["is_remembered"]]),
            "remembered_groups": len([g for g in groups if g["is_remembered"]]),
            "groups": groups,
        })

    def handle_global_library_scan(self, body=None):
        with TASK_LOCK:
            if any(task.get("status") == "running" for task in TASKS.values()):
                return self.send_json({"error": "Wait for current jobs to finish before starting a global library scan."}, 409)
        if not GLOBAL_LIBRARY_SCAN_LOCK.acquire(blocking=False):
            return self.send_json({"error": "A global library scan is already running"}, 409)

        locks = [
            DUPLICATE_SCAN_LOCK, ALBUM_GENRE_SCAN_LOCK, GENRE_CATALOG_LOCK,
            GENRE_TRACK_LOCK, RELEASE_DATES_SCAN_LOCK,
        ]
        acquired = []
        for lock in locks:
            if not lock.acquire(blocking=False):
                for held in reversed(acquired):
                    held.release()
                GLOBAL_LIBRARY_SCAN_LOCK.release()
                return self.send_json({"error": "A library scan or metadata update is already running. Try again when it finishes."}, 409)
            acquired.append(lock)

        cfg = load_config()
        task_id = f"library-scan-{uuid.uuid4().hex}"
        register_task(task_id, "Global Full Library Scan", tool="libraryscan", debug=bool((body or {}).get("debug", False)))

        def report(stage, percent, message, log_line=None):
            check_task_cancelled(task_id)
            update_task(task_id, progress=percent, message=message, log_line=log_line or message, verbose=True)

        def worker():
            try:
                music_dir = cfg["music_dir"]
                duplicate_db = get_abs_path(cfg["duplicates"]["db_path"])
                report("duplicates", 1, "Clearing and rebuilding Duplicate Studio metadata…",
                       f"Full audio metadata scan in {music_dir}")

                def duplicate_progress(p):
                    ratio = p["scanned"] / p["total"] if p.get("total") else 1
                    report("duplicates", 5 + round(ratio * 45),
                           f"Audio metadata {p['scanned']}/{p['total']} · {p['cached']} cached",
                           p.get("current_file"))

                duplicate_scan = scan_audio_library(
                    music_dir, duplicate_db, progress_cb=duplicate_progress, full_rescan=True)
                if duplicate_scan.get("error"):
                    raise RuntimeError(duplicate_scan["error"])
                duplicate_groups = get_duplicate_groups(duplicate_db, cfg["duplicates"])

                report("album_genres", 52, "Refreshing album genre tags…")
                album_db = get_abs_path("album_genres/album_genres.sqlite3")

                def album_progress(processed, total, relative, status):
                    ratio = processed / total if total else 1
                    report("album_genres", 52 + round(ratio * 12),
                           f"Album genres {processed}/{total} · {relative}", status)

                albums = scan_genre_albums(
                    music_dir, album_db, progress_cb=album_progress, full_rescan=True)
                if albums.get("error"):
                    raise RuntimeError(albums["error"])

                catalog_db = get_abs_path("genre_collapser/catalog.sqlite3")
                report("genre_catalog", 65, "Refreshing Plex genre catalog…")
                catalog_state = genre_collapser.sync_catalog(
                    catalog_db, cfg["plex"],
                    progress=lambda message: report("genre_catalog", 66, message))

                report("plex_tracks", 72, "Refreshing the Genre Collapser track list…")
                tracks = genre_tracks.scan_tracks(
                    get_abs_path("genre_collapser/tracks.sqlite3"), cfg,
                    progress=lambda message: report("plex_tracks", 73, message))

                report("release_dates", 83, "Refreshing local release date audit…")
                rel_cfg = cfg.get("release_dates", {})
                release_db = get_abs_path(rel_cfg.get("db_path", "release_dates/release_dates.sqlite3"))

                def release_progress(info):
                    total = info.get("total", 0)
                    scanned = info.get("scanned", 0)
                    ratio = scanned / total if total else 1
                    report("release_dates", 83 + round(ratio * 14),
                           f"Release date audit {scanned}/{total} · {info.get('current_album', '')}")

                release_result = rd_audit_library_albums(
                    music_dir, release_db, backup_dir=None,
                    provider=rel_cfg.get("preferred_provider", "smart"),
                    resolve=False, apply=False, progress_cb=release_progress,
                    cross_check_original_dates=False,
                    cancel_cb=lambda: check_task_cancelled(task_id))
                release_conn = release_dates_init_db(release_db)
                rd_save_latest_scan_result(release_conn, task_id, release_result)
                release_conn.close()

                report("complete", 99, "Global library scan complete")
                result = {
                    "duplicate_files": duplicate_scan["scanned"],
                    "duplicate_groups": len(duplicate_groups),
                    "album_count": len(albums.get("albums", [])),
                    "album_cache_refreshed": albums.get("refreshed", 0),
                    "genre_count": len(catalog_state.get("genres", [])),
                    "plex_track_count": tracks["count"],
                    "local_plex_track_count": tracks["local"],
                    "release_album_count": release_result.get("total_albums", 0),
                    "release_issue_count": release_result.get("problem_count", 0),
                }
                complete_task(
                    task_id, data=result,
                    summary=(f"Refreshed {result['duplicate_files']:,} audio files, "
                             f"{result['album_count']:,} album entries, {result['genre_count']:,} Plex genres, "
                             f"{result['plex_track_count']:,} Plex tracks, and {result['release_album_count']:,} release-date audits"))
            except TaskCancelled:
                complete_task(task_id, cancelled=True, summary="Global library scan cancelled")
            except Exception as error:
                complete_task(task_id, error=str(error), summary=f"Global library scan failed: {error}")
            finally:
                for lock in reversed(acquired):
                    lock.release()
                GLOBAL_LIBRARY_SCAN_LOCK.release()

        threading.Thread(target=worker, daemon=True).start()
        return self.send_json({"ok": True, "task_id": task_id})

    def handle_start_duplicates_scan(self, body=None):
        body = body or {}
        if body.get("full_rescan"):
            return self.send_json({"error": "Use Global Full Scan to refresh all library indexes."}, 409)
        full_rescan = False
        if not DUPLICATE_SCAN_LOCK.acquire(blocking=False):
            return self.send_json({"ok": False, "error": "A duplicate scan is already running"}, 409)
        cfg = load_config()
        music_dir = cfg["music_dir"]
        db_path = get_abs_path(cfg["duplicates"]["db_path"])

        task_id = f"dup-scan-{uuid.uuid4().hex}"
        scan_label = "Duplicate Studio Full Rescan" if full_rescan else "Duplicate Audio Library Scan"
        register_task(task_id, scan_label, tool="duplicates", debug=body.get("debug", False))

        def worker():
            try:
                def on_progress(p):
                    check_task_cancelled(task_id)
                    pct = round((p["scanned"] / p["total"]) * 100) if p.get("total") else 0
                    mode = "Full rescan" if p.get("phase") == "full_rescan" else "Scanning"
                    msg = f"{mode}: {p['scanned']}/{p['total']} files ({p['cached']} cached)"
                    update_task(task_id, progress=pct, message=msg,
                                log_line=f"{p['scanned']}/{p['total']}: {p.get('current_file')}", verbose=True)

                mode = "full rescan, clearing metadata cache" if full_rescan else "incremental scan"
                update_task(task_id, message="Discovering audio files in library...",
                            log_line=f"Starting {mode} in {music_dir}")
                result = scan_audio_library(music_dir, db_path, progress_cb=on_progress, full_rescan=full_rescan)
                if "error" in result:
                    complete_task(task_id, error=result["error"], summary=f"Scan failed: {result['error']}")
                else:
                    groups = get_duplicate_groups(db_path, cfg["duplicates"])
                    pending = len([g for g in groups if not g["is_remembered"]])
                    scan_kind = "Full rescan" if full_rescan else "Scan"
                    summary = f"{scan_kind}: re-read {result['scanned']:,} tracks ({result['cached']:,} cached) • {len(groups)} duplicate group(s) ({pending} pending)"
                    complete_task(task_id, data={"scan": result, "groups_count": len(groups)}, summary=summary)
            except TaskCancelled:
                complete_task(task_id, cancelled=True)
            except Exception as e:
                complete_task(task_id, error=str(e), summary=f"Error: {e}")
            finally:
                DUPLICATE_SCAN_LOCK.release()

        threading.Thread(target=worker, daemon=True).start()
        return self.send_json({"ok": True, "task_id": task_id, "full_rescan": full_rescan})

    def handle_duplicate_delete(self, body):
        cfg = load_config()
        file_path = body.get("path")
        if not file_path:
            return self.send_json({"ok": False, "error": "No file path provided"}, 400)

        db_path = get_abs_path(cfg["duplicates"]["db_path"])
        res = delete_duplicate_file(file_path, db_path)
        return self.send_json(res)

    def handle_duplicate_keep(self, body):
        cfg = load_config()
        group_id = body.get("group_id")
        fingerprint = body.get("fingerprint")
        if not group_id or not fingerprint:
            return self.send_json({"ok": False, "error": "Missing group parameters"}, 400)

        db_path = get_abs_path(cfg["duplicates"]["db_path"])
        res = remember_keep_group(group_id, fingerprint, db_path)
        return self.send_json(res)

    def handle_duplicate_forget(self, body):
        cfg = load_config()
        group_id = body.get("group_id")
        if not group_id:
            return self.send_json({"ok": False, "error": "Missing group_id"}, 400)

        db_path = get_abs_path(cfg["duplicates"]["db_path"])
        res = forget_decision(group_id, db_path)
        return self.send_json(res)

    def handle_releasedates_ignore(self, body):
        album_dir = body.get("album_dir")
        if not album_dir:
            return self.send_json({"ok": False, "error": "Missing album folder"}, 400)
        music_root = Path(load_config()["music_dir"]).resolve()
        album_path = Path(album_dir).resolve()
        try:
            album_path.relative_to(music_root)
        except ValueError:
            return self.send_json({"ok": False, "error": "Album folder is outside the music library"}, 400)
        if not album_path.is_dir():
            return self.send_json({"ok": False, "error": "Album folder does not exist"}, 404)

        cfg = load_config()
        rel_cfg = cfg.get("release_dates", {})
        db_path = get_abs_path(rel_cfg.get("db_path", "release_dates/release_dates.sqlite3"))
        conn = release_dates_init_db(db_path)
        result = rd_ignore_release_album(
            conn, album_path, body.get("artist", ""), body.get("album", "")
        )
        conn.close()
        return self.send_json(result)

    def handle_releasedates_unignore(self, body):
        album_dir = body.get("album_dir")
        if not album_dir:
            return self.send_json({"ok": False, "error": "Missing album folder"}, 400)
        music_root = Path(load_config()["music_dir"]).resolve()
        album_path = Path(album_dir).resolve()
        try:
            album_path.relative_to(music_root)
        except ValueError:
            return self.send_json({"ok": False, "error": "Album folder is outside the music library"}, 400)

        cfg = load_config()
        rel_cfg = cfg.get("release_dates", {})
        db_path = get_abs_path(rel_cfg.get("db_path", "release_dates/release_dates.sqlite3"))
        conn = release_dates_init_db(db_path)
        result = rd_unignore_release_album(conn, album_path)
        conn.close()
        return self.send_json(result)

    def handle_releasedates_scan(self, body):
        if not RELEASE_DATES_SCAN_LOCK.acquire(blocking=False):
            return self.send_json({"error": "A release date scan is already running"}, 409)
        cfg = load_config()
        music_dir = cfg["music_dir"]
        rel_cfg = cfg.get("release_dates", {})
        db_path = get_abs_path(rel_cfg.get("db_path", "release_dates/release_dates.sqlite3"))
        provider = body.get("provider") or rel_cfg.get("preferred_provider", "smart")
        artist = body.get("artist") or None
        album = body.get("album") or None
        resolve = bool(body.get("resolve", True))
        cross_check_original_dates = bool(body.get("cross_check_original_dates", True))

        task_id = f"releasedates-scan-{int(time.time())}"
        mode_label = f"Analysis ({provider.upper()})" if resolve else "Audit Only"
        if resolve and cross_check_original_dates:
            mode_label += " • Date Cross-Check"
        register_task(task_id, f"Canonical Release Dates {mode_label}", tool="releasedates", debug=body.get("debug", False))

        def worker():
            try:
                update_task(task_id, progress=5, message="Discovering album directories...", log_line=f"Starting scan in {music_dir} (Provider: {provider})")

                def on_progress(p):
                    check_task_cancelled(task_id)
                    total = p["total"]
                    scanned = p["scanned"]
                    pct = 5 + round((scanned / total) * 90) if total else 0
                    checked = p.get("cross_checked", 0)
                    mismatches = p.get("cross_check_mismatches", 0)
                    msg = f"Auditing album {scanned}/{total}: {p.get('current_album', '')} (Found {p['problematic']} issues; {checked} dates checked, {mismatches} mismatches)"
                    update_task(task_id, progress=pct, message=msg, log_line=msg, verbose=True)

                result = rd_audit_library_albums(
                    music_dir,
                    db_path,
                    backup_dir=None,
                    provider=provider,
                    target_artist=artist,
                    target_album=album,
                    resolve=resolve,
                    apply=False,
                    progress_cb=on_progress,
                    cross_check_original_dates=cross_check_original_dates,
                    cancel_cb=lambda: check_task_cancelled(task_id),
                )
                result_conn = release_dates_init_db(db_path)
                rd_save_latest_scan_result(result_conn, task_id, result)
                result_conn.close()
                summary = f"Audited {result['total_albums']} albums • {result['problem_count']} issue(s) detected ({result['clean_albums']} clean)"
                if result.get("ignored_count"):
                    summary += f" • {result['ignored_count']} ignored"
                if cross_check_original_dates:
                    summary += f" • Cross-checked {result.get('cross_checked_count', 0)} original date(s); {result.get('cross_check_mismatch_count', 0)} mismatch(es)"
                update_task(task_id, log_line=summary)
                complete_task(task_id, data=result, summary=summary)
            except TaskCancelled:
                complete_task(task_id, cancelled=True)
            except Exception as e:
                complete_task(task_id, error=str(e), summary=f"Release dates scan failed: {e}")
            finally:
                RELEASE_DATES_SCAN_LOCK.release()

        threading.Thread(target=worker, daemon=True).start()
        return self.send_json({"ok": True, "task_id": task_id})

    def handle_releasedates_results(self):
        cfg = load_config()
        rel_cfg = cfg.get("release_dates", {})
        db_path = get_abs_path(rel_cfg.get("db_path", "release_dates/release_dates.sqlite3"))
        conn = release_dates_init_db(db_path)
        saved = rd_get_latest_scan_result(conn)
        # Migrate/recover results from job history when needed, and adopt a
        # newer completed scan if an older server version saved it only there.
        scan_entries = [
            entry for entry in get_history(limit=200, tool="releasedates")
            if entry["id"].startswith("releasedates-scan-") and entry["status"] == "completed"
        ]
        latest_entry = scan_entries[0] if scan_entries else None
        should_load_history = bool(latest_entry) and (
            not saved
            or (
                latest_entry["id"] != saved["scan_id"]
                and latest_entry.get("started_at", 0) > saved.get("saved_at", 0)
            )
        )
        if should_load_history:
            job = get_job(latest_entry["id"])
            if job and isinstance(job.get("details"), dict):
                result = job["details"]
                music_root = Path(cfg["music_dir"]).resolve()
                visible_albums = []
                hidden_count = 0
                for album in result.get("albums", []):
                    try:
                        relative = Path(album["album_dir"]).resolve().relative_to(music_root)
                    except (KeyError, ValueError):
                        hidden_count += 1
                        continue
                    if any(part.startswith(".") for part in relative.parts):
                        hidden_count += 1
                    else:
                        visible_albums.append(album)
                result["albums"] = visible_albums
                result["problem_count"] = len(visible_albums)
                result["clean_albums"] = result.get("clean_albums", 0) + hidden_count
                rd_save_latest_scan_result(conn, job["id"], result)
                saved = rd_get_latest_scan_result(conn)
        conn.close()
        if not saved:
            return self.send_json({"ok": True, "scan": None})
        return self.send_json({"ok": True, "scan": saved})

    def handle_releasedates_apply(self, body):
        cfg = load_config()
        music_dir = cfg["music_dir"]
        rel_cfg = cfg.get("release_dates", {})
        db_path = get_abs_path(rel_cfg.get("db_path", "release_dates/release_dates.sqlite3"))
        backup_dir = get_abs_path(rel_cfg.get("backup_dir", "release_dates/backups"))
        auto_refresh = body.get("auto_refresh_plex", rel_cfg.get("auto_refresh_plex", True))
        scan_id = body.get("scan_id")

        albums_to_apply = body.get("albums", [])
        if not albums_to_apply and body.get("album_dir") and body.get("canonical"):
            albums_to_apply = [{
                "album_dir": body.get("album_dir"),
                "canonical": body.get("canonical"),
                "artist": body.get("artist", ""),
            }]

        # Never write tags for rows that lack a verified canonical studio
        # album release. This also protects older clients sending every row.
        albums_to_apply = [
            item for item in albums_to_apply
            if isinstance(item, dict)
            and isinstance(item.get("canonical"), dict)
            and item["canonical"].get("canonical_date")
        ]

        if not albums_to_apply:
            return self.send_json({"ok": False, "error": "No albums have a verified studio-album match to apply"}, 400)

        task_id = f"releasedates-apply-{int(time.time())}"
        register_task(task_id, f"Apply Canonical Release Dates ({len(albums_to_apply)} albums)", tool="releasedates", debug=body.get("debug", False))

        def worker():
            conn = release_dates_init_db(db_path)
            modified_artists = set()
            applied_count = 0
            failed_count = 0
            applied_file_count = 0
            changed_file_count = 0
            applied_album_dirs = []
            failed_albums = []
            total = len(albums_to_apply)

            try:
                for i, item in enumerate(albums_to_apply):
                    check_task_cancelled(task_id)
                    ad = item["album_dir"]
                    canon = item["canonical"]
                    art = item.get("artist", "")
                    update_task(
                        task_id,
                        progress=round(((i + 1) / total) * 90),
                        message=f"Applying canonical tags to {Path(ad).name}...",
                        log_line=f"Writing tags -> {ad} (Date: {canon.get('canonical_date')}, MBID: {canon.get('release_id')})"
                    )
                    res = rd_apply_canonical_metadata(ad, canon, music_dir, backup_dir, db_conn=conn)
                    if res.get("ok"):
                        applied_count += 1
                        applied_file_count += res.get("applied_files", 0)
                        changed_file_count += res.get("changed_files", 0)
                        applied_album_dirs.append(ad)
                        update_task(task_id, log_line=f"Verified canonical tags on {res.get('applied_files', 0)} file(s); changed {res.get('changed_files', 0)} file(s) in {ad}")
                        if art:
                            modified_artists.add(art)
                        else:
                            modified_artists.add(Path(ad).parent.name)
                    else:
                        failed_count += 1
                        errors = res.get("errors") or [res.get("error") or f"Tag verification did not pass ({res.get('applied_files', 0)}/{res.get('total_files', 0)} files verified)"]
                        failed_albums.append({"album_dir": ad, "artist": art, "errors": errors})
                        for error in errors:
                            update_task(task_id, log_line=f"Tag write/verification failed: {error}")
                        if res.get("applied_files", 0):
                            modified_artists.add(art or Path(ad).parent.name)

                if auto_refresh and modified_artists:
                    pcfg = cfg.get("plex", {})
                    update_task(task_id, progress=95, message="Refreshing modified artists in Plex...", log_line="Notifying Plex of modified albums...")
                    for a in modified_artists:
                        plex_refresh_artist(pcfg.get("url", ""), pcfg.get("token", ""), pcfg.get("section_id", 5), pcfg.get("plex_root", "/data/media/music/"), a)
                        time.sleep(0.2)

                if scan_id and applied_album_dirs:
                    try:
                        removed = rd_remove_applied_albums(conn, scan_id, applied_album_dirs)
                        if removed:
                            update_task(task_id, log_line=f"Removed {removed} successfully applied album(s) from saved scan results")
                    except Exception as state_error:
                        update_task(task_id, log_line=f"Could not update saved scan results: {state_error}")

                summary = f"Applied canonical tags to {applied_count}/{total} album(s) with pre-modification backups"
                complete_task(task_id, data={"applied": applied_count, "failed": failed_count, "applied_files": applied_file_count, "changed_files": changed_file_count, "applied_album_dirs": applied_album_dirs, "failed_albums": failed_albums, "artists": list(modified_artists)}, summary=summary)
            except TaskCancelled:
                if auto_refresh and modified_artists:
                    pcfg = cfg.get("plex", {})
                    for artist_name in modified_artists:
                        try:
                            plex_refresh_artist(pcfg.get("url", ""), pcfg.get("token", ""), pcfg.get("section_id", 5), pcfg.get("plex_root", "/data/media/music/"), artist_name)
                        except Exception as refresh_error:
                            update_task(task_id, log_line=f"Plex refresh failed for {artist_name}: {refresh_error}")
                if scan_id and applied_album_dirs:
                    try:
                        rd_remove_applied_albums(conn, scan_id, applied_album_dirs)
                    except Exception as state_error:
                        update_task(task_id, log_line=f"Could not update saved scan results after partial apply: {state_error}")
                partial_data = {"applied": applied_count, "failed": failed_count, "applied_files": applied_file_count,
                                "changed_files": changed_file_count, "applied_album_dirs": applied_album_dirs,
                                "failed_albums": failed_albums, "artists": list(modified_artists)}
                complete_task(task_id, data=partial_data, cancelled=True,
                              summary=f"Cancelled after applying {applied_count}/{total} album(s); completed writes were verified and backed up")
            except Exception as e:
                complete_task(task_id, error=str(e), summary=f"Error applying canonical tags: {e}")
            finally:
                conn.close()

        threading.Thread(target=worker, daemon=True).start()
        return self.send_json({"ok": True, "task_id": task_id})

    def handle_releasedates_restore(self, body):
        cfg = load_config()
        rel_cfg = cfg.get("release_dates", {})
        db_path = get_abs_path(rel_cfg.get("db_path", "release_dates/release_dates.sqlite3"))
        album_dir = body.get("album_dir")
        if not album_dir:
            return self.send_json({"ok": False, "error": "No album_dir specified"}, 400)

        conn = release_dates_init_db(db_path)
        res = rd_restore_album_backups(album_dir, conn)
        if res.get("ok"):
            artist_name = Path(album_dir).parent.name
            pcfg = cfg.get("plex", {})
            plex_refresh_artist(pcfg.get("url", ""), pcfg.get("token", ""), pcfg.get("section_id", 5), pcfg.get("plex_root", "/data/media/music/"), artist_name)
        return self.send_json(res)

    def handle_sidecars_scan(self, body=None):
        body = body or {}
        cfg = load_config()
        music_dir = cfg["music_dir"]

        task_id = f"sidecar-scan-{int(time.time())}"
        register_task(task_id, "Orphan Sidecar Scan", tool="sidecars", debug=body.get("debug", False))

        def worker():
            try:
                update_task(task_id, progress=1, message="Discovering sidecars…", log_line=f"Starting sidecar scan in {music_dir}")

                def on_progress(p):
                    check_task_cancelled(task_id)
                    total = p["total"]
                    scanned = p["scanned"]
                    fraction = scanned / total if total else 1
                    progress = 5 + round(fraction * 90)
                    message = f"Checking sidecars in folder {scanned}/{total}…"
                    update_task(
                        task_id,
                        progress=progress,
                        message=message,
                        log_line=message,
                        verbose=True,
                    )

                res = scan_orphaned_sidecars(music_dir, progress_cb=on_progress)
                if "error" in res:
                    complete_task(task_id, error=res["error"], summary=f"Orphan scan failed: {res['error']}")
                else:
                    summary = f"Found {len(res['orphans'])} orphaned sidecar file(s)"
                    update_task(task_id, log_line=summary)
                    complete_task(task_id, data=res, summary=summary)
            except TaskCancelled:
                complete_task(task_id, cancelled=True)
            except Exception as e:
                complete_task(task_id, error=str(e), summary=f"Error: {e}")

        threading.Thread(target=worker, daemon=True).start()
        return self.send_json({"ok": True, "task_id": task_id})

    def handle_empty_directories_scan(self, body=None):
        body = body or {}
        music_dir = load_config()["music_dir"]
        task_id = f"sidecar-empty-scan-{uuid.uuid4().hex}"
        register_task(task_id, "Empty Folder Scan", tool="sidecars", debug=body.get("debug", False))

        def worker():
            try:
                update_task(task_id, progress=1, message="Checking for empty folders…",
                            log_line=f"Scanning empty folders under {music_dir}")

                def on_progress(info):
                    check_task_cancelled(task_id)
                    total = info["total"]
                    scanned = info["scanned"]
                    ratio = scanned / total if total else 1
                    message = f"Checking folders for emptiness {scanned}/{total}…"
                    update_task(task_id, progress=round(ratio * 95), message=message,
                                log_line=message, verbose=True)

                result = scan_empty_directories(music_dir, progress_cb=on_progress)
                if result.get("error"):
                    complete_task(task_id, error=result["error"], summary=f"Empty folder scan failed: {result['error']}")
                else:
                    count = len(result["empty_dirs"])
                    complete_task(task_id, data=result, summary=f"Found {count} empty folder(s)")
            except TaskCancelled:
                complete_task(task_id, cancelled=True, summary="Empty folder scan cancelled")
            except Exception as error:
                complete_task(task_id, error=str(error), summary=f"Empty folder scan failed: {error}")

        threading.Thread(target=worker, daemon=True).start()
        return self.send_json({"ok": True, "task_id": task_id})

    def handle_sidecars_delete(self, body):
        files = body.get("paths", [])
        if not files:
            return self.send_json({"ok": False, "error": "No files selected"}, 400)
        res = delete_files(files)
        return self.send_json({"ok": True, "deleted": res["deleted"], "errors": res["errors"]})

    def handle_sidecars_delete_dirs(self, body):
        dirs = body.get("dirs", [])
        if not dirs:
            return self.send_json({"ok": False, "error": "No directories selected"}, 400)
        res = delete_empty_directories(dirs)
        return self.send_json({"ok": True, "deleted": res["deleted"], "errors": res["errors"]})

    def _audioid_resolve_path(self, raw_path):
        music_root = Path(load_config().get("music_dir", "")).expanduser().resolve()
        if not music_root.is_dir():
            return None, music_root, "Music directory not found: " + str(music_root)
        try:
            path = Path(raw_path).expanduser().resolve()
            path.relative_to(music_root)
        except (TypeError, ValueError, OSError):
            return None, music_root, "Audio file is outside the configured music folder"
        return path, music_root, None

    def handle_audioid_files(self):
        music_root = Path(load_config().get("music_dir", "")).expanduser().resolve()
        if not music_root.is_dir():
            return self.send_json({"ok": False, "error": "Music directory not found: " + str(music_root)}, 400)
        supported = {".flac", ".mp3", ".m4a"}
        try:
            files = sorted(
                str(path) for path in music_root.rglob("*")
                if path.is_file() and path.suffix.lower() in supported
            )
        except OSError as error:
            return self.send_json({"ok": False, "error": f"Could not read music directory: {error}"}, 500)
        return self.send_json({"ok": True, "files": files})

    def handle_audioid_identify(self, body):
        path, _, error = self._audioid_resolve_path(body.get("path"))
        if error:
            return self.send_json({"ok": False, "error": error}, 400)
        if not path.is_file():
            return self.send_json({"ok": False, "error": "Audio file not found"}, 404)
        result = identify_with_shazam(path)
        if not result.get("ok"):
            return self.send_json(result, 400)
        matches = result.get("matches", [])
        current_tags, _ = extract_audio_tags(path)
        differences = compare_tags(current_tags, matches[0].get("tags", {})) if matches else []
        return self.send_json({"ok": True, "matches": matches, "differences": differences})

    def handle_audioid_apply_tags(self, body):
        path, music_root, error = self._audioid_resolve_path(body.get("path"))
        if error:
            return self.send_json({"ok": False, "error": error}, 400)
        if not path.is_file():
            return self.send_json({"ok": False, "error": "Audio file not found"}, 404)
        result = apply_identified_tags(
            path, body.get("tags", {}), music_root,
            get_abs_path("audio_identification/backups"),
            clear_other_tags=bool(body.get("clear_other_tags", False)),
        )
        return self.send_json(result, 200 if result.get("ok") else 400)

    def handle_audioid_restore_tags(self, body):
        path, _, error = self._audioid_resolve_path(body.get("path"))
        if error:
            return self.send_json({"ok": False, "error": error}, 400)
        if not path.is_file():
            return self.send_json({"ok": False, "error": "Audio file not found"}, 404)
        backup_root = Path(get_abs_path("audio_identification/backups")).resolve()
        try:
            backup_path = Path(body.get("backup_path", "")).resolve()
            backup_path.relative_to(backup_root)
        except (TypeError, ValueError, OSError):
            return self.send_json({"ok": False, "error": "Backup path is invalid"}, 400)
        if not restore_file_tags(path, backup_path):
            return self.send_json({"ok": False, "error": "Could not restore the saved tags"}, 400)
        return self.send_json({"ok": True})

    def handle_plex_refresh_full(self):
        cfg = load_config()
        pcfg = cfg["plex"]
        job_id = f"plex-full-{int(time.time())}"
        record_job_start(job_id, "plex_full", "Full Plex Music Refresh")
        res = plex_refresh_full(pcfg["url"], pcfg["token"], pcfg["section_id"])
        if res.get("ok"):
            summary = "Full music library refresh initiated successfully on Plex"
            record_job_finish(job_id, "completed", summary, details=res, logs=["Plex HTTP 200: Full library refresh initiated"])
        else:
            summary = f"Plex full refresh failed: {res.get('error')}"
            record_job_finish(job_id, "error", summary, details=res, logs=[f"Plex error: {res.get('error')}"])
        return self.send_json(res)

    def handle_plex_refresh_recent(self, body):
        cfg = load_config()
        pcfg = cfg["plex"]
        minutes = int(body.get("minutes") or pcfg.get("recent_minutes", 30))
        host_root = pcfg.get("host_root", cfg["music_dir"])
        plex_root = pcfg.get("plex_root", "/data/media/music/")

        task_id = f"plex-recent-{int(time.time())}"
        register_task(task_id, f"Plex Incremental Refresh (Last {minutes}m)", tool="plex_recent", debug=body.get("debug", False))

        def worker():
            try:
                update_task(task_id, progress=10, message="Searching for recently modified music files...")
                artists = scan_recent_modified_artists(host_root, minutes)
                if not artists:
                    summary = f"No music modified in last {minutes} minutes"
                    complete_task(task_id, data={"message": "No recently modified artists found."}, summary=summary)
                    return

                total = len(artists)
                refreshed = []
                for i, art in enumerate(artists):
                    check_task_cancelled(task_id)
                    update_task(task_id, progress=round(((i + 1) / total) * 100),
                                message=f"Refreshing Plex path for: {art}",
                                log_line=f"Plex refresh -> {art}", verbose=True)
                    r = plex_refresh_artist(pcfg["url"], pcfg["token"], pcfg["section_id"], plex_root, art)
                    refreshed.append(r)
                    time.sleep(0.3)

                summary = f"Refreshed {total} recently modified artist folder(s) in Plex"
                complete_task(task_id, data={"refreshed": refreshed, "total": total}, summary=summary)
            except TaskCancelled:
                complete_task(task_id, cancelled=True)
            except Exception as e:
                complete_task(task_id, error=str(e), summary=f"Error: {e}")
            except Exception as e:
                complete_task(task_id, error=str(e))

        threading.Thread(target=worker, daemon=True).start()
        return self.send_json({"ok": True, "task_id": task_id})

    def handle_stream_audio(self, query):
        """Audio streaming endpoint supporting byte-range requests for seamless preview."""
        path_list = query.get("path")
        if not path_list:
            return self.send_json({"error": "No path specified"}, 400)
        music_dir = Path(load_config().get("music_dir", "")).resolve()
        file_path = Path(path_list[0]).resolve()
        try:
            file_path.relative_to(music_dir)
        except ValueError:
            return self.send_json({"error": "Audio file is outside the configured music folder"}, 403)
        if not file_path.is_file():
            return self.send_json({"error": "File not found"}, 404)

        mime, _ = mimetypes.guess_type(str(file_path))
        if not mime:
            ext = file_path.suffix.lower()
            if ext == ".flac":
                mime = "audio/flac"
            elif ext == ".mp3":
                mime = "audio/mpeg"
            elif ext == ".m4a":
                mime = "audio/mp4"
            elif ext == ".ogg" or ext == ".opus":
                mime = "audio/ogg"
            else:
                mime = "application/octet-stream"

        file_size = file_path.stat().st_size
        range_header = self.headers.get("Range")

        try:
            if range_header:
                # Handle byte range
                parts = range_header.replace("bytes=", "").split("-")
                start = int(parts[0]) if parts[0] else 0
                end = int(parts[1]) if len(parts) > 1 and parts[1] else file_size - 1
                length = end - start + 1

                self.send_response(206)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                self.send_header("Content-Length", str(length))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()

                with open(file_path, "rb") as f:
                    f.seek(start)
                    self.wfile.write(f.read(length))
            else:
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(file_size))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()

                with open(file_path, "rb") as f:
                    shutil.copyfileobj(f, self.wfile)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def serve_file(self, file_path, content_type=None):
        fp = Path(file_path)
        if not fp.is_file():
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"404 Not Found")
            return

        if not content_type:
            content_type, _ = mimetypes.guess_type(str(fp))
            if not content_type:
                content_type = "application/octet-stream"

        try:
            with open(fp, "rb") as f:
                content = f.read()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
        except Exception as e:
            self.send_response(500)
            self.end_headers()
            self.wfile.write(str(e).encode())


def run_server():
    cfg = load_config()
    host = os.environ.get("PLEXAMP_HOST", cfg["server"].get("host", "127.0.0.1"))
    port = int(os.environ.get("PLEXAMP_PORT", cfg["server"].get("port", 8484)))

    server_address = (host, port)
    httpd = ThreadingHTTPServer(server_address, AppRequestHandler)
    threading.Thread(target=schedule_runner, daemon=True, name="job-scheduler").start()
    print(f"\n=======================================================")
    print(f"  Plexamp Music Manager - Running")
    print(f"  URL: http://{host}:{port}")
    print(f"=======================================================\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
        httpd.server_close()


def restart_application():
    """Replace this process with a fresh server process, keeping its PID."""
    os.chdir(BASE_DIR)
    os.execv(sys.executable, [sys.executable, str(BASE_DIR / "app.py")])


if __name__ == "__main__":
    run_server()
