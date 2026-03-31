from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import tkinter as tk
import webbrowser
from collections import deque
from contextlib import contextmanager
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
import threading
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText
from typing import Any

from arb import build_arbitrage, required_outcomes_for_market
from browser import BrowserManager, BrowserSession
from compare import aggregate_best_prices, is_market_comparable
from config import BrowserConfig, ExtractorConfig
from extractors.sportmarket import SportmarketExtractor
from extractors.winbet import WinbetExtractor
from models import ArbitrageOpportunity, ComparisonResult, NormalizedEvent, NormalizedMarket, RawMarket

try:  # pragma: no cover
    import winsound
except ImportError:  # pragma: no cover
    winsound = None  # type: ignore[assignment]


@dataclass(slots=True)
class DashboardSnapshot:
    updated_at: datetime
    comparison: ComparisonResult
    summary_text: str
    changes_text: str
    full_time_text: str
    half_time_text: str
    corners_text: str
    arbs_text: str
    all_lines_text: str
    changes: list["MarketChange"]
    is_initial_snapshot: bool


@dataclass(slots=True)
class MarketChange:
    monitor_key: str
    bookmaker: str
    market_key: str
    line: str | None
    change_type: str
    details: str
    outcome: str | None = None
    previous_odds: float | None = None
    current_odds: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "monitor_key": self.monitor_key,
            "bookmaker": self.bookmaker,
            "market_key": self.market_key,
            "line": self.line,
            "change_type": self.change_type,
            "details": self.details,
            "outcome": self.outcome,
            "previous_odds": round(self.previous_odds, 3) if self.previous_odds is not None else None,
            "current_odds": round(self.current_odds, 3) if self.current_odds is not None else None,
        }


@dataclass(slots=True)
class MonitoredPage:
    key: str
    url: str
    bookmaker: str
    page: Any = None


def launch_dashboard(
    *,
    winbet_config: ExtractorConfig,
    sportmarket_config: ExtractorConfig,
    winbet_url: str,
    winbet_ht_url: str | None,
    sportmarket_url: str,
    sportmarket_ht_url: str | None,
    sportmarket_corners_url: str | None,
    refresh_seconds: float,
    change_feed_path: str | None,
) -> None:
    app = LiveDashboardApp(
        winbet_config=winbet_config,
        sportmarket_config=sportmarket_config,
        winbet_url=winbet_url,
        sportmarket_url=sportmarket_url,
        sportmarket_ht_url=sportmarket_ht_url or derive_subsport_url(sportmarket_url, "half-time"),
        sportmarket_corners_url=sportmarket_corners_url or derive_subsport_url(sportmarket_url, "corners"),
        refresh_seconds=refresh_seconds,
        change_feed_path=Path(change_feed_path).expanduser() if change_feed_path else None,
    )
    app.run()


