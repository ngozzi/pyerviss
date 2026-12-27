"""Tests for the table of values by reporting delay, on a store of small fake releases."""

from datetime import date

import pandas as pd
import pytest
from import_vintages import import_vintages

import pyerviss as pv
from pyerviss import api, store, vintages
from pyerviss.exceptions import DataNotFoundError, InvalidParameterError
from tests.test_import_vintages import FakeSession
from tests.test_vintages import RATE_HEADER, VIROLOGY_HEADER, frame, rates, virology

ILI = "ILIconsultationrate"
# Fridays. 2024-10-25 is skipped. W40 ends 2024-10-06, W41 ends 2024-10-13.
SNAPSHOTS = {
    "2024-10-11_ILIARIRates.csv": rates(("Italy", "2024-W40", ILI, "total", 80)),
    "2024-10-18_ILIARIRates.csv": rates(
        ("Italy", "2024-W40", ILI, "total", 90),
        ("Italy", "2024-W41", ILI, "total", 110),
        ("Spain", "2024-W40", ILI, "total", 50),
    ),
    "2024-11-01_ILIARIRates.csv": rates(
        ("Italy", "2024-W40", ILI, "total", 100),
        ("Italy", "2024-W41", ILI, "total", 100),
        ("Spain", "2024-W40", ILI, "total", 50),
    ),
}

PRIMARY_CARE = "sentinelTestsDetectionsPositivity.csv"
HOSPITAL = "SARITestsDetectionsPositivity.csv"
# 999 is in no release, so a value taken from the mirror shows
MIRROR = {
    "ILIARIRates.csv": rates(
        *[
            (country, week, ILI, "total", 999)
            for country in ["France", "Italy", "Spain"]
            for week in ["2024-W40", "2024-W41"]
        ]
    ),
    "SARIRates.csv": RATE_HEADER,
    PRIMARY_CARE: VIROLOGY_HEADER,
    HOSPITAL: VIROLOGY_HEADER,
}


@pytest.fixture(autouse=True)
def publish(tmp_path, monkeypatch):
    """SNAPSHOTS imported into the store. Call it with other files to replace them."""

    def publish(files, decisions=None):
        folder = tmp_path / f"data{len(list(tmp_path.glob('data*')))}"
        folder.mkdir()
        session = FakeSession()
        session.publish(files)
        assert import_vintages(folder, session, decisions=decisions).errors == []
        monkeypatch.setattr(store, "fetch_file", lambda name, force_refresh=False: folder / name)

    def load_csv(file_name: str) -> pd.DataFrame:
        return frame(MIRROR[file_name])

    publish(SNAPSHOTS)
    monkeypatch.setattr(vintages, "load_csv", load_csv)
    monkeypatch.setattr(api, "load_csv", load_csv)
    return publish


@pytest.fixture
def releases_read(monkeypatch):
    """Dates of the releases loaded during the test."""
    read: list[date] = []
    load_release = store.load_release

    def record(file_name: str, vintage: date) -> pd.DataFrame:
        read.append(vintage)
        return load_release(file_name, vintage)

    monkeypatch.setattr(store, "load_release", record)
    return read


def cells(tri: pd.DataFrame, country: str) -> list[tuple]:
    rows = tri[tri["country"] == country]
    return [
        (w, d, None if pd.isna(v) else v)
        for w, d, v in rows[["year_week", "delay", "value"]].itertuples(index=False)
    ]


def triangle(**kwargs) -> pd.DataFrame:
    return pv.get_triangle("ili", **{"start": "2024-W40", "end": "2024-W41", **kwargs})


# --- the table --------------------------------------------------------------


def test_values_by_delay_with_skipped_release():
    tri = triangle()
    assert list(tri.columns) == [*api.COLUMNS, "vintage", "delay"]
    assert tri["delay"].dtype == "int64"
    assert cells(tri, "Italy") == [
        ("2024-W40", 0, 80),
        ("2024-W40", 1, 90),
        ("2024-W40", 3, 100),
        ("2024-W41", 0, 110),
        ("2024-W41", 2, 100),
    ]


def test_unreported_is_an_empty_value_and_never_reported_has_no_rows():
    tri = triangle()
    assert cells(tri, "Spain") == [
        ("2024-W40", 0, None),
        ("2024-W40", 1, 50),
        ("2024-W40", 3, 50),
    ]
    assert tri[["country_code", "date", "unit", "vintage"]].notna().all().all()


def test_country_in_no_release_gives_an_empty_table():
    tri = triangle(countries="France")
    assert tri.empty
    assert list(tri.columns) == [*api.COLUMNS, "vintage", "delay"]
    assert tri["delay"].dtype == "int64"


def test_later_release_in_a_delay_counts(publish):
    extra = {"2024-10-15_ILIARIRates.csv": rates(("Italy", "2024-W40", ILI, "total", 85))}
    publish({**SNAPSHOTS, **extra})
    tri = triangle(end="2024-W40", countries="Italy")
    assert cells(tri, "Italy") == [("2024-W40", 0, 80), ("2024-W40", 1, 90), ("2024-W40", 3, 100)]
    assert tri["vintage"][1] == pd.Timestamp("2024-10-18")


def test_two_releases_same_delay(publish, releases_read):
    extra = {"2024-10-12_ILIARIRates.csv": rates(("Italy", "2024-W40", ILI, "total", 82))}
    publish({**SNAPSHOTS, **extra})
    tri = triangle(end="2024-W40", countries="Italy", max_delay=0)
    assert cells(tri, "Italy") == [("2024-W40", 0, 82)]
    assert tri["vintage"].tolist() == [pd.Timestamp("2024-10-12")]
    # The release it replaces can't contribute
    assert releases_read == [date(2024, 10, 12)]


