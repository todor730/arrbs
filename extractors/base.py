from __future__ import annotations

import abc
import logging
import re
from collections.abc import Mapping, Sequence
from typing import Any

from browser import BrowserManager, BrowserSession
from config import DOM_WATCH_MODE, PASSIVE_NETWORK_MODE, ExtractorConfig
from models import CollectionResult, NormalizedEvent, NormalizedMarket, RawEvent, RawMarket
from normalizers import MarketNormalizer
from site_profiles import get_site_profile
from utils import coerce_decimal_odds, coerce_string, first_non_empty, safe_json_loads, slugify_text, walk_json


class BaseExtractor(abc.ABC):
    """Base extractor interface and parsing helpers."""

    MARKET_NAME_KEYS = ("marketName", "market_name", "name", "label", "title", "betTypeName", "offerTypeName")
    MARKET_LINE_KEYS = ("line", "handicap", "specialValue", "points", "value", "total")
    OUTCOME_LIST_KEYS = ("outcomes", "selections", "offers", "bets", "choices", "prices", "runners")
    OUTCOME_NAME_KEYS = ("name", "label", "selectionName", "outcomeName", "title", "participantName")
    ODDS_KEYS = ("odds", "price", "decimalOdds", "odd", "currentPrice", "value", "decimal")
    EVENT_ID_KEYS = ("eventId", "event_id", "fixtureId", "fixture_id", "matchId", "match_id", "id")
    MATCH_NAME_KEYS = ("matchName", "eventName", "fixtureName", "name", "title")

    bookmaker: str = "base"
    event_id_patterns: tuple[re.Pattern[str], ...] = ()

    def __init__(self, config: ExtractorConfig) -> None:
        self.config = config
        self.logger = logging.getLogger(f"{__name__}.{self.bookmaker}.{self.config.mode}")
        self.browser_manager = BrowserManager(config.browser)
        self.normalizer = MarketNormalizer()
        self.site_profile = get_site_profile(self.bookmaker)

    def open_page(self, url: str) -> BrowserSession:
        """Open a browser session."""

        return self.browser_manager.open(target_url=url)

    def collect_from_page(
        self,
        *,
        page,
        url: str,
        navigate: bool,
        passive_observation_ms_override: int | None = None,
        include_dom: bool = True,
    ) -> CollectionResult:
        """Collect from an existing page, optionally reusing the open tab without navigation."""

        passive_collector = getattr(self, "passive_collector", None)
        dom_collector = getattr(self, "dom_collector", None)

        if self.config.mode == PASSIVE_NETWORK_MODE and passive_collector is not None:
            interaction_hook = getattr(self, "prepare_page_interactions", None)
            passive = passive_collector.collect(
                page=page,
                url=url,
                browser_manager=self.browser_manager,
                mode=self.config.mode if navigate else "persistent_passive_network",
                max_response_characters=self.config.max_response_characters,
                passive_observation_ms=passive_observation_ms_override if passive_observation_ms_override is not None else self.site_profile.passive_observation_ms,
                navigate=navigate,
                interaction_hook=(lambda current_page: interaction_hook(current_page, navigate=navigate)) if callable(interaction_hook) else None,
            )
            if include_dom and dom_collector is not None:
                dom = dom_collector.collect(
                    page=page,
                    url=url,
                    browser_manager=self.browser_manager,
                    mode=self.config.mode if navigate else "persistent_dom_watch",
                    dom_watch_timeout_ms=self.config.browser.dom_watch_timeout_ms,
                    mutation_watch_ms=self.config.browser.mutation_watch_ms,
                    market_scan_limit=self.config.market_scan_limit,
                    navigate=False,
                )
                passive.dom_blocks = dom.dom_blocks
                passive.warnings.extend(dom.warnings)
                passive.visible_text_excerpt = dom.visible_text_excerpt or passive.visible_text_excerpt
            return passive

        if dom_collector is not None:
            return dom_collector.collect(
                page=page,
                url=url,
                browser_manager=self.browser_manager,
                mode=self.config.mode if navigate else "persistent_dom_watch",
                dom_watch_timeout_ms=self.config.browser.dom_watch_timeout_ms,
                mutation_watch_ms=self.config.browser.mutation_watch_ms,
                market_scan_limit=self.config.market_scan_limit,
                navigate=navigate,
            )

        return self.collect(type("Session", (), {"page": page})(), url)

    @abc.abstractmethod
    def collect(self, session: BrowserSession, url: str) -> CollectionResult:
        """Collect browser data."""

    @abc.abstractmethod
    def parse(self, collected: CollectionResult, url: str) -> RawEvent:
        """Parse collected data."""

    def normalize(self, raw_event: RawEvent) -> NormalizedEvent:
        """Normalize raw markets."""

        normalized: dict[str, NormalizedMarket] = {}
        for raw_market in raw_event.markets:
            candidate = self.normalizer.normalize_market(
                raw_market.name,
                raw_market.line,
                raw_market.outcomes,
                match_name=raw_event.match_name,
            )
            if candidate is None:
                continue

            existing = normalized.get(candidate.market_key)
            if existing is None:
                existing = NormalizedMarket(
                    market_key=candidate.market_key,
                    line=candidate.line,
                    outcomes={},
                )
                normalized[candidate.market_key] = existing

            if raw_market.name not in existing.source_markets:
                existing.source_markets.append(raw_market.name)

            for outcome, odds in candidate.outcomes.items():
                current = existing.outcomes.get(outcome)
                if current is None or odds > current:
                    existing.outcomes[outcome] = odds

        status = raw_event.status
        warnings = list(dict.fromkeys(raw_event.warnings))
        if not normalized and status == "ok":
            status = "partial"
            warnings.append("Page loaded but no supported normalized markets were extracted.")

        return NormalizedEvent(
            bookmaker=raw_event.bookmaker,
            event_id=raw_event.event_id,
            match_name=raw_event.match_name,
            source_url=raw_event.source_url,
            status=status,
            warnings=warnings,
            markets=normalized,
            raw_markets=raw_event.markets,
            metadata=raw_event.metadata,
        )

    def run(self, url: str) -> NormalizedEvent:
        """Run the full extractor pipeline."""

        session = self.open_page(url)
        try:
            collected = self.collect(session, url)
            raw_event = self.parse(collected, url)
            return self.normalize(raw_event)
        finally:
            session.close()

    def extract_event_id(self, url: str) -> str | None:
        """Extract event id from URL."""

        for pattern in self.event_id_patterns:
            match = pattern.search(url)
            if match:
                return match.group(1)
        return None

    def parse_generic_network_event(
        self,
        collected: CollectionResult,
        url: str,
        *,
        base_warnings: list[str] | None = None,
    ) -> RawEvent:
        """Heuristic parsing of already-loaded JSON payloads."""

        event_id = self.extract_event_id(url)
        match_name: str | None = None
        raw_markets: list[RawMarket] = []
        warnings = list(base_warnings or [])

        for response in collected.responses:
            payload = response.json_payload
            if payload is None and response.text_excerpt:
                payload = safe_json_loads(response.text_excerpt)
            if payload is None:
                continue
            if event_id is None:
                event_id = self._extract_event_id_from_payload(payload)
            if match_name is None:
                match_name = self._extract_match_name(payload)
            raw_markets.extend(self._extract_raw_markets(payload, response.url))

        if not raw_markets:
            warnings.append("Passive network listener did not observe parseable odds payloads.")

        return RawEvent(
            bookmaker=self.bookmaker,
            event_id=event_id,
            match_name=match_name,
            source_url=url,
            status="ok" if raw_markets else "partial",
            warnings=warnings + collected.warnings,
            markets=self._merge_duplicate_raw_markets(raw_markets),
            metadata={"mode": collected.mode, "page_title": collected.page_title, "heuristic": True},
        )

    def parse_generic_dom_event(
        self,
        collected: CollectionResult,
        url: str,
        *,
        base_warnings: list[str] | None = None,
    ) -> RawEvent:
        """Heuristic parsing of visible DOM blocks."""

        warnings = list(base_warnings or []) + collected.warnings
        event_id = self.extract_event_id(url)
        match_name = self._extract_match_name_from_text(collected.visible_text_excerpt)
        raw_markets: list[RawMarket] = []

        for block in collected.dom_blocks:
            parsed = self._parse_dom_block(block.anchor_text, block.container_text, url)
            if parsed is not None:
                raw_markets.append(parsed)

        if not raw_markets:
            warnings.append("DOM watcher could not map visible page content to supported markets.")

        return RawEvent(
            bookmaker=self.bookmaker,
            event_id=event_id,
            match_name=match_name,
            source_url=url,
            status="ok" if raw_markets else "partial",
            warnings=warnings,
            markets=self._merge_duplicate_raw_markets(raw_markets),
            metadata={"mode": collected.mode, "page_title": collected.page_title, "heuristic": True},
        )

    def _extract_event_id_from_payload(self, payload: Any) -> str | None:
        for node in walk_json(payload):
            if not isinstance(node, Mapping):
                continue
            value = coerce_string(first_non_empty(node, self.EVENT_ID_KEYS))
            if value:
                return value
        return None

    def _extract_match_name(self, payload: Any) -> str | None:
        for node in walk_json(payload):
            if not isinstance(node, Mapping):
                continue
            home = coerce_string(node.get("homeTeam") or node.get("home"))
            away = coerce_string(node.get("awayTeam") or node.get("away"))
            if home and away:
                return f"{home} vs {away}"
            participants = node.get("participants")
            if isinstance(participants, Sequence) and not isinstance(participants, (str, bytes, bytearray)):
                names = [
                    coerce_string(item.get("name"))
                    for item in participants
                    if isinstance(item, Mapping)
                ]
                names = [name for name in names if name]
                if len(names) >= 2:
                    return f"{names[0]} vs {names[1]}"
            direct = coerce_string(first_non_empty(node, self.MATCH_NAME_KEYS))
            if direct and (" vs " in direct.lower() or " - " in direct):
                return direct
        return None

    def _extract_match_name_from_text(self, text: str) -> str | None:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        for line in lines[:20]:
            lower = line.lower()
            if len(line) > 120:
                continue
            if "cookie" in lower or "бисквит" in lower or "consent" in lower:
                continue
            if " vs " in lower or " - " in line:
                return line
        return None

    def _extract_raw_markets(self, payload: Any, source: str) -> list[RawMarket]:
        markets: list[RawMarket] = []
        for node in walk_json(payload):
            if not isinstance(node, Mapping):
                continue
            raw_market = self._parse_market_node(node, source)
            if raw_market is not None:
                markets.append(raw_market)
        return markets

    def _parse_market_node(self, node: Mapping[str, Any], source: str) -> RawMarket | None:
        market_name = coerce_string(first_non_empty(node, self.MARKET_NAME_KEYS))
        line = coerce_string(first_non_empty(node, self.MARKET_LINE_KEYS))
        outcomes = self._extract_outcomes(node)
        if not market_name or len(outcomes) < 2:
            return None
        return RawMarket(name=market_name, line=line, outcomes=outcomes, source=source)

    def _extract_outcomes(self, node: Mapping[str, Any]) -> dict[str, float]:
        for key in self.OUTCOME_LIST_KEYS:
            if key not in node:
                continue
            parsed = self._extract_outcomes_from_collection(node[key])
            if parsed:
                return parsed
        return {}

    def _extract_outcomes_from_collection(self, collection: Any) -> dict[str, float]:
        if isinstance(collection, Mapping):
            return self._extract_outcomes_from_mapping(collection)
        if isinstance(collection, Sequence) and not isinstance(collection, (str, bytes, bytearray)):
            parsed: dict[str, float] = {}
            for item in collection:
                if not isinstance(item, Mapping):
                    continue
                name = coerce_string(first_non_empty(item, self.OUTCOME_NAME_KEYS))
                odds = self._extract_outcome_odds(item)
                if name and odds is not None:
                    parsed[name] = odds
            return parsed
        return {}

    def _extract_outcomes_from_mapping(self, mapping: Mapping[str, Any]) -> dict[str, float]:
        parsed: dict[str, float] = {}
        for key, value in mapping.items():
            odds = coerce_decimal_odds(value)
            if odds is not None:
                parsed[str(key)] = odds
            elif isinstance(value, Mapping):
                name = coerce_string(first_non_empty(value, self.OUTCOME_NAME_KEYS)) or str(key)
                nested = self._extract_outcome_odds(value)
                if nested is not None:
                    parsed[name] = nested
        return parsed

    def _extract_outcome_odds(self, node: Mapping[str, Any]) -> float | None:
        for key in self.ODDS_KEYS:
            if key not in node:
                continue
            odds = coerce_decimal_odds(node[key])
            if odds is not None:
                return odds
        return None

    def _parse_dom_block(self, anchor_text: str, block_text: str, source: str) -> RawMarket | None:
        text = slugify_text(anchor_text)
        compact = " ".join(line.strip() for line in block_text.splitlines() if line.strip())

        def odds_after(label: str) -> float | None:
            match = re.search(
                rf"\b{re.escape(label)}\b(?:\s+[-+]?\d+(?:[.,]\d+)?)?\s+(\d+(?:[.,]\d+)?)",
                compact,
                re.IGNORECASE,
            )
            if not match:
                return None
            return coerce_decimal_odds(match.group(1))

        if any(token in text for token in ("1x2", "1 x 2", "краен резултат", "match result")):
            outcomes = {
                raw_name: odds
                for raw_name in ("1", "X", "2")
                if (odds := odds_after(raw_name)) is not None
            }
            if len(outcomes) == 3:
                return RawMarket(name="1 X 2", line=None, outcomes=outcomes, source=source)

        if any(token in text for token in ("both teams to score", "двата отбора да отбележат", "btts")):
            outcomes = {
                raw_name: odds
                for raw_name in ("Yes", "No", "Да", "Не")
                if (odds := odds_after(raw_name)) is not None
            }
            if len(outcomes) >= 2:
                return RawMarket(name="Both Teams To Score", line=None, outcomes=outcomes, source=source)

        if any(token in text for token in ("брой голове", "goals", "over/under", "over under")):
            line_match = re.search(r"\b(\d+(?:[.,]\d+)?)\b", anchor_text) or re.search(
                r"\b(\d+(?:[.,]\d+)?)\b",
                compact,
            )
            line = line_match.group(1).replace(",", ".") if line_match else None
            outcomes = {
                raw_name: odds
                for raw_name in ("Over", "Under", "Над", "Под")
                if (odds := odds_after(raw_name)) is not None
            }
            if len(outcomes) >= 2:
                return RawMarket(
                    name=f"Брой Голове {line or ''}".strip(),
                    line=line,
                    outcomes=outcomes,
                    source=source,
                )

        return None

    def _merge_duplicate_raw_markets(self, markets: list[RawMarket]) -> list[RawMarket]:
        merged: dict[tuple[str, str | None], RawMarket] = {}
        for market in markets:
            key = (slugify_text(market.name), market.line)
            current = merged.get(key)
            if current is None:
                merged[key] = market
                continue
            for outcome, odds in market.outcomes.items():
                current.outcomes[outcome] = odds
        return list(merged.values())
