# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The expected-waveform generators on IHP SG13G2 (1.2 V CMOS).

A link's generators are one circuit: a buffer, two strings of resistors and
switches.  The twin stands for all of the link's `_pred` blocks together.

Levels.  A generator's levels are whole steps of one size (template_bits),
and the gain control scales them all alike: they are taps of a string of
unit resistors from the gain control's voltage, buffered, to ground, a
level's tap as many units up as its code.  A unit is one piece of the PDK's
polysilicon resistor.

Dither.  Every symbol the levels are a little higher or a little lower
(gd), and the change has to be over in the ticks for which the integrators
are held empty, so nothing that settles slowly may take part in it.  There
are two strings on the one buffer, one of fewer units than the gain
control's voltage is steps and one of more, so that a tap of the first is
(1 + eps) / (1 - eps) of the same tap of the second, as nearly as whole
units give; each level that is used has a line, and a switch puts the line
on its tap of the one string or of the other.

Switches.  A generator is a switch a phase, from that phase's level's line
to its output.  Two phases high at once leave the output between their two
levels, and where both are the same level, on it: the timing generator's
phases overlap once a symbol (its twin's by up to a tick and a half), which
the block, a sum of levels each times its phase, takes for two levels at
once.  The switches are narrow: what a gate's edge puts on a line is a
charge its width sets, and the line is a few tens of femtofarads.

Buffer.  The gain control is a capacitor of tens of femtofarads at about
half the supply.  An NMOS pair takes it and the strings' top; a PMOS mirror
loads the pair, and the PMOS that feeds the strings is that mirror's device
so many times over as the strings' current is the pair's, so that its gate
stands where the mirror's does and the pair is balanced: what the strings'
top is from the gain control is then what the transistors differ by, not
the circuit.  A capacitor from that gate to the strings' top keeps the loop
steady, and one from the top to ground takes what the switches put there.

What the gain loop takes up.  The strings are whole units, so the levels
are a part in a few hundred from their values, all alike; so is what is
left of the buffer's error.  The link's amplitude loop works on the gain
control until the waveforms fit, and takes that up.

Parts that are not alike.  spread() runs the twin with every transistor,
resistor and capacitor given an error of its own, by the PDK's models of
them.  The pair and the mirror are millivolts from balance, and the
strings' top is that far from the gain control: all the levels together,
which the gain loop takes up.  What it cannot take up is one level against
another, and that is the resistors': a piece of a string is a part in a
hundred from its value, and a tap some thousandths of the highest level
from its place.

The twin is the netlist only: it has no layout yet.  Its supply and the
pair's bias current are ideal sources inside it, as in the other twins,
and its resistors and capacitors are ideal elements of the values they
would be drawn to.
"""

import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .. import license_lines
from ..emit.vams import matcher_names
from ..engine import full_scale, timing_class
from ..pdk import sg13g2
from ..spec import eng
from . import ngspice, rows, twin_paths
from .stdcell_sg13g2 import CORNERS

PROCESS = "sg13g2"
VA_FILE = "psp103_sg13g2.va"
PDK_LICENSE_FILE = "LICENSE.IHP-Open-PDK"
CARD_TAG = "pr_"              # before the names of this twin's model cards: other twins bring theirs

RES_W, RES_L = 2e-6, 1e-6     # m: one unit of a string, a piece of the PDK's polysilicon resistor
UNIT = rows.rppd_value(RES_W, RES_L)
SWITCH_W = 1e-6               # m: a phase's switch, and a level line's two
TAIL = 10e-6                  # A: the pair's current, and its bias branch's
PAIR = (2e-6, 0.5e-6, 2)      # the pair's devices: width, length (m), fingers
MIRROR = (2e-6, 0.5e-6, 2)    # the mirror's
SOURCE = (2e-6, 0.5e-6, 2)    # the tail and its bias device
C_LOOP = 500e-15              # F: from the output device's gate to the strings' top
C_TOP = 1e-12                 # F: from the strings' top to ground
CTL_R = 20.0                  # ohm: what drives a phase, as the link's harness does
LOAD = 20e-15                 # F on each output in the bench: an integrator's input and the wire to it
# s: the shortest tick the twin is made for.  A line and the outputs on it come to their level
# with a time constant of some 330 ps (the taps share their strings, so the lines' capacitances
# add), and the dither's change is two ticks, less a flip-flop's delay, before it counts.
TICK = 220e-12
OFF = 0.03                    # of the highest level: the most an output may be from the block's, a window's mean
DITHER = 0.25                 # of eps: the most the dither may be from the block's
SYMBOLS = 10                  # of a run of the bench
DRAWS = 32                    # twins with parts that are not alike, at each corner (0: none)
TOGETHER = 0.10               # the most all the outputs together may then be from the block's: the gain loop takes it up
OWN = "pred."                 # before a part's name where its errors are drawn: another twin's parts have others
STEP_AT, STEP_SYMBOLS = 6, 26 # a run in which the gain control steps: when, and how long the run is


def plan(design):
    """What the generators of a link are made of: dict(matchers: [(suffix,
    the phases' set "n", "l" or "e", [the code of each phase's level])],
    used: the codes that have a line, up and down: the units of the two
    strings, lsb: a step in volts at vgn_unit).  A level of no steps is
    ground itself, and has no line.  Raises ValueError for a link the twin
    is not made for."""
    s = design.spec
    if not s.template_bits:
        raise ValueError("the generators' twin takes its levels off a string of resistors: the link's "
                         "have to be steps (--template-bits)")
    if design.tick < TICK:
        raise ValueError("the generators' twin is made for a tick of %s or more (a link of %s or less): "
                         "this link's is %s" % (eng(TICK, "s"), eng(1.0 / TICK / s.ticks, "b/s"), eng(design.tick, "s")))
    lsb = full_scale(s) / (2 ** s.template_bits - 1)
    eps = design.blocks["pred"]["eps"]
    total = design.blocks["pred"]["vgn_unit"] / lsb
    up, down = int(round(total / (1.0 + eps))), int(round(total / (1.0 - eps)))
    matchers = []
    for ctx, sym, sfx in matcher_names(design):
        codes = [int(round(v / lsb)) for v in design.levels[(ctx, sym)]]
        cls = {"late": "l", "early": "e", "nom": "n"}[timing_class(s.history, ctx, sym)]
        matchers.append((sfx, cls, codes))
    used = sorted({c for m in matchers for c in m[2]})
    if used[0] < 0 or used[-1] >= up:
        raise ValueError("the generators' twin has taps from 0 to %d steps: this link's levels go from %d to %d"
                         % (up - 1, used[0], used[-1]))
    return dict(matchers=matchers, used=used, up=up, down=down, lsb=lsb, total=total, eps=eps)


def ports(p):
    """The twin's ports: each generator's phases, the dither, the gain
    control, each generator's output."""
    return (["p%s_%d" % (sfx, k) for sfx, _, codes in p["matchers"] for k in range(len(codes))]
            + ["gd", "vgn"] + ["e%s" % sfx for sfx, _, _ in p["matchers"]])


