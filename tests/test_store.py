"""Tests for the vintage store: releases kept as differences."""

from datetime import date

import pandas as pd
import pytest
import responses

from pyerviss import data_loader, store
from pyerviss.exceptions import DataFetchError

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


# --- reading releases -------------------------------------------------------

ILI = "ILIARIRates.csv"
LOG = {
    "2024-11-01": release(W44=10),
    "2024-11-08": release(W44=11, W45=20),
    "2025-01-10": release(W44=12, W45=20),
    # Nothing changed in the first release of 2026: that year has no file
    "2026-01-09": release(W44=12, W45=20),
}


class FakeRepo:
    """The repository's store as fetch_file serves it, with an optional cached copy of a
    file that is only updated by ``force_refresh``."""

    def __init__(self, folder):
        self.folder = folder
        self.cached = {}
        self.fetched = []
        log = log_of(LOG)
        for year, rows in log.groupby(log["vintage"].str[:4]):
            path = folder / store.year_file(ILI, int(year))
            path.parent.mkdir(parents=True, exist_ok=True)
            rows.to_csv(path, index=False)
        added = log["vintage"].value_counts()
        releases = pd.DataFrame(
            [(ILI, v, "commit", "blob", "ok", added.get(v, 0), "") for v in LOG],
            columns=store.RELEASE_COLUMNS,
        )
        releases.to_csv(folder / store.RELEASES_FILE, index=False)

    def fetch_file(self, name, force_refresh=False):
        self.fetched.append((name, force_refresh))
        if force_refresh:
            self.cached.pop(name, None)
        path = self.folder / name
        if name in self.cached:
            path = self.folder / "stale.csv"
            path.write_text(self.cached[name])
        return path


@pytest.fixture
def repo(tmp_path, monkeypatch) -> FakeRepo:
    repo = FakeRepo(tmp_path)
    monkeypatch.setattr(store, "fetch_file", repo.fetch_file)
    return repo


def test_load_release(repo):
    assert store.release_dates(ILI) == [date.fromisoformat(v) for v in LOG]
    assert store.release_dates("SARIRates.csv") == []
    for vintage, expected in LOG.items():
        out = store.load_release(ILI, date.fromisoformat(vintage))
        assert as_dict(out) == as_dict(expected)
        assert list(out.columns) == [*KEY, "value", "vintage"]
        assert (out["vintage"] == pd.Timestamp(vintage)).all()


def test_load_release_for_some_countries(repo):
    name = store.year_file(ILI, 2024)
    vintage = date(2024, 11, 8)
    austria = store.load_release(ILI, vintage, countries=["Austria"])
    pd.testing.assert_frame_equal(austria, store.load_release(ILI, vintage))
    none = store.load_release(ILI, vintage, countries=["Italy"])
    assert none.empty
    pd.testing.assert_series_equal(none.dtypes, austria.dtypes)

    # An outdated log is noticed even if the countries asked for have no rows in it
    path = repo.folder / name
    path.write_text("".join(path.read_text().splitlines(keepends=True)[:-1]))
    with pytest.raises(DataFetchError, match="doesn't match the list of releases"):
        store.load_release(ILI, vintage, countries=["Italy"])


def test_load_release_returns_independent_copies(repo):
    first = store.load_release(ILI, date(2024, 11, 8))
    first["value"] = -1.0
    assert as_dict(store.load_release(ILI, date(2024, 11, 8))) == {"W44": 11, "W45": 20}


def test_only_needed_years_are_read(repo):
    store.load_release(ILI, date(2024, 11, 8))
    assert repo.fetched == [
        (store.RELEASES_FILE, False),
        (store.year_file(ILI, 2024), False),
    ]


def test_stale_year_file_is_refreshed(repo):
    name = store.year_file(ILI, 2024)
    current = (repo.folder / name).read_text()
    repo.cached[name] = "".join(
        line for line in current.splitlines(keepends=True) if "2024-11-08" not in line
    )
    # The release it has is served without another download
    assert as_dict(store.load_release(ILI, date(2024, 11, 1))) == {"W44": 10}
    assert (name, True) not in repo.fetched
    assert as_dict(store.load_release(ILI, date(2024, 11, 8))) == {"W44": 11, "W45": 20}
    assert (name, True) in repo.fetched


def test_year_file_from_before_a_rebuild_is_refreshed(repo):
    # Same number of rows in the year, but W45 was then part of the first release
    name = store.year_file(ILI, 2024)
    path = repo.folder / name
    before = path.read_text().replace("20.0,2024-11-08", "20.0,2024-11-01")
    assert before != path.read_text()
    repo.cached[name] = before
    assert as_dict(store.load_release(ILI, date(2024, 11, 8))) == {"W44": 11, "W45": 20}
    assert (name, True) in repo.fetched

    path.write_text(before)
    with pytest.raises(DataFetchError, match="could not be refreshed"):
        store.load_release(ILI, date(2024, 11, 8))


def test_year_file_still_stale_raises(repo):
    path = repo.folder / store.year_file(ILI, 2024)
    path.write_text("".join(path.read_text().splitlines(keepends=True)[:-1]))
    with pytest.raises(DataFetchError, match="again in a few minutes"):
        store.load_release(ILI, date(2024, 11, 8))


@responses.activate
def test_year_file_not_published_yet(repo, monkeypatch):
    # First release of a new year: listed before the server has its file
    with (repo.folder / store.RELEASES_FILE).open("a") as f:
        f.write(f"{ILI},2027-01-08,commit,blob,ok,1,\n")
    monkeypatch.setattr(store, "fetch_file", data_loader.fetch_file)
    new = data_loader.DEFAULT_DATA_URL + store.year_file(ILI, 2027)
    responses.get(new, status=404)
    for name in [store.RELEASES_FILE, store.year_file(ILI, 2024), store.year_file(ILI, 2025)]:
        responses.get(data_loader.DEFAULT_DATA_URL + name, body=(repo.folder / name).read_text())

    with pytest.raises(DataFetchError, match="again in a few minutes"):
        store.load_release(ILI, date(2027, 1, 8))
    assert as_dict(store.load_release(ILI, date(2026, 1, 9))) == {"W44": 12, "W45": 20}

    # Other errors are reported as they are
    responses.replace(responses.GET, new, status=500)
    with pytest.raises(DataFetchError, match="Could not download.*500"):
        store.load_release(ILI, date(2027, 1, 8))


def test_unreadable_release_list_suggests_clear_cache(repo):
    (repo.folder / store.RELEASES_FILE).write_text("not,the\nrelease,list\n")
    with pytest.raises(DataFetchError, match="clear_cache"):
        store.release_dates(ILI)
