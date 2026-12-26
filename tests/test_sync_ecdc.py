"""Tests for scripts/sync_ecdc.py."""

import io
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pandas as pd
import pytest
import requests
import sync_ecdc
from sync_ecdc import (
    ECDC_SOURCE,
    FILES,
    ValidationError,
    check_scale,
    merge,
    normalize_units,
    read_csv,
    sync,
    to_csv,
    update_metadata,
    validate,
)

HEADER = "survtype,countryname,yearweek,indicator,age,value\n"
VIROLOGY_HEADER = (
    "survtype,countryname,yearweek,pathogen,pathogentype,pathogensubtype,indicator,age,value\n"
)
ILI = FILES["ILIARIRates.csv"]
SARI = FILES["SARIRates.csv"]
SENTINEL = FILES["sentinelTestsDetectionsPositivity.csv"]
KEY = list(ILI.key)


def ili_csv(*rows: str) -> str:
    return HEADER + "".join(f"primary care syndromic,{row}\n" for row in rows)


def sari_csv(*rows: str) -> str:
    return HEADER + "".join(f"SARI syndromic,{row}\n" for row in rows)


def virology_csv(survtype: str, *rows: str) -> str:
    return VIROLOGY_HEADER + "".join(f"{survtype},{row}\n" for row in rows)


def frame(text: str, spec=ILI) -> pd.DataFrame:
    return validate(read_csv(io.StringIO(text)), spec, "test")


class FakeResponse:
    def __init__(self, text: str, status: int = 200):
        self.text = text
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


class FakeSession:
    """Serves ECDC files by name; records requested URLs."""

    def __init__(self, files: dict[str, str], commit: str | None = "abc123"):
        self.files = files
        self.commit = commit
        self.urls: list[str] = []

    def get(self, url: str, **kwargs: object) -> FakeResponse:
        self.urls.append(url)
        if "api.github.com" in url:
            if self.commit is None:
                raise requests.ConnectionError("offline")
            return FakeResponse(self.commit)
        name = url.rsplit("/", 1)[-1]
        if name not in self.files:
            return FakeResponse("not found", 404)
        return FakeResponse(self.files[name])


# --- validate ---------------------------------------------------------------


def test_validate_accepts_valid_data():
    df = frame(ili_csv("Austria,2025-W03,ILIconsultationrate,0-4,857.6"))
    assert df["value"].tolist() == [857.6]


@pytest.mark.parametrize(
    "text, message",
    [
        ("a,b\n1,2\n", "expected columns"),
        (HEADER, "no rows"),
        (ili_csv("Austria,2025-3,ILIconsultationrate,0-4,1"), "malformed yearweek"),
        (ili_csv("Austria,2025-W54,ILIconsultationrate,0-4,1"), "malformed yearweek"),
        (ili_csv("Austria,2025-W03,SARIrate,0-4,1"), "unexpected indicators"),
        (ili_csv("Austria,2025-W03,ILIconsultationrate,0-4,"), "non-numeric"),
        (ili_csv("Austria,2025-W03,ILIconsultationrate,0-4,n/a"), "non-numeric"),
        (ili_csv(",2025-W03,ILIconsultationrate,0-4,1"), "missing values in column"),
        (
            ili_csv(
                "Austria,2025-W03,ILIconsultationrate,0-4,1",
                "Austria,2025-W03,ILIconsultationrate,0-4,2",
            ),
            "duplicate keys",
        ),
    ],
)
def test_validate_rejects_bad_data(text, message):
    with pytest.raises(ValidationError, match=message):
        frame(text)


# --- merge ------------------------------------------------------------------


def test_merge_updates_adds_and_keeps_local_only_rows():
    local = frame(
        ili_csv(
            "Austria,2015-W01,ILIconsultationrate,total,10",  # not in ECDC anymore
            "Austria,2025-W03,ILIconsultationrate,total,20",  # revised by ECDC
            "Austria,2025-W04,ILIconsultationrate,total,30",  # unchanged
        )
    )
    incoming = frame(
        ili_csv(
            "Austria,2025-W03,ILIconsultationrate,total,21.5",
            "Austria,2025-W04,ILIconsultationrate,total,30",
            "Austria,2025-W05,ILIconsultationrate,total,40",  # new week
        )
    )

    merged, stats = merge(local, incoming, ILI)

    values = merged.set_index("yearweek")["value"].to_dict()
    assert values == {"2015-W01": 10, "2025-W03": 21.5, "2025-W04": 30, "2025-W05": 40}
    assert (stats.added, stats.updated, stats.unchanged, stats.local_only) == (1, 1, 1, 1)
    assert stats.changed


