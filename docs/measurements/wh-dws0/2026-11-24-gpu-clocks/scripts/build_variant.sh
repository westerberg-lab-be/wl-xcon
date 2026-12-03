#!/usr/bin/env bash
# usage: build_variant.sh NAME v1,v2  -> ~/wl-build-e/scratch/gpuinv/bin/wlx-display-NAME
set -euo pipefail
name=$1; vs=${2:-}
s=~/wl-build-e/scratch/gpuinv
rm -rf $s/display-var
rsync -a --exclude target ~/wl-build-e/wl-xcon/display/ $s/display-var/
python3 -I $s/variant.py $s/display-var "$vs"
export PATH="$HOME/.cargo/bin:$PATH" CARGO_HOME=~/wl-build-e/cargo-home CARGO_TARGET_DIR=$s/target
cd $s/display-var && cargo build --release --locked -q -p wlx-display 2>&1 | tail -5
mkdir -p $s/bin && cp $s/target/release/wlx-display $s/bin/wlx-display-$name
echo built $name