class LiveDashboardApp:
    """Dashboard that refreshes via extractor subprocesses and can open reference tabs."""

    INITIAL_REFRESH_OBSERVATION_MS = {
        "winbet": 2_000,
        "sportmarket": 2_500,
    }
    STEADY_REFRESH_OBSERVATION_MS = {
        "winbet": 350,
        "sportmarket": 700,
    }

    def __init__(
        self,
        *,
        winbet_config: ExtractorConfig,
        sportmarket_config: ExtractorConfig,
        winbet_url: str,
        sportmarket_url: str,
        sportmarket_ht_url: str,
        sportmarket_corners_url: str,
        refresh_seconds: float,
        change_feed_path: Path | None,
    ) -> None:
        self.winbet_config = winbet_config
        self.sportmarket_config = sportmarket_config
        self.refresh_seconds = max(refresh_seconds, 3.0)
        self.change_feed_path = change_feed_path
        self.last_refresh_started_at = 0.0
        self.last_arb_signatures: set[tuple[str, str | None, tuple[tuple[str, str], ...]]] = set()
        self.last_events_by_monitor: dict[str, NormalizedEvent] = {}
        self.prefetched_events_by_monitor: dict[str, NormalizedEvent] = {}
        self.monitor_pages: dict[str, MonitoredPage] = {}
        self.monitor_manager: BrowserManager | None = None
        self.monitor_session: BrowserSession | None = None
        self.active_cookie_text: str | None = None
        self.reference_browser_count = 0
        self.is_paused = True
        self.is_refreshing = False
        self.log_lines: deque[str] = deque(maxlen=500)
        self.browser_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dashboard-browser")
        self.worker_future: Future[Any] | None = None
        self.worker_job_name: str | None = None
        self.use_browser_worker = True
        self.pending_open_request: tuple[str | None, list[tuple[str, str, str]]] | None = None
        self.workspace_dir = Path(__file__).resolve().parent
        self.cli_path = self.workspace_dir / "cli.py"
        self.latest_snapshot: DashboardSnapshot | None = None

        self.root = tk.Tk()
        self.root.title("Arbitrage Live Dashboard")
        self.root.geometry("1560x1040")

        self.status_var = tk.StringVar(value="Paused. Paste cookies, enter URLs, then press Open Browsers.")
        self.countdown_var = tk.StringVar(value="Auto refresh: PAUSED")
        self.updated_var = tk.StringVar(value="Updated: n/a")
        self.alert_var = tk.StringVar(value="No live cross-book arb yet.")
        self.sound_enabled_var = tk.BooleanVar(value=True)

        self.winbet_url_var = tk.StringVar(value=winbet_url)
        self.sportmarket_url_var = tk.StringVar(value=sportmarket_url)
        self.sportmarket_ht_url_var = tk.StringVar(value=sportmarket_ht_url)
        self.sportmarket_corners_url_var = tk.StringVar(value=sportmarket_corners_url)
        self.urls_expanded = tk.BooleanVar(value=True)
        self.cookies_expanded = tk.BooleanVar(value=True)

        self._build_ui()
        self._bind_keys()

    def run(self) -> None:
        self._schedule_tick()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._log("INFO", "Dashboard started.")
        self.root.mainloop()

    def _build_ui(self) -> None:
        container = ttk.Frame(self.root, padding=12)
        container.pack(fill=tk.BOTH, expand=True)

        header = ttk.Frame(container)
        header.pack(fill=tk.X)
        ttk.Label(header, text="Live FT + HT + Corners Comparison", font=("Segoe UI", 16, "bold")).pack(side=tk.LEFT)
        ttk.Label(header, textvariable=self.updated_var).pack(side=tk.RIGHT, padx=(16, 0))
        ttk.Label(header, textvariable=self.countdown_var).pack(side=tk.RIGHT, padx=(16, 0))

        self.alert_label = tk.Label(container, textvariable=self.alert_var, bg="#203020", fg="#f6fff6", anchor="w", justify=tk.LEFT, padx=10, pady=8, font=("Segoe UI", 11, "bold"))
        self.alert_label.pack(fill=tk.X, pady=(8, 8))
        self.urls_frame = self._build_collapsible_section(container, "URLs", self.urls_expanded)
        self.urls_frame.columnconfigure(1, weight=1)
        rows = [
            ("Winbet FT", self.winbet_url_var),
            ("Sportmarket FT", self.sportmarket_url_var),
            ("Sportmarket HT", self.sportmarket_ht_url_var),
            ("Sportmarket Corners", self.sportmarket_corners_url_var),
        ]
        for index, (label, variable) in enumerate(rows):
            ttk.Label(self.urls_frame, text=label).grid(row=index, column=0, sticky="w", padx=(8, 8), pady=3)
            ttk.Entry(self.urls_frame, textvariable=variable).grid(row=index, column=1, sticky="ew", padx=(0, 8), pady=3)

        actions = ttk.Frame(self.urls_frame)
        actions.grid(row=0, column=2, rowspan=len(rows), sticky="ns", padx=(0, 8), pady=4)
        ttk.Button(actions, text="Apply URLs", command=self._apply_urls).pack(fill=tk.X)
        ttk.Button(actions, text="Refresh [F5]", command=self._manual_refresh).pack(fill=tk.X, pady=(8, 0))
        ttk.Button(actions, text="Open Browsers", command=self._open_browsers).pack(fill=tk.X, pady=(8, 0))

        self.cookies_frame = self._build_collapsible_section(container, "Cookies Paste (Netscape HTTP Cookie File)", self.cookies_expanded)
        self.cookies_text = ScrolledText(self.cookies_frame, wrap=tk.NONE, height=7, font=("Consolas", 9))
        self.cookies_text.pack(fill=tk.BOTH, expand=True)

        controls = ttk.Frame(container)
        controls.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(controls, text="Pause / Resume [Space]", command=self._toggle_pause).pack(side=tk.LEFT)
        ttk.Checkbutton(controls, text="Sound Alert [M]", variable=self.sound_enabled_var).pack(side=tk.LEFT, padx=(12, 0))
        ttk.Label(controls, textvariable=self.status_var).pack(side=tk.LEFT, padx=(12, 0))

        notebook = ttk.Notebook(container)
        notebook.pack(fill=tk.BOTH, expand=True)
        self.summary_text = self._add_tab(notebook, "Summary")
        self.changes_text = self._add_tab(notebook, "Changes")
        self.full_time_text = self._add_tab(notebook, "Full-Time")
        self.half_time_text = self._add_tab(notebook, "Half-Time")
        self.corners_text = self._add_tab(notebook, "Corners")
        self.arbs_text = self._add_tab(notebook, "Arbs")
        self.all_lines_text = self._add_tab(notebook, "All Lines")
        self.log_text = self._add_tab(notebook, "Log")

    def _build_collapsible_section(self, parent: ttk.Frame, title: str, state_var: tk.BooleanVar) -> ttk.Frame:
        wrapper = ttk.Frame(parent)
        wrapper.pack(fill=tk.BOTH, pady=(0, 8))
        header = ttk.Frame(wrapper)
        header.pack(fill=tk.X)
        body = ttk.Frame(wrapper)
        body.pack(fill=tk.BOTH, expand=True)

        def toggle() -> None:
            state_var.set(not state_var.get())
            if state_var.get():
                body.pack(fill=tk.BOTH, expand=True)
                button.configure(text=f"▼ {title}")
            else:
                body.pack_forget()
                button.configure(text=f"▶ {title}")

        button = ttk.Button(header, text=f"▼ {title}", command=toggle)
        button.pack(side=tk.LEFT)
        return body

    def _add_tab(self, notebook: ttk.Notebook, title: str) -> ScrolledText:
        frame = ttk.Frame(notebook)
        notebook.add(frame, text=title)
        widget = ScrolledText(frame, wrap=tk.NONE, font=("Consolas", 11), background="#161616", foreground="#f5f5f5", insertbackground="#f5f5f5")
        widget.pack(fill=tk.BOTH, expand=True)
        widget.configure(state=tk.DISABLED)
        return widget

    def _bind_keys(self) -> None:
        self.root.bind("<space>", lambda _event: self._toggle_pause())
        self.root.bind("<F5>", lambda _event: self._manual_refresh())
        self.root.bind("<m>", lambda _event: self._toggle_sound())
        self.root.bind("<Control-Return>", lambda _event: self._apply_urls())

    def _toggle_pause(self) -> None:
        self.is_paused = not self.is_paused
        if self.is_paused:
            self._set_status("Paused.")
            self.countdown_var.set("Auto refresh: PAUSED")
        else:
            self._set_status("Resumed.")
            self.last_refresh_started_at = time.time()

    def _toggle_sound(self) -> None:
        self.sound_enabled_var.set(not self.sound_enabled_var.get())
        self._set_status(f"Sound {'enabled' if self.sound_enabled_var.get() else 'disabled'}.")

    def _apply_urls(self) -> None:
        self._clear_snapshot_views()
        self._close_monitor_session()
        self.is_paused = True
        self.active_cookie_text = None
        self.reference_browser_count = 0
        self.last_arb_signatures.clear()
        self.last_events_by_monitor.clear()
        self.prefetched_events_by_monitor.clear()
        self._set_status("URLs applied. Old scan cleared. Press Open Browsers to start monitoring.")
        self.countdown_var.set("Auto refresh: PAUSED")

    def _manual_refresh(self) -> None:
        if not self.monitor_pages:
            self._set_status("No open monitoring tabs yet. Press Open Browsers first.", level="WARN")
            return
        self._refresh_now()

    def _open_browsers(self) -> None:
        cookie_text = self.cookies_text.get("1.0", tk.END).strip() or None
        targets = [
            ("winbet_ft", "winbet", self.winbet_url_var.get().strip()),
            ("sportmarket_ft", "sportmarket", self.sportmarket_url_var.get().strip()),
            ("sportmarket_ht", "sportmarket", self.sportmarket_ht_url_var.get().strip()),
            ("sportmarket_corners", "sportmarket", self.sportmarket_corners_url_var.get().strip()),
        ]

        if not any(url for _key, _book, url in targets):
            self._set_status("No URLs configured.", level="WARN")
            return
        self.monitor_pages = {}
        self.prefetched_events_by_monitor.clear()
        self.last_events_by_monitor.clear()
        self.last_arb_signatures.clear()
        self.is_paused = True
        self.active_cookie_text = cookie_text
        self.pending_open_request = (cookie_text, targets)
        self._submit_browser_job(
            "open_browsers",
            lambda: self._open_browsers_worker(cookie_text, targets),
            self._on_open_browsers_done,
        )

    def _build_monitor_config(self, bookmaker: str, cookie_text: str | None) -> BrowserConfig:
        source = self.winbet_config.browser if bookmaker == "winbet" else self.sportmarket_config.browser
        fallback = self.sportmarket_config.browser if bookmaker == "winbet" else self.winbet_config.browser
        executable_path = source.executable_path if bookmaker != "winbet" else (source.executable_path or fallback.executable_path)
        return BrowserConfig(
            headless=False,
            cdp_url=None,
            user_data_dir=None,
            profile_directory=None,
            executable_path=executable_path,
            storage_state_path=None,
            slow_mo_ms=source.slow_mo_ms,
            navigation_timeout_ms=max(source.navigation_timeout_ms, fallback.navigation_timeout_ms),
            action_timeout_ms=max(source.action_timeout_ms, fallback.action_timeout_ms),
            post_navigation_wait_ms=max(source.post_navigation_wait_ms, fallback.post_navigation_wait_ms),
            dom_watch_timeout_ms=max(source.dom_watch_timeout_ms, fallback.dom_watch_timeout_ms),
            mutation_watch_ms=max(source.mutation_watch_ms, fallback.mutation_watch_ms),
            action_retries=max(source.action_retries, fallback.action_retries),
            cookies_netscape=cookie_text,
            extra_http_headers={},
        )

    def _clear_snapshot_views(self) -> None:
        placeholder = "Waiting for Open Browsers..."
        for widget in (self.summary_text, self.changes_text, self.full_time_text, self.half_time_text, self.corners_text, self.arbs_text, self.all_lines_text):
            self._set_text(widget, placeholder)
        self.alert_var.set("No live cross-book arb yet.")
        self.updated_var.set("Updated: n/a")
    def _close_monitor_session(self) -> None:
        if self.monitor_session is not None:
            try:
                self.monitor_session.close()
            except Exception:
                pass
        self.monitor_session = None
        self.monitor_manager = None
        self.monitor_pages.clear()
        self.prefetched_events_by_monitor.clear()
        self.reference_browser_count = 0

    def _schedule_tick(self) -> None:
        self._update_countdown()
        if not self.is_paused and self.monitor_pages and not self.is_refreshing:
            if (time.time() - self.last_refresh_started_at) >= self.refresh_seconds:
                self._refresh_now()
        self.root.after(500, self._schedule_tick)

    def _update_countdown(self) -> None:
        if self.is_paused:
            self.countdown_var.set("Auto refresh: PAUSED")
            return
        if self.is_refreshing:
            self.countdown_var.set("Auto refresh: updating...")
            return
        remaining = max(0.0, self.refresh_seconds - (time.time() - self.last_refresh_started_at))
        self.countdown_var.set(f"Next refresh in: {remaining:0.1f}s")

    def _refresh_now(self) -> None:
        if self.is_refreshing or self.worker_future is not None:
            return
        self.is_refreshing = True
        self.last_refresh_started_at = time.time()
        self._set_status("Refreshing via external extractors...")
        self.root.update_idletasks()
        if self.use_browser_worker:
            self._submit_browser_job("refresh", self._build_snapshot, self._on_refresh_done)
        else:
            self._run_refresh_sync()

    def _apply_snapshot(self, snapshot: DashboardSnapshot) -> None:
        self.latest_snapshot = snapshot
        self._maybe_alert(snapshot)
        self.updated_var.set(f"Updated: {snapshot.updated_at.strftime('%H:%M:%S')}")
        self._set_text(self.summary_text, snapshot.summary_text)
        self._set_text(self.changes_text, snapshot.changes_text)
        self._set_text(self.full_time_text, snapshot.full_time_text)
        self._set_text(self.half_time_text, snapshot.half_time_text)
        self._set_text(self.corners_text, snapshot.corners_text)
        self._set_text(self.arbs_text, snapshot.arbs_text)
        self._set_text(self.all_lines_text, snapshot.all_lines_text)
        self._write_change_feed(snapshot)
        if snapshot.is_initial_snapshot:
            self._set_status("Initial snapshot loaded. Change tracking is active.")
        elif snapshot.changes:
            self._set_status(f"Snapshot updated. Detected {len(snapshot.changes)} change(s).")
        else:
            self._set_status("Snapshot updated. No new market changes.")

    def _maybe_alert(self, snapshot: DashboardSnapshot) -> None:
        signatures = {arb_signature(item) for item in snapshot.comparison.arbitrage_opportunities}
        if snapshot.comparison.arbitrage_opportunities:
            top = snapshot.comparison.arbitrage_opportunities[0]
            odds = " | ".join(
                f"{outcome} {value:.3f} @ {top.bookmakers.get(outcome, 'n/a')}"
                for outcome, value in ordered_outcome_items(top.outcomes)
            )
            self.alert_var.set(f"TOP ARB: {top.market_key} | line {top.line or 'n/a'} | {top.arb_percentage:.2f}%\n{odds}")
            self.alert_label.configure(bg="#244c24")
        else:
            self.alert_var.set("No live cross-book arb yet.")
            self.alert_label.configure(bg="#203020")
        if signatures - self.last_arb_signatures and self.sound_enabled_var.get():
            self._play_alert_sound()
        self.last_arb_signatures = signatures

    def _play_alert_sound(self) -> None:  # pragma: no cover
        if winsound is None:
            return
        winsound.Beep(1300, 180)
        winsound.Beep(1700, 220)

    def _render_arb_actions(self, opportunities: list[ArbitrageOpportunity]) -> None:
        return

    def _open_arb_betslips(self, opportunity: ArbitrageOpportunity) -> None:
        try:
            payload = build_arb_betslip_request(
                opportunity,
                self.last_events_by_monitor,
                cookie_text=self.active_cookie_text,
            )
        except Exception as exc:
            self._set_status(f"Open betslips failed: {exc}", level="ERROR")
            return

        handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False)
        try:
            json.dump(payload, handle, ensure_ascii=False)
            handle.flush()
            handle.close()
            command = self._build_open_betslips_command(handle.name)
            self._log("INFO", f"Launching betslip opener for {opportunity.market_key} line={opportunity.line or 'n/a'}.")
            subprocess.Popen(
                command,
                cwd=str(self.workspace_dir),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self._set_status(f"Opening betslips for {opportunity.market_key} line {opportunity.line or 'n/a'}.")
        except Exception as exc:
            self._set_status(f"Open betslips failed: {exc}", level="ERROR")
            try:
                Path(handle.name).unlink(missing_ok=True)
            except OSError:
                pass

    def _build_open_betslips_command(self, payload_path: str) -> list[str]:
        command = [
            sys.executable,
            str(self.cli_path),
            "open-arb-betslips",
            "--payload",
            payload_path,
            "--hold-seconds",
            "1800",
            "--log-level",
            self.winbet_config.log_level,
            "--headless-a",
            "false",
            "--headless-b",
            "false",
        ]
        for prefix, config in (("a", self.winbet_config.browser), ("b", self.sportmarket_config.browser)):
            if config.cdp_url:
                command.extend([f"--cdp-url-{prefix}", config.cdp_url])
            if config.user_data_dir:
                command.extend([f"--user-data-dir-{prefix}", config.user_data_dir])
            if config.profile_directory:
                command.extend([f"--profile-directory-{prefix}", config.profile_directory])
            if config.executable_path:
                command.extend([f"--executable-path-{prefix}", config.executable_path])
            if config.storage_state_path:
                command.extend([f"--storage-state-path-{prefix}", config.storage_state_path])
            if config.slow_mo_ms:
                command.extend([f"--slow-mo-ms-{prefix}", str(config.slow_mo_ms)])
        return command

    def _set_text(self, widget: ScrolledText, value: str) -> None:
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert(tk.END, value)
        widget.see(tk.END)
        widget.configure(state=tk.DISABLED)

    def _set_status(self, message: str, *, level: str = "INFO", log: bool = True) -> None:
        self.status_var.set(message)
        if log:
            self._log(level, message)

    def _log(self, level: str, message: str) -> None:
        if threading.current_thread() is not threading.main_thread():
            self.root.after(0, lambda: self._log(level, message))
            return
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log_lines.append(f"[{timestamp}] {level.upper():<5} {message}")
        if hasattr(self, "log_text"):
            self._set_text(self.log_text, "\n".join(self.log_lines))

    def _build_snapshot(self) -> DashboardSnapshot:
        if self.prefetched_events_by_monitor:
            current_events = {
                "winbet_ft": self.prefetched_events_by_monitor.get("winbet_ft", empty_event("winbet", "")),
                "sportmarket_ft": self.prefetched_events_by_monitor.get("sportmarket_ft", empty_event("sportmarket", "")),
                "sportmarket_ht": self.prefetched_events_by_monitor.get("sportmarket_ht", empty_event("sportmarket", "")),
                "sportmarket_corners": self.prefetched_events_by_monitor.get("sportmarket_corners", empty_event("sportmarket", "")),
            }
            self.prefetched_events_by_monitor = {}
        else:
            winbet_ft = self._load_monitored_event("winbet_ft")
            sportmarket_ft = self._load_monitored_event("sportmarket_ft")
            sportmarket_ht = self._load_monitored_event("sportmarket_ht") if "sportmarket_ht" in self.monitor_pages else empty_event("sportmarket", "")
            sportmarket_corners = self._load_monitored_event("sportmarket_corners") if "sportmarket_corners" in self.monitor_pages else empty_event("sportmarket", "")
            current_events = {
                "winbet_ft": winbet_ft,
                "sportmarket_ft": sportmarket_ft,
                "sportmarket_ht": sportmarket_ht,
                "sportmarket_corners": sportmarket_corners,
            }
        winbet_ft = current_events["winbet_ft"]
        sportmarket_ft = current_events["sportmarket_ft"]
        sportmarket_ht = current_events["sportmarket_ht"]
        sportmarket_corners = current_events["sportmarket_corners"]
        changes = build_market_changes(self.last_events_by_monitor, current_events)
        is_initial_snapshot = not self.last_events_by_monitor
        self.last_events_by_monitor = current_events

        winbet_compare = clone_event_with_markets(
            winbet_ft,
            {
                **filter_full_time_markets(winbet_ft.markets),
                **filter_corners_markets(winbet_ft.markets),
            },
        )
        sportmarket_compare = clone_event_with_markets(
            sportmarket_ft,
            {
                **filter_full_time_markets(sportmarket_ft.markets),
                **filter_half_time_markets(sportmarket_ht.markets),
                **filter_corners_markets(sportmarket_corners.markets),
            },
        )
        comparison = build_dashboard_comparison(winbet_event=winbet_compare, sportmarket_event=sportmarket_compare, bankroll=self.winbet_config.bankroll)
        return DashboardSnapshot(
            updated_at=datetime.now(),
            comparison=comparison,
            summary_text=format_summary_text(
                winbet_compare,
                sportmarket_compare,
                comparison,
                ht_enabled="sportmarket_ht" in self.monitor_pages,
                browser_count=self.reference_browser_count,
                tab_count=len(self.monitor_pages),
            ),
            changes_text=format_changes_text(changes, is_initial_snapshot=is_initial_snapshot),
            full_time_text=format_full_time_text(winbet_compare, sportmarket_compare),
            half_time_text=format_half_time_text(sportmarket_ht, enabled="sportmarket_ht" in self.monitor_pages),
            corners_text=format_corners_text(winbet_compare, sportmarket_corners),
            arbs_text=format_arb_text(comparison.arbitrage_opportunities),
            all_lines_text=format_all_lines_text(winbet_compare, sportmarket_compare, sportmarket_ht, sportmarket_corners),
            changes=changes,
            is_initial_snapshot=is_initial_snapshot,
        )

    def _load_monitored_event(self, monitor_key: str) -> NormalizedEvent:
        monitored = self.monitor_pages.get(monitor_key)
        if monitored is None:
            return empty_event("unknown", "")
        return self._collect_monitored_event(
            monitored,
            cookie_text=self.active_cookie_text if monitored.bookmaker == "sportmarket" else None,
        )

    def _extractor_for_bookmaker(self, bookmaker: str):
        if bookmaker == "winbet":
            return WinbetExtractor(self.winbet_config)
        return SportmarketExtractor(self.sportmarket_config)

    def _collect_event_from_open_tab(self, monitored: MonitoredPage, *, navigate: bool) -> NormalizedEvent:
        extractor = self._extractor_for_bookmaker(monitored.bookmaker)
        passive_observation_ms = (
            self.INITIAL_REFRESH_OBSERVATION_MS.get(monitored.bookmaker, 1_000)
            if navigate
            else self.STEADY_REFRESH_OBSERVATION_MS.get(monitored.bookmaker, 500)
        )
        collected = extractor.collect_from_page(
            page=monitored.page,
            url=monitored.url,
            navigate=navigate,
            passive_observation_ms_override=passive_observation_ms,
            include_dom=True,
        )
        raw_event = extractor.parse(collected, monitored.url)
        normalized = extractor.normalize(raw_event)
        normalized.warnings = list(
            dict.fromkeys(
                [f"Monitoring already-open {monitored.bookmaker} tab without forced reload."]
                + list(normalized.warnings)
            )
        )
        return normalized

    def _submit_browser_job(
        self,
        job_name: str,
        fn,
        done_callback,
    ) -> None:
        if self.worker_future is not None:
            self._set_status("Browser worker is busy. Please wait for the current action to finish.", level="WARN")
            return
        self.worker_job_name = job_name
        self._log("INFO", f"Queued {job_name} job.")
        self.worker_future = self.browser_executor.submit(fn)
        self.worker_future.add_done_callback(lambda future: self.root.after(0, lambda: done_callback(future)))

    def _open_browsers_worker(
        self,
        cookie_text: str | None,
        targets: list[tuple[str, str, str]],
    ) -> tuple[dict[str, MonitoredPage], dict[str, NormalizedEvent], str, int]:
        created_pages: dict[str, MonitoredPage] = {}
        prefetched_events: dict[str, NormalizedEvent] = {}
        for target in targets:
            key, bookmaker, url = target
            if not url:
                continue
            created_pages[key] = MonitoredPage(key=key, url=url, bookmaker=bookmaker)

        self._log("INFO", f"Open Browsers started for {len(created_pages)} monitoring target(s).")
        browser_count = self._launch_reference_browsers(created_pages.values())
        for key, monitored in created_pages.items():
            prefetched_events[key] = self._collect_monitored_event(monitored, cookie_text=cookie_text)

        mode_labels = []
        if any(item.bookmaker == "winbet" for item in created_pages.values()):
            browser_name = self._reference_browser_name("winbet")
            mode_labels.append(f"winbet:{browser_name}")
        if any(item.bookmaker == "sportmarket" for item in created_pages.values()):
            mode_labels.append("sportmarket:background-extract")
        return created_pages, prefetched_events, ", ".join(mode_labels), browser_count

    def _on_open_browsers_done(self, future: Future[Any]) -> None:
        self.worker_future = None
        self.worker_job_name = None
        try:
            created_pages, prefetched_events, mode_label, browser_count = future.result()
        except Exception as exc:
            self._set_status(f"Open Browsers failed: {exc}", level="ERROR")
            self.alert_var.set(f"Open Browsers failed: {exc}")
            self.alert_label.configure(bg="#4b1f1f")
            return
        self.monitor_pages = created_pages
        self.prefetched_events_by_monitor = prefetched_events
        self.reference_browser_count = browser_count
        self.is_paused = False
        self.last_refresh_started_at = time.time()
        self._set_status(
            f"{mode_label} with {len(self.monitor_pages)} monitoring target(s). "
            "Monitoring now runs via external extractors."
        )
        self._refresh_now()

    def _on_refresh_done(self, future: Future[Any]) -> None:
        self.worker_future = None
        self.worker_job_name = None
        self.is_refreshing = False
        try:
            snapshot = future.result()
        except Exception as exc:
            self._set_status(f"Refresh failed: {exc}", level="ERROR")
            self.alert_var.set(f"Refresh failed: {exc}")
            self.alert_label.configure(bg="#4b1f1f")
            return
        self._apply_snapshot(snapshot)

    def _collect_monitored_event(self, monitored: MonitoredPage, *, cookie_text: str | None = None) -> NormalizedEvent:
        self._log("INFO", f"Extracting {monitored.bookmaker} -> {monitored.key}")
        current_event = self._run_extract_subprocess(monitored, cookie_text=cookie_text)
        current_event.warnings.append(f"Loaded via external {monitored.bookmaker} extract subprocess.")
        self._log(
            "INFO",
            f"Loaded {monitored.key}: status={current_event.status} markets={len(current_event.markets)} warnings={len(current_event.warnings)}",
        )
        for warning in current_event.warnings:
            self._log("WARN", f"{monitored.key}: {warning}")
        ignored_codes = current_event.metadata.get("ignored_offer_codes") if isinstance(current_event.metadata, dict) else None
        if isinstance(ignored_codes, dict) and ignored_codes:
            for channel, codes in ignored_codes.items():
                self._log("WARN", f"{monitored.key}: unsupported {channel} codes -> {', '.join(str(code) for code in codes)}")
        previous_event = self.last_events_by_monitor.get(monitored.key)
        return merge_monitored_event(previous_event, current_event)

    def _launch_reference_browsers(self, targets) -> int:
        winbet_urls = [item.url for item in targets if item.bookmaker == "winbet" and item.url]
        if not winbet_urls:
            return 0
        config = self._build_monitor_config("winbet", None)
        self._open_urls_in_browser(winbet_urls, executable_path=config.executable_path)
        return 1

    def _reference_browser_name(self, bookmaker: str) -> str:
        config = self._build_monitor_config(bookmaker, None)
        if config.executable_path:
            return Path(config.executable_path).stem
        return "default-browser"

    def _open_urls_in_browser(self, urls: list[str], *, executable_path: str | None) -> None:
        if not urls:
            return
        if executable_path:
            self._log("INFO", f"Opening {len(urls)} reference URL(s) in {Path(executable_path).stem}.")
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(
                [executable_path, *urls],
                cwd=str(self.workspace_dir),
                creationflags=creationflags,
            )
            return
        for url in urls:
            self._log("INFO", f"Opening reference URL in default browser: {url}")
            try:
                os.startfile(url)  # type: ignore[attr-defined]
            except AttributeError:
                webbrowser.open_new_tab(url)

    def _run_extract_subprocess(self, monitored: MonitoredPage, *, cookie_text: str | None) -> NormalizedEvent:
        with self._temporary_cookie_file(cookie_text if monitored.bookmaker == "sportmarket" else None) as cookies_file:
            command = self._build_extract_command(monitored, cookies_file=cookies_file)
            self._log("INFO", f"Running extract command for {monitored.key}.")
            completed = subprocess.run(
                command,
                cwd=str(self.workspace_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        if completed.returncode != 0:
            error_details = completed.stderr.strip() or completed.stdout.strip() or f"exit code {completed.returncode}"
            self._log("ERROR", f"{monitored.bookmaker} extract failed for {monitored.key}: {error_details}")
            raise RuntimeError(f"{monitored.bookmaker} extract failed: {error_details}")
        payload = extract_json_object(completed.stdout)
        return normalized_event_from_dict(payload)

    def _build_extract_command(self, monitored: MonitoredPage, *, cookies_file: str | None) -> list[str]:
        config = self._build_monitor_config(monitored.bookmaker, self.active_cookie_text if monitored.bookmaker == "sportmarket" else None)
        command = [
            sys.executable,
            str(self.cli_path),
            "extract",
            "--book",
            monitored.bookmaker,
            "--mode",
            "passive_network",
            "--url",
            monitored.url,
            "--bankroll",
            str(self.winbet_config.bankroll if monitored.bookmaker == "winbet" else self.sportmarket_config.bankroll),
            "--log-level",
            self.winbet_config.log_level if monitored.bookmaker == "winbet" else self.sportmarket_config.log_level,
            "--headless",
            "true",
        ]
        if config.cdp_url:
            command.extend(["--cdp-url", config.cdp_url])
        if config.user_data_dir:
            command.extend(["--user-data-dir", config.user_data_dir])
        if config.profile_directory:
            command.extend(["--profile-directory", config.profile_directory])
        if config.executable_path:
            command.extend(["--executable-path", config.executable_path])
        if config.storage_state_path:
            command.extend(["--storage-state-path", config.storage_state_path])
        if config.slow_mo_ms:
            command.extend(["--slow-mo-ms", str(config.slow_mo_ms)])
        if cookies_file:
            command.extend(["--cookies-file", cookies_file])
        return command

    @contextmanager
    def _temporary_cookie_file(self, cookie_text: str | None):
        if not cookie_text:
            yield None
            return
        handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False)
        try:
            handle.write(cookie_text)
            handle.flush()
            handle.close()
            yield handle.name
        finally:
            try:
                Path(handle.name).unlink(missing_ok=True)
            except OSError:
                pass

    def _on_close(self) -> None:
        self._log("INFO", "Dashboard closing.")
        self._close_monitor_session()
        self.browser_executor.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()

    def _run_open_browsers_sync(self) -> None:
        assert self.pending_open_request is not None
        cookie_text, targets = self.pending_open_request
        try:
            self._close_monitor_session()
            shared_config = self._build_monitor_config("sportmarket", cookie_text)
            self.monitor_manager = BrowserManager(shared_config)
            self.monitor_session = self.monitor_manager.open()
            created_pages: dict[str, MonitoredPage] = {}
            first_page = self.monitor_session.page
            first_page_used = False
            for key, bookmaker, url in targets:
                if not url:
                    continue
                page = first_page if not first_page_used else self.monitor_session.context.new_page()
                first_page_used = True
                self.monitor_manager.goto(page, url)
                monitored = MonitoredPage(key=key, url=url, bookmaker=bookmaker, page=page)
                created_pages[key] = monitored
        except Exception as exc:
            self._close_monitor_session()
            self._set_status(f"Open Browsers failed: {exc}", level="ERROR")
            self.alert_var.set(f"Open Browsers failed: {exc}")
            self.alert_label.configure(bg="#4b1f1f")
            return
        self.monitor_pages = created_pages
        self.prefetched_events_by_monitor = {}
        self.reference_browser_count = 1 if created_pages else 0
        self.is_paused = True
        self.last_refresh_started_at = 0.0
        self._set_status(
            f"Opened 1 incognito monitoring browser with {len(self.monitor_pages)} tab(s). "
            "Tabs are loaded and held open. Press Refresh or Resume to start parsing from them."
        )
        self.countdown_var.set("Auto refresh: PAUSED")

    def _run_refresh_sync(self) -> None:
        try:
            snapshot = self._build_snapshot()
        except Exception as exc:
            self.is_refreshing = False
            self._set_status(f"Refresh failed: {exc}", level="ERROR")
            self.alert_var.set(f"Refresh failed: {exc}")
            self.alert_label.configure(bg="#4b1f1f")
            return
        self.is_refreshing = False
        self._apply_snapshot(snapshot)

    def _write_change_feed(self, snapshot: DashboardSnapshot) -> None:
        if self.change_feed_path is None:
            return
        if not snapshot.is_initial_snapshot and not snapshot.changes:
            return
        payload = {
            "timestamp": snapshot.updated_at.isoformat(),
            "snapshot_type": "initial" if snapshot.is_initial_snapshot else "delta",
            "change_count": len(snapshot.changes),
            "changes": [change.to_dict() for change in snapshot.changes],
            "top_arb": snapshot.comparison.arbitrage_opportunities[0].to_dict() if snapshot.comparison.arbitrage_opportunities else None,
        }
        self.change_feed_path.parent.mkdir(parents=True, exist_ok=True)
        with self.change_feed_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False))
            handle.write("\n")


