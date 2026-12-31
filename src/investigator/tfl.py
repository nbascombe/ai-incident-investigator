"""The only module that holds the TfL key or calls TfL.

TfL documents the key as a URL parameter, so every URL is treated as secret.
Nothing here returns, logs or raises a URL, a request or an httpx exception.
"""

import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import quote, quote_plus

import httpx

BASE_URL = "https://api.tfl.gov.uk"
TIMEOUT_S = 8.0

TUBE_LINES = (
    "bakerloo",
    "central",
    "circle",
    "district",
    "hammersmith-city",
    "jubilee",
    "metropolitan",
    "northern",
    "piccadilly",
    "victoria",
    "waterloo-city",
)
LINE_STATUS = "line-status"
TARGETS = (*TUBE_LINES, LINE_STATUS)


def silence_http_loggers() -> None:
    """Stop httpx logging full URLs, whatever level the rest of the app uses."""
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.CRITICAL + 1)


@dataclass(frozen=True)
class FetchResult:
    """What one request produced. It never carries a URL."""

    target: str
    requested_at: datetime
    fetched_at: datetime | None
    duration_ms: int
    status_code: int | None = None
    body: bytes | None = field(default=None, repr=False)
    cache_age_s: int | None = None
    retry_after_s: int | None = None
    error_type: str | None = None

    @property
    def key_rejected(self) -> bool:
        return self.status_code in (401, 403)


class TflClient:
    def __init__(self, key: str, transport: httpx.BaseTransport | None = None) -> None:
        if not key:
            raise ValueError("The TfL key is empty.")
        silence_http_loggers()
        self._key = key
        self._key_forms = {form.encode() for form in (key, quote(key, safe=""), quote_plus(key))}
        # Redirects stay off so the key is never sent to another address.
        self._http = httpx.Client(
            base_url=BASE_URL, timeout=TIMEOUT_S, follow_redirects=False, transport=transport
        )

    def __repr__(self) -> str:
        return "TflClient(key hidden)"

    def close(self) -> None:
        self._http.close()

    def contains_key(self, data: bytes) -> bool:
        return any(form in data for form in self._key_forms)

    def fetch(self, target: str) -> FetchResult:
        """Make one request. Failures come back as an error_type, not an exception."""
        path = "/Line/Mode/tube/Status" if target == LINE_STATUS else f"/Line/{target}/Arrivals"
        requested_at = datetime.now(UTC)
        started = time.monotonic()
        response = None
        error_type = None
        try:
            response = self._http.get(path, params={"app_key": self._key})
        except httpx.TimeoutException:
            error_type = "timeout"
        except httpx.HTTPError:
            error_type = "network_error"
        except Exception:  # noqa: BLE001 - any message could include the URL, so none is passed on
            error_type = "unexpected_error"
        duration_ms = round((time.monotonic() - started) * 1000)

        if response is None:
            return FetchResult(target, requested_at, None, duration_ms, error_type=error_type)

        body: bytes | None = response.content
        if self.contains_key(response.content):
            body, error_type = None, "key_in_body"
        elif response.status_code in (401, 403):
            error_type = "key_rejected"
        elif response.status_code != 200:
            error_type = "http_error"
        return FetchResult(
            target=target,
            requested_at=requested_at,
            fetched_at=datetime.now(UTC),
            duration_ms=duration_ms,
            status_code=response.status_code,
            body=body,
            cache_age_s=_whole_number(response.headers.get("age")),
            retry_after_s=_retry_after(response.headers.get("retry-after")),
            error_type=error_type,
        )


def _whole_number(value: str | None) -> int | None:
    return int(value) if value and value.isascii() and value.isdigit() else None


def _retry_after(value: str | None) -> int | None:
    """Retry-After is either a number of seconds or a date."""
    if not value:
        return None
    seconds = _whole_number(value)
    if seconds is not None:
        return seconds
    try:
        when = parsedate_to_datetime(value)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0, round((when - datetime.now(UTC)).total_seconds()))
