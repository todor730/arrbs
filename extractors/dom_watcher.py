from __future__ import annotations

from models import CollectionResult, DomMarketBlock
from utils import make_excerpt

try:
    from playwright.sync_api import Page, TimeoutError
except ImportError:  # pragma: no cover
    Page = object  # type: ignore[assignment]
    TimeoutError = RuntimeError  # type: ignore[assignment]


MARKET_ANCHORS = [
    r"\b1\s*x\s*2\b",
    r"\b1x2\b",
    r"\bmatch result\b",
    r"\bкраен резултат\b",
    r"\bbtts\b",
    r"\bboth teams to score\b",
    r"\bдвата отбора да отбележат\b",
    r"\basian handicap\b",
    r"\bазиатски хендикап\b",
    r"\bover\/under\b",
    r"\bбро[йя] голове\b",
    r"\bcorners\b",
    r"\bкорнери\b",
    r"\bdouble chance\b",
    r"\bдвоен шанс\b",
]


class DomWatcherCollector:
    """Collect visible market blocks from rendered DOM."""

    def collect(
        self,
        *,
        page: Page,
        url: str,
        browser_manager,
        mode: str,
        dom_watch_timeout_ms: int,
        mutation_watch_ms: int,
        market_scan_limit: int,
        navigate: bool = True,
    ) -> CollectionResult:
        warnings: list[str] = []
        if navigate:
            browser_manager.goto(page, url)
        try:
            page.locator("body").wait_for(timeout=dom_watch_timeout_ms)
        except TimeoutError:
            warnings.append("DOM watcher timed out while waiting for page body.")
        page.wait_for_timeout(mutation_watch_ms)

        results = page.evaluate(
            """
            ({ patterns, limit }) => {
              const regexes = patterns.map((pattern) => new RegExp(pattern, "i"));
              const isVisible = (element) => {
                const style = window.getComputedStyle(element);
                return style && style.visibility !== "hidden" && style.display !== "none";
              };
              const nodes = Array.from(document.querySelectorAll("body *"));
              const matches = [];
              for (const node of nodes) {
                if (!(node instanceof HTMLElement) || !isVisible(node)) {
                  continue;
                }
                const ownText = (node.innerText || "").trim();
                if (!ownText || ownText.length > 200) {
                  continue;
                }
                if (!regexes.some((regex) => regex.test(ownText))) {
                  continue;
                }
                let container = node;
                for (let step = 0; step < 4; step += 1) {
                  if (!container.parentElement) {
                    break;
                  }
                  if ((container.innerText || "").length >= 40) {
                    break;
                  }
                  container = container.parentElement;
                }
                const containerText = (container.innerText || "").trim();
                const html = (container.innerHTML || "").trim();
                const lower = containerText.toLowerCase();
                matches.push({
                  anchor_text: ownText,
                  container_text: containerText,
                  html_excerpt: html.slice(0, 1200),
                  has_placeholder: lower.includes("--") || lower.includes("login") || lower.includes("demo"),
                });
                if (matches.length >= limit) {
                  break;
                }
              }
              return matches;
            }
            """,
            {"patterns": MARKET_ANCHORS, "limit": market_scan_limit},
        )
        blocks = [
            DomMarketBlock(
                anchor_text=item["anchor_text"],
                container_text=item["container_text"],
                html_excerpt=item["html_excerpt"],
                has_placeholder=item["has_placeholder"],
            )
            for item in results
        ]
        visible_text = ""
        try:
            visible_text = page.locator("body").inner_text(timeout=3_000)
        except Exception:
            pass
        return CollectionResult(
            mode=mode,
            page_title=page.title(),
            page_url=page.url,
            visible_text_excerpt=make_excerpt(visible_text, limit=2_500),
            responses=[],
            dom_blocks=blocks,
            warnings=warnings,
        )