def derive_subsport_url(base_url: str, subsport: str) -> str:
    if not base_url:
        return ""
    if "subsport=" in base_url:
        return base_url.split("?", 1)[0] + f"?subsport={subsport}"
    return f"{base_url}?subsport={subsport}"


def extract_json_object(text: str) -> dict[str, Any]:
    stripped = text.strip()
    if not stripped:
        raise ValueError("extract returned no JSON output.")
    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError:
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start < 0 or end < start:
            raise ValueError(f"extract returned non-JSON output: {stripped[:240]}")
        payload = json.loads(stripped[start : end + 1])
    if not isinstance(payload, dict):
        raise ValueError("extract returned JSON, but not an object payload.")
    return payload


def normalized_event_from_dict(payload: dict[str, Any]) -> NormalizedEvent:
    markets_payload = payload.get("markets", {})
    raw_markets_payload = payload.get("raw_markets", [])
    markets = {
        market_key: NormalizedMarket(
            market_key=market_key,
            line=market_payload.get("line"),
            outcomes={str(name): float(odds) for name, odds in market_payload.get("outcomes", {}).items()},
            source_markets=list(market_payload.get("source_markets", [])),
        )
        for market_key, market_payload in markets_payload.items()
        if isinstance(market_payload, dict)
    }
    raw_markets = [
        RawMarket(
            name=str(item.get("name", "")),
            line=item.get("line"),
            outcomes={str(name): float(odds) for name, odds in item.get("outcomes", {}).items()},
            source=str(item.get("source", "")),
        )
        for item in raw_markets_payload
        if isinstance(item, dict)
    ]
    return NormalizedEvent(
        bookmaker=str(payload.get("bookmaker", "unknown")),
        event_id=payload.get("event_id"),
        match_name=payload.get("match_name"),
        source_url=str(payload.get("source_url", "")),
        status=str(payload.get("status", "partial")),
        warnings=[str(item) for item in payload.get("warnings", [])],
        markets=markets,
        raw_markets=raw_markets,
    )


