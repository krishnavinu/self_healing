"""SQLite audit log of healing actions."""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from policy import Action


def _iso(moment: float | None) -> str:
    if moment is None:
        return datetime.now(timezone.utc).isoformat()
    return datetime.fromtimestamp(moment, timezone.utc).isoformat()


class ActionStore:
    def __init__(self, path: str) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                kind TEXT NOT NULL,
                service TEXT,
                instance TEXT,
                detail TEXT,
                replicas INTEGER
            )
            """
        )
        self.conn.commit()

    def add(self, action: Action, moment: float | None = None) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO actions (ts, kind, service, instance, detail, replicas)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    _iso(moment),
                    action.kind,
                    action.service,
                    action.instance,
                    action.detail,
                    action.replicas,
                ),
            )
            self.conn.commit()

    def recent(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, ts, kind, service, instance, detail, replicas "
                "FROM actions ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]
