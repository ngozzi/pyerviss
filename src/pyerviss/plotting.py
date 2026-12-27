"""Plots of seasons and reporting delays. Require matplotlib: ``pip install "pyerviss[plot]"``."""

from __future__ import annotations

import math
import warnings
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, overload

import numpy as np
import pandas
import pandas as pd

from .delays import DELAY, _with_completeness, summarize_delays
from .exceptions import InvalidParameterError
from .transforms import add_season_week
from .types import AGE_GROUPS, SERIES_COLUMNS
from .utils import date_to_yearweek, parse_season

if TYPE_CHECKING:
    # Full names, so the API reference links them to matplotlib's documentation
    import matplotlib.axes
    import matplotlib.figure

# Highlighted seasons, most recent first. The first three slots of a palette validated
# for colour-vision deficiency on all pairs; at most three seasons can be highlighted.
HIGHLIGHT_COLORS = ["#2a78d6", "#eb6834", "#1baf7a"]
CONTEXT_COLOR = "#bdbcb6"  # other seasons, with past_seasons=None
# Past seasons shown for context, oldest to most recent: one neutral hue, light to dark,
# validated as an ordinal ramp (monotone lightness, light end at 2.3:1 on white)
PAST_SEASON_COLORS = ["#a9a8a2", "#86857f", "#5f5e59"]
# Past seasons drawn by default, as on ERVISS's dashboard
PAST_SEASONS = 3
TEXT_COLOR = "#52514e"
GRID_COLOR = "#e8e7e3"

# Columns of SERIES_COLUMNS that facet can split on
FACETS = {"age": "age", "country": "country"}
MAX_COLUMNS = 4

# Week that starts a plotted season: 25, as on ERVISS's dashboard, so the summer trough
# comes first and the autumn rise and winter peak are fully visible
PLOT_START_WEEK = 25
# Ticks every TICK_SPACING weeks from the start week (25, 37, 49, 9, 21), labelled with
# the ISO week as on ERVISS's dashboard
TICK_SPACING = 12

# Completeness, in %, at the ends of plot_triangle's colour scale
COMPLETENESS_RANGE = (50, 150)
# plot_triangle writes values in the cells up to this many weeks
MAX_LABELLED_WEEKS = 30
# Height, in inches, that a week label needs
_WEEK_LABEL_HEIGHT = 0.15

_INDICATOR_LABELS = {"ili": "ILI", "ari": "ARI", "sari": "SARI", "positivity": "Positivity"}


@overload
def plot_seasons(
    df: pandas.DataFrame,
    highlight: str | Iterable[str] | None = ...,
    facet: None = ...,
    sharey: bool = ...,
    ax: matplotlib.axes.Axes | None = ...,
    start_week: int = ...,
    past_seasons: int | None = ...,
) -> matplotlib.axes.Axes: ...


@overload
def plot_seasons(
    df: pandas.DataFrame,
    highlight: str | Iterable[str] | None = ...,
    *,
    facet: str,
    sharey: bool = ...,
    ax: matplotlib.axes.Axes | None = ...,
    start_week: int = ...,
    past_seasons: int | None = ...,
) -> matplotlib.figure.Figure: ...


@overload
def plot_seasons(
    df: pandas.DataFrame,
    highlight: str | Iterable[str] | None,
    facet: str,
    sharey: bool = ...,
    ax: matplotlib.axes.Axes | None = ...,
    start_week: int = ...,
    past_seasons: int | None = ...,
) -> matplotlib.figure.Figure: ...


