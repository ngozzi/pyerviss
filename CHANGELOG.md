# Changelog

All notable changes to pyerviss are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.4.0] - 2026-12-27

### Added

- Reporting delays: how each week's values fill in and change after ECDC first publishes
  them. See the Reporting delays page.
  - `get_triangle`: each week's value in every release up to `max_delay` weeks after it
    ended, for rates and positivity.
  - `summarize_delays`: for each country and delay, the share of weeks with a value, and how
    close values are to their final value (by default, the one 8 weeks after the week ended).
  - `plot_triangle`: a heatmap of weeks by delay.
  - `plot_delays`: completeness by delay.
  - A tutorial notebook, `notebooks/reporting_delays.ipynb`, that opens in Google Colab.

### Changed

- The `plot` extra needs matplotlib 3.7 or later (before: 3.6). `plot_seasons` with `facet`
  already needed it.
- `as_of` and `list_vintages` read ECDC's past releases from pyerviss's own record of them
  (`data/vintages/`) instead of downloading ECDC's snapshots:
  - downloads are much smaller: about 2 MB for all ILI and ARI releases since 2023, instead
    of about 2.5 MB for each release;
  - `GITHUB_TOKEN` is no longer used;
  - a new release appears after the next daily sync rather than immediately;
  - errors in ECDC's files are repaired once, when a release is added, so queries no longer
    warn about repeated rows. Repairs are listed in `data/vintages/releases.csv`.

  Snapshots downloaded by earlier versions stay in the cache but are no longer used;
  `clear_cache()` frees the space.

### Fixed

- `get_detections` with `as_of` from 2023-12-01 to 2024-01-11 counted primary care influenza
  A and B twice, because ECDC's files then had a total for each type next to its subtypes.
- `get_detections` with `as_of` added types and subtypes that ECDC published only later to
  weeks the release already covered. For example, RSV in Luxembourg for 2022-W47 as of
  2025-02-28 gave 56 detections instead of ECDC's 28. Most releases were affected. Now:
  - a week that a release covers without detections by type has no rows, including weeks
    where the release only has the pathogen's total (usually 0). Before, types that start
    later in a release were filled from current data. Primary care RSV as of a date before
    2024-11-08 had no such rows and still has none, because ECDC did not publish it by type
    yet; `get_positivity` has the totals;
  - weeks before a release's first week for a country and pathogen are filled from current
    data for all types; before, some types could be missing.

  `get_positivity` and rates are unchanged.
- While ECDC's files repeat rows with an old and a revised value, the daily data sync
  put the old value back on every second run, so current data had superseded values on
  some days since 2026-12-19. The sync now compares with the release stored in
  `data/vintages/`, and gives the same result however often it runs.
- `plot_seasons` with `facet` and `sharey=True` fitted the y axis to the first panel, so
  higher values in other panels were cut off. It now fits all panels.
- `plot_seasons` gives a clear error for a table with several rows for the same week.

## [0.3.1] - 2026-12-20

### Fixed

- ECDC's files of 2026-12-18 repeat every row: the previous release's rows next to the
  new ones, so revised weeks appear with both their old and their revised value. Such
  repeats broke `as_of` queries for that date and the daily data sync. Both now keep
  one row per key, taking the value that differs from the previous release (the
  revision), warn, and raise `DuplicateRowsError` for repeats they can't resolve that
  way (`pyerviss.duplicates`).

## [0.3.0] - 2026-10-14

### Added

- `get_detections`: influenza and RSV detections by type (A, B; RSV-A, RSV-B) or
  subtype (A(H1)pdm09, A(H3), B/Victoria, B/Yamagata), with each category's share of
  the week's detections. Supports the usual filters and `as_of`. See the Positivity
  page.
- `as_of` argument for `get_ili`, `get_ari`, `get_sari`, `get_data`, `get_positivity`,
  `coverage` and `latest_week`: data as ECDC published it on a past date, from ECDC's
  weekly snapshots (from 2023-11-24; SARI from 2024-11-08), for backtesting forecasts
  without later revisions. Results get a `vintage` column. `list_vintages` lists the
  available dates. See the Past vintages page.
- `start_week` argument for `add_season_week` and `utils.season_of`, for seasons that
  don't start at W40.
