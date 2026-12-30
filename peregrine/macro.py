# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""A transceiver as a hard macro: the six views a chip is built with.

`pgrin macro DIR` writes, for the link of a generated IP, what stands for one
end of it in a chip's flow:

  NAME.lef      the abstract: size, pins, and what a router may not use.  All
                of the macro is closed on Metal1 to TopMetal1: its supply
                pins, on TopMetal1, are reached from above.  TopMetal2 is
                open over the circuits, for the chip's power straps, and
                closed round each inductor with a margin: there every layer
                is closed, so that nothing is routed and no strap crosses.
  NAME.lib      Liberty: the pins' capacitances and the timing of the
                parallel side against its two clocks.
  NAME_bb.v     the black box.
  NAME.sv       a model of what the macro does at its pins.
  NAME.gds      the frame: outline, pins, and no-fill shapes on every layer
                that is filled over each inductor and its margin.
  NAME.cdl      the subcircuit's pins.

and NAME.json, which says what is in them and what is not.

What they are today is the macro's outside.  The circuits of a whole
transceiver do not exist yet (pgrin has a lane's serializer, driver,
integrators, comparators, deserializer and timing generator as layouts, and
nothing of its clocks, its timing loops or its expected waveforms), so the
size is an allowance,
the Liberty timing is an assumption and not a characterisation, the GDS has
no circuit in it and the CDL no devices.  NAME.json says so, and so does
each file in its head.  They are enough to floorplan a chip round the macro
and to simulate what stands round it.

The pins are those of a link with a parallel interface and a training
handshake:

  ref_clk       the word clock, the bit rate divided by the word
  rst_n
  tx_data[]     on ref_clk; bit 0 goes first
  rx_data[]     on rx_clk; begins at any bit of the other end's word
  rx_clk        the other end's clock, recovered, a word long
  lock          the receiver has the other end's bits
  train_req     the other end is sending the training pattern: adapt
  train_busy    adapting; rx_data means nothing
  pad_p, pad_n  the pair (both directions on it: --bidir), or tx_p, tx_n,
                rx_p, rx_n
  VDD, VSS
