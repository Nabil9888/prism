# Prism Search

Prism is a self-hosted, small-scale web search engine inspired by the indexing and serving fundamentals in [“Build a Search Engine from Scratch”](https://dev.to/mshojaei77/build-a-search-engine-from-scratch-1jf). Instead of returning a canned research answer, it crawls sites you choose, indexes their pages locally, ranks matching pages, and keeps source links and crawl dates visible.

## Run it

Requires Python 3.10+ and SQLite with FTS5 (included with most standard Python distributions). No third-party Python packages or build step are needed.

```sh
python3 server.py
```

Open `http://localhost:8000`. The index is stored in `prism.db` beside the app and is excluded from Git. Set `PORT` or `PRISM_DB_PATH` to change the listening port or database location. Bind the server only on a trusted machine/network: this prototype has no user authentication or multi-tenant isolation.

## Search and indexing

1. Enter a public HTTP(S) website in **Index a website**. A crawl follows same-host links up to the selected page limit (maximum 12, depth 2). Crawls are asynchronous; the UI shows progress.
2. Search the text extracted from indexed pages. SQLite FTS5 provides an on-disk inverted index and BM25 relevance ordering, with title and description boosts. Search results link to the source page and show any available publication date plus the time Prism fetched it.
3. Refresh a site by crawling its seed URL again. Changed pages update their FTS entries; unchanged pages refresh their fetch timestamp. The index persists across server restarts.
4. Use `/lens:primary`, `/lens:indie`, `/lens:contrarian`, or `/lens:temporal`, or select a lens chip. These are explicit retrieval heuristics, not fact-checking: the primary lens relies on a coarse host/path classification, indie applies imperfect domain rules, and contrarian looks for counter-evidence language. Temporal sorts by publication date when available.

## Crawl safeguards and limitations

- The crawler stays on the seed hostname, applies a per-host delay, follows robots.txt, restricts pages and response sizes, and accepts only HTML. URLs resolving to loopback, private, link-local, or reserved IP addresses are rejected; redirects are revalidated against those address rules.
- This is a **personal, small corpus search engine**, not a full-web crawler or a production distributed search service. It has no scheduler, ranking-learning pipeline, language-specific stemming, replication, or authentication. Only pages from the sites you crawl can appear.
- Page extraction is deliberately lightweight; it can miss dynamically rendered text and page context. Publication-date parsing and source labels are heuristic. A “likely primary” badge is based on host/path rules, not source verification.
- Prism does not fabricate a consensus panel. It reports index coverage and displays matched passages. Multiple search results are not automatically opposing viewpoints; read their original context. Search rank is not truth, evidence quality, or independent confirmation.
- A robots.txt failure is treated conservatively (crawl denied); standard 404 responses allow crawling. Please crawl responsibly and respect site terms and applicable law.

## Tests

```sh
python3 -m unittest discover -s tests -v
node --check app.js
```
