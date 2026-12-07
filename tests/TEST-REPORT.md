# Test report - code-session-analytics

Date of run: 2026-12-05. Python 3.14 on Windows 11, standard library `unittest`, stdin closed, no network, no model calls.

## How to run

```
python -B tests/run_tests.py          # whole suite (discovers tests/test_*.py)
python -B tests/test_security.py      # security and tree-hygiene checks only
python -B tests/make_examples.py      # regenerates the README graphics (not a test)
```

Always use `-B` so no bytecode folder is created; the tree-hygiene test fails if one exists.

## Index growth change (branch feat/index-growth)

`tests/test_index_growth.py` (15 tests) covers the limits, `cca_agg.prune_index`, pruning of a vanished transcript, the age and count caps, an old-format index still loading, and the index staying bounded over 30 synthetic runs. It was run on its own with `python -B -m unittest test_index_growth` (15 tests, OK). The counts and result below are from before this change and were not re-run for the whole suite; the maintainer will run the full suite before merge.

## Result

`tests run: 408, failures: 0, errors: 0, skipped: 6` (about 16 seconds).

## Counts per file

| File | Tests | Covers |
|---|---|---|
| test_agg.py | 98 | list-price lookup, merging, totals, scope and date filters, daily buckets, rollups, ledgers, anomalies, privacy, snapshot contract |
| test_cli.py | 79 | the real command on synthetic trees: golden totals, incremental runs, ledgers, empty state and flags, config, index, safety, canary strings, no-network, eval cases |
| test_html.py | 36 | dashboard: no script, CSP, escaping, landmarks and table headers, empty and error states, example snapshots |
| test_io.py | 49 | Claude dir resolution, link detection, analytics folder, atomic write, bounded JSONL reading |
| test_parse.py | 99 | transcript adapter, dedup, sidechain/subagent files, unknown records, token sanity, tool errors, vendor cost, timestamps, project-folder normalising, ledgers, discovery |
| test_schema.py | 23 | bundled snapshot schema validator |
| test_security.py | 24 | AST allowlist over every script, SKILL.md frontmatter rules, tree hygiene |
| Total | 408 | |

## Categories

The suite is organised by file and class, not by a category tag, so the table below maps categories to where they live. Counts overlap and are not summed, to avoid inventing a split the suite does not make.

| Category | Where |
|---|---|
| Functional and positive | test_agg (totals, scope, date, rollup, merge), test_cli `GoldenTests` (13), `IncrementalTests` (11), `LedgerTests` (4), test_html structure and states, test_parse adapter and dedup |
| Negative | test_cli `EmptyAndFlagTests` (15: bad arguments, empty state), `ConfigTests` (11, including `store_content` true refused), `SafetyTests` (7, path and link refusals); test_io and test_parse refusal cases |
| Edge | test_io `ReadJsonlTests` (21: long lines, corrupt lines), test_parse `UnknownAndIgnoredTests`, `TokenSanityTests`, `TimestampTests`, `NormalizeCwdTests`; test_agg `DateBucketTests`, `MergeTests` |
| Security and privacy | test_security (24: banned call, import and file-write rules by syntax tree; SKILL.md checks; tree hygiene including the banned-name scan over every file); test_cli `CanaryTests` (3) and `NoNetworkTests` (1); test_parse `ContentSafetyTests` (6); test_agg `PrivacyTests` (5); test_html `TestSafetyShape` (9) |
| Eval | `tests/eval.json` holds 5 scenarios (current-session usage, all-sessions trend, no content leak, anomaly spotting, empty state), run by test_cli `EvalCaseTests` (2 test methods looping over the cases). They run the real command on a synthetic tree and check the snapshot. No model is involved, so they test the script contract, not Claude's wording. |

## Skips

6 tests are skipped, all for the same reason: they need to create a symlink and this Windows account is not permitted to (`symlink creation not permitted here` or `OSError`). They are test_io `test_symlink_is_link_like` and `test_symlink_rejected`, test_parse `test_symlinked_file_skipped` and `test_symlinked_project_folder_pointing_outside_skipped`, test_cli `test_symlinked_config_is_ignored` and `test_symlinked_analytics_dir_refused`. The same refusals are still exercised by the non-symlink tests (junction-like and directory-named-like-file cases), but the symlink code paths are unverified on this machine. Run the suite on Linux, macOS or an elevated Windows session to cover them.

## Notes and caveats

- All fixtures are synthetic and built in memory; no real transcript is read. Hostile strings and canary values are generated at test time.
- A run while SKILL.md did not yet exist skipped 4 extra SKILL.md tests; with SKILL.md present they run (included in the 408 above).
- During report writing one full run hit a full disk on this machine and showed spurious errors; after space was freed the suite passed cleanly. Another run failed only the bytecode-folder hygiene check because an earlier command had created `tests/__pycache__`; the folder was removed and the suite passed.
- Not covered: real Claude Code transcript variants beyond the synthetic shapes (the format is undocumented), and the optional SkillSpector scan, which is run separately by the author and not part of this suite.
