from __future__ import annotations

import logging
import time
from dataclasses import dataclass, replace
from typing import Any

from browser import BrowserManager, BrowserSession
from config import BrowserConfig
from utils import invert_signed_line, split_match_name

LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class BetslipSelection:
    bookmaker: str
    url: str
    market_key: str
    line: str | None
    outcome: str
    odds: float
    match_name: str | None
    source_markets: list[str]

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "BetslipSelection":
        return cls(
            bookmaker=str(payload.get("bookmaker", "")),
            url=str(payload.get("url", "")),
            market_key=str(payload.get("market_key", "")),
            line=payload.get("line"),
            outcome=str(payload.get("outcome", "")),
            odds=float(payload.get("odds", 0.0)),
            match_name=payload.get("match_name"),
            source_markets=[str(item) for item in payload.get("source_markets", [])],
        )


def open_betslips_from_payload(
    payload: dict[str, Any],
    *,
    winbet_browser: BrowserConfig,
    sportmarket_browser: BrowserConfig,
    hold_seconds: float = 1800.0,
) -> None:
    selections = [BetslipSelection.from_dict(item) for item in payload.get("selections", []) if isinstance(item, dict)]
    if not selections:
        raise ValueError("No selections were provided for betslip opening.")

    cookie_text = payload.get("cookie_text")
    sessions: list[BrowserSession] = []
    try:
        grouped: dict[tuple[str, str], list[BetslipSelection]] = {}
        for selection in selections:
            grouped.setdefault((selection.bookmaker, selection.url), []).append(selection)

        for (bookmaker, url), grouped_selections in grouped.items():
            browser_config = _config_for_bookmaker(
                bookmaker,
                winbet_browser=winbet_browser,
                sportmarket_browser=sportmarket_browser,
                cookie_text=cookie_text if isinstance(cookie_text, str) else None,
            )
            session = BrowserManager(browser_config).open(target_url=url)
            sessions.append(session)
            page = session.page
            BrowserManager(browser_config).goto(page, url)
            for selection in grouped_selections:
                _prepare_page_for_selection(page, selection)
                _click_selection(page, selection)

        _hold_until_closed_or_timeout(sessions, hold_seconds=hold_seconds)
    finally:
        for session in sessions:
            try:
                session.close()
            except Exception:
                LOGGER.exception("Failed to close betslip browser session cleanly.")


def _config_for_bookmaker(
    bookmaker: str,
    *,
    winbet_browser: BrowserConfig,
    sportmarket_browser: BrowserConfig,
    cookie_text: str | None,
) -> BrowserConfig:
    base = winbet_browser if bookmaker == "winbet" else sportmarket_browser
    config = replace(base, headless=False)
    if bookmaker == "sportmarket" and cookie_text and not config.cookies_netscape:
        config = replace(config, cookies_netscape=cookie_text)
    return config


def _prepare_page_for_selection(page, selection: BetslipSelection) -> None:
    if selection.bookmaker == "winbet":
        labels = ("РљРѕСЂРЅРµСЂРё", "Corners") if selection.market_key.startswith("CORNERS_") else ("РџРѕР»СѓРІСЂРµРјРµ", "Half-Time", "1-РІРѕ РџРѕР»СѓРІСЂРµРјРµ") if selection.market_key.startswith(("HT_", "SH_")) else ("Р’СЃРёС‡РєРё", "All")
        for label in labels:
            if _click_text(page, label):
                page.wait_for_timeout(350)
                break
    page.wait_for_timeout(250)


def _click_selection(page, selection: BetslipSelection) -> None:
    odds_candidates = _odds_candidates(selection.odds)
    line_candidates = _line_candidates(selection.line)
    market_candidates = _market_candidates(selection)
    outcome_candidates = _outcome_candidates(selection)

    best_locator = None
    best_score = -1
    for odds_text in odds_candidates:
        locator = page.get_by_text(odds_text, exact=True)
        try:
            count = min(locator.count(), 12)
        except Exception:
            count = 0
        for index in range(count):
            candidate = locator.nth(index)
            score = _score_locator(candidate, market_candidates, line_candidates, outcome_candidates)
            if score > best_score:
                best_score = score
                best_locator = candidate

    if best_locator is None:
        raise RuntimeError(
            f"Could not locate odds {selection.odds:.3f} for {selection.bookmaker} {selection.market_key} {selection.outcome}."
        )

    if not _js_click(best_locator):
        best_locator.click(timeout=3_000, force=True)


def _score_locator(locator, market_candidates: list[str], line_candidates: list[str], outcome_candidates: list[str]) -> int:
    try:
        contexts = locator.evaluate(
            """el => {
                const values = [];
                let current = el;
                for (let i = 0; i < 6 && current; i += 1) {
                    values.push((current.innerText || current.textContent || '').trim());
                    current = current.parentElement;
                }
                return values;
            }"""
        )
    except Exception:
        return -1
    if not isinstance(contexts, list):
        return -1
    joined = " \n ".join(str(item).lower() for item in contexts)
    score = 0
    if any(candidate.lower() in joined for candidate in market_candidates if candidate):
        score += 10
    if any(candidate.lower() in joined for candidate in line_candidates if candidate):
        score += 6
    if any(candidate.lower() in joined for candidate in outcome_candidates if candidate):
        score += 4
    if not score:
        score = 1
    return score


