"""Google AI Overview-style pipeline for Prism Search.

Stages:
1. Intent detection and trigger check.
2. Query fan-out into 3-5 sub-queries with a fast Gemini call.
3. Parallel retrieval from the local Prism index and Gemini Google Search
   grounding, then ranking, de-duplication and passage chunking (RAG).
4. Grounded synthesis with numbered sources and inline citation markers.
5. Caching (24 hours for news, 7 days for evergreen topics) plus auto-seeding
   of newly discovered source URLs into the crawler frontier.

All Gemini calls run through the official google-genai SDK Interactions API.
Every external dependency is optional: when a source or API call fails, the
pipeline returns None so the caller can show normal organic search results.
"""
from __future__ import annotations

import concurrent.futures
import html
import json
import os
import re
import unicodedata
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

DEFAULT_MIN_RESULTS = 3
DEFAULT_MAX_SOURCES = 8
DEFAULT_NEWS_TTL = 86400
DEFAULT_EVERGREEN_TTL = 604800
DEFAULT_TIMEOUT = 45.0
DEFAULT_FAST_MODEL = "gemini-3.1-flash-lite"
DEFAULT_SYNTHESIS_MODEL = "gemini-3.1-flash-lite"
GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_DEFAULT_MODEL = "openai/gpt-oss-120b"
ZAI_API_URL = "https://api.z.ai/api/paas/v4/chat/completions"
ZAI_DEFAULT_MODEL = "glm-4.7-flash"
MAX_SUBQUERIES = 5
MIN_SUBQUERIES = 3
PER_QUERY_LIMIT = 3

QUESTION_RE = re.compile(
    r"^(?:how|what|why|when|where|who|whom|which|whose|is|are|was|were|do|does|did|"
    r"can|could|should|would|will|explain|define|describe|compare|tell me|list)\b",
    re.IGNORECASE,
)
COMPARISON_RE = re.compile(
    r"\b(?:vs\.?|versus|compare|comparison|difference between|better than|pros and cons)\b",
    re.IGNORECASE,
)
NAVIGATIONAL_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?(?:/[^\s]*)?$",
    re.IGNORECASE,
)
NEWS_QUERY_RE = re.compile(
    r"\b(?:news|latest|today|tonight|yesterday|breaking|current|currently|update|updates|"
    r"recent|live|war|conflict|ceasefire|election|elections|price|prices|stock|stocks|"
    r"weather|score|results|2025|2026|2027|2028|this week|this month|now)\b",
    re.IGNORECASE,
)
MARKER_RE = re.compile(r"\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\]")
TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "mc_cid", "mc_eid", "ref_src", "ref_url",
}
NEWS_DOMAINS = {
    "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "nytimes.com",
    "theguardian.com", "aljazeera.com", "cnn.com", "npr.org",
    "washingtonpost.com", "bloomberg.com", "ft.com", "economist.com",
    "politico.com", "axios.com", "abcnews.go.com", "cbsnews.com", "nbcnews.com",
    # Bangladeshi news websites
    "prothomalo.com", "thedailystar.net", "bdnews24.com", "dhakatribune.com",
    "tbsnews.net", "jagonews24.com", "banglanews24.com", "kalerkantho.com",
    "jugantor.com", "samakal.com", "ittefaq.com.bd", "banglatribune.com",
    "risingbd.com", "daily-sun.com", "newagebd.net", "somoynews.tv",
    "jamuna.tv", "channelionline.com", "ntvbd.com", "bd-pratidin.com",
    "bhorerkagoj.com", "manabzamin.com", "dailyinqilab.com", "nayadiganta.com",
    "bonikbarta.com", "theindependentbd.com", "observerbd.com",
    "ekattor.tv", "channel24bd.tv", "rtv.net", "boishakhionline.com",
}
AUTHORITY_DOMAINS = {
    "wikipedia.org": 40,
    "reuters.com": 38, "apnews.com": 38, "bbc.com": 36, "bbc.co.uk": 36,
    "nytimes.com": 34, "theguardian.com": 34, "aljazeera.com": 32,
    "cnn.com": 30, "npr.org": 30, "washingtonpost.com": 32, "bloomberg.com": 32,
    "ft.com": 30, "economist.com": 30, "politico.com": 28, "axios.com": 28,
    "un.org": 38, "who.int": 36, "worldbank.org": 30, "imf.org": 30,
    "nato.int": 34, "icrc.org": 34, "reliefweb.int": 30,
    "nature.com": 36, "science.org": 36, "arxiv.org": 28,
    "python.org": 26, "developer.mozilla.org": 26, "docs.python.org": 26,
    "github.com": 20, "stackoverflow.com": 18,
    # Bangladeshi news websites
    "prothomalo.com": 28, "thedailystar.net": 28, "bdnews24.com": 26,
    "dhakatribune.com": 26, "tbsnews.net": 26, "jagonews24.com": 24,
    "banglanews24.com": 24, "kalerkantho.com": 24, "jugantor.com": 24,
    "samakal.com": 24, "ittefaq.com.bd": 24, "banglatribune.com": 24,
    "risingbd.com": 22, "daily-sun.com": 22, "newagebd.net": 22,
    "somoynews.tv": 22, "jamuna.tv": 22, "channelionline.com": 20,
    "ntvbd.com": 20, "bd-pratidin.com": 22, "bhorerkagoj.com": 22,
    "manabzamin.com": 22, "dailyinqilab.com": 22, "nayadiganta.com": 22,
    "bonikbarta.com": 22, "theindependentbd.com": 22, "observerbd.com": 22,
    "ekattor.tv": 20, "channel24bd.tv": 20, "rtv.net": 20,
    "boishakhionline.com": 20,
}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        return max(0, int(raw)) if raw else default
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    try:
        return max(1.0, float(raw)) if raw else default
    except ValueError:
        return default


