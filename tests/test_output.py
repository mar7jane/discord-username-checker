"""
Тесты для output.py: файлы результатов (во временной папке) и webhook
(с поддельной сессией — настоящие сообщения в Discord не отправляются).

Запуск из корня проекта:
    python tests/test_output.py
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests  # noqa: E402

import config  # noqa: E402
from checker import CheckResult, Status  # noqa: E402
from output import (  # noqa: E402
    ResultFiles,
    WebhookNotifier,
    chunk_names,
    format_duration,
    is_valid_webhook_url,
    load_checked,
)

FAKE_URL = "https://discord.com/api/webhooks/123/abc-DEF_1"


# --- Файлы --------------------------------------------------------------------

def test_result_files():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        paths = (tmp / "available.txt", tmp / "errors.txt", tmp / "checked.txt")

        with ResultFiles(*paths) as files:
            files.record(CheckResult("abc", Status.AVAILABLE))
            # flush: строка уже на диске, хотя файл ещё открыт
            assert paths[0].read_text(encoding="utf-8") == "abc\n"
            files.record(CheckResult("bcd", Status.TAKEN))
            files.record(CheckResult("disc", Status.INVALID, "bad"))
            files.record(CheckResult("xyz", Status.ERROR, "HTTP 500"))

        assert paths[0].read_text(encoding="utf-8") == "abc\n"
        assert paths[1].read_text(encoding="utf-8") == "xyz\tHTTP 500\n"
        assert paths[2].read_text(encoding="utf-8") == "abc\tavailable\nbcd\ttaken\ndisc\tinvalid\n"

        # Ник с ошибкой не считается проверенным — его попробуем снова
        checked = load_checked(paths[2])
        assert checked == {"abc": "available", "bcd": "taken", "disc": "invalid"}

        # Режим "a": второй запуск дописывает, а не стирает
        with ResultFiles(*paths) as files:
            files.record(CheckResult("new", Status.AVAILABLE))
        assert paths[0].read_text(encoding="utf-8") == "abc\nnew\n"


def test_load_checked_edge_cases():
    assert load_checked(Path("no_such_checked.txt")) == {}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "checked.txt"
        # пустые строки и оборванная последняя строка без результата
        path.write_text("abc\ttaken\n\n  \nqwe\n", encoding="utf-8")
        assert load_checked(path) == {"abc": "taken", "qwe": "unknown"}


# --- Вспомогательные функции --------------------------------------------------

def test_helpers():
    assert format_duration(7) == "7 с"
    assert format_duration(125) == "2 мин 05 с"
    assert format_duration(3725) == "1 ч 02 мин"

    assert is_valid_webhook_url(FAKE_URL)
    assert is_valid_webhook_url("https://discordapp.com/api/webhooks/1/x")
    assert is_valid_webhook_url("https://canary.discord.com/api/v10/webhooks/1/x")
    assert not is_valid_webhook_url("http://discord.com/api/webhooks/1/x")   # не https
    assert not is_valid_webhook_url("https://evil.com/api/webhooks/1/x")
    assert not is_valid_webhook_url("")

    names = [f"n{i:03d}" for i in range(2000)]    # 2000 ников по 4 буквы
    chunks = chunk_names(names)
    assert sum(len(c) for c in chunks) == 2000    # ничего не потеряли
    assert len(chunks) > 1
    for chunk in chunks:
        assert len("\n".join(f"`{n}`" for n in chunk)) <= 4096   # лимит Discord


# --- Webhook ------------------------------------------------------------------

class FakeResponse:
    def __init__(self, status_code, json_body=None, headers=None):
        self.status_code = status_code
        self._json = json_body
        self.headers = headers or {}
        self.text = str(json_body)

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json


class FakeSession:
    """Отвечает по очереди из списка; пустой список — всегда 204 (успех)."""

    def __init__(self, responses=()):
        self.responses = list(responses)
        self.posts = []

    def post(self, url, json, timeout):
        self.posts.append(json)
        if not self.responses:
            return FakeResponse(204)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class FakeTime:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def make_notifier(responses=(), url=FAKE_URL):
    session, t, errors = FakeSession(responses), FakeTime(), []
    notifier = WebhookNotifier(url, session=session, on_error=errors.append,
                               sleep=t.sleep, clock=t.clock)
    return notifier, session, t, errors


def test_disabled_webhook_does_nothing():
    notifier, session, _, _ = make_notifier(url=None)
    notifier.add("abc")
    notifier.flush()
    assert notifier.send_summary(1, 1, 0, 5) is False
    assert session.posts == [] and notifier.pending == []


def test_batching_every_5_seconds():
    notifier, session, t, _ = make_notifier()
    notifier.add("abc")
    t.now = 3.0
    notifier.add("bcd")
    notifier.maybe_flush()
    assert session.posts == []                    # 3 с — ещё рано
    t.now = 5.0
    notifier.maybe_flush()
    assert len(session.posts) == 1                # одна пачка из двух ников
    embed = session.posts[0]["embeds"][0]
    assert embed["title"] == "Найдены свободные ники"
    assert embed["description"] == "`abc`\n`bcd`"
    assert embed["color"] == config.WEBHOOK_COLOR_FOUND
    assert session.posts[0]["allowed_mentions"] == {"parse": []}
    assert notifier.pending == [] and notifier.sent_count == 2


def test_long_list_is_split():
    notifier, session, _, _ = make_notifier()
    for i in range(2000):
        notifier.add(f"n{i:03d}")
    assert notifier.flush() is True
    assert len(session.posts) > 1
    assert session.posts[0]["embeds"][0]["title"].endswith(f"(1/{len(session.posts)})")
    assert notifier.sent_count == 2000


def test_webhook_429_waits_and_retries():
    notifier, session, t, errors = make_notifier([
        FakeResponse(429, {"retry_after": 1.5}),
        FakeResponse(204),
    ])
    notifier.add("abc")
    assert notifier.flush() is True
    assert t.sleeps == [1.5] and len(session.posts) == 2
    assert "429" in errors[0]


def test_webhook_failure_keeps_names_for_later():
    fails = [requests.ConnectionError()] * config.WEBHOOK_MAX_RETRIES
    notifier, session, _, errors = make_notifier(fails)
    notifier.add("abc")
    assert notifier.flush() is False
    assert notifier.pending == ["abc"]            # не потеряли
    assert len(errors) == config.WEBHOOK_MAX_RETRIES
    assert notifier.flush() is True               # сеть вернулась — ушло
    assert notifier.pending == []


def test_deleted_webhook_disables_itself():
    notifier, session, _, errors = make_notifier([FakeResponse(404, {"message": "Unknown Webhook"})])
    notifier.add("abc")
    notifier.flush()
    assert not notifier.enabled
    assert "404" in errors[0]
    notifier.add("bcd")
    notifier.flush()
    assert len(session.posts) == 1                # больше не пытается


def test_summary_flushes_then_sends_stats():
    notifier, session, _, _ = make_notifier()
    notifier.add("abc")
    assert notifier.send_summary(checked=100, available=1, errors=2,
                                 elapsed_seconds=125, source="**id", interrupted=True)
    assert len(session.posts) == 2                # сначала пачка, потом итог
    summary = session.posts[1]["embeds"][0]
    assert summary["title"] == "Проверка прервана"
    fields = {f["name"]: f["value"] for f in summary["fields"]}
    assert fields == {"Проверено": "100", "Свободно": "1", "Ошибки": "2", "Время": "2 мин 05 с"}
    assert "**id" in summary["description"]


if __name__ == "__main__":
    tests = [f for name, f in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
        print(f"  OK  {test.__name__}")
    print(f"Все тесты пройдены ({len(tests)}).")
