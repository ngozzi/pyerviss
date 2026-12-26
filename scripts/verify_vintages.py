"""Check that the vintage store gives back ECDC's releases as the package reads them today.

Temporary: it guards the first import of data/vintages/ and is removed once the package
reads the store. For every data file and every release that wasn't skipped, the rows
rebuilt from the store must have the same keys and exactly the same values as the ones
the package takes from ECDC's snapshot. Every snapshot must also be in releases.csv.

The snapshots come from ECDC's main branch, hundreds of files on the first run.

Usage:
    python scripts/verify_vintages.py [--data-dir data] [--summary-file PATH] [--describe]
"""

from __future__ import annotations

import argparse
import sys
import warnings
from datetime import date
from pathlib import Path

import pandas as pd
from import_vintages import read_store
from sync_ecdc import FILES, ValidationError

from pyerviss import data_loader, store, vintages
from pyerviss.exceptions import PyERVISSError
from pyerviss.units import normalize_snapshot

MAX_EXAMPLES = 5

# ECDC published this season of Norway's ILI rates and later removed it
NORWAY = {"countryname": "Norway", "indicator": "ILIconsultationrate", "age": "total"}
NORWAY_WEEKS = ("2023-W40", "2024-W39")
NORWAY_N_WEEKS = 52


# --- comparing with ECDC ----------------------------------------------------


def compare(published: pd.DataFrame, stored: pd.DataFrame, key: list[str]) -> list[str]:
    """What differs between two versions of a release: a count, then a few example rows."""
    columns = [*key, "value"]
    rows = published[columns].merge(
        stored[columns], on=key, how="outer", suffixes=("_ecdc", "_stored")
    )
    # Neither side has empty values, so NaN means the row is missing; it equals nothing
    different = rows[rows["value_ecdc"] != rows["value_stored"]]
    if different.empty:
        return []

    def show(value: float) -> str:
        return "no row" if pd.isna(value) else str(value)

    examples = [
        f"{', '.join(row[key])}: ECDC {show(row['value_ecdc'])}, stored {show(row['value_stored'])}"
        for _, row in different.head(MAX_EXAMPLES).iterrows()
    ]
    return [f"{len(different)} rows differ", *examples]


