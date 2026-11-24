"""gpu_ms of live refreshes grouped by the nvidia-smi sample (pstate, gr clock band, mem clock, pcie gen) in effect."""
import csv, json, sys, datetime as dt
from collections import defaultdict
from pathlib import Path
base = Path(sys.argv[1]); name = sys.argv[2]
run = base / f"{name}-rehearsal"
a = json.loads(open(base / f"{name}.anchor.json").readline()); off = a["wall_ns"] - a["mono_ns"]
rj = json.load(open(run / "run.json")); t0 = rj["start"]["t0_ns"]; period = rj["start"]["period_ns"]
tz = dt.timezone(dt.timedelta(hours=1))
smi = []
for r in csv.reader(open(base / f"{name}.smi.csv")):
    if r[0].startswith("timestamp"): continue
    t = dt.datetime.strptime(r[0].strip(), "%Y/%m/%d %H:%M:%S.%f").replace(tzinfo=tz)
    smi.append(((int(t.timestamp() * 1e9) - off - t0) / 1e9, [x.strip() for x in r[1:]]))
import bisect
ts = [s[0] for s in smi]
g = defaultdict(list)
for r in csv.DictReader(open(run / "refreshes.csv")):
    t = (int(r["refresh"]) - 1) * period / 1e9
    i = bisect.bisect_right(ts, t) - 1
    if i < 0 or int(r["flags"]) & 16 and False: continue
    s = smi[i][1]
    gen = s[7] if len(s) > 7 else "?"
    gr = int(s[1]); band = f"{(gr // 300) * 300}-{(gr // 300) * 300 + 299}"
    g[(s[0], s[2], gen, band)].append(int(r["gpu_ns"]) / 1e6)
print(f"{'pstate':6} {'mem':>6} {'pcie':>4} {'gr band':>10} {'n':>5} {'p50':>7} {'p99':>7} {'max':>7}")
for k in sorted(g, key=lambda k: (k[0], -int(k[1]), k[3])):
    v = sorted(g[k]); print(f"{k[0]:6} {k[1]:>6} {k[2]:>4} {k[3]:>10} {len(v):5d} {v[len(v)//2]:7.3f} {v[int(len(v)*.99)]:7.3f} {v[-1]:7.3f}")
