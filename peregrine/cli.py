# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Command line of pgrin, the Peregrine Smart SERDES IP generator."""

import argparse
import os
import sys

from . import __version__
from .emit.report import (ber_text, channel_text, des_text, echo_text, frames_text, module_lines, pattern_text,
                          repair_text,
                          rx_noise_text,
                          ser_text, tolerance_text,
                          xtalk_text)
from .spec import LinkSpec, CHANNEL_PRESETS, PATTERNS, PROCESS_PROFILES, parse_si, eng

# (option, LinkSpec field, unit for parsing, help)
_NUMBERS = [
    ("--rate", "rate", "b/s", "bit rate, e.g. 16G (default 16G)"),
    ("--length", "length", "m", "line length, e.g. 2m for 2 mm (default: the channel's)"),
    ("--swing", "swing", "V", "driver swing, e.g. 0.4 (default 0.4)"),
    ("--vdd", "vdd", "V", "logic supply of the control signals (default 0.8, or the process's)"),
    ("--int-range", "int_range", "V", "largest integrator excursion (default 0.6 vdd, or the process's)"),
    ("--r-per-m", "r_per_m", "ohm", "line resistance per metre"),
    ("--l-per-m", "l_per_m", "H", "line inductance per metre"),
    ("--c-per-m", "c_per_m", "F", "line capacitance per metre"),
    ("--c-tx", "c_tx", "F", "transmitter pad capacitance, e.g. 100f"),
    ("--c-rx", "c_rx", "F", "receiver pad capacitance"),
    ("--r-tx", "r_tx", "ohm", "driver output resistance"),
    ("--r-term", "r_term", "ohm", "receiver termination; 0 = none"),
    ("--v-term", "v_term", "V", "what the termination returns to (default: mid-swing, or the "
                                "channel's)"),
    ("--xtalk-c", "xtalk_c", "F", "capacitance per metre to the neighbouring lane on each side"),
    ("--xtalk-l", "xtalk_l", "H", "mutual inductance per metre with each neighbouring lane"),
    ("--xtalk-db", "xtalk_db", "", "or: the two neighbours' crosstalk at Nyquist in dB, e.g. -23; "
                                   "the coupling is worked out from it"),
    ("--xtalk-skew", "xtalk_skew", "UI", "how far a neighbour's data edges may sit from this "
                                         "lane's, UI (default 0.1)"),
    ("--lane-skew", "lane_skew", "UI", "how far the lane may sit from where its alignment puts "
                                       "it, UI: the skew between lanes that share one alignment "
                                       "(default 0)"),
    ("--echo-gain", "echo_gain", "", "with --bidir: relative error of the replica of a driver's own "
                                     "drive that its receiver takes off (default 0.02)"),
    ("--echo-skew", "echo_skew", "UI", "and how far that replica is from the drive in time, UI "
                                       "(default 0.02)"),
    ("--t-edge", "t_edge", "s", "driver edge time constant (default UI/10)"),
    ("--gain-dither", "gain_dither", "", "relative amplitude dither (default 0.04)"),
    ("--sync-tc", "sync_tc", "UI", "alignment loop time constant in symbols (default 150)"),
    ("--ber", "ber", "", "target bit error rate (default 1e-15)"),
    ("--noise-density", "noise_density", "V", "white noise at the receiver, V/sqrt(Hz) (default 4n)"),
    ("--noise-slow", "noise_slow", "V", "slow noise at the receiver, V rms (default 3m)"),
    ("--jitter", "jitter", "UI", "jitter, UI rms (default 0.01)"),
    ("--temperature", "temperature", "", "temperature of the receiver's circuits in kelvin, for their "
                                         "thermal noise; 0 leaves it out (default 300)"),
    ("--c-int", "c_int", "F", "a matcher's integration capacitor, e.g. 20f: its reset noise is "
                              "kT/C (default 20f)"),
    ("--rx-gm", "rx_gm", "", "a matcher's noise transconductance for each ampere of full-scale "
                             "integrator current, 1/V (default 20; the SG13G2 twin has 21)"),
    ("--cmp-noise", "cmp_noise", "V", "a comparator's noise at its input, V rms (default 0.5m)"),
    ("--mm-offset", "mm_offset", "V", "rms offset of a matcher's reading at the decision, e.g. 5m: "
                                      "the integrator's and its comparator's together (default 0)"),
    ("--mm-gain", "mm_gain", "", "rms relative error of a matcher's gain, e.g. 0.02 (default 0)"),
    ("--mm-swing", "mm_swing", "", "rms relative difference of a lane's swing from the others' "
                                   "(default 0)"),
    ("--trim-step", "trim_step", "UI", "delay of one code of a lane's skew trim, UI (default 1/64)"),
    ("--repair-common", "repair_common", "", "share of the slow noise's variance that is the same for "
                                             "all the bits of a repair block, 0 to 1: a repair does "
                                             "nothing against that part (default 1: all of it)"),
    ("--again", "again", "", "the largest share of rows that may arrive wrong and be sent again, with "
                             "frames (default 0.01)"),
]
_INTEGERS = [
    ("--history", "history", "earlier symbols each template knows: 0 or 1 (default 1)"),
    ("--ticks", "ticks", "timing ticks per symbol (default 16)"),
    ("--reset-ticks", "reset_ticks", "ticks that reset the integrators (default 1, or the process's)"),
    ("--hold-ticks", "hold_ticks", "ticks that hold the result (default 2)"),
    ("--steps", "steps", "template levels per symbol (default 8)"),
    ("--template-bits", "template_bits", "bits of a template level; 0 = not quantised (default 6)"),
    ("--skew-ticks", "skew_ticks", "template skew used for timing alignment (default 1)"),
    ("--word", "word", "parallel word width (default 16)"),
    ("--lanes", "lanes", "lanes of a module on one timing generator and one alignment (default 1: "
                         "a lane with its own)"),
    ("--mm-trials", "mm_trials", "modules drawn to estimate how many work (default 300)"),
    ("--mm-seed", "mm_seed", "draws the module that is written out (default 1)"),
    ("--trim-steps", "trim_steps", "codes either side of a lane's own skew trim under the shared "
                                   "loops, e.g. 12; 0 = no trim (default 0)"),
    ("--trim-dither", "trim_dither", "codes a lane's window is moved either way while its trim is "
                                     "trained (default 1)"),
    ("--trim-avg", "trim_avg", "symbols a trim's detector gathers for each verdict, late against "
                               "early (default 32)"),
    ("--trim-votes", "trim_votes", "verdicts one way, over those the other way, that move a trim's "
                                   "code a step (default 4)"),
    ("--repair", "repair", "data bits in a block that carries one parity bit more, e.g. 64 (a whole "
                           "number of words): each lane keeps the place of the block's least margin "
                           "and flips that bit if the parity fails.  The BER target is then for the "
                           "data after repair; 0 = no repair (default 0)"),
    ("--frame", "frame", "repair blocks to a frame, e.g. 16: the lanes' data goes in frames with a check, "
                         "and a row of them that arrives wrong is sent again (wants --repair); 0 = no "
                         "frames (default 0)"),
    ("--crc", "crc", "bits of a frame's check: 16, 24, 32 or 64 (default 32)"),
    ("--window", "window", "rows sent again for one that failed: those on their way when it was found "
                           "(default 4)"),
    ("--spares", "spares", "of the lanes, how many are to spare: the others carry the data, and a lane "
                           "that does not work has its place taken (wants --frame; default 0)"),
    ("--power", "power", "steps the connection may take its drivers' swing down by, from --swing to 0.6 of "
                         "it, as long as few of its blocks are repaired and few of its rows sent again, e.g. 15 "
                         "(wants --frame; default 0: the swing stays)"),
]


