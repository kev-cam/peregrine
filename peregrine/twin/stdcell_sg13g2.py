# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""What the standard-cell twins on IHP SG13G2 have in common.

A digital block's twin is the PDK's own standard cells (sg13g2_stdcell),
cell for cell what the block's Verilog describes, run on ngspice with the
cells' transistor netlists and the PDK's models on a bench of its own.  Here
are the library's files and cells, a subckt put together from them, the
corners, the reading of a simulated waveform, and what building, measuring
and reporting such a twin is, whichever block it is of (`Kind`): the
serializer's tree (tree_sg13g2), the deserializer's (dtree_sg13g2) and the
pattern generator (pat_sg13g2).
"""

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from ..pdk import sg13g2
from ..spec import eng
from . import ngspice, pdk_lvs, twin_paths

PROCESS = "sg13g2"
LIBRARY = "sg13g2_stdcell"

# A divider is a flip-flop with its output inverted to its input.  (The
# library's flip-flop with both outputs and this drive, dfrbp_2, is one the
# PDK keeps out of place and route.)
FF, DIV, LATCH, MUX = "sg13g2_dfrbpq_1", "sg13g2_dfrbpq_2", "sg13g2_dllrq_1", "sg13g2_mux2_1"
LATCH_HIGH = "sg13g2_dlhq_1"    # open while its gate is high (LATCH is open while it is low)
CLOCK_IN, CLOCK_TAP, FAN, TIE, INV = "sg13g2_buf_4", "sg13g2_buf_2", "sg13g2_buf_4", "sg13g2_tiehi", "sg13g2_inv_1"
FAN_LOAD = 60e-15               # F, what one FAN buffer is given to drive
PIN = {"ff": 2.8e-15, "latch": 2.2e-15, "mux": 5.1e-15}     # F: a clock, a gate and a select pin
OUT_LOAD = 5e-15                # F on an output in the bench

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


class Cells:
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

    def subckt(self, sub, ports, title, note=""):
        """(SPICE text of the subckt, {cell: how many})."""
        text = ("* %s as %s cells (IHP SG13G2), written by pgrin.\n"
                "* Simulate it with the cells' netlists, %s.spice of the PDK, and the PDK's models.\n%s"
                ".subckt %s %s\n%s\n.ends\n" % (title, LIBRARY, LIBRARY, note, sub, " ".join(ports), "\n".join(self.lines)))
        return text, dict(self.count)


def as_verilog(text, pins, prefix=""):
    """The subckt `text` (as a twin's `netlist` writes it) as a Verilog module
    of the same cells, for place and route: the supplies are left to the tool.
    A cell has its name in the subckt, after `prefix`: place and route takes
    a cell and a net of one name, a Verilog simulator does not."""
    head = re.search(r"^\.subckt\s+(\S+)\s+(.*)$", text, re.M)
    ports = [p for p in head.group(2).split() if p not in ("vdd", "vss")]
    inst, nets = [], set()
    for line in text.splitlines():
        if not line.startswith("x"):
            continue
        f = line.split()
        conn = [(pin, net) for pin, net in zip(pins[f[-1]], f[1:-1]) if pin not in ("VDD", "VSS")]
        nets.update(net for _, net in conn)
        inst.append("  %s %s%s (%s);" % (f[-1], prefix, f[0][1:], ", ".join(".%s(%s)" % c for c in conn)))
    outs = {net for line in text.splitlines() if line.startswith("x")
            for pin, net in zip(pins[line.split()[-1]], line.split()[1:-1]) if pin in ("Q", "Q_N", "X", "Y", "L_HI")}
    lines = ["module %s (%s);" % (head.group(1), ", ".join(ports))]
    lines += ["  %s %s;" % ("output" if p in outs else "input", p) for p in ports]
    lines += ["  wire %s;" % n for n in sorted(nets - set(ports))]
    return "\n".join(lines + inst + ["endmodule", ""])


area_under = getattr(np, "trapezoid", None) or np.trapz


def crossings(t, v, level):
    """The times at which v crosses level."""
    s = v > level
    i = np.nonzero(s[1:] != s[:-1])[0]
    return t[i] + (level - v[i]) * (t[i + 1] - t[i]) / (v[i + 1] - v[i])


def rises(t, v, level):
    """The times at which v rises through level."""
    s = v > level
    i = np.nonzero(~s[:-1] & s[1:])[0]
    return t[i] + (level - v[i]) * (t[i + 1] - t[i]) / (v[i + 1] - v[i])


def falls(t, v, level):
    """The times at which v falls through level."""
    s = v > level
    i = np.nonzero(s[:-1] & ~s[1:])[0]
    return t[i] + (level - v[i]) * (t[i + 1] - t[i]) / (v[i + 1] - v[i])


def read_bits(t, d, ui, t_from, vdd):
    """The bits of `d` from t_from on, each read half a bit after where the
    edges fall: (bits, width of the eye in s, its height in V where it is
    read), or None if d does not move.  The width is the bit less the spread
    of its edges."""
    x = crossings(t, d, vdd / 2.0)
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


def eye(m):
    """A run's eye as words."""
    return "eye %s of %s wide, %.2f V high" % (eng(m["eye_width"], "s"), eng(1.0 / m["rate"], "s"), m["eye_height"])


def start_dividers(inst, word, vdd):
    """A .nodeset line for the dividers of a tree in the instance `inst`, or
    none: they have no reset, so each is started one way or the other."""
    k = word.bit_length() - 1
    if k < 2:
        return []
    return [".nodeset v(%s.c2t)=0 " % inst + " ".join("v(%s.c%dq)=0 v(%s.c%dn)=%g" % (inst, j, inst, j, vdd)
                                                      for j in range(2, k + 1))]


class Kind:
    """One standard-cell block: what it is called and what a run of it says.

    block         the twin's short name, as `pgrin twin DIR <block>` takes it
    title         what it is, to head its files
    verb          what it does when it works ("serializes"); infinitive: the
                  same after "does not"
    wanted        wanted(spec) raises ValueError if the IP has no such block
    netlist       netlist(sub, spec, pins) -> (SPICE text, {cell: how many})
    simulate      simulate(sub, text, spec, rate, twins_dir, pdk_root, corner,
                  **more) -> dict(ok, words, power, rate, corner, vdd, temp, ...)
    said          said(m, spec) -> what a run that works showed, at length
    brief         brief(m) -> the same in a few words, or None
    not_in_cells, not_in_layout
                  what the cells' runs, and the extracted circuit's, leave out
    more_runs     more_runs(spec) -> more runs to make where the block works
                  at the rate, each the arguments of simulate after the
                  subckt (rate, corner and what else it takes), or None;
                  more_record(at_rate, runs) -> {name: ...} to keep of them
                  with the others; extra_lines(m, spec) -> their lines of
                  the summary
    """

    def __init__(self, block, title, verb, infinitive, wanted, netlist, simulate, said, brief,
                 not_in_cells, not_in_layout, more_runs=None, more_record=None, extra_lines=None):
        self.block, self.title, self.verb, self.infinitive = block, title, verb, infinitive
        self.wanted, self.netlist, self.simulate, self.said, self.brief = wanted, netlist, simulate, said, brief
        self.not_in_cells, self.not_in_layout = not_in_cells, not_in_layout
        self.more_runs, self.more_record, self.extra_lines = more_runs, more_record, extra_lines


def jobs():
    """How many runs of ngspice may go at once: $PGRIN_JOBS, or one."""
    try:
        return max(1, int(os.environ.get("PGRIN_JOBS", "1")))
    except ValueError:
        return 1


def measure(kind, sub, text, s, twins_dir, pdk_root, log, what):
    """Run a subckt of a block at the IP's rate, at faster ones until it
    fails, and at the slow and fast corners (and where one of those fails, at
    three quarters and at half the rate), and whatever more its kind asks
    for.  With $PGRIN_JOBS above one, that many runs go at once, and all of
    them are made, whether or not what they would follow failed: the record
    keeps those the runs one at a time would have made."""
    n = jobs()
    if n > 1:
        # Once, before the runs share them.
        ngspice.compile_models(os.path.join(twins_dir, "ngspice-osdi"), pdk_root)

    def run(rate, corner="typical", **more):
        try:
            m = kind.simulate(sub, text, s, rate, twins_dir, pdk_root, corner, **more)
        except ValueError as e:
            log("  %s, %s, %s corner: %s" % (what, eng(rate, "b/s"), corner, str(e).splitlines()[0]))
            return dict(ok=False, words=0, eye_width=0.0, eye_height=0.0, power=0.0, word_clock_bits=0.0,
                        rate=rate, corner=corner, failed=str(e).splitlines()[0], **more)
        brief = kind.brief(m) if m["ok"] else None
        log("  %s, %s, %s corner%s: %s" % (
            what, eng(rate, "b/s"), corner, "".join(", %s %g" % kv for kv in sorted(more.items())),
            (kind.verb + (", " + brief if brief else "")) if m["ok"] else "does not " + kind.infinitive))
        return m

    # (a kind with `ladder` False is run at the rate and the corners only)
    rates = getattr(kind, "ladder", True)
    ladder = [dict(rate=x * s.rate) for x in (1.125, 1.25, 1.375, 1.5)] if rates else []
    down = {c: [dict(rate=x * s.rate, corner=c) for x in (0.75, 0.5)] if rates else [] for c in ("slow", "fast")}
    more = kind.more_runs(s) if kind.more_runs else []
    if n > 1:
        calls = [dict(rate=s.rate), dict(rate=s.rate, corner="slow"), dict(rate=s.rate, corner="fast")] \
            + ladder + down["slow"] + down["fast"] + more
        with ThreadPoolExecutor(max_workers=n) as pool:
            made = list(pool.map(lambda kw: run(**kw), calls))
        done = {tuple(sorted(kw.items())): m for kw, m in zip(calls, made)}

        def get(**kw):
            return done[tuple(sorted(kw.items()))]
    else:
        def get(**kw):
            return run(**kw)

    at_rate = get(rate=s.rate)
    faster = []
    if at_rate["ok"]:
        for kw in ladder:
            faster.append(get(**kw))
            if not faster[-1]["ok"]:
                break
    corners = {}
    for c in ("slow", "fast"):
        corners[c] = get(rate=s.rate, corner=c)
        # Where it fails at the rate: whether it works at three quarters of it, or at half.
        corners[c]["slower"] = []
        if at_rate["ok"] and not corners[c]["ok"]:
            for kw in down[c]:
                corners[c]["slower"].append(get(**kw))
                if corners[c]["slower"][-1]["ok"]:
                    break
    out = dict(at_rate=at_rate, faster=faster, corners=corners)
    if more and at_rate["ok"]:
        out.update(kind.more_record(at_rate, [get(**kw) for kw in more]))
    return out


def build(kind, ip_dir, name, design, pdk_root=None, log=print, layout=False, run=True):
    """Write the twin of one of an IP's standard-cell blocks and run it on
    ngspice.

    layout: also place and route it and extract the circuit from the layout
    (tree_layout: needs OpenROAD and layopt).  A layout made before is kept,
    and whichever there is, is run as the cells are.
    run: False writes the twin, and its layout if asked for, and runs
    nothing: the runs can be made later, or on another machine.
    """
    s = design.spec
    kind.wanted(s)
    if run and not ngspice.available():
        raise ValueError("the %s's twin is run on ngspice: ngspice and openvaf-r are needed "
                         "(--no-run writes it without running it)" % kind.block)
    twins_dir = os.path.join(ip_dir, "twins")
    os.makedirs(twins_dir, exist_ok=True)
    path, sub = twin_paths(ip_dir, name, kind.block, PROCESS)
    pins = cell_pins(pdk_root)
    text, count = kind.netlist(sub, s, pins)
    areas = cell_areas(pdk_root)
    area = sum(areas[c] * n for c, n in count.items())
    log("%s: %d cells, %.0f um^2 of them" % (sub, sum(count.values()), 1e12 * area))
    with open(path, "w") as f:
        f.write(text)
    record = dict(block=kind.block, process=PROCESS, subckt=sub, file=os.path.basename(path), library=LIBRARY,
                  cells=count, area=area, measured=None, layout=None)
    old = os.path.join(twins_dir, sub + ".json")
    if layout:
        from . import tree_layout
        if not tree_layout.available():
            raise ValueError("a layout needs openroad on PATH and layopt (set PGRIN_LAYOPT to the directory "
                             "that holds the package)")
        record["layout"] = tree_layout.build(twins_dir, sub, text, 2.0 / s.rate, pdk_root, log, title=kind.title)
    elif os.path.isfile(old):
        # A layout made before, if it was of this netlist.
        with open(old) as f:
            before = json.load(f)
        if before.get("layout") and before.get("cells") == count and os.path.isfile(
                os.path.join(twins_dir, before["layout"]["file"])):
            record["layout"] = dict(before["layout"], measured=None)
    def keep():
        with open(old, "w") as f:
            json.dump(record, f, indent=1)
            f.write("\n")

    if run:
        record["measured"] = measure(kind, sub, text, s, twins_dir, pdk_root, log, "cells")
        if record["layout"]:
            # (the runs of the layout's circuit can take hours: what the cells gave is kept first)
            keep()
            with open(os.path.join(twins_dir, record["layout"]["file"])) as f:
                deck = f.read()
            record["layout"]["measured"] = measure(kind, record["layout"]["subckt"], deck, s, twins_dir, pdk_root,
                                                   log, "layout")
    keep()
    return record


def _measured(kind, m, s, first):
    """A set of runs as lines of the summary; `first` labels the first."""
    a = m["at_rate"]
    lines = []
    if a["ok"]:
        lines += [
            "  %-17s at %s it %s: %s" % (first, eng(s.rate, "b/s"), kind.verb, kind.said(a, s)),
            "  supply            %s at %s: %s a bit" % (eng(a["power"], "W"), eng(a["vdd"], "V"),
                                                        eng(a["power"] / s.rate, "J")),
        ]
    else:
        lines.append("  %-17s at %s it %s%s" % (first, eng(s.rate, "b/s"), ("does not " + kind.infinitive).upper(),
                                               ": " + a["failed"] if a.get("failed") else ""))

    def at(m):
        b = kind.brief(m)
        return eng(m["rate"], "b/s") + (" (%s)" % b if b else "")

    good = [f for f in m["faster"] if f["ok"]]
    bad = [f for f in m["faster"] if not f["ok"]]
    if good or bad:
        lines.append("  faster            %s" % "; ".join(
            (["%s at %s" % (kind.verb, at(good[-1]))] if good else [])
            + (["not at %s" % eng(bad[0]["rate"], "b/s")] if bad else ["nothing faster was tried"])))
    if kind.extra_lines:
        lines += kind.extra_lines(m, s)
    for c in ("slow", "fast"):
        r = m["corners"].get(c)
        if r:
            lib, v_rel, temp = CORNERS[c]
            b = kind.brief(r) if r["ok"] else None
            lines.append("  %-17s %s at %s (%s transistors, %s, %g C)" % (
                c + " corner", (kind.verb + (", " + b if b else "")) if r["ok"] else "does not " + kind.infinitive,
                eng(s.rate, "b/s"), lib[4:], eng(sg13g2.VDD * v_rel, "V"), temp))
            low = [x for x in r.get("slower", []) if x["ok"]]
            if low:
                lines.append("                    it does at %s" % at(low[0]))
            elif r.get("slower"):
                lines.append("                    nor at %s" % eng(r["slower"][-1]["rate"], "b/s"))
    return lines


def summary(kind, record, design):
    """A twin's record as text."""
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
        lines += _measured(kind, record["measured"], s, "as cells")
        lines.append("  not in that       " + kind.not_in_cells)
    else:
        lines.append("  as cells          not run yet: `pgrin twin DIR %s` runs it" % kind.block)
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
            "  the PDK's LVS     %s" % pdk_lvs.text(o),
        ]
        if lay.get("measured"):
            lines += _measured(kind, lay["measured"], s, "from the layout")
            lines.append("  not in that       " + kind.not_in_layout)
        else:
            lines.append("  from the layout   not run yet: `pgrin twin DIR %s` runs it" % kind.block)
    else:
        lines.append("  layout            none: `pgrin twin DIR %s --layout` makes one (OpenROAD, layopt)" % kind.block)
    return "\n".join(lines)
