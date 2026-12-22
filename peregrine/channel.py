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


def transfer(spec, f):
    """V(receiver pad) / V(driver's internal level) at the frequencies f (Hz).

    Chain: the driver's first-order edge (time constant t_edge), its output
    resistance, the transmit pad, the line, the receive pad and termination.
    """
    f = np.asarray(f, dtype=float)
    s = 2j * np.pi * f
    n, r, l, c = segment_values(spec)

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
    return (1.0 / a) / (1.0 + s * spec.t_edge)


def dc_gain(spec):
    """Low-frequency V(receiver pad) / V(driver level) about the termination."""
    if spec.r_term <= 0:
        return 1.0
    return spec.r_term / (spec.r_tx + spec.r_per_m * spec.length + spec.r_term)


def pulse_response(spec, osr, t_ctl):
    """Response at the receiver pad to one isolated symbol.

    Returns (p, dt): p[i] is the pad voltage, about its resting level, at
    time i*dt after the transmitter's data edge, for a symbol of +1 (the
    driver level goes from mid-swing up by swing/2 for one UI).  A symbol of
    -1 gives -p.  `t_ctl` is the ramp time of the control edge that tells
    the driver to switch.
    """
    ui = 1.0 / spec.rate
    dt = ui / osr
    span = 64
    while True:
        n = span * osr
        f = np.fft.rfftfreq(n, dt)
        # One UI-wide trapezoid with t_ctl edges, starting at t = 0.
        g = ui * np.sinc(f * ui) * np.sinc(f * t_ctl) * np.exp(-1j * np.pi * f * (ui + t_ctl))
        p = np.fft.irfft(g * transfer(spec, f), n) / dt * (spec.swing / 2.0)
        peak = np.max(np.abs(p))
        tail = np.max(np.abs(p[-(n // 8):]))
        if tail < 1e-7 * peak or span >= 4096:
            break
        span *= 2
    # Drop the settled tail (what is left is under 1e-4 of the peak).
    last = np.nonzero(np.abs(p) > 1e-4 * peak)[0][-1]
    keep = int(math.ceil((last + 1) / osr) + 1) * osr
    return p[:keep].copy(), dt


def line_energy_per_bit(spec):
    """Energy the driver's supply (at the swing voltage) gives per bit, J.

    Unterminated: a quarter of the bits are rising edges, each charging the
    pads and the line through the swing.  Terminated to mid-swing: the static
    current through the termination, for the whole UI, plus the same charging.
    """
    c_total = spec.c_tx + spec.c_rx + spec.c_per_m * spec.length
    e = 0.25 * c_total * spec.swing * spec.swing * dc_gain(spec)
    if spec.r_term > 0:
        r_total = spec.r_tx + spec.r_per_m * spec.length + spec.r_term
        e += (spec.swing / 2.0) ** 2 / r_total / spec.rate
    return e
