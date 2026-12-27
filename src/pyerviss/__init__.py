"""Unofficial Python API for ERVISS (European Respiratory Virus Surveillance Summary) data.

Not affiliated with or endorsed by ECDC.
"""

from importlib.metadata import PackageNotFoundError, version

from .api import (
    clear_cache,
    coverage,
    get_ari,
    get_data,
    get_detections,
    get_ili,
    get_positivity,
    get_sari,
    latest_week,
    list_countries,
    list_seasons,
    list_vintages,
    update_data,
)
from .delays import get_triangle, summarize_delays
from .plotting import plot_delays, plot_seasons, plot_triangle
from .transforms import add_positivity_ci, add_season_week

# The version is defined once, in pyproject.toml, and read from the installed package
try:
    __version__ = version("pyerviss")
except PackageNotFoundError:  # running from a source tree without installing
    __version__ = "0+unknown"

__all__ = [
    "__version__",
    "add_positivity_ci",
    "add_season_week",
    "clear_cache",
    "coverage",
    "get_ari",
    "get_data",
    "get_detections",
    "get_ili",
    "get_positivity",
    "get_sari",
    "get_triangle",
    "latest_week",
    "list_countries",
    "list_seasons",
    "list_vintages",
    "plot_delays",
    "plot_seasons",
    "plot_triangle",
    "summarize_delays",
    "update_data",
]
