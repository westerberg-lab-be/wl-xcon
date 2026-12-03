#!/usr/bin/env bash
# Investigation (read-only GPU queries): one headless proof-tool run with nvidia-smi sampled at 100 ms.
# usage: run.sh NAME HZ REFRESHES [PRE_IDLE_S]
set -uo pipefail
name=$1; hz=$2; n=$3; pre=${4:-0}
base=~/wl-build-e/scratch/gpuinv/out
out=$base/$name-rehearsal
mkdir -p "$base"
rm -rf "$out"
py=~/wl-build-e/venv/bin/python
build=~/wl-build-e/wl-xcon
nvidia-smi --query-gpu=timestamp,pstate,clocks.gr,clocks.mem,power.draw,utilization.gpu,temperature.gpu,clocks.sm,pcie.link.gen.current,clocks_event_reasons.active --format=csv,nounits -lms ${SMI_MS:-100} > "$base/$name.smi.csv" &
smi=$!
sleep "$pre"
$py -c 'import time,json;print(json.dumps({"wall_ns":time.time_ns(),"mono_ns":time.monotonic_ns()}))' > "$base/$name.anchor.json"
cd "$build"
$py tools/display_proof.py --rig tools/display_proof_rig.py --refreshes "$n" --out "$out" --display "offscreen --paced $hz" --binary "${BIN:-$build/display/target/release/wlx-display}" > "$base/$name.out" 2> "$base/$name.err"
echo "exit $?" >> "$base/$name.out"
$py -c 'import time,json;print(json.dumps({"wall_ns":time.time_ns(),"mono_ns":time.monotonic_ns()}))' >> "$base/$name.anchor.json"
sleep 2
kill $smi; wait $smi 2>/dev/null
head -1 "$out/summary.txt"
