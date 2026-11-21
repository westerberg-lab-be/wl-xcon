#!/usr/bin/env bash
# Run the display's Linux tests on a Linux host over SSH: wh-dws0, the PI's desktop (build E's
# design §9.2: "the build may install the rig software ... in its own folder on wh-dws0, and run the
# GPU's off-screen tests over SSH while the PI is logged in"; they never touch his screen).
#
#   WLX_DISPLAY_HOST=<ssh host> tools/display_remote.sh
#
# What it does, in order, stopping at the first failure and passing its exit status back:
#   1. rsyncs this worktree to $WLX_DISPLAY_HOST:~/wl-build-e/wl-xcon, leaving out the cargo build
#      output, virtual environments, caches and the git-ignored ledger;
#   2. rsyncs the wl-xtasks checkout this worktree's tests read (the link at its root, else the
#      checkout beside it, as `tests/_demo.py` looks) to ~/wl-build-e/wl-xtasks, beside it there, so
#      the pop-out's heaviest screen drawn there is the one the Mac's suite reads (build E's Task 4);
#   3. there, builds display/ (`cargo build --release --locked`, CARGO_HOME=~/wl-build-e/cargo-home,
#      so nothing lands in the host's own ~/.cargo) and runs its Rust tests (`cargo test --locked`);
#   4. runs the display tests, both kinds and wl-xtasks required:
#      WLX_REQUIRE_DISPLAY=1 WLX_REQUIRE_XTASKS=1 ~/wl-build-e/venv/bin/python -m pytest -q
#      -m "display or display_gpu".
#
# It installs nothing: ~/wl-build-e/venv (made with `pip install -e ".[dev,contract,console]"`), the
# Rust toolchain and the copy of wl-preproc beside it are the host's already (build E's Task 1,
# Step 2). Nothing runs as a service there.
set -euo pipefail

if [[ -z "${WLX_DISPLAY_HOST:-}" ]]; then
  echo "display_remote.sh: WLX_DISPLAY_HOST is not set; set it to the Linux host that runs the display tests (wh-dws0)" >&2
  exit 2
fi

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Relative to the remote home directory, as rsync and ssh both take a remote path.
remote="wl-build-e/wl-xcon"

ssh -o BatchMode=yes "$WLX_DISPLAY_HOST" mkdir -p "$remote"
rsync -a --delete \
  --exclude '/display/target/' \
  --exclude '/tools/spike_vulkan/*/target/' \
  --exclude '/.venv/' --exclude '/.venv-spike/' \
  --exclude '/.superpowers/' \
  --exclude '/.git' --exclude '/.claude/' \
  --exclude '__pycache__/' --exclude '.pytest_cache/' --exclude '*.egg-info/' \
  --exclude '/wl-preproc/' --exclude '/wl-xtasks/' \
  "$here/" "$WLX_DISPLAY_HOST:$remote/"

xtasks=""
for candidate in "$here/wl-xtasks" "$here/../wl-xtasks"; do
  if [[ -f "$candidate/tasks/popout_search.py" ]]; then xtasks="$(cd "$candidate" && pwd -P)"; break; fi
done
if [[ -z "$xtasks" ]]; then
  echo "display_remote.sh: no wl-xtasks checkout holding tasks/popout_search.py at $here/wl-xtasks or beside it; the display tests need one (tests/_demo.py)" >&2
  exit 2
fi
ssh -o BatchMode=yes "$WLX_DISPLAY_HOST" mkdir -p wl-build-e/wl-xtasks
rsync -a --delete --exclude '/.git' --exclude '__pycache__/' --exclude '.pytest_cache/' \
  "$xtasks/" "$WLX_DISPLAY_HOST:wl-build-e/wl-xtasks/"

# The remote script reads its paths from the remote shell, so `~` expands there.
ssh -o BatchMode=yes "$WLX_DISPLAY_HOST" bash -s <<'REMOTE'
set -euo pipefail
# A non-login shell: put rustup's proxies on the path; the registry and the build's downloads go
# to the build's own CARGO_HOME.
export PATH="$HOME/.cargo/bin:$PATH"
export CARGO_HOME=~/wl-build-e/cargo-home
cd ~/wl-build-e/wl-xcon/display
cargo build --release --locked
cargo test --locked
cd ~/wl-build-e/wl-xcon
WLX_REQUIRE_DISPLAY=1 WLX_REQUIRE_XTASKS=1 ~/wl-build-e/venv/bin/python -m pytest -q -p no:cacheprovider -m "display or display_gpu"
REMOTE
