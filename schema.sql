-- Prism URL discovery store (SQLite).
-- Manual seeds and auto-discovered URLs share one table and differ by `source`.
-- The UNIQUE constraint on `url` stops duplicate rows at the database level,
-- even when two workers insert the same URL at the same time.
CREATE TABLE IF NOT EXISTS urls (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    url             TEXT    NOT NULL UNIQUE,
    domain          TEXT    NOT NULL,
    source          TEXT    NOT NULL CHECK (source IN ('manual', 'auto')),
    discovered_from TEXT    NOT NULL DEFAULT 'manual',
    status          TEXT    NOT NULL DEFAULT 'queued'
                            CHECK (status IN ('queued', 'crawling', 'done', 'failed', 'rejected')),
    created_at      TEXT    NOT NULL,
    last_error      TEXT
);

CREATE INDEX IF NOT EXISTS idx_urls_domain_status ON urls (domain, status);
CREATE INDEX IF NOT EXISTS idx_urls_source ON urls (source);

-- Per-domain quota look-up: how many auto URLs each domain already has.
CREATE VIEW IF NOT EXISTS auto_domain_counts AS
SELECT domain, COUNT(*) AS auto_count
FROM urls
WHERE source = 'auto'
GROUP BY domain;

-- Cached Gemini Google Search fallback answers, keyed by normalized query.
CREATE TABLE IF NOT EXISTS ai_search_cache (
    query_key     TEXT PRIMARY KEY,
    query         TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_search_cache_expires ON ai_search_cache (expires_at);
