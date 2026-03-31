from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class SiteProfile:
    """Site-specific transport and parsing settings."""

    bookmaker: str
    transport: str
    snapshot_endpoint_tokens: tuple[str, ...] = ()
    websocket_endpoint_tokens: tuple[str, ...] = ()
    discovery_terms: tuple[str, ...] = ()
    market_aliases: dict[str, str] = field(default_factory=dict)
    passive_observation_ms: int = 0

    def matches_snapshot_endpoint(self, url: str) -> bool:
        lower_url = url.lower()
        return any(token in lower_url for token in self.snapshot_endpoint_tokens)

    def matches_websocket_endpoint(self, url: str) -> bool:
        lower_url = url.lower()
        return any(token in lower_url for token in self.websocket_endpoint_tokens)


SITE_PROFILES: dict[str, SiteProfile] = {
    "winbet": SiteProfile(
        bookmaker="winbet",
        transport="xhr_snapshot",
        snapshot_endpoint_tokens=(
            "/api/sportsapi/public/sport-events/eventview/normalized/",
        ),
        discovery_terms=(
            "sport-events",
            "eventview",
            "normalized",
        ),
        passive_observation_ms=5_000,
    ),
    "sportmarket": SiteProfile(
        bookmaker="sportmarket",
        transport="websocket_push",
        snapshot_endpoint_tokens=(
            "/web/events/external/",
        ),
        websocket_endpoint_tokens=(
            "/cpricefeed/",
        ),
        discovery_terms=(
            "offers_event",
            "cpricefeed",
        ),
        market_aliases={
            "wdw": "Full Time Result",
            "oe": "Total Goals Odd/Even",
            "ah": "Asian Handicap",
            "ahou": "Asian Total Goals",
        },
        passive_observation_ms=8_000,
    ),
}


def get_site_profile(bookmaker: str) -> SiteProfile:
    """Return site settings for a supported bookmaker."""

    profile = SITE_PROFILES.get(bookmaker.lower())
    if profile is None:
        raise ValueError(f"Unsupported bookmaker profile '{bookmaker}'.")
    return profile
