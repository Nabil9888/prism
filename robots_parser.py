"""robots.txt parser that follows RFC 9309 (the Robots Exclusion Protocol).

Python's `urllib.robotparser` uses the first matching rule, not the longest, so
an `Allow` line can be ignored when a shorter `Disallow` comes first. This
module implements the rules crawlers expect:

- Group selection: a matching `User-agent` group wins over `*`; the rules of
  all matching groups are merged. Matching is a case-insensitive prefix match
  on the product token (the part before "/").
- Patterns: `*` matches any text, a trailing `$` anchors the end of the URL
  path (plus query string). Matching is case-sensitive.
- Precedence: the longest matching pattern wins; on a tie, `Allow` wins.
- Missing or malformed lines are ignored. An empty `Disallow:` allows all.
- `Sitemap:` lines are collected for the whole file.

`check()` returns a Decision with the exact rule that rejected a URL, so logs
can show why a page was blocked.
"""
from __future__ import annotations

import re
import urllib.parse
from typing import NamedTuple

UNRESERVED = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
PERCENT_RE = re.compile(r"%([0-9A-Fa-f]{2})")


class Decision(NamedTuple):
    allowed: bool
    rule: str = ""


def normalize_percent(text: str) -> str:
    """Decode unreserved percent escapes and upper-case the rest."""
    def replace(match):
        char = chr(int(match.group(1), 16))
        return char if char in UNRESERVED else "%" + match.group(1).upper()
    return PERCENT_RE.sub(replace, text)


def product_token(user_agent: str) -> str:
    """The robot name: 'Bot/1.0 (+url)' becomes 'bot'."""
    value = (user_agent or "").strip().lower()
    return re.split(r"[/\s]", value, 1)[0] if value else ""


def _pattern_regex(pattern: str) -> re.Pattern:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = "".join(".*" if char == "*" else re.escape(char) for char in body)
    return re.compile(regex + ("$" if anchored else ""))


def _clean_pattern(value: str) -> str:
    """Return a rule pattern, or '' when the value is not a valid path rule."""
    value = value.strip()
    anchored = value.endswith("$")
    if anchored:
        value = value[:-1]
    if not value.startswith(("/", "*")):
        return ""
    return normalize_percent(value) + ("$" if anchored else "")


class Rule(NamedTuple):
    allow: bool
    pattern: str
    line: int
    agents: tuple[str, ...]
    regex: re.Pattern

    def matches(self, target: str) -> bool:
        return self.regex.match(target) is not None

    def describe(self) -> str:
        field = "Allow" if self.allow else "Disallow"
        return f"{field}: {self.pattern} (line {self.line}, user-agent: {', '.join(self.agents)})"


class RobotsRules:
    """Parsed robots.txt rules. An empty rule list allows all URLs."""

    def __init__(self, rules=(), sitemaps=(), deny_reason=""):
        self.rules = list(rules)
        self.sitemaps = list(sitemaps)
        self.deny_reason = deny_reason

    @classmethod
    def parse(cls, text: str) -> "RobotsRules":
        """Parse robots.txt text. Never raises on bad input."""
        all_rules = []
        sitemaps = []
        agents = []
        rules = []

        def flush():
            nonlocal agents, rules
            all_rules.extend(rules)
            agents = []
            rules = []

        for line_number, raw_line in enumerate((text or "").lstrip("\ufeff").splitlines(), 1):
            line = raw_line.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            field, value = line.split(":", 1)
            field = field.strip().lower()
            value = value.strip()

            if field == "user-agent":
                if rules:  # a new User-agent after rules starts a new group
                    flush()
                if value:
                    agents.append(value)
            elif field in ("allow", "disallow"):
                if not agents:
                    continue  # rule before any User-agent: ignore
                if not value:
                    continue  # empty Disallow/Allow means no restriction
                pattern = _clean_pattern(value)
                if not pattern:
                    continue
                allow = field == "allow"
                rules.append(Rule(
                    allow=allow,
                    pattern=pattern,
                    line=line_number,
                    agents=tuple(agents),
                    regex=_pattern_regex(pattern),
                ))
            elif field == "sitemap":
                if value.lower().startswith(("http://", "https://")):
                    sitemaps.append(value)
        flush()
        return cls(all_rules, sitemaps)

    @classmethod
    def disallow_all(cls, reason: str = "") -> "RobotsRules":
        return cls((), (), reason or "robots.txt disallows all")

    def _select_rules(self, user_agent: str) -> list[Rule]:
        token = product_token(user_agent)
        specific = []
        wildcard = []
        for rule in self.rules:
            for agent in rule.agents:
                name = agent.split("/", 1)[0].strip().lower()
                if name == "*":
                    wildcard.append(rule)
                elif name and token.startswith(name):
                    specific.append(rule)
        # A specific agent group replaces the wildcard group. Rules from all
        # matching specific groups are merged.
        return specific or wildcard

    def check(self, user_agent: str, url: str) -> Decision:
        """Return Decision(allowed, rule). `rule` names the rule or status."""
        if self.deny_reason:
            return Decision(False, self.deny_reason)
        parts = urllib.parse.urlsplit(url)
        target = normalize_percent(parts.path or "/")
        if parts.query:
            target += "?" + normalize_percent(parts.query)

        best = None
        for rule in self._select_rules(user_agent):
            if not rule.matches(target):
                continue
            # Longest pattern wins; Allow wins a tie.
            if best is None or (len(rule.pattern), rule.allow) > (len(best.pattern), best.allow):
                best = rule
        if best is None or best.allow:
            return Decision(True)
        return Decision(False, best.describe())

    def allowed(self, user_agent: str, url: str) -> bool:
        return self.check(user_agent, url).allowed
