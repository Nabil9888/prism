#!/usr/bin/env python3
"""Small, self-hosted web crawler and full-text search service for Prism.

It stays within one seed host per crawl, obeys robots.txt, limits crawl depth,
page count and payload size, and rejects non-public IP targets to avoid SSRF.
"""
from __future__ import annotations

import hashlib
import html
import ipaddress
import json
import os
import re
import socket
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.robotparser
import urllib.request
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("PRISM_DB_PATH", ROOT / "prism.db"))
USER_AGENT = "PrismResearchBot/1.0 (+local research index; robots.txt respected)"
MAX_BYTES = 1_500_000
MAX_TEXT = 100_000
MAX_PAGES = 1_000
MAX_DEPTH = 5
MAX_ACTIVE_CRAWLS = 2
CRAWL_DELAY = 1.0
FETCH_TIMEOUT = 8
BLOCKED_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico", ".mp4", ".mp3", ".zip", ".gz", ".pdf", ".woff", ".woff2", ".css", ".js")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


@contextmanager
def database():
    db = connect_db()
    try:
        with db:
            yield db
    finally:
        db.close()


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with database() as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY,
            url TEXT NOT NULL UNIQUE,
            domain TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL,
            published TEXT NOT NULL DEFAULT '',
            fetched_at TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            source_type TEXT NOT NULL DEFAULT 'unknown'
        )""")
        db.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS document_search USING fts5(
            title, description, content, content='documents', content_rowid='id',
            tokenize='unicode61 remove_diacritics 2'
        )""")
        db.executescript("""
        CREATE TRIGGER IF NOT EXISTS documents_ai AFTER INSERT ON documents BEGIN
          INSERT INTO document_search(rowid,title,description,content)
          VALUES(new.id,new.title,new.description,new.content);
        END;
        CREATE TRIGGER IF NOT EXISTS documents_ad AFTER DELETE ON documents BEGIN
          INSERT INTO document_search(document_search,rowid,title,description,content)
          VALUES('delete',old.id,old.title,old.description,old.content);
        END;
        CREATE TRIGGER IF NOT EXISTS documents_au AFTER UPDATE ON documents BEGIN
          INSERT INTO document_search(document_search,rowid,title,description,content)
          VALUES('delete',old.id,old.title,old.description,old.content);
          INSERT INTO document_search(rowid,title,description,content)
          VALUES(new.id,new.title,new.description,new.content);
        END;
        """)


def normalize_url(raw: str) -> str:
    raw = raw.strip()
    if len(raw) > 2048:
        raise ValueError("URL is too long (maximum 2,048 characters).")
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw
    parts = urllib.parse.urlsplit(raw)
    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError("Only HTTP and HTTPS pages can be indexed.")
    if not parts.hostname or parts.username or parts.password:
        raise ValueError("Enter a valid public website URL.")
    if parts.port not in (None, 80, 443):
        raise ValueError("Only standard HTTP and HTTPS ports are supported.")
    host = parts.hostname.encode("idna").decode("ascii").lower().rstrip(".")
    path = urllib.parse.quote(urllib.parse.unquote(parts.path or "/"), safe="/%:@!$&'()*+,;=-._~")
    params = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    params = [(key, value) for key, value in params if not key.lower().startswith("utm_") and key.lower() not in {"fbclid", "gclid", "mc_cid", "mc_eid"}]
    query = urllib.parse.urlencode(params, doseq=True)
    return urllib.parse.urlunsplit((parts.scheme.lower(), host, path, query, ""))


def ensure_public_host(url: str) -> None:
    host = urllib.parse.urlsplit(url).hostname
    if not host:
        raise ValueError("The URL has no hostname.")
    try:
        literal = ipaddress.ip_address(host)
        addresses = [literal]
    except ValueError:
        if host.lower() in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal", ".test")):
            raise ValueError("Private and local network addresses cannot be crawled.")
        try:
            addresses = [ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)]
        except socket.gaierror as exc:
            raise ValueError(f"Could not resolve {host}.") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("Private, local, and reserved network addresses cannot be crawled.")


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_host: str):
        super().__init__()
        self.allowed_host = allowed_host

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        checked = normalize_url(urllib.parse.urljoin(req.full_url, newurl))
        ensure_public_host(checked)
        if urllib.parse.urlsplit(checked).hostname != self.allowed_host:
            raise ValueError("Cross-site redirects are not followed; crawl the destination host as a new URL.")
        return super().redirect_request(req, fp, code, msg, headers, checked)


