#!/usr/bin/env python3
"""Prism Search: a small search service built from scratch.

Prism (its own index and query engine, crawl data from Crawl4AI or Crawlee)
answers web queries. Weather comes from wttr.in. Arithmetic and equations are
solved locally. The server uses only the Python standard library.
"""
from __future__ import annotations

import ast
import base64
import html
import json
import math
import datetime
import hashlib
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from fractions import Fraction
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import ai_overview
import prism_engine
from frontier import Frontier

ROOT = Path(__file__).resolve().parent
LIVE_TIMEOUT = 9
LIVE_MAX_BYTES = 1_000_000
LIVE_CACHE_TTL = 300
LIVE_CACHE: dict[str, tuple[float, object]] = {}
LIVE_CACHE_LOCK = threading.Lock()
FAVICON_CACHE: dict[str, tuple[float, object]] = {}
FAVICON_CACHE_LOCK = threading.Lock()
FAVICON_CACHE_TTL = 86400
FAVICON_MAX_BYTES = 128_000
DOMAIN_RE = re.compile(r"^(?=.{3,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
DICTIONARY_URL = "https://api.opendictionary.dev/api/v2/entries/en/"
MULTI_DICTIONARY_URL = "https://freedictionaryapi.com/api/v1/entries/"
GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/models/"
GEMINI_DEFAULT_MODEL = "gemini-3.1-flash-lite"
GEMINI_SEARCH_DEFAULT_MODEL = "gemini-helium"
GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_DEFAULT_MODEL = "openai/gpt-oss-120b"
ZAI_API_URL = "https://api.z.ai/api/paas/v4/chat/completions"
ZAI_DEFAULT_MODEL = "glm-4.7-flash"
PARALLEL_API_URL = "https://api.parallel.ai/v1/search"
PARALLEL_SEARCH_PROVIDER = "Parallel Search"
AI_FALLBACK_DEFAULT_THRESHOLD = 1
AI_FALLBACK_DEFAULT_TIMEOUT = 45
AI_FALLBACK_CACHE_TTL = 86400
AI_SEED_LOCK = threading.Lock()
DICTIONARY_CACHE_TTL = 3600
DICTIONARY_LANGUAGES = (
    ("en", "English", "English"),
    ("bn", "Bangla", "বাংলা"),
    ("hi", "Hindi", "हिन्दी"),
    ("zh", "Chinese", "中文"),
    ("es", "Spanish", "Español"),
    ("fr", "French", "Français"),
    ("ar", "Arabic", "العربية"),
    ("ru", "Russian", "Русский"),
    ("pt", "Portuguese", "Português"),
    ("ur", "Urdu", "اردو"),
    ("id", "Indonesian", "Indonesia"),
    ("de", "German", "Deutsch"),
    ("ja", "Japanese", "日本語"),
    ("mr", "Marathi", "मराठी"),
    ("te", "Telugu", "తెలుగు"),
    ("tr", "Turkish", "Türkçe"),
    ("ta", "Tamil", "தமிழ்"),
    ("vi", "Vietnamese", "Tiếng Việt"),
    ("ko", "Korean", "한국어"),
    ("it", "Italian", "Italiano"),
    ("fa", "Persian", "فارسی"),
    ("th", "Thai", "ไทย"),
    ("sw", "Swahili", "Kiswahili"),
)
DICTIONARY_LANGUAGE_NAMES = {code: (name, native) for code, name, native in DICTIONARY_LANGUAGES}
IDIOM_DEFINITIONS = {
    "raining cats and dogs": {
        "word": "raining cats and dogs",
        "phonetic": "",
        "text": "raining cats and dogs (idiom): raining very heavily.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Raining very heavily."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: মুষলধারে.",
    },
    "break a leg": {
        "word": "break a leg",
        "phonetic": "",
        "text": "break a leg (idiom): good luck, often said to performers before a show.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Good luck, often said to performers before a show."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: শুভকামনা.",
    },
    "piece of cake": {
        "word": "piece of cake",
        "phonetic": "",
        "text": "piece of cake (idiom): something very easy to do.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Something very easy to do."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: খুব সহজ.",
    },
    "bite the bullet": {
        "word": "bite the bullet",
        "phonetic": "",
        "text": "bite the bullet (idiom): to face a difficult situation with courage.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "To face a difficult situation with courage."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: সাহস করে মোকাবিলা করা.",
    },
    "spill the beans": {
        "word": "spill the beans",
        "phonetic": "",
        "text": "spill the beans (idiom): to reveal a secret.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "To reveal a secret."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: গোপন কথা ফাঁস করা.",
    },
    "under the weather": {
        "word": "under the weather",
        "phonetic": "",
        "text": "under the weather (idiom): feeling ill or unwell.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Feeling ill or unwell."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: অসুস্থ.",
    },
    "cost an arm and a leg": {
        "word": "cost an arm and a leg",
        "phonetic": "",
        "text": "cost an arm and a leg (idiom): to be very expensive.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "To be very expensive."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: খুব ব্যয়বহুল.",
    },
    "let the cat out of the bag": {
        "word": "let the cat out of the bag",
        "phonetic": "",
        "text": "let the cat out of the bag (idiom): to reveal a secret.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "To reveal a secret."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: গোপন কথা ফাঁস করা.",
    },
    "hit the sack": {
        "word": "hit the sack",
        "phonetic": "",
        "text": "hit the sack (idiom): to go to bed.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "To go to bed."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: ঘুমাতে যাওয়া.",
    },
    "a blessing in disguise": {
        "word": "a blessing in disguise",
        "phonetic": "",
        "text": "a blessing in disguise (idiom): something good that seemed bad at first.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Something good that seemed bad at first."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom.",
    },
    "actions speak louder than words": {
        "word": "actions speak louder than words",
        "phonetic": "",
        "text": "actions speak louder than words (idiom): what you do matters more than what you say.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "What you do matters more than what you say."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom.",
    },
    "add insult to injury": {
        "word": "add insult to injury",
        "phonetic": "",
        "text": "add insult to injury (idiom): to make a bad situation worse.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "To make a bad situation worse."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom.",
    },
    "back to the drawing board": {
        "word": "back to the drawing board",
        "phonetic": "",
        "text": "back to the drawing board (idiom): start over.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Start over."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom.",
    },
    "beat around the bush": {
        "word": "beat around the bush",
        "phonetic": "",
        "text": "beat around the bush (idiom): avoid the main topic.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Avoid the main topic."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom.",
    },
    "best of both worlds": {
        "word": "best of both worlds",
        "phonetic": "",
        "text": "best of both worlds (idiom): enjoy the advantages of two things.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Enjoy the advantages of two things."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom.",
    },
    "bite off more than you can chew": {
        "word": "bite off more than you can chew",
        "phonetic": "",
        "text": "bite off more than you can chew (idiom): take on too much.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Take on too much."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom.",
    },
    "burn the midnight oil": {
        "word": "burn the midnight oil",
        "phonetic": "",
        "text": "burn the midnight oil (idiom): work late into the night.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Work late into the night."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom.",
    },
    "call it a day": {
        "word": "call it a day",
        "phonetic": "",
        "text": "call it a day (idiom): stop working.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Stop working."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom.",
    },
    "cut corners": {
        "word": "cut corners",
        "phonetic": "",
        "text": "cut corners (idiom): do something poorly to save time or money.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Do something poorly to save time or money."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: খুব সহজ.",
    },
    "get out of hand": {
        "word": "get out of hand",
        "phonetic": "",
        "text": "get out of hand (idiom): become uncontrollable.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Become uncontrollable."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: গোপন কথা ফাঁস করা.",
    },
    "hang in there": {
        "word": "hang in there",
        "phonetic": "",
        "text": "hang in there (idiom): do not give up.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Do not give up."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: অসুস্থ.",
    },
    "in hot water": {
        "word": "in hot water",
        "phonetic": "",
        "text": "in hot water (idiom): in trouble.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "In trouble."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: ঘুমাতে যাওয়া.",
    },
    "kill two birds with one stone": {
        "word": "kill two birds with one stone",
        "phonetic": "",
        "text": "kill two birds with one stone (idiom): solve two problems at once.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Solve two problems at once."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: খুব ব্যয়বহুল.",
    },
    "miss the boat": {
        "word": "miss the boat",
        "phonetic": "",
        "text": "miss the boat (idiom): miss an opportunity.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Miss an opportunity."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: গোপন কথা ফাঁস করা.",
    },
    "on the same page": {
        "word": "on the same page",
        "phonetic": "",
        "text": "on the same page (idiom): agree.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Agree."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom.",
    },
    "pull someone's leg": {
        "word": "pull someone's leg",
        "phonetic": "",
        "text": "pull someone's leg (idiom): joke with someone.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Joke with someone."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom.",
    },
    "see eye to eye": {
        "word": "see eye to eye",
        "phonetic": "",
        "text": "see eye to eye (idiom): agree completely.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Agree completely."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom.",
    },
    "take it easy": {
        "word": "take it easy",
        "phonetic": "",
        "text": "take it easy (idiom): relax.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Relax."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: আরাম করা.",
    },
    "the early bird catches the worm": {
        "word": "the early bird catches the worm",
        "phonetic": "",
        "text": "the early bird catches the worm (idiom): starting early brings success.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Starting early brings success."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom.",
    },
    "once in a blue moon": {
        "word": "once in a blue moon",
        "phonetic": "",
        "text": "once in a blue moon (idiom): very rarely.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Very rarely."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: খুব কমই.",
    },
    "when pigs fly": {
        "word": "when pigs fly",
        "phonetic": "",
        "text": "when pigs fly (idiom): never.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Never."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom.",
    },
    "cats and dogs": {
        "word": "cats and dogs",
        "phonetic": "",
        "text": "cats and dogs (idiom): raining very heavily.",
        "meanings": [{"part_of_speech": "idiom", "definitions": [{"definition": "Raining very heavily."}], "synonyms": [], "antonyms": []}],
        "synonyms": [], "antonyms": [], "language_code": "en", "note": "Idiom. Bengali: মুষলধারে.",
    },
}
DICTIONARY_PATTERNS = (
    re.compile(r"^(?:define|definition of|meaning of)\s+(.+?)[?.!。？！]*$", re.I),
    re.compile(r"^what (?:does|do) (.+?) mean[?.!。？！]*$", re.I),
    re.compile(r"^what(?:'s| is) the (?:definition|meaning) of (.+?)[?.!。？！]*$", re.I),
)
DICTIONARY_STRIP_CHARS = " \t\r\n'\"“”‘’?.!。？！,;:"
DICTIONARY_SCRIPT_RES = (
    ("bn", re.compile(r"[\u0980-\u09FF]")),
    ("hi", re.compile(r"[\u0900-\u097F]")),
    ("ta", re.compile(r"[\u0B80-\u0BFF]")),
    ("te", re.compile(r"[\u0C00-\u0C7F]")),
    ("th", re.compile(r"[\u0E00-\u0E7F]")),
    ("ja", re.compile(r"[\u3040-\u309F\u30A0-\u30FF\u31F0-\u31FF]")),
    ("ko", re.compile(r"[\uAC00-\uD7AF\u1100-\u11FF\u3130-\u318F]")),
    ("ru", re.compile(r"[\u0400-\u04FF]")),
    ("zh", re.compile(r"[\u4E00-\u9FFF\u3400-\u4DBF]")),
)
DICTIONARY_ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
DICTIONARY_URDU_RE = re.compile(r"[ٹڈڑںےھۓ۔]")
DICTIONARY_PERSIAN_RE = re.compile(r"[پچژگکی]")
DICTIONARY_VIETNAMESE_RE = re.compile(r"[ơưđạảấầẩẫậẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]", re.I)
LIVE_USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"

ANSWER_PREFIXES = re.compile(r"^(what(?:'s| is| are)|who (?:is|was|are|were)|define|meaning of|tell me about|explain|calculate|compute|solve)\b[\s:]*", re.I)
WEATHER_RE = re.compile(r"\b(weather|forecast|temperature|how (?:hot|cold)|raining|rain|snowing|snow)\b", re.I)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_env_file() -> None:
    """Load KEY=VALUE lines from a local .env file without overriding the environment."""
    try:
        lines = (ROOT / ".env").read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        key, sep, value = line.strip().partition("=")
        key = key.strip()
        if sep and key and not key.startswith("#"):
            os.environ.setdefault(key, value.strip().strip("\"'"))


def clean_live_text(value: str, limit: int = 700) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    text = html.unescape(text)
    text = re.sub(r"\[(?:\d+|[a-z]|note \d+|citation needed)\]", "", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def live_cache(key: str, loader, ttl: int = LIVE_CACHE_TTL):
    now = time.time()
    with LIVE_CACHE_LOCK:
        hit = LIVE_CACHE.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    value = loader()
    with LIVE_CACHE_LOCK:
        if len(LIVE_CACHE) > 200:
            for old_key in sorted(LIVE_CACHE, key=lambda item: LIVE_CACHE[item][0])[:50]:
                LIVE_CACHE.pop(old_key, None)
        LIVE_CACHE[key] = (now, value)
    return value


def live_get(url: str, accept: str = "text/html,application/json;q=0.9,*/*;q=0.5", headers: dict | None = None) -> str:
    request_headers = {
        "User-Agent": LIVE_USER_AGENT,
        "Accept": accept,
        "Accept-Language": "en-US,en;q=0.9",
    }
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(url, headers=request_headers)
    with urllib.request.urlopen(request, timeout=LIVE_TIMEOUT) as response:
        raw = response.read(LIVE_MAX_BYTES + 1)
        if len(raw) > LIVE_MAX_BYTES:
            raise ValueError("Live source response is too large.")
        charset = response.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, "replace")


def fetch_favicon(domain: str):
    """Fetch and cache a site's /favicon.ico. Returns (content_type, bytes) or None."""
    now = time.time()
    with FAVICON_CACHE_LOCK:
        hit = FAVICON_CACHE.get(domain)
        if hit and now - hit[0] < FAVICON_CACHE_TTL:
            return hit[1]
    icon = None
    try:
        request = urllib.request.Request("https://" + domain + "/favicon.ico", headers={
            "User-Agent": LIVE_USER_AGENT,
            "Accept": "image/avif,image/webp,image/png,image/svg+xml,image/*,*/*;q=0.5",
        })
        with urllib.request.urlopen(request, timeout=4) as response:
            content_type = (response.headers.get_content_type() or "").lower()
            raw = response.read(FAVICON_MAX_BYTES + 1)
            if raw and len(raw) <= FAVICON_MAX_BYTES and content_type.startswith("image/"):
                icon = (content_type, raw)
    except Exception:
        icon = None
    with FAVICON_CACHE_LOCK:
        if len(FAVICON_CACHE) > 512:
            for old_key in sorted(FAVICON_CACHE, key=lambda item: FAVICON_CACHE[item][0])[:64]:
                FAVICON_CACHE.pop(old_key, None)
        FAVICON_CACHE[domain] = (now, icon)
    return icon


def live_date(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        return ""
    try:
        return parsedate_to_datetime(raw).date().isoformat()
    except (TypeError, ValueError, IndexError):
        match = re.search(r"\d{4}-\d{2}-\d{2}", raw)
        return match.group(0) if match else ""


def live_doc(url: str, title: str, description: str, published: str, provider: str):
    url = html.unescape((url or "").strip())
    try:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
            return None
        host = parts.hostname.lower().removeprefix("www.")
    except ValueError:
        return None
    url = urllib.parse.urlunsplit((parts.scheme.lower(), parts.netloc, parts.path or "/", parts.query, ""))
    title = clean_live_text(title, 300) or host
    description = clean_live_text(description, 700)
    return {
        "url": url, "domain": host, "title": title, "description": description,
        "published": live_date(published), "fetched_at": utc_now(), "provider": provider,
    }


def prism_live(query: str, limit: int = 10) -> dict:
    """Prism: our own crawled index, ranked by our own BM25 + PageRank engine."""
    def load():
        result = prism_engine.search(query, limit)
        return {"docs": result["results"], "answer": result["answer"], "called": True,
                "suggestion": result.get("suggestion"), "took_ms": result.get("took_ms", 0.0)}
    return live_cache("prism:" + query.lower() + f":{limit}", load)


def wikipedia_live(query: str, limit: int = 5) -> dict:
    """Fetch live Wikipedia search results from the MediaWiki API."""
    query = (query or "").strip()[:120]
    if not query:
        return {"docs": [], "called": False}

    def load():
        params = urllib.parse.urlencode({
            "action": "query",
            "generator": "search",
            "gsrsearch": query,
            "gsrlimit": max(1, min(int(limit), 10)),
            "prop": "extracts|info",
            "exintro": 1,
            "explaintext": 1,
            "inprop": "url",
            "format": "json",
            "origin": "*",
        })
        try:
            raw = live_get(
                "https://en.wikipedia.org/w/api.php?" + params,
                accept="application/json",
                headers={"User-Agent": "PrismSearch/2.0 (https://github.com/Nabil9888/prism)"},
            )
            payload = json.loads(raw)
        except Exception:
            return {"docs": [], "called": True}
        pages = ((payload or {}).get("query") or {}).get("pages") or {}
        parsed = prism_engine.parse_query(query)
        docs = []
        for page in pages.values():
            if not isinstance(page, dict):
                continue
            title = str(page.get("title") or "").strip()
            url = str(page.get("fullurl") or "").strip()
            if not url and title:
                url = "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"), safe="_()")
            extract = clean_live_text(page.get("extract") or "", 700)
            if not title or not url or not extract:
                continue
            doc = live_doc(url, title, extract, "", "Wikipedia")
            if not doc:
                continue
            doc_keys = set(prism_engine.expanded_keys(
                " ".join(str(doc.get(field) or "") for field in ("title", "description", "text"))
            ))
            variants = parsed.get("variants") or {}
            def has_term(term):
                return any(key in doc_keys for key in variants.get(term, [term]))
            terms = parsed["terms"]
            if terms and not all(has_term(term) for term in terms):
                continue
            groups = parsed["groups"]
            if groups and not any(all(has_term(term) for term in group) for group in groups):
                continue
            doc["text"] = extract
            docs.append(doc)
            if len(docs) >= limit:
                break
        return {"docs": docs, "called": True}

    return live_cache("wikipedia:" + query.lower() + f":{limit}", load)


def _normalize_dictionary_word(raw: str) -> str:
    word = re.sub(r"\s+", " ", (raw or "").strip()).strip(DICTIONARY_STRIP_CHARS)
    word = word.strip("'’- \t")
    if not word or len(word) > 60 or any(ch.isspace() for ch in word):
        return ""
    has_letter = False
    for index, ch in enumerate(word):
        if ch.isalpha():
            has_letter = True
        elif unicodedata.category(ch).startswith("M"):
            continue
        elif ch in "'’-" and 0 < index < len(word) - 1:
            continue
        elif ch in "\u200c\u200d":
            continue
        else:
            return ""
    return word.lower() if has_letter else ""


def detect_dictionary_language(word: str) -> str:
    """Pick a dictionary language from the script of the word."""
    word = word or ""
    if DICTIONARY_ARABIC_RE.search(word):
        if DICTIONARY_URDU_RE.search(word):
            return "ur"
        if DICTIONARY_PERSIAN_RE.search(word):
            return "fa"
        return "ar"
    for code, pattern in DICTIONARY_SCRIPT_RES:
        if pattern.search(word):
            return code
    if DICTIONARY_VIETNAMESE_RE.search(word):
        return "vi"
    return "en"


def dictionary_language(word: str, requested: str = "auto") -> str:
    code = (requested or "auto").strip().lower()
    if code in DICTIONARY_LANGUAGE_NAMES:
        return code
    return detect_dictionary_language(word)


def dictionary_language_info(code: str) -> dict:
    name, native = DICTIONARY_LANGUAGE_NAMES.get(code, (code, code))
    return {"code": code, "name": name, "native": native}


def dictionary_word(query: str) -> str:
    """Return the word to look up, or '' when the query is not a dictionary lookup."""
    text = re.sub(r"\s+", " ", (query or "").strip())
    if text.lower() in IDIOM_DEFINITIONS:
        return text.lower()
    if not text or len(text) > 60:
        return ""
    for pattern in DICTIONARY_PATTERNS:
        match = pattern.match(text)
        if match:
            return _normalize_dictionary_word(match.group(1))
    return _normalize_dictionary_word(text)


