"""Tests for as_of queries, on a small mirror and a store imported from fake snapshots."""

import re
import warnings
from datetime import date, datetime

import pandas as pd
import pytest
import responses
from import_vintages import import_vintages

import pyerviss as pv
from pyerviss import api, data_loader, store, vintages
from pyerviss.exceptions import InvalidParameterError
from tests.test_import_vintages import FakeSession

RATE_HEADER = "survtype,countryname,yearweek,indicator,age,value\n"
VIROLOGY_HEADER = (
    "survtype,countryname,yearweek,pathogen,pathogentype,pathogensubtype,indicator,age,value\n"
)
WEEKS = ["2024-W40", "2024-W41", "2024-W42", "2024-W43", "2024-W44", "2024-W45"]


def rates(*rows: tuple[str, str, str, str, float]) -> str:
    """CSV text from (country, week, indicator, age, value) rows."""
    return RATE_HEADER + "".join(f"s,{c},{w},{i},{a},{v}\n" for c, w, i, a, v in rows)


def virology(*rows: tuple[str, str, str, float]) -> str:
    """Influenza rows from (country, week, indicator, value)."""
    return VIROLOGY_HEADER + "".join(
        f"s,{c},{w},Influenza,Influenza,total,{i},total,{v}\n" for c, w, i, v in rows
    )


def frame(text: str) -> pd.DataFrame:
    from io import StringIO

    df = pd.read_csv(StringIO(text), dtype=str, keep_default_na=False, na_values=[""])
    df["value"] = df["value"].astype("float64")
    return df


# Current (revised) data: 100 + week index, so mirror values are easy to tell apart
MIRROR = {
    "ILIARIRates.csv": rates(
        *[("Italy", w, "ILIconsultationrate", "total", 100 + i) for i, w in enumerate(WEEKS)],
        *[("Italy", w, "ARIconsultationrate", "total", 200 + i) for i, w in enumerate(WEEKS)],
        *[("Malta", w, "ILIconsultationrate", "total", 3000 + i) for i, w in enumerate(WEEKS)],
        *[("Spain", w, "ILIconsultationrate", "total", 300 + i) for i, w in enumerate(WEEKS)],
    ),
    "SARIRates.csv": rates(
        *[("Greece", w, "SARIrate", "total", 4000 + i) for i, w in enumerate(WEEKS)],
        *[("Ireland", w, "SARIrate", "total", 5000 + i) for i, w in enumerate(WEEKS)],
    ),
    "sentinelTestsDetectionsPositivity.csv": virology(
        *[
            row
            for i, w in enumerate(WEEKS)
            for row in [
                ("Italy", w, "tests", 100),
                ("Italy", w, "detections", 10 + i),
                ("Italy", w, "positivity", 10 + i),
            ]
        ]
    ),
    "SARITestsDetectionsPositivity.csv": VIROLOGY_HEADER,
}

# Snapshots as ECDC published them: per-100 rates, mixed-case names, one empty file
SNAPSHOTS = {
    "2024-11-01_iliarirates.csv": rates(
        ("Italy", "2024-W42", "ILIconsultationrate", "total", 10),
        ("Italy", "2024-W43", "ILIconsultationrate", "total", 11),
        ("Malta", "2024-W43", "ILIconsultationrate", "total", 2.9),
    ),
    "2024-11-08_ILIARIRates.csv": rates(
        ("Italy", "2024-W42", "ILIconsultationrate", "total", 20),
        ("Italy", "2024-W43", "ILIconsultationrate", "total", 21),
        ("Italy", "2024-W44", "ILIconsultationrate", "total", 22),
    ),
    "2025-10-17_SARIRates.csv": rates(
        ("Greece", "2024-W44", "SARIrate", "total", 3.8),
        ("Ireland", "2024-W44", "SARIrate", "total", 4.4),
    ),
    "2025-10-24_SARIRates.csv": rates(
        ("Greece", "2024-W44", "SARIrate", "total", 3.8),
        ("Ireland", "2024-W44", "SARIrate", "total", 4.4),
    ),
    "2024-10-25_sentineltestsDetectionsPositivity.csv": "",
    "2024-11-01_sentinelTestsDetectionsPositivity.csv": virology(
        ("Italy", "2024-W43", "tests", 50),
        ("Italy", "2024-W43", "detections", 5),
        ("Italy", "2024-W43", "positivity", 10),
    ),
    "2024-11-01_variants.csv": "unrelated\n",
}


