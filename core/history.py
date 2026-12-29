import json
import sqlite3
import time
import uuid
from datetime import datetime
from core.config import get_abs_path

HISTORY_DB_PATH = get_abs_path("history.sqlite3")


def get_db():
    HISTORY_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(HISTORY_DB_PATH), timeout=30)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS job_history (
        id TEXT PRIMARY KEY,
        tool TEXT NOT NULL,
        tool_name TEXT NOT NULL,
        started_at REAL NOT NULL,
        completed_at REAL,
        duration_seconds REAL,
        status TEXT NOT NULL,
        summary TEXT,
        details_json TEXT,
        logs TEXT
    );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_job_tool ON job_history(tool);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_job_started ON job_history(started_at DESC);")
    conn.execute("""
    CREATE TABLE IF NOT EXISTS job_schedules (
        id TEXT PRIMARY KEY,
        tool TEXT NOT NULL,
        interval_minutes INTEGER NOT NULL,
        options_json TEXT NOT NULL DEFAULT '{}',
        debug INTEGER NOT NULL DEFAULT 0,
        enabled INTEGER NOT NULL DEFAULT 1,
        created_at REAL NOT NULL,
        next_run REAL NOT NULL,
        last_run REAL,
        last_task_id TEXT,
        last_error TEXT
    );
    """)
    conn.commit()
    return conn


def record_job_start(job_id, tool, tool_name, started_at=None):
    if started_at is None:
        started_at = time.time()
    conn = get_db()
    conn.execute(
        """
        INSERT OR REPLACE INTO job_history
            (id, tool, tool_name, started_at, status, summary, logs)
        VALUES (?, ?, ?, ?, 'running', 'Job in progress...', '')
        """,
        (job_id, tool, tool_name, started_at)
    )
    conn.commit()
    conn.close()


def record_job_finish(job_id, status, summary, details=None, logs=None, completed_at=None):
    if completed_at is None:
        completed_at = time.time()
    
    conn = get_db()
    row = conn.execute("SELECT started_at FROM job_history WHERE id = ?", (job_id,)).fetchone()
    started_at = row[0] if row else completed_at
    duration = max(0.0, round(completed_at - started_at, 2))

    details_json = json.dumps(details) if details else None
    logs_str = "\n".join(logs) if isinstance(logs, list) else (str(logs) if logs else "")

    conn.execute(
        """
        UPDATE job_history
        SET completed_at = ?,
            duration_seconds = ?,
            status = ?,
            summary = ?,
            details_json = ?,
            logs = ?
        WHERE id = ?
        """,
        (completed_at, duration, status, summary, details_json, logs_str, job_id)
    )
    conn.commit()
    conn.close()


def get_last_runs():
    """
    Get the most recent run for each tool.
    Returns a dictionary keyed by tool name.
    """
    conn = get_db()
    cursor = conn.execute("""
        SELECT j.tool, j.tool_name, j.id, j.started_at, j.completed_at,
               j.duration_seconds, j.status, j.summary
        FROM job_history j
        INNER JOIN (
            SELECT tool, MAX(started_at) as max_started
            FROM job_history
            GROUP BY tool
        ) latest ON j.tool = latest.tool AND j.started_at = latest.max_started
    """)
    rows = cursor.fetchall()
    conn.close()

    result = {}
    for r in rows:
        tool_key = r[0]
        result[tool_key] = {
            "tool": r[0],
            "tool_name": r[1],
            "id": r[2],
            "started_at": r[3],
            "started_iso": datetime.fromtimestamp(r[3]).strftime("%Y-%m-%d %H:%M:%S") if r[3] else None,
            "completed_at": r[4],
            "completed_iso": datetime.fromtimestamp(r[4]).strftime("%Y-%m-%d %H:%M:%S") if r[4] else None,
            "duration_seconds": r[5],
            "status": r[6],
            "summary": r[7],
        }
    return result


