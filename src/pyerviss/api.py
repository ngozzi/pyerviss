"""Public API: query ILI, ARI and SARI rates and virological positivity.

Rate queries (``get_ili``, ``get_ari``, ``get_sari``, ``get_data``) return a long-format
DataFrame with one row per country, week and age group, sorted by country, date and age
group:

    indicator     "ili", "ari" or "sari"
    country       Country name as used by ECDC, e.g. "Czechia"
    country_code  ISO 3166-1 alpha-2 code, e.g. "CZ"
    year_week     ISO week, e.g. "2024-W40"
    date          Last day (Sunday) of the ISO week
    age           Age group: "0-4", "5-14", "15-64", "65+" or "total"
    value         The rate
    unit          What value is a rate of:
                  - "per 100,000 population" (SARI: hospital catchment population)
                  - "per 100,000 consultations": ILI/ARI in Cyprus, Finland,
                    Luxembourg, Malta
                  - "per 100,000 hospital admissions": SARI in Greece, Ireland,
                    Latvia, Luxembourg
                  Rates with different units are not directly comparable.
                  Slovakia's SARI data counts ICU admissions only.

``get_positivity`` returns the same layout with setting and pathogen columns, value in
percent, and the tests and detections counts the positivity is computed from.
``get_detections`` splits influenza and RSV detections by type or subtype.

With ``as_of``, data is returned as ECDC published it on that date, with an extra
``vintage`` column (see ``pyerviss.vintages``).
"""

from __future__ import annotations

import difflib
from collections.abc import Iterable
from datetime import date

import pandas as pd

from .cache import clear_cache
from .data_loader import load_csv, update_data
from .exceptions import DataNotFoundError, InvalidParameterError
from .indicators import (
    INDICATORS,
    PATHOGEN_ALIASES,
    PATHOGENS,
    POSITIVITY_FILES,
    Indicator,
    get_indicator,
)
from .store import release_dates
from .types import AGE_GROUPS, COUNTRY_ALIASES, COUNTRY_CODES
from .utils import parse_season, season_of, to_yearweek, yearweek_to_date
from .vintages import load_as_of, parse_as_of

COLUMNS = [
    "indicator",
    "country",
    "country_code",
    "year_week",
    "date",
    "age",
    "value",
    "unit",
]
POSITIVITY_COLUMNS = [
    "indicator",
    "setting",
    "pathogen",
    "country",
    "country_code",
    "year_week",
    "date",
    "age",
    "value",
    "unit",
    "tests",
    "detections",
]
VINTAGE = "vintage"
POSITIVITY = "positivity"
DETECTIONS = "detections"
DETECTION_LEVELS = ("type", "subtype")
DETECTION_COLUMNS = [
    "indicator",
    "setting",
    "pathogen",
    "type",
    "subtype",
    "country",
    "country_code",
    "year_week",
    "date",
    "age",
    "value",
    "unit",
    "share",
    "total",
]
# ECDC pathogentype -> type, and influenza pathogensubtype -> subtype. Labels not listed
# here are kept as ECDC publishes them. RSV has no subtypes: its subtype is its type.
_TYPES = {
    "Influenza A": "A",
    "Influenza B": "B",
    "Influenza untyped": "untyped",
    "Influenza unknown": "untyped",
    "RSV-A": "RSV-A",
    "RSV-B": "RSV-B",
    "RSV untyped": "untyped",
}
_SUBTYPES = {
    "A(H1)pdm09": "A(H1)pdm09",
    "A(H3)": "A(H3)",
    "A (unknown)": "A (unknown)",
    "B/Vic": "B/Victoria",
    "B/Yam": "B/Yamagata",
    "B (unknown)": "B (unknown)",
    "Influenza untyped": "untyped",
    "unk": "untyped",
}
_CATEGORY_ORDER = [
    "A",
    "A(H1)pdm09",
    "A(H3)",
    "A (unknown)",
    "B",
    "B/Victoria",
    "B/Yamagata",
    "B (unknown)",
    "RSV-A",
    "RSV-B",
    "untyped",
]
# Pathogens ECDC splits by type (SARS-CoV-2 is published as a total only)
_WITH_TYPES = ["Influenza", "RSV"]

