# Brief checker

A rule-based check any agent can run on a prompt or routine brief before saving it. It estimates size, flags padding and heavy schedules, and suggests shorter wording. It does not call an AI.

The numbers are a rough estimate only (about 4 characters per token). They are not a model tokenizer, and they are not real credits or billing.

## Command

```
python3 brief_checker.py [path] [--schedule '<5-field cron>'] [--json]
```

- Pass a file path, or omit the path and pipe the brief on stdin.
- `--schedule` is optional. Use a 5-field cron (`minute hour day-of-month month day-of-week`). You can prefix a timezone: `CRON_TZ=America/Chicago 0 8,12,16,20 * * *`. `@hourly`, `@daily`, and `@every 30m` are accepted and flagged as shorthand.
- `--json` prints the same result as JSON.

Examples:

```
python3 brief_checker.py brief.txt
python3 brief_checker.py brief.txt --schedule '0 8,12,16,20 * * *'
python3 brief_checker.py brief.txt --schedule 'CRON_TZ=America/Chicago 0 8 * * 1-5' --json
cat brief.txt | python3 brief_checker.py --schedule '0 8,16 * * 1-5'
```

## How to read the output

1. **Size.** Characters, words, and estimated tokens (characters ÷ 4, rounded up). Labeled as a rough estimate, not real credits or billing.
2. **Schedule** (if you passed `--schedule`). Estimated runs per week, and estimated tokens per week (brief tokens × runs). Also a rough estimate, not real credits.
3. **Flags.**
   - Long brief: warn at about 600 estimated tokens, high at about 1,500.
   - Repeated or boilerplate lines and sentences.
   - Filler phrases (`in order to`, `due to the fact that`, and similar).
   - Pasted JSON, schemas, or very long lists.
   - Schedules that run more often than every ~4 hours, on weekends, overnight (roughly 10 PM–7 AM), or that use `@hourly` / `@daily` / `@every` shorthand.
4. **Suggestions.** Named lines with a cut or rewrite, and weekday-only or fewer-run schedule alternatives when the cadence is heavy.
5. **Verdict.** One line: `OK` (no flags), `Trim` (some flags), or `Rewrite` (very long, a large pasted block, or many distinct issues).

Act on `Trim` and `Rewrite` before you save a routine. `OK` is still an estimate, not a pass on content.

## Example

An example brief (a dashboard-refresh job), checked with a four-times-a-day schedule:

```
python3 brief_checker.py brief.txt --schedule '0 8,12,16,20 * * *'
```

```
Brief checker — rough estimate, not real credits or billing

Size
  Characters: 1,732
  Words: 246
  Estimated tokens: 433  (about 4 characters per token; rough estimate, not real credits or billing)

Schedule
  0 8,12,16,20 * * *
  Estimated runs per week: 28
  Estimated tokens per week: 12,124  (brief text × runs; rough estimate, not real credits or billing)

Flags
  [warn] Schedule runs on Saturday and/or Sunday. Consider weekday-only (* * * * 1-5).

Suggestions
  1. Suggested schedule: 0 8,12,16,20 * * 1-5. Weekdays, daytime, at most every 4 hours.

Verdict: Trim
```

The brief itself is a reasonable length. The `Trim` verdict is from weekend runs. Weekday-only (`0 8,12,16,20 * * 1-5`) would be 20 runs/week instead of 28.

## Limits

- Rule-based only. It will miss some wordy phrasing and will sometimes flag similar list items as near-duplicates.
- Token counts use about 4 characters per token, not a real tokenizer, and not credits or billing.
- Run counts average a 365-day year. Unusual day-of-month plus day-of-week combos follow standard cron (those fields OR).
- The filler list is English and not exhaustive.
- Files larger than 2 MB are rejected; pass a shorter excerpt.
