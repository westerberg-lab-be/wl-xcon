# Using, building and first powering the pump link

Designed, not built: nothing here has been tried on a real board. Why it is made this way, and what each fault does, is in the
[design document](../../../docs/superpowers/specs/2026-12-27-pump-link-design.md).

## Use

| Connection | At the box | Goes to |
|---|---|---|
| STOP, USB | USB-C | the task computer, its own socket, StarTech A-to-C cable |
| STATUS, USB | USB-C | another socket of the same computer, not the same hub |
| STOP, light | ST port with the **magenta** mark | the pump's stop port, magenta sleeve with the word STOP at both ends |
| STATUS, light | ST port | the pump's second status port |

- Only 50/125 µm fiber (OM2 to OM4), **never 62.5/125**. Only A-to-C USB cables, **never C-to-C, never longer than 3 m:** a longer one may kill the USB chip at a short or at plug-in (peaks are calculated for 3 m; wl-xarcade gets up to 10.3 V at about 5 m with one cracked capacitor, and the chip bears 5.8 V).
- **Never touch the open board with a probe or a tool while it's plugged in; the lid stays on in use.** A short that slips off again can kill the USB chip.
  After any such short, even if all seems well: bench steps B10 and B11 again before the next session.
- **The rig's name stands on both ends of every fiber.** Crossed between two rigs, our stop locks the other rig's pump and ours goes on. After any change of fibers, try the stop at one rig at a time.
- **When the stop fiber is out at the pump, put the cap on the pump's stop port.** The room's light can pause or lock the pump.
- The two light plugs fit each other's ports, and the pump's reward port. Go by the magenta mark.
- The two USB cables may be swapped: the computer knows each half by its serial number.

| The computer says | Look at |
|---|---|
| Blind (no status) | the STATUS half: its USB cable, then its fiber. The stop still works |
| Can't stop | the STOP half: its USB cable, then the magenta fiber. **If the box is warm at the STOP end, or the port comes and goes: D101,** as in the row on the warm box below. If too much juice comes, **switch the pump off at its box: nothing automatic ends it then,** because the pump has no limit over time and the watcher stops it through this light |
| Can't stop, and the pump's line says `warn=ports` | the pump, not this board: its fiber ports have no supply, so it hears neither a stop nor a request over fiber. If no juice comes, swap the pump |
| A stop was sent, but no `why=stop` shows | the watcher sends `HELLO`; **switch the pump off at its box.** A light that flickers may neither pause nor lock it |
| The pump locks though nothing stopped it, and won't unlock | this board's stop light may be stuck on. Unplug the STOP half's USB cable; if the pump then unlocks, change this board, not the pump |
| Nothing, but the box is warm at the STOP end | pull the STOP half's USB cable: **the pump can't be stopped from the computer until it is back.** But with a leaking D101 **the stop may become too weak** anyway: `HELLO` shows that within 10 minutes once it's so weak that the pump no longer hears it, unless the watcher is blind; it doesn't show a reserve that's used up. Let it cool, open the box and look at **D101,** the small black part beside the fuse F101. If it is brown, or hot again within a minute of plugging in, don't touch it, and change the board. Then look at R110, the third large resistor from the USB socket, marked 1000: warm means C106 is cracked. R109, R103 and R104 are warm in use: that is right |

## Build

1. Board and parts: [`bom.csv`](../bom.csv). Order files don't exist yet: they are made after the review.
2. Solder the two fiber ports last, flat on the board, by hand: they have pins, and their faces must meet the front panel together. Sender (HFBR-1414TZ) at STOP, receiver (HFBR-2412TZ) at STATUS. **They look alike: read the print.**
3. Slide the board into the slots of a Hammond 1455J801. In the rear panel, cut one opening for each USB socket, with at least 1 mm of air around each shell: **the panel must not join the two shells.** In the front panel, two holes for the ports; their nuts hold the board.
4. Mark the panels STOP and STATUS at both ends, STOP with a magenta mark (`#C9187B`). Put the opaque cap on the receiver's port.
5. **Never program the USB chips' one-time memory.** It can turn the light on while the computer sleeps.

## First power-up, without a pump

Have a meter, an oscilloscope and a way to see 820 nm light (a power meter set to 820 nm, or a phone camera that shows it). **Don't look into the port.**
**For each measurement: unplug, solder thin wires to the pads, clip the leads to the wires, then plug in. Never move a lead while the board is plugged in.** Clips don't hold on parts this small.

