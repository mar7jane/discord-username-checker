"""
Everything visual, built with rich. No checking logic lives here.

User-provided text is always wrapped in Text(...) rather than markup, so a
"[" in a name or message can't break rich's markup parser.
"""

import threading
import time
from collections import deque

from rich import box
from rich.columns import Columns
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.progress_bar import ProgressBar
from rich.prompt import Confirm, Prompt
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

import config
from checker import Checker, CheckResult, Status
from output import format_duration
from progress import Progress

# Theme: every color and icon in the app comes from here.

THEME = Theme({
    "accent": "bold cyan",
    "border": "cyan",
    "label": "grey70",
    "value": "bold white",
    "muted": "grey50",
    "ok": "bold green",
    "taken": "red",
    "invalid": "magenta",
    "warn": "yellow",
    "error": "bold red",
    "found": "bold green",
    "bar.back": "grey23",
    "bar.complete": "cyan",
    "bar.finished": "green",
})

BOX = box.ROUNDED

ICONS = {
    Status.AVAILABLE: ("✓", "ok", "available"),
    Status.TAKEN: ("✗", "taken", "taken"),
    Status.INVALID: ("⊘", "invalid", "invalid"),
    Status.ERROR: ("⚠", "warn", "error"),
}
WARN_ICON = "⚠"

BANNER = """\
██╗   ██╗███████╗███████╗██████╗ ███╗   ██╗ █████╗ ███╗   ███╗███████╗
██║   ██║██╔════╝██╔════╝██╔══██╗████╗  ██║██╔══██╗████╗ ████║██╔════╝
██║   ██║███████╗█████╗  ██████╔╝██╔██╗ ██║███████║██╔████╔██║█████╗
██║   ██║╚════██║██╔══╝  ██╔══██╗██║╚██╗██║██╔══██║██║╚██╔╝██║██╔══╝
╚██████╔╝███████║███████╗██║  ██║██║ ╚████║██║  ██║██║ ╚═╝ ██║███████╗
 ╚═════╝ ╚══════╝╚══════╝╚═╝  ╚═╝╚═╝  ╚═══╝╚═╝  ╚═╝╚═╝     ╚═╝╚══════╝
         ██████╗██╗  ██╗███████╗ ██████╗██╗  ██╗███████╗██████╗
        ██╔════╝██║  ██║██╔════╝██╔════╝██║ ██╔╝██╔════╝██╔══██╗
        ██║     ███████║█████╗  ██║     █████╔╝ █████╗  ██████╔╝
        ██║     ██╔══██║██╔══╝  ██║     ██╔═██╗ ██╔══╝  ██╔══██╗
        ╚██████╗██║  ██║███████╗╚██████╗██║  ██╗███████╗██║  ██║
         ╚═════╝╚═╝  ╚═╝╚══════╝ ╚═════╝╚═╝  ╚═╝╚══════╝╚═╝  ╚═╝"""

BANNER_WIDTH = 70

console = Console(theme=THEME, highlight=False)


def show_banner() -> None:
    if console.width >= BANNER_WIDTH:
        console.print(Text(BANNER, style="accent"))
    else:
        console.print(Text("USERNAME CHECKER", style="accent"))
    console.print(Text(f"Check availability of short Discord usernames · v{config.VERSION}", style="muted"))
    console.print()


def show_error(message: str) -> None:
    console.print(Text(f"✗ {message}", style="error"))


def show_warning(message: str) -> None:
    console.print(Text(f"{WARN_ICON} {message}", style="warn"))


def show_info(message: str) -> None:
    console.print(Text(message, style="muted"))


def ask_menu() -> str:
    table = Table(box=None, show_header=False, padding=(0, 2))
    table.add_column(style="accent", justify="right")
    table.add_column()
    table.add_row("1", "Check usernames by pattern")
    table.add_row("2", "Check your own list (names.txt)")
    table.add_row("3", "Pattern help")
    table.add_row("0", "Exit")
    console.print(Panel(table, title="Menu", title_align="left",
                        border_style="border", box=BOX, expand=False))
    return Prompt.ask("[accent]Choose an option[/]", choices=["1", "2", "3", "0"],
                      show_choices=False, console=console)


def ask_text(question: str, default: str = "") -> str:
    return Prompt.ask(f"[accent]{question}[/]", default=default,
                      show_default=bool(default), console=console).strip()


def confirm(question: str, default: bool) -> bool:
    return Confirm.ask(f"[accent]{question}[/]", default=default, console=console)


