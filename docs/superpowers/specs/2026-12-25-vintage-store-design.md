# Vintage store: ECDC's past releases, kept in pyerviss

Status: approved 2026-12-26. Comes before the reporting delay work
(`2026-12-25-reporting-delays-design.md`).

Items marked *(proposed)* are the author's calls, open to correction.

## Intent

`as_of` queries download ECDC's raw dated snapshots to each user's machine, and the
installed package repairs them there. ECDC's files sometimes have errors: on 2026-12-18
every row was repeated. Nothing guarantees that such files get fixed, so every reader of
the raw files has to know every past mistake, and each new kind needs a package release.

Instead, pyerviss imports each release once, repairs it once, and stores the result. The
earlier decision not to mirror snapshots was about space (~1.1 GB for full copies);
storing only changes removes that reason.

## Goals

- `as_of` and `list_vintages` read only from the pyerviss repo.
- An ECDC mistake is handled in one place, and never reaches users unnoticed.
- `as_of` results stay the same as today's. Detections differ, by decision: influenza type
  totals no longer count twice, and types published later are not added to weeks a release
  covers.
- Any stored release can be traced to the exact ECDC file it came from.

## Non-goals

- Mirroring ECDC's other files (variants, severity).
- A raw backup in case ECDC deletes its files. It stays a separate item in `TODO.md`.
- Changing the current-data mirror (`data/*.csv`) or its merge rules.

It would be a failure if a repair silently changed what ECDC had published, or if a broken
release were stored as if it were good.

## Approaches considered

- **A. Store only the changes, in this repo (chosen).** Small, versioned with the rest of
  the data, and nearly a reporting triangle already. We become responsible for repairs.
- **B. Full cleaned copies in a GitHub release or on Zenodo.** Simple, but ~1.1 GB, and a
  season of ILI is still a 125 MB download.
- **C. Keep reading ECDC, with a shared list of known problems.** Smallest change, but
  still depends on ECDC keeping its files intact.

## What is stored

ECDC publishes four data files that pyerviss uses. Each gets a folder with the same name,
holding one CSV per year **of release** *(proposed)*, so closed years don't change and
only the current one is downloaded again:

```text
data/
  ILIARIRates.csv                          current data, as today
  SARIRates.csv
  sentinelTestsDetectionsPositivity.csv
  SARITestsDetectionsPositivity.csv
  vintages/                                new
    releases.csv                           list of every release
    ILIARIRates/                           2023.csv  2024.csv  2025.csv  2026.csv
    SARIRates/                                       2024.csv  2025.csv  2026.csv
    sentinelTestsDetectionsPositivity/     2023.csv  2024.csv  2025.csv  2026.csv
    SARITestsDetectionsPositivity/                   2024.csv  2025.csv  2026.csv
```

The year is the year of the release, not of the week. A release from January 2027 goes in
`2027.csv`, including its revisions of 2026 weeks; `2026.csv` is not touched:

```text
2026.csv   Austria,2026-W51,ILIconsultationrate,total,3671,2026-12-24
2027.csv   Austria,2026-W51,ILIconsultationrate,total,3702.5,2027-01-08   (invented)
```

A query reads every file up to the year of `as_of` and takes each key's latest row, so
`as_of="2026-12-31"` gives 3671 and `as_of="2027-01-08"` gives 3702.5.

Why split at all: a single file would be downloaded again in full after every release, and
would keep growing towards GitHub's 100 MB limit per file (primary care virology grows by
up to 29 MB a year). With yearly files, past years are downloaded once and never change.

**Every indicator pyerviss supports is included:**

| Folder | Indicators | Functions | Releases since |
|---|---|---|---|
| `ILIARIRates` | ILI and ARI rates, all age groups | `get_ili`, `get_ari` | 2023-11-24 |
| `SARIRates` | SARI rates, all age groups | `get_sari` | 2024-11-08 |
| `sentinelTestsDetectionsPositivity` | primary care tests, detections and positivity for influenza, RSV and SARS-CoV-2, with influenza and RSV types and subtypes | `get_positivity`, `get_detections` | 2023-12-01 |
| `SARITestsDetectionsPositivity` | the same for hospital (SARI) patients | `get_positivity`, `get_detections` | 2024-11-08 |

### Rules

- Columns: the key columns of the data file, `value`, `vintage`. `survtype` is dropped
  because it is constant within a file.
- A row says that from this `vintage` on, this key has this `value`. An empty `value`
  means the key is no longer in ECDC's file.
- The first release is stored in full; each later one only as differences.
- Values are in pyerviss units (per 100,000). Unit switches such as Greece and Latvia SARI
  in October 2025 are resolved at import and don't appear as revisions.

**Invariant:** taking each key's latest row up to a release, and dropping empty values,
gives exactly the rows of that release after repair and unit conversion. This includes
weeks ECDC trims from the start of its window: they are recorded as gone.

