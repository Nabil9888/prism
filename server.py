#!/usr/bin/env python3
"""Prism Search: a small, live web search service with cited answers.

Uses only the Python standard library. Live results come from Bing RSS,
Wikipedia, DuckDuckGo Instant Answers, and wttr.in. Arithmetic is solved locally.
"""
from __future__ import annotations

import ast
import base64
import html
import json
import math
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from fractions import Fraction
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LIVE_TIMEOUT = 9
LIVE_MAX_BYTES = 1_000_000
LIVE_CACHE_TTL = 300
LIVE_CACHE: dict[str, tuple[float, object]] = {}
LIVE_CACHE_LOCK = threading.Lock()
LIVE_USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"

STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "best", "by", "can", "do", "does", "for", "from",
    "how", "i", "in", "is", "it", "me", "my", "of", "on", "or", "please", "tell", "that", "the",
    "their", "this", "to", "top", "was", "what", "when", "where", "which", "who", "whom", "why",
    "will", "with", "would", "you", "your",
}
LIVE_TRANSACTIONAL = re.compile(r"\b(weather|forecast|temperature|news|latest|best|top|buy|price|near me|vs|versus|how to|why|stock|score|live)\b", re.I)
ANSWER_PREFIXES = re.compile(r"^(what(?:'s| is| are)|who (?:is|was|are|were)|define|meaning of|tell me about|explain|calculate|compute|solve)\b[\s:]*", re.I)
WEATHER_RE = re.compile(r"\b(weather|forecast|temperature|how (?:hot|cold)|raining|rain|snowing|snow)\b", re.I)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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


def live_get(url: str, accept: str = "text/html,application/json;q=0.9,*/*;q=0.5") -> str:
    request = urllib.request.Request(url, headers={
        "User-Agent": LIVE_USER_AGENT,
        "Accept": accept,
        "Accept-Language": "en-US,en;q=0.9",
    })
    with urllib.request.urlopen(request, timeout=LIVE_TIMEOUT) as response:
        raw = response.read(LIVE_MAX_BYTES + 1)
        if len(raw) > LIVE_MAX_BYTES:
            raise ValueError("Live source response is too large.")
        charset = response.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, "replace")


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


def _bing_url(raw: str) -> str:
    raw = html.unescape(raw)
    match = re.search(r"[?&]u=a1([^&]+)", raw)
    if match:
        try:
            decoded = base64.urlsafe_b64decode(match.group(1) + "===").decode("utf-8", "replace")
            if decoded.startswith(("http://", "https://")):
                return decoded
        except (ValueError, TypeError):
            pass
    return raw


def parse_bing_rss(xml_text: str, limit: int = 10) -> list[dict]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    docs = []
    for item in root.findall(".//item"):
        if len(docs) >= limit:
            break
        doc = live_doc(item.findtext("link", ""), item.findtext("title", ""), item.findtext("description", ""),
                       item.findtext("pubDate", ""), "Bing")
        if doc:
            docs.append(doc)
    return docs


