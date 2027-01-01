# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The frames' logic synthesised onto the IHP SG13G2 cells (yosys), and its
netlists run in the frames' testbench beside the blocks as written (Icarus
Verilog).  A frame's maker and its finder are placed and given their clocks'
trees where there is an OpenROAD; placing all of it at both corners and
weighing it takes minutes and is not done here: `pgrin frames` does it."""

import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peregrine import engine, frames, synth
from peregrine.emit import write_all
from peregrine.spec import LinkSpec

BASE = dict(name="f", rate=4e9, length=2e-3, word=8, lanes=3, spares=1, repair=64, frame=4, power=15)


def _have():
    if not (os.environ.get("YOSYS") or shutil.which("yosys")):
        return "no yosys"
    if not (os.environ.get("IVERILOG") or os.environ.get("VAMOS_IVERILOG") or shutil.which("iverilog")):
        return "no Icarus Verilog"
    try:
        synth._lib(None)
    except ValueError:
        return "no IHP SG13G2 PDK (PDK_ROOT)"
    return ""


class TestTheClocks(unittest.TestCase):
    def test_what_the_blocks_are_timed_at(self):
        c = synth.clocks(dict(rate=4e9, word=8, repair=64, frame=4))
        self.assertAlmostEqual(c["word"], 2.0)
        self.assertAlmostEqual(c["block"], 16.25)
        self.assertAlmostEqual(c["frame"], 65.0)
        spec = dict(rate=4e9, word=8, repair=64, frame=4, ser="shift")
        self.assertIn("-period 2 [get_ports clk]", synth._sdc("f", "ftx", spec))
        # a frame's maker behind a serializer that shifts has the bit's clock, gated: weighed with that
        self.assertIn("-period 0.25 [get_ports clk]", synth._sdc("f", "ftx", spec, power=True))
        self.assertIn("[get_ports tclk]", synth._sdc("f", "ftx", dict(spec, ser="tree")))
        self.assertIn("-period 16.25 [get_ports bclk]", synth._sdc("f", "frx", spec))
        conn = synth._sdc("f", "conn", spec)
        self.assertIn("-period 65 [get_ports soon]", conn)
        self.assertIn("set_clock_groups -asynchronous", conn)


def _clock_nets(text, ports):
    """Of a netlist: ({clock net: its loads as (cell's type, instance, pin)}, {instance: type} of the
    flip-flops a clock does not come to).  A clock's nets are its port's and those the clock gates,
    inverters and buffers on them drive."""
    cells = {}
    for m in re.finditer(r"^\s*(sg13g2_\w+)\s+(\S+)\s*\((.*?)\);", text, re.M | re.S):
        cells[m.group(2)] = (m.group(1), dict(re.findall(r"\.(\w+)\(\s*\\?([^\s)]+)\s*\)", m.group(3))))
    loads = {}
    for inst, (ref, pins) in cells.items():
        for pin, net in pins.items():
            if pin not in ("X", "Y", "Q", "Q_N", "GCLK"):
                loads.setdefault(net, []).append((ref, inst, pin))
    nets, todo = {}, list(ports)
    while todo:
        net = todo.pop()
        nets[net] = loads.get(net, [])
        for ref, inst, pin in nets[net]:
            if ref == synth.GATE or ref.startswith(("sg13g2_inv_", "sg13g2_buf_")):
                todo += [n for p, n in cells[inst][1].items() if p in ("X", "Y", "GCLK")]
    left = {inst: ref for inst, (ref, pins) in cells.items() if "df" in ref and pins["CLK"] not in nets}
    return nets, left


class TestTheTrees(unittest.TestCase):
    SPEC = dict(rate=4e9, word=8, repair=64, frame=4, ser="shift")

    def test_what_a_tree_is(self):
        spec = self.SPEC
        self.assertEqual(synth._ports("ftx", spec), ("clk",))
        self.assertEqual(synth._ports("ftx", dict(spec, ser="tree")), ("tclk",))
        self.assertEqual(synth._ports("frx", spec), ("bclk",))
        self.assertEqual(synth._ports("conn", spec), ("soon", "clk"))
        tcl = synth._trees("conn", spec)
        self.assertIn("foreach port {soon clk}", tcl)
        # the library lets a cell drive eight: a net with no more loads gets no buffers, and no buffer more
        self.assertEqual(synth.FAN, 8)
        self.assertIn("{[llength $pins] > 8}", tcl)
        self.assertIn("[expr {([llength $pins] + 8 - 1) / 8}]", tcl)
        # small buffers at the registers, the next size above them
        self.assertIn('[expr {$level ? "sg13g2_buf_4" : "sg13g2_buf_2"}]', tcl)
        # a clock goes on through its gates, and through inverters and buffers
        self.assertIn('$ref ne "sg13g2_lgcp_1" && ![string match "sg13g2_inv_*" $ref]', tcl)
        self.assertNotIn("clock_tree_synthesis", tcl)           # (not OpenROAD's own builder)
        self.assertNotIn("@", tcl)
        self.assertEqual(tcl.count("{"), tcl.count("}"))
        self.assertEqual(tcl.count("["), tcl.count("]"))

    @unittest.skipUnless(shutil.which("tclsh"), "no tclsh")
    def test_the_loads_in_groups(self):
        # the cut of a net's loads into groups, in a Tcl of its own: every load in one group, none
        # over eight, none left nearly empty, and two groups on two sides of a line
        tcl = synth._trees("ftx", self.SPEC)
        proc = tcl[tcl.index("proc tree_split"):tcl.index("# one level")]
        rnd = random.Random(7)
        for n in (9, 16, 17, 64, 65, 112, 127, 207, 414, 458):
            wide, high = rnd.choice(((500.0, 300.0), (200.0, 450.0)))
            pts = [(rnd.uniform(0, wide), rnd.uniform(0, high), "p%d" % i) for i in range(n)]
            want = (n + synth.FAN - 1) // synth.FAN
            script = proc + "foreach g [tree_split {%s} %d] { puts [lmap e $g {lindex $e 2}] }\n" % (
                " ".join("{%r %r %s}" % p for p in pts), want)
            r = subprocess.run(["tclsh"], input=script, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               universal_newlines=True)
            self.assertEqual(r.returncode, 0, r.stdout)
            groups = [line.split() for line in r.stdout.splitlines()]
            self.assertEqual(len(groups), want, n)
            self.assertEqual(sorted(x for g in groups for x in g), sorted(p[2] for p in pts), n)
            self.assertLessEqual(max(map(len, groups)), synth.FAN, n)
            self.assertGreaterEqual(min(map(len, groups)), synth.FAN // 2 - 1, n)
            if want == 2:
                at = {p[2]: p for p in pts}
                side = 0 if wide > high else 1
                self.assertLess(max(at[x][side] for x in groups[0]), min(at[x][side] for x in groups[1]), n)


LIB = """library (l) {
  cell (ff) {
    pin (CLK) {
      direction : "input";
      internal_power () {
        when : "(D * RESET_B * Q)";
        rise_power (t) { values ( "1, 2" ); }
      }
      internal_power () {
        when : "!D&RESET_B";
        rise_power (t) { values ( "3, 4" ); }
      }
      internal_power () {
        rise_power (t) { values ( "5, 6" ); }
      }
    }
    pin (D) {
      internal_power () {
        when : "CLK";
        fall_power (t) { values ( "7" ); }
      }
      internal_power () {
        when : "!CLK";
        fall_power (t) { values ( "8" ); }
      }
      internal_power () {
        fall_power (t) { values ( "9" ); }
      }
    }
    pin (Q) {
      internal_power () {
        related_pin : "CLK";
        rise_power (t) { values ( "10" ); }
      }
    }
  }
  cell (buf) {
    pin (A) {
      internal_power () {
        rise_power (t) { values ( "11" ); }
      }
    }
  }
}
"""


class TestThePowerLibrary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pgrin-plib-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_default_is_for_the_states_not_named(self):
        src, out = os.path.join(self.tmp, "a.lib"), os.path.join(self.tmp, "b.lib")
        with open(src, "w") as f:
            f.write(LIB)
        self.assertEqual(synth.power_lib(src, out), 2)
        with open(out) as f:
            text = f.read()
        # the clock's: named are D R Q and !D R (Q or not); not named D R !Q and the four with R low
        self.assertEqual(text.count('"5, 6"'), 5)
        for when in ("D&!Q&RESET_B", "!D&!Q&!RESET_B", "D&!Q&!RESET_B", "!D&Q&!RESET_B", "D&Q&!RESET_B"):
            self.assertIn('when : "%s";\n        rise_power (t) { values ( "5, 6" ); }' % when, text)
        self.assertEqual(text.count('"1, 2"'), 1)
        self.assertEqual(text.count('"3, 4"'), 1)
        # the data's: CLK and !CLK are every state, so its default is for none
        self.assertNotIn('"9"', text)
        self.assertEqual(text.count('"7"') + text.count('"8"'), 2)
        # a pin with a default alone keeps it, and so does a cell with nothing else
        self.assertIn('related_pin : "CLK";\n        rise_power (t) { values ( "10" ); }', text)
        self.assertEqual(text.count('"11"'), 1)
        self.assertEqual(text.count("{"), text.count("}"))
        self.assertEqual(text.count("internal_power"), 2 + 5 + 2 + 1 + 1)
        # done again, there is nothing left to do
        self.assertEqual(synth.power_lib(out, src), 0)

    @unittest.skipIf(_have(), _have())
    def test_the_library_s_flip_flop(self):
        out = os.path.join(self.tmp, "p.lib")
        self.assertGreater(synth.power_lib(synth._lib(None)[1], out), 50)
        with open(out) as f:
            text = f.read()
        cell = text[text.index("cell (sg13g2_dfrbpq_1)"):text.index("cell (sg13g2_dfrbpq_2)")]
        clk = cell[cell.index("pin (CLK)"):cell.index("pin (D)")]
        # six states named by the library, and its default for the two a reset flip-flop is never in
        self.assertEqual(clk.count("internal_power"), 8)
        self.assertEqual(clk.count("when"), 8)


@unittest.skipIf(_have(), _have())
class TestSynthesised(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-synth-")
        cls.ip = os.path.join(cls.tmp, "ip")
        cls.design = engine.design_link(LinkSpec(**BASE))
        write_all(cls.design, cls.ip)
        # the connection as the run below sets it: a netlist has no parameters to set
        cls.params = dict(PWIN=32, PHI=1, PLO=1, RHI=6, RLO=1)
        cls.syn = synth.synthesize(cls.ip, os.path.join(cls.tmp, "syn"), params=cls.params)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_what_they_come_to(self):
        lay = self.design.blocks["frame"]
        P, H, C = lay["payload"], lay["header"], lay["crc"]
        ftx, frx, conn = self.syn["ftx"], self.syn["frx"], self.syn["conn"]
        # a frame's maker: the payload and header held after their first two words, the next word's bits of
        # them, 58 bits of scrambling, the check, a word, its count
        self.assertEqual(ftx["flops"], (P + H - 16) + 8 + 58 + C + 8 + 5 + 2)
        # its clock is let through for a word, and for a frame to what is held
        self.assertEqual(ftx["gates"], 2)
        # its finder: 58 bits before, three blocks of the frame, the check, the last good frame's payload
        # and header, and counts
        self.assertEqual(frx["flops"], 58 + 3 * 64 + C + P + H + 21)
        # it takes the clock's falling edge, which the library has no flip-flop for and no gate: one
        # inverter, and the good frame, the frame's blocks and what every block changes each behind a gate
        self.assertGreaterEqual(frx["gates"], 3)
        with open(frx["netlist"]) as f:
            text = f.read()
        self.assertEqual(len(re.findall(r"\(bclk\)", text)), 1)
        self.assertEqual(len(re.findall(r"sg13g2_inv_\d+\s+\S+\s*\(\s*\.A\(bclk\)", text)), 1)
        nets, left = _clock_nets(text, ["bclk"])
        self.assertEqual(left, {})
        behind = sorted(sum(1 for ref, _, _ in nets[n] if "df" in ref) for n in nets)
        self.assertEqual(behind[-3:], [58 + C, 3 * 64, P + H])
        # the connection: six rows of two payloads kept, the three lanes' payloads out and a row in
        self.assertGreater(conn["flops"], 6 * 2 * P + 3 * P + 2 * P)
        self.assertLess(conn["flops"], 6 * 2 * P + 3 * P + 2 * P + 260)
        self.assertGreater(conn["gates"], 6)
        for b in synth.BLOCKS:
            self.assertGreater(self.syn[b]["area"], 49.0 * self.syn[b]["flops"])
            self.assertLess(self.syn[b]["area"], 120.0 * self.syn[b]["flops"])
            with open(self.syn[b]["netlist"]) as f:
                text = f.read()
            self.assertNotIn("assign", text, b)                 # every output a cell's own
            self.assertNotIn("$_", text, b)                     # and nothing left that is not a cell

    def test_the_netlists_do_what_the_blocks_do(self):
        # wrong bits on the lines, blocks repaired, the swing asked by them: the same lines said
        defines = dict(ROWS=80, ERR=42950, **self.params)

        def lines(text):
            return [x for x in text.splitlines() if x.startswith("PGRIN")]
        written = lines(synth.run(self.ip, os.path.join(self.tmp, "rtl"), defines))
        self.assertIn("PGRIN PASS", written)
        self.assertTrue(any("net swing end=a" in x for x in written), written)
        gates = lines(synth.run(self.ip, os.path.join(self.tmp, "gl"), defines,
                                {b: self.syn[b]["netlist"] for b in synth.BLOCKS}))
        self.assertEqual(gates, written)

    @unittest.skipUnless(os.environ.get("OPENROAD") or shutil.which("openroad"), "no OpenROAD")
    def test_the_clocks_trees(self):
        # a frame's maker and its finder placed: no clock net with more loads than a cell may drive,
        # every flip-flop on one, every load of a net behind as many buffers as the rest of it
        blocks = ("ftx", "frx")
        placed = synth.place(self.ip, os.path.join(self.tmp, "syn"), blocks=blocks)
        self.assertEqual(sorted(placed), sorted(blocks))
        for b in blocks:
            with open(placed[b]["netlist"]) as f:
                text = f.read()
            nets, left = _clock_nets(text, synth._ports(b, synth.load(self.ip)[1]))
            self.assertEqual(left, {}, b)
            self.assertLessEqual(max(len(v) for v in nets.values()), synth.FAN, b)
            tree = [inst for v in nets.values() for ref, inst, pin in v if inst.startswith("clktree_")]
            self.assertEqual(len(tree), placed[b]["tree"], b)
            flops = self.syn[b]["flops"]
            self.assertGreaterEqual(len(tree), flops // synth.FAN, b)       # a buffer to eight registers,
            self.assertLess(len(tree), flops // 5, b)                       # and a seventh as many above those
            self.assertFalse([ref for v in nets.values() for ref, inst, pin in v if inst.startswith("clktree_")
                              and ref not in synth.TREE], b)
            # a buffer's loads are registers and gates, or buffers, not both
            for net, v in nets.items():
                kinds = {inst.startswith("clktree_") for ref, inst, pin in v}
                self.assertLessEqual(len(kinds), 1, (b, net))
            for g in placed[b]["path"]:
                self.assertLess(placed[b]["path"][g], placed[b]["period"][g], (b, g))
                self.assertGreaterEqual(placed[b]["hold"][g], 0.0, (b, g))
        # and they do what the blocks do
        defines = dict(ROWS=40, ERR=42950, **self.params)

        def lines(text):
            return [x for x in text.splitlines() if x.startswith("PGRIN")]
        written = lines(synth.run(self.ip, os.path.join(self.tmp, "rtl2"), defines))
        self.assertIn("PGRIN PASS", written)
        self.assertEqual(lines(synth.run(self.ip, os.path.join(self.tmp, "pl"), defines,
                                         {b: placed[b]["netlist"] for b in blocks})), written)


if __name__ == "__main__":
    unittest.main()