# The 2024-11-08 file has lost Malta's row, 1 of 3: the importer needs a decision
ACCEPT = {("ILIARIRates.csv", "2024-11-08"): ("accepted", "small test file")}


@pytest.fixture
def data_dir(tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    return folder


@pytest.fixture(autouse=True)
def publish(data_dir, monkeypatch):
    """Snapshots imported into a store that as_of reads. Call it to publish more."""
    session = FakeSession()

    def publish(files, decisions=None):
        session.publish(files)
        return import_vintages(data_dir, session, decisions=decisions)

    assert publish(SNAPSHOTS, ACCEPT).errors == []

    def load_csv(file_name: str) -> pd.DataFrame:
        return frame(MIRROR[file_name])

    monkeypatch.setattr(store, "fetch_file", lambda name, force_refresh=False: data_dir / name)
    monkeypatch.setattr(vintages, "load_csv", load_csv)
    monkeypatch.setattr(api, "load_csv", load_csv)
    return publish


def values(df: pd.DataFrame, country: str) -> list[tuple]:
    rows = df[df["country"] == country]
    return [
        (w, v, None if pd.isna(t) else t.date())
        for w, v, t in rows[["year_week", "value", "vintage"]].itertuples(index=False)
    ]


# --- choosing a vintage -----------------------------------------------------


def test_uses_latest_snapshot_on_or_before_as_of():
    assert values(pv.get_ili(countries="Italy", as_of="2024-11-07"), "Italy") == [
        ("2024-W40", 100, None),
        ("2024-W41", 101, None),
        ("2024-W42", 10, date(2024, 11, 1)),
        ("2024-W43", 11, date(2024, 11, 1)),
    ]
    # A snapshot dated exactly as_of is used
    later = pv.get_ili(countries="Italy", as_of=date(2024, 11, 8))
    assert later["value"].tolist() == [100, 101, 20, 21, 22]


@pytest.mark.parametrize("as_of", ["2024-11-07", date(2024, 11, 7), datetime(2024, 11, 7, 9)])
def test_as_of_formats(as_of):
    assert pv.get_ili(countries="Italy", as_of=as_of)["vintage"].max() == pd.Timestamp("2024-11-01")


@pytest.mark.parametrize("as_of", ["yesterday", "2024-13-01", 20241107])
def test_invalid_as_of(as_of):
    with pytest.raises(InvalidParameterError, match="as_of"):
        pv.get_ili(as_of=as_of)


def test_no_revised_values_or_later_weeks_leak():
    df = pv.get_ili(as_of="2024-11-07")
    assert df["year_week"].max() == "2024-W43"
    snapshot_rows = df[df["vintage"].notna()]
    assert set(snapshot_rows["value"]) == {10, 11, 2900}


def test_history_is_cut_per_series():
    df = pv.get_ili(as_of="2024-11-07")
    # Malta's series starts at W43 in the snapshot, so W40-W42 come from the mirror
    assert values(df, "Malta") == [
        ("2024-W40", 3000, None),
        ("2024-W41", 3001, None),
        ("2024-W42", 3002, None),
        ("2024-W43", 2900, date(2024, 11, 1)),
    ]
    # Spain isn't in the snapshot: cut at the snapshot's first week overall (W42)
    assert values(df, "Spain") == [("2024-W40", 300, None), ("2024-W41", 301, None)]
    # Same for a series of another indicator in the same file
    assert pv.get_ari(as_of="2024-11-07")["year_week"].tolist() == ["2024-W40", "2024-W41"]


def test_case_insensitive_names_and_empty_files():
    assert pv.list_vintages("ili") == [date(2024, 11, 1), date(2024, 11, 8)]
    # The 0-byte 2024-10-25 file is skipped
    assert pv.list_vintages("positivity", "primary care") == [date(2024, 11, 1)]
    assert pv.list_vintages("positivity") == [date(2024, 11, 1)]
    assert pv.list_vintages("sari") == [date(2025, 10, 17), date(2025, 10, 24)]
    with pytest.raises(InvalidParameterError):
        pv.list_vintages("ili", setting="hospital")


# --- units ------------------------------------------------------------------


def test_per_100_rates_are_rescaled():
    df = pv.get_ili(countries="Malta", as_of="2024-11-07")
    assert df["value"].iloc[-1] == 2900


def test_greece_sari_rescaled_only_after_ecdc_switched_units():
    before = pv.get_sari(as_of="2025-10-17", start="2024-W44")
    after = pv.get_sari(as_of="2025-10-24", start="2024-W44")
    assert dict(zip(before["country"], before["value"], strict=True)) == {
        "Greece": 3.8,
        "Ireland": 4400,
    }
    assert dict(zip(after["country"], after["value"], strict=True)) == {
        "Greece": 3800,
        "Ireland": 4400,
    }


# --- warnings and reconstruction --------------------------------------------


def test_warns_when_snapshot_is_old():
    with pytest.warns(UserWarning, match="from 2024-11-08"):
        pv.get_ili(as_of="2024-11-30")


def test_reconstructs_before_first_snapshot():
    # W41 ends Sunday 2024-10-13 and counts as published five days later
    with pytest.warns(UserWarning, match="later revisions"):
        df = pv.get_ili(countries="Italy", as_of="2024-10-17")
    assert values(df, "Italy") == [("2024-W40", 100, None)]
    with pytest.warns(UserWarning):
        df = pv.get_ili(countries="Italy", as_of="2024-10-18")
    assert df["year_week"].tolist() == ["2024-W40", "2024-W41"]


# --- other functions --------------------------------------------------------


def test_positivity_as_of():
    df = pv.get_positivity(setting="primary care", as_of="2024-11-07")
    assert list(df.columns) == [*api.POSITIVITY_COLUMNS, "vintage"]
    assert df[["year_week", "value", "tests"]].values.tolist() == [
        ["2024-W40", 10, 100],
        ["2024-W41", 11, 100],
        ["2024-W42", 12, 100],
        ["2024-W43", 10, 50],
    ]
    assert df["vintage"].notna().tolist() == [False, False, False, True]


def test_types_published_later_do_not_leak_into_a_release(publish, monkeypatch):
    name = "sentinelTestsDetectionsPositivity.csv"

    def rsv(week: str, kind: str, value: int) -> str:
        return f"s,Italy,{week},RSV,{kind},NA,detections,total,{value}\n"

    # The release only had untyped detections for W43, typed by now, and none for W44
    snapshot = SNAPSHOTS[f"2024-11-01_{name}"] + rsv("2024-W43", "RSV untyped", 28)
    snapshot += rsv("2024-W45", "RSV-A", 7)
    mirror = MIRROR[name] + "".join(
        rsv(week, "RSV-A", 5) + rsv(week, "RSV-B", 23) for week in WEEKS[1:]
    )
    monkeypatch.setitem(MIRROR, name, mirror)
    assert publish({f"2024-11-15_{name}": snapshot}).errors == []

    df = pv.get_detections("rsv", "primary care", as_of="2024-11-15")
    assert df["vintage"].isna().tolist() == [True] * 4 + [False] * 2
    assert df[["year_week", "type", "value"]].values.tolist() == [
        ["2024-W41", "RSV-A", 5],
        ["2024-W41", "RSV-B", 23],
        ["2024-W42", "RSV-A", 5],
        ["2024-W42", "RSV-B", 23],
        ["2024-W43", "untyped", 28],
        ["2024-W45", "RSV-A", 7],
    ]
    assert df["vintage"].max() == pd.Timestamp("2024-11-15")


def test_latest_week_and_coverage_as_of():
    assert pv.latest_week("ili", as_of="2024-11-07") == "2024-W43"
    assert pv.latest_week("ili", as_of="2024-11-08") == "2024-W44"
    cov = pv.coverage("ili", as_of="2024-11-07").set_index("country")
    assert cov.loc["Malta", "last_week"] == "2024-W43"


def test_without_as_of_output_is_unchanged():
    df = pv.get_ili()
    assert list(df.columns) == api.COLUMNS
    assert df["year_week"].max() == "2024-W45"


def test_with_as_of_vintage_is_last_column():
    df = pv.get_ili(as_of="2024-11-07")
    assert list(df.columns) == [*api.COLUMNS, "vintage"]
    assert str(df["vintage"].dtype) == "datetime64[ns]"


# --- the store as source ----------------------------------------------------


def test_gap_inside_a_release_is_not_filled(publish):
    text = rates(
        ("Italy", "2024-W41", "ILIconsultationrate", "total", 19),
        ("Italy", "2024-W43", "ILIconsultationrate", "total", 21),
        ("Italy", "2024-W44", "ILIconsultationrate", "total", 22),
    )
    decision = {("ILIARIRates.csv", "2024-11-15"): ("accepted", "W42 withdrawn")}
    assert publish({"2024-11-15_ILIARIRates.csv": text}, decision).errors == []
    df = pv.get_ili(countries="Italy", as_of="2024-11-15")
    assert df["year_week"].tolist() == ["2024-W40", "2024-W41", "2024-W43", "2024-W44"]
    assert "2024-W42" in pv.get_ili(countries="Italy")["year_week"].tolist()


def test_skipped_release_is_not_listed_or_used(publish):
    decision = {("ILIARIRates.csv", "2024-11-15"): ("skipped", "broken")}
    publish({"2024-11-15_ILIARIRates.csv": DOUBLED}, decision)
    assert pv.list_vintages("ili") == [date(2024, 11, 1), date(2024, 11, 8)]
    df = pv.get_ili(countries="Italy", as_of="2024-11-15")
    assert df["vintage"].max() == pd.Timestamp("2024-11-08")
    with pytest.warns(UserWarning, match="no usable release in between"):
        pv.get_ili(as_of="2024-11-30")


@responses.activate
def test_no_access_to_ecdc(data_dir, monkeypatch):
    for name, text in MIRROR.items():
        (data_dir / name).write_text(text)
    monkeypatch.setattr(store, "fetch_file", data_loader.fetch_file)
    monkeypatch.setattr(vintages, "load_csv", data_loader.load_csv)
    # Any other request fails
    base = data_loader.DEFAULT_DATA_URL
    responses.add_callback(
        responses.GET,
        re.compile(re.escape(base)),
        lambda request: (200, {}, (data_dir / request.url.removeprefix(base)).read_text()),
    )
    df = pv.get_ili(countries="Italy", as_of="2024-11-07")
    assert df["value"].tolist() == [100, 101, 10, 11]
    assert [call.request.url.removeprefix(base) for call in responses.calls] == [
        "vintages/releases.csv",
        "vintages/ILIARIRates/2024.csv",
        "ILIARIRates.csv",
    ]


# --- repeated rows ----------------------------------------------------------

# As ECDC published on 2026-12-18: the previous snapshot's rows, then the new ones
# (W43 revised from 21 to 23, W45 added)
DOUBLED = rates(
    ("Italy", "2024-W42", "ILIconsultationrate", "total", 20),
    ("Italy", "2024-W43", "ILIconsultationrate", "total", 21),
    ("Italy", "2024-W44", "ILIconsultationrate", "total", 22),
    ("Italy", "2024-W42", "ILIconsultationrate", "total", 20),
    ("Italy", "2024-W43", "ILIconsultationrate", "total", 23),
    ("Italy", "2024-W44", "ILIconsultationrate", "total", 22),
    ("Italy", "2024-W45", "ILIconsultationrate", "total", 24),
)


def test_repairs_happen_at_import_not_in_queries(publish):
    publish({"2024-11-15_ILIARIRates.csv": DOUBLED})
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        df = pv.get_ili(countries="Italy", as_of="2024-11-15")
    assert df["value"].tolist() == [100, 101, 20, 23, 22, 24]


def test_release_that_could_not_be_imported_is_not_used(publish):
    report = publish({"2024-11-15_ILIARIRates.csv": DOUBLED.replace(",21\n", ",99\n")})
    assert "2024-11-15" in report.errors[0]
    df = pv.get_ili(countries="Italy", as_of="2024-11-15")
    assert df["vintage"].max() == pd.Timestamp("2024-11-08")
