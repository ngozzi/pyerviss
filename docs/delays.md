# Reporting delays

When ECDC first publishes a week, some countries are missing and many values are still
incomplete. Later releases fill in the missing values and revise the others. These four
functions show how this happens, and how long it takes:

- {func}`~pyerviss.get_triangle`: each week's value in every release, as a table;
- {func}`~pyerviss.summarize_delays`: how often values are there at each delay, and how close
  they are to their final value;
- {func}`~pyerviss.plot_triangle` and {func}`~pyerviss.plot_delays`: the same as charts.

The past releases are those described in {doc}`vintages`. The plots require matplotlib:
`pip install "pyerviss[plot]"`.

The [reporting delays notebook in Colab](https://colab.research.google.com/github/ngozzi/pyerviss/blob/main/notebooks/reporting_delays.ipynb)
is a step-by-step tutorial: from a misleading recent trend to deciding how many weeks to
leave out.

## Example: SARI in 2025/26

```python
import pyerviss as pv

sari = pv.get_triangle(
    "sari",
    countries=["Austria", "Germany", "Latvia", "Spain"],
    season="2025/26",
    age_groups="total",
)
austria = sari[sari["country"] == "Austria"]
austria[["year_week", "vintage", "delay", "value"]].head(11)
```

```text
   year_week    vintage  delay  value
0   2025-W40 2025-10-10      0    NaN
1   2025-W40 2025-10-17      1    9.6
2   2025-W40 2025-10-24      2   11.2
3   2025-W40 2025-10-31      3   12.0
4   2025-W40 2025-11-07      4   12.0
5   2025-W40 2025-11-14      5   12.0
6   2025-W40 2025-11-21      6   12.9
7   2025-W40 2025-11-28      7   12.9
8   2025-W40 2025-12-05      8   12.9
9   2025-W40 2025-12-12      9   13.0
10  2025-W40 2025-12-19     10   13.0
```

These are the versions of one week, 2025-W40, up to 12 weeks after it ended (`max_delay`). The
first release had no value for Austria. The next one had 9.6, which later rose to 13.0. `delay`
counts the weeks since the week ended, and `vintage` is the date of the release. The rows stop
at delay 10 because ECDC published nothing in the two weeks after 2025-12-19.

`summarize_delays` summarises all weeks of the season:

```python
columns = ["delay", "n_weeks", "reported", "n_values", "median", "q10", "q90"]
pv.summarize_delays(austria)[columns].round(2)
```

```text
   delay  n_weeks  reported  n_values  median   q10   q90
0      0       32      0.62        20    0.47  0.45  0.51
1      1       32      0.91        29    0.75  0.45  0.81
2      2       32      0.97        31    0.87  0.71  0.91
3      3       33      1.00        33    0.93  0.83  0.95
4      4       34      1.00        34    0.96  0.91  0.99
5      5       35      1.00        35    0.98  0.95  1.00
6      6       36      1.00        36    0.99  0.97  1.00
7      7       36      1.00        36    1.00  0.99  1.00
8      8       37      1.00        37    1.00  1.00  1.00
```

At delay 0, Austria had a value for 62% of weeks, and the median value was 47% of the final
one. Two weeks later it had a value for 97% of weeks, with a median of 87%.

`n_weeks` is the number of weeks with a release at that delay, and `n_values` the number of weeks
the median and percentiles are based on. Check them early in a season: they can be based on a
single week.

## Reading the delay plot

```python
pv.plot_delays(sari, facet="country")
```

![Completeness of SARI rates by delay in four countries](_static/plotting/delays.png)

- The line is the median week, in percent of the final value. The band goes from the 10th to
  the 90th percentile of weeks.
- The percentage under each delay is the share of weeks that had a value.

Read the two together. In Latvia, only 33% of weeks had a value at delay 0, but those values
hardly changed afterwards. In Austria, the first values were about half of the final ones.

## Reading the triangle

`plot_triangle` shows every week. Here is Austria as it stood on 20 March 2026, using only the
releases up to that date:

```python
pv.plot_triangle(austria[austria["vintage"] <= "2026-03-20"])
```

![Reporting triangle of SARI rates in Austria](_static/plotting/triangle.png)

Each row is a week and each column a delay. The number is the value in percent of the week's
final value: blue is below it, orange above. Numbers are written for up to 30 weeks, without
`facet`.

There are three ways to read it:

- **Along a row**: how one week fills in. 2026-W02 goes from 50% to 78% to 90%.
- **Down a column**: how complete values usually are at that delay. Here, most first values are
  about half of the final ones, or missing.
- **Along a diagonal**, from bottom left to top right: one release. The newest week is the least
  complete, so at the end of a curve rates seem to fall even when they don't, or not that fast.

Cells without a number or with a mark:

- **Hatched, "not reported"**: ECDC published a release, but without a value for this week.
- **Light grey, "not in the table"**: there is no release to look at, or the week was never
  reported. See [below](#not-reported-or-not-in-the-table).
- **Dark grey, "n/a"** (none here): the final value is 0 or missing, so there is no percentage.
- **Weeks marked `*`**: provisional. They have no final value yet, so they are shown in percent of
  their latest value. Their last value is always at 100, which doesn't mean that it is complete.

### Not reported, or not in the table?

The difference is whether ECDC published a release at that moment:

| | Not reported (hatched) | Not in the table (light grey) |
|---|---|---|
| Did ECDC publish a release? | Yes | Usually no |
| What it means | The country's value for the week was missing from it | There was nothing to look at |
| In the result of `get_triangle` | A row with an empty `value` | No row |
| In `reported` | Counts as not reported yet | Not counted |

For example, for 2025-W51 in Austria the first two cells are grey, because ECDC published nothing
on 26 December and 2 January. The third is hatched: ECDC published on 9 January, but without a
value for Austria. The value came on 16 January.

A cell is also light grey if:

- the release was left out by `max_delay` or by a filter, or doesn't exist yet. This is the empty
  corner at the bottom right: here, the releases after 20 March;
- the country never reported the week, at any delay up to `max_delay`. The whole row is then grey.
  This is the only case where grey says something about the country.

### Why a skipped release is a diagonal stripe

A skipped release is one date, but on that date each week had a different age. The figure shows
the same weeks twice, with one column per release date and with one column per delay:

![A skipped release is a straight column by date and a diagonal by delay](_static/plotting/skipped_releases.png)

On 26 December, 2025-W48 had ended almost four weeks before, so the gap is at delay 3. 2025-W49 was
one week younger, so its gap is at delay 2, and so on down to 2025-W51 at delay 0. The release of 9
January (outlined) moves in the same way.

So a diagonal grey stripe means that ECDC skipped a release, which affects all countries.

## One panel or several

Both plots need one series, or `facet="country"` or `facet="age"` for one panel each. For
positivity, choose one pathogen and one setting; `column="tests"` or `column="detections"` shows
the counts instead, here and in `summarize_delays`.

## Definitions

- **Delay**: whole weeks from the Sunday ending the week to the release. The Friday right after
  the week is delay 0. If two releases have the same delay, the later one counts.
- **Reported**: the release has a value for the week.
- **Final value**: the value in the first release 8 or more weeks after the week ended. Change
  the 8 with `horizon`. If that release has no value for the week, the final value is missing.
- **Completeness**: the value divided by the final value. It is above 1 (100%) if the value was
  later revised down.

`summarize_delays` and `plot_delays` only use weeks that have a release at `horizon` or later.
`summarize_delays` leaves out series without such a week, with a warning.

## How final is the final value?

Values can still change after 8 weeks. This table shows the share of values at 8 and 12 weeks
that differ from the value at least 16 weeks after the week ended, for total age and all
countries together:

| | At 8 weeks: off by more than 1% | At 8 weeks: off by more than 5% | At 12 weeks: off by more than 1% | At 12 weeks: off by more than 5% |
|---|---|---|---|---|
| ILI | 7.9% of values | 2.8% | 3.2% | 1.6% |
| ARI | 6.0% | 1.4% | 4.1% | 1.2% |
| SARI | 30.0% | 8.0% | 11.5% | 3.8% |
| Influenza tests, primary care | 6.1% | 3.4% | 3.3% | 2.0% |
| Influenza tests, hospital | 22.0% | 9.8% | 9.9% | 5.6% |

So at 8 weeks, 90% or more of values are within 5% of their final value, for all five. Small
changes after that are common in SARI and hospital data.

Countries differ. At 8 weeks, 20% of SARI values in Estonia were still off by more than 5%,
against 4% in Austria and 1% in Greece. For ILI it was 18% in Norway, and for hospital influenza
tests 28% in Spain.

The default is 8 weeks for all data. For a stricter final value, use 12 weeks, and load more
releases so that it can be found:

```python
strict = pv.get_triangle("sari", countries="Estonia", season="2025/26", max_delay=16)
pv.summarize_delays(strict, horizon=12)
```

Keep `max_delay` a few weeks above `horizon` (the defaults are 12 and 8), because ECDC sometimes
skips releases.

## Caveats

- **Weeks that were never reported are not counted as late.** A week without a value at any delay
  up to `max_delay` has no rows: it looks the same as a country without surveillance that week. So
  `reported` says how late values are, not how often they are missing for good.
  If a country reported nothing in the whole period, `get_triangle` returns an empty table.
- **Keep the rows with an empty `value`.** They are the weeks that were not reported yet. You can
  filter by country, age, week or release, but if you drop these rows (for example with
  `dropna`), `reported` wrongly becomes 100%.
- **Skipped releases stay blank.** If ECDC published nothing at a delay, there is no row, and
  the week doesn't count in `n_weeks` at that delay. Nothing is filled in.
- **A final value can come from after the horizon.** If there is no release at delay 8, the next
  one is used, and the week may have no cell at 100: see 2025-W43 and 2025-W44 above, whose
  final values are from delays 10 and 9. Because of the long gap from 2026-05-22 to
  2026-08-07, 2026-W21 and 2026-W22 are all grey in a plot of the whole season. Weeks with no
  release from delay 8 to `max_delay` stay provisional: 2026-W13 to 2026-W18 with the defaults.
- **Tests without positivity.** A release can have the number of tests but no positivity. The row
  is then there with an empty `value`. When ECDC publishes 0 tests, the 0 is kept and counts as
  reported with `column="tests"`. A week with tests but no positivity at any delay has no rows.
- **Keep the columns that identify a series**: `indicator`, `country`, `age`, `setting` and
  `pathogen`. If several rows remain for the same week and delay, you get an error:

  ```python
  ages = pv.get_triangle("sari", countries="Austria", season="2025/26")
  pv.summarize_delays(ages.drop(columns="age"))
  ```

  ```text
  InvalidParameterError: The table has several rows for the same series, week and delay: a column
  such as age, setting or pathogen was removed, or overlapping tables were combined
  ```

- **Running time.** For one season, `get_triangle` takes a few seconds for one country and about
  6 to 12 seconds for all countries (SARI is faster). The first call also downloads the releases,
  a few MB at most.
