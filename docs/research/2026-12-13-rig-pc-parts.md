# Custom rig PCs on one AM5 platform: parts research

Researched 2026-12-13 for purchase from January 2027. Two rigs × three PCs (eye tracker, task, behavior camera), plus one spare CPU and one spare board.

> **Superseded in part (2026-12-16).** This is the first survey. The PI then chose parts one by one. The board is the ASUS ProArt X870E-Creator, not the ASRock Taichi. The case is the Sliger CX4170a 4U, not the Fractal Define 7. The cooler is the Noctua NH-D12L. The power supply is the Seasonic FOCUS PX-1000. The fiber NIC is the ConnectX-6 Lx. The GPUs are the ASUS ProArt RTX 5070 Ti. `docs/superpowers/specs/2026-12-13-rig-pcs-design.md` has the current list. The platform reasoning, memory and real-time notes here still stand.

**Source tags.** Every claim carries one of these tags:
- **[MANUAL]**: the board maker's manual (block diagram and sharing footnotes).
- **[SPEC]**: the maker's spec sheet or product page.
- **[REVIEW]**: a figure measured by a review.
- **[SEARCH]**: search-result text only; the page was not opened, or it refused automated reading.
- **[UNVERIFIED]**: not checked against any source.
- **[CALC]**: my own arithmetic, with the inputs shown.

Every [MANUAL], [SPEC] and [REVIEW] page was opened in this session.

