"""Configuration for the Prism spider. Standard library only."""
from __future__ import annotations

import json
from dataclasses import dataclass, field, fields

DEFAULT_DENY_PATTERNS = [
    r"[?&](year|month|day|date|cal|calendar|monthnum)=",
    r"[?&]page=\d{3,}",
    r"/page/\d{3,}",
    r"/(calendar|archive)/\d{4}(/\d{1,2}){0,2}/?$",
    r"[?&](print|printable|share|replytocom)=",
    r"[?&](sort|order|orderby)=",
]


@dataclass
class Config:
    seeds: list[str] = field(default_factory=list)
    seed_sitemaps: bool = True
    allowed_hosts: list[str] = field(default_factory=list)
    user_agent: str = "PrismCrawlerBot/1.0 (+https://nabil9888.github.io/search-engine/)"
    max_workers: int = 10
    max_per_host: int = 2
    min_delay: float = 1.0
    max_delay: float = 30.0
    jitter: float = 0.5
    connect_timeout: float = 5.0
    read_timeout: float = 15.0
    total_timeout: float = 30.0
    robots_timeout: float = 10.0
    robots_ttl: float = 3600.0
    ca_file: str = ""
    max_retries: int = 3
    backoff_base: float = 1.0
    backoff_cap: float = 60.0
    max_redirects: int = 5
    max_depth: int = 5
    max_pages: int = 10_000
    max_pages_per_host: int = 500
    max_sitemap_urls: int = 5000
    max_body_bytes: int = 2_000_000
    max_url_length: int = 2048
    max_query_params: int = 12
    simhash_distance: int = 3
    deny_patterns: list[str] = field(default_factory=lambda: list(DEFAULT_DENY_PATTERNS))
    breaker_threshold: int = 5
    breaker_cooldown: float = 60.0
    breaker_max_cooldown: float = 600.0
    checkpoint_every_seconds: float = 10.0
    data_dir: str = "crawl-data"
    log_level: str = "INFO"

    @property
    def robot_token(self) -> str:
        return self.user_agent.split("/", 1)[0].strip() or "PrismCrawlerBot"

    @classmethod
    def load(cls, path: str) -> "Config":
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            raise SystemExit("config file must contain a JSON object")
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(raw) - known)
        if unknown:
            raise SystemExit(f"unknown config keys: {', '.join(unknown)}")
        cfg = cls(**raw)
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if not self.seeds:
            raise SystemExit("config needs at least one seed URL in 'seeds'")
        if self.max_workers < 1 or self.max_per_host < 1:
            raise SystemExit("max_workers and max_per_host must be >= 1")
        if self.max_per_host > self.max_workers:
            self.max_per_host = self.max_workers
        if self.max_depth < 0 or self.max_pages < 1:
            raise SystemExit("max_depth must be >= 0 and max_pages >= 1")
        if self.min_delay > self.max_delay:
            raise SystemExit("min_delay must be <= max_delay")
        self.allowed_hosts = [h.lower().strip() for h in self.allowed_hosts if h.strip()]
