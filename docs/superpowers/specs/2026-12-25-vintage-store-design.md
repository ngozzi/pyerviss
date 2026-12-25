# Vintage store: ECDC's past releases, kept in pyerviss

Status: draft, awaiting approval. Comes before the reporting delay work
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
- `as_of` results stay the same as today's.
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

`data/vintages/<data file>/<year>.csv`, one file per year of release *(proposed)*, so
closed years don't change and only the current one is downloaded again.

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
`ecdc_commit`, `blob` (git hash of ECDC's file), `status` (`ok`, `repaired`, `skipped`),
`note` (e.g. "36,942 repeated rows removed"). It tells "ECDC published nothing" from
"nothing changed".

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
4. Append the differences and the `releases.csv` row. Check the invariant before writing.

**If a release can't be imported**, nothing is written for it or later releases of that
file, and the job fails visibly. Users keep the last good data. A maintainer then fixes the
importer, or records the release as skipped with a reason
(`--skip FILE DATE --reason TEXT`). Skipped releases don't appear in `list_vintages`.

**If ECDC changes a file already imported** (its hash differs), the stored version is kept,
because it is what was published at the time, and the job reports it. `--rebuild FILE`
recreates a file's store from the recorded ECDC versions, applying recorded skips.

**The first import** of all past releases uses the same script in GitHub Actions, on a
branch, so the data is reviewed before it reaches `main`.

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
