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
import os
import re
import sqlite3
import threading
import time
from collections import defaultdict
from pathlib import Path

import bangla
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

# Include the Bangla block so vowel signs and hasanta stay inside one token.
WORD_RE = re.compile(r"[\w\u0980-\u09FF]+(?:\+\+|#)?", re.UNICODE)
TOKEN_RE = WORD_RE
MIN_FUZZY_LENGTH = 4
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
K1, B = 1.2, 0.75
TITLE_WEIGHT = 3.0
AUTHORITY_WEIGHT = 0.001
PHONETIC_WEIGHT = 0.45

_cache_lock = threading.Lock()
_cache: dict[str, object] = {"mtime": None, "data": None}
_vocab_lock = threading.Lock()
_vocab_cache: dict[str, object] = {"index": None, "counts": None, "trie": None}


def words(text: str) -> list[str]:
    """Raw lowercase tokens (letters and numbers). Single letters are kept for terms like C and R."""
    value = str(text or "")
    if bangla.BANGLA_ANY_RE.search(value):
        value = bangla.normalize_bangla(value)
    return WORD_RE.findall(value.lower())


def is_stop_word(token: str) -> bool:
    return token in STOP_WORDS or token in bangla.BANGLA_STOP_WORDS


def token_keys(token: str) -> tuple[str, list[str]]:
    """Primary key plus phonetic keys for one raw token."""
    return bangla.token_keys(token, stemmer.stem)


def expanded_keys(text: str) -> list[str]:
    """All posting keys for every word in text (primary plus phonetic)."""
    keys = []
    for word in words(text):
        primary, extras = token_keys(word)
        keys.append(primary)
        keys.extend(extras)
    return keys


def tokenize(text: str) -> list[str]:
    """Stemmed, stop-word-free query terms with their phonetic keys."""
    keys = []
    for raw in words(text):
        if is_stop_word(raw):
            continue
        primary, extras = token_keys(raw)
        keys.append(primary)
        keys.extend(extras)
    return keys


def _contains_subsequence(tokens: list[str], needle: list[str]) -> bool:
    """True when needle appears as a contiguous run inside tokens."""
    if not needle:
        return True
    if len(needle) > len(tokens):
        return False
    for index in range(len(tokens) - len(needle) + 1):
        if tokens[index:index + len(needle)] == needle:
            return True
    return False


def doc_contains_term(doc: dict, term: str) -> bool:
    """True when term is a whole-word token in one of the document fields."""
    fields = (doc.get("title"), doc.get("headings"), doc.get("url"),
              doc.get("description"), doc.get("text"))
    return any(term in set(expanded_keys(value or "")) for value in fields)


def doc_contains_phrase(doc: dict, phrase: str) -> bool:
    """True when phrase appears as whole words in one document field."""
    needle = words(phrase)
    if not needle:
        return True
    for value in (doc.get("title"), doc.get("headings"), doc.get("url"),
                  doc.get("description"), doc.get("text")):
        if _contains_subsequence(words(value or ""), needle):
            return True
    return False


def tokenize_exact(text: str) -> list[str]:
    """Return lowercase unstemmed whole-word tokens. Never drop short words like 'hi'."""
    if not text:
        return []
    return [token.lower() for token in TOKEN_RE.findall(str(text))]


def allow_fuzzy_or_prefix(token: str) -> bool:
    """Block prefix/fuzzy expansion for short tokens (<= 3 chars)."""
    return len(token) >= MIN_FUZZY_LENGTH


def contains_exact_phrase(text: str, phrase: str) -> bool:
    """Check whole-word phrase boundaries so 'hi' never matches 'his' or 'Buddhist'."""
    phrase_tokens = tokenize_exact(phrase)
    if not phrase_tokens:
        return False
    boundary = r"[^\W_]"
    pattern = r"(?<!" + boundary + r")" + r"\W+".join(re.escape(token) for token in phrase_tokens) + r"(?!" + boundary + r")"
    return re.search(pattern, str(text), flags=re.IGNORECASE | re.UNICODE) is not None


def _url_match_key(value: str) -> str:
    """Normalize a URL for exact-URL query matching."""
    text = (value or "").strip().lower()
    text = re.sub(r"^https?://(?:www\.)?", "", text)
    text = text.split("#", 1)[0].split("?", 1)[0]
    return text.rstrip("/")


