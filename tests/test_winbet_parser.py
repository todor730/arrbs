from __future__ import annotations

import unittest

from config import ExtractorConfig
from extractors.winbet import WinbetExtractor


class WinbetExtractorTests(unittest.TestCase):
    def test_extracts_match_name_from_url_slug(self) -> None:
        extractor = WinbetExtractor(ExtractorConfig(bookmaker="winbet", mode="passive_network"))
        match_name = extractor._extract_match_name_from_url(
            "https://winbet.bg/sports/event/bosnia-&-herzegovina-vs-italy-50005777952"
        )
        self.assertEqual(match_name, "Bosnia & Herzegovina Vs Italy")

    def test_extracts_match_name_from_in_play_url_slug(self) -> None:
        extractor = WinbetExtractor(ExtractorConfig(bookmaker="winbet", mode="passive_network"))
        match_name = extractor._extract_match_name_from_url(
            "https://winbet.bg/in-play/queanbeyan-city-fc-u23-vs-canberra-croatia-fc-u23-50005827566"
        )
        self.assertEqual(match_name, "Queanbeyan City Fc U23 Vs Canberra Croatia Fc U23")

    def test_warmup_clicks_winbet_sections_in_order(self) -> None:
        extractor = WinbetExtractor(ExtractorConfig(bookmaker="winbet", mode="passive_network"))
        clicked: list[str] = []

        class FakeLocator:
            def __init__(self, label: str) -> None:
                self.label = label

            def count(self) -> int:
                return 1

            @property
            def first(self):
                return self

            def click(self, timeout: int) -> None:
                clicked.append(self.label)

        class FakePage:
            def get_by_role(self, role: str, name: str):
                return FakeLocator(name)

            def get_by_text(self, label: str, exact: bool = False):
                return FakeLocator(label)

            def locator(self, selector: str):
                return FakeLocator(selector)

            def wait_for_timeout(self, timeout_ms: int) -> None:
                return None

        extractor.prepare_page_interactions(FakePage(), navigate=True)

        self.assertEqual(clicked, ["Корнери", "Полувреме", "Всички"])


if __name__ == "__main__":
    unittest.main()
