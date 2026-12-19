"""
ui.py — весь визуал программы на библиотеке rich.

Здесь только ОТОБРАЖЕНИЕ и ввод. Логики проверки тут нет: main.py решает,
что делать, а ui.py — как это выглядит.

Хотите другую тему — меняйте блок "ТЕМА" ниже: все цвета и значки
программы берутся только оттуда.

Пара слов о rich:
  - console.print("[ok]текст[/]") — печать с цветом по имени стиля из темы;
  - Text("...", style="ok") — то же, но без разметки. Используем его для
    всего, что ввёл пользователь: если в шаблоне окажется "[" — разметка
    rich не сломается;
  - Panel, Table — рамки и таблицы;
  - Live — область экрана, которая перерисовывается на месте.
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

# =============================================================================
# ТЕМА — все цвета и значки в одном месте
# =============================================================================

THEME = Theme({
    "accent": "bold cyan",       # заголовки, баннер, акценты
    "border": "cyan",            # рамки панелей
    "label": "grey70",           # подписи ("Пауза", "Прошло")
    "value": "bold white",       # значения рядом с подписями
    "muted": "grey50",           # второстепенный текст
    "ok": "bold green",          # свободен
    "taken": "red",              # занят
    "invalid": "magenta",        # недопустимый ник
    "warn": "yellow",            # 429, ошибки, предупреждения
    "error": "bold red",         # ошибки ввода
    "found": "bold green",       # найденные ники в списках
    # Стили, которые rich использует для прогресс-бара:
    "bar.back": "grey23",
    "bar.complete": "cyan",
    "bar.finished": "green",
})

BOX = box.ROUNDED  # форма рамок: ROUNDED, SQUARE, HEAVY, DOUBLE...

# Значок, стиль и подпись для каждого результата проверки.
ICONS = {
    Status.AVAILABLE: ("✓", "ok", "свободен"),
    Status.TAKEN: ("✗", "taken", "занят"),
    Status.INVALID: ("⊘", "invalid", "недопустим"),
    Status.ERROR: ("⚠", "warn", "ошибка"),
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

# Одна консоль на всю программу. highlight=False — не раскрашивать
# числа и слова автоматически, только там, где мы сами попросили.
console = Console(theme=THEME, highlight=False)


# =============================================================================
# Сообщения
# =============================================================================

def show_banner() -> None:
    if console.width >= BANNER_WIDTH:
        console.print(Text(BANNER, style="accent"))
    else:
        # Узкое окно — большой баннер "поплывёт", печатаем просто название.
        console.print(Text("USERNAME CHECKER", style="accent"))
    console.print(Text("Проверка свободных коротких ников Discord", style="muted"))
    console.print()


def show_error(message: str) -> None:
    console.print(Text(f"✗ {message}", style="error"))


def show_warning(message: str) -> None:
    console.print(Text(f"{WARN_ICON} {message}", style="warn"))


def show_info(message: str) -> None:
    console.print(Text(message, style="muted"))


# =============================================================================
# Ввод
# =============================================================================

def ask_menu() -> str:
    table = Table(box=None, show_header=False, padding=(0, 2))
    table.add_column(style="accent", justify="right")
    table.add_column()
    table.add_row("1", "Проверить ники по шаблону")
    table.add_row("2", "Проверить свой список (names.txt)")
    table.add_row("3", "Справка по шаблонам")
    table.add_row("0", "Выход")
    console.print(Panel(table, title="Меню", title_align="left",
                        border_style="border", box=BOX, expand=False))
    return Prompt.ask("[accent]Выберите пункт[/]", choices=["1", "2", "3", "0"],
                      show_choices=False, console=console)


def ask_text(question: str, default: str = "") -> str:
    return Prompt.ask(f"[accent]{question}[/]", default=default,
                      show_default=bool(default), console=console).strip()


def confirm(question: str, default: bool) -> bool:
    return Confirm.ask(f"[accent]{question}[/]", default=default, console=console)


def show_pattern_help() -> None:
    table = Table(box=BOX, border_style="border", header_style="accent")
    table.add_column("Символ", justify="center")
    table.add_column("Значение")
    table.add_column("Вариантов", justify="right")
    table.add_row("*", "любая буква a–z", "26")
    table.add_row("C", "любая согласная (заглавная C)", "21")
    table.add_row("V", "любая гласная: a e i o u (заглавная V)", "5")
    table.add_row("a…z", "именно эта буква (строчная)", "1")

    examples = Table(box=None, show_header=False, padding=(0, 2))
    examples.add_column(style="accent")
    examples.add_column()
    examples.add_row("**id", "abid, zoid, … — 676 вариантов")
    examples.add_row("CVCV", "miro, kola, … — 11 025 вариантов")
    examples.add_row("p**z", "paaz … pzzz — 676 вариантов")

    console.print(Panel(
        Group(table, Text(""), Text("Примеры:", style="label"), examples,
              Text(""), Text(f"Длина ника — от 2 до 32 символов. Исключённые буквы "
                             f"убираются из *, C и V, но не из фиксированных букв.",
                             style="muted")),
        title="Язык шаблонов", title_align="left", border_style="border", box=BOX,
        expand=False,
    ))


def show_rejected(rejected: list[tuple[int, str, str]], limit: int = 10) -> None:
    """Показывает строки names.txt, которые не прошли проверку."""
    table = Table(box=BOX, border_style="warn", header_style="warn",
                  title=f"Пропущено строк: {len(rejected)}", title_style="warn")
    table.add_column("Строка", justify="right")
    table.add_column("Ник")
    table.add_column("Причина")
    for line_no, name, reason in rejected[:limit]:
        table.add_row(str(line_no), Text(name), reason)
    if len(rejected) > limit:
        table.add_row("…", f"и ещё {len(rejected) - limit}", "")
    console.print(table)


def show_saved_progress(saved: Progress) -> None:
    console.print(Panel(
        Text.assemble(
            ("Пройдено ", "label"), (f"{saved.position}/{saved.total}", "value"),
            ("   свободно ", "label"), (str(saved.available), "ok"),
            ("   сохранено ", "label"), (saved.updated_at.replace("T", " "), "value"),
        ),
        title="Найдена незавершённая проверка этого шаблона", title_align="left",
        border_style="warn", box=BOX, expand=False,
    ))


# =============================================================================
# Таблица подтверждения
# =============================================================================

def number(n: int) -> str:
    """12345 -> '12 345' (пробел между тысячами читается легче)."""
    return f"{n:,}".replace(",", " ")


def show_confirmation(rows: list[tuple[str, str, str]], examples: list[str]) -> None:
    """
    rows — тройки (подпись, значение, стиль). Стиль — имя из ТЕМЫ
    ("value", "accent", "ok"...), так main.py не зависит от rich.
    examples — примеры ников.
    """
    table = Table(box=BOX, border_style="border", show_header=False,
                  title="Параметры проверки", title_style="accent")
    table.add_column(style="label")
    table.add_column()
    for label, value, style in rows:
        table.add_row(label, Text(value, style=style))
    table.add_row("Примеры", Text("  ".join(examples), style="found") if examples else "—")
    console.print(table)


# =============================================================================
# Живая панель
# =============================================================================

class Dashboard:
    """
    Живая панель во время проверки.

    rich.Live сам перерисовывает её 4 раза в секунду в ОТДЕЛЬНОМ потоке,
    вызывая метод __rich__. А главный поток в это время добавляет новые
    строки в ленту. Чтобы они не мешали друг другу (нельзя читать список,
    пока в него пишут), доступ к ленте защищён замком (Lock): кто первый
    взял замок — тот работает, второй ждёт долю миллисекунды.
    """

    def __init__(self, progress: Progress, checker: Checker, to_check: int,
                 webhook_enabled: bool):
        self.progress = progress
        self.checker = checker
        self.to_check = to_check               # сколько ников надо проверить в этом запуске
        self.webhook_enabled = webhook_enabled

        self.started = time.monotonic()
        self.checked_before = progress.checked  # проверено в прошлых запусках
        self.elapsed_before = progress.elapsed

        self._lock = threading.Lock()
        self._feed: deque[Text] = deque(maxlen=config.FEED_SIZE)  # хранит последние N

    # -- события от main.py / checker / webhook --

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

    # -- отрисовка --

    def __rich__(self) -> Panel:
        p = self.progress
        now = time.monotonic()
        session_time = now - self.started
        done_now = p.checked - self.checked_before        # проверено в ЭТОМ запуске
        total_now = max(self.to_check, done_now)

        # Скорость и оставшееся время — по реальным замерам этого запуска.
        speed = done_now / session_time if session_time > 0 else 0.0
        if speed > 0:
            remaining = format_duration((total_now - done_now) / speed)
        else:
            remaining = "—"
        percent = 100 * done_now / total_now if total_now else 100.0

        # Строка 1: прогресс-бар
        bar = Table.grid(expand=True, padding=(0, 1))
        bar.add_column(ratio=1)
        bar.add_column(justify="right")
        bar.add_row(ProgressBar(total=max(total_now, 1), completed=done_now),
                    Text.assemble((f"{done_now}/{total_now}", "value"),
                                  (f"  {percent:5.1f}%", "accent")))

        # Строка 2: счётчики
        counters = Text.assemble(
            ("✓ свободно ", "ok"), (str(p.available), "value"), "   ",
            ("✗ занято ", "taken"), (str(p.taken), "value"), "   ",
            ("⊘ недопустимо ", "invalid"), (str(p.invalid), "value"), "   ",
            ("⚠ ошибки ", "warn"), (str(p.errors), "value"),
        )

        # Строка 3: скорость и время
        timing = Text.assemble(
            ("Пауза ", "label"), (f"{self.checker.delay:.2f} с", "value"), "   ",
            ("Скорость ", "label"), (f"{speed:.2f}/с", "value"), "   ",
            ("Прошло ", "label"), (format_duration(self.elapsed_before + session_time), "value"),
            "   ", ("Осталось ≈ ", "label"), (remaining, "value"),
        )
        if self.checker.rate_limit_count:
            timing.append(f"   429: {self.checker.rate_limit_count}", style="warn")

        # Строка 4 (только во время долгого ожидания): обратный отсчёт
        waiting = Text("")
        waiting_until = self.checker.waiting_until  # читаем один раз: поток может сбросить
        if waiting_until is not None:
            left = max(0.0, waiting_until - self.checker.clock())
            waiting = Text.assemble(
                ("⏸ ", "warn"), (self.checker.waiting_reason, "warn"),
                ("  — продолжу через ", "label"), (format_duration(left), "value"),
            )

        # Найденные ники: показываем последние, чтобы панель не росла бесконечно
        found = list(p.found)
        shown = found[-40:]
        found_text = Text("  ".join(shown), style="found") if shown else Text("пока нет", style="muted")
        if len(found) > len(shown):
            found_text = Text.assemble((f"…ещё {len(found) - len(shown)}  ", "muted"), found_text)

        with self._lock:
            feed_lines = list(self._feed)
        feed = Group(*feed_lines) if feed_lines else Text("ждём первый ответ…", style="muted")

        subtitle = "Ctrl+C — остановить с сохранением прогресса"
        if self.webhook_enabled:
            subtitle += "  ·  вебхук включён"

        return Panel(
            Group(
                bar, counters, timing, waiting,
                Panel(found_text, title=f"Найдено ({len(found)})", title_align="left",
                      border_style="ok", box=BOX),
                Panel(feed, title="Последние проверки", title_align="left",
                      border_style="muted", box=BOX),
            ),
            title=Text(f" Проверка: {p.source} ", style="accent"),
            subtitle=Text(subtitle, style="muted"),
            border_style="border", box=BOX,
        )


def live(dashboard: Dashboard) -> Live:
    """Live-область для панели. Использовать через with."""
    return Live(dashboard, console=console, refresh_per_second=4)


# =============================================================================
# Итог
# =============================================================================

def show_summary(progress: Progress, completed: bool, max_names: int = 300) -> None:
    console.print()
    status = Text("Проверка завершена", style="ok") if completed else \
        Text("Проверка остановлена — прогресс сохранён", style="warn")

    stats = Table(box=BOX, border_style="border", show_header=False, title=status,
                  min_width=46)
    stats.add_column(style="label")
    stats.add_column(style="value", justify="right")
    stats.add_row("Источник", Text(progress.source))
    stats.add_row("Проверено", str(progress.checked))
    stats.add_row(Text("Свободно", style="ok"), str(progress.available))
    stats.add_row(Text("Занято", style="taken"), str(progress.taken))
    stats.add_row(Text("Недопустимо", style="invalid"), str(progress.invalid))
    stats.add_row(Text("Ошибки", style="warn"), str(progress.errors))
    stats.add_row("Время", format_duration(progress.elapsed))
    console.print(stats)

    if progress.found:
        names = [Text(name, style="found") for name in progress.found[:max_names]]
        title = f"Свободные ники ({len(progress.found)})"
        if len(progress.found) > max_names:
            title += f" — показаны первые {max_names}, все в available.txt"
        console.print(Panel(Columns(names, padding=(0, 3)), title=title, title_align="left",
                            border_style="ok", box=BOX))
    else:
        show_info("Свободных ников не найдено.")

    files = f"Результаты: {config.AVAILABLE_FILE.name}"
    if progress.errors:
        files += f", ошибки — {config.ERRORS_FILE.name}"
    if not completed:
        files += ". Запустите тот же шаблон снова, чтобы продолжить."
    show_info(files)
    console.print()
