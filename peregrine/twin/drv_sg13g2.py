# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The line driver on IHP SG13G2 (1.2 V CMOS).

The line goes from ground to the swing, a third of the supply.  A PMOS with
its source on a supply that low has no gate drive, so both switches of the
output stage are NMOS: one from a supply at the swing to the output, one from
the output to ground, and a resistor from there to the pad.  The two
switches and the resistor together are the block's output resistance; the
resistor is the part of it that does not move with the level or the corner.

The upper switch has its source on the output.  When the line is low it has
the whole supply on its gate and the swing across it, and is some way
stronger than once the line is up: a rising edge starts fast.  The lower
one starts with the swing across it, near saturation, and is slower to
begin.  The two edges are brought together by the strengths of the last
inverter of each phase, which the sizing finds by simulation.

Pre-driver.  One inverter takes the data; then the phase of the upper
switch goes through three inverters and the phase of the lower one through
a transmission gate and two, so that both have the same number of stages.
The transistors are the PDK's low-voltage ones at their shortest gate.

Layout (build(layout=True); rows.py and row_layout.py).  The pre-driver is
one cell of transistor strips in a standard cells' row; the output stage is
another beside it, drawn here: the two switches as one comb of fingers, the
line's current in bars of Metal2 to Metal5 across them, and the resistor as
pieces of the PDK's polysilicon resistor under two plates.  A layout's
contacts, vias and bars add to both switches' resistance, so the twin is
sized again on its layout (size_on_layout): the layout is made, its
extracted circuit measured, the resistor and the fingers redone, until the
extracted circuit has the resistance wanted.  The twin's netlist then
carries what the layout was found to have (a resistance beside each switch,
each net's capacitance), so that the twin and the layout's circuit agree.
"""

import json
import math
import os
import re
import shutil

import numpy as np

from ..pdk import sg13g2
from ..spec import eng
from . import cells, ngspice, pdk_lvs, row_layout, rows, twin_paths
from .. import license_lines

PROCESS = "sg13g2"
VA_FILE = "psp103_sg13g2.va"
PDK_LICENSE_FILE = "LICENSE.IHP-Open-PDK"
CARD_TAG = "drv_"             # before the names of its model cards: the integrator's twin has cards of
                              # the same geometries, and both may be in one link

SHARE = 0.5                   # of the output resistance: what the resistor is
FINGER = 2e-6                 # m, one finger of a switch or of a pre-driver transistor
W_IN = 1e-6                   # m, NMOS of the inverter that takes the data (its PMOS is twice that)
W_LEAST = 0.3e-6              # m, smallest NMOS of a pre-driver stage
TAPER = 3.5                   # each pre-driver stage drives this many times its own input
LAST_UP = (3.0, 4.0, 5.0, 6.0, 8.0)     # what the last inverter of each phase drives, tried in turn
LAST_DN = (4.0, 5.5, 7.0, 9.0)
CTL_R = 20.0                  # ohm, source resistance of the data, as in the link's harness
R_UNIT = 200.0                # ohm, about what one of the resistor's parallel pieces is
R_WIDTH = 1e-6                # m, width a piece is drawn at for the estimate of what it covers
BITS = 96                     # bits of the run the twin is sized and measured on
SKIP = 8                      # of them, before anything is measured
# The corners the twin is measured at: transistors, the pre-driver's supply
# as a share of the nominal one, temperature in C, and the resistor's sheet
# resistance as the PDK's corner file has it.  The supply at the swing is a
# regulator's and stays.
CORNERS = {"typical": ("mos_tt", 1.0, 27.0, "res_typ"), "slow": ("mos_ss", 0.9, 125.0, "res_wcs"),
           "fast": ("mos_ff", 1.1, -40.0, "res_bcs")}

area_under = getattr(np, "trapezoid", None) or np.trapz


def _fingers(w):
    return max(1, int(math.ceil(w / FINGER - 1e-9)))


def _round(w):
    """A width on a 10 nm grid, not under the smallest a stage may be."""
    return max(W_LEAST, round(w * 1e8) * 1e-8)


def stages(size):
    """NMOS widths of the pre-driver's stages, by name (a PMOS is twice its
    NMOS): the inverter that takes the data, then for each phase the first
    stage (an inverter for the upper switch, a transmission gate for the
    lower), the middle inverter and the last."""
    w_up, w_dn = size["n_up"] * FINGER, size["n_dn"] * FINGER
    # A stage's input is three times its NMOS width of gate.
    f_up, f_dn = _round(w_up / size["last_up"] / 3.0), _round(w_dn / size["last_dn"] / 3.0)
    m_up, m_dn = _round(f_up / TAPER), _round(f_dn / TAPER)
    return dict(i1=W_IN, e_up=_round(m_up / TAPER), e_dn=_round(m_dn / TAPER),
                m_up=m_up, m_dn=m_dn, f_up=f_up, f_dn=f_dn)


def netlist(sub, size, swing, note="", dialect="vamos", cards=None, pdk_root=None, vdd=None, r_scale=1.0):
    """The twin as a SPICE file.  size: n_up and n_dn (fingers of the two
    switches), rs (the resistor), last_up and last_dn (what the last inverter
    of each phase drives, as a multiple of its own input).

    dialect: as for the difference integrator ("vamos": model cards worked
    out from the PDK's files, which the file then carries; "ngspice": the
    PDK's device wrappers, for a run against the PDK's library; "pdk": those
    wrappers with the lines that load the library).  vdd and r_scale move the
    pre-driver's supply and the resistor, for a corner.
    """
    p, n = "sg13_lv_pmos", "sg13_lv_nmos"
    if dialect == "vamos" and cards is None:
        cards = sg13g2.Cards(tag=CARD_TAG)

    def dev(name, d, g, s_, b, card, w, ng=None):
        if ng is None:
            # a pre-driver transistor is as wide as its fingers in the cells' rows are drawn
            ng, each = rows.fingers(w, "p" if card == p else "n")
            w = ng * each * 1e-9
        if dialect in ("ngspice", "pdk"):
            return "x%s %s %s %s %s %s w=%.6g l=%.6g ng=%d m=1" % (name, d, g, s_, b, card, w, 0.13e-6, ng)
        return cards.mos(name, d, g, s_, b, card, w, 0.13e-6, ng, 1)

    def inv(name, a, y, wn):
        return [dev(name + "p", y, a, "vdd", "vdd", p, 2.0 * wn), dev(name + "n", y, a, "0", "0", n, wn)]

    w = stages(size)
    wires = size.get("wiring")
    head = [
        "* %s -- transistor twin of the line driver, IHP SG13G2" % sub,
        "* Generated by pgrin.  Do not edit by hand.",
    ] + license_lines("*", "Apache-2.0" if dialect == "vamos" else None) + [
        note.rstrip("\n") if note else "*",
        "*",
        "* Not yet circuits: the two supplies (the pre-driver's, and the one at the swing",
        "* that the line is charged from) are ideal sources inside the twin, and the",
        "* resistor is an ideal element of the value its pieces are drawn to.",
        "* There is no protection device on the pad.",
    ]
    lines = [
        ".subckt %s d pad" % sub,
        "vdd vdd 0 %.4g" % (sg13g2.VDD if vdd is None else vdd),
        "vsw vsw 0 %.6g" % swing,
        "* the data, inverted once",
    ] + inv("i1", "d", "a", w["i1"]) + [
        "* the upper switch's phase: three inverters; gu follows d",
    ] + inv("u2", "a", "bu", w["e_up"]) + inv("u3", "bu", "cu", w["m_up"]) + inv("u4", "cu", "gu", w["f_up"]) + [
        "* the lower switch's phase: a transmission gate and two inverters; gd is d inverted",
        dev("tn", "a", "vdd", "bd", "0", n, w["e_dn"]),
        dev("tp", "a", "0", "bd", "vdd", p, 2.0 * w["e_dn"]),
    ] + inv("d3", "bd", "cd", w["m_dn"]) + inv("d4", "cd", "gd", w["f_dn"]) + [
        "* the output stage: two NMOS and the resistor",
        dev("up", "vsw", "gu", "xu" if wires else "x", "0", n, size["n_up"] * FINGER, size["n_up"]),
        dev("dn", "xd" if wires else "x", "gd", "0", "0", n, size["n_dn"] * FINGER, size["n_dn"]),
        "rs x pad %.6g" % (resistor(size["rs"])["r"] * r_scale),
    ]
    if wires:
        lines += ["* the wiring, as the layout was found to have it: its resistance between each switch",
                  "* and the resistor, and each net's capacitance",
                  "rwu xu x %.6g" % max(wires["r_up"], 1e-3), "rwd xd x %.6g" % max(wires["r_dn"], 1e-3)]
        lines += ["cw_%s %s 0 %.6g" % (k, k, wires["c"][k]) for k in sorted(wires["c"])]
    lines += [".ends", ""]
    if dialect == "vamos":
        head += ["*", "* IHP SG13G2 low-voltage MOS models, typical corner, from the PDK's files.",
                 "* The parameter values are the IHP Open PDK's: Copyright 2023 IHP PDK Authors,",
                 "* licensed under the Apache License, Version 2.0",
                 "* (https://www.apache.org/licenses/LICENSE-2.0; %s beside this file)." % PDK_LICENSE_FILE,
                 "* The model source %s is the PDK's PSP 103 and keeps its own notice." % VA_FILE,
                 cards.text(VA_FILE).rstrip("\n")]
    elif dialect == "pdk":
        tech = os.path.join(sg13g2.pdk_root(pdk_root), sg13g2.PDK, "libs.tech")
        psp = os.path.join(tech, "verilog-a", "psp103")
        head += ["*", "* IHP SG13G2 low-voltage MOS: the PDK's library as shipped, typical corner",
                 '.hdl "%s"' % os.path.join(psp, "psp103.va"),
                 '.hdl "%s"' % os.path.join(psp, "psp103_nqs.va"),
                 '.lib "%s" mos_tt' % os.path.join(tech, "ngspice", "models", "cornerMOSlv.lib")]
    return "\n".join(head + lines)


# The resistor as it is drawn: pieces of the PDK's unsilicided polysilicon
# resistor side by side.  The PDK's model of one: its sheet resistance over
# its length and width, and a resistance at each end.
RPPD_SHEET, RPPD_END, RPPD_DW = 260.0, 35e-6, 6e-9      # ohm/square, ohm m, m: resistors_mod.lib, cornerRES.lib
RPPD_L_MIN = 0.5e-6


def resistor(rs):
    """The resistor `rs` (ohm) as drawn: dict(pieces, w, l in m, r in ohm:
    what the pieces come to, their length being on the 5 nm grid)."""
    pieces = max(1, int(round(R_UNIT / rs)))
    length = lambda n: (rs * n - 2.0 * RPPD_END / R_WIDTH) * (R_WIDTH + RPPD_DW) / RPPD_SHEET
    while length(pieces) < RPPD_L_MIN:
        pieces += 1                     # shorter than the rules let a piece be: more of them, each longer
    l = round(length(pieces) / 5e-9) * 5e-9
    return dict(pieces=pieces, w=R_WIDTH, l=l,
                r=(RPPD_SHEET * l / (R_WIDTH + RPPD_DW) + 2.0 * RPPD_END / R_WIDTH) / pieces)


def lvs_passives(size):
    """The resistor as the PDK's LVS is to find it (pdk_lvs.reference()):
    its pieces side by side between the switches' node and the pad."""
    res = resistor(size["rs"])
    return [dict(kind="rppd", a="x", b="pad", w=res["w"], l=res["l"]) for _ in range(res["pieces"])]