1. Without power: 5 V to ground isn't shorted on either half (TP102 to TP101, TP202 to TP201), and the two grounds aren't connected (TP101 to TP201).
   The 3.45 V isn't shorted to ground either (TP103 to TP101, TP204 to TP201). A meter shows the capacitors filling first; wait a second.
2. Plug in the STOP half alone. 3.45 V (3.3 to 3.6) at TP103. The light is dark, and stays dark while you unplug and plug in ten times.
3. Plug in the STATUS half alone. 3.45 V (3.3 to 3.6) at TP204, 4.75 to 5.25 V at TP203.
4. With one half plugged in at a time, read its serial number (the first command below) and write it down as STOP or STATUS. Enter both in the port rule (design document, section 7).
5. No pump connected yet: 3 s of light would lock it, and a person would have to unlock it there. Send 3 s of light (below): light, **and dark again after it**. The voltage across R109 divided by 43 Ω is 51 to 94 mA.
   **On every assembled board, during the 3 s of light:** hold the board with the USB sockets at the top. The three pads have their names printed beside them.

   | Print | Pad | Lit |
   |---|---|---|
   | **TXD** | R106, right pad | at most 0.4 V |
   | **AWAKE** | R107, left pad | at least 3.0 V |
   | **GATE** | R108, left pad | at least 3.0 V |

   Each against GND (TP101). Anything else can be a solder bridge.
6. **The board's 5 V with the stop lit,** at TP102 (printed 5V) against TP101, with 10 s of light and no pump on the fiber: **at least 4.2 V.** Write the value and the socket down. Once a year again, with the pump unplugged from the fiber **and the cap on the pump's open stop port:**
   under 4.2 V, or more than 0.2 V under the first value, look at D101 and F101. A clamp that leaks makes the stop weaker, and nothing else shows it reliably before the stop fails.
   This check guards the light, not against heat: 0.2 V less can already mean some 3 W in D101. A warm box counts on its own.
7. **Both halves with one fiber, no pump:** one 50/125 cord from STOP to STATUS, both USB cables in, then the loop test below. Text must arrive at 9600 and at 115200, and again after a break.
8. Then the whole bench list, B1 to B17, in the design document, section 10. No pump and no animal before it is passed.
   For B10 the port must give 4.4 V: use a bench supply through a USB breakout that takes its 5 V from outside and passes data and ground on to the computer.

## Send the light

On the Linux computer, from the repository's folder. Stop the juice watcher first: the script takes the same lock on the port, and refuses while the watcher holds it. [`bench/stop_light.py`](../bench/stop_light.py) finds the chip by its serial number, and ends the light in every way out it can catch, Ctrl-C, Ctrl-Z and Ctrl-\\ included.

**Who may run it:** once the port rule is installed, only the group `wlx-watch` may open the ports, which is the watcher's own user. Put `sudo -u wlx-watch` before each command below; listing the chips needs no rights.

> [!WARNING]
> **2 s of light lock a connected pump,** and a person must unlock it there; 50 ms pause it. Never during a session.

**With a pump on the fiber, always in this order.** Once a year, after any repair, for every new or spare pump, and after new pump software:

1. **`HELLO` must be counted first.** The script can't send it; the watcher does when it opens the port. If the console says "can't stop", go no further. With swapped fibers the light could give up to 3 doses instead of a stop.
2. Stop the watcher, touch no fiber, and send **3 s of light,** once.
3. Start the watcher again and read the pump's line. **Passed only if it shows `why=stop` and a `lock` number that isn't 0.** Otherwise the pump can't be stopped from here: look for the cause before any session.
4. Look at the pump, then unlock it.

| To | Command |
|---|---|
| list the chips and their serial numbers | `python3 hardware/pump-link/bench/stop_light.py` |
| light for 0.3 s | `python3 hardware/pump-link/bench/stop_light.py --serial <STOP half> 0.3` |
| light for 3 s | `python3 hardware/pump-link/bench/stop_light.py --serial <STOP half> 3` |
| end a light that was left on | `python3 hardware/pump-link/bench/stop_light.py --serial <STOP half> --dark` |
| loop test, no pump; it sends 0.3 s of light too, and asks first | `python3 hardware/pump-link/bench/stop_light.py --serial <STOP half> --loop <STATUS half>` |

- **Only interface 00 of the STOP half's chip can hold a break.** The script takes no other. Given the STATUS half's number, it lights nothing: that half has no light.
- **`kill -9`, `kill -STOP` and a crash can't be caught, and the light may stay on: pull the STOP half's USB cable.**
- The script is tested against a stand-in, not yet with a real board.
