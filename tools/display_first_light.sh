#!/usr/bin/env bash
# Build E, Task 8, Step 5: the display's first on-screen run, on wh-dws0 with the desktop logged out
# (display/RUN-ME.txt says what the PI does and sees). Two runs of `wlx-display direct --seconds 10`,
# each with the test peer (tools/display_first_light.py) streaming a gray screen and a drifting
# grating: the first paced by present timing, the second with --no-present-timing (the vblank
# counter). Everything goes into ~/wl-build-e/first-light/<UTC time>/, with a sha256 of each file.
#
#   bash ~/wl-build-e/wl-xcon/tools/display_first_light.sh
#
# Run over SSH by the controller, or typed at the text console by the PI where SSH cannot take the
# output. It installs nothing and needs no sudo. Each run ends by itself (`--seconds 10`; the
# program's watchdog ends it 27 s after its start whatever happens); Ctrl+C stops it at once, and the
# kernel gives the output back when the program ends.
#
# Its children are stopped by their own PIDs however it ends (Ctrl+C, SIGTERM, SIGHUP: a trap), never
# by a pattern (pitfall P36): the display with SIGINT, as Ctrl+C, so it releases the output, and the
# peer with SIGTERM. The peer is told the display's PID, so a display that dies before its region
# ends the wait at once, and a run that answered no tick says so ("no first light"), the display's
# stderr printed after it.
#
# WLX_FIRST_LIGHT_DISPLAY (default "direct"), WLX_FIRST_LIGHT_NO_TIMING (default
# "--no-present-timing"), WLX_FIRST_LIGHT_PATCH_PX (100) and WLX_FIRST_LIGHT_OUT exist so the script
# itself can be exercised off-screen ("offscreen --paced 120 --pixels 64,36", "", 4 and a scratch
# folder), never to change what Step 5 runs.
set -uo pipefail

build=~/wl-build-e/wl-xcon
bin="$build/display/target/release/wlx-display"
py=~/wl-build-e/venv/bin/python
display_args=${WLX_FIRST_LIGHT_DISPLAY:-direct}
no_timing=${WLX_FIRST_LIGHT_NO_TIMING---no-present-timing}
patch_px=${WLX_FIRST_LIGHT_PATCH_PX:-100}
out=${WLX_FIRST_LIGHT_OUT:-$HOME/wl-build-e/first-light}/$(date -u +%Y%m%dT%H%M%SZ)
region=/dev/shm/wlx-display-first-light
mkdir -p "$out"
[[ -x "$bin" ]] || { echo "first light: $bin is not built" >&2; exit 2; }

shown=""
peer_pid=""
stop_children() {
  if [[ -n "$peer_pid" ]] && kill -0 "$peer_pid" 2>/dev/null; then kill -TERM "$peer_pid"; wait "$peer_pid"; fi
  if [[ -n "$shown" ]] && kill -0 "$shown" 2>/dev/null; then kill -INT "$shown"; wait "$shown"; fi
  rm -f "$region"
}
trap 'stop_children; exit 130' INT
trap 'stop_children; exit 143' TERM
trap 'stop_children; exit 129' HUP

status=0
for run in timing no-timing; do
  flags=""
  [[ "$run" == no-timing ]] && flags="$no_timing"
  echo "first light: $run: $bin $display_args $flags --seconds 10 --path $region"
  # shellcheck disable=SC2086
  "$bin" $display_args $flags --seconds 10 --path "$region" >"$out/display-$run.jsonl" 2>"$out/display-$run.err" &
  shown=$!
  # The peer waits for the region (made once the output is taken), streams until the display stops
  # ticking, then copies the last reports with their first pixels.
  "$py" "$build/tools/display_first_light.py" --out "$out/peer-$run" --path "$region" --seconds 30 \
    --patch-px "$patch_px" --wait-s 20 --display-pid "$shown" >"$out/peer-$run.json" 2>"$out/peer-$run.err" &
  peer_pid=$!
  wait "$peer_pid"
  peer=$?
  peer_pid=""
  wait "$shown"
  code=$?
  shown=""
  echo "first light: $run: display exit $code, peer exit $peer"
  cat "$out/display-$run.err"
  if [[ $code -ne 0 ]]; then
    echo "first light: $run: the display process exited (exit $code): $(tail -3 "$out/display-$run.err" | tr '\n' ' ')"
  fi
  [[ $peer -eq 0 ]] || tail -3 "$out/peer-$run.err"
  [[ $code -eq 0 && $peer -eq 0 ]] || status=1
  rm -f "$region"
  sleep 2
done
(cd "$out" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
echo "first light: results in $out"
exit $status