**Prices.** Prices are as shown on 2026-12-13 at alternate.be (Belgium) or alternate.de (Germany), in EUR including VAT. Several sites refused automated reading, so some items have no price:
- refused outright: geizhals, tweakers, idealo, FS.com, Delock, Gigabyte, StarTech;
- refused or behind a bot checkpoint: MSI's web pages and Noctua's web pages. (MSI's manual PDFs did download.)

**Market warning.** DRAM and NAND prices are far above 2024 levels. At alternate.de, a 2×16 GB DDR5-6000 kit costs €606, and one 16 GB ECC UDIMM (KSM56E46BS8KM-16HA) costs €876. Budget the memory and the drives before anything else.

---

## 0. Verdict on the platform

**AM5 fits, but only two current X870E boards fit the tracker's slot map.**

**Why most X870E boards fail.**
- The Ryzen 9 9950X has 28 PCIe 5.0 lanes, of which 24 are usable. The chipset adds lanes behind one PCIe 4.0 x4 uplink. [SPEC: AMD 9950X page, "Native PCIe Lanes (Total/Usable) 28, 24"](https://www.amd.com/en/products/processors/desktops/ryzen/9000-series/amd-ryzen-9-9950x.html)
- X870E boards spend 4 of those 24 lanes on the mandatory USB4 controller (ASM4242).
- So x8/x8 + M.2_1 + M.2_2 (16 + 4 + 4) is only possible where M.2_2 shares its lanes with USB4 rather than with slot 2.

| Board | x8/x8 from CPU | 2nd CPU M.2 at the same time? | Chipset x4 slot | ECC in spec | Verdict |
|---|---|---|---|---|---|
| **ASRock X870E Taichi OCF** | yes, PCIE2 + PCIE3 | **yes**: M2_2 shares with USB4. Both run x2, or "switch M2_2 to x4 mode in BIOS", which disables USB4 [MANUAL] | **PCIE1, PCIe 4.0 x4, open-ended** (x2 if M2_3 is used) [MANUAL]; "open-ended" per [REVIEW: Tom's](https://www.tomshardware.com/pc-components/motherboards/asrock-x870e-taichi-ocf-motherboard-review) | "DDR5 ECC/non-ECC" [MANUAL] | **Fits. Recommended.** |
| MSI MEG X870E GODLIKE | yes, PCI_E1 + PCI_E2 | yes: M2_2 shares with USB4, with the same x2/x4 BIOS switch [MANUAL] | PCI_E3, Gen4 x4, short slot (x2 if M2_4 is used) [MANUAL] | **"Non-ECC, Un-buffered memory"** [MANUAL] | Fits, but €1,249 (alternate.be), E-ATX, and no ECC |
| MSI MEG X870E ACE MAX | yes | yes, M2_2 + USB4 switch | **none**: PCI_E3 takes CPU lanes from M.2_1 [MANUAL] | non-ECC [MANUAL] | Fails PC2 and PC3 (no x1/x4 home) |
| ASRock X870E Taichi (non-OCF) | yes | **no**: M2_2 to M2_4 are chipset-attached; there is no chipset PCIe slot (Key E only) [MANUAL] | none | ECC [MANUAL] | Fails |
| ASUS ProArt X870E-Creator WiFi | yes | **"When M.2_2 is enabled, _1 runs at x8 and _2 at x4"** [SPEC](https://www.asus.com/ph/motherboards-components/motherboards/proart/proart-x870e-creator-wifi/techspec/) | Gen4 x16 slot at x4 | ECC [SPEC] | Near-fit for the CoaXPress case only (fallback, §1) |
| ASUS ROG Crosshair X870E Hero | yes | **no**: "When M.2_2 is enabled … PCIEX16_2 will be disabled" [SPEC](https://rog.asus.com/motherboards/rog-crosshair/rog-crosshair-x870e-hero/spec/) | — | ECC | Fails |
| ASUS ROG Strix X870E-E | **no**: one CPU slot [SPEC](https://rog.asus.com/be-nl/motherboards/rog-strix/rog-strix-x870e-e-gaming-wifi7-neo/spec/) | M2_2 shares with USB4 | x4 | ECC | Fails |
| MSI MPG X870E Carbon | x8/x4/x4 with M2_2 [MANUAL + SEARCH] | M2_2 takes slot lanes | — | non-ECC | Fails |
| MSI MAG X870E Tomahawk / MPG Edge Ti | **no**: one CPU slot [MANUAL] | — | — | non-ECC | Fail |
| Gigabyte X870E AORUS XTREME (X3D) AI TOP | x8/x8 [SEARCH] | M2B_CPU shares with USB4 at x2; no x4 switch found [SEARCH] | unknown | — | Not verified; the site refused reading; €1,149 |

**Manuals used for the [MANUAL] rows (all opened):**
- [ASRock X870E Taichi OCF manual](https://download.asrock.com/Manual/X870E%20Taichi%20OCF.pdf): spec pp. 2–5, block diagram p. 12, layout p. 8.
- [ASRock X870E Taichi manual](https://download.asrock.com/Manual/X870E%20Taichi.pdf).
- [MSI MEG X870E GODLIKE manual](https://download-2.msi.com/archive/mnu_exe/mb/MEGX870EGODLIKE_English.pdf).
- [MSI MEG X870E ACE MAX manual](https://download-2.msi.com/archive/mnu_exe/mb/MEGX870EACEMAX_English.pdf).
- MSI MAG X870E Tomahawk and MPG X870E Edge Ti manuals (same download path).
- [MSI MPG X870E Carbon manual](https://download-2.msi.com/archive/mnu_exe/mb/MPGX870ECARBONWIFI_English.pdf).

**What the Taichi OCF block diagram shows** [MANUAL p. 12]:
- The CPU's x16 goes through a "PCIe Switch + Redriver" to PCIE2 (x16/x8) and PCIE3 (x0/x8).
- The CPU's first x4 feeds M.2_1.
- The CPU's second x4 goes through a "PCIe Switch + Redriver" to M.2_2 and the ASM4242 USB4 controller.
- The two daisy-chained X870E chips feed everything else:
  - M2_6 (Gen4 x4)
  - M2_4 (Gen4 x4)
  - M2_5 (Gen3 x4)
  - M2_3 (Gen4 x2) and PCIE1 (Gen4 x2) through a switch: PCIE1 is x4 while M2_3 is empty.
  - Wi-Fi Key E, the RTL8126 5GbE, USB and SATA.

**Things to know about the Taichi OCF before committing.** It is an overclocking board.
- **2 DIMM slots, 128 GB maximum.** [MANUAL]
- **Two small VRM fans.** One review says: "Although no active cooling is necessary during normal operation, ASRock has nevertheless installed two small fans". [REVIEW: ocinside](https://www.ocinside.de/review/mainboard_asrock_x870e_taichi_ocf/3/) Whether the BIOS can switch them off is [UNVERIFIED].
- **Price and stock:** €500 at alternate.de, "not in stock, 7–11 business days". Not listed at alternate.be. Tom's quotes "around $499 (ASRock has not confirmed pricing)".

Its advantages over the Godlike are ECC listed in the manual, ATX size, and less than half the price.

**If AM5 had not fit,** the next step would have been a workstation platform, which the PI ruled out. It is not needed. The fallback below stays on AM5.

**Fallback if the Taichi OCF cannot be bought in quantity (7 units):**
- MSI Godlike: fits every map, but no ECC and €1,249.
- ASUS ProArt X870E-Creator: covers PC2, PC3 and the CoaXPress tracker (capture card x8 in slot 1, NIC at x4 in slot 2, M.2_1 + M.2_2 on the CPU). It does **not** cover the two-XIMEA-adapter tracker unless the second video drive moves to a chipset M.2.

---

## 1. PC 1: eye tracker

### Lane map A: CoaXPress (one Coaxlink Quad CXP-12, Gen3 x8)

| Device | Where | Link | Lanes from |
|---|---|---|---|
| Euresys Coaxlink Quad CXP-12 | PCIE2 | Gen3 x8 (slot runs x8) | CPU |
| Intel X710-DA2 dual SFP+ | PCIE3 | Gen3 x8 | CPU |
| Video drive 1 | M2_1 | Gen4/5 x4 | CPU |
| Video drive 2 | M2_2 (BIOS: M2_2 x4 → USB4 off) | x4 | CPU (shared GPP with USB4) |
| Linux system NVMe | M2_4 | Gen4 x4 | chipset |
| Windows NVMe | M2_6 | Gen4 x4 | chipset |
| (free) | PCIE1 x4, M2_5 | | chipset |
| (leave empty) | M2_3 | | it would halve PCIE1 |
| Console screen | iGPU via HDMI | | CPU |

### Lane map B: worst case, two XIMEA CB262 fibre adapters (HA-1P-X8G3-MTP-X8G3, Gen3 x8 each)

The adapter specifications come from the XIMEA manual the PI supplied, as relayed by the coordinator.

| Device | Where | Link | Lanes from |
|---|---|---|---|
| XIMEA adapter, eye 1 | PCIE2 | Gen3 x8 | CPU |
| XIMEA adapter, eye 2 | PCIE3 | Gen3 x8 | CPU |
| Video drive 1 / 2 | M2_1 / M2_2 (USB4 off) | x4 each | CPU |
| **Dual SFP+ NIC** | **PCIE1** (open-ended Gen4 x4) | X710 is Gen3, so it trains at **Gen3 x4 = 3.94 GB/s** [CALC: 8 GT/s × 128/130 × 4 lanes ÷ 8] | chipset |
| Linux / Windows NVMe | M2_4 / M2_6 | Gen4 x4 | chipset |
| **M2_3** | **must stay empty** | if it is used, PCIE1 drops to x2: Gen3 x2 = 1.97 GB/s, less than both 10GbE ports at line rate (2 × 1.25 GB/s) [MANUAL + CALC] | |

Coexistence check for map B, all from the manual:
- PCIE2 + PCIE3 at x8/x8 depend only on the CPU x16.
- M2_1 has its own CPU x4.
- M2_2 at x4 costs only USB4.
- PCIE1 sits on the chipset and is affected only by M2_3.

**All five devices coexist.** The chipset uplink is PCIe 4.0 x4. The NIC (at most about 2.5 GB/s for two ports in one direction) and two OS drives share it.

**Mechanical risk (map B).** The X710-DA2 has an x8 edge, and PCIE1 is a short slot. Tom's calls it "open-ended", but on the layout drawing M2_2 and its heatsink lie directly beyond PCIE1's end.
- **Verify** that a low-profile x8 card's overhang clears the M2_2 heatsink [UNVERIFIED].
- If it does not, use an x4-edge NIC [UNVERIFIED that one exists with dual SFP+; QNAP's X710 card is x8 per [SPEC](https://www.qnap.com/en/product/qxg-10g2sf-x710/specs)], or move the second video drive to the chipset instead.

### CPU core plan (Ryzen 9 9950X: 16 cores in 2 CCDs of 8)

- Housekeeping, IRQs, compression, copy and record run on CCD0 (cores 0–7, core 0 never isolated).
- 4 isolated real-time cores on CCD1 (for example 12–15): receive + finder for each eye. They share one L3 and avoid cross-CCD hops.
- SMT: turn it off, or offline the SMT siblings of the RT cores (see §6).
- Avoid the 9950X3D. Its two CCDs differ, one with V-Cache and one without, which breaks "16 identical cores" for pinning [SPEC: AMD product line; UNVERIFIED in this session].

### Video drives: the requirement needs resolving first

**Capacity** [CALC]:
- 1.0 GB/s × 4 h = **14.4 TB**; 1.3 GB/s × 4 h = **18.7 TB** per drive per session.
- **An 8 TB drive fills in 1.7–2.2 h** at those rates.
- Live offload is not a way out. One 10GbE port to the NAS carries at most 1.25 GB/s, and both eyes produce 2.0–2.6 GB/s.
- So either the rate is of compressed data and much lower, or each eye needs about 16–20 TB, or recording is not continuous. **This needs a decision before buying drives.**

**Endurance** [CALC with SPEC inputs]:
- The WD_BLACK SN8100 8TB is rated **4,800 TBW**, and its warranty ends at TBW. [SPEC: SN8100 data sheet](https://download.axilogi.com/westernDigital/datasheet/data-sheet-wd-black-sn8100-heatsink-nvme-ssd.pdf)
- 4,800 ÷ 14.4–18.7 TB per session = **257–333 full sessions**, about one year of daily sessions per drive.
- The Micron 7500 PRO 15.36 TB is rated **28,032 TBW**, about 1,500–1,950 sessions. [SPEC: Micron 7500 product brief](https://simms.co.uk/PDFS/Products/SSD/micron-7500-nvme-ssd-product-brief.pdf)

**Sustained write after the SLC cache fills (consumer TLC, 8 TB):**

| Drive | Cache | After cache | Source |
|---|---|---|---|
| **WD_BLACK SN8100 8TB** = SanDisk Optimus GX Pro 8100 8TB (same hardware) | 2,673 GB at 13.1 GB/s | direct-to-TLC about 7.64 GB/s, then **folding steady state "over 3.1 GB/s"**. 15-min test; double-sided at 8 TB | [REVIEW: Tom's](https://www.tomshardware.com/pc-components/ssds/sandisk-optimus-gx-pro-8100-8tb-ssd-review/2) |
| **Samsung 9100 PRO 8TB** | about 2 TiB at 12.6 GB/s | **steady 1.7 GB/s**, "avoids a slow folding state" | [REVIEW: Tom's](https://www.tomshardware.com/pc-components/ssds/samsung-9100-pro-8tb-ssd-review/2) |
| | | **1.5 GB/s** while filling to 85% | [REVIEW: STH](https://www.servethehome.com/samsung-9100-pro-8tb-pcie-gen5-nvme-ssd-review/3/) |
| WD_BLACK SN850X 8TB | about 2,350 GB at 6.4 GB/s | folding "a little over 1.2 GB/s". This was a **2-hour** test | [REVIEW: Tom's](https://www.tomshardware.com/pc-components/ssds/wd-black-sn850x-8tb-ssd-review-the-no-compromise-8tb-champion/2) |
| Sabrent Rocket 4 Plus 8TB | about 880 GB | folding "around 1 GBps" | [REVIEW: Tom's](https://www.tomshardware.com/reviews/sabrent-rocket-4-plus-8tb-ssd-review/2) |

QLC 8 TB drives, for contrast: the Sabrent Rocket Q 8TB averaged 276 MB/s after its cache [SEARCH: Tom's]. Rejected.

**No consumer review ran 4 hours at a held 1.0–1.3 GB/s.** Treat the SN8100 8TB margin (over 3.1 GB/s steady against 1.3 GB/s needed) as the only comfortable one. The 9100 PRO (1.5–1.7 GB/s) is marginal at 1.3 GB/s once the drive is more than half full, because the cache shrinks with free space [REVIEW: STH].

**Enterprise alternative (recommended if sessions really are 4 h at 1+ GB/s):**
- **Micron 7500 PRO U.3 15.36 TB (MTFDKCC15T3TGP).** It is specified at **5,900 MB/s sequential write, "steady state as defined by SNIA SSS PTS Enterprise v1.1"**, with no cache cliff. [SPEC](https://simms.co.uk/PDFS/Products/SSD/micron-7500-nvme-ssd-product-brief.pdf)
  - Draws 18.3 W during sequential write.
  - Operating range 0–70 °C; it throttles above 77 °C. It needs front-fan airflow, so mount it in the front drive cage.
  - 15.36 TB still holds only 3.3 h at 1.3 GB/s [CALC].
- Connection: M.2-to-U.2 cable adapter in M2_1 / M2_2, for example the **Delock 64216** (M.2 Key M to U.2 SFF-8639, 20 cm, 4-pin power, Linux kernel 5.15 or later). [SEARCH: Delock blocks reading.] Gen4 signal integrity over the cable is [UNVERIFIED]; test it.
- Price: alternate.de lists the 7500 PRO 7.68 TB at **€6,406, not purchasable**. The 15.36 TB price was not found.
- Other 15.36 TB TLC models (Kioxia CD8P-R, Solidigm D7-P5520, Samsung PM9A3) are [UNVERIFIED] here.

**Thermals.** Fit a heatsink on any consumer drive written for hours. The SN850X 8TB reached 68 °C bare, about 20 °C below its first throttle point [REVIEW: Tom's]. The 9100 PRO "only barely made it to 70C" bare [REVIEW: STH]. The Taichi OCF's M2_1 and M2_2 have their own heatsinks [REVIEW: ocinside]. Use the **non-heatsink** SN8100 version under them; the heatsink version is 11.25 mm thick [SPEC].

### Parts list: PC 1

| Part | Model | Why | Source | Price (store) |
|---|---|---|---|---|
| CPU | AMD Ryzen 9 9950X | 16 identical Zen 5 cores; iGPU for the console; ECC "Yes (Requires mobo support)" | [SPEC](https://www.amd.com/en/products/processors/desktops/ryzen/9000-series/amd-ryzen-9-9950x.html) | €519 (alternate.be, in stock) |
| Board | ASRock X870E Taichi OCF | only ECC-listed board that fits map B | [MANUAL](https://download.asrock.com/Manual/X870E%20Taichi%20OCF.pdf) | €500 (alternate.de, 7–11 days) |
| RAM | 2 × Kingston KSM56E46BD8KM-48HM (48 GB DDR5-5600 ECC UDIMM, 2Rx8, x72) = 96 GB | ECC; 2 DIMMs is the board's maximum | [SPEC](https://www.kingston.com/datasheets/KSM56E46BD8KM-48HM.pdf) | not found; 16 GB ECC UDIMM is €876 (alternate.de) |
| Capture | Coaxlink Quad CXP-12 **or** 2 × XIMEA HA-1P-X8G3 | lab choice | given | — |
| NIC | Intel X710-DA2 (X710DA2) | lowest power and airflow need of the four candidates (§5) | [SPEC](https://cdn-reichelt.de/documents/datenblatt/E910/INTEL_X710-DA2_DB-EN.pdf) | €253 bulk / €295 retail (alternate.de) |
| Video drives | 2 × WD_BLACK SN8100 8TB (WDS800T1X0M) **or** 2 × Micron 7500 PRO 15.36 TB + 2 × Delock 64216 | see above | [REVIEW]/[SPEC] | SN8100 8TB: not listed; Optimus GX Pro 8100 8TB €2,513 (alternate.de, not purchasable); 9100 PRO 8TB €2,099 (alternate.be, in stock) |
| Linux / Windows NVMe | 2 × 1 TB TLC Gen4 (e.g. WD SN7100 1TB) | chipset M.2 | — | €199.90 (alternate.de) |
| Cooler | Noctua NH-D15 G2 **LBC** | quietest measured air cooler class (§7) | [REVIEW](https://www.cybenetics.com/evaluations/coolers/72/pdf/) | €149.90 (alternate.be) |
| PSU | Seasonic FOCUS PX-850 ATX 3.1 | measured 19.83 dB(A) average at 230 V; semi-passive | [REVIEW](https://www.cybenetics.com/evaluations/psus/3205/en/pdf/) | PX not listed; GX-850 V4 ATX3.1 €169.90 (alternate.be) |
| Case | Fractal Design Define 7 (Black Solid) | 7 slots (PCIE3 sits in position 7), damping, 2 dedicated 2.5" + 6 combined mounts, 185 mm cooler clearance | [SPEC](https://www.fractal-design.com/products/cases/define/define-7/black/) | €189.90 (alternate.de, not purchasable); TG Dark Tint €184.90 |
| Optics | 2 × 10GBASE-SR, **Intel-coded** (Intel E10GSFPSR or a compatible) | the X710 rejects non-Intel modules (§5) | [SPEC: kernel i40e doc](https://docs.kernel.org/networking/device_drivers/ethernet/intel/i40e.html) | BlueOptics "compatible to Intel E10GSFPSR" €38.99 (alternate.de) |

---

## 2. PC 2: task PC

### Lane map

| Device | Where | Link | From |
|---|---|---|---|
| RTX 5070 Ti 16 GB | PCIE2 | **Gen5 x8** (because PCIE3 is used) | CPU |
| Intel X710-DA2 | PCIE3 | Gen3 x8 | CPU |
| NI PCIe-6343 (x1) | PCIE1 (x4, open-ended) | x1 | chipset |
| NVMe on CPU lanes | M2_1 | x4 | CPU |
| NVMe on chipset | M2_4 (Linux) + M2_6 (Windows) | Gen4 x4 | chipset |
| M2_3 | empty | | |

### Should the NIC take x8/x8 from the GPU or sit on the chipset?

**Recommend x8/x8 on the CPU.**
- The only chipset slot (PCIE1) is needed for the NI card.
- A CPU-attached NIC also keeps tracker-to-task traffic off the shared chipset uplink.

**What the GPU loses at Gen5 x8.** Gen5 x8 has the same bandwidth as Gen4 x16.
- TechPowerUp measured an RTX 5090, a heavier bus user than a 5070 Ti, losing **"about 1% performance, across all three resolutions"** in this mode.
- Its ray-tracing loads lost "absolutely no performance … not even that 1%".
- Gen3 x16, equal to Gen4 x8, cost 4% at 1080p/1440p and about 2% at 4K. [REVIEW: TechPowerUp](https://www.techpowerup.com/review/nvidia-geforce-rtx-5090-pci-express-scaling/33.html)
- No latency claim is made here. Frame-loop timing must be measured on the rig.

### GPU: RTX 5070 Ti with DisplayPort 2.1 UHBR20

**NVIDIA's own spec:** "3x DisplayPort … DisplayPort 2.1b with UHBR20", TGP 300 W, two 9th-generation NVENC. [SPEC](https://www.nvidia.com/en-us/geforce/graphics-cards/50-series/rtx-5070-family/)

**Partner boards whose own documents state UHBR20:**
- **PNY GeForce RTX 5070 Ti 16GB Triple Fan, VCG5070T16TFXPB1.** "DisplayPort 2.1b with UHBR20 (x3)"; 299.5 × 120 × 59.6 mm, **2.98 slots**; 300 W. [SPEC: PNY brochure](https://www.pny.com/File%20Library/Company/Support/Product%20Brochures/GeForce%20Graphics/English/RTX-5070-Ti-16GB-Triple-Fan-Brochure.pdf). PNY RTX 5070 Ti €1,444; PNY OC €1,391 (alternate.de, not purchasable).
- **ZOTAC GAMING RTX 5070 Ti SOLID SFF OC, ZT-B50710J3-10P.** "3 x DisplayPort 2.1b with UHBR20"; 304.4 mm; **2 slots**; 300 W; 12V-2x6. [SPEC: ZOTAC brochure](https://www.zotac.com/download/mediadrivers/External/GraphicsCard/5070Ti/Brochure/ZT-B50710J3-10P-brochure.pdf). €1,379 (alternate.de, not purchasable).
- Preferred: **ZOTAC SOLID SFF OC.** A 2-slot card leaves airflow around PCIE1 and the M.2 slots under the GPU.
- Cards in stock at alternate.de: Gainward Phoenix-S at €1,486 and MSI Ventus 3X OC at €1,547. Their spec pages were **not** checked for UHBR20.
- ASUS ROG Strix and MSI Vanguard pages say only "DisplayPort 2.1b", with no UHBR20 statement [SEARCH].

**Is UHBR20 needed for 4K 240 Hz 10-bit without DSC?** Yes.
- NVIDIA's Blackwell display document (DA-12598-001 v02, via PNY) lists 4K@240 with CVT-RB1 timing at a pixel clock of 2,331.75 MHz.
- The maximum uncompressed bits per pixel is **33.0 on UHBR20**, 22.3 on UHBR13.5 and 16.5 on UHBR10. ≥24 means supported without DSC.
- So 10-bit (30 bpp) without DSC is possible **only on UHBR20** (2,331.75 × 30 = 70.0 Gb/s against 76.96 Gb/s effective). [SPEC](https://www.pny.com/file%20library/company/support/additional%20resources/blackwell-workstation-display-resolution-capabilities.pdf)

**NVIDIA Linux driver and UHBR20: [UNVERIFIED], a real risk.**
- I found **no NVIDIA release note or README** stating UHBR20 output support on Linux.
- Forum evidence is mixed:
  - An RTX 5070 Ti user on 580.76/580.82 was limited to 4K 120 Hz over DP on Linux. It was marked "resolved" on 2025-11-22 without saying what fixed it. [forum](https://forums.developer.nvidia.com/t/bug-rtx-5070-ti-samsung-g8-g81sf-4k-240hz-mode-unavailable-on-displayport-dsc-works-on-hdmi/343540)
  - An RTX 5090 user on 2026-04-07 got a black screen at **4K HDR 240 Hz with DSC off**. 4K SDR 240 Hz and HDR 240 Hz with DSC worked; Windows worked. [forum](https://discuss.cachyos.org/t/4k-240hz-hdr-dp2-1-black-screen-issue/27326)
- The HDR case is the closest match to 10-bit without DSC.
- **Test this exact GPU, monitor (PG32UCDM3), cable and driver on Ubuntu 24.04 before buying the second rig's cards.** A thread reply notes that DP80-certified cables top out at about 1.2 m [SEARCH].

### Parts list: PC 2

Same CPU, board, RAM, cooler, PSU, case and system NVMe as PC 1, plus:

| Part | Model | Why | Source | Price |
|---|---|---|---|---|
| GPU | ZOTAC RTX 5070 Ti SOLID SFF OC (ZT-B50710J3-10P), or PNY VCG5070T16TFXPB1 | UHBR20 on the maker's sheet | [SPEC] | €1,379 / €1,444 (alternate.de) |
| DAQ | NI PCIe-6343 | lab choice; x1 | given | — |
| NIC | Intel X710-DA2 | ports to the tracker and the camera PC | [SPEC] | €253–295 (alternate.de) |
| NVMe | 1 × 2 TB on M2_1 (CPU), 1 × 1 TB on M2_4 or M2_6 (chipset) | the brief | — | SN8100 1TB €259 / 4TB €919 (alternate.de) |
| PSU | FOCUS PX-850 ATX 3.1 | NVIDIA's partner sheets recommend at least 750 W | [SPEC: ZOTAC] | as PC 1 |
| Optics | 2 × Intel-coded 10GBASE-SR | | | €38.99 each |

---

## 3. PC 3: behavior-camera PC

### Lane map

| Device | Where | Link | From |
|---|---|---|---|
| RTX 5050 8 GB | PCIE2 | Gen5 x8 | CPU |
| Intel X710-DA2 | PCIE3 | Gen3 x8 | CPU |
| USB3 card, 4 controllers (Gen2 x4) | PCIE1 | x4 (keep M2_3 empty) | chipset |
| Data drive 1 | M2_1 | x4 | CPU |
| Data drive 2 | M2_2 (USB4 off) or M2_4 | x4 | CPU / chipset |
| Linux / Windows | M2_6 / M2_5 | | chipset |

### NVENC

**Concurrent-session limit, as of 2026-12-13.** NVIDIA's Video Encode and Decode Support Matrix lists "Max # of concurrent sessions" = **12** for every GeForce row, including the RTX 5050 and 5070 Ti. [SPEC](https://developer.nvidia.com/video-encode-and-decode-gpu-support-matrix-new)
- The older NVENC Application Note (SDK 13.0) still says "limited to 8 per system" on non-qualified (GeForce) GPUs. [SPEC](https://docs.nvidia.com/video-technologies/video-codec-sdk/13.0/nvenc-application-note/index.html)
- Either way it is at least 4, so four cameras fit.

**Throughput** [SPEC: same application note].
- These are per-engine figures at 1920×1080, 8-bit 4:2:0, measured on GeForce cards at maximum video clock.
- Blackwell HEVC: P5 VBR-HQ **521 fps**; P3 VBR-HQ 947; P7 VBR-HQ 181.
- Blackwell AV1: P5 VBR-HQ **552 fps**; P7 VBR-HQ 401.
- The need is 4 × 100 = 400 fps at 1080p-equivalent [CALC].

**Smallest card that does 4 × 1080p100: GeForce RTX 5050.**
- 1 × 9th-generation NVENC, AV1 encode, 130 W, 8 GB, minimum system PSU 550 W. [SPEC](https://www.nvidia.com/en-us/geforce/graphics-cards/50-series/rtx-5050/)
- One Blackwell engine at P5 gives about 520–550 fps, against 400 fps needed.
- The application note says throughput scales with video clock, and a 5050's clock is [UNVERIFIED] against the tested card.
- Smaller choices fall short at P5 HQ:
  - RTX 3050 (Ampere): HEVC P5 HQ 335 fps and **no AV1 encode** [SPEC].
  - RTX 4060 (Ada): HEVC P5 HQ 411 fps, too little margin [SPEC].
- **Measure 4 × 100 fps on the actual card** before relying on it.
- Prices (alternate.be, in stock): Gigabyte RTX 5050 WINDFORCE OC 8G €549; ASUS PRIME OC €549; Gigabyte OC Low Profile €569.

### Camera interface

**Bandwidth check** [CALC]:
- 2 MP × 100 fps × 8-bit mono = **200 MB/s per camera**.
- GigE carries about 125 MB/s raw, so **GigE cannot carry 2 MP@100 fps**. It is borderline for 1 MP@100 fps (100 MB/s).
- **Use USB3 Vision cameras with one controller per port.** (Or 5GigE cameras; not researched.)

**USB3 card candidates:**
- **Basler USB Interface Card 4HC 5G 4 Port, order no. 2200002207 (recommended).**
  - 4 × **Fresco Logic FL1100EX**, one per port; PCIe 2.0 x4.
  - "Up to 5Gb/s per host controller, 20Gb/s in total"; 2,000 mA per port; USB3 Vision-certified.
  - The FL1100 uses the standard xHCI driver; Linux support is not stated on Basler's page.
  - [SPEC](https://docs.baslerweb.com/basler-usb-interface-card-4hc-5g-4-port)
  - The older Basler FL1100 4HC x4 card reached Last Time Buy on 2025-10-31 [SEARCH].
- StarTech PEXUSB3S44V: 4 × Renesas/NEC **µPD720202**, PCIe 2.0 x4, LP4/SATA power. One listing says Linux "2.6.31 to 4.11.x" only, and another says the card is discontinued. [SEARCH; StarTech refused reading]
- Delock 89008 and 89048: 4 × Renesas µPD720202 [SEARCH; Delock refused reading].

**Per-port check** [CALC]: one µPD720202 or FL1100 controller has one PCIe 2.0 lane (500 MB/s raw). That is enough for 200 MB/s per camera.

### Parts list: PC 3

Same CPU, board, RAM, cooler, PSU, case and system NVMe as PC 1, plus:

| Part | Model | Why | Source | Price |
|---|---|---|---|---|
| GPU | GeForce RTX 5050 8 GB, any 2-fan model with 0-dB idle | smallest card with AV1 and enough NVENC rate | [SPEC] | €549 (alternate.be) |
| USB3 | Basler 2200002207 | 4 independent FL1100EX controllers | [SPEC] | not found |
| NIC | Intel X710-DA2 | one SFP+ port to the task PC, one 10GbE fibre port to the lab | [SPEC] | €253–295 |
| Data drives | 2 × 4–8 TB TLC (e.g. WD SN8100 4TB) | compressed video is small; size to retention | — | SN8100 4TB €919 (alternate.de) |

---

## 4. Shared parts (one spare of each covers every machine)

CPU 9950X, ASRock X870E Taichi OCF, 2 × 48 GB ECC UDIMM, NH-D15 G2 LBC, FOCUS PX-850, Define 7, X710-DA2.

**Order quantities:**
- 7 boards and 7 CPUs: 6 machines + 1 spare.
- 7 NICs: 6 + 1.
- Intel-coded SR modules: 12 for the PCs (6 per rig) + 2 spare.
- Switch-side modules, coded for the lab switch: one per lab-facing link.

---

## 5. SFP+ cards and transceivers

| Card | PCIe | Power | Airflow | Linux | Notes |
|---|---|---|---|---|---|
| **Intel X710-DA2** | 3.0 x8 | **4.3 W typ / 4.8 W max** with 2 × 10GBASE-SR | **150 LFM at 55 °C** | in-kernel `i40e` | "Some adapters based on the Intel(R) Ethernet Controller 700 Series only support Intel Ethernet Optics modules … other modules are not supported and will not function." [SPEC: datasheet](https://cdn-reichelt.de/documents/datenblatt/E910/INTEL_X710-DA2_DB-EN.pdf), [kernel doc](https://docs.kernel.org/networking/device_drivers/ethernet/intel/i40e.html) |
| Intel E810-XXVDA2 | 4.0 x8 | **12.1 W typ / 13.7 W max** with optics | 150 LFM at 45 °C; **350 LFM at 55 °C** with optics | in-kernel `ice` (needs a DDP package) [UNVERIFIED for DDP] | 25G-capable; hotter [SPEC](https://cdrdv2-public.intel.com/641674/Intel%20Ethernet%20Network%20Adapter%20E810-XXVDA2%20Product%20Brief.pdf) |
| NVIDIA ConnectX-6 Lx MCX631102AN-ADAT | 4.0 x8 | **11.53 W typ / 12.94 W max** with passive cables; add module power × 1.1 | **300 LFM at 55 °C** with passive cables | in-kernel `mlx5_core` [UNVERIFIED in this session] | [SPEC](https://networking-docs.nvidia.com/connectx6lxhw/specifications) |
| ConnectX-4 Lx MCX4121A | 3.0 x8 | [UNVERIFIED]: the NVIDIA doc page returned 404 | — | `mlx5_core` | older generation |

**Heat sensitivity.** All four are passive and rated for server airflow measured in LFM. A desktop case has little directed airflow at the slot, and the X710 needs the least.
- In PC 1 map A the NIC sits in PCIE3, the bottom slot near the intake.
- In map B it sits in PCIE1, the top slot under the CPU cooler's exhaust path.
- Put a front fan on the slot area and log the NIC's temperature.

**Optics and cables:**
- 10GBASE-SR SFP+ (850 nm), Intel-coded for the X710. Intel's own E10GSFPSR, or a compatible such as BlueOptics at €38.99 (alternate.de).
- Patch cables: OM4 (or OM3) duplex LC-LC, multimode. In-rig links of 1–3 m; lab links sized to the run.
- OM4 reach for 10GBASE-SR is [UNVERIFIED] here, but sold as about 400 m.

---

## 6. ECC, Ubuntu 24.04 onboard chips, real-time Linux

### ECC on AM5: real or tolerated?

- **Architecturally real.** AMD lists ECC "Yes (Requires mobo support)" for the 9950X [SPEC], and the Taichi OCF manual lists "DDR5 ECC/non-ECC" [MANUAL].
- **Correction and reporting are unproven per board.** The Level1Techs X870E ECC thread cites a Hardware Unboxed test with these results:
  - ASRock and Gigabyte: ECC working.
  - ASUS: posts but ECC is not enabled on "auto".
  - MSI: does not post with ECC memory.
- One ProArt owner showed EDAC initialising and "errordetection=multi-bit-ecc", but **"I could not find a way thus far to inject ecc errors"**. [SEARCH/forum, page opened](https://forum.level1techs.com/t/x870e-ecc-support/217870)
- Verdict: supported and reported working on ASRock, but **not yet shown on this board**.
  - After building, confirm `amd64_edac` loads and `ras-mc-ctl --status` reports.
  - Treat "corrects errors" as unproven until a corrected error is seen.
- MSI's Godlike manual lists non-ECC only.

### Ubuntu 24.04 and the board's onboard chips

| Chip (Taichi OCF) | Status | Plan |
|---|---|---|
| Realtek RTL8126 5GbE | r8169 support was applied to net-next in Feb 2024 (after 6.8 closed); rev.b support arrived in kernel 6.12 [SEARCH: lore/netdev, Canonical SRU]. **24.04's GA kernel 6.8 likely lacks it** [UNVERIFIED]; the HWE kernel should have it [UNVERIFIED] | Disable in BIOS, or use it for management only. The rigs use the X710. |
| Wi-Fi 7 module, Key E (the block diagram says "RZ717", which is MediaTek MT7927) | **No upstream Linux driver as of the latest patch series found (v4, 2026-03-26), still in review** [SEARCH: LKML/LWN] | **Remove the M.2 Key E module.** It is socketed, Key E 2230 [MANUAL]. |
| ASM4242 USB4 | Disabled by setting M2_2 to x4 in BIOS [MANUAL] | — |
| Intel X710 | in-kernel `i40e` [SPEC] | — |

### Real-time Linux on AM5

**Kernel command line, with documented examples:**
- `isolcpus=managed_irq,<rt>`, `nohz_full=<rt>`, `rcu_nocbs=<rt>`, `irqaffinity=<housekeeping>`.
- Never isolate CPU 0.
- These examples come from the Ubuntu and kernel docs. [SPEC: Ubuntu real-time docs](https://ubuntu.com/real-time/docs/how-to/cpu-boot-configs/); [kernel CPU-isolation guide](https://docs.kernel.org/admin-guide/cpu-isolation.html)

**SMT:**
- The kernel guide: "Avoid SMT to prevent your hardware thread from being 'preempted' by another one." Its example uses `nosmt`.
- With 16 physical cores, turn SMT off, or offline the siblings of the 4 RT cores.

**C-states:**
- Kernel guide: "Deep C-states may result in latency issues upon wake-up" [SPEC].
- Kernel RT configuration doc: "Users should cap the maximum C-state to C1 instead", via `processor.max_cstate=1`. Use the performance governor; "The `ONDEMAND` governor should not be enabled on a real-time system." [SPEC](https://docs.kernel.org/7.3/core-api/real-time/kernel-configuration.html)
- Ubuntu also documents `cpuidle.off=1 cpufreq.off=1` as "the most aggressive option" and the per-CPU `…/cpuidle/state*/disable` switches. [SPEC](https://ubuntu.com/real-time/docs/how-to/reduce-latency/)

**BIOS (AMD CBS):**
- "Global C-state Control" sits under AMD CBS. Disabling it costs 5–15 W at idle and 3–7 °C [SEARCH: GameGPU]. Its exact name and location on the Taichi OCF are [UNVERIFIED].
- The kernel guide says to check the BIOS for SMI and firmware interference.
- Also disable: Wi-Fi, onboard LAN (unless used), USB4, ASPM on the RT NICs [UNVERIFIED that the BIOS exposes per-slot ASPM].

**iGPU on PC 1.** The kernel RT doc notes "Modern integrated GPUs optimize graphics performance at the expense of CPU determinism" [SPEC]. Keep the console on the iGPU but simple, and measure jitter with it active.

**Cross-CCD latency.** A Ryzen 9000 microcode update reportedly halved cross-CCD latency [SEARCH]. Keep each eye's receive and finder threads on one CCD.

No latency number is claimed for any of this. Measure with `cyclictest` or `rtla timerlat` on the built machine, per the repo rule.

---

## 7. Noise

| Item | Measured | Source |
|---|---|---|
| Noctua NH-D15 G2 LBC on AM5 (Ryzen 9 7900X) | 20 dB(A) at 59% PWM (884/912 rpm), CPU at 187.9 W and 95.3 °C; 25 dB(A) at 69%; 36.6 dB(A) at 100%. Hemi-anechoic chamber, 6 dB(A) floor | [REVIEW: Cybenetics](https://www.cybenetics.com/evaluations/coolers/72/pdf/) |
| Seasonic FOCUS PX-850 ATX 3.1 | average over more than 1,450 load combinations: 20.39 dB(A) at 115 V, **19.83 dB(A) at 230 V**; semi-passive mode selectable | [REVIEW: Cybenetics](https://www.cybenetics.com/evaluations/psus/3205/en/pdf/) |
| Fractal Define 7 | "industrial high-density sound damping"; 3 Dynamic X2 GP-14 fans included; **no noise figure published** | [SPEC] |

The Taichi OCF's two VRM fans have no published noise figure; see §0. The RTX 5070 Ti, the RTX 5050 and the drives' heat set the fan curves in practice.

To keep noise down, cap the 9950X's package power in the BIOS (Eco/PPT). The Cybenetics run shows the CPU at 95 °C even at 20 dB(A). A power cap lowers fan speed at the cost of all-core clock [UNVERIFIED by how much].

---

## 8. Risks

1. **Video-drive capacity and endurance do not meet "1.0–1.3 GB/s for 4+ h" on 8 TB drives** (§1): the drive is full after 1.7–2.2 h, and wears out after about 257–333 sessions. This needs a decision before buying.
2. **Only two boards fit**, and the cheaper one is a niche overclocking board, out of stock at alternate.de and missing at alternate.be. Buy all 7 at once.
3. **UHBR20 on the NVIDIA Linux driver is unconfirmed.** 10-bit at 240 Hz without DSC had failures reported in April 2026. Test before buying rig 2's GPU and monitor.
4. **Mechanical fit of an x8-edge NIC in the open-ended PCIE1** next to the M2_2 heatsink (map B).
5. **ECC correction is unproven** on this board. DDR5 ECC UDIMMs are very expensive now (16 GB = €876).
6. **NIC heat:** the cards are rated for server airflow in LFM.
7. **Intel X710 optics lock-in:** non-Intel-coded modules "will not function" on some 700-series cards.
8. **Onboard Wi-Fi (MT7927) has no upstream Linux driver.** RTL8126 needs a kernel newer than 24.04's GA 6.8.
9. **RTX 5050's NVENC margin is spec-derived**, not measured at 4 × 1080p100.
10. **Enterprise U.2 via an M.2 cable adapter:** Gen4 signal integrity and 18 W drive cooling are untested.
11. **Prices:** RTX 5070 Ti cards at €1,379–1,547, 8 TB SSDs at €2,099–2,513, and DRAM all well above list.

## 9. Verify with the seller before buying

1. ASRock X870E Taichi OCF: firm stock for 7 units and the BIOS version. Can the VRM fans be set to off or a fixed low speed?
2. Will a low-profile **x8-edge** card (X710-DA2) physically seat in the open-ended PCIE1 alongside an installed M2_2 heatsink? Ask for a photo, or test one before ordering all.
3. ECC UDIMM: the exact part (KSM56E46BD8KM-48HM, or -32HA), price and lead time. Is it on ASRock's memory support list for the OCF?
4. The GPU SKU's spec sheet says **UHBR20** (not just "DP 2.1b"), and the shop accepts a return if Linux 4K240 10-bit fails.
5. X710-DA2: **retail vs bulk** (bracket height: full-height bracket needed). Optics coded for Intel.
6. SSDs: exact SKU (the SN8100 8TB non-heatsink is WDS800T1X0M), warranty terms (ends at TBW), and stock for 12+ drives. For Micron 7500 PRO 15.36 TB: price, lead time, and U.3 drive compatibility with the M.2-to-U.2 adapter.
7. Basler 2200002207: availability, and Linux support confirmed by Basler.
8. Define 7 Black Solid: current availability (alternate.de says not purchasable), or accept the TG variant.
