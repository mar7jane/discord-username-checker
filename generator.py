"""Pattern parsing and lazy candidate generation."""

import itertools
import math
import random
import string
from collections.abc import Iterable, Iterator
from pathlib import Path

MIN_LENGTH = 2
MAX_LENGTH = 32

LETTERS = string.ascii_lowercase
VOWELS = "aeiou"
CONSONANTS = "".join(c for c in LETTERS if c not in VOWELS)

WILDCARDS = {
    "*": LETTERS,
    "C": CONSONANTS,
    "V": VOWELS,
}


class PatternError(ValueError):
    """Invalid pattern or excluded letters."""


class NamesFileError(ValueError):
    """names.txt is missing, empty or has no valid names."""


def parse_excluded(text: str) -> set[str]:
    letters = set()
    for ch in text.lower():
        if ch in " ,;":
            continue
        if ch not in LETTERS:
            raise PatternError(
                f"«{ch}» — не латинская буква. Исключать можно только буквы a–z."
            )
        letters.add(ch)
    return letters


def parse_pattern(pattern: str, excluded: Iterable[str] = ()) -> list[str]:
    """Return one letter set per position. Exclusions apply to wildcards only."""
    excluded = set(excluded)
    pattern = pattern.strip()

    if not pattern:
        raise PatternError("Шаблон пустой.")
    if not MIN_LENGTH <= len(pattern) <= MAX_LENGTH:
        raise PatternError(
            f"Длина шаблона {len(pattern)}, а Discord разрешает ники "
            f"от {MIN_LENGTH} до {MAX_LENGTH} символов."
        )

    sets = []
    for position, ch in enumerate(pattern, start=1):
        if ch in WILDCARDS:
            options = "".join(c for c in WILDCARDS[ch] if c not in excluded)
            if not options:
                raise PatternError(
                    f"Позиция {position} («{ch}»): после исключения букв "
                    f"не осталось ни одного варианта."
                )
        elif ch in LETTERS:
            options = ch
        elif ch.isascii() and ch.isupper():
            raise PatternError(
                f"Заглавная «{ch}» на позиции {position}: заглавными бывают только "
                f"C (согласная) и V (гласная). Фиксированные буквы пишите строчными."
            )
        else:
            raise PatternError(
                f"Недопустимый символ «{ch}» на позиции {position}. "
                f"Разрешены: * C V и строчные буквы a–z."
            )
        sets.append(options)

    return sets


def count_candidates(sets: list[str]) -> int:
    return math.prod(len(s) for s in sets)


def matches(name: str, sets: list[str]) -> bool:
    return len(name) == len(sets) and all(ch in s for ch, s in zip(name, sets))


def count_remaining(sets: list[str], checked: set[str]) -> int:
    already = sum(1 for name in checked if matches(name, sets))
    return count_candidates(sets) - already


def generate(sets: list[str], skip: set[str] | None = None) -> Iterator[str]:
    for combo in itertools.product(*sets):
        name = "".join(combo)
        if skip is not None and name in skip:
            continue
        yield name


def shuffled(names: Iterable[str], seed: int) -> list[str]:
    """Reproducible shuffle: the same seed gives the same order (used for resume)."""
    result = list(names)
    random.Random(seed).shuffle(result)
    return result


def examples(sets: list[str], n: int = 10, seed: int | None = None) -> list[str]:
    total = count_candidates(sets)
    if total <= n:
        return list(generate(sets))

    rng = random.Random(seed)
    found: set[str] = set()
    while len(found) < n:
        found.add("".join(rng.choice(s) for s in sets))
    return sorted(found)


def validate_name(name: str) -> str | None:
    """Return an error message, or None if the name is valid."""
    if not MIN_LENGTH <= len(name) <= MAX_LENGTH:
        return f"длина {len(name)}, нужно {MIN_LENGTH}–{MAX_LENGTH}"
    bad = sorted({ch for ch in name if ch not in LETTERS})
    if bad:
        return "недопустимые символы: " + " ".join(bad)
    return None


def load_names(path: str | Path) -> tuple[list[str], list[tuple[int, str, str]]]:
    """Return (valid names, rejected as (line number, name, reason))."""
    path = Path(path)
    if not path.is_file():
        raise NamesFileError(f"Файл {path} не найден.")

    # utf-8-sig strips the BOM that Notepad may add.
    lines = path.read_text(encoding="utf-8-sig").splitlines()

    valid: list[str] = []
    seen: set[str] = set()
    rejected: list[tuple[int, str, str]] = []

    for line_no, line in enumerate(lines, start=1):
        name = line.strip().lower()
        if not name or name.startswith("#"):
            continue
        error = validate_name(name)
        if error:
            rejected.append((line_no, name, error))
        elif name not in seen:
            seen.add(name)
            valid.append(name)

    if not valid and not rejected:
        raise NamesFileError(f"Файл {path} пустой.")
    if not valid:
        raise NamesFileError(f"В файле {path} нет ни одного валидного ника.")

    return valid, rejected
