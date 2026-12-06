# Privacy and limits

## What is stored

Only metadata, inside one analytics folder under the Claude folder:

- Counts: tokens per message, tool-use ids and tool names, error ids, subagent ids.
- Identifiers: session id, model name, timestamps, branch name.
- A project id (first 10 hex characters of a SHA-256 of the normalised working directory) and a short label (last path component). Any folder whose parent is named users or home is labelled `home` (for example /srv/home/app), erring toward privacy.
- Run log lines with counts only.

## What is never stored

- Prompts, responses, thinking text, tool inputs or outputs, file contents, command lines.
- Raw working-directory paths or the home directory path.
- Anything read from the network: the script makes no network calls.

Transcript lines are reduced to numbers and short identifiers while parsing; the text is dropped in memory. Free-form strings are length-limited and control characters are removed.

## Pseudonymous, not anonymous

The project id is a hash of a path. It hides the path but is stable, so a person who knows candidate paths can confirm a match. Treat the analytics folder as personal data of the machine owner. Setting `redact_project_names` in the config also masks the branch (a short hex stand-in) and the label.

## Config

A config file is created on first run with these keys: sources (transcripts, statusline, hooks), store backend (json only), refresh (manual only), privacy (`store_content`, `redact_project_names`), ui (`default_scope`). `store_content` must stay false: if it is true the script refuses to run and exits 2. Values fixed in v1 are ignored with a note if changed.

## Read-only and write boundaries

Source files are opened read-only. Writes go only to the analytics folder, through a temporary file and an atomic replace. Links or junctions in place of that folder are refused. Claude Code sessions, settings, hooks and status line are never touched.

## Retention

Claude Code removes old transcripts on its own schedule (30 days by default). The index never prunes, so history stays after the source is deleted until `--full` rebuilds from the files that still exist.

## Limits

- Cost is a list-price estimate: no cache-write duration tiers, no long-context tiers, no discounts. Unpriced models are left out of the cost (null if none is priced) and make the snapshot partial.
- Transcript parsing is best effort and tied to a format Claude Code may change.
- One machine only; no team roll-up.
- A `--claude-dir` under a cloud-synced folder with placeholder files can look empty, because link-like entries are refused.
- Limits per run: at most 5000 transcript files (newest kept), 256 MiB read per file per run (the rest on the next run), 4 MiB per line, 5000 series rows.
- Null in v1: active time, tool rejections, compactions.
- Manual refresh only; no background process.

## Roadmap (not built)

Editor extension, OpenTelemetry reader, SQLite backend, shipped installers for the ledgers, retention settings.
