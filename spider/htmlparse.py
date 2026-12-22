"""HTML and sitemap parsing on top of html.parser."""
from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin
from xml.etree import ElementTree

from .textutil import clean_text

SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "canvas"}
XML_TYPES = {"application/xml", "text/xml", "application/rss+xml", "application/atom+xml"}


@dataclass
class ParsedPage:
    title: str = ""
    description: str = ""
    text: str = ""
    links: list[tuple[str, bool]] = field(default_factory=list)
    canonical: str | None = None
    noindex: bool = False
    nofollow_all: bool = False


class _Extractor(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self.links: list[tuple[str, bool]] = []
        self.description = ""
        self.canonical: str | None = None
        self.noindex = False
        self.nofollow_all = False
        self._in_title = False
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in SKIP_TAGS:
            self._skip += 1
            return
        if self._skip:
            return
        values = {key.lower(): (value or "") for key, value in attrs}
        if tag == "title":
            self._in_title = True
        elif tag == "base":
            href = values.get("href")
            if href:
                self.base_url = urljoin(self.base_url, href)
        elif tag == "meta":
            name = values.get("name", "").strip().lower()
            content = values.get("content", "")
            if name == "description":
                if content and not self.description:
                    self.description = content
            elif name in ("robots", "googlebot"):
                tokens = {part.strip().lower() for part in content.split(",")}
                if "noindex" in tokens or "none" in tokens:
                    self.noindex = True
                if "nofollow" in tokens or "none" in tokens:
                    self.nofollow_all = True
        elif tag == "link":
            rels = values.get("rel", "").lower().split()
            href = values.get("href")
            if href and "canonical" in rels and self.canonical is None:
                self.canonical = urljoin(self.base_url, href)
        elif tag in ("a", "area"):
            href = values.get("href")
            if href:
                rels = values.get("rel", "").lower().split()
                try:
                    target = urljoin(self.base_url, href)
                except ValueError:
                    target = ""
                if target.startswith(("http://", "https://")):
                    self.links.append((target, "nofollow" in rels))

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIP_TAGS:
            if self._skip > 0:
                self._skip -= 1
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        elif self._skip == 0:
            self.text_parts.append(data)


def parse_html(html: str, base_url: str) -> ParsedPage:
    extractor = _Extractor(base_url)
    try:
        extractor.feed(html)
        extractor.close()
    except Exception:
        pass
    return ParsedPage(
        title=clean_text(" ".join(extractor.title_parts))[:500],
        description=clean_text(extractor.description)[:1000],
        text=clean_text(" ".join(extractor.text_parts)),
        links=extractor.links,
        canonical=extractor.canonical,
        noindex=extractor.noindex,
        nofollow_all=extractor.nofollow_all,
    )


def parse_sitemap(body: bytes) -> tuple[list[str], bool] | None:
    """Return (urls, is_index) for a sitemap or sitemap index, or None."""
    try:
        root = ElementTree.fromstring(body)
    except ElementTree.ParseError:
        return None
    root_tag = root.tag.rsplit("}", 1)[-1].lower()
    if root_tag not in ("urlset", "sitemapindex"):
        return None
    urls: list[str] = []
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1].lower() == "loc" and element.text:
            value = element.text.strip()
            if value:
                urls.append(value)
    return urls, root_tag == "sitemapindex"
