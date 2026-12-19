"""
progress.py — сохранение и загрузка прогресса (progress.json).

Главная идея — "позиция" (position). Кандидаты всегда идут в одном и том
же порядке: алфавитном, либо перемешанном с одним и тем же seed. Значит,
чтобы продолжить, достаточно запомнить, СКОЛЬКО кандидатов из этой
последовательности уже пройдено, и при следующем запуске пропустить их.

Важно: позиция считается по ПОЛНОЙ последовательности, включая ники,
которые пропущены как уже проверенные (checked.txt). Иначе позиция
"поехала" бы: checked.txt растёт, и одна и та же позиция указывала бы
на разные ники.
"""

import hashlib
import json
import os
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path

import config
from checker import CheckResult, Status

# Если когда-нибудь поменяется формат файла, старый файл не будет
# прочитан неправильно — он просто будет проигнорирован.
PROGRESS_VERSION = 1


@dataclass
class Progress:
    """Всё, что нужно, чтобы продолжить проверку, плюс накопленная статистика."""

    task_key: str           # "отпечаток" задачи: по нему понимаем, тот же ли шаблон
    source: str             # что показать человеку: "**id" или "names.txt"
    excluded: str = ""      # исключённые буквы, например "qwx"
    seed: int | None = None # seed перемешивания; None — без перемешивания
    position: int = 0       # сколько кандидатов последовательности уже пройдено
    total: int = 0          # длина всей последовательности
    checked: int = 0        # проверено запросами (в этой задаче)
    available: int = 0
    taken: int = 0
    invalid: int = 0
    errors: int = 0
    elapsed: float = 0.0    # секунд работы (суммарно за все запуски)
    found: list[str] = field(default_factory=list)  # найденные свободные ники
    updated_at: str = ""

    def add_result(self, result: CheckResult) -> None:
        """Учитывает результат проверки одного ника в счётчиках."""
        self.checked += 1
        if result.status is Status.AVAILABLE:
            self.available += 1
            self.found.append(result.username)
        elif result.status is Status.TAKEN:
            self.taken += 1
        elif result.status is Status.INVALID:
            self.invalid += 1
        else:
            self.errors += 1


# --- "Отпечатки" задач --------------------------------------------------------
# Две задачи одинаковые, только если у них одна и та же последовательность
# кандидатов. Для шаблона это шаблон + исключённые буквы. Для файла —
# его содержимое (если файл изменили, старая позиция уже не годится).

def pattern_task_key(pattern: str, excluded: set[str]) -> str:
    return f"pattern:{pattern}|exclude:{''.join(sorted(excluded))}"


def names_task_key(names: list[str]) -> str:
    digest = hashlib.sha256("\n".join(names).encode("utf-8")).hexdigest()[:16]
    return f"file:{digest}"


# --- Чтение и запись ----------------------------------------------------------

def save_progress(progress: Progress, path: Path = config.PROGRESS_FILE) -> None:
    """
    Атомарная запись: сначала пишем во временный файл, потом одним действием
    подменяем им старый (os.replace). Если программа упадёт посреди записи,
    испортится только временный файл, а progress.json останется целым.
    """
    path = Path(path)
    progress.updated_at = datetime.now().isoformat(timespec="seconds")
    data = {"version": PROGRESS_VERSION, **asdict(progress)}

    tmp_path = path.with_name(path.name + ".tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)


def load_progress(path: Path = config.PROGRESS_FILE) -> Progress | None:
    """Читает progress.json. Нет файла, он битый или старого формата — None."""
    path = Path(path)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.pop("version", None) != PROGRESS_VERSION:
            return None
        known = {f.name for f in fields(Progress)}
        progress = Progress(**{k: v for k, v in data.items() if k in known})
    except (ValueError, TypeError, OSError):
        return None
    if not isinstance(progress.position, int) or progress.position < 0:
        return None
    return progress


def clear_progress(path: Path = config.PROGRESS_FILE) -> None:
    """Удаляет progress.json (задача полностью завершена)."""
    Path(path).unlink(missing_ok=True)
