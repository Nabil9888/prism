# Prism Search

Prism is a small search engine built from scratch, using the pipeline from the [Build a Search Engine from Scratch](https://dev.to/mshojaei77/build-a-search-engine-from-scratch-1jf) guide:

`crawler → parser → indexer (inverted index + PageRank) → query engine (BM25) → API / UI`

The engine, server and page use only the Python standard library and plain HTML, CSS and JavaScript. Crawling uses one of two browser crawlers, [Crawl4AI](https://github.com/unclecode/crawl4ai) (default) or [Crawlee](https://github.com/apify/crawlee) for Python (the `crawlee` package from [crawlee-python](https://github.com/apify/crawlee-python)). There is no build step for the page and no third-party search API.

Prism builds its own index (`indexer.py`) and ranks results with its own query engine (`prism_engine.py` and its browser copy). It does not use crawl data or indexes from any other search engine or crawler. It adds live results and images from the Wikipedia API. The outside requests are page downloads by Crawl4AI or Crawlee (plus each site's own `robots.txt`), Wikipedia API search and image results, live weather from wttr.in, dictionary definitions from the Free Dictionary API and FreeDictionaryAPI.com (Wiktionary data), optional dictionary help from the Google Gemini API through the local server or the Cloudflare Worker proxy when configured, and no remote fonts or scripts in the page.

## Run it

Requires Python 3.10+ and outbound HTTPS access.

```sh
python3 server.py
```

Open `http://localhost:8000`. Set `PORT` to change the port. The server has no user authentication; bind it only on a trusted machine or network.

To enable AI-assisted dictionary answers and prim chat answers on the local server, put `GEMINI_API_KEY=...` in a `.env` file next to `server.py`, or set that environment variable. Set `GEMINI_MODEL` to change the model; the default is `gemini-3.1-flash-lite`. The `.env` file is ignored by git. When Gemini fails or the key is absent, dictionary lookups fall back to the built-in dictionary sources. Set `GROQ_API_KEY=...` to add Groq as a second AI provider. The server uses Groq when Gemini fails or has no key. Groq answers normal AI calls and uses its built-in web search for grounding (`GROQ_MODEL`, default `openai/gpt-oss-120b`). Set `ZAI_API_KEY=...` to add Z.ai (Zhipu GLM) as a third AI provider. The server tries Z.ai when Gemini and Groq fail or have no key (`ZAI_MODEL`, default `glm-4.7-flash`). Set `PARALLEL_API_KEY=...` to add Parallel Search as the web search source for the AI Overview. When this key is set, each sub-query uses Parallel Search first; when Parallel fails or has no key, the server uses Gemini Google Search grounding and then Groq browser search. Parallel Search is also the last fallback in `gemini_web_search`. prim answers with Gemini or Groq, and shows an error when both fail or have no key. When `GEMINI_API_KEY` or `GROQ_API_KEY` is set, the local server can build an AI Overview and show it above the normal results. The pipeline is in `ai_overview.py`. It runs for every non-empty search while it is enabled, including single-word lookups, dictionary and weather answers, domain names and `site:` filters. If no indexed page or grounded source is found, the AI answers from its general knowledge. That answer has no sources and says so in the note. Set `AI_OVERVIEW_ENABLED=0` to turn it off. The stages are:

1. **Intent detection and trigger** (`AI_OVERVIEW_MIN_RESULTS`, default 3).
2. **Query fan-out**: a fast Gemini call makes 3 to 5 sub-queries (`AI_OVERVIEW_FANOUT_MODEL`). If the call fails, local templates make the sub-queries.
3. **Retrieval and ranking**: the local Prism index and external web search run in parallel for each sub-query. When `PARALLEL_API_KEY` is set, the server uses the Parallel Search API first. Without that key, or when Parallel fails, the SDK Interactions API with `google_search` does the grounding (`GEMINI_SEARCH_MODEL`, default `gemini-helium`), with Groq browser search as the fallback. URLs are normalized and de-duplicated, and sources are scored by domain authority and query overlap (`AI_OVERVIEW_MAX_SOURCES`, default 8). Each source is split into passages of up to 1600 characters.
4. **Grounded synthesis**: The AI model writes a detailed answer with a 6 to 8 sentence summary, 8 to 12 detailed bullet points and an optional comparison table. Inline `[1]`-style citation markers follow every claim (`AI_OVERVIEW_MODEL`). Unknown markers are removed. If the model adds no marker, the best-matching source is cited.
5. **Cache and seeding**: answers are cached per normalized query in the `ai_search_cache` table of `frontier.db` for 24 hours for news and current topics (`AI_OVERVIEW_NEWS_TTL`) and 7 days for evergreen topics (`AI_OVERVIEW_EVERGREEN_TTL`). New source URLs go into the frontier `urls` table with `source='auto'` and are appended to `seeds.txt`; duplicates are ignored.

Set `AI_OVERVIEW_TIMEOUT` to change the Gemini timeout in seconds (default 45, or `AI_FALLBACK_TIMEOUT` when set). Set `FRONTIER_DB` or `SEEDS_FILE` to use other paths. Google Search grounding needs billing and quota on your Gemini key. Parallel Search uses the paid Parallel API with `PARALLEL_API_KEY`. Groq browser search works as the fallback when `GROQ_API_KEY` is set. API errors, timeouts and empty sources skip the AI Overview and keep the normal organic results.

The search response has an `ai_overview` object with `summary`, `sections`, `sources` (each with `id`, `marker`, `title`, `url`, `domain`, `snippet`, `provider`), `grounded`, `inline_citation_ids`, `sub_queries`, `cached`, `seeded`, `ttl_seconds` and `expires_at`. `sources` is empty and `grounded` is false when the AI answers from general knowledge. `answer` has the same text with `kind: "ai_overview"` and `label: "AI Overview"`. `ai_fallback` keeps the old `summary`, `sources`, `cached` and `seeded` shape for compatibility.

The page shows an AI Overview card above the results. Inline `[n]` badges link to their source cards, and the source carousel shows the title, domain, favicon and link. The "Chat about this answer" box keeps the same sources and adds the question to a thread. It calls `POST /api/ai-overview/followup` with `{query, question, summary, sources}` and gets `{ok, answer}`. It is also shown for AI Overview answers with no sources; those replies use general knowledge. When the page runs from a static host, the chat box is hidden. Older fallback helpers (`gemini_web_search`, `ai_search_fallback`, `AI_FALLBACK_MIN_RESULTS`, `AI_FALLBACK_CACHE_TTL`) are kept for compatibility.

To crawl (rebuild the index), install the crawler packages once:

```sh
python3 -m pip install -r requirements.txt
crawl4ai-setup                 # optional: installs the browser for Crawl4AI
playwright install chromium    # optional: installs the browser for Crawlee
```

On Windows, if Edge or Chrome is installed, Prism uses it and the two browser install commands are not needed. Set `PRISM_BROWSER_CHANNEL` to `chromium`, `msedge` or `chrome` to pick a browser by hand.

When Prism is opened from a static host such as GitHub Pages, the page switches to a browser copy of the query engine. It loads `prism-index.json` and runs the same Porter stemmer, BM25 ranking, fuzzy matching and query filters in the browser. Weather uses wttr.in, and math works in the browser. Dictionary lookups ask the Cloudflare Worker proxy at `https://prism-dict.arefin-nabil-988.workers.dev/api/dictionary` for a Gemini entry first. Prim chat asks the same Worker at `/api/prim` with Gemini and the top search results as context. Image search resizes the picture in the browser and asks `/api/image` (or `POST /api/image-search` on the local server) for a Gemini description and a search query, then runs that search. To show image results, set `SEARXNG_URL` to a SearXNG instance that has `json` in `search.formats` (for example `http://127.0.0.1:8888`). The server and the Worker call `/search?q=...&format=json&categories=images&safesearch=1` on that instance and show the thumbnails. For the Worker, set `SEARXNG_URL` under `[vars]` in `wrangler.toml`. SearXNG does not accept uploaded image files here, so the query comes from the Gemini description. If Gemini is not available, the image controls fall back to links for Google Lens, TinEye and Bing Visual Search. The proxy keeps `GEMINI_API_KEY` in Cloudflare; the browser never receives the key. If the proxy fails or Gemini is unavailable, dictionary lookups fall back to the Free Dictionary API (English) and FreeDictionaryAPI.com (other languages). prim chat uses Gemini only and shows an error when Gemini is unavailable.

The proxy code is in `worker/worker.js` and runs as the Cloudflare Worker `prism-dict`. Deploy it with `npx wrangler deploy`. The Worker also updates trending topics by itself: a cron trigger in `wrangler.toml` runs every hour, collects trend sources (X through fxtwitter, Google Trends RSS, NewsAPI top headlines, Bluesky, Mastodon, Wikipedia, Hacker News, Lemmy and Spaceflight News; the keyless sources come from the [public-apis](https://github.com/public-apis/public-apis) list), cleans and de-duplicates the topics, and stores them in the SQLite-backed Durable Object `TrendingStore`. The Worker keeps up to 18 topics per run, more than the page shows. It lists the sources with more Prism index hits first (x, Google, NewsAPI, Wikipedia, Hacker News, Lemmy, Spaceflight), then Bluesky and Mastodon. The page loads trends from the Worker at `/api/trending` first and falls back to `trending.json` and then to the local index. The page keeps only topics that return Prism index results, so every trending chip opens a search with results. Set `TRENDS_GEO` under `[vars]` in `wrangler.toml` to change the Google Trends country code (default `US`). Image results use the optional `SEARXNG_URL` variable; the local server reads the same variable from the environment or `.env`. To set or change the key, run `npx wrangler secret put GEMINI_API_KEY`. NewsAPI top headlines use the optional secret `NEWSAPI_KEY` (`npx wrangler secret put NEWSAPI_KEY`); without it, the other trend sources are used. The GitHub Actions fallback reads the same key from the `NEWSAPI_KEY` repository secret. Reddit posts use the same Worker's `/api/reddit` endpoint with the optional secrets `REDDIT_CLIENT_ID` and `REDDIT_CLIENT_SECRET` (`npx wrangler secret put REDDIT_CLIENT_ID` and `npx wrangler secret put REDDIT_CLIENT_SECRET`); when those are absent, Reddit returns no results and no errors. `wrangler.toml` binds two Cloudflare Rate Limiting limits for uncached Gemini calls: 5 requests per minute per client IP and 30 requests per minute globally per Cloudflare location. It also binds a SQLite-backed Durable Object (`DictionaryDailyBudget`) as a strict global daily counter for uncached Gemini calls. The default cap is 200 calls per UTC day; change `DAILY_GEMINI_LIMIT` under `[vars]` in `wrangler.toml` to adjust it. Cached answers do not use the per-minute limits or the daily cap. Over-limit requests get HTTP 429, and the page falls back to Wiktionary. Requests are refused when a rate-limit or daily-budget binding is missing or fails.

## How the engine is built

1. **Crawler — `web_crawler.py`**

   Two engines do the page downloads. Both run a headless Chromium browser, so pages that render their text with JavaScript are indexed too:

   - **Crawl4AI (default)** — the `crawl4ai` package. Fetches pages with `AsyncWebCrawler`, checks `robots.txt` (`check_robots_txt`) and rate-limits requests per host (`--delay`).
   - **Crawlee** — the `crawlee` Python package (`--engine crawlee`). Fetches pages with `PlaywrightCrawler`, checks `robots.txt` (`respect_robots_txt_file`) and follows links with `enqueue_links`.
   - **Common Crawl** — `--engine commoncrawl`. Uses the free [Common Crawl](https://commoncrawl.org/get-started) archive instead of a live browser. It finds each seed in the latest CDX index (`https://index.commoncrawl.org/collinfo.json`), downloads that page's plain-text WET record from `https://data.commoncrawl.org/` with an HTTP Range request, and makes a normal Prism page with the title, text, language and date. It needs no API key and no crawler package. The archive is a copy of older crawls, so pages can be out of date, and a seed that is not in the index is skipped.

   The module adds the Prism crawl rules on top:
   - Same-host breadth-first link discovery up to `--depth` (with `--any-host` for all hosts), at most `--max-links` new links per page, an optional page cap (`--max-pages`, 0 = no limit and the default) and an optional time limit (`--time-limit`).
   - Seed URLs live in `seeds.txt` (one URL per line, `#` starts a comment).
   - Each fetched page is parsed by `page_parser.py`: title, description, readable text, headings, publish date, canonical URL, links, language, site name and favicon. Pages with a `noindex` robots meta tag are skipped, and a same-host `<link rel="canonical">` wins over the fetched URL.
   - Output: `crawl-data.json` with pages (text, headings, published, fetched_at, links, language, site_name, favicon) and stats (crawled, failed, robots-blocked, status codes, elapsed time).

2. **Parser — `page_parser.py`**
   - Reads HTML with `html.parser`, removes boilerplate (menus, headers, footers, tables, scripts, infoboxes) and prefers `<main>` / `<article>` text when present. Loose prose in `<div>`/`<section>` (where modern pages keep their text) is kept, not just `<p>` blocks.
   - Extracts title, description, readable text (about 600 and 2400 characters), headings, publish date (meta tags, `<time datetime>`, or JSON-LD), canonical URL, schema.org JSON-LD fallbacks for title/description/date, links, page language (`<html lang>`, meta or locale), site name (`og:site_name`) and favicon link.

3. **Indexer — `indexer.py`, `stemmer.py`**
   - Tokenization, English stop words and a full Porter stemmer (shared with the browser copy).
   - An inverted index: `term → [[page id, title count, body count], …]` plus true token-count document lengths for BM25. Stub pages (under 40 characters of content) are dropped. Index format version 4 stores page headings, language, site name and favicon.
   - **PageRank** over the link graph between indexed pages (damping 0.85, iterated to convergence), stored as a normalized `authority` score.
   - A small lexicon (stem → most common word) for spelling suggestions.
   - Output: `prism-index.json` (about 1,980 pages and 25,000 terms in this snapshot).

4. **Query engine — `prism_engine.py` (and its browser copy in `static-search.js`)**
   - **BM25** ranking (`k1 = 1.2`, `b = 0.75`) with title and heading boosts, a phrase bonus, a definition bonus and a PageRank authority boost.
   - **Query syntax:** quoted phrases (`"machine learning"`), Boolean `AND` / `OR` / `NOT`, excluded words (`-snake`), `site:` filters (`python site:docs.python.org`) and date filters (`after:2024-01-01`, `before:2025-01-01`, matched against publish date, falling back to fetch date). If a strict match finds nothing, the engine falls back to a ranked partial match.
   - **Fuzzy matching:** unknown words are matched to near spellings with capped Levenshtein distance (1 edit for short words, 2 for longer words; numbers are never changed) and a "Did you mean …?" suggestion is shown (filters are preserved in the suggestion).
   - **Snippets:** the sentence that best covers the query (stemmed token matching, so `cat` does not match `category`) is chosen; long sentences are windowed around the query term instead of being cut from the head.
   - **Quick answers:** the best matching sentences — from descriptions first, then body text — are copied from the top results with numbered citations. They are not generated text.
   - **Autocomplete:** the last word of the query is completed from the index vocabulary, ranked by word frequency.

5. **prim — Gemini chat**
   - prim chat always uses Google Gemini with the top Prism results as context and cites matching URLs.
   - On the local server, `GET /api/ask?q=...` calls Gemini with `GEMINI_API_KEY`. On the static page, the browser sends the question and search context to the Worker `POST /api/prim`, which calls Gemini with the hidden key.
   - There is no local model fallback. Without `GEMINI_API_KEY`, or when Gemini fails, prim shows an error message in the chat.

6. **Server and UI — `server.py`, `index.html`, `app.js`, `styles.css`**
   - `GET /api/search?q=...&limit=20&lang=auto` (up to 100) returns results, snippets, a quick answer, a spelling suggestion and search timing (`took_ms`). `lang` picks the dictionary language (`auto`, `en`, `bn`, `hi`, `es`, `fr`, `ar`, `zh` and more). When `GEMINI_API_KEY` is set, the server asks Google Gemini for structured dictionary entries first and falls back to the dictionary APIs if Gemini is unavailable or returns no usable answer. When local Prism results are below `AI_FALLBACK_MIN_RESULTS` (default 1), the local server uses Gemini with Google Search grounding as a fallback. The response includes `answer` (`kind: "ai"`, `label: "AI summary"`, clickable `sources` and `citations`) and a top-level `ai_fallback` object with `summary`, `sources`, `cached` and `seeded` URLs. Fresh source URLs are queued for crawling in `frontier.db` and `seeds.txt`. Without `GEMINI_API_KEY` or when Gemini fails or times out, the fallback is skipped.
   - `GET /api/autocomplete?q=...` returns up to 8 query suggestions from the index vocabulary.
   - `GET /api/favicon?domain=...` fetches and caches a site's `/favicon.ico` so result cards can show the site icon.
   - `GET /api/ask?q=...` returns a prim chat answer on the local server. Gemini generates the answer from Prism results and cites matching URLs. Without `GEMINI_API_KEY`, the endpoint returns an error. The prim chat panel has a mic button for voice input (Web Speech API speech recognition) and a Listen button on each answer for speech synthesis. Both controls hide if the browser does not support them.
   - `GET /api/status` lists the engine, providers and index stats (pages, terms, build time).
  - `POST /api/add-site` (local requests only) accepts `{"urls": ["https://..."]}` (or `{"url": "https://..."}`), fetches the page, adds the URL to `seeds.txt` and merges the page into `prism-index.json`.
   - Static assets (including the ≈2 MB index JSON) are served gzipped when the client accepts it, and responses carry a restrictive Content-Security-Policy.
   - The UI has a large wordmark and rounded search box on the home page, light and dark themes with a small icon theme button in the bottom corner that follows the system setting and saves your choice, autocomplete suggestions from the index, and a short loading message while a search starts. Result cards show a title link, snippet, and source details (domain or site name, provider, date, and language), plus a site icon when the index has one.
   - The search query is stored in `?q=`, restored on reload, and kept in sync with browser back and forward navigation. The UI ignores older results when a new search starts and highlights query words in snippets.
   - Instant answer panels show math and equations (with steps), unit conversions (`5 km to miles`), dates and times (`what is the date`), timers (`timer 5 minutes`), dictionary definitions for words in 23 languages (`define hi`, `বাংলা`, `hola` in Español), quick answers from the index, and live weather from wttr.in. Non-Latin scripts are detected automatically, so the dictionary language follows the word's script. Unit, date, timer and static-host dictionary answers run in the browser; math and equations are solved locally before any search runs. On the local server, dictionary lookups go through the server and are cached for one hour.
   - Answers (copied or condensed from the linked pages) are not independently verified.

## Build the index

```sh
# Full crawl with Crawl4AI, then index
python3 web_crawler.py --seeds seeds.txt --depth 1 --delay 1.0
python3 indexer.py --input crawl-data.json --out prism-index.json

# Same crawl with Crawlee instead
python3 web_crawler.py --engine crawlee --seeds seeds.txt --depth 1
python3 indexer.py --input crawl-data.json --out prism-index.json

# Crawl and index in one step
python3 indexer.py --seeds seeds.txt --depth 1 --delay 1.0
```

Crawler options: `--engine crawl4ai|crawlee|commoncrawl`, `--depth` (link levels to follow), `--max-pages` (0 = no limit, default 0), `--max-links` (links followed per page), `--workers` (pages fetched at the same time), `--delay` (minimum seconds between requests to one host, Crawl4AI only, default 1.0), `--timeout` (page timeout in seconds), `--any-host` (follow links to other hosts too), `--time-limit` (seconds, 0 = no limit). Edit `seeds.txt` to add or remove pages. The server reloads `prism-index.json` when its timestamp changes; the browser loads it on page load. `indexer.py --seeds` accepts the same crawl flags plus `--engine`.

The bundled snapshot was built from `seeds.txt` with a page cap of about 1,100 and a short per-host delay so it finishes quickly. Use the default `--delay 1.0` for a slower, more polite crawl.

### Discover new seeds automatically

`discover_seeds.py` finds new page URLs and appends them to `seeds.txt` under an `# Auto-discovered seeds` block. It uses three sources:

- **Seed sites** — fetches each seed site's sitemap (`robots.txt` `Sitemap:` lines and common paths), RSS/Atom feeds, and the seed page itself. External links (new domains) come first, then sitemap pages, then feed entries.
- **Public lists** — Hacker News, Wikipedia pageviews, Reddit, Mastodon and NewsAPI (when `NEWSAPI_KEY` is set).

It checks `robots.txt` with an RFC 9309 parser (`robots_parser.py`: longest-match precedence, `Allow` wins ties, `*` and `$` patterns, specific user-agent groups win over `*`). A missing file (404) allows all; 401/403, 5xx, timeouts and network errors deny all (fail safe). Each rejection is logged with the exact rule, for example `robots.txt rejected https://example.com/private: Disallow: /private/ (line 2, user-agent: *)`. Set `TRUSTED_DOMAINS=localhost,staging.local` (comma-separated hostnames) to skip robots.txt checks for your own local or staging hosts only. It waits `--delay` seconds between requests to one host, and handles timeouts, HTTP errors, bad TLS certificates and broken XML without stopping. URLs are cleaned: relative links become absolute, `#fragments`, trailing slashes and tracking parameters (`utm_*`, `fbclid`, `gclid`, `ref`, …) are removed. It drops non-HTML assets (images, PDFs, archives, CSS, JS) and low-value pages (login, search, tag, category, archive, calendar). A per-domain quota (`--max-per-domain`) stops one site from flooding the list. `--seed-time-budget` caps the total seconds spent on seed-site discovery (default 300, 0 = no limit); when it runs out, the worker stops fetching and uses what it has.

The URL store is `frontier.db` (SQLite, schema in `schema.sql`). Manual seeds and auto-discovered URLs share the `urls` table and differ by `source` (`manual` or `auto`). The `url` column has a `UNIQUE` constraint, so duplicates are rejected by the database. The file is a local working store and is ignored by git; the worker reloads `seeds.txt` into it on start.

```sh
# One run: scan up to 8 seed sites, add at most 20 URLs, max 3 per domain
python3 discover_seeds.py --limit 20 --max-per-domain 3 --delay 1.0 --max-seed-pages 8 --seed-time-budget 300

# Dry run: print what would be added, change nothing
python3 discover_seeds.py --dry-run

# Run forever as a background worker (every hour)
python3 discover_seeds.py --loop --interval 3600
```

When `GEMINI_API_KEY` is set, the worker also asks Gemini with Google Search grounding about the current `trending.json` topics (or the `--gemini-query` value) and adds the grounded source URLs as one more candidate group. Grounding redirect links are followed to the publisher URL, and the usual article, robots.txt and per-domain rules still apply. It uses the Gemini Interactions API. Set `GEMINI_SEARCH_MODEL` to change the model; the default is `gemini-helium`. Without the key, this source returns no URLs and does not stop the run.

The GitHub Actions workflow `.github/workflows/discover-seeds.yml` runs the worker every Monday and commits the new `seeds.txt` lines. It reads `GEMINI_API_KEY` from the repository secret of the same name. For cron on a server, run the same command at the interval you want, for example `0 * * * * cd /path/to/prism && python3 discover_seeds.py --limit 20 >> discover.log 2>&1`. To verify a run: check the added URLs in the output and in `seeds.txt`, then look at `frontier.db` with `sqlite3 frontier.db "select source, count(*) from urls group by source;"` and `select domain, count(*) from urls where source='auto' group by domain;`.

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
| `5 km to miles` | Unit conversion panel |
| `timer 5 minutes` | Countdown timer panel |
| `what is the date` | Today's date panel |
| `weather in Paris` | Live weather (no web search) |
| `ঢাকা খবর` or `dhaka khobor` | Bangla and Banglish search; both return Bangla and Romanized pages (exact matches rank first). `bhalobasha`, `valobasa` and `bhalobasa` match the same pages. Bangla text is NFC-normalized (`য়/য়`, `ড়/ড়`, `ঢ়/ঢ়` unified, ZWJ/ZWNJ and `।` removed), Bangla stop words are skipped, and `indexer.py` stores both normalized Bangla and phonetic Banglish keys (`bangla.py`, mirrored in `static-search.js`) |
| `define hi` or `hi` | English dictionary panel with definitions and examples (Google Gemini, with Wiktionary fallback) |
| `বাংলা`, `hola`, `你好` | Dictionary panel for Bangla and other top languages (script is auto-detected) |

## Privacy

Prism has a privacy shield. It is on by default and shown as the shield button in the bottom-right corner. When the shield is on, the page does not save the query in browser history, local search history or the URL. Click learning and analytics are off, and the server accepts `private=1` (or `DNT: 1` / `Sec-GPC: 1`) to skip live weather, dictionary, Reddit, TMDB, Wikipedia, currency and stock lookups and skip cache, metrics and click writes. The AI Overview still runs for every search, so the query goes to the configured AI and web search providers to build the overview. Turn the shield off for all live providers and prim chat, image search and AI dictionary answers. Turn the shield on again to clear saved search history and learned click data. Even when the shield is off, clicks are stored as SHA-256 hashes of the query, not as text, and request logs strip query strings.

When the shield is off and Prism has results, the server and the browser read `prism-index.json` directly and send the query to no external search API or other search engine. If a query has no results and an AI key is set on the local server, the query goes to Google Gemini with Google Search grounding, or Groq browser search, as a fallback. The browser does not call Gemini search. The crawler fetches pages listed in `seeds.txt` and follows their links itself, with Crawl4AI or Crawlee; seed discovery and the search fallback can also add source URLs from Gemini Google Search grounding when `GEMINI_API_KEY` is set. Weather queries go to wttr.in. On the local server, when an AI key is set, dictionary words go to Google Gemini or Groq first; if both fail, lookups fall back to the Free Dictionary API for English and FreeDictionaryAPI.com for other languages (both use Wiktionary data). On GitHub Pages, dictionary words go to the Cloudflare Worker proxy, which forwards them to Google Gemini with its hidden key; when that is unavailable, the page falls back to those Wiktionary APIs.

## Limits

- **Small index.** Prism covers only pages crawled from `seeds.txt`, about 1,100 pages in the bundled snapshot. Many older entries still lack language, site name and favicon fields (the page falls back to the domain name until you re-crawl). It is not a full web index, and pages become stale until you rebuild.
- **Crawler scope.** Crawling needs the packages in `requirements.txt` and a browser (Playwright's Chromium, Edge or Chrome). Crawl4AI and Crawlee download pages with a headless browser, run JavaScript and honor `robots.txt`. The indexer, engine and server still use only the Python standard library. The crawler reads HTML pages only and follows links up to the depth and page cap you set. Always respect `robots.txt` and site terms.
- **PageRank is small-scale.** Authority is computed on the link graph of the indexed pages only.
- **Answers are extractive.** Snippets and quick answers are copied from the indexed pages. They can be incomplete, outdated or wrong. `prim` chat uses Google Gemini, with Prism results as context, and needs `GEMINI_API_KEY`. Quick answers in search results are extractive and do not call a remote language model, except the Gemini Google Search fallback when Prism finds no results. Gemini answers can be wrong; the Wiktionary fallback comes from community-edited sources. Prism does not fact-check claims.
- **Crawling rules.** Always respect `robots.txt` and site terms. The crawler honors `robots.txt` and limits its request rate per host.
- **Math solver scope.** Arithmetic expressions and single-variable linear or quadratic equations only.
- **Dictionary languages.** The dictionary covers 23 top languages. Non-English entries give English definitions from English Wiktionary, and coverage varies by language. AI dictionary answers need `GEMINI_API_KEY` and outbound access to Google Gemini. On GitHub Pages, the Cloudflare Worker proxy holds the key; without the proxy, the Wiktionary fallback still works. FreeDictionaryAPI.com allows about 1,000 requests per hour per IP address; answers are cached in the browser tab. AI definitions are cached for 24 hours by the Worker and browser HTTP cache, and for one hour by the local server. Uncached Gemini calls through the Worker are rate-limited per client IP and globally per Cloudflare location, and capped by a Durable Object daily counter (default 200 per UTC day) to protect the Gemini quota. Cloudflare per-minute rate-limit counters are approximate and local to each Cloudflare location; the Durable Object daily counter is strict and global across locations.

## Tests

```sh
python3 -m unittest discover -s tests -v
node --check app.js
node --check static-search.js
node --check sw.js
node --check worker/worker.js
```

## Crawler credits

This project uses Crawl4AI (https://github.com/unclecode/crawl4ai) and Crawlee for Python (https://github.com/apify/crawlee-python) for web page downloads.

Dictionary data comes from Wiktionary (CC BY-SA 4.0) through the Free Dictionary API (https://dictionaryapi.dev/) and FreeDictionaryAPI.com (https://freedictionaryapi.com/). AI-assisted dictionary answers use the Google Gemini API.
