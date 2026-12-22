# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The short-reach channel: driver, pads, a lumped line and the termination.

The model here is the same circuit that `emit` writes for the testbench
channel (a ladder of pi sections), so the pulse response the templates are
built from is the response of the circuit that is simulated.
"""

import math

import numpy as np


def n_segments(spec):
    """Number of pi sections: each at most a fifth of the driver edge long."""
    t_flight = spec.length * math.sqrt(spec.l_per_m * spec.c_per_m)
    return int(min(40, max(4, math.ceil(5.0 * t_flight / spec.t_edge))))


def segment_values(spec):
    """(n, r, l, c) of one pi section: c/2 shunt, r + l series, c/2 shunt."""
    n = n_segments(spec)
    return (n, spec.r_per_m * spec.length / n, spec.l_per_m * spec.length / n,
            spec.c_per_m * spec.length / n)


def lanes(spec):
    """Lines in the model: the lane alone, or with a neighbour on each side."""
    return 3 if (spec.xtalk_c > 0 or spec.xtalk_l > 0) else 1


def _chain(spec, s, n, r, l, c):
    """V(far pad) / V(driver level) of one line: n pi sections of r, l, c
    between the driver's resistance and pad and the far pad and termination."""
    # ABCD of the cascade, kept as four arrays.
    a = np.ones_like(s)
    b = np.zeros_like(s)
    cc = np.zeros_like(s)
    d = np.ones_like(s)

    def series(z):
        nonlocal a, b, cc, d
        a, b, cc, d = a, a * z + b, cc, cc * z + d

    def shunt(y):
        nonlocal a, b, cc, d
        a, b, cc, d = a + b * y, b, cc + d * y, d

    series(spec.r_tx + 0 * s)
    shunt(s * spec.c_tx)
    for _ in range(n):
        shunt(s * c / 2)
        series(r + s * l)
        shunt(s * c / 2)
    y_load = s * spec.c_rx
    if spec.r_term > 0:
        y_load = y_load + 1.0 / spec.r_term
    shunt(y_load)
    # Open output: V_in = A * V_out.
    return 1.0 / a


def responses(spec, f):
    """(through, crosstalk) at the frequencies f (Hz), without the driver's edge.

    through: V(receiver pad) / V(driver's internal level) of the lane, its
    neighbours quiet.  Chain: the driver's output resistance, the transmit
    pad, the line, the receive pad and termination.
    crosstalk: V(the lane's receiver pad) / V(one neighbour's driver level).
    The neighbours are two more lanes of the same kind, one on each side,
    coupled to it along the line by xtalk_c and xtalk_l.
    """
    f = np.asarray(f, dtype=float)
    s = 2j * np.pi * f
    n, r, l, c = segment_values(spec)
    if lanes(spec) == 1:
        return _chain(spec, s, n, r, l, c), np.zeros_like(s)
    # Three like lines with like ends come apart into three modes, each a
    # line on its own.  With the lanes numbered 0, 1 (this one), 2 the modes
    # are (1, 0, -1), which this lane takes no part in, and (1, +-sqrt 2, 1),
    # in which a line has c -+ sqrt 2 xtalk_c and l +- sqrt 2 xtalk_l.
    cm, lm = spec.xtalk_c * spec.length / n, spec.xtalk_l * spec.length / n
    rt2 = math.sqrt(2.0)
    even = _chain(spec, s, n, r, l + rt2 * lm, c - rt2 * cm)
    odd = _chain(spec, s, n, r, l - rt2 * lm, c + rt2 * cm)
    return 0.5 * (even + odd), (even - odd) / (2.0 * rt2)


def transfer(spec, f):
    """V(receiver pad) / V(driver's internal level) at the frequencies f (Hz):
    the through response with the driver's first-order edge (time constant
    t_edge)."""
    f = np.asarray(f, dtype=float)
    return responses(spec, f)[0] / (1.0 + 2j * np.pi * f * spec.t_edge)


def vtf(spec):
    """The channel as UCIe grades one: voltage transfer function, in dB.

    loss_dc and loss_nyq: the through response near DC and at the Nyquist
    frequency (half the bit rate); xtalk_nyq: the power sum of the two
    neighbours' crosstalk there, None without neighbours.  Each is a ratio to
    the driver's level behind its output resistance, so a terminated line
    shows its divider as loss.
    """
    f = np.array([1e-6 * spec.rate, 0.5 * spec.rate])
    thru, xt = responses(spec, f)
    db = lambda v: float(20.0 * np.log10(max(abs(v), 1e-30)))
    return dict(loss_dc=db(thru[0]), loss_nyq=db(thru[1]),
                xtalk_nyq=db(math.sqrt(2.0) * xt[1]) if lanes(spec) > 1 else None)


