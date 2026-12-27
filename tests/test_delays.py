"""Tests for reporting delays: the table and its summary, on a store of small fake releases."""

from datetime import date

import pandas as pd
import pytest
from import_vintages import import_vintages

import pyerviss as pv
from pyerviss import api, delays, store, vintages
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

    def record(file_name: str, vintage: date, **kwargs) -> pd.DataFrame:
        read.append(vintage)
        return load_release(file_name, vintage, **kwargs)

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
    ages = ["total", "65+", "15-64", "5-14", "0-4"]
    publish(
        {"2024-10-11_ILIARIRates.csv": rates(*[("Italy", "2024-W40", ILI, a, 1) for a in ages])}
    )
    assert triangle()["age"].tolist() == ["0-4", "5-14", "15-64", "65+", "total"]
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


def test_delay_counts_seven_day_weeks(publish):
    publish({"2024-11-22_ILIARIRates.csv": rates(("Italy", "2024-W40", ILI, "total", 80))})
    assert cells(triangle(), "Italy") == [("2024-W40", 6, 80)]


def test_release_on_the_sunday_ending_the_week_is_delay_0(publish):
    publish({"2024-10-06_ILIARIRates.csv": rates(("Italy", "2024-W40", ILI, "total", 80))})
    assert cells(triangle(), "Italy") == [("2024-W40", 0, 80)]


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


def test_tests_published_without_a_positivity_are_kept(publish):
    first = virology(
        ("Italy", "2024-W40", "tests", 42),
        ("Italy", "2024-W40", "detections", 3),
        ("Spain", "2024-W40", "tests", 0),
        ("France", "2024-W40", "tests", 7),
    )
    second = virology(
        ("Italy", "2024-W40", "tests", 50),
        ("Italy", "2024-W40", "detections", 5),
        ("Italy", "2024-W40", "positivity", 10),
        ("Spain", "2024-W40", "tests", 20),
        ("Spain", "2024-W40", "detections", 1),
        ("Spain", "2024-W40", "positivity", 5),
        ("France", "2024-W40", "tests", 7),
    )
    publish({f"2024-10-11_{PRIMARY_CARE}": first, f"2024-10-18_{PRIMARY_CARE}": second})
    tri = pv.get_triangle("positivity", start="2024-W40")
    columns = ["country", "delay", "value", "tests", "detections"]
    # France has no positivity at any delay
    assert [
        tuple(None if pd.isna(v) else v for v in row)
        for row in tri[columns].itertuples(index=False)
    ] == [
        ("Italy", 0, None, 42, 3),
        ("Italy", 1, 10, 50, 5),
        ("Spain", 0, None, 0, None),
        ("Spain", 1, 5, 20, 1),
    ]
    # get_positivity still has rows with a positivity only
    published = pv.get_positivity(setting="primary care", start="2024-W40", as_of="2024-10-18")
    assert published["country"].tolist() == ["Italy", "Spain"]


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


# --- summary ----------------------------------------------------------------

SUMMARY_COLUMNS = ["indicator", "country", "country_code", "age", "delay"]
SUMMARY_COLUMNS += ["n_weeks", "reported", "n_values", "median", "q10", "q90"]


def test_summary_per_country_and_delay():
    out = pv.summarize_delays(triangle(), horizon=2)
    assert list(out.columns) == SUMMARY_COLUMNS
    out = out.set_index(["country", "delay"])
    italy = out.loc["Italy"]
    assert italy["n_weeks"].tolist() == [2, 1, 1]
    assert italy["reported"].tolist() == [1, 1, 1]
    # W40's final value is the one at delay 3: it has no release at delay 2
    assert italy["median"].tolist() == pytest.approx([0.95, 0.9, 1.0])
    assert italy.loc[0, ["q10", "q90"]].tolist() == pytest.approx([0.83, 1.07])
    spain = out.loc["Spain"]
    assert spain["n_weeks"].tolist() == [1, 1, 0]
    assert spain["reported"].tolist()[:2] == [0, 1] and pd.isna(spain["reported"][2])
    assert spain["n_values"].tolist() == [0, 1, 0]
    assert pd.isna(spain["median"][0])


def test_immature_weeks_are_left_out():
    italy = pv.summarize_delays(triangle(countries="Italy"), horizon=3)
    assert italy["n_weeks"].tolist() == [1, 1, 0, 1]
    assert italy["median"].tolist() == pytest.approx([0.8, 0.9, float("nan"), 1.0], nan_ok=True)


def test_no_mature_week_warns_and_is_empty():
    with pytest.warns(UserWarning, match="max_delay"):
        out = pv.summarize_delays(triangle(), horizon=8)
    assert out.empty
    assert list(out.columns) == SUMMARY_COLUMNS


def test_series_without_mature_week_is_named():
    tri = triangle()
    italy = tri[tri["country"] == "Italy"]
    w41 = italy[italy["year_week"] == "2024-W41"]
    tri = pd.concat([italy, w41.assign(country="Spain")])
    with pytest.warns(UserWarning, match="Spain") as caught:
        out = pv.summarize_delays(tri, horizon=3)
    assert "Italy" not in str(caught[0].message)
    assert set(out["country"]) == {"Italy"}


