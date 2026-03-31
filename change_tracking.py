from __future__ import annotations

from dataclasses import dataclass

from models import NormalizedEvent, NormalizedMarket


@dataclass(slots=True)
class MarketChange:
    monitor_key: str
    bookmaker: str
    market_key: str
    line: str | None
    change_type: str
    details: str
    outcome: str | None = None
    previous_odds: float | None = None
    current_odds: float | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "monitor_key": self.monitor_key,
            "bookmaker": self.bookmaker,
            "market_key": self.market_key,
            "line": self.line,
            "change_type": self.change_type,
            "details": self.details,
            "outcome": self.outcome,
            "previous_odds": round(self.previous_odds, 3) if self.previous_odds is not None else None,
            "current_odds": round(self.current_odds, 3) if self.current_odds is not None else None,
        }


def build_market_changes(previous_events: dict[str, NormalizedEvent], current_events: dict[str, NormalizedEvent]) -> list[MarketChange]:
    changes: list[MarketChange] = []
    for monitor_key, current_event in current_events.items():
        previous_event = previous_events.get(monitor_key)
        if previous_event is None:
            continue
        changes.extend(compare_event_markets(monitor_key, previous_event, current_event))
    return sorted(changes, key=lambda item: (item.monitor_key, item.market_key, item.line or "", item.change_type, item.outcome or ""))


def compare_event_markets(monitor_key: str, previous_event: NormalizedEvent, current_event: NormalizedEvent) -> list[MarketChange]:
    changes: list[MarketChange] = []
    market_keys = set(previous_event.markets) | set(current_event.markets)
    for market_key in sorted(market_keys):
        previous_market = previous_event.markets.get(market_key)
        current_market = current_event.markets.get(market_key)
        line = resolve_market_line(previous_market, current_market)
        if previous_market is None and current_market is not None:
            changes.append(
                MarketChange(
                    monitor_key=monitor_key,
                    bookmaker=current_event.bookmaker,
                    market_key=market_key,
                    line=line,
                    change_type="added",
                    details=render_market_outcomes(current_market),
                )
            )
            continue
        if previous_market is not None and current_market is None:
            changes.append(
                MarketChange(
                    monitor_key=monitor_key,
                    bookmaker=current_event.bookmaker,
                    market_key=market_key,
                    line=line,
                    change_type="removed",
                    details=render_market_outcomes(previous_market),
                )
            )
            continue
        if previous_market is None or current_market is None:
            continue
        outcome_names = set(previous_market.outcomes) | set(current_market.outcomes)
        for outcome in sorted(outcome_names):
            previous_odds = previous_market.outcomes.get(outcome)
            current_odds = current_market.outcomes.get(outcome)
            if previous_odds == current_odds:
                continue
            if previous_odds is None and current_odds is not None:
                change_type = "outcome_added"
                details = f"{outcome} added at {current_odds:.3f}"
            elif previous_odds is not None and current_odds is None:
                change_type = "outcome_removed"
                details = f"{outcome} removed (was {previous_odds:.3f})"
            else:
                change_type = "odds_changed"
                details = f"{outcome} {previous_odds:.3f} -> {current_odds:.3f}"
            changes.append(
                MarketChange(
                    monitor_key=monitor_key,
                    bookmaker=current_event.bookmaker,
                    market_key=market_key,
                    line=line,
                    change_type=change_type,
                    details=details,
                    outcome=outcome,
                    previous_odds=previous_odds,
                    current_odds=current_odds,
                )
            )
    return changes


def resolve_market_line(previous_market: NormalizedMarket | None, current_market: NormalizedMarket | None) -> str | None:
    if current_market is not None and current_market.line is not None:
        return current_market.line
    if previous_market is not None:
        return previous_market.line
    return None


def render_market_outcomes(market: NormalizedMarket) -> str:
    return ", ".join(f"{outcome}={odds:.3f}" for outcome, odds in sorted(market.outcomes.items()))
