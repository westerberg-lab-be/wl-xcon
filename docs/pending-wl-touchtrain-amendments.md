# Amendments to wl-xarcade, wl-touchtrain until 2026-12-23

> wl-touchtrain was renamed wl-xarcade on 2026-12-23 (its `41cc115`). This file keeps its name, and the text below keeps the
> old one where it was written before that day.

Asks of wl-touchtrain, written here, in the requesting repository, for the other side to accept, amend or refuse, as
the other `pending-*-amendments.md` files are. wl-touchtrain owns the cage-side kiosk's hardware: the camera and its
face-ID service, the touch panel, the reduced sync module's carrier and the USB bridge on it (its kiosk design,
`docs/superpowers/specs/2026-12-06-wl-touchtrain-kiosk-design.md`). wl-xcon runs the kiosk's sessions on it and owns
the USB port (that design §6.5). Nothing in wl-xcon imports wl-touchtrain.

---

# OPEN — what wl-xcon consumes from the kiosk (the kiosk plan's Task 20, 2026-12-11; XC-681)

> Written 2026-12-11 from wl-xcon's kiosk branch `kiosk-design` (built, not yet merged to its `main`); the design is
> [`superpowers/specs/2026-12-06-kiosk-several-animals-design.md`](superpowers/specs/2026-12-06-kiosk-several-animals-design.md)
> §5.3 to §5.5 and §6. Read against wl-touchtrain's `origin/main` at `7c3e530` (2026-12-08): its kiosk design §3.1,
> §6, §8.2, §9 and §14, and `docs/wl-xcon-interface-note.md`, revision 4. Yours to accept, amend or refuse.
> **The bridge itself is the kiosk plan's Task 21**, begun on 2026-12-12 once the PI had approved your design (that
> plan's Step 0).

Your design's §14 owes wl-xcon an interface note covering the bridge protocol, the kiosk GPIO map, the
identity-sample format, the scale stream and the clock-map method, and one "who drank it" answer per dose (R73).
Below is what wl-xcon's built code consumes, so the note can be written to it. **Where the note says otherwise, wl-xcon
changes to the note**, and says so before it builds.

## The note's version

- **Pinned: protocol version 1, note revision 4** (`docs/wl-xcon-interface-note.md` at your `3dc1a12`, sha256
  `51b70a003618f1783423faa822a79e98c6ba05b6020a6d0bb1c7b2cfc859735f`, unchanged at `7c3e530`). Task 21's tests replay
  your two vector files, `docs/bridge-vectors/protocol-v1.json` and `policy-v1.json`, pinned by path and hash.
- **wl-xcon refuses a bridge whose `HelloAck.proto` it does not know**, as your §1 asks of a host. Its side of the
  bridge is built (`wl_xcon/bridge.py`, 2026-12-12, on `kiosk-design`), tested against a stand-in held to your vectors,
  which are vendored whole in `tests/fixtures/wl-touchtrain/`. It has run on no board, and is not merged.
- **Revision 6 received (2026-12-20):** `docs/wl-xcon-interface-note.md` at your `f2bbd35` on main, sha256
  `69c56ec03fab768bb04c9a8867379c2f4d429f4a6266a76490db6029b7a98066`. Its §9 gives the kiosk's juicer status port: J14's own
  MCP2221A, USB CDC-ACM at 115200 8N1, on its own USB-C (our XC-750). `bridge.py` is still built against revision 4;
  moving it to the newer note is part of protocol 2 (XC-749), whose revision 7 states the unwitnessed-dose count, its
  accounting identity, and the candidate set since the last `owed == 0`.
