# The pump link: the chair rig's board for the pump's stop light and second status port

**Status, 2026-12-27: drawn, not frozen, not ordered.** The stop half copies wl-xarcade's kiosk circuit (its branch `board-rev-2` at `2af4c84`). One place there awaits its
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
| Pump's rule | 50 ms of light pauses, 2 s locks | a line at least every 1.0 s |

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

- **Both halves:** USB-C socket (USB 2.0), clamps on 5 V and data, a 0.50 A resettable fuse, 30 Ω ‖ 30 Ω (2 W each) in front of the CP2105, which makes its own 3.45 V.
- **Stop:** the chip's TXD and its sleep output go into one gate (SN74LVC1G97). The light is on only when TXD is low **and** the chip is awake. A transistor then lights the LED
  through 43 Ω. Three resistors hold it dark while nothing drives: R106, R107, R108.
- **Status:** the receiver is stated for 4.75 to 5.25 V only, and USB may give less. A TPS60241 makes 4.875 to 5.125 V for it from 3.0 to 5.5 V (TI SLVS372C). Its data reach the
  chip through a Schmitt trigger. This half has no light source, and nothing is connected to its chip's outputs.
- **Every capacitor is soft-ended** (flexible termination), the lab's standard for new boards since 2026-12-27. It matters most for C106 and C107, straight across the stop half's
  5 V (wl-xarcade's C39 and C40). All are X7R, 10 %, wl-xarcade's choice of 2026-12-27, **not yet seen by its second reviewer**: KEMET C0603X104K5RACTU (100 nF, 50 V), Murata
  GCJ188R71E105KA01D (1 µF, 25 V; sheet read by wl-xarcade, not by this repository), KEMET C0805X475K3RACTU (4.7 µF, 25 V).
- **USB allows 10 µF behind one plug.** Every capacitor counted at 10 % over its value, the converter's flying ones too: 8.8 µF on the stop half, 8.0 µF on the status half. So C106
  never becomes 10 µF.
- **Never program the CP2105's one-time memory.** It can turn the sleep output's sense round, and the light would then be on at sleep.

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
| Converter's input at 4.4 V | 3.73 V | | | 3.0 V |
| CP2105's supply at 4.4 V, and with one 30 Ω open | 3.99 V, 3.68 V | | | 3.0 V |
| Plug-in: the 5 V behind the fuse / at the chip | | 6.6 / 5.25 V | 8.9 / 5.3 V | 25 / 5.8 V |

By hand, with the LED's least and greatest voltage at 60 mA held for every current, the light is 51 to 94 mA, a little wider than simulated; the light budget uses 51. The plug-in ring is on the light's own 5 V
(R109, C106, C107), whose parts bear 25 V or are resistors.

### Capacitance left at the supply pins

Least = value × 0.90 (tolerance) × 0.85 (X7R from −55 to 125 °C), **before** the loss to the voltage across it. That loss is **UNVERIFIED** for the 1 µF type: no
maker's curve has been read, so the last column says how much it may take. Most = value × 1.10. For the two KEMET types it was read from the maker's simulator by wl-sync's session
(as wl-xarcade passed it on 2026-12-27, **not yet second-checked**): 0.1 µF keeps 98.7 nF typical and 75.5 nF at worst at 5 V; the 4.7 µF keeps 2.8 and 2.1 µF at 5 V.

| Pin | At | Capacitors | Least before bias / most | The sheet asks | Bias may take |
|---|---|---|---|---|---|
| CP2105 REGIN, both halves | up to 5.25 V | C101; C201: 1 µF | 0.77 / 1.1 µF | as drawn, no minimum given; read by wl-xarcade, 2026-12-27: 1 µF (CP2105 Rev. 1.2, Figure 8, p. 18) | no limit given |
| CP2105 VDD, the regulator's output, stop | 3.3 to 3.6 V | C102, C103: 2 × 1 µF; C104, C105: 2 × 0.1 µF | 1.53 / 2.4 µF (least without the 0.1 µF) | as drawn, no minimum given; the same source: 1 to 5 µF, and 0.1 µF | 35 %, to stay in the drawn range |
| CP2105 VDD, status | the same | C202, C203; C204, C210 | the same | the same | 35 % |
| TPS60241 input | 3.7 to 5.3 V | C205: 1 µF | 0.77 / 1.1 µF | nominal only, no minimum given: 1 µF (TI SLVS372C, 6.3) | no limit given |
| TPS60241 flying | up to 5 V | C206, C207: 1 µF each | 0.77 / 1.1 µF | nominal only, no minimum given: 1 µF | no limit given |
| TPS60241 output | 5 V | C208: 1 µF, C209: 0.1 µF | 0.77 / 1.2 µF | nominal only, no minimum given: 1 µF | no limit given |
| **HFBR-2412TZ supply** | 5 V | C209: 0.1 µF (C208's 1 µF is on the same net, 25 mm away) | 0.077 / 0.11 µF | nominal, no minimum given: "It is essential that a bypass capacitor (100 nF ceramic) be connected from Pin 2 (VCC) to Pin 3 (circuit common)" (AV02-0176EN p. 25, as wl-xmultitap's parts paper quotes it) | no limit given |
| SN74LVC1G97 supply | 3.45 V | C105: 0.1 µF | 0.077 / 0.11 µF | recommended, no minimum given: 0.1 µF (TI SCES416O) | no limit given |
| SN74LVC1G17 supply | 3.45 V | C210: 0.1 µF | 0.077 / 0.11 µF | recommended, no minimum given: 0.1 µF (TI SCES351Y) | no limit given |
| LED driver Q101 and HFBR-1414TZ; TPD2E2U06; CDSOD323-T08C | | C106, C107 at R109 | | no smallest value found: Q101 is a bare transistor; TI SLLSEG9C names none; the LED's and the clamp's sheets weren't read for this | – |

TI's own table of recommended parts names a 1 µF, 10 %, X7R capacitor for all four places, the same class as ours (SLVS372C, Table 2). The CP2105's Table 5 and section 10 state
no capacitance, tolerance or ESR (wl-xarcade, the same reading), so C101 and C201 stay one 1 µF each.

**The four 0.1 µF bypasses stay as they are** (C104, C105, C209, C210; decided 2026-12-27). No sheet calls the value a minimum, and larger ones use up the room under USB's 10 µF.
At 5 V 75.5 nF are left at worst. If wl-xarcade decides otherwise for its C35, C209 follows, on the same land.

**C106 is the stop light's own reserve,** which no sheet asks for. Simulated with 2.0 µF left, 0.8 and 1.6 µH of cable, a steady light coming on, at the port's 4.4 and 5.25 V: the light
is within 2 % of its level from the first microsecond (at least 51.6 and 84.3 mA), and the chip's supply stays at 4.0 V or more, where its regulator takes 3.0: no reset. Plugging in rings to 8.9 V
on that 5 V, whose parts bear 25 V or more, and to 5.25 V at the chip. The supply comes from the cable; the reserve only smooths the first moment.

**VDD is the place to watch.** wl-xarcade works out what its C37 and C38 keep at 3.45 V and may choose another type on the same land; C102, C103, C202 and C203 then become the same.
The board isn't frozen before that.

### What each part sees at plug-in

Simulated over 0.8 to 3 µH of cable and 0.3 to 1.1 µF left of each 1 µF. The highest voltage, against the highest permitted:

| Part | Port 5.25 V | Port 5.5 V | Permitted |
|---|---|---|---|
| **TPS60241 input,** behind R206 (30 Ω) | 5.24 V | 5.49 V | 6.0 V absolute, 5.5 V recommended (TI SLVS372C, 6.1, 6.3). **Without R206 it would be 9.3 V** |
| CP2105, behind 15 Ω, both halves | 5.3 V | 5.5 V | 5.8 V absolute; 5.25 V recommended, so A-to-C cables only |
| **Status half, raw 5 V** (F201, D201, R203, R204, R206) | 5.4 V | 5.7 V | below D201's 8.0 V standoff: it doesn't conduct |
| **Stop half, raw 5 V,** 2.0 µF left at C106 | 8.9 V | 9.3 V | as below |
| – C106, C107 | | | 25 V, 50 V |
| – F101 | | | 24 V |
| – Q101, through the dark LED | | | 30 V |
| – D101, the clamp | | | stands off 8.0 V, conducts from 8.5 V: it takes the tip of the ring, as it is meant to (13.4 V at most at 1 A, Bourns). Left out of the simulation, so the real tip is lower |

The status half's raw 5 V hardly rings, because no capacitor hangs on it directly: every one stands behind 15 or 30 Ω. The data clamps U102 and U202 aren't on the 5 V. **No remedy is needed;
R206 is the remedy, and a test holds it.** The stop half's ring is the kiosk's too.

**Where the ceramics stand.** A bent board cracks them, so every one is at least 10 mm from the board's edges, and C106 and C107 lie along the nearest one. The board has no screws, and
the nearest nut is on a fiber port, more than 10 mm from C209. The rules of thumb are 10 mm (Murata's, passed on to us) and 5 mm at least (Vishay's, the same); neither was read at its source.

## 5. One fault at a time

"Seen" says who notices, and when at the latest. **HELLO** is the watcher's question to the pump, at every session start, at each opening and every 10 minutes. **Daily** is its 0.3 s of
real light, which passes only when the pump reported the stop and was ready again afterwards. "Blind" pauses the chair until lines are back or a named person goes on; "can't stop" lets
rewards go on with a standing alert.

### The computer's states

| State | Stop light | Bench step |
|---|---|---|
| No power, cable out | dark: nothing can light it | B1 |
| Plugging in; the chip starting or in reset | dark: the sleep output is held low by R107, the gate by R108 | B2 |
| Computer off with USB power on, or asleep | dark: the chip is suspended and closes the gate | B3 |
| Restarting | dark: as asleep, then as starting | B4 |
| On, no program has the port open | dark: TXD rests high | B5 |
| A program opens or closes the port, sets another speed | dark, unless it sends. Bytes at 9600 give at most 0.94 ms of light each, far below 50 ms | B6 |
| The program dies while the light is on | **the break may stay until the port is closed or opened again.** The pump locks after 2 s: the safe side. The watcher ends a break at each opening | B7 |
| The computer hangs while the light is on | it stays lit, the pump locks | – |

### Cables, fibers and the wrong port

| Fault | The pump | Seen |
|---|---|---|
| Stop half's USB cable out, its fuse open, its supply shorted | runs; can't be stopped from here | at once: the port is gone, "can't stop" |
| Status half's USB cable out, fuse open, supply shorted | runs; **the stop still works** | at once: the port is gone, "blind" |
| One cable's ground open | only that half ends | at once: its port is gone |
| **The two USB cables swapped** at the board or the computer | nothing changes: the serial number goes with the half | nothing to see |
| A program opens the status half to send a stop | no light: there is no sender, and its receiving port refuses a break (Linux driver `cp210x`, read 2026-12-27) | HELLO isn't counted |
| Computer's 5 V low, 4.4 V | works, 51 mA | – |
| Both halves' 5 V off together (the computer's hub) | runs; no stop, no status | at once: both ports gone |
| Stop fiber out, broken, dirty | can't be stopped | HELLO, 10 minutes at most |
| Status fiber out, broken, dirty | the stop works | 5 s: "blind" |
| **The two plugs swapped** at our end or the pump's | no stop, no status; nothing moves | at once: "blind"; HELLO |
| **Stop plug in the pump's reward port** | a HELLO may ask for a dose; a stop doesn't stop | HELLO isn't counted. Prevented by the magenta sleeve and label |
| Fiber of 62.5/125 µm | up to 4 dB too much light may blind the pump's receiver (UNVERIFIED) | HELLO, perhaps. Prevented by the parts list |