def plot_seasons(
    df: pandas.DataFrame,
    highlight: str | Iterable[str] | None = None,
    facet: str | None = None,
    sharey: bool = False,
    ax: matplotlib.axes.Axes | None = None,
    start_week: int = PLOT_START_WEEK,
    past_seasons: int | None = PAST_SEASONS,
) -> matplotlib.axes.Axes | matplotlib.figure.Figure:
    """Plot one line per season, aligned on the week of the season (W25 to W24).

    As on ERVISS's dashboard, plotted seasons run from week 25 to week 24 of the next
    year, so the summer trough comes first and the autumn rise and winter peak are fully
    visible. A plotted season "2024/25" therefore runs from 2024-W25 to 2025-W24, unlike
    the ``season`` filter of queries (W40 to W39); pass ``start_week=40`` to plot those.

    Highlighted seasons are drawn in colour. For context, the 3 most recent other
    seasons are drawn in shades of grey (darker = more recent) and named in the legend. If ``df``
    has ``ci_low`` and ``ci_high`` columns (see ``add_positivity_ci``), the interval is
    drawn as a band around highlighted seasons. Weeks without data are left as gaps.

    Args:
        df: A result of ``get_ili``, ``get_ari``, ``get_sari`` or ``get_positivity``.
            Without ``facet`` it must contain a single series: one indicator, country
            and age group (and, for positivity, one pathogen and setting).
        highlight: Season(s) to draw in colour, e.g. "2024/25" or ["2023/24",
            "2024/25"] (at most three). Default: the most recent season in ``df``.
        facet: "country" or "age" to draw one panel per country or age group. Every
            other column must then have a single value.
        sharey: Use the same y-axis range in all panels (facets only). Only allowed when
            all panels have the same unit.
        ax: Matplotlib axes to draw on (without facet only). Default: a new figure.
        start_week: ISO week that starts a plotted season. Default 25.
        past_seasons: How many other seasons to draw for context, the most recent ones
            first. Default 3. None draws every season in the data, in a single grey
            labelled "other seasons"; 0 draws only the highlighted seasons.

    Returns:
        The matplotlib ``Axes`` without facet, or the ``Figure`` with facets.

    Raises:
        InvalidParameterError: ``df`` is empty, has several series or repeated weeks, an invalid
            highlight, facet or sharey, or ``ax`` combined with ``facet``.
        ImportError: matplotlib is not installed.
    """
    plt = _import_pyplot()
    df = _validate(df)
    facet_column = _resolve_facet(facet)
    if facet_column is None and sharey:
        raise InvalidParameterError("sharey only applies with facet")
    if facet_column is not None and ax is not None:
        raise InvalidParameterError("ax cannot be combined with facet")

    df = add_season_week(df, start_week)
    seasons = _resolve_highlight(highlight, df)
    ordered = sorted(seasons, reverse=True)  # most recent season gets the first colour
    colors = dict(zip(ordered, HIGHLIGHT_COLORS[: len(ordered)], strict=True))
    context = _context_colors(df, seasons, past_seasons)

    if facet_column is None:
        _require_single_series(df, exclude=None)
        _require_one_row_per_week(df, ["year_week"])
        if ax is None:
            _, ax = plt.subplots(figsize=(8, 4.5), layout="constrained")
        _draw_panel(ax, df, colors, context, start_week)
        ax.set_title(_series_title(df), loc="left", color="black")
        ax.set_ylabel(_axis_label(df), color=TEXT_COLOR)
        ax.set_xlabel("ISO week", color=TEXT_COLOR)
        ax.legend(
            handles=_legend_handles(colors, context, graded=past_seasons is not None),
            **_LEGEND_STYLE,
        )
        return ax

    _require_single_series(df, exclude=facet_column)
    _require_one_row_per_week(df, [facet_column, "year_week"])
    panels = _panel_order(df, facet_column)
    units = {key: _unit(df[df[facet_column] == key]) for key in panels}
    if sharey and len(set(units.values())) > 1:
        raise InvalidParameterError(
            "sharey=True needs the same unit in every panel; got "
            + ", ".join(sorted(set(units.values())))
        )

    fig, axes = _panel_grid(plt, len(panels), sharex=True, sharey=sharey)
    mixed_units = len(set(units.values())) > 1
    for panel_ax, key in zip(axes.flat, panels, strict=False):  # spare axes stay empty
        _draw_panel(panel_ax, df[df[facet_column] == key], colors, context, start_week)
        title = f"{key} ({units[key]})" if mixed_units else str(key)
        panel_ax.set_title(title, loc="left", fontsize="medium", color="black")
    if sharey:
        # The first panel fixed the shared range; fit it to all of them
        axes[0, 0].autoscale(axis="y")
        axes[0, 0].set_ylim(bottom=0)
    # With shared x-axes only the bottom row shows tick labels; label the lowest
    # visible panel of each column instead, since trailing grid cells are hidden
    for column in axes.T:
        lowest = [panel_ax for panel_ax in column if panel_ax.get_visible()][-1]
        lowest.xaxis.set_tick_params(labelbottom=True)
    if not mixed_units:
        for row in axes:
            row[0].set_ylabel(_axis_label(df), color=TEXT_COLOR)
    fig.supxlabel("ISO week", color=TEXT_COLOR, fontsize="medium")
    fig.suptitle(_series_title(df, exclude=facet_column), x=0.01, ha="left")
    handles = _legend_handles(colors, context, graded=past_seasons is not None)
    fig.legend(handles=handles, loc="outside upper right", ncols=len(handles), **_LEGEND_STYLE)
    return fig


