"""Repeated rows in ECDC's files.

On 2026-12-18 ECDC published every data file, and every snapshot, with each row twice:
the rows of its previous release and those of the new one. Weeks it revised that week
therefore appear with two values, the old one and the revised one.

Both import paths, the daily sync of the mirror (scripts/sync_ecdc.py) and the import of
past releases (scripts/import_vintages.py), pass ECDC's rows through
:func:`drop_duplicate_rows`, which keeps one row per key:

- identical rows are kept once;
- a key with two different values keeps the one that differs from the previous
  release's value for that key: that one is the revision;
- anything else (no previous release, more than two values, a key missing from the
  previous release, both or neither value equal to it) raises
  :class:`DuplicateRowsError` rather than guessing.

The daily sync reads the same file on several days, when its reference may already be
the new release; ``resolve_repeats`` in scripts/sync_ecdc.py handles that case first.
"""

from __future__ import annotations

import warnings

import pandas as pd

from .exceptions import DuplicateRowsError

# Columns that don't identify a row: the value, and survtype (one per file)
_NOT_KEY = ("survtype", "value")


def row_key(df: pd.DataFrame) -> list[str]:
    """Columns identifying a row of an ECDC file: all but survtype and value."""
    return [c for c in df.columns if c not in _NOT_KEY]


def has_duplicate_rows(df: pd.DataFrame) -> bool:
    """Whether any key appears more than once."""
    return bool(df.duplicated(row_key(df)).any())


def drop_duplicate_rows(
    df: pd.DataFrame, previous: pd.DataFrame | None = None, source: str = "ECDC data"
) -> pd.DataFrame:
    """Keep one row per key, using ``previous`` to tell revised values from old ones.

    Args:
        df: Rows in ECDC's layout.
        previous: The previous release's rows, in the same layout and units, with one
            row per key. Only needed when a key has two different values.
        source: Name of the data, for warnings and errors.

    Returns:
        ``df`` itself when no key repeats; otherwise a copy with one row per key, in
        ``df``'s order. A warning says how many rows were dropped.

    Raises:
        DuplicateRowsError: Repeated keys whose values can't be resolved as above.
    """
    key = row_key(df)
    if not df.duplicated(key).any():
        return df

    out: pd.DataFrame = df.drop_duplicates()
    identical = len(df) - len(out)
    repeated = out.duplicated(key, keep=False)
    revised = 0
    if repeated.any():
        conflicts = out[repeated]
        n_keys = len(conflicts[key].drop_duplicates())
        if previous is None:
            raise DuplicateRowsError(
                f"{source}: {n_keys} keys have different values and there is no previous "
                "release to tell which value is the revision"
            )
        reference = previous.drop_duplicates(key, keep=False)[[*key, "value"]]
        joined = conflicts.assign(_row=conflicts.index).merge(
            reference.rename(columns={"value": "_previous"}), on=key, how="left"
        )
        joined["_revised"] = joined["value"] != joined["_previous"]
        groups = joined.groupby(key, dropna=False)
        resolvable = (
            (groups["value"].transform("size") == 2)
            & (groups["_revised"].transform("sum") == 1)
            & groups["_previous"].transform(lambda s: s.notna().all())
        )
        if not resolvable.all():
            bad = joined.loc[~resolvable, key].drop_duplicates()
            examples = bad.head(3).to_dict("records")
            raise DuplicateRowsError(
                f"{source}: {len(bad)} of {n_keys} repeated keys can't be resolved against "
                f"the previous release, e.g. {examples}"
            )
        out = out.drop(index=joined.loc[~joined["_revised"], "_row"].tolist())
        revised = n_keys

    warnings.warn(
        f"{source}: ECDC published {len(df) - len(out)} repeated rows; kept one row per "
        f"key ({identical} identical copies dropped, {revised} keys took the revised "
        "value over the previous release's)",
        stacklevel=2,
    )
    return out
