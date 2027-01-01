#!/usr/bin/env python3
"""Discover new seed URLs and add them to seeds.txt and the SQLite frontier.

This is a dependency-free worker. It finds page URLs in three ways:

1. Public feeds and lists (Hacker News, Wikipedia pageviews, Reddit, NewsAPI,
   Mastodon, and Google Search grounding sources from Gemini).
2. Sitemaps and RSS/Atom feeds of the seed domains.
3. External <a href> links on seed pages, with new domains first.

It cleans and de-duplicates each URL, applies a per-domain quota, checks
robots.txt, waits between requests to one host, and appends the pick to
seeds.txt. The weekly index rebuild then crawls those pages.

Usage:
    python3 discover_seeds.py --limit 20 --max-per-domain 3
    python3 discover_seeds.py --loop --interval 3600   # stay running
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

import page_parser
from frontier import Frontier
from robots_parser import Decision, RobotsRules

ROOT = Path(__file__).resolve().parent
DEFAULT_SEEDS = ROOT / "seeds.txt"
DEFAULT_INDEX = ROOT / "prism-index.json"
DEFAULT_DB = ROOT / "frontier.db"
USER_AGENT = "PrismSeedDiscovery/1.0 (https://github.com/Nabil9888/prism; seed worker)"
TIMEOUT = 12
MAX_BYTES = 2_000_000
DEFAULT_DELAY = 1.0
DEFAULT_MAX_SEED_PAGES = 8
DEFAULT_SEED_TIME_BUDGET = 300.0
SITEMAP_PATHS = ("/sitemap.xml", "/sitemap_index.xml", "/sitemap-index.xml")
FEED_PATHS = ("/feed", "/feed.xml", "/rss.xml", "/atom.xml", "/index.xml")
XML_ACCEPT = "application/xml,text/xml;q=0.9,*/*;q=0.5"
FEED_ACCEPT = "application/rss+xml,application/atom+xml," + XML_ACCEPT

HACKERNEWS_TOP_URL = "https://hacker-news.firebaseio.com/v0/topstories.json"
HACKERNEWS_ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/{story_id}.json"
WIKIPEDIA_TOP_URL = "https://wikimedia.org/api/rest_v1/metrics/pageviews/top/en.wikipedia/all-access/{day}"
REDDIT_TOP_URL = "https://www.reddit.com/top.json?limit=25&t=day"
NEWSAPI_TOP_URL = "https://newsapi.org/v2/top-headlines?country={country}&pageSize=30"
MASTODON_STATUSES_URL = "https://mastodon.social/api/v1/trends/statuses?limit=20"
GEMINI_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
GEMINI_SEARCH_DEFAULT_MODEL = "gemini-helium"
GEMINI_TIMEOUT = 60
DEFAULT_GEMINI_QUERY = "top news stories today"
GROUNDING_REDIRECT_HOST = "vertexaisearch.cloud.google.com"

SKIP_EXTENSIONS = re.compile(
    r"\.(?:jpg|jpeg|png|gif|svg|webp|ico|bmp|tif|tiff|pdf|zip|gz|tgz|bz2|xz|tar|7z|rar|iso|"
    r"mp3|mp4|m4a|avi|mov|webm|ogg|wav|flac|woff2?|ttf|otf|eot|"
    r"exe|dmg|msi|apk|deb|rpm|docx?|xlsx?|pptx?|odt|ods|odp|csv|"
    r"css|js|mjs|json|xml|rss|atom)$",
    re.I,
)

TRACKING_PARAMS = re.compile(
    r"^(?:utm_[a-z0-9_]+|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|ref|ref_src|ref_url|"
    r"igshid|yclid|_hsenc|_hsmi|mkt_tok|vero_id|wickedid|oly_anon_id|oly_enc_id|"
    r"s_cid|spm|scm)$",
    re.I,
)

LOW_VALUE_SEGMENTS = {
    "login", "signin", "sign-in", "signup", "sign-up", "register", "logout",
    "account", "profile", "settings", "preferences", "cart", "checkout",
    "search", "subscribe", "newsletter", "privacy", "terms", "cookies", "legal",
    "contact", "about", "help", "faq", "tag", "tags", "category", "categories",
    "archive", "archives", "calendar", "calendars",
}

LOW_VALUE_QUERY_KEYS = {"q", "s", "search", "query", "replytocom", "share", "print"}


def fetch_text(url, extra_headers=None):
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/html, */*",
        **(extra_headers or {}),
    })
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Response is too large.")
        charset = response.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, "replace")


def fetch_json(url, extra_headers=None):
    return json.loads(fetch_text(url, extra_headers))


def normalize_url(value, base=None, html_only=True):
    """Return a clean http(s) URL with tracking parameters removed.

    Set html_only=False to keep non-HTML targets such as sitemap or feed URLs.
    """
    try:
        text = str(value or "").strip()
        if not text:
            return ""
        if base:
            text = urllib.parse.urljoin(base, text)
        parsed = urllib.parse.urlsplit(text)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https") or not parsed.hostname:
            return ""
        host = parsed.hostname.lower().rstrip(".")
        if not host:
            return ""
        try:
            port = parsed.port
        except ValueError:
            port = None
        netloc = host if port in (None, 80, 443) else host + ":" + str(port)
        path = parsed.path or "/"
        if len(path) > 1:
            path = path.rstrip("/")
        if html_only and SKIP_EXTENSIONS.search(path):
            return ""
        pairs = []
        for key, value_part in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
            if TRACKING_PARAMS.match(key):
                continue
            pairs.append((key, value_part))
        pairs.sort()
        query = urllib.parse.urlencode(pairs)
        return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))
    except (ValueError, TypeError):
        return ""


def is_html_url(url):
    """True when the URL does not point at a known non-HTML resource."""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    path = parsed.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    return not bool(SKIP_EXTENSIONS.search(path))


def is_article_url(url):
    """True when the URL looks like one article page, not a listing or utility page."""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if not is_html_url(url):
        return False
    path = parsed.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    if path == "/":
        return False
    segments = [segment for segment in path.split("/") if segment]
    if not segments:
        return False
    for index, segment in enumerate(segments):
        if segment.lower() in LOW_VALUE_SEGMENTS:
            return False
        if segment.lower() == "page" and index + 1 < len(segments) and segments[index + 1].isdigit():
            return False
    host = parsed.hostname.lower()
    if host.endswith("wikipedia.org"):
        if not path.startswith("/wiki/"):
            return False
        rest = path[len("/wiki/"):]
        if ":" in rest or rest.lower() == "main_page" or "(disambiguation)" in rest.lower():
            return False
    query_keys = {key.lower() for key, _ in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)}
    if query_keys & LOW_VALUE_QUERY_KEYS:
        return False
    return True


def is_low_value_url(url):
    """True when the URL is not a useful article page."""
    return not is_article_url(url)


def parse_trusted_domains(value):
    """Parse TRUSTED_DOMAINS: comma-separated hostnames that skip robots.txt."""
    items = value.split(",") if isinstance(value, str) else list(value or [])
    hosts = set()
    for item in items:
        text = str(item).strip().lower()
        parsed = urllib.parse.urlsplit(text if "://" in text else "//" + text)
        if parsed.hostname:
            hosts.add(parsed.hostname)
    return hosts


class Fetcher:
    """Polite HTTP client for the seed worker.

    It waits between requests to the same host, sends a clear User-Agent,
    caps the response size and checks robots.txt before it fetches a page.
    Network errors, timeouts and bad TLS certificates return None so one bad
    site never stops the worker.

    Hosts in `trusted_domains` (or the TRUSTED_DOMAINS environment variable)
    skip robots.txt checks. Use this only for your own local or staging hosts.
    """

    def __init__(self, delay=DEFAULT_DELAY, timeout=TIMEOUT, user_agent=USER_AGENT,
                 trusted_domains=None):
        self.delay = max(0.0, float(delay))
        self.timeout = max(1.0, float(timeout))
        self.user_agent = user_agent
        self.trusted_domains = parse_trusted_domains(
            os.environ.get("TRUSTED_DOMAINS", "") if trusted_domains is None else trusted_domains
        )
        self.robots = {}
        self._last = {}

    @staticmethod
    def _host(url):
        return (urllib.parse.urlsplit(url).netloc or "").lower()

    def _wait(self, host):
        if self.delay and host in self._last:
            wait = self.delay - (time.monotonic() - self._last[host])
            if wait > 0:
                time.sleep(wait)

    def _get(self, url, accept):
        host = self._host(url)
        self._wait(host)
        request = urllib.request.Request(url, headers={
            "User-Agent": self.user_agent,
            "Accept": accept,
        })
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    return None
                charset = response.headers.get_content_charset() or "utf-8"
                return {
                    "url": response.geturl(),
                    "status": response.status,
                    "content_type": (response.headers.get_content_type() or "").lower(),
                    "text": raw.decode(charset, "replace"),
                }
        except urllib.error.HTTPError as exc:
            return {"url": url, "status": exc.code, "content_type": "", "text": ""}
        except Exception:
            # URLError, timeouts, SSL errors and bad redirects.
            return None
        finally:
            self._last[host] = time.monotonic()

    def _robots_for(self, url):
        """Load and cache the robots.txt rules for a URL's origin.

        RFC 9309 handling: 2xx is parsed; 401/403 and 5xx deny all; other 4xx
        (missing file) allow all; timeouts and network errors deny all.
        """
        parts = urllib.parse.urlsplit(url)
        origin = parts.scheme.lower() + "://" + parts.netloc.lower()
        if origin in self.robots:
            return self.robots[origin]
        data = self._get(origin + "/robots.txt", "text/plain")
        if data is None:
            rules = RobotsRules.disallow_all("robots.txt unreachable (network error or timeout)")
        elif 200 <= data["status"] < 400:
            rules = RobotsRules.parse(data["text"])
        elif data["status"] in (401, 403) or data["status"] >= 500:
            rules = RobotsRules.disallow_all("robots.txt returned HTTP " + str(data["status"]))
        else:
            rules = RobotsRules()  # other 4xx: missing file, allow all
        self.robots[origin] = rules
        return rules

    def check(self, url):
        """Return the robots.txt decision for one URL."""
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if host in self.trusted_domains:
            return Decision(True)
        return self._robots_for(url).check(self.user_agent, url)

    def allowed(self, url):
        """True when robots.txt lets this worker fetch the URL."""
        decision = self.check(url)
        if not decision.allowed:
            print("robots.txt rejected " + url + ": " + decision.rule, file=sys.stderr)
        return decision.allowed

    def sitemaps_for(self, url):
        """Sitemap URLs listed in the site's robots.txt."""
        return self._robots_for(url).sitemaps

    def get(self, url, accept="text/html,application/xhtml+xml,application/xml,text/xml;q=0.9,*/*;q=0.8"):
        """Fetch one URL if robots.txt allows it. Return None on any error."""
        if not self.allowed(url):
            return None
        data = self._get(url, accept)
        if data is None or not 200 <= data["status"] < 300:
            return None
        return data