@overload
def plot_delays(
    triangle: pandas.DataFrame,
    facet: None = ...,
    horizon: int = ...,
    column: str = ...,
    ax: matplotlib.axes.Axes | None = ...,
) -> matplotlib.axes.Axes: ...


@overload
def plot_delays(
    triangle: pandas.DataFrame,
    facet: str,
    horizon: int = ...,
    column: str = ...,
    ax: matplotlib.axes.Axes | None = ...,
) -> matplotlib.figure.Figure: ...


def plot_delays(
    triangle: pandas.DataFrame,
    facet: str | None = None,
    horizon: int = 8,
    column: str = "value",
    ax: matplotlib.axes.Axes | None = None,
) -> matplotlib.axes.Axes | matplotlib.figure.Figure:
    """Plot how complete a week's value is at each delay after the week ended.

    The line is the median completeness over weeks, in percent of the final value, with a
    band from the 10th to the 90th percentile. The share of weeks with a value is written
    under each delay. The numbers are those of ``summarize_delays``; delays without a
    completeness are left as gaps.

    Args:
        triangle: A result of ``get_triangle``. Without ``facet`` it must contain a
            single series: one indicator, country and age group (and, for positivity, one
            pathogen and setting).
        facet: "country" or "age" to draw one panel per country or age group. Every
            other column must then have a single value. A panel without a week old enough
            to have a final value says so.
        horizon: Delay, in weeks, from which a value counts as final.
        column: "value", or for positivity also "tests" or "detections".
        ax: Matplotlib axes to draw on (without facet only). Default: a new figure.

    Returns:
        The matplotlib ``Axes`` without facet, or the ``Figure`` with facets.

    Raises:
        InvalidParameterError: ``triangle`` is empty, isn't a result of ``get_triangle`` or
            has several series, no week has a release ``horizon`` or more weeks after it
            ended, an invalid facet, horizon or column, or ``ax`` combined with ``facet``.
        ImportError: matplotlib is not installed.
    """
    plt = _import_pyplot()
    facet_column = _check_triangle(triangle, facet, ax, "plot_delays")
    with warnings.catch_warnings():
        # Series without a summary are named by the error below or in their panel
        warnings.filterwarnings("ignore", message="No week has a release")
        summary = summarize_delays(triangle, horizon, column)
    if summary.empty:
        raise InvalidParameterError(
            f"No week has a release {horizon} or more weeks after it ended, so there is no "
            "final value to compare with. Use a larger max_delay in get_triangle or a "
            "smaller horizon, or wait for later releases."
        )
    title = _series_title(triangle, facet_column) + ("" if column == "value" else f": {column}")
    xlabel = "Weeks after the week ended (below: % of weeks reported)"

    if facet_column is None:
        if ax is None:
            _, ax = plt.subplots(figsize=(8, 4.5), layout="constrained")
        handles = _draw_delays(ax, summary, horizon)
        _fit_completeness(ax)
        ax.set_title(title, loc="left", color="black")
        ax.set_ylabel("% of final value", color=TEXT_COLOR)
        ax.set_xlabel(xlabel, color=TEXT_COLOR)
        ax.legend(handles=handles, **_LEGEND_STYLE)
        return ax

    panels = _panel_order(triangle, facet_column)
    # Not sharex: the reported shares under the delays differ
    fig, axes = _panel_grid(plt, len(panels), sharex=False, sharey=True)
    # Room for the shares under each delay and, with one column, for title and legend
    width, height = fig.get_size_inches()
    width = max(width, axes.shape[1] * (0.4 + 0.35 * (horizon + 1)), 7.2)
    fig.set_size_inches(width, height)
    for panel_ax, key in zip(axes.flat, panels, strict=False):  # spare axes stay empty
        handles = _draw_delays(panel_ax, summary[summary[facet_column] == key], horizon)
        panel_ax.tick_params(axis="x", labelsize="x-small")
        panel_ax.set_title(str(key), loc="left", fontsize="medium", color="black")
    _fit_completeness(axes[0, 0])  # shared; once all are drawn, so that the top fits all
    for row in axes:
        row[0].set_ylabel("% of final value", color=TEXT_COLOR)
    fig.supxlabel(xlabel, color=TEXT_COLOR, fontsize="medium")
    fig.suptitle(title, x=0.01, ha="left")
    fig.legend(handles=handles, loc="outside upper right", ncols=len(handles), **_LEGEND_STYLE)
    return fig


