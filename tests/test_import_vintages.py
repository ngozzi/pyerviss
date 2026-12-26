"""Tests for scripts/import_vintages.py."""

import hashlib
import re
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import import_vintages
import pandas as pd
import pytest
import requests
from import_vintages import Report, main, read_store
from sync_ecdc import ValidationError

from pyerviss import store

ILI = "ILIARIRates.csv"
SARI = "SARIRates.csv"
SENTINEL = "sentinelTestsDetectionsPositivity.csv"
RATE_HEADER = "survtype,countryname,yearweek,indicator,age,value\n"
VIROLOGY_HEADER = (
    "survtype,countryname,yearweek,pathogen,pathogentype,pathogensubtype,indicator,age,value\n"
)

Row = tuple[str, str, str, object]


def rates(indicator: str, rows: Sequence[Row]) -> str:
    """A rates file as ECDC publishes it, from (country, week, age, value)."""
    return RATE_HEADER + "".join(
        f"syndromic,{country},{week},{indicator},{age},{value}\n"
        for country, week, age, value in rows
    )


def ili(*rows: Row) -> str:
    return rates("ILIconsultationrate", rows)


def sari(*rows: Row) -> str:
    return rates("SARIrate", rows)


def weekly(weeks: range, country: str = "Austria", factor: float = 1) -> list[Row]:
    """One row per week of 2026, each with its own value."""
    return [(country, f"2026-W{w:02d}", "total", (100 + w) * factor) for w in weeks]


class FakeResponse:
    def __init__(self, text: str = "", status: int = 200, payload: object = None):
        self.text = text
        self.status_code = status
        self.payload = payload

    def json(self) -> object:
        return self.payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


class FakeSession:
    """ECDC's repository: each :meth:`publish` is a new commit of the snapshot folder."""

    def __init__(self, files: dict[str, str] | None = None):
        self.commits: dict[str, dict[str, str]] = {}
        self.head: str | None = None
        self.downloads: list[str] = []
        self.api_headers: list[dict[str, str]] = []
        self.publish(files or {})

    def publish(self, files: dict[str, str]) -> str:
        """Add or replace snapshots; returns the commit."""
        before = self.commits[self.head] if self.head else {}
        self.head = f"commit{len(self.commits) + 1}"
        self.commits[self.head] = {**before, **files}
        return self.head

    def mount(self, prefix: str, adapter: object) -> None:
        pass

    def __enter__(self) -> "FakeSession":
        return self

    def __exit__(self, *args: object) -> None:
        pass

    def get(self, url: str, **kwargs: object) -> FakeResponse:
        if "api.github.com" in url:
            self.api_headers.append(kwargs["headers"])  # type: ignore[arg-type]
        if "/commits/" in url:
            if self.head is None:
                raise requests.ConnectionError("offline")
            return FakeResponse(self.head)
        if tree := re.search(r"/git/trees/(\w+):data/snapshots$", url):
            entries = [
                {"path": name, "size": len(text), "sha": blob(text)}
                for name, text in self.commits[tree[1]].items()
            ]
            return FakeResponse(payload={"tree": entries})
        raw = re.search(r"raw\.githubusercontent\.com/.*/(\w+)/data/snapshots/(.+)$", url)
        assert raw, url
        self.downloads.append(raw[2])
        files = self.commits[raw[1]]
        return FakeResponse(files[raw[2]]) if raw[2] in files else FakeResponse(status=404)


def blob(text: str) -> str:
    """Git's hash of a file."""
    content = text.encode()
    return hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest()


def run(data_dir: Path, session: FakeSession, **kwargs: object) -> Report:
    return import_vintages.import_vintages(data_dir, session, **kwargs)  # type: ignore[arg-type]


def store_files(data_dir: Path) -> dict[str, bytes]:
    """Content of every file of the store."""
    return {
        str(p.relative_to(data_dir)): p.read_bytes() for p in data_dir.rglob("*") if p.is_file()
    }


def stored(data_dir: Path, file: str, vintage: str) -> dict[tuple[str, ...], float]:
    """The release rebuilt from what is on disk: {(country, week, age): value}."""
    log, _ = read_store(data_dir, file)
    release = store.rebuild(log, vintage)
    columns = ["countryname", "yearweek", "age"]
    return dict(
        zip(release[columns].itertuples(index=False, name=None), release["value"], strict=True)
    )


def added(data_dir: Path, file: str, vintage: str) -> dict[tuple[str, str, str], str]:
    """The log rows of one release, as text: {(country, week, age): value}."""
    log = pd.read_csv(
        data_dir / store.year_file(file, date.fromisoformat(vintage).year),
        dtype=str,
        keep_default_na=False,
    )
    log = log[log["vintage"] == vintage]
    return {(r.countryname, r.yearweek, r.age): r.value for r in log.itertuples(index=False)}


def releases(data_dir: Path, file: str) -> dict[str, dict[str, str]]:
    df = pd.read_csv(data_dir / store.RELEASES_FILE, dtype=str, keep_default_na=False)
    assert list(df.columns) == store.RELEASE_COLUMNS
    return df[df["file"] == file].set_index("vintage").to_dict("index")