def empty_event(bookmaker: str, url: str) -> NormalizedEvent:
    return NormalizedEvent(bookmaker=bookmaker, event_id=None, match_name=None, source_url=url, status="partial", warnings=["No monitoring tab available."], markets={})


def clone_event_with_markets(event: NormalizedEvent, markets: dict[str, NormalizedMarket]) -> NormalizedEvent:
    return NormalizedEvent(
        bookmaker=event.bookmaker,
        event_id=event.event_id,
        match_name=event.match_name,
        source_url=event.source_url,
        status=event.status,
        warnings=list(event.warnings),
        markets=markets,
        raw_markets=list(event.raw_markets),
        metadata=dict(event.metadata),
    )


def clone_market(market: NormalizedMarket) -> NormalizedMarket:
    return NormalizedMarket(
        market_key=market.market_key,
        line=market.line,
        outcomes=dict(market.outcomes),
        source_markets=list(market.source_markets),
    )


def merge_monitored_event(previous_event: NormalizedEvent | None, current_event: NormalizedEvent) -> NormalizedEvent:
    if previous_event is None:
        return current_event
    if current_event.status != "ok" or not current_event.markets:
        return NormalizedEvent(
            bookmaker=previous_event.bookmaker,
            event_id=current_event.event_id or previous_event.event_id,
            match_name=current_event.match_name or previous_event.match_name,
            source_url=current_event.source_url or previous_event.source_url,
            status=previous_event.status,
            warnings=list(dict.fromkeys(list(previous_event.warnings) + list(current_event.warnings))),
            markets={key: clone_market(market) for key, market in previous_event.markets.items()},
            raw_markets=list(current_event.raw_markets) or list(previous_event.raw_markets),
            metadata=dict(previous_event.metadata) | dict(current_event.metadata) | {"merged_from_previous": True},
        )
    if current_event.bookmaker != "sportmarket":
        return current_event
    if not should_merge_sportmarket_snapshot(previous_event, current_event):
        return current_event

    merged_markets = {key: clone_market(market) for key, market in previous_event.markets.items()}
    for market_key, market in current_event.markets.items():
        if is_suspicious_sportmarket_market(market_key, market, previous_event.markets.get(market_key)):
            continue
        merged_markets[market_key] = clone_market(market)

    return NormalizedEvent(
        bookmaker=current_event.bookmaker,
        event_id=current_event.event_id or previous_event.event_id,
        match_name=current_event.match_name or previous_event.match_name,
        source_url=current_event.source_url,
        status=previous_event.status if current_event.status != "ok" and previous_event.status == "ok" else current_event.status,
        warnings=list(dict.fromkeys(list(previous_event.warnings) + list(current_event.warnings))),
        markets=merged_markets,
        raw_markets=list(current_event.raw_markets) or list(previous_event.raw_markets),
        metadata=dict(previous_event.metadata) | dict(current_event.metadata) | {"merged_from_previous": True},
    )


