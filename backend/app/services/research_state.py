"""Small persistent records for discovery preferences and topic tracking."""

import json
import sqlite3
from threading import RLock

from app.core.config import settings


class ResearchState:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS records (namespace TEXT, key TEXT, "
            "value TEXT NOT NULL, PRIMARY KEY(namespace,key))"
        )
        self.conn.commit()

    def get(self, namespace, key):
        with self.lock:
            row = self.conn.execute(
                "SELECT value FROM records WHERE namespace=? AND key=?", (namespace, key)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def list(self, namespace):
        with self.lock:
            return [
                json.loads(row[0])
                for row in self.conn.execute(
                    "SELECT value FROM records WHERE namespace=?", (namespace,)
                )
            ]

    def put(self, namespace, key, value):
        with self.lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO records VALUES (?,?,?)",
                (namespace, key, json.dumps(value, ensure_ascii=False)),
            )
            self.conn.commit()
        return value

    def delete(self, namespace, key):
        with self.lock:
            self.conn.execute("DELETE FROM records WHERE namespace=? AND key=?", (namespace, key))
            self.conn.commit()

    def close(self):
        with self.lock:
            self.conn.close()


_state = None


def state():
    global _state
    if _state is None:
        _state = ResearchState(settings.data_dir / "research.db")
    return _state


def close():
    global _state
    if _state is not None:
        _state.close()
        _state = None
