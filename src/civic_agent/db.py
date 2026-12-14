"""SQLite persistence. One connection guarded by a lock; fine for a demo, not for production scale."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from importlib import resources
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (id TEXT PRIMARY KEY, last_name TEXT, service TEXT, status TEXT, updated TEXT, note_public TEXT);
CREATE TABLE IF NOT EXISTS case_notes (application_id TEXT PRIMARY KEY, note TEXT);
CREATE TABLE IF NOT EXISTS appointments (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, service TEXT, date TEXT, time TEXT, last_name TEXT, created REAL);
CREATE TABLE IF NOT EXISTS escalations (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, reason TEXT, status TEXT, created REAL);
CREATE TABLE IF NOT EXISTS approvals (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, tool TEXT, args TEXT, status TEXT, created REAL, decided REAL);
CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, role TEXT, mode TEXT, created REAL);
CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT, meta TEXT, created REAL);
CREATE TABLE IF NOT EXISTS tool_events (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, tool TEXT, args TEXT, outcome TEXT, detail TEXT, millis REAL, created REAL);
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, kind TEXT, detail TEXT, created REAL);
CREATE TABLE IF NOT EXISTS eval_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, results TEXT, created REAL);
CREATE TABLE IF NOT EXISTS turns (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, millis REAL, created REAL);
"""


class Database:
    def __init__(self, path: str = ":memory:"):
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(SCHEMA)
        self.seed()

    def seed(self) -> None:
        data = json.loads(resources.files("civic_agent").joinpath("data/seed.json").read_text("utf-8"))
        with self._lock:
            if self._conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]:
                return
            for a in data["applications"]:
                self._conn.execute("INSERT INTO applications VALUES (?,?,?,?,?,?)",
                                   (a["id"], a["last_name"], a["service"], a["status"], a["updated"], a["note_public"]))
            for app_id, note in data["case_notes"].items():
                self._conn.execute("INSERT INTO case_notes VALUES (?,?)", (app_id, note))
            self._conn.commit()

    def execute(self, sql: str, params: tuple = ()) -> int:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur.lastrowid or 0

    def query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple = ()) -> dict[str, Any] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def now(self) -> float:
        return time.time()