def overview_enabled() -> bool:
    return os.environ.get("AI_OVERVIEW_ENABLED", "1").strip() not in {"0", "false", "False", "no"}


def overview_min_results() -> int:
    return _env_int("AI_OVERVIEW_MIN_RESULTS", DEFAULT_MIN_RESULTS)


def overview_max_sources() -> int:
    return max(1, _env_int("AI_OVERVIEW_MAX_SOURCES", DEFAULT_MAX_SOURCES))


def overview_timeout() -> float:
    raw = os.environ.get("AI_OVERVIEW_TIMEOUT", "").strip()
    if raw:
        return _env_float("AI_OVERVIEW_TIMEOUT", DEFAULT_TIMEOUT)
    return _env_float("AI_FALLBACK_TIMEOUT", DEFAULT_TIMEOUT)


def fanout_model() -> str:
    return (
        os.environ.get("AI_OVERVIEW_FANOUT_MODEL", "").strip()
        or os.environ.get("GEMINI_MODEL", "").strip()
        or DEFAULT_FAST_MODEL
    )


def synthesis_model() -> str:
    return (
        os.environ.get("AI_OVERVIEW_MODEL", "").strip()
        or os.environ.get("GEMINI_MODEL", "").strip()
        or DEFAULT_SYNTHESIS_MODEL
    )


def followup_model() -> str:
    return (
        os.environ.get("AI_OVERVIEW_FOLLOWUP_MODEL", "").strip()
        or synthesis_model()
    )


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def normalize_query_key(query: str) -> str:
    text = unicodedata.normalize("NFC", str(query or "")).casefold()
    return " ".join(text.split())


