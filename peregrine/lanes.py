# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""A module of lanes on one alignment, and what its matchers' errors do.

A lane's receiver reads each matcher's mismatch through its own circuit, so
each reading has an offset and a gain error of its own:

    reading = (1 + gain error) * k_int * mismatch + offset

Two things follow from them.  The decision compares two readings, so their
errors come off its margin.  And the timing detector is the difference
between two matchers' readings (the rising-edge one and the falling-edge
one), so an offset between those two moves the lock point.  The gain
detector compares one matcher with itself at the two ends of the amplitude
dither, and offsets drop out of it.

In a module the lanes share one timing generator and one pair of alignment
loops.  Every lane adds its detectors to the shared loops, so the lock point
is where their sum is zero: the lanes' offsets average, and each lane then
sits off the shared lock by its own skew and its own swing.  With a loop to
itself a lane takes out its own skew, and gets the whole of its own offset.

A lane can instead keep its own timing by moving its window a little late
and a little early in turn and stepping towards the lesser mismatch.  That
compares one matcher with itself, like the gain detector, so offsets drop out
of it too; then the module needs no timing loop, and what it costs is that
the window is never still.

This module tabulates a lane's mismatches against the window position once,
and from the tables works out, for any set of errors, where the loops settle
and what margin each lane keeps: for the module that is written out (drawn
from mm_seed), and for mm_trials more, to say how many modules would work.
"""

import dataclasses
import functools
import math

import numpy as np
from scipy.signal import fftconvolve

from . import channel, repair
from .engine import _Eval, _margins, _used_templates, qfunc, receiver_noise

STEP = 2                # samples between tabulated window positions
KEEP = 16               # patterns kept for each matcher at each position: the least margins
READ_SYMBOLS = 8192     # random symbols a lane's readings are measured over
READ_SEED = 20261222    # their stream: a design's figures do not move with mm_seed
PAIR_ALONE = 16         # patterns of a lane whose pairs a repair counts one by one,
PAIR_GROUPS = 16        # and groups the others it keeps are put in


def matcher_index(history, ctx, sym):
    """Position of a matcher in a lane's lists of offsets and gain errors."""
    return (2 * ctx + sym) if history else sym