def test_warning_names_the_first_series_and_counts_the_rest():
    tri = triangle(countries="Italy")
    ages = ["total", "65+", "15-64", "5-14", "0-4"]
    tables = [tri.assign(age=a, country=c) for c in ["Italy", "Spain"] for a in ages]
    with pytest.warns(UserWarning, match="wait for later releases") as caught:
        pv.summarize_delays(pd.concat(tables), horizon=8)
    message = str(caught[0].message)
    names = [message.index(f"Italy, IT, {age}") for age in reversed(ages)]
    assert names == sorted(names)
    assert "and 5 more" in message and "Spain" not in message


def test_final_value_is_from_the_first_release_at_the_horizon():
    # W40 is 90 at delay 1 and 100 at delay 3
    out = pv.summarize_delays(triangle(countries="Italy", end="2024-W40"), horizon=1)
    assert out["median"].tolist() == pytest.approx([80 / 90, 1])


def test_value_revised_to_zero():
    tri = triangle(countries="Italy", end="2024-W40")
    tri.loc[tri["delay"] == 3, "value"] = 0
    out = pv.summarize_delays(tri, horizon=3)
    assert out["n_weeks"].tolist() == [1, 1, 0, 1]
    assert out["n_values"].tolist() == [0, 0, 0, 0]
    assert out[["median", "q10", "q90"]].isna().all().all()


def test_zero_final_value():
    tri = triangle(countries="Italy").assign(value=0.0)
    out = pv.summarize_delays(tri, horizon=2)
    assert out["reported"].tolist() == [1, 1, 1]
    assert out["n_values"].tolist() == [0, 0, 0]
    assert out[["median", "q10", "q90"]].isna().all().all()


def test_value_missing_from_the_final_release():
    # The final value is missing, not the last one reported
    tri = triangle(countries="Italy", end="2024-W40")
    tri.loc[tri["delay"] == 3, "value"] = None
    out = pv.summarize_delays(tri, horizon=3)
    assert out["reported"].tolist()[:2] == [1, 1] and out["reported"][3] == 0
    assert out["n_values"].tolist() == [0, 0, 0, 0]


def test_filtered_and_shuffled_table():
    tri = triangle()
    full = pv.summarize_delays(tri, horizon=2)
    italy = tri[tri["country"] == "Italy"].sample(frac=1, random_state=0)
    out = pv.summarize_delays(italy.assign(note="x").set_index("delay", drop=False), horizon=2)
    expected = full[full["country"] == "Italy"].reset_index(drop=True)
    pd.testing.assert_frame_equal(out, expected)


def test_missing_series_values_and_age_order():
    tri = triangle(countries="Italy")
    ages = pd.concat([tri.assign(age=age) for age in ["total", "15-64", "5-14"]])
    ages["country_code"] = None
    out = pv.summarize_delays(ages, horizon=2)
    assert out["age"].drop_duplicates().tolist() == ["5-14", "15-64", "total"]
    assert out["n_weeks"].tolist() == [2, 1, 1] * 3


def test_input_is_not_modified():
    tri = triangle()
    before = tri.copy()
    pv.summarize_delays(tri, horizon=2)
    pd.testing.assert_frame_equal(tri, before)


def test_column_tests(publish):
    def week(tests):
        return virology(
            ("Italy", "2024-W40", "tests", tests),
            ("Italy", "2024-W40", "detections", 5),
            ("Italy", "2024-W40", "positivity", 10),
        )

    publish({f"2024-10-11_{PRIMARY_CARE}": week(50), f"2024-10-18_{PRIMARY_CARE}": week(100)})
    tri = pv.get_triangle("positivity", start="2024-W40", setting="primary care")
    out = pv.summarize_delays(tri, horizon=1, column="tests")
    assert list(out.columns[:3]) == ["indicator", "setting", "pathogen"]
    assert out["median"].tolist() == [0.5, 1]
    assert pv.summarize_delays(tri, horizon=1)["median"].tolist() == [1, 1]


def test_reference_of_mature_and_immature_weeks():
    out = delays._with_completeness(triangle(countries="Italy"), 3, "value")
    assert out["mature"].tolist() == [True, True, True, False, False]
    assert out["reference"].tolist() == [100] * 5
    assert out["completeness"].tolist() == pytest.approx([0.8, 0.9, 1, 1.1, 1])


def test_latest_reported_value_is_the_reference_of_an_immature_week():
    tri = triangle(countries="Italy", start="2024-W41")
    tri.loc[tri["delay"] == 2, "value"] = None
    out = delays._with_completeness(tri, 8, "value")
    assert out["reference"].tolist() == [110, 110]


@pytest.mark.parametrize(
    ("change", "kwargs", "match"),
    [
        (lambda tri: tri.drop(columns="delay"), {}, "delay"),
        (lambda tri: tri.to_dict("list"), {}, "DataFrame"),
        (lambda tri: pd.concat([tri, tri]), {}, "overlap"),
        (
            lambda tri: pd.concat([tri, tri.assign(age="0-4")]).drop(columns="age"),
            {},
            "such as age",
        ),
        (lambda tri: tri, {"column": "tests"}, "tests"),
        (lambda tri: tri, {"column": "country"}, "column"),
        (lambda tri: tri, {"horizon": -1}, "horizon"),
        (lambda tri: tri, {"horizon": 1.5}, "horizon"),
    ],
)
def test_invalid_input(change, kwargs, match):
    with pytest.raises(InvalidParameterError, match=match):
        pv.summarize_delays(change(triangle()), **kwargs)
