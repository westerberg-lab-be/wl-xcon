# The two files the data pipeline waits for: `session_manifest.yaml` and `xcon/DONE`

2026-12-13. Closes XC-356. The contract is wl-xpreproc's (`contracts/manifest.py`, `done.py`, `ingest/`, read at
`2bf19f91`); this is our side of it. The code is `wl_xcon/handoff.py`.

| | `session_manifest.yaml` | `xcon/DONE` |
|---|---|---|
| says | "this folder is a session, and these systems record it" | "the rig's record is whole, and this is each file" |
| written by | `wlx taskd`, as a session opens (`Service._route`, once `_open` has returned) | `wlx taskd`, after a session has closed (`Service._hand_over`) |
| from | `config.json`'s new `manifest` key, written at the open, so it can be made again from the record alone | the files in `xcon/`, each read once |
| written how | whole: a temporary name, flushed, then renamed | the same, and only if no file changed while they were read |

**The manifest.** `subject` is `animals.animal_id(<folder>)`; `started_at` the session's opening, with its zone;
`started_at_source` `behavioral_control`; `expects_rig_record` true; `rig` the rig file's new `name`, empty until one is
given, which wl-xpreproc reads as "no rig to carry a lag from"; `stimulus_calibration_id` the measured calibration's id
in `config.json`, or null on the sRGB standard, which nobody measured. It says what was so at the open: a resume on
another calibration leaves it.

**`expected_systems`.** The rig file says which of the pipeline's systems the rig has (`Rig.systems`) and which start
ticked (`Rig.systems_ticked`, the sync box by default: the PI, 2026-10-18). The New session dialog shows the rig's as
ticks. A name outside wl-xpreproc's `SYSTEMS`, `xeyes` among them until its reader is there, is refused as the rig file
loads and at the open. A simulated sync box starts unticked, since it records nothing. **Where the box itself replaces
the person's tick**: `Service._systems_ticked`, from XC-460's client (XC-740). A demo lists none.

**What `DONE` lists.** Every regular file under `xcon/`, except `DONE`, names starting with a dot (temporary files), and
SQLite files (the XC-288 agent's and its snapshot, rebuilt after the close: XC-357). It is written after the last row a
closed session can get: the sync box's answer to its close, in `sync_box.jsonl`. Nothing else writes into a closed
session: a mark's note is taken only while the session is open, only a stranded session is resumed, and a closed one is
not stranded. A repair by hand needs `wlx hand-over --again`.

**When.** In slices of at most 4 MiB, one to a housekeeping pass, only while no session or kiosk is open and no command
came in that pass. So a command waits for one slice at most, and a session opened meanwhile holds the rest until it
closes. Nothing is done in a run.

| Case | What happens |
|---|---|
| Ended, return recorded | `DONE` follows on the idle passes |
| Ended, return not yet given | no `DONE`: the record is still open |
| Stopped in mid-course (a crash, Ctrl-C) | the manifest, and no `DONE` |
| Resumed | goes on without one; `DONE` when it closes. A missing manifest is written |
| Stranded, then its return recorded | `Service._ended`, not listed, compares the unclosed sessions before and after the listed `_close_stranded`; one that left is closed, and gets its `DONE` as any other. `_close_stranded` is unchanged |
| A write fails | said on the console with what to do. The end, the open and the run stand. Tried again when the service next starts, or by `wlx hand-over <folder>` |
| The service stops before `DONE` is written | found at its next start (`handoff.owed`) |
| A demo | both files, no systems. Its own id, `demo-…`, is not one wl-xpreproc accepts, so a demo meant for the pipeline is given one that is: `wlx demo --session-id 2026-12-13_00` or the dialog's id. The sync box never gives `00` |
| A kiosk | neither file. The open form says that the pipeline cannot take it in yet (XC-678) |
| `wlx run` | neither: simulators only, and nothing in its record says so. Nor a session opened before this, which has no `manifest` key |

**BLAKE3** is the `blake3` package, wl-xpreproc's own, imported only as `DONE` is written: a rig without it still starts,
and says so when a session closes.
