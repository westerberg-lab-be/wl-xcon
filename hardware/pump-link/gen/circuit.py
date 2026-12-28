"""The pump link's parts and connections: every reference, part number, value, net and place on the board.

Two halves that share nothing, no net and no ground. STOP (references 1xx, nets STOP_*) sends the stop light. STAT
(2xx, STAT_*) reads the pump's second status port. The stop half is wl-xarcade's circuit (branch board-rev-2, 2af4c84,
gen_carrier_fibre.py; its rulings R124, R125, R132, R133, R148); `kiosk` names the part there. It differs on purpose in five
places (the clamp behind the fuse; C106 behind R110; no C107; R103 and R104 of 47 ohm; the status half's smaller fuse): the design document, section 3,
says why. Don't "correct" them back. What each part is for: docs/superpowers/specs/2026-12-27-pump-link-design.md.
"""
from __future__ import annotations

from dataclasses import dataclass, field

R0603, C0603 = "Resistor_SMD:R_0603_1608Metric", "Capacitor_SMD:C_0603_1608Metric"
R2512 = "Resistor_SMD:R_2512_6332Metric"
USB_FP = "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal"
QFN = "Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.7x2.7mm"


@dataclass
class Part:
    ref: str
    sym: str
    value: str
    fp: str
    nets: dict[str, str | None]
    at: tuple[float, float, float]
    mpn: str
    maker: str
    kiosk: str = ""          # the same part's reference on wl-xarcade's board; "" = not there


PASSIVES = {
    "5.1k": ("RC0603FR-075K1L", "YAGEO"), "4.7k": ("RC0603FR-074K7L", "YAGEO"), "10k": ("RC0603FR-0710KL", "YAGEO"),
    "1.5k": ("RC0603FR-071K5L", "YAGEO"), "43 1W": ("RC2512FK-0743RL", "YAGEO"), "30 2W": ("RC2512FK-7W30RL", "YAGEO"),
    "47 2W": ("RC2512FK-7W47RL", "YAGEO"),          # RC_L V.14: 2512, 2 W (7W), 1 %, E24, 1 ohm to 1 Mohm
    "100 1W": ("RC2512FK-07100RL", "YAGEO"),
    # Every capacitor is soft-ended (flexible termination), the lab's standard for new boards since 2026-12-27: a cracked
    # ordinary one can heat for good below the fuse's trip. X7R, 10 %, wl-xarcade's choice of 2026-12-27; its second review
    # is still to come. C106 is USB's bypass, 1 to 10 uF behind one plug: the 1 uF types alone would keep too little at 5 V.
    "100nF soft": ("C0603X104K5RACTU", "KEMET"), "1uF soft": ("GCJ188R71E105KA01D", "Murata"), "4.7uF soft": ("C0805X475K3RACTU", "KEMET"),
}


def two(ref, value, a, b, at, kiosk="", fp=None):
    sym = "Device:R" if ref[0] == "R" else "Device:C"
    fp = fp or (R0603 if ref[0] == "R" else C0603)
    return Part(ref, sym, value, fp, {"1": a, "2": b}, at, *PASSIVES[value], kiosk)