class _FeedLinkParser(HTMLParser):
    """Find <link rel="alternate" type="application/rss+xml"> style feed links."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.feeds = []

    def handle_starttag(self, tag, attrs):
        if tag != "link":
            return
        attrs = {key.lower(): (value or "") for key, value in attrs}
        rel = attrs.get("rel", "").lower().split()
        kind = attrs.get("type", "").lower()
        if "alternate" in rel and ("rss" in kind or "atom" in kind) and attrs.get("href"):
            self.feeds.append(attrs["href"])


def _local_name(tag):
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _parse_xml(text):
    """Parse XML safely. Bad or empty XML returns None."""
    try:
        return ET.fromstring((text or "").strip())
    except (ET.ParseError, ValueError):
        return None


def extract_links(html_text, base_url):
    """Return article links from one HTML page as clean absolute URLs."""
    parser = page_parser.PageExtractor()
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception:
        pass
    links = []
    for raw in parser.links:
        url = normalize_url(raw, base_url)
        if url and url not in links and is_article_url(url):
            links.append(url)
    return links


def feed_links(html_text, base_url):
    """Return RSS/Atom feed URLs announced in an HTML page head."""
    parser = _FeedLinkParser()
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception:
        pass
    links = []
    for raw in parser.feeds:
        url = normalize_url(raw, base_url, html_only=False)
        if url and url not in links:
            links.append(url)
    return links


def parse_sitemap(xml_text, base_url=""):
    """Return (page_urls, sitemap_urls) from a sitemap or sitemap index."""
    pages = []
    sitemaps = []
    root = _parse_xml(xml_text)
    if root is None:
        return pages, sitemaps
    for elem in root.iter():
        if _local_name(elem.tag) != "loc" or not elem.text:
            continue
        loc = elem.text.strip()
        if not loc:
            continue
        if base_url:
            loc = urllib.parse.urljoin(base_url, loc)
        if loc.lower().endswith(".xml"):
            sitemaps.append(loc)
        else:
            pages.append(loc)
    return pages, sitemaps


def parse_feed(xml_text, base_url=""):
    """Return entry URLs from an RSS or Atom feed. Bad XML gives an empty list."""
    urls = []
    root = _parse_xml(xml_text)
    if root is None:
        return urls
    for elem in root.iter():
        if _local_name(elem.tag) != "link":
            continue
        rel = (elem.get("rel") or "alternate").lower()
        href = (elem.get("href") or elem.text or "").strip()
        if not href or rel != "alternate":
            continue
        if base_url:
            href = urllib.parse.urljoin(base_url, href)
        urls.append(href)
    return urls


def seed_site_candidates(fetcher, seeds, max_sites=DEFAULT_MAX_SEED_PAGES, max_per_site=60,
                         time_budget=DEFAULT_SEED_TIME_BUDGET):
    """Discover URLs from seed sites: sitemaps, RSS/Atom feeds and page links.

    Returns one list: external links first (so new domains grow the list), then
    same-site links, sitemap pages and feed entries. One fetcher is reused so
    the robots.txt cache and the per-host delay apply to every request.

    `time_budget` is the total seconds for all seed sites (0 or None = no
    limit). When it runs out, the worker stops fetching and returns what it has.
    """
    deadline = time.monotonic() + float(time_budget) if time_budget and time_budget > 0 else None

    def out_of_time():
        return deadline is not None and time.monotonic() >= deadline

    seed_hosts = set()
    representatives = []
    seen_hosts = set()
    for seed in seeds:
        host = (urllib.parse.urlsplit(seed).hostname or "").lower()
        if not host:
            continue
        seed_hosts.add(host.removeprefix("www."))
        if host not in seen_hosts and len(representatives) < max(1, max_sites):
            seen_hosts.add(host)
            representatives.append(seed)

    external = []
    internal = []
    sitemap_pages = []
    feed_pages = []

    for seed in representatives:
        if out_of_time():
            break
        parts = urllib.parse.urlsplit(seed)
        base = parts.scheme.lower() + "://" + parts.netloc

        page = fetcher.get(seed)
        if out_of_time():
            break
        page_html = page["text"] if page and "html" in page.get("content_type", "") else ""
        if page_html:
            for link in extract_links(page_html, page.get("url") or seed):
                link_host = (urllib.parse.urlsplit(link).hostname or "").lower().removeprefix("www.")
                (internal if link_host in seed_hosts else external).append(link)

        # Sitemaps: robots.txt "Sitemap:" lines, then common paths.
        sitemap_queue = fetcher.sitemaps_for(seed)[:2] + [base + path for path in SITEMAP_PATHS]
        seen_maps = set()
        docs_left = 4
        while sitemap_queue and docs_left > 0 and len(sitemap_pages) < max_per_site:
            if out_of_time():
                break
            target = normalize_url(sitemap_queue.pop(0), html_only=False)
            if not target or target in seen_maps or not fetcher.allowed(target):
                continue
            seen_maps.add(target)
            data = fetcher.get(target, accept=XML_ACCEPT)
            docs_left -= 1
            if not data:
                continue
            pages, maps = parse_sitemap(data["text"], data.get("url") or target)
            for link in pages:
                link = normalize_url(link)
                if link and is_article_url(link):
                    sitemap_pages.append(link)
            sitemap_queue.extend(maps[:3])

        # RSS/Atom: feed links in the page head, then common paths.
        feed_targets = (feed_links(page_html, base) if page_html else []) + [base + path for path in FEED_PATHS]
        seen_feeds = set()
        feeds_left = 2
        for target in feed_targets:
            if feeds_left <= 0 or len(feed_pages) >= max_per_site or out_of_time():
                break
            target = normalize_url(target, html_only=False)
            if not target or target in seen_feeds or not fetcher.allowed(target):
                continue
            seen_feeds.add(target)
            data = fetcher.get(target, accept=FEED_ACCEPT)
            feeds_left -= 1
            if not data:
                continue
            for link in parse_feed(data["text"], data.get("url") or target):
                link = normalize_url(link)
                if link and is_article_url(link):
                    feed_pages.append(link)

    return external + internal + sitemap_pages + feed_pages


def read_seed_entries(path):
    """Return (url, source) pairs from seeds.txt.

    Lines inside an "# Auto-discovered seeds" block get source `auto`; all
    other lines get `manual`. An auto block ends at a blank line or at any
    other comment line (a clear marker, e.g. `# ---- Manual seeds ----`).
    """
    entries = []
    auto = False
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                auto = False
                continue
            if line.startswith("#"):
                auto = line.lower().startswith("# auto-discovered seeds")
                continue
            entries.append((line, "auto" if auto else "manual"))
    except FileNotFoundError:
        pass
    return entries


def read_seeds(path):
    return [url for url, _source in read_seed_entries(path)]


def load_index_urls(path):
    if not path:
        return set()
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return set()
    urls = set()
    for doc in data.get("docs", []) if isinstance(data, dict) else []:
        if isinstance(doc, dict):
            url = normalize_url(doc.get("url"))
            if url:
                urls.add(url)
    return urls


def interleave(groups):
    ordered = []
    queues = {source: list(values or []) for source, values in (groups or {}).items()}
    while any(queues.values()):
        for source in list(queues):
            if queues[source]:
                ordered.append((queues[source].pop(0), source))
    return ordered


def collect_candidates(fetchers):
    groups = {}
    for source, loader in (fetchers or {}).items():
        try:
            values = loader()
            cleaned = []
            for value in values or []:
                url = normalize_url(value)
                if url and is_article_url(url):
                    cleaned.append(url)
            groups[source] = cleaned
        except Exception as exc:  # Keep other sources working.
            print("Seed source failed: " + source + ": " + type(exc).__name__, file=sys.stderr)
            groups[source] = []
    return groups


def domain_of(url):
    return urllib.parse.urlsplit(url).netloc.lower()


def discover_seeds(
    seeds_path=DEFAULT_SEEDS,
    index_path=DEFAULT_INDEX,
    fetchers=None,
    limit=20,
    max_per_domain=3,
    dry_run=False,
    now=None,
    db_path=None,
    delay=DEFAULT_DELAY,
    max_seed_pages=DEFAULT_MAX_SEED_PAGES,
    seed_time_budget=DEFAULT_SEED_TIME_BUDGET,
    geo="US",
    gemini_query=None,
):
    """Return the list of seed URLs added (or that would be added when dry).

    A URL is skipped when it is already in seeds.txt, already in the index,
    or already in the SQLite frontier (UNIQUE constraint). The per-domain
    quota counts auto rows already in the frontier, so one site cannot flood
    the queue over many runs.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    entries = read_seed_entries(seeds_path)
    existing_urls = [url for url, _source in entries]
    normalized = [(normalize_url(url), source) for url, source in entries]
    normalized = [(url, source) for url, source in normalized if url]
    existing_keys = {url for url, _source in normalized}
    indexed_keys = load_index_urls(index_path)

    frontier = Frontier(db_path) if (db_path and not dry_run) else None
    domain_counts = {}
    try:
        if frontier is not None:
            frontier.sync_existing(normalized)
            existing_keys.update(frontier.all_urls())
            domain_counts = frontier.auto_domain_counts()

        if fetchers is None:
            fetchers = default_fetchers(
                geo=geo,
                now=now,
                seeds=existing_urls if max_seed_pages else None,
                delay=delay,
                max_seed_pages=max_seed_pages,
                seed_time_budget=seed_time_budget,
                gemini_query=gemini_query,
            )

        groups = collect_candidates(fetchers)
        candidates = []
        seen = set()

        for url, _source in interleave(groups):
            if not is_article_url(url):
                continue
            if url in seen or url in existing_keys or url in indexed_keys:
                continue
            seen.add(url)
            domain = domain_of(url)
            if domain_counts.get(domain, 0) >= max_per_domain:
                continue
            domain_counts[domain] = domain_counts.get(domain, 0) + 1
            candidates.append(url)
            if len(candidates) >= limit:
                break

        if candidates and not dry_run:
            path = Path(seeds_path)
            text = path.read_text(encoding="utf-8") if path.exists() else ""
            if text and not text.endswith("\n"):
                text += "\n"
            stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            text += "\n# Auto-discovered seeds (" + stamp + ")\n"
            # End the block with a blank line so later manual edits are tagged manual.
            text += "\n".join(candidates) + "\n\n"
            path.write_text(text, encoding="utf-8")

            if frontier is not None:
                for url in candidates:
                    frontier.add(url, source="auto", discovered_from="seed_worker")

        if frontier is not None:
            stats = frontier.stats()
            print(
                "Frontier: " + str(stats["manual"]) + " manual, "
                + str(stats["auto"]) + " auto URLs.",
                file=sys.stderr,
            )
    finally:
        if frontier is not None:
            frontier.close()

    return candidates