def safe_fetch(url: str, timeout: int = FETCH_TIMEOUT):
    normalized = normalize_url(url)
    ensure_public_host(normalized)
    allowed_host = urllib.parse.urlsplit(normalized).hostname or ""
    request = urllib.request.Request(normalized, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1"})
    opener = urllib.request.build_opener(SafeRedirect(allowed_host))
    return opener.open(request, timeout=timeout)


class PageParser(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "canvas", "iframe", "nav", "footer", "header", "form", "template"}
    BLOCK = {"article", "main", "section", "p", "div", "li", "h1", "h2", "h3", "h4", "br", "tr", "blockquote"}

    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.title_parts: list[str] = []
        self.description = ""
        self.published = ""
        self.links: list[str] = []
        self.text_parts: list[str] = []
        self.skip_depth = 0
        self.in_title = False
        self.canonical = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in self.SKIP:
            self.skip_depth += 1
        if tag == "title":
            self.in_title = True
        if tag == "meta":
            name = (attrs.get("name") or attrs.get("property") or "").lower()
            value = (attrs.get("content") or "").strip()
            if name in {"description", "og:description", "twitter:description"} and value and not self.description:
                self.description = value[:1000]
            if name in {"article:published_time", "date", "datepublished", "pubdate"} and value and not self.published:
                self.published = value[:50]
        if tag == "link" and "canonical" in (attrs.get("rel") or "").lower():
            self.canonical = urllib.parse.urljoin(self.base_url, attrs.get("href", ""))
        if tag == "a" and attrs.get("href"):
            target = urllib.parse.urljoin(self.base_url, attrs["href"])
            if target.startswith(("http://", "https://")):
                self.links.append(target)
        if tag in self.BLOCK and self.skip_depth == 0:
            self.text_parts.append(" ")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag in self.SKIP and self.skip_depth:
            self.skip_depth -= 1
        if tag in self.BLOCK and self.skip_depth == 0:
            self.text_parts.append(" ")

    def handle_data(self, data):
        cleaned = " ".join(data.split())
        if not cleaned:
            return
        if self.in_title:
            self.title_parts.append(cleaned)
        if self.skip_depth == 0:
            self.text_parts.append(cleaned)

    def result(self):
        title = " ".join(self.title_parts).strip()[:300] or urllib.parse.urlsplit(self.base_url).netloc
        text = re.sub(r"\s+", " ", html.unescape(" ".join(self.text_parts))).strip()[:MAX_TEXT]
        return {"title": title, "description": self.description, "content": text,
                "published": self.published, "links": self.links, "canonical": self.canonical}


def probable_source_type(url: str) -> str:
    """A visible, intentionally coarse host heuristic, not source verification."""
    host = urllib.parse.urlsplit(url).hostname or ""
    path = urllib.parse.urlsplit(url).path.lower()
    if host.endswith((".gov", ".gov.uk", ".edu", ".ac.uk", ".int")) or host in {
        "arxiv.org", "doi.org", "pubmed.ncbi.nlm.nih.gov", "clinicaltrials.gov", "data.gov"
    }:
        return "likely_primary"
    if any(part in path for part in ("/docs/", "/documentation", "/papers/", "/dataset")):
        return "possible_primary"
    return "unknown"


def same_host(url: str, host: str) -> bool:
    return urllib.parse.urlsplit(url).hostname == host


class CrawlManager:
    def __init__(self):
        self.lock = threading.Lock()
        self.jobs: dict[str, dict] = {}
        self.active_hosts: set[str] = set()
        self.host_locks: dict[str, threading.Lock] = {}
        self.last_host_request: dict[str, float] = {}
        self.robots_cache: dict[str, urllib.robotparser.RobotFileParser] = {}

    def _host_lock(self, host: str) -> threading.Lock:
        with self.lock:
            return self.host_locks.setdefault(host, threading.Lock())

    def _polite_call(self, url: str, callback):
        host = urllib.parse.urlsplit(url).hostname or ""
        lock = self._host_lock(host)
        with lock:
            with self.lock:
                last = self.last_host_request.get(host, 0.0)
            delay = CRAWL_DELAY - (time.monotonic() - last)
            if delay > 0:
                time.sleep(delay)
            try:
                return callback()
            finally:
                with self.lock:
                    self.last_host_request[host] = time.monotonic()

    def _robots_allowed(self, page_url: str) -> bool:
        parts = urllib.parse.urlsplit(page_url)
        origin = f"{parts.scheme}://{parts.netloc}"
        host = parts.hostname or ""
        with self.lock:
            parser = self.robots_cache.get(origin)
        if parser is None:
            with self._host_lock(host):
                with self.lock:
                    parser = self.robots_cache.get(origin)
                if parser is None:
                    parser = urllib.robotparser.RobotFileParser()
                    robots_url = origin + "/robots.txt"
                    try:
                        with safe_fetch(robots_url, timeout=3) as response:
                            raw = response.read(256_000).decode("utf-8", "replace")
                            parser.parse(raw.splitlines())
                    except urllib.error.HTTPError as exc:
                        parser.parse([] if exc.code == 404 else ["User-agent: *", "Disallow: /"])
                    except Exception:
                        # If robots policy cannot be checked, fail closed for politeness.
                        parser.parse(["User-agent: *", "Disallow: /"])
                    with self.lock:
                        self.robots_cache[origin] = parser
                        self.last_host_request[host] = time.monotonic()
        return parser.can_fetch(USER_AGENT, page_url)

    @staticmethod
    def _skip_url(url: str) -> bool:
        parts = urllib.parse.urlsplit(url)
        path = parts.path.lower()
        if path.endswith(BLOCKED_EXTENSIONS) or len(parts.query) > 300:
            return True
        if len([segment for segment in path.split("/") if segment]) > 24:
            return True
        query_keys = {key.lower() for key, _ in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)}
        return bool(query_keys & {"sessionid", "sid", "token", "auth", "sort", "filter"})

    @staticmethod
    def _extract(page_url: str) -> dict:
        with safe_fetch(page_url) as response:
            final_url = normalize_url(response.geturl())
            ensure_public_host(final_url)
            content_type = response.headers.get_content_type()
            if content_type not in {"text/html", "application/xhtml+xml"}:
                raise ValueError(f"Skipped non-HTML content ({content_type}).")
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError("Page exceeds the 1.5 MB indexing limit.")
            charset = response.headers.get_content_charset() or "utf-8"
            source = raw.decode(charset, "replace")
        parser = PageParser(final_url)
        parser.feed(source)
        extracted = parser.result()
        canonical = extracted.pop("canonical", "")
        if canonical:
            try:
                candidate = normalize_url(canonical)
                if same_host(candidate, urllib.parse.urlsplit(final_url).hostname or ""):
                    final_url = candidate
            except ValueError:
                pass
        extracted.update({"url": final_url, "domain": urllib.parse.urlsplit(final_url).hostname or "",
                          "content_hash": hashlib.sha256(extracted["content"].encode("utf-8")).hexdigest(),
                          "source_type": probable_source_type(final_url)})
        return extracted

    @staticmethod
    def _save_page(page: dict) -> None:
        with database() as db:
            existing = db.execute("SELECT id,content_hash FROM documents WHERE url=?", (page["url"],)).fetchone()
            now = utc_now()
            if existing and existing["content_hash"] == page["content_hash"]:
                db.execute("UPDATE documents SET fetched_at=? WHERE id=?", (now, existing["id"]))
                return
            if existing:
                db.execute("""UPDATE documents SET domain=?,title=?,description=?,content=?,published=?,
                    fetched_at=?,content_hash=?,source_type=? WHERE id=?""",
                    (page["domain"], page["title"], page["description"], page["content"], page["published"],
                     now, page["content_hash"], page["source_type"], existing["id"]))
            else:
                db.execute("""INSERT INTO documents(url,domain,title,description,content,published,fetched_at,content_hash,source_type)
                    VALUES(?,?,?,?,?,?,?,?,?)""",
                    (page["url"], page["domain"], page["title"], page["description"], page["content"],
                     page["published"], now, page["content_hash"], page["source_type"]))

    def start(self, raw_url: str, max_pages: int, scope: str = "web", max_depth: int = 3) -> dict:
        seed = normalize_url(raw_url)
        ensure_public_host(seed)
        host = urllib.parse.urlsplit(seed).hostname or ""
        max_pages = max(1, min(int(max_pages), MAX_PAGES))
        max_depth = max(0, min(int(max_depth), MAX_DEPTH))
        if scope not in {"web", "site"}:
            raise ValueError("Crawl scope must be 'web' or 'site'.")
        with self.lock:
            if host in self.active_hosts:
                raise ValueError("A crawl from this seed site is already running.")
            active = sum(job["status"] in {"queued", "running"} for job in self.jobs.values())
            if active >= MAX_ACTIVE_CRAWLS:
                raise ValueError(f"Prism allows up to {MAX_ACTIVE_CRAWLS} active crawls at once.")
            self.active_hosts.add(host)
            job_id = hashlib.sha1(f"{seed}{time.time_ns()}".encode()).hexdigest()[:12]
            job = {"id": job_id, "seed": seed, "host": host, "scope": scope, "max_pages": max_pages,
                   "max_depth": max_depth, "status": "queued", "visited": 0, "indexed": 0,
                   "skipped": 0, "sites": 0, "queued": 1, "current_url": "", "errors": [],
                   "started_at": utc_now(), "finished_at": None, "_domains": set()}
            self.jobs[job_id] = job
        threading.Thread(target=self._run, args=(job_id, seed, host, max_pages, scope, max_depth), daemon=True).start()
        return self.public_job(job)

    def _run(self, job_id: str, seed: str, host: str, max_pages: int, scope: str, max_depth: int):
        with self.lock:
            job = self.jobs[job_id]
            job["status"] = "running"
        queue = deque([(seed, 0)])
        queued: set[str] = {seed}
        seen: set[str] = set()
        try:
            while queue and len(seen) < max_pages:
                current, depth = queue.popleft()
                try:
                    current = normalize_url(current)
                except ValueError:
                    continue
                if current in seen or (scope == "site" and not same_host(current, host)) or self._skip_url(current):
                    continue
                seen.add(current)
                domain = urllib.parse.urlsplit(current).hostname or ""
                with self.lock:
                    job["visited"] = len(seen)
                    job["queued"] = len(queue)
                    job["current_url"] = current
                    job["_domains"].add(domain)
                    job["sites"] = len(job["_domains"])
                if not self._robots_allowed(current):
                    with self.lock:
                        job["skipped"] += 1
                    continue
                try:
                    page = self._polite_call(current, lambda: self._extract(current))
                    final_host = urllib.parse.urlsplit(page["url"]).hostname or ""
                    if scope == "site" and final_host != host:
                        raise ValueError("Cross-site redirect skipped in site-only mode.")
                    if len(page["content"].split()) < 12:
                        with self.lock:
                            job["skipped"] += 1
                        continue
                    self._save_page(page)
                    with self.lock:
                        job["indexed"] += 1
                        job["_domains"].add(final_host)
                        job["sites"] = len(job["_domains"])
                    if depth < max_depth:
                        for link in page["links"]:
                            try:
                                link = normalize_url(link)
                            except ValueError:
                                continue
                            link_host = urllib.parse.urlsplit(link).hostname or ""
                            allowed = scope == "web" or link_host == host
                            if allowed and link not in queued and not self._skip_url(link) and len(seen) + len(queue) < max_pages:
                                queue.append((link, depth + 1))
                                queued.add(link)
                    with self.lock:
                        job["queued"] = len(queue)
                except Exception as exc:
                    with self.lock:
                        job["errors"].append({"url": current, "message": str(exc)[:220]})
                        job["errors"] = job["errors"][-5:]
        finally:
            with self.lock:
                job = self.jobs[job_id]
                job["status"] = "completed" if job["indexed"] else "completed_with_errors"
                job["queued"] = 0
                job["current_url"] = ""
                job["finished_at"] = utc_now()
                self.active_hosts.discard(host)

    @staticmethod
    def public_job(job: dict) -> dict:
        return {key: value for key, value in job.items() if not key.startswith("_") and key != "host"}

    def get(self, job_id: str):
        with self.lock:
            job = self.jobs.get(job_id)
            return self.public_job(job) if job else None


