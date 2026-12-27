"""The vintage store: ECDC's past releases, kept as a log of changed rows.

A log row says that from the release on ``vintage`` (an ISO date) on, its key has its
``value``; an empty value means the key is no longer in ECDC's file. The first release
of a file is stored in full, each later one only as its differences (:func:`changes`),
and :func:`rebuild` turns the log back into a release.

The importer (scripts/import_vintages.py) writes the log and the list of releases; the
package reads them with :func:`release_dates` and :func:`load_release`.
"""

from __future__ import annotations

from datetime import date
from pathlib import PurePosixPath

import pandas as pd
import requests

from .data_loader import fetch_file, read_frame
from .exceptions import DataFetchError

# Paths relative to the repository's data directory
STORE_DIR = "vintages"
RELEASES_FILE = f"{STORE_DIR}/releases.csv"
RELEASE_COLUMNS = ["file", "vintage", "ecdc_commit", "blob", "status", "rows", "note"]


def year_file(file_name: str, year: int) -> str:
    """Path of the log of ``file_name``'s releases published in ``year``."""
    return f"{STORE_DIR}/{PurePosixPath(file_name).stem}/{year}.csv"


def changes(previous: pd.DataFrame | None, current: pd.DataFrame, key: list[str]) -> pd.DataFrame:
    """Rows to add to the log for the release ``current``.

    Args:
        previous: The release before it, or None for the first one.
        current: The release's rows. Like ``previous``, one row per key and no empty
            values.
        key: Columns identifying a row.

    Returns:
        The key columns and ``value``: new and revised rows with their value, and rows
        that are gone with an empty one.
    """
    columns = [*key, "value"]
    if previous is None:
        return current[columns].reset_index(drop=True)
    merged = previous[columns].merge(
        current[columns], on=key, how="outer", suffixes=("_previous", ""), validate="one_to_one"
    )
    # A key on one side only has NaN on the other, which differs from any value
    changed = merged["value"] != merged["value_previous"]
    return merged.loc[changed, columns].reset_index(drop=True)


def rebuild(log: pd.DataFrame, vintage: str) -> pd.DataFrame:
    """Rows of the release on ``vintage``, from a log in any order.

    Args:
        log: Key columns, ``value`` and ``vintage``.
        vintage: ISO date. A date between two releases gives the earlier one.

    Returns:
        The key columns and ``value``.
    """
    key = [c for c in log.columns if c not in ("value", "vintage")]
    published = log[log["vintage"] <= vintage].sort_values("vintage", kind="stable")
    latest = published.drop_duplicates(key, keep="last").dropna(subset=["value"])
    return latest.drop(columns="vintage").reset_index(drop=True)


def release_dates(file_name: str) -> list[date]:
    """Dates of the usable releases of a data file, oldest first."""
    releases = _releases(file_name)
    usable = releases.loc[releases["status"] != "skipped", "vintage"]
    return sorted(date.fromisoformat(v) for v in usable)


def load_release(file_name: str, vintage: date, countries: list[str] | None = None) -> pd.DataFrame:
    """Rows of a data file in the release on ``vintage``, one of :func:`release_dates`.

    With ``countries`` (ECDC's names), only their rows, which is faster.

    Returns:
        ECDC's columns without survtype, values in pyerviss units, and ``vintage``.

    Raises:
        DataFetchError: A file could not be downloaded, or is older than the list of
            releases.
    """
    releases = _releases(file_name)
    # Releases that changed nothing have no rows in the log, and a year of them has no file
    releases = releases[(releases["vintage"] <= vintage.isoformat()) & (releases["rows"] > 0)]
    added = dict(zip(releases["vintage"], releases["rows"], strict=True))
    years = [
        _load_year(
            year_file(file_name, int(year)),
            vintage,
            {v: rows for v, rows in added.items() if v.startswith(year)},
        )
        for year in sorted({v[:4] for v in added})
    ]
    log = pd.concat(years, ignore_index=True)
    if countries is not None:
        log = log[log["countryname"].isin(countries)]
    release = rebuild(log, vintage.isoformat())
    release["vintage"] = pd.Timestamp(vintage).as_unit("ns")
    return release


def _releases(file_name: str) -> pd.DataFrame:
    """Rows of releases.csv for a data file."""
    path = fetch_file(RELEASES_FILE)
    try:
        releases = pd.read_csv(path, dtype=str, keep_default_na=False)
        releases = releases[releases["file"] == file_name]
        return releases.astype({"rows": "int64"})
    except (KeyError, ValueError) as error:
        raise DataFetchError(
            f"Cached file {path} is unreadable ({error}); run pyerviss.clear_cache()"
        ) from error


def _load_year(name: str, vintage: date, added: dict[str, int]) -> pd.DataFrame:
    """A yearly log up to ``vintage``, which must have the rows ``added`` by each release.

    Files are cached separately, so the log can be older than the list of releases. Its
    old values must not be returned as the new release's. A rebuild of the store that only
    changes values, not counts, may go unnoticed until the file's next hourly check.
    """
    outdated = DataFetchError(
        f"{name} is missing or doesn't match the list of releases, probably because an "
        "update is still being published or the file could not be refreshed; try again in a "
        "few minutes, running pyerviss.update_data() first"
    )
    for force_refresh in (False, True):
        try:
            path = fetch_file(name, force_refresh=force_refresh)
        except DataFetchError as error:
            cause = error.__cause__
            if isinstance(cause, requests.HTTPError) and cause.response.status_code == 404:
                raise outdated from error
            raise
        log = read_frame(path)
        log = log[log["vintage"] <= vintage.isoformat()]
        if log["vintage"].value_counts().to_dict() == added:
            return log
    raise outdated