def currents(p, vgn):
    """Amperes in the two strings with their top at vgn."""
    return vgn / (p["up"] * UNIT) + vgn / (p["down"] * UNIT)


def output_device(p, vgn):
    """The PMOS that feeds the strings: (width, length, fingers), the
    mirror's device so many times over as the strings' current at vgn is
    half the pair's."""
    k = max(1, int(round(currents(p, vgn) / (TAIL / 2.0))))
    return MIRROR[0] * k, MIRROR[1], MIRROR[2] * k


def transistors(p, vgn):
    """[(name, "p" or "n", drain, gate, source, width, length, fingers)]:
    the wells are on the supply and the substrate is ground ("vss")."""
    out = [("mb", "n", "nb", "nb", "vss") + SOURCE, ("mt", "n", "tail", "nb", "vss") + SOURCE,
           # the pair: the gain control on the side that drives the output device, the strings' top on the mirror's
           ("m1", "n", "o1", "vgn", "tail") + PAIR, ("m2", "n", "d2", "vb", "tail") + PAIR,
           ("m3", "p", "d2", "d2", "vdd") + MIRROR, ("m4", "p", "o1", "d2", "vdd") + MIRROR,
           ("mp", "p", "vb", "o1", "vdd") + output_device(p, vgn),
           ("gp", "p", "gdb", "gd", "vdd", 2e-6, 0.13e-6, 1), ("gn", "n", "gdb", "gd", "vss", 1e-6, 0.13e-6, 1)]
    for c in level_lines(p):
        out += [("su%d" % c, "n", "l%d" % c, "gd", "u%d" % c, SWITCH_W, 0.13e-6, 1),
                ("sd%d" % c, "n", "l%d" % c, "gdb", "d%d" % c, SWITCH_W, 0.13e-6, 1)]
    for sfx, _, codes in p["matchers"]:
        for k, c in enumerate(codes):
            out.append(("g%s_%d" % (sfx, k), "n", "e%s" % sfx, "p%s_%d" % (sfx, k), "l%d" % c if c else "vss",
                        SWITCH_W, 0.13e-6, 1))
    return out


def level_lines(p):
    """The levels that have a line: those used, but for ground."""
    return [c for c in p["used"] if c]


def strings(p):
    """[(name, upper node, lower node, units)]: the two strings as the
    pieces between their taps, ground upward."""
    out = []
    for tag, n in (("u", p["up"]), ("d", p["down"])):
        low, at = "vss", 0
        for c in level_lines(p) + [n]:
            node = "vb" if c == n else "%s%d" % (tag, c)
            out.append(("r%s%d" % (tag, c), node, low, c - at))
            low, at = node, c
    return out