CRAWLER = CrawlManager()


def fts_query(query: str) -> str:
    terms = re.findall(r"[\w]+(?:['’-][\w]+)?", query, flags=re.UNICODE)[:12]
    return " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)


def search_documents(query: str, lens: str = "standard", limit: int = 20, offset: int = 0) -> dict:
    match = fts_query(query)
    if not match:
        return {"query": query, "lens": lens, "total": 0, "results": []}
    limit = max(1, min(int(limit), 30))
    offset = max(0, min(int(offset), 500))
    where = "document_search MATCH ?"
    params: list = [match]
    order = "rank ASC, d.fetched_at DESC"
    if lens == "primary":
        # This is a transparent host/path heuristic, not a verification label.
        where += " AND d.source_type='likely_primary'"
    elif lens == "indie":
        order = "CASE WHEN d.domain LIKE '%.gov' OR d.domain LIKE '%.edu' OR d.domain LIKE '%news%' THEN 1 ELSE 0 END, rank ASC"
    elif lens == "contrarian":
        order = "(CASE WHEN lower(d.title || ' ' || d.description || ' ' || d.content) REGEXP '(critique|replication|failure|limitations|counter|rebuttal|debunk)' THEN 0 ELSE 1 END), rank ASC"
    elif lens == "temporal":
        order = "CASE WHEN d.published='' THEN d.fetched_at ELSE d.published END DESC, rank ASC"
    with database() as db:
        # SQLite doesn't ship REGEXP by default; register a minimal deterministic implementation.
        db.create_function("REGEXP", 2, lambda pattern, value: 1 if re.search(pattern, value or "", re.I) else 0, deterministic=True)
        total = db.execute(f"SELECT count(*) FROM document_search JOIN documents d ON d.id=document_search.rowid WHERE {where}", params).fetchone()[0]
        rows = db.execute(f"""SELECT d.id,d.url,d.domain,d.title,d.description,d.published,d.fetched_at,d.source_type,d.content_hash,
            snippet(document_search,2,'[[[',' ]]]',' … ',20) AS excerpt,
            bm25(document_search,8.0,3.0,1.0) AS rank
            FROM document_search JOIN documents d ON d.id=document_search.rowid
            WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?""", params + [limit, offset]).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["excerpt"] = re.sub(r"\s+", " ", item["excerpt"] or item["description"] or "")
            item["rank"] = round(abs(item["rank"]), 4)
            results.append(item)
        return {"query": query, "lens": lens, "total": total, "results": results}