def _is_url_query(value: str) -> bool:
    """True when the query looks like a single URL (no spaces)."""
    text = (value or "").strip()
    return bool(re.match(r"^(?:https?://)?[\w.-]+\.[a-z]{2,}(?:/|$)", text, re.I)) and " " not in text


def strict_filter_and_rank(docs, query, index_exact=None):
    """Return only documents containing every query token as an exact whole word."""
    query_tokens = tokenize_exact(query)
    if not query_tokens:
        return []
    query_url_key = _url_match_key(query)
    query_is_url = _is_url_query(query)

    candidate_ids = None
    if index_exact is not None:
        for token in query_tokens:
            postings = index_exact.get(token)
            if not postings:
                return []
            if isinstance(postings, dict):
                ids = set(postings.keys())
            else:
                ids = {entry[0] if isinstance(entry, (list, tuple)) else entry
                       for entry in postings}
            candidate_ids = ids if candidate_ids is None else (candidate_ids & ids)
            if not candidate_ids:
                return []

    ranked = []
    for index, doc in enumerate(docs):
        doc_id = doc.get("id", doc.get("doc_id", index))
        if candidate_ids is not None and doc_id not in candidate_ids:
            continue

        title = doc.get("title", "")
        raw_headings = doc.get("headings", "")
        headings = " ".join(raw_headings) if isinstance(raw_headings, list) else str(raw_headings or "")
        url = doc.get("url", "")
        body = doc.get("body")
        if body is None:
            body = (doc.get("text") or "") + " " + (doc.get("description") or "")

        title_tokens = tokenize_exact(title)
        heading_tokens = tokenize_exact(headings)
        url_tokens = tokenize_exact(url)
        body_tokens = tokenize_exact(body)

        all_tokens = set(title_tokens) | set(heading_tokens) | set(url_tokens) | set(body_tokens)
        if not all(token in all_tokens for token in query_tokens):
            continue

        phrase_bonus = 0.0
        if contains_exact_phrase(title, query):
            phrase_bonus += 50.0
        elif contains_exact_phrase(headings, query):
            phrase_bonus += 20.0
        elif contains_exact_phrase(body, query):
            phrase_bonus += 5.0

        url_bonus = 80.0 if (query_is_url and _url_match_key(url) == query_url_key) else 0.0
        relevance = (
            url_bonus
            + phrase_bonus
            + sum(title_tokens.count(token) for token in query_tokens) * 10.0
            + sum(heading_tokens.count(token) for token in query_tokens) * 5.0
            + sum(url_tokens.count(token) for token in query_tokens) * 4.0
            + min(sum(body_tokens.count(token) for token in query_tokens), 20) * 1.0
        )
        score = relevance + float(doc.get("pagerank", doc.get("authority", 0.0)) or 0.0) * 0.05
        ranked.append((score, doc))

    ranked.sort(key=lambda item: item[0], reverse=True)
    return [doc for _, doc in ranked]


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
    """Damerau-Levenshtein distance (OSA), capped at limit + 1.

    Adjacent transpositions count as one edit.
    """
    if abs(len(left) - len(right)) > limit:
        return limit + 1
    if left == right:
        return 0
    # Full matrix is fine for short vocabulary words.
    len1, len2 = len(left), len(right)
    # Use two previous rows plus current.
    prev2 = list(range(len2 + 1))
    prev1 = [0] * (len2 + 1)
    # initialize first row
    for j in range(len2 + 1):
        prev1[j] = j
    for i in range(1, len1 + 1):
        cur = [i] + [0] * len2
        for j in range(1, len2 + 1):
            cost = 0 if left[i - 1] == right[j - 1] else 1
            cur[j] = min(prev1[j] + 1, cur[j - 1] + 1, prev1[j - 1] + cost)
            if i > 1 and j > 1 and left[i - 1] == right[j - 2] and left[i - 2] == right[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        if min(cur) > limit:
            return limit + 1
        prev2, prev1 = prev1, cur
    return prev1[len2] if prev1[len2] <= limit else limit + 1


def resolve_term(postings: dict, term: str) -> list[str]:
    """Return the exact posting key for term, or an empty list."""
    return [term] if term in postings else []


def _build_trie(counts: dict[str, int]) -> dict:
    """Prefix trie of words of 2+ letters. The "" key holds (word, count) at a word end."""
    trie: dict = {}
    for word, count in counts.items():
        if len(word) < 2:
            continue
        node = trie
        for char in word:
            node = node.setdefault(char, {})
        node[""] = (word, count)
    return trie


def word_counts(index: dict) -> dict[str, int]:
    """Count each lowercase word in the index documents (cached per index)."""
    return _spelling_data(index)[0]


def _spelling_data(index: dict) -> tuple[dict[str, int], dict]:
    """Word counts and a prefix trie for spelling correction (cached per index)."""
    with _vocab_lock:
        if _vocab_cache["index"] is index and _vocab_cache["counts"] is not None:
            return _vocab_cache["counts"], _vocab_cache["trie"]  # type: ignore[return-value]
    counts: dict[str, int] = defaultdict(int)
    for doc in index.get("docs") or []:
        text = (doc.get("title") or "") + " " + (doc.get("description") or "") + " " + (doc.get("text") or "")
        for word in words(text):
            if not is_stop_word(word):
                counts[word] += 1
    result = dict(counts)
    trie = _build_trie(result)
    with _vocab_lock:
        _vocab_cache["index"] = index
        _vocab_cache["counts"] = result
        _vocab_cache["trie"] = trie
    return result, trie


def correct_word(word: str, vocabulary: dict[str, int], trie: dict | None = None) -> str:
    """Return the closest common word in the index when word is not in it."""
    if word in vocabulary or not allow_fuzzy_or_prefix(word) or word.isdigit():
        return word
    limit = 1 if len(word) <= 5 else 2
    best_word, best_score = word, 0.0
    for candidate, count in vocabulary.items():
        if abs(len(candidate) - len(word)) > limit:
            continue
        distance = edit_distance(word, candidate, limit)
        if 0 < distance <= limit:
            score = count / (distance * distance)
            if score > best_score or (score == best_score and best_score > 0 and candidate < best_word):
                best_word, best_score = candidate, score
    return best_word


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
    variants: dict[str, list[str]] = {}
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
        for token in words(cleaned):
            if is_stop_word(token):
                continue
            primary, extras = token_keys(token)
            tokens.append(primary)
            if primary not in [item[1] for item in pairs]:
                pairs.append((token, primary))
            variants.setdefault(primary, [primary])
            for extra in extras:
                if extra not in variants[primary]:
                    variants[primary].append(extra)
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
        "variants": variants,
    }


