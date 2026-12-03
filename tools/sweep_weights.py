#!/usr/bin/env python3
"""Weigh each function's mutant from full sweeps' logs, for `mutation_gate.py --by-time`.

    python3 tools/sweep_weights.py OUT_DIR LOG [LOG ...]

Each `LOG` is one `mutation-full` job's log as GitHub serves it (`gh run view RUN --job
JOB --log`, or the run's log archive): every line starts with its ISO timestamp. A
mutant's seconds are the time from the line before it -- its module's `baseline:` line,
or the mutant line before it -- to its own verdict line, so they hold its selected run,
its confirmation and any full run, which is what a shard spends on it. They are divided
by the seconds that job's map took (`map: ... built in Ns`), the same suite on the same
runner, so a weight is in map-runs and does not depend on which of GitHub's runners,
some half again as fast as others, measured it. A log with no map line (a job cancelled
before it, or one under `MAP_FROM`) gives nothing.

`OUT_DIR/observations.tsv` keeps every observation; `OUT_DIR/weights.json` holds each
function's mean over the logs that timed it, which `tools/mutation_gate.py`'s
`SWEEP_WEIGHTS` names. A function in no log is weighed by the gate at its module's
median.
"""

from __future__ import annotations

import datetime
import json
import re
import statistics
import sys
from pathlib import Path

#: A GitHub log line: its timestamp (to the microsecond; GitHub writes seven digits),
#: then the text. The first line of a downloaded log may carry a byte-order mark.
LINE = re.compile(r"^\ufeff?(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)\.(\d{6})\d*Z (.*)$")
#: `tools/mutate.py --build-map`'s line (its `build_map`), and `mutation_gate.run`'s.
MAP = re.compile(r"^map: .* built in (\d+)s")
MODULE = re.compile(r"^=== ([a-z_][a-z0-9_]*) \(--all ")
BASELINE = re.compile(r"^baseline: ")
#: `tools/mutate.py`'s verdict lines, as its `main` prints them.
VERDICT = re.compile(r"^  (?:caught|SURVIVED|SKIPPED|inert|TIMED OUT)\s+(\S+)")


def observations(text: str) -> tuple[int | None, list[tuple[str, float]]]:
    """One log's map seconds and `[("module.function", seconds), ...]` in log order."""
    map_seconds: int | None = None
    module: str | None = None
    since: datetime.datetime | None = None
    seen: list[tuple[str, float]] = []
    for raw in text.splitlines():
        line = LINE.match(raw)
        if line is None:
            continue
        at = datetime.datetime.fromisoformat(f"{line[1]}.{line[2]}")
        said = line[3]
        if found := MAP.match(said):
            map_seconds = int(found[1])
        elif found := MODULE.match(said):
            module = found[1]
        elif BASELINE.match(said):
            since = at
        elif (found := VERDICT.match(said)) and module is not None and since is not None:
            seen.append((f"{module}.{found[1]}", (at - since).total_seconds()))
            since = at
    return map_seconds, seen


def weigh(logs: list[Path]) -> tuple[list[tuple[str, int, str, float]], dict[str, float]]:
    """Every observation `(log, map seconds, function, seconds)`, and each function's mean
    weight in map-runs over the logs that timed it."""
    rows: list[tuple[str, int, str, float]] = []
    runs: dict[str, list[float]] = {}
    for log in logs:
        map_seconds, seen = observations(log.read_text(encoding="utf-8", errors="replace"))
        if not map_seconds:
            continue
        for name, seconds in seen:
            rows.append((f"{log.parent.name}/{log.name}", map_seconds, name, seconds))
            runs.setdefault(name, []).append(seconds / map_seconds)
    return rows, {name: round(statistics.mean(each), 4) for name, each in sorted(runs.items())}


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        raise SystemExit("usage: sweep_weights.py OUT_DIR LOG [LOG ...]")
    out, logs = Path(argv[0]), sorted(Path(arg) for arg in argv[1:])
    rows, weights = weigh(logs)
    if not weights:
        raise SystemExit("no log gave a map and a timed mutant; nothing written")
    out.mkdir(parents=True, exist_ok=True)
    (out / "observations.tsv").write_text(
        "log\tmap_seconds\tfunction\tseconds\n"
        + "".join(f"{log}\t{m}\t{name}\t{seconds:.1f}\n" for log, m, name, seconds in rows),
        encoding="utf-8",
    )
    (out / "weights.json").write_text(
        json.dumps(
            {
                "script": "tools/sweep_weights.py",
                "unit": "map-runs: a mutant's seconds over its job's map seconds",
                "logs": sorted({log for log, *_ in rows}),
                "weights": weights,
            },
            indent=1,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"{len(weights)} function(s) weighed from {len(rows)} observation(s) in {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
