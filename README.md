# Prism Search

Prism is a self-hosted, small-scale web search engine inspired by the indexing and serving fundamentals in [“Build a Search Engine from Scratch”](https://dev.to/mshojaei77/build-a-search-engine-from-scratch-1jf). Start a bounded crawl from a URL, follow discovered links across the public web (or restrict the crawl to the seed host), index pages locally, and search them with source links and crawl dates visible.

## Run it

Requires Python 3.10+ and SQLite with FTS5 (included with most standard Python distributions). No third-party Python packages or build step are needed.

```sh
python3 server.py
```

Open `http://localhost:8000`. The index is stored in `prism.db` beside the app and is excluded from Git. Set `PORT` or `PRISM_DB_PATH` to change the listening port or database location. Bind the server only on a trusted machine/network: this prototype has no user authentication or multi-tenant isolation.

## Crawl and search

1. Add one public HTTP(S) URL as a crawl seed. Choose **WEB** to follow eligible links to other public hosts, or **SITE** to stay on the seed host.
2. Choose a page budget (50–1,000). The crawler breadth-first follows links up to depth 5, removes common tracking parameters, and skips non-HTML media and common URL traps. Two crawls can run at once.
3. Prism checks each host's robots.txt before fetching pages, uses a per-host politeness delay, and shows crawl progress and coverage. Crawls are asynchronous, but the in-memory frontier is lost if the server stops; already indexed pages remain in SQLite.
4. Search indexed page text. SQLite FTS5 provides an on-disk inverted index and BM25 relevance ordering, with title and description boosts. Changed pages update their index entries when recrawled. Results show source links, extracted passages, and available publication/fetch dates.
5. Use `/lens:primary`, `/lens:indie`, `/lens:contrarian`, or `/lens:temporal`, or select a lens chip. These are explicit retrieval heuristics, not fact-checking: the primary lens relies on a coarse host/path classification, indie applies imperfect domain rules, and contrarian looks for counter-evidence language. Temporal sorts by publication date when available.

## Important limits

- **No crawler can collect “all data from the internet.”** The web is too large, changes continuously, has unlinked/private/paywalled or technically inaccessible content, and owners can disallow crawling. Prism is a bounded, seed-driven crawler, capped at 1,000 pages per run and depth 5. It is not a comprehensive web index or a distributed production crawler.
- The crawler stays within its configured budget, respects robots.txt, rejects URLs resolving to loopback/private/link-local/reserved IPs, revalidates those rules on redirects, limits page size, and accepts HTML only. A robots.txt failure is treated conservatively (crawl denied); standard 404 responses allow crawling.
- The frontier and crawl jobs are currently in memory, so an interrupted crawl is not resumed after restart. The SQLite document index is persistent. There is no scheduler, replication, sitemap ingestion, or large-scale deduplication.
- Page extraction is lightweight; it can miss dynamically rendered text and context. Publication dates and source labels are heuristic; a “likely primary” badge is based on host/path rules, not source verification. Exact duplicate text is flagged, but paraphrases and copied claims are not detected.
- Prism does not fabricate consensus. It reports index coverage and displays matched passages. Multiple results are not automatically opposing viewpoints; read their original context. Search rank is not truth, evidence quality, or independent confirmation.
- Crawl only where permitted by robots.txt, site terms, and applicable law. Don't use this prototype for high-volume crawling.

## Tests

```sh
python3 -m unittest discover -s tests -v
node --check app.js
```
