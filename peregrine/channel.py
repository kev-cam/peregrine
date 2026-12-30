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


SECTIONS_MAX = 400      # pi sections a line is given at most: the emitted model has them all


def sections_wanted(spec):
    """Pi sections by the rule: each at most a fifth of the driver edge long,
    and four at least."""
    t_flight = spec.length * math.sqrt(spec.l_per_m * spec.c_per_m)
    return int(max(4, math.ceil(5.0 * t_flight / spec.t_edge)))


def n_segments(spec):
    """Number of pi sections: what the rule wants, SECTIONS_MAX at most."""
    return min(SECTIONS_MAX, sections_wanted(spec))


def segment_values(spec):
    """(n, r, l, c) of one pi section: c/2 shunt, r + l series, c/2 shunt."""
    n = n_segments(spec)
    return (n, spec.r_per_m * spec.length / n, spec.l_per_m * spec.length / n,
            spec.c_per_m * spec.length / n)


XT_REACH = 3            # lanes either side whose crosstalk is counted


def coupled(spec):
    return spec.xtalk_c > 0 or spec.xtalk_l > 0


def lines(spec):
    """Lines in the channel model: every lane of a module; for a lane on its
    own, the lane, and with crosstalk a neighbour on each side as well."""
    if spec.lanes > 1:
        return spec.lanes
    return 3 if coupled(spec) else 1


def design_lane(spec):
    """The line the IP is designed on: the middle one."""
    return (lines(spec) - 1) // 2


def aggressors(spec, lane):
    """The other lines whose crosstalk into `lane` is counted, nearest first."""
    if not coupled(spec):
        return []
    n = lines(spec)
    out = []
    for d in range(1, XT_REACH + 1):
        out += [j for j in (lane - d, lane + d) if 0 <= j < n]
    return out


def _abcd(spec, s, n, r, l, c, y_far):
    """(A, B, C, D, g) of one line from the pad a symbol is sent from to the
    pad it is received at: that pad's capacitance, n pi sections of r, l, c,
    and the admittance y_far across the far pad.  The four are the cascade's
    divided by exp(g), g real: above the ladder's own cut-off they grow by a
    factor a section, and past a hundred sections or so that leaves a
    double's range.  g is 0 wherever they stayed inside it."""
    # ABCD of the cascade, kept as four arrays.
    a = np.ones_like(s)
    b = np.zeros_like(s)
    cc = np.zeros_like(s)
    d = np.ones_like(s)
    g = np.zeros(s.shape)

    def series(z):
        nonlocal a, b, cc, d
        a, b, cc, d = a, a * z + b, cc, cc * z + d

    def shunt(y):
        nonlocal a, b, cc, d
        a, b, cc, d = a + b * y, b, cc + d * y, d

    shunt(s * spec.c_pad_tx)
    for _ in range(n):
        shunt(s * c / 2)
        series(r + s * l)
        shunt(s * c / 2)
        # Wherever the four have passed 1e100 they are brought back to 1.
        size = np.maximum(np.maximum(np.abs(a), np.abs(b)), np.maximum(np.abs(cc), np.abs(d)))
        if size.max() > 1e100:
            scale = np.where(size > 1e100, size, 1.0)
            a, b, cc, d = a / scale, b / scale, cc / scale, d / scale
            g += np.log(scale)
    shunt(y_far)
    return a, b, cc, d, g


def _chain(spec, s, n, r, l, c, near=False):
    """V(far pad) / V(driver level) of one line: n pi sections of r, l, c
    between the driver's resistance and pad and the far pad and what ends the
    line there.  near: V(the driver's own pad) / V(driver level) instead."""
    y_load = s * spec.c_pad_rx
    if spec.r_end > 0:
        y_load = y_load + 1.0 / spec.r_end
    a, _, cc, _, g = _abcd(spec, s, n, r, l, c, y_load)
    # From the driver's pad on, with the far pad open: V_pad = A V_far and
    # I_pad = C V_far.  The driver's resistance before it makes
    # V_level = (A + r_tx C) V_far.
    total = a + spec.r_tx * cc
    return a / total if near else np.exp(-g) / total


