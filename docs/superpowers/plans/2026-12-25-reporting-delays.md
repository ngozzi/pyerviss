# Reporting Delays Implementation Plan

> **On hold.** The vintage store (`docs/superpowers/specs/2026-12-25-vintage-store-design.md`) comes first. Task 1's loading steps, the download sizes and the notes on access to ECDC's repository must be updated once it is in place.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `get_triangle`, `summarize_delays`, `plot_triangle` and `plot_delays` to pyerviss, showing how each week's numbers fill in and change after ECDC first publishes them.

**Architecture:** `get_triangle` stacks ECDC's dated snapshots into one long DataFrame with a `delay` column. `summarize_delays` and both plots take that DataFrame and share one private helper that computes final values and completeness. Snapshot reading, unit conversion and repeated-row handling reuse `vintages.py`; output columns reuse `api.py`.

**Tech Stack:** Python 3.10+, pandas, matplotlib (optional), pytest, ruff, mypy, Sphinx.

**Spec:** `docs/superpowers/specs/2026-12-25-reporting-delays-design.md`

## Global Constraints

- Python 3.10+; no new required dependencies; matplotlib only through `_import_pyplot()`.
- `delay = (vintage - date).days // 7`, where `date` is the Sunday ending the week.
- Defaults: `max_delay=12`, `horizon=8`, `column="value"`.
- Snapshot rows only; never rows `as_of` takes from the mirror.
- Snapshots go through `_read_snapshot` and `normalize_snapshot`.
- Statistics are never pooled across countries.
- Before each commit: `ruff check . && ruff format --check . && mypy src && pytest` all pass. `test_docs.py` fails if a public function is missing from `docs/api.md`, so each task adds its own entry there.
- Google-style docstrings, as in `api.py`. No model names in code or commits.

## Review Focus

1. **Final value of 0** (summer SARI, detections): completeness is empty, not infinite, and the week still counts in `reported`. Task 2; drawn as a neutral cell in Task 4.
2. **Current season, no mature week yet**: `summarize_delays` warns and returns an empty table; `plot_triangle` still draws, marked provisional. Tasks 2 and 4.
3. **Table filtered or reordered by the user first**: same statistics for the rows kept. Task 2.
4. **ECDC's doubled 2026-12-18 snapshot**: one row per week and release, with the revised value. Task 1.
5. **`start` with no `end`, and weeks across New Year**: no date overflow from the open end; delays keep counting across the year boundary. Task 1.

## File Structure

| File | Change |
|---|---|
| `src/pyerviss/vintages.py` | Extract `load_snapshot` from `load_as_of` |
| `src/pyerviss/api.py` | Extract `_pathogen_positivity` from `_load_positivity` |
| `src/pyerviss/types.py` | Receives `SERIES_COLUMNS` from `plotting.py` |
| `src/pyerviss/delays.py` | New: `get_triangle`, `summarize_delays`, `_with_completeness` |
| `src/pyerviss/plotting.py` | `plot_delays`, `plot_triangle`; shared grid helper |
| `src/pyerviss/__init__.py` | Export the four functions |
| `tests/test_delays.py`, `tests/test_plotting_delays.py` | New |
| `tests/test_vintages_live.py` | One live triangle test |
| `docs/delays.md` and others | Task 5 |

---

### Task 1: `get_triangle`

**Files:**
- Create: `src/pyerviss/delays.py`, `tests/test_delays.py`
- Modify: `src/pyerviss/vintages.py`, `api.py`, `types.py`, `plotting.py`, `__init__.py`, `docs/api.md`, `tests/test_vintages_live.py`

**Interfaces:**
- Consumes: `vintages.snapshot_index()`, `vintages._read_snapshot(snapshots)`, `units.normalize_snapshot(df, vintage)`, and from `api`: `_week_ranges`, `_filter_weeks`, `_resolve_age_groups`, `_resolve_pathogens`, `_resolve_settings`, `_resolve_countries`, `_load`, `_load_positivity`, `_to_output`, `_positivity_output`.
- Produces:
  - `vintages.load_snapshot(snapshots: list[tuple[date, str]]) -> pd.DataFrame`: the last snapshot in the list, units normalized, with `vintage`.
  - `api._pathogen_positivity(df: pd.DataFrame, setting: str) -> pd.DataFrame`: the loop body of `_load_positivity`, for one raw file.
  - `types.SERIES_COLUMNS = ["indicator", "setting", "pathogen", "country", "age"]`.
  - `delays.get_triangle(indicator, countries=None, start=None, end=None, season=None, age_groups=None, pathogen=None, setting=None, max_delay=12) -> pd.DataFrame`.

