"""Minimal asyncio HTTP/1.1 client built on the standard library."""
from __future__ import annotations

import asyncio
import ssl
import zlib
from dataclasses import dataclass
from typing import Awaitable, Callable
from urllib.parse import urljoin, urlsplit

from .config import Config
from .urls import normalize

REDIRECT_STATUSES = {301, 302, 303, 307, 308}


class FetchError(Exception):
    pass


class RobotsDisallowed(FetchError):
    pass


@dataclass
class Response:
    url: str
    status: int
    headers: dict[str, str]
    body: bytes
    elapsed: float


CheckFn = Callable[[str], Awaitable[tuple[bool, float | None]]]


def _parse_status(line: bytes) -> int:
    try:
        parts = line.decode("latin-1").split(None, 2)
        return int(parts[1])
    except (IndexError, ValueError):
        raise FetchError("bad status line")


class Fetcher:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        # A custom CA file helps on systems with an old system certificate store.
        self._ssl = ssl.create_default_context(cafile=cfg.ca_file) if cfg.ca_file else ssl.create_default_context()

    async def fetch(self, url: str, check: CheckFn | None = None) -> Response:
        return await asyncio.wait_for(self._get(url, self.cfg.max_redirects, check), self.cfg.total_timeout)

    async def raw_get(self, url: str, timeout: float, max_redirects: int = 3) -> Response:
        return await asyncio.wait_for(self._get(url, max_redirects, None), timeout)

    async def _get(self, url: str, max_redirects: int, check: CheckFn | None) -> Response:
        current = url
        for _ in range(max_redirects + 1):
            if check is not None:
                allowed, _delay = await check(current)
                if not allowed:
                    raise RobotsDisallowed(current)
            resp = await self._request(current)
            if resp.status in REDIRECT_STATUSES:
                location = resp.headers.get("location")
                if location:
                    target = normalize(urljoin(current, location))
                    if target is None:
                        raise FetchError(f"bad redirect from {current}")
                    current = target
                    continue
            return resp
        raise FetchError("too many redirects")

    async def _request(self, url: str) -> Response:
        loop = asyncio.get_running_loop()
        started = loop.time()
        parts = urlsplit(url)
        host = parts.hostname or ""
        tls = parts.scheme == "https"
        if not host or parts.scheme not in ("http", "https"):
            raise FetchError(f"unsupported url: {url}")
        port = parts.port or (443 if tls else 80)
        target = parts.path or "/"
        if parts.query:
            target = f"{target}?{parts.query}"
        host_header = parts.netloc.rsplit("@", 1)[-1]
        request = (
            f"GET {target} HTTP/1.1\r\n"
            f"Host: {host_header}\r\n"
            f"User-Agent: {self.cfg.user_agent}\r\n"
            "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.5\r\n"
            "Accept-Encoding: gzip, deflate, identity\r\n"
            "Connection: close\r\n\r\n"
        ).encode("latin-1", "replace")
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(
                    host,
                    port,
                    ssl=self._ssl if tls else None,
                    server_hostname=host if tls else None,
                ),
                timeout=self.cfg.connect_timeout,
            )
        except (OSError, ssl.SSLError, asyncio.TimeoutError) as exc:
            raise FetchError(f"connect {host}:{port}: {exc}") from exc
        try:
            writer.write(request)
            await asyncio.wait_for(writer.drain(), self.cfg.read_timeout)
            status_line = await asyncio.wait_for(reader.readline(), self.cfg.read_timeout)
            status = _parse_status(status_line)
            headers = await self._read_headers(reader)
            body = await self._read_body(reader, status, headers)
        except asyncio.TimeoutError as exc:
            raise FetchError(f"timeout {url}") from exc
        except (OSError, asyncio.IncompleteReadError) as exc:
            raise FetchError(f"read {url}: {exc}") from exc
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
        return Response(
            url=url,
            status=status,
            headers=headers,
            body=self._decode(body, headers),
            elapsed=loop.time() - started,
        )

    async def _read_headers(self, reader: asyncio.StreamReader) -> dict[str, str]:
        headers: dict[str, str] = {}
        for _ in range(200):
            line = await asyncio.wait_for(reader.readline(), self.cfg.read_timeout)
            if not line or line in (b"\r\n", b"\n"):
                break
            key, sep, value = line.decode("latin-1").partition(":")
            if sep:
                headers[key.strip().lower()] = value.strip()
        return headers

    async def _read_body(self, reader: asyncio.StreamReader, status: int, headers: dict[str, str]) -> bytes:
        if status < 200 or status in (204, 304):
            return b""
        cap = self.cfg.max_body_bytes
        if "chunked" in headers.get("transfer-encoding", "").lower():
            return await self._read_chunked(reader, cap)
        length_header = headers.get("content-length")
        if length_header is not None:
            try:
                length = int(length_header)
            except ValueError as exc:
                raise FetchError("bad content-length") from exc
            if length < 0:
                raise FetchError("bad content-length")
            want = min(length, cap)
            if not want:
                return b""
            return await asyncio.wait_for(reader.readexactly(want), self.cfg.read_timeout)
        buf = bytearray()
        while len(buf) < cap:
            piece = await asyncio.wait_for(reader.read(min(65536, cap - len(buf))), self.cfg.read_timeout)
            if not piece:
                break
            buf += piece
        return bytes(buf)

    async def _read_chunked(self, reader: asyncio.StreamReader, cap: int) -> bytes:
        buf = bytearray()
        while len(buf) < cap:
            line = await asyncio.wait_for(reader.readline(), self.cfg.read_timeout)
            if not line:
                break
            size_text = line.split(b";", 1)[0].strip()
            try:
                size = int(size_text, 16)
            except ValueError as exc:
                raise FetchError("bad chunk size") from exc
            if size == 0:
                break
            left = size
            while left > 0:
                piece = await asyncio.wait_for(reader.read(min(left, 65536)), self.cfg.read_timeout)
                if not piece:
                    raise FetchError("truncated chunk")
                left -= len(piece)
                room = cap - len(buf)
                if room > 0:
                    buf += piece[:room]
            await asyncio.wait_for(reader.readline(), self.cfg.read_timeout)
        return bytes(buf)

    def _decode(self, body: bytes, headers: dict[str, str]) -> bytes:
        encoding = headers.get("content-encoding", "").strip().lower()
        if not body or encoding in ("", "identity"):
            return body
        limit = self.cfg.max_body_bytes
        try:
            if encoding in ("gzip", "x-gzip"):
                return zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(body, limit)
            if encoding == "deflate":
                try:
                    return zlib.decompressobj().decompress(body, limit)
                except zlib.error:
                    return zlib.decompressobj(-zlib.MAX_WBITS).decompress(body, limit)
        except zlib.error:
            return body
        return body