`data/vintages/releases.csv` has one row per data file and release: `file`, `vintage`,
`ecdc_commit`, `blob` (git hash of ECDC's file), `status` (`ok`, `repaired`, `accepted`,
`skipped`), `rows` (rows the release added to the store) and `note`. It tells "ECDC
published nothing" from "nothing changed". The package uses `rows` to notice that its
cached copy of a yearly file is older than its cached list of releases; without it, it
could return last week's values labelled as this week's. *(Added while planning.)*

### Example

Austria's ILI rates in `data/vintages/ILIARIRates/2026.csv` (two age groups; values are
real, taken from this repo's sync commits, with releases dated by ECDC's Fridays):

```text
countryname,yearweek,indicator,age,value,vintage
Austria,2026-W48,ILIconsultationrate,0-4,768.7,2026-12-04
Austria,2026-W48,ILIconsultationrate,total,2989.3,2026-12-04
Austria,2026-W48,ILIconsultationrate,0-4,1500.7,2026-12-11
Austria,2026-W48,ILIconsultationrate,total,3838.6,2026-12-11
Austria,2026-W49,ILIconsultationrate,0-4,4849,2026-12-11
Austria,2026-W49,ILIconsultationrate,total,4175.5,2026-12-11
```

W48 was first published on 4 December and revised on 11 December, when W49 first appeared.

The two virology folders have the pathogen columns as well:

```text
countryname,yearweek,pathogen,pathogentype,pathogensubtype,indicator,age,value,vintage
Austria,2026-W49,Influenza,Influenza,total,tests,total,150,2026-12-11
Austria,2026-W49,Influenza,Influenza,total,detections,total,20,2026-12-11
Austria,2026-W49,Influenza,Influenza A,A(H1)pdm09,detections,total,16,2026-12-11
```

`releases.csv` (hashes shortened; the `blob` values are made up):

```text
file,vintage,ecdc_commit,blob,status,rows,note
ILIARIRates.csv,2026-12-11,75c2a96,1f0c9ab,ok,730,
ILIARIRates.csv,2026-12-18,d678039,8b27e4d,repaired,606,"36,942 repeated rows removed; 441 keys took the revised value"
```

## A weekly update, step by step

The release of 18 December 2026, the one with every row repeated:

1. The daily job finds a snapshot dated 2026-12-18 that is not in `releases.csv`.
2. ECDC's file has 74,931 rows: 36,942 are exact copies, and 441 keys appear with two
   values. For Austria, W49, ages 0-4, it has both 4849 and 5077.8.
3. The stored release of 11 December has 4849, so 5077.8 is the revision and is kept. The
   repair is written to `note`.
4. The repaired release is compared with the one of 11 December, for the same two age
   groups:

   | Week | Age | 11 Dec | 18 Dec | Stored |
   |---|---|---|---|---|
   | W48 | 0-4 | 1500.7 | 1500.7 | nothing |
   | W48 | total | 3838.6 | 3838.6 | nothing |
   | W49 | 0-4 | 4849 | 5077.8 | revised row |
   | W49 | total | 4175.5 | 4160.2 | revised row |
   | W50 | 0-4 | not published | 2012.8 | new row |
   | W50 | total | not published | 3783.7 | new row |

5. These four rows are added to `2026.csv`. Existing rows are never edited:

   ```text
   Austria,2026-W49,ILIconsultationrate,0-4,5077.8,2026-12-18
   Austria,2026-W49,ILIconsultationrate,total,4160.2,2026-12-18
   Austria,2026-W50,ILIconsultationrate,0-4,2012.8,2026-12-18
   Austria,2026-W50,ILIconsultationrate,total,3783.7,2026-12-18
   ```

   Across all countries and age groups, ILI and ARI get about 600 rows this week (165 new
   and 441 revised, as seen in the current-data mirror) instead of a copy of about 37,500.
6. The job commits. From then on, for Austria, W49, total age:
   `as_of="2026-12-17"` gives 4175.5 and `as_of="2026-12-18"` gives 4160.2.

If ECDC had withdrawn the W49 total instead, the row added would have an empty value:
`Austria,2026-W49,ILIconsultationrate,total,,2026-12-18`.

## Size

In 11 sync updates from October to December 2026, changes to the four files averaged
about 1.1 MB per update as CSV and 75 KB compressed, or up to 58 MB and 4 MB a year. This
overstates normal weeks, because it includes a one-off history import. Files are stored
as plain CSV *(proposed)*: git stores small additions efficiently and downloads are
compressed in transit, while a compressed file would be stored again in full each week.