def responses(spec, f, lane=None, near=False):
    """(through, [crosstalk, ...]) at the frequencies f (Hz), without the driver's edge.

    near: the same at the drivers' own end instead, for a line that carries
    both directions: (V(a driver's own pad) / V(its level), [V(that pad) /
    V(another line's driver level at the same end), ...]).

    through: V(receiver pad) / V(driver's internal level) of line `lane`
    (default: the one the IP is designed on), the other lines quiet.  Chain:
    the driver's output resistance, the transmit pad, the line, the receive
    pad and termination.
    crosstalk: V(the lane's receiver pad) / V(another line's driver level),
    for each of aggressors(spec, lane).  The lines are alike, in a row, each
    coupled to the next along its length by xtalk_c and xtalk_l.
    """
    f = np.asarray(f, dtype=float)
    s = 2j * np.pi * f
    n, r, l, c = segment_values(spec)
    if not coupled(spec):
        return _chain(spec, s, n, r, l, c, near), []
    # Like lines with like ends come apart into modes, each a line on its
    # own.  For a row of m lines the modes are those of a chain of m masses:
    # line i has sin(i k pi / (m + 1)) of mode k, in which a line has
    # c - lam xtalk_c and l + lam xtalk_l with lam = 2 cos(k pi / (m + 1)).
    m = lines(spec)
    lane = design_lane(spec) if lane is None else lane
    cm, lm = spec.xtalk_c * spec.length / n, spec.xtalk_l * spec.length / n
    k = np.arange(1, m + 1)
    lam = 2.0 * np.cos(k * np.pi / (m + 1))
    share = lambda i: math.sqrt(2.0 / (m + 1)) * np.sin((i + 1) * k * np.pi / (m + 1))
    chains = [_chain(spec, s, n, r, l + lam_k * lm, c - lam_k * cm, near) for lam_k in lam]
    mix = lambda j: sum(w * ch for w, ch in zip(share(lane) * share(j), chains))
    return mix(lane), [mix(j) for j in aggressors(spec, lane)]


def sparameters(spec, f, z0=50.0):
    """The lines between their pads as S-parameters: an array (len(f), 2m,
    2m) for the m lines of lines(spec), at the frequencies f (Hz), every
    port referred to z0 ohm.

    Port i + 1 is the pad line i sends its symbols from, port m + i + 1 the
    pad it is received at (0-based: i and m + i).  Inside the ports: each
    pad's capacitance (c_pad_tx, c_pad_rx) and the line, the ladder of pi
    sections the engine and the emitted model have, with its coupling to
    the lines beside it.  Outside them, for whoever uses the file to supply:
    the driver (its level and edge, and its output resistance r_tx in
    series) and what ends the line at the receiver (r_end from the far pad
    to v_end; nothing where r_end is 0).
    """
    f = np.asarray(f, dtype=float)
    s = 2j * np.pi * f
    n, r, l, c = segment_values(spec)

    def two_port(l_k, c_k):
        a, b, cc, d, g = _abcd(spec, s, n, r, l_k, c_k, s * spec.c_pad_rx)
        den = a + b / z0 + cc * z0 + d
        # A D - B C is 1 for resistors, capacitors and inductors, and S12 is S21: worked out
        # from the four it would be lost in their size above the ladder's own cut-off.
        through = 2.0 * np.exp(-g) / den
        return (((a + b / z0 - cc * z0 - d) / den, through),
                (through, (-a + b / z0 - cc * z0 + d) / den))

    m = lines(spec)
    out = np.zeros((len(f), 2 * m, 2 * m), dtype=complex)
    if not coupled(spec):
        modes, shares = [two_port(l, c)], np.ones((1, 1))
    else:
        # The modes of responses(): each a line on its own, and line i has
        # shares[i][k] of mode k at both of its ends.
        cm, lm = spec.xtalk_c * spec.length / n, spec.xtalk_l * spec.length / n
        k = np.arange(1, m + 1)
        lam = 2.0 * np.cos(k * np.pi / (m + 1))
        modes = [two_port(l + lam_k * lm, c - lam_k * cm) for lam_k in lam]
        shares = np.array([math.sqrt(2.0 / (m + 1)) * np.sin((i + 1) * k * np.pi / (m + 1)) for i in range(m)])
    for i in range(m):
        for j in range(m):
            for mode, w in zip(modes, shares[i] * shares[j]):
                for p in (0, 1):
                    for q in (0, 1):
                        out[:, p * m + i, q * m + j] += w * mode[p][q]
    return out


