# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The design record (JSON) and the report a person reads."""

from dataclasses import asdict

from ..spec import eng
from .. import __version__, pattern


def design_record(design):
    """Everything worked out for this IP, as plain data."""
    return dict(
        pgrin=__version__,
        spec=asdict(design.spec),
        report=design.report,
        blocks=design.blocks,
        templates={"%d%d" % k: [float(x) for x in v] for k, v in sorted(design.levels.items())},
        **({"templates_own": {"%d%d" % k: [[float(x) for x in v] for v in pair]
                              for k, pair in sorted(design.levels_own.items())}} if design.levels_own else {}),
    )


def ber_text(ber):
    """A BER as text; one too small to represent is not printed as zero."""
    return "%.3g" % ber if ber >= 1e-300 else "below 1e-300"


def channel_text(r):
    """The channel's voltage transfer and crosstalk, as UCIe grades a channel."""
    v = r["vtf"]
    text = "voltage transfer %+.1f dB at Nyquist, %+.1f dB at DC" % (v["loss_nyq"] + 0.0, v["loss_dc"] + 0.0)
    if v["xtalk_nyq"] is not None:
        text += "; crosstalk %.1f dB" % v["xtalk_nyq"]
    return text.replace("+0.0", "0.0").replace("-0.0", "0.0")


def xtalk_text(r):
    """What the neighbouring lanes cost."""
    x = r["xtalk"]
    return ("their worst data takes %s of the margin (%.1f sigma when they are quiet)"
            % (eng(x["v_worst"], "V"), x["q_quiet"]))


def echo_text(r):
    """What it costs to have both directions on the line."""
    e = r["echo"]
    text = "this end's own symbols are %s at its pad beside %s of the other end's; " % (
        eng(e["own"], "V"), eng(e["signal"], "V"))
    if e["gain"] or e["skew"]:
        text += ("a replica %g%% off in size and %g UI off in time leaves at most %s of them at a decision "
                 "(%.1f sigma if it were exact" % (100.0 * e["gain"], e["skew"], eng(e["v_worst"], "V"),
                                                   e["q_cancelled"]))
    else:
        text += "the replica is taken to be exact (%.1f sigma" % e["q_cancelled"]
    if e["near"] is not None:
        text += " and the neighbours' drivers at this end, %s at this pad, were quiet" % eng(e["near"], "V")
    return text + ")"


def rx_noise_text(design):
    """The receiver's own noise and what it takes of the margin."""
    s, x = design.spec, design.report["rx_noise"]
    if not x["decision"]:
        return "none (temperature 0)"
    return ("%s rms at a decision, %.0f%% of the noise for the worst pattern (%.0f sigma if it were alone): "
            "a matcher's reading %s (%s of reset on %s at %g K, %s from its bias currents), "
            "the comparator %s" % (
                eng(x["decision"], "V"), 100.0 * x["share"], x["q_alone"], eng(x["matcher"], "V"),
                eng(x["reset"], "V"), eng(s.c_int, "F"), s.temperature, eng(x["bias"], "V"),
                eng(x["comparator"], "V")))


def repair_text(design):
    """What a repair block is, and what the repair has to reckon with."""
    s, x = design.spec, design.report["repair"]
    text = ("blocks of %d bits and their parity; the lane flips the block's least certain bit if the parity "
            "fails.  %s of data" % (x["data"], eng(x["data_rate"], "b/s")))
    text += ("; %g%% of the slow noise taken as the same for a whole block" % (100.0 * x["common"])
             if s.noise_slow else "")
    if x["q_next"] is not None:
        text += ("; the bit after a wrong one is read with the other history's matchers, where the worst "
                 "margin is %.1f sigma" % x["q_next"])
    return text


