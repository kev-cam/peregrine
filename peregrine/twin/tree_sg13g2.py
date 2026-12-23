# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Standard-cell twin of the serializer's multiplexer tree on IHP SG13G2.

The twin is the PDK's own standard cells (sg13g2_stdcell), cell for cell
what <name>_tree.v describes: a flip-flop for each of a 2:1 cell's inputs, a
latch, a multiplexer, and a flip-flop for each divided clock.  Two things
are in it that the Verilog has no use for, both because a bit at 4 Gb/s is
about as long as a flip-flop of this library takes:

  * The clock is taken at three taps, a buffer apart.  The first divider has
    the earliest and stage 1's flip-flops and multiplexer the latest, which
    gives the path with least time -- from the divider through stage 2's
    multiplexers to stage 1's flip-flops -- two buffers more.  Stage 1's
    latch has the middle one, so that its output changes after the
    multiplexer has left it and before it comes back.
  * Stage 2's multiplexers are switched by the divider itself; what else its
    clock drives is on a buffer.
  * The first divider is two flip-flops with one input: one goes round the
    loop that divides, with only its inverter to drive, and the other drives
    the divided clock's loads.  With the wires of a layout on it, one
    flip-flop doing both could not go round the loop in a clock period at
    5 Gb/s.

It is run on ngspice with the cells' own transistor netlists and the PDK's
models.  Its words come from a shift register with feedback, in cells of
its own on a supply of its own, clocked by the tree's word clock as the
testbench's words are; the bits that come out are read back as that
register's words, each the one that follows the one before.