def should_merge_sportmarket_snapshot(previous_event: NormalizedEvent, current_event: NormalizedEvent) -> bool:
    if current_event.status != "ok":
        return True
    if not current_event.markets:
        return True
    if len(current_event.markets) < len(previous_event.markets):
        return True
    return any(
        is_suspicious_sportmarket_market(market_key, market, previous_event.markets.get(market_key))
        for market_key, market in current_event.markets.items()
    )


def is_suspicious_sportmarket_market(
    market_key: str,
    market: NormalizedMarket,
    previous_market: NormalizedMarket | None = None,
) -> bool:
    if market_key != "1X2" or len(market.outcomes) != 3:
        return False
    rounded_values = {round(odds, 3) for odds in market.outcomes.values()}
    if len(rounded_values) != 1:
        return False
    if previous_market is None:
        return True
    previous_values = {round(odds, 3) for odds in previous_market.outcomes.values()}
    return len(previous_values) > 1


def filter_full_time_markets(markets: dict[str, NormalizedMarket]) -> dict[str, NormalizedMarket]:
    return {key: market for key, market in markets.items() if not key.startswith(("HT_", "SH_", "CORNERS_")) and is_market_comparable(key)}


def filter_half_time_markets(markets: dict[str, NormalizedMarket]) -> dict[str, NormalizedMarket]:
    return {key: market for key, market in markets.items() if key.startswith("HT_") and is_market_comparable(key)}


def filter_corners_markets(markets: dict[str, NormalizedMarket]) -> dict[str, NormalizedMarket]:
    return {key: market for key, market in markets.items() if key.startswith("CORNERS_") and is_market_comparable(key)}


