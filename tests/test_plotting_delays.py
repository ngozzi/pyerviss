"""Tests for the plots of reporting delays: checks what is drawn, not rendered images."""

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402
from matplotlib.colors import to_hex, to_rgb  # noqa: E402

import pyerviss as pv  # noqa: E402
from pyerviss import plotting  # noqa: E402
from pyerviss.exceptions import InvalidParameterError  # noqa: E402
from pyerviss.utils import yearweek_to_date  # noqa: E402

BLUE, ORANGE, _ = plotting.HIGHLIGHT_COLORS

pytestmark = pytest.mark.filterwarnings("error")


@pytest.fixture(autouse=True)
def close_figures():
    yield
    plt.close("all")


def make_triangle(values, **columns):
    """A table like get_triangle's from {(country, week): {delay: value}}.

    None is a value missing from a release; a delay left out is a skipped release.
    """
    rows = [
        {
            "indicator": "sari",
            "country": country,
            "country_code": country[:2].upper(),
            "year_week": week,
            "date": pd.Timestamp(yearweek_to_date(week)),
            "age": "total",
            "value": np.nan if value is None else float(value),
            "unit": "per 100,000 population",
            "vintage": pd.Timestamp(yearweek_to_date(week)) + pd.Timedelta(days=7 * delay + 5),
            "delay": delay,
        }
        for (country, week), by_delay in values.items()
        for delay, value in by_delay.items()
    ]
    return pd.DataFrame(rows).assign(**columns)


# Final values (delay 3) 100 and 200; no release at delay 2 for either week
TWO_WEEKS = {
    ("Italy", "2025-W40"): {0: None, 1: 80, 3: 100},
    ("Italy", "2025-W41"): {0: 100, 1: 240, 3: 200},
}


def tick_labels(axis):
    return [label.get_text() for label in axis.get_ticklabels()]


def legend_texts(legend):
    return [text.get_text() for text in legend.get_texts()]


def median_line(ax):
    return next(line for line in ax.get_lines() if to_hex(line.get_color()) == BLUE)


# --- plot_delays ------------------------------------------------------------


def test_line_matches_summary():
    triangle = make_triangle(TWO_WEEKS)
    ax = pv.plot_delays(triangle, horizon=3)
    x, y = median_line(ax).get_data()
    assert list(x) == [0, 1, 2, 3]
    np.testing.assert_allclose(y, pv.summarize_delays(triangle, horizon=3)["median"] * 100)
    np.testing.assert_allclose(y, [50, 100, np.nan, 100])
    assert ax.get_title(loc="left") == "SARI, Italy"
    assert ax.get_ylabel() == "% of final value"
    assert ax.get_xlabel() == "Weeks after the week ended (below: % of weeks reported)"


def test_reported_share_under_ticks():
    ax = pv.plot_delays(make_triangle(TWO_WEEKS), horizon=3)
    assert tick_labels(ax.xaxis)[:2] == ["0\n50%", "1\n100%"]


def test_delay_without_data_is_a_gap():
    ax = pv.plot_delays(make_triangle(TWO_WEEKS), horizon=3)
    assert np.isnan(median_line(ax).get_ydata()[2])
    assert tick_labels(ax.xaxis)[2] == "2\n–"


def test_reference_line_and_band():
    triangle = make_triangle(TWO_WEEKS)
    ax = pv.plot_delays(triangle, horizon=3)
    assert [list(line.get_ydata()) for line in ax.get_lines()].count([100, 100]) == 1
    (band,) = ax.collections
    assert to_hex(band.get_facecolor()[0]) == BLUE
    assert band.get_alpha() == 0.18
    heights = np.concatenate([path.vertices[:, 1] for path in band.get_paths()])
    summary = pv.summarize_delays(triangle, horizon=3)
    assert heights.min() == pytest.approx(summary["q10"].min() * 100)
    assert heights.max() == pytest.approx(summary["q90"].max() * 100)
    assert legend_texts(ax.get_legend()) == ["median week", "10th to 90th percentile"]


def test_column_of_positivity():
    triangle = make_triangle(
        TWO_WEEKS, indicator="positivity", pathogen="Influenza", setting="hospital", unit="%"
    ).assign(tests=lambda df: df["value"] * df["delay"], detections=1.0)
    ax = pv.plot_delays(triangle, horizon=3, column="tests")
    assert ax.get_title(loc="left") == "Influenza positivity (hospital), Italy: tests"
    summary = pv.summarize_delays(triangle, horizon=3, column="tests")
    np.testing.assert_allclose(median_line(ax).get_ydata(), summary["median"] * 100)


