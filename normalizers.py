from __future__ import annotations

import re
from dataclasses import dataclass

from utils import canonical_line_value, extract_numeric_tokens, invert_signed_line, slugify_text, split_match_name


BG_MATCH_RESULT = "\u043a\u0440\u0430\u0435\u043d \u0440\u0435\u0437\u0443\u043b\u0442\u0430\u0442"
BG_BTTS = "\u0434\u0432\u0430\u0442\u0430 \u043e\u0442\u0431\u043e\u0440\u0430 \u0434\u0430 \u043e\u0442\u0431\u0435\u043b\u0435\u0436\u0430\u0442"
BG_TOTAL_GOALS = "\u0431\u0440\u043e\u0439 \u0433\u043e\u043b\u043e\u0432\u0435"
BG_ASIAN_HANDICAP = "\u0430\u0437\u0438\u0430\u0442\u0441\u043a\u0438 \u0445\u0435\u043d\u0434\u0438\u043a\u0430\u043f"
BG_DOUBLE_CHANCE = "\u0434\u0432\u043e\u0435\u043d \u0448\u0430\u043d\u0441"
BG_ODD = "\u043d\u0435\u0447\u0435\u0442\u043d\u043e"
BG_EVEN = "\u0447\u0435\u0442\u043d\u043e"
BG_OVER = "\u043d\u0430\u0434"
BG_UNDER = "\u043f\u043e\u0434"
BG_YES = "\u0434\u0430"
BG_NO = "\u043d\u0435"
BG_CORNERS = "\u043a\u043e\u0440\u043d\u0435\u0440\u0438"
BG_MORE_CORNERS = "\u043f\u043e\u0432\u0435\u0447\u0435 \u043a\u043e\u0440\u043d\u0435\u0440\u0438"
BG_FIRST_HALF = "1-\u0432\u043e \u043f\u043e\u043b\u0443\u0432\u0440\u0435\u043c\u0435"
BG_HALF_TIME = "\u043f\u044a\u0440\u0432\u043e \u043f\u043e\u043b\u0443\u0432\u0440\u0435\u043c\u0435"
BG_SECOND_HALF = "2-\u0440\u043e \u043f\u043e\u043b\u0443\u0432\u0440\u0435\u043c\u0435"
BG_TO_SCORE = "\u0434\u0430 \u043e\u0442\u0431\u0435\u043b\u0435\u0436\u0438"
BG_HANDICAP = "\u0445\u0435\u043d\u0434\u0438\u043a\u0430\u043f"


@dataclass(slots=True)
class NormalizationCandidate:
    """Normalized candidate market."""

    market_key: str
    line: str | None
    outcomes: dict[str, float]