- **Protocol 2 pinned for XC-749 (2026-12-21):** your `00c4ca5` on main. Note revision 8, sha256
  `ccf9390cde78dfece5f592478d4d5c122361462366726488013fc5e56ef7f2b6`; `docs/bridge-vectors/policy-v2.json`, sha256
  `9939ce2bcb32bc3ec6104896739e796d314994e4ab909021da964f78a88036af` (85 scenarios); `protocol-v2.json`, sha256
  `771b2b31b14d26f493e9ecb5ade006363ef2714d77e9223208a0b16dcbc0a050`. Reviewed by wl-xcon with no objection. R106: one
  reward at a time (`juicer_ready` also needs `owed == 0` and an empty bridge queue). R110: a `State` dropped at the
  bridge's transmit ring is invisible; wl-xcon's host rule (your `docs/rulings.md`, R110) is that a resolution it did
  not see across an open makes the whole candidate set uncertain: counted given for each animal's maximum, possibly not
  given for its minimum. `bridge.py` moves from revision 4 to this in XC-749's build, which the PI's welfare review covers.
- **The identity feed pinned (2026-12-23), `proto` 1:** your `cd6fa34` on main. `docs/identity-feed-note.md`, revision 1,
  sha256 `a7a14ce66153ac432ebb8f3696facc7e5d714457f6b88a2b0cc4cdf4f00f50e2`; `docs/identity-vectors/identity-v1.json`,
  sha256 `415253562d69354a122700eca604693b0e849aec83984626b4af6a1fafee4114` (23 scenarios). Reviewed by wl-xcon with no
  objection. It answers by the reward's number and its `dose`'s time together (XC-645), and replaces the asks under "The
  identity stream" below. wl-xcon's side is XC-895 to XC-901. Your 500 ms for a `dose` to arrive can go up to about 1.7 s
  if our measurement needs it. Still open from XC-681: the panel's axis ranges, mapping and contact size, once it is bought.
- **After the rename (2026-12-23), at `41cc115` on main:** the same revisions with only the name changed, checked by putting
  the old name back. `docs/wl-xcon-interface-note.md`, sha256
  `efb586aaa16a69b7bd82df7106897d467630ae63a8dbc751a37617bacd559262`; `docs/identity-feed-note.md`,
  `169c1367d10835d0e1039e1fcbdc73366c43a2742c5aefe5f1f281f31dc44f1d`; `docs/bridge-vectors/policy-v2.json`,
  `d3102de9bf6fc261ced1f3bec9630aad0e95d7bc27be85a2c24d29ba9a6c0d53`; `protocol-v2.json`,
  `8eadab4ead4aea4f69d85cb84e753905392c85a3eb19ad97aee52faf746524ea`. The version 1 vectors and `identity-v1.json` are
  unchanged. The device file is `/dev/wl-xarcade-bridge`, and the USB product string "wl-xarcade bridge".
- **Asked: announce each note revision with its sha256**, and say which change is a new protocol version. R73's per-dose
  answer (your 2026-12-07 commit `90d1a7e`) is in your design and not yet in the note.

## The identity stream, with per-dose drinking

wl-xcon reads identity through one interface (`wl_xcon/identity.py`, `Identity`), the same in its simulated cage, its
demo and the camera. `identity.Hardware`, your stream's form, refuses today, naming the identity-sample format your
§14 owes. What it must give:

- **The latest reading**: exactly one confirmed animal, by its **animal ID** (1 to 8 lowercase letters or digits,
  never a nickname), with a confidence from 0 to 1; or **nobody**; or **an unknown face**; or **several faces**. wl-xcon
  applies its own threshold (a console setting) to the confidence. A reading is read in every frame of a trial, so
  it must be readable without waiting on the stream.
- **The frame of the latest reading**, an image wl-xcon keeps in its session log for an unknown face (staff see it).
  The simulated cage uses a binary PGM; tell wl-xcon the format the camera gives.
- **Whether the stream is answering at all.** A stream that stops is a fault that pauses the whole kiosk; it must
  never read as "nobody", which would look like an empty cage.