def show_pattern_help() -> None:
    table = Table(box=BOX, border_style="border", header_style="accent")
    table.add_column("Symbol", justify="center")
    table.add_column("Meaning")
    table.add_column("Options", justify="right")
    table.add_row("*", "any letter a–z", "26")
    table.add_row("C", "any consonant (uppercase C)", "21")
    table.add_row("V", "any vowel: a e i o u (uppercase V)", "5")
    table.add_row("a…z", "exactly this letter (lowercase)", "1")

    examples = Table(box=None, show_header=False, padding=(0, 2))
    examples.add_column(style="accent")
    examples.add_column()
    examples.add_row("**id", "abid, zoid, … — 676 options")
    examples.add_row("CVCV", "miro, kola, … — 11,025 options")
    examples.add_row("p**z", "paaz … pzzz — 676 options")

    console.print(Panel(
        Group(table, Text(""), Text("Examples:", style="label"), examples,
              Text(""), Text(f"Username length is 2 to 32 characters. Excluded letters "
                             f"are removed from *, C and V, but not from fixed letters.",
                             style="muted")),
        title="Pattern language", title_align="left", border_style="border", box=BOX,
        expand=False,
    ))


def show_rejected(rejected: list[tuple[int, str, str]], limit: int = 10) -> None:
    table = Table(box=BOX, border_style="warn", header_style="warn",
                  title=f"Skipped lines: {len(rejected)}", title_style="warn")
    table.add_column("Line", justify="right")
    table.add_column("Username")
    table.add_column("Reason")
    for line_no, name, reason in rejected[:limit]:
        table.add_row(str(line_no), Text(name), reason)
    if len(rejected) > limit:
        table.add_row("…", f"and {len(rejected) - limit} more", "")
    console.print(table)


def show_saved_progress(saved: Progress) -> None:
    console.print(Panel(
        Text.assemble(
            ("Done ", "label"), (f"{saved.position}/{saved.total}", "value"),
            ("   available ", "label"), (str(saved.available), "ok"),
            ("   saved ", "label"), (saved.updated_at.replace("T", " "), "value"),
        ),
        title="Unfinished check of this pattern found", title_align="left",
        border_style="warn", box=BOX, expand=False,
    ))


def number(n: int) -> str:
    """12345 -> '12,345'"""
    return f"{n:,}"


def show_confirmation(rows: list[tuple[str, str, str]], examples: list[str]) -> None:
    """rows are (label, value, theme style name), so main.py doesn't depend on rich."""
    table = Table(box=BOX, border_style="border", show_header=False,
                  title="Check settings", title_style="accent")
    table.add_column(style="label")
    table.add_column()
    for label, value, style in rows:
        table.add_row(label, Text(value, style=style))
    table.add_row("Examples", Text("  ".join(examples), style="found") if examples else "—")
    console.print(table)


