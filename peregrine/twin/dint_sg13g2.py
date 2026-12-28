# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The difference integrator on IHP SG13G2 (1.2 V CMOS).

The line and the expected waveform sit between ground and the swing, so the
inputs are PMOS.

Squarer.  Two source-coupled pairs, each with one device eight times the
other; one pair has its large device on the line, the other on the expected
waveform.  The two small devices' currents go to one resistor and the two
large devices' currents to a resistor an eighth of it.  With no difference
between the inputs each pair splits its tail current 1:8 whatever that
current is, so the two resistor voltages are equal: nothing that the common
level of the inputs does to the tails (their limited headroom at a high
level, the charge they need when the level moves) appears between them.  A
difference between the inputs raises the small devices' share in one pair
more than it lowers it in the other, and the voltage between the resistors
grows as the square of the difference, flattening for large ones.

For that cancellation the large device is eight copies of the small one, not
a wider transistor (a wide one shares drains between fingers and has less
junction capacitance per width), and the wells are on the supply, not on the
moving tail nodes.

Integrator.  A second PMOS pair turns the voltage between the resistors into
a current; NMOS switches steer it onto the integration capacitor while `en`
is high and to ground otherwise, and a wide NMOS resets the capacitor to
ground.  Half the second pair's tail current flows whatever the inputs do
and is integrated too: a pedestal, the same in every matcher (the receiver
only uses differences between mismatches).  That pair has its own bias
branch: a step of the input level disturbs the squarer's bias line for
several symbols.