def frames_text(design):
    """What a frame is, and what the frames make of the lanes."""
    s, x = design.spec, design.report["frames"]
    text = ("frames of %d repair blocks: %d bits of payload, a header of %d and a check of %d (a CRC that sees "
            "every %d wrong bits or fewer, and any wrong bits within %d of one another); a row is a frame on each of the %d lane%s that carr%s data%s, and one "
            "that arrives wrong is sent again with those after it, %d rows at the most (%d are kept)"
            % (s.frame, x["payload"], x["header"], x["crc"], x["distance"] - 1, x["crc"], x["lanes"],
               "" if x["lanes"] == 1 else "s", "ies" if x["lanes"] == 1 else "y",
               ", with %d more to spare" % x["spares"] if x["spares"] else "", x["window"], x["kept"]))
    text += (".  A frame arrives wrong %s, a row %s (one in %.3g may); %s of data delivered (%.1f%% of the "
             "lines' bits), of which %s is wrong (target %.3g): %s"
             % (_once_in(x["p_frame"]), _once_in(x["p_row"]), 1.0 / s.again, eng(x["data_rate"], "b/s"),
                100.0 * x["data"], ber_text(x["delivered"]), s.ber,
                "met" if x["meets_ber"] and x["p_row"] <= s.again else "NOT met"))
    if s.power:
        g = x["gauge"]
        text += (".  The swing is the connection's to turn down: from %s in %d steps of %.2g%% to %s.  It goes by "
                 "the blocks repaired, of which lanes as wrong as they may be have %.2g%%: over %d rows (%d blocks) "
                 "a step down when fewer than %d are repaired and fewer than %d rows lost, a step up when more than "
                 "%d are repaired, two when more than %d rows are lost.  These figures are at the swing as given"
                 % (eng(s.swing, "V"), s.power, 100.0 * (1.0 - (x["swing_low"] / s.swing) ** (1.0 / s.power)),
                    eng(x["swing_low"], "V"), 100.0 * g["repaired"], g["rows"], g["blocks"], g["rlo"], g["plo"],
                    g["rhi"], g["phi"]))
    return text


def _once_in(p):
    return "never to speak of" if p < 1e-30 else "once in %.3g" % (1.0 / p) if p < 0.5 else "more often than not"


def ser_text(spec):
    """What a tree serializer is, in a line."""
    k = spec.word.bit_length() - 1
    return ("a tree of 2:1 multiplexers, %d stage%s for words of %d bits, on a clock of %s (half the "
            "bit rate)%s" % (k, "" if k == 1 else "s", spec.word, eng(spec.rate / 2.0, "Hz"),
                             "; a framer before it puts in the repair's parity" if spec.repair else ""))


def des_text(spec):
    """What a tree deserializer is, in a line."""
    k = spec.word.bit_length() - 1
    return ("a tree of 1:2 cells, %d stage%s for words of %d bits, on a clock of %s (half the bit rate); "
            "the word comes with a word clock" % (k, "" if k == 1 else "s", spec.word, eng(spec.rate / 2.0, "Hz")))


def pattern_text(spec):
    """What the IP's test pattern is, in a line."""
    return ("the pseudo-random sequence of 2^%d - 1 bits (x^%d + x^%d + 1), inverted, made a word at a time "
            "by %d flip-flops" % (spec.pattern, spec.pattern, pattern.POLYNOMIALS[spec.pattern],
                                  pattern.length(spec.pattern, spec.word)))


def tolerance_text(r):
    """How far a lane may be from where the alignment sits."""
    t, g, ui = r["timing_tolerance"], r["gain_tolerance"], r["ui"]
    if not r["meets_ber"]:
        return "by nothing: the target is not met"
    # The search stops at half a symbol and at half the swing.
    pc = lambda v: ("%.0f%%" % (100.0 * v)) if v < 0.4995 else "50% or more"
    return ("%s of a symbol early or %s late, or its swing %s low or %s high"
            % (pc(t["early"] / ui), pc(t["late"] / ui), pc(g["high"]), pc(g["low"])))