def _clean_word_list(value, limit: int = 12) -> list:
    result = []
    if not isinstance(value, list):
        return result
    seen = set()
    for item in value:
        raw = item.get("word") or item.get("text") if isinstance(item, dict) else item
        word_text = clean_live_text(str(raw or ""), 40)
        if word_text and word_text.lower() not in seen:
            seen.add(word_text.lower())
            result.append(word_text)
        if len(result) >= limit:
            break
    return result


def _pick_audio(items) -> str:
    if not isinstance(items, list):
        return ""
    for item in items:
        if not isinstance(item, dict):
            continue
        audio = str(item.get("audio") or "").strip()
        if not audio:
            continue
        if audio.startswith("//"):
            audio = "https:" + audio
        if audio.startswith("https://") or audio.startswith("http://"):
            return audio[:300]
    return ""


def apiverve_pronunciation(word: str) -> str:
    key = os.environ.get("APIVERVE_API_KEY", "").strip()
    if not key or not word:
        return ""
    url = "https://api.apiverve.com/v1/wordpronunciation?word=" + urllib.parse.quote(word)
    request = urllib.request.Request(url, headers={"x-api-key": key})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, json.JSONDecodeError, TimeoutError):
        return ""
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        return ""
    data = payload.get("data")
    if not isinstance(data, dict):
        return ""
    return clean_live_text(str(data.get("pronounciation") or data.get("pronunciation") or ""), 80)


def _gemini_response(body: dict, model: str) -> dict | None:
    """Send one Gemini generateContent request. Return None on any failure."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    request = urllib.request.Request(
        GEMINI_API_URL + urllib.parse.quote(model, safe=".-_") + ":generateContent",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": key, "User-Agent": LIVE_USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=LIVE_TIMEOUT) as response:
            raw = response.read(LIVE_MAX_BYTES + 1)
        if len(raw) > LIVE_MAX_BYTES:
            return None
        payload = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def _groq_key() -> str:
    return os.environ.get("GROQ_API_KEY", "").strip()


def _groq_chat(messages: list[dict], *, model: str = "", json_mode: bool = False,
               tools: list[dict] | None = None, timeout: float = 30.0,
               max_tokens: int = 1200) -> str | None:
    """Send one Groq chat completion (OpenAI-compatible). Return reply text or None."""
    key = _groq_key()
    if not key:
        return None
    body = {
        "model": model or os.environ.get("GROQ_MODEL", "").strip() or GROQ_DEFAULT_MODEL,
        "messages": messages,
        "temperature": 0.2,
        "max_completion_tokens": max_tokens,
        "reasoning_effort": "low",
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    if tools:
        body["tools"] = tools
    request = urllib.request.Request(
        GROQ_API_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key,
                 "User-Agent": LIVE_USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(LIVE_MAX_BYTES + 1)
        if len(raw) > LIVE_MAX_BYTES:
            return None
        payload = json.loads(raw.decode("utf-8", "replace"))
        content = payload["choices"][0]["message"]["content"]
    except Exception:
        return None
    return str(content or "")


def _zai_key() -> str:
    return (os.environ.get("ZAI_API_KEY", "").strip()
            or os.environ.get("ZHIPU_API_KEY", "").strip()
            or os.environ.get("Z_AI_API_KEY", "").strip())


def _zai_chat(messages: list[dict], *, model: str = "", json_mode: bool = False,
              timeout: float = 30.0, max_tokens: int = 1200) -> str | None:
    """Send one Z.ai (Zhipu GLM) chat completion. Return reply text or None."""
    key = _zai_key()
    if not key:
        return None
    body = {
        "model": model or os.environ.get("ZAI_MODEL", "").strip() or ZAI_DEFAULT_MODEL,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": max_tokens,
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    request = urllib.request.Request(
        ZAI_API_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key,
                 "User-Agent": LIVE_USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(LIVE_MAX_BYTES + 1)
        if len(raw) > LIVE_MAX_BYTES:
            return None
        payload = json.loads(raw.decode("utf-8", "replace"))
        content = payload["choices"][0]["message"]["content"]
    except Exception:
        return None
    if isinstance(content, list):
        content = "".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    return str(content or "")


def _gemini_json(prompt: str, image: dict | None = None) -> dict | None:
    """Ask Gemini for a JSON object, then Groq text models. Return None on failure."""
    model = os.environ.get("GEMINI_MODEL", GEMINI_DEFAULT_MODEL).strip() or GEMINI_DEFAULT_MODEL
    parts = []
    has_image = isinstance(image, dict) and bool(image.get("mime_type")) and bool(image.get("data"))
    if has_image:
        parts.append({"inline_data": {"mime_type": image["mime_type"], "data": image["data"]}})
    parts.append({"text": prompt})
    body = {
        "contents": [{"parts": parts}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2,
                             "maxOutputTokens": 800, "thinkingConfig": {"thinkingBudget": 0}},
    }
    payload = _gemini_response(body, model)
    if payload:
        try:
            reply_parts = payload["candidates"][0]["content"]["parts"]
            entry = json.loads("".join(str(part.get("text") or "") for part in reply_parts))
        except Exception:
            entry = None
        if isinstance(entry, dict):
            return entry
    if has_image:
        return None
    reply = _groq_chat([{"role": "user", "content": prompt}], json_mode=True,
                       timeout=30.0, max_tokens=800)
    try:
        entry = json.loads(reply or "")
    except Exception:
        entry = None
    if isinstance(entry, dict):
        return entry
    reply = _zai_chat([{"role": "user", "content": prompt}], json_mode=True,
                      timeout=30.0, max_tokens=800)
    try:
        entry = json.loads(reply or "")
    except Exception:
        return None
    return entry if isinstance(entry, dict) else None


def _gemini_grounded_search(query: str, limit: int = 5) -> dict | None:
    """Fallback answer with Google Search grounding through the official SDK.

    Uses the Gemini Interactions API. The model name comes from
    GEMINI_SEARCH_MODEL (default gemini-helium). Returns summary, sources and
    live docs, or None on API error or timeout.
    """
    query = (query or "").strip()[:400]
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not query or not key:
        return None
    model = os.environ.get("GEMINI_SEARCH_MODEL", "").strip() or GEMINI_SEARCH_DEFAULT_MODEL
    try:
        from google import genai
        from google.genai import types
    except Exception:
        return None
    try:
        timeout = ai_fallback_timeout()
        client = genai.Client(
            api_key=key,
            http_options=types.HttpOptions(
                timeout=timeout * 1000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        prompt = (
            f"Provide a concise, neutral summary for the search query: '{query}'. "
            "Use authoritative sources such as Wikipedia and major news outlets."
        )
        interaction = client.interactions.create(
            model=model,
            input=prompt,
            tools=[{"type": "google_search"}],
            timeout=timeout,
        )
    except Exception:
        return None
    try:
        summary = clean_live_text(str(getattr(interaction, "output_text", "") or ""), 1200)
    except Exception:
        summary = ""
    docs = []
    sources = []
    seen = set()
    for step in getattr(interaction, "steps", None) or []:
        if getattr(step, "type", None) != "model_output":
            continue
        for block in getattr(step, "content", None) or []:
            if getattr(block, "type", None) != "text":
                continue
            for annotation in getattr(block, "annotations", None) or []:
                if getattr(annotation, "type", None) != "url_citation":
                    continue
                url = str(getattr(annotation, "url", "") or "").strip()
                title = clean_live_text(str(getattr(annotation, "title", "") or ""), 160)
                if not url or url in seen:
                    continue
                seen.add(url)
                doc = live_doc(url, title, "", "", "Gemini Search")
                if not doc:
                    continue
                doc["snippet"] = summary[:300]
                docs.append(doc)
                sources.append({"title": doc["title"], "url": doc["url"], "domain": doc["domain"]})
                if len(docs) >= max(1, int(limit)):
                    break
            if len(docs) >= max(1, int(limit)):
                break
        if len(docs) >= max(1, int(limit)):
            break
    if not summary and not docs:
        return None
    answer = None
    if summary:
        answer = {
            "text": summary,
            "citations": [{"title": src["title"], "url": src["url"], "domain": src["domain"]} for src in sources],
            "sources": sources,
            "kind": "ai", "label": "AI summary",
            "note": "AI summary with Google Search grounding. Check the cited pages.",
        }
    return {"summary": summary, "sources": sources, "answer": answer, "docs": docs}


def _groq_web_search(query: str, limit: int = 5) -> dict | None:
    """Grounded answer with Groq built-in browser search."""
    query = (query or "").strip()[:400]
    if not query or not _groq_key():
        return None
    prompt = (
        f"Search the web and give a concise, neutral summary for the search query: '{query}'. "
        "Use authoritative sources such as Wikipedia and major news outlets. "
        "Put inline citation markers like [1] after claims, and end with a 'Sources:' list of URLs."
    )
    content = _groq_chat(
        [{"role": "user", "content": prompt}],
        tools=[{"type": "browser_search"}],
        timeout=ai_fallback_timeout(),
        max_tokens=1200,
    )
    if not content:
        return None
    urls = []
    seen = set()
    for match in re.finditer(r"https?://[^\s<>\"'\)\]]+", content):
        url = match.group(0).rstrip(".,;:")
        if not url or url in seen:
            continue
        seen.add(url)
        urls.append(url)
        if len(urls) >= max(1, int(limit)):
            break
    summary = re.sub(r"【[^】]*】", "", content)
    summary = re.sub(r"(?im)^\s*(?:\*\*)?sources?(?:\*\*)?\s*:?\s*$", "", summary)
    summary = re.sub(r"(?m)^\s*[-*]?\s*https?://\S+\s*$", "", summary)
    summary = re.sub(r"\n{3,}", "\n\n", summary).strip()[:1200]
    docs = []
    sources = []
    for url in urls:
        doc = live_doc(url, "", "", "", "Groq Search")
        if not doc:
            continue
        doc["snippet"] = summary[:300]
        docs.append(doc)
        sources.append({"title": doc["title"], "url": doc["url"], "domain": doc["domain"]})
    if not summary and not docs:
        return None
    answer = None
    if summary:
        answer = {
            "text": summary,
            "citations": [{"title": src["title"], "url": src["url"], "domain": src["domain"]} for src in sources],
            "sources": sources,
            "kind": "ai", "label": "AI summary",
            "note": "AI summary with Groq web search grounding. Check the cited pages.",
        }
    return {"summary": summary, "sources": sources, "answer": answer, "docs": docs}


def _parallel_key() -> str:
    return os.environ.get("PARALLEL_API_KEY", "").strip()


def parallel_web_search(query: str, limit: int = 5) -> dict | None:
    """Search the web with the Parallel Search API when configured."""
    query = (query or "").strip()[:400]
    key = _parallel_key()
    if not query or not key:
        return None
    max_results = max(1, min(int(limit), 20))
    body = {
        "objective": f"Find reliable, current web sources for: {query}",
        "search_queries": [re.sub(r"[\"']", " ", query)],
        "advanced_settings": {"max_results": max_results},
    }
    request = urllib.request.Request(
        PARALLEL_API_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-api-key": key,
                 "User-Agent": LIVE_USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=ai_fallback_timeout()) as response:
            raw = response.read(LIVE_MAX_BYTES + 1)
        if len(raw) > LIVE_MAX_BYTES:
            return None
        payload = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return None
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        return None
    docs = []
    sources = []
    seen = set()
    for item in results:
        if not isinstance(item, dict) or len(docs) >= max_results:
            continue
        url = str(item.get("url") or "").strip()
        if not url or url in seen:
            continue
        excerpts = item.get("excerpts") if isinstance(item.get("excerpts"), list) else []
        snippet = clean_live_text(" ".join(str(part) for part in excerpts if part), 700)
        doc = live_doc(url, str(item.get("title") or ""), snippet,
                       str(item.get("publish_date") or ""), PARALLEL_SEARCH_PROVIDER)
        if not doc:
            continue
        seen.add(url)
        doc["text"] = snippet
        docs.append(doc)
        sources.append({"title": doc["title"], "url": doc["url"], "domain": doc["domain"]})
    if not docs:
        return None
    return {"summary": "", "sources": sources, "answer": None, "docs": docs,
            "provider": PARALLEL_SEARCH_PROVIDER}


def gemini_web_search(query: str, limit: int = 5) -> dict | None:
    """Grounded answer from Gemini Google Search, then Groq, then Parallel."""
    result = _gemini_grounded_search(query, limit)
    if result:
        return result
    result = _groq_web_search(query, limit)
    if result:
        return result
    return parallel_web_search(query, limit)


def normalize_ai_query(query: str) -> str:
    """Lowercase, NFC-normalize and collapse whitespace for the cache key."""
    text = unicodedata.normalize("NFC", str(query or "")).casefold()
    return " ".join(text.split())


def ai_fallback_threshold() -> int:
    """Local result count below which the Gemini fallback runs (default 1 = only 0)."""
    raw = os.environ.get("AI_FALLBACK_MIN_RESULTS", "").strip()
    try:
        return max(0, int(raw)) if raw else AI_FALLBACK_DEFAULT_THRESHOLD
    except ValueError:
        return AI_FALLBACK_DEFAULT_THRESHOLD


def ai_fallback_cache_ttl() -> int:
    raw = os.environ.get("AI_FALLBACK_CACHE_TTL", "").strip()
    try:
        return max(0, int(raw)) if raw else AI_FALLBACK_CACHE_TTL
    except ValueError:
        return AI_FALLBACK_CACHE_TTL


def ai_fallback_timeout() -> float:
    raw = os.environ.get("AI_FALLBACK_TIMEOUT", "").strip()
    try:
        return max(1.0, float(raw)) if raw else float(AI_FALLBACK_DEFAULT_TIMEOUT)
    except ValueError:
        return float(AI_FALLBACK_DEFAULT_TIMEOUT)


def _frontier_db_path() -> str:
    return os.environ.get("FRONTIER_DB", "").strip() or str(ROOT / "frontier.db")


def _append_ai_seed_lines(path: str, urls: list[str]) -> None:
    """Append new auto seed URLs to seeds.txt so the next crawl includes them."""
    try:
        import discover_seeds
        existing = {discover_seeds.normalize_url(url) for url in discover_seeds.read_seeds(path)}
        new_urls = [url for url in urls if url and url not in existing]
        if not new_urls:
            return
        seed_path = Path(path)
        text = seed_path.read_text(encoding="utf-8") if seed_path.exists() else ""
        if text and not text.endswith("\n"):
            text += "\n"
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        text += "\n# Auto-discovered seeds (" + stamp + ")\n"
        text += "\n".join(new_urls) + "\n\n"
        seed_path.write_text(text, encoding="utf-8")
    except Exception:
        pass


def queue_ai_seed_urls(urls, query: str = "") -> list[str]:
    """Queue Gemini grounding URLs for crawling. Duplicates are ignored.

    New rows go into the SQLite frontier `urls` table (UNIQUE on url) and new
    URLs are appended to seeds.txt for the next crawler run.
    """
    seeds_path = os.environ.get("SEEDS_FILE", "").strip() or str(ROOT / "seeds.txt")
    added: list[str] = []
    with AI_SEED_LOCK:
        try:
            import discover_seeds
            existing_seeds = {
                discover_seeds.normalize_url(url) for url in discover_seeds.read_seeds(seeds_path)
            }
            candidates: list[str] = []
            seen = set()
            for raw in urls or []:
                raw = str(raw or "").strip()
                if not raw:
                    continue
                try:
                    resolved = discover_seeds.resolve_grounding_url(raw)
                except Exception:
                    resolved = ""
                url = resolved or discover_seeds.normalize_url(raw)
                if not url or url in seen or url in existing_seeds:
                    continue
                if not discover_seeds.is_article_url(url):
                    continue
                seen.add(url)
                candidates.append(url)
            if not candidates:
                return []
            with Frontier(_frontier_db_path()) as frontier:
                for url in candidates:
                    if frontier.add(url, source="auto", discovered_from="gemini_search"):
                        added.append(url)
            if added:
                _append_ai_seed_lines(seeds_path, added)
        except Exception:
            return added
    return added


def ai_search_fallback(query: str, limit: int = 5, local_count: int = 0) -> dict | None:
    """Run the cached Gemini fallback and auto-seed its sources.

    Returns None when the local index meets the threshold, when Gemini has no
    key, or when the request fails. Answers are cached per normalized query in
    the frontier database.
    """
    query = str(query or "").strip()
    if not query or local_count >= ai_fallback_threshold():
        return None
    query_key = normalize_ai_query(query)
    try:
        with Frontier(_frontier_db_path()) as frontier:
            cached = frontier.ai_cache_get(query_key)
        if cached:
            result = dict(cached)
            result["cached"] = True
            result["seeded"] = []
            return result
    except Exception:
        pass
    try:
        result = gemini_web_search(query, limit)
    except Exception:
        result = None
    if not result:
        return None
    urls = [source.get("url") for source in result.get("sources") or [] if isinstance(source, dict)]
    result["seeded"] = queue_ai_seed_urls(urls, query)
    result["cached"] = False
    try:
        ttl = ai_fallback_cache_ttl()
        if ttl > 0:
            payload = {key: result.get(key) for key in ("summary", "sources", "answer", "docs")}
            with Frontier(_frontier_db_path()) as frontier:
                frontier.ai_cache_set(query_key, query, payload, ttl_seconds=ttl)
    except Exception:
        pass
    return result


def _ai_overview_local_search(query: str, limit: int = 3):
    try:
        result = prism_live(query, int(limit))
    except Exception:
        return []
    return list(result.get("docs") or []) if isinstance(result, dict) else []


def _ai_overview_web_search(query: str, limit: int = 3):
    try:
        parallel = parallel_web_search(query, int(limit))
    except Exception:
        parallel = None
    if parallel and (parallel.get("docs") or parallel.get("sources")):
        return parallel
    try:
        return gemini_web_search(query, int(limit)) or {}
    except Exception:
        return {}


def _ai_overview_cache_get(query_key: str):
    try:
        with Frontier(_frontier_db_path()) as frontier:
            return frontier.ai_cache_get(query_key)
    except Exception:
        return None


def _ai_overview_cache_set(query_key: str, query: str, payload: dict, ttl_seconds: int):
    try:
        with Frontier(_frontier_db_path()) as frontier:
            frontier.ai_cache_set(query_key, query, payload, ttl_seconds=ttl_seconds)
    except Exception:
        pass


def generate_ai_overview(query: str, local_docs=None, local_count=None,
                         limit: int = 5, force: bool = False) -> dict | None:
    """Adapter from the server helpers into the AI Overview pipeline."""
    try:
        return ai_overview.generate_overview(
            query,
            local_docs=list(local_docs or []),
            local_count=local_count,
            limit=limit,
            local_search=_ai_overview_local_search,
            web_search=_ai_overview_web_search,
            seed_urls=queue_ai_seed_urls,
            cache_get=_ai_overview_cache_get,
            cache_set=_ai_overview_cache_set,
            force=force,
        )
    except Exception:
        return None


def followup_ai_overview(question: str, query: str, summary: str = "", sources=None) -> dict | None:
    try:
        return ai_overview.answer_followup(question, query, summary, sources or [])
    except Exception:
        return None


def gemini_dictionary_answer(word: str, language: str = "en") -> dict | None:
    if not word:
        return None
    info = dictionary_language_info(language)
    prompt = (
        f"Write one dictionary entry for the {info['name']} word or phrase {json.dumps(word, ensure_ascii=False)} "
        f"(language code {language}). Use clear, simple English for definitions. "
        "Use examples in the word's own language when possible. Return only JSON with this shape: "
        '{"word":"...","phonetic":"...","meanings":[{"partOfSpeech":"...",'
        '"definitions":[{"definition":"...","example":"..."}],'
        '"synonyms":["..."],"antonyms":["..."]}]}. '
        "Give at most 2 parts of speech, 3 definitions each, and 6 synonyms and antonyms each."
    )
    entry = _gemini_json(prompt)
    if not entry:
        return None
    answer = build_dictionary_answer(word, [entry], language)
    if not answer:
        return None
    answer["citations"] = []
    answer["note"] = "AI-assisted definitions."
    return answer


IMAGE_DATA_URL_RE = re.compile(r"^data:image/(png|jpe?g|webp|gif);base64,([A-Za-z0-9+/=\s]+)$")


def _parse_image_data_url(value: str) -> tuple[str, str] | None:
    """Return (mime_type, base64 data) for a supported image data URL, else None."""
    match = IMAGE_DATA_URL_RE.match(str(value or "").strip())
    if not match:
        return None
    ext = match.group(1).lower()
    mime_type = "image/jpeg" if ext in ("jpg", "jpeg") else "image/" + ext
    data = re.sub(r"\s+", "", match.group(2))
    if len(data) > 8_000_000:
        return None
    return mime_type, data


def gemini_image_search(image_data_url: str) -> dict | None:
    """Describe an image and suggest a web search query with Gemini."""
    parsed = _parse_image_data_url(image_data_url)
    if not parsed:
        return None
    mime_type, data = parsed
    prompt = (
        "Look at this image and describe it for a search engine. Use clear, simple English. "
        'Return only JSON with this shape: {"description":"...","query":"...","tags":["..."]}. '
        "description: one or two sentences about what the image shows. "
        "query: a short web search query (2 to 8 words) that finds information or similar images. "
        "tags: up to 5 short keywords."
    )
    entry = _gemini_json(prompt, {"mime_type": mime_type, "data": data})
    if not isinstance(entry, dict):
        return None
    description = str(entry.get("description") or "").strip()[:1000]
    if not description:
        return None
    query = str(entry.get("query") or "").strip()[:120]
    tags = [str(tag).strip()[:40] for tag in (entry.get("tags") or []) if str(tag).strip()][:5]
    return {
        "text": description, "query": query, "tags": tags, "kind": "image", "label": "Image search",
        "citations": [], "note": "Image described by Google Gemini. Check the results.",
    }


def searxng_image_search(query: str, limit: int = 12) -> list[dict]:
    """Fetch image results from a SearXNG instance (SEARXNG_URL with JSON enabled)."""
    base = os.environ.get("SEARXNG_URL", "").strip().rstrip("/")
    query = (query or "").strip()[:120]
    if not base or not query:
        return []
    params = urllib.parse.urlencode({"q": query, "format": "json", "categories": "images", "safesearch": "1"})
    try:
        payload = json.loads(live_get(base + "/search?" + params, accept="application/json"))
    except Exception:
        return []
    if not isinstance(payload, dict):
        return []
    images = []
    for item in payload.get("results") or []:
        if not isinstance(item, dict) or len(images) >= limit:
            continue
        page = str(item.get("url") or "").strip()
        image = str(item.get("img_src") or item.get("thumbnail_src") or "").strip()
        thumb = str(item.get("thumbnail_src") or image).strip()
        if not page.startswith(("http://", "https://")) or not image.startswith(("http://", "https://")):
            continue
        if not thumb.startswith(("http://", "https://")):
            thumb = image
        images.append({
            "title": str(item.get("title") or "").strip()[:200],
            "url": page[:500],
            "image": image[:500],
            "thumbnail": thumb[:500],
            "source": str(item.get("source") or "").strip()[:120],
            "resolution": str(item.get("resolution") or "").strip()[:40],
        })
    return images


def wikipedia_image_search(query: str, limit: int = 12) -> list[dict]:
    """Fetch thumbnail images for Wikipedia pages matching query."""
    query = (query or "").strip()[:120]
    if not query:
        return []
    params = urllib.parse.urlencode({
        "action": "query",
        "generator": "search",
        "gsrsearch": query,
        "gsrlimit": min(limit, 20),
        "prop": "pageimages|info",
        "piprop": "thumbnail",
        "pithumbsize": 320,
        "inprop": "url",
        "format": "json",
        "origin": "*",
    })
    request = urllib.request.Request(
        "https://en.wikipedia.org/w/api.php?" + params,
        headers={"Accept": "application/json", "User-Agent": "PrismSearch/2.0 (https://github.com/Nabil9888/prism)"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except Exception:
        return []
    if not isinstance(payload, dict):
        return []
    pages = (payload.get("query") or {}).get("pages") or {}
    images = []
    seen = set()
    for page in pages.values():
        if not isinstance(page, dict) or len(images) >= limit:
            continue
        thumbnail = ((page.get("thumbnail") or {}).get("source") or "").strip()
        page_url = str(page.get("fullurl") or "").strip()
        if not page_url:
            title = str(page.get("title") or "").strip().replace(" ", "_")
            page_url = "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title, safe="_()")
        if not thumbnail.startswith(("http://", "https://")) or not page_url.startswith(("http://", "https://")):
            continue
        if thumbnail in seen:
            continue
        seen.add(thumbnail)
        images.append({
            "title": str(page.get("title") or "").strip()[:200],
            "url": page_url[:500],
            "image": thumbnail[:500],
            "thumbnail": thumbnail[:500],
            "source": "Wikipedia",
            "resolution": "",
        })
    return images


PRIMIFY_RE = re.compile(r"\b(?:google\s+gemini|gemini)\b", re.IGNORECASE)
PRIM_INTRO_RE = re.compile(
    r"^\s*(?:i\s*(?:'m|am)\s+prim\b(?:\s+here)?\s*[.,:;!\-–—]*\s*"
    r"|(?:this\s+is\s+prim|as\s+prim|prim\s+here)\b\s*[.,:;!\-–—]+\s*)",
    re.IGNORECASE,
)


def primify_text(text: str) -> str:
    """Replace Gemini mentions with prim so answers stay in prim's name."""
    return PRIMIFY_RE.sub("prim", str(text or ""))


