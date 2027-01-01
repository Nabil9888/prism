#!/usr/bin/env python3
"""Prism indexer: builds the inverted index and PageRank from crawled pages.

Usage:
    python3 indexer.py                              # index crawl-data.json
    python3 indexer.py --seeds seeds.txt --depth 1  # crawl first, then index

Output: prism-index.json (documents, postings, lengths, authority).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import bangla
import prism_engine
import stemmer
import web_crawler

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


def _key_pairs(text: str) -> list[tuple[str, str]]:
    """Return (surface token, posting key) pairs after stop-word removal.

    Bangla words yield a normalized Bangla key plus a phonetic Banglish key.
    Latin words yield their stem plus a phonetic key when it differs.
    """
    pairs = []
    for token in prism_engine.words(text):
        if prism_engine.is_stop_word(token):
            continue
        primary, extras = bangla.token_keys(token, stemmer.stem)
        pairs.append((token, primary))
        pairs.extend((token, key) for key in extras)
    return pairs


def _bangla_fields(title: str, description: str, text: str) -> tuple[str, str]:
    """Return (normalized Bangla text, phonetic Banglish text) for storage."""
    parts = [bangla.normalize_bangla(part) for part in (title, description, text)
             if part and bangla.contains_bangla(part)]
    if not parts:
        return "", ""
    bangla_text = " ".join(parts)
    romanized = bangla.transliterate_bangla(bangla_text)
    phonetic = " ".join(bangla.banglish_phonetic(word) for word in prism_engine.words(romanized))
    return bangla_text, phonetic


def build_index(raw_pages: list[dict], built_at: str | None = None) -> dict:
    """Create documents, postings and authority scores from crawled pages."""
    docs: list[dict] = []
    seen_urls: set[str] = set()
    seen_titles: set[tuple[str, str]] = set()
    seen_content: set[str] = set()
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
        content_hash = hashlib.md5(
            (title.lower() + "\n" + (page.get("description") or "").lower() + "\n" + (page.get("text") or "").lower()).encode("utf-8")
        ).hexdigest()
        if content_hash in seen_content:
            continue
        seen_urls.add(url)
        seen_titles.add(title_key)
        seen_content.add(content_hash)
        docs.append(page)
    url_to_id = {doc["url"]: index for index, doc in enumerate(docs)}
    ranks = compute_pagerank(docs, url_to_id)
    max_rank = max(ranks) if ranks else 1.0

    postings: dict[str, list[list[int]]] = {}
    lengths: list[int] = []
    stored: list[dict] = []
    surface: dict[str, Counter] = {}
    for doc_id, page in enumerate(docs):
        title = bangla.normalize_bangla(page.get("title") or "")
        headings = bangla.normalize_bangla(page.get("headings") or "")
        description = bangla.normalize_bangla(page.get("description") or "")
        text = bangla.normalize_bangla(page.get("text") or "")
        body = description + " " + text
        title_pairs = _key_pairs(title)
        body_pairs = _key_pairs(body)
        for token, key in title_pairs + body_pairs:
            surface.setdefault(key, Counter())[token] += 1
        title_counts = Counter(key for _token, key in title_pairs)
        body_counts = Counter(key for _token, key in body_pairs)
        # BM25 length is the raw word count (not the expanded key count): a
        # long page repeating a term must not look as short as a stub.
        title_len = sum(1 for token in prism_engine.words(title) if not prism_engine.is_stop_word(token))
        body_len = sum(1 for token in prism_engine.words(body) if not prism_engine.is_stop_word(token))
        lengths.append(title_len + body_len)
        for term in set(title_counts) | set(body_counts):
            postings.setdefault(term, []).append([doc_id, title_counts.get(term, 0), body_counts.get(term, 0)])
        bangla_text, banglish_text = _bangla_fields(title, description, text)
        authority = round(ranks[doc_id] / max_rank, 6) if max_rank else 0.0
        stored.append({
            "url": page["url"],
            "domain": page.get("domain") or "",
            "title": title,
            "headings": headings,
            "description": description,
            "text": text,
            "bangla": bangla_text,
            "banglish": banglish_text,
            "published": page.get("published") or "",
            "fetched_at": page.get("fetched_at") or "",
            "provider": "Prism",
            "language": page.get("language") or "",
            "site_name": page.get("site_name") or "",
            "favicon": page.get("favicon") or "",
            "authority": authority,
        })
    lexicon = {term: counter.most_common(1)[0][0] for term, counter in surface.items() if counter}
    return {
        "name": "Prism",
        "version": 5,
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
    ap.add_argument("--engine", choices=("crawl4ai", "crawlee", "commoncrawl"), default="crawl4ai",
                    help="Crawl engine used with --seeds.")
    ap.add_argument("--depth", type=int, default=0)
    ap.add_argument("--max-pages", type=int, default=0, help="Page limit (0 = no limit).")
    ap.add_argument("--max-links", type=int, default=20)
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--delay", type=float, default=1.0)
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--any-host", action="store_true", help="Follow links to other hosts too.")
    ap.add_argument("--time-limit", type=float, default=0.0)
    ap.add_argument("--crawl-out", default=str(ROOT / "crawl-data.json"))
    ap.add_argument("--state", default=None, help="Checkpoint file for resumable crawls.")
    ap.add_argument("--resume", action="store_true", help="Resume from --state.")
    ap.add_argument("--incremental", action="store_true", help="Merge new pages into an existing crawl-data file.")
    args = ap.parse_args()

    if args.seeds:
        seeds = web_crawler.read_seeds(Path(args.seeds))
        if not seeds:
            print("No seed URLs found.", file=sys.stderr)
            return 1
        limit_text = f"max {args.max_pages} pages" if args.max_pages else "no page limit"
        print(f"Crawling {len(seeds)} seeds with {args.engine} | depth {args.depth} | {limit_text}")
        crawl_result = web_crawler.crawl(
            seeds, depth=args.depth, max_pages=args.max_pages, max_links=args.max_links,
            workers=args.workers, delay=args.delay, same_host=not args.any_host,
            time_limit=args.time_limit, timeout=args.timeout, engine=args.engine,
            state_path=args.state, resume=args.resume,
        )
        if args.incremental and Path(args.crawl_out).exists():
            try:
                old = json.loads(Path(args.crawl_out).read_text(encoding="utf-8"))
                old_pages = old.get("pages") if isinstance(old, dict) else old
                if isinstance(old_pages, list):
                    by_url = {page.get("url"): page for page in old_pages if page.get("url")}
                    for page in crawl_result.get("pages") or []:
                        if page.get("url"):
                            by_url[page["url"]] = page
                    crawl_result["pages"] = list(by_url.values())
            except (OSError, ValueError):
                pass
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
