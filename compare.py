from __future__ import annotations

from models import BestPriceMarket, BestPriceQuote, ComparisonResult, NormalizedEvent
from arb import build_arbitrage, required_outcomes_for_market


def comparable_market_family(market_key: str) -> str:
    """Return the comparable family name for a market."""

    family = market_key
    for prefix in ("CORNERS_", "HT_", "SH_"):
        if family.startswith(prefix):
            family = family.removeprefix(prefix)
            break
    return family.split("_", 1)[0] if "_" in family else family


def is_market_comparable(market_key: str) -> bool:
    """Return whether the market participates in compare/arb."""

    return comparable_market_family(market_key) != "OE"


def aggregate_best_prices(events: list[NormalizedEvent]) -> dict[str, BestPriceMarket]:
    """Aggregate best odds by normalized market key."""

    aggregated: dict[str, BestPriceMarket] = {}
    for event in events:
        for market_key, market in event.markets.items():
            if not is_market_comparable(market_key):
                continue
            best_market = aggregated.get(market_key)
            if best_market is None:
                best_market = BestPriceMarket(market_key=market_key, line=market.line, outcomes={})
                aggregated[market_key] = best_market
            for outcome, odds in market.outcomes.items():
                current = best_market.outcomes.get(outcome)
                if current is None or odds > current.odds:
                    best_market.outcomes[outcome] = BestPriceQuote(
                        bookmaker=event.bookmaker,
                        source_url=event.source_url,
                        odds=odds,
                    )
    return aggregated


def build_comparison_result(events: list[NormalizedEvent], *, bankroll: float) -> ComparisonResult:
    """Build final comparison result with cross-book arbs."""

    warnings: list[str] = []
    for event in events:
        warnings.extend(event.warnings)

    best_prices = aggregate_best_prices(events)
    opportunities = []
    for market_key, market in best_prices.items():
        required = required_outcomes_for_market(market_key)
        if required is None or not all(outcome in market.outcomes for outcome in required):
            continue
        bookmakers = {outcome: market.outcomes[outcome].bookmaker for outcome in required}
        if len(set(bookmakers.values())) < 2:
            continue
        opportunity = build_arbitrage(
            market_key=market_key,
            line=market.line,
            odds_by_outcome={outcome: market.outcomes[outcome].odds for outcome in required},
            bookmaker_by_outcome=bookmakers,
            bankroll=bankroll,
        )
        if opportunity is not None:
            opportunities.append(opportunity)
    opportunities.sort(key=lambda item: item.arb_percentage, reverse=True)
    return ComparisonResult(
        events=events,
        best_odds=best_prices,
        arbitrage_opportunities=opportunities,
        warnings=list(dict.fromkeys(warnings)),
        bankroll=bankroll,
    )

