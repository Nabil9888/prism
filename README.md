# Prism Search

Prism is a small search engine built from scratch. It follows the pipeline described in [Build a Search Engine from Scratch](https://dev.to/mshojaei77/build-a-search-engine-from-scratch-1jf):

`crawler → parser → indexer (inverted index + PageRank) → query engine (BM25) → API / UI`

It uses only the Python standard library for the engine and plain HTML, CSS and JavaScript for the page. There is no build step and no third-party search API.

## Run it

Requires Python 3.10+ and outbound HTTPS access.

```sh
python3 server.py
```

Open `http://localhost:8000`. Set `PORT` to change the port. The server has no user authentication; bind it only on a trusted machine or network.

When Prism is opened from a static host such as GitHub Pages, the page switches to a browser copy of the query engine. It loads `prism-index.json` and runs the same Porter stemmer, BM25 ranking, fuzzy matching and query filters in the browser. Weather uses wttr.in and math works in the browser. A static host cannot run `server.py`.

## How the engine is built

1. **Crawler — `crawler.py`**
   - A URL frontier: a priority queue (seeds first, then deeper pages) with a seen set and worker threads.
   - URL canonicalization: lower-case host, default ports removed, fragments dropped, `utm_*` and other tracking parameters removed, query keys sorted, non-ASCII paths encoded.
   - `robots.txt` handling with `urllib.robotparser` (cached per host), a clear `User-Agent`, and a per-host delay (default 1 request per second per host).
   - Retry with backoff on HTTP 429/503 or timeouts. Utility pages (bugs, copyright, changelog, contents, …) are not followed.
   - Seed URLs live in `seeds.txt`. Crawled pages and link lists go to `crawl-data.json`.

2. **Parser — `page_parser.py`**
   - Reads HTML with `html.parser`, removes boilerplate (menus, headers, footers, tables, scripts, infoboxes) and prefers `<main>` / `<article>` text when present.
   - Extracts title, description, readable text (about 600 and 900 characters), publish date when given, and links.

3. **Indexer — `indexer.py`, `stemmer.py`**
   - Tokenization, English stop words and a full Porter stemmer (shared with the browser copy).
   - An inverted index: `term → [[page id, title count, body count], …]` plus document lengths.
   - **PageRank** over the link graph between indexed pages (damping 0.85, 20 iterations), stored as a normalized `authority` score.
   - A small lexicon (stem → most common word) for spelling suggestions.
   - Output: `prism-index.json` (about 620 pages and 7,400 terms in this snapshot).

4. **Query engine — `prism_engine.py` (and its browser copy in `static-search.js`)**
   - **BM25** ranking (`k1 = 1.2`, `b = 0.75`) with a title boost, a phrase bonus, a definition bonus and a PageRank authority boost.
   - **Query syntax:** quoted phrases (`"machine learning"`), Boolean `AND` / `OR` / `NOT`, excluded words (`-snake`), and `site:` filters (`python site:docs.python.org`). If a strict match finds nothing, the engine falls back to a ranked partial match.
   - **Fuzzy matching:** unknown words are matched to near spellings with capped Levenshtein distance (1 edit for short words, 2 for longer words; numbers are never changed) and a "Did you mean …?" suggestion is shown.
   - **Snippets:** the sentence that best covers the query is chosen and trimmed to about 240 characters.
   - **Quick answers:** the best matching sentences are copied from the top results with numbered citations. They are not generated text.

5. **Server and UI — `server.py`, `index.html`, `app.js`, `styles.css`**
   - `GET /api/search?q=...&limit=20` returns results, snippets, a quick answer and a spelling suggestion.
   - `GET /api/status` lists the engine and optional providers.
   - Math and equations are solved locally before any search runs. Live weather comes from wttr.in.
   - Search snippets highlight the query words. Answers (copied or condensed from the linked pages) are not independently verified.

## Build the index

```sh
# Crawl seeds.txt, then index the pages (writes crawl-data.json and prism-index.json)
python3 indexer.py --seeds seeds.txt --depth 1 --max-pages 800 --delay 1.0

# Or run the two steps separately
python3 crawler.py --seeds seeds.txt --depth 1 --max-pages 800 --delay 1.0
python3 indexer.py --input crawl-data.json --out prism-index.json
```

Options: `--depth` (link levels to follow), `--max-pages`, `--max-links` (links followed per page), `--workers`, `--delay` (minimum seconds between requests to one host, default 1.0), `--any-host` (follow links to other hosts too). Edit `seeds.txt` to add or remove pages. The server reloads `prism-index.json` when its timestamp changes; the browser loads it on page load.

The bundled snapshot was built with `--depth 2 --delay 0.2` so it finishes quickly. Use the default `--delay 1.0` for a slower, more polite crawl.

## Query examples

| Query | What it does |
| --- | --- |
| `photosynthesis` | Ranked pages, snippet and a quick answer |
| `"machine learning" AND python` | Requires the exact phrase and the word python |
| `python -snake` | Pages about python that do not mention snake |
| `python site:docs.python.org` | Only pages from that domain |
| `photoynthesis` | Fuzzy match with "Did you mean photosynthesis?" |
| `c++ tutorial` | Partial match when no page has both terms |
| `2x + 3 = 7` | Step-by-step equation solution (no web search) |
| `weather in Paris` | Live weather (no web search) |

## Privacy

Searches in Prism Index stay local: the server and the browser read `prism-index.json` directly and send the query to no external search API. The crawler fetches pages listed in `seeds.txt`. Weather queries go to wttr.in. Prism does not store search terms, and request logs strip query strings.

## Limits

- **Small index.** Prism Index covers only pages crawled from `seeds.txt`, about 620 pages in the bundled snapshot. It is not a full web index, and pages become stale until you rebuild.
- **PageRank is small-scale.** Authority is computed on the link graph of the indexed pages only.
- **Answers are extractive.** Snippets and quick answers are copied from the indexed pages. They can be incomplete, outdated or wrong. Prism does not call a language model and does not fact-check claims.
- **Crawling rules.** Always respect `robots.txt` and site terms. The crawler honors `robots.txt` and limits its request rate per host.
- **Math solver scope.** Arithmetic expressions and single-variable linear or quadratic equations only.

## Tests

```sh
python3 -m unittest discover -s tests -v
node --check app.js
node --check static-search.js
```