- [ ] **Step 1: Refactor without behavior change.** Extract `load_snapshot` (used by `load_as_of`) and `_pathogen_positivity` (used by `_load_positivity`); move `SERIES_COLUMNS` to `types.py` and import it in `plotting.py`.

Run: `pytest tests/test_vintages.py tests/test_api.py tests/test_plotting.py tests/test_detections.py --no-cov -q`
Expected: all pass.

- [ ] **Step 2: Write the failing tests** in `tests/test_delays.py`. Import `rates`, `virology` and `frame` from `tests.test_vintages`. Add an autouse fixture like its `fake_ecdc`, patching the same names, over these files:

```python
ILI = "ILIconsultationrate"
# Fridays. 2024-10-25 is skipped. W40 ends 2024-10-06, W41 ends 2024-10-13.
SNAPSHOTS = {
    "2024-10-11_ILIARIRates.csv": rates(("Italy", "2024-W40", ILI, "total", 80)),
    "2024-10-18_ILIARIRates.csv": rates(
        ("Italy", "2024-W40", ILI, "total", 90),
        ("Italy", "2024-W41", ILI, "total", 110),
        ("Spain", "2024-W40", ILI, "total", 50),
    ),
    "2024-11-01_ILIARIRates.csv": rates(
        ("Italy", "2024-W40", ILI, "total", 100),
        ("Italy", "2024-W41", ILI, "total", 100),
        ("Spain", "2024-W40", ILI, "total", 50),
    ),
}
```

The mirror holds W40 and W41 for Italy, Spain and France with value 999, so any leak shows; its other files are header-only. The fixture yields the folder so tests can add snapshots.

```python
def cells(tri, country):
    rows = tri[tri["country"] == country]
    return [(w, d, None if pd.isna(v) else v)
            for w, d, v in rows[["year_week", "delay", "value"]].itertuples(index=False)]

def triangle(**kwargs):
    return pv.get_triangle("ili", **{"start": "2024-W40", "end": "2024-W41", **kwargs})

def test_values_by_delay_with_skipped_release():
    tri = triangle()
    assert list(tri.columns) == [*api.COLUMNS, "vintage", "delay"]
    assert cells(tri, "Italy") == [
        ("2024-W40", 0, 80), ("2024-W40", 1, 90), ("2024-W40", 3, 100),
        ("2024-W41", 0, 110), ("2024-W41", 2, 100),
    ]

def test_unreported_is_an_empty_value_and_never_reported_has_no_rows():
    tri = triangle()
    assert cells(tri, "Spain") == [("2024-W40", 0, None), ("2024-W40", 1, 50), ("2024-W40", 3, 50)]
    assert tri[["country_code", "date", "unit", "vintage"]].notna().all().all()

def test_max_delay_limits_rows_and_downloads():
    # with fetch_snapshot patched to record names
    # triangle(end="2024-W40", max_delay=1): delays {0, 1}; 2024-11-01 is not fetched
```

Further tests, one each:

| Test | Setup | Assert |
|---|---|---|
| `test_later_release_in_a_delay_counts` | add 2024-10-15, Italy W40 = 85 | W40 delay 1 is 90 from 2024-10-18; delay 0 is 80 once |
| `test_two_releases_same_delay` | add 2024-10-12, Italy W40 = 82 | W40 delay 0 is 82, vintage 2024-10-12, one row |
| `test_withdrawn_value_is_unreported` | 2024-11-01 without Italy W41 | W41 delay 2 is empty |
| `test_unit_switch_is_not_a_revision` | SARI files 2025-10-17 (Greece 2025-W41 = 3800) and 2025-10-24 (3.8) | both rows 3800 |
| `test_doubled_snapshot` | 2024-11-08 repeats 2024-11-01's rows plus Italy W41 = 105 | warns "repeated rows"; W41 delay 3 is 105, one row |
| `test_open_end` | `start="2024-W40"`, no `end` | same as `triangle()` |
| `test_delay_across_new_year` | files 2025-01-03 and 2025-01-10, Italy 2024-W52 | delays 0 and 1 |
| `test_positivity_settings_have_their_own_releases` | primary care files 2024-10-11 and 2024-10-18, hospital 2024-10-18 only, W40 | primary care delays [0, 1], hospital [1]; `tests` and `detections` present |

