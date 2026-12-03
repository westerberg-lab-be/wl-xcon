# The sign of chrony's "fast" and "slow", on wh-dws0

> **One host, one run: what chronyc printed while the clock was set ahead on purpose.** This
> settles fact 5 of `hostclock`'s five UNVERIFIED facts (lab-time spec §3.4, closes XC-608).

## What was done

On 2026-12-03 the PI ran `chrony_sign_check.sh` (beside this file, in
`2026-12-03-chrony-sign/`) once on wh-dws0 (Fedora, chronyd, pool `2.fedora.pool.ntp.org`,
`makestep 1.0 3`, `rtcsync`). The script:

1. printed `chronyc -n tracking`;
2. stepped the system clock 0.2 s ahead with `date -s`, so the computer was fast by construction;
3. ran `chronyc -n burst 4/4`, asking chronyd to measure at once;
4. recorded `System time`, `Last offset` and `Leap status` from `chronyc -n tracking` once a second
   for 40 s, then the full report again.

The raw output is `2026-12-03-chrony-sign/chrony-sign.txt`, unedited.

## Who ran it, and why it needed root

The PI ran it as root (`uid 0`, the first line of the output). Setting the clock with `date -s` is
a privileged act; an unprivileged user cannot do it, and this is why the earlier read-only runs
(`2026-12-03-lab-time.md`) could not settle the sign.

## What it disturbed

The clock was stepped 0.2 s ahead and chronyd brought it back within about 10 s (the rows below).
After that the host read "0.000008 seconds slow" and kept it to the end of the 40 s. Nothing else
on the host was touched.

## What the rows show

- **Before the step:** `System time` 0.000054836 s fast, `Last offset` -0.000038181 s.
- **t+1 s to t+9 s, nine rows: every `System time` reads "seconds fast of NTP time"**, and every
  `Last offset` is positive (the first, +0.103798203 s). The `System time` values run 0.1037,
  0.1034, 0.0743, 0.0081, 0.0295, 0.0236, 0.0373, 0.0232, 0.0090 s.
- **t+10 s to t+40 s:** `System time` reads "0.000008318 seconds slow of NTP time", falling to
  0.000008303 s. `Last offset` stays at +0.023839369 s throughout (chrony had no newer measurement).
- **The first reading is 0.104 s, not 0.2 s.** The file does not say why. It records the step and
  the readings; it holds nothing between the `date -s` and the t+1 s row (about 1.2 s of wall
  clock: `13:27:54.9` before, `13:27:56.14` at t+1 s), so what happened to the other 0.1 s in that
  gap is not shown here.

## The conclusion

For this host and this chronyc, **"fast" in `System time` means the host clock is ahead of true
(NTP) time, and `Last offset` is positive when the local clock was ahead.** `hostclock.chrony`
reads "X seconds fast of NTP time" as +X and "slow" as -X, which agrees; no change to the code.

## What it does not say

- "Slow" as negative was not tested by a clock set behind; it is the mirror of the "fast" reading,
  and the "slow" rows from t+10 s read it with the host within 8.3 microseconds of NTP time.
- Nothing about another host, another chrony version, or a rig.
- Nothing about why the first reading was 0.104 s (above).