def output_cell(name, n_up, n_dn, res):
    """The output stage as one cell of the standard cells' rows: the two
    switches as one array of NMOS fingers FINGER long, and the resistor's
    pieces beside it.  The currents of the line run in Metal2 to Metal5
    together: four bars across the fingers (two on the supply at the swing,
    two on the node between the switches), and a plate over each end of the
    resistor.  Each switch's gates share their first metal, and have one
    pin on Metal2: gu and gd.
    Returns (the cell, {net: (layer, x, y)} where vsw, x and pad are found).
    """
    f = int(round(FINGER * 1e9))
    lo, hi = 590, 590 + f                       # the fingers' diffusion, as far up as a row's well leaves
    if f < 1970 or hi > 3080:
        raise ValueError("the output stage is drawn for fingers of 2 um")
    bars = [(615, 945), (1155, 1485), (1695, 2025), (2235, 2565)]      # 330 nm, 210 apart
    pitch = rows.CONT + 2 * rows.CONT_GATE + rows.L_MIN
    strap = (120, 1020)                         # the swing's bars joined, at the left
    x0 = strap[1] + 240 + 150                   # the first column
    n = n_up + n_dn
    cols = [x0 + k * pitch for k in range(n + 1)]
    # Columns: the swing and the middle node in turn under the upper switch, the last of them the
    # middle node, which is also the lower switch's first; then ground and the middle node in turn.
    nets = [("vsw" if (n_up - k) % 2 else "x") for k in range(n_up + 1)] + [("vss" if k % 2 else "x") for k in range(1, n_dn + 1)]
    if nets[n_up] != "x":
        raise ValueError("the switches do not share a column")
    xs = (cols[-1] + 150 + 300, cols[-1] + 150 + 300 + 900)             # the middle node's bars joined, at the right
    pw, pl = int(round(res["w"] * 1e9)), int(round(res["l"] * 1e9))
    rx = xs[1] + 240 + 200                      # the first piece of the resistor
    ry = 680                                    # its lower end
    r_pitch = pw + 180                          # Rppd.b
    r_end = rx + (res["pieces"] - 1) * r_pitch + pw
    width = -(-(r_end + 200 + 160) // rows.SITE) * rows.SITE
    cell = rows.Cell(name, width)
    cell.rails(well=False, well_from=3390)
    cell.box("Activ", cols[0] - 150, lo, cols[-1] + 150, hi)
    gate_y = hi + 250
    for k in range(n):
        xg = cols[k] + pitch // 2
        cell.box("GatPoly", xg - rows.L_MIN // 2, lo - rows.POLY_END, xg + rows.L_MIN // 2, gate_y)
        cell.box("GatPoly", xg - 150, gate_y, xg + 150, gate_y + 300)
        cell.box("Cont", xg - 80, gate_y + 70, xg + 80, gate_y + 230)
    for net, a, b in (("gu", 0, n_up - 1), ("gd", n_up, n - 1)):
        # the gates' first metal, and its pin: a strip of Metal2 at the end nearer the pre-driver that
        # holds two of the router's tracks, as the pins of rows.strip() do, so that the two gates'
        # wires do not need the same one
        cell.box("Metal1", cols[a] + pitch // 2 - 150, gate_y, cols[b] + pitch // 2 + 150, gate_y + 300)
        xg = cols[a] + pitch // 2
        cell.box("Via1", xg - rows.VIA, gate_y + 150 - rows.VIA, xg + rows.VIA, gate_y + 150 + rows.VIA)
        if not rows.PIN_P[0] + 50 <= gate_y + 150 - rows.VIA or bars[-1][1] + 210 > rows.PIN_P[0]:
            raise ValueError("the gates' pins do not fit over the fingers")
        cell.pin(net, net, "Metal2", xg - rows.PIN, rows.PIN_P[0], xg + rows.PIN, rows.PIN_P[1])
    ys = rows._contacts(lo, hi)
    for k, net in enumerate(nets):
        for y in ys:
            cell.box("Cont", cols[k] - 80, y, cols[k] + 80, y + 160)
        cell.box("Metal1", cols[k] - rows.COL, rows.RAIL if net == "vss" else ys[0] - 50, cols[k] + rows.COL, ys[-1] + 210)
        for i, (b0, b1) in enumerate(bars):
            # the swing's bars are the second and fourth over the upper switch; the others are the middle node's
            on = "vsw" if (i % 2 and k < n_up) else "x"
            if net == on and not (i % 2 and k < n_up + 2 and net == "x"):
                for via in rows.VIAS:
                    cell.box(via, cols[k] - 95, b0 + 70, cols[k] + 95, b0 + 260)
    for layer in rows.METALS[1:]:
        for i, (b0, b1) in enumerate(bars):
            if i % 2:
                cell.metal(layer, strap[0], b0, cols[n_up - 1] + 160, b1)
                cell.metal(layer, cols[n_up + 2] - 160, b0, xs[1], b1)
            else:
                cell.metal(layer, cols[0] - 150, b0, xs[1], b1)
        cell.metal(layer, strap[0], bars[1][0], strap[1], bars[3][1])
        cell.metal(layer, xs[0], bars[0][0], xs[1], bars[3][1])
    # The resistor's pieces, as the PDK's generator draws one, and the plates over their ends.
    body = ry + 430
    plate_x = (bars[0][0], 1400)                # the middle node's, over the lower ends
    plate_pad = (body + pl + 130, bars[3][1])   # the pad's, over the upper ends
    if plate_pad[0] - plate_x[1] < 240:
        raise ValueError("the resistor's pieces are too short for the plates over their ends")
    marks = {}
    for i in range(res["pieces"]):
        x = rx + i * r_pitch
        cell.box("GatPoly", x, ry, x + pw, body)
        cell.box("GatPoly", x, body + pl, x + pw, body + pl + 430)
        cell.box("PolyRes", x, body, x + pw, body + pl)
        cell.box("HeatRes", x, body, x + pw, body + pl)
        cell.box("Cont", x + 70, ry + 70, x + pw - 70, ry + 230)
        cell.box("Cont", x + 70, body + pl + 200, x + pw - 70, body + pl + 360)
        for y in (ry, body + pl + 130):
            cell.box("Metal1", x + 20, y, x + pw - 20, y + 300)
            rows.stack(cell, x + 20, y, x + pw - 20, y + 300, metal=False, most=2)
        marks["r%d" % i] = dict(a=(x + pw // 2, ry + 150), b=(x + pw // 2, body + pl + 280))
    cell.box("SalBlock", rx - 200, body, r_end + 200, body + pl)
    cell.box("EXTBlock", rx - 200, body - 610, r_end + 200, body + pl + 610)
    cell.box("pSD", rx - 180, body - 610, r_end + 180, body + pl + 610)
    for layer in rows.METALS[1:]:
        cell.metal(layer, xs[0], plate_x[0], r_end, plate_x[1])
        cell.metal(layer, rx, plate_pad[0], r_end, plate_pad[1])
    where = dict(vsw=("Metal5", (strap[0] + strap[1]) // 2, (bars[1][0] + bars[3][1]) // 2),
                 x=("Metal5", (xs[0] + xs[1]) // 2, (bars[0][0] + bars[3][1]) // 2),
                 pad=("Metal5", (rx + r_end) // 2, (plate_pad[0] + plate_pad[1]) // 2))
    return cell, where, marks


def layout_cells(sub, size):
    """The twin's two cells: the pre-driver's transistors in the rows'
    strips, and the output stage.  Returns (cells, places of the output
    cell's own nets, its resistor's ends)."""
    w = stages(size)
    inv = lambda a, y, wn: rows.inverter(a, y, 2.0 * wn, wn)
    np_, ep = rows.fingers(2.0 * w["e_dn"], "p")
    nn, en = rows.fingers(w["e_dn"], "n")
    if np_ != 1 or nn != 1:
        raise ValueError("the transmission gate is drawn as one finger each")
    gate = dict(gates=["vss", None, "vdd"], kinds=["p", "", "n"], p=["a", "bd", None, None],
                n=[None, None, "a", "bd"], wp=ep, wn=en)
    pre = rows.strip(sub + "_pre", [inv("d", "a", w["i1"]), inv("a", "bu", w["e_up"]), inv("bu", "cu", w["m_up"]),
                                    gate, inv("bd", "cd", w["m_dn"]), inv("cd", "gd", w["f_dn"]),
                                    inv("cu", "gu", w["f_up"])])
    out, where, ends = output_cell(sub + "_out", size["n_up"], size["n_dn"], resistor(size["rs"]))
    return [pre, out], where, ends


def layout(twins_dir, sub, size, swing, pdk_root=None, log=print):
    """Lay the twin out (row_layout.py) and write the circuit extracted from
    it as <sub>_layout.sp: a subckt with the twin's ports and its two ideal
    supplies, its resistor the PDK's device.  Returns the layout's record."""
    (pre, out), where, ends = layout_cells(sub, size)
    res = resistor(size["rs"])
    nets = {}
    for inst, cell in (("pre", pre), ("out", out)):
        for pin, net in cell.net.items():
            nets.setdefault(net, []).append((inst, pin))
    at = (row_layout.MARGIN_X + pre.width, row_layout.MARGIN_Y)
    record = row_layout.build(
        twins_dir, sub, [pre, out], [[("pre", pre.name), ("out", out.name)]], nets, {"d": ("left", rows.H // 2)},
        # the twin's transistors, without the wiring a layout made before left in its netlist
        netlist(sub, dict(size, wiring=None), swing, dialect="ngspice"), pdk_root, log, title="The line driver",
        labels={k: (dict(Metal5="met5")[v[0]], at[0] + v[1], at[1] + v[2]) for k, v in where.items()},
        resistors=[dict(a=(at[0] + e["a"][0], at[1] + e["a"][1]), b=(at[0] + e["b"][0], at[1] + e["b"][1]),
                        w=1e6 * res["w"], l=1e6 * res["l"]) for e in ends.values()],
        head=["vdd vdd 0 %.4g" % sg13g2.VDD, "vsw vsw 0 %.6g" % swing, "vgnd vss 0 0"],
        circuit_ports=["d", "pad"], picture=(3000, 600), lvs_passives=lvs_passives(size))
    record["resistor"] = res
    return record


LAYOUT_NEAR = 0.0125          # of the output resistance: how near the layout's has to come to it
LAYOUT_TRIES = 5
WIRED = ("d", "a", "bu", "cu", "gu", "bd", "cd", "gd", "x", "pad")      # the nets whose wiring the twin is given


def size_on_layout(design, twins_dir, sub, size, pdk_root=None, log=print):
    """Size the twin again on its own layout.  The contacts, vias and bars
    of a layout add to both switches' resistance; the layout is made, its
    circuit measured, and then the resistor is made smaller by what the
    wiring adds on average (the two together stay SHARE of the output
    resistance) and each switch is given the fingers that make up the rest,
    until the layout's output resistance is within LAYOUT_NEAR of the one
    wanted both ways.

    Returns (size, the layout's record, its circuit's text).  The size has
    a new entry, wiring: what the twin's netlist then carries of the layout
    (r_up, r_dn: ohm between each switch and the resistor; c: {net: F}), so
    that the twin stays the layout's schematic.
    """
    s = design.spec
    r_dn, r_up = switch_resistance(design, twins_dir, pdk_root)
    size = dict(size, wiring=None)
    best = None
    for k in range(LAYOUT_TRIES):
        record = layout(twins_dir, sub, size, s.swing, pdk_root, log)
        if not record["extracted"]["matches"]:
            raise ValueError("the layout's transistors are not the twin's: %s" % record["extracted"].get("differs"))
        with open(os.path.join(twins_dir, record["file"])) as f:
            deck = f.read()
        m = resistance(design, twins_dir, sub, size, pdk_root=pdk_root, layout=deck)
        off = max(abs(m["r_low"] - s.r_tx), abs(m["r_high"] - s.r_tx))
        log("  on this layout %s with the data low and %s with it high (%d and %d fingers, %s of resistor)"
            % (eng(m["r_low"], "ohm"), eng(m["r_high"], "ohm"), size["n_dn"], size["n_up"],
               eng(resistor(size["rs"])["r"], "ohm")))
        if best is None or off < best[0]:
            best = (off, dict(size), record, deck, m)
        if off <= LAYOUT_NEAR * s.r_tx or k == LAYOUT_TRIES - 1:
            break
        rs = resistor(size["rs"])["r"]
        w_dn, w_up = m["r_low"] - r_dn / size["n_dn"] - rs, m["r_high"] - r_up / size["n_up"] - rs
        rs = SHARE * s.r_tx - 0.5 * (w_dn + w_up)
        if rs < 0.2 * s.r_tx:
            raise ValueError("the layout's wiring leaves the resistor under a fifth of the output resistance")
        n_dn = max(1, int(round(r_dn / (s.r_tx - rs - w_dn))))
        n_up = max(1, int(round(r_up / (s.r_tx - rs - w_up))))
        again = dict(size, n_dn=n_dn, n_up=n_up,
                     rs=float(s.r_tx - 0.5 * (r_dn / n_dn + w_dn + r_up / n_up + w_up)))
        if (again["n_dn"], again["n_up"], resistor(again["rs"])) == (size["n_dn"], size["n_up"], resistor(size["rs"])):
            break                       # as near as whole fingers and the resistor's grid come
        size = again
    last = size
    off, size, record, deck, m = best
    if size != last:
        # the layout left in the directory is the last tried: make the best one again
        record = layout(twins_dir, sub, size, s.swing, pdk_root, lambda *a: None)
        with open(os.path.join(twins_dir, record["file"])) as f:
            deck = f.read()
    bare = resistance(design, twins_dir, sub, size, pdk_root=pdk_root)
    c = record["extracted"]["wiring_of"]
    size["wiring"] = dict(r_up=max(0.0, m["r_high"] - bare["r_high"]), r_dn=max(0.0, m["r_low"] - bare["r_low"]),
                          c={k: float(c[k]) for k in WIRED if c.get(k)})
    record["near"] = off / s.r_tx
    return size, record, deck


def devices(sub, size, swing):
    """The twin's devices as the PDK's cell generators take them, read from
    the twin's own netlist.  The resistor, an ideal element in the twin, is
    here pieces of unsilicided polysilicon side by side; the two supplies are
    not in it."""
    out = []
    for line in netlist(sub, size, swing, dialect="ngspice").splitlines():
        m = re.match(r"x(\w+) \S+ \S+ \S+ \S+ sg13_lv_([np])mos w=(\S+) l=(\S+) ng=(\d+) m=(\d+)$", line)
        if m:
            name, kind, w, l, ng, mult = m.groups()
            out.append(dict(name=name, kind="transistors", cell=kind + "mos", count=int(mult),
                            params=dict(w="%.6gu" % (1e6 * float(w)), l="%.6gu" % (1e6 * float(l)), ng=ng)))
        m = re.match(r"(rs) \S+ \S+ (\S+)$", line)
        if m:
            r = resistor(size["rs"])
            out.append(dict(name=m.group(1), kind="resistors", cell="rppd", count=r["pieces"],
                            params=dict(R=r["r"] * r["pieces"], w="%.6gu" % (1e6 * r["w"]))))
    return out


def cover(sub, size, swing, pdk_root=None):
    """What the twin's devices cover, each drawn alone by the PDK's cell
    generators (cells.py): dict(total, kinds, cells), in m^2.  Not a layout."""
    got = cells.cover(devices(sub, size, swing), pdk_root)
    return dict(total=got["total"], kinds=got["kinds"],
                cells=[dict(name=c["name"], cell=c["cell"], count=c["count"], width=c["width"], height=c["height"])
                       for c in got["cells"]])


def resistor_corners(pdk_root=None):
    """{corner section of the PDK's cornerRES.lib: its polysilicon resistor's
    sheet resistance as a multiple of the typical one}."""
    path = os.path.join(sg13g2.pdk_root(pdk_root), sg13g2.PDK, "libs.tech", "ngspice", "models", "cornerRES.lib")
    with open(path) as f:
        text = f.read()
    got = {}
    for m in re.finditer(r"^\.LIB\s+(\w+)\s*$(.*?)^\.ENDL", text, re.M | re.S | re.I):
        v = re.search(r"^\s*\.param\s+rsh_rppd\s*=\s*([-+.\deE]+)", m.group(2), re.M)
        if v:
            got[m.group(1)] = float(v.group(1))
    if "res_typ" not in got:
        raise ValueError("%s: no typical sheet resistance for rppd" % path)
    return {k: v / got["res_typ"] for k, v in got.items()}


def stream(n):
    """n bits of the pseudo-random sequence of 127 the twin is run on."""
    state, out = 0x5A, []
    for _ in range(n):
        bit = ((state >> 6) ^ (state >> 5)) & 1
        out.append(bit)
        state = ((state << 1) | bit) & 0x7F
    return out


def _edges(bits, ui, t0, lo, hi, ramp):
    """A source that has bits[k] from t0 + k ui on, as a level between lo and
    hi that it comes to linearly over `ramp`."""
    level = lambda b: hi if b else lo
    pts = ["0 %.6g" % level(bits[0])]
    for k in range(1, len(bits)):
        if bits[k] != bits[k - 1]:
            pts.append("%s %.6g %s %.6g" % (ngspice.at(t0 + k * ui), level(bits[k - 1]),
                                           ngspice.at(t0 + k * ui + ramp), level(bits[k])))
    return "pwl(" + " ".join(pts) + ")"


def line(design, a, b, tag):
    """The channel the IP was designed on between nodes a and b, as elements
    whose names begin with `tag`: the two pad capacitances, the ladder and
    the termination (what <name>_chan is)."""
    s, ch = design.spec, design.blocks["chan"]
    nodes = [a] + ["%sj%d" % (tag, i) for i in range(1, ch["n"])] + [b]
    out = ["c%stx %s 0 %.6g" % (tag, a, s.c_pad_tx), "c%srx %s 0 %.6g" % (tag, b, s.c_pad_rx)]
    for i in range(ch["n"]):
        p, q = nodes[i], nodes[i + 1]
        out += ["c%sa%d %s 0 %.6g" % (tag, i, p, ch["c"] / 2.0),
                "r%ss%d %s %sm%d %.6g" % (tag, i, p, tag, i, ch["r"]),
                "l%ss%d %sm%d %s %.6g" % (tag, i, tag, i, q, ch["l"]),
                "c%sb%d %s 0 %.6g" % (tag, i, q, ch["c"] / 2.0)]
    if s.r_end > 0:
        out += ["r%sterm %s %svt %.6g" % (tag, b, tag, s.r_end), "v%sterm %svt 0 %.6g" % (tag, tag, s.v_end)]
    return out


def block(design, bits, t0, pad, tag):
    """The behavioral driver, as the engine has it, sending `bits` to node
    `pad`: the data's edge of one control ramp, the first-order edge and the
    output resistance."""
    s = design.spec
    return ["v%sd %sd 0 %s" % (tag, tag, _edges(bits, design.ui, t0, 0.0, s.swing, design.t_ctl)),
            "r%se %sd %se 1k" % (tag, tag, tag), "c%se %se 0 %.6g" % (tag, tag, design.blocks["drv"]["tau"] / 1e3),
            "e%sb %sb 0 %se 0 1" % (tag, tag, tag), "r%so %sb %s %.6g" % (tag, tag, pad, s.r_tx)]


def _crossings(t, v, level, rising):
    s = v > level
    i = np.nonzero(s[1:] != s[:-1])[0]
    i = i[(v[i + 1] > v[i]) == rising]
    return t[i] + (level - v[i]) * (t[i + 1] - t[i]) / (v[i + 1] - v[i])


def _circuit(size, swing, vdd, r_scale, res, layout=None):
    """The subckt `drv` a run is made on: the twin, or with `layout` (the
    text of <sub>_layout.sp) the circuit extracted from its layout, its
    pre-driver's supply at `vdd` and its resistor the PDK's at the corner
    `res` of the PDK's resistor file."""
    if layout is None:
        return netlist("drv", size, swing, dialect="ngspice", vdd=vdd, r_scale=r_scale)
    text, n = re.subn(r"^\.subckt \S+ d pad$", ".subckt drv d pad", layout, flags=re.M)
    text, m = re.subn(r"^vdd vdd 0 \S+$", "vdd vdd 0 %.4g" % vdd, text, flags=re.M)
    if n != 1 or m != 1:
        raise ValueError("the layout's circuit is not the line driver's")
    return ".lib cornerRES.lib %s\n%s" % (res, text)


def simulate(design, twins_dir, sub, size, corner="typical", pdk_root=None, bits=BITS, layout=None):
    """Send a pseudo-random sequence down the IP's channel from the twin and,
    beside it, from the behavioral block; returns the measurements of that
    run (dict).  The data comes to the twin as the link's harness gives it:
    a ramp of one control edge from CTL_R.  layout: the circuit extracted
    from the twin's layout, to run in the twin's place."""
    s = design.spec
    lib, vf, temp, res = CORNERS[corner]
    r_scale = resistor_corners(pdk_root).get(res, 1.0)
    ui, t0 = design.ui, 2.0 * design.ui
    data = stream(bits)
    deck = [_circuit(size, s.swing, vf * s.vdd, r_scale, res, layout),
            "vd d0 0 " + _edges(data, ui, t0, 0.0, vf * s.vdd, design.t_ctl), "rd d0 d %g" % CTL_R,
            "xt d pt drv"] + line(design, "pt", "rt", "t") + block(design, data, t0, "pb", "b") + line(
                design, "pb", "rb", "b")
    # The supplies are inside the subckt: their currents by its instance.
    t_end = t0 + bits * ui
    sig = ["v(pt)", "v(rt)", "v(rb)", "i(v.xt.vdd)", "i(v.xt.vsw)", "i(vd)"]
    got = ngspice.batch("\n".join(deck), "tran %.6g %.6g\nwrdata w.txt %s\n" % (ui / 500.0, t_end, " ".join(sig)),
                        os.path.join(twins_dir, "ngspice-osdi"), pdk_root, corner=lib, temp=temp, save=sig)["w"]
    t = got[:, 0]
    pt, rt, rb, ivdd, ivsw, ivd = (got[:, 2 * i + 1] for i in range(6))
    sel = (t > t0 + SKIP * ui)
    span = t[sel][-1] - t[sel][0]
    out = dict(corner=corner, vdd=vf * s.vdd, r_scale=r_scale)
    out["power_vdd"] = float(-area_under(ivdd[sel], t[sel]) / span * vf * s.vdd)
    out["power_swing"] = float(-area_under(ivsw[sel], t[sel]) / span * s.swing)
    out["power"] = out["power_vdd"] + out["power_swing"]
    out["low"], out["high"] = float(np.min(rt[sel])), float(np.max(rt[sel]))
    # The twin against the block at the receiver's pad: the delay that brings
    # them together, then what is left.
    tt = np.arange(t0 + SKIP * ui, t_end - 2.0 * ui, ui / 250.0)
    ref = np.interp(tt, t, rb)
    best = None
    for shift in np.arange(0.0, 2.0 * ui, ui / 250.0):
        e = np.interp(tt + shift, t, rt) - ref
        r = float(np.sqrt(np.mean(e * e)))
        if best is None or r < best[0]:
            best = (r, float(shift), float(np.max(np.abs(e))))
    out["rms"], out["delay"], out["worst"] = best
    mid = 0.5 * (out["low"] + out["high"])
    first = t0 + SKIP * ui

    def times(v, level, rising):
        x = _crossings(t, v, level, rising)
        return x[x > first]

    def pairs(a, b):
        # each crossing of the first level with the one of the second that follows it, if that comes
        # before the first level is crossed again: an edge that does not get to both is left out
        got = []
        for i, x in enumerate(a):
            later = b[b > x]
            if len(later) and (i + 1 == len(a) or later[0] < a[i + 1]) and later[0] - x < ui:
                got.append(later[0] - x)
        return float(np.mean(got)) if got else float("nan")

    lo, hi = out["low"] + 0.2 * (out["high"] - out["low"]), out["low"] + 0.8 * (out["high"] - out["low"])
    for name, v in (("twin", rt), ("block", rb)):
        out["rise_" + name] = pairs(times(v, lo, True), times(v, hi, True))
        out["fall_" + name] = pairs(times(v, hi, False), times(v, lo, False))
    out["delay_rise"] = pairs(times(rb, mid, True), times(rt, mid, True))
    out["delay_fall"] = pairs(times(rb, mid, False), times(rt, mid, False))
    # What the data's source gave the input for each of its edges.
    edges = sum(1 for k in range(SKIP + 1, bits) if data[k] != data[k - 1])
    out["c_in"] = float(area_under(np.abs(ivd[sel]), t[sel]) / max(1, edges) / (vf * s.vdd))
    return out


def resistance(design, twins_dir, sub, size, corner="typical", pdk_root=None, layout=None):
    """The twin's output with the data held low and held high: its level
    with nothing on the pad, its resistance there (to 20 mV either way), its
    resistance to the middle of the swing, and its own capacitance.  dict."""
    s = design.spec
    lib, vf, temp, res = CORNERS[corner]
    r_scale = resistor_corners(pdk_root).get(res, 1.0)
    step = 0.02
    deck = [_circuit(size, s.swing, vf * s.vdd, r_scale, res, layout),
            "vlo dlo 0 0", "vhi dhi 0 %.6g" % (vf * s.vdd), "vp p 0 dc 0 ac 1",
            "va pa p 0", "vb pb p 0", "xlo dlo pa drv", "xhi dhi pb drv"]
    n = int(round(s.swing / step))
    f = 1e9
    ctl = ("dc vp 0 %.6g %.6g\nwrdata dc.txt i(va) i(vb)\n"
           "alter vp dc=0\nac lin 1 %g %g\nwrdata aclo.txt i(va)\n"
           "alter vp dc=%.6g\nac lin 1 %g %g\nwrdata achi.txt i(vb)\n" % (n * step, step, f, f, n * step, f, f))
    got = ngspice.batch("\n".join(deck), ctl, os.path.join(twins_dir, "ngspice-osdi"), pdk_root, corner=lib,
                        temp=temp)
    # A source's current runs from its first node through it: va's is what
    # the twin's pad gives the forced level, and its negative what it takes.
    v, ilo, ihi = got["dc"][:, 0], -got["dc"][:, 1], -got["dc"][:, 3]
    mid = int(round(0.5 * n))
    out = dict(corner=corner,
               r_low=float(step / (ilo[1] - ilo[0])), r_high=float(step / (ihi[-1] - ihi[-2])),
               r_low_mid=float(v[mid] / (ilo[mid] - ilo[0])) if ilo[mid] != ilo[0] else float("nan"),
               r_high_mid=float((v[-1] - v[mid]) / (ihi[-1] - ihi[mid])) if ihi[-1] != ihi[mid] else float("nan"),
               v_low=float(np.interp(0.0, ilo, v)) if ilo[0] <= 0.0 <= ilo[-1] else 0.0,
               v_high=float(np.interp(0.0, ihi, v)) if ihi[0] <= 0.0 <= ihi[-1] else float(v[-1]))
    for key, name in (("c_low", "aclo"), ("c_high", "achi")):
        out[key] = float(abs(got[name][0, 2]) / (2.0 * math.pi * f))
    return out


def switch_resistance(design, twins_dir, pdk_root=None):
    """(lower, upper): ohms of one finger of each switch where the line has
    settled, the lower one at ground and the upper one at the swing."""
    s = design.spec
    step = 0.01
    deck = ["vg g 0 %.6g" % s.vdd, "vsw vsw 0 %.6g" % s.swing, "vx x 0 0",
            "va xa x 0", "vb xb x 0",
            "xdn xa g 0 0 sg13_lv_nmos w=%.6g l=0.13u ng=1 m=1" % FINGER,
            "xup vsw g xb 0 sg13_lv_nmos w=%.6g l=0.13u ng=1 m=1" % FINGER]
    got = ngspice.batch("\n".join(deck), "dc vx 0 %.6g %.6g\nwrdata dc.txt i(va) i(vb)\n" % (s.swing, step),
                        os.path.join(twins_dir, "ngspice-osdi"), pdk_root)["dc"]
    idn, iup = got[:, 1], got[:, 3]
    return float(step / abs(idn[1] - idn[0])), float(step / abs(iup[-1] - iup[-2]))


def size_twin(design, twins_dir, sub, log=print, pdk_root=None):
    """The switches from their measured resistance, then the last inverter of
    each phase by trying it: the pair that leaves the line least different
    from the behavioral block's."""
    s = design.spec
    r_dn, r_up = switch_resistance(design, twins_dir, pdk_root)
    want = (1.0 - SHARE) * s.r_tx
    n_dn, n_up = max(1, int(round(r_dn / want))), max(1, int(round(r_up / want)))
    # The resistor makes up what the two switches, as they came out in whole
    # fingers, leave of the output resistance on average.
    rs = s.r_tx - 0.5 * (r_dn / n_dn + r_up / n_up)
    log("  a finger of %s is %s to ground and %s to the swing: %d and %d fingers, and %s of resistor"
        % (eng(FINGER, "m"), eng(r_dn, "ohm"), eng(r_up, "ohm"), n_dn, n_up, eng(rs, "ohm")))
    return last_inverters(design, twins_dir, sub, dict(n_up=n_up, n_dn=n_dn, rs=float(rs)), log, pdk_root)


def last_inverters(design, twins_dir, sub, size, log=print, pdk_root=None):
    """The last inverter of each phase by trying it: the pair that leaves
    the line least different from the behavioral block's.  With the wiring
    of a layout in `size`, on the twin that has it."""
    size = dict(size, last_up=LAST_UP[len(LAST_UP) // 2], last_dn=LAST_DN[len(LAST_DN) // 2])
    tried = {}

    def rms(lu, ld):
        if (lu, ld) not in tried:
            tried[(lu, ld)] = simulate(design, twins_dir, sub, dict(size, last_up=lu, last_dn=ld),
                                       pdk_root=pdk_root, bits=48)["rms"]
        return tried[(lu, ld)]

    for _ in range(2):
        size["last_up"] = min(LAST_UP, key=lambda lu: rms(lu, size["last_dn"]))
        size["last_dn"] = min(LAST_DN, key=lambda ld: rms(size["last_up"], ld))
    log("  the last inverters drive %g and %g times their own input: %s rms from the block's line"
        % (size["last_up"], size["last_dn"], eng(rms(size["last_up"], size["last_dn"]), "V")))
    return size


def characterize(design, twins_dir, sub, size, pdk_root=None, log=print, layout=None):
    """Measure the twin at each corner: on the line beside the behavioral
    block, and its output with the data held.  layout: the circuit
    extracted from its layout, to measure in its place."""
    out = dict(corners={})
    for corner in CORNERS:
        try:
            m = simulate(design, twins_dir, sub, size, corner, pdk_root, layout=layout)
            m.update(resistance(design, twins_dir, sub, size, corner, pdk_root, layout=layout))
            out["corners"][corner] = m
        except ValueError as e:
            if corner == "typical":
                raise
            log("  the %s corner was not run: %s" % (corner, str(e).splitlines()[0]))
    out.update(out["corners"]["typical"])
    return out


def build(ip_dir, name, design, pdk_root=None, log=print, layout=False, run=True):
    """Size, write and characterize the twin for one IP.

    layout: also lay it out (row_layout.py: OpenROAD and layopt), size it
    again on the layout and measure the circuit extracted from it.  Without
    it, a layout made before for the same IP is kept with its size, and
    measured again.
    """
    s = design.spec
    if not run:
        raise ValueError("the line driver's twin is sized by running it: --no-run is not for it")
    if not ngspice.available():
        raise ValueError("the line driver's twin is sized and measured on ngspice with the PDK's library: "
                         "ngspice and openvaf-r are needed")
    twins_dir = os.path.join(ip_dir, "twins")
    os.makedirs(twins_dir, exist_ok=True)
    with open(os.path.join(twins_dir, VA_FILE), "w") as f:
        f.write(sg13g2.psp_single_file(pdk_root))
    pdk_license = os.path.join(sg13g2.pdk_root(pdk_root), "LICENSE")
    if os.path.isfile(pdk_license):
        shutil.copyfile(pdk_license, os.path.join(twins_dir, PDK_LICENSE_FILE))
    path, sub = twin_paths(ip_dir, name, "drv", PROCESS)
    made_for = [s.r_tx, s.swing, s.rate, s.vdd, design.blocks["drv"]["tau"]]
    before, drawn, deck = {}, None, None
    if os.path.isfile(os.path.join(twins_dir, sub + ".json")):
        with open(os.path.join(twins_dir, sub + ".json")) as f:
            before = json.load(f)
    if layout:
        if not row_layout.available():
            raise ValueError("a layout needs openroad on PATH and layopt (set PGRIN_LAYOPT to the directory "
                             "that holds the package)")
    elif (before.get("layout") and before.get("made_for") == made_for
          and os.path.isfile(os.path.join(twins_dir, before["layout"]["file"]))):
        size, drawn = before["size"], dict(before["layout"], measured=None)
        with open(os.path.join(twins_dir, drawn["file"])) as f:
            deck = f.read()
        log("%s: the size and the layout made before are kept" % sub)
    if drawn is None:
        log("%s: sizing for %s of output resistance and the block's edge (%s)"
            % (sub, eng(s.r_tx, "ohm"), eng(design.blocks["drv"]["tau"], "s")))
        size = size_twin(design, twins_dir, sub, log, pdk_root)
        if layout:
            size, drawn, deck = size_on_layout(design, twins_dir, sub, size, pdk_root, log)
            # the last inverters once more, now that the twin has the layout's wiring to drive
            again = last_inverters(design, twins_dir, sub, size, log, pdk_root)
            if (again["last_up"], again["last_dn"]) != (size["last_up"], size["last_dn"]):
                size, drawn, deck = size_on_layout(design, twins_dir, sub, again, pdk_root, log)
    meas = characterize(design, twins_dir, sub, size, pdk_root, log)
    meas["cover"] = None
    if cells.available(pdk_root):
        try:
            meas["cover"] = cover(sub, size, s.swing, pdk_root)
        except ValueError as e:
            log("  the devices were not drawn: %s" % str(e).splitlines()[0])
    if drawn:
        log("  measuring the circuit extracted from the layout")
        drawn["measured"] = characterize(design, twins_dir, sub, size, pdk_root, log, layout=deck)
    w = stages(size)
    note = ("* Sized for '%s': switches of %s to the swing and %s to ground, %s of resistor;\n"
            "* the last inverters %s and %s (NMOS; a PMOS is twice its NMOS).\n"
            "* Measured: %s with the data low and %s with it high; the line comes %s after the\n"
            "* behavioral block's.\n"
            % (name, eng(size["n_up"] * FINGER, "m"), eng(size["n_dn"] * FINGER, "m"),
               eng(resistor(size["rs"])["r"], "ohm"),
               eng(w["f_up"], "m"), eng(w["f_dn"], "m"), eng(meas["r_low"], "ohm"), eng(meas["r_high"], "ohm"),
               eng(meas["delay"], "s")))
    with open(path, "w") as f:
        f.write(netlist(sub, size, s.swing, note, cards=sg13g2.Cards(pdk_root, tag=CARD_TAG)))
    record = dict(block="drv", process=PROCESS, subckt=sub, file=os.path.basename(path), size=size,
                  stages=w, measured=meas, layout=drawn, made_for=made_for)
    with open(os.path.join(twins_dir, sub + ".json"), "w") as f:
        json.dump(record, f, indent=1)
        f.write("\n")
    return record


def delay(ip_dir, name):
    """Seconds the twin's line comes after the behavioral block's, from the
    record `build` wrote; None if there is none."""
    path = os.path.join(ip_dir, "twins", "%s_drv_%s.json" % (name, PROCESS))
    if not os.path.isfile(path):
        return None
    with open(path) as f:
        return json.load(f)["measured"]["delay"]


def summary(record, design):
    """The twin's record as text."""
    m, s, size = record["measured"], design.spec, record["size"]
    w = record["stages"]
    pc = lambda v: "%.1f%%" % (100.0 * v / s.swing)
    lines = [
        "%s" % record["subckt"],
        "  size              switches of %s to the swing and %s to ground, %s of resistor" % (
            eng(size["n_up"] * FINGER, "m"), eng(size["n_dn"] * FINGER, "m"), eng(resistor(size["rs"])["r"], "ohm")),
        "                    last inverters %s and %s of NMOS (driving %g and %g times their input)" % (
            eng(w["f_up"], "m"), eng(w["f_dn"], "m"), size["last_up"], size["last_dn"]),
        "  output resistance %s with the data low, %s with it high (the block has %s);" % (
            eng(m["r_low"], "ohm"), eng(m["r_high"], "ohm"), eng(s.r_tx, "ohm")),
        "                    to the middle of the swing %s from low and %s from high" % (
            eng(m["r_low_mid"], "ohm"), eng(m["r_high_mid"], "ohm")),
        "  levels            %s and %s with nothing on the pad" % (
            eng(m["v_low"] if abs(m["v_low"]) > 1e-6 else 0.0, "V").strip(), eng(m["v_high"], "V")),
        "  on the line       the receiver's pad is %s rms from the behavioral block's, %s at most" % (
            eng(m["rms"], "V"), eng(m["worst"], "V")),
        "                    (%s and %s of the swing), once the block's is taken %s later" % (
            pc(m["rms"]), pc(m["worst"]), eng(m["delay"], "s")),
        "  edges there       rise %s, fall %s from 20%% to 80%% (the block: %s); rising edges come" % (
            eng(m["rise_twin"], "s"), eng(m["fall_twin"], "s"), eng(m["rise_block"], "s")),
        "                    %s after the block's and falling ones %s" % (
            eng(m["delay_rise"], "s"), eng(m["delay_fall"], "s")),
        "  capacitance       its input %s; its own on the pad %s low and %s high (the pad has %s)" % (
            eng(m["c_in"], "F"), eng(m["c_low"], "F"), eng(m["c_high"], "F"), eng(s.c_tx, "F")),
        "  power             %s at %s: %s from the %s supply, %s from the one at the swing" % (
            eng(m["power"], "W"), eng(s.rate, "b/s"), eng(m["power_vdd"], "W"), eng(m["vdd"], "V"),
            eng(m["power_swing"], "W")),
    ]
    for corner in ("slow", "fast"):
        c = m["corners"].get(corner)
        if c:
            lines.append("  %-17s %s and %s (resistor %.2f of typical), %s later than the block, %s rms, %s"
                         % (corner + " corner", eng(c["r_low"], "ohm"), eng(c["r_high"], "ohm"), c["r_scale"],
                            eng(c["delay"], "s"), eng(c["rms"], "V"), eng(c["power"], "W")))
    if m.get("cover"):
        c = m["cover"]
        lines.append("  devices cover     %.0f um^2 as the PDK's cell generators draw them, one beside another"
                     % (1e12 * c["total"]))
        lines.append("                    (%s)%s"
                     % (", ".join("%s %.0f" % (k, 1e12 * v) for k, v in sorted(c["kinds"].items(), reverse=True)),
                        "" if record.get("layout") else ": no layout, which will be larger"))
    else:
        lines.append("  devices cover     not drawn (that needs klayout and the PDK's cell generators)")
    lay = record.get("layout")
    if lay:
        x, wires = lay["extracted"], size.get("wiring") or {}
        lines += [
            "  layout            %.1f x %.1f um of cells (%.0f um^2), %.0f um of wire; %d transistors of %d fingers," % (
                1e6 * lay["core"][0], 1e6 * lay["core"][1], 1e12 * lay["core"][0] * lay["core"][1],
                1e6 * (lay["wire_length"] or 0), x["transistors"], x["fingers"]),
            "                    %s the twin's; design rules %s" % (
                "the same as" if x["matches"] else "NOT the same as",
                {True: "clean", False: "VIOLATED", None: "not checked"}[lay["stream"]["drc_clean"]]),
            "  the PDK's LVS     %s" % pdk_lvs.text(lay["stream"]),
            "  its wiring        is in the twin: %s and %s beside the switches, %s on the pad" % (
                eng(wires.get("r_dn", 0.0), "ohm"), eng(wires.get("r_up", 0.0), "ohm"),
                eng(wires.get("c", {}).get("pad", 0.0), "F"))]
        g = lay.get("measured")
        if g:
            lines += [
                "  from the layout   %s with the data low, %s with it high; to the middle %s and %s" % (
                    eng(g["r_low"], "ohm"), eng(g["r_high"], "ohm"), eng(g["r_low_mid"], "ohm"),
                    eng(g["r_high_mid"], "ohm")),
                "                    the receiver's pad %s rms from the block's, %s at most (%s and %s)," % (
                    eng(g["rms"], "V"), eng(g["worst"], "V"), pc(g["rms"]), pc(g["worst"])),
                "                    %s later; rise %s, fall %s; on the pad %s low and %s high" % (
                    eng(g["delay"], "s"), eng(g["rise_twin"], "s"), eng(g["fall_twin"], "s"),
                    eng(g["c_low"], "F"), eng(g["c_high"], "F")),
                "                    %s: %s from the %s supply, %s from the one at the swing" % (
                    eng(g["power"], "W"), eng(g["power_vdd"], "W"), eng(g["vdd"], "V"), eng(g["power_swing"], "W"))]
            for corner in ("slow", "fast"):
                c = g["corners"].get(corner)
                if c:
                    lines.append("  %-17s %s and %s, %s later than the block, %s rms, %s"
                                 % ("  " + corner, eng(c["r_low"], "ohm"), eng(c["r_high"], "ohm"),
                                    eng(c["delay"], "s"), eng(c["rms"], "V"), eng(c["power"], "W")))
    return "\n".join(lines)