def usb(h: str, n: int, dx: float, k: dict[str, str], fuse: str, rs: str) -> list[Part]:
    """What both halves have alike: socket, fuse, clamps, the CP2105 and its supply. `h` = STOP or STAT.
    Nothing but the socket stands before the fuse, and no capacitor straight on the 5 V behind it: a cracked one could heat for good.
    `rs`: the two alike in front of the chip. 47 ohm on the stop half: cooler in a dead short, and a softer blow when a foreign short lets go. The status
    half keeps 30: its small fuse may have 6.5 ohm, and the chip needs what is left."""
    G, V, F, C5, V3 = (f"{h}_{s}" for s in ("GND", "VBUS", "5V", "CHIP5", "3V45"))
    DP, DM = f"{h}_DP", f"{h}_DM"
    x = lambda v: v + dx  # noqa: E731
    conn = {**{p: V for p in ("A4", "A9", "B4", "B9")}, **{p: G for p in ("A1", "A12", "B1", "B12", "SH")},
            "A5": f"{h}_CC1", "B5": f"{h}_CC2", "A6": DP, "B6": DP, "A7": DM, "B7": DM, "A8": None, "B8": None}
    cp = {str(i): None for i in range(1, 26)}
    cp.update({"2": G, "25": G, "3": DP, "4": DM, "5": V3, "6": V3, "7": C5, "8": C5, "9": f"{h}_RST"})
    cp.update({"12": V3, "13": "STOP_TXD", "17": "STOP_AWAKE", "20": V3} if h == "STOP" else {"12": V3, "20": "STAT_RXD"})
    r = lambda i: f"R{n}{i:02d}"  # noqa: E731
    c = lambda i: f"C{n}{i:02d}"  # noqa: E731
    return [
        Part(f"J{n}01", "Connector:USB_C_Receptacle_USB2.0_16P", "USB4105-GF-A", USB_FP, conn, (x(18), 3.1, 180), "USB4105-GF-A", "GCT", k["J"]),
        Part(f"D{n}01", "Device:D_TVS", "CDSOD323-T08C", "Diode_SMD:D_SOD-323", {"1": F, "2": G}, (x(9.5), 13.7, 0), "CDSOD323-T08C", "Bourns", k["D"]),
        Part(f"F{n}01", "Device:Polyfuse", fuse, "Fuse:Fuse_1812_4532Metric", {"1": V, "2": F}, (x(9.5), 9.4, 270), f"{fuse}-2", "Bourns", k["F"]),
        Part(f"U{n}02", "Power_Protection:TPD2E2U06DRL", "TPD2E2U06DRLR", "Package_TO_SOT_SMD:SOT-553", {"1": None, "2": None, "3": DP, "4": G, "5": DM}, (x(18), 11.0, 270), "TPD2E2U06DRLR", "Texas Instruments", k["ESD"]),
        two(r(1), "5.1k", f"{h}_CC1", G, (x(21.4), 11.2, 270), k["RD1"]),
        two(r(2), "5.1k", f"{h}_CC2", G, (x(14.6), 11.2, 270), k["RD2"]),
        two(r(3), rs, F, C5, (x(8.4), 21.5, 0), k["RS1"], R2512),
        two(r(4), rs, F, C5, (x(8.4), 25.7, 0), k["RS2"], R2512),
        Part(f"U{n}01", "pump-link:CP2105", "CP2105-F01-GM", QFN, cp, (x(19.5), 22.0, 270), "CP2105-F01-GM", "Silicon Labs", k["U"]),
        # two, turned 90 degrees to each other: one crack doesn't open both, and with neither the cable rings the chip past its 5.8 V
        two(c(1), "1uF soft", C5, G, (x(15.6), 22.75, 270), k["C5"]),
        two(c(11), "1uF soft", C5, G, (x(15.3), 20.4, 180)),
        two(c(2), "1uF soft", V3, G, (x(16.4), 17.6, 90), k["C3a"]),
        two(c(3), "1uF soft", V3, G, (x(14.9), 17.6, 90), k["C3b"]),
        two(c(4), "100nF soft", V3, G, (x(17.9), 17.6, 90), k["C3c"]),
        two(r(5), "4.7k", V3, f"{h}_RST", (x(16.2), 28.0, 0), k["RST"]),
    ]


KIOSK = {"J": "J14", "D": "D16", "F": "F3", "ESD": "U20", "RD1": "R66", "RD2": "R67", "RS1": "R75", "RS2": "R77",
         "U": "U19", "C5": "C36", "C3a": "C37", "C3b": "C38", "C3c": "C34", "RST": "R63"}
DX = 39.0                    # the status half stands this far right of the stop half

