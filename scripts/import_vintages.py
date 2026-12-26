"""Import ECDC's past releases into the vintage store, data/vintages/.

ECDC saves a dated copy of its files in data/snapshots/ of its repository every week it
publishes, e.g. "2024-12-06_ILIARIRates.csv". Each one not imported yet is validated,
repaired (see pyerviss.duplicates), converted to pyerviss units and compared with the
release before it. Only the differences are stored (see pyerviss.store):

- data/vintages/<file>/<release year>.csv: rows that are new, revised or gone
- data/vintages/releases.csv: one row per file and release, with the ECDC commit it was
  read from

A release is refused if its values change scale, or if it loses more than 10% of the
previous release's rows, not counting weeks before its own first week. Nothing is then
imported for that file from that release on, until a maintainer fixes the importer or
decides: --skip leaves the release out, --accept imports it despite the lost rows.

Stored rows are never edited, even if ECDC changes a snapshot afterwards: that is only
reported, and so is a snapshot older than the last one imported. --rebuild recreates a
file's store from the recorded ECDC versions, including such late snapshots. If it is
interrupted, the file's store is refused until --rebuild is run again. The same goes for a
--skip or --accept on a stored release, which has to be repeated: it isn't recorded yet.

Nothing of a skipped release was stored, so --accept on one reads ECDC's current version:
this is how to let in a release that ECDC has repaired since.

Set GITHUB_TOKEN to raise the GitHub API's rate limit.

Usage:
    python scripts/import_vintages.py [--data-dir data] [--summary-file PATH]
        [--rebuild FILE] [(--skip | --accept) FILE DATE --reason TEXT]
    python scripts/import_vintages.py [--data-dir data] --check
"""

from __future__ import annotations

import argparse
import io
import re
import sys
import warnings
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

import pandas as pd
import requests
from sync_ecdc import (
    ECDC_REPO,
    FILES,
    TIMEOUT_SECONDS,
    FileSpec,
    ValidationError,
    check_scale,
    fetch_ecdc_file,
    format_value,
    github_headers,
    open_session,
    read_csv,
    resolve_ecdc_commit,
    validate,
)

from pyerviss import store
from pyerviss.duplicates import drop_duplicate_rows, has_duplicate_rows
from pyerviss.exceptions import DuplicateRowsError
from pyerviss.units import normalize_snapshot

SNAPSHOTS_TREE_URL = "https://api.github.com/repos/{repo}/git/trees/{commit}:data/snapshots"

# A release losing a larger share of the previous one's rows is refused as truncated
MAX_LOSS = 0.1

# In the folder of a file's store while its yearly files are being replaced
REBUILD_MARKER = "REBUILD_INCOMPLETE"

# Between the reason and the repair note of an accepted release that was also repaired
REPAIR_SEPARATOR = "; repair: "

_SNAPSHOT_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})_(.+)$")
# Lower-case file name -> name in FILES: ECDC's names are not consistently cased
# (2023-11-24_sentineltestsDetectionsPositivity.csv)
_CANONICAL = {name.lower(): name for name in FILES}


@dataclass(frozen=True)
class Snapshot:
    """A file in ECDC's snapshot folder: its name there and git hash."""

    name: str
    blob: str


# Data file -> ISO date -> snapshot
Snapshots = dict[str, dict[str, Snapshot]]
# (data file, ISO date) -> ("skipped" or "accepted", reason)
Decisions = dict[tuple[str, str], tuple[str, str]]


@dataclass(frozen=True)
class Release:
    """One release to import, and the ECDC version to read it from."""

    file: str
    vintage: str
    commit: str
    blob: str
    decision: tuple[str, str] | None

    @property
    def label(self) -> str:
        return f"{self.file} {self.vintage}"


@dataclass(frozen=True)
class ImportedRelease:
    """An imported release: its row of releases.csv and its rows of the log, as CSV."""

    record: dict[str, str | int]
    log_rows: str

    @property
    def year(self) -> int:
        return int(str(self.record["vintage"])[:4])


@dataclass
class Report:
    imported: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


# --- ECDC's repository ------------------------------------------------------


