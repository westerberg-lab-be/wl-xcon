# The recording PC and its PXI Express chassis: decision brief

**Outcome (PI, 2026-12-23):** the PXIe-1088 with NI's 8398 link for the two recording rigs, an NI chassis the lab already owns for the training rig, the computer of §3 option A, 9 to 16 probes, and Neuropixels with Intan in one session. See the rig-PC design, §5.4. What follows is the brief as written before those answers.

Researched 2026-12-23, for buying from January 2027. It covers three rigs: two record neural data, one is for training. Nothing was ordered and no vendor was contacted.

**How to read the evidence tags.** All were checked on 2026-12-23 unless another date is given.
- **[page]**: read on the opened page, manual or source file.
- **[snippet]**: seen in a search result only.
- **[calc]**: my arithmetic, inputs shown.
- **[UNVERIFIED]**: not confirmed by any source.

**Prices.**
- NI prices are US list prices, before VAT. The Belgian price may differ.
- Alternate prices (.be and .de) are in euros and include VAT.
- Conversion: €1 = $1.0678 (ECB, 2026-12-23) [page]. I add 21% Belgian VAT to NI prices in the totals. Drop it if the lab recovers VAT.

---

## 0. Recommendation

| Part | Pick |
|---|---|
| Chassis | **NI PXIe-1088**, all three rigs. 3 slots stay free after 4 Neuropixels modules and the NI card |
| Link | **A PCIe cable, not Thunderbolt.** Budget for NI's bundle 784177-01 (PXIe-8398 + PCIe-8398 + 2 cables). Get a quote for ADLink's PCIe-PXIe-8638 too: it costs less and is SpikeGLX's own first choice |
| Processor | **Intel Core Ultra 7 270K Plus** |
| Board | **ASUS ProArt Z890-Creator WiFi**, the Intel sister of the board in the other rig PCs |
| Memory | 2 × 16 GB DDR5 |
| Drives | 1 TB for Windows; 2 × 8 TB for data (training rig: 1 × 2 TB) |
| Network | ConnectX-6 Lx, in the bottom slot. I found no reason against it on this board |
| Graphics | None. The processor's own graphics meet SpikeGLX's guide |
| Case, cooler, power supply | As in the other rig PCs |

**Three findings that change earlier assumptions**
1. **NI has stopped selling the link SpikeGLX recommends.** The PXIe-8381, PCIe-8381, PCIe-8382 and PCIe-8383 are all "no longer available for purchase" [page]. NI's only PCIe-cabled link still on sale is the larger 8398/8399 family.
2. **The PXIe-1071 is too small.** Its 4 slots include one for the link, so it holds 3 modules. We need 5.
3. **The PXIe-1083 fits exactly**: 4 Neuropixels modules + the NI card = 5 slots, none spare. It works by Thunderbolt only.

---

## 1. Chassis and link

### 1.1 What SpikeGLX and imec say

- "2 GB/s handles **at least** 32 probes + NI" (SpikeGLX system requirements, updated July 2026) [page]. Every route below has the bandwidth for 16 probes. **Reliability decides, not speed.**
- "For a workstation computer you should avoid Thunderbolt controllers. In our experience, Thunderbolt has connection stability issues in general, but it is much worse on workstations" (SpikeGLX PXIe Quickstart) [page].
- The 8381 and ADLink 8638 "performed perfectly in all tests out to 32 probes. This is what we recommend at present provided you can source these parts in a timely fashion" [page].
- The 8398 "did everything asked of it", but it is "very costly", uses an x16 slot, and its cable is heavy enough to worry about the connectors [page].
- **imec recommends PXIe-1088 + 784177-01 by name** for users with several modules. It recommends the PXIe-1083 for "less than 3" modules (Neuropixels 2.0 manual v1.0.1, Nov 2023) [page].
- SpikeGLX runs one chassis at most, so a second chassis cannot be added later [page].

### 1.2 The routes

Data to move at 16 probes: about 0.40 GB/s [calc, §4].

