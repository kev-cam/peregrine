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

import json
import os
import re

import numpy as np

from ..pdk import sg13g2
from ..spec import eng
from . import ngspice, twin_paths

PROCESS = "sg13g2"
LIBRARY = "sg13g2_stdcell"

# A divider is a flip-flop with its output inverted to its input.  (The
# library's flip-flop with both outputs and this drive, dfrbp_2, is one the
# PDK keeps out of place and route.)
FF, DIV, LATCH, MUX = "sg13g2_dfrbpq_1", "sg13g2_dfrbpq_2", "sg13g2_dllrq_1", "sg13g2_mux2_1"
CLOCK_IN, CLOCK_TAP, FAN, TIE, INV = "sg13g2_buf_4", "sg13g2_buf_2", "sg13g2_buf_4", "sg13g2_tiehi", "sg13g2_inv_1"
FAN_LOAD = 60e-15               # F, what one FAN buffer is given to drive
PIN = {"ff": 2.8e-15, "latch": 2.2e-15, "mux": 5.1e-15}     # F: a clock, a gate and a select pin
OUT_LOAD = 5e-15                # F on the serial output in the bench

# The word source's feedback: taps of a shift register that goes through
# every state but one.
TAPS = {2: (2, 1), 4: (4, 3), 8: (8, 6, 5, 4), 16: (16, 15, 13, 4), 32: (32, 22, 2, 1), 64: (64, 63, 61, 60)}

# The corners the cells are characterized at: the transistors', the supply
# as a share of the nominal one, and the temperature in C.
CORNERS = {"typical": ("mos_tt", 1.0, 27.0), "slow": ("mos_ss", 0.9, 125.0), "fast": ("mos_ff", 1.1, -40.0)}


def library_files(pdk_root=None):
    """(the cells' SPICE netlists, their typical-corner Liberty file)."""
    base = os.path.join(sg13g2.pdk_root(pdk_root), sg13g2.PDK, "libs.ref", LIBRARY)
    return (os.path.join(base, "spice", LIBRARY + ".spice"),
            os.path.join(base, "lib", LIBRARY + "_typ_1p20V_25C.lib"))


def cell_pins(pdk_root=None):
    """{cell: its pins in the order of its subckt}."""
    with open(library_files(pdk_root)[0]) as f:
        text = f.read()
    return {m.group(1): m.group(2).split() for m in re.finditer(r"^\.subckt\s+(\S+)\s+(.*)$", text, re.M | re.I)}


def cell_areas(pdk_root=None):
    """{cell: its area in m^2}, from the Liberty file."""
    with open(library_files(pdk_root)[1]) as f:
        text = f.read()
    return {m.group(1): 1e-12 * float(m.group(2))
            for m in re.finditer(r"cell\s*\(\s*\"?(\w+)\"?\s*\)\s*\{\s*area\s*:\s*([\d.]+)", text)}


class _Cells:
    """A subckt being put together from the library's cells."""

    def __init__(self, pins):
        self.pins, self.lines, self.count = pins, [], {}

    def add(self, name, cell, **nets):
        want = [p for p in self.pins[cell] if p not in ("VDD", "VSS")]
        if sorted(want) != sorted(nets):
            raise ValueError("%s (%s): its pins are %s, not %s" % (name, cell, want, sorted(nets)))
        self.lines.append("x%s %s %s" % (name, " ".join({"VDD": "vdd", "VSS": "vss"}.get(p) or nets[p]
                                                        for p in self.pins[cell]), cell))
        self.count[cell] = self.count.get(cell, 0) + 1


def netlist(sub, word, pins, note=""):
    """(SPICE text of the tree for words of `word` bits, {cell: how many}).

    Ports: clk w0 .. w<word-1> wclk d vdd vss, as <name>_tree.v has them.
    """
    k = word.bit_length() - 1
    if word != 1 << k or k < 1:
        raise ValueError("a tree takes words of 2, 4, 8, 16 ... bits")
    c = _Cells(pins)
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
    ports = ["clk"] + ["w%d" % i for i in range(word)] + ["wclk", "d", "vdd", "vss"]
    text = ("* The serializer's multiplexer tree as %s cells (IHP SG13G2), written by pgrin.\n"
            "* Simulate it with the cells' netlists, %s.spice of the PDK, and the PDK's models.\n%s"
            ".subckt %s %s\n%s\n.ends\n" % (LIBRARY, LIBRARY, note, sub, " ".join(ports), "\n".join(c.lines)))
    return text, dict(c.count)


