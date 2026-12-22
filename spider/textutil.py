"""Text helpers: decoding, whitespace cleanup and SimHash."""
from __future__ import annotations

import hashlib
import re

_META_CHARSET = re.compile(rb"""charset\s*=\s*["']?\s*([a-zA-Z0-9._-]+)""", re.IGNORECASE)
_SPACE = re.compile(r"\s+")
_TOKEN = re.compile(r"[a-z0-9]+")


def decode_html(body: bytes, content_type: str = "") -> str:
    charset = ""
    for param in content_type.split(";")[1:]:
        key, _, value = param.partition("=")
        if key.strip().lower() == "charset":
            charset = value.strip().strip("\"'")
            break
    if not charset:
        match = _META_CHARSET.search(body[:4096])
        if match:
            charset = match.group(1).decode("ascii", "ignore")
    for name in (charset, "utf-8"):
        if not name:
            continue
        try:
            return body.decode(name, "replace")
        except LookupError:
            continue
    return body.decode("utf-8", "replace")


def clean_text(text: str) -> str:
    return _SPACE.sub(" ", text).strip()


def simhash(text: str, bits: int = 63) -> int:
    """Return a SimHash fingerprint of text as a non-negative integer."""
    tokens = _TOKEN.findall(text.lower())
    if not tokens:
        return 0
    vector = [0] * bits
    for token in tokens:
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "big")
        for index in range(bits):
            vector[index] += 1 if (value >> index) & 1 else -1
    out = 0
    for index, weight in enumerate(vector):
        if weight > 0:
            out |= 1 << index
    return out