def netlist(sub, design, note="", dialect="vamos", cards=None, vdd=None, seed=None):
    """The twin as a SPICE file.  dialect "vamos" has a model card for each
    geometry, worked out from the PDK's files (`cards`, an sg13g2.Cards,
    which the file then carries); "ngspice" the PDK's own device wrappers,
    for a run against the PDK's library.  vdd: the supply inside it, if not
    the process's.  seed: every transistor, each piece of a string and each
    capacitor is off by an error of its own, drawn with it: a transistor's
    as the PDK's models of two that are not alike have them
    (sg13g2.mos_errors()), the others' by the PDK's figures for parts of
    their size (rows.rppd_spread(), rows.mim_spread()).  The same seed is
    the same twin in either dialect."""
    p = plan(design)
    vgn = design.blocks["pred"]["vgn_unit"]
    if dialect == "vamos" and cards is None:
        cards = sg13g2.Cards(tag=CARD_TAG)

    def off(name, sigma):
        return 1.0 if seed is None else 1.0 + sigma * float(sg13g2.own(seed, OWN + name, 1)[0])

    def dev(t):
        name, kind, d, g, s_, w, l, ng = t
        nodes = ["0" if x == "vss" else x for x in (d, g, s_, "vdd" if kind == "p" else "vss")]
        card = "sg13_lv_%smos" % kind
        own = None if seed is None else sg13g2.mos_errors(kind, w, l, seed, OWN + name)
        if dialect == "ngspice":
            return sg13g2.mos_line(name, nodes[0], nodes[1], nodes[2], nodes[3], card, w, l, ng, 1, own)
        return cards.mos(name, nodes[0], nodes[1], nodes[2], nodes[3], card, w, l, ng, 1, own=own)

    t = transistors(p, vgn)
    by = {x[0]: x for x in t}
    head = [
        "* %s -- transistor twin of the expected-waveform generators, IHP SG13G2" % sub,
        "* Generated by pgrin.  Do not edit by hand.",
    ] + license_lines("*", "Apache-2.0" if dialect == "vamos" else None) + [
        note.rstrip("\n") if note else "*",
        "*",
        "* Not yet circuits: the supply and the pair's bias current are ideal sources",
        "* inside the twin, and the resistors and capacitors are ideal elements, of the",
        "* values they would be drawn to.",
    ]
    lines = [
        ".subckt %s %s" % (sub, " ".join(ports(p))),
        "vdd vdd 0 %.4g" % (sg13g2.VDD if vdd is None else vdd),
        "* the buffer: the strings' top (vb) held on the gain control",
        "ib vdd nb dc %.6g" % TAIL,
        dev(by["mb"]), dev(by["mt"]), dev(by["m1"]), dev(by["m2"]), dev(by["m3"]), dev(by["m4"]), dev(by["mp"]),
        "cc o1 vb %.6g" % (C_LOOP * off("cc", rows.mim_spread(C_LOOP))),
        "ct vb 0 %.6g" % (C_TOP * off("ct", rows.mim_spread(C_TOP))),
        "* the two strings, of %d and %d units of %s: a level's tap is its code in units from ground"
        % (p["up"], p["down"], eng(UNIT, "ohm")),
    ]
    lines += ["%s %s %s %.6g" % (n, "0" if a == "vss" else a, "0" if b == "vss" else b,
                                 k * UNIT * off(n, rows.rppd_spread(RES_W, RES_L, k)))
              for n, a, b, k in strings(p)]
    lines += ["* the dither: each level's line on its tap of the one string or of the other",
              dev(by["gp"]), dev(by["gn"])]
    lines += [dev(by["s%s%d" % (x, c)]) for c in level_lines(p) for x in "ud"]
    for sfx, cls, codes in p["matchers"]:
        lines.append("* generator %s: a switch a phase from its level's line to the output" % sfx)
        lines += [dev(by["g%s_%d" % (sfx, k)]) for k in range(len(codes))]
    lines += [".ends", ""]
    if dialect == "vamos":
        head += ["*", "* IHP SG13G2 low-voltage MOS models, typical corner, from the PDK's files.",
                 "* The parameter values are the IHP Open PDK's: Copyright 2023 IHP PDK Authors,",
                 "* licensed under the Apache License, Version 2.0",
                 "* (https://www.apache.org/licenses/LICENSE-2.0; %s beside this file)." % PDK_LICENSE_FILE,
                 "* The model source %s is the PDK's PSP 103 and keeps its own notice." % VA_FILE,
                 cards.text(VA_FILE).rstrip("\n")]
    return "\n".join(head + lines)


