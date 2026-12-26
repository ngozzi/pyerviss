"""Data as it was published on a past date ("vintages"), from ECDC's weekly releases.

ECDC saves a dated copy of its files every week it publishes. This repository keeps them
as a log of changes (see pyerviss.store), which is all that is read here: ECDC's own
repository is never contacted. For a date ``as_of``, the latest release on or before it is
used, and the mirror fills in only the weeks older than that release covers, so no later
revision leaks in.
"""

from __future__ import annotations

import warnings
from datetime import date, datetime, timedelta

import pandas as pd

from . import store
from .data_loader import load_csv
from .exceptions import InvalidParameterError
from .utils import yearweek_to_date

# Warn when the release used is older than this, i.e. ECDC published nothing for a while
MAX_RELEASE_AGE = timedelta(days=14)
# Before the first release, a week counts as published this many days after its Sunday
# (ECDC publishes on Fridays)
PUBLICATION_LAG = timedelta(days=5)

# Columns identifying a weekly series. Virology leaves out the indicator, so the positivity,
# tests and detections of a week always come from the same source, and the types and
# subtypes, so those added to a week after a release don't leak into it.
_RATE_SERIES = ["countryname", "indicator", "age"]
_VIROLOGY_SERIES = ["countryname", "pathogen", "age"]


def snapshot_dates(file_name: str) -> list[date]:
    """Dates of the releases of a data file, oldest first."""
    return store.release_dates(file_name)


def parse_as_of(value: date | str) -> date:
    """Normalize an as_of date given as a date, datetime or "YYYY-MM-DD" string."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise InvalidParameterError(
        f"Invalid as_of {value!r}; expected a date or a string like '2024-12-06'"
    )


def load_as_of(file_name: str, as_of: date) -> pd.DataFrame:
    """Rows of a data file as published on as_of: ECDC's columns without survtype, and vintage.

    vintage is the date of the release a row comes from, or NaT for weeks older than
    the release covers, which come from the mirror.
    """
    published = [d for d in snapshot_dates(file_name) if d <= as_of]
    if not published:
        return _reconstruct(file_name, as_of)
    vintage = published[-1]
    if as_of - vintage > MAX_RELEASE_AGE:
        warnings.warn(
            f"The latest {file_name} release on or before {as_of} is from {vintage}; "
            "there is no usable release in between.",
            stacklevel=3,
        )

    release = store.load_release(file_name, vintage)

    mirror = load_csv(file_name).drop(columns="survtype")
    series = _VIROLOGY_SERIES if "pathogen" in mirror.columns else _RATE_SERIES
    # Mirror rows only for weeks before the release's first week of the same series (or
    # of any series, for series the release lacks), so later back-fills don't leak in
    cuts = release.groupby(series)["yearweek"].min().rename("_cut").reset_index()
    history = mirror.merge(cuts, on=series, how="left")
    history["_cut"] = history["_cut"].fillna(release["yearweek"].min())
    history = history[history["yearweek"] < history["_cut"]].drop(columns="_cut")
    history["vintage"] = pd.Series(pd.NaT, index=history.index, dtype="datetime64[ns]")

    return pd.concat([history, release[history.columns]], ignore_index=True)


def _reconstruct(file_name: str, as_of: date) -> pd.DataFrame:
    """Mirror rows for the weeks published by as_of, for dates before any release."""
    warnings.warn(
        f"ECDC's {file_name} releases start later than {as_of}; returning the weeks "
        "published by then from current data, which includes later revisions.",
        stacklevel=3,
    )
    mirror = load_csv(file_name).drop(columns="survtype")
    weeks = mirror["yearweek"].unique()
    published = {w: yearweek_to_date(w) + PUBLICATION_LAG <= as_of for w in weeks}
    out = mirror[mirror["yearweek"].map(published).astype(bool)].reset_index(drop=True)
    out["vintage"] = pd.Series(pd.NaT, index=out.index, dtype="datetime64[ns]")
    return out