THREE_COUNTRIES = {
    (country, "2025-W40"): {0: value, 1: 100}
    for country, value in [("Italy", 50), ("Spain", 80), ("France", 100)]
}


def test_facet_country():
    fig = pv.plot_delays(make_triangle(THREE_COUNTRIES), facet="country", horizon=1)
    visible = [ax for ax in fig.axes if ax.get_visible()]
    assert [ax.get_title(loc="left") for ax in visible] == ["Italy", "Spain", "France"]
    assert [median_line(ax).get_ydata()[0] for ax in visible] == [50, 80, 100]
    assert len({ax.get_ylim() for ax in visible}) == 1
    assert fig._suptitle.get_text() == "SARI"
    assert len(fig.legends) == 1


def test_facet_names_series_without_a_mature_week():
    """Its panel stays, saying why it is empty, instead of a country silently missing."""
    triangle = make_triangle(THREE_COUNTRIES | {("Malta", "2025-W40"): {0: 5}})
    fig = pv.plot_delays(triangle, facet="country", horizon=1)
    malta = fig.axes[3]
    assert malta.get_title(loc="left") == "Malta"
    assert [t.get_text() for t in malta.texts] == [
        "no week has a release 1 or\nmore weeks after it ended"
    ]
    assert tick_labels(malta.xaxis) == ["0\n–", "1\n–"]
    assert not any(ax.texts for ax in fig.axes[:3])


def test_only_zero_final_values_is_noted():
    ax = pv.plot_delays(make_triangle({("Italy", "2025-W40"): {0: 0, 1: 0}}), horizon=1)
    assert [t.get_text() for t in ax.texts] == ["every final value is 0 or missing"]
    assert tick_labels(ax.xaxis) == ["0\n100%", "1\n100%"]


@pytest.mark.parametrize("facet", [None, "country"])
def test_no_mature_week(facet):
    with pytest.raises(InvalidParameterError, match="horizon"):
        pv.plot_delays(make_triangle(TWO_WEEKS), facet=facet, horizon=4)


def check_common_errors(plot):
    """Errors that both plots must raise."""
    triangle = make_triangle(THREE_COUNTRIES)
    with pytest.raises(InvalidParameterError, match=rf'{plot.__name__}.*facet="country"'):
        plot(triangle)
    with pytest.raises(InvalidParameterError, match=plot.__name__):
        plot([1, 2])
    with pytest.raises(InvalidParameterError, match="get_triangle"):
        plot(triangle.drop(columns="delay"), facet="country")
    with pytest.raises(InvalidParameterError, match="Unknown facet"):
        plot(triangle, facet="setting")
    _, ax = plt.subplots()
    with pytest.raises(InvalidParameterError, match="ax cannot be combined"):
        plot(triangle, facet="country", ax=ax)
    assert plot(make_triangle(TWO_WEEKS), ax=ax, horizon=3) is ax


def test_several_countries_without_facet_and_ax():
    check_common_errors(pv.plot_delays)


def test_facet_y_axis_fits_every_panel():
    """The first panel's range must not cut the others: values can exceed 100%."""
    triangle = make_triangle(
        {
            ("Italy", "2025-W40"): {0: 50, 1: 100},
            ("Spain", "2025-W40"): {0: 300, 1: 100},
        }
    )
    fig = pv.plot_delays(triangle, facet="country", horizon=1)
    bottom, top = fig.axes[0].get_ylim()
    assert bottom == 0 and top > 300


def test_markers_at_100_percent_are_not_cut():
    triangle = make_triangle({("Italy", "2025-W40"): {0: 99, 1: 100}})
    assert pv.plot_delays(triangle, horizon=1).get_ylim()[1] >= 105
    assert pv.plot_delays(triangle, facet="country", horizon=1).axes[0].get_ylim()[1] >= 105


def test_facet_text_fits_in_a_narrow_figure():
    """One panel, long title: the title, legend and x label are neither cut nor overlapping."""
    triangle = make_triangle(
        TWO_WEEKS, indicator="positivity", pathogen="Influenza", setting="primary care"
    )
    fig = pv.plot_delays(triangle, facet="country", horizon=3)
    fig.canvas.draw()
    title, label = fig._suptitle.get_window_extent(), fig._supxlabel.get_window_extent()
    assert not title.overlaps(fig.legends[0].get_window_extent())
    assert label.x0 >= 0 and label.x1 <= fig.bbox.x1


