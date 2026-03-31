from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from config import BrowserConfig
from models import BrowserCookie
from utils import parse_netscape_cookie_text, retry_browser_action

try:
    from playwright.sync_api import Browser, BrowserContext, Page, Playwright, TimeoutError, sync_playwright
except ImportError:  # pragma: no cover
    Browser = BrowserContext = Page = Playwright = object  # type: ignore[assignment]
    TimeoutError = RuntimeError  # type: ignore[assignment]
    sync_playwright = None  # type: ignore[assignment]


@dataclass(slots=True)
class BrowserSession:
    """Own Playwright browser objects."""

    playwright: Playwright | None
    browser: Browser | None
    context: BrowserContext
    page: Page
    attached: bool = False
    page_reused: bool = False

    def close(self) -> None:
        if self.attached:
            return
        try:
            self.context.close()
        finally:
            try:
                if self.browser is not None:
                    self.browser.close()
            finally:
                if self.playwright is not None:
                    self.playwright.stop()


class BrowserManager:
    """Reusable Playwright browser lifecycle manager."""

    def __init__(self, config: BrowserConfig) -> None:
        self.config = config

    def open(self, target_url: str | None = None) -> BrowserSession:
        if sync_playwright is None:
            raise RuntimeError("Playwright is not installed. Run `pip install -r requirements.txt` and `playwright install`.")

        playwright = sync_playwright().start()
        if self.config.cdp_url:
            browser = playwright.chromium.connect_over_cdp(self.config.cdp_url)
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page, reused = self._pick_page(context, target_url)
            return BrowserSession(playwright=None, browser=browser, context=context, page=page, attached=True, page_reused=reused)

        launch_kwargs = self._build_launch_kwargs()
        if self.config.user_data_dir:
            context = playwright.chromium.launch_persistent_context(self.config.user_data_dir, **launch_kwargs)
            if self.config.extra_http_headers:
                context.set_extra_http_headers(self.config.extra_http_headers)
            self._apply_cookie_text(context)
            page, reused = self._pick_page(context, target_url)
            return BrowserSession(playwright=playwright, browser=None, context=context, page=page, page_reused=reused)

        browser = playwright.chromium.launch(**launch_kwargs)
        context_kwargs: dict[str, Any] = {}
        if self.config.storage_state_path:
            context_kwargs["storage_state"] = self.config.storage_state_path
        context = browser.new_context(**context_kwargs)
        if self.config.extra_http_headers:
            context.set_extra_http_headers(self.config.extra_http_headers)
        self._apply_cookie_text(context)
        page = context.new_page()
        return BrowserSession(playwright=playwright, browser=browser, context=context, page=page)

    def get_or_create_page(self, session: BrowserSession, target_url: str, *, exclude_page_ids: set[int] | None = None) -> Page:
        if session.attached:
            page, _reused = self._pick_page(session.context, target_url, exclude_page_ids=exclude_page_ids)
            return page
        return session.context.new_page()

    def goto(self, page: Page, url: str) -> None:
        page.set_default_timeout(self.config.action_timeout_ms)
        page.set_default_navigation_timeout(self.config.navigation_timeout_ms)
        if self._urls_match(page.url, url):
            self._dismiss_cookie_banners(page)
            page.wait_for_timeout(self.config.post_navigation_wait_ms)
            return
        retry_browser_action(
            lambda: page.goto(url, wait_until="domcontentloaded", timeout=self.config.navigation_timeout_ms),
            attempts=self.config.action_retries,
            delay_seconds=1.0,
            operation_name=f"page.goto({url})",
            retry_on=(TimeoutError,),
        )
        try:
            page.wait_for_load_state("networkidle", timeout=2_500)
        except TimeoutError:
            pass
        self._dismiss_cookie_banners(page)
        page.wait_for_timeout(self.config.post_navigation_wait_ms)

    def _apply_cookie_text(self, context: BrowserContext) -> None:
        cookie_text = self.config.cookies_netscape
        if not cookie_text:
            return
        cookies = [self._cookie_to_playwright(cookie) for cookie in parse_netscape_cookie_text(cookie_text)]
        if cookies:
            context.add_cookies(cookies)

    def _cookie_to_playwright(self, cookie: BrowserCookie) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": cookie.name,
            "value": cookie.value,
            "domain": cookie.domain,
            "path": cookie.path,
            "secure": cookie.secure,
            "httpOnly": cookie.http_only,
            "sameSite": cookie.same_site,
        }
        if cookie.expires is not None:
            payload["expires"] = cookie.expires
        return payload

    def _dismiss_cookie_banners(self, page: Page) -> None:
        labels = (
            "Разреши всички",
            "Allow all",
            "Accept all",
            "Приемам",
            "I agree",
            "Consent",
            "Позволи избора",
        )
        for label in labels:
            try:
                button = page.get_by_role("button", name=label)
                if button.count() > 0:
                    button.first.click(timeout=1_500)
                    page.wait_for_timeout(300)
                    return
            except Exception:
                continue

    def _build_launch_kwargs(self) -> dict[str, Any]:
        launch_kwargs: dict[str, Any] = {
            "headless": self.config.headless,
            "slow_mo": self.config.slow_mo_ms,
        }
        if self.config.executable_path:
            launch_kwargs["executable_path"] = self.config.executable_path
        if self.config.profile_directory:
            launch_kwargs["args"] = [f"--profile-directory={self.config.profile_directory}"]
        return launch_kwargs

    def _pick_page(
        self,
        context: BrowserContext,
        target_url: str | None,
        *,
        exclude_page_ids: set[int] | None = None,
    ) -> tuple[Page, bool]:
        pages = list(context.pages)
        if target_url:
            for page in pages:
                if exclude_page_ids and id(page) in exclude_page_ids:
                    continue
                if self._urls_match(page.url, target_url):
                    return page, True
        if pages:
            for page in pages:
                if exclude_page_ids and id(page) in exclude_page_ids:
                    continue
                return page, False
        return context.new_page(), False

    @staticmethod
    def _urls_match(current_url: str, target_url: str) -> bool:
        if not current_url or not target_url:
            return False
        if current_url == target_url:
            return True
        current = urlsplit(current_url)
        target = urlsplit(target_url)
        if current.scheme != target.scheme or current.netloc != target.netloc:
            return False
        current_path = current.path.rstrip("/")
        target_path = target.path.rstrip("/")
        if current_path != target_path:
            return False
        if current.query == target.query:
            return True
        return not current.query or not target.query
