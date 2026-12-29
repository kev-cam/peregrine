# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The delay ahead of the timing generator on IHP SG13G2 (1.2 V CMOS).

The block delays the symbol clock's rising edge by so many seconds for each
volt of the timing loop's control: the clock starts a ramp, and the output
rises when the ramp passes the control.

Ramp.  A PMOS current source, long and of many fingers, fills a capacitor
while the clock is high; an NMOS empties it while the clock is low.  The
source is never switched: while the clock is low its current goes to ground
through that NMOS, and the ramp starts from where that leaves it.

Comparator.  The control is a capacitor of tens of femtofarads somewhere
about half the supply, and the ramp crosses it there: an NMOS pair, wide
for its current so that it works with its gates as low as it can, a PMOS
mirror wide enough to carry the pair's whole current with little voltage
(a narrow one leaves the pair's drain below its source once the control is
high, and the comparator blind), and two inverters.  The pair's side on the
ramp is the mirror's diode side: the output rises when the ramp is the
higher.

Buffer.  When the ramp passes the control the pair's current changes
sides, and the gate on the control's side gives up its charge: tens of
femtofarads' worth, on a control that is a capacitor of that size itself
(in the link the loop's voltage then moved over a tenth of a symbol's worth
in every symbol).  So the control goes to the comparator through a
follower, a pair and a mirror with the output on the pair's other gate,
with a capacitor on its output that takes that charge and gives it back
when the ramp is emptied; the follower is slow on purpose, and hardly
answers in between.

What it adds.  The comparator takes some 0.3 ns over its answer, the same
at every control that is not near the pair's lower end, so the edge comes
that much later than the block's, at every control alike.  A receiver that
finds its window takes that up; `pgrin check --twin vcdl` gives the
receiver's clock that much earlier, as finding the window would.

Size.  The capacitor is sized by simulation: so large that the delay grows
with the control, where the design's loop rests, as the block's does.

Parts that are not alike.  spread() runs the twin with every transistor
and capacitor given an error of its own, by the PDK's models of them.  The
pair, the mirror and the follower are each millivolts from where they
would be, and the edge comes tens of picoseconds sooner or later for it,
at every control alike: the timing loop takes that up, as it takes up the
comparator's own time, with its control some millivolts from where the
design has it.  How the delay grows with the control, which is the ramp's
current over its capacitor, is a few parts in a hundred off.

