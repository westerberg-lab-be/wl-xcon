#!/usr/bin/env bash
# Build E, Task 10, Step 3: the desktop proof, on wh-dws0 with the desktop logged out, right after
# first light (tools/display_first_light.sh) in the same sitting (display/RUN-ME.txt says what the
# PI does and sees). Two runs of tools/display_proof.py, each starting `wlx-display direct` itself
# and playing the pop-out through taskd.Session on it until at least 7200 frames (60 s at 120 Hz:
# the PI, 2026-11-24, "At least 60 seconds"): the first paced by present timing (the proof: PASS
# only with no late frame and at least 99.9% of frames' work inside 4.17 ms, and the GPU's graphics
# clock held at its lock the whole session), the second with --no-present-timing (reported: its
# late count and its warning, no pass mark). Everything goes into ~/wl-build-e/proof/<UTC time>/,
# with a sha256 of each file.
#
# The clocks (the PI, 2026-11-24, "Lock the clocks"): before this script, the PI types
# `sudo nvidia-smi -lgc 2715,2715` at the text console, and `sudo nvidia-smi -rgc` after it
# (display/RUN-ME.txt); this script never sets a clock and needs no sudo. It names that lock to the
# tool (--clock-lock), which samples the clocks read-only beside each run; a run whose graphics clock
# left the lock is "not a valid proof, whatever its numbers". It reads the clock once before the
# runs and says so if it is not at the lock (a warning, not a stop: the summary decides).
#
#   bash ~/wl-build-e/wl-xcon/tools/display_proof.sh
#   WLX_PROOF_COMMIT=<the commit rsynced there> bash ~/wl-build-e/wl-xcon/tools/display_proof.sh
#
# Run over SSH by the controller, or typed at the text console by the PI where SSH cannot take the
# output. It installs nothing and needs no sudo. Each run stops the display itself once its frames
# are in (about 70 s); the display ends by itself at `--seconds 150` whatever happens, and direct's
# watchdog ends the process 15 s after that; Ctrl+C stops it at once, and the kernel gives the output
# back when the program ends. WLX_PROOF_COMMIT, where given, is written into each run's run.json
# (wh-dws0's copy has no .git).
#
# The tool is stopped by its own PID however this script ends (Ctrl+C, SIGTERM, SIGHUP: a trap sends
# it SIGTERM, never a pattern, pitfall P36), and it stops its display and its nvidia-smi sampler
# itself (tools/display_proof.py: its `finally`, and on Linux the kernel's PR_SET_PDEATHSIG for a tool
# killed outright). A run whose display dies ends at once as "the display process exited (exit N):
# ...; no proof", the first line of its summary.txt (XC-574).
#
# WLX_PROOF_DISPLAY (default "direct"), WLX_PROOF_NO_TIMING (default "--no-present-timing"),
# WLX_PROOF_PATCH_PX (default: the rig file's) and WLX_PROOF_OUT exist so the script itself can be
# exercised off-screen ("offscreen --paced 120", "", 100 and a scratch folder), never to change what
# Step 3 runs, and so do WLX_PROOF_BUILD and WLX_PROOF_PY (this repository and its Python, for its
# tests: tests/test_display_proof_tool.py); WLX_PROOF_CLOCK_LOCK (default 2715,2715) is the lock the PI typed, in MHz. A run on
# anything but direct goes into a folder named "...-rehearsal", and its summary says "NOT THE PROOF".
set -uo pipefail

build=${WLX_PROOF_BUILD:-~/wl-build-e/wl-xcon}
py=${WLX_PROOF_PY:-~/wl-build-e/venv/bin/python}
display_args=${WLX_PROOF_DISPLAY:-direct}
no_timing=${WLX_PROOF_NO_TIMING---no-present-timing}
patch=()
[[ -n "${WLX_PROOF_PATCH_PX:-}" ]] && patch=(--patch-px "$WLX_PROOF_PATCH_PX")
lock=${WLX_PROOF_CLOCK_LOCK:-2715,2715}
out=${WLX_PROOF_OUT:-$HOME/wl-build-e/proof}/$(date -u +%Y%m%dT%H%M%SZ)
suffix=""
[[ "$display_args" == direct ]] || suffix="-rehearsal"
mkdir -p "$out"

# The clock now, read-only: at the lock if `sudo nvidia-smi -lgc` was typed (the tool decides from
# its own samples during each run; this line only saves a sitting).
now=$(nvidia-smi --query-gpu=pstate,clocks.gr --format=csv,noheader,nounits 2>/dev/null | head -1)
echo "display proof: the GPU now: ${now:-not read} (pstate, graphics MHz); the lock named: $lock MHz"
graphics=${now##*, }
if [[ ! "$graphics" =~ ^[0-9]+$ ]] || (( graphics < ${lock%%,*} || graphics > ${lock##*,} )); then
  echo "display proof: WARNING: the graphics clock is not at the lock $lock: type"
  echo "  sudo nvidia-smi -lgc $lock"
  echo "first, or these runs are no valid proof (each summary will say so)"
fi

tool=""
stop_tool() {
  if [[ -n "$tool" ]] && kill -0 "$tool" 2>/dev/null; then kill -TERM "$tool"; wait "$tool"; fi
}
trap 'stop_tool; exit 130' INT
trap 'stop_tool; exit 143' TERM
trap 'stop_tool; exit 129' HUP

status=0
for run in present-timing no-present-timing; do
  flags=()
  label=$run
  if [[ "$run" == no-present-timing ]]; then
    # Exercised off-screen with WLX_PROOF_NO_TIMING="", the second run is the first again.
    if [[ -n "$no_timing" ]]; then flags=("$no_timing"); else label=present-timing-again; fi
  fi
  folder="$out/proof-120hz-$label$suffix"
  echo "display proof: $label: wlx-display $display_args ${flags[*]}"
  "$py" "$build/tools/display_proof.py" --rig "$build/tools/display_proof_rig.py" --refreshes 7200 \
    --clock-lock "$lock" --out "$folder" --display "$display_args" "${flags[@]}" "${patch[@]}" \
    --seconds 150 --path /dev/shm/wlx-display-proof >"$folder.out" 2>"$folder.err" &
  tool=$!
  wait "$tool"
  code=$?
  tool=""
  echo "display proof: $label: exit $code"
  [[ -f "$folder/summary.txt" ]] && head -3 "$folder/summary.txt"
  [[ $code -eq 0 ]] || { status=1; tail -5 "$folder.err"; }
  sleep 2
done
(cd "$out" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
echo "display proof: results in $out"
exit $status