@overload
def plot_triangle(
    triangle: pandas.DataFrame,
    facet: None = ...,
    horizon: int = ...,
    column: str = ...,
    ax: matplotlib.axes.Axes | None = ...,
) -> matplotlib.axes.Axes: ...


@overload
def plot_triangle(
    triangle: pandas.DataFrame,
    facet: str,
    horizon: int = ...,
    column: str = ...,
    ax: matplotlib.axes.Axes | None = ...,
) -> matplotlib.figure.Figure: ...


def plot_triangle(
    triangle: pandas.DataFrame,
    facet: str | None = None,
    horizon: int = 8,
    column: str = "value",
    ax: matplotlib.axes.Axes | None = None,
) -> matplotlib.axes.Axes | matplotlib.figure.Figure:
    """Plot each week's value at each delay, in percent of its final value, as a heatmap.

    Weeks run down from the oldest and delays across. Blue cells are below the final
    value and orange cells above it; the percentage is written in the cells up to 30 weeks
    without ``facet``. Other cells are:

    - hatched: ECDC published a release, but without a value for this week;
    - light grey: not in the table, because ECDC published no release at this delay, the
      week was never reported, or ``max_delay`` or a filter left it out;
    - dark grey, "n/a": the final value is 0 or missing, so there is no percentage.

    Every week from the first to the last in the table has a row, so plot seasons that are
    far apart separately.

    Weeks marked "*" are provisional: the table has no release ``horizon`` or more weeks
    after they ended, so their values are in percent of the latest one. For other weeks the
    final value can come from a release after ``horizon``, if ECDC skipped that one: then
    none of the week's cells need be at 100%.

    Args:
        triangle: A result of ``get_triangle``. Without ``facet`` it must contain a
            single series: one indicator, country and age group (and, for positivity, one
            pathogen and setting).
        facet: "country" or "age" to draw one panel per country or age group, all with
            the same weeks. Every other column must then have a single value.
        horizon: Delay, in weeks, from which a value counts as final; also the last delay
            drawn.
        column: "value", or for positivity also "tests" or "detections".
        ax: Matplotlib axes to draw on (without facet only). Default: a new figure.

    Returns:
        The matplotlib ``Axes`` without facet, or the ``Figure`` with facets.

    Raises:
        InvalidParameterError: ``triangle`` is empty, isn't a result of ``get_triangle`` or
            has several series, an invalid facet, horizon or column, or ``ax`` combined
            with ``facet``.
        ImportError: matplotlib is not installed.
    """
    plt = _import_pyplot()
    facet_column = _check_triangle(triangle, facet, ax, "plot_triangle")
    df = _with_completeness(triangle, horizon, column)
    df["reported"] = df[column].notna()
    # Every week of the period, also those that were never reported
    sundays = pd.date_range(df["date"].min(), df["date"].max(), freq="7D")
    weeks = [date_to_yearweek(sunday) for sunday in sundays]
    title = _series_title(df, facet_column) + ("" if column == "value" else f": {column}")
    xlabel = "Weeks after the week ended"
    provisional = not df["mature"].all()
    if provisional:
        xlabel += (
            f"\n* provisional: the table has no release {horizon} or more weeks\n"
            "after the week ended, so shown as % of the latest value"
        )

    if facet_column is None:
        if ax is None:
            figsize = (7, max(3.0, 1.6 + 0.24 * len(weeks)))
            _, ax = plt.subplots(figsize=figsize, layout="constrained")
        states = _draw_triangle(ax, df, weeks, horizon, len(weeks) <= MAX_LABELLED_WEEKS)
        # The legend goes between title and heatmap, which has no free space: in one row, or
        # in one per entry with the longest one
        rows = len(states) if "undefined" in states else 1
        pad = 6 + 14 * rows if states else None
        ax.set_title(title, loc="left", color="black", pad=pad)
        ax.set_xlabel(xlabel, color=TEXT_COLOR)
        if states:
            ax.legend(
                handles=_state_handles(states),
                loc="lower left",
                bbox_to_anchor=(0, 1),
                borderaxespad=0.2,
                borderpad=0,
                ncols=1 if rows > 1 else 2,
                **_LEGEND_STYLE,
            )
        _completeness_colorbar(ax.figure, [ax], provisional)
        return ax

    panels = _panel_order(df, facet_column)
    # Not sharey: which weeks are provisional can differ
    fig, axes = _panel_grid(plt, len(panels), sharex=False, sharey=False)
    width, height = fig.get_size_inches()
    row_height = max(height / len(axes), 0.8 + 0.1 * len(weeks))
    fig.set_size_inches(max(width, 7.2), 1 + row_height * len(axes))
    states = set()
    for panel_ax, key in zip(axes.flat, panels, strict=False):  # spare axes stay empty
        panel = df[df[facet_column] == key]
        states |= _draw_triangle(panel_ax, panel, weeks, horizon, labels=False)
        panel_ax.set_title(str(key), loc="left", fontsize="medium", color="black")
    fig.supxlabel(xlabel, color=TEXT_COLOR, fontsize="medium")
    fig.suptitle(title, x=0.01, ha="left")
    if states:
        handles = _state_handles(states)
        # Too wide to share a row with the title: the empty legend title leaves room for it
        fig.legend(
            handles=handles,
            loc="outside upper left",
            ncols=3,
            title=" ",
            title_fontsize="large",
            **_LEGEND_STYLE,
        )
    _completeness_colorbar(fig, list(axes.flat[: len(panels)]), provisional)
    return fig


