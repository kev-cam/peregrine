# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Frames: what a lane's data is sent in when what arrives wrong is sent again.

A frame is so many repair blocks.  Its data bits, in the order they go:

    payload     the data proper
    header      seq   the row's number
                ack   the number of the row this end is waiting for: it has
                      every row before it
                nak   it has seen rows go by since and wants that one again
                lok   this end's receiver has found the frames on this lane
                act   this lane carries data (it is not a spare)
                st    0 training, 1 ready (the lanes are chosen), 2 data
                pw    the swing this end asks of the other end's drivers, as
                      a code: the highest is the swing as designed, each
                      one down a step less (swing_at)
    check       a CRC of the payload and the header

and the payload and the header are scrambled (each bit XORed with those sent 39 and
58 before it), so that the line carries no long runs and no two frames alike
whatever the data is.  The check is of the bits as sent.

A row is one frame on each lane that carries data, sent together under one
number.  The receiving end takes a row when every one of its frames checks and
the number is the one it waits for; otherwise it asks for that row again, and
the sending end, which keeps the rows it has sent until they are acknowledged,
goes back to it on every lane.  A lane that is not sending data (a spare)
sends frames all the same: they carry the header, and they show that the lane
works.

layout() gives the sizes; emit/frames.py writes the blocks, net.py reckons
with them.
"""

import math

# The check's polynomial for each number of check bits (without the top bit),
# and the most bits of a frame (payload, header and check) for which no
# pattern of fewer than `distance` wrong bits passes it.
#   16  CRC-16-CCITT
#   24  the 24-bit check of FlexRay
#   32  CRC-32C (Castagnoli)
#   64  CRC-64 (ECMA-182)
POLYS = {16: 0x1021, 24: 0x5D6DCB, 32: 0x1EDC6F41, 64: 0x42F0E1EBA9EA3693}
CRCS = tuple(sorted(POLYS))

ST_TRAIN, ST_READY, ST_DATA = 0, 1, 2
LOWEST = 0.6                # the least swing a connection takes itself down to, of the swing as designed:
                            # the gain of the expected waveforms follows to half


def layout(repair, blocks, crc, window, power=0):
    """A frame of `blocks` repair blocks of `repair` data bits each, with a
    check of `crc` bits, where `window` rows are sent again for one that
    failed and the swing has `power` steps down: dict(bits: the frame's
    data bits, line: its bits on the line (the blocks' parity with them),
    payload, header, crc, seq: bits of a row's number, numbers: how many
    numbers there are, kept: rows the sending end keeps, window, power,
    pw: bits of the swing's code)."""
    if crc not in POLYS:
        raise ValueError("a frame's check is %s bits: not %r" % (", ".join(str(c) for c in CRCS[:-1])
                                                                + " or %d" % CRCS[-1], crc))
    if blocks < 1 or window < 1:
        raise ValueError("a frame is one repair block or more, and one row or more is sent again")
    if not repair:
        raise ValueError("frames are made of repair blocks: there is no frame without a repair")
    kept = window + 2
    # A number must tell a row that is ahead of the one waited for (up to
    # `kept` of them) from one that has been taken already (as many).
    seq = (2 * kept).bit_length()
    pw = max(3, int(power).bit_length())
    header = 2 * seq + 5 + pw
    bits = blocks * repair
    payload = bits - header - crc
    if payload < 1:
        raise ValueError("a frame of %d blocks of %d bits has no room for data beside a header of %d bits and a "
                         "check of %d" % (blocks, repair, header, crc))
    return dict(bits=bits, line=blocks * (repair + 1), payload=payload, header=header, crc=crc, seq=seq,
                numbers=2 ** seq, kept=kept, window=window, blocks=blocks, repair=repair, power=int(power), pw=pw)


def swing_at(code, power):
    """The swing at a code, as a part of the swing as designed: 1 at the
    highest code (`power`), LOWEST at code 0, the steps between all one
    ratio."""
    if not power:
        return 1.0
    return LOWEST ** ((power - min(max(code, 0), power)) / float(power))


ROWS = 1024                 # rows an end counts over for the swing it asks, at the least
REPAIRS = 16                # the repairs that are too many must be at least this many: the rows are doubled until
MOST_ROWS = 2 ** 20         # they are, to this many at the most


def gauge(spec):
    """What an end of a connection goes by for the swing it asks of the other
    end's drivers (emit/frames.py has the logic), for a specification with
    frames: dict(

        repaired  the share of a lane's blocks in which the repair turns a
                  bit over when the lane is as bad as it may be
                  (spec.lane_ber after the repair, which is what both the
                  error rate to deliver and the rows that may be sent again
                  allow): repair.repaired()
        rows      the rows it counts over
        blocks    the blocks in them, of the lanes that carry data
        rhi       more blocks repaired than this, and it asks more swing
        rlo       fewer, and it asks less
        step      how many times the repairs one code more swing leaves are
                  in those before it, at rhi
        phi       more rows than this that it could not take, and it asks
                  more: the rows that may be sent again
        plo       fewer, and it asks less: a quarter of phi)

    The repairs are the gauge: they are counted in every block, they begin
    well before a row is lost, and where the error rate to deliver is what
    holds the lanes they are all there is to count (a row is then lost too
    seldom to be seen).  The rows are the requirement itself, kept beside
    them: lanes whose blocks come out wrong more often than their repairs
    say are caught by those.

    rlo is a quarter of rhi, or half of what one code more swing leaves of
    rhi where that is less (few steps, each a large one): the code under
    one that is left for too few repairs must not have too many."""
    from . import repair
    share = repair.repaired(spec.block, spec.lane_ber)
    step = share / repair.repaired(spec.block, spec.lane_ber, 1.0 / swing_at(spec.power - 1, spec.power))
    each = (spec.lanes - spec.spares) * spec.frame
    rows = ROWS
    while share * rows * each < REPAIRS and rows < MOST_ROWS:
        rows *= 2
    rhi = max(1, int(round(share * rows * each)))
    phi = max(1, int(round(spec.again * rows)))
    return dict(repaired=share, rows=rows, blocks=rows * each, rhi=rhi, rlo=max(1, int(rhi / max(4.0, 2.0 * step))),
                step=step, phi=phi, plo=max(1, phi // 4))


def fields(lay):
    """Where the header's fields are, as (low bit, bits) from the header's
    first bit: dict(seq, ack, nak, lok, act, st, pw)."""
    s = lay["seq"]
    return dict(seq=(0, s), ack=(s, s), nak=(2 * s, 1), lok=(2 * s + 1, 1), act=(2 * s + 2, 1),
                st=(2 * s + 3, 2), pw=(2 * s + 5, lay["pw"]))


def crc_bits(bits, crc):
    """The check of a sequence of bits (first sent first): `crc` bits, the
    first sent first.  The register starts all ones and what is sent is its
    complement, so that a frame of nothing does not pass."""
    poly, top, mask = POLYS[crc], 1 << (crc - 1), (1 << crc) - 1
    reg = mask
    for b in bits:
        fb = ((reg & top) != 0) ^ bool(b)
        reg = (reg << 1) & mask
        if fb:
            reg ^= poly
    reg ^= mask
    return [(reg >> (crc - 1 - i)) & 1 for i in range(crc)]


def seed(lane):
    """Where a lane's scrambling starts (23 bits, not nothing): no two lanes
    the same."""
    return 1 + (0x2AAAAB + 0x1F3D5B * lane) % 0x7FFFFE


def start(lane):
    """The 58 bits a lane's scrambling starts from, the first sent the lowest:
    58 steps of x^23 + x^18 + 1 from the lane's seed."""
    reg, out = seed(lane), 0
    for i in range(58):
        bit = ((reg >> 22) ^ (reg >> 17)) & 1
        out |= bit << i
        reg = ((reg << 1) | bit) & 0x7FFFFF
    return out


def residue(crc):
    """What a check of `crc` bits is left at when it has run over a frame that
    is right, the frame's own check with it: the same whatever the frame
    carried (crc_bits sends the register's complement, the highest bit
    first, so each of those bits shifts it and adds the polynomial)."""
    poly, top, mask, reg = POLYS[crc], 1 << (crc - 1), (1 << crc) - 1, 0
    for _ in range(crc):                    # a register of nothing, and its complement after it
        fb = not reg & top
        reg = (reg << 1) & mask
        if fb:
            reg ^= poly
    return reg


_DISTANCE = {}


def distance(crc, bits):
    """The fewest wrong bits in a frame of `bits` (payload, header and check)
    that can pass a check of `crc` bits: found by looking, not taken from a
    table.  6 says six at the least.

    A pattern of wrong bits passes when the remainders of its places (x^i
    modulo the polynomial) XOR to nothing.  Two places with one remainder
    are a pattern of two; a pair's XOR that is a single place's, of three;
    two pairs with one XOR, of four.  The four polynomials here have x + 1
    as a factor (an even number of terms), which no odd number of wrong
    bits passes: so with none of two or four it is six.  Frames of more than
    4096 bits are not searched for patterns of four: they are taken to have
    them."""
    key = (crc, bits)
    if key in _DISTANCE:
        return _DISTANCE[key]
    import numpy as np
    full = POLYS[crc] | (1 << crc)
    even = bin(full).count("1") % 2 == 0
    syn, r = [], 1
    for _ in range(bits):
        syn.append(r)
        r <<= 1
        if r >> crc:
            r ^= full
    a = np.array(syn, dtype=np.uint64)
    if len(np.unique(a)) < bits:
        d = 2
    elif bits > 4096:
        d = 4 if even else 3
    else:
        i, j = np.triu_indices(bits, 1)
        pairs = a[i] ^ a[j]
        if not even and np.isin(pairs, a).any():
            d = 3
        else:
            pairs.sort()
            d = 4 if (pairs[1:] == pairs[:-1]).any() else (6 if even else 5)
    _DISTANCE[key] = d
    return d


def p_frame(ber, repair, blocks):
    """The chance that a frame arrives wrong, from a lane's error rate after
    its repair: one of its blocks has a pair of bits bad together (two wrong
    bits a block, so the error rate times half a block's bits)."""
    p = min(1.0, ber * (repair + 1) / 2.0)
    return 1.0 if p >= 1.0 else -math.expm1(blocks * math.log1p(-p))


def unseen(ber, lay, pairs=False):
    """(chance, bits): the chance that a frame arrives wrong and passes its
    check all the same, and how many of its bits are then taken for wrong.

    A check of c bits is sure of two things: of every pattern of fewer wrong
    bits than its distance, and of every pattern whose wrong bits all lie
    within c bits of one another.  Of the other patterns one in 2^(c - 1)
    is taken to pass (half of all patterns, those of an odd number of bits,
    never do).

    What a block that the repair got wrong looks like decides which of the
    two counts.  With noise that is new for every bit it has two wrong bits
    (repair.py), and a frame that can pass has distance / 2 such blocks at
    once (pairs True).  With noise that is the same for the whole block, as
    the slow noise is taken to be, the block may have any number of wrong
    bits: then a check at least as long as a block's data is sure of every
    frame with one wrong block, and a shorter one of none.  That is what is
    reckoned unless `pairs` says otherwise, with half a block's bits counted
    wrong for each wrong block."""
    n = lay["repair"]
    if pairs:
        k = (distance(lay["crc"], lay["bits"]) + 1) // 2
        bits = 2 * k
    else:
        k = 2 if lay["crc"] >= n else 1
        bits = k * n // 2
    lam = lay["blocks"] * min(1.0, ber * (n + 1) / 2.0)
    if lam <= 0.0:
        return 0.0, bits
    # the chance of k wrong blocks or more, summed from the first term (they fall off fast)
    term = math.exp(-lam + k * math.log(lam) - math.lgamma(k + 1.0))
    total, j = 0.0, k
    while term > 0.0 and j < k + 200:
        total += term
        j += 1
        term *= lam / j
        if term < total * 1e-17:
            break
    return min(1.0, total) * 2.0 ** -(lay["crc"] - 1), bits


def reckon(ber, lay, lanes, pairs=False):
    """What the frames make of lanes whose error rate after repair is `ber`,
    `lanes` of them carrying data: dict(p_frame, p_row, share: the part of
    the rows sent that are new, data: the part of the line's bits that are
    data delivered, unseen: the chance a frame passes wrong, delivered: the
    error rate of what is delivered, distance).  pairs: as for unseen()."""
    pf = p_frame(ber, lay["repair"], lay["blocks"])
    part, p_row = share(pf, lanes, lay["window"])
    chance, bits = unseen(ber, lay, pairs)
    return dict(p_frame=pf, p_row=p_row, share=part, data=part * lay["payload"] / lay["line"], unseen=chance,
                delivered=chance * bits / lay["payload"], distance=distance(lay["crc"], lay["bits"]))


_TARGETS = {}


def lane_target(ber, lay, lanes, again, pairs=False):
    """The largest error rate a lane may have after its repair for the frames
    to deliver no more than `ber` of their data wrong and to send no more
    than `again` of their rows twice.  pairs: as for unseen()."""
    key = (ber, lay["repair"], lay["blocks"], lay["crc"], lay["window"], lanes, again, pairs)
    if key not in _TARGETS:
        lo, hi = 1e-300, 0.1
        for _ in range(80):
            mid = math.sqrt(lo * hi)
            got = reckon(mid, lay, lanes, pairs)
            if got["delivered"] <= ber and got["p_row"] <= again:
                lo = mid
            else:
                hi = mid
        _TARGETS[key] = lo
    return _TARGETS[key]


def rows_needed(lay, late):
    """The rows that are on their way when a row that failed is asked for
    again, at the most: what `window` must be, for ends whose frames reach
    one another `late` bits after they were made (the serializer, the line,
    the repair).  A row is made a block before it goes; it is looked at when
    its last bit is in; the other end's next row carries the answer, and is
    looked at when its last bit is in; and the row after that goes back."""
    a = 1.0 + 1.0 / lay["blocks"] + late / float(lay["line"])
    return int(math.floor(2.0 * a + 2.0))


def share(p_frame, lanes, window):
    """The part of the rows sent that are new ones, when each frame fails
    with chance `p_frame` and a row of `lanes` frames is sent again, with
    the `window - 1` after it, if any of them does; and the chance that a
    row fails: (share, p_row)."""
    p_row = -math.expm1(lanes * math.log1p(-p_frame)) if p_frame < 1.0 else 1.0
    return ((1.0 - p_row) / (1.0 + (window - 1.0) * p_row) if p_row < 1.0 else 0.0), p_row
