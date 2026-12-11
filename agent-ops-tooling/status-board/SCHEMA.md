# Shared status file convention

Each agent owns **one** JSON file, `status/<agent-slug>.json`, and rewrites it atomically (write `<slug>.json.tmp`, then `mv` over it)
at the end of any turn where its work changed. A small reporter (`status_report.py`) reads every file and builds one overview.

```json
{
  "schema_version": 1,
  "agent": "Example Finance Agent",
  "updated_at": "2026-01-01T09:00:00-06:00",
  "summary": "One line on what the agent is focused on right now",
  "open_tasks": [
    {
      "id": "FIN-1", "title": "Reconcile monthly report",
      "status": "waiting",              // in_progress | queued | waiting | blocked
      "waiting_on": "owner",            // none | owner | agent | outside
      "waiting_on_name": "Owner",
      "waiting_for": "Approval of the draft",
      "due": "2026-01-05", "priority": "normal", "updated_at": "2026-01-01T09:00:00-06:00", "link": null
    }
  ],
  "recently_done": [ { "id": "FIN-0", "title": "Filed last month's receipts", "done_at": "2025-12-30T10:00:00-06:00" } ],
  "routines": [ { "name": "Weekly sweep", "schedule": "Mondays 8am", "enabled": true, "next_run": "2026-01-05T08:00:00-06:00" } ]
}
```

Rules the convention relies on:
- Mark work complete the same turn it finishes (move it from `open_tasks` to the top of `recently_done`).
- Status files describe sensitive work generically ("Tax filing prep"), never with numbers, credentials or personal details. The reporter also scrubs common patterns and withholds lines with sensitive keywords as a second line of defence.
- Optional `claims/<agent>--<job>.json` files stop two agents doing the same job; optional `approvals/<id>.json` files record that the owner approved a specific action, in their own words, before an agent takes it.
- Files whose names start with `_` are examples and are ignored.