def _clean_text(value, limit: int = 1200) -> str:
    text = html.unescape(str(value or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    text = " ".join(text.split())
    return text[:max(0, int(limit))].strip()


def _domain_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def normalize_url(raw: str) -> str:
    """Return a canonical http(s) URL without fragments or tracking params."""
    raw = html.unescape(str(raw or "").strip())
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
            return ""
        query = [
            (key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if key.lower() not in TRACKING_PARAMS and not key.lower().startswith("utm_")
        ]
        netloc = parts.netloc.lower().removeprefix("www.")
        path = parts.path or "/"
        return urlunsplit((parts.scheme.lower(), netloc, path, urlencode(query), ""))
    except ValueError:
        return ""


def _url_key(url: str) -> str:
    normalized = normalize_url(url).casefold()
    return normalized.rstrip("/") or normalized


def authority_score(domain: str) -> int:
    domain = (domain or "").lower().removeprefix("www.")
    if not domain:
        return 0
    best = 0
    for known, score in AUTHORITY_DOMAINS.items():
        if domain == known or domain.endswith("." + known):
            best = max(best, score)
    if domain.endswith(".gov") or ".gov." in domain:
        best = max(best, 30)
    if domain.endswith(".edu") or ".edu." in domain:
        best = max(best, 24)
    if domain.endswith(".mil") or ".mil." in domain:
        best = max(best, 28)
    return best


def _is_news_domain(domain: str) -> bool:
    domain = (domain or "").lower().removeprefix("www.")
    return any(domain == item or domain.endswith("." + item) for item in NEWS_DOMAINS)


def detect_intent(query: str, local_count: int | None = None,
                  min_results: int | None = None) -> dict:
    """Decide if an AI Overview should run and classify the query intent."""
    query = " ".join(str(query or "").split())[:400]
    if not query:
        return {"trigger": False, "intent": "empty", "reason": "Empty query."}
    if not overview_enabled():
        return {"trigger": False, "intent": "disabled", "reason": "AI Overview is disabled."}
    lowered = query.lower()
    min_results = overview_min_results() if min_results is None else max(0, int(min_results))
    words = len(re.findall(r"[A-Za-z0-9\u0980-\u09FF]+", query))
    is_question = bool(QUESTION_RE.match(query)) or query.endswith("?")
    is_comparison = bool(COMPARISON_RE.search(query))
    is_navigational = lowered.startswith("site:") or bool(NAVIGATIONAL_RE.match(query))
    few_local = local_count is not None and local_count < min_results
    if is_navigational:
        intent = "navigational"
    elif is_comparison:
        intent = "comparison"
    elif is_question:
        intent = "question"
    elif words >= 2:
        intent = "informational"
    else:
        intent = "lookup"
    reasons = {
        "navigational": "AI Overview runs for every search.",
        "comparison": "Comparison query.",
        "question": "Question query.",
        "informational": "Informational query.",
        "lookup": "AI Overview runs for every search.",
    }
    return {
        "trigger": True,
        "intent": intent,
        "reason": reasons[intent],
        "word_count": words,
        "question": is_question,
        "comparison": is_comparison,
        "few_local_results": bool(few_local),
        "local_count": local_count,
        "min_results": min_results,
    }


def heuristic_subqueries(query: str) -> list[str]:
    query = _clean_text(query, 200)
    facets = [
        f"{query} background and timeline",
        f"{query} key parties involved",
        f"{query} latest news and recent developments",
        f"{query} official statements and responses",
    ]
    result = []
    seen = set()
    for item in [query] + facets:
        key = item.casefold()
        if item and key not in seen:
            seen.add(key)
            result.append(item[:180])
    return result[:MAX_SUBQUERIES]


def _strip_code_fence(text: str) -> str:
    text = str(text or "").strip()
    match = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else text


def _load_json_value(text: str):
    cleaned = _strip_code_fence(text)
    if not cleaned:
        return None
    try:
        return json.loads(cleaned)
    except (ValueError, TypeError):
        pass
    for opener, closer in (("[", "]"), ("{", "}")):
        start = cleaned.find(opener)
        end = cleaned.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start:end + 1])
            except (ValueError, TypeError):
                continue
    return None


def parse_subqueries(text: str) -> list[str]:
    data = _load_json_value(text)
    items = []
    if isinstance(data, dict):
        for key in ("sub_queries", "subqueries", "queries", "items"):
            value = data.get(key)
            if isinstance(value, list):
                items = value
                break
    elif isinstance(data, list):
        items = data
    result = []
    seen = set()
    for item in items:
        value = _clean_text(item, 180)
        if not value:
            continue
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(value)
        if len(result) >= MAX_SUBQUERIES:
            break
    return result


def fan_out_subqueries(query: str, intent: dict | None = None, gemini_call=None) -> list[str]:
    """Break one query into 3-5 targeted sub-queries for parallel retrieval."""
    query = " ".join(str(query or "").split())[:400]
    fallback = heuristic_subqueries(query)
    if not query:
        return []
    if gemini_call is None:
        gemini_call = _default_gemini_call
    intent_name = (intent or {}).get("intent", "informational")
    prompt = (
        "You are a search query planner for a search engine. Break the user's query into "
        f"3 to {MAX_SUBQUERIES} short, independent web search sub-queries that together cover "
        "the answer. Cover different facets when relevant: background and timeline, key parties "
        "involved, recent developments, and official statements or data. Keep each sub-query "
        "specific and self-contained. Do not add facts or answer the question. "
        f"Query intent: {intent_name}. User query: {json.dumps(query, ensure_ascii=False)}. "
        'Return only a JSON array of strings, for example ["sub-query one", "sub-query two"].'
    )
    try:
        text = gemini_call(prompt, fanout_model()) or ""
    except Exception:
        text = ""
    subqueries = parse_subqueries(text)
    seen = {item.casefold() for item in subqueries}
    for item in fallback:
        if len(subqueries) >= MIN_SUBQUERIES and len(subqueries) >= MAX_SUBQUERIES:
            break
        if item.casefold() not in seen:
            seen.add(item.casefold())
            subqueries.append(item)
        if len(subqueries) >= MAX_SUBQUERIES:
            break
    return subqueries[:MAX_SUBQUERIES]


def chunk_passages(text: str, max_chars: int = 480, max_chunks: int = 3,
                   max_total: int = 1500) -> list[str]:
    """Split clean source text into small passages for the RAG context."""
    text = _clean_text(text, max_total)
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]
    chunks = []
    current = ""
    for sentence in sentences:
        while len(sentence) > max_chars:
            if current:
                chunks.append(current.strip())
                current = ""
            chunks.append(sentence[:max_chars].strip())
            sentence = sentence[max_chars:].strip()
            if len(chunks) >= max_chunks:
                break
        if len(chunks) >= max_chunks:
            break
        if not sentence:
            continue
        candidate = (current + " " + sentence).strip() if current else sentence
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                chunks.append(current.strip())
            current = sentence
        if len(chunks) >= max_chunks:
            break
    if current and len(chunks) < max_chunks:
        chunks.append(current.strip())
    return chunks[:max_chunks]


def _source_from_doc(doc, provider: str, subquery: str, summary: str = "") -> dict | None:
    if not isinstance(doc, dict):
        return None
    url = normalize_url(doc.get("url") or "")
    if not url:
        return None
    domain = _domain_of(url)
    title = _clean_text(doc.get("title") or domain, 240) or domain
    snippet = _clean_text(
        doc.get("snippet") or doc.get("description") or doc.get("text") or summary,
        900,
    )
    full_text = " ".join([
        str(doc.get("title") or ""),
        str(doc.get("description") or ""),
        str(doc.get("text") or ""),
        str(doc.get("snippet") or ""),
        str(summary or ""),
    ])
    passages = chunk_passages(full_text or snippet)
    return {
        "url": url,
        "title": title,
        "domain": domain,
        "snippet": snippet[:500],
        "provider": provider,
        "subquery": subquery,
        "passages": passages,
    }