def parse_bing_html(page: str, limit: int = 10) -> list[dict]:
    docs = []
    for block in re.findall(r'<li class="b_algo".*?</li>', page, re.S):
        if len(docs) >= limit:
            break
        link = re.search(r'<h2[^>]*>.*?<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not link:
            continue
        paragraphs = re.findall(r'<p[^>]*>(.*?)</p>', block, re.S)
        doc = live_doc(_bing_url(link.group(1)), clean_live_text(link.group(2)), paragraphs[0] if paragraphs else "", "", "Bing")
        if doc:
            docs.append(doc)
    return docs


def fetch_bing_live(query: str, limit: int = 10) -> list[dict]:
    def load():
        encoded = urllib.parse.quote(query)
        try:
            xml_text = live_get(f"https://www.bing.com/search?format=rss&q={encoded}&count=10&setlang=en&mkt=en-US",
                                "application/rss+xml,application/xml;q=0.9,*/*;q=0.5")
            docs = parse_bing_rss(xml_text, limit)
            if docs:
                return docs
        except Exception:
            pass
        page = live_get(f"https://www.bing.com/search?q={encoded}&count=20&setlang=en&mkt=en-US")
        return parse_bing_html(page, limit)
    return live_cache("bing:" + query.lower() + f":{limit}", load)


def query_terms(text: str) -> list[str]:
    terms = []
    for token in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if len(token) > 1 and token not in STOP_WORDS and token not in terms:
            terms.append(token)
    return terms


def token_matches(left: str, right: str) -> bool:
    if left == right:
        return True
    return len(left) >= 4 and len(right) >= 4 and (left.startswith(right) or right.startswith(left))


def wants_wikipedia(query: str) -> bool:
    q = query.lower().strip()
    if re.match(r"^(what(?:'s| is| are)|who (?:is|was|are|were)|define|meaning of|tell me about|explain|how (?:does|do|is|are))\b", q):
        return True
    terms = query_terms(q)
    return 1 <= len(terms) <= 3 and not LIVE_TRANSACTIONAL.search(q)


def wikipedia_live(query: str, limit: int = 3) -> dict:
    """Use Wikipedia's public REST API for an overview and a short cited summary."""
    if not wants_wikipedia(query):
        return {"docs": [], "answer": None, "called": False}

    def load():
        search_url = "https://en.wikipedia.org/w/rest.php/v1/search/page?q=" + urllib.parse.quote(query) + "&limit=3"
        payload = json.loads(live_get(search_url, "application/json"))
        pages = payload.get("pages") or []
        docs, answer = [], None
        terms = query_terms(query)
        for index, page in enumerate(pages[:limit]):
            title = clean_live_text(page.get("title", ""), 300)
            description = clean_live_text(page.get("description", "") or page.get("excerpt", ""), 700)
            url = "https://en.wikipedia.org/wiki/" + urllib.parse.quote((page.get("key") or title).replace(" ", "_"))
            doc = live_doc(url, title, description, "", "Wikipedia")
            if not doc:
                continue
            if index == 0 and terms:
                title_terms = query_terms(title)
                covered = sum(any(token_matches(term, candidate) for candidate in title_terms) for term in terms) / len(terms)
                skip_title = title.lower().startswith("list of") or "disambiguation" in title.lower()
                skip_desc = "topics referred to" in description.lower() or "may refer to" in description.lower()
                if covered >= 0.75 and not skip_title and not skip_desc:
                    try:
                        summary = json.loads(live_get("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_")), "application/json"))
                        extract = clean_live_text(summary.get("extract", ""), 1200)
                        if extract and summary.get("type") != "disambiguation":
                            doc["description"] = extract[:700]
                            summary_url = (summary.get("content_urls") or {}).get("desktop", {}).get("page") or url
                            doc["url"] = summary_url
                            sentences = re.split(r"(?<=[.!?])\s+", extract)
                            short = " ".join(sentences[:2]).strip()
                            if len(short) > 520:
                                short = short[:517].rsplit(" ", 1)[0] + "…"
                            if short:
                                doc["published"] = (summary.get("timestamp") or "")[:10]
                                answer = {"text": short, "citations": [{"title": title, "url": summary_url, "domain": "en.wikipedia.org"}],
                                          "kind": "encyclopedia", "label": "Wikipedia summary",
                                          "note": "Condensed from the linked encyclopedia article. Check the article for details, dates and references."}
                    except Exception:
                        pass
            docs.append(doc)
        return {"docs": docs, "answer": answer, "called": True}

    return live_cache("wiki:" + query.lower() + f":{limit}", load)


