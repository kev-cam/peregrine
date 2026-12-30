# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Emit a module of lanes on one timing generator and one alignment.

A lane alone has its own delay line, timing generator and alignment loops
(`<name>_rx` of vams.py).  In a module those are shared: `<name>_timing` makes
the ticks and holds the two loop capacitors, and each `<name>_lane` has the
matchers, the decision and an alignment sampler that adds the lane's share of
the loop currents.  A lane's matchers can be given errors of their own: then
`<name>_mis<k>` stands between lane k's integrators and what reads them.

With a skew trim each lane makes its own ticks from the module's delayed
clock, later by a code it finds itself.  With `track` the lane goes on finding
it: that is then its timing loop, the module has no delay control and no
`<name>_timing`, and what the lanes share is the clock and the gain loop.

With `repair` each lane keeps the least margin of the block of bits going by
(`<name>_wm`) and flips that bit if the block's parity fails (`<name>_fix`).
"""

from .. import channel
from ..engine import timing_class
from ..spec import eng
from .vams import _ANALOG_TOP, _fs, _header, matcher_names, num
from ..repair import NOISE_BITS as _NOISE_BITS


def streams(spec):
    """[(order, tap, seed)] of the PRBS each line of the channel carries.

    A lane alone sends PRBS7 and has, with crosstalk, a PRBS9 neighbour on
    each side (both the same, so that they push together).  In a module the
    lanes alternate between the two polynomials, each from its own seed, so
    that no two lanes next to one another carry the same stream.
    """
    n = channel.lines(spec)
    if spec.lanes == 1:
        return [(7, 6, 0x5A)] if n == 1 else [(9, 5, 0x1B5), (7, 6, 0x5A), (9, 5, 0x1B5)]
    return [((7, 6, 1 + (0x59 + 13 * k) % 127) if k % 2 == 0 else (9, 5, 1 + (0x1B4 + 29 * k) % 511))
            for k in range(n)]


def lane_lines(spec):
    """The channel line each lane of the module receives."""
    return list(range(spec.lanes)) if spec.lanes > 1 else [channel.design_lane(spec)]


def module_blocks(design, out):
    """Replace the single lane's receiver, channel and testbench in `out`
    ({file name: text}) by those of the module."""
    s, b = design.spec, design.blocks
    n, mod, nl = s.name, b["module"], s.lanes
    k = s.steps
    hist = s.history
    m = matcher_names(design)
    errors = s.mm_offset > 0 or s.mm_gain > 0
    trim = s.trim_steps > 0
    track = s.track
    fix = s.repair > 0
    tbits = max(1, (2 * s.trim_steps).bit_length())
    for sfx in ("_sync.vams", "_rx.vams", "_chan.vams", "_tb.vams") + (("_vcdl.vams",) if track else ()):
        del out[n + sfx]
    if fix:
        _repair_blocks(design, out)

    # ------------------------------------------------- a lane's skew trim
    if trim:
        out[n + "_tdly.v"] = _header(design, (n + "_tdly", "a lane's skew trim"), "Digital") + """`timescale 1fs/1fs

// Delays the module's clock by this lane's trim code: {step} fs a code, codes 0
// to {top}.  Code {mid} is the middle, which the module's timing allows for, so a
// lane can be moved {mid} codes ({range} of a symbol) either way against the
// others.  {how}
module {n}_tdly (clk, trim, out);
  input clk;
  input [{bm1}:0] trim;
  output out;
  reg out_r = 1'b0;
  parameter integer STEP = {step};
  parameter integer HIGH = {high};            // fs the delayed clock stays high
  assign out = out_r;
  always @(posedge clk) begin
    #(STEP * trim) out_r = 1'b1;
    #(HIGH) out_r = 1'b0;
  end
endmodule
""".format(n=n, step=_fs(s.trim_delay), top=2 * s.trim_steps, mid=s.trim_steps, bm1=tbits - 1,
           range="%.1f%%" % (100.0 * s.trim_steps * s.trim_delay / design.ui), high=_fs(design.ui) // 4,
           how=("The code comes from the lane's trainer ({n}_trn), which keeps it\n"
                "// following the lane's data: this delay is the lane's whole timing loop, and\n"
                "// the module has none." if track else
                "The code comes from the lane's trainer ({n}_trn): it is found once,\n"
                "// to take the lane's skew out, and then held, and the module's one timing loop\n"
                "// moves every lane together.").format(n=n))

        dth, navg = s.trim_dither, s.trim_avg
        out[n + "_trn.v"] = _header(design, (n + "_trn", "a lane's trim trainer"), "Digital") + """`timescale 1fs/1fs

