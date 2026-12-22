# Prism spider

Resilient asyncio web crawler for Prism Search. Python standard library only.

`crawler.py` is the simple thread-based crawler. `spider/` is the separate
crawler with a per-host frontier, circuit breaker, SQLite checkpointing and
resume.

## Architecture

```
 config.json -> seeds + sitemap.xml URLs (priority 0)
                         |
  new links -> normalize -> trap check -> URL dedupe (SQLite) -> Frontier
                                                                  |
                         per-host heap (sitemap first, then shallow depth)
                         per-host delay + jitter, max 2 in flight
                         per-host circuit breaker (open / half-open)
                                                                  |
                                     asyncio workers (10)
                                                                  |
                                     robots.txt cache per origin
                                                                  |
                                     Fetcher: HTTP/1.1 + TLS, timeouts
                                     retry + backoff + Retry-After + throttle
                                                                  |
                                     Parser: HTML, sitemap, canonical
                                                                  |
                         content dedupe (SHA-256 + SimHash) -> pages.jsonl
                                                                  |
                                     new links go back to the Frontier
```

- `config.py`: config load and checks.
- `urls.py`: URL normalization, tracking-parameter stripping, trap check.
- `frontier.py`: per-host queues, priority, delay, circuit breaker.
- `fetcher.py`: asyncio HTTP/1.1 client with timeouts and size limits.
- `robots.py`: robots.txt cache per origin.
- `htmlparse.py`: HTML and sitemap parser.
- `textutil.py`: charset decode, clean text, SimHash.
- `state.py`: SQLite URL state, dedupe, checkpoint.
- `storage.py`: append-only JSONL writer.
- `log.py`: JSON logs to stderr.
- `main.py`: workers, retries, storage, resume, CLI.

## Run

```bash
python -m spider --config spider/config.json
python -m spider --config spider/config.json --seeds https://example.com/ --max-pages 20
```

Flags: `--reset` deletes saved state. `--seeds` and `--max-pages` override the config.

Output in `data_dir` (default `crawl-data/`):

- `pages.jsonl`: one line per new page: `url`, `requested_url`, `host`, `title`,
  `description`, `text`, `canonical`, `depth`, `status`, `fetched_at`,
  `elapsed_ms`, `sha256`, `simhash`, `links`.
- `state.sqlite3`: URL state and content hashes.

Run the same command again to resume. The crawler loads `queued` and
`processing` URLs and continues.

## Config notes

- `seeds`, `allowed_hosts` (empty = all hosts), `seed_sitemaps`.
- `max_workers`, `max_per_host`, `max_depth`, `max_pages`, `max_pages_per_host`.
- `min_delay`, `max_delay`, `jitter` set per-host politeness. A larger
  `Crawl-delay` from robots.txt replaces `min_delay`. A 429 or 503 doubles the
  host delay up to `max_delay`.
- `ca_file`: path to a CA bundle file. Use it when the system certificate store
  is out of date and HTTPS checks fail. Empty uses the system store.
- `deny_patterns`: regex list that blocks calendar and pagination loops.
- `breaker_threshold`, `breaker_cooldown`, `breaker_max_cooldown`: circuit breaker.
- `checkpoint_every_seconds`: periodic SQLite checkpoint and JSONL flush.
