#!/usr/bin/env python3
"""Build trending.json from free, no-key public trend sources.

Sources: X (through the fxtwitter mirror), Google Trends RSS, Bluesky public
trends, Mastodon trending tags, and Wikipedia top daily articles. Every source
is optional: a failure is skipped, and if every source fails the script falls
back to high-PageRank topics from prism-index.json.

Uses only the Python standard library.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT = ROOT / "trending.json"
DEFAULT_INDEX = ROOT / "prism-index.json"
USER_AGENT = "PrismSearchTrends/1.0 (https://github.com/Nabil9888/prism; daily trending updater)"
TIMEOUT = 10
MAX_BYTES = 2_000_000

X_URL = "https://api.fxtwitter.com/2/trends?type=trending&count=20"
GOOGLE_URL = "https://trends.google.com/trending/rss?geo={geo}"
BLUESKY_URL = "https://public.api.bsky.app/xrpc/app.bsky.unspecced.getTrendingTopics"
MASTODON_URL = "https://mastodon.social/api/v1/trends/tags?limit=10"
WIKIPEDIA_URL = "https://wikimedia.org/api/rest_v1/metrics/pageviews/top/en.wikipedia/all-access/{day}"

SOURCES = ("x", "google", "bluesky", "mastodon", "wikipedia")

STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "for", "from",
    "has", "have", "he", "here", "her", "his", "how", "i", "if", "in", "into", "is", "it",
    "its", "just", "live", "new", "of", "on", "or", "our", "out", "over", "said",
    "says", "she", "so", "than", "that", "the", "their", "them", "then", "there",
    "these", "they", "this", "those", "to", "today", "up", "video", "was", "watch",
    "we", "were", "what", "when", "where", "which", "who", "why", "will", "with",
    "you", "your",
}

SPAM_WORDS = {
    "free", "giveaway", "win", "winner", "click", "subscribe", "follow", "followers",
    "like", "share", "promo", "discount", "coupon", "deal", "deals", "buy", "sale",
    "cheap", "casino", "betting", "porn", "xxx", "http", "https", "www",
}

FALLBACK_TOPICS = (
    "photosynthesis", "machine learning", "climate change", "quantum computing",
    "artificial intelligence", "space exploration", "renewable energy", "web development",
)

HASHTAG_CAMEL_RE = re.compile(r"([a-z0-9])([A-Z])")
ACRONYM_RE = re.compile(r"([A-Z]+)([A-Z][a-z])")
WORD_SPLIT_RE = re.compile(r"[\s_\-/|:;,.!?()\[\]{}\"'“”‘’]+")
CLEAN_TOKEN_RE = re.compile(r"[^\w'+#&]", re.UNICODE)
INDEX_WORD_RE = re.compile(r"[a-z0-9]+")


def split_words(text: str) -> str:
    """Turn hashtags and camelCase into plain, space-separated words."""
    value = re.sub(r"https?://\S+", " ", str(text or ""))
    value = value.replace("#", " ")
    value = HASHTAG_CAMEL_RE.sub(r"\1 \2", value)
    value = ACRONYM_RE.sub(r"\1 \2", value)
    value = WORD_SPLIT_RE.sub(" ", value)
    return re.sub(r"\s+", " ", value).strip()


def is_spammy(text: str) -> bool:
    low = (text or "").lower()
    tokens = INDEX_WORD_RE.findall(low)
    if not tokens:
        return True
    if any(token in SPAM_WORDS for token in tokens):
        return True
    if re.search(r"(.)\1{4,}", low):
        return True
    return False


def clean_query(raw: str, max_words: int = 4) -> str:
    """Clean one trend into a short search query of 1 to max_words words."""
    text = split_words(raw)
    kept: list[str] = []
    for token in text.split():
        token = CLEAN_TOKEN_RE.sub("", token).strip("#&+")
        if not token or not any(ch.isalnum() for ch in token):
            continue
        if token.lower() in STOP_WORDS or token.lower() in SPAM_WORDS:
            continue
        kept.append(token)
        if len(kept) >= max_words:
            break
    query = " ".join(kept).strip()
    if not query or len(query) > 60 or is_spammy(query):
        return ""
    return query


def fetch_text(url: str) -> str:
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json, application/rss+xml, application/xml, text/xml, */*",
    })
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Trend source response is too large.")
        charset = response.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, "replace")


def fetch_json(url: str):
    return json.loads(fetch_text(url))


def parse_x(payload) -> list[str]:
    items = payload.get("trends") if isinstance(payload, dict) else payload
    names = []
    for item in items or []:
        if isinstance(item, dict):
            name = item.get("name") or item.get("query")
        else:
            name = item
        if name:
            names.append(str(name))
    return names


def parse_google(xml_text: str) -> list[str]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    titles = []
    for item in root.iter():
        if item.tag.split("}")[-1].lower() == "item":
            for child in item:
                if child.tag.split("}")[-1].lower() == "title" and child.text:
                    titles.append(child.text.strip())
                    break
    return titles


def parse_bluesky(payload) -> list[str]:
    items = payload.get("topics") if isinstance(payload, dict) else payload
    names = []
    for item in items or []:
        if isinstance(item, dict):
            name = item.get("topic") or item.get("displayName") or item.get("name")
        else:
            name = item
        if name:
            names.append(str(name))
    return names


def parse_mastodon(payload) -> list[str]:
    items = payload.get("tags") if isinstance(payload, dict) else payload
    names = []
    for item in items or []:
        if isinstance(item, dict):
            name = item.get("name") or item.get("displayName")
        else:
            name = item
        if name:
            names.append(str(name))
    return names


def parse_wikipedia(payload) -> list[str]:
    items = payload.get("items") if isinstance(payload, dict) else None
    articles = (items or [{}])[0].get("articles") if items else []
    titles = []
    for article in articles or []:
        if not isinstance(article, dict):
            continue
        title = str(article.get("article") or article.get("title") or "").strip()
        if not title:
            continue
        low = title.lower()
        if low == "main_page" or low.startswith(("special:", "wikipedia:", "file:", "portal:", "help:", "talk:")):
            continue
        titles.append(title.replace("_", " "))
    return titles


def fetch_x() -> list[str]:
    return parse_x(fetch_json(X_URL))


def fetch_google(geo: str) -> list[str]:
    return parse_google(fetch_text(GOOGLE_URL.format(geo=geo)))


def fetch_bluesky() -> list[str]:
    return parse_bluesky(fetch_json(BLUESKY_URL))


def fetch_mastodon() -> list[str]:
    return parse_mastodon(fetch_json(MASTODON_URL))


def fetch_wikipedia(day: datetime) -> list[str]:
    yesterday = (day - timedelta(days=1)).strftime("%Y/%m/%d")
    return parse_wikipedia(fetch_json(WIKIPEDIA_URL.format(day=yesterday)))


def default_fetchers(geo: str, day: datetime) -> dict:
    return {
        "x": fetch_x,
        "google": lambda: fetch_google(geo),
        "bluesky": fetch_bluesky,
        "mastodon": fetch_mastodon,
        "wikipedia": lambda: fetch_wikipedia(day),
    }


def collect_candidates(fetchers: dict) -> dict:
    """Run every source. A failed source returns an empty list."""
    groups: dict[str, list[str]] = {}
    for source in SOURCES:
        loader = fetchers.get(source)
        if loader is None:
            groups[source] = []
            continue
        try:
            values = loader()
            groups[source] = [str(value) for value in (values or []) if str(value or "").strip()]
        except Exception as exc:  # noqa: BLE001 - keep other sources working
            print("Trend source failed: " + source + ": " + type(exc).__name__, file=sys.stderr)
            groups[source] = []
    return groups


def interleave(groups: dict) -> list[tuple[str, str]]:
    ordered: list[tuple[str, str]] = []
    queues = {source: list(groups.get(source) or []) for source in SOURCES}
    while any(queues.values()):
        for source in SOURCES:
            if queues[source]:
                ordered.append((queues[source].pop(0), source))
    return ordered


def load_index(path: str | Path | None) -> dict | None:
    if not path:
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("docs"), list):
        return None
    vocabulary: set[str] = set()
    for key in (data.get("lexicon") or {}):
        vocabulary.add(str(key).lower())
    for doc in data["docs"]:
        if isinstance(doc, dict):
            for word in INDEX_WORD_RE.findall(str(doc.get("title") or "").lower()):
                vocabulary.add(word)
    return {"vocabulary": vocabulary, "docs": data["docs"]}


def _word_in_vocabulary(word: str, vocabulary: set[str]) -> bool:
    if word in vocabulary:
        return True
    for suffix, replacement in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if word.endswith(suffix) and len(word) > len(suffix) + 2:
            candidate = word[: -len(suffix)] + replacement
            if candidate in vocabulary:
                return True
    return False


def index_matches(query: str, index: dict | None) -> bool:
    """True only when every key word of the query exists in the index."""
    if not index:
        return False
    vocabulary = index.get("vocabulary") or set()
    words = [word for word in INDEX_WORD_RE.findall((query or "").lower())
             if len(word) > 2 and word not in STOP_WORDS]
    if not words:
        words = [word for word in INDEX_WORD_RE.findall((query or "").lower())
                 if len(word) > 1 and word not in STOP_WORDS]
    if not words:
        return False
    return all(_word_in_vocabulary(word, vocabulary) for word in words)


def index_topics(index: dict | None, limit: int = 6, skip: set[str] | None = None) -> list[dict]:
    """High-PageRank titles from prism-index.json as a safe fallback."""
    skip = skip or set()
    topics: list[dict] = []
    docs = sorted(
        (doc for doc in ((index or {}).get("docs") or []) if isinstance(doc, dict)),
        key=lambda doc: (-(float(doc.get("authority") or 0)), str(doc.get("title") or "")),
    )
    for doc in docs:
        query = clean_query(str(doc.get("title") or ""))
        key = query.lower()
        if not query or key in skip:
            continue
        skip.add(key)
        topics.append({"query": query, "label": query, "source": "index"})
        if len(topics) >= limit:
            break
    return topics


def fill_fallback(topics: list[dict], index: dict | None, limit: int, minimum: int = 5) -> list[dict]:
    seen = {topic["query"].lower() for topic in topics}
    if len(topics) < limit:
        topics.extend(index_topics(index, limit - len(topics), seen))
        seen = {topic["query"].lower() for topic in topics}
    if len(topics) < minimum:
        for raw in FALLBACK_TOPICS:
            query = clean_query(raw)
            if query and query.lower() not in seen:
                seen.add(query.lower())
                topics.append({"query": query, "label": query, "source": "index"})
            if len(topics) >= minimum:
                break
    return topics[:limit]


def select_topics(groups: dict, mode: str = "hybrid", index: dict | None = None, limit: int = 6) -> list[dict]:
    """Clean, de-duplicate, and pick the final topics for one mode."""
    candidates: list[dict] = []
    seen: set[str] = set()
    for raw, source in interleave(groups):
        query = clean_query(raw)
        key = query.lower()
        if not query or key in seen:
            continue
        seen.add(key)
        candidates.append({"query": query, "label": query, "source": source})

    if mode == "global":
        chosen = candidates[:limit]
        return fill_fallback(chosen, index, limit)

    matched = [candidate for candidate in candidates if index_matches(candidate["query"], index)]
    if mode == "index-matched":
        chosen = matched[:limit]
        return fill_fallback(chosen, index, limit)

    # Hybrid: mix index-matched trends with the top global trends.
    chosen = []
    chosen_keys: set[str] = set()
    for candidate in matched[: max(2, limit // 2)]:
        key = candidate["query"].lower()
        if key not in chosen_keys:
            chosen_keys.add(key)
            chosen.append(candidate)
    for candidate in candidates:
        key = candidate["query"].lower()
        if key in chosen_keys:
            continue
        chosen_keys.add(key)
        chosen.append(candidate)
        if len(chosen) >= limit:
            break
    return fill_fallback(chosen, index, limit)


def build_trending(
    geo: str = "US",
    mode: str = "index-matched",
    index_path: str | Path | None = DEFAULT_INDEX,
    output: str | Path | None = None,
    fetchers: dict | None = None,
    now: datetime | None = None,
) -> dict:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    day = now.astimezone(timezone.utc)
    groups = collect_candidates(fetchers if fetchers is not None else default_fetchers(geo, day))
    index = load_index(index_path)
    topics = select_topics(groups, mode, index, limit=6)
    topics = [{key: topic[key] for key in ("query", "label", "source")} for topic in topics]
    payload = {
        "updated_at": day.isoformat(timespec="seconds"),
        "date": day.date().isoformat(),
        "topics": topics,
    }
    if output:
        target = Path(output)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Update Prism trending topics.")
    parser.add_argument("--geo", default=os.environ.get("TRENDS_GEO", "US"),
                        help="Google Trends country code (default: US, or TRENDS_GEO env var).")
    parser.add_argument("--mode", choices=("global", "index-matched", "hybrid"), default="index-matched",
                        help="How to mix index-matched and global trends.")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="Path for trending.json.")
    parser.add_argument("--index", default=str(DEFAULT_INDEX), help="Path for prism-index.json.")
    args = parser.parse_args(argv)
    payload = build_trending(
        geo=args.geo.strip().upper() or "US",
        mode=args.mode,
        index_path=args.index,
        output=args.output,
    )
    print(f"Wrote {len(payload['topics'])} trends for {payload['date']} to {args.output}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
