# The pump link: the chair rig's board for the pump's stop light and second status port

**Status, 2026-12-28: routed, not frozen, not ordered.** The stop half follows wl-xarcade's kiosk circuit (its branch `board-rev-2` at `2af4c84`), with the differences named in section 3. One place there awaits its
second review, and so do its soft-ended capacitors, which this board uses too (section 3). Until that commit is on wl-xarcade's `main`, no fabrication files are made.
wl-xreward reads the fault table (section 5) before anything is ordered. This board carries the pump's stop: a person in the lab reviews it (section 11).

Every current, voltage, light level and time here is **calculated or simulated from data sheets, not measured**, unless it says otherwise.

## 1. What it does

It sits at the task computer on USB, one per chair rig. It sends the stop/unlock light to the pump and receives the pump's second status port. The juice watcher
(design of 2026-12-27, branch `juice-watcher`) is its only user; that design's open point "the chair rig's adapter for the stop fiber" is this board.

| | Stop | Status |
|---|---|---|
| Part | HFBR-1414TZ, sender | HFBR-2412TZ, receiver |
| Serial | 9600 baud; a break = steady light = stop | 115200 8N1 |
| Dark | when idle | when idle |
| Pump's rule | 50 ms of steady light pauses, 2 s locks | a line at least every 1.0 s |

## 2. Why a board, and why two halves

| | Judged by single faults | |
|---|---|---|
| **A. A board with the kiosk's reviewed circuit** | Dark in every state of the computer: the chip's sleep output closes the light's gate. The faults are already worked out pin by pin | **chosen** |
| B. Built by hand from ready-made USB cables | The cable gives no sleep signal, so nothing holds the light dark while the computer sleeps or the chip starts; the stop's path is hand-soldered | no |
| C. Bought converters | None found for USB with this light, dark at idle and stated for 50/125 µm fiber. The nearest is RS-232, stated for 62.5/125, and needs an adapter and a supply of its own | no |

**One board, two independent halves,** each with its own USB socket, cable, chip and supply. The watcher's approved design treats "blind" and "can't stop" as different
faults: a blind watcher counts on by the sender's own total and still lights the stop, if its port is there. On one cable a loose plug would take both.

**The kiosk keeps one cable** for both, by the owner's decision of 2026-12-27: "No juice while the cable is loose". There the fault needs no second path, because the juice ends with it.
At the chair rig a named person may let a session go on while the watcher is blind, so the stop must outlive the status cable.

**Nothing is common to the halves, ground included.** The two grounds meet in the computer anyway. Joined on the board as well, an open ground in one cable would be carried by the
other: nobody would notice, and one half's current would run through the other. Apart, it ends that half, which is noticed. A design rule keeps 3 mm between the halves' copper, and
the drawing keeps 4 mm. `tests/test_pump_link.py` fails if a net or a part is shared.

## 3. The circuit

`hardware/pump-link/gen/circuit.py` is the source: every part, number and connection, with the kiosk's reference beside each copied part.

- **Both halves:** USB-C socket (USB 2.0), a resettable fuse (0.50 A on the stop half, 0.14 A on the status half), clamps on 5 V and data, two resistors side by side in front of the CP2105 (stop half 47 Ω ‖ 47 Ω, status half 30 Ω ‖ 30 Ω, 2 W each), which makes its own 3.45 V. The status half keeps 30 Ω because
  its small fuse may have 6.5 Ω. The 47 Ω part is YAGEO RC2512FK-7W47RL, the same series as the 30 Ω one: the sheet has 1 Ω to 1 MΩ, 1 %, at 2 W (RC_L V.14, read 2026-12-28). Active, 4,000 in stock at DigiKey: reported by wl-xarcade,
  28 December, not seen by us; a person looks on 30 December.
- **Stop:** the chip's TXD and its sleep output go into one gate (SN74LVC1G97). The light is on only when TXD is low **and** the chip is awake. A transistor then lights the LED
  through 43 Ω. Three resistors hold it dark while nothing drives: R106, R107, R108.
- **Status:** the receiver is stated for 4.75 to 5.25 V only, and USB may give less. A TPS60241 makes 4.875 to 5.125 V for it from 3.0 to 5.5 V (TI SLVS372C). Its data reach the
  chip through a Schmitt trigger. This half has no light source, and nothing is connected to its chip's outputs.
- **Every capacitor is soft-ended** (flexible termination), the lab's standard for new boards since 2026-12-27. All are X7R, 10 %, wl-xarcade's choice of 2026-12-27, **not yet
  seen by its second reviewer**: KEMET C0603X104K5RACTU (100 nF, 50 V), Murata GCJ188R71E105KA01D (1 µF, 25 V; sheet read by wl-xarcade, not by this repository), KEMET
  C0805X475K3RACTU (4.7 µF, 25 V).
- **USB allows 10 µF behind one plug, and asks for 1.0.** Every capacitor counted at 10 % over its value, the converter's flying ones too: 9.8 µF on the stop half, 9.1 µF on the status
  half. So C106 never becomes 10 µF. The least is in section 4.
- **Never program the CP2105's one-time memory.** It can turn the sleep output's sense round, and the light would then be on at sleep.

**Where this board differs from the kiosk's block, on purpose.** Don't "correct" these back; each keeps a cracked or leaking part from heating for good (section 5).

**The table stays open** until wl-xarcade's commit is on its `main`: it prepares the same resistor for C39, looks at whether C40 can go, and has D16's place with its reviewer (2026-12-27).
Each row that it takes over goes from here.

| Here | On the kiosk's board | Why |
|---|---|---|
| D101, D201 **behind** the fuse | D16 before F3 | before the fuse, only the computer's port ends a leaking clamp's heat. The cost: a static shock passes the fuse before it meets the clamp, below |
| C106 behind its own resistor, **R110, 100 Ω, 1 W** (RC2512FK-07100RL) | C39 straight on the 5 V | a crack makes 0.3 W at most, in a resistor made for it. It also ends the ringing at plug-in: 5.4 instead of 9.5 V |
| **Two** 1 µF at the CP2105's 5 V pins: C101 with C111, C201 with C211, turned 90° to each other | one, C36 | with the only one cracked open, the next plug-in brings the chip to 8.9 V (7.3 on the status half); its limit is 5.8. One crack no longer does that |
| R103, R104: **47 Ω** | R75, R77: 30 Ω | this half only sends, so its chip needs less. A dead short behind them makes a third less heat, and a foreign short that lets go hits the chip less hard (section 4). The kiosk's chip also receives the status and keeps 30: a wanted difference |
| No C107 | C40, 0.1 µF | nothing needs it, and a part that isn't there can't fail |
| Status half: **fuse MF-MSMF014** (0.14 A), same land | no such half | the half draws 42 mA; the smaller fuse holds a leaking D201 under 2 W |
| Status half: a converter, U203, behind R206 | the kiosk's receiver has a regulator of its own | this half has only USB's 5 V, which may be too low or too high for the receiver |
| Two halves with two sockets | one | section 2 |

**The way of a static shock** is laid by script, not by the router: socket, 6 mm of track, fuse, 2 mm, clamp, and two ground vias of the clamp's own 1 mm from its pad. It keeps off the data and CC lines; the
link between the socket's two pairs of 5 V contacts runs on the back, under the socket, where no data line leaves. wl-xarcade's reviewer estimates a few hundred volts on the socket's side for about a
nanosecond before the fuse passes the strike on. Bourns' sheet gives the fuse one line: "ESD Classification: Class 6 (per AEC-Q200-2, HBM)"; what voltage that means wasn't read at its source.

TI's sheet for the TPS60241 gives no land pattern; the board uses KiCad's stock VSSOP-8 (3 × 3 mm, 0.65 mm pitch).

**Second choice for the TPS60241,** whose stock is not read: TI's TPS63802, an adjustable buck-boost converter with ±1 % reference. It needs an inductor and another layout. The
TPS60150 is no substitute: 4.8 to 5.2 V plus its ripple can pass the receiver's 5.25 V.

## 4. Simulated corners

`hardware/pump-link/spice/run.py` writes `results.json`; the tests hold it to the limits.

| | Least | Typical | Most | Limit |
|---|---|---|---|---|
| Light, LED current (4.4 / 5.0 / 5.5 V at the port) | 52 mA | 74 mA | 91 mA | 100 mA |
| Light when dark | | | under 0.1 µA | |
| Light off after the bit's end | | | 0.8 µs | of a 104 µs bit |
| Receiver's line, lit / dark | | 0.08 / 3.44 V | 0.15 V lit, 2.91 V dark | 0.8 V, 2.74 V |
| Receiver's rise to dark | | 53 ns | 90 ns | of an 8.7 µs bit |
| Converter's input at 4.4 V | 3.51 V | | | 3.0 V |
| Stop half's CP2105, supply at 4.4 V, and with one of R103 and R104 open | 3.82 V, **3.32 V** | | | 3.0 V |
| Status half's CP2105, the same (R203, R204) | 3.79 V, 3.46 V | | | 3.0 V |
| Plug-in: the 5 V behind the fuse / at the chip | | | 6.3 / 5.5 V (port 5.5 V) | 8.0 / 5.8 V |

By hand, with the LED's least and greatest voltage at 60 mA held for every current, the light is 51 to 94 mA, a little wider than simulated; the light budget uses 51.

**3.32 V in front of the stop half's chip, with one resistor open and everything else at its worst, is still enough,** as far as the sheets say. Its regulator is stated from 3.0 V in (CP2105 Rev. 1.2, Table 5). Its 3.45 V output then sags to 3.32 V less what the
regulator drops at 21 mA; the sheet gives no figure for that drop (UNVERIFIED), and the chip's own 3.0 V least (Table 2) leaves 0.32 V for it. At 3.0 V everything on that side holds: TXD and the awake line give at least 2.8 V high and at most 0.4 V low (Table 3),
U103 needs at most 1.87 V to rise (TI SCES416O), and the LED still gets its 51 mA (simulated with 3.0 V at U103). An open resistor is found by B14.