And error tests:

| Call | Raises |
|---|---|
| `get_triangle("ili")` | `InvalidParameterError`, match "season or start" |
| `pathogen` or `setting` with "ili"; `age_groups` with "positivity" | `InvalidParameterError` naming the argument |
| `max_delay=-1`, `max_delay=1.5` | `InvalidParameterError`, match "max_delay" |
| `season="2020/21"` | `DataNotFoundError`, match "2024-10-11" (first snapshot) |
| `countries="Norway"` | `DataNotFoundError`, before any snapshot is fetched |

`triangle(countries="France")` (in the mirror, never in a snapshot) returns an empty frame with all columns.

- [ ] **Step 3: Run them.** `pytest tests/test_delays.py --no-cov -q`. Expected: FAIL, no attribute `get_triangle`.

- [ ] **Step 4: Implement `get_triangle`:**
  1. Validate arguments; resolve countries against the current mirror data, so mistakes fail before downloading.
  2. Clamp each range's last week to the current week (`min(last, date_to_yearweek(date.today()))`). The open end `"9999-W52"` overflows `date` otherwise.
  3. Per data file, choose the snapshots with a delay of 0 to `max_delay` for at least one requested week. If none in any file, raise `DataNotFoundError`.
  4. Load each with `load_snapshot(index[file][: i + 1])`, filter at once, and convert with `_to_output` or `_positivity_output`.
  5. Per data file, build the grid: distinct (series, week) × chosen releases; compute `delay`; keep 0 to `max_delay`; keep the last vintage per (series, week, delay); left-join the values; drop weeks with no value at any delay. The grid is what tells unreported (row, empty value) from skipped (no row).
  6. Sort by setting, pathogen, country, age (`AGE_GROUPS` order), date, vintage. `delay` is `int64`.

  The docstring states the download size (about 2.5 MB per release, 125 MB for a season of ILI) and that never-reported weeks have no rows.

- [ ] **Step 5: Export it, add it to `docs/api.md`** under a new "Reporting delays" heading, and run `pytest tests/test_delays.py tests/test_docs.py --no-cov -q`. Expected: PASS.

- [ ] **Step 6: Add a live test** `test_triangle_matches_as_of` for one country and three weeks of SARI: for each `vintage`, reported values equal `get_sari(as_of=vintage)`. Run `pytest -m live -k triangle --no-cov`. Needs access to ECDC's GitHub repository; if refused, report it as not run.

- [ ] **Step 7: Run the full checks and commit** as "Add get_triangle: values by reporting delay".

### Task 2: `summarize_delays`

**Files:**
- Modify: `src/pyerviss/delays.py`, `__init__.py`, `docs/api.md`
- Test: `tests/test_delays.py`

**Interfaces:**
- Consumes: Task 1's table and `types.SERIES_COLUMNS`.
- Produces:
  - `delays.summarize_delays(triangle: pd.DataFrame, horizon: int = 8, column: str = "value") -> pd.DataFrame` with columns: the series columns present (`country_code` after `country`), `delay`, `n_weeks`, `reported`, `n_values`, `median`, `q10`, `q90`.
  - `delays._with_completeness(triangle, horizon, column) -> pd.DataFrame`: validates, then returns a copy plus `mature` (bool), `reference` and `completeness`. `reference` is the value in the first release at delay ≥ `horizon` for mature weeks, else the latest reported value. `completeness` is empty where `reference` is 0 or missing.

- [ ] **Step 1: Write the failing tests:**

```python
def test_summary_per_country_and_delay():
    out = pv.summarize_delays(triangle(), horizon=2).set_index(["country", "delay"])
    italy = out.loc["Italy"]
    assert italy["n_weeks"].tolist() == [2, 1, 1]
    assert italy["reported"].tolist() == [1, 1, 1]
    assert italy["median"].tolist() == pytest.approx([0.95, 0.9, 1.0])
    assert italy.loc[0, ["q10", "q90"]].tolist() == pytest.approx([0.83, 1.07])
    spain = out.loc["Spain"]
    assert spain["n_weeks"].tolist() == [1, 1, 0]
    assert spain["reported"].tolist()[:2] == [0, 1] and pd.isna(spain["reported"][2])
    assert spain["n_values"].tolist() == [0, 1, 0]
    assert pd.isna(spain["median"][0])
```