def touchstone_frequencies(spec, f_max=None, points=None):
    """The frequencies a Touchstone file of the channel has when none are
    asked for: from 0 to the engine's own highest (64 times the bit rate, half
    its sampling rate), a 64th of the bit rate apart."""
    f_max = 64.0 * spec.rate if f_max is None else f_max
    points = int(round(f_max / (spec.rate / 64.0))) + 1 if points is None else points
    return np.linspace(0.0, f_max, points)


def touchstone(spec, f=None, z0=50.0):
    """The text of a Touchstone file (version 1; real and imaginary parts, Hz)
    of sparameters(spec, f, z0): a .s2p for a line on its own, .s<2m>p for
    m lines."""
    f = touchstone_frequencies(spec) if f is None else np.asarray(f, dtype=float)
    sp = sparameters(spec, f, z0)
    ports = sp.shape[1]
    m = ports // 2
    out = ["! %s: the channel as pgrin's engine has it, between the pads." % spec.name,
           "! %s of line: %s, %s and %s a metre, as %d pi sections." % (
               _eng(spec.length, "m"), _eng(spec.r_per_m, "ohm"), _eng(spec.l_per_m, "H"), _eng(spec.c_per_m, "F"),
               n_segments(spec))]
    if coupled(spec):
        out.append("! %d lines side by side, each coupled to the next by %s and %s a metre." % (
            m, _eng(spec.xtalk_c, "F"), _eng(spec.xtalk_l, "H")))
    each = " each" if m > 1 else ""
    out += ["! Port%s %s: the pad%s the symbols are sent from, of %s%s; port%s %s: the pad%s they are" % (
                "s" if m > 1 else "", "1 to %d" % m if m > 1 else "1", "s" if m > 1 else "", _eng(spec.c_pad_tx, "F"), each,
                "s" if m > 1 else "", "%d to %d" % (m + 1, 2 * m) if m > 1 else "2", "s" if m > 1 else ""),
            "! received at, of %s%s.  The pads' capacitances are inside the ports." % (_eng(spec.c_pad_rx, "F"), each),
            "! Not in the file: the driver (%s in series at the sending pad, its edge a first-order lag of %s)" % (
                _eng(spec.r_tx, "ohm"), _eng(spec.t_edge, "s")),
            "! and what ends the line at the receiving pad (%s)." % (
                "%s to %s" % (_eng(spec.r_end, "ohm"), _eng(spec.v_end, "V")) if spec.r_end > 0 else "nothing: it is open"),
            "# Hz S RI R %.9g" % z0]
    num = lambda v: "%.12e %.12e" % (v.real, v.imag)
    for k, fk in enumerate(f):
        if ports == 2:
            # a two-port's file has S21 before S12
            out.append("%.12e %s %s %s %s" % (fk, num(sp[k, 0, 0]), num(sp[k, 1, 0]), num(sp[k, 0, 1]), num(sp[k, 1, 1])))
            continue
        for i in range(ports):
            row = [num(sp[k, i, j]) for j in range(ports)]
            for at in range(0, ports, 4):
                head = "%.12e" % fk if (i == 0 and at == 0) else " " * 18
                out.append("%s %s" % (head, " ".join(row[at:at + 4])))
    return "\n".join(out) + "\n"


def _eng(value, unit):
    from .spec import eng
    return eng(value, unit)


def transfer(spec, f):
    """V(receiver pad) / V(driver's internal level) at the frequencies f (Hz):
    the through response with the driver's first-order edge (time constant
    t_edge)."""
    f = np.asarray(f, dtype=float)
    return responses(spec, f)[0] / (1.0 + 2j * np.pi * f * spec.t_edge)


def vtf(spec):
    """The channel as UCIe grades one: voltage transfer function, in dB.

    loss_dc and loss_nyq: the through response near DC and at the Nyquist
    frequency (half the bit rate); xtalk_nyq: the power sum of the other
    lines' crosstalk there, None when there are none.  Each is a ratio to
    the driver's level behind its output resistance, so a terminated line
    shows its divider as loss.
    """
    f = np.array([1e-6 * spec.rate, 0.5 * spec.rate])
    thru, xts = responses(spec, f)
    db = lambda v: float(20.0 * np.log10(max(abs(v), 1e-30)))
    return dict(loss_dc=db(thru[0]), loss_nyq=db(thru[1]),
                xtalk_nyq=db(math.sqrt(sum(abs(x[1]) ** 2 for x in xts))) if xts else None)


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
    if spec.r_end <= 0:
        return 1.0
    return spec.r_end / (spec.r_tx + spec.r_per_m * spec.length + spec.r_end)


