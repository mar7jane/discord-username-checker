"""Check a single username against Discord, with retries and adaptive delay."""

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum

import requests

import config


class Status(Enum):
    AVAILABLE = "available"
    TAKEN = "taken"
    INVALID = "invalid"
    RATE_LIMITED = "rate_limited"  # only ever seen in Reply, never in CheckResult
    ERROR = "error"


@dataclass
class Reply:
    """Discord's answer to a single request."""
    status: Status
    detail: str = ""
    retry_after: float = 0.0


@dataclass
class CheckResult:
    """Final result for a username after all retries."""
    username: str
    status: Status
    detail: str = ""
    attempts: int = 1


def _short(text: str, limit: int = 120) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "…"


def _get_header(headers: Mapping[str, str], name: str) -> str | None:
    for key, value in headers.items():
        if key.lower() == name.lower():
            return value
    return None


def _retry_after(data: object, headers: Mapping[str, str]) -> float:
    if isinstance(data, dict):
        value = data.get("retry_after")
        if isinstance(value, (int, float)) and value >= 0:
            return float(value)
    header = _get_header(headers, "Retry-After")
    if header is not None:
        try:
            return max(0.0, float(header))
        except ValueError:
            pass
    return config.DEFAULT_RETRY_AFTER


def _invalid_reason(data: dict) -> str:
    try:
        return data["errors"]["username"]["_errors"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return str(data.get("message", "invalid username"))


def parse_response(status_code: int, headers: Mapping[str, str], text: str) -> Reply:
    try:
        data = json.loads(text)
    except ValueError:
        data = None

    if status_code == 200:
        if isinstance(data, dict) and isinstance(data.get("taken"), bool):
            return Reply(Status.TAKEN if data["taken"] else Status.AVAILABLE)
        return Reply(Status.ERROR, f"200 but unexpected response: {_short(text)}")

    if status_code == 429:
        return Reply(Status.RATE_LIMITED, "429 Too Many Requests",
                     retry_after=_retry_after(data, headers))

    if status_code == 400 and isinstance(data, dict):
        # A captcha is also a 400; treat it as a retryable error, not an invalid name.
        if "captcha_key" in data:
            return Reply(Status.ERROR, "Discord asked for a captcha")
        return Reply(Status.INVALID, _invalid_reason(data))

    return Reply(Status.ERROR, f"HTTP {status_code}: {_short(text)}")


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers["User-Agent"] = config.USER_AGENT
    return session


def query_discord(session: requests.Session, username: str) -> Reply:
    """The only place that knows about the endpoint. Swap this if Discord changes it."""
    try:
        response = session.post(
            config.CHECK_URL,
            json={"username": username},
            timeout=config.REQUEST_TIMEOUT,
        )
    except requests.RequestException as error:
        return Reply(Status.ERROR, f"network error: {type(error).__name__}")
    return parse_response(response.status_code, response.headers, response.text)


class Checker:
    """
    Checks usernames one at a time.

    The delay shrinks by SPEEDUP_FACTOR every SPEEDUP_EVERY successful replies
    and grows by SLOWDOWN_FACTOR on every 429. sleep, clock and query are
    injectable so tests can run instantly without network access.
    """

    def __init__(
        self,
        session: requests.Session | None = None,
        on_retry: Callable[[str, str], None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        query: Callable[[requests.Session, str], Reply] = query_discord,
    ):
        self.session = session if session is not None else make_session()
        self.on_retry = on_retry
        self.sleep = sleep
        self.clock = clock
        self.query = query

        self.delay = config.START_DELAY
        self.rate_limit_count = 0
        # Set during long waits so the UI can show a countdown.
        self.waiting_until: float | None = None
        self.waiting_reason = ""
        self._success_streak = 0
        self._last_request_at: float | None = None

    def _speed_up_if_earned(self) -> None:
        self._success_streak += 1
        if self._success_streak % config.SPEEDUP_EVERY == 0:
            self.delay = max(config.MIN_DELAY, self.delay * config.SPEEDUP_FACTOR)

    def _slow_down(self) -> None:
        self.delay = min(config.MAX_DELAY, self.delay * config.SLOWDOWN_FACTOR)
        self._success_streak = 0

    def _wait_turn(self) -> None:
        """Wait until `delay` seconds have passed since the previous response."""
        if self._last_request_at is None:
            return
        remaining = self.delay - (self.clock() - self._last_request_at)
        if remaining > 0:
            self.sleep(remaining)

    def _notify(self, username: str, message: str) -> None:
        if self.on_retry is not None:
            self.on_retry(username, message)

    def _long_sleep(self, seconds: float, reason: str) -> None:
        self.waiting_until = self.clock() + seconds
        self.waiting_reason = reason
        try:
            self.sleep(seconds)
        finally:
            self.waiting_until = None
            self.waiting_reason = ""

    def check(self, username: str) -> CheckResult:
        attempts = 0
        errors = 0

        while True:
            self._wait_turn()
            reply = self.query(self.session, username)
            self._last_request_at = self.clock()
            attempts += 1

            if reply.status is Status.RATE_LIMITED:
                # 429 does not count as an attempt: wait and retry the same name.
                self.rate_limit_count += 1
                self._slow_down()
                wait_text = f"{reply.retry_after:.1f} s"
                if reply.retry_after >= 60:
                    wait_text += f" (≈{reply.retry_after / 60:.0f} min)"
                self._notify(username, f"429: waiting {wait_text}, "
                                       f"new delay {self.delay:.2f} s")
                self._long_sleep(reply.retry_after, "Discord rate limit (429)")
                continue

            if reply.status is Status.ERROR:
                errors += 1
                self._success_streak = 0
                if errors >= config.MAX_ATTEMPTS:
                    return CheckResult(username, Status.ERROR, reply.detail, attempts)
                backoff = config.ERROR_BACKOFF * errors
                self._notify(username, f"{reply.detail} — attempt {errors}/"
                                       f"{config.MAX_ATTEMPTS}, waiting {backoff:.0f} s")
                self._long_sleep(backoff, f"pause after error ({errors}/{config.MAX_ATTEMPTS})")
                continue

            self._speed_up_if_earned()
            return CheckResult(username, reply.status, reply.detail, attempts)

    def close(self) -> None:
        self.session.close()