- **One "who drank it" answer per dose** (R73): the confirmed animal seen drinking it, or nobody. **wl-xcon numbers
  its doses one counter per kiosk session**, a lane's reward and a manual press alike, and asks who drank dose `n`
  by that number (`identity.drank(n)`; wl-xcon's XC-645). Your bridge carries dose counts only, so **asked: how an
  answer names the dose it is for** (wl-xcon's number sent to the service, or the dose's instant on a clock both
  share). Until an answer comes, wl-xcon waits; one that never comes keeps the lab day open until the End credits the
  dose to its earner.
- **Each sample's time**: wl-xcon stamps a reading on the host's `CLOCK_MONOTONIC`. Your §8.2 gives each sample its
  frame's recorder time, from the camera's exposure on `cam_frame_beh`. **Asked: carry both, or the frame's index**,
  so an offline reader can join a sample to its exposure edge, and wl-xcon can order samples against its own words.
- **Staff assertion stays wl-xcon's.** During enrollment a staff member asserts who is at the screen on the console
  (your D17); wl-xcon wraps the camera's stream and records the assertion as `staff_asserted`, with who. The stream
  sends only what the camera saw.

## The panel

- **wl-xcon opens the touch panel's evdev device itself** (`wl_xcon/touch.py`, `Evdev`) and sets its clock with
  `EVIOCSCLOCKID(CLOCK_MONOTONIC)`, as agreed with you on 2026-12-06 (note §6), so each touch's kernel stamp is on the
  clock its words' `mono` is logged on.
- **Asked: the panel's axis ranges** (`EVIOCGABS` on `ABS_X` and `ABS_Y`, or `ABS_MT_POSITION_*`) and how they map to
  the display's pixels. wl-xcon takes `ABS_X` and `ABS_Y` as pixels today, right only for a panel whose range is its
  display's (wl-xcon's XC-656).
- **Asked, when your Phase 0 spike says: whether the panel reports contact size** (`ABS_MT_TOUCH_MAJOR`/`MINOR`). The
  kiosk's finger width is a placeholder nobody measured, and a measured contact would replace it.
- **A panel that stops** is a fault that pauses the kiosk; say how its stop shows (a device gone, or silent).

## The frame-time line

- The camera's exposure output on **`cam_frame_beh`** (your §6.2 and §8.2) gives every camera frame a recorder
  time. wl-xcon reads no edge itself; it needs only that each identity sample names its frame so that edge can be
  found offline (above).

## The dose and witness lines

- **A dose is sent only after `Welfare.deliver` charges it**, as the kiosk's `Pump` form (welfare-listed, the PI's item
  9): `Dose(k)` for a reward of `k` pump doses, a whole number. Volume is never the bridge's: it is `k` × the
  calibrated µL per dose from the session's calibration record (wl-xcon's XC-642, with wl-juicer's gravimetric
  calibration).
- **The witness line's reading is the pump's fault reading** (`State`'s `witness_fault`). A refused or timed-out
  `Dose` is the bridge's own fault, which ends as the link is made again, and a pump that raised, which is retried
  after a console-set wait whatever it reads (the PI, 2026-12-12: "Always wait the set time"; WEL-28).
- **A session's close discards the pulses you have queued**, so wl-xcon closes only once every pulse it was
  acknowledged has had time to go out, and paces doses so wl-juicer's own queue never holds more than 15.
  **Revolutions per dose** are announced on the witness line (a wl-juicer DIP setting) and logged beside the
  calibration.
- **A dose the pump raised on stays charged and recorded, and is not received water** (the PI, 2026-12-11).
- **Heartbeat and session state** are sent from outside the trial loop, and stop at close, as your §5 asks; the scale
  stream is logged per lab day as evidence of water at the cage.
- **No latency is claimed** for the USB path until a wl-xcon `tools/` script measures it.

Asked: **the next note revision to cover the identity-sample format, the per-dose answer's dose key, and the
panel's axes**, or a separate note for the camera and the panel if you prefer; wl-xcon pins whichever by hash.
