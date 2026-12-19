"""Tests for generator.py. Run from the project root: python tests/test_generator.py"""

import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from generator import (  # noqa: E402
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


def expect_error(error_class, func, *args):
    try:
        func(*args)
    except error_class:
        return
    raise AssertionError(f"{func.__name__}{args} должна была выбросить {error_class.__name__}")


def test_cv():
    sets = parse_pattern("CV")
    assert count_candidates(sets) == 21 * 5 == 105
    names = list(generate(sets))
    assert len(names) == 105
    assert len(set(names)) == 105
    assert names[0] == "ba"
    assert names[-1] == "zu"
    assert "mo" in names and "ab" not in names


def test_star_star_id():
    sets = parse_pattern("**id")
    assert count_candidates(sets) == 26 * 26 == 676
    names = list(generate(sets))
    assert len(names) == 676
    assert "abid" in names and "zoid" in names
    assert all(n.endswith("id") and len(n) == 4 for n in names)


def test_star_id_with_exclusions():
    excluded = parse_excluded("q, X w")
    assert excluded == {"q", "x", "w"}
    sets = parse_pattern("*id", excluded)
    assert count_candidates(sets) == 23
    names = list(generate(sets))
    assert len(names) == 23
    assert "aid" in names
    assert "qid" not in names and "xid" not in names and "wid" not in names


def test_fixed_letter_not_excluded():
    sets = parse_pattern("q*", {"q"})
    assert sets[0] == "q"
    assert count_candidates(sets) == 25


def test_invalid_patterns():
    expect_error(PatternError, parse_pattern, "")
    expect_error(PatternError, parse_pattern, "a")
    expect_error(PatternError, parse_pattern, "*" * 33)
    expect_error(PatternError, parse_pattern, "ab1")
    expect_error(PatternError, parse_pattern, "A*")
    expect_error(PatternError, parse_pattern, "аб")         # Cyrillic
    expect_error(PatternError, parse_pattern, "Vb", set("aeiou"))
    expect_error(PatternError, parse_excluded, "q1")
    # Lowercase c and v are plain letters, not wildcards.
    assert parse_pattern("cv") == ["c", "v"]


def test_lazy_generation():
    sets = parse_pattern("******")         # ~309 million candidates
    assert count_candidates(sets) == 26 ** 6
    gen = generate(sets)
    assert isinstance(gen, types.GeneratorType)
    assert [next(gen), next(gen), next(gen)] == ["aaaaaa", "aaaaab", "aaaaac"]


def test_skip_checked():
    sets = parse_pattern("*id")
    checked = {"aid", "bid", "zzzz"}
    assert count_remaining(sets, checked) == 24
    names = list(generate(sets, skip=checked))
    assert len(names) == 24 and "aid" not in names and names[0] == "cid"


def test_shuffle_and_examples():
    sets = parse_pattern("*id")
    a = shuffled(generate(sets), seed=42)
    b = shuffled(generate(sets), seed=42)
    assert a == b
    assert sorted(a) == list(generate(sets))

    ex = examples(parse_pattern("**id"), n=10, seed=1)
    assert len(ex) == 10 and len(set(ex)) == 10
    assert all(n.endswith("id") for n in ex)
    assert len(examples(parse_pattern("Vd"))) == 5


def test_load_names():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "names.txt"
        # BOM, comment, blank line, duplicate, uppercase, invalid names
        path.write_text(
            "﻿Abc\n# комментарий\n\nabc\nxyz\na\nab_c\n  qq  \n",
            encoding="utf-8",
        )
        valid, rejected = load_names(path)
        assert valid == ["abc", "xyz", "qq"]
        assert [r[1] for r in rejected] == ["a", "ab_c"]
        assert rejected[0][0] == 6

        path.write_text("\n  \n# только комментарий\n", encoding="utf-8")
        expect_error(NamesFileError, load_names, path)

        path.write_text("a\n1234\n", encoding="utf-8")
        expect_error(NamesFileError, load_names, path)

    expect_error(NamesFileError, load_names, "no_such_file.txt")


if __name__ == "__main__":
    tests = [f for name, f in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
        # Plain "OK": a redirected Windows console (cp1251) can't print ✓.
        print(f"  OK  {test.__name__}")
    print(f"Все тесты пройдены ({len(tests)}).")