def fetch_hackernews_urls(limit=20):
    ids = fetch_json(HACKERNEWS_TOP_URL)
    urls = []
    for story_id in (ids if isinstance(ids, list) else [])[: limit * 2]:
        try:
            item = fetch_json(HACKERNEWS_ITEM_URL.format(story_id=story_id))
        except Exception:
            continue
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not url:
            url = "https://news.ycombinator.com/item?id=" + str(story_id)
        url = normalize_url(url)
        if url and is_article_url(url):
            urls.append(url)
        if len(urls) >= limit:
            break
    return urls


def fetch_wikipedia_urls(limit=20, now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    yesterday = (now.astimezone(timezone.utc) - timedelta(days=1)).strftime("%Y/%m/%d")
    payload = fetch_json(WIKIPEDIA_TOP_URL.format(day=yesterday))
    items = payload.get("items") if isinstance(payload, dict) else None
    articles = []
    if isinstance(items, list) and items and isinstance(items[0], dict):
        articles = items[0].get("articles") or []
    urls = []
    for article in articles:
        if not isinstance(article, dict):
            continue
        title = str(article.get("article") or article.get("title") or "").strip()
        if not title:
            continue
        low = title.lower()
        if low == "main_page" or low.startswith(("special:", "wikipedia:", "file:", "portal:", "help:", "talk:")):
            continue
        page = title.replace(" ", "_")
        url = normalize_url("https://en.wikipedia.org/wiki/" + urllib.parse.quote(page, safe="/"))
        if url and is_article_url(url):
            urls.append(url)
        if len(urls) >= limit:
            break
    return urls


def fetch_reddit_urls(limit=20):
    payload = fetch_json(REDDIT_TOP_URL, {"Accept": "application/json"})
    children = []
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, dict):
            children = data.get("children") or []
    urls = []
    for child in children:
        if not isinstance(child, dict):
            continue
        data = child.get("data")
        if not isinstance(data, dict):
            continue
        url = data.get("url")
        if not url:
            permalink = data.get("permalink")
            if permalink:
                url = "https://www.reddit.com" + str(permalink)
        url = normalize_url(url)
        if url and is_article_url(url):
            urls.append(url)
        if len(urls) >= limit:
            break
    return urls


