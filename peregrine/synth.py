# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The frames' logic on the IHP SG13G2 standard cells: what it takes.

The three blocks of a generated IP that make, find and keep its frames
(<name>_ftx, <name>_frx, <name>_conn: emit/frames.py) are written as
hardware.  Here they are

  synthesised   yosys: flattened, the registers that take a clock's falling
                edge given its rising edge through one inverter (the
                library's flip-flops take the rising edge), the registers
                that are written only now and then put behind clock gates
                (the library's sg13g2_lgcp_1), mapped to the cells with abc,
                a buffer on every output that is one net with another
  placed        OpenROAD: placed at 40% of the rows, the long and heavy nets
                buffered, the paths that are too slow repaired, the clocks'
                trees built (on each clock's port's net, and on each net a
                clock gate or an inverter drives), and timed with the clocks
                as the trees bring them and wires estimated from where the
                cells are.  No routing
  run           Icarus Verilog: the netlists in the IP's own frames'
                testbench, in place of the blocks as written, with the PDK's
                models of the cells
  weighed       OpenROAD again: the power of the placed blocks with the
                switching of such a run (lane 0's two blocks and end a's
                connection), and the library as power_lib() writes it

The clocks they are timed at are the ones they would have: a frame's maker at
a word's time, its finder at a block's (it is given the lane's sample clock,
of which one edge a block does anything: timed and weighed as that clock
gated to the blocks), the connection's sending half at a frame's and its
receiving half at a word's.

The trees are not a nicety.  A clock gate of the library that drives the
hundreds of registers behind it by itself gives them edges of some
nanoseconds, and OpenROAD's power then goes by those: more energy for each
edge, and no more edges than such slopes have room for.  Without the trees
the power of the registers did not follow their clock at all.

And they are built here, not by OpenROAD's tree builder (TritonCTS).  That
one halves a net of a hundred or two registers until a buffer has fewer than
eight of them, which leaves it four as often as seven, and puts more buffers
above those; it makes the clock as late at the registers behind no gate as
behind one, with chains of buffers that run at the clock's own rate; and it
does all of it with the buffer it is told is the root's.  With the library's
largest, as it was used here at first, the clocks' cells took more than the
flip-flops they served; with small ones its trees were deeper, and the paths
that end at a clock gate longer.  A tree here is the library's small
buffers, eight loads to each (the most the library lets a cell drive), the
loads that lie together together: see _trees().

Every tool is run under a limit on its memory: a block that is not written as
hardware takes yosys to tens of gigabytes.
"""

import json
import os
import re
import resource
import shutil
import subprocess

from .pdk import sg13g2

BLOCKS = ("ftx", "frx", "conn")
CORNERS = ("typ_1p20V_25C", "slow_1p08V_125C")
GATE = "sg13g2_lgcp_1"
LIMIT = 10 * 2 ** 30                # bytes of address space a tool may have
FAN = 8                             # loads a clock net or a buffer of its tree has at most: the library's limit for a cell
TREE = ("sg13g2_buf_2", "sg13g2_buf_4")   # a clock tree's cells: those at the registers, and those above them
# the layers' resistance and capacitance: the values OpenROAD's own test data has for this PDK
_RC = """set_layer_rc -layer Metal1 -capacitance 3.49E-05 -resistance 0.135e-03
set_layer_rc -layer Metal2 -capacitance 1.81E-05 -resistance 0.103e-03
set_layer_rc -layer Metal3 -capacitance 2.14962E-04 -resistance 0.103e-03
set_layer_rc -layer Metal4 -capacitance 1.48128E-04 -resistance 0.103e-03
set_layer_rc -layer Metal5 -capacitance 1.54087E-04 -resistance 0.103e-03
set_wire_rc -signal -layer Metal2
set_wire_rc -clock -layer Metal5
"""


def _run(cmd, cwd, env=None, timeout=3600):
    def limit():
        resource.setrlimit(resource.RLIMIT_AS, (LIMIT, LIMIT))
    r = subprocess.run(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       universal_newlines=True, timeout=timeout, preexec_fn=limit)
    return r.returncode, r.stdout


def _tool(name, var):
    exe = os.environ.get(var) or shutil.which(name)
    if not exe:
        raise ValueError("%s is needed (on PATH, or %s names it)" % (name, var))
    return exe


def _lib(pdk_root, corner=CORNERS[0]):
    base = os.path.join(sg13g2.pdk_root(pdk_root), sg13g2.PDK, "libs.ref", "sg13g2_stdcell")
    return base, os.path.join(base, "lib", "sg13g2_stdcell_%s.lib" % corner)


def load(ipdir):
    """(name, spec) of the IP in `ipdir`, from its .json."""
    for f in sorted(os.listdir(ipdir)):
        if f.endswith(".json"):
            with open(os.path.join(ipdir, f)) as h:
                d = json.load(h)
            if "spec" in d:
                return d["spec"]["name"], d["spec"]
    raise ValueError("%s: no generated IP there" % ipdir)


def clocks(spec):
    """The clocks' periods in ns: dict(word, block, frame, bit)."""
    ui = 1e9 / spec["rate"]
    return dict(bit=ui, word=spec["word"] * ui, block=(spec["repair"] + 1) * ui,
                frame=spec["frame"] * (spec["repair"] + 1) * ui)


def _sdc(name, block, spec, power=False):
    """The clocks of a block.  power: for a frame's maker behind a
    serializer that shifts, the clock is the bit's and its gate lets a word's
    edge through: the gate is then weighed with the clock it really has."""
    c = clocks(spec)
    tree = spec.get("ser") == "tree"
    if block == "ftx":
        return "create_clock -name word -period %.6g [get_ports %s]\n" % (
            c["bit"] if power and not tree else c["word"], "tclk" if tree else "clk")
    if block == "frx":
        return "create_clock -name block -period %.6g [get_ports bclk]\n" % c["block"]
    return ("create_clock -name frame -period %.6g [get_ports soon]\n"
            "create_clock -name word -period %.6g [get_ports clk]\n"
            "set_clock_groups -asynchronous -group frame -group word\n" % (c["frame"], c["word"]))


def _ports(block, spec):
    """The ports a block's clocks come in at."""
    if block == "ftx":
        return ("tclk",) if spec.get("ser") == "tree" else ("clk",)
    return ("bclk",) if block == "frx" else ("soon", "clk")


# A clock net's tree.  @FAN@, @LEAF@, @ABOVE@, @GATE@ and @PORTS@ are filled in by _trees().
_TREE = r"""proc tree_at {pin} {
  set box [[sta::sta_to_db_inst [$pin instance]] getBBox]
  return [list [expr {([$box xMin] + [$box xMax]) / 2.0}] [expr {([$box yMin] + [$box yMax]) / 2.0}] $pin]
}
# pins, each as {x y pin}, in n groups: cut across the longer side of where they lie, each side with
# its share of the groups and as many pins as that share is of them all
proc tree_split {pins n} {
  if {$n <= 1} { return [list $pins] }
  set xs [lsort -real [lmap e $pins {lindex $e 0}]]
  set ys [lsort -real [lmap e $pins {lindex $e 1}]]
  set side [expr {([lindex $xs end] - [lindex $xs 0]) >= ([lindex $ys end] - [lindex $ys 0]) ? 0 : 1}]
  set pins [lsort -real -index $side $pins]
  set na [expr {($n + 1) / 2}]
  set cut [expr {int(ceil(double([llength $pins]) * $na / $n))}]
  return [concat [tree_split [lrange $pins 0 [expr {$cut - 1}]] $na] \
                 [tree_split [lrange $pins $cut end] [expr {$n - $na}]]]
}
# one level: a buffer for every @FAN@ of the pins or fewer, in the middle of them.  Returns the buffers' inputs
proc tree_level {net pins cell name} {
  set at {}
  foreach p $pins { lappend at [tree_at $p] }
  set new {}
  set i 0
  foreach g [tree_split $at [expr {([llength $pins] + @FAN@ - 1) / @FAN@}]] {
    set x 0.0
    set y 0.0
    foreach e $g { set x [expr {$x + [lindex $e 0]}]; set y [expr {$y + [lindex $e 1]}] }
    set x [ord::dbu_to_microns [expr {int($x / [llength $g])}]]
    set y [ord::dbu_to_microns [expr {int($y / [llength $g])}]]
    set b [insert_buffer -buffer_cell [get_lib_cells $cell] -net $net -load_pins [lmap e $g {lindex $e 2}] \
             -location [list $x $y] -buffer_name "clktree_${name}_${i}_" -net_name "clknet_${name}_${i}_"]
    lappend new [get_pins [get_full_name $b]/A]
    incr i
  }
  return $new
}
proc tree_build {net name} {
  set pins [get_pins -of_objects $net -filter "direction == input"]
  set loads [llength $pins]
  set made 0
  for {set level 0} {[llength $pins] > @FAN@} {incr level} {
    set pins [tree_level $net $pins [expr {$level ? "@ABOVE@" : "@LEAF@"}] "${name}_$level"]
    incr made [llength $pins]
  }
  puts "TREE [get_full_name $net]: $loads loads, $made buffers"
  return $made
}
# a clock's nets: the one given, and those that the clock gates, inverters and buffers on it drive
proc tree_nets {net} {
  set out [list $net]
  foreach p [get_pins -of_objects $net -filter "direction == input"] {
    set c [$p instance]
    set ref [get_property $c ref_name]
    if {$ref ne "@GATE@" && ![string match "sg13g2_inv_*" $ref] && ![string match "sg13g2_buf_*" $ref]} { continue }
    foreach o [get_pins -of_objects $c -filter "direction == output"] {
      set n [get_nets -quiet -of_objects $o]
      if {[llength $n]} { set out [concat $out [tree_nets $n]] }
    }
  }
  return $out
}
set nets {}
foreach port {@PORTS@} { set nets [concat $nets [tree_nets [get_nets $port]]] }
set made 0
set i 0
foreach net $nets {
  incr made [tree_build $net "t$i"]
  incr i
}
puts "TREES $made"
"""


def _trees(block, spec):
    """The Tcl that builds a block's clock trees.  A clock's nets are its
    port's and those that the clock gates, inverters and buffers on it
    drive.  Each that has more than FAN loads is given buffers, FAN loads to
    a buffer at most and the loads that lie together together, level upon
    level until what drives the net has FAN or fewer: every load of a net is
    then behind as many buffers as any other of it.  A net with FAN loads or
    fewer is left as it is (a frame's maker behind a serializer that
    shifts: the bit clock goes to two gates and one register, and buffers
    there would run at the bit rate to bring the clock to three cells).

    Nothing brings the registers behind a gate level with those behind
    none: the paths between them are timed with the clocks as they come, and
    a path that is then too short is lengthened where the data goes, which
    switches less than a clock does."""
    t = _TREE
    for k, v in (("FAN", str(FAN)), ("LEAF", TREE[0]), ("ABOVE", TREE[1]), ("GATE", GATE),
                 ("PORTS", " ".join(_ports(block, spec)))):
        t = t.replace("@%s@" % k, v)
    return t


def power_lib(lib, path):
    """Write the cell library `lib` to `path` as OpenROAD's power is to read
    it.  The library gives the energy a pin's edge takes inside its cell for
    each state of the cell's other pins (`when`), and once more without a
    state: the default, which is for the states that are not named.
    OpenROAD's timing engine adds the default to every state's where the pin
    is an input, so a flip-flop's clock, whose states are all named, is
    reckoned at about twice what the library says.  Here the default is
    written out for the states that are not named, and is no more a default.
    Returns the number of defaults done so."""
    with open(lib) as f:
        text = f.read()
    head = re.compile(r"(\w+)\s*\(([^()]*)\)\s*\{")

    def groups(start, end):
        """(kind, name, body's start, body's end, group's start, group's end) of the groups in text[start:end]."""
        i = start
        while True:
            m = head.search(text, i, end)
            if not m:
                return
            depth, j = 1, m.end()
            while depth:
                c = text[j]
                if c == '"':
                    j = text.index('"', j + 1)
                elif c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                j += 1
            yield m.group(1), m.group(2).strip(), m.end(), j - 1, m.start(), j
            i = j

    def holds(when, state):
        expr = re.sub(r"[&*]", " and ", when.replace("!", " not ").replace("+", " or "))
        return bool(eval(expr, {"__builtins__": {}}, state))

    edits = []
    lib_ = next(groups(0, len(text)))
    for kind, _, a, b, _, _ in groups(lib_[2], lib_[3]):
        if kind != "cell":
            continue
        for kind2, _, a2, b2, _, _ in groups(a, b):
            if kind2 != "pin":
                continue
            sets = {}
            for kind3, _, a3, b3, g0, g1 in groups(a2, b2):
                if kind3 != "internal_power":
                    continue
                body = text[a3:b3]
                rel = re.search(r'related_pin\s*:\s*"([^"]*)"', body)
                when = re.search(r'\bwhen\s*:\s*"([^"]*)"', body)
                sets.setdefault(rel.group(1) if rel else None, []).append(
                    (when.group(1) if when else None, a3, g0, g1))
            for found in sets.values():
                whens = [w for w, _, _, _ in found if w is not None]
                rest = [x for x in found if x[0] is None]
                if not whens or len(rest) != 1:
                    continue
                names = sorted(set(re.findall(r"[A-Za-z_]\w*", " ".join(whens))))
                _, a3, g0, g1 = rest[0]
                copies = []
                for n in range(2 ** len(names)):
                    state = {x: bool((n >> i) & 1) for i, x in enumerate(names)}
                    if not any(holds(w, state) for w in whens):
                        copies.append(text[g0:a3] + '\n        when : "%s";' % "&".join(
                            x if state[x] else "!" + x for x in names) + text[a3:g1])
                edits.append((g0, g1, "\n      ".join(copies)))
    for g0, g1, new in sorted(edits, reverse=True):
        text = text[:g0] + new + text[g1:]
    with open(path, "w") as f:
        f.write(text)
    return len(edits)


def synthesize(ipdir, work, params=None, pdk_root=None, gate=True):
    """Synthesise the three blocks of the IP in `ipdir` into `work`
    (<block>.syn.v).  params: {parameter: value} of the connection's, where
    the testbench that is to run the netlist sets them (a netlist has none).
    gate: registers behind clock gates.  Returns {block: dict(cells, flops,
    gates, area: um^2 of cells, netlist)}."""
    work = os.path.abspath(work)
    name, spec = load(ipdir)
    yosys = _tool("yosys", "YOSYS")
    _, lib = _lib(pdk_root)
    c = clocks(spec)
    os.makedirs(work, exist_ok=True)
    with open(os.path.join(work, "bb.v"), "w") as f:
        f.write("(* blackbox *) module %s (output GCLK, input CLK, input GATE); endmodule\n" % GATE)
    out = {}
    for b in BLOCKS:
        src = os.path.abspath(os.path.join(ipdir, "vams", "%s_%s.v" % (name, b)))
        top = "%s_%s" % (name, b)
        target = dict(ftx=c["word"], frx=c["block"], conn=2.0 * c["word"])[b]
        set_ = ("chparam %s %s\n" % (" ".join("-set %s %d" % kv for kv in sorted(params.items())), top)
                if params and b == "conn" else "")
        script = ("read_verilog -lib bb.v\nread_verilog %s\n%shierarchy -top %s\nsynth -top %s -flatten\n"
                  # the library's flip-flops take a clock's rising edge.  Registers written on the falling
                  # one are made registers of the rising edge of the clock inverted, and the inverters
                  # one (dfflibmap would give every register its own); they can then go behind the gates
                  "dfflegalize -cell $_DFF_P_ 01 -cell $_DFFE_P?_ 01 -cell $_DFF_P??_ 01 -cell $_DFFE_P???_ 01\n"
                  "opt_merge\nopt_clean\n%s"
                  "dfflibmap -liberty %s\nabc -D %d -liberty %s\nopt_clean -purge\n"
                  "hilomap -singleton -hicell sg13g2_tiehi L_HI -locell sg13g2_tielo L_LO\n"
                  # an output that is one net with another gets a cell of its own: OpenROAD writes
                  # such a pair back as a loop
                  "insbuf -buf sg13g2_buf_1 A X\nopt_clean -purge\ntee -o %s.stat stat -liberty %s\n"
                  "write_verilog -noattr %s.syn.v\n"
                  % (src, set_, top, top,
                     "clockgate -pos %s GATE:CLK:GCLK -min_net_size 4\n" % GATE if gate else "",
                     lib, int(round(1000 * target)), lib, b, lib, b))
        with open(os.path.join(work, b + ".ys"), "w") as f:
            f.write(script)
        rc, said = _run([yosys, "-q", "-l", b + ".log", b + ".ys"], work)
        if rc != 0:
            raise ValueError("yosys failed on %s:\n%s" % (top, said[-1200:]))
        with open(os.path.join(work, b + ".stat")) as f:
            stat = f.read()

        def count(pat):
            return sum(int(m) for m in re.findall(r"^\s*(\d+)\s+\S+\s+%s\s*$" % pat, stat, re.M))
        out[b] = dict(cells=int(re.search(r"^\s*(\d+)\s+\S+\s+cells$", stat, re.M).group(1)),
                      flops=count(r"sg13g2_s?df\w+"), gates=count(GATE),
                      area=float(re.search(r"Chip area for module.*?:\s*([0-9.]+)", stat).group(1)),
                      netlist=os.path.join(work, b + ".syn.v"))
    return out


def place(ipdir, work, corner=CORNERS[0], pdk_root=None, blocks=None):
    """Place and buffer the synthesised blocks in `work` at a corner, build
    their clocks' trees, and time them.  Returns {block: dict(area: um^2 of
    cells, buffers, tree: cells of the clocks' trees, slack: {clock: ns},
    hold: {clock: ns of slack}, period: {clock: ns}, path: {clock: ns, the
    least its period may be}, netlist, db)} for the blocks asked for."""
    work = os.path.abspath(work)
    name, spec = load(ipdir)
    openroad = _tool("openroad", "OPENROAD")
    base, lib = _lib(pdk_root, corner)
    c = clocks(spec)
    out = {}
    for b in blocks or BLOCKS:
        top = "%s_%s" % (name, b)
        tcl = ("read_lef %s/lef/sg13g2_tech.lef\nread_lef %s/lef/sg13g2_stdcell.lef\nread_liberty %s\n"
               "read_verilog %s.syn.v\nlink_design %s\n%s%s"
               "initialize_floorplan -utilization 40 -aspect_ratio 1.0 -core_space 10 -site CoreSite\n"
               "foreach layer {Metal1 Metal2 Metal3 Metal4 Metal5} {\n"
               "  make_tracks $layer -x_offset 0 -x_pitch 0.48 -y_offset 0 -y_pitch 0.42\n}\n"
               "place_pins -hor_layers Metal3 -ver_layers Metal2\nglobal_placement -density 0.5\n"
               "detailed_placement\nestimate_parasitics -placement\nrepair_design\ndetailed_placement\n"
               "estimate_parasitics -placement\nrepair_timing -setup\ndetailed_placement\n"
               "estimate_parasitics -placement\n%s"
               "set_propagated_clock [all_clocks]\ndetailed_placement\nestimate_parasitics -placement\n"
               "repair_timing -setup\nrepair_timing -hold\ndetailed_placement\n"
               "estimate_parasitics -placement\nputs \"PLACED\"\nreport_design_area\n"
               "foreach g {frame word block} {\n  if {[llength [get_clocks -quiet $g]]} {\n"
               "    puts \"GROUP $g\"\n    report_checks -path_delay max -path_group $g -format summary\n"
               "    puts \"HOLD $g\"\n    report_checks -path_delay min -path_group $g -format summary\n  }\n}\n"
               "write_verilog %s.placed_%s.v\nwrite_db %s.%s.odb\n"
               % (base, base, lib, b, top, _sdc(name, b, spec), _RC, _trees(b, spec), b, corner, b, corner))
        with open(os.path.join(work, "place_%s.tcl" % b), "w") as f:
            f.write(tcl)
        rc, said = _run([openroad, "-exit", "place_%s.tcl" % b], work)
        with open(os.path.join(work, "place_%s_%s.log" % (b, corner)), "w") as f:
            f.write(said)
        if "PLACED" not in said:
            raise ValueError("OpenROAD did not place %s:\n%s" % (top, said[-1200:]))
        line = r" (\w+)\n(?:.*\n)*?\S+ \(\S+\)\s+\S+ \(\S+\)\s+(-?[0-9.]+)\s*$"
        slack = {g: float(s) for g, s in re.findall("GROUP" + line, said, re.M)}
        hold = {g: float(s) for g, s in re.findall("HOLD" + line, said, re.M)}
        period = dict(ftx=dict(word=c["word"]), frx=dict(block=c["block"]),
                      conn=dict(frame=c["frame"], word=c["word"]))[b]
        out[b] = dict(area=float(re.search(r"Design area (\S+) um\^2", said).group(1)),
                      buffers=sum(int(n) for n in re.findall(r"Inserted (\d+) buffers", said)),
                      tree=int(re.search(r"^TREES (\d+)$", said, re.M).group(1)),
                      slack=slack, hold=hold, period=period, path={g: period[g] - slack[g] for g in slack},
                      netlist=os.path.join(work, "%s.placed_%s.v" % (b, corner)),
                      db=os.path.join(work, "%s.%s.odb" % (b, corner)))
    return out


def gate_models(work, pdk_root=None):
    """The PDK's Verilog models of the cells as Icarus Verilog takes them:
    without their timing, and a flip-flop's output 10 ps after its clock."""
    base = os.path.join(_lib(pdk_root)[0], "verilog")
    with open(os.path.join(base, "sg13g2_stdcell.v")) as f:
        text = re.sub(r"\bspecify\b.*?\bendspecify\b", "", f.read(), flags=re.S)

    def joined(m):
        names = [x.strip() for x in m.group(1).split(",")]
        return m.group(0) + "\n" + "".join("\tassign %s = %s;\n" % (x, x[len("delayed_"):])
                                           for x in names if x.startswith("delayed_"))

    text = re.sub(r"wire\s+(delayed_[^;]*);", joined, text)
    text = re.sub(r"buf \((Q(?:_N)?), ", r"buf #0.01 (\1, ", text)
    path = os.path.join(work, "cells.v")
    with open(path, "w") as f:
        f.write(text)
    return [path, os.path.join(base, "sg13g2_udp.v")]


def run(ipdir, work, defines=None, netlists=None, pdk_root=None, vcd=None):
    """Run the IP's frames' testbench on Icarus Verilog and return what it
    said.  netlists: {block: file} to stand in for the blocks as written
    (synthesize()'s or place()'s; the connection's is given the parameters
    the testbench sets, which a netlist does not look at).  vcd: rows after
    which the blocks' switching is written to `work`/frames.vcd."""
    work = os.path.abspath(work)
    name, _ = load(ipdir)
    iverilog = os.environ.get("IVERILOG") or os.environ.get("VAMOS_IVERILOG") or _tool("iverilog", "IVERILOG")
    vvp = os.environ.get("VVP") or os.path.join(os.path.dirname(iverilog), "vvp")
    os.makedirs(work, exist_ok=True)
    vams = os.path.abspath(os.path.join(ipdir, "vams"))
    files = [os.path.join(vams, "%s_%s.v" % (name, x)) for x in ("net_tb", "fix", "net_line", "ser")]
    for b in BLOCKS:
        if netlists and b in netlists:
            with open(netlists[b]) as f:
                text = f.read()
            if b == "conn":
                i = text.index(");", text.index("module %s_conn" % name)) + 2
                text = (text[:i] + "\n  parameter PWIN = 0, PHI = 0, PLO = 0, RHI = 0, RLO = 0;   // not looked at"
                        + text[i:])
            path = os.path.join(work, "%s.gl.v" % b)
            with open(path, "w") as f:
                f.write(text)
            files.append(path)
        else:
            files.append(os.path.join(vams, "%s_%s.v" % (name, b)))
    if netlists:
        files += gate_models(work, pdk_root)
    defs = dict(defines or {})
    if vcd is not None:
        defs["VCD"] = vcd
    rc, said = _run([iverilog, "-g2012"] + ["-DPGRIN_%s=%s" % kv for kv in sorted(defs.items())]
                    + ["-o", "frames.vvp", "-s", name + "_net_tb"] + files, work)
    if rc != 0:
        raise ValueError("iverilog failed:\n%s" % said[-1200:])
    return _run([vvp, "frames.vvp"], work)[1]


def power(ipdir, work, corner=CORNERS[0], pdk_root=None):
    """The power of the placed blocks in `work` with the switching of
    `work`/frames.vcd (run(..., netlists=place()'s, vcd=...)): {block:
    dict(sequential, combinational, clock, total)} in W."""
    work = os.path.abspath(work)
    name, spec = load(ipdir)
    openroad = _tool("openroad", "OPENROAD")
    lib = os.path.join(work, "power_%s.lib" % corner)
    power_lib(_lib(pdk_root, corner)[1], lib)
    scope = dict(ftx="u_ftx_a0", frx="u_frx_b0", conn="u_conn_a")
    out = {}
    for b in BLOCKS:
        tcl = ("read_liberty %s\nread_db %s.%s.odb\n%sset_propagated_clock [all_clocks]\n%s"
               "estimate_parasitics -placement\n"
               "read_vcd -scope %s_net_tb/%s frames.vcd\nputs \"POWER\"\nreport_power\n"
               % (lib, b, corner, _sdc(name, b, spec, power=True), _RC, name, scope[b]))
        with open(os.path.join(work, "power_%s.tcl" % b), "w") as f:
            f.write(tcl)
        rc, said = _run([openroad, "-exit", "power_%s.tcl" % b], work)
        with open(os.path.join(work, "power_%s_%s.log" % (b, corner)), "w") as f:
            f.write(said)
        got = {k.lower(): float(v) for k, v in re.findall(
            r"^(Sequential|Combinational|Clock|Total)\s+\S+\s+\S+\s+\S+\s+(\S+)", said.split("POWER")[-1], re.M)}
        if "total" not in got:
            raise ValueError("OpenROAD gave no power for %s_%s:\n%s" % (name, b, said[-1200:]))
        out[b] = got
    return out


def report(ipdir, work, rows=100, err=42950, pdk_root=None, say=print):
    """The whole of it for the IP in `ipdir`: synthesised, placed at both
    corners, the placed netlists run beside the blocks as written, and
    weighed.  Returns dict(syn, placed: {corner: ...}, same, power)."""
    work = os.path.abspath(work)
    name, spec = load(ipdir)
    c = clocks(spec)
    syn = synthesize(ipdir, work, pdk_root=pdk_root)
    for b in BLOCKS:
        say("%s_%s  %d cells, %d flip-flops, %d clock gates, %.0f um^2"
            % (name, b, syn[b]["cells"], syn[b]["flops"], syn[b]["gates"], syn[b]["area"]))
    placed = {}
    for corner in CORNERS:
        placed[corner] = place(ipdir, work, corner, pdk_root)
        for b in BLOCKS:
            p = placed[corner][b]
            say("  placed %s: %s_%s %.0f um^2 of cells, %d buffers and %d cells in its clocks' trees; %s" % (
                corner, name, b, p["area"], p["buffers"], p["tree"], ", ".join(
                    "its longest path at the %s clock %.2f ns of %.2f%s" % (
                        g, p["path"][g], p["period"][g],
                        " (a path too short by %.2f ns)" % -p["hold"][g] if p["hold"].get(g, 0.0) < 0.0 else "")
                    for g in sorted(p["path"]))))
    defines = dict(ROWS=rows, ERR=err)
    nets = {b: placed[CORNERS[0]][b]["netlist"] for b in BLOCKS}

    def lines(text):
        return [x for x in text.splitlines() if x.startswith("PGRIN")]
    as_written = lines(run(ipdir, os.path.join(work, "rtl"), defines))
    as_placed = lines(run(ipdir, work, defines, nets, pdk_root, vcd=(3 * rows) // 5))
    same = as_written == as_placed and "PGRIN PASS" in as_placed
    say("  the placed netlists in the frames' testbench, %d rows: %s"
        % (rows, "as the blocks as written, line for line" if same else "NOT as the blocks as written"))
    pw = power(ipdir, work, CORNERS[0], pdk_root)
    for b in BLOCKS:
        say("  power %s_%s: %.2f mW (the flip-flops %.2f, the gates between %.2f, the clocks' cells %.2f)"
            % (name, b, 1e3 * pw[b]["total"], 1e3 * pw[b]["sequential"], 1e3 * pw[b]["combinational"],
               1e3 * pw[b]["clock"]))
    lanes = spec["lanes"]
    area = lanes * (placed[CORNERS[0]]["ftx"]["area"] + placed[CORNERS[0]]["frx"]["area"]) \
        + placed[CORNERS[0]]["conn"]["area"]
    watts = lanes * (pw["ftx"]["total"] + pw["frx"]["total"]) + pw["conn"]["total"]
    say("  an end of %d lanes: %.3f mm^2 of cells and %.1f mW, which is %.2f pJ for each bit on its lines"
        % (lanes, 1e-6 * area, 1e3 * watts, 1e12 * watts / (lanes * spec["rate"])))
    return dict(syn=syn, placed=placed, same=same, power=pw, area=area, watts=watts, clocks=c)
