# Prism Search

Prism is a small search engine built from scratch, using the pipeline from the [Build a Search Engine from Scratch](https://dev.to/mshojaei77/build-a-search-engine-from-scratch-1jf) guide:

`crawler → parser → indexer (inverted index + PageRank) → query engine (BM25) → API / UI`

It uses only the Python standard library for the engine and plain HTML, CSS and JavaScript for the page. There is no build step and no third-party search API.

Prism depends on no other search engine and no other crawler. It fetches pages with its own crawler (`crawler.py`), builds its own index (`indexer.py`), and ranks results with its own query engine (`prism_engine.py` and its browser copy). It does not use search results, crawl data, sitemaps or indexes from any other search engine or crawler. The only outside requests are direct page downloads by the crawler (plus each site's own `robots.txt` and `sitemap.xml`), live weather from wttr.in, and no remote fonts or scripts in the page.

## Run it

Requires Python 3.10+ and outbound HTTPS access.

```sh
python3 server.py
```

Open `http://localhost:8000`. Set `PORT` to change the port. The server has no user authentication; bind it only on a trusted machine or network.

When Prism is opened from a static host such as GitHub Pages, the page switches to a browser copy of the query engine. It loads `prism-index.json` and runs the same Porter stemmer, BM25 ranking, fuzzy matching and query filters in the browser. It also runs prim, the small trained model, from `prim-model.json`. Weather uses wttr.in and math works in the browser. A static host cannot run `server.py`.

## How the engine is built

1. **Crawler — `crawler.py`**
   - A URL frontier: a priority queue ordered by link depth and link quality (clean, shallow links first), a seen set, worker threads, and an optional time limit.
   - URL canonicalization: lower-case host, default ports removed, fragments dropped, `utm_*` and other tracking parameters removed, query keys sorted, path escapes normalized (`C%2B%2B` and `C++` are one URL), non-ASCII paths encoded.
   - Politeness: `robots.txt` cached per host (1 hour) with `urllib.robotparser` (HTTP 401/403 blocks the host, `Crawl-delay` is honored), a per-host delay (default 1 request per second per host), retry with backoff on HTTP 429/503 (honoring `Retry-After`) and timeouts, and a clear `User-Agent`.
   - HTTP: HTML/XHTML only, size cap, gzip/deflate decoding with a hard decompressed-size cap (gzip bombs are truncated, not expanded), charset detection (BOM, header, then meta sniff), redirect tracking, and conditional requests (`If-None-Match` / `If-Modified-Since`) for incremental recrawls. Redirects to non-HTTP schemes are refused.
   - Safety: private, loopback, link-local and reserved addresses (including cloud metadata hosts and names that resolve into local networks) are blocked by default — seeds, followed links, sitemaps and redirects alike — so the crawler cannot be pointed at an internal service. `--allow-private` lifts this for local test servers only.
   - Discovery: follows page links (same host by default, `--any-host` for all hosts), spending each page's link budget on the cleanest, shallowest links first, and can seed from `sitemap.xml`, sitemap indexes and `.gz` sitemaps listed in `robots.txt` (`--sitemaps`, streamed so large sitemaps need no DOM). Utility pages (bugs, copyright, changelog, contents, …) and binary URLs are not followed. A same-host `<link rel="canonical">` wins over the fetched URL.
   - Quality: honors `<meta name="robots">`, `X-Robots-Tag` and `rel="nofollow"` (noindex/nofollow), drops near-duplicate pages with a 64-bit SimHash filter, and records why a URL was skipped. Duplicate filtering runs after the crawl in discovery order, so the surviving copy never depends on worker-thread timing.
   - Incremental mode: `--incremental` reuses pages fetched within `--recrawl-after` hours, sends validators for stale pages, keeps cached pages that this run did not reach, and reports 304 Not Modified pages.
   - Output: `crawl-data.json` with pages (text, links, etag, last_modified) and stats (status codes, per-host page counts, redirects, reuse, near duplicates, elapsed time).
   - Seed URLs live in `seeds.txt`.

2. **Parser — `page_parser.py`**
   - Reads HTML with `html.parser`, removes boilerplate (menus, headers, footers, tables, scripts, infoboxes) and prefers `<main>` / `<article>` text when present. Loose prose in `<div>`/`<section>` (where modern pages keep their text) is kept, not just `<p>` blocks.
   - Extracts title, description, readable text (about 600 and 2400 characters), headings, publish date (meta tags, `<time datetime>`, or JSON-LD), canonical URL, schema.org JSON-LD fallbacks for title/description/date, and links.

3. **Indexer — `indexer.py`, `stemmer.py`**
   - Tokenization, English stop words and a full Porter stemmer (shared with the browser copy).
   - An inverted index: `term → [[page id, title count, body count], …]` plus true token-count document lengths for BM25. Stub pages (under 40 characters of content) are dropped. Index format version 3 also stores page headings.
   - **PageRank** over the link graph between indexed pages (damping 0.85, iterated to convergence), stored as a normalized `authority` score.
   - A small lexicon (stem → most common word) for spelling suggestions.
   - Output: `prism-index.json` (about 960 pages and 9,200 terms in this snapshot).

4. **Query engine — `prism_engine.py` (and its browser copy in `static-search.js`)**
   - **BM25** ranking (`k1 = 1.2`, `b = 0.75`) with title and heading boosts, a phrase bonus, a definition bonus and a PageRank authority boost.
   - **Query syntax:** quoted phrases (`"machine learning"`), Boolean `AND` / `OR` / `NOT`, excluded words (`-snake`), `site:` filters (`python site:docs.python.org`) and date filters (`after:2024-01-01`, `before:2025-01-01`, matched against publish date, falling back to fetch date). If a strict match finds nothing, the engine falls back to a ranked partial match.
   - **Fuzzy matching:** unknown words are matched to near spellings with capped Levenshtein distance (1 edit for short words, 2 for longer words; numbers are never changed) and a "Did you mean …?" suggestion is shown (filters are preserved in the suggestion).
   - **Snippets:** the sentence that best covers the query (stemmed token matching, so `cat` does not match `category`) is chosen; long sentences are windowed around the query term instead of being cut from the head.
   - **Quick answers:** the best matching sentences — from descriptions first, then body text — are copied from the top results with numbered citations. They are not generated text.

5. **prim — `prim.py`, `prim-model.json`**
   - A small trained model built from scratch with the Python standard library only. It answers the `prim` button and `GET /api/ask?q=...`.
   - Step 1: word embeddings (dimension 8) trained with a contrastive hinge loss on the index. A page title should be close to sentences on that page and far from sentences on other pages.
   - Step 2: a logistic regression sentence scorer with 11 features (query overlap, title overlap, starts-with-term, definition pattern, position, embedding cosine, all terms present, boilerplate start, sentence length, creator pattern for `who` questions, bias). The first sentence of each page description is the positive example. Real search positions are used during training.
   - `python3 prim.py --train` rebuilds `prim-model.json` from `prism-index.json` (about 7 KB, trained in about 7 seconds).
   - The browser runs the same model from `prim-model.json`, so the `prim` button works on a static host too.

6. **Server and UI — `server.py`, `index.html`, `app.js`, `styles.css`**
   - `GET /api/search?q=...&limit=20` (up to 100) returns results, snippets, a quick answer, a spelling suggestion and search timing (`took_ms`).
   - `GET /api/ask?q=...` returns a prim answer with a citation.
   - `GET /api/status` lists the engine, providers and index stats (pages, terms, build time).
   - Static assets (including the ≈2 MB index JSON) are served gzipped when the client accepts it, and responses carry a restrictive Content-Security-Policy.
   - The UI keeps the query in `?q=` (shareable, back/forward friendly), aborts superseded searches, paginates with "Show more results", and offers example searches, local recent searches, copy-link, `/` or `Ctrl+K` to focus, a live index-status pill, skeleton loading, dark mode (`prefers-color-scheme`) and reduced-motion support. Recent searches stay in your browser's local storage.
   - Math and equations are solved locally before any search runs. Live weather comes from wttr.in.
   - Search snippets highlight the query words. Answers (copied or condensed from the linked pages) are not independently verified.

## Build the index

```sh
# Full crawl, then index
python3 crawler.py --seeds seeds.txt --depth 1 --max-pages 800 --delay 1.0
python3 indexer.py --input crawl-data.json --out prism-index.json

# Incremental recrawl: reuse pages fetched in the last 24 hours, send validators for the rest
python3 crawler.py --incremental --recrawl-after 24 --seeds seeds.txt --depth 1 --max-pages 800 --delay 1.0
python3 indexer.py --input crawl-data.json --out prism-index.json

# Add URLs from robots.txt sitemaps or /sitemap.xml
python3 crawler.py --seeds seeds.txt --sitemaps --max-sitemap-urls 300 --depth 1 --delay 1.0
python3 indexer.py --input crawl-data.json --out prism-index.json

# Crawl and index in one step
python3 indexer.py --seeds seeds.txt --depth 1 --max-pages 800 --delay 1.0
```

Crawler options: `--depth` (link levels to follow), `--max-pages`, `--max-links` (cleanest/shallowest links followed per page), `--workers`, `--delay` (minimum seconds between requests to one host, default 1.0), `--any-host` (follow links to other hosts too), `--sitemaps`, `--max-sitemap-urls` (default 500), `--incremental`, `--recrawl-after` (hours, default 24), `--time-limit` (seconds, 0 = no limit), `--deny` (regex of URLs to skip), `--allow-private` (crawl loopback/private addresses — local test servers only; blocked by default). Edit `seeds.txt` to add or remove pages. The server reloads `prism-index.json` when its timestamp changes; the browser loads it on page load. `indexer.py --seeds` accepts the same `--sitemaps` / `--time-limit` / `--allow-private` flags.

The bundled snapshot was built with `--depth 1 --max-pages 1000 --max-links 8 --sitemaps --max-sitemap-urls 60 --delay 0.15` so it finishes quickly. Use the default `--delay 1.0` for a slower, more polite crawl.

## Query examples

| Query | What it does |
| --- | --- |
| `photosynthesis` | Ranked pages, snippet and a quick answer |
| `"machine learning" AND python` | Requires the exact phrase and the word python |
| `python -snake` | Pages about python that do not mention snake |
| `python site:docs.python.org` | Only pages from that domain |
| `python after:2024-01-01` | Only pages published/fetched on or after that date |
| `photoynthesis` | Fuzzy match with "Did you mean photosynthesis?" |
| `c++ tutorial` | Partial match when no page has both terms |
| `2x + 3 = 7` | Step-by-step equation solution (no web search) |
| `weather in Paris` | Live weather (no web search) |

## Privacy

Searches in Prism Index stay local: the server and the browser read `prism-index.json` directly and send the query to no external search API or other search engine. The crawler fetches pages listed in `seeds.txt` and follows their links itself. Weather queries go to wttr.in. Prism does not store search terms, and request logs strip query strings.

## Limits

- **Small index.** Prism Index covers only pages crawled from `seeds.txt` and its sitemaps, about 960 pages in the bundled snapshot (index format v2; rebuild for v3 lengths/headings). It is not a full web index, and pages become stale until you rebuild.
- **Crawler scope.** The crawler reads HTML and XHTML only. It does not run JavaScript, so pages that render their text in the browser are not indexed. The near-duplicate filter is a 64-bit SimHash; it can miss small changes and may skip a short page that copies another page. Private/loopback addresses are blocked by default (including DNS names resolving into them); `--allow-private` exists for local test servers and must not be used against untrusted seed lists. A hostile DNS server could still rebind between the check and the connection, so run the crawler in a network-isolated environment if that matters. Always respect `robots.txt` and site terms.
- **PageRank is small-scale.** Authority is computed on the link graph of the indexed pages only.
- **Answers are extractive.** Snippets and quick answers are copied from the indexed pages. They can be incomplete, outdated or wrong. `prim` is a small model trained on the Prism Index; it selects an answer sentence from the indexed pages. Prism does not call a remote language model and does not fact-check claims.
- **Crawling rules.** Always respect `robots.txt` and site terms. The crawler honors `robots.txt` and limits its request rate per host.
- **Math solver scope.** Arithmetic expressions and single-variable linear or quadratic equations only.

## Tests

```sh
python3 -m unittest discover -s tests -v
node --check app.js
node --check static-search.js
```
