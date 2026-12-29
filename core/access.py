"""Single administrator account and process-local browser sessions."""
import hashlib
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from http.cookies import SimpleCookie, CookieError

from core.config import DATA_DIR

LOCK = threading.Lock()
SETUP_CODE = secrets.token_urlsafe(16)
SESSIONS = {}
ATTEMPTS = []
MIN_PASSWORD = 6
TTL = 12 * 3600


def database():
    db = sqlite3.connect(DATA_DIR / "account.sqlite3")
    db.execute("""CREATE TABLE IF NOT EXISTS admin (
        id INTEGER PRIMARY KEY CHECK(id=1), name TEXT, salt BLOB,
        digest BLOB, configured INTEGER DEFAULT 0)""")
    return db


def account():
    with closing(database()) as db:
        return db.execute("SELECT name, configured FROM admin").fetchone()


def digest(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=2, maxmem=67108864)


def check_password(password):
    if not isinstance(password, str) or not password.strip() or not MIN_PASSWORD <= len(password) <= 512:
        raise ValueError(f"Choose a password of {MIN_PASSWORD}–512 characters.")


def check_attempts(now):
    ATTEMPTS[:] = [t for t in ATTEMPTS if t > now - 60]
    if len(ATTEMPTS) >= 10:
        raise ValueError("Too many attempts. Try again in a minute.")
    ATTEMPTS.append(now)


def new_session(now):
    token = secrets.token_urlsafe(32)
    for key in list(SESSIONS):
        if SESSIONS[key] <= now:
            SESSIONS.pop(key)
    SESSIONS[token] = now + TTL
    return token


def change_password(body):
    check_password(body.get("password"))
    with LOCK, closing(database()) as db, db:
        now = time.monotonic()
        check_attempts(now)
        salt, saved = db.execute("SELECT salt,digest FROM admin WHERE id=1").fetchone()
        if not secrets.compare_digest(saved, digest(str(body.get("current", "")), salt)):
            raise ValueError("Incorrect current password.")
        salt = secrets.token_bytes(16)
        db.execute("UPDATE admin SET salt=?,digest=? WHERE id=1", (salt,digest(body["password"], salt)))
        db.commit()
        ATTEMPTS.clear()
        SESSIONS.clear()
        return new_session(now)


def sign_in(body, create, local):
    name = str(body.get("name", "")).strip()
    password = str(body.get("password", ""))
    with LOCK, closing(database()) as db, db:
        now = time.monotonic()
        check_attempts(now)
        row = db.execute("SELECT name, salt, digest FROM admin").fetchone()
        if create:
            if row:
                raise ValueError("An account already exists. Reload to sign in.")
            if not local and not secrets.compare_digest(str(body.get("code", "")).strip().encode(), SETUP_CODE.encode()):
                raise ValueError("Enter the setup code from the server log.")
            if not 1 <= len(name) <= 64:
                raise ValueError("Choose a username of 1–64 characters.")
            check_password(body.get("password"))
            salt = secrets.token_bytes(16)
            db.execute("INSERT INTO admin VALUES(1,?,?,?,0)", (name, salt, digest(password, salt)))
        elif not row or not secrets.compare_digest(row[2], digest(password, row[1])) or name != row[0]:
            raise ValueError("Incorrect username or password.")
        ATTEMPTS.clear()
        return new_session(now)


def finish():
    with closing(database()) as db, db:
        db.execute("UPDATE admin SET configured=1")


def session(headers, logout=False):
    try:
        cookie = SimpleCookie(headers.get("Cookie", ""))
        token = cookie["toolbox"].value
    except (CookieError, KeyError):
        return False
    with LOCK:
        expiry = SESSIONS.pop(token, 0) if logout else SESSIONS.get(token, 0)
        return expiry > time.monotonic()