### The stop light coming on and going off

A steady light, simulated with C106 absent, at its worst (2.1 µF) and at its most (5.2 µF), and with two cables: 0.8 µH with 0.15 Ω, and 3 µH with 0.5 Ω, about 3 m. **3 m is the longest USB
cable allowed;** we buy 1 m. C106 makes no difference to the light.

| Port, cable | LED current from 1 µs on | 5 V, dark / least as it comes on | CP2105, dark / least | Least at the LED's anode | 5 V, most as it goes off |
|---|---|---|---|---|---|
| 4.4 V, short | 51.6 mA | 4.37 / 3.56 V | 3.93 / 3.85 V | 2.06 V | 5.30 V |
| **4.4 V, 3 m** | **51.1 mA** | 4.37 / **3.45 V** | 3.92 / **3.83 V** | **2.05 V** | 5.54 V |
| 4.4 V, 3 m, one of R103 and R104 open | 51.1 mA | 4.37 / 3.26 V | 3.48 / **3.39 V** | 2.05 V | 5.93 V |
| 5.25 V, short | 85.5 mA | 5.25 / 3.94 V | 4.80 / 4.79 V | 1.59 V | 6.91 V |
| 5.25 V, 3 m | 84.6 to 84.8 mA | 5.24 / 3.79 V | 4.80 / 4.75 V | 1.58 V | 7.28 V |

With both resistors whole, the highest 5 V as it goes off stays under the clamp's 8.0 V. With one of them open and a 5.25 or 5.5 V port it's 7.9 or 8.3 V (3 m, C106 in, clamp left out of the sum; `light_on` in `spice/run.py`, run by hand on 2026-12-28), and the clamp conducts for a moment: harmless. The lowest 5 V lasts well under 1 µs, until the cable's current follows. The chip's regulator takes 3.0 V: no reset. The anode's voltage is the LED's own, 2.09 V at most at 60 mA; what counts there is
the current. 51 mA is what the light budget starts from.

### The status half's fuse, MF-MSMF014

From Bourns' sheet (MF-MSMF Rev. BE, 09/26; read 2026-12-27). The half's highest current is 42.3 mA.

| | | |
|---|---|---|
| Holds, 23 / 40 / 60 / 70 / 85 °C | 0.14 / 0.12 / 0.09 / 0.08 / 0.06 A | more than the half draws, even at 85 °C |
| Trips at 23 °C | from 0.34 A | the sheet gives no trip current for other temperatures; it falls as the hold does |
| Warmest inside the box | about 70 °C reckoned | a 30 to 35 °C room, 5 K from the board's own 0.8 W, and 30 K if D101 heats at its worst (0.17 W/K from the box's surface: an estimate) |
| Plug-in | about 0.5 A for some 30 µs, into C201, C211 and C205 through 10 Ω | the sheet's 0.15 s at 1.5 A is some 40 000 times as much heat: it doesn't trip |
| Resistance, 6.5 Ω at most one hour after a trip | at a 4.4 V port: 4.13 V behind it, 3.79 V at the chip, 3.51 V at the converter | the converter needs 3.0 V, the chip's regulator 3.0 V |

With one of R203 and R204 open as well, the chip gets 3.46 V and its 3.45 V supply may sag a little: still over 3.0.

### Capacitance left at the supply pins

Least = value × 0.90 (tolerance) × 0.85 (X7R from −55 to 125 °C), **before** the loss to the voltage across it. That loss is **UNVERIFIED** for the 1 µF type: no
maker's curve has been read, so the last column says how much it may take. Most = value × 1.10. For the two KEMET types it was read from the maker's simulator by wl-sync's session
(as wl-xarcade passed it on 2026-12-27, **not yet second-checked**): 0.1 µF keeps 98.7 nF typical and 75.5 nF at worst at 5 V; the 4.7 µF keeps 2.8 and 2.1 µF at 5 V.

| Pin | At | Capacitors | Least before bias / most | The sheet asks | Bias may take |
|---|---|---|---|---|---|
| **USB's own 5 V, stop half** | 5.25 V | C101, C111: 2 × 1 µF behind 15 Ω; C106: 4.7 µF behind 100 Ω | **about 3.1 µF, bias counted** / 7.4 µF | 1.0 to 10 µF, see below | counted |
| **USB's own 5 V, status half** | 5.25 V | C201, C211: 2 × 1 µF behind 15 Ω; C205: 1 µF behind 30 Ω | **about 1.6 µF, bias estimated** / 3.3 µF | 1.0 to 10 µF, see below | 56 % |
| CP2105 REGIN, both halves | up to 5.25 V | C101, C111; C201, C211: 2 × 1 µF | 1.53 / 2.2 µF; 0.77 with one cracked open | as drawn, no minimum given; read by wl-xarcade, 2026-12-27: 1 µF (CP2105 Rev. 1.2, Figure 8, p. 18) | no limit given |
| CP2105 VDD, the regulator's output, stop | 3.3 to 3.6 V | C102, C103: 2 × 1 µF; C104, C105: 2 × 0.1 µF | 1.53 / 2.4 µF (least without the 0.1 µF) | as drawn, no minimum given; the same source: 1 to 5 µF, and 0.1 µF | 35 %, to stay in the drawn range |
| CP2105 VDD, status | the same | C202, C203; C204, C210 | the same | the same | 35 % |
| TPS60241 input | 3.7 to 5.3 V | C205: 1 µF | 0.77 / 1.1 µF | nominal only, no minimum given: 1 µF (TI SLVS372C, 6.3) | no limit given |
| TPS60241 flying | up to 5 V | C206, C207: 1 µF each | 0.77 / 1.1 µF | nominal only, no minimum given: 1 µF | no limit given |
| TPS60241 output | 5 V | C208: 1 µF, C209: 0.1 µF | 0.77 / 1.2 µF | nominal only, no minimum given: 1 µF | no limit given |
| **HFBR-2412TZ supply** | 5 V | C209: 0.1 µF (C208's 1 µF is on the same net, 25 mm away) | 0.077 / 0.11 µF | nominal, no minimum given: "It is essential that a bypass capacitor (100 nF ceramic) be connected from Pin 2 (VCC) to Pin 3 (circuit common)" (AV02-0176EN p. 25, as wl-xmultitap's parts paper quotes it) | no limit given |
| SN74LVC1G97 supply | 3.45 V | C105: 0.1 µF | 0.077 / 0.11 µF | recommended, no minimum given: 0.1 µF (TI SCES416O) | no limit given |
| SN74LVC1G17 supply | 3.45 V | C210: 0.1 µF | 0.077 / 0.11 µF | recommended, no minimum given: 0.1 µF (TI SCES351Y) | no limit given |
| LED driver Q101 and HFBR-1414TZ; TPD2E2U06; CDSOD323-T08C | | none of their own | | no smallest value found: Q101 is a bare transistor; TI SLLSEG9C names none; the LED's and the clamp's sheets weren't read for this | – |

TI's own table of recommended parts names a 1 µF, 10 %, X7R capacitor for all four places, the same class as ours (SLVS372C, Table 2). The CP2105's Table 5 and section 10 state
no capacitance, tolerance or ESR (wl-xarcade, the same reading). The second one at REGIN is ours, for a crack (section 5).

**The four 0.1 µF bypasses stay as they are** (C104, C105, C209, C210; decided 2026-12-27). No sheet calls the value a minimum, and larger ones use up the room under USB's 10 µF.
At 5 V 75.5 nF are left at worst. If wl-xarcade decides otherwise for its C35, C209 follows, on the same land.