def strip_prim_intro(text: str) -> str:
    """Remove a leading self-introduction so answers start with the content."""
    value = str(text or "").strip()
    while True:
        cleaned = PRIM_INTRO_RE.sub("", value, count=1).strip()
        if cleaned == value:
            return value
        value = cleaned


def _prim_context(query: str) -> tuple[list[dict], dict]:
    try:
        result = prism_engine.search(query, 8)
    except Exception:
        return [], {}
    if not isinstance(result, dict):
        return [], {}
    context = []
    for doc in (result.get("results") or [])[:6]:
        if not isinstance(doc, dict):
            continue
        url = str(doc.get("url") or "").strip()
        if not url:
            continue
        body = " ".join(str(doc.get(key) or "") for key in ("snippet", "description", "text"))
        context.append({
            "title": str(doc.get("title") or url)[:200],
            "url": url[:500],
            "domain": str(doc.get("domain") or "")[:120],
            "text": " ".join(body.split())[:700],
        })
    return context, result


def gemini_prim_answer(question: str) -> dict | None:
    """Ask Gemini to answer a prim chat question from Prism results."""
    question = (question or "").strip()
    if not question:
        return None
    if question.lower() == "hi":
        return {"text": "Hi there, I am prim. What can I do for you?", "citations": [], "kind": "ai", "label": "prim", "note": "Answered by prim. Check the cited pages."}
    context, _ = _prim_context(question)
    sources = "\n\n".join(
        f"[{index}] {item['title']}\nURL: {item['url']}\n{item['text']}"
        for index, item in enumerate(context, 1)
    )
    prompt = (
        "You are prim, the assistant inside Prism Search. Answer as prim. "
        "The word 'prim' means neat, precise, and proper. "
        "Prism is a small search engine built from scratch with its own index of about 1,100 web pages; a prism is also a glass shape that splits light into a spectrum. "
        "Prism ranks pages with BM25, title and heading boosts, phrase bonuses, and a PageRank authority score. "
        "It supports quoted phrases, AND/OR/NOT, -word exclusions, site: filters, after:/before: date filters, fuzzy spelling matches, snippets, quick answers copied from pages, and autocomplete. "
        "It runs on a local Python server or in the browser on a static host. "
        "prim answers using the top Prism search results as context and cites matching URLs. "
        "Use these facts when asked about prim or Prism. "
        "Do not introduce yourself and do not start the answer with 'I am prim' or 'As prim'. "
        "Never mention Gemini, Google, or that you are a language model. "
        "Answer the question in clear, simple English. "
        "Use the search results below when they help. Do not invent facts or URLs. "
        'Return only JSON with this shape: {"answer":"...","citation_urls":["..."]}. '
        "citation_urls must contain only URLs from the search results that support the answer. "
        "Keep the answer under 120 words.\n\n"
        f"Question: {json.dumps(question, ensure_ascii=False)}\n\n"
        f"Search results:\n{sources or '(none)'}"
    )
    entry = _gemini_json(prompt)
    if not isinstance(entry, dict):
        return None
    text = strip_prim_intro(primify_text(str(entry.get("answer") or "").strip()))[:4000]
    if not text:
        return None
    by_url = {item["url"]: item for item in context}
    citations = []
    seen = set()
    for raw in entry.get("citation_urls") or []:
        url = str(raw or "").strip()
        if not url or url in seen or url not in by_url:
            continue
        seen.add(url)
        item = by_url[url]
        citations.append({"title": item["title"], "url": url, "domain": item["domain"]})
    return {
        "text": text, "citations": citations, "kind": "ai", "label": "prim",
        "note": "Answered by prim. Check the cited pages.",
    }


def build_idiom_answer(word: str) -> dict | None:
    item = IDIOM_DEFINITIONS.get((word or "").lower())
    if not item:
        return None
    code = item.get("language_code", "en")
    return {
        "kind": "dictionary", "label": "Dictionary", "word": item["word"], "phonetic": item.get("phonetic", ""),
        "audio": "", "language": dictionary_language_info(code), "meanings": item["meanings"],
        "synonyms": item.get("synonyms", []), "antonyms": item.get("antonyms", []), "text": item["text"],
        "citations": [{"title": "Idiom: " + item["word"], "url": "https://en.wiktionary.org/wiki/" + urllib.parse.quote(item["word"].replace(" ", "_")), "domain": "en.wiktionary.org"}],
        "note": item.get("note", ""),
    }


def build_dictionary_answer(word: str, payload, language: str = "en") -> dict | None:
    entries = [item for item in (payload if isinstance(payload, list) else [])
               if isinstance(item, dict) and item.get("meanings")]
    if not entries:
        return None
    display = clean_live_text(str(entries[0].get("word") or word), 60) or word
    phonetic = ""
    audio = ""
    for entry in entries:
        if not phonetic:
            phonetic = clean_live_text(str(entry.get("phonetic") or ""), 40)
        phonetics = entry.get("phonetics") or []
        if not phonetic:
            for item in phonetics:
                if isinstance(item, dict) and item.get("text"):
                    phonetic = clean_live_text(str(item["text"]), 40)
                    break
        if not audio:
            audio = _pick_audio(phonetics)
    meanings = []
    by_part = {}
    synonyms = []
    antonyms = []
    total = 0
    for entry in entries:
        for meaning in entry.get("meanings") or []:
            if not isinstance(meaning, dict) or len(meanings) >= 6 or total >= 12:
                continue
            part = clean_live_text(str(meaning.get("partOfSpeech") or ""), 30) or "word"
            if part in by_part:
                target = by_part[part]
            else:
                if len(meanings) >= 6:
                    continue
                target = {"part_of_speech": part, "definitions": [], "synonyms": [], "antonyms": []}
                by_part[part] = target
                meanings.append(target)
            part_words = _clean_word_list(meaning.get("synonyms"))
            part_opposites = _clean_word_list(meaning.get("antonyms"))
            for item in meaning.get("definitions") or []:
                if not isinstance(item, dict) or len(target["definitions"]) >= 4 or total >= 12:
                    continue
                definition = clean_live_text(str(item.get("definition") or ""), 400)
                if not definition:
                    continue
                entry_def = {"definition": definition}
                example = clean_live_text(str(item.get("example") or ""), 240)
                if example:
                    entry_def["example"] = example
                target["definitions"].append(entry_def)
                total += 1
                part_words.extend(_clean_word_list(item.get("synonyms")))
                part_opposites.extend(_clean_word_list(item.get("antonyms")))
            for word_text in part_words:
                if len(target["synonyms"]) < 8 and word_text.lower() not in [w.lower() for w in target["synonyms"]]:
                    target["synonyms"].append(word_text)
            for word_text in part_opposites:
                if len(target["antonyms"]) < 8 and word_text.lower() not in [w.lower() for w in target["antonyms"]]:
                    target["antonyms"].append(word_text)
            for word_text in target["synonyms"]:
                if len(synonyms) < 12 and word_text.lower() not in [w.lower() for w in synonyms]:
                    synonyms.append(word_text)
            for word_text in target["antonyms"]:
                if len(antonyms) < 12 and word_text.lower() not in [w.lower() for w in antonyms]:
                    antonyms.append(word_text)
    meanings = [item for item in meanings if item["definitions"]]
    if not meanings:
        return None
    first = meanings[0]
    text = f"{display} ({first['part_of_speech']}): {first['definitions'][0]['definition']}"
    url = "https://en.wiktionary.org/wiki/" + urllib.parse.quote(display.lower().replace(" ", "_"))
    return {
        "kind": "dictionary", "label": "Dictionary", "word": display, "phonetic": phonetic,
        "audio": audio, "language": dictionary_language_info(language), "meanings": meanings,
        "synonyms": synonyms, "antonyms": antonyms, "text": text,
        "pronunciation": apiverve_pronunciation(display) if language == "en" else "",
        "citations": [{"title": "Wiktionary: " + display, "url": url, "domain": "en.wiktionary.org"}],
        "note": "Definitions from Wiktionary, through the Free Dictionary API. Check the source for more senses.",
    }


def _pick_supported_language(payload) -> str:
    entries = payload.get("entries") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        return ""
    usable = [item for item in entries if isinstance(item, dict) and isinstance(item.get("language"), dict)
              and isinstance(item.get("senses"), list)
              and any(isinstance(sense, dict) and sense.get("definition") for sense in item["senses"])]
    for skip_english in (True, False):
        for item in usable:
            code = str(item["language"].get("code") or "").lower()
            if code not in DICTIONARY_LANGUAGE_NAMES or (skip_english and code == "en"):
                continue
            return code
    return ""


def build_freedictionary_answer(word: str, payload, language: str = "en") -> dict | None:
    if not isinstance(payload, dict):
        return None
    raw_entries = payload.get("entries") if isinstance(payload.get("entries"), list) else []
    usable = [item for item in raw_entries if isinstance(item, dict) and isinstance(item.get("senses"), list)]
    entries = [item for item in usable if isinstance(item.get("language"), dict)
               and str(item["language"].get("code") or "").lower() == language]
    if not entries:
        entries = usable
    if not entries:
        return None
    entry_lang = entries[0].get("language") if isinstance(entries[0].get("language"), dict) else {}
    actual = str(entry_lang.get("code") or language).lower()
    info = dictionary_language_info(actual) if actual in DICTIONARY_LANGUAGE_NAMES else {
        "code": actual, "name": str(entry_lang.get("name") or actual), "native": str(entry_lang.get("name") or actual)
    }
    display = clean_live_text(str(payload.get("word") or word), 60) or word
    phonetic = ""
    audio = ""
    for entry in entries:
        for item in entry.get("pronunciations") or []:
            if not isinstance(item, dict):
                continue
            if not phonetic and str(item.get("type") or "").lower() == "ipa" and item.get("text"):
                phonetic = clean_live_text(str(item["text"]), 40)
            if not audio:
                audio = _pick_audio([item])
        if phonetic and audio:
            break
    meanings = []
    by_part = {}
    synonyms = []
    antonyms = []
    total = 0
    for entry in entries:
        for sense in entry.get("senses") or []:
            if not isinstance(sense, dict) or len(meanings) >= 6 or total >= 12:
                continue
            part = clean_live_text(str(entry.get("partOfSpeech") or ""), 30) or "word"
            if part in by_part:
                target = by_part[part]
            else:
                if len(meanings) >= 6:
                    continue
                target = {"part_of_speech": part, "definitions": [], "synonyms": [], "antonyms": []}
                by_part[part] = target
                meanings.append(target)
            if len(target["definitions"]) >= 4 or total >= 12:
                continue
            definition = clean_live_text(str(sense.get("definition") or ""), 400)
            if not definition:
                continue
            entry_def = {"definition": definition}
            examples = sense.get("examples")
            if isinstance(examples, list):
                example = next((clean_live_text(str(item), 240) for item in examples if str(item or "").strip()), "")
                if example:
                    entry_def["example"] = example
            target["definitions"].append(entry_def)
            total += 1
            part_words = _clean_word_list(sense.get("synonyms"))
            part_opposites = _clean_word_list(sense.get("antonyms"))
            for word_text in part_words:
                if len(target["synonyms"]) < 8 and word_text.lower() not in [w.lower() for w in target["synonyms"]]:
                    target["synonyms"].append(word_text)
            for word_text in part_opposites:
                if len(target["antonyms"]) < 8 and word_text.lower() not in [w.lower() for w in target["antonyms"]]:
                    target["antonyms"].append(word_text)
            for word_text in target["synonyms"]:
                if len(synonyms) < 12 and word_text.lower() not in [w.lower() for w in synonyms]:
                    synonyms.append(word_text)
            for word_text in target["antonyms"]:
                if len(antonyms) < 12 and word_text.lower() not in [w.lower() for w in antonyms]:
                    antonyms.append(word_text)
    meanings = [item for item in meanings if item["definitions"]]
    if not meanings:
        return None
    first = meanings[0]
    text = f"{display} ({first['part_of_speech']}): {first['definitions'][0]['definition']}"
    source = payload.get("source") if isinstance(payload.get("source"), dict) else {}
    url = str(source.get("url") or "")
    if not url.startswith("https://en.wiktionary.org/"):
        url = "https://en.wiktionary.org/wiki/" + urllib.parse.quote(display.lower().replace(" ", "_"))
    domain = urllib.parse.urlsplit(url).hostname or "en.wiktionary.org"
    return {
        "kind": "dictionary", "label": "Dictionary", "word": display, "phonetic": phonetic,
        "audio": audio, "language": info, "meanings": meanings,
        "synonyms": synonyms, "antonyms": antonyms, "text": text,
        "citations": [{"title": "Wiktionary: " + display, "url": url, "domain": domain}],
        "note": "Definitions from English Wiktionary, through Free Dictionary API (freedictionaryapi.com). Check the source for more senses.",
    }