# --- helpers ----------------------------------------------------------------


def _import_pyplot() -> Any:
    try:
        import matplotlib.pyplot as plt
    except ImportError as error:
        raise ImportError('Plotting requires matplotlib: pip install "pyerviss[plot]"') from error
    return plt


def _panel_grid(
    plt: Any, n: int, *, sharex: bool, sharey: bool
) -> tuple[matplotlib.figure.Figure, np.ndarray]:
    """A figure and its 2-D array of axes, with n visible panels."""
    # Roughly square grids (4 panels -> 2x2), at most MAX_COLUMNS wide
    ncols = min(MAX_COLUMNS, math.ceil(math.sqrt(n)))
    nrows = math.ceil(n / ncols)
    fig, axes = plt.subplots(
        nrows,
        ncols,
        figsize=(3.6 * ncols, 2.8 * nrows),
        sharex=sharex,
        sharey=sharey,
        squeeze=False,
        layout="constrained",
    )
    for unused in axes.flat[n:]:
        unused.set_visible(False)
    return fig, axes


def _validate(df: pd.DataFrame, function: str = "plot_seasons") -> pd.DataFrame:
    if not isinstance(df, pd.DataFrame):
        raise InvalidParameterError(f"{function} expects a DataFrame from a pyerviss query")
    missing = [c for c in ["indicator", "country", "year_week", "value", "unit"] if c not in df]
    if missing:
        source = "a pyerviss query" if function == "plot_seasons" else "get_triangle"
        raise InvalidParameterError(
            f"The table is missing column(s) {missing}; {function} needs a result of {source}"
        )
    if df.empty:
        raise InvalidParameterError("The table is empty: nothing to plot")
    return df


def _resolve_facet(facet: str | None) -> str | None:
    if facet is None:
        return None
    key = facet.lower() if isinstance(facet, str) else facet
    if key not in FACETS:
        raise InvalidParameterError(
            f"Unknown facet {facet!r}; available: {', '.join(map(repr, FACETS))}"
        )
    return FACETS[key]


def _resolve_highlight(highlight: str | Iterable[str] | None, df: pd.DataFrame) -> list[str]:
    if highlight is None:
        return [str(df["season"].max())]
    seasons = [highlight] if isinstance(highlight, str) else list(highlight)
    if not seasons or len(seasons) > len(HIGHLIGHT_COLORS):
        raise InvalidParameterError(
            f"highlight takes 1 to {len(HIGHLIGHT_COLORS)} seasons, got {len(seasons)}"
        )
    normalized = []
    for season in seasons:
        first, _ = parse_season(season)  # validates the format
        start_year = int(first[:4])
        normalized.append(f"{start_year}/{(start_year + 1) % 100:02d}")
    return list(dict.fromkeys(normalized))


