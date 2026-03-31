from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from betslip import open_betslips_from_payload
from browser import BrowserManager
from compare import build_comparison_result
from config import BrowserConfig, ExtractorConfig
from dashboard import launch_dashboard
from delta_monitor import format_delta_tick, watch_event_deltas
from extractors.sportmarket import SportmarketExtractor
from extractors.winbet import WinbetExtractor
from source_discovery import discover_live_sources
from utils import parse_bool_cli, setup_logging


EXTRACTOR_REGISTRY = {
    "winbet": WinbetExtractor,
    "sportmarket": SportmarketExtractor,
}


def resolve_extractor(bookmaker: str, config: ExtractorConfig):
    extractor_cls = EXTRACTOR_REGISTRY.get(bookmaker.lower())
    if extractor_cls is None:
        raise ValueError(f"Unsupported bookmaker '{bookmaker}'.")
    return extractor_cls(config)


def build_browser_config_from_args(args, prefix: str = "") -> BrowserConfig:
    suffix = f"_{prefix}" if prefix else ""
    cookies_file = getattr(args, f"cookies_file{suffix}", None)
    cookies_netscape = None
    if cookies_file:
        cookies_netscape = Path(cookies_file).read_text(encoding="utf-8")
    return BrowserConfig(
        headless=getattr(args, f"headless{suffix}"),
        cdp_url=getattr(args, f"cdp_url{suffix}"),
        user_data_dir=getattr(args, f"user_data_dir{suffix}"),
        profile_directory=getattr(args, f"profile_directory{suffix}"),
        executable_path=getattr(args, f"executable_path{suffix}"),
        storage_state_path=getattr(args, f"storage_state_path{suffix}"),
        slow_mo_ms=getattr(args, f"slow_mo_ms{suffix}"),
        cookies_netscape=cookies_netscape,
    )


def add_browser_args(parser: argparse.ArgumentParser, prefix: str = "") -> None:
    suffix = f"-{prefix}" if prefix else ""
    dest_suffix = f"_{prefix}" if prefix else ""
    parser.add_argument(f"--cdp-url{suffix}", dest=f"cdp_url{dest_suffix}")
    parser.add_argument(f"--user-data-dir{suffix}", dest=f"user_data_dir{dest_suffix}")
    parser.add_argument(f"--profile-directory{suffix}", dest=f"profile_directory{dest_suffix}")
    parser.add_argument(f"--executable-path{suffix}", dest=f"executable_path{dest_suffix}")
    parser.add_argument(f"--storage-state-path{suffix}", dest=f"storage_state_path{dest_suffix}")
    parser.add_argument(f"--cookies-file{suffix}", dest=f"cookies_file{dest_suffix}")
    parser.add_argument(f"--slow-mo-ms{suffix}", dest=f"slow_mo_ms{dest_suffix}", type=int, default=0)
    parser.add_argument(f"--headless{suffix}", dest=f"headless{dest_suffix}", type=parse_bool_cli, default=False)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Browser-only arbitrage scanner")
    subparsers = parser.add_subparsers(dest="command", required=True)

    extract_parser = subparsers.add_parser("extract")
    extract_parser.add_argument("--book", required=True)
    extract_parser.add_argument("--mode", required=True)
    extract_parser.add_argument("--url", required=True)
    extract_parser.add_argument("--bankroll", type=float, default=100.0)
    extract_parser.add_argument("--log-level", default="INFO")
    add_browser_args(extract_parser)

    discover_parser = subparsers.add_parser("discover-source")
    discover_parser.add_argument("--url", required=True)
    discover_parser.add_argument("--watch-seconds", type=float, default=15.0)
    discover_parser.add_argument("--event-id")
    discover_parser.add_argument("--max-candidates", type=int, default=5)
    discover_parser.add_argument("--log-level", default="INFO")
    add_browser_args(discover_parser)

    compare_parser = subparsers.add_parser("compare")
    compare_parser.add_argument("--bankroll", type=float, default=100.0)
    compare_parser.add_argument("--log-level", default="INFO")
    compare_parser.add_argument("--book-a", required=True)
    compare_parser.add_argument("--mode-a", required=True)
    compare_parser.add_argument("--url-a", required=True)
    compare_parser.add_argument("--book-b", required=True)
    compare_parser.add_argument("--mode-b", required=True)
    compare_parser.add_argument("--url-b", required=True)
    add_browser_args(compare_parser, prefix="a")
    add_browser_args(compare_parser, prefix="b")

    watch_parser = subparsers.add_parser("watch-delta")
    watch_parser.add_argument("--book", required=True)
    watch_parser.add_argument("--mode", default="passive_network")
    watch_parser.add_argument("--url", required=True)
    watch_parser.add_argument("--interval-seconds", type=float, default=3.0)
    watch_parser.add_argument("--iterations", type=int, default=5)
    watch_parser.add_argument("--log-level", default="INFO")
    add_browser_args(watch_parser)

    dashboard_parser = subparsers.add_parser("dashboard")
    dashboard_parser.add_argument("--winbet-url", required=True)
    dashboard_parser.add_argument("--winbet-ht-url")
    dashboard_parser.add_argument("--sportmarket-url", required=True)
    dashboard_parser.add_argument("--sportmarket-ht-url")
    dashboard_parser.add_argument("--sportmarket-corners-url")
    dashboard_parser.add_argument("--bankroll", type=float, default=100.0)
    dashboard_parser.add_argument("--refresh-seconds", type=float, default=15.0)
    dashboard_parser.add_argument("--change-feed-path")
    dashboard_parser.add_argument("--log-level", default="INFO")
    add_browser_args(dashboard_parser, prefix="a")
    add_browser_args(dashboard_parser, prefix="b")

    open_betslips_parser = subparsers.add_parser("open-arb-betslips")
    open_betslips_parser.add_argument("--payload", required=True)
    open_betslips_parser.add_argument("--hold-seconds", type=float, default=1800.0)
    open_betslips_parser.add_argument("--log-level", default="INFO")
    add_browser_args(open_betslips_parser, prefix="a")
    add_browser_args(open_betslips_parser, prefix="b")
    return parser