# Shared by get_data and the per-indicator functions, so their docs can't drift apart
_FILTER_ARGS = """
        countries: Country name(s) or ISO2 code(s), case-insensitive, e.g. "Italy" or
            ["FR", "Spain"]. Default: all countries.
        start: First week to include, as "2024-W40", "2024-10-01" or a date.
        end: Last week to include (inclusive), in the same formats.
        season: Season(s) such as "2024/25", which runs from 2024-W40 to 2025-W39.
            Cannot be combined with start/end.
        age_groups: Age group(s) among "0-4", "5-14", "15-64", "65+" and "total".
            Default: all. Before 2022-W25, some countries only have "total".
        as_of: Return the data as ECDC published it on this date (a date or
            "YYYY-MM-DD"), for backtesting without later revisions. Default: current
            data.
"""
_RETURNS_RAISES = """
    Returns:
        DataFrame with columns indicator ("ili", "ari" or "sari"), country,
        country_code, year_week, date (Sunday of the week), age, value (the rate) and
        unit (e.g. "per 100,000 population"). Empty if nothing matches. With as_of,
        also vintage: the date of the ECDC release a row comes from, or NaT for weeks
        older than the release covers.

    Raises:
        InvalidParameterError: Unknown indicator, country or age group, a malformed
            week or season, or season combined with start/end.
        DataNotFoundError: A requested country has no data for this indicator.
"""


def _query_doc(summary: str, indicator_arg: bool = False) -> str:
    indicator = '\n        indicator: "ili", "ari" or "sari".' if indicator_arg else ""
    return f"{summary}\n\n    Args:{indicator}{_FILTER_ARGS}{_RETURNS_RAISES}"


WeekLike = str | date
DateLike = str | date
OneOrMany = str | Iterable[str] | None


def get_data(
    indicator: str,
    countries: OneOrMany = None,
    start: WeekLike | None = None,
    end: WeekLike | None = None,
    season: OneOrMany = None,
    age_groups: OneOrMany = None,
    as_of: DateLike | None = None,
) -> pd.DataFrame:
    ind = get_indicator(indicator)
    week_ranges = _week_ranges(start, end, season)
    ages = _resolve_age_groups(age_groups)

    df = _load(ind, as_of)
    if countries is not None:
        df = df[df["countryname"].isin(_resolve_countries(countries, ind.name, df))]
    if ages is not None:
        df = df[df["age"].isin(ages)]
    df = _filter_weeks(df, week_ranges)
    return _to_output(df, ind)


get_data.__doc__ = _query_doc("Get rates for an indicator, optionally filtered.", True)


def get_ili(
    countries: OneOrMany = None,
    start: WeekLike | None = None,
    end: WeekLike | None = None,
    season: OneOrMany = None,
    age_groups: OneOrMany = None,
    as_of: DateLike | None = None,
) -> pd.DataFrame:
    return get_data("ili", countries, start, end, season, age_groups, as_of)


get_ili.__doc__ = _query_doc(
    "Weekly influenza-like illness (ILI) consultation rates (primary care)."
)


def get_ari(
    countries: OneOrMany = None,
    start: WeekLike | None = None,
    end: WeekLike | None = None,
    season: OneOrMany = None,
    age_groups: OneOrMany = None,
    as_of: DateLike | None = None,
) -> pd.DataFrame:
    return get_data("ari", countries, start, end, season, age_groups, as_of)


get_ari.__doc__ = _query_doc(
    "Weekly acute respiratory infection (ARI) consultation rates (primary care)."
)