**USB's minimum.** USB 2.0, Table 7-7, asks 1.0 to 10.0 µF on a device's 5 V, and a later change notice ("Device Capacitance") asks for the minimum over the whole range from 0 to 5.25 V.
**UNVERIFIED:** seen through a web search on 2026-12-27, by wl-xarcade and by us, not in usb.org's own document; a person reads it before the order. **Nobody found a word on whether
capacitance behind a resistor counts,** and all of ours is. At its worst (tolerance, temperature, voltage, age) a 1 µF keeps 0.54 µF at 5 V by wl-xarcade's estimate from another maker's
curve, and C106 keeps 2.1 µF, 2.0 at 5.25 V (KEMET's simulator, second check pending). So the stop half keeps about 3.1 µF and the status half 1.6: both over 1.0, the second on an estimate. With one capacitor
cracked open the status half has 1.1.

**VDD, settled 2026-12-27:** C102, C103, C202 and C203 are the same GCJ188R71E105KA01D as wl-xarcade's C37 and C38. In its table the CP2105's VDD keeps 1.43 µF at worst, its other capacitors
counted (the loss under voltage is the same estimate). Its commit `b16abb5` isn't on its `main` yet.

### What each part sees at plug-in

Simulated over 0.8 to 3 µH of cable, 0.3 to 1.1 µF left of each 1 µF and 1.8 to 5.2 µF of C106. The highest voltage, against the highest permitted:

| Part | Port 5.25 V | Port 5.5 V | Permitted |
|---|---|---|---|
| **TPS60241 input,** behind R206 (30 Ω) | 5.24 V | 5.49 V | 6.0 V absolute, 5.5 V recommended (TI SLVS372C, 6.1, 6.3). **Without R206 it would be 9.3 V** |
| **CP2105,** behind 23.5 Ω (stop) or 15 Ω (status) | 5.25 V | 5.5 V | 5.8 V absolute; 5.25 V recommended, so A-to-C cables only. 5.8 V is the limit of its VBUS pin; **for REGIN, on the same net, the sheet gives none, only 3.0 to 5.25 V to run at,** so we borrow the 5.8 V for it. **Without R110 it could be 6.0 V** on the stop half, with a 3 µH cable and little left of C101 |
| Raw 5 V, both halves (fuse, clamp, R103, R104, R109, R110, R203, R204, R206; Q101 through the dark LED) | 6.0 V (status half 5.4) | 6.3 V (5.7) | the clamps stand off 8.0 V: they don't conduct. Fuses 24 and 60 V, Q101 30 V |
| C106, behind R110 | under 5.25 V | under 5.5 V | 25 V. It fills in about 1 ms, without ringing |

**Seen a second time, independently:** wl-xarcade's own model of its board (passed on 2026-12-27), with C39 straight on the 5 V, gives up to 6.21 V at the chip with 3 µH and 0.15 Ω in the loop, 5.68 V with
0.3 Ω, and 6.97 V with 5 µH. With C39 behind 100 Ω the chip never sees more than 0.01 V over the port, up to 5 µH.

**With a supply capacitor cracked open,** the clamp counted, at a port of 5.25 / 5.5 V:

| Open | Highest | Permitted |
|---|---|---|
| One of C101 and C111, or of C201 and C211 | 5.25 / 5.5 V at the chip | 5.8 V |
| Both, or if there were only one: stop half | **8.8 / 8.9 V** at the chip | 5.8 V: it may die |
| The same, status half | **7.0 / 7.3 V** at the chip | 5.8 V: it may die |
| C205, the converter's | 5.6 / 5.8 V at the converter | 6.0 V absolute, 5.5 recommended |

So the chips have two each. C205 stays single: open, it stays under the absolute limit, and the receiver is no part of the stop.

Neither half rings far, because no capacitor hangs on the raw 5 V: every one stands behind 15 Ω or more. The data clamps U102 and U202 aren't on the 5 V. A test holds R110 and R206. With 47 Ω the stop half's raw 5 V rings
0.6 V higher at plug-in than it did with 30, well under the 8.0 V where the clamp begins; the chip sees nothing of it.

### When a current stops at once

3 µH of cable (3 m), the clamp at its **highest** voltage (13.4 V at 1 A; 18.5 V at 17 A, a typical value; Bourns), each 1 µF at the 0.54 µF it keeps at worst. Bourns' "C" means two-way: the clamp holds a swing below
ground only at the same voltages. The CP2105 bears 5.8 V (its REGIN pin by that figure too, borrowed: see above), the converter 6.0 V and −0.3 V, Q101 30 V.

| What happens | On our side |
|---|---|
| The computer's port or a hub cuts off a short, and the short stays | nothing: the 5 V is held at the short, within about ±0.3 V at 5 A; the cable's current dies away on the port's side |
| A short behind the resistors | nothing: at most 0.35 A (0.24 A on the stop half), which no port cuts off. If it lets go: 5.3 V at the chip and the converter |
| The cable pulled out with the stop light on, at 5.25 / 5.5 V | nothing: no voltage rises, none goes below ground; the light goes dark |
| The fuse opening | nothing: it takes milliseconds or more, so 3 µH make millivolts |
| **A dead short on the raw 5 V itself lets go while amperes still flow,** both chip capacitors whole | the raw 5 V jumps to 13 to 18 V. Chip, stop half: 5.4 V at 2 A, 5.7 V at 5 A, **6.6 V at 15 A**; status half 5.5, **5.95 and 7.0 V**. Converter: 5.5, 5.95, **7.0 V**. Q101: 16 V at most |
| The same, one of the chip's two open | chip, stop half: 5.6 V at 2 A, **6.2 V at 5 A, 7.7 V at 15 A**; status half 5.8, **6.6, 8.4 V** |
| The same, at the moment the cable's current rings backward (−1.5 A) | the raw 5 V swings to −12 V for less than 1 µs; the chip to −0.2 V, −0.4 with one capacitor open (stop half −0.1, −0.3) |
| The LED in these last three | reverse voltage up to 9 V, 12 V in the last; its limit is 1.8 V as we remember it (UNVERIFIED). R109 holds the current to 0.2 A, for less than 1 µs |

**Seen a second time, independently, with 15 Ω in front of the chip** as on our status half (and on the stop half until 2026-12-28): wl-xarcade's own model gives 5.59, 6.04 and 7.29 V at 2, 5 and 15 A, and 5.90, 6.75 and 8.87 V with one capacitor open (its simulation, passed on by the coordinating session). It also shows that the table is
the bound for a short that **chatters,** with the chip's capacitors still charged. One short that starts in normal running first drains them: then the chip sees at most 5.35 V with both (1.6 to 5 µH, 0.3 Ω or more in
the loop); with one open 5.7 V at 3 µH, and 8.0 V at 5 µH, a cable longer than we allow. Its reviewer agrees with accepting the case.

### With the board's own tracks, and finer steps

`spice/peaks.py` repeats every peak above twice: with the largest time step halved until no figure moves by more than 0.05 V, and then with the routed board's tracks as inductances. A track over the ground on the back has
0.2 nH/mm × ln(8h/w + w/4h) (h = 1.51 mm to the ground, w its width), a via 0.2 nH/mm × h × (ln(4h/d) + 1) = 1.3 nH. The ground on the front is left out, so these are too high. Each ceramic's own 1 nH and 5 mΩ and each chip pin's 20 pF are
assumptions.

| Way on the board | Length, layer | nH |
|---|---|---|
| Clamp to R103, R203 | 12 mm of 0.5, front | 7.7 |
| R103 to C101, then to C111, then to the chip's pins | 6 + 1.6 + 2.3 mm of 0.2, front | 4.9 + 1.3 + 1.9 |
| C101, C111, C205 to ground, each with its own via about 1 mm away | 1 mm, one via | 3.0 with its own 1 nH |
| R206 to C205, then to the converter's pin 2 | 5.5 mm of 0.2 + 1.9 mm of 0.3, front | 4.5 + 1.4 |
| Clamp to the fuse, and to ground | 2.1 mm of 1.0, one of two vias | 3.0 |

| Peak | As first simulated, step | Settled, step | With the tracks |
|---|---|---|---|
| Plug-in, port 5.25 / 5.5 V: CP2105 | 5.25 / 5.5 V, 5 ns | the same, 2.5 ns | the same |
| Converter | 5.24 / 5.49 V, 5 ns | the same, 2.5 ns | the same |
| Raw 5 V, stop / status half, 5.5 V | 6.26 / 5.69 V, 5 ns | the same, 2.5 ns | the same |
| One of the chip's two open | 5.25 / 5.5 V, 2 ns | the same, 1 ns | the same, whichever is open |
| C205 open: converter | 5.55 / 5.81 V, 2 ns | 5.54 / 5.81 V, 1 ns | 5.53 / 5.79 V |
| Cable pulled with the light on | no rise, 5 ns | the same, 2.5 ns | the same |
| A dead short on the raw 5 V lets go, 2 / 5 / 15 A: CP2105, both whole: stop half<br>status half | 5.4 / 5.7 / 6.6 V, 2 ns<br>5.5 / 5.95 / 7.0 V | the same, 1 to 0.03 ns | **it depends on how fast the short opens: below** |
| The same: raw 5 V, 5 A, stop half | 14.7 V, 2 ns | 14.5 V, 0.03 ns | below |

The heat, the currents, the least voltages and the wet film are calculated or steady figures without a time step, and the light's own currents aren't peaks: none of them was touched. C106 fills slowly behind 100 Ω and has no peak. The two counter-examples (without
R110 or R206; both capacitors open) weren't repeated: they only show why the parts are there.

### The accepted case: a foreign dead short on the raw 5 V that lets go

A metal sliver, a probe or the like shorts the raw 5 V, and lets go while amperes still flow in 3 m of cable. No single part of ours does it by its usual fault: a clamp that fails short stays short. How fast a real short opens isn't known, so the
table runs over it. The highest voltage, tracks in, all parts whole / one of the chip's two capacitors open; **bold passes the limit:**

| Current | Opens within | CP2105, stop half (5.8 V) | CP2105, status half (5.8 V) | Converter (6.0 V) | Q101 (30 V) | Raw 5 V |
|---|---|---|---|---|---|---|
| 2 A | 500 ns | 5.4 / 5.6 V | 5.5 / 5.78 V | 5.5 V | 12 V | 14 V |
| | 100 ns | 5.4 / 5.6 V | 5.5 / 5.8 V | 5.5 V | 12 V | 14 V |
| | 20 ns | 5.5 / **5.81** V | 5.6 / **6.0** V | 5.7 V | 12 V | 15 V |
| | 1 ns | **6.4 / 8.1** V | **6.8 / 9.0** V | **8.2** V | 12 V | 20 V |
| 5 A | 500 ns | 5.7 / **6.2** V | **5.9 / 6.5** V | 5.9 V | 13 V | 14 V |
| | 100 ns | 5.7 / **6.2** V | **5.9 / 6.6** V | 5.9 V | 13 V | 15 V |
| | 20 ns | 5.7 / **6.2** V | **5.9 / 6.6** V | 5.9 V | 13 V | 21 V |
| 15 A | 500 ns | **6.6 / 7.7** V | **7.0 / 8.3** V | **7.0** V | 16 V | 17 V |
| | 100 ns | **6.6 / 7.7** V | **7.0 / 8.4** V | **7.0** V | 17 V | 19 V |
| | 20 ns | **6.6 / 7.7** V | **7.0 / 8.4** V | **7.0** V | 18 V | 34 V |
| 5 and 15 A | 1 ns | 8 to 27 V | 8 to 30 V | 12 to 22 V | 22 V | 34 to 82 V |