def _normalize_web_result(result, subquery: str) -> list[dict]:
    if not result:
        return []
    candidates = []
    summary = ""
    docs = []
    sources = []
    default_provider = "Gemini Search"
    if isinstance(result, dict):
        summary = _clean_text(result.get("summary") or "", 1400)
        docs = result.get("docs") if isinstance(result.get("docs"), list) else []
        sources = result.get("sources") if isinstance(result.get("sources"), list) else []
        default_provider = _clean_text(result.get("provider") or "", 60) or default_provider
    elif isinstance(result, list):
        docs = result
    for doc in docs:
        provider = default_provider
        if isinstance(doc, dict):
            provider = _clean_text(doc.get("provider") or "", 60) or provider
        item = _source_from_doc(doc, provider, subquery, summary)
        if item:
            candidates.append(item)
    seen = {item["url"] for item in candidates}
    for source in sources:
        if not isinstance(source, dict):
            continue
        url = normalize_url(source.get("url") or "")
        if not url or url in seen:
            continue
        item = _source_from_doc(
            {"url": url, "title": source.get("title") or source.get("domain"),
             "domain": source.get("domain"), "snippet": summary[:320]},
            default_provider, subquery, summary,
        )
        if item:
            seen.add(url)
            candidates.append(item)
    return candidates


def retrieve_candidates(queries: list[str], local_search, web_search,
                        local_docs: list | None = None,
                        original_query: str = "",
                        per_query_limit: int = PER_QUERY_LIMIT) -> list[dict]:
    """Run local and grounded web search for every sub-query in parallel."""
    queries = [q for q in (queries or []) if str(q or "").strip()]
    if not queries:
        return []
    original_key = normalize_query_key(original_query)
    provided_local = {}
    if local_docs:
        for doc in local_docs:
            item = _source_from_doc(doc, "Prism", original_query)
            if item:
                provided_local.setdefault(item["url"], []).append(item)

    def run_local(query):
        try:
            if original_key and normalize_query_key(query) == original_key and provided_local:
                docs = local_docs or []
            elif local_search:
                docs = local_search(query, per_query_limit) or []
            else:
                docs = []
            if isinstance(docs, dict):
                docs = docs.get("docs") or []
            return [_source_from_doc(doc, "Prism", query) for doc in docs]
        except Exception:
            return []

    def run_web(query):
        if not web_search:
            return []
        try:
            return _normalize_web_result(web_search(query, per_query_limit), query)
        except Exception:
            return []

    jobs = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(10, len(queries) * 2)) as pool:
        for query in queries:
            jobs.append(pool.submit(run_local, query))
            jobs.append(pool.submit(run_web, query))
        candidates = []
        for job in jobs:
            try:
                candidates.extend(job.result())
            except Exception:
                continue
    return [item for item in candidates if item]


def _query_terms(text: str) -> set[str]:
    return {
        token for token in re.findall(r"[A-Za-z0-9\u0980-\u09FF]+", str(text or "").lower())
        if len(token) > 1
    }


def rank_sources(candidates: list[dict], query: str, max_sources: int | None = None) -> list[dict]:
    """De-duplicate sources by URL, score authority and relevance, then number them."""
    max_sources = overview_max_sources() if max_sources is None else max(1, int(max_sources))
    query_terms = _query_terms(query)
    merged: dict[str, dict] = {}
    for item in candidates or []:
        if not isinstance(item, dict):
            continue
        url = normalize_url(item.get("url") or "")
        if not url:
            continue
        key = _url_key(url)
        entry = merged.get(key)
        if entry is None:
            entry = {
                "url": url,
                "title": _clean_text(item.get("title") or _domain_of(url), 240) or _domain_of(url),
                "domain": item.get("domain") or _domain_of(url),
                "snippet": _clean_text(item.get("snippet") or "", 500),
                "providers": [],
                "subqueries": [],
                "passages": [],
            }
            merged[key] = entry
        if item.get("title") and (not entry["title"] or len(str(item["title"])) > len(entry["title"])):
            entry["title"] = _clean_text(item["title"], 240)
        if item.get("snippet") and len(str(item["snippet"])) > len(entry["snippet"]):
            entry["snippet"] = _clean_text(item["snippet"], 500)
        provider = _clean_text(item.get("provider") or "", 60)
        if provider and provider not in entry["providers"]:
            entry["providers"].append(provider)
        subquery = _clean_text(item.get("subquery") or "", 180)
        if subquery and subquery not in entry["subqueries"]:
            entry["subqueries"].append(subquery)
        for passage in item.get("passages") or []:
            passage = _clean_text(passage, 600)
            if passage and passage not in entry["passages"] and len(entry["passages"]) < 3:
                entry["passages"].append(passage)

    scored = []
    for entry in merged.values():
        text = " ".join([entry["title"], entry["snippet"]] + entry["passages"])
        terms = _query_terms(text)
        overlap = len(query_terms & terms)
        score = authority_score(entry["domain"])
        score += min(12, overlap * 2)
        if any(term in entry["title"].lower() for term in query_terms):
            score += 4
        if "Prism" in entry["providers"]:
            score += 3
        if any(provider in entry["providers"]
               for provider in ("Gemini Search", "Groq Search", "Parallel Search")):
            score += 2
        score += min(4, len(entry["passages"]))
        score += min(3, len(entry["subqueries"]) - 1)
        if not entry["domain"] or not entry["snippet"]:
            score -= 2
        entry["score"] = round(float(score), 2)
        scored.append(entry)
    scored.sort(key=lambda item: (-item["score"], item["domain"], item["url"]))
    scored = scored[:max_sources]
    sources = []
    for index, entry in enumerate(scored, 1):
        passages = entry["passages"] or chunk_passages(entry["snippet"])
        sources.append({
            "id": index,
            "marker": f"[{index}]",
            "title": entry["title"] or entry["domain"] or f"Source {index}",
            "url": entry["url"],
            "domain": entry["domain"],
            "snippet": entry["snippet"],
            "provider": ", ".join(entry["providers"]),
            "passages": passages,
            "sub_queries": entry["subqueries"],
            "authority_score": entry["score"],
        })
    return sources


