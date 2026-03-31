from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Mapping

from models import ArbitrageOpportunity, StakeAllocation


def required_outcomes_for_market(market_key: str) -> tuple[str, ...] | None:
    """Return required outcomes for one normalized market."""

    family = market_key
    for prefix in ("HT_", "SH_", "CORNERS_"):
        if family.startswith(prefix):
            family = family.removeprefix(prefix)
            break
    if family == "1X2":
        return ("HOME", "DRAW", "AWAY")
    if family == "BTTS":
        return ("YES", "NO")
    if family == "DC":
        return ("HOME_DRAW", "HOME_AWAY", "AWAY_DRAW")
    if family == "HOME_TO_SCORE" or family == "AWAY_TO_SCORE":
        return ("YES", "NO")
    if family == "OE":
        return ("ODD", "EVEN")
    if family.startswith(("AH_", "TEAM_HOME_OU_", "TEAM_AWAY_OU_", "OU_", "CORNERS_AH_", "CORNERS_OU_", "CORNERS_TEAM_HOME_OU_", "CORNERS_TEAM_AWAY_OU_")):
        if "AH_" in family:
            return ("HOME", "AWAY")
        return ("OVER", "UNDER")
    return None


def calculate_implied_sum(odds_by_outcome: Mapping[str, float]) -> float:
    """Calculate implied probability sum."""

    return sum(1.0 / odds for odds in odds_by_outcome.values())


def calculate_stake_allocation(odds_by_outcome: Mapping[str, float], *, bankroll: float) -> StakeAllocation:
    """Calculate equalized exact and rounded stakes."""

    implied_sum = calculate_implied_sum(odds_by_outcome)
    exact = {
        outcome: bankroll * ((1.0 / odds) / implied_sum)
        for outcome, odds in odds_by_outcome.items()
    }
    rounded: dict[str, float] = {}
    running_total = Decimal("0.00")
    outcomes = list(odds_by_outcome)
    bankroll_decimal = Decimal(str(bankroll))

    for outcome in outcomes[:-1]:
        rounded_value = Decimal(str(exact[outcome])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        rounded[outcome] = float(rounded_value)
        running_total += rounded_value

    last = outcomes[-1]
    rounded[last] = float((bankroll_decimal - running_total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return StakeAllocation(exact=exact, rounded=rounded)


def build_arbitrage(
    *,
    market_key: str,
    line: str | None,
    odds_by_outcome: Mapping[str, float],
    bookmaker_by_outcome: Mapping[str, str],
    bankroll: float,
) -> ArbitrageOpportunity | None:
    """Build arbitrage opportunity when implied sum is below one."""

    implied_sum = calculate_implied_sum(odds_by_outcome)
    if implied_sum >= 1.0:
        return None
    stakes = calculate_stake_allocation(odds_by_outcome, bankroll=bankroll)
    payout = min(stakes.exact[outcome] * odds_by_outcome[outcome] for outcome in odds_by_outcome)
    profit = payout - bankroll
    arb_percentage = (1.0 - implied_sum) * 100.0
    return ArbitrageOpportunity(
        market_key=market_key,
        line=line,
        outcomes=dict(odds_by_outcome),
        bookmakers=dict(bookmaker_by_outcome),
        implied_sum=implied_sum,
        arb_percentage=arb_percentage,
        payout=payout,
        profit=profit,
        bankroll=bankroll,
        stakes=stakes,
    )

