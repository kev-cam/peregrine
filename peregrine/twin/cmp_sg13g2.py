# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The comparators of a lane, and the selection that follows them, on IHP
SG13G2 (1.2 V CMOS).

What they compare is two integrators' outputs, which sit within a tenth of a
volt of ground and are held for a few ticks only.  So a comparator is clocked,
and its inputs are PMOS.

A comparator.  First stage: a PMOS pair under a clocked tail.  Its two
outputs are held at ground between decisions and rise, once the clock comes,
each at the rate its input sets.  Second stage: two cross-coupled inverters
standing on two NMOS that the first stage's outputs turn on.  Its outputs
start at the supply; the one whose side rose first falls, and the other is
restored.  Each output goes through an inverter of its own to a latch that
keeps the verdict until the next one: the latch is set and cleared by
transistors on those inverters' outputs, so that what it holds does not load
the second stage on one side more than the other.

The comparators that say a decision is not to be trusted compare against a
small difference instead of none.  They have a second PMOS pair beside the
first, on a reference voltage and ground.

Two sets.  A comparator of this process does not decide and empty itself
again within a symbol at the rates the integrators run at.  There are two
sets of comparators, clocked on the two phases of a clock at half the symbol
rate, which take alternate symbols.

Selection.  With one earlier symbol in the templates there are comparators
for each value of that symbol, and the bit is the verdict of those the bit
before selects.  A set's verdicts stand for two symbols; a multiplexer picks
by the other set's bit, and a flip-flop takes the result as the set's next
decision begins.  The bits come out as two streams at half the rate, even
symbols and odd, each two symbols after its symbol's strobe; so do the tags.
The multiplexers, flip-flops and clock buffers are the PDK's standard cells.

Layout (build(layout=True); rows.py and row_layout.py).  A comparator is one
cell of transistor strips in a standard cells' row, its two halves mirror
images about its input pair, the two transistors of a pair sharing the column
that brings them the tail's current.  The comparators on one pair of
integrators stand over one another, their inputs in a column, with the
standard cells at the rows' ends; one comparator of each kind is also laid
out alone.  The same measurements are made on the circuits extracted from
the layouts as on the twin.  As it stands the decision circuit's layout does
not give right bits: the wires between a comparator's pins are a router's,
which does not wire two halves alike, and each comparator has an offset of
its own from them; and a set's bit, with the layout's wires on it, reaches
the other set's selection too late.  The README says what was measured.
"""

import json
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from ..engine import K_B, timing_class
from ..pdk import sg13g2
from ..spec import eng
from . import cells, dint_sg13g2, drv_sg13g2, ngspice, row_layout, rows, twin_paths
from . import stdcell_sg13g2 as sc
from .. import license_lines

PROCESS = "sg13g2"

# A comparator's transistors, by what they do: widths in m, all at the
# shortest gate but the latch's keeper.
SIZE = dict(
    w_in=1e-6,                # the input pair (and the second pair of an offset comparator)
    w_tail=3e-6,              # the clocked tail of the first stage
    w_empty=1e-6,             # empties a first-stage output to ground
    w_on=2e-6,                # second stage: the NMOS a first-stage output turns on
    w_n=2e-6, w_p=1e-6,       # second stage: the cross-coupled inverters
    w_pre=1.5e-6,             # second stage: brings an output back to the supply
    w_mid=0.5e-6,             # and the node under it
    w_ck_p=1e-6, w_ck_n=0.5e-6,     # the comparator's own inverter of its clock
    w_buf_p=0.6e-6, w_buf_n=0.3e-6,   # the inverters after the second stage
    w_set_p=1e-6, w_set_n=0.5e-6,     # the latch's set and clear
    # the latch's keepers, weak by their length: the narrowest transistor drawn is 0.3 um
    w_keep_p=0.3e-6, w_keep_n=0.3e-6, l_keep_p=0.26e-6, l_keep_n=0.52e-6,
)
NOR2B = "sg13g2_nor2b_1"
CTL_R = 20.0                  # ohm, source resistance of a control signal, as in the link's harness
BITS = 72                     # symbols of a run of the lane
SKIP = 8                      # of them, before bits are counted
DRAWS = 48                    # comparators drawn for the spread of the offset
OFFSET_SPAN = 0.16            # V, the differences an offset is looked for over, about none
LEVEL_STEP = 0.03             # V, how far the inputs' level is moved to see what a threshold does
# How far before the integrators stop the strobe is tried, in ticks: the clock
# buffers' delay comes on top.
CORNERS = sc.CORNERS

area_under = getattr(np, "trapezoid", None) or np.trapz


def comparator(sub, offset=False, size=None):
    """One comparator as a subckt of the PDK's transistors.

    Ports: p n ckb q vdd vss, and rp rn before vdd with `offset`.  It
    decides while ckb is low; q goes high when p is above n (with `offset`:
    above n by more than V(rn) - V(rp)) and stays until the next verdict."""
    z = dict(SIZE, **(size or {}))
    lines = [".subckt %s p n ckb q %svdd vss" % (sub, "rp rn " if offset else "")]

    def mos(name, kind, d, g, s_, w, l=0.13e-6):
        # as wide as its fingers in the cells' rows are drawn
        ng, each = rows.fingers(w, kind)
        lines.append("x%s %s %s %s %s sg13_lv_%smos w=%.6g l=%.6g ng=%d m=1"
                     % (name, d, g, s_, "vdd" if kind == "p" else "vss", kind, ng * each * 1e-9, l, ng))

    lines.append("* its clock, inverted for the second stage")
    mos("cp", "p", "ck", "ckb", "vdd", z["w_ck_p"])
    mos("cn", "n", "ck", "ckb", "vss", z["w_ck_n"])
    lines.append("* first stage: da and db rise from ground at the rates p and n set")
    mos("t", "p", "tl", "ckb", "vdd", z["w_tail"])
    mos("1", "p", "da", "p", "tl", z["w_in"])
    mos("2", "p", "db", "n", "tl", z["w_in"])
    if offset:
        mos("1r", "p", "da", "rp", "tl", z["w_in"])
        mos("2r", "p", "db", "rn", "tl", z["w_in"])
    mos("ea", "n", "da", "ckb", "vss", z["w_empty"])
    mos("eb", "n", "db", "ckb", "vss", z["w_empty"])
    lines.append("* second stage: the side whose first-stage output rose first falls")
    mos("5", "n", "xa", "da", "vss", z["w_on"])
    mos("6", "n", "xb", "db", "vss", z["w_on"])
    mos("7", "n", "oa", "ob", "xa", z["w_n"])
    mos("8", "n", "ob", "oa", "xb", z["w_n"])
    mos("9", "p", "oa", "ob", "vdd", z["w_p"])
    mos("10", "p", "ob", "oa", "vdd", z["w_p"])
    mos("11", "p", "oa", "ck", "vdd", z["w_pre"])
    mos("12", "p", "ob", "ck", "vdd", z["w_pre"])
    mos("13", "p", "xa", "ck", "vdd", z["w_mid"])
    mos("14", "p", "xb", "ck", "vdd", z["w_mid"])
    lines.append("* each fallen output as a rising signal, and that as a falling one again")
    for side in "ab":
        mos("b%sp" % side, "p", "s" + side, "o" + side, "vdd", z["w_buf_p"])
        mos("b%sn" % side, "n", "s" + side, "o" + side, "vss", z["w_buf_n"])
        mos("c%sp" % side, "p", "n" + side, "s" + side, "vdd", z["w_buf_p"])
        mos("c%sn" % side, "n", "n" + side, "s" + side, "vss", z["w_buf_n"])
    lines.append("* the latch: ob fallen (p above n) sets q, oa fallen clears it")
    mos("sp", "p", "q", "nb", "vdd", z["w_set_p"])
    mos("sn", "n", "q", "sa", "vss", z["w_set_n"])
    mos("tp", "p", "qb", "na", "vdd", z["w_set_p"])
    mos("tn", "n", "qb", "sb", "vss", z["w_set_n"])
    for a, b in (("q", "qb"), ("qb", "q")):
        mos("k%sp" % a, "p", a, b, "vdd", z["w_keep_p"], z["l_keep_p"])
        mos("k%sn" % a, "n", a, b, "vss", z["w_keep_n"], z["l_keep_n"])
    lines.append(".ends")
    return "\n".join(lines)


def decision(sub, design, pins, vref):
    """(SPICE text of the lane's decision circuit, {standard cell: how many},
    how many comparators): two sets of comparators and the selection.

    Ports: the integrators' outputs (d00 d01, and d10 d11 with a history),
    hck hckb (the two phases of a clock at half the symbol rate: the even
    symbols' comparators decide from the rise of hck, the odd ones' from the
    rise of hckb), be bo (the even and the odd symbols' bits), ue uo (their
    tags: not to be trusted), vdd vss."""
    ctx = design.contexts
    c = sc.Cells(pins)
    body = ["* the reference of the comparators that tag a decision: not a circuit yet",
            "vq rq vss %.6g" % vref]
    c.add("bufa", sc.FAN, A="hck", X="ca")
    c.add("bufb", sc.FAN, A="hckb", X="cb")
    c.add("tie", sc.TIE, L_HI="hi")
    count = 0
    # A set decides while its clock is low: the even one on cb, the odd one on
    # ca; its flip-flops take a decision as the next begins, on the other.
    for par, ckb, ffck, other in (("e", "cb", "ca", "o"), ("o", "ca", "cb", "e")):
        for k in ctx:
            p, n = "d%d0" % k, "d%d1" % k
            body += ["xk%s%d %s %s %s c%s%d vdd vss %s_c" % (par, k, p, n, ckb, par, k, sub),
                     # trusted unless the difference is between minus and plus the reference
                     "xl%s%d %s %s %s l%s%d rq vss vdd vss %s_q" % (par, k, p, n, ckb, par, k, sub),
                     "xh%s%d %s %s %s h%s%d vss rq vdd vss %s_q" % (par, k, p, n, ckb, par, k, sub)]
            count += 3
            c.add("t%s%d" % (par, k), NOR2B, A="h%s%d" % (par, k), B_N="l%s%d" % (par, k), Y="t%s%d" % (par, k))
        if len(ctx) > 1:
            c.add("mb" + par, sc.MUX, A0="c%s0" % par, A1="c%s1" % par, S="b" + other, X="mb" + par)
            c.add("mu" + par, sc.MUX, A0="t%s0" % par, A1="t%s1" % par, S="b" + other, X="mu" + par)
            bit, tag = "mb" + par, "mu" + par
        else:
            bit, tag = "c%s0" % par, "t%s0" % par
        c.add("fb" + par, sc.FF, CLK=ffck, D=bit, RESET_B="hi", Q="b" + par)
        c.add("fu" + par, sc.FF, CLK=ffck, D=tag, RESET_B="hi", Q="u" + par)
    ports = ["d%d%d" % (k, a) for k in ctx for a in (0, 1)] + ["hck", "hckb", "be", "bo", "ue", "uo", "vdd", "vss"]
    text = ".subckt %s %s\n%s\n%s\n.ends" % (sub, " ".join(ports), "\n".join(body), "\n".join(c.lines))
    return text, dict(c.count), count


def netlist(sub, design, pins, vref, note="", size=None):
    """The twin as a SPICE file: a comparator (<sub>_c), an offset comparator
    (<sub>_q) and the lane's decision circuit (<sub>)."""
    dec, count, comparators = decision(sub, design, pins, vref)
    head = [
        "* %s -- the comparators of a lane and the selection after them, IHP SG13G2" % sub,
        "* Generated by pgrin.  Do not edit by hand.",
    ] + license_lines("*") + [
        note.rstrip("\n") if note else "*",
        "*",
        "* Transistors by the PDK's device wrappers, logic as %s cells: simulate it with" % sc.LIBRARY,
        "* the PDK's library and the cells' netlists (%s.spice of the PDK)." % sc.LIBRARY,
        "* Not yet circuits: the reference of the offset comparators is an ideal source,",
        "* and the two clock phases come from outside.",
    ]
    return "\n".join(head + [comparator(sub + "_c", False, size), comparator(sub + "_q", True, size), dec, ""]), \
        count, comparators


