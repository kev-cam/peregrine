# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The comparators of a lane, and the selection among them, on IHP SG13G2
(1.2 V CMOS).

What they compare is two integrators' outputs, which sit within a tenth of a
volt of ground and are held for a few ticks only.  So a comparator is clocked,
and its inputs are PMOS.

A comparator.  First stage: a PMOS pair under a clocked tail.  Its two
outputs are held at ground between decisions and rise, once the clock comes,
each at the rate its input sets.  Second stage: two cross-coupled inverters
standing on two NMOS that the first stage's outputs turn on.  Its outputs
start at the supply; the one whose side rose first falls, and the other is
restored.  Each output goes through an inverter of its own and that through
another: while the comparator has a verdict, one side's two stand the other
way.  They switch the verdict onto two wires, a bit and its opposite, through
a transistor above and one below that let it; what is on the wires does not
load the second stage on one side more than the other.

The comparators that say a decision is not to be trusted compare against a
small difference instead of none.  They have a second PMOS pair beside the
first, on a reference voltage and ground.

Two sets.  A comparator of this process does not decide and empty itself
again within a symbol at the rates the integrators run at.  There are two
sets of comparators, clocked on the two phases of a clock at half the symbol
rate, which take alternate symbols.

Selection.  With one earlier symbol in the templates there are comparators
for each value of that symbol, and the bit is the verdict of those the bit
before selects.  The two comparators of a set that differ in the earlier
symbol share their two wires, which two weak inverters keep between verdicts
(keeper()), and one of the two is let onto them: the one the other set's bit
selects.  That bit is on the other set's two wires, and an inverter on each
gives it, both ways, to the comparators.  Nothing else is between one set's
bit and the other set's choice: no multiplexer and no flip-flop, which in
this library take longer than a symbol.  The comparators that tag are
selected the same way, and a gate makes the tag of their two pairs of
wires.  A flip-flop takes each set's bit and its tag as the set's next
decision begins: the bit's a buffer after that, and the tag's, which comes
through the gate, two.  They leave as two streams at half the rate, even
symbols and odd, each a little more than two symbols after its symbol's
strobe.  The inverters, gates, flip-flops and buffers are the PDK's standard
cells; a comparator and a keeper are cells of their own.

Trim.  A comparator's transistors are small, and what they differ by is an
offset of tens of millivolts.  Each comparator has four NMOS that are
capacitors on the two nodes under its second stage's outputs while a bit is
low and next to none while it is high, two on each side, their effects as
4 and 2 on one and 5 and 1 on the other: thirteen thresholds a step apart,
six either way from the code that has every bit high.  At that code nothing
is switched in and a comparator without error has no offset, whatever its
memory cells are: a comparator that needs no trim carries none.  The
bits are kept beside the comparator, in a cell of six transistors each, as a
static memory keeps one, and are written from four data lines by a line of
the comparator's own.  A capacitor's other plate is on the supply only
through its bit's cell, and does less than one tied there would (a tenth
less, the longest): the benches of a comparator alone hold its bits by
cells too, as the block does.  What finds a comparator's code is not built:
a calibration is given nothing between the inputs and tries the codes in
the order of their thresholds until the verdict changes (calibrate()), and
that is done here for comparators whose transistors' errors are drawn from
the PDK's mismatch models.  The capacitors are a ratio of capacitances where
the offset is a voltage, so what a code takes off changes with the supply
and the temperature: drift() says by how much.  A comparator with the second
pair has half the gain in its first stage, so the same capacitor moves its
threshold more than twice as far: its trim's transistors are smaller, and
its steps are still the larger.

Three benches on ngspice with the PDK's library: a comparator alone; the
decision path of a lane, from the line to the bits (Lane); and the decision
circuit on differences given by sources so that the two earlier symbols'
comparators give opposite verdicts (selection()).  In a lane they seldom
do, and a lane's run does not put the selection to the test.  A comparator
alone is run with tolerances a hundred times tighter than ngspice's own, and
again with looser ones where ngspice gives up on those (TOLERANCES): the
circuits from the layouts, their transistors' errors drawn, mostly need the
second.  The other two benches are of thousands of nodes from a layout, and
are solved with KLU where ngspice has it (ngspice.batch(large=True)).