def _context_colors(
    df: pd.DataFrame, highlighted: list[str], past_seasons: int | None
) -> dict[str, str]:
    """Colour of each context season: the most recent past_seasons, graded, or all, grey."""
    if past_seasons is not None and (
        isinstance(past_seasons, bool) or not isinstance(past_seasons, int) or past_seasons < 0
    ):
        raise InvalidParameterError(
            f"past_seasons must be a number of seasons (0 or more) or None, got {past_seasons!r}"
        )
    others = sorted(set(df["season"]) - set(highlighted))
    if past_seasons is None:
        return dict.fromkeys(others, CONTEXT_COLOR)
    shown = others[-past_seasons:] if past_seasons else []
    return dict(zip(shown, _grey_ramp(len(shown)), strict=True))


def _grey_ramp(n: int) -> list[str]:
    """n shades from PAST_SEASON_COLORS, light to dark; the darkest end for n <= 3."""
    if n <= len(PAST_SEASON_COLORS):
        return PAST_SEASON_COLORS[len(PAST_SEASON_COLORS) - n :]
    light, dark = (
        [int(c[i : i + 2], 16) for i in (1, 3, 5)]
        for c in (PAST_SEASON_COLORS[0], PAST_SEASON_COLORS[-1])
    )
    return [
        "#"
        + "".join(
            f"{round(a + (b - a) * k / (n - 1)):02x}" for a, b in zip(light, dark, strict=True)
        )
        for k in range(n)
    ]


def _require_single_series(
    df: pd.DataFrame, exclude: str | None, function: str = "plot_seasons"
) -> None:
    for column in SERIES_COLUMNS:
        if column == exclude or column not in df:
            continue
        values = df[column].dropna().unique()
        if len(values) > 1:
            shown = ", ".join(map(str, sorted(values)[:5])) + (", ..." if len(values) > 5 else "")
            hint = {
                "age": 'filter with age_groups="total" (or another group), or use facet="age"',
                "country": 'filter to one country, or use facet="country"',
            }.get(column, f"filter to one {column}")
            raise InvalidParameterError(
                f"The table has {len(values)} values of {column} ({shown}); {function} draws one "
                f"series per panel. Fix: {hint}"
            )


def _require_one_row_per_week(df: pd.DataFrame, columns: list[str]) -> None:
    if df.duplicated(columns).any():
        raise InvalidParameterError(
            "The table has several rows for the same week, e.g. from get_triangle or from "
            "combining overlapping tables; keep one row per week"
        )


def _check_triangle(
    triangle: pd.DataFrame, facet: str | None, ax: matplotlib.axes.Axes | None, function: str
) -> str | None:
    """Check the arguments that plots of a triangle share; returns the facet's column."""
    _validate(triangle, function)
    facet_column = _resolve_facet(facet)
    if facet_column is not None and ax is not None:
        raise InvalidParameterError("ax cannot be combined with facet")
    _require_single_series(triangle, facet_column, function)
    return facet_column


def _panel_order(df: pd.DataFrame, column: str) -> list[str]:
    keys = list(pd.unique(df[column]))
    if column == "age":
        return [a for a in AGE_GROUPS if a in keys] + [a for a in keys if a not in AGE_GROUPS]
    return keys  # query results are sorted by country


def _draw_panel(
    ax: matplotlib.axes.Axes,
    df: pd.DataFrame,
    colors: dict[str, str],
    context: dict[str, str],
    start_week: int,
) -> None:
    max_week = int(df["season_week"].max())
    weeks = np.arange(1, max(max_week, 52) + 1)
    has_ci = {"ci_low", "ci_high"} <= set(df.columns)

    def series(season_df: pd.DataFrame, column: str) -> np.ndarray:
        # Reindex on every week so missing weeks become gaps, not interpolated lines
        values = season_df.set_index("season_week")[column].astype("float64")
        return np.asarray(values.reindex(weeks), dtype="float64")

    for season, season_df in df.groupby("season", sort=True):  # oldest first, recent on top
        if str(season) in context:
            ax.plot(weeks, series(season_df, "value"), color=context[str(season)], linewidth=1)
    for season in sorted(colors):  # highlighted seasons on top
        season_df = df[df["season"] == season]
        if season_df.empty:
            ax.text(
                0.98,
                0.95,
                f"no data for {season}",
                transform=ax.transAxes,
                ha="right",
                va="top",
                fontsize="small",
                color=TEXT_COLOR,
            )
            continue
        if has_ci:
            ax.fill_between(
                weeks,
                series(season_df, "ci_low"),
                series(season_df, "ci_high"),
                color=colors[season],
                alpha=0.18,
                linewidth=0,
            )
        ax.plot(
            weeks,
            series(season_df, "value"),
            color=colors[season],
            linewidth=2,
            solid_capstyle="round",
            label=season,
        )

    ax.set_xlim(1, weeks[-1])
    ticks = list(range(1, 53, TICK_SPACING))
    ax.set_xticks(ticks, [str((start_week + t - 2) % 52 + 1) for t in ticks])
    ax.set_ylim(bottom=0)
    _style_axes(ax)


