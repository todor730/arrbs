from __future__ import annotations

import unittest

from arb import build_arbitrage, calculate_implied_sum, calculate_stake_allocation


class ArbitrageMathTests(unittest.TestCase):
    def test_two_way_arb(self) -> None:
        odds = {"YES": 2.12, "NO": 2.05}
        self.assertLess(calculate_implied_sum(odds), 1.0)
        arb = build_arbitrage(
            market_key="BTTS",
            line=None,
            odds_by_outcome=odds,
            bookmaker_by_outcome={"YES": "winbet", "NO": "sportmarket"},
            bankroll=100.0,
        )
        self.assertIsNotNone(arb)
        assert arb is not None
        self.assertAlmostEqual(sum(arb.stakes.rounded.values()), 100.0, places=2)

    def test_three_way_stakes(self) -> None:
        allocation = calculate_stake_allocation({"HOME": 2.7, "DRAW": 3.65, "AWAY": 3.35}, bankroll=100.0)
        self.assertAlmostEqual(sum(allocation.rounded.values()), 100.0, places=2)


if __name__ == "__main__":
    unittest.main()