def fetch_newsapi_urls(limit=20, geo="US"):
    key = os.environ.get("NEWSAPI_KEY", "").strip()
    if not key:
        return []
    country = geo.lower() if re.fullmatch(r"[a-z]{2}", geo.lower()) else "us"
    payload = fetch_json(NEWSAPI_TOP_URL.format(country=country), {"X-Api-Key": key})
    urls = []
    for article in (payload.get("articles") if isinstance(payload, dict) else []) or []:
        if not isinstance(article, dict):
            continue
        url = normalize_url(article.get("url"))
        if url and is_article_url(url):
            urls.append(url)
        if len(urls) >= limit:
            break
    return urls


def fetch_mastodon_urls(limit=20):
    payload = fetch_json(MASTODON_STATUSES_URL)
    items = payload if isinstance(payload, list) else []
    urls = []
    for item in items:
        if not isinstance(item, dict):
            continue
        url = normalize_url(item.get("url") or item.get("uri"))
        if url and is_article_url(url):
            urls.append(url)
        content = str(item.get("content") or "")
        for href in re.findall(r'href="([^"]+)"', content):
            url = normalize_url(href)
            if url and is_article_url(url):
                urls.append(url)
        if len(urls) >= limit:
            break
    return urls


def default_gemini_query(path=None):
    """Build a Gemini search query from the top trending.json topics."""
    path = Path(path) if path else ROOT / "trending.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return DEFAULT_GEMINI_QUERY
    topics = []
    items = data.get("topics") if isinstance(data, dict) else []
    for item in items or []:
        if isinstance(item, dict):
            label = str(item.get("label") or item.get("query") or "").strip()
        elif isinstance(item, str):
            label = item.strip()
        else:
            label = ""
        if label and label not in topics:
            topics.append(label)
        if len(topics) >= 5:
            break
    if not topics:
        return DEFAULT_GEMINI_QUERY
    return "Latest news and background about: " + ", ".join(topics)


