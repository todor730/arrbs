from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from browser import BrowserManager

try:
    from playwright.sync_api import WebSocket
except ImportError:  # pragma: no cover
    WebSocket = object  # type: ignore[assignment]


@dataclass(slots=True)
class EndpointActivity:
    """Aggregated activity for one network endpoint."""

    url: str
    request_count: int = 0
    response_count: int = 0
    websocket_connections: int = 0
    websocket_frames_in: int = 0
    websocket_frames_out: int = 0
    statuses: list[int] = field(default_factory=list)
    methods: set[str] = field(default_factory=set)
    resource_types: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, object]:
        return {
            "url": self.url,
            "request_count": self.request_count,
            "response_count": self.response_count,
            "websocket_connections": self.websocket_connections,
            "websocket_frames_in": self.websocket_frames_in,
            "websocket_frames_out": self.websocket_frames_out,
            "statuses": list(self.statuses),
            "methods": sorted(self.methods),
            "resource_types": sorted(self.resource_types),
        }


@dataclass(slots=True)
class LiveSourceCandidate:
    """One ranked candidate for live updates."""

    url: str
    score: float
    reasons: list[str]
    activity: EndpointActivity

    def to_dict(self) -> dict[str, object]:
        payload = self.activity.to_dict()
        payload["score"] = round(self.score, 2)
        payload["reasons"] = list(self.reasons)
        return payload


@dataclass(slots=True)
class SourceDiscoveryResult:
    """Captured network summary and ranked live-source candidates."""

    page_title: str
    page_url: str
    event_id: str | None
    watch_seconds: float
    activities: list[EndpointActivity]
    likely_live_sources: list[LiveSourceCandidate]

    def to_dict(self) -> dict[str, object]:
        return {
            "page_title": self.page_title,
            "page_url": self.page_url,
            "event_id": self.event_id,
            "watch_seconds": self.watch_seconds,
            "activities": [activity.to_dict() for activity in self.activities],
            "likely_live_sources": [candidate.to_dict() for candidate in self.likely_live_sources],
        }


def discover_live_sources(*, browser_manager: BrowserManager, url: str, watch_seconds: float = 15.0, event_id: str | None = None, max_candidates: int = 5) -> SourceDiscoveryResult:
    """Open the page, observe passive network activity, and rank likely live sources."""

    session = browser_manager.open(target_url=url)
    activities: dict[str, EndpointActivity] = defaultdict(lambda: EndpointActivity(url=""))
    try:
        page = session.page

        def touch(endpoint_url: str) -> EndpointActivity:
            activity = activities[endpoint_url]
            if not activity.url:
                activity.url = endpoint_url
            return activity

        def on_request(request: object) -> None:
            resource_type = getattr(request, "resource_type", "") or ""
            endpoint_url = getattr(request, "url", "") or ""
            method = getattr(request, "method", "") or ""
            if not _is_trackable_endpoint(endpoint_url, resource_type):
                return
            activity = touch(endpoint_url)
            activity.request_count += 1
            if method:
                activity.methods.add(method)
            if resource_type:
                activity.resource_types.add(resource_type)

        def on_response(response: object) -> None:
            request = getattr(response, "request", None)
            resource_type = getattr(request, "resource_type", "") if request is not None else ""
            endpoint_url = getattr(response, "url", "") or ""
            headers = getattr(response, "headers", {})
            content_type = headers.get("content-type", "") if isinstance(headers, dict) else ""
            method = getattr(request, "method", "") if request is not None else ""
            if not _is_trackable_endpoint(endpoint_url, resource_type, content_type):
                return
            activity = touch(endpoint_url)
            activity.response_count += 1
            status = getattr(response, "status", None)
            if isinstance(status, int):
                activity.statuses.append(status)
            if method:
                activity.methods.add(method)
            if resource_type:
                activity.resource_types.add(resource_type)

        def on_websocket(websocket: WebSocket) -> None:
            endpoint_url = getattr(websocket, "url", "") or ""
            if not endpoint_url:
                return
            activity = touch(endpoint_url)
            activity.websocket_connections += 1
            activity.resource_types.add("websocket")
            try:
                websocket.on("framereceived", lambda payload: _increment_ws_frames(touch(endpoint_url), incoming=True))
                websocket.on("framesent", lambda payload: _increment_ws_frames(touch(endpoint_url), incoming=False))
            except Exception:
                return

        page.on("request", on_request)
        page.on("response", on_response)
        page.on("websocket", on_websocket)
        browser_manager.goto(page, url)
        if watch_seconds > 0:
            page.wait_for_timeout(int(watch_seconds * 1000))

        resolved_event_id = event_id or guess_event_id(url)
        ordered_activities = sort_activities(list(activities.values()))
        candidates = rank_live_source_candidates(ordered_activities, event_id=resolved_event_id, max_candidates=max_candidates)
        return SourceDiscoveryResult(
            page_title=page.title(),
            page_url=page.url,
            event_id=resolved_event_id,
            watch_seconds=watch_seconds,
            activities=ordered_activities,
            likely_live_sources=candidates,
        )
    finally:
        session.close()


