from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from config import DOM_WATCH_MODE, PASSIVE_NETWORK_MODE, ExtractorConfig
from extractors.base import BaseExtractor
from extractors.dom_watcher import DomWatcherCollector
from extractors.passive_network import PassiveNetworkListenerCollector
from models import CollectionResult, RawEvent, RawMarket
from utils import canonical_line_value, extract_numeric_tokens


class WinbetExtractor(BaseExtractor):
    """Winbet extractor with passive-network first and DOM fallback."""

    bookmaker = "winbet"
    event_id_patterns = (
        re.compile(r"/event/[^/?#]*/(\d{5,})", re.IGNORECASE),
        re.compile(r"/in-play/[^/?#]*/(\d{5,})", re.IGNORECASE),
        re.compile(r"(\d{5,})"),
    )

    def __init__(self, config: ExtractorConfig) -> None:
        super().__init__(config)
        self.passive_collector = PassiveNetworkListenerCollector()
        self.dom_collector = DomWatcherCollector()

    def collect(self, session, url: str) -> CollectionResult:
        return self.collect_from_page(page=session.page, url=url, navigate=True)

    def prepare_page_interactions(self, page, *, navigate: bool) -> None:
        self._warmup_winbet_sections(page, navigate=navigate)

    def parse(self, collected: CollectionResult, url: str) -> RawEvent:
        if self.config.mode == DOM_WATCH_MODE:
            return self.parse_generic_dom_event(collected, url)

        event_id = self.extract_event_id(url)
        match_name: str | None = self._extract_match_name_from_url(url)
        raw_markets: list[RawMarket] = []

        for response in collected.responses:
            if not self.site_profile.matches_snapshot_endpoint(response.url):
                continue
            payload = response.json_payload
            if not isinstance(payload, Mapping):
                continue
            payload_match_name = self._extract_match_name(payload)
            if payload_match_name:
                match_name = payload_match_name
            raw_markets.extend(self._extract_winbet_snapshot_markets(payload, response.url))

        if not raw_markets:
            generic_network = self.parse_generic_network_event(
                collected,
                url,
                base_warnings=["Winbet-specific payload parser did not match; using generic passive parser."],
            )
            generic_network.match_name = self._extract_match_name_from_url(url) or generic_network.match_name
            if generic_network.markets:
                return generic_network
            dom_event = self.parse_generic_dom_event(
                collected,
                url,
                base_warnings=["Passive Winbet payload not matched; using DOM fallback."],
            )
            dom_event.match_name = self._extract_match_name_from_url(url) or dom_event.match_name
            return dom_event

        return RawEvent(
            bookmaker=self.bookmaker,
            event_id=event_id,
            match_name=match_name or self._extract_match_name_from_url(url),
            source_url=url,
            status="ok",
            warnings=list(collected.warnings),
            markets=self._merge_duplicate_raw_markets(raw_markets),
            metadata={"mode": collected.mode, "parser": "winbet_payload"},
        )

    def _extract_match_name_from_url(self, url: str) -> str | None:
        match = re.search(r"/(?:event|in-play)/([^/?#]+)-(\d{5,})", url, re.IGNORECASE)
        if not match:
            return None
        slug = match.group(1)
        slug = slug.replace("&", " & ")
        slug = re.sub(r"-vs-", " vs ", slug, flags=re.IGNORECASE)
        slug = slug.replace("-", " ")
        slug = re.sub(r"\s+", " ", slug).strip()
        return slug.title() if slug else None

    def _extract_winbet_snapshot_markets(self, payload: Mapping[str, Any], source: str) -> list[RawMarket]:
        markets: list[RawMarket] = []
        markets_data = payload.get("marketsData")
        if isinstance(markets_data, Mapping):
            for market_node in markets_data.values():
                parsed = self._parse_winbet_market_node(market_node, source)
                if parsed is not None:
                    markets.append(parsed)
        markets.extend(self._extract_winbet_markets(payload, source))
        return self._merge_duplicate_raw_markets(markets)

    def _extract_winbet_markets(self, payload: Mapping[str, Any], source: str) -> list[RawMarket]:
        markets: list[RawMarket] = []
        for node in self._walk_candidates(payload):
            parsed = self._parse_winbet_market_node(node, source)
            if parsed is not None:
                markets.append(parsed)
        return markets

    def _parse_winbet_market_node(self, node: Any, source: str) -> RawMarket | None:
        if not isinstance(node, Mapping):
            return None
        market_name = node.get("name") or node.get("marketName") or node.get("title")
        if not isinstance(market_name, str):
            return None
        selections = node.get("selections") or node.get("outcomes") or node.get("bets")
        if not isinstance(selections, list):
            return None
        outcomes: dict[str, float] = {}
        for selection in selections:
            if not isinstance(selection, Mapping):
                continue
            selection_name = selection.get("name") or selection.get("label") or selection.get("title")
            odds_value = (
                selection.get("odds")
                or selection.get("price")
                or selection.get("value")
                or selection.get("currentPrice")
            )
            from utils import coerce_decimal_odds
            odds = coerce_decimal_odds(odds_value)
            if isinstance(selection_name, str) and odds is not None:
                outcomes[selection_name] = odds
        if len(outcomes) < 2:
            return None
        line = self._extract_winbet_line(node, market_name)
        return RawMarket(name=market_name, line=line, outcomes=outcomes, source=source)

    def _extract_winbet_line(self, node: Mapping[str, Any], market_name: str) -> str | None:
        signed = "handicap" in market_name.lower() or "хендикап" in market_name.lower()
        direct_candidates = (
            node.get("line"),
            node.get("specialValue"),
            node.get("points"),
            node.get("point"),
            node.get("total"),
            node.get("value"),
            node.get("marketSpecifier"),
            node.get("specifier"),
            node.get("specifierValue"),
            node.get("attributeValue"),
        )
        for candidate in direct_candidates:
            normalized = self._normalize_line_candidate(candidate, signed=signed)
            if normalized is not None:
                return normalized

        nested = self._search_nested_line_candidate(node, signed=signed)
        if nested is not None:
            return nested

        tokens = extract_numeric_tokens(market_name)
        for token in reversed(tokens):
            normalized = canonical_line_value(token, signed=signed)
            if normalized is not None:
                return normalized
        return None

    def _search_nested_line_candidate(self, value: Any, *, signed: bool, depth: int = 0) -> str | None:
        if depth > 3:
            return None
        if isinstance(value, Mapping):
            for key, nested in value.items():
                key_text = str(key).lower()
                if any(hint in key_text for hint in ("line", "special", "point", "total", "handicap", "specifier", "attribute", "value")):
                    normalized = self._normalize_line_candidate(nested, signed=signed)
                    if normalized is not None:
                        return normalized
                nested_result = self._search_nested_line_candidate(nested, signed=signed, depth=depth + 1)
                if nested_result is not None:
                    return nested_result
        elif isinstance(value, list):
            for item in value:
                nested_result = self._search_nested_line_candidate(item, signed=signed, depth=depth + 1)
                if nested_result is not None:
                    return nested_result
        return None

    @staticmethod
    def _normalize_line_candidate(value: Any, *, signed: bool) -> str | None:
        if isinstance(value, (str, int, float)):
            return canonical_line_value(value, signed=signed)
        return None

    def _walk_candidates(self, payload: Any) -> list[Any]:
        candidates: list[Any] = []
        if isinstance(payload, Mapping):
            if isinstance(payload.get("markets"), list):
                candidates.extend(payload["markets"])
            if isinstance(payload.get("sportEvents"), list):
                for event in payload["sportEvents"]:
                    if isinstance(event, Mapping) and isinstance(event.get("markets"), list):
                        candidates.extend(event["markets"])
            for value in payload.values():
                candidates.extend(self._walk_candidates(value))
        elif isinstance(payload, list):
            for item in payload:
                candidates.extend(self._walk_candidates(item))
        return candidates

    def _warmup_winbet_sections(self, page, *, navigate: bool) -> None:
        section_names = ("Корнери", "Полувреме", "Всички")
        for label in section_names:
            if self._click_section(page, label):
                page.wait_for_timeout(500 if navigate else 250)

    @staticmethod
    def _click_section(page, label: str) -> bool:
        selectors = (
            lambda: page.get_by_role("tab", name=label),
            lambda: page.get_by_text(label, exact=True),
            lambda: page.locator(f"text={label}"),
        )
        for factory in selectors:
            try:
                locator = factory()
                if locator.count() <= 0:
                    continue
                locator.first.click(timeout=1_500)
                return True
            except Exception:
                continue
        return False
