"""Settings (config.json) and everything that has to survive a restart (state.db)."""
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

DEFAULTS = {
    "name": "claude-manager",  # of the container, its network and its volume
    "environment": None,       # folder with your own Dockerfile (FROM claude-manager)
    "docker_args": ["--security-opt=no-new-privileges"],
    "claude_args": [],
    "timeout_minutes": 90,
    "new_session_at": "04:00",  # None: only on /new
    "end_of_session_prompt": "This conversation ends now. Save what you will need later.",
    "allow": {"telegram": True, "timer": True},  # where Claude may send to. Everything else is forbidden
    "telegram": None,          # {"token", "user"}
}


def clean(name):
    """File names from outside must not point to other folders."""
    return re.sub(r"[^\w.\- ]", "_", os.path.basename(name)).lstrip(".")[-100:] or "file"


class Store:
    def __init__(self, folder=None):
        self.dir = Path(folder or os.environ.get("CLAUDE_MANAGER_DIR") or Path.home() / ".claude-manager")
        self.files, self.run = self.dir / "files", self.dir / "run"
        for d in (self.dir, self.files, self.run):
            d.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock, self.depth = threading.RLock(), 0
        self.db = sqlite3.connect(self.dir / "state.db", check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS timers (id INTEGER PRIMARY KEY AUTOINCREMENT, due TEXT, message TEXT, since REAL);
            CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, sender TEXT, content TEXT, files TEXT,
                created REAL, started INTEGER DEFAULT 0, attempts INTEGER DEFAULT 0, not_before REAL DEFAULT 0);""")

    # --- settings: read every time, so that changes count at once ---

    @property
    def config(self):
        try:
            saved = json.loads((self.dir / "config.json").read_text())
        except FileNotFoundError:
            saved = {}
        return {**DEFAULTS, **saved, "allow": {**DEFAULTS["allow"], **saved.get("allow", {})}}

    def save_config(self, config):
        new = self.dir / "config.json.new"
        with open(new, "w", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
        os.replace(new, self.dir / "config.json")

    # --- state ---

    @contextmanager
    def tx(self):
        """All changes inside happen together or not at all. Can be nested."""
        with self.lock:
            if not self.depth:
                self.db.execute("BEGIN IMMEDIATE")
            self.depth += 1
            try:
                yield self.db
            except BaseException:
                self.depth -= 1
                if not self.depth:
                    self.db.execute("ROLLBACK")
                raise
            self.depth -= 1
            if not self.depth:
                self.db.execute("COMMIT")

    def get(self, key, default=None):
        with self.lock:
            row = self.db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key, value):
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (key, json.dumps(value)))

    # --- waiting messages ---

    def add_event(self, source, content, sender="", files=()):
        """files: pairs of name and bytes."""
        paths = []
        for name, data in files:
            path = self.files / f"{uuid.uuid4().hex[:8]}-{clean(name)}"
            path.write_bytes(data)
            paths.append(path.name)
        with self.tx() as db:
            db.execute("INSERT INTO events (source, sender, content, files, created) VALUES (?, ?, ?, ?, ?)",
                       (source, sender, content, json.dumps(paths), time.time()))

    def next_event(self):
        with self.tx() as db:
            row = db.execute("SELECT * FROM events WHERE not_before <= ? ORDER BY id LIMIT 1", (time.time(),)).fetchone()
            if row:
                db.execute("UPDATE events SET started=1 WHERE id=?", (row["id"],))
        return row and {**dict(row), "files": json.loads(row["files"])}

    def retry_event(self, event, seconds):
        with self.tx() as db:
            db.execute("UPDATE events SET attempts=attempts+1, not_before=? WHERE id=?", (time.time() + seconds, event["id"]))

    def finish_event(self, event):
        with self.tx() as db:
            db.execute("DELETE FROM events WHERE id=?", (event["id"],))
        for name in event["files"]:
            (self.files / name).unlink(missing_ok=True)

    def waiting(self):
        with self.lock:
            return self.db.execute("SELECT count(*) FROM events").fetchone()[0]
