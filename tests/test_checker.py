"""
Тесты для checker.py — без единого настоящего запроса в Discord.

Вместо сети подставляем "поддельные" ответы, а вместо time.sleep —
поддельные часы, которые только записывают, сколько нас попросили ждать.
Поэтому тесты проходят мгновенно.

Запуск из корня проекта:
    python tests/test_checker.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests  # noqa: E402

import config  # noqa: E402
from checker import Checker, Reply, Status, parse_response, query_discord  # noqa: E402

JSON = {"Content-Type": "application/json"}

# Настоящие тела ответов, полученные тестовыми запросами на этапе 2.
REAL_FREE = '{"taken":false}'
REAL_TAKEN = '{"taken":true}'
REAL_INVALID = ('{"message": "Invalid Form Body", "code": 50035, "errors": {"username": '
                '{"_errors": [{"code": "USERNAME_INVALID_CONTAINS", '
                '"message": "Username cannot contain \\"discord\\""}]}}}')


class FakeTime:
    """Поддельные часы: sleep() не ждёт, а сдвигает "текущее время"."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(round(seconds, 3))
        self.now += seconds


def make_checker(replies):
    """Checker, который вместо Discord получает ответы из списка replies по очереди."""
    fake_time = FakeTime()
    queue = list(replies)
    events = []
    checker = Checker(
        session=object(),  # настоящая сессия не нужна
        on_retry=lambda name, msg: events.append((name, msg)),
        sleep=fake_time.sleep,
        clock=fake_time.clock,
        query=lambda session, name: queue.pop(0),
    )
    return checker, fake_time, events


OK_FREE = Reply(Status.AVAILABLE)
OK_TAKEN = Reply(Status.TAKEN)


# --- parse_response -----------------------------------------------------------

def test_parse_real_responses():
    assert parse_response(200, JSON, REAL_FREE).status is Status.AVAILABLE
    assert parse_response(200, JSON, REAL_TAKEN).status is Status.TAKEN
    reply = parse_response(400, JSON, REAL_INVALID)
    assert reply.status is Status.INVALID
    assert reply.detail == 'Username cannot contain "discord"'


def test_parse_429():
    # retry_after в JSON
    r = parse_response(429, JSON, '{"message": "You are being rate limited.", "retry_after": 2.5, "global": false}')
    assert r.status is Status.RATE_LIMITED and r.retry_after == 2.5
    # только заголовок (регистр букв в имени заголовка не важен)
    r = parse_response(429, {"retry-after": "3"}, "")
    assert r.retry_after == 3.0
    # ничего не сказали — ждём значение по умолчанию
    r = parse_response(429, {}, "<html>slow down</html>")
    assert r.retry_after == config.DEFAULT_RETRY_AFTER


def test_parse_errors():
    # Капча — ошибка, а НЕ "недопустимый ник"
    r = parse_response(400, JSON, '{"captcha_key": ["captcha-required"], "captcha_sitekey": "x"}')
    assert r.status is Status.ERROR and "капч" in r.detail
    # 400 не-JSON, 500, 200 с HTML, 200 без поля taken
    assert parse_response(400, {}, "<html>bad</html>").status is Status.ERROR
    assert parse_response(500, {}, "Internal Server Error").status is Status.ERROR
    assert parse_response(200, {}, "<html>Cloudflare</html>").status is Status.ERROR
    assert parse_response(200, JSON, '{"something": 1}').status is Status.ERROR
    # Длинный HTML обрезается в сообщении
    r = parse_response(503, {}, "<html>" + "x" * 1000 + "</html>")
    assert len(r.detail) < 200


def test_network_error_becomes_reply():
    class BrokenSession:
        def post(self, *args, **kwargs):
            raise requests.ConnectionError("no internet")

    reply = query_discord(BrokenSession(), "abc")
    assert reply.status is Status.ERROR and "ConnectionError" in reply.detail


# --- Checker ------------------------------------------------------------------

def test_simple_check():
    checker, t, events = make_checker([OK_FREE])
    result = checker.check("abc")
    assert result.username == "abc" and result.status is Status.AVAILABLE
    assert result.attempts == 1
    assert t.sleeps == []          # первый запрос — без ожидания
    assert events == []


