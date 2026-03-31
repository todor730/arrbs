from __future__ import annotations

import unittest

from normalizers import MarketNormalizer


class MarketNormalizerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.normalizer = MarketNormalizer()

    def test_normalizes_1x2(self) -> None:
        candidate = self.normalizer.normalize_market(
            "1 X 2",
            None,
            {"1": 1.7, "X": 3.8, "2": 5.9},
            match_name="Cyprus vs Moldova",
        )
        self.assertIsNotNone(candidate)
        assert candidate is not None
        self.assertEqual(candidate.market_key, "1X2")
        self.assertEqual(candidate.outcomes["HOME"], 1.7)

    def test_normalizes_btts_bulgarian(self) -> None:
        candidate = self.normalizer.normalize_market(
            "Двата Отбора Да Отбележат",
            None,
            {"Да": 2.05, "Не": 1.75},
        )
        self.assertIsNotNone(candidate)
        assert candidate is not None
        self.assertEqual(candidate.market_key, "BTTS")
        self.assertEqual(candidate.outcomes["YES"], 2.05)

    def test_normalizes_ou_bulgarian(self) -> None:
        candidate = self.normalizer.normalize_market(
            "Брой Голове 2.5",
            None,
            {"Над": 1.83, "Под": 1.95},
        )
        self.assertIsNotNone(candidate)
        assert candidate is not None
        self.assertEqual(candidate.market_key, "OU_2.5")

    def test_normalizes_half_time_context(self) -> None:
        candidate = self.normalizer.normalize_market(
            "Half-Time Asian Handicap",
            "-0.75",
            {"Home": 2.1, "Away": 1.7},
            match_name="Germany vs Ghana",
        )
        self.assertIsNotNone(candidate)
        assert candidate is not None
        self.assertEqual(candidate.market_key, "HT_AH_-0.75")

    def test_blocks_combo_market(self) -> None:
        candidate = self.normalizer.normalize_market(
            "1x2 & Total Goals 2.5",
            None,
            {"1": 2.0, "X": 3.0, "2": 4.0},
            match_name="Bosnia vs Italy",
        )
        self.assertIsNone(candidate)

    def test_normalizes_more_corners_as_corners_1x2(self) -> None:
        candidate = self.normalizer.normalize_market(
            "Повече Корнери",
            None,
            {"1": 2.4, "X": 7.5, "2": 1.6},
            match_name="Bosnia and Herzegovina vs Italy",
        )
        self.assertIsNotNone(candidate)
        assert candidate is not None
        self.assertEqual(candidate.market_key, "CORNERS_1X2")
        self.assertEqual(candidate.outcomes["HOME"], 2.4)
        self.assertEqual(candidate.outcomes["DRAW"], 7.5)
        self.assertEqual(candidate.outcomes["AWAY"], 1.6)

    def test_normalizes_handicap_corners_with_line(self) -> None:
        candidate = self.normalizer.normalize_market(
            "Хендикап Корнери",
            "-1.5",
            {"1": 1.95, "2": 1.85},
            match_name="Bosnia and Herzegovina vs Italy",
        )
        self.assertIsNotNone(candidate)
        assert candidate is not None
        self.assertEqual(candidate.market_key, "CORNERS_AH_-1.5")
        self.assertEqual(candidate.outcomes["HOME"], 1.95)
        self.assertEqual(candidate.outcomes["AWAY"], 1.85)

    def test_normalizes_team_corners_market(self) -> None:
        candidate = self.normalizer.normalize_market(
            "Bosnia and Herzegovina - Брой Корнери 4.5",
            None,
            {"Над": 1.83, "Под": 1.95},
            match_name="Bosnia and Herzegovina vs Italy",
        )
        self.assertIsNotNone(candidate)
        assert candidate is not None
        self.assertEqual(candidate.market_key, "CORNERS_TEAM_HOME_OU_4.5")
        self.assertEqual(candidate.outcomes["OVER"], 1.83)
        self.assertEqual(candidate.outcomes["UNDER"], 1.95)


    def test_normalizes_english_singular_corner_1x2(self) -> None:
        candidate = self.normalizer.normalize_market(
            "Corner 1x2",
            "1",
            {"1": 3.6, "X": 9.0, "2": 1.44},
            match_name="Bosnia and Herzegovina vs Italy",
        )
        self.assertIsNotNone(candidate)
        assert candidate is not None
        self.assertEqual(candidate.market_key, "CORNERS_1X2")
        self.assertEqual(candidate.outcomes["HOME"], 3.6)
        self.assertEqual(candidate.outcomes["DRAW"], 9.0)
        self.assertEqual(candidate.outcomes["AWAY"], 1.44)

    def test_normalizes_english_singular_corner_handicap(self) -> None:
        candidate = self.normalizer.normalize_market(
            "Corner Handicap 1.5",
            "1.5",
            {"1 (+1.5)": 2.05, "2 (-1.5)": 1.70},
            match_name="Bosnia and Herzegovina vs Italy",
        )
        self.assertIsNotNone(candidate)
        assert candidate is not None
        self.assertEqual(candidate.market_key, "CORNERS_AH_+1.5")
        self.assertEqual(candidate.outcomes["HOME"], 2.05)
        self.assertEqual(candidate.outcomes["AWAY"], 1.70)

    def test_normalizes_total_away_corners_market_without_team_name(self) -> None:
        candidate = self.normalizer.normalize_market(
            "Total Away Corners",
            "6.5",
            {"Over": 2.12, "Under": 1.709},
            match_name="Bosnia and Herzegovina vs Italy",
        )
        self.assertIsNotNone(candidate)
        assert candidate is not None
        self.assertEqual(candidate.market_key, "CORNERS_TEAM_AWAY_OU_6.5")
        self.assertEqual(candidate.outcomes["OVER"], 2.12)
        self.assertEqual(candidate.outcomes["UNDER"], 1.709)


if __name__ == "__main__":
    unittest.main()
