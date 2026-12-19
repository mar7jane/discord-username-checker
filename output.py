"""
output.py — куда сохраняются результаты.

    ResultFiles      — available.txt, errors.txt, checked.txt
    load_checked()   — читает checked.txt, чтобы не проверять ники повторно
    WebhookNotifier  — отправка найденных ников и итога в Discord-канал

Проверка тут нигде не происходит — этот модуль только получает готовые
CheckResult от checker.py и записывает/отправляет их.
"""

import re
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import requests

import config
from checker import CheckResult, Status


# =============================================================================
# Файлы результатов
# =============================================================================

class ResultFiles:
    """
    Держит три файла открытыми в режиме дописывания ("a" — append) и пишет
    в них по строке на каждый результат.

    После каждой строки вызываем flush(): Python копит запись в памяти
    (буфер) и сбрасывает на диск "когда-нибудь потом". Если программа
    упадёт до этого — найденный ник пропадёт. flush() отдаёт строку
    операционной системе сразу, и даже аварийное завершение программы
    её уже не потеряет.

    Используется через with — тогда файлы закроются сами, даже при ошибке:
        with ResultFiles() as files:
            files.record(result)
    """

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
        """Записывает результат проверки одного ника в нужные файлы."""
        if result.status is Status.ERROR:
            # Ошибку НЕ пишем в checked.txt: в следующий раз ник надо
            # попробовать снова, а не пропускать навсегда.
            self._write_line(self._errors, f"{result.username}\t{result.detail}")
            return

        # Порядок важен: сначала available.txt, потом checked.txt.
        # Если программа упадёт ровно между двумя записями, худшее, что
        # случится, — ник проверится ещё раз. При обратном порядке ник
        # считался бы проверенным, но в available.txt его бы не было.
        if result.status is Status.AVAILABLE:
            self._write_line(self._available, result.username)
        self._write_line(self._checked, f"{result.username}\t{result.status.value}")

    def close(self) -> None:
        for file in (self._available, self._errors, self._checked):
            file.close()

    # Эти два метода позволяют писать "with ResultFiles() as files:"
    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()


def load_checked(path: Path = config.CHECKED_FILE) -> dict[str, str]:
    """
    Читает checked.txt -> {ник: результат}. Нет файла — пустой словарь.
    Битые строки (например, оборванные при сбое) пропускаются.
    """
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


# =============================================================================
# Webhook
# =============================================================================

# Как выглядит правильный URL вебхука Discord:
#   https://discord.com/api/webhooks/123456789/abcDEF-token_123
WEBHOOK_URL_RE = re.compile(
    r"^https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[\w-]+/?$"
)

# Лимит Discord на текст (description) одного embed — 4096 символов.
# Берём с запасом.
EMBED_DESCRIPTION_LIMIT = 4000


def is_valid_webhook_url(url: str) -> bool:
    return bool(WEBHOOK_URL_RE.match(url.strip()))


def format_duration(seconds: float) -> str:
    """125 -> '2 мин 05 с', 3725 -> '1 ч 02 мин', 7 -> '7 с'."""
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours} ч {minutes:02d} мин"
    if minutes:
        return f"{minutes} мин {secs:02d} с"
    return f"{secs} с"


def chunk_names(names: list[str], limit: int = EMBED_DESCRIPTION_LIMIT) -> list[list[str]]:
    """
    Делит список ников на части так, чтобы каждая часть, записанная
    в столбик как `ник`, влезла в описание одного embed.
    """
    chunks: list[list[str]] = []
    current: list[str] = []
    length = 0
    for name in names:
        line_length = len(name) + 3   # две обратные кавычки + перевод строки
        if current and length + line_length > limit:
            chunks.append(current)
            current, length = [], 0
        current.append(name)
        length += line_length
    if current:
        chunks.append(current)
    return chunks


def _now_iso() -> str:
    """Текущее время в формате, который Discord понимает в поле timestamp."""
    return datetime.now(timezone.utc).isoformat()


class WebhookNotifier:
    """
    Копит найденные ники и раз в WEBHOOK_BATCH_INTERVAL секунд отправляет их
    одним сообщением (embed). Так в канале не будет спама "по нику на сообщение",
    и мы не упрёмся в лимит вебхука (около 5 сообщений за 2 секунды).

    Если URL не задан — все методы просто ничего не делают, поэтому main.py
    может вызывать их, не проверяя, включён ли вебхук.

    Ошибки вебхука никогда не останавливают проверку: ники всё равно уже
    сохранены в available.txt. Неотправленные ники остаются в очереди
    и уйдут со следующей пачкой.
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
        self.on_error = on_error  # куда сообщать о проблемах (интерфейс покажет)
        self.sleep = sleep
        self.clock = clock

        self.pending: list[str] = []   # найдено, но ещё не отправлено
        self.sent_count = 0            # сколько ников уже ушло в канал
        self._last_flush = clock()

    @property
    def enabled(self) -> bool:
        return self.url is not None

    def _report(self, message: str) -> None:
        if self.on_error is not None:
            self.on_error(message)

    # -- отправка одного сообщения --

    def _post(self, payload: dict) -> bool:
        """Отправляет сообщение с учётом 429. True — получилось."""
        payload = {
            "username": config.WEBHOOK_USERNAME,
            # Запрещаем любые упоминания (@everyone и т.п.) — на всякий случай.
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
                # Вебхук удалён или URL неверный — повторять бесполезно.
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

    # -- найденные ники --

    def add(self, name: str) -> None:
        """Ставит найденный ник в очередь на отправку."""
        if self.enabled:
            self.pending.append(name)

    def maybe_flush(self) -> None:
        """Отправляет очередь, если с прошлой отправки прошло 5 секунд.
        main.py вызывает это после каждой проверки."""
        if self.clock() - self._last_flush >= config.WEBHOOK_BATCH_INTERVAL:
            self.flush()

    def flush(self) -> bool:
        """Отправляет всё из очереди прямо сейчас. True — очередь пуста."""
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
                break  # остальное попробуем со следующей пачкой
            sent += len(names)

        self.sent_count += sent
        self.pending = self.pending[sent:]
        return not self.pending

    # -- итог --

    def send_summary(
        self,
        checked: int,
        available: int,
        errors: int,
        elapsed_seconds: float,
        source: str = "",
        interrupted: bool = False,
    ) -> bool:
        """Сначала досылает очередь, затем отправляет итоговый embed."""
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


# Ручная проверка вебхука: python output.py
# Отправит тестовую пачку и итог в канал из .env.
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