def ddg_live(query: str) -> dict:
    """DuckDuckGo Instant Answer API: useful for definitions and topic abstracts."""
    def load():
        url = "https://api.duckduckgo.com/?q=" + urllib.parse.quote(query) + "&format=json&no_html=1&skip_disambig=1"
        data = json.loads(live_get(url, "application/json"))
        text = clean_live_text(data.get("AbstractText") or data.get("Answer") or data.get("Definition") or "", 900)
        source_url = data.get("AbstractURL") or data.get("DefinitionURL") or ""
        heading = clean_live_text(data.get("Heading") or data.get("DefinitionSource") or query, 300)
        docs, answer = [], None
        if text and source_url:
            doc = live_doc(source_url, heading, text, "", "DuckDuckGo")
            if doc:
                docs.append(doc)
                short = text if len(text) <= 520 else text[:517].rsplit(" ", 1)[0] + "…"
                answer = {"text": short, "citations": [{"title": heading, "url": doc["url"], "domain": doc["domain"]}],
                          "kind": "abstract", "label": "DuckDuckGo instant answer",
                          "note": "An abstract supplied by DuckDuckGo. It can be incomplete or out of date."}
        return {"docs": docs, "answer": answer}
    return live_cache("ddg:" + query.lower(), load)


def weather_live(query: str) -> dict:
    if not WEATHER_RE.search(query):
        return {"docs": [], "answer": None, "called": False}
    match = re.search(r"\b(?:in|for|at)\s+([A-Za-z0-9À-ÿ][\w .,'\-]{1,60}?)(?:\s+(?:today|now|tomorrow|this week|right now|tonight))?\s*[?]?$", query, re.I)
    if match:
        location = match.group(1).strip(" .,?")
    else:
        location = re.sub(r"\b(weather|forecast|temperature|today|now|tomorrow|right now|what is the|what's the|how hot is it|how cold is it|in|at|for)\b", " ", query, flags=re.I)
        location = re.sub(r"\s+", " ", location).strip(" ?.")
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
            "label": "Step-by-step math solver", "note": "Solved on this server in order of operations. Review the steps for the method."}


def extractive_answer(docs: list[dict]) -> dict | None:
    if not docs:
        return None
    terms = query_terms(docs[0].get("query", ""))
    picks = []
    for doc in docs[:5]:
        description = doc.get("description") or ""
        if len(description) < 35:
            continue
        sentences = [item.strip() for item in re.split(r"(?<=[.!?])\s+", description) if len(item.strip()) >= 30]
        if not sentences:
            continue
        best, best_score = None, 0.0
        for sentence in sentences:
            lower = sentence.lower()
            overlap = sum(1 for term in terms if term in lower) if terms else 0
            score = (overlap / max(len(terms), 1)) + (0.35 if terms and " ".join(terms) in lower else 0)
            if re.search(r"\b(is|are|was|were|refers to|means|defined as|offers|allows|describes|process by which|consists of)\b", lower):
                score += 0.45
            if re.match(r"^(learn|in this article|read more|discover|explore|find)\b", lower):
                score -= 0.45
            if score > best_score:
                best, best_score = sentence, score
        if best and best_score > 0:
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
    text = " ".join(f"{sentence.rstrip(' .…')}… [{index + 1}]" if sentence.endswith(("…", "...")) else f"{sentence.rstrip()} [{index + 1}]"
                    for index, (_, sentence, _) in enumerate(chosen))
    return {"text": text, "citations": citations, "kind": "excerpts", "label": "Top web passages",
            "note": "These sentences are copied from the linked pages. They are not a generated summary. Open the links to check context."}


