# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""A layout of a twin drawn as cells of its own (rows.py), and the circuit
extracted from it.

  placement    pgrin's own: the twin says which cell goes where in which
               row (a matched pair is not left to a placer), with the PDK's
               standard cells beside them where the twin has some.
  wiring       OpenROAD's router, on Metal2 to Metal5, from pin to pin: every
               source, drain and gate that is not on a supply, or of a
               cell wired by hand (rows.Hand) the few pins it leaves, the
               nets inside it being metal the router keeps off.  The rows'
               rails are first metal, joined by straps on Metal4 where the
               twin asks for them.
  extraction   layopt, as for the standard-cell twins (tree_layout.py): the
               transistors recognized from the geometry and compared with
               the twin's netlist, every net's wiring as resistors and as
               capacitors to the substrate.  A twin's polysilicon resistors
               and its capacitors between Metal5 and TopMetal1 are put in
               as the PDK's devices where the twin says they are; what nets
               they are found on is in the record, for the twin to check.
  stream out   KLayout: one GDS, a picture, the PDK's design-rule check.

What it leaves out is what tree_layout.py leaves out: capacitance between
neighbouring wires, and the supplies' own resistance.
"""

import os
import re
import subprocess

from . import pdk_lvs
from . import rows
from . import stdcell_sg13g2 as cells
from . import tree_layout

MARGIN_X = 4 * rows.SITE            # the core from the die's edge: whole sites and whole tracks,
MARGIN_Y = 5 * 420                  # so that the standard cells' pins stay on the router's tracks
PIN = (800, 200)                    # a port's rectangle on the die's edge: along the wire, across it; alone it
                                    # is more than a metal's least area (Mn.d), whatever the router adds to it
# A contact's and a via's resistance, ohm: the process specification's typical ones (17 on a source
# or drain, 15 on polysilicon; 9 for Via1 to Via4), where the technology LEF has its largest (22, 20).
# They are in a line driver's path and in a comparator's, and the transistors are at their typical.
CUTS = {"licon": 17.0, "via1": 9.0, "via2": 9.0, "via3": 9.0, "via4": 9.0}

OPENROAD = r"""# Wire %(top)s on IHP SG13G2: written by pgrin.
set lib %(lib)s
read_lef $lib/lef/sg13g2_tech.lef
read_lef $lib/lef/sg13g2_stdcell.lef
read_lef %(top)s_cells.lef
read_def %(top)s_placed.def
foreach {layer xo xp yo yp} {Metal1 0 0.48 0 0.42  Metal2 0 0.48 0 0.42  Metal3 0 0.48 0 0.42
                             Metal4 0 0.48 0 0.42  Metal5 0 0.48 0 0.42
                             TopMetal1 1.64 3.28 1.64 3.28  TopMetal2 2.0 4.0 2.0 4.0} {
  make_tracks $layer -x_offset $xo -x_pitch $xp -y_offset $yo -y_pitch $yp
}
add_global_connection -net VDD -pin_pattern {^VDD$} -power
add_global_connection -net VSS -pin_pattern {^VSS$} -ground
global_connect
set_voltage_domain -name CORE -power VDD -ground VSS
define_pdn_grid -name rails -voltage_domains CORE
add_pdn_stripe -grid rails -layer Metal1 -width 0.44 -followpins
%(straps)s
pdngen
filler_placement {sg13g2_fill_2 sg13g2_fill_1}
set_thread_count %(threads)d
set_routing_layers -signal Metal2-Metal5
global_route
detailed_route
write_def %(top)s.def
set die [[ord::get_db_block] getDieArea]
puts [format "PGRIN die %%.3f %%.3f" [expr {[$die dx] / 1000.0}] [expr {[$die dy] / 1000.0}]]
"""

STRAPS = ("add_pdn_stripe -grid rails -layer Metal4 -width 0.62 -spacing 0.82 -pitch %(pitch).2f -offset %(offset).2f\n"
          "add_pdn_connect -grid rails -layers {Metal1 Metal4}")


def available():
    """OpenROAD and layopt are both there."""
    return tree_layout.available()


def standard_widths(pdk_root=None):
    """{standard cell: its width in nm}, from the PDK's LEF."""
    lib = os.path.dirname(os.path.dirname(cells.library_files(pdk_root)[0]))
    with open(os.path.join(lib, "lef", "sg13g2_stdcell.lef")) as f:
        text = f.read()
    return {m.group(1): int(round(1000 * float(m.group(2))))
            for m in re.finditer(r"^MACRO (\S+)\n(?:(?!^END ).*\n)*?\s+SIZE (\S+) BY", text, re.M)}