def as_verilog(text, pins):
    """The subckt `text` (as `netlist` writes it) as a Verilog module of the
    same cells, for place and route: the supplies are left to the tool."""
    head = re.search(r"^\.subckt\s+(\S+)\s+(.*)$", text, re.M)
    ports = [p for p in head.group(2).split() if p not in ("vdd", "vss")]
    inst, nets = [], set()
    for line in text.splitlines():
        if not line.startswith("x"):
            continue
        f = line.split()
        conn = [(pin, net) for pin, net in zip(pins[f[-1]], f[1:-1]) if pin not in ("VDD", "VSS")]
        nets.update(net for _, net in conn)
        inst.append("  %s %s (%s);" % (f[-1], f[0][1:], ", ".join(".%s(%s)" % c for c in conn)))
    outs = {net for line in text.splitlines() if line.startswith("x")
            for pin, net in zip(pins[line.split()[-1]], line.split()[1:-1]) if pin in ("Q", "Q_N", "X", "Y", "L_HI")}
    lines = ["module %s (%s);" % (head.group(1), ", ".join(ports))]
    lines += ["  %s %s;" % ("output" if p in outs else "input", p) for p in ports]
    lines += ["  wire %s;" % n for n in sorted(nets - set(ports))]
    return "\n".join(lines + inst + ["endmodule", ""])


def source(sub, word, pins):
    """SPICE text of the bench's word source: a shift register fed the
    inverted sum of its taps, a step on each falling edge of its clock.  From
    reset it holds zero, which is one of the states it goes through.

    Ports: ck rstb s0 .. s<word-1> vdd vss.
    """
    c = _Cells(pins)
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


_area_under = getattr(np, "trapezoid", None) or np.trapz


def _crossings(t, v, level):
    s = v > level
    i = np.nonzero(s[1:] != s[:-1])[0]
    return t[i] + (level - v[i]) * (t[i + 1] - t[i]) / (v[i + 1] - v[i])


def read_bits(t, d, ui, t_from, vdd):
    """The bits of `d` from t_from on, each read half a bit after where the
    edges fall: (bits, width of the eye in s, its height in V where it is
    read), or None if d does not move.  The width is the bit less the spread
    of its edges."""
    x = _crossings(t, d, vdd / 2.0)
    x = x[x > t_from]
    if len(x) < 4:
        return None
    phase = np.angle(np.mean(np.exp(2j * np.pi * x / ui))) / (2.0 * np.pi) * ui
    off = (x - phase + ui / 2.0) % ui - ui / 2.0
    first = int(np.ceil((t_from - phase) / ui))
    last = int(np.floor((t[-1] - phase) / ui)) - 1
    level = np.interp(phase + (np.arange(first, last) + 0.5) * ui, t, d)
    bits = (level > vdd / 2.0).astype(int)
    ones, zeros = level[bits == 1], level[bits == 0]
    height = (ones.min() if len(ones) else vdd) - (zeros.max() if len(zeros) else 0.0)
    return bits, float(ui - (off.max() - off.min())), float(height)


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
    k = word.bit_length() - 1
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
    if k > 1:
        # The dividers have no reset: start each one way or the other.
        lines.append(".nodeset v(xtree.c2t)=0 " + " ".join("v(xtree.c%dq)=0 v(xtree.c%dn)=%g" % (j, j, vdd)
                                                            for j in range(2, k + 1)))
    t, (d, wclk, i_vdd) = ngspice.waves("\n".join(lines), ["v(d)", "v(wclk)", "i(vdd)"], ui / 100.0,
                                        t0 + skip + words * word * ui, os.path.join(twins_dir, "ngspice-osdi"),
                                        pdk_root, corner=lib, temp=temp)
    span = (t >= t0 + skip) & (t <= t0 + skip + (words - 1) * word * ui)
    power = float(-vdd * _area_under(i_vdd[span], t[span]) / (t[span][-1] - t[span][0]))
    out = dict(ok=False, words=0, eye_width=0.0, eye_height=0.0, power=power, word_clock_bits=0.0,
               rate=rate, corner=corner, vdd=vdd, temp=temp)
    got = read_bits(t, d, ui, t0 + skip, vdd)
    if got is None:
        return out
    bits, width, height = got
    n = in_order(bits, word)
    wck = _crossings(t, wclk, vdd / 2.0)
    wck = wck[wck > t0 + skip]
    out.update(ok=n > 0, words=n, eye_width=width, eye_height=height,
               word_clock_bits=float(2.0 * np.mean(np.diff(wck)) / ui) if len(wck) > 2 else 0.0)
    return out