# --- plot_triangle ----------------------------------------------------------


MISSING = "not in the table"


def cell_labels(ax):
    """{(row, delay): text} of the labels in the cells."""
    return {
        (round(text.get_position()[1]), round(text.get_position()[0])): text.get_text()
        for text in ax.texts
    }


def hatched(ax):
    """(row, delay) of the cells marked as not reported."""
    return [
        (round(patch.get_y() + 0.5), round(patch.get_x() + 0.5))
        for patch in ax.patches
        if patch.get_hatch() == "///"
    ]


def cell_colors(ax):
    return ax.images[0].get_array()  # RGBA; alpha 0 is a blank cell


def panels(fig):
    return [ax for ax in fig.axes if ax.images]


def test_cell_labels():
    ax = pv.plot_triangle(make_triangle({("Italy", "2025-W40"): {0: 80, 1: 90, 2: 100}}), horizon=2)
    assert cell_labels(ax) == {(0, 0): "80", (0, 1): "90", (0, 2): "100"}
    assert tick_labels(ax.xaxis) == ["0", "1", "2"]
    assert ax.get_title(loc="left") == "SARI, Italy"
    assert ax.get_xlabel() == "Weeks after the week ended"
    assert ax.get_legend() is None  # every cell has a value
    colorbar = ax.figure.axes[1]
    assert colorbar.get_ylabel() == "% of final value"
    assert colorbar.get_ylim() == (50, 150)


def test_weeks_from_oldest_and_extra_delays_left_out():
    values = {("Italy", week): {0: 50, 1: 100, 2: 70} for week in ["2026-W01", "2025-W52"]}
    ax = pv.plot_triangle(make_triangle(values), horizon=1)
    assert tick_labels(ax.yaxis) == ["2025-W52", "2026-W01"]
    assert ax.yaxis_inverted()
    assert set(cell_labels(ax)) == {(0, 0), (0, 1), (1, 0), (1, 1)}


def test_unreported_and_skipped_differ():
    ax = pv.plot_triangle(make_triangle(TWO_WEEKS), horizon=3)
    assert hatched(ax) == [(0, 0)]
    assert set(cell_labels(ax)) == {(0, 1), (0, 3), (1, 0), (1, 1), (1, 3)}
    np.testing.assert_array_equal(cell_colors(ax)[:, 2, 3], 0)
    assert legend_texts(ax.get_legend()) == ["not reported", MISSING]


def test_provisional_weeks():
    values = {
        ("Italy", "2025-W40"): {0: 50, 1: 80, 2: 100},
        ("Italy", "2025-W41"): {0: 30, 1: 60},
    }
    ax = pv.plot_triangle(make_triangle(values), horizon=2)
    assert tick_labels(ax.yaxis) == ["2025-W40", "2025-W41*"]
    assert cell_labels(ax)[1, 0] == "50" and cell_labels(ax)[1, 1] == "100"
    assert ax.get_xlabel().endswith(
        "* provisional: the table has no release 2 or more weeks\n"
        "after the week ended, so shown as % of the latest value"
    )


def test_only_immature_weeks_still_draws():
    ax = pv.plot_triangle(make_triangle(TWO_WEEKS))
    assert tick_labels(ax.yaxis) == ["2025-W40*", "2025-W41*"]


def test_zero_final_value_is_neutral():
    ax = pv.plot_triangle(make_triangle({("Italy", "2025-W40"): {0: 5, 1: 0}}), horizon=1)
    assert cell_labels(ax) == {(0, 0): "n/a", (0, 1): "n/a"}
    assert {to_hex(color) for color in cell_colors(ax)[0]} == {plotting.CONTEXT_COLOR}
    assert legend_texts(ax.get_legend()) == ["n/a: final value is 0 or missing"]


def test_up_and_down_have_different_hues():
    ax = pv.plot_triangle(
        make_triangle({("Italy", "2025-W40"): {0: 80, 1: 120, 2: 100}}), horizon=2
    )
    below, above, final = cell_colors(ax)[0, :, :3]
    assert below.argmax() == 2 and above.argmax() == 0
    assert final.min() > 0.98


def luminance(color):
    """WCAG relative luminance."""
    rgb = np.array(to_rgb(color))
    linear = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    return linear @ [0.2126, 0.7152, 0.0722]


