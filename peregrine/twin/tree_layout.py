# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""A layout of a standard-cell twin on IHP SG13G2 (the serializer's tree,
the deserializer's, the pattern generator), and the circuit extracted from it.

  place and route   OpenROAD, with the PDK's LEF and Liberty files: the
                    twin's cells as they are (nothing resized, buffered or
                    given a clock tree: the netlist's own buffers are the
                    clock's), the rows' supply rails on Metal1 joined by
                    straps on Metal4, signals on Metal2 to Metal5.
  extraction        layopt (a layout extractor in pure Python; set
                    PGRIN_LAYOPT to the directory that holds the package):
                    the DEF flattened with the cells' own GDS, transistors
                    recognized from the geometry, every net's wiring.  What
                    it finds is compared with the twin's netlist, device for
                    device.
  the circuit       the extracted transistors on the PDK's own wrappers, each
                    finger on its own nodes as its share of the transistor
                    it is a finger of, source and drain as drawn; every
                    conducting rectangle a node, with the resistance of the
                    wire and vias between them and each one's capacitance to
                    the substrate.
  stream out        KLayout: the DEF with the cells' GDS as one GDS and a
                    picture, and the PDK's design-rule check on it.
  the PDK's LVS     that GDS against the twin's netlist by IHP's own deck
                    (pdk_lvs.py): a second opinion on what layopt found.

