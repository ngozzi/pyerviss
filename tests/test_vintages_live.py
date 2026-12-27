"""Checks of the published vintage store against the mirror. Run with: pytest -m live"""

import pandas as pd
import pytest

import pyerviss as pv

pytestmark = pytest.mark.live


def median_ratios(release: pd.DataFrame, current: pd.DataFrame) -> pd.Series:
    """Median release/mirror ratio per country and indicator, on shared non-zero weeks."""
    key = ["indicator", "country", "year_week", "age"]
    joined = release[release["vintage"].notna()].merge(current, on=key)
    joined = joined[(joined["value_x"] > 0) & (joined["value_y"] > 0)]
    ratios = joined["value_x"] / joined["value_y"]
    return ratios.groupby([joined["indicator"], joined["country"]]).median()


@pytest.mark.parametrize(
    ("indicator", "as_of"),
    [
        ("ili", None),
        ("ari", None),
        ("sari", None),
        # Greece and Latvia SARI were still published per 100,000 then
        ("sari", "2025-10-17"),
    ],
)
def test_release_units_match_mirror(indicator, as_of):
    as_of = as_of or pv.list_vintages(indicator)[-1]
    ratios = median_ratios(pv.get_data(indicator, as_of=as_of), pv.get_data(indicator))
    assert not ratios.empty
    off = ratios[(ratios < 1 / 3) | (ratios > 3)]
    assert off.empty, f"Units differ from the mirror as of {as_of}:\n{off}"


def test_triangle_matches_as_of():
    query = {"countries": "Austria", "start": "2025-W48", "end": "2025-W50"}
    key = ["year_week", "age"]
    tri = pv.get_triangle("sari", **query)
    assert tri["vintage"].nunique() > 5
    for vintage, rows in tri.groupby("vintage"):
        published = pv.get_sari(**query, as_of=vintage)
        # The table leaves out weeks further back than its largest delay
        published = published[published["year_week"].isin(rows["year_week"])]
        pd.testing.assert_series_equal(
            rows.dropna(subset=["value"]).set_index(key)["value"].sort_index(),
            published.set_index(key)["value"].sort_index(),
        )