def get_sari(
    countries: OneOrMany = None,
    start: WeekLike | None = None,
    end: WeekLike | None = None,
    season: OneOrMany = None,
    age_groups: OneOrMany = None,
    as_of: DateLike | None = None,
) -> pd.DataFrame:
    return get_data("sari", countries, start, end, season, age_groups, as_of)


get_sari.__doc__ = _query_doc(
    "Weekly severe acute respiratory infection (SARI) rates (hospitals; Slovakia: ICU)."
)


def get_positivity(
    pathogen: OneOrMany = None,
    setting: OneOrMany = None,
    countries: OneOrMany = None,
    start: WeekLike | None = None,
    end: WeekLike | None = None,
    season: OneOrMany = None,
    as_of: DateLike | None = None,
) -> pd.DataFrame:
    """Weekly test positivity for influenza, RSV and SARS-CoV-2.

    Positivity is the percentage of tested samples that were positive. Primary care
    samples come from patients with ILI and/or ARI at sentinel GPs; hospital samples
    from SARI patients. Data is available for all ages combined only.

    Args:
        pathogen: "influenza", "rsv" or "sars-cov-2" (case-insensitive; "flu" and
            "covid" are accepted), or a list. Default: all three.
        setting: "primary care" or "hospital", or a list. Default: both.
        countries: Country name(s) or ISO2 code(s), case-insensitive. "EU/EEA" (code
            "EU") is ECDC's aggregate for the region. Default: all countries.
        start: First week to include, as "2024-W40", "2024-10-01" or a date.
        end: Last week to include (inclusive), in the same formats.
        season: Season(s) such as "2024/25", which runs from 2024-W40 to 2025-W39.
            Cannot be combined with start/end.
        as_of: Return the data as ECDC published it on this date (a date or
            "YYYY-MM-DD"), for backtesting without later revisions. Default: current
            data.

    Returns:
        DataFrame with columns indicator ("positivity"), setting, pathogen
        ("Influenza", "RSV" or "SARS-CoV-2"), country, country_code, year_week, date
        (Sunday of the week), age ("total"), value (positivity in percent), unit ("%"),
        tests and detections (the counts positivity is computed from; small numbers of
        tests make positivity noisy). Empty if nothing matches. With as_of, also
        vintage: the date of the ECDC release a row comes from, or NaT for weeks older
        than the release covers.

    Raises:
        InvalidParameterError: Unknown pathogen, setting or country, a malformed week
            or season, or season combined with start/end.
        DataNotFoundError: A requested country has no positivity data for the
            requested pathogens and settings.
    """
    pathogens = _resolve_pathogens(pathogen)
    settings = _resolve_settings(setting)
    week_ranges = _week_ranges(start, end, season)

    df = _load_positivity(settings, as_of)
    df = df[df["pathogen"].isin(pathogens)]
    if countries is not None:
        df = df[df["countryname"].isin(_resolve_countries(countries, POSITIVITY, df))]
    df = _filter_weeks(df, week_ranges)
    return _positivity_output(df)