### The stop half's parts (kiosk's reference)

| Fault | The stop light | Seen |
|---|---|---|
| D101 (D16), C106 (C39), C107 (C40) or the socket's 5 V shorted; F101 (F3) open | can't light | at once: port gone |
| C101 (C36) shorted; R103 and R104 then carry 0.93 W each and stay whole | can't light | at once: port gone |
| U101 dead, U102 shorted, a data line open; C102 to C105 or U103's supply shorted | can't light | at once: port gone |
| **Light stuck on:** Q101 (Q5) shorted drain to source; U103 (U21) output stuck high or bridged to its supply; U101's TXD stuck low | lit while the computer is on. The pump stops after 50 ms and locks after 2 s; no unlock gets through | at once, `why=stop`. The watcher's own message names this board, so nobody swaps a healthy pump |
| **Silent, can't stop:** R109 (R72) open; the LED open, shorted or dim; Q101 open or its gate to ground; U103 dead, pin 1, 2, 4 or 5 open, bridged 1–2 or 5–6; U101 pin 5, 13 or 17 open; R106, R107 or R108 (R74, R76, R73) shorted | no light at the pump | HELLO, 10 minutes at most |
| **Silent, may not go dark:** U103 pin 3 or 6 open, Q101's gate open | may light at rest or stay lit after a stop | daily, which asks for dark again; or at once if it lights |
| R109 shorted | dark at rest; the first light drives the LED far past 100 mA until it opens | HELLO |
| R103 or R104 (R75, R77) open | works | **not noticed.** Harmless alone. First unit and yearly check |
| R106, R107 or R108 (R74, R76, R73) open | works; dark no longer sure while the chip starts: a flash, not 2 s | **not noticed.** Harmless alone. First unit and yearly check |
| R103 or R104 shorted | works; the next plug-in may ring the chip's supply to 6.6 V and kill it | then: port gone |
| R101 or R102 open | with an A-to-C cable the port works | not noticed, harmless |

