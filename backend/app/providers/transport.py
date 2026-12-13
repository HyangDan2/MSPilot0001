"""HTTP transport abstraction for provider adapters (WO-MSP-0002 §3.3).

Adapters talk to an :class:`HttpTransport`, never to the network
directly. Production uses :class:`HttpxTransport`; tests use
:class:`MockTransport` with spec-shaped fixtures, so the real adapter
request construction, pagination, parsing, rate limiting, retry, and
error normalization are all exercised without credentials or network.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from .contract import (
    ProviderError,
    ProviderNetworkError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)


@dataclass
class HttpRequest:
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)
    json_body: dict[str, Any] | None = None
    timeout: float = 20.0

    @property
    def path(self) -> str:
        from urllib.parse import urlparse

        return urlparse(self.url).path


@dataclass
class HttpResponse:
    status_code: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def header(self, name: str) -> str | None:
        for key, value in self.headers.items():
            if key.lower() == name.lower():
                return value
        return None


class TransportTimeout(Exception):
    pass


class TransportNetworkError(Exception):
    pass


class HttpTransport(Protocol):
    def send(self, request: HttpRequest) -> HttpResponse: ...


class HttpxTransport:
    """Real transport. Only used when credentials are configured and the
    Final API Configuration Gate has passed; never in tests."""

    def __init__(self) -> None:
        import httpx

        self._client = httpx.Client(follow_redirects=False)

    def send(self, request: HttpRequest) -> HttpResponse:
        import httpx

        try:
            resp = self._client.request(
                request.method,
                request.url,
                headers=request.headers,
                params=request.params,
                json=request.json_body,
                timeout=request.timeout,
            )
        except httpx.TimeoutException as exc:
            raise TransportTimeout(str(exc)) from exc
        except httpx.HTTPError as exc:
            raise TransportNetworkError(str(exc)) from exc
        return HttpResponse(resp.status_code, dict(resp.headers), resp.content)


Handler = Callable[[HttpRequest], HttpResponse]


class MockTransport:
    """Deterministic in-memory transport for contract tests.

    Routes are matched in registration order by (method, path suffix) or
    by predicate. A route may be a queue of responses/exceptions to
    model failure-then-success sequences (429, timeout, pagination
    failure). Every request is recorded for assertions. Unmatched
    requests raise AssertionError so tests cannot silently pass on
    unexpected calls.
    """

    def __init__(self) -> None:
        self._routes: list[tuple[Callable[[HttpRequest], bool], list]] = []
        self.requests: list[HttpRequest] = []

    def add(
        self,
        method: str,
        path_suffix: str,
        *responses: HttpResponse | Exception | Handler,
    ) -> MockTransport:
        def match(req: HttpRequest, m=method, p=path_suffix) -> bool:
            return req.method.upper() == m.upper() and req.path.endswith(p)

        self._routes.append((match, list(responses)))
        return self

    def add_handler(
        self, predicate: Callable[[HttpRequest], bool], handler: Handler
    ) -> MockTransport:
        self._routes.append((predicate, [handler]))
        return self

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        for match, queue in self._routes:
            if match(request):
                if not queue:
                    raise AssertionError(
                        f"MockTransport route exhausted for {request.method} {request.path}"
                    )
                item = queue.pop(0) if len(queue) > 1 else queue[0]
                if isinstance(item, Exception):
                    raise item
                if callable(item):
                    return item(request)
                return item
        raise AssertionError(f"MockTransport: no route for {request.method} {request.url}")


def json_response(payload: Any, status: int = 200, headers: dict | None = None) -> HttpResponse:
    return HttpResponse(
        status,
        {"Content-Type": "application/json", **(headers or {})},
        json.dumps(payload, ensure_ascii=False).encode("utf-8"),
    )


class RateLimiter:
    """Token-bucket limiter with injectable clock/sleep for tests."""

    def __init__(
        self,
        requests_per_second: float,
        burst: int = 1,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.rate = max(requests_per_second, 0.001)
        self.capacity = max(burst, 1)
        self._tokens = float(self.capacity)
        self._clock = clock
        self._sleep = sleep
        self._last = clock()
        self._lock = threading.Lock()
        self.waits: list[float] = []

    def acquire(self) -> float:
        """Block until a token is available; return seconds waited."""
        with self._lock:
            now = self._clock()
            self._tokens = min(self.capacity, self._tokens + (now - self._last) * self.rate)
            self._last = now
            if self._tokens >= 1.0:
                self._tokens -= 1.0
                return 0.0
            wait = (1.0 - self._tokens) / self.rate
            self._tokens = 0.0
            self._last = now + wait
        self.waits.append(wait)
        self._sleep(wait)
        return wait


@dataclass
class RetryPolicy:
    max_attempts: int = 4
    base_delay: float = 0.5
    max_delay: float = 30.0
    # Deterministic jitter: fraction of delay derived from attempt index,
    # so tests are reproducible without seeding RNG state.
    jitter_fraction: float = 0.1

    def delay_for(self, attempt: int, retry_after: float | None = None) -> float:
        if retry_after is not None:
            return min(retry_after, self.max_delay)
        delay = min(self.base_delay * (2**attempt), self.max_delay)
        return delay * (1.0 + self.jitter_fraction * ((attempt % 3) - 1))


class ProviderHttpClient:
    """Rate-limited, retrying request executor shared by all adapters.

    Adapters supply a ``classify`` callback mapping an HttpResponse to
    either a parsed payload or a ProviderError, because each provider
    signals errors differently (HTTP status vs body status field).
    """

    def __init__(
        self,
        provider: str,
        transport: HttpTransport,
        rate_limiter: RateLimiter | None = None,
        retry_policy: RetryPolicy | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.provider = provider
        self.transport = transport
        self.rate_limiter = rate_limiter
        self.retry = retry_policy or RetryPolicy()
        self._sleep = sleep
        self.attempts = 0
        self.retries = 0

    def execute(
        self,
        request: HttpRequest,
        classify: Callable[[HttpResponse], Any],
    ) -> Any:
        """Send with rate limiting + retry on retryable normalized errors."""
        last_error: Exception | None = None
        for attempt in range(self.retry.max_attempts):
            if self.rate_limiter is not None:
                self.rate_limiter.acquire()
            self.attempts += 1
            try:
                response = self.transport.send(request)
            except TransportTimeout as exc:
                last_error = ProviderTimeoutError(self.provider, f"request timed out: {exc}")
            except TransportNetworkError as exc:
                last_error = ProviderNetworkError(self.provider, f"network error: {exc}")
            else:
                try:
                    return classify(response)
                except ProviderError as exc:
                    last_error = exc
            retryable = getattr(last_error, "retryable", False)
            if not retryable or attempt == self.retry.max_attempts - 1:
                raise last_error  # type: ignore[misc]
            self.retries += 1
            retry_after = (
                last_error.retry_after if isinstance(last_error, ProviderRateLimitError) else None
            )
            self._sleep(self.retry.delay_for(attempt, retry_after))
        raise last_error  # type: ignore[misc]