def _site_matches(domain: str, site: str) -> bool:
    domain = (domain or "").lower().removeprefix("www.")
    return domain == site or domain.endswith("." + site)


def _stem_list(text: str) -> list[str]:
    return expanded_keys(text)


def _stem_set(text: str) -> set[str]:
    return set(_stem_list(text))


def _field_keys(text: str) -> tuple[list[str], set[str], set[str]]:
    """Return (primary keys in order, primary set, all keys with phonetic)."""
    primary_list: list[str] = []
    primary_set: set[str] = set()
    all_keys: set[str] = set()
    for word in words(text):
        primary, extras = token_keys(word)
        primary_list.append(primary)
        primary_set.add(primary)
        all_keys.add(primary)
        all_keys.update(extras)
    return primary_list, primary_set, all_keys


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
        for match in WORD_RE.finditer(lower):
            primary, extras = token_keys(match.group(0))
            if primary in terms or any(extra in terms for extra in extras):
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


SYNONYM_PATH = ROOT / "synonyms.json"

def load_synonyms() -> dict[str, list[str]]:
    """Load synonym groups from synonyms.json."""
    try:
        data = json.loads(SYNONYM_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    mapping: dict[str, list[str]] = {}
    for group in (data.get("groups") if isinstance(data, dict) else []) or []:
        if not isinstance(group, list):
            continue
        tokens = [str(item).strip().lower() for item in group if str(item).strip()]
        for token in tokens:
            mapping.setdefault(token, [])
            for other in tokens:
                if other != token and other not in mapping[token]:
                    mapping[token].append(other)
    return mapping

SYNONYMS = load_synonyms()

def _click_db_path():
    return Path(os.environ.get("CLICK_DB_PATH", str(ROOT / "clicks.sqlite3")))

def _click_counts_for(query: str) -> dict[int, int]:
    if os.environ.get("DISABLE_CLICK_LEARNING", "").strip() == "1":
        return {}
    normalized = (query or "").strip().lower()[:200]
    if not normalized:
        return {}
    try:
        conn = sqlite3.connect(str(_click_db_path()))
        conn.execute("CREATE TABLE IF NOT EXISTS clicks (query TEXT NOT NULL, doc_id INTEGER NOT NULL, count INTEGER NOT NULL, PRIMARY KEY (query, doc_id))")
        rows = conn.execute("SELECT doc_id, count FROM clicks WHERE query = ?", (normalized,)).fetchall()
        conn.close()
        return {int(row[0]): int(row[1]) for row in rows}
    except Exception:
        return {}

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

    variants = parsed.get("variants") or {}
    term_keys: dict[str, list[str]] = {}
    for term in parsed["terms"]:
        keys = [key for key in variants.get(term, [term]) if key in postings]
        if keys:
            term_keys[term] = keys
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
        for key in variants.get(term, [term]):
            for entry in postings.get(key) or []:
                excluded.add(entry[0])

    scores: dict[int, float] = defaultdict(float)
    matched: dict[int, set[str]] = defaultdict(set)
    for term, keys in term_keys.items():
        primary_key = (variants.get(term) or [term])[0]
        for key in keys:
            entries = postings.get(key) or []
            df = len(entries)
            if not df:
                continue
            idf = math.log(1 + (total_docs - df + 0.5) / (df + 0.5))
            # Exact matches keep full weight; phonetic matches count less so
            # exact title/Bangla matches rank first.
            weight = 1.0 if key == primary_key else PHONETIC_WEIGHT
            for entry in entries:
                doc_id, title_tf, body_tf = entry[0], entry[1], entry[2]
                tf = title_tf * TITLE_WEIGHT + body_tf
                if tf <= 0:
                    continue
                dl = lengths[doc_id] if doc_id < len(lengths) else avgdl
                denom = tf + K1 * (1 - B + B * dl / max(avgdl, 1))
                scores[doc_id] += weight * idf * tf * (K1 + 1) / denom
                matched[doc_id].add(term)

    phrase_lower = [phrase.lower() for phrase in parsed["phrases"]]
    phrase_words = [words(phrase) for phrase in phrase_lower]
    groups = parsed["groups"]
    query_stemmed = " ".join(parsed["terms"])
    multi_term = len(parsed["terms"]) > 1
    raw_query = (query or "").strip()
    query_url_key = _url_match_key(raw_query)
    query_is_url = _is_url_query(raw_query)
    def passes_filters(doc_id: int) -> bool:
        if doc_id in excluded:
            return False
        if site_ids is not None and doc_id not in site_ids:
            return False
        if date_ids is not None and doc_id not in date_ids:
            return False
        if phrase_lower:
            doc = docs[doc_id]
            if not all(doc_contains_phrase(doc, phrase) for phrase in phrase_lower):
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
            doc = docs[doc_id]
            title_words, title_exact, title_keys = _field_keys(doc.get("title") or "")
            stemmed_title = " ".join(title_words)
            _, heading_exact, heading_keys = _field_keys(doc.get("headings") or "")
            _, url_exact, url_keys = _field_keys(doc.get("url") or "")
            body_text = (doc.get("description") or "") + " " + (doc.get("text") or "")
            body_words = words(body_text)
            _, _, body_keys = _field_keys(body_text)
            doc_keys = title_keys | heading_keys | url_keys | body_keys
            have = {term for term in parsed["terms"]
                    if any(key in doc_keys for key in variants.get(term, [term]))}
            if parsed["terms"] and not have:
                continue
            if groups:
                if not any(all(term in have for term in group) for group in groups):
                    continue
            coverage = len(have) / max(len(parsed["terms"]), 1) if parsed["terms"] else 1.0
            score = base * (0.55 + 0.45 * coverage)
            haystack_words = title_words + body_words
            for phrase in phrase_words:
                if _contains_subsequence(title_words, phrase):
                    score += 3.0
                elif _contains_subsequence(haystack_words, phrase):
                    score += 1.0
            if multi_term and stemmed_title == query_stemmed:
                score += 3.0
            if query_is_url and _url_match_key(doc.get("url") or "") == query_url_key:
                score += 5.0
            for term in parsed["terms"]:
                primary = (variants.get(term) or [term])[0]
                if primary in title_exact:
                    score += 1.5
                    if stemmed_title == primary or stemmed_title.startswith(primary + " "):
                        score += 1.0
                if primary in heading_exact:
                    score += 1.0
                if primary in url_exact:
                    score += 1.0
            description_l = (doc.get("description") or "").lower()
            # Definition patterns use the raw query words ("programming is"),
            # not stems ("program is"), which would never match real text.
            raw_terms = [raw.lower() for raw, _stem in parsed["pairs"]] or list(parsed["terms"])
            for term in raw_terms:
                if re.match(r"^(?:the )?" + re.escape(term) + r" (?:is|are|was|were|refers to)\b", description_l):
                    score += 1.2
                    break
            authority = float(doc.get("authority") or 0.0)
            score += AUTHORITY_WEIGHT * authority
            clicks = click_counts.get(doc_id, 0)
            if clicks:
                score *= 1 + min(0.25, 0.06 * math.log1p(clicks))
            ranked.append((score, doc_id))
        return ranked

    click_counts = _click_counts_for(query)
    ranked = rank(relaxed=False)
    ranked.sort(key=lambda item: (-item[0], item[1]))
    results = []
    for score, doc_id in ranked[:limit]:
        doc = dict(docs[doc_id])
        doc["provider"] = "Prism"
        doc["score"] = round(score, 4)
        doc["snippet"] = make_snippet(doc, parsed)
        doc["doc_id"] = doc_id
        results.append(doc)
    return results


def suggest(query: str, index: dict | None = None) -> str | None:
    """Return a corrected query when a query word is misspelled."""
    index = index if index is not None else load_index()
    if not index:
        return None
    vocabulary, trie = _spelling_data(index)
    parsed = parse_query(query)
    corrected: dict[str, str] = {}
    for raw, _stem in parsed["pairs"]:
        fixed = correct_word(raw, vocabulary, trie)
        if fixed != raw:
            corrected[raw] = fixed
    if not corrected:
        return None
    words_out = [corrected.get(raw, raw) for raw, _stem in parsed["pairs"]]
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


def complete(query: str, limit: int = 8, index: dict | None = None) -> list[str]:
    """Return query suggestions that complete the last word from the index vocabulary."""
    raw = (query or "").strip().lower()
    match = re.search(r"([a-z0-9]*)$", raw)
    if not raw or match is None:
        return []
    prefix = match.group(1)
    base = raw[:match.start(1)].strip()
    if not allow_fuzzy_or_prefix(prefix):
        return []
    index = index if index is not None else load_index()
    if not index:
        return []
    counts, trie = _spelling_data(index)
    node: dict | None = trie
    for char in prefix:
        node = node.get(char) if node is not None else None
        if node is None:
            break
    found: list[tuple[int, str]] = []
    if node is not None:
        stack = [node]
        visited = 0
        while stack and visited < 5000:
            current = stack.pop()
            visited += 1
            end = current.get("")
            if end:
                found.append((end[1], end[0]))
            for key, child in current.items():
                if key != "":
                    stack.append(child)
    if not found:
        if not base:
            fixed = correct_word(prefix, counts, trie)
            if fixed != prefix:
                return [fixed]
        return []
    found.sort(key=lambda item: (-item[0], item[1]))
    suggestions: list[str] = []
    for _, word in found:
        suggestion = f"{base} {word}".strip()
        if suggestion not in suggestions:
            suggestions.append(suggestion)
        if len(suggestions) >= max(1, limit):
            break
    return suggestions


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
        "label": "Prism",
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
    parsed = parse_query(query)
    suggestion = suggest(query, index)
    corrected_query = None
    if not results and suggestion and suggestion != query:
        corrected_results = search_index(suggestion, limit, index)
        if corrected_results:
            results = corrected_results
            if len(parsed["pairs"]) <= 1:
                corrected_query = suggestion
    if corrected_query:
        answer = extractive_answer(corrected_query, results) if results else None
    else:
        answer = extractive_answer(query, results) if results else None
    suggestion = None if corrected_query else suggestion
    return {
        "query": query,
        "results": results,
        "total": len(results),
        "answer": answer,
        "suggestion": suggestion,
        "corrected_query": corrected_query,
        "original_query": query if corrected_query else None,
        "took_ms": round((time.perf_counter() - started) * 1000, 1),
    }