# Austria's ILI rates on 2026-12-11 and 2026-12-18 (the spec's example)
DEC11_ROWS: list[Row] = [
    ("Austria", "2026-W48", "0-4", 1500.7),
    ("Austria", "2026-W48", "total", 3838.6),
    ("Austria", "2026-W49", "0-4", 4849),
    ("Austria", "2026-W49", "total", 4175.5),
]
DEC18_ROWS: list[Row] = [
    ("Austria", "2026-W48", "0-4", 1500.7),
    ("Austria", "2026-W48", "total", 3838.6),
    ("Austria", "2026-W49", "0-4", 5077.8),
    ("Austria", "2026-W49", "total", 4160.2),
    ("Austria", "2026-W50", "0-4", 2012.8),
    ("Austria", "2026-W50", "total", 3783.7),
]
DEC11 = ili(*DEC11_ROWS)
DEC18 = ili(*DEC18_ROWS)
# As ECDC published it: the previous release's rows and the new ones
DOUBLED = ili(*DEC11_ROWS, *DEC18_ROWS)

LOG_2026 = """\
countryname,yearweek,indicator,age,value,vintage
Austria,2026-W48,ILIconsultationrate,0-4,1500.7,2026-12-11
Austria,2026-W48,ILIconsultationrate,total,3838.6,2026-12-11
Austria,2026-W49,ILIconsultationrate,0-4,4849,2026-12-11
Austria,2026-W49,ILIconsultationrate,total,4175.5,2026-12-11
Austria,2026-W49,ILIconsultationrate,0-4,5077.8,2026-12-18
Austria,2026-W49,ILIconsultationrate,total,4160.2,2026-12-18
Austria,2026-W50,ILIconsultationrate,0-4,2012.8,2026-12-18
Austria,2026-W50,ILIconsultationrate,total,3783.7,2026-12-18
"""


@pytest.fixture
def imported(tmp_path):
    """A session with the releases of 2026-12-11 and 2026-12-18, both imported."""
    session = FakeSession({f"2026-12-11_{ILI}": DEC11, f"2026-12-18_{ILI}": DEC18})
    assert run(tmp_path, session).errors == []
    session.downloads.clear()
    return session


def ili_log(data_dir: Path, year: int = 2026) -> Path:
    return data_dir / store.year_file(ILI, year)


# --- importing --------------------------------------------------------------


def test_imports_releases_oldest_first(tmp_path):
    session = FakeSession({f"2026-12-18_{ILI}": DEC18, f"2026-12-11_{ILI}": DEC11})

    report = run(tmp_path, session)

    assert ili_log(tmp_path).read_text() == LOG_2026
    common = {"ecdc_commit": "commit1", "status": "ok", "note": "", "file": ILI, "rows": "4"}
    assert releases(tmp_path, ILI) == {
        "2026-12-11": {**common, "blob": blob(DEC11)},
        "2026-12-18": {**common, "blob": blob(DEC18)},
    }
    assert len(report.imported) == 2
    assert (report.warnings, report.errors) == ([], [])


def test_second_run_changes_nothing(tmp_path, imported):
    before = store_files(tmp_path)

    report = run(tmp_path, imported)

    assert report == Report()
    assert store_files(tmp_path) == before
    assert imported.downloads == []


def test_new_year_leaves_old_file_untouched(tmp_path, imported):
    revised = [*DEC18_ROWS, ("Austria", "2026-W51", "total", 3671)]
    imported.publish({f"2026-12-24_{ILI}": ili(*revised)})
    run(tmp_path, imported)
    before = ili_log(tmp_path).read_bytes()
    imported.publish(
        {f"2027-01-08_{ILI}": ili(*DEC18_ROWS, ("Austria", "2026-W51", "total", 3702.5))}
    )

    assert run(tmp_path, imported).errors == []

    assert ili_log(tmp_path, 2027).read_text() == (
        "countryname,yearweek,indicator,age,value,vintage\n"
        "Austria,2026-W51,ILIconsultationrate,total,3702.5,2027-01-08\n"
    )
    assert ili_log(tmp_path).read_bytes() == before
    w51 = ("Austria", "2026-W51", "total")
    assert stored(tmp_path, ILI, "2026-12-31")[w51] == 3671
    assert stored(tmp_path, ILI, "2027-01-08")[w51] == 3702.5


