"""Tests for the vintage store: releases kept as differences."""

import pandas as pd
import pytest

from pyerviss import store

KEY = ["countryname", "yearweek", "indicator", "age"]


def release(**weeks: float) -> pd.DataFrame:
    """Austria's total ILI rate in 2026, as release(W48=3838.6)."""
    rows = [("Austria", f"2026-{w}", "ILIconsultationrate", "total", v) for w, v in weeks.items()]
    df = pd.DataFrame(rows, columns=[*KEY, "value"])
    return df.astype({"value": "float64"})


def as_dict(df: pd.DataFrame) -> dict[str, float | None]:
    return {
        w[5:]: None if pd.isna(v) else v for w, v in zip(df["yearweek"], df["value"], strict=True)
    }


def log_of(releases: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """The log after importing the releases in order."""
    previous, parts = None, []
    for vintage, current in releases.items():
        parts.append(store.changes(previous, current, KEY).assign(vintage=vintage))
        previous = current
    return pd.concat(parts, ignore_index=True)


DEC11 = release(W48=3838.6, W49=4175.5)
DEC18 = release(W48=3838.6, W49=4160.2, W50=3783.7)


def test_first_release_is_stored_in_full():
    assert as_dict(store.changes(None, DEC11, KEY)) == {"W48": 3838.6, "W49": 4175.5}


def test_only_new_and_revised_rows_are_stored():
    assert as_dict(store.changes(DEC11, DEC18, KEY)) == {"W49": 4160.2, "W50": 3783.7}


def test_withdrawn_row_is_stored_empty():
    assert as_dict(store.changes(DEC11, release(W48=3838.6), KEY)) == {"W49": None}


def test_identical_release_has_no_changes():
    out = store.changes(DEC11, DEC11.copy(), KEY)
    assert out.empty
    assert list(out.columns) == [*KEY, "value"]
    assert out["value"].dtype == "float64"


def test_zero_is_not_missing():
    before = release(W48=0, W49=5)
    assert as_dict(store.changes(before, release(W49=0), KEY)) == {"W48": None, "W49": 0.0}


def test_changes_leaves_its_inputs_alone_and_numbers_rows_from_zero():
    previous = DEC11.set_axis([7, 3])
    current = DEC18.set_axis([9, 2, 5])
    out = store.changes(previous, current, KEY)
    assert list(out.index) == [0, 1]
    assert list(store.changes(None, current, KEY).index) == [0, 1, 2]
    pd.testing.assert_frame_equal(previous, DEC11.set_axis([7, 3]))
    pd.testing.assert_frame_equal(current, DEC18.set_axis([9, 2, 5]))


def test_rebuild_returns_each_release():
    log = log_of({"2026-12-11": DEC11, "2026-12-18": DEC18})
    assert as_dict(store.rebuild(log, "2026-12-11")) == {"W48": 3838.6, "W49": 4175.5}
    assert as_dict(store.rebuild(log, "2026-12-18")) == {
        "W48": 3838.6,
        "W49": 4160.2,
        "W50": 3783.7,
    }


def test_withdrawn_then_published_again():
    gone = release(W48=3838.6)
    log = log_of({"2026-12-11": DEC11, "2026-12-18": gone, "2027-01-08": DEC11})
    assert as_dict(store.rebuild(log, "2026-12-18")) == {"W48": 3838.6}
    assert as_dict(store.rebuild(log, "2027-01-08")) == {"W48": 3838.6, "W49": 4175.5}


def test_rebuild_does_not_rely_on_the_log_being_sorted():
    log = log_of({"2026-12-11": DEC11, "2026-12-18": DEC18}).iloc[::-1]
    original = log.copy()
    out = store.rebuild(log, "2026-12-18")
    assert as_dict(out) == {"W48": 3838.6, "W49": 4160.2, "W50": 3783.7}
    assert list(out.columns) == [*KEY, "value"]
    assert list(out.index) == [0, 1, 2]
    pd.testing.assert_frame_equal(log, original)


def test_rebuild_before_the_first_release_is_empty():
    out = store.rebuild(log_of({"2026-12-11": DEC11}), "2026-12-10")
    assert out.empty
    assert list(out.columns) == [*KEY, "value"]
    assert out["value"].dtype == "float64"


def test_year_file():
    assert store.year_file("ILIARIRates.csv", 2026) == "vintages/ILIARIRates/2026.csv"


def test_changes_refuses_repeated_keys():
    repeated = pd.concat([DEC11, DEC11])
    with pytest.raises(pd.errors.MergeError):
        store.changes(DEC11, repeated, KEY)
