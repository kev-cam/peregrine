# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The connection that meets a requirement: lanes, their rate and swing, what
is sent again, and the lanes to spare.

A link is usually specified from the line upward: an error rate for the
line, one in 10^15 or less, and everything above takes the line for right.
That error rate is what sets the swing a rate needs and the rate a channel
carries, and nearly all of it is margin against errors that could be put
right for far less.  Here the requirement is of what is delivered: so many
bits a second of data, no more than one in so many of them wrong, a share
of assembled parts that must work.  The line's own error rate is then
something to choose, like the rate and the swing.

What puts errors right, at the lane itself:

  repair    Each block of data carries its parity, and a block whose parity
            fails has its least certain bit turned over (repair.py).  A
            block is then wrong only when two of its bits are bad together.
  resend    The repaired blocks go in frames, each with a header and a check
            on all of it (a CRC); a row is a frame on every lane, under one
            number (frames.py).  A row with a frame whose check fails is not
            delivered: the receiving end asks for it again, and the sending
            end, which keeps the last few rows, sends from it on.  A wrong
            frame costs the time of the rows that are sent twice; what is
            delivered wrong is only what the check does not see.

So a lane's rate of data is its line rate, less the parity bits, the header
and the check, less what is sent twice, and it can be run where frames do
fail now and then: at a higher rate than the line carries at one error in
10^15, or at less swing.  plan() walks the rates a channel and a process
allow, takes for each the rate of data a lane then delivers, and from the
requirement works out the lanes.

Lanes to spare.  A lane that does not work after assembly (a bump that did
not join) is a part lost, unless another lane can stand in for it.  With a
chance for each lane of not working, spares() gives the least number of
lanes more than those needed for the wanted share of parts to have enough.
The frames' logic finds the lanes that work and puts the data on them.

