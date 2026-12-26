# The rig's three PCs: tracker, task and camera

- **Status:** draft for PI review. Parts chosen with the PI part by part on 2026-12-13 to 2026-12-16 (`.superpowers/pc-specs/walkthrough-decisions.md`).
- **Dates:** written 2026-12-13; rewritten 2026-12-16 for the 4U case, the ASUS ProArt GPU, the NH-D12L cooler and the Seasonic FOCUS PX-1000.
- **Covers:** the three core PCs of each rig. Three rigs since 2026-12-23 (PI: two recording rigs and a training rig with the same three PCs), so nine PCs.
  - `rig/eye`, the wl-xeyes tracker PC;
  - `rig/task`, the wl-xcon task PC;
  - `rig/cam`, the wl-xspectator behavior-camera PC.
- **Replaces:**
  - S0 §4's task-PC rows for CPU, RAM, storage and network. S0 keeps the DAQ and cables.
  - The tracker-PC line of the wl-xeyes design's order list.
- **Research:**
  - `docs/research/2026-12-13-rig-pc-parts.md`, the first survey. Its board and case picks are superseded here.
  - The checks of 2026-12-13 to 2026-12-16: the board manual, the slot positions, and the makers' figures for case, GPU, cooler and PSU. Each figure below says where it comes from.

## 1. Why, and what success is

Each rig has three PCs:
- a **task PC** that runs the trial;
- an **eye tracker** that must hand it a sample within a few milliseconds;
- a **behavior-camera PC** that records and watches the animal.

The lab buys at KU Leuven from January 2027.

Success is six PCs that:
- carry their cards and drives at full speed at the same time;
- stay quiet near the animals;
- run Ubuntu 24.04;
- can be kept running with one spare of each main part.

## 2. Decisions (PI)

1. **Custom builds**, part by part. Never Dell or another system maker (PI, 2026-12-13).
2. **One desktop platform for all three roles, Intel's since 2026-12-23** (PI; AMD's AM5 before): the same processor and board as the recording PC (§5.4). The first task PC is bought and tested before the rest.
   Why: Basler's Framegrabber SDK, for the eye cameras' capture card, does not officially support AMD (read 2026-12-23), and one spare set then serves all four PCs. The price is 8 fast cores and 16 slower ones, where the 9950X has 16 fast ones.
   No real-time measurement of either chip was found, so the timing scripts on the first PC decide.
   **Before the eye PC is ordered:** settle its number of cameras and reserved threads. Four eye cameras could need all 8 fast cores.
   **Later systems get a new look (PI, 2026-12-23: "reeval for next gen in future sys").** Rig 1 is the 270K Plus. Before the training rig's and rig 2's processors and boards are bought, compare Intel's next desktop chips ("Nova Lake": new socket, reported for early 2027 with more fast cores, not confirmed by Intel on 2026-12-23) with staying on one spare set (XC-947).