def _link_arguments(p):
    p.add_argument("--name", help="name of the IP: the prefix of every module and file "
                                  "(default: made from the channel and rate)")
    p.add_argument("--channel", default="interposer", choices=sorted(CHANNEL_PRESETS),
                   help="channel preset (default interposer)")
    p.add_argument("--process", choices=sorted(k for k in PROCESS_PROFILES if k),
                   help="process the transistor twins will be built on: sets the supply and the "
                        "integrator timing and range that suit it")
    for opt, _, _, text in _NUMBERS:
        p.add_argument(opt, help=text)
    for opt, _, text in _INTEGERS:
        p.add_argument(opt, type=int, help=text)
    p.add_argument("--ser", choices=("shift", "tree"),
                   help="the serializer: shift, a shift register on a clock at the bit rate, or tree, "
                        "a tree of 2:1 multiplexers on divided clocks, whose clock is at half the bit "
                        "rate and whose word (--word) is a power of two; the tree is the one that "
                        "reaches 4 Gb/s as SG13G2 standard cells (default shift)")
    p.add_argument("--des", choices=("shift", "tree"),
                   help="the deserializer: shift, a shift register that fills at the bit rate, or tree, "
                        "a tree of 1:2 cells on divided clocks, which takes a bit on each edge of a clock "
                        "at half the bit rate and gives the word (--word, a power of two) with a word "
                        "clock (default shift)")
    p.add_argument("--pattern", type=int, choices=sorted(PATTERNS), metavar="ORDER",
                   help="give the IP a generator of a test pattern for its transmitter: the pseudo-random "
                        "sequence of 2**ORDER - 1 bits (ORDER one of %s), a word at a time"
                        % ", ".join(str(n) for n in sorted(PATTERNS)))
    p.add_argument("--track", action="store_true",
                   help="each lane goes on finding its trim (--trim-steps) as long as it runs: that "
                        "is then its timing loop, and the module has no timing loop of its own")
    p.add_argument("--bidir", action="store_true",
                   help="both directions on the one line at once: each end drives it and listens.  The "
                        "other end's driver ends the line (a termination given is not used), the symbols "
                        "arrive at half the size, and what a receiver's replica leaves of its own "
                        "end's drive (--echo-gain, --echo-skew) is taken off the margin.  For a lane on "
                        "its own; the model written is of one direction with the other quiet, unless "
                        "--both is given")
    p.add_argument("--both", action="store_true",
                   help="with --bidir: the model written has both ends sending.  The receiver is given its "
                        "own end's data, and each expected waveform has its levels twice, for that end's "
                        "driver low and for it high")


