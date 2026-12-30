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
  resend    Data goes in frames, each with a check on all of it (a CRC).
            A frame whose check fails is not delivered: the receiver asks
            for it again, and the transmitter, which keeps the last few
            frames, sends from it on.  A wrong frame costs the time of the
            frames that are sent twice; what is delivered wrong is only what
            the check does not see.

So a lane's rate of data is its line rate, less the parity and check bits,
less what is sent twice, and it can be run where frames do fail now and
then: at a higher rate than the line carries at one error in 10^15, or at
less swing.  plan() walks the rates a channel and a process allow, takes
for each the rate of data a lane then delivers, and from the requirement
works out the lanes.

Lanes to spare.  A lane that does not work after assembly (a bump that did
not join) is a part lost, unless another lane can stand in for it.  With a
chance for each lane of not working, spares() gives the least number of
lanes more than those needed for the wanted share of parts to have enough.

What this is: the engine's figures (engine.py, repair.py) and arithmetic on
them.  The frames, the check and the sending again are not yet blocks of the
model, nor is the steering of data round a lane that is out.
"""

import math
from dataclasses import replace

from .engine import design_link
from .spec import PROCESS_LIMITS, eng

CRCS = (8, 16, 24, 32, 48, 64)      # check bits a frame may carry: the fewest that meet the requirement are taken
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


def frame(repair, blocks, crc):
    """A frame's bits: (on the line, of data).  With a repair each of its
    blocks is `repair` bits and their parity; the check takes the place of
    data.  Without one (repair 0) the frame is `blocks` blocks of REPAIR
    bits with the check after them."""
    if repair:
        line = blocks * (repair + 1)
        data = blocks * repair - crc
    else:
        data = blocks * REPAIR
        line = data + crc
    if data <= 0:
        raise ValueError("a frame of %d blocks has no room for data beside a check of %d bits" % (blocks, crc))
    return line, data


def sent_again(report, repair, blocks):
    """The chance that a frame arrives wrong, from a lane's design report:
    one of its blocks has a pair of bits bad together (two wrong bits a
    block, so the error rate after repair times half a block's bits), or
    without a repair any of its bits is wrong."""
    if repair:
        n = repair + 1
        p, count = min(1.0, report["ber"] * n / 2.0), blocks
    else:
        p, count = min(1.0, report["ber_raw"]), blocks * REPAIR
    if p >= 1.0:
        return 1.0
    return -math.expm1(count * math.log1p(-p))


def lane(spec, rate, swing=None, repair=REPAIR, blocks=FRAME, window=WINDOW, resend=True, lane_energy=0.0,
         designs=None):
    """One lane of `spec` at a rate (and a swing, if not the specification's)
    with errors put right as told: dict(rate, swing, ber_raw: the line's
    own error rate, ber_repaired, p_frame: the chance a frame is sent
    again, crc: the check's bits, share: the part of the line's bits that
    are data delivered, data_rate, delivered: the error rate of what is
    delivered, energy_line: the line's joules for each bit delivered, and
    energy: with `lane_energy`, the circuits' joules for each bit on the
    line, q: the least margin in sigma, ok: it meets the specification's
    error rate).
    None where the process cannot make the rate, or the engine has no
    design for it.

    resend False: nothing is sent again, and what is delivered is as the
    line (or the repair) leaves it.  repair 0: no repair.  designs: a dict
    in which the engine's designs are kept, for the same lane asked for
    again another way."""
    limit = PROCESS_LIMITS.get(spec.process, {}).get("min_tick", 0.0)
    kw = dict(rate=float(rate), repair=repair, lanes=1, mm_trials=1)
    if swing is not None:
        kw.update(swing=float(swing), v_term=spec.v_term)
    key = (float(rate), None if swing is None else float(swing), repair)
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
               repair=repair, blocks=blocks, window=window, resend=resend)
    if not resend:
        share = repair / (repair + 1.0) if repair else 1.0
        out.update(p_frame=0.0, crc=0, share=share, delivered=rep["ber"] if repair else rep["ber_raw"])
    else:
        p = sent_again(rep, repair, blocks)
        # The fewest check bits with which what slips past is under the requirement: a frame that
        # is wrong has two bits wrong (one, without a repair), and one in 2^crc of them is taken
        # for right.
        wrong = 2.0 if repair else 1.0
        crc = None
        for c in CRCS:
            line_bits, data_bits = frame(repair, blocks, c)
            delivered = p * 2.0 ** -c * wrong / data_bits
            crc = c
            if delivered <= spec.ber:
                break
        # go back to the frame that failed: it and the window's others are sent twice
        again = (1.0 - p) / (1.0 + (window - 1.0) * p) if p < 1.0 else 0.0
        out.update(p_frame=p, crc=crc, share=again * data_bits / line_bits, delivered=delivered)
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
    of its frames sent again: `row` itself if none lower does."""
    hi, best = row["swing"], row
    lo = hi / 16.0
    for _ in range(10):
        mid = math.sqrt(lo * hi)
        got = lane(spec, row["rate"], mid, **how)
        if got and got["ok"] and got["data_rate"] >= need and got["p_frame"] <= most_again:
            hi, best = mid, got
        else:
            lo = mid
    return best


def plan(spec, throughput, defect=0.0, share=0.999, repair=None, blocks=FRAME, window=WINDOW,
         most_lanes=MOST_LANES, lane_energy=None, most_again=AGAIN):
    """The connection of `spec`'s kind (its channel, process and error rate,
    which is that of what is delivered) that delivers `throughput` bit/s.

    defect, share: each lane's chance of not working after assembly, and
        the share of parts that must have the lanes they need.
    most_again: the largest share of frames that may be sent again.
    lane_energy: J a lane's circuits take for each bit on its line: the
        process's (LANE_ENERGY) unless given, and nothing where it has
        none (the engine has the line's alone).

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
    that has to be right by itself, nothing repaired or sent again,
    repair_only: with the repair and nothing sent again, and resend_only:
    frames sent again and no repair (each None if no rate does it); way:
    which of the four is taken, and chosen: that one's.)"""
    if throughput <= 0.0:
        raise ValueError("the throughput is bits a second of data, more than 0")
    s = spec.resolved()
    k = repair or s.repair or REPAIR
    if k % s.word:
        raise ValueError("a repair block is a whole number of words (word is %d): not %d bits" % (s.word, k))
    if lane_energy is None:
        lane_energy = LANE_ENERGY.get(s.process, 0.0)
    designs = {}
    common = dict(blocks=blocks, window=window, lane_energy=lane_energy, designs=designs)
    ways = dict(resend=dict(repair=k, resend=True, **common), resend_only=dict(repair=0, resend=True, **common),
                repair_only=dict(repair=k, resend=False, **common), strict=dict(repair=0, resend=False, **common))
    tried = rates(spec, throughput, most_lanes)

    def best(how):
        rows = []
        for r in tried:
            row = lane(spec, r, **how)
            if row is None:
                continue
            row["lanes"] = (int(math.ceil(throughput / row["data_rate"]))
                            if row["ok"] and row["p_frame"] <= most_again else None)
            rows.append(row)
        fit = [x for x in rows if x["lanes"] and x["lanes"] <= most_lanes]
        if not fit:
            return rows, None
        fewest = min(x["lanes"] for x in fit)
        # of the rates that do it with the fewest lanes, the lowest: it has the most margin to give up
        pick = min((x for x in fit if x["lanes"] == fewest), key=lambda x: x["rate"])
        pick = dict(_least_swing(spec, pick, throughput / fewest, most_again, **how), lanes=fewest)
        extra, got = spares(pick["lanes"], defect, share)
        pick.update(spares=extra, working=got, total=None if extra is None else pick["lanes"] + extra,
                    delivered_rate=pick["data_rate"] * pick["lanes"],
                    power=pick["energy"] * pick["data_rate"] * pick["lanes"],
                    power_line=pick["energy_line"] * pick["data_rate"] * pick["lanes"])
        return rows, pick

    rows, resend = best(ways["resend"])
    _, resend_only = best(ways["resend_only"])
    _, strict = best(ways["strict"])
    _, repair_only = best(ways["repair_only"])
    # Of the four ways, the one with the fewest lanes: a parity bit a block and a check a frame are
    # bits that are not data, and where the line is right by itself at every rate tried they buy
    # nothing.
    have = [(name, x) for name, x in (("resend", resend), ("resend_only", resend_only),
                                      ("repair_only", repair_only), ("strict", strict)) if x]
    way, chosen = min(have, key=lambda x: (x[1]["lanes"], x[1]["power"])) if have else (None, None)
    return dict(throughput=float(throughput), ber=s.ber, defect=defect, share=share, repair=k,
                blocks=blocks, window=window, most_again=most_again, lane_energy=lane_energy, rows=rows, way=way,
                chosen=chosen,
                resend=resend, resend_only=resend_only, strict=strict, repair_only=repair_only)


def _lane_text(x):
    return ("%d lanes at %s and %s of swing: the line's own error rate %.1e%s, %s of data a lane"
            % (x["lanes"], eng(x["rate"], "b/s"), eng(x["swing"], "V"), x["ber_raw"],
               ", a frame in %.2g sent again, a check of %d bits" % (1.0 / x["p_frame"], x["crc"])
               if x["resend"] and x["p_frame"] > 0 else (", a check of %d bits" % x["crc"] if x["resend"] else ""),
               eng(x["data_rate"], "b/s")))


def format_plan(p):
    """A plan as text."""
    lines = ["%s of data, no more than one bit in %.0e delivered wrong" % (eng(p["throughput"], "b/s"), 1.0 / p["ber"])]
    lines.append("  errors put right  blocks of %d bits and their parity, the least certain bit of a block turned "
                 "over; frames of %d blocks with a check, sent again from the one that fails (%d frames each "
                 "time, one frame in %.3g at the most)" % (p["repair"], p["blocks"], p["window"], 1.0 / p["most_again"]))
    lines.append("  line rate    swing     line's error rate   frames again   check   data a lane   lanes")
    for x in p["rows"]:
        lines.append("  %-12s %-9s %-19s %-14s %-7s %-13s %s" % (
            eng(x["rate"], "b/s"), eng(x["swing"], "V"), "%.1e" % x["ber_raw"],
            "none" if x["p_frame"] < 1e-12 else "1 in %.3g" % (1.0 / x["p_frame"]) if x["p_frame"] < 0.5 else "most",
            "%d" % x["crc"], eng(x["data_rate"], "b/s") if x["share"] > 0 else "-",
            x["lanes"] if x["lanes"] else "does not meet the error rate" if not x["ok"]
            else "too many frames again"))
    c = p["chosen"]
    if not c:
        lines.append("  no rate on this channel delivers it")
        return "\n".join(lines)
    names = dict(resend="with the repair and frames sent again", resend_only="with frames sent again and no repair",
                 repair_only="with the repair alone",
                 strict="a line right by itself: nothing repaired, nothing sent again")
    lines.append("  taken             %s: %s (the fewest lanes, then the least power)"
                 % (names[p["way"]], _lane_text(c)))
    lines.append("  it delivers       %s; the lines take %s (%s for a bit delivered)%s"
                 % (eng(c["delivered_rate"], "b/s"), eng(c["power_line"], "W"), eng(c["energy_line"], "J"),
                    ", and with the lanes' circuits at %s for a bit on the line %s (%s)"
                    % (eng(p["lane_energy"], "J"), eng(c["power"], "W"), eng(c["energy"], "J"))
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
    for key, what in (("resend", "repair and resend"), ("resend_only", "resend, no repair"),
                      ("repair_only", "the repair alone"), ("strict", "a line right by itself")):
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
    lines.append("  not in this       the frames, the check and the sending again as blocks of the model, and "
                 "what they take; the steering of data round a lane that is out")
    return "\n".join(lines)
