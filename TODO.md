# PyERVISS: Status and Roadmap

Unofficial Python API for ERVISS (European Respiratory Virus Surveillance Summary) data:
ILI, ARI and SARI rates. Not affiliated with ECDC.

Usage, units and data sources are documented at https://pyerviss.readthedocs.io; the code
and its tests are the reference for behavior; `CHANGELOG.md` lists changes per release.
This file tracks what is done and what is next.

## Status

**v0.4.0 on [PyPI](https://pypi.org/project/pyerviss/)** (`pip install pyerviss`); changes
per release in `CHANGELOG.md`.

| Area | State |
|------|-------|
| Data mirror | `data/ILIARIRates.csv`, `data/SARIRates.csv`, `data/sentinelTestsDetectionsPositivity.csv`, `data/SARITestsDetectionsPositivity.csv`, `data/metadata.json`; ECDC's past releases in `data/vintages/` |
| Coverage | ILI/ARI from 2014-W40 (some countries total age only before 2022-W25), SARI and hospital positivity from 2020-W40, primary care positivity from 2014-W25; past releases from 2023-11-24 (SARI and hospital from 2024-11-08) |
| Daily sync | `.github/workflows/sync-ecdc-data.yml` + `scripts/sync_ecdc.py` and `scripts/import_vintages.py`, 18:17 UTC |
| Library | `get_ili/get_ari/get_sari/get_data`, `get_positivity`, `get_detections`, `as_of` and `list_vintages`, `get_triangle` and `summarize_delays`, `coverage`, `list_countries`, `list_seasons`, `latest_week`, plots, cache with hourly ETag checks |
| CI | `.github/workflows/ci.yml`: ruff, mypy, pytest on Python 3.10–3.12, strict docs build |
| Docs | https://pyerviss.readthedocs.io (Sphinx, `docs/`), rebuilt on every push to `main` |
| Releases | `.github/workflows/publish.yml`: a GitHub release `vX.Y.Z` publishes to PyPI (trusted publishing) |

## Next

### Documentation on Read the Docs
- [x] Tool: Sphinx + MyST (Markdown pages) + Furo theme; API reference from the
      Google-style docstrings (autodoc + napoleon)
- [x] Pages: installation and quickstart; querying (countries, weeks, seasons, age groups);
      output format; **units** (per-country table, Slovakia ICU note,
      comparability caveat); data sources, sync and history (ECDC, RespiCast import,
      retained rows); caching and offline use; API reference generated from docstrings;
      disclaimer
- [x] `.readthedocs.yaml` and a `docs` optional dependency group
- [x] Build the docs in CI (fail on warnings) so they can't silently break
- [x] Docs link and badges in the README; `Documentation` URL in `pyproject.toml`
- [x] Import the project on readthedocs.org
- [x] Release 0.1.1 so the PyPI page shows the Documentation link
- [ ] Read the Docs: rebuild "stable" (now v0.1.1) and deactivate the v0.1.0 version,
      whose tag predates `.readthedocs.yaml` and fails with "missing configuration file"

### Maintenance
- [x] Confirm the daily sync works on GitHub: a manual run (2026-10-02) found new ECDC
      data and the bot committed it to `main`; the schedule fires, but late (the
      2026-10-02 18:17 UTC slot ran at 22:10 UTC). GitHub delays scheduled runs under
      load; the data is still updated daily
- [x] Single-source the version: `pyproject.toml` only; `__version__` is read from the
      installed package metadata
- [x] Add a `CHANGELOG.md` (Keep a Changelog); use it for release notes
- [ ] Test on Python 3.13 in CI and add the classifier
- [ ] Delete merged branches on GitHub

### Later
- [x] Influenza subtypes (A(H1)pdm09, A(H3), B/Victoria...) and RSV-A/B:
      `get_detections(level="type" | "subtype")`, with shares of the week's detections
- [ ] Other ERVISS datasets: non-sentinel severity (hospital/ICU admissions, deaths),
      non-sentinel tests and detections. Variants and sequencing are partly sourced from
      GISAID, whose terms restrict redistribution: check before mirroring
- [x] Minimal plotting layer: `add_season_week`, `add_positivity_ci` and a matplotlib
      `plot_seasons` (optional `pyerviss[plot]` extra) with highlights, confidence bands
      and `facet="country"`/`"age"`. Figures in the docs: `scripts/make_doc_figures.py`
- [ ] ILI+ (ILI × positivity) as a data function; would plot with `plot_seasons` as is
- [x] Past releases: `as_of=` on the query functions and `list_vintages`, from the record
      of ECDC's releases in `data/vintages/`
- [x] Reporting delays: `get_triangle`, `summarize_delays`, `plot_triangle` and
      `plot_delays`, from the same record of releases
- [ ] Optional backup: archive ECDC's raw snapshots (the four mirrored files, ~1.1 GB)
      outside the main repo, e.g. GitHub release or Zenodo. Only needed to rebuild
      `data/vintages/` if ECDC removes them

## Decisions

Recorded here so they aren't re-litigated.

- **Mirror, don't proxy:** the package downloads from this repo, not ECDC. The repo keeps
  rows ECDC later removes (cumulative merge keyed on country, week, indicator, age; ECDC
  values win on overlap).
- **Storage:** CSV in ECDC's column layout, deterministic sort and number formatting so
  git diffs show real revisions only. No data ships in the pip package.
- **Units:** a `unit` column states what each value measures. Rates are per 100,000. ECDC's per-100 series are
  multiplied by 1000 in the sync: ILI/ARI for Cyprus, Luxembourg, Malta (consultations);
  SARI for Greece, Ireland, Latvia, Luxembourg (hospital admissions). Finland ILI/ARI is
  per 100,000 consultations; Slovakia SARI counts ICU admissions only. The sync fails if a
  country's values shift by more than 100x, which signals a unit change upstream.
- **History:** ILI/ARI total-age history from 2014-W40 imported once from RespiCast's
  2024-10-11 ERVISS snapshots (`scripts/import_respicast.py`), filling gaps only; Malta
  ARI 2014–2015 (all zeros) dropped as missing data. Weeks ECDC trimmed from its rolling
  window imported once from ECDC's git history (`scripts/import_ecdc_history.py`): ILI/ARI
  by age from 2014-W40, primary care virology from 2014-W25, SARI rates and virology from
  2020-W40 (the floor: ECDC's first SARI files, 2024-11-09, already started there). Latest
  ECDC version of each row wins; only weeks before ECDC's current window, not rows ECDC
  removed within it; master wins on overlap. Greece/Latvia SARI were published per
  100,000 admissions until ECDC commit b7a19c7 (2025-10-24), so older versions aren't
  rescaled.
- **Past releases:** ECDC's releases are stored in this repo (`data/vintages/`), as changes
  only, and `as_of` no longer contacts ECDC's repository. This replaces the decision not to mirror
  its snapshots. Reason: ECDC's files can have errors (every row was repeated on
  2026-12-18), and this way each is repaired once, here, not by every installed version.
  Full copies would take ~1.1 GB; the changes take about 4 MB to download. `as_of` keeps
  ECDC's gaps, and imported history is never added to the record. Design:
  `docs/superpowers/specs/2026-12-25-vintage-store-design.md`.
- **Final values:** in the delay functions, a value counts as final 8 weeks after the week
  ended, for all data. By then 90% or more of values are within 5% of their value at 16 weeks
  or later, for every indicator checked, and one default is simpler than one per indicator.
  Numbers: `docs/delays.md`.
- **Refused releases:** the daily job fails if a release loses more than 10% of its rows,
  changes scale, or repeats rows in a way that can't be resolved. That file then gets no new
  releases until someone decides; the others continue. Compare ECDC's file with the
  previous release, run one of these, and commit `data/vintages/`:

  ```bash
  # ECDC did remove the rows
  python scripts/import_vintages.py --accept FILE DATE --reason "Why the rows are gone"
  # The file is broken
  python scripts/import_vintages.py --skip FILE DATE --reason "What is wrong with it"
  ```

  `FILE` is e.g. `ILIARIRates.csv`, `DATE` the release's date; the reason is kept in
  `releases.csv`. `--accept` only allows lost rows: for the other two problems, fix the
  importer or skip the release. If ECDC repairs a skipped file, `--accept` imports it.
- **Weeks and seasons:** `date` is the Sunday ending the ISO week (RespiCast `truth_date`);
  a season "2024/25" runs 2024-W40 to 2025-W39.
- **Output:** long format, snake_case columns `indicator, country, country_code,
  year_week, date, age, value, unit`; positivity adds `setting`, `pathogen`, `tests`,
  `detections`. ISO2 country codes, plus `EU` for ECDC's EU/EEA aggregate. `indicator` makes
  combined results (`pd.concat`) safe.
- **Releases:** record changes under "Unreleased" in `CHANGELOG.md` as they are merged.
  To release: rename "Unreleased" to the version and date, bump `version` in
  `pyproject.toml` (the only place the version is written), merge, and publish a GitHub release tagged `vX.Y.Z` with that
  section as its notes. Versions can never be re-uploaded to PyPI.
