"""
main.py — точка входа. Связывает модули вместе:

    меню (ui) -> задача (generator) -> прогресс (progress)
    -> подтверждение (ui) -> главный цикл run_check (checker + output)
    -> итог (ui + webhook)

Запуск:  python main.py
"""

import itertools
import random
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

import config
import ui
from checker import Checker, CheckResult, Status
from generator import (
    NamesFileError,
    PatternError,
    count_candidates,
    count_remaining,
    examples,
    generate,
    load_names,
    parse_excluded,
    parse_pattern,
    shuffled,
)
from output import (
    ResultFiles,
    WebhookNotifier,
    format_duration,
    is_valid_webhook_url,
    load_checked,
)
from progress import (
    Progress,
    clear_progress,
    load_progress,
    names_task_key,
    pattern_task_key,
    save_progress,
)


# =============================================================================
# Главный цикл (не менялся с этапа 4)
# =============================================================================

def candidate_sequence(names: Iterable[str], seed: int | None) -> Iterable[str]:
    """Полная последовательность кандидатов: как есть или перемешанная по seed."""
    return shuffled(names, seed) if seed is not None else names


def run_check(
    progress: Progress,
    sequence: Iterable[str],
    checked: set[str],
    checker: Checker,
    files: ResultFiles,
    webhook: WebhookNotifier,
    on_result: Callable[[CheckResult], None] | None = None,
    progress_path: Path = config.PROGRESS_FILE,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """
    Главный цикл: проверяет кандидатов по одному, начиная с progress.position.

    Возвращает True, если пройдена вся последовательность, и False,
    если пользователь нажал Ctrl+C.

    Как работает Ctrl+C: Python превращает нажатие в исключение
    KeyboardInterrupt, которое "вылетает" из того места, где программа
    сейчас находится (обычно из time.sleep или ожидания ответа). Мы ловим
    его через try/except и выходим из цикла спокойно, а блок finally
    сохраняет прогресс в ЛЮБОМ случае — даже если случилась другая,
    неожиданная ошибка.
    """
    started = clock()
    elapsed_before = progress.elapsed   # время прошлых запусков (при продолжении)
    completed = False

    try:
        # islice пропускает первые progress.position элементов — уже пройденные.
        remaining = itertools.islice(sequence, progress.position, None)
        for position, name in enumerate(remaining, start=progress.position + 1):
            if name not in checked:
                result = checker.check(name)

                files.record(result)
                progress.add_result(result)
                progress.position = position
                if result.status is not Status.ERROR:
                    checked.add(name)
                if result.status is Status.AVAILABLE:
                    webhook.add(name)

                progress.elapsed = elapsed_before + (clock() - started)
                save_progress(progress, progress_path)
                if on_result is not None:
                    on_result(result)
                webhook.maybe_flush()
            else:
                # Уже проверен раньше — просто двигаем позицию, запросов нет.
                progress.position = position
        completed = True

    except KeyboardInterrupt:
        pass  # Ctrl+C — это не ошибка, а штатный способ остановиться

    finally:
        progress.elapsed = elapsed_before + (clock() - started)
        if completed:
            clear_progress(progress_path)   # всё проверено — продолжать нечего
        else:
            save_progress(progress, progress_path)

    return completed


def send_summary_safely(webhook: WebhookNotifier, progress: Progress, completed: bool) -> None:
    """
    Отправляет итог в вебхук. Если во время отправки ещё раз нажали Ctrl+C —
    не падаем с ошибкой, а просто пропускаем отправку.
    """
    try:
        webhook.send_summary(
            checked=progress.checked,
            available=progress.available,
            errors=progress.errors,
            elapsed_seconds=progress.elapsed,
            source=progress.source,
            interrupted=not completed,
        )
    except KeyboardInterrupt:
        ui.show_warning("Отправка итога в вебхук пропущена.")


# =============================================================================
# Задача: что именно проверяем
# =============================================================================

@dataclass
class Task:
    source: str                    # для показа: "**id" или "names.txt"
    key: str                       # отпечаток для progress.json
    excluded: str = ""             # исключённые буквы
    sets: list[str] | None = None  # наборы букв (если шаблон)
    names: list[str] | None = None # ники (если файл)
    rejected_count: int = 0        # сколько строк файла отброшено

    @property
    def total(self) -> int:
        return count_candidates(self.sets) if self.sets is not None else len(self.names)

    def full_sequence(self) -> Iterable[str]:
        return generate(self.sets) if self.sets is not None else self.names


def ask_pattern_task(checked: set[str]) -> Task | None:
    """Спрашивает шаблон и исключения, пока не будет корректного ввода."""
    while True:
        pattern = ui.ask_text("Шаблон (Enter — назад в меню)")
        if not pattern:
            return None
        try:
            sets = parse_pattern(pattern)          # сначала — сам шаблон
        except PatternError as error:
            ui.show_error(str(error))
            continue

        while True:
            try:
                excluded = parse_excluded(ui.ask_text("Исключить буквы (Enter — не исключать)"))
                sets = parse_pattern(pattern, excluded)
                break
            except PatternError as error:
                ui.show_error(str(error))

        to_check = count_remaining(sets, checked)
        if to_check > config.LARGE_TASK_WARNING:
            ui.show_warning(
                f"Кандидатов к проверке: {ui.number(to_check)}. "
                f"Это займёт {estimate_time(to_check)}. Лучше сузить шаблон: "
                f"заменить * на C или V, добавить фиксированные буквы или исключения."
            )
            if not ui.confirm("Всё равно продолжить с этим шаблоном?", default=False):
                continue

        return Task(pattern, pattern_task_key(pattern, excluded),
                    "".join(sorted(excluded)), sets=sets)


def load_names_task() -> Task | None:
    try:
        names, rejected = load_names(config.NAMES_FILE)
    except NamesFileError as error:
        ui.show_error(str(error))
        ui.show_info(f"Создайте {config.NAMES_FILE.name} рядом с main.py: по одному нику "
                     f"на строку, только буквы a–z, длина 2–32. Строки с # — комментарии.")
        return None
    if rejected:
        ui.show_rejected(rejected)
    return Task(config.NAMES_FILE.name, names_task_key(names),
                names=names, rejected_count=len(rejected))


# =============================================================================
# Подготовка и запуск
# =============================================================================

def estimate_time(to_check: int) -> str:
    """
    Диапазон времени: от максимальной скорости до стартовой.
    Это нижняя граница: долгие ожидания по 429 (Discord может попросить
    подождать и 15+ минут) заранее предсказать нельзя.
    """
    fastest = to_check * (config.MIN_DELAY + config.REQUEST_LATENCY_ESTIMATE)
    slowest = to_check * (config.START_DELAY + config.REQUEST_LATENCY_ESTIMATE)
    if to_check == 0:
        return "—"
    return (f"от {format_duration(fastest)} до {format_duration(slowest)} "
            f"+ ожидания по лимитам Discord")


def count_to_check(task: Task, sequence: Iterable[str], progress: Progress,
                   checked: set[str]) -> int:
    """Сколько ников реально будет проверено запросами в этом запуске."""
    if isinstance(sequence, list):
        # Список (файл или перемешанный шаблон) — считаем точно.
        return sum(1 for name in sequence[progress.position:] if name not in checked)
    # Шаблон по порядку: все непроверенные, кроме ников с ошибками до позиции
    # (их мы при продолжении перепрыгнем). Это оценка, но очень близкая.
    return max(0, count_remaining(task.sets, checked) - progress.errors)


def webhook_status() -> tuple[str | None, str]:
    """(URL или None, текст для таблицы)."""
    url = config.WEBHOOK_URL
    if url is None:
        return None, "выключен (нет URL в .env)"
    if not is_valid_webhook_url(url):
        ui.show_warning("DISCORD_WEBHOOK_URL в .env не похож на URL вебхука Discord — "
                        "вебхук отключён.")
        return None, "выключен (неверный URL в .env)"
    return url, "включён"


def choose_progress(task: Task) -> Progress | None:
    """Предлагает продолжить сохранённый прогресс или создаёт новый."""
    saved = load_progress()
    if saved is not None and saved.task_key == task.key:
        ui.show_saved_progress(saved)
        if ui.confirm("Продолжить с места остановки?", default=True):
            return saved
    elif saved is not None:
        ui.show_warning(f"Есть незавершённая проверка «{saved.source}» "
                        f"({saved.position}/{saved.total}). Если начать новую, её прогресс "
                        f"будет заменён. Найденные ники останутся в available.txt.")

    seed = None
    if task.total <= config.SHUFFLE_LIMIT:
        if ui.confirm("Перемешать кандидатов (проверять в случайном порядке)?", default=False):
            seed = random.randrange(2**32)
    else:
        ui.show_info("Перемешивание недоступно: слишком много кандидатов для памяти.")

    return Progress(task_key=task.key, source=task.source, excluded=task.excluded,
                    seed=seed, total=task.total)


def prepare_and_run(task: Task, checked: set[str]) -> None:
    progress = choose_progress(task)
    sequence = candidate_sequence(task.full_sequence(), progress.seed)
    to_check = count_to_check(task, sequence, progress, checked)

    if to_check == 0:
        ui.show_info("Все кандидаты уже проверены раньше (checked.txt) — проверять нечего.")
        if progress.position:
            clear_progress()
        return

    webhook_url, webhook_text = webhook_status()

    if task.sets is not None:
        sample = examples(task.sets)
        source_text = f"шаблон {task.source}"
    else:
        sample = [n for n in task.names if n not in checked][:10]
        source_text = f"{task.source} ({len(task.names)} ников"
        if task.rejected_count:
            source_text += f", отброшено строк: {task.rejected_count}"
        source_text += ")"

    # Кандидаты после текущей позиции, которые уже есть в checked.txt
    # (например, проверены другим шаблоном) — их пропустим без запросов.
    skipped = max(0, task.total - progress.position - to_check)

    rows = [
        ("Источник", source_text, "accent"),
        ("Исключённые буквы", task.excluded or "—", "value"),
        ("Всего вариантов", ui.number(task.total), "value"),
    ]
    if progress.position:
        rows.append(("Пройдено в прошлый раз", ui.number(progress.position), "value"))
    rows += [
        ("Уже проверены раньше", f"{ui.number(skipped)} (пропустим)", "value"),
        ("К проверке", ui.number(to_check), "ok"),
        ("Порядок", "перемешанный" if progress.seed is not None else "по алфавиту", "value"),
        ("Вебхук", webhook_text, "value"),
        ("Оценка времени", estimate_time(to_check), "value"),
    ]
    ui.show_confirmation(rows, sample)

    if not ui.confirm("Начать проверку?", default=True):
        return

    checker = Checker()
    webhook = WebhookNotifier(url=webhook_url)
    dashboard = ui.Dashboard(progress, checker, to_check, webhook.enabled)
    # Пока идёт проверка, все сообщения о повторах и ошибках вебхука
    # показываем в ленте панели, а не печатаем поверх неё.
    checker.on_retry = dashboard.add_retry
    webhook.on_error = dashboard.add_warning

    try:
        with ResultFiles() as files, ui.live(dashboard):
            completed = run_check(progress, sequence, checked, checker, files, webhook,
                                  on_result=dashboard.add_result)
    finally:
        checker.close()

    webhook.on_error = ui.show_warning
    if webhook.enabled:
        with ui.console.status("Отправляю итог в вебхук…"):
            send_summary_safely(webhook, progress, completed)
    ui.show_summary(progress, completed)


# =============================================================================
# Запуск
# =============================================================================

def fix_console_encoding() -> None:
    """
    В обычном окне терминала Python 3 печатает Юникод без проблем.
    Но если вывод перенаправить (python main.py > log.txt), Windows
    подсовывает кодировку cp1251, где нет символов ✓ ✗ ⚠ и рамок —
    программа упала бы с UnicodeEncodeError. Переключаемся на UTF-8.
    """
    for stream in (sys.stdout, sys.stderr):
        encoding = (stream.encoding or "").lower().replace("-", "")
        if encoding != "utf8" and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main() -> None:
    fix_console_encoding()
    ui.show_banner()

    while True:
        choice = ui.ask_menu()
        if choice == "0":
            break
        if choice == "3":
            ui.show_pattern_help()
            continue

        # checked.txt перечитываем каждый раз: после проверки он вырос.
        checked = set(load_checked())
        task = ask_pattern_task(checked) if choice == "1" else load_names_task()
        if task is not None:
            prepare_and_run(task, checked)

    ui.show_info("Пока!")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        # Ctrl+C в меню или при вводе (до начала проверки) — просто выходим.
        ui.console.print()
        ui.show_info("Выход.")
