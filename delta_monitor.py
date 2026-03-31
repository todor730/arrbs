from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime

from change_tracking import MarketChange, compare_event_markets
from extractors.base import BaseExtractor
from models import NormalizedEvent


@dataclass(slots=True)
class DeltaTick:
    index: int
    timestamp: datetime
    event: NormalizedEvent
    changes: list[MarketChange]
    is_initial: bool


def watch_event_deltas(
    *,
    extractor: BaseExtractor,
    url: str,
    interval_seconds: float,
    iterations: int,
) -> list[DeltaTick]:
    """Open one session and emit only deltas between consecutive snapshots."""

    session = extractor.open_page(url)
    ticks: list[DeltaTick] = []
    previous_event: NormalizedEvent | None = None
    try:
        for index in range(1, iterations + 1):
            collected = extractor.collect_from_page(page=session.page, url=url, navigate=index == 1)
            current_event = extractor.normalize(extractor.parse(collected, url))
            changes = [] if previous_event is None else compare_event_markets("main", previous_event, current_event)
            ticks.append(
                DeltaTick(
                    index=index,
                    timestamp=datetime.now(),
                    event=current_event,
                    changes=changes,
                    is_initial=previous_event is None,
                )
            )
            previous_event = current_event
            if index < iterations:
                time.sleep(max(interval_seconds, 0.0))
        return ticks
    finally:
        session.close()


def format_delta_tick(tick: DeltaTick) -> str:
    """Render one delta tick in a compact text format."""

    header = f"[{tick.timestamp.strftime('%H:%M:%S')}] tick={tick.index} status={tick.event.status} event={tick.event.match_name or tick.event.event_id or 'n/a'}"
    if tick.is_initial:
        return f"{header}\nInitial snapshot loaded: {len(tick.event.markets)} normalized markets."
    if not tick.changes:
        return f"{header}\nNo changes."
    lines = [header, f"Changes: {len(tick.changes)}"]
    for change in tick.changes:
        lines.append(f"{change.market_key} | line={change.line or 'n/a'} | {change.details}")
    return "\n".join(lines)
