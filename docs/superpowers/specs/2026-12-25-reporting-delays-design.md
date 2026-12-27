# Reporting delays: triangles, delay statistics and plots

Status: approved 2026-12-25. Updated 2026-12-26: past releases come from the vintage store
(`2026-12-25-vintage-store-design.md`).

Items marked *(proposed)* are the author's calls, open to correction. Unmarked decisions
were made in the discussion.

## Intent

ECDC publishes a week's numbers, then keeps filling them in and revising them. pyerviss
can already return the data as published on a past date (`as_of`), but gives no view of
how a week changes from release to release. This adds that view: plots, and delay
statistics per country, in equal measure.

## What the data looks like

Measured on this repo's sync commits from October to December 2026: weeks 2026-W39 to W47
(W40 to W47 for tests), total age, each week's first release (delay 0) against its latest
value.

| | Published at delay 0 | Later revised up / down by >1% | 10th–90th percentile of first ÷ latest |
|---|---|---|---|
| ILI/ARI | 82% | 17% / 14% | 0.93–1.02 |
| SARI | 63% | 65% / 12% | 0.13–1.04 |
| Influenza tests, primary care | 75% | 50% / 3% | 0.53–1.00 |

Consequences for the design:

- Rates also go down, so the table holds the value **as of** each delay, not increments.
- A missing value and a revised value are different problems, reported separately.
- Countries differ a lot (median first ÷ latest SARI: Luxembourg 0.13, Latvia 1.00), so
  statistics are never pooled across countries.

## Goals

- One table with every published version of each week, usable with plain pandas.
- Per-country statistics: how often a value is there at each delay, and how close it is
  to its final value.
- Two plots: the triangle, and the delay profile.

## Non-goals

- Nowcasting, i.e. correcting recent weeks for the delay.
- Detections by type or subtype (`get_detections`).
- Precomputing triangles in the daily sync.

It would be a failure if the statistics silently mixed late reporting with revision, or
presented a skipped ECDC release as a country's delay.

## Approaches considered

- **A. Functions that pass a DataFrame along (chosen).** Matches `get_ili` →
  `plot_seasons`; one download; the table can be inspected and filtered in between. The
  consumers must check their input.
- **B. A triangle class with methods.** Hard to misuse, but the only class in a package
  of plain DataFrames, and pandas filtering would lose the methods.
- **C. One-call functions.** Shortest to type, but each repeats the query arguments and
  hides the table.

## Definitions

- **Release**: one of ECDC's releases of a data file, as kept in the vintage store; its date is the `vintage`.
- **Delay**: whole weeks from the Sunday ending the week to the release,
  `(vintage - date).days // 7`. The Friday right after the week is delay 0. If two
  releases fall in the same delay, the later one counts.
- **Reported**: the release has a value for that week.
- **Final value**: the value in the first release at delay ≥ `horizon`. *(proposed)* Using
  the first release at or after the horizon lets a skipped week not discard the data.
- **Mature**: a week with a release at delay ≥ `horizon` in the table. Only mature weeks
  enter the statistics.
- **Completeness**: value ÷ final value; can exceed 1. Undefined if the final value is
  missing or 0.

`horizon` defaults to **8 weeks** for all data. Decided on 2026-12-27 after measuring how
much values still change after that (see Validation).

## Functions

### `get_triangle`

```python
get_triangle(
    indicator,            # "ili", "ari", "sari" or "positivity"
    countries=None, start=None, end=None, season=None,
    age_groups=None,      # rates only
    pathogen=None, setting=None,   # positivity only
    max_delay=12,
)
```

Filters behave as in the existing query functions. *(proposed)* `season` or `start` is
required, because without one it would load every release. An argument that doesn't
apply to the indicator raises `InvalidParameterError`.

Returns the columns of the matching query function (including `tests` and `detections` for
positivity), plus `vintage` and `delay`. One row per series, week and release with delay
0 to `max_delay`, sorted by series, date, vintage. A series is an indicator, country and
age group, plus setting and pathogen for positivity.

- **Unreported**: if a release exists but has no value for a series and week, the row is
  there with an empty `value`.
- **Skipped release**: no row at all. Nothing is filled in.
- **Never reported**: a week with no value in any release loaded has no rows. It can't be
  told apart from a country not running surveillance that week. So `reported` measures
  lateness among weeks that do arrive, and the docs must say so.
- **Releases only**: older weeks that `as_of` takes from the mirror are never used.
- Primary care and hospital positivity have separate release dates and are handled per
  setting.
- If no release covers the requested weeks, `DataNotFoundError` names the first release
  date.

`max_delay=12` *(proposed)* leaves four weeks beyond the horizon to find a final value
when releases are skipped. During the long 2026-05-22 to 2026-08-07 gap this isn't always
enough; affected weeks are not mature and drop out of the statistics.

### `summarize_delays`

```python
summarize_delays(triangle, horizon=8, column="value")
```

One row per series and delay (0 to `horizon`), over mature weeks:

| Column | Meaning |
|---|---|
| series columns | `indicator`, `country`, `country_code`, `age`, ... |
| `delay` | weeks after the week's end |
| `n_weeks` | mature weeks that had a release at this delay |
| `reported` | share of `n_weeks` with a value |
| `n_values` | weeks with a defined completeness, which the next columns use |
| `median`, `q10`, `q90` | completeness; empty when `n_values` is 0 |

For positivity, `column` can be `"tests"` or `"detections"`. At delay `horizon`,
completeness is 1 by definition.

Raises `InvalidParameterError` if columns are missing, or if rows repeat for a series, week
and delay (for example after dropping `age`), which would pool series. Series without a
mature week are left out, with a warning that names the first five, counts the rest, and
suggests a larger `max_delay`, a smaller `horizon` or waiting for later releases; if none
has one, the result is empty. (Changed while planning: the first
version also raised when `horizon` exceeded the largest delay in the table. That is the
same situation as having no mature week, and is normal early in a season.)

### `plot_triangle`

```python
plot_triangle(triangle, facet=None, horizon=8, column="value", ax=None)
```

A heatmap: weeks down, delays across, colour and cell label showing completeness in
percent. Colour diverges around 100%, so upward and downward revisions look different.
Visually distinct states: a value, unreported (marked cell), no release (blank), and a
value whose completeness is undefined because the final value is 0 or missing (neutral
cell).

*(proposed)* Weeks that aren't mature yet are the recent edge people look at, so they are
drawn against their latest value and their labels are marked as provisional.

### `plot_delays`

```python
plot_delays(triangle, facet=None, horizon=8, column="value", ax=None)
```

Median completeness by delay with a 10–90% band and a line at 100%. The reported share is
shown separately under each delay, never blended into the line. It calls
`summarize_delays`, so the plot and the table always agree.

Both plots follow `plot_seasons`: `facet` is `"country"` or `"age"`, they return `Axes`
or `Figure`, several series without a facet raise an error with the fix, matplotlib stays
optional, and the existing styling is reused.

## Constraints

- Releases are read only from the vintage store (`store.release_dates`,
  `store.load_release`). Its importer has already repaired repeated rows and converted
  units, so the October 2025 Greece and Latvia unit change doesn't look like a 1000x
  revision.
- Downloads are small: about 2 MB for all ILI and ARI releases, then cached.
- No new required dependencies. Python 3.10+, mypy and ruff clean.

## Validation

- Unit tests on small made-up releases: late report, upward and downward revision,
  value later withdrawn, skipped release, two releases in one delay, zero final value,
  no mature weeks, positivity with one setting published. Repeated rows and unit switches
  are covered by the importer's tests.
- One `live` test on real releases.
- The 8-week default was checked on real data, below.

### Check of the 8-week horizon (2026-12-27)

Share of values that still differ from their final value, by delay:

| | Delay 8: off by >1% | Delay 8: off by >5% | Delay 12: off by >1% | Delay 12: off by >5% |
|---|---|---|---|---|
| ILI | 7.9% | 2.8% | 3.2% | 1.6% |
| ARI | 6.0% | 1.4% | 4.1% | 1.2% |
| SARI | 30.0% | 8.0% | 11.5% | 3.8% |
| Influenza tests, primary care | 6.1% | 3.4% | 3.3% | 2.0% |
| Influenza tests, hospital | 22.0% | 9.8% | 9.9% | 5.6% |

Method:

- All stored releases, total age, individual countries without EU/EEA: 140 weeks for ILI
  and ARI, 139 for primary care tests, 90 for SARI and hospital tests.
- Countries are pooled, unlike in `summarize_delays`.
- Unreported values and final values of 0 are excluded.
- The reference is the first release at delay 16 or later that has a value.
  `summarize_delays` takes the first release at or after the horizon, and treats the final
  value as missing if that release has none.

Countries differ a lot. Share of values off by more than 1% / more than 5% at delay 8:

| | Examples |
|---|---|
| ILI | Norway 53% / 18%, Belgium 32% / 12% |
| SARI | Estonia 73% / 20%, Austria 50% / 4%, Germany 46% / 1%, Spain 41% / 4%, Greece 7% / 1% |
| Influenza tests, hospital | Estonia 59% / 20%, Spain 51% / 28% |

For SARI, more than 10% of values are off by more than 1% in 9 of 14 countries.

**Decision (user): keep 8 weeks for all data.** At delay 8, 90% or more of
values are within 5% of their final value for every indicator, and one default is simpler
than one per indicator. For stricter use, take `horizon=12` with `max_delay=16`.

## Documentation

A "Reporting delays" page with both figures (from `scripts/make_doc_figures.py`), entries
in `docs/api.md`, the changelog and `TODO.md`, and a link from the vintages page.

## Left to the builder

Module layout (suggested: a new module for the table and statistics, plots in
`plotting.py`), how releases are read efficiently, exact colours and hatching, and when
cell labels are dropped because cells are too small.
