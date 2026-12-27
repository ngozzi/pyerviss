"""Tests for the plots of reporting delays: checks what is drawn, not rendered images."""

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402
from matplotlib.colors import to_hex  # noqa: E402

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
    assert fig.get_suptitle() == "SARI"
    assert len(fig.legends) == 1


def test_facet_names_series_without_a_mature_week():
    """Its panel stays, saying why it is empty, instead of a country silently missing."""
    triangle = make_triangle(THREE_COUNTRIES | {("Malta", "2025-W40"): {0: 5}})
    fig = pv.plot_delays(triangle, facet="country", horizon=1)
    malta = fig.axes[3]
    assert malta.get_title(loc="left") == "Malta"
    assert [t.get_text() for t in malta.texts] == ["no release 1 or more weeks\nafter a week ended"]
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