def _best_source_for_text(text: str, sources: list[dict]) -> int:
    terms = _query_terms(text)
    best_id = sources[0]["id"] if sources else 1
    best_score = -1
    for source in sources:
        source_terms = _query_terms(" ".join([source.get("title", ""), source.get("snippet", "")]))
        score = len(terms & source_terms)
        if score > best_score:
            best_score = score
            best_id = source["id"]
    return best_id


def _sanitize_markers(text: str, source_count: int) -> str:
    def replace(match):
        numbers = []
        for raw in match.group(1).split(","):
            number = int(raw.strip())
            if 1 <= number <= source_count and number not in numbers:
                numbers.append(number)
        if not numbers:
            return ""
        return "[" + ", ".join(str(number) for number in numbers) + "]"
    cleaned = MARKER_RE.sub(replace, str(text or ""))
    cleaned = re.sub(r"\s+([.,;:])", r"\1", cleaned)
    return " ".join(cleaned.split()).strip()


def _apply_citations(text: str, sources: list[dict], max_chars: int = 800) -> str:
    cleaned = _sanitize_markers(_clean_text(text, max_chars), len(sources))
    if not cleaned:
        return ""
    if not sources:
        return cleaned
    worked = re.sub(r"([.!?])\s+(\[[\d,\s]+\])", r"\1\2", cleaned)
    cited = []
    for sentence in re.split(r"(?<=[.!?])\s+", worked):
        sentence = sentence.strip()
        if not sentence:
            continue
        if not MARKER_RE.search(sentence):
            sentence = sentence.rstrip() + f" [{_best_source_for_text(sentence, sources)}]"
        cited.append(sentence)
    cleaned = " ".join(cited)
    return re.sub(r"([.!?])(\[[\d,\s]+\])", r"\1 \2", cleaned)


def _build_context(sources: list[dict]) -> str:
    blocks = []
    for source in sources:
        passages = source.get("passages") or [source.get("snippet") or ""]
        excerpt = " ".join(passage for passage in passages if passage)[:1600]
        blocks.append(
            f"[{source['id']}] {source.get('title') or source.get('url')}\n"
            f"URL: {source.get('url')}\n"
            f"Domain: {source.get('domain')}\n"
            f"Excerpt: {excerpt}"
        )
    return "\n\n".join(blocks)


def parse_synthesis(text: str, sources: list[dict]) -> dict | None:
    """Parse model output into summary, sections and inline citation mapping."""
    data = _load_json_value(text)
    summary = ""
    bullets = []
    table = None
    if isinstance(data, dict):
        summary = str(data.get("summary") or data.get("answer") or "")
        raw_bullets = data.get("bullets") or data.get("points") or []
        if isinstance(raw_bullets, list):
            bullets = [str(item) for item in raw_bullets if str(item).strip()]
        raw_table = data.get("table")
        if isinstance(raw_table, dict):
            headers = raw_table.get("headers") or []
            rows = raw_table.get("rows") or []
            if isinstance(headers, list) and isinstance(rows, list) and headers and rows:
                headers = [_clean_text(item, 100) for item in headers][:5]
                clean_rows = []
                for row in rows[:8]:
                    if isinstance(row, list):
                        clean_rows.append([_clean_text(cell, 400) for cell in row][:len(headers)])
                if clean_rows:
                    table = {"type": "table", "headers": headers, "rows": clean_rows}
    else:
        cleaned = _strip_code_fence(text)
        lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
        bullet_lines = [line for line in lines if re.match(r"^(?:[-*\u2022]|\d+[.)])\s+", line)]
        plain_lines = [line for line in lines if line not in bullet_lines]
        bullets = [re.sub(r"^(?:[-*\u2022]|\d+[.)])\s+", "", line) for line in bullet_lines]
        summary = " ".join(plain_lines) or cleaned
    summary = _apply_citations(summary, sources, 4000)
    clean_bullets = []
    for bullet in bullets[:12]:
        value = _apply_citations(bullet, sources, 700)
        if value:
            clean_bullets.append(value)
    if not summary and clean_bullets:
        summary = clean_bullets[0]
    if not summary and not clean_bullets and not table:
        return None
    sections = []
    if clean_bullets:
        sections.append({"type": "bullets", "items": clean_bullets})
    if table:
        table["rows"] = [
            [_apply_citations(cell, sources, 400) if cell else "" for cell in row]
            for row in table["rows"]
        ]
        sections.append(table)
    used_ids = set()
    texts = [summary] + clean_bullets
    if table:
        texts.extend(" ".join(row) for row in table["rows"])
    for piece in texts:
        for match in MARKER_RE.finditer(piece):
            for raw in match.group(1).split(","):
                number = int(raw.strip())
                if 1 <= number <= len(sources):
                    used_ids.add(number)
    return {
        "summary": summary,
        "sections": sections,
        "inline_citation_ids": sorted(used_ids),
    }


