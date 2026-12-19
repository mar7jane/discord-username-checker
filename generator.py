"""
generator.py — превращает шаблон ника в список кандидатов.

Как это работает (на примере шаблона "C*d"):
    1. Каждый символ шаблона превращается в "набор букв":
           'C' -> "bcdfg...z"  (21 согласная)
           '*' -> "abc...z"    (26 букв)
           'd' -> "d"          (фиксированная буква — набор из одной буквы)
    2. Количество кандидатов = произведение размеров наборов: 21 * 26 * 1 = 546.
       Считаем ДО генерации — это мгновенно, даже для миллиардов вариантов.
    3. Все сочетания перебирает itertools.product. Он ленивый: выдаёт
       по одному варианту за раз и не хранит их все в памяти.
"""

import itertools
import math
import random
import string
from collections.abc import Iterable, Iterator
from pathlib import Path

# --- Правила Discord и алфавит ------------------------------------------------

MIN_LENGTH = 2   # Discord не разрешает ники короче 2 символов
MAX_LENGTH = 32  # и длиннее 32

LETTERS = string.ascii_lowercase                          # "abcdefghijklmnopqrstuvwxyz"
VOWELS = "aeiou"                                          # 5 гласных
CONSONANTS = "".join(c for c in LETTERS if c not in VOWELS)  # 21 согласная (y — согласная)

# Символы-"джокеры" шаблона и наборы букв, которые они означают.
WILDCARDS = {
    "*": LETTERS,
    "C": CONSONANTS,
    "V": VOWELS,
}


# --- Ошибки -------------------------------------------------------------------
# Свои классы ошибок нужны, чтобы main.py мог отличить "пользователь ввёл
# неверный шаблон" (показать понятное сообщение и спросить снова) от
# настоящего бага в программе (который лучше не прятать).

class PatternError(ValueError):
    """Неверный шаблон или неверный список исключённых букв."""


class NamesFileError(ValueError):
    """Проблема с файлом names.txt (нет файла, пустой, нет валидных ников)."""


# --- Разбор ввода -------------------------------------------------------------

def parse_excluded(text: str) -> set[str]:
    """
    Разбирает строку исключённых букв: "qxw", "q, x, w", "Q X W" -> {'q', 'x', 'w'}.
    Пробелы, запятые и точки с запятой игнорируются.
    """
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
    """
    Превращает шаблон в список наборов букв — по одному набору на позицию.

        parse_pattern("Vd")  ->  ["aeiou", "d"]

    Исключённые буквы убираются только из джокеров (*, C, V).
    Фиксированную букву пользователь написал сам и явно — её не трогаем.
    """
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
            # Частая ошибка: "ABC" вместо "abc". Подскажем, в чём дело.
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


# --- Подсчёт и генерация ------------------------------------------------------

def count_candidates(sets: list[str]) -> int:
    """Сколько всего ников даёт шаблон: произведение размеров наборов."""
    return math.prod(len(s) for s in sets)


def matches(name: str, sets: list[str]) -> bool:
    """Подходит ли ник под шаблон (нужно, чтобы посчитать уже проверенные)."""
    return len(name) == len(sets) and all(ch in s for ch, s in zip(name, sets))


def count_remaining(sets: list[str], checked: set[str]) -> int:
    """
    Сколько кандидатов осталось проверить, если ники из `checked` пропускаются.
    Перебираем проверенные ники (их обычно мало), а не все кандидаты (их много).
    """
    already = sum(1 for name in checked if matches(name, sets))
    return count_candidates(sets) - already


def generate(sets: list[str], skip: set[str] | None = None) -> Iterator[str]:
    """
    Лениво выдаёт ники по одному, в алфавитном порядке.
    Ники из `skip` (уже проверенные) пропускаются.

    Это генератор (в теле есть yield): вызов generate(...) ничего не вычисляет
    сразу, а каждое next() / шаг цикла for выдаёт следующий ник.
    """
    for combo in itertools.product(*sets):  # combo — кортеж букв, например ('a', 'b')
        name = "".join(combo)
        if skip is not None and name in skip:
            continue
        yield name


def shuffled(names: Iterable[str], seed: int) -> list[str]:
    """
    Перемешивает ники. Для этого их приходится загрузить в память списком,
    поэтому перемешивание годится только для разумного количества кандидатов.

    seed ("зерно") делает перемешивание воспроизводимым: с тем же seed порядок
    будет тем же. Это пригодится для продолжения прерванной проверки.
    """
    result = list(names)
    random.Random(seed).shuffle(result)
    return result


def examples(sets: list[str], n: int = 10, seed: int | None = None) -> list[str]:
    """
    До n случайных (неповторяющихся) примеров ников для таблицы подтверждения.
    Строим ник случайным выбором буквы на каждой позиции — все кандидаты
    генерировать не нужно.
    """
    total = count_candidates(sets)
    if total <= n:
        return list(generate(sets))

    rng = random.Random(seed)
    found: set[str] = set()
    while len(found) < n:
        found.add("".join(rng.choice(s) for s in sets))
    return sorted(found)


# --- Список ников из файла ----------------------------------------------------

def validate_name(name: str) -> str | None:
    """Возвращает текст ошибки, если ник невалиден, иначе None."""
    if not MIN_LENGTH <= len(name) <= MAX_LENGTH:
        return f"длина {len(name)}, нужно {MIN_LENGTH}–{MAX_LENGTH}"
    bad = sorted({ch for ch in name if ch not in LETTERS})
    if bad:
        return "недопустимые символы: " + " ".join(bad)
    return None


def load_names(path: str | Path) -> tuple[list[str], list[tuple[int, str, str]]]:
    """
    Читает ники из файла (по одному на строку).

    Возвращает (валидные_ники, отклонённые), где отклонённые — список
    (номер_строки, ник, причина), чтобы показать пользователю, что не так.

    - пустые строки и строки, начинающиеся с #, пропускаются;
    - ник приводится к нижнему регистру (в Discord ники всё равно строчные);
    - повторы убираются, порядок сохраняется.
    """
    path = Path(path)
    if not path.is_file():
        raise NamesFileError(f"Файл {path} не найден.")

    # utf-8-sig: Блокнот Windows иногда пишет в начало файла невидимый
    # символ BOM — эта кодировка его аккуратно отбрасывает.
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
