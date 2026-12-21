# Changelog

## 0.7.0 - 2026-12-21

### Added

- `x-archive enrich`: optional, opt-in enrichment from the public FxTwitter API
  (`api.fxtwitter.com`, no account or API key required). Dry-run by default;
  `--apply` writes after a verified backup. `--only author|media|status|all`
  selects the candidate group, `--limit`, `--sleep` (default 1s), `--max-age-days`,
  `--base-url` and `--timeout` bound the run. It only fills missing fields
  (unknown author, missing media metadata, missing relations, empty text) and
  never overwrites data already captured; the original import record stays in
  `tweets.raw_json`.
- `--only status` performs a link-rot check: a `tombstone` response marks
  `tweets.status` as `deleted`/`suspended`/`private`/`blocked`/`unavailable`, a
  404 marks it `unavailable`. `stats` now reports `tweet_status` and `enriched`,
  and `doctor` counts `tweets_dead` and `enriched`.
- Schema v11: `tweets.enriched_at`, `tweets.status_checked_at` (separate from
  `last_checked_at`, which import/update stamps) and `enrich_snapshots` for
  provenance of every API response used.
- `CANDIDATE_AUDIT.md`: audit entry for `api.fxtwitter.com` (read-only, no
  credentials, one request per tweet id, privacy note).

### Tests

- `tests/test_enrich.py` covers candidate selection, fill-without-overwrite,
  media/entity merging, tombstone/404/error handling, 429 abort, limit/sleep,
  backup-before-write, response classification and the CLI dry-run.
- `tests/test_migration.py` checks the v11 columns and `enrich_snapshots`.

## 0.6.0 - 2026-12-19

### Added

- Export coverage metadata (userscript 2.6.0): the exported payload now carries
  `mode` (incremental/deep), `pages`, `completed`, `stop_reason` and
  `started_at`. `import` stores them on `import_runs` (schema v10:
  `mode`, `pages`, `completed`, `stop_reason`, `captured_started_at`),
  `inspect` reports them and warns when `completed=false`, and `doctor` warns
  when the last import run did not complete.
- `mypy` type check and `pytest-cov` coverage gate (85%) are now part of the
  dev toolchain and CI; the type errors in `db.py`/`export.py`/`cli.py` are
  fixed.

### Changed

- CI workflow: lint, format, mypy and userscript checks run in one Ubuntu job;
  pytest runs with coverage on Ubuntu + Windows; pushes to the same ref cancel
  in-progress runs (`concurrency`).

### Fixed

- `_configure_stdio` accesses `ctypes.windll` via `getattr`, so mypy passes on
  Linux as well as Windows (the first CI run failed only on the Ubuntu type
  check; `mypy --platform linux` now verifies it locally).

### Tests

- `tests/test_coverage.py` covers coverage metadata import, `inspect` and
  `doctor` warnings; `tests/test_migration.py` checks the v10 columns;
  `scripts/check-userscript.mjs` checks the new payload fields for both a
  manual stop and a completed run.

## 0.5.0 - 2026-12-19

### Fixed

- `exportData` no longer exports quoted tweets. The collector keeps quoted
  tweets only for context; the export writes primary timeline items only, and
  `oldest_id` / `newest_id` / `seenIds` are all derived from those primary
  tweets. Previously 11–17% of an export (e.g. 37/213 bookmarks, 99/575 likes
  in the 2026-11-13 files) were quoted tweets that `import` turned into
  bookmark/like entries, and a quoted tweet could become `oldest_id`.
- Bookmark folders now have their own breakpoint, seen-id list and IndexedDB
  draft key (`_folder_<id>` suffix; the root timeline keeps the legacy key), so
  exporting a folder no longer overwrites the root bookmark timeline's
  incremental state.
- The floating widget and draft restore now follow SPA route changes
  (`pushState`/`replaceState`/`popstate`) instead of only running on the first
  page load. Switching folders or leaving the bookmarks/likes page while a run
  is active stops the run.

