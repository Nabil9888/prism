# Prism Search

Prism is a small, self-hosted search engine. It has its own small web index, **Prism Index**, built by its own crawler and ranked by its own search code. It also asks live sources. Type any query to search, get a short cited answer, and see a clear trail of sources.

## Run it

Requires Python 3.10+ and outbound HTTPS access. No third-party Python packages or build step are needed.

```sh
python3 server.py
```

Open `http://localhost:8000`. Set `PORT` to change the port. The server has no user authentication; bind it only on a trusted machine or network.

When Prism is served from a static host such as GitHub Pages, the page switches to a browser fallback. Search then uses Wikipedia, Prism Index (searched in the browser from `prism-index.json`), weather uses wttr.in, and math works in the browser. A static host cannot run `server.py` or the Bing RSS search.

## Build the Prism Index

Prism Index is a small web index stored in `prism-index.json`. The crawler reads seed URLs from `seeds.txt`, downloads each page, pulls out the title, description and readable text, and builds an inverted index (term → page list). Prism then ranks matches with BM25, a title boost and a phrase bonus — all in `prism_engine.py` and its browser copy in `static-search.js`.

```sh
python3 build_index.py                     # crawl seeds.txt
python3 build_index.py --depth 1           # also follow 3 links per page
python3 build_index.py --max-pages 800     # allow a larger index
```

Edit `seeds.txt` to add or remove pages, then run the command again. The server reloads `prism-index.json` when its timestamp changes. The browser loads it on page load. The index shipped in this repo has about 440 pages.

## How it works

1. Type a question, phrase, calculation, or weather query.
2. Prism asks sources in parallel:
   - **Prism Index** — our own crawled index, ranked by our own code. It does not call any external search API.
   - **Bing RSS** (with an HTML fallback) for general live web results.
   - **Wikipedia REST API** for an overview and a short summary on suitable factual queries.
   - **wttr.in** for current weather when the query asks for weather.
   - A local **step-by-step math solver** for expressions with nested parentheses, powers, roots, percentages, factorials, trig, logarithms, and other functions, such as `(12 + 8) * 3^2 - sqrt(81) / 3` or `5! / (2! * 3!)`. It also solves single-variable linear equations such as `2x + 3 = 7` and quadratic equations such as `x^2 - 5x + 6 = 0`, including repeated and complex roots. It shows every operation in order.
   - If the input looks like math but has a syntax error, Prism shows a clear error with steps or a fix hint. It does not fall through to web search.
3. A quick answer appears above the results when a source provides one. Priority: math solution, live weather, Wikipedia summary, Prism Index passages, then sentences copied from the top web snippets.
4. Answer text is copied or condensed from the linked pages. It is not generated as a new claim. Open the cited links to check details.

## Privacy

Live search sends your query to third-party providers (Bing, Wikipedia, wttr.in). Prism Index searches stay local: the server and the browser read `prism-index.json` directly and send the query to no external search API. Prism does not store search terms on the server, and request logs strip query strings.

## Limits

- **Live providers are not guaranteed.** They can rate-limit, block, or change their response format. When one fails, the others still run. Wikipedia may rate-limit requests from shared servers.
- **Bing RSS terms:** Bing's RSS output states that it is for personal, non-commercial use in an RSS aggregator. For a public or commercial deployment, use an official search API. Review each provider's terms before deploying.
- **Prism Index is small.** It covers only pages that were crawled from `seeds.txt`. It is not a full web index, and its pages can become out of date until you rebuild the index.
- **Answers are extractive, not independently verified.** Wikipedia summaries, Prism Index passages, and copied snippets can be incomplete, outdated, or wrong. The math solver handles arithmetic expressions and single-variable linear or quadratic equations only. Prism does not call a language model and does not fact-check web claims.
- **Search rank is not truth or evidence quality.** Results can be irrelevant or come from low-quality pages. Read the original sources.
- Prism shows the top results it can fetch or find in its index. It is not a comprehensive web index.

## Tests

```sh
python3 -m unittest discover -s tests -v
node --check app.js
node --check static-search.js
```
