# Snapshot contract (schema 1.0.0)

The machine-readable schema is `schemas/analytics_snapshot.schema.json`. Consumers must ignore unknown keys. Ratios and USD values are rounded to 2 decimals at output. A null means unavailable, never zero.

## Top level

| Key | Type | Notes |
|---|---|---|
| schema_version | string | Always "1.0.0" in v1. |
| generated_at | string | UTC time of the run. |
| scope | string | current, project or all. |
| filters | object | project (id and label, or null), session, date_from, date_to, model. Never a path. |
| source_provenance | object | transcript, status_line, hooks, otel (booleans), transcript_adapter, completeness (complete or partial). |
| totals | object | See below. |
| current_session | object or null | Only for scope current or an explicit session. |
| series | array | Flat rows per date, project and model. |
| model_totals | object | Per model: input, output, cache_read, cache_creation, estimated_cost_usd. |
| tool_counts | object | Tool name to call count. Sums to totals.tool_calls. |
| vendor_reported | object or null | Claude Code reported values, latest per session, summed across sessions. |
| hook_tool_counts | object or null | Tool name to event count from the optional hook ledger. Labelled reported; never added to tool_counts. |
| unknown_record_types | object | Label to count. |
| parse_errors | integer | Lines that could not be parsed. |
| anomalies | array | Items with session_id, project_id, kind, value, threshold. |
| labels | object | tokens, cost, vendor_reported, hook_tool_counts: each estimated, derived or reported (hook_tool_counts is reported). |
| notes | array | Plain sentences about gaps and limits. Always quote them when completeness is partial. |

## totals

| Field | Label | Definition |
|---|---|---|
| sessions | derived | Distinct sessions with at least one token record. |
| input_tokens, output_tokens | derived | Sum over counted messages. |
| cache_read_tokens, cache_creation_tokens | derived | Sum over counted messages. |
| cache_hit_ratio | derived | cache_read divided by (cache_read + input); null when both are 0. |
| estimated_cost_usd | estimated | Tokens times list price. Null when no record has a price. Otherwise it covers priced models only; unpriced models are left out, completeness is partial and a note names them. |
| estimated_cost_basis | text | States the basis, for example client-side list price. |
| tool_calls | derived | Distinct tool-use ids. |
| subagent_runs | derived | Distinct agent ids among sidechain records. |
| errors | derived | Distinct tool results flagged as errors. |
| active_time_seconds, lines_added, lines_removed, tool_rejections, compactions | n/a | Null in v1 (lines and duration appear in vendor_reported when a ledger exists). |

## current_session

Fields: session_id, project_id, project_label, branch, model, started_at, last_at, token fields, cache_hit_ratio, estimated_cost_usd, tool_calls, errors, subagent_runs, context_used_pct, context_window_size. The last two come from the status-line ledger and are null without it.

## series

One flat row per date, project and model: date (may be null, sorted last), project_id, project_label, model, sessions, token fields, estimated_cost_usd. The sessions value counts distinct sessions in that row and is not additive across rows; rows do not have to add up to totals exactly when filters or null dates apply.

## anomalies

| kind | Rule (per session) |
|---|---|
| cost | Cost at or above the 90th percentile (nearest rank) of at least 5 sessions with a cost. |
| cache | cache_hit_ratio below 0.30 with at least 50000 prompt tokens (input + cache_read + cache_creation). |
| tool_errors | errors divided by tool_calls at least 0.25 with at least 20 tool calls. |

These are prompts for a closer look, not defects.

## Consumer guidance

- Always show the label next to a number when the audience may mistake it for a bill.
- Do not compute your own cost from tokens; use the estimated field or say it is unavailable.
- Check completeness and notes before presenting totals as final.
- Use project_label for display and project_id for grouping. Neither is a path.
- Dates are UTC.