def _js_click(locator) -> bool:
    try:
        return bool(
            locator.evaluate(
                """el => {
                    const target = el.closest('button,[role="button"],label') || el;
                    target.scrollIntoView({ block: 'center', inline: 'center' });
                    target.click();
                    return true;
                }"""
            )
        )
    except Exception:
        return False


def _click_text(page, label: str) -> bool:
    selectors = (
        lambda: page.get_by_role("tab", name=label),
        lambda: page.get_by_role("button", name=label),
        lambda: page.get_by_text(label, exact=True),
    )
    for factory in selectors:
        try:
            locator = factory()
            if locator.count() <= 0:
                continue
            if _js_click(locator.first):
                return True
            locator.first.click(timeout=1_500, force=True)
            return True
        except Exception:
            continue
    return False


def _market_candidates(selection: BetslipSelection) -> list[str]:
    home_team, away_team = split_match_name(selection.match_name)
    candidates = list(selection.source_markets)
    market_key = selection.market_key

    if market_key == "CORNERS_1X2":
        candidates.extend(["Corners 1X2", "Corner 1x2", "РџРѕРІРµС‡Рµ РєРѕСЂРЅРµСЂРё"])
    elif market_key.startswith("CORNERS_AH_"):
        candidates.extend(["Corners Asian Handicap", "Corner Handicap", "РҐРµРЅРґРёРєР°Рї РљРѕСЂРЅРµСЂРё"])
    elif market_key.startswith("CORNERS_OU_"):
        candidates.extend(["Asian Total Corners", "Total Corners", "Р‘СЂРѕР№ РљРѕСЂРЅРµСЂРё"])
    elif market_key.startswith("CORNERS_TEAM_HOME_OU_"):
        if home_team:
            candidates.extend([f"{home_team} - Total Corners", f"{home_team} - Р‘СЂРѕР№ РљРѕСЂРЅРµСЂРё"])
        candidates.append("Total Home Corners")
    elif market_key.startswith("CORNERS_TEAM_AWAY_OU_"):
        if away_team:
            candidates.extend([f"{away_team} - Total Corners", f"{away_team} - Р‘СЂРѕР№ РљРѕСЂРЅРµСЂРё"])
        candidates.append("Total Away Corners")
    elif market_key.startswith("HT_OU_"):
        candidates.extend(["Half-Time Asian Total Goals", "Half-Time Total Goals"])
    elif market_key.startswith("HT_AH_"):
        candidates.extend(["Half-Time Asian Handicap"])
    elif market_key == "1X2":
        candidates.extend(["1X2", "Full Time Result", "Match Result"])
    elif market_key.startswith("OU_"):
        candidates.extend(["Asian Total Goals", "Total Goals", "Р‘СЂРѕР№ Р“РѕР»РѕРІРµ"])
    elif market_key.startswith("AH_"):
        candidates.extend(["Asian Handicap", "РђР·РёР°С‚СЃРєРё РҐРµРЅРґРёРєР°Рї"])
    return _dedupe(candidates)


def _outcome_candidates(selection: BetslipSelection) -> list[str]:
    home_team, away_team = split_match_name(selection.match_name)
    outcome = selection.outcome
    candidates: list[str] = []
    if outcome == "HOME":
        candidates.extend(filter(None, ["1", "Home", home_team]))
        if selection.market_key.endswith("AH_" + (selection.line or "")) and selection.line:
            candidates.append(f"({selection.line})")
    elif outcome == "DRAW":
        candidates.extend(["X", "Draw", "Р Р°РІРµРЅСЃС‚РІРѕ"])
    elif outcome == "AWAY":
        candidates.extend(filter(None, ["2", "Away", away_team]))
        if selection.market_key.endswith("AH_" + (selection.line or "")) and selection.line:
            inverted = invert_signed_line(selection.line)
            if inverted:
                candidates.append(f"({inverted})")
    elif outcome == "OVER":
        candidates.extend(["Over", "РќР°Рґ"])
    elif outcome == "UNDER":
        candidates.extend(["Under", "РџРѕРґ"])
    elif outcome == "YES":
        candidates.extend(["Yes", "Р”Р°"])
    elif outcome == "NO":
        candidates.extend(["No", "РќРµ"])
    return _dedupe(candidates)


def _line_candidates(line: str | None) -> list[str]:
    if not line:
        return []
    stripped = line.lstrip("+")
    return _dedupe([line, stripped, line.replace(".0", ""), stripped.replace(".0", "")])


def _odds_candidates(odds: float) -> list[str]:
    rendered = [
        f"{odds:.3f}",
        f"{odds:.2f}",
        f"{odds:.3f}".rstrip("0").rstrip("."),
        f"{odds:.2f}".rstrip("0").rstrip("."),
    ]
    return _dedupe(rendered)


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    output: list[str] = []
    for value in values:
        if not value:
            continue
        if value in seen:
            continue
        seen.add(value)
        output.append(value)
    return output


def _hold_until_closed_or_timeout(sessions: list[BrowserSession], *, hold_seconds: float) -> None:
    deadline = time.time() + max(hold_seconds, 5.0)
    while time.time() < deadline:
        open_pages = 0
        for session in sessions:
            try:
                if not session.page.is_closed():
                    open_pages += 1
            except Exception:
                continue
        if open_pages == 0:
            return
        time.sleep(1.0)
