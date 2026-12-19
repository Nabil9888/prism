"""Prism Index: Prism's own small web index, ranker and answer extractor.

The index is built by build_index.py and stored in prism-index.json. This
module loads the index and ranks pages with BM25. It uses only the Python
standard library.
"""
from __future__ import annotations

import json
import math
import re
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INDEX_PATH = ROOT / "prism-index.json"

STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "best", "by", "can", "do", "does", "for", "from",
    "how", "i", "in", "is", "it", "me", "my", "of", "on", "or", "please", "tell", "that", "the",
    "their", "this", "to", "top", "was", "what", "when", "where", "which", "who", "whom", "why",
    "will", "with", "would", "you", "your", "about", "above", "after", "again", "also", "any",
    "before", "below", "between", "down", "during", "each", "every", "here", "into", "just", "more",
    "most", "off", "out", "over", "some", "than", "then", "there", "through", "under", "up", "very",
}

TOKEN_RE = re.compile(r"[a-z0-9]+")
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
K1, B = 1.2, 0.75
TITLE_WEIGHT = 3.0

_cache_lock = threading.Lock()
_cache: dict[str, object] = {"mtime": None, "data": None}


def stem(word: str) -> str:
    """A small suffix stripper shared by the indexer, the server and the browser."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    if len(word) > 5 and word.endswith("ing"):
        return word[:-3]
    if len(word) > 4 and word.endswith("ed"):
        return word[:-2]
    return word


def tokenize(text: str) -> list[str]:
    tokens = []
    for raw in TOKEN_RE.findall((text or "").lower()):
        if len(raw) > 1 and raw not in STOP_WORDS:
            tokens.append(stem(raw))
    return tokens


def load_index(path: str | Path = INDEX_PATH) -> dict | None:
    path = Path(path)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    with _cache_lock:
        if _cache["mtime"] == mtime and _cache["data"] is not None:
            return _cache["data"]  # type: ignore[return-value]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    with _cache_lock:
        _cache["mtime"] = mtime
        _cache["data"] = data
    return data


def _resolve_terms(postings: dict, term: str) -> list[str]:
    if term in postings:
        return [term]
    if len(term) >= 4:
        return [key for key in postings if key.startswith(term)][:8]
    return []


def search_index(query: str, limit: int = 10, index: dict | None = None) -> list[dict]:
    """Rank indexed pages for a query with BM25, a title boost and a phrase bonus."""
    index = index if index is not None else load_index()
    if not index or not index.get("docs"):
        return []
    terms = tokenize(query)
    if not terms:
        return []
    docs = index["docs"]
    postings = index.get("postings") or {}
    lengths = index.get("lengths") or [1] * len(docs)
    avgdl = sum(lengths) / max(len(lengths), 1)
    total_docs = len(docs)
    scores: dict[int, float] = {}
    matched: dict[int, set[str]] = {}
    for term in terms:
        for key in _resolve_terms(postings, term):
            entries = postings.get(key) or []
            df = len(entries)
            if not df:
                continue
            idf = math.log(1 + (total_docs - df + 0.5) / (df + 0.5))
            for entry in entries:
                doc_id, title_tf, desc_tf = entry[0], entry[1], entry[2]
                tf = title_tf * TITLE_WEIGHT + desc_tf
                if tf <= 0:
                    continue
                dl = lengths[doc_id] if doc_id < len(lengths) else avgdl
                denom = tf + K1 * (1 - B + B * dl / max(avgdl, 1))
                scores[doc_id] = scores.get(doc_id, 0.0) + idf * tf * (K1 + 1) / denom
                matched.setdefault(doc_id, set()).add(term)
    if not scores:
        return []
    phrase = " ".join(terms)
    ranked = []
    for doc_id, score in scores.items():
        doc = docs[doc_id]
        title = (doc.get("title") or "").lower()
        description = (doc.get("description") or "").lower()
        coverage = len(matched.get(doc_id, ())) / len(terms)
        if len(terms) >= 2 and coverage < 0.6:
            continue
        score *= 0.5 + 0.5 * coverage
        if phrase and phrase in title:
            score += 4.0
        elif phrase and phrase in description:
            score += 1.5
        if phrase and title.startswith(phrase):
            score += 2.0
        if title == phrase:
            score += 6.0
        ranked.append((score, doc_id))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    results = []
    for score, doc_id in ranked[:limit]:
        doc = dict(docs[doc_id])
        doc["provider"] = "Prism Index"
        doc["score"] = round(score, 4)
        results.append(doc)
    return results


def extractive_answer(query: str, docs: list[dict]) -> dict | None:
    """Pick the best matching sentences from the top indexed pages."""
    if not docs:
        return None
    terms = tokenize(query)
    picks = []
    for rank, doc in enumerate(docs[:3]):
        description = doc.get("description") or ""
        if len(description) < 35:
            continue
        sentences = [item.strip() for item in SENTENCE_RE.split(description) if len(item.strip()) >= 30]
        best, best_score = None, 0.0
        for sentence in sentences:
            lower = sentence.lower()
            overlap = sum(1 for term in terms if term in lower) if terms else 0
            score = 1.2 * overlap / max(len(terms), 1) + (0.4 - 0.1 * rank)
            if terms and any(lower.startswith(term) or lower.startswith("the " + term) for term in terms):
                score += 1.0
            if re.search(r"\b(is|are|was|were|refers to|means|defined as|known as|consists of|process by which)\b", lower):
                score += 0.4
            if re.match(r"^(it also|this article|this page|learn|in this article|read more|discover|explore|find|the following)\b", lower):
                score -= 0.8
            if score > best_score:
                best, best_score = sentence, score
        if best and best_score >= 0.9:
            picks.append((best_score, best, doc))
    if not picks:
        return None
    picks.sort(key=lambda item: item[0], reverse=True)
    chosen, seen, citations = [], set(), []
    for _, sentence, doc in picks:
        key = sentence.lower()[:100]
        if key in seen or doc["url"] in [item[2]["url"] for item in chosen]:
            continue
        seen.add(key)
        chosen.append((0, sentence, doc))
        citations.append({"title": doc["title"], "url": doc["url"], "domain": doc["domain"]})
        if len(chosen) == 2:
            break
    if not chosen:
        return None
    text = " ".join(
        f"{sentence.rstrip(' .…')}… [{index + 1}]" if sentence.endswith(("…", "...")) else f"{sentence.rstrip()} [{index + 1}]"
        for index, (_, sentence, _) in enumerate(chosen)
    )
    return {
        "text": text,
        "citations": citations,
        "kind": "index",
        "label": "Prism Index",
        "note": "Selected from Prism's own web index. Open the linked pages to check details.",
    }
