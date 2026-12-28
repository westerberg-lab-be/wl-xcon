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

- Only 50/125 µm fiber (OM2 to OM4), **never 62.5/125**. Only A-to-C USB cables, at most 3 m, **never C-to-C**.
- **Never touch the open board with a probe or a tool while it's plugged in; the lid stays on in use.** A short that slips off again can kill the USB chip.
- **The rig's name stands on both ends of every fiber.** Crossed between two rigs, our stop locks the other rig's pump and ours goes on. After any change of fibers, try the stop at one rig at a time.
- **When the stop fiber is out at the pump, put the cap on the pump's stop port.** The room's light can pause or lock the pump.
- The two light plugs fit each other's ports, and the pump's reward port. Go by the magenta mark.
- The two USB cables may be swapped: the computer knows each half by its serial number.

| The computer says | Look at |
|---|---|
| Blind (no status) | the STATUS half: its USB cable, then its fiber. The stop still works |
| Can't stop | the STOP half: its USB cable, then the magenta fiber. If too much juice comes, switch the pump off at its box |
| The pump locks though nothing stopped it, and won't unlock | this board's stop light may be stuck on. Unplug the STOP half's USB cable; if the pump then unlocks, change this board, not the pump |
| Nothing, but the box is warm at the STOP end | pull the STOP half's USB cable: **the pump can't be stopped from the computer until it is back.** Let it cool, open the box and look at **D101,** the small black part beside the fuse F101. If it is brown, or hot again within a minute of plugging in, don't touch it, and change the board. Then look at R110, the third large resistor from the USB socket, marked 1000: warm means C106 is cracked. R109, R103 and R104 are warm in use: that is right |

## Build

1. Board and parts: [`bom.csv`](../bom.csv). Order files don't exist yet: they are made after the review.
2. Solder the two fiber ports last, flat on the board, by hand: they have pins, and their faces must meet the front panel together. Sender (HFBR-1414TZ) at STOP, receiver (HFBR-2412TZ) at STATUS. **They look alike: read the print.**
3. Slide the board into the slots of a Hammond 1455J801. In the rear panel, cut one opening for each USB socket, with at least 1 mm of air around each shell: **the panel must not join the two shells.** In the front panel, two holes for the ports; their nuts hold the board.
4. Mark the panels STOP and STATUS at both ends, STOP with a magenta mark (`#C9187B`). Put the opaque cap on the receiver's port.
5. **Never program the USB chips' one-time memory.** It can turn the light on while the computer sleeps.

## First power-up, without a pump

Have a meter, an oscilloscope and a way to see 820 nm light (a power meter set to 820 nm, or a phone camera that shows it). **Don't look into the port.**
**For each measurement: unplug, clip the leads to the test pads, then plug in. Never move a lead while the board is plugged in.**

1. Without power: 5 V to ground isn't shorted on either half (TP102 to TP101, TP202 to TP201), and the two grounds aren't connected (TP101 to TP201).
   A meter shows the capacitors filling first; wait a second.
2. Plug in the STOP half alone. 3.45 V at TP103. The light is dark, and stays dark while you unplug and plug in ten times.
3. Plug in the STATUS half alone. 3.45 V at TP204, 4.75 to 5.25 V at TP203.
4. Read each chip's serial number and enter both in the port rule (design document, section 7).
5. No pump connected yet: 3 s of light would lock it, and a person would have to unlock it there. Send a break of 3 s on the stop port: light, **and dark again after it**. The voltage across R109 divided by 43 Ω is 51 to 94 mA.
   **On every assembled board, during the 3 s of light:** at most 0.4 V at R106's pad toward U101 (TXD), and at least 3.0 V at R107 (awake) and at R108 (gate), each at the pad that isn't ground. Anything else can be a solder bridge.
6. Then the whole bench list, B1 to B16, in the design document, section 10. No pump and no animal before it is passed.