"""
import json
import os
import struct

from . import __version__

NM = 1000                                  # nanometres in a micrometre
ROUTING = ("Metal1", "Metal2", "Metal3", "Metal4", "Metal5", "TopMetal1", "TopMetal2")
LOWER = ROUTING[:6]                        # closed over all of the macro
# GDS layer numbers of IHP SG13G2 (libs.tech/klayout/tech/sg13g2.lyp): drawing is
# datatype 0, pin 2, no-fill 23, text 25
GDS_LAYER = {"Activ": 1, "GatPoly": 5, "Metal1": 8, "Metal2": 10, "Metal3": 30, "Metal4": 50, "Metal5": 67,
             "TopMetal1": 126, "TopMetal2": 134}
FILLED = ("Activ", "GatPoly") + ROUTING     # the layers a fill is put on
BOUNDARY = (189, 4)

# What the Liberty file assumes of the parallel side, ns and pF.  Not
# characterised: a flip-flop of the standard cells behind each data pin, with
# room for the macro's own clock wiring.
ASSUMED = dict(setup=1.0, hold=0.5, clk_to_q=(0.5, 2.0), cap_in=0.010, cap_clk=0.020, max_load=0.20)

MISSING = ("the clock multiplier from the reference to the bit clock",
           "the delay and the alignment loops, and what turns the timing generator's window to where the data is",
           "the generators of the expected waveforms",
           "the references and the bias",
           "what calibrates the comparators",
           "for both directions on one pair: the expected waveforms' second set of levels, for the macro's own drive",
           "the wiring between the blocks, the pads and their protection")


class Plan:
    """Where things are in the macro, nm.  The circuits have a rectangle at the
    left; each inductor has a square to its right, the coil with its margin.
    The macro is as high as the circuits' rectangle is given, or as an
    inductor with its margin, or as the pins of its parallel side need at
    their pitch (a word of 32 bits has 70 of them: 0.3 mm), whichever is most."""

    PIN_PITCH, PIN_EDGE = 4200, 4000        # between the parallel side's pins; from the first and last to a corner

    def __init__(self, name, word=8, bidir=True, core=(300.0, 200.0), inductors=(), keepout=40.0):
        self.name, self.word, self.bidir = name, int(word), bool(bidir)
        self.keepout = int(round(keepout * NM))
        cw, ch = (int(round(v * NM)) for v in core)
        sizes = [int(round(d * NM)) for d in inductors]
        pins = self.PIN_PITCH * (len(self._signals()) - 1) + 2 * self.PIN_EDGE
        self.h = max([ch, -(-pins // 1000) * 1000] + [d + 2 * self.keepout for d in sizes])
        self.core = (0, 0, cw, self.h)
        self.coils, self.zones = [], []
        x = cw
        for d in sizes:
            side = d + 2 * self.keepout
            y = (self.h - side) // 2
            self.zones.append((x, y, x + side, y + side))            # nothing may be here
            self.coils.append((x + self.keepout, y + self.keepout, x + self.keepout + d, y + self.keepout + d))
            x += side
        self.w = x
        # the zones as LEF closes them: to the macro's edge where a zone is not the full height, a
        # strip above and below is left to the circuits' allowance and is closed on the lower layers only
        self.pins = self._pins()

    def _signals(self):
        return ["ref_clk", "rst_n"] + ["tx_data[%d]" % i for i in range(self.word)] + \
               ["rx_data[%d]" % i for i in range(self.word)] + ["rx_clk", "lock", "train_req", "train_busy"]

    def _pins(self):
        """[(name, direction, use, layer, (x0, y0, x1, y1))], in the order of the port list."""
        pins = []
        sig = self._signals()
        outs = {"rx_clk", "lock", "train_busy"}
        pitch, depth, wide = self.PIN_PITCH, 1000, 420
        y0 = (self.h - pitch * (len(sig) - 1)) // 2
        for i, n in enumerate(sig):
            y = y0 + i * pitch
            out = n in outs or n.startswith("rx_data")
            use = "CLOCK" if n in ("ref_clk", "rx_clk") else "SIGNAL"
            pins.append((n, "OUTPUT" if out else "INPUT", use, "Metal3", (0, y - wide // 2, depth, y + wide // 2)))
        pads = ("pad_p", "pad_n") if self.bidir else ("tx_p", "tx_n", "rx_p", "rx_n")
        side, gap = 30000, 20000
        cw = self.core[2]
        x0 = (cw - len(pads) * side - (len(pads) - 1) * gap) // 2
        if x0 <= 20000:
            raise ValueError("the circuits' part is too narrow for the pads: %.0f um at least" % (
                (len(pads) * side + (len(pads) - 1) * gap + 2 * 20000) / float(NM) + 1))
        for i, n in enumerate(pads):
            x = x0 + i * (side + gap)
            pins.append((n, "INOUT", "ANALOG", "TopMetal2", (x, 0, x + side, side)))
        # supplies: stripes on TopMetal1 over the circuits, clear of the pads and of every zone
        sw = 10000
        for n, use, y in (("VDD", "POWER", self.h - 30000), ("VSS", "GROUND", self.h - 50000),
                          ("VDD", "POWER", 60000), ("VSS", "GROUND", 80000)):
            pins.append((n, "INOUT", use, "TopMetal1", (5000, y, cw - 5000, y + sw)))
        return pins

    def ports(self):
        seen, out = set(), []
        for n, direction, use, layer, box in self.pins:
            if n not in seen:
                seen.add(n)
                out.append((n, direction, use))
        return out

    def signal_ports(self):
        return [(n, d) for n, d, use in self.ports() if use not in ("POWER", "GROUND")]


def um(v):
    return "%.3f" % (v / float(NM))


def head(plan, what, comment):
    return [comment + " %s: %s of the transceiver macro.  Written by pgrin %s." % (plan.name, what, __version__),
            comment + " The macro's circuits do not exist yet: this is its outside (see %s.json)." % plan.name]


# ----------------------------------------------------------------------- LEF

def lef(plan):
    out = head(plan, "the abstract", "#") + [
        "VERSION 5.7 ;", 'BUSBITCHARS "[]" ;', 'DIVIDERCHAR "/" ;', "",
        "MACRO %s" % plan.name, "  CLASS BLOCK ;", "  ORIGIN 0 0 ;", "  FOREIGN %s 0 0 ;" % plan.name,
        "  SIZE %s BY %s ;" % (um(plan.w), um(plan.h)), "  SYMMETRY X Y ;"]
    done = set()
    for n, direction, use, layer, box in plan.pins:
        if n in done:
            continue
        done.add(n)
        out += ["  PIN %s" % n, "    DIRECTION %s ;" % direction, "    USE %s ;" % use]
        for n2, d2, u2, l2, b2 in plan.pins:
            if n2 == n:
                out += ["    PORT", "      LAYER %s ;" % l2, "        RECT %s %s %s %s ;" % tuple(um(v) for v in b2),
                        "    END"]
        out.append("  END %s" % n)
    out.append("  OBS")
    for layer in LOWER:                     # the macro's own wiring: all of it
        out += ["    LAYER %s ;" % layer, "      RECT 0.000 0.000 %s %s ;" % (um(plan.w), um(plan.h))]
    if plan.zones:                          # and nothing at all over an inductor and its margin
        out.append("    LAYER TopMetal2 ;")
        for z in plan.zones:
            out.append("      RECT %s %s %s %s ;" % tuple(um(v) for v in z))
    out += ["  END", "END %s" % plan.name, "", "END LIBRARY", ""]
    return "\n".join(out)


# ------------------------------------------------------------------- Liberty

def liberty(plan, ref_mhz):
    a = ASSUMED
    period = 1e3 / ref_mhz
    area = plan.w * plan.h / float(NM * NM)

    def table(v):
        return 'values ("%.3f, %.3f", "%.3f, %.3f");' % (v, v, v, v)

    def constraint(kind, v):
        return ["        timing () {", '          related_pin : "ref_clk";', "          timing_type : %s;" % kind,
                "          rise_constraint (c2) { %s }" % table(v), "          fall_constraint (c2) { %s }" % table(v),
                "        }"]

    def delay(related, edge, lo, hi):
        return ["        timing () {", '          related_pin : "%s";' % related, "          timing_type : %s;" % edge,
                "          cell_rise (d2) { %s }" % table(hi), "          cell_fall (d2) { %s }" % table(hi),
                "          rise_transition (d2) { %s }" % table(0.2), "          fall_transition (d2) { %s }" % table(0.2),
                "        }"]

    out = ["/* %s */" % line[2:] for line in head(plan, "Liberty", "//")] + [
        "/* Not characterised: set-up %.1f ns, hold %.1f ns, clock to output %.1f ns are assumed. */" % (
            a["setup"], a["hold"], a["clk_to_q"][1]),
        "library (%s_typ_1p20V_25C) {" % plan.name,
        "  delay_model : table_lookup;", '  time_unit : "1ns";', '  voltage_unit : "1V";', '  current_unit : "1mA";',
        '  capacitive_load_unit (1, pf);', '  pulling_resistance_unit : "1kohm";', '  leakage_power_unit : "1nW";',
        "  nom_process : 1.0;", "  nom_temperature : 25.0;", "  nom_voltage : 1.2;",
        "  input_threshold_pct_rise : 50;", "  input_threshold_pct_fall : 50;",
        "  output_threshold_pct_rise : 50;", "  output_threshold_pct_fall : 50;",
        "  slew_lower_threshold_pct_rise : 20;", "  slew_upper_threshold_pct_rise : 80;",
        "  slew_lower_threshold_pct_fall : 20;", "  slew_upper_threshold_pct_fall : 80;",
        "  default_max_transition : 2.5;", "  voltage_map (VDD, 1.2);", "  voltage_map (VSS, 0.0);",
        "  operating_conditions (typ) { process : 1.0; temperature : 25.0; voltage : 1.2; }",
        "  default_operating_conditions : typ;",
        "  lu_table_template (c2) { variable_1 : related_pin_transition; variable_2 : constrained_pin_transition;",
        '    index_1 ("0.05, 1.0"); index_2 ("0.05, 1.0"); }',
        "  lu_table_template (d2) { variable_1 : input_net_transition; variable_2 : total_output_net_capacitance;",
        '    index_1 ("0.05, 1.0"); index_2 ("0.005, %.3f"); }' % a["max_load"],
        "  type (word) { base_type : array; data_type : bit; bit_width : %d; bit_from : %d; bit_to : 0; downto : true; }" % (
            plan.word, plan.word - 1),
        "  cell (%s) {" % plan.name, "    area : %.1f;" % area, "    is_macro_cell : true;", "    dont_touch : true;",
        "    dont_use : true;", "    interface_timing : true;",
        '    pg_pin (VDD) { voltage_name : VDD; pg_type : primary_power; }',
        '    pg_pin (VSS) { voltage_name : VSS; pg_type : primary_ground; }',
        "    pin (ref_clk) { direction : input; clock : true; capacitance : %.3f; related_power_pin : VDD;" % a["cap_clk"],
        "      related_ground_pin : VSS; min_period : %.1f; }" % (0.5 * period),
        "    pin (rst_n) { direction : input; capacitance : %.3f; related_power_pin : VDD; related_ground_pin : VSS; }" % a["cap_in"],
        "    pin (train_req) { direction : input; capacitance : %.3f; related_power_pin : VDD; related_ground_pin : VSS; }" % a["cap_in"],
        "    bus (tx_data) {", "      bus_type : word; direction : input; capacitance : %.3f;" % a["cap_in"],
        "      related_power_pin : VDD; related_ground_pin : VSS;"]
    for i in range(plan.word):
        out.append("      pin (tx_data[%d]) {" % i)
        out += constraint("setup_rising", a["setup"]) + constraint("hold_rising", a["hold"])
        out.append("      }")
    out += ["    }",
            # the recovered clock is an output and a clock: its data are timed against it
            "    pin (rx_clk) { direction : output; clock : true; max_capacitance : %.3f; related_power_pin : VDD;" % a["max_load"],
            "      related_ground_pin : VSS; }",
            "    bus (rx_data) {", "      bus_type : word; direction : output; max_capacitance : %.3f;" % a["max_load"],
            "      related_power_pin : VDD; related_ground_pin : VSS;"]
    for i in range(plan.word):
        out.append("      pin (rx_data[%d]) {" % i)
        out += delay("rx_clk", "falling_edge", *a["clk_to_q"])
        out.append("      }")
    out.append("    }")
    for n in ("lock", "train_busy"):
        out.append("    pin (%s) { direction : output; max_capacitance : %.3f; related_power_pin : VDD; "
                   "related_ground_pin : VSS; }" % (n, a["max_load"]))
    for n, d, use in plan.ports():
        if use == "ANALOG":
            out.append("    pin (%s) { direction : inout; is_analog : true; related_power_pin : VDD; "
                       "related_ground_pin : VSS; }" % n)
    out += ["  }", "}", ""]
    return "\n".join(out)


# ------------------------------------------------------------------- Verilog

def _port_list(plan, power):
    lines = []
    for n, d in plan.signal_ports():
        if n.startswith("tx_data[") or n.startswith("rx_data["):
            if not n.endswith("[0]"):
                continue
            base = n[:n.index("[")]
            lines.append("    %s wire [%d:0] %s" % ("input " if d == "INPUT" else "output", plan.word - 1, base))
        else:
            lines.append("    %s wire       %s" % ({"INPUT": "input ", "OUTPUT": "output", "INOUT": "inout "}[d], n))
    return lines


def blackbox(plan):
    ports = _port_list(plan, True)
    return "\n".join(head(plan, "the black box", "//") + [
        "(* blackbox *)", "module %s (" % plan.name, "`ifdef USE_POWER_PINS",
        "    inout  wire       VDD,", "    inout  wire       VSS,", "`endif",
        ",\n".join(ports), ");", "endmodule", ""])


MODEL = r'''// %(name)s: a model of what the transceiver macro does at its pins.  Written by pgrin %(version)s.
//
// It is not the circuit: it says nothing of margins, noise or the echo of the
// macro's own transmitter.  It has the macro's pins and their timing, so
// that what stands round the macro can be simulated:
//
//   ref_clk     the word clock.  tx_data is taken on its rising edge and goes
//               out at %(word)d times that, bit 0 first.
//   the pair    %(pair_says)s
//   rx_clk      the other end's clock, recovered, divided by %(word)d.  rx_data
//               changes on its falling edge and is taken on its rising edge.
//               Its bits begin at any bit of the other end's word.
//   train_req   high while the other end sends the training pattern (1100):
//               the receiver adapts.  From reset it has to be held high
//               until lock comes.  Later, for a burst: train_busy is high
//               with it and for up to EXIT_WORDS words more, and rx_data
//               means nothing while train_busy is high.
//   lock        the receiver has the other end's bits.  It goes away when
//               the line stops changing or the bits stop making sense.
`timescale 1ns/1fs
module %(name)s #(
    parameter int  TRAIN_BITS = 2000,   // bits of training pattern before the first lock
    parameter int  LOSE_BITS  = 24,     // bit times without a change of level that lose lock
    parameter int  EXIT_WORDS = 2,      // words train_busy stays after train_req
    parameter real KP = 0.15,
    parameter real KI = 0.004,
    parameter real TX_LATE = -1.0       // ns from the reference's edge to a word's first bit; less than 0: this
                                        // end's own, made from its instance's name
) (
    input  wire       ref_clk,
    input  wire       rst_n,
    input  wire [%(msb)d:0] tx_data,
    output logic [%(msb)d:0] rx_data,
    output logic      rx_clk,
    output logic      lock,
    input  wire       train_req,
    output logic      train_busy,
%(pads)s
);
    localparam int  W = %(word)d;
    localparam real T_BIT = %(t_bit).6f;                  // ns, where the reference is as designed

    // ------------------------------------------------------------ transmit
    logic    txb, drv;
    realtime t_ref, t_word, t_own, t_late;
    logic [W-1:0] txw;
    // The bits leave the reference's edge a little late, each end by an amount of its own (up
    // to a quarter of a bit): TX_LATE, or one made from the instance's name.  Two real ends are
    // never at the very same instant, and here they must not be: on two wires that only say
    // "someone sends 0" and "someone sends 1", an end whose bit changes with this end's own, to
    // the same level, cannot be told from an end that sends nothing.
    initial begin
        string me;
        int unsigned h;
        txb = 0; drv = 0; t_ref = 0; t_word = W * T_BIT; t_own = -1;
        me = $sformatf("%%m");
        h = 0;
        for (int i = 0; i < me.len(); i++) h = (h * 31 + me[i]) %% 4093;
        t_late = (TX_LATE >= 0.0) ? TX_LATE : (1 + h) * T_BIT / 16384.0;
    end
    always @(posedge ref_clk) begin
        if (t_ref > 0 && ($realtime - t_ref) > 0.5 * W * T_BIT && ($realtime - t_ref) < 2.0 * W * T_BIT)
            t_word = $realtime - t_ref;
        t_ref = $realtime;
        drv = rst_n;
        txw = tx_data;
        #(t_late);
        for (int i = 0; i < W; i++) begin
            if (txb != txw[i]) begin t_own = $realtime; txb = txw[i]; end
            if (i < W - 1) #(t_word / W);
        end
    end
%(line)s
    logic far;
    initial far = 0;
    always @(far_now) far <= #0.00001 far_now;

    // ------------------------------------------------------------- receive
    realtime tb, t_nom, t_far, e, e_got, corr;
    logic    got;
    int      good, nbit, tcnt, busy_left;
    logic [W-1:0] sr;
    logic    bit_lock, trained;
    initial begin
        tb = T_BIT; t_nom = 0; t_far = 0; got = 0; good = 0; nbit = 0; tcnt = 0; busy_left = 0; corr = 0;
        sr = 0; bit_lock = 0; trained = 0; rx_clk = 0; rx_data = 0; lock = 0; train_busy = 0; e = 0; e_got = 0;
    end

    // A change of level that is not this end's own.  When this end's bit changes, it and the
    // two wires settle one after the other within the instant, and `far` follows a hundredth
    // of a picosecond later: what comes exactly then is this end's own doing.
    always @(far) if (%(not_own)s && rst_n) begin
        e = $realtime - t_nom;
        while (e > tb / 2.0) e = e - tb;
        while (e < -tb / 2.0) e = e + tb;
        e_got = e; got = 1; t_far = $realtime;
        if (e < tb / 4.0 && e > -tb / 4.0) begin if (good < 1000000) good++; end
        else good = 0;
    end

    // the training pattern, 1100, from any of its four bit positions
    wire is_train = (sr[3:0] == 4'h3) || (sr[3:0] == 4'h6) || (sr[3:0] == 4'hC) || (sr[3:0] == 4'h9);

    initial forever begin
        #(tb / 2.0);                                    // the middle of a bit
        sr = {far, sr[W-1:1]};
        nbit = (nbit + 1) %% W;
        if (!rst_n) begin
            good = 0; bit_lock = 0; trained = 0; tcnt = 0; lock = 0; train_busy = 0; busy_left = 0; tb = T_BIT;
        end else begin
            if ($realtime - t_far > LOSE_BITS * tb) begin good = 0; bit_lock = 0; end
            else if (good >= 64) bit_lock = 1;
            if (!bit_lock) begin trained = 0; tcnt = 0; end
            else if (train_req && is_train && !trained) begin
                tcnt++;
                if (tcnt >= TRAIN_BITS) trained = 1;
            end
            lock = bit_lock && trained;
        end
        if (nbit == 0) begin
            // a word is complete
            if (train_req) busy_left = EXIT_WORDS;
            else if (busy_left > 0) busy_left--;
            train_busy = rst_n && (train_req || busy_left > 0);
            rx_data = (train_busy && lock) ? '0 : sr;
            rx_clk = 0;
        end
        if (nbit == W / 2) rx_clk = 1;
        if (tb / 2.0 + corr > tb / 8.0) #(tb / 2.0 + corr); else #(tb / 8.0);
        t_nom = $realtime;                              // where a change of level is expected
        corr = 0;
        if (got) begin
            corr = KP * e_got;
            tb = tb + KI * e_got;
            if (tb > 1.01 * T_BIT) tb = 1.01 * T_BIT;
            if (tb < 0.99 * T_BIT) tb = 0.99 * T_BIT;
            got = 0;
        end
    end
endmodule
'''

LINE_BIDIR = r'''    // Both directions are on the one pair.  Here it has three states: p is low
    // while either end sends 0, n while either sends 1.
    assign pad_p = (drv && !txb) ? 1'b0 : 1'bz;
    assign pad_n = (drv &&  txb) ? 1'b0 : 1'bz;
    pullup (pad_p);
    pullup (pad_n);
    wire  far_now = (pad_p && !pad_n) ? 1'b1 : (!pad_p && pad_n) ? 1'b0 : !txb;'''

LINE_TWO = r'''    // one pair out, one pair in
    assign tx_p = drv ? txb : 1'bz;
    assign tx_n = drv ? !txb : 1'bz;
    wire  far_now = (rx_p === 1'b1) && (rx_n === 1'b0);'''


def model(plan, ref_mhz):
    bidir = plan.bidir
    pads = ("    inout  wire       pad_p,\n    inout  wire       pad_n" if bidir else
            "    output wire       tx_p,\n    output wire       tx_n,\n    input  wire       rx_p,\n    input  wire       rx_n")
    return MODEL % dict(
        name=plan.name, version=__version__, word=plan.word, msb=plan.word - 1, pads=pads,
        t_bit=1e3 / (ref_mhz * plan.word), line=LINE_BIDIR if bidir else LINE_TWO,
        not_own="(($realtime - t_own) > 0.000012 || ($realtime - t_own) < 0.000008)" if bidir else "1",
        pair_says=("pad_p, pad_n: both directions at once.  An end that knows what it sends\n"
                   "//               itself knows from the pair what the other sends.  The two wires say\n"
                   "//               less than a line does (see TX_LATE): each end's bits leave a little\n"
                   "//               after its reference's edge, by an amount of its own." if bidir else
                   "tx_p, tx_n out and rx_p, rx_n in."))


# ----------------------------------------------------------------------- CDL

def cdl(plan):
    names = [n for n, d in plan.signal_ports()] + ["VDD", "VSS"]
    return "\n".join(head(plan, "the netlist", "*") + [
        "* There are no devices in it: of a transceiver's circuits pgrin has, as layouts, a lane's serializer,",
        "* driver, integrators, comparators and deserializer, and they are not joined into a macro.",
        ".SUBCKT %s %s" % (plan.name, " ".join(names)), ".ENDS %s" % plan.name, ""])


# ----------------------------------------------------------------------- GDS

def _rec(kind, data=b""):
    if len(data) % 2:
        data += b"\0"
    return struct.pack(">HH", len(data) + 4, kind) + data


def _real8(v):
    e, m = 64, v
    while m >= 1:
        m /= 16.0
        e += 1
    while m < 1.0 / 16:
        m *= 16.0
        e -= 1
    return struct.pack(">B", e) + struct.pack(">Q", int(m * 2 ** 56))[1:]


def gds_shapes(plan):
    """([(layer, datatype, box)], [(layer, datatype, x, y, text)]) of the frame."""
    boxes = [(BOUNDARY[0], BOUNDARY[1], (0, 0, plan.w, plan.h))]
    texts = []
    for n, direction, use, layer, box in plan.pins:
        g = GDS_LAYER[layer]
        boxes += [(g, 0, box), (g, 2, box)]
        texts.append((g, 25, (box[0] + box[2]) // 2, (box[1] + box[3]) // 2, n))
    for z in plan.zones:
        for layer in FILLED:
            boxes.append((GDS_LAYER[layer], 23, z))
    return boxes, texts


def gds(plan):
    boxes, texts = gds_shapes(plan)
    stamp = struct.pack(">12H", *([2026, 1, 1, 0, 0, 0] * 2))
    out = [_rec(0x0002, struct.pack(">H", 600)), _rec(0x0102, stamp), _rec(0x0206, b"pgrin"),
           _rec(0x0305, _real8(1e-3) + _real8(1e-9)), _rec(0x0502, stamp), _rec(0x0606, plan.name.encode())]
    for layer, dt, (x0, y0, x1, y1) in boxes:
        out += [_rec(0x0800), _rec(0x0D02, struct.pack(">H", layer)), _rec(0x0E02, struct.pack(">H", dt)),
                _rec(0x1003, struct.pack(">10i", x0, y0, x1, y0, x1, y1, x0, y1, x0, y0)), _rec(0x1100)]
    for layer, dt, x, y, s in texts:
        out += [_rec(0x0C00), _rec(0x0D02, struct.pack(">H", layer)), _rec(0x1602, struct.pack(">H", dt)),
                _rec(0x1003, struct.pack(">2i", x, y)), _rec(0x1906, s.encode()), _rec(0x1100)]
    out += [_rec(0x0700), _rec(0x0400)]
    return b"".join(out)


# --------------------------------------------------------------------- write

def write(ip_dir, name=None, bidir=None, inductors=(), keepout=40.0, core=(300.0, 200.0)):
    """Write the views of the IP in `ip_dir` as a macro into ip_dir/macro;
    the record (dict) of what was written.  bidir: both directions on one
    pair; None = as the link was generated."""
    from .check import load
    _, ip, _ = load(ip_dir)
    spec = ip["spec"]
    rate, word = float(spec["rate"]), int(spec["word"])
    if bidir is None:
        bidir = bool(spec.get("bidir", False))
    name = name or spec["name"] + "_serdes"
    ref_mhz = rate / word / 1e6
    plan = Plan(name, word=word, bidir=bidir, core=core, inductors=inductors, keepout=keepout)
    out_dir = os.path.join(ip_dir, "macro")
    os.makedirs(out_dir, exist_ok=True)
    files = {name + ".lef": lef(plan), name + ".lib": liberty(plan, ref_mhz), name + "_bb.v": blackbox(plan),
             name + ".sv": model(plan, ref_mhz), name + ".cdl": cdl(plan)}
    for f, text in files.items():
        with open(os.path.join(out_dir, f), "w") as fh:
            fh.write(text)
    with open(os.path.join(out_dir, name + ".gds"), "wb") as fh:
        fh.write(gds(plan))
    record = dict(
        pgrin=__version__, name=name, word=word, rate=rate, ref_mhz=ref_mhz, bidir=bool(bidir),
        size_um=[plan.w / float(NM), plan.h / float(NM)],
        circuits_um=[plan.core[2] / float(NM), plan.h / float(NM)],
        inductors=[dict(coil_um=[v / float(NM) for v in c], closed_um=[v / float(NM) for v in z])
                   for c, z in zip(plan.coils, plan.zones)],
        keepout_um=keepout, ports=[[n, d] for n, d in plan.signal_ports()] + [["VDD", "INOUT"], ["VSS", "INOUT"]],
        files=sorted(list(files) + [name + ".gds"]),
        status=dict(
            size="an allowance for circuits that do not exist yet, and the inductors as given",
            lef="closed on Metal1 to TopMetal1 everywhere; closed on every layer over each inductor and its margin",
            liberty="not characterised: %s" % json.dumps(ASSUMED, sort_keys=True),
            gds="the frame: outline, pins, no-fill over each inductor and its margin; no circuit, no coil",
            cdl="the pins; no devices", model="the pins' behaviour; not the circuit",
            missing=list(MISSING) if bidir else [m for m in MISSING if "both directions" not in m]))
    with open(os.path.join(out_dir, name + ".json"), "w") as fh:
        json.dump(record, fh, indent=1, sort_keys=True)
    return record


def summary(record):
    w, h = record["size_um"]
    lines = ["%s: the views of a transceiver macro, %d bits a word at %g Mb/s on a reference of %g MHz%s" % (
        record["name"], record["word"], record["rate"] / 1e6, record["ref_mhz"],
        ", both directions on one pair" if record["bidir"] else ""),
        "  size              %.1f x %.1f um (%.3f mm2): %.0f x %.0f um allowed for the circuits%s" % (
            w, h, w * h * 1e-6, record["circuits_um"][0], record["circuits_um"][1],
            "".join(", an inductor of %.0f um with %.0f um clear round it" % (
                i["coil_um"][2] - i["coil_um"][0], record["keepout_um"]) for i in record["inductors"])),
        "  the abstract      " + record["status"]["lef"],
        "  timing            " + ("not characterised: set-up %(setup)g ns and hold %(hold)g ns of the data sent, "
                                  "%(q)g ns from the recovered clock to the data received, assumed" % dict(
                                      ASSUMED, q=ASSUMED["clk_to_q"][1])),
        "  layout            " + record["status"]["gds"],
        "  netlist           " + record["status"]["cdl"],
        "  not built         " + "; ".join(record["status"]["missing"])]
    return "\n".join(lines)