STOP = usb("STOP", 1, 0.0, KIOSK, "MF-MSMF050/24X", "47 2W") + [
    Part("U103", "74xGxx:74LVC1G97", "SN74LVC1G97DBVR", "Package_TO_SOT_SMD:SOT-23-6",
         {"1": "STOP_AWAKE", "2": "STOP_GND", "3": "STOP_GND", "4": "STOP_GATE", "5": "STOP_3V45", "6": "STOP_TXD"},
         (19.0, 50.0, 270), "SN74LVC1G97DBVR", "Texas Instruments", "U21"),
    two("C105", "100nF soft", "STOP_3V45", "STOP_GND", (15.0, 50.0, 90), "C41"),
    two("R106", "10k", "STOP_3V45", "STOP_TXD", (15.4, 46.4, 0), "R74"),
    two("R107", "10k", "STOP_AWAKE", "STOP_GND", (23.4, 46.4, 0), "R76"),
    Part("Q101", "pump-link:AO3400A", "AO3400A", "Package_TO_SOT_SMD:SOT-23",
         {"1": "STOP_GATE", "2": "STOP_GND", "3": "STOP_LED_K"}, (17.6, 58.6, 270), "AO3400A", "Alpha & Omega Semiconductor", "Q5"),
    two("R108", "4.7k", "STOP_GATE", "STOP_GND", (22.4, 57.6, 0), "R73"),
    two("R109", "43 1W", "STOP_5V", "STOP_LED_A", (8.6, 53.4, 0), "R72", R2512),
    # USB's bypass for this half, behind its own resistor: shorted for good, the resistor takes 0.3 W and is made for 1
    two("R110", "100 1W", "STOP_5V", "STOP_RES", (8.6, 34.0, 0), "", R2512),
    two("C106", "4.7uF soft", "STOP_RES", "STOP_GND", (17.0, 34.0, 90), "C39", "Capacitor_SMD:C_0805_2012Metric"),
    Part("U104", "pump-link:HFBR-1414TZ", "HFBR-1414TZ", "pump-link:HFBR_ST_Tx",
         {"2": "STOP_LED_A", "6": "STOP_LED_A", "7": "STOP_LED_A", "3": "STOP_LED_K", "1": None, "4": None, "5": None, "8": None},
         (18.0, 70.11, 270), "HFBR-1414TZ", "Broadcom", "U22"),
]

STAT = usb("STAT", 2, DX, KIOSK, "MF-MSMF014", "30 2W") + [
    # its own clean 5 V: the receiver is characterized from 4.75 to 5.25 V only
    two("R206", "30 2W", "STAT_5V", "STAT_PUMP5", (DX + 9.0, 35.0, 0), "", R2512),
    Part("U203", "pump-link:TPS60241DGK", "TPS60241DGKT", "Package_SO:VSSOP-8_3x3mm_P0.65mm",
         {"1": "STAT_RX5", "2": "STAT_PUMP5", "3": "STAT_C2N", "4": "STAT_GND", "5": "STAT_C1N", "6": "STAT_PUMP5", "7": "STAT_C1P", "8": "STAT_C2P"},
         (DX + 18.0, 40.0, 0), "TPS60241DGKT", "Texas Instruments"),
    two("C205", "1uF soft", "STAT_PUMP5", "STAT_GND", (DX + 14.0, 40.33, 270)),
    two("C206", "1uF soft", "STAT_C1P", "STAT_C1N", (DX + 22.0, 40.33, 270)),
    two("C207", "1uF soft", "STAT_C2P", "STAT_C2N", (DX + 18.0, 37.35, 180)),
    two("C208", "1uF soft", "STAT_RX5", "STAT_GND", (DX + 14.3, 37.7, 180)),
    Part("U204", "pump-link:HFBR-2412TZ", "HFBR-2412TZ", "pump-link:HFBR_ST_Rx",
         {"2": "STAT_RX5", "3": "STAT_GND", "7": "STAT_GND", "6": "STAT_DATA", "1": None, "4": None, "5": None, "8": None},
         (DX + 18.0, 70.11, 270), "HFBR-2412TZ", "Broadcom", "U18"),
    two("C209", "100nF soft", "STAT_RX5", "STAT_GND", (DX + 18.0, 64.0, 180), "C35"),
    two("R207", "1.5k", "STAT_3V45", "STAT_DATA", (DX + 11.0, 62.0, 90), "R62"),
    Part("U205", "74xGxx:74LVC1G17", "SN74LVC1G17DBVT", "Package_TO_SOT_SMD:SOT-23-5",
         {"1": None, "2": "STAT_DATA", "3": "STAT_GND", "4": "STAT_RXD", "5": "STAT_3V45"}, (DX + 12.0, 56.0, 90),
         "SN74LVC1G17DBVT", "Texas Instruments", "U23"),
    two("C210", "100nF soft", "STAT_3V45", "STAT_GND", (DX + 8.0, 56.0, 90), "C42"),
]

PARTS: list[Part] = STOP + STAT
# Bare test pads, never bought: (reference, net, x, y)
PADS = [("TP101", "STOP_GND", 30.0, 41.0), ("TP102", "STOP_5V", 7.0, 41.0), ("TP103", "STOP_3V45", 30.0, 34.0),
        ("TP201", "STAT_GND", DX + 30.0, 41.0), ("TP202", "STAT_5V", DX + 7.0, 41.0), ("TP203", "STAT_RX5", DX + 13.0, 47.0),
        ("TP204", "STAT_3V45", DX + 30.0, 34.0)]
