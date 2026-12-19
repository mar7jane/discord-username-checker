"""
checker.py — проверка доступности одного ника в Discord.

Код разделён на три уровня, от простого к сложному:

    1. parse_response()  — "чистая" функция: получает код ответа, заголовки
                           и текст и решает, что они значат. Сеть не трогает,
                           поэтому её легко тестировать на поддельных ответах.
    2. query_discord()   — ОДИН HTTP-запрос к Discord + parse_response().
                           Это единственное место, которое знает про эндпоинт.
                           Если Discord его поменяет — переписываем только
                           эти две функции.
    3. Checker           — "менеджер": соблюдает паузу между запросами,
                           ждёт при 429, повторяет при ошибках и подстраивает
                           скорость (адаптивная пауза).

Запросы строго последовательные: Checker никогда не шлёт следующий запрос,
пока не получил ответ на предыдущий.
"""

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum

import requests

import config


class Status(Enum):
    AVAILABLE = "available"        # ник свободен
    TAKEN = "taken"                # ник занят
    INVALID = "invalid"            # Discord не разрешает такой ник
    RATE_LIMITED = "rate_limited"  # 429 — слишком часто (бывает только у Reply)
    ERROR = "error"                # не удалось проверить


@dataclass
class Reply:
    """Что ответил Discord на ОДНУ попытку."""
    status: Status
    detail: str = ""          # пояснение: причина недопустимости или текст ошибки
    retry_after: float = 0.0  # только для 429: сколько секунд ждать


@dataclass
class CheckResult:
    """Итог проверки ника после всех повторов. Это получает main.py."""
    username: str
    status: Status            # AVAILABLE, TAKEN, INVALID или ERROR
    detail: str = ""
    attempts: int = 1         # сколько запросов понадобилось (включая 429)


# --- 1. Разбор ответа ---------------------------------------------------------