def get_detections(
    pathogen: OneOrMany = None,
    setting: OneOrMany = None,
    countries: OneOrMany = None,
    start: WeekLike | None = None,
    end: WeekLike | None = None,
    season: OneOrMany = None,
    level: str = "type",
    as_of: DateLike | None = None,
) -> pd.DataFrame:
    """Weekly influenza and RSV detections by type or subtype, with their shares.

    For each country and week: how many positive samples were of each type (influenza A,
    B; RSV-A, RSV-B) or subtype (A(H1)pdm09, A(H3), B/Victoria...), and that
    category's share of all detections of the pathogen. Samples that were not typed or
    subtyped are kept as categories ("untyped", "A (unknown)", "B (unknown)"), so
    shares add up to 1; for shares among typed samples only, drop those rows and
    rescale.

    ECDC only publishes categories with at least one detection: a category missing
    from a week means 0 detections. Weeks without any typed detection have no rows,
    and neither do weeks before a country started reporting types (for RSV, mostly
    before 2021).

    Args:
        pathogen: "influenza" or "rsv" (case-insensitive; "flu" is accepted), or both.
            Default: both. SARS-CoV-2 detections are not split by type.
        setting: "primary care" or "hospital", or a list. Default: both.
        countries: Country name(s) or ISO2 code(s), case-insensitive. Default: all.
        start: First week to include, as "2024-W40", "2024-10-01" or a date.
        end: Last week to include (inclusive), in the same formats.
        season: Season(s) such as "2024/25", which runs from 2024-W40 to 2025-W39.
            Cannot be combined with start/end.
        level: "type" (influenza A, B, untyped; RSV-A, RSV-B, untyped) or "subtype"
            (A(H1)pdm09, A(H3), A (unknown), B/Victoria, B/Yamagata, B (unknown),
            untyped; RSV is the same as at type level).
        as_of: Return the data as ECDC published it on this date (a date or
            "YYYY-MM-DD"), for backtesting without later revisions. Default: current
            data.

    Returns:
        DataFrame with columns indicator ("detections"), setting, pathogen
        ("Influenza" or "RSV"), type, subtype (with level="subtype" only), country,
        country_code, year_week, date (Sunday of the week), age ("total"), value
        (number of detections), unit ("count"), share (value / total, NaN when total
        is 0) and total (detections of the pathogen that week, summed over the
        categories). With as_of, also vintage. Empty if nothing matches.

    Raises:
        InvalidParameterError: Unknown or untyped pathogen (SARS-CoV-2), unknown
            setting, country or level, a malformed week or season, or season combined
            with start/end.
        DataNotFoundError: A requested country has no detections for the requested
            pathogens and settings.
    """
    if pathogen is None:
        pathogens = _WITH_TYPES
    else:
        pathogens = _resolve_pathogens(pathogen)
        untyped = [p for p in pathogens if p not in _WITH_TYPES]
        if untyped:
            raise InvalidParameterError(
                f"{', '.join(untyped)} detections are not split by type; "
                "get_detections covers influenza and RSV"
            )
    if level not in DETECTION_LEVELS:
        raise InvalidParameterError(
            f"Unknown level {level!r}; available: {', '.join(map(repr, DETECTION_LEVELS))}"
        )
    settings = _resolve_settings(setting)
    week_ranges = _week_ranges(start, end, season)

    df = _load_detections(settings, pathogens, level, as_of)
    if countries is not None:
        df = df[df["countryname"].isin(_resolve_countries(countries, DETECTIONS, df))]
    df = _filter_weeks(df, week_ranges)
    return _detections_output(df, level)


def coverage(indicator: str, as_of: DateLike | None = None) -> pd.DataFrame:
    """Per country: first and last week with data, number of weeks, and unit.

    Args:
        indicator: "ili", "ari", "sari" or "positivity".
        as_of: Describe the data as ECDC published it on this date. Default: current data.

    Returns:
        A DataFrame. For rates, one row per country with columns country, country_code,
        first_week, last_week, n_weeks (weeks with data in any age group), age_groups
        and unit. For positivity, one row per setting, pathogen and country with
        columns setting, pathogen, country, country_code, first_week, last_week,
        n_weeks and unit.
    """
    if _is_positivity(indicator):
        return _positivity_coverage(as_of)
    ind = get_indicator(indicator)
    df = _load(ind, as_of)
    grouped = df.groupby("countryname")
    out = pd.DataFrame(
        {
            "first_week": grouped["yearweek"].min(),
            "last_week": grouped["yearweek"].max(),
            "n_weeks": grouped["yearweek"].nunique(),
            "age_groups": grouped["age"].agg(
                lambda ages: [a for a in AGE_GROUPS if a in set(ages)]
            ),
        }
    ).reset_index(names="country")
    out.insert(1, "country_code", out["country"].map(COUNTRY_CODES))
    out["unit"] = out["country"].map(ind.unit)
    return out