class Dashboard:
    """
    Live panel shown during a check.

    rich.Live calls __rich__ from its own refresh thread while the main thread
    appends to the feed, so the feed is guarded by a lock.
    """

    def __init__(self, progress: Progress, checker: Checker, to_check: int,
                 webhook_enabled: bool):
        self.progress = progress
        self.checker = checker
        self.to_check = to_check
        self.webhook_enabled = webhook_enabled

        self.started = time.monotonic()
        self.checked_before = progress.checked
        self.elapsed_before = progress.elapsed

        self._lock = threading.Lock()
        self._feed: deque[Text] = deque(maxlen=config.FEED_SIZE)

    def add_result(self, result: CheckResult) -> None:
        icon, style, label = ICONS[result.status]
        line = Text.assemble((f"{icon} ", style), (f"{result.username:<12}", style),
                             (label, "muted"))
        if result.detail:
            line.append(f"  {result.detail}", style="muted")
        self._add_line(line)

    def add_retry(self, username: str, message: str) -> None:
        self._add_line(Text.assemble((f"{WARN_ICON} ", "warn"), (f"{username:<12}", "warn"),
                                     (message, "warn")))

    def add_warning(self, message: str) -> None:
        self._add_line(Text(f"{WARN_ICON} {message}", style="warn"))

    def _add_line(self, line: Text) -> None:
        line.truncate(console.width - 8, overflow="ellipsis")
        with self._lock:
            self._feed.append(line)

    def __rich__(self) -> Panel:
        p = self.progress
        now = time.monotonic()
        session_time = now - self.started
        done_now = p.checked - self.checked_before
        total_now = max(self.to_check, done_now)

        # Speed and ETA come from this session's real measurements.
        speed = done_now / session_time if session_time > 0 else 0.0
        if speed > 0:
            remaining = format_duration((total_now - done_now) / speed)
        else:
            remaining = "—"
        percent = 100 * done_now / total_now if total_now else 100.0

        bar = Table.grid(expand=True, padding=(0, 1))
        bar.add_column(ratio=1)
        bar.add_column(justify="right")
        bar.add_row(ProgressBar(total=max(total_now, 1), completed=done_now),
                    Text.assemble((f"{done_now}/{total_now}", "value"),
                                  (f"  {percent:5.1f}%", "accent")))

        counters = Text.assemble(
            ("✓ available ", "ok"), (str(p.available), "value"), "   ",
            ("✗ taken ", "taken"), (str(p.taken), "value"), "   ",
            ("⊘ invalid ", "invalid"), (str(p.invalid), "value"), "   ",
            ("⚠ errors ", "warn"), (str(p.errors), "value"),
        )

        timing = Text.assemble(
            ("Delay ", "label"), (f"{self.checker.delay:.2f} s", "value"), "   ",
            ("Speed ", "label"), (f"{speed:.2f}/s", "value"), "   ",
            ("Elapsed ", "label"), (format_duration(self.elapsed_before + session_time), "value"),
            "   ", ("Remaining ≈ ", "label"), (remaining, "value"),
        )
        if self.checker.rate_limit_count:
            timing.append(f"   429: {self.checker.rate_limit_count}", style="warn")

        waiting = Text("")
        waiting_until = self.checker.waiting_until  # read once: the main thread may reset it
        if waiting_until is not None:
            left = max(0.0, waiting_until - self.checker.clock())
            waiting = Text.assemble(
                ("⏸ ", "warn"), (self.checker.waiting_reason, "warn"),
                ("  — resuming in ", "label"), (format_duration(left), "value"),
            )

        found = list(p.found)
        shown = found[-40:]
        found_text = Text("  ".join(shown), style="found") if shown else Text("none yet", style="muted")
        if len(found) > len(shown):
            found_text = Text.assemble((f"…{len(found) - len(shown)} more  ", "muted"), found_text)

        with self._lock:
            feed_lines = list(self._feed)
        feed = Group(*feed_lines) if feed_lines else Text("waiting for the first response…", style="muted")

        subtitle = "Ctrl+C — stop and save progress"
        if self.webhook_enabled:
            subtitle += "  ·  webhook on"

        return Panel(
            Group(
                bar, counters, timing, waiting,
                Panel(found_text, title=f"Found ({len(found)})", title_align="left",
                      border_style="ok", box=BOX),
                Panel(feed, title="Recent checks", title_align="left",
                      border_style="muted", box=BOX),
            ),
            title=Text(f" Checking: {p.source} ", style="accent"),
            subtitle=Text(subtitle, style="muted"),
            border_style="border", box=BOX,
        )


def live(dashboard: Dashboard) -> Live:
    return Live(dashboard, console=console, refresh_per_second=4)


def show_summary(progress: Progress, completed: bool, max_names: int = 300) -> None:
    console.print()
    status = Text("Check finished", style="ok") if completed else \
        Text("Check stopped — progress saved", style="warn")

    stats = Table(box=BOX, border_style="border", show_header=False, title=status,
                  min_width=46)
    stats.add_column(style="label")
    stats.add_column(style="value", justify="right")
    stats.add_row("Source", Text(progress.source))
    stats.add_row("Checked", str(progress.checked))
    stats.add_row(Text("Available", style="ok"), str(progress.available))
    stats.add_row(Text("Taken", style="taken"), str(progress.taken))
    stats.add_row(Text("Invalid", style="invalid"), str(progress.invalid))
    stats.add_row(Text("Errors", style="warn"), str(progress.errors))
    stats.add_row("Time", format_duration(progress.elapsed))
    console.print(stats)

    if progress.found:
        names = [Text(name, style="found") for name in progress.found[:max_names]]
        title = f"Available usernames ({len(progress.found)})"
        if len(progress.found) > max_names:
            title += f" — showing first {max_names}, all in available.txt"
        console.print(Panel(Columns(names, padding=(0, 3)), title=title, title_align="left",
                            border_style="ok", box=BOX))
    else:
        show_info("No available usernames found.")

    files = f"Results: {config.AVAILABLE_FILE.name}"
    if progress.errors:
        files += f", errors — {config.ERRORS_FILE.name}"
    if not completed:
        files += ". Run the same pattern again to resume."
    show_info(files)
    console.print()
