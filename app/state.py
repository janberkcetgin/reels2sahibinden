"""Small persistent state for the Instagram bot (sqlite3, thread-safe)."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

log = logging.getLogger(__name__)

KEEP_S = 24 * 3600.0

T = TypeVar("T")


class StateError(Exception):
    """The state file cannot be opened."""


@dataclass(frozen=True)
class Choice:
    name: str
    url: str


class State:
    def __init__(self, path: Path, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        db = None
        try:
            db = sqlite3.connect(path, check_same_thread=False, timeout=1)
            with db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS choices "
                    "(sender_id TEXT PRIMARY KEY, choices TEXT, at REAL)"
                )
                db.execute("CREATE TABLE IF NOT EXISTS seen (mid TEXT PRIMARY KEY, at REAL)")
                self._prune(db)
        except (sqlite3.Error, OSError):
            if db is not None:
                db.close()
            raise StateError(f"cannot open state file {path.name}") from None
        self._db = db

    def _prune(self, db: sqlite3.Connection) -> None:
        cutoff = self._clock() - KEEP_S
        db.execute("DELETE FROM choices WHERE at <= ?", (cutoff,))
        db.execute("DELETE FROM seen WHERE at <= ?", (cutoff,))

    def _run(self, default: T, work: Callable[[sqlite3.Connection, float], T]) -> T:
        try:
            with self._lock, self._db:
                return work(self._db, self._clock())
        except sqlite3.Error as exc:
            log.error("state: %s", type(exc).__name__)
            return default

    def first_time(self, mid: str) -> bool:
        def work(db: sqlite3.Connection, now: float) -> bool:
            self._prune(db)
            cur = db.execute("INSERT OR IGNORE INTO seen (mid, at) VALUES (?, ?)", (mid, now))
            return cur.rowcount == 1

        return self._run(True, work)

    def save_choices(self, sender_id: str, choices: Sequence[Choice]) -> None:
        def work(db: sqlite3.Connection, now: float) -> None:
            self._prune(db)
            if not choices:
                db.execute("DELETE FROM choices WHERE sender_id = ?", (sender_id,))
                return
            data = json.dumps([[c.name, c.url] for c in choices])
            db.execute(
                "INSERT OR REPLACE INTO choices (sender_id, choices, at) VALUES (?, ?, ?)",
                (sender_id, data, now),
            )

        self._run(None, work)

    def choices(self, sender_id: str) -> list[Choice]:
        def work(db: sqlite3.Connection, now: float) -> list[Choice]:
            row = db.execute(
                "SELECT choices FROM choices WHERE sender_id = ? AND at > ?",
                (sender_id, now - KEEP_S),
            ).fetchone()
            if row is None:
                return []
            try:
                return [Choice(name, url) for name, url in json.loads(row[0])]
            except (ValueError, TypeError):
                return []

        return self._run([], work)

    def close(self) -> None:
        try:
            with self._lock:
                self._db.close()
        except sqlite3.Error as exc:
            log.error("state: %s", type(exc).__name__)