def test_merge_never_drops_rows():
    local = frame(
        ili_csv(*[f"Austria,2015-W{w:02d},ARIconsultationrate,0-4,{w}" for w in range(1, 11)])
    )
    incoming = frame(ili_csv("Austria,2025-W01,ARIconsultationrate,0-4,1"))

    merged, _ = merge(local, incoming, ILI)

    local_keys = set(map(tuple, local[KEY].values))
    merged_keys = set(map(tuple, merged[KEY].values))
    assert local_keys <= merged_keys
    assert len(merged) == 11


def test_merge_identical_data_reports_no_change():
    data = frame(ili_csv("Austria,2025-W03,ILIconsultationrate,total,20"))
    _, stats = merge(data, data.copy(), ILI)
    assert not stats.changed
    assert stats.unchanged == 1


def test_merge_into_empty_local():
    incoming = frame(ili_csv("Austria,2025-W03,ILIconsultationrate,total,20"))
    merged, stats = merge(incoming.iloc[0:0], incoming, ILI)
    assert len(merged) == 1
    assert stats.added == 1


# --- units ------------------------------------------------------------------


def test_normalize_units_scales_per_100_consultation_countries():
    df = frame(
        ili_csv(
            "Malta,2025-W03,ILIconsultationrate,total,5.15",
            "Luxembourg,2025-W03,ARIconsultationrate,0-4,2.9",
            "Cyprus,2025-W03,ARIconsultationrate,total,13.1",
            "Finland,2025-W03,ILIconsultationrate,total,8.8",
            "Austria,2025-W03,ILIconsultationrate,total,2338",
        )
    )

    values = normalize_units(df).set_index("countryname")["value"].to_dict()

    # Exact results, no float noise (2.9 * 1000 == 2900.0000000000005)
    assert values == {
        "Malta": 5150,
        "Luxembourg": 2900,
        "Cyprus": 13100,
        "Finland": 8.8,
        "Austria": 2338,
    }
    assert "Luxembourg,2025-W03,ARIconsultationrate,0-4,2900\n" in to_csv(normalize_units(df), ILI)


def test_normalize_units_scales_per_100_admission_sari_countries():
    df = frame(
        sari_csv(
            "Ireland,2025-W03,SARIrate,total,3.5",
            "Luxembourg,2025-W03,SARIrate,65+,1.3",
            "Malta,2025-W03,SARIrate,total,8.1",  # per catchment population: unchanged
            "Slovakia,2025-W03,SARIrate,total,0.1",  # ICU-based, same unit: unchanged
        ),
        SARI,
    )
    values = normalize_units(df).set_index("countryname")["value"].to_dict()
    assert values == {"Ireland": 3500, "Luxembourg": 1300, "Malta": 8.1, "Slovakia": 0.1}


def _series(country: str, values: list[float]) -> pd.DataFrame:
    return frame(
        ili_csv(
            *[
                f"{country},2025-W{w:02d},ILIconsultationrate,total,{v}"
                for w, v in enumerate(values, 1)
            ]
        )
    )


def test_check_scale_accepts_revisions():
    check_scale(
        _series("Malta", [5000, 6000, 7000]), _series("Malta", [5100, 5900, 7700]), ILI, "t"
    )


def test_check_scale_rejects_unit_change():
    local = _series("Malta", [5000, 6000, 7000])
    with pytest.raises(ValidationError, match=r"Malta ILIconsultationrate total \(x0\.001\)"):
        check_scale(local, _series("Malta", [5, 6, 7]), ILI, "t")
    with pytest.raises(ValidationError, match="unit change"):
        check_scale(_series("Malta", [5, 6, 7]), local, ILI, "t")