def _spec(args):
    kw = dict(channel=args.channel, process=args.process)
    for opt, key, unit, _ in _NUMBERS:
        v = getattr(args, key)
        if v is not None:
            kw[key] = parse_si(v, unit)
    for opt, key, _ in _INTEGERS:
        v = getattr(args, key)
        if v is not None:
            kw[key] = v
    if args.track:
        kw["track"] = True
    if getattr(args, "bidir", False):
        kw["bidir"] = True
    if getattr(args, "both", False):
        kw["both"] = True
    if args.ser:
        kw["ser"] = args.ser
    if args.des:
        kw["des"] = args.des
    if args.pattern:
        kw["pattern"] = args.pattern
    if "xtalk_db" in kw and ("xtalk_c" in kw or "xtalk_l" in kw):
        raise ValueError("give the coupling (--xtalk-c, --xtalk-l) or the crosstalk it is to "
                         "give (--xtalk-db), not both")
    spec = LinkSpec(**kw)
    if args.name:
        spec.name = args.name
    else:
        rate = eng(spec.rate, "").replace(" ", "").replace(".", "p").lower()
        spec.name = "%s_nrz_%s" % (args.channel.replace("-", "_"), rate)
    return spec


def _summary(design):
    s, r = design.spec, design.report
    return "\n".join([
        "%s: %s%s NRZ over %s of %s" % (s.name, "%d lanes of " % s.lanes if s.lanes > 1 else "",
                                        eng(s.rate, "b/s"), eng(s.length, "m"), s.channel),
    ] + (["  repair            " + repair_text(design)] if s.repair else []) + (
        ["  frames            " + frames_text(design)] if s.frame else []) + (
        ["  serializer        " + ser_text(s)] if s.ser == "tree" else []) + (
        ["  deserializer      " + des_text(s)] if s.des == "tree" else []) + (
        ["  test pattern      " + pattern_text(s)] if s.pattern else []) + [
        "  channel           " + channel_text(r),
        "  matchers          %d (history %d)" % (r["matchers"], s.history),
        "  window            starts %s after the data edge" % eng(r["tau"], "s"),
        "  worst margin      %s at the integrators, %.1f sigma" % (eng(r["v_margin_min"], "V"), r["q_min"]),
        "  estimated BER     %s (%s %.3g): %s" % (
            (ber_text(r["ber"]) + " after repair, %s on the line" % ber_text(r["ber_raw"])) if s.repair
            else ber_text(r["ber"]), "what the frames allow a lane is" if s.frame else "target",
            r["ber_target"], "met" if r["meets_ber"] else "NOT met"),
        "  timing lock       %+.2f%% of a symbol from the designed window" % (
            100.0 * r["lock_offset"] / r["ui"]),
        "  amplitude lock    template gain %.3f" % r["gain_lock"],
        "  receiver noise    " + rx_noise_text(design),
    ] + (["  neighbours        " + xtalk_text(r)] if r["xtalk"] else []) + (
        ["  both directions   " + echo_text(r)] if r.get("echo") else []) + [
        "  a lane may be off " + tolerance_text(r),
        "  line energy       %s per bit%s" % (
            eng(r["energy_line"], "J"),
            ", %s for each bit of data" % eng(r["repair"]["energy_data"], "J") if s.repair else ""),
    ] + ["  %-17s %s" % ("module" if i == 0 else "", x) for i, x in enumerate(module_lines(design))]
      + ["  note: " + n for n in r["notes"]])


def cmd_gen(args):
    from .engine import design_link
    from .emit import write_all
    spec = _spec(args)
    design = design_link(spec)
    outdir = args.output or spec.name
    print(_summary(design))
    for rel in write_all(design, outdir):
        print("  wrote %s" % os.path.join(outdir, rel))
    if not design.report["meets_ber"]:
        print("pgrin: warning: the estimated BER does not meet the target", file=sys.stderr)
    return 0


def cmd_rate(args):
    from .engine import max_rate
    spec = _spec(args)
    best, table = max_rate(spec)
    print("rate            estimated BER")
    for rate, ber in table:
        print("%-15s %-12s %s" % (eng(rate, "b/s"), ber_text(ber), "" if ber <= spec.ber else "over target"))
    if best is None:
        print("no rate in this range meets a BER of %.3g" % spec.ber)
        return 1
    print("highest rate that meets %.3g: %s" % (spec.ber, eng(best, "b/s")))
    print("This is what the channel and the stated noise allow with ideal blocks%s."
          % ("" if spec.t_edge else ", the driver edge kept at a tenth of the symbol"))
    print("Offsets, mismatch and circuit speed are not in it.")
    return 0