def _short(text: str, limit: int = 120) -> str:
    """Обрезает длинный текст (например, HTML-страницу) для сообщения об ошибке."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "…"


def _get_header(headers: Mapping[str, str], name: str) -> str | None:
    """Достаёт заголовок без учёта регистра букв (Retry-After == retry-after)."""
    for key, value in headers.items():
        if key.lower() == name.lower():
            return value
    return None


def _retry_after(data: object, headers: Mapping[str, str]) -> float:
    """
    Сколько ждать после 429. Discord пишет это в JSON (retry_after, точное
    дробное число) и/или в заголовке Retry-After. Берём что найдём.
    """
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
    """
    Достаёт человеческую причину из ответа 400. Реальный пример:
    {"errors": {"username": {"_errors": [{"message": "Username cannot contain \"discord\""}]}}}
    """
    try:
        return data["errors"]["username"]["_errors"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return str(data.get("message", "недопустимый ник"))


def parse_response(status_code: int, headers: Mapping[str, str], text: str) -> Reply:
    """Переводит "сырой" HTTP-ответ Discord в понятный Reply."""
    try:
        data = json.loads(text)
    except ValueError:
        data = None  # не JSON — например, HTML-страница ошибки Cloudflare

    if status_code == 200:
        if isinstance(data, dict) and isinstance(data.get("taken"), bool):
            return Reply(Status.TAKEN if data["taken"] else Status.AVAILABLE)
        return Reply(Status.ERROR, f"200, но неожиданный ответ: {_short(text)}")

    if status_code == 429:
        return Reply(Status.RATE_LIMITED, "429 Too Many Requests",
                     retry_after=_retry_after(data, headers))

    if status_code == 400 and isinstance(data, dict):
        # Капча — это НЕ "ник недопустим", а "Discord нас притормозил".
        # Если перепутать, хороший ник навсегда попадёт в недопустимые.
        if "captcha_key" in data:
            return Reply(Status.ERROR, "Discord запросил капчу")
        return Reply(Status.INVALID, _invalid_reason(data))

    return Reply(Status.ERROR, f"HTTP {status_code}: {_short(text)}")


# --- 2. Один запрос -----------------------------------------------------------

def make_session() -> requests.Session:
    """
    Session переиспользует одно соединение с discord.com между запросами
    (keep-alive) — так каждый запрос быстрее, чем "открыть-закрыть" заново.
    """
    session = requests.Session()
    session.headers["User-Agent"] = config.USER_AGENT
    return session


def query_discord(session: requests.Session, username: str) -> Reply:
    """Один запрос к Discord. Сетевые сбои превращаются в Reply(ERROR)."""
    try:
        response = session.post(
            config.CHECK_URL,
            json={"username": username},
            timeout=config.REQUEST_TIMEOUT,
        )
    except requests.RequestException as error:
        # Нет интернета, таймаут, обрыв соединения и т.п.
        return Reply(Status.ERROR, f"сетевая ошибка: {type(error).__name__}")
    return parse_response(response.status_code, response.headers, response.text)


# --- 3. Повторы, 429 и адаптивная пауза ---------------------------------------

class Checker:
    """
    Проверяет ники по одному, соблюдая паузу между запросами.

    Адаптивная пауза (self.delay):
      - старт с config.START_DELAY;
      - каждые SPEEDUP_EVERY успешных ответов подряд — пауза * 0.9
        (но не меньше MIN_DELAY);
      - при 429 — ждём, сколько сказал Discord, и пауза * 1.5.

    sleep, clock и query можно подменить — так тесты проверяют логику
    мгновенно и без настоящих запросов в Discord.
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
        # on_retry(ник, сообщение) — вызывается при 429 и ошибках, чтобы
        # интерфейс мог показать "⚠ 429, жду 3.0 с" в ленте.
        self.on_retry = on_retry
        self.sleep = sleep
        self.clock = clock
        self.query = query

        self.delay = config.START_DELAY
        self.rate_limit_count = 0       # сколько всего было 429 (для статистики)
        # Если сейчас идёт долгое ожидание (429 или пауза после ошибки) —
        # когда оно закончится (по self.clock) и почему. Интерфейс по этим
        # полям показывает обратный отсчёт.
        self.waiting_until: float | None = None
        self.waiting_reason = ""
        self._success_streak = 0        # успешных ответов подряд
        self._last_request_at: float | None = None

    # -- скорость --

    def _speed_up_if_earned(self) -> None:
        self._success_streak += 1
        if self._success_streak % config.SPEEDUP_EVERY == 0:
            self.delay = max(config.MIN_DELAY, self.delay * config.SPEEDUP_FACTOR)

    def _slow_down(self) -> None:
        self.delay = min(config.MAX_DELAY, self.delay * config.SLOWDOWN_FACTOR)
        self._success_streak = 0

    def _wait_turn(self) -> None:
        """
        Ждём, пока с прошлого запроса пройдёт self.delay секунд.
        Считаем от момента прошлого ответа: если программа сама потратила
        время (например, на запись в файл), лишний раз ждать не будем.
        """
        if self._last_request_at is None:
            return  # самый первый запрос — ждать нечего
        remaining = self.delay - (self.clock() - self._last_request_at)
        if remaining > 0:
            self.sleep(remaining)

    def _notify(self, username: str, message: str) -> None:
        if self.on_retry is not None:
            self.on_retry(username, message)

    def _long_sleep(self, seconds: float, reason: str) -> None:
        """Ждёт и при этом сообщает интерфейсу, сколько ещё осталось."""
        self.waiting_until = self.clock() + seconds
        self.waiting_reason = reason
        try:
            self.sleep(seconds)
        finally:
            # finally — чтобы отсчёт исчез, даже если ожидание прервали Ctrl+C
            self.waiting_until = None
            self.waiting_reason = ""

    # -- главное --

    def check(self, username: str) -> CheckResult:
        """Проверяет ник, при необходимости повторяя запрос. Всегда возвращает результат."""
        attempts = 0
        errors = 0

        while True:
            self._wait_turn()
            reply = self.query(self.session, username)
            self._last_request_at = self.clock()
            attempts += 1

            if reply.status is Status.RATE_LIMITED:
                # 429 не считается "ошибкой ника": ждём и повторяем ТОТ ЖЕ ник
                # столько раз, сколько потребуется.
                self.rate_limit_count += 1
                self._slow_down()
                wait_text = f"{reply.retry_after:.1f} с"
                if reply.retry_after >= 60:
                    wait_text += f" (≈{reply.retry_after / 60:.0f} мин)"
                self._notify(username, f"429: жду {wait_text}, "
                                       f"новая пауза {self.delay:.2f} с")
                self._long_sleep(reply.retry_after, "Discord ограничил запросы (429)")
                continue

            if reply.status is Status.ERROR:
                errors += 1
                self._success_streak = 0   # нестабильно — не разгоняемся
                if errors >= config.MAX_ATTEMPTS:
                    return CheckResult(username, Status.ERROR, reply.detail, attempts)
                backoff = config.ERROR_BACKOFF * errors  # 2, 4, 6, 8 с
                self._notify(username, f"{reply.detail} — попытка {errors}/"
                                       f"{config.MAX_ATTEMPTS}, жду {backoff:.0f} с")
                self._long_sleep(backoff, f"пауза после ошибки ({errors}/{config.MAX_ATTEMPTS})")
                continue

            # AVAILABLE, TAKEN или INVALID — Discord дал внятный ответ.
            self._speed_up_if_earned()
            return CheckResult(username, reply.status, reply.detail, attempts)

    def close(self) -> None:
        self.session.close()