- **Every row at 1 ns is the model's own, the 2 A one too:** an ideal switch that stops the current within 1 ns drives the tracks' and the clamp's few nH to many volts. We don't take them as figures.
- **What 47 Ω bring the stop half** (with 30 Ω its chip saw 5.8 to 6.0 V at 2 A with one capacitor open, 6.0 / 6.7 V at 5 A, 7.2 / 8.8 V at 15 A): at 2 A it stays under the limit or at it (5.81 V), at 5 A it goes over only with one capacitor open. At 15 A it still goes over.
- **5.8 V is borrowed for the CP2105's REGIN pin:** its sheet gives a limit only for VBUS; for REGIN it says 3.0 to 5.25 V to run at.
- **Q101 holds in every row.** The raw 5 V passes 30 V at 15 A, but at Q101 stands less, behind the LED and R109. With the light off the LED sees up to 4 to 7 V in reverse, with it on up to 9 to 12 V (table above); its limit is 1.8 V as we remember it (UNVERIFIED).
- From 20 ns on, the tracks add at most 0.2 V. Before 2026-12-27's second routing C205 stood 8 mm of track from the converter's pin, and the converter reached 7.3 V at 2 A and 20 ns.

**What a person sees, and whether juice can still flow.** No case makes the pump give juice by itself. The question is whether a wild sender elsewhere, a second fault, could still be stopped (section 5).