def test_check_scale_ignores_zeros_and_small_overlaps():
    # Zeros are skipped; two overlapping weeks are too few to judge
    check_scale(_series("Malta", [0, 5, 6]), _series("Malta", [3, 5000, 6000]), ILI, "t")


def test_sync_converts_units_and_detects_upstream_unit_change(tmp_path):
    ecdc = {
        **ECDC_FILES,
        "ILIARIRates.csv": ili_csv(
            *[f"Malta,2025-W{w:02d},ILIconsultationrate,total,{w}.5" for w in range(1, 5)]
        ),
    }
    sync(tmp_path, FakeSession(ecdc))
    assert (
        "Malta,2025-W01,ILIconsultationrate,total,1500\n"
        in (tmp_path / "ILIARIRates.csv").read_text()
    )

    # Re-running on the same per-100 data is a no-op
    stats = sync(tmp_path, FakeSession(ecdc))
    assert not stats["ILIARIRates.csv"].changed

    # ECDC switching Malta to per 100,000 would shift values x1000 after conversion
    switched = {
        **ecdc,
        "ILIARIRates.csv": ili_csv(
            *[f"Malta,2025-W{w:02d},ILIconsultationrate,total,{w}500" for w in range(1, 5)]
        ),
    }
    with pytest.raises(ValidationError, match="Malta"):
        sync(tmp_path, FakeSession(switched))


def test_update_metadata_keeps_extra_sources(tmp_path):
    path = tmp_path / "metadata.json"
    data = {"SARIRates.csv": frame(ECDC_FILES["SARIRates.csv"], SARI)}
    update_metadata(path, data, "abc", extra_source="https://example.org/history.csv")
    update_metadata(path, data, "def")
    metadata = json.loads(path.read_text())
    assert metadata["data_sources"] == [ECDC_SOURCE, "https://example.org/history.csv"]
    assert metadata["ecdc_commit"] == "def"


# --- virology files -----------------------------------------------------------


def sentinel(*rows: str) -> pd.DataFrame:
    return frame(virology_csv("primary care sentinel", *rows), SENTINEL)


def test_virology_key_includes_pathogen_and_subtype():
    df = sentinel(
        "Italy,2025-W03,Influenza,Influenza,total,detections,total,64",
        "Italy,2025-W03,Influenza,Influenza A,A(H3),detections,total,40",
        "Italy,2025-W03,RSV,RSV,RSV,detections,total,12",
    )
    assert len(df) == 3
    with pytest.raises(ValidationError, match="duplicate keys"):
        sentinel(
            "Italy,2025-W03,RSV,RSV,RSV,detections,total,12",
            "Italy,2025-W03,RSV,RSV,RSV,detections,total,13",
        )


def test_virology_rejects_rate_layout_and_unknown_indicators():
    with pytest.raises(ValidationError, match="expected columns"):
        frame(ili_csv("Austria,2025-W03,ILIconsultationrate,total,20"), SENTINEL)
    with pytest.raises(ValidationError, match="unexpected indicators"):
        sentinel("Italy,2025-W03,RSV,RSV,RSV,ILIconsultationrate,total,12")


def test_normalize_units_leaves_virology_unchanged():
    # Malta/Luxembourg rates are rescaled, but positivity and counts never are
    df = sentinel(
        "Malta,2025-W03,Influenza,Influenza,total,positivity,total,25",
        "Luxembourg,2025-W03,RSV,RSV,RSV,tests,total,40",
    )
    assert normalize_units(df)["value"].tolist() == [25, 40]


def test_check_scale_per_virology_series():
    def series(pathogen: str, values: list[float]) -> pd.DataFrame:
        return sentinel(
            *[
                f"Italy,2025-W{w:02d},{pathogen},{pathogen},{pathogen},tests,total,{v}"
                for w, v in enumerate(values, 1)
            ]
        )

    check_scale(series("RSV", [100, 120, 90]), series("RSV", [110, 118, 95]), SENTINEL, "t")
    with pytest.raises(ValidationError, match=r"Italy RSV RSV RSV tests total \(x1000\)"):
        check_scale(series("RSV", [1, 2, 3]), series("RSV", [1000, 2000, 3000]), SENTINEL, "t")


