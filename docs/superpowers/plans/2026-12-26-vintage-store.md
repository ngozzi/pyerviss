# Vintage Store Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep ECDC's past releases in the pyerviss repo as a small log of changes, repaired once at import, and have `as_of` and `list_vintages` read from it.

**Architecture:** `pyerviss.store` holds the pure logic (difference between two releases, rebuilding one, reading the log) and is shared by the package and the importer. `scripts/import_vintages.py` turns ECDC's dated snapshots into rows of the log, reusing the sync's validation. The work ships in two pull requests: first the importer and the data, then the package's switch to it.

**Tech Stack:** Python 3.10+, pandas, requests, pytest, ruff, mypy, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-25-vintage-store-design.md`

## Global Constraints

- Paths: `data/vintages/<file stem>/<release year>.csv` and `data/vintages/releases.csv`.
- Yearly files: the data file's key columns, `value`, `vintage`. No `survtype`. An empty `value` means the row is gone.
- `releases.csv` columns, in order: `file,vintage,ecdc_commit,blob,status,rows,note`; `status` is `ok`, `repaired`, `accepted` or `skipped`.
- Values in pyerviss units, formatted with `sync_ecdc.format_value`. Dates as `YYYY-MM-DD`.
- Existing rows are never edited, except by `--rebuild`.
- A release that loses more than 10% of the previous release's rows, not counting weeks before its own first week, is refused. Both sides are counted after repair, one row per key; never compare raw file lengths.
- Stop and bring the sizes to the user if any file exceeds 50 MB.
- The current-data mirror (`data/*.csv`) and its merge rules don't change. Imported history never enters the store.
- `as_of` results are the same as before, gaps included.
- No new dependencies. Before each commit: `ruff check . && ruff format --check . && mypy src scripts && pytest` all pass.
- Push only to `claude/jolly-fermi-9f8ogr`. No pull request unless the user asks.

## Review Focus

1. **Stale yearly file next to a fresh release list** (hourly caches, GitHub's CDN): refresh the file, and raise rather than return old values under a new date. Task 4.
2. **2026 week revised by a 2027 release**: the row goes in `2027.csv`, `2026.csv` stays byte-identical, and both dates answer correctly. Tasks 1 and 2.
3. **Value withdrawn, then published again**, also with the same value: gone in between, back afterwards. Task 1.
4. **Import interrupted or half-written store**: the next run detects it and stops, rather than appending on top. Task 2.
5. **Blank values and mixed-case names in old snapshots** (`2023-11-24_sentineltests...`, 0-byte files): handled as today's reader does. Task 2.

## File Structure

| File | Change |
|---|---|
| `src/pyerviss/store.py` | New: differences, rebuilding, reading the log |
| `src/pyerviss/vintages.py` | `load_as_of` reads the store; direct ECDC access removed (Task 4) |
| `src/pyerviss/data_loader.py` | Files in subfolders; `update_data` covers the store (Task 4) |
| `scripts/import_vintages.py` | New: the importer |
| `scripts/verify_vintages.py` | Temporary: compares the store with today's code; removed in Task 4 |
| `.github/workflows/first-import.yml` | Temporary: runs the first import; removed in Task 3 |
| `.github/workflows/sync-ecdc-data.yml` | Daily import step |
| `tests/test_store.py`, `tests/test_import_vintages.py` | New |

---

## Pull request 1: the store and its data

### Task 1: Differences between releases

**Files:**
- Create: `src/pyerviss/store.py`, `tests/test_store.py`

**Interfaces:**
- Produces:
  - `store.STORE_DIR = "vintages"`, `store.RELEASES_FILE = "vintages/releases.csv"`, `store.RELEASE_COLUMNS` (order as in Global Constraints)
  - `store.year_file(file_name: str, year: int) -> str`, e.g. `("ILIARIRates.csv", 2026)` gives `"vintages/ILIARIRates/2026.csv"`
  - `store.changes(previous: pd.DataFrame | None, current: pd.DataFrame, key: list[str]) -> pd.DataFrame`: key columns and `value`; new and revised rows, plus rows that are gone with an empty `value`
  - `store.rebuild(log: pd.DataFrame, vintage: str) -> pd.DataFrame`: the rows of the release on `vintage`, without the `vintage` column. The key is every column except `value` and `vintage`.

- [ ] **Step 1: Write the failing tests.** Real values from the spec, for Austria, ILI, total:

```python
KEY = ["countryname", "yearweek", "indicator", "age"]

def release(**weeks):  # release(W48=3838.6) -> frame for Austria, ILI, total, 2026-W48
    rows = [("Austria", f"2026-{w}", "ILIconsultationrate", "total", v) for w, v in weeks.items()]
    return pd.DataFrame(rows, columns=[*KEY, "value"])

def as_dict(df):
    return {w[5:]: None if pd.isna(v) else v for w, v in zip(df["yearweek"], df["value"], strict=True)}

def log_of(releases):  # {"2026-12-11": release(...), ...} -> the log
    previous, parts = None, []
    for vintage, current in releases.items():
        parts.append(store.changes(previous, current, KEY).assign(vintage=vintage))
        previous = current
    return pd.concat(parts, ignore_index=True)

DEC11 = release(W48=3838.6, W49=4175.5)
DEC18 = release(W48=3838.6, W49=4160.2, W50=3783.7)

def test_first_release_is_stored_in_full():
    assert as_dict(store.changes(None, DEC11, KEY)) == {"W48": 3838.6, "W49": 4175.5}

def test_only_new_and_revised_rows_are_stored():
    assert as_dict(store.changes(DEC11, DEC18, KEY)) == {"W49": 4160.2, "W50": 3783.7}

def test_withdrawn_row_is_stored_empty():
    assert as_dict(store.changes(DEC11, release(W48=3838.6), KEY)) == {"W49": None}

def test_rebuild_returns_each_release():
    log = log_of({"2026-12-11": DEC11, "2026-12-18": DEC18})
    assert as_dict(store.rebuild(log, "2026-12-11")) == {"W48": 3838.6, "W49": 4175.5}
    assert as_dict(store.rebuild(log, "2026-12-18")) == {"W48": 3838.6, "W49": 4160.2, "W50": 3783.7}

def test_withdrawn_then_published_again():
    gone = release(W48=3838.6)
    log = log_of({"2026-12-11": DEC11, "2026-12-18": gone, "2027-01-08": DEC11})
    assert as_dict(store.rebuild(log, "2026-12-18")) == {"W48": 3838.6}
    assert as_dict(store.rebuild(log, "2027-01-08")) == {"W48": 3838.6, "W49": 4175.5}
```

Also: `test_identical_release_has_no_changes` (empty frame, same columns); `test_zero_is_not_missing` (a value going from 0 to gone and from 5 to 0 are both stored); `test_year_file`.

- [ ] **Step 2: Run them.** `pytest tests/test_store.py --no-cov -q`. Expected: FAIL, no module `store`.
- [ ] **Step 3: Implement.** `changes` is an outer merge on `key`; compare values exactly, without a tolerance. `rebuild` keeps rows with `vintage` up to the given one, then the last per key by `vintage`, then drops empty values.
- [ ] **Step 4: Run them again.** Expected: PASS.
- [ ] **Step 5: Run the full checks and commit** as "Add store: releases as differences".

### Task 2: The importer

**Files:**
- Create: `scripts/import_vintages.py`, `tests/test_import_vintages.py`

**Interfaces:**
- Consumes: Task 1; from `sync_ecdc`: `FILES`, `ValidationError`, `validate`, `check_scale`, `sort_rows`, `format_value`, `read_csv`, `get_ecdc_commit`; `duplicates.drop_duplicate_rows`; `units.normalize_snapshot`.
- Produces:
  - `import_vintages(data_dir: Path, session: requests.Session, rebuild: str | None = None, decisions: dict[tuple[str, str], tuple[str, str]] | None = None) -> Report`. `decisions` maps (file, date) to (`"skipped"` or `"accepted"`, reason). `Report` has `imported`, `warnings` and `errors`, each a list of strings.
  - `main(argv) -> int`: options `--data-dir`, `--summary-file`, `--rebuild FILE`, `--skip FILE DATE`, `--accept FILE DATE`, `--reason TEXT` (required with the last two). Returns 1 if there are errors.
  - `read_store(data_dir: Path, file_name: str) -> tuple[pd.DataFrame, pd.DataFrame]`: log and release rows of one file, checked for consistency.

- [ ] **Step 1: Write the failing tests.** Use a `FakeSession` like the one in `test_sync_ecdc.py`, serving a tree (`path`, `size`, `sha`) and the snapshot files. A helper `stored(data_dir, file, vintage)` returns `store.rebuild` of what is on disk.

| Test | Setup | Assert |
|---|---|---|
| `test_imports_releases_oldest_first` | 2026-12-11 and 2026-12-18 listed in reverse | `2026.csv` holds the spec's example rows; `releases.csv` has two `ok` rows with the right `rows` |
| `test_second_run_changes_nothing` | run twice | files byte-identical; no snapshot fetched the second time |
| `test_new_year_leaves_old_file_untouched` | add 2027-01-08 revising 2026-W51 | the row is in `2027.csv`; `2026.csv` byte-identical |
| `test_repeated_rows_are_repaired_and_noted` | the doubled 2026-12-18 file | same rows as a clean import; status `repaired`; `note` contains "repeated rows" |
| `test_clean_release_after_a_doubled_one` | doubled 2026-12-18, then a normal 2026-12-24 | 2026-12-24 imported as `ok`, no loss reported; only its real changes are stored |
| `test_withdrawal_hidden_by_doubling_is_noted` | doubled file where one previous key appears once | row kept; `note` counts it; the next clean release stores it empty |
| `test_ecdc_repairs_the_doubled_file_later` | the 2026-12-18 file is replaced by a clean one | warning; files unchanged; a rebuild from the recorded commit gives the same files |
| `test_unresolvable_rows_stop_only_that_file` | bad ILI 2026-12-18, good ILI 2026-12-24, good SARI | ILI stays at 2026-12-11, SARI imported, one error naming file and date, `main` returns 1 |
| `test_units_do_not_appear_as_revisions` | Greece SARI 3800 on 2025-10-17, 3.8 on 2025-10-24 | second release: `rows` 0, status `ok` |
| `test_scale_change_is_refused` | three weeks × 1000 for a country not in the unit list | error; nothing written |
| `test_truncated_release_is_refused` | 20 rows, then 17 | error, match "15%"; 18 rows pass |
| `test_trimmed_weeks_are_not_a_loss` | first half of the weeks gone from the start | imported; those rows are stored empty |
| `test_accept` | the truncated release with `accepted` | imported; status `accepted`; `note` is the reason |
| `test_skip` | the bad release with `skipped` | recorded with `rows` 0; the next release is compared with the one before it |
| `test_blank_values_names_and_empty_files` | mixed-case name, 0-byte file, a blank value | canonical folder name; 0-byte file ignored; blank row not stored |
| `test_changed_blob_is_reported_not_imported` | same date, different `sha` | warning; files unchanged |
| `test_late_snapshot_is_reported` | 2026-12-04 appears after 2026-12-11 was imported | warning; files unchanged; included after `rebuild` |
| `test_rebuild_is_identical` | import with one skip and one acceptance, then rebuild | files byte-identical |
| `test_inconsistent_store_stops` | delete one line of `2026.csv` | `ValidationError` mentioning `--rebuild`; nothing written |

- [ ] **Step 2: Run them.** Expected: FAIL, no module `import_vintages`.
- [ ] **Step 3: Implement.** For each file, oldest release first:
  1. Resolve ECDC's commit and stop with an error if that fails, because the commit is recorded. List `data/snapshots` at that commit through the GitHub tree API, sending `GITHUB_TOKEN` if set. Fetch raw files at the recorded commit.
  2. Read and drop blank values; select the expected columns, raising if any is missing; `validate(..., allow_duplicates=True)`; `normalize_snapshot`; `drop_duplicate_rows` against the previous stored release, keeping its warning text as `note`, plus the number of previous keys that appear only once in a doubled file (withdrawals that can't take effect yet).
  3. `check_scale`, then the loss check. The loss counts previous rows from the new release's first week on.
  4. `changes`, then confirm that rebuilding from the extended log gives exactly the new release (same keys and values).
  5. Write the yearly file, then `releases.csv`, each through a temporary file and a rename. Sort new rows with the sync's `sort_order`.

  Consistency check in `read_store`: per vintage, the number of log rows equals `rows`. `--skip` or `--accept` on a release already stored triggers a rebuild of that file. A rebuild also includes unrecorded snapshots, by date. Print warnings as `::warning::` lines so that GitHub shows them.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Run the full checks and commit** as "Add import_vintages: store ECDC's releases as differences".

### Task 3: First import, check against today's results, daily job

**Files:**
- Create: `scripts/verify_vintages.py`, `.github/workflows/first-import.yml` (both temporary), `data/vintages/**` (by the workflow)
- Modify: `.github/workflows/sync-ecdc-data.yml`

**Interfaces:**
- Consumes: Tasks 1 and 2; the current `vintages.snapshot_index`, `_read_snapshot` and `normalize_snapshot`.

- [ ] **Step 1: Write `verify_vintages.py`.** For every file and every release not `skipped`: compare `store.rebuild(log, date)` with `normalize_snapshot(_read_snapshot(snapshots[: i + 1]), date)`, keys and values exactly. Also check that every snapshot today's code lists is in `releases.csv`. Print one line per file and exit 1 on any difference. Test it on the fake snapshots of `tests/test_vintages.py`: it passes on a good store and fails after one value is changed.
- [ ] **Step 2: Write `first-import.yml`**, triggered by a push to `claude/jolly-fermi-9f8ogr` that changes that file, because manual triggers only work once a workflow is on `main`. `contents: write`, 60-minute timeout. Steps: install; import; verify; fail if any file under `data/vintages` exceeds 50 MB; write to the job summary the size, release count, repaired releases per file, and how many of Norway's 52 ILI rows for 2023-W40 to 2024-W39 the store contains, with their last and withdrawal dates; commit `data/vintages` to the branch.
- [ ] **Step 3: Commit, push, and follow the run** with `gh api repos/ngozzi/pyerviss/actions/runs`. If a release is refused, look at the reason. Fix the importer if the fault is general. Skip or accept a release only after showing the user the case.
- [ ] **Step 4: Pull the data and check it by hand:** `grep "Austria,2026-W49,ILIconsultationrate,0-4" data/vintages/ILIARIRates/2026.csv` shows 4849 and then 5077.8. **Report sizes, repairs and the Norway result to the user.**
- [ ] **Step 5: Add the daily step** to `sync-ecdc-data.yml`: run `import_vintages.py` after the sync with `if: ${{ !cancelled() }}`, `GITHUB_TOKEN: ${{ github.token }}` and the same summary file. Give the commit step the same condition and create the summary file up front, so one part failing doesn't lose the other's data. The job still ends red if either fails.
- [ ] **Step 6: Delete `first-import.yml`**, run the full checks and commit as "Import ECDC's past releases and update them daily".
- [ ] **Step 7: Stop.** Ask the user whether to open the first pull request. The package reads `main`, so Task 4 can only be released after this is merged and one scheduled run has succeeded.

---

## Pull request 2: the package reads the store

### Task 4: `as_of` and `list_vintages` from the store

**Files:**
- Modify: `src/pyerviss/store.py`, `vintages.py`, `data_loader.py`, `api.py` (docstrings), `tests/test_vintages.py`, `tests/test_store.py`, `tests/test_data_loader.py`, `tests/test_vintages_live.py`
- Delete: `scripts/verify_vintages.py` and its test

**Interfaces:**
- Consumes: Task 1; `data_loader.fetch_file(file_name, force_refresh=False)`.
- Produces:
  - `store.release_dates(file_name: str) -> list[date]`: releases not `skipped`, oldest first
  - `store.load_release(file_name: str, vintage: date) -> pd.DataFrame`: ECDC's columns without `survtype`, pyerviss units, plus `vintage` as a timestamp
  - `vintages.load_as_of` and `vintages.snapshot_dates` keep their signatures

- [ ] **Step 1: Move the fixture to the store.** `fake_ecdc` in `test_vintages.py` runs `import_vintages` over the existing `SNAPSHOTS` into a temporary data folder, and patches `store.fetch_file` to read from it. **Keep the assertions of every remaining `as_of` test unchanged**: they are the proof that results stay the same. Drop only the tests of the GitHub listing and download, whose cases Task 2 covers.
- [ ] **Step 2: Add the failing tests:**

| Test | Assert |
|---|---|
| `test_gap_inside_a_release_is_not_filled` | Italy W42 withdrawn while W41 and W43 remain; the mirror has W42: `as_of` has no W42 row, current data does |
| `test_skipped_release_is_not_listed_or_used` | absent from `list_vintages`; `as_of` on its date uses the one before |
| `test_only_needed_years_are_read` | `as_of` in 2024 doesn't fetch `2025.csv` |
| `test_stale_year_file_is_refreshed` | release list newer than the cached year file: fetched again with `force_refresh=True`, new values returned |
| `test_year_file_still_stale_raises` | `DataFetchError` advising to retry in a few minutes |
| `test_no_access_to_ecdc` | with `responses`, a full `as_of` query requests only pyerviss URLs |
| `test_fetch_file_creates_subfolders` | `fetch_file("vintages/ILIARIRates/2026.csv")` works on an empty cache |
| `test_update_data_refreshes_store` | the release list and the yearly files already cached are checked; others aren't downloaded |

- [ ] **Step 3: Run them.** Expected: the new tests FAIL.
- [ ] **Step 4: Implement.** `load_release` reads the years up to `vintage`, and before rebuilding compares each year's rows up to `vintage` with the sum of `rows`; on a mismatch it refreshes the file once, then raises. In `load_as_of`, leave `survtype` out of the mirror rows and keep the rest of the logic. Reword the "old snapshot" warning to "no usable release in between". Remove from `vintages.py` everything that contacts ECDC or GitHub's API, including `GITHUB_TOKEN`.
- [ ] **Step 5: Run the full test suite.** Expected: PASS.
- [ ] **Step 6: Check on real data** with `PYERVISS_DATA_URL` pointing at a branch or `main` that has the store: `pytest -m live --no-cov`, and time `get_ili(countries="Italy", as_of="2026-12-18")` twice in one session. If the second call takes over 1 second, keep the last rebuilt release per file in memory.
- [ ] **Step 7: Delete `verify_vintages.py`**, run the full checks and commit as "Read past vintages from the pyerviss repo".

### Task 5: Documentation

**Files:**
- Modify: `docs/vintages.md`, `docs/data.md`, `docs/caching.md`, `CHANGELOG.md`, `TODO.md`, `docs/superpowers/plans/2026-12-25-reporting-delays.md`

- [ ] **Step 1: `docs/vintages.md`:** data now comes from pyerviss's record of ECDC's releases; replace the download section (no 2.5 MB snapshots, no `GITHUB_TOKEN`; state the measured download size); say that repaired and skipped releases are listed in `releases.csv`, that new releases appear after the daily sync, and that `as_of` keeps ECDC's gaps, with Norway ILI 2023/24 as the example if Task 3 confirmed it.
- [ ] **Step 2: `docs/data.md` and `docs/caching.md`:** the store's layout, one example, what is repaired and how; the store in the cache and in `update_data`.
- [ ] **Step 3: `CHANGELOG.md`:** Changed: source of `as_of` data, much smaller downloads, `GITHUB_TOKEN` no longer used, new releases appear after the daily sync; note that `clear_cache()` frees the space of old snapshots.
- [ ] **Step 4: `TODO.md`:** replace the "not mirrored" decision with this one and its reason; keep the raw archive item as an optional backup.
- [ ] **Step 5: Update the delay plan:** remove the "On hold" note; Task 1 uses `store.release_dates` and `store.load_release` instead of `load_snapshot`; correct the download sizes; drop the notes on access to ECDC's repository; move its doubled-snapshot and unit-switch tests out, as the importer covers them.
- [ ] **Step 6: Build the docs** with `sphinx-build -W --keep-going -n -b html docs docs/_build/html`. Where the Python, pandas and matplotlib sites are blocked, only warnings about them are allowed; CI is the real check.
- [ ] **Step 7: Run the full checks and commit** as "Document the vintage store". Ask the user whether to open the second pull request.
