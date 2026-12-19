"""
Тесты для progress.py и главного цикла main.run_check:
сохранение/загрузка, Ctrl+C посреди проверки и продолжение с того же места.

Ctrl+C имитируем так: поддельный checker на нужном нике выбрасывает
KeyboardInterrupt — ровно то же, что делает Python при нажатии Ctrl+C.

Запуск из корня проекта:
    python tests/test_progress.py
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from checker import CheckResult, Status  # noqa: E402
from main import candidate_sequence, run_check  # noqa: E402
from output import ResultFiles, WebhookNotifier, load_checked  # noqa: E402
from progress import (  # noqa: E402
    Progress,
    clear_progress,
    load_progress,
    names_task_key,
    pattern_task_key,
    save_progress,
)


class FakeChecker:
    """Отвечает "занят" на всё, кроме ников из free; на stop_at — Ctrl+C."""

    def __init__(self, free=(), stop_at=None, crash_at=None):
        self.free = set(free)
        self.stop_at = stop_at
        self.crash_at = crash_at
        self.asked = []
        self.delay = 1.0

    def check(self, name):
        if name == self.stop_at:
            raise KeyboardInterrupt
        if name == self.crash_at:
            raise RuntimeError("неожиданная ошибка")
        self.asked.append(name)
        status = Status.AVAILABLE if name in self.free else Status.TAKEN
        return CheckResult(name, status)


class Env:
    """Временная папка с файлами результатов — настоящие файлы не трогаем."""

    def __init__(self, tmp):
        tmp = Path(tmp)
        self.progress_path = tmp / "progress.json"
        self.paths = (tmp / "available.txt", tmp / "errors.txt", tmp / "checked.txt")

    def run(self, progress, sequence, checker):
        checked = set(load_checked(self.paths[2]))
        with ResultFiles(*self.paths) as files:
            return run_check(progress, sequence, checked, checker, files,
                             WebhookNotifier(url=None), progress_path=self.progress_path)


def test_save_load_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "progress.json"
        assert load_progress(path) is None                 # файла нет

        p = Progress("pattern:**id|exclude:qx", "**id", "qx", seed=42, position=10, total=676)
        p.add_result(CheckResult("abid", Status.AVAILABLE))
        save_progress(p, path)
        assert not (Path(tmp) / "progress.json.tmp").exists()   # временный файл убран

        loaded = load_progress(path)
        assert loaded.position == 10 and loaded.seed == 42 and loaded.found == ["abid"]
        assert loaded.available == 1 and loaded.checked == 1 and loaded.updated_at

        clear_progress(path)
        assert not path.exists()
        clear_progress(path)                               # повторно — без ошибки


def test_broken_progress_is_ignored():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "progress.json"
        for content in ("{не json", '{"version": 99, "task_key": "x", "source": "x"}',
                        '{"version": 1}', '{"version": 1, "task_key": "x", "source": "x", "position": -5}'):
            path.write_text(content, encoding="utf-8")
            assert load_progress(path) is None, content


def test_task_keys():
    assert pattern_task_key("**id", {"x", "q"}) == pattern_task_key("**id", {"q", "x"})
    assert pattern_task_key("**id", set()) != pattern_task_key("**id", {"q"})
    assert names_task_key(["abc", "bcd"]) != names_task_key(["abc", "xyz"])


def test_ctrl_c_and_resume():
    names = ["aa", "bb", "cc", "dd", "ee"]
    with tempfile.TemporaryDirectory() as tmp:
        env = Env(tmp)
        # "bb" проверен когда-то раньше (например, другим шаблоном)
        env.paths[2].write_text("bb\ttaken\n", encoding="utf-8")

        # Первый запуск: Ctrl+C во время проверки "dd"
        progress = Progress("k", "test", total=5)
        checker = FakeChecker(free={"cc"}, stop_at="dd")
        assert env.run(progress, names, checker) is False
        assert checker.asked == ["aa", "cc"]               # bb пропущен без запроса
        saved = load_progress(env.progress_path)
        assert saved.position == 3                          # aa, bb, cc пройдены; dd — нет
        assert saved.checked == 2 and saved.found == ["cc"]
        assert env.paths[0].read_text(encoding="utf-8") == "cc\n"

        # Второй запуск: продолжаем с сохранённого места
        checker = FakeChecker(free={"ee"})
        assert env.run(saved, names, checker) is True
        assert checker.asked == ["dd", "ee"]                # dd проверен заново, ничего не потеряно
        assert saved.checked == 4 and saved.found == ["cc", "ee"]
        assert not env.progress_path.exists()               # всё готово — прогресс удалён
        assert env.paths[0].read_text(encoding="utf-8") == "cc\nee\n"


def test_unexpected_error_still_saves_progress():
    with tempfile.TemporaryDirectory() as tmp:
        env = Env(tmp)
        progress = Progress("k", "test", total=3)
        try:
            env.run(progress, ["aa", "bb", "cc"], FakeChecker(crash_at="bb"))
        except RuntimeError:
            pass
        else:
            raise AssertionError("ошибка должна была пройти дальше, а не потеряться")
        assert load_progress(env.progress_path).position == 1


def test_shuffled_resume_keeps_order():
    names = [f"n{i}" for i in range(50)]
    with tempfile.TemporaryDirectory() as tmp:
        env = Env(tmp)
        first_order = candidate_sequence(names, seed=7)
        stop_name = first_order[20]

        progress = Progress("k", "test", seed=7, total=50)
        env.run(progress, candidate_sequence(names, progress.seed), FakeChecker(stop_at=stop_name))
        saved = load_progress(env.progress_path)
        assert saved.position == 20

        # При продолжении тот же seed даёт тот же порядок — продолжаем ровно с stop_name
        checker = FakeChecker()
        env.run(saved, candidate_sequence(names, saved.seed), checker)
        assert checker.asked == first_order[20:]


if __name__ == "__main__":
    tests = [f for name, f in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
        print(f"  OK  {test.__name__}")
    print(f"Все тесты пройдены ({len(tests)}).")