def test_sync_writes_virology_files_sorted_with_eu_aggregate(tmp_path):
    sync(tmp_path, FakeSession(ECDC_FILES))
    sentinel_out = (tmp_path / "sentinelTestsDetectionsPositivity.csv").read_text()
    assert sentinel_out == virology_csv(
        "primary care sentinel",
        "Italy,2025-W03,Influenza,Influenza,total,detections,total,64",
        "Italy,2025-W03,Influenza,Influenza A,A(H3),detections,total,40",
        "Italy,2025-W03,Influenza,Influenza,total,positivity,total,32",
        "Italy,2025-W03,Influenza,Influenza,total,tests,total,200",
    )
    sari_out = (tmp_path / "SARITestsDetectionsPositivity.csv").read_text()
    assert "EU/EEA,2025-W03,RSV,RSV,RSV,positivity,total,12.5" in sari_out
    units = json.loads((tmp_path / "metadata.json").read_text())["units"]
    assert units["sentinelTestsDetectionsPositivity"]["positivity"] == "%"


# --- output format ----------------------------------------------------------


def test_to_csv_is_sorted_and_formats_values_exactly():
    df = frame(
        ili_csv(
            "Germany,2025-W01,ILIconsultationrate,total,0",
            "Austria,2025-W02,ILIconsultationrate,total,4345.3",
            "Austria,2025-W01,ILIconsultationrate,total,0.1",
            "Austria,2025-W01,ARIconsultationrate,total,123456.789",
        )
    )
    assert to_csv(df, ILI) == ili_csv(
        "Austria,2025-W01,ARIconsultationrate,total,123456.789",
        "Austria,2025-W01,ILIconsultationrate,total,0.1",
        "Austria,2025-W02,ILIconsultationrate,total,4345.3",
        "Germany,2025-W01,ILIconsultationrate,total,0",
    )


def test_to_csv_round_trips():
    text = ili_csv("Austria,2025-W01,ILIconsultationrate,total,857.6")
    assert to_csv(frame(text), ILI) == text


# --- sync (end to end) ------------------------------------------------------


ECDC_FILES = {
    "ILIARIRates.csv": ili_csv("Austria,2025-W03,ILIconsultationrate,total,20"),
    "SARIRates.csv": sari_csv("Spain,2025-W03,SARIrate,65+,5.5"),
    "sentinelTestsDetectionsPositivity.csv": virology_csv(
        "primary care sentinel",
        "Italy,2025-W03,Influenza,Influenza,total,tests,total,200",
        "Italy,2025-W03,Influenza,Influenza,total,detections,total,64",
        "Italy,2025-W03,Influenza,Influenza,total,positivity,total,32",
        "Italy,2025-W03,Influenza,Influenza A,A(H3),detections,total,40",
    ),
    "SARITestsDetectionsPositivity.csv": virology_csv(
        "SARI virological",
        "EU/EEA,2025-W03,RSV,RSV,RSV,tests,total,1000",
        "EU/EEA,2025-W03,RSV,RSV,RSV,positivity,total,12.5",
    ),
}


def test_sync_seeds_empty_data_dir(tmp_path):
    session = FakeSession(ECDC_FILES)

    stats = sync(tmp_path, session)

    assert stats["ILIARIRates.csv"].added == 1
    assert (tmp_path / "ILIARIRates.csv").read_text() == ECDC_FILES["ILIARIRates.csv"]
    assert (tmp_path / "SARIRates.csv").read_text() == ECDC_FILES["SARIRates.csv"]
    metadata = json.loads((tmp_path / "metadata.json").read_text())
    assert metadata["ecdc_commit"] == "abc123"
    assert metadata["records_count"] == {
        "ILIARIRates": 1,
        "SARIRates": 1,
        "sentinelTestsDetectionsPositivity": 4,
        "SARITestsDetectionsPositivity": 2,
    }
    assert metadata["date_range"]["SARIRates"] == {"start": "2025-W03", "end": "2025-W03"}
    assert metadata["units"]["ILIARIRates"]["default"] == "per 100,000 population"
    assert set(metadata["units"]["ILIARIRates"]["exceptions"]) == {
        "Cyprus",
        "Finland",
        "Luxembourg",
        "Malta",
    }
    assert metadata["data_sources"] == [ECDC_SOURCE]
    # All files fetched from the resolved commit, not a moving branch
    assert all("/abc123/" in url for url in session.urls if "raw.githubusercontent" in url)


