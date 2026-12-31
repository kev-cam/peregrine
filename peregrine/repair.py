# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Worst-margin repair: what flipping a block's least certain bit buys.

With `repair` the transmitter sends, after every `repair` bits of data, one
more: their parity.  As a block goes by, the receiver keeps the place of the
bit whose two matchers read most alike, the decision with the least margin.
If the parity fails at the end of the block it flips that bit.  (This is
Wagner's decoding of a single-parity-check code, with the matchers' own
readings as the measure of how sure a bit is.)

Call a bit's decision statistic x: positive when the bit is decided right,
and as large as its margin.  One wrong bit is repaired when it is also the
least certain, |x| under every other bit's.  So a block comes out wrong only
when two of its bits are bad together,

    x_i + x_j < 0   for some pair of its bits,

and then it has two wrong bits: two raw errors, which the parity does not
see, or one raw error and the bit flipped in its place.  With n bits in a
block and noise that is new for every bit, the error rate after repair is
therefore about (n - 1) times the chance that one pair fails, and a pair's
sum has twice the margin on only root two times the noise: where the raw
rate is Q(q), the repaired one is near (n - 1) Q(root 2 q).

Three things take from that, and are counted here:

  common noise    Noise that is the same for all the bits of a block does not
                  average in a pair's sum.  It moves every bit's statistic by
                  that bit's own sensitivity to the line's level, which has
                  one sign for a one and the other for a zero: so it cancels
                  in a pair of unlike bits and adds in a pair of like ones.
  the next bit    A lane whose templates know the symbol before reads the bit
                  after a wrong one with the other history's matchers.  That
                  bit's margin there is what its pair with the wrong bit has:
                  the pair fails when the first bit is wrong and the second,
                  read that way, is less sure than it or wrong as well.
  the keeper      The least margin so far is held on a capacitor and compared
                  with each new one: the hold's and the comparator's noise are
                  in every comparison.

