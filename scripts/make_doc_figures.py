"""Regenerate the figures in docs/_static/plotting from the current data.

Usage:
    python scripts/make_doc_figures.py
"""

from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.axes import Axes  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.patches import Patch, Rectangle  # noqa: E402

import pyerviss as pv  # noqa: E402

OUT = Path(__file__).parent.parent / "docs" / "_static" / "plotting"
DPI = 100


def save(ax: Axes, name: str) -> None:
    ax.get_figure(root=True).savefig(OUT / name, dpi=DPI)  # type: ignore[union-attr]


def plot_skipped_releases(austria: pd.DataFrame) -> Figure:
    """The same weeks by release date and by delay: two skipped releases become a diagonal."""
    releases = pd.date_range("2025-12-05", "2026-01-16", freq="7D")
    skipped = [day for day in releases if day not in set(austria["vintage"])]
    marked = pd.Timestamp("2026-01-09")
    weeks = [f"2025-W{week}" for week in range(48, 53)] + ["2026-W01"]
    no_release, marker, text = "#d3d1cb", "#eb6834", "#52514e"

    fig, axes = plt.subplots(1, 2, figsize=(10, 3.7), layout="constrained")
    for row, week in enumerate(weeks):
        data = austria[austria["year_week"] == week].set_index("vintage")
        final = data.loc[data["delay"] >= 8, "value"].iloc[0]
        ended = data["date"].iloc[0]
        for column, release in enumerate(releases):
            delay = (release - ended).days // 7
            if delay < 0:
                continue
            value = data["value"].get(release)
            for ax, x in zip(axes, (column, delay), strict=True):
                style: dict[str, Any] = {"facecolor": "white", "edgecolor": "#e8e7e3"}
                if release in skipped:
                    style["facecolor"] = no_release
                elif pd.isna(value):
                    style.update(hatch="////", edgecolor="#a9a8a2")
                else:
                    ax.text(x, row, f"{100 * value / final:.0f}", ha="center", va="center")
                ax.add_patch(Rectangle((x - 0.5, row - 0.5), 1, 1, linewidth=1, **style))
                if release == marked:
                    box = Rectangle((x - 0.46, row - 0.46), 0.92, 0.92, zorder=3)
                    box.set(fill=False, edgecolor=marker, linewidth=2)
                    ax.add_patch(box)

    dates = [f"{day.day} {day:%b}" for day in releases]
    axes[0].set_xticks(range(len(releases)), dates)
    axes[0].set_xlabel("Date of the release", color=text)
    axes[0].set_title("By date: straight down", loc="left")
    axes[1].set_xticks(range(len(releases)))
    axes[1].set_xlabel("Weeks after the week ended", color=text)
    axes[1].set_title("By delay, as in plot_triangle: diagonal", loc="left")
    for ax in axes:
        ax.set_yticks(range(len(weeks)), weeks)
        ax.set(xlim=(-0.5, len(releases) - 0.5), ylim=(len(weeks) - 0.5, -0.5))
        ax.tick_params(length=0, colors=text)
        ax.spines[:].set_visible(False)
    legend = [
        Patch(facecolor=no_release, label="no release (26 Dec, 2 Jan)"),
        Patch(facecolor="white", edgecolor="#a9a8a2", hatch="////", label="not reported"),
        Patch(fill=False, edgecolor=marker, linewidth=2, label="release of 9 January"),
    ]
    fig.legend(handles=legend, loc="outside lower center", ncols=3, frameon=False)
    return fig


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    save(pv.plot_seasons(pv.get_ili(countries="Italy", age_groups="total")), "seasons.png")

    ili = pv.get_ili(countries=["Belgium", "France", "Spain", "Malta"], age_groups="total")
    pv.plot_seasons(ili, facet="country").savefig(OUT / "facet_country.png", dpi=DPI)

    pv.plot_seasons(pv.get_ili(countries="Belgium"), facet="age", highlight="2025/26").savefig(
        OUT / "facet_age.png", dpi=DPI
    )

    positivity = pv.get_positivity(pathogen="influenza", setting="primary care", countries="IT")
    ax = pv.plot_seasons(pv.add_positivity_ci(positivity), highlight=["2023/24", "2024/25"])
    save(ax, "positivity_ci.png")

    sari = pv.get_triangle(
        "sari",
        countries=["Austria", "Germany", "Latvia", "Spain"],
        season="2025/26",
        age_groups="total",
    )
    pv.plot_delays(sari, facet="country").savefig(OUT / "delays.png", dpi=DPI)
    whole_season = sari[sari["country"] == "Austria"]
    plot_skipped_releases(whole_season).savefig(OUT / "skipped_releases.png", dpi=DPI)
    # As it stood in March: 24 weeks, few enough for numbers in the cells, and recent weeks
    # still incomplete
    austria = sari[(sari["country"] == "Austria") & (sari["vintage"] <= "2026-03-20")]
    save(pv.plot_triangle(austria), "triangle.png")
    print(f"Figures written to {OUT}")


if __name__ == "__main__":
    main()