def cmd_touchstone(args):
    from . import channel
    spec = _spec(args).resolved()
    f = channel.touchstone_frequencies(spec, parse_si(args.fmax, "Hz") if args.fmax else None, args.points)
    z0 = parse_si(args.z0, "ohm")
    m = channel.lines(spec)
    path = args.output or "%s.s%dp" % (spec.name, 2 * m)
    with open(path, "w") as fh:
        fh.write(channel.touchstone(spec, f, z0))
    print("wrote %s: %d line%s between %s pads, %d frequencies from 0 to %s, referred to %s" % (
        path, m, "" if m == 1 else "s", "its" if m == 1 else "their", len(f), eng(f[-1], "Hz"), eng(z0, "ohm")))
    print("  inside the ports   the pads' capacitances (%s where a symbol is sent, %s where it is received) and "
          "the line" % (eng(spec.c_pad_tx, "F"), eng(spec.c_pad_rx, "F")))
    print("  not in the file    the driver (%s in series, its edge) and what ends the line (%s)" % (
        eng(spec.r_tx, "ohm"),
        "%s to %s" % (eng(spec.r_end, "ohm"), eng(spec.v_end, "V")) if spec.r_end > 0 else "nothing: the far pad is open"))
    return 0


def cmd_swing(args):
    from .engine import least_swing
    spec = _spec(args)
    fix = spec.repair > 0
    print("swing       line energy   BER on the line" + ("   BER of the data, after repair" if fix else ""))

    def show(row):
        print("%-11s %-13s %-17s %s" % (
            eng(row["swing"], "V"), eng(row["energy_line"], "J"), ber_text(row["ber_raw"]),
            ber_text(row["ber"]) if fix else ""), flush=True)

    (plain, fixed), _ = least_swing(spec, each=show)
    if plain is None:
        print("the swing given does not meet a BER of %.3g without repair" % spec.ber)
    else:
        print("least swing that meets %.3g%s: %s, %s on the line for each bit" % (
            spec.ber, " without repair" if fix else "", eng(plain["swing"], "V"), eng(plain["energy_line"], "J")))
    if fix:
        if fixed is None:
            print("the swing given does not meet it with the repair either")
        else:
            print("with the repair of each block of %d: %s, %s on the line for each bit of data (the parity "
                  "bit counted)%s" % (spec.repair, eng(fixed["swing"], "V"), eng(fixed["energy_data"], "J"),
                                      ": %.2f of that" % (fixed["energy_data"] / plain["energy_line"])
                                      if plain else ""))
            print("  the line then has a wrong bit in every %.3g, which the repair takes to one in %s"
                  % (1.0 / fixed["ber_raw"], ("%.3g" % (1.0 / fixed["ber"])) if fixed["ber"] > 0 else "more than 1e300")
                  if fixed["ber_raw"] > 0 else "  the line has no errors to speak of there")
    print("These are with the alignment where it locks and the swing the only thing changed.  The "
          "line's noise also moves the timing and gain loops about, the more the lower the swing: "
          "that is not in the estimate.")
    return 0 if (fixed if fix else plain) is not None else 1


