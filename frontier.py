"""SQLite frontier for the Prism seed discovery worker.

Manual seeds and auto-discovered URLs live in one table (`schema.sql`). They
differ by the `source` column (`manual` or `auto`). `url` has a UNIQUE
constraint, so a duplicate insert is ignored by the database.

`frontier.db` is a local working store. `seeds.txt` stays the list the crawler
reads. The worker loads `seeds.txt` into the store on start, then adds new rows
with `source = 'auto'`. The store also keeps the per-domain quota across runs.
"""
from __future__ import annotations

import json
import sqlite3
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCHEMA_PATH = ROOT / "schema.sql"


def domain_of(url: str) -> str:
    """Return the lower-case host (with port, if any) of a URL."""
    return (urllib.parse.urlsplit(url).netloc or "").lower()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Frontier:
    """Small wrapper over the SQLite URL table."""

    def __init__(self, path):
        path = str(path)
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=30)
        if path != ":memory:":
            self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "Frontier":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def add(self, url, source="auto", discovered_from="", status="queued",
            created_at=None, error=None) -> bool:
        """Insert one URL. Return False when the URL is already in the table."""
        cursor = self.db.execute(
            "INSERT OR IGNORE INTO urls "
            "(url, domain, source, discovered_from, status, created_at, last_error) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (url, domain_of(url), source, discovered_from or source, status,
             created_at or _now(), error),
        )
        self.db.commit()
        return cursor.rowcount > 0

    def sync_existing(self, entries) -> None:
        """Load (url, source) pairs from seeds.txt. Existing rows are kept."""
        now = _now()
        rows = [
            (url, domain_of(url), source, "seeds.txt", "queued", now)
            for url, source in entries
            if url
        ]
        with self.db:
            self.db.executemany(
                "INSERT OR IGNORE INTO urls "
                "(url, domain, source, discovered_from, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                rows,
            )

    def all_urls(self) -> set[str]:
        return {row[0] for row in self.db.execute("SELECT url FROM urls")}

    def auto_domain_counts(self) -> dict[str, int]:
        rows = self.db.execute(
            "SELECT domain, COUNT(*) FROM urls WHERE source = 'auto' GROUP BY domain"
        )
        return {row[0]: int(row[1]) for row in rows}

    def stats(self) -> dict[str, int]:
        result = {"manual": 0, "auto": 0}
        for source, count in self.db.execute(
            "SELECT source, COUNT(*) FROM urls GROUP BY source"
        ):
            result[source] = int(count)
        return result

    def ai_cache_get(self, query_key: str, now=None):
        """Return the cached AI fallback payload for a query, or None."""
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        row = self.db.execute(
            "SELECT response_json, expires_at FROM ai_search_cache WHERE query_key = ?",
            (query_key,),
        ).fetchone()
        if not row:
            return None
        try:
            expires = datetime.fromisoformat(row[1])
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone.utc)
            if expires <= now:
                self.db.execute("DELETE FROM ai_search_cache WHERE query_key = ?", (query_key,))
                self.db.commit()
                return None
            payload = json.loads(row[0])
        except (ValueError, TypeError, json.JSONDecodeError):
            return None
        return payload if isinstance(payload, dict) else None

    def ai_cache_set(self, query_key: str, query: str, payload: dict,
                     ttl_seconds: int = 86400, now=None) -> None:
        """Store or replace the cached AI fallback payload for a query."""
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        expires = now + timedelta(seconds=max(0, int(ttl_seconds)))
        self.db.execute(
            "INSERT INTO ai_search_cache "
            "(query_key, query, response_json, created_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(query_key) DO UPDATE SET "
            "query = excluded.query, response_json = excluded.response_json, "
            "created_at = excluded.created_at, expires_at = excluded.expires_at",
            (query_key, query, json.dumps(payload, ensure_ascii=False),
             now.isoformat(timespec="seconds"), expires.isoformat(timespec="seconds")),
        )
        self.db.commit()
