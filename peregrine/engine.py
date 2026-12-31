# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Design engine: from a link specification to every number the IP needs.

The receiver does not sample an eye.  For each symbol it could be receiving
it holds an expected waveform (a template), integrates the squared difference
between the line and each template over the symbol, and takes the symbol
whose template differs least (US 12,206,442).  It stays aligned by skewing
the templates of the two edge directions in opposite directions in time, and
by dithering the template amplitude: the difference between the two skewed
mismatches says which way the timing has drifted, the difference between the
two dithered mismatches says which way the amplitude has.

For a short die-to-die link the channel is fixed hardware, so the templates
are worked out here, from the channel, and built into the IP.
"""

from dataclasses import dataclass, field
import math

import numpy as np
from scipy.special import erfc

from . import channel
from .spec import LinkSpec, PROCESS_LIMITS, eng

SUB = 8                 # waveform samples per timing tick
MAX_POST = 9            # earlier symbols enumerated exactly
K_B = 1.380649e-23      # J/K
C_HOLD = 5e-15          # F, a hold of the alignment samplers and of a trim detector


def qfunc(x):
    return 0.5 * erfc(np.asarray(x) / math.sqrt(2.0))


def receiver_noise(spec):
    """Noise of the receiver's own circuits, as variances in V^2 where they
    are read: {reset, bias, matcher, hold, comparator, decision}.

    A matcher's reading is a charge gathered on its integration capacitor
    over one symbol.  Two things in the circuit make it uncertain, both new
    every symbol:

    reset   the capacitor is emptied through a switch, which leaves kT/C.
    bias    the devices that feed the capacitor carry standing current, and
            its thermal noise is integrated with the signal.  They have to
            be able to charge the capacitor through its range in one
            integration time, the full-scale current C V / T, and their
            noise transconductance goes with that current: rx_gm of it for
            each ampere.  Integrated over T that comes to
            2 rx_gm V kT/C, whatever C and T are.

    A decision compares two readings and adds its comparator's own noise.
    A hold of the alignment samplers adds kT/C of its own capacitor to what
    it keeps.  The keeper of a repair block's least margin is such a hold
    and a comparator: `keep` is what they add to the comparison of two
    margins.  Slow (flicker) noise is not here: from one symbol to the next
    it is an offset, and belongs with the matchers' offsets.
    """
    kt = K_B * spec.temperature
    reset = kt / spec.c_int
    bias = reset * 2.0 * spec.rx_gm * spec.int_range
    comparator = spec.cmp_noise ** 2 if spec.temperature > 0 else 0.0
    return dict(reset=reset, bias=bias, matcher=reset + bias, hold=kt / C_HOLD,
                comparator=comparator, decision=2.0 * (reset + bias) + comparator,
                keep=kt / C_HOLD + comparator)


def _frames_report(s, lay, ber):
    """What the frames make of lanes with error rate `ber` after repair."""
    from . import frames
    lanes = s.lanes - s.spares
    got = frames.reckon(ber, lay, lanes, s.pairs)
    return dict(got, lanes=lanes, spares=s.spares, payload=lay["payload"], header=lay["header"], crc=lay["crc"],
                power=s.power, swing_low=s.swing * frames.swing_at(0, s.power),
                gauge=frames.gauge(s) if s.power else None,
                bits=lay["bits"], line=lay["line"], window=lay["window"], kept=lay["kept"],
                data_rate=lanes * s.rate * got["data"], meets_ber=bool(got["delivered"] <= s.ber))


def timing_class(history, ctx, sym):
    """'late', 'early' or 'nom': which way a matcher's template is skewed.

    The matcher that sees rising edges is skewed late and the one that sees
    falling edges early.  With no history every 1 is treated as rising and
    every 0 as falling.
    """
    if history == 0:
        return "late" if sym else "early"
    if ctx == 0 and sym == 1:
        return "late"
    if ctx == 1 and sym == 0:
        return "early"
    return "nom"


@dataclass
class Design:
    spec: LinkSpec
    ui: float
    osr: int
    dt: float
    tick: float
    t_ctl: float                    # ramp time of every control edge
    pulse: np.ndarray               # response to a +1 symbol, from the data edge
    xpulses: list                   # what a +1 symbol on each other line adds (empty: none)
    v_dc: float                     # resting level of the receiver pad
    tau: float = 0.0                # window start, after the data edge
    n_post: int = 0
    levels: dict = field(default_factory=dict)     # (ctx, sym) -> template levels
    levels_own: dict = field(default_factory=dict) # both ends sending: (ctx, sym) -> (the levels with this
                                                   # end's driver low, with it high); empty otherwise
    weights: np.ndarray = None      # integration weight over the window
    v_rx: float = 0.0               # variance the receiver's own noise gives a decision, (V^2 s)^2
    v_keep: float = 0.0             # and the keeper of the least margin a comparison of two
    echo: dict = None               # both directions on the line: what this end's own drive and its
                                    # neighbours' leave at its receiver (see design_link); None: one way
    report: dict = field(default_factory=dict)
    blocks: dict = field(default_factory=dict)

    @property
    def contexts(self):
        return [0, 1] if self.spec.history else [0]


def _weights(spec, osr, t_ctl, dt):
    """Integration weight over the window: 1 while the integrator is enabled.

    The first reset_ticks reset the integrators, the last hold_ticks hold the
    result for the decision and the alignment samples, and the ticks between
    integrate.  The enable follows its control edge linearly over t_ctl.
    """
    sub = osr // spec.ticks
    t = (np.arange(osr) + 0.5) * dt
    t_on, t_off = spec.reset_ticks * sub * dt, (spec.ticks - spec.hold_ticks) * sub * dt
    up = np.clip((t - t_on) / t_ctl, 0.0, 1.0)
    down = np.clip((t - t_off) / t_ctl, 0.0, 1.0)
    return up - down


def _staircase(levels, spec, osr, t_ctl, dt):
    """The template waveform a set of step levels gives over one window.

    Each level is selected for one step; the output crosses from one level to
    the next linearly over t_ctl, starting at the step boundary.  The first
    step is entered from the last (the selection is cyclic).
    """
    k = spec.steps
    per = osr // k
    t = (np.arange(osr) + 0.5) * dt
    step = np.minimum((t / (per * dt)).astype(int), k - 1)
    frac = np.clip((t - step * per * dt) / t_ctl, 0.0, 1.0)
    lv = np.asarray(levels, dtype=float)
    return lv[step - 1] * (1.0 - frac) + lv[step] * frac


class _Eval:
    """Mismatch of every enumerated bit pattern against the templates."""

    def __init__(self, design, tau_idx):
        d = design
        self.d = d
        self.tau_idx = tau_idx
        # Symbols enumerated: one later (the next symbol's start can fall in
        # the window), the cursor, and n_post earlier ones.
        self.offsets = [-1] + list(range(0, d.n_post + 1))
        nb = len(self.offsets)
        pats = ((np.arange(2 ** nb)[:, None] >> np.arange(nb)[None, :]) & 1) * 2.0 - 1.0
        self.bits = pats                      # column i belongs to offsets[i]
        self.cur = (pats[:, 1] > 0).astype(int)
        self._echoes = {}                     # echo(): what it gave for a set of statistics
        self.prev = (pats[:, 2] > 0).astype(int) if nb > 2 else np.zeros(len(pats), int)

    def rows(self, shift=0):
        """Line waveform over the window for every pattern (shift in samples)."""
        d = self.d
        osr = d.osr
        w = np.zeros((len(self.offsets), osr))
        for i, j in enumerate(self.offsets):
            a = self.tau_idx + shift + j * osr
            idx = a + np.arange(osr)
            ok = (idx >= 0) & (idx < len(d.pulse))
            w[i, ok] = d.pulse[idx[ok]]
        # Summed term by term: a threaded matrix product is slower here.
        rows = np.full((len(self.bits), osr), d.v_dc)
        for i in range(len(self.offsets)):
            rows += self.bits[:, i:i + 1] * w[i][None, :]
        return rows, w

    def residual_rms(self, shift=0):
        """RMS line voltage, over the window, of symbols not enumerated."""
        d = self.d
        osr = d.osr
        acc = np.zeros(osr)
        j = d.n_post + 1
        while True:
            a = self.tau_idx + shift + j * osr
            if a >= len(d.pulse):
                break
            seg = d.pulse[a:a + osr]
            acc[:len(seg)] += seg ** 2
            j += 1
        return np.sqrt(acc)

    def xtalk(self, weighted, shift=0):
        """Most the other lines can move a decision statistic, per row of
        `weighted` (each row a w * (right - wrong template) over the window).

        A line's symbols each add their crosstalk response, with either
        sign.  The worst data has every one of them pushing the same way; the
        line's edges may sit up to xtalk_skew either side of this lane's, and
        the worst place counts.  All the lines are taken at their worst
        together.
        """
        return self._bound(weighted, self.d.xpulses, int(round(self.d.spec.xtalk_skew * self.d.osr)),
                           shift, max(1, SUB // 2))

    def echo(self, weighted, shift=0):
        """The same for what this end's own transmitter leaves at its
        receiver where the line carries both directions, and for the
        neighbours' transmitters at this end.  They are on this end's clock
        and the symbols received are on the other end's, so every place in
        the symbol counts.  Of the ways the replica can be off (large or
        small, early or late) the worst is taken."""
        # Every place in the symbol counts, so where the window sits (shift)
        # makes no difference: the responses are kept cut into symbols for
        # each place their edges can have (_fold), and the most over the
        # places is taken.
        e = self.d.echo
        key = weighted.tobytes()
        if key in self._echoes:
            return self._echoes[key].copy()

        def most(folded):
            # [place, symbol] of each row's statistic, summed over the symbols
            return 2.0 * self.d.dt * np.abs(np.tensordot(weighted, folded, axes=([1], [2]))).sum(axis=2).max(axis=1)

        worst = np.zeros(len(weighted))
        for folded in e["resid"]:
            worst = np.maximum(worst, most(folded))
        for folded in e["near"]:
            worst = worst + most(folded)
        self._echoes[key] = worst
        return worst.copy()

    def _bound(self, weighted, pulses, late, shift, step):
        """Most the symbols of other transmitters, each adding one of
        `pulses` with either sign, can move the statistics of `weighted`:
        their edges anywhere up to `late` samples either side of this
        lane's, looked at every `step` samples."""
        d = self.d
        osr = d.osr
        total = np.zeros(len(weighted))
        steps = list(range(0, late + 1, step)) + [late]
        for x in pulses:
            worst = np.zeros(len(weighted))
            for ph in sorted(set(steps) | set(-v for v in steps)):
                first = self.tau_idx + shift - ph
                j = np.arange(-(first + osr) // osr, (len(x) - first) // osr + 1)
                idx = first + j[:, None] * osr + np.arange(osr)[None, :]
                ok = (idx >= 0) & (idx < len(x))
                seg = np.where(ok, x[np.clip(idx, 0, len(x) - 1)], 0.0)
                worst = np.maximum(worst, 2.0 * d.dt * np.abs(weighted @ seg.T).sum(axis=1))
            total += worst
        return total


def _ideal_templates(ev, spec, v_dc):
    """Expected waveform of each (context, symbol), from the channel itself."""
    _, w = ev.rows()
    out = {}
    for ctx in ([0, 1] if spec.history else [0]):
        for sym in (0, 1):
            e = v_dc + (2 * sym - 1) * w[1]
            if spec.history:
                e = e + (2 * ctx - 1) * w[2]
            out[(ctx, sym)] = e
    return out


def _levels(ideal, weights, spec, osr):
    """Step levels of a template: the weighted mean of each step, quantised."""
    per = osr // spec.steps
    lv = []
    for k in range(spec.steps):
        seg = slice(k * per, (k + 1) * per)
        wsum = weights[seg].sum()
        lv.append(float((ideal[seg] * weights[seg]).sum() / wsum) if wsum > 1e-9
                  else float(ideal[seg].mean()))
    lv = np.array(lv)
    if spec.template_bits:
        fs = full_scale(spec)
        lsb = fs / (2 ** spec.template_bits - 1)
        lv = np.clip(np.round(lv / lsb), 0, 2 ** spec.template_bits - 1) * lsb
    return lv + 0.0                     # no negative zero


def full_scale(spec):
    """Full-scale voltage of the template levels."""
    return 1.25 * spec.swing


def _used_templates(design, levels, gain=1.0):
    """Template waveforms as the matchers see them: staircase, skewed."""
    s, d = design.spec, design
    sub = d.osr // s.ticks
    out = {}
    for (ctx, sym), lv in levels.items():
        wave = gain * _staircase(lv, s, d.osr, d.t_ctl, d.dt)
        cls = timing_class(s.history, ctx, sym)
        if cls == "late":
            wave = np.roll(wave, s.skew_ticks * sub)
        elif cls == "early":
            wave = np.roll(wave, -s.skew_ticks * sub)
        out[(ctx, sym)] = wave
    return out


def _mismatch(ev, design, used, shift=0, other=False):
    """(D[pattern, sym], rows): integrated squared mismatch for both symbols.

    other: as the pair of matchers of the other history reads them, which is
    what decides the symbol after one that was decided wrong."""
    rows, _ = ev.rows(shift)
    w = design.weights
    dd = np.zeros((len(rows), 2))
    for ctx in design.contexts:
        sel = (ev.prev == ctx) if design.spec.history else slice(None)
        for sym in (0, 1):
            diff = rows[sel] - used[((1 - ctx) if other else ctx, sym)][None, :]
            dd[sel, sym] = (w[None, :] * diff ** 2).sum(axis=1) * design.dt
    return dd, rows


def _margins(ev, design, used, shift=0, other=False):
    """Per pattern: margin D_wrong - D_right, its noise sigma, the mismatches,
    the most the neighbours' crosstalk can take from the margin, and how far
    a volt on the line's level moves the margin (with its sign).  The sigma
    has the receiver's own noise in it once the design has its integrator
    gain (design.v_rx).

    other: the same for the pair of matchers of the other history, which
    decides the symbol after one that was decided wrong."""
    s, d = design.spec, design
    dd, rows = _mismatch(ev, d, used, shift, other)
    idx = np.arange(len(rows))
    margin = dd[idx, 1 - ev.cur] - dd[idx, ev.cur]
    w = d.weights
    resid = ev.residual_rms(shift)
    slope = np.gradient(rows, d.dt, axis=1)
    var = np.zeros(len(rows))
    xt = np.zeros(len(rows))
    lev = np.zeros(len(rows))
    for ctx in d.contexts:
        sel = (ev.prev == ctx) if s.history else np.ones(len(rows), bool)
        tc = (1 - ctx) if other else ctx
        for sym in (0, 1):
            m = sel & (ev.cur == sym)
            dif = used[(tc, sym)] - used[(tc, 1 - sym)]       # right - wrong
            wd = w * dif
            # The decision statistic moves by 2 * integral(w * dif * noise).
            lev[m] = 2.0 * wd.sum() * d.dt
            v_white = 2.0 * s.noise_density ** 2 * (w * w * dif * dif).sum() * d.dt
            v_slow = 4.0 * s.noise_slow ** 2 * (wd.sum() * d.dt) ** 2
            v_isi = 4.0 * ((wd * resid).sum() * d.dt) ** 2
            v_jit = 4.0 * (s.jitter * d.ui) ** 2 * ((slope[m] * wd[None, :]).sum(axis=1) * d.dt) ** 2
            var[m] = v_white + v_slow + v_isi + v_jit + d.v_rx
            if d.xpulses:
                xt[m] = ev.xtalk(wd[None, :], shift)[0]
            if d.echo:
                xt[m] += ev.echo(wd[None, :], shift)[0]
    return margin, np.sqrt(var), dd, xt, lev


def _echo_taken(ev, design, used, shift=0):
    """Per pattern: what of _margins' fourth item is this end's own drive and
    its neighbours' (zeros where the line carries one direction)."""
    s, d = design.spec, design
    out = np.zeros(len(ev.bits))
    if not d.echo:
        return out
    for ctx in d.contexts:
        sel = (ev.prev == ctx) if s.history else np.ones(len(out), bool)
        for sym in (0, 1):
            wd = d.weights * (used[(ctx, sym)] - used[(ctx, 1 - sym)])
            out[sel & (ev.cur == sym)] = ev.echo(wd[None, :], shift)[0]
    return out


def _fold(x, osr, step):
    """A response cut into symbols, for each place its edges can have in a
    symbol: [place, symbol, sample], the places `step` samples apart."""
    n_sym = len(x) // osr + 2
    out = np.zeros((osr // step, n_sym, osr))
    for i, ph in enumerate(range(0, osr, step)):
        late = np.zeros(n_sym * osr)
        late[ph:ph + len(x)] = x
        out[i] = late.reshape(n_sym, osr)
    return out


def _echo(s, osr, t_ctl, dt):
    """What a receiver has of its own end's transmitters where the line
    carries both directions: dict(own, resid, near, near_peak).

    own     the pad's response to one symbol of this end's driver: as large
            as the other end's symbol, and not on its clock.
    resid   what is left of it when a replica has been taken off, for a
            replica too large or too small by echo_gain and early or late by
            echo_skew: one response for each way of being off (none when the
            replica is taken to be exact), each as _fold cuts it.
    near    the responses to a symbol of each neighbour's driver at this end,
            cut the same way.  Nothing takes those off.
    """
    own, near, _ = channel.symbol_responses(s, osr, t_ctl, near=True)
    t = np.arange(len(own) + osr) * dt
    e = np.concatenate([own, np.zeros(osr)])
    step = max(1, SUB // 4)
    resid = []
    for g in sorted({s.echo_gain, -s.echo_gain}):
        for late in sorted({s.echo_skew / s.rate, -s.echo_skew / s.rate}):
            r = e - (1.0 + g) * np.interp(t - late, t, e, left=0.0, right=0.0)
            if np.abs(r).max() > 0.0:
                resid.append(_fold(r, osr, step))
    return dict(own=own, resid=resid, near=[_fold(x, osr, step) for x in near],
                near_peak=float(max(np.abs(x).max() for x in near)) if near else None)


def _figure(ev, design, used, shift=0, quick=False):
    """(worst margin in sigma, BER, margins, sigmas, mismatches, crosstalk,
    BER on the line, worst margin in sigma of the bit after a wrong one).

    The margins are what the worst neighbours leave: crosstalk is bounded
    and its worst pattern is common, so it is taken off the margin and not
    counted as noise.  The sixth item is how much was taken off.

    With repair the BER is the data's, after the repair, and the one on the
    line is given as well (they are the same without).  The last item is
    None unless a repair has to reckon with it.  quick: the margins only,
    the BER as on the line.
    """
    margin, sigma, dd, xt, lev = _margins(ev, design, used, shift)
    left = margin - xt
    q = left / np.maximum(sigma, 1e-300)
    raw = float(qfunc(q).mean())
    ber, q_next = raw, None
    s = design.spec
    if s.repair and not quick:
        from . import repair
        v_common = s.repair_common * s.noise_slow ** 2
        own = repair.reduce(left, sigma ** 2, lev)
        same = repair.pairs(own, own, v_common, design.v_keep)
        nxt = None
        if s.history:
            m2, s2, _, x2, l2 = _margins(ev, design, used, shift, other=True)
            nxt = repair.wrong_then_next(own, repair.reduce(m2 - x2, s2 ** 2, l2), v_common, design.v_keep)
            q_next = float(((m2 - x2) / np.maximum(s2, 1e-300)).min())
        ber = float(repair.after(s.block, raw, same, nxt))
    return float(q.min()), ber, left, sigma, dd, xt, raw, q_next


def design_link(spec):
    """Work the specification out into a Design."""
    s = spec.resolved()
    ui = 1.0 / s.rate
    osr = s.ticks * SUB
    tick = ui / s.ticks
    t_ctl = tick / 4.0
    pulse, xpulses, dt = channel.symbol_responses(s, osr, t_ctl)
    v_dc = channel.rest_level(s)
    d = Design(spec=s, ui=ui, osr=osr, dt=dt, tick=tick, t_ctl=t_ctl, pulse=pulse, xpulses=xpulses,
               v_dc=v_dc)
    d.weights = _weights(s, osr, t_ctl, dt)
    d.n_post = int(min(MAX_POST, max(2, len(pulse) // osr)))
    if s.bidir:
        d.echo = _echo(s, osr, t_ctl, dt)

    # --- where the window sits: the start that gives the widest margin ------
    # The receiver's own noise is a voltage at the integrators' outputs, so
    # it counts by the integrator gain a window would be given: its range
    # over the largest mismatch there.
    rx = receiver_noise(s)
    peak = int(np.argmax(np.abs(pulse)))
    best = None
    for tau_idx in range(max(0, peak - 2 * osr), peak + osr // 2, SUB // 2):
        ev = _Eval(d, tau_idx)
        levels = {k: _levels(v, d.weights, s, osr)
                  for k, v in _ideal_templates(ev, s, v_dc).items()}
        _, _, left, sig, dd0 = _figure(ev, d, _used_templates(d, levels), quick=True)[:5]
        v_rx = rx["decision"] * (float(dd0.max()) / s.int_range) ** 2
        qmin = float((left / np.sqrt(sig ** 2 + v_rx)).min())
        if best is None or qmin > best[0]:
            best = (qmin, tau_idx, levels)
    _, tau_idx, levels = best
    ev = _Eval(d, tau_idx)
    d.tau = tau_idx * dt
    d.levels = levels
    if s.both:
        # Both ends sending: what the line is expected to follow is the other
        # end's symbol on top of this end's own drive, which is on this end's
        # clock and may change anywhere in the symbol.  So each expected
        # waveform has its levels twice over, for this end's driver low and
        # for it high, each set in whole steps of its own.
        v_own = channel.own_level(s)
        d.levels_own = {key: (_levels(e - v_own, d.weights, s, osr), _levels(e + v_own, d.weights, s, osr))
                        for key, e in _ideal_templates(ev, s, v_dc).items()}
    used = _used_templates(d, levels)

    # --- where the alignment loops settle -------------------------------------
    # The phase detector is the mismatch of the falling-edge matcher (skewed
    # early) minus that of the rising-edge matcher (skewed late); the gain
    # detector is the mismatch with the amplitude dithered up minus down.
    # Each sees the other's dither, so they are solved together.
    rising = (ev.prev == 0) & (ev.cur == 1)
    falling = (ev.prev == 1) & (ev.cur == 0)
    eps = s.gain_dither

    # Mismatch against a template scaled by g is A - 2 g B + g^2 C, so the
    # three sums are taken once for each window shift.
    r_key, f_key = ((0, 1), (1, 0)) if s.history else ((0, 1), (0, 0))
    unit = _used_templates(d, levels)
    w = d.weights
    # A lane that keeps its own timing compares the window a little late with
    # a little early: by how much, in seconds.
    t_dither = s.trim_dither * s.trim_delay if s.track else 0.0
    reach = int(math.ceil(t_dither / dt))
    k_lo, k_hi = -osr // 4 - 2 - reach, osr // 4 + 2 + reach
    sums = {}
    for k in range(k_lo, k_hi + 1):
        rows, _ = ev.rows(k)
        ent = []
        for sel, key in ((falling, f_key), (rising, r_key)):
            r_, u_ = rows[sel], unit[key]
            ent.append(((w * r_ * r_).sum(axis=1).mean() * dt,
                        (w * r_ * u_).sum(axis=1).mean() * dt,
                        (w * u_ * u_).sum() * dt))
        sums[k] = ent

    def edges(shift, g):
        """Mean mismatch of (falling, rising) edges at a window shift (s)."""
        lo = int(math.floor(shift / dt))
        frac = shift / dt - lo
        out = []
        for i in (0, 1):
            v = [a_ - 2.0 * g * b_ + g * g * c_ for a_, b_, c_ in (sums[lo][i], sums[lo + 1][i])]
            out.append(v[0] * (1.0 - frac) + v[1] * frac)
        return out

    def detectors(shift, g):
        fu, ru = edges(shift, g * (1 + eps))
        fd, rd = edges(shift, g * (1 - eps))
        e_g = ((fu + ru) - (fd + rd)) / 2.0
        if s.track:
            # Its timing detector is the matched mismatch late less early,
            # which rises through zero where the mismatch is least.  That is
            # not quite where the two edges' matchers read alike.
            both = lambda sh: sum(edges(sh, g * (1 + eps))) + sum(edges(sh, g * (1 - eps)))
            return (both(shift + t_dither) - both(shift - t_dither)) / 2.0, e_g
        return ((fu - ru) + (fd - rd)) / 2.0, e_g

    shifts = np.arange(-osr // 4, osr // 4 + 1) * dt
    gains = np.linspace(0.8, 1.2, 41)
    z, g_lock = 0.0, 1.0
    for _ in range(4):
        e_p = np.array([detectors(sh, g_lock)[0] for sh in shifts])
        z = _zero_crossing(shifts, e_p)
        e_g = np.array([detectors(z, g)[1] for g in gains])
        g_lock = _zero_crossing(gains, e_g)
    # Positive shift = window late: e_p falls through zero at the lock point.
    k_pd = (detectors(z + dt, g_lock)[0] - detectors(z - dt, g_lock)[0]) / (2 * dt)
    k_g = (detectors(z, g_lock + 0.01)[1] - detectors(z, g_lock - 0.01)[1]) / 0.02
    lock_shift = int(round(z / dt))

    # --- margins where the loops settle, at either end of the dither ---------
    # A lane that shares its alignment with others sits where the shared
    # loops put it, off by its own skew: then the worst of both ends of
    # lane_skew counts as well.
    k_skew = int(round(s.skew_left * osr))
    # The integrator gain first: volts per V^2 s, the range over the largest
    # mismatch any matcher reads.  With it the receiver's noise has its size.
    v_int = s.int_range                      # largest integrator output
    k_int = v_int / max(float(_mismatch(ev, d, _used_templates(d, levels, g_lock * (1 + sign * eps)),
                                        lock_shift + k)[0].max())
                        for sign in (+1, -1) for k in sorted({0, -k_skew, k_skew}))
    d.v_rx = rx["decision"] / k_int ** 2
    d.v_keep = rx["keep"] / k_int ** 2
    margin = sigma = dd = None
    qmin, ber, q_quiet, xt_max = math.inf, 0.0, math.inf, 0.0
    raw, q_next = 0.0, math.inf
    q_cancelled, echo_max = math.inf, 0.0
    for sign in (+1, -1):
        u = _used_templates(d, levels, g_lock * (1 + sign * eps))
        for k in sorted({0, -k_skew, k_skew}):
            q1, b1, m1, s1, d1, x1, r1, n1 = _figure(ev, d, u, lock_shift + k)
            qmin, ber, raw = min(qmin, q1), max(ber, b1), max(raw, r1)
            q_next = q_next if n1 is None else min(q_next, n1)
            # x1 is what the neighbours and, on a line that carries both
            # directions, this end's own drive take; e1 the second alone.
            e1 = _echo_taken(ev, d, u, lock_shift + k)
            q_quiet = min(q_quiet, float(((m1 + x1 - e1) / np.maximum(s1, 1e-300)).min()))
            xt_max = max(xt_max, float((x1 - e1).max()))
            q_cancelled = min(q_cancelled, float(((m1 + e1) / np.maximum(s1, 1e-300)).min()))
            echo_max = max(echo_max, float(e1.max()))
            if margin is None or m1.min() < margin.min():
                margin, sigma = m1, s1
            dd = d1 if dd is None else np.maximum(dd, d1)

    # --- how far off a lane may be and still meet the target -------------------
    # In timing, from where the loop locks, and in swing, as a factor on the
    # template gain; each with the other where it locks.
    def meets(shift, scale):
        return all(_figure(ev, d, _used_templates(d, levels, g_lock * scale * (1 + sign * eps)),
                           lock_shift + shift)[1] <= s.lane_ber for sign in (+1, -1))

    def reach(ok, limit):
        """Largest n in 0..limit with ok(n), taking ok to fail from some n on."""
        if ok(limit):
            return limit
        lo, hi = 0, limit
        while hi - lo > 1:
            mid = (lo + hi) // 2
            lo, hi = (mid, hi) if ok(mid) else (lo, mid)
        return lo

    if ber <= s.lane_ber:
        t_tol = [reach(lambda k: meets(sign * k, 1.0), osr // 2) * dt for sign in (-1, +1)]
        g_tol = [reach(lambda pc: meets(0, 1.0 + sign * pc / 100.0), 50) / 100.0 for sign in (-1, +1)]
    else:
        t_tol, g_tol = [0.0, 0.0], [0.0, 0.0]

    # --- block parameters ----------------------------------------------------
    b = {}
    c_int = s.c_int
    b["dint"] = dict(c=c_int, gm2=k_int * c_int, g_rst=8.0 * c_int / tick, k_int=k_int)
    v_margin = k_int * float(margin.min())
    b["cmp"] = dict(v_lin=1e-3)
    b["qor"] = dict(v_q=0.25 * v_margin)
    # Voltage-controlled delay: a ramp started by the clock, compared with vph.
    k_d = ui / (2.0 * s.vdd)                 # seconds per volt
    c_ramp = 10e-15
    b["vcdl"] = dict(c=c_ramp, i0=c_ramp / k_d, g_dis=40.0 * c_ramp / ui, k_d=k_d, v_lin=2e-3)
    # A lane with a skew trim delays its ticks by the trim: half its range
    # when the code is in the middle, which the window's position allows for.
    t_mid = s.trim_steps * s.trim_delay
    x = (d.tau + z - t_ctl / 2.0 - k_d * s.vdd / 2.0 - t_mid) % ui
    coarse = int(round(x / tick))
    vph0 = s.vdd / 2.0 + (x - coarse * tick) / k_d
    code0 = 0.0
    if s.track:
        # Lanes that follow their own timing take the clock as it comes: the
        # module has no delay control.  The coarse tick puts the window to
        # the nearest tick and the rest is the lane's own code to find,
        # code0 codes from the middle one.  (vph0 stays in the record: it is
        # where a shared delay control would start, which the comparison
        # with a module on one alignment uses.)
        x = (d.tau + lock_shift * dt - t_mid) % ui
        coarse = int(round(x / tick))
        code0 = (x - coarse * tick) / s.trim_delay
    b["tgen"] = dict(coarse=coarse % s.ticks, tick=tick, code0=code0)
    # Alignment loops: sample-and-hold of the matched mismatch, then integrate.
    tc = s.sync_tc * ui
    c_h, c_loop = C_HOLD, 50e-15
    e_scale = 2.0 * k_int                    # two holds per side
    gp = c_loop / (tc * k_d * e_scale * abs(k_pd))
    vgn0 = s.vdd / 2.0
    gg = c_loop * vgn0 / (tc * e_scale * abs(k_g))
    b["sync"] = dict(c_h=c_h, g_s=6.0 * c_h / tick, c_loop=c_loop, gp=gp, gg=gg,
                     vph0=vph0, vgn0=vgn0 * g_lock, vgn_unit=vgn0,
                     g_init=20.0 * c_loop / ui)
    b["pred"] = dict(eps=eps, vgn_unit=vgn0)
    if s.both:
        # The generators go from one set of levels to the other as the pad
        # does: by this end's data, with its driver's edge.
        b["pred"]["own"] = dict(v=channel.own_level(s), tau=s.t_edge)
    if s.repair:
        # The keeper of a block's least margin is a hold like the alignment
        # samplers'.  The repair logic takes the blocks as found after `lock`
        # of them in a row with good parity, and as lost when `lose` of the
        # last 16 had bad.  The testbench's noise source: its bits and the
        # volts of one count.
        b["repair"] = dict(c_h=c_h, g_s=6.0 * c_h / tick, v_lin=1e-3, lock=8, lose=8,
                           nz_bits=10, nz_lsb=s.swing / 512.0)
    if s.frame:
        # The frames: their sizes, and how many rows are on their way when one
        # that failed is asked for again.  A frame reaches the other end's
        # logic after the serializer (three words at the most), the line and
        # a few bits of the receiver.
        from . import frames
        lay = frames.layout(s.repair, s.frame, s.crc, s.window, s.power)
        late = 3 * s.word + 8 + s.length * math.sqrt(s.l_per_m * s.c_per_m) / ui
        need = frames.rows_needed(lay, late)
        if s.window < need:
            raise ValueError("with frames of %d blocks on this line %d rows are on their way when one is asked "
                             "for again: window must be at least that (it is %d), or the frames longer"
                             % (s.frame, need, s.window))
        b["frame"] = dict(lay, late=late, rows_needed=need, fields=frames.fields(lay),
                          polynomial=frames.POLYS[s.crc], data_lanes=s.lanes - s.spares)
    n_seg, r_seg, l_seg, c_seg = channel.segment_values(s)
    b["chan"] = dict(n=n_seg, r=r_seg, l=l_seg, c=c_seg,
                     cm=s.xtalk_c * s.length / n_seg, lm=s.xtalk_l * s.length / n_seg)
    b["drv"] = dict(tau=s.t_edge)

    # --- a module of lanes, and matchers with errors of their own -------------
    module = None
    if s.is_module:
        from . import lanes
        # The delay control is kept between 0.12 and 0.88 of the supply.
        z_range = tuple((f * s.vdd - vph0) * k_d for f in (0.12, 0.88))
        module, b["module"] = lanes.analyse(d, levels, tau_idx, lock_shift, g_lock, k_int, z_range, code0)
        # Every lane has to meet the target, not only the one designed on.
        qmin = min([qmin] + module["nominal_q"])
        ber = max([ber] + module["nominal_ber"])
        raw = max([raw] + module["nominal_raw"])
    d.blocks = b

    notes = []
    limit = PROCESS_LIMITS.get(s.process, {})
    if tick < limit.get("min_tick", 0.0):
        notes.append("a tick is %s, shorter than a gate delay on %s: the timing the blocks assume "
                     "(control edges a tick apart) cannot be built at this rate; %s or slower fits"
                     % (eng(tick, "s"), s.process, eng(1.0 / (s.ticks * limit["min_tick"]), "b/s")))
    if channel.sections_wanted(s) > n_seg:
        notes.append("the line is %d pi sections, the most a line is given, where a fifth of the "
                     "driver's edge to a section asks for %d: the model is coarser than its rule, and "
                     "the figures are of that model" % (n_seg, channel.sections_wanted(s)))
    d.report = dict(
        notes=notes,
        ui=ui, tick=tick, t_ctl=t_ctl, tau=d.tau, n_post=d.n_post,
        lock_offset=z, gain_lock=g_lock, k_pd=k_pd, k_g=k_g,
        q_min=qmin, ber=ber, ber_raw=raw, ber_target=s.lane_ber, meets_ber=bool(ber <= s.lane_ber),
        # The repair of each block's least certain bit: what a block is, and
        # the margin in sigma of the bit after a wrong one, which the other
        # history's matchers decide (None: the templates know no history).
        repair=(dict(data=s.repair, block=s.block, data_rate=s.data_rate, common=s.repair_common,
                     q_next=None if math.isinf(q_next) else q_next,
                     energy_data=channel.line_energy_per_bit(s) * s.block / s.repair)
                if s.repair else None),
        # The frames: what they make of the lanes' error rate (frames.reckon),
        # and the data the connection delivers.
        frames=(_frames_report(s, b["frame"], ber) if s.frame else None),
        vtf=channel.vtf(s),
        xtalk=(dict(k_c=s.xtalk_c / s.c_per_m, k_l=s.xtalk_l / s.l_per_m, q_quiet=q_quiet,
                    v_worst=k_int * xt_max, peak=float(max(np.abs(x).max() for x in xpulses)))
               if xpulses else None),
        # Both directions on the line: a symbol of this end's own driver at
        # its pad beside one of the other end's, what the replica is taken
        # to be off by, the most that can take from a decision (volts at the
        # integrators), and the margin in sigma if the replica were exact
        # and no neighbour drove at this end.
        echo=(dict(own=float(np.abs(d.echo["own"]).max()), signal=float(np.abs(pulse).max()),
                   gain=s.echo_gain, skew=s.echo_skew, v_worst=k_int * echo_max, q_cancelled=q_cancelled,
                   near=d.echo["near_peak"])
              if d.echo else None),
        timing_tolerance=dict(early=t_tol[0], late=t_tol[1]),
        gain_tolerance=dict(low=g_tol[0], high=g_tol[1]),
        module=module,
        # The receiver's own noise, in volts where it is read, and what share
        # of the noise it is for the pattern that comes out worst.
        rx_noise=dict(matcher=math.sqrt(rx["matcher"]), reset=math.sqrt(rx["reset"]),
                      bias=math.sqrt(rx["bias"]), comparator=math.sqrt(rx["comparator"]),
                      decision=math.sqrt(rx["decision"]), hold=math.sqrt(rx["hold"]),
                      share=float(d.v_rx / sigma[int(np.argmin(margin / sigma))] ** 2),
                      q_alone=(v_margin / math.sqrt(rx["decision"]) if rx["decision"] > 0 else None)),
        margin_min=float(margin.min()), margin_typ=float(np.median(margin)),
        v_margin_min=v_margin, v_int_max=v_int,
        matchers=2 * len(d.contexts),
        integrate_ticks=s.ticks - s.reset_ticks - s.hold_ticks,
        energy_line=channel.line_energy_per_bit(s),
        pd_curve=dict(shift=shifts.tolist(), e=e_p.tolist()),
        gain_curve=dict(gain=gains.tolist(), e=e_g.tolist()),
    )
    return d


def _zero_crossing(x, y):
    """The zero crossing of y(x) nearest the middle of x (linear interpolation)."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    mid = x[len(x) // 2]
    cross = []
    for i in range(len(x) - 1):
        if y[i] == 0.0:
            cross.append(x[i])
        elif y[i] * y[i + 1] < 0:
            cross.append(x[i] - y[i] * (x[i + 1] - x[i]) / (y[i + 1] - y[i]))
    if not cross:
        raise ValueError("the alignment detector has no lock point in its range; "
                         "the channel leaves too little of the symbol to match")
    return float(min(cross, key=lambda c: abs(c - mid)))


def max_rate(spec, lo=None, hi=None, steps=24):
    """Highest rate that still meets the BER target on this channel.

    Returns (rate, [(rate, ber), ...]).  This is the walk up the rate against
    BER curve that a deterministic link can do ahead of time.  The walk stops
    at the first rate that fails; `rate` is None if the lowest one does.
    """
    s = spec.resolved()
    lo = lo or s.rate / 4.0
    hi = hi or s.rate * 8.0
    table, best = [], None
    for r in np.geomspace(lo, hi, steps):
        trial = LinkSpec(**{**s.__dict__, "rate": float(r), "t_edge": spec.t_edge})
        try:
            rep = design_link(trial).report
            ber, ok = rep["ber"], rep["meets_ber"]
        except ValueError:
            ber, ok = 1.0, False
        table.append((float(r), ber))
        if not ok:
            break
        best = float(r)
    return best, table


def least_swing(spec, per_octave=8, each=None):
    """The least driver swing that still meets the BER target on this
    channel, with the specification's repair and without it.

    Returns ((without repair, with it), rows): each a row of `rows` or None,
    and rows = [dict(swing, ber_raw, ber, energy_line, energy_data, q_min)],
    from the specification's swing down in steps of `per_octave` to the
    octave, as far as the line's own error rate stays under one in a
    thousand.  `each` is called with every row as it is worked out.

    This is what running nearer the noise buys: the swing, and with it the
    line's energy, is set by the error rate, and a repair lets the line's
    own rate be far higher than the data's.  The figures are with the
    alignment where it locks.  Lower swings leave the timing and gain loops
    less to go by; what the line's noise does to them is not in the model.
    Without a repair in the specification both results are the same row.
    """
    s = spec.resolved()
    rows, best = [], [None, None]
    k = 0
    while True:
        swing = s.swing * 2.0 ** (-k / float(per_octave))
        # A termination returned to mid-swing follows the swing; the module's
        # yield estimate is not wanted here.
        trial = LinkSpec(**{**s.__dict__, "swing": swing, "v_term": spec.v_term, "mm_trials": 1})
        try:
            rep = design_link(trial).report
        except ValueError:
            break
        row = dict(swing=swing, ber_raw=rep["ber_raw"], ber=rep["ber"], q_min=rep["q_min"],
                   energy_line=rep["energy_line"],
                   energy_data=rep["repair"]["energy_data"] if rep["repair"] else rep["energy_line"])
        rows.append(row)
        if each:
            each(row)
        for i, key in enumerate(("ber_raw", "ber")):
            if row[key] <= s.ber and (best[i] is None or best[i] is rows[-2]):
                best[i] = row
        if row["ber_raw"] > 1e-3 or k >= 12 * per_octave:
            break
        k += 1
    return tuple(best), rows