What this is: the engine's figures (engine.py, repair.py) and arithmetic on
them.  The frames and the choice of lanes are blocks of the model
(emit/frames.py); what their logic takes is not counted.
"""

import math
from dataclasses import replace

from . import frames
from .engine import design_link
from .spec import PROCESS_LIMITS, eng

CRCS = frames.CRCS          # check bits a frame may carry: the fewest that meet the requirement are taken
REPAIR = 64                 # data bits to a repair block, unless the specification has its own
FRAME = 16                  # repair blocks to a frame
WINDOW = 4                  # frames sent again for one that failed: those on their way when it was found
AGAIN = 0.01                # the most frames that may fail and be sent again, as a share: more of them, and
                            # how long a frame takes to be delivered depends on its luck
PER_OCTAVE = 4              # rates tried to the octave
MOST_LANES = 64
# J for each bit on the line that a lane's circuits take, where a process has them measured.
# sg13g2: what exists of a lane from its layouts at 4 Gb/s, 9.7 mW (the README's "The comparators
# and the selection"): the serializer, the driver, four integrators, the comparators, the
# deserializer.  Taken as so much a bit at any rate, which it is not quite.
LANE_ENERGY = {"sg13g2": 2.4e-12}
# Of that, the part that goes with the size of the matchers' integrators: the four take 2.14 mW of
# the 9.7.  An integrator made k times smaller (its capacitor and its currents) is as fast, takes a
# k-th, and adds k times the noise power (kT/C): the engine has that in c_int.  No circuit has been
# made at other sizes: it is the rule, not a measurement.  The comparators' block is left as it is:
# what part of its 4.24 mW is the comparators' own is not measured.
LANE_SIZED = {"sg13g2": 0.535e-12}
SMALLER = (1.0, 2.0, 4.0, 8.0)      # sizes tried: 8 takes the 20 fF of the specification to 2.5 fF
POWER = 15                  # steps down of the swing in a connection that is written out (--power)
HEADROOM = 0.75             # the plan's swing as a part of the swing it is written with


def spares(lanes, defect, share):
    """The least number of lanes to add to `lanes` so that at least `share`
    of assembled parts have `lanes` that work, each lane failing with chance
    `defect` and by itself; and the share that then have: (spares, share).
    None for the number where no reasonable number of spares gives it."""
    if not 0.0 <= defect < 1.0 or not 0.0 < share < 1.0:
        raise ValueError("a lane's chance of not working is from 0 to under 1, and the share of parts that "
                         "must work between 0 and 1")
    for extra in range(0, lanes + 65):
        got = working(lanes, extra, defect)
        if got >= share:
            return extra, got
    return None, got


def working(lanes, extra, defect):
    """The share of parts in which at least `lanes` of `lanes + extra` work."""
    total = lanes + extra
    if defect <= 0.0:
        return 1.0
    # the chance of at most `extra` lanes out, summed from the small terms up
    terms = [math.comb(total, k) * defect ** k * (1.0 - defect) ** (total - k) for k in range(extra + 1)]
    return min(1.0, math.fsum(terms))


def frame(repair, blocks, crc, window=WINDOW):
    """A frame's bits: (on the line, of data).  Its `blocks` blocks are each
    `repair` bits and their parity; the header and the check take the place
    of data (frames.layout, with the swing's code as a connection written
    out has it)."""
    lay = frames.layout(repair, blocks, crc, window, POWER)
    return lay["line"], lay["payload"]


def sent_again(report, repair, blocks):
    """The chance that a frame arrives wrong, from a lane's design report:
    one of its blocks has a pair of bits bad together."""
    return frames.p_frame(report["ber"], repair, blocks)


def lane(spec, rate, swing=None, repair=REPAIR, blocks=FRAME, window=WINDOW, resend=True, lane_energy=0.0,
         designs=None, lanes=1, smaller=1.0, sized=0.0):
    """One lane of `spec` at a rate (and a swing, if not the specification's)
    with errors put right as told: dict(rate, swing, ber_raw: the line's
    own error rate, ber_repaired, p_frame: the chance a frame arrives wrong,
    p_row: the chance a row of `lanes` frames is sent again, crc: the
    check's bits, share: the part of the line's bits that are data
    delivered, data_rate, delivered: the error rate of what is delivered,
    energy_line: the line's joules for each bit delivered, and energy: with
    `lane_energy`, the circuits' joules for each bit on the line, q: the
    least margin in sigma, ok: it meets the specification's error rate).
    None where the process cannot make the rate, or the engine has no
    design for it.

    resend False: nothing is sent again, and what is delivered is as the
    line (or the repair) leaves it.  repair 0: no repair, and then no
    frames either: they are made of repair blocks.  lanes: how many lanes
    carry the data, a row being a frame on each: it is sent again if any of
    them fails.  smaller, sized: the integrators made `smaller` times
    smaller (c_int), and the part of `lane_energy` that goes with their
    size.  designs: a dict in which the engine's designs are kept, for the
    same lane asked for again another way."""
    if resend and not repair:
        raise ValueError("frames are made of repair blocks: nothing is sent again without a repair")
    limit = PROCESS_LIMITS.get(spec.process, {}).get("min_tick", 0.0)
    kw = dict(rate=float(rate), repair=repair, lanes=1, mm_trials=1, frame=0, spares=0,
              c_int=spec.c_int / float(smaller))
    if swing is not None:
        kw.update(swing=float(swing), v_term=spec.v_term)
    key = (float(rate), None if swing is None else float(swing), repair, float(smaller))
    if designs is not None and key in designs:
        found = designs[key]
    else:
        try:
            d = design_link(replace(spec, **kw))
            found = (d.report, d.spec.swing)
        except ValueError:
            found = None
        if designs is not None:
            designs[key] = found
    if found is None:
        return None
    rep, v_swing = found
    if rep["tick"] < limit:
        return None
    out = dict(rate=float(rate), swing=v_swing, ber_raw=rep["ber_raw"], ber_repaired=rep["ber"], q=rep["q_min"],
               repair=repair, blocks=blocks, window=window, resend=resend, smaller=float(smaller),
               c_int=spec.c_int / float(smaller))
    lane_energy = lane_energy - sized * (1.0 - 1.0 / smaller)
    if not resend:
        share = repair / (repair + 1.0) if repair else 1.0
        out.update(p_frame=0.0, p_row=0.0, crc=0, share=share, delivered=rep["ber"] if repair else rep["ber_raw"])
    else:
        # The fewest check bits with which what slips past is under the requirement.
        got = None
        for c in CRCS:
            try:
                lay = frames.layout(repair, blocks, c, window, POWER)
            except ValueError:
                continue                # no room for data beside a check of that size
            got = frames.reckon(rep["ber"], lay, lanes, spec.pairs)
            if got["delivered"] <= spec.ber:
                break
        if got is None:
            return None
        out.update(p_frame=got["p_frame"], p_row=got["p_row"], crc=lay["crc"], share=got["data"],
                   delivered=got["delivered"], header=lay["header"], payload=lay["payload"])
    out["data_rate"] = out["rate"] * out["share"]
    out["energy_line"] = rep["energy_line"] / out["share"] if out["share"] > 0.0 else math.inf
    out["energy"] = (rep["energy_line"] + lane_energy) / out["share"] if out["share"] > 0.0 else math.inf
    out["ok"] = bool(out["delivered"] <= spec.ber and out["share"] > 0.0)
    return out


def rates(spec, throughput, most_lanes=MOST_LANES):
    """The line rates to try for a requirement: PER_OCTAVE to the octave from
    what `most_lanes` lanes would each have to carry, up to what the process
    makes (a tick no shorter than its gates), or 64 Gb/s."""
    s = spec.resolved()
    limit = PROCESS_LIMITS.get(s.process, {}).get("min_tick", 0.0)
    top = 1.0 / (s.ticks * limit) if limit else 64e9
    low = max(throughput / most_lanes, top / 16.0)
    count = max(1, int(math.ceil(PER_OCTAVE * math.log2(top / low))))
    return [top * 2.0 ** (-k / float(PER_OCTAVE)) for k in range(count, -1, -1)]


def _least_swing(spec, row, need, most_again, **how):
    """The lane of `row` at the least swing at which it still delivers
    `need` bit/s, meets the error rate and has no more than `most_again`
    of its rows sent again: `row` itself if none lower does."""
    hi, best = row["swing"], row
    lo = hi / 16.0
    for _ in range(10):
        mid = math.sqrt(lo * hi)
        got = lane(spec, row["rate"], mid, **how)
        if got and got["ok"] and got["data_rate"] >= need and got["p_row"] <= most_again:
            hi, best = mid, got
        else:
            lo = mid
    return best


def plan(spec, throughput, defect=0.0, share=0.999, repair=None, blocks=FRAME, window=WINDOW,
         most_lanes=MOST_LANES, lane_energy=None, most_again=AGAIN, sized=None):
    """The connection of `spec`'s kind (its channel, process and error rate,
    which is that of what is delivered) that delivers `throughput` bit/s.

    defect, share: each lane's chance of not working after assembly, and
        the share of parts that must have the lanes they need.
    most_again: the largest share of frames that may be sent again.
    lane_energy: J a lane's circuits take for each bit on its line: the
        process's (LANE_ENERGY) unless given, and nothing where it has
        none (the engine has the line's alone).
    sized: the part of it that goes with the size of the integrators
        (LANE_SIZED, where the lane's energy is the process's own; nothing
        otherwise).  Where there is such a part the integrators are made
        smaller as well as the swing less, as far as the errors allow, and
        what takes the least power is taken.

    What is taken is the fewest lanes, at the lowest rate that does it with
    them and the least swing at that rate, and of the ways the one with
    the fewest lanes and then the least power.  (The least power whatever
    the lanes is not offered: with a lane's circuits taken as so much a
    bit at any rate, as they are here, it hardly depends on the lanes.)
    repair: data bits to a repair block (the specification's, or REPAIR).

    dict(throughput, ber, rows: [a lane at each rate tried with repair and
    resend, at the specification's swing, with `lanes` it would take],
    resend: the lane that way takes, at its least swing, with lanes,
    spares, working (the share of parts with enough lanes), total (lanes
    and spares), delivered_rate, energy (J a bit delivered, the lanes'
    circuits included), power and power_line; strict: the same for a line
    that has to be right by itself, nothing repaired or sent again, and
    repair_only: with the repair and nothing sent again (each None if no
    rate does it); way: which of the three is taken, and chosen: that
    one's.)"""
    if throughput <= 0.0:
        raise ValueError("the throughput is bits a second of data, more than 0")
    s = spec.resolved()
    k = repair or s.repair or REPAIR
    if k % s.word:
        raise ValueError("a repair block is a whole number of words (word is %d): not %d bits" % (s.word, k))
    if sized is None:
        sized = LANE_SIZED.get(s.process, 0.0) if lane_energy is None else 0.0
    if lane_energy is None:
        lane_energy = LANE_ENERGY.get(s.process, 0.0)
    if not 0.0 <= sized <= lane_energy:
        raise ValueError("the part of a lane's energy that goes with its integrators' size is not more than all of it")
    designs = {}
    common = dict(blocks=blocks, window=window, lane_energy=lane_energy, designs=designs, sized=sized)
    ways = dict(resend=dict(repair=k, resend=True, **common),
                repair_only=dict(repair=k, resend=False, **common), strict=dict(repair=0, resend=False, **common))
    tried = rates(spec, throughput, most_lanes)

    def fewest(r, how):
        """The lane at rate r with the fewest lanes that deliver the
        throughput (a row of more lanes fails the more often): its row with
        `lanes`, None for the lanes where no number does."""
        row = lane(spec, r, **how)
        if row is None:
            return None
        row.update(lanes=None, why="the error rate")
        if not row["ok"] or row["data_rate"] <= 0.0:
            return row
        n = int(math.ceil(throughput / row["data_rate"]))
        while n <= most_lanes:
            got = lane(spec, r, lanes=n, **how)
            if not got["ok"]:
                return dict(got, lanes=None, why="the error rate")
            if got["p_row"] > most_again:
                return dict(got, lanes=None, why="again")
            if got["data_rate"] * n >= throughput:
                return dict(got, lanes=n)
            n += 1
        return dict(row, why="lanes")

    def best(how):
        rows = [x for x in (fewest(r, how) for r in tried) if x is not None]
        fit = [x for x in rows if x["lanes"]]
        if not fit:
            return rows, None
        least = min(x["lanes"] for x in fit)
        # of the rates that do it with the fewest lanes, the lowest: it has the most margin to give up
        pick = min((x for x in fit if x["lanes"] == least), key=lambda x: x["rate"])
        # the least swing, with the integrators as they are and smaller: what takes the least power
        tries = []
        for k in (SMALLER if sized > 0.0 else SMALLER[:1]):
            start = pick if k == 1.0 else lane(spec, pick["rate"], lanes=least, smaller=k, **how)
            if start and start["ok"] and start["p_row"] <= most_again and start["data_rate"] * least >= throughput:
                tries.append(_least_swing(spec, start, throughput / least, most_again, lanes=least, smaller=k, **how))
        pick = dict(min(tries, key=lambda x: x["energy"]), lanes=least)
        extra, got = spares(pick["lanes"], defect, share)
        pick.update(spares=extra, working=got, total=None if extra is None else pick["lanes"] + extra,
                    delivered_rate=pick["data_rate"] * pick["lanes"],
                    power=pick["energy"] * pick["data_rate"] * pick["lanes"],
                    power_line=pick["energy_line"] * pick["data_rate"] * pick["lanes"])
        return rows, pick

    rows, resend = best(ways["resend"])
    _, strict = best(ways["strict"])
    _, repair_only = best(ways["repair_only"])
    # Of the three ways, the one with the fewest lanes: a parity bit a block, a header and a check a
    # frame are bits that are not data, and where the line is right by itself at every rate tried
    # they buy nothing.
    have = [(name, x) for name, x in (("resend", resend), ("repair_only", repair_only), ("strict", strict)) if x]
    way, chosen = min(have, key=lambda x: (x[1]["lanes"], x[1]["power"])) if have else (None, None)
    return dict(throughput=float(throughput), ber=s.ber, defect=defect, share=share, repair=k,
                blocks=blocks, window=window, most_again=most_again, most_lanes=most_lanes,
                lane_energy=lane_energy, sized=sized, rows=rows, way=way,
                chosen=chosen, resend=resend, strict=strict, repair_only=repair_only)


def _lane_text(x):
    return ("%d lanes at %s and %s of swing: the line's own error rate %.1e%s, %s of data a lane"
            % (x["lanes"], eng(x["rate"], "b/s"), eng(x["swing"], "V"), x["ber_raw"],
               ", a row in %.2g sent again, a check of %d bits" % (1.0 / x["p_row"], x["crc"])
               if x["resend"] and x["p_row"] > 0 else (", a check of %d bits" % x["crc"] if x["resend"] else ""),
               eng(x["data_rate"], "b/s"))
            + (", the integrators %g times smaller (%s)" % (x["smaller"], eng(x["c_int"], "F"))
               if x["smaller"] != 1.0 else ""))


def format_plan(p):
    """A plan as text."""
    lines = ["%s of data, no more than one bit in %.0e delivered wrong" % (eng(p["throughput"], "b/s"), 1.0 / p["ber"])]
    lines.append("  errors put right  blocks of %d bits and their parity, the least certain bit of a block turned "
                 "over; frames of %d blocks with a header and a check, a row of them (one on each lane) sent "
                 "again with those after it if one fails (%d rows each time, one row in %.3g at the most)"
                 % (p["repair"], p["blocks"], p["window"], 1.0 / p["most_again"]))
    lines.append("  line rate    swing     line's error rate   frames wrong   check   data a lane   lanes")
    for x in p["rows"]:
        lines.append("  %-12s %-9s %-19s %-14s %-7s %-13s %s" % (
            eng(x["rate"], "b/s"), eng(x["swing"], "V"), "%.1e" % x["ber_raw"],
            "none" if x["p_frame"] < 1e-12 else "1 in %.3g" % (1.0 / x["p_frame"]) if x["p_frame"] < 0.5 else "most",
            "%d" % x["crc"], eng(x["data_rate"], "b/s") if x["share"] > 0 else "-",
            x["lanes"] if x["lanes"] else "does not meet the error rate" if x["why"] == "the error rate"
            else "too many rows again" if x["why"] == "again" else "more than %d" % p["most_lanes"]))
    c = p["chosen"]
    if not c:
        lines.append("  no rate on this channel delivers it")
        return "\n".join(lines)
    names = dict(resend="with the repair and rows sent again", repair_only="with the repair alone",
                 strict="a line right by itself: nothing repaired, nothing sent again")
    lines.append("  taken             %s: %s (the fewest lanes, then the least power)"
                 % (names[p["way"]], _lane_text(c)))
    lines.append("  it delivers       %s; the lines take %s (%s for a bit delivered)%s"
                 % (eng(c["delivered_rate"], "b/s"), eng(c["power_line"], "W"), eng(c["energy_line"], "J"),
                    ", and with the lanes' circuits at %s for a bit on the line%s %s (%s)"
                    % (eng(p["lane_energy"], "J"),
                       " (%s of it the integrators', which goes with their size)" % eng(p["sized"], "J")
                       if p["sized"] else "", eng(c["power"], "W"), eng(c["energy"], "J"))
                    if p["lane_energy"] else "; the lanes' circuits are not counted"))
    if p["defect"] > 0.0:
        if c["spares"] is None:
            lines.append("  lanes to spare    no number of them gives %.6g of parts their %d lanes with one lane in "
                         "%.3g out" % (p["share"], c["lanes"], 1.0 / p["defect"]))
        else:
            none = working(c["lanes"], 0, p["defect"])
            lines.append("  lanes to spare    %d, %d lanes in all: with one lane in %.3g not working after assembly, "
                         "%.6g of parts have their %d (%.4g with none to spare; %.6g are asked for)"
                         % (c["spares"], c["total"], 1.0 / p["defect"], c["working"], c["lanes"], none, p["share"]))
    for key, what in (("resend", "repair and resend"), ("repair_only", "the repair alone"),
                      ("strict", "a line right by itself")):
        o = p[key]
        if key == p["way"]:
            continue
        if o:
            lines.append("  %-22s %s; the lines %s, %s for a bit%s%s" % (
                what, _lane_text(o), eng(o["power_line"], "W"), eng(o["energy_line"], "J"),
                "; %s with the circuits" % eng(o["power"], "W") if p["lane_energy"] else "",
                "; %d lanes with its spares" % o["total"] if o["total"] is not None and p["defect"] > 0 else ""))
        else:
            lines.append("  %-22s no rate on this channel does it" % what)
    lines.append("  not in this       what the frames' logic takes; %s"
                 % ("the comparators sized for the margin they are run at (the integrators are, by the kT/C "
                    "rule: no circuit has been made at those sizes)" if p["sized"] else
                    "a lane's circuits sized for the margin it is run at"))
    return "\n".join(lines)
