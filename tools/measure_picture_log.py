#!/usr/bin/env python3
"""How large a log of wl-xarcade's `kiosk-camera` grows (XC-933): bytes a picture, from logs that
program wrote, and from them a day's, a week's and 30 days' run, which `picturelog.WORK_S` is chosen
by. Sizes only, no times. A picture's line is as long as its numbers, so the longest line each file
holds is given too, and the runs' sizes are reckoned from the longest seen.

    python3 tools/measure_picture_log.py LOG.csv [LOG.csv ...] > docs/measurements/<host>/<name>.txt
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main(paths: list[str]) -> int:
    if not paths:
        print(__doc__, file=sys.stderr)
        return 2
    longest, rate = 0, 0.0
    for path in map(Path, paths):
        lines = path.read_bytes().splitlines(keepends=True)
        start = json.loads(lines[0][2:])["start"]
        rows = [len(line) for line in lines if line[:1].isdigit() and line.endswith(b"\n")]
        longest, rate = max(longest, *rows), max(rate, start["rate_hz"])
        print(f"{path.name}: {path.stat().st_size} bytes, {len(rows)} pictures at "
              f"{start['rate_hz']:g} a second, {sum(rows) / len(rows):.2f} bytes a picture, the "
              f"longest line {max(rows)}")
    for days in (1, 7, 30):
        print(f"{days} days at {rate:g} a second, {longest} bytes each: "
              f"{days * 86400 * rate * longest / 1e9:.2f} GB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