def dictionary_live(query: str, lang: str = "auto") -> dict:
    word = dictionary_word(query)
    if not word:
        return {"docs": [], "answer": None, "called": False}
    if word in IDIOM_DEFINITIONS:
        return {"docs": [], "answer": build_idiom_answer(word), "called": True}
    requested = (lang or "auto").strip().lower()
    language = dictionary_language(word, requested)
    cache_key = "dictionary:" + language + ":" + word

    def lookup_multi(code: str):
        try:
            payload = json.loads(live_get(MULTI_DICTIONARY_URL + code + "/" + urllib.parse.quote(word, safe=""), "application/json"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise
        return build_freedictionary_answer(word, payload, code)

    def load():
        answer = gemini_dictionary_answer(word, language)
        if answer:
            return {"docs": [], "answer": answer, "called": True}
        if language == "en":
            try:
                payload = json.loads(live_get(DICTIONARY_URL + urllib.parse.quote(word, safe=""), "application/json"))
                answer = build_dictionary_answer(word, payload)
                if answer:
                    return {"docs": [], "answer": answer, "called": True}
            except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                pass
        answer = lookup_multi(language)
        if answer:
            return {"docs": [], "answer": answer, "called": True}
        if requested not in DICTIONARY_LANGUAGE_NAMES:
            try:
                payload = json.loads(live_get(MULTI_DICTIONARY_URL + "all/" + urllib.parse.quote(word, safe=""), "application/json"))
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return {"docs": [], "answer": None, "called": True}
                raise
            fallback_language = _pick_supported_language(payload)
            if fallback_language:
                answer = build_freedictionary_answer(word, payload, fallback_language)
                if answer:
                    return {"docs": [], "answer": answer, "called": True}
        return {"docs": [], "answer": None, "called": True}

    return live_cache(cache_key, load, ttl=DICTIONARY_CACHE_TTL)


def weather_live(query: str) -> dict:
    if not WEATHER_RE.search(query) or dictionary_word(query):
        return {"docs": [], "answer": None, "called": False}
    match = re.search(r"\b(?:in|for|at)\s+([A-Za-z0-9À-ÿ][\w .,'\-]{1,60}?)(?:\s+(?:today|now|tomorrow|this week|right now|tonight))?\s*[?]?$", query, re.I)
    if match:
        location = match.group(1).strip(" .,?")
    else:
        location = re.sub(r"\b(weather|forecast|temperature|today|now|tomorrow|right now|what is the|what's the|how hot is it|how cold is it|in|at|for)\b", " ", query, flags=re.I)
        location = re.sub(r"\s+", " ", location).strip(" ?.")
        if location and location == location.lower():
            return {"docs": [], "answer": None, "called": False}
    if not location or len(location) > 80:
        return {"docs": [], "answer": None, "called": False}

    def load():
        payload = json.loads(live_get("https://wttr.in/" + urllib.parse.quote(location) + "?format=j1", "application/json"))
        current = (payload.get("current_condition") or [{}])[0]
        area = (payload.get("nearest_area") or [{}])[0]
        area_name = ((area.get("areaName") or [{}])[0].get("value") or location)
        # wttr.in can return a neighbourhood of the requested city (for example Saint-Merri for Paris).
        # Show the place the user asked for so the answer is not confusing.
        place = location.strip().title() or area_name
        desc = (((current.get("weatherDesc") or [{}])[0].get("value")) or "current conditions")
        temp_c, feels_c = current.get("temp_C"), current.get("FeelsLikeC")
        temp_f, humidity, wind = current.get("temp_F"), current.get("humidity"), current.get("windspeedKmph")
        if temp_c is None:
            raise ValueError("Weather source returned no temperature.")
        text = f"Right now in {place}: {desc.lower()}, {temp_c}°C ({temp_f}°F). It feels like {feels_c}°C. Humidity is {humidity}% and wind is {wind} km/h."
        days = payload.get("weather") or []
        if days:
            today = days[0]
            text += f" Today's forecast range is {today.get('mintempC', '?')}°C to {today.get('maxtempC', '?')}°C."
        text += f" Observed at {current.get('observation_time', 'an unknown time')} local time."
        url = "https://wttr.in/" + urllib.parse.quote(location)
        doc = live_doc(url, f"Current weather in {place}", text, "", "wttr.in")
        answer = {"text": text, "citations": [{"title": f"wttr.in weather for {place}", "url": url, "domain": "wttr.in"}],
                  "kind": "weather", "label": "Live weather",
                  "note": "Current conditions from wttr.in. Forecasts are estimates; check your local weather service for warnings."}
        return {"docs": [doc] if doc else [], "answer": answer, "called": True}
    return live_cache("weather:" + location.lower(), load)


def movie_live(query: str) -> dict:
    """Movie details from TMDB using append_to_response for videos, images and credits."""
    text = (query or "").strip()
    match = re.match(r"^(?:movie|movies)\s+(.+)$", text, re.I)
    if not match:
        return {"docs": [], "answer": None, "called": False}
    title = match.group(1).strip(" ?.")
    if not title or len(title) > 120:
        return {"docs": [], "answer": None, "called": False}
    key = os.environ.get("TMDB_API_KEY", "").strip() or os.environ.get("TMDB_READ_ACCESS_TOKEN", "").strip()
    if not key:
        return {"docs": [], "answer": None, "called": False}

    def load():
        search_url = "https://api.themoviedb.org/3/search/movie?query=" + urllib.parse.quote(title) + "&api_key=" + urllib.parse.quote(key)
        search_payload = {}
        try:
            search_payload = json.loads(live_get(search_url, "application/json"))
        except Exception:
            search_payload = {}
        first = {}
        movie_id = None
        if isinstance(search_payload, dict):
            results = search_payload.get("results")
            if isinstance(results, list) and results and isinstance(results[0], dict):
                first = results[0]
                movie_id = first.get("id")
            elif search_payload.get("id") is not None:
                first = search_payload
                movie_id = search_payload.get("id")
        if movie_id is None:
            return {"docs": [], "answer": None, "called": True}
        detail_url = ("https://api.themoviedb.org/3/movie/" + str(movie_id)
                      + "?append_to_response=videos,images,credits&api_key=" + urllib.parse.quote(key))
        detail_payload = {}
        try:
            detail_payload = json.loads(live_get(detail_url, "application/json"))
        except Exception:
            detail_payload = {}
        movie = detail_payload if isinstance(detail_payload, dict) and detail_payload.get("title") else first
        if not (isinstance(movie, dict) and movie.get("title")):
            movie = first if isinstance(first, dict) else {}
        if not (isinstance(movie, dict) and movie.get("title")):
            return {"docs": [], "answer": None, "called": True}
        title_name = str(movie.get("title") or title).strip()
        overview = str(movie.get("overview") or "").strip()
        release_date = str(movie.get("release_date") or "").strip()
        rating = movie.get("vote_average")
        poster_path = movie.get("poster_path")
        poster_url = ("https://image.tmdb.org/t/p/w500" + poster_path) if poster_path else ""
        genres = movie.get("genres")
        genre_names = []
        if isinstance(genres, list):
            for g in genres:
                if isinstance(g, dict) and g.get("name"):
                    genre_names.append(str(g.get("name")))
        videos = []
        videos_obj = movie.get("videos")
        if isinstance(videos_obj, dict):
            videos = videos_obj.get("results") or []
        trailer = None
        for v in videos:
            if isinstance(v, dict) and v.get("site") == "YouTube" and v.get("type") == "Trailer":
                trailer = v
                break
        if trailer is None:
            for v in videos:
                if isinstance(v, dict) and v.get("site") == "YouTube":
                    trailer = v
                    break
        trailer_url = ("https://www.youtube.com/watch?v=" + trailer.get("key")) if (isinstance(trailer, dict) and trailer.get("key")) else ""
        credits = movie.get("credits") if isinstance(movie.get("credits"), dict) else {}
        cast = credits.get("cast") if isinstance(credits, dict) else []
        cast_names = []
        if isinstance(cast, list):
            for c in cast[:5]:
                if isinstance(c, dict) and c.get("name"):
                    cast_names.append(str(c.get("name")))
        tmdb_url = "https://www.themoviedb.org/movie/" + str(movie_id)
        parts = [title_name]
        if release_date:
            parts.append("(" + release_date[:4] + ")")
        if rating is not None:
            parts.append("Rating: " + str(rating) + "/10.")
        if genre_names:
            parts.append("Genres: " + ", ".join(genre_names) + ".")
        if overview:
            parts.append(overview)
        if cast_names:
            parts.append("Cast: " + ", ".join(cast_names) + ".")
        text = " ".join(parts).strip()
        doc = live_doc(tmdb_url, title_name, text, release_date, "TMDB")
        answer = {"text": text,
                  "citations": [{"title": title_name, "url": tmdb_url, "domain": "themoviedb.org"}],
                  "kind": "movie", "label": "Movie info",
                  "note": "Movie details from TMDB. Extra data appended in one request."}
        if trailer_url:
            answer["trailer"] = trailer_url
        if poster_url:
            answer["poster"] = poster_url
        return {"docs": [doc] if doc else [], "answer": answer, "called": True}
    return live_cache("movie:" + title.lower(), load)

# Aliases for compatibility.
tmdb_live = movie_live
movies_live = movie_live


def _reddit_access_token(client_id: str, client_secret: str) -> str:
    """Get a Reddit OAuth client-credentials token. Return '' on any failure."""
    if not client_id or not client_secret:
        return ""
    data = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode("utf-8")
    request = urllib.request.Request(
        "https://www.reddit.com/api/v1/access_token",
        data=data,
        headers={
            "User-Agent": LIVE_USER_AGENT,
            "Authorization": "Basic " + base64.b64encode((client_id + ":" + client_secret).encode("utf-8")).decode("ascii"),
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=LIVE_TIMEOUT) as response:
            payload = json.loads(response.read(LIVE_MAX_BYTES + 1).decode("utf-8", "replace"))
    except Exception:
        return ""
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("access_token") or "").strip()


def reddit_live(query: str, limit: int = 10) -> dict:
    """Live Reddit posts. Returns empty results without errors when credentials are missing."""
    client_id = os.environ.get("REDDIT_CLIENT_ID", "").strip()
    client_secret = os.environ.get("REDDIT_CLIENT_SECRET", "").strip()
    query = (query or "").strip()
    if not client_id or not client_secret or not query:
        return {"docs": [], "called": False}
    limit = max(1, min(int(limit), 25))
    token = _reddit_access_token(client_id, client_secret)
    if not token:
        return {"docs": [], "called": True}

    def load():
        url = ("https://oauth.reddit.com/search?q=" + urllib.parse.quote(query)
               + "&limit=" + str(limit) + "&sort=relevance&raw_json=1")
        payload = json.loads(live_get(url, "application/json", headers={"Authorization": "Bearer " + token}))
        children = ((payload.get("data") or {}) if isinstance(payload, dict) else {}).get("children") or []
        docs = []
        for child in children:
            data = child.get("data") if isinstance(child, dict) else None
            if not isinstance(data, dict):
                continue
            permalink = str(data.get("permalink") or "").strip()
            post_url = "https://www.reddit.com" + permalink if permalink else str(data.get("url") or "").strip()
            title = str(data.get("title") or "").strip()
            description = str(data.get("selftext") or title or "").strip()
            created = data.get("created_utc")
            published = ""
            if isinstance(created, (int, float)):
                try:
                    published = datetime.fromtimestamp(created, tz=timezone.utc).date().isoformat()
                except (OSError, ValueError, OverflowError):
                    published = ""
            doc = live_doc(post_url, title, description, published, "Reddit")
            if doc:
                doc["domain"] = "reddit.com"
                docs.append(doc)
        return {"docs": docs, "called": True}

    cache_key = "reddit:" + query.lower() + f":{limit}"
    return live_cache(cache_key, load)


MATH_CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}
MATH_PREC = {"+": 1, "-": 1, "*": 2, "/": 2, "//": 2, "%": 2, "^": 3}
MATH_OPS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//", ast.Mod: "%", ast.Pow: "^"}
MATH_FUNC_NAMES = ("sqrt|cbrt|sin|cos|tan|asin|acos|atan|sinh|cosh|tanh|ln|log|log10|log2|exp|abs|floor|ceil|"
                  "factorial|fact|round|pow|min|max")


def _cbrt(value):
    return math.copysign(abs(value) ** (1 / 3), value)


def _factorial(value):
    if value < 0 or int(value) != value or value > 170:
        raise ValueError("Factorial needs a whole number from 0 to 170.")
    return math.factorial(int(value))


def _log(*args):
    if len(args) == 1:
        return math.log10(args[0])
    return math.log(args[0], args[1])


def _round(value, digits=0):
    return round(value, int(digits))


def _pow(left, right):
    return _math_apply_bin("^", left, right)


MATH_FUNCS = {
    "sqrt": (math.sqrt, 1, 1), "cbrt": (_cbrt, 1, 1), "sin": (math.sin, 1, 1), "cos": (math.cos, 1, 1),
    "tan": (math.tan, 1, 1), "asin": (math.asin, 1, 1), "acos": (math.acos, 1, 1), "atan": (math.atan, 1, 1),
    "sinh": (math.sinh, 1, 1), "cosh": (math.cosh, 1, 1), "tanh": (math.tanh, 1, 1), "ln": (math.log, 1, 1),
    "log": (_log, 1, 2), "log10": (math.log10, 1, 1), "log2": (math.log2, 1, 1), "exp": (math.exp, 1, 1),
    "abs": (abs, 1, 1), "floor": (math.floor, 1, 1), "ceil": (math.ceil, 1, 1),
    "factorial": (_factorial, 1, 1), "fact": (_factorial, 1, 1), "round": (_round, 1, 2),
    "pow": (_pow, 2, 2), "min": (min, 2, 10), "max": (max, 2, 10),
}


def _math_apply_bin(op: str, left, right):
    if op == "+":
        return left + right
    if op == "-":
        return left - right
    if op == "*":
        return left * right
    if op == "/":
        return left / right
    if op == "//":
        return left // right
    if op == "%":
        return left % right
    if op == "^":
        if abs(right) > 1000:
            raise ValueError("Exponent is too large.")
        if left < 0 and float(right) != int(right):
            raise ValueError("This expression has no real value.")
        return left ** right
    raise ValueError("Unsupported operator.")


class MathNode:
    __slots__ = ("kind", "value", "op", "left", "right", "func", "args", "name")

    def __init__(self, kind, value=None, op="", left=None, right=None, func="", args=None, name=""):
        self.kind, self.value, self.op, self.left, self.right = kind, value, op, left, right
        self.func, self.args, self.name = func, args, name


def _math_from_ast(node):
    if isinstance(node, ast.Expression):
        return _math_from_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return MathNode("num", value=node.value)
    if isinstance(node, ast.Name) and node.id in MATH_CONSTANTS:
        return MathNode("name", name=node.id)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        operand = _math_from_ast(node.operand)
        return operand if isinstance(node.op, ast.UAdd) else MathNode("un", left=operand)
    if isinstance(node, ast.BinOp) and type(node.op) in MATH_OPS:
        return MathNode("bin", op=MATH_OPS[type(node.op)], left=_math_from_ast(node.left), right=_math_from_ast(node.right))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in MATH_FUNCS and not node.keywords:
        _, low, high = MATH_FUNCS[node.func.id]
        args = [_math_from_ast(arg) for arg in node.args]
        if low <= len(args) <= high:
            return MathNode("call", func=node.func.id, args=args)
    raise ValueError("Unsupported expression.")


def format_number(value) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("This expression has no real value.")
    if isinstance(value, int):
        return str(value)
    if not math.isfinite(value):
        raise ValueError("Result is not a finite number.")
    if abs(value) < 1e-12:
        return "0"
    if float(value).is_integer() and abs(value) < 1e15:
        return str(int(value))
    return f"{value:.12g}"


def render_math(node, parent_prec=0, parent_op="", is_right=False) -> str:
    if node.kind == "num":
        text, prec = format_number(node.value), 5
    elif node.kind == "name":
        text, prec = node.name, 5
    elif node.kind == "call":
        text, prec = f"{node.func}({', '.join(render_math(arg) for arg in node.args)})", 5
    elif node.kind == "un":
        inner = render_math(node.left, 4)
        if node.left.kind == "un":
            inner = f"({inner})"
        text, prec = f"-{inner}", 4
    else:
        prec = MATH_PREC[node.op]
        left = render_math(node.left, prec, node.op, False)
        right = render_math(node.right, prec, node.op, True)
        if node.op == "^" and node.left.kind == "un":
            left = f"({left})"
        text = f"{left} {node.op} {right}"
    if node.kind == "bin" and prec < parent_prec:
        return f"({text})"
    if node.kind == "bin" and prec == parent_prec:
        if is_right and parent_op in {"-", "/", "//"}:
            return f"({text})"
        if not is_right and parent_op == "^" and node.op == "^":
            return f"({text})"
    return text


class MathSolver:
    def __init__(self, root: MathNode):
        self.root = root
        self.steps: list[dict] = []

    def solve(self):
        self._eval(self.root)
        return self.root.value

    def _record(self, expression: str, value):
        if len(self.steps) < 80:
            self.steps.append({"op": f"{expression} = {format_number(value)}", "after": render_math(self.root)})

    @staticmethod
    def _to_number(node: MathNode, value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("This expression has no real value.")
        node.kind, node.value, node.op, node.left, node.right = "num", value, "", None, None
        node.func, node.args, node.name = "", None, ""

    def _eval(self, node: MathNode):
        if node.kind == "num":
            return
        if node.kind == "name":
            before, value = node.name, MATH_CONSTANTS[node.name]
            self._to_number(node, value)
            self._record(before, value)
            return
        if node.kind == "un":
            self._eval(node.left)
            self._to_number(node, -node.left.value)
            return
        if node.kind == "bin":
            self._eval(node.left)
            self._eval(node.right)
            before = render_math(node)
            value = _math_apply_bin(node.op, node.left.value, node.right.value)
            self._to_number(node, value)
            self._record(before, value)
            return
        if node.kind == "call":
            for arg in node.args:
                self._eval(arg)
            before = render_math(node)
            func = MATH_FUNCS[node.func][0]
            value = func(*(arg.value for arg in node.args))
            self._to_number(node, value)
            self._record(before, value)


def _calc_error(message: str, steps: list[dict], note: str = "Check the input and try again.") -> dict:
    return {"text": message, "steps": steps, "citations": [], "kind": "calculation", "label": "Step-by-step math solver", "note": note}


def _strip_math_prefix(query: str) -> str:
    raw = (query or "").strip()
    for _ in range(2):
        raw = re.sub(r"^(?:please\s+|can you\s+|how (?:do|would|can) (?:i|you|we)\s+)?(?:solve|calculate|compute|evaluate|simplify)\b[\s:]*", "", raw, flags=re.I)
    raw = ANSWER_PREFIXES.sub("", raw, count=1).strip()
    raw = re.sub(r"^for\s+[a-z]\s*[:,]?\s*", "", raw, flags=re.I).strip()
    return raw


def _looks_like_math(raw: str) -> bool:
    text = raw.strip().lower()
    if not text or len(text) > 200:
        return False
    words = re.findall(r"[a-z]+", text)
    for word in words:
        if word in MATH_FUNCS or word in MATH_CONSTANTS or word in {"of", "percent"} or len(word) == 1:
            continue
        if re.search(r"\b" + re.escape(word) + r"\s*\(", text):
            return True  # Likely a misspelled function such as sqr(16).
        return False
    has_digit = bool(re.search(r"\d", text))
    has_math_symbol = bool(re.search(r"[=+\-*/^%()!−×÷]", text))
    has_math_word = any(word in MATH_FUNCS or word in MATH_CONSTANTS for word in words)
    has_implicit_variable = bool(re.search(r"\d\s*[a-z](?![a-z])", text))
    if has_digit and (has_math_symbol or has_math_word or has_implicit_variable):
        return True
    return "=" in text and bool(words)  # For example, x = x or a = b.


def _math_error_message(raw: str) -> str:
    for name in re.findall(r"\b([a-z_][a-z0-9_]*)\s*\(", raw.lower()):
        if name not in MATH_FUNCS and len(name) > 1:
            return f"Unknown function '{name}'. Try sqrt, sin, log, or another supported function."
    if raw.count("(") > raw.count(")"):
        return "Check the parentheses. A closing parenthesis is missing."
    if raw.count(")") > raw.count("("):
        return "Check the parentheses. There is an extra closing parenthesis."
    stripped = raw.strip()
    if re.search(r"[+\-*/^%]\s*$", stripped):
        return "The expression ends with an operator. Add a number after it."
    if re.search(r"[+\-*/^%]\s*[*/^%]", stripped):
        return "Check the operators. Two operators cannot follow each other like that."
    return "This math expression has a syntax error. Check the operators, parentheses, and numbers."


def _prepare_math_text(raw: str, allow_variables: bool = False) -> str:
    text = raw.replace("−", "-").replace("×", "*").replace("÷", "/").replace("^", "**")
    text = re.sub(r"(\d+(?:\.\d+)?)!", r"factorial(\1)", text)
    text = re.sub(r"(\d|\))\s*\(", r"\1*(", text)
    text = re.sub(r"\)\s*(\d)", r")*\1", text)
    text = re.sub(r"(\d)\s*(" + MATH_FUNC_NAMES + r"|pi|tau)\b", r"\1*\2", text)
    text = re.sub(r"\)\s*(" + MATH_FUNC_NAMES + r"|pi|tau)\b", r")*\1", text)
    text = re.sub(r"\b(pi|tau)\s*\(", r"\1*(", text)
    if allow_variables:
        text = re.sub(r"(\d)\s*([a-z])\b", r"\1*\2", text)
        text = re.sub(r"\)\s*([a-z])\b", r")*\1", text)
        text = re.sub(r"(?<![a-z])([a-z])\s*\(", r"\1*(", text)
    return text


def _format_fraction(value: Fraction) -> str:
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


def _format_poly(poly: list[Fraction], variable: str) -> str:
    terms = []
    for degree in range(len(poly) - 1, -1, -1):
        coeff = poly[degree]
        if coeff == 0:
            continue
        sign = "-" if coeff < 0 else "+"
        amount = abs(coeff)
        value = _format_fraction(amount)
        if degree == 0:
            body = value
        else:
            coeff_text = "" if amount == 1 else (f"({value})" if amount.denominator != 1 else value)
            body = coeff_text + (variable if degree == 1 else f"{variable}^2")
        terms.append((sign, body))
    if not terms:
        return "0"
    result = ("-" if terms[0][0] == "-" else "") + terms[0][1]
    for sign, body in terms[1:]:
        result += f" {sign} {body}"
    return result


def _trim_poly(poly: list[Fraction]) -> list[Fraction]:
    result = list(poly)
    while len(result) > 1 and result[-1] == 0:
        result.pop()
    return result


def _poly_add(left: list[Fraction], right: list[Fraction]) -> list[Fraction]:
    size = max(len(left), len(right))
    zero = Fraction(0)
    return _trim_poly([(left[i] if i < len(left) else zero) + (right[i] if i < len(right) else zero) for i in range(size)])


def _poly_sub(left: list[Fraction], right: list[Fraction]) -> list[Fraction]:
    return _poly_add(left, [-item for item in right])


def _poly_mul(left: list[Fraction], right: list[Fraction]) -> list[Fraction]:
    result = [Fraction(0)] * (len(left) + len(right) - 1)
    for i, first in enumerate(left):
        for j, second in enumerate(right):
            result[i + j] += first * second
    result = _trim_poly(result)
    if len(result) > 3:
        raise ValueError("Only linear and quadratic equations are supported.")
    return result


def _poly_from_ast(node, variables: set[str]) -> list[Fraction]:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return [Fraction(node.value) if isinstance(node.value, int) else Fraction(str(node.value))]
    if isinstance(node, ast.Name):
        if node.id in MATH_CONSTANTS:
            return [Fraction(str(MATH_CONSTANTS[node.id]))]
        if len(node.id) == 1:
            variables.add(node.id)
            return [Fraction(0), Fraction(1)]
        raise ValueError(f"Unknown name '{node.id}'.")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        operand = _poly_from_ast(node.operand, variables)
        return operand if isinstance(node.op, ast.UAdd) else [-item for item in operand]
    if isinstance(node, ast.BinOp):
        left = _poly_from_ast(node.left, variables)
        right = _poly_from_ast(node.right, variables)
        if isinstance(node.op, ast.Add):
            return _poly_add(left, right)
        if isinstance(node.op, ast.Sub):
            return _poly_sub(left, right)
        if isinstance(node.op, ast.Mult):
            return _poly_mul(left, right)
        if isinstance(node.op, ast.Div):
            if len(right) != 1:
                raise ValueError("The variable cannot be in a denominator.")
            if right[0] == 0:
                raise ZeroDivisionError
            return [item / right[0] for item in left]
        if isinstance(node.op, ast.Pow):
            if len(right) != 1 or right[0].denominator != 1 or right[0] < 0:
                raise ValueError("Only whole-number powers 0, 1, and 2 are supported in equations.")
            exponent = int(right[0])
            if exponent > 2:
                raise ValueError("Only linear and quadratic equations are supported.")
            if exponent == 0:
                return [Fraction(1)]
            if exponent == 1:
                return left
            return _poly_mul(left, left)
        raise ValueError("Only +, -, *, /, and powers up to 2 are supported in equations.")
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in MATH_FUNCS and not node.keywords:
        _, low, high = MATH_FUNCS[node.func.id]
        values = []
        for arg in node.args:
            poly = _poly_from_ast(arg, variables)
            if len(poly) != 1:
                raise ValueError("Functions of the variable are not supported in equations.")
            values.append(float(poly[0]))
        if not low <= len(values) <= high:
            raise ValueError(f"{node.func.id} gets the wrong number of values.")
        result = MATH_FUNCS[node.func.id][0](*values)
        if isinstance(result, bool) or not isinstance(result, (int, float)) or not math.isfinite(result):
            raise ValueError("This expression has no real value.")
        return [Fraction(result) if isinstance(result, int) else Fraction(str(result))]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        raise ValueError(f"Unknown function '{node.func.id}'. Try sqrt, sin, log, or another supported function.")
    raise ValueError("This math expression has a syntax error. Check the operators, parentheses, and numbers.")


def _sqrt_fraction(value: Fraction):
    if value < 0:
        return None
    top, bottom = math.isqrt(value.numerator), math.isqrt(value.denominator)
    if top * top == value.numerator and bottom * bottom == value.denominator:
        return Fraction(top, bottom)
    return None


def _imaginary_text(value: Fraction) -> str:
    if value == 1:
        return "i"
    return f"{_format_fraction(value)}i"


def _solve_equation(prepared: str, original: str) -> dict:
    if prepared.count("=") != 1:
        return _calc_error("Use exactly one equals sign in an equation.", [])
    left_text, right_text = prepared.split("=")
    if not left_text.strip() or not right_text.strip():
        return _calc_error("Both sides of the equation need a value.", [])
    variables: set[str] = set()
    try:
        left_poly = _poly_from_ast(ast.parse(left_text.strip(), mode="eval").body, variables)
        right_poly = _poly_from_ast(ast.parse(right_text.strip(), mode="eval").body, variables)
    except SyntaxError:
        return _calc_error(_math_error_message(original), [])
    except ZeroDivisionError:
        return _calc_error("Division by zero is undefined.", [])
    except (ValueError, OverflowError) as exc:
        return _calc_error(str(exc) or "This equation cannot be solved.", [])
    if len(variables) > 1:
        return _calc_error("Use only one variable in an equation. Found: " + ", ".join(sorted(variables)) + ".", [])
    variable = next(iter(variables), "x")
    poly = _poly_sub(left_poly, right_poly)
    if len(poly) > 3:
        return _calc_error("Only linear and quadratic equations are supported.", [])
    steps = [{"op": "Move all terms to the left and simplify", "after": f"{_format_poly(poly, variable)} = 0"}]
    degree = len(poly) - 1
    if degree == 0:
        if poly[0] == 0:
            return {"text": "The equation is true for every real number.", "steps": steps, "citations": [], "kind": "calculation",
                    "label": "Step-by-step equation solver", "note": "Every value of the variable makes both sides equal."}
        return {"text": "The equation has no solution.", "steps": steps, "citations": [], "kind": "calculation",
                "label": "Step-by-step equation solver", "note": "The two sides cannot be equal for any value of the variable."}
    if degree == 1:
        coeff, constant = poly[1], poly[0]
        if constant != 0:
            if constant < 0:
                move = f"Add {_format_fraction(-constant)} to both sides"
            else:
                move = f"Subtract {_format_fraction(constant)} from both sides"
            steps.append({"op": move, "after": f"{_format_poly([Fraction(0), coeff], variable)} = {_format_fraction(-constant)}"})
        root = -constant / coeff
        if coeff != 1:
            steps.append({"op": f"Divide both sides by {_format_fraction(coeff)}", "after": f"{variable} = {_format_fraction(root)}"})
        return {"text": f"The solution is {variable} = {_format_fraction(root)}.", "steps": steps, "citations": [], "kind": "calculation",
                "label": "Step-by-step equation solver", "note": "Check the solution by putting it back into the original equation."}

    a, b, c = poly[2], poly[1], poly[0]
    steps.append({"op": "Identify the coefficients", "after": f"a = {_format_fraction(a)}, b = {_format_fraction(b)}, c = {_format_fraction(c)}"})
    b_squared = b * b
    four_ac = 4 * a * c
    discriminant = b_squared - four_ac
    b_term = f"({_format_fraction(b)})^2" if b < 0 else f"{_format_fraction(b)}^2"
    discriminant_op = f"D = b^2 - 4ac = {b_term} - 4({_format_fraction(a)})({_format_fraction(c)}) = {_format_fraction(b_squared)} - ({_format_fraction(four_ac)}) = {_format_fraction(discriminant)}"
    if discriminant > 0:
        disc_after = f"D = {_format_fraction(discriminant)} > 0, so there are two real solutions"
    elif discriminant == 0:
        disc_after = "D = 0, so there is one repeated real solution"
    else:
        disc_after = f"D = {_format_fraction(discriminant)} < 0, so there are no real solutions"
    steps.append({"op": discriminant_op, "after": disc_after})
    neg_b, denominator = -b, 2 * a
    formula_op = f"{variable} = (-b ± sqrt(D)) / (2a) = ({_format_fraction(neg_b)} ± sqrt({_format_fraction(discriminant)})) / {_format_fraction(denominator)}"
    if discriminant < 0:
        abs_disc = -discriminant
        sqrt_disc = _sqrt_fraction(abs_disc)
        real = neg_b / denominator
        if sqrt_disc is not None:
            imag = sqrt_disc / (2 * abs(a))
            imag_text = _imaginary_text(imag)
        else:
            imag = math.sqrt(float(abs_disc)) / (2 * abs(float(a)))
            imag_text = "i" if abs(imag - 1) < 1e-12 else f"{format_number(imag)}i"
        real_text = _format_fraction(real)
        first = f"{imag_text}" if real == 0 else f"{real_text} + {imag_text}"
        second = f"-{imag_text}" if real == 0 else f"{real_text} - {imag_text}"
        steps.append({"op": formula_op, "after": f"D < 0, so sqrt({_format_fraction(discriminant)}) = {imag_text} and the roots use i"})
        steps.append({"op": "Write the two complex solutions", "after": f"{variable} = {first} and {variable} = {second}"})
        return {"text": f"The equation has two complex solutions: {variable} = {first} and {variable} = {second}.", "steps": steps,
                "citations": [], "kind": "calculation", "label": "Step-by-step equation solver",
                "note": "D is negative, so the graph does not cross the real axis. The solutions use i = sqrt(-1)."}
    sqrt_disc = _sqrt_fraction(discriminant)
    if discriminant == 0:
        root = neg_b / denominator
        steps.append({"op": formula_op, "after": f"{variable} = {_format_fraction(neg_b)} / {_format_fraction(denominator)}"})
        steps.append({"op": "Simplify the fraction", "after": f"{variable} = {_format_fraction(root)}"})
        return {"text": f"The equation has one repeated real solution: {variable} = {_format_fraction(root)}.", "steps": steps,
                "citations": [], "kind": "calculation", "label": "Step-by-step equation solver",
                "note": "The discriminant is zero, so the two roots are the same."}
    if sqrt_disc is not None:
        roots = [(neg_b + sqrt_disc) / denominator, (neg_b - sqrt_disc) / denominator]
        steps.append({"op": formula_op, "after": f"{variable} = ({_format_fraction(neg_b)} ± {_format_fraction(sqrt_disc)}) / {_format_fraction(denominator)}"})
        ordered = sorted(roots, key=float)
        signs = ["+" if root == roots[0] else "-" for root in ordered]
        for index, (root, sign) in enumerate(zip(ordered, signs), 1):
            steps.append({"op": f"Solution {index}: ({_format_fraction(neg_b)} {sign} {_format_fraction(sqrt_disc)}) / {_format_fraction(denominator)}",
                          "after": f"{variable} = {_format_fraction(root)}"})
        answer = f"The solutions are {variable} = {_format_fraction(ordered[0])} and {variable} = {_format_fraction(ordered[1])}."
        return {"text": answer, "steps": steps, "citations": [], "kind": "calculation", "label": "Step-by-step equation solver",
                "note": "The discriminant is a perfect square, so both solutions are exact fractions."}
    root_value = math.sqrt(float(discriminant))
    roots = [(-float(b) + root_value) / (2 * float(a)), (-float(b) - root_value) / (2 * float(a))]
    ordered = sorted(roots)
    steps.append({"op": formula_op, "after": f"{variable} = ({_format_fraction(neg_b)} ± {format_number(root_value)}) / {_format_fraction(denominator)}  (sqrt is approximate)"})
    steps.append({"op": "Solution 1", "after": f"{variable} ≈ {format_number(ordered[0])}"})
    steps.append({"op": "Solution 2", "after": f"{variable} ≈ {format_number(ordered[1])}"})
    return {"text": f"The solutions are approximately {variable} = {format_number(ordered[0])} and {variable} = {format_number(ordered[1])}.",
            "steps": steps, "citations": [], "kind": "calculation", "label": "Step-by-step equation solver",
            "note": "The discriminant is not a perfect square, so the decimal answers are rounded."}


def calculator_live(query: str) -> dict | None:
    raw = _strip_math_prefix(query).rstrip("?").strip()
    if not raw or len(raw) > 200:
        return None
    if not _looks_like_math(raw):
        return None
    original = raw.lower()
    if "=" in raw:
        prepared = _prepare_math_text(original, allow_variables=True)
        return _solve_equation(prepared, original)
    text = raw.rstrip("= ").strip() if raw.count("=") == 1 and raw.endswith("=") else raw
    single_variables = [word for word in re.findall(r"[a-z]+", text.lower()) if len(word) == 1 and word not in MATH_CONSTANTS]
    if single_variables:
        return _calc_error("This has a variable. Add an equals sign and a value to make an equation, such as x + 2 = 5.", [],
                           "For example: 2x + 3 = 7, or x^2 - 5x + 6 = 0.")
    prepared = _prepare_math_text(text.lower(), allow_variables=False)
    of_match = re.fullmatch(r"([0-9.]+)\s*(?:%|percent)\s+of\s+([0-9.]+)", prepared)
    if of_match:
        prepared = f"{of_match.group(1)}/100*{of_match.group(2)}"
    else:
        prepared = re.sub(r"(\d+(?:\.\d+)?)\s*%(?!\s*\d)", r"(\1/100)", prepared)
    if re.search(r"\b(and|the|of|world|cup|what|who|weather)\b", prepared):
        return None
    try:
        tree = ast.parse(prepared, mode="eval")
        root = _math_from_ast(tree.body)
    except SyntaxError:
        return _calc_error(_math_error_message(original), [])
    except ValueError:
        return _calc_error(_math_error_message(original), [])
    solver = MathSolver(root)
    try:
        value = solver.solve()
        if abs(value) >= 1e100:
            return _calc_error("The result is too large to show.", solver.steps)
        shown = format_number(value)
    except ZeroDivisionError:
        return _calc_error("Division by zero is undefined.", solver.steps)
    except (ValueError, OverflowError) as exc:
        message = str(exc)
        if "math domain error" in message:
            message = "This expression has no real value."
        elif not message or len(message) > 90:
            message = "This expression cannot be evaluated."
        return _calc_error(message, solver.steps)
    return {"text": f"The result is {shown}.", "steps": solver.steps, "citations": [], "kind": "calculation",
            "label": "Step-by-step math solver", "note": "Solved on this server in order of operations."}


UNIT_FACTORS = {
    # length in meters
    "mm": 0.001, "millimeter": 0.001, "millimeters": 0.001,
    "cm": 0.01, "centimeter": 0.01, "centimeters": 0.01,
    "m": 1.0, "meter": 1.0, "meters": 1.0, "metre": 1.0, "metres": 1.0,
    "km": 1000.0, "kilometer": 1000.0, "kilometers": 1000.0, "kilometre": 1000.0, "kilometres": 1000.0,
    "in": 0.0254, "inch": 0.0254, "inches": 0.0254,
    "ft": 0.3048, "foot": 0.3048, "feet": 0.3048,
    "yd": 0.9144, "yard": 0.9144, "yards": 0.9144,
    "mi": 1609.344, "mile": 1609.344, "miles": 1609.344,
    "nm": 1852.0, "nautical mile": 1852.0, "nautical miles": 1852.0,
    # weight in grams
    "mg": 0.001, "milligram": 0.001, "milligrams": 0.001,
    "g": 1.0, "gram": 1.0, "grams": 1.0,
    "kg": 1000.0, "kilogram": 1000.0, "kilograms": 1000.0,
    "oz": 28.349523125, "ounce": 28.349523125, "ounces": 28.349523125,
    "lb": 453.59237, "pound": 453.59237, "pounds": 453.59237,
    "ton": 1000000.0, "tons": 1000000.0, "tonne": 1000000.0, "tonnes": 1000000.0,
    "st": 6350.29318, "stone": 6350.29318, "stones": 6350.29318,
    # volume in liters
    "ml": 0.001, "milliliter": 0.001, "milliliters": 0.001, "millilitre": 0.001, "millilitres": 0.001,
    "l": 1.0, "liter": 1.0, "liters": 1.0, "litre": 1.0, "litres": 1.0,
    "gal": 3.785411784, "gallon": 3.785411784, "gallons": 3.785411784,
    "qt": 0.946352946, "quart": 0.946352946, "quarts": 0.946352946,
    "pt": 0.473176473, "pint": 0.473176473, "pints": 0.473176473,
    "cup": 0.2365882365, "cups": 0.2365882365,
    "floz": 0.0295735295625, "fl oz": 0.0295735295625,
    "tbsp": 0.01478676478125, "tablespoon": 0.01478676478125, "tablespoons": 0.01478676478125,
    "tsp": 0.00492892159375, "teaspoon": 0.00492892159375, "teaspoons": 0.00492892159375,
    # area in square meters
    "m2": 1.0, "sqm": 1.0, "square meter": 1.0, "square meters": 1.0, "square metre": 1.0, "square metres": 1.0,
    "km2": 1e6, "sqkm": 1e6, "square km": 1e6, "square kilometer": 1e6, "square kilometers": 1e6,
    "ft2": 0.09290304, "sqft": 0.09290304, "square foot": 0.09290304, "square feet": 0.09290304,
    "in2": 0.00064516, "sqin": 0.00064516, "square inch": 0.00064516, "square inches": 0.00064516,
    "acre": 4046.8564224, "acres": 4046.8564224,
    "hectare": 10000.0, "hectares": 10000.0, "ha": 10000.0,
    # speed in meters per second
    "m/s": 1.0, "mps": 1.0, "meter per second": 1.0, "meters per second": 1.0,
    "km/h": 1000.0 / 3600.0, "kmh": 1000.0 / 3600.0, "kph": 1000.0 / 3600.0,
    "mph": 0.44704, "mile per hour": 0.44704, "miles per hour": 0.44704,
    "knot": 0.514444, "knots": 0.514444,
    "ft/s": 0.3048, "fps": 0.3048,
    # data in bytes
    "b": 1.0, "byte": 1.0, "bytes": 1.0,
    "kb": 1000.0, "kilobyte": 1000.0, "kilobytes": 1000.0,
    "mb": 1000.0 ** 2, "megabyte": 1000.0 ** 2, "megabytes": 1000.0 ** 2,
    "gb": 1000.0 ** 3, "gigabyte": 1000.0 ** 3, "gigabytes": 1000.0 ** 3,
    "tb": 1000.0 ** 4, "terabyte": 1000.0 ** 4, "terabytes": 1000.0 ** 4,
    "kib": 1024.0, "kibibyte": 1024.0, "kibibytes": 1024.0,
    "mib": 1024.0 ** 2, "mebibyte": 1024.0 ** 2, "mebibytes": 1024.0 ** 2,
    "gib": 1024.0 ** 3, "gibibyte": 1024.0 ** 3, "gibibytes": 1024.0 ** 3,
    "tib": 1024.0 ** 4, "tebibyte": 1024.0 ** 4, "tebibytes": 1024.0 ** 4,
    # energy in joules
    "j": 1.0, "joule": 1.0, "joules": 1.0,
    "kj": 1000.0, "kilojoule": 1000.0, "kilojoules": 1000.0,
    "cal": 4.184, "calorie": 4.184, "calories": 4.184,
    "kcal": 4184.0, "kilocalorie": 4184.0, "kilocalories": 4184.0,
    "wh": 3600.0, "watt hour": 3600.0, "watt hours": 3600.0,
    "kwh": 3.6e6, "kilowatt hour": 3.6e6, "kilowatt hours": 3.6e6,
    "btu": 1055.05585262,
    # pressure in pascals
    "pa": 1.0, "pascal": 1.0, "pascals": 1.0,
    "kpa": 1000.0, "kilopascal": 1000.0, "kilopascals": 1000.0,
    "bar": 100000.0, "bars": 100000.0,
    "atm": 101325.0, "atmosphere": 101325.0, "atmospheres": 101325.0,
    "psi": 6894.757293168,
    "mmhg": 133.322387415, "torr": 133.322387415,
    # time in seconds
    "s": 1.0, "sec": 1.0, "second": 1.0, "seconds": 1.0,
    "min": 60.0, "minute": 60.0, "minutes": 60.0,
    "h": 3600.0, "hr": 3600.0, "hour": 3600.0, "hours": 3600.0,
    "day": 86400.0, "days": 86400.0,
    "week": 604800.0, "weeks": 604800.0,
    "month": 2.6298e6, "months": 2.6298e6,
    "year": 3.15576e7, "years": 3.15576e7,
}
UNIT_GROUPS = {
    "length": {"mm", "cm", "m", "km", "in", "ft", "yd", "mi", "nm", "millimeter", "millimeters", "centimeter", "centimeters", "meter", "meters", "metre", "metres", "kilometer", "kilometers", "kilometre", "kilometres", "inch", "inches", "foot", "feet", "yard", "yards", "mile", "miles", "nautical mile", "nautical miles"},
    "weight": {"mg", "g", "kg", "oz", "lb", "ton", "tons", "tonne", "tonnes", "st", "stone", "stones", "milligram", "milligrams", "gram", "grams", "kilogram", "kilograms", "ounce", "ounces", "pound", "pounds"},
    "volume": {"ml", "l", "gal", "qt", "pt", "cup", "cups", "floz", "fl oz", "tbsp", "tablespoon", "tablespoons", "tsp", "teaspoon", "teaspoons", "milliliter", "milliliters", "millilitre", "millilitres", "liter", "liters", "litre", "litres", "gallon", "gallons", "quart", "quarts", "pint", "pints"},
    "area": {"m2", "sqm", "square meter", "square meters", "square metre", "square metres", "km2", "sqkm", "square km", "square kilometer", "square kilometers", "ft2", "sqft", "square foot", "square feet", "in2", "sqin", "square inch", "square inches", "acre", "acres", "hectare", "hectares", "ha"},
    "speed": {"m/s", "mps", "meter per second", "meters per second", "km/h", "kmh", "kph", "mph", "mile per hour", "miles per hour", "knot", "knots", "ft/s", "fps"},
    "data": {"b", "kb", "mb", "gb", "tb", "byte", "bytes", "kilobyte", "kilobytes", "megabyte", "megabytes", "gigabyte", "gigabytes", "terabyte", "terabytes", "kib", "kibibyte", "kibibytes", "mib", "mebibyte", "mebibytes", "gib", "gibibyte", "gibibytes", "tib", "tebibyte", "tebibytes"},
    "energy": {"j", "joule", "joules", "kj", "kilojoule", "kilojoules", "cal", "calorie", "calories", "kcal", "kilocalorie", "kilocalories", "wh", "watt hour", "watt hours", "kwh", "kilowatt hour", "kilowatt hours", "btu"},
    "pressure": {"pa", "pascal", "pascals", "kpa", "kilopascal", "kilopascals", "bar", "bars", "atm", "atmosphere", "atmospheres", "psi", "mmhg", "torr"},
    "time": {"s", "sec", "second", "seconds", "min", "minute", "minutes", "h", "hr", "hour", "hours", "day", "days", "week", "weeks", "month", "months", "year", "years"},
}

def _unit_group(unit: str) -> str:
    u = unit.strip().lower()
    for group, members in UNIT_GROUPS.items():
        if u in members:
            return group
    return ""

def unit_convert_live(query: str) -> dict | None:
    text = (query or "").strip().rstrip("?").strip()
    if not text:
        return None
    match = re.search(r"(-?\d+(?:\.\d+)?)\s*([a-zA-Z ]+?)\s+(?:to|in|into)\s+([a-zA-Z ]+)$", text, re.I)
    if not match:
        match = re.search(r"convert\s+(-?\d+(?:\.\d+)?)\s*([a-zA-Z ]+?)\s+(?:to|in|into)\s+([a-zA-Z ]+)$", text, re.I)
    if not match:
        return None
    number = float(match.group(1))
    src = match.group(2).strip().lower().replace("  ", " ")
    dst = match.group(3).strip().lower().replace("  ", " ")
    # temperature special case
    if src in {"c", "celsius", "°c", "f", "fahrenheit", "°f", "k", "kelvin"} or dst in {"c", "celsius", "°c", "f", "fahrenheit", "°f", "k", "kelvin"}:
        def to_c(v, u):
            u = u.strip().lower()
            if u in {"c", "celsius", "°c"}:
                return v
            if u in {"f", "fahrenheit", "°f"}:
                return (v - 32) * 5 / 9
            if u in {"k", "kelvin"}:
                return v - 273.15
            return None
        def from_c(v, u):
            u = u.strip().lower()
            if u in {"c", "celsius", "°c"}:
                return v
            if u in {"f", "fahrenheit", "°f"}:
                return v * 9 / 5 + 32
            if u in {"k", "kelvin"}:
                return v + 273.15
            return None
        c = to_c(number, src)
        if c is None:
            return None
        result = from_c(c, dst)
        if result is None:
            return None
        text_out = f"{number} {src} = {format_number(result)} {dst}."
        return {"text": text_out, "citations": [], "kind": "conversion", "label": "Unit conversion", "note": "Converted on this server."}
    if src not in UNIT_FACTORS or dst not in UNIT_FACTORS:
        return None
    if _unit_group(src) != _unit_group(dst) or not _unit_group(src):
        return None
    result = number * UNIT_FACTORS[src] / UNIT_FACTORS[dst]
    text_out = f"{number} {src} = {format_number(result)} {dst}."
    return {"text": text_out, "citations": [], "kind": "conversion", "label": "Unit conversion", "note": "Converted on this server."}

CITY_TIMEZONES = {
    "london": "Europe/London", "paris": "Europe/Paris", "berlin": "Europe/Berlin",
    "tokyo": "Asia/Tokyo", "new york": "America/New_York", "los angeles": "America/Los_Angeles",
    "chicago": "America/Chicago", "dubai": "Asia/Dubai", "singapore": "Asia/Singapore",
    "sydney": "Australia/Sydney", "mumbai": "Asia/Kolkata", "delhi": "Asia/Kolkata",
    "dhaka": "Asia/Dhaka", "kolkata": "Asia/Kolkata", "beijing": "Asia/Shanghai",
    "shanghai": "Asia/Shanghai", "hong kong": "Asia/Hong_Kong", "seoul": "Asia/Seoul",
    "moscow": "Europe/Moscow", "toronto": "America/Toronto", "vancouver": "America/Vancouver",
    "sao paulo": "America/Sao_Paulo", "cairo": "Africa/Cairo", "johannesburg": "Africa/Johannesburg",
}

TZ_OFFSETS = {
    "Europe/London": 60, "Europe/Paris": 120, "Europe/Berlin": 120, "Europe/Moscow": 180,
    "Asia/Tokyo": 540, "Asia/Dubai": 240, "Asia/Singapore": 480, "Asia/Kolkata": 330,
    "Asia/Dhaka": 360, "Asia/Shanghai": 480, "Asia/Hong_Kong": 480, "Asia/Seoul": 540,
    "America/New_York": -240, "America/Los_Angeles": -420, "America/Chicago": -300,
    "America/Toronto": -240, "America/Vancouver": -420, "America/Sao_Paulo": -180,
    "Australia/Sydney": 600, "Africa/Cairo": 120, "Africa/Johannesburg": 120,
    "EST": -300, "EDT": -240, "CST": -360, "CDT": -300, "PST": -480, "PDT": -420,
    "MST": -420, "MDT": -360, "BST": 60, "CET": 60, "CEST": 120, "IST": 330,
    "JST": 540, "GST": 240, "AEST": 600, "AEDT": 660,
}

def _tz_offset(name: str):
    key = (name or "").strip().lower()
    if key in CITY_TIMEZONES:
        name = CITY_TIMEZONES[key]
    # try city map case-insensitive
    for city, tz in CITY_TIMEZONES.items():
        if city == key:
            name = tz
            break
    if name in TZ_OFFSETS:
        return TZ_OFFSETS[name]
    # abbreviation case-insensitive
    up = (name or "").strip().upper()
    if up in TZ_OFFSETS:
        return TZ_OFFSETS[up]
    # IANA not available without tzdata; try zoneinfo
    try:
        from zoneinfo import ZoneInfo
        from datetime import date, datetime, timedelta, timezone
        now = datetime.now(ZoneInfo(name))
        return int(now.utcoffset().total_seconds() // 60)
    except Exception:
        return None

def _format_offset(minutes: int) -> str:
    sign = "+" if minutes >= 0 else "-"
    h, m = divmod(abs(minutes), 60)
    return f"UTC{sign}{h}" + (f":{m:02d}" if m else "")

def _time_for_offset(minutes: int, now_utc=None):
    from datetime import datetime, timedelta, timezone
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)
    return now_utc + timedelta(minutes=minutes)

def timezone_live(query: str) -> dict | None:
    text = (query or "").strip().rstrip("?").strip()
    lower = text.lower()
    # X vs Y time
    m = re.search(r"^(.+?)\s+(?:vs|versus)\s+(.+?)(?:\s+time)?$", lower)
    if m and "time" in lower:
        a, b = m.group(1).strip(), m.group(2).strip()
        off_a = _tz_offset(a)
        off_b = _tz_offset(b)
        if off_a is not None and off_b is not None:
            from datetime import date, datetime, timedelta, timezone
            now = datetime.now(timezone.utc)
            ta = _time_for_offset(off_a, now)
            tb = _time_for_offset(off_b, now)
            diff = off_a - off_b
            return {"text": f"{a.title()}: {ta.strftime('%I:%M %p')} ({_format_offset(off_a)}). {b.title()}: {tb.strftime('%I:%M %p')} ({_format_offset(off_b)}). Difference: {abs(diff)} minutes.",
                    "citations": [], "kind": "time", "label": "Time zone", "note": "Times from this server's clock."}
    # convert a clock time from one zone to another: 3pm EST to BST
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s+([A-Za-z]{2,4})\s+(?:to|in|into)\s+([A-Za-z]{2,4})", lower)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        ampm = m.group(3)
        if ampm == "pm" and hour < 12:
            hour += 12
        if ampm == "am" and hour == 12:
            hour = 0
        src_off = _tz_offset(m.group(4))
        dst_off = _tz_offset(m.group(5))
        if src_off is not None and dst_off is not None:
            from datetime import datetime, timedelta, timezone
            base = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            # construct source local as UTC offset
            src_dt = base + timedelta(hours=hour, minutes=minute) - timedelta(minutes=src_off)
            dst_dt = src_dt + timedelta(minutes=dst_off)
            return {"text": f"{m.group(1)}{(':'+m.group(2)) if m.group(2) else ''} {m.group(4).upper()} = {dst_dt.strftime('%I:%M %p')} {m.group(5).upper()} ({_format_offset(dst_off)}).",
                    "citations": [], "kind": "time", "label": "Time zone", "note": "Converted using fixed offsets."}
    # current time in X
    match = re.search(r"\b(?:time (?:in|at|for)|current time (?:in|at|for)|what time is it in|clock in)\s+(.+)$", lower)
    if not match and lower.endswith(" time"):
        match = re.match(r"^(.+?)\s+time$", lower)
    if not match:
        return None
    place = match.group(1).strip(" .,")
    if not place:
        return None
    off = _tz_offset(place)
    if off is None:
        return None
    from datetime import datetime
    now = _time_for_offset(off)
    formatted12 = now.strftime("%I:%M %p")
    formatted24 = now.strftime("%H:%M")
    return {"text": f"Current time in {place.title()}: {formatted12} ({formatted24}), {_format_offset(off)}.",
            "citations": [], "kind": "time", "label": "Time zone",
            "note": "Time from this server's clock. 12-hour and 24-hour formats shown."}

CURRENCY_NAMES = {
    "dollar": "USD", "dollars": "USD", "usd": "USD", "$": "USD",
    "euro": "EUR", "euros": "EUR", "eur": "EUR", "€": "EUR",
    "pound": "GBP", "pounds": "GBP", "gbp": "GBP", "£": "GBP",
    "taka": "BDT", "takas": "BDT", "bdt": "BDT", "৳": "BDT", "tk": "BDT",
    "rupee": "INR", "rupees": "INR", "inr": "INR", "₹": "INR",
    "yen": "JPY", "yens": "JPY", "jpy": "JPY", "¥": "JPY",
    "yuan": "CNY", "yuans": "CNY", "cny": "CNY", "rmb": "CNY",
    "franc": "CHF", "francs": "CHF", "chf": "CHF",
    "won": "KRW", "wons": "KRW", "krw": "KRW",
    "peso": "PHP", "pesos": "PHP", "php": "PHP",
    "ringgit": "MYR", "myr": "MYR",
    "baht": "THB", "thb": "THB",
    "lira": "TRY", "try": "TRY",
    "ruble": "RUB", "rub": "RUB",
    "dinar": "KWD", "kwd": "KWD",
    "dirham": "AED", "aed": "AED",
    "riyal": "SAR", "sar": "SAR",
    "dollar (canada)": "CAD", "cad": "CAD", "c$": "CAD",
    "dollar (australia)": "AUD", "aud": "AUD", "a$": "AUD",
    "dollar (singapore)": "SGD", "sgd": "SGD", "s$": "SGD",
    "dollar (hong kong)": "HKD", "hkd": "HKD", "hk$": "HKD",
    "dollar (new zealand)": "NZD", "nzd": "NZD", "nz$": "NZD",
    "sek": "SEK", "nok": "NOK", "dkk": "DKK", "pln": "PLN", "czk": "CZK",
    "huf": "HUF", "ron": "RON", "bgn": "BGN", "hrk": "HRK", "isk": "ISK",
    "brl": "BRL", "mxn": "MXN", "ars": "ARS", "clp": "CLP", "cop": "COP",
    "pen": "PEN", "zar": "ZAR", "egp": "EGP", "ngn": "NGN", "kes": "KES",
    "ghs": "GHS", "mad": "MAD", "tnd": "TND", "ils": "ILS", "qar": "QAR",
    "omr": "OMR", "bhd": "BHD", "jod": "JOD", "lbp": "LBP", "pkr": "PKR",
    "lkr": "LKR", "npr": "NPR", "mmk": "MMK", "khr": "KHR", "vnd": "VND",
    "idr": "IDR", "myr": "MYR", "sgd": "SGD", "twd": "TWD", "hkd": "HKD",
}

def _currency_code(token: str) -> str:
    t = (token or "").strip().lower()
    if t in CURRENCY_NAMES:
        return CURRENCY_NAMES[t]
    up = (token or "").strip().upper()
    if len(up) == 3 and up.isalpha():
        return up
    return ""

def currency_live(query: str) -> dict | None:
    text = (query or "").strip().rstrip("?").strip()
    # amount + currency to currency
    match = re.search(r"(-?\d+(?:\.\d+)?)\s*(.+?)\s+(?:to|in|into)\s+(.+)$", text, re.I)
    if not match:
        match = re.search(r"convert\s+(-?\d+(?:\.\d+)?)\s*(.+?)\s+(?:to|in|into)\s+(.+)$", text, re.I)
    if not match:
        return None
    amount = float(match.group(1))
    src = _currency_code(match.group(2).strip())
    dst = _currency_code(match.group(3).strip())
    if not src or not dst:
        return None
    if src == dst:
        return {"text": f"{amount} {src} = {format_number(amount)} {dst}.", "citations": [], "kind": "currency", "label": "Currency conversion", "note": "Same currency.", "date": ""}
    cache_key = "currency:" + src + ":" + dst
    def load():
        url = "https://api.frankfurter.dev/v2/rate/" + src + "/" + dst
        try:
            payload = json.loads(live_get(url, "application/json"))
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None
        rate = payload.get("rate")
        if rate is None:
            # fallback to /v2/rates
            try:
                payload = json.loads(live_get("https://api.frankfurter.dev/v2/rates?base=" + src + "&quotes=" + dst, "application/json"))
            except Exception:
                return None
            if isinstance(payload, list) and payload:
                payload = payload[0]
            if not isinstance(payload, dict):
                return None
            rate = payload.get("rate")
        if rate is None:
            return None
        rate = float(rate)
        date = str(payload.get("date") or "")
        result = amount * rate
        return {"text": f"{amount} {src} = {format_number(result)} {dst} (rate {format_number(rate)}).",
                "citations": [{"title": "Frankfurter", "url": "https://www.frankfurter.app/", "domain": "frankfurter.dev"}],
                "kind": "currency", "label": "Currency conversion",
                "note": "Daily central-bank reference rate from Frankfurter (ECB data). Not a live tick quote.",
                "rate": rate, "date": date, "amount": amount, "from": src, "to": dst}
    cached = live_cache(cache_key, load, ttl=21600)
    if cached is None:
        return None
    return cached

def _stock_symbol(query: str) -> str:
    text = (query or "").strip().rstrip("?").strip()
    lower = text.lower()
    match = re.search(r"\$([A-Za-z][A-Za-z0-9.]{0,9})\b", text)
    if match:
        return match.group(1).upper()
    match = re.search(r"\b(?:stock|share|price of|quote for)\s+([A-Za-z][A-Za-z0-9.]{0,9})\b", lower)
    if match:
        return match.group(1).upper()
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9.]{0,9}\s+stock", lower):
        match = re.search(r"^([A-Za-z][A-Za-z0-9.]{0,9})\s+stock$", lower)
        if match:
            return match.group(1).upper()
    return ""

def stock_provider_data(symbol: str) -> dict | None:
    symbol = (symbol or "").strip().upper()
    if not symbol:
        return None
    provider = (os.environ.get("STOCK_PROVIDER") or "").strip().lower()
    key = (os.environ.get("STOCK_API_KEY") or "").strip()
    if not key or provider not in {"finnhub", "twelvedata"}:
        return None
    cache_key = "stock:" + provider + ":" + symbol
    def load():
        if provider == "finnhub":
            url = "https://finnhub.io/api/v1/quote?symbol=" + urllib.parse.quote(symbol) + "&token=" + urllib.parse.quote(key)
            try:
                payload = json.loads(live_get(url, "application/json"))
            except Exception:
                return None
            if not isinstance(payload, dict):
                return None
            price = payload.get("c")
            if price is None:
                return None
            change = payload.get("d")
            pct = payload.get("dp")
            ts = payload.get("t")
            return {"symbol": symbol, "name": symbol, "price": price, "change": change,
                    "percent_change": pct, "currency": "", "timestamp": ts,
                    "provider": "Finnhub", "disclaimer": "Delayed quote from Finnhub. Not for trading decisions."}
        # twelvedata
        url = "https://api.twelvedata.com/quote?symbol=" + urllib.parse.quote(symbol) + "&apikey=" + urllib.parse.quote(key)
        try:
            payload = json.loads(live_get(url, "application/json"))
        except Exception:
            return None
        if not isinstance(payload, dict) or payload.get("status") == "error":
            return None
        price = payload.get("close") or payload.get("price")
        if price is None:
            return None
        change = payload.get("change")
        pct = payload.get("percent_change")
        ts = payload.get("datetime")
        name = payload.get("name") or symbol
        currency = payload.get("currency") or ""
        return {"symbol": symbol, "name": name, "price": price, "change": change,
                "percent_change": pct, "currency": currency, "timestamp": ts,
                "provider": "Twelve Data", "disclaimer": "Delayed quote from Twelve Data. Not for trading decisions."}
    return live_cache(cache_key, load, ttl=300)

def stock_live(query: str) -> dict | None:
    symbol = _stock_symbol(query)
    if not symbol:
        return None
    data = stock_provider_data(symbol)
    if data:
        price = data.get("price")
        change = data.get("change")
        pct = data.get("percent_change")
        parts = [f"{data.get('name') or symbol} ({symbol}): {price} {data.get('currency') or ''}".strip()]
        if change is not None:
            parts.append(f"Change: {format_number(float(change))}.")
        if pct is not None:
            parts.append(f"({format_number(float(pct))}%).")
        if data.get("timestamp"):
            parts.append(f"As of {data.get('timestamp')}.")
        parts.append(data.get("disclaimer") or "")
        return {"text": " ".join(parts), "citations": [], "kind": "stock", "label": "Stock quote",
                "note": data.get("disclaimer") or "", "data": data}
    # no key configured: graceful link card
    return {"text": f"Open a ticker page for {symbol}.", "citations": [{"title": symbol, "url": "https://finance.yahoo.com/quote/" + symbol, "domain": "finance.yahoo.com"}],
            "kind": "stock", "label": "Stock lookup", "note": "No stock API key configured. Showing a ticker link instead.", "symbol": symbol}

def _click_db_path() -> Path:
    return Path(os.environ.get("CLICK_DB_PATH", str(ROOT / "clicks.sqlite3")))

def _click_learning_disabled() -> bool:
    return os.environ.get("DISABLE_CLICK_LEARNING", "").strip() == "1"

def _metrics_db_path() -> Path:
    return Path(os.environ.get("METRICS_DB_PATH", str(ROOT / "metrics.sqlite")))

def _analytics_disabled() -> bool:
    return os.environ.get("DISABLE_ANALYTICS", "").strip() == "1"

def _scrub_query_term(term: str) -> str | None:
    text = str(term or "").strip().lower()
    if not text:
        return None
    text = re.sub(r"\S+@\S+\.\S+", " ", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"\b\d{3}[-.\s]?\d{3}[-.\s]?\d{4}\b", " ", text)
    text = re.sub(r"\b\d{6,}\b", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return None
    return text[:80]

def _latency_bucket(latency_ms) -> str:
    try:
        value = float(latency_ms)
    except (TypeError, ValueError):
        return "<10ms"
    if value < 10:
        return "<10ms"
    if value < 50:
        return "10-50ms"
    if value < 200:
        return "50-200ms"
    return "200ms+"

def _metrics_ensure_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS metrics (
        day TEXT NOT NULL,
        event TEXT NOT NULL,
        key TEXT NOT NULL,
        latency_bucket TEXT NOT NULL DEFAULT '',
        count INTEGER NOT NULL,
        PRIMARY KEY (day, event, key, latency_bucket)
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_metrics_day ON metrics(day)")

def _purge_old_metrics(conn):
    cutoff = (date.today() - timedelta(days=90)).isoformat()
    conn.execute("DELETE FROM metrics WHERE day < ?", (cutoff,))

def record_metric(event: str, key: str = "", latency_ms=None) -> bool:
    if _analytics_disabled():
        return False
    allowed = {"search", "zero_result", "instant_answer", "click_domain", "trending_click"}
    if event not in allowed:
        return False
    day = date.today().isoformat()
    if event == "search":
        key = _scrub_query_term(key) or ""
    elif event == "zero_result":
        key = _scrub_query_term(key) or ""
    elif event == "instant_answer":
        key = str(key or "").strip()[:40]
    elif event == "click_domain":
        key = str(key or "").strip().lower()[:80]
    elif event == "trending_click":
        key = str(key or "").strip()[:80]
    bucket = _latency_bucket(latency_ms) if event == "search" else ""
    try:
        conn = sqlite3.connect(str(_metrics_db_path()))
        _metrics_ensure_schema(conn)
        _purge_old_metrics(conn)
        conn.execute("INSERT INTO metrics (day, event, key, latency_bucket, count) VALUES (?, ?, ?, ?, 1) "
                     "ON CONFLICT(day, event, key, latency_bucket) DO UPDATE SET count = count + 1",
                     (day, event, key, bucket))
        conn.commit()
        conn.close()
        return True
    except Exception:
        return False

def metrics_summary(admin_token: str | None = None, remote_addr: str | None = None) -> dict:
    if _analytics_disabled():
        return {"ok": False, "message": "Analytics disabled."}
    try:
        conn = sqlite3.connect(str(_metrics_db_path()))
        _metrics_ensure_schema(conn)
        _purge_old_metrics(conn)
        # top queries thresholded
        rows = conn.execute("SELECT key, SUM(count) FROM metrics WHERE event='search' AND key<>'' GROUP BY key").fetchall()
        top_queries = [{"query": r[0], "count": r[1]} for r in rows if r[1] >= 3]
        top_queries.sort(key=lambda x: -x["count"])
        zero_rows = conn.execute("SELECT key, SUM(count) FROM metrics WHERE event='zero_result' AND key<>'' GROUP BY key").fetchall()
        zero_queries = [{"query": r[0], "count": r[1]} for r in zero_rows if r[1] >= 3]
        zero_queries.sort(key=lambda x: -x["count"])
        instant_rows = conn.execute("SELECT key, SUM(count) FROM metrics WHERE event='instant_answer' GROUP BY key").fetchall()
        instant = [{"kind": r[0], "count": r[1]} for r in instant_rows]
        domain_rows = conn.execute("SELECT key, SUM(count) FROM metrics WHERE event='click_domain' GROUP BY key").fetchall()
        domains = [{"domain": r[0], "count": r[1]} for r in domain_rows if r[0]]
        domains.sort(key=lambda x: -x["count"])
        latency_rows = conn.execute("SELECT latency_bucket, SUM(count) FROM metrics WHERE event='search' GROUP BY latency_bucket").fetchall()
        latency = {r[0]: r[1] for r in latency_rows}
        conn.close()
        return {
            "ok": True,
            "top_queries": top_queries[:20],
            "zero_result_queries": zero_queries[:20],
            "instant_answers": instant,
            "top_clicked_domains": domains[:20],
            "latency_buckets": latency,
        }
    except Exception as exc:
        return {"ok": False, "message": str(exc)}

def _click_query_key(query: str) -> str:
    """Hash the normalized query so click learning never stores search text."""
    normalized = (query or "").strip().lower()[:200]
    if not normalized:
        return ""
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def record_click(query: str, doc_id: int) -> bool:
    if _click_learning_disabled():
        return False
    try:
        doc_id = int(doc_id)
    except (TypeError, ValueError):
        return False
    if doc_id < 0:
        return False
    key = _click_query_key(query)
    if not key:
        return False
    try:
        conn = sqlite3.connect(str(_click_db_path()))
        conn.execute("CREATE TABLE IF NOT EXISTS clicks (query TEXT NOT NULL, doc_id INTEGER NOT NULL, count INTEGER NOT NULL, PRIMARY KEY (query, doc_id))")
        conn.execute("INSERT INTO clicks (query, doc_id, count) VALUES (?, ?, 1) ON CONFLICT(query, doc_id) DO UPDATE SET count = count + 1", (key, doc_id))
        conn.commit()
        conn.close()
        return True
    except Exception:
        return False


def click_counts_for(query: str) -> dict[int, int]:
    if _click_learning_disabled():
        return {}
    key = _click_query_key(query)
    if not key:
        return {}
    try:
        conn = sqlite3.connect(str(_click_db_path()))
        conn.execute("CREATE TABLE IF NOT EXISTS clicks (query TEXT NOT NULL, doc_id INTEGER NOT NULL, count INTEGER NOT NULL, PRIMARY KEY (query, doc_id))")
        rows = conn.execute("SELECT doc_id, count FROM clicks WHERE query = ?", (key,)).fetchall()
        conn.close()
        return {int(row[0]): int(row[1]) for row in rows}
    except Exception:
        return {}

def click_boost_factor(query: str, doc_id: int) -> float:
    if _click_learning_disabled():
        return 1.0
    counts = click_counts_for(query)
    clicks = counts.get(int(doc_id), 0)
    import math
    return 1.0 + min(0.25, 0.06 * math.log1p(clicks))

def _sync_db_path() -> Path:
    return Path(os.environ.get("SYNC_DB_PATH", str(ROOT / "sync.sqlite")))

def _ensure_sync_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        token_hash TEXT NOT NULL UNIQUE,
        salt TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS sync_blobs (
        user_id INTEGER PRIMARY KEY,
        blob TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")

def _hash_token(token: str, salt: str) -> str:
    return hashlib.scrypt(token.encode("utf-8"), salt=salt.encode("utf-8"), n=16384, r=8, p=1).hex()

def _user_id_for_token(token: str) -> int | None:
    if not token or len(token) < 16:
        return None
    try:
        conn = sqlite3.connect(str(_sync_db_path()))
        _ensure_sync_schema(conn)
        rows = conn.execute("SELECT id, salt, token_hash FROM users").fetchall()
        conn.close()
        for row in rows:
            if _hash_token(token, row[1]) == row[2]:
                return row[0]
    except Exception:
        return None
    return None

def sync_create_session(token: str) -> dict:
    if not token or len(token) < 16:
        return {"ok": False, "message": "Token too short."}
    try:
        conn = sqlite3.connect(str(_sync_db_path()))
        _ensure_sync_schema(conn)
        rows = conn.execute("SELECT id, salt, token_hash FROM users").fetchall()
        for row in rows:
            if _hash_token(token, row[1]) == row[2]:
                conn.close()
                return {"ok": True, "session_token": token}
        salt = secrets.token_hex(16)
        token_hash = _hash_token(token, salt)
        now = datetime.now(timezone.utc).isoformat()
        conn.execute("INSERT INTO users (token_hash, salt, created_at) VALUES (?, ?, ?)", (token_hash, salt, now))
        conn.commit()
        conn.close()
        return {"ok": True, "session_token": token}
    except Exception as exc:
        return {"ok": False, "message": str(exc)}

def sync_get_blob(token: str) -> dict:
    user_id = _user_id_for_token(token)
    if user_id is None:
        return {"ok": False, "message": "Unauthorized."}
    try:
        conn = sqlite3.connect(str(_sync_db_path()))
        _ensure_sync_schema(conn)
        row = conn.execute("SELECT blob, updated_at FROM sync_blobs WHERE user_id = ?", (user_id,)).fetchone()
        conn.close()
        if not row:
            return {"ok": True, "blob": None, "updated_at": None}
        return {"ok": True, "blob": row[0], "updated_at": row[1]}
    except Exception as exc:
        return {"ok": False, "message": str(exc)}

def sync_put_blob(token: str, blob: str, updated_at: str) -> dict:
    user_id = _user_id_for_token(token)
    if user_id is None:
        return {"ok": False, "message": "Unauthorized."}
    try:
        conn = sqlite3.connect(str(_sync_db_path()))
        _ensure_sync_schema(conn)
        conn.execute("INSERT INTO sync_blobs (user_id, blob, updated_at) VALUES (?, ?, ?) "
                     "ON CONFLICT(user_id) DO UPDATE SET blob=excluded.blob, updated_at=excluded.updated_at",
                     (user_id, str(blob), str(updated_at)))
        conn.commit()
        conn.close()
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "message": str(exc)}

def sync_delete_user(token: str) -> dict:
    user_id = _user_id_for_token(token)
    if user_id is None:
        return {"ok": False, "message": "Unauthorized."}
    try:
        conn = sqlite3.connect(str(_sync_db_path()))
        _ensure_sync_schema(conn)
        conn.execute("DELETE FROM sync_blobs WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
        conn.close()
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "message": str(exc)}

def merge_saved_items(local, remote):
    """Merge saved-item lists by updated_at, honoring tombstones."""
    merged = {}
    for item in list(local or []) + list(remote or []):
        if not isinstance(item, dict) or not item.get("id"):
            continue
        existing = merged.get(item["id"])
        item_time = item.get("updated_at") or item.get("saved_at") or ""
        existing_time = (existing.get("updated_at") or existing.get("saved_at") or "") if existing else ""
        if existing is None or item_time >= existing_time:
            merged[item["id"]] = item
    return list(merged.values())

def health_status() -> tuple[dict, int]:
    now = datetime.now(timezone.utc)
    timestamp = now.isoformat()
    # index
    index_pages = 0
    index_terms = 0
    index_age_hours = None
    index_path = ROOT / "prism-index.json"
    try:
        stat = index_path.stat()
        index_age_hours = (now - datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)).total_seconds() / 3600.0
        data = json.loads(index_path.read_text(encoding="utf-8"))
        index_pages = int(data.get("doc_count") or len(data.get("docs") or []))
        index_terms = int(data.get("term_count") or len(data.get("postings") or {}))
        if index_pages <= 0 or index_terms <= 0:
            raise ValueError("empty index")
    except Exception:
        return {"status": "error", "timestamp": timestamp, "index_pages": index_pages,
                "index_terms": index_terms, "index_age_hours": index_age_hours,
                "trends_newest_date": None, "trends_age_hours": None}, 503
    # trends
    trends_newest_date = None
    trends_age_hours = None
    trend_files = list((ROOT / "trends").glob("*.json")) if (ROOT / "trends").exists() else []
    # also root trending.json
    candidates = [ROOT / "trending.json"] + trend_files
    newest_mtime = None
    for candidate in candidates:
        if candidate.is_file():
            try:
                mtime = candidate.stat().st_mtime
                if newest_mtime is None or mtime > newest_mtime:
                    newest_mtime = mtime
                payload = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(payload, dict) and payload.get("updated_at"):
                    trends_newest_date = payload.get("updated_at")
            except Exception:
                pass
    if newest_mtime is not None:
        trends_age_hours = (now - datetime.fromtimestamp(newest_mtime, tz=timezone.utc)).total_seconds() / 3600.0
    status = "ok"
    if trends_age_hours is not None and trends_age_hours > 36:
        status = "degraded"
    if index_age_hours is not None and index_age_hours > 168:
        status = "degraded"
    return {"status": status, "timestamp": timestamp, "index_pages": index_pages,
            "index_terms": index_terms, "index_age_hours": round(index_age_hours, 2) if index_age_hours is not None else None,
            "trends_newest_date": trends_newest_date,
            "trends_age_hours": round(trends_age_hours, 2) if trends_age_hours is not None else None}, 200

def search_web(query: str, limit: int = 20, lang: str = "auto", private: bool = False) -> dict:
    """Answer from Prism, plus weather and dictionary answers when asked. Math runs first."""
    limit = max(1, min(int(limit), 100))
    query = (query or "").strip()
    provider_status, errors = [], []
    if not query:
        return {"query": query, "total": 0, "results": [], "answer": None, "answer_source": None,
                "suggestion": None, "providers": [], "errors": [], "took_ms": 0.0}

    calculation = calculator_live(query)
    if calculation:
        return {"query": query, "total": 0, "results": [], "answer": calculation, "answer_source": "Local calculator",
                "suggestion": None, "providers": [{"name": "Local calculator", "status": "ok", "count": 1}],
                "errors": [], "took_ms": 0.0}
    instant_fns = [(unit_convert_live, "Unit conversion"), (timezone_live, "Time zone")]
    if not private:
        instant_fns += [(currency_live, "Currency conversion"), (stock_live, "Stock quote")]
    for live_fn, source in instant_fns:
        try:
            result = live_fn(query)
        except Exception:
            result = None
        if result:
            return {"query": query, "total": 0, "results": [], "answer": result, "answer_source": source,
                    "suggestion": None, "providers": [{"name": source, "status": "ok", "count": 1}],
                    "errors": [], "took_ms": 0.0}

    prism: dict = {}
    weather: dict = {}
    dictionary: dict = {}
    reddit: dict = {}
    movie: dict = {}
    wikipedia: dict = {}
    prism_query = dictionary_word(query) or query
    if private:
        try:
            prism = prism_live(prism_query, limit)
        except Exception as exc:
            message = str(exc)[:180] or exc.__class__.__name__
            prism = {"docs": [], "answer": None, "called": True, "error": message}
            errors.append({"provider": "prism", "message": message})
        if "error" in prism:
            provider_status.append({"name": "Prism", "status": "error", "count": 0, "message": prism["error"]})
        else:
            provider_status.append({"name": "Prism", "status": "ok", "count": len(prism.get("docs") or [])})
        results = list(prism.get("docs") or [])[:limit]
        answer = prism.get("answer") if results else None
        answer_source = "Prism" if answer else None
        secondary_answer = answer
        secondary_answer_source = answer_source
        overview = None
        try:
            overview = generate_ai_overview(query, prism.get("docs") or [],
                                            len(prism.get("docs") or []), min(limit, 5))
        except Exception:
            overview = None
        ai_overview_payload = None
        ai_fallback_payload = None
        if overview:
            seen = {doc.get("url") for doc in results if isinstance(doc, dict)}
            for doc in overview.get("docs") or []:
                url = (doc or {}).get("url")
                if url and url in seen:
                    continue
                if url:
                    seen.add(url)
                results.append(doc)
            results = results[:limit]
            if answer and answer_source != "AI Overview":
                secondary_answer = answer
                secondary_answer_source = answer_source
            if overview.get("answer"):
                answer, answer_source = overview["answer"], "AI Overview"
            provider_status.append({"name": "AI Overview", "status": "ok",
                                    "count": len(overview.get("sources") or [])})
            ai_overview_payload = overview
            ai_fallback_payload = {
                "summary": overview.get("summary") or "",
                "sources": overview.get("sources") or [],
                "cached": bool(overview.get("cached")),
                "seeded": list(overview.get("seeded") or []),
            }
        return {"query": query, "total": len(results), "results": results, "answer": answer,
                "answer_source": answer_source, "suggestion": prism.get("suggestion"),
                "providers": provider_status, "ai_overview": ai_overview_payload,
                "ai_fallback": ai_fallback_payload, "secondary_answer": secondary_answer,
                "secondary_answer_source": secondary_answer_source,
                "errors": errors, "took_ms": prism.get("took_ms", 0.0), "private": True}
    with ThreadPoolExecutor(max_workers=6) as pool:
        prism_future = pool.submit(prism_live, prism_query, limit)
        weather_future = pool.submit(weather_live, query)
        dictionary_future = pool.submit(dictionary_live, query, lang)
        reddit_future = pool.submit(reddit_live, query)
        movie_future = pool.submit(movie_live, query)
        wikipedia_future = pool.submit(wikipedia_live, query, 5)
        try:
            prism = prism_future.result()
        except Exception as exc:
            message = str(exc)[:180] or exc.__class__.__name__
            prism = {"docs": [], "answer": None, "called": True, "error": message}
            errors.append({"provider": "prism", "message": message})
        try:
            weather = weather_future.result()
        except Exception as exc:
            message = str(exc)[:180] or exc.__class__.__name__
            weather = {"docs": [], "answer": None, "called": True, "error": message}
            errors.append({"provider": "weather", "message": message})
        try:
            dictionary = dictionary_future.result()
        except Exception as exc:
            message = str(exc)[:180] or exc.__class__.__name__
            dictionary = {"docs": [], "answer": None, "called": True, "error": message}
            errors.append({"provider": "dictionary", "message": message})
        try:
            reddit = reddit_future.result()
        except Exception as exc:
            message = str(exc)[:180] or exc.__class__.__name__
            reddit = {"docs": [], "called": True, "error": message}
            errors.append({"provider": "reddit", "message": message})
        try:
            movie = movie_future.result()
        except Exception as exc:
            message = str(exc)[:180] or exc.__class__.__name__
            movie = {"docs": [], "answer": None, "called": True, "error": message}
            errors.append({"provider": "tmdb", "message": message})
        try:
            wikipedia = wikipedia_future.result()
        except Exception:
            wikipedia = {"docs": [], "called": True}

    if "error" in prism:
        provider_status.append({"name": "Prism", "status": "error", "count": 0, "message": prism["error"]})
    else:
        provider_status.append({"name": "Prism", "status": "ok", "count": len(prism.get("docs") or [])})
    if weather.get("called"):
        if "error" in weather:
            provider_status.append({"name": "wttr.in", "status": "error", "count": 0, "message": weather["error"]})
        elif weather.get("answer"):
            provider_status.append({"name": "wttr.in", "status": "ok", "count": len(weather.get("docs") or [])})
    if dictionary.get("called"):
        if "error" in dictionary:
            provider_status.append({"name": "Dictionary", "status": "error", "count": 0, "message": dictionary["error"]})
        elif dictionary.get("answer"):
            provider_status.append({"name": "Dictionary", "status": "ok", "count": 0})
    if reddit.get("called"):
        if "error" in reddit:
            provider_status.append({"name": "Reddit", "status": "error", "count": 0, "message": reddit["error"]})
        else:
            provider_status.append({"name": "Reddit", "status": "ok", "count": len(reddit.get("docs") or [])})
    if movie.get("called"):
        if "error" in movie:
            provider_status.append({"name": "TMDB", "status": "error", "count": 0, "message": movie["error"]})
        elif movie.get("answer"):
            provider_status.append({"name": "TMDB", "status": "ok", "count": len(movie.get("docs") or [])})

    seen_urls = set()
    combined_results = []
    ai_fallback_payload = None
    ai_overview_payload = None
    secondary_answer = None
    secondary_answer_source = None
    def add_docs(docs):
        for doc in docs or []:
            url = (doc or {}).get("url")
            if url and url in seen_urls:
                continue
            if url:
                seen_urls.add(url)
            combined_results.append(doc)
    if weather.get("answer"):
        add_docs(weather.get("docs") or [])
        add_docs(reddit.get("docs") or [])
        results = combined_results[:limit]
        answer, answer_source = weather["answer"], "Live weather"
    elif movie.get("answer"):
        add_docs(movie.get("docs") or [])
        add_docs(reddit.get("docs") or [])
        results = combined_results[:limit]
        answer, answer_source = movie["answer"], "Movie info"
    elif dictionary.get("answer"):
        add_docs(prism.get("docs") or [])
        add_docs(reddit.get("docs") or [])
        results = combined_results[:limit]
        answer, answer_source = dictionary["answer"], "Dictionary"
    else:
        add_docs(prism.get("docs") or [])
        if "error" not in prism and wikipedia.get("docs"):
            add_docs(wikipedia.get("docs") or [])
            provider_status.append({"name": "Wikipedia", "status": "ok", "count": len(wikipedia["docs"])})
        add_docs(reddit.get("docs") or [])
        results = combined_results[:limit]
        answer = prism.get("answer") if results else None
        answer_source = "Prism" if answer else None
    local_count = len(prism.get("docs") or [])
    overview = None
    try:
        overview = generate_ai_overview(query, prism.get("docs") or [], local_count, min(limit, 5))
    except Exception:
        overview = None
    if overview:
        add_docs(overview.get("docs") or [])
        results = combined_results[:limit]
        if answer and answer_source != "AI Overview":
            secondary_answer = answer
            secondary_answer_source = answer_source
        if overview.get("answer"):
            answer, answer_source = overview["answer"], "AI Overview"
        provider_status.append({"name": "AI Overview", "status": "ok",
                                "count": len(overview.get("sources") or [])})
        ai_overview_payload = overview
        ai_fallback_payload = {
            "summary": overview.get("summary") or "",
            "sources": overview.get("sources") or [],
            "cached": bool(overview.get("cached")),
            "seeded": list(overview.get("seeded") or []),
        }
    suggestion = prism.get("suggestion") if (not weather.get("answer") and not movie.get("answer") and not dictionary.get("answer")) else None
    took_ms = prism.get("took_ms", 0.0) if (not weather.get("answer") and not movie.get("answer") and not dictionary.get("answer")) else 0.0
    return {"query": query, "total": len(results), "results": results, "answer": answer,
            "answer_source": answer_source, "suggestion": suggestion, "providers": provider_status,
            "ai_overview": ai_overview_payload,
            "ai_fallback": ai_fallback_payload,
            "secondary_answer": secondary_answer,
            "secondary_answer_source": secondary_answer_source,
            "errors": errors, "took_ms": took_ms}


class Handler(SimpleHTTPRequestHandler):
    server_version = "PrismSearch/2.0"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, fmt, *args):
        # Keep request logs useful without persisting user search terms.
        if args and isinstance(args[0], str):
            request_parts = args[0].split()
            if len(request_parts) >= 2 and "?" in request_parts[1]:
                request_parts[1] = urllib.parse.urlsplit(request_parts[1]).path
                args = (" ".join(request_parts), *args[1:])
        super().log_message(fmt, *args)

    def _request_private(self, params=None) -> bool:
        """True when the client asks for private, local-only search."""
        if params:
            for key in ("private", "privacy"):
                value = str(params.get(key, [""])[0] or "").strip().lower()
                if value in {"1", "true", "yes", "on"}:
                    return True
        if (self.headers.get("Sec-GPC") or "").strip() == "1":
            return True
        if (self.headers.get("DNT") or "").strip() == "1":
            return True
        if (self.headers.get("X-Privacy-Shield") or "").strip() == "1":
            return True
        return False

    def _send_json(self, payload, status: int = 200):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/api/status":
            index = prism_engine.load_index() or {}
            return self._send_json({
                "status": "ok", "engine": "Prism",
                "providers": ["Prism", "wttr.in", "Dictionary", "Reddit", "TMDB", "Local calculator", "AI Overview", "Gemini Search", "Groq Search", "Parallel Search", "Gemini (prim)"],
                "index": {
                    "name": index.get("name", "Prism"),
                    "version": index.get("version"),
                    "built_at": index.get("built_at", ""),
                    "doc_count": index.get("doc_count", 0),
                    "term_count": index.get("term_count", 0),
                },
            })
        if parsed.path == "/api/search":
            params = urllib.parse.parse_qs(parsed.query)
            query = params.get("q", [""])[0][:500]
            lang = params.get("lang", ["auto"])[0][:12]
            private = self._request_private(params)
            try:
                return self._send_json(search_web(query, params.get("limit", [20])[0], lang, private=private))
            except (ValueError, TypeError) as exc:
                return self._send_json({"error": f"Invalid search options: {exc}"}, 400)
            except Exception as exc:
                return self._send_json({"error": f"Search failed: {exc}"}, 500)
        if parsed.path == "/api/autocomplete":
            params = urllib.parse.parse_qs(parsed.query)
            query = params.get("q", [""])[0][:80]
            try:
                return self._send_json(prism_engine.complete(query, 8))
            except Exception:
                return self._send_json([])
        if parsed.path == "/api/favicon":
            params = urllib.parse.parse_qs(parsed.query)
            domain = (params.get("domain", [""])[0] or "").strip().lower().removeprefix("www.")
            icon = fetch_favicon(domain) if DOMAIN_RE.match(domain) else None
            if not icon:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                return None
            content_type, raw = icon
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self.wfile.write(raw)
            return None
        if parsed.path == "/api/stock":
            params = urllib.parse.parse_qs(parsed.query)
            symbol = (params.get("symbol", [""])[0] or "").strip().upper()
            if not symbol:
                query = params.get("q", [""])[0]
                symbol = _stock_symbol(query)
            data = stock_provider_data(symbol) if symbol else None
            if data:
                return self._send_json({"symbol": symbol, "data": data, "ok": True})
            return self._send_json({"symbol": symbol, "ok": False, "message": "No stock data available. Configure STOCK_API_KEY and STOCK_PROVIDER, or use a proxy."}, 200)
        if parsed.path == "/api/sync":
            auth = self.headers.get("Authorization", "")
            token = auth[len("Bearer "):] if auth.startswith("Bearer ") else ""
            return self._send_json(sync_get_blob(token))
        if parsed.path == "/health":
            result, status_code = health_status()
            return self._send_json(result, status_code)
        if parsed.path == "/api/metrics/summary":
            token = os.environ.get("ADMIN_TOKEN", "").strip()
            remote = self.client_address[0] if self.client_address else ""
            auth = self.headers.get("Authorization", "")
            provided = auth[len("Bearer "):] if auth.startswith("Bearer ") else ""
            if token:
                if provided != token:
                    return self._send_json({"error": "Unauthorized."}, 401)
            else:
                if remote not in ("127.0.0.1", "::1", "localhost"):
                    return self._send_json({"error": "Forbidden."}, 403)
            return self._send_json(metrics_summary())
        if parsed.path == "/api/ask":
            params = urllib.parse.parse_qs(parsed.query)
            query = params.get("q", [""])[0][:500]
            if self._request_private(params):
                return self._send_json({"error": "Privacy shield is on. Turn it off to use prim."}, 403)
            if not (os.environ.get("GEMINI_API_KEY", "").strip() or _groq_key() or _zai_key()):
                return self._send_json({"error": "prim needs GEMINI_API_KEY, GROQ_API_KEY or ZAI_API_KEY. Set it in .env or in Worker secrets."}, 503)
            try:
                answer = gemini_prim_answer(query)
                if not answer:
                    return self._send_json({"error": "prim is unavailable right now."}, 502)
                return self._send_json({"query": query, "answer": answer})
            except Exception:
                return self._send_json({"error": "prim is unavailable right now."}, 502)
        if parsed.path == "/manifest.webmanifest" or parsed.path.endswith(".webmanifest"):
            candidate = Path(self.translate_path(parsed.path))
            if not candidate.is_file():
                return self._send_json({"error": "Not found."}, 404)
            raw = candidate.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/manifest+json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return None
        if parsed.path == "/sw.js":
            candidate = Path(self.translate_path(parsed.path))
            if not candidate.is_file():
                return self._send_json({"error": "Not found."}, 404)
            raw = candidate.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Service-Worker-Allowed", "/")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(raw)
            return None
        if parsed.path.startswith("/api/"):
            return self._send_json({"error": "API endpoint not found."}, 404)
        self.path = urllib.parse.unquote(parsed.path)
        if self._try_serve_gzipped():
            return None
        return super().do_GET()

    _CLICK_RATE: dict[str, float] = {}

    def do_PUT(self):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path != "/api/sync":
            return self._send_json({"error": "API endpoint not found."}, 404)
        auth = self.headers.get("Authorization", "")
        token = auth[len("Bearer "):] if auth.startswith("Bearer ") else ""
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        length = max(0, min(length, 1024 * 1024))
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8", "replace")) if raw else {}
        except json.JSONDecodeError:
            return self._send_json({"ok": False, "message": "Invalid JSON."}, 400)
        if not isinstance(payload, dict):
            return self._send_json({"ok": False, "message": "Invalid payload."}, 400)
        result = sync_put_blob(token, payload.get("blob", ""), payload.get("updated_at", ""))
        status = 200 if result.get("ok") else 401
        return self._send_json(result, status)

    def do_DELETE(self):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path != "/api/sync":
            return self._send_json({"error": "API endpoint not found."}, 404)
        auth = self.headers.get("Authorization", "")
        token = auth[len("Bearer "):] if auth.startswith("Bearer ") else ""
        return self._send_json(sync_delete_user(token))

    def do_POST(self):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/api/auth/session":
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            length = max(0, min(length, 4096))
            raw = self.rfile.read(length) if length else b""
            try:
                payload = json.loads(raw.decode("utf-8", "replace")) if raw else {}
            except json.JSONDecodeError:
                return self._send_json({"ok": False, "message": "Invalid JSON."}, 400)
            token = payload.get("token") if isinstance(payload, dict) else None
            result = sync_create_session(str(token or ""))
            status = 200 if result.get("ok") else 400
            return self._send_json(result, status)
        if parsed.path == "/api/sync":
            auth = self.headers.get("Authorization", "")
            token = auth[len("Bearer "):] if auth.startswith("Bearer ") else ""
            method = self.command
            if method == "DELETE":
                return self._send_json(sync_delete_user(token))
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            length = max(0, min(length, 1024 * 1024))
            raw = self.rfile.read(length) if length else b""
            try:
                payload = json.loads(raw.decode("utf-8", "replace")) if raw else {}
            except json.JSONDecodeError:
                return self._send_json({"ok": False, "message": "Invalid JSON."}, 400)
            if not isinstance(payload, dict):
                return self._send_json({"ok": False, "message": "Invalid payload."}, 400)
            result = sync_put_blob(token, payload.get("blob", ""), payload.get("updated_at", ""))
            status = 200 if result.get("ok") else 401
            return self._send_json(result, status)
        if parsed.path == "/api/metrics":
            if _analytics_disabled():
                return self._send_json({"ok": False, "message": "Analytics disabled."}, 204)
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            length = max(0, min(length, 4096))
            raw = self.rfile.read(length) if length else b""
            try:
                payload = json.loads(raw.decode("utf-8", "replace")) if raw else {}
            except json.JSONDecodeError:
                return self._send_json({"ok": False, "message": "Invalid JSON."}, 400)
            if not isinstance(payload, dict):
                return self._send_json({"ok": False, "message": "Invalid payload."}, 400)
            if self._request_private(urllib.parse.parse_qs(parsed.query)) or payload.get("private"):
                return self._send_json({"ok": False, "message": "Not recorded: privacy shield is on."})
            event = str(payload.get("event") or "").strip()
            key = payload.get("key", "")
            latency = payload.get("latency_ms")
            ok = record_metric(event, key, latency)
            return self._send_json({"ok": ok})
        if parsed.path == "/api/image-search":
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            length = max(0, min(length, 12 * 1024 * 1024))
            raw = self.rfile.read(length) if length else b""
            try:
                payload = json.loads(raw.decode("utf-8", "replace")) if raw else {}
            except json.JSONDecodeError:
                return self._send_json({"ok": False, "error": "Invalid JSON."}, 400)
            if self._request_private(urllib.parse.parse_qs(parsed.query)) or (
                    isinstance(payload, dict) and payload.get("private")):
                return self._send_json({"ok": False, "error": "Privacy shield is on. Turn it off to search by image."}, 403)
            image = payload.get("image") if isinstance(payload, dict) else None
            if not isinstance(image, str) or not image:
                return self._send_json({"ok": False, "error": "Missing image."}, 400)
            if not _parse_image_data_url(image):
                return self._send_json({"ok": False, "error": "Invalid image."}, 400)
            if not os.environ.get("GEMINI_API_KEY", "").strip():
                return self._send_json({"ok": False, "error": "Image search unavailable."}, 503)
            answer = gemini_image_search(image)
            if not answer:
                return self._send_json({"ok": False, "error": "Image search unavailable."}, 502)
            if answer.get("query"):
                searx_images = searxng_image_search(answer["query"])
                wiki_images = wikipedia_image_search(answer["query"])
                seen = set()
                images = []
                for item in searx_images + wiki_images:
                    key = item.get("image") or item.get("url")
                    if key in seen:
                        continue
                    seen.add(key)
                    images.append(item)
                    if len(images) >= 12:
                        break
                if images:
                    answer["images"] = images
            return self._send_json({"ok": True, "answer": answer})
        if parsed.path == "/api/ai-overview/followup":
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            length = max(0, min(length, 64 * 1024))
            raw = self.rfile.read(length) if length else b""
            try:
                payload = json.loads(raw.decode("utf-8", "replace")) if raw else {}
            except json.JSONDecodeError:
                return self._send_json({"ok": False, "error": "Invalid JSON."}, 400)
            if not isinstance(payload, dict):
                return self._send_json({"ok": False, "error": "Invalid payload."}, 400)
            # AI Overview follow-up may run with the privacy shield on, like AI Overview
            # itself. It only sends the current question and answer context to the AI
            # provider; it does not save history, URLs, clicks, or analytics.
            if not (os.environ.get("GEMINI_API_KEY", "").strip() or _groq_key() or _zai_key()):
                return self._send_json({"ok": False, "error": "AI Overview follow-up needs GEMINI_API_KEY, GROQ_API_KEY or ZAI_API_KEY."}, 503)
            question = str(payload.get("question") or "").strip()[:500]
            query = str(payload.get("query") or "").strip()[:400]
            summary = str(payload.get("summary") or "")[:2000]
            sources = payload.get("sources") if isinstance(payload.get("sources"), list) else []
            sources = [item for item in sources if isinstance(item, dict)][:8]
            if not question:
                return self._send_json({"ok": False, "error": "Missing question."}, 400)
            answer = followup_ai_overview(question, query, summary, sources)
            if not answer:
                return self._send_json({"ok": False, "error": "AI Overview follow-up is unavailable right now."}, 502)
            return self._send_json({"ok": True, "answer": answer})
        if parsed.path != "/api/click":
            return self._send_json({"error": "API endpoint not found."}, 404)
        if _click_learning_disabled():
            return self._send_json({"ok": False, "message": "Click learning disabled."}, 403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        length = max(0, min(length, 4096))
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8", "replace")) if raw else {}
        except json.JSONDecodeError:
            return self._send_json({"ok": False, "message": "Invalid JSON."}, 400)
        if self._request_private(urllib.parse.parse_qs(parsed.query)) or (
                isinstance(payload, dict) and payload.get("private")):
            return self._send_json({"ok": False, "message": "Not saved: privacy shield is on."})
        # Rate limit by IP (in-memory only, never persisted).
        client_ip = self.client_address[0] if self.client_address else ""
        now = time.time()
        last = self._CLICK_RATE.get(client_ip, 0.0)
        if now - last < 1.0:
            return self._send_json({"ok": False, "message": "Rate limited."}, 429)
        self._CLICK_RATE[client_ip] = now
        query = payload.get("query") if isinstance(payload, dict) else None
        doc_id = payload.get("doc_id") if isinstance(payload, dict) else None
        ok = record_click(str(query or ""), doc_id)
        return self._send_json({"ok": ok})

    _GZIP_EXTENSIONS = {".html", ".css", ".js", ".json", ".txt", ".xml", ".svg"}
    _gzip_cache: dict[str, tuple[float, int, bytes]] = {}

    def _try_serve_gzipped(self) -> bool:
        """Serve compressible static files gzipped (the index JSON is ~2 MB).

        Falls through (returns False) for anything unsuitable so the stock
        handler keeps its directory/redirect/range-free behaviour.
        """
        if "gzip" not in (self.headers.get("Accept-Encoding") or ""):
            return False
        fs_path = self.translate_path(self.path)
        candidate = Path(fs_path)
        if candidate.is_dir():
            candidate = candidate / "index.html"
        if candidate.suffix.lower() not in self._GZIP_EXTENSIONS or not candidate.is_file():
            return False
        try:
            stat = candidate.stat()
        except OSError:
            return False
        if stat.st_size < 4096:
            return False
        key = str(candidate)
        cached = self._gzip_cache.get(key)
        if cached and cached[0] == stat.st_mtime and cached[1] == stat.st_size:
            payload = cached[2]
        else:
            import gzip as _gzip
            try:
                payload = _gzip.compress(candidate.read_bytes(), compresslevel=6)
            except OSError:
                return False
            if len(self._gzip_cache) > 32:
                self._gzip_cache.clear()
            self._gzip_cache[key] = (stat.st_mtime, stat.st_size, payload)
        if len(payload) >= stat.st_size:
            return False
        modified = self.headers.get("If-Modified-Since", "")
        if modified:
            try:
                since = parsedate_to_datetime(modified)
                if since is not None and since.timestamp() >= int(stat.st_mtime):
                    self.send_response(304)
                    self.send_header("Last-Modified", self.date_time_string(stat.st_mtime))
                    self.send_header("Vary", "Accept-Encoding")
                    self.end_headers()
                    return True
            except (TypeError, ValueError):
                pass
        self.send_response(200)
        self.send_header("Content-Type", self.guess_type(candidate))
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Content-Encoding", "gzip")
        self.send_header("Last-Modified", self.date_time_string(stat.st_mtime))
        self.send_header("Vary", "Accept-Encoding")
        self.end_headers()
        self.wfile.write(payload)
        return True

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        # No inline scripts/styles and only the static fallback origins
        # (weather and dictionary are contacted by the browser in static mode).
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; style-src 'self'; "
                         "manifest-src 'self'; worker-src 'self'; "
                         "img-src 'self' data: https:; media-src 'self' https://api.opendictionary.dev https://upload.wikimedia.org https://freedictionaryapi.com; "
                          "connect-src 'self' https://wttr.in https://api.themoviedb.org https://image.tmdb.org https://api.opendictionary.dev https://upload.wikimedia.org https://freedictionaryapi.com https://api.frankfurter.dev https://prism-dict.arefin-nabil-988.workers.dev; "
                         "base-uri 'self'; form-action 'self'; object-src 'none'")
        super().end_headers()


def main():
    load_env_file()
    port = int(os.environ.get("PORT", "8000"))
    host = os.environ.get("HOST", "127.0.0.1")
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    print(f"Prism Search listening on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Prism Search.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