def build_dashboard_comparison(*, winbet_event: NormalizedEvent, sportmarket_event: NormalizedEvent, bankroll: float) -> ComparisonResult:
    best_prices = aggregate_best_prices([winbet_event, sportmarket_event])
    opportunities: list[ArbitrageOpportunity] = []
    for market_key, market in best_prices.items():
        required = required_outcomes_for_market(market_key)
        if required is None or not all(outcome in market.outcomes for outcome in required):
            continue
        books = {outcome: market.outcomes[outcome].bookmaker for outcome in required}
        if len(set(books.values())) < 2:
            continue
        opportunity = build_arbitrage(
            market_key=market_key,
            line=market.line,
            odds_by_outcome={outcome: market.outcomes[outcome].odds for outcome in required},
            bookmaker_by_outcome=books,
            bankroll=bankroll,
        )
        if opportunity is not None:
            opportunities.append(opportunity)
    opportunities.sort(key=lambda item: item.arb_percentage, reverse=True)
    return ComparisonResult(events=[winbet_event, sportmarket_event], best_odds=best_prices, arbitrage_opportunities=opportunities, warnings=list(dict.fromkeys(list(winbet_event.warnings) + list(sportmarket_event.warnings))), bankroll=bankroll)


def build_market_changes(previous_events: dict[str, NormalizedEvent], current_events: dict[str, NormalizedEvent]) -> list[MarketChange]:
    changes: list[MarketChange] = []
    for monitor_key, current_event in current_events.items():
        previous_event = previous_events.get(monitor_key)
        if previous_event is None:
            continue
        changes.extend(compare_event_markets(monitor_key, previous_event, current_event))
    return sorted(changes, key=lambda item: (item.monitor_key, market_sort_key(item.market_key, item.line), item.change_type, item.outcome or ""))


def compare_event_markets(monitor_key: str, previous_event: NormalizedEvent, current_event: NormalizedEvent) -> list[MarketChange]:
    changes: list[MarketChange] = []
    market_keys = set(previous_event.markets) | set(current_event.markets)
    for market_key in sorted(market_keys, key=lambda key: market_sort_key(key, resolve_market_line(previous_event.markets.get(key), current_event.markets.get(key)))):
        previous_market = previous_event.markets.get(market_key)
        current_market = current_event.markets.get(market_key)
        line = resolve_market_line(previous_market, current_market)
        if previous_market is None and current_market is not None:
            changes.append(
                MarketChange(
                    monitor_key=monitor_key,
                    bookmaker=current_event.bookmaker,
                    market_key=market_key,
                    line=line,
                    change_type="added",
                    details=render_market_outcomes(current_market),
                )
            )
            continue
        if previous_market is not None and current_market is None:
            changes.append(
                MarketChange(
                    monitor_key=monitor_key,
                    bookmaker=current_event.bookmaker,
                    market_key=market_key,
                    line=line,
                    change_type="removed",
                    details=render_market_outcomes(previous_market),
                )
            )
            continue
        if previous_market is None or current_market is None:
            continue
        outcome_names = set(previous_market.outcomes) | set(current_market.outcomes)
        for outcome in ordered_outcomes(outcome_names):
            previous_odds = previous_market.outcomes.get(outcome)
            current_odds = current_market.outcomes.get(outcome)
            if previous_odds == current_odds:
                continue
            if previous_odds is None and current_odds is not None:
                change_type = "outcome_added"
                details = f"{outcome} added at {current_odds:.3f}"
            elif previous_odds is not None and current_odds is None:
                change_type = "outcome_removed"
                details = f"{outcome} removed (was {previous_odds:.3f})"
            else:
                change_type = "odds_changed"
                details = f"{outcome} {previous_odds:.3f} -> {current_odds:.3f}"
            changes.append(
                MarketChange(
                    monitor_key=monitor_key,
                    bookmaker=current_event.bookmaker,
                    market_key=market_key,
                    line=line,
                    change_type=change_type,
                    details=details,
                    outcome=outcome,
                    previous_odds=previous_odds,
                    current_odds=current_odds,
                )
            )
    return changes


def format_summary_text(winbet_event: NormalizedEvent, sportmarket_event: NormalizedEvent, comparison: ComparisonResult, *, ht_enabled: bool, browser_count: int, tab_count: int) -> str:
    lines = [
        "Live Comparison Summary",
        "",
        f"Winbet:       status={winbet_event.status} event_id={winbet_event.event_id or 'n/a'} match={winbet_event.match_name or 'n/a'}",
        f"Sportmarket:  status={sportmarket_event.status} event_id={sportmarket_event.event_id or 'n/a'} match={sportmarket_event.match_name or 'n/a'}",
        "",
        f"Full-time markets: {len(filter_full_time_markets(winbet_event.markets))} / {len(filter_full_time_markets(sportmarket_event.markets))}",
        f"Half-time markets: 0 / {len(filter_half_time_markets(sportmarket_event.markets))}",
        f"Corners markets:   {len(filter_corners_markets(winbet_event.markets))} / {len(filter_corners_markets(sportmarket_event.markets))}",
        f"Cross-book arbs:   {len(comparison.arbitrage_opportunities)}",
        f"Half-time tracking: {'enabled' if ht_enabled else 'ignored (missing URL)'}",
        f"Monitoring browser(s): {browser_count}",
        f"Monitoring tab(s):     {tab_count}",
        "",
        "Warnings",
        "--------",
    ]
    lines.extend(f"- {warning}" for warning in comparison.warnings or ["No warnings."])
    return "\n".join(lines)


def format_changes_text(changes: list[MarketChange], *, is_initial_snapshot: bool) -> str:
    lines = ["Live Change Feed", ""]
    if is_initial_snapshot:
        lines.append("Initial snapshot loaded.")
        lines.append("The next auto-refresh will show only added, removed, or updated markets.")
        return "\n".join(lines)
    if not changes:
        lines.append("No market changes detected on the last refresh.")
        return "\n".join(lines)
    lines.append(f"Detected changes: {len(changes)}")
    lines.append("")
    for change in changes:
        lines.append(
            f"[{change.monitor_key}] {change.bookmaker.upper()} {change.change_type.upper()} "
            f"{change.market_key} | line={change.line or 'n/a'} | {change.details}"
        )
    return "\n".join(lines)


def format_market_comparison_text(title: str, left_markets: dict[str, NormalizedMarket], right_markets: dict[str, NormalizedMarket]) -> str:
    lines = [title, "", "Only equivalent markets visible in both books are shown.", ""]
    shared_keys = sorted(set(left_markets) & set(right_markets), key=lambda key: market_sort_key(key, left_markets[key].line))
    if not shared_keys:
        lines.append("No overlapping markets found.")
        return "\n".join(lines)
    for market_key in shared_keys:
        left = left_markets[market_key]
        right = right_markets[market_key]
        lines.append(f"Market: {market_key}")
        lines.append(f"Line:   {left.line or right.line or 'n/a'}")
        lines.append("Outcome        Winbet    Sportmarket Better")
        lines.append("-------------  --------  ---------- -----------")
        for outcome in ordered_outcomes(set(left.outcomes) & set(right.outcomes)):
            left_odds = left.outcomes[outcome]
            right_odds = right.outcomes[outcome]
            better = "winbet" if left_odds > right_odds else "sportmarket" if right_odds > left_odds else "equal"
            lines.append(f"{outcome:<13} {left_odds:<8.3f} {right_odds:<10.3f} {better}")
        lines.append("")
    return "\n".join(lines).rstrip()


def format_full_time_text(winbet_event: NormalizedEvent, sportmarket_event: NormalizedEvent) -> str:
    lines = format_grouped_market_tables(
        "Full-Time",
        filter_full_time_markets(winbet_event.markets),
        filter_full_time_markets(sportmarket_event.markets),
        left_label="Winbet",
        right_label="Sportmarket",
    )
    lines.extend(["", "WINBET RAW FULL-TIME", "--------------------"])
    lines.extend(format_raw_market_lines(filter_raw_full_time_markets(winbet_event.raw_markets)))
    lines.extend(["", "SPORTMARKET RAW FULL-TIME", "-------------------------"])
    lines.extend(format_raw_market_lines(filter_raw_full_time_markets(sportmarket_event.raw_markets)))
    return "\n".join(lines).rstrip()


def format_half_time_text(event: NormalizedEvent, *, enabled: bool) -> str:
    if not enabled:
        return "Half-Time\n\nHT tracking is ignored because Sportmarket HT URL is empty."
    lines = format_single_book_grouped_tables(
        "Half-Time",
        filter_half_time_markets(event.markets),
        label="Sportmarket",
    )
    lines.extend(["", "SPORTMARKET RAW HALF-TIME", "-------------------------"])
    lines.extend(format_raw_market_lines(filter_raw_half_time_markets(event.raw_markets)))
    return "\n".join(lines).rstrip()


