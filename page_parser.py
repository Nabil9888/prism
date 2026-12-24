"""HTML page parser: readable text, metadata, canonical URLs and links.

Removes boilerplate (menus, headers, footers, tables, scripts) and prefers the
main article area when a page has one. Used by the crawler and the indexer.
"""
from __future__ import annotations

import re
import urllib.parse
from datetime import datetime, timezone
from html.parser import HTMLParser

MAX_DESCRIPTION = 500
MAX_TEXT = 1600
MAX_LINKS = 200

SKIP_TAGS = {
    "script", "style", "noscript", "svg", "nav", "header", "footer", "form", "aside",
    "template", "iframe", "table", "figure", "sup", "button", "select", "canvas", "dialog",
}
SKIP_CLASS = re.compile(
    r"infobox|navbox|sidebar|hatnote|mw-editsection|reflist|reference|metadata|catlinks|"
    r"printfooter|noprint|ambox|vertical-navbox|breadcrumb|cookie|advert|siteSub|shortdescription|"
    r"(?:^|[-_ ])menu(?:$|[-_ ])|navigation|toolbar",
    re.I,
)
# div/section are blocks too: modern pages keep their prose in <div> rather
# than <p>, and loose text before a nested block must not be discarded.
BLOCK_TAGS = {"p", "li", "h1", "h2", "h3", "h4", "blockquote", "dd", "div", "section"}
MAIN_TAGS = {"main", "article"}
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
SKIP_EXTENSIONS = re.compile(
    r"\.(?:jpg|jpeg|png|gif|svg|webp|ico|pdf|zip|gz|tar|7z|rar|iso|mp3|mp4|avi|mov|webm|ogg|wav|woff2?|ttf|"
    r"exe|dmg|msi|apk|docx?|xlsx?|pptx?|css|js|json|xml|rss|atom)$", re.I)
TITLE_SUFFIX = re.compile(r"\s*[-|–—]\s*(?:Wikipedia|MDN Web Docs|MDN|Python documentation|Python Software Foundation)\s*$", re.I)
CITATION_RE = re.compile(r"\[\d+\]|\[note \d+\]|\[citation needed\]|\[edit\]|\[[a-z]\]", re.I)
TRACKING_PARAMS = re.compile(r"^(?:utm_[a-z]+|fbclid|gclid|mc_cid|mc_eid|ref_src|igshid)$", re.I)
PATH_SAFE = "/:@!$&'()*+,;=-._~"
PATH_ESCAPE = re.compile(r"%([0-9A-Fa-f]{2})")


