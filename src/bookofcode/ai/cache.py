"""A small SQLite cache, so an unchanged piece of code is never sent to an AI twice."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path

from .base import Completion, Usage


class Cache:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        self._db.execute("create table if not exists calls (key text primary key, text text, model text, provider text, usage text, created real)")
        self._db.commit()

    @staticmethod
    def key(stage: str, version: str, provider: str, model: str, system: str, user: str) -> str:
        return hashlib.sha256("\0".join([stage, version, provider, model, system, user]).encode()).hexdigest()

    def get(self, key: str) -> Completion | None:
        with self._lock:
            row = self._db.execute("select text, model, provider, usage from calls where key=?", (key,)).fetchone()
        if not row:
            return None
        usage = json.loads(row[3])
        return Completion(text=row[0], usage=Usage(**usage), model=row[1], provider=row[2], cached=True)

    def put(self, key: str, completion: Completion) -> None:
        usage = {"input_tokens": completion.usage.input_tokens, "output_tokens": completion.usage.output_tokens, "cost_usd": completion.usage.cost_usd}
        with self._lock:
            self._db.execute("insert or replace into calls values (?,?,?,?,?,?)", (key, completion.text, completion.model, completion.provider, json.dumps(usage), time.time()))
            self._db.commit()

    def delete(self, key: str) -> None:
        with self._lock:
            self._db.execute("delete from calls where key=?", (key,))
            self._db.commit()

    def clear(self) -> None:
        with self._lock:
            self._db.execute("delete from calls")
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()
