# Data sources

The script reads only local files, and opens Claude files read-only (it writes only its own analytics folder). It never calls a network service and never asks a model.

## Source priority

| Priority | Source | Provides | Label | Required |
|---|---|---|---|---|
| 1 | Claude Code session transcripts (JSON lines under the projects folder of the Claude folder, including subagent files) | Per-message token usage, model, timestamps, tool names, project working directory (hashed), branch, error flags, optional cost-state records | derived | Yes |
| 2 | Status-line ledger (optional, user appended) | Context percentage, window size, cost reported by Claude Code, lines added and removed, rate limits | reported | No |
| 3 | Hook ledger (optional, user appended) | Tool event counts | reported | No |
| 4 | Bundled list-price table | Price per million tokens per model family | estimated | Yes |

Not read in v1: OpenTelemetry output, a SQLite store, any editor extension data.

## Official versus derived

- Official numbers are the ones Claude Code reports about itself (status-line fields, cost-state records). They appear in the `vendor_reported` block, labelled reported, and are still estimates made by Claude Code.
- Everything computed from transcript usage records is derived: best effort, depends on the transcript format, and may differ from what Anthropic bills.
- `estimated_cost_usd` is derived tokens multiplied by bundled list prices. It ignores cache-write duration tiers, long-context tiers, discounts and plan limits. Models missing from the price table are left out of the cost and make the snapshot partial.

When the two differ, show both and name each source. Never replace one with the other.

## How records are counted

- Tokens come from the last record per message key; a message split over several lines is counted once.
- Tool calls are the union of tool-use ids across the records of one message.
- Records for synthetic models are ignored.
- Subagent runs are distinct agent ids among sidechain records.
- Sessions are distinct session ids with at least one token record.
- Ledger values are cumulative per session: the latest line wins, lines are never summed. Hook tool counts are kept separate and never added to transcript tool counts.
- Unknown record types: only the sanitized type label and a count are kept.

## Adapter and drift

The transcript format is not a public contract. The script records an adapter name in `source_provenance` (transcript_adapter). An unknown format is parsed best effort, `completeness` becomes partial, and a note says so.

## Where files live

The script finds the Claude folder in the home directory unless `--claude-dir` is given. It writes only inside an analytics subfolder there: an index, the snapshot, the dashboard, a counts-only run log and a config file. The exact file names are printed by the script. If the default Claude folder does not exist, the script exits 0 with an empty-state note.
