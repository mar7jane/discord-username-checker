"""
main.py — связывает модули вместе и запускает проверку.

ВРЕМЕННАЯ версия (этап 4): ввод через обычный input() и вывод через print().
На этапе 5 меню и вывод заменятся на красивый интерфейс rich, а функция
run_check() (главный цикл) останется такой же.
"""

import itertools
import random
import time
from collections.abc import Callable, Iterable
from pathlib import Path

import config
from checker import Checker, CheckResult, Status
from generator import (
    NamesFileError,
    PatternError,
    count_candidates,
    generate,
    load_names,
    parse_excluded,
    parse_pattern,
    shuffled,
)
from output import ResultFiles, WebhookNotifier, format_duration, load_checked
from progress import (
    Progress,
    clear_progress,
    load_progress,
    names_task_key,
    pattern_task_key,
    save_progress,
)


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
        print("Отправка итога в вебхук пропущена.")


# =============================================================================
# Временный текстовый интерфейс (будет заменён на rich на этапе 5)
# =============================================================================

def ask_task() -> tuple[str, str, str, list[str] | None, list[str] | None]:
    """
    Спрашивает шаблон или файл. Возвращает
    (источник, task_key, исключённые, наборы_букв, ники_из_файла).
    """
    while True:
        pattern = input("Шаблон (пусто — взять names.txt): ").strip()
        try:
            if not pattern:
                names, rejected = load_names(config.NAMES_FILE)
                for line_no, name, reason in rejected:
                    print(f"  пропущена строка {line_no} «{name}»: {reason}")
                return "names.txt", names_task_key(names), "", None, names

            excluded = parse_excluded(input("Исключить буквы (пусто — нет): "))
            sets = parse_pattern(pattern, excluded)
            key = pattern_task_key(pattern, excluded)
            return pattern, key, "".join(sorted(excluded)), sets, None
        except (PatternError, NamesFileError) as error:
            print(f"Ошибка: {error}")


def main() -> None:
    source, key, excluded, sets, names = ask_task()
    full_names = (lambda: generate(sets)) if sets is not None else (lambda: names)
    total = count_candidates(sets) if sets is not None else len(names)

    saved = load_progress()
    progress = None
    if saved is not None and saved.task_key == key:
        print(f"Найден прогресс: {saved.position}/{saved.total}, "
              f"свободно {saved.available}, сохранён {saved.updated_at}.")
        if input("Продолжить? (y/n): ").strip().lower() in ("y", "д", ""):
            progress = saved

    if progress is None:
        shuffle = input("Перемешать кандидатов? (y/n): ").strip().lower() in ("y", "д")
        progress = Progress(
            task_key=key,
            source=source,
            excluded=excluded,
            seed=random.randrange(2**32) if shuffle else None,
            total=total,
        )

    checked = set(load_checked())
    sequence = candidate_sequence(full_names(), progress.seed)

    checker = Checker(on_retry=lambda n, m: print(f"  ! {n}: {m}"))
    webhook = WebhookNotifier(on_error=print)

    def show(result: CheckResult) -> None:
        detail = f" ({result.detail})" if result.detail else ""
        print(f"[{progress.position}/{progress.total}] {result.username}: "
              f"{result.status.value}{detail}  пауза {checker.delay:.2f} с")

    print("Проверка началась. Ctrl+C — остановить с сохранением прогресса.")
    try:
        with ResultFiles() as files:
            completed = run_check(progress, sequence, checked, checker, files,
                                  webhook, on_result=show)
    finally:
        checker.close()

    print("Готово." if completed else "Остановлено, прогресс сохранён.")
    send_summary_safely(webhook, progress, completed)
    print(f"Проверено: {progress.checked}, свободно: {progress.available} "
          f"{progress.found}, ошибки: {progress.errors}, "
          f"время: {format_duration(progress.elapsed)}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        # Ctrl+C во время ввода (до начала проверки) — просто выходим.
        print("\nВыход.")