def _style_axes(ax: matplotlib.axes.Axes) -> None:
    ax.grid(axis="y", color=GRID_COLOR, linewidth=1)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID_COLOR)
    ax.tick_params(colors=TEXT_COLOR, labelcolor=TEXT_COLOR)


def _draw_delays(ax: matplotlib.axes.Axes, summary: pd.DataFrame, horizon: int) -> list[Any]:
    """Draw one series' rows of summarize_delays (none: no mature week); returns legend handles."""
    delays = np.arange(horizon + 1)
    by_delay = summary.set_index(DELAY).reindex(delays)
    median, q10, q90 = (
        np.asarray(by_delay[c], dtype="float64") * 100 for c in ("median", "q10", "q90")
    )
    ax.axhline(100, color=TEXT_COLOR, linewidth=1, linestyle="--")
    # Markers, because a value between two gaps has no line
    (line,) = ax.plot(
        delays,
        median,
        color=HIGHLIGHT_COLORS[0],
        linewidth=2,
        marker="o",
        markersize=5,
        solid_capstyle="round",
        label="median week",
    )
    band = ax.fill_between(
        delays,
        q10,
        q90,
        color=HIGHLIGHT_COLORS[0],
        alpha=0.18,
        linewidth=0,
        label="10th to 90th percentile",
    )
    if np.isnan(median).all():
        note = (
            f"no week has a release {horizon} or\nmore weeks after it ended"
            if summary.empty
            else "every final value is 0 or missing"
        )
        ax.text(
            0.5,
            0.5,
            note,
            transform=ax.transAxes,
            ha="center",
            va="center",
            fontsize="small",
            color=TEXT_COLOR,
        )
    shares = ["–" if pd.isna(share) else f"{share:.0%}" for share in by_delay["reported"]]
    ax.set_xticks(delays, [f"{d}\n{share}" for d, share in zip(delays, shares, strict=True)])
    ax.set_xlim(-0.3, horizon + 0.3)
    _style_axes(ax)
    return [line, band]


def _fit_completeness(ax: matplotlib.axes.Axes) -> None:
    """Start the y axis at 0 and leave room for whole markers at 100%."""
    ax.set_ylim(0, max(ax.get_ylim()[1], 105))


def _draw_triangle(
    ax: matplotlib.axes.Axes, df: pd.DataFrame, weeks: list[str], horizon: int, labels: bool
) -> set[str]:
    """Draw one series of _with_completeness; returns which cells without a % it has."""
    from matplotlib.colors import to_rgba
    from matplotlib.patches import Rectangle

    scale = _completeness_scale()
    colors = np.zeros((len(weeks), horizon + 1, 4))  # transparent: no row in the table
    states = set()
    drawn = df[df[DELAY] <= horizon].astype({DELAY: int})
    for week, delay, reported, completeness in zip(
        drawn["year_week"], drawn[DELAY], drawn["reported"], drawn["completeness"], strict=True
    ):
        row = weeks.index(week)
        if not reported:
            states.add("unreported")
            ax.add_patch(
                Rectangle(
                    (delay - 0.5, row - 0.5),
                    1,
                    1,
                    facecolor="white",
                    edgecolor=TEXT_COLOR,
                    hatch="///",
                    linewidth=0,
                )
            )
            continue
        if pd.isna(completeness):
            states.add("undefined")
            color, label = to_rgba(CONTEXT_COLOR), "n/a"
        else:
            color, label = scale.to_rgba(completeness * 100), f"{completeness * 100:.0f}"
        colors[row, delay] = color
        if labels:
            ax.text(
                delay,
                row,
                label,
                ha="center",
                va="center",
                fontsize="small",
                color="black",  # contrast of at least 4.5:1 on the whole colour scale
            )
    if len(drawn) < len(weeks) * (horizon + 1):
        states.add("blank")

    ax.imshow(colors, aspect="auto", interpolation="nearest")
    ax.set_facecolor(GRID_COLOR)  # seen where there is no row: white would read as 100%
    ax.set_xticks(range(horizon + 1))
    # Label as many weeks as fit, but mark every provisional one
    week_height = ax.bbox.height / ax.figure.dpi / len(weeks)
    step = math.ceil(_WEEK_LABEL_HEIGHT / week_height)
    provisional = set(df.loc[~df["mature"], "year_week"])
    ax.set_yticks(
        range(len(weeks)),
        [
            (week if row % step == 0 else "") + ("*" if week in provisional else "")
            for row, week in enumerate(weeks)
        ],
    )
    # Lines between cells, in the background's colour so that blank areas stay blank
    ax.set_xticks(np.arange(0.5, horizon), minor=True)
    ax.set_yticks(np.arange(0.5, len(weeks) - 1), minor=True)
    ax.grid(which="minor", color=GRID_COLOR, linewidth=0.5)
    for spine in ax.spines.values():
        spine.set_color(GRID_COLOR)
    ax.tick_params(which="both", length=0, labelcolor=TEXT_COLOR, labelsize="small")
    return states


