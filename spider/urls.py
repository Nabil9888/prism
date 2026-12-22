"""URL normalization, tracking-parameter stripping and spider-trap checks."""
from __future__ import annotations

import posixpath
import re
from functools import lru_cache
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit

from .config import Config

TRACKING_PARAMS = {
    "fbclid", "gclid", "dclid", "msclkid", "yclid", "mc_cid", "mc_eid",
    "_ga", "_gl", "igshid", "twclid", "ref_src", "ref_url", "spm",
    "sessionid", "session_id", "phpsessid", "jsessionid", "aspsessionid",
}


def _is_tracking(name: str) -> bool:
    low = name.lower()
    return low.startswith("utm_") or low in TRACKING_PARAMS


def normalize(url: str, base: str | None = None) -> str | None:
    """Return a normalized absolute http(s) URL, or None if not crawlable."""
    if not url:
        return None
    if base:
        try:
            url = urljoin(base, url)
        except ValueError:
            return None
    url = url.strip()
    if not url:
        return None
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not hostname:
        return None
    try:
        host = hostname.encode("idna").decode("ascii").lower().rstrip(".")
    except UnicodeError:
        return None
    if not host:
        return None
    netloc = host
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    path = parts.path or "/"
    if "//" in path or "/." in path:
        trailing = path.endswith("/")
        path = re.sub(r"/{2,}", "/", path)
        path = posixpath.normpath(path)
        if not path.startswith("/"):
            path = "/" + path
        if trailing and path != "/" and not path.endswith("/"):
            path += "/"
    path = quote(path, safe="/%:@!$&'()*+,;=-._~")
    query = ""
    if parts.query:
        pairs = parse_qsl(parts.query, keep_blank_values=True)
        kept = sorted((k, v) for k, v in pairs if not _is_tracking(k))
        query = urlencode(kept, doseq=True)
    out = f"{scheme}://{netloc}{path}"
    if query:
        out += "?" + query
    return out


def origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


@lru_cache(maxsize=16)
def _compiled(patterns: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(pattern, re.IGNORECASE) for pattern in patterns)


def is_trap(url: str, cfg: Config) -> bool:
    if len(url) > cfg.max_url_length:
        return True
    parts = urlsplit(url)
    if sum(1 for _ in parse_qsl(parts.query, keep_blank_values=True)) > cfg.max_query_params:
        return True
    for pattern in _compiled(tuple(cfg.deny_patterns)):
        if pattern.search(url):
            return True
    segments = [s for s in parts.path.split("/") if s]
    run = 1
    for index in range(1, len(segments)):
        run = run + 1 if segments[index] == segments[index - 1] else 1
        if run >= 5:
            return True
    return False