def cmd_net(args):
    from . import net
    # The frame's blocks and the window are the plan's to use: a lane's own specification has no frames.
    blocks, window, args.frame, args.window, args.spares = args.frame, args.window, None, None, None
    args.power = None
    spec = _spec(args)
    try:
        plan = net.plan(spec, parse_si(args.throughput, "b/s"), defect=args.lane_defect or 0.0,
                        share=args.parts if args.parts is not None else 0.999,
                        repair=spec.repair or None, blocks=blocks or net.FRAME, window=window or net.WINDOW,
                        most_lanes=args.most_lanes or net.MOST_LANES,
                        most_again=args.most_again if args.most_again is not None else net.AGAIN,
                        lane_energy=parse_si(args.lane_energy, "J") if args.lane_energy else None)
    except ValueError as e:
        print("pgrin: %s" % e, file=sys.stderr)
        return 2
    print(net.format_plan(plan))
    c = plan["chosen"]
    if not c:
        return 1
    print("These are the engine's figures for a lane alone, with the alignment where it locks.  The line's "
          "noise also moves the timing and gain loops about, the more the lower the swing: that is not in "
          "them.")
    # The connection as a specification: the lanes that carry data and those to spare (which the
    # frames' logic chooses among: without frames there are none to choose).
    framed = plan["way"] == "resend"
    extra = (c["spares"] or 0) if framed else 0
    kw = dict(rate=c["rate"], swing=c["swing"], v_term=spec.v_term, repair=c["repair"], lanes=c["lanes"] + extra,
              c_int=c["c_int"])
    if framed:
        kw.update(frame=c["blocks"], crc=c["crc"], window=c["window"], spares=extra, again=plan["most_again"])
    power = net.POWER if framed and args.output and not args.fixed_swing else 0
    if power:
        # The connection finds its own swing: it is written with a swing that has the plan's three
        # quarters of the way down its steps, as far as the supply allows.
        kw.update(power=power, swing=max(c["swing"], min(c["swing"] / net.HEADROOM, spec.resolved().vdd)))
    print("The connection: pgrin gen --rate %s --swing %s%s%s%s%s%s --lanes %d%s" % (
        eng(c["rate"], "").replace(" ", ""), eng(c["swing"], "").replace(" ", ""),
        " --c-int %s" % eng(c["c_int"], "").replace(" ", "") if c["smaller"] != 1.0 else "",
        " --repair %d" % c["repair"] if c["repair"] else "",
        " --frame %d --crc %d --window %d" % (c["blocks"], c["crc"], c["window"]) if framed else "",
        " --process %s" % spec.process if spec.process else "",
        " --channel %s --length %s" % (spec.channel, eng(spec.resolved().length, "").replace(" ", "")),
        kw["lanes"], " --spares %d" % extra if extra else ""))
    if c["spares"] and not framed:
        print("Its %d lane%s to spare are not in that: lanes are chosen by the frames' logic."
              % (c["spares"], "" if c["spares"] == 1 else "s"))
    if args.output:
        from dataclasses import replace
        from .engine import design_link
        from .emit import write_all
        try:
            design = design_link(replace(spec, **kw))
        except ValueError as e:
            print("pgrin: %s" % e, file=sys.stderr)
            return 2
        if power:
            print("Written with %s of swing and %d steps down from it, for the connection to find its own: the "
                  "plan's %s is %.0f%% of that."
                  % (eng(kw["swing"], "V"), power, eng(c["swing"], "V"), 100.0 * c["swing"] / kw["swing"]))
        print(_summary(design))
        for rel in write_all(design, args.output):
            print("  wrote %s" % os.path.join(args.output, rel))
        if not design.report["meets_ber"]:
            print("pgrin: warning: as a module of lanes the estimated BER does not meet what the frames allow",
                  file=sys.stderr)
    return 0


def cmd_check(args):
    from .check import check, format_result
    from .check import load
    from .twin import twin_paths, IN_THE_LINK, ON_A_BENCH
    twins, late, early, ticks = {}, 0.0, 0.0, None
    for t in args.twin or []:
        if t == "tgen":
            # Not the twin itself, which is thousands of transistors: the block with its edges
            # where a run of the twin had them.
            import json
            from .twin import tgen_sg13g2
            name, _, design = load(args.dir)
            path, subckt = twin_paths(args.dir, name, t, design.spec.process)
            if not os.path.isfile(os.path.splitext(path)[0] + ".json"):
                print("pgrin: no twin of %r in %s: run `pgrin twin %s %s` first" % (t, args.dir, args.dir, t),
                      file=sys.stderr)
                return 2
            with open(os.path.splitext(path)[0] + ".json") as f:
                ticks, what = tgen_sg13g2.record_edges(json.load(f))
            if ticks is None:
                print("pgrin: %s" % what, file=sys.stderr)
                return 2
            tick = design.tick
            print("the timing generator's edges as its twin's are (%s): from %s before their places to %s after"
                  % ("the circuit from its layout" if what == "layout" else "its cells",
                     eng(-min(min(e) for e in ticks.values()) * tick, "s"),
                     eng(max(max(e) for e in ticks.values()) * tick, "s")))
            continue
        if t in ON_A_BENCH:
            print("pgrin: the %s, run on %s own bench by `pgrin twin %s %s`: "
                  "the link check does not take it; --twin takes %s" % (
                      {"tree": "tree's twin is standard cells", "dtree": "deserializer tree's twin is standard cells",
                       "pat": "pattern generator's twin is standard cells",
                       "cmp": "comparators' twin is clocked and gives its bits two symbols late"}[t],
                      "their" if t == "cmp" else "its", args.dir, t, ", ".join(IN_THE_LINK)),
                  file=sys.stderr)
            return 2
        if "=" not in t:
            # a block by its short name: the twin `pgrin twin` wrote for it
            name, _, design = load(args.dir)
            path, subckt = twin_paths(args.dir, name, t, design.spec.process)
            if not os.path.isfile(path):
                print("pgrin: no twin of %r in %s: run `pgrin twin %s %s` first"
                      % (t, os.path.join(args.dir, "twins"), args.dir, t), file=sys.stderr)
                return 2
            if args.drawn is not None:
                from .twin import drawn
                try:
                    path, subckt = drawn(args.dir, t, args.drawn)
                    print("the %s twin with every part's error drawn, seed %d: %s" % (t, args.drawn, path))
                except ValueError:
                    print("the %s twin as it is drawn: its generator draws no errors" % t)
            twins["%s_%s" % (name, t)] = (path, subckt)
            if t == "drv":
                # The twin's line comes later than the block's: the receiver's
                # clock goes with it, a whole number of femtoseconds.
                from .twin import generator
                late = round((generator(t, design.spec.process).delay(args.dir, name) or 0.0) * 1e15) * 1e-15
            if t == "vcdl":
                # The twin's edge comes later than the block's for the same control: the
                # receiver's clock is given that much earlier.
                from .twin import generator
                early = round((generator(t, design.spec.process).extra(args.dir, name) or 0.0) * 1e15) * 1e-15
            continue
        try:
            block, rest = t.split("=", 1)
            path, subckt = rest.rsplit(":", 1)
        except ValueError:
            print("pgrin: --twin takes a block name or BLOCK=FILE:SUBCKT, not %r" % t, file=sys.stderr)
            return 2
        twins[block] = (path, subckt)
    res = check(args.dir, symbols=args.symbols, settle=args.settle,
                skew=parse_si(args.skew, "s") if args.skew else 0.0,
                swing=parse_si(args.swing, "V") if args.swing else None,
                twins=twins, keep=args.keep, timeout=args.timeout,
                xskew=parse_si(args.xskew, "s") if args.xskew else 0.0, hold=args.hold,
                drift=parse_si(args.drift, "s") if args.drift else 0.0,
                noise=parse_si(args.noise, "V") if args.noise else 0.0, pattern=args.pattern, late=late, early=early,
                ticks=ticks, levels=args.levels, nodes=args.nodes,
                own_at=args.own_at, own_late=parse_si(args.own_late, "s") if args.own_late else 0.0,
                own_size=args.own_size if args.own_size is not None else 1.0)
    print(format_result(res))
    return 0 if res["ok"] else 1