def test_sync_second_run_writes_nothing(tmp_path):
    sync(tmp_path, FakeSession(ECDC_FILES))
    before = {p.name: p.stat().st_mtime_ns for p in tmp_path.iterdir()}

    stats = sync(tmp_path, FakeSession(ECDC_FILES, commit="def456"))

    assert not any(s.changed for s in stats.values())
    assert {p.name: p.stat().st_mtime_ns for p in tmp_path.iterdir()} == before


def test_sync_preserves_local_history(tmp_path):
    (tmp_path / "ILIARIRates.csv").write_text(
        ili_csv("Austria,2015-W01,ILIconsultationrate,total,10")
    )

    stats = sync(tmp_path, FakeSession(ECDC_FILES))

    assert stats["ILIARIRates.csv"].local_only == 1
    assert (tmp_path / "ILIARIRates.csv").read_text() == ili_csv(
        "Austria,2015-W01,ILIconsultationrate,total,10",
        "Austria,2025-W03,ILIconsultationrate,total,20",
    )


def test_sync_falls_back_to_branch_when_commit_lookup_fails(tmp_path):
    session = FakeSession(ECDC_FILES, commit=None)
    sync(tmp_path, session)
    metadata = json.loads((tmp_path / "metadata.json").read_text())
    assert metadata["ecdc_commit"] is None
    assert any("/main/" in url for url in session.urls)


def test_sync_writes_nothing_if_any_file_is_invalid(tmp_path):
    files = {**ECDC_FILES, "SARIRates.csv": "garbage\n1\n"}
    with pytest.raises(ValidationError):
        sync(tmp_path, FakeSession(files))
    assert list(tmp_path.iterdir()) == []


def test_main_returns_error_on_fetch_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sync_ecdc.requests, "Session", lambda: _ContextSession({}))
    assert sync_ecdc.main(["--data-dir", str(tmp_path)]) == 1
    assert "error:" in capsys.readouterr().err


def test_main_writes_summary(tmp_path, monkeypatch):
    monkeypatch.setattr(sync_ecdc.requests, "Session", lambda: _ContextSession(ECDC_FILES))
    summary = tmp_path / "summary.md"
    assert (
        sync_ecdc.main(["--data-dir", str(tmp_path / "data"), "--summary-file", str(summary)]) == 0
    )
    assert "| ILIARIRates.csv | 1 | 0 | 0 | 0 |" in summary.read_text()


class _ContextSession(FakeSession):
    def mount(self, prefix: str, adapter: object) -> None:
        pass

    def __enter__(self) -> "_ContextSession":
        return self

    def __exit__(self, *args: object) -> None:
        pass


# --- repeated rows ----------------------------------------------------------


def test_sync_drops_repeated_rows_keeping_revisions(tmp_path):
    sync(tmp_path, FakeSession(ECDC_FILES))
    # ECDC repeats its previous release's row with the new one: 20 -> 21, W04 added
    doubled = ili_csv(
        "Austria,2025-W03,ILIconsultationrate,total,20",
        "Austria,2025-W03,ILIconsultationrate,total,21",
        "Austria,2025-W04,ILIconsultationrate,total,30",
        "Austria,2025-W04,ILIconsultationrate,total,30",
    )
    with pytest.warns(UserWarning, match="repeated rows"):
        stats = sync(tmp_path, FakeSession({**ECDC_FILES, "ILIARIRates.csv": doubled}))
    assert (stats["ILIARIRates.csv"].added, stats["ILIARIRates.csv"].updated) == (1, 1)
    assert (tmp_path / "ILIARIRates.csv").read_text() == ili_csv(
        "Austria,2025-W03,ILIconsultationrate,total,21",
        "Austria,2025-W04,ILIconsultationrate,total,30",
    )