class Handler(SimpleHTTPRequestHandler):
    server_version = "PrismSearch/1.0"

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
            with database() as db:
                count, sites = db.execute("SELECT count(*),count(DISTINCT domain) FROM documents").fetchone()
            with CRAWLER.lock:
                jobs = [CRAWLER.public_job(job) for job in CRAWLER.jobs.values() if job["status"] in {"queued", "running"}]
            return self._send_json({"documents": count, "sites": sites, "active_crawls": jobs, "fts5": True})
        if parsed.path == "/api/search":
            params = urllib.parse.parse_qs(parsed.query)
            query = params.get("q", [""])[0][:500]
            lens = params.get("lens", ["standard"])[0]
            if lens not in {"standard", "primary", "indie", "contrarian", "temporal"}:
                lens = "standard"
            try:
                return self._send_json(search_documents(query, lens, params.get("limit", [20])[0], params.get("offset", [0])[0]))
            except (ValueError, TypeError) as exc:
                return self._send_json({"error": f"Invalid search options: {exc}"}, 400)
            except sqlite3.OperationalError as exc:
                return self._send_json({"error": f"Search index error: {exc}"}, 500)
        if parsed.path.startswith("/api/crawl/"):
            job = CRAWLER.get(parsed.path.rsplit("/", 1)[-1])
            return self._send_json(job or {"error": "Crawl job not found."}, 200 if job else 404)
        if parsed.path.startswith("/api/"):
            return self._send_json({"error": "API endpoint not found."}, 404)
        self.path = urllib.parse.unquote(parsed.path)
        return super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path != "/api/crawl":
            return self._send_json({"error": "API endpoint not found."}, 404)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 8192:
                return self._send_json({"error": "Request body is too large."}, 413)
            payload = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object with url and crawl options.")
            job = CRAWLER.start(payload.get("url", ""), payload.get("max_pages", 100),
                                payload.get("scope", "web"), payload.get("max_depth", 3))
            return self._send_json(job, 202)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            return self._send_json({"error": str(exc)}, 400)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        super().end_headers()


def main():
    init_db()
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.daemon_threads = True
    print(f"Prism Search listening on http://0.0.0.0:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Prism Search.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
