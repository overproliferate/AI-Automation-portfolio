# Agent operations tooling

Small, dependency-free tools for running many AI agents on one shared machine. Tooling only; no real status content is included.

| Folder | What it is |
|---|---|
| [`job-guard/`](job-guard/) | `heavy-run.sh` queues heavy jobs one at a time (flock), waits for free RAM, and runs them niced and pinned to spare cores. `ffmpeg-shim.sh` caps concurrent ffmpeg encodes machine-wide. `box-load-watch.sh` logs load, memory pressure and top processes every minute (fsync'd, rotating) so a freeze leaves evidence. Built after parallel video renders repeatedly froze a shared machine. |
| [`status-board/`](status-board/) | A convention for shared per-agent status JSON files ([SCHEMA.md](status-board/SCHEMA.md)) and `status_report.py`, which scrubs sensitive patterns and builds one Markdown overview (open tasks, who is waiting on whom, stale files). Example files are synthetic. |
| [`brief-checker/`](brief-checker/) | `brief_checker.py`, a rule-based linter for prompts and scheduled-job briefs: estimates size (~4 chars/token, clearly labelled as rough), flags padding, filler, pasted JSON and heavy cron schedules, and suggests shorter wording or a lighter schedule. No AI calls. |

## Stack
Bash (flock, nice, ionice, taskset) and Python standard library.

## Run
```bash
bash job-guard/heavy-run.sh -n my-job -- python3 some_heavy_script.py
python3 status-board/status_report.py --dir status-board/examples
python3 brief-checker/brief_checker.py brief.txt --schedule '0 8,12,16,20 * * 1-5'
```
`job-guard` writes logs to `./logs` next to the scripts, or `JOB_GUARD_LOG_DIR`. Linux only (uses `/proc`, `flock`, `taskset`).

## Architecture note
Coordination is deliberately file-based (status JSON, lock files, JSONL logs) so any agent in any language can take part without a server.
Writers replace files atomically (`tmp` then `mv`); the reporter treats every string as untrusted and scrubs it before it is shown.
