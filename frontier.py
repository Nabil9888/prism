"""SQLite frontier for the Prism seed discovery worker.

Manual seeds and auto-discovered URLs live in one table (`schema.sql`). They
differ by the `source` column (`manual` or `auto`). `url` has a UNIQUE
constraint, so a duplicate insert is ignored by the database.

`frontier.db` is a local working store. `seeds.txt` stays the list the crawler
reads. The worker loads `seeds.txt` into the store on start, then adds new rows
with `source = 'auto'`. The store also keeps the per-domain quota across runs.
"""
from __future__ import annotations

import sqlite3
import urllib.parse
from datetime import datetime, timezone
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