def format_corners_text(winbet_event: NormalizedEvent, sportmarket_event: NormalizedEvent) -> str:
    lines = format_grouped_market_tables(
        "Corners",
        filter_corners_markets(winbet_event.markets),
        filter_corners_markets(sportmarket_event.markets),
        left_label="Winbet",
        right_label="Sportmarket",
    )
    lines.extend(["", "WINBET RAW CORNERS", "------------------"])
    lines.extend(format_raw_market_lines(filter_raw_corner_markets(winbet_event.raw_markets)))
    lines.extend(["", "SPORTMARKET RAW CORNERS", "----------------------"])
    lines.extend(format_raw_market_lines(filter_raw_corner_markets(sportmarket_event.raw_markets)))
    return "\n".join(lines).rstrip()


def format_arb_text(opportunities: list[ArbitrageOpportunity]) -> str:
    lines = ["Cross-Book Arbitrage Opportunities", ""]
    if not opportunities:
        lines.append("No cross-book arbitrage opportunities found.")
        return "\n".join(lines)
    for opportunity in opportunities:
        lines.append(f"Market: {opportunity.market_key}")
        lines.append(f"Line:   {opportunity.line or 'n/a'}")
        lines.append(
            "ODDS:   "
            + " | ".join(
                f"{outcome} {odds:.3f} @ {opportunity.bookmakers.get(outcome, 'n/a')}"
                for outcome, odds in ordered_outcome_items(opportunity.outcomes)
            )
        )
        lines.append(f"Arb %:  {opportunity.arb_percentage:.4f}%")
        lines.append(f"Payout: {opportunity.payout:.4f}")
        lines.append(f"Profit: {opportunity.profit:.4f}")
        lines.append(f"Stakes: {opportunity.stakes.rounded}")
        lines.append("")
    return "\n".join(lines).rstrip()


def format_arb_row_label(opportunity: ArbitrageOpportunity, *, index: int | None = None) -> str:
    prefix = f"{index}. " if index is not None else ""
    odds = " | ".join(
        f"{outcome} {value:.3f} @ {opportunity.bookmakers.get(outcome, 'n/a')}"
        for outcome, value in ordered_outcome_items(opportunity.outcomes)
    )
    return f"{prefix}{opportunity.market_key} | line {opportunity.line or 'n/a'} | {opportunity.arb_percentage:.2f}% | {odds}"


def build_arb_betslip_request(
    opportunity: ArbitrageOpportunity,
    monitored_events: dict[str, NormalizedEvent],
    *,
    cookie_text: str | None,
) -> dict[str, Any]:
    required = required_outcomes_for_market(opportunity.market_key)
    if required is None:
        raise ValueError(f"Unsupported arb market for betslip opening: {opportunity.market_key}")

    selections: list[dict[str, Any]] = []
    for outcome in required:
        bookmaker = opportunity.bookmakers.get(outcome)
        if bookmaker is None:
            continue
        monitor_key = monitor_key_for_market(bookmaker, opportunity.market_key)
        event = monitored_events.get(monitor_key)
        if event is None:
            raise ValueError(f"Missing monitored event '{monitor_key}' for {bookmaker} {opportunity.market_key}.")
        market = event.markets.get(opportunity.market_key)
        if market is None:
            raise ValueError(f"Missing market '{opportunity.market_key}' in {monitor_key}.")
        selections.append(
            {
                "bookmaker": bookmaker,
                "url": event.source_url,
                "market_key": opportunity.market_key,
                "line": opportunity.line,
                "outcome": outcome,
                "odds": opportunity.outcomes[outcome],
                "match_name": event.match_name,
                "source_markets": list(market.source_markets),
            }
        )

    if not selections:
        raise ValueError(f"No selections available for arb {opportunity.market_key}.")

    return {
        "cookie_text": cookie_text,
        "selections": selections,
    }


def monitor_key_for_market(bookmaker: str, market_key: str) -> str:
    if bookmaker == "winbet":
        return "winbet_ft"
    if market_key.startswith("HT_"):
        return "sportmarket_ht"
    if market_key.startswith("CORNERS_"):
        return "sportmarket_corners"
    return "sportmarket_ft"


def format_all_lines_text(
    winbet_event: NormalizedEvent,
    sportmarket_event: NormalizedEvent,
    sportmarket_ht_event: NormalizedEvent,
    sportmarket_corners_event: NormalizedEvent,
) -> str:
    lines = ["All Lines", ""]
    lines.extend(
        format_grouped_market_tables(
            "FULL-TIME GROUPED LINES",
            filter_full_time_markets(winbet_event.markets),
            filter_full_time_markets(sportmarket_event.markets),
            left_label="Winbet",
            right_label="Sportmarket",
        )
    )
    lines.extend([""])
    lines.extend(
        format_grouped_market_tables(
            "CORNERS GROUPED LINES",
            filter_corners_markets(winbet_event.markets),
            filter_corners_markets(sportmarket_corners_event.markets),
            left_label="Winbet",
            right_label="Sportmarket",
        )
    )
    lines.extend([""])
    lines.extend(
        format_single_book_grouped_tables(
            "SPORTMARKET HT GROUPED LINES",
            filter_half_time_markets(sportmarket_ht_event.markets),
            label="Sportmarket",
        )
    )
    lines.extend(["", "WINBET RAW CORNERS", "------------------"])
    lines.extend(format_raw_market_lines(filter_raw_corner_markets(winbet_event.raw_markets)))
    return "\n".join(lines).rstrip()


def format_event_lines(event: NormalizedEvent) -> list[str]:
    rendered: list[str] = []
    items = sorted(event.markets.items(), key=lambda item: market_sort_key(item[0], item[1].line))
    if not items:
        return ["No markets available."]
    for market_key, market in items:
        rendered.append(f"{market_key} | line={market.line or 'n/a'}")
        for outcome, odds in ordered_outcome_items(market.outcomes):
            rendered.append(f"  {outcome:<12} {odds:.3f}")
        rendered.append("")
    if rendered and rendered[-1] == "":
        rendered.pop()
    return rendered


def format_grouped_market_tables(
    title: str,
    left_markets: dict[str, NormalizedMarket],
    right_markets: dict[str, NormalizedMarket],
    *,
    left_label: str,
    right_label: str,
) -> list[str]:
    lines = [title, "-" * len(title)]
    family_keys = sorted(
        set(group_markets_by_family(left_markets)) | set(group_markets_by_family(right_markets)),
        key=family_display_sort_key,
    )
    if not family_keys:
        lines.append("No grouped lines available.")
        return lines
    left_grouped = group_markets_by_family(left_markets)
    right_grouped = group_markets_by_family(right_markets)
    for family_key in family_keys:
        family_lines = render_two_book_family_table(
            family_key,
            left_grouped.get(family_key, {}),
            right_grouped.get(family_key, {}),
            left_label=left_label,
            right_label=right_label,
        )
        if family_lines:
            lines.extend(["", *family_lines])
    return lines


def format_single_book_grouped_tables(
    title: str,
    markets: dict[str, NormalizedMarket],
    *,
    label: str,
) -> list[str]:
    lines = [title, "-" * len(title)]
    grouped = group_markets_by_family(markets)
    family_keys = sorted(grouped, key=family_display_sort_key)
    if not family_keys:
        lines.append("No grouped lines available.")
        return lines
    for family_key in family_keys:
        family_lines = render_single_book_family_table(family_key, grouped[family_key], label=label)
        if family_lines:
            lines.extend(["", *family_lines])
    return lines


def group_markets_by_family(markets: dict[str, NormalizedMarket]) -> dict[str, dict[str, NormalizedMarket]]:
    grouped: dict[str, dict[str, NormalizedMarket]] = {}
    for market_key, market in markets.items():
        family_key = market_family_key(market_key, market.line)
        line_key = market.line or "n/a"
        grouped.setdefault(family_key, {})[line_key] = market
    return grouped


def render_two_book_family_table(
    family_key: str,
    left_family: dict[str, NormalizedMarket],
    right_family: dict[str, NormalizedMarket],
    *,
    left_label: str,
    right_label: str,
) -> list[str]:
    ordered_outcomes = family_outcome_order(
        family_key,
        set().union(*(market.outcomes.keys() for market in left_family.values()), *(market.outcomes.keys() for market in right_family.values())),
    )
    headers = ["Line"] + [f"{left_label} {outcome}" for outcome in ordered_outcomes] + [f"{right_label} {outcome}" for outcome in ordered_outcomes]
    rows: list[list[str]] = []
    for line_key in sorted(set(left_family) | set(right_family), key=sortable_line_key):
        left_market = left_family.get(line_key)
        right_market = right_family.get(line_key)
        row = [line_key]
        row.extend(format_market_row_values(left_market, ordered_outcomes))
        row.extend(format_market_row_values(right_market, ordered_outcomes))
        rows.append(row)
    return render_text_table(display_family_name(family_key), headers, rows)