class Tables:
    """One line's mismatches, noise and crosstalk against the window position,
    for templates of unit gain.  Positions are in samples from the lock point
    of the design; the tables reach three eighths of a symbol either way."""

    def __init__(self, design, levels, tau_idx, lock_shift, lane):
        s = design.spec
        if lane == channel.design_lane(s):
            d = design
        else:
            pulse, xpulses, _ = channel.symbol_responses(s, design.osr, design.t_ctl, lane)
            d = dataclasses.replace(design, pulse=pulse, xpulses=xpulses)
        # The line's part of the noise only: the receiver's own is a voltage
        # at the integrators and does not grow with the template gain, so
        # the module adds it where it takes the margins.
        d = dataclasses.replace(d, v_rx=0.0)
        ev = _Eval(d, tau_idx)
        unit = _used_templates(d, levels)
        w, dt, osr = d.weights, d.dt, d.osr
        half = 3 * osr // 8
        self.shifts = np.arange(-half, half + 1, STEP)
        self.reach = half
        ctx = ev.prev if s.history else np.zeros(len(ev.cur), int)
        cur = ev.cur
        npat = len(cur)
        ur = np.stack([unit[(c, y)] for c, y in zip(ctx, cur)])
        uw = np.stack([unit[(c, 1 - y)] for c, y in zip(ctx, cur)])
        c_r = (w * ur * ur).sum(axis=1) * dt
        c_w = (w * uw * uw).sum(axis=1) * dt
        # With repair, the bit after a wrong one counts as well: it is read
        # with the matchers of the other history (`o`: the same tables for them).
        other = bool(s.repair and s.history)
        if other:
            uro = np.stack([unit[(1 - c, y)] for c, y in zip(ctx, cur)])
            uwo = np.stack([unit[(1 - c, 1 - y)] for c, y in zip(ctx, cur)])
            c_ro = (w * uro * uro).sum(axis=1) * dt
            c_wo = (w * uwo * uwo).sum(axis=1) * dt
        a, b_r, b_w, sig, xt, lev = [], [], [], [], [], []
        b_ro, b_wo, sig_o, xt_o, lev_o = [], [], [], [], []
        for k in self.shifts:
            rows, _ = ev.rows(lock_shift + int(k))
            a.append((w * rows * rows).sum(axis=1) * dt)
            b_r.append((w * rows * ur).sum(axis=1) * dt)
            b_w.append((w * rows * uw).sum(axis=1) * dt)
            _, sg, _, x, lv = _margins(ev, d, unit, lock_shift + int(k))
            sig.append(sg)
            xt.append(x)
            lev.append(lv)
            if other:
                b_ro.append((w * rows * uro).sum(axis=1) * dt)
                b_wo.append((w * rows * uwo).sum(axis=1) * dt)
                _, sg, _, x, lv = _margins(ev, d, unit, lock_shift + int(k), other=True)
                sig_o.append(sg)
                xt_o.append(x)
                lev_o.append(lv)
        a, b_r, b_w, sig, xt, lev = (np.array(v) for v in (a, b_r, b_w, sig, xt, lev))

        # The timing and gain detectors: the mean mismatch of the falling and
        # of the rising edges, each against its own matcher's template.
        self.det = {}
        f_key, r_key = ((1, 0), (0, 1)) if s.history else ((0, 0), (0, 1))
        for name, sel, key in (("f", (ev.prev == 1) & (cur == 0), f_key),
                               ("r", (ev.prev == 0) & (cur == 1), r_key)):
            self.det[name] = (a[:, sel].mean(axis=1), b_r[:, sel].mean(axis=1), float(c_r[sel][0]),
                              matcher_index(s.history, *key))

        # The decision: only the patterns that can come out worst are kept.
        q0 = (a - 2 * b_w + c_w - (a - 2 * b_r + c_r) - xt) / np.maximum(sig, 1e-300)
        ranked = [q0]
        if other:
            b_ro, b_wo, sig_o, xt_o, lev_o = (np.array(v) for v in (b_ro, b_wo, sig_o, xt_o, lev_o))
            ranked.append((a - 2 * b_wo + c_wo - (a - 2 * b_ro + c_ro) - xt_o) / np.maximum(sig_o, 1e-300))
        keep = set()
        for q in ranked:
            for c in sorted(set(ctx)):
                for y in (0, 1):
                    idx = np.nonzero((ctx == c) & (cur == y))[0]
                    for row in q[:, idx]:
                        keep.update(idx[np.argsort(row)[:KEEP]].tolist())
        keep = np.array(sorted(keep))
        self.npat = npat
        self.a, self.b_r, self.b_w, self.sig, self.xt, self.lev = (
            v[:, keep] for v in (a, b_r, b_w, sig, xt, lev))
        self.c_r, self.c_w = c_r[keep], c_w[keep]
        self.m_r = np.array([matcher_index(s.history, c, y) for c, y in zip(ctx[keep], cur[keep])])
        self.m_w = np.array([matcher_index(s.history, c, 1 - y) for c, y in zip(ctx[keep], cur[keep])])
        self.o = None
        if other:
            self.o = dict(
                b_r=b_ro[:, keep], b_w=b_wo[:, keep], sig=sig_o[:, keep], xt=xt_o[:, keep],
                lev=lev_o[:, keep], c_r=c_ro[keep], c_w=c_wo[keep],
                m_r=np.array([matcher_index(s.history, 1 - c, y) for c, y in zip(ctx[keep], cur[keep])]),
                m_w=np.array([matcher_index(s.history, 1 - c, 1 - y) for c, y in zip(ctx[keep], cur[keep])]))
        self._line = (d, unit, tau_idx + lock_shift, f_key, r_key)
        self.read = None

    def measure(self, gain, eps, own=0.0):
        """How an edge's matched reading scatters from symbol to symbol.

        A lane's trim detector compares readings taken on different symbols,
        late ones with early ones, so what changes a reading from one symbol
        to the next is noise to it: the data before the edge, the other
        lines' data, the line's noise, and which half of the amplitude dither
        the symbol was matched with.  Random data is put through this line
        and the others, and the matched mismatch of every falling and every
        rising edge is taken at each tabulated window position.  Kept, for
        each kind of edge: the variance of a reading, and how much the mean
        is over the tables' (the other lines' crosstalk and the noise put
        energy in the window that the tables, of this line's own data, do
        not have; where that changes with the position it moves the lock).
        `own` is the variance the receiver's own circuits give a reading (the
        matcher's noise and that of the hold that keeps it), in (V^2 s)^2.
        """
        d, unit, start, f_key, r_key = self._line
        s, osr, dt, w = d.spec, d.osr, d.dt, d.weights
        n = READ_SYMBOLS
        rs = np.random.RandomState(READ_SEED)

        def wave(pulse):
            up = np.zeros(n * osr)
            up[::osr] = 2.0 * rs.randint(0, 2, n) - 1.0
            return up[::osr] > 0, fftconvolve(up, pulse)[:n * osr]

        bits, y = wave(d.pulse)
        y += d.v_dc
        for x in d.xpulses:
            y += wave(x)[1]
        y += np.repeat(rs.normal(0.0, s.noise_slow, n), osr)
        y += rs.normal(0.0, s.noise_density / math.sqrt(2.0 * dt), n * osr)
        # Symbols with the whole of the line's memory behind them, and their
        # windows inside the waveform wherever the window is put.
        i = np.arange(len(d.pulse) // osr + 2, n - 2)
        prev, cur = bits[i - 1], bits[i]
        g_all = gain * (1.0 + eps * np.where(i % 2, 1.0, -1.0))
        t = np.arange(osr)[None, :]
        self.read = {}
        for name, sel, key in (("f", prev & ~cur, f_key), ("r", ~prev & cur, r_key)):
            u, g, first = unit[key], g_all[sel], i[sel] * osr + start
            c = (w * u * u).sum() * dt
            mean, var = [], []
            for k in self.shifts:
                win = y[(first + int(k))[:, None] + t]
                r = ((w * win * win).sum(axis=1) - 2.0 * g * (w * win * u).sum(axis=1)) * dt + g * g * c
                mean.append(r.mean())
                var.append(r.var())
            a, b, c, _ = self.det[name]
            table = a - 2.0 * gain * b + gain * gain * (1.0 + eps * eps) * c
            self.read[name] = (np.array(mean) - table, np.array(var) + own)

    def scatter(self, shift):
        """(what the mean of the two edges' readings is over the tables',
        the variance of a reading of each added) at window positions `shift`."""
        i, f = self._where(np.asarray(shift, float))
        over, var = 0.0, 0.0
        for name in ("f", "r"):
            m, v = self.read[name]
            over = over + m[i] * (1.0 - f) + m[i + 1] * f
            var = var + v[i] * (1.0 - f) + v[i + 1] * f
        return over, var

    def _where(self, shift):
        x = (np.clip(shift, -self.reach, self.reach) + self.reach) / STEP
        i = np.clip(np.floor(x).astype(int), 0, len(self.shifts) - 2)
        return i, x - i

    def at(self, table, shift):
        """Rows of a pattern table at the window positions `shift` (one row each)."""
        i, f = self._where(np.asarray(shift, float))
        return table[i] * (1.0 - f)[..., None] + table[i + 1] * f[..., None]

    def edge(self, name, shift):
        """(A, B, C, matcher) of the falling ('f') or rising ('r') edges at `shift`."""
        a, b, c, m = self.det[name]
        i, f = self._where(np.asarray(shift, float))
        return a[i] * (1.0 - f) + a[i + 1] * f, b[i] * (1.0 - f) + b[i + 1] * f, c, m


def _falling_zero(x, y):
    """For each row of y(x): the zero nearest x = 0 through which y falls,
    and whether there is one."""
    y0, y1 = y[:, :-1], y[:, 1:]
    hit = (y0 > 0) & (y1 <= 0)
    with np.errstate(divide="ignore", invalid="ignore"):
        z = x[:-1] + y0 * (x[1:] - x[:-1]) / (y0 - y1)
    z = np.where(hit, z, np.inf)
    j = np.argmin(np.abs(z), axis=1)
    z = z[np.arange(len(y)), j]
    ok = np.isfinite(z)
    return np.where(ok, z, 0.0), ok


@functools.lru_cache(maxsize=None)
def hold_variance(navg):
    """Variance of what one hold of a lane's trim detector adds to a verdict,
    for readings of unit variance, as the walk over the codes feels it.

    The detector gathers, over the navg symbols of a verdict, the difference
    of its holds: so a hold counts by its average over them.  The hold is
    given a new reading on two symbols in eight (the two that count of the
    four its place has in turn with the other place), when the edge is of
    its direction: one time in four.  Between readings it keeps the last,
    from the verdict before if need be.  Many such holds are run here.

    What a hold keeps over from one verdict to the next makes successive
    verdicts alike (correlation r), so the walk runs on in one direction more
    than verdicts of that variance alone would have it: by as much as
    independent verdicts of (1 + r) / (1 - r) times the variance.  That is
    what is returned; an emulation of the whole trainer agrees with it
    (tests/test_engine.py).
    """
    rs = np.random.RandomState(READ_SEED + navg)
    chains = 20000
    h = rs.normal(size=chains)
    last = None
    for _ in range(5):
        before, acc = last, np.zeros(chains)
        for n in range(navg):
            if (n // 4) % 2 == 0 and n % 4 >= 2:
                h = np.where(rs.random_sample(chains) < 0.25, rs.normal(size=chains), h)
            acc += h
        last = acc / navg
    r = float(np.corrcoef(before, last)[0, 1])
    return float(last.var()) * (1.0 + r) / (1.0 - r)


def _stationary(p_up):
    """How often a loop is on each code (columns), when from a code it steps
    to the one before with probability p_up and to the next otherwise, and
    stays where it is at either end."""
    tiny = 1e-300
    ratio = np.log(np.maximum(1.0 - p_up[:, :-1], tiny)) - np.log(np.maximum(p_up[:, 1:], tiny))
    lp = np.concatenate([np.zeros((len(p_up), 1)), np.cumsum(ratio, axis=1)], axis=1)
    pi = np.exp(lp - lp.max(axis=1, keepdims=True))
    return pi / pi.sum(axis=1, keepdims=True)


def occupancy(p_up, votes):
    """How much of the time a trim loop is on each code (columns), when a
    verdict on a code is for the code before with probability p_up, and the
    code moves when the verdicts one way are `votes` more than the other.

    The votes are a walk from none to `votes` either way.  It ends at
    'earlier' with probability 1 / (1 + ((1 - p) / p) ^ votes), after `wait`
    verdicts on average (votes squared where the verdicts are a coin's), and
    the loop is on a code for as long as it waits there.
    """
    p_up = np.clip(p_up, 1e-300, 1.0 - 1e-16)
    p_dn = 1.0 - p_up
    with np.errstate(over="ignore"):
        step_up = 1.0 / (1.0 + (p_dn / p_up) ** votes)
    even = np.abs(p_dn - p_up) < 1e-9
    wait = np.where(even, votes * votes, votes * (1.0 - 2.0 * step_up) / np.where(even, 1.0, p_dn - p_up))
    p = _stationary(step_up) * wait
    return p / p.sum(axis=1, keepdims=True)


class Module:
    """The lanes of a module: their tables and what any set of errors gives."""

    def __init__(self, design, levels, tau_idx, lock_shift, g_lock, k_int, z_range, code0=0.0,
                 noiseless=False):
        """noiseless: the receiver's own circuits add no noise, as the
        behavioral blocks of the model do not: what a simulation is to be
        compared with."""
        s = design.spec
        self.spec, self.design = s, design
        self.n = s.lanes
        self.g_lock, self.k_int, self.eps = g_lock, k_int, s.gain_dither
        self.nm = 4 if s.history else 2
        mid = channel.design_lane(s)
        tabs = {mid: Tables(design, levels, tau_idx, lock_shift, mid)}
        # An end lane has one neighbour; the lanes between have two and are
        # taken to be alike.
        self.lane_tab = []
        for i in range(self.n):
            line = mid
            if self.n > 2 and channel.coupled(s) and i in (0, self.n - 1):
                line = 0 if i == 0 else self.n - 1
                if line not in tabs:
                    tabs[line] = tabs.get(self.n - 1 - line) or Tables(design, levels, tau_idx, lock_shift, line)
            self.lane_tab.append(line)
        self.tabs = tabs
        self.groups = [(t, np.array([i for i in range(self.n) if self.lane_tab[i] == line]))
                       for line, t in tabs.items()]
        self.k_skew = s.skew_left * design.osr
        # A lane's skew trim: codes -trim_n .. trim_n, each trim_step samples.
        self.trim_n, self.trim_step = s.trim_steps, s.trim_delay / design.dt
        # Lanes that follow their own timing have no delay control under
        # them: the window sits as designed code0 codes from the middle one.
        self.code0 = code0
        # The receiver's own noise: volts squared at a decision.
        self.rx = receiver_noise(s)
        if noiseless:
            self.rx = dict.fromkeys(self.rx, 0.0)
        # Of the slow noise on the line, what all the bits of a repair block share.
        self.v_common = s.repair_common * s.noise_slow ** 2
        if self.trim_n:
            # What a lane's trim detector has to tell late from early through.
            for t in set(tabs.values()):
                t.measure(g_lock, s.gain_dither, (self.rx["matcher"] + self.rx["hold"]) / k_int ** 2)
            self.hold_var = hold_variance(s.trim_avg)
        # Where the shared window can be put: the range of the delay control.
        lo, hi = (v / design.dt for v in z_range)
        self.zs = np.linspace(lo, hi, int(math.ceil((hi - lo) / STEP)) + 1)

    # -- errors ------------------------------------------------------------
    def draw(self, rs):
        """One module's errors: offsets and gain errors of every matcher, each
        lane's swing, and each lane at one end or the other of the lane skew."""
        s, n = self.spec, self.n
        off = rs.normal(0.0, 1.0, (n, self.nm)) * s.mm_offset
        gam = rs.normal(0.0, 1.0, (n, self.nm)) * s.mm_gain
        swing = 1.0 + rs.normal(0.0, 1.0, n) * s.mm_swing
        late = rs.choice([-1.0, 1.0], n) * s.lane_skew        # UI, data late (+) or early
        err = dict(off=off, gam=gam, swing=swing, late=late)
        if self.trim_n:
            # Which of the codes its training wanders over each lane is left on.
            err["luck"] = rs.uniform(size=n)
        return err

    def none(self):
        n = self.n
        return dict(off=np.zeros((n, self.nm)), gam=np.zeros((n, self.nm)), swing=np.ones(n),
                    late=np.zeros(n))

    # -- detectors ---------------------------------------------------------
    def _detect(self, tab, lanes, err, shift, gain):
        """(timing detector, gain numerator, gain denominator, matched
        mismatch) of some lanes, each at its own window position `shift` (any
        shape, lanes first) and template gain `gain`.  The detector is in
        V^2 s; the lock gain of a set of lanes is the sum of the numerators
        over that of the denominators.  The matched mismatch is the two edge
        matchers' readings together, without their offsets: what a lane sees
        fall and rise as its window is moved."""
        eps = self.eps
        ex = (slice(None),) + (None,) * (np.ndim(shift) - 1)
        swing = err["swing"][lanes][ex]
        out_p, num, den, both = 0.0, 0.0, 0.0, 0.0
        for name, sign in (("f", +1.0), ("r", -1.0)):
            a, b, c, m = tab.edge(name, shift)
            k = 1.0 + err["gam"][lanes, m][ex]
            mean = swing ** 2 * a - 2.0 * swing * gain * b + gain ** 2 * (1.0 + eps * eps) * c
            out_p = out_p + sign * (k * mean + err["off"][lanes, m][ex] / self.k_int)
            num = num + k * swing * b
            den = den + k * c
            both = both + k * mean
        return out_p, num, den, both

    def lock(self, err, shared=True, trim=None):
        """Where the loops settle: (position of each lane's window from its
        own data's lock point in samples, template gain of each lane, locked).
        `trim` is each lane's own delay of the shared window, in samples."""
        n, zs = self.n, self.zs
        # A shared window at z is at z - late for a lane whose data is late,
        # and later by the lane's trim.
        own = (np.zeros(n) if trim is None else np.asarray(trim, float)) - err["late"] * self.design.osr
        gain = np.full(n, self.g_lock)
        z = np.zeros(n)
        ok = np.ones(n, bool)
        for _ in range(3):
            e = np.zeros((n, len(zs)))
            num, den = np.zeros(n), np.zeros(n)
            for tab, lanes in self.groups:
                pos = zs[None, :] + (own[lanes][:, None] if shared else 0.0)
                e[lanes] = self._detect(tab, lanes, err, pos, gain[lanes][:, None])[0]
            if shared:
                mean = e.mean(axis=0, keepdims=True)
                zz, good = _falling_zero(zs, mean)
                if not good[0]:
                    # No lock in the delay's range: the control sits at the
                    # end the detector pushes it to.
                    zz = np.array([zs[-1] if mean[0, -1] > 0 else zs[0]])
                z, ok = np.full(n, zz[0]) + own, np.full(n, good[0])
            else:
                z, ok = _falling_zero(zs, e)
            for tab, lanes in self.groups:
                _, num[lanes], den[lanes], _ = self._detect(tab, lanes, err, z[lanes], gain[lanes])
            gain = np.full(n, num.sum() / den.sum()) if shared else num / den
        return z, gain, ok

    def _walk(self, err, gain, base):
        """A lane's trim loop on every code: (codes, best, pi, num, den).

        With its window at a code, a lane compares the matched mismatch it
        reads trim_dither codes late with what it reads as many early, each
        averaged over trim_avg symbols: a verdict, earlier when late read
        more.  The readings are of the same matchers at both places, so their
        offsets, which are what misleads a timing loop, add the same to both
        and drop out.  They are of different symbols, though, and a reading
        scatters from one symbol to the next (Tables.measure), so near where
        the two read alike a verdict is as good as a coin's.  The code moves
        when the verdicts one way are trim_votes more than those the other
        way: far from its place that is soon, near it seldom, and the loop
        wanders over the few codes there.

        best: the first code at which a verdict for earlier is the likelier
        (the last code if there is none).  pi: how much of the time the loop
        is on each code.  num, den: the gain detector's sums over where the
        window is.
        `base` is where each lane's window is at code 0, in samples from its
        own data's lock point; `gain` its template gain.
        """
        s = self.spec
        top = self.trim_n - s.trim_dither
        codes = np.arange(-top, top + 1)
        best = np.zeros(self.n, int)
        pi = np.zeros((self.n, len(codes)))
        num, den = np.zeros(self.n), np.zeros(self.n)
        for tab, lanes in self.groups:
            more, var, nu, de = 0.0, 0.0, 0.0, 0.0
            for sign in (+1, -1):
                pos = base[lanes][:, None] + (codes[None, :] + sign * s.trim_dither) * self.trim_step
                _, n1, d1, both = self._detect(tab, lanes, err, pos, gain[lanes][:, None])
                over, v = tab.scatter(pos)
                more = more + sign * (both + over)
                var = var + v
                nu, de = nu + n1, de + d1
            p_up = qfunc(-more / np.sqrt(self.hold_var * var))
            earlier = p_up >= 0.5
            best[lanes] = np.where(earlier.any(axis=1), codes[np.argmax(earlier, axis=1)], top)
            p = occupancy(p_up, s.trim_votes)
            pi[lanes] = p
            num[lanes], den[lanes] = (p * nu).sum(axis=1), (p * de).sum(axis=1)
        return codes, best, pi, num, den

    @staticmethod
    def spread(codes, pi, least=0.005):
        """The lowest and the highest code each loop is on at least `least`
        of the time."""
        on = pi >= least
        return codes[np.argmax(on, axis=1)], codes[pi.shape[1] - 1 - np.argmax(on[:, ::-1], axis=1)]

    def train(self, err):
        """Each lane's trim code, as its training leaves it.

        The lanes train with the shared loops held where they start, which
        leaves each lane's whole skew to its trim, so that the loops, once
        let go, have only the lanes' averaged errors to take.  When training
        stops a lane keeps the code its loop was on, one of those it wanders
        over: the one `luck` picks (a number from 0 to 1 for each lane, as
        draw() gives), or with none the first code at which a step earlier
        is the likelier.
        """
        codes, best, pi, _, _ = self._walk(err, np.full(self.n, self.g_lock), -err["late"] * self.design.osr)
        if "luck" not in err:
            return best
        at = (np.cumsum(pi, axis=1) < err["luck"][:, None]).sum(axis=1)
        return codes[np.minimum(at, len(codes) - 1)]

    def follow(self, err, shift=0.0):
        """The lanes keeping their own timing: (codes, best, pi, gain, base).

        The training loop of train(), left running: there is no shared
        timing loop, so a lane's code takes the whole of what its window is
        off by, its own skew and whatever all the lanes have in common
        (`shift`, samples the receiver's clock is late).  The gain loop is
        still the module's one, and sees the window wherever it goes.
        `base` is where each lane's window is at code 0.
        """
        base = shift - err["late"] * self.design.osr - self.code0 * self.trim_step
        gain = np.full(self.n, self.g_lock)
        for _ in range(3):
            codes, best, pi, num, den = self._walk(err, gain, base)
            gain = np.full(self.n, num.sum() / den.sum())
        return codes, best, pi, gain, base

    # -- decisions ---------------------------------------------------------
    def margins(self, err, z, gain):
        """(worst margin in sigma, BER, BER on the line) of each lane with its
        window at z and its templates at gain, at the worse end of the
        amplitude dither.  With repair the BER is the data's, after the
        repair of each block's least certain bit (repair.py); without, it is
        the line's."""
        n = self.n
        q_min, ber, raw = np.full(n, np.inf), np.zeros(n), np.zeros(n)
        for tab, lanes in self.groups:
            a, b_r, b_w, sig, xt = (tab.at(t, z[lanes]) for t in (tab.a, tab.b_r, tab.b_w, tab.sig, tab.xt))
            swing = err["swing"][lanes][:, None]

            def read(c_r, c_w, b_r, b_w, sig, xt, m_r, m_w, g):
                """Margin in volts and its variance, for the matchers m_r
                (the right symbol's) and m_w."""
                d_r = swing ** 2 * a - 2.0 * swing * g * b_r + g * g * c_r
                d_w = swing ** 2 * a - 2.0 * swing * g * b_w + g * g * c_w
                k_r, k_w = 1.0 + err["gam"][lanes][:, m_r], 1.0 + err["gam"][lanes][:, m_w]
                o_r, o_w = err["off"][lanes][:, m_r], err["off"][lanes][:, m_w]
                m = self.k_int * (k_w * d_w - k_r * d_r - g * xt) + (o_w - o_r)
                return m, (self.k_int * g * sig) ** 2 + self.rx["decision"]

            for sign in (+1.0, -1.0):
                g = (gain[lanes] * (1.0 + sign * self.eps))[:, None]
                m, var = read(tab.c_r, tab.c_w, b_r, b_w, sig, xt, tab.m_r, tab.m_w, g)
                q = m / np.maximum(np.sqrt(var), 1e-300)
                q_min[lanes] = np.minimum(q_min[lanes], q.min(axis=1))
                line = qfunc(q).sum(axis=1) / tab.npat
                raw[lanes] = np.maximum(raw[lanes], line)
                if self.spec.repair:
                    own = repair.reduce(m, var, self.k_int * g * tab.at(tab.lev, z[lanes]), tab.npat,
                                        PAIR_ALONE, PAIR_GROUPS)
                    same = repair.pairs(own, own, self.v_common, self.rx["keep"])
                    nxt = None
                    if tab.o:
                        o = tab.o
                        m2, var2 = read(o["c_r"], o["c_w"], tab.at(o["b_r"], z[lanes]), tab.at(o["b_w"], z[lanes]),
                                        tab.at(o["sig"], z[lanes]), tab.at(o["xt"], z[lanes]),
                                        o["m_r"], o["m_w"], g)
                        nxt = repair.wrong_then_next(own, repair.reduce(
                            m2, var2, self.k_int * g * tab.at(o["lev"], z[lanes]), tab.npat,
                            PAIR_ALONE, PAIR_GROUPS), self.v_common, self.rx["keep"])
                    line = repair.after(self.spec.block, line, same, nxt)
                ber[lanes] = np.maximum(ber[lanes], line)
        return q_min, ber, raw

    def run(self, err, how="shared"):
        """Lock and margins of one module: dict of per-lane arrays.

        how: "shared" (the lanes on one alignment), "trim" (the same, each
        lane with its skew trim set by train()), "own" (a loop to each lane)
        or "track" (each lane keeping its own timing by follow(); its error
        rate is the average over where its window goes).
        `moved` is how far the matchers' and swings' errors moved each
        lane's window from where it would settle without them.
        """
        shared = how != "own"
        clean = dict(self.none(), late=err["late"])
        if how == "track":
            # The window is at trim_dither codes either side of whatever code
            # the loop is on.  The error rate is the average over where it
            # is; the margin given is the least where it is a thousandth of
            # the time or more.
            dth = self.spec.trim_dither
            codes, best, pi, gain, base = self.follow(err)
            _, _, ref_pi, _, ref_base = self.follow(clean)
            q, ber, raw = np.full(self.n, np.inf), np.zeros(self.n), np.zeros(self.n)
            for j in range(-dth, len(codes) + dth):
                # Place j: of the code dth before it, late, and of the one dth after, early.
                share = np.zeros(self.n)
                for k in (j - dth, j + dth):
                    if 0 <= k < len(codes):
                        share += 0.5 * pi[:, k]
                if share.max() < 1e-30:
                    continue
                q1, b1, r1 = self.margins(err, base + (codes[0] + j) * self.trim_step, gain)
                ber += share * b1
                raw += share * r1
                q = np.where(share >= 1e-3, np.minimum(q, q1), q)
            lo, hi = self.spread(codes, pi)
            z = base + (pi * codes).sum(axis=1) * self.trim_step
            z_ref = ref_base + (ref_pi * codes).sum(axis=1) * self.trim_step
            return dict(z=z, gain=gain, locked=np.ones(self.n, bool), q=q, ber=ber, raw=raw,
                        moved=z - z_ref, code=best, lo=lo, hi=hi)
        code = self.train(err) if how == "trim" else np.zeros(self.n, int)
        ref_code = self.train(clean) if how == "trim" else code
        z, gain, ok = self.lock(err, shared, code * self.trim_step)
        q, ber, raw = self.margins(err, z, gain)
        q = np.where(ok, q, -np.inf)
        ber = np.where(ok, ber, 1.0)
        raw = np.where(ok, raw, 1.0)
        z_ref, _, _ = self.lock(clean, shared, ref_code * self.trim_step)
        lo = hi = code
        if how == "trim":
            codes, _, pi, _, _ = self._walk(err, np.full(self.n, self.g_lock), -err["late"] * self.design.osr)
            lo, hi = self.spread(codes, pi)
        return dict(z=z, gain=gain, locked=ok, q=q, ber=ber, raw=raw, moved=z - z_ref, code=code,
                    lo=lo, hi=hi)


def settle(design, codes):
    """Where the loops of the module that was written out settle with its
    lanes' trims at `codes`: (lock shift in seconds, template gain, locked)."""
    mod, err = _written(design)
    trim = np.asarray(codes, float) * mod.trim_step
    z, gain, ok = mod.lock(err, True, trim)
    return float((z + err["late"] * design.osr - trim)[0]) * design.dt, float(gain[0]), bool(ok.all())


def followed(design, late=0.0, noiseless=False):
    """The lanes of the module that was written out keeping their own timing,
    with the receiver's clock `late` seconds late: (first code of each lane
    at which a step earlier is the likelier, the lowest and the highest code
    each is on a two-hundredth of the time or more, template gain)."""
    mod, err = _written(design, noiseless)
    codes, best, pi, gain, _ = mod.follow(err, late / design.dt)
    lo, hi = mod.spread(codes, pi)
    return [int(c) for c in best], [int(c) for c in lo], [int(c) for c in hi], float(gain[0])


def trained(design, noiseless=False):
    """The trims of the module that was written out as training leaves them:
    (each lane's likeliest code, the lowest and the highest it may be left on)."""
    mod, err = _written(design, noiseless)
    res = mod.run(err, "trim")
    return [int(c) for c in res["code"]], [int(c) for c in res["lo"]], [int(c) for c in res["hi"]]


def bench_rates(design, count):
    """(error rate on the line, rate after repair) of each lane of the module
    that was written out, as its testbench simulates it with `count` counts of
    its noise source a step: the only noise the simulated blocks have.

    Every pattern's decision statistic is worked out at each value the noise
    can take, with the alignment where it starts (the run holds it there:
    the window as designed, each lane off it by its own skew), and with the
    lane's own matcher errors and swing; the two halves of the amplitude
    dither count alike.  The other lines' crosstalk is not in it: in the
    simulation that is whatever their data makes it.
    """
    s = design.spec
    mod, err = _written(design, noiseless=True)
    res = dict(z=-err["late"] * design.osr, gain=np.full(mod.n, mod.g_lock))
    values, _ = repair.bench_noise()
    delta = count * design.blocks["repair"]["nz_lsb"] * values
    out = []
    for i in range(mod.n):
        d, unit, start, _, _ = mod.tabs[mod.lane_tab[i]]._line
        ev = _Eval(d, start)
        rows, _ = ev.rows(int(round(float(res["z"][i]))))
        w, dt = d.weights, d.dt
        ctx = ev.prev if s.history else np.zeros(len(ev.cur), int)
        sw = float(err["swing"][i])
        a = (w * rows * rows).sum(axis=1) * dt * sw * sw
        r = (w * rows).sum(axis=1) * dt * sw
        area = w.sum() * dt

        def stat(other):
            both = []
            for sign in (+1.0, -1.0):
                g = float(res["gain"][i]) * (1.0 + sign * mod.eps)
                x = np.zeros((len(rows), len(delta)))
                for c in sorted(set(ctx)):
                    for y in (0, 1):
                        sel = (ctx == c) & (ev.cur == y)
                        read = []
                        for sym in (1 - y, y):                  # the wrong symbol's matcher, the right one's
                            key = ((1 - c) if other else c, sym)
                            u = unit[key]
                            d0 = a[sel] - 2.0 * g * sw * (w * rows[sel] * u).sum(axis=1) * dt \
                                + g * g * (w * u * u).sum() * dt
                            e = r[sel] - g * (w * u).sum() * dt
                            mi = matcher_index(s.history, *key)
                            read.append((1.0 + err["gam"][i, mi])
                                        * (d0[:, None] + 2.0 * delta[None, :] * e[:, None] + delta[None, :] ** 2 * area)
                                        * mod.k_int + err["off"][i, mi])
                        x[sel] = read[0] - read[1]
                both.append(x)
            return np.concatenate(both)

        out.append(repair.with_bench_noise(s.block, stat(False), stat(True) if s.history else None))
    return out


def _written(design, noiseless=False):
    """(Module, errors) of the module that was written out."""
    s, r, b = design.spec, design.report, design.blocks
    k_d = b["vcdl"]["k_d"]
    z_range = tuple((f * s.vdd - b["sync"]["vph0"]) * k_d for f in (0.12, 0.88))
    mod = Module(design, design.levels, int(round(design.tau / design.dt)),
                 int(round(r["lock_offset"] / design.dt)), r["gain_lock"], b["dint"]["k_int"], z_range,
                 b["tgen"].get("code0", 0.0), noiseless)
    blk = b["module"]
    return mod, {key: np.array(blk[key], float) for key in ("off", "gam", "swing", "late")}


def analyse(design, levels, tau_idx, lock_shift, g_lock, k_int, z_range, code0=0.0):
    """Report and block entries for a module of lanes and for matcher errors.

    z_range: how far the delay control can move the window from the design's
    lock point, (early, late) in seconds.
    code0: codes from the middle one at which a lane that keeps its own
    timing has its window as designed.
    Returns (report, blocks): the yield estimate with the lanes on one
    alignment and with a loop each, and the module that is written out.
    """
    s = design.spec
    mod = Module(design, levels, tau_idx, lock_shift, g_lock, k_int, z_range, code0)
    osr = design.osr
    target = s.lane_ber

    # --- the lanes as designed: no errors, every lane at an end of the skew ---
    clean = mod.none()
    nominal = {}
    for sign in (0.0, +1.0, -1.0):
        z = np.full(mod.n, sign * mod.k_skew)
        q, ber, raw = mod.margins(clean, z, np.full(mod.n, g_lock))
        for i in range(mod.n):
            if i not in nominal or q[i] < nominal[i][0]:
                nominal[i] = (float(q[i]), float(ber[i]), float(raw[i]))

    # --- many modules ----------------------------------------------------------
    # The legacy generator: its stream is fixed, so a record gives the same
    # module again whatever numpy is installed.
    trials = {}
    if s.mismatch or (s.lanes > 1 and s.lane_skew > 0):
        rs = np.random.RandomState(s.mm_seed + 1000003)
        errs = [mod.draw(rs) for _ in range(s.mm_trials)]
        names = ("shared", "trim", "own") if mod.trim_n else ("shared", "own")
        for name in names + (("track",) if s.track else ()):
            res = [mod.run(e, name) for e in errs]
            worst = np.array([r["q"].min() for r in res])
            bad_lane = np.array([(r["ber"] > target).mean() for r in res])
            moved = np.concatenate([r["moved"][r["locked"]] for r in res])
            locked = np.array([r["locked"].all() for r in res])
            trials[name] = dict(
                modules_ok=float(np.mean([bool((r["ber"] <= target).all()) for r in res])),
                lanes_ok=float(1.0 - bad_lane.mean()),
                # A module with a lane out of delay range counts as zero margin.
                worst_q_median=float(np.median(np.where(np.isfinite(worst), worst, 0.0))),
                worst_q_p01=float(np.percentile(np.where(np.isfinite(worst), worst, 0.0), 1)),
                lock_rms=float(np.sqrt(np.mean((moved / osr) ** 2))) if len(moved) else None,
                lost_lock=float(1.0 - locked.mean()))
            if name in ("trim", "track"):
                # Lanes whose best code is the last one: the trim has run out.
                trials[name]["at_end"] = float(np.mean(
                    [(np.abs(r["code"]) >= mod.trim_n - s.trim_dither).mean() for r in res]))

    # --- the module that is written out ---------------------------------------
    inst = mod.draw(np.random.RandomState(s.mm_seed)) if (s.mismatch or s.lane_skew > 0) else mod.none()
    # Its lanes' codes are given as the likeliest; a run will find them a
    # code or more away, within trim_lo to trim_hi.
    inst.pop("luck", None)
    if s.lanes == 1:
        inst["late"][:] = 0.0                     # a lane alone has nothing to be skewed against
    res = mod.run(inst, "track" if s.track else "trim" if mod.trim_n else "shared")
    # The shared window itself: a lane's position less its own skew and trim.
    # Lanes that keep their own timing share none.
    z_shared = 0.0 if s.track else float((res["z"] + inst["late"] * osr - res["code"] * mod.trim_step)[0])
    block = dict(
        lanes=s.lanes,
        off=[[float(v) for v in row] for row in inst["off"]],
        gam=[[float(v) for v in row] for row in inst["gam"]],
        swing=[float(v) for v in inst["swing"]],
        late=[float(v) for v in inst["late"]],
        trim=[int(v) for v in res["code"]],
        trim_lo=[int(v) for v in res["lo"]],
        trim_hi=[int(v) for v in res["hi"]],
        lock_shift=z_shared * design.dt,
        gain_lock=float(res["gain"][0]),
        locked=bool(res["locked"].all()),
        q=[float(v) for v in res["q"]],
        ber=[float(v) for v in res["ber"]],
        raw=[float(v) for v in res["raw"]])
    report = dict(
        lanes=s.lanes,
        nominal_q=[nominal[i][0] for i in range(mod.n)],
        nominal_ber=[nominal[i][1] for i in range(mod.n)],
        nominal_raw=[nominal[i][2] for i in range(mod.n)],
        trials=trials,
        instance=dict(lock_shift=block["lock_shift"], gain_lock=block["gain_lock"],
                      locked=block["locked"], q_min=float(min(block["q"])), ber=float(max(block["ber"])),
                      ber_raw=float(max(block["raw"])),
                      meets_ber=bool(block["locked"] and max(block["ber"]) <= target)))
    return report, block