Layout (build(layout=True); rows.py and row_layout.py).  A comparator is one
cell of transistor strips in a standard cells' row, and every net in it is
drawn in the cell by hand: its two sides by the same lines, each the image
of the other about the input pair, so that what an extractor finds on a
first-stage output, on the node above it and on the second stage's output is
the same on both sides (the trim's transistors, two at each end, differ in
their gates' lengths and in nothing else that is drawn).  A router is left the
inputs, the clock, the enables, the two wires, the reference and the trim's
bits; the bits' cells it wires whole.  The comparators on one pair of
integrators stand over one another, their inputs in a column; the two
columns face each other, with the keepers and the standard cells between
them and each comparator's bits at its outer end; one comparator of each
kind is also laid out alone.  The same
measurements are made on the circuits extracted from the layouts as on the
twin.  The README says what was measured.
"""

import json
import math
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from ..engine import K_B, timing_class
from ..pdk import sg13g2
from ..spec import eng
from . import cells, dint_sg13g2, drv_sg13g2, ngspice, pdk_lvs, row_layout, rows, twin_paths
from . import stdcell_sg13g2 as sc
from .. import license_lines

PROCESS = "sg13g2"

# A comparator's transistors, by what they do: widths in m, all at the
# shortest gate.
SIZE = dict(
    w_in=1e-6,                # the input pair (and the second pair of an offset comparator)
    w_tail=3e-6,              # the clocked tail of the first stage
    w_empty=1e-6,             # empties a first-stage output to ground
    w_on=2e-6,                # second stage: the NMOS a first-stage output turns on
    w_n=2e-6, w_p=1e-6,       # second stage: the cross-coupled inverters
    w_pre=1.5e-6,             # second stage: brings an output back to the supply
    w_mid=0.75e-6,            # and the node under it
    w_ck_p=1.5e-6, w_ck_n=1e-6,       # the comparator's own inverter of its clock
    # the inverter after each output of the second stage, and the one after that: each is wider on
    # the side that makes the edge a verdict is (the first one's output rises, the second one's falls)
    w_buf_p=1.1e-6, w_buf_n=0.3e-6,
    w_inv_p=0.6e-6, w_inv_n=0.6e-6,
    w_set_p=2e-6, w_set_n=0.74e-6,    # what a verdict switches onto the set's two wires
    w_sel_p=2e-6, w_sel_n=1.48e-6,    # and what lets it: on in the comparator the bit before selects
)
# Fingers a layout wants otherwise than as few as fit: the tail in four, two each side of the pair.
FINGERS = dict(t=4)
# What keeps a set's two wires between verdicts: two weak inverters, weak by their length (the
# narrowest transistor drawn is 0.3 um).
KEEP = dict(w_p=0.3e-6, w_n=0.3e-6, l_p=0.26e-6, l_n=0.52e-6)
# The trim of a comparator's offset: NMOS that are capacitors on the two nodes under the second
# stage's outputs (xa, xb) while their source and drain are low, and next to none while they are
# high.  Four, each switched by a bit, two on each side.  What one does goes with its gate's
# length, and the lengths are chosen for effects as 5 and 1 on one side and 4 and 2 on the other:
# the sixteen codes then give thirteen thresholds a step apart, six either way from the code that
# has every bit high.  That one, at which nothing is switched in, is where a comparator without
# error has no offset, and it is there whatever the memory cells are: a comparator that needs no
# trim carries none of its capacitance but what the transistors are when they are none.  (With one more on each side that was always a capacitor the codes could all be
# used, sixteen thresholds: but then the code of no offset has capacitors on both sides, each
# held by a memory cell, and where it is moves with the cell.)  Bit k high: no capacitor.
TRIM_W = 0.3e-6
TRIM = (("b", 0.86e-6), ("a", 0.68e-6), ("a", 0.36e-6), ("b", 0.21e-6))        # bit 3 ... bit 0: side, gate length
# The comparator with the second pair has smaller ones: its first stage has half the gain, and what
# is on its second stage counts nearly two and a half times.  Its offset is larger too, and so
# are its trim's steps.
TRIM_Q = (("b", 0.58e-6), ("a", 0.47e-6), ("a", 0.27e-6), ("b", 0.17e-6))
TRIM_BITS = len(TRIM)
TRIM_ZERO = (1 << TRIM_BITS) - 1      # the code at which the twin's comparator has no offset of its own: every bit high
# A bit of that code is kept as a static memory keeps one: two inverters, each the other's input,
# whose PMOS are weak by their length, and an NMOS from each side to a data line and its opposite.
BIT = dict(w_n=0.3e-6, w_p=0.3e-6, l_p=0.26e-6)
NOT = "sg13g2_inv_1"          # gives a data line's opposite to the bits
NOR2B = "sg13g2_nor2b_1"
SEL = "sg13g2_inv_2"          # gives a set's bit, each way, to the other set's comparators
TIE_LOW = "sg13g2_tielo"
CLOCK = "sg13g2_buf_8"        # drives a set's comparators
# Between a set's clock and its flip-flops': the bit's takes the wires the first one later, the tag's,
# whose gate takes its time too, all of them later.
TAKE_LATER = ("sg13g2_buf_1", "sg13g2_buf_1")
CTL_R = 20.0                  # ohm, source resistance of a control signal, as in the link's harness
BITS = 72                     # symbols of a run of the lane
SKIP = 8                      # of them, before bits are counted
READ_AFTER = 125e-12          # s: a set's flip-flop still has its bit this long after its next clock
FAST_TICK = 15.625e-12        # s: a tick of 4 Gb/s, the slowest link whose benches go by ticks alone
DRAWS = 48                    # comparators drawn for the spread of the offset
OFFSET_SPAN = 0.16            # V, the differences an offset is looked for over, about none
LEVEL_STEP = 0.03             # V, how far the inputs' level is moved to see what a threshold does
# How far before the integrators stop the strobe is tried, in ticks: the clock
# buffers' delay comes on top.
CORNERS = sc.CORNERS

area_under = getattr(np, "trapezoid", None) or np.trapz


def read_after(ui):
    """Seconds after a set's flip-flops are clocked again at which a bench
    reads the bit they had: it is there until the clock has come through its
    buffer, the cells that take it later and the flip-flop, which is longer
    than READ_AFTER at every corner; half a symbol where that is less (a
    fast link, whose bit is not yet there half a symbol after the clock
    before)."""
    return min(0.5 * ui, READ_AFTER)


def comparator(sub, offset=False, size=None):
    """One comparator as a subckt of the PDK's transistors.

    Ports: p n ckb en enb q qn, the trim's bits t3 ... t0, vdd vss, and rp rn
    before vdd with `offset`.  It decides while ckb is low, and has its
    verdict from then until it has been emptied again.  While en is high and
    enb low the verdict goes onto q and qn, which it otherwise leaves alone:
    q high and qn low when p is above n (with `offset`: above n by more than
    V(rn) - V(rp)).  Nothing in it keeps them: what does is outside
    (keeper()).  The bits move its threshold (TRIM): they are static."""
    z = dict(SIZE, **(size or {}))
    bits = " ".join("t%d" % k for k in range(TRIM_BITS - 1, -1, -1))
    lines = [".subckt %s p n ckb en enb q qn %s %svdd vss" % (sub, bits, "rp rn " if offset else "")]

    def mos(name, kind, d, g, s_, w, l=0.13e-6):
        # as wide as its fingers in the cells' rows are drawn
        ng, each = rows.fingers(w, kind, FINGERS.get(name))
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
    lines.append("* the trim: each a capacitor on xa or xb while its bit is low")
    for k, (side, l) in zip(range(TRIM_BITS - 1, -1, -1), TRIM_Q if offset else TRIM):
        mos("v%d" % k, "n", "t%d" % k, "x" + side, "t%d" % k, TRIM_W, l)
    lines.append("* each fallen output as a rising signal, and that as a falling one again")
    for side in "ab":
        mos("b%sp" % side, "p", "s" + side, "o" + side, "vdd", z["w_buf_p"])
        mos("b%sn" % side, "n", "s" + side, "o" + side, "vss", z["w_buf_n"])
        mos("c%sp" % side, "p", "n" + side, "s" + side, "vdd", z["w_inv_p"])
        mos("c%sn" % side, "n", "n" + side, "s" + side, "vss", z["w_inv_n"])
    lines.append("* the verdict onto the set's two wires, while this comparator is let onto them:")
    lines.append("* ob fallen (p above n) raises q and lowers qn, oa fallen the other way round")
    mos("hp", "p", "vp", "enb", "vdd", z["w_sel_p"])
    mos("fn", "n", "vn", "en", "vss", z["w_sel_n"])
    mos("sp", "p", "q", "nb", "vp", z["w_set_p"])
    mos("sn", "n", "q", "sa", "vn", z["w_set_n"])
    mos("tp", "p", "qn", "na", "vp", z["w_set_p"])
    mos("tn", "n", "qn", "sb", "vn", z["w_set_n"])
    lines.append(".ends")
    return "\n".join(lines)


def keeper(sub):
    """What keeps a set's two wires as the last verdict left them: two weak
    inverters, each the other's input.  Ports: q qn vdd vss.  Being one
    latch it has the two wires opposite, whatever they were at the start: on
    two keepers of one wire each, both wires low or both high would stay so
    (the comparators' selects would then all be on one way and off the other)."""
    k = KEEP
    lines = [".subckt %s q qn vdd vss" % sub]
    for a, b in (("q", "qn"), ("qn", "q")):
        lines.append("xk%sp %s %s vdd vdd sg13_lv_pmos w=%.6g l=%.6g ng=1 m=1" % (a, a, b, k["w_p"], k["l_p"]))
        lines.append("xk%sn %s %s vss vss sg13_lv_nmos w=%.6g l=%.6g ng=1 m=1" % (a, a, b, k["w_n"], k["l_n"]))
    lines.append(".ends")
    return "\n".join(lines)


def bit_cell(sub):
    """A bit of a comparator's trim.  Ports: d dn w q vdd vss.  While w is
    high q takes d, which has to have its opposite on dn; it keeps it after.
    q is the side a strong transistor holds low: what a comparator's nodes
    put on it through the trim's capacitor is gone at once."""
    b = BIT
    lines = [".subckt %s d dn w q vdd vss" % sub]
    for a, o in (("q", "qn"), ("qn", "q")):
        lines.append("xb%sp %s %s vdd vdd sg13_lv_pmos w=%.6g l=%.6g ng=1 m=1" % (a, a, o, b["w_p"], b["l_p"]))
        lines.append("xb%sn %s %s vss vss sg13_lv_nmos w=%.6g l=%.6g ng=1 m=1" % (a, a, o, b["w_n"], 0.13e-6))
    lines.append("xbd d w q vss sg13_lv_nmos w=%.6g l=%.6g ng=1 m=1" % (b["w_n"], 0.13e-6))
    lines.append("xbe dn w qn vss sg13_lv_nmos w=%.6g l=%.6g ng=1 m=1" % (b["w_n"], 0.13e-6))
    lines.append(".ends")
    return "\n".join(lines)


def decision(sub, design, pins, vref):
    """(SPICE text of the lane's decision circuit, {standard cell: how many},
    how many comparators): two sets of comparators and the selection.

    Ports: the integrators' outputs (d00 d01, and d10 d11 with a history),
    hck hckb (the two phases of a clock at half the symbol rate: the even
    symbols' comparators decide from the rise of hck, the odd ones' from the
    rise of hckb), be bo (the even and the odd symbols' bits), ue uo (their
    tags: not to be trusted), the trim (td3 ... td0: a code's bits, and for
    each comparator a line, w and its name, that makes it take that code while
    it is high), vdd vss."""
    ctx = design.contexts
    c = sc.Cells(pins)
    words = []
    for k in range(TRIM_BITS):
        c.add("tn%d" % k, NOT, A="td%d" % k, Y="tn%d" % k)

    def trimmed(inst):
        """The bits of one comparator's trim: (its nets, in a comparator's order; the cells that keep them)."""
        words.append("w" + inst)
        nets = ["t%s_%d" % (inst, k) for k in range(TRIM_BITS - 1, -1, -1)]
        return " ".join(nets), ["xm%s_%d td%d tn%d w%s t%s_%d vdd vss %s_m" % (inst, k, k, k, inst, inst, k, sub)
                                for k in range(TRIM_BITS - 1, -1, -1)]
    body = ["* the reference of the comparators that tag a decision: not a circuit yet",
            "vq rq vss %.6g" % vref]
    c.add("bufa", CLOCK, A="hck", X="ca")
    c.add("bufb", CLOCK, A="hckb", X="cb")
    c.add("tie", sc.TIE, L_HI="hi")
    if len(ctx) < 2:
        c.add("tiel", TIE_LOW, L_LO="lo")
    count = 0
    # A set decides while its clock is low: the even one on cb, the odd one on
    # ca.  Of the two comparators that share a pair of wires the one the other
    # set's bit selects is let onto them: that bit, each way, is the other
    # set's two wires through an inverter each.  A set's flip-flops take its
    # wires as its next decision begins: the bit's a buffer later, the tag's two.
    for par, ckb, ffck, other in (("e", "cb", "ca", "o"), ("o", "ca", "cb", "e")):
        if len(ctx) > 1:
            # each from the wire that is its opposite
            c.add("s" + par, SEL, A="c%sn" % par, Y="s" + par)
            c.add("s%sn" % par, SEL, A="c" + par, Y="s%sn" % par)
        for k in ctx:
            p, n = "d%d0" % k, "d%d1" % k
            if len(ctx) > 1:
                # the comparators for an earlier 1 are let onto the wires while the other set's bit is 1
                en, enb = ("s" + other, "s%sn" % other) if k else ("s%sn" % other, "s" + other)
            else:
                en, enb = "hi", "lo"                # without a history there is one, always let on
            head = "%s %s %s %s %s" % (p, n, ckb, en, enb)
            # trusted unless the difference is between minus and plus the reference
            for kind, wires, rest in (("k", "c", "vdd vss %s_c" % sub), ("l", "l", "rq vss vdd vss %s_q" % sub),
                                      ("h", "h", "vss rq vdd vss %s_q" % sub)):
                inst = "%s%s%d" % (kind, par, k)
                nets, cells_ = trimmed(inst)
                body += ["x%s %s %s%s %s%sn %s %s" % (inst, head, wires, par, wires, par, nets, rest)] + cells_
            count += 3
        body += ["x%sk%s %s%s %s%sn vdd vss %s_k" % (kind, par, kind, par, kind, par, sub) for kind in "clh"]
        c.add("t" + par, NOR2B, A="h" + par, B_N="l" + par, Y="t" + par)
        take = ["k%s%d" % (ffck[-1], i + 1) for i in range(len(TAKE_LATER))]
        for i, cell in enumerate(TAKE_LATER):
            c.add("d" + take[i], cell, A=ffck if i == 0 else take[i - 1], X=take[i])
        c.add("fb" + par, sc.FF, CLK=take[0] if take else ffck, D="c" + par, RESET_B="hi", Q="b" + par)
        c.add("fu" + par, sc.FF, CLK=take[-1] if take else ffck, D="t" + par, RESET_B="hi", Q="u" + par)
    ports = (["d%d%d" % (k, a) for k in ctx for a in (0, 1)] + ["hck", "hckb", "be", "bo", "ue", "uo"]
             + ["td%d" % k for k in range(TRIM_BITS - 1, -1, -1)] + words + ["vdd", "vss"])
    text = ".subckt %s %s\n%s\n%s\n.ends" % (sub, " ".join(ports), "\n".join(body), "\n".join(c.lines))
    return text, dict(c.count), count


def netlist(sub, design, pins, vref, note="", size=None):
    """The twin as a SPICE file: a comparator (<sub>_c), an offset comparator
    (<sub>_q), what keeps a set's wires (<sub>_k), a bit of a comparator's
    trim (<sub>_m) and the lane's decision circuit (<sub>)."""
    dec, count, comparators = decision(sub, design, pins, vref)
    head = [
        "* %s -- the comparators of a lane and the selection among them, IHP SG13G2" % sub,
        "* Generated by pgrin.  Do not edit by hand.",
    ] + license_lines("*") + [
        note.rstrip("\n") if note else "*",
        "*",
        "* Transistors by the PDK's device wrappers, logic as %s cells: simulate it with" % sc.LIBRARY,
        "* the PDK's library and the cells' netlists (%s.spice of the PDK)." % sc.LIBRARY,
        "* Not yet circuits: the reference of the offset comparators is an ideal source,",
        "* the two clock phases come from outside, and so does each comparator's trim:",
        "* what finds a comparator's code and writes it is not built.",
    ]
    return "\n".join(head + [comparator(sub + "_c", False, size), comparator(sub + "_q", True, size),
                             keeper(sub + "_k"), bit_cell(sub + "_m"), dec, ""]), count, comparators


# ---- the layout ------------------------------------------------------------

def layout_cell(name, size=None, reference=None):
    """One comparator as a cell of the standard cells' rows, wired by hand
    (rows.strip(), rows.Hand).

    reference: None for a plain comparator; else the nets of the second
    pair's gates (rp, rn).  One on "vss" is joined to the rail inside the
    cell, so the two kinds of offset comparator, which differ in which gate
    has the reference, are two cells.

    Left to right: what brings one output of the second stage and the node
    under it back to the supply; the second stage's side (the cross-coupled
    pair, then the NMOS the first stage turns on, sharing their diffusion);
    two fingers of the tail over the two that empty a first-stage output,
    with a finger of the clock's inverter; the input pair, or the two pairs;
    and all of that again the other way round.  After it, at the right end:
    the two inverters after each output of the second stage, and what puts
    the verdict on the set's two wires.

    Beyond all that, at each end of the comparator proper, the trim's
    transistors of that side, two of them: their gates on the node under
    the second stage's output, each one's bit a pin.

    Every net in it is drawn here: Metal2 on the columns and gates, Metal3
    along the cell.  What hangs on one side of the comparator is drawn by
    the same lines as what hangs on the other, each the other's image about
    the pair, so that a first-stage output, the node above it and the
    second stage's output have on one side what they have on the other.
    The two outputs of the second stage each cross to the other side's
    gates and go on to their inverters at the right end: on two tracks, and
    the one that would be shorter is drawn as long as the other.  The
    router is left the inputs, the clock, the enables, the two wires and the
    reference: pieces of Metal3 near the middle and at the right end, and
    the two wires as Metal4.
    """
    z = dict(SIZE, **(size or {}))
    f = lambda key, kind, dev=None: rows.fingers(z[key], kind, FINGERS.get(dev))
    # the clock's inverter has a finger each side of the pair, or two
    each = f("w_ck_p", "p", "cp")[0] // 2
    want = dict(w_in=("p", 1), w_tail=("p", 4), w_empty=("n", 2), w_on=("n", 3), w_n=("n", 3), w_p=("p", 1),
                w_pre=("p", 2), w_mid=("p", 1), w_ck_p=("p", 2 * each), w_ck_n=("n", 2 * each), w_buf_p=("p", 1),
                w_buf_n=("n", 1), w_inv_p=("p", 1), w_inv_n=("n", 1), w_set_p=("p", 2), w_set_n=("n", 1),
                w_sel_p=("p", 2), w_sel_n=("n", 2))
    named = dict(w_tail="t", w_ck_p="cp", w_ck_n="cn")
    w = {}
    for key, (kind, count) in want.items():
        got, w[key] = f(key, kind, named.get(key))
        if got != count or each not in (1, 2):
            raise ValueError("the comparator's cell is drawn for %s in %d finger%s, not %d" % (
                key, count, "" if count == 1 else "s", got))
    for a_, b_, what in (("w_tail", "w_ck_p", "the tail's fingers and the clock inverter's"),
                         ("w_empty", "w_ck_n", "the emptying transistors' fingers and the clock inverter's"),
                         ("w_pre", "w_mid", "the fingers that restore the second stage"),
                         ("w_on", "w_n", "the second stage's NMOS fingers"),
                         ("w_set_p", "w_sel_p", "the PMOS fingers of the output"),
                         ("w_set_n", "w_sel_n", "the NMOS fingers of the output")):
        if w[a_] != w[b_]:
            raise ValueError("the comparator's cell is drawn with %s as wide as each other (%d and %d nm)" % (
                what, w[a_], w[b_]))
    g = rows.group

    def side(s):
        """The groups of one side, from its end to the pair: those of side a as drawn, left to right."""
        o = "b" if s == "a" else "a"
        return [
            dict(g(p=[(2, "vdd", "o" + s, "ck"), (1, "vdd", "x" + s, "ck")], wp=w["w_pre"]), name="pre" + s),
            dict(g(p=[(1, "o" + s, "vdd", "o" + o)],
                   n=[(3, "o" + s, "x" + s, "o" + o), (3, "x" + s, "vss", "d" + s)], wp=w["w_p"], wn=w["w_n"]),
                 name="cc" + s),
            dict(g(p=[(1, "ck", "vdd", "ckb") if each == 1 else (2, "vdd", "ck", "ckb"), (2, "vdd", "tl", "ckb")],
                   n=[(1, "ck", "vss", "ckb") if each == 1 else (2, "vss", "ck", "ckb"), (2, "vss", "d" + s, "ckb")],
                   wp=w["w_tail"], wn=w["w_empty"]), name="tail" + s),
        ]

    def inverter(a, y, key, tag):
        """An inverter with the supplies' column first and its output last: its gate's strip stands
        over the first, out of the way of the one strip over both columns of the second."""
        return dict(g(p=[(1, "vdd", y, a)], n=[(1, "vss", y, a)], wp=w[key + "_p"], wn=w[key + "_n"]), name=tag)

    pair = [(1, "da", "tl", "p"), (1, "tl", "db", "n")]
    if reference:
        pair += [(1, "da", "tl", reference[0]), (1, "tl", "db", reference[1])]
    nm = lambda v: int(round(v * 1e9 / rows.GRID)) * rows.GRID

    def trim(s):
        """The trim's transistors of one side, each a piece of diffusion of its own under one gate,
        its bit on both columns."""
        return [dict(g(n=[(1, "t%d" % k, "t%d" % k, "x" + s)], wn=nm(TRIM_W), ln=nm(l)), name="trim%d" % k)
                for k, (sd, l) in zip(range(TRIM_BITS - 1, -1, -1), TRIM_Q if reference else TRIM) if sd == s]

    groups = trim("a") + side("a") + [dict(g(p=pair, wp=w["w_in"]), name="pair")] + [
        rows.mirror(x) for x in reversed(side("b"))] + trim("b") + [
        inverter("oa", "sa", "w_buf", "bufa"), inverter("sa", "na", "w_inv", "inva"),
        inverter("ob", "sb", "w_buf", "bufb"), inverter("sb", "nb", "w_inv", "invb"),
        dict(g(p=[(2, "vp", "qn", "na"), (2, "vp", "vdd", "enb"), (2, "vp", "q", "nb")], wp=w["w_set_p"]), name="outp"),
        dict(g(n=[(1, "q", "vn", "sa"), (2, "vn", "vss", "en"), (1, "vn", "qn", "sb")], wn=w["w_set_n"]), name="outn"),
    ]
    cell = rows.strip(name, groups, pins=False)
    h = rows.Hand(cell)
    both = lambda net, grp: sorted(set(h.cols(net, "p", grp)) & set(h.cols(net, "n", grp)))
    # A net of side a is on the same tracks as its image of side b, but for the two that cross each
    # other in the middle: the second stage's outputs, and with two pairs the first stage's.
    cross = dict(a=4, b=5)                     # each output's track, from its own side to the other's gates
    first = dict(a=7, b=6 if reference else 7)      # a first-stage output's, from its gates to the pair
    at = {}
    for s, o in (("a", "b"), ("b", "a")):
        inner = (lambda xs: xs[-1]) if s == "a" else (lambda xs: xs[0])       # the one nearest the pair
        O, X, D = "o" + s, "x" + s, "d" + s
        # what restores the second stage: the output's column above, the node's reaching down to the
        # track its NMOS columns are on; the clock's gates reach down too
        pre = h.column(O, h.cols(O, "p", "pre" + s)[0])
        mid = h.column(X, h.cols(X, "p", "pre" + s)[0], tracks=(1, 7))
        at["ck" + s] = h.gate("ck", h.pads("ck", "pre" + s)[0], tracks=(3,))
        # the second stage's side: its output one strip over both strips where it has a column in
        # each; the other side's output on its gates; the first stage's on the NMOS under it, their
        # strip over the supplies' column nearest the pair (as long on both sides, whichever track
        # each side's first-stage output is on)
        out = h.column(O, both(O, "cc" + s)[0], tracks=(2, 7))
        low = [h.column(O, x) for x in h.cols(O, "n", "cc" + s) if x != out]
        under = [h.column(X, x) for x in h.cols(X, "n", "cc" + s)]
        at["g" + o] = h.gate("o" + o, h.pads("o" + o, "cc" + s)[0])
        on = h.gate(D, h.pads(D, "cc" + s)[0], tracks=(2, 7), at=inner(h.rails("cc" + s, "n")))
        # the tail's fingers and what empties this side's first-stage output, with the clock inverter's finger
        at["cko" + s] = h.column("ck", both("ck", "tail" + s)[0], tracks=(3, 7))
        at["tl" + s] = h.column("tl", h.cols("tl", "p", "tail" + s)[0])
        empty = h.column(D, h.cols(D, "n", "tail" + s)[0])
        at["ckb" + s] = h.gate("ckb", h.pads("ckb", "tail" + s)[0], tracks=(2,), at=inner(h.rails("tail" + s)))
        # the pair's columns of this side
        mine = [h.column(D, x, tracks=(6, 7) if reference else None) for x in h.cols(D, "p", "pair")]
        h.trunk(X, 1, [mid] + under)
        # the trim's gates of this side, beyond what restores the second stage: on the node's strip
        # there, by a track nothing else has on either side
        tg = [h.gate(X, pd, tracks=(6,)) for pd in h.pads(X) if str(pd["group"]).startswith("trim")]
        at["trim" + s] = (mid, tg)
        h.trunk(O, 2, [out] + low)
        h.trunk(O, 7, [pre, out])
        h.trunk(D, 2, [on, empty])
        h.trunk(D, first[s], [on] + mine)
        at[O] = out
        # at the right end, this side's two inverters: the first one's gate has the second stage's output
        at["s" + s] = h.column("s" + s, both("s" + s, "buf" + s)[0], tracks=(2, 7))
        at["bg" + s] = h.gate(O, h.pads(O, "buf" + s)[0], at=h.rails("buf" + s)[0])
        at["n" + s] = h.column("n" + s, both("n" + s, "inv" + s)[0], tracks=(2, 7))
        at["ig" + s] = h.gate("s" + s, h.pads("s" + s, "inv" + s)[0], at=h.rails("inv" + s)[0])
    # the trim: each side's gates to its node, the two as long as each other; each bit a pin over
    # its transistor's two columns
    reach = max(max(abs(x - mid) for x in tg) for mid, tg in (at["trima"], at["trimb"]))
    for s_, sign in (("a", -1), ("b", 1)):
        mid, tg = at["trim" + s_]
        # the shorter one goes on the other way, toward the pair, by what it is short
        h.trunk("x" + s_, 6, [mid] + tg, to=[mid - sign * (reach - max(abs(x - mid) for x in tg))])
    for k in range(TRIM_BITS):
        h.trunk("t%d" % k, 1, [h.column("t%d" % k, x) for x in h.cols("t%d" % k)], pin="t%d" % k)
    # each output of the second stage: across to the other side's gates and on to its own inverter's;
    # the two are drawn as long as each other, the shorter one going on past its first end
    ends = dict(a=[at["oa"], at["ga"], at["bga"]], b=[at["gb"], at["ob"], at["bgb"]])
    most = max(max(xs) - min(xs) for xs in ends.values())
    for s in "ab":
        h.trunk("o" + s, cross[s], ends[s], to=[max(ends[s]) - most])
    # the clock's inverter, a finger each side, to the gates that restore the second stage; the
    # tail's current to the pair; the clock itself, which the router comes down on
    h.trunk("ck", 3, [at["cka"], at["ckoa"], at["ckob"], at["ckb"]])
    h.trunk("tl", 8, [at["tla"]] + [h.column("tl", x) for x in h.cols("tl", "p", "pair")] + [at["tlb"]])
    h.trunk("ckb", 2, [at["ckba"], at["ckbb"]], pin="ckb")
    # the inputs and the reference: the gates' strips go down, where the pair has no NMOS under it
    for k, net in enumerate(["p", "n"] + [x for x in (reference or ()) if x != "vss"]):
        x = h.gate(net, h.pads(net, "pair")[0], tracks=(1,))
        h.pad(net, 1, x, pin=net, grow=-1 if k == 0 else 1)
    # the output: its PMOS have nothing under them and their gates' strips go down, its NMOS
    # nothing over them and theirs go up
    h.trunk("sa", 4, [at["sa"], at["iga"], h.gate("sa", h.pads("sa", "outn")[0])])
    h.trunk("sb", 5, [at["sb"], at["igb"], h.gate("sb", h.pads("sb", "outn")[0])])
    h.trunk("na", 3, [at["na"], h.gate("na", h.pads("na", "outp")[0], tracks=(3,))])
    h.trunk("nb", 2, [at["nb"], h.gate("nb", h.pads("nb", "outp")[0], tracks=(2,))])
    h.trunk("vp", 8, [h.column("vp", x) for x in h.cols("vp")])
    h.trunk("vn", 1, [h.column("vn", x) for x in h.cols("vn")])
    h.pad("enb", 1, h.gate("enb", h.pads("enb")[0], tracks=(1,)), pin="enb", grow=-1)
    h.pad("en", 7, h.gate("en", h.pads("en")[0], tracks=(7,)), pin="en")
    # the two wires: each has a column among the PMOS and one among the NMOS, joined by Metal4 that
    # is its pin; the one whose two columns are further apart goes under the other
    for net, track, grow in (("q", 7, 1), ("qn", 6, -1)):
        up, down = h.column(net, h.cols(net, "p")[0], tracks=(6, 7)), h.column(net, h.cols(net, "n")[0])
        x = h.on_grid(down)
        if grow < 0 and x > down:
            x -= rows.ACROSS                # the last column: its Metal3 stays inside the cell
        h.trunk(net, track, [up], to=[x])
        h.trunk(net, 2, [down], to=[x], grow=grow)
        h.link(net, x, (2, track), pin=net)
    return h.done()


def layout_keeper(name):
    """What keeps a set's two wires, as a cell: its two inverters side by
    side, each one's output a strip over both its columns and the other's
    gate.  Its gates are long, so a column and the gate beside it are far
    enough apart for a strip each."""
    k = KEEP
    nm = lambda v: int(round(v * 1e9))
    cell = rows.strip(name, [rows.group(p=[(1, "q", "vdd", "qn"), (1, "vdd", "qn", "q")],
                                        n=[(1, "q", "vss", "qn"), (1, "vss", "qn", "q")],
                                        wp=nm(k["w_p"]), wn=nm(k["w_n"]), lp=nm(k["l_p"]), ln=nm(k["l_n"]))], pins=False)
    h = rows.Hand(cell)
    for net, other, track in (("q", "qn", 4), ("qn", "q", 5)):
        x = h.column(net, h.cols(net)[0], tracks=(2, 7))
        h.trunk(net, track, [x, h.gate(net, h.pads(net)[0])], pin=net)
    return h.done()


def layout_bit(name):
    """A bit of a comparator's trim as a cell: the two inverters in the
    middle, each the other's input, an NMOS to a data line at each end.  The
    router wires it: its two inner nets have a pin on each column and gate."""
    b = BIT
    nm = lambda v: int(round(v * 1e9 / rows.GRID)) * rows.GRID
    lp = nm(b["l_p"])
    return rows.strip(name, [dict(gates=["w", "qn", "q", "w"], kinds=["n", "pn", "pn", "n"],
                                  p=[None, "q", "vdd", "qn", None], n=["d", "q", "vss", "qn", "dn"],
                                  wp=nm(b["w_p"]), wn=nm(b["w_n"]), lp=[rows.L_MIN, lp, lp, rows.L_MIN])])


def _instances(sub, design, pins, vref, size=None):
    """The decision circuit's instances, from its own netlist: ([(instance,
    kind, {port: net})] of the comparators, kind "c", "l" (the reference on
    the first gate of the second pair) or "h"; [(instance, {port: net})] of
    the keepers; [(instance, cell, {pin: net})] of the standard cells;
    [(instance, {port: net})] of the trims' bits)."""
    comps, keeps, cells_, bits = [], [], [], []
    port = ("p", "n", "ckb", "en", "enb", "q", "qn") + tuple("t%d" % k for k in range(TRIM_BITS - 1, -1, -1))
    for line in decision(sub, design, pins, vref)[0].splitlines():
        t = line.split()
        if not t or not t[0].startswith("x"):
            continue
        inst, nodes, cell = t[0][1:], t[1:-1], t[-1]
        if cell == sub + "_c":
            comps.append((inst, "c", dict(zip(port, nodes))))
        elif cell == sub + "_q":
            b = dict(zip(port + ("rp", "rn"), nodes))
            comps.append((inst, "l" if b["rn"] == "vss" else "h", b))
        elif cell == sub + "_k":
            keeps.append((inst, dict(zip(("q", "qn"), nodes))))
        elif cell == sub + "_m":
            # its other side is a net of its own
            bits.append((inst, dict(zip(("d", "dn", "w", "q"), nodes), qn="n" + inst)))
        else:
            cells_.append((inst, cell, {p: n for p, n in zip(pins[cell], nodes) if p not in ("VDD", "VSS")}))
    return comps, keeps, cells_, bits


LAYOPT_LAYER = {"Metal1": "met1", "Metal2": "met2", "Metal3": "met3", "Metal4": "met4", "Metal5": "met5"}


def layout_one(twins_dir, sub, offset=False, size=None, pdk_root=None):
    """Lay one comparator out alone as <sub>, with its inputs, its clock, its
    enables, its two wires, its trim's bits and (with `offset`, the kind
    whose second gate has the reference) its reference as ports: the circuit
    extracted from it has the ports of the twin's comparator, and its nets
    inside the twin's names.  Returns the layout's record."""
    one = layout_cell(sub + "1", size, ("vss", "rn") if offset else None)
    own = {}
    for pin, net in one.net.items():
        own.setdefault(net, []).append(("x", pin))
    bits = ["t%d" % k for k in range(TRIM_BITS - 1, -1, -1)]
    ports = "p n ckb en enb q qn %s %svdd vss" % (" ".join(bits), "rn " if offset else "")
    wrap = comparator(sub, offset, size) + "\n.subckt top %s\nxq p n ckb en enb q qn %s %svdd vss %s\n.ends\n" % (
        ports, " ".join(bits), "vss rn " if offset else "", sub)
    edge = {"p": ("left", 1260), "n": ("left", 2100), "ckb": ("left", 2940), "en": ("right", 420),
            "enb": ("right", 1260), "q": ("right", 2100), "qn": ("right", 2940)}
    if offset:
        edge["rn"] = ("left", 420)
    # the bits come in from below, each under its own pin
    for b in bits:
        x0, x1 = one.pins[b][0][1:4:2]
        edge[b] = ("bottom", (x0 + x1) // 2)
    # the nets no port is on, where the cell has them
    at = (row_layout.MARGIN_X, row_layout.MARGIN_Y)
    labels = {net: (LAYOPT_LAYER[m[0]], at[0] + m[1], at[1] + m[2]) for net, m in one.marks.items() if net not in own}
    return row_layout.build(
        twins_dir, sub, [one], [[("x", one.name)]], own, edge, wrap, pdk_root, lambda *a: None,
        title="One %scomparator" % ("offset " if offset else ""), labels=labels,
        circuit_ports=["p", "n", "ckb", "en", "enb", "q", "qn"] + bits + (["rp", "rn"] if offset else []) + ["vdd", "vss"],
        picture=(2400, 600))


def layout_(twins_dir, sub, design, pins, vref, pdk_root=None, log=print, size=None):
    """Lay the twin out (row_layout.py): the decision circuit, and one plain
    and one offset comparator each on its own, for what a comparator alone
    measures.  The circuits extracted from them are written as
    <sub>_layout.sp, <sub>_c_layout.sp and <sub>_q_layout.sp.

    The comparators on one pair of integrators stand over one another, their
    inputs in a column: those wires are part of what an integrator integrates
    on.  With a history there are two such columns, the second drawn the
    other way round, so that the two comparators of a row, which share their
    two wires, have their outputs facing each other.  Between them stand
    what keeps the wires and the standard cells.  The even symbols' set is
    the lower three rows and the odd ones' the upper three, with the two
    rows whose bits select each other's comparators next to each other in
    the middle.  Returns dict(decision, c, q): each one's record.
    """
    ctx = design.contexts
    two = len(ctx) > 1
    ref = dict(c=None, l=("rq", "vss"), h=("vss", "rq"))
    cell = {k: layout_cell("%s_c%s" % (sub, k), size, r) for k, r in ref.items()}
    flip = {k: rows.mirror_x(c, c.name + "m") for k, c in cell.items()} if two else {}
    keep = layout_keeper(sub + "_ck")
    bit = layout_bit(sub + "_cm")
    comps, keeps, others, bits = _instances(sub, design, pins, vref, size)
    widths = row_layout.standard_widths(pdk_root)
    nets = {}
    row_of = {"le": 0, "he": 1, "ke": 2, "ko": 3, "ho": 4, "lo": 5}
    wide = max(c.width for c in cell.values())
    # what stands between a row's comparators: the keeper of their wires, then the standard cells on them
    between = [[] for _ in range(6)]
    ports = {}
    for inst, bind in keeps:                       # "cke": the bits' wires of the even set
        between[row_of[{"c": "k"}.get(inst[0], inst[0]) + inst[2]]].append((inst, keep.name))
        for pin, net in bind.items():
            nets.setdefault(net, []).append((inst, pin))
    def row_for(inst):
        """Which row a standard cell stands in: with the wires it is on, or beside what it drives."""
        if inst in ("bufa", "bufb"):
            return row_of["he" if inst == "bufb" else "ho"]      # bufb gives cb, the even set's clock
        if inst.startswith("dk"):
            return row_of["he" if inst[2] == "a" else "ho"]      # ca, later, clocks the even set's flip-flops
        if inst.startswith("tie"):
            return row_of["he" if inst == "tie" else "ho"]
        if inst.startswith("tn"):
            return row_of["le" if int(inst[2:]) < TRIM_BITS // 2 else "lo"]      # a data line's opposite, for the bits
        if inst[0] == "s":
            return row_of["k" + inst[1]]           # a set's bit for the other set: on the bits' wires
        par = inst[-1]
        if inst.startswith("fb"):
            return row_of["k" + par]               # the bit's flip-flop: on the bits' wires too
        if inst.startswith("t"):
            return row_of["h" + par]               # the tag's gate, between the two rows whose wires it reads
        return row_of["l" + par]                   # the tag's flip-flop

    for inst, c, bind in sorted(others, key=lambda o: o[0][0] != "s"):
        between[row_for(inst)].append((inst, c))
        for pin, net in bind.items():
            nets.setdefault(net, []).append((inst, pin))
    gap = max(sum((keep.width if c == keep.name else widths[c]) for _, c in row) for row in between) // rows.SITE
    plan = [[] for _ in range(6)]
    # a comparator's bits stand at its outer end, in a column of their own
    mine = {}
    for inst, bind in bits:
        mine.setdefault(inst[1:].rsplit("_", 1)[0], []).append((inst, bit.name))
        for pin, net in bit.net.items():
            nets.setdefault(bind[net], []).append((inst, pin))
    left = TRIM_BITS * bit.width
    for inst, kind, bind in comps:
        k, r = int(inst[2:]), row_of[inst[:2]]
        mirrored = two and k == ctx[-1]
        c = flip[kind] if mirrored else cell[kind]
        if not mirrored:
            # every row as wide as its widest comparator: the narrower one's room is at its outer end
            used = sum((keep.width if n == keep.name else widths[n]) for _, n in between[r]) // rows.SITE
            plan[r] = mine[inst] + [(wide - c.width) // rows.SITE, (inst, c.name)] + between[r] + [gap - used] + plan[r]
        else:
            plan[r] = plan[r] + [(inst, c.name), (wide - c.width) // rows.SITE] + mine[inst]
        b = dict(bind, rq="rq")
        for pin, net in c.net.items():
            nets.setdefault(b[net], []).append((inst, pin))
        ports["w" + inst] = ("right" if mirrored else "left", r * rows.H + rows.H // 2)
    for i, k in enumerate(ctx):                    # an integrator's outputs come in under its column's inputs
        c = flip["l"] if (two and k == ctx[-1]) else cell["l"]
        x_cell = left + ((wide + gap * rows.SITE) if (two and k == ctx[-1]) else 0)
        for a, pin in ((0, "p"), (1, "n")):
            x0, x1 = c.pins[pin][0][1:4:2]
            ports["d%d%d" % (k, a)] = ("bottom", x_cell + (x0 + x1) // 2)
    mid = left + wide + gap * rows.SITE // 2
    for i, name in enumerate(("be", "hckb", "ue")):
        ports[name] = ("bottom", mid + (i - 1) * 4 * rows.ACROSS)
    for i, name in enumerate(("bo", "hck", "uo")):
        ports[name] = ("top", mid + (i - 1) * 4 * rows.ACROSS)
    ports["rq"] = ("left", 3 * rows.H)
    for k in range(TRIM_BITS):                     # the trim's data lines, between the comparators' and the middle
        ports["td%d" % k] = ("bottom" if k < TRIM_BITS // 2 else "top", mid - (6 + 4 * (k % 2)) * rows.ACROSS)
    text = netlist(sub, design, pins, vref, size=size)[0]
    out = dict(decision=row_layout.build(
        twins_dir, sub, list(cell.values()) + list(flip.values()) + [keep, bit], plan, nets, ports, text, pdk_root, log,
        title="The comparators of a lane and the selection among them",
        # the supplies' straps come down between the two columns, over the standard cells
        straps=(2e-3 * (2 * (left + wide) + gap * rows.SITE), 1e-3 * (left + wide + gap * rows.SITE * 3 // 4)),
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


def devices(sub, comparators, size=None, contexts=2):
    """The transistors of the twin's comparators as the PDK's cell generators
    take them: a third of the comparators are plain, the rest have the
    second pair; and those of the keepers, one for the comparators of a set
    that share their two wires."""
    out = []
    line = re.compile(r"x(\w+) \S+ \S+ \S+ \S+ sg13_lv_([np])mos w=(\S+) l=(\S+) ng=(\d+) m=(\d+)$")
    for tag, text, many in (("c", comparator("x", False, size), comparators // 3),
                            ("q", comparator("x", True, size), comparators - comparators // 3),
                            ("k", keeper("x"), comparators // max(1, contexts)),
                            ("m", bit_cell("x"), comparators * TRIM_BITS)):
        for row in text.splitlines():
            m = line.match(row)
            if m:
                name, kind, w, l, ng, mult = m.groups()
                out.append(dict(name=tag + name, kind="transistors", cell=kind + "mos", count=many * int(mult),
                                params=dict(w="%.6gu" % (1e6 * float(w)), l="%.6gu" % (1e6 * float(l)), ng=ng)))
    return out


def cover(sub, comparators, count, pdk_root=None, size=None, contexts=2):
    """What the twin covers: its comparators' and keepers' transistors, each
    drawn alone by the PDK's cell generators, and its standard cells by
    their own areas.  dict(total, kinds), m^2.  Not a layout."""
    got = cells.cover(devices(sub, comparators, size, contexts), pdk_root)
    area = sc.cell_areas(pdk_root)
    logic = sum(area[c] * n for c, n in count.items())
    kinds = dict(got["kinds"], cells=logic)
    return dict(total=got["total"] + logic, kinds=kinds)


# ---------------------------------------------------------------- one comparator

def _ports(sub, text):
    """The ports of the subckt `sub` of `text`, in its order."""
    m = re.search(r"^\.subckt %s (.*)$" % re.escape(sub), text, re.M)
    if not m:
        raise ValueError("no subckt %s in the circuit" % sub)
    return m.group(1).split()


TRIM_WRITE = 0.25e-9          # s: how long a run begins with the comparators taking their code


def _bits(code, vdd, period=None, codes=None):
    """What holds the trim's bits of a comparator that is run alone (_alone()
    puts its bits on m3 ... m0): a memory cell for each, as in the block, its
    data line a source at `code` and the opposite line another.  The cells' line is high as the run begins, so the bits are
    there from its first instant, and low after TRIM_WRITE (or 0.4 of
    `period`).  codes: codes[k] over cycle k of `period` instead; the data
    lines move just after a cycle begins and the cells' line is high from
    then to 0.4 of the cycle, while the comparator is being emptied.

    A source in a cell's place would be a capacitor's other plate tied to the
    supply, and the trim would do more than it does."""
    lines = [bit_cell("trimbit")]

    def line(node, source):
        # through a little resistance, as the clock's source is: straight onto the cells' transistors a
        # source has ngspice give up on the time step with a comparator extracted from its layout
        return ["v%s %s_ 0 %s" % (node, node, source), "r%s %s_ %s %g" % (node, node, node, CTL_R)]

    for k in range(TRIM_BITS):
        # the data line and its opposite (in the block an inverter's): two sources
        for name, high in (("t", vdd), ("tn", 0.0)):
            if codes is None:
                lines += line("%s%d" % (name, k), "%.6g" % (high if code >> k & 1 else vdd - high))
            else:
                lines += line("%s%d" % (name, k), _steps([high if c >> k & 1 else vdd - high for c in codes], period,
                                                         0.02 * period, 0.02 * period))
        lines.append("xm%d t%d tn%d tw m%d vdd 0 trimbit" % (k, k, k, k))
    edge = 10e-12
    if codes is None:
        end = TRIM_WRITE if period is None else 0.4 * period
        lines += line("tw", "pwl(0 %.6g %s %.6g %s 0)" % (vdd, ngspice.at(end), vdd, ngspice.at(end + edge)))
    else:
        pts = ["0 %.6g" % vdd]
        for k in range(len(codes)):
            if k:
                pts.append("%s 0 %s %.6g" % (ngspice.at((k + 0.05) * period), ngspice.at((k + 0.05) * period + edge), vdd))
            pts.append("%s %.6g %s 0" % (ngspice.at((k + 0.4) * period), vdd, ngspice.at((k + 0.4) * period + edge)))
        lines += line("tw", "pwl(%s)" % " ".join(pts))
    return lines


def _alone(text, extra=""):
    """The line that puts the comparator `cmp` of `text` into a deck as xc:
    each port on the node of its name, but a bit of its trim on what its
    memory cell keeps (m3 ... m0: _bits()); always let onto its two wires.
    A circuit without the trim's bits has none to connect."""
    nodes = {"en": "vdd", "enb": "0", "vss": "0"}
    nodes.update(("t%d" % k, "m%d" % k) for k in range(TRIM_BITS))
    return "xc %s cmp%s" % (" ".join(nodes.get(p, p) for p in _ports("cmp", text)), extra)


def _decide(sub, text, vdd, code=None):
    """The lines that put the decision circuit `sub` of `text` into a deck
    as xdec, each port on the node of its name, and give its comparators
    their trim as a run begins: the data lines at `code` (TRIM_ZERO if not
    given) and every comparator's own line high for the first TRIM_WRITE; or
    with a pair of codes, the first for the plain comparators and the second,
    in a second TRIM_WRITE, for those with the second pair.  A circuit
    without a trim has neither."""
    code = TRIM_ZERO if code is None else code
    first, second = code if isinstance(code, (tuple, list)) else (code, code)
    t1, t2, edge = TRIM_WRITE, 2.0 * TRIM_WRITE, 20e-12
    at = ngspice.at
    nodes, lines, words = [], [], set()
    for p in _ports(sub, text):
        if re.match(r"td\d+$", p):
            a, b = [vdd if c >> int(p[2:]) & 1 else 0.0 for c in (first, second)]
            lines.append("v%s %s 0 %.6g" % (p, p, a) if a == b else
                         "v%s %s 0 pwl(0 %.6g %s %.6g %s %.6g)" % (p, p, a, at(t1 - edge), a, at(t1), b))
        elif re.match(r"w[a-z]+\d+$", p):
            # a plain comparator's line is wk..., an offset comparator's wl... or wh...
            p = "twk" if p[1] == "k" or first == second else "twq"
            words.add(p)
        nodes.append("0" if p == "vss" else p)
    if "twk" in words:
        end = t1 - 2.0 * edge if "twq" in words else t1
        lines.append("vtwk twk 0 pwl(0 %.6g %s %.6g %s 0)" % (vdd, at(end), vdd, at(end + edge)))
    if "twq" in words:
        lines.append("vtwq twq 0 pwl(0 0 %s 0 %s %.6g %s %.6g %s 0)" % (at(t1 + edge), at(t1 + 2.0 * edge), vdd, at(t2), vdd,
                                                                      at(t2 + edge)))
    return lines + ["xdec %s %s" % (" ".join(nodes), sub)]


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


# ngspice's tolerances for a comparator on its own, the ones tried first first: its own are reltol 1e-3,
# abstol 1e-12, vntol 1e-6 and chgtol 1e-14.
TOLERANCES = ("reltol=1e-5 abstol=1e-14 vntol=1e-8 chgtol=1e-17",
              "reltol=1e-5 abstol=1e-13 vntol=1e-7 chgtol=1e-17",
              "reltol=1e-4 abstol=1e-13 vntol=1e-7 chgtol=1e-16")
# How many runs of a comparator on its own have been made, and how many of them not with the first of
# those: alone() says of its own.
_RUNS = dict(made=0, looser=0)
_RUNS_LOCK = threading.Lock()


def simulate_one(design, twins_dir, diffs, offset=False, vref=0.0, level=None, corner="typical", period=None,
                 pdk_root=None, size=None, seed=None, extra_c=0.0, layout=None, trim=None, codes=None):
    """One comparator on its own: its inputs held `diffs[k]` apart about
    `level` over cycle k, its clock falling in the middle of the cycle and
    low for half of it.  Returns dict(q: the verdict of each cycle, delay:
    seconds from the clock to it, or nan where q did not move, power, and
    what the first stage did in each cycle).

    period: seconds of a cycle (default two symbols: a set's).  seed: draw
    the transistors' errors from the PDK's mismatch models.  extra_c: farads
    added on each first-stage output.  trim: its code (TRIM_ZERO if not
    given); codes: a code for each cycle instead.  The bits are held by
    memory cells, as in the block (_bits()); a run whose cells do not have
    the code when a decision begins is a ValueError.  corner: one of
    CORNERS, or (the PDK's library section, the supply as a multiple of the
    design's, the temperature in C).

    The simulator's tolerances are a hundred times tighter than its own:
    a difference of a millivolt is to be told, and with the looser ones
    ngspice now and then gives up on the time step where a comparator
    begins to be emptied.  A run it gives up on with those is made again
    with the next of TOLERANCES (a circuit from a layout, its transistors'
    errors drawn and its bits in memory cells, stops in its first
    picoseconds with the tightest); "tolerance" in the result is which was
    used."""
    s = design.spec
    lib, vf, temp = CORNERS[corner] if isinstance(corner, str) else corner
    vdd = vf * s.vdd
    period = 2.0 * design.ui if period is None else period
    level = baseline(design) if level is None else level
    edge = clock_edge(design)
    n = len(diffs)
    text = _one(offset, size, layout)
    deck = [text, keeper("keep"), "vdd vdd 0 %.6g" % vdd,
            # the inputs move a tenth of a cycle in, while the comparator is being emptied
            "vp p 0 " + _steps([level + d / 2.0 for d in diffs], period, 0.04 * period, 0.1 * period),
            "vn n 0 " + _steps([level - d / 2.0 for d in diffs], period, 0.04 * period, 0.1 * period),
            "vck c0 0 " + _ramps([(t, v) for k in range(n + 1)
                                  for t, v in (((k + 0.5) * period, 0.0), ((k + 1.0) * period, vdd))], vdd, edge),
            "rck c0 ckb %g" % CTL_R, "vrp rp 0 0", "vrn rn 0 %.6g" % vref,
            # alone it is always the one selected; its two wires have their keeper and a load each
            _alone(text), "xk q qn vdd 0 keep",
            "cq q 0 %.6g" % sc.OUT_LOAD, "cqn qn 0 %.6g" % sc.OUT_LOAD]
    deck += _bits(TRIM_ZERO if trim is None else trim, vdd, period, codes)
    if extra_c:
        deck += ["cxa xc.da 0 %.6g" % extra_c, "cxb xc.db 0 %.6g" % extra_c]
    trimmed_ = "t0" in _ports("cmp", text)
    sig = ["v(q)", "i(vdd)", "v(xc.da)", "v(xc.db)"] + (["v(m%d)" % k for k in range(TRIM_BITS)] if trimmed_ else [])
    for used, tolerance in enumerate(TOLERANCES):
        try:
            got = ngspice.batch("\n".join([".options " + tolerance] + deck),
                                "tran %.6g %.6g\nwrdata w.txt %s\n" % (period / 2000.0, (n + 0.5) * period, " ".join(sig)),
                                os.path.join(twins_dir, "ngspice-osdi"), pdk_root,
                                corner=lib + ("_mismatch" if seed is not None else ""), temp=temp, seed=seed,
                                save=sig)["w"]
            break
        except ValueError as e:
            if "Timestep too small" not in str(e) or used == len(TOLERANCES) - 1:
                raise
    with _RUNS_LOCK:
        _RUNS["made"] += 1
        _RUNS["looser"] += int(used > 0)
    t, q, ivdd, da, db = got[:, 0], got[:, 1], got[:, 3], got[:, 5], got[:, 7]
    out = dict(q=[], delay=[], gain=[], t_first=[], tolerance=used)
    for k in range(n):
        t0 = k * period + period / 2.0 + edge / 2.0           # the clock is half way down
        # the memory cells have the code as the decision begins
        want = (TRIM_ZERO if trim is None else trim) if codes is None else codes[k]
        for b in (range(TRIM_BITS) if trimmed_ else ()):
            has = float(np.interp(t0 - 0.02 * period, t, got[:, 9 + 2 * b]))
            if abs(has - (vdd if want >> b & 1 else 0.0)) > 0.25 * vdd:
                raise ValueError("a bit of the trim was not written: bit %d at %.2f V for code %d in cycle %d"
                                 % (b, has, want, k))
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


def resolution(design, twins_dir, corner="typical", period=None, pdk_root=None, size=None, layout=None, trim=None):
    """The least difference, of those tried, that the comparator decides
    right whichever verdict it gave before, with all larger ones: volts, or
    None if it decides none of them right.  Also its delay for the largest."""
    tried = (0.1, 0.05, 0.025, 0.015, 0.01, 0.005, 0.0025)
    seq = []
    for d in tried:
        # either sign after either verdict
        seq += [d, -d, -d, d, d]
    got = simulate_one(design, twins_dir, seq, corner=corner, period=period, pdk_root=pdk_root, size=size, layout=layout,
                       trim=trim)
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
              offset=True, span=None, steps=33, layout=None, fall=False, trim=None):
    """The difference at which a comparator's verdict changes, found by
    stepping the difference up over the cycles of one run (down, with
    `fall`): volts (the middle of the step it changed in), or None if it did
    not change in the span."""
    span = span if span is not None else max(0.04, 2.0 * abs(vref))
    mid = vref if offset else 0.0
    diffs = [mid - span / 2.0 + span * k / (steps - 1.0) for k in range(steps)]
    if fall:
        diffs.reverse()
    got = simulate_one(design, twins_dir, diffs, offset=offset, vref=vref, level=level, corner=corner,
                       pdk_root=pdk_root, size=size, layout=layout, seed=seed, trim=trim)
    # The last difference it called as it called the first ones: the first cycle's verdict is of
    # wires that had not been written yet, and is left out.
    same = [k for k in range(1, steps) if got["q"][k] == int(fall)]
    if not same or same[-1] == steps - 1:
        return None
    return 0.5 * (diffs[same[-1]] + diffs[same[-1] + 1])


def memory(design, twins_dir, offset=False, pdk_root=None, size=None, layout=None, span=0.03, steps=61, trim=None,
           seed=None, corner="typical"):
    """What a comparator with no error in its transistors does about no
    difference (an offset comparator: with its reference at none): (where
    its threshold is, in the middle between the one found going up and the
    one found coming down; how far either is from that).  The first is its
    own offset, what its two sides differ by.  The second is what the
    verdict before leaves behind: a difference smaller than that is decided
    too late to change the set's wires, and they keep what they had.
    (None, None) if a threshold was not found in the span."""
    with ThreadPoolExecutor(2) as pool:
        up, down = pool.map(lambda f: threshold(design, twins_dir, 0.0, pdk_root=pdk_root, size=size, offset=offset,
                                                span=span, steps=steps, layout=layout, fall=f, trim=trim, seed=seed,
                                                corner=corner), (False, True))
    if up is None or down is None:
        return None, None
    # to a tenth of the step the two were found to
    return round(0.5 * (up + down), 7) + 0.0, round(0.5 * (up - down), 7) + 0.0


def middle(design, twins_dir, vref, **kw):
    """Where an offset comparator's threshold is with its reference at
    `vref`: (the middle between the one found with the difference going up
    and the one found with it coming down, half of what the two are apart);
    (None, None) if either was not found.  kw: as threshold() takes."""
    with ThreadPoolExecutor(2) as pool:
        up, down = pool.map(lambda f: threshold(design, twins_dir, vref, fall=f, **kw), (False, True))
    if up is None or down is None:
        return None, None
    return 0.5 * (up + down), 0.5 * (up - down)


def reference(design, twins_dir, pdk_root=None, size=None, log=print, layout=None, trim=None):
    """The reference voltage that puts the offset comparators' threshold at
    the block's (v_q): found by simulation, as the two pairs of a comparator
    do not weigh a millivolt alike once they are a few tens apart.

    The threshold is taken in the middle between where it is with the
    difference going up and where it is coming down.  What a verdict leaves
    behind (memory()) puts those apart, 10 mV in a layout: a reference set
    for one of them leaves the other that much nearer the small differences
    that are to be tagged.  Returns (reference, that middle, half of what
    the two are apart); the last two None if a threshold was not found."""
    want = design.blocks["qor"]["v_q"]
    vref = want
    kw = dict(pdk_root=pdk_root, size=size, layout=layout, steps=41, trim=trim)
    for _ in range(3):
        got, half = middle(design, twins_dir, vref, **kw)
        if got is None or got <= 0:
            break
        if abs(got - want) < 0.03 * want:
            return float(vref), float(got), float(half)
        vref *= want / got
    got, half = middle(design, twins_dir, vref, **kw)
    return float(vref), (float(got) if got is not None else None), (float(half) if half is not None else None)


def input_capacitance(design, twins_dir, pdk_root=None, size=None, layout=None):
    """Farads one input of a comparator that is not deciding puts on an
    integrator's output."""
    s = design.spec
    f = 1e9
    text = _one(False, size, layout)
    deck = [text, "vdd vdd 0 %.6g" % s.vdd, "vck ckb 0 %.6g" % s.vdd,
            "vp p 0 dc %.6g ac 1" % baseline(design), "vn n 0 %.6g" % baseline(design),
            _alone(text)] + _bits(TRIM_ZERO, s.vdd)
    got = ngspice.batch("\n".join(deck), "ac lin 1 %g %g\nwrdata ac.txt i(vp)\n" % (f, f),
                        os.path.join(twins_dir, "ngspice-osdi"), pdk_root)["ac"]
    return float(abs(got[0, 2]) / (2.0 * math.pi * f))


def noise_estimate(design, twins_dir, pdk_root=None, size=None, layout=None, trim=None):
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
    a = simulate_one(design, twins_dir, diffs, pdk_root=pdk_root, size=size, layout=layout, trim=trim)
    b = simulate_one(design, twins_dir, diffs, pdk_root=pdk_root, size=size, layout=layout, extra_c=add, trim=trim)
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


def offsets(design, twins_dir, draws=DRAWS, pdk_root=None, size=None, layout=None, trim=None, offset=False):
    """The spread of the comparator's offset over `draws` comparators whose
    transistors each have an error from the PDK's mismatch models: dict(mean,
    sigma, worst, draws, lost: draws whose threshold was not within half of
    the span of nothing).  offset: of the comparator with the second pair,
    its reference at none; it is looked for half as far again."""
    span = OFFSET_SPAN * (1.5 if offset else 1.0)

    def one(seed):
        try:
            return threshold(design, twins_dir, 0.0, pdk_root=pdk_root, size=size, layout=layout, seed=seed, offset=offset,
                             span=span, steps=int(round(span / 2.5e-3)) + 1, trim=trim)
        except ValueError:
            return None

    with ThreadPoolExecutor(max(1, sc.jobs())) as pool:
        got = list(pool.map(one, range(1001, 1001 + draws)))
    v = np.array([x for x in got if x is not None])
    if len(v) < 8:
        raise ValueError("the offsets were not found (%d of %d draws gave one)" % (len(v), draws))
    return dict(mean=float(v.mean()), sigma=float(v.std(ddof=1)), worst=float(np.max(np.abs(v))),
                draws=int(len(v)), lost=int(draws - len(v)), each=[None if x is None else float(x) for x in got])


# ---------------------------------------------------------------- the trim

def trim_table(design, twins_dir, offset=False, pdk_root=None, size=None, layout=None, corner="typical"):
    """A comparator's threshold at each code of its trim, its transistors
    without error: [volts, or None where it was not found], each the middle
    of the thresholds going up and coming down."""
    def one(code):
        try:
            return memory(design, twins_dir, offset, pdk_root, size, layout, span=0.2, steps=161, trim=code,
                          corner=corner)[0]
        except ValueError:
            return None

    with ThreadPoolExecutor(max(1, sc.jobs())) as pool:
        return list(pool.map(one, range(1 << TRIM_BITS)))


# About what one of the trim's transistors moves the threshold by while it is a capacitor, its bit
# held by a memory cell: volts, by its gate's length (m).  Fitted to the twin's tables; the last
# factor is what the cell's resistance takes off, more of a longer one.
TRIM_ON = lambda l: (0.01125 + 73.9e3 * (l - 0.22e-6)) * (1.0 - 0.155e6 * (l - 0.2e-6))
TRIM_ON_Q = lambda l: (0.0181 + 174.8e3 * (l - 0.18e-6)) * (1.0 - 0.17e6 * (l - 0.12e-6))
TRIM_SAME = 0.3               # codes whose thresholds are nearer than this much of the trim's step are one step


def trim_nominal(offset=False):
    """About the threshold each code gives, from its transistors' gate
    lengths: [volts].  For the order to try the codes in where no table has
    been measured (trim_order() takes it as it takes a table).  offset: of
    the comparator with the second pair."""
    trim, on = (TRIM_Q, TRIM_ON_Q) if offset else (TRIM, TRIM_ON)
    sign = lambda side: 1.0 if side == "b" else -1.0        # a capacitor on xb raises the threshold
    # a transistor is a capacitor while its bit is low
    return [sum(sign(side) * on(l) for k, (side, l) in zip(range(TRIM_BITS - 1, -1, -1), trim) if not code >> k & 1)
            for code in range(1 << TRIM_BITS)]


def trim_load(code, offset=False):
    """Metres of gate that are capacitors at a code: what it costs."""
    return sum(l for k, (_, l) in zip(range(TRIM_BITS - 1, -1, -1), TRIM_Q if offset else TRIM) if not code >> k & 1)


def trim_order(table, offset=False):
    """The codes to try, in the order of the thresholds they give, lowest
    first.  Sixteen codes give thirteen steps: of codes whose thresholds are
    within TRIM_SAME of a step of each other, the one with least switched in
    is kept."""
    found = sorted((v, k) for k, v in enumerate(table) if v is not None)
    if len(found) < 2:
        return [k for _, k in found]
    same = TRIM_SAME * (found[-1][0] - found[0][0]) / 12.0
    out = []
    for v, k in found:
        if out and v - out[-1][0] < same:
            if trim_load(k, offset) < trim_load(out[-1][1], offset):
                out[-1] = (out[-1][0], k)
        else:
            out.append((v, k))
    return [k for _, k in out]


def trim_zero(table, offset=False):
    """The code, of those to try, whose threshold is nearest none."""
    order = trim_order(table, offset)
    if not order:
        raise ValueError("no code of the trim gave a threshold")
    return min(order, key=lambda k: abs(table[k]))


def calibrate(design, twins_dir, order, offset=False, seed=None, pdk_root=None, size=None, layout=None,
              corner="typical"):
    """What a calibration does: with nothing between a comparator's inputs
    (and an offset comparator's reference at none) the codes are tried in the
    order of the thresholds they give, each for two decisions, up and then
    down again.  On the way up the verdict changes at the first code whose
    threshold is past what the comparator has of its own by more than what a
    verdict leaves behind; on the way down it changes back at the first one
    as far under it.  A code between those two is within that of the
    comparator's offset, and is the one returned; where there is none, the
    code at which the verdict changed on the way up.  None if it never
    changes: the offset is beyond the trim's range."""
    up = [c for c in order for _ in range(2)]
    codes = up + up[::-1]
    got = simulate_one(design, twins_dir, [0.0] * len(codes), offset=offset, vref=0.0, corner=corner, pdk_root=pdk_root,
                       size=size, seed=seed, layout=layout, codes=codes)
    n = len(order)
    rising = got["q"][1:2 * n:2]            # the second decision at each code, on the way up
    falling = got["q"][2 * n + 1::2][::-1]  # and on the way down, in the order of the codes
    changed = [k for k in range(1, n) if rising[k] != rising[0]]
    if not changed:
        return None
    first = changed[0]
    back = [k for k in range(first) if falling[k] == rising[0]]
    last = back[-1] if back else first - 1
    return order[(first + last + 1) // 2] if first - last >= 2 else order[first]


TRIM_SPAN = 0.06              # V: the differences a calibrated comparator's offset is looked for over, about none
# The conditions a calibration made at the typical ones is tried at afterwards: (the PDK's library
# section, the supply as a multiple, C).  The first two are the same transistors hotter and on less.
AFTER = {"hot": ("mos_tt", 1.0, 125.0), "low": ("mos_tt", 0.9, 27.0), "slow": CORNERS["slow"], "fast": CORNERS["fast"]}
DRIFT_DRAWS = 8               # the comparators, of those drawn, that are tried there: the ones with most to trim


def trimmed(design, twins_dir, table, draws=DRAWS, pdk_root=None, size=None, layout=None, offset=False):
    """The offsets of `draws` comparators, their transistors' errors drawn as
    for offsets(), after each has been calibrated: dict(mean, sigma, worst,
    draws: those calibrated, lost: those whose offset was beyond the trim's
    range or was not found afterwards, each, codes).  table: the trim's, of
    that kind of comparator (offset: the one with the second pair)."""
    order = trim_order(table, offset)
    span = TRIM_SPAN * (1.5 if offset else 1.0)

    def one(seed):
        try:
            code = calibrate(design, twins_dir, order, offset=offset, seed=seed, pdk_root=pdk_root, size=size,
                             layout=layout)
            if code is None:
                return None, None
            return code, threshold(design, twins_dir, 0.0, pdk_root=pdk_root, size=size, layout=layout, seed=seed,
                                   offset=offset, span=span, steps=int(round(span / 1.25e-3)) + 1, trim=code)
        except ValueError:
            return None, None

    with ThreadPoolExecutor(max(1, sc.jobs())) as pool:
        got = list(pool.map(one, range(1001, 1001 + draws)))
    v = np.array([x for _, x in got if x is not None])
    if len(v) < 8:
        raise ValueError("the calibrated offsets were not found (%d of %d draws gave one)" % (len(v), draws))
    return dict(mean=float(v.mean()), sigma=float(v.std(ddof=1)), worst=float(np.max(np.abs(v))), draws=int(len(v)),
                lost=int(draws - len(v)), each=[None if x is None else float(x) for _, x in got],
                codes=[c for c, _ in got])


def drift(design, twins_dir, raw, after, pdk_root=None, size=None, layout=None):
    """What a calibration made at the typical conditions leaves when the
    conditions change (AFTER): for the DRIFT_DRAWS comparators with the
    largest offsets before it (`raw`: offsets()'s result, `after`:
    trimmed()'s), each one's threshold with the code it was given, the middle
    of going up and coming down: {condition: dict(sigma: rms about none,
    worst, each)}, and "trimmed_by": the offsets those comparators had."""
    both = [(abs(r), k) for k, (r, a) in enumerate(zip(raw["each"], after["each"])) if r is not None and a is not None]
    chosen_ = [k for _, k in sorted(both, reverse=True)[:DRIFT_DRAWS]]
    jobs = [(k, name) for k in chosen_ for name in AFTER]

    def one(job):
        k, name = job
        try:
            return memory(design, twins_dir, False, pdk_root, size, layout, span=0.16, steps=65, trim=after["codes"][k],
                          seed=1001 + k, corner=AFTER[name])[0]
        except ValueError:
            return None

    with ThreadPoolExecutor(max(1, sc.jobs())) as pool:
        got = dict(zip(jobs, pool.map(one, jobs)))
    out = dict(trimmed_by=[float(raw["each"][k]) for k in chosen_])
    for name in AFTER:
        each = [got[(k, name)] for k in chosen_]
        v = np.array([x for x in each if x is not None])
        out[name] = dict(each=each, sigma=float(np.sqrt(np.mean(v ** 2))) if len(v) else None,
                         worst=float(np.max(np.abs(v))) if len(v) else None)
    return out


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

    def __init__(self, design, ip_dir, name, bits=BITS, driver=None, c_load=0.0, pdk_root=None, integrators="twin"):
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
        # The comparators' inputs are part of what an integrator integrates on: its capacitor is
        # the smaller by them.  A twin sized on its layout was drawn for some already.
        size = self.dint["size"]
        total = dint_sg13g2.passives(size)["cint"][2] + (size.get("load") or 0.0)
        self.c_int = max(dint_sg13g2.C_MIN, total - c_load)
        self.c_load = c_load
        # The integrators as extracted from their layout: that has the capacitor it was drawn with.
        self.integrators, self.dint_deck = "twin", None
        if integrators == "layout":
            lay = self.dint.get("layout")
            if not lay:
                raise ValueError("the integrator's twin has no layout (pgrin twin %s dint --layout)" % ip_dir)
            with open(os.path.join(ip_dir, "twins", lay["file"])) as f:
                self.dint_deck = f.read()
            self.integrators, self.c_int = "layout", dint_sg13g2.passives(size)["cint"][2]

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

    def deck(self, sub, twin_text, at, vdd=None, trim=None):
        """The deck's lines.  `at`: the strobe, seconds after the integrators
        stop.  trim: the code every comparator takes."""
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
        if self.dint_deck:
            out.append(dint_sg13g2.circuit("dint", self.dint["size"], self.dint_deck))
        else:
            out.append(dint_sg13g2.netlist("dint", dict(self.dint["size"], c_int=self.c_int, load=None),
                                           dialect="ngspice"))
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
        out += ["vhck hck0 0 " + _ramps(ev, v0, clock_edge(d)), "rhck hck0 hck %g" % CTL_R,
                "vhckb hckb0 0 " + _ramps([(t, vdd - v) for t, v in ev], vdd - v0, clock_edge(d)),
                "rhckb hckb0 hckb %g" % CTL_R] + _decide(sub, twin_text, vdd, trim)
        out += ["c%s %s 0 %.6g" % (x, x, sc.OUT_LOAD) for x in ("be", "bo", "ue", "uo")]
        return out

    def run(self, sub, twin_text, at, twins_dir, corner="typical", q_v=None, trim=None):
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
        got = ngspice.batch("\n".join(self.deck(sub, twin_text, at, vdd, trim)),
                            "tran %.6g %.6g\nwrdata w.txt %s\n" % (d.ui / 500.0, t_end, " ".join(sig)),
                            os.path.join(twins_dir, "ngspice-osdi"), self.pdk_root, corner=lib, temp=temp,
                            save=sig, large=True)["w"]
        t = got[:, 0]
        col = {name: got[:, 2 * i + 1] for i, name in enumerate(sig)}
        q_v = design_vq(d) if q_v is None else q_v
        wrong, tags_wrong, tagged, expected, margins = 0, 0, 0, 0, []
        counted = range(SKIP, n_sym - 4)
        for n in counted:
            # A bit is on its set's flip-flop two symbols after its strobe, for two symbols: from when
            # the clock has come through its buffers and the flip-flop.  It is read at the end of that.
            when = self.strobe(n + 4, at) + read_after(d.ui)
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


SELECT_BITS = 64               # symbols of a run of the selection's bench
# The differences it gives, as multiples of the tags' threshold: one to be tagged, as far from that
# threshold as from none (the bit's comparator and the tag's then have as much to decide), and one not.
SELECT_NEAR, SELECT_FAR = 0.5, 2.5


def select_pattern(design, symbols=SELECT_BITS):
    """What the selection's bench gives the decision circuit: dict(bits,
    tags: what it should answer for each symbol, diff: {context: the
    difference at its comparators for each symbol}, opposite: the symbols at
    which the two contexts' comparators give opposite verdicts, other_tag:
    those at which their tags differ).

    The comparators that belong to the bit before see the bit, as a large
    difference or (to be tagged) a small one.  The others see, as often as
    not, the opposite verdict and the opposite tag: a selection by the wrong
    bit, or by a bit that came too late, then gives a wrong answer."""
    bits = drv_sg13g2.stream(symbols)
    rnd = np.random.RandomState(20261224)
    opposite = rnd.rand(symbols) < 0.6
    near = rnd.rand(symbols) < 0.35
    other_tag = rnd.rand(symbols) < 0.5
    v_q = design_vq(design)
    two = len(design.contexts) > 1
    diff = {k: [] for k in design.contexts}
    for n in range(symbols):
        sel = bits[n - 1] if (n and two) else 0
        for k in design.contexts:
            sign = 1.0 if bits[n] else -1.0
            small = bool(near[n])
            if k != sel:
                sign = -sign if opposite[n] else sign
                small = (not small) if other_tag[n] else small
            diff[k].append(sign * (SELECT_NEAR if small else SELECT_FAR) * v_q)
    return dict(bits=bits, tags=[int(x) for x in near], diff=diff,
                opposite=[int(x) for x in opposite] if two else [0] * symbols,
                other_tag=[int(x) for x in other_tag] if two else [0] * symbols)


def selection(design, twins_dir, sub, text, corner="typical", pdk_root=None, rate=None, symbols=SELECT_BITS,
              inside=True, trim=None):
    """The decision circuit `sub` of `text` on differences given by ideal
    sources (select_pattern()), so that what it selects by is put to the
    test: in a lane the two contexts' comparators rarely disagree.

    Returns dict(wrong, wrong_far: of the wrong bits, those whose difference
    was the large one, tags_wrong, counted, near: the symbols counted whose
    difference was the small one, opposite: those at which the contexts'
    verdicts were opposite, arrive: seconds from a strobe to the
    comparators' clock, verdict: the longest from that clock to the set's
    wires having its bit, selects: the longest to the other set's
    comparators having it both ways, spare: the least there was between a
    set's bit being with the other set's comparators and the earliest those
    could have a verdict of their own on their wires (the run's earliest;
    less than none means some bit came after it), power).
    rate: symbols a second, if not the design's.  inside=False looks at the
    bits and tags only (for a circuit that has no such wires inside)."""
    s, d = design.spec, design
    lib, vf, temp = CORNERS[corner]
    vdd = vf * s.vdd
    ui = d.ui if rate is None else 1.0 / rate
    pat = select_pattern(design, symbols)
    bits, two = pat["bits"], len(d.contexts) > 1
    t0 = 4.0 * ui
    strobe = lambda n: t0 + n * ui
    base, edge = baseline(design), ui / 8.0
    deck = ['.include "%s"' % sc.library_files(pdk_root)[0], text, "vdd vdd 0 %.6g" % vdd]
    for k in d.contexts:
        # a symbol's difference is there from a quarter of a symbol before its strobe: the clock's buffer
        # and the first stage's look come after the strobe
        for a, half in ((0, 0.5), (1, -0.5)):
            v = [base + half * x for x in pat["diff"][k]]
            pts = ["0 %.6g" % v[0]]
            for n in range(1, symbols):
                if v[n] != v[n - 1]:
                    pts.append("%s %.6g %s %.6g" % (ngspice.at(strobe(n) - ui / 4.0 - edge), v[n - 1],
                                                   ngspice.at(strobe(n) - ui / 4.0), v[n]))
            deck += ["vd%d%d s%d%d 0 pwl(%s)" % (k, a, k, a, " ".join(pts)), "rd%d%d s%d%d d%d%d %g" % (k, a, k, a, k, a, CTL_R)]
    ev = [(strobe(n), vdd if n % 2 == 0 else 0.0) for n in range(-3, symbols + 4)]
    nodes = ["d%d%d" % (k, a) for k in d.contexts for a in (0, 1)]
    deck += ["vhck hck0 0 " + _ramps(ev, 0.0, clock_edge(d)), "rhck hck0 hck %g" % CTL_R,
             "vhckb hckb0 0 " + _ramps([(t, vdd - v) for t, v in ev], vdd, clock_edge(d)),
             "rhckb hckb0 hckb %g" % CTL_R]
    deck += _decide(sub, text, vdd, trim)
    deck += ["c%s %s 0 %.6g" % (x, x, sc.OUT_LOAD) for x in ("be", "bo", "ue", "uo")]
    inner = (["ca", "cb", "ce", "cen", "co", "con"] + (["se", "sen", "so", "son"] if two else [])) if inside else []
    sig = ["v(be)", "v(bo)", "v(ue)", "v(uo)", "i(vdd)"] + ["v(xdec.%s)" % x for x in inner]
    t_end = strobe(symbols - 1) + 4.0 * ui
    got = ngspice.batch("\n".join(deck), "tran %.6g %.6g\nwrdata w.txt %s\n" % (ui / 500.0, t_end, " ".join(sig)),
                        os.path.join(twins_dir, "ngspice-osdi"), pdk_root, corner=lib, temp=temp, save=sig,
                        large=True)["w"]
    t = got[:, 0]
    col = {name: got[:, 2 * i + 1] for i, name in enumerate(sig)}
    counted = range(SKIP, symbols - 4)
    wrong = tags_wrong = wrong_far = 0
    for n in counted:
        when = strobe(n + 4) + read_after(ui)          # on its set's flip-flop, as in a lane
        par = "e" if n % 2 == 0 else "o"
        bad = int(int(np.interp(when, t, col["v(b%s)" % par]) > vdd / 2.0) != bits[n])
        wrong += bad
        wrong_far += bad * (1 - pat["tags"][n])        # a wrong bit where the difference was the large one
        tags_wrong += int(int(np.interp(when, t, col["v(u%s)" % par]) > vdd / 2.0) != pat["tags"][n])

    def crossing(name, t_from, t_to, rising=None, last=True):
        """When the node last (or first) passes half the supply between the two times, or None."""
        v = col["v(xdec.%s)" % name]
        hi = v > vdd / 2.0
        ok = (t[1:] > t_from) & (t[1:] <= t_to) & (hi[1:] != hi[:-1])
        if rising is not None:
            ok &= hi[1:] == rising
        i = np.nonzero(ok)[0]
        return float(t[i[-1 if last else 0] + 1]) if len(i) else None

    arrive, verdict, selects, spare = [], [], [], []
    for n in (counted if inside else ()):
        par, other = ("e", "o") if n % 2 == 0 else ("o", "e")
        # the set's comparators decide while its clock is low: where it falls after this strobe
        t_ck = crossing("cb" if par == "e" else "ca", strobe(n) - ui / 2.0, strobe(n) + ui / 2.0, rising=False, last=False)
        if t_ck is None:
            continue
        arrive.append(t_ck - strobe(n))
        on = crossing("c" + par, t_ck, t_ck + 1.6 * ui)
        if on is None:
            continue                                   # the bit did not change
        verdict.append(on - t_ck)
        if not two:
            continue
        there = [crossing("s" + par, t_ck, t_ck + 1.8 * ui), crossing("s%sn" % par, t_ck, t_ck + 1.8 * ui)]
        if None in there:
            continue
        selects.append(max(there) - t_ck)
        # what is left before the other set's comparators, whose clock is a symbol later, have a
        # verdict of their own to put on their wires: the earliest any of the run's was
        spare.append(ui - (max(there) - t_ck))
    early = min(verdict) if verdict else None
    sel = t > strobe(SKIP)
    return dict(wrong=wrong, wrong_far=wrong_far, tags_wrong=tags_wrong, counted=len(counted),
                near=int(sum(pat["tags"][n] for n in counted)),
                opposite=int(sum(pat["opposite"][n] for n in counted)),
                other_tag=int(sum(pat["other_tag"][n] for n in counted)),
                arrive=float(np.mean(arrive)) if arrive else None,
                verdict=max(verdict) if verdict else None, selects=max(selects) if selects else None,
                spare=(min(spare) + early) if (spare and early is not None) else None, rate=1.0 / ui, corner=corner,
                power=float(-area_under(col["i(vdd)"][sel], t[sel]) / (t[sel][-1] - t[sel][0]) * vdd))


def design_vq(design):
    """Volts between two integrators' outputs under which a decision is
    tagged: the block's (v_q), which the offset comparators' reference is
    set for."""
    return design.blocks["qor"]["v_q"]


def strobes(design):
    """The strobe positions a lane is tried at: seconds after the integrators
    stop.  At 4 Gb/s and faster they are a tick apart and all before the
    integrators stop: the clock buffers take several ticks, and the last of
    these reaches the comparators after the integrators have been emptied.
    On a slower link the buffers take no longer and the hold is ticks of
    hundreds of picoseconds: as many positions, from as early as at 4 Gb/s
    to the end of the hold."""
    tick = design.tick
    if tick <= FAST_TICK * (1.0 + 1e-9):
        return [k * tick for k in range(-17, -1)]
    first, last = -17 * FAST_TICK, design.spec.hold_ticks * tick
    return [first + (last - first) * k / 15.0 for k in range(16)]


def clock_edge(design):
    """Seconds a bench's clock for the comparators takes from rail to rail:
    a tick, and no more than a tick of 4 Gb/s (what drives it is a cell,
    whose edge does not grow with the symbol)."""
    return min(design.tick, FAST_TICK)


WIDE_STEPS = 49                # steps a threshold is looked for in at another level or corner


def _wide(vref):
    """The span of differences a threshold is looked for over there: volts."""
    return max(0.1, 4.0 * vref)


def alone(design, twins_dir, pdk_root=None, log=print, layout=None):
    """What a comparator on its own measures: dict.  layout: the circuits
    extracted from the two comparators laid out alone ({False: the plain
    one's text, True: the offset one's}), to measure in the twin's place."""
    s = design.spec
    meas = dict(v_q=design.blocks["qor"]["v_q"], v_margin=design.report["v_margin_min"])
    with _RUNS_LOCK:
        before = dict(_RUNS)
    # the trim first: everything after is measured at the code that leaves a comparator where it is.
    # The comparator with the second pair has a table of its own: its first stage has half the gain,
    # and what is on the second stage counts twice.
    meas["trim"] = {}
    with ThreadPoolExecutor(2) as pool:
        tables = list(pool.map(lambda offset: trim_table(design, twins_dir, offset, pdk_root, layout=layout), (False, True)))
    for (key, offset), table in zip((("", False), ("_q", True)), tables):
        # the codes to try, in the order of their thresholds: of two that give one threshold, one
        order = trim_order(table, offset)
        found = [table[k] for k in order]
        meas["trim"].update({"table" + key: table, "code" + key: trim_zero(table, offset), "codes" + key: order,
                             "low" + key: found[0], "high" + key: found[-1],
                             "step" + key: float(max(b - a for a, b in zip(found, found[1:]))) if len(found) > 1 else None})
    table, code, code_q = meas["trim"]["table"], meas["trim"]["code"], meas["trim"]["code_q"]
    kw = dict(pdk_root=pdk_root, layout=layout, trim=code)
    kq = dict(pdk_root=pdk_root, layout=layout, trim=code_q)
    # The runs that do not wait for one another are made together.
    with ThreadPoolExecutor(max(1, sc.jobs())) as pool:
        corner_ = {c: pool.submit(resolution, design, twins_dir, c, **kw) for c in CORNERS}
        # the offset comparators' threshold: the middle of where it is going up and coming down
        ref = pool.submit(reference, design, twins_dir, pdk_root, log=log, layout=layout, trim=code_q)
        # What the comparator does about a difference of nothing, its transistors without error: its own
        # offset (what a layout's two sides differ by, and its trim's steps leave) and what the verdict
        # before leaves behind
        own = {key: pool.submit(memory, design, twins_dir, offset, **(kq if offset else kw))
               for key, offset in (("", False), ("_q", True))}
        c_in = pool.submit(input_capacitance, design, twins_dir, pdk_root, layout=layout)
        noise_ = pool.submit(noise_estimate, design, twins_dir, **kw)
        meas["corners"] = {c: f.result() for c, f in corner_.items()}
        # A corner that is too slow at the rate: at three quarters of it.
        slow, there = meas["corners"]["slow"], None
        if slow["least"] is None or slow["least"] > 0.025:
            meas["slow_at"] = 0.75 * s.rate
            there = pool.submit(resolution, design, twins_dir, "slow", period=2.0 / meas["slow_at"], **kw)
        vref, thr, half = ref.result()
        meas["vref"], meas["threshold"], meas["threshold_half"] = vref, thr, half
        base = baseline(design)
        wide = dict(span=_wide(vref), steps=WIDE_STEPS, **kq)
        levels = {"lower": pool.submit(middle, design, twins_dir, vref, level=base - LEVEL_STEP, **wide),
                  "higher": pool.submit(middle, design, twins_dir, vref, level=base + LEVEL_STEP, **wide)}
        corners = {c: pool.submit(middle, design, twins_dir, vref, corner=c, **wide) for c in ("slow", "fast")}
        levels, corners = {k: f.result() for k, f in levels.items()}, {k: f.result() for k, f in corners.items()}
        if there is not None:
            meas["slow_there"] = there.result()
        meas["threshold_levels"] = {k: v[0] for k, v in levels.items()}
        meas["threshold_corners"] = {k: v[0] for k, v in corners.items()}
        # how far apart the one going up and the one coming down are there: a middle alone does not say
        meas["threshold_apart"] = {k: (None if v[1] is None else 2.0 * v[1]) for k, v in {**levels, **corners}.items()}
        for key, f in own.items():
            try:
                meas["own_offset" + key], meas["memory" + key] = f.result()
            except ValueError:
                meas["own_offset" + key], meas["memory" + key] = None, None
        meas["c_in"] = c_in.result()
        try:
            meas["noise"] = noise_.result()
        except ValueError as e:
            meas["noise"] = None
            log("  no estimate of the noise: %s" % str(e).splitlines()[0])
    log("  its offset over %d draws of its transistors' errors, as they are and with each calibrated" % DRAWS)
    for key in ("offset", "trimmed", "offset_q", "trimmed_q"):
        meas[key] = None
    try:
        meas["offset"] = offsets(design, twins_dir, **kw)
        meas["trimmed"] = trimmed(design, twins_dir, table, pdk_root=pdk_root, layout=layout)
        meas["trim"]["drift"] = drift(design, twins_dir, meas["offset"], meas["trimmed"], pdk_root, layout=layout)
        meas["offset_q"] = offsets(design, twins_dir, offset=True, **kq)
        meas["trimmed_q"] = trimmed(design, twins_dir, meas["trim"]["table_q"], pdk_root=pdk_root, layout=layout,
                                    offset=True)
    except ValueError as e:
        log("  %s" % str(e).splitlines()[0])
    # how many of these runs ngspice gave up on with the tolerances asked for first
    with _RUNS_LOCK:
        meas["runs"] = {k: _RUNS[k] - before[k] for k in _RUNS}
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
    deck += _decide(sub, text, s.vdd)
    ctl = "".join("alter v%s ac=1\nac lin 1 %g %g\nwrdata %s.txt i(v%s)\nalter v%s ac=0\n" % (x, f, f, x, x, x)
                  for x in nodes)
    got = ngspice.batch("\n".join(deck), ctl, os.path.join(twins_dir, "ngspice-osdi"), pdk_root)
    return max(float(abs(got[x][0, 2]) / (2.0 * math.pi * f)) for x in nodes)


def lane_runs(design, ip_dir, name, sub, text, with_reference, c_load, comparators, pdk_root=None, log=print,
              what="twin", trim=None):
    """The lane at every strobe position, and once more with every decision
    tagged: dict, or raises ValueError where the lane cannot be run.
    with_reference(v): the decision circuit's text with the offset
    comparators' reference at v."""
    twins_dir = os.path.join(ip_dir, "twins")
    drv = os.path.join(twins_dir, "%s_drv_%s.json" % (name, PROCESS))
    # The integrators from their layout too, where they have one that was drawn for these comparators.
    from_layout = False
    dint = os.path.join(twins_dir, "%s_dint_%s.json" % (name, PROCESS))
    if what != "twin" and os.path.isfile(dint):
        with open(dint) as f:
            rec = json.load(f)
        drawn_for = (rec.get("size") or {}).get("load") or 0.0
        from_layout = bool(rec.get("layout")) and abs(drawn_for - c_load) <= 0.1 * c_load
    lane = Lane(design, ip_dir, name, driver=drv if os.path.isfile(drv) else None, c_load=c_load, pdk_root=pdk_root,
                integrators="layout" if from_layout else "twin")
    log("  the lane: line (%s), four integrators%s, %d comparators and the selection%s, at %d strobe positions"
        % ("from the driver's twin" if lane.driver else "from the behavioral driver",
           " as extracted from their layout" if from_layout else "", comparators,
           "" if what == "twin" else " as extracted from their layout", len(strobes(design))))
    with ThreadPoolExecutor(max(1, sc.jobs())) as pool:
        runs = list(pool.map(lambda at: _try(lambda: lane.run(sub, text, at, twins_dir, trim=trim), at), strobes(design)))
    out = dict(runs=runs, driver="twin" if lane.driver else "block", c_int=lane.c_int, c_load=c_load,
               bits=len(lane.bits), late=lane.late, integrators=lane.integrators)
    # The tags once more, where they have something to say: with the
    # reference well above any difference every decision is tagged.
    ok = sorted((r for r in runs if good(r)), key=lambda r: r["at"])
    if ok:
        mid = ok[len(ok) // 2]
        high = 2.0 * mid["margin_median"]
        out["all_tagged"] = _try(lambda: lane.run(sub, with_reference(high), mid["at"], twins_dir, q_v=high, trim=trim),
                                 mid["at"])
    return out


LOWER = (0.875, 0.75, 0.5)     # the rates the selection's bench is tried at where it is not right at the rate


def selection_runs(design, twins_dir, sub, text, pdk_root=None, log=print, what="twin", trim=None):
    """The selection's bench at the three corners; and where it is not right
    at the rate, at the typical and the slow corner, at lower rates until it
    is: dict(typical, fast, slow, slower: {corner: [its runs at the lower
    rates, down to the first that is right]})."""
    s = design.spec
    log("  the selection%s: differences given, the two contexts' comparators against each other, %d symbols"
        % ("" if what == "twin" else " as extracted from its layout", SELECT_BITS))
    calls = [dict(corner=c) for c in ("typical", "fast", "slow")]
    calls += [dict(corner=c, rate=x * s.rate) for c in ("typical", "slow") for x in LOWER]

    def one(kw):
        try:
            return selection(design, twins_dir, sub, text, pdk_root=pdk_root, trim=trim, **kw)
        except ValueError as e:
            return dict(kw, failed=str(e).splitlines()[0])

    with ThreadPoolExecutor(max(1, sc.jobs())) as pool:
        got = list(pool.map(one, calls))
    out = dict(typical=got[0], fast=got[1], slow=got[2], slower={})
    for i, corner in enumerate(("typical", "slow")):
        if not chosen(out[corner]):
            out["slower"][corner] = []
            for r in got[3 + i * len(LOWER):3 + (i + 1) * len(LOWER)]:
                out["slower"][corner].append(r)
                if chosen(r):
                    break
    return out


def chosen(run):
    """True for a run of the selection's bench with every bit and tag right."""
    return "failed" not in run and run["wrong"] == 0 and run["tags_wrong"] == 0 and run["counted"] > 0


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
    # what a layout is of: one made before of anything else is not this twin's
    of = dict(size=SIZE, fingers=FINGERS, keep=KEEP, contexts=len(design.contexts),
              cells=[CLOCK, SEL, NOR2B, NOT] + list(TAKE_LATER),
              trim=[TRIM_W, [list(t) for t in TRIM + TRIM_Q], BIT])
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

    partial = os.path.join(twins_dir, sub + ".partial.json")

    def keep():
        # The runs take hours: what has been measured is written as it comes, for a run that does
        # not reach its end.  It is not the twin's record, and goes when that is written.
        with open(partial, "w") as f:
            json.dump(record, f, indent=1)

    if run:
        log("%s: a comparator on its own" % sub)
        meas = record["measured"] = alone(design, twins_dir, pdk_root, log)
        text = write(meas["vref"])
        meas["comparators"] = comparators
        keep()
        meas["select"] = selection_runs(design, twins_dir, sub, text, pdk_root, log, trim=(meas["trim"]["code"], meas["trim"]["code_q"]))
        keep()
        # the lane: every strobe position, with the comparators' inputs taken off the integrators' capacitors;
        # an integrator's output has an input of every comparator of its earlier symbol
        meas["lane"] = None
        try:
            meas["lane"] = lane_runs(design, ip_dir, name, sub, text, lambda v: netlist(sub, design, pins, v)[0],
                                     (comparators // len(design.contexts)) * meas["c_in"], comparators, pdk_root, log,
                                     trim=(meas["trim"]["code"], meas["trim"]["code_q"]))
        except ValueError as e:
            log("  the lane was not run: %s" % str(e).splitlines()[0])
        meas["cover"] = None
        if cells.available(pdk_root):
            try:
                meas["cover"] = cover(sub, comparators, count, pdk_root, contexts=len(design.contexts))
            except ValueError as e:
                log("  the devices were not drawn: %s" % str(e).splitlines()[0])
        keep()
        if drawn:
            log("%s: a comparator on its own, as extracted from its layout" % sub)
            decks = {}
            for key in ("decision", "c", "q"):
                with open(os.path.join(twins_dir, drawn[key]["file"])) as f:
                    decks[key] = f.read()
            got = drawn["measured"] = alone(design, twins_dir, pdk_root, log, layout={False: decks["c"], True: decks["q"]})
            got["comparators"] = comparators
            keep()

            def with_reference(v):
                out, n = re.subn(r"^vq rq vss \S+$", "vq rq vss %.6g" % v, decks["decision"], flags=re.M)
                if n != 1:
                    raise ValueError("the layout's circuit has no reference")
                return out

            got["select"] = selection_runs(design, twins_dir, drawn["decision"]["subckt"], with_reference(got["vref"]),
                                           pdk_root, log, what="layout", trim=(got["trim"]["code"], got["trim"]["code_q"]))
            keep()
            got["lane"] = None
            try:
                load_ = block_capacitance(design, twins_dir, drawn["decision"]["subckt"], decks["decision"], pdk_root)
                got["lane"] = lane_runs(design, ip_dir, name, drawn["decision"]["subckt"], with_reference(got["vref"]),
                                        with_reference, load_, comparators, pdk_root, log, what="layout",
                                        trim=(got["trim"]["code"], got["trim"]["code_q"]))
            except ValueError as e:
                log("  the lane was not run: %s" % str(e).splitlines()[0])
    else:
        write(v_q)
    with open(os.path.join(twins_dir, sub + ".json"), "w") as f:
        json.dump(record, f, indent=1)
        f.write("\n")
    if os.path.isfile(partial):
        os.remove(partial)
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


def _lane_lines(lane, rate, laid=False):
    """What the report says of the lane's runs (lane_runs()'s result, or
    None where it was not run)."""
    lines = []
    if lane:
        runs = lane["runs"]
        both, bits = span(runs), span(runs, tags=False)
        ok = [r for r in runs if good(r)]
        lost = [r for r in runs if "failed" in r]
        lines.append("  in the lane       line %s, integrators%s with %s capacitors (the comparators' inputs"
                     % ("from the driver's twin" if lane["driver"] == "twin" else "from the behavioral driver",
                        " as extracted from their layout," if lane.get("integrators") == "layout" else "' twins",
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
                         % (eng(r["power"], "W"), eng(rate, "b/s")))
            every = lane.get("all_tagged")
            if every and "failed" not in every:
                lines.append("  tags              with the reference at twice that difference %d of %d decisions are "
                             "tagged, %d bits wrong" % (every["tagged"], every["counted"], every["wrong"]))
        elif len(lost) == len(runs):
            # not a lane that decides wrong: one that was not simulated
            lines.append("  strobe            not found: none of the %d runs gave a result (%s)"
                         % (len(runs), lost[0]["failed"]))
        else:
            lines.append("  strobe            no position at which every bit and tag is right%s" % (
                "; the bits alone from %s to %s" % (eng(bits[0], "s"), eng(bits[1], "s")) if bits else ""))
        if lost and len(lost) < len(runs):
            lines.append("                    %d of the %d runs gave no result (%s)" % (len(lost), len(runs), lost[0]["failed"]))
    else:
        lines.append("  in the lane       not run (that takes the integrator's twin: pgrin twin DIR dint)")
    return lines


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
        "  tagging           threshold %s%s for a reference of %s (the block: %s);" % (
            mv(m["threshold"]),
            "" if m.get("threshold_half") is None or m.get("threshold") is None else
            " (%s with the difference going up, %s coming down)" % (
                mv(m["threshold"] + m["threshold_half"]), mv(m["threshold"] - m["threshold_half"])),
            eng(m["vref"], "V"), eng(m["v_q"], "V")),
        "                    %s with the inputs %s lower and %s with them higher; %s slow, %s fast" % (
            mv(m["threshold_levels"].get("lower")), eng(LEVEL_STEP, "V"), mv(m["threshold_levels"].get("higher")),
            mv(m["threshold_corners"].get("slow")), mv(m["threshold_corners"].get("fast"))),
    ]
    apart = m.get("threshold_apart") or {}
    if all(apart.get(k) is not None for k in ("lower", "higher", "slow", "fast")):
        # found to a step: two in the same step are less than that apart
        step = _wide(m["vref"]) / (WIDE_STEPS - 1.0)
        lines.append("                    (going up and coming down, those are %s, %s, %s and %s apart)" % tuple(
            eng(apart[k], "V") if apart[k] > 0.5 * step else "less than %s" % eng(step, "V")
            for k in ("lower", "higher", "slow", "fast")))
    lines += [
        "  an input          %s on an integrator's output while the comparator waits" % eng(m["c_in"], "F"),
    ]
    if m.get("own_offset") is not None:
        both = m.get("own_offset_q") is not None
        none = lambda v: "none" if abs(v) < 1e-6 else eng(v, "V")
        lines.append("  its own offset    %s with no error in its transistors%s" % (
            none(m["own_offset"]), ", %s with the second pair" % none(m["own_offset_q"]) if both else ""))
        lines.append("  after a verdict   a difference under %s%s does not change it: it is decided too late" % (
            eng(m["memory"], "V"), " (%s with the second pair)" % eng(m["memory_q"], "V") if both else ""))
    trim = m.get("trim")
    if trim:
        tried = lambda key: len(trim["codes" + key]) if trim.get("codes" + key) else len([v for v in trim["table" + key] if v is not None])
        lines.append("  trim              its codes put its threshold at %d places from %s to %s, no two more than %s"
                     % (tried(""), eng(trim["low"], "V"), eng(trim["high"], "V"), eng(trim["step"], "V")))
        lines.append("                    apart; with the second pair at %d from %s to %s, %s apart.  Its bits are"
                     % (tried("_q"), eng(trim["low_q"], "V"), eng(trim["high_q"], "V"), eng(trim["step_q"], "V")))
        lines.append("                    held by memory cells.  Measured here at code %d, and with the second pair at"
                     % trim["code"])
        lines.append("                    code %d (%d: nothing switched in)" % (trim["code_q"], TRIM_ZERO))
    if m.get("offset"):
        o = m["offset"]
        lines.append("  offset            %s rms over %d comparators drawn from the PDK's mismatch models "
                     "(mean %s, largest %s)" % (eng(o["sigma"], "V"), o["draws"], eng(o["mean"], "V"),
                                                eng(o["worst"], "V")))
    else:
        lines.append("  offset            not found")
    if m.get("trimmed"):
        o = m["trimmed"]
        lines.append("  calibrated        %s rms over those %d, each with the code a calibration finds "
                     "(mean %s, largest %s)%s" % (
                         eng(o["sigma"], "V"), o["draws"], eng(o["mean"], "V"), eng(o["worst"], "V"),
                         "" if not o["lost"] else "; %d beyond the trim's range" % o["lost"]))
        d = (trim or {}).get("drift")
        if d:
            by = [abs(x) for x in d["trimmed_by"]]
            said = lambda k: "none found" if d[k]["sigma"] is None else "%s rms, %s at most" % (
                eng(d[k]["sigma"], "V"), eng(d[k]["worst"], "V"))
            lines.append("  and afterwards    the %d trimmed by most (%s to %s), their codes kept: at 125 C %s; on 0.9 of"
                         % (len(by), eng(min(by), "V"), eng(max(by), "V"), said("hot")))
            lines.append("                    the supply %s; slow corner %s; fast corner %s"
                         % (said("low"), said("slow"), said("fast")))
    if m.get("offset_q"):
        o, c = m["offset_q"], m.get("trimmed_q")
        lines.append("  with second pair  %s rms as they are (mean %s, largest %s%s)%s" % (
            eng(o["sigma"], "V"), eng(o["mean"], "V"), eng(o["worst"], "V"),
            "" if not o["lost"] else "; %d not found within %s" % (o["lost"], eng(0.75 * OFFSET_SPAN, "V")),
            "" if not c else "; calibrated %s rms (mean %s, largest %s)%s" % (
                eng(c["sigma"], "V"), eng(c["mean"], "V"), eng(c["worst"], "V"),
                "" if not c["lost"] else ", %d beyond the trim's range" % c["lost"])))
    if (m.get("runs") or {}).get("looser"):
        lines.append("  its runs          %d of the %d runs of a comparator on its own were made with looser tolerances:"
                     % (m["runs"]["looser"], m["runs"]["made"]))
        lines.append("                    ngspice gave up on them with the ones asked for first")
    if m.get("noise"):
        z = m["noise"]
        lines.append("  noise             about %s rms at its input, worked out from the first stage (%s on each "
                     % (eng(z["total"], "V"), eng(z["c_stage"], "F")))
        lines.append("                    output): not simulated.  The design's model has %s" % eng(z["model"], "V"))
    sel = m.get("select")
    if sel:
        typ, ps = sel["typical"], lambda v: "?" if v is None else eng(v, "s")

        def said(r):
            if "failed" in r:
                return "not run (%s)" % r["failed"]
            if chosen(r):
                return "every bit and tag right"
            return "%d bit%s and %d tag%s wrong of %d%s" % (
                r["wrong"], "" if r["wrong"] == 1 else "s", r["tags_wrong"], "" if r["tags_wrong"] == 1 else "s",
                r["counted"], "" if not r["wrong"] else
                " (the wrong bits all of the small difference)" if not r["wrong_far"] else
                " (%d of the wrong bits of the large difference)" % r["wrong_far"])

        if "failed" not in typ:
            lines.append("  selection         on differences given: the two contexts' verdicts opposite at %d of %d symbols,"
                         % (typ["opposite"], typ["counted"]))
            lines.append("                    %d of the decisions of %s and the rest of %s: %s" % (
                typ["near"], eng(SELECT_NEAR * m["v_q"], "V"), eng(SELECT_FAR * m["v_q"], "V"), said(typ)))
            if typ.get("verdict") is not None:
                lines.append("                    a set's bit is on its wires %s after its clock at the latest%s" % (
                    ps(typ["verdict"]), "" if typ.get("selects") is None else
                    ", with the other set's comparators after %s" % ps(typ["selects"])))
        else:
            lines.append("  selection         %s" % said(typ))
        lines.append("                    fast corner: %s; slow corner: %s" % (said(sel["fast"]), said(sel["slow"])))
        for corner in ("typical", "slow"):
            for r in sel.get("slower", {}).get(corner, []):
                lines.append("                    %s corner at %s: %s" % (corner, eng(r.get("rate", 0.0), "b/s"), said(r)))
    lines += _lane_lines(m.get("lane"), s.rate, laid)
    return lines


def summary(record, design):
    """The twin's record as text."""
    m, lay = record["measured"], record.get("layout")
    lines = ["%s" % record["subckt"],
             "  what it is        %d comparators in two sets that take alternate symbols, 6 keepers of a set's wires," % (
                 3 * 2 * len(design.contexts)),
             "                    %d bits of memory for the comparators' trims;" % (3 * 2 * len(design.contexts) * TRIM_BITS),
             "                    %s" % ", ".join("%d %s" % (k, c.replace("sg13g2_", ""))
                                                   for c, k in sorted(record["cells"].items()))]
    if m:
        lines += _report(m, record, design)
        if m.get("cover"):
            c = m["cover"]
            lines.append("  covers            %.0f um^2: the comparators' and keepers' transistors as the PDK's generators draw"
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
        said = [pdk_lvs.text(lay[k]["stream"]) for k in ("decision", "c", "q")]
        lines.append("  the PDK's LVS     %s" % (said[0] if len(set(said)) == 1 else
                                                 "%s; a comparator alone: %s; an offset one: %s" % tuple(said)))
        if lay.get("measured"):
            lines.append("  from the layout")
            lines += _report(lay["measured"], record, design, laid=True)
    return "\n".join(lines)
