"""The vintage store: ECDC's past releases, kept as a log of changed rows.

A log row says that from the release on ``vintage`` (an ISO date) on, its key has its
``value``; an empty value means the key is no longer in ECDC's file. The first release
of a file is stored in full, each later one only as its differences (:func:`changes`),
and :func:`rebuild` turns the log back into a release.

No network or file access: the importer and the package share this logic.
"""

from __future__ import annotations

from pathlib import PurePosixPath

import pandas as pd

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
