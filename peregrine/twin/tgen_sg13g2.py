# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The timing generator as SG13G2 standard cells: a delay-locked loop.

The block counts sixteen ticks from each edge of the (delayed) symbol clock.
At a rate whose tick is a few gate delays there is no clock to count: the
ticks are the taps of a delay line as long as the symbol.

The line.  Sixteen stages, a tick each.  A stage has four paths of
different lengths from its input to its output, each behind a gate, and one
is open: the stage is 130 to 620 ps long at the typical corner, which holds
a tick of 312 ps at every corner.  The gates are on the stage's input, so
that only the open path moves, and a stage's paths are changed while its
input is low, when no gate passes anything: on the falling edge of the
stage's own output, when what goes down the line has left it.  A change
never makes an edge.

The loop.  The end of the line is compared with the line's input one symbol
later, each through one more stage, a fine one of eight paths 70 ps apart.
The input's is left at its middle; the loop works the line's, and that is
all it works once it has locked: the fine stage moves by a step every few
symbols, as a loop that only knows early from late must, and no tick moves
with it.  When it comes to the end of its range, one coarse stage is made a
step longer or shorter and the fine one goes back to its middle.  The coarse
steps are spread along the line: every stage is on one of two neighbouring
paths, in an order that keeps any run of stages near its share.

So the ticks are not a sixteenth of the symbol each.  A stage is one of two
lengths a step apart, and the line as a whole is off by what the fine stage
is from its middle: the summary says how far each edge of each output is
from where the block has it.

The controller is logic: written as Verilog (controller_verilog()),
synthesised once onto the library and kept with this file
(tgen_ctl_sg13g2.json; `python3 -m peregrine.twin.tgen_sg13g2 --synthesize`
makes it again, with yosys).  It starts with the line at its shortest and
lengthens it a coarse step every other symbol until the detector has said
"short" and then "long" (from the reset it reads as "long" until its first
samples have come through): the line is then past the symbol by the two or
three steps that were on their way, and the fine stage takes over.  It only
ever comes to the symbol from below.  The detector knows where the line's
end is among the pulses at its input and no more: a line a symbol and a
third long reads as short again.

What goes down the line is not the clock itself but a pulse the clock's
rising edge starts and the line's fifth tap ends: five stages and two gates
long, whatever the clock's shape, and whatever the line's length while the
loop is still finding it.  It gets longer on its way: a stage is slower for
a falling edge than for a rising one.  The flip-flop that starts it is held
reset from the fifth tap's rise to the ninth's, so the next clock's edge
finds it free until the line is a symbol and two thirds long.

For test the loop can be put aside (ovr) and the line held at a code given
on pins (ovc, ovf); `early` is then the detector's verdict on it.  That is
how the twin is measured: a run from reset until the loop has locked is
hours of ngspice, a run of a dozen symbols at a held code is minutes, and
the code the loop would settle on is found by its own rule, a run a step.

The outputs (rst, en, smp and the three sets of template phases) are each
one tap's rising edge to a later one's of the same pulse: an AND of a tap
and the inverse of the later one, made so that its two edges take as long
from their taps (a phase has to end as the next begins).  The two edges have to be of one pulse:
by the line's end a pulse is so much longer than at its input that a tap
there is still high when an early tap's next pulse has gone, and a gate of
those two makes a second pulse of its own.  So a window that runs past the
symbol's end ends on a tap past the line's end: three more stages, copies
of the line's first three, that nothing but the outputs takes.  The first
tap has to be high still when the second rises, so a window is four ticks
at most; a longer one is an OR of several, each begun before the last
ends, and one of more than half the symbol (the integration) is made as
what it leaves: high except from its end to its beginning.  The window's
place in the symbol, `coarse`, is the generator's: it says which tap is
tick 0, and is wiring.  A receiver that has to find its window needs that
to move (not done: see the README).

Run on a bench of its own (stdcell_sg13g2.py): a clock, a reset, and loads
on the outputs.
"""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
import os
import re
import shutil
import subprocess
import tempfile
import threading

import numpy as np

from ..pdk import sg13g2
from ..spec import eng
from . import ngspice
from . import stdcell_sg13g2 as std
from .stdcell_sg13g2 import CORNERS, Cells, library_files

BLOCK = "tgen"
TITLE = "The timing generator's delay-locked loop"
TICKS = 16                    # the only number of ticks a symbol it is made for
STAGES = TICKS                # coarse stages: a tick each
# The coarse stages in the order they are lengthened: spread evenly along the line, and from
# its end, so that the first stages, whose length is the pulse's (SHAPE), are the last to be
# made longer: on ngspice at the slow corner a pulse of five long stages is so long by the
# line's end that little of the symbol is left for a stage to change its path in.
FILL = tuple(STAGES - int(format(k, "04b")[::-1], 2) for k in range(STAGES))
# A coarse stage's paths 1 to 3, after their gates: the cells each goes through.  Path 0 is
# its gate alone.
PATHS = (("sg13g2_buf_1",), ("sg13g2_dlygate4sd2_1", "sg13g2_buf_1"), ("sg13g2_dlygate4sd3_1", "sg13g2_buf_1"))
FINE = 8                      # paths of a fine stage: taps of a chain of FINE_UNIT
FINE_UNIT = "sg13g2_buf_1"
MID = 4                       # the fine setting of the reference's stage, and where the line's starts
LOW, HIGH = 2, 6              # the fine settings past which a coarse stage steps
JUMP = 2                      # fine steps a coarse step is worth, about
SHAPE = 5                     # the tap that ends the pulse sent down the line: it is so many stages long
PIECE = SHAPE - 1             # ticks: the longest window made of one tap's rising edge and a later one's
EXTRA = PIECE - 1             # stages past the line's end, copies of its first: taps for windows that run past it
RESET = 2                     # stages for which the pulse's flip-flop is held reset once the pulse has been ended
FULL = (9, 18)                # taps that are high with the line's input only if the line is high from end to end
LONG = TICKS // 2             # ticks: a window longer than this is made as what it leaves of the symbol
# s: the ticks a stage can be made at every corner.  On ngspice its shortest path is 210 ps at
# the slow corner and its longest 412 ps at the fast one, as cells; with the layout's wires the
# line held at its shortest at the slow corner, the fine stage at its middle, is still shorter
# than a symbol of 250 Mb/s and no longer than one of 260 Mb/s (with the fine stage at its end
# it is shorter than one of 284 Mb/s, which leaves the loop nothing to work with).  At its
# longest at the fast corner the layout's line is longer than a symbol of 156 Mb/s.
TICK = (250e-12, 400e-12)
TAP = "sg13g2_buf_1"          # what takes a tap off the line
OUT = "sg13g2_buf_2"          # what drives an output
OUT_INV = "sg13g2_inv_2"      # and one that is high except in its window
OUT_NOT = "sg13g2_inv_1"      # on the first tap of an output's window
OUT_BUF = "sg13g2_buf_1"      # on its second
OUT_LOAD = 10e-15             # F on each output in the bench
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tgen_ctl_sg13g2.json")
CTL = "pgrin_tgen_ctl"


def pieces(a, b):
    """A window from tick a to the tick before b as the windows it is made
    of: [(x, y)], each from tap x's rising edge to tap y's of the same pulse.
    x is one of the line's sixteen taps and y a later one, PIECE ticks after
    it at most, so EXTRA taps past the line's end at most.  The next begins a
    tick before the one before it ends, and two ticks where it is of the
    next symbol's pulse: the line's end is not exactly a symbol after its
    input (the fine stage is not at its middle)."""
    n = (b - a) % TICKS
    x = a % TICKS
    end = x + n
    out = []
    while True:
        y = min(x + PIECE, end)
        out.append((x % TICKS, x % TICKS + y - x))
        if y == end:
            return out
        nxt = y - 1
        if nxt // TICKS != x // TICKS:
            nxt = y - 2
        x = nxt


def gates(a, b):
    """How the window from tick a to the tick before b is made: (whole, its
    pieces).  whole: the window is its pieces, any of them high; if not, the
    pieces are what the window leaves of the symbol (it is more than half of
    it), and the window is high while none of them is."""
    if (b - a) % TICKS <= LONG:
        return True, pieces(a, b)
    return False, pieces(b, a)


def controller_verilog(name=CTL):
    """The loop's controller as Verilog.  Its ports: rstb, q (the taps: the
    line's input, its sixteen, and those of the stages past its end), pref
    and pfb (the detector's two inputs), ovr, ovc[5:0] and ovf[2:0] (for
    test: the line held at a code), cs (stage i's path k is cs[4*(i-1)+k];
    a stage past the line's end has the path of the stage sixteen before
    it), fs[7:0] (the fine stage's path), locked, early (the detector's
    verdict).

    A stage's paths change on the falling edge of its own output: the pulse
    has left it, its input fell a stage earlier and stays low until the next
    symbol's, whatever the line's length is at the time.  A stage past the
    line's end keeps its own copy of the path for that reason: its input is
    low at another time than that of the stage it copies."""
    order = {st: k for k, st in enumerate(FILL)}
    last = STAGES + EXTRA
    v = ["""// %(name)s -- the digital side of the tick generator's delay-locked loop.