def synthesize_direct_overview(query: str, intent: dict,
                               gemini_call=None) -> dict | None:
    """Ask Gemini for an answer from its own knowledge when no sources exist."""
    if gemini_call is None:
        gemini_call = _default_gemini_call
    prompt = (
        "You answer search queries for Prism Search. No indexed pages or grounded sources "
        "were found for this query, so answer from your general knowledge. "
        "Give a thorough, detailed and neutral answer in clear and simple English. "
        "Include as much accurate information as possible. "
        "If you are not sure or the topic is recent, say so clearly. "
        "Do not invent facts, statistics, dates, names or URLs. "
        "Do not include links or citation markers like [1].\n\n"
        "Format rules:\n"
        "- Start with a comprehensive direct answer of 6 to 8 sentences that explains the main idea and its context.\n"
        "- Then add 8 to 12 detailed bullet points. Cover key facts, how it works, examples, "
        "history or context, benefits, risks or limits, and related terms where relevant.\n"
        "- Make every bullet specific and informative. Do not repeat the same fact.\n"
        "- Add a comparison table when the query compares options or when a table adds useful detail; otherwise set it to null.\n\n"
        "Return only JSON with this shape: "
        '{"summary":"...","bullets":["...","..."],'
        '"table":{"headers":["...","..."],"rows":[["...","..."]]}}\n'
        "Set table to null when it is not useful.\n\n"
        f"Query: {json.dumps(query, ensure_ascii=False)}\n"
        f"Query intent: {(intent or {}).get('intent', 'informational')}"
    )
    try:
        text = gemini_call(prompt, synthesis_model()) or ""
    except Exception:
        return None
    return parse_synthesis(text, [])


def synthesize_overview(query: str, intent: dict, sources: list[dict],
                        gemini_call=None) -> dict | None:
    """Ask Gemini for a grounded, cited AI Overview from numbered excerpts."""
    if not sources:
        return None
    if gemini_call is None:
        gemini_call = _default_gemini_call
    context = _build_context(sources)
    prompt = (
        "You write a neutral AI Overview for Prism Search. Use ONLY the numbered sources "
        "below. Do not use outside knowledge and do not invent facts, numbers, dates, names "
        "or URLs. If the sources disagree, say so neutrally. If the sources do not answer "
        "the query, say that clearly.\n\n"
        "Write a thorough, detailed answer. Include as much information from the sources as "
        "possible, without repeating the same fact. Explain important terms in simple English.\n\n"
        "Format rules:\n"
        "- Start with a comprehensive direct answer of 6 to 8 sentences.\n"
        "- Then add 8 to 12 detailed bullet points with the key facts, context, examples, "
        "causes, effects, benefits, risks and limits that the sources support.\n"
        "- Add a comparison table when the query compares options or when it helps organize important details; otherwise set it to null.\n"
        "- Put inline citation markers like [1] or [2] immediately after every factual claim. "
        "Use only source numbers that exist below.\n"
        "- Keep the tone neutral, factual and detailed. Do not add a source list or markdown links.\n\n"
        "Return only JSON with this shape: "
        '{"summary":"...","bullets":["... [1]","... [2]"],'
        '"table":{"headers":["...","..."],"rows":[["... [1]","... [2]"]]}}\n'
        "Set table to null when it is not useful.\n\n"
        f"Query: {json.dumps(query, ensure_ascii=False)}\n"
        f"Query intent: {(intent or {}).get('intent', 'informational')}\n\n"
        f"Numbered sources:\n{context}"
    )
    try:
        text = gemini_call(prompt, synthesis_model()) or ""
    except Exception:
        return None
    return parse_synthesis(text, sources)


def overview_ttl(query: str, sources: list[dict] | None = None) -> int:
    """Use 24 hours for news/current events and 7 days for evergreen topics."""
    news_ttl = _env_int("AI_OVERVIEW_NEWS_TTL", DEFAULT_NEWS_TTL)
    evergreen_ttl = _env_int("AI_OVERVIEW_EVERGREEN_TTL", DEFAULT_EVERGREEN_TTL)
    is_news = bool(NEWS_QUERY_RE.search(str(query or "")))
    if not is_news and sources:
        is_news = any(_is_news_domain(source.get("domain") or "") for source in sources[:3])
    return int(news_ttl if is_news else evergreen_ttl)