# ---- the layout ------------------------------------------------------------

BETWEEN = 8                   # sites left free after each column of comparators, for the supplies' straps

def layout_cell(name, size=None, reference=None):
    """One comparator as a cell of the standard cells' rows (rows.py).

    reference: None for a plain comparator; else the nets of the second
    pair's gates (rp, rn).  One on "vss" is joined to the rail inside the
    cell (a router does not wire a gate to a supply), so the two kinds of
    offset comparator, which differ in which gate has the reference, are two
    cells.  Its nets are the twin's; the cell's pins are named for them.
    """
    z = dict(SIZE, **(size or {}))
    f = rows.fingers

    def turn(count, rail, node, gate, ends_on_rail=True):
        """A transistor from a rail to a node, drawn so that the next one can share its last column."""
        first = rail if (count % 2 == 0) == ends_on_rail else node
        return (count, first, node if first == rail else rail, gate)

    (ni, wi), (nt, wt), (ne, we) = f(z["w_in"], "p"), f(z["w_tail"], "p"), f(z["w_empty"], "n")
    # A pair's two transistors share the column that brings them the tail's current: whatever the
    # wire to it is, it is the same for both.  (With a column each, a few tens of ohms more to one
    # of them moved an offset comparator's threshold by 39 mV.)  The second pair is a strip of its
    # own beside the first, drawn the same way round, so the two outputs have like columns.
    pair = [turn(ni, "da", "tl", "p", False), (ni, "tl", "db", "n")]
    if reference:
        pair += [turn(ni, "da", "tl", reference[0], False), (ni, "tl", "db", reference[1])]
    (no, wo), (nn, wn), (np_, wp) = f(z["w_on"], "n"), f(z["w_n"], "n"), f(z["w_p"], "p")
    (nr, wr), (nm, wm) = f(z["w_pre"], "p"), f(z["w_mid"], "p")
    (nbp, wbp), (nbn, wbn) = f(z["w_buf_p"], "p"), f(z["w_buf_n"], "n")
    (nsp, wsp), (nsn, wsn) = f(z["w_set_p"], "p"), f(z["w_set_n"], "n")
    (nkp, wkp), (nkn, wkn) = f(z["w_keep_p"], "p"), f(z["w_keep_n"], "n")
    if nkp != 1 or nkn != 1:
        raise ValueError("a keeper is drawn as one finger")
    # The two halves of a comparator are drawn as mirror images about the input pair: what a wire
    # adds to one side's node it adds to the other's, and a difference between them is an offset.
    def half(x, mirrored):
        """What belongs to one side, from the output's end inwards: the latch's two transistors that
        this side's signals switch, its two inverters, its share of what restores the second stage,
        its cross-coupled pair and the NMOS under it."""
        o, y, m, v, d, q, qo = "o" + x, {"a": "ob", "b": "oa"}[x], "s" + x, "n" + x, "d" + x, *(("q", "qb") if x == "a" else ("qb", "q"))
        side = [
            # oa fallen clears q and (through na) raises qb; ob fallen the other way round
            rows.group(p=[(nsp, "vdd", qo, v)], wp=wsp),
            rows.group(n=[(nsn, "vss", q, m)], wn=wsn),
        ]
        if nbp == nbn:
            side.append(rows.group(p=[turn(nbp, "vdd", v, m), (nbp, "vdd", m, o)],
                                   n=[turn(nbn, "vss", v, m), (nbn, "vss", m, o)], wp=wbp, wn=wbn))
        else:
            side += [rows.inverter(m, v, z["w_buf_p"], z["w_buf_n"]), rows.inverter(o, m, z["w_buf_p"], z["w_buf_n"])]
        side += [
            rows.group(p=[(nr, "vdd", o, "ck")], wp=wr),
            rows.group(p=[(nm, "vdd", "x" + x, "ck")], wp=wm),
            rows.group(p=[(np_, "vdd", o, y)], n=[(nn, "x" + x, o, y)], wp=wp, wn=wn),
            rows.group(n=[turn(no, "vss", "x" + x, d)], wn=wo),
        ]
        return [rows.mirror(g) for g in reversed(side)] if mirrored else side

    groups = half("a", False) + [
        # the two inputs' transistors on the tail, and the second pair's outside them
        rows.group(p=pair, wp=wi),
        # what the comparator's clock drives directly: the tail above, the two that empty the first stage below
        rows.group(p=[(nt, "vdd", "tl", "ckb")], n=[turn(ne, "vss", "da", "ckb"), (ne, "vss", "db", "ckb")],
                   wp=wt, wn=we),
    ] + half("b", True) + [
        rows.group(p=[(1, "q", "vdd", "qb"), (1, "vdd", "qb", "q")], n=[(1, "q", "vss", "qb"), (1, "vss", "qb", "q")],
                   wp=wkp, wn=wkn, lp=int(round(z["l_keep_p"] * 1e9)), ln=int(round(z["l_keep_n"] * 1e9))),
        rows.inverter("ckb", "ck", z["w_ck_p"], z["w_ck_n"]),
    ]
    return rows.strip(name, groups)


