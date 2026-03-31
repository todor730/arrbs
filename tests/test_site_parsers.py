from __future__ import annotations

import unittest

from config import ExtractorConfig
from extractors.sportmarket import SportmarketExtractor
from extractors.winbet import WinbetExtractor
from models import CollectionResult, PassiveResponse, PassiveWebSocketFrame


class SiteParserTests(unittest.TestCase):
    def test_winbet_parses_target_snapshot_endpoint(self) -> None:
        extractor = WinbetExtractor(ExtractorConfig(bookmaker="winbet", mode="passive_network"))
        collected = CollectionResult(
            mode="passive_network",
            page_title="winbet",
            page_url="https://winbet.bg/in-play/test-50005827566",
            visible_text_excerpt="",
            responses=[
                PassiveResponse(
                    url="https://winbet-api.egt-digital.com/api/sportsapi/public/sport-events/eventview/normalized/50005827566",
                    status=200,
                    resource_type="xhr",
                    content_type="application/json",
                    json_payload={
                        "eventId": "50005827566",
                        "homeTeam": "Queanbeyan City FC U23",
                        "awayTeam": "Canberra Croatia FC U23",
                        "marketsData": {
                            "m1": {
                                "marketName": "Full Time Result",
                                "outcomes": [
                                    {"name": "1", "odds": 1.36},
                                    {"name": "X", "odds": 3.45},
                                    {"name": "2", "odds": 10.5},
                                ],
                            },
                            "m2": {
                                "marketName": "Total Goals 2.5",
                                "specialValue": "2.5",
                                "outcomes": [
                                    {"name": "Над", "odds": 1.78},
                                    {"name": "Под", "odds": 2.04},
                                ],
                            },
                        },
                    },
                )
            ],
        )

        normalized = extractor.normalize(
            extractor.parse(
                collected,
                "https://winbet.bg/in-play/queanbeyan-city-fc-u23-vs-canberra-croatia-fc-u23-50005827566",
            )
        )

        self.assertEqual(normalized.match_name, "Queanbeyan City FC U23 vs Canberra Croatia FC U23")
        self.assertIn("1X2", normalized.markets)
        self.assertIn("OU_2.5", normalized.markets)
        self.assertEqual(normalized.markets["1X2"].outcomes["HOME"], 1.36)
        self.assertEqual(normalized.markets["OU_2.5"].outcomes["UNDER"], 2.04)

    def test_winbet_snapshot_parser_combines_markets_data_with_nested_markets(self) -> None:
        extractor = WinbetExtractor(ExtractorConfig(bookmaker="winbet", mode="passive_network"))
        payload = {
            "eventId": "50005777952",
            "homeTeam": "Bosnia and Herzegovina",
            "awayTeam": "Italy",
            "marketsData": {
                "m1": {
                    "marketName": "Full Time Result",
                    "outcomes": [
                        {"name": "1", "odds": 7.0},
                        {"name": "X", "odds": 4.25},
                        {"name": "2", "odds": 1.48},
                    ],
                }
            },
            "marketGroupsData": {
                "corners": {
                    "markets": [
                        {
                            "marketName": "Повече Корнери",
                            "outcomes": [
                                {"name": "1", "odds": 2.4},
                                {"name": "X", "odds": 7.5},
                                {"name": "2", "odds": 1.6},
                            ],
                        },
                        {
                            "marketName": "Хендикап Корнери",
                            "line": "-1.5",
                            "outcomes": [
                                {"name": "1", "odds": 1.95},
                                {"name": "2", "odds": 1.85},
                            ],
                        },
                    ]
                }
            },
        }

        normalized = extractor.normalize(
            extractor.parse(
                CollectionResult(
                    mode="passive_network",
                    page_title="winbet",
                    page_url="https://winbet.bg/sports/event/bosnia-&-herzegovina-vs-italy-50005777952",
                    visible_text_excerpt="",
                    responses=[
                        PassiveResponse(
                            url="https://winbet-api.egt-digital.com/api/sportsapi/public/sport-events/eventview/normalized/50005777952",
                            status=200,
                            resource_type="xhr",
                            content_type="application/json",
                            json_payload=payload,
                        )
                    ],
                ),
                "https://winbet.bg/sports/event/bosnia-&-herzegovina-vs-italy-50005777952",
            )
        )

        self.assertIn("1X2", normalized.markets)
        self.assertIn("CORNERS_1X2", normalized.markets)
        self.assertIn("CORNERS_AH_-1.5", normalized.markets)

    def test_winbet_team_corner_lines_are_extracted_from_nested_specifiers(self) -> None:
        extractor = WinbetExtractor(ExtractorConfig(bookmaker="winbet", mode="passive_network"))
        payload = {
            "eventId": "50005777952",
            "homeTeam": "Bosnia and Herzegovina",
            "awayTeam": "Italy",
            "marketGroupsData": {
                "corners": {
                    "markets": [
                        {
                            "marketName": "Bosnia & Herzegovina - Total Corners",
                            "specifier": {"value": "3.5"},
                            "outcomes": [
                                {"name": "Над", "odds": 1.80},
                                {"name": "Под", "odds": 1.91},
                            ],
                        },
                        {
                            "marketName": "Italy - Total Corners",
                            "marketSpecifier": "5.5",
                            "outcomes": [
                                {"name": "Над", "odds": 1.80},
                                {"name": "Под", "odds": 1.90},
                            ],
                        },
                    ]
                }
            },
        }

        normalized = extractor.normalize(
            extractor.parse(
                CollectionResult(
                    mode="passive_network",
                    page_title="winbet",
                    page_url="https://winbet.bg/sports/event/bosnia-&-herzegovina-vs-italy-50005777952",
                    visible_text_excerpt="",
                    responses=[
                        PassiveResponse(
                            url="https://winbet-api.egt-digital.com/api/sportsapi/public/sport-events/eventview/normalized/50005777952",
                            status=200,
                            resource_type="xhr",
                            content_type="application/json",
                            json_payload=payload,
                        )
                    ],
                ),
                "https://winbet.bg/sports/event/bosnia-&-herzegovina-vs-italy-50005777952",
            )
        )

        self.assertIn("CORNERS_TEAM_HOME_OU_3.5", normalized.markets)
        self.assertIn("CORNERS_TEAM_AWAY_OU_5.5", normalized.markets)

    def test_sportmarket_parses_websocket_offer_frames(self) -> None:
        extractor = SportmarketExtractor(ExtractorConfig(bookmaker="sportmarket", mode="passive_network"))
        event_id = "2026-03-31,10079270,10028568"
        collected = CollectionResult(
            mode="passive_network",
            page_title="sportmarket",
            page_url=f"https://pro.sportmarket.com/sportsbook/football/AU/10002376/{event_id}?origin=sportsbook",
            visible_text_excerpt="Trade Sportsbook Orders QuietStorm",
            websocket_frames=[
                PassiveWebSocketFrame(
                    url="wss://pro.sportmarket.com/cpricefeed/?token=abc",
                    direction="in",
                    json_payload=[
                        [
                            "event",
                            ["fb", event_id],
                            {
                                "event_name": "Queanbeyan City FC U23 vs. Canberra Croatia FC U23",
                                "home": "Queanbeyan City FC U23",
                                "away": "Canberra Croatia FC U23",
                            },
                        ],
                        [
                            "offers_event",
                            [10002376, "fb", event_id],
                            {
                                "wdw": [[None, [["h", 1.36], ["d", 3.45], ["a", 10.5]]]],
                                "oe": [[None, [["even", 2.49], ["odd", 1.51]]]],
                                "ahou": [[6, [["over", 2.04], ["under", 1.78]]]],
                                "ah": [[-2, [["h", 1.37], ["a", 2.88]]]],
                            },
                        ],
                        [
                            "offers_event",
                            [10002376, "fb_corn", event_id],
                            {
                                "wdw": [[None, [["h", 2.4], ["d", 7.5], ["a", 1.6]]]],
                                "ah": [[-6, [["h", 1.95], ["a", 1.85]]]],
                            },
                        ],
                        [
                            "offers_event",
                            [10002376, "fb_ht", event_id],
                            {
                                "ahou": [[2, [["over", 1.91], ["under", 1.83]]]],
                            },
                        ],
                    ],
                    text_excerpt="sample",
                )
            ],
        )

        normalized = extractor.normalize(
            extractor.parse(
                collected,
                f"https://pro.sportmarket.com/sportsbook/football/AU/10002376/{event_id}?origin=sportsbook",
            )
        )

        self.assertEqual(normalized.match_name, "Queanbeyan City FC U23 vs. Canberra Croatia FC U23")
        self.assertIn("1X2", normalized.markets)
        self.assertIn("OE", normalized.markets)
        self.assertIn("OU_1.5", normalized.markets)
        self.assertIn("HT_OU_0.5", normalized.markets)
        self.assertIn("AH_-0.5", normalized.markets)
        self.assertIn("CORNERS_1X2", normalized.markets)
        self.assertIn("CORNERS_AH_-1.5", normalized.markets)
        self.assertEqual(normalized.markets["1X2"].outcomes["HOME"], 1.36)
        self.assertEqual(normalized.markets["OU_1.5"].outcomes["OVER"], 2.04)

    def test_sportmarket_reports_unsupported_corner_codes_in_warnings(self) -> None:
        extractor = SportmarketExtractor(ExtractorConfig(bookmaker="sportmarket", mode="passive_network"))
        event_id = "2026-03-31,427,425"
        raw = extractor.parse(
            CollectionResult(
                mode="passive_network",
                page_title="sportmarket",
                page_url=f"https://pro.sportmarket.com/sportsbook/football/-/301/{event_id}?subsport=corners",
                visible_text_excerpt="Trade Sportsbook Orders QuietStorm",
                websocket_frames=[
                    PassiveWebSocketFrame(
                        url="wss://pro.sportmarket.com/cpricefeed/?token=abc",
                        direction="in",
                        json_payload=[
                            [
                                "offers_event",
                                [301, "fb_corn", event_id],
                                {
                                    "wdw": [[None, [["h", 2.4], ["d", 7.5], ["a", 1.6]]]],
                                    "mystery": [[14, [["over", 1.98], ["under", 1.819]]]],
                                },
                            ]
                        ],
                    )
                ],
            ),
            f"https://pro.sportmarket.com/sportsbook/football/-/301/{event_id}?subsport=corners",
        )

        self.assertIn("fb_corn", raw.metadata["ignored_offer_codes"])
        self.assertIn("mystery", raw.metadata["ignored_offer_codes"]["fb_corn"])
        self.assertTrue(any("unsupported fb_corn codes" in warning for warning in raw.warnings))

    def test_sportmarket_parses_team_corner_total_codes(self) -> None:
        extractor = SportmarketExtractor(ExtractorConfig(bookmaker="sportmarket", mode="passive_network"))
        event_id = "2026-03-31,427,425"
        normalized = extractor.normalize(
            extractor.parse(
                CollectionResult(
                    mode="passive_network",
                    page_title="sportmarket",
                    page_url=f"https://pro.sportmarket.com/sportsbook/football/-/301/{event_id}?subsport=corners",
                    visible_text_excerpt="Trade Sportsbook Orders QuietStorm",
                    websocket_frames=[
                        PassiveWebSocketFrame(
                            url="wss://pro.sportmarket.com/cpricefeed/?token=abc",
                            direction="in",
                            json_payload=[
                                [
                                    "event",
                                    ["fb", event_id],
                                    {
                                        "event_name": "Bosnia and Herzegovina vs. Italy",
                                        "home": "Bosnia and Herzegovina",
                                        "away": "Italy",
                                    },
                                ],
                                [
                                    "offers_event",
                                    [301, "fb_corn", event_id],
                                    {
                                        "thc": [[14, [["over", 1.943], ["under", 1.840]]]],
                                        "tac": [[26, [["over", 2.120], ["under", 1.709]]]],
                                    },
                                ],
                            ],
                        )
                    ],
                ),
                f"https://pro.sportmarket.com/sportsbook/football/-/301/{event_id}?subsport=corners",
            )
        )

        self.assertIn("CORNERS_TEAM_HOME_OU_3.5", normalized.markets)
        self.assertIn("CORNERS_TEAM_AWAY_OU_6.5", normalized.markets)
        self.assertEqual(normalized.markets["CORNERS_TEAM_HOME_OU_3.5"].outcomes["OVER"], 1.943)
        self.assertEqual(normalized.markets["CORNERS_TEAM_AWAY_OU_6.5"].outcomes["UNDER"], 1.709)


if __name__ == "__main__":
    unittest.main()