def own_level(spec):
    """Where a line carries both directions: how far a receiver's pad is from
    its resting level, either way, for its own end's driver at a level and
    the other end's at rest (V, settled): the driver's own half swing as the
    line and the other end's driver divide it."""
    r_far = spec.r_per_m * spec.length + spec.r_end
    return 0.5 * spec.swing * r_far / (spec.r_tx + r_far)


def rest_level(spec):
    """Receiver pad voltage midway between the two symbols' settled levels."""
    if spec.r_end <= 0:
        return spec.swing / 2.0
    return spec.v_end + (spec.swing / 2.0 - spec.v_end) * dc_gain(spec)


def symbol_responses(spec, osr, t_ctl, lane=None, near=False):
    """Responses at a line's receiver pad to one isolated symbol: (p, xs, dt).

    p[i] is the pad voltage, about its resting level, at time i*dt after the
    transmitter's data edge, for a symbol of +1 (the driver level goes from
    mid-swing up by swing/2 for one UI).  A symbol of -1 gives -p.  xs holds,
    for each of aggressors(spec, lane), what a symbol of +1 on that line adds
    at this pad, from that line's data edge.  `t_ctl` is the ramp time of the
    control edge that tells a driver to switch.

    near: at the drivers' own end, for a line that carries both directions:
    p is what a driver's symbol makes of its own pad (the echo its receiver
    has to take off), and xs what the neighbours' drivers at that end add.
    """
    ui = 1.0 / spec.rate
    dt = ui / osr
    span = 64
    # A driver's own pad follows its edge at once, faster than the samples
    # are apart, and the transform then rings a little before the edge: that
    # comes out at the end of the array.  The last symbol of it is not looked
    # at, here or where the settled tail is dropped.
    guard = osr if near else 0
    while True:
        n = span * osr
        f = np.fft.rfftfreq(n, dt)
        # One UI-wide trapezoid with t_ctl edges, starting at t = 0.
        g = ui * np.sinc(f * ui) * np.sinc(f * t_ctl) * np.exp(-1j * np.pi * f * (ui + t_ctl))
        g = g / (1.0 + 2j * np.pi * f * spec.t_edge) / dt * (spec.swing / 2.0)
        thru, xts = responses(spec, f, lane, near)
        p = np.fft.irfft(g * thru, n)
        xs = [np.fft.irfft(g * xt, n) for xt in xts]
        peak = np.max(np.abs(p))
        tail = np.max(np.abs(p[-(n // 8):n - guard]))
        # Crosstalk rings on after the symbol has settled; what is still
        # there is measured against the symbol, not against itself.
        xtail = max([np.max(np.abs(x[-(n // 8):n - guard])) for x in xs] + [0.0])
        if (tail < 1e-7 * peak and xtail < 1e-5 * peak) or span >= 4096:
            break
        span *= 2

    def trim(v):
        # Drop the settled tail (what is left is under 1e-4 of the peak).
        v = v[:len(v) - guard]
        last = np.nonzero(np.abs(v) > 1e-4 * peak)[0]
        keep = int(math.ceil((last[-1] + 1) / osr) + 1) * osr if len(last) else osr
        return v[:keep].copy()

    return trim(p), [trim(x) for x in xs], dt


def pulse_response(spec, osr, t_ctl):
    """(p, dt) of symbol_responses: the line's own symbol."""
    p, _, dt = symbol_responses(spec, osr, t_ctl)
    return p, dt


def line_energy_per_bit(spec):
    """Energy the line takes per bit, J.

    Unterminated: a quarter of the bits are rising edges, each charging the
    pads and the line through the swing.  Terminated: the same charging, and
    what the driver's resistance, the line and the termination dissipate
    while a level is held, averaged over the two levels.  With both
    directions on the line: for each bit of one direction.
    """
    c_total = spec.c_pad_tx + spec.c_pad_rx + spec.c_per_m * spec.length
    e = 0.25 * c_total * spec.swing * spec.swing * dc_gain(spec)
    if spec.r_end > 0:
        # With both directions on the line the two drivers hold it between
        # them: half the time at different levels, the whole swing across
        # both resistances and the line, and half of that is each
        # direction's.  That comes to the same as a termination to mid-swing.
        r_total = spec.r_tx + spec.r_per_m * spec.length + spec.r_end
        e += 0.5 * ((spec.swing - spec.v_end) ** 2 + spec.v_end ** 2) / r_total / spec.rate
    return e