def module_lines(design):
    """What a module of lanes, and matchers with errors, come to: lines of text."""
    s, r = design.spec, design.report
    m = r["module"]
    if not m:
        return []
    ui = r["ui"]
    out = []
    if s.mismatch:
        errs = [x for x in (
            "%s rms offset" % eng(s.mm_offset, "V") if s.mm_offset else "",
            "%g%% rms gain error" % (100.0 * s.mm_gain) if s.mm_gain else "",
            "%g%% rms swing difference" % (100.0 * s.mm_swing) if s.mm_swing else "") if x]
        out.append("matchers with %s" % ", ".join(errs))
    for key, what in (("shared", "on one alignment"),
                      ("trim", "on one alignment, each lane's skew trimmed"),
                      ("own", "with a loop to each lane"),
                      ("track", "with each lane keeping its own timing")):
        t = m["trials"].get(key)
        if not t or (key == "own" and s.lanes == 1):
            continue
        if s.lanes > 1:
            text = "%d-lane modules %s: %.1f%% of %d meet the target, %.2f%% of their lanes" % (
                s.lanes, what, 100.0 * t["modules_ok"], s.mm_trials, 100.0 * t["lanes_ok"])
        elif key == "track":
            text = "lanes keeping their own timing: %.1f%% of %d meet the target" % (
                100.0 * t["modules_ok"], s.mm_trials)
        else:
            text = "lanes with their own loops: %.1f%% of %d meet the target" % (
                100.0 * t["modules_ok"], s.mm_trials)
        if t["lock_rms"]:
            text += "; the errors move the lock by %.1f%% of a symbol rms" % (100.0 * t["lock_rms"])
        if t["lost_lock"] > 0:
            text += "; in %.1f%% the delay runs out of range" % (100.0 * t["lost_lock"])
        if t["worst_q_median"] > 0:
            text += "; the worst lane keeps %.1f sigma in the median one" % t["worst_q_median"]
        if t.get("at_end"):
            text += "; %.1f%% of lanes are at the last trim code" % (100.0 * t["at_end"])
        out.append(text)
    i = m["instance"]
    missed = "" if i["meets_ber"] else ": it does NOT meet the target"
    if s.track:
        out.append("the module written out (mm_seed %d), its lanes keeping their own timing, has "
                   "template gain %.3f; its worst lane keeps %.1f sigma%s" % (
                       s.mm_seed, i["gain_lock"], i["q_min"], missed))
    else:
        out.append("the module written out (mm_seed %d)%s locks %+.1f%% of a symbol from the design's, "
                   "template gain %.3f; its worst lane keeps %.1f sigma%s" % (
                       s.mm_seed, ", its lanes trimmed," if s.trim_steps else "",
                       100.0 * i["lock_shift"] / ui, i["gain_lock"], i["q_min"], missed))
    return out


def trim_rows(design):
    """The report's rows about the lanes' skew trims."""
    s, r = design.spec, design.report
    if not s.trim_steps:
        return []
    code = "%d code%s" % (s.trim_dither, "" if s.trim_dither == 1 else "s")
    reach = ("a tick generator to each lane, later by its trim: %d codes of %s either way (%.1f%% of a "
             "symbol)" % (s.trim_steps, eng(s.trim_delay, "s"), 100.0 * s.trim_steps * s.trim_delay / r["ui"]))
    how = ("the window %s late and early in turn, a verdict every %d symbols, a step of the code when "
           "the verdicts one way are %d more than those the other" % (code, s.trim_avg, s.trim_votes))
    if s.track:
        return ["| Lane timing | %s.  Each lane keeps its code where its matched mismatch is least, as "
                "long as it runs: %s.  The module has no timing loop |" % (reach, how)]
    return ["| Skew trim | %s.  Each lane finds its code with the loops held: %s, %d symbols in all |"
            % (reach, how, s.trim_train)]