| | (a) PXIe-1083, Thunderbolt | (b) PXIe-1088 + NI 8398 bundle | (c) PXIe-1088 + ADLink 8638 | (d) PXIe-1088 + PXIe-8301, Thunderbolt |
|---|---|---|---|---|
| Module slots | 5 | 8 | 8 | 8 |
| **Free after 4 modules + NI card** | **0** | **3** | **3** | **3** |
| Link bandwidth | 2 GB/s | 13.7 GB/s link; 8 GB/s chassis | 4 GB/s | 2.3 GB/s |
| Margin over 0.40 GB/s [calc] | 5× | 20× | 10× | 6× |
| SpikeGLX on this link | Bandwidth fine at 32 probes; says use a steadier link | Tested, worked; heavy cable | **Tested to 32 probes; recommended** | Tested; Thunderbolt warning applies |
| Slot needed in the PC | Thunderbolt port | x16 (NI's stated requirement) | x8 | Thunderbolt port |
| Cable | 2 m | 2 copper cables, 3 m at most | 2 m or 5 m | 2 m |
| Status | Active, 8-9 weeks | Active, 8-9 weeks | On ADLink's site; stock and lead time **[UNVERIFIED]** | Active, 8-9 weeks |
| Chassis | $2,994 | $5,309 | $5,309 | $5,309 |
| Link | built in; cable about $132 | $5,836 | $2,324 and $2,493 seen for the 5 m kit [snippet] | $2,025 + cable |
| Rack kit | exists; price not found | $387 (787525-01) | $387 | $387 |
| **Total, before VAT** | **about $3,130** | **$11,532** | **about $8,020** | **about $7,850** |

Bandwidths, slot counts, NI prices, status and lead times: NI product pages [page]. The $132 cable is SpikeGLX's list price [page].

**Notes**
- **ADLink in an NI chassis:** SpikeGLX says these links "mix and match in our chassis without compatibility issues" [page]. ADLink's datasheet is from 2019 [snippet]. I found no EU price.
- **NI does not promise** that every PC works with its link [snippet]. I found no report of this exact board with the 8398 or the 8638. Test on the first machine before buying the others.
- **Other ways in are worse:** the PXIe-1092 is $9,435 without a link. ADLink's PXES-2314T has 4 slots, one too few.

### 1.3 Rack, noise and cable

- Both chassis are 177 mm tall, so **4U**. The 1088 is 356 mm wide and 214 mm deep [page].
- NI asks for 44.45 mm clear above, below and behind the 1088 in a rack [page]. Allow **6U**, plus 4U for the PC: **10U per rig** [calc].
- **Noise:** the 1088 is 52 dBA at normal fan speed and 67 dBA at high. The 1083 is 45.6 dBA at normal speed [page]. The rack stands beside the rig, so this matters.
- With the 8398, tie the cables to the rack so their weight does not hang on the connectors.

### 1.4 Verdict

**PXIe-1088 with a PCIe cable.** Route (b) is certain to be on sale, and is imec's named combination. Route (c) saves about $3,500 a rig, needs only an x8 slot, and is SpikeGLX's preference. **Ask for both quotes. Take ADLink if an EU seller gives a firm price and date; otherwise take NI.**

---

## 2. The training rig's chassis

| Option | Cost before VAT | Neural recording later |
|---|---|---|
| **PXIe-1088 + PCIe link, same as the others** | $11,532 (NI link) | Full: 16 probes, 3 slots free |
| PXIe-1083 | about $3,130 | Up to 16 probes, but by Thunderbolt only |
| PXIe-1090 | $2,008 + cable | One Neuropixels module: 4 NP 1.0-type probes. Thunderbolt only |

- The 1090 has 2 slots, both usable with the NI card and one imec module. SpikeGLX tested that arrangement and says it "works fine" [page].
- The 1090 saves only about $990 over the 1083. **It is not worth it.**
- Neither small chassis accepts another link. Moving off Thunderbolt later means buying the whole 1088 set.

**Recommendation: make all three the same.** One link kit can be the spare for all, there is one setup to learn, and the training rig can stand in for a recording rig. **If neural recording there is unlikely, take the PXIe-1083** and save about $8,400. A dropped Thunderbolt link would then cost a training session's signal record.

*For completeness:* SpikeGLX also reads PCIe NI cards that sit in the PC [page]. A PCIe-6353 would need no chassis at all. The PXIe card is already the lab's choice, so I did not plan around this.

---

## 3. The computer

### 3.1 What the guide asks for at 16 probes

| Need [page] | 270K Plus | Margin |
|---|---|---|
| 6 P-cores | 8 P-cores + 16 E-cores [page: PassMark] | +2 |
| P-core base clock ≥ 2.5 GHz | 3.7 GHz [page: PassMark] | 1.5× |
| PassMark single-thread ≥ 2,500 | 5,074 [page] | 2× |
| PassMark multi-thread ≥ 50,000 (asked only for 32 probes) | 68,479 [page] | 1.4× |
| 2 memory channels | 2 | meets |
| Graphics: 4 Xe-cores or more | 4 Xe-cores [snippet, Intel] | just meets |
| No LPE-cores | none listed | meets |

- SpikeGLX's low-latency mode, for closed loop, uses 50% or more extra processor time (earlier lab research, 2026-12-19). At 16 probes that takes most of the margin. Test it.
- SpikeGLX says to buy only the "Plus" desktop models, not the 285K or 265K. **That advice is an AI answer the author pasted into the help page** [page], so treat it as weak. The 270K Plus is also the cheaper chip.

### 3.2 Alternatives

| | **A. Core Ultra 7 270K Plus** | B. Same chip, workstation board | C. Xeon 654 |
|---|---|---|---|
| Board | ASUS ProArt Z890-Creator WiFi | ASUS Pro WS W880-ACE SE | ASUS Pro WS W890-SAGE |
| Processor price | €329, in stock (.be) | €329 | €1,496-1,579 (.de) |
| Board price | €469, available at once (.de) | €649 (.de) | €932 (.de) |
| Memory | €579 for 2 × 16 GB | ECC costs more; not priced | 4 × 16 GB server memory, about €3,200 (.be, €799 each) |
| Graphics card | none needed | none needed | needed, from €269 |
| Thunderbolt on the board | 2 × TB5, 1 × TB4 | 1 × TB4 | not checked |
| SpikeGLX rating | "Core Ultra": 4 of 5 stars, rated for laptops | same | "Xeon": 5 of 5 stars |
| Main plus | Same board family as the other PCs | Error-correcting memory | 18 P-cores; many full-speed slots |
| Main minus | Fewer slots; no ECC | 2.5G network only; dearer | About €4,500 more; needs another cooler |

Prices: Alternate listings, 2026-12-23 [page].

- **Not recommended: Core i9-14900K** (€449). SpikeGLX says Intel is retiring the family. Its graphics are the "UHD" type the guide calls "generally not good enough".
- **Intel's next desktop chip ("Nova Lake")** is reported for early 2027, with a new socket [snippet, rumor]. Do not wait for it.

### 3.3 Slots on the ProArt Z890-Creator (manual E27671, pp. 8-9, 14) [page]

| Slot | Electrical | Use |
|---|---|---|
| PCIEX16(G5)_1 | x16, or x8 if the next slot is used | **Chassis link card** |
| PCIEX16(G5)_2 | x8 | **Empty**, or a graphics card |
| PCIEX16(G4) | Gen4 x4, from the chipset | **ConnectX-6 Lx** |
| M.2_1 | Gen5 x4, processor | Data 1 |
| M.2_2 | Gen4 x4, processor | Data 2 |
| M.2_3 | Gen4 x4, chipset | Windows |
| M.2_4 | Gen4 x4, chipset | Free: third data drive |
| M.2_5 | **Off** when the bottom slot is used | none |

- **The 25G card fits.** Gen4 x4 carries about 7.9 GB/s, and one 25G port needs 3.1 GB/s [calc]. The tracker PC uses the same arrangement.
- **Windows 11 is supported** for the ConnectX-6 Lx by NVIDIA's WinOF-2 driver, v24.10 documentation [page]. Check the current release's list at installation.
- The card needs air moving over it: 300 LFM at 55 °C (rig-PC spec).
- **A graphics card forces a choice.** NI says the PCIe-8398 needs an x16 slot. A card in the second slot cuts it to x8. That should still work and has ample bandwidth, but it is **[UNVERIFIED]** with NI. The ADLink card needs only x8, so it has no such conflict.
- The onboard Marvell 10G copper port stays as a fallback.
- Slot spacing on the manual's drawing matches the X870E board (positions 2, 5, 7) [calc]. The case's 8 openings should suit it.
- **Cooler:** the NH-D12L's fit on Intel's LGA1851 socket and its rating at 250 W are **[UNVERIFIED]**.

---

## 4. Memory and drives

### 4.1 Data rate [calc]

| Stream | Arithmetic | Rate |
|---|---|---|
| One probe, AP band | 385 × 2 bytes × 30,000 | 23.1 MB/s |
| One probe, LF band | 385 × 2 bytes × 2,500 | 1.9 MB/s |
| **One probe** | | **25.0 MB/s** |
| 16 probes | | 400.4 MB/s |
| NI card | (18 analog + 1 digital word) × 2 bytes × 50,000 | 1.9 MB/s |
| **Total** | | **402 MB/s** |

385 = 384 channels plus one status word. The LF band applies to Neuropixels 1.0 and NHP probes. Probes of type 2.0 have no LF band.

| Probes | One 4-hour session | Two days (2 sessions) |
|---|---|---|
| 0 (NI card only) | 27 GB | 55 GB |
| 4 | 1.5 TB | 2.9 TB |
| 8 | 2.9 TB | 5.8 TB |
| **16** | **5.8 TB** | **11.6 TB** |

This assumes one 4-hour session a day.

### 4.2 Drives

- **Pick: 2 × Samsung 9100 PRO 8 TB** (€2,099 each, in stock, .be) [page]. Two days at 16 probes fill them to 72%.
- **Write speed:** after its fast cache fills, the 8 TB drive holds **1.7 GB/s** (Tom's Hardware, 15-minute test) [page]. SpikeGLX advises twice the data rate, so 0.8 GB/s.
- SpikeGLX can spread probes over several drives ("Multidrive") [page]. Each drive then takes about 0.2 GB/s, an 8× margin [calc].
- **Cheaper start:** 2 × Samsung 990 PRO 4 TB (€779 each, in stock, .be). It holds "above 1.6 GB/s" after the cache [page]. The pair holds one 16-probe session, or five 4-probe sessions. It saves €2,640 a rig.
- **Wear:** the 8 TB drive is rated for 4,800 TB written [snippet]. At 5.8 TB a session over two drives, that is about 1,650 sessions [calc].
- **Copying out:** 5.8 TB takes 31 minutes at the full 25G rate, or 97 minutes at 1 GB/s [calc]. The storage server will set the real speed. Copy after the session, not during it.
- **Windows drive:** WD SN7100 1 TB, €199.90 (.be) [page].

### 4.3 Memory

- The guide's minimum is 32 GB. SpikeGLX itself needs 7 GB for 32 probes [page].
- **2 × 16 GB** gives two channels, as the 16-probe row asks. It is the same size as in the tracker and camera PCs.
- Memory is expensive now: €579 for 32 GB, about €1,350 and up for 64 GB [page]. Go to 64 GB only if Intan's program shares the PC.

---

## 5. Can SpikeGLX record from the NI card alone?

**Yes. SpikeGLX's own documents and source code support it. It has not been tested on our card.**

| Evidence | Where |
|---|---|
| Lists "**NI-only acquisition using traditional non-imec probes**" as a use case | `Markdown/SystemRequirements_Xilinx.md`, SpikeGLX main branch [page] |
| "**All releases support NI-DAQ based acquisition**" | `README.md` [page] |
| "Fix new bug configuring **only nidq stream**" (release 20170814) | `Agenda.txt` [page] |
| "Enable Imec" and "Enable NI-DAQ" are separate boxes. imec is ticked "if you intend to use imec probes" | `DevTab_Help.md` [page] |
| The settings check refuses a run only when NI, OneBox and imec streams add up to zero | `Src-params/ConfigCtl.cpp`, line 3255 [page] |

**Limits of this evidence**
- The clearest sentence is on the page for *older* imec hardware. The current code agrees with it.
- The PXIe-6353 is not on SpikeGLX's list of cards tried. Its family (63xx) is supported, and the 6341 and 6363 are on the list.
- I read the code; I did not run it. **Test on the first machine:** a 4-hour NI-only run, 18 inputs at 50 kS/s.

**A flag outside this brief.** SpikeGLX advises a much lower rate on cards like this one, to avoid one input leaking into the next. Its formula gives about 5 kS/s per input for 18 inputs [calc]. Our 50 kS/s uses 90% of the card's 1.00 MS/s limit. The test should measure leakage between inputs.

---

## 6. Can Intan's program (RHX) share this PC?

**What Intan asks for** (RHX page and user guide) [page]

| Channels | Processor | Memory | Graphics |
|---|---|---|---|
| 16-32 | 2.4 GHz, 4+ cores | 4 GB | not asked |
| 48-512 | 3.0 GHz, 4+ cores | 8 GB | GPU |
| 528-1,024 | 3.2 GHz, 4+ cores | 16 GB | GPU |

- It runs on Windows 10 and 11, over USB.
- **Intan says nothing about sharing a PC** with another recording program. SpikeGLX says to "minimize running other apps during data acquisition" [page].
- RHX opens one controller, chosen from a list at start [page]. Whether two copies can run two controllers on one PC is **[UNVERIFIED]**. The lab has two controllers.
- Together at full load they ask for 6 + 4 = 10 fast cores [calc]. The 270K Plus has 8, plus 16 slower ones.
- Whether the built-in graphics are enough for RHX is **[UNVERIFIED]**.
- A slow program reading RHX's live data can stop its recording (S7 §3). That risk grows on a shared PC.

**Recommendation**
- **Intan-only sessions: share.** SpikeGLX then records only the NI card, which is a very light load.
- **Sessions with many Neuropixels and Intan together: use a second PC**, unless the planned headroom test (V8, XC-075) passes on this one.

---

## 7. Power, for sizing a battery backup

No source gives a wall reading for this exact setup. These are limits and nearby measurements.

| Part | Low | High | Source |
|---|---|---|---|
| PC with a 270K Plus, whole test system at the wall | 79 W idle | 361 W full load | Notebookcheck [page]; its test system's parts were not checked |
| Link card in the PC | 14.5 W typical | 26 W | NI PCIe-8398 specs [page, calc] |
| ConnectX-6 Lx | 11.5 W | 13 W | earlier lab research |
| Two data drives | small | about 20 W | [UNVERIFIED] |
| **PC total** | **about 105 W** | **about 420 W** | [calc] |
| **PXIe-1088** | not published | **422 W** | 329 W maximum output ÷ 78% efficiency [page, calc] |
| **PC + chassis** | | **about 840 W** | [calc] |

- Known loads in the chassis: the PXIe-6353 is rated 21.4 W, and the link module uses 17 W typical, 35 W at most [page, calc]. imec publishes no wattage for its module that I could find.
- Real use should be well under 840 W. The PXIe-1083's ceiling is 376 W (293 W ÷ 78%) [page, calc].
- **Size the battery at 1,000 W (about 1,500 VA) a rig** for these two boxes alone. Measure the first rig at the wall before buying the others.
- Put the PC and the chassis on the same battery. If either loses power, the recording ends.

---

## 8. Cost

### 8.1 The PC (including VAT)

| Part | Recording rig | Training rig |
|---|---|---|
| Core Ultra 7 270K Plus | €329 | €329 |
| ASUS ProArt Z890-Creator | €469 | €469 |
| 2 × 16 GB DDR5-5600 | €579 | €579 |
| Noctua NH-D12L | €105 | €105 |
| Seasonic FOCUS 1000 W (GX price; the PX was not listed) | €200 | €200 |
| ConnectX-6 Lx (price of 2026-12-13) | €419 | €419 |
| 25GBASE-SR module (one seller's price) | €72 | €72 |
| Windows drive, 1 TB | €200 | €200 |
| Data drives | €4,198 | €379 (1 × 2 TB) |
| Windows 11 Pro (free if the university supplies it) | €200 | €200 |
| Sliger CX4170a case | **no price found** | **no price found** |
| **Total without the case** | **about €6,770** | **about €2,950** |

### 8.2 Everything (including 21% VAT, without cases)

| | Recording rig | Training rig | **Three rigs** |
|---|---|---|---|
| **All PXIe-1088, NI link (budget this)** | €19,840 | €16,020 | **about €55,700** |
| All PXIe-1088, ADLink link (price from a snippet) | €15,860 | €12,040 | about €43,800 |
| NI link; training rig on a PXIe-1083 | €19,840 | €6,490 | about €46,200 |

**Not included:**
- The PXIe-6353 cards: $3,014 each, about €10,200 for three with VAT.
- Neuropixels modules: €3,600 each before VAT on imec's order forms [snippet]. Eight cost €28,800.
- Cases, shipping, import costs, spares, rack, battery backup, screens.

**Timing:** the chassis and link take 8-9 weeks. The PXIe-6353 took 12-13 weeks on 2026-12-23 (S0 §6), so the card sets the date.

---

## 9. Questions for the lab head

1. **Is neural recording on the training rig likely in the next two or three years?**
   *Recommendation: if yes or unsure, buy the same chassis as the other rigs. If unlikely, buy the PXIe-1083 and save about €9,500 with VAT.*
2. **May we take ADLink's link instead of NI's if an EU seller confirms price and date?** It saves about €4,000 a rig with VAT, and SpikeGLX prefers it. The risk is a smaller supplier in Europe.
   *Recommendation: yes. Request both quotes now.*
3. **How many probes in the first year?**
   *Recommendation: if 4 or fewer, start with 2 × 4 TB drives and save €2,640 a rig. If 16 is near, buy 2 × 8 TB now.*
4. **Will one session ever record many Neuropixels and Intan together?**
   *Recommendation: if yes, plan a separate Intan PC. If no, one PC does both.*
5. **Is a chassis at about 52 dBA acceptable beside the rig?** That is roughly conversation level.
   *Recommendation: place the rack as far from the animal as the 3 m link cable and the 5 m probe cables allow.*
6. **Buy one complete set first?**
   *Recommendation: yes. Test the link, a 4-hour NI-only run, and the wall power. Then buy the other two.*

## 10. Still unverified

- This board working with either link card. No report was found.
- ADLink's EU price, stock and lead time.
- The Sliger case price; the NH-D12L on this Intel socket.
- The power use of imec's module.
- Two Intan controllers on one PC, and RHX on built-in graphics.
- SpikeGLX with the PXIe-6353.

## Sources (opened 2026-12-23)

- SpikeGLX: `SystemRequirements_PXI.md`, `SpikeGLX_PXIe_Quickstart.md`, `DAQ_and_CPU_Latency.md`, `SystemRequirements_Xilinx.md`, `DevTab_Help.md`, `UserManual.md`, `README.md`, `Agenda.txt` and source, from github.com/billkarsh/SpikeGLX (main, last commit 2026-12-19)
- NI product pages, ni.com/en/shop/hardware/…: `pxi-chassis/model-pxie-1071`, `-1083`, `-1088`, `-1090`, `-1092`; `pxi-controllers/model-pxie-8301`, `-8381`, `-8398`, `model-pcie-8381`, `-8382`, `-8383`, `-8398`; `pxi-bundles/model-pxie-pcie8398`; `racks-and-mounting-accessories/model-pxie-1088-rack-mount-kit`
- NI specifications (docs-be.ni.com): PXIe-1071, -1083, -1088, -1090, PCIe-8398, PXIe-8398, PXIe-6353; MXI-Express Gen 3 x16 installation page
- imec Neuropixels 2.0 manual v1.0.1: neuropixels.org/_files/ugd/328966_61436fbaf4a34b7fa26e7511ffc1d89b.pdf
- ADLink: adlinktech.com, PCIe-PXIe-8638 and PXES-2314T pages
- ASUS: ProArt Z890-Creator WiFi manual E27671 and specification page; Pro WS W880-ACE SE specification page
- PassMark (cpubenchmark.net) and Notebookcheck: Core Ultra 7 270K Plus
- Tom's Hardware: Samsung 990 PRO 4 TB and 9100 PRO 8 TB reviews, page 2
- Intan: intantech.com/RHX_software.html and the RHX user guide
- NVIDIA WinOF-2 documentation v24.10.51000
- Alternate.be and Alternate.de listings; ECB reference rate