### Added

- `x-archive clean-quoted --exports <dir> [--apply] [--backup-dir backups]`
  removes archive entries created by the quoted-tweet leak. Dry-run by default;
  `--apply` writes a backup first. Leaks are identified by rebuilding the
  primary timeline ids from the export files (a quoted tweet immediately
  follows the tweet that quotes it).
- `doctor` now reports `import_errors` and warns when a run recorded rejected
  records.

### Changed

- The widget's "captured" count shows primary tweets only, matching what the
  export will contain.

### Tests

- `scripts/check-userscript.mjs` covers quoted-tweet exclusion on export,
  `oldest_id`/`newest_id` from primary tweets, folder-scoped keys and the
  route switch.
- `tests/test_clean_quoted.py` covers dry-run/apply, cross-type protection and
  the CLI command.

## 0.4.0 - 2026-10-21

### Fixed

- Re-importing a thinner record no longer erases stored metadata. `text`,
  `author_username`, `author_name`, `author_id`, `created_at`, `url`, `lang`,
  `source` and relation ids keep their existing value when the incoming record
  has nothing to offer, and the FTS copy is rebuilt from the effective text so
  Chinese search keeps working. Media and entity rows are replaced only when
  the payload actually supplies those fields.
- The importer now rejects non-numeric tweet ids (`abc123`, synthetic ids) in
  addition to URL-shaped ones, and rejects GraphQL `User` nodes even when the
  response omits `__typename`.
- `undo --run` no longer deletes entries that another import run still owns.
  Provenance moved to the `entry_runs` table (schema v9), so undoing a run
  detaches only the entries no other run claims. Orphan detection uses
  `NOT EXISTS` instead of `NOT IN`, which silently matched nothing when a
  `tweet_id` was NULL.
- `export` no longer stops at 1000 tweets. The default is every matching row;
  `--limit` still caps it explicitly.
- Backups no longer overwrite each other when two runs start in the same
  second, and retention only rotates backups belonging to the same database.
- `doctor` resolves the backup directory from the database path instead of
  assuming a fixed `data/` layout.

### Changed

- `import` reports `duplicate_of` and writes nothing when the same payload was
  already imported, so re-running `sync.ps1` cannot create a second run or a
  second backup.

### Fixed (CI)

- The workflow triggered on `main` while the repository uses `master`, so CI
  had never run. Both branch names are now listed.

## 0.3.1 - 2026-10-21

### Fixed

- The collector only accepts numeric tweet ids. X card/URL entities carry
  id-like t.co URLs and were previously collected as empty, authorless tweets.
- `exportData` skips non-numeric ids and no longer selects one as `oldest_id`.
- The importer rejects tweet ids that look like URLs.
- `x-archive inspect` reports `non_numeric_ids` and warns when present.

### Tests

- Node fixture covers a card object with a t.co id.
- Python tests cover URL-like id rejection and the inspect warning.

## 0.3.0 - 2026-10-21

### Added

- Collector v2.3.0 captures author profile fields (`author_id`, followers, verified,
  avatar), hashtags/mentions/expanded URLs, engagement metrics, quote/reply/conversation
  ids, media dimensions/alt text/variants, `lang`, `source`, and the bookmark folder id.
- Schema v8: `users`, `tweet_entities`, `tweet_metrics`, `bookmark_folders`; tweet
  relation/lang/source/status columns; archive folder/run/read-status columns; media
  metadata columns.
- Search filters: `--author`, `--since`, `--until`, `--has-media`, `--folder`.
- `x-archive export --format json|csv|md|html` with the same filters.
- `x-archive doctor` for integrity/orphan/backup checks and `x-archive undo --run`
  for per-run rollback.
- Import records `run_id` on archive entries and stores bookmark folder metadata.

### Changed

- Search results include `media_count` and the latest `favorite_count`.
- The userscript payload includes `oldest_id`, `folder_id`, and the metadata object.
- Test suite expanded to 44 tests, including metadata landing, filters, export,
  doctor, undo, and schema v8 migration.

