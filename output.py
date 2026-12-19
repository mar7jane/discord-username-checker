"""Result files (available/errors/checked) and the Discord webhook."""

import re
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import requests

import config
from checker import CheckResult, Status


class ResultFiles:
    """Append-only result files, flushed after every line so nothing is lost on a crash."""

    def __init__(
        self,
        available_path: Path = config.AVAILABLE_FILE,
        errors_path: Path = config.ERRORS_FILE,
        checked_path: Path = config.CHECKED_FILE,
    ):
        self._available = open(available_path, "a", encoding="utf-8")
        self._errors = open(errors_path, "a", encoding="utf-8")
        self._checked = open(checked_path, "a", encoding="utf-8")

    @staticmethod
    def _write_line(file, line: str) -> None:
        file.write(line + "\n")
        file.flush()

    def record(self, result: CheckResult) -> None:
        if result.status is Status.ERROR:
            # Not added to checked.txt, so it is retried next time.
            self._write_line(self._errors, f"{result.username}\t{result.detail}")
            return

        # available.txt first: a crash in between means a re-check, not a lost name.
        if result.status is Status.AVAILABLE:
            self._write_line(self._available, result.username)
        self._write_line(self._checked, f"{result.username}\t{result.status.value}")

    def close(self) -> None:
        for file in (self._available, self._errors, self._checked):
            file.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()


def load_checked(path: Path = config.CHECKED_FILE) -> dict[str, str]:
    path = Path(path)
    if not path.is_file():
        return {}

    checked: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, _, status = line.partition("\t")
        name = name.strip()
        if name:
            checked[name] = status.strip() or "unknown"
    return checked


WEBHOOK_URL_RE = re.compile(
    r"^https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[\w-]+/?$"
)

EMBED_DESCRIPTION_LIMIT = 4000  # Discord's limit is 4096


def is_valid_webhook_url(url: str) -> bool:
    return bool(WEBHOOK_URL_RE.match(url.strip()))


def format_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours} ч {minutes:02d} мин"
    if minutes:
        return f"{minutes} мин {secs:02d} с"
    return f"{secs} с"


