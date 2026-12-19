# Prism Search

Prism is a small, self-hosted search engine. Type any query to search the live web, get a short cited answer, and see a clear trail of sources.

## Run it

Requires Python 3.10+ and outbound HTTPS access. No third-party Python packages or build step are needed.

```sh
python3 server.py
```

Open `http://localhost:8000`. Set `PORT` to change the port. The server has no user authentication; bind it only on a trusted machine or network.

When Prism is served from a static host such as GitHub Pages, the page switches to a browser fallback. Search then uses Wikipedia and DuckDuckGo, weather uses wttr.in, and math works in the browser. A static host cannot run `server.py` or the Bing RSS search.

## How it works

1. Type a question, phrase, calculation, or weather query.
2. Prism asks live sources in parallel:
   - **Bing RSS** (with an HTML fallback) for general web results.
   - **Wikipedia REST API** for an overview and a short summary on suitable factual queries.
   - **DuckDuckGo Instant Answer API** for definitions and topic abstracts.
   - **wttr.in** for current weather when the query asks for weather.
   - A local **step-by-step math solver** for expressions with nested parentheses, powers, roots, percentages, factorials, trig, logarithms, and other functions, such as `(12 + 8) * 3^2 - sqrt(81) / 3` or `5! / (2! * 3!)`. It also solves single-variable linear equations such as `2x + 3 = 7` and quadratic equations such as `x^2 - 5x + 6 = 0`, including repeated and complex roots. It shows every operation in order.
   - If the input looks like math but has a syntax error, Prism shows a clear error with steps or a fix hint. It does not fall through to web search.
3. A quick answer appears above the results when a source provides one. Priority: math solution, live weather, Wikipedia summary, DuckDuckGo abstract, then sentences copied from the top web snippets.
4. Answer text is copied or condensed from the linked pages. It is not generated as a new claim. Open the cited links to check details.

## Privacy

Live search sends your query to third-party providers (Bing, Wikipedia, DuckDuckGo, wttr.in). Prism does not store search terms on the server, and request logs strip query strings.

## Limits

- **Live providers are not guaranteed.** They can rate-limit, block, or change their response format. When one fails, the others still run. Wikipedia may rate-limit requests from shared servers.
- **Bing RSS terms:** Bing's RSS output states that it is for personal, non-commercial use in an RSS aggregator. For a public or commercial deployment, use an official search API. Review each provider's terms before deploying.
- **Answers are extractive, not independently verified.** Wikipedia summaries, DuckDuckGo abstracts, and copied snippets can be incomplete, outdated, or wrong. The math solver handles arithmetic expressions and single-variable linear or quadratic equations only. Prism does not call a language model and does not fact-check web claims.
- **Search rank is not truth or evidence quality.** Results can be irrelevant or come from low-quality pages. Read the original sources.
- Prism shows the top live results it can fetch. It is not a comprehensive web index.

## Tests

```sh
python3 -m unittest discover -s tests -v
node --check app.js
```