- Longer history, recovered from earlier versions of ECDC's files in its git history:
  SARI rates and hospital positivity from 2020-W40 (previously 2022-W25), primary care
  positivity from 2014-W25 (previously 2022-W25), and ILI and ARI by age group from
  2014-W40 for most countries (previously `"total"` only before 2022-W25). See the Data
  sources page.

### Changed

- `plot_seasons` follows ERVISS's dashboard:
  - seasons run from W25 to W24, so the summer trough comes first and the autumn rise
    is fully visible; ticks are ISO weeks (25, 37, 49, 9, 21). `start_week=40` restores
    the previous W40 to W39 layout.
  - only the 3 most recent other seasons are drawn for context, in shades of grey
    (darker = more recent) and named in the legend. `past_seasons` changes the number;
    `past_seasons=None` draws every season in grey, as before.

## [0.2.0] - 2026-10-05

### Added

- `plot_seasons`: season overlay chart (one line per season, aligned W40 to W39), with
  the latest or chosen seasons highlighted, past seasons in grey, gaps for missing weeks,
  y-axis from `unit`, `facet="country"` or `facet="age"` for small multiples, and
  confidence bands for positivity. Requires matplotlib: `pip install "pyerviss[plot]"`.
- `add_season_week`: adds `season` and `season_week` columns, for plotting with any
  library.
- `add_positivity_ci`: adds a Wilson confidence interval (`ci_low`, `ci_high`) for
  positivity, computed from `tests` and `detections`.
- Documentation: Plotting page, and a quickstart notebook
  (`notebooks/quickstart.ipynb`) that opens in Google Colab.
- `py.typed` marker: type checkers (mypy, pyright) now use pyerviss's type hints;
  previously every pyerviss call was typed as `Any`.

## [0.1.1] - 2026-10-02

### Added

- `get_positivity`: weekly influenza, RSV and SARS-CoV-2 test positivity in primary care
  (sentinel GPs) and hospitals (SARI), from 2022-W25, with the `tests` and `detections`
  counts it is computed from. Results add `setting` and `pathogen` columns.
- The EU/EEA aggregate published by ECDC, queryable as `"EU/EEA"` or `"EU"` (positivity).
- `coverage`, `list_countries`, `list_seasons` and `latest_week` accept `"positivity"`.
- Data: primary care and SARI virology files (tests, detections, positivity by pathogen,
  type and subtype) mirrored and synced daily from ECDC.
- `indicator` column (`"ili"`, `"ari"`, `"sari"` or `"positivity"`) as the first column of
  every query result, so results from different indicators stay distinguishable when
  combined with `pd.concat`.
- Documentation site at https://pyerviss.readthedocs.io: quickstart, querying, positivity,
  units, data sources, caching, and an API reference generated from docstrings.
- Full parameter, return and exception documentation on `get_ili`, `get_ari` and
  `get_sari` (previously they only pointed to `get_data`), visible in `help()` and the
  API reference.
- `Documentation` and `Changelog` links in the package metadata, and PyPI and docs badges
  in the README.

### Changed

- **The `denominator` column is replaced by `unit`**, which states the full unit, e.g.
  `"per 100,000 population"`, `"per 100,000 consultations"`,
  `"per 100,000 hospital admissions"`, or `"%"` for positivity. `coverage()` likewise
  returns `unit`. Code using `denominator` needs updating; values map one-to-one.
- Query results have a new first column, `indicator`. Code that selects columns by
  position needs updating; code that selects them by name is unaffected.
- `pyerviss.__version__` is read from the installed package metadata, so the version is
  defined only in `pyproject.toml`.

## [0.1.0] - 2026-10-01

First release.

### Added

- `get_ili`, `get_ari`, `get_sari` and `get_data`: weekly rates as pandas DataFrames,
  filtered by country (name or ISO2 code), week or date range, season and age group.
- `coverage`, `list_countries`, `list_seasons` and `latest_week` to explore what is
  available.
- Local cache with hourly update checks and offline use; `update_data` and
  `clear_cache`.
- Data: ILI and ARI from 2014-W40, SARI from 2022-W25, synced daily from ECDC, with
  every value per 100,000 of its denominator.

[Unreleased]: https://github.com/ngozzi/pyerviss/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/ngozzi/pyerviss/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/ngozzi/pyerviss/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/ngozzi/pyerviss/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/ngozzi/pyerviss/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/ngozzi/pyerviss/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/ngozzi/pyerviss/releases/tag/v0.1.0
