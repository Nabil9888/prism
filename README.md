# Prism Search

A small, client-side research search prototype inspired by the search-engine building blocks in [“Build a Search Engine from Scratch”](https://dev.to/mshojaei77/build-a-search-engine-from-scratch-1jf): a curated document corpus, tokenization, an inverted index, relevance ranking, and a search-results interface. Prism adds a multi-perspective brief, provenance trail, programmable ranking lenses, and a stateful local search history.

## Run locally

No build step or package install is needed. From this directory, run:

```sh
python3 -m http.server 8000 --bind 0.0.0.0
```

Then open `http://localhost:8000` (or use the workspace preview when running the server there).

## What works

- Search the curated prototype corpus for **search ranking**, **remote work productivity**, or **AI energy use**. Try a sample card to see an evidence brief.
- Add `/lens:primary`, `/lens:indie`, `/lens:contrarian`, or `/lens:temporal` to a query, or use the lens chips. Primary-source mode filters out secondary material; temporal mode surfaces dates; the other lenses adjust local ranking.
- Query terms are tokenized and scored against a browser-built inverted index with a BM25-style term-frequency / inverse-document-frequency score and a title boost.
- Source links open in a new tab. Recent searches live only in browser `localStorage` and can be cleared.
- For topics outside the small curated index, Prism explicitly shows that it has no verified evidence rather than generating a citation or an answer.

## Scope and limitations

This is a front-end demonstration, **not a crawler or a live web search service**. It does not crawl, fetch, or validate sources at query time; citations and topic briefs are curated examples in `app.js`. A real deployment needs an acquisition and parsing pipeline, source verification and update process, a larger persistent index, a robust retrieval API, and careful scientific/editorial review. Do not treat the sample briefs as current research advice.