def test_virology_and_several_countries(tmp_path):
    first = VIROLOGY_HEADER + (
        "s,Austria,2026-W49,Influenza,Influenza,total,tests,total,150\n"
        "s,Austria,2026-W49,Influenza,Influenza A,A(H1)pdm09,detections,total,16\n"
        "s,Italy,2026-W49,Influenza,Influenza,total,tests,total,150\n"
    )
    second = first.replace("total,16\n", "total,17\n")
    session = FakeSession({f"2026-12-11_{SENTINEL}": first, f"2026-12-18_{SENTINEL}": second})

    assert run(tmp_path, session).errors == []

    # Sorted by indicator, then by the other key columns
    assert (tmp_path / store.year_file(SENTINEL, 2026)).read_text() == (
        "countryname,yearweek,pathogen,pathogentype,pathogensubtype,indicator,age,value,vintage\n"
        "Austria,2026-W49,Influenza,Influenza A,A(H1)pdm09,detections,total,16,2026-12-11\n"
        "Austria,2026-W49,Influenza,Influenza,total,tests,total,150,2026-12-11\n"
        "Italy,2026-W49,Influenza,Influenza,total,tests,total,150,2026-12-11\n"
        "Austria,2026-W49,Influenza,Influenza A,A(H1)pdm09,detections,total,17,2026-12-18\n"
    )


def test_blank_values_names_and_empty_files(tmp_path):
    header = VIROLOGY_HEADER
    row = "s,Italy,2023-W46,Influenza,Influenza,total,{},total,{}\n"
    text = header + row.format("tests", 50) + row.format("detections", "")
    session = FakeSession(
        {
            "2023-11-24_sentineltestsDetectionsPositivity.csv": "",
            "2023-12-01_sentineltestsDetectionsPositivity.csv": text,
            "2023-12-01_variants.csv": "unrelated\n",
            "README.md": "unrelated\n",
        }
    )

    assert run(tmp_path, session).errors == []

    assert set(store_files(tmp_path)) == {
        "vintages/releases.csv",
        "vintages/sentinelTestsDetectionsPositivity/2023.csv",
    }
    assert list(releases(tmp_path, SENTINEL)) == ["2023-12-01"]
    log, _ = read_store(tmp_path, SENTINEL)
    assert log[["indicator", "value"]].values.tolist() == [["tests", 50.0]]


def test_missing_column_is_an_error_and_extra_ones_are_dropped(tmp_path):
    extra = DEC11.replace("value\n", "value,new\n").replace("4849\n", "4849,x\n")
    missing = DEC18.replace(",age,", ",agegroup,")
    session = FakeSession({f"2026-12-11_{ILI}": extra, f"2026-12-18_{ILI}": missing})

    (error,) = run(tmp_path, session).errors

    assert ILI in error and "2026-12-18" in error and "'age'" in error
    assert len(stored(tmp_path, ILI, "2026-12-18")) == 4


def test_values_are_read_exactly(tmp_path):
    # pd.to_numeric reads this one as 0.2106053351110692
    session = FakeSession(
        {f"2026-12-11_{ILI}": ili(("Austria", "2026-W49", "total", "0.21060533511106927"))}
    )
    run(tmp_path, session)
    assert added(tmp_path, ILI, "2026-12-11") == {
        ("Austria", "2026-W49", "total"): "0.21060533511106927"
    }


# --- repeated rows ----------------------------------------------------------


def test_repeated_rows_are_repaired_and_noted(tmp_path, recwarn):
    session = FakeSession({f"2026-12-11_{ILI}": DEC11, f"2026-12-18_{ILI}": DOUBLED})

    assert run(tmp_path, session).errors == []

    assert ili_log(tmp_path).read_text() == LOG_2026
    record = releases(tmp_path, ILI)["2026-12-18"]
    assert (record["status"], record["rows"]) == ("repaired", "4")
    assert record["note"].startswith("ECDC published 4 repeated rows")
    assert "once" not in record["note"]
    assert [str(w.message) for w in recwarn] == []


def test_clean_release_after_a_doubled_one(tmp_path):
    dec24 = ili(*DEC18_ROWS[:-1], ("Austria", "2026-W50", "total", 3790))
    session = FakeSession(
        {f"2026-12-11_{ILI}": DEC11, f"2026-12-18_{ILI}": DOUBLED, f"2026-12-24_{ILI}": dec24}
    )

    report = run(tmp_path, session)

    assert (report.warnings, report.errors) == ([], [])
    assert releases(tmp_path, ILI)["2026-12-24"]["status"] == "ok"
    assert added(tmp_path, ILI, "2026-12-24") == {("Austria", "2026-W50", "total"): "3790"}


def test_withdrawal_hidden_by_doubling_is_noted(tmp_path):
    withdrawn = ("Austria", "2026-W48", "total")
    kept = [row for row in DEC18_ROWS if row[:3] != withdrawn]
    session = FakeSession(
        {
            f"2026-12-11_{ILI}": DEC11,
            f"2026-12-18_{ILI}": ili(*DEC11_ROWS, *kept),
        }
    )
    run(tmp_path, session)
    assert stored(tmp_path, ILI, "2026-12-18")[withdrawn] == 3838.6
    note = releases(tmp_path, ILI)["2026-12-18"]["note"]
    assert "repeated rows" in note
    assert "1 row of the previous release appears only once" in note

    session.publish({f"2026-12-24_{ILI}": ili(*kept)})
    # One row of six is a 17% loss in this small file
    decisions = {(ILI, "2026-12-24"): ("accepted", "small file")}
    assert run(tmp_path, session, decisions=decisions).errors == []
    assert added(tmp_path, ILI, "2026-12-24") == {withdrawn: ""}