def _measure(sub, text, s, twins_dir, pdk_root, log, what):
    """Run a subckt of the tree at the IP's rate, at faster ones until it
    fails, and at the slow and fast corners (and where one of those fails, at
    three quarters and at half the rate).  Six to nine runs."""
    def run(rate, corner="typical"):
        try:
            m = simulate(sub, text, s.word, rate, twins_dir, pdk_root, corner)
        except ValueError as e:
            log("  %s, %s, %s corner: %s" % (what, eng(rate, "b/s"), corner, str(e).splitlines()[0]))
            return dict(ok=False, words=0, eye_width=0.0, eye_height=0.0, power=0.0, word_clock_bits=0.0,
                        rate=rate, corner=corner, failed=str(e).splitlines()[0])
        log("  %s, %s, %s corner: %s" % (what, eng(rate, "b/s"), corner,
                                         "serializes, eye %s wide" % eng(m["eye_width"], "s") if m["ok"]
                                         else "does not serialize"))
        return m

    at_rate = run(s.rate)
    faster = []
    if at_rate["ok"]:
        for step_up in (1.125, 1.25, 1.375, 1.5):
            faster.append(run(step_up * s.rate))
            if not faster[-1]["ok"]:
                break
    corners = {}
    for c in ("slow", "fast"):
        corners[c] = run(s.rate, c)
        # Where it does not serialize at the rate: whether it does at three quarters of it, or at half.
        corners[c]["slower"] = []
        if at_rate["ok"] and not corners[c]["ok"]:
            for step_down in (0.75, 0.5):
                corners[c]["slower"].append(run(step_down * s.rate, c))
                if corners[c]["slower"][-1]["ok"]:
                    break
    return dict(at_rate=at_rate, faster=faster, corners=corners)


def build(ip_dir, name, design, pdk_root=None, log=print, layout=False, run=True):
    """Write the twin of an IP's tree and run it on ngspice.

    layout: also place and route it and extract the circuit from the layout
    (tree_layout: needs OpenROAD and layopt).  A layout made before is kept,
    and whichever there is, is run as the cells are.
    run: False writes the twin, and its layout if asked for, and runs
    nothing: the runs can be made later, or on another machine.
    """
    s = design.spec
    if s.ser != "tree":
        raise ValueError("this IP's serializer is a shift register: generate it with --ser tree")
    if run and not ngspice.available():
        raise ValueError("the tree's twin is run on ngspice: ngspice and openvaf-r are needed "
                         "(--no-run writes it without running it)")
    twins_dir = os.path.join(ip_dir, "twins")
    os.makedirs(twins_dir, exist_ok=True)
    path, sub = twin_paths(ip_dir, name, "tree", PROCESS)
    pins = cell_pins(pdk_root)
    text, count = netlist(sub, s.word, pins)
    areas = cell_areas(pdk_root)
    area = sum(areas[c] * n for c, n in count.items())
    log("%s: %d cells, %.0f um^2 of them" % (sub, sum(count.values()), 1e12 * area))
    with open(path, "w") as f:
        f.write(text)
    record = dict(block="tree", process=PROCESS, subckt=sub, file=os.path.basename(path), library=LIBRARY,
                  cells=count, area=area, measured=None, layout=None)
    old = os.path.join(twins_dir, sub + ".json")
    if layout:
        from . import tree_layout
        if not tree_layout.available():
            raise ValueError("a layout needs openroad on PATH and layopt (set PGRIN_LAYOPT to the directory "
                             "that holds the package)")
        record["layout"] = tree_layout.build(twins_dir, sub, text, 2.0 / s.rate, pdk_root, log)
    elif os.path.isfile(old):
        # A layout made before, if it was of this netlist.
        with open(old) as f:
            before = json.load(f)
        if before.get("layout") and before.get("cells") == count and os.path.isfile(
                os.path.join(twins_dir, before["layout"]["file"])):
            record["layout"] = dict(before["layout"], measured=None)
    if run:
        record["measured"] = _measure(sub, text, s, twins_dir, pdk_root, log, "cells")
        if record["layout"]:
            with open(os.path.join(twins_dir, record["layout"]["file"])) as f:
                deck = f.read()
            record["layout"]["measured"] = _measure(record["layout"]["subckt"], deck, s, twins_dir, pdk_root, log,
                                                    "layout")
    with open(old, "w") as f:
        json.dump(record, f, indent=1)
        f.write("\n")
    return record