def _completeness_scale() -> Any:
    from matplotlib.cm import ScalarMappable
    from matplotlib.colors import LinearSegmentedColormap, Normalize

    below, above = HIGHLIGHT_COLORS[:2]
    cmap = LinearSegmentedColormap.from_list("completeness", [below, "white", above])
    return ScalarMappable(Normalize(*COMPLETENESS_RANGE), cmap)


def _completeness_colorbar(fig: Any, axes: list[Any], provisional: bool) -> None:
    # At most 4 inches long, next to the first weeks, and 0.15 wide
    height = max(ax.bbox.y1 for ax in axes) - min(ax.bbox.y0 for ax in axes)
    height /= fig.dpi
    length = min(height, 4)
    bar = fig.colorbar(
        _completeness_scale(),
        # With a list, matplotlib can't make room for the bar under tight_layout
        ax=axes if len(axes) > 1 else axes[0],
        extend="both",
        fraction=0.05,
        shrink=length / height,
        aspect=length / 0.15,
        anchor=(0, 1),
    )
    label = "% of final value"
    if provisional and length > 2.5:  # else longer than the bar
        label += " (*: latest)"
    bar.set_label(label, color=TEXT_COLOR)
    bar.outline.set_visible(False)
    bar.ax.tick_params(colors=TEXT_COLOR, labelsize="small")


def _state_handles(states: set[str]) -> list[Any]:
    """Legend entries for the kinds of cells without a percentage that were drawn."""
    from matplotlib.patches import Patch

    handles = {
        "unreported": Patch(
            facecolor="white",
            edgecolor=TEXT_COLOR,
            hatch="///",
            linewidth=0,
            label="not reported",
        ),
        "blank": Patch(color=GRID_COLOR, label="not in the table"),
        "undefined": Patch(color=CONTEXT_COLOR, label="n/a: final value is 0 or missing"),
    }
    return [handle for state, handle in handles.items() if state in states]


_LEGEND_STYLE: dict[str, Any] = {"frameon": False, "fontsize": "small", "labelcolor": TEXT_COLOR}


def _legend_handles(colors: dict[str, str], context: dict[str, str], graded: bool) -> list[Any]:
    from matplotlib.lines import Line2D

    handles = [
        Line2D([], [], color=colors[s], linewidth=2, label=s) for s in sorted(colors, reverse=True)
    ]
    if graded:
        handles += [
            Line2D([], [], color=context[s], linewidth=1, label=s)
            for s in sorted(context, reverse=True)
        ]
    elif context:
        handles.append(Line2D([], [], color=CONTEXT_COLOR, linewidth=1, label="other seasons"))
    return handles


def _unit(df: pd.DataFrame) -> str:
    return " / ".join(map(str, pd.unique(df["unit"].dropna())))


def _axis_label(df: pd.DataFrame) -> str:
    if (df["indicator"] == "positivity").all():
        return "% of tests positive"
    return _unit(df)


def _series_title(df: pd.DataFrame, exclude: str | None = None) -> str:
    indicator = str(df["indicator"].iloc[0])
    title = _INDICATOR_LABELS.get(indicator, indicator)
    if indicator == "positivity":
        title = f"{df['pathogen'].iloc[0]} positivity ({df['setting'].iloc[0]})"
    parts = [title]
    if exclude != "country":
        parts.append(str(df["country"].iloc[0]))
    if exclude != "age" and "age" in df and df["age"].iloc[0] != "total":
        parts.append(f"age {df['age'].iloc[0]}")
    return ", ".join(parts)