def cmd_twin(args):
    from .twin import build, generator, IN_THE_LINK
    from .check import load
    record = build(args.dir, args.block, pdk_root=args.pdk_root, layout=args.layout, run=not args.no_run)
    _, _, design = load(args.dir)
    print(generator(args.block, record["process"]).summary(record, design))
    print("  wrote %s" % os.path.join(args.dir, "twins", record["file"]))
    if args.block in IN_THE_LINK:
        print("Run the link with it: pgrin check %s --twin %s" % (args.dir, args.block))
    return 0


def cmd_frames(args):
    from . import synth
    work = args.work or os.path.join(args.dir, "syn")
    got = synth.report(args.dir, work, rows=args.rows, pdk_root=args.pdk_root)
    print("  wrote %s" % work)
    return 0 if got["same"] else 1


def cmd_lvs(args):
    from .twin import lvs
    found = lvs(args.dir, pdk_root=args.pdk_root, log=print)
    if not found:
        print("No twin of %s has a layout: pgrin twin DIR BLOCK --layout makes one." % args.dir)
        return 1
    run = [r for r in found if r["lvs_clean"] is not None]
    print("The PDK's LVS: %d of %d layouts are their twins' netlists%s." % (
        sum(1 for r in run if r["lvs_clean"]), len(found),
        "" if len(run) == len(found) else "; %d not run" % (len(found) - len(run))))
    return 0 if run and all(r["lvs_clean"] for r in run) and len(run) == len(found) else 1