def get_history(limit=100, tool=None):
    """Get overall history list ordered by most recent first."""
    conn = get_db()
    if tool:
        cursor = conn.execute(
            """
            SELECT id, tool, tool_name, started_at, completed_at,
                   duration_seconds, status, summary
            FROM job_history
            WHERE tool = ?
            ORDER BY started_at DESC
            LIMIT ?
            """,
            (tool, limit)
        )
    else:
        cursor = conn.execute(
            """
            SELECT id, tool, tool_name, started_at, completed_at,
                   duration_seconds, status, summary
            FROM job_history
            ORDER BY started_at DESC
            LIMIT ?
            """,
            (limit,)
        )

    rows = cursor.fetchall()
    conn.close()

    history = []
    for r in rows:
        history.append({
            "id": r[0],
            "tool": r[1],
            "tool_name": r[2],
            "started_at": r[3],
            "started_iso": datetime.fromtimestamp(r[3]).strftime("%Y-%m-%d %H:%M:%S") if r[3] else None,
            "completed_at": r[4],
            "completed_iso": datetime.fromtimestamp(r[4]).strftime("%Y-%m-%d %H:%M:%S") if r[4] else None,
            "duration_seconds": r[5],
            "status": r[6],
            "summary": r[7] or "No summary",
        })
    return history


def get_job(job_id):
    """Get single job record including logs and details."""
    conn = get_db()
    row = conn.execute(
        """
        SELECT id, tool, tool_name, started_at, completed_at,
               duration_seconds, status, summary, details_json, logs
        FROM job_history
        WHERE id = ?
        """,
        (job_id,)
    ).fetchone()
    conn.close()

    if not row:
        return None

    details = None
    if row[8]:
        try:
            details = json.loads(row[8])
        except Exception:
            details = None

    return {
        "id": row[0],
        "tool": row[1],
        "tool_name": row[2],
        "started_at": row[3],
        "started_iso": datetime.fromtimestamp(row[3]).strftime("%Y-%m-%d %H:%M:%S") if row[3] else None,
        "completed_at": row[4],
        "completed_iso": datetime.fromtimestamp(row[4]).strftime("%Y-%m-%d %H:%M:%S") if row[4] else None,
        "duration_seconds": row[5],
        "status": row[6],
        "summary": row[7],
        "details": details,
        "logs": row[9] or "",
    }


def update_job_details(job_id, details):
    """Replace the persisted details for a completed job."""
    conn = get_db()
    cursor = conn.execute(
        "UPDATE job_history SET details_json = ? WHERE id = ?",
        (json.dumps(details) if details is not None else None, job_id),
    )
    conn.commit()
    updated = cursor.rowcount > 0
    conn.close()
    return updated


def clear_history(tool=None):
    """Clear all or tool-specific job history."""
    conn = get_db()
    if tool:
        conn.execute("DELETE FROM job_history WHERE tool = ?", (tool,))
    else:
        conn.execute("DELETE FROM job_history")
    conn.commit()
    conn.close()
    return True


def list_schedules():
    conn = get_db()
    rows = conn.execute(
        "SELECT id, tool, interval_minutes, options_json, debug, enabled, created_at, next_run, last_run, last_task_id, last_error, (SELECT status FROM job_history WHERE id=last_task_id) FROM job_schedules ORDER BY created_at"
    ).fetchall()
    conn.close()
    schedules = []
    for row in rows:
        try:
            options = json.loads(row[3] or "{}")
        except Exception:
            options = {}
        schedules.append({
            "id": row[0], "tool": row[1], "interval_minutes": row[2],
            "options": options, "debug": bool(row[4]), "enabled": bool(row[5]),
            "created_at": row[6], "next_run": row[7], "last_run": row[8],
            "last_task_id": row[9], "last_error": row[10], "last_status": row[11],
        })
    return schedules