## 0.2.2 - 2026-10-21

### Fixed

- Starting a capture no longer clears the tweets already captured from the first
  page. Previously the first page (often 20–30 posts) was discarded, the counter
  stayed at 0 for the first ~10 screens, and the exported JSON missed the newest
  page, so the saved `newest_id` breakpoint was wrong.
- The bottom-of-timeline timeout is now 40s instead of 24s. X bookmark pagination
  can take 20–30s, so the old timeout could stop a run between pages.
- While waiting for the next page the collector no longer keeps scrolling, and the
  log says `等待下一页` rather than showing an unexplained flat count.
- Bookmark and like membership is tracked per page type, so switching between the
  History tabs cannot mix the two lists; the same post can belong to both.

### Changed

- Logs include the GraphQL endpoint name and the exported `newest`/`oldest` IDs.
- Adaptive scroll step: traverse a loaded batch quickly, slow down near the bottom.
- The scroll limit now counts actual scroll steps; waiting for the next page no longer
  consumes the configured limit.

## 0.2.1 - 2026-10-21

### Fixed

- The userscript now recognises X's History routes. `x.com/i/history` is treated as
  Bookmarks and `x.com/i/history/likes` as Likes; the legacy `/i/bookmarks` and
  `/<handle>/likes` routes still work. The Videos and Articles tabs are ignored.
- On History routes the account is read from the profile link instead of the path, so
  `history` is never mistaken for a username.

### Added

- Userscript behaviour tests cover the History routes, trailing slashes, and account
  detection.

## 0.2.0 - 2026-10-21

### Fixed

- The userscript no longer treats GraphQL `User` objects as tweets. This removes the
  empty-text, `unknown`-author, fabricated-timestamp rows that polluted earlier archives.
- Author handles are read from the current X schema (`core.user_results.result.core`),
  with a corrected fallback path.
- Media is read from `legacy.extended_entities.media` (videos and multi-image posts),
  with types preserved.
- Timestamps are normalized to ISO 8601 UTC; missing timestamps are stored as `NULL`
  instead of the export time.
- URLs are no longer fabricated as `x.com/unknown/status/...`.
- SQLite connections are closed deterministically (fixes Windows file locks after import).
- Chinese full-text search now supports arbitrary substrings and enforces adjacency;
  ASCII search supports prefix matching.
- Search validates `limit`/`offset` and supports `--type`/`--account` filters and snippets.
- PowerShell wrappers now check native exit codes, so failed setup/verify/backup runs
  no longer report success.
- `sync.ps1` keeps files with record errors and writes an error report instead of
  silently discarding them.

### Added

- Automatic schema migrations (`PRAGMA user_version`, currently v7), including an
  in-place rebuild to a contentless FTS5 index with a stable integer key, timestamp
  normalization, and removal of absolute source paths.
- Indexes on `archive_entries(tweet_id)` and `tweets(created_at)`; `busy_timeout`.
- Import metadata (`account`, `entry_type`, `exported_at`, `newest_id`, `total_tweets`,
  `source_sha256`) and an `import_errors` table with per-record reasons.
- CLI: `stats`, `prune`, `forget`, `--version`, `--offset`, `--type`, `--account`,
  `X_ARCHIVE_DB`; `backup --keep`.
- `verify` now checks foreign keys and the FTS5 index.
- Case-insensitive account handles.
- Ruff configuration, MIT license, and a Windows/Ubuntu CI workflow.
- Collector: per-account breakpoints, numeric breakpoint comparison, endpoint filtering,
  export-on-stop, 401/429 handling, background-tab pause, and an explicit export button.

### Changed

- FTS indexing uses a contentless table, reducing a 2,508-tweet archive from ~19.5 MB
  to ~14.3 MB while keeping CJK substring search.
- README and `CANDIDATE_AUDIT.md` now document the bundled collector and its constraints.