def chunk_names(names: list[str], limit: int = EMBED_DESCRIPTION_LIMIT) -> list[list[str]]:
    """Split names so each chunk fits into one embed description."""
    chunks: list[list[str]] = []
    current: list[str] = []
    length = 0
    for name in names:
        line_length = len(name) + 3   # two backticks + newline
        if current and length + line_length > limit:
            chunks.append(current)
            current, length = [], 0
        current.append(name)
        length += line_length
    if current:
        chunks.append(current)
    return chunks


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class WebhookNotifier:
    """
    Batches found names and posts them every WEBHOOK_BATCH_INTERVAL seconds.

    Does nothing when no URL is set. Failures never stop the check: unsent
    names stay in the queue for the next batch.
    """

    def __init__(
        self,
        url: str | None = config.WEBHOOK_URL,
        session: requests.Session | None = None,
        on_error: Callable[[str], None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.url = url
        self.session = session if session is not None else requests.Session()
        self.on_error = on_error
        self.sleep = sleep
        self.clock = clock

        self.pending: list[str] = []
        self.sent_count = 0
        self._last_flush = clock()

    @property
    def enabled(self) -> bool:
        return self.url is not None

    def _report(self, message: str) -> None:
        if self.on_error is not None:
            self.on_error(message)

    def _post(self, payload: dict) -> bool:
        payload = {
            "username": config.WEBHOOK_USERNAME,
            "allowed_mentions": {"parse": []},
            **payload,
        }

        for attempt in range(1, config.WEBHOOK_MAX_RETRIES + 1):
            if not self.enabled:
                return False
            try:
                response = self.session.post(self.url, json=payload,
                                             timeout=config.WEBHOOK_TIMEOUT)
            except requests.RequestException as error:
                self._report(f"webhook: сетевая ошибка {type(error).__name__}")
                self.sleep(2.0 * attempt)
                continue

            if 200 <= response.status_code < 300:
                return True

            if response.status_code == 429:
                wait = self._retry_after(response)
                if wait > config.WEBHOOK_MAX_WAIT:
                    self._report(f"webhook: лимит, просят ждать {wait:.0f} с — отправлю позже")
                    return False
                self._report(f"webhook: 429, жду {wait:.1f} с")
                self.sleep(wait)
                continue

            if response.status_code in (401, 403, 404):
                # Deleted webhook or wrong URL: retrying is pointless.
                self._report(f"webhook: HTTP {response.status_code} — вебхук удалён "
                             f"или URL неверный. Отправка отключена.")
                self.url = None
                return False

            self._report(f"webhook: HTTP {response.status_code}: {response.text[:100]}")
            self.sleep(2.0 * attempt)

        return False

    @staticmethod
    def _retry_after(response: requests.Response) -> float:
        try:
            value = response.json().get("retry_after")
            if isinstance(value, (int, float)):
                return float(value)
        except (ValueError, AttributeError):
            pass
        try:
            return float(response.headers.get("Retry-After", 1.0))
        except ValueError:
            return 1.0

    def add(self, name: str) -> None:
        if self.enabled:
            self.pending.append(name)

    def maybe_flush(self) -> None:
        if self.clock() - self._last_flush >= config.WEBHOOK_BATCH_INTERVAL:
            self.flush()

    def flush(self) -> bool:
        """Send everything queued now. Returns True if the queue is empty afterwards."""
        self._last_flush = self.clock()
        if not self.enabled or not self.pending:
            return not self.pending

        chunks = chunk_names(self.pending)
        sent = 0
        for index, names in enumerate(chunks, start=1):
            title = "Найдены свободные ники"
            if len(chunks) > 1:
                title += f" ({index}/{len(chunks)})"
            embed = {
                "title": title,
                "description": "\n".join(f"`{name}`" for name in names),
                "color": config.WEBHOOK_COLOR_FOUND,
                "footer": {"text": f"В этой пачке: {len(names)}"},
                "timestamp": _now_iso(),
            }
            if not self._post({"embeds": [embed]}):
                break
            sent += len(names)

        self.sent_count += sent
        self.pending = self.pending[sent:]
        return not self.pending

    def send_summary(
        self,
        checked: int,
        available: int,
        errors: int,
        elapsed_seconds: float,
        source: str = "",
        interrupted: bool = False,
    ) -> bool:
        if not self.enabled:
            return False
        self.flush()

        embed = {
            "title": "Проверка прервана" if interrupted else "Проверка завершена",
            "color": config.WEBHOOK_COLOR_SUMMARY,
            "fields": [
                {"name": "Проверено", "value": str(checked), "inline": True},
                {"name": "Свободно", "value": str(available), "inline": True},
                {"name": "Ошибки", "value": str(errors), "inline": True},
                {"name": "Время", "value": format_duration(elapsed_seconds), "inline": True},
            ],
            "timestamp": _now_iso(),
        }
        if source:
            embed["description"] = f"Источник: `{source}`"
        return self._post({"embeds": [embed]})


# Manual webhook test: python output.py
if __name__ == "__main__":
    if not config.WEBHOOK_URL:
        print("DISCORD_WEBHOOK_URL в .env не задан.")
    elif not is_valid_webhook_url(config.WEBHOOK_URL):
        print("DISCORD_WEBHOOK_URL не похож на URL вебхука Discord.")
    else:
        notifier = WebhookNotifier(on_error=print)
        for test_name in ("test", "demo", "abcd"):
            notifier.add(test_name)
        ok = notifier.flush() and notifier.send_summary(
            checked=3, available=3, errors=0, elapsed_seconds=4, source="тестовое сообщение"
        )
        print("Отправлено успешно." if ok else "Не удалось отправить.")