def list_countries(indicator: str) -> list[str]:
    """Countries with data for an indicator ("ili", "ari", "sari" or "positivity")."""
    return sorted(_countries_and_weeks(indicator)["countryname"].unique())


def list_seasons(indicator: str | None = None) -> list[str]:
    """Seasons with data, e.g. ["2014/15", ..., "2026/27"]. Default: any indicator."""
    weeks = _all_weeks(indicator)
    return sorted({season_of(week) for week in weeks})


def latest_week(indicator: str | None = None, as_of: DateLike | None = None) -> str:
    """Most recent week with data, e.g. "2026-W38". Default: across all indicators.

    With as_of, the most recent week ECDC had published on that date.
    """
    return max(_all_weeks(indicator, as_of))


def list_vintages(indicator: str, setting: OneOrMany = None) -> list[date]:
    """Dates of ECDC's releases of an indicator, usable as as_of, oldest first.

    Args:
        indicator: "ili", "ari", "sari" or "positivity".
        setting: For positivity, "primary care" or "hospital", or a list. Default: both
            (dates on which either was published).

    ILI and ARI releases start on 2023-11-24, primary care positivity on 2023-12-01,
    SARI and hospital positivity on 2024-11-08. Most weeks have one release, but ECDC
    skipped some weeks. A new release is listed after this repository's next daily update.
    """
    if _is_positivity(indicator):
        files = [POSITIVITY_FILES[s] for s in _resolve_settings(setting)]
    else:
        if setting is not None:
            raise InvalidParameterError("setting only applies to positivity")
        files = [get_indicator(indicator).data_file]
    return sorted({d for file_name in files for d in release_dates(file_name)})


# --- helpers ----------------------------------------------------------------


def _load_file(file_name: str, as_of: DateLike | None) -> pd.DataFrame:
    """A data file as of now (ECDC's columns) or as of a date (plus vintage)."""
    if as_of is None:
        return load_csv(file_name)
    return load_as_of(file_name, parse_as_of(as_of))


def _load(ind: Indicator, as_of: DateLike | None = None) -> pd.DataFrame:
    df = _load_file(ind.data_file, as_of)
    return df[df["indicator"] == ind.ecdc_indicator]


def _is_positivity(name: str) -> bool:
    return isinstance(name, str) and name.lower() == POSITIVITY


def _load_positivity(settings: list[str], as_of: DateLike | None = None) -> pd.DataFrame:
    """Pathogen-level positivity, one row per setting, pathogen, country and week.

    Columns: setting, pathogen, countryname, yearweek, positivity, tests, detections,
    and vintage if as_of is given.
    """
    frames = [_pathogen_positivity(_load_file(POSITIVITY_FILES[s], as_of), s) for s in settings]
    df = pd.concat(frames, ignore_index=True)
    return df[df["positivity"].notna()].reset_index(drop=True)


def _pathogen_positivity(df: pd.DataFrame, setting: str) -> pd.DataFrame:
    """Pathogen-level positivity from the rows of a setting's data file (one or more vintages).

    Positivity is empty where ECDC published only tests or detections.
    """
    # Pathogen-level rows only: type and subtype rows have detections but no tests
    df = df[(df["pathogentype"] == df["pathogen"]) & (df["age"] == "total")]
    index = ["countryname", "yearweek", "pathogen"]
    if VINTAGE in df.columns:
        # Constant within a week's cells; NaT must not drop rows from the pivot
        df = df.assign(vintage=df[VINTAGE].fillna(pd.Timestamp.min))
        index.append(VINTAGE)
    wide = df.pivot_table(
        index=index,
        columns="indicator",
        values="value",
        aggfunc="first",
    )
    wide = wide.reindex(columns=["positivity", "tests", "detections"]).reset_index()
    if VINTAGE in wide.columns:
        wide[VINTAGE] = wide[VINTAGE].mask(wide[VINTAGE] == pd.Timestamp.min)
    wide.insert(0, "setting", setting)
    return wide