def search_web(query: str, limit: int = 20) -> dict:
    """Search live sources and build a short cited answer."""
    limit = max(1, min(int(limit), 30))
    query = (query or "").strip()
    provider_status, errors = [], []
    sources: dict[str, dict] = {}
    bing: dict = {"docs": []}
    answer, answer_source = None, None
    if not query:
        return {"query": query, "total": 0, "results": [], "answer": None, "answer_source": None,
                "providers": [], "errors": []}

    calculation = calculator_live(query)
    if calculation:
        return {"query": query, "total": 0, "results": [], "answer": calculation, "answer_source": "Local calculator",
                "providers": [{"name": "Local calculator", "status": "ok", "count": 1}], "errors": []}

    jobs = {"bing": fetch_bing_live, "wikipedia": wikipedia_live, "ddg": ddg_live, "weather": weather_live}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {name: pool.submit(func, query, 10) if name == "bing" else pool.submit(func, query) for name, func in jobs.items()}
        for name, future in futures.items():
            try:
                result = future.result()
                sources[name] = {"docs": result} if name == "bing" else result
            except Exception as exc:
                message = str(exc)[:180] or exc.__class__.__name__
                sources[name] = {"docs": [], "answer": None, "called": True, "error": message}
                errors.append({"provider": name, "message": message})

    bing = sources.get("bing") or {"docs": []}
    if "error" in bing:
        provider_status.append({"name": "Bing", "status": "error", "count": 0, "message": bing["error"]})
    else:
        provider_status.append({"name": "Bing", "status": "ok", "count": len(bing["docs"])})
    for key, label in (("wikipedia", "Wikipedia"), ("ddg", "DuckDuckGo"), ("weather", "wttr.in")):
        source = sources.get(key) or {}
        if not source.get("called"):
            continue
        if "error" in source:
            provider_status.append({"name": label, "status": "error", "count": 0, "message": source["error"]})
        elif key != "weather" or source.get("answer"):
            provider_status.append({"name": label, "status": "ok", "count": len(source.get("docs") or [])})

    weather = sources.get("weather") or {}
    wikipedia = sources.get("wikipedia") or {}
    ddg = sources.get("ddg") or {}
    if weather.get("answer"):
        answer, answer_source = weather["answer"], "Live weather"
    elif wikipedia.get("answer"):
        answer, answer_source = wikipedia["answer"], "Wikipedia summary"
    elif ddg.get("answer"):
        answer, answer_source = ddg["answer"], "DuckDuckGo instant answer"
    else:
        candidates = list(bing.get("docs") or [])
        for doc in candidates[:5]:
            doc["query"] = query
        answer = extractive_answer(candidates)
        if answer:
            answer_source = "Top web passages"

    # A general web search can guess the wrong city for weather queries; use the weather source alone when it answered.
    live_docs = [] if weather.get("answer") else list(bing.get("docs") or [])
    for source in (wikipedia, ddg, weather):
        live_docs.extend(source.get("docs") or [])
    deduped, seen = [], set()
    for doc in live_docs:
        if doc["url"] not in seen:
            seen.add(doc["url"])
            deduped.append(doc)
    results = deduped[:limit]
    if not results:
        answer, answer_source = None, None
    return {"query": query, "total": len(results), "results": results, "answer": answer, "answer_source": answer_source,
            "providers": provider_status, "errors": errors}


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

    def _send_json(self, payload: dict, status: int = 200):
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
            return self._send_json({"status": "ok", "live_search": True,
                                    "providers": ["Bing RSS", "Wikipedia", "DuckDuckGo", "wttr.in"]})
        if parsed.path == "/api/search":
            params = urllib.parse.parse_qs(parsed.query)
            query = params.get("q", [""])[0][:500]
            try:
                return self._send_json(search_web(query, params.get("limit", [20])[0]))
            except (ValueError, TypeError) as exc:
                return self._send_json({"error": f"Invalid search options: {exc}"}, 400)
            except Exception as exc:
                return self._send_json({"error": f"Search failed: {exc}"}, 500)
        if parsed.path.startswith("/api/"):
            return self._send_json({"error": "API endpoint not found."}, 404)
        self.path = urllib.parse.unquote(parsed.path)
        return super().do_GET()

    def do_POST(self):
        return self._send_json({"error": "API endpoint not found."}, 404)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        super().end_headers()


def main():
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.daemon_threads = True
    print(f"Prism Search listening on http://0.0.0.0:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Prism Search.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