def rank_live_source_candidates(activities: list[EndpointActivity], *, event_id: str | None, max_candidates: int = 5) -> list[LiveSourceCandidate]:
    """Rank endpoints by how likely they are to carry the live market updates."""

    scored: list[LiveSourceCandidate] = []
    for activity in activities:
        score = 0.0
        reasons: list[str] = []
        lower_url = activity.url.lower()
        path = urlsplit(activity.url).path.lower()

        repeated_hits = activity.response_count + activity.websocket_frames_in + activity.websocket_frames_out
        if repeated_hits > 1:
            score += min(repeated_hits, 6) * 2
            reasons.append(f"repeated_updates={repeated_hits}")

        if event_id and event_id in path:
            score += 12
            reasons.append("matches_event_id")

        if any(token in path for token in ("sport-events", "eventview", "markets", "odds", "bets", "selection")):
            score += 6
            reasons.append("sportsbook_endpoint")

        if any(token in path for token in ("normalized", "live")):
            score += 4
            reasons.append("live_or_normalized")

        if "/api/" in path:
            score += 2
            reasons.append("api_endpoint")

        if activity.websocket_connections:
            score += 8
            reasons.append("websocket_connection")

        if activity.websocket_frames_in or activity.websocket_frames_out:
            frame_count = activity.websocket_frames_in + activity.websocket_frames_out
            score += min(frame_count, 6) * 2
            reasons.append(f"websocket_frames={frame_count}")

        if _looks_like_noise_endpoint(lower_url):
            score -= 8
            reasons.append("noise_penalty")

        if score > 0 and _is_strong_live_candidate(activity, reasons, event_id=event_id):
            scored.append(LiveSourceCandidate(url=activity.url, score=score, reasons=reasons, activity=activity))

    scored.sort(key=lambda item: (-item.score, -item.activity.response_count, -item.activity.websocket_frames_in, item.url))
    return scored[:max_candidates]


def sort_activities(activities: list[EndpointActivity]) -> list[EndpointActivity]:
    """Stable ordering for JSON output."""

    return sorted(
        activities,
        key=lambda item: (
            -(item.response_count + item.websocket_frames_in + item.websocket_frames_out),
            -item.request_count,
            item.url,
        ),
    )


def guess_event_id(url: str) -> str | None:
    """Extract the likely event id from a bookmaker URL."""

    match = re.search(r"(\d{5,})", url)
    return match.group(1) if match else None


def _is_trackable_endpoint(url: str, resource_type: str, content_type: str = "") -> bool:
    lower_content_type = content_type.lower()
    lower_url = url.lower()
    return resource_type in {"xhr", "fetch"} or "json" in lower_content_type or "/api/" in lower_url


def _looks_like_noise_endpoint(lower_url: str) -> bool:
    noise_tokens = (
        "currency/extended",
        "general-settings",
        "translations",
        "schema",
        "metatags",
        "icon-widgets",
        "menus",
        "promotions",
        "popup-messages",
        "page-view",
        "languages",
        "ui-settings",
        "odds-configurations",
        "providers",
        "jackpots",
        "cookie",
        "consent",
        "collect?",
        "sidebar",
        "sport-events/live/count",
    )
    return any(token in lower_url for token in noise_tokens)


def _is_strong_live_candidate(activity: EndpointActivity, reasons: list[str], *, event_id: str | None) -> bool:
    if activity.websocket_connections or activity.websocket_frames_in or activity.websocket_frames_out:
        return True
    if "matches_event_id" in reasons and ("sportsbook_endpoint" in reasons or "live_or_normalized" in reasons):
        return True
    if activity.response_count > 1 and "sportsbook_endpoint" in reasons and "noise_penalty" not in reasons:
        return True
    return False


def _increment_ws_frames(activity: EndpointActivity, *, incoming: bool) -> None:
    if incoming:
        activity.websocket_frames_in += 1
        return
    activity.websocket_frames_out += 1