Capacitance is to the substrate only: layopt's figures for the metals (the
LEF's), and for polysilicon over field the PDK's Magic extraction file's.
There is none between neighbouring wires, so nothing of what one net does to
another, and the supplies are ideal.  The rectangles of one source or drain
are joined by a nominal resistance.
"""

import os
import re
import shutil
import subprocess
import sys

from ..pdk import sg13g2
from . import pdk_lvs
from . import stdcell_sg13g2 as cells

# % of the core the cells are given to fill: the first that places.  The rows
# are whole and the core is cut to them, so a small tree may not fit the first.
UTILIZATION = (80, 70, 60, 50)
POLY_AREA, POLY_EDGE = 0.0874, 0.0445     # fF/um^2, fF/um: allpoly over field in ihp-sg13g2-extract.tech
R_DIFFUSION = 10.0                  # ohm between two rectangles of one source or drain (silicided)
SUPPLY = {"VDD": "vdd", "VSS": "vss"}

OPENROAD = r"""# Place and route %(top)s on IHP SG13G2: written by pgrin.
set lib %(lib)s
read_lef $lib/lef/sg13g2_tech.lef
read_lef $lib/lef/sg13g2_stdcell.lef
read_liberty $lib/lib/sg13g2_stdcell_typ_1p20V_25C.lib
read_verilog %(top)s.v
link_design %(top)s
create_clock -name clk -period %(period).4f [get_ports clk]
set_propagated_clock [all_clocks]
initialize_floorplan -utilization %(util)d -aspect_ratio 1.0 -core_space 2.0 -site CoreSite
foreach {layer xo xp yo yp} {Metal1 0 0.48 0 0.42  Metal2 0 0.48 0 0.42  Metal3 0 0.48 0 0.42
                             Metal4 0 0.48 0 0.42  Metal5 0 0.48 0 0.42
                             TopMetal1 1.64 3.28 1.64 3.28  TopMetal2 2.0 4.0 2.0 4.0} {
  make_tracks $layer -x_offset $xo -x_pitch $xp -y_offset $yo -y_pitch $yp
}
place_pins -hor_layers Metal3 -ver_layers Metal2
add_global_connection -net VDD -pin_pattern {^VDD$} -power
add_global_connection -net VSS -pin_pattern {^VSS$} -ground
global_connect
set_voltage_domain -name CORE -power VDD -ground VSS
define_pdn_grid -name rails -voltage_domains CORE
add_pdn_stripe -grid rails -layer Metal1 -width 0.44 -followpins
add_pdn_stripe -grid rails -layer Metal4 -width 0.62 -spacing 0.82 -pitch 24 -offset 2.4
add_pdn_connect -grid rails -layers {Metal1 Metal4}
pdngen
global_placement -density %(density).2f
detailed_placement
check_placement
filler_placement {sg13g2_fill_2 sg13g2_fill_1}
set_routing_layers -signal Metal2-Metal5
global_route
detailed_route
write_def %(top)s.def
report_design_area
set die [[ord::get_db_block] getDieArea]
set core [[ord::get_db_block] getCoreArea]
puts [format "PGRIN die %%.3f %%.3f" [expr {[$die dx] / 1000.0}] [expr {[$die dy] / 1000.0}]]
puts [format "PGRIN core %%.3f %%.3f" [expr {[$core dx] / 1000.0}] [expr {[$core dy] / 1000.0}]]
"""

KLAYOUT = r"""# The DEF with the cells' own GDS, as one GDS and as a picture: written by pgrin.
import pya
opt = pya.LoadLayoutOptions()
cfg = opt.lefdef_config
cfg.lef_files = [lib + "/lef/sg13g2_tech.lef", lib + "/lef/sg13g2_stdcell.lef"] + [f for f in lefs.split(",") if f]
cfg.macro_layout_files = [lib + "/gds/sg13g2_stdcell.gds"] + [f for f in libs.split(",") if f]
cfg.macro_resolution_mode = 2
cfg.map_file = tech + "/sg13g2.map"
cfg.read_lef_with_def = False
ly = pya.Layout()
ly.read(top + ".def", opt)
ly.write(top + ".gds")
view = pya.LayoutView()
view.load_layout(top + ".gds", True)
view.load_layer_props(tech + "/sg13g2.lyp")
view.max_hier()
view.set_config("background-color", "#ffffff")
view.set_config("grid-visible", "false")
view.set_config("text-visible", "false")
view.zoom_fit()
view.save_image(top + ".png", int(px), int(py))
"""


def layopt():
    """The layopt package, or None: from $PGRIN_LAYOPT (the directory that
    holds it) or wherever Python finds it."""
    where = os.environ.get("PGRIN_LAYOPT")
    if where and where not in sys.path:
        sys.path.insert(0, where)
    try:
        import layopt as package
        from layopt import compare, extract, geom, lefdef, rc, tech      # noqa: F401
    except ImportError:
        return None
    return package


def available():
    """OpenROAD and layopt are both there."""
    return bool(shutil.which("openroad")) and layopt() is not None


def _run(cmd, cwd, timeout, what):
    proc = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          universal_newlines=True, timeout=timeout)
    return proc.returncode, proc.stdout


def place_and_route(work, sub, text, period, pdk_root=None, utilization=UTILIZATION[0]):
    """Place and route the twin's netlist `text`; `period` is the clock's, s.

    Leaves <sub>.def in `work` and returns dict(die, core, cells_area,
    utilization, violations, wire_length), lengths in m.
    """
    lib = os.path.dirname(os.path.dirname(cells.library_files(pdk_root)[0]))
    with open(os.path.join(work, sub + ".v"), "w") as f:
        f.write(cells.as_verilog(text, cells.cell_pins(pdk_root)))
    with open(os.path.join(work, sub + "_pnr.tcl"), "w") as f:
        f.write(OPENROAD % dict(top=sub, lib=lib, period=period * 1e9, util=utilization,
                                density=min(0.95, utilization / 100.0 + 0.15)))
    code, log = _run(["openroad", "-exit", sub + "_pnr.tcl"], work, 1800, "OpenROAD")
    with open(os.path.join(work, sub + "_pnr.log"), "w") as f:
        f.write(log)
    errors = [l for l in log.splitlines() if "[ERROR" in l]
    die, core = re.search(r"^PGRIN die (\S+) (\S+)", log, re.M), re.search(r"^PGRIN core (\S+) (\S+)", log, re.M)
    if code != 0 or errors or not die or not core:
        raise ValueError("OpenROAD did not finish: %s" % (errors[0] if errors else log.strip().splitlines()[-1][:200]))
    viol = re.findall(r"Number of violations = (\d+)", log)
    wire = re.findall(r"Total wire length = (\d+) um", log)
    area = re.search(r"Design area (\S+) um\^2 (\d+)% utilization", log)
    return dict(die=[1e-6 * float(die.group(1)), 1e-6 * float(die.group(2))],
                core=[1e-6 * float(core.group(1)), 1e-6 * float(core.group(2))],
                cells_area=1e-12 * float(area.group(1)) if area else None,
                utilization=0.01 * float(area.group(2)) if area else None,
                violations=int(viol[-1]) if viol else None,
                wire_length=1e-6 * float(wire[-1]) if wire else None)


def _reference(text, pdk_root=None):
    """The twin's netlist as transistors, one for each of the cells' (all
    its fingers together, as the extractor combines them): SPICE M lines."""
    def val(t):
        m = re.match(r"([-+0-9.eE]+)([a-zA-Z]*)", t)
        return float(m.group(1)) * {"": 1.0, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15, "m": 1e-3}[m.group(2).lower()]

    lib, cur = {}, None
    with open(cells.library_files(pdk_root)[0]) as f:
        for line in f:
            t = line.split()
            if not t:
                continue
            if t[0].lower() == ".subckt":
                cur = t[1]
                lib[cur] = (t[2:], [])
            elif t[0].lower() == ".ends":
                cur = None
            elif cur and t[0][0] in "xX":
                lib[cur][1].append((t[1:5], t[5], dict(x.split("=", 1) for x in t[6:] if "=" in x)))
    out = []
    for line in text.splitlines():
        t = line.split()
        if not t or not t[0].startswith("x"):
            continue
        ports, devices = lib[t[-1]]
        bind = dict(zip(ports, t[1:-1]))
        for nodes, model, kv in devices:
            d, g, s, b = [bind.get(n, "%s.%s" % (t[0], n)).replace("vdd", "VDD").replace("vss", "VSS") for n in nodes]
            out.append("M%d %s %s %s %s %s W=%gU L=%gU" % (
                len(out) + 1, d, g, s, b, model, 1e6 * val(kv["w"]) * int(float(kv.get("m", "1"))), 1e6 * val(kv["l"])))
    return "\n".join(out) + "\n"


def extract(work, sub, text, pdk_root=None, title="The serializer's multiplexer tree"):
    """Extract <sub>.def of `work` with layopt, compare it with the twin's
    netlist `text`, and return (the extracted circuit as a subckt with the
    twin's ports, dict of what was found).  `title` heads the circuit."""
    ports = re.search(r"^\.subckt\s+\S+\s+(.*)$", text, re.M).group(1).split()
    return circuit(work, sub, _reference(text, pdk_root), ports, pdk_root, title)


def circuit(work, sub, reference, ports, pdk_root=None, title="", lefs=(), libs=(), labels=None,
            resistors=(), head=(), cuts=None, capacitors=(), supplies=None):
    """Extract <sub>.def of `work` with layopt and compare its transistors
    with `reference` (SPICE M lines, a device's fingers together).  Returns
    (the circuit as the subckt <sub>_layout with `ports`, dict of what was
    found).

    lefs, libs   LEF and GDS files of cells besides the standard cells'
    labels       {net: (layopt's layer, x, y in um)}: the names of nets that
                 no wire or pin of the DEF is on (they are joined by the
                 cells' own metal)
    resistors    [dict(a=(x, y), b=(x, y), w=, l=)]: polysilicon resistors
                 (the PDK's rppd) between first metal at a and b, um; the
                 polysilicon under the PDK's resistor layer is the device
                 and is cut out of the wiring
    capacitors   [dict(top=(x, y), bottom=(x, y), w=, l=)]: capacitors
                 between Metal5 and TopMetal1 (the PDK's cmim): a place on
                 the TopMetal1 of its upper plate and one on the Metal5 of
                 its lower plate, um, and its insulator's sizes
    supplies     {net: "vdd" or "vss"}: nets of the DEF that the cells' own
                 metal joins to a supply's rail (the rail then has that
                 net's name, and is the supply all the same)
    head         lines that go first in the subckt: its sources
    cuts         {layopt's cut layer: ohm}: a contact's or a via's
                 resistance, where layopt's own (the technology LEF's, the
                 process's largest) is not the one wanted
    """
    if layopt() is None:
        raise ValueError("layopt not found: set PGRIN_LAYOPT to the directory that holds the package")
    from layopt import compare, extract as lx, geom, lefdef, rc, tech
    t = tech.SG13G2
    t.carea.setdefault("poly", POLY_AREA)
    t.cfringe.setdefault("poly", POLY_EDGE)
    if resistors:
        t.layers.setdefault("polyres", (128, 0))
        t.res_markers.setdefault("poly", "polyres")
    if capacitors:
        # the insulator's layer is the upper plate: what stands on it does not reach the Metal5 under it
        t.layers.setdefault("mim", (36, 0))
        t.layers.setdefault("vmim", (129, 0))
        if ("mim", "vmim", "topmet1") not in t.mim:
            t.mim.append(("mim", "vmim", "topmet1"))
        if ("met5", "vmim", "topmet1") not in t.vias:
            t.vias.append(("met5", "vmim", "topmet1"))
    lib = os.path.dirname(os.path.dirname(cells.library_files(pdk_root)[0]))
    path = os.path.join(work, sub + ".def")
    fl = lefdef.def2flat(path, [lib + "/lef/sg13g2_tech.lef", lib + "/lef/sg13g2_stdcell.lef"] + list(lefs), "", t,
                         gds_lib=[lib + "/gds/sg13g2_stdcell.gds"] + list(libs) if libs else lib + "/gds/sg13g2_stdcell.gds")
    ex = lx.extract(fl, t, labels=dict(labels) if labels else None)
    kept = dict(t.rvia)
    t.rvia.update(cuts or {})
    try:
        return _deck(ex, t, lefdef.read_def(path), work, sub, reference, ports, title, labels, resistors, head,
                     capacitors, dict(SUPPLY, **(supplies or {})))
    finally:
        t.rvia.clear()
        t.rvia.update(kept)


def _deck(ex, t, d, work, sub, reference, ports, title, labels, resistors, head, capacitors=(), supply=SUPPLY):
    """The extraction `ex` compared with the reference and written as a circuit."""
    from layopt import compare, geom, rc
    ref = os.path.join(work, sub + "_ref.cir")
    with open(ref, "w") as f:
        f.write(reference)
    same = compare.compare_to_reference(ex, ref)
    found = dict(transistors=len(ex.devices), nets=same["our_nets"], reference=same["ref_devices"],
                 matches=bool(same["wl_match"] and same["isomorphic"] and same["degree_hist_match"]))
    if not found["matches"]:
        found["differs"] = dict(only_layout=sorted("%s l=%g w=%g x%d" % (k + (n,)) for k, n in same["wl_only_ours"].items()),
                                only_twin=sorted("%s l=%g w=%g x%d" % (k + (n,)) for k, n in same["wl_only_ref"].items()),
                                same_graph=bool(same["isomorphic"]))

    def node(sid):
        n = ex.net_of_shape[sid]
        # A name no net of the twin has.
        return supply.get(ex.nets[n].name) or "z%d_%d" % (n, sid)

    lines, fingers, n_r, n_c, c_all, by_net = [], 0, 0, 0, 0.0, {}
    sd = geom.BinIndex()
    for sid, sh in enumerate(ex.shapes):
        if sh.layer.startswith("sd_"):
            sd.add(sid, sh.rect)
    for dv in ex.devices:
        nf = max(1, len(dv.gate_ids))
        for gsid in dv.gate_ids:
            g = ex.shapes[gsid].rect
            a, b = (((g[0], g[1], g[0], g[3]), (g[2], g[1], g[2], g[3])) if dv.flow_axis == "x"
                    else ((g[0], g[1], g[2], g[1]), (g[0], g[3], g[2], g[3])))
            ta = [s for s in sd.query_touch(a) if ex.shapes[s].layer == "sd_" + dv.kind]
            tb = [s for s in sd.query_touch(b) if ex.shapes[s].layer == "sd_" + dv.kind]
            if not ta or not tb:
                raise ValueError("%s: a finger without a source or a drain" % dv.name)
            s_sid = next((s for s in ta if ex.net_of_shape[s] == dv.s), ta[0])
            d_sid = next((s for s in tb if ex.net_of_shape[s] == dv.d), tb[0])
            if ex.net_of_shape[s_sid] != dv.s:
                s_sid, d_sid = d_sid, s_sid
            if (ex.net_of_shape[s_sid], ex.net_of_shape[d_sid]) != (dv.s, dv.d):
                raise ValueError("%s: its finger's source and drain are not the device's" % dv.name)
            fingers += 1
            # A finger is its share of the whole transistor (m = 1 / fingers), not a transistor of one
            # finger: the PDK's model of a gate's edges depends on how many fingers there are, and its
            # own netlists of the cells give a transistor whole, with its fingers counted.
            lines.append("x%d %s %s %s %s %s w=%gu l=%gu ng=%d m=%.12g as=%gp ad=%gp ps=%gu pd=%gu" % (
                fingers, node(d_sid), node(gsid), node(s_sid), "vdd" if dv.kind == "p" else "vss", dv.model,
                round(dv.w, 4), round(dv.l, 4), nf, 1.0 / nf, round(dv.as_, 5), round(dv.ad, 5),
                round(dv.ps, 4), round(dv.pd, 4)))
    pins = {p.net or p.name: p for p in d.pins}
    scale = 1000.0 / d.dbu_per_um
    idle = 0
    # the nets a resistor's end or a capacitor's plate is on: a net between two pieces of resistor
    # has no transistor on it
    ends = [rc.shape_at(ex, "met1", *r[e]) for r in resistors for e in ("a", "b")]
    ends += [rc.shape_at(ex, layer, *c[k]) for c in capacitors for layer, k in (("topmet1", "top"), ("met5", "bottom"))]
    passive = set(ex.net_of_shape[sid] for sid in ends if sid is not None)
    for n in sorted(ex.nets):
        net = ex.nets[n]
        if net.name in supply or not net.shapes:
            continue
        if not net.devices and net.name not in ports and n not in passive:
            # Metal and polysilicon that no transistor, no port and no resistor or capacitor
            # touches: the filler cells' own.
            idle += 1
            continue
        total = rc.net_rc(ex, n, with_segments=False).c_fF
        c_all += total
        if not net.name[0].isdigit():
            by_net[net.name] = 1e-15 * total
        for seg in rc.net_segments(ex, n):
            if node(seg.a) != node(seg.b):
                n_r += 1
                lines.append("r%d %s %s %g" % (n_r, node(seg.a), node(seg.b), max(seg.r, 0.1)))
        # A source or drain drawn as several rectangles is one piece of silicon: the extractor
        # joins them as a net, and has no resistance for the join.
        for sid in net.shapes:
            if ex.shapes[sid].layer.startswith("sd_"):
                for other in sd.query_touch(ex.shapes[sid].rect):
                    if other > sid and ex.net_of_shape[other] == n and ex.shapes[other].layer == ex.shapes[sid].layer:
                        n_r += 1
                        lines.append("r%d %s %s %g" % (n_r, node(sid), node(other), R_DIFFUSION))
        # A rectangle's own capacitance, scaled so that the net's sum is that of its merged shape.
        own = {sid: rc.shape_c_fF(ex, sid) for sid in net.shapes}
        k = total / sum(own.values()) if sum(own.values()) > 0 else 0.0
        for sid, c in own.items():
            if c * k > 0:
                n_c += 1
                lines.append("c%d %s vss %gf" % (n_c, node(sid), round(c * k, 6)))
        if net.name[0].isdigit():
            continue
        # The net's name is the node of one of its rectangles: where its pin is, or a metal one.
        at, p = None, pins.get(net.name)
        if p is not None and p.rect is not None:
            layer = t.lef2tech.get(p.layer)
            x, y = 0.5 * (p.rect[0] + p.rect[2]) * scale, 0.5 * (p.rect[1] + p.rect[3]) * scale
            near = [(abs(0.5 * (ex.shapes[s].rect[0] + ex.shapes[s].rect[2]) - x)
                     + abs(0.5 * (ex.shapes[s].rect[1] + ex.shapes[s].rect[3]) - y), s)
                    for s in net.shapes if ex.shapes[s].layer == layer]
            at = min(near)[1] if near else None
        if at is None and labels and net.name in labels:
            at = rc.shape_at(ex, *labels[net.name])
        if at is None:
            metal = [s for s in net.shapes if ex.shapes[s].layer.startswith("met")]
            at = metal[0] if metal else net.shapes[0]
        lines.append("rn_%s %s %s 1m" % (net.name, net.name, node(at)))
    for k, r in enumerate(resistors):
        ends = [rc.shape_at(ex, "met1", *r[e]) for e in ("a", "b")]
        if None in ends or ex.net_of_shape[ends[0]] == ex.net_of_shape[ends[1]]:
            raise ValueError("a resistor of the layout has no two ends")
        lines.append("xr%d %s %s vss rppd w=%gu l=%gu" % (k + 1, node(ends[0]), node(ends[1]), r["w"], r["l"]))
    name_of = lambda sid: supply.get(ex.nets[ex.net_of_shape[sid]].name) or ex.nets[ex.net_of_shape[sid]].name
    plates = []
    for k, c in enumerate(capacitors):
        top, bottom = rc.shape_at(ex, "topmet1", *c["top"]), rc.shape_at(ex, "met5", *c["bottom"])
        if top is None or bottom is None or ex.net_of_shape[top] == ex.net_of_shape[bottom]:
            raise ValueError("a capacitor of the layout has no two plates")
        lines.append("xc%d %s %s cap_cmim w=%gu l=%gu" % (k + 1, node(top), node(bottom), c["w"], c["l"]))
        plates.append([name_of(top), name_of(bottom)])
    found.update(fingers=fingers, resistors=n_r, capacitors=n_c, wiring=1e-15 * c_all, idle_pieces=idle,
                 wiring_of=by_net)
    if resistors:
        found["poly_resistors"] = len(resistors)
        # the nets each one's ends are on: a net with no name of its own has the extractor's number
        found["poly_resistors_on"] = [[name_of(rc.shape_at(ex, "met1", *r[e])) for e in ("a", "b")] for r in resistors]
    if capacitors:
        found["plate_capacitors_on"] = plates
    deck = ("* %s as extracted from its layout (IHP SG13G2), written by pgrin.\n"
            "* %d transistors of %d fingers; %d resistors and %d capacitors of the wiring, %.1f fF in all.\n"
            "* Simulate it with the PDK's models.\n.subckt %s %s\n%s\n.ends\n"
            % (title, found["transistors"], fingers, n_r, n_c, c_all, sub + "_layout", " ".join(ports),
               "\n".join(list(head) + lines)))
    return deck, found


def stream_out(work, sub, pdk_root=None, lefs=(), libs=(), picture=(1500, 1500)):
    """<sub>.gds and <sub>.png of the DEF in `work` with KLayout, and the
    PDK's design-rule check (its density rules left out: a block this small
    cannot meet them alone).  Returns dict(gds, picture, drc_clean), each
    None where KLayout or the rule deck is missing or failed."""
    out = dict(gds=None, picture=None, drc_clean=None)
    if not shutil.which("klayout"):
        return out
    root = os.path.join(sg13g2.pdk_root(pdk_root), sg13g2.PDK)
    lib = os.path.dirname(os.path.dirname(cells.library_files(pdk_root)[0]))
    tech = os.path.join(root, "libs.tech", "klayout", "tech")
    with open(os.path.join(work, sub + "_stream.py"), "w") as f:
        f.write(KLAYOUT)
    _run(["klayout", "-zz", "-r", sub + "_stream.py", "-rd", "top=" + sub, "-rd", "lib=" + lib,
          "-rd", "tech=" + tech, "-rd", "lefs=" + ",".join(lefs), "-rd", "libs=" + ",".join(libs),
          "-rd", "px=%d" % picture[0], "-rd", "py=%d" % picture[1]], work, 600, "KLayout")
    if os.path.isfile(os.path.join(work, sub + ".gds")):
        out["gds"] = sub + ".gds"
    if os.path.isfile(os.path.join(work, sub + ".png")):
        out["picture"] = sub + ".png"
    runner = os.path.join(tech, "drc", "run_drc.py")
    if out["gds"] and os.path.isfile(runner):
        run_dir = os.path.join(work, sub + "_drc")
        shutil.rmtree(run_dir, ignore_errors=True)
        code, log = _run([sys.executable, runner, "--path=" + os.path.join(work, sub + ".gds"), "--run_dir=" + run_dir,
                          "--topcell=" + sub, "--no_density", "--no_recommended"], work, 1800, "the design-rule check")
        if "No DRC violations detected" in log:
            out["drc_clean"] = True
        elif "violations" in log.lower():
            out["drc_clean"] = False
    return out


def build(twins_dir, sub, text, period, pdk_root=None, log=print, title="The serializer's multiplexer tree"):
    """Lay the twin `text` out in twins_dir/<sub>_layout/ and write the
    circuit extracted from it as twins_dir/<sub>_layout.sp.  Returns the
    layout's record."""
    # The tools are run inside it: its path must not depend on where pgrin was started.
    work = os.path.abspath(os.path.join(twins_dir, sub + "_layout"))
    os.makedirs(work, exist_ok=True)
    pnr, target = None, None
    for target in UTILIZATION:
        try:
            pnr = place_and_route(work, sub, text, period, pdk_root, target)
            break
        except ValueError as e:
            if target == UTILIZATION[-1]:
                raise
            log("  layout: not at %d%% (%s)" % (target, str(e).split("] ")[-1][:80]))
    log("  layout: %.1f x %.1f um, %d%% of its rows filled, %.0f um of wire, %s routing violations" % (
        1e6 * pnr["die"][0], 1e6 * pnr["die"][1], round(100 * (pnr["utilization"] or 0)),
        1e6 * (pnr["wire_length"] or 0), pnr["violations"]))
    deck, found = extract(work, sub, text, pdk_root, title)
    log("  extracted: %d transistors, %s the twin's netlist; %.0f fF of wiring" % (
        found["transistors"], "the same as" if found["matches"] else "NOT the same as", 1e15 * found["wiring"]))
    with open(os.path.join(twins_dir, sub + "_layout.sp"), "w") as f:
        f.write(deck)
    out = stream_out(work, sub, pdk_root)
    if out["drc_clean"] is not None:
        log("  design rules (the PDK's KLayout deck, density left out): %s" % ("clean" if out["drc_clean"] else "VIOLATIONS"))
    if out["gds"]:
        out.update(pdk_lvs.check(work, sub, pdk_root))
        log("  the PDK's LVS: %s" % pdk_lvs.text(out))
    return dict(dir=os.path.basename(work), file=sub + "_layout.sp", subckt=sub + "_layout", utilization_target=target,
                place_and_route=pnr, extracted=found, stream=out)