def _load_detections(
    settings: list[str], pathogens: list[str], level: str, as_of: DateLike | None
) -> pd.DataFrame:
    """Detections per setting, pathogen, category, country and week, with their total.

    Columns: setting, pathogen, type, subtype (level "subtype"), countryname, yearweek,
    value, total, and vintage if as_of is given.
    """
    columns = ["pathogen", "type", *(["subtype"] if level == "subtype" else [])]
    frames = []
    for setting in settings:
        df = _load_file(POSITIVITY_FILES[setting], as_of)
        df = df[
            (df["indicator"] == DETECTIONS)
            & df["pathogen"].isin(pathogens)
            & (df["pathogentype"] != df["pathogen"])
            & (df["age"] == "total")
        ]
        # Before 2024-01-12 ECDC also published influenza A and B totals, which would count
        # their subtypes twice
        is_total = df["pathogensubtype"] == "total"
        week_type = [df[c] for c in ["countryname", "yearweek", "pathogen", "pathogentype"]]
        df = df[~is_total | is_total.groupby(week_type).transform("all")]
        types = df["pathogentype"].map(lambda t: _TYPES.get(t, t))
        subtypes = df["pathogensubtype"].map(lambda t: _SUBTYPES.get(t, t))
        # A type's total on its own: detections of unknown subtype
        subtypes = subtypes.mask(subtypes == "total", types + " (unknown)")
        df = df.assign(type=types, subtype=subtypes.where(df["pathogen"] != "RSV", types))
        aggregations = {"value": ("value", "sum")}
        if VINTAGE in df.columns:
            # The same for all of a week's categories
            aggregations[VINTAGE] = (VINTAGE, "max")
        out = (
            df.groupby([*columns, "countryname", "yearweek"], sort=False)
            .agg(**aggregations)
            .reset_index()
        )
        out["total"] = out.groupby(["pathogen", "countryname", "yearweek"])["value"].transform(
            "sum"
        )
        out.insert(0, "setting", setting)
        frames.append(out)
    return pd.concat(frames, ignore_index=True)


def _countries_and_weeks(indicator: str, as_of: DateLike | None = None) -> pd.DataFrame:
    """countryname and yearweek columns for an indicator, including positivity."""
    if _is_positivity(indicator):
        return _load_positivity(list(POSITIVITY_FILES), as_of)
    if isinstance(indicator, str) and indicator.lower() in INDICATORS:
        return _load(get_indicator(indicator), as_of)
    names = ", ".join([*INDICATORS, POSITIVITY])
    raise InvalidParameterError(f"Unknown indicator {indicator!r}; available: {names}")


def _all_weeks(indicator: str | None, as_of: DateLike | None = None) -> set[str]:
    names = [indicator] if indicator is not None else [*INDICATORS, POSITIVITY]
    weeks: set[str] = set()
    for name in names:
        weeks.update(_countries_and_weeks(name, as_of)["yearweek"].unique())
    if not weeks:
        raise DataNotFoundError("No data available")
    return weeks


def _as_list(value: str | Iterable[str], name: str) -> list[str]:
    message = f"{name} must be a string or a non-empty list of strings"
    try:
        values = [value] if isinstance(value, str) else list(value)
    except TypeError:
        raise InvalidParameterError(message) from None
    if not values or not all(isinstance(v, str) for v in values):
        raise InvalidParameterError(message)
    return values