def report_text(design):
    s, r, b = design.spec, design.report, design.blocks
    lines = [
        "# %s" % s.name,
        "",
        "Smart SERDES link generated by pgrin %s." % __version__,
        "",
        "| | |",
        "|---|---|",
        "| Rate | %s, NRZ%s |" % (eng(s.rate, "b/s"),
                                 "; %s of data" % eng(s.data_rate, "b/s") if s.repair else ""),
        "| Process | %s |" % (s.process or "none: ideal blocks only"),
        "| Channel | %s, %s: %s, %s, %s per metre |" % (
            s.channel, eng(s.length, "m"), eng(s.r_per_m, "ohm"), eng(s.l_per_m, "H"),
            eng(s.c_per_m, "F")),
        "| Pads | %s at the transmitter, %s at the receiver%s |" % (
            eng(s.c_tx, "F"), eng(s.c_rx, "F"), ", both at each end" if s.bidir else ""),
        "| Driver | %s swing, %s output resistance, %s edge |" % (
            eng(s.swing, "V"), eng(s.r_tx, "ohm"), eng(s.t_edge, "s")),
    ] + (["| Serializer | %s |" % (ser_text(s)[0].upper() + ser_text(s)[1:])] if s.ser == "tree" else []) + (
        ["| Deserializer | %s |" % (des_text(s)[0].upper() + des_text(s)[1:])] if s.des == "tree" else []) + (
        ["| Test pattern | %s |" % (pattern_text(s)[0].upper() + pattern_text(s)[1:])] if s.pattern else []) + [
        "| Termination | %s |" % ("the other end's driver, %s to its level" % eng(s.r_tx, "ohm") if s.bidir
                                  else "%s to %s" % (eng(s.r_term, "ohm"), eng(s.v_term, "V"))
                                  if s.r_term > 0 else "none"),
    ] + (["| Both directions | on the one line at once: %s |" % echo_text(r)] if r.get("echo") else []) + [
        "| Channel, as UCIe grades one | %s |" % channel_text(r),
    ] + ([
        "| Neighbouring lanes | one each side, %s and %s per metre to each (%.1f%% of the line's "
        "capacitance, %.1f%% of its inductance); edges within %g UI of this lane's |" % (
            eng(s.xtalk_c, "F"), eng(s.xtalk_l, "H"), 100.0 * r["xtalk"]["k_c"],
            100.0 * r["xtalk"]["k_l"], s.xtalk_skew),
        "| Crosstalk | up to %s at the pad for one symbol of one neighbour; %s |" % (
            eng(r["xtalk"]["peak"], "V"), xtalk_text(r)),
    ] if r["xtalk"] else []) + [
        "| Matchers | %d (%d earlier symbol in each template) |" % (r["matchers"], s.history),
        "| Templates | %d levels per symbol, %s |" % (
            s.steps, ("%d bits" % s.template_bits) if s.template_bits else "not quantised"),
        "| Window | starts %s after the data edge; %d of %d ticks integrate |" % (
            eng(r["tau"], "s"), r["integrate_ticks"], s.ticks),
        "| Worst margin | %s at the integrator outputs, %.1f sigma |" % (
            eng(r["v_margin_min"], "V"), r["q_min"]),
        "| Estimated BER | %s (%s %.3g): %s |" % (
            (ber_text(r["ber"]) + " for the data after repair, %s on the line" % ber_text(r["ber_raw"]))
            if s.repair else ber_text(r["ber"]), "what the frames allow a lane is" if s.frame else "target",
            r["ber_target"], "met" if r["meets_ber"] else "NOT met"),
    ] + (["| Repair | %s |" % (repair_text(design)[0].upper() + repair_text(design)[1:])] if s.repair else []) + (
        ["| Frames | %s |" % (frames_text(design)[0].upper() + frames_text(design)[1:])] if s.frame else []) + [
        "| Receiver noise | %s |" % rx_noise_text(design),
        "| Timing lock | %+.2f%% of a symbol from the designed window |" % (
            100.0 * r["lock_offset"] / r["ui"]),
        "| Amplitude lock | template gain %.3f |" % r["gain_lock"],
    ] + (["| Lane skew allowed for | %s |" % (
        "%.3g UI either way from the timing lock: where a lane's own loop takes its window"
        % s.skew_left if s.track else "%g UI either way from the timing lock" % s.lane_skew)]
         if s.lane_skew or s.track else []) + [
        "| A lane may be off | %s |" % tolerance_text(r),
    ] + (["| Lanes | %d on one %s |" % (
        s.lanes, "clock and one gain loop, each keeping its own timing" if s.track else
        "delayed clock and one alignment" if s.trim_steps else "timing generator and one alignment")]
         if s.lanes > 1 else []) + trim_rows(design) + [
        "| %s | %s |" % ("Module" if i == 0 else "", x[0].upper() + x[1:])
        for i, x in enumerate(module_lines(design))] + [
        "| Alignment loops | time constant %g symbols |" % s.sync_tc,
        "| Line energy | %s per bit%s |" % (
            eng(r["energy_line"], "J"),
            ", %s for each bit of data" % eng(r["repair"]["energy_data"], "J") if s.repair else ""),
        "",
        "The BER is an estimate from the listed noise (%s/sqrt(Hz) white, %s slow, "
        "%g UI jitter), the" % (eng(s.noise_density, "V"), eng(s.noise_slow, "V"), s.jitter),
        "channel's own interference and the thermal noise of the receiver's own circuits as",
        "modelled above.  The behavioral blocks have none of that noise, nor offsets or",
        "mismatch, which the estimate leaves out unless they are given (--mm-offset ...).",
        "How far a lane may be off is where the estimate reaches the target, each of timing",
        "and swing taken alone: lanes that share one alignment each sit off it by their own",
        "skew and swing.",
        "",
        "## Templates (V)",
        "",
        "| after | symbol | " + " | ".join("step %d" % i for i in range(s.steps)) + " |",
        "|---|---|" + "---|" * s.steps,
    ]
    for (ctx, sym), lv in sorted(design.levels.items()):
        lines.append("| %s | %d | %s |" % (ctx if s.history else "-", sym,
                                           " | ".join("%.4f" % (v + 0.0) for v in lv)))
    if r["module"]:
        mod = b["module"]
        show = min(s.lanes, 16)
        lines += ["", "## The module written out", "",
                  "Drawn from `mm_seed` %d.  Each lane's data is at one end or the other of the lane"
                  % s.mm_seed,
                  "skew.  The offsets are of the lane's matchers, in the order of the templates above.",
              ] + (["A trim code is the likeliest one; the lane's loop wanders over those in brackets."]
                   if s.trim_steps else []) + [
                  "",
                  "| lane | data late (UI) | trim code | swing | matcher offsets (mV) | gain errors (%) | margin (sigma) |",
                  "|---|---|---|---|---|---|---|"]
        for i in range(show):
            lines.append("| %d | %+.3f | %s | %.3f | %s | %s | %.1f |" % (
                i, mod["late"][i],
                ("%+d (%+d to %+d)" % (mod["trim"][i], mod["trim_lo"][i], mod["trim_hi"][i]))
                if s.trim_steps else "-", mod["swing"][i],
                " ".join("%+.2f" % (1e3 * v) for v in mod["off"][i]),
                " ".join("%+.2f" % (1e2 * v) for v in mod["gam"][i]), mod["q"][i]))
        if show < s.lanes:
            lines.append("| ... | | | | | | the %d more are in the record |" % (s.lanes - show))
    if r["notes"]:
        lines += ["", "## Notes", ""] + ["- " + n[0].upper() + n[1:] + "." for n in r["notes"]]
    lines += ["", "## Files", "",
              "- `vams/`: the Verilog-AMS model.  Analog blocks are `*.vams` with an `analog`",
              "  block, digital blocks are `*.v`, and `%s_tx`, `%s_rx` and `%s_tb` wire them"
              % (s.name, s.name, s.name),
              "  together.",
              "- `vamos/`: runs the testbench on vamos (`./run.sh`).",
              "- `%s.json`: every number above and every block parameter." % s.name, ""]
    return "\n".join(lines)
