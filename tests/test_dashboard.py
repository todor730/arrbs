from __future__ import annotations

import unittest

from dashboard import (
    build_dashboard_comparison,
    build_arb_betslip_request,
    build_market_changes,
    extract_json_object,
    filter_corners_markets,
    filter_full_time_markets,
    filter_half_time_markets,
    format_arb_row_label,
    format_all_lines_text,
    format_changes_text,
    format_corners_text,
    format_full_time_text,
    format_grouped_market_tables,
    format_half_time_text,
    is_suspicious_sportmarket_market,
    ordered_outcome_items,
    merge_monitored_event,
    normalized_event_from_dict,
)
from models import ArbitrageOpportunity, NormalizedEvent, NormalizedMarket, RawMarket


class DashboardTests(unittest.TestCase):
    def test_filters_exclude_oe(self) -> None:
        markets = {
            "1X2": NormalizedMarket(market_key="1X2", line=None, outcomes={"HOME": 1.1}),
            "OE": NormalizedMarket(market_key="OE", line=None, outcomes={"ODD": 1.9, "EVEN": 1.9}),
            "HT_OU_0.5": NormalizedMarket(market_key="HT_OU_0.5", line="0.5", outcomes={"OVER": 1.8, "UNDER": 1.9}),
            "CORNERS_OE": NormalizedMarket(market_key="CORNERS_OE", line=None, outcomes={"ODD": 1.9, "EVEN": 1.9}),
            "CORNERS_OU_10.5": NormalizedMarket(market_key="CORNERS_OU_10.5", line="10.5", outcomes={"OVER": 1.9, "UNDER": 1.9}),
        }
        self.assertEqual(set(filter_full_time_markets(markets)), {"1X2"})
        self.assertEqual(set(filter_half_time_markets(markets)), {"HT_OU_0.5"})
        self.assertEqual(set(filter_corners_markets(markets)), {"CORNERS_OU_10.5"})

    def test_dashboard_compare_keeps_cross_book_only(self) -> None:
        left = NormalizedEvent(
            bookmaker="winbet",
            event_id="1",
            match_name="A vs B",
            source_url="https://winbet",
            status="ok",
            warnings=[],
            markets={"OU_2.5": NormalizedMarket(market_key="OU_2.5", line="2.5", outcomes={"OVER": 2.2, "UNDER": 1.6})},
        )
        right = NormalizedEvent(
            bookmaker="sportmarket",
            event_id="1",
            match_name="A vs B",
            source_url="https://sportmarket",
            status="ok",
            warnings=[],
            markets={"OU_2.5": NormalizedMarket(market_key="OU_2.5", line="2.5", outcomes={"OVER": 1.7, "UNDER": 2.4})},
        )
        comparison = build_dashboard_comparison(winbet_event=left, sportmarket_event=right, bankroll=100.0)
        self.assertEqual(len(comparison.arbitrage_opportunities), 1)

    def test_build_market_changes_detects_added_removed_and_updated(self) -> None:
        previous = {
            "winbet_ft": NormalizedEvent(
                bookmaker="winbet",
                event_id="1",
                match_name="A vs B",
                source_url="https://winbet",
                status="ok",
                warnings=[],
                markets={
                    "OU_2.5": NormalizedMarket(market_key="OU_2.5", line="2.5", outcomes={"OVER": 1.91, "UNDER": 1.87}),
                    "BTTS": NormalizedMarket(market_key="BTTS", line=None, outcomes={"YES": 1.95, "NO": 1.75}),
                },
            )
        }
        current = {
            "winbet_ft": NormalizedEvent(
                bookmaker="winbet",
                event_id="1",
                match_name="A vs B",
                source_url="https://winbet",
                status="ok",
                warnings=[],
                markets={
                    "OU_2.5": NormalizedMarket(market_key="OU_2.5", line="2.5", outcomes={"OVER": 2.01, "UNDER": 1.87}),
                    "1X2": NormalizedMarket(market_key="1X2", line=None, outcomes={"HOME": 1.8, "DRAW": 3.3, "AWAY": 4.4}),
                },
            )
        }

        changes = build_market_changes(previous, current)

        self.assertEqual([change.change_type for change in changes], ["added", "removed", "odds_changed"])
        self.assertEqual(changes[0].market_key, "1X2")
        self.assertEqual(changes[1].market_key, "BTTS")
        self.assertEqual(changes[2].details, "OVER 1.910 -> 2.010")

    def test_format_changes_text_handles_initial_and_empty_delta(self) -> None:
        initial_text = format_changes_text([], is_initial_snapshot=True)
        steady_text = format_changes_text([], is_initial_snapshot=False)

        self.assertIn("Initial snapshot loaded.", initial_text)
        self.assertIn("No market changes detected", steady_text)

    def test_merge_monitored_event_keeps_previous_good_sportmarket_prices(self) -> None:
        previous = NormalizedEvent(
            bookmaker="sportmarket",
            event_id="1",
            match_name="Bosnia and Herzegovina vs Italy",
            source_url="https://pro.sportmarket.com/sportsbook/football/-/301/2026-03-31,427,425",
            status="ok",
            warnings=[],
            markets={
                "1X2": NormalizedMarket(
                    market_key="1X2",
                    line=None,
                    outcomes={"HOME": 8.856, "DRAW": 4.437, "AWAY": 1.481},
                ),
                "BTTS": NormalizedMarket(
                    market_key="BTTS",
                    line=None,
                    outcomes={"YES": 2.256, "NO": 1.746},
                ),
            },
        )
        current = NormalizedEvent(
            bookmaker="sportmarket",
            event_id="1",
            match_name="Bosnia and Herzegovina vs Italy",
            source_url="https://pro.sportmarket.com/sportsbook/football/-/301/2026-03-31,427,425",
            status="ok",
            warnings=["delta-only tick"],
            markets={
                "1X2": NormalizedMarket(
                    market_key="1X2",
                    line=None,
                    outcomes={"HOME": 2.0, "DRAW": 2.0, "AWAY": 2.0},
                ),
                "BTTS": NormalizedMarket(
                    market_key="BTTS",
                    line=None,
                    outcomes={"YES": 2.240, "NO": 1.760},
                ),
            },
        )

        merged = merge_monitored_event(previous, current)

        self.assertEqual(merged.markets["1X2"].outcomes["HOME"], 8.856)
        self.assertEqual(merged.markets["1X2"].outcomes["DRAW"], 4.437)
        self.assertEqual(merged.markets["1X2"].outcomes["AWAY"], 1.481)
        self.assertEqual(merged.markets["BTTS"].outcomes["YES"], 2.240)
        self.assertEqual(merged.markets["BTTS"].outcomes["NO"], 1.760)

    def test_marks_equal_three_way_sportmarket_prices_as_suspicious(self) -> None:
        current = NormalizedMarket(
            market_key="1X2",
            line=None,
            outcomes={"HOME": 2.0, "DRAW": 2.0, "AWAY": 2.0},
        )
        previous = NormalizedMarket(
            market_key="1X2",
            line=None,
            outcomes={"HOME": 8.856, "DRAW": 4.437, "AWAY": 1.481},
        )

        self.assertTrue(is_suspicious_sportmarket_market("1X2", current, previous))

    def test_merge_monitored_event_keeps_previous_on_partial_refresh(self) -> None:
        previous = NormalizedEvent(
            bookmaker="winbet",
            event_id="1",
            match_name="A vs B",
            source_url="https://winbet",
            status="ok",
            warnings=[],
            markets={
                "1X2": NormalizedMarket(
                    market_key="1X2",
                    line=None,
                    outcomes={"HOME": 2.2, "DRAW": 3.3, "AWAY": 3.4},
                )
            },
        )
        current = NormalizedEvent(
            bookmaker="winbet",
            event_id="1",
            match_name="A vs B",
            source_url="https://winbet",
            status="partial",
            warnings=["no fresh snapshot"],
            markets={},
        )

        merged = merge_monitored_event(previous, current)

        self.assertEqual(merged.status, "ok")
        self.assertEqual(merged.markets["1X2"].outcomes["HOME"], 2.2)

    def test_extract_json_object_ignores_non_json_prefix(self) -> None:
        payload = extract_json_object("warning line\n{\n  \"bookmaker\": \"winbet\",\n  \"markets\": {}\n}")

        self.assertEqual(payload["bookmaker"], "winbet")

    def test_normalized_event_from_dict_rebuilds_markets(self) -> None:
        event = normalized_event_from_dict(
            {
                "bookmaker": "sportmarket",
                "event_id": "2026-03-31,427,425",
                "match_name": "Bosnia and Herzegovina vs Italy",
                "source_url": "https://pro.sportmarket.com/sportsbook/football/-/301/2026-03-31,427,425",
                "status": "ok",
                "warnings": ["ok"],
                "markets": {
                    "1X2": {
                        "line": None,
                        "outcomes": {"HOME": 8.856, "DRAW": 4.437, "AWAY": 1.481},
                        "source_markets": ["1X2"],
                    }
                },
                "raw_markets": [
                    {
                        "name": "1X2",
                        "line": None,
                        "outcomes": {"HOME": 8.856, "DRAW": 4.437, "AWAY": 1.481},
                        "source": "ws",
                    }
                ],
            }
        )

        self.assertEqual(event.bookmaker, "sportmarket")
        self.assertIn("1X2", event.markets)
        self.assertEqual(event.markets["1X2"].outcomes["HOME"], 8.856)
        self.assertEqual(event.raw_markets[0].source, "ws")

    def test_all_lines_text_includes_raw_winbet_corner_markets(self) -> None:
        winbet = NormalizedEvent(
            bookmaker="winbet",
            event_id="1",
            match_name="A vs B",
            source_url="https://winbet",
            status="ok",
            warnings=[],
            markets={
                "OU_8.5": NormalizedMarket(market_key="OU_8.5", line="8.5", outcomes={"OVER": 1.574, "UNDER": 2.470}),
                "OU_9.0": NormalizedMarket(market_key="OU_9.0", line="9.0", outcomes={"OVER": 1.724, "UNDER": 2.136}),
            },
            raw_markets=[
                RawMarket(
                    name="1-ви Корнер",
                    line=None,
                    outcomes={"A": 2.30, "Без Корнер": 67.0, "B": 1.55},
                    source="snapshot",
                ),
                RawMarket(
                    name="Хендикап Корнери",
                    line="+1.5",
                    outcomes={"A (+1.5)": 2.05, "B (-1.5)": 1.70},
                    source="snapshot",
                ),
            ],
        )
        sportmarket = NormalizedEvent(
            bookmaker="sportmarket",
            event_id="1",
            match_name="A vs B",
            source_url="https://sportmarket",
            status="ok",
            warnings=[],
            markets={
                "OU_8.5": NormalizedMarket(market_key="OU_8.5", line="8.5", outcomes={"OVER": 1.610, "UNDER": 2.380}),
                "OU_9.0": NormalizedMarket(market_key="OU_9.0", line="9.0", outcomes={"OVER": 1.760, "UNDER": 2.080}),
            },
        )

        rendered = format_all_lines_text(winbet, sportmarket, sportmarket, sportmarket)

        self.assertIn("FULL-TIME GROUPED LINES", rendered)
        self.assertIn("OU", rendered)
        self.assertIn("Line | Winbet OVER", rendered)
        self.assertIn("8.5  | 1.574", rendered)
        self.assertIn("WINBET RAW CORNERS", rendered)
        self.assertIn("1-ви Корнер", rendered)
        self.assertIn("Хендикап Корнери", rendered)

    def test_grouped_corners_table_shows_unmatched_families(self) -> None:
        winbet = {
            "CORNERS_AH_+1.5": NormalizedMarket(
                market_key="CORNERS_AH_+1.5",
                line="+1.5",
                outcomes={"HOME": 2.05, "AWAY": 1.70},
            )
        }
        sportmarket = {
            "CORNERS_1X2": NormalizedMarket(
                market_key="CORNERS_1X2",
                line=None,
                outcomes={"HOME": 2.40, "DRAW": 7.50, "AWAY": 1.60},
            )
        }

        rendered = "\n".join(
            format_grouped_market_tables(
                "Corners",
                winbet,
                sportmarket,
                left_label="Winbet",
                right_label="Sportmarket",
            )
        )

        self.assertIn("CORNERS 1X2", rendered)
        self.assertIn("CORNERS AH", rendered)
        self.assertIn("Sportmarket HOME", rendered)

    def test_ordered_outcomes_keep_home_then_draw_then_away(self) -> None:
        ordered = ordered_outcome_items({"AWAY": 1.4, "HOME": 3.6, "DRAW": 9.0})

        self.assertEqual([name for name, _value in ordered], ["HOME", "DRAW", "AWAY"])

    def test_half_time_text_uses_grouped_table_layout(self) -> None:
        rendered = format_half_time_text(
            NormalizedEvent(
                bookmaker="sportmarket",
                event_id="1",
                match_name="A vs B",
                source_url="https://sportmarket",
                status="ok",
                warnings=[],
                markets={
                    "HT_OU_0.5": NormalizedMarket(
                        market_key="HT_OU_0.5",
                        line="0.5",
                        outcomes={"OVER": 1.91, "UNDER": 1.83},
                    ),
                    "HT_OU_1.5": NormalizedMarket(
                        market_key="HT_OU_1.5",
                        line="1.5",
                        outcomes={"OVER": 2.75, "UNDER": 1.40},
                    ),
                },
                raw_markets=[RawMarket(name="Half-Time Asian Total Goals", line="0.5", outcomes={"Over": 1.91, "Under": 1.83}, source="ws")],
            ),
            enabled=True,
        )

        self.assertIn("Half-Time", rendered)
        self.assertIn("Line | Sportmarket OVER", rendered)
        self.assertIn("0.5  | 1.910", rendered)
        self.assertIn("SPORTMARKET RAW HALF-TIME", rendered)

    def test_full_time_and_corners_tabs_include_raw_sections(self) -> None:
        winbet = NormalizedEvent(
            bookmaker="winbet",
            event_id="1",
            match_name="A vs B",
            source_url="https://winbet",
            status="ok",
            warnings=[],
            markets={"OU_2.5": NormalizedMarket(market_key="OU_2.5", line="2.5", outcomes={"OVER": 1.90, "UNDER": 1.90})},
            raw_markets=[
                RawMarket(name="Total Goals 2.5", line="2.5", outcomes={"Over": 1.90, "Under": 1.90}, source="snapshot"),
                RawMarket(name="Corner 1x2", line="1", outcomes={"1": 3.6, "X": 9.0, "2": 1.44}, source="snapshot"),
            ],
        )
        sportmarket_ft = NormalizedEvent(
            bookmaker="sportmarket",
            event_id="1",
            match_name="A vs B",
            source_url="https://sportmarket",
            status="ok",
            warnings=[],
            markets={"OU_2.5": NormalizedMarket(market_key="OU_2.5", line="2.5", outcomes={"OVER": 1.95, "UNDER": 1.85})},
            raw_markets=[RawMarket(name="Asian Total Goals", line="2.5", outcomes={"Over": 1.95, "Under": 1.85}, source="ws")],
        )
        sportmarket_corners = NormalizedEvent(
            bookmaker="sportmarket",
            event_id="1",
            match_name="A vs B",
            source_url="https://sportmarket/corners",
            status="ok",
            warnings=[],
            markets={"CORNERS_1X2": NormalizedMarket(market_key="CORNERS_1X2", line=None, outcomes={"HOME": 2.4, "DRAW": 7.5, "AWAY": 1.6})},
            raw_markets=[RawMarket(name="Corners 1X2", line=None, outcomes={"Home": 2.4, "Draw": 7.5, "Away": 1.6}, source="ws")],
        )

        full_time_rendered = format_full_time_text(winbet, sportmarket_ft)
        corners_rendered = format_corners_text(winbet, sportmarket_corners)

        self.assertIn("WINBET RAW FULL-TIME", full_time_rendered)
        self.assertIn("SPORTMARKET RAW FULL-TIME", full_time_rendered)
        self.assertIn("WINBET RAW CORNERS", corners_rendered)
        self.assertIn("SPORTMARKET RAW CORNERS", corners_rendered)

    def test_build_arb_betslip_request_uses_correct_monitor_pages(self) -> None:
        request = build_arb_betslip_request(
            ArbitrageOpportunity(
                market_key="CORNERS_AH_+2.5",
                line="+2.5",
                outcomes={"HOME": 2.03, "AWAY": 2.10},
                bookmakers={"HOME": "sportmarket", "AWAY": "winbet"},
                implied_sum=0.9688,
                arb_percentage=3.12,
                payout=103.12,
                profit=3.12,
                bankroll=100.0,
                stakes=None,  # type: ignore[arg-type]
            ),
            {
                "winbet_ft": NormalizedEvent(
                    bookmaker="winbet",
                    event_id="1",
                    match_name="Bosnia and Herzegovina vs Italy",
                    source_url="https://winbet",
                    status="ok",
                    warnings=[],
                    markets={
                        "CORNERS_AH_+2.5": NormalizedMarket(
                            market_key="CORNERS_AH_+2.5",
                            line="+2.5",
                            outcomes={"HOME": 1.70, "AWAY": 2.10},
                            source_markets=["Corner Handicap"],
                        )
                    },
                ),
                "sportmarket_corners": NormalizedEvent(
                    bookmaker="sportmarket",
                    event_id="1",
                    match_name="Bosnia and Herzegovina vs Italy",
                    source_url="https://sportmarket/corners",
                    status="ok",
                    warnings=[],
                    markets={
                        "CORNERS_AH_+2.5": NormalizedMarket(
                            market_key="CORNERS_AH_+2.5",
                            line="+2.5",
                            outcomes={"HOME": 2.03, "AWAY": 1.80},
                            source_markets=["Corners Asian Handicap"],
                        )
                    },
                ),
            },
            cookie_text="cookie-data",
        )

        self.assertEqual(len(request["selections"]), 2)
        self.assertEqual(request["selections"][0]["bookmaker"], "sportmarket")
        self.assertEqual(request["selections"][0]["url"], "https://sportmarket/corners")
        self.assertEqual(request["selections"][1]["bookmaker"], "winbet")
        self.assertEqual(request["cookie_text"], "cookie-data")

    def test_format_arb_row_label_keeps_biggest_details_inline(self) -> None:
        rendered = format_arb_row_label(
            ArbitrageOpportunity(
                market_key="CORNERS_AH_+2.5",
                line="+2.5",
                outcomes={"HOME": 2.03, "AWAY": 2.10},
                bookmakers={"HOME": "sportmarket", "AWAY": "winbet"},
                implied_sum=0.9688,
                arb_percentage=3.12,
                payout=103.12,
                profit=3.12,
                bankroll=100.0,
                stakes=None,  # type: ignore[arg-type]
            ),
            index=1,
        )

        self.assertIn("1. CORNERS_AH_+2.5", rendered)
        self.assertIn("HOME 2.030 @ sportmarket", rendered)
        self.assertIn("AWAY 2.100 @ winbet", rendered)


if __name__ == "__main__":
    unittest.main()
