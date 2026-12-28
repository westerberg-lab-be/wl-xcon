# pump-link

**The chair rig's USB board for the juice pump: it sends the pump's stop light, and reads the pump's second status port.** One per chair rig, at the task computer.

> [!IMPORTANT]
> **Designed, not built, not ordered.** Every figure here is calculated, simulated or from a data sheet; none has been measured on a real board.

![The board from above, with its main parts named](docs/board-top.webp)

[Open the 3D model](model/pump-link.stl) to turn it in your browser · [in color, and what is simplified](model/README.md) · [the back of the board](docs/board-bottom.webp)

## At a glance

| | Stop half | Status half |
|---|---|---|
| **Does** | steady light = stop: 50 ms pauses the pump, 2 s locks it; a flicker may do neither | receives the pump's line, at least once a second |
| **Light** | sends, 820 nm, ST plug, 50/125 µm fiber | receives, the same. It has no light of its own |
| **Serial** | 9600 baud, a break is the steady light | 115200 baud |
| **At rest** | dark, also while the computer sleeps, restarts or is off | – |
| **LED current** | 51 to 94 mA | – |
| **Room in the light budget** | 1.2 dB, 20 m and one coupling at its worst | 1.9 dB |
| **From USB** | up to 115 mA | up to 42 mA |

Board 75 × 79 mm, two layers, for a Hammond 1455J801 box. **The halves share no part, no supply and no ground:** each has its own USB socket and cable.

![How the two halves connect the task computer and the pump](docs/diagram.svg)

## Read

| If you want to | Read |
|---|---|
| connect, build or first power one | [Guide](docs/guide.md) |
| know why it is made so, what each fault does, and the bench test | [Design document](../../docs/superpowers/specs/2026-12-27-pump-link-design.md) |
| send the stop light by hand, or test both halves with one fiber | [Guide, "Send the light"](docs/guide.md#send-the-light) |
| buy the parts | [`bom.csv`](bom.csv) |

## How complete it is

As of board commit `0d8637ab`, 2026-12-28:

| | State |
|---|---|
| Unconnected wires | **none** |
| KiCad's rule checks (circuit, board, board against circuit) | **clean** (`gen/check.py`) |
| Distance between the halves | **4 mm** on both sides, ground areas and vias included; the rule asks for 3 mm |
| Part numbers | **every part has one** ([`bom.csv`](bom.csv)); stock and prices are checked again when ordering |
| 3D bodies | **every part has one**; three are simplified ([which](model/README.md)) |
| Printed texts | **clear of vias and pads;** TXD, AWAKE and GATE stand at the pads measured on every board |
| Simulations | **done,** with settled time steps and the board's own tracks; not yet held against a real board |
| Order files | **not made:** they come after the review, from one commit |
| Independent review | **done, 2026-12-28: no fault left on the board** (read at `c13ec38b`, board as here). It is read again only if copper or a part changes. Still to judge: [what a person must review](../../docs/superpowers/specs/2026-12-27-pump-link-design.md#11-what-a-person-must-review) |
| Frozen | **no:** it waits for the kiosk board's version of the shared circuit to reach wl-xarcade's `main` |
| Built and measured | **no** |

**The pump has no limit over time, and the watcher, a program not in use yet, stops it through this board's light.** If the light is dead, nothing automatic ends a wild sender: a person must switch the pump off at its box ([design, section 5](../../docs/superpowers/specs/2026-12-27-pump-link-design.md#5-one-fault-at-a-time)).

Still open, and accepted for now: the clamp D101 can get very hot after one rare fault, and may then make the stop too weak; a foreign short on the raw 5 V that slips off again can kill a chip; the temperature beside the resistors in a lasting short isn't known (bench step B16).

## Make the files again

Every KiCad file here is generated. Change `gen/circuit.py`, then:

    python3 hardware/pump-link/gen/generate.py
    python3 hardware/pump-link/gen/route.py --krt <KiCadRoutingTools checkout>
    python3 hardware/pump-link/spice/run.py
    python3 hardware/pump-link/spice/peaks.py
    python3 hardware/pump-link/gen/check.py
    python3 hardware/pump-link/gen/pictures.py

When only a value or a printed text changed, `route.py --prints` carries it into the routed board and leaves its copper as it is; it refuses if a pad moved.

They need KiCad 10, ngspice, Pillow and rsvg-convert. `tests/test_pump_link.py` needs none of them.

`gen/kicad_sch.py` and `gen/kicad_pcb.py` are vendored from the lab's wl-pcbr (their headers name the commit). `lib/` holds four symbols and two footprints from the lab's wl-xarcade
(`board-rev-2`, `2af4c84`) and a symbol for the TPS60241.
