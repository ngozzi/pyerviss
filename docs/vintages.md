# Past vintages (backtesting)

ECDC revises recent weeks for a while after first publishing them, often by 10–20%.
To evaluate a forecast fairly, you need the data as it was when the forecast would have
been made, not today's revised values. Pass `as_of` to any query function:

```python
import pyerviss as pv

# ILI rates as ECDC published them on 6 December 2024
df = pv.get_ili(countries="Italy", age_groups="total", as_of="2024-12-06")
```

```text
    indicator country country_code year_week       date    age  value                    unit    vintage
...
284       ili   Italy           IT  2024-W46 2024-11-17  total  718.6  per 100,000 population 2024-12-06
285       ili   Italy           IT  2024-W47 2024-11-24  total  777.3  per 100,000 population 2024-12-06
```

Today the same weeks read 738.0 and 801.1. `as_of` works with {func}`~pyerviss.get_ili`,
{func}`~pyerviss.get_ari`, {func}`~pyerviss.get_sari`, {func}`~pyerviss.get_data`,
{func}`~pyerviss.get_positivity`, {func}`~pyerviss.get_detections`,
{func}`~pyerviss.coverage` and {func}`~pyerviss.latest_week`. It takes a date or a `"YYYY-MM-DD"` string.

A typical backtest loops over ECDC's publication dates:

```python
for as_of in pv.list_vintages("ili"):
    train = pv.get_ili(countries="Italy", age_groups="total", as_of=as_of)
    ...  # fit, forecast, compare with later data
```

To see how much recent weeks change from release to release, and for how long, see
{doc}`delays`.

## Where the data comes from

ECDC publishes its files about once a week and keeps a dated copy of each *release*.
pyerviss has its own record of these releases, with every value that was added, revised
or removed (see {doc}`data`). For a given `as_of`, it uses the latest release dated on or
before it.

| Data | First release |
|---|---|
| ILI and ARI | 2023-11-24 |
| Positivity and detections, primary care | 2023-12-01 |
| SARI, and positivity and detections, hospital | 2024-11-08 |

{func}`~pyerviss.list_vintages` lists the available dates. ECDC skipped some weeks
(the longest gap runs from 2026-05-22 to 2026-08-07); if the release used is more than
14 days older than `as_of`, you get a warning. A new release appears after the next daily
sync, not immediately.

Some releases had errors, such as repeated rows, and were repaired when they were added.
A release that can't be repaired is left out, and the one before it is used instead.
Repaired and skipped releases are listed in
[`releases.csv`](https://github.com/ngozzi/pyerviss/blob/main/data/vintages/releases.csv);
none has been skipped so far.

## Weeks a release doesn't have

**Older weeks.** A release only covers ECDC's window of recent seasons at the time.
Weeks before that come from current data ({doc}`data`) and are rarely revised. Where a
release starts is decided separately for each:

- country, indicator and age group, for ILI, ARI and SARI;
- country and pathogen, for positivity and detections. Types and subtypes don't count
  separately.

If a release has nothing at all for one of these, current data is used before the
first week of the release as a whole.

**Gaps.** After its first week, a release is returned as it was, gaps included, even if
current data has a value. For example, ECDC published Norway's ILI rates for 2023/24 until
its release of 2025-08-01, and removed them on 2025-08-08. Current data still has them:

```python
norway = {"countries": "Norway", "season": "2023/24", "age_groups": "total"}

len(pv.get_ili(**norway))                      # 52
len(pv.get_ili(**norway, as_of="2025-08-01"))  # 52
len(pv.get_ili(**norway, as_of="2025-08-08"))  # 0
```

**Detections by type.** {func}`~pyerviss.get_detections` has no rows for a week that a
release covers without detections by type. This includes weeks where the release only has
the total for the pathogen, which is usually 0.

ECDC has published primary care RSV detections by type only since its release of
2024-11-08. For an earlier `as_of`, `get_detections` has no RSV rows for the weeks the release
covers, although there were detections; {func}`~pyerviss.get_positivity` has their totals.

## The vintage column

With `as_of`, results have an extra last column, `vintage`: the date of the release a
row comes from, or `NaT` for the older weeks taken from current data.

## Dates before the first release

For an `as_of` before the first release, there is no record of what was published.
pyerviss returns current data, restricted to the weeks ECDC would have published by
then (a week counts as published on the Friday after it ends), with `vintage` `NaT`
and a warning: values include later revisions.

## Units

Values have the same units as current data (see {doc}`units`), whatever unit ECDC used at
the time. For example, ECDC published Greece and Latvia SARI per 100,000 hospital
admissions before 2025-10-24 and per 100 from then on; this change doesn't show up as a revision.

## Downloads and caching

Past releases are stored in one file per year of release. A query downloads the files up
to the year of `as_of`. The files for all years (2023 to 2026) are small:

| Data | Download, all years |
|---|---|
| ILI and ARI | about 2 MB |
| SARI | about 0.2 MB |
| Positivity and detections, primary care | about 1.2 MB |
| Positivity and detections, hospital | about 0.7 MB |

So a backtest over every ILI release downloads about 2 MB, once, plus the current data.
The files are kept in the cache like the others: each is checked for updates at most once
an hour, and only downloaded again if it changed ({doc}`caching`). Normally only the
current year's file changes.
