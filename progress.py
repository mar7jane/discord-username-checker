"""
Save and load progress.json.

`position` counts items of the FULL candidate sequence, including names skipped
because they are already in checked.txt. Otherwise the same position would
point at different names as checked.txt grows.
"""

import hashlib
import json
import os
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path

import config
from checker import CheckResult, Status

PROGRESS_VERSION = 1


@dataclass
class Progress:
    task_key: str
    source: str
    excluded: str = ""
    seed: int | None = None
    position: int = 0
    total: int = 0
    checked: int = 0
    available: int = 0
    taken: int = 0
    invalid: int = 0
    errors: int = 0
    elapsed: float = 0.0
    found: list[str] = field(default_factory=list)
    updated_at: str = ""

    def add_result(self, result: CheckResult) -> None:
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


# Two tasks match only if they produce the same candidate sequence.

def pattern_task_key(pattern: str, excluded: set[str]) -> str:
    return f"pattern:{pattern}|exclude:{''.join(sorted(excluded))}"


def names_task_key(names: list[str]) -> str:
    digest = hashlib.sha256("\n".join(names).encode("utf-8")).hexdigest()[:16]
    return f"file:{digest}"


def save_progress(progress: Progress, path: Path = config.PROGRESS_FILE) -> None:
    """Atomic write: a crash mid-write never corrupts progress.json."""
    path = Path(path)
    progress.updated_at = datetime.now().isoformat(timespec="seconds")
    data = {"version": PROGRESS_VERSION, **asdict(progress)}

    tmp_path = path.with_name(path.name + ".tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)


def load_progress(path: Path = config.PROGRESS_FILE) -> Progress | None:
    """Return None if the file is missing, corrupt or from another version."""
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
    Path(path).unlink(missing_ok=True)
