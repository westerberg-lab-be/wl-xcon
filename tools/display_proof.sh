#!/usr/bin/env bash
# Build E, Task 10, Step 3: the desktop proof, on wh-dws0 with the desktop logged out, right after
# first light (tools/display_first_light.sh) in the same sitting (display/RUN-ME.txt says what the
# PI does and sees). Two runs of tools/display_proof.py, each starting `wlx-display direct` itself
# and playing the pop-out through taskd.Session on it until at least 1200 frames: the first paced by
# present timing (the proof: PASS only with no late frame and at least 99.9% of frames' work inside
# 4.17 ms), the second with --no-present-timing (reported: its late count and its warning, no pass
# mark). Everything goes into ~/wl-build-e/proof/<UTC time>/, with a sha256 of each file.
#
#   bash ~/wl-build-e/wl-xcon/tools/display_proof.sh
#   WLX_PROOF_COMMIT=<the commit rsynced there> bash ~/wl-build-e/wl-xcon/tools/display_proof.sh
#
# Run over SSH by the controller, or typed at the text console by the PI where SSH cannot take the
# output. It installs nothing and needs no sudo. Each run stops the display itself once its frames
# are in (about 15 s); the display ends by itself at `--seconds 60` whatever happens, and direct's
# watchdog ends the process 15 s after that; Ctrl+C stops it at once, and the kernel gives the output
# back when the program ends. WLX_PROOF_COMMIT, where given, is written into each run's run.json
# (wh-dws0's copy has no .git).
#
# WLX_PROOF_DISPLAY (default "direct"), WLX_PROOF_NO_TIMING (default "--no-present-timing"),
# WLX_PROOF_PATCH_PX (default: the rig file's) and WLX_PROOF_OUT exist so the script itself can be
# exercised off-screen ("offscreen --paced 120", "", 100 and a scratch folder), never to change what
# Step 3 runs. A run on anything but direct goes into a folder named "...-rehearsal", and its summary
# says "NOT THE PROOF".
set -uo pipefail

build=~/wl-build-e/wl-xcon
py=~/wl-build-e/venv/bin/python
display_args=${WLX_PROOF_DISPLAY:-direct}
no_timing=${WLX_PROOF_NO_TIMING---no-present-timing}
patch=()
[[ -n "${WLX_PROOF_PATCH_PX:-}" ]] && patch=(--patch-px "$WLX_PROOF_PATCH_PX")
out=${WLX_PROOF_OUT:-$HOME/wl-build-e/proof}/$(date -u +%Y%m%dT%H%M%SZ)
suffix=""
[[ "$display_args" == direct ]] || suffix="-rehearsal"
mkdir -p "$out"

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
  "$py" "$build/tools/display_proof.py" --rig "$build/tools/display_proof_rig.py" --refreshes 1200 \
    --out "$folder" --display "$display_args" "${flags[@]}" "${patch[@]}" --seconds 60 \
    --path /dev/shm/wlx-display-proof >"$folder.out" 2>"$folder.err"
  code=$?
  echo "display proof: $label: exit $code"
  [[ -f "$folder/summary.txt" ]] && head -2 "$folder/summary.txt"
  [[ $code -eq 0 ]] || { status=1; tail -5 "$folder.err"; }
  sleep 2
done
(cd "$out" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
echo "display proof: results in $out"
exit $status