def place(plan, widths):
    """Where each instance goes.

    plan: the rows from the bottom up, each [(instance, cell)] left to
    right; a number in a row is that many empty sites.  widths: {cell: nm}.
    Rows are flipped in turn, as the standard cells' are, so that they share
    their rails.  Returns ({instance: (cell, x, y, orientation)}, the core's
    width and height), nm from the die's corner.
    """
    where, most = {}, 0
    for r, row in enumerate(plan):
        x = MARGIN_X
        for item in row:
            if isinstance(item, int):
                x += item * rows.SITE
                continue
            inst, cell = item
            if widths[cell] % rows.SITE:
                raise ValueError("%s is not a whole number of sites wide" % cell)
            where[inst] = (cell, x, MARGIN_Y + r * rows.H, "N" if r % 2 == 0 else "FS")
            x += widths[cell]
        most = max(most, x - MARGIN_X)
    return where, (most, len(plan) * rows.H)


def port(edge, at, core):
    """A port's place on the die's edge: (layer, x, y, half sizes), nm.
    edge: "left", "right" (Metal3, at a height) or "bottom", "top" (Metal2,
    at a distance along); `at` is in nm from the core's corner and is moved
    to the nearest track."""
    die = (core[0] + 2 * MARGIN_X, core[1] + 2 * MARGIN_Y)
    if edge in ("left", "right"):
        y = int(round((MARGIN_Y + at) / 420.0)) * 420
        x = PIN[0] // 2 if edge == "left" else die[0] - PIN[0] // 2
        return ("Metal3", x, y, PIN[0] // 2, PIN[1] // 2)
    x = int(round((MARGIN_X + at) / 480.0)) * 480
    y = PIN[0] // 2 if edge == "bottom" else die[1] - PIN[0] // 2
    return ("Metal2", x, y, PIN[1] // 2, PIN[0] // 2)


def placed_def(top, where, core, nets, ports):
    """The placement as DEF text.

    nets: {net: [(instance, pin)]}; ports: {net: (edge, at)} as port() takes
    them.  A port's net carries its name.
    """
    die = (core[0] + 2 * MARGIN_X, core[1] + 2 * MARGIN_Y)
    out = ["VERSION 5.8 ;", "DIVIDERCHAR \"/\" ;", "BUSBITCHARS \"[]\" ;", "DESIGN %s ;" % top,
           "UNITS DISTANCE MICRONS 1000 ;", "DIEAREA ( 0 0 ) ( %d %d ) ;" % die]
    for r in range(core[1] // rows.H):
        out.append("ROW ROW_%d CoreSite %d %d %s DO %d BY 1 STEP %d 0 ;" % (
            r, MARGIN_X, MARGIN_Y + r * rows.H, "N" if r % 2 == 0 else "FS", core[0] // rows.SITE, rows.SITE))
    out.append("COMPONENTS %d ;" % len(where))
    for inst in sorted(where):
        cell, x, y, orient = where[inst]
        out.append("  - %s %s + FIXED ( %d %d ) %s ;" % (inst, cell, x, y, orient))
    out += ["END COMPONENTS", "PINS %d ;" % len(ports)]
    for name in sorted(ports):
        layer, x, y, hx, hy = port(ports[name][0], ports[name][1], core)
        out.append("  - %s + NET %s + DIRECTION INOUT + USE SIGNAL + LAYER %s ( %d %d ) ( %d %d ) + FIXED ( %d %d ) N ;"
                   % (name, name, layer, -hx, -hy, hx, hy, x, y))
    out += ["END PINS", "NETS %d ;" % len(nets)]
    for name in sorted(nets):
        ends = ["( %s %s )" % e for e in sorted(nets[name])]
        if name in ports:
            ends.insert(0, "( PIN %s )" % name)
        if len(ends) < 2:
            raise ValueError("the net %s has one end" % name)
        out.append("  - %s %s + USE SIGNAL ;" % (name, " ".join(ends)))
    out += ["END NETS", "END DESIGN"]
    return "\n".join(out) + "\n"


def wire(work, top, own, text, pdk_root=None, straps=None, timeout=1800):
    """Write the cells `own` (rows.Cell) and the placement `text` into
    `work` and let OpenROAD wire it.  straps: (pitch, offset) of the Metal4
    straps over the rails in um, or None for none.  Leaves <top>.def;
    returns dict(die, violations, wire_length), lengths in m."""
    lib = os.path.dirname(os.path.dirname(cells.library_files(pdk_root)[0]))
    with open(os.path.join(work, top + "_cells.gds"), "wb") as f:
        f.write(rows.gds(own))
    with open(os.path.join(work, top + "_cells.lef"), "w") as f:
        f.write(rows.lef(own))
    with open(os.path.join(work, top + "_placed.def"), "w") as f:
        f.write(text)
    with open(os.path.join(work, top + "_wire.tcl"), "w") as f:
        f.write(OPENROAD % dict(top=top, lib=lib, threads=min(8, os.cpu_count() or 1),
                                straps=STRAPS % dict(pitch=straps[0], offset=straps[1]) if straps else ""))
    # its log as it goes: a router that does not come to an end can be watched
    with open(os.path.join(work, top + "_wire.log"), "w") as f:
        try:
            code = subprocess.run(["openroad", "-exit", top + "_wire.tcl"], cwd=work, stdout=f,
                                  stderr=subprocess.STDOUT, timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            raise ValueError("OpenROAD had not wired %s after %d s: see %s_wire.log" % (top, timeout, top))
    with open(os.path.join(work, top + "_wire.log")) as f:
        log = f.read()
    errors = [l for l in log.splitlines() if "[ERROR" in l]
    die = re.search(r"^PGRIN die (\S+) (\S+)", log, re.M)
    if code != 0 or errors or not die:
        raise ValueError("OpenROAD did not finish: %s" % (errors[0] if errors else log.strip().splitlines()[-1][:200]))
    viol = re.findall(r"Number of violations = (\d+)", log)
    length = re.findall(r"Total wire length = (\d+) um", log)
    return dict(die=[1e-6 * float(die.group(1)), 1e-6 * float(die.group(2))],
                violations=int(viol[-1]) if viol else None,
                wire_length=1e-6 * float(length[-1]) if length else None)


def reference(text, pdk_root=None, ground="0"):
    """A twin's netlist (ngspice's dialect, with its subckts and the PDK's
    standard cells) as its transistors alone, one SPICE M line each with all
    its fingers together: what the extractor's are compared with.  The last
    subckt of `text` is the twin."""
    def val(t):
        m = re.match(r"([-+0-9.eE]+)([a-zA-Z]*)", t)
        return float(m.group(1)) * {"": 1.0, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15, "m": 1e-3}[m.group(2).lower()]

    subs, cur, last = {}, None, None
    files = [text.splitlines()]
    try:
        with open(cells.library_files(pdk_root)[0]) as f:
            files.insert(0, f.read().splitlines())
    except (OSError, ValueError):
        pass
    for lines in files:
        for line in lines:
            t = line.split()
            if not t:
                continue
            if t[0].lower() == ".subckt":
                cur = t[1]
                subs[cur] = (t[2:], [])
                if lines is files[-1]:
                    last = cur
            elif t[0].lower() == ".ends":
                cur = None
            elif cur and t[0][0] in "xX":
                subs[cur][1].append(t)
    out = []

    def expand(name, bind, path):
        ports, body = subs[name]
        for t in body:
            kv = dict(x.split("=", 1) for x in t if "=" in x)
            nodes = [x for x in t[1:] if "=" not in x]
            model, nodes = nodes[-1], nodes[:-1]
            here = [bind.get(n, ground if n == "0" else path + n) for n in nodes]
            if model in subs:
                expand(model, dict(zip(subs[model][0], here)), "%s%s/" % (path, t[0]))
                continue
            if "lv_nmos" not in model and "lv_pmos" not in model:
                raise ValueError("the twin's %s is neither a transistor nor a cell" % model)
            n = int(float(kv.get("m", kv.get("mult", "1"))))
            out.append("M%d %s %s %s %s %s W=%.6gU L=%.6gU" % (
                len(out) + 1, here[0], here[1], here[2], here[3],
                "sg13_lv_pmos" if "pmos" in model else "sg13_lv_nmos", 1e6 * val(kv["w"]) * n, 1e6 * val(kv["l"])))

    expand(last, {}, "")
    return "\n".join(out) + "\n"


def build(twins_dir, sub, own, plan, nets, ports, text, pdk_root=None, log=print, title="", straps=None,
          labels=None, resistors=(), head=(), circuit_ports=None, ground="0", picture=(1500, 1500), capacitors=(),
          supplies=None, lvs_passives=()):
    """Lay a twin out in twins_dir/<sub>_layout/ and write the circuit
    extracted from it as twins_dir/<sub>_layout.sp.

    own: the twin's cells (rows.Cell); plan: its rows (place()); nets and
    ports: as placed_def() takes them; text: the twin's netlist, which the
    extracted transistors are compared with.  labels, resistors, head: as
    tree_layout.circuit() takes them, with places in nm from the die's
    corner; capacitors and supplies: the same, as tree_layout.circuit()
    takes them.  lvs_passives: the twin's resistors and capacitors as the
    PDK's LVS is to find them (pdk_lvs.reference()).
    Returns the layout's record.
    """
    work = os.path.abspath(os.path.join(twins_dir, sub + "_layout"))
    os.makedirs(work, exist_ok=True)
    widths = standard_widths(pdk_root)
    widths.update({c.name: c.width for c in own})
    where, core = place(plan, widths)
    routed = wire(work, sub, own, placed_def(sub, where, core, nets, ports), pdk_root, straps)
    log("  layout: %.1f x %.1f um, %.0f um of wire, %s routing violations" % (
        1e6 * routed["die"][0], 1e6 * routed["die"][1], 1e6 * (routed["wire_length"] or 0), routed["violations"]))
    extra = dict(lefs=[os.path.join(work, sub + "_cells.lef")], libs=[os.path.join(work, sub + "_cells.gds")])
    um = lambda p: (p[0], p[1] / 1000.0, p[2] / 1000.0)
    deck, found = tree_layout.circuit(
        work, sub, reference(text, pdk_root, ground), circuit_ports or sorted(ports), pdk_root, title,
        labels={k: um(v) for k, v in (labels or {}).items()},
        resistors=[dict(a=(r["a"][0] / 1000.0, r["a"][1] / 1000.0), b=(r["b"][0] / 1000.0, r["b"][1] / 1000.0),
                        w=r["w"], l=r["l"]) for r in resistors], head=head, cuts=CUTS,
        capacitors=[dict(top=(c["top"][0] / 1000.0, c["top"][1] / 1000.0),
                         bottom=(c["bottom"][0] / 1000.0, c["bottom"][1] / 1000.0), w=c["w"], l=c["l"])
                    for c in capacitors], supplies=supplies, **extra)
    log("  extracted: %d transistors, %s the twin's netlist; %.0f fF of wiring" % (
        found["transistors"], "the same as" if found["matches"] else "NOT the same as", 1e15 * found["wiring"]))
    with open(os.path.join(twins_dir, sub + "_layout.sp"), "w") as f:
        f.write(deck)
    out = tree_layout.stream_out(work, sub, pdk_root, picture=picture, **extra)
    if out["drc_clean"] is not None:
        log("  design rules (the PDK's KLayout deck, density left out): %s" % ("clean" if out["drc_clean"] else "VIOLATIONS"))
    if out["gds"]:
        out.update(pdk_lvs.check(work, sub, pdk_root, lvs_passives, ground))
        log("  the PDK's LVS: %s" % pdk_lvs.text(out))
    return dict(dir=os.path.basename(work), file=sub + "_layout.sp", subckt=sub + "_layout",
                die=routed["die"], core=[1e-9 * core[0], 1e-9 * core[1]], wire_length=routed["wire_length"],
                violations=routed["violations"], extracted=found, stream=out)