def in_the_link(rx, name, design):
    """The receiver with its generators as the one block the twin stands
    for: (the receiver's module, `rx` as pgrin wrote it, with the `_pred`
    blocks' instances replaced by one of `<name>_pred`, whose ports are the
    twin's; that block's port directions as a module for the simulator)."""
    import re
    p = plan(design)
    found = {}

    def take(m):
        found[m.group(1)] = dict(re.findall(r"\.(\w+)\(([^()]*)\)", m.group(2)))
        return "" if len(found) > 1 else "\0"

    text = re.sub(r"^  %s_pred(\w+) u_pred\1 \((.*?)\);\n" % re.escape(name), take, rx, flags=re.M | re.S)
    if sorted(found) != sorted(m[0] for m in p["matchers"]):
        raise ValueError("the receiver's generators are not those of the design: %s" % ", ".join(sorted(found)))
    conn = [".p%s_%d(%s)" % (sfx, k, found[sfx]["ph%d" % k]) for sfx, _, codes in p["matchers"] for k in range(len(codes))]
    first = found[p["matchers"][0][0]]
    conn += [".gd(%s)" % first["gd"], ".vgn(%s)" % first["vgn"]]
    conn += [".e%s(%s)" % (sfx, found[sfx]["out"]) for sfx, _, _ in p["matchers"]]
    per = 8
    inst = "  %s_pred u_pred (%s);\n" % (name, ",\n      ".join(", ".join(conn[i:i + per]) for i in range(0, len(conn), per)))
    text = text.replace("\0", inst, 1)
    names = ports(p)
    outs = {"e%s" % m[0] for m in p["matchers"]}
    shell = "\nmodule %s_pred (%s);\n%sendmodule\n" % (
        name, ", ".join(names), "".join("  %s %s;\n" % ("output" if n in outs else "input", n) for n in names))
    return text, shell


def windows(design, edges=None):
    """{(suffix, phase): (its rising edge, its falling edge)} in ticks from
    the window's start, as the timing generator's block has them; with
    `edges` ({the timing generator's output: (rising, falling)}, ticks from
    each one's place, as a run of its twin gives them), as that run had
    them."""
    s = design.spec
    per = s.ticks // s.steps
    out = {}
    for sfx, cls, codes in plan(design)["matchers"]:
        shift = {"n": 0, "l": s.skew_ticks, "e": -s.skew_ticks}[cls]
        for k in range(len(codes)):
            a, b = k * per + shift, (k + 1) * per + shift
            if edges:
                da, db = edges["ph_%s%d" % (cls, k)]
                a, b = a + da, b + db
            out[(sfx, k)] = (a, b)
    return out


