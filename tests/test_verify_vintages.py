"""Tests for scripts/verify_vintages.py (temporary, like the script)."""

from datetime import date
from pathlib import Path

import import_vintages
import pandas as pd
import pytest
import verify_vintages
from verify_vintages import main

from pyerviss import data_loader, store, vintages
from tests.test_import_vintages import ILI, SARI, SENTINEL, FakeSession, ili, run
from tests.test_vintages import DOUBLED, SNAPSHOTS

# The 2024-11-08 file has lost Malta's row, 1 of 3: the importer needs a decision
ACCEPT = {(ILI, "2024-11-08"): ("accepted", "small test file")}


@pytest.fixture
def ecdc(tmp_path, monkeypatch) -> FakeSession:
    """ECDC's repository with the snapshots of test_vintages and a doubled one.

    The importer and the package's own reader see the same files.
    """
    session = FakeSession({**SNAPSHOTS, f"2024-11-15_{ILI}": DOUBLED})

    def files() -> dict[str, str]:
        return session.commits[str(session.head)]

    def fetch_snapshot(name: str) -> Path:
        path = tmp_path / "downloads" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(files()[name])
        return path

    monkeypatch.setattr(
        vintages, "_tree_entries", lambda: [{"path": n, "size": len(t)} for n, t in files().items()]
    )
    monkeypatch.setattr(vintages, "fetch_snapshot", fetch_snapshot)
    return session


@pytest.fixture
def data_dir(tmp_path, ecdc) -> Path:
    """A data folder whose store has all of the snapshots."""
    folder = tmp_path / "data"
    assert run(folder, ecdc, decisions=ACCEPT).errors == []
    return folder


def edit(data_dir: Path, file: str, year: int, old: str, new: str) -> None:
    path = data_dir / store.year_file(file, year)
    text = path.read_text()
    assert text.count(old) == 1
    path.write_text(text.replace(old, new))


# --- comparing --------------------------------------------------------------


def test_good_store_passes(data_dir, capsys):
    assert main(["--data-dir", str(data_dir)]) == 0

    assert capsys.readouterr().out.splitlines() == [
        f"{ILI}: 3 releases compared, 0 skipped, no differences",
        f"{SARI}: 2 releases compared, 0 skipped, no differences",
        f"{SENTINEL}: 1 releases compared, 0 skipped, no differences",
        "SARITestsDetectionsPositivity.csv: 0 releases compared, 0 skipped, no differences",
    ]
    # Hundreds of parsed snapshots wouldn't fit in memory
    assert data_loader._frames == {}


def test_changed_value_fails(data_dir, capsys):
    edit(
        data_dir,
        ILI,
        2024,
        "2024-W44,ILIconsultationrate,total,22,",
        "2024-W44,ILIconsultationrate,total,22.1,",
    )

    assert main(["--data-dir", str(data_dir)]) == 1

    out = capsys.readouterr().out
    # Stored on 2024-11-08 and still valid on 2024-11-15, but not in the release before
    assert f"{ILI}: 3 releases compared, 0 skipped, DIFFERENCES" in out
    for vintage in ("2024-11-08", "2024-11-15"):
        assert f"{ILI} {vintage}: 1 rows differ" in out
    assert f"{ILI} 2024-11-01" not in out
    assert "Italy, 2024-W44, ILIconsultationrate, total: ECDC 22.0, stored 22.1" in out


def test_missing_and_extra_rows_differ(data_dir, capsys):
    # Same number of rows, so that only the comparison can notice
    edit(
        data_dir,
        SARI,
        2025,
        "Ireland,2024-W44,SARIrate,total,4400",
        "Italy,2024-W44,SARIrate,total,4400",
    )

    assert main(["--data-dir", str(data_dir)]) == 1

    out = capsys.readouterr().out
    assert f"{SARI} 2025-10-17: 2 rows differ" in out
    assert "Ireland, 2024-W44, SARIrate, total: ECDC 4400.0, stored no row" in out
    assert "Italy, 2024-W44, SARIrate, total: ECDC no row, stored 4400.0" in out


def test_at_most_five_example_rows():
    published = pd.DataFrame({"yearweek": [f"2024-W{w}" for w in range(10, 20)], "value": 1.0})
    count, *examples = verify_vintages.compare(published, published.assign(value=2.0), ["yearweek"])
    assert count == "10 rows differ"
    assert len(examples) == 5
    assert examples[0] == "2024-W10: ECDC 1.0, stored 2.0"


def test_store_that_does_not_match_its_release_list_fails(data_dir, capsys):
    path = data_dir / store.year_file(ILI, 2024)
    path.write_text("".join(path.read_text().splitlines(keepends=True)[:-1]))
    assert main(["--data-dir", str(data_dir)]) == 1
    assert "don't match releases.csv for 2024-11-15" in capsys.readouterr().out


# --- releases on one side only ----------------------------------------------


def test_skipped_releases_are_named_not_compared(tmp_path, ecdc, capsys):
    folder = tmp_path / "data"
    decisions = {**ACCEPT, (ILI, "2024-11-01"): ("skipped", "test")}
    assert run(folder, ecdc, decisions=decisions).errors == []

    assert main(["--data-dir", str(folder)]) == 0

    line = capsys.readouterr().out.splitlines()[0]
    assert line == f"{ILI}: 2 releases compared, 1 skipped (2024-11-01), no differences"


def test_snapshot_missing_from_the_store_fails_with_the_likely_reason(data_dir, ecdc, capsys):
    ecdc.publish({f"2024-11-22_{ILI}": DOUBLED})

    assert main(["--data-dir", str(data_dir)]) == 1

    out = capsys.readouterr().out
    assert f"{ILI}: snapshots not in releases.csv: 2024-11-22" in out
    assert "published or changed" in out and "commit1" in out


