# pump-link: the chair rig's board for the pump's stop light and status

Design, fault table and bench test: [2026-12-27-pump-link-design.md](../../docs/superpowers/specs/2026-12-27-pump-link-design.md). **Not frozen, not ordered.**

Every KiCad file here is generated. Change `gen/circuit.py`, then:

    python3 hardware/pump-link/gen/generate.py
    python3 hardware/pump-link/gen/route.py --krt <KiCadRoutingTools checkout>
    python3 hardware/pump-link/spice/run.py
    python3 hardware/pump-link/gen/check.py

They need KiCad 10 and ngspice. `tests/test_pump_link.py` needs neither.

`gen/kicad_sch.py` and `gen/kicad_pcb.py` are vendored from the lab's wl-pcbr (their headers name the commit). `lib/` holds four symbols and two footprints from the lab's wl-xarcade
(`board-rev-2`, `2af4c84`) and a symbol for the TPS60241.
