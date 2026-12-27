"""Reporting delays: how each week's values fill in and change after ECDC first publishes them.

The delay of a release is counted in whole weeks from the Sunday ending the week: the
Friday right after it is delay 0.
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import partial

import pandas as pd

from . import store
from .api import (
    POSITIVITY,
    VINTAGE,
    OneOrMany,
    WeekLike,
    _filter_weeks,
    _is_positivity,
    _load,
    _load_positivity,
    _pathogen_positivity,
    _positivity_output,
    _resolve_age_groups,
    _resolve_countries,
    _resolve_pathogens,
    _resolve_settings,
    _to_output,
    _week_ranges,
)
from .exceptions import DataNotFoundError, InvalidParameterError
from .indicators import POSITIVITY_FILES, Indicator, get_indicator
from .types import AGE_GROUPS, SERIES_COLUMNS
from .utils import date_to_yearweek, yearweek_to_date

DELAY = "delay"
# Columns that change from release to release (tests and detections: positivity only)
_VALUE_COLUMNS = ["value", "tests", "detections"]


def get_triangle(
    indicator: str,
    countries: OneOrMany = None,
    start: WeekLike | None = None,
    end: WeekLike | None = None,
    season: OneOrMany = None,
    age_groups: OneOrMany = None,
    pathogen: OneOrMany = None,
    setting: OneOrMany = None,
    max_delay: int = 12,
) -> pd.DataFrame:
    """Each week's value in every ECDC release up to max_delay weeks after it ended.

    The delay is the number of whole weeks from the Sunday ending the week to the
    release: the Friday right after the week is delay 0. If two releases fall in the same
    delay, the later one counts. Values come from ECDC's releases only (see
    ``list_vintages``), never from current data.

    Args:
        indicator: "ili", "ari", "sari" or "positivity".
        countries: Country name(s) or ISO2 code(s), case-insensitive, e.g. "Italy" or
            ["FR", "Spain"]. Default: all countries.
        start: First week to include, as "2024-W40", "2024-10-01" or a date. Either
            season or start is required.
        end: Last week to include (inclusive), in the same formats. Default: the latest.
        season: Season(s) such as "2024/25", which runs from 2024-W40 to 2025-W39.
            Cannot be combined with start/end.
        age_groups: Rates only: age group(s) among "0-4", "5-14", "15-64", "65+" and
            "total". Default: all.
        pathogen: Positivity only: "influenza", "rsv" or "sars-cov-2", or a list.
            Default: all three.
        setting: Positivity only: "primary care" or "hospital", or a list. Default: both.
        max_delay: Largest delay to include, in weeks.

    Returns:
        DataFrame with the columns of the matching query function (``get_data`` or
        ``get_positivity``), vintage (date of the release) and delay. One row per series,
        week and delay, sorted by series, week and delay, where a series is a country and
        age group, plus setting and pathogen for positivity:

        - If a release has no value for a week, value is empty.
        - If ECDC published no release at a delay, there is no row.
        - A week with no value at any delay up to max_delay has no rows: it can't be told
          apart from a country not running surveillance that week.

    Raises:
        InvalidParameterError: Neither season nor start given, an argument that doesn't
            apply to the indicator, or an invalid value.
        DataNotFoundError: A requested country has no data for this indicator, or no
            release covers the requested weeks.
    """
    if season is None and start is None:
        raise InvalidParameterError("Give a season or start: all releases would be read otherwise")
    if isinstance(max_delay, bool) or not isinstance(max_delay, int) or max_delay < 0:
        raise InvalidParameterError(f"max_delay must be a whole number >= 0, got {max_delay!r}")
    week_ranges = _week_ranges(start, end, season)

    # Countries are looked up in current data, so a wrong one fails before releases are read
    names = None
    if _is_positivity(indicator):
        if age_groups is not None:
            raise InvalidParameterError("age_groups only applies to rates, not to positivity")
        pathogens = _resolve_pathogens(pathogen)
        settings = _resolve_settings(setting)
        outputs = {POSITIVITY_FILES[s]: partial(_positivity, s, pathogens) for s in settings}
        if countries is not None:
            current = _load_positivity(settings)
            current = current[current["pathogen"].isin(pathogens)]
            names = _resolve_countries(countries, POSITIVITY, current)
    else:
        for name, value in [("pathogen", pathogen), ("setting", setting)]:
            if value is not None:
                raise InvalidParameterError(f"{name} only applies to positivity")
        ind = get_indicator(indicator)
        outputs = {ind.data_file: partial(_rates, ind, _resolve_age_groups(age_groups))}
        if countries is not None:
            names = _resolve_countries(countries, ind.name, _load(ind))

    published = {file_name: store.release_dates(file_name) for file_name in outputs}
    tables = []
    for file_name, output in outputs.items():
        vintages = _useful_releases(published[file_name], week_ranges, max_delay)
        if not vintages:
            continue
        releases = []
        for vintage in vintages:
            df = _filter_weeks(store.load_release(file_name, vintage), week_ranges)
            releases.append(df if names is None else df[df["countryname"].isin(names)])
        values = output(pd.concat(releases, ignore_index=True))
        tables.append(_by_delay(values, vintages, max_delay))
    if not tables:
        first = min((d for dates in published.values() for d in dates), default="none")
        raise DataNotFoundError(
            f"No release covers the requested weeks at a delay of 0 to {max_delay} weeks "
            f"(first release: {first}); see pyerviss.list_vintages({indicator!r})"
        )

    out = pd.concat(tables, ignore_index=True)
    age_order = {age: i for i, age in enumerate(AGE_GROUPS)}
    return out.sort_values(
        [*(c for c in SERIES_COLUMNS if c in out.columns), "date", VINTAGE],
        key=lambda column: column.map(age_order) if column.name == "age" else column,
        ignore_index=True,
    )


def _rates(ind: Indicator, ages: list[str] | None, df: pd.DataFrame) -> pd.DataFrame:
    df = df[df["indicator"] == ind.ecdc_indicator]
    return _to_output(df if ages is None else df[df["age"].isin(ages)], ind)


def _positivity(setting: str, pathogens: list[str], df: pd.DataFrame) -> pd.DataFrame:
    return _positivity_output(_pathogen_positivity(df[df["pathogen"].isin(pathogens)], setting))


def _useful_releases(
    published: list[date], week_ranges: list[tuple[str, str]], max_delay: int
) -> list[date]:
    """Releases with a delay of 0 to max_delay for a requested week, the last one per delay."""
    useful = {}
    for vintage in published:  # oldest first
        # Weeks end on Sunday, so releases with the same last ended week have the same
        # delay for every week
        last_ended = vintage - timedelta(days=vintage.isoweekday() % 7)
        ended = date_to_yearweek(last_ended)
        for first, last in week_ranges:
            # min: an open end, "9999-W52", has no date
            if first <= ended and _delay(vintage, min(last, ended)) <= max_delay:
                useful[last_ended] = vintage
    return list(useful.values())


def _delay(vintage: date, year_week: str) -> int:
    return (vintage - yearweek_to_date(year_week)).days // 7


def _by_delay(values: pd.DataFrame, vintages: list[date], max_delay: int) -> pd.DataFrame:
    """Rows for each week and release in ``values``, plus those of releases without a value."""
    weeks = values.columns.drop([VINTAGE, *values.columns.intersection(_VALUE_COLUMNS)])
    releases = pd.DataFrame({VINTAGE: pd.to_datetime(vintages).astype("datetime64[ns]")})
    # The grid tells a week missing from a release (empty value) from no release (no row)
    grid = values[list(weeks)].drop_duplicates().merge(releases, how="cross")
    grid[DELAY] = (grid[VINTAGE] - grid["date"]).dt.days // 7
    grid = grid[grid[DELAY].between(0, max_delay)]
    out = grid.merge(values, on=[*weeks, VINTAGE], how="left")
    reported = out["value"].notna().groupby([out[c] for c in weeks], dropna=False)
    out = out[reported.transform("any").astype(bool)]
    return out[[*values.columns, DELAY]].astype({DELAY: "int64"})