def test_release_ecdc_no_longer_lists_fails(data_dir, ecdc, capsys):
    del ecdc.commits[ecdc.head][f"2024-11-01_{SENTINEL}"]
    assert main(["--data-dir", str(data_dir)]) == 1
    assert f"{SENTINEL}: releases ECDC no longer lists: 2024-11-01" in capsys.readouterr().out


def test_snapshot_that_cannot_be_read_fails(data_dir, ecdc, capsys):
    ecdc.publish({f"2024-11-15_{ILI}": DOUBLED.replace(",21\n", ",99\n")})

    assert main(["--data-dir", str(data_dir)]) == 1

    out = capsys.readouterr().out
    assert f"{ILI} 2024-11-15: could not read ECDC's snapshot" in out
    assert f"{ILI}: 2 releases compared" in out


def test_comparing_nothing_fails(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(vintages, "_tree_entries", lambda: [])
    assert main(["--data-dir", str(tmp_path)]) == 1
    assert "no release was compared" in capsys.readouterr().out


def test_writes_the_same_to_the_summary_file(data_dir, tmp_path, capsys):
    summary = tmp_path / "summary.md"
    summary.write_text("before\n")
    main(["--data-dir", str(data_dir), "--summary-file", str(summary)])
    lines = summary.read_text().splitlines()
    assert lines[0] == "before"
    for line in capsys.readouterr().out.splitlines():
        assert f"- {line}" in lines


# --- describing the store ---------------------------------------------------


def norway(*weeks: str, value: float = 5) -> str:
    return ili(
        *[("Norway", week, "total", value) for week in weeks],
        # Not counted: another age, another country, weeks outside the season
        ("Norway", "2024-W01", "0-4", 1),
        ("Austria", "2023-W45", "total", 1),
        *[("Austria", f"2025-W{w}", "total", w) for w in range(10, 50)],
        ("Norway", "2023-W39", "total", 1),
        ("Norway", "2024-W40", "total", 1),
    )


def norway_line(data_dir: Path, session: FakeSession, **kwargs: object) -> str:
    assert run(data_dir, session, **kwargs).errors == []
    return next(line for line in verify_vintages.describe(data_dir) if "Norway" in line)


def test_norway_weeks_with_last_and_withdrawal_dates(tmp_path):
    session = FakeSession(
        {
            f"2024-10-04_{ILI}": norway("2023-W40", "2023-W41"),
            f"2024-10-11_{ILI}": norway("2023-W41", "2024-W39"),
            f"2024-10-18_{ILI}": norway("2023-W41", value=6),
            f"2024-10-25_{ILI}": norway("2023-W41", value=6),
            f"2024-11-08_{ILI}": norway(),
            f"2024-11-15_{ILI}": norway(),
        }
    )
    # A skipped release says nothing: Norway is still there on 2024-10-25, gone on 2024-11-08
    session.publish({f"2024-11-01_{ILI}": norway()})
    line = norway_line(tmp_path, session, decisions={(ILI, "2024-11-01"): ("skipped", "test")})
    assert line == (
        "Norway, ILIconsultationrate, total, 2023-W40 to 2024-W39: 3 of 52 weeks stored; "
        "last with a value on 2024-10-25 (1 weeks), gone from 2024-11-08"
    )


def test_norway_weeks_still_in_the_latest_release(tmp_path):
    session = FakeSession({f"2024-10-04_{ILI}": norway("2023-W40")})
    assert norway_line(tmp_path, session).endswith(
        "last with a value on 2024-10-04 (1 weeks), the latest release"
    )


def test_norway_never_stored(tmp_path):
    session = FakeSession({f"2024-10-04_{ILI}": norway()})
    assert norway_line(tmp_path, session).endswith("0 of 52 weeks stored")


def test_describe_lists_sizes_releases_and_repairs(data_dir, tmp_path, capsys):
    leftover = data_dir / "vintages" / "ILIARIRates" / "2024.csv.partial"
    leftover.write_bytes(b"x" * 1_500_000)
    summary = tmp_path / "summary.md"

    assert main(["--data-dir", str(data_dir), "--describe", "--summary-file", str(summary)]) == 0

    out = capsys.readouterr().out
    assert "vintages/ILIARIRates/2024.csv.partial: 1.50 MB" in out
    assert "vintages/releases.csv: 0.00 MB" in out
    assert f"{ILI}: 3 releases, 2024-11-01 to 2024-11-15; repaired: 2024-11-15" in out
    assert "accepted: 2024-11-08" in out
    assert "## The store" in summary.read_text()


def test_describe_works_on_a_broken_or_missing_store(data_dir, tmp_path):
    (data_dir / "vintages" / "ILIARIRates" / import_vintages.REBUILD_MARKER).touch()
    lines = verify_vintages.describe(data_dir)
    assert any("interrupted" in line for line in lines)
    assert any(line.startswith(f"{SARI}: 2 releases") for line in lines)
    assert f"{ILI}: no releases" in verify_vintages.describe(tmp_path / "nothing")


def test_two_snapshots_of_one_date_count_once(data_dir, ecdc, capsys):
    """Names differing only in case: the package and the importer both use the last one."""
    index = vintages.snapshot_index()
    assert index[SARI][0][0] == date(2025, 10, 17)
    ecdc.commits[ecdc.head][f"2025-10-17_{SARI.upper()}"] = "broken\n"
    assert main(["--data-dir", str(data_dir)]) == 0
    assert f"{SARI}: 2 releases compared" in capsys.readouterr().out
