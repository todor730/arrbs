from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class BrowserConfig:
    """Browser runtime configuration."""

    headless: bool = False
    cdp_url: str | None = None
    user_data_dir: str | None = None
    profile_directory: str | None = None
    executable_path: str | None = None
    storage_state_path: str | None = None
    slow_mo_ms: int = 0
    navigation_timeout_ms: int = 30_000
    action_timeout_ms: int = 10_000
    post_navigation_wait_ms: int = 2_000
    dom_watch_timeout_ms: int = 7_500
    mutation_watch_ms: int = 2_500
    action_retries: int = 2
    cookies_netscape: str | None = None
    extra_http_headers: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class ExtractorConfig:
    """Extractor runtime configuration."""

    bookmaker: str
    mode: str
    bankroll: float = 100.0
    browser: BrowserConfig = field(default_factory=BrowserConfig)
    log_level: str = "INFO"
    max_response_characters: int = 250_000
    market_scan_limit: int = 24


PASSIVE_NETWORK_MODE = "passive_network"
DOM_WATCH_MODE = "dom_watch"

