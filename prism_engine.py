"""Prism query engine and ranker.

Reads the index built by indexer.py and answers queries with:
  - BM25 scoring (title boost, length normalisation)
  - PageRank authority boost
  - quoted phrase matching, site: filters, AND / OR / NOT and -term
  - fuzzy spelling tolerance with a "did you mean" suggestion
  - snippets selected around the query terms and extractive answers

Only the Python standard library is used. static-search.js holds a browser
copy of this module for static hosting.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from collections import defaultdict
from pathlib import Path

import stemmer

ROOT = Path(__file__).resolve().parent
INDEX_PATH = ROOT / "prism-index.json"

STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "best", "by", "can", "do", "does", "for", "from",
    "how", "i", "in", "is", "it", "me", "my", "of", "on", "or", "please", "tell", "that", "the",
    "their", "this", "to", "top", "was", "what", "when", "where", "which", "who", "whom", "why",
    "will", "with", "would", "you", "your", "about", "above", "after", "again", "also", "any",
    "before", "below", "between", "down", "during", "each", "every", "here", "into", "just", "more",
    "most", "not", "off", "out", "over", "some", "than", "then", "there", "through", "under", "up",
    "very",
}

WORD_RE = re.compile(r"[a-z0-9]+(?:\+\+|#)?")
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
K1, B = 1.2, 0.75
TITLE_WEIGHT = 3.0
AUTHORITY_WEIGHT = 0.3
FUZZY_PENALTY = 0.55

_cache_lock = threading.Lock()
_cache: dict[str, object] = {"mtime": None, "data": None}


def words(text: str) -> list[str]:
    """Raw lowercase tokens (letters and numbers). Single letters are kept for terms like C and R."""
    return WORD_RE.findall((text or "").lower())


def tokenize(text: str) -> list[str]:
    """Stemmed, stop-word-free query terms."""
    return [stemmer.stem(raw) for raw in words(text) if raw not in STOP_WORDS]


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


def edit_distance(left: str, right: str, limit: int) -> int:
    """Levenshtein distance, capped at limit + 1."""
    if abs(len(left) - len(right)) > limit:
        return limit + 1
    if left == right:
        return 0
    previous = list(range(len(right) + 1))
    for i, char_left in enumerate(left, 1):
        current = [i]
        for j, char_right in enumerate(right, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1,
                               previous[j - 1] + (0 if char_left == char_right else 1)))
        previous = current
    return previous[-1]


def resolve_term(postings: dict, term: str) -> list[str]:
    """Return posting keys for a term. Falls back to near spellings (fuzzy match)."""
    if term in postings:
        return [term]
    if len(term) < 4 or term.isdigit():
        return []
    limit = 1 if len(term) <= 5 else 2
    best_distance, best_keys = limit + 1, []
    for key in postings:
        if abs(len(key) - len(term)) > limit:
            continue
        distance = edit_distance(term, key, limit)
        if distance < best_distance:
            best_distance, best_keys = distance, [key]
        elif distance == best_distance:
            best_keys.append(key)
    if best_distance > limit:
        return []
    best_keys.sort(key=lambda key: (-len(postings.get(key) or []), key))
    return best_keys[:2]


DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _doc_date(doc: dict) -> str:
    """Index date for a doc: publish date, falling back to fetch date."""
    for value in (doc.get("published") or "", doc.get("fetched_at") or ""):
        prefix = value[:10]
        if DATE_RE.match(prefix):
            return prefix
    return ""


def parse_query(query: str) -> dict:
    """Parse phrases, site:/after:/before: filters, Boolean operators and negated terms."""
    raw = (query or "").strip()
    phrases = [match.group(1).strip().lower() for match in re.finditer(r'"([^"]+)"', raw) if match.group(1).strip()]
    rest = re.sub(r'"[^"]*"', " ", raw)
    sites: list[str] = []
    after: list[str] = []
    before: list[str] = []
    tokens: list[str] = []
    pairs: list[tuple[str, str]] = []
    for piece in rest.split():
        low = piece.lower()
        if low.startswith("site:") and len(low) > 5:
            site = low[5:].strip(".,/").removeprefix("www.")
            if site and site not in sites:
                sites.append(site)
            continue
        if low.startswith(("after:", "before:")):
            kind, _, value = low.partition(":")
            value = value.strip(".,/")
            if DATE_RE.match(value):
                target = after if kind == "after" else before
                if value not in target:
                    target.append(value)
            continue
        cleaned = piece.strip("()[],")
        if not cleaned:
            continue
        if cleaned in {"AND", "OR", "NOT"}:
            tokens.append(cleaned)
            continue
        if cleaned.startswith("-") and len(cleaned) > 1:
            tokens.append("NOT")
            cleaned = cleaned[1:]
        matched_any = False
        for token in WORD_RE.findall(cleaned.lower()):
            if token in STOP_WORDS:
                continue
            stem = stemmer.stem(token)
            tokens.append(stem)
            if stem not in [item[1] for item in pairs]:
                pairs.append((token, stem))
            matched_any = True
        if not matched_any and len(cleaned) == 1:
            tokens.append(cleaned.lower())
    groups: list[list[str]] = [[]]
    negated: list[str] = []
    negate_next = False
    for token in tokens:
        if token == "OR":
            if groups[-1]:
                groups.append([])
            continue
        if token == "AND":
            continue
        if token == "NOT":
            negate_next = True
            continue
        if negate_next:
            negated.append(token)
            negate_next = False
        elif token not in groups[-1]:
            groups[-1].append(token)
    groups = [group for group in groups if group]
    terms: list[str] = []
    for group in groups:
        for token in group:
            if token not in terms:
                terms.append(token)
    return {
        "query": raw, "phrases": phrases, "sites": sites, "after": after, "before": before,
        "groups": groups, "terms": terms, "negated": negated, "pairs": pairs,
    }


def _site_matches(domain: str, site: str) -> bool:
    domain = (domain or "").lower().removeprefix("www.")
    return domain == site or domain.endswith("." + site)


def _stem_list(text: str) -> list[str]:
    return [stemmer.stem(word) for word in words(text)]


def _stem_set(text: str) -> set[str]:
    return set(_stem_list(text))


def make_snippet(doc: dict, parsed: dict) -> str:
    """Pick the sentence that best covers the query, trimmed to about 240 chars.

    Matching is token-based (stemmed), so "cat" does not count as covering
    "category". Long sentences are windowed around the first query term
    instead of being truncated from the head.
    """
    terms = set(parsed["terms"]) | set(tokenize(" ".join(parsed["phrases"])))
    text = (doc.get("description") or "") + " " + (doc.get("text") or "")
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""
    sentences = [item.strip() for item in SENTENCE_RE.split(text) if len(item.strip()) >= 25]
    best, best_score = "", -1.0
    for index, sentence in enumerate(sentences[:12]):
        overlap = len(terms & _stem_set(sentence))
        score = overlap - index * 0.05
        if score > best_score:
            best, best_score = sentence, score
    if not best or best_score <= 0:
        best = text[:240]
    snippet = best
    if len(snippet) > 260:
        lower = snippet.lower()
        anchor = -1
        for match in re.finditer(r"[a-z0-9]+(?:\+\+|#)?", lower):
            if stemmer.stem(match.group(0)) in terms:
                anchor = match.start()
                break
        if anchor > 140:
            start = lower.rfind(" ", 0, max(0, anchor - 110))
            start = start + 1 if start >= 0 else max(0, anchor - 110)
            cut = snippet[start:start + 255]
            space = cut.rfind(" ")
            window = ("…" if start > 0 else "") + cut[:space if space > 120 else len(cut)].rstrip(" ,;:") + "…"
            snippet = window
        else:
            cut = snippet[:255]
            space = cut.rfind(" ")
            snippet = cut[:space if space > 120 else 255].rstrip(" ,;:") + "…"
    return snippet


def search_index(query: str, limit: int = 10, index: dict | None = None) -> list[dict]:
    """Rank indexed pages for a query. Returns result documents with snippets."""
    index = index if index is not None else load_index()
    if not index or not index.get("docs"):
        return []
    parsed = parse_query(query)
    if not parsed["terms"] and not parsed["phrases"]:
        return []
    docs = index["docs"]
    postings = index.get("postings") or {}
    lexicon = index.get("lexicon") or {}
    lengths = index.get("lengths") or [1] * len(docs)
    avgdl = sum(lengths) / max(len(lengths), 1)
    total_docs = len(docs)

    term_keys: dict[str, list[str]] = {}
    fuzzy_penalty: dict[str, float] = {}
    for term in parsed["terms"]:
        keys = resolve_term(postings, term)
        if keys:
            term_keys[term] = keys
            if term not in keys:
                fuzzy_penalty[term] = FUZZY_PENALTY
    if not term_keys and not parsed["phrases"]:
        return []

    sites = parsed["sites"]
    if sites:
        site_ids = {doc_id for doc_id, doc in enumerate(docs)
                    if any(_site_matches(doc.get("domain") or "", site) for site in sites)}
    else:
        site_ids = None

    after = parsed.get("after") or []
    before = parsed.get("before") or []
    if after or before:
        date_ids = set()
        for doc_id, doc in enumerate(docs):
            when = _doc_date(doc)
            if not when:
                continue
            if after and when < max(after):
                continue
            if before and when > min(before):
                continue
            date_ids.add(doc_id)
    else:
        date_ids = None

    excluded: set[int] = set()
    for term in parsed["negated"]:
        if term not in postings:
            continue
        for entry in postings.get(term) or []:
            excluded.add(entry[0])

    scores: dict[int, float] = defaultdict(float)
    matched: dict[int, set[str]] = defaultdict(set)
    for term, keys in term_keys.items():
        factor = fuzzy_penalty.get(term, 1.0) / len(keys)
        for key in keys:
            entries = postings.get(key) or []
            df = len(entries)
            if not df:
                continue
            idf = math.log(1 + (total_docs - df + 0.5) / (df + 0.5))
            for entry in entries:
                doc_id, title_tf, body_tf = entry[0], entry[1], entry[2]
                tf = title_tf * TITLE_WEIGHT + body_tf
                if tf <= 0:
                    continue
                dl = lengths[doc_id] if doc_id < len(lengths) else avgdl
                denom = tf + K1 * (1 - B + B * dl / max(avgdl, 1))
                scores[doc_id] += factor * idf * tf * (K1 + 1) / denom
                matched[doc_id].add(term)

    phrase_lower = [phrase.lower() for phrase in parsed["phrases"]]
    groups = parsed["groups"]
    min_relaxed_coverage = 0.5 if len(term_keys) == len(parsed["terms"]) else 0.6
    haystacks: dict[int, str] = {}

    def haystack(doc_id: int) -> str:
        if doc_id not in haystacks:
            doc = docs[doc_id]
            haystacks[doc_id] = ((doc.get("title") or "") + " " + (doc.get("description") or "") + " " + (doc.get("text") or "")).lower()
        return haystacks[doc_id]

    def passes_filters(doc_id: int) -> bool:
        if doc_id in excluded:
            return False
        if site_ids is not None and doc_id not in site_ids:
            return False
        if date_ids is not None and doc_id not in date_ids:
            return False
        if phrase_lower:
            text = haystack(doc_id)
            if not all(phrase in text for phrase in phrase_lower):
                return False
        return True

    def rank(relaxed: bool) -> list[tuple[float, int]]:
        ranked = []
        if scores:
            candidates = list(scores.items())
        elif phrase_lower:
            candidates = [(doc_id, 0.0) for doc_id in range(len(docs))]
        else:
            candidates = []
        for doc_id, base in candidates:
            if not passes_filters(doc_id):
                continue
            have = matched.get(doc_id, set())
            if parsed["terms"] and not have:
                continue
            if groups and not relaxed:
                if not any(all(term in have for term in group) for group in groups):
                    continue
            if relaxed and len(parsed["terms"]) >= 2 and len(have) / len(parsed["terms"]) < min_relaxed_coverage:
                continue
            coverage = len(have) / max(len(parsed["terms"]), 1) if parsed["terms"] else 1.0
            score = base * (0.55 + 0.45 * coverage)
            doc = docs[doc_id]
            title_l = (doc.get("title") or "").lower()
            for phrase in phrase_lower:
                if phrase in title_l:
                    score += 3.0
                elif phrase in haystack(doc_id):
                    score += 1.0
            title_stems = [stemmer.stem(word) for word in words(title_l)]
            title_stem_set = set(title_stems)
            stemmed_title = " ".join(title_stems)
            heading_stem_set = _stem_set(doc.get("headings") or "") if doc.get("headings") else set()
            for term in parsed["terms"]:
                if term in title_stem_set:
                    score += 1.5
                    if stemmed_title == term or stemmed_title.startswith(term + " "):
                        score += 1.0
                if term in heading_stem_set:
                    score += 0.8
            description_l = (doc.get("description") or "").lower()
            # Definition patterns use the raw query words ("programming is"),
            # not stems ("program is"), which would never match real text.
            raw_terms = [raw.lower() for raw, _stem in parsed["pairs"]] or list(parsed["terms"])
            for term in raw_terms:
                if re.match(r"^(?:the )?" + re.escape(term) + r" (?:is|are|was|were|refers to)\b", description_l):
                    score += 1.2
                    break
            authority = float(doc.get("authority") or 0.0)
            score *= 1 + AUTHORITY_WEIGHT * authority
            ranked.append((score, doc_id))
        return ranked

    ranked = rank(relaxed=False)
    if not ranked and groups:
        ranked = rank(relaxed=True)
    ranked.sort(key=lambda item: (-item[0], item[1]))
    results = []
    for score, doc_id in ranked[:limit]:
        doc = dict(docs[doc_id])
        doc["provider"] = "Prism Index"
        doc["score"] = round(score, 4)
        doc["snippet"] = make_snippet(doc, parsed)
        results.append(doc)
    return results


def suggest(query: str, index: dict | None = None) -> str | None:
    """Return a corrected query when a term was matched only by fuzzy spelling."""
    index = index if index is not None else load_index()
    if not index:
        return None
    postings = index.get("postings") or {}
    lexicon = index.get("lexicon") or {}
    parsed = parse_query(query)
    substituted: dict[str, str] = {}
    for term in parsed["terms"]:
        keys = resolve_term(postings, term)
        if keys and term not in keys:
            substituted[term] = lexicon.get(keys[0], keys[0])
    if not substituted:
        return None
    words_out = [substituted.get(stem, raw) for raw, stem in parsed["pairs"]]
    words_out = [word for word in words_out if word]
    if parsed["phrases"]:
        words_out.append(" ".join(f'"{phrase}"' for phrase in parsed["phrases"]))
    for site in parsed.get("sites") or []:
        words_out.append(f"site:{site}")
    for value in parsed.get("after") or []:
        words_out.append(f"after:{value}")
    for value in parsed.get("before") or []:
        words_out.append(f"before:{value}")
    suggestion = " ".join(words_out).strip()
    if not suggestion or suggestion.lower() == parsed["query"].lower():
        return None
    return suggestion


def extractive_answer(query: str, docs: list[dict]) -> dict | None:
    """Pick the best matching sentences from the top indexed pages.

    Description sentences are preferred, but body sentences are considered
    too (with a small penalty), so a page whose strongest statement is not
    in its meta description can still answer. Term matching is stemmed and
    token-based rather than substring-based.
    """
    if not docs:
        return None
    terms = tokenize(query)
    term_set = set(terms)
    picks = []
    for rank, doc in enumerate(docs[:3]):
        best, best_score = None, 0.0
        for source_text, penalty in ((doc.get("description") or "", 0.0),
                                     (doc.get("text") or "", 0.15)):
            if len(source_text) < 35:
                continue
            sentences = [item.strip() for item in SENTENCE_RE.split(source_text) if len(item.strip()) >= 30]
            for sentence in sentences:
                lower = sentence.lower()
                stems = _stem_list(sentence)
                overlap = len(term_set & set(stems)) if terms else 0
                score = 1.2 * overlap / max(len(terms), 1) + (0.4 - 0.1 * rank) - penalty
                if terms and stems and (stems[0] in term_set or (len(stems) > 1 and stems[0] == "the" and stems[1] in term_set)):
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


def search(query: str, limit: int = 10, index: dict | None = None) -> dict:
    """Full engine call: results, extractive answer, spelling suggestion and timing."""
    started = time.perf_counter()
    index = index if index is not None else load_index()
    if not index or not index.get("docs"):
        return {"query": query, "results": [], "total": 0, "answer": None,
                "suggestion": None, "took_ms": 0.0}
    results = search_index(query, limit, index)
    answer = extractive_answer(query, results) if results else None
    suggestion = suggest(query, index)
    return {
        "query": query,
        "results": results,
        "total": len(results),
        "answer": answer,
        "suggestion": suggestion,
        "took_ms": round((time.perf_counter() - started) * 1000, 1),
    }