def render_single_book_family_table(
    family_key: str,
    family_markets: dict[str, NormalizedMarket],
    *,
    label: str,
) -> list[str]:
    ordered_outcomes = family_outcome_order(
        family_key,
        set().union(*(market.outcomes.keys() for market in family_markets.values())),
    )
    headers = ["Line"] + [f"{label} {outcome}" for outcome in ordered_outcomes]
    rows: list[list[str]] = []
    for line_key in sorted(family_markets, key=sortable_line_key):
        rows.append([line_key, *format_market_row_values(family_markets.get(line_key), ordered_outcomes)])
    return render_text_table(display_family_name(family_key), headers, rows)


def format_market_row_values(market: NormalizedMarket | None, ordered_outcomes: tuple[str, ...]) -> list[str]:
    if market is None:
        return ["-" for _ in ordered_outcomes]
    return [f"{market.outcomes[outcome]:.3f}" if outcome in market.outcomes else "-" for outcome in ordered_outcomes]


def render_text_table(title: str, headers: list[str], rows: list[list[str]]) -> list[str]:
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))
    def render_row(row: list[str]) -> str:
        return " | ".join(cell.ljust(widths[index]) for index, cell in enumerate(row))
    separator = "-+-".join("-" * width for width in widths)
    rendered = [title, render_row(headers), separator]
    rendered.extend(render_row(row) for row in rows)
    return rendered


def market_family_key(market_key: str, line: str | None) -> str:
    if line and market_key.endswith(f"_{line}"):
        return market_key[: -(len(line) + 1)]
    return market_key


def family_outcome_order(family_key: str, available_outcomes: set[str]) -> tuple[str, ...]:
    stripped = family_key
    for prefix in ("HT_", "SH_"):
        if stripped.startswith(prefix):
            stripped = stripped.removeprefix(prefix)
            break
    if stripped == "1X2" or stripped == "CORNERS_1X2":
        preferred = ("HOME", "DRAW", "AWAY")
    elif stripped == "DC":
        preferred = ("HOME_DRAW", "HOME_AWAY", "AWAY_DRAW")
    elif stripped in {"BTTS", "HOME_TO_SCORE", "AWAY_TO_SCORE"}:
        preferred = ("YES", "NO")
    elif stripped == "OE":
        preferred = ("ODD", "EVEN")
    elif "AH" in stripped:
        preferred = ("HOME", "AWAY")
    else:
        preferred = ("OVER", "UNDER")
    tail = tuple(sorted(outcome for outcome in available_outcomes if outcome not in preferred))
    return tuple(outcome for outcome in preferred if outcome in available_outcomes) + tail


def outcome_sort_key(outcome: str) -> tuple[int, str]:
    order = {
        "HOME": 0,
        "DRAW": 1,
        "AWAY": 2,
        "OVER": 3,
        "UNDER": 4,
        "YES": 5,
        "NO": 6,
        "HOME_DRAW": 7,
        "HOME_AWAY": 8,
        "AWAY_DRAW": 9,
        "ODD": 10,
        "EVEN": 11,
    }
    return order.get(outcome, 999), outcome


def ordered_outcomes(outcomes: set[str]) -> tuple[str, ...]:
    return tuple(sorted(outcomes, key=outcome_sort_key))


def ordered_outcome_items(outcomes: dict[str, float]) -> list[tuple[str, float]]:
    return [(outcome, outcomes[outcome]) for outcome in ordered_outcomes(set(outcomes))]


def display_family_name(family_key: str) -> str:
    return family_key.replace("_", " ")


def family_display_sort_key(family_key: str) -> tuple[int, str]:
    family_order = {
        "1X2": 0,
        "BTTS": 1,
        "DC": 2,
        "HOME_TO_SCORE": 3,
        "AWAY_TO_SCORE": 4,
        "AH": 5,
        "OU": 6,
        "TEAM_HOME_OU": 7,
        "TEAM_AWAY_OU": 8,
        "HT_1X2": 9,
        "HT_AH": 10,
        "HT_OU": 11,
        "CORNERS_1X2": 12,
        "CORNERS_AH": 13,
        "CORNERS_OU": 14,
        "CORNERS_TEAM_HOME_OU": 15,
        "CORNERS_TEAM_AWAY_OU": 16,
    }
    return family_order.get(family_key, 999), family_key


def sortable_line_key(line_key: str) -> tuple[int, Decimal, str]:
    if line_key == "n/a":
        return 0, Decimal("0"), line_key
    try:
        return 1, Decimal(line_key), line_key
    except InvalidOperation:
        return 2, Decimal("0"), line_key


def filter_raw_corner_markets(raw_markets: list[RawMarket]) -> list[RawMarket]:
    return [market for market in raw_markets if is_raw_corner_market(market.name)]


def filter_raw_half_time_markets(raw_markets: list[RawMarket]) -> list[RawMarket]:
    return [market for market in raw_markets if is_raw_half_time_market(market.name)]


def filter_raw_full_time_markets(raw_markets: list[RawMarket]) -> list[RawMarket]:
    return [
        market
        for market in raw_markets
        if not is_raw_corner_market(market.name) and not is_raw_half_time_market(market.name)
    ]


def is_raw_corner_market(market_name: str) -> bool:
    text = market_name.lower()
    return "corner" in text or "корнер" in text


def is_raw_half_time_market(market_name: str) -> bool:
    text = market_name.lower()
    markers = (
        "half-time",
        "1st half",
        "first half",
        "1-во полувреме",
        "първо полувреме",
        "1-во",
    )
    return any(marker in text for marker in markers)


def format_raw_market_lines(raw_markets: list[RawMarket]) -> list[str]:
    if not raw_markets:
        return ["No raw markets available."]
    rendered: list[str] = []
    for market in raw_markets:
        rendered.append(f"{market.name} | line={market.line or 'n/a'}")
        for outcome, odds in ordered_outcome_items(market.outcomes):
            rendered.append(f"  {outcome:<20} {odds:.3f}")
        rendered.append("")
    if rendered and rendered[-1] == "":
        rendered.pop()
    return rendered


def resolve_market_line(previous_market: NormalizedMarket | None, current_market: NormalizedMarket | None) -> str | None:
    if current_market is not None and current_market.line is not None:
        return current_market.line
    if previous_market is not None:
        return previous_market.line
    return None


def render_market_outcomes(market: NormalizedMarket) -> str:
    return ", ".join(f"{outcome}={odds:.3f}" for outcome, odds in ordered_outcome_items(market.outcomes))


def market_sort_key(market_key: str, line: str | None) -> tuple[int, Decimal, str]:
    family_order = {
        "1X2": 0,
        "BTTS": 1,
        "DC": 2,
        "HOME_TO_SCORE": 3,
        "AWAY_TO_SCORE": 4,
        "AH": 5,
        "OU": 6,
        "TEAM_HOME_OU": 7,
        "TEAM_AWAY_OU": 8,
        "HT_1X2": 9,
        "HT_AH": 10,
        "HT_OU": 11,
        "CORNERS_1X2": 12,
        "CORNERS_AH": 13,
        "CORNERS_OU": 14,
        "CORNERS_TEAM_HOME_OU": 15,
        "CORNERS_TEAM_AWAY_OU": 16,
    }
    family_name = market_key
    if market_key.startswith("TEAM_HOME_OU_"):
        family_name = "TEAM_HOME_OU"
    elif market_key.startswith("TEAM_AWAY_OU_"):
        family_name = "TEAM_AWAY_OU"
    elif market_key.startswith("HT_AH_"):
        family_name = "HT_AH"
    elif market_key.startswith("HT_OU_"):
        family_name = "HT_OU"
    elif market_key.startswith("CORNERS_AH_"):
        family_name = "CORNERS_AH"
    elif market_key.startswith("CORNERS_OU_"):
        family_name = "CORNERS_OU"
    elif market_key.startswith("CORNERS_TEAM_HOME_OU_"):
        family_name = "CORNERS_TEAM_HOME_OU"
    elif market_key.startswith("CORNERS_TEAM_AWAY_OU_"):
        family_name = "CORNERS_TEAM_AWAY_OU"
    elif market_key.startswith("AH_"):
        family_name = "AH"
    elif market_key.startswith("OU_"):
        family_name = "OU"
    return family_order.get(family_name, 99), line_sort_value(line), market_key


def line_sort_value(line: str | None) -> Decimal:
    if line is None:
        return Decimal("-999")
    try:
        return Decimal(line)
    except InvalidOperation:
        return Decimal("999")


def arb_signature(opportunity: ArbitrageOpportunity) -> tuple[str, str | None, tuple[tuple[str, str], ...]]:
    return opportunity.market_key, opportunity.line, tuple(sorted(opportunity.bookmakers.items()))