def test_pause_between_requests():
    checker, t, _ = make_checker([OK_FREE, OK_TAKEN])
    checker.check("aaa")
    checker.check("bbb")
    assert t.sleeps == [config.START_DELAY]   # между запросами — пауза 1 с


def test_speed_up_every_10_successes():
    checker, _, _ = make_checker([OK_TAKEN] * 30)
    for _ in range(9):
        checker.check("x")
    assert checker.delay == 1.0               # 9 успехов — ещё рано
    checker.check("x")
    assert abs(checker.delay - 0.9) < 1e-9    # 10-й — минус 10%
    for _ in range(10):
        checker.check("x")
    assert abs(checker.delay - 0.81) < 1e-9   # 20-й — ещё минус 10%


def test_delay_never_below_minimum():
    checker, _, _ = make_checker([OK_TAKEN] * 1000)
    for _ in range(1000):
        checker.check("x")
    assert checker.delay == config.MIN_DELAY


def test_429_retries_same_name_and_slows_down():
    checker, t, events = make_checker([
        Reply(Status.RATE_LIMITED, retry_after=3.0),
        OK_FREE,
    ])
    result = checker.check("abc")
    assert result.status is Status.AVAILABLE and result.username == "abc"
    assert result.attempts == 2
    assert 3.0 in t.sleeps                     # подождали retry_after
    assert checker.delay == 1.5                # пауза * 1.5
    assert checker.rate_limit_count == 1
    assert len(events) == 1 and "429" in events[0][1]


def test_waiting_countdown_fields():
    # Реальный случай: Discord попросил ждать 1037 с (~17 минут)
    checker, t, events = make_checker([Reply(Status.RATE_LIMITED, retry_after=1037.19), OK_FREE])
    seen = []
    real_sleep = checker.sleep

    def spy_sleep(seconds):
        # Что видит интерфейс В МОМЕНТ ожидания
        seen.append((checker.waiting_until, checker.waiting_reason))
        real_sleep(seconds)

    checker.sleep = spy_sleep
    checker.check("abc")
    assert seen[0][0] == 1037.19 and "429" in seen[0][1]   # до конца ожидания — 1037 с
    assert checker.waiting_until is None                     # после — отсчёт убран
    assert "мин" in events[0][1]                             # "≈17 мин" в ленте


def test_429_resets_speedup_streak():
    # 9 успехов, затем 429 (+ успешный повтор того же ника), затем ещё 8 успехов
    replies = [OK_TAKEN] * 9 + [Reply(Status.RATE_LIMITED, retry_after=1), OK_TAKEN] + [OK_TAKEN] * 9
    checker, _, _ = make_checker(replies)
    for _ in range(18):
        checker.check("x")
    # После 429 счёт начался заново: успехов 1 + 8 = 9 — ещё не ускоряемся,
    # хотя всего успехов уже 18.
    assert checker.delay == 1.5
    checker.check("x")                          # 10-й успех после 429
    assert abs(checker.delay - 1.35) < 1e-9


def test_error_then_success():
    checker, t, events = make_checker([Reply(Status.ERROR, "HTTP 502"), OK_TAKEN])
    result = checker.check("abc")
    assert result.status is Status.TAKEN and result.attempts == 2
    assert config.ERROR_BACKOFF in t.sleeps
    assert "1/5" in events[0][1]


def test_gives_up_after_max_attempts():
    checker, t, events = make_checker([Reply(Status.ERROR, "HTTP 500")] * 10)
    result = checker.check("abc")
    assert result.status is Status.ERROR
    assert result.attempts == config.MAX_ATTEMPTS == 5
    assert result.detail == "HTTP 500"
    # Между 5 попытками — 4 растущие паузы: 2, 4, 6, 8
    backoffs = [s for s in t.sleeps if s != config.START_DELAY]
    assert backoffs == [2.0, 4.0, 6.0, 8.0]
    assert len(events) == 4


def test_invalid_is_final():
    checker, _, _ = make_checker([Reply(Status.INVALID, "too short")])
    result = checker.check("ab")
    assert result.status is Status.INVALID and result.attempts == 1


if __name__ == "__main__":
    tests = [f for name, f in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
        print(f"  OK  {test.__name__}")
    print(f"Все тесты пройдены ({len(tests)}).")
