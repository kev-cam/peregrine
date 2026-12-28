# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The timing generator's twin: a delay-locked loop of standard cells.

What the outputs are made of and the controller's logic need no tool, or
Icarus Verilog.  The run of the whole circuit on ngspice (PDK_ROOT, ngspice,
openvaf-r) takes a quarter of an hour.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peregrine import engine
from peregrine.emit.vams import emit_blocks
from peregrine.pdk import sg13g2
from peregrine.spec import LinkSpec
from peregrine import twin
from peregrine.twin import ngspice, stdcell_sg13g2, tgen_sg13g2 as tgen

HAVE_PDK = bool(os.environ.get("PDK_ROOT")) and os.path.isdir(
    os.path.join(os.environ.get("PDK_ROOT", ""), sg13g2.PDK, "libs.tech"))


def have_vvp():
    if not (shutil.which("iverilog") and shutil.which("vvp")):
        return False
    try:
        return subprocess.run(["vvp", "-V"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except OSError:
        return False


def inside(w, a, b):
    """Whether tick w is in the window from tick a to the tick before b."""
    return (w - a) % tgen.TICKS < (b - a) % tgen.TICKS


class TestWindows(unittest.TestCase):
    def test_they_are_the_block_s(self):
        # tick by tick, what the block's own counter makes high
        for kw in (dict(), dict(hold_ticks=4), dict(reset_ticks=3), dict(reset_ticks=1, hold_ticks=3)):
            s = LinkSpec(process="sg13g2", **kw).resolved()
            for w in range(s.ticks):
                want = {"ph_n%d" % (w // 2), "ph_e%d" % (((w + 1) % 16) // 2), "ph_l%d" % (((w + 16 - 1) % 16) // 2)}
                if w < s.reset_ticks:
                    want.add("rst")
                if s.reset_ticks <= w <= s.ticks - s.hold_ticks - 1:
                    want.add("en")
                if w == s.ticks - 1:
                    want.add("smp")
                self.assertEqual({n for n, a, b in tgen.windows(s) if inside(w, a, b)}, want, (kw, w))

    def test_the_block_counts_as_the_test_says(self):
        # the lines of the block that the test above stands on
        d = engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=200e6))
        text = emit_blocks(d)["tk_tgen.v"]
        for line in ("w = (t + 16 - coarse) % 16;", "rst_r = (w <= 1);", "en_r  = (w >= 2 && w <= 13);",
                     "smp_r = (w == 15);", "n_r   = 1 << (w / 2);", "e_r   = 1 << (((w + 1) % 16) / 2);",
                     "l_r   = 1 << (((w + 16 - 1) % 16) / 2);"):
            self.assertIn(line, text)

    def test_outputs_are_named_once_each(self):
        s = LinkSpec(process="sg13g2").resolved()
        self.assertEqual(sorted(tgen.outputs(s)), sorted(n for n, _, _ in tgen.windows(s)))
        self.assertEqual(len(tgen.outputs(s)), 27)

    def test_only_sixteen_ticks(self):
        s = LinkSpec(process="sg13g2", ticks=32).resolved()
        with self.assertRaises(ValueError):
            tgen.windows(s) and tgen.KIND.wanted(s)

    def test_only_ticks_its_stages_can_be(self):
        # a stage is 210 ps at its shortest at the slow corner and 412 ps at its longest at the
        # fast one, and the layout's wires add some 35 ps to the shortest: the twin is for links
        # of 156 to 250 Mb/s, and says so before it is run
        self.assertEqual(tgen.TICK, (250e-12, 400e-12))
        for rate in (160e6, 200e6, 250e6):
            tgen.KIND.wanted(LinkSpec(process="sg13g2", rate=rate).resolved())
        for rate in (100e6, 150e6, 260e6, 300e6, 4e9):
            with self.assertRaises(ValueError) as e:
                tgen.KIND.wanted(LinkSpec(process="sg13g2", rate=rate).resolved())
            self.assertIn("at every corner", str(e.exception))


class TestLine(unittest.TestCase):
    def test_every_stage_is_lengthened_once_a_round(self):
        self.assertEqual(sorted(tgen.FILL), list(range(1, tgen.STAGES + 1)))
        # ... and evenly: any eight in a row of the order are spread over both halves of the line
        for k in range(0, 16, 2):
            self.assertNotEqual(tgen.FILL[k] <= 8, tgen.FILL[k + 1] <= 8)

    def test_a_stage_s_paths_change_when_the_pulse_has_left_it(self):
        # on the falling edge of the stage's own output: the controller's clocks
        v = tgen.controller_verilog()
        self.assertIn("wire [%d:0] qn = ~q;" % (tgen.STAGES + tgen.EXTRA), v)
        for i in range(1, tgen.STAGES + tgen.EXTRA + 1):
            self.assertIn("sg13g2_lgcp_1 icg%d (.GCLK(gck%d), .CLK(qn[%d]), .GATE(upd));" % (i, i, i), v)
        self.assertIn("sg13g2_lgcp_1 icgf (.GCLK(gckf), .CLK(qn[%d]), .GATE(upd));" % tgen.STAGES, v)
        # a stage past the line's end is lengthened with the stage sixteen before it
        for i in range(tgen.STAGES + 1, tgen.STAGES + tgen.EXTRA + 1):
            want = re.search(r"wire \[1:0\] lv%d = (.*);" % (i - tgen.STAGES), v).group(1)
            self.assertEqual(re.search(r"wire \[1:0\] lv%d = (.*);" % i, v).group(1), want)

    def test_what_goes_down_the_line_outlasts_a_window(self):
        # a window is from one tap's rising edge to a later one's, and the first has to be high
        # still: the pulse is a stage longer than the longest, and what its flip-flop takes
        self.assertGreater(tgen.SHAPE, tgen.PIECE)
        # the taps past the line's end: as many as a window that begins on the last tick needs
        self.assertEqual(tgen.EXTRA, tgen.PIECE - 1)

    def test_the_stages_that_make_the_pulse_are_lengthened_last(self):
        # the pulse is as long as the line's first stages: with the line half lengthened at most
        # two of those five are, where the order from the line's input had four
        first = set(range(1, tgen.SHAPE + 1))
        self.assertEqual(tgen.FILL[0], tgen.STAGES)
        self.assertEqual(tgen.FILL[-1], 1)
        for n in range(1, 9):
            self.assertLessEqual(len(first & set(tgen.FILL[:n])), 2, n)
        self.assertEqual(sum(tgen.levels(9)[:tgen.SHAPE]), 2)

    def test_the_fine_stage_goes_back_to_its_middle(self):
        self.assertEqual(tgen.HIGH - tgen.JUMP, tgen.MID)
        self.assertEqual(tgen.LOW + tgen.JUMP, tgen.MID)
        self.assertTrue(0 < tgen.LOW < tgen.MID < tgen.HIGH < tgen.FINE - 1)


TB = r"""`timescale 1ps/1ps
// The controller on a line of ideal stages, every delay K times the typical corner's.
module tb;
  parameter real K = 1.0;
  parameter integer SHAPE = %d;
  parameter integer RESET = %d;           // stages for which the pulse's flip-flop is held reset
  parameter integer LAST = %d;            // the last tap: the line's sixteen and those past its end
  parameter integer SELD = 400;           // ps: from a stage's clock to its selects, at the typical corner
  parameter integer WIDER = 50;           // ps: what a stage takes longer for a falling edge
  parameter integer HIGH = 2500;
  parameter integer OVR = 0;              // the line held at a code, for test
  parameter integer OVC = 0;
  parameter integer OVF = 0;
  wire ovr = OVR;
  wire [5:0] ovc = OVC;
  wire [2:0] ovf = OVF;
  wire early;
  reg clk = 0, rstb = 1;
  wire [LAST:0] q;
  wire [4*LAST-1:0] cs;
  wire [7:0] fs;
  wire locked, pref, pfb;
  // what goes down the line: the clock's edge starts it and the line's fifth tap ends it, two
  // gates later.  Its flip-flop is held reset from that tap's rise to that of the tap two on,
  // and takes a 0 if the line is high from end to end.
  reg p = 0;
  wire held = q[SHAPE] & ~q[SHAPE + RESET];
  always @(posedge clk) if (!held) p <= #(K * 340) ~(q[0] & q[9] & q[18]);   // (a flip-flop, a gate and a tap)
  always @(posedge q[SHAPE]) p <= #(K * 140) 1'b0;
  assign q[0] = p;
  // the selects reach the stages a clock gate, a flip-flop and a gate after the tap that clocks them
  reg [4*LAST-1:0] csd = {LAST{4'b0001}};
  always @(cs) csd <= #(K * SELD) cs;
  reg armed = 0;                          // the checks begin when the reset is let go
  genvar i;
  generate
    for (i = 1; i <= LAST; i = i + 1) begin : st
      wire [3:0] s = csd[4*(i-1) +: 4];
      real d;
      always @* d = K * (s[0] ? 133 : s[1] ? 254 : s[2] ? 440 : s[3] ? 620 : 133);
      reg o = 0;
      // a falling edge is the slower one through a stage: the pulse is longer tap by tap
      always @(q[i-1]) o <= #(q[i-1] ? d : d + K * WIDER) q[i-1];
      assign q[i] = o;
      // a stage's paths may only change while its input is low
      always @(s) if (armed && q[i-1] !== 1'b0) begin $display("UNSAFE stage %%0d", i); end
    end
  endgenerate
  real df;
  integer k, sel;
  reg [7:0] fsd = 8'h10;
  always @(fs) fsd <= #(K * SELD) fs;
  always @* begin
    sel = 0;
    for (k = 0; k < 8; k = k + 1) if (fsd[k]) sel = k;
    df = K * (183 + 66 * sel);
  end
  always @(fsd) if (armed && q[16] !== 1'b0) $display("UNSAFE fine stage");
  reg oref = 0, ofb = 0;
  always @(q[0]) oref <= #(K * (183 + 66 * 4)) q[0];
  always @(q[16]) ofb <= #(df) q[16];
  assign pref = oref;
  assign pfb = ofb;
  pgrin_tgen_ctl u (.rstb(rstb), .q(q), .pref(pref), .pfb(pfb), .ovr(ovr), .ovc(ovc), .ovf(ovf),
                    .cs(cs), .fs(fs), .locked(locked), .early(early));
  always begin #(5000 - HIGH) clk = 1; #(HIGH) clk = 0; end
  real t0, tl, t16;
  integer n, fine = 0, coarse = 0, hot;
  always @(posedge q[0]) t0 = $realtime;
  always @(posedge q[16]) t16 = $realtime - t0;
  always @(fs) if (locked) fine = fine + 1;
  always @(cs) begin
    if (locked) coarse = coarse + 1;
    for (n = 0; n < LAST; n = n + 1) begin
      hot = cs[4*n] + cs[4*n+1] + cs[4*n+2] + cs[4*n+3];
      if (armed && hot > 1) $display("TWO PATHS stage %%0d", n + 1);
    end
  end
  always @(posedge q[0]) if (armed)
    for (n = 0; n < LAST; n = n + 1)
      if (csd[4*n] + csd[4*n+1] + csd[4*n+2] + csd[4*n+3] !== 1) $display("NOT ONE PATH stage %%0d", n + 1);
  always @(posedge locked) tl = $realtime;
  real tr [0:16];
  generate
    for (i = 1; i <= 15; i = i + 1) begin : m
      always @(posedge q[i]) tr[i] = $realtime - t0;
    end
  endgenerate
  real lo, hi;
  integer code;
//OUTPUTS
  initial begin
    #100 rstb = 0; #12000 rstb = 1; armed = 1;
    if (OVR) #100000; else #1500000;
    // every output has one pulse a symbol: counted over eight
    @(posedge clk); #97 counting = 1; #40000 counting = 0;
    for (n = 0; n < NOUT; n = n + 1)
      if (cnt[n] != 8) $display("PULSES output %%0d has %%0d in 8 symbols", n, cnt[n]);
    @(posedge q[15]); #1;
    code = 0;
    for (n = 0; n < 16; n = n + 1) code = code + cs[4*n+1] + 2 * cs[4*n+2] + 3 * cs[4*n+3];
    for (n = 16; n < LAST; n = n + 1)
      if (cs[4*n +: 4] !== cs[4*(n-16) +: 4]) $display("NOT A COPY stage %%0d", n + 1);
    lo = 1e9; hi = -1e9;
    for (n = 1; n <= 15; n = n + 1) begin
      if (tr[n] - 312.5 * n < lo) lo = tr[n] - 312.5 * n;
      if (tr[n] - 312.5 * n > hi) hi = tr[n] - 312.5 * n;
    end
    $display("RESULT locked=%%b at=%%0.0f fine=%%0d coarse=%%0d spread=%%0.0f end=%%0.0f code=%%0d f=%%0d early=%%b", locked, tl, fine, coarse, hi - lo, t16, code, sel, early);
    $finish;
  end
endmodule
""" % (tgen.SHAPE, tgen.RESET, tgen.STAGES + tgen.EXTRA)


def bench(coarse=10, **spec):
    """The bench with the outputs made of the taps as the netlist makes them
    (tgen.gates()), for a window `coarse` ticks after the clock's edge."""
    s = LinkSpec(process="sg13g2", **spec).resolved()
    lines = ["  // the outputs, of the taps as the netlist has them", "  localparam NOUT = %d;" % len(tgen.windows(s)),
             "  wire [NOUT-1:0] outs;", "  reg counting = 0;", "  integer cnt [0:NOUT-1];"]
    for k, (name, a, b) in enumerate(tgen.windows(s)):
        whole, ps = tgen.gates(a + coarse, b + coarse)
        terms = " | ".join("(q[%d] & ~q[%d])" % xy for xy in ps)
        lines.append("  assign outs[%d] = %s(%s);    // %s" % (k, "" if whole else "~", terms, name))
    lines += ["  generate", "    for (i = 0; i < NOUT; i = i + 1) begin : oc", "      initial cnt[i] = 0;",
              "      always @(posedge outs[i]) if (counting) cnt[i] = cnt[i] + 1;", "    end", "  endgenerate"]
    return TB.replace("//OUTPUTS", "\n".join(lines))

ICG = """module sg13g2_lgcp_1 (GCLK, CLK, GATE);
  output GCLK; input CLK, GATE;
  reg en;
  always @(CLK or GATE) if (!CLK) en = GATE;
  assign GCLK = CLK & en;
endmodule
"""


def run_controller(tmp, files, k, high=2500, held=None, seld=400, wider=50):
    """held: (coarse code, fine setting) to hold the line at, the loop put aside."""
    exe = os.path.join(tmp, "tb.vvp")
    par = ["-Ptb.K=%g" % k, "-Ptb.HIGH=%d" % high, "-Ptb.SELD=%d" % seld, "-Ptb.WIDER=%d" % wider]
    if held:
        par += ["-Ptb.OVR=1", "-Ptb.OVC=%d" % held[0], "-Ptb.OVF=%d" % held[1]]
    subprocess.run(["iverilog", "-g2005"] + par + ["-o", exe] + files, check=True,
                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    said = subprocess.run(["vvp", exe], stdout=subprocess.PIPE, universal_newlines=True, check=True).stdout
    m = re.search(r"RESULT locked=(\S) at=(\d+) fine=(\d+) coarse=(\d+) spread=(\d+) end=(-?\d+) code=(\d+) f=(\d+) "
                  r"early=(\S)", said)
    return said, m and dict(locked=m.group(1), at=int(m.group(2)), fine=int(m.group(3)), coarse=int(m.group(4)),
                            spread=int(m.group(5)), end=int(m.group(6)), code=int(m.group(7)), f=int(m.group(8)),
                            early=m.group(9))


STAGE = (133, 254, 440, 620)            # ps: a coarse stage's paths at the typical corner, as the bench has them


def ideal_short(k):
    """Whether the bench's line is shorter than its symbol at a code and a fine setting."""
    return lambda c, f: k * (sum(STAGE[x] for x in tgen.levels(c)) + 66 * (f - tgen.MID)) < 5000


@unittest.skipUnless(have_vvp(), "needs Icarus Verilog")
class TestController(unittest.TestCase):
    """The loop's logic on a line of ideal stages with the delays the cells
    were found to have."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-tgen-")
        for name, text in (("tb.v", bench()), ("ctl.v", tgen.controller_verilog()), ("icg.v", ICG)):
            with open(os.path.join(cls.tmp, name), "w") as f:
                f.write(text)
        cls.files = [os.path.join(cls.tmp, n) for n in ("tb.v", "ctl.v", "icg.v")]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def check(self, said, r, k):
        self.assertNotIn("UNSAFE", said)
        self.assertNotIn("TWO PATHS", said)
        self.assertNotIn("NOT A COPY", said)
        self.assertNotIn("NOT ONE PATH", said)
        self.assertNotIn("PULSES", said)                       # every output, one pulse a symbol
        self.assertIsNotNone(r, said[-300:])
        self.assertEqual(r["locked"], "1", k)
        self.assertLess(r["at"], 1000000, k)                   # in a microsecond
        self.assertEqual(r["coarse"], 0, k)                    # once locked, no tick moves
        self.assertGreater(r["fine"], 10, k)
        # the taps: within a coarse step of each other's errors; the line's end within what the
        # fine stage may be from its middle
        self.assertLess(r["spread"], 1.5 * 186 * k, k)
        self.assertLess(abs((r["end"] + 2500) % 5000 - 2500), (tgen.HIGH - tgen.MID + 1) * 66 * k, k)

    def test_it_locks_at_every_corner_and_beyond(self):
        for k in (1.0, 1.6, 0.66, 1.9, 0.55):
            said, r = run_controller(self.tmp, self.files, k)
            self.check(said, r, k)

    def test_it_rests_where_its_rule_says(self):
        # settle() is how the twin is measured: it has to end where the logic itself does
        for k in (1.0, 1.6, 0.66, 1.3, 0.8):
            _, r = run_controller(self.tmp, self.files, k)
            found = tgen.settle(ideal_short(k))
            self.assertTrue(found["locked"])
            # the same coarse code; the fine stage where the rule goes round, or a step past it
            # (the logic hears of its last step two cycles late)
            self.assertEqual({r["code"]}, {c for c, _ in found["ring"]}, k)
            fines = [f for _, f in found["ring"]]
            self.assertTrue(min(fines) - 1 <= r["f"] <= max(fines) + 1, (k, r["f"], fines))
            self.assertEqual(len({c for c, _ in found["ring"]}), 1)       # the fine stage alone moves
            self.assertTrue(ideal_short(k)(found["code"], found["fine"]))

    def test_the_line_held_for_test(self):
        for code, f in ((0, 0), (21, 4), (21, 5), (26, 7), (30, 6), (48, 2), (63, 5)):
            said, r = run_controller(self.tmp, self.files, 1.0, held=(code, f))
            self.assertNotIn("UNSAFE", said)
            self.assertNotIn("TWO PATHS", said)
            self.assertEqual((r["code"], r["f"]), (min(code, 48), f))     # past 48 every stage is on its last path
            if code <= 30:
                # (a line much longer than the symbol reads as short again: the detector only
                # knows where the line's end is among the clock's edges)
                self.assertEqual(r["early"], "1" if ideal_short(1.0)(code, f) else "0", (code, f))

    def test_whatever_the_clock_s_shape(self):
        for k in (1.6, 0.66):
            for high in (1000, 4000):
                said, r = run_controller(self.tmp, self.files, k, high)
                self.check(said, r, k)

    def test_wherever_the_window_is(self):
        # the outputs are cut from the taps differently for each place of the window in the symbol
        for coarse in (0, 3, 7, 12, 13, 14, 15):
            tb = os.path.join(self.tmp, "tb%d.v" % coarse)
            with open(tb, "w") as f:
                f.write(bench(coarse))
            for k in (1.0, 1.6, 0.66):
                said, r = run_controller(self.tmp, [tb] + self.files[1:], k)
                self.check(said, r, k)
        # and for other shapes of it
        for kw in (dict(hold_ticks=4), dict(reset_ticks=3), dict(reset_ticks=1, hold_ticks=3)):
            for coarse in (5, 14):
                tb = os.path.join(self.tmp, "tbs.v")
                with open(tb, "w") as f:
                    f.write(bench(coarse, **kw))
                said, r = run_controller(self.tmp, [tb] + self.files[1:], 1.6)
                self.check(said, r, 1.6)

    def test_the_selects_may_take_their_time(self):
        # a stage's paths change when the pulse has left it, and it is low until the next: the
        # selects may come at once or take twice as long, and a falling edge be slower by a third more
        for k in (1.0, 1.6, 0.66):
            for seld, wider in ((50, 50), (800, 50), (400, 65)):
                said, r = run_controller(self.tmp, self.files, k, seld=seld, wider=wider)
                self.check(said, r, k)


def gate_models(tmp):
    """The PDK's Verilog models of the cells as Icarus Verilog takes them (as
    test_twin.py has them)."""
    base = os.path.join(sg13g2.pdk_root(), sg13g2.PDK, "libs.ref", "sg13g2_stdcell", "verilog")
    with open(os.path.join(base, "sg13g2_stdcell.v")) as f:
        text = re.sub(r"\bspecify\b.*?\bendspecify\b", "", f.read(), flags=re.S)

    def joined(m):
        names = [x.strip() for x in m.group(1).split(",")]
        return m.group(0) + "\n" + "".join("\tassign %s = %s;\n" % (x, x[len("delayed_"):])
                                           for x in names if x.startswith("delayed_"))

    text = re.sub(r"wire\s+(delayed_[^;]*);", joined, text)
    text = re.sub(r"buf \((Q(?:_N)?), ", r"buf #0.01 (\1, ", text)
    path = os.path.join(tmp, "cells.v")
    with open(path, "w") as f:
        f.write(text)
    return [path, os.path.join(base, "sg13g2_udp.v")]


def controller_as_gates():
    """The synthesised controller as a Verilog module with the ports of the
    Verilog it was made from."""
    wires, lines = set(), []
    for name, cell, nets in tgen.controller_cells():
        wires.update(nets.values())
        lines.append("  %s %s (%s);" % (cell, name, ", ".join(".%s(%s)" % kv for kv in sorted(nets.items()))))
    ports = {"rstb", "pref", "pfb", "locked"}
    ports = ports | {"ovr", "early"}
    last = tgen.STAGES + tgen.EXTRA
    out = ["module pgrin_tgen_ctl (rstb, q, pref, pfb, ovr, ovc, ovf, cs, fs, locked, early);",
           "  input rstb, pref, pfb, ovr;", "  input [%d:0] q;" % last, "  input [5:0] ovc;", "  input [2:0] ovf;",
           "  output [%d:0] cs;" % (4 * last - 1), "  output [7:0] fs;", "  output locked, early;",
           "  wire %s;" % ", ".join(sorted(wires - ports))]
    out += ["  assign q%d = q[%d];" % (k, k) for k in range(last + 1) if "q%d" % k in wires]
    out += ["  assign ovc%d = ovc[%d];" % (k, k) for k in range(6)] + ["  assign ovf%d = ovf[%d];" % (k, k) for k in range(3)]
    out += ["  assign cs[%d] = cs%d;" % (k, k) for k in range(4 * last)] + ["  assign fs[%d] = fs%d;" % (k, k) for k in range(8)]
    return "\n".join(out + lines + ["endmodule", ""])


class TestSynthesisedController(unittest.TestCase):
    def test_it_is_of_the_verilog_this_pgrin_writes(self):
        cells = tgen.controller_cells()                        # raises if the two have parted
        self.assertGreater(len(cells), 200)
        kinds = {c for _, c, _ in cells}
        self.assertIn("sg13g2_dfrbpq_1", kinds)
        # a clock of its own for each stage, those past the line's end too, and for the fine stage
        self.assertEqual(sum(1 for _, c, _ in cells if c == "sg13g2_lgcp_1"), tgen.STAGES + tgen.EXTRA + 1)
        nets = {n for _, _, pins in cells for n in pins.values()}
        for port in (["rstb", "pref", "pfb", "locked", "early"] + tgen.TEST
                     + ["cs%d" % k for k in range(4 * (tgen.STAGES + tgen.EXTRA))]
                     + ["fs%d" % k for k in range(8)]):
            self.assertIn(port, nets)

    @unittest.skipUnless(HAVE_PDK and have_vvp(), "needs PDK_ROOT and Icarus Verilog")
    def test_as_gates_it_locks_as_its_verilog_does(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-tgen-")
        self.addCleanup(shutil.rmtree, tmp, True)
        with open(os.path.join(tmp, "tb.v"), "w") as f:
            f.write(bench())
        for name, text in (("gates.v", controller_as_gates()), ("ctl.v", tgen.controller_verilog())):
            with open(os.path.join(tmp, name), "w") as f:
                f.write(text)
        with open(os.path.join(tmp, "icg.v"), "w") as f:
            f.write(ICG)
        gates = [os.path.join(tmp, "tb.v"), os.path.join(tmp, "gates.v")] + gate_models(tmp)
        rtl = [os.path.join(tmp, "tb.v"), os.path.join(tmp, "ctl.v"), os.path.join(tmp, "icg.v")]
        for k in (1.0, 1.6, 0.66):
            said, g = run_controller(tmp, gates, k)
            _, r = run_controller(tmp, rtl, k)
            self.assertNotIn("UNSAFE", said)
            self.assertEqual(g["locked"], "1", k)
            self.assertEqual((g["coarse"], g["spread"], g["code"]), (r["coarse"], r["spread"], r["code"]), k)
            self.assertLess(abs(g["at"] - r["at"]), 20000, k)
        said, g = run_controller(tmp, gates, 1.0, held=(30, 6))
        self.assertNotIn("UNSAFE", said)
        self.assertEqual((g["code"], g["f"], g["early"]), (30, 6, "0"))


@unittest.skipUnless(HAVE_PDK, "PDK_ROOT does not point at the IHP SG13G2 PDK")
class TestTgenNetlist(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pins = stdcell_sg13g2.cell_pins()
        cls.s = LinkSpec(name="tk", process="sg13g2", rate=200e6).resolved()

    def gates(self, coarse, spec=None):
        """{piece of an output: (the tap its inverter is on, the tap its buffer is on)}, as the netlist has them."""
        text, count = tgen.netlist("tk_tgen_sg13g2", spec or self.s, self.pins, coarse)
        first = dict(re.findall(r"^xi(\d_\S+) i\1 q(\d+) vdd vss sg13g2_inv_1$", text, re.M))
        second = dict(re.findall(r"^xb(\d_\S+) b\1 q(\d+) vdd vss sg13g2_buf_1$", text, re.M))
        made = {}
        for piece in re.findall(r"^xw(\d_\S+) w\1 i\1 b\1 vdd vss sg13g2_nor2_1$", text, re.M):
            made[piece] = (int(first[piece]), int(second[piece]))
        self.assertEqual(sorted(made), sorted(first))
        self.assertEqual(sorted(made), sorted(second))
        return text, count, made

    def test_ports(self):
        text, count, _ = self.gates(0)
        ports = re.search(r"^\.subckt tk_tgen_sg13g2 (.*)$", text, re.M).group(1).split()
        self.assertEqual(ports, ["clk", "rstb"] + tgen.TEST + ["locked", "early"] + tgen.outputs(self.s) + ["vdd", "vss"])
        self.assertEqual(count["sg13g2_dlygate4sd3_1"], tgen.STAGES + tgen.EXTRA)
        self.assertEqual(count["sg13g2_lgcp_1"], tgen.STAGES + tgen.EXTRA + 1)

    def test_each_output_is_one_tap_and_not_a_later_one(self):
        for coarse in (0, 5, 10, 12, 15):
            _, _, g = self.gates(coarse)
            for name, a, b in tgen.windows(self.s):
                whole, ps = tgen.gates(a + coarse, b + coarse)
                self.assertEqual([g["%d_%s" % (k, name)] for k in range(len(ps))], ps, (coarse, name))
                for x, y in ps:
                    # the two taps are of one pulse: the first on the line, the second after it
                    self.assertTrue(0 <= x < tgen.TICKS and x < y <= x + tgen.PIECE, (coarse, name, ps))
                    self.assertLessEqual(y, tgen.STAGES + tgen.EXTRA)

    def test_an_output_s_two_edges_take_as_long(self):
        # The fault the link's run found: a gate with one input inverted inside it has its
        # rising edge an inverter later than its falling one, and a template phase then ends
        # 70 ps before the next begins.  Each piece has an inverter of its own on its first
        # tap and a buffer of its own on its second, into a NOR.  They are on the taps' buffers:
        # on the stages' own outputs they load the line unevenly.
        text, count, g = self.gates(10)
        self.assertEqual(len(g), len(tgen.outputs(self.s)))
        self.assertNotIn("sg13g2_nor2b_1 ", "".join(l for l in text.splitlines() if re.match(r"xw\d_", l)))
        for line in text.splitlines():
            if re.match(r"x[ibw]\d_", line):
                self.assertNotRegex(line, r" t\d+ ")               # not the stages' own outputs
        # every stage's output has what every other has on it: what drives it, the next stage's
        # four gates (or the four that stand for them after the last) and a tap
        on = {}
        for line in text.splitlines():
            if line.startswith("x"):
                for net in line.split()[1:-3]:
                    if re.fullmatch(r"t\d+", net):
                        on[net] = on.get(net, 0) + 1
        self.assertEqual(on, {"t%d" % i: 6 for i in range(tgen.STAGES + tgen.EXTRA + 1)})
        # the same cells and the same loads for every output but the one that is high outside its window
        for name in tgen.outputs(self.s):
            driver = "sg13g2_inv_2" if name == "en" else "sg13g2_buf_2"
            pin = "en w0_en" if name == "en" else "%s w0_%s" % (name, name)
            self.assertIn("xo_%s %s vdd vss %s" % (name, pin, driver), text)

    def test_no_window_is_cut_across_the_symbol_s_end(self):
        # the fault ngspice found: a tap near the line's end and an early tap of the next pulse.
        # By the end the pulse is so much longer that the late tap is still high when the early
        # one has fallen again, and the gate makes a second pulse.
        for coarse in range(16):
            _, _, g = self.gates(coarse)
            for x, y in g.values():
                self.assertGreater(y, x, coarse)

    def test_a_long_window_is_made_of_short_ones(self):
        for a, b in ((2, 10), (2, 8), (3, 10), (9, 17), (14, 2), (13, 20), (0, 2), (15, 16), (7, 12), (15, 19)):
            ps = tgen.pieces(a, b)
            ticks = set()
            for k, (x, y) in enumerate(ps):
                self.assertTrue(0 < y - x <= tgen.PIECE, (a, b, ps))
                self.assertTrue(0 <= x < 16)
                ticks.update((x + j) % 16 for j in range(y - x))
                if k:
                    # it begins while the one before is still high: a tick before that ends or
                    # two, and two where the two are of different pulses
                    px, py = ps[k - 1]
                    over = (py - x) % 16
                    self.assertIn(over, (1, 2) if x > px else (2,), (a, b, ps))
            self.assertEqual(ticks, {(a + j) % 16 for j in range((b - a) % 16)}, (a, b, ps))
        self.assertEqual(tgen.pieces(2, 10), [(2, 6), (5, 9), (8, 10)])
        self.assertEqual(tgen.pieces(13, 20), [(13, 17), (15, 19), (1, 4)])
        self.assertEqual(tgen.pieces(15, 17), [(15, 17)])

    def test_a_window_of_most_of_the_symbol_is_what_it_leaves(self):
        # the integration, twelve ticks: high except for the four from its end to its beginning
        self.assertEqual(tgen.gates(2, 14), (False, [(14, 18)]))
        self.assertEqual(tgen.gates(2, 10), (True, [(2, 6), (5, 9), (8, 10)]))
        self.assertEqual(tgen.gates(4, 14), (False, [(14, 18), (0, 4)]))
        text, _, g = self.gates(0)
        self.assertEqual(g["0_en"], (14, 18))
        self.assertIn("xo_en en w0_en vdd vss sg13g2_inv_2", text)          # high while its piece is not
        self.assertEqual(g["0_rst"], (0, 2))
        self.assertIn("xo_rst rst w0_rst vdd vss sg13g2_buf_2", text)
        # with a longer hold it leaves six ticks: two pieces, and it is high while neither is
        s = LinkSpec(name="tk", process="sg13g2", rate=200e6, hold_ticks=4).resolved()
        text, _, g = self.gates(0, s)
        self.assertEqual((g["0_en"], g["1_en"]), ((12, 16), (15, 18)))
        self.assertIn("xu_en u_en w0_en w1_en vdd vss sg13g2_nor2_1", text)
        self.assertIn("xo_en en u_en vdd vss sg13g2_buf_2", text)

    def test_the_line(self):
        text, _, _ = self.gates(0)
        # sixteen stages one after another and three more past the end, each with its own four selects
        for i in range(1, tgen.STAGES + tgen.EXTRA + 1):
            self.assertIn("xs%d_g0 s%d_p0 t%d cs%d vdd vss sg13g2_nand2_1" % (i, i, i - 1, 4 * (i - 1)), text)
            self.assertIn("xs%d_o t%d s%d_p0 s%d_y vdd vss sg13g2_nand2_1" % (i, i, i, i), text)
            self.assertIn("xtap%d q%d t%d vdd vss sg13g2_buf_1" % (i, i, i), text)
        self.assertNotIn("xs%d_g0" % (tgen.STAGES + tgen.EXTRA + 1), text)
        # what goes down it: set by the clock, ended by the line's fifth tap through a gate; the
        # flip-flop held reset from that tap's rise to the seventh's, and given a 0 where the line
        # is high from end to end
        self.assertEqual((tgen.SHAPE, tgen.RESET), (5, 2))
        self.assertIn("xshape in_rb q7 q5 vdd vss sg13g2_nand2b_1", text)
        self.assertIn("xfull in_d q0 q9 q18 vdd vss sg13g2_nand3_1", text)
        self.assertIn("xin in_q clk in_d in_rb vdd vss sg13g2_dfrbpq_1", text)
        self.assertIn("xin_g t0 in_q in_rb vdd vss sg13g2_and2_1", text)
        # the detector's stages: the line's end on the loop's selects, its input on the middle one
        self.assertIn("xff_g0 ff_p0 q16 fs0 vdd vss sg13g2_nand2_1", text)
        self.assertIn("xfr_g%d fr_p%d fr_c%d hi vdd vss sg13g2_nand2_1" % (tgen.MID, tgen.MID, tgen.MID), text)
        self.assertIn("xfr_g0 fr_p0 q0 lo vdd vss sg13g2_nand2_1", text)

    def test_it_is_one_of_the_standard_cell_twins(self):
        self.assertIn("tgen", twin.STANDARD_CELLS)
        self.assertIs(twin.generator("tgen", "sg13g2"), tgen)


class TestRule(unittest.TestCase):
    def test_a_step(self):
        top = 3 * tgen.STAGES
        self.assertEqual(tgen.step(20, 4, True), (20, 5))
        self.assertEqual(tgen.step(20, tgen.HIGH, True), (21, tgen.MID))
        self.assertEqual(tgen.step(20, 4, False), (20, 3))
        self.assertEqual(tgen.step(20, tgen.LOW, False), (19, tgen.MID))
        # at the ends of the coarse range the fine stage has the rest of its own
        self.assertEqual(tgen.step(top, tgen.HIGH, True), (top, tgen.HIGH + 1))
        self.assertEqual(tgen.step(top, 7, True), (top, 7))
        # a fine setting past the steps' ends (the loop was held there): back by a coarse step
        self.assertEqual(tgen.step(20, 7, True), (21, tgen.MID))
        self.assertEqual(tgen.step(20, 0, False), (19, tgen.MID))
        self.assertEqual(tgen.step(0, tgen.LOW, False), (0, tgen.LOW - 1))
        self.assertEqual(tgen.step(0, 0, False), (0, 0))

    def test_levels(self):
        self.assertEqual(tgen.levels(0), [0] * 16)
        self.assertEqual(tgen.levels(48), [3] * 16)
        self.assertEqual(sum(tgen.levels(21)), 21)
        self.assertEqual(set(tgen.levels(21)), {1, 2})
        for code in range(48):
            a, b = tgen.levels(code), tgen.levels(code + 1)
            self.assertEqual(sum(1 for x, y in zip(a, b) if x != y), 1)      # a step is one stage's

    def test_a_line_that_cannot_lock(self):
        self.assertIn("already longer", tgen.settle(lambda c, f: False)["why"])
        self.assertIn("still shorter", tgen.settle(lambda c, f: True)["why"])

    def test_a_line_far_too_long_reads_short_and_is_not_asked(self):
        # the detector's verdict on a line of 5000 to 7500 ps is "long", on a longer one "short"
        # again: only codes up to the first "long" are the loop's
        def read(c, f):
            total = sum(STAGE[x] for x in tgen.levels(c)) + 66 * (f - tgen.MID)
            return total < 5000 or total > 7500
        self.assertEqual(tgen.settle(read), tgen.settle(ideal_short(1.0)))

    def walked(self, read):
        """The rule followed with a run at every setting it comes to: no run spared."""
        top = 3 * tgen.STAGES
        hi = next((c for c in range(top + 1) if not read(c, tgen.MID)), None)
        if hi is None or hi == 0:
            return None
        c, f, path = min(top, hi + 2), tgen.MID, []
        while (c, f) not in path:
            path.append((c, f))
            c, f = tgen.step(c, f, read(c, f))
        ring = path[path.index((c, f)):]
        short = [x for x in ring if read(*x)]
        return (short[-1], [list(x) for x in ring]) if short and len(short) < len(ring) else None

    def test_the_runs_it_spares_change_nothing(self):
        # settle() does not make a run where others have said what it would, and may be told
        # where to look first: it ends where the rule does with a run at every step
        most = 0
        for k in [0.56 + 0.03 * i for i in range(45)]:
            for fine_step in (44, 66, 106):
                def read(c, f):
                    total = k * sum(STAGE[x] for x in tgen.levels(c)) + fine_step * (f - tgen.MID)
                    return total < 5000 or total > 6700        # short, or so long that it reads short again
                want = self.walked(read)
                self.assertIsNotNone(want, k)
                for several in (None, lambda points: [read(*x) for x in points]):
                    for near in (None, 0, -3, 2, 9, "far"):
                        seed = near if near is None else 45 if near == "far" else min(48, max(0, want[0][0] + near))
                        got = tgen.settle(read, several, seed)
                        self.assertTrue(got["locked"], (k, fine_step, near))
                        self.assertEqual(((got["code"], got["fine"]), got["ring"]), want, (k, fine_step, near))
                        if near in (None, 0):
                            most = max(most, got["runs"])
                        if near == 0:
                            self.assertLessEqual(got["runs"], 14)      # found where it was said to be
        self.assertLessEqual(most, 22)

    def test_runs_are_made_several_at_once_where_they_can_be(self):
        asked = []

        def several(points):
            asked.append(list(points))
            return [ideal_short(1.0)(*x) for x in points]
        r = tgen.settle(ideal_short(1.0), several)
        self.assertEqual(r, dict(tgen.settle(ideal_short(1.0)), runs=r["runs"]))
        self.assertEqual(asked[0], [(c, tgen.MID) for c in range(0, 49, 6)])
        self.assertEqual(len(asked[1]), 5)
        # then the settings about the symbol, those the fine stage is likely to rest among
        self.assertEqual(asked[2], [(22, tgen.MID - 1), (22, tgen.LOW), (21, tgen.MID + 1), (21, tgen.HIGH)])
        # told where it rested before, it looks there first
        asked.clear()
        self.assertEqual(tgen.settle(ideal_short(1.0), several, near=21)["code"], 21)
        self.assertEqual(asked[0], [(15, tgen.MID), (18, tgen.MID), (21, tgen.MID), (24, tgen.MID)])


class TestReadingTheOutputs(unittest.TestCase):
    """What a run's waveforms are read for, on waveforms made here."""

    def waves(self, s, coarse, late=0.0, moved=None, twice=None, symbols=10):
        import numpy as np
        ui, tick, t0 = 5e-9, 5e-9 / 16, 5e-9
        t = np.arange(0.0, t0 + symbols * ui, 5e-12)
        names = tgen.outputs(s)
        out = []
        for name in names:
            a, b = next((a, b) for n, a, b in tgen.windows(s) if n == name)
            w = np.zeros_like(t)
            for k in range(-1, symbols + 1):
                rise = t0 + k * ui + (a + coarse) * tick + late + ((moved or {}).get(name, 0.0))
                fall = rise + ((b - a) % 16) * tick
                # edges of 50 ps, half way at their time
                w = np.maximum(w, np.clip((t - rise) / 50e-12 + 0.5, 0, 1) * np.clip((fall - t) / 50e-12 + 0.5, 0, 1))
                if name == twice:
                    w = np.maximum(w, np.clip((t - fall - 300e-12) / 50e-12, 0, 1) * np.clip((fall + 500e-12 - t) / 50e-12, 0, 1))
            out.append(1.2 * np.minimum(w, 1.0))
        return t, out, names, tick, t0, ui

    def test_edges_where_they_belong(self):
        s = LinkSpec(process="sg13g2", rate=200e6).resolved()
        for coarse in (0, 10, 12):
            t, w, names, tick, t0, ui = self.waves(s, coarse, late=150e-12)
            e = tgen._edges(t, w, names, s, 1.2, tick, t0, ui, 4, 9)
            self.assertTrue(e["pulses"], coarse)                  # a rise and a fall of each in every symbol
            self.assertEqual(e["cycles"], 5)
            self.assertLess(e["worst"], 3e-12)                    # all late together: that is the offset
            self.assertLess(e["jitter"], 1e-12)
            self.assertEqual(sorted(e["edges"]), sorted(names))

    def test_an_edge_out_of_place_is_seen(self):
        s = LinkSpec(process="sg13g2", rate=200e6).resolved()
        t, w, names, tick, t0, ui = self.waves(s, 10, moved={"ph_n3": 200e-12})
        e = tgen._edges(t, w, names, s, 1.2, tick, t0, ui, 4, 9)
        self.assertTrue(e["pulses"])
        self.assertAlmostEqual(e["worst"], 200e-12, delta=5e-12)
        self.assertAlmostEqual(e["edges"]["ph_n3"][0], 200e-12 / tick, delta=0.02)

    def test_a_second_pulse_is_seen(self):
        # the fault of windows cut across the symbol's end: an output with two pulses a symbol
        s = LinkSpec(process="sg13g2", rate=200e6).resolved()
        t, w, names, tick, t0, ui = self.waves(s, 10, twice="ph_l2")
        e = tgen._edges(t, w, names, s, 1.2, tick, t0, ui, 4, 9)
        self.assertFalse(e["pulses"])
        self.assertNotIn("ph_l2", e["edges"])
        self.assertIn("ph_n2", e["edges"])


class TestMeasuring(unittest.TestCase):
    """How the runs of a measurement are spent, with the runs themselves made up."""

    def setUp(self):
        self.asked = []
        tgen._BASE.clear()
        tgen._RESTS.clear()
        self.addCleanup(tgen._BASE.clear)
        self.addCleanup(tgen._RESTS.clear)

        def held(sub, text, s, rate, twins_dir, pdk_root, corner, code, fine, high=0.5):
            self.asked.append((text, corner, high, code, fine))
            k = {"typical": 1.0, "slow": 1.6, "fast": 0.66}[corner] * (1.08 if text == "laid out" else 1.0)
            return dict(early=ideal_short(k)(code, fine), pulses=True, offset=1e-10, worst=1e-10, rms=5e-11, edges={},
                        jitter=0.0, cycles=5, power=1e-3)
        patch = mock.patch.object(tgen, "held", held)
        patch.start()
        self.addCleanup(patch.stop)
        self.s = LinkSpec(name="tk", process="sg13g2", rate=200e6).resolved()

    def run_(self, text="cells", corner="typical", high=0.5):
        with mock.patch.dict(os.environ, {"PGRIN_JOBS": "1"}):
            return tgen.simulate("x", text, self.s, 200e6, "/nowhere", None, corner, high=high)

    def test_a_run_is_ok_where_the_loop_rests_on_the_fine_stage(self):
        m = self.run_()
        self.assertTrue(m["ok"])
        self.assertEqual((m["code"], m["coarse_moves"], m["words"]), (21, False, 5))
        self.assertEqual({tuple(x)[0] for x in m["ring"]}, {21})
        # the outputs are read where it rests
        self.assertIn(("cells", "typical", 0.5, m["code"], m["fine"]), self.asked)

    def test_another_shape_of_the_clock_begins_where_the_even_one_rested(self):
        first = self.run_()
        n = len(self.asked)
        again = self.run_()                                     # the same run is not made twice
        self.assertEqual((again, len(self.asked)), (first, n))
        m = self.run_(high=0.3)
        self.assertTrue(m["ok"])
        self.assertEqual(m["high"], 0.3)
        mine = [x for x in self.asked[n:]]
        self.assertTrue(all(x[2] == 0.3 for x in mine))
        self.assertEqual([x[3] for x in mine[:4]], [15, 18, 21, 24])
        self.assertLess(len(mine), first["runs"])
        # asked for first, it has the even one made
        tgen._BASE.clear()
        tgen._RESTS.clear()
        del self.asked[:]
        m = self.run_(high=0.7)
        self.assertTrue(m["ok"])
        self.assertEqual({x[2] for x in self.asked}, {0.5, 0.7})

    def test_the_layout_begins_where_the_cells_rested(self):
        cells = self.run_(corner="slow")
        n = len(self.asked)
        laid = self.run_("laid out", corner="slow")             # wires: a line some 8% longer
        self.assertTrue(laid["ok"])
        self.assertLess(laid["code"], cells["code"])
        self.assertEqual([x[3] for x in self.asked[n:n + 4]], [max(0, cells["code"] + d) for d in (-6, -3, 0, 3)])
        self.assertLess(laid["runs"], cells["runs"])
        # another corner knows nothing of this one
        n = len(self.asked)
        self.run_("laid out", corner="fast")
        self.assertEqual([x[3] for x in self.asked[n:n + 3]], [0, 6, 12])


class TestTheBlockWithTheTwinsEdges(unittest.TestCase):
    """The link is not run with the twin, thousands of transistors, but with
    the block and its edges where a run of the twin had them."""

    @classmethod
    def setUpClass(cls):
        cls.d = engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=200e6))
        cls.s = cls.d.spec
        cls.text = emit_blocks(cls.d)["tk_tgen.v"]
        # every output's edges somewhere within four tenths of a tick of their places
        cls.edges = {n: (0.4 * ((7 * k) % 11 - 5) / 5.0, 0.4 * ((5 * k) % 13 - 6) / 6.0)
                     for k, n in enumerate(tgen.outputs(cls.s))}

    def test_each_edge_is_timed_from_its_own_symbol_s_clock(self):
        v = tgen.measured_block(self.text, "tk", self.s, self.edges, 10)
        tick, ui = 312500, 5000000
        self.assertEqual(v.count("\nmodule tk_tgen (clk_d, coarse, rst, en, smp, ph_e, ph_n, ph_l);"), 1)
        self.assertEqual(v.count("endmodule"), 1)
        self.assertIn("// tk_tgen -- timing generator", v)          # the block's own heading
        # (busy for half a symbol after an edge of the clock: a second crossing is not a second symbol)
        self.assertIn("  always @(posedge clk_d) begin par = ~par; go = 1'b1; #(2500000) ; end", v)
        for n, a, b in tgen.windows(self.s):
            rise = round(((a + 10) % 16 + self.edges[n][0]) * tick) % ui
            fall = round(((b + 10) % 16 + self.edges[n][1]) * tick) % ui
            t1, t2 = sorted((rise, fall))
            # one process for every other symbol, each turning its bit over at the symbol's two edges
            for which, event in (("a", "posedge par"), ("b", "negedge par")):
                self.assertIn("  always @(%s) begin #(%d) %s_%s = ~%s_%s; #(%d) %s_%s = ~%s_%s; end"
                              % (event, t1, n, which, n, which, t2 - t1, n, which, n, which), v)
            # ... and, until the clock's first edge, what the block's own output is
            start = 1 if n == "rst" or n in ("ph_e0", "ph_n0", "ph_l0") else 0
            self.assertIn("  wire %s_w = go ? (%s_a ^ %s_b%s) : 1'b%d;" % (n, n, n, " ^ 1'b1" if fall < rise else "", start), v)
        # nothing in it that the link's simulator does not take: no delayed assignment, no edge of a bit
        self.assertNotIn("<=", v)
        self.assertNotRegex(v, r"edge \w+\[")

    def test_it_wants_every_output_and_the_block_as_pgrin_wrote_it(self):
        some = dict(self.edges)
        del some["ph_l3"]
        with self.assertRaises(ValueError) as e:
            tgen.measured_block(self.text, "tk", self.s, some, 10)
        self.assertIn("ph_l3", str(e.exception))
        with self.assertRaises(ValueError):
            tgen.measured_block(self.text.replace("ph_e, ph_n", "ph_n, ph_e"), "tk", self.s, self.edges, 10)
        with self.assertRaises(ValueError):
            tgen.measured_block(self.text, "other", self.s, self.edges, 10)

    def test_a_generator_that_gives_the_mean_of_its_levels(self):
        # Where two phases are high at once (the line's end and the next pulse's beginning), the
        # block that makes an expected waveform gives the sum of two levels.  A string of
        # resistors with a switch a phase gives their mean: the check can have the blocks so.
        from peregrine.check import mean_levels
        from peregrine.emit.vams import emit_blocks as blocks
        text = blocks(self.d)["tk_pred01.vams"]
        got = mean_levels(text)
        self.assertIn("                 + l7 * `PGRIN_S(ph7))\n              / max(0.5, `PGRIN_S(ph0) + `PGRIN_S(ph1) + "
                      "`PGRIN_S(ph2) + `PGRIN_S(ph3) + `PGRIN_S(ph4) + `PGRIN_S(ph5) + `PGRIN_S(ph6) + `PGRIN_S(ph7));\n"
                      "  end\nendmodule", got)
        # nothing else of the block is touched, and it is done once
        self.assertEqual(got.replace("\n              / max(0.5, " + " + ".join("`PGRIN_S(ph%d)" % k for k in range(8)) + ")", ""), text)
        with self.assertRaises(ValueError):
            mean_levels(got)
        with self.assertRaises(ValueError):
            mean_levels(blocks(self.d)["tk_tgen.v"])
        with self.assertRaises(ValueError):
            mean_levels("module x; endmodule")

    def test_the_edges_are_the_layouts_if_that_was_run(self):
        run = lambda ok, e: dict(at_rate=dict(ok=ok, edges=e))
        cells, laid = {"rst": [0.1, 0.2]}, {"rst": [0.3, -0.1]}
        self.assertEqual(tgen.record_edges(dict(measured=run(True, cells), layout=dict(measured=run(True, laid)))),
                         ({"rst": (0.3, -0.1)}, "layout"))
        self.assertEqual(tgen.record_edges(dict(measured=run(True, cells), layout=dict(measured=None))),
                         ({"rst": (0.1, 0.2)}, "cells"))
        self.assertEqual(tgen.record_edges(dict(measured=run(True, cells), layout=None))[1], "cells")
        # a twin that does not make the ticks has none to give
        self.assertIsNone(tgen.record_edges(dict(measured=run(False, {}), layout=None))[0])
        self.assertIsNone(tgen.record_edges(dict(measured=None, layout=None))[0])

    @unittest.skipUnless(have_vvp(), "needs Icarus Verilog")
    def test_as_verilog_the_edges_are_where_they_were_put(self):
        # ... after the clock's edge of their own symbol, on a clock whose period moves by tens
        # of picoseconds from one symbol to the next, as the receiver's delayed clock does: the
        # block as pgrin writes it, beside, has its edges so long after the same clock's edge.
        tmp = tempfile.mkdtemp(prefix="pgrin-tgen-")
        self.addCleanup(shutil.rmtree, tmp, True)
        for coarse in (10, 0, 15):
            v = tgen.measured_block(self.text, "tk", self.s, self.edges, coarse)
            ideal = self.text.replace("module tk_tgen (", "module tk_ideal (")
            probes = []
            for n in tgen.outputs(self.s):
                bit = ("ph_%s[%s]" % (n[3], n[4:])) if n.startswith("ph_") else n
                for which, sig in (("E", bit), ("I", "i_" + bit)):
                    for edge, word in (("r", "posedge"), ("f", "negedge")):
                        probes.append("  always @(%s %s) if ($time > 60000000) $display(\"%s %s %s %%0d\", "
                                      "$time - tck);" % (word, sig, which, n, edge))
            tb = "\n".join(["`timescale 1fs/1fs", "module tb;", "  reg clk = 0;", "  wire rst, en, smp, i_rst, i_en, i_smp;",
                            "  wire [7:0] ph_e, ph_n, ph_l, i_ph_e, i_ph_n, i_ph_l;", "  integer tck = 0, k = 0;",
                            "  tk_tgen u (.clk_d(clk), .coarse(8'd%d), .rst(rst), .en(en), .smp(smp), .ph_e(ph_e), "
                            ".ph_n(ph_n), .ph_l(ph_l));" % coarse,
                            "  tk_ideal i (.clk_d(clk), .coarse(8'd%d), .rst(i_rst), .en(i_en), .smp(i_smp), "
                            ".ph_e(i_ph_e), .ph_n(i_ph_n), .ph_l(i_ph_l));" % coarse,
                            # a symbol 25 ps short, one 15 ps long, one 40 ps long, one 30 ps short, in turn
                            "  always begin #2500000 clk = 1; tck = $time; #2475000 clk = 0; #2500000 clk = 1; tck = $time;",
                            "    #2515000 clk = 0; #2500000 clk = 1; tck = $time; #2540000 clk = 0; #2500000 clk = 1;",
                            "    tck = $time; #2470000 clk = 0; end"]
                           + probes + ["  initial #140000000 $finish;", "endmodule", ""])
            for name, text in (("tb.v", tb), ("blk.v", v), ("ideal.v", ideal)):
                with open(os.path.join(tmp, name), "w") as f:
                    f.write(text)
            exe = os.path.join(tmp, "tb.vvp")
            subprocess.run(["iverilog", "-g2005", "-o", exe] + [os.path.join(tmp, x) for x in ("tb.v", "blk.v", "ideal.v")],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            said = subprocess.run(["vvp", exe], stdout=subprocess.PIPE, universal_newlines=True, check=True).stdout
            at = {}
            for which, n, edge, t in re.findall(r"^([EI]) (\S+) ([rf]) (\d+)$", said, re.M):
                at.setdefault((which, n, edge), []).append(int(t))
            tick, ui = self.d.tick, 5000000
            for n, (rise, fall) in self.edges.items():
                for edge, err in (("r", rise), ("f", fall)):
                    ideal_at, got = at[("I", n, edge)], at[("E", n, edge)]
                    self.assertGreater(len(got), 10)
                    self.assertEqual(len(ideal_at), len(got), (coarse, n))             # one a symbol, as the block's
                    # the block's own are so long after the clock's edge before them, in every symbol
                    self.assertEqual(len(set(ideal_at)), 1, (coarse, n))
                    want = (ideal_at[0] + 1e15 * err * tick) % ui
                    for x in got:
                        # an edge put before its clock's comes after the next one, or after its own
                        # a symbol later: so long after one of the clock's two last edges
                        late = min(abs(x - want), abs(x - want - 5000000), abs(x - want + 5000000),
                                   *[abs(x - want - p) for p in (4975000, 5015000, 5040000, 4970000)])
                        self.assertLess(late, 2.0, (coarse, n, edge, x, want))


@unittest.skipUnless(HAVE_PDK and ngspice.available(), "needs PDK_ROOT, ngspice and openvaf-r")
class TestTgenOnNgspice(unittest.TestCase):
    """A dozen and a half runs of ngspice, a dozen symbols each, of 5700
    transistors: a machine with cores to spare and half an hour."""

    def test_it_makes_the_ticks(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-tgen-")
        self.addCleanup(shutil.rmtree, tmp, True)
        d = engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=200e6))
        s = d.spec
        sub = "tk_tgen_sg13g2"
        text, _ = tgen.netlist(sub, s, stdcell_sg13g2.cell_pins(), int(d.blocks["tgen"]["coarse"]))
        m = tgen.simulate(sub, text, s, s.rate, tmp)
        self.assertTrue(m["locked"], m)
        self.assertTrue(m["pulses"])
        self.assertFalse(m["coarse_moves"])
        self.assertTrue(m["ok"], m)
        self.assertTrue(12 <= m["code"] <= 30, m["code"])        # the typical corner: the middle of the range
        self.assertLess(m["worst"], 0.75 * d.tick)
        self.assertLess(m["jitter"], 5e-12)                      # held, no tick moves
        self.assertLess(m["power"], 1.5e-3)


if __name__ == "__main__":
    unittest.main()