// Written by pgrin.  q[0] is the line's input, q[1]..q[16] the ticks after it and the rest those
// of the stages past the line's end.  pfb is the end of the line through the fine stage, pref
// the line's input through a fine stage like it that is left at its middle: the loop holds
// pfb's rising edge on pref's next one.
// For test: with ovr high the loop is off and the line is held at the coarse code ovc (0 to 48)
// and the fine setting ovf; early is what the detector then says, high for a line that is short.
module %(name)s (rstb, q, pref, pfb, ovr, ovc, ovf, cs, fs, locked, early);
  input rstb, pref, pfb, ovr;
  input [%(last)d:0] q;
  input [5:0] ovc;
  input [2:0] ovf;
  output early;
  output [%(csw)d:0] cs;           // coarse stage i (1 to %(last)d): cs[4*(i-1)+k] opens its path k
  output [7:0] fs;            // the fine stage's path
  output locked;

  // Phase detector: the end of the line samples the line's input.  It is kept inverted, so
  // that a reset reads as "long" until a sample says otherwise.
  reg n0;
  always @(posedge pfb or negedge rstb) if (!rstb) n0 <= 1'b0; else n0 <= ~pref;
  // The controller's clock: half the symbol clock.
  reg sclk;
  always @(posedge q[0] or negedge rstb) if (!rstb) sclk <= 1'b0; else sclk <= ~sclk;

  reg n1, n2, acq, fast, upd, seen0, seen1;
  reg [1:0] ph, base;
  reg [3:0] extra;
  reg [2:0] f;
  wire up = n2;                               // the line is short
  assign early = n2;
  wire cmax = (base == 2'd3);
  wire cmin = (base == 2'd0) && (extra == 4'd0);
  wire [3:0] e_up = extra + 4'd1;
  wire [1:0] b_up = (extra == 4'd15) ? base + 2'd1 : base;
  wire [3:0] e_dn = extra - 4'd1;
  wire [1:0] b_dn = (extra == 4'd0) ? base - 2'd1 : base;
  assign locked = seen0 & seen1;
  always @(posedge sclk or negedge rstb)
    if (!rstb) begin
      n1 <= 1'b0; n2 <= 1'b0; acq <= 1'b1; fast <= 1'b1; upd <= 1'b0; seen0 <= 1'b0; seen1 <= 1'b0;
      ph <= 2'd0; base <= 2'd0; extra <= 4'd0; f <= 3'd%(mid)d;
    end else begin
      n1 <= n0; n2 <= n1; upd <= 1'b0;
      if (ovr) begin
        base <= ovc[5:4]; extra <= (ovc[5:4] == 2'd3) ? 4'd0 : ovc[3:0]; f <= ovf; upd <= 1'b1;
        acq <= 1'b0; fast <= 1'b0;
      end else if (acq) begin
        // From the reset the detector reads "long" until its first samples have come through.
        // The line, at its shortest, is lengthened a coarse step a cycle until it says "short" ...
        if (up || cmax) acq <= 1'b0;
        else begin extra <= e_up; base <= b_up; upd <= 1'b1; end
      end else if (fast) begin
        // ... and then, still a coarse step each cycle, until it says "long" again: the line
        // has passed the symbol by the two or three steps that were on their way.
        if (!up || cmax) fast <= 1'b0;
        else begin extra <= e_up; base <= b_up; upd <= 1'b1; end
      end else begin
        ph <= (ph == 2'd2) ? 2'd0 : ph + 2'd1;
        if (ph == 2'd2) begin                 // a step, then two cycles for the detector to see it
          seen0 <= seen0 | ~up; seen1 <= seen1 | up;
          if (up) begin
            if (f < 3'd%(high)d) begin f <= f + 3'd1; upd <= 1'b1; end
            else if (!cmax) begin extra <= e_up; base <= b_up; f <= 3'd%(up_to)d; upd <= 1'b1; end
            else if (f != 3'd7) begin f <= f + 3'd1; upd <= 1'b1; end
          end else begin
            if (f > 3'd%(low)d) begin f <= f - 3'd1; upd <= 1'b1; end
            else if (!cmin) begin extra <= e_dn; base <= b_dn; f <= 3'd%(dn_to)d; upd <= 1'b1; end
            else if (f != 3'd0) begin f <= f - 3'd1; upd <= 1'b1; end
          end
        end
      end
    end
  // A stage's paths change when the pulse has left it: on the falling edge of its own output.
  // (The gate of each stage's clock is open while that output is high, and upd, which changes
  // a flip-flop or two after the line's input rises, is in well before it falls.)
  wire [%(last)d:0] qn = ~q;
""" % dict(name=name, mid=MID, high=HIGH, low=LOW, up_to=HIGH - JUMP, dn_to=LOW + JUMP, last=last, csw=4 * last - 1)]
    for i in range(1, last + 1):
        j = (i - 1) % STAGES + 1
        v.append("""
  // coarse stage %(i)d%(copy)s
  wire gck%(i)d;
  sg13g2_lgcp_1 icg%(i)d (.GCLK(gck%(i)d), .CLK(qn[%(i)d]), .GATE(upd));
  wire [1:0] lv%(i)d = base + ((4'd%(o)d < extra) ? 2'd1 : 2'd0);
  reg [1:0] g%(i)d;
  always @(posedge gck%(i)d or negedge rstb) if (!rstb) g%(i)d <= 2'b00; else g%(i)d <= lv%(i)d ^ (lv%(i)d >> 1);
  assign cs[%(b)d] = (g%(i)d == 2'b00);
  assign cs[%(b)d + 1] = (g%(i)d == 2'b01);
  assign cs[%(b)d + 2] = (g%(i)d == 2'b11);
  assign cs[%(b)d + 3] = (g%(i)d == 2'b10);
""" % dict(i=i, o=order[j], b=4 * (i - 1), copy="" if i == j else ": past the line's end, on the path of stage %d" % j))
    v.append("""
  // the fine stage, after the line's end: on that tap's falling edge
  wire gckf;
  sg13g2_lgcp_1 icgf (.GCLK(gckf), .CLK(qn[%(tap)d]), .GATE(upd));
  reg [2:0] gf;
  always @(posedge gckf or negedge rstb) if (!rstb) gf <= 3'b000; else gf <= (f ^ (f >> 1)) ^ 3'b%(gmid)s;
""" % dict(tap=STAGES, gmid=format(MID ^ (MID >> 1), "03b")))
    # gf is kept as the difference from the middle's code, so that a reset (all zero) is the middle
    for k in range(FINE):
        v.append("  assign fs[%d] = (gf == 3'b%s);" % (k, format((k ^ (k >> 1)) ^ (MID ^ (MID >> 1)), "03b")))
    v.append("endmodule\n")
    return "\n".join(v)


def _rtl_hash():
    return hashlib.sha256(controller_verilog().encode()).hexdigest()


def synthesize(yosys=None, pdk_root=None, path=DATA):
    """Synthesise the controller onto the library with yosys and keep the
    result (tgen_ctl_sg13g2.json): its cells, each (name, cell, {pin: net}),
    with the hash of the Verilog they were made from."""
    yosys = yosys or shutil.which("yosys")
    if not yosys:
        raise ValueError("yosys is needed to synthesise the tick generator's controller")
    lib = library_files(pdk_root)[1]
    work = tempfile.mkdtemp(prefix="pgrin-tgen-")
    try:
        with open(os.path.join(work, "ctl.v"), "w") as f:
            f.write(controller_verilog())
        with open(os.path.join(work, "bb.v"), "w") as f:
            f.write("(* blackbox *) module sg13g2_lgcp_1 (output GCLK, input CLK, input GATE); endmodule\n")
        script = "\n".join([
            "read_verilog -lib bb.v", "read_verilog ctl.v", "hierarchy -top %s" % CTL,
            "synth -top %s -flatten" % CTL, "dfflibmap -liberty %s" % lib, "abc -liberty %s" % lib, "opt_clean",
            "hilomap -singleton -hicell sg13g2_tiehi L_HI -locell sg13g2_tielo L_LO", "opt_clean",
            "write_json ctl.json", ""])
        with open(os.path.join(work, "synth.ys"), "w") as f:
            f.write(script)
        run = subprocess.run([yosys, "-q", "synth.ys"], cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             universal_newlines=True)
        if run.returncode != 0:
            raise ValueError("yosys failed:\n%s" % run.stdout[-800:])
        with open(os.path.join(work, "ctl.json")) as f:
            mod = json.load(f)["modules"][CTL]
        said = subprocess.run([yosys, "-V"], stdout=subprocess.PIPE, universal_newlines=True).stdout.strip()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    # yosys numbers a net's bits; a port's bits are named after it
    names = {}
    for port, p in mod["ports"].items():
        for k, bit in enumerate(p["bits"]):
            names[bit] = port if len(p["bits"]) == 1 else "%s%d" % (port, k)
    cells = []
    for n, (cname, c) in enumerate(sorted(mod["cells"].items())):
        nets = {}
        for pin, bits in c["connections"].items():
            bit = bits[0]
            nets[pin] = names.get(bit) or ("n%d" % bit if isinstance(bit, int) else {"0": "vss", "1": "vdd"}[bit])
        cells.append(["c%d" % n, c["type"], nets])
    with open(path, "w") as f:
        json.dump(dict(note="The tick generator's controller on sg13g2_stdcell, synthesised from "
                            "tgen_sg13g2.controller_verilog() by %s.  Made by `python3 -m "
                            "peregrine.twin.tgen_sg13g2 --synthesize`: not edited by hand." % said,
                       license="SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0; "
                               "SPDX-FileCopyrightText: 2026 D. Kevin Cameron",
                       rtl_sha256=_rtl_hash(), cells=cells), f, indent=0)
        f.write("\n")
    return cells


def controller_cells():
    """The controller's cells as they were synthesised: [(name, cell, {pin:
    net})].  Its nets are rstb, the taps q0, q1, ..., pref, pfb, ovr, ovc0..5,
    ovf0..2, the selects cs0, cs1, ..., fs0..fs7, locked, early, and
    n<number> inside."""
    if not os.path.isfile(DATA):
        raise ValueError("the tick generator's controller has not been synthesised (%s)" % DATA)
    with open(DATA) as f:
        data = json.load(f)
    if data.get("rtl_sha256") != _rtl_hash():
        raise ValueError("the tick generator's synthesised controller is not of the Verilog this pgrin writes: "
                         "python3 -m peregrine.twin.tgen_sg13g2 --synthesize")
    return [(n, c, nets) for n, c, nets in data["cells"]]


def _coarse(c, i, sel):
    """Stage i of the line, from t<i-1> to t<i>: path 0 is a gate and the
    last gate; the others go through their cells and an AND of the three.
    sel: the net that opens path k, for each k."""
    a = "t%d" % (i - 1)
    c.add("s%d_g0" % i, "sg13g2_nand2_1", A=a, B=sel[0], Y="s%d_p0" % i)
    ends = []
    for k, cells in enumerate(PATHS, 1):
        n = "s%d_p%d" % (i, k)
        c.add("s%d_g%d" % (i, k), "sg13g2_nand2_1", A=a, B=sel[k], Y=n)
        for j, cell in enumerate(cells):
            m = "s%d_p%d_%d" % (i, k, j)
            c.add("s%d_d%d_%d" % (i, k, j), cell, A=n, X=m)
            n = m
        ends.append(n)
    c.add("s%d_y" % i, "sg13g2_and3_1", A=ends[0], B=ends[1], C=ends[2], X="s%d_y" % i)
    c.add("s%d_o" % i, "sg13g2_nand2_1", A="s%d_p0" % i, B="s%d_y" % i, Y="t%d" % i)


def _fine(c, tag, a, out, sel):
    """A fine stage from net a to net out: a chain of FINE_UNIT, a gate on
    each of its taps, and what gathers them.  sel: the net that opens path
    k, for each k."""
    taps = [a]
    for k in range(1, FINE):
        c.add("%s_u%d" % (tag, k), FINE_UNIT, A=taps[-1], X="%s_c%d" % (tag, k))
        taps.append("%s_c%d" % (tag, k))
    for k in range(FINE):
        c.add("%s_g%d" % (tag, k), "sg13g2_nand2_1", A=taps[k], B=sel[k], Y="%s_p%d" % (tag, k))
    for half, name in ((0, "a"), (4, "b")):
        c.add("%s_%s" % (tag, name), "sg13g2_nand4_1", Y="%s_%s" % (tag, name),
              **{pin: "%s_p%d" % (tag, half + j) for j, pin in enumerate("ABCD")})
    c.add("%s_o" % tag, "sg13g2_or2_1", A="%s_a" % tag, B="%s_b" % tag, X=out)


def windows(s):
    """The block's outputs as windows of ticks: [(name, first tick, the tick
    after its last)], counted from tick 0 of the window (the tick the block
    has `coarse` ticks after the clock's edge)."""
    out = [("rst", 0, s.reset_ticks), ("en", s.reset_ticks, s.ticks - s.hold_ticks), ("smp", s.ticks - 1, s.ticks)]
    for k in range(s.ticks // 2):
        out.append(("ph_n%d" % k, 2 * k, 2 * k + 2))
        out.append(("ph_e%d" % k, 2 * k - 1, 2 * k + 1))
        out.append(("ph_l%d" % k, 2 * k + 1, 2 * k + 3))
    return out


def outputs(s):
    """The names of the outputs, in the order of the subckt's ports."""
    return ["rst", "en", "smp"] + ["ph_%s%d" % (x, k) for x in "enl" for k in range(s.ticks // 2)]


def levels(code):
    """The path each coarse stage is on (stages 1 to 16) at a coarse code, 0
    to 48: every stage on path code // 16, and the first code % 16 of them
    in the order FILL on the next."""
    base, extra = divmod(code, STAGES)
    order = {st: k for k, st in enumerate(FILL)}
    return [base + (1 if order[i] < extra else 0) for i in range(1, STAGES + 1)]


def cells(c, s, coarse):
    """Add the tick generator to the subckt `c`: nets clk, rstb, the test
    inputs (ovr, ovc0..5, ovf0..2), locked, early, the outputs, and hi and
    lo (ties)."""
    if s.ticks != TICKS:
        raise ValueError("the tick generator's twin is made for %d ticks a symbol, not %d" % (TICKS, s.ticks))
    c.add("tiehi", "sg13g2_tiehi", L_HI="hi")
    c.add("tielo", "sg13g2_tielo", L_LO="lo")
    # The line's input: a flip-flop the clock sets and the line's fifth tap resets, so that what
    # goes down the line is high for so many stages however long the clock itself is high (the
    # outputs are made of the taps' rising edges, but each needs the other tap of its pair to
    # be low again, or still high, by then; and a stage's paths change after it has passed).
    # The tap ends the pulse through a gate too, without waiting for the flip-flop: what the
    # pulse is longer than its stages is then two gates.  The flip-flop is held reset from that
    # tap's rising edge to that of the tap RESET stages on, and no longer: by the line's end
    # the pulse is twice as long as at its input, and a reset that lasted while the tap is
    # high would still be there at the next clock's edge once the line is a little longer
    # than the symbol, where the loop goes while it is finding it.
    # A line with every tap high would get no reset at all: the flip-flop then takes a 0.
    c.add("shape", "sg13g2_nand2b_1", A_N="q%d" % (SHAPE + RESET), B="q%d" % SHAPE, Y="in_rb")
    c.add("full", "sg13g2_nand3_1", A="q0", B="q%d" % FULL[0], C="q%d" % FULL[1], Y="in_d")
    c.add("in", "sg13g2_dfrbpq_1", CLK="clk", D="in_d", Q="in_q", RESET_B="in_rb")
    c.add("in_g", "sg13g2_and2_1", A="in_q", B="in_rb", X="t0")
    for i in range(1, STAGES + EXTRA + 1):
        # (a stage past the line's end is on the path of the stage a symbol earlier: the controller's)
        _coarse(c, i, ["cs%d" % (4 * (i - 1) + k) for k in range(4)])
    # what the last stage's output drives, as every other stage's does: a stage's four gates and a tap
    for k in range(4):
        c.add("end_g%d" % k, "sg13g2_nand2_1", A="t%d" % (STAGES + EXTRA), B="lo", Y="end_p%d" % k)
    for i in range(STAGES + EXTRA + 1):
        c.add("tap%d" % i, TAP, A="t%d" % i, X="q%d" % i)
    # the detector's two stages: the line's end, and its input at the middle path
    _fine(c, "ff", "q%d" % STAGES, "pfb", ["fs%d" % k for k in range(FINE)])
    _fine(c, "fr", "q0", "pref", ["hi" if k == MID else "lo" for k in range(FINE)])
    for name, cell, nets in controller_cells():
        c.add("ctl_" + name, cell, **{pin: {"vdd": "hi", "vss": "lo"}.get(n, n if n[0] != "n" else "ctl_" + n)
                                      for pin, n in nets.items()})
    # The outputs: from one tap's rising edge to a later one's of the same pulse, a tap and not
    # the later one (gates()).  A window longer than PIECE ticks is several, each begun before
    # the one before it ends, and an OR of them; one longer than half the symbol is high except
    # where what it leaves of the symbol is.
    # Each piece has an inverter of its own on its first tap and a buffer of its own on its
    # second, into a NOR: its rising edge then comes through an inverter and the NOR's slow
    # way, its falling edge through a buffer and the NOR's fast way, and the two take the same
    # (within 10 ps at the three corners on ngspice, where a gate with one input inverted
    # inside it has its rising edge 70 ps the later, and a template phase then ends that long
    # before the next begins).  They are on the taps' buffers, not on the stages' own outputs:
    # the outputs' gates are not the same number on every tap, and on the stages they made the
    # ticks less even than the line's own paths do (227 ps against 186 at the typical corner).
    for name, a, b in windows(s):
        whole, ps = gates(a + coarse, b + coarse)
        if len(ps) > 4:
            raise ValueError("the tick generator's twin cannot make %s: %d ticks" % (name, (b - a) % TICKS))
        for k, (x, y) in enumerate(ps):
            c.add("i%d_%s" % (k, name), OUT_NOT, A="q%d" % x, Y="i%d_%s" % (k, name))
            c.add("b%d_%s" % (k, name), OUT_BUF, A="q%d" % y, X="b%d_%s" % (k, name))
            c.add("w%d_%s" % (k, name), "sg13g2_nor2_1", A="i%d_%s" % (k, name), B="b%d_%s" % (k, name),
                  Y="w%d_%s" % (k, name))
        if whole and len(ps) == 1:
            c.add("o_" + name, OUT, A="w0_" + name, X=name)
        elif len(ps) == 1:
            c.add("o_" + name, OUT_INV, A="w0_" + name, Y=name)
        else:
            c.add("u_" + name, "sg13g2_%s%d_1" % ("or" if whole else "nor", len(ps)), **dict(
                {pin: "w%d_%s" % (k, name) for k, pin in enumerate("ABCD"[:len(ps)])},
                **({"X": "u_" + name} if whole else {"Y": "u_" + name})))
            c.add("o_" + name, OUT, A="u_" + name, X=name)


TEST = ["ovr"] + ["ovc%d" % k for k in range(6)] + ["ovf%d" % k for k in range(3)]


def netlist(sub, s, pins, coarse=0, note=""):
    """(SPICE text of the tick generator, {cell: how many}).

    Ports: clk rstb, the test inputs ovr ovc0..5 ovf0..2, locked early, the
    outputs rst en smp ph_e0..7 ph_n0..7 ph_l0..7, vdd vss.
    """
    c = Cells(pins)
    cells(c, s, coarse)
    return c.subckt(sub, ["clk", "rstb"] + TEST + ["locked", "early"] + outputs(s) + ["vdd", "vss"], TITLE, note)


# Symbols of a run at a held code.  The reset is let go after two pulses; the third takes the
# code in, stage by stage as it leaves them, and a stage whose flip-flops had the code too late
# for that takes it from the fourth: the fifth pulse is the first to go down the line as held.
# The outputs are read over the last five symbols before the last, by when every edge is of
# that pulse or a later one (a tap past the line's end is a symbol and a fifth after its
# pulse's start), and the detector's verdict in the last.
HELD = 12
LOOP = 320                    # symbols of a run of the loop from its reset
RELEASE = 2.3                 # symbols into a run at which the reset is let go: the clock's first edge is at one


def _deck(sub, text, s, rate, corner, high, symbols, pdk_root, held=None):
    """The bench: (deck lines, the outputs' names, vdd, ui, t0).  held:
    (coarse code, fine setting) to hold the line at; None lets the loop run."""
    lib, v_rel, temp = CORNERS[corner]
    vdd = sg13g2.VDD * v_rel
    ui = 1.0 / rate
    edge = min(60e-12, 0.05 * ui)
    t0 = ui
    names = outputs(s)
    bits = [1] + [(held[0] >> k) & 1 for k in range(6)] + [(held[1] >> k) & 1 for k in range(3)] if held else [0] * 10
    lines = [
        '.include "%s"' % library_files(pdk_root)[0],
        text,
        "vdd vdd 0 %g" % vdd,
        "vclk clk 0 pulse(0 %g %.6g %.6g %.6g %.6g %.6g)" % (vdd, t0, edge, edge, high * ui - edge, ui),
        "vrst rstb 0 pwl(0 0 %.6g 0 %.6g %g)" % (RELEASE * ui, RELEASE * ui + 50e-12, vdd),
    ] + ["v%s %s 0 %g" % (n, n, vdd * b) for n, b in zip(TEST, bits)] + [
        "xdut clk rstb %s locked early %s vdd 0 %s" % (" ".join(TEST), " ".join(names), sub),
    ] + ["cl_%s %s 0 %g" % (n, n, OUT_LOAD) for n in names]
    return lines, names, vdd, ui, t0


def _edges(t, waves, names, s, vdd, tick, t0, ui, first, last):
    """The outputs over symbols `first` to `last`: dict(pulses (each output
    has one pulse in every symbol), offset (what all the edges are late by,
    together), worst and rms (how far an edge is from its place, that
    removed), edges {name: (rise, fall)} (each, as ticks), jitter (the most
    an edge moves from symbol to symbol, rms))."""
    out = dict(pulses=False, offset=None, worst=None, rms=None, edges={}, jitter=None, cycles=last - first)
    errs, good = {}, True
    for name, a, b in windows(s):
        w = waves[names.index(name)]
        rise = std.rises(t, w, vdd / 2.0)
        fall = std.falls(t, w, vdd / 2.0)
        rise = rise[(rise >= t0 + first * ui) & (rise < t0 + last * ui)]
        fall = fall[(fall >= t0 + first * ui) & (fall < t0 + last * ui)]
        if len(rise) != last - first or len(fall) != last - first:
            good = False
            continue
        # each edge against its place in its own symbol
        errs[name] = (((rise - t0) / tick - a + TICKS / 2.0) % TICKS - TICKS / 2.0,
                      ((fall - t0) / tick - b + TICKS / 2.0) % TICKS - TICKS / 2.0)
    out["pulses"] = good and len(errs) == len(names)
    if not errs:
        return out
    # the edges of every output are late by the same: the way through a tap, a gate and a buffer
    every = np.concatenate([np.concatenate(e) for e in errs.values()])
    off = float(np.median(every))
    out.update(offset=off * tick, worst=float(np.max(np.abs(every - off))) * tick,
               rms=float(np.sqrt(np.mean((every - off) ** 2))) * tick,
               edges={n: (float(np.mean(e[0]) - off), float(np.mean(e[1]) - off)) for n, e in errs.items()},
               jitter=float(max(max(np.std(e[0]), np.std(e[1])) for e in errs.values())) * tick)
    return out


def simulate_loop(sub, text, s, rate, twins_dir, pdk_root=None, corner="typical", symbols=None, high=0.5):
    """Run the tick generator from its reset until the loop has locked and
    for some symbols more: hours of ngspice.

    Returns dict(ok, loop=True, locked, lock_time, and of the symbols after
    the lock what _edges() gives, power).  ok: locked, a pulse of each
    output in every symbol, and every edge within a tick of its place.
    """
    symbols = symbols or LOOP
    lines, names, vdd, ui, t0 = _deck(sub, text, s, rate, corner, high, symbols, pdk_root)
    tick = ui / TICKS
    lib, v_rel, temp = CORNERS[corner]
    signals = ["v(%s)" % n for n in names] + ["v(locked)", "i(vdd)"]
    t, waves = ngspice.waves("\n".join(lines), signals, tick / 20.0, t0 + symbols * ui,
                             os.path.join(twins_dir, "ngspice-osdi"), pdk_root, corner=lib, temp=temp, large=True)
    locked, i_vdd = waves[len(names)], waves[len(names) + 1]
    out = dict(ok=False, loop=True, locked=False, lock_time=None, cycles=0, pulses=False, offset=None, worst=None,
               rms=None, edges={}, jitter=None, power=0.0, words=0, rate=rate, corner=corner, vdd=vdd, temp=temp,
               high=high)
    up = std.rises(t, locked, vdd / 2.0)
    if len(up) == 0 or locked[-1] < vdd / 2.0:
        return out
    out.update(locked=True, lock_time=float(up[0] - RELEASE * ui))
    # the symbols after the lock, less the first few and the last
    first = int(np.ceil((up[0] - t0) / ui)) + 8
    last = symbols - 2
    if last - first < 16:
        return out
    span = (t >= t0 + first * ui) & (t <= t0 + last * ui)
    out["power"] = float(-vdd * std.area_under(i_vdd[span], t[span]) / (t[span][-1] - t[span][0]))
    out.update(_edges(t, waves, names, s, vdd, tick, t0, ui, first, last))
    out["words"] = out["cycles"]
    out["ok"] = bool(out["pulses"] and out["worst"] <= tick)
    return out


def held(sub, text, s, rate, twins_dir, pdk_root, corner, code, fine, high=0.5):
    """A run with the loop put aside and the line held at a coarse code and
    a fine setting: dict(early (the detector says the line is short), and
    of its last symbols what _edges() gives, power)."""
    lines, names, vdd, ui, t0 = _deck(sub, text, s, rate, corner, high, HELD, pdk_root, (code, fine))
    tick = ui / TICKS
    lib, v_rel, temp = CORNERS[corner]
    signals = ["v(%s)" % n for n in names] + ["v(early)", "i(vdd)"]
    t, waves = ngspice.waves("\n".join(lines), signals, tick / 20.0, t0 + HELD * ui,
                             os.path.join(twins_dir, "ngspice-osdi"), pdk_root, corner=lib, temp=temp, large=True)
    early, i_vdd = waves[len(names)], waves[len(names) + 1]
    first, last = HELD - 6, HELD - 1
    span = (t >= t0 + first * ui) & (t <= t0 + last * ui)
    out = _edges(t, waves, names, s, vdd, tick, t0, ui, first, last)
    out.update(early=bool(np.mean(early[t >= t0 + last * ui]) > vdd / 2.0),
               power=float(-vdd * std.area_under(i_vdd[span], t[span]) / (t[span][-1] - t[span][0])))
    return out


def step(code, fine, early):
    """The loop's rule once it has found the symbol: where a verdict takes
    it from a coarse code and a fine setting (controller_verilog())."""
    top = 3 * STAGES
    if early:
        if fine < HIGH:
            return code, fine + 1
        if code != top:
            return code + 1, HIGH - JUMP
        return code, min(FINE - 1, fine + 1)
    if fine > LOW:
        return code, fine - 1
    if code != 0:
        return code - 1, LOW + JUMP
    return code, max(0, fine - 1)


def settle(read, several=None, near=None):
    """Where the loop comes to rest, by its own rule: read(code, fine) says
    whether the line is short there (a run each; several(list of (code,
    fine)), if given, makes some at once and is used where it helps).
    near: a coarse code to look round first (where it rested in a run like
    this one); if the symbol is not found from six steps under it to three
    over, it is looked for from the shortest line as without.

    Once the symbol is found, a run is not made where others have said what
    it would: the line is longer for a higher code and for a higher fine
    setting, so it is long wherever a setting no higher in either is, and
    short wherever one no lower is.

    Returns dict(locked, ring (the settings it goes round at rest, each
    [code, fine]), code and fine (the longest of them that reads short),
    runs, why (if not locked)).
    """
    top = 3 * STAGES
    seen = {}
    limit = [None]                # the highest code whose runs say something of others: none until the symbol is found

    def told(c, f):
        """What the runs made say of a setting: short, or None."""
        if (c, f) in seen:
            return seen[(c, f)]
        if limit[0] is None:
            return None
        for (c2, f2), short in seen.items():
            # (a line much longer than the symbol reads as short again: that says nothing here)
            if c2 > limit[0]:
                continue
            if not short and c2 <= c and f2 <= f:
                return False
            if short and c2 >= c and f2 >= f:
                return True
        return None

    def get(c, f):
        known = told(c, f)
        if known is None:
            known = seen[(c, f)] = read(c, f)
        return known

    def many(points):
        points = [x for x in points if told(*x) is None]
        if several and len(points) > 1:
            seen.update(zip(points, several(points)))
        else:
            for x in points:
                get(*x)

    def first_long(codes):
        """Of codes going up, the fine stage at its middle: (the last that is short before the
        first that is not, that first one); None for one there is not."""
        many([(c, MID) for c in codes])
        before = None
        for c in codes:
            if not get(c, MID):
                return before, c
            before = c
        return before, None

    # From its shortest the line is lengthened a coarse step at a time, the fine stage at its
    # middle, until it is no longer short: the first such code.  (Only the first: a line much
    # longer than the symbol reads as short again, and the loop never gets there.)
    lo, hi = None, None
    if near is not None:
        a, b = first_long(sorted({min(top, max(0, near + d)) for d in (-6, -3, 0, 3)}))
        if a is not None and b is not None:
            lo, hi = a, b
    if hi is None:
        lo, hi = first_long(list(range(0, top + 1, 6)))
        if hi is None:
            return dict(locked=False, runs=len(seen), why="at its longest the line is still shorter than the symbol")
        if lo is None:
            return dict(locked=False, runs=len(seen), why="at its shortest the line is already longer than the symbol")
    if hi - lo > 1:
        a, b = first_long(list(range(lo + 1, hi)))
        lo, hi = (hi - 1, hi) if b is None else (lo if a is None else a, b)
    limit[0] = min(top, hi + 2)
    # The settings it is most likely to rest among, at once; then those it comes down through
    # from two steps past the symbol, as far as the first have not said what they read.
    many([(hi, MID - 1), (hi, LOW), (lo, MID + 1), (lo, HIGH)])
    many([(c, f) for c in (min(top, hi + 2), min(top, hi + 1)) for f in (MID - 1, LOW)])
    # It arrives two steps past the symbol (they were on their way), then goes by the fine
    # stage, until it is back where it has been: the settings it then goes round are where it rests.
    c, f = min(top, hi + 2), MID
    path = []
    for _ in range(80):
        if (c, f) in path:
            ring = path[path.index((c, f)):]
            short = [x for x in ring if get(*x)]
            if not short or len(short) == len(ring):
                return dict(locked=False, runs=len(seen), why="the loop is at the end of its range")
            return dict(locked=True, code=short[-1][0], fine=short[-1][1], ring=[list(x) for x in ring], runs=len(seen))
        path.append((c, f))
        c, f = step(c, f, get(c, f))
    return dict(locked=False, runs=len(seen), why="the loop did not come to rest")


_RESTS = {}                   # (rate, corner): the coarse code a run found the loop to rest on
_BASE = {}                    # a run with the clock high for half the symbol: [its lock, its result]
_BASE_LOCK = threading.Lock()


def simulate(sub, text, s, rate, twins_dir, pdk_root=None, corner="typical", high=0.5, loop=False):
    """Measure the tick generator on a clock of `rate` Hz, high for `high`
    of its period.

    The loop's resting place is found by its own rule with the line held (a
    run of HELD symbols a step: settle()), and the outputs are measured
    there.  The search begins where a run before this one found it, at this
    rate and corner: the twin as cells for the circuit from its layout, the
    clock high for half the symbol for another shape of it (which waits for
    that run).  loop: instead, one run from reset with the loop at work
    (simulate_loop()).

    Returns dict(ok, locked, code and fine (where it rests), ring, runs,
    coarse_moves (whether resting it steps a coarse stage back and forth),
    and what _edges() gives there, power).  ok: it comes to rest, on the
    fine stage alone; a pulse of each output in every symbol; every edge
    within a tick of its place.
    """
    if loop:
        return simulate_loop(sub, text, s, rate, twins_dir, pdk_root, corner, high=high)
    if high == 0.5:
        # once: another shape of the clock asks for it too
        key = (sub, hashlib.sha256(text.encode()).hexdigest(), rate, corner, twins_dir)
        with _BASE_LOCK:
            entry = _BASE.setdefault(key, [threading.Lock(), None])
        with entry[0]:
            if entry[1] is None:
                entry[1] = _simulate(sub, text, s, rate, twins_dir, pdk_root, corner, high, _RESTS.get((rate, corner)))
            return dict(entry[1])
    base = simulate(sub, text, s, rate, twins_dir, pdk_root, corner)
    return _simulate(sub, text, s, rate, twins_dir, pdk_root, corner, high, base.get("code"))


def _simulate(sub, text, s, rate, twins_dir, pdk_root, corner, high, near):
    lib, v_rel, temp = CORNERS[corner]
    runs = {}

    def one(c, f):
        runs[(c, f)] = held(sub, text, s, rate, twins_dir, pdk_root, corner, c, f, high)
        return runs[(c, f)]["early"]

    def several(points):
        with ThreadPoolExecutor(max_workers=max(1, min(len(points), std.jobs()))) as pool:
            return list(pool.map(lambda x: one(*x), points))

    out = dict(ok=False, locked=False, code=None, fine=None, ring=None, coarse_moves=None, cycles=0, pulses=False,
               offset=None, worst=None, rms=None, edges={}, jitter=None, power=0.0, words=0, rate=rate, corner=corner,
               vdd=sg13g2.VDD * v_rel, temp=temp, high=high)
    out.update(settle(one, several, near))
    if not out["locked"]:
        return out
    if high == 0.5:
        _RESTS[(rate, corner)] = out["code"]
    at = (out["code"], out["fine"])
    if at not in runs:
        one(*at)                  # (what it reads there was told by other runs)
    out.update({k: v for k, v in runs[at].items() if k != "early"})
    out["words"] = out["cycles"]
    out["coarse_moves"] = len({x[0] for x in out["ring"]}) > 1
    out["ok"] = bool(out["pulses"] and out["worst"] <= 1.0 / rate / TICKS and not out["coarse_moves"])
    return out


def record_edges(record):
    """The outputs' edges a twin's record has, from its layout if that was
    run and else as cells: ({output: (rising, falling)} in ticks from each
    one's place, "layout" or "cells"), or (None, why not)."""
    for what, m in (("layout", (record.get("layout") or {}).get("measured")), ("cells", record.get("measured"))):
        a = (m or {}).get("at_rate") or {}
        if a.get("ok") and a.get("edges"):
            return {n: tuple(e) for n, e in a["edges"].items()}, what
    return None, "the twin has not been run, or does not make the ticks (pgrin twin DIR tgen)"


def measured_block(text, name, s, edges, coarse):
    """The timing generator's block with each edge of each output where a
    run of the twin had it: its Verilog.

    text: the block's Verilog as pgrin wrote it (its heading is kept).
    edges: {output: (its rising edge, its falling edge)}, each in ticks from
    its place (a run's "edges": what all are late by together is not in
    them, and a receiver takes that up where it finds its window).  coarse:
    the tick the window begins on; the block's `coarse` input is not looked
    at.

    Every edge is so long after the clock's edge of its own symbol, as the
    block's are: the receiver's clock is a delayed one whose period moves
    by tens of picoseconds from symbol to symbol while the timing loop is at
    work, and an edge timed from the symbol before would not move with it.
    An edge may be nearly a symbol after its clock's edge, so a process
    that waits for it cannot also be the one that takes the next clock's
    edge: each output has two processes, one for every other symbol, each
    of which turns a bit over at each of its symbol's two edges, and the
    output is the two bits and its level before the first edge, together.
    Until the clock's first edge the outputs are what the block's are, with
    the integrators held empty: the link's loops do not find their way
    back from a start with the integrators at work on nothing.
    (Written so because the simulator the link is run on takes plain
    delays in a process, and not delayed assignments, nor the edges of one
    bit of a bus.)  An edge that belongs before its clock's edge comes a
    symbol less that much after it, which is the same once the clock has
    run a symbol.
    """
    if s.ticks != TICKS:
        raise ValueError("the tick generator's twin is made for %d ticks a symbol, not %d" % (TICKS, s.ticks))
    names = outputs(s)
    missing = [n for n in names if n not in edges]
    if missing:
        raise ValueError("the twin's run has no edges for %s" % ", ".join(missing))
    module = "%s_tgen" % name
    head = re.search(r"^module %s \(([^)]*)\);$" % re.escape(module), text, re.M)
    width = re.search(r"^  input \[(\d+):0\] coarse;$", text, re.M)
    if not head or not width or [x.strip() for x in head.group(1).split(",")] != [
            "clk_d", "coarse", "rst", "en", "smp", "ph_e", "ph_n", "ph_l"]:
        raise ValueError("%s is not the timing generator's block as pgrin writes it" % module)
    tick = int(round(1e15 / s.rate / s.ticks))            # fs
    ui = tick * s.ticks
    half = s.ticks // 2
    place = {n: (a, b) for n, a, b in windows(s)}
    worst = max(max(abs(x) for x in e) for e in edges.values())
    v = [text[:head.start()].rstrip("\n"),
         "// This one has the edges of its outputs where a run of the twin had them (pgrin check --twin",
         "// tgen): up to %.0f ps from their places, for a window that begins on tick %d.  Its coarse input"
         % (1e-3 * worst * tick, coarse),
         "// is not looked at.",
         "module %s (%s);" % (module, head.group(1)),
         "  input clk_d;", "  input [%s:0] coarse;" % width.group(1), "  output rst, en, smp;",
         "  output [%d:0] ph_e, ph_n, ph_l;" % (half - 1)]
    regs = ["  reg par = 1'b0, go = 1'b0;"]
    # (one edge of the clock a symbol: like the block's own process, this one is busy for a
    # while after an edge, and does not take a second crossing of the clock's threshold for one)
    body = ["  always @(posedge clk_d) begin par = ~par; go = 1'b1; #(%d) ; end" % (ui // 2)]
    wires = []
    for n in names:
        a, b = place[n]
        rise = int(round(((a + coarse) % TICKS + edges[n][0]) * tick)) % ui
        fall = int(round(((b + coarse) % TICKS + edges[n][1]) * tick)) % ui
        if rise == fall:
            raise ValueError("the twin's run has %s rise and fall together" % n)
        t1, t2 = sorted((rise, fall))
        # its level before a symbol's first edge: high if that edge is the falling one
        before = 1 if fall < rise else 0
        regs.append("  reg %s_a = 1'b0, %s_b = 1'b0;" % (n, n))
        # (until the clock's first edge the outputs are what the block's are: the integrators held empty)
        start = 1 if n == "rst" or (n.startswith("ph_") and n[4:] == "0") else 0
        wires.append("  wire %s_w = go ? (%s_a ^ %s_b%s) : 1'b%d;" % (n, n, n, " ^ 1'b1" if before else "", start))
        for which, event in (("a", "posedge par"), ("b", "negedge par")):
            reg = "%s_%s" % (n, which)
            body.append("  always @(%s) begin%s %s = ~%s; #(%d) %s = ~%s; end"
                        % (event, " #(%d)" % t1 if t1 else "", reg, reg, t2 - t1, reg, reg))
    v += regs + wires
    v += ["  assign rst = rst_w;", "  assign en = en_w;", "  assign smp = smp_w;"]
    for x in "enl":
        v.append("  assign ph_%s = {%s};" % (x, ", ".join("ph_%s%d_w" % (x, k) for k in range(half - 1, -1, -1))))
    v += body + ["endmodule", ""]
    return "\n".join(v)


def _wanted(s):
    if s.ticks != TICKS:
        raise ValueError("the tick generator's twin is made for %d ticks a symbol, not %d" % (TICKS, s.ticks))
    tick = 1.0 / s.rate / s.ticks
    if not TICK[0] <= tick <= TICK[1]:
        raise ValueError("the tick generator's twin holds a tick of %s to %s at every corner (a link of %s to %s): "
                         "this link's is %s" % (eng(TICK[0], "s"), eng(TICK[1], "s"), eng(1.0 / TICK[1] / TICKS, "b/s"),
                                                eng(1.0 / TICK[0] / TICKS, "b/s"), eng(tick, "s")))


def _said(m, s):
    tick = 1.0 / m["rate"] / s.ticks
    if m.get("loop"):
        return ("from its reset the loop locked in %s; over the %d symbols after, every output has its pulse, the edges "
                "within %s of their places (%.0f%% of a tick; %s rms), moving %s rms from symbol to symbol"
                % (eng(m["lock_time"], "s"), m["cycles"], eng(m["worst"], "s"), 100.0 * m["worst"] / tick,
                   eng(m["rms"], "s"), eng(m.get("jitter") or 0.0, "s")))
    return ("the loop's rule rests it on coarse code %d of 0 to %d, between fine settings %d and %d (%d runs with the "
            "line held); there every output has its pulse, the edges within %s of their places (%.0f%% of a tick; "
            "%s rms)" % (m["code"], 3 * STAGES, min(x[1] for x in m["ring"]), max(x[1] for x in m["ring"]),
                         m["runs"], eng(m["worst"], "s"), 100.0 * m["worst"] / tick, eng(m["rms"], "s")))


def _brief(m):
    if m.get("worst") is None:
        return None
    if m.get("loop"):
        return "locked in %s, edges within %s of their places" % (eng(m["lock_time"], "s"), eng(m["worst"], "s"))
    return "code %d, edges within %s of their places" % (m["code"], eng(m["worst"], "s"))


_COARSE = {}


def _netlist(sub, s, pins):
    return netlist(sub, s, pins, _COARSE.get(s.name, 0))


def _more_runs(s):
    more = [dict(rate=s.rate, corner="typical", high=h) for h in (0.3, 0.7)]
    if os.environ.get("PGRIN_TGEN_LOOP"):
        more += [dict(rate=s.rate, corner=c, loop=True) for c in ("typical", "slow", "fast")]
    return more


def _extra_lines(m, s):
    lines = []
    if m.get("duty"):
        bad = [r for r in m["duty"] if not r["ok"]]
        lines.append("  clock's shape     with the clock high for 30%% and for 70%% of the symbol: %s"
                     % ("the same ticks (the edges within %s and %s)" % tuple(eng(r["worst"], "s") for r in m["duty"])
                        if not bad else "IT DOES NOT MAKE THE TICKS in %d of the two" % len(bad)))
    for r in m.get("loop") or []:
        lines.append("  %-17s %s" % ("the loop, " + r["corner"], _said(r, s) if r["ok"] else
                                     "DID NOT LOCK" if not r.get("locked") else "locked, AND DOES NOT MAKE THE TICKS"))
    if not m.get("loop"):
        lines.append("  the loop itself   not run from its reset here (hours of ngspice: PGRIN_TGEN_LOOP=1 has it run)")
    return lines


KIND = std.Kind(
    BLOCK, TITLE, "makes the ticks", "make the ticks", _wanted,
    netlist=_netlist,
    simulate=lambda sub, text, s, rate, twins_dir, pdk_root, corner, **more: simulate(
        sub, text, s, rate, twins_dir, pdk_root, corner, **more),
    said=_said, brief=_brief,
    not_in_cells="wires, the clock's own jitter, what the outputs drive beyond %s each" % eng(OUT_LOAD, "F"),
    not_in_layout="capacitance between wires, the supplies' own resistance, what the outputs drive beyond %s each"
                  % eng(OUT_LOAD, "F"),
    more_runs=_more_runs,
    more_record=lambda at_rate, runs: dict(duty=[r for r in runs if not r.get("loop")],
                                           loop=[r for r in runs if r.get("loop")]),
    extra_lines=_extra_lines)
KIND.ladder = False           # a loop locks or does not: no faster and slower rates are tried


def build(ip_dir, name, design, pdk_root=None, log=print, layout=False, run=True):
    """Write the twin of an IP's tick generator and run it on ngspice (stdcell_sg13g2.build)."""
    _COARSE[design.spec.name] = int(design.blocks["tgen"]["coarse"])
    return std.build(KIND, ip_dir, name, design, pdk_root, log, layout, run)


def summary(record, design):
    """The twin's record as text."""
    return std.summary(KIND, record, design)


if __name__ == "__main__":
    import sys
    if "--verilog" in sys.argv:
        sys.stdout.write(controller_verilog())
    elif "--synthesize" in sys.argv:
        made = synthesize()
        print("%d cells written to %s" % (len(made), DATA))
    else:
        print("usage: python3 -m peregrine.twin.tgen_sg13g2 --synthesize | --verilog")
