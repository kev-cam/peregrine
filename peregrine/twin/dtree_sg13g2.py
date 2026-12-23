# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Standard-cell twin of the deserializer's tree on IHP SG13G2.

The twin is the PDK's own standard cells (sg13g2_stdcell), cell for cell
what <name>_dtree.v describes: for each 1:2 cell a latch and two
flip-flops, and a flip-flop for each divided clock.  As in the serializer's
tree, the clock is taken where it gives each path its time:

  * Stage 1 has the clock through a buffer, and the first divider has it
    inverted from the pin, a buffer's delay earlier.  Stage 2 then takes
    stage 1's two streams about half way between their changes.
  * The first divider is two flip-flops with one input: one goes round the
    loop that divides, and the other drives stage 2.
  * Each later divider is clocked by the inverter of the one before, so its
    clock changes while the stage before holds its outputs.

It is run on ngspice with the cells' own transistor netlists and the PDK's
models.  Its bits come from an ideal source, a pseudo-random sequence with
edges of the clock's own length, and its clock is ideal: the words it gives,
read on the falling edge of its word clock, must be that sequence, each
where the one before left off.  The runs also say where in a bit the clock's
edge may be.

Nothing is placed or wired: no wire capacitance, no clock tree beyond the
buffers here.  Each output has a small load.
"""

import os

import numpy as np

from ..pdk import sg13g2
from ..spec import eng
from . import ngspice, stdcell_sg13g2 as std
from .stdcell_sg13g2 import FF, DIV, LATCH_HIGH, CLOCK_IN, FAN, TIE, INV, FAN_LOAD, PIN, OUT_LOAD, CORNERS, Cells

TITLE = "The deserializer's tree"
CLOCK_NOT = "sg13g2_inv_2"          # the first divider's clock, from the pin
# Where in a bit the clock's edge is tried: so much of a bit after the bit begins.
LEADS = (0.0, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875)


def netlist(sub, word, pins, note=""):
    """(SPICE text of the tree for words of `word` bits, {cell: how many}).

    Ports: clk d wclk w0 .. w<word-1> vdd vss, as <name>_dtree.v has them.
    """
    k = word.bit_length() - 1
    if word != 1 << k or k < 1:
        raise ValueError("a tree gives words of 2, 4, 8, 16 ... bits")
    c = Cells(pins)
    c.add("tie", TIE, L_HI="hi")
    c.add("cks", CLOCK_IN, A="clk", X="ck_s")
    if k > 1:
        c.add("ckn", CLOCK_NOT, A="clk", Y="ck_n")
    # Dividers: c<j>q changes on each falling edge of stage j-1's clock.  The first keeps
    # its loop to itself (c2t), and a second flip-flop with the same input drives stage 2.
    for j in range(2, k + 1):
        own = "c2t" if j == 2 else "c%dq" % j
        c.add("div%d" % j, FF if j == 2 else DIV, CLK="ck_n" if j == 2 else "c%dn" % (j - 1), D="c%dn" % j,
              Q=own, RESET_B="hi")
        c.add("dvn%d" % j, INV, A=own, Y="c%dn" % j)
        if j == 2:
            c.add("drv2", DIV, CLK="ck_n", D="c2n", Q="c2q", RESET_B="hi")

    def clocks(j, cells):
        """The clock of each of a stage's cells."""
        if j == 1:
            return ["ck_s"]
        if j == 2:
            return ["c2q"] * cells
        n = max(1, int(np.ceil(cells * (2 * PIN["ff"] + PIN["latch"]) / FAN_LOAD)))
        for i in range(n):
            c.add("cb%d_%d" % (j, i), FAN, A="c%dq" % j, X="c%d_%d" % (j, i))
        return ["c%d_%d" % (j, r * n // cells) for r in range(cells)]

    def stream(j, r):
        """Stream r of the 2**j that stage j gives: the earlier of each cell's two (o) for
        the first half, the later (e) for the second; the last stage's are the word."""
        if j == k:
            return "w%d" % r
        cells = 1 << (j - 1)
        return "o%d_%d" % (j, r) if r < cells else "e%d_%d" % (j, r - cells)

    for j in range(1, k + 1):
        cells = 1 << (j - 1)
        for r, ck in enumerate(clocks(j, cells)):
            a = "d" if j == 1 else stream(j - 1, r)
            t = "%d_%d" % (j, r)
            c.add("m" + t, LATCH_HIGH, GATE=ck, D=a, Q="m" + t)
            c.add("o" + t, FF, CLK=ck, D="m" + t, Q=stream(j, r), RESET_B="hi")
            c.add("e" + t, FF, CLK=ck, D=a, Q=stream(j, r + cells), RESET_B="hi")
    c.add("wck", FAN, A="c%dq" % k if k > 1 else "ck_s", X="wclk")
    return c.subckt(sub, ["clk", "d", "wclk"] + ["w%d" % i for i in range(word)] + ["vdd", "vss"], TITLE, note)


def stream(n):
    """The bench's bits: n of a pseudo-random sequence (x^7 + x^6 + 1)."""
    s, out = 0x5A, []
    for _ in range(n):
        b = ((s >> 6) ^ (s >> 5)) & 1
        out.append(b)
        s = ((s << 1) | b) & 0x7F
    return out


def _place(bits, sent):
    """Where the list `bits` is in the list `sent`, or -1."""
    if len(set(bits)) < 2:
        return -1
    return "".join(map(str, sent)).find("".join(map(str, bits)))


def simulate(sub, tree_text, word, rate, twins_dir, pdk_root=None, corner="typical", words=24, lead=0.5):
    """Run the tree at `rate` bit/s on ngspice: what it gave and drew.

    lead: where in a bit the clock's edge is, as a share of the bit after
    the bit begins.

    Returns dict(ok, words, power, word_clock_bits, lead, ...).
    """
    lib, v_rel, temp = CORNERS[corner]
    vdd = sg13g2.VDD * v_rel
    ui = 1.0 / rate
    edge = min(30e-12, 0.1 * ui)
    t0, skip = 4 * ui, 8 * word * ui
    sent = stream(int(round((t0 + skip) / ui)) + (words + 2) * word + 8)
    # The clock's edges are half way up their ramps at t0 + edge / 2 + n ui, and bit n
    # begins `lead` of a bit before the n-th: so do the data's edges.
    points, level = ["0 %g" % (vdd * sent[0])], sent[0]
    for i in range(1, len(sent)):
        if sent[i] != level:
            t = t0 + edge / 2.0 + (i - lead) * ui
            points.append("%.6g %g %.6g %g" % (t - edge / 2.0, vdd * level, t + edge / 2.0, vdd * sent[i]))
            level = sent[i]
    lines = [
        '.include "%s"' % std.library_files(pdk_root)[0],
        tree_text,
        "vdd vdd 0 %g" % vdd,
        # At half the bit rate: a bit for each edge.
        "vclk clk 0 pulse(0 %g %.6g %.6g %.6g %.6g %.6g)" % (vdd, t0, edge, edge, ui - edge, 2 * ui),
        "vd d 0 pwl(%s)" % " ".join(points),
        "xtree clk d wclk %s vdd 0 %s" % (" ".join("w%d" % i for i in range(word)), sub),
        "cwck wclk 0 %g" % OUT_LOAD,
    ] + ["cw%d w%d 0 %g" % (i, i, OUT_LOAD) for i in range(word)] + std.start_dividers("xtree", word, vdd)
    t, v = ngspice.waves("\n".join(lines), ["v(w%d)" % i for i in range(word)] + ["v(wclk)", "i(vdd)"], ui / 100.0,
                         t0 + skip + words * word * ui, os.path.join(twins_dir, "ngspice-osdi"),
                         pdk_root, corner=lib, temp=temp)
    w, wclk, i_vdd = v[:word], v[word], v[word + 1]
    span = (t >= t0 + skip) & (t <= t0 + skip + (words - 1) * word * ui)
    power = float(-vdd * std.area_under(i_vdd[span], t[span]) / (t[span][-1] - t[span][0]))
    out = dict(ok=False, words=0, power=power, word_clock_bits=0.0, rate=rate, corner=corner, vdd=vdd, temp=temp,
               lead=lead)
    # A word is new on the rising edge of the word clock: it is read on the falling one.
    take = std.falls(t, wclk, vdd / 2.0)
    take = take[take > t0 + skip]
    if len(take) < 4:
        return out
    got = [int(np.interp(x, t, w[i]) > vdd / 2.0) for x in take for i in range(word)]
    out.update(word_clock_bits=float(np.mean(np.diff(take)) / ui))
    if _place(got, sent) >= 0:
        out.update(ok=True, words=len(take))
    return out


def window(runs):
    """The longest run of places, one after another, at which the tree
    worked: (first lead, last lead), or None.  `runs` are the tries, each
    with its lead."""
    best, cur = [], []
    for m in sorted(runs, key=lambda m: m["lead"]):
        cur = cur + [m["lead"]] if m["ok"] else []
        if len(cur) > len(best):
            best = cur
    return (best[0], best[-1]) if best else None


MID = 0.5        # where the edge is in every other run: the middle of the bit


def _more_runs(s):
    """Where in a bit the clock's edge may be: the tree at the rate with the
    edge at each of LEADS (the run at the rate is the one in the middle)."""
    return [dict(rate=s.rate, lead=lead) for lead in LEADS if lead != MID]


def _more_record(at_rate, runs):
    return dict(leads=sorted(runs + [dict(at_rate, lead=MID)], key=lambda m: m["lead"]))


def _extra_lines(m, s):
    if not m.get("leads"):
        return []
    w = window(m["leads"])
    ui = 1.0 / s.rate
    if w is None:
        return []
    tried = "tried at every eighth of a bit"
    if w[0] == w[1]:
        return ["  clock's edge      only %g of a bit after the bit begins (%s)" % (w[0], tried)]
    return ["  clock's edge      may be from %g to %g of a bit after the bit begins: over %s of its %s (%s)" % (
        w[0], w[1], eng((w[1] - w[0]) * ui, "s"), eng(ui, "s"), tried)]


def _wanted(s):
    if s.des != "tree":
        raise ValueError("this IP's deserializer is a shift register: generate it with --des tree")


def _simulate(sub, text, s, rate, twins_dir, pdk_root, corner, lead=MID):
    return simulate(sub, text, s.word, rate, twins_dir, pdk_root, corner, lead=lead)


KIND = std.Kind(
    "dtree", TITLE, "deserializes", "deserialize", _wanted,
    netlist=lambda sub, s, pins: netlist(sub, s.word, pins),
    simulate=_simulate,
    said=lambda m, s: "%d words of the bench's bits, each where the one before left off" % m["words"],
    brief=lambda m: None,
    not_in_cells="wires, a clock tree beyond its own buffers, whatever makes its bits and its clock",
    not_in_layout="capacitance between wires, the supplies' own resistance, whatever makes its bits and its clock",
    more_runs=_more_runs, more_record=_more_record, extra_lines=_extra_lines)


def build(ip_dir, name, design, pdk_root=None, log=print, layout=False, run=True):
    """Write the twin of an IP's deserializer tree and run it on ngspice (stdcell_sg13g2.build)."""
    return std.build(KIND, ip_dir, name, design, pdk_root, log, layout, run)


def summary(record, design):
    """The twin's record as text."""
    return std.summary(KIND, record, design)
