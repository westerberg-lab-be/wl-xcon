#!/bin/bash
# One-off check (wl-xcon lab time, fact 5): what chrony's "fast"/"slow" means.
# Steps this computer's clock 0.2 s AHEAD on purpose, asks chronyd to measure at once,
# and records what `chronyc tracking` then says while chronyd slews it back.
# Run once, as root:  sudo bash ~/wl-build-e/chrony_sign_check.sh
# It writes ~/wl-build-e/chrony-sign.txt. The clock is back within about a minute.
set -u
out=/home/jakewesterberg/wl-build-e/chrony-sign.txt
{
  echo "chrony sign check, $(date -u +%FT%T.%NZ), uid $(id -u)"
  echo "--- chronyc -n tracking before"
  chronyc -n tracking
  before=$(date +%s.%N)
  ahead=$(awk -v t="$before" 'BEGIN{printf "%.6f", t+0.2}')
  date -s "@$ahead" > /dev/null && echo "--- stepped the clock 0.2 s ahead (from $before to $ahead): this computer is now FAST by construction"
  chronyc -n burst 4/4
  for i in $(seq 1 40); do
    sleep 1
    echo "--- t+${i}s $(date -u +%T.%N)"
    chronyc -n tracking | grep -E 'System time|Last offset|Leap status'
  done
  echo "--- chronyc -n tracking after"
  chronyc -n tracking
} 2>&1 | tee "$out"
chown jakewesterberg "$out" 2>/dev/null || true