// Finds this lane's trim code.  While train is high the window is put {dth}
// code{pl} late (td high) for four symbols and {dth} early for four, and the lane's
// trim detector ({n}_tsmp) compares the matched mismatch it reads at the two.
// Every {navg} symbols it gives a verdict: earlier when late read more (up),
// later when it read less; then the detector is emptied (clr).  The readings
// compared are of different symbols, so a verdict near the right code is
// often wrong: the code moves a step only when the verdicts one way are
// {votes} more than those the other way.  Far from its place that is after
// {votes} verdicts; near it the code stays for long and moves over a few codes.
// {after}
//
// A window runs over two cycles of the lane's delayed clock, and a new delay
// is taken up at the clock edge after it is set.  So the first two windows
// after a change may be partly at the old place: tv is low for them and the
// detector does not take them.  Four symbols at a place, of which two count:
// one of each half of the amplitude dither, which alternates symbol by symbol.
module {n}_trn (smp, train, up, trim, code, td, tv, clr);
  input smp, train, up;
  output [{bm1}:0] trim, code;
  output td, tv, clr;
  parameter integer MID   = {mid};
  parameter integer LO    = {lo};
  parameter integer HI    = {hi};
  parameter integer D     = {dth};
  parameter integer NAVG  = {navg};
  parameter integer VOTES = {votes};
  parameter integer TCLR  = {tclr};           // fs the detector is emptied for
  reg [{bm1}:0] code_r = MID;
  reg td_r = 1'b0, tv_r = 1'b0, clr_r = 1'b0;
  integer n = 0, votes = 0;
  assign code = code_r;
  assign td = td_r;
  assign tv = tv_r;
  assign clr = clr_r;
  assign trim = (train === 1'b1) ? (td_r ? code_r + D : code_r - D) : code_r;
  always @(posedge smp) begin
    if (train === 1'b1) begin
      n = n + 1;
      tv_r <= (n % 4 >= 2);
      if (n % 4 == 0) td_r <= ~td_r;
      if (n >= NAVG) begin
        n = 0;
        if (up === 1'b1) votes = votes + 1;
        else votes = votes - 1;
        if (votes >= VOTES) begin
          votes = 0;
          if (code_r > LO) code_r <= code_r - 1;
        end else if (votes <= -VOTES) begin
          votes = 0;
          if (code_r < HI) code_r <= code_r + 1;
        end
        clr_r = 1'b1;
        #(TCLR) clr_r = 1'b0;
      end
    end else begin
      n = 0;
      votes = 0;
      td_r <= 1'b0;
      tv_r <= 1'b0;
    end
  end
endmodule
""".format(n=n, dth=dth, pl="" if dth == 1 else "s", navg=navg, votes=s.trim_votes, bm1=tbits - 1,
           mid=s.trim_steps, lo=dth, hi=2 * s.trim_steps - dth, tclr=_fs(design.tick),
           after=("train is left high: the lane goes on following its data, and this is its\n"
                  "// timing loop." if track else
                  "When train falls the code stays and the dither stops."))

        # The detector's gain: a millivolt of difference held for a step gives
        # some tens of millivolts, well over the comparator's own range.
        c_acc = 50e-15
        g_acc = 40.0 * c_acc / (navg * design.ui)
        out[n + "_tsmp.vams"] = _header(design, (n + "_tsmp", "a lane's trim detector"), "Analog") + _ANALOG_TOP + """\
// Holds the mismatch of this lane's matcher that won, separately for rising
// edges (m1) and falling edges (m0), and for the window put late (p) and
// early (m) by the trainer, and gathers late minus early on a capacitor.  up
// says which was more.  The two readings of an edge are of one matcher, so
// its offset is in both and is not in the difference.  clr empties the
// capacitor.
module {n}_tsmp (m1, m0, t1p, t1m, t0p, t0m, clr, up);
  input m1, m0, t1p, t1m, t0p, t0m, clr;
  output up;
  electrical m1, m0, t1p, t1m, t0p, t0m, clr, up;
  electrical h1p, h1m, h0p, h0m, acc;
  parameter real vdd   = {vdd};
  parameter real c_h   = {ch} from (0:inf);
  parameter real g_s   = {gs} from (0:inf);
  parameter real c_acc = {cacc} from (0:inf);
  parameter real g_acc = {gacc} from (0:inf); // A/V
  parameter real g_clr = {gclr} from (0:inf);
  parameter real v_lin = 1.0e-3 from (0:inf);
  parameter real g_lk  = 1.0e-9 from (0:inf); // leak: defines every node at DC
  analog begin
    I(h1p) <+ ddt(c_h * V(h1p)) + g_s * `PGRIN_S(t1p) * (V(h1p) - V(m1)) + g_lk * V(h1p);
    I(h1m) <+ ddt(c_h * V(h1m)) + g_s * `PGRIN_S(t1m) * (V(h1m) - V(m1)) + g_lk * V(h1m);
    I(h0p) <+ ddt(c_h * V(h0p)) + g_s * `PGRIN_S(t0p) * (V(h0p) - V(m0)) + g_lk * V(h0p);
    I(h0m) <+ ddt(c_h * V(h0m)) + g_s * `PGRIN_S(t0m) * (V(h0m) - V(m0)) + g_lk * V(h0m);
    I(acc) <+ ddt(c_acc * V(acc)) - g_acc * ((V(h1p) + V(h0p)) - (V(h1m) + V(h0m)))
              + (g_clr * `PGRIN_S(clr) + g_lk) * V(acc);
    I(acc) <+ g_clr * (max(0.0, V(acc) - 0.5 * vdd) + min(0.0, V(acc) + 0.5 * vdd));
    V(up) <+ 0.5 * vdd * (1.0 + tanh(V(acc) / v_lin));
  end
endmodule
""".format(n=n, vdd=num(s.vdd), ch=num(b["sync"]["c_h"]), gs=num(b["sync"]["g_s"]), cacc=num(c_acc),
           gacc=num(g_acc), gclr=num(8.0 * c_acc / design.tick))

    # ------------------------------------------------- alignment, in two parts
    if track:
        _gain_only(design, out)
    else:
        _both_loops(design, out)

    # --------------------------------------------- each lane's matcher errors
    if errors:
        for lane in range(nl):
            ins = ["i" + x[2] for x in m]
            outs = ["r" + x[2] for x in m]
            params, eqs = [], []
            for j, (_, _, sfx) in enumerate(m):
                params.append("  parameter real g%s = %s;\n  parameter real o%s = %s;"
                              % (sfx, num(mod["gam"][lane][j]), sfx, num(mod["off"][lane][j])))
                eqs.append("    V(r%s) <+ (1.0 + g%s) * V(i%s) + o%s;" % (sfx, sfx, sfx, sfx))
            out["%s_mis%d.vams" % (n, lane)] = _header(
                design, ("%s_mis%d" % (n, lane), "lane %d's matcher errors" % lane), "Analog") + """`include "disciplines.vams"

// What lane {lane}'s matchers are read as: each integrator's output with the
// gain error (g) and the offset (o, volts) drawn for that matcher.  The draw
// is of {off} rms offset and {gain} rms gain error, from mm_seed {seed}.  A
// transistor matcher has such errors inside it; this block gives them to the
// behavioral one.
module {n}_mis{lane} ({ports});
  input {ins};
  output {outs};
  electrical {ports};
{params}
  analog begin
{eqs}
  end
endmodule
""".format(n=n, lane=lane, off=eng(s.mm_offset, "V"), gain="%g%%" % (100.0 * s.mm_gain), seed=s.mm_seed,
           ports=", ".join(ins + outs), ins=", ".join(ins), outs=", ".join(outs),
           params="\n".join(params), eqs="\n".join(eqs))

    # ------------------------------------------------- drivers of unlike swing
    lines = channel.lines(s)
    of_lane = lane_lines(s)
    swings = {line: mod["swing"][lane] for lane, line in enumerate(of_lane)}
    own_drv = s.mm_swing > 0
    if own_drv:
        drv = out[n + "_drv.vams"]
        for line in range(lines):
            text = drv.replace("module %s_drv " % n, "module %s_drv%d " % (n, line))
            text = text.replace("// %s_drv -- line driver" % n,
                                "// %s_drv%d -- line driver of line %d" % (n, line, line))
            old = "parameter real swing = %s from (0:inf);" % num(s.swing)
            if old not in text:
                raise ValueError("driver text changed: cannot give line %d its swing" % line)
            out["%s_drv%d.vams" % (n, line)] = text.replace(
                old, "parameter real swing = %s from (0:inf);  // %+.2f%% of the others'"
                % (num(s.swing * swings.get(line, 1.0)), 100.0 * (swings.get(line, 1.0) - 1.0)))

    # ------------------------------------------------------------- the lane
    dnets = ["d" + x[2] for x in m]
    rnets = ["r" + x[2] for x in m] if errors else dnets
    inst = []
    for ctx, sym, sfx in m:
        cls = timing_class(hist, ctx, sym)
        bus = {"late": "ph_l", "early": "ph_e", "nom": "ph_n"}[cls]
        conn = ", ".join(".ph%d(%s[%d])" % (i, bus, i) for i in range(k))
        inst.append("  %s_pred%s u_pred%s (%s,\n      .gd(gd), .vgn(vgn), .out(e%s));" % (n, sfx, sfx, conn, sfx))
        inst.append("  %s_dint u_dint%s (.inp(pad), .tpl(e%s), .en(en), .rst(rst), .out(d%s));" % (n, sfx, sfx, sfx))
    rd = "r" if errors else "d"
    for ctx in design.contexts:
        for kind in ("cmp  ", "cmpql", "cmpqh"):
            inst.append("  %s_%s u_%s%d (.p(%s%d0), .n(%s%d1), .out(%s[%d]));" % (
                n, kind, kind.strip(), ctx, rd, ctx, rd, ctx,
                {"cmp": "c", "cmpql": "ql", "cmpqh": "qh"}[kind.strip()], ctx))
    rise, fall = (rd + "01", rd + "10") if hist else (rd + "01", rd + "00")
    fix_ports = fix_decl = fix_inst = fix_note = ""
    if fix:
        cs = design.contexts
        fix_ports = ", fdata, fvalid, fixed, flock"
        fix_decl = ("  output [%d:0] fdata;                       // a block's data, repaired\n"
                    "  output fvalid, fixed, flock;\n  wire [%d:0] low, take;\n" % (s.repair - 1, len(cs) - 1))
        fix_inst = ("\n  %s_wm  u_wm  (%s);\n"
                    "  %s_fix u_fix (.smp(smp), .c(c), .low(low), .take(take),\n"
                    "      .fdata(fdata), .fvalid(fvalid), .fixed(fixed), .flock(flock));" % (
                        n, ", ".join(".p%d(%s%d0), .n%d(%s%d1), .t%d(take[%d]), .low%d(low[%d])"
                                     % (c, rd, c, c, rd, c, c, c, c, c) for c in cs), n))
        fix_note = ("\n// The lane also keeps the least margin of the block of %d bits going by (%s_wm)\n"
                    "// and, if the block's parity fails, flips the bit that had it (%s_fix): the\n"
                    "// block's %d bits of data come out on fdata when fvalid is high."
                    % (s.block, n, n, s.repair))
    extra_ports = (", " + ", ".join(dnets + rnets)) if errors else ""
    extra_decl = ("  output %s;\n  input %s;\n" % (", ".join(dnets), ", ".join(rnets))) if errors else ""
    inner = ["e" + x[2] for x in m] + ([] if errors else dnets)
    # The lane's clock: the module's delayed one, or with track the clock itself.
    cport = "clk" if track else "clk_dl"
    ctl = "vgn" if track else "vph, vgn"
    ctl_conn = ".vgn(vgn)" if track else ".vph(vph), .vgn(vgn)"
    if trim:
        timing_ports = cport + ", coarse, train"
        timing_decl = ("  input %s, train;\n  input [7:0] coarse;\n  output bclk;\n"
                       "  output [%d:0] trim;                         // the lane's code, to watch\n"
                       "  wire rst, en, smp, clk_t, td, tv, tclr, tup, t1p, t1m, t0p, t0m;\n"
                       "  wire [%d:0] trim_now;\n  wire [%d:0] ph_e, ph_n, ph_l;\n  assign bclk = smp;\n"
                       % (cport, tbits - 1, tbits - 1, k - 1))
        timing_inst = ("  %s_tdly u_tdly (.clk(%s), .trim(trim_now), .out(clk_t));\n"
                       "  %s_tgen u_tgen (.clk_d(clk_t), .coarse(coarse), .rst(rst), .en(en), .smp(smp),\n"
                       "      .ph_e(ph_e), .ph_n(ph_n), .ph_l(ph_l));\n"
                       "  %s_trn  u_trn  (.smp(smp), .train(train), .up(tup), .trim(trim_now), .code(trim),\n"
                       "      .td(td), .tv(tv), .clr(tclr));\n" % (n, cport, n, n))
        if track:
            timing_note = ("// The lane makes its own ticks and template phases from the module's clock,\n"
                           "// later by its trim ({n}_tdly), and keeps its own timing: while train is high\n"
                           "// its trainer ({n}_trn, with the detector {n}_tsmp) keeps the trim's code where\n"
                           "// the matched mismatch is least.  The gain control vgn is the module's: this\n"
                           "// lane reads it and adds its share of the gain loop's current ({n}_asmp).").format(n=n)
        else:
            timing_note = ("// The lane makes its own ticks and template phases from the module's delayed\n"
                           "// clock, later by its skew trim ({n}_tdly), whose code its trainer ({n}_trn,\n"
                           "// with the detector {n}_tsmp) finds while train is high.  The alignment\n"
                           "// controls vph and vgn are the module's: this lane reads vgn and adds its\n"
                           "// share of both loops' currents ({n}_asmp).").format(n=n)
        bclk_port = "bclk, trim, "
    else:
        timing_ports = "rst, en, smp, ph_e, ph_n, ph_l"
        timing_decl = "  input rst, en, smp;\n  input [%d:0] ph_e, ph_n, ph_l;\n" % (k - 1)
        timing_inst = ""
        timing_note = ("// The ticks and the template phases come from the module's timing generator,\n"
                       "// and the alignment controls vph and vgn are the module's: this lane reads\n"
                       "// vgn and adds its share of both loops' currents ({n}_asmp).").format(n=n)
        bclk_port = ""
    out[n + "_lane.vams"] = _header(design, (n + "_lane", "one lane of the receiver"), "Structural") + """`timescale 1fs/1fs

// {nm} matchers: an expected-waveform generator and a difference integrator
// for each symbol{histnote}.  The comparators rank them and {n}_des decides.
{timing_note}{errnote}{fix_note}
module {n}_lane (pad, {timing_ports}, init, sync_en, {ctl},
                 bitv, {bclk_port}dub, rdata, rdub, rvalid{fix_ports}{extra_ports});
  inout pad;
  input init, sync_en;
{timing_decl}  inout {ctl};
  output bitv, dub, rvalid;
  output [{wm1}:0] rdata, rdub;
{fix_decl}{extra_decl}`ifdef __VAMS_ENABLE__
  electrical pad, {ctl}{extra_ports};
  electrical {inner};
`else
  wire {inner};
`endif
  wire gd, s1p, s1m, s0p, s0m;
  wire [{cm1}:0] c, ql, qh;

{timing_inst}{inst}
  {n}_des u_des (.smp(smp), .rst(rst), .c(c), .ql(ql), .qh(qh), .sync_en(sync_en),
      .bitv(bitv), .dub(dub), .rdata(rdata), .rdub(rdub), .rvalid(rvalid),
      .s1p(s1p), .s1m(s1m), .s0p(s0p), .s0m(s0m), .gd(gd){des_trn});
  {n}_asmp u_asmp (.m1({rise}), .m0({fall}), .s1p(s1p), .s1m(s1m), .s0p(s0p), .s0m(s0m),
      .init(init), {ctl_conn});{tsmp_inst}{fix_inst}
endmodule
""".format(n=n, nm=len(m), wm1=s.word - 1, cm1=len(design.contexts) - 1, ctl=ctl, ctl_conn=ctl_conn,
           fix_ports=fix_ports, fix_decl=fix_decl, fix_inst=fix_inst, fix_note=fix_note,
           des_trn=(",\n      .train(tv), .td(td), .t1p(t1p), .t1m(t1m), .t0p(t0p), .t0m(t0m)"
                    if trim else ""),
           tsmp_inst=("\n  %s_tsmp u_tsmp (.m1(%s), .m0(%s), .t1p(t1p), .t1m(t1m), .t0p(t0p), .t0m(t0m),\n"
                      "      .clr(tclr), .up(tup));" % (n, rise, fall)) if trim else "",
           histnote=(" after each previous symbol" if hist else ""),
           errnote=("\n// The integrators' outputs (d) leave the lane and come back as what is read\n"
                    "// (r): the module puts the lane's matcher errors between them." if errors else ""),
           timing_ports=timing_ports, timing_decl=timing_decl, timing_inst=timing_inst,
           timing_note=timing_note, bclk_port=bclk_port,
           extra_ports=extra_ports, extra_decl=extra_decl, inner=", ".join(inner),
           inst="\n".join(inst), rise=rise, fall=fall)

    # ------------------------------------------------------ the shared timing
    if track:
        pass                                  # none: the lanes take the clock itself
    elif trim:
        out[n + "_timing.vams"] = _header(design, (n + "_timing", "the module's timing"), "Structural") + """`timescale 1fs/1fs

// What the lanes of the module share: the delayed symbol clock ({n}_vcdl), from
// which each lane makes its own ticks, and the two alignment loops ({n}_loop)
// that every lane's sampler feeds.
module {n}_timing (clk, init, clk_dl, vph, vgn);
  input clk, init;
  output clk_dl;
  inout vph, vgn;
`ifdef __VAMS_ENABLE__
  electrical vph, vgn, clk_dl;
`endif

  {n}_vcdl u_vcdl (.clk(clk), .vctl(vph), .out(clk_dl));
  {n}_loop u_loop (.init(init), .vph(vph), .vgn(vgn));
endmodule
""".format(n=n)
    else:
        out[n + "_timing.vams"] = _header(design, (n + "_timing", "the module's timing"), "Structural") + """`timescale 1fs/1fs

// What the lanes of the module share: the delayed symbol clock ({n}_vcdl), the
// ticks and template phases made from it ({n}_tgen), and the two alignment
// loops ({n}_loop) that every lane's sampler feeds.
module {n}_timing (clk, init, coarse, rst, en, smp, ph_e, ph_n, ph_l, vph, vgn);
  input clk, init;
  input [7:0] coarse;
  output rst, en, smp;
  output [{km1}:0] ph_e, ph_n, ph_l;
  inout vph, vgn;
`ifdef __VAMS_ENABLE__
  electrical vph, vgn, clk_dl;
`else
  wire clk_dl;
`endif

  {n}_vcdl u_vcdl (.clk(clk), .vctl(vph), .out(clk_dl));
  {n}_tgen u_tgen (.clk_d(clk_dl), .coarse(coarse), .rst(rst), .en(en), .smp(smp),
      .ph_e(ph_e), .ph_n(ph_n), .ph_l(ph_l));
  {n}_loop u_loop (.init(init), .vph(vph), .vgn(vgn));
endmodule
""".format(n=n, km1=k - 1)

    # ------------------------------------------------------------ the module
    w = s.word
    pads = ["pad%d" % i for i in range(nl)]
    lanes_inst, mnets = [], []
    for i in range(nl):
        ext = ""
        if errors:
            dn = ["d%s_%d" % (x[2], i) for x in m]
            rn = ["r%s_%d" % (x[2], i) for x in m]
            mnets += dn + rn
            ext = ",\n      " + ", ".join(".%s(%s)" % (p, q) for p, q in zip(dnets + rnets, dn + rn))
            lanes_inst.append("  %s_mis%d u_mis%d (%s);" % (n, i, i, ", ".join(
                ".%s(%s)" % (p, q) for p, q in zip(["i" + x[2] for x in m] + ["r" + x[2] for x in m], dn + rn))))
        if trim:
            timing = (".%s(%s), .coarse(coarse), .train(train), .trim(trim[%d:%d]),\n"
                      "      .bclk(bclk[%d])," % (cport, cport, (i + 1) * tbits - 1, i * tbits, i))
        else:
            timing = ".rst(rst), .en(en), .smp(smp), .ph_e(ph_e), .ph_n(ph_n), .ph_l(ph_l),"
        if fix:
            ext = (",\n      .fdata(fdata[%d:%d]), .fvalid(fvalid[%d]), .fixed(fixed[%d]), .flock(flock[%d])"
                   % ((i + 1) * s.repair - 1, i * s.repair, i, i, i)) + ext
        lanes_inst.append(
            "  %s_lane u_lane%d (.pad(pad%d), %s\n"
            "      .init(init), .sync_en(sync_en), %s, .bitv(bitv[%d]),\n"
            "      .dub(dub[%d]), .rdata(rdata[%d:%d]), .rdub(rdub[%d:%d]), .rvalid(rvalid[%d])%s);"
            % (n, i, i, timing, ctl_conn, i, i, (i + 1) * w - 1, i * w, (i + 1) * w - 1, i * w, i, ext))
    trim_port = "train, trim, "
    trim_decl = ("  input train;                                // high: the lanes %s\n"
                 "  output [%d:0] trim;                        // their codes, %d bits a lane\n"
                 % ("keep their timing" if track else "find their trims", nl * tbits - 1, tbits))
    if track:
        shared_decl = ""
        shared_inst = "  {n}_loop u_loop (.init(init), .vgn(vgn));".format(n=n)
        about = ("// {nl} lane{pl} on one clock.  Each lane makes its ticks from it, later by its own\n"
                 "// trim, and keeps its own timing: while train is high it puts its window a\n"
                 "// little late and a little early in turn and steps the trim towards the lesser\n"
                 "// mismatch.  The module has no timing loop; the lanes share the gain loop\n"
                 "// ({n}_loop).  The codes can be watched on trim ({tb} bits a lane, lane 0 lowest).")
    elif trim:
        shared_decl = ("`ifdef __VAMS_ENABLE__\n  electrical clk_dl;\n`else\n  wire clk_dl;\n`endif\n")
        shared_inst = ("  {n}_timing u_timing (.clk(clk), .init(init), .clk_dl(clk_dl), .vph(vph), .vgn(vgn));"
                       .format(n=n))
        about = ("// {nl} lane{pl} on one delayed clock and one pair of alignment loops; each lane\n"
                 "// makes its ticks from that clock, later by its own skew trim, which it finds\n"
                 "// while train is high (with init high: the loops held) and then keeps.  The\n"
                 "// codes can be watched on trim ({tb} bits a lane, lane 0 lowest).")
    else:
        shared_decl = ("  wire rst, en, smp;\n  wire [%d:0] ph_e, ph_n, ph_l;\n  assign bclk = {%d{smp}};\n"
                       % (k - 1, nl))
        shared_inst = ("  {n}_timing u_timing (.clk(clk), .init(init), .coarse(coarse), .rst(rst), .en(en), .smp(smp),\n"
                       "      .ph_e(ph_e), .ph_n(ph_n), .ph_l(ph_l), .vph(vph), .vgn(vgn));").format(n=n)
        trim_port, trim_decl = "", ""
        about = "// {nl} lane{pl} on one timing generator and one pair of alignment loops."
    out[n + "_rx.vams"] = _header(design, (n + "_rx", "receiver of a %d-lane module" % nl), "Structural") + ("""`timescale 1fs/1fs

""" + about + """  Lane i
// receives pad<i> and gives bitv[i], dub[i], word i of rdata and rdub, and
// bclk[i], whose falling edge is when bitv[i] and dub[i] may be taken.{fix_about}
module {n}_rx ({pads}, clk, init, sync_en, coarse, {trim_port}bitv, bclk, dub, rdata, rdub, rvalid,{fix_port} {ctl});
  inout {pads};
  input clk, init, sync_en;
  input [7:0] coarse;
{trim_decl}  output [{nm1}:0] bitv, bclk, dub, rvalid;
  output [{bm1}:0] rdata, rdub;
{fix_decl}  output {ctl};{watch}
`ifdef __VAMS_ENABLE__
  electrical {pads}, {ctl};{melec}
`else{mwire}
`endif
{shared_decl}
{shared_inst}
{inst}
endmodule
""").format(n=n, nl=nl, pl="" if nl == 1 else "s", tb=tbits, pads=", ".join(pads), nm1=nl - 1,
           bm1=nl * w - 1, trim_port=trim_port, trim_decl=trim_decl, ctl=ctl,
           fix_port=" fdata, fvalid, fixed, flock," if fix else "",
           fix_decl=("  output [%d:0] fdata;                     // %d bits a lane\n"
                     "  output [%d:0] fvalid, fixed, flock;\n" % (nl * s.repair - 1, s.repair, nl - 1)) if fix else "",
           fix_about=("\n// Those are the bits as decided, the parity bits among them.  The data, with\n"
                      "// each block's least certain bit repaired if its parity failed, is on fdata\n"
                      "// (lane i's %d bits, the first received lowest) when fvalid[i] is high, with\n"
                      "// bclk[i]; fixed[i] says a bit of that block was flipped, and flock[i] that the\n"
                      "// lane has found where its blocks begin." % s.repair) if fix else "",
           watch=(" " * 33 + "// the gain control, to watch" if track else
                  " " * 28 + "// the alignment voltages, to watch"),
           shared_decl=shared_decl, shared_inst=shared_inst,
           melec=("\n  electrical %s;" % ", ".join(mnets)) if mnets else "",
           mwire=("\n  wire %s;" % ", ".join(mnets)) if mnets else "", inst="\n".join(lanes_inst))

    # ----------------------------------------------------------- the channel
    ch = b["chan"]
    coupled = channel.coupled(s)
    nodes = [["a%d" % i] + ["n%d_%d" % (i, j) for j in range(1, ch["n"])] + ["b%d" % i] for i in range(lines)]
    pairs = [(i, i + 1) for i in range(lines - 1)] if coupled else []
    degree = [sum(1 for p in pairs if i in p) for i in range(lines)]
    body = []
    for j in range(ch["n"]):
        for i, line in enumerate(nodes):
            p, q = line[j], line[j + 1]
            cgnd = "cseg" if not degree[i] else ("(cseg - %s * cmseg)" % ("2.0" if degree[i] == 2 else "1.0"))
            flux = "lseg * I(%s, %s)" % (p, q) + "".join(
                " + lmseg * I(%s, %s)" % (nodes[o][j], nodes[o][j + 1])
                for o in (i - 1, i + 1) if 0 <= o < lines and coupled and ch["lm"] > 0)
            body.append("    I(%s) <+ ddt(0.5 * %s * V(%s));" % (p, cgnd, p))
            body.append("    V(%s, %s) <+ rseg * I(%s, %s) + ddt(%s);" % (p, q, p, q, flux))
            body.append("    I(%s) <+ ddt(0.5 * %s * V(%s));" % (q, cgnd, q))
        if ch["cm"] > 0:
            for x, y in pairs:
                for jj in (j, j + 1):
                    body.append("    I(%s, %s) <+ ddt(0.5 * cmseg * V(%s, %s));"
                                % (nodes[x][jj], nodes[y][jj], nodes[x][jj], nodes[y][jj]))
    ends = []
    for line in nodes:
        ends.append("    I(%s) <+ ddt(ctx * V(%s));" % (line[0], line[0]))
        ends.append("    I(%s) <+ ddt(crx * V(%s));" % (line[-1], line[-1]))
        if s.r_end > 0:
            ends.append("    I(%s) <+ (V(%s) - vterm) / rterm;" % (line[-1], line[-1]))
    ports = ", ".join(line[0] for line in nodes) + ", " + ", ".join(line[-1] for line in nodes)
    internal = [x for line in nodes for x in line[1:-1]]
    out[n + "_chan.vams"] = _header(design, (n + "_chan", "pads, lines and terminations"),
                                    "Analog (testbench)") + """`include "disciplines.vams"

// {lines} line{pl}, a<i> to b<i>: each {nseg} pi sections of {len} of line ({r} ohm/m,
// {l} H/m, {c} F/m) with the two pad capacitances and the receiver
// termination.{couple}  This is the channel the templates of
// this IP were worked out from; it is not part of the IP.
module {n}_chan ({ports});
  inout {ports};
  electrical {ports};
  electrical {internal};
  parameter real rseg  = {rseg};
  parameter real lseg  = {lseg};
  parameter real cseg  = {cseg};{mutual}
  parameter real ctx   = {ctx};               // transmitter pad{both}
  parameter real crx   = {crx};               // receiver pad
  parameter real rterm = {rterm};             // to vterm; not used when unterminated
  parameter real vterm = {vterm};
  analog begin
{body}
{ends}
  end
endmodule
""".format(n=n, lines=lines, pl="" if lines == 1 else "s", nseg=ch["n"], len=eng(s.length, "m"),
           r=num(s.r_per_m), l=num(s.l_per_m), c=num(s.c_per_m), ports=ports,
           couple=("  Each line is coupled to the next by %s F/m\n// and %s H/m."
                   % (num(s.xtalk_c), num(s.xtalk_l))) if coupled else "",
           internal=", ".join(internal), rseg=num(ch["r"]), lseg=num(ch["l"]), cseg=num(ch["c"]),
           ctx=num(s.c_pad_tx), crx=num(s.c_pad_rx),
           mutual=("\n  parameter real cmseg = %s;               // to the next line"
                   "\n  parameter real lmseg = %s;" % (num(ch["cm"]), num(ch["lm"])) if coupled else ""),
           rterm=num(s.r_end if s.r_end > 0 else 1.0), vterm=num(s.v_end),
           both=("\n  // The line carries both directions: each pad has a driver and a receiver on it,"
                 "\n  // and what ends the line at b is the driver there, at rest at mid-swing.  This"
                 "\n  // model is of one direction with the other quiet." if s.bidir else ""),
           body="\n".join(body), ends="\n".join(ends))

    out[n + "_tb.vams"] = _testbench(design, own_drv)


def _both_loops(design, out):
    """A lane's alignment sampler and the module's two loop capacitors."""
    s, b = design.spec, design.blocks
    n, nl, sy = s.name, s.lanes, b["sync"]
    out[n + "_asmp.vams"] = _header(design, (n + "_asmp", "a lane's alignment sampler"), "Analog") + _ANALOG_TOP + """\
// Holds the mismatch of this lane's matcher that won, separately for rising
// edges (m1, whose expected waveform arrives late) and falling edges (m0,
// early), and for the two halves of the amplitude dither (p, m).
//   falling minus rising  = which way the timing is off
//   dither up minus down  = which way the amplitude is off
// Each becomes a current into a control the lanes share: vph (the delay) and
// vgn (the gain), whose capacitors are in {n}_loop.  The {nl} lanes' currents
// add there, so the controls settle where the lanes' detectors sum to zero.
module {n}_asmp (m1, m0, s1p, s1m, s0p, s0m, init, vph, vgn);
  input m1, m0, s1p, s1m, s0p, s0m, init;
  inout vph, vgn;
  electrical m1, m0, s1p, s1m, s0p, s0m, init, vph, vgn;
  electrical h1p, h1m, h0p, h0m;              // the four held mismatches
  parameter real vdd    = {vdd};
  parameter real c_h    = {ch} from (0:inf);
  parameter real g_s    = {gs} from (0:inf);
  parameter real gp     = {gp} from (0:inf);  // phase loop, A/V: this lane's share
  parameter real gg     = {gg} from (0:inf);  // gain loop, A/V: this lane's share
  parameter real g_lk   = 1.0e-9 from (0:inf); // leak: defines every node at DC
  real e_p, e_g, run;
  analog begin
    run = 1.0 - `PGRIN_S(init);
    I(h1p) <+ ddt(c_h * V(h1p)) + g_s * `PGRIN_S(s1p) * (V(h1p) - V(m1)) + (g_s * (1.0 - run) + g_lk) * V(h1p);
    I(h1m) <+ ddt(c_h * V(h1m)) + g_s * `PGRIN_S(s1m) * (V(h1m) - V(m1)) + (g_s * (1.0 - run) + g_lk) * V(h1m);
    I(h0p) <+ ddt(c_h * V(h0p)) + g_s * `PGRIN_S(s0p) * (V(h0p) - V(m0)) + (g_s * (1.0 - run) + g_lk) * V(h0p);
    I(h0m) <+ ddt(c_h * V(h0m)) + g_s * `PGRIN_S(s0m) * (V(h0m) - V(m0)) + (g_s * (1.0 - run) + g_lk) * V(h0m);
    e_p = (V(h0p) + V(h0m)) - (V(h1p) + V(h1m));
    e_g = (V(h1p) + V(h0p)) - (V(h1m) + V(h0m));
    I(vph) <+ -gp * run * e_p;
    I(vgn) <+ gg * run * e_g;
  end
endmodule
""".format(n=n, nl=nl, vdd=num(s.vdd), ch=num(sy["c_h"]), gs=num(sy["g_s"]),
           gp=num(sy["gp"] / nl), gg=num(sy["gg"] / nl))

    out[n + "_loop.vams"] = _header(design, (n + "_loop", "the shared alignment loops"), "Analog") + _ANALOG_TOP + """\
// The two loop capacitors of the module: vph sets the delay of the shared
// timing generator and vgn the gain of every lane's expected waveforms.  The
// lanes' alignment samplers ({n}_asmp) push current into them.  init holds
// both at their starting values.
module {n}_loop (init, vph, vgn);
  input init;
  inout vph, vgn;
  electrical init, vph, vgn;
  parameter real vdd    = {vdd};
  parameter real c_loop = {cl} from (0:inf);
  parameter real vph0   = {vph0};
  parameter real vgn0   = {vgn0};
  parameter real g_init = {gi} from (0:inf);
  parameter real g_lk   = 1.0e-9 from (0:inf); // leak: defines both nodes at DC
  parameter real vph_lo = {vphlo};            // the range the delay and the
  parameter real vph_hi = {vphhi};            // gain controls are kept in
  parameter real vgn_lo = {vgnlo};
  parameter real vgn_hi = {vgnhi};
  real run;
  analog begin
    run = 1.0 - `PGRIN_S(init);
    I(vph) <+ ddt(c_loop * V(vph)) + (g_init * (1.0 - run) + g_lk) * (V(vph) - vph0);
    I(vgn) <+ ddt(c_loop * V(vgn)) + (g_init * (1.0 - run) + g_lk) * (V(vgn) - vgn0);
    I(vph) <+ g_init * (max(0.0, V(vph) - vph_hi) + min(0.0, V(vph) - vph_lo));
    I(vgn) <+ g_init * (max(0.0, V(vgn) - vgn_hi) + min(0.0, V(vgn) - vgn_lo));
  end
endmodule
""".format(n=n, vdd=num(s.vdd), cl=num(sy["c_loop"]), vph0=num(sy["vph0"]), vgn0=num(sy["vgn0"]),
           gi=num(sy["g_init"]), vphlo=num(0.1 * s.vdd), vphhi=num(0.9 * s.vdd),
           vgnlo=num(0.5 * sy["vgn_unit"]), vgnhi=num(1.5 * sy["vgn_unit"]))


def _gain_only(design, out):
    """The same for lanes that keep their own timing: the gain loop alone."""
    s, b = design.spec, design.blocks
    n, nl, sy = s.name, s.lanes, b["sync"]
    out[n + "_asmp.vams"] = _header(design, (n + "_asmp", "a lane's amplitude sampler"), "Analog") + _ANALOG_TOP + """\
// Holds the mismatch of this lane's matcher that won, separately for rising
// edges (m1) and falling edges (m0), and for the two halves of the amplitude
// dither (p, m).  Dither up minus down says which way the amplitude is off:
// it becomes a current into vgn (the gain), the control the lanes share, whose
// capacitor is in {n}_loop.  The {nl} lanes' currents add there, so the gain
// settles where the lanes' detectors sum to zero.  The lane's timing is its
// own ({n}_trn): no current for it leaves the lane.
module {n}_asmp (m1, m0, s1p, s1m, s0p, s0m, init, vgn);
  input m1, m0, s1p, s1m, s0p, s0m, init;
  inout vgn;
  electrical m1, m0, s1p, s1m, s0p, s0m, init, vgn;
  electrical h1p, h1m, h0p, h0m;              // the four held mismatches
  parameter real vdd    = {vdd};
  parameter real c_h    = {ch} from (0:inf);
  parameter real g_s    = {gs} from (0:inf);
  parameter real gg     = {gg} from (0:inf);  // gain loop, A/V: this lane's share
  parameter real g_lk   = 1.0e-9 from (0:inf); // leak: defines every node at DC
  real e_g, run;
  analog begin
    run = 1.0 - `PGRIN_S(init);
    I(h1p) <+ ddt(c_h * V(h1p)) + g_s * `PGRIN_S(s1p) * (V(h1p) - V(m1)) + (g_s * (1.0 - run) + g_lk) * V(h1p);
    I(h1m) <+ ddt(c_h * V(h1m)) + g_s * `PGRIN_S(s1m) * (V(h1m) - V(m1)) + (g_s * (1.0 - run) + g_lk) * V(h1m);
    I(h0p) <+ ddt(c_h * V(h0p)) + g_s * `PGRIN_S(s0p) * (V(h0p) - V(m0)) + (g_s * (1.0 - run) + g_lk) * V(h0p);
    I(h0m) <+ ddt(c_h * V(h0m)) + g_s * `PGRIN_S(s0m) * (V(h0m) - V(m0)) + (g_s * (1.0 - run) + g_lk) * V(h0m);
    e_g = (V(h1p) + V(h0p)) - (V(h1m) + V(h0m));
    I(vgn) <+ gg * run * e_g;
  end
endmodule
""".format(n=n, nl=nl, vdd=num(s.vdd), ch=num(sy["c_h"]), gs=num(sy["g_s"]), gg=num(sy["gg"] / nl))

    out[n + "_loop.vams"] = _header(design, (n + "_loop", "the shared gain loop"), "Analog") + _ANALOG_TOP + """\
// The loop capacitor of the module: vgn sets the gain of every lane's expected
// waveforms.  The lanes' amplitude samplers ({n}_asmp) push current into it.
// init holds it at its starting value.
module {n}_loop (init, vgn);
  input init;
  inout vgn;
  electrical init, vgn;
  parameter real vdd    = {vdd};
  parameter real c_loop = {cl} from (0:inf);
  parameter real vgn0   = {vgn0};
  parameter real g_init = {gi} from (0:inf);
  parameter real g_lk   = 1.0e-9 from (0:inf); // leak: defines the node at DC
  parameter real vgn_lo = {vgnlo};            // the range the gain control is kept in
  parameter real vgn_hi = {vgnhi};
  real run;
  analog begin
    run = 1.0 - `PGRIN_S(init);
    I(vgn) <+ ddt(c_loop * V(vgn)) + (g_init * (1.0 - run) + g_lk) * (V(vgn) - vgn0);
    I(vgn) <+ g_init * (max(0.0, V(vgn) - vgn_hi) + min(0.0, V(vgn) - vgn_lo));
  end
endmodule
""".format(n=n, vdd=num(s.vdd), cl=num(sy["c_loop"]), vgn0=num(sy["vgn0"]), gi=num(sy["g_init"]),
           vgnlo=num(0.5 * sy["vgn_unit"]), vgnhi=num(1.5 * sy["vgn_unit"]))


def _testbench(design, own_drv):
    s, b = design.spec, design.blocks
    n, mod, nl = s.name, b["module"], s.lanes
    ui = _fs(design.ui)
    half = ui // 2
    w = s.word
    lines = channel.lines(s)
    of_lane = lane_lines(s)
    late = {line: mod["late"][lane] for lane, line in enumerate(of_lane)}
    prbs = streams(s)
    decl, gen, tx, chk, tally = [], [], [], [], []
    trim, track = s.trim_steps > 0, s.track
    fix, nd = s.repair > 0, s.repair
    nzb = b["repair"]["nz_bits"] if fix else 0
    tbits = max(1, (2 * s.trim_steps).bit_length())
    tree = s.ser == "tree"
    for i, (order, tap, seed) in enumerate(prbs):
        fs = _fs(late.get(i, 0.0) * design.ui)
        decl.append("  reg clk_t%d = 1'b0;\n  reg [%d:0] tdata%d = 0;\n  reg [%d:0] lfsr%d = %d'h%x;\n"
                    "  wire tnext%d%s;" % (i, w - 1, i, order - 1, i, order, seed, i,
                                             ", tclk%d;\n  reg tgo%d = 1'b0" % (i, i) if tree else ""))
        # A tree serializer's clock is at half the bit rate, with an edge where
        # a clock at the bit rate would rise; its words are given on the
        # falling edge of the word clock it makes.  That clock is a net and
        # comes to its first level at time 0, which a simulator may take for a
        # falling edge: the words are counted from the transmitter clock's
        # first edge, and the first is given after time 0.
        clock = ("tgo%d = 1'b1;\n    forever begin clk_t%d = ~clk_t%d; #(%d) ; end" % (i, i, i, ui) if tree else
                 "forever begin clk_t%d = 1'b1; #(%d) clk_t%d = 1'b0; #(%d - %d) ; end" % (i, half, i, ui, half))
        take = ("always @(negedge tclk%d) if (tnext%d && tgo%d) next_word%d;" % (i, i, i, i) if tree else
                "always @(posedge clk_t%d) if (tnext%d) next_word%d;" % (i, i, i))
        first = "#1 " if tree else ""
        wck = " .tclk(tclk%d)," % i if tree else ""
        gen.append("""  // Line {i}: PRBS{order} (x^{order} + x^{tap} + 1){latenote}.
  task next_word{i};
    begin
      for (i = 0; i < {w}; i = i + 1) begin
        tdata{i}[i] = lfsr{i}[{om1}] ^ lfsr{i}[{tm1}];
        lfsr{i} = {{lfsr{i}[{om2}:0], lfsr{i}[{om1}] ^ lfsr{i}[{tm1}]}};
      end
    end
  endtask
  initial {first}next_word{i};
  initial begin
    #({half} + ({fs})) ;
    {clock}
  end
  {take}
""".format(i=i, order=order, tap=tap, om1=order - 1, om2=order - 2, tm1=tap - 1, w=w, half=half,
           fs=fs, clock=clock, take=take, first=first, latenote=(", its data %+d fs from the others'" % fs) if fs else ""))
        if own_drv:
            decl.append("  wire d%d;" % i)
            tx.append("  %s_ser   u_ser%d (.clk(clk_t%d), .tdata(tdata%d), .tnext(tnext%d),%s .d(d%d));\n"
                      "  %s_drv%d u_drv%d (.d(d%d), .pad(pad_t%d));" % (n, i, i, i, i, wck, i, n, i, i, i, i))
        else:
            tx.append("  %s_tx   u_tx%d (.clk(clk_t%d), .tdata(tdata%d), .tnext(tnext%d),%s%s .pad(pad_t%d));"
                      % (n, i, i, i, i, wck, " .pw(pwtop)," if s.power else "", i))
    if s.power:
        # this testbench has no connection to turn the swing down: the drivers stay at the swing as designed
        decl.append("  wire [%d:0] pwtop = %d;" % (b["frame"]["pw"] - 1, s.power))
    for lane, line in enumerate(of_lane):
        order, tap, _ = prbs[line]
        decl.append("  reg [%d:0] chk%d = 0;\n  reg done%d = 1'b0;\n"
                    "  integer seen%d = 0, nerr%d = 0, ndub%d = 0, nones%d = 0;"
                    % (order - 1, lane, lane, lane, lane, lane, lane))
        code = "trim[%d:%d]" % ((lane + 1) * tbits - 1, lane * tbits)
        if track:
            # The codes the lane's timing loop goes over while its bits count.
            decl.append("  reg [%d:0] tlo%d = %d, thi%d = 0;" % (tbits - 1, lane, 2 ** tbits - 1, lane))
        watch = ("\n      if (%s < tlo%d) tlo%d = %s;\n      if (%s > thi%d) thi%d = %s;"
                 % (code, lane, lane, code, code, lane, lane, code)) if track else ""
        if fix:
            _repair_check(s, lane, order, tap, nzb, watch, decl, chk, tally)
            continue
        chk.append("""  always @(negedge bclk[{lane}]) if (init === 1'b0 && seen{lane} < `PGRIN_NSYM) begin
    seen{lane} = seen{lane} + 1;
    if (seen{lane} > `PGRIN_SETTLE) begin
      if (bitv[{lane}] !== (chk{lane}[{om1}] ^ chk{lane}[{tm1}])) nerr{lane} = nerr{lane} + 1;
      if (dub[{lane}] === 1'b1) ndub{lane} = ndub{lane} + 1;
      if (bitv[{lane}] === 1'b1) nones{lane} = nones{lane} + 1;{watch}
    end
    chk{lane} = {{chk{lane}[{om2}:0], bitv[{lane}]}};
    if (seen{lane} == `PGRIN_NSYM) done{lane} = 1'b1;
  end""".format(lane=lane, om1=order - 1, om2=order - 2, tm1=tap - 1,
                watch=watch))
        tally.append("""    $display("PGRIN lane=%0d bits=%0d errors=%0d dubious=%0d ones=%0d", {lane}, nbits, nerr{lane}, ndub{lane}, nones{lane});
    if (!(nerr{lane} == 0 && 3 * nones{lane} > nbits && 3 * nones{lane} < 2 * nbits)) bad = bad + 1;
    nerr = nerr + nerr{lane}; ndub = ndub + ndub{lane}; nones = nones + nones{lane};""".format(lane=lane))
    if trim:
        decl.append("  // %s\n"
                    "  reg train_r = 1'b0;\n  wire train;\n  assign train = train_r;\n"
                    "  wire [%d:0] trim;                           // their codes: %d is the middle"
                    % ("The lanes keep their own timing throughout (train stays high)." if track else
                       "The lanes find their own skew trims first (train), with the loops held.",
                       nl * tbits - 1, s.trim_steps))
        for lane in range(nl):
            code = "trim[%d:%d]" % ((lane + 1) * tbits - 1, lane * tbits)
            if track:
                tally.append('    $display("PGRIN lane=%%0d trim=%%0d lo=%%0d hi=%%0d", %d, %s, tlo%d, thi%d);'
                             % (lane, code, lane, lane))
            else:
                tally.append('    $display("PGRIN lane=%%0d trim=%%0d", %d, %s);' % (lane, code))
    ctl = "vgn" if track else "vph, vgn"
    tpads = ", ".join("pad_t%d" % i for i in range(lines))
    rpads = ", ".join("pad_r%d" % i for i in range(lines))
    chan_ports = ", ".join([".a%d(pad_t%d)" % (i, i) for i in range(lines)]
                           + [".b%d(pad_r%d)" % (i, i) for i in range(lines)])
    rx_pads = ", ".join(".pad%d(pad_%s%d)" % (lane, "n" if fix else "r", lane if fix else line)
                        for lane, line in enumerate(of_lane))
    if fix:
        # Each lane's line goes to the receiver through the noise source.
        rpads += ", " + ", ".join("pad_n%d" % lane for lane in range(nl))
        tx.append("\n".join("  %s_nz   u_nz%d (.a(pad_r%d), .b(pad_n%d), %s);" % (
            n, lane, line, lane, ", ".join(".n%d(nz%d[%d])" % (i, lane, i) for i in range(nzb)))
            for lane, line in enumerate(of_lane)))
    return _header(design, (n + "_tb", "module testbench"), "Testbench") + """`timescale 1fs/1fs

// {lines} PRBS stream{pl} through the channel and the {nl}-lane {n}_rx, each lane
// checked against itself.  Plusargs are not used: the defines below set the run.
//   PGRIN_SKEW_FS   receiver clock offset from the transmitters', fs
//   PGRIN_COARSE    receiver coarse tick (the generator's value by default)
//   PGRIN_NSYM      symbols to send
//   PGRIN_SETTLE    symbols before errors count
//   PGRIN_HOLD      defined: the alignment loops stay where they start
{trainhelp}{fixhelp}// Each lane's bits are taken on its own clock (bclk[i]) and the run ends
// when every lane has given PGRIN_NSYM of them.
`ifndef PGRIN_SKEW_FS
 `define PGRIN_SKEW_FS 0
`endif
`ifndef PGRIN_COARSE
 `define PGRIN_COARSE {coarse}
`endif
`ifndef PGRIN_NSYM
 `define PGRIN_NSYM 600
`endif
`ifndef PGRIN_SETTLE
 `define PGRIN_SETTLE 100
`endif
{traindef}{fixdef}
module {n}_tb;
  reg clk_rx = 1'b0, init_r = 1'b1, sync_en = 1'b0;
  wire init;
  assign init = init_r;                       // a wire: it goes to several analog blocks
{decl}
  wire [{nm1}:0] bitv, bclk, dub, rvalid;
  wire [{bm1}:0] rdata, rdub;
{fix_decl}  wire [7:0] coarse = `PGRIN_COARSE;
`ifdef __VAMS_ENABLE__
  electrical {tpads}, {rpads}, {ctl};
`else
  wire {tpads}, {rpads}, {ctl};
`endif
  integer i;
  integer nbits = 0, nerr = 0, ndub = 0, nones = 0, bad = 0;
  wire all_done = {all_done};

{tx}
  {n}_chan u_chan ({chan_ports});
  {n}_rx   u_rx   ({rx_pads}, .clk(clk_rx), .init(init), .sync_en(sync_en), .coarse(coarse),{trim_conn}
      .bitv(bitv), .bclk(bclk), .dub(dub), .rdata(rdata), .rdub(rdub), .rvalid(rvalid),{fix_conn}
      {ctl_conn});

{gen}
  initial begin
    #({half} + `PGRIN_SKEW_FS) ;
    forever begin clk_rx = 1'b1; #({half}) clk_rx = 1'b0; #({ui} - {half}{drift}) ; end
  end
  initial begin
{trainseq}    #(6 * {ui}) init_r = 1'b0;
`ifndef PGRIN_HOLD
    #(6 * {ui}) sync_en = 1'b1;
`endif
  end
  // A receiver that has stopped producing bits must not hold the run open.
  initial begin
    // (symbol by symbol: the whole time as one product is more than 32 bits hold for a slow link)
    repeat (`PGRIN_NSYM + {trainsym} + 40) #({ui}) ;
    $display("PGRIN TIMEOUT after %0d of %0d symbols", seen0, `PGRIN_NSYM);
    $display("PGRIN FAIL");
    $finish;
  end

  // Each stream checks itself: a bit is the XOR of two earlier ones.  A stuck
  // output satisfies that too, so the ones must be about half the bits.
{chk}
  always @(posedge all_done) begin
    nbits = `PGRIN_NSYM - `PGRIN_SETTLE;
{tally}
    $display("PGRIN bits=%0d errors=%0d dubious=%0d ones=%0d", {nl} * nbits, nerr, ndub, nones);
    if (bad == 0 && nbits > 0) $display("PGRIN PASS");
    else $display("PGRIN FAIL");
    $finish;
  end
endmodule
""".format(n=n, nl=nl, lines=lines, pl="" if lines == 1 else "s", coarse=b["tgen"]["coarse"],
           decl="\n".join(decl), nm1=nl - 1, bm1=nl * w - 1, tpads=tpads, rpads=rpads,
           tx="\n".join(tx), chan_ports=chan_ports, rx_pads=rx_pads, gen="\n".join(gen),
           half=half, ui=ui, chk="\n".join(chk), tally="\n".join(tally),
           all_done=" & ".join("done%d" % i for i in range(nl)),
           trim_conn=" .train(train), .trim(trim)," if trim else "",
           fix_conn="\n      .fdata(fdata), .fvalid(fvalid), .fixed(fixed), .flock(flock)," if fix else "",
           fix_decl=("  wire [%d:0] fdata;\n  wire [%d:0] fvalid, fixed, flock;\n" % (nl * nd - 1, nl - 1)
                     if fix else ""),
           fixhelp=("//   PGRIN_NOISE     noise put on each lane's line once the settling is over: counts of\n"
                    "//                   %s V for each step of a number that is the sum of %d coin\n"
                    "//                   tosses less %d, new every symbol (0: none)\n"
                    "// The streams carry a parity bit after every %d bits (%s_ser), and what is\n"
                    "// checked is the data the lanes give after their repair (fdata): a reference\n"
                    "// finds the stream in it and then runs on its own.  The bits as decided are\n"
                    "// checked against the same reference, to count what the repair had to do.\n"
                    % (num(b["repair"]["nz_lsb"]), _NOISE_BITS, _NOISE_BITS // 2, nd, n) if fix else ""),
           fixdef="`ifndef PGRIN_NOISE\n `define PGRIN_NOISE 0\n`endif\n" if fix else "",
           ctl=ctl, ctl_conn=".vgn(vgn)" if track else ".vph(vph), .vgn(vgn)",
           drift=" + `PGRIN_DRIFT_FS" if track else "",
           trainhelp=("//   PGRIN_DRIFT_FS  fs the receiver's clock period is longer than the transmitters':\n"
                      "//                   its clock goes later all the time, and the lanes must follow\n"
                      if track else
                      "//   PGRIN_TRAIN     symbols the lanes train their trims for before the loops run\n"
                      if trim else ""),
           traindef=("`ifndef PGRIN_DRIFT_FS\n `define PGRIN_DRIFT_FS 0\n`endif\n" if track else
                     "`ifndef PGRIN_TRAIN\n `define PGRIN_TRAIN %d\n`endif\n" % s.trim_train if trim else ""),
           trainseq=("    #(6 * %d) train_r = 1'b1;\n" % ui if track else
                     "    #(6 * %d) train_r = 1'b1;\n    #(`PGRIN_TRAIN * %d) train_r = 1'b0;\n" % (ui, ui)
                     if trim else ""),
           trainsym="`PGRIN_TRAIN" if trim and not track else "0")


def _repair_blocks(design, out):
    """The blocks of the repair: a lane's keeper of the least margin, its
    repair logic, and the noise the testbench puts on a lane's line."""
    s, b = design.spec, design.blocks
    n, rp = s.name, b["repair"]
    cs = design.contexts
    nd, nb = s.repair, s.block
    ports = sum((["p%d" % c, "n%d" % c, "t%d" % c, "low%d" % c] for c in cs), [])
    out[n + "_wm.vams"] = _header(design, (n + "_wm", "keeper of a block's least margin"), "Analog") + _ANALOG_TOP + """\
// A decision's margin is how far apart its two matchers read (p and n).  This
// holds the least margin of the block so far, and says for each pair of
// matchers whether its margin now is under that (low).  The lane's repair
// logic ({n}_fix) looks at low when a bit is decided; if the bit is the least
// sure so far it has the margin kept (t) and notes the bit's place.
module {n}_wm ({ports});
  input {ins};
  output {outs};
  electrical {ports};
  electrical h;                               // the least margin so far
  parameter real vdd   = {vdd};
  parameter real c_h   = {ch} from (0:inf);
  parameter real g_s   = {gs} from (0:inf);
  parameter real v_lin = {vlin} from (0:inf); // input range of the comparison
  parameter real v_min = 1.0e-4 from (0:inf); // rounds the magnitude where it is nothing
  parameter real g_lk  = 1.0e-9 from (0:inf); // leak: defines the node at DC
  real {mdecl};
  analog begin
{meqs}
    I(h) <+ ddt(c_h * V(h)) + g_lk * V(h)
{takes};
{lows}
  end
endmodule
""".format(n=n, ports=", ".join(ports),
           ins=", ".join(p for p in ports if not p.startswith("low")),
           outs=", ".join(p for p in ports if p.startswith("low")),
           vdd=num(s.vdd), ch=num(rp["c_h"]), gs=num(rp["g_s"]), vlin=num(rp["v_lin"]),
           mdecl=", ".join("m%d" % c for c in cs),
           meqs="\n".join("    m%d = sqrt((V(p%d) - V(n%d)) * (V(p%d) - V(n%d)) + v_min * v_min);" % (c, c, c, c, c)
                          for c in cs),
           takes="\n".join("              + g_s * `PGRIN_S(t%d) * (V(h) - m%d)" % (c, c) for c in cs),
           lows="\n".join("    V(low%d) <+ 0.5 * vdd * (1.0 + tanh((V(h) - m%d) / v_lin));" % (c, c) for c in cs))

    hist = s.history
    out[n + "_fix.v"] = _header(design, (n + "_fix", "repair of a block's least certain bit"), "Digital") + """`timescale 1fs/1fs

// A block is {nd} bits of data and one of parity ({n}_ser sends it): an even
// number of ones.  As a block goes by, this notes which of its bits was
// decided with the least margin: the keeper ({n}_wm) says when a bit's margin
// is under the least so far (low), the margin is then kept (take) and the
// place marked in a map of the block, one bit of it set.  At the end of the
// block, if the parity fails, the block is XORed with the map: the least
// certain bit is flipped.  The {nd} bits of data come out on fdata, the first
// received in bit 0, with fvalid high for one symbol; fixed says a bit was
// flipped.{histnote}
//
// Where the blocks begin is found from the parity itself.  Every place a
// block could end is tried at once: a place is dropped when the {nb} bits up to
// it have odd parity, and when one place is left and has held for {lock} blocks
// the blocks are found (flock).  They count as lost again when {lose} of the last
// 16 failed their parity, which a link that works does not come near.
module {n}_fix (smp, c, low, take, fdata, fvalid, fixed, flock);
  input smp;
  input [{cm1}:0] c, low;
  output [{cm1}:0] take;
  output [{dm1}:0] fdata;
  output fvalid, fixed, flock;
  parameter integer NDATA = {nd};             // data bits of a block
  parameter integer LOCK  = {lock};
  parameter integer LOSE  = {lose};
  parameter integer TSTB  = {tstb};           // fs, width of the strobe that keeps a margin
  reg [{nd}:0] sr = 0, map = 0, alive = {{{nb}{{1'b1}}}};
  reg [{dm1}:0] fdata_r = 0;
  reg [15:0] bad = 0;
  reg [{cm1}:0] take_r = 0;
  reg fvalid_r = 1'b0, fixed_r = 1'b0, lock_r = 1'b0;
  reg prev = 1'b0, spar = 1'b0, b, l, ctx;
  integer j = 0, k = 0, cnt = {nb}, age = 0, seen = 0, nbad, i;
  assign take = take_r;
  assign fdata = fdata_r;
  assign fvalid = fvalid_r;
  assign fixed = fixed_r;
  assign flock = lock_r;
  always @(posedge smp) begin
    ctx = {ctxsel};
    b = {bsel};
    l = {lsel};
    prev = b;
    fvalid_r <= 1'b0;
    fixed_r <= 1'b0;
    // The last {nb} bits, the oldest in bit 0, and their parity.
    spar = spar ^ b ^ sr[0];
    sr = {{b, sr[{nd}:1]}};
    if (lock_r) begin
      if (j == 0 || l) begin
        map = 0;
        map[j] = 1'b1;
        {takeset}
      end
      if (j == NDATA) begin
        if (spar) fdata_r <= sr[{dm1}:0] ^ map[{dm1}:0];
        else fdata_r <= sr[{dm1}:0];
        fvalid_r <= 1'b1;
        fixed_r <= spar;
        bad = {{bad[14:0], spar}};
        nbad = 0;
        for (i = 0; i < 16; i = i + 1) nbad = nbad + bad[i];
        if (nbad >= LOSE) begin
          lock_r <= 1'b0;
          alive = {{{nb}{{1'b1}}}}; cnt = {nb}; age = 0; k = 0;
        end
        j = 0;
      end else
        j = j + 1;
    end else begin
      if (seen <= NDATA) seen = seen + 1;
      if (seen > NDATA) begin
        if (alive[k] && spar) begin
          alive[k] = 1'b0; cnt = cnt - 1;
        end
        if (cnt == 0) begin
          alive = {{{nb}{{1'b1}}}}; cnt = {nb}; age = 0;
        end else if (cnt == 1 && alive[k] && age >= LOCK) begin
          lock_r <= 1'b1; j = 0; bad = 0;
        end
        if (k == NDATA) age = age + 1;
      end
      k = (k == NDATA) ? 0 : k + 1;
    end
    #(TSTB) take_r = 0;
  end
endmodule
""".format(n=n, nd=nd, nb=nb, dm1=nd - 1, cm1=len(cs) - 1, lock=rp["lock"], lose=rp["lose"],
           tstb=_fs(0.75 * design.tick),
           histnote=("  The bit is decided here as {n}_des decides it: by the\n"
                     "// comparator of the pair of matchers the bit before selects.").format(n=n) if hist else "",
           ctxsel="prev" if hist else "1'b0",
           bsel="ctx ? c[1] : c[0]" if hist else "c[0]",
           lsel="ctx ? low[1] : low[0]" if hist else "low[0]",
           takeset="if (ctx) take_r[1] = 1'b1; else take_r[0] = 1'b1;" if hist else "take_r[0] = 1'b1;")

    bits = rp["nz_bits"]
    pins = ["n%d" % i for i in range(bits)]
    out[n + "_nz.vams"] = _header(design, (n + "_nz", "noise on a lane's line"), "Analog (testbench)") + _ANALOG_TOP + """\
// Puts the testbench's noise on a lane's line: b follows a, the line at the
// receiver, with {lsb} V for each count of the {bits}-bit number n above {mid}.  It
// is not part of the IP.  The behavioral blocks have no noise of their own,
// and a repair has nothing to do without some.
module {n}_nz (a, b, {pins});
  inout a, b;
  input {pins};
  electrical a, b, {pins};
  parameter real vdd = {vdd};
  parameter real lsb = {lsb};
  analog begin
    V(b, a) <+ lsb * ({sum}
                      - {mid}.0);
  end
endmodule
""".format(n=n, bits=bits, mid=2 ** (bits - 1), pins=", ".join(pins), vdd=num(s.vdd), lsb=num(rp["nz_lsb"]),
           sum="\n                      + ".join("%d.0 * `PGRIN_S(n%d)" % (2 ** i, i) for i in range(bits)))


def _repair_check(s, lane, order, tap, nzb, watch, decl, chk, tally):
    """A lane's part of the testbench when the lanes repair: its noise, and the
    check of the data it gives after repair and of its bits as decided."""
    nd = s.repair
    decl.append(
        "  reg [%d:0] raw%d = 0;                         // the last %d bits as decided\n"
        "  integer syn%d = 0, nblk%d = 0, ndat%d = 0, nraw%d = 0, nrep%d = 0, cj%d;\n"
        "  reg ce%d, cx%d, cy%d;\n"
        "  reg [30:0] nlf%d = 31'h%08x;                  // the lane's noise: x^31 + x^28 + 1\n"
        "  reg [%d:0] nzr%d = %d;\n  wire [%d:0] nz%d;\n  assign nz%d = nzr%d;\n"
        "  integer nsum%d, nj%d;"
        % (nd, lane, s.block, lane, lane, lane, lane, lane, lane, lane, lane, lane,
           lane, (0x2C0FFEE1 + 0x01234567 * lane) % 0x7FFFFFFF or 1,
           nzb - 1, lane, 2 ** (nzb - 1), nzb - 1, lane, lane, lane, lane, lane))
    chk.append("""  always @(negedge bclk[{lane}]) if (init === 1'b0 && seen{lane} < `PGRIN_NSYM) begin
    seen{lane} = seen{lane} + 1;
    raw{lane} = {{bitv[{lane}], raw{lane}[{nd}:1]}};
    if (seen{lane} > `PGRIN_SETTLE) begin
      if (dub[{lane}] === 1'b1) ndub{lane} = ndub{lane} + 1;
      if (bitv[{lane}] === 1'b1) nones{lane} = nones{lane} + 1;{watch}
    end
    if (fvalid[{lane}] === 1'b1) begin
      // A block: its data after repair (cx) and as decided (cy), bit by bit
      // against what the stream gives next (ce).
      for (cj{lane} = 0; cj{lane} < {nd}; cj{lane} = cj{lane} + 1) begin
        cx{lane} = fdata[{base} + cj{lane}];
        cy{lane} = raw{lane}[cj{lane}];
        ce{lane} = chk{lane}[{om1}] ^ chk{lane}[{tm1}];
        if (syn{lane} < {need}) begin
          // Finding the stream: the reference follows the data.
          if (cx{lane} === ce{lane}) syn{lane} = syn{lane} + 1; else syn{lane} = 0;
          chk{lane} = {{chk{lane}[{om2}:0], cx{lane}}};
        end else begin
          if (seen{lane} > `PGRIN_SETTLE) begin
            ndat{lane} = ndat{lane} + 1;
            if (cx{lane} !== ce{lane}) nerr{lane} = nerr{lane} + 1;
            if (cy{lane} !== ce{lane}) nraw{lane} = nraw{lane} + 1;
          end
          chk{lane} = {{chk{lane}[{om2}:0], ce{lane}}};
        end
      end
      if (seen{lane} > `PGRIN_SETTLE && syn{lane} >= {need}) begin
        nblk{lane} = nblk{lane} + 1;
        if (fixed[{lane}] === 1'b1) nrep{lane} = nrep{lane} + 1;
      end
    end
    if (seen{lane} == `PGRIN_NSYM) done{lane} = 1'b1;
  end
  // The lane's noise: new while its integrators are being reset.
  always @(negedge bclk[{lane}]) begin
    nsum{lane} = 0;
    for (nj{lane} = 0; nj{lane} < {tosses}; nj{lane} = nj{lane} + 1) begin
      nsum{lane} = nsum{lane} + (nlf{lane}[30] ^ nlf{lane}[27]);
      nlf{lane} = {{nlf{lane}[29:0], nlf{lane}[30] ^ nlf{lane}[27]}};
    end
    if (seen{lane} >= `PGRIN_SETTLE) nzr{lane} <= {mid} + (nsum{lane} - {half}) * `PGRIN_NOISE;
    else nzr{lane} <= {mid};
  end""".format(lane=lane, nd=nd, base=lane * nd, om1=order - 1, om2=order - 2, tm1=tap - 1,
                need=2 * order, watch=watch, tosses=_NOISE_BITS, half=_NOISE_BITS // 2, mid=2 ** (nzb - 1)))
    tally.append("""    $display("PGRIN lane=%0d bits=%0d errors=%0d dubious=%0d ones=%0d", {lane}, nbits, nerr{lane}, ndub{lane}, nones{lane});
    $display("PGRIN lane=%0d blocks=%0d data=%0d raw=%0d repairs=%0d found=%0d", {lane}, nblk{lane}, ndat{lane}, nraw{lane}, nrep{lane}, flock[{lane}]);
    if (!(nerr{lane} == 0 && nblk{lane} > 0 && 3 * nones{lane} > nbits && 3 * nones{lane} < 2 * nbits)) bad = bad + 1;
    nerr = nerr + nerr{lane}; ndub = ndub + ndub{lane}; nones = nones + nones{lane};""".format(lane=lane))