# A release repeating the one before it: 20 -> 21, W04 added
PREVIOUS_ROW = "Austria,2025-W03,ILIconsultationrate,total,20"
REVISED_ROWS = (
    "Austria,2025-W03,ILIconsultationrate,total,21",
    "Austria,2025-W04,ILIconsultationrate,total,30",
)
DOUBLED_FILES = {
    **ECDC_FILES,
    "ILIARIRates.csv": ili_csv(PREVIOUS_ROW, *REVISED_ROWS, REVISED_ROWS[1]),
}


def write_store(data_dir: Path, *rows: str) -> None:
    path = data_dir / "vintages" / "ILIARIRates" / "2025.csv"
    path.parent.mkdir(parents=True)
    path.write_text(
        "countryname,yearweek,indicator,age,value,vintage\n" + "".join(f"{r}\n" for r in rows)
    )


@pytest.mark.filterwarnings("ignore:.*repeated rows")
def test_sync_of_the_same_repeated_rows_keeps_the_revisions(tmp_path):
    sync(tmp_path, FakeSession(ECDC_FILES))
    for run in range(3):
        stats = sync(tmp_path, FakeSession(DOUBLED_FILES))
        assert (tmp_path / "ILIARIRates.csv").read_text() == ili_csv(*REVISED_ROWS), run
        assert stats["ILIARIRates.csv"].changed == (run == 0)


@pytest.mark.filterwarnings("ignore:.*repeated rows")
@pytest.mark.parametrize("stored_release", ["previous", "same"])
def test_sync_restores_revisions_from_the_store(tmp_path, stored_release):
    # An earlier sync put the old value back
    sync(tmp_path, FakeSession(ECDC_FILES))
    (tmp_path / "ILIARIRates.csv").write_text(ili_csv(PREVIOUS_ROW, REVISED_ROWS[1]))
    log = [f"{PREVIOUS_ROW},2025-01-24"]
    if stored_release == "same":
        log += [f"{row},2025-01-31" for row in REVISED_ROWS]
    write_store(tmp_path, *log)

    for _ in range(2):
        sync(tmp_path, FakeSession(DOUBLED_FILES))
        assert (tmp_path / "ILIARIRates.csv").read_text() == ili_csv(*REVISED_ROWS)


@pytest.mark.filterwarnings("ignore:.*repeated rows")
def test_sync_uses_the_mirror_if_the_store_lacks_the_previous_release(tmp_path):
    # The store stops before the release that ECDC repeats, e.g. because it was refused
    sync(tmp_path, FakeSession(ECDC_FILES))
    write_store(tmp_path, "Austria,2025-W03,ILIconsultationrate,total,19,2025-01-17")

    for _ in range(2):
        sync(tmp_path, FakeSession(DOUBLED_FILES))
        assert (tmp_path / "ILIARIRates.csv").read_text() == ili_csv(*REVISED_ROWS)


@pytest.mark.filterwarnings("ignore:.*repeated rows")
def test_sync_compares_exact_and_converted_values_with_the_store(tmp_path):
    # pd.to_numeric misreads the last digit of the long value; Malta's is stored x1000
    long_value = "Austria,2025-W02,ILIconsultationrate,total,363.92543888720706"
    malta = "Malta,2025-W02,ILIconsultationrate,total,"
    ecdc = ili_csv(long_value, PREVIOUS_ROW, *REVISED_ROWS, malta + "0.7", malta + "0.7")
    mirror = ili_csv(long_value, *REVISED_ROWS, malta + "700")
    write_store(
        tmp_path,
        *(f"{row},2025-01-24" for row in (long_value, PREVIOUS_ROW, malta + "700")),
        *(f"{row},2025-01-31" for row in REVISED_ROWS),
    )
    (tmp_path / "ILIARIRates.csv").write_text(mirror)

    sync(tmp_path, FakeSession({**ECDC_FILES, "ILIARIRates.csv": ecdc}))

    assert (tmp_path / "ILIARIRates.csv").read_text() == mirror


