from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from config import DOM_WATCH_MODE, PASSIVE_NETWORK_MODE, ExtractorConfig
from extractors.base import BaseExtractor
from extractors.dom_watcher import DomWatcherCollector
from extractors.passive_network import PassiveNetworkListenerCollector
from models import CollectionResult, RawEvent, RawMarket
from utils import canonical_line_value, coerce_decimal_odds


class SportmarketExtractor(BaseExtractor):
    """Sportmarket extractor respecting logged-in session constraints."""

    bookmaker = "sportmarket"
    event_id_patterns = (
        re.compile(r"/(\d{4}-\d{2}-\d{2},\d+,\d+)", re.IGNORECASE),
        re.compile(r"(\d{4}-\d{2}-\d{2},\d+,\d+)"),
    )

    def __init__(self, config: ExtractorConfig) -> None:
        super().__init__(config)
        self.passive_collector = PassiveNetworkListenerCollector()
        self.dom_collector = DomWatcherCollector()

    def collect(self, session, url: str) -> CollectionResult:
        return self.collect_from_page(page=session.page, url=url, navigate=True)

    def parse(self, collected: CollectionResult, url: str) -> RawEvent:
        session_warnings = self._session_warnings(collected)
        if self.config.mode == DOM_WATCH_MODE:
            return self.parse_generic_dom_event(collected, url, base_warnings=session_warnings)

        websocket_raw = self._parse_sportmarket_websocket_event(collected, url, base_warnings=session_warnings)
        if websocket_raw.markets:
            websocket_raw.warnings = [warning for warning in websocket_raw.warnings if "demo mode" not in warning.lower()]
            return websocket_raw

        raw = self.parse_generic_network_event(collected, url, base_warnings=session_warnings)
        if raw.markets:
            raw.warnings = [warning for warning in raw.warnings if "demo mode" not in warning.lower()]
            return raw
        dom = self.parse_generic_dom_event(collected, url, base_warnings=raw.warnings)
        if not dom.markets:
            dom.warnings.extend(
                [
                    "Page loaded but real odds were not visible.",
                    "Possible demo mode, missing session entitlement, or unmatched selectors.",
                ]
            )
        return dom

    def _session_warnings(self, collected: CollectionResult) -> list[str]:
        lower = collected.visible_text_excerpt.lower()
        warnings: list[str] = []
        if "demo" in lower:
            warnings.append("Visible page text suggests demo mode rather than a fully entitled session.")
        if "login" in lower or "sign in" in lower:
            warnings.append("Visible page text suggests the browser session may not be authenticated.")
        return warnings

    def _parse_sportmarket_websocket_event(
        self,
        collected: CollectionResult,
        url: str,
        *,
        base_warnings: list[str] | None = None,
    ) -> RawEvent:
        warnings = list(base_warnings or [])
        event_id = self.extract_event_id(url)
        match_name: str | None = None
        latest_offer_payloads: dict[str, Mapping[str, Any]] = {}
        seen_offer_codes: dict[str, set[str]] = {}
        parsed_offer_codes: dict[str, set[str]] = {}

        for frame in collected.websocket_frames:
            if frame.direction != "in" or not self.site_profile.matches_websocket_endpoint(frame.url):
                continue
            for message_type, message_key, message_payload in self._iter_sportmarket_messages(frame.json_payload):
                message_event_id = self._extract_message_event_id(message_key)
                if event_id is not None and message_event_id != event_id:
                    continue
                if message_type == "event" and isinstance(message_payload, Mapping):
                    match_name = (
                        self._build_sportmarket_match_name(message_payload)
                        or self._extract_match_name(message_payload)
                        or match_name
                    )
                if message_type == "offers_event" and isinstance(message_payload, Mapping) and isinstance(message_key, Sequence):
                    channel = str(message_key[1]) if len(message_key) > 1 else ""
                    latest_offer_payloads[channel] = message_payload
                    seen_offer_codes.setdefault(channel, set()).update(str(code) for code in message_payload)

        raw_markets: list[RawMarket] = []
        for channel, payload in latest_offer_payloads.items():
            parsed_markets, parsed_codes = self._parse_offer_payload(channel, payload, source=url)
            raw_markets.extend(parsed_markets)
            parsed_offer_codes.setdefault(channel, set()).update(parsed_codes)

        ignored_codes: dict[str, list[str]] = {}
        for channel, codes in seen_offer_codes.items():
            ignored = sorted(code for code in codes if code not in parsed_offer_codes.get(channel, set()))
            if ignored:
                ignored_codes[channel] = ignored
                warnings.append(f"Sportmarket saw unsupported {channel} codes: {', '.join(ignored)}")

        if not raw_markets:
            warnings.append("Passive websocket listener did not observe parseable Sportmarket offers_event frames.")

        return RawEvent(
            bookmaker=self.bookmaker,
            event_id=event_id,
            match_name=match_name,
            source_url=url,
            status="ok" if raw_markets else "partial",
            warnings=warnings,
            markets=self._merge_duplicate_raw_markets(raw_markets),
            metadata={
                "mode": collected.mode,
                "parser": "sportmarket_websocket",
                "seen_offer_codes": {channel: sorted(codes) for channel, codes in seen_offer_codes.items()},
                "parsed_offer_codes": {channel: sorted(codes) for channel, codes in parsed_offer_codes.items()},
                "ignored_offer_codes": ignored_codes,
            },
        )

    def _iter_sportmarket_messages(self, payload: Any) -> list[tuple[str, Any, Any]]:
        messages: list[tuple[str, Any, Any]] = []
        if isinstance(payload, Sequence) and not isinstance(payload, (str, bytes, bytearray)):
            if len(payload) >= 3 and isinstance(payload[0], str):
                messages.append((payload[0], payload[1], payload[2]))
            else:
                for item in payload:
                    messages.extend(self._iter_sportmarket_messages(item))
        return messages

    def _extract_message_event_id(self, message_key: Any) -> str | None:
        if isinstance(message_key, Sequence) and not isinstance(message_key, (str, bytes, bytearray)):
            for item in reversed(message_key):
                if isinstance(item, str) and re.match(r"\d{4}-\d{2}-\d{2},\d+,\d+", item):
                    return item
        return None

    def _build_sportmarket_match_name(self, payload: Mapping[str, Any]) -> str | None:
        event_name = payload.get("event_name")
        if isinstance(event_name, str) and event_name.strip():
            return event_name.strip()
        home = payload.get("home")
        away = payload.get("away")
        if isinstance(home, str) and isinstance(away, str):
            return f"{home} vs {away}"
        return None

    def _parse_offer_payload(self, channel: str, payload: Mapping[str, Any], *, source: str) -> tuple[list[RawMarket], set[str]]:
        if channel not in {"fb", "fb_ht", "fb_corn", "fb_corn_ht"}:
            return [], set()
        markets: list[RawMarket] = []
        parsed_codes: set[str] = set()
        for market_code, entries in payload.items():
            parsed = self._parse_offer_entries(channel, str(market_code), entries, source=source)
            markets.extend(parsed)
            if parsed:
                parsed_codes.add(str(market_code))
        return markets, parsed_codes

    def _parse_offer_entries(self, channel: str, market_code: str, entries: Any, *, source: str) -> list[RawMarket]:
        if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes, bytearray)):
            return []

        market_name = self._market_name_for_channel(channel, market_code)
        if market_name is None:
            return []

        markets: list[RawMarket] = []
        for entry in entries:
            if not isinstance(entry, Sequence) or isinstance(entry, (str, bytes, bytearray)) or len(entry) < 2:
                continue
            line_token = entry[0]
            prices = entry[1]
            outcomes = self._parse_compact_outcomes(market_code, prices)
            if len(outcomes) < 2:
                continue
            line = self._line_for_market_code(channel, market_code, line_token)
            markets.append(RawMarket(name=market_name, line=line, outcomes=outcomes, source=source))
        return markets

    def _market_name_for_channel(self, channel: str, market_code: str) -> str | None:
        if market_code not in {"wdw", "oe", "ah", "ahou", "thc", "tac"}:
            return None

        if "corn" in channel:
            if market_code == "wdw":
                base_name = "Corners 1X2"
            elif market_code == "oe":
                base_name = "Total Corners Odd/Even"
            elif market_code == "ah":
                base_name = "Corners Asian Handicap"
            elif market_code == "thc":
                base_name = "Total Home Corners"
            elif market_code == "tac":
                base_name = "Total Away Corners"
            else:
                base_name = "Asian Total Corners"
        else:
            base_name = self.site_profile.market_aliases.get(market_code)
            if base_name is None:
                return None

        if "_ht" in channel:
            return f"Half-Time {base_name}"
        return base_name

    def _parse_compact_outcomes(self, market_code: str, prices: Any) -> dict[str, float]:
        if not isinstance(prices, Sequence) or isinstance(prices, (str, bytes, bytearray)):
            return {}
        outcome_name_map = {
            "wdw": {"h": "Home", "d": "Draw", "a": "Away"},
            "oe": {"odd": "Odd", "even": "Even"},
            "ah": {"h": "Home", "a": "Away"},
            "ahou": {"over": "Over", "under": "Under"},
            "thc": {"over": "Over", "under": "Under"},
            "tac": {"over": "Over", "under": "Under"},
        }
        aliases = outcome_name_map.get(market_code, {})
        outcomes: dict[str, float] = {}
        for item in prices:
            if not isinstance(item, Sequence) or isinstance(item, (str, bytes, bytearray)) or len(item) < 2:
                continue
            raw_name = item[0]
            odds = coerce_decimal_odds(item[1])
            mapped = aliases.get(str(raw_name).lower())
            if mapped and odds is not None:
                outcomes[mapped] = odds
        return outcomes

    def _line_for_market_code(self, channel: str, market_code: str, line_token: Any) -> str | None:
        if market_code in {"ahou", "thc", "tac"}:
            return self._quarter_line(line_token, signed=False)
        if market_code == "ah":
            return self._quarter_line(line_token, signed=True)
        return None

    def _quarter_line(self, value: Any, *, signed: bool) -> str | None:
        if value is None:
            return None
        try:
            numeric = float(value) / 4.0
        except (TypeError, ValueError):
            return canonical_line_value(value, signed=signed)
        if not signed:
            numeric = abs(numeric)
        return canonical_line_value(str(numeric), signed=signed and numeric != 0.0)
