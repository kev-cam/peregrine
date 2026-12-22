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

This module tabulates a lane's mismatches against the window position once,
and from the tables works out, for any set of errors, where the loops settle
and what margin each lane keeps: for the module that is written out (drawn
from mm_seed), and for mm_trials more, to say how many modules would work.
"""

import dataclasses
import math

import numpy as np

from . import channel
from .engine import _Eval, _margins, _used_templates, qfunc

STEP = 2                # samples between tabulated window positions
KEEP = 16               # patterns kept for each matcher at each position: the least margins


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
        a, b_r, b_w, sig, xt = [], [], [], [], []
        for k in self.shifts:
            rows, _ = ev.rows(lock_shift + int(k))
            a.append((w * rows * rows).sum(axis=1) * dt)
            b_r.append((w * rows * ur).sum(axis=1) * dt)
            b_w.append((w * rows * uw).sum(axis=1) * dt)
            _, sg, _, x = _margins(ev, d, unit, lock_shift + int(k))
            sig.append(sg)
            xt.append(x)
        a, b_r, b_w, sig, xt = (np.array(v) for v in (a, b_r, b_w, sig, xt))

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
        keep = set()
        for c in sorted(set(ctx)):
            for y in (0, 1):
                idx = np.nonzero((ctx == c) & (cur == y))[0]
                for row in q0[:, idx]:
                    keep.update(idx[np.argsort(row)[:KEEP]].tolist())
        keep = np.array(sorted(keep))
        self.npat = npat
        self.a, self.b_r, self.b_w, self.sig, self.xt = (v[:, keep] for v in (a, b_r, b_w, sig, xt))
        self.c_r, self.c_w = c_r[keep], c_w[keep]
        self.m_r = np.array([matcher_index(s.history, c, y) for c, y in zip(ctx[keep], cur[keep])])
        self.m_w = np.array([matcher_index(s.history, c, 1 - y) for c, y in zip(ctx[keep], cur[keep])])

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


class Module:
    """The lanes of a module: their tables and what any set of errors gives."""

    def __init__(self, design, levels, tau_idx, lock_shift, g_lock, k_int, z_range):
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
        return dict(off=off, gam=gam, swing=swing, late=late)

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

    def train(self, err):
        """Each lane's trim code, as its training loop leaves it.

        With the shared loops held where they start, a lane moves its own
        window a little late and a little early on alternate pairs of symbols
        (trim_dither codes each way) and compares the matched mismatch it
        reads at the two.  More mismatch late means the window is late, and
        the code is stepped earlier; it settles where the two read alike.  The
        readings compared are of the same matchers at each position, so their
        offsets, which are what misleads a timing loop, add the same to both
        and drop out.  Held loops leave each lane's whole skew to its trim,
        so that the loops, once let go, have only the lanes' averaged errors
        to take.

        The code returned is the first at which late no longer reads less
        than early; the loop hunts a code either side of it.
        """
        s = self.spec
        top = self.trim_n - s.trim_dither
        codes = np.arange(-top, top + 1)
        own = -err["late"] * self.design.osr
        best = np.zeros(self.n, int)
        for tab, lanes in self.groups:
            gain = np.full((len(lanes), 1), self.g_lock)
            read = [self._detect(tab, lanes, err,
                                 own[lanes][:, None] + (codes[None, :] + sign * s.trim_dither) * self.trim_step,
                                 gain)[3] for sign in (+1, -1)]
            late_is_worse = read[0] >= read[1]
            first = np.argmax(late_is_worse, axis=1)
            best[lanes] = np.where(late_is_worse.any(axis=1), codes[first], top)
        return best

    # -- decisions ---------------------------------------------------------
    def margins(self, err, z, gain):
        """(worst margin in sigma, BER) of each lane with its window at z and
        its templates at gain, at the worse end of the amplitude dither."""
        n = self.n
        q_min, ber = np.full(n, np.inf), np.zeros(n)
        for tab, lanes in self.groups:
            a, b_r, b_w, sig, xt = (tab.at(t, z[lanes]) for t in (tab.a, tab.b_r, tab.b_w, tab.sig, tab.xt))
            swing = err["swing"][lanes][:, None]
            k_r, k_w = 1.0 + err["gam"][lanes][:, tab.m_r], 1.0 + err["gam"][lanes][:, tab.m_w]
            o_r, o_w = err["off"][lanes][:, tab.m_r], err["off"][lanes][:, tab.m_w]
            for sign in (+1.0, -1.0):
                g = (gain[lanes] * (1.0 + sign * self.eps))[:, None]
                d_r = swing ** 2 * a - 2.0 * swing * g * b_r + g * g * tab.c_r
                d_w = swing ** 2 * a - 2.0 * swing * g * b_w + g * g * tab.c_w
                m = self.k_int * (k_w * d_w - k_r * d_r - g * xt) + (o_w - o_r)
                q = m / np.maximum(self.k_int * g * sig, 1e-300)
                q_min[lanes] = np.minimum(q_min[lanes], q.min(axis=1))
                ber[lanes] = np.maximum(ber[lanes], qfunc(q).sum(axis=1) / tab.npat)
        return q_min, ber

    def run(self, err, how="shared"):
        """Lock and margins of one module: dict of per-lane arrays.

        how: "shared" (the lanes on one alignment), "trim" (the same, each
        lane with its skew trim set by train()) or "own" (a loop to each
        lane).  `moved` is how far the matchers' and swings' errors moved
        each lane's window from where it would settle without them.
        """
        shared = how != "own"
        clean = dict(self.none(), late=err["late"])
        code = self.train(err) if how == "trim" else np.zeros(self.n, int)
        ref_code = self.train(clean) if how == "trim" else code
        z, gain, ok = self.lock(err, shared, code * self.trim_step)
        q, ber = self.margins(err, z, gain)
        q = np.where(ok, q, -np.inf)
        ber = np.where(ok, ber, 1.0)
        z_ref, _, _ = self.lock(clean, shared, ref_code * self.trim_step)
        return dict(z=z, gain=gain, locked=ok, q=q, ber=ber, moved=z - z_ref, code=code)


def settle(design, codes):
    """Where the loops of the module that was written out settle with its
    lanes' trims at `codes`: (lock shift in seconds, template gain, locked)."""
    s, r, b = design.spec, design.report, design.blocks
    k_d = b["vcdl"]["k_d"]
    z_range = tuple((f * s.vdd - b["sync"]["vph0"]) * k_d for f in (0.12, 0.88))
    mod = Module(design, design.levels, int(round(design.tau / design.dt)),
                 int(round(r["lock_offset"] / design.dt)), r["gain_lock"], b["dint"]["k_int"], z_range)
    blk = b["module"]
    err = {key: np.array(blk[key], float) for key in ("off", "gam", "swing", "late")}
    trim = np.asarray(codes, float) * mod.trim_step
    z, gain, ok = mod.lock(err, True, trim)
    return float((z + err["late"] * design.osr - trim)[0]) * design.dt, float(gain[0]), bool(ok.all())


