"""Entry point: menu -> task -> confirmation -> check loop -> summary."""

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


def candidate_sequence(names: Iterable[str], seed: int | None) -> Iterable[str]:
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
    Check candidates one by one, starting at progress.position.

    Returns True when the whole sequence is done, False on Ctrl+C.
    Progress is saved in `finally`, so it survives Ctrl+C and unexpected errors.
    """
    started = clock()
    elapsed_before = progress.elapsed
    completed = False

    try:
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
                progress.position = position
        completed = True

    except KeyboardInterrupt:
        pass

    finally:
        progress.elapsed = elapsed_before + (clock() - started)
        if completed:
            clear_progress(progress_path)
        else:
            save_progress(progress, progress_path)

    return completed


def send_summary_safely(webhook: WebhookNotifier, progress: Progress, completed: bool) -> None:
    """A second Ctrl+C while sending skips the summary instead of crashing."""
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
        ui.show_warning("Skipped sending the summary to the webhook.")


@dataclass
class Task:
    source: str
    key: str
    excluded: str = ""
    sets: list[str] | None = None   # set for patterns
    names: list[str] | None = None  # set for names.txt
    rejected_count: int = 0

    @property
    def total(self) -> int:
        return count_candidates(self.sets) if self.sets is not None else len(self.names)

    def full_sequence(self) -> Iterable[str]:
        return generate(self.sets) if self.sets is not None else self.names


def ask_pattern_task(checked: set[str]) -> Task | None:
    while True:
        pattern = ui.ask_text("Pattern (Enter — back to menu)")
        if not pattern:
            return None
        try:
            sets = parse_pattern(pattern)
        except PatternError as error:
            ui.show_error(str(error))
            continue

        while True:
            try:
                excluded = parse_excluded(ui.ask_text("Exclude letters (Enter — none)"))
                sets = parse_pattern(pattern, excluded)
                break
            except PatternError as error:
                ui.show_error(str(error))

        to_check = count_remaining(sets, checked)
        if to_check > config.LARGE_TASK_WARNING:
            ui.show_warning(
                f"Candidates to check: {ui.number(to_check)}. "
                f"This will take {estimate_time(to_check)}. Consider narrowing the pattern: "
                f"replace * with C or V, add fixed letters or exclusions."
            )
            if not ui.confirm("Continue with this pattern anyway?", default=False):
                continue

        return Task(pattern, pattern_task_key(pattern, excluded),
                    "".join(sorted(excluded)), sets=sets)


def load_names_task() -> Task | None:
    try:
        names, rejected = load_names(config.NAMES_FILE)
    except NamesFileError as error:
        ui.show_error(str(error))
        ui.show_info(f"Create {config.NAMES_FILE.name} next to main.py: one username "
                     f"per line, letters a–z only, length 2–32. Lines starting with # are comments.")
        return None
    if rejected:
        ui.show_rejected(rejected)
    return Task(config.NAMES_FILE.name, names_task_key(names),
                names=names, rejected_count=len(rejected))


def estimate_time(to_check: int) -> str:
    """A lower bound: long 429 waits can't be predicted."""
    fastest = to_check * (config.MIN_DELAY + config.REQUEST_LATENCY_ESTIMATE)
    slowest = to_check * (config.START_DELAY + config.REQUEST_LATENCY_ESTIMATE)
    if to_check == 0:
        return "—"
    return (f"{format_duration(fastest)} to {format_duration(slowest)} "
            f"+ Discord rate-limit waits")


def count_to_check(task: Task, sequence: Iterable[str], progress: Progress,
                   checked: set[str]) -> int:
    """How many names this run will actually request."""
    if isinstance(sequence, list):
        return sum(1 for name in sequence[progress.position:] if name not in checked)
    # Ordered pattern: close estimate (errored names before `position` are skipped on resume).
    return max(0, count_remaining(task.sets, checked) - progress.errors)


def webhook_status() -> tuple[str | None, str]:
    url = config.WEBHOOK_URL
    if url is None:
        return None, "off (no URL in .env)"
    if not is_valid_webhook_url(url):
        ui.show_warning("DISCORD_WEBHOOK_URL in .env does not look like a Discord webhook URL — "
                        "webhook disabled.")
        return None, "off (invalid URL in .env)"
    return url, "on"


def choose_progress(task: Task) -> Progress | None:
    saved = load_progress()
    if saved is not None and saved.task_key == task.key:
        ui.show_saved_progress(saved)
        if ui.confirm("Resume where you left off?", default=True):
            return saved
    elif saved is not None:
        ui.show_warning(f"There is an unfinished check '{saved.source}' "
                        f"({saved.position}/{saved.total}). Starting a new one will replace its "
                        f"progress. Found usernames stay in available.txt.")

    seed = None
    if task.total <= config.SHUFFLE_LIMIT:
        if ui.confirm("Shuffle candidates (check in random order)?", default=False):
            seed = random.randrange(2**32)
    else:
        ui.show_info("Shuffling unavailable: too many candidates to fit in memory.")

    return Progress(task_key=task.key, source=task.source, excluded=task.excluded,
                    seed=seed, total=task.total)


def prepare_and_run(task: Task, checked: set[str]) -> None:
    progress = choose_progress(task)
    sequence = candidate_sequence(task.full_sequence(), progress.seed)
    to_check = count_to_check(task, sequence, progress, checked)

    if to_check == 0:
        ui.show_info("All candidates were already checked (checked.txt) — nothing to do.")
        if progress.position:
            clear_progress()
        return

    webhook_url, webhook_text = webhook_status()

    if task.sets is not None:
        sample = examples(task.sets)
        source_text = f"pattern {task.source}"
    else:
        sample = [n for n in task.names if n not in checked][:10]
        source_text = f"{task.source} ({len(task.names)} usernames"
        if task.rejected_count:
            source_text += f", lines skipped: {task.rejected_count}"
        source_text += ")"

    # Candidates after `position` that are already in checked.txt.
    skipped = max(0, task.total - progress.position - to_check)

    rows = [
        ("Source", source_text, "accent"),
        ("Excluded letters", task.excluded or "—", "value"),
        ("Total candidates", ui.number(task.total), "value"),
    ]
    if progress.position:
        rows.append(("Done last time", ui.number(progress.position), "value"))
    rows += [
        ("Already checked", f"{ui.number(skipped)} (skipped)", "value"),
        ("To check", ui.number(to_check), "ok"),
        ("Order", "shuffled" if progress.seed is not None else "alphabetical", "value"),
        ("Webhook", webhook_text, "value"),
        ("Time estimate", estimate_time(to_check), "value"),
    ]
    ui.show_confirmation(rows, sample)

    if not ui.confirm("Start checking?", default=True):
        return

    checker = Checker()
    webhook = WebhookNotifier(url=webhook_url)
    dashboard = ui.Dashboard(progress, checker, to_check, webhook.enabled)
    # While the live panel is up, route messages into its feed instead of printing.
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
        with ui.console.status("Sending summary to webhook…"):
            send_summary_safely(webhook, progress, completed)
    ui.show_summary(progress, completed)


def fix_console_encoding() -> None:
    """Redirected output on Windows defaults to cp1251, which can't encode ✓ ✗ ⚠."""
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

        checked = set(load_checked())
        task = ask_pattern_task(checked) if choice == "1" else load_names_task()
        if task is not None:
            prepare_and_run(task, checked)

    ui.show_info("Bye!")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        ui.console.print()
        ui.show_info("Exiting.")
