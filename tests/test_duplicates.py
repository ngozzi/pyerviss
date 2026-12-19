"""Tests for dropping ECDC's repeated rows."""

from io import StringIO

import pandas as pd
import pytest

from pyerviss.duplicates import drop_duplicate_rows, has_duplicate_rows, row_key
from pyerviss.exceptions import DataFetchError, DuplicateRowsError

HEADER = "survtype,countryname,yearweek,indicator,age,value\n"


def rates(*rows: tuple[str, str, float]) -> pd.DataFrame:
    """Italy ILI rows from (week, age, value)."""
    text = HEADER + "".join(f"s,Italy,{w},ILIconsultationrate,{a},{v}\n" for w, a, v in rows)
    df = pd.read_csv(StringIO(text), dtype=str, keep_default_na=False, na_values=[""])
    df["value"] = df["value"].astype("float64")
    return df


PREVIOUS = rates(("2026-W48", "total", 10), ("2026-W49", "total", 20))
# As ECDC published it on 2026-12-18: the previous release's rows, then the new release's
# (W49 revised from 20 to 25, W50 added)
DOUBLED = pd.concat(
    [
        PREVIOUS,
        rates(("2026-W48", "total", 10), ("2026-W49", "total", 25), ("2026-W50", "total", 30)),
    ],
    ignore_index=True,
)


def triples(df: pd.DataFrame) -> list[tuple[str, str, float]]:
    return list(df[["yearweek", "age", "value"]].itertuples(index=False, name=None))


def test_row_key_leaves_out_survtype_and_value():
    assert row_key(PREVIOUS) == ["countryname", "yearweek", "indicator", "age"]


def test_unique_rows_are_returned_as_is():
    assert drop_duplicate_rows(PREVIOUS) is PREVIOUS
    assert not has_duplicate_rows(PREVIOUS)


def test_identical_copies_are_kept_once_without_previous():
    df = pd.concat([PREVIOUS, PREVIOUS], ignore_index=True)
    with pytest.warns(UserWarning, match="2 repeated rows"):
        out = drop_duplicate_rows(df)
    assert triples(out) == triples(PREVIOUS)


def test_revised_value_wins_over_previous_release():
    assert has_duplicate_rows(DOUBLED)
    with pytest.warns(UserWarning, match="2 repeated rows.*1 identical.*1 keys took the revised"):
        out = drop_duplicate_rows(DOUBLED, PREVIOUS)
    assert sorted(triples(out)) == [
        ("2026-W48", "total", 10),
        ("2026-W49", "total", 25),
        ("2026-W50", "total", 30),
    ]


def test_order_of_the_copies_does_not_matter():
    reversed_rows = DOUBLED.iloc[::-1].reset_index(drop=True)
    with pytest.warns(UserWarning):
        out = drop_duplicate_rows(reversed_rows, PREVIOUS)
    assert sorted(triples(out))[1] == ("2026-W49", "total", 25)


@pytest.mark.parametrize(
    "previous, message",
    [
        (None, "no previous release"),
        # Neither value is the previous one
        (rates(("2026-W49", "total", 99)), "can't be resolved"),
        # Key missing from the previous release
        (rates(("2026-W48", "total", 10)), "can't be resolved"),
    ],
)
def test_unresolvable_conflicts_raise(previous, message):
    with pytest.raises(DuplicateRowsError, match=message):
        drop_duplicate_rows(DOUBLED, previous)


def test_three_values_for_a_key_raise():
    df = pd.concat([DOUBLED, rates(("2026-W49", "total", 26))], ignore_index=True)
    with pytest.raises(DuplicateRowsError, match="can't be resolved"):
        drop_duplicate_rows(df, PREVIOUS)


def test_error_is_a_fetch_error():
    assert issubclass(DuplicateRowsError, DataFetchError)