Every transistor is as wide as its fingers in a standard cells' row come to,
a mirror's fingers all alike, and every well is on the supply: the twin is
the netlist of a layout (build(layout=True); rows.py and row_layout.py).
Three rows: the two bias branches with the tails they mirror into; the
squarer's two pairs with the second pair between their small devices, the
switches and the reset; the loads, units of polysilicon resistor standing
side by side under the capacitor that is on the larger one's node, and the
integration capacitor.  The capacitors are between Metal5 and TopMetal1.
The router wires it.  What that wiring puts on each net is then put into
the twin, and the two capacitors are sized again for it and for what the
comparators put on the output (size_on_layout()); the circuit extracted from
the layout, its resistors and capacitors the PDK's devices, is measured as
the twin is.  The README says what was measured.
"""

import json
import math
import os
import re
import shutil

import numpy as np

from ..engine import K_B, receiver_noise
from ..pdk import sg13g2
from ..spec import eng
from . import bench, cells, ngspice, pdk_lvs, row_layout, rows, twin_paths
from .. import license_lines

PROCESS = "sg13g2"
VA_FILE = "psp103_sg13g2.va"
PDK_LICENSE_FILE = "LICENSE.IHP-Open-PDK"

# One unit of the circuit.
RATIO = 8                     # large device : small device
UNIT_TAIL = 100e-6            # A, tail of each squarer pair
# The loads as they are drawn: a unit is some pieces of the PDK's polysilicon resistor one after
# another (RES_SERIES of them, unless a size says otherwise: "pieces"), each as long as a standard
# cells' row has room for.  More pieces are more voltage from the squarer for the same current, and
# so a larger capacitance to integrate on, but they cost it more of its range than a larger second
# pair does (in a lane from layouts, 46 mV at the least between a template that fits and one that
# does not with three pieces, 52 mV with two and the second pair doubled): the sizing leaves them.
RES_W, RES_L, RES_SERIES = 0.5e-6, 1.55e-6, 2
UNIT_RS = RES_SERIES * rows.rppd_value(RES_W, RES_L)      # ohm, load of the small devices
UNIT_CB = 40e-15              # F, added on the large devices' load to match the time constants
UNIT_OTA = 40e-6              # A, tail of the second pair
UNIT_GM2 = 0.11e-3            # A/V^2 from inputs to capacitor: first guess, the sizing measures it
RESET_R_W = 1.5e-3            # ohm m, on-resistance of the reset switch times its width
C_MIN = 2e-15                 # F, smallest integration capacitor drawn
CTL_R = 20.0                  # ohm, source resistance of en and rst, as in the link's harness
MAX_RESET_W = 24e-6
V_OUT_MAX = 0.40              # V, where the second pair's output device leaves saturation
BIAS = (("vbp", 100e-6), ("vbq", 50e-6))      # the two bias currents, each out of its line: ideal sources
# The second pair's current is integrated whole, half of it whatever the inputs do.  A unit's is
# for a window of T_UNIT (12 of the 16 ticks of a 4 Gb/s symbol): over a longer one the same
# current would fill any capacitor that can be drawn, so a slower link's pair takes that many
# times less (size["slow"]: its bias current is divided, its transistors stay as wide), and its
# gates are L_SLOW long: at so little current the pair's gain does not depend on its length, and
# a long gate holds its current better over the longer window and matches better.
T_UNIT = 187.5e-12
L_SLOW = 500                  # nm
# A slowed pair works where its gain for its current is at its most, and what its standing current
# leaves on the capacitor the gain asks for is then the same whatever the current: a fifth of a
# volt with the unit's loads, too much once what the comparators add is on the output.  So a
# slowed twin's loads are of PIECES_SLOW pieces, twice the voltage from the squarer, and the
# sizing divides the current further, or adds to the pieces, until the output stands at
# STANDING at most.
PIECES_SLOW = 4
STANDING = 0.20               # V
SLOW_TRIES = 6


def slow_for(design):
    """How many times less than a unit's the second pair's current is for
    this design's window, to begin with: 1 down to 2.7 Gb/s (a window half
    as long again as the unit's), then half as many times as the window is
    longer."""
    s = design.spec
    ratio = (s.ticks - s.reset_ticks - s.hold_ticks) * design.tick / T_UNIT
    return 1 if ratio < 1.5 else max(2, int(math.floor(0.5 * ratio + 0.5)))


def bias(size):
    """The two bias currents of a size: ((line, amperes), ...)."""
    return (BIAS[0], (BIAS[1][0], BIAS[1][1] / size.get("slow", 1)))


def _um(w):
    return "%.4gu" % (w * 1e6)


def transistors(size):
    """The twin's transistors as a standard cells' row has them (rows.py):
    [(name, "p" or "n", drain, gate, source, fingers, a finger's width in
    nm, the gate's length in nm, copies)].  A width is what its fingers come
    to.  The wells are all on the supply.  Ground is "vss" here."""
    m = size["units"]
    k = m * size.get("pair", 1)             # the second pair and its tail: so many times a unit's
    out = []

    def add(name, kind, d, g, s_, w, l=130, count=None, copies=1):
        n, each = rows.fingers(w, kind, count)
        out.append((name, kind, d, g, s_, n, each, l, copies))

    # bias: one branch for the squarer, one for the second pair; a mirror's fingers are all alike
    add("mb1", "p", "vbp", "vbp", "vdd", 8e-6, 500, 8)
    add("mb2", "p", "vbq", "vbq", "vdd", 4e-6, 500, 5)
    # squarer: two unequal pairs; small sides to s, large sides to b.  Beside each small device
    # stands one that is off, so that it has a neighbour as every copy of the large one has
    add("mta", "p", "ta", "vbp", "vdd", 8e-6 * m, 500, 8 * m)
    add("mtb", "p", "tb", "vbp", "vdd", 8e-6 * m, 500, 8 * m)
    for pair, big, small in (("a", "inp", "tpl"), ("b", "tpl", "inp")):
        add(pair + "1", "p", "b", big, "t" + pair, 1e-6, copies=m * RATIO)
        add(pair + "2", "p", "s", small, "t" + pair, 1e-6, copies=m)
        add(pair + "0", "p", "t" + pair, "t" + pair, "t" + pair, 1e-6, copies=m)
    # second pair: the voltage between s and b as a current on q
    add("mto", "p", "to", "vbq", "vdd", 3.2e-6 * k, 500, 4 * k)
    l_o = L_SLOW if size.get("slow", 1) > 1 else 130
    add("o1", "p", "q", "b", "to", 4e-6 * k, l_o, count=4 * k)
    add("o2", "p", "vss", "s", "to", 4e-6 * k, l_o, count=4 * k)
    # en steers that current to the capacitor, or to ground; rst empties the capacitor
    add("pi", "p", "enb", "en", "vdd", 2e-6)
    add("ni", "n", "enb", "en", "vss", 1e-6)
    add("sw1", "n", "q", "en", "out", 1e-6 * m)
    add("sw2", "n", "q", "enb", "vss", 1e-6 * m)
    add("rs", "n", "out", "rst", "vss", size["w_rst"])
    return out


def passives(size):
    """The twin's resistors and capacitors as they are drawn: dict(units:
    resistor units on the small devices' load (the large devices' has RATIO
    times as many side by side), pieces: of polysilicon to a unit, unit:
    ohms of one, cb and cint: each (w, l in nm, farads) of its capacitor
    between Metal5 and TopMetal1)."""
    m = size["units"]
    pieces = size.get("pieces", RES_SERIES)
    cb = rows.mim_size(size.get("c_b") or UNIT_CB * m)
    ci = rows.mim_size(size["c_int"])
    return dict(units=m, pieces=pieces, unit=pieces * rows.rppd_value(RES_W, RES_L),
                cb=cb + (rows.mim_value(*cb),), cint=ci + (rows.mim_value(*ci),))


def netlist(sub, size, note="", dialect="vamos", cards=None, pdk_root=None):
    """The twin as a SPICE file.  size: units, c_int, w_rst; and, where the
    twin has been sized on its layout: pair (the second pair and its tail,
    as a multiple of a unit's, if not 1), pieces (of resistor to a unit, if
    not RES_SERIES), c_b (the capacitor on the large devices' load, if not
    UNIT_CB a unit), wiring ({net: farads}: what the layout was found to
    have on each net) and load (farads on its output that are not its own:
    the comparators it was drawn for, without which it would integrate on
    too little).

    dialect "vamos" uses model cards worked out from the PDK's files (`cards`,
    an sg13g2.Cards, which the file then carries); "ngspice" the PDK's own
    device wrappers, for a run against the PDK's library; "pdk" those
    wrappers with the lines that load the PDK's library and model source as
    shipped, for a simulator that reads them itself (vamos does from sv2ghdl
    c62c359 on: the file then names the PDK by its path and carries no model).
    """
    m = size["units"]
    if dialect == "vamos" and cards is None:
        cards = sg13g2.Cards()

    def dev(t):
        name, kind, d, g, s_, n, each, l, copies = t
        card = "sg13_lv_%smos" % kind
        nodes = ["0" if x == "vss" else x for x in (d, g, s_, "vdd" if kind == "p" else "vss")]
        w, l = n * each * 1e-9, l * 1e-9
        if dialect in ("ngspice", "pdk"):
            return "x%s %s %s %s %s %s w=%.6g l=%.6g ng=%d m=%d" % ((name,) + tuple(nodes) + (card, w, l, n, copies))
        return cards.mos(name, nodes[0], nodes[1], nodes[2], nodes[3], card, w, l, n, copies)

    t = {x[0]: x for x in transistors(size)}
    r = passives(size)
    head = [
        "* %s -- transistor twin of the difference integrator, IHP SG13G2" % sub,
        "* Generated by pgrin.  Do not edit by hand.",
    ] + license_lines("*", "Apache-2.0" if dialect == "vamos" else None) + [
        note.rstrip("\n") if note else "*",
        "*",
        "* Not yet circuits: the supply and the two bias currents are ideal sources",
        "* inside the twin, and the resistors and capacitors are ideal elements, of the",
        "* values they are drawn to.",
    ]
    lines = [
        ".subckt %s inp tpl en rst out" % sub,
        "vdd vdd 0 %.4g" % sg13g2.VDD,
        "* bias: one branch for the squarer, one for the second pair",
        "iref1 vbp 0 dc %.6g" % bias(size)[0][1],
        dev(t["mb1"]),
        "iref2 vbq 0 dc %.6g" % bias(size)[1][1],
        dev(t["mb2"]),
        "* squarer: two unequal pairs; small sides to s, large sides to b.  a0 and b0 do",
        "* nothing: each stands beside a small device as a large one's copies stand by each other",
        dev(t["mta"]), dev(t["mtb"]),
        dev(t["a1"]), dev(t["a2"]), dev(t["a0"]),
        dev(t["b1"]), dev(t["b2"]), dev(t["b0"]),
        "rs s 0 %.6g" % (r["unit"] / m),
        "rb b 0 %.6g" % (r["unit"] / m / RATIO),
        "cb b 0 %.6g" % r["cb"][2],
        "* second pair: the voltage between s and b as a current on q",
        dev(t["mto"]), dev(t["o1"]), dev(t["o2"]),
        "* en steers that current to the capacitor, or to ground",
        dev(t["pi"]), dev(t["ni"]), dev(t["sw1"]), dev(t["sw2"]),
        "* reset to ground, and the integration capacitor.  When the reset switch",
        "* opens its channel charge pulls the output about 0.1 V below ground; the",
        "* pedestal then brings it back up.  (A half-size dummy switch on the",
        "* complement of rst was tried: it comes an inverter delay late and its own",
        "* capacitance costs more than it saves.)",
        dev(t["rs"]),
        "cint out 0 %.6g" % r["cint"][2],
    ]
    wires = size.get("wiring")
    if wires:
        lines.append("* each net's wiring, as the layout was found to have it")
        lines += ["cw_%s %s 0 %.6g" % (k, k, wires[k]) for k in sorted(wires)]
    if size.get("load"):
        lines += ["* what it was drawn to drive, which is not in its layout: the comparators' inputs",
                  "* and the wires to them",
                  "cload out 0 %.6g" % size["load"]]
    lines += [".ends", ""]
    if dialect == "vamos":
        # The device models this twin uses: the PDK's, typical corner, one
        # card for each geometry (the parameters and the model source are
        # the PDK's own).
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


def devices(sub, size):
    """The twin's devices as the PDK's cell generators take them:
    [dict(name, kind, cell, params, count)], from the same lists the netlist
    is written from.  The resistors are pieces of polysilicon (the large
    devices' load is %d units side by side, as the large devices are %d
    copies of the small one) and the capacitors are metal-insulator-metal.
    The supply and the two bias currents, ideal sources in the twin, are not
    in it.""" % (RATIO, RATIO)
    out = []
    for name, kind, d, g, s_, n, each, l, copies in transistors(size):
        out.append(dict(name=name, kind="transistors", cell=kind + "mos", count=copies,
                        params=dict(w="%.6gu" % (1e-3 * n * each), l="%.6gu" % (1e-3 * l), ng="%d" % n)))
    r = passives(size)
    for name, units in (("rs", r["units"]), ("rb", r["units"] * RATIO)):
        out.append(dict(name=name, kind="resistors", cell="rppd", count=units * r["pieces"],
                        params=dict(w="%.6gu" % (1e6 * RES_W), l="%.6gu" % (1e6 * RES_L))))
    for name in ("cb", "cint"):
        out.append(dict(name=name, kind="capacitors", cell="cmim", count=1,
                        params=dict(C="%.6gf" % (1e15 * r[name][2]))))
    return out


def cover(sub, size, pdk_root=None):
    """What the twin's devices cover, drawn one by one by the PDK's cell
    generators (cells.py): dict(total, kinds), in m^2.  Not a layout."""
    got = cells.cover(devices(sub, size), pdk_root)
    return dict(total=got["total"], kinds=got["kinds"],
                cells=[dict(name=c["name"], cell=c["cell"], count=c["count"], width=c["width"], height=c["height"])
                       for c in got["cells"]])


# ---- the layout ------------------------------------------------------------

RES_Y = 680                   # nm: where a resistor's lower end begins in its row, as the line driver's
PLATE_Y = 740                 # and a capacitor's insulator, 2.3 um high: its lower plate fills the row's height
PLATE_X = 850                 # the insulator from its cell's edge: the TopMetal1 over it half its rule from there
EDGE_TOP = rows.TOP_MIN // 2


def _ground(cell, x0, x1):
    """The lower plate of a capacitor of `cell` to the lower rail: first
    metal from the rail up between x0 and x1, and every metal over it with
    their vias."""
    cell.box("Metal1", x0, 0, x1, 400)
    rows.stack(cell, x0, 400, x1, 980, "Metal1", "Metal5")


def layout_bank(name, size):
    """The two loads and the capacitor on the larger one's node, as one
    cell of a standard cells' row.

    The resistors: pieces of polysilicon standing side by side, so many to
    a unit, joined in turn at the top and at the bottom: a unit's first
    piece comes down to the lower rail, and its last ends on the node, at
    the bottom or at the top as the unit has an even or an odd number of
    pieces.  The small devices' unit stands first, then the large devices'
    units, whose ends one bar of Metal2 joins; a piece that is no part of
    the circuit stands at each end, so that every piece has a neighbour on
    both sides.  The capacitor lies over them: its lower plate, Metal5, on
    the lower rail through the first of those pieces; its upper plate comes
    down beyond the lower one's end to a pin on Metal4, which the router
    joins to the bar.

    Returns (cell, [each piece's two ends as dict(a, b), in nm],
    dict(top, bottom): a place on each plate of the capacitor)."""
    r = passives(size)
    units, per = r["units"] * (1 + RATIO), r["pieces"]
    pw, pl = int(round(RES_W * 1e9)), int(round(RES_L * 1e9))
    pitch = pw + rows.RES_SPACE
    count = 2 + units * per
    x0 = 580                    # the resistors' implant 380 nm from the cell's edge: a standard cell's comes 70 past its own (pSD.b)
    cw, cl = r["cb"][0], r["cb"][1]
    if cw != 2300:
        raise ValueError("the loads' cell is drawn under a capacitor 2.3 um high")
    cell = rows.Cell(name, 480)
    ends = []
    xs = [x0 + i * pitch for i in range(count)]
    width = max(xs[-1] + pw + rows.RES_AROUND + 160,
                PLATE_X + cl + rows.MIM_PLATE + rows.SPACE + rows.MIM_VIA + rows.TOP_VIA_M5 + rows.TOP_PAST + EDGE_TOP)
    cell.width = -(-width // rows.SITE) * rows.SITE
    cell.rails(well=False, well_from=3390)
    rows.resistor_surround(cell, xs[0], xs[-1] + pw, RES_Y, pl)
    top = RES_Y + rows.RES_END + pl + 130
    up = per % 2 == 1               # a unit's last piece ends on the node at its top
    via, band = (rows.VIA_P, rows.PIN_P) if up else (rows.VIA_N, rows.PIN_N)
    nodes = []                      # where each unit's node is: the middle of its last piece
    for i, x in enumerate(xs):
        lo, hi = rows.poly_resistor(cell, x, RES_Y, pw, pl)
        inner = 1 <= i < count - 1
        k = (i - 1) % per if inner else 0           # which piece of its unit
        if k == 0:
            cell.box("Metal1", lo[0], 0, lo[2], lo[1])            # down to the rail
        if not inner:
            continue
        ends.append(dict(a=((lo[0] + lo[2]) // 2, lo[1] + 150), b=((hi[0] + hi[2]) // 2, hi[1] + 150)))
        if k % 2 == 1:
            cell.box("Metal1", xs[i - 1] + 20, top, x + pw - 20, top + 300)             # joined at the top
        elif k:
            cell.box("Metal1", xs[i - 1] + 20, RES_Y, x + pw - 20, RES_Y + 300)         # or at the bottom
        if k == per - 1:
            cell.box("Via1", x + pw // 2 - rows.VIA, via - rows.VIA, x + pw // 2 + rows.VIA, via + rows.VIA)
            nodes.append(x + pw // 2)
    # the small devices' units come first, with a pin each as a column of a strip has one; the
    # large devices' units are the rest, under one bar
    for x in nodes[:r["units"]]:
        cell.pin("s_%d" % (1 + nodes.index(x)), "s", "Metal2", x - rows.PIN, band[0], x + rows.PIN, band[1])
    cell.pin("b", "b", "Metal2", nodes[r["units"]] - rows.REACH, via - rows.WIRE, nodes[-1] + rows.REACH, via + rows.WIRE)
    m = rows.mim(cell, PLATE_X, PLATE_Y, cw, cl)
    cell.pin("b_top", "b", "Metal4", *m["pad"])
    _ground(cell, xs[0] + 20, xs[0] + pw - 20)
    if m["plate"][0] > xs[0] + 20 or m["pad"][2] > cell.width - rows.SPACE // 2:
        raise ValueError("the capacitor does not lie over the loads as their cell is drawn")
    plates = dict(top=m["top"], bottom=(xs[0] + pw // 2, 690), w=cw, l=cl)
    return cell, ends, plates


def lvs_passives(size):
    """The resistors and capacitors as the PDK's LVS is to find them
    (pdk_lvs.reference()): every piece of polysilicon, a unit's pieces one
    after another from the lower rail to its node, the piece at each end of
    the bank with one end on the rail and the other on nothing, and the two
    capacitors."""
    r = passives(size)
    piece = lambda a, b: dict(kind="rppd", a=a, b=b, w=RES_W, l=RES_L)
    out = [piece("0", "end_1"), piece("0", "end_2")]
    for u in range(r["units"] * (1 + RATIO)):
        node = "s" if u < r["units"] else "b"
        chain = ["0"] + ["%s_%d_%d" % (node, u + 1, k) for k in range(1, r["pieces"])] + [node]
        out += [piece(chain[k], chain[k + 1]) for k in range(r["pieces"])]
    for node, key in (("b", "cb"), ("out", "cint")):
        out.append(dict(kind="cap_cmim", top=node, bottom="0", w=1e-9 * r[key][0], l=1e-9 * r[key][1]))
    return out


def layout_cap(name, size):
    """The integration capacitor as a cell of a standard cells' row: its
    lower plate on the lower rail, its upper plate a pin on Metal4.
    Returns (cell, dict(top, bottom, w, l))."""
    w, l, _ = passives(size)["cint"]
    cell = rows.Cell(name, 480)
    y = (rows.H - w) // 2
    y -= y % rows.GRID
    # a capacitor narrower than the TopMetal1 over it may be: that is then wider than the insulator
    x = max(PLATE_X, EDGE_TOP + (rows.TOP_MIN - l) // 2 + rows.TOP_PAST)
    x = -(-x // rows.GRID) * rows.GRID
    width = x + l + rows.MIM_PLATE + rows.SPACE + rows.MIM_VIA + rows.TOP_VIA_M5 + rows.TOP_PAST + EDGE_TOP
    cell.width = -(-width // rows.SITE) * rows.SITE
    cell.rails(well=False, well_from=3390)
    m = rows.mim(cell, x, y, w, l)
    if m["topmetal"][0] < EDGE_TOP or m["topmetal"][2] > cell.width - EDGE_TOP:
        raise ValueError("the integration capacitor's TopMetal1 is too near its cell's edge")
    cell.pin("out", "out", "Metal4", *m["pad"])
    gx = m["plate"][0] + 150
    gx -= gx % rows.GRID
    _ground(cell, gx, gx + 460)
    return cell, dict(top=m["top"], bottom=(gx + 230, 690), w=w, l=l)


def layout_cells(sub, size):
    """The twin's cells for the standard cells' rows: dict(bias: the two
    bias branches with the tails they mirror into; core: the squarer's two
    pairs with the second pair between them, the inverter of en, the
    switches and the reset; bank: the loads and their capacitor; cap: the
    integration capacitor), and what an extraction is told of the last two."""
    t = {x[0]: x for x in transistors(size)}
    g = rows.group
    n = lambda k: t[k][5]
    if len(set(t[k][6] for k in ("mb1", "mta", "mtb"))) != 1 or len(set(t[k][6] for k in ("mb2", "mto"))) != 1:
        raise ValueError("a mirror's fingers are drawn alike")
    if n("mta") % 2 or n("mb1") % 2 or n("mb2") % 2 != 1 or n("o1") % 2:
        raise ValueError("the bias cell is drawn for mirrors that share their supply's columns")
    lb = t["mb1"][7]
    bias = rows.strip(sub + "_bias", [
        # the squarer's branch between the two tails it sets; then the second pair's branch and its tail
        g(p=[(n("mta"), "vdd", "ta", "vbp"), (n("mb1"), "vdd", "vbp", "vbp"), (n("mtb"), "vdd", "tb", "vbp")],
          wp=t["mb1"][6], lp=lb),
        g(p=[(n("mb2"), "vbq", "vdd", "vbq"), (n("mto"), "vdd", "to", "vbq")], wp=t["mb2"][6], lp=t["mb2"][7]),
    ])
    wu = t["a1"][6]
    # a pair: its large device's copies two to a piece of diffusion, their sources in the middle;
    # its small device with the one that does nothing, its drain at the end nearest the second
    # pair.  The other pair the other way round, so that the two small devices are in the middle.
    pair = lambda k, big, small: [g(p=[(2, "b", "t" + k, big)], wp=wu) for _ in range(t[k + "1"][8] // 2)] + [
        g(p=[(1, "t" + k, "t" + k, "t" + k), (1, "t" + k, "s", small)], wp=wu) for _ in range(t[k + "2"][8])]
    if t["a1"][8] % 2:
        raise ValueError("the large devices' copies are drawn two to a piece of diffusion")
    inv = rows.inverter("en", "enb", t["pi"][5] * t["pi"][6] * 1e-9, t["ni"][5] * t["ni"][6] * 1e-9)
    inv["n"][0] = "vss:og"                  # where the second pair's other output reaches ground
    half = n("o1") // 2
    if half % 2 or n("o2") % 2:
        raise ValueError("the second pair is drawn with one device in the middle of the other's two halves")
    core = rows.strip(sub + "_core", pair("a", "inp", "tpl") + [
        # the second pair between the two small devices, whose node it reads: what is on that node
        # counts eight times.  The device on it in the middle of the other one's halves
        g(p=[(half, "to", "q", "b"), (n("o2"), "to", "og", "s"), (half, "to", "q", "b")], wp=t["o1"][6]),
    ] + [rows.mirror(x) for x in reversed(pair("b", "tpl", "inp"))] + [
        inv,
        g(n=[(n("sw1"), "q", "out", "en"), (n("sw2"), "q", "vss", "enb")], wn=t["sw1"][6]),
        g(n=[(n("rs"), "vss", "out", "rst")], wn=t["rs"][6]),
    ])
    bank, ends, plates = layout_bank(sub + "_bank", size)
    cap, plate = layout_cap(sub + "_cap", size)
    return dict(bias=bias, core=core, bank=bank, cap=cap), dict(ends=ends, cb=plates, cint=plate)


WIRED = ("inp", "tpl", "en", "enb", "rst", "out", "s", "b", "ta", "tb", "to", "q", "vbp", "vbq")


def layout(twins_dir, sub, size, pdk_root=None, log=print):
    """Lay the twin out (row_layout.py) and write the circuit extracted from
    it as <sub>_layout.sp: a subckt with the twin's ports and its ideal
    sources, its resistors and capacitors the PDK's devices.  Three rows:
    the bias branches and the tails; over them the squarer, the second pair
    and the switches; over those the loads under their capacitor, the small
    devices' unit above the small devices (what is on their node counts
    eight times), and the integration capacitor above the switches.
    Returns the layout's record."""
    cells_, told = layout_cells(sub, size)
    nets = {}
    core_, bank_ = cells_["core"], cells_["bank"]
    s_at = [c["x"] for c in core_.cols if c["net"] == "s"]
    pin = bank_.pins["s_1"][0]
    room = (core_.width - bank_.width - cells_["cap"].width) // rows.SITE
    shift = max(0, min(room, int(round((sum(s_at) / float(len(s_at)) - (pin[1] + pin[3]) / 2.0) / rows.SITE))))
    # the rows' rails are joined by one pair of straps on Metal4, over sites left empty for them
    plan = [[STRAP_SITES, ("bias", cells_["bias"].name)], [STRAP_SITES, ("core", core_.name)],
            [STRAP_SITES + shift, ("bank", bank_.name), ("cap", cells_["cap"].name)]]
    for inst, cell in cells_.items():
        for pin, net in cell.net.items():
            nets.setdefault(net, []).append((inst, pin))
    where, core = row_layout.place(plan, dict(row_layout.standard_widths(pdk_root),
                                              **{c.name: c.width for c in cells_.values()}))
    def at(inst, p):
        # a place in a cell as one on the die: a row that is flipped has its cells upside down
        _, x, y, orient = where[inst]
        return (x + p[0], y + (rows.H - p[1] if orient == "FS" else p[1]))

    resistors = [dict(a=at("bank", e["a"]), b=at("bank", e["b"]), w=1e6 * RES_W, l=1e6 * RES_L) for e in told["ends"]]
    r = passives(size)
    capacitors = [dict(top=at(inst, c["top"]), bottom=at(inst, c["bottom"]), w=1e-3 * c["w"], l=1e-3 * c["l"])
                  for inst, c in (("bank", told["cb"]), ("cap", told["cint"]))]
    ports = {"inp": ("left", rows.H + 1260), "tpl": ("left", rows.H + 2520), "en": ("right", rows.H + 1260),
             "rst": ("right", rows.H + 2520), "out": ("right", 2 * rows.H + rows.H // 2),
             "vbp": ("left", rows.H // 2), "vbq": ("right", rows.H // 2)}
    record = row_layout.build(
        twins_dir, sub, list(cells_.values()), plan, nets, ports,
        netlist(sub, dict(size, wiring=None), dialect="ngspice"), pdk_root, log, title="The difference integrator",
        resistors=resistors, capacitors=capacitors, supplies={"og": "vss"}, lvs_passives=lvs_passives(size),
        straps=(2e-3 * core[0], 0.4),
        head=["vdd vdd 0 %.4g" % sg13g2.VDD, "vgnd vss 0 0"] + ["i%s %s 0 dc %.6g" % (n, n, i) for n, i in bias(size)],
        circuit_ports=["inp", "tpl", "en", "rst", "out"], picture=(2400, 1100))
    x = record["extracted"]
    # The loads and the capacitors are not transistors, and the comparison with the twin's netlist
    # does not see them: each unit has to be its pieces one after another from ground to its node.
    on = x.get("poly_resistors_on", [])
    loads = []
    for u in range(len(on) // r["pieces"]):
        chain = on[u * r["pieces"]:(u + 1) * r["pieces"]]
        ends_ = [n for pair in chain for n in pair]
        inner = [n for n in ends_ if n not in ("vss", "s", "b")]
        # the nets between its pieces are each on two of them, and on nothing else
        if sorted(inner) == sorted(list(set(inner)) * 2) and len(set(inner)) == r["pieces"] - 1:
            loads.append(tuple(sorted(n for n in ends_ if n in ("vss", "s", "b"))))
    want = [("s", "vss")] * r["units"] + [("b", "vss")] * (r["units"] * RATIO)
    x["passives_match"] = bool(len(on) == len(want) * r["pieces"] and loads == want
                               and x.get("plate_capacitors_on") == [["b", "vss"], ["out", "vss"]])
    record["passives"] = dict(pieces=r["pieces"], unit=r["unit"], cb=r["cb"][2], cint=r["cint"][2])
    return record


def _pwl(levels, ui, edge, at=0.0):
    """A source that holds levels[k] over symbol k, changing `at` after its start."""
    pts = ["0 %.6g" % levels[0]]
    for k in range(1, len(levels)):
        pts.append("%.9g %.6g %.9g %.6g" % (k * ui + at, levels[k - 1], k * ui + at + edge, levels[k]))
    return "pwl(" + " ".join(pts) + ")"


def simulate(design, twins_dir, sub, pairs, behavioral=None, edge_at=0.0):
    """Run the twin (and the behavioral block) through reset, integrate and
    hold cycles with the line and the expected waveform held at `pairs[k]`
    over cycle k; they change `edge_at` (a fraction of the symbol) into the
    cycle.  Returns (waves, window start times, tick).
    """
    s = design.spec
    tick_fs = int(round(design.tick * 1e15))
    tick = tick_fs * 1e-15
    ui = tick * s.ticks
    off = tick_fs * 2
    lev = [pairs[0]] + list(pairs)                 # symbol 0 is before the first cycle
    cells = ["* difference integrator on its own",
             '.include "%s"' % os.path.join(os.path.abspath(twins_dir), sub + ".sp")]
    if behavioral:
        cells.append('.hdl "%s"' % os.path.abspath(behavioral))
    cells += [".subckt bench en rst mon",
              "vinp inp 0 " + _pwl([p[0] for p in lev], ui, 0.1 * ui, off * 1e-15 + edge_at * ui),
              "vtpl tpl 0 " + _pwl([p[1] for p in lev], ui, 0.1 * ui, off * 1e-15 + edge_at * ui),
              "xt inp tpl en rst ot %s" % sub]
    if behavioral:
        cells.append("xb inp tpl en rst ob %s_dint" % s.name)
    cells += ["emon mon 0 ot 0 1", ".ends", ".temp %g" % sg13g2.TEMP,
              ".tran %.6g 1" % (tick / 8.0), ".end", ""]
    tb = """`timescale 1fs/1fs
// Reset, integrate and hold, as the timing generator of the IP gives them.
module tb;
  reg en_r = 1'b0, rst_r = 1'b1;
  wire en, rst, mon;
  integer n;
  assign en = en_r;
  assign rst = rst_r;
  bench u1 (.en(en), .rst(rst), .mon(mon));
  initial begin
    #(%(off)d + %(t)d * %(ns)d);
    for (n = 0; n < %(cycles)d; n = n + 1) begin
      rst_r = 1'b1;
      #(%(r)d * %(t)d) rst_r = 1'b0; en_r = 1'b1;
      #(%(i)d * %(t)d) en_r = 1'b0;
      #(%(h)d * %(t)d);
    end
    $finish;
  end
endmodule
""" % dict(off=off, t=tick_fs, ns=s.ticks, cycles=len(pairs), r=s.reset_ticks,
           i=s.ticks - s.reset_ticks - s.hold_ticks, h=s.hold_ticks)
    ctl = ("choose xa cells.sp -o blk;\nd2a hiv=%.6g lov=0 rf_time=%.6g node=*;\n"
           "map_by_node r=%g node=*;\n" % (s.vdd, design.t_ctl, CTL_R))
    waves = bench.run({"cells.sp": "\n".join(cells), "tb.v": tb, "vcsAD.init": ctl}, "tb", "blk")
    starts = off * 1e-15 + ui + np.arange(len(pairs)) * ui
    return waves, starts, tick


# What a layout's resistors and capacitors need of the PDK's library, beside the transistors'.
LIBS = ".lib cornerRES.lib res_typ\n.lib cornerCAP.lib cap_typ\n"


def circuit(sub, size, layout=None, load=0.0):
    """The subckt `sub` a run on ngspice is made on: the twin, or with
    `layout` (the text of <sub>_layout.sp) the circuit extracted from its
    layout.  load: farads on its output that are not its own (the
    comparators it is drawn for), which it is then run with."""
    if layout is None:
        return netlist(sub, size, dialect="ngspice")
    text, n = re.subn(r"^\.subckt \S+ inp tpl en rst out$", ".subckt %s inp tpl en rst out" % sub, layout, flags=re.M)
    if n != 1:
        raise ValueError("the layout's circuit is not the difference integrator's")
    if load:
        text = text.replace("\n.ends", "\ncload out vss %.6g\n.ends" % load)
    return LIBS + text


def simulate_ngspice(design, twins_dir, sub, size, pairs, edge_at=0.0, pdk_root=None, layout=None, load=0.0):
    """The same run as simulate(), on ngspice with the PDK's own library and
    device wrappers; with `layout`, of the circuit extracted from the layout.
    Returns (trace of the output, window start times, tick); the trace has
    the current out of the supply as `supply`.
    """
    s = design.spec
    tick_fs = int(round(design.tick * 1e15))
    tick = tick_fs * 1e-15
    ui = tick * s.ticks
    off = tick_fs * 2e-15
    lev = [pairs[0]] + list(pairs)
    starts = off + ui + np.arange(len(pairs)) * ui
    t_end = starts[-1] + ui

    def ctl(events, v0):
        """A control signal: it starts at v0 and moves to each (time, level)
        linearly over the control edge time, as the co-simulation drives it."""
        pts, v = ["0 %.6g" % v0], v0
        for t, level in events:
            pts.append("%.9g %.6g %.9g %.6g" % (t, v, t + design.t_ctl, level))
            v = level
        return "pwl(" + " ".join(pts) + ")"

    rst_ev, en_ev = [], []
    for w0 in starts:
        rst_ev += [(w0, s.vdd), (w0 + s.reset_ticks * tick, 0.0)]
        en_ev += [(w0 + s.reset_ticks * tick, s.vdd), (w0 + (s.ticks - s.hold_ticks) * tick, 0.0)]
    # rst is high from the start: its first rise is not an edge
    deck = [circuit(sub, size, layout, load),
            "vinp inp 0 " + _pwl([p[0] for p in lev], ui, 0.1 * ui, off + edge_at * ui),
            "vtpl tpl 0 " + _pwl([p[1] for p in lev], ui, 0.1 * ui, off + edge_at * ui),
            "vrst rst0 0 " + ctl(rst_ev[1:], s.vdd),
            "rrst rst0 rst %g" % CTL_R,
            "ven en0 0 " + ctl(en_ev, 0.0),
            "ren en0 en %g" % CTL_R,
            "xt inp tpl en rst ot %s" % sub]
    t, (out, i) = ngspice.waves("\n".join(deck), ["v(ot)", "i(v.xt.vdd)"], tick / 8.0, t_end,
                                os.path.join(twins_dir, "ngspice-osdi"), pdk_root)
    trace = ngspice.Trace(t, out)
    trace.supply = -i
    return trace, starts, tick


def _readings(design, waves, starts, tick, node):
    """Per cycle: (end of reset, at the decision, end of hold) of an output."""
    s = design.spec
    out = waves.col(node)
    eps = 0.05 * tick
    a = np.interp(starts + s.reset_ticks * tick - eps, waves.t, out)
    b = np.interp(starts + (s.ticks - s.hold_ticks + 1) * tick, waves.t, out)
    c = np.interp(starts + s.ticks * tick - eps, waves.t, out)
    return a, b, c


def _gain(design, twins_dir, sub):
    """Small-signal gain of the twin, V per V^2 s, at mid swing."""
    s = design.spec
    cm = s.swing / 2.0
    vds = [0.0, 0.0, 0.05, 0.1, 0.15, -0.15, -0.1, -0.05, 0.0]
    vds = [v * s.swing / 0.4 for v in vds]
    waves, starts, tick = simulate(design, twins_dir, sub, [(cm + v / 2, cm - v / 2) for v in vds])
    _, dec, _ = _readings(design, waves, starts, tick, ":ot")
    t_int = (s.ticks - s.reset_ticks - s.hold_ticks) * tick
    x = np.array(vds[1:]) ** 2 * t_int
    slope, base = np.polyfit(x, dec[1:], 1)
    return float(slope), float(base)


def size_twin(design, twins_dir, sub, log=print, pdk_root=None, given=None):
    """Choose the capacitor and the reset switch so that the twin has the
    gain of the behavioral block, by simulating it.  given: what of a size
    is already settled (pieces, c_b, wiring, load: netlist() says what each
    is); with a load, the capacitor is the smaller by it.
    Returns (size, the gain from the inputs to the capacitor in A/V^2, the
    twin's own capacitance on its output: its wiring's is in that).
    """
    s = design.spec
    k_target = design.blocks["dint"]["k_int"]
    t_reset = s.reset_ticks * design.tick
    given = dict(given or {})
    load = given.pop("load", 0.0) or 0.0

    def write(size):
        with open(os.path.join(twins_dir, sub + ".sp"), "w") as f:
            f.write(netlist(sub, size, cards=sg13g2.Cards(pdk_root)))

    units = 1
    slow, settled = given.pop("slow", None), True
    if not slow:
        slow, settled = slow_for(design), False
    if slow > 1:
        given.setdefault("pieces", PIECES_SLOW)
    before = None
    for attempt in range(SLOW_TRIES):
        if slow > 1:
            given["slow"] = slow
        # what the gain asks for, about: a pair on a twentieth of the current has an eleventh of the gain
        c_total = UNIT_GM2 * units / (1.0 if slow == 1 else 0.55 * slow) / k_target
        # The reset switch is not made wider for loads of more pieces, which have more to empty: its
        # channel's charge pulls the output under ground by its width over that capacitance, and what
        # a narrower one leaves at the end of the reset is still a tenth of a millivolt.
        # ... and it is made wider with the second pair: that has as much more current to integrate,
        # which lifts the output as the switch's charge lowers it.
        w_rst = min(MAX_RESET_W, max(2e-6, RESET_R_W * c_total * given.get("pair", 1) * 5.0 / t_reset))
        c_total *= given.get("pair", 1) * given.get("pieces", RES_SERIES) / float(RES_SERIES)
        # Two runs with different capacitors give the gain from the inputs to
        # the capacitor and the capacitance of the circuit itself.
        ks, cs, bases = [], [], []
        # (a slowed pair's standing current fills a capacitor much smaller than the gain asks for
        # before the window ends: its two are larger)
        for c in ((0.3 * c_total, 0.9 * c_total) if slow == 1 else (c_total, 2.0 * c_total)):
            size = dict(given, units=units, c_int=c, w_rst=w_rst)
            write(size)
            cs.append(passives(size)["cint"][2])            # as it is drawn
            k, base = _gain(design, twins_dir, sub)
            ks.append(k)
            bases.append(base)
        if not (ks[0] > ks[1] > 0):
            raise ValueError("the twin does not integrate (gains %s)" % ks)
        c_par = (ks[1] * cs[1] - ks[0] * cs[0]) / (ks[0] - ks[1])
        gm2 = ks[0] * (cs[0] + c_par)
        c_int = gm2 / k_target - c_par - load
        log("  %s/V^2 from inputs to capacitor, own capacitance %s%s, capacitor needed %s"
            % (eng(gm2, "A"), eng(c_par, "F"), ", %s of comparators on its output" % eng(load, "F") if load else "",
               eng(c_int, "F")))
        if c_int < C_MIN:
            log("  the circuit's own capacitance is already more than the gain allows: the twin "
                "will have %.2f of the behavioral gain" % (gm2 / (C_MIN + c_par + load) / k_target))
            c_int = C_MIN
        # A slowed pair: where its standing current leaves the output with no difference between
        # the inputs, on the capacitance it will have.  More than STANDING, and it takes less
        # current still: the gain falls by less than the current does, until the pair is where
        # its gain is all its current gives.  Less current no longer helps then (it is put
        # back), and the loads get a piece more.
        standing = bases[1] * (cs[1] + c_par) / (c_int + c_par + load)
        if slow == 1 or settled or standing <= STANDING or attempt == SLOW_TRIES - 1:
            break
        if before and standing > 0.9 * before[0]:
            slow, before = before[1], None
            given["pieces"] = given["pieces"] + 1
            log("  with no difference its output would still stand at %s: that current again, and loads of %d pieces"
                % (eng(standing, "V"), given["pieces"]))
        else:
            before = (standing, slow)
            slow = int(math.ceil(slow * standing / (0.85 * STANDING)))
            log("  with no difference its output would stand at %s: the second pair's current divided by %d, not %d"
                % (eng(standing, "V"), slow, before[1]))
    size = dict(given, units=units, c_int=float(c_int), w_rst=float(w_rst))
    if load:
        size["load"] = float(load)
    write(size)
    return size, float(gm2), float(c_par)


LAYOUT_TRIES = 5
LAYOUT_NEAR = 0.3e-15         # F: how near a layout's two capacitors have to be to those its own wiring asks for
LAYOUT_GAIN = 0.9             # of the behavioral gain: with less, for want of room for a capacitor, the loads get a piece more
STRAP_SITES = 6               # empty sites at the left of every row, under the supplies' straps
PAIR_MOST = 4                 # the largest second pair tried, as a multiple of a unit's


def size_on_layout(design, twins_dir, sub, size, load=0.0, pdk_root=None, log=print):
    """Size the twin again on its own layout.

    A layout's wiring is capacitance on every node.  On the integrator's
    output it is part of what is integrated on, and the capacitor is the
    smaller by it, and by `load`: what the comparators it is drawn for put
    there.  On the squarer's two loads it has to be in the loads' own ratio,
    or a step of the input level is seen: the capacitor on the larger load
    makes up the difference.  The layout is made, the twin is given its
    wiring and sized again, and the layout is made again with those two
    capacitors, until they are the ones it asks for.  Where even the least
    capacitor is too much by more than a tenth of the gain, the second pair
    and its tail are made as much larger again: more current for the same
    voltage from the squarer, and as much more to integrate on.

    Returns (size, gain in A/V^2, own capacitance, the layout's record, its
    circuit's text).  The size has wiring ({net: F}), c_b, load, pair and
    pieces, as netlist() takes them: the twin stays the layout's schematic.
    """
    m = size["units"]
    size = dict(size, wiring=None, load=load or None)
    if load:
        size["c_int"] = max(C_MIN, size["c_int"] - load)
    got = None
    for k in range(LAYOUT_TRIES):
        record = layout(twins_dir, sub, size, pdk_root, log)
        x = record["extracted"]
        if not x["matches"]:
            raise ValueError("the layout's transistors are not the twin's: %s" % x.get("differs"))
        if not x["passives_match"]:
            raise ValueError("the layout's resistors and capacitors are not the twin's")
        wires = {n: float(x["wiring_of"][n]) for n in WIRED if x["wiring_of"].get(n)}
        c_b = max(C_MIN, UNIT_CB * m + RATIO * wires.get("s", 0.0) - wires.get("b", 0.0))
        again, gm2, c_par = size_twin(design, twins_dir, sub, log, pdk_root,
                                      dict(pieces=size.get("pieces", RES_SERIES), pair=size.get("pair", 1), c_b=c_b,
                                           wiring=wires, load=load, slow=size.get("slow")))
        drawn, wanted = passives(size), passives(again)
        off = max(abs(wanted[c][2] - drawn[c][2]) for c in ("cb", "cint"))
        with open(os.path.join(twins_dir, record["file"])) as f:
            deck = f.read()
        # the gain it has with the least capacitor, where even that is more than its gain asks for
        short = gm2 / (C_MIN + c_par + load) / design.blocks["dint"]["k_int"] < LAYOUT_GAIN
        log("  on this layout: %s on the small devices' load and %s on the large ones'; it asks for capacitors of %s "
            "and %s (drawn: %s and %s)" % (eng(wires.get("s", 0.0), "F"), eng(wires.get("b", 0.0), "F"),
                                           eng(wanted["cb"][2], "F"), eng(wanted["cint"][2], "F"),
                                           eng(drawn["cb"][2], "F"), eng(drawn["cint"][2], "F")))
        if short and again["pair"] < PAIR_MOST:
            log("  with the least capacitor it has too little gain: the second pair and its tail made as much larger again")
            size = dict(again, pair=again["pair"] + 1, wiring=None)
            continue
        # the twin with this layout's wiring, and the capacitors this layout has
        got = (off, dict(again, c_int=size["c_int"], c_b=size.get("c_b")), gm2, c_par, record, deck)
        if off <= LAYOUT_NEAR:
            break
        size = dict(again, wiring=None)
    if got is None:
        raise ValueError("no layout whose capacitors could be drawn")
    off, size, gm2, c_par, record, deck = got
    record["near"] = off
    # written again as it is: the last sizing left the capacitors it asked for in the file
    with open(os.path.join(twins_dir, sub + ".sp"), "w") as f:
        f.write(netlist(sub, size, cards=sg13g2.Cards(pdk_root)))
    return size, gm2, c_par, record, deck


def noise(design, twins_dir, sub, size, c_par, pdk_root=None, layout=None):
    """What the twin's own circuits add to a reading, from a noise analysis
    on ngspice with the PDK's library; with `layout`, the circuit extracted
    from its layout.

    The twin integrates, with its inputs equal and its output held: the
    noise current it would put on the capacitor is taken over frequency.
    Gathered for one integration time, each frequency counts by the window's
    response.  The flat part is thermal and new every symbol; what rises
    below it (flicker) is from one symbol to the next an offset, and is
    given apart.  The reset leaves kT/C on the capacitor, the twin's own
    capacitance and what it drives included.
    """
    s = design.spec
    t_int = (s.ticks - s.reset_ticks - s.hold_ticks) * design.tick
    c = passives(size)["cint"][2] + c_par + (size.get("load") or 0.0)
    kt = K_B * (sg13g2.TEMP + 273.15)
    cm = 0.5 * s.swing
    deck = [circuit(sub, size, layout),
            "vinp inp 0 dc %.6g ac 1" % cm, "vtpl tpl 0 dc %.6g" % cm,
            "ven en 0 dc %.6g" % s.vdd, "vrst rst 0 dc 0",
            "xt inp tpl en rst out %s" % sub,
            "vhold hold 0 dc 0", "vsense out hold dc 0"]
    f, dens = ngspice.noise_current("\n".join(deck), "vsense", "vinp",
                                    os.path.join(twins_dir, "ngspice-osdi"), pdk_root)
    s_i = dens ** 2
    flat = (f > 0.02 / t_int) & (f < 0.5 / t_int)
    white = float(np.median(s_i[flat]))
    window = (t_int * np.sinc(f * t_int)) ** 2
    below = f < 0.02 / t_int
    slow = float(np.trapezoid((np.maximum(s_i - white, 0.0) * window)[below], f[below]))
    corner = float(f[below][np.argmin(np.abs(s_i[below] - 2.0 * white))]) if below.any() else None
    gm = white / (4.0 * kt)
    bias, reset = white * t_int / 2.0 / c ** 2, kt / c
    return dict(density=math.sqrt(white), gm=gm, rx_gm=gm / (c * s.int_range / t_int), capacitance=c,
                bias=math.sqrt(bias), reset=math.sqrt(reset), reading=math.sqrt(bias + reset),
                slow=math.sqrt(slow) / c, slow_from=float(f[0]), corner=corner,
                model=math.sqrt(receiver_noise(s)["matcher"]))


def _read(design, t, out, starts, tick, supply=None, other=None):
    """What one run says: per cycle the output at the end of the reset, at
    the decision and at the end of the hold; the behavioral block's at the
    decision (`other`: its output), the mean current from the supply, and
    how low the output went."""
    s = design.spec
    eps = 0.05 * tick
    decide = starts + (s.ticks - s.hold_ticks + 1) * tick
    after = t > starts[1]
    return dict(reset=np.interp(starts + s.reset_ticks * tick - eps, t, out), decision=np.interp(decide, t, out),
                hold=np.interp(starts + s.ticks * tick - eps, t, out),
                behavioral=None if other is None else np.interp(decide, t, other),
                supply=None if supply is None else float(np.trapezoid(supply[after], t[after]) / (t[after][-1] - t[after][0])),
                out_min=float(np.min(out[after])))


def _on_vamos(design, twins_dir, sub, behavioral=None):
    """read(pairs, edge_at) for _figures(): the twin beside the behavioral block, on vamos."""
    def read(pairs, edge_at=0.0):
        waves, starts, tick = simulate(design, twins_dir, sub, pairs, behavioral, edge_at)
        try:
            i = -waves.flow(":xt:vdd:flow(br)")
        except ValueError:
            i = None
        return _read(design, waves.t, waves.col(":ot"), starts, tick, i, waves.col(":ob") if behavioral else None)
    return read


def _on_ngspice(design, twins_dir, sub, size, pdk_root=None, layout=None):
    """read(pairs, edge_at) for _figures(): the twin, or the circuit
    extracted from its layout with what it is drawn to drive on its output,
    on ngspice with the PDK's library."""
    def read(pairs, edge_at=0.0):
        trace, starts, tick = simulate_ngspice(design, twins_dir, sub, size, pairs, edge_at, pdk_root, layout,
                                               (size.get("load") or 0.0) if layout else 0.0)
        return _read(design, trace.t, trace.col(""), starts, tick, trace.supply)
    return read


def _figures(design, read):
    """A circuit's measurements, from runs read(pairs, edge_at) makes of it:
    (dict, the pairs of the first run, its readings at the decision)."""
    s = design.spec
    sw = s.swing
    t_int = (s.ticks - s.reset_ticks - s.hold_ticks) * design.tick
    fr = [0.0, 0.0, 0.125, -0.125, 0.25, -0.25, 0.5, -0.5, 0.75, -0.75, 1.0, -1.0, 0.0, 0.5, 0.0]
    cms = [0.25 * sw, 0.5 * sw, 0.75 * sw]
    pairs, tags = [], []
    for cm in cms:
        room = 2.0 * min(cm, sw - cm)
        for f in fr:
            vd = f * sw if abs(f * sw) <= room + 1e-12 else 0.0
            pairs.append((cm + vd / 2, cm - vd / 2))
            tags.append((cm, vd))
    got = read(pairs)
    rt, dt_, ht, db = got["reset"], got["decision"], got["hold"], got["behavioral"]
    tags = np.array(tags)
    zero = tags[:, 1] == 0.0
    out = dict(points=[])
    base = {}
    for cm in cms:
        sel = zero & (tags[:, 0] == cm)
        # the second cycle with no difference: settled, and not after a large one
        base[cm] = float(dt_[sel][1])
    k_bh = design.blocks["dint"]["k_int"]
    for k, ((cm, vd), t_dec) in enumerate(zip(tags, dt_)):
        out["points"].append(dict(cm=float(cm), vd=float(vd), twin=float(t_dec - base[cm]),
                                  behavioral=None if db is None else float(db[k]),
                                  ideal=float(k_bh * vd * vd * t_int)))
    mid = cms[1]

    def slope(cm, limit):
        """Twin against ideal for differences up to `limit`, as a fitted slope."""
        pts = [p for p in out["points"] if p["cm"] == cm and abs(p["vd"]) <= limit + 1e-12]
        return float(np.polyfit([p["ideal"] for p in pts], [p["twin"] for p in pts], 1)[0])

    full = [p for p in out["points"] if p["cm"] == mid and abs(abs(p["vd"]) - sw) < 1e-9]
    out["gain_small"] = slope(mid, 0.5 * sw)
    out["gain_full"] = float(np.mean([p["twin"] / p["ideal"] for p in full]))
    out["baseline"] = base[mid]
    out["gain_vs_cm"] = {"%.3g" % cm: slope(cm, 0.5 * sw) for cm in cms}
    # the same difference with either sign, and after a large mismatch
    pos = {round(abs(p["vd"]), 9): p["twin"] for p in out["points"] if p["cm"] == mid and p["vd"] > 0}
    neg = {round(abs(p["vd"]), 9): p["twin"] for p in out["points"] if p["cm"] == mid and p["vd"] < 0}
    out["sign_asymmetry"] = float(max(abs(pos[v] - neg[v]) for v in pos if v in neg))
    out["reset_residue"] = float(np.max(np.abs(rt[1:])))
    out["hold_droop"] = float(np.max(np.abs(ht - dt_)) / max(1, s.hold_ticks - 1))
    if db is not None:
        err = np.array([p["twin"] - p["behavioral"] for p in out["points"]])
        out["rms_difference"] = float(np.sqrt(np.mean(err ** 2)))
        out["max_difference"] = float(np.max(np.abs(err)))
    # supply current, averaged over the run after the first cycle
    out["supply_current"] = got["supply"]
    out["out_max"] = float(np.max(dt_))
    out["out_min"] = got["out_min"]

    # No difference between the inputs, at every level from ground to the
    # swing, each held for three cycles: the reading must not follow the level.
    lo, hi = 0.05 * sw, 0.95 * sw
    levels = [0.5 * sw] * 3
    for lv in (0.0, 0.5 * sw, sw, 0.25 * sw, 0.75 * sw, 0.5 * sw):
        levels += [lv] * 3
    dl = read([(v, v) for v in levels])["decision"]
    settled = dl[2::3]
    out["level_spread"] = float(np.max(settled) - np.min(settled))
    out["level_settling"] = float(np.max(np.abs(dl[3::3] - dl[5::3])))

    # The same, with both inputs stepping together in the middle of the window.
    seq = [lo, lo, hi, hi, lo, lo, hi, lo, hi, hi, lo, lo, hi, lo]
    de = read([(v, v) for v in seq], 0.4)["decision"]
    kinds = {"rising": [], "falling": [], "low": [], "high": []}
    for k in range(1, len(seq)):
        kind = ("rising" if seq[k] > seq[k - 1] else "falling" if seq[k] < seq[k - 1]
                else "high" if seq[k] > 0.5 * sw else "low")
        kinds[kind].append(de[k])
    out["edge_readings"] = {k: float(np.mean(v)) for k, v in kinds.items()}
    out["edge_asymmetry"] = out["edge_readings"]["rising"] - out["edge_readings"]["falling"]
    return out, pairs, dt_


def characterize(design, twins_dir, sub, behavioral, size=None, pdk_root=None, log=print):
    """Measure the twin beside the behavioral block on the same inputs.

    With `size` given and ngspice installed, the same run is repeated on
    ngspice with the PDK's own library, as a second opinion on the models.
    """
    out, pairs, dt_ = _figures(design, _on_vamos(design, twins_dir, sub, behavioral))
    out["ngspice"] = None
    if size is not None and ngspice.available():
        try:
            dn = _on_ngspice(design, twins_dir, sub, size, pdk_root)(pairs)["decision"]
            diff = dt_ - dn
            out["ngspice"] = dict(mean=float(diff.mean()), rms=float(diff.std()),
                                  max=float(np.max(np.abs(diff - diff.mean()))))
        except ValueError as e:
            log("  ngspice run failed: %s" % str(e).splitlines()[0])
    return out


def characterize_layout(design, twins_dir, sub, size, deck, c_par, pdk_root=None, log=print):
    """Measure the circuit extracted from the layout (`deck`), on ngspice
    with the PDK's library and with what it is drawn to drive on its output:
    the twin's own measurements, how far its readings are from the twin's on
    the same simulator, and its noise."""
    out, pairs, d_lay = _figures(design, _on_ngspice(design, twins_dir, sub, size, pdk_root, deck))
    diff = d_lay - _on_ngspice(design, twins_dir, sub, size, pdk_root)(pairs)["decision"]
    out["twin"] = dict(mean=float(diff.mean()), rms=float(diff.std()), max=float(np.max(np.abs(diff - diff.mean()))))
    out["noise"] = None
    try:
        out["noise"] = noise(design, twins_dir, sub, size, c_par, pdk_root, deck)
    except ValueError as e:
        log("  noise analysis of the layout's circuit failed: %s" % str(e).splitlines()[0])
    return out


def comparators_load(twins_dir, name):
    """Farads the comparators put on one integrator's output, by the record
    of their twin beside this one: their layout's, with its wires, if it has
    one; else the twin's; 0 if they have not been built."""
    path = os.path.join(twins_dir, "%s_cmp_%s.json" % (name, PROCESS))
    if not os.path.isfile(path):
        return 0.0
    with open(path) as f:
        rec = json.load(f)
    for m in ((rec.get("layout") or {}).get("measured"), rec.get("measured")):
        if m and m.get("lane") and m["lane"].get("c_load"):
            return float(m["lane"]["c_load"])
    return 0.0


def build(ip_dir, name, design, pdk_root=None, log=print, layout=False, run=True):
    """Write, size and characterize the twin for one IP.

    layout: also lay it out (row_layout.py: OpenROAD and layopt), size it
    again on that layout for the comparators it will drive (their twin's
    record says what they put on its output: build theirs first), and
    measure the circuit extracted from the layout.  Without it, a layout
    made before is kept with the size it gave, and measured again.
    """
    if not run:
        raise ValueError("the integrator's twin is sized by running it: it cannot be written without")
    s = design.spec
    twins_dir = os.path.join(ip_dir, "twins")
    os.makedirs(twins_dir, exist_ok=True)
    with open(os.path.join(twins_dir, VA_FILE), "w") as f:
        f.write(sg13g2.psp_single_file(pdk_root))
    # the twin holds parameter values of the PDK: its license goes with it
    pdk_license = os.path.join(sg13g2.pdk_root(pdk_root), "LICENSE")
    if os.path.isfile(pdk_license):
        shutil.copyfile(pdk_license, os.path.join(twins_dir, PDK_LICENSE_FILE))
    path, sub = twin_paths(ip_dir, name, "dint", PROCESS)
    before = {}
    if os.path.isfile(os.path.join(twins_dir, sub + ".json")):
        with open(os.path.join(twins_dir, sub + ".json")) as f:
            before = json.load(f)
    log("%s: sizing against the behavioral gain of %s V/V^2 s" % (sub, eng(design.blocks["dint"]["k_int"], "")))
    drawn, deck = None, None
    kept = before.get("layout") if not layout else None
    if kept and kept.get("of") == design.blocks["dint"]["k_int"] and os.path.isfile(os.path.join(twins_dir, kept["file"])):
        # the size its layout gave: sized again with that layout's wiring, the capacitors stay the layout's
        was = before["size"]
        size, gm2, c_par = size_twin(design, twins_dir, sub, log, pdk_root,
                                     {k: was[k] for k in ("pieces", "pair", "c_b", "wiring", "load", "slow") if was.get(k)})
        size = dict(size, c_int=was["c_int"])
        drawn = dict(kept, measured=None)
        with open(os.path.join(twins_dir, kept["file"])) as f:
            deck = f.read()
    else:
        size, gm2, c_par = size_twin(design, twins_dir, sub, log, pdk_root)
    if layout:
        if not row_layout.available():
            raise ValueError("a layout needs openroad on PATH and layopt (set PGRIN_LAYOPT to the directory "
                             "that holds the package)")
        load = comparators_load(twins_dir, name)
        log("%s: its layout, for %s" % (sub, "%s of comparators on its output" % eng(load, "F") if load else
                                         "nothing on its output (the comparators' twin has not been built)"))
        size, gm2, c_par, drawn, deck = size_on_layout(design, twins_dir, sub, size, load, pdk_root, log)
        drawn = dict(drawn, of=design.blocks["dint"]["k_int"], measured=None)
    behavioral = os.path.join(ip_dir, "vams", name + "_dint.vams")
    note = ("* Sized for '%s': %d unit%s (squarer tails %s each), capacitor %s, reset switch %s.\n"
            "* Measured: %s/V^2 from the inputs to the capacitor, own capacitance %s.\n"
            % (name, size["units"], "" if size["units"] == 1 else "s",
               eng(UNIT_TAIL * size["units"], "A"),
               eng(passives(size)["cint"][2], "F"), _um(size["w_rst"]), eng(gm2, "A"), eng(c_par, "F")))
    with open(path, "w") as f:
        f.write(netlist(sub, size, note, cards=sg13g2.Cards(pdk_root)))
    meas = characterize(design, twins_dir, sub, behavioral, size, pdk_root, log)
    meas["noise"] = None
    if ngspice.available():
        try:
            meas["noise"] = noise(design, twins_dir, sub, size, c_par, pdk_root)
        except ValueError as e:
            log("  noise analysis failed: %s" % str(e).splitlines()[0])
    meas["cover"] = None
    if cells.available(pdk_root):
        try:
            meas["cover"] = cover(sub, size, pdk_root)
        except ValueError as e:
            log("  the devices were not drawn: %s" % str(e).splitlines()[0])
    if drawn and ngspice.available():
        log("%s: as extracted from its layout" % sub)
        drawn["measured"] = characterize_layout(design, twins_dir, sub, size, deck, c_par, pdk_root, log)
    record = dict(block="dint", process=PROCESS, subckt=sub, file=os.path.basename(path),
                  size=size, squarer_gm2=gm2, own_capacitance=c_par, measured=meas, layout=drawn)
    with open(os.path.join(twins_dir, sub + ".json"), "w") as f:
        json.dump(record, f, indent=1)
        f.write("\n")
    return record


def _report(m, design, laid=False):
    """The lines of one set of measurements: the twin's, or with `laid` those
    of the circuit extracted from its layout."""
    lines = [
        "  gain              %.3f of the behavioral block for small differences, %.3f at the full swing"
        % (m["gain_small"], m["gain_full"]),
        "  against the line  " + ", ".join("%.3f at %s" % (g, eng(float(cm), "V"))
                                           for cm, g in sorted(m["gain_vs_cm"].items(), key=lambda kv: float(kv[0])))
        + " common mode",
        "  baseline          %s with no difference; output between %s and %s"
        % (eng(m["baseline"], "V"), eng(m["out_min"], "V"), eng(m["out_max"], "V")),
        "  input level       reading moves %s between levels from ground to the swing, and %s"
        % (eng(m["level_spread"], "V"), eng(m["level_settling"], "V")),
        "                    more in the first cycle after the level changes",
        "  moving level      rising edges read %s above falling ones (both inputs moving together)"
        % eng(m["edge_asymmetry"], "V"),
        "  either sign       the same difference with opposite signs reads within %s" % eng(m["sign_asymmetry"], "V"),
        "  reset             %s left at the end of the reset" % eng(m["reset_residue"], "V"),
        "  hold              droops %s per tick" % eng(m["hold_droop"], "V"),
    ]
    if laid:
        t = m["twin"]
        lines.append("  layout - twin     its readings differ from the twin's by %s on average, and by %s rms"
                     % (eng(t["mean"], "V"), eng(t["rms"], "V")))
        lines.append("                    (%s at most) about that: both on ngspice with the PDK's library" % eng(t["max"], "V"))
    else:
        lines.append("  twin - behavioral %s rms, %s at most, over the tested points (baseline removed)"
                     % (eng(m["rms_difference"], "V"), eng(m["max_difference"], "V")))
    if m.get("supply_current") is not None:
        lines.append("  supply            %s, %s" % (eng(m["supply_current"], "A"),
                                                   eng(m["supply_current"] * sg13g2.VDD, "W")))
    return lines


def _noise_lines(n):
    return ["  own noise         %s rms on a reading: %s of reset on its %s, %s from its bias"
            % (eng(n["reading"], "V"), eng(n["reset"], "V"), eng(n["capacitance"], "F"), eng(n["bias"], "V")),
            "                    currents (%s/sqrt(Hz), %.0f/V for each ampere of full scale); the"
            % (eng(n["density"], "A"), n["rx_gm"]),
            "                    design's model has %s.  Flicker adds %s, from symbol to symbol"
            % (eng(n["model"], "V"), eng(n["slow"], "V")),
            "                    an offset (counted from %s up)" % eng(n["slow_from"], "Hz")]


def summary(record, design):
    """The twin's record as text."""
    m = record["measured"]
    size = record["size"]
    lay = record.get("layout")
    r = passives(size)
    lines = [
        "%s" % record["subckt"],
        "  size              %d unit%s, capacitor %s, reset switch %s" % (
            size["units"], "" if size["units"] == 1 else "s", eng(r["cint"][2], "F"),
            eng(size["w_rst"], "m")),
    ]
    if size.get("wiring"):
        lines.append("                    sized on its layout: loads of %d pieces of resistor a unit (%s), %s on the"
                     % (r["pieces"], eng(r["unit"], "ohm"), eng(r["cb"][2], "F")))
        lines.append("                    larger one; %s of comparators and their wires taken as on its output"
                     % eng(size.get("load") or 0.0, "F"))
    lines += _report(m, design)
    if m.get("cover"):
        c = m["cover"]
        lines.append("  devices cover     %.0f um^2 as the PDK's cell generators draw them, one beside another"
                     % (1e12 * c["total"]))
        lines.append("                    (%s)%s"
                     % (", ".join("%s %.0f" % (k, 1e12 * v) for k, v in sorted(c["kinds"].items(), reverse=True)),
                        "" if lay else ": no layout, which will be larger"))
    else:
        lines.append("  devices cover     not drawn (that needs klayout and the PDK's cell generators)")
    if m.get("noise"):
        lines += _noise_lines(m["noise"])
    else:
        lines.append("  own noise         not found (the noise analysis needs ngspice and openvaf-r)")
    if m.get("ngspice"):
        n = m["ngspice"]
        lines.append("  ngspice           with the PDK's own library the readings differ by %s on average,"
                     % eng(n["mean"], "V"))
        lines.append("                    and by %s rms (%s at most) about that" % (eng(n["rms"], "V"), eng(n["max"], "V")))
    else:
        lines.append("  ngspice           not run (ngspice or openvaf-r not found)")
    if lay:
        x = lay["extracted"]
        clean = {True: "design rules clean", False: "design rules VIOLATED", None: "design rules not checked"}
        lines.append("  layout            %.1f x %.1f um of cells (%.0f um^2), %.0f um of wire; %d transistors of %d fingers,"
                     % (1e6 * lay["core"][0], 1e6 * lay["core"][1], 1e12 * lay["core"][0] * lay["core"][1],
                        1e6 * (lay["wire_length"] or 0), x["transistors"], x["fingers"]))
        lines.append("                    %s the twin's; %d pieces of resistor and 2 capacitors, %s the twin's; %s"
                     % ("the same as" if x["matches"] else "NOT the same as", x.get("poly_resistors", 0),
                        "as" if x.get("passives_match") else "NOT as", clean[lay["stream"]["drc_clean"]]))
        lines.append("  the PDK's LVS     %s" % pdk_lvs.text(lay["stream"]))
        if lay.get("measured"):
            lines.append("  from the layout")
            lines += _report(lay["measured"], design, laid=True)
            if lay["measured"].get("noise"):
                lines += _noise_lines(lay["measured"]["noise"])
    return "\n".join(lines)