@pytest.mark.filterwarnings("ignore:.*repeated rows")
def test_sync_through_several_releases(tmp_path):
    def row(week: int, value: int) -> str:
        return f"Austria,2025-W{week:02d},ILIconsultationrate,total,{value}"

    first = [row(3, 20)]
    second = [row(3, 21), row(4, 30)]
    third = [row(3, 21), row(4, 33), row(5, 40)]
    fourth = [row(3, 21), row(4, 34), row(5, 41), row(6, 50)]
    # ECDC's file, the release it holds, and the log rows the importer adds for it
    log = [f"{row(3, 20)},2025-01-24"]
    write_store(tmp_path, *log)
    steps = [
        (first + second, second, [f"{r},2025-01-31" for r in second]),
        (second + third, third, [f"{r},2025-02-07" for r in third[1:]]),
        (fourth, fourth, [f"{r},2025-02-14" for r in fourth[1:]]),
    ]
    for ecdc, release, new_rows in steps:
        for imported in (False, True):
            if imported:
                with (tmp_path / "vintages/ILIARIRates/2025.csv").open("a") as f:
                    f.writelines(f"{r}\n" for r in new_rows)
            sync(tmp_path, FakeSession({**ECDC_FILES, "ILIARIRates.csv": ili_csv(*ecdc)}))
            assert (tmp_path / "ILIARIRates.csv").read_text() == ili_csv(*release)


def test_sync_needs_a_readable_store_only_for_repeated_rows(tmp_path):
    write_store(tmp_path)
    (tmp_path / "vintages/ILIARIRates/2025.csv").write_text("")
    sync(tmp_path, FakeSession(ECDC_FILES))
    with pytest.raises(ValidationError, match="unreadable vintage store"):
        sync(tmp_path, FakeSession(DOUBLED_FILES))


def test_sync_rejects_repeated_rows_it_cannot_resolve(tmp_path):
    doubled = ili_csv(
        "Austria,2025-W03,ILIconsultationrate,total,20",
        "Austria,2025-W03,ILIconsultationrate,total,21",
    )
    # Nothing stored yet, so there is no previous value to compare with
    with pytest.raises(ValidationError, match="no previous release"):
        sync(tmp_path, FakeSession({**ECDC_FILES, "ILIARIRates.csv": doubled}))
    assert list(tmp_path.iterdir()) == []


def test_commit_request_sends_the_token_when_set(monkeypatch):
    sent = []

    class Session(FakeSession):
        def get(self, url: str, **kwargs: object) -> FakeResponse:
            sent.append(kwargs["headers"])
            return super().get(url, **kwargs)

    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert sync_ecdc.get_ecdc_commit(Session({})) == "abc123"
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    assert sync_ecdc.get_ecdc_commit(Session({})) == "abc123"
    accept = {"Accept": "application/vnd.github.sha"}
    assert sent == [accept, {**accept, "Authorization": "Bearer secret"}]


# --- retries ----------------------------------------------------------------


@pytest.fixture
def busy_server(monkeypatch):
    """Local server answering with the given statuses, then 200; records the pauses."""
    statuses: list[int] = []
    pauses: list[float] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            status = statuses.pop(0) if statuses else 200
            self.send_response(status)
            self.send_header("Retry-After", "3600")
            self.send_header("Content-Length", "4")
            self.end_headers()
            self.wfile.write(b"data")

        def log_message(self, *args: object) -> None:
            pass

    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr("urllib3.util.retry.time.sleep", pauses.append)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        yield f"http://127.0.0.1:{server.server_port}/", statuses, pauses
        server.shutdown()


def test_session_repeats_requests_to_a_busy_server(busy_server):
    url, statuses, pauses = busy_server
    statuses += [503, 429, 502, 500]
    with sync_ecdc.open_session() as session:
        response = session.get(url, timeout=5)
    assert (response.status_code, response.text) == (200, "data")
    assert pauses == [4, 8, 16]


def test_session_gives_up_with_the_servers_answer(busy_server):
    url, statuses, _ = busy_server
    statuses += [503] * 6
    with sync_ecdc.open_session() as session:
        response = session.get(url, timeout=5)
    with pytest.raises(requests.HTTPError, match="503 Server Error"):
        response.raise_for_status()
    assert len(statuses) == 1


def test_session_does_not_repeat_other_errors(busy_server):
    url, statuses, _ = busy_server
    statuses += [404, 404]
    with sync_ecdc.open_session() as session:
        assert session.get(url, timeout=5).status_code == 404
    assert len(statuses) == 1