def cmd_macro(args):
    from . import macro
    record = macro.write(args.dir, name=args.name, bidir=args.bidir or None, inductors=args.inductor or (),
                         keepout=args.keepout, core=(args.core_width, args.core_height))
    print(macro.summary(record))
    for f in record["files"]:
        print("  wrote %s" % os.path.join(args.dir, "macro", f))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="pgrin", description="Peregrine: Smart SERDES IP generator")
    parser.add_argument("--version", action="version", version="pgrin " + __version__)
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("gen", help="generate an IP: the Verilog-AMS model and how to run it")
    _link_arguments(p)
    p.add_argument("--output", "-o", help="output directory (default: the IP name)")
    p.set_defaults(func=cmd_gen)

    p = sub.add_parser("rate", help="find the highest rate a channel carries at the BER target")
    _link_arguments(p)
    p.set_defaults(func=cmd_rate)

    p = sub.add_parser("swing", help="find the least driver swing that meets the BER target, with "
                                     "the repair (--repair) and without")
    _link_arguments(p)
    p.set_defaults(func=cmd_swing)

    p = sub.add_parser("net", help="work a requirement out into a connection: so much data a second, no more "
                                   "than --ber of it delivered wrong, on this channel and process.  Lanes, their "
                                   "rate and swing, with the line right by itself, with the repair of each "
                                   "block's least certain bit, or with that and frames that fail their check "
                                   "sent again; and the lanes to spare for those that do not work")
    _link_arguments(p)
    p.add_argument("--throughput", required=True, metavar="RATE", help="data to deliver, e.g. 32G (bit/s)")
    p.add_argument("--lane-defect", type=float, metavar="CHANCE",
                   help="the chance that a lane does not work after assembly, e.g. 1e-3 (default: none do not)")
    p.add_argument("--parts", type=float, metavar="SHARE",
                   help="the share of assembled parts that must have the lanes they need (default 0.999)")
    p.add_argument("--output", "-o", metavar="DIR", help="write the connection's IP there (as pgrin gen would), "
                                                         "with a swing it turns down itself (--power) from a "
                                                         "third above the plan's")
    p.add_argument("--fixed-swing", action="store_true", help="with -o: write the connection at the plan's "
                                                              "swing, with nothing to turn it down")
    p.add_argument("--most-lanes", type=int, metavar="N", help="the most lanes to consider (default 64)")
    p.add_argument("--most-again", type=float, metavar="SHARE",
                   help="the largest share of frames that may fail their check and be sent again (default 0.01)")
    p.add_argument("--lane-energy", metavar="JOULES",
                   help="what a lane's circuits take for each bit on its line, e.g. 2.4p (default: the "
                        "process's, where it has them measured)")
    p.set_defaults(func=cmd_net)

    p = sub.add_parser("touchstone", help="write the channel the engine works on as S-parameters (a Touchstone "
                                          "file), for other tools to read: the line between its pads")
    _link_arguments(p)
    p.add_argument("--output", "-o", help="the file (default: the IP name with .s2p, or .s<2m>p for m lines)")
    p.add_argument("--z0", default="50", help="reference impedance of every port (default 50 ohm)")
    p.add_argument("--fmax", help="highest frequency (default: 64 times the bit rate, the engine's own)")
    p.add_argument("--points", type=int, help="frequencies, evenly from 0 (default: a 64th of the bit rate apart)")
    p.set_defaults(func=cmd_touchstone)

    p = sub.add_parser("check", help="simulate a generated IP on vamos and compare it with its design")
    p.add_argument("dir", help="directory written by `pgrin gen`")
    p.add_argument("--symbols", type=int, help="symbols to send (default: 450 more than --settle)")
    p.add_argument("--settle", type=int,
                   help="symbols before errors count (default 450, or for lanes that keep their own "
                        "timing as many as their loops need to come in)")
    p.add_argument("--skew", help="receiver clock offset, e.g. 3p")
    p.add_argument("--drift", help="how much longer the receiver's clock period is than the "
                                   "transmitter's, e.g. 3f: lanes that keep their own timing (--track) "
                                   "must follow it")
    p.add_argument("--xskew", help="the neighbouring lanes' clock offset, e.g. 4p")
    p.add_argument("--own-at", type=float, metavar="FRACTION",
                   help="a link with both ends sending (--both): where in a symbol of the other end's the "
                        "receiver's own end's driver changes, as a fraction of a symbol (default 0.5)")
    p.add_argument("--own-late", metavar="TIME",
                   help="and how much later than its own end's driver the receiver is given that driver's "
                        "data, e.g. 100p; -100p for earlier")
    p.add_argument("--own-size", type=float, metavar="MULTIPLE",
                   help="and the step between the two sets of levels of the expected waveforms as a "
                        "multiple of what it is made with, e.g. 1.02")
    p.add_argument("--hold", action="store_true",
                   help="leave the alignment loops where they start, as in a lane whose alignment "
                        "is set by another's: a clock offset then stays in")
    p.add_argument("--swing", help="driver swing in the testbench, e.g. 0.44")
    p.add_argument("--noise", help="noise the testbench puts on each lane's line, V rms, e.g. 62m: for "
                                   "lanes that repair (--repair).  The bits wrong before the repair and "
                                   "after it are then counted against what the engine expects for that "
                                   "noise; the alignment loops are held where they start, as with --hold")
    p.add_argument("--pattern", action="store_true",
                   help="send the IP's own test pattern (an IP generated with --pattern) in place of the "
                        "testbench's words, and check the bits as that")
    p.add_argument("--twin", action="append", metavar="BLOCK",
                   help="simulate a block as its twin: a short name (dint, drv, pred, vcdl, sync) for the twin "
                        "`pgrin twin` wrote, or MODULE=FILE:SUBCKT for any SPICE subckt (may repeat).  "
                        "With the driver's twin the receiver's clock is moved by the delay measured for it.  "
                        "pred: the one twin of all the expected-waveform generators, in their place.  "
                        "vcdl: the delay's twin, the receiver's clock earlier by what it adds to the block's delay.  "
                        "tgen: the timing generator's block with each edge of its outputs where a run of its "
                        "twin had it (the twin itself is not put in the link)")
    p.add_argument("--drawn", type=int, metavar="SEED",
                   help="with --twin pred, vcdl or sync: the twin with every transistor, resistor and capacitor "
                        "off by an error of its own, drawn with this seed by the PDK's models of parts that are "
                        "not alike (the twin that the bench of `pgrin twin` ran with that seed: its draws are "
                        "1001 and on).  The file is written beside the twin's")
    p.add_argument("--levels", choices=("sum", "mean"), default="sum",
                   help="what an expected-waveform generator gives while two of its phases are high: the sum of "
                        "their levels, as the blocks are written (default), or their mean, as a string of "
                        "resistors with a switch a phase would (with --twin tgen, whose phases overlap once a symbol)")
    p.add_argument("--keep", action="store_true", help="keep the run directory")
    p.add_argument("--timeout", type=float, default=900.0, metavar="SECONDS",
                   help="how long the simulation may take before it is stopped (default 900): a link with "
                        "transistor twins in it and more symbols than the default takes longer")
    p.add_argument("--nodes", choices=("all", "read"),
                   help="what the run's waveform file has: every node (default, or what $PGRIN_NODES says), or "
                        "the nets the checks read "
                        "and no others, a tenth to a twentieth of the file with transistor twins in the link "
                        "(24 GB with all of them and every node); the simulator's time steps are not quite the "
                        "same for another list of what to save, and a figure of a link with twins can differ "
                        "by some tenths of a percent of a symbol")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("twin", help="build the transistor twin of a block of a generated IP")
    p.add_argument("dir", help="directory written by `pgrin gen --process ...`")
    p.add_argument("block", choices=["dint", "drv", "cmp", "pred", "vcdl", "sync", "tree", "dtree", "pat", "tgen"],
                   help="the block: dint = difference integrator, drv = line driver, cmp = the comparators of a "
                        "lane and the selection among them, pred = the expected-waveform generators, all of a "
                        "link's as one circuit, vcdl = the delay ahead of the timing generator, sync = the alignment "
                        "loops, as two switched-capacitor integrators; and, as the process's standard cells: "
                        "tree = the serializer's multiplexer tree (--ser tree), dtree = the deserializer's "
                        "tree (--des tree), pat = the pattern generator with the serializer's tree it "
                        "sends through (--pattern, --ser tree), tgen = the timing generator, as a "
                        "delay-locked loop that makes a symbol's sixteen ticks")
    p.add_argument("--pdk-root", help="where the PDK is (default: $PDK_ROOT)")
    p.add_argument("--layout", action="store_true",
                   help="lay it out, extract the circuit from the layout (layopt: set PGRIN_LAYOPT to the "
                        "directory that holds the package) and run that as well; KLayout, if it is there, writes "
                        "the GDS and runs the PDK's design rules.  tree, dtree, pat and tgen are placed and routed by "
                        "OpenROAD; drv, cmp and dint are drawn as cells of their own in the standard cells' rows, "
                        "placed by pgrin and wired by OpenROAD; drv and dint are sized again on their layouts, "
                        "dint for the comparators it drives (build cmp first, and again after: a lane is then "
                        "run with the integrators' layout too)")
    p.add_argument("--no-run", action="store_true",
                   help="for tree, dtree, pat, tgen and cmp: write the twin, and its layout with --layout, and run "
                        "nothing; `pgrin twin DIR BLOCK` then makes the runs, here or where the directory is "
                        "copied to ($PGRIN_JOBS of them at once)")
    p.set_defaults(func=cmd_twin)

    p = sub.add_parser("frames", help="synthesise the frames' logic of a generated IP on the IHP SG13G2 cells "
                                      "(yosys), place and buffer it (OpenROAD), run the netlists in the frames' "
                                      "testbench (Icarus Verilog) and say what it takes: cells, the paths against "
                                      "their clocks at two corners, power")
    p.add_argument("dir", help="directory written by `pgrin gen` with --frame")
    p.add_argument("--work", metavar="DIR", help="where the netlists and logs go (default: DIR/syn)")
    p.add_argument("--rows", type=int, default=100, help="rows the netlists are run for (default 100)")
    p.add_argument("--pdk-root", help="where ihp-sg13g2 is (default: $PDK_ROOT)")
    p.set_defaults(func=cmd_frames)

    p = sub.add_parser("lvs", help="run the PDK's own layout-versus-schematic check on the layouts an IP's "
                                   "twins have")
    p.add_argument("dir", help="a generated IP whose twins were laid out (`pgrin twin DIR BLOCK --layout`)")
    p.add_argument("--pdk-root", help="where the PDK is (default: $PDK_ROOT)")
    p.set_defaults(func=cmd_lvs)

    p = sub.add_parser("macro", help="write a generated IP's link as a hard macro: LEF, Liberty, black box, "
                                     "model, GDS and CDL of one end of it")
    p.add_argument("dir", help="directory written by `pgrin gen`")
    p.add_argument("--name", help="the macro's name (default: the IP's name with _serdes)")
    p.add_argument("--bidir", action="store_true",
                   help="both directions on one pair (pad_p, pad_n), as a link generated with --bidir "
                        "has it anyway; without either a pair each way")
    p.add_argument("--inductor", action="append", type=float, metavar="UM",
                   help="an inductor in the macro, by the side of its coil in um; once for each.  Round each, "
                        "with the margin of --keepout, the abstract closes every routing layer and the layout "
                        "forbids fill")
    p.add_argument("--keepout", type=float, default=40.0, help="the margin round an inductor, um (default 40)")
    p.add_argument("--core-width", type=float, default=300.0,
                   help="width allowed for the macro's circuits, um (default 300)")
    p.add_argument("--core-height", type=float, default=200.0, help="and their height, um (default 200)")
    p.set_defaults(func=cmd_macro)

    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    try:
        return args.func(args)
    except ValueError as e:
        print("pgrin: error: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
