"""Line up a run's per-refresh gpu_ns (refreshes.csv, by refresh index from t0) with nvidia-smi samples."""
import csv, json, sys, datetime as dt
from pathlib import Path
base = Path(sys.argv[1]); name = sys.argv[2]
run = base / f"{name}-rehearsal"
anchor = [json.loads(l) for l in open(base / f"{name}.anchor.json")][0]
off = anchor["wall_ns"] - anchor["mono_ns"]  # wall = mono + off
rj = json.load(open(run / "run.json"))
t0 = rj["start"]["t0_ns"]; period = rj["start"]["period_ns"]
tz = dt.timezone(dt.timedelta(hours=1))  # wh-dws0 local, CET
smi = []
for r in csv.reader(open(base / f"{name}.smi.csv")):
    if r[0].startswith("timestamp"): continue
    t = dt.datetime.strptime(r[0].strip(), "%Y/%m/%d %H:%M:%S.%f").replace(tzinfo=tz)
    mono = int(t.timestamp() * 1e9) - off
    smi.append(((mono - t0) / 1e9, r[1].strip(), int(r[2]), int(r[3]), float(r[4]), int(r[5])))
refs = list(csv.DictReader(open(run / "refreshes.csv")))
pts = []
for r in refs:
    t = (int(r["refresh"]) - 1) * period / 1e9   # drawn in refresh-1's second half
    pts.append((t, int(r["gpu_ns"]) / 1e6, int(r["flags"])))
def clk(t):
    best = None
    for s in smi:
        if s[0] <= t: best = s
        else: break
    return best
out = []
print(f"{'t_s':>6} {'n':>4} {'gpu p50':>8} {'gpu max':>8}  pstate gr_MHz mem_MHz W util%")
step = 0.5
t = pts[0][0]
end = pts[-1][0]
rows = []
while t <= end:
    c = [p[1] for p in pts if t <= p[0] < t + step]
    if c:
        c.sort(); s = clk(t + step / 2)
        print(f"{t:6.1f} {len(c):4d} {c[len(c)//2]:8.3f} {c[-1]:8.3f}  {s[1] if s else '-':>6} {s[2] if s else '-':>6} {s[3] if s else '-':>7} {s[4] if s else '-':>5} {s[5] if s else '-':>4}")
    t += step
# per-refresh joined file
with open(base / f"{name}.joined.csv", "w") as f:
    w = csv.writer(f); w.writerow(["t_s", "gpu_ms", "flags", "pstate", "gr_mhz", "mem_mhz", "power_w", "util"])
    for p in pts:
        s = clk(p[0]); w.writerow([f"{p[0]:.4f}", f"{p[1]:.4f}", p[2]] + (list(s[1:]) if s else ["", "", "", "", ""]))
print("smi before t0:", [(round(s[0],1), s[1], s[2]) for s in smi if s[0] < 0][-12:])
print("smi after end:", [(round(s[0],1), s[1], s[2]) for s in smi if s[0] > end][:25])
# correlation gpu_ms vs 1/gr
import statistics as st
xs = []; ys = []
for p in pts:
    s = clk(p[0])
    if s: xs.append(1 / s[2]); ys.append(p[1])
if len(xs) > 2:
    print("pearson r(gpu_ms, 1/clock):", round(st.correlation(xs, ys), 3))