Patterns differ in margin, and the pairs that matter are those of the worst
few.  The worst are counted one by one and the rest in groups, each group as
its worst member.
"""

import math

import numpy as np
from scipy.special import erfc, ndtr

ALONE = 48              # least-margin patterns counted one by one
GROUPS = 48             # groups the others are put in


def qfunc(x):
    return 0.5 * erfc(np.asarray(x) / math.sqrt(2.0))


def spots(count, alone=None, groups=None):
    """(places, numbers): of `count` patterns in order of margin, least
    first, the places of those that stand for all of them and how many
    patterns each stands for (itself and those after it up to the next)."""
    alone, groups = ALONE if alone is None else alone, GROUPS if groups is None else groups
    if count <= alone + groups:
        return np.arange(count), np.ones(count)
    edges = alone + (np.arange(groups + 1) * (count - alone)) // groups
    return (np.concatenate([np.arange(alone), edges[:-1]]),
            np.concatenate([np.ones(alone), np.diff(edges).astype(float)]))


def reduce(m, var, lev, total=None, alone=None, groups=None):
    """The patterns of a bit as a few that stand for them: (margin, variance,
    sensitivity to the level, weight), along the last axis.

    m, var, lev: each pattern's margin, the variance of its statistic and
    how far a volt on the line's level moves it (rows of patterns: one row a
    lane).  total: how many patterns there are in all, when m holds only the
    worst of them (the others are then left out, as too sure to count).
    alone, groups: how many are counted one by one and in how many groups
    the rest (the module's defaults: within a factor 1.4 of counting every
    pair of the UCIe scenarios' patterns, on the safe side).
    """
    m, var = np.asarray(m, float), np.asarray(var, float)
    lev = np.broadcast_to(np.asarray(lev, float), m.shape)
    order = np.argsort(m / np.sqrt(np.maximum(var, 1e-300)), axis=-1)
    place, number = spots(m.shape[-1], alone, groups)
    pick = order[..., place]
    return (np.take_along_axis(m, pick, -1), np.take_along_axis(var, pick, -1),
            np.take_along_axis(lev, pick, -1), number / float(total or m.shape[-1]))


def pairs(one, other, v_common=0.0, v_keep=0.0):
    """Chance that two bits' statistics sum to less than nothing, the first
    drawn from the patterns `one` and the second from `other` (each as
    reduce() gives them).  v_common: variance of the level noise the two
    share.  v_keep: variance the keeper adds to their comparison."""
    m1, v1, l1, w1 = one
    m2, v2, l2, w2 = other
    var = (v1[..., :, None] + v2[..., None, :] + v_keep
           + 2.0 * v_common * l1[..., :, None] * l2[..., None, :])
    q = (m1[..., :, None] + m2[..., None, :]) / np.sqrt(np.maximum(var, 1e-300))
    return (w1[:, None] * w2[None, :] * qfunc(q)).sum(axis=(-2, -1))


_LAGUERRE = np.polynomial.laguerre.laggauss(16)


def wrong_then_next(one, other, v_common=0.0, v_keep=0.0):
    """Chance that a bit is decided wrong and the bit after it, read with the
    other history's matchers, is less sure than it or wrong too: x < 0 and
    x + y < 0, x drawn from the patterns `one` and y from `other` (as
    reduce() gives them, `other` being the patterns read that way).

    For each pair of patterns it is an integral over how wrong the first bit
    is, which falls off as exp(-x margin / variance): sixteen points of
    Gauss-Laguerre quadrature.  Given the first bit, the second has what the
    two share of the common noise taken out of its variance and put on its
    mean.
    """
    m1, v1, l1, w1 = one
    m2, v2, l2, w2 = other
    t, g = _LAGUERRE
    q = m1 / np.sqrt(np.maximum(v1, 1e-300))
    ok = q > 0.5                                    # (a pattern that is wrong half the time is no margin)
    qs = np.where(ok, q, 1.0)
    cov = v_common * l1[..., :, None] * l2[..., None, :]
    slope = cov / np.maximum(v1[..., :, None], 1e-300)
    sd = np.sqrt(np.maximum(v2[..., None, :] - cov * slope + v_keep, 1e-300))
    # The first bit wrong by u = t * variance / margin, for each quadrature point.
    u = t * (np.where(ok, v1 / np.maximum(m1, 1e-300), 0.0))[..., None]
    less = ndtr((u[..., :, None, :] * (1.0 + slope[..., None]) + (slope * m1[..., :, None] - m2[..., None, :])[..., None])
                / sd[..., None])
    damp = g * np.exp(-t * t / (2.0 * qs[..., None] ** 2))
    each = (np.exp(-0.5 * qs * qs) / (qs * math.sqrt(2.0 * math.pi)))[..., :, None] * (less * damp[..., :, None, :]).sum(axis=-1)
    # Without a margin to speak of: no more than the chance of the first bit wrong.
    each = np.where(ok[..., :, None], each, qfunc(q)[..., :, None])
    return (w1[:, None] * w2[None, :] * each).sum(axis=(-2, -1))


def after(n, raw, same, nxt=None):
    """Error rate after repair, for blocks of n bits (the parity among them).

    raw: the rate before.  same: pairs() of two bits each read with its own
    history's matchers.  nxt: wrong_then_next() of a bit and the one after
    it (None: the templates know no history).

    A block with a failed pair has two wrong bits.  Of a block's n (n - 1) / 2
    pairs, n - 1 are of neighbours.  A pair of neighbours fails in two ways:
    the second bit is the wrong one, which is half of `same`; or the first
    is, and then the second is read with the other matchers, which is `nxt`.
    Never taken as worse than no repair: where it would be (noise common to
    the whole block and all the bits alike), the parity fails for most blocks
    with an error and the flip is of one bit among many.
    """
    raw, same = np.asarray(raw, float), np.asarray(same, float)
    if nxt is None:
        fail = 0.5 * n * (n - 1) * same
    else:
        fail = 0.5 * (n - 1) * (n - 1) * same + (n - 1) * np.asarray(nxt, float)
    return np.minimum(raw, 2.0 * fail / n)


def sure(ber):
    """A bit error rate as a margin in sigma: the q with Q(q) = ber."""
    from scipy.special import ndtri
    ber = np.asarray(ber, float)
    return -ndtri(np.clip(ber, 1e-300, 0.5))


def repaired(n, ber, swing=1.0):
    """The share of blocks of n bits (the parity among them) in which the
    repair turns a bit over, on a lane whose error rate after the repair is
    `ber`, if the noise is new for every bit and all the bits have one
    margin.  The rate on the line is then Q(q) where (n - 1) Q(root 2 q) is
    `ber` (the rule at the top), and a bit is turned over in every block
    whose parity fails: one with an odd number of wrong bits.  swing: for
    the same lane with so many times the swing it has at `ber`, its margin
    with it and the noise as it was.

    It is what a connection can count while nothing is yet lost: the blocks
    repaired are many times the blocks that come out wrong."""
    raw = float(qfunc(swing * sure(ber / (n - 1.0)) / math.sqrt(2.0)))
    return -0.5 * math.expm1(n * math.log1p(-2.0 * raw)) if raw < 0.5 else 0.5


# ---------------------------------------------------------------------------
# The simulated link: its testbench puts a known noise on each lane's line.

NOISE_BITS = 16         # coin tosses summed for each symbol's noise


def bench_noise():
    """(values, chances) of the testbench's noise for a symbol, in its steps:
    NOISE_BITS coin tosses, less half of them.  Its rms is
    sqrt(NOISE_BITS) / 2 steps."""
    k = np.arange(NOISE_BITS + 1)
    p = np.array([math.comb(NOISE_BITS, int(i)) for i in k], float) / 2.0 ** NOISE_BITS
    return k - NOISE_BITS / 2.0, p


def _draws(x):
    """Every (pattern, noise value) of a bit: its statistic and its chance,
    in order of the statistic.  x: a row a pattern, a column a noise value."""
    _, p = bench_noise()
    x = np.asarray(x, float)
    w = (np.ones(len(x))[:, None] / len(x) * p[None, :]).ravel()
    order = np.argsort(x.ravel())
    return x.ravel()[order], w[order]


def _sum_below_zero(one, other, wrong_first=False):
    """Chance that a draw of `one` and a draw of `other` sum to less than
    nothing; wrong_first: and that the draw of `one` is itself below nothing."""
    x1, w1 = one
    x2, w2 = other
    if wrong_first:
        x1, w1 = x1[x1 < 0], w1[x1 < 0]
    below = np.concatenate([[0.0], np.cumsum(w2)])
    return float((w1 * below[np.searchsorted(x2, -x1, side="left")]).sum())


def with_bench_noise(n, x, x_next=None):
    """(error rate on the line, rate after repair) of a lane whose only noise
    is the testbench's: exactly, pattern by pattern and noise value by value.

    x: every pattern's decision statistic at each value of the noise (a row
    a pattern, a column a value of bench_noise()).  x_next: the same for a
    bit read with the other history's matchers (None: no history).
    """
    own = _draws(x)
    raw = float(own[1][own[0] < 0].sum())
    same = _sum_below_zero(own, own)
    nxt = None if x_next is None else _sum_below_zero(own, _draws(x_next), wrong_first=True)
    return raw, float(after(n, raw, same, nxt))
