# Optional ledger formats

Two optional files add data that transcripts lack. Both are JSON lines (one JSON object per line) in the analytics folder, next to the other outputs. The script only reads them. Nothing here is set up by the skill: the user decides whether to create them, using their own status-line command or hook. Claude never edits settings, hooks or the status line.

If a ledger is missing, the script simply skips it and the related fields stay null.

## Status-line ledger

File name: statusline.jsonl. The user's own status-line command appends one line per refresh, copying the official fields it already receives. Only these fields are used; any other key is ignored.

```
{"session_id": "s-demo-01", "model": {"id": "claude-sample-1"},
 "cost": {"total_cost_usd": 0.31, "total_lines_added": 120, "total_lines_removed": 14},
 "context_window": {"used_percentage": 42.5, "context_window_size": 200000},
 "rate_limits": {"five_hour": {"used_percentage": 12.0}}}
```

(Each real line is a single line; it is wrapped here only for reading.)

Rules the script applies:

- Values are cumulative. Only the latest line per session counts; lines are never summed.
- A line without a session_id is counted as a parse error and skipped.
- Used for: context_used_pct and context_window_size in current_session, and the vendor_reported block (labelled reported).
- Rate-limit data keeps numbers only.

## Hook ledger

File name: hooks.jsonl. A user's own hook appends one line per lifecycle event. Only the event name and tool name are used.

```
{"hook_event_name": "PostToolUse", "tool_name": "Read"}
```

Rules:

- A line without hook_event_name is a parse error.
- Tool counts come from events other than PreToolUse, so one call is not counted twice.
- Hook tool counts are kept apart and are never added to the transcript tool counts.
- Do not write prompts, tool inputs or outputs into the ledger. If they are present they are ignored and never stored by the script, but the file itself would then hold content, so keep lines minimal.

## Writing a ledger safely (prose guidance for the user)

Keep each line short and valid JSON, append with a single write, and write only to the analytics folder. Test by running the indexer and checking that the snapshot shows status_line or hooks as true in the source provenance block. Remove the ledger file at any time to turn the source off, or set the matching source to false in the config.
