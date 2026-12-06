# Composition

This skill never calls another skill. Each consumer reads the snapshot file whose name the script prints, and ignores keys it does not know. All data below is synthetic (ACME demo names).

## visual-output: series to a bar chart

Take the series rows for a project, keep date and estimated_cost_usd, and hand them to the chart skill as CSV.

```
date,estimated_cost_usd
2026-12-01,0.42
2026-12-02,1.10
2026-12-03,0.38
```

Ask for a bar chart titled "acme-demo-api estimated cost per day (USD, list price)". Rows with a null date are left out and mentioned in the caption. If several models share a date, add the rows per date first.

## drafting-structured-reports: weekly totals to a report section

Use totals for the period (set with the date flags) and the anomalies list.

```
Usage this week (estimated, derived from local transcripts)
- Sessions: 14 | Input tokens: 520k | Output tokens: 74k
- Cache hit ratio: 0.71 (derived)
- Estimated cost: 6.40 USD at list price, not a bill
- Worth a look: 1 session at or above the cost 90th percentile
```

State the completeness and quote the notes in a footnote. Never round estimated cost into a billed figure.

## triaging-production-incidents: a cost spike window

Use series dates and the started_at and last_at times of the current session (UTC) to line up a spike with an incident timeline.

```
Spike candidate: session s-demo-07, started 2026-12-03T09:12:00Z, last 2026-12-03T11:40:00Z
Cache hit ratio 0.22 (anomaly kind cache), 61 tool calls, 9 errors
```

Compare these UTC times with deploy and alert times from the incident sources. Treat a match as a lead for the responder, not as proof of cause.