def simulate(design, twins_dir, sub, corner="typical", vgn=None, edges=None, step=0.0, pdk_root=None, seed=None):
    """A run of the twin on ngspice at a corner of the PDK: SYMBOLS symbols
    with the phases as the timing generator's block gives them (or as
    `edges` has them: see windows()), the dither changing every symbol as
    the receiver's logic changes it, LOAD on each output.  vgn: the gain
    control, if not where the design's loop rests.  step: volts the gain
    control then steps up by, STEP_AT symbols into a run of STEP_SYMBOLS.
    seed: every transistor, resistor and capacitor has an error of its own,
    drawn with it (netlist(): the same seed is the same twin).

    Returns dict(corner, vdd, temp, vgn, top: the strings' top (V), supply
    (A), power (W), outputs: {suffix: dict(high, low: what the output is
    from the block's, a window's mean, as a share of the highest level
    (a generator's own may be none at all), with the dither high and low;
    worst: the most it is ever off in a window, V; own: what it is from the
    block's, a window's mean as a share of the highest level, were the
    block's levels all as much larger as the twin's outputs are together)},
    scale: all the outputs' integrals over the block's, dither: the half
    difference of the two halves' integrals over their sum, short: what the
    highest level is short of where it ends up, over the first tick for
    which the integrators are at work (V), ok) and, with a step,
    top_after: (the least, the most, the last) of the strings' top after
    it, and settled: seconds from the step until the top stays within a
    tenth of the step of where it ends."""
    s, p = design.spec, plan(design)
    lib, v_rel, temp = CORNERS[corner]
    vdd = sg13g2.VDD * v_rel
    vgn1 = design.blocks["pred"]["vgn_unit"]
    if vgn is None:
        vgn = design.blocks["sync"]["vgn0"]
    tick = design.tick
    ui = tick * s.ticks
    t0 = ui
    ramp = design.t_ctl
    win = windows(design, edges)
    ideal_win = windows(design)
    deck = [netlist(sub, design, dialect="ngspice", vdd=vdd, seed=seed)]
    symbols = STEP_SYMBOLS if step else SYMBOLS

    def pulses(a, b):
        pts = ["0 0"]
        for i in range(symbols):
            r, f = t0 + i * ui + a * tick, t0 + i * ui + b * tick
            pts += ["%.9g 0 %.9g %g" % (r - ramp / 2, r + ramp / 2, vdd), "%.9g %g %.9g 0" % (f - ramp / 2, vdd, f + ramp / 2)]
        return "pwl(" + " ".join(pts) + ")"

    for (sfx, k), (a, b) in sorted(win.items()):
        deck += ["vp%s_%d q%s_%d 0 %s" % (sfx, k, sfx, k, pulses(a, b)),
                 "rp%s_%d q%s_%d p%s_%d %g" % (sfx, k, sfx, k, sfx, k, CTL_R)]
    # the dither turns over at each window's start (a flip-flop and a gate after it)
    pts, v = ["0 0"], 0.0
    for i in range(symbols):
        at = t0 + i * ui + 100e-12
        pts.append("%.9g %g %.9g %g" % (at, v, at + ramp, vdd - v))
        v = vdd - v
    deck += ["vgd gd0 0 pwl(" + " ".join(pts) + ")", "rgd gd0 gd %g" % CTL_R]
    t_step = t0 + STEP_AT * ui
    deck.append("vgn vgn 0 pwl(0 %g %.9g %g %.9g %g)" % (vgn, t_step, vgn, t_step + 100e-12, vgn + step) if step
                else "vgn vgn 0 %g" % vgn)
    outs = ["e%s" % m[0] for m in p["matchers"]]
    deck += ["xq %s %s" % (" ".join(ports(p)), sub)] + ["cl%s %s 0 %g" % (o, o, LOAD) for o in outs]
    t, w = ngspice.waves("\n".join(deck), ["v(%s)" % o for o in outs] + ["v(xq.vb)", "i(v.xq.vdd)"], tick / 40.0,
                         t0 + symbols * ui, os.path.join(twins_dir, "ngspice-osdi"), pdk_root, corner=lib, temp=temp,
                         threads=1)
    top, i_vdd = w[len(outs)], w[len(outs) + 1]
    last = STEP_AT if step else symbols          # an even count of symbols: as many with the dither high as low
    span = (t >= t0 + 2 * ui) & (t <= t0 + last * ui)
    supply = float(-np.trapezoid(i_vdd[span], t[span]) / (t[span][-1] - t[span][0]))
    res = dict(corner=corner, vdd=vdd, temp=temp, vgn=float(vgn), top=float(np.mean(top[span])),
               supply=supply, power=vdd * supply, outputs={})
    a0, b0 = s.reset_ticks * tick, (s.ticks - s.hold_ticks) * tick
    highest = (vgn / vgn1) * p["used"][-1] * p["lsb"] * (b0 - a0)
    sums = {True: [0.0, 0.0], False: [0.0, 0.0]}
    mine = {}
    for j, (sfx, cls, codes) in enumerate(p["matchers"]):
        got = {True: [], False: []}
        worst = 0.0
        mine[sfx] = [0.0, 0.0]
        for i in range(2, last):
            high = (i % 2 == 0)       # the first change, at symbol 0, is to high
            m = (t >= t0 + i * ui + a0) & (t <= t0 + i * ui + b0)
            ideal = np.zeros(int(m.sum()))
            for k, c in enumerate(codes):
                a, b = ideal_win[(sfx, k)]
                ideal[(t[m] >= t0 + i * ui + a * tick) & (t[m] < t0 + i * ui + b * tick)] = \
                    (vgn / vgn1) * (1.0 + p["eps"] * (1 if high else -1)) * c * p["lsb"]
            err = w[j][m] - ideal
            got[high].append(float(np.trapezoid(err, t[m]) / highest))
            worst = max(worst, float(np.abs(err).max()))
            a, b = float(np.trapezoid(w[j][m], t[m])), float(np.trapezoid(ideal, t[m]))
            sums[high][0] += a
            sums[high][1] += b
            mine[sfx][0] += a
            mine[sfx][1] += b
        res["outputs"][sfx] = dict(high=float(np.mean(got[True])), low=float(np.mean(got[False])), worst=worst)
    res["scale"] = (sums[True][0] + sums[False][0]) / (sums[True][1] + sums[False][1])
    for sfx, (a, b) in mine.items():
        res["outputs"][sfx]["own"] = (a - res["scale"] * b) / (highest * (last - 2))
    res["dither"] = (sums[True][0] - sums[False][0]) / (sums[True][0] + sums[False][0])
    # the highest level, in a symbol whose dither is high: where it is when the integrators begin
    j = max(range(len(outs)), key=lambda x: min(p["matchers"][x][2]))
    i = 4
    early = (t >= t0 + i * ui + a0 + 0.25 * tick) & (t <= t0 + i * ui + a0 + 0.75 * tick)
    end = (t >= t0 + i * ui + b0 - 2 * tick) & (t <= t0 + i * ui + b0 - 0.2 * tick)
    res["short"] = float(np.mean(w[j][end]) - np.mean(w[j][early]))
    res["ok"] = bool(all(abs(o[h]) <= OFF for o in res["outputs"].values() for h in ("high", "low"))
                     and abs(res["dither"] / p["eps"] - 1.0) <= DITHER)
    if step:
        after = t >= t_step
        end = float(np.mean(top[t >= t[-1] - ui]))
        far = np.nonzero(np.abs(top[after] - end) > 0.1 * abs(step))[0]
        res["top_after"] = (float(top[after].min()), float(top[after].max()), end)
        res["settled"] = float(t[after][far[-1]] - t_step) if len(far) else 0.0
    return res