def test_few_repeated_rows_are_not_read_as_a_doubled_file(tmp_path):
    text = ili(*DEC11_ROWS, DEC11_ROWS[0])
    session = FakeSession({f"2026-12-11_{ILI}": DEC11, f"2026-12-18_{ILI}": text})
    run(tmp_path, session)
    note = releases(tmp_path, ILI)["2026-12-18"]["note"]
    assert "1 repeated rows" in note
    assert "only once" not in note


def test_several_hidden_withdrawals_are_counted(tmp_path):
    session = FakeSession(
        {
            f"2026-12-11_{ILI}": TWENTY,
            f"2026-12-18_{ILI}": ili(*weekly(range(1, 21)), *weekly(range(3, 21))),
        }
    )
    run(tmp_path, session)
    note = releases(tmp_path, ILI)["2026-12-18"]["note"]
    assert "2 rows of the previous release appear only once" in note


def test_ecdc_repairs_the_doubled_file_later(tmp_path):
    session = FakeSession({f"2026-12-11_{ILI}": DEC11, f"2026-12-18_{ILI}": DOUBLED})
    run(tmp_path, session)
    before = store_files(tmp_path)
    session.publish({f"2026-12-18_{ILI}": DEC18})

    report = run(tmp_path, session)
    assert len(report.warnings) == 1
    assert ILI in report.warnings[0] and "2026-12-18" in report.warnings[0]
    assert report.errors == []
    assert store_files(tmp_path) == before

    assert run(tmp_path, session, rebuild=ILI).errors == []
    assert store_files(tmp_path) == before


def test_unresolvable_rows_stop_only_that_file(tmp_path, monkeypatch, capsys):
    bad = ili(*DEC18_ROWS, ("Austria", "2026-W50", "total", 1))
    session = FakeSession(
        {
            f"2026-12-11_{ILI}": DEC11,
            f"2026-12-18_{ILI}": bad,
            f"2026-12-24_{ILI}": DEC18,
            f"2026-12-18_{SARI}": sari(("Austria", "2026-W50", "total", 5)),
        }
    )
    monkeypatch.setattr(import_vintages.requests, "Session", lambda: session)

    assert main(["--data-dir", str(tmp_path)]) == 1

    errors = capsys.readouterr().err.splitlines()
    assert len(errors) == 1
    assert ILI in errors[0] and "2026-12-18" in errors[0]
    assert list(releases(tmp_path, ILI)) == ["2026-12-11"]
    assert list(releases(tmp_path, SARI)) == ["2026-12-18"]


# --- units, scale and lost rows ---------------------------------------------


def test_units_do_not_appear_as_revisions(tmp_path):
    session = FakeSession(
        {
            f"2025-10-17_{SARI}": sari(("Greece", "2025-W41", "total", 3800)),
            f"2025-10-24_{SARI}": sari(("Greece", "2025-W41", "total", 3.8)),
        }
    )
    assert run(tmp_path, session).errors == []
    record = releases(tmp_path, SARI)["2025-10-24"]
    assert (record["rows"], record["status"]) == ("0", "ok")
    assert stored(tmp_path, SARI, "2025-10-24") == {("Greece", "2025-W41", "total"): 3800}


@pytest.mark.parametrize("decision", [None, ("accepted", "looks fine")])
def test_scale_change_is_refused(tmp_path, decision):
    session = FakeSession({f"2026-12-11_{ILI}": ili(*weekly(range(1, 4)))})
    run(tmp_path, session)
    before = store_files(tmp_path)
    session.publish({f"2026-12-18_{ILI}": ili(*weekly(range(1, 4), factor=1000))})

    decisions = {(ILI, "2026-12-18"): decision} if decision else None
    (error,) = run(tmp_path, session, decisions=decisions).errors

    assert "2026-12-18" in error and "changed scale" in error
    assert store_files(tmp_path) == before


TWENTY = ili(*weekly(range(1, 21)))
TRUNCATED = ili(*weekly(range(1, 18)))


def test_truncated_release_is_refused(tmp_path):
    session = FakeSession({f"2026-12-11_{ILI}": TWENTY})
    run(tmp_path, session)
    before = store_files(tmp_path)

    session.publish({f"2026-12-18_{ILI}": TRUNCATED})
    (error,) = run(tmp_path, session).errors
    assert re.search(r"2026-12-18.*15%", error)
    assert store_files(tmp_path) == before

    session.publish({f"2026-12-18_{ILI}": ili(*weekly(range(1, 19)))})
    assert run(tmp_path, session).errors == []
    assert len(stored(tmp_path, ILI, "2026-12-18")) == 18


def test_new_rows_do_not_make_up_for_lost_ones(tmp_path):
    text = ili(*weekly(range(1, 18)), *weekly(range(1, 11), country="Italy"))
    session = FakeSession({f"2026-12-11_{ILI}": TWENTY, f"2026-12-18_{ILI}": text})
    (error,) = run(tmp_path, session).errors
    assert "15%" in error