def _week_ranges(
    start: WeekLike | None, end: WeekLike | None, season: OneOrMany
) -> list[tuple[str, str]]:
    if season is not None and (start is not None or end is not None):
        raise InvalidParameterError("Use either season or start/end, not both")
    if season is not None:
        return [parse_season(s) for s in _as_list(season, "season")]
    if start is None and end is None:
        return []
    first = to_yearweek(start) if start is not None else "0000-W01"
    last = to_yearweek(end) if end is not None else "9999-W52"
    if first > last:
        raise InvalidParameterError(f"start ({first}) is after end ({last})")
    return [(first, last)]


def _filter_weeks(df: pd.DataFrame, week_ranges: list[tuple[str, str]]) -> pd.DataFrame:
    if not week_ranges:
        return df
    mask = pd.Series(False, index=df.index)
    for first, last in week_ranges:
        mask |= (df["yearweek"] >= first) & (df["yearweek"] <= last)
    return df[mask]


def _resolve_age_groups(age_groups: OneOrMany) -> list[str] | None:
    if age_groups is None:
        return None
    ages = _as_list(age_groups, "age_groups")
    unknown = [a for a in ages if a not in AGE_GROUPS]
    if unknown:
        raise InvalidParameterError(
            f"Unknown age group(s) {unknown}; available: {', '.join(AGE_GROUPS)}"
        )
    return ages


def _resolve_pathogens(pathogen: OneOrMany) -> list[str]:
    """ECDC pathogen names for the requested pathogens (all by default)."""
    if pathogen is None:
        return list(PATHOGENS.values())
    resolved = []
    for name in _as_list(pathogen, "pathogen"):
        key = name.strip().lower()
        key = PATHOGEN_ALIASES.get(key, key)
        if key not in PATHOGENS:
            raise InvalidParameterError(
                f"Unknown pathogen {name!r}; available: {', '.join(PATHOGENS)}"
            )
        resolved.append(PATHOGENS[key])
    return resolved


def _resolve_settings(setting: OneOrMany) -> list[str]:
    if setting is None:
        return list(POSITIVITY_FILES)
    resolved = []
    for name in _as_list(setting, "setting"):
        key = name.strip().lower()
        if key not in POSITIVITY_FILES:
            raise InvalidParameterError(
                f"Unknown setting {name!r}; available: {', '.join(map(repr, POSITIVITY_FILES))}"
            )
        resolved.append(key)
    return resolved


def _resolve_countries(
    countries: str | Iterable[str], indicator: str, df: pd.DataFrame
) -> list[str]:
    lookup = {name.lower(): name for name in COUNTRY_CODES}
    lookup.update({code.lower(): name for name, code in COUNTRY_CODES.items()})
    lookup.update({alias.lower(): name for alias, name in COUNTRY_ALIASES.items()})
    # Countries in the data but missing from COUNTRY_CODES are still accepted by name
    lookup.update({name.lower(): name for name in df["countryname"].unique()})

    available = set(df["countryname"].unique())
    label = indicator.upper() if indicator in INDICATORS else indicator
    # Countries with detections also report positivity
    listed = POSITIVITY if indicator == DETECTIONS else indicator
    resolved = []
    for country in _as_list(countries, "countries"):
        name = lookup.get(country.strip().lower())
        if name is None:
            close = difflib.get_close_matches(country.strip().lower(), lookup, n=3, cutoff=0.6)
            suggestions = list(dict.fromkeys(lookup[key] for key in close))
            hint = f"; did you mean {' or '.join(map(repr, suggestions))}?" if suggestions else ""
            raise InvalidParameterError(f"Unknown country {country!r}{hint}")
        if name not in available:
            raise DataNotFoundError(
                f"{name} has no {label} data; "
                f"use pyerviss.list_countries({listed!r}) to see available countries"
            )
        resolved.append(name)
    return resolved


def _week_dates(year_weeks: pd.Series) -> pd.Series:
    week_dates = {week: pd.Timestamp(yearweek_to_date(week)) for week in year_weeks.unique()}
    return year_weeks.map(week_dates).astype("datetime64[ns]")