def follows(design, twins_dir, sub, corner="typical", pdk_root=None):
    """The gain control's voltages over which the strings' top is within
    1% of it: (the lowest, the highest) of those tried, a slow ramp from
    0.2 V to the supply less 0.1 V with every phase low."""
    p = plan(design)
    lib, v_rel, temp = CORNERS[corner]
    vdd = sg13g2.VDD * v_rel
    lo, hi, span = 0.2, vdd - 0.1, 4e-6
    deck = [netlist(sub, design, dialect="ngspice", vdd=vdd),
            "vgn vgn 0 pwl(0 %g 1e-6 %g %g %g)" % (lo, lo, 1e-6 + span, hi)]
    deck += ["v%s %s 0 0" % (n, n) for n in ports(p) if n.startswith("p") or n == "gd"]
    deck += ["xq %s %s" % (" ".join(ports(p)), sub)]
    t, (top, vgn) = ngspice.waves("\n".join(deck), ["v(xq.vb)", "v(vgn)"], span / 400.0, 1e-6 + span,
                                  os.path.join(twins_dir, "ngspice-osdi"), pdk_root, corner=lib, temp=temp,
                                  threads=1)
    m = t > 1e-6
    good = np.abs(top[m] / vgn[m] - 1.0) <= 0.01
    if not good.any():
        return None
    # the longest run of them
    best, start = (0, 0), None
    for k, g in enumerate(np.append(good, False)):
        if g and start is None:
            start = k
        elif not g and start is not None:
            if k - start > best[1] - best[0]:
                best = (start, k)
            start = None
    return float(vgn[m][best[0]]), float(vgn[m][best[1] - 1])


