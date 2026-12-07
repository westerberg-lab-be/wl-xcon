# CI usage, 2026-11-29 to 2026-12-06

What the PI's CI savings of 2026-12-06 start from: where wl-xcon's GitHub Actions job-hours went in the
week before.

- **Made by:** `python3 tools/ci_usage.py westerberg-lab-be/wl-xcon 2026-11-29 2026-12-06 --markdown`, run on
  2026-12-06 (the Actions API through `gh api`). Both dates are included, in UTC, so this is eight
  calendar days; every attempt of every job counts (`filter=all`), and a skipped job counts nothing.
  A job's hours are its start to its end on the runner, not its wait in the queue.
- **Not the coordinator's 1,845 h:** that was a seven-day window counted on the same day; this one is eight days
  and includes reruns, so the totals differ and the order of the rows is what to read.
- **`sync`** is another workflow's job in the same repository; it took no measurable time.

westerberg-lab-be/wl-xcon, runs created 2026-11-29 to 2026-12-06 (UTC): 56 runs, 2,190 job-hours.

| Event | Job | Jobs | Job-hours | Share |
|---|---|---:|---:|---:|
| workflow_dispatch | mutation-full | 368 | 917.3 | 42% |
| schedule | mutation-full | 252 | 613.9 | 28% |
| push | mutation | 428 | 585.4 | 27% |
| push | test | 108 | 49.1 | 2% |
| workflow_dispatch | test | 33 | 15.2 | 1% |
| schedule | test | 21 | 8.7 | 0% |
| workflow_dispatch | sync | 4 | 0.0 | 0% |
| workflow_dispatch | nightly-plan | 11 | 0.0 | 0% |
| schedule | nightly-plan | 7 | 0.0 | 0% |
| schedule | mutation-full-passed | 6 | 0.0 | 0% |
| workflow_dispatch | mutation-full-passed | 1 | 0.0 | 0% |

| Event | Job-hours | Share |
|---|---:|---:|
| workflow_dispatch | 932.5 | 43% |
| push | 634.5 | 29% |
| schedule | 622.6 | 28% |