class PageExtractor(HTMLParser):
    """Pull title, description, readable paragraphs and links from HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.og_title = ""
        self.description = ""
        self.published = ""
        self.robots = ""
        self.canonical = ""
        self.language = ""
        self.site_name = ""
        self.favicon = ""
        self.headings: list[str] = []
        self.ldjson_blocks: list[str] = []
        self.parts: list[str] = []
        self.main_parts: list[str] = []
        self.links: list[str] = []
        self._skip_depth = 0
        self._main_depth = 0
        self._in_title = False
        self._heading_tag = ""
        self._heading_buf: list[str] = []
        self._in_ldjson = False
        self._ldjson_buf: list[str] = []
        self._buf: list[str] = []

    def _set_published(self, content: str) -> None:
        match = re.match(r"(\d{4}-\d{2}-\d{2})", content or "")
        if match and not self.published:
            self.published = match.group(1)

    def _flush_buf(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        if len(text) > 25:
            self.parts.append(text)
            if self._main_depth > 0:
                self.main_parts.append(text)
        self._buf = []

    def handle_starttag(self, tag: str, attrs) -> None:
        attrs = dict(attrs)
        if tag == "html" and not self.language:
            self.language = (attrs.get("lang") or "").strip()
        if tag == "meta":
            name = (attrs.get("name") or attrs.get("property") or attrs.get("itemprop") or "").lower()
            content = (attrs.get("content") or attrs.get("datetime") or "").strip()
            if name == "description" and content:
                self.description = content
            elif name in {"og:description", "twitter:description"} and content and not self.description:
                self.description = content
            elif name == "og:title" and content:
                self.og_title = content
            elif name in {"article:published_time", "datepublished", "date"} and content:
                self._set_published(content)
            elif name == "robots" and content:
                self.robots = content
            if name in {"og:site_name", "application-name"} and content and not self.site_name:
                self.site_name = content
            if name in {"content-language", "og:locale"} and content and not self.language:
                self.language = content
        if tag == "link":
            rel = (attrs.get("rel") or "").lower().split()
            if "canonical" in rel and attrs.get("href") and not self.canonical:
                self.canonical = (attrs.get("href") or "").strip()
            if any(token in rel for token in ("icon", "apple-touch-icon", "apple-touch-icon-precomposed")) \
                    and attrs.get("href") and not self.favicon:
                self.favicon = (attrs.get("href") or "").strip()
        if tag == "script" and "ld+json" in (attrs.get("type") or "").lower():
            self._in_ldjson = True
            self._ldjson_buf = []
        if tag == "time" and attrs.get("datetime"):
            self._set_published(attrs["datetime"])
        if tag == "title":
            self._in_title = True
        if tag == "a" and attrs.get("href"):
            rel = (attrs.get("rel") or "").lower()
            if "nofollow" not in rel.split() and "ugc" not in rel.split():
                self.links.append(attrs["href"])
        if self._skip_depth:
            if tag not in VOID_TAGS:
                self._skip_depth += 1
            return
        marker = (attrs.get("class") or "") + " " + (attrs.get("id") or "")
        # Never skip the document root or its containers because their class
        # names (e.g. Wikipedia's vector-feature-*-menu-*) mention menus.
        if tag not in {"html", "head", "body"} and (tag in SKIP_TAGS or SKIP_CLASS.search(marker)):
            self._skip_depth = 1
            return
        if tag in MAIN_TAGS:
            self._main_depth += 1
        if tag in {"h1", "h2"}:
            self._heading_tag = tag
            self._heading_buf = []
        if tag in BLOCK_TAGS:
            # Flush loose text gathered before this block (e.g. in a <div>
            # before a nested <p>) instead of throwing it away.
            self._flush_buf()

    def handle_startendtag(self, tag: str, attrs) -> None:
        if tag in {"meta", "link"}:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag == "script" and self._in_ldjson:
            self._in_ldjson = False
            block = "".join(getattr(self, "_ldjson_buf", [])).strip()
            if block:
                self.ldjson_blocks.append(block)
        if self._skip_depth:
            if tag not in VOID_TAGS:
                self._skip_depth -= 1
            return
        if tag in {"h1", "h2"} and self._heading_tag == tag:
            text = re.sub(r"\s+", " ", "".join(self._heading_buf)).strip()
            if len(text) > 2:
                self.headings.append(text)
            self._heading_tag = ""
            self._heading_buf = []
        if tag in MAIN_TAGS and self._main_depth > 0:
            self._main_depth -= 1
        if tag in BLOCK_TAGS:
            self._flush_buf()

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if self._in_ldjson:
            self._ldjson_buf.append(data)
            return
        if not self._skip_depth:
            self._buf.append(data)
            if self._heading_tag:
                self._heading_buf.append(data)


def _jsonld_fields(blocks: list[str]) -> dict:
    """Best-effort headline/description/date from schema.org JSON-LD blocks."""
    import json as _json

    found: dict = {}

    def visit(node) -> None:
        if found.get("description") and found.get("published"):
            return
        if isinstance(node, list):
            for item in node:
                visit(item)
        elif isinstance(node, dict):
            graph = node.get("@graph")
            if isinstance(graph, list):
                for item in graph:
                    visit(item)
            name = node.get("headline") or node.get("name")
            if isinstance(name, str) and name.strip() and "title" not in found:
                found["title"] = name.strip()
            for key in ("description", "articleBody"):
                value = node.get(key)
                if isinstance(value, str) and value.strip() and key not in found:
                    found[key] = value.strip()
            for key in ("datePublished", "dateCreated"):
                value = node.get(key)
                if isinstance(value, str) and re.match(r"\d{4}-\d{2}-\d{2}", value) and "published" not in found:
                    found["published"] = value[:10]

    for block in blocks[:5]:
        try:
            visit(_json.loads(block))
        except Exception:
            continue
    return found


def clean_text(value: str) -> str:
    text = CITATION_RE.sub("", value or "")
    return re.sub(r"\s+", " ", text).strip()


def trim_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    boundary = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if boundary >= limit * 0.6:
        return cut[:boundary + 1].strip()
    return cut.rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def canonicalize_url(raw: str, base: str | None = None) -> str | None:
    """Resolve a URL, lower-case the host, sort query keys and drop tracking noise."""
    try:
        url = urllib.parse.urljoin(base, raw) if base else raw
        parts = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"} or not parts.hostname:
        return None
    if SKIP_EXTENSIONS.search(parts.path):
        return None
    host = parts.hostname.lower().rstrip(".")
    try:
        netloc_host = host.encode("idna").decode("ascii")
    except UnicodeError:
        netloc_host = host
    port = parts.port
    netloc = netloc_host if port in {None, 80, 443} else f"{netloc_host}:{port}"
    path = parts.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    path = urllib.parse.quote(path, safe=PATH_SAFE + "%")
    # Normalize escapes of path-safe characters: C%2B%2B and C++ are the same page.
    path = PATH_ESCAPE.sub(
        lambda match: chr(int(match.group(1), 16)) if chr(int(match.group(1), 16)) in PATH_SAFE else "%" + match.group(1).upper(),
        path,
    )
    query_pairs = []
    for key, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=True):
        if key.lower().startswith("utm_") or TRACKING_PARAMS.match(key):
            continue
        query_pairs.append((key, value))
    query_pairs.sort()
    return urllib.parse.urlunsplit((scheme, netloc, path, urllib.parse.urlencode(query_pairs), ""))


def _skip_link(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    path = parts.path
    if parts.hostname and parts.hostname.endswith("wikipedia.org"):
        if not path.startswith("/wiki/") or ":" in path[len("/wiki/"):]:
            return True
        if path in {"/wiki/Main_Page"} or "(disambiguation)" in path:
            return True
    return False


def extract_doc(html_text: str, url: str, base_url: str | None = None) -> dict | None:
    """Parse one HTML page. Returns None when the page has no usable text."""
    parser = PageExtractor()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        pass
    ld = _jsonld_fields(parser.ldjson_blocks)
    title = clean_text(parser.og_title or parser.title or ld.get("title", ""))
    title = TITLE_SUFFIX.sub("", title).strip()
    if not title:
        return None
    if not parser.published and ld.get("published"):
        parser.published = ld["published"]
    main_text = clean_text(" ".join(parser.main_parts))
    body = main_text if len(main_text) >= 160 else clean_text(" ".join(parser.parts))
    description = clean_text(parser.description)
    if len(description) < 40 and ld.get("description"):
        description = clean_text(ld["description"])
    if len(description) < 40:
        sentences = re.split(r"(?<=[.!?])\s+", body)
        description = " ".join(sentences[:2]).strip()
    if len(body) < 120 and len(description) < 60:
        return None
    description = trim_text(description, MAX_DESCRIPTION)
    body = trim_text(body, MAX_TEXT)
    headings_seen: list[str] = []
    for heading in parser.headings:
        cleaned = clean_text(heading)
        if cleaned and cleaned.lower() != title.lower() and cleaned not in headings_seen:
            headings_seen.append(cleaned)
    headings = " ".join(headings_seen)[:400]
    host = (urllib.parse.urlsplit(url).hostname or "").lower().removeprefix("www.")
    links: list[str] = []
    for raw in parser.links:
        target = canonicalize_url(raw, url)
        if not target or target == url or target in links:
            continue
        if _skip_link(target):
            continue
        links.append(target)
        if len(links) >= MAX_LINKS:
            break
    canonical = canonicalize_url(parser.canonical, url) if parser.canonical else ""
    language = ""
    language_match = re.match(r"[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})*", parser.language.strip())
    if language_match:
        language = language_match.group(0).replace("_", "-").lower()
    site_name = clean_text(parser.site_name)[:100]
    favicon = ""
    if parser.favicon:
        try:
            favicon_url = urllib.parse.urljoin(url, parser.favicon.strip())
            favicon_parts = urllib.parse.urlsplit(favicon_url)
            if favicon_parts.scheme in {"http", "https"} and favicon_parts.hostname:
                favicon = urllib.parse.urlunsplit(
                    (favicon_parts.scheme, favicon_parts.netloc, favicon_parts.path, favicon_parts.query, "")
                )[:500]
        except ValueError:
            favicon = ""
    return {
        "url": url,
        "domain": host,
        "title": title[:300],
        "description": description,
        "text": body,
        "headings": headings,
        "published": parser.published,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "provider": "Prism Index",
        "robots": parser.robots,
        "canonical": canonical or "",
        "links": links,
        "language": language,
        "site_name": site_name,
        "favicon": favicon,
    }
