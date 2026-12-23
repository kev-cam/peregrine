# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Standard-cell twin of the pattern generator on IHP SG13G2, with the
serializer's tree it sends through.

The twin is the PDK's own standard cells (sg13g2_stdcell): the flip-flops
and exclusive-NOR gates of <name>_pat.v, which make a word of the pattern
for each word clock, and the cells of the serializer's tree (tree_sg13g2)
that send it, in one subckt: a clock at half the bit rate and a reset go in,
and the pattern comes out a bit at a time.  The pattern's flip-flops step on
the falling edge of the tree's word clock, half a word from where the tree
takes the word.

It is run on ngspice with the cells' own transistor netlists and the PDK's
models: the bits that come out must each be the inverse of the sum of the
two that make it (peregrine.pattern).

Nothing is placed or wired: no wire capacitance, no clock tree beyond the
buffers here, no output driver.  The framer a repair puts between the two
is not in cells, so there is no twin for an IP with one.
"""

import os

import numpy as np

from .. import pattern
from ..pdk import sg13g2
from . import ngspice, stdcell_sg13g2 as std, tree_sg13g2
from .stdcell_sg13g2 import FF, FAN, FAN_LOAD, PIN, OUT_LOAD, CORNERS, Cells

TITLE = "The pattern generator and the serializer's tree"
STEP_CLOCK = "sg13g2_inv_2"         # the word clock inverted: the pattern steps on its falling edge
GATE = "sg13g2_xnor2_1"


def netlist(sub, word, order, pins, note=""):
    """(SPICE text of the generator of the pattern of `order` with the tree
    for words of `word` bits, {cell: how many}).

    Ports: clk rstb wclk d vdd vss.  rstb low holds the pattern at its
    start, all zeros.
    """
    c = Cells(pins)
    tree_sg13g2.tree_cells(c, word)
    n = pattern.length(order, word)
    c.add("gckb", STEP_CLOCK, A="wclk", Y="g_ckb")
    # The flip-flops' clock: the inverter alone, or buffers after it where they are many.
    bufs = int(np.ceil(n * PIN["ff"] / FAN_LOAD))
    if bufs > 1:
        for i in range(bufs):
            c.add("gcb%d" % i, FAN, A="g_ckb", X="g_ck%d" % i)

    def held(j):
        """The bit made j + 1 places before the next word: the word's own for the latest."""
        return "w%d" % (word - 1 - j) if j < word else "g_a%d" % j

    def source(kind, i):
        return held(i) if kind == "a" else "g_x%d" % i

    for i, (a, b) in enumerate(pattern.terms(order, word)):
        c.add("gx%d" % i, GATE, A=source(*a), B=source(*b), Y="g_x%d" % i)
    for j in range(n):
        c.add("ga%d" % j, FF, CLK="g_ck%d" % (j * bufs // n) if bufs > 1 else "g_ckb",
              D="g_x%d" % (word - 1 - j) if j < word else held(j - word), Q=held(j), RESET_B="rstb")
    return c.subckt(sub, ["clk", "rstb", "wclk", "d", "vdd", "vss"], TITLE, note)


def simulate(sub, text, word, order, rate, twins_dir, pdk_root=None, corner="typical", words=24):
    """Run the generator at `rate` bit/s on ngspice: what it sent and drew.

    Returns dict(ok, words, bits, eye_width, eye_height, power, word_clock_bits, ...).
    """
    lib, v_rel, temp = CORNERS[corner]
    vdd = sg13g2.VDD * v_rel
    ui = 1.0 / rate
    edge = min(30e-12, 0.1 * ui)
    t0, skip = 4 * ui, 8 * word * ui
    # Long enough to tell the pattern by: several times the bits one of its bits is made from, and
    # some tens more.
    words = max(words, -(-(64 + 4 * order) // word))
    lines = [
        '.include "%s"' % std.library_files(pdk_root)[0],
        text,
        "vdd vdd 0 %g" % vdd,
        # At half the bit rate: a bit for each edge.
        "vclk clk 0 pulse(0 %g %.6g %.6g %.6g %.6g %.6g)" % (vdd, t0, edge, edge, ui - edge, 2 * ui),
        "vrst rstb 0 pwl(0 0 %.6g 0 %.6g %g)" % (2 * word * ui, 2 * word * ui + 50e-12, vdd),
        "xpat clk rstb wclk d vdd 0 %s" % sub,
        "cd d 0 %g" % OUT_LOAD,
        "cwck wclk 0 %g" % OUT_LOAD,
    ] + std.start_dividers("xpat", word, vdd)
    t, (d, wclk, i_vdd) = ngspice.waves("\n".join(lines), ["v(d)", "v(wclk)", "i(vdd)"], ui / 100.0,
                                        t0 + skip + words * word * ui, os.path.join(twins_dir, "ngspice-osdi"),
                                        pdk_root, corner=lib, temp=temp)
    span = (t >= t0 + skip) & (t <= t0 + skip + (words - 1) * word * ui)
    power = float(-vdd * std.area_under(i_vdd[span], t[span]) / (t[span][-1] - t[span][0]))
    out = dict(ok=False, words=0, bits=0, eye_width=0.0, eye_height=0.0, power=power, word_clock_bits=0.0,
               rate=rate, corner=corner, vdd=vdd, temp=temp)
    got = std.read_bits(t, d, ui, t0 + skip, vdd)
    if got is None:
        return out
    bits, width, height = got
    good, counted = pattern.follows([int(b) for b in bits], order)
    wck = std.crossings(t, wclk, vdd / 2.0)
    wck = wck[wck > t0 + skip]
    out.update(ok=counted >= 2 * order and good == counted and len(set(bits.tolist())) > 1,
               words=good // word, bits=good if good == counted else 0, eye_width=width, eye_height=height,
               word_clock_bits=float(2.0 * np.mean(np.diff(wck)) / ui) if len(wck) > 2 else 0.0)
    return out


def _wanted(s):
    if not s.pattern:
        raise ValueError("this IP has no pattern generator: generate it with --pattern")
    if s.ser != "tree":
        raise ValueError("the pattern generator's twin sends through the serializer's tree: generate the IP "
                         "with --ser tree")
    if s.repair:
        raise ValueError("the framer a repair puts between the pattern and the tree is not in cells: "
                         "there is no twin of the pattern generator for an IP with --repair")


KIND = std.Kind(
    "pat", TITLE, "sends its pattern", "send its pattern", _wanted,
    netlist=lambda sub, s, pins: netlist(sub, s.word, s.pattern, pins),
    simulate=lambda sub, text, s, rate, twins_dir, pdk_root, corner, **more: simulate(
        sub, text, s.word, s.pattern, rate, twins_dir, pdk_root, corner, **more),
    said=lambda m, s: "%d bits, each made of the two before it as the pattern makes them, %s" % (m["bits"], std.eye(m)),
    brief=std.eye,
    not_in_cells="wires, a clock tree beyond its own buffers, an output driver",
    not_in_layout="capacitance between wires, the supplies' own resistance, an output driver")


def build(ip_dir, name, design, pdk_root=None, log=print, layout=False, run=True):
    """Write the twin of an IP's pattern generator and run it on ngspice (stdcell_sg13g2.build)."""
    return std.build(KIND, ip_dir, name, design, pdk_root, log, layout, run)


def summary(record, design):
    """The twin's record as text."""
    return std.summary(KIND, record, design)
