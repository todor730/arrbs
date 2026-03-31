from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, TypeVar
from urllib.parse import unquote

from models import BrowserCookie

T = TypeVar("T")

LOGGER = logging.getLogger(__name__)
NUMERIC_RE = re.compile(r"[-+]?\d+(?:[.,]\d+)?")
MATCH_SPLIT_RE = re.compile(r"\s+(?:vs|v\.?|versus|-)\s+", re.IGNORECASE)


def setup_logging(level: str = "INFO") -> None:
    """Configure root logging once."""

    if logging.getLogger().handlers:
        logging.getLogger().setLevel(level.upper())
        return
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )


def retry_browser_action(
    action: Callable[[], T],
    *,
    attempts: int,
    delay_seconds: float,
    operation_name: str,
    retry_on: tuple[type[BaseException], ...],
) -> T:
    """Retry browser actions only."""

    last_error: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            return action()
        except retry_on as exc:
            last_error = exc
            if attempt >= attempts:
                break
            LOGGER.warning("%s failed on attempt %s/%s: %s", operation_name, attempt, attempts, exc)
            time.sleep(delay_seconds)
    assert last_error is not None
    raise last_error


def parse_bool_cli(value: str) -> bool:
    """Parse CLI booleans."""

    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "y", "on"}:
        return True
    if normalized in {"0", "false", "no", "n", "off"}:
        return False
    raise ValueError(f"Unsupported boolean value: {value}")


def safe_json_loads(payload: str) -> Any | None:
    """Safely parse JSON."""

    try:
        return json.loads(payload)
    except (TypeError, ValueError):
        return None


def walk_json(value: Any) -> Iterator[Any]:
    """Traverse nested JSON-compatible structures."""

    yield value
    if isinstance(value, Mapping):
        for nested in value.values():
            yield from walk_json(nested)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for nested in value:
            yield from walk_json(nested)


def first_non_empty(mapping: Mapping[str, Any], keys: Iterable[str]) -> Any | None:
    """Return the first non-empty value from candidate keys."""

    for key in keys:
        if key in mapping and mapping[key] not in (None, "", [], {}):
            return mapping[key]
    return None


def slugify_text(value: str) -> str:
    """Normalize text for fuzzy matching."""

    lowered = value.lower().replace("_", " ")
    lowered = re.sub(r"[^\w\s.+:/-]", " ", lowered)
    lowered = re.sub(r"\s+", " ", lowered)
    return lowered.strip()


def coerce_string(value: Any) -> str | None:
    """Convert primitive values to strings."""

    if value is None:
        return None
    if isinstance(value, (str, int, float)):
        text = str(value).strip()
        return text or None
    return None


def coerce_decimal_odds(value: Any) -> float | None:
    """Convert decimal odds-like values."""

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        numeric = float(value)
        return numeric if numeric > 1.0 else None
    if isinstance(value, str):
        cleaned = value.strip().replace(",", ".")
        if not cleaned:
            return None
        try:
            numeric = float(cleaned)
        except ValueError:
            return None
        return numeric if numeric > 1.0 else None
    return None


def extract_numeric_tokens(text: str) -> list[str]:
    """Extract numeric tokens from text."""

    return [token.replace(",", ".") for token in NUMERIC_RE.findall(text)]


def canonical_line_value(value: Any, *, signed: bool = False) -> str | None:
    """Canonicalize line values like 2.5 or -0.75."""

    if value is None:
        return None
    text = str(value).strip().replace(",", ".")
    if not text:
        return None
    try:
        decimal = Decimal(text)
    except InvalidOperation:
        tokens = extract_numeric_tokens(text)
        if not tokens:
            return None
        try:
            decimal = Decimal(tokens[0])
        except InvalidOperation:
            return None

    rendered = format(decimal.normalize(), "f")
    if "." not in rendered:
        rendered = f"{rendered}.0"
    if signed and not rendered.startswith(("+", "-")):
        rendered = f"+{rendered}"
    return rendered


def invert_signed_line(line: str | None) -> str | None:
    """Invert handicap sign."""

    if line is None:
        return None
    try:
        decimal = Decimal(line)
    except InvalidOperation:
        return None
    return canonical_line_value(str(-decimal), signed=decimal != 0)


def split_match_name(match_name: str | None) -> tuple[str | None, str | None]:
    """Split match names into home/away when possible."""

    if not match_name:
        return None, None
    parts = MATCH_SPLIT_RE.split(match_name, maxsplit=1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return None, None


def round_money(value: float) -> float:
    """Round money-like values."""

    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def make_excerpt(value: str, *, limit: int = 500) -> str:
    """Return compact limited text excerpts."""

    compact = re.sub(r"\s+", " ", value).strip()
    if len(compact) <= limit:
        return compact
    return f"{compact[:limit]}..."


def parse_netscape_cookie_text(payload: str) -> list[BrowserCookie]:
    """Parse Netscape cookie file content into browser cookie models."""

    cookies: list[BrowserCookie] = []
    for line in payload.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split("\t")
        if len(parts) != 7:
            continue
        domain, _include_subdomains, path, secure_flag, expires_raw, name, value = parts
        expires = None
        if expires_raw and expires_raw != "0":
            try:
                expires = int(expires_raw)
            except ValueError:
                expires = None
        cookies.append(
            BrowserCookie(
                name=name,
                value=unquote(value),
                domain=domain,
                path=path or "/",
                expires=expires,
                secure=secure_flag.upper() == "TRUE",
            )
        )
    return cookies
