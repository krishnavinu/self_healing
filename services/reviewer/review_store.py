"""SQLite log of reviews, GitHub activity, and pipeline runs."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ReviewStore:
    def __init__(self, path: str) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                title TEXT,
                risk_score REAL,
                risk_level TEXT,
                summary TEXT,
                llm_summary TEXT,
                comments_json TEXT,
                features_json TEXT
            );
            CREATE TABLE IF NOT EXISTS activity (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT,
                source TEXT,
                event TEXT,
                actor TEXT,
                title TEXT,
                url TEXT
            );
            CREATE TABLE IF NOT EXISTS pipelines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT,
                name TEXT,
                status TEXT,
                conclusion TEXT,
                branch TEXT,
                url TEXT UNIQUE,
                source TEXT
            );
            """
        )
        self.conn.commit()

    def add_review(self, review: dict, llm_summary: str | None = None) -> dict:
        moment = now_iso()
        with self._lock:
            cursor = self.conn.execute(
                """
                INSERT INTO reviews
                    (ts, title, risk_score, risk_level, summary, llm_summary, comments_json, features_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    moment,
                    review.get("title", ""),
                    review.get("risk_score"),
                    review.get("risk_level"),
                    review.get("summary"),
                    llm_summary,
                    json.dumps(review.get("comments", [])),
                    json.dumps(review.get("features", {})),
                ),
            )
            self.conn.commit()
            review_id = cursor.lastrowid
        return self.get_review(review_id)

    def get_review(self, review_id: int) -> dict:
        with self._lock:
            row = self.conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        return _review_row(row) if row else {}

    def list_reviews(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM reviews ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [_review_row(row) for row in rows]

    def add_activity(self, item: dict) -> None:
        if not item:
            return
        with self._lock:
            existing = self.conn.execute(
                """
                SELECT id FROM activity
                WHERE event = ? AND actor = ? AND title = ? AND ts = ?
                """,
                (item.get("event"), item.get("actor"), item.get("title"), item.get("ts")),
            ).fetchone()
            if existing:
                return
            self.conn.execute(
                """
                INSERT INTO activity (ts, source, event, actor, title, url)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    item.get("ts") or now_iso(),
                    item.get("source", ""),
                    item.get("event", ""),
                    item.get("actor", ""),
                    item.get("title", ""),
                    item.get("url", ""),
                ),
            )
            self.conn.commit()

    def list_activity(self, limit: int = 30) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, ts, source, event, actor, title, url FROM activity ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def upsert_pipeline(self, item: dict) -> None:
        if not item or not item.get("url"):
            return
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO pipelines (ts, name, status, conclusion, branch, url, source)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET
                    ts = excluded.ts,
                    name = excluded.name,
                    status = excluded.status,
                    conclusion = excluded.conclusion,
                    branch = excluded.branch,
                    source = excluded.source
                """,
                (
                    item.get("updated_at") or now_iso(),
                    item.get("name", ""),
                    item.get("status", ""),
                    item.get("conclusion", ""),
                    item.get("branch", ""),
                    item.get("url"),
                    item.get("source", ""),
                ),
            )
            self.conn.commit()

    def list_pipelines(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT id, ts, name, status, conclusion, branch, url, source
                FROM pipelines ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]


def _review_row(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["comments"] = json.loads(item.pop("comments_json") or "[]")
    item["features"] = json.loads(item.pop("features_json") or "{}")
    return item