The size of the full history since 2023 is unknown until the import runs. If any file
exceeds 50 MB (GitHub's warning level), stop and bring the numbers back.

## Import

A new script, `scripts/import_vintages.py`, run by the daily sync job as its own step
*(proposed)*, so a broken snapshot doesn't block the current-data mirror.

1. List ECDC's dated snapshots and pick those not in `releases.csv`, oldest first.
2. Validate, repair repeated rows against the previous stored release, convert units and
   check for scale changes, with the functions the sync already uses.
3. Refuse a release that loses more than 10% of the rows the previous one had, not counting
   weeks trimmed from the start of the window *(proposed)*. This catches truncated files.
   Both sides are counted **after** repair, one row per key, so ECDC going from a doubled
   file back to a normal one is not a loss: 37,548 distinct rows on 2026-12-18, although
   the file had 74,931.
4. Append the differences and the `releases.csv` row. Check the invariant before writing.

**If a release can't be imported**, nothing is written for it or later releases of that
file, and the job fails visibly. Users keep the last good data. A maintainer then fixes the
importer, or records the release as skipped with a reason
(`--skip FILE DATE --reason TEXT`). Skipped releases don't appear in `list_vintages`. If
ECDC really did remove that many rows, `--accept FILE DATE --reason TEXT` imports the
release anyway; without it, every later release would be refused too. *(Added while
planning.)*

**A row ECDC withdraws in the same release that is doubled** is still in the file, through
the old copy, so it can only be recorded as gone at the next clean release. It is
recognizable (a key of the previous release that appears once instead of twice) and counted
in `note`. For ILI and ARI on 2026-12-18 there were none.

**If ECDC changes a file already imported** (its hash differs), for example to remove the
repeated rows from the 2026-12-18 snapshot, the stored version is kept,
because it is what was published at the time, and the job reports it. `--rebuild FILE`
recreates a file's store from the recorded ECDC versions, applying recorded skips and
acceptances. If a snapshot appears with a date before the last one imported, the job
reports it and leaves it out until a rebuild. *(Added while planning.)*

## Rebuilding past revisions

Yes, the revisions so far are reconstructed. A one-time first import runs the same script
over every dated snapshot ECDC has published, oldest first, for all four files. It runs in
GitHub Actions on a branch, so the data is reviewed before it reaches `main`.

What it can and can't recover:

- **Recovered:** every change between consecutive releases, back to the dates in the table
  above.
- **Not recovered:** revisions made before a file's first release. That release is stored
  in full as the starting point, so a week from summer 2023 has `vintage` 2023-11-24
  although it was published earlier. Reporting delays must not be computed for such weeks.
- **Skipped weeks:** where ECDC published no snapshot (e.g. 2026-05-22 to 2026-08-07), all
  changes made in between appear on the next release's date.

## History from RespiCast and ECDC's earlier files

The imported history stays in the current-data mirror (`data/*.csv`) and is never written
to the vintage store. A vintage row states what ECDC published on a date; the 13,393
RespiCast rows come from a single snapshot (2024-10-11) and have no revision history.
The same holds for the weeks imported once from ECDC's git history.

| Query | Source |
|---|---|
| Current data (no `as_of`) | mirror, imported history included, as today |
| `as_of`, weeks the release covers | vintage store, `vintage` = release date |
| `as_of`, weeks before the release's first week for that series | mirror, imported history included, `vintage` empty |
| Triangles and delay statistics | vintage store only |

- 13,329 RespiCast rows are from before 2022-W25 and keep filling in older weeks. As
  today, they carry their last known value, not necessarily the one visible on `as_of`.
- 64 are from later weeks that ECDC published and then removed (52 are Norway ILI
  2023/24). Where ECDC's snapshots of the time still have them, the store records their
  revisions and withdrawal: `as_of` returns them before the withdrawal and not after.
  Current data keeps them. The first import should report whether they were found.

**Decided:** `as_of` shows what ECDC showed, holes included. The mirror fills only weeks
before a series starts in a release, never a gap inside it, even when the mirror has a
value. Example: Norway ILI 2024-W01 (67, from RespiCast) is in current data, but not in
`as_of` results for dates after ECDC removed it. A unit test covers this.

## In the package

- `load_as_of` rebuilds a release from the store. What follows is unchanged: older weeks
  come from the mirror, dates before the first release are reconstructed with a warning,
  and results have the `vintage` column.
- `list_vintages` reads `releases.csv`.
- Downloads go through `data_loader`: cached, checked at most hourly, usable offline.
- Direct ECDC access, the GitHub API call, the `GITHUB_TOKEN` setting and the repair of
  repeated rows are removed from the package's query path. The repair stays available to
  the scripts.
- A new release appears after the next daily sync rather than immediately.
- Published versions (0.3.x) keep working as they do now, directly from ECDC.

## Validation

- Unit tests: new, revised, withdrawn and unchanged rows; trimmed weeks; repeated rows;
  unit switch; truncated file refused; skipped release; changed hash; running twice adds
  nothing; rebuild gives identical files.
- For the first import, compare every stored release with today's code reading ECDC
  directly. They must match exactly, apart from releases listed as skipped.
- The existing `as_of` tests pass with the store as their source.

## Order of work

1. Importer and first import, merged without changing the package.
2. Package reads from the store; docs (`vintages.md`, `data.md`, `caching.md`), changelog
   and the decision in `TODO.md` updated.
3. The reporting delay plan resumes. `get_triangle` reads the store; its four functions
   and their behavior don't change, but the download notes and Task 1's loading steps do.

## Left to the builder

Module and function names, and how the store is kept in memory between queries.