### The status half's parts

None of these can light the stop, or reach the stop half.

| Fault | The status | Seen |
|---|---|---|
| D201, C201 to C204 or C210 shorted; F201 open; U201 or U202 dead | none | at once: port gone |
| R206 open; C205, C206, C207 or C208 shorted; U203 dead, off or a pin open; C209 shorted | none: the receiver has no supply | 5 s: "blind" |
| U204, U205 or R207 open or dead; `STAT_DATA` or `STAT_RXD` shorted | none | 5 s: "blind" |
| U203 gives too much or too little, or C208 or C209 is open | bytes may break; every line has a check sum | "blind" if lines fail; else not noticed, and harmless |
| R203 or R204 open | works | not noticed. First unit and yearly check |

### Cracked capacitors: a soft short that heats for good

The fuse holds 0.50 A for good and need not trip below 1.00 A (Bourns MF-MSMF, 23 °C). The computer's port may allow as much. Without the fuse's own resistance, at 5.25 V:

| Capacitor | Most heat for good | What is done |
|---|---|---|
| **C106, C107** on the 5 V behind the fuse | **2.6 W at the hold current; under 5.3 W just below the trip.** wl-xarcade counts 3.7 W for C39, C40 | soft-ended; no other limit |
| C101, C201 behind 15 Ω; C102 to C105, C202 to C204, C210 behind the chip's regulator too | 0.46 W | soft-ended. At the most heat the chip has half its supply and the port is gone; a weaker short may go unnoticed at a little less heat |
| C205 behind 30 Ω; C206 to C209 behind the converter too | 0.23 W | soft-ended |
| Before the fuse | no capacitor stands there | – |