| Killed | A person sees | Juice |
|---|---|---|
| Stop half's CP2105 | the port is gone: "can't stop", at once | the usual rewards go on, by the owner's rule. A wild sender can't be stopped from here, only at the pump's box |
| Stop half's LED, or the port alive but its output dead | "can't stop" at the next `HELLO`, 10 minutes at most | until then nobody knows. **If a sender runs wild, nothing automatic ends it:** the pump has no limit over time, and the watcher, which stops at 50 mL in a minute, does it through this very light. At full rate its loudest alert comes after about a minute; the juice goes on until a person switches the pump off at its box (section 5) |
| Q101 shorted | "stuck", at once; the pump locks | none until a person unlocks |
| Status half's CP2105 or converter | "blind" within 5 s | rewards pause until lines are back or a named person goes on. The watcher's stop still works |
| Both halves (a sliver across both, or the computer's hub with them) | "blind", and usually "can't stop", at once | rewards pause; if a named person goes on, there is no stop |

**A dead stop can go unnoticed for longer than 10 minutes in two cases:**

1. **The status half is dead as well, and the stop port still answers:** without lines no `HELLO` can be judged. "Blind" is shown within 5 s and rewards pause; whoever goes on by name goes on without a proven stop.
2. **The gate U103 is half dead** (the overvoltage passed on through the chip's regulator), so that a short `HELLO` still passes and a long stop doesn't: until the next daily trial at least, perhaps until a real stop. We hold this for unlikely; nothing here shows how a
   chip breaks.

**Accepted by the coordinating session on 2026-12-27, no part changes;** the reviewer judges with this table. The one cheap gain would be the one-way clamp, CDSOD323-T08: it ends the swing below ground and most of the LED's reverse voltage, but not the jump
upward, and soldered the wrong way round it is a short.

### Held against the lab's measure for voltage peaks

The measure (provisional, 2026-12-27) asks that a peak stays 15 % under the absolute maximum, below ground too, and shows each figure once more at twice the assumed current and inductance.

| Part, absolute maximum, less 15 % | Case, port 5.25 / 5.5 V | Peak | At twice the current and inductance | |
|---|---|---|---|---|
| **CP2105,** 5.8 V, 4.93 V | plug-in, also with one capacitor open | 5.25 / 5.5 V | the same | short of 15 %, **nothing to cure:** it is the port's own voltage, which USB lets rise to 5.5 V; the switching adds nothing |
| | a short behind the resistors lets go | 5.3 V | 5.4 V; 5.7 with one open | the same |
| **Converter,** 6.0 V, 5.1 V | plug-in | 5.24 / 5.49 V | the same | short of 15 %, for the same reason |
| | plug-in, its capacitor C205 open | 5.55 / 5.81 V | 5.4 / 5.7 V | short of 15 %; needs a crack first |
| Q101, 30 V, 25.5 V | the worst short on the raw 5 V, 15 A | 16 V | 22 V at 30 A | holds |
| C106 behind R110, 25 V, 21 V | any | under 6 V | under 6 V | holds |
| CP2105 and converter below ground, −0.3 V both, −0.26 V | cable out, plug-in, a short behind the resistors | 0 V | 0 V | holds |
| | **a dead short on the raw 5 V lets go** | above | CP2105, stop half: **6.0 V at 4 A, 7.0 V at 10 A;** with one open **6.7 and 8.4 V**, ringing back at −3 A −0.45 and −0.9 V. Status half: **6.4, 7.6;** with one open **7.3 and 9.3 V**, ringing back −0.6 and −1.2 V | over; accepted as above |

The CP2105 bears −0.3 V too (its data sheet Rev. 1.2, Table 1, read 2026-12-27 from the copy wl-xarcade holds). While its own 3.45 V isn't up yet, the same table allows its 5 V pin only 3.6 V more than that supply. At plug-in our
15 or 23.5 Ω and 2 µF make the 5 V rise more slowly than the maker's own drawing, which puts the pin straight on the port (Figure 8), so this is no worse than that; the time isn't simulated.

**Where the ceramics stand.** A bent board cracks them, so every one is at least 10 mm from the board's edges, and C106 lies along the nearest one. R110, which may get warm for good, is
4 mm from C106 and more than 25 mm from the fiber parts. The board has no screws, and
the nearest nut is on a fiber port, more than 10 mm from C209. The rules of thumb are 10 mm (Murata's, passed on to us) and 5 mm at least (Vishay's, the same); neither was read at its source.

## 5. One fault at a time

Held against wl-xreward's interface at `55e3295` ("IF" below) and the watcher's design of 2026-12-27.

**No fault of this board asks for juice. But one wild sender is enough for too much of it: the pump has no limit over time** (the owner dropped it on 2026-12-27; IF 3).

- **Requests without a pause give up to about 60 mL a minute, or about 66 if a dose turns out as large as 0.0725 mL; the weighed dose decides** (calculated, agreed with wl-xreward). A solder bridge in the sync box could ask for up to 943 doses a minute by wl-sync's simulation, about 61
  or 68 mL (not published yet; passed on to us on 2026-12-28). Only the watcher ends such a flood by itself, at 50 mL in any minute, and it does it through this board's light.
- **Requests with short pauses give 1.7 to 2.7 L an hour** (calculated by wl-xreward) and stay below the watcher's 50 mL in a minute. There we only warn, light or no light, by the owner's rule, and a person has to stop it.

So this board's stop matters after **one** fault elsewhere. **With a dead stop light nothing automatic ends a wild sender:** the watcher also tells the sender to stop, but a wild one may not obey.
**The watcher isn't in use yet, and its alerts reach nobody outside the room until the alert through wl.works (XC-744) is built.** The column "Stop"
says whether a wild sender would still be stopped. If not, juice goes on until a person switches the pump off at its box.

**What the console says.** "Can't stop": "The pump can't be stopped from here. If too much juice comes, switch it off at the box"; rewards go on (the owner's rule). "Blind": rewards pause until lines
are back or a named person goes on; the watcher counts on by the sender's own total, and its stop still works. "Stuck": "The stop light seems stuck on …", which names this board.

**When a lost stop is noticed.** `HELLO` runs at each session's start, after each opening of the port and every 10 minutes. The daily trial is 0.3 s of real light before the first trial.

- **☆ = the stop is gone and nobody knows until the next `HELLO`, 10 minutes at most, or as long as the watcher is "blind":** without status lines no `HELLO` can be judged.
- **★ = `HELLO` may still count while a stop fails: nobody knows until the next daily trial.**

Both are times without a flood. In a flood at full rate the watcher tries the light after about 50 s and sees that it fails (below, "The worst that is left of all this").

**A flickering light is no stop.** Under 50 ms of steady light the pump doesn't stop at all, and short spells don't add up: a dark of about 60 to 70 µs or more starts the 50 ms again, and the 2 s too (wl-xreward's
unpublished specification, passed on to us on 2026-12-28; `55e3295` publishes the 50 ms, the 2 s, and that two short stops don't add up). So a light that flickers may never pause the pump, and may never lock it. **The rule that covers every such row:** if no line shows
`why=stop`, the watcher sends `HELLO`, and staff switch the pump off at the box.

### The computer's states

| State | The pump sees | Watcher, console | Stop | Bench step |
|---|---|---|---|---|
| No power, cable out | dark | port gone: "can't stop" | no | B1 |
| Plugging in; the chip starting or in reset | dark: R107 holds the sleep output low, R108 the gate | port gone, then a new `HELLO` | no, for that moment | B2 |
| Off with USB power on, or asleep | dark: the chip is suspended and closes the gate | nobody runs; the sender is gone too | no | B3 |
| Restarting | dark | the same | no | B4 |
| On, no program has the port open | dark: TXD rests high | "dead" | no | B5 |
| A program opens or closes the port, sets another speed | dark, unless it sends; at 9600 baud one byte is at most 0.94 ms of light, no stop (50 ms) and no request (2.9 ms). At a lower speed it is longer: 7.5 ms at 1200, 30 ms at 300 | – | yes | B6 |
| The program dies while the light is on | light, perhaps until the port is opened again: locks after 2 s, the safe side | "dead"; the watcher ends a break when it opens the port | yes | B7 |
| The program hangs with the light off | dark; the board can't tell | "dead", if the console still runs; nothing if the whole computer hangs | no, until it is started again | – |
| Falls asleep during a stop | light ends: after 2 s the lock stands; before, only a pause of about 5 s, and under 50 ms no stop at all | after waking the line says which | – | B3 |

### Cables, fibers and the wrong port

| Fault | The pump sees | Watcher, console | Stop | Noticed |
|---|---|---|---|---|
| Stop half's USB cable out or broken; its 5 V gone | dark | port gone: "can't stop" | **no** | at once |
| Status half's USB cable out or broken; its 5 V gone | no change | port gone: "blind" | yes | at once |
| Both 5 V gone (the computer's hub) | dark | both ports gone: "blind" and "can't stop" | **no** | at once |
| One cable's ground open | that half is dead, the other isn't touched | that port gone | as above | at once |
| **The two USB cables swapped,** at either end | no change: the serial number goes with the half | nothing | yes | nothing to notice |
| A program opens the status half to send a stop | dark: it has no light, and its port refuses a break (Linux driver `cp210x`, read 2026-12-27) | `HELLO` not counted: "can't stop" | **no** | at opening |
| Stop fiber out at our end, broken, or too dirty | dark | "can't stop" | **no** | ☆ |
| **Stop fiber out at the pump** | **not surely dark:** the room's lamps shine into the open port and may pause or lock the pump. Put the cap on | "can't stop"; perhaps "stopped, but not from here" | **no** | ☆, or at once |
| **Two rigs' stop fibers crossed** | our stop locks the **other** rig's pump, and ours goes on | the other rig's `HELLO` may look like ours, so perhaps nothing | **no,** and the wrong pump stops | the daily trial, if one rig does it at a time |
| **Two rigs' status fibers crossed** | no change | the watcher counts the wrong pump: its totals, its alerts | yes, but judged by the wrong pump | only by the pump's number |
| Status fiber out, broken, or too dirty | no change | "blind" | yes | 5 s |
| **Our two fibers swapped at one end** | dark at the stop port; our stop light meets the pump's own sender | "blind", and "can't stop" once `HELLO` is tried | **no** | 5 s |
| Swapped at both ends | no change: the cords are alike, only the magenta sleeve is wrong | nothing | yes | by eye |
| **Stop fiber in the reward port, reward fiber in the stop port** | requests and `HELLO` do nothing; **a stop of 3 s gives one dose,** three within 10 minutes lock with `stuck` (IF 8.6) | "can't stop"; no rewards arrive | **no** | at the session's `HELLO` |
| Status fiber in the pump's first status port | the same line | nothing; wl-sync's box has none | yes | at wl-sync's box |
| Another sender's fiber in the pump's stop port, stuck on | locks after 2 s, `why=stop` | "stopped, but not from here" | **no** | at once |
| Fiber of 62.5/125 µm | up to 3 dB too much light by the maker's sheet (read by wl-xreward); may miss a `HELLO` or a stop | "can't stop", or nothing | **unsure** | ☆ or ★ |
| A light near the pump's limit (dirt, a bent cord, an old LED) | some light is read, some not: to the pump a flicker, which may never pause or lock it | `HELLO` may count now and fail later | **unsure** | ☆ or ★ |

### The stop half's parts (the kiosk's reference)

"Pin by pin" is wl-xarcade's review of the same circuit (its `hardware/carrier/review.md`, section 10, at `2af4c84`); the numbers here are this board's.

| Part | Fault | The pump sees | Watcher, console | Stop | Noticed |
|---|---|---|---|---|---|
| J101 (J14) | 5 V, ground or a data pin open; 5 V shorted | dark | port gone | **no** | at once |
| | one of the paired 5 V or ground pins open; shield open; CC pin open | no change with an A-to-C cable | nothing | yes | not, harmless |
| D101 (D16, **elsewhere**) | shorted | dark | port gone; F101 trips | **no** | at once |
| | open or missing | no change. **Then nothing takes a static shock:** C106 stands behind its resistor. By wl-xarcade's rough model a strike brings the chip to 7.0 V (5.5 with the clamp; limit 5.8) and may kill it | nothing; after a strike port gone | yes; after a strike **no** | not |
| | **soft short (a leak)** | no change at first; as the leak grows, the light gets weaker: below | nothing, then "can't stop" | **unsure** | **☆, but only once the pump no longer hears it;** the heat isn't noticed |
| F101 (F3) | open or tripped | dark | port gone | **no** | at once |
| | shorted | no change; a later short is limited by the computer's port alone | nothing | yes | not |
| U102 (U20) | shorted | dark | port gone | **no** | at once |
| | open or missing | no change; a static shock may later kill the chip | nothing | yes | not |
| R101, R102 (R66, R67) | open | no change with an A-to-C cable | nothing | yes | not, harmless |
| | shorted | the same | nothing | yes | not, harmless |
| R103, R104 (R75, R77) | one open | no change | nothing | yes | first unit, yearly |
| | both open | dark | port gone | **no** | at once |
| | one shorted | no change; the next plug-in may ring the chip's supply to 9.3 V and kill it | nothing, then port gone | yes, then **no** | at that plug-in |
| C101 (C36), C111 (not there) | shorted; R103, R104 then carry 0.59 W each and stay whole | dark | port gone | **no** | at once |
| C102 to C105 (C37, C38, C34, C41) | shorted | dark | port gone | **no** | at once |
| C101 or C111 | open: the likelier fault of a soft-ended type | no change, at the next plug-in neither | nothing | yes | not, harmless |
| | both open | no change; **the next plug-in brings the chip to 8.9 V** and may kill it | nothing, then port gone | yes, then **no** | at that plug-in |
| C102 to C105 | open or missing | no change, or the chip is unsteady | nothing, or the port comes and goes | yes; **no,** once the port comes and goes: the light flickers | not, or at once |
| C106 (C39, **elsewhere**) | shorted, soft or dead | no change | nothing | yes | not: R110 takes 0.3 W at most, and is made for 1 W |
| | open or missing | no change (simulated) | nothing | yes | not, harmless |
| R110 (not there) | open | as C106 missing | nothing | yes | not, harmless |
| | shorted | no change; the next plug-in may ring the chip's supply to 6.0 V and may kill it | nothing, then port gone | yes, then **no** | first unit, yearly |
| R105 (R63) | open | no change; a disturbance may reset the chip, and a reset ends the light | port comes and goes | yes, unless it resets during the stop | not |
| | shorted | no change | nothing | yes | not |
| U101 (U19) | dead; data, 5 V, 3.45 V or reset pin open or to ground | dark | port gone | **no** | at once |
| | VIO, TXD or sleep pin open; sleep pin to ground; TXD stuck high | dark | "can't stop" | **no** | ☆ |
| | TXD stuck low, or bridged to the center pad | **light for good:** locks | "stuck" | locked | at once |
| R106 (R74) | open | no change; a flash possible while the chip starts | nothing | yes | first unit, yearly |
| | shorted (TXD held high) | dark | "can't stop" | **no** | ☆ |
| R107 (R76) | open | no change; a flash possible while the chip starts | nothing | yes | first unit, yearly |
| | shorted (sleep output to ground) | dark | "can't stop" | **no** | ☆ |
| U103 (U21) | dead; pin 4 or 5 open; bridge 1–2 or 5–6 | dark | "can't stop" | **no** | ☆ |
| | **pin 1 or 2 open:** the gate's sleep input or its ground floats | works or not, and may change; a flicker is no stop | `HELLO` may count | **unsure** | **★** |
| | pin 3 open | a stop works; at rest it may light, and lock, or flicker, and then perhaps neither pause nor lock | "stuck" if it lights steadily | yes | daily, or at once if it lights |
| | pin 6 open: TXD doesn't arrive | dark, or light at rest | "can't stop", or "stuck" | **no** | ☆ |
| | output stuck high, bridge 4–5 | **light for good:** locks | "stuck" | locked | at once |
| R108 (R73) | open | no change; a flash possible while the chip starts | nothing | yes | first unit, yearly |
| | shorted (gate to ground) | dark | "can't stop" | **no** | ☆ |
| Q101 (Q5) | source or drain open; gate to ground; burnt open | dark | "can't stop" | **no** | ☆ |
| | gate pin open: the gate floats | dark, dim or light, whatever is sent | "can't stop", or "stuck" | **no** | ☆ |
| | shorted drain to source | **light for good,** as soon as the cable is in | "stuck" | locked | at once |
| | shorted drain to gate | dim or half lit | "can't stop", or "stuck" | **no** | ☆ |
| R109 (R72) | open | dark | "can't stop" | **no** | ☆ |
| | shorted | right at rest; the first `HELLO` or stop drives the LED far past 100 mA until it or F101 opens | "can't stop", or port gone | **no,** from then on | ☆ |
| U104 (U22) | LED open, shorted, or dim; pin 3 open; bridge 2–3 | dark or too dim | "can't stop" | **no** | ☆ |
| | one anode pin open | no change: two others carry it | nothing | yes | not, harmless |
| **R109, Q101, U104** | **a joint that opens only when warm** | the light comes, then fails | `HELLO` counts; **the daily 0.3 s may pass too** | **unsure:** if it opens within 50 ms or flickers, no stop at all; if later, only a pause | the real stop: no `why=stop` with a lock number, the loudest alert. Then `HELLO`, and staff switch the pump off at the box. Before: only a 3 s light, first unit and yearly (B9) |
| **The computer's driver** | an update that no longer holds a break | bytes arrive, a stop doesn't | `HELLO` counts | **no** | **★** |

### Solder bridges on the stop's way

From the independent reviewer, who measured every neighbor on `f4ff83fc` (2026-12-27); from the netlist, not tried. **No single bridge takes the stop away for good without anybody noticing.**

| Bridge | The stop fiber | Noticed |
|---|---|---|
| U101 pins 12–13, or 17 to its center pad; U103 1–2, 5–6; Q101 1–2; across R106 or R107; U104 2–3 | dark, no stop | ☆ |
| U101 13 to its center pad; U103 4–5; Q101 2–3 | light for good: the pump locks | at once |
| Q101 1–3 | the same, or dark if the light is too dim | at once, or ☆ |
| U101 13–14 | nothing, as delivered: pin 14 is GPIO.1, an input until somebody programs the chip, once for good (CP2105 Rev. 1.2, section 8). We never do | at bring-up, B9 |
| U101 16–17, 17–18; U104 to its pins 1, 4, 5, 8 | nothing | not, harmless |

**The one dangerous bridge would be 5 V past R109:** `HELLO` would count, and a real stop would burn the LED. The two stand 4.7 mm apart, and a rule in the board asks for 2 mm. Another rule keeps vias 0.28 mm or more from foreign
pads (the USB sockets' own fine pads excepted, 0.21 mm).

### The status half's parts

**None of these can light the stop, or reach the stop half:** the stop works in every row, except when both halves lose the computer.

| Part | Fault | Watcher, console | Noticed |
|---|---|---|---|
| J201, F201, U201, U202, D201, C201 to C204, C210, C211 | the same faults as on the stop half that take the supply or the USB data | port gone: "blind" | at once |
| F201, U202, R201, R202, R203 or R204, R205, any one capacitor open | the same harmless faults as on the stop half | nothing | not, or first unit and yearly |
| D201 | open or missing: nothing takes a static shock, as on the stop half | nothing; after a strike "blind" | not |
| C201 and C211 | both open: the next plug-in brings the chip to 7.3 V | nothing, then "blind" | at that plug-in |
| U201 | pin 20 (its receiving pin) open or stuck; pin 5 open | no lines: "blind" | 5 s |
| R206 | open | no 5 V for the receiver: "blind" | 5 s |
| | shorted | nothing; **the next plug-in may ring the converter's input to 9.3 V (6.0 allowed) and kill it** | not, then "blind" |
| U203 | dead, or a pin open or bridged | "blind", or lines with wrong check sums | 5 s |
| C205, C206, C207, C208 | shorted | "blind" | 5 s |
| C206 or C207 | open | the converter gives too little: "blind" | 5 s |
| C205, C208, C209 | open | nothing, or lines with wrong check sums | not, or 5 s |
| C209 | shorted | the converter is short-circuited (80 mA): "blind" | 5 s |
| F201 | trips below its trip current, in a very hot box | "blind"; back when it has cooled | at once |
| U204 | dead, its supply, ground or data pin open | "blind" | 5 s |
| R207 | open or shorted | "blind" | 5 s |
| U205 | dead, a pin open or bridged | "blind" | 5 s |

### A cracked ceramic or a leaking clamp on the raw 5 V: heat for good

A soft short draws less than what ends it. The computer's port promises 0.5 A (USB 2) or 0.9 A (USB 3); where it cuts off isn't known (UNVERIFIED), and it may be several amperes. So nothing
but the socket stands before a fuse. The fuses hold 0.50 A (F101) and 0.14 A (F201) for good and must trip from 1.00 and 0.34 A (Bourns, 23 °C). Heat at 5.25 V in one part:

| Part | Stands | Most heat for good | What ends it |
|---|---|---|---|
| **D101,** the stop half's clamp | behind F101 | **2.6 W at the hold, under 5.3 W just below the trip** | F101 from 1.0 A, or the USB cable out |
| D201, the status half's clamp | behind F201 | 0.7 W at the hold, under 1.8 W just below the trip | F201 from 0.34 A, or the cable out |
| C106 | behind 100 Ω | 0.07 W in itself; 0.28 W in R110 when it is a dead short, 0.31 W at a port of 5.5 V | nothing needs to: R110 bears 1 W up to 70 °C and 0.8 W at 85 °C (YAGEO's sheet, as wl-xarcade read it) |
| C101 to C105, C111; C201 to C204, C210, C211 | behind 23.5 Ω; behind 15 Ω; mostly behind the chip's regulator as well | 0.30 W; 0.46 W in the capacitor; the resistors are below | nothing needs to; at the most heat the chip has half its supply and the port is gone |
| C205 to C209 | behind 30 Ω, and mostly behind the converter | 0.23 W | nothing needs to |

**The resistors, with a dead short behind them for good** (5.25 / 5.5 V at the port, the fuse's own resistance left out). In front of each CP2105 stand two parts side by side, 2 W each, so the heat is shared:

| Resistor | Heat in each, at most | It bears at 70 / 85 °C | Does the fuse end it? | Noticed |
|---|---|---|---|---|
| R103, R104 (47 Ω, 2 W) | 0.59 / 0.65 W | 2 / 1.65 W | no: 0.24 A at most is under its hold, even at 85 °C | at once: the port is gone |
| R203, R204 (30 Ω, 2 W) | 0.93 / 1.02 W | 2 / 1.65 W | perhaps: 0.25 to 0.35 A lies between its hold and trip | at once: the port is gone |
| R206 (30 Ω, 2 W, the same part as R203) | 0.93 / 1.02 W | 2 / 1.65 W | perhaps, 0.17 A | 5 s: "blind" |
| R109 (43 Ω, 1 W), the LED and Q101 both shorted | 0.65 / 0.71 W | 1 / 0.82 W | no | ☆: "can't stop" |
| R110 (100 Ω, 1 W) | 0.28 / 0.31 W | 1 / 0.82 W | no | not |

None is overloaded, none needs to open, and **no fuse has to end it.** If one of the two opens, the other's heat stays the same. YAGEO's sheet names no copper as a condition for its ratings (as wl-xarcade
read it), but the heat has to go somewhere, so the routed board gives these resistors copper areas of their own, 35 µm thick, joined whole to the pads, with the ground on the back under them:

| Resistors | Copper on the 5 V side | Copper on the far side | Nearest part (pad to pad) |
|---|---|---|---|
| R103 with R104 | 52 mm² | 37 mm² | C111, 2.1 mm; C103, 2.6 mm; C101, 3.1 mm |
| R203 with R204 | 52 mm² | 37 mm² | C211, 2.1 mm; C203, 2.6 mm; C201, 3.1 mm |
| R206 | 36 mm² | 20 mm² | C208, 0.7 mm; C205, 2.6 mm |

R109 and R110 have only their tracks: at most 0.71 and 0.31 W of 1 W. **How hot it gets is not known** until bench step B16: no temperature is calculated or measured, and the capacitors beside the pads may pass their 125 °C while such a short lasts. That is
accepted, because the port is already gone then, or the pump's status, and those capacitors all sit behind the same resistors, never on the raw 5 V. **For the reviewer to judge.**

**Each capacitor, open and short, side by side:**

| Capacitor | Cracked open | Cracked short |
|---|---|---|
| C101 or C111; C201 or C211 | nothing: the other holds the plug-in at 5.5 V | the half is dead and its port gone, at once; 0.59 W in each of two resistors (status half 0.93 W) |
| C102 to C105; C202 to C204, C210 | nothing, or an unsteady chip | the same, through the chip's regulator |
| C106 | nothing | nothing; 0.28 W in R110 |
| C205 | 5.8 V at the converter at the next plug-in (6.0 allowed) | "blind" in 5 s; 0.93 W in R206 |
| C206 to C209 | the converter gives too little, or bad check sums | "blind" in 5 s; the converter's own limit, 80 mA |

A second capacitor beside the first doubles the chance of a short. That is accepted: a short is noticed at once and heats nothing past its rating; an open one isn't noticed, and may kill the chip later.

The measure is 2 W for good in one small part. **One part is over it: D101, in a clamp that has failed to a leak between 0.4 and 1.0 A.** A dead short trips the fuse, and in the sound state the clamp
carries nothing. Nobody would notice the heat. The smaller fuse is no remedy here, because this half draws up to 115 mA and that fuse holds 0.12 A at 40 °C.
**Accepted for now; an open judgment for the independent reviewer** (section 11). The guide says which part to look at when the stop half gets warm.

**What the leak does to the stop light.** It pulls the board's 5 V down, and the LED's current with it. **The stop may become too weak. `HELLO` shows that within 10 minutes once it's so weak that the pump no longer hears it, unless the watcher is
blind; it doesn't show a reserve that's used up,** because it uses the same light. So the board's 5 V is measured with the stop lit, at bring-up and once a year (B17). Calculated, at the worst corner; the leak through D101 at which …

| | Port 4.4 V | Port 5.0 V | LED | The board's 5 V |
|---|---|---|---|---|
| no leak | – | – | 51 / 63 mA | 4.27 / 4.85 V |
| **the reserve is used up:** −22.5 dBm at the pump | **0.34 A** | **0.68 A** | 39 mA | 3.68 V |
| the chip gets less than the 3.0 V its regulator is stated for; if it stops, the port is gone, at once | 0.45 A | 0.79 A | 35 mA | 3.49 V |
| **the pump's receiver is no longer sure:** −24 dBm | **0.66 A** | **0.99 A** | 27 mA | 3.13 V |
| Current in F101 at the two bold rows | 0.40, 0.71 A | 0.74, 1.04 A | | |

**The warning may come first, but don't rely on it:** at a 4.4 V port the chip may drop out from 0.45 A, "can't stop" at once, before the receiver becomes unsure at 0.66 A. Whether it does depends on the chip: the sheet only stops promising there.
**And a narrow band, about 0.45 to 0.48 A** (0.79 to 0.82 A at 5.0 V): in the dark the chip still has its 3.0 V, but lighting the LED itself pulls it under. **Count on no stop there,** at either port: the chip resets, the light goes out, and the port comes and goes.
A light that flickers so may never reach 50 ms of steady light, so the pump may neither pause nor lock. Whether a short `HELLO` still counts there isn't known.

**F101 at those currents** (Bourns, MF-MSMF050/24X): it holds 0.50 A at 23 °C, 0.44 at 40, 0.33 at 70, and must trip from 1.00 A at 23 °C. So at 0.40 A it holds, except in a box hotter than about 50 °C, where it may trip; at 0.71 and 0.74 A it may do either; at 1.04 A it trips,
and the port is gone. Between its hold and trip it warms and its resistance grows, by how much the sheet doesn't say (UNVERIFIED): there the light may be weaker than in the table.

Assumed: F101 at 1.3 Ω, the most it has one hour after a trip; 0.5 Ω of cable and contacts, there and back; the weakest LED, 2.09 V at 60 mA; R109 1 % high; the chip at 20.7 mA; light in step with the current. The reserve is
the 1.2 dB of section 6 (20 m, one coupling at its worst), with 1.5 dB still kept for the LED's aging; the last row spends those too. wl-xarcade gets 0.42 and 0.75 A for the reserve, 0.65 and 0.98 A for the receiver
(passed on 2026-12-28; the order of its four figures is read so by us). The receiver's figures agree; its reserve is larger, and we haven't seen what it counts between the board and the pump.

Weighed and not taken: C106 as two in series at right angles (one crack would be harmless, but nobody would notice it, and the second would be as bad as before; wl-xreward's simulation spoke against it too, where a capacitor also takes up surges); C106 left out altogether, which
the light would allow, but USB's minimum doesn't.

**Crossed fibers of two rigs** can't be seen by the board. The cure is in software: each rig has its pump's number entered, and the daily trial runs at one rig at a time (the backlog's XC-1044, the
coordinating session's). On our side: **the rig's name stands on both ends of every fiber** (section 8).

**The worst that is left of all this:** a stop lost for up to 10 minutes, or for as long as the watcher is blind (☆); a floating pin at U103 or a changed driver, up to a day (★); a light that has lost its reserve to a leaking D101 (B17); a joint that fails only when warm;
and a pump that no longer locks: **only the light of 3 s, once a year and at every new pump, proves that it really does.** `HELLO` and the daily 0.3 s show that it hears the light, not that it locks. The first two were accepted in the watcher's design; **the others are new, and a daily trial of 0.3 s doesn't show them.**

**Each takes two faults at once: a dead stop light and a wild sender. Then nothing automatic ends the juice, only a person who switches the pump off at its box.** The pump has no limit over time, and the watcher's stop goes through the same dead light.

- **A flood at full rate,** up to about 60 mL a minute, or about 66 if a dose turns out as large as 0.0725 mL (calculated; the weighed dose decides): the watcher reaches 50 mL after about 50 s, tries the light, and gives its loudest alert if the pump hasn't confirmed after 5 s
  (its design, section 3). **So somebody is called after about a minute** (calculated), **and the juice goes on until that person is at the box.**
- **Below 50 mL a minute,** 1.7 to 2.7 L an hour (calculated): only a warning, light or no light. This takes one fault alone, the wild sender.
- **Without a flood** a dead light may go unnoticed for up to 10 minutes, until the next `HELLO`, and longer while the watcher is blind.
- **The watcher isn't in use yet, and its alerts reach nobody outside the room until XC-744 is built.**

**The remedy for the joint and the lock: a light of 3 s, at the first unit, once a year, and at every new or spare pump (B9; the order is in section 10).** Over 2 s of light **locks the pump.** So with the pump connected, a person must stand at it, look at it, and unlock it
afterwards. **It is never done during a session,** and never from a distance.

## 6. The light

The pump's receiver takes −24 to −10 dBm; the interface wants at least −22.5 at the far end, which already keeps 1.5 dB for the LED's aging. HFBR-1414TZ into 50/125 µm fiber
(AV02-0176EN, as the lab's papers quote it): −19.8 dBm at least at 60 mA over −40 to 85 °C, −10.8 dBm at most at 100 mA.

| dB | Stop, 51 mA | Status, 62 mA (the pump's sender) |
|---|---|---|
| Least light into the fiber | −20.5 dBm | −19.8 dBm |
| Room to −22.5 dBm | **2.0** | **2.7** |
| 20 m of fiber at 3.5 dB/km | 0.07 | 0.07 |
| Left, one unbroken cord | 1.9 | 2.6 |
| One coupling at the wall, typical 0.3 / worst 0.75 | 1.6 / **1.2** | 2.3 / 1.9 |
| Two couplings, typical / worst | 1.3 / **0.4** | 2.0 / 1.1 |

**The real path has at most one coupling,** counted from end to end:

| Place | Coupling |
|---|---|
| Our box | none: the port on the board is the port in the panel, and the cord plugs straight into it. The makers' figures count that plug |
| The wall between the rack and the booth | one, or none if the cord goes through whole |
| The pump | none: its receiver, too, is the port in its case |

So **1.2 dB are left at the worst for the stop and 1.9 dB for the status,** over the 1 dB we ask; 1.9 and 2.6 with a cord that goes through whole. Two couplings leave 0.4 dB for the stop: **not allowed.**
**No part changes.** The cheapest gain is a hole wide enough for an ST plug, so that no coupling is needed; use one if the wall allows it.

**Held against wl-xreward's sum, line by line** (2026-12-27): the same. Both start from −19.8 dBm at 60 mA, less 0.7 dB for 51 mA = −20.5; both ask −22.5, which holds a margin already; both take 0.07 dB for
20 m and 0.75 for a coupling at its worst: 1.9, 1.2 and 0.4 dB. The 2.0 dB in this table is the room **before** the cord, not what is left after it. The LED's −19.8 dBm already covers −40 to 85 °C. The most light, −10.8 dBm without any loss, stays under −10.

**No more current:** 39 Ω would give 0.4 dB more, but up to 104 mA at 5.5 V, over the LED's 100 mA. **Fiber: 50/125 µm (OM2 to OM4) with ST plugs, never 62.5/125.**

### The pump's interface, row by row

wl-xreward's `fast-interface.md`, commit `55e3295`, sections 4, 8.4 and 8.6. "Fits" means on paper.

| The interface | This board | |
|---|---|---|
| Stop: 9600 8N1, dark is idle, light is a 0 bit | The enhanced port of the stop half's CP2105; light when TXD is low and the chip is awake | fits |
| At the stop receiver at least −22.5 dBm wanted; window −24 to −10 | −20.5 at least into the fiber; at the pump −21.3 with one coupling at worst, −22.1 with two; at most −10.8 | fits, 1.2 or 0.4 dB to spare |
| One unbroken 50/125 µm cord; a coupling only where a wall makes it necessary, never more than two; reckoned at 3 m | about 20 m, one coupling at the wall | fits; **longer than the 3 m written there** |
| Measured before the first animal at 51 mA, with 4.4 V at the USB port, with the real cord | B10 and B11 | planned |
| The LED's current, 51 to 94 mA | the same circuit | fits; **the text names it for the kiosk only** |
| Wavelength | HFBR-1414TZ, 820 nm, 792 to 865 (the maker's sheet, read by wl-xreward), the same family on both ends. The interface states none | fits |
| Sleep or no USB: dark, no stop possible | the same, by the same gate | fits |
| Steady light of 50 ms to 2 s: a pause, `why=stop lock=0` | 0.3 s as a break in the daily trial. The break is switched by USB commands; how exact it is hasn't been measured | fits; B9 |
| Steady light of 2 s: locked. Each stop at least 3 s, 1 to 3 s of dark between | a break lasts until it is ended; no limit in the board | fits |
| Messages `HELLO`, `UNLOCK`: at least 20 ms of dark before, all within 500 ms | 9600 baud: about 1 ms a byte, so an `UNLOCK` of 60 bytes takes 63 ms | fits |
| One byte's light at most 0.94 ms, too short for a request (2.9 ms) if the plugs are swapped | at 9600 baud only: 9 bits at 9600 = 0.94 ms; the gate and transistor add under 1 µs (simulated) | fits |
| Magenta sleeve with the word STOP at both ends | section 8; **the word, too, not only the color** | to do at the cord |
| Two status ports, the same line on both; port 2 straight to the experiment computer | the status half reads port 2 | fits |
| Status: HFBR-1414TZ at the pump, 62 to 86 mA | −19.8 at least into the fiber; here −20.6 with one coupling, −21.4 with two | fits, 1.9 or 1.1 dB to −22.5 |
| 115200 8N1, dark when idle | light pulls the receiver's output low = 0 bit; dark = 1 | fits |
| The longest line, 500 bytes, 43 ms; buffer 512 | the board stores nothing; the chip passes bytes on. That none is lost at full length isn't measured | B12, with 500-byte lines |
| A line at least every 1.0 s (1.1 at most), every 250 ms during a run | nothing here depends on the pace | fits |
| Silence over 2.5 s is a fault | the board can't tell silence from its own fault, except when its port is gone | the watcher's: it calls itself blind after 5 s, its own setting |
| Dark spells of about 5 s (`wait`; every 10 minutes with `sensor` or `phase`) | that is the pump's **ready light, which this board doesn't see.** On the status fiber the line goes on, with `armed=0 why=wait` | nothing to do here |
| "Ready but dark": the ready light dark for 3 s while lines say `armed=1` | **the board can't show it:** it has no input for the ready light | wl-sync's box supplies it at the chair rig, as the interface says |
| No supply at the pump's fiber ports: the line goes on, `warn=ports`, `armed=1`, and the ready light is dark | passes through as text. **"Can't stop", not "blind":** the lines still come, but the pump's receivers have no supply. It can't hear a stop then, and gets no requests over fiber either | the watcher's |

**Where they differ, or the interface could say more.** Nothing the interface asks of the stop or the status is beyond the board. For wl-xreward's text: (1) section 8.6 describes a sender for the kiosk
only; the chair rig has the same one now, on this board, with its own USB cable. (2) The cord is reckoned at 3 m; here it is about 20 m, which costs 0.07 dB. (3) No wavelength is stated. (4) The
ready light doesn't come to this board.

## 7. Which port is which

Two CP2105 on one board, perhaps a kiosk's board on the same computer: only the serial number tells them apart. The stop half uses interface 00, the only one whose driver can hold a break;
the status half uses interface 01. The names hold after restarts and in any socket. A template, with the two numbers read at first plug-in:

```
SUBSYSTEM=="tty", ATTRS{idVendor}=="10c4", ATTRS{idProduct}=="ea70", ATTRS{serial}=="<stop half>", ENV{ID_USB_INTERFACE_NUM}=="00", SYMLINK+="wl-xcon-pump-stop", GROUP="wlx-watch", MODE="0660", ENV{ID_MM_DEVICE_IGNORE}="1", ENV{ID_MM_PORT_IGNORE}="1"
SUBSYSTEM=="tty", ATTRS{idVendor}=="10c4", ATTRS{idProduct}=="ea70", ATTRS{serial}=="<status half>", ENV{ID_USB_INTERFACE_NUM}=="01", SYMLINK+="wl-xcon-pump-status", GROUP="wlx-watch", MODE="0660", ENV{ID_MM_DEVICE_IGNORE}="1", ENV{ID_MM_PORT_IGNORE}="1"
```

UNVERIFIED until a real chip is read: that `ID_USB_INTERFACE_NUM` stands at this level, and that two chips have different numbers (bench step B8). If they were equal, the board isn't used. The
kiosk's own rule matches without a serial number, so it must never be installed on a chair rig's computer. A board that is swapped needs its two numbers entered.

## 8. Box, cables, labels

- **Box:** Hammond 1455J801, an aluminum extrusion that takes a 75 mm wide board in its slots; the board is 75 × 79 mm. Copper stays 3 mm from the slotted edges. The ST ports' nuts hold the
  board at the front. The two cut-outs for the USB sockets leave metal at least 1 mm away from both shells, so that the panel never joins the grounds; a plastic panel is as good.
- **USB:** two StarTech A-to-C cables (USB31AC1M, 1 m), at most 3 m long, because the peaks are calculated for 3 µH (section 4): wl-xarcade gets up to 10.3 V at 5 µH, about 5 m, with one capacitor open (passed on 2026-12-28; the chip bears 5.8). Never C-to-C: a C port may give 5.5 V, over the chip's 5.25 V. Both go into sockets of the computer itself, not one hub.
- **Every fiber bears the rig's name at both ends,** beside the words STOP or STATUS: crossed between two rigs, they lock or count the wrong pump, and nothing on the board shows it.
- **Fiber:** the stop cord wears a **magenta sleeve, `#C9187B`, with the word STOP,** at our end as at the pump's. The box says STOP with a magenta mark and STATUS, at the ST ports and at the USB sockets. An
  opaque cap covers the receiver's port when no cord is in. The same cap goes on the pump's stop port whenever its cord is out: the room's light can lock the pump.

## 9. Parts and price

`hardware/pump-link/bom.csv` is the list. DigiKey, read 2026-12-25: HFBR-1414TZ $31.91, CP2105 $5.70 (two per board), SN74LVC1G97 $0.31, cap $7.62, ST nut $0.82 (two): **$52.88 a board
from the parts whose price is known.** The receiver, the TPS60241, the rest, the box and the board itself are not priced: UNVERIFIED. For three rigs and a spare: four finished boards. The lab's usual
order at PCBWay is five boards with one assembled; here **four must be assembled**, or three sets of parts soldered by hand.

## 10. The bench

**First unit, before any pump is connected.** Light is judged with a power meter set to 820 nm or a second board's receiver, and an oscilloscope across R109.

| | Step | Pass |
|---|---|---|
| B1–B5 | No power; plug in ten times; computer off and asleep; restart; on without a program | no light longer than 1 ms |
| B6 | Open and close the port 100 times, at 9600 and 115200 | no light |
| B7 | Kill the program during a break | what happens is written down; dark after the next opening |
| B8 | Read both serial numbers and interface numbers; swap the cables; restart | different; the names stay with the halves |
| B9 | **Never during a session: with the pump connected this locks it, and a person must look at it and unlock it.** **With a pump only in the order below this table, `HELLO` first.** Without one: a break of 3 s, ten times one after another so that the parts are warm, then end it; and breaks of 0.3 s, measured | lit to the end each time, **and dark again**; 0.05 to 2 s for the short one. **On every assembled board,** during one break of 3 s: at the pad printed TXD (R106) 0.4 V or less, at AWAKE (R107) and GATE (R108) 3.0 V or more. The light is sent by `bench/stop_light.py` ([guide](../../../hardware/pump-link/docs/guide.md#send-the-light)): **only interface 00 of the STOP chip can hold a break** |
| B10 | LED current with the port at 4.4 V and at 5.25 V. **The tool for it:** a bench supply in place of the computer's 5 V, through a USB breakout that takes 5 V from outside and passes data and ground to the computer; set it with a meter at the breakout, the light on. **Again, with B11, after any foreign short on the raw 5 V** | 51 to 94 mA |
| B11 | **Before the first animal:** light at the pump's end of the real cord, its coupling in, with 51 mA in the LED (the port at 4.4 V) | −22.5 to −10 dBm |
| B12 | The receiver's 5 V with the port at 4.4 V; 115200 for an hour, with lines of 500 bytes | 4.75 to 5.25 V; no check sum fails |
| B13 | Unplug the status cable during a break, and the stop cable during status | the other half goes on |
| B14 | Resistances without power: R106, R107, R108; R103 ‖ R104 = 23.5 Ω, R203 ‖ R204 = 15 Ω; R110 = 100 Ω, R206 = 30 Ω | within 2 % where no chip is in parallel; else as the first good board |
| B15 | Then with the pump: a counted `HELLO`, 0.3 s of light, then the order below this table, with and without water | after 0.3 s `why=stop lock=0`, then `armed=1` again; the rest as below |
| B16 | On the spare board, no pump: unplugged, bridge C111 with a soldered wire, plug in for 15 minutes, and read the temperature of R103, C111 and C101; the same with C211, and with C205 for R206 | written down; no part or board turns brown. It settles what section 5 leaves open |
| B17 | **The board's 5 V with the stop lit,** at TP102 against TP101, the pump unplugged from the fiber **and the cap on the pump's open stop port** (the room's light can pause or lock it): a light of 10 s | **at least 4.2 V,** and at most 0.2 V under what was written down at first power-up in the same socket. Less: look at D101 and F101 |

**Once a year,** and after any repair: B9, B11, B14 and B17, by a person at the pump and outside any session. For B17 the pump's fiber is out and the cap is on the pump's stop port.

**The stop tried on the pump, in this order.** Once a year, after any repair, **for every new or spare pump, and after new pump software:**

1. **A `HELLO` that is counted:** the first number of `rx` is another than just before and isn't 0, `boot` is the same, and a second line says the same (IF 8.6). Not counted: stop here, and look at the fiber.
   Without this step swapped fibers would turn the light into doses: up to 3, about 0.2 mL, before the pump locks with `stuck` (IF 8.6, simulated there).
2. **3 s of light,** once, with no fiber pulled or put back since step 1.
3. **Passed only if a new line shows `why=stop` and a `lock` number that isn't 0.** `lock=0` was only a pause; no `why=stop` was no stop. Then send `HELLO`; until the cause is found, this pump can't be stopped from here.
4. **The unlock,** by the person at the pump, after looking at it: `lock=0`, then `armed=1` after about 5 s.

**Why 4.2 V:** a sound board at the worst corner has 4.27 V (section 5), and 4.2 V still give 49 mA, 0.2 dB under the 51 the light budget starts from. At a better port the leak shows first as the 0.2 V against the value written down.

**B17 guards the light, not the heat.** With only 0.3 Ω of fuse and cable, 0.2 V less already means about 0.67 A through D101, some 3 W. A warm box at the STOP end is a sign of its own (guide).

## 11. What a person must review

1. The fault table (section 5), above all the silent "can't stop" and the light that doesn't go dark.
2. That the status half can't send light, and that the halves share nothing.
3. **Open judgment: D101.** If the clamp fails to a leak between the fuse's hold and trip current, it makes 2.6 to 5.3 W for good, and the stop may become too weak: from a leak of 0.34 A (port at 4.4 V) its reserve is used up,
   and `HELLO` doesn't show that (section 5). Accepted for now; B17 looks for it once a year.
4. USB's 1.0 µF: read it in usb.org's own document, and judge whether capacitors behind a resistor count (section 4).
5. The named differences from the kiosk's block (section 3).
6. A foreign short on the raw 5 V that lets go at about 2 A or more (section 4, "The accepted case", with its table): accepted by the coordinating session on
   2026-12-27, because it takes something foreign on the board, what breaks shows at once or at the next `HELLO`, and no juice comes from it. The clamp stays two-way. The reviewer judges.
7. wl-xarcade's last change and its soft-ended capacitors, when its commit is on `main`.
8. The light's room of 1.2 dB with one coupling, once the real path is known.
9. The heat beside the 2 W resistors while a short lasts (section 5): copper areas are drawn, no temperature is known before B16.
10. The peaks closer than 15 % to a limit (section 4, the lab's measure): judged as nothing to cure.

**What the owner should hear with the order:**

- The clamp D101 on the stop half could make about 3 to 5 W and get very hot (well over 100 °C by its size; not measured) after one rare fault, when it fails to a leak instead of a dead short. The fuse F101 ends it
  above 1 A; below that, only pulling the STOP half's USB cable does. **The stop may become too weak. `HELLO` shows that within 10 minutes once it's so weak that the pump no longer hears it, unless the watcher is blind; it
  doesn't show a reserve that's used up.** Nobody is told of the heat. The box is metal and closed.
- A stop lost to a broken part is noticed within 10 minutes while status lines come, later while they don't; a few faults only by the daily trial (section 5).
- **The pump has no limit over time, so with a dead stop light nothing automatic ends a wild sender.** The watcher's stop at 50 mL in a minute goes through this very light. That takes two faults at once, a dead light and a wild sender. Then up to about 60 mL a minute can come, or
  about 66 if a dose turns out as large as 0.0725 mL (calculated; the weighed dose decides). The watcher's loudest alert comes after about a minute, and the juice goes on until a person switches the pump off at its box.
- One wild sender alone, with short pauses, can give 1.7 to 2.7 L an hour (calculated) and stay below the watcher's 50 mL in a minute. Then only a warning comes, light or no light, and a person has to stop it.
- The watcher isn't in use yet, and its alerts reach nobody outside the room until the alert through wl.works (XC-744) is built.
- Once a year, and for every new or spare pump and after new pump software, a person tries a stop of 3 s at the pump and unlocks it, outside any session: nothing else proves that the pump really locks.

This board is not in the list of welfare-critical code in `docs/design/architecture.md`; whether hardware belongs there is the PI's to say.