def test_labels_are_readable_on_every_colour():
    values = {delay: 10 * (delay + 1) for delay in range(20)} | {20: 100}
    triangle = make_triangle({("Italy", "2025-W40"): values, ("Italy", "2025-W41"): {0: 0}})
    ax = pv.plot_triangle(triangle, horizon=20)
    assert len(ax.texts) == 22
    for text in ax.texts:
        delay, row = map(round, text.get_position())
        cell, label = luminance(cell_colors(ax)[row, delay, :3]), luminance(text.get_color())
        assert (max(cell, label) + 0.05) / (min(cell, label) + 0.05) >= 4.5


def test_labels_beyond_the_colour_scale_show_the_real_number():
    ax = pv.plot_triangle(
        make_triangle({("Italy", "2025-W40"): {0: 10, 1: 320, 2: 100}}), horizon=2
    )
    assert cell_labels(ax) == {(0, 0): "10", (0, 1): "320", (0, 2): "100"}


def test_missing_cells_are_not_the_white_of_100_percent():
    ax = pv.plot_triangle(make_triangle(TWO_WEEKS), horizon=3)
    final = luminance(cell_colors(ax)[0, 3, :3])
    assert final > 0.98 and luminance(ax.get_facecolor()[:3]) < final - 0.15


def test_weeks_never_reported_have_a_row():
    values = {("Italy", week): {0: 50, 1: 100} for week in ["2025-W51", "2026-W02"]}
    ax = pv.plot_triangle(make_triangle(values), horizon=1)
    assert tick_labels(ax.yaxis) == ["2025-W51", "2025-W52", "2026-W01", "2026-W02"]
    assert set(cell_labels(ax)) == {(0, 0), (0, 1), (3, 0), (3, 1)}
    np.testing.assert_array_equal(cell_colors(ax)[1:3, :, 3], 0)
    assert legend_texts(ax.get_legend()) == [MISSING]


def test_legend_entry_of_unreported_cells_is_hatched():
    ax = pv.plot_triangle(make_triangle(TWO_WEEKS), horizon=3)
    unreported, missing = ax.get_legend().get_patches()
    assert unreported.get_hatch() == "///" and missing.get_hatch() is None
    assert to_hex(missing.get_facecolor()) == to_hex(ax.get_facecolor())


def test_provisional_week_without_a_row_at_delay_0():
    values = {("Italy", "2025-W40"): {0: 50, 2: 100}, ("Italy", "2025-W41"): {1: 60}}
    ax = pv.plot_triangle(make_triangle(values), horizon=2)
    assert tick_labels(ax.yaxis) == ["2025-W40", "2025-W41*"]


def test_colorbar_label_mentions_provisional_weeks():
    ax = pv.plot_triangle(many_weeks(10), horizon=2)
    assert ax.figure.axes[1].get_ylabel() == "% of final value (*: latest)"


@pytest.mark.parametrize("unreported", [None, 5])
def test_legend_fits_above_the_heatmap(unreported):
    """With "n/a" cells the entries are too long for one row."""
    values = TWO_WEEKS | {("Italy", "2025-W40"): {0: unreported, 3: 0}}
    ax = pv.plot_triangle(make_triangle(values), horizon=3)
    ax.figure.canvas.draw()
    legend, heatmap = ax.get_legend().get_window_extent(), ax.get_window_extent()
    assert legend.x1 <= heatmap.x1 and legend.y0 >= heatmap.y1
    assert ax._left_title.get_window_extent().y0 >= legend.y1


def test_float_delays():
    """As after a merge with missing rows, which turns whole numbers into floats."""
    triangle = make_triangle(TWO_WEEKS).astype({"delay": float})
    ax = pv.plot_triangle(triangle, horizon=3)
    assert cell_labels(ax)[0, 1] == "80"


@pytest.mark.parametrize("layout", ["tight", "constrained", None])
def test_colorbar_beside_the_heatmap_on_given_axes(layout):
    fig, axes = plt.subplots(1, 2, figsize=(12, 4), layout=layout)
    pv.plot_triangle(make_triangle(TWO_WEEKS), horizon=3, ax=axes[0])
    if layout is None:
        fig.tight_layout()  # the older way to ask for it
    fig.canvas.draw()
    heatmap, other, colorbar = (ax.get_window_extent() for ax in fig.axes)
    assert heatmap.x1 < colorbar.x0 and colorbar.x1 < other.x0