def spread(design, twins_dir, sub, corner="typical", draws=None, pdk_root=None, alike=None):
    """The twin over `draws` of it (DRAWS if not given) in each of which
    every transistor, resistor and capacitor has an error of its own, by
    the PDK's models of parts that are not alike, at a corner.  alike:
    simulate() of the twin as it is drawn, there.

    dict(corner, draws: those that ran, lost: those that did not, scale:
    (the mean, the sigma, the least, the most) of all the outputs together
    over the block's, top: the sigma of the strings' top (V), own: (the
    rms, the most) of what an output is from where the twin as drawn has
    it once all are taken together (simulate()'s own), as a share of the
    highest level, each the largest of the outputs', dither: (the least,
    the most))."""
    draws = DRAWS if draws is None else draws
    if alike is None:
        alike = simulate(design, twins_dir, sub, corner=corner, pdk_root=pdk_root)

    def one(seed):
        try:
            return simulate(design, twins_dir, sub, corner=corner, pdk_root=pdk_root, seed=seed)
        except ValueError:
            return None

    with ThreadPoolExecutor(_jobs(draws)) as pool:
        got = list(pool.map(one, range(1001, 1001 + draws)))
    have = [r for r in got if r is not None]
    if len(have) < max(2, draws // 2):
        raise ValueError("the generators' twin did not run with its parts' errors drawn (%d of %d draws did)"
                         % (len(have), draws))
    scale = np.array([r["scale"] for r in have])
    own = np.array([[r["outputs"][sfx]["own"] - o["own"] for sfx, o in sorted(alike["outputs"].items())] for r in have])
    dither = [r["dither"] for r in have]
    return dict(corner=corner, draws=len(have), lost=draws - len(have),
                scale=(float(scale.mean()), float(scale.std(ddof=1)), float(scale.min()), float(scale.max())),
                top=float(np.std([r["top"] for r in have], ddof=1)),
                own=(float(np.sqrt((own ** 2).mean(axis=0)).max()), float(np.abs(own).max())),
                dither=(float(min(dither)), float(max(dither))))


def _jobs(n):
    try:
        most = int(os.environ.get("PGRIN_JOBS", "") or (os.cpu_count() or 2))
    except ValueError:
        most = 2
    return max(1, min(n, most))


def timing_edges(twins_dir, name):
    """{corner: ({the timing generator's output: (rising, falling)}, "layout"
    or "cells")} as its twin's record beside this one has them, from its
    layout's circuit where that was run; {} without one."""
    path = os.path.join(twins_dir, "%s_tgen_%s.json" % (name, PROCESS))
    if not os.path.isfile(path):
        return {}
    with open(path) as f:
        rec = json.load(f)
    out = {}
    for what, m in (("cells", rec.get("measured")), ("layout", (rec.get("layout") or {}).get("measured"))):
        if not m:
            continue
        runs = dict(m.get("corners") or {}, typical=m.get("at_rate"))
        for corner, r in runs.items():
            if r and r.get("ok") and r.get("edges"):
                out[corner] = ({n: tuple(e) for n, e in r["edges"].items()}, what)
    return out


def measure(design, twins_dir, sub, name, pdk_root=None, log=print):
    """The twin's runs: dict(at_rate: the typical corner's, corners: {slow,
    fast}, follows: (V, V), step: the typical corner's run with the gain
    control stepped up, with_ticks: {corner: a run with the phases as the
    timing generator's twin had them} and ticks_from: "layout" or "cells",
    if that twin has been run, drawn: {corner: spread() there}, ok).  ok:
    as the block at the three corners, and with the parts' errors drawn
    every twin runs, all its outputs together within TOGETHER of the
    block's, each then within OFF of the highest level of where the twin
    as drawn has it, and the dither within DITHER of the block's."""
    s = design.spec
    ticks = timing_edges(twins_dir, name)
    jobs = [("corner", c, dict(corner=c)) for c in ("typical", "slow", "fast")]
    jobs += [("ticks", c, dict(corner=c, edges=ticks[c][0])) for c in ("typical", "slow", "fast") if c in ticks]
    jobs += [("step", "typical", dict(step=0.03))]
    # the typical corner first, alone: the PDK's models are compiled once, by whoever comes first
    first = simulate(design, twins_dir, sub, pdk_root=pdk_root, **jobs[0][2])
    with ThreadPoolExecutor(len(jobs)) as pool:
        rest = list(pool.map(lambda j: simulate(design, twins_dir, sub, pdk_root=pdk_root, **j[2]), jobs[1:]))
        span = pool.submit(follows, design, twins_dir, sub, "typical", pdk_root).result()
    out = dict(at_rate=first, corners={}, follows=span, step=None, with_ticks={}, rate=s.rate,
               ticks_from=sorted({w for _, w in ticks.values()})[-1] if ticks else None)
    for (kind, corner, _), r in zip(jobs[1:], rest):
        if kind == "corner":
            out["corners"][corner] = r
        elif kind == "ticks":
            out["with_ticks"][corner] = r
        else:
            out["step"] = r
    for corner, r in [("typical", first)] + sorted(out["corners"].items()):
        log("  %s" % _brief(r, corner))
    for corner, r in sorted(out["with_ticks"].items()):
        log("  %s" % _brief(r, corner + ", the timing generator's edges (%s)" % ticks[corner][1]))
    out["drawn"] = {}
    if DRAWS:
        log("  %d twins at each corner, every transistor, resistor and capacitor with an error of its own from the "
            "PDK's models" % DRAWS)
        for corner in ("typical", "slow", "fast"):
            alike = first if corner == "typical" else out["corners"][corner]
            out["drawn"][corner] = d = spread(design, twins_dir, sub, corner, pdk_root=pdk_root, alike=alike)
            log("  %s corner: %s" % (corner, _drawn(d)))
    eps = plan(design)["eps"]
    out["ok"] = bool(first["ok"] and all(r["ok"] for r in out["corners"].values())
                     and all(not d["lost"] and max(abs(d["scale"][2] - 1.0), abs(d["scale"][3] - 1.0)) <= TOGETHER
                             and d["own"][1] <= OFF and all(abs(x / eps - 1.0) <= DITHER for x in d["dither"])
                             for d in out["drawn"].values()))
    return out


def _drawn(d):
    return ("all the outputs together %.1f%% rms about %+.1f%% of the block's, from %+.1f%% to %+.1f%% (the strings' "
            "top %s rms); one against the others %.2f%% of the highest level rms, at the most %.2f%%; the dither "
            "+-%.2f%% to +-%.2f%%; over %d twins%s" % (
                100 * d["scale"][1], 100 * (d["scale"][0] - 1.0), 100 * (d["scale"][2] - 1.0), 100 * (d["scale"][3] - 1.0),
                eng(d["top"], "V"), 100 * d["own"][0], 100 * d["own"][1], 100 * d["dither"][0], 100 * d["dither"][1],
                d["draws"], "; %d more did not run" % d["lost"] if d["lost"] else ""))


def _brief(r, what):
    worst = max(max(abs(o["high"]), abs(o["low"])) for o in r["outputs"].values())
    return ("%s: %s, every output within %.1f%% of the highest level of the block's, a window's mean; all "
            "together %+.1f%%, the dither +-%.1f%%; %s" % (what, "as the block" if r["ok"] else "NOT as the block", 100 * worst,
                             100 * (r["scale"] - 1.0), 100 * r["dither"], eng(r["power"], "W")))


def build(ip_dir, name, design, pdk_root=None, log=print):
    """Write and characterize the twin for one IP: its record."""
    p = plan(design)
    twins_dir = os.path.join(ip_dir, "twins")
    os.makedirs(twins_dir, exist_ok=True)
    with open(os.path.join(twins_dir, VA_FILE), "w") as f:
        f.write(sg13g2.psp_single_file(pdk_root))
    # the twin holds parameter values of the PDK: its license goes with it
    pdk_license = os.path.join(sg13g2.pdk_root(pdk_root), "LICENSE")
    if os.path.isfile(pdk_license):
        shutil.copyfile(pdk_license, os.path.join(twins_dir, PDK_LICENSE_FILE))
    path, sub = twin_paths(ip_dir, name, "pred", PROCESS)
    vgn1 = design.blocks["pred"]["vgn_unit"]
    t = transistors(p, vgn1)
    note = ("* For '%s': %d generators, levels of %s steps of %s; strings of %d and %d units of %s,\n"
            "* %s in them with the gain control at %s."
            % (name, len(p["matchers"]), ", ".join(str(c) for c in p["used"]), eng(p["lsb"], "V"), p["up"], p["down"],
               eng(UNIT, "ohm"), eng(currents(p, vgn1), "A"), eng(vgn1, "V")))
    with open(path, "w") as f:
        f.write(netlist(sub, design, note, cards=sg13g2.Cards(pdk_root, tag=CARD_TAG)))
    log("%s: %d generators on two strings of %d and %d units, %d transistors" % (
        sub, len(p["matchers"]), p["up"], p["down"], len(t)))
    meas = measure(design, twins_dir, sub, name, pdk_root, log) if ngspice.available() else None
    record = dict(block="pred", process=PROCESS, subckt=sub, file=os.path.basename(path),
                  size=dict(matchers=[[sfx, cls, codes] for sfx, cls, codes in p["matchers"]], used=p["used"],
                            up=p["up"], down=p["down"], unit=UNIT, transistors=len(t),
                            resistors=p["up"] + p["down"], c_loop=C_LOOP, c_top=C_TOP,
                            output_device=list(output_device(p, vgn1))),
                  measured=meas, layout=None)
    with open(os.path.join(twins_dir, sub + ".json"), "w") as f:
        json.dump(record, f, indent=1)
        f.write("\n")
    return record


def redraw(record, design, seed, cards):
    """The twin of a record as a file for the link, with every part's error
    drawn with `seed`: the twin simulate() runs with that seed."""
    return netlist(record["subckt"], design, "* Every part's error drawn, with seed %d." % seed, cards=cards, seed=seed)


def summary(record, design):
    """What a twin's record says, as text."""
    z, m = record["size"], record["measured"]
    lines = [record["subckt"],
             "  generators        %d, each a switch a phase: %d switches, and two a level for the dither (%d levels: "
             "steps %s)" % (len(z["matchers"]), sum(len(x[2]) for x in z["matchers"]), len(z["used"]),
                            ", ".join(str(c) for c in z["used"])),
             "  strings           %d and %d units of %s (a piece of polysilicon %s wide and %s long) from the "
             "buffer's output to ground" % (z["up"], z["down"], eng(z["unit"], "ohm"), eng(RES_W, "m"), eng(RES_L, "m")),
             "  buffer            a pair, a mirror and an output device %s wide; %s from its gate to the strings' "
             "top and %s from there to ground" % (eng(z["output_device"][0], "m"), eng(z["c_loop"], "F"),
                                                  eng(z["c_top"], "F"))]
    if not m:
        return "\n".join(lines + ["  not run           ngspice was not found"])
    a = m["at_rate"]
    lines.append("  at %s         %s" % (eng(m["rate"], "b/s"), _brief(a, "typical corner")))
    lines.append("  the strings' top  %s with the gain control at %s; in the integrators' first tick the highest "
                 "level is %s short of where it ends" % (eng(a["top"], "V"), eng(a["vgn"], "V"), eng(a["short"], "V")))
    lines.append("  supply            %s at %.4g V: %s" % (eng(a["supply"], "A"), a["vdd"], eng(a["power"], "W")))
    for corner in ("slow", "fast"):
        r = m["corners"].get(corner)
        if r:
            lines.append("  %-17s %s" % (corner + " corner", _brief(r, "%s transistors, %.4g V, %g C" % (
                CORNERS[corner][0][-2:], r["vdd"], r["temp"]))))
    if m.get("follows"):
        lines.append("  the gain control  followed within 1%% from %s to %s" % (eng(m["follows"][0], "V"),
                                                                              eng(m["follows"][1], "V")))
    if m.get("step"):
        lo, hi, end = m["step"]["top_after"]
        lines.append("  a step of it      of 30 mV: the strings' top goes to %s, is within 3 mV of that after %s, and "
                     "is never higher than %s" % (eng(end, "V"), eng(m["step"]["settled"], "s"), eng(hi, "V")))
    for corner in ("typical", "slow", "fast"):
        r = (m.get("with_ticks") or {}).get(corner)
        if r:
            lines.append("  %-17s %s" % ("with the ticks" if corner == "typical" else "", _brief(
                r, "%s corner, the phases where the timing generator's twin has them (%s)" % (corner, m["ticks_from"]))))
    drawn = m.get("drawn") or {}
    for corner in ("typical", "slow", "fast"):
        if corner in drawn:
            lines.append("  %-17s %s%s" % (
                "not alike" if corner == "typical" else "  %s corner" % corner,
                "transistors, resistors and capacitors with errors of their own, from the PDK's models: "
                if corner == "typical" else "", _drawn(drawn[corner])))
    lines.append("  not in that       %sa layout and its wires, the bias current and the supply as circuits, what "
                 "the integrators' inputs put back on the outputs" % ("" if drawn else "parts that are not alike, "))
    return "\n".join(lines)