def test_trimmed_weeks_are_not_a_loss(tmp_path):
    session = FakeSession(
        {f"2026-12-11_{ILI}": TWENTY, f"2026-12-18_{ILI}": ili(*weekly(range(11, 21)))}
    )
    assert run(tmp_path, session).errors == []
    assert added(tmp_path, ILI, "2026-12-18") == {
        ("Austria", f"2026-W{w:02d}", "total"): "" for w in range(1, 11)
    }


# --- decisions --------------------------------------------------------------


def test_accept(tmp_path):
    session = FakeSession({f"2026-12-11_{ILI}": TWENTY, f"2026-12-18_{ILI}": TRUNCATED})
    decisions = {(ILI, "2026-12-18"): ("accepted", "ECDC removed three weeks")}
    assert run(tmp_path, session, decisions=decisions).errors == []
    record = releases(tmp_path, ILI)["2026-12-18"]
    assert (record["status"], record["rows"]) == ("accepted", "3")
    assert record["note"] == "ECDC removed three weeks"
    assert len(stored(tmp_path, ILI, "2026-12-18")) == 17


def test_accepted_release_that_was_repaired_notes_both(tmp_path):
    kept = weekly(range(1, 18))
    session = FakeSession({f"2026-12-11_{ILI}": TWENTY, f"2026-12-18_{ILI}": ili(*kept, *kept)})
    decisions = {(ILI, "2026-12-18"): ("accepted", "ECDC removed three weeks")}
    run(tmp_path, session, decisions=decisions)
    note = releases(tmp_path, ILI)["2026-12-18"]["note"]
    assert note.startswith("ECDC removed three weeks; repair: ECDC published 17 repeated")

    before = store_files(tmp_path)
    assert run(tmp_path, session, rebuild=ILI).errors == []
    assert store_files(tmp_path) == before


def test_stale_repair_text_is_replaced(tmp_path):
    """Skipping the release before an accepted one changes its count of withdrawals."""
    full, kept = weekly(range(1, 21)), weekly(range(1, 18))
    session = FakeSession(
        {
            f"2026-12-04_{ILI}": ili(*kept),
            f"2026-12-11_{ILI}": ili(*full),
            f"2026-12-18_{ILI}": ili(*full, *kept),
        }
    )
    decisions = {(ILI, "2026-12-18"): ("accepted", "checked by hand")}
    run(tmp_path, session, decisions=decisions)
    assert "3 rows of the previous" in releases(tmp_path, ILI)["2026-12-18"]["note"]

    decisions = {(ILI, "2026-12-11"): ("skipped", "wrong file")}
    assert run(tmp_path, session, decisions=decisions).errors == []
    note = releases(tmp_path, ILI)["2026-12-18"]["note"]
    assert note.startswith("checked by hand; repair: ECDC published 17 repeated rows")
    assert note.count("repeated rows") == 1
    assert "previous release appear" not in note

    before = store_files(tmp_path)
    run(tmp_path, session, rebuild=ILI)
    assert store_files(tmp_path) == before


def test_reason_cannot_imitate_a_repair_note(tmp_path):
    session = FakeSession({f"2026-12-11_{ILI}": DEC11})
    decisions = {(ILI, "2026-12-11"): ("accepted", "odd; repair: none")}
    (error,) = run(tmp_path, session, decisions=decisions).errors
    assert "; repair: " in error
    assert store_files(tmp_path) == {}


def test_accepting_a_skipped_release_reads_ecdcs_current_version(tmp_path):
    fixed = ili(*weekly(range(1, 22)))
    session = FakeSession({f"2026-12-11_{ILI}": TWENTY, f"2026-12-18_{ILI}": TRUNCATED})
    decisions = {(ILI, "2026-12-18"): ("skipped", "truncated")}
    run(tmp_path, session, decisions=decisions)
    session.publish({f"2026-12-18_{ILI}": fixed})

    (warning,) = run(tmp_path, session).warnings
    assert "2026-12-18" in warning and "--accept" in warning

    decisions = {(ILI, "2026-12-18"): ("accepted", "ECDC repaired it")}
    report = run(tmp_path, session, decisions=decisions)
    assert (report.warnings, report.errors) == ([], [])
    records = releases(tmp_path, ILI)
    assert records["2026-12-11"]["ecdc_commit"] == "commit1"
    record = records["2026-12-18"]
    assert (record["ecdc_commit"], record["blob"]) == ("commit2", blob(fixed))
    assert (record["status"], record["note"]) == ("accepted", "ECDC repaired it")
    assert len(stored(tmp_path, ILI, "2026-12-18")) == 21

    # Now it is stored: later changes are left out, even if accepted again
    session.publish({f"2026-12-18_{ILI}": TWENTY})
    (warning,) = run(tmp_path, session).warnings
    assert "--accept" not in warning
    assert run(tmp_path, session, decisions=decisions).errors == []
    assert releases(tmp_path, ILI)["2026-12-18"] == record