def next_time(now, minutes, options):
    from datetime import timezone
    from croniter import croniter
    expression = options.get("cron", "")
    if not expression:
        return now + minutes * 60
    if len(expression) > 128 or len(expression.split()) != 5:
        raise ValueError("Use five cron fields in UTC")
    try:
        return croniter(expression, datetime.fromtimestamp(now, timezone.utc),
                        max_years_between_matches=8).get_next(float)
    except (ValueError, KeyError, OverflowError) as exc:
        raise ValueError("Invalid cron expression or no matching date") from exc


def create_schedule(tool, interval_minutes, options=None, debug=False, existing=None):
    schedule_id = existing or str(uuid.uuid4())
    now = time.time()
    due = next_time(now, interval_minutes, options or {})
    if existing:
        conn = get_db()
        with conn:
            updated = conn.execute("""UPDATE job_schedules SET tool=?, interval_minutes=?, options_json=?,
                debug=?, next_run=?, last_error=NULL WHERE id=?""",
                (tool, interval_minutes, json.dumps(options), int(debug), due, existing))
        conn.close()
        if not updated.rowcount:
            raise ValueError("Schedule not found")
        return existing
    conn = get_db()
    conn.execute(
        "INSERT INTO job_schedules (id, tool, interval_minutes, options_json, debug, enabled, created_at, next_run) VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
        (schedule_id, tool, interval_minutes, json.dumps(options or {}), int(bool(debug)), now, due),
    )
    conn.commit()
    conn.close()
    return schedule_id


def set_schedule_enabled(schedule_id, enabled):
    conn = get_db()
    row = conn.execute("SELECT interval_minutes,options_json FROM job_schedules WHERE id = ?", (schedule_id,)).fetchone()
    if not row:
        conn.close()
        return False
    now = time.time()
    next_run = next_time(now, row[0], json.loads(row[1] or "{}"))
    conn.execute(
        "UPDATE job_schedules SET enabled = ?, next_run = ? WHERE id = ?",
        (int(bool(enabled)), next_run, schedule_id),
    )
    conn.commit()
    conn.close()
    return True


def delete_schedule(schedule_id):
    conn = get_db()
    cursor = conn.execute("DELETE FROM job_schedules WHERE id = ?", (schedule_id,))
    conn.commit()
    deleted = cursor.rowcount > 0
    conn.close()
    return deleted


def get_due_schedules(now=None):
    conn = get_db()
    rows = conn.execute(
        "SELECT id, tool, interval_minutes, options_json, debug, enabled, created_at, next_run, last_run, last_task_id, last_error FROM job_schedules WHERE enabled = 1 AND next_run <= ?",
        (now or time.time(),),
    ).fetchall()
    conn.close()
    due_ids = [row[0] for row in rows]
    if not due_ids:
        return []
    return [schedule for schedule in list_schedules() if schedule["id"] in due_ids]


def update_schedule_attempt(schedule_id, task_id=None, error=None, now=None, retry_seconds=None, manual=False):
    now = now or time.time()
    conn = get_db()
    row = conn.execute("SELECT interval_minutes,options_json FROM job_schedules WHERE id = ?", (schedule_id,)).fetchone()
    if row and manual:
        conn.execute("UPDATE job_schedules SET last_run=?, last_task_id=?, last_error=NULL WHERE id=?",
                     (now, task_id, schedule_id))
        conn.commit()
    elif row and retry_seconds:
        conn.execute("UPDATE job_schedules SET last_error=?, next_run=? WHERE id=?",
                     (error, now + retry_seconds, schedule_id))
        conn.commit()
    elif row:
        next_run = next_time(now, row[0], json.loads(row[1] or "{}"))
        conn.execute(
            "UPDATE job_schedules SET last_run = ?, last_task_id = ?, last_error = ?, next_run = ? WHERE id = ?",
            (now, task_id, error, next_run, schedule_id),
        )
        conn.commit()
    conn.close()