def _instances(sub, design, pins, vref, size=None):
    """The decision circuit's instances, from its own netlist: ([(instance,
    kind, {port: net})] of the comparators, kind "c", "l" (the reference on
    the first gate of the second pair) or "h"; [(instance, cell, {pin:
    net})] of the standard cells)."""
    comps, cells_ = [], []
    for line in decision(sub, design, pins, vref)[0].splitlines():
        t = line.split()
        if not t or not t[0].startswith("x"):
            continue
        inst, nodes, cell = t[0][1:], t[1:-1], t[-1]
        if cell == sub + "_c":
            comps.append((inst, "c", dict(zip(("p", "n", "ckb", "q"), nodes))))
        elif cell == sub + "_q":
            b = dict(zip(("p", "n", "ckb", "q", "rp", "rn"), nodes))
            comps.append((inst, "l" if b["rn"] == "vss" else "h", b))
        else:
            cells_.append((inst, cell, {p: n for p, n in zip(pins[cell], nodes) if p not in ("VDD", "VSS")}))
    return comps, cells_


def layout_one(twins_dir, sub, offset=False, size=None, pdk_root=None):
    """Lay one comparator out alone as <sub>, with its inputs, its clock and
    (with `offset`, the kind whose second gate has the reference) its
    reference as ports: the circuit extracted from it has the ports of the
    twin's comparator.  Returns the layout's record."""
    one = layout_cell(sub + "1", size, ("vss", "rn") if offset else None)
    own = {}
    for pin, net in one.net.items():
        own.setdefault(net, []).append(("x", pin))
    wrap = comparator(sub, offset, size) + "\n.subckt top p n ckb q %svdd vss\nxq p n ckb q %svdd vss %s\n.ends\n" % (
        "rn " if offset else "", "vss rn " if offset else "", sub)
    edge = {"p": ("left", 1260), "n": ("left", 2100), "ckb": ("left", 2940), "q": ("right", 1680)}
    if offset:
        edge["rn"] = ("left", 420)
    return row_layout.build(
        twins_dir, sub, [one], [[("x", one.name)]], own, edge, wrap, pdk_root, lambda *a: None,
        title="One %scomparator" % ("offset " if offset else ""),
        circuit_ports=["p", "n", "ckb", "q"] + (["rp", "rn"] if offset else []) + ["vdd", "vss"],
        picture=(2400, 600))