def list_snapshots(session: requests.Session, commit: str) -> Snapshots:
    """Snapshots of each data file at an ECDC commit. Empty files are left out."""
    response = session.get(
        SNAPSHOTS_TREE_URL.format(repo=ECDC_REPO, commit=commit),
        headers=github_headers("application/vnd.github+json"),
        timeout=TIMEOUT_SECONDS,
    )
    response.raise_for_status()

    snapshots: Snapshots = {name: {} for name in FILES}
    for entry in sorted(response.json()["tree"], key=lambda e: str(e["path"])):
        match = _SNAPSHOT_NAME.match(entry["path"])
        file_name = _CANONICAL.get(match[2].lower()) if match else None
        if match is None or file_name is None or entry.get("size") == 0:
            continue
        try:
            date.fromisoformat(match[1])
        except ValueError:
            continue
        snapshots[file_name][match[1]] = Snapshot(entry["path"], entry["sha"])
    return snapshots


def _fetch(session: requests.Session, release: Release, snapshot: Snapshot) -> pd.DataFrame:
    """Rows with a value of a release, validated and in pyerviss units; keys may repeat."""
    try:
        raw = fetch_ecdc_file(session, f"snapshots/{snapshot.name}", release.commit)
    except (requests.RequestException, ValueError) as error:
        raise ValidationError(f"{release.label}: could not read the snapshot ({error})") from error
    spec = FILES[release.file]
    missing = [c for c in spec.columns if c not in raw.columns]
    if missing:
        raise ValidationError(f"{release.label}: missing columns {missing}")
    published = raw.loc[raw["value"].notna(), list(spec.columns)]
    rows = validate(published, spec, release.label, allow_duplicates=True)
    # As the package reads them: pd.to_numeric, used by validate, can be off in the last digit
    rows["value"] = published["value"].astype("float64")
    return normalize_snapshot(rows, date.fromisoformat(release.vintage))


# --- the store on disk ------------------------------------------------------


def _log_columns(spec: FileSpec) -> list[str]:
    return [*spec.key, "value", "vintage"]


def _read_log(source: Path | io.StringIO, spec: FileSpec) -> pd.DataFrame:
    log = read_csv(source)
    if list(log.columns) != _log_columns(spec):
        raise ValueError(f"unexpected columns {list(log.columns)}")
    log["value"] = log["value"].astype("float64")
    return log


def _read_releases(data_dir: Path) -> pd.DataFrame:
    path = data_dir / store.RELEASES_FILE
    if not path.exists():
        return pd.DataFrame(columns=store.RELEASE_COLUMNS)
    try:
        releases = read_csv(path).fillna("")
        if list(releases.columns) != store.RELEASE_COLUMNS:
            raise ValueError(f"unexpected columns {list(releases.columns)}")
        releases["rows"] = releases["rows"].astype("int64")
    except ValueError as error:
        raise ValidationError(f"{path} is unreadable ({error}); restore it from git") from error
    return releases


def _file_releases(data_dir: Path, file_name: str) -> pd.DataFrame:
    releases = _read_releases(data_dir)
    return releases[releases["file"] == file_name].reset_index(drop=True)