Nothing is placed or wired: no wire capacitance, no clock tree beyond the
buffers here, no output driver.
"""

import os

import numpy as np

from ..pdk import sg13g2
from . import ngspice, stdcell_sg13g2 as std
from .stdcell_sg13g2 import (PROCESS, LIBRARY, FF, DIV, LATCH, MUX, CLOCK_IN, CLOCK_TAP, FAN, TIE, INV,     # noqa: F401
                             FAN_LOAD, PIN, OUT_LOAD, CORNERS, Cells, library_files, cell_pins, cell_areas,
                             as_verilog, read_bits)

TITLE = "The serializer's multiplexer tree"

# The word source's feedback: taps of a shift register that goes through
# every state but one.
TAPS = {2: (2, 1), 4: (4, 3), 8: (8, 6, 5, 4), 16: (16, 15, 13, 4), 32: (32, 22, 2, 1), 64: (64, 63, 61, 60)}


def tree_cells(c, word):
    """Add the tree for words of `word` bits to the subckt `c`: its nets are
    clk, w0 .. w<word-1>, wclk and d, and hi, a tie to the supply."""
    k = word.bit_length() - 1
    if word != 1 << k or k < 1:
        raise ValueError("a tree takes words of 2, 4, 8, 16 ... bits")
    c.add("tie", TIE, L_HI="hi")
    c.add("cke", CLOCK_IN, A="clk", X="ck_e")
    c.add("ckm", CLOCK_TAP, A="ck_e", X="ck_m")
    c.add("ckl", CLOCK_TAP, A="ck_m", X="ck_l")
    # Dividers: c<j>q changes on each rising edge of stage j-1's clock.  The first has
    # one period of the clock to go round its loop, flip-flop, inverter and back: it
    # keeps that loop to itself (c2t), and a second flip-flop with the same input
    # drives what the divided clock drives.
    for j in range(2, k + 1):
        own = "c2t" if j == 2 else "c%dq" % j
        c.add("div%d" % j, FF if j == 2 else DIV, CLK="ck_e" if j == 2 else "c%dq" % (j - 1), D="c%dn" % j,
              Q=own, RESET_B="hi")
        c.add("dvn%d" % j, INV, A=own, Y="c%dn" % j)
        if j == 2:
            c.add("drv2", DIV, CLK="ck_e", D="c2n", Q="c2q", RESET_B="hi")

    def clocks(j, cells):
        """For each of a stage's cells: its flip-flops' clock, its latch's
        gate and its multiplexer's select."""
        if j == 1:
            return [("ck_l", "ck_m", "ck_l")]
        direct = j == 2
        load = cells * (2 * PIN["ff"] + PIN["latch"] + (0.0 if direct else PIN["mux"]))
        n = max(1, int(np.ceil(load / FAN_LOAD)))
        for i in range(n):
            c.add("cb%d_%d" % (j, i), FAN, A="c%dq" % j, X="c%d_%d" % (j, i))
        buf = ["c%d_%d" % (j, r * n // cells) for r in range(cells)]
        return [(x, x, "c2q" if direct else x) for x in buf]

    for j in range(1, k + 1):
        cells = 1 << (j - 1)
        for r, (ck, gate, sel) in enumerate(clocks(j, cells)):
            a, b = (("w%d" % r, "w%d" % (r + cells)) if j == k
                    else ("s%d_%d" % (j + 1, r), "s%d_%d" % (j + 1, r + cells)))
            t = "%d_%d" % (j, r)
            c.add("p" + t, FF, CLK=ck, D=a, Q="p" + t, RESET_B="hi")
            c.add("b" + t, FF, CLK=ck, D=b, Q="b" + t, RESET_B="hi")
            c.add("n" + t, LATCH, GATE_N=gate, D="b" + t, Q="n" + t, RESET_B="hi")
            c.add("m" + t, MUX, A0="p" + t, A1="n" + t, S=sel, X="d" if j == 1 else "s" + t)
    c.add("wck", FAN, A="c%dq" % k if k > 1 else "ck_e", X="wclk")


def netlist(sub, word, pins, note=""):
    """(SPICE text of the tree for words of `word` bits, {cell: how many}).

    Ports: clk w0 .. w<word-1> wclk d vdd vss, as <name>_tree.v has them.
    """
    c = Cells(pins)
    tree_cells(c, word)
    return c.subckt(sub, ["clk"] + ["w%d" % i for i in range(word)] + ["wclk", "d", "vdd", "vss"], TITLE, note)


def source(sub, word, pins):
    """SPICE text of the bench's word source: a shift register fed the
    inverted sum of its taps, a step on each falling edge of its clock.  From
    reset it holds zero, which is one of the states it goes through.

    Ports: ck rstb s0 .. s<word-1> vdd vss.
    """
    c = Cells(pins)
    c.add("ckb", "sg13g2_inv_2", A="ck", Y="ckb")
    taps = ["s%d" % (t - 1) for t in TAPS[word]]
    net = taps[0]
    for i, t in enumerate(taps[1:-1]):
        c.add("x%d" % i, "sg13g2_xor2_1", A=net, B=t, X="f%d" % i)
        net = "f%d" % i
    c.add("xn", "sg13g2_xnor2_1", A=net, B=taps[-1], Y="fb")
    for i in range(word):
        c.add("s%d" % i, FF, CLK="ckb", D="fb" if i == 0 else "s%d" % (i - 1), Q="s%d" % i, RESET_B="rstb")
    return ".subckt %s ck rstb %s vdd vss\n%s\n.ends\n" % (
        sub, " ".join("s%d" % i for i in range(word)), "\n".join(c.lines))


def step(w, word):
    """The source's word after `w`."""
    fb = 1
    for t in TAPS[word]:
        fb ^= (w >> (t - 1)) & 1
    return ((w << 1) | fb) & ((1 << word) - 1)


def in_order(bits, word):
    """How many of the source's words the bits are, each the one that follows
    the one before, at whichever of the `word` places a word may begin; 0 if
    at none of them every word follows."""
    for r in range(word):
        ws = [sum(int(b) << i for i, b in enumerate(bits[j:j + word]))
              for j in range(r, len(bits) - word + 1, word)]
        if len(ws) > 3 and len(set(ws)) > 2 and all(step(a, word) == b for a, b in zip(ws, ws[1:])):
            return len(ws)
    return 0


def simulate(sub, tree_text, word, rate, twins_dir, pdk_root=None, corner="typical", words=24):
    """Run the tree at `rate` bit/s on ngspice: what it sent and drew.

    Returns dict(ok, words, eye_width, eye_height, power, word_clock_bits).
    """
    lib, v_rel, temp = CORNERS[corner]
    vdd = sg13g2.VDD * v_rel
    pins = cell_pins(pdk_root)
    ui = 1.0 / rate
    edge = min(30e-12, 0.1 * ui)
    t0, skip = 4 * ui, 8 * word * ui
    lines = [
        '.include "%s"' % library_files(pdk_root)[0],
        tree_text,
        source("pgrin_words", word, pins),
        "vdd vdd 0 %g" % vdd,
        "vsrc vddw 0 %g" % vdd,
        # At half the bit rate: a bit for each edge.
        "vclk clk 0 pulse(0 %g %.6g %.6g %.6g %.6g %.6g)" % (vdd, t0, edge, edge, ui - edge, 2 * ui),
        "vrst rstb 0 pwl(0 0 %.6g 0 %.6g %g)" % (2 * word * ui, 2 * word * ui + 50e-12, vdd),
        "xtree clk %s wclk d vdd 0 %s" % (" ".join("w%d" % i for i in range(word)), sub),
        "xwords wclk rstb %s vddw 0 pgrin_words" % " ".join("w%d" % i for i in range(word)),
        "cd d 0 %g" % OUT_LOAD,
    ]
    lines += std.start_dividers("xtree", word, vdd)
    t, (d, wclk, i_vdd) = ngspice.waves("\n".join(lines), ["v(d)", "v(wclk)", "i(vdd)"], ui / 100.0,
                                        t0 + skip + words * word * ui, os.path.join(twins_dir, "ngspice-osdi"),
                                        pdk_root, corner=lib, temp=temp)
    span = (t >= t0 + skip) & (t <= t0 + skip + (words - 1) * word * ui)
    power = float(-vdd * std.area_under(i_vdd[span], t[span]) / (t[span][-1] - t[span][0]))
    out = dict(ok=False, words=0, eye_width=0.0, eye_height=0.0, power=power, word_clock_bits=0.0,
               rate=rate, corner=corner, vdd=vdd, temp=temp)
    got = read_bits(t, d, ui, t0 + skip, vdd)
    if got is None:
        return out
    bits, width, height = got
    n = in_order(bits, word)
    wck = std.crossings(t, wclk, vdd / 2.0)
    wck = wck[wck > t0 + skip]
    out.update(ok=n > 0, words=n, eye_width=width, eye_height=height,
               word_clock_bits=float(2.0 * np.mean(np.diff(wck)) / ui) if len(wck) > 2 else 0.0)
    return out


def _wanted(s):
    if s.ser != "tree":
        raise ValueError("this IP's serializer is a shift register: generate it with --ser tree")


KIND = std.Kind(
    "tree", TITLE, "serializes", "serialize", _wanted,
    netlist=lambda sub, s, pins: netlist(sub, s.word, pins),
    simulate=lambda sub, text, s, rate, twins_dir, pdk_root, corner, **more: simulate(
        sub, text, s.word, rate, twins_dir, pdk_root, corner, **more),
    said=lambda m, s: "%d of the source's words in order, %s" % (m["words"], std.eye(m)),
    brief=std.eye,
    not_in_cells="wires, a clock tree beyond its own buffers, an output driver",
    not_in_layout="capacitance between wires, the supplies' own resistance, an output driver")


def build(ip_dir, name, design, pdk_root=None, log=print, layout=False, run=True):
    """Write the twin of an IP's tree and run it on ngspice (stdcell_sg13g2.build)."""
    return std.build(KIND, ip_dir, name, design, pdk_root, log, layout, run)


def summary(record, design):
    """The twin's record as text."""
    return std.summary(KIND, record, design)