def test_accepting_a_skipped_release_ecdc_has_removed(tmp_path):
    session = FakeSession({f"2026-12-11_{ILI}": TWENTY, f"2026-12-18_{ILI}": TRUNCATED})
    run(tmp_path, session, decisions={(ILI, "2026-12-18"): ("skipped", "truncated")})
    session.commits["commit2"] = {f"2026-12-11_{ILI}": TWENTY}
    session.head = "commit2"

    decisions = {(ILI, "2026-12-18"): ("accepted", "it was right")}
    assert run(tmp_path, session, decisions=decisions).errors == []
    assert releases(tmp_path, ILI)["2026-12-18"]["ecdc_commit"] == "commit1"
    assert len(stored(tmp_path, ILI, "2026-12-18")) == 17


def test_skip(tmp_path):
    session = FakeSession(
        {
            f"2026-12-11_{ILI}": TWENTY,
            f"2026-12-18_{ILI}": TRUNCATED,
            f"2026-12-24_{ILI}": ili(*weekly(range(1, 22))),
        }
    )
    decisions = {(ILI, "2026-12-18"): ("skipped", "truncated")}
    assert run(tmp_path, session, decisions=decisions).errors == []
    record = releases(tmp_path, ILI)["2026-12-18"]
    assert (record["status"], record["rows"], record["note"]) == ("skipped", "0", "truncated")
    assert record["blob"] == blob(TRUNCATED)
    # Compared with 2026-12-11: only the new week is a change
    assert added(tmp_path, ILI, "2026-12-24") == {("Austria", "2026-W21", "total"): "121"}


def test_skipping_a_stored_release_rebuilds_the_file(tmp_path, imported):
    imported.publish({f"2026-12-24_{ILI}": DEC18})
    run(tmp_path, imported)

    decisions = {(ILI, "2026-12-18"): ("skipped", "wrong file")}
    assert run(tmp_path, imported, decisions=decisions).errors == []

    records = releases(tmp_path, ILI)
    assert [r["status"] for r in records.values()] == ["ok", "skipped", "ok"]
    assert records["2026-12-18"]["ecdc_commit"] == "commit1"
    assert [r["rows"] for r in records.values()] == ["4", "0", "4"]
    assert set(added(tmp_path, ILI, "2026-12-24").values()) == {
        "5077.8",
        "4160.2",
        "2012.8",
        "3783.7",
    }


@pytest.mark.parametrize("file, day", [(ILI, "2026-12-12"), (SARI, "2026-12-11"), ("x.csv", "")])
def test_decision_needs_a_known_snapshot(tmp_path, file, day):
    session = FakeSession({f"2026-12-11_{ILI}": DEC11})
    report = run(tmp_path, session, decisions={(file, day): ("skipped", "why not")})
    assert report.imported == []
    assert len(report.errors) == 1
    assert file in report.errors[0] and day in report.errors[0]
    assert store_files(tmp_path) == {}


# --- changes in ECDC's folder and rebuilding --------------------------------


def test_changed_blob_is_reported_not_imported(tmp_path, imported):
    before = store_files(tmp_path)
    imported.publish({f"2026-12-11_{ILI}": DEC18})

    report = run(tmp_path, imported)

    assert len(report.warnings) == 1
    assert ILI in report.warnings[0] and "2026-12-11" in report.warnings[0]
    assert (report.imported, report.errors) == ([], [])
    assert store_files(tmp_path) == before
    assert imported.downloads == []


def test_late_snapshot_is_reported(tmp_path, imported):
    before = store_files(tmp_path)
    late = [("Austria", "2026-W48", "total", 2989.3)]
    imported.publish({f"2026-12-04_{ILI}": ili(*late)})

    report = run(tmp_path, imported)
    assert len(report.warnings) == 1
    assert "2026-12-04" in report.warnings[0] and "--rebuild" in report.warnings[0]
    assert store_files(tmp_path) == before

    report = run(tmp_path, imported, rebuild=ILI)
    assert (report.warnings, report.errors) == ([], [])
    records = releases(tmp_path, ILI)
    assert list(records) == ["2026-12-04", "2026-12-11", "2026-12-18"]
    assert [r["ecdc_commit"] for r in records.values()] == ["commit2", "commit1", "commit1"]
    assert stored(tmp_path, ILI, "2026-12-04") == {("Austria", "2026-W48", "total"): 2989.3}


def test_rebuild_is_identical(tmp_path):
    session = FakeSession(
        {
            f"2026-12-04_{ILI}": TWENTY,
            f"2026-12-11_{ILI}": ili(("Austria", "2026-W01", "total", 1)),
            f"2026-12-18_{ILI}": TRUNCATED,
            f"2026-12-18_{SARI}": sari(("Austria", "2026-W50", "total", 5)),
        }
    )
    decisions = {
        (ILI, "2026-12-11"): ("skipped", "one row, the rest is missing"),
        (ILI, "2026-12-18"): ("accepted", 'ECDC removed "three" weeks'),
    }
    assert run(tmp_path, session, decisions=decisions).errors == []
    session.publish({f"2027-01-08_{ILI}": TRUNCATED, f"2027-01-15_{ILI}": TWENTY})
    assert run(tmp_path, session).errors == []
    before = store_files(tmp_path)
    assert len(before) == 4

    assert run(tmp_path, session, rebuild=ILI).errors == []

    assert store_files(tmp_path) == before