def analyse(design, levels, tau_idx, lock_shift, g_lock, k_int, z_range):
    """Report and block entries for a module of lanes and for matcher errors.

    z_range: how far the delay control can move the window from the design's
    lock point, (early, late) in seconds.
    Returns (report, blocks): the yield estimate with the lanes on one
    alignment and with a loop each, and the module that is written out.
    """
    s = design.spec
    mod = Module(design, levels, tau_idx, lock_shift, g_lock, k_int, z_range)
    osr = design.osr
    target = s.ber

    # --- the lanes as designed: no errors, every lane at an end of the skew ---
    clean = mod.none()
    nominal = {}
    for sign in (0.0, +1.0, -1.0):
        z = np.full(mod.n, sign * mod.k_skew)
        q, ber = mod.margins(clean, z, np.full(mod.n, g_lock))
        for i in range(mod.n):
            if i not in nominal or q[i] < nominal[i][0]:
                nominal[i] = (float(q[i]), float(ber[i]))

    # --- many modules ----------------------------------------------------------
    # The legacy generator: its stream is fixed, so a record gives the same
    # module again whatever numpy is installed.
    trials = {}
    if s.mismatch or (s.lanes > 1 and s.lane_skew > 0):
        rs = np.random.RandomState(s.mm_seed + 1000003)
        errs = [mod.draw(rs) for _ in range(s.mm_trials)]
        for name in ("shared", "trim", "own") if mod.trim_n else ("shared", "own"):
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
            if name == "trim":
                # Lanes whose best code is the last one: the trim has run out.
                trials[name]["at_end"] = float(np.mean(
                    [(np.abs(r["code"]) >= mod.trim_n - s.trim_dither).mean() for r in res]))

    # --- the module that is written out ---------------------------------------
    inst = mod.draw(np.random.RandomState(s.mm_seed)) if (s.mismatch or s.lane_skew > 0) else mod.none()
    if s.lanes == 1:
        inst["late"][:] = 0.0                     # a lane alone has nothing to be skewed against
    res = mod.run(inst, "trim" if mod.trim_n else "shared")
    # The shared window itself: a lane's position less its own skew and trim.
    z_shared = float((res["z"] + inst["late"] * osr - res["code"] * mod.trim_step)[0])
    block = dict(
        lanes=s.lanes,
        off=[[float(v) for v in row] for row in inst["off"]],
        gam=[[float(v) for v in row] for row in inst["gam"]],
        swing=[float(v) for v in inst["swing"]],
        late=[float(v) for v in inst["late"]],
        trim=[int(v) for v in res["code"]],
        lock_shift=z_shared * design.dt,
        gain_lock=float(res["gain"][0]),
        locked=bool(res["locked"].all()),
        q=[float(v) for v in res["q"]],
        ber=[float(v) for v in res["ber"]])
    report = dict(
        lanes=s.lanes,
        nominal_q=[nominal[i][0] for i in range(mod.n)],
        nominal_ber=[nominal[i][1] for i in range(mod.n)],
        trials=trials,
        instance=dict(lock_shift=block["lock_shift"], gain_lock=block["gain_lock"],
                      locked=block["locked"], q_min=float(min(block["q"])), ber=float(max(block["ber"])),
                      meets_ber=bool(block["locked"] and max(block["ber"]) <= target)))
    return report, block
