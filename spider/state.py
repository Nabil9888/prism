"""SQLite state store: URL status, content dedupe and resume support."""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS urls (
    url TEXT PRIMARY KEY,
    host TEXT NOT NULL,
    depth INTEGER NOT NULL,
    kind INTEGER NOT NULL DEFAULT 1,
    state TEXT NOT NULL DEFAULT 'queued',
    status INTEGER,
    error TEXT,
    updated REAL
);
CREATE INDEX IF NOT EXISTS urls_host_idx ON urls(host);
CREATE INDEX IF NOT EXISTS urls_state_idx ON urls(state);

CREATE TABLE IF NOT EXISTS content (
    sha256 TEXT PRIMARY KEY,
    simhash INTEGER NOT NULL,
    url TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS simhash_bands (
    band INTEGER NOT NULL,
    value INTEGER NOT NULL,
    sha256 TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS simhash_bands_idx ON simhash_bands(band, value);
"""


class StateStore:
    def __init__(self, path: str | Path) -> None:
        self._db = sqlite3.connect(str(path))
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(SCHEMA)
        self._db.commit()
        self._host_counts = {
            row["host"]: row["n"]
            for row in self._db.execute("SELECT host, COUNT(*) AS n FROM urls GROUP BY host")
        }

    def add_url(self, url: str, host: str, depth: int, kind: int = 1) -> bool:
        cursor = self._db.execute(
            "INSERT OR IGNORE INTO urls(url, host, depth, kind, state, updated) "
            "VALUES (?, ?, ?, ?, 'queued', ?)",
            (url, host, depth, kind, time.time()),
        )
        self._db.commit()
        if cursor.rowcount == 1:
            self._host_counts[host] = self._host_counts.get(host, 0) + 1
            return True
        return False

    def mark(self, url: str, state: str, status: int | None = None, error: str | None = None) -> None:
        self._db.execute(
            "UPDATE urls SET state = ?, status = ?, error = ?, updated = ? WHERE url = ?",
            (state, status, error, time.time(), url),
        )
        self._db.commit()

    def host_count(self, host: str) -> int:
        return self._host_counts.get(host, 0)

    def pending_rows(self) -> list[dict[str, object]]:
        self._db.execute("UPDATE urls SET state = 'queued' WHERE state = 'processing'")
        self._db.commit()
        rows = self._db.execute(
            "SELECT url, host, depth, kind FROM urls WHERE state = 'queued' ORDER BY depth, updated"
        )
        return [dict(row) for row in rows]

    def count_fetched(self) -> int:
        row = self._db.execute("SELECT COUNT(*) AS n FROM urls WHERE status IS NOT NULL").fetchone()
        return int(row["n"])

    def add_content(self, sha256: str, sh: int, url: str, max_distance: int = 3) -> bool:
        """Return True if the content is new (exact and near-duplicate check)."""
        if self._db.execute("SELECT 1 FROM content WHERE sha256 = ?", (sha256,)).fetchone():
            return False
        bands = [(index, (sh >> (index * 16)) & 0xFFFF) for index in range(4)]
        checked: set[str] = set()
        for band, value in bands:
            rows = self._db.execute(
                "SELECT c.sha256, c.simhash FROM simhash_bands b "
                "JOIN content c ON c.sha256 = b.sha256 "
                "WHERE b.band = ? AND b.value = ?",
                (band, value),
            )
            for row in rows:
                other = row["sha256"]
                if other in checked:
                    continue
                checked.add(other)
                if (int(row["simhash"]) ^ sh).bit_count() <= max_distance:
                    return False
        self._db.execute("INSERT INTO content(sha256, simhash, url) VALUES (?, ?, ?)", (sha256, sh, url))
        self._db.executemany(
            "INSERT INTO simhash_bands(band, value, sha256) VALUES (?, ?, ?)",
            [(band, value, sha256) for band, value in bands],
        )
        self._db.commit()
        return True

    def checkpoint(self) -> None:
        self._db.commit()
        self._db.execute("PRAGMA wal_checkpoint(PASSIVE)")

    def close(self) -> None:
        self.checkpoint()
        self._db.close()
