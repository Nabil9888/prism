#!/usr/bin/env python3
"""Prism indexer: builds the inverted index and PageRank from crawled pages.

Usage:
    python3 indexer.py                              # index crawl-data.json
    python3 indexer.py --seeds seeds.txt --depth 1  # crawl first, then index

Output: prism-index.json (documents, postings, lengths, authority).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import crawler
import prism_engine
import stemmer

ROOT = Path(__file__).resolve().parent
DAMPING = 0.85
PAGERANK_ITERATIONS = 100
LOW_VALUE_TITLE = re.compile(
    r"^(?:copyright|changelog|contents|index(?:\s+[—–-]\s+.*)?|glossary|search|site ?map|dealing with bugs|"
    r"about this documentation|improve a documentation page|privacy policy|terms of (?:use|service)|"
    r"what[’']?s new(?:\s+in\b.*)?|python documentation contents)$",
    re.I,
)


def compute_pagerank(pages: list[dict], url_to_id: dict[str, int], iterations: int = PAGERANK_ITERATIONS,
                       tolerance: float = 1e-9) -> list[float]:
    """Iterative PageRank over the link graph between indexed pages.

    Runs until the ranks stop moving (or the iteration cap), with each
    page's outgoing targets de-duplicated so repeated links to the same
    page do not inflate its vote.
    """
    count = len(pages)
    if count == 0:
        return []
    outgoing: dict[int, list[int]] = {}
    for doc_id, page in enumerate(pages):
        targets = []
        seen_targets: set[int] = set()
        for link in page.get("links") or []:
            target_id = url_to_id.get(link)
            if target_id is not None and target_id != doc_id and target_id not in seen_targets:
                seen_targets.add(target_id)
                targets.append(target_id)
        outgoing[doc_id] = targets
    base = (1.0 - DAMPING) / count
    ranks = [1.0 / count] * count
    for _ in range(max(1, iterations)):
        dangling = sum(ranks[i] for i in range(count) if not outgoing[i])
        new_ranks = [base + DAMPING * dangling / count] * count
        for doc_id, targets in outgoing.items():
            if not targets:
                continue
            share = DAMPING * ranks[doc_id] / len(targets)
            for target_id in targets:
                new_ranks[target_id] += share
        delta = sum(abs(new - old) for new, old in zip(new_ranks, ranks))
        ranks = new_ranks
        if delta < tolerance:
            break
    total = sum(ranks)
    if total > 0:
        ranks = [rank / total for rank in ranks]
    return ranks


def build_index(raw_pages: list[dict], built_at: str | None = None) -> dict:
    """Create documents, postings and authority scores from crawled pages."""
    docs: list[dict] = []
    seen_urls: set[str] = set()
    seen_titles: set[tuple[str, str]] = set()
    for page in raw_pages:
        url = page.get("url")
        if not url or url in seen_urls:
            continue
        title = (page.get("title") or "").strip()
        if LOW_VALUE_TITLE.match(title):
            continue
        # Drop stubs/error pages that slipped through the crawler rather
        # than spending index terms (and ranking slots) on them.
        content_len = len(page.get("description") or "") + len(page.get("text") or "")
        if content_len < 40:
            continue
        title_key = ((page.get("domain") or "").lower(), title.lower())
        if title_key in seen_titles:
            continue
        seen_urls.add(url)
        seen_titles.add(title_key)
        docs.append(page)
    url_to_id = {doc["url"]: index for index, doc in enumerate(docs)}
    ranks = compute_pagerank(docs, url_to_id)
    max_rank = max(ranks) if ranks else 1.0

    postings: dict[str, list[list[int]]] = {}
    lengths: list[int] = []
    stored: list[dict] = []
    surface: dict[str, Counter] = {}
    for doc_id, page in enumerate(docs):
        title = page.get("title") or ""
        body = (page.get("description") or "") + " " + (page.get("text") or "")
        title_raw = [token for token in prism_engine.words(title) if token not in prism_engine.STOP_WORDS]
        body_raw = [token for token in prism_engine.words(body) if token not in prism_engine.STOP_WORDS]
        for token in title_raw + body_raw:
            surface.setdefault(stemmer.stem(token), Counter())[token] += 1
        title_counts = Counter(stemmer.stem(token) for token in title_raw)
        body_counts = Counter(stemmer.stem(token) for token in body_raw)
        # BM25 length is the token count, not the unique-term count: a long
        # page repeating a term must not look as short as a stub.
        lengths.append(sum(title_counts.values()) + sum(body_counts.values()))
        for term in set(title_counts) | set(body_counts):
            postings.setdefault(term, []).append([doc_id, title_counts.get(term, 0), body_counts.get(term, 0)])
        authority = round(ranks[doc_id] / max_rank, 6) if max_rank else 0.0
        stored.append({
            "url": page["url"],
            "domain": page.get("domain") or "",
            "title": page.get("title") or "",
            "headings": page.get("headings") or "",
            "description": page.get("description") or "",
            "text": page.get("text") or "",
            "published": page.get("published") or "",
            "fetched_at": page.get("fetched_at") or "",
            "provider": "Prism Index",
            "authority": authority,
        })
    lexicon = {term: counter.most_common(1)[0][0] for term, counter in surface.items() if counter}
    return {
        "name": "Prism Index",
        "version": 3,
        "built_at": built_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "doc_count": len(stored),
        "term_count": len(postings),
        "docs": stored,
        "lengths": lengths,
        "postings": postings,
        "lexicon": lexicon,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Build prism-index.json from crawled pages.")
    ap.add_argument("--input", default=str(ROOT / "crawl-data.json"), help="Crawl data JSON.")
    ap.add_argument("--out", default=str(ROOT / "prism-index.json"), help="Index output JSON.")
    ap.add_argument("--seeds", help="Crawl these seeds first instead of reading --input.")
    ap.add_argument("--depth", type=int, default=0)
    ap.add_argument("--max-pages", type=int, default=500)
    ap.add_argument("--max-links", type=int, default=6)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--delay", type=float, default=1.0)
    ap.add_argument("--sitemaps", action="store_true", help="Also seed from robots.txt sitemaps.")
    ap.add_argument("--max-sitemap-urls", type=int, default=500)
    ap.add_argument("--time-limit", type=float, default=0.0)
    ap.add_argument("--allow-private", action="store_true",
                    help="Allow crawling private/loopback addresses (local test servers).")
    ap.add_argument("--crawl-out", default=str(ROOT / "crawl-data.json"))
    args = ap.parse_args()

    if args.seeds:
        seeds = crawler.read_seeds(Path(args.seeds))
        if not seeds:
            print("No seed URLs found.", file=sys.stderr)
            return 1
        print(f"Crawling {len(seeds)} seeds | depth {args.depth} | max {args.max_pages} pages | delay {args.delay}s/host")
        crawl_result = crawler.crawl(
            seeds, depth=max(0, args.depth), max_pages=max(1, args.max_pages),
            workers=max(1, min(args.workers, 16)), delay=max(0.0, args.delay),
            max_links=max(0, args.max_links), sitemaps=args.sitemaps,
            max_sitemap_urls=max(0, args.max_sitemap_urls),
            time_limit=max(0.0, args.time_limit), allow_private=args.allow_private,
        )
        Path(args.crawl_out).write_text(json.dumps(crawl_result, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        pages = crawl_result["pages"]
        print(f"Crawled {len(pages)} pages ({len(crawl_result['failures'])} failed)")
    else:
        raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
        pages = raw.get("pages") if isinstance(raw, dict) else raw
        if not isinstance(pages, list):
            print("Crawl data has no pages list.", file=sys.stderr)
            return 1

    index = build_index(pages)
    if not index["docs"]:
        print("No pages could be indexed.", file=sys.stderr)
        return 1
    out = Path(args.out)
    out.write_text(json.dumps(index, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"Indexed {index['doc_count']} pages, {index['term_count']} terms → {out} ({out.stat().st_size / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
