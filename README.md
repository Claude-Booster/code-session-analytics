# Code Session Analytics - Local Usage, Cost and Context Dashboard for Claude Code

![Code Session Analytics banner: local usage, cost and context dashboard for Claude Code](assets/banner.svg)

**See what your Claude Code sessions cost in tokens and estimated dollars, how well the cache is working and which sessions ran away, from files already on your machine. Nothing is uploaded.**

#claude-code #agent-skills #token-usage #cost-tracking #local-first #privacy #observability

`license: MIT` `deployment: local-first` `tested on Python 3.14, standard library only`

## What it does and when to use it

Agentic coding loops multiply token usage quietly. This skill reads the session transcripts Claude Code already writes to your own disk, adds up the usage numbers, and produces two files: a JSON snapshot and a single-page HTML dashboard. It never stores prompt text, never calls the network and never changes your Claude Code sessions.

Use it when you want to:

- know what the current session, one project, or all your work is costing (as an estimate);
- check whether prompt caching is paying off (cache hit ratio);
- spot a session that is far above your normal (anomaly flags on cost and cache use);
- see the model mix, tool calls and subagent runs;
- hand a clean, content-free usage summary to another skill or a report.

Do not use it when you need billing-grade numbers (use your provider's billing console), or to read what was said in a session (it deliberately keeps no content).

## Who it is for

- Developers who use Claude Code every day and want a local answer to "what did that cost me".
- Team leads who want usage and cost visibility without collecting anyone's prompts.
- Security and compliance reviewers who need a tool that is easy to audit: standard library only, no network, one output folder.

## Business value

- Cost visibility: per-day, per-project and per-session token and estimated-dollar figures, labelled as estimates.
- Cache efficiency: a cache hit ratio, so a workflow that keeps rebuilding its context shows up.
- Runaway sessions: anomaly flags highlight sessions well above the rest.
- Lower risk: the data never leaves the machine, so there is no new data-sharing agreement, vendor or exfiltration path to review.

## Quick start

```
python -B scripts/cc_analytics_index.py --scope project --project "<your-project-folder>"
```

Run it from the skill folder, or put the skill folder path in front of `scripts/`. The command prints one line of JSON and writes two files into `analytics` under your Claude Code home folder (`~/.claude` by default; use `--claude-dir` for another location). Open `dashboard.html` in any browser.

Other useful commands:

```
python -B scripts/cc_analytics_index.py --scope current --project "<your-project-folder>"
python -B scripts/cc_analytics_index.py --scope all --date-from 2026-11-01 --date-to 2026-11-30
python -B scripts/cc_analytics_index.py --scope all --model claude-sonnet-5-5 --format json
python -B scripts/cc_analytics_index.py --full --project "<your-project-folder>"
python -B scripts/cc_analytics_index.py --self-test
```

| Flag | Meaning |
|---|---|
| `--scope current\|project\|all` | Which sessions the snapshot covers (default `project`, or the `ui.default_scope` config value) |
| `--project PATH` | Working folder of the project; only compared as text with recorded folders, never opened |
| `--session ID` | Pick one session for the `current` scope |
| `--date-from`, `--date-to` | Date filters (YYYY-MM-DD) |
| `--model ID` | Only count one model; must be the exact model id as recorded in the transcripts (for example `claude-sonnet-5-5`), not a family name |
| `--claude-dir PATH` | Claude Code home folder (must exist, must not be a link) |
| `--format json\|html\|both` | Which output files to write (default `both`) |
| `--full` | Rebuild the index from the existing transcripts (normal runs are incremental) |
| `--now TIMESTAMP` | Fixed UTC time, for reproducible output in tests |
| `--self-test` | Check the bundled data files and write nothing |

Exit codes: 0 ok (an empty result is ok), 2 refused input or a failed safety guard, 3 internal error.

## Worked example (synthetic ACME data)

The test suite builds a small synthetic tree: a project `demo-api` for the made-up company ACME with two sessions (one with a subagent and one tool error), and a second project `other-app`. No real transcript is involved. Running the project scope:

```
python -B scripts/cc_analytics_index.py --scope project --project /work/demo-api --claude-dir <demo-tree>
{"ok":true,"scope":"project","snapshot":"analytics_snapshot.json","dashboard":"dashboard.html","sessions":2,"completeness":"complete","notes":3}
```

The snapshot totals for that run (values from the test fixture, using the fixture's price table of 3, 15, 0.3 and 3.75 dollars per million input, output, cache-read and cache-write tokens):

| Metric | Value | Label |
|---|---|---|
| Sessions | 2 | derived |
| Input tokens | 6,500 | derived |
| Output tokens | 1,400 | derived |
| Cache read / cache write tokens | 15,000 / 1,000 | derived |
| Cache hit ratio | 0.70 | derived |
| Tool calls / subagent runs / errors | 3 / 1 / 1 | derived |
| Estimated cost | $0.05 | estimated, list price, not billed |
| Active time, lines changed, compactions | null | not available from transcripts |

Fields the transcripts cannot supply are `null`, never a made-up zero. The snapshot also carries three notes that repeat the honest limits: cost is a list-price estimate, transcript metrics are derived and best effort, and the price table date.

## The three scopes

One run writes a dashboard that contains all three scopes, pre-rendered (the page has no script, so the scope tabs are plain anchors). The images below are synthetic examples generated by `tests/make_examples.py`.

**Current session**

![Dashboard, current session scope: cost, tokens, cache hit ratio and daily token chart for one session](assets/dashboard-current.svg)

**This project**

![Dashboard, project scope: cost, tokens, cache hit ratio and daily token chart for one project](assets/dashboard-project.svg)

**All sessions**

![Dashboard, all-sessions scope: cost, tokens, cache hit ratio and daily token chart across every project](assets/dashboard-all.svg)

How "current" is chosen: the session named by `--session`, else the session with the most recent usage record (by timestamp) whose recorded folder matches the project. `--scope project` includes every session whose recorded folder equals `--project`. `--scope all` includes everything.

## How it works

![Flow: transcripts and optional ledgers are read read-only, aggregated into a snapshot and a dashboard in the analytics folder](assets/flow.svg)

1. Find transcript files under `<claude dir>/projects` (including subagent files) and the optional ledgers `statusline.jsonl` and `hooks.jsonl` in the analytics folder.
2. Parse line by line. Count usage numbers, model names, tool names (never tool inputs) and error flags. Unknown record types are counted, not dropped; oversized or corrupt lines are skipped and counted.
3. Deduplicate repeated records of one API response so tokens are counted once, and keep a per-file high-water mark so reruns are incremental and idempotent.
4. Estimate cost from `data/prices.json` (list prices, with a date). Models missing from the table get no cost and the snapshot is marked `partial`.
5. Write `analytics_snapshot.json` and `dashboard.html` atomically. The snapshot follows `schemas/analytics_snapshot.schema.json`; consumers must ignore unknown keys.

## Privacy

![Privacy: what is read, what is stored and what never happens](assets/privacy.svg)

- Stored: counts, token totals, model names, tool names, timestamps, a short hash and the folder name of each project (optionally masked with `privacy.redact_project_names`), and branch names (length-capped).
- Not stored: prompts, responses, file contents, tool inputs or absolute paths. The tests plant canary strings in synthetic transcripts and check they never appear in any output.
- Not done: no network call, no upload, no background process, no edit of your Claude Code settings.
- `config.json` has `privacy.store_content`; if it is ever set to true the script refuses to run (exit 2).

## Limits (read these)

- Cost is a client-side estimate at list price, not what you were billed. It ignores discounts, plan allowances, 5-minute versus 1-hour cache-write pricing and long-context tiers. Models not in the price table are not priced.
- The transcript format is undocumented and can change. Every transcript figure is derived and best effort; the snapshot says so in its labels and notes. Vendor-reported cost totals, when present, are shown separately.
- The script reads your Claude Code home folder (`~/.claude/projects`, read-only). That is the whole point. Besides the transcripts it reads only its own analytics folder (config, ledgers, index) and the bundled files in `data/` and `schemas/`.
- Some metrics need data the transcripts do not hold (context percentage, active time, compactions). They are `null` unless an optional ledger supplies them.
- OpenTelemetry, a VS Code extension, SQLite storage and a refresh daemon are not in this version.
- The index is bounded: records older than 180 days or beyond the newest 50000 are pruned after each run (limits in `data/limits.json`), so totals cover that window only. See `references/privacy-and-limits.md`.
- Anomaly flags are a simple comparison against your other sessions, a prompt to look, not a verdict.

## Composition with other skills

This skill never calls another skill. Other skills can read `analytics_snapshot.json` (the contract in `schemas/analytics_snapshot.schema.json`) if the user hands it over:

- `visual-output` can read the `series` and `model_totals` blocks and draw a cost or token chart as SVG.
- `drafting-structured-reports` can read `totals`, `anomalies` and `notes` for the usage section of a status report or quarterly review.
- `triaging-production-incidents` can read `anomalies` and `series` to check whether a cost or usage spike lines up with an incident window.

## Install

Copy the folder `code-session-analytics` into your Claude Code skills directory (the `skills` folder under your Claude Code home folder). No packages are needed.

## Tests

```
python -B tests/run_tests.py
```

Run it with stdin closed or interactive; it needs no network and no model. Current result: 408 tests, 0 failures, 0 errors, 6 skipped. The skips are tests that create a symlink, which this Windows account is not permitted to do. Details and the per-file breakdown are in `tests/TEST-REPORT.md`. `python -B tests/test_security.py` runs only the security and tree-hygiene checks.

## Security and compliance

- Python standard library only; no network access, no process spawning, no dynamic code evaluation, no direct environment reads; the home folder comes from `Path.home()` (checked by an AST allowlist test over the scripts).
- Reads transcripts read-only; writes only inside the `analytics` folder (config, index, snapshot, dashboard, run log, all via temp file and atomic rename). Links and path escapes are refused.
- The dashboard has no script and no external request, carries a content security policy, and escapes every value.
- The tests contain no real transcripts; all fixtures are synthetic and built in memory.
- SkillSpector: the author runs it on this folder; a clean scan does not guarantee safety. To reproduce, install NVIDIA SkillSpector and run its static plus LLM scan against this folder, then read the report and compare the finding count yourself.
- Licence and data: MIT; no personal data is collected by the tool beyond what already sits in your own files.

## Repo layout

```
code-session-analytics/
  SKILL.md                      skill instructions for Claude
  README.md                     this file
  LICENSE                       MIT
  scripts/                      cc_analytics_index.py (CLI) plus cca_*.py helpers
  data/                         prices.json, limits.json
  schemas/                      analytics_snapshot.schema.json
  references/                   data sources, metrics, ledger format, privacy, composition
  assets/                       banner, flow, privacy and dashboard SVGs
  tests/                        run_tests.py, test_*.py, synthetic data, eval.json, TEST-REPORT.md
```

## License

MIT, copyright 2026 ACME. See `LICENSE`.