def _eye(m, ui):
    return "eye %s of %s wide, %.2f V high" % (eng(m["eye_width"], "s"), eng(ui, "s"), m["eye_height"])


def _measured(m, s, first):
    """A set of runs as lines of the summary; `first` labels the first."""
    a = m["at_rate"]
    lines = []
    if a["ok"]:
        lines += [
            "  %-17s at %s it serializes: %d of the source's words in order, %s" % (
                first, eng(s.rate, "b/s"), a["words"], _eye(a, 1.0 / s.rate)),
            "  supply            %s at %s: %s a bit" % (eng(a["power"], "W"), eng(a["vdd"], "V"),
                                                        eng(a["power"] / s.rate, "J")),
        ]
    else:
        lines.append("  %-17s at %s it DOES NOT SERIALIZE%s" % (first, eng(s.rate, "b/s"),
                                                               ": " + a["failed"] if a.get("failed") else ""))
    good = [f for f in m["faster"] if f["ok"]]
    bad = [f for f in m["faster"] if not f["ok"]]
    if good or bad:
        lines.append("  faster            %s" % "; ".join(
            (["serializes at %s (%s)" % (eng(good[-1]["rate"], "b/s"), _eye(good[-1], 1.0 / good[-1]["rate"]))]
             if good else []) + (["not at %s" % eng(bad[0]["rate"], "b/s")] if bad else ["nothing faster was tried"])))
    for c in ("slow", "fast"):
        r = m["corners"].get(c)
        if r:
            lib, v_rel, temp = CORNERS[c]
            lines.append("  %-17s %s at %s (%s transistors, %s, %g C)" % (
                c + " corner", ("serializes, " + _eye(r, 1.0 / s.rate)) if r["ok"] else "does not serialize",
                eng(s.rate, "b/s"), lib[4:], eng(sg13g2.VDD * v_rel, "V"), temp))
            low = [x for x in r.get("slower", []) if x["ok"]]
            if low:
                lines.append("                    it does at %s (%s)" % (eng(low[0]["rate"], "b/s"),
                                                                         _eye(low[0], 1.0 / low[0]["rate"])))
            elif r.get("slower"):
                lines.append("                    nor at %s" % eng(r["slower"][-1]["rate"], "b/s"))
    return lines


def summary(record, design):
    """The twin's record as text."""
    s = design.spec
    count = record["cells"]
    lines = [
        "%s" % record["subckt"],
        "  cells             %d of %s: %s" % (
            sum(count.values()), record["library"],
            ", ".join("%d %s" % (n, c.replace("sg13g2_", "")) for c, n in sorted(count.items(), key=lambda z: -z[1]))),
        "  they cover        %.0f um^2, one beside another" % (1e12 * record["area"]),
    ]
    if record.get("measured"):
        lines += _measured(record["measured"], s, "as cells")
        lines.append("  not in that       wires, a clock tree beyond its own buffers, an output driver")
    else:
        lines.append("  as cells          not run yet: `pgrin twin DIR tree` runs it")
    lay = record.get("layout")
    if lay:
        p, x, o = lay["place_and_route"], lay["extracted"], lay["stream"]
        lines += [
            "  layout            %.1f x %.1f um, %.0f um^2; its rows %d%% cells; %.0f um of wire; %s" % (
                1e6 * p["die"][0], 1e6 * p["die"][1], 1e12 * p["die"][0] * p["die"][1],
                round(100 * (p["utilization"] or 0)), 1e6 * (p["wire_length"] or 0),
                "routed with no violations" if p["violations"] == 0 else "%s ROUTING VIOLATIONS" % p["violations"]),
            "  design rules      %s" % ("clean by the PDK's KLayout deck (its density rules left out)" if o["drc_clean"]
                                        else "not checked" if o["drc_clean"] is None else "VIOLATIONS by the PDK's KLayout deck"),
            "  extracted         %d transistors, %s the twin's netlist; %s of wiring to the substrate" % (
                x["transistors"], "the same as" if x["matches"] else "NOT THE SAME AS", eng(x["wiring"], "F")),
        ]
        if lay.get("measured"):
            lines += _measured(lay["measured"], s, "from the layout")
            lines.append("  not in that       capacitance between wires, the supplies' own resistance, an output driver")
        else:
            lines.append("  from the layout   not run yet: `pgrin twin DIR tree` runs it")
    else:
        lines.append("  layout            none: `pgrin twin DIR tree --layout` makes one (OpenROAD, layopt)")
    return "\n".join(lines)