def run_extract(args: argparse.Namespace) -> int:
    setup_logging(args.log_level)
    config = ExtractorConfig(bookmaker=args.book, mode=args.mode, bankroll=args.bankroll, browser=build_browser_config_from_args(args), log_level=args.log_level)
    print_json(resolve_extractor(args.book, config).run(args.url).to_dict())
    return 0


def run_discover_source(args: argparse.Namespace) -> int:
    setup_logging(args.log_level)
    browser_manager = BrowserManager(build_browser_config_from_args(args))
    result = discover_live_sources(
        browser_manager=browser_manager,
        url=args.url,
        watch_seconds=args.watch_seconds,
        event_id=args.event_id,
        max_candidates=args.max_candidates,
    )
    print_json(result.to_dict())
    return 0


def run_compare(args: argparse.Namespace) -> int:
    setup_logging(args.log_level)
    left_config = ExtractorConfig(bookmaker=args.book_a, mode=args.mode_a, bankroll=args.bankroll, browser=build_browser_config_from_args(args, "a"), log_level=args.log_level)
    right_config = ExtractorConfig(bookmaker=args.book_b, mode=args.mode_b, bankroll=args.bankroll, browser=build_browser_config_from_args(args, "b"), log_level=args.log_level)
    left = resolve_extractor(args.book_a, left_config).run(args.url_a)
    right = resolve_extractor(args.book_b, right_config).run(args.url_b)
    print_json(build_comparison_result([left, right], bankroll=args.bankroll).to_dict())
    return 0


def run_watch_delta(args: argparse.Namespace) -> int:
    setup_logging(args.log_level)
    config = ExtractorConfig(bookmaker=args.book, mode=args.mode, browser=build_browser_config_from_args(args), log_level=args.log_level)
    extractor = resolve_extractor(args.book, config)
    ticks = watch_event_deltas(
        extractor=extractor,
        url=args.url,
        interval_seconds=args.interval_seconds,
        iterations=args.iterations,
    )
    for tick in ticks:
        print(format_delta_tick(tick))
        print("")
    return 0


def run_dashboard(args: argparse.Namespace) -> int:
    setup_logging(args.log_level)
    winbet_config = ExtractorConfig(bookmaker="winbet", mode="passive_network", bankroll=args.bankroll, browser=build_browser_config_from_args(args, "a"), log_level=args.log_level)
    sportmarket_config = ExtractorConfig(bookmaker="sportmarket", mode="passive_network", bankroll=args.bankroll, browser=build_browser_config_from_args(args, "b"), log_level=args.log_level)
    launch_dashboard(
        winbet_config=winbet_config,
        sportmarket_config=sportmarket_config,
        winbet_url=args.winbet_url,
        winbet_ht_url=args.winbet_ht_url,
        sportmarket_url=args.sportmarket_url,
        sportmarket_ht_url=args.sportmarket_ht_url,
        sportmarket_corners_url=args.sportmarket_corners_url,
        refresh_seconds=args.refresh_seconds,
        change_feed_path=args.change_feed_path,
    )
    return 0


def run_open_arb_betslips(args: argparse.Namespace) -> int:
    setup_logging(args.log_level)
    payload_path = Path(args.payload)
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    try:
        payload_path.unlink(missing_ok=True)
    except OSError:
        pass
    winbet_browser = build_browser_config_from_args(args, "a")
    sportmarket_browser = build_browser_config_from_args(args, "b")
    open_betslips_from_payload(
        payload,
        winbet_browser=winbet_browser,
        sportmarket_browser=sportmarket_browser,
        hold_seconds=args.hold_seconds,
    )
    return 0


def print_json(payload: object) -> None:
    rendered = json.dumps(payload, indent=2, ensure_ascii=False)
    try:
        print(rendered)
    except UnicodeEncodeError:
        sys.stdout.buffer.write(rendered.encode("utf-8", errors="replace"))
        sys.stdout.buffer.write(b"\n")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv or sys.argv[1:])
    if args.command == "extract":
        return run_extract(args)
    if args.command == "discover-source":
        return run_discover_source(args)
    if args.command == "compare":
        return run_compare(args)
    if args.command == "watch-delta":
        return run_watch_delta(args)
    if args.command == "open-arb-betslips":
        return run_open_arb_betslips(args)
    return run_dashboard(args)


if __name__ == "__main__":
    raise SystemExit(main())