def _read_ecdc(snapshots: list[tuple[date, str]]) -> pd.DataFrame:
    """The last of a file's snapshots, as load_as_of reads it."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # repeated rows: the importer's notes have them
        rows = normalize_snapshot(vintages._read_snapshot(snapshots), snapshots[-1][0])
    # Hundreds of parsed snapshots don't fit in memory
    data_loader._frames.clear()
    return rows


def verify_file(
    data_dir: Path, file_name: str, snapshots: list[tuple[date, str]]
) -> tuple[int, str, list[str]]:
    """Compare all releases of a data file.

    Returns:
        The number of releases compared, a one-line result, and what is wrong.
    """
    try:
        log, releases = read_store(data_dir, file_name)
    except ValidationError as error:
        return 0, f"{file_name}: 0 releases compared, UNREADABLE STORE", [str(error)]

    # The last one counts if two have the same date
    position = {published.isoformat(): i for i, (published, _) in enumerate(snapshots)}
    is_skipped = releases["status"] == "skipped"
    skipped = sorted(releases.loc[is_skipped, "vintage"])
    imported = sorted(releases.loc[~is_skipped, "vintage"])

    problems = []
    if missing := sorted(position.keys() - set(releases["vintage"])):
        problems.append(f"{file_name}: snapshots not in releases.csv: {', '.join(missing)}")
    if gone := [v for v in imported if v not in position]:
        problems.append(f"{file_name}: releases ECDC no longer lists: {', '.join(gone)}")

    compared = 0
    for vintage in imported:
        if vintage not in position:
            continue
        try:
            published = _read_ecdc(snapshots[: position[vintage] + 1])
        except PyERVISSError as error:
            problems.append(f"{file_name} {vintage}: could not read ECDC's snapshot ({error})")
            continue
        compared += 1
        differences = compare(published, store.rebuild(log, vintage), list(FILES[file_name].key))
        if differences:
            problems.append(f"{file_name} {vintage}: {differences[0]}")
            problems += [f"{file_name} {vintage}: e.g. {row}" for row in differences[1:]]

    if problems:
        commit = releases.sort_values("vintage")["ecdc_commit"].iloc[-1] if len(releases) else "-"
        problems.append(
            f"{file_name}: this check reads ECDC's main branch as it is now, while the store was "
            f"imported at commit {commit}, so a snapshot ECDC published or changed in between "
            "is reported above without being an error of the store. import_vintages.py imports "
            "a new one, after which this check can be repeated, and warns about a changed one"
        )
    names = f" ({', '.join(skipped)})" if skipped else ""
    result = f"{file_name}: {compared} releases compared, {len(skipped)} skipped{names}, " + (
        "DIFFERENCES" if problems else "no differences"
    )
    return compared, result, problems


def verify(data_dir: Path) -> tuple[list[str], list[str]]:
    """Compare the whole store with ECDC's snapshots.

    Returns:
        One result per file, also printed as soon as it is known, and what is wrong.
    """
    try:
        index = vintages.snapshot_index()
    except PyERVISSError as error:
        return [], [f"error: {error}"]

    results = []
    problems = []
    total = 0
    for file_name in FILES:
        compared, result, found = verify_file(data_dir, file_name, index[file_name])
        print(result, flush=True)
        results.append(result)
        problems += found
        total += compared
    if not total:
        problems.append("error: no release was compared")
    return results, problems


# --- describing the store ---------------------------------------------------


def describe(data_dir: Path) -> list[str]:
    """Sizes, releases and repairs, and what the store has of a season ECDC removed.

    Works on an incomplete store too, to show what an import left behind.
    """
    lines = [
        f"{path.relative_to(data_dir)}: {path.stat().st_size / 1e6:.2f} MB"
        for path in sorted((data_dir / store.STORE_DIR).rglob("*"))
        if path.is_file()
    ]
    for file_name in FILES:
        try:
            log, releases = read_store(data_dir, file_name)
        except ValidationError as error:
            lines.append(str(error))
            continue
        if releases.empty:
            lines.append(f"{file_name}: no releases")
            continue
        text = (
            f"{file_name}: {len(releases)} releases, "
            f"{releases['vintage'].min()} to {releases['vintage'].max()}"
        )
        for status in ("repaired", "accepted", "skipped"):
            dates = sorted(releases.loc[releases["status"] == status, "vintage"])
            text += f"; {status}: {', '.join(dates) or 'none'}"
        lines.append(text)
        if file_name == "ILIARIRates.csv":
            lines.append(_describe_norway(log, releases))
    return lines


def _describe_norway(log: pd.DataFrame, releases: pd.DataFrame) -> str:
    first, last = NORWAY_WEEKS
    season = log[log["yearweek"].between(first, last)]
    for column, value in NORWAY.items():
        season = season[season[column] == value]
    n_weeks = season.loc[season["value"].notna(), "yearweek"].nunique()
    text = (
        f"{', '.join(NORWAY.values())}, {first} to {last}: "
        f"{n_weeks} of {NORWAY_N_WEEKS} weeks stored"
    )
    if not n_weeks:
        return text

    published = sorted(releases.loc[releases["status"] != "skipped", "vintage"])
    counts = [len(store.rebuild(season, vintage)) for vintage in published]
    latest = max(i for i, n in enumerate(counts) if n)
    text += f"; last with a value on {published[latest]} ({counts[latest]} weeks)"
    if latest + 1 == len(published):
        return f"{text}, the latest release"
    return f"{text}, gone from {published[latest + 1]}"


# --- command line -----------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument(
        "--summary-file",
        type=Path,
        help="Append a Markdown summary here (e.g. GitHub step summary)",
    )
    parser.add_argument(
        "--describe",
        action="store_true",
        help="Only list sizes, releases and repairs, without contacting ECDC",
    )
    args = parser.parse_args(argv)

    results: list[str] = []
    problems: list[str] = []
    if args.describe:
        title, results = "The store", describe(args.data_dir)
        print("\n".join(results))
    else:
        title = "Comparison with ECDC's snapshots"
        results, problems = verify(args.data_dir)
        for problem in problems:
            print(problem)
    if args.summary_file:
        with args.summary_file.open("a") as f:
            f.write(f"\n## {title}\n\n" + "".join(f"- {r}\n" for r in [*results, *problems]))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