def _gemini_call(prompt: str, model: str) -> str:
    """Run one non-grounded Gemini call through the google-genai SDK."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return ""
    try:
        from google import genai
        from google.genai import types
        timeout = overview_timeout()
        client = genai.Client(
            api_key=key,
            http_options=types.HttpOptions(
                timeout=int(timeout * 1000),
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        interaction = client.interactions.create(model=model, input=prompt, timeout=timeout)
        return str(getattr(interaction, "output_text", "") or "")
    except Exception:
        return ""


def _groq_call(prompt: str) -> str:
    """Ask a Groq text model for JSON when Gemini has no key or fails."""
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        return ""
    body = {
        "model": os.environ.get("GROQ_MODEL", "").strip() or GROQ_DEFAULT_MODEL,
        "messages": [
            {"role": "system", "content": "Return only valid JSON with no extra text."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.3,
        "max_completion_tokens": 4500,
        "reasoning_effort": "low",
        "response_format": {"type": "json_object"},
    }
    request = urllib.request.Request(
        GROQ_API_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key,
                 "User-Agent": "Prism Search AI Overview"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=overview_timeout()) as response:
            raw = response.read(1_000_001)
        if len(raw) > 1_000_000:
            return ""
        payload = json.loads(raw.decode("utf-8", "replace"))
        return str(payload["choices"][0]["message"]["content"] or "")
    except Exception:
        return ""


def _zai_call(prompt: str) -> str:
    """Ask Z.ai (Zhipu GLM) for JSON when Gemini and Groq fail or have no key."""
    key = (os.environ.get("ZAI_API_KEY", "").strip()
           or os.environ.get("ZHIPU_API_KEY", "").strip()
           or os.environ.get("Z_AI_API_KEY", "").strip())
    if not key:
        return ""
    body = {
        "model": os.environ.get("ZAI_MODEL", "").strip() or ZAI_DEFAULT_MODEL,
        "messages": [
            {"role": "system", "content": "Return only valid JSON with no extra text."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.3,
        "max_tokens": 4500,
        "response_format": {"type": "json_object"},
    }
    request = urllib.request.Request(
        ZAI_API_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key,
                 "User-Agent": "Prism Search AI Overview"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=overview_timeout()) as response:
            raw = response.read(1_000_001)
        if len(raw) > 1_000_000:
            return ""
        payload = json.loads(raw.decode("utf-8", "replace"))
        content = payload["choices"][0]["message"]["content"]
        if isinstance(content, list):
            content = "".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
        return str(content or "")
    except Exception:
        return ""


def _default_gemini_call(prompt: str, model: str) -> str:
    """Call Gemini first, then Groq, then Z.ai when a provider fails."""
    text = _gemini_call(prompt, model)
    if text:
        return text
    text = _groq_call(prompt)
    if text:
        return text
    return _zai_call(prompt)


def _source_cards(sources: list[dict]) -> list[dict]:
    cards = []
    for source in sources:
        cards.append({
            "id": source["id"],
            "marker": source.get("marker") or f"[{source['id']}]",
            "title": source.get("title") or source.get("domain") or f"Source {source['id']}",
            "url": source.get("url") or "",
            "domain": source.get("domain") or "",
            "snippet": source.get("snippet") or "",
            "provider": source.get("provider") or "",
        })
    return cards


def _build_answer(summary: str, sections: list[dict], cards: list[dict],
                  note: str = "AI Overview built from the cited sources. Check the linked pages for details.") -> dict:
    return {
        "kind": "ai_overview",
        "label": "AI Overview",
        "text": summary,
        "summary": summary,
        "sections": sections,
        "sources": cards,
        "citations": cards,
        "note": note,
    }


def generate_overview(query: str, *, local_docs: list | None = None,
                      local_count: int | None = None, limit: int = 5,
                      local_search=None, web_search=None, seed_urls=None,
                      cache_get=None, cache_set=None, gemini_call=None,
                      force: bool = False) -> dict | None:
    """Run the full AI Overview pipeline for one query.

    Returns the AI Overview payload or None when the query does not trigger or
    when no usable sources or grounded answer can be produced.
    """
    query = " ".join(str(query or "").split())[:400]
    if not query:
        return None
    if local_count is None:
        local_count = len(local_docs or [])
    intent = detect_intent(query, local_count)
    if not intent.get("trigger") and not force:
        return None
    query_key = normalize_query_key(query)
    if cache_get:
        try:
            cached = cache_get(query_key)
        except Exception:
            cached = None
        if isinstance(cached, dict) and cached.get("summary") and isinstance(cached.get("sources"), list):
            result = dict(cached)
            result["cached"] = True
            result["seeded"] = []
            return result

    if gemini_call is None:
        gemini_call = _default_gemini_call
    sub_queries = fan_out_subqueries(query, intent, gemini_call)
    if not sub_queries:
        return None
    retrieval_queries = list(sub_queries)
    if not any(normalize_query_key(item) == query_key for item in retrieval_queries):
        retrieval_queries = [query] + retrieval_queries[:MAX_SUBQUERIES - 1]
    candidates = retrieve_candidates(
        retrieval_queries, local_search, web_search,
        local_docs=local_docs, original_query=query,
    )
    sources = rank_sources(candidates, query, overview_max_sources())
    seeded = []
    if sources:
        if seed_urls:
            try:
                seeded = list(seed_urls([source["url"] for source in sources]) or [])
            except Exception:
                seeded = []
        synthesis = synthesize_overview(query, intent, sources, gemini_call)
    else:
        synthesis = synthesize_direct_overview(query, intent, gemini_call)
    if not synthesis:
        return None
    cards = _source_cards(sources)
    if cards:
        note = "AI Overview built from the cited sources. Check the linked pages for details."
    else:
        note = "Answered by AI from general knowledge. No cited sources were found. Check important facts."
    ttl = overview_ttl(query, sources)
    now = utc_now()
    expires_at = (now + timedelta(seconds=max(0, ttl))).isoformat(timespec="seconds")
    generated_at = now.isoformat(timespec="seconds")
    docs = [{
        "url": card["url"],
        "domain": card["domain"],
        "title": card["title"],
        "description": card["snippet"],
        "snippet": card["snippet"],
        "provider": "AI Overview",
        "published": "",
        "fetched_at": generated_at,
    } for card in cards]
    result = {
        "query": query,
        "query_key": query_key,
        "intent": intent.get("intent"),
        "trigger": intent,
        "sub_queries": sub_queries,
        "summary": synthesis["summary"],
        "sections": synthesis["sections"],
        "inline_citation_ids": synthesis.get("inline_citation_ids") or [],
        "sources": cards,
        "citations": cards,
        "grounded": bool(cards),
        "answer": _build_answer(synthesis["summary"], synthesis["sections"], cards, note),
        "docs": docs,
        "generated_at": generated_at,
        "expires_at": expires_at,
        "ttl_seconds": ttl,
        "cached": False,
        "seeded": seeded,
        "model": synthesis_model(),
        "note": note,
    }
    if cache_set:
        payload = {key: value for key, value in result.items() if key not in {"cached", "seeded"}}
        try:
            cache_set(query_key, query, payload, ttl)
        except Exception:
            pass
    return result


def answer_followup(question: str, query: str, summary: str,
                    sources: list[dict] | None, gemini_call=None) -> dict | None:
    """Answer a follow-up question with the same retrieved context."""
    question = " ".join(str(question or "").split())[:500]
    query = " ".join(str(query or "").split())[:400]
    if not question:
        return None
    clean_sources = []
    seen = set()
    for raw in sources or []:
        if not isinstance(raw, dict):
            continue
        url = normalize_url(raw.get("url") or "")
        if not url or url in seen:
            continue
        seen.add(url)
        clean_sources.append({
            "id": len(clean_sources) + 1,
            "title": _clean_text(raw.get("title") or _domain_of(url), 240) or _domain_of(url),
            "url": url,
            "domain": _clean_text(raw.get("domain") or _domain_of(url), 120) or _domain_of(url),
            "snippet": _clean_text(raw.get("snippet") or "", 500),
        })
        if len(clean_sources) >= overview_max_sources():
            break
    if gemini_call is None:
        gemini_call = _default_gemini_call
    context_blocks = []
    for source in clean_sources:
        context_blocks.append(
            f"[{source['id']}] {source['title']}\nURL: {source['url']}\n"
            f"Excerpt: {source['snippet']}"
        )
    if clean_sources:
        prompt = (
            "You answer follow-up questions for Prism Search AI Overview. Use only the original "
            "query, overview summary and numbered sources below. Do not invent facts. If the "
            "sources do not answer the question, say so clearly. Give a concise answer in 2 to 4 "
            "short sentences or short bullets. Put inline citation markers like [1] or [2] after "
            "every factual claim, using only source numbers that exist below. "
            'Return only JSON: {"answer":"...","used_source_ids":[1,2]}.\n\n'
            f"Original query: {json.dumps(query, ensure_ascii=False)}\n"
            f"Overview summary: {json.dumps(_clean_text(summary, 1200), ensure_ascii=False)}\n\n"
            f"Sources:\n{chr(10).join(context_blocks)}\n\n"
            f"Follow-up question: {json.dumps(question, ensure_ascii=False)}"
        )
    else:
        prompt = (
            "You answer follow-up questions in the Prism Search AI Overview chat. No indexed "
            "pages or grounded sources were found for the original query, so answer from your "
            "general knowledge. Use the original query and overview summary below. If you are "
            "not sure or the topic is recent, say so clearly. Do not invent facts, statistics, "
            "dates, names or URLs. Do not include links or citation markers like [1]. Give a "
            "concise answer in 2 to 4 short sentences or short bullets. "
            'Return only JSON: {"answer":"...","used_source_ids":[]}.\n\n'
            f"Original query: {json.dumps(query, ensure_ascii=False)}\n"
            f"Overview summary: {json.dumps(_clean_text(summary, 1200), ensure_ascii=False)}\n\n"
            f"Follow-up question: {json.dumps(question, ensure_ascii=False)}"
        )
    try:
        text = gemini_call(prompt, followup_model()) or ""
    except Exception:
        return None
    data = _load_json_value(text)
    raw_answer = data.get("answer") if isinstance(data, dict) else text
    answer_text = _sanitize_markers(_clean_text(raw_answer, 1200), len(clean_sources))
    if not clean_sources:
        answer_text = _clean_text(raw_answer, 1200)
    elif answer_text and not MARKER_RE.search(answer_text):
        answer_text = answer_text.rstrip() + f" [{_best_source_for_text(answer_text, clean_sources)}]"
    if not answer_text:
        return None
    used_ids = set()
    for match in MARKER_RE.finditer(answer_text):
        for raw in match.group(1).split(","):
            number = int(raw.strip())
            if 1 <= number <= len(clean_sources):
                used_ids.add(number)
    if isinstance(data, dict) and isinstance(data.get("used_source_ids"), list):
        for raw_id in data["used_source_ids"]:
            try:
                number = int(raw_id)
            except (TypeError, ValueError):
                continue
            if 1 <= number <= len(clean_sources):
                used_ids.add(number)
    if not used_ids and clean_sources:
        used_ids.add(_best_source_for_text(answer_text, clean_sources))
    citations = [
        {"id": source["id"], "marker": f"[{source['id']}]", "title": source["title"],
         "url": source["url"], "domain": source["domain"], "snippet": source["snippet"]}
        for source in clean_sources if source["id"] in used_ids
    ]
    return {
        "text": answer_text,
        "kind": "ai_overview_followup",
        "label": "Follow-up",
        "sources": citations,
        "citations": citations,
        "note": (
            "Uses the same retrieved sources as the AI Overview. Check the cited pages."
            if clean_sources else
            "Answered by AI from general knowledge. Check important facts."
        ),
    }