(W40 has no release at delay 2, so its final value is the one at delay 3.)

| Test | Assert |
|---|---|
| `test_immature_weeks_are_left_out` | `horizon=3`: Italy uses W40 only, `n_weeks` [1, 1, 0, 1], medians 0.8, 0.9, empty, 1.0 |
| `test_no_mature_week_warns_and_is_empty` | `horizon=8`: warns, match "max_delay"; empty, with all columns |
| `test_series_without_mature_week_is_named` | Italy W40+W41 and Spain W41 only, `horizon=3`: the warning names Spain, Italy is returned |
| `test_zero_final_value` | all Italy values 0: `reported` 1, `n_values` 0, `median` empty, no infinity |
| `test_filtered_and_shuffled_table` | `tri[tri.country == "Italy"].sample(frac=1, random_state=0)` gives Italy's rows of the full summary |
| `test_input_is_not_modified` | the triangle equals a copy taken before |
| `test_column_tests` | positivity triangle, `column="tests"`: completeness is computed on tests |
| `test_invalid_input` | missing `delay`, unknown `column`, `horizon=-1`: `InvalidParameterError` |

- [ ] **Step 2: Run them.** Expected: FAIL, no attribute `summarize_delays`.
- [ ] **Step 3: Implement both functions.** Take quantiles with pandas' default (linear) interpolation. Output every delay from 0 to `horizon`, including those with `n_weeks` 0.
- [ ] **Step 4: Export, add to `docs/api.md`, and run** `pytest tests/test_delays.py tests/test_docs.py --no-cov -q`. Expected: PASS.
- [ ] **Step 5: Run the full checks and commit** as "Add summarize_delays: reporting and revision by delay".
- [ ] **Step 6: Check the 8-week default on real data.** For ILI, ARI, SARI and primary care influenza `tests`, all seasons with snapshots, total age: build `get_triangle(..., max_delay=20)`, call `_with_completeness(tri, 16, column)`, and tabulate by delay the share of mature values with `abs(completeness - 1) > 0.01`. Downloads several hundred MB from ECDC's GitHub repository. Record the table in the spec's Validation section and commit it. **If more than 10% of any indicator's values still change after delay 8, stop and bring the numbers to the user.** If ECDC's repository can't be reached, say so and leave the check open; don't mark it done.

### Task 3: `plot_delays`

**Files:**
- Modify: `src/pyerviss/plotting.py`, `__init__.py`, `docs/api.md`
- Create: `tests/test_plotting_delays.py`

**Interfaces:**
- Consumes: `summarize_delays` (Task 2).
- Produces:
  - `plot_delays(triangle, facet=None, horizon=8, column="value", ax=None) -> Axes | Figure`, with overloads as for `plot_seasons`.
  - `_panel_grid(plt, n: int, *, sharex: bool, sharey: bool) -> tuple[Figure, np.ndarray]`, extracted from `plot_seasons` (figure and 2-D axes array, spare axes hidden).
  - `_validate(df, function="plot_seasons")` and `_require_single_series(df, exclude, function="plot_seasons")`, so errors name the right function.

- [ ] **Step 1: Load the `dataviz` skill** if available, before any chart code.
- [ ] **Step 2: Extract the helpers** and run `pytest tests/test_plotting.py --no-cov -q`. Expected: all pass.
- [ ] **Step 3: Write the failing tests.** Use a `make_triangle(values)` helper that builds a table directly from `{(country, week): {delay: value}}`; no snapshots needed.

| Test | Assert |
|---|---|
| `test_line_matches_summary` | the median line's y data equals `summarize_delays(...)["median"] * 100` |
| `test_reported_share_under_ticks` | tick labels are `"0\n50%"`, `"1\n100%"`, ... |
| `test_reference_line_and_band` | a horizontal line at 100; one filled band |
| `test_delay_without_data_is_a_gap` | y is NaN there; tick label `"2\n–"` |
| `test_facet_country` | returns a `Figure`, one visible panel per country, titled by country |
| `test_several_countries_without_facet` | `InvalidParameterError` mentioning `plot_delays` and `facet="country"` |
| `test_no_mature_week` | `InvalidParameterError`, match "horizon" |
| `test_ax` | draws on the given axes; with `facet`, raises |