def test_rebuild_finds_a_snapshot_ecdc_has_since_renamed(tmp_path):
    text = VIROLOGY_HEADER + "s,Italy,2023-W46,Influenza,Influenza,total,tests,total,50\n"
    session = FakeSession({"2023-12-01_sentineltestsDetectionsPositivity.csv": text})
    run(tmp_path, session)
    before = store_files(tmp_path)
    session.commits["commit2"] = {f"2023-12-01_{SENTINEL}": text}
    session.head = "commit2"

    assert run(tmp_path, session, rebuild=SENTINEL).errors == []
    assert store_files(tmp_path) == before


def test_failed_rebuild_leaves_the_store_as_it_was(tmp_path, imported):
    before = store_files(tmp_path)
    imported.publish({f"2026-12-04_{ILI}": ili(("Austria", "W48", "total", 1))})
    (error,) = run(tmp_path, imported, rebuild=ILI).errors
    assert "2026-12-04" in error
    assert store_files(tmp_path) == before


def test_rebuild_removes_yearly_files_no_longer_needed(tmp_path, imported):
    imported.publish({f"2027-01-08_{ILI}": ili(*DEC18_ROWS, ("Austria", "2027-W01", "total", 5))})
    run(tmp_path, imported)
    assert ili_log(tmp_path, 2027).exists()
    decisions = {(ILI, "2027-01-08"): ("skipped", "wrong file")}
    assert run(tmp_path, imported, decisions=decisions).errors == []
    assert not ili_log(tmp_path, 2027).exists()
    assert ili_log(tmp_path).read_text() == LOG_2026


def test_inconsistent_store_stops(tmp_path, imported):
    path = ili_log(tmp_path)
    path.write_text("".join(path.read_text().splitlines(keepends=True)[:-1]))
    before = store_files(tmp_path)
    imported.publish({f"2026-12-24_{ILI}": DEC18})

    with pytest.raises(ValidationError, match="--rebuild"):
        read_store(tmp_path, ILI)
    (error,) = run(tmp_path, imported).errors

    assert "--rebuild" in error
    assert store_files(tmp_path) == before


