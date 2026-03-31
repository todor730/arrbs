from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


def _outcome_sort_key(name: str) -> tuple[int, str]:
    order = {
        "HOME": 0,
        "DRAW": 1,
        "AWAY": 2,
        "OVER": 3,
        "UNDER": 4,
        "YES": 5,
        "NO": 6,
        "HOME_DRAW": 7,
        "HOME_AWAY": 8,
        "AWAY_DRAW": 9,
        "ODD": 10,
        "EVEN": 11,
    }
    return order.get(name, 999), name


@dataclass(slots=True)
class BrowserCookie:
    """Normalized browser cookie."""

    name: str
    value: str
    domain: str
    path: str
    expires: int | None
    secure: bool
    http_only: bool = False
    same_site: str = "Lax"


@dataclass(slots=True)
class PassiveResponse:
    """One page-triggered network response."""

    url: str
    status: int
    resource_type: str
    content_type: str
    json_payload: Any | None = None
    text_excerpt: str | None = None


@dataclass(slots=True)
class PassiveWebSocketFrame:
    """One observed websocket frame."""

    url: str
    direction: str
    json_payload: Any | None = None
    text_excerpt: str | None = None


@dataclass(slots=True)
class DomMarketBlock:
    """One collected DOM block around a market anchor."""

    anchor_text: str
    container_text: str
    html_excerpt: str
    has_placeholder: bool = False


@dataclass(slots=True)
class CollectionResult:
    """Collected page data."""

    mode: str
    page_title: str
    page_url: str
    visible_text_excerpt: str
    responses: list[PassiveResponse] = field(default_factory=list)
    websocket_frames: list[PassiveWebSocketFrame] = field(default_factory=list)
    dom_blocks: list[DomMarketBlock] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class RawMarket:
    """Bookmaker-specific market before normalization."""

    name: str
    line: str | None
    outcomes: dict[str, float]
    source: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class RawEvent:
    """Intermediate parsed event."""

    bookmaker: str
    event_id: str | None
    match_name: str | None
    source_url: str
    status: str
    warnings: list[str]
    markets: list[RawMarket]
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class NormalizedMarket:
    """Internal normalized market."""

    market_key: str
    line: str | None
    outcomes: dict[str, float]
    source_markets: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "line": self.line,
            "outcomes": {name: self.outcomes[name] for name in sorted(self.outcomes, key=_outcome_sort_key)},
            "source_markets": list(self.source_markets),
        }


@dataclass(slots=True)
class NormalizedEvent:
    """Normalized event snapshot."""

    bookmaker: str
    event_id: str | None
    match_name: str | None
    source_url: str
    status: str
    warnings: list[str]
    markets: dict[str, NormalizedMarket]
    raw_markets: list[RawMarket] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bookmaker": self.bookmaker,
            "event_id": self.event_id,
            "match_name": self.match_name,
            "source_url": self.source_url,
            "status": self.status,
            "warnings": list(self.warnings),
            "markets": {key: value.to_dict() for key, value in sorted(self.markets.items())},
            "raw_markets": [
                {
                    "name": market.name,
                    "line": market.line,
                    "outcomes": market.outcomes,
                    "source": market.source,
                }
                for market in self.raw_markets
            ],
        }


@dataclass(slots=True)
class BestPriceQuote:
    """Best bookmaker quote for one outcome."""

    bookmaker: str
    source_url: str
    odds: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "bookmaker": self.bookmaker,
            "source_url": self.source_url,
            "odds": self.odds,
        }


@dataclass(slots=True)
class BestPriceMarket:
    """Best-price aggregation by normalized market."""

    market_key: str
    line: str | None
    outcomes: dict[str, BestPriceQuote]

    def to_dict(self) -> dict[str, Any]:
        return {
            "line": self.line,
            "outcomes": {name: quote.to_dict() for name, quote in sorted(self.outcomes.items(), key=lambda item: _outcome_sort_key(item[0]))},
        }


@dataclass(slots=True)
class StakeAllocation:
    """Exact and rounded stakes."""

    exact: dict[str, float]
    rounded: dict[str, float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "exact": {name: round(value, 6) for name, value in sorted(self.exact.items())},
            "rounded": {name: round(value, 2) for name, value in sorted(self.rounded.items())},
        }


@dataclass(slots=True)
class ArbitrageOpportunity:
    """Detected arbitrage opportunity."""

    market_key: str
    line: str | None
    outcomes: dict[str, float]
    bookmakers: dict[str, str]
    implied_sum: float
    arb_percentage: float
    payout: float
    profit: float
    bankroll: float
    stakes: StakeAllocation

    def to_dict(self) -> dict[str, Any]:
        return {
            "market_key": self.market_key,
            "line": self.line,
            "outcomes": {name: round(value, 4) for name, value in sorted(self.outcomes.items(), key=lambda item: _outcome_sort_key(item[0]))},
            "bookmakers": dict(sorted(self.bookmakers.items())),
            "implied_sum": round(self.implied_sum, 6),
            "arb_percentage": round(self.arb_percentage, 4),
            "payout": round(self.payout, 4),
            "profit": round(self.profit, 4),
            "bankroll": round(self.bankroll, 2),
            "stakes": self.stakes.to_dict(),
        }


@dataclass(slots=True)
class ComparisonResult:
    """Final comparison result."""

    events: list[NormalizedEvent]
    best_odds: dict[str, BestPriceMarket]
    arbitrage_opportunities: list[ArbitrageOpportunity]
    warnings: list[str]
    bankroll: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "bankroll": self.bankroll,
            "events": [event.to_dict() for event in self.events],
            "best_odds": {key: market.to_dict() for key, market in sorted(self.best_odds.items())},
            "arbitrage_opportunities": [item.to_dict() for item in self.arbitrage_opportunities],
            "warnings": list(self.warnings),
        }
