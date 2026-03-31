from __future__ import annotations

from models import CollectionResult, PassiveResponse, PassiveWebSocketFrame
from utils import make_excerpt, safe_json_loads

try:
    from playwright.sync_api import Page
except ImportError:  # pragma: no cover
    Page = object  # type: ignore[assignment]


class PassiveNetworkListenerCollector:
    """Collect only responses triggered by the page itself."""

    def collect(
        self,
        *,
        page: Page,
        url: str,
        browser_manager,
        mode: str,
        max_response_characters: int,
        passive_observation_ms: int = 0,
        navigate: bool = True,
        interaction_hook=None,
    ) -> CollectionResult:
        responses: list[PassiveResponse] = []
        websocket_frames: list[PassiveWebSocketFrame] = []

        def on_response(response: object) -> None:
            request = getattr(response, "request", None)
            resource_type = getattr(request, "resource_type", "")
            headers = getattr(response, "headers", {})
            content_type = headers.get("content-type", "") if isinstance(headers, dict) else ""
            if resource_type not in {"xhr", "fetch"} and "json" not in content_type.lower():
                return
            text_payload: str | None = None
            json_payload = None
            try:
                text_payload = response.text()
            except Exception:
                text_payload = None
            if text_payload:
                if "json" in content_type.lower() or text_payload.lstrip().startswith(("{", "[")):
                    json_payload = safe_json_loads(text_payload)
                text_excerpt = text_payload[:max_response_characters]
            else:
                text_excerpt = None
            responses.append(
                PassiveResponse(
                    url=response.url,
                    status=response.status,
                    resource_type=resource_type,
                    content_type=content_type,
                    json_payload=json_payload,
                    text_excerpt=make_excerpt(text_excerpt or "", limit=900) if text_excerpt else None,
                )
            )

        def on_websocket(websocket: object) -> None:
            ws_url = getattr(websocket, "url", "")
            if not ws_url:
                return

            def capture(direction: str, payload: object) -> None:
                text_payload: str | None
                if isinstance(payload, bytes):
                    text_payload = payload.decode("utf-8", errors="replace")
                elif isinstance(payload, str):
                    text_payload = payload
                else:
                    text_payload = str(payload) if payload is not None else None
                if not text_payload:
                    return
                excerpt = text_payload[:max_response_characters]
                websocket_frames.append(
                    PassiveWebSocketFrame(
                        url=ws_url,
                        direction=direction,
                        json_payload=safe_json_loads(text_payload) if text_payload.lstrip().startswith(("{", "[")) else None,
                        text_excerpt=make_excerpt(excerpt, limit=900),
                    )
                )

            try:
                websocket.on("framereceived", lambda payload: capture("in", payload))
                websocket.on("framesent", lambda payload: capture("out", payload))
            except Exception:
                return

        page.on("response", on_response)
        page.on("websocket", on_websocket)
        if navigate:
            browser_manager.goto(page, url)
        if interaction_hook is not None:
            try:
                interaction_hook(page)
            except Exception:
                pass
        if passive_observation_ms > 0:
            page.wait_for_timeout(passive_observation_ms)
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
            responses=responses,
            websocket_frames=websocket_frames,
            dom_blocks=[],
            warnings=[],
        )