def test_withdrawn_value_is_unreported(publish):
    last = rates(("Italy", "2024-W40", ILI, "total", 100), ("Spain", "2024-W40", ILI, "total", 50))
    publish(
        {**SNAPSHOTS, "2024-11-01_ILIARIRates.csv": last},
        {("ILIARIRates.csv", "2024-11-01"): ("accepted", "small test file")},
    )
    assert cells(triangle(start="2024-W41"), "Italy") == [
        ("2024-W41", 0, 110),
        ("2024-W41", 2, None),
    ]


def test_age_groups_are_filtered_and_in_order(publish):
    ages = ["total", "65+", "5-14", "0-4"]
    publish(
        {"2024-10-11_ILIARIRates.csv": rates(*[("Italy", "2024-W40", ILI, a, 1) for a in ages])}
    )
    assert triangle()["age"].tolist() == ["0-4", "5-14", "65+", "total"]
    assert triangle(age_groups=["total", "0-4"])["age"].tolist() == ["0-4", "total"]


# --- weeks and releases read ------------------------------------------------


def test_max_delay_limits_rows_and_releases_read(releases_read):
    tri = triangle(end="2024-W40", max_delay=1)
    assert set(tri["delay"]) == {0, 1}
    assert releases_read == [date(2024, 10, 11), date(2024, 10, 18)]


def test_open_end():
    pd.testing.assert_frame_equal(triangle(end=None), triangle())


def test_week_first_reported_after_max_delay_has_no_rows():
    # Spain's W40 first has a value at delay 1
    assert triangle(countries="Spain", max_delay=0).empty


def test_seasons_apart_skip_the_releases_between(publish, releases_read):
    files = {
        f"{day}_ILIARIRates.csv": rates(("Italy", "2023-W40", ILI, "total", 1))
        for day in ["2023-10-13", "2024-10-11", "2025-10-10"]
    }
    publish(files)
    pv.get_triangle("ili", season=["2023/24", "2025/26"], max_delay=0)
    assert releases_read == [date(2023, 10, 13), date(2025, 10, 10)]


def test_delay_across_new_year(publish):
    publish(
        {
            f"{day}_ILIARIRates.csv": rates(("Italy", "2024-W52", ILI, "total", value))
            for day, value in [("2025-01-03", 10), ("2025-01-10", 20)]
        }
    )
    tri = triangle(start="2024-W52", end="2025-W01")
    assert cells(tri, "Italy") == [("2024-W52", 0, 10), ("2024-W52", 1, 20)]


# --- positivity -------------------------------------------------------------


def test_positivity_settings_have_their_own_releases(publish):
    week = virology(
        ("Italy", "2024-W40", "tests", 50),
        ("Italy", "2024-W40", "detections", 5),
        ("Italy", "2024-W40", "positivity", 10),
    )
    publish(
        {
            f"2024-10-11_{PRIMARY_CARE}": week,
            f"2024-10-18_{PRIMARY_CARE}": week,
            f"2024-10-18_{HOSPITAL}": week,
        }
    )
    tri = pv.get_triangle("positivity", start="2024-W40")
    assert list(tri.columns) == [*api.POSITIVITY_COLUMNS, "vintage", "delay"]
    assert tri[["setting", "delay"]].values.tolist() == [
        ["hospital", 1],
        ["primary care", 0],
        ["primary care", 1],
    ]
    assert tri[["value", "tests", "detections"]].drop_duplicates().values.tolist() == [[10, 50, 5]]
    assert pv.get_triangle("positivity", start="2024-W40", pathogen="rsv").empty
    primary = pv.get_triangle("positivity", start="2024-W40", setting="primary care")
    assert set(primary["setting"]) == {"primary care"}


def test_positivity_country_is_checked_for_the_requested_pathogens(releases_read, monkeypatch):
    week = virology(("Italy", "2024-W40", "positivity", 10))
    monkeypatch.setitem(MIRROR, PRIMARY_CARE, week)
    query = {"start": "2024-W40", "countries": "Italy"}
    with pytest.raises(DataNotFoundError, match="Italy has no positivity data"):
        pv.get_triangle("positivity", pathogen="rsv", **query)
    # Italy has influenza data, but nothing was released
    with pytest.raises(DataNotFoundError, match="No release"):
        pv.get_triangle("positivity", pathogen="influenza", **query)
    assert releases_read == []


# --- errors -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("indicator", "kwargs", "match"),
    [
        ("ili", {}, "season or start"),
        ("ili", {"end": "2024-W41"}, "season or start"),
        ("ili", {"start": "2024-W40", "pathogen": "rsv"}, "pathogen"),
        ("ili", {"start": "2024-W40", "setting": "hospital"}, "setting"),
        ("positivity", {"start": "2024-W40", "age_groups": "total"}, "age_groups"),
        ("ili", {"start": "2024-W40", "max_delay": -1}, "max_delay"),
        ("ili", {"start": "2024-W40", "max_delay": 1.5}, "max_delay"),
    ],
)
def test_invalid_arguments(indicator, kwargs, match):
    with pytest.raises(InvalidParameterError, match=match):
        pv.get_triangle(indicator, **kwargs)


@pytest.mark.parametrize("weeks", [{"season": "2020/21"}, {"start": "9999-W52"}])
def test_no_release_for_the_weeks(weeks):
    with pytest.raises(DataNotFoundError, match="2024-10-11"):
        pv.get_triangle("ili", **weeks)


def test_country_without_data_fails_before_reading_releases(releases_read):
    with pytest.raises(DataNotFoundError, match="Norway"):
        triangle(countries="Norway")
    with pytest.raises(InvalidParameterError, match="Itly"):
        triangle(countries="Itly")
    assert releases_read == []