def test_colorbar_without_layout_engine():
    fig, ax = plt.subplots()
    pv.plot_triangle(make_triangle(TWO_WEEKS), horizon=3, ax=ax)
    fig.canvas.draw()
    assert ax.get_window_extent().x1 < fig.axes[1].get_window_extent().x0


def test_legend_leaves_room_for_the_heatmap_on_given_axes():
    """Constrained layout narrows the axes if the legend above them is wider."""
    fig, axes = plt.subplots(1, 2, figsize=(9, 4.5), layout="constrained")
    values = TWO_WEEKS | {("Italy", "2025-W42"): {0: 0, 3: 0}}  # every kind of cell
    pv.plot_triangle(make_triangle(TWO_WEEKS), horizon=3, ax=axes[0])
    pv.plot_triangle(make_triangle(values), horizon=3, ax=axes[1])
    fig.canvas.draw()
    assert min(ax.get_window_extent().width for ax in axes) / fig.dpi > 2.5


def test_facet_height_grows_with_weeks():
    heights = [
        pv.plot_triangle(many_weeks(n), facet="country", horizon=1).get_size_inches()[1]
        for n in (10, 52)
    ]
    assert heights[1] > heights[0] + 2


def test_facet_panels_share_weeks():
    values = {
        ("Italy", "2025-W40"): {0: 50, 1: 100},
        ("Italy", "2025-W41"): {0: 50},
        ("Spain", "2025-W41"): {0: 50, 1: 100},
    }
    fig = pv.plot_triangle(make_triangle(values), facet="country", horizon=1)
    italy, spain = panels(fig)
    assert [ax.get_title(loc="left") for ax in (italy, spain)] == ["Italy", "Spain"]
    assert italy.get_ylim() == spain.get_ylim()
    # Weeks are provisional per panel
    assert tick_labels(italy.yaxis) == ["2025-W40", "2025-W41*"]
    assert tick_labels(spain.yaxis) == ["2025-W40", "2025-W41"]
    np.testing.assert_array_equal(cell_colors(spain)[0, :, 3], 0)
    assert hatched(spain) == []
    assert legend_texts(fig.legends[0]) == [MISSING]
    assert fig._suptitle.get_text() == "SARI"


def many_weeks(n, countries=("Italy",)):
    weeks = [f"2025-W{w:02d}" for w in range(1, n + 1)]
    return make_triangle({(c, week): {0: 50, 1: 100} for c in countries for week in weeks})


def test_labels_dropped_when_dense():
    assert len(pv.plot_triangle(many_weeks(30), horizon=1).texts) == 60
    assert not pv.plot_triangle(many_weeks(31), horizon=1).texts
    assert not panels(pv.plot_triangle(many_weeks(2), facet="country", horizon=1))[0].texts


def test_week_labels_thinned_but_provisional_weeks_all_marked():
    fig = pv.plot_triangle(many_weeks(40), facet="country", horizon=2)
    labels = tick_labels(panels(fig)[0].yaxis)
    assert len(labels) == 40
    assert labels[0] == "2025-W01*" and labels[1] == "*"
    assert all(label.endswith("*") for label in labels)


def test_triangle_errors_and_ax():
    check_common_errors(pv.plot_triangle)


def test_triangle_text_fits_in_a_narrow_figure():
    triangle = make_triangle(
        TWO_WEEKS | {("Italy", "2025-W42"): {0: 0}},
        indicator="positivity",
        pathogen="Influenza",
        setting="primary care",
    )
    fig = pv.plot_triangle(triangle, facet="country", horizon=3)
    fig.canvas.draw()
    title, label = fig._suptitle.get_window_extent(), fig._supxlabel.get_window_extent()
    legend = fig.legends[0].get_window_extent()
    entries = [text.get_window_extent() for text in fig.legends[0].get_texts()]
    assert len(entries) == 3
    assert not any(title.overlaps(entry) or label.overlaps(entry) for entry in entries)
    for box in (title, label, legend):
        assert box.x0 >= 0 and box.x1 <= fig.bbox.x1


@pytest.mark.parametrize("plot", [pv.plot_triangle, pv.plot_delays])
def test_summary_instead_of_triangle(plot):
    summary = pv.summarize_delays(make_triangle(TWO_WEEKS), horizon=3)
    with pytest.raises(InvalidParameterError, match="needs a result of get_triangle"):
        plot(summary)