def resolve_grounding_url(url):
    """Follow a Gemini grounding redirect to the publisher URL. Return "" on failure."""
    url = normalize_url(url)
    if not url:
        return ""
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host != GROUNDING_REDIRECT_HOST and "grounding-api-redirect" not in url:
        return url
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    })
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            final = response.geturl()
    except Exception:
        return ""
    return normalize_url(final)


def fetch_gemini_urls(limit=20, query=None, resolve_redirects=True):
    """Find article URLs from Google Search grounding in Gemini."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return []
    model = os.environ.get("GEMINI_SEARCH_MODEL", "").strip() or GEMINI_SEARCH_DEFAULT_MODEL
    prompt_query = str(query or "").strip() or default_gemini_query()
    body = {
        "model": model,
        "input": (
            f"Provide a concise, neutral summary for the search query: '{prompt_query}'. "
            "Focus on key facts from Wikipedia and major news outlets."
        ),
        "tools": [{"type": "google_search"}],
    }
    request = urllib.request.Request(
        GEMINI_INTERACTIONS_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": key, "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=GEMINI_TIMEOUT) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Response is too large.")
    payload = json.loads(raw.decode("utf-8", "replace"))
    steps = payload.get("steps") if isinstance(payload, dict) else None
    urls = []
    seen = set()
    for step in steps or []:
        if not isinstance(step, dict) or step.get("type") != "model_output":
            continue
        for block in step.get("content") or []:
            if not isinstance(block, dict) or block.get("type") != "text":
                continue
            for annotation in block.get("annotations") or []:
                if not isinstance(annotation, dict) or annotation.get("type") != "url_citation":
                    continue
                url = str(annotation.get("url") or "").strip()
                if not url:
                    continue
                url = resolve_grounding_url(url) if resolve_redirects else normalize_url(url)
                if not url or url in seen or not is_article_url(url):
                    continue
                seen.add(url)
                urls.append(url)
                if len(urls) >= limit:
                    break
            if len(urls) >= limit:
                break
        if len(urls) >= limit:
            break
    return urls


def default_fetchers(geo="US", now=None, seeds=None, delay=DEFAULT_DELAY,
                     max_seed_pages=DEFAULT_MAX_SEED_PAGES,
                     seed_time_budget=DEFAULT_SEED_TIME_BUDGET,
                     gemini_query=None):
    now = now or datetime.now(timezone.utc)
    groups = {}

    if seeds:
        polite = Fetcher(delay=delay)
        groups["seed_sites"] = lambda: seed_site_candidates(
            polite, seeds, max_seed_pages, time_budget=seed_time_budget
        )

    groups.update({
        "hackernews": lambda: fetch_hackernews_urls(),
        "wikipedia": lambda: fetch_wikipedia_urls(now=now),
        "reddit": fetch_reddit_urls,
        "newsapi": lambda: fetch_newsapi_urls(geo=geo),
        "mastodon": fetch_mastodon_urls,
        "gemini": lambda: fetch_gemini_urls(query=gemini_query),
    })
    return groups


def load_env_file():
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


def main(argv=None):
    load_env_file()
    parser = argparse.ArgumentParser(description="Discover new Prism seed URLs.")
    parser.add_argument("--seeds", default=str(DEFAULT_SEEDS), help="Path to seeds.txt.")
    parser.add_argument("--index", default=str(DEFAULT_INDEX), help="Path to prism-index.json.")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="Path to the SQLite frontier.")
    parser.add_argument("--limit", type=int, default=20, help="Maximum URLs to add.")
    parser.add_argument("--max-per-domain", type=int, default=3, help="Maximum URLs per domain.")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY,
                        help="Minimum seconds between requests to one host.")
    parser.add_argument("--max-seed-pages", type=int, default=DEFAULT_MAX_SEED_PAGES,
                        help="Seed sites to scan for sitemaps, feeds and links (0 = off).")
    parser.add_argument("--seed-time-budget", type=float, default=DEFAULT_SEED_TIME_BUDGET,
                        help="Total seconds for seed-site discovery (0 = no limit).")
    parser.add_argument("--geo", default=os.environ.get("TRENDS_GEO", "US"), help="Country code for NewsAPI.")
    parser.add_argument("--gemini-query", default=None,
                        help="Query for the Gemini Google Search grounding source (default: trending.json topics).")
    parser.add_argument("--dry-run", action="store_true", help="Print URLs without writing files.")
    parser.add_argument("--loop", action="store_true", help="Keep running and repeat the discovery.")
    parser.add_argument("--interval", type=float, default=3600.0,
                        help="Seconds to wait between --loop runs.")
    parser.add_argument("--max-runs", type=int, default=0,
                        help="Stop --loop after this many runs (0 = forever).")
    args = parser.parse_args(argv)

    def run_once():
        added = discover_seeds(
            seeds_path=args.seeds,
            index_path=args.index,
            fetchers=None,
            limit=max(1, args.limit),
            max_per_domain=max(1, args.max_per_domain),
            dry_run=args.dry_run,
            db_path=args.db,
            delay=args.delay,
            max_seed_pages=max(0, args.max_seed_pages),
            seed_time_budget=max(0.0, args.seed_time_budget),
            geo=args.geo.strip().upper() or "US",
            gemini_query=args.gemini_query,
        )
        print("Added " + str(len(added)) + " seed URL(s)." + (" (dry run)" if args.dry_run else ""))
        for url in added:
            print(url)
        return added

    if not args.loop:
        run_once()
        return 0

    runs = 0
    while True:
        try:
            run_once()
        except Exception as exc:  # A failed run must not stop the loop.
            print("Discovery run failed: " + type(exc).__name__ + ": " + str(exc), file=sys.stderr)
        runs += 1
        if args.max_runs and runs >= args.max_runs:
            return 0
        time.sleep(max(1.0, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