- [ ] **Step 4: Run them.** Expected: FAIL. **Implement:** line and band in `HIGHLIGHT_COLORS[0]`, band alpha 0.18, y axis "% of final value", x label "Weeks after the week ended (below: % of weeks reported)". Panels share y, not x, because tick labels differ. Title from `_series_title`, plus ": tests" or ": detections" when `column` isn't "value".
- [ ] **Step 5: Run the tests** (PASS), then render one single and one faceted figure to the scratchpad and look at them for overlaps.
- [ ] **Step 6: Export, add to `docs/api.md`, run the full checks and commit** as "Add plot_delays: completeness by reporting delay".

### Task 4: `plot_triangle`

**Files:**
- Modify: `src/pyerviss/plotting.py`, `__init__.py`, `docs/api.md`
- Test: `tests/test_plotting_delays.py`

**Interfaces:**
- Consumes: `_with_completeness` (Task 2), `_panel_grid` and the updated validators (Task 3).
- Produces: `plot_triangle(triangle, facet=None, horizon=8, column="value", ax=None) -> Axes | Figure`, with the same overloads.

- [ ] **Step 1: Write the failing tests**, with `make_triangle`:

| Test | Assert |
|---|---|
| `test_cell_labels` | values 80, 90, 100 with final 100 give labels "80", "90", "100" |
| `test_unreported_and_skipped_differ` | an empty value gives one hatched patch; a missing row gives no patch and no label |
| `test_provisional_weeks` | a week without a release at the horizon is drawn against its latest value; its y label ends in "*", mature ones don't; a note explains "*" |
| `test_only_immature_weeks_still_draws` | no error, all labels end in "*" |
| `test_zero_final_value_is_neutral` | label "n/a", neutral colour, no warning from numpy |
| `test_up_and_down_have_different_hues` | 80% and 120% cells: one is blue-dominant, the other red-dominant; 100% is near white |
| `test_facet_panels_share_weeks` | panels have the same week rows; a week absent from one is blank there |
| `test_labels_dropped_when_dense` | over 30 weeks, or with `facet`: no cell labels |

- [ ] **Step 2: Run them.** Expected: FAIL. **Implement:** weeks top to bottom from oldest, delays 0 to `horizon` across. Diverging colormap `HIGHLIGHT_COLORS[0]` (below 100%) to white to `HIGHLIGHT_COLORS[1]` (above), clipped at 50% and 150%, with a colour bar "% of final value" extended at both ends. Choose black or white label text by cell luminance. Unreported cells use hatch `"///"` in `TEXT_COLOR`, with a legend entry.
- [ ] **Step 3: Run the tests** (PASS), then render single and faceted figures and check them by eye, including a 50-week season.
- [ ] **Step 4: Export, add to `docs/api.md`, run the full checks and commit** as "Add plot_triangle: reporting triangle heatmap".

### Task 5: Documentation

**Files:**
- Create: `docs/delays.md`, `docs/_static/plotting/triangle.png`, `docs/_static/plotting/delays.png`
- Modify: `docs/index.md`, `docs/vintages.md`, `scripts/make_doc_figures.py`, `CHANGELOG.md`, `TODO.md`

- [ ] **Step 1: Add both figures to `make_doc_figures.py`** (SARI, season 2025/26: triangle for Austria, delays faceted over Austria, Germany, Latvia and Spain) and run it. Needs ECDC's repository. If unreachable, stop and ask the user to run it; don't commit invented figures.
- [ ] **Step 2: Write `docs/delays.md`:** a worked example with real output; the definitions of delay, reported, final value and completeness; how to read each plot; and these caveats: never-reported weeks are not counted as late, skipped releases stay blank, completeness can exceed 100%, recent weeks are provisional, download size.
- [ ] **Step 3: Link it** from the index toctree and contents list, and from `docs/vintages.md`. Add the four functions under "Unreleased / Added" in `CHANGELOG.md` and a ticked item under "Later" in `TODO.md`.
- [ ] **Step 4: Build:** `sphinx-build -W --keep-going -n -b html docs docs/_build/html`. Expected: succeeds. Where the Python, pandas and matplotlib documentation sites are blocked, the only warnings allowed are about them; CI is the real check.
- [ ] **Step 5: Run the full checks and commit** as "Document reporting delays".