The twin is the netlist only: it has no layout yet.  Its supply and the
three bias currents are ideal sources inside it, as in the other twins, and
its capacitors are ideal elements.
"""

import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .. import license_lines
from ..pdk import sg13g2
from ..spec import eng
from . import ngspice, rows, twin_paths
from .stdcell_sg13g2 import CORNERS

PROCESS = "sg13g2"
VA_FILE = "psp103_sg13g2.va"
PDK_LICENSE_FILE = "LICENSE.IHP-Open-PDK"
CARD_TAG = "vd_"              # before the names of this twin's model cards: other twins bring theirs

RAMP_I = 48e-6                # A into the capacitor
RAMP_BIAS = 4                 # the source is its bias device so many times over
SOURCE = (8e-6, 0.5e-6, 8)    # the ramp's current source: width, length (m), fingers
RESET = (2e-6, 0.13e-6, 1)    # what empties the capacitor
TAIL_I = 60e-6                # A in the comparator's pair
TAIL_BIAS = 4
TAIL = (16e-6, 0.5e-6, 4)
PAIR = (16e-6, 0.13e-6, 2)
MIRROR = (4e-6, 0.13e-6, 2)
INVERTERS = 2
FOLLOW_I = 10e-6              # A in the follower's pair
FOLLOW_PAIR = (2e-6, 0.5e-6, 2)
FOLLOW_MIRROR = (2e-6, 0.5e-6, 2)
FOLLOW_TAIL = (2e-6, 0.5e-6, 2)
C_HOLD = 2e-12                # F on the follower's output: what the comparator's gate gives up goes there
C_FIRST = 70e-15              # F: the capacitor before it is sized
C_PAR = 30e-15                # F: what else is on the ramp's node, about (the sizing measures it)
CTL_R = 20.0                  # ohm: what drives the clock, as the link's harness does
LOAD = 10e-15                 # F on the output in the bench
HALF = 0.075                  # V either side of a control at which the delay's slope is taken
CYCLES = 6                    # of a run of the bench
SLOPE = 0.5                   # of the block's: how far the slope may be from it where the twin is said to work
WIDTH = 150e-12               # s: the least the output has to be high for
DRAWS = 32                    # twins with parts that are not alike, at each corner (0: none)
OWN = "vcdl."                 # before a part's name where its errors are drawn: another twin's parts have others


def transistors():
    """[(name, "p" or "n", drain, gate, source, width, length, fingers)]:
    the wells are on the supply and the substrate is ground ("vss")."""
    out = [("mbp", "p", "vbp", "vbp", "vdd", SOURCE[0] / RAMP_BIAS, SOURCE[1], SOURCE[2] // RAMP_BIAS),
           ("msp", "p", "x", "vbp", "vdd") + SOURCE,
           ("ip", "p", "clkb", "clk", "vdd", 2e-6, 0.13e-6, 1), ("in", "n", "clkb", "clk", "vss", 1e-6, 0.13e-6, 1),
           ("mr", "n", "x", "clkb", "vss") + RESET,
           ("mbn", "n", "nbn", "nbn", "vss", TAIL[0] / TAIL_BIAS, TAIL[1], TAIL[2] // TAIL_BIAS),
           ("mt", "n", "tail", "nbn", "vss") + TAIL,
           # the follower: the control on the mirror's diode side, its own output on the other
           ("fb", "n", "nbf", "nbf", "vss") + FOLLOW_TAIL, ("ft", "n", "ftail", "nbf", "vss") + FOLLOW_TAIL,
           ("f1", "n", "fd", "vctl", "ftail") + FOLLOW_PAIR, ("f2", "n", "vcb", "vcb", "ftail") + FOLLOW_PAIR,
           ("f3", "p", "fd", "fd", "vdd") + FOLLOW_MIRROR, ("f4", "p", "vcb", "fd", "vdd") + FOLLOW_MIRROR,
           # the ramp on the mirror's diode side: the output's side rises when the ramp is the higher
           ("m1", "n", "d1", "x", "tail") + PAIR, ("m2", "n", "o1", "vcb", "tail") + PAIR,
           ("m3", "p", "d1", "d1", "vdd") + MIRROR, ("m4", "p", "o1", "d1", "vdd") + MIRROR]
    prev = "o1"
    for k in range(INVERTERS):
        nxt = "out" if k == INVERTERS - 1 else "o%d" % (k + 2)
        out += [("p%d" % k, "p", nxt, prev, "vdd", 2e-6 * (k + 1), 0.13e-6, 1),
                ("n%d" % k, "n", nxt, prev, "vss", 1e-6 * (k + 1), 0.13e-6, 1)]
        prev = nxt
    return out


def netlist(sub, size, note="", dialect="vamos", cards=None, vdd=None, seed=None):
    """The twin as a SPICE file.  size: dict(c: farads of the ramp's
    capacitor).  dialect "vamos" has a model card for each geometry, worked
    out from the PDK's files (`cards`, an sg13g2.Cards, which the file then
    carries); "ngspice" the PDK's own device wrappers.  vdd: the supply
    inside it, if not the process's.  seed: every transistor and capacitor
    is off by an error of its own, drawn with it: a transistor's as the
    PDK's models of two that are not alike have them
    (sg13g2.mos_errors()), a capacitor's by the PDK's figure for one of its
    size (rows.mim_spread()).  The same seed is the same twin in either
    dialect."""
    if dialect == "vamos" and cards is None:
        cards = sg13g2.Cards(tag=CARD_TAG)

    def cap(name, c):
        return c if seed is None else c * (1.0 + rows.mim_spread(c) * float(sg13g2.own(seed, OWN + name, 1)[0]))

    def dev(t):
        name, kind, d, g, s_, w, l, ng = t
        nodes = ["0" if x == "vss" else x for x in (d, g, s_, "vdd" if kind == "p" else "vss")]
        card = "sg13_lv_%smos" % kind
        own = None if seed is None else sg13g2.mos_errors(kind, w, l, seed, OWN + name)
        if dialect == "ngspice":
            return sg13g2.mos_line(name, nodes[0], nodes[1], nodes[2], nodes[3], card, w, l, ng, 1, own)
        return cards.mos(name, nodes[0], nodes[1], nodes[2], nodes[3], card, w, l, ng, 1, own=own)

    by = {x[0]: x for x in transistors()}
    head = [
        "* %s -- transistor twin of the delay ahead of the timing generator, IHP SG13G2" % sub,
        "* Generated by pgrin.  Do not edit by hand.",
    ] + license_lines("*", "Apache-2.0" if dialect == "vamos" else None) + [
        note.rstrip("\n") if note else "*",
        "*",
        "* Not yet circuits: the supply and the three bias currents are ideal sources",
        "* inside the twin, and the capacitors are ideal elements.",
    ]
    lines = [
        ".subckt %s clk vctl out" % sub,
        "vdd vdd 0 %.4g" % (sg13g2.VDD if vdd is None else vdd),
        "* the ramp: a current into a capacitor while the clock is high, which is emptied while it is low",
        "ir vbp 0 dc %.6g" % (RAMP_I / RAMP_BIAS),
        dev(by["mbp"]), dev(by["msp"]), dev(by["ip"]), dev(by["in"]), dev(by["mr"]),
        "cx x 0 %.6g" % cap("cx", size["c"]),
        "* the follower: the control as the comparator sees it (vcb)",
        "if vdd nbf dc %.6g" % FOLLOW_I,
        dev(by["fb"]), dev(by["ft"]), dev(by["f1"]), dev(by["f2"]), dev(by["f3"]), dev(by["f4"]),
        "ch vcb 0 %.6g" % cap("ch", C_HOLD),
        "* the comparator: the output rises when the ramp passes the control",
        "it vdd nbn dc %.6g" % (TAIL_I / TAIL_BIAS),
        dev(by["mbn"]), dev(by["mt"]), dev(by["m1"]), dev(by["m2"]), dev(by["m3"]), dev(by["m4"]),
    ] + [dev(by["%s%d" % (x, k)]) for k in range(INVERTERS) for x in "pn"] + [".ends", ""]
    if dialect == "vamos":
        head += ["*", "* IHP SG13G2 low-voltage MOS models, typical corner, from the PDK's files.",
                 "* The parameter values are the IHP Open PDK's: Copyright 2023 IHP PDK Authors,",
                 "* licensed under the Apache License, Version 2.0",
                 "* (https://www.apache.org/licenses/LICENSE-2.0; %s beside this file)." % PDK_LICENSE_FILE,
                 "* The model source %s is the PDK's PSP 103 and keeps its own notice." % VA_FILE,
                 cards.text(VA_FILE).rstrip("\n")]
    return "\n".join(head + lines)


def _crossings(t, v, level, rising):
    a, b = v[:-1], v[1:]
    k = np.nonzero((b > level) & (a <= level) if rising else (b < level) & (a >= level))[0]
    return t[k] + (level - a[k]) / (b[k] - a[k]) * (t[k + 1] - t[k])


def simulate(design, twins_dir, sub, size, vctl, corner="typical", pdk_root=None, c_ctl=None, seed=None):
    """A run of the twin on ngspice at a corner of the PDK, the control held
    at vctl and the clock the link's, high for half the symbol: dict(vctl,
    delay: from the clock's rising edge to the output's (s; None if the
    output does not rise once for each clock), high: how long the output
    stays high (s), supply (A), power (W)).  c_ctl: the control is not a
    source but a capacitor of so many farads left at vctl, as the timing
    loop's is; the result then has moves: volts between the control's
    lowest and its highest over the run's last cycles.  seed: every
    transistor and capacitor has an error of its own, drawn with it
    (netlist(): the same seed is the same twin)."""
    lib, v_rel, temp = CORNERS[corner]
    vdd = sg13g2.VDD * v_rel
    ui = 1.0 / design.spec.rate
    ramp = design.t_ctl
    deck = [netlist(sub, size, dialect="ngspice", vdd=vdd, seed=seed),
            "vclk c0 0 pulse(0 %g %.9g %.9g %.9g %.9g %.9g)" % (vdd, ui - ramp / 2, ramp, ramp, ui / 2 - ramp, ui),
            "rc c0 clk %g" % CTL_R, "xq clk vctl out %s" % sub, "cl out 0 %g" % LOAD]
    deck += (["vctl vc0 0 %g" % vctl, "rctl vc0 vctl 1e9", "cctl vctl 0 %g" % c_ctl] if c_ctl
             else ["vctl vctl 0 %g" % vctl])
    t, (clk, out, i_vdd, ctl) = ngspice.waves("\n".join(deck), ["v(clk)", "v(out)", "i(v.xq.vdd)", "v(vctl)"], ui / 2000.0, CYCLES * ui,
                                         os.path.join(twins_dir, "ngspice-osdi"), pdk_root, corner=lib, temp=temp,
                                         threads=1)
    start = 2.5 * ui
    rc = _crossings(t, clk, vdd / 2, True)
    ro, fo = _crossings(t, out, vdd / 2, True), _crossings(t, out, vdd / 2, False)
    rc, ro, fo = rc[rc > start], ro[ro > start], fo[fo > start]
    span = t > start
    supply = float(-np.trapezoid(i_vdd[span], t[span]) / (t[span][-1] - t[span][0]))
    res = dict(corner=corner, vctl=float(vctl), delay=None, high=None, supply=supply, power=vdd * supply)
    if c_ctl:
        res["moves"] = float(ctl[span].max() - ctl[span].min())
    if len(ro) == len(rc) and len(ro) and all(r > c for r, c in zip(ro, rc)):
        res["delay"] = float(np.mean(ro - rc))
        ends = [fo[fo > r][0] - r for r in ro if (fo > r).any()]
        res["high"] = float(np.mean(ends)) if ends else None
    return res


def slope(design, twins_dir, sub, size, vctl, corner="typical", pdk_root=None, seed=None):
    """(the delay at vctl, how it grows with the control there in s/V, the
    run at vctl): the slope from runs HALF either side; None where the
    output does not come.  seed: see simulate()."""
    with ThreadPoolExecutor(3) as pool:
        lo, mid, hi = pool.map(lambda v: simulate(design, twins_dir, sub, size, v, corner, pdk_root, seed=seed),
                               (vctl - HALF, vctl, vctl + HALF))
    if None in (lo["delay"], mid["delay"], hi["delay"]):
        return mid["delay"], None, mid
    return mid["delay"], (hi["delay"] - lo["delay"]) / (2 * HALF), mid


def size_twin(design, twins_dir, sub, log=print, pdk_root=None):
    """The capacitor for which the delay grows with the control, where the
    design's loop rests, as the block's does: (size, the delay there, its
    slope)."""
    k_d, v0 = design.blocks["vcdl"]["k_d"], design.blocks["sync"]["vph0"]
    c = max(2e-15, k_d * RAMP_I - C_PAR)
    for _ in range(6):
        size = dict(c=float(c))
        d, k, _ = slope(design, twins_dir, sub, size, v0, pdk_root=pdk_root)
        if k is None:
            raise ValueError("the delay's twin gives no edge with the control at %s" % eng(v0, "V"))
        log("  capacitor %s: %s a volt at %s (the block's %s)" % (eng(c, "F"), eng(k, "s"), eng(v0, "V"), eng(k_d, "s")))
        if abs(k / k_d - 1.0) < 0.02:
            break
        # what the slope is short of is capacitance, at the ramp's current
        c = max(2e-15, c + (k_d - k) * RAMP_I)
    return size, d, k


def spread(design, twins_dir, sub, size, corner="typical", draws=None, pdk_root=None):
    """The twin over `draws` of it (DRAWS if not given) in each of which
    every transistor and capacitor has an error of its own, by the PDK's
    models of parts that are not alike, at a corner: dict(corner, draws:
    those that gave an edge at each control tried, lost: those that did
    not, delay: (the mean, the sigma, the least, the most) of the delay
    with the control where the design's loop rests (s), slope: the same of
    how it grows with the control there (s/V), high: the least the output
    stays high (s))."""
    draws = DRAWS if draws is None else draws
    v0 = design.blocks["sync"]["vph0"]
    with ThreadPoolExecutor(min(draws, _jobs())) as pool:
        got = list(pool.map(lambda seed: slope(design, twins_dir, sub, size, v0, corner, pdk_root, seed=seed),
                            range(1001, 1001 + draws)))
    have = [(d, k, mid["high"]) for d, k, mid in got if k is not None and mid["high"] is not None]
    if len(have) < max(2, draws // 2):
        raise ValueError("the delay's twin gave no edge with its parts' errors drawn (%d of %d draws did)"
                         % (len(have), draws))

    def four(x):
        x = np.array(x)
        return (float(x.mean()), float(x.std(ddof=1)), float(x.min()), float(x.max()))

    return dict(corner=corner, draws=len(have), lost=draws - len(have), delay=four([x[0] for x in have]),
                slope=four([x[1] for x in have]), high=float(min(x[2] for x in have)))


def _jobs():
    """How many draws may go at once (each is three runs of ngspice):
    $PGRIN_JOBS, or the machine's processors, over three."""
    try:
        most = int(os.environ.get("PGRIN_JOBS", "") or (os.cpu_count() or 2))
    except ValueError:
        most = 2
    return max(1, most // 3)


def measure(design, twins_dir, sub, size, pdk_root=None, log=print):
    """The twin's runs: dict(at_rate: at the typical corner dict(delay,
    slope, extra: what the delay is more than the block's with the control
    where the design's loop rests, supply, power, moves: volts the control
    moves over a symbol when it is a capacitor the size of the loop's,
    curve: [(control, delay or None, high)], works: (the lowest, the highest) control of the
    longest run of those tried over which the output comes, stays high
    WIDTH at least, and the delay grows within SLOPE of the block's),
    corners: {slow, fast: the same but the curve}, drawn: {corner:
    spread() there}, ok).  ok: as the block at the three corners, and with
    the parts' errors drawn every twin gives its edge, high for WIDTH at
    least, the delay growing within SLOPE of the block's."""
    k_d, v0 = design.blocks["vcdl"]["k_d"], design.blocks["sync"]["vph0"]

    def at(corner, grid):
        d, k, mid = slope(design, twins_dir, sub, size, v0, corner, pdk_root)
        with ThreadPoolExecutor(len(grid)) as pool:
            runs = list(pool.map(lambda v: simulate(design, twins_dir, sub, size, v, corner, pdk_root), grid))
        curve = [(r["vctl"], r["delay"], r["high"]) for r in runs]
        good = [False] * len(curve)
        for j in range(len(curve) - 1):
            (va, da, ha), (vb, db, hb) = curve[j], curve[j + 1]
            if None not in (da, db, ha, hb) and min(ha, hb) >= WIDTH and abs((db - da) / (vb - va) / k_d - 1.0) <= SLOPE:
                good[j] = good[j + 1] = True
        best, start = None, None
        for j, g in enumerate(good + [False]):
            if g and start is None:
                start = j
            elif not g and start is not None:
                if best is None or j - start > best[1] - best[0]:
                    best = (start, j)
                start = None
        works = (curve[best[0]][0], curve[best[1] - 1][0]) if best else None
        # with the control a capacitor the size of the loop's: what the twin does to it
        c_loop = design.blocks["sync"]["c_loop"]
        loop = simulate(design, twins_dir, sub, size, v0, corner, pdk_root, c_ctl=c_loop)
        return dict(corner=corner, vctl=v0, delay=d, slope=k, extra=None if d is None else d - k_d * v0,
                    supply=mid["supply"], power=mid["power"], high=mid["high"], curve=curve, works=works,
                    moves=loop["moves"], c_loop=c_loop, delay_on_loop=loop["delay"])

    grid = [round(0.30 + 0.05 * j, 2) for j in range(16)]
    out = dict(rate=design.spec.rate, at_rate=at("typical", grid), corners={})
    for corner in ("slow", "fast"):
        out["corners"][corner] = at(corner, [g for g in grid if g <= sg13g2.VDD * CORNERS[corner][1] - 0.1])
    for r in [out["at_rate"]] + [out["corners"][c] for c in ("slow", "fast")]:
        log("  %s corner: %s" % (r["corner"], _brief(r, design)))
    out["drawn"] = {}
    if DRAWS:
        log("  %d twins at each corner, every transistor and capacitor with an error of its own from the PDK's models"
            % DRAWS)
        for corner in ("typical", "slow", "fast"):
            out["drawn"][corner] = d = spread(design, twins_dir, sub, size, corner, pdk_root=pdk_root)
            log("  %s corner: %s" % (corner, _drawn(d, design)))
    out["ok"] = bool(all(r["slope"] is not None and abs(r["slope"] / k_d - 1.0) <= SLOPE and r["works"]
                         and r["works"][0] <= v0 <= r["works"][1]
                         for r in [out["at_rate"]] + list(out["corners"].values()))
                     and all(not d["lost"] and d["high"] >= WIDTH
                             and all(abs(k / k_d - 1.0) <= SLOPE for k in d["slope"][2:])
                             for d in out["drawn"].values()))
    return out


def _drawn(d, design):
    k_d = design.blocks["vcdl"]["k_d"]
    ui = 1.0 / design.spec.rate
    return ("the edge %s rms about %s (%.1f%% of a symbol; %s of the control), from %s to %s; %s a volt, %.1f%% rms, "
            "from %s to %s; over %d twins%s" % (
                eng(d["delay"][1], "s"), eng(d["delay"][0], "s"), 100.0 * d["delay"][1] / ui, eng(d["delay"][1] / k_d, "V"),
                eng(d["delay"][2], "s"), eng(d["delay"][3], "s"), eng(d["slope"][0], "s"),
                100.0 * d["slope"][1] / d["slope"][0], eng(d["slope"][2], "s"), eng(d["slope"][3], "s"), d["draws"],
                "; %d more gave no edge" % d["lost"] if d["lost"] else ""))


def _brief(r, design):
    k_d = design.blocks["vcdl"]["k_d"]
    if r["delay"] is None or r["slope"] is None:
        return "no edge with the control at %s" % eng(r["vctl"], "V")
    return ("%s with the control at %s, %s more than the block's; %s a volt there (the block's %s); "
            "works from %s; %s" % (eng(r["delay"], "s"), eng(r["vctl"], "V"), eng(r["extra"], "s"),
                                    eng(r["slope"], "s"), eng(k_d, "s"),
                                    "%s to %s" % (eng(r["works"][0], "V"), eng(r["works"][1], "V")) if r["works"]
                                    else "nowhere", eng(r["power"], "W")))


def extra(ip_dir, name):
    """Seconds the twin's edge comes later than the block's with the control
    where the design's loop rests, as its record has it; None without one."""
    path = os.path.splitext(twin_paths(ip_dir, name, "vcdl", PROCESS)[0])[0] + ".json"
    if not os.path.isfile(path):
        return None
    with open(path) as f:
        m = json.load(f).get("measured") or {}
    return (m.get("at_rate") or {}).get("extra")


def build(ip_dir, name, design, pdk_root=None, log=print):
    """Size, write and characterize the twin for one IP: its record."""
    if not ngspice.available():
        raise ValueError("the delay's twin is sized by running it on ngspice, which was not found")
    twins_dir = os.path.join(ip_dir, "twins")
    os.makedirs(twins_dir, exist_ok=True)
    with open(os.path.join(twins_dir, VA_FILE), "w") as f:
        f.write(sg13g2.psp_single_file(pdk_root))
    # the twin holds parameter values of the PDK: its license goes with it
    pdk_license = os.path.join(sg13g2.pdk_root(pdk_root), "LICENSE")
    if os.path.isfile(pdk_license):
        shutil.copyfile(pdk_license, os.path.join(twins_dir, PDK_LICENSE_FILE))
    path, sub = twin_paths(ip_dir, name, "vcdl", PROCESS)
    k_d = design.blocks["vcdl"]["k_d"]
    log("%s: sizing for %s a volt of the control" % (sub, eng(k_d, "s")))
    size, d, k = size_twin(design, twins_dir, sub, log, pdk_root)
    note = ("* Sized for '%s': %s into %s; %s a volt of the control at %s (the block's %s)."
            % (name, eng(RAMP_I, "A"), eng(size["c"], "F"), eng(k, "s"), eng(design.blocks["sync"]["vph0"], "V"),
               eng(k_d, "s")))
    with open(path, "w") as f:
        f.write(netlist(sub, size, note, cards=sg13g2.Cards(pdk_root, tag=CARD_TAG)))
    meas = measure(design, twins_dir, sub, size, pdk_root, log)
    record = dict(block="vcdl", process=PROCESS, subckt=sub, file=os.path.basename(path),
                  size=dict(size, ramp=RAMP_I, tail=TAIL_I, transistors=len(transistors())), measured=meas, layout=None)
    with open(os.path.join(twins_dir, sub + ".json"), "w") as f:
        json.dump(record, f, indent=1)
        f.write("\n")
    return record


def redraw(record, design, seed, cards):
    """The twin of a record as a file for the link, with every part's error
    drawn with `seed`: the twin simulate() runs with that seed."""
    return netlist(record["subckt"], dict(c=record["size"]["c"]), "* Every part's error drawn, with seed %d." % seed,
                   cards=cards, seed=seed)


def summary(record, design):
    """What a twin's record says, as text."""
    z, m = record["size"], record["measured"]
    a = m["at_rate"]
    lines = [record["subckt"],
             "  ramp              %s into %s while the clock is high" % (eng(z["ramp"], "A"), eng(z["c"], "F")),
             "  comparator        a pair on %s, a mirror and %d inverters, behind a follower with %s on its "
             "output; %d transistors in all" % (eng(z["tail"], "A"), INVERTERS, eng(C_HOLD, "F"), z["transistors"]),
             "  at %s         typical corner: %s" % (eng(m["rate"], "b/s"), _brief(a, design)),
             "  supply            %s at 1.2 V: %s" % (eng(a["supply"], "A"), eng(a["power"], "W"))]
    for corner in ("slow", "fast"):
        r = m["corners"].get(corner)
        if r:
            lines.append("  %-17s %s transistors, %.4g V, %g C: %s" % (
                corner + " corner", CORNERS[corner][0][-2:], sg13g2.VDD * CORNERS[corner][1], CORNERS[corner][2],
                _brief(r, design)))
    lines.append("  the control       as a capacitor of %s, the loop's: it moves over %s in a symbol" % (
        eng(a["c_loop"], "F"), eng(a["moves"], "V")))
    drawn = m.get("drawn") or {}
    for corner in ("typical", "slow", "fast"):
        if corner in drawn:
            lines.append("  %-17s %s%s" % (
                "not alike" if corner == "typical" else "  %s corner" % corner,
                "transistors and capacitors with errors of their own, from the PDK's models: "
                if corner == "typical" else "", _drawn(drawn[corner], design)))
    lines.append("  in the link       the receiver's clock %s earlier, as finding the window would give it"
                 % (eng(a["extra"], "s") if a["extra"] is not None else "?"))
    lines.append("  not in that       %sits own noise (the edge's jitter), a layout and its wires, the bias currents "
                 "and the supply as circuits" % ("" if drawn else "parts that are not alike, "))
    return "\n".join(lines)