**Before the fuse stands D101/D201, the clamp** (the kiosk's D16 likewise). If it fails to a soft short, only the computer's port limits the current. It is a semiconductor, not a
ceramic that cracks, and a full short makes the port vanish. It stands before the fuse in the reviewed circuit; this board does the same.

**The worst that is left:** a silent "can't stop" for up to 10 minutes between two HELLO, and a light that doesn't go dark, seen at the daily test. Both were accepted in the watcher's design.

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

**The real path fits at its worst:** from the computer's rack outside the room to the pump at the booth, about 20 m, with one coupling at the wall; even two fit. A third would not. A loss
at the cord's own two end plugs is already in the makers' figures. The most light, −10.8 dBm without any loss, stays under −10.

**No more current:** 39 Ω would give 0.4 dB more, but up to 104 mA at 5.5 V, over the LED's 100 mA. **Fiber: 50/125 µm (OM2 to OM4) with ST plugs, never 62.5/125.**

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
- **USB:** two StarTech A-to-C cables (USB31AC1M, 1 m), never C-to-C: a C port may give 5.5 V, over the chip's 5.25 V. Both go into sockets of the computer itself, not one hub.
- **Fiber:** the stop cord wears a **magenta sleeve, `#C9187B`,** at our end as at the pump's. The box says STOP with a magenta mark and STATUS, at the ST ports and at the USB sockets. An
  opaque cap covers the receiver's port when no cord is in.

## 9. Parts and price

`hardware/pump-link/bom.csv` is the list. DigiKey, read 2026-12-25: HFBR-1414TZ $31.91, CP2105 $5.70 (two per board), SN74LVC1G97 $0.31, cap $7.62, ST nut $0.82 (two): **$52.88 a board
from the parts whose price is known.** The receiver, the TPS60241, the rest, the box and the board itself are not priced: UNVERIFIED. For three rigs and a spare: four finished boards. The lab's usual
order at PCBWay is five boards with one assembled; here **four must be assembled**, or three sets of parts soldered by hand.

## 10. The bench

**First unit, before any pump is connected.** Light is judged with a power meter for 850 nm or a second board's receiver, and an oscilloscope across R109.

| | Step | Pass |
|---|---|---|
| B1–B5 | No power; plug in ten times; computer off and asleep; restart; on without a program | no light longer than 1 ms |
| B6 | Open and close the port 100 times, at 9600 and 115200 | no light |
| B7 | Kill the program during a break | what happens is written down; dark after the next opening |
| B8 | Read both serial numbers and interface numbers; swap the cables; restart | different; the names stay with the halves |
| B9 | Break of 3 s, then end it | lit, **and dark again** |
| B10 | LED current with the port at 4.4 V and at 5.25 V | 51 to 94 mA |
| B11 | Light at the far end of the real path | −22.5 to −10 dBm |
| B12 | The receiver's 5 V with the port at 4.4 V; 115200 for an hour | 4.75 to 5.25 V; no check sum fails |
| B13 | Unplug the status cable during a break, and the stop cable during status | the other half goes on |
| B14 | Resistances without power: R106, R107, R108; R103 ‖ R104, R203 ‖ R204 = 15 Ω | within 2 % where no chip is in parallel; else as the first good board |
| B15 | Then with the pump: HELLO, 0.3 s of light, a lock, an unlock, with and without water | as the interface says |

**Once a year,** and after any repair: B9, B11 and B14.

## 11. What a person must review

1. The fault table (section 5), above all the silent "can't stop" and the light that doesn't go dark.
2. That the status half can't send light, and that the halves share nothing.
3. wl-xarcade's last change and its soft-ended capacitors, those at VDD above all, when its commit is on `main`.
4. The light's room of 1.2 dB with one coupling, once the real path is known.

This board is not in the list of welfare-critical code in `docs/design/architecture.md`; whether hardware belongs there is the PI's to say.
