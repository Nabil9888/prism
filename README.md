# Prism Search

Prism is a self-hosted research search engine with two retrieval modes: **Live web** searches the web for each query; **Local index** searches pages you crawled into SQLite. Live search defaults to DuckDuckGo's HTML results, with Wikipedia search as a server-side fallback and a browser-side Wikipedia fallback when the server's network cannot reach either provider. Search providers receive the query text; this is disclosed in the interface. The final answer is extractive and cited, not an LLM-generated answer.

## Run it

Requires Python 3.10+ and SQLite with FTS5. No third-party Python packages or build step are needed.

```sh
python3 server.py
```

Open `http://localhost:8000`. The index is stored in `prism.db` beside the app and is excluded from Git. Set `PORT` or `PRISM_DB_PATH` to change the port or database location. Run this only on a trusted machine/network: this prototype has no authentication or multi-tenant isolation.

## What search does

- **Live web mode** asks DuckDuckGo for results and falls back to Wikipedia if the first provider is unavailable. It can fail if the network blocks those services or their page format changes. It is not an independent crawler index or guaranteed comprehensive web search.
- **Local index mode** searches the persistent SQLite FTS5 index. Use the crawler to add pages; it follows discovered public links across sites or stays within the seed host, bounded to 1,000 pages and depth 5 per run.
- Search results combine local and live sources, display URLs and snippets, and produce an **extractive answer** from retrieved passages with source references. Prism does not invent a fluent answer when evidence snippets don't support one. It does not verify factual correctness or infer expert consensus.
- The primary, indie, contrarian, and temporal lenses adjust retrieval using disclosed heuristics. They are not proof of source quality or factual accuracy.

## Crawl safeguards and limits

The crawler obeys robots.txt, rate-limits requests per host, accepts public HTTP(S) HTML pages only, limits response size, rejects private/reserved IP targets, and revalidates same-host redirects. It allows two bounded crawls at a time. The crawl frontier is in memory and is lost if the server restarts; already indexed pages remain. Extraction is lightweight and can miss dynamically rendered text. Exact duplicate text is detected, not paraphrases.

No crawler or search service can collect “all data from the internet”: the web changes continually, contains unlinked, private, paywalled, or inaccessible pages, and site owners can disallow crawling. This project is a workable personal-scale search tool, not a web-scale/distributed search platform. Respect robots.txt, site terms, and applicable law. Search-provider queries leave your machine; disable Live web if you want local-only search.

## Tests

```sh
python3 -m unittest discover -s tests -v
node --check app.js
```