@pytest.mark.parametrize("interrupted_at", ["2027.csv", "releases.csv"])
def test_interrupted_rebuild_is_refused_until_rebuilt(tmp_path, monkeypatch, interrupted_at):
    """The rebuild changes values but not the number of rows per release."""
    session = FakeSession(
        {
            f"2026-12-04_{ILI}": TWENTY,
            f"2026-12-11_{ILI}": ili(("Austria", "2026-W01", "total", 1)),
            f"2026-12-18_{ILI}": TRUNCATED,
            f"2027-01-08_{ILI}": TWENTY,
        }
    )
    decisions = {
        (ILI, "2026-12-11"): ("skipped", "one row"),
        (ILI, "2026-12-18"): ("accepted", "ECDC removed three weeks"),
    }
    data_dir, expected_dir = tmp_path / "data", tmp_path / "expected"
    run(data_dir, session, decisions=decisions)
    session.publish({f"2027-01-15_{ILI}": ili(*weekly(range(1, 22)))})

    # The importer now reads values ten times larger, as after a fix to the units
    normalize = import_vintages.normalize_snapshot
    monkeypatch.setattr(
        import_vintages,
        "normalize_snapshot",
        lambda df, vintage: normalize(df, vintage).assign(value=lambda d: d["value"] * 10),
    )
    session.head = "commit1"
    run(expected_dir, session, decisions=decisions)

    swap = Path.replace

    def interrupted(self: Path, target: Path) -> Path:
        if target.name == interrupted_at:
            raise KeyboardInterrupt
        return swap(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", interrupted)
        with pytest.raises(KeyboardInterrupt):
            run(data_dir, session, rebuild=ILI)

    before = store_files(data_dir)
    session.head = "commit2"
    with pytest.raises(ValidationError, match=f"--rebuild {ILI}"):
        read_store(data_dir, ILI)
    (error,) = run(data_dir, session).errors
    assert f"--rebuild {ILI}" in error
    assert "repeat the --skip or --accept" in error
    assert store_files(data_dir) == before

    session.head = "commit1"
    assert run(data_dir, session, rebuild=ILI).errors == []
    assert store_files(data_dir) == store_files(expected_dir)


def test_import_interrupted_before_the_release_list_is_detected(tmp_path, imported, monkeypatch):
    imported.publish({f"2026-12-24_{ILI}": DEC11})
    decisions = {(ILI, "2026-12-24"): ("accepted", "back to the old file")}

    def interrupted(*args: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(import_vintages, "_write_releases", interrupted)
        with pytest.raises(KeyboardInterrupt):
            run(tmp_path, imported, decisions=decisions)

    (error,) = run(tmp_path, imported).errors
    assert "2026-12-24" in error and "--rebuild" in error
    assert run(tmp_path, imported, rebuild=ILI, decisions=decisions).errors == []
    assert stored(tmp_path, ILI, "2026-12-24") == stored(tmp_path, ILI, "2026-12-11")


# --- access to ECDC and command line ----------------------------------------


def test_stops_when_the_commit_is_unknown(tmp_path, capsys):
    session = FakeSession({f"2026-12-11_{ILI}": DEC11})
    session.head = None
    report = run(tmp_path, session)
    assert len(report.errors) == 1
    assert "commit" in report.errors[0] and "offline" in report.errors[0]
    assert "using main" not in capsys.readouterr().out
    assert store_files(tmp_path) == {}


def test_failed_download_stops_only_that_file(tmp_path, monkeypatch):
    session = FakeSession(
        {
            f"2026-12-11_{ILI}": DEC11,
            f"2026-12-18_{SARI}": sari(("Austria", "2026-W50", "total", 5)),
        }
    )
    get = session.get

    def failing(url: str, **kwargs: object) -> FakeResponse:
        return FakeResponse(status=500) if url.endswith(f"_{ILI}") else get(url, **kwargs)

    monkeypatch.setattr(session, "get", failing)
    report = run(tmp_path, session)
    assert len(report.errors) == 1
    assert ILI in report.errors[0] and "2026-12-11" in report.errors[0]
    assert list(releases(tmp_path, SARI)) == ["2026-12-18"]


def test_token_is_sent_when_set(tmp_path, monkeypatch):
    session = FakeSession()
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    run(tmp_path, session)
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    run(tmp_path, session)
    # The commit and the folder listing, on each run
    tokens = [headers.get("Authorization") for headers in session.api_headers]
    assert tokens == [None, None, "Bearer secret", "Bearer secret"]


def test_main_prints_and_writes_a_summary(tmp_path, monkeypatch, capsys):
    session = FakeSession({f"2026-12-11_{ILI}": DEC11, f"2026-12-18_{ILI}": DOUBLED})
    monkeypatch.setattr(import_vintages.requests, "Session", lambda: session)
    data_dir, summary = tmp_path / "data", tmp_path / "summary.md"
    argv = ["--data-dir", str(data_dir), "--summary-file", str(summary)]

    assert main(argv) == 0
    assert "2026-12-18" in summary.read_text() and "repaired" in summary.read_text()
    capsys.readouterr()

    session.publish({f"2026-12-18_{ILI}": DEC18})
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert [line for line in out.splitlines() if line.startswith("::warning::")]

    decision = ["--skip", ILI, "2026-12-18", "--reason", "doubled"]
    assert main([*argv, *decision]) == 0
    assert releases(data_dir, ILI)["2026-12-18"]["status"] == "skipped"
    assert main([*argv, "--rebuild", ILI]) == 0
    assert releases(data_dir, ILI)["2026-12-18"]["note"] == "doubled"


@pytest.mark.parametrize("option", ["--skip", "--accept"])
def test_main_requires_a_reason(option, capsys):
    with pytest.raises(SystemExit):
        main([option, ILI, "2026-12-18"])
    assert "--reason" in capsys.readouterr().err


def test_help_says_what_accept_does_with_a_repaired_release(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "more than 10% of the rows; also brings in a skipped release" in text


# --- --check ----------------------------------------------------------------


@pytest.fixture
def no_requests(monkeypatch):
    def session() -> None:
        raise AssertionError("--check must not contact ECDC")

    monkeypatch.setattr(import_vintages.requests, "Session", session)


def test_check_accepts_a_consistent_store(tmp_path, imported, no_requests, capsys):
    # A refused release leaves the completed ones before it
    imported.publish({f"2026-12-24_{ILI}": ili(*DEC18_ROWS[:1])})
    assert run(tmp_path, imported).errors
    before = store_files(tmp_path)
    assert main(["--data-dir", str(tmp_path), "--check"]) == 0
    assert capsys.readouterr().err == ""
    assert store_files(tmp_path) == before


def test_check_accepts_a_missing_store(tmp_path, no_requests):
    assert main(["--data-dir", str(tmp_path), "--check"]) == 0


def test_check_reports_an_import_that_died_before_the_release_list(
    tmp_path, imported, monkeypatch, no_requests, capsys
):
    imported.publish({f"2027-01-08_{ILI}": ili(*DEC18_ROWS, ("Austria", "2026-W51", "total", 1))})

    def killed(*args: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(import_vintages, "_write_releases", killed)
        with pytest.raises(KeyboardInterrupt):
            run(tmp_path, imported)

    assert main(["--data-dir", str(tmp_path), "--check"]) == 1
    error = capsys.readouterr().err
    assert ILI in error and "2027-01-08" in error


@pytest.mark.parametrize(
    "other", [["--rebuild", ILI], ["--skip", ILI, "2026-12-18", "--reason", "x"]]
)
def test_check_changes_nothing_so_it_excludes_other_options(other, no_requests, capsys):
    with pytest.raises(SystemExit):
        main(["--check", *other])
    assert "--check" in capsys.readouterr().err