3. **Rack-mounted, in a Sliger 4U case** (2026-12-16). The rack stands beside the rig. Three PCs take 12U per rig.
4. **Fiber links where possible**:
   - direct fiber from the task PC to the tracker;
   - direct fiber from the task PC to the camera PC (through the rig's switch since 2026-12-25, §5.3);
   - 25G fiber to the lab network.
5. **Ordinary (non-ECC) memory.**
6. **Rig 1 first.** Rig 1's three PCs and the spares are bought, built and tested; rig 2's after rig 1 passes §8. **The task PC is bought first**, early, so the lab's clock can be tested against it (PI, 2026-12-23).
7. **Real sessions record condensed eye video.** Full video is for short bursts in testing. So 4 TB per eye.
8. **Real-time or as-fast-as-possible work is compiled:** Rust in wl-xcon, C++ in wl-xeyes and wl-xspectator.

## 3. Approaches considered

| Approach | Outcome |
|---|---|
| **One desktop platform for all three** | **Chosen (PI)**: fewest kinds of spare, fast single cores for the trial loop. AM5 first; Intel since 2026-12-23 |
| Workstation for the tracker, desktop for the others | Rejected: the tracker fits a desktop board once it has no GPU |
| Workstation for all | Rejected: slower cores, highest cost |
| Dell systems | Rejected (PI) |
| Tower case (Fractal Define 7) | Replaced by rack cases (PI) |
| 3U rack case (Sliger CX3172a XL, then CX3170a XL) | Replaced by 4U (PI 2026-12-16). In 3U, cards were limited to 115 mm tall, coolers to 110 mm and power supplies to SFX. The CX3172a XL also had no opening for the board's third slot |

## 4. The shared platform

These parts are the same in all six PCs. One spare of each part marked * (§8).

| Part | Model | Why, and source |
|---|---|---|
| CPU* | **Intel Core Ultra 7 270K Plus**, at stock power (PI, 2026-12-23) | 8 fast and 16 slower cores, no Hyper-Threading: a reserved fast core has no hidden twin. Built-in graphics for the tracker's console. Reasons, limits and sources: `docs/research/2026-12-23-all-intel.md` |
| Board* | **ASUS ProArt Z890-Creator WiFi** (PI, 2026-12-23) | The same slots as the X870E board it replaces: x8/x8 from the CPU at ATX positions 2 and 5, a chipset Gen4 x4 slot at 7. Four M.2 slots stay usable with all three slots in use (M.2_5 is then off), and 4 SATA (manual E27671). Onboard Marvell AQC113 10GbE and, by a review, Intel I226-V 2.5GbE. Remove the Wi-Fi module |
| RAM | **2 × 16 GB** DDR5 in the tracker and camera PC; **2 × 32 GB** in the task PC | Two slots left free. A kit on ASUS's support list, at JEDEC speed, no EXPO **[call]** |
| Cooler | **Noctua NH-D12L** | 145 mm, under the case's 153 mm. Fits LGA1851 (search text). 4U-class (Noctua spec page, via the Web Archive copy of 2026-06-05; the live page refuses automated reads). **No power cap on the CPU** (PI). Its rating for the 270K Plus at full power is not yet read (§8) |
| PSU | **Seasonic FOCUS PX-1000 ATX 3.1 (v5)** | 140 × 150 × 86 mm; 80 PLUS Platinum; native 12V-2x6 cable; fully modular; 10 years (Seasonic datasheet PDF, read 2026-12-16). Fallback: FOCUS GX-1000 ATX 3.1, Gold, same size |
| Case | **Sliger CX4170a** (4U) | 431.8 × 431.8 × 176.8 mm (D × W × H). 8 full-height slot openings. ATX PSU up to 190 mm including connectors, placed clear of the slots. Coolers up to 153 mm. Cards up to 158 mm tall including power connectors, and 375 mm long with three front fans (Sliger page and user guide v1.2, read 2026-12-16) |
| Fiber NIC* | **NVIDIA ConnectX-6 Lx MCX631102AN-ADAT** (dual SFP28, PCIe 4.0 x8) | PI's pick over the Intel X710. Needs air over it (rated at 300 LFM at 55 °C) |
| Optics | **25GBASE-SR** modules, OM4 multimode (PI) | The lab switch must offer 25G ports |
| System drive | 1 TB TLC NVMe for Linux | |

**Kernel, every Linux PC:** never one older than 6.12.25, nor 6.13 to 6.14.3, so not Ubuntu's 6.8, 6.11 or 6.14: faults in the I226-V driver's clock code (`igc`, PTM) can stop the lab clock's `phc2sys`. wl-time read the fixes in the kernel.org change logs of 6.12.25 and 6.14.4 (2026-12-23). Start with Ubuntu 24.04's 6.17; try 7.0 beside it, since users report dropouts of this port on 7.0.14. The task and camera PCs stay on 6.17: NI's driver promises nothing newer (§5.3).

**Board settings, every PC:** x8/x8 on the CPU slots; Wi-Fi module removed; USB4 disabled where the BIOS allows (UNVERIFIED on this board).

## 5. Each PC

### 5.1 Tracker PC (`rig/eye`): Ubuntu 24.04, plus Windows as the backup tracker

| Where | Device |
|---|---|
| Position 2 (CPU x8) | USB 3 card, a controller for each eye camera (below) |
| Position 5 (CPU x8) | Free |
| Position 7 (chipset Gen4 x4) | ConnectX-6 Lx. Port 1 goes direct to the task PC; port 2 goes to the lab network and NAS (Gen4 x4 is about 7.9 GB/s, above both ports' line rate) |
| M.2_1 (CPU), M.2_3 (chipset) | Eye video, one per eye, 4 TB each (e.g. WD SN8100 4 TB) (PI) |
| M.2_4 (chipset) | Linux |
| SATA | Windows, on a 2.5" SSD **[call]** |

No GPU. **The eye cameras are chosen (PI, 2026-12-19): a Teledyne Blackfly S pair at 500/s, over USB 3,** each through a Newnex FireNEX-5000H+ fiber extender. So position 2 takes one USB 3 card with a
controller for each camera (Teledyne ACC-01-1205, PCIe 2.0 x4), position 5 stays free, and no maker's camera card is bought. The card and the video drives are bought with the cameras, by 12 February 2027.

### 5.2 Task PC (`rig/task`): Ubuntu 24.04, with Windows dual-boot (S0 §2)

| Where | Device |
|---|---|
| Position 2 (CPU x8) | **ASUS ProArt GeForce RTX 5070 Ti 16 GB** (PI), 304 × 126 × 50 mm, 2.5 slots, so it covers openings 2-4. One 16-pin socket; ASUS recommends 850 W (ASUS spec page, 2026-12-16) |
| Position 5 (CPU x8) | ConnectX-6 Lx: port 1 direct to the tracker, port 2 to the rig's switch, 25G (until 2026-12-25 direct to the camera PC, §5.3) |
| Position 7 (chipset x4) | NI PCIe-6353 (PI, 2026-12-23). x1, half length; at most 4.6 W at 3.3 V and 5.4 W at 12 V from the slot with no extra power connector (NI 374592D-01, June 2016, read 2026-12-23) |
| M.2_1 | 2 TB NVMe: session records and preloaded images |
| M.2_3 / M.2_4 | Linux / Windows |
| Onboard AQC113 10GbE | Lab network |
| Onboard I226-V 2.5GbE | Lab time by PTP, on a cable of its own to the rig's switch. Not needed if the AQC113 passes wl-time's clock test |

- **Display:** PG32UCDM3, 4K 240 Hz 10-bit, over DisplayPort UHBR20.
- **Until a UHBR20 fiber cable exists:** an active DP80 copper cable, about 3 m, through the waveguide beside the Intan and Neuropixels cables (PI, 2026-12-16).
- **UHBR20 on this card:** ASUS states only "DisplayPort 2.1b". NVIDIA's chip page says UHBR20. Confirm with ASUS (§8).
- **Outputs:** the ProArt has two DisplayPort outputs, not the reference card's three.

### 5.3 Behavior-camera PC (`rig/cam`): Ubuntu 24.04

| Where | Device |
|---|---|
| Position 2 (CPU x8) | **ASUS ProArt RTX 5070 Ti 16 GB** (PI), for live pose and video encoding |
| Position 5 (CPU x8) | ConnectX-6 Lx. **Port 1: the behavior cameras alone,** 10G fiber from the booth's camera switch. Port 2: the rig's switch, 25G, and through it the task PC and the lab |
| Position 7 (chipset x4) | **NI PCIe-6341** (PI, 2026-12-25), x1: two mics, accelerometer, time code, pulse and breathing |
| M.2_1, M.2_3 | Behavior video, size from the wl-xspectator design (about 90 GB an hour at an assumed 50 Mb/s a camera) |
| M.2_4 | Linux |
| Onboard copper port | The heat camera (Gigabit) |

**One network card and an NI card (PI, 2026-12-25):** "NI card, one network card". The MCC USB-1608GX chosen on 2026-12-13 is no longer made. The behavior cameras are network cameras
(tentative, PI, 2026-12-23), so they no longer need a camera card of their own.

- **The NI card's work:** six signals at about 50 kS/s each, so 300 of its 500 kS/s. $1,418, 12 to 13 weeks (NI's shop, read by wl-xspectator on 2026-12-25).
- **NI's Linux support,** read by wl-xspectator on 2026-12-25; a person looks at both pages before the first NI card is ordered, since they also cover the task PC's PCIe-6353 (XC-991):
  - [cards](https://www.ni.com/en/support/documentation/compatibility/21/ni-hardware-and-operating-system-compatibility.html): PCIe-6341 and PCIe-6353 on Ubuntu 24.04 from the 2024 Q4 drivers; the USB-6341 on no Linux;
  - [kernels](https://www.ni.com/en/support/documentation/compatibility/26/ni-linux-device-drivers-2026-q4-compatibility.html): 6.17 is the least supported for Ubuntu 24.04 with the 2026 Q4 drivers. Nothing newer is promised, so a PC with an NI card stays on 6.17.
- **The cameras' load:** about 8.7 Gb/s for five cameras (calculated by wl-xspectator).
- **The network card at 10G on one port and 25G on the other:** NVIDIA's [manual](https://networking-docs.nvidia.com/connectx6lxhw/specifications) gives "1/10/25 Gb/s" and 10GBASE-SR, and does not say whether the
  ports may differ (read 2026-12-25). So wl-xspectator's four-hour camera test on rig 1 runs in that state with port 2 under full load, and no picture may be lost. Until then no such card is bought for another rig's camera PC. If it fails: a 25G uplink on the booth's switch, or both ports at 10G.
- **The direct link to the task PC goes.** Messages about what the cameras see pass the rig's switch; the delay is measured on rig 1 both ways (XC-992). The task PC's second fiber port is free for that switch.
- **Lab time** comes in as the time code on the NI card, so this PC needs no network port for it.

### 5.4 Acquisition PC and its chassis (`rig/ephys`): Windows 11, SpikeGLX

Chosen with the PI on 2026-12-23. Prices, sources and the routes compared are in `docs/research/2026-12-23-recording-pc.md`. **It had to be Intel** (the other three followed on 2026-12-23): SpikeGLX's page says the PXI drivers for imec hardware do not
work on AMD computers (read 2026-12-23).

| Part | Choice |
|---|---|
| Chassis, recording rigs | **NI PXIe-1088** (PI), 8 module slots: the signal card and four Neuropixels cards leave 3 free. 4U tall; NI asks for 44.45 mm clear above, below and behind |
| Link, recording rigs | **NI's PCIe cable link, bundle 784177-01** (PXIe-8398, PCIe-8398, two cables) (PI). Not Thunderbolt: SpikeGLX's author reports unstable connections with it |
| Chassis, training rig | **A chassis the lab already owns** (PI); model not known yet. Read its label before anything is bought for it |
| CPU, board | **Intel Core Ultra 7 270K Plus, ASUS ProArt Z890-Creator WiFi** (PI) |
| RAM | 2 × 16 GB DDR5 |
| Drives | 1 TB for Windows; **2 × 8 TB (Samsung 9100 PRO)** in a recording rig, for 9 to 16 probes (PI); 1 × 2 TB in the training rig, which records only the signal card at first |
| Slot 1 (x16) | The chassis link card. NI asks for an x16 slot, so the second CPU slot stays empty |
| Bottom slot (chipset x4) | ConnectX-6 Lx: one port to the rig's switch, 25G fiber |
| Graphics | The processor's own |
| Case, cooler, PSU | As in §4. The cooler's fit on this socket and its rating at the processor's full power are UNVERIFIED |

- **Data rate (calculated):** 16 probes and the signal card write about 402 MB/s, so a 4-hour session is 5.8 TB and the two drives hold two of them.
- **SpikeGLX records from the NI card alone** by its documents and source, untested on this card. The training rig depends on it.
- **Probe sync (the PI's decision of 2026-12-25, relayed by wl-sync):** one cable from the SMA of one Neuropixels module of the chassis, and only one, to the BNC "PROBE SYNC IN 0-5 V" on wl-sync's box, never above 5.25 V. In SpikeGLX: XD lines `7:31`, and NI digital bit 7 on the Sync tab. The wave changes twice a second; a steady 1 or a steady 0 is a fault (XC-993). wl-sync's design only: not built or measured.
- **Neuropixels and Intan are recorded together (PI, 2026-12-23),** so a recording rig gets a second PC for Intan's program unless V8 (XC-075) shows that one is enough (XC-928).
- **Buy one set first**, for rig 1: no report was found of this board with this link card. Its first tests: the link, a 4-hour run with the NI card alone, the leakage between inputs (XC-929), and the power at the wall.

## 6. Links between them

```
        lab network / NAS (25G fiber)
          |        |        |
          |   the rig's switch
          |        |        |
       [eye]    [task]    [cam] --- booth's camera switch (10G fiber)
          \      /
       fiber, direct
```

- **Tracker ↔ task:** samples, time messages, control and console pictures.
- **Camera ↔ task:** named signals and keypoints (about 2 KB a message, 100/s), control and pictures. Video goes to the NAS from the camera PC.
- **Tracker ↔ task has no switch:** a point-to-point 25G-capable fiber. Camera ↔ task passes the rig's switch since 2026-12-25 (§5.3).
- **Timing does not ride these links:** the sync box's barcode and the eye box's pulses place every image on lab time.

## 7. Calls, and what is left

**Calls (mine; correct any):**
- **The lab network (PI, 2026-12-23, to wl-works): each rig has its own switch, "100g from server room main switch to each rig switch ... 25g between systems in rig".** So the tracker, camera and
  acquisition PCs reach that switch by 25G fiber. The task PC reaches it by its second fiber port, free since 2026-12-25, and by copper. The switches are a MikroTik CRS510 (25G fiber) and a CRS312 (copper) in each rig (PI, 2026-12-23, to wl-stack). The racks stand outside the booth's room, with 3.5 m of cable or less to the monitor (PI), so
  the real route is measured before a rack or its cables are bought. As first written: the switch and NAS do not exist yet. This needs one 25G SFP28 port for each tracker and camera PC, and a 10G copper port for each task PC.
- **Screens:** the tracker and camera PCs run headless, administered over the network. One keyboard, screen and mouse on a cart serves BIOS work.
- **Windows:** on the tracker (backup tracker) and the task PC; two licenses per rig, from the university. The NVIDIA and NI kernel modules must be signed or enrolled for Secure Boot.
- **Memory:** a kit on ASUS's support list, at JEDEC speed.

- **Order in the rack:** the sync box sits on top of the rack (PI, to wl-sync, 2026-12-23), so the task PC and the signal card's chassis go at the top of it, within reach of the 2 m NI
  cables. The tracker, camera and acquisition PCs go below. Measure the longest route, plug and bend included, before buying the cables for a rig.

**Left to later:**
- the eye-camera route, and with it each PC's camera card;
- the exact memory kit and BIOS setting names;
- real-time Linux settings (core isolation, C-states, SMT), measured by wl-xcon's and wl-xeyes' own timing scripts.

## 8. Risks, and what to check before buying

1. **UHBR20 under Linux.** The PI checked the card itself and found it fine (2026-12-19). What remains is the driver: a report from April 2026 had a black screen at 4K, 240 Hz, 10-bit without DSC on NVIDIA's Linux driver. Test on rig 1's task PC before buying rig 2's GPUs, and buy where a return is accepted.
2. **The GPU's power plug against the case's height limit:** checked by the PI, fine (2026-12-19).
3. **The cooler's rating for the 270K Plus** (250 W at full power) is UNVERIFIED: Noctua's page refuses automated reading, so a person reads it before the coolers are bought. For the 9950X the PI had checked it (2026-12-19).
4. **The power supply's back clearance.** 140 mm of unit leaves 50 mm of the 190 mm limit for the modular plugs and cable bends. Seasonic does not publish the plug depth; check at the first build.
5. **NIC heat:** ConnectX cards are rated for server airflow, so the case fans must move air over them.
6. **The chipset slot's shared uplink:** the NIC, two M.2 drives, SATA, the onboard NICs and USB share one uplink of about 15.8 GB/s (Intel's DMI 4, 8 lanes; calculated). That is enough by arithmetic, but unmeasured.
7. **Prices are high** for GPUs, 4 TB drives and DRAM.

**Questions to the makers before the order** (the PI sends them):
- **Sliger:** none left. Its page and user guide answered the PSU limit, the openings and the slot clearance (2026-12-16).
- **ASUS and Noctua:** none left. The PI checked UHBR20, the plug's height and the cooler's rating: "they are both fine, i checked" (2026-12-19). The cooler's rating is open again for the Intel chip (risk 3).

**Order quantities** across the three rigs (rig 1's PCs and the spares first, then the training rig, then rig 2):
- 10 each of ConnectX-6 Lx (9 + 1 spare); 10 each of CPU and board for these three roles (9 + 1 spare, which also serves the recording PCs), the training rig's and rig 2's after XC-947;
- 9 each of case, cooler and power supply;
- 6 GPUs (task and camera PC per rig);
- 25G SR modules: 2 per tracker and task PC, 1 per camera PC (its other port takes a 10G SR module for the cameras), plus 2 spare, plus the lab switch's own;
- 3 NI PCIe-6341, one per camera PC, rig 1's first.