class MarketNormalizer:
    """Normalize bookmaker-specific markets to a shared schema."""

    _one_x_two_exact_re = re.compile(
        rf"^(?:1x2|1 x 2|match result|full time result|{BG_MATCH_RESULT})$"
    )
    _btts_exact_re = re.compile(
        rf"^(?:btts|both teams to score|{BG_BTTS})$"
    )
    _dc_exact_re = re.compile(
        rf"^(?:double chance|{BG_DOUBLE_CHANCE})$"
    )
    _oe_exact_re = re.compile(
        rf"^(?:odd/even(?: - goals)?|goals odd/even|total goals odd/even|{BG_ODD}/{BG_EVEN})$"
    )
    _corners_1x2_exact_re = re.compile(
        rf"^(?:corners 1x2|corner 1x2|1x2 corners|1x2 corner|corner result|corners result|more corners|{BG_MORE_CORNERS})$"
    )
    _ah_exact_re = re.compile(
        rf"^(?:asian handicap|{BG_ASIAN_HANDICAP})(?:\s+[-+]?\d+(?:[.,]\d+)?)?$"
    )
    _ou_exact_re = re.compile(
        rf"^(?:asian total goals|total goals|over/under|over under|o/u|{BG_TOTAL_GOALS})(?:\s+\d+(?:[.,]\d+)?)?$"
    )
    _corners_ou_exact_re = re.compile(
        rf"^(?:asian total corners|asian total corner|total corners|total corner|{BG_CORNERS}|total corners \d+(?:[.,]\d+)?|total corner \d+(?:[.,]\d+)?)(?:\s+\d+(?:[.,]\d+)?)?$"
    )
    _corners_ah_exact_re = re.compile(
        rf"^(?:corners asian handicap|corner asian handicap|corners handicap|corner handicap|handicap corners|handicap corner|{BG_CORNERS}\s+{BG_ASIAN_HANDICAP}|{BG_ASIAN_HANDICAP}\s+{BG_CORNERS}|{BG_HANDICAP}\s+{BG_CORNERS}|{BG_CORNERS}\s+{BG_HANDICAP})(?:\s+[-+]?\d+(?:[.,]\d+)?)?$"
    )
    _to_score_re = re.compile(
        rf"(?:home to score|away to score|{BG_TO_SCORE})"
    )
    _first_half_re = re.compile(
        rf"(?:half-time|{BG_FIRST_HALF}|{BG_HALF_TIME}|1st half)"
    )
    _second_half_re = re.compile(
        rf"(?:second half|{BG_SECOND_HALF}|2nd half)"
    )
    _corners_re = re.compile(
        rf"(?:corner|corners|{BG_CORNERS})"
    )
    _home_total_corners_re = re.compile(
        r"(?:total home corners|home total corners)"
    )
    _away_total_corners_re = re.compile(
        r"(?:total away corners|away total corners)"
    )
    _prop_noise_re = re.compile(
        r"(?:shots?|shots on target|offsides?|fouls?|throw-?ins?|bookings?|cards?|saves?|goal kicks?|substitutions?|player|goalscorer|halftime/fulltime|highest scoring half|to lead with one goal difference|to win from behind|score draw|before \d|after \d|penalty|which team will win the final)"
    )
    _combo_noise_re = re.compile(
        r"(?:\s&\s|\sor\s|both halves|result or match result)"
    )
    _combo_term_re = re.compile(
        rf"(?:1x2|match result|both teams to score|btts|double chance|over/?under|total goals|asian handicap|{BG_CORNERS}|corners)"
    )
    _non_equivalent_re = re.compile(
        rf"(?:correct score|draw no bet|win margin|exact total goals|total goals between|under/exactly/over|{BG_CORNERS}.*exactly|\u0442\u043e\u0447\u0435\u043d \u0440\u0435\u0437\u0443\u043b\u0442\u0430\u0442)"
    )

    def normalize_market(
        self,
        market_name: str,
        line: str | None,
        outcomes: dict[str, float],
        *,
        match_name: str | None = None,
    ) -> NormalizationCandidate | None:
        """Normalize one raw market."""

        context_prefix = self._context_prefix(market_name)
        market_type, normalized_line = self._normalize_market_type(
            market_name,
            line,
            outcomes,
            match_name=match_name,
        )
        if market_type is None:
            return None

        normalized_outcomes: dict[str, float] = {}
        for outcome_name, odds in outcomes.items():
            outcome_key = self._normalize_outcome(
                outcome_name,
                market_type=market_type,
                match_name=match_name,
            )
            if outcome_key is None:
                continue
            current = normalized_outcomes.get(outcome_key)
            if current is None or odds > current:
                normalized_outcomes[outcome_key] = odds

        if not normalized_outcomes:
            return None

        market_key = market_type
        if market_type in {
            "OU",
            "AH",
            "TEAM_HOME_OU",
            "TEAM_AWAY_OU",
            "CORNERS_OU",
            "CORNERS_AH",
            "CORNERS_TEAM_HOME_OU",
            "CORNERS_TEAM_AWAY_OU",
        } and normalized_line:
            market_key = f"{market_type}_{normalized_line}"
        if context_prefix:
            market_key = f"{context_prefix}{market_key}"

        return NormalizationCandidate(
            market_key=market_key,
            line=normalized_line,
            outcomes=normalized_outcomes,
        )

    def _context_prefix(self, market_name: str) -> str:
        text = slugify_text(market_name)
        if self._second_half_re.search(text):
            return "SH_"
        if self._first_half_re.search(text):
            return "HT_"
        return ""

    def _normalize_market_type(
        self,
        market_name: str,
        line: str | None,
        outcomes: dict[str, float],
        *,
        match_name: str | None,
    ) -> tuple[str | None, str | None]:
        text = slugify_text(market_name)
        base_text = self._strip_context_markers(text)
        if self._non_equivalent_re.search(base_text):
            return None, None
        if self._prop_noise_re.search(base_text):
            return None, None
        if self._is_combo_market_text(base_text):
            return None, None

        home_team, away_team = split_match_name(match_name)
        home_slug = slugify_text(home_team) if home_team else None
        away_slug = slugify_text(away_team) if away_team else None

        if self._dc_exact_re.fullmatch(base_text):
            return "DC", None
        if self._oe_exact_re.fullmatch(base_text):
            return "OE", None
        if self._corners_1x2_exact_re.fullmatch(base_text):
            return "CORNERS_1X2", None
        if self._one_x_two_exact_re.fullmatch(base_text):
            return "1X2", None
        if self._btts_exact_re.fullmatch(base_text):
            return "BTTS", None
        if self._corners_ah_exact_re.fullmatch(base_text):
            return "CORNERS_AH", self._extract_handicap_line(market_name, line, outcomes, match_name)
        if self._corners_re.search(base_text):
            if self._home_total_corners_re.search(base_text):
                return "CORNERS_TEAM_HOME_OU", self._extract_total_line(market_name, line, outcomes)
            if self._away_total_corners_re.search(base_text):
                return "CORNERS_TEAM_AWAY_OU", self._extract_total_line(market_name, line, outcomes)
            if home_slug and self._matches_team_reference(base_text, home_slug):
                return "CORNERS_TEAM_HOME_OU", self._extract_total_line(market_name, line, outcomes)
            if away_slug and self._matches_team_reference(base_text, away_slug):
                return "CORNERS_TEAM_AWAY_OU", self._extract_total_line(market_name, line, outcomes)
            if self._corners_ou_exact_re.fullmatch(base_text):
                return "CORNERS_OU", self._extract_total_line(market_name, line, outcomes)
        if self._ah_exact_re.fullmatch(base_text):
            return "AH", self._extract_handicap_line(market_name, line, outcomes, match_name)
        if self._ou_exact_re.fullmatch(base_text):
            if home_slug and home_slug in base_text:
                return "TEAM_HOME_OU", self._extract_total_line(market_name, line, outcomes)
            if away_slug and away_slug in base_text:
                return "TEAM_AWAY_OU", self._extract_total_line(market_name, line, outcomes)
            return "OU", self._extract_total_line(market_name, line, outcomes)
        if self._to_score_re.search(base_text):
            if home_slug and home_slug in base_text:
                return "HOME_TO_SCORE", None
            if away_slug and away_slug in base_text:
                return "AWAY_TO_SCORE", None

        normalized_outcomes = {slugify_text(name) for name in outcomes}
        if {"1", "x", "2"}.issubset(normalized_outcomes) and self._one_x_two_exact_re.fullmatch(base_text):
            return "1X2", None
        return None, None

    def _strip_context_markers(self, text: str) -> str:
        text = self._first_half_re.sub("", text)
        text = self._second_half_re.sub("", text)
        text = re.sub(r"\s+", " ", text)
        return text.strip(" -")

    def _normalize_outcome(
        self,
        outcome_name: str,
        *,
        market_type: str,
        match_name: str | None,
    ) -> str | None:
        text = slugify_text(outcome_name)
        home_team, away_team = split_match_name(match_name)
        home_slug = slugify_text(home_team) if home_team else None
        away_slug = slugify_text(away_team) if away_team else None

        if market_type == "1X2":
            if text in {"1", "home"} or text.startswith("1 "):
                return "HOME"
            if text in {"x", "draw", "\u0440\u0430\u0432\u0435\u043d\u0441\u0442\u0432\u043e"}:
                return "DRAW"
            if text in {"2", "away"} or text.startswith("2 "):
                return "AWAY"
            if home_slug and home_slug in text:
                return "HOME"
            if away_slug and away_slug in text:
                return "AWAY"

        if market_type == "CORNERS_1X2":
            if text in {"1", "home"} or text.startswith("1 "):
                return "HOME"
            if text in {"x", "draw", "\u0440\u0430\u0432\u0435\u043d\u0441\u0442\u0432\u043e"}:
                return "DRAW"
            if text in {"2", "away"} or text.startswith("2 "):
                return "AWAY"
            if home_slug and self._matches_team_reference(text, home_slug):
                return "HOME"
            if away_slug and self._matches_team_reference(text, away_slug):
                return "AWAY"

        if market_type == "BTTS":
            if text in {"yes", BG_YES}:
                return "YES"
            if text in {"no", BG_NO}:
                return "NO"

        if market_type in {
            "OU",
            "TEAM_HOME_OU",
            "TEAM_AWAY_OU",
            "CORNERS_OU",
            "CORNERS_TEAM_HOME_OU",
            "CORNERS_TEAM_AWAY_OU",
        }:
            if "over" in text or BG_OVER in text:
                return "OVER"
            if "under" in text or BG_UNDER in text:
                return "UNDER"

        if market_type in {"AH", "CORNERS_AH"}:
            if text in {"1", "home"} or text.startswith("1 "):
                return "HOME"
            if text in {"2", "away"} or text.startswith("2 "):
                return "AWAY"
            if home_slug and home_slug in text:
                return "HOME"
            if away_slug and away_slug in text:
                return "AWAY"

        if market_type in {"HOME_TO_SCORE", "AWAY_TO_SCORE"}:
            if text in {"yes", BG_YES}:
                return "YES"
            if text in {"no", BG_NO}:
                return "NO"

        if market_type == "DC":
            if text in {"1x", "home/draw"}:
                return "HOME_DRAW"
            if text in {"12", "home/away"}:
                return "HOME_AWAY"
            if text in {"x2", "away/draw"}:
                return "AWAY_DRAW"

        if market_type == "OE":
            if text in {"odd", BG_ODD}:
                return "ODD"
            if text in {"even", BG_EVEN}:
                return "EVEN"

        return None

    def _matches_team_reference(self, text: str, team_slug: str) -> bool:
        if team_slug in text:
            return True
        text_tokens = {token for token in text.split() if len(token) >= 3}
        team_tokens = [token for token in team_slug.split() if len(token) >= 3 and token not in {"the", "fc", "cf", "sc", "afc", "u23", "u21", "women"}]
        if not text_tokens or not team_tokens:
            return False
        overlap = sum(1 for token in team_tokens if token in text_tokens)
        required = 1 if len(team_tokens) <= 2 else 2
        return overlap >= required

    def _is_combo_market_text(self, text: str) -> bool:
        if self._combo_noise_re.search(text):
            return True
        return " and " in text and len(self._combo_term_re.findall(text)) >= 2

    def _extract_total_line(self, market_name: str, line: str | None, outcomes: dict[str, float]) -> str | None:
        explicit = canonical_line_value(line)
        if explicit:
            return explicit
        market_tokens = extract_numeric_tokens(market_name)
        for token in reversed(market_tokens):
            candidate = canonical_line_value(token)
            if candidate:
                return candidate
        for outcome_name in outcomes:
            for token in reversed(extract_numeric_tokens(outcome_name)):
                candidate = canonical_line_value(token)
                if candidate:
                    return candidate
        return None

    def _extract_handicap_line(
        self,
        market_name: str,
        line: str | None,
        outcomes: dict[str, float],
        match_name: str | None,
    ) -> str | None:
        explicit = canonical_line_value(line, signed=True)
        if explicit:
            return explicit
        for token in reversed(extract_numeric_tokens(market_name)):
            candidate = canonical_line_value(token, signed=True)
            if candidate:
                return candidate
        for outcome_name in outcomes:
            outcome_side = self._normalize_outcome(
                outcome_name,
                market_type="AH",
                match_name=match_name,
            )
            for token in reversed(extract_numeric_tokens(outcome_name)):
                candidate = canonical_line_value(token, signed=True)
                if not candidate:
                    continue
                if outcome_side == "HOME":
                    return candidate
                if outcome_side == "AWAY":
                    return invert_signed_line(candidate)
        return None