def coupling_for(spec, xtalk_db):
    """The fraction k of the line's capacitance and of its inductance that
    couples to each neighbour (xtalk_c = k c_per_m, xtalk_l = k l_per_m) for
    the two neighbours' crosstalk at Nyquist to be xtalk_db."""
    from .spec import LinkSpec

    def level(k):
        trial = LinkSpec(**{**spec.__dict__, "xtalk_c": k * spec.c_per_m, "xtalk_l": k * spec.l_per_m})
        return vtf(trial)["xtalk_nyq"]

    lo, hi = 1e-6, 0.49
    if not level(lo) <= xtalk_db <= level(hi):
        raise ValueError("crosstalk of %g dB at Nyquist is outside what this channel can have "
                         "(%.1f dB with half its capacitance and inductance coupled)"
                         % (xtalk_db, level(hi)))
    for _ in range(60):
        mid = math.sqrt(lo * hi)
        if level(mid) < xtalk_db:
            lo = mid
        else:
            hi = mid
    return math.sqrt(lo * hi)


def dc_gain(spec):
    """Low-frequency V(receiver pad) / V(driver level) about the termination."""
    if spec.r_term <= 0:
        return 1.0
    return spec.r_term / (spec.r_tx + spec.r_per_m * spec.length + spec.r_term)


def rest_level(spec):
    """Receiver pad voltage midway between the two symbols' settled levels."""
    if spec.r_term <= 0:
        return spec.swing / 2.0
    return spec.v_term + (spec.swing / 2.0 - spec.v_term) * dc_gain(spec)


def symbol_responses(spec, osr, t_ctl):
    """Responses at the receiver pad to one isolated symbol: (p, x, dt).

    p[i] is the pad voltage, about its resting level, at time i*dt after the
    transmitter's data edge, for a symbol of +1 (the driver level goes from
    mid-swing up by swing/2 for one UI).  A symbol of -1 gives -p.  x is what
    a symbol of +1 on a neighbouring lane adds at this lane's pad, from that
    neighbour's data edge; None when the lane has no neighbours.  `t_ctl` is
    the ramp time of the control edge that tells a driver to switch.
    """
    ui = 1.0 / spec.rate
    dt = ui / osr
    coupled = lanes(spec) > 1
    span = 64
    while True:
        n = span * osr
        f = np.fft.rfftfreq(n, dt)
        # One UI-wide trapezoid with t_ctl edges, starting at t = 0.
        g = ui * np.sinc(f * ui) * np.sinc(f * t_ctl) * np.exp(-1j * np.pi * f * (ui + t_ctl))
        g = g / (1.0 + 2j * np.pi * f * spec.t_edge) / dt * (spec.swing / 2.0)
        thru, xt = responses(spec, f)
        p = np.fft.irfft(g * thru, n)
        x = np.fft.irfft(g * xt, n) if coupled else None
        peak = np.max(np.abs(p))
        tail = np.max(np.abs(p[-(n // 8):]))
        # Crosstalk rings on after the symbol has settled; what is still
        # there is measured against the symbol, not against itself.
        xtail = np.max(np.abs(x[-(n // 8):])) if coupled else 0.0
        if (tail < 1e-7 * peak and xtail < 1e-5 * peak) or span >= 4096:
            break
        span *= 2

    def trim(v):
        # Drop the settled tail (what is left is under 1e-4 of the peak).
        last = np.nonzero(np.abs(v) > 1e-4 * peak)[0]
        keep = int(math.ceil((last[-1] + 1) / osr) + 1) * osr if len(last) else osr
        return v[:keep].copy()

    return trim(p), (trim(x) if coupled else None), dt


def pulse_response(spec, osr, t_ctl):
    """(p, dt) of symbol_responses: the lane's own symbol."""
    p, _, dt = symbol_responses(spec, osr, t_ctl)
    return p, dt


def line_energy_per_bit(spec):
    """Energy the line takes per bit, J.

    Unterminated: a quarter of the bits are rising edges, each charging the
    pads and the line through the swing.  Terminated: the same charging, and
    what the driver's resistance, the line and the termination dissipate
    while a level is held, averaged over the two levels.
    """
    c_total = spec.c_tx + spec.c_rx + spec.c_per_m * spec.length
    e = 0.25 * c_total * spec.swing * spec.swing * dc_gain(spec)
    if spec.r_term > 0:
        r_total = spec.r_tx + spec.r_per_m * spec.length + spec.r_term
        e += 0.5 * ((spec.swing - spec.v_term) ** 2 + spec.v_term ** 2) / r_total / spec.rate
    return e