def _to_output(df: pd.DataFrame, ind: Indicator) -> pd.DataFrame:
    out = pd.DataFrame(
        {
            "indicator": ind.name,
            "country": df["countryname"],
            "country_code": df["countryname"].map(COUNTRY_CODES),
            "year_week": df["yearweek"],
            "date": _week_dates(df["yearweek"]),
            "age": df["age"],
            "value": df["value"],
            "unit": df["countryname"].map(ind.unit),
        },
        columns=COLUMNS,
    )
    if VINTAGE in df.columns:
        out[VINTAGE] = df[VINTAGE].astype("datetime64[ns]")
    age_order = out["age"].map({age: i for i, age in enumerate(AGE_GROUPS)})
    out = out.assign(_age_order=age_order).sort_values(["country", "date", "_age_order"])
    return out.drop(columns="_age_order").reset_index(drop=True)


def _positivity_output(df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(
        {
            "indicator": POSITIVITY,
            "setting": df["setting"],
            "pathogen": df["pathogen"],
            "country": df["countryname"],
            "country_code": df["countryname"].map(COUNTRY_CODES),
            "year_week": df["yearweek"],
            "date": _week_dates(df["yearweek"]),
            "age": "total",
            "value": df["positivity"].astype("float64"),
            "unit": "%",
            "tests": df["tests"].round().astype("Int64"),
            "detections": df["detections"].round().astype("Int64"),
        },
        columns=POSITIVITY_COLUMNS,
    )
    if VINTAGE in df.columns:
        out[VINTAGE] = df[VINTAGE].astype("datetime64[ns]")
    out = out.sort_values(["setting", "pathogen", "country", "date"])
    return out.reset_index(drop=True)


def _detections_output(df: pd.DataFrame, level: str) -> pd.DataFrame:
    category = "subtype" if level == "subtype" else "type"
    columns = [c for c in DETECTION_COLUMNS if c != "subtype" or level == "subtype"]
    total = df["total"].astype("float64")
    out = pd.DataFrame(
        {
            "indicator": DETECTIONS,
            "setting": df["setting"],
            "pathogen": df["pathogen"],
            "type": df["type"],
            "subtype": df.get("subtype"),
            "country": df["countryname"],
            "country_code": df["countryname"].map(COUNTRY_CODES),
            "year_week": df["yearweek"],
            "date": _week_dates(df["yearweek"]),
            "age": "total",
            "value": df["value"].round().astype("Int64"),
            "unit": "count",
            "share": (df["value"] / total.where(total > 0)).astype("float64"),
            "total": df["total"].round().astype("Int64"),
        },
        columns=columns,
    )
    if VINTAGE in df.columns:
        out[VINTAGE] = df[VINTAGE].astype("datetime64[ns]")
    order = {name: i for i, name in enumerate(_CATEGORY_ORDER)}
    out = out.assign(_order=out[category].map(order).fillna(len(order)))
    out = out.sort_values(["setting", "pathogen", "country", "date", "_order", category])
    return out.drop(columns="_order").reset_index(drop=True)


def _positivity_coverage(as_of: DateLike | None = None) -> pd.DataFrame:
    df = _load_positivity(list(POSITIVITY_FILES), as_of)
    grouped = df.groupby(["setting", "pathogen", "countryname"])
    out = pd.DataFrame(
        {
            "first_week": grouped["yearweek"].min(),
            "last_week": grouped["yearweek"].max(),
            "n_weeks": grouped["yearweek"].nunique(),
        }
    ).reset_index()
    out = out.rename(columns={"countryname": "country"})
    out.insert(3, "country_code", out["country"].map(COUNTRY_CODES))
    out["unit"] = "%"
    return out


__all__ = [
    "clear_cache",
    "coverage",
    "get_ari",
    "get_data",
    "get_detections",
    "get_ili",
    "get_positivity",
    "get_sari",
    "latest_week",
    "list_countries",
    "list_seasons",
    "list_vintages",
    "update_data",
]
