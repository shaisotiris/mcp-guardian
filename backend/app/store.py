"""Persistence. Supabase (Postgres via its REST API) in production, SQLite for local dev and tests."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Protocol

import httpx

from .scoring import Score, ServerMeta


def _row(meta: ServerMeta, score: Score) -> dict[str, Any]:
    return {
        "name": meta.name,
        "endpoint": meta.endpoint,
        "repo_url": meta.repo_url,
        "license": meta.license,
        "stars": meta.stars,
        "description": meta.extra.get("description", ""),
        "score": score.total,
        "level": score.level,
        "breakdown": score.breakdown,
        "reasons": score.reasons,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


class Store(Protocol):
    def upsert(self, meta: ServerMeta, score: Score) -> None: ...
    def list(self, level: str | None = None, q: str | None = None, limit: int = 100) -> list[dict[str, Any]]: ...
    def get(self, name: str) -> dict[str, Any] | None: ...


class SQLiteStore:
    def __init__(self, path: str = ":memory:") -> None:
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS servers (
                 name TEXT PRIMARY KEY, endpoint TEXT, repo_url TEXT, license TEXT, stars INTEGER,
                 description TEXT, score INTEGER, level TEXT, breakdown TEXT, reasons TEXT, updated_at TEXT)"""
        )

    def upsert(self, meta: ServerMeta, score: Score) -> None:
        r = _row(meta, score)
        r["breakdown"], r["reasons"] = json.dumps(r["breakdown"]), json.dumps(r["reasons"])
        cols = ", ".join(r)
        with self._lock:
            self._db.execute(
                f"INSERT OR REPLACE INTO servers ({cols}) VALUES ({', '.join('?' * len(r))})", tuple(r.values())
            )
            self._db.commit()

    def _decode(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["breakdown"], d["reasons"] = json.loads(d["breakdown"]), json.loads(d["reasons"])
        return d

    def list(self, level: str | None = None, q: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM servers WHERE 1=1", []
        if level:
            sql += " AND level = ?"
            args.append(level)
        if q:
            sql += " AND (name LIKE ? OR description LIKE ?)"
            args += [f"%{q}%", f"%{q}%"]
        sql += " ORDER BY score DESC, name LIMIT ?"
        args.append(limit)
        with self._lock:
            return [self._decode(r) for r in self._db.execute(sql, args)]

    def get(self, name: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM servers WHERE name = ?", (name,)).fetchone()
        return self._decode(row) if row else None


class SupabaseStore:
    """Talks to Supabase's PostgREST API directly. Table schema: supabase/schema.sql."""

    def __init__(self, url: str, key: str, table: str = "servers") -> None:
        self._base = f"{url.rstrip('/')}/rest/v1/{table}"
        self._client = httpx.Client(
            timeout=15, headers={"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        )

    def upsert(self, meta: ServerMeta, score: Score) -> None:
        r = self._client.post(
            self._base, params={"on_conflict": "name"}, json=_row(meta, score),
            headers={"Prefer": "resolution=merge-duplicates"},
        )
        r.raise_for_status()

    def list(self, level: str | None = None, q: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"select": "*", "order": "score.desc,name", "limit": limit}
        if level:
            params["level"] = f"eq.{level}"
        if q:
            params["or"] = f"(name.ilike.*{q}*,description.ilike.*{q}*)"
        r = self._client.get(self._base, params=params)
        r.raise_for_status()
        return r.json()

    def get(self, name: str) -> dict[str, Any] | None:
        r = self._client.get(self._base, params={"select": "*", "name": f"eq.{name}", "limit": 1})
        r.raise_for_status()
        rows = r.json()
        return rows[0] if rows else None


def make_store() -> Store:
    url, key = os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_KEY")
    if url and key:
        return SupabaseStore(url, key)
    return SQLiteStore(os.getenv("SQLITE_PATH", "mcp_guardian.db"))