def layout_(twins_dir, sub, design, pins, vref, pdk_root=None, log=print, size=None):
    """Lay the twin out (row_layout.py): the decision circuit, and one plain
    and one offset comparator each on its own, for what a comparator alone
    measures.  The circuits extracted from them are written as
    <sub>_layout.sp, <sub>_c_layout.sp and <sub>_q_layout.sp.

    The comparators on one pair of integrators stand over one another, their
    inputs in a column: those wires are part of what an integrator integrates
    on.  The even symbols' comparators are the lower three rows, the odd
    ones' the upper three, and the standard cells are at the rows' ends.
    Returns dict(decision, c, q): each one's record.
    """
    cell = dict(c=layout_cell(sub + "_cc", size), l=layout_cell(sub + "_cl", size, ("rq", "vss")),
                h=layout_cell(sub + "_ch", size, ("vss", "rq")))
    comps, others = _instances(sub, design, pins, vref, size)
    ctx = design.contexts
    nets, plan = {}, [[] for _ in range(6)]
    row_of = {"ke": 0, "le": 1, "he": 2, "ko": 3, "lo": 4, "ho": 5}
    wide = max(c.width for c in cell.values())
    for k in ctx:                                  # a column of comparators for each pair of integrators
        for inst, kind, bind in comps:
            if not inst.endswith(str(k)):
                continue
            # every column as wide as its widest comparator, and BETWEEN sites free after it: the
            # supplies' straps come down there, clear of the comparators' pins
            plan[row_of[inst[:2]]] += [(inst, cell[kind].name), (wide - cell[kind].width) // rows.SITE + BETWEEN]
            b = dict(bind, rq="rq")
            for pin, net in cell[kind].net.items():
                nets.setdefault(b.get(net, "%s_%s" % (inst, net)), []).append((inst, pin))
    # the standard cells: each row's own first (a set's tags, its clock buffer, its flip-flops)
    at = {}
    for inst, c, bind in others:
        par = "e" if inst[-1] in "e0123456789" and "e" in inst[1:] else "o"
        if inst in ("bufa", "bufb"):
            at[inst] = 1 if inst == "bufb" else 4          # bufb gives cb, the even set's clock
        elif inst == "tie":
            at[inst] = 5
        elif inst.startswith("t") or inst.startswith("m"):
            at[inst] = 0 if par == "e" else 3
        elif inst.startswith("fb"):
            at[inst] = 1 if par == "e" else 4
        else:
            at[inst] = 2 if par == "e" else 5
        plan[at[inst]].append((inst, c))
        for pin, net in bind.items():
            nets.setdefault(net, []).append((inst, pin))
    pitch = wide + BETWEEN * rows.SITE
    ports = {}
    for i, k in enumerate(ctx):                    # an integrator's outputs come in under its column's inputs
        for a, pin in ((0, "p"), (1, "n")):
            x0, x1 = cell["l"].pins[cell["l"].pins_of(pin)[0]][0][1:4:2]
            ports["d%d%d" % (k, a)] = ("bottom", i * pitch + (x0 + x1) // 2 + (a * 2 - 1) * 240)
    for i, name in enumerate(("hckb", "rq", "hck")):
        ports[name] = ("left", (1 + 2 * i) * rows.H - rows.H // 2 + 420)
    for i, name in enumerate(("be", "ue", "bo", "uo")):
        ports[name] = ("right", (1 + i) * rows.H)
    text = netlist(sub, design, pins, vref, size=size)[0]
    out = dict(decision=row_layout.build(
        twins_dir, sub, list(cell.values()), plan, nets, ports, text, pdk_root, log,
        title="The comparators of a lane and the selection after them",
        straps=(1e-3 * pitch, 1e-3 * wide + 0.9),
        head=["vq rq vss %.6g" % vref],
        circuit_ports=re.search(r"^\.subckt %s (.*)$" % re.escape(sub), text, re.M).group(1).split(),
        picture=(2400, 1000)))
    # one comparator of each kind alone
    for key, offset in (("c", False), ("q", True)):
        out[key] = layout_one(twins_dir, sub + "_" + key, offset, size, pdk_root)
        log("  one %scomparator alone: %.1f x %.1f um, %s the twin's, design rules %s" % (
            "offset " if offset else "", 1e6 * out[key]["core"][0], 1e6 * out[key]["core"][1],
            "the same as" if out[key]["extracted"]["matches"] else "NOT the same as",
            {True: "clean", False: "VIOLATED", None: "not checked"}[out[key]["stream"]["drc_clean"]]))
    return out


def devices(sub, comparators, size=None):
    """The transistors of the twin's comparators as the PDK's cell generators
    take them: a third of the comparators are plain, the rest have the
    second pair."""
    out = []
    for offset, many in ((False, comparators // 3), (True, comparators - comparators // 3)):
        for line in comparator("x", offset, size).splitlines():
            m = re.match(r"x(\w+) \S+ \S+ \S+ \S+ sg13_lv_([np])mos w=(\S+) l=(\S+) ng=(\d+) m=(\d+)$", line)
            if m:
                name, kind, w, l, ng, mult = m.groups()
                out.append(dict(name=("q" if offset else "c") + name, kind="transistors", cell=kind + "mos",
                                count=many * int(mult),
                                params=dict(w="%.6gu" % (1e6 * float(w)), l="%.6gu" % (1e6 * float(l)), ng=ng)))
    return out


def cover(sub, comparators, count, pdk_root=None, size=None):
    """What the twin covers: its comparators' transistors, each drawn alone
    by the PDK's cell generators, and its standard cells by their own areas.
    dict(total, kinds), m^2.  Not a layout."""
    got = cells.cover(devices(sub, comparators, size), pdk_root)
    area = sc.cell_areas(pdk_root)
    logic = sum(area[c] * n for c, n in count.items())
    kinds = dict(got["kinds"], cells=logic)
    return dict(total=got["total"] + logic, kinds=kinds)


# ---------------------------------------------------------------- one comparator

def _one(offset, size=None, layout=None):
    """The subckt `cmp` a comparator is run alone as: the twin's, or with
    `layout` ({False: the text of the plain comparator's extracted circuit,
    True: the offset one's}) the one extracted from its layout."""
    if layout is None:
        return comparator("cmp", offset, size)
    text, n = re.subn(r"^\.subckt \S+ ", ".subckt cmp ", layout[bool(offset)], flags=re.M)
    if n != 1:
        raise ValueError("the layout's circuit is not one comparator")
    return text


def _steps(values, period, edge, at=0.0):
    """A source that has values[k] over cycle k, moving to it linearly over
    `edge` from the cycle's start (plus `at`)."""
    pts = ["0 %.6g" % values[0]]
    for k in range(1, len(values)):
        if values[k] != values[k - 1]:
            pts.append("%s %.6g %s %.6g" % (ngspice.at(k * period + at), values[k - 1],
                                           ngspice.at(k * period + at + edge), values[k]))
    return "pwl(" + " ".join(pts) + ")"


def simulate_one(design, twins_dir, diffs, offset=False, vref=0.0, level=None, corner="typical", period=None,
                 pdk_root=None, size=None, seed=None, extra_c=0.0, layout=None):
    """One comparator on its own: its inputs held `diffs[k]` apart about
    `level` over cycle k, its clock falling in the middle of the cycle and
    low for half of it.  Returns dict(q: the verdict of each cycle, delay:
    seconds from the clock to it, or nan where q did not move, power, and
    what the first stage did in each cycle).

    period: seconds of a cycle (default two symbols: a set's).  seed: draw
    the transistors' errors from the PDK's mismatch models.  extra_c: farads
    added on each first-stage output.

    The simulator's tolerances are a hundred times tighter than its own:
    a difference of a millivolt is to be told, and with the looser ones
    ngspice now and then gives up on the time step where a comparator
    begins to be emptied."""
    s = design.spec
    lib, vf, temp = CORNERS[corner]
    vdd = vf * s.vdd
    period = 2.0 * design.ui if period is None else period
    level = baseline(design) if level is None else level
    edge = design.tick
    n = len(diffs)
    deck = [".options reltol=1e-5 abstol=1e-14 vntol=1e-8 chgtol=1e-17",
            _one(offset, size, layout), "vdd vdd 0 %.6g" % vdd,
            # the inputs move a tenth of a cycle in, while the comparator is being emptied
            "vp p 0 " + _steps([level + d / 2.0 for d in diffs], period, 0.04 * period, 0.1 * period),
            "vn n 0 " + _steps([level - d / 2.0 for d in diffs], period, 0.04 * period, 0.1 * period),
            "vck c0 0 " + _ramps([(t, v) for k in range(n + 1)
                                  for t, v in (((k + 0.5) * period, 0.0), ((k + 1.0) * period, vdd))], vdd, edge),
            "rck c0 ckb %g" % CTL_R, "vrp rp 0 0", "vrn rn 0 %.6g" % vref,
            "xc p n ckb q %svdd 0 cmp" % ("rp rn " if offset else ""), "cq q 0 %.6g" % sc.OUT_LOAD]
    if extra_c:
        deck += ["cxa xc.da 0 %.6g" % extra_c, "cxb xc.db 0 %.6g" % extra_c]
    sig = ["v(q)", "i(vdd)", "v(xc.da)", "v(xc.db)"]
    got = ngspice.batch("\n".join(deck),
                        "tran %.6g %.6g\nwrdata w.txt %s\n" % (period / 2000.0, (n + 0.5) * period, " ".join(sig)),
                        os.path.join(twins_dir, "ngspice-osdi"), pdk_root,
                        corner=lib + ("_mismatch" if seed is not None else ""), temp=temp, seed=seed, save=sig)["w"]
    t, q, ivdd, da, db = got[:, 0], got[:, 1], got[:, 3], got[:, 5], got[:, 7]
    out = dict(q=[], delay=[], gain=[], t_first=[])
    for k in range(n):
        t0 = k * period + period / 2.0 + edge / 2.0           # the clock is half way down
        # A verdict is read just before the next decision begins: the run
        # goes on that long after the last.
        t1 = (k + 1) * period + period / 2.0
        out["q"].append(int(np.interp(t1 - 0.02 * period, t, q) > vdd / 2.0))
        sel = (t > t0) & (t < t1)
        x = np.nonzero((q[sel][1:] > vdd / 2.0) != (q[sel][:-1] > vdd / 2.0))[0]
        out["delay"].append(float(t[sel][x[-1]] - t0) if len(x) else float("nan"))
        # the first stage: when the faster output passes half the supply, and
        # how far apart the two then are for each volt between the inputs
        top = np.maximum(da[sel], db[sel])
        i = np.nonzero(top > vdd / 2.0)[0]
        if len(i) and diffs[k]:
            out["t_first"].append(float(t[sel][i[0]] - t0))
            out["gain"].append(float((db[sel][i[0]] - da[sel][i[0]]) / diffs[k]))
        else:
            out["t_first"].append(float("nan"))
            out["gain"].append(float("nan"))
    sel = (t > period / 2.0) & (t < (n - 0.5) * period) if n > 1 else t > 0
    out["power"] = float(-area_under(ivdd[sel], t[sel]) / (t[sel][-1] - t[sel][0]) * vdd)
    return out


def baseline(design):
    """Volts: about where the integrators' outputs are when a comparator
    looks, between the reading of a template that fits and of one that does
    not (the SG13G2 integrator reads some tens of millivolts under ground
    where it fits)."""
    return -0.01


def resolution(design, twins_dir, corner="typical", period=None, pdk_root=None, size=None, layout=None):
    """The least difference, of those tried, that the comparator decides
    right whichever verdict it gave before, with all larger ones: volts, or
    None if it decides none of them right.  Also its delay for the largest."""
    tried = (0.1, 0.05, 0.025, 0.015, 0.01, 0.005, 0.0025)
    seq = []
    for d in tried:
        # either sign after either verdict
        seq += [d, -d, -d, d, d]
    got = simulate_one(design, twins_dir, seq, corner=corner, period=period, pdk_root=pdk_root, size=size, layout=layout)
    least = None
    for i, d in enumerate(tried):
        part = range(5 * i + 1, 5 * i + 5)                 # the first of a level follows another level
        if all(got["q"][k] == int(seq[k] > 0) for k in part):
            least = d
        else:
            break
    delays = [got["delay"][k] for k in range(1, 5) if not math.isnan(got["delay"][k])]
    return dict(least=least, delay=max(delays) if delays else None, power=got["power"],
                t_first=float(np.nanmean(got["t_first"][:5])), gain=float(np.nanmean(got["gain"][:5])))


def threshold(design, twins_dir, vref, level=None, corner="typical", pdk_root=None, size=None, seed=None,
              offset=True, span=None, steps=33, layout=None):
    """The difference at which a comparator's verdict changes, found by
    stepping the difference up over the cycles of one run: volts (the middle
    of the step it changed in), or None if it did not change in the span."""
    span = span if span is not None else max(0.04, 2.0 * abs(vref))
    mid = vref if offset else 0.0
    diffs = [mid - span / 2.0 + span * k / (steps - 1.0) for k in range(steps)]
    got = simulate_one(design, twins_dir, diffs, offset=offset, vref=vref, level=level, corner=corner,
                       pdk_root=pdk_root, size=size, layout=layout, seed=seed)
    # The last difference it called low: the first cycle's verdict is of a
    # latch that had not been set yet, and is left out.
    zeros = [k for k in range(1, steps) if not got["q"][k]]
    if not zeros or zeros[-1] == steps - 1:
        return None
    return 0.5 * (diffs[zeros[-1]] + diffs[zeros[-1] + 1])


def reference(design, twins_dir, pdk_root=None, size=None, log=print, layout=None):
    """The reference voltage that puts the offset comparators' threshold at
    the block's (v_q): found by simulation, as the two pairs of a comparator
    do not weigh a millivolt alike once they are a few tens apart."""
    want = design.blocks["qor"]["v_q"]
    vref = want
    for _ in range(3):
        got = threshold(design, twins_dir, vref, pdk_root=pdk_root, size=size, layout=layout, steps=41)
        if got is None or got <= 0:
            break
        if abs(got - want) < 0.03 * want:
            return float(vref), float(got)
        vref *= want / got
    got = threshold(design, twins_dir, vref, pdk_root=pdk_root, size=size, layout=layout, steps=41)
    return float(vref), (float(got) if got is not None else None)


def input_capacitance(design, twins_dir, pdk_root=None, size=None, layout=None):
    """Farads one input of a comparator that is not deciding puts on an
    integrator's output."""
    s = design.spec
    f = 1e9
    deck = [_one(False, size, layout), "vdd vdd 0 %.6g" % s.vdd, "vck ckb 0 %.6g" % s.vdd,
            "vp p 0 dc %.6g ac 1" % baseline(design), "vn n 0 %.6g" % baseline(design),
            "xc p n ckb q vdd 0 cmp"]
    got = ngspice.batch("\n".join(deck), "ac lin 1 %g %g\nwrdata ac.txt i(vp)\n" % (f, f),
                        os.path.join(twins_dir, "ngspice-osdi"), pdk_root)["ac"]
    return float(abs(got[0, 2]) / (2.0 * math.pi * f))


def noise_estimate(design, twins_dir, pdk_root=None, size=None, layout=None):
    """What a comparator's own noise is at its input, worked out from its
    first stage; not a noise simulation (ngspice has none for a circuit that
    never rests).

    The first stage gathers its input devices' noise current on the
    capacitance of its outputs for as long as it gathers the signal, so at
    the input that noise is 4 k T gamma / (G C): G the first stage's gain when
    the second takes over, C an output's capacitance, gamma taken as 1.  The
    emptying of the two outputs leaves 2 k T / C between them, which at the
    input is that over G squared.  C is found from how much slower the
    outputs rise with a known capacitance added."""
    diffs = [0.02, -0.02, 0.02, -0.02]
    add = 2e-15
    a = simulate_one(design, twins_dir, diffs, pdk_root=pdk_root, size=size, layout=layout)
    b = simulate_one(design, twins_dir, diffs, pdk_root=pdk_root, size=size, layout=layout, extra_c=add)
    t1, t2 = float(np.nanmean(a["t_first"][1:])), float(np.nanmean(b["t_first"][1:]))
    gain = float(np.nanmean(a["gain"][1:]))
    if not (t2 > t1 > 0 and gain > 0):
        raise ValueError("the first stage's capacitance was not found (%s, %s)" % (t1, t2))
    # The clock's own delay to the first stage is in both times; taking it
    # as the same, the capacitance is a little overestimated.
    c = add * t1 / (t2 - t1)
    kt = K_B * (sg13g2.TEMP + 273.15)
    gather, empty = 4.0 * kt / (gain * c), 2.0 * kt / (c * gain * gain)
    return dict(gain=gain, c_stage=float(c), gather=math.sqrt(gather), empty=math.sqrt(empty),
                total=math.sqrt(gather + empty), model=design.spec.cmp_noise)


def offsets(design, twins_dir, draws=DRAWS, pdk_root=None, size=None, layout=None):
    """The spread of the comparator's offset over `draws` comparators whose
    transistors each have an error from the PDK's mismatch models: dict(mean,
    sigma, worst, draws, lost: draws whose threshold was not within half of
    OFFSET_SPAN of nothing)."""
    def one(seed):
        try:
            return threshold(design, twins_dir, 0.0, pdk_root=pdk_root, size=size, layout=layout, seed=seed, offset=False,
                             span=OFFSET_SPAN, steps=int(round(OFFSET_SPAN / 2.5e-3)) + 1)
        except ValueError:
            return None

    with ThreadPoolExecutor(max(1, sc.jobs())) as pool:
        got = list(pool.map(one, range(1001, 1001 + draws)))
    v = np.array([x for x in got if x is not None])
    if len(v) < 8:
        raise ValueError("the offsets were not found (%d of %d draws gave one)" % (len(v), draws))
    return dict(mean=float(v.mean()), sigma=float(v.std(ddof=1)), worst=float(np.max(np.abs(v))),
                draws=int(len(v)), lost=int(draws - len(v)))


# ---------------------------------------------------------------- the lane

def _ramps(events, v0, edge):
    pts, v = ["0 %.6g" % v0], v0
    for t, level in events:
        pts.append("%s %.6g %s %.6g" % (ngspice.at(t), v, ngspice.at(t + edge), level))
        v = level
    return "pwl(" + " ".join(pts) + ")"


class Lane:
    """The decision path of a lane as a deck for ngspice: the line, the four
    integrators' twins with their expected waveforms from ideal sources, and
    the decision circuit, on the timing the design has where its loops
    lock.  The alignment loops, the generators of the expected waveforms and
    the timing generator are not in it: what they would give is given."""

    def __init__(self, design, ip_dir, name, bits=BITS, driver=None, c_load=0.0, pdk_root=None):
        self.design, self.s = design, design.spec
        self.ip_dir, self.name, self.pdk_root = ip_dir, name, pdk_root
        s, d = self.s, design
        self.bits = drv_sg13g2.stream(bits)
        self.t0 = 4.0 * d.ui
        # The window of symbol n begins this long after the data's edge.
        self.lock = d.tau + round(d.report["lock_offset"] / d.dt) * d.dt
        self.late = 0.0
        self.driver = None
        if driver:
            with open(driver) as f:
                self.driver = json.load(f)
            self.late = round(self.driver["measured"]["delay"] / d.dt) * d.dt
        rec = os.path.join(ip_dir, "twins", "%s_dint_%s.json" % (name, PROCESS))
        if not os.path.isfile(rec):
            raise ValueError("the lane is run with the integrator's twin: build it first (pgrin twin %s dint)"
                             % ip_dir)
        with open(rec) as f:
            self.dint = json.load(f)
        # The comparators' inputs are part of what an integrator integrates on.
        self.c_int = max(dint_sg13g2.C_MIN, self.dint["size"]["c_int"] - c_load)
        self.c_load = c_load

    def window(self, n):
        return self.t0 + n * self.design.ui + self.lock + self.late

    def strobe(self, n, at):
        """When the comparators of symbol n are told to decide: `at` seconds
        after its integrators stop."""
        s = self.s
        return self.window(n) + (s.ticks - s.hold_ticks) * self.design.tick + at

    def template(self, ctx, sym):
        """The expected waveform of a matcher as a source: its levels in
        turn, a control ramp from one to the next, skewed as its class is,
        its amplitude where the gain loop locks and dithered symbol by symbol."""
        s, d = self.s, self.design
        lv = np.asarray(d.levels[(ctx, sym)], dtype=float)
        k, per = s.steps, d.ui / s.steps
        skew = {"late": 1, "early": -1, "nom": 0}[timing_class(s.history, ctx, sym)] * s.skew_ticks * d.tick
        w0, g, eps = self.window(0), d.report["gain_lock"], s.gain_dither
        n_sym = len(self.bits)

        def value(t):
            n = int(math.floor((t - w0) / d.ui + 1e-9))
            i = int(math.floor((t - w0 - skew) / per + 1e-9)) % k
            return g * (1.0 + eps * (1 if n % 2 == 0 else -1)) * lv[i]

        fs = set()
        m = int(math.floor((0.0 - w0 - skew) / per)) + 1
        while w0 + skew + m * per < self.window(n_sym + 2):
            fs.add(int(round((w0 + skew + m * per) * 1e15)))
            m += 1
        for n in range(-int(w0 / d.ui) - 1, n_sym + 3):
            if self.window(n) > 0:
                fs.add(int(round(self.window(n) * 1e15)))
        events = [(f * 1e-15, value(f * 1e-15 + 1e-15)) for f in sorted(fs) if f > 0]
        return _ramps(events, value(1e-15), d.t_ctl)

    def deck(self, sub, twin_text, at, vdd=None):
        """The deck's lines.  `at`: the strobe, seconds after the integrators stop."""
        s, d = self.s, self.design
        vdd = s.vdd if vdd is None else vdd
        bits, n_sym = self.bits, len(self.bits)
        out = ['.include "%s"' % sc.library_files(self.pdk_root)[0], twin_text,
               "vdd vdd 0 %.6g" % vdd]
        # the line: from the driver's twin, or from the block as the engine has it
        if self.driver:
            out += [drv_sg13g2.netlist("drv", self.driver["size"], s.swing, dialect="ngspice"),
                    "vdat dat0 0 " + drv_sg13g2._edges(bits, d.ui, self.t0, 0.0, s.vdd, d.t_ctl),
                    "rdat dat0 dat %g" % drv_sg13g2.CTL_R, "xdrv dat pad drv"]
        else:
            out += drv_sg13g2.block(d, bits, self.t0, "pad", "z")
        out += drv_sg13g2.line(d, "pad", "rx", "w")
        # reset, integrate and hold, as the timing generator would give them
        rst, en = [], []
        for n in range(-int(self.window(0) / d.ui) - 1, n_sym + 2):
            w0 = self.window(n)
            if w0 <= 0:
                continue
            rst += [(w0, s.vdd), (w0 + s.reset_ticks * d.tick, 0.0)]
            en += [(w0 + s.reset_ticks * d.tick, s.vdd), (w0 + (s.ticks - s.hold_ticks) * d.tick, 0.0)]
        out += ["vrst rst0 0 " + _ramps(rst, 0.0, d.t_ctl), "rrst rst0 rst %g" % CTL_R,
                "ven en0 0 " + _ramps(en, 0.0, d.t_ctl), "ren en0 en %g" % CTL_R]
        size = dict(self.dint["size"], c_int=self.c_int)
        out.append(dint_sg13g2.netlist("dint", size, dialect="ngspice"))
        nodes = []
        for k in d.contexts:
            for a in (0, 1):
                x = "%d%d" % (k, a)
                out += ["ve%s e%s 0 %s" % (x, x, self.template(k, a)), "xi%s rx e%s en rst d%s dint" % (x, x, x)]
                nodes.append("d" + x)
        # the two phases of the comparators' clock: hck rises at the strobe of even symbols
        first = -int(self.window(0) / d.ui) - 1
        ev = [(self.strobe(n, at), vdd if n % 2 == 0 else 0.0) for n in range(first, n_sym + 4)
              if self.strobe(n, at) > 0]
        v0 = 0.0 if ev[0][1] > 0 else vdd
        out += ["vhck hck0 0 " + _ramps(ev, v0, d.tick), "rhck hck0 hck %g" % CTL_R,
                "vhckb hckb0 0 " + _ramps([(t, vdd - v) for t, v in ev], vdd - v0, d.tick),
                "rhckb hckb0 hckb %g" % CTL_R,
                "xdec %s hck hckb be bo ue uo vdd 0 %s" % (" ".join(nodes), sub)]
        out += ["c%s %s 0 %.6g" % (x, x, sc.OUT_LOAD) for x in ("be", "bo", "ue", "uo")]
        return out

    def run(self, sub, twin_text, at, twins_dir, corner="typical", q_v=None):
        """Simulate; returns dict(wrong: bits decided wrong, counted,
        margin: the least and the median difference at the comparators,
        tagged and expected: decisions tagged and those whose difference is
        under the threshold, tags_wrong, power of the decision circuit,
        arrive: seconds from the strobe to the comparators' clock).  q_v:
        the threshold the twin was written with, if not the block's."""
        s, d = self.s, self.design
        lib, vf, temp = CORNERS[corner]
        vdd = vf * s.vdd
        bits, n_sym = self.bits, len(self.bits)
        nodes = ["d%d%d" % (k, a) for k in d.contexts for a in (0, 1)]
        sig = ["v(be)", "v(bo)", "v(ue)", "v(uo)", "i(vdd)", "v(xdec.cb)"] + ["v(%s)" % x for x in nodes]
        t_end = self.strobe(n_sym - 1, at) + 4.0 * d.ui
        got = ngspice.batch("\n".join(self.deck(sub, twin_text, at, vdd)),
                            "tran %.6g %.6g\nwrdata w.txt %s\n" % (d.ui / 500.0, t_end, " ".join(sig)),
                            os.path.join(twins_dir, "ngspice-osdi"), self.pdk_root, corner=lib, temp=temp,
                            save=sig)["w"]
        t = got[:, 0]
        col = {name: got[:, 2 * i + 1] for i, name in enumerate(sig)}
        q_v = design_vq(d) if q_v is None else q_v
        wrong, tags_wrong, tagged, expected, margins = 0, 0, 0, 0, []
        counted = range(SKIP, n_sym - 4)
        for n in counted:
            # A bit is on its set's flip-flop two symbols after its strobe, for two symbols.
            when = self.strobe(n + 2, at) + 1.5 * d.ui
            par = "e" if n % 2 == 0 else "o"
            b = int(np.interp(when, t, col["v(b%s)" % par]) > vdd / 2.0)
            u = int(np.interp(when, t, col["v(u%s)" % par]) > vdd / 2.0)
            k = bits[n - 1] if s.history else 0
            look = self.strobe(n, 0.0) + 0.5 * d.tick           # in the hold, before the comparators kick
            diff = float(np.interp(look, t, col["v(d%d0)" % k]) - np.interp(look, t, col["v(d%d1)" % k]))
            margins.append(diff if bits[n] else -diff)
            wrong += int(b != bits[n])
            want = int(abs(diff) < q_v)
            tagged += u
            expected += want
            # near the threshold either answer is right
            tags_wrong += int(u != want and abs(abs(diff) - q_v) > 0.4 * q_v)
        # when the buffered clock reaches the comparators, against the strobe
        n0 = SKIP + (SKIP % 2)
        cb = col["v(xdec.cb)"]
        # where the comparators' clock falls: a crossing, not the first moment it is low (a clock with
        # slow edges is still low from the phase before when this window opens)
        low = cb < vdd / 2.0
        i = np.nonzero((t[1:] > self.strobe(n0, at) - d.ui / 2.0) & (t[1:] < self.strobe(n0, at) + d.ui)
                       & low[1:] & ~low[:-1])[0] + 1
        sel = t > self.strobe(SKIP, at)
        return dict(at=at, wrong=wrong, counted=len(counted), margin=float(min(margins)),
                    margin_median=float(np.median(margins)), tagged=tagged, expected=expected,
                    tags_wrong=tags_wrong,
                    power=float(-area_under(col["i(vdd)"][sel], t[sel]) / (t[sel][-1] - t[sel][0]) * vdd),
                    arrive=float(t[i[0]] - self.strobe(n0, at)) if len(i) else None)


def design_vq(design):
    """Volts between two integrators' outputs under which a decision is
    tagged: the block's (v_q), which the offset comparators' reference is
    set for."""
    return design.blocks["qor"]["v_q"]


def strobes(design):
    """The strobe positions a lane is tried at: seconds after the integrators
    stop, a tick apart.  All are before they stop: the clock buffers take
    several ticks, and the last of these reaches the comparators after the
    integrators have been emptied."""
    tick = design.tick
    return [k * tick for k in range(-17, -1)]


def alone(design, twins_dir, pdk_root=None, log=print, layout=None):
    """What a comparator on its own measures: dict.  layout: the circuits
    extracted from the two comparators laid out alone ({False: the plain
    one's text, True: the offset one's}), to measure in the twin's place."""
    s = design.spec
    meas = dict(v_q=design.blocks["qor"]["v_q"], v_margin=design.report["v_margin_min"])
    meas["corners"] = {}
    for corner in CORNERS:
        meas["corners"][corner] = resolution(design, twins_dir, corner, pdk_root=pdk_root, layout=layout)
    # A corner that is too slow at the rate: at three quarters of it.
    slow = meas["corners"]["slow"]
    if slow["least"] is None or slow["least"] > 0.025:
        meas["slow_at"] = 0.75 * s.rate
        meas["slow_there"] = resolution(design, twins_dir, "slow", period=2.0 / meas["slow_at"], pdk_root=pdk_root,
                                        layout=layout)
    vref, thr = reference(design, twins_dir, pdk_root, log=log, layout=layout)
    meas["vref"], meas["threshold"] = vref, thr
    base = baseline(design)
    wide = dict(span=max(0.1, 4.0 * vref), steps=49, pdk_root=pdk_root, layout=layout)
    meas["threshold_levels"] = {"lower": threshold(design, twins_dir, vref, level=base - LEVEL_STEP, **wide),
                                "higher": threshold(design, twins_dir, vref, level=base + LEVEL_STEP, **wide)}
    meas["threshold_corners"] = {c: threshold(design, twins_dir, vref, corner=c, **wide) for c in ("slow", "fast")}
    # What the comparator's own wiring does to a difference of nothing, its transistors without error:
    # a layout's two halves are not wired alike.
    try:
        meas["own_offset"] = threshold(design, twins_dir, 0.0, pdk_root=pdk_root, offset=False, span=0.02,
                                       steps=41, layout=layout)
    except ValueError:
        meas["own_offset"] = None
    meas["c_in"] = input_capacitance(design, twins_dir, pdk_root, layout=layout)
    try:
        meas["noise"] = noise_estimate(design, twins_dir, pdk_root, layout=layout)
    except ValueError as e:
        meas["noise"] = None
        log("  no estimate of the noise: %s" % str(e).splitlines()[0])
    log("  its offset over %d draws of its transistors' errors" % DRAWS)
    try:
        meas["offset"] = offsets(design, twins_dir, pdk_root=pdk_root, layout=layout)
    except ValueError as e:
        meas["offset"] = None
        log("  %s" % str(e).splitlines()[0])
    return meas


def block_capacitance(design, twins_dir, sub, text, pdk_root=None):
    """Farads the decision circuit `sub` of `text` puts on an integrator's
    output while its comparators wait: the largest of its inputs', each
    moved alone.  For a circuit extracted from a layout, where the wires to
    the comparators are part of it."""
    s = design.spec
    f, base = 1e9, baseline(design)
    nodes = ["d%d%d" % (k, a) for k in design.contexts for a in (0, 1)]
    deck = ['.include "%s"' % sc.library_files(pdk_root)[0], text, "vdd vdd 0 %.6g" % s.vdd,
            "vhck hck 0 %.6g" % s.vdd, "vhckb hckb 0 %.6g" % s.vdd]
    deck += ["v%s %s 0 dc %.6g ac 0" % (x, x, base) for x in nodes]
    deck.append("xdec %s hck hckb be bo ue uo vdd 0 %s" % (" ".join(nodes), sub))
    ctl = "".join("alter v%s ac=1\nac lin 1 %g %g\nwrdata %s.txt i(v%s)\nalter v%s ac=0\n" % (x, f, f, x, x, x)
                  for x in nodes)
    got = ngspice.batch("\n".join(deck), ctl, os.path.join(twins_dir, "ngspice-osdi"), pdk_root)
    return max(float(abs(got[x][0, 2]) / (2.0 * math.pi * f)) for x in nodes)


def lane_runs(design, ip_dir, name, sub, text, with_reference, c_load, comparators, pdk_root=None, log=print,
              what="twin"):
    """The lane at every strobe position, and once more with every decision
    tagged: dict, or raises ValueError where the lane cannot be run.
    with_reference(v): the decision circuit's text with the offset
    comparators' reference at v."""
    twins_dir = os.path.join(ip_dir, "twins")
    drv = os.path.join(twins_dir, "%s_drv_%s.json" % (name, PROCESS))
    lane = Lane(design, ip_dir, name, driver=drv if os.path.isfile(drv) else None, c_load=c_load, pdk_root=pdk_root)
    log("  the lane: line (%s), four integrators, %d comparators and the selection%s, at %d strobe positions"
        % ("from the driver's twin" if lane.driver else "from the behavioral driver", comparators,
           "" if what == "twin" else " as extracted from their layout", len(strobes(design))))
    with ThreadPoolExecutor(max(1, sc.jobs())) as pool:
        runs = list(pool.map(lambda at: _try(lambda: lane.run(sub, text, at, twins_dir), at), strobes(design)))
    out = dict(runs=runs, driver="twin" if lane.driver else "block", c_int=lane.c_int, c_load=c_load,
               bits=len(lane.bits), late=lane.late)
    # The tags once more, where they have something to say: with the
    # reference well above any difference every decision is tagged.
    ok = sorted((r for r in runs if good(r)), key=lambda r: r["at"])
    if ok:
        mid = ok[len(ok) // 2]
        high = 2.0 * mid["margin_median"]
        out["all_tagged"] = _try(lambda: lane.run(sub, with_reference(high), mid["at"], twins_dir, q_v=high), mid["at"])
    return out


def build(ip_dir, name, design, pdk_root=None, log=print, layout=False, run=True):
    """Write and characterize the twin for one IP.

    layout: also lay it out (row_layout.py: OpenROAD and layopt) and measure
    the circuits extracted from the layout.  Without it, a layout made
    before of the same comparators is kept, and measured again.
    run: False writes the twin, and its layout if asked for, and runs
    nothing (the offset comparators' reference, which is found by running
    one, is then written as the threshold wanted).
    """
    if run and not ngspice.available():
        raise ValueError("the comparators' twin is measured on ngspice with the PDK's library: ngspice and "
                         "openvaf-r are needed (--no-run writes it without running it)")
    twins_dir = os.path.join(ip_dir, "twins")
    os.makedirs(twins_dir, exist_ok=True)
    path, sub = twin_paths(ip_dir, name, "cmp", PROCESS)
    pins = sc.cell_pins(pdk_root)
    v_q = design.blocks["qor"]["v_q"]
    of = dict(size=SIZE, contexts=len(design.contexts))
    before, drawn = {}, None
    if os.path.isfile(os.path.join(twins_dir, sub + ".json")):
        with open(os.path.join(twins_dir, sub + ".json")) as f:
            before = json.load(f)
    if layout:
        if not row_layout.available():
            raise ValueError("a layout needs openroad on PATH and layopt (set PGRIN_LAYOPT to the directory "
                             "that holds the package)")
        log("%s: its layout" % sub)
        drawn = dict(layout_(twins_dir, sub, design, pins, v_q, pdk_root, log), of=of, measured=None)
    elif before.get("layout") and before["layout"].get("of") == of and all(
            os.path.isfile(os.path.join(twins_dir, before["layout"][k]["file"])) for k in ("decision", "c", "q")):
        drawn = dict(before["layout"], measured=None)
    count, comparators = decision(sub, design, pins, v_q)[1:]
    areas = sc.cell_areas(pdk_root)
    record = dict(block="cmp", process=PROCESS, subckt=sub, file=os.path.basename(path), cells=count,
                  cell_area=sum(areas[c] * k for c, k in count.items()), measured=None, layout=drawn)

    def write(vref):
        note = ("* For '%s': the offset comparators' reference is %s, for a threshold of %s.\n"
                % (name, eng(vref, "V"), eng(v_q, "V")))
        text = netlist(sub, design, pins, vref, note)[0]
        with open(path, "w") as f:
            f.write(text)
        return text

    if run:
        log("%s: a comparator on its own" % sub)
        meas = alone(design, twins_dir, pdk_root, log)
        text = write(meas["vref"])
        meas["comparators"] = comparators
        # the lane: every strobe position, with the comparators' inputs taken off the integrators' capacitors;
        # an integrator's output has an input of every comparator of its earlier symbol
        meas["lane"] = None
        try:
            meas["lane"] = lane_runs(design, ip_dir, name, sub, text, lambda v: netlist(sub, design, pins, v)[0],
                                     (comparators // len(design.contexts)) * meas["c_in"], comparators, pdk_root, log)
        except ValueError as e:
            log("  the lane was not run: %s" % str(e).splitlines()[0])
        meas["cover"] = None
        if cells.available(pdk_root):
            try:
                meas["cover"] = cover(sub, comparators, count, pdk_root)
            except ValueError as e:
                log("  the devices were not drawn: %s" % str(e).splitlines()[0])
        record["measured"] = meas
        if drawn:
            log("%s: a comparator on its own, as extracted from its layout" % sub)
            decks = {}
            for key in ("decision", "c", "q"):
                with open(os.path.join(twins_dir, drawn[key]["file"])) as f:
                    decks[key] = f.read()
            got = alone(design, twins_dir, pdk_root, log, layout={False: decks["c"], True: decks["q"]})
            got["comparators"] = comparators

            def with_reference(v):
                out, n = re.subn(r"^vq rq vss \S+$", "vq rq vss %.6g" % v, decks["decision"], flags=re.M)
                if n != 1:
                    raise ValueError("the layout's circuit has no reference")
                return out

            got["lane"] = None
            try:
                load_ = block_capacitance(design, twins_dir, drawn["decision"]["subckt"], decks["decision"], pdk_root)
                got["lane"] = lane_runs(design, ip_dir, name, drawn["decision"]["subckt"], with_reference(got["vref"]),
                                        with_reference, load_, comparators, pdk_root, log, what="layout")
            except ValueError as e:
                log("  the lane was not run: %s" % str(e).splitlines()[0])
            drawn["measured"] = got
    else:
        write(v_q)
    with open(os.path.join(twins_dir, sub + ".json"), "w") as f:
        json.dump(record, f, indent=1)
        f.write("\n")
    return record


def _try(run, at):
    try:
        return run()
    except ValueError as e:
        return dict(at=at, failed=str(e).splitlines()[0])


def good(run, tags=True):
    """True for a run of the lane whose bits are all right (and, with
    `tags`, its tags)."""
    return ("failed" not in run and run["wrong"] == 0 and run["counted"] > 0
            and (not tags or run["tags_wrong"] == 0))


def span(runs, tags=True):
    """(first, last) strobe position, in seconds at the comparators (the
    clock buffers' delay added), of the longest unbroken row of good runs;
    None if there is none."""
    best, cur = None, None
    for r in sorted(runs, key=lambda r: r["at"]):
        if good(r, tags) and r.get("arrive") is not None:
            cur = (cur[0], r) if cur else (r, r)
            if best is None or cur[1]["at"] - cur[0]["at"] > best[1]["at"] - best[0]["at"]:
                best = cur
        else:
            cur = None
    return (best[0]["at"] + best[0]["arrive"], best[1]["at"] + best[1]["arrive"]) if best else None


def _report(m, record, design, laid=False):
    """The lines of one set of measurements: the twin's, or with `laid` those
    of the circuits extracted from its layout."""
    s = design.spec
    typ = m["corners"]["typical"]
    mv = lambda v: "none" if v is None else eng(v, "V")
    lines = [
        "  a comparator      decides differences of %s and more within its half of the clock (%s);" % (
            mv(typ["least"]), eng(design.ui, "s")),
        "                    its verdict is out %s after its clock for 100 mV; %s at %s" % (
            eng(typ["delay"], "s") if typ["delay"] else "never", eng(typ["power"], "W"), eng(s.rate / 2.0, "Hz")),
        "  first stage       gain %.2f when the second takes over, %s after the clock" % (
            typ["gain"], eng(typ["t_first"], "s")),
    ]
    for corner in ("slow", "fast"):
        c = m["corners"].get(corner)
        if c:
            lines.append("  %-17s %s and more, %s for 100 mV%s" % (
                corner + " corner", mv(c["least"]), eng(c["delay"], "s") if c["delay"] else "no verdict",
                "; at %s: %s and more" % (eng(m["slow_at"], "b/s"), mv(m["slow_there"]["least"]))
                if corner == "slow" and "slow_at" in m else ""))
    lines += [
        "  tagging           threshold %s for a reference of %s (the block: %s);" % (
            mv(m["threshold"]), eng(m["vref"], "V"), eng(m["v_q"], "V")),
        "                    %s with the inputs %s lower and %s with them higher; %s slow, %s fast" % (
            mv(m["threshold_levels"].get("lower")), eng(LEVEL_STEP, "V"), mv(m["threshold_levels"].get("higher")),
            mv(m["threshold_corners"].get("slow")), mv(m["threshold_corners"].get("fast"))),
        "  an input          %s on an integrator's output while the comparator waits" % eng(m["c_in"], "F"),
    ]
    if m.get("own_offset") is not None:
        lines.append("  its own offset    %s with no error in its transistors: its two halves' %s"
                     % (eng(m["own_offset"], "V"), "wiring" if laid else "difference"))
    if m.get("offset"):
        o = m["offset"]
        lines.append("  offset            %s rms over %d comparators drawn from the PDK's mismatch models "
                     "(mean %s, largest %s)" % (eng(o["sigma"], "V"), o["draws"], eng(o["mean"], "V"),
                                                eng(o["worst"], "V")))
    else:
        lines.append("  offset            not found")
    if m.get("noise"):
        z = m["noise"]
        lines.append("  noise             about %s rms at its input, worked out from the first stage (%s on each "
                     % (eng(z["total"], "V"), eng(z["c_stage"], "F")))
        lines.append("                    output): not simulated.  The design's model has %s" % eng(z["model"], "V"))
    lane = m.get("lane")
    if lane:
        runs = lane["runs"]
        both, bits = span(runs), span(runs, tags=False)
        ok = [r for r in runs if good(r)]
        lines.append("  in the lane       line %s, integrators' twins with %s capacitors (the comparators' inputs"
                     % ("from the driver's twin" if lane["driver"] == "twin" else "from the behavioral driver",
                        eng(lane["c_int"], "F")))
        lines.append("                    %sare %s of each output)" % ("and the wires to them " if laid else "",
                                                                    eng(lane["c_load"], "F")))
        if both:
            r = ok[len(ok) // 2]
            lines.append("  strobe            every bit and tag right with the comparators' clock from %s to %s"
                         % (eng(both[0], "s"), eng(both[1], "s")))
            lines.append("                    after the integrators stop (%d bits a run); the bits alone to %s"
                         % (r["counted"], eng(bits[1], "s") if bits else "?"))
            lines.append("  there             least difference at the comparators %s (median %s); %d tagged, %d expected"
                         % (eng(r["margin"], "V"), eng(r["margin_median"], "V"), r["tagged"], r["expected"]))
            lines.append("  power             %s for the comparators, selection and clock buffers at %s"
                         % (eng(r["power"], "W"), eng(s.rate, "b/s")))
            every = lane.get("all_tagged")
            if every and "failed" not in every:
                lines.append("  tags              with the reference at twice that difference %d of %d decisions are "
                             "tagged, %d bits wrong" % (every["tagged"], every["counted"], every["wrong"]))
        else:
            lines.append("  strobe            no position at which every bit and tag is right%s" % (
                "; the bits alone from %s to %s" % (eng(bits[0], "s"), eng(bits[1], "s")) if bits else ""))
    else:
        lines.append("  in the lane       not run (that takes the integrator's twin: pgrin twin DIR dint)")
    return lines


def summary(record, design):
    """The twin's record as text."""
    m, lay = record["measured"], record.get("layout")
    lines = ["%s" % record["subckt"],
             "  what it is        %d comparators in two sets that take alternate symbols; %s" % (
                 3 * 2 * len(design.contexts),
                 ", ".join("%d %s" % (k, c.replace("sg13g2_", "")) for c, k in sorted(record["cells"].items())))]
    if m:
        lines += _report(m, record, design)
        if m.get("cover"):
            c = m["cover"]
            lines.append("  covers            %.0f um^2: the comparators' transistors as the PDK's cell generators draw"
                         % (1e12 * c["total"]))
            lines.append("                    them (%.0f) and the standard cells (%.0f)%s"
                         % (1e12 * c["kinds"].get("transistors", 0.0), 1e12 * c["kinds"].get("cells", 0.0),
                            "" if lay else ": no layout, which will be larger"))
        else:
            lines.append("  covers            the standard cells %.0f um^2; the comparators' transistors not drawn "
                         "(that needs klayout)" % (1e12 * record["cell_area"]))
    else:
        lines.append("  not run           pgrin twin DIR cmp makes the runs")
    if lay:
        d, x = lay["decision"], lay["decision"]["extracted"]
        clean = {True: "clean", False: "VIOLATED", None: "not checked"}
        lines += [
            "  layout            %.1f x %.1f um of cells (%.0f um^2), %.0f um of wire; %d transistors of %d fingers," % (
                1e6 * d["core"][0], 1e6 * d["core"][1], 1e12 * d["core"][0] * d["core"][1],
                1e6 * (d["wire_length"] or 0), x["transistors"], x["fingers"]),
            "                    %s the twin's; design rules %s; a comparator alone %.1f x %.1f um" % (
                "the same as" if x["matches"] else "NOT the same as", clean[d["stream"]["drc_clean"]],
                1e6 * lay["q"]["core"][0], 1e6 * lay["q"]["core"][1])]
        if lay.get("measured"):
            lines.append("  from the layout")
            lines += _report(lay["measured"], record, design, laid=True)
    return "\n".join(lines)