def read_store(data_dir: Path, file_name: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Log and release rows of one data file.

    Raises:
        ValidationError: The log doesn't have the rows that releases.csv says each
            release added, or its last rebuild didn't finish.
    """
    spec = FILES[file_name]
    releases = _file_releases(data_dir, file_name)
    advice = f"recreate it with --rebuild {file_name}"
    if _rebuild_marker(data_dir, file_name).exists():
        raise ValidationError(
            f"{file_name}: the store's last rebuild was interrupted; {advice}, or repeat the "
            "--skip or --accept that was being applied, which isn't recorded yet"
        )
    try:
        years = [_read_log(path, spec) for path in _year_files(data_dir, file_name)]
    except ValueError as error:
        raise ValidationError(f"{file_name}: unreadable store ({error}); {advice}") from error
    empty = pd.DataFrame(columns=_log_columns(spec)).astype({"value": "float64"})
    log = pd.concat(years, ignore_index=True) if years else empty

    vintages = log["vintage"].fillna("no date")
    found = {str(v): int(n) for v, n in vintages.value_counts().items()}
    recorded = {
        str(v): int(n) for v, n in zip(releases["vintage"], releases["rows"], strict=True) if n
    }
    if found != recorded:
        dates = sorted(v for v in found.keys() | recorded.keys() if found.get(v) != recorded.get(v))
        raise ValidationError(
            f"{file_name}: the store's rows don't match releases.csv for {', '.join(dates)}; "
            f"{advice}"
        )
    return log, releases


def _year_files(data_dir: Path, file_name: str) -> list[Path]:
    return sorted(_store_folder(data_dir, file_name).glob("*.csv"))


def _store_folder(data_dir: Path, file_name: str) -> Path:
    return (data_dir / store.year_file(file_name, 0)).parent


def _rebuild_marker(data_dir: Path, file_name: str) -> Path:
    return _store_folder(data_dir, file_name) / REBUILD_MARKER


def _write_partial(path: Path, content: str) -> Path:
    """Write content next to path; renaming the result to path puts it in place."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_text(content, encoding="utf-8")
    return partial


def _log_header(file_name: str) -> str:
    return ",".join(_log_columns(FILES[file_name])) + "\n"


def _write_releases(data_dir: Path, file_name: str, records: pd.DataFrame) -> None:
    """Replace the rows of one data file in releases.csv."""
    releases = _read_releases(data_dir)
    others = releases[releases["file"] != file_name]
    content = (
        pd.concat([df for df in (others, records) if len(df)])
        .sort_values(["vintage", "file"])
        .to_csv(index=False, lineterminator="\n")
    )
    path = data_dir / store.RELEASES_FILE
    _write_partial(path, content).replace(path)


def _append(data_dir: Path, imported: ImportedRelease) -> None:
    """Add a release to the store. The list of releases is written last, so that an
    interrupted import is detected by read_store."""
    file_name = str(imported.record["file"])
    if imported.log_rows:
        path = data_dir / store.year_file(file_name, imported.year)
        before = path.read_text(encoding="utf-8") if path.exists() else _log_header(file_name)
        _write_partial(path, before + imported.log_rows).replace(path)
    new = pd.DataFrame([imported.record])
    known = _file_releases(data_dir, file_name)
    _write_releases(data_dir, file_name, pd.concat([known, new]) if len(known) else new)


def _replace(data_dir: Path, file_name: str, releases: list[ImportedRelease]) -> None:
    """Replace the store of a data file.

    Several files change, so an interruption can leave old and new ones together. A marker
    makes read_store refuse them from before the first change until after the last.
    """
    content: dict[Path, str] = {}
    for release in releases:
        if release.log_rows:
            path = data_dir / store.year_file(file_name, release.year)
            content[path] = content.get(path, _log_header(file_name)) + release.log_rows
    partials = {path: _write_partial(path, text) for path, text in content.items()}
    marker = _rebuild_marker(data_dir, file_name)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(f"Interrupted: run import_vintages.py --rebuild {file_name} again.\n")
    for path, partial in partials.items():
        partial.replace(path)
    for path in _year_files(data_dir, file_name):
        if path not in content:
            path.unlink()
    _write_releases(data_dir, file_name, pd.DataFrame([r.record for r in releases]))
    marker.unlink()


# --- importing --------------------------------------------------------------


def _repair(
    rows: pd.DataFrame, previous: pd.DataFrame | None, spec: FileSpec, label: str
) -> tuple[pd.DataFrame, str]:
    """One row per key, and a note on what was repaired (empty if nothing was)."""
    if not has_duplicate_rows(rows):
        return rows, ""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            repaired = drop_duplicate_rows(rows, previous, source=label)
        except DuplicateRowsError as error:
            raise ValidationError(str(error)) from error
    prefix = f"{label}: "
    notes = [str(w.message).removeprefix(prefix) for w in caught if prefix in str(w.message)]

    # A doubled file has the previous release's rows and the new ones. A key withdrawn in
    # the new release is still there, once, and can't be told from the others' old copies.
    # If most keys appear once, the file isn't doubled and that says nothing.
    if previous is not None:
        key = list(spec.key)
        copies = rows.groupby(key).size().rename("copies").reset_index()
        copies = previous[key].merge(copies, on=key)
        once = int((copies["copies"] == 1).sum())
        if 0 < once <= len(copies) / 2:
            subject = "1 row" if once == 1 else f"{once} rows"
            verb = "appears" if once == 1 else "appear"
            notes.append(
                f"{subject} of the previous release {verb} only once, possibly withdrawn by "
                "ECDC, which shows at the next clean release"
            )
    return repaired, "; ".join(notes)


def _check_loss(previous: pd.DataFrame, current: pd.DataFrame, spec: FileSpec, label: str) -> None:
    """Fail if too many rows of the previous release are gone, trimmed weeks aside."""
    key = list(spec.key)
    expected = previous.loc[previous["yearweek"] >= current["yearweek"].min(), key]
    lost = len(expected) - len(expected.merge(current[key], on=key))
    if lost and lost / len(expected) > MAX_LOSS:
        raise ValidationError(
            f"{label}: {lost} of the previous release's {len(expected)} rows are gone "
            f"({100 * lost / len(expected):.3g}%, more than {MAX_LOSS:.0%}); "
            "use --skip if the file is broken, --accept if ECDC did remove them"
        )


def _format_log_rows(changed: pd.DataFrame, vintage: str, spec: FileSpec) -> str:
    out = changed.sort_values(spec.sort_order).assign(vintage=vintage)
    out["value"] = ["" if pd.isna(v) else format_value(v) for v in out["value"]]
    return str(out[_log_columns(spec)].to_csv(index=False, header=False, lineterminator="\n"))


def _import_release(
    session: requests.Session,
    release: Release,
    snapshot: Snapshot,
    previous: pd.DataFrame | None,
) -> tuple[ImportedRelease, pd.DataFrame]:
    """Compare a release with the previous one. Writes nothing.

    Returns:
        The rows to store, and the release rebuilt from them.
    """
    spec = FILES[release.file]
    key = list(spec.key)
    label = release.label
    current, note = _repair(_fetch(session, release, snapshot), previous, spec, label)
    status = "repaired" if note else "ok"
    if previous is not None:
        check_scale(previous, current, spec, label)
    if release.decision:
        status, reason = release.decision
        note = f"{reason}{REPAIR_SEPARATOR}{note}" if note else reason
    elif previous is not None:
        _check_loss(previous, current, spec, label)

    log_rows = _format_log_rows(store.changes(previous, current, key), release.vintage, spec)

    # The previous release stands for the log so far, being rebuilt from it; the new rows
    # are read back as they will be stored
    log = _read_log(io.StringIO(_log_header(release.file) + log_rows), spec)
    if previous is not None:
        log = pd.concat([previous.assign(vintage=""), log], ignore_index=True)
    rebuilt = store.rebuild(log, release.vintage)
    if not len(rebuilt) == len(current) == len(rebuilt.merge(current, on=[*key, "value"])):
        raise ValidationError(f"{label}: the stored rows don't give back the release")

    return ImportedRelease(_record(release, status, log_rows.count("\n"), note), log_rows), rebuilt


def _record(release: Release, status: str, rows: int, note: str) -> dict[str, str | int]:
    """Row of releases.csv."""
    return {
        "file": release.file,
        "vintage": release.vintage,
        "ecdc_commit": release.commit,
        "blob": release.blob,
        "status": status,
        "rows": rows,
        "note": note,
    }


def _skip(release: Release, reason: str) -> ImportedRelease:
    return ImportedRelease(_record(release, "skipped", 0, reason), "")


def _describe(imported: ImportedRelease) -> str:
    record = imported.record
    text = f"{record['file']} {record['vintage']}: {record['status']}, {record['rows']} rows"
    return f"{text} ({record['note']})" if record["note"] else text


def _import_new(
    data_dir: Path,
    session: requests.Session,
    file_name: str,
    releases: list[Release],
    snapshots: dict[str, Snapshot],
    report: Report,
) -> None:
    """Import releases newer than the stored ones, writing each as it completes."""
    log, known = read_store(data_dir, file_name)
    previous = store.rebuild(log, known["vintage"].max()) if len(log) else None
    for release in releases:
        if release.decision and release.decision[0] == "skipped":
            imported = _skip(release, release.decision[1])
        else:
            imported, previous = _import_release(
                session, release, snapshots[release.vintage], previous
            )
        _append(data_dir, imported)
        report.imported.append(_describe(imported))


def _rebuild(
    data_dir: Path,
    session: requests.Session,
    file_name: str,
    releases: list[Release],
    listings: dict[str, Snapshots],
    report: Report,
) -> None:
    """Recreate a file's store. ``listings`` keeps the snapshots listed per commit."""
    previous = None
    rebuilt = []
    for release in releases:
        if release.decision and release.decision[0] == "skipped":
            rebuilt.append(_skip(release, release.decision[1]))
            continue
        if release.commit not in listings:
            listings[release.commit] = list_snapshots(session, release.commit)
        snapshot = listings[release.commit][file_name].get(release.vintage)
        if snapshot is None:
            raise ValidationError(f"{release.label}: no snapshot at ECDC commit {release.commit}")
        imported, previous = _import_release(session, release, snapshot, previous)
        rebuilt.append(imported)
    if rebuilt:
        _replace(data_dir, file_name, rebuilt)
        report.imported.append(f"{file_name}: rebuilt from {len(rebuilt)} releases")


def _recorded_decision(status: str, note: str) -> tuple[str, str] | None:
    """The decision behind a row of releases.csv, without the repair note, if any."""
    if status == "accepted":
        return status, note.partition(REPAIR_SEPARATOR)[0]
    return (status, note) if status == "skipped" else None


def _import_file(
    data_dir: Path,
    session: requests.Session,
    file_name: str,
    commit: str,
    listings: dict[str, Snapshots],
    rebuild: bool,
    decisions: Decisions,
    report: Report,
) -> None:
    snapshots = listings[commit][file_name]
    known = _file_releases(data_dir, file_name)
    recorded = {
        r["vintage"]: Release(
            file_name,
            r["vintage"],
            r["ecdc_commit"],
            r["blob"],
            _recorded_decision(r["status"], r["note"]),
        )
        for r in known.to_dict("records")
    }
    last = max(recorded, default="")
    # Decisions on releases up to the last one stored change what follows them
    decided = {vintage: d for (name, vintage), d in decisions.items() if name == file_name}
    rebuild = rebuild or any(vintage <= last for vintage in decided)
    skipped = {r["vintage"] for r in known.to_dict("records") if r["status"] == "skipped"}
    # Nothing of a skipped release was stored: accepting it takes ECDC's current version
    for vintage, (status, _) in decided.items():
        if status == "accepted" and vintage in skipped and vintage in snapshots:
            recorded[vintage] = replace(
                recorded[vintage], commit=commit, blob=snapshots[vintage].blob
            )

    for vintage, snapshot in sorted(snapshots.items()):
        if vintage in recorded and snapshot.blob != recorded[vintage].blob:
            report.warnings.append(
                f"{file_name} {vintage}: ECDC changed this snapshot after it was "
                + (
                    "skipped; if it is right now, import it with --accept"
                    if vintage in skipped
                    else "imported; the version recorded in releases.csv is kept"
                )
            )
        elif vintage not in recorded and vintage < last and not rebuild:
            report.warnings.append(
                f"{file_name} {vintage}: this snapshot appeared after {last} was imported and "
                f"is left out; include it with --rebuild {file_name}"
            )

    releases = {
        vintage: Release(file_name, vintage, commit, snapshot.blob, None)
        for vintage, snapshot in snapshots.items()
        if vintage not in recorded and (rebuild or vintage > last)
    }
    if rebuild:
        releases |= recorded
    ordered = [
        replace(releases[v], decision=decided.get(v, releases[v].decision))
        for v in sorted(releases)
    ]
    if rebuild:
        _rebuild(data_dir, session, file_name, ordered, listings, report)
    else:
        _import_new(data_dir, session, file_name, ordered, snapshots, report)


def _check_request(
    data_dir: Path, snapshots: Snapshots, rebuild: str | None, decisions: Decisions
) -> None:
    """Fail on a file or a release that doesn't exist, or a reason that can't be stored."""
    releases = _read_releases(data_dir)
    for file_name in [*([rebuild] if rebuild else []), *(name for name, _ in decisions)]:
        if file_name not in FILES:
            raise ValidationError(f"unknown file {file_name!r}; expected one of {', '.join(FILES)}")
    recorded = set(zip(releases["file"], releases["vintage"], strict=True))
    for (file_name, vintage), (_, reason) in decisions.items():
        if REPAIR_SEPARATOR in reason:
            raise ValidationError(f"the reason can't contain {REPAIR_SEPARATOR!r}")
        if vintage not in snapshots[file_name] and (file_name, vintage) not in recorded:
            raise ValidationError(f"{file_name} {vintage}: ECDC has no snapshot with this date")


def import_vintages(
    data_dir: Path,
    session: requests.Session,
    rebuild: str | None = None,
    decisions: Decisions | None = None,
) -> Report:
    """Import the releases missing from the store of each data file, oldest first.

    Args:
        data_dir: Folder holding the store (``vintages``).
        session: Used for all requests to ECDC's repository.
        rebuild: Data file whose store to recreate from the recorded ECDC versions.
        decisions: (data file, ISO date) -> ("skipped" or "accepted", reason). A decision
            on a release already stored rebuilds that file.

    Returns:
        What was imported, warnings, and errors. An error in one file doesn't stop the
        others, and releases imported before it stay stored.
    """
    report = Report()
    decisions = decisions or {}
    try:
        commit = resolve_ecdc_commit(session)
    except requests.RequestException as error:
        report.errors.append(f"nothing was imported: could not resolve ECDC's commit ({error})")
        return report
    try:
        listings = {commit: list_snapshots(session, commit)}
        _check_request(data_dir, listings[commit], rebuild, decisions)
    except (ValidationError, requests.RequestException) as error:
        report.errors.append(f"nothing was imported: {error}")
        return report

    for file_name in FILES:
        try:
            _import_file(
                data_dir,
                session,
                file_name,
                commit,
                listings,
                rebuild == file_name,
                decisions,
                report,
            )
        except ValidationError as error:
            report.errors.append(str(error))
        except requests.RequestException as error:
            report.errors.append(f"{file_name}: {error}")
    return report


def check_store(data_dir: Path) -> list[str]:
    """What is inconsistent in the store on disk, e.g. after an interrupted import."""
    errors = []
    for file_name in FILES:
        try:
            read_store(data_dir, file_name)
        except ValidationError as error:
            errors.append(str(error))
    return errors


def summarize(report: Report) -> str:
    sections = [
        ("Imported", report.imported),
        ("Warnings", report.warnings),
        ("Errors", report.errors),
    ]
    lines = [f"- {title}: {item}" for title, items in sections for item in items]
    return "\n".join(lines) or "No new releases."


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument(
        "--summary-file",
        type=Path,
        help="Append a Markdown summary here (e.g. GitHub step summary)",
    )
    parser.add_argument(
        "--rebuild",
        metavar="FILE",
        choices=list(FILES),
        help="Recreate this file's store from the recorded ECDC versions",
    )
    decision = parser.add_mutually_exclusive_group()
    decision.add_argument(
        "--skip", nargs=2, metavar=("FILE", "DATE"), help="Leave this release out of the store"
    )
    decision.add_argument(
        "--accept",
        nargs=2,
        metavar=("FILE", "DATE"),
        help=f"Import this release even if it loses more than {MAX_LOSS * 100:.0f}%% of the rows; "
        "also brings in a skipped release that ECDC has since repaired",
    )
    parser.add_argument("--reason", help="Why, for --skip and --accept; kept in releases.csv")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Only check that the store is consistent, without contacting ECDC",
    )
    args = parser.parse_args(argv)

    decided = args.skip or args.accept
    if args.check:
        if args.rebuild or decided:
            parser.error("--check can't be combined with --rebuild, --skip or --accept")
        errors = check_store(args.data_dir)
        for error in errors:
            print(f"error: {error}", file=sys.stderr)
        return 1 if errors else 0
    if decided and not args.reason:
        parser.error("--skip and --accept need a --reason")
    decisions: Decisions = {}
    if decided:
        file_name, vintage = decided
        decisions[file_name, vintage] = ("skipped" if args.skip else "accepted", args.reason)

    with open_session() as session:
        report = import_vintages(args.data_dir, session, args.rebuild, decisions)

    for line in report.imported or ["No new releases."]:
        print(line)
    for warning in report.warnings:
        print(f"::warning::{warning}")
    for error in report.errors:
        print(f"error: {error}", file=sys.stderr)
    if args.summary_file:
        with args.summary_file.open("a") as f:
            f.write("## Vintage import\n\n" + summarize(report) + "\n")
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(main())
