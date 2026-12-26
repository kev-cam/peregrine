# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The engine's channel, and the eye it implies at the receiver's pad, beside
tools that are not pgrin's.

For each case the channel is written as a Touchstone file (`pgrin
touchstone`: the pads' capacitances and the line; the driver and what ends
the line are not in it) and then:

  scikit-rf    loads that file with the driver's resistance and the line's
               end, and builds the same ladder again from its own lumped
               elements: the transfer function, against channel.responses().
  scipy        solves the ladder's differential equations in time for one
               symbol at the driver (no transform at all): the symbol's
               response at the pad, sample for sample, against
               channel.symbol_responses().
  PyBERT       (a) given the file as it is, to see what its own loading
               formula makes of it; (b) given the loaded response scikit-rf
               worked out, with the driver's edge in it (PyBERT's
               transmitter has none), for its pulse response and the eye a
               random pattern leaves at the pad, against the engine's pulse
               and the worst case that pulse implies.
  scikit-rf    again, for what the engine's line leaves out: the same line
               as a distributed one, then with the skin effect, then with
               dielectric loss as well, each put in the engine's place.

PyBERT's receiver samples; pgrin's integrates and matches.  Nothing here says
anything of the detector or of the BER estimate: it is the channel as far as
the pad, and the arithmetic from a transfer function to a pulse and an eye.

Run it with the Python of a virtual environment that has scikit-rf and
PipBERT (see README.md here):  python tools/linkcheck/compare.py [--case NAME]
"""

import argparse
import contextlib
import math
import os
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..")))

from peregrine import channel, engine              # noqa: E402
from peregrine.spec import LinkSpec, eng           # noqa: E402

CASES = {
    # the die-to-die link of contrib/ethercat
    "d2d-200M": dict(name="d2d", process="sg13g2", rate=200e6, length=2e-3, word=8, ser="tree", des="tree"),
    # the link the twins are built for
    "sr-4G": dict(name="saker", process="sg13g2", rate=4e9),
    # the longest preset: 25 mm of 50 ohm line, terminated, at its 16 Gb/s
    "ucie-s-16G": dict(name="ucies", channel="ucie-s", rate=16e9),
}

Z_OPEN = 1e9                    # ohm: the port impedance that stands for an open pad (more costs scikit-rf digits)
RHO = 1.7e-8                    # ohm m: copper, as the presets take it
MU0 = 4e-7 * math.pi
TAN_D = 0.02                    # ASSUMED loss tangent of the dielectric (the presets give none)
PATTERN = "PRBS-11"             # what PyBERT sends: every run of 11 bits but the one of zeros
# conductor (width, thickness) in m, as the presets' comments say; the same line for the UCIe scenarios
CONDUCTOR = {"interposer": (2e-6, 1e-6), "ucie-a": (2e-6, 1e-6), "organic": (20e-6, 15e-6), "ucie-s": (20e-6, 15e-6)}


def grid(spec):
    """(osr, ui, dt, t_ctl) as engine.design_link() takes them."""
    ui = 1.0 / spec.rate
    osr = spec.ticks * engine.SUB
    return osr, ui, ui / osr, ui / spec.ticks / 4.0


@contextlib.contextmanager
def channel_is(through):
    """The engine with another line in its place: through(f) is V(receiving
    pad) / V(driver's level), without the driver's edge."""
    was = channel.responses
    channel.responses = lambda spec, f, lane=None, near=False: (through(np.asarray(f, dtype=float)), [])
    try:
        yield
    finally:
        channel.responses = was


def eye(p, osr):
    """The worst case one symbol's response p implies for a decision by one
    sample: (height in V, width in UI, the sample it is highest at).  At a
    sample tau the symbol's own value less everything the others can put
    there, on both sides of zero."""
    n = len(p)
    e = np.empty(n)
    for tau in range(n):
        others = np.abs(p[tau % osr::osr]).sum() - abs(p[tau])
        e[tau] = abs(p[tau]) - others
    at = int(np.argmax(e))
    lo = hi = at
    while lo > 0 and e[lo - 1] > 0:
        lo -= 1
    while hi < n - 1 and e[hi + 1] > 0:
        hi += 1
    return 2.0 * e[at], (hi - lo + 1) / float(osr) if e[at] > 0 else 0.0, at


def pattern_eye(v, symbols, nspui, skip=300, lags=40):
    """The eye a simulated waveform v leaves for the symbols sent (+-1 each,
    nspui samples a symbol): (height, width in UI) at the delay it is highest."""
    n_sym = len(v) // nspui
    rows = v[:n_sym * nspui].reshape(n_sym, nspui)
    k = n_sym - skip - lags - 1
    sign = np.sign(symbols[skip:skip + k])[:, None]
    e = np.concatenate([(sign * rows[skip + m:skip + m + k]).min(axis=0) for m in range(lags)])
    at = int(np.argmax(e))
    lo = hi = at
    while lo > 0 and e[lo - 1] > 0:
        lo -= 1
    while hi < len(e) - 1 and e[hi + 1] > 0:
        hi += 1
    return 2.0 * e[at], (hi - lo + 1) / float(nspui) if e[at] > 0 else 0.0


# ------------------------------------------------------------------ scikit-rf
def loaded(ntwk, spec):
    """V(receiving pad) / V(driver's level) of a two-port between the pads, by
    scikit-rf: its ports are referred anew to the driver's resistance and to
    what ends the line, and S21 between such ports is twice that ratio times
    sqrt(z1 / z2)."""
    n = ntwk.copy()
    z2 = spec.r_end if spec.r_end > 0 else Z_OPEN
    n.renormalize([spec.r_tx, z2])
    return n.s[:, 1, 0] / 2.0 * math.sqrt(z2 / spec.r_tx)


def ladder(spec, f):
    """The pads and the ladder again, from scikit-rf's own capacitors,
    resistors and inductors (nothing of channel._abcd())."""
    import skrf as rf
    med = rf.media.DefinedGammaZ0(frequency=rf.Frequency.from_f(f, unit="Hz"), z0=50.0)
    n, r, l, c = channel.segment_values(spec)
    net = med.shunt_capacitor(spec.c_pad_tx)
    for _ in range(n):
        net = net ** med.shunt_capacitor(c / 2) ** med.resistor(r) ** med.inductor(l) ** med.shunt_capacitor(c / 2)
    return net ** med.shunt_capacitor(spec.c_pad_rx)


def skin_resistance(spec, f):
    """ohm/m of the conductor with the skin effect: the root of the squares of
    its resistance at rest and of a shell one skin depth thick round it."""
    w, t = CONDUCTOR[spec.channel]
    delta = np.sqrt(RHO / (math.pi * np.maximum(f, 1.0) * MU0))
    return np.sqrt(spec.r_per_m ** 2 + (RHO / (delta * 2.0 * (w + t))) ** 2)


def distributed(spec, f, skin=False, tan_d=0.0):
    """The pads and the line as a distributed one (scikit-rf's
    DistributedCircuit), between ports of 50 ohm: R, L and C a metre as the
    engine has them, or R with the skin effect and G = 2 pi f C tan_d."""
    import skrf as rf
    f = np.maximum(np.asarray(f, dtype=float), 1.0)             # a line of R and C alone has no impedance at rest
    freq = rf.Frequency.from_f(f, unit="Hz")
    r = skin_resistance(spec, f) if skin else spec.r_per_m
    g = 2.0 * math.pi * f * spec.c_per_m * tan_d
    line = rf.media.DistributedCircuit(frequency=freq, z0_port=50.0, C=spec.c_per_m, L=spec.l_per_m, R=r, G=g)
    lump = rf.media.DefinedGammaZ0(frequency=freq, z0=50.0)
    return lump.shunt_capacitor(spec.c_pad_tx) ** line.line(spec.length, unit="m") ** lump.shunt_capacitor(spec.c_pad_rx)


# ---------------------------------------------------------------------- scipy
def transient(spec, osr, t_ctl, n_ui, fine=8):
    """One symbol's response at the receiving pad (V about its rest, at the
    engine's sample times) from the ladder's differential equations: the
    driver's level a trapezoid through its first-order edge, its resistance,
    the pads, n sections.  scipy's lsim, exact for an input of straight pieces."""
    from scipy import signal
    n, r, l, c = channel.segment_values(spec)
    ui = 1.0 / spec.rate
    caps = [spec.c_pad_tx + c / 2] + [c] * (n - 1) + [c / 2 + spec.c_pad_rx]
    size = 1 + (n + 1) + n                      # the edge, the nodes' voltages, the sections' currents
    a = np.zeros((size, size))
    b = np.zeros((size, 1))
    v = lambda k: 1 + k
    i = lambda k: 1 + (n + 1) + (k - 1)         # the current of section k, from node k - 1 to node k
    a[0, 0], b[0, 0] = -1.0 / spec.t_edge, 1.0 / spec.t_edge
    a[v(0), 0], a[v(0), v(0)] = 1.0 / (spec.r_tx * caps[0]), -1.0 / (spec.r_tx * caps[0])
    for k in range(1, n + 1):
        a[v(k - 1), i(k)] -= 1.0 / caps[k - 1]
        a[v(k), i(k)] += 1.0 / caps[k]
        a[i(k), v(k - 1)], a[i(k), v(k)], a[i(k), i(k)] = 1.0 / l, -1.0 / l, -r / l
    if spec.r_end > 0:
        a[v(n), v(n)] -= 1.0 / (spec.r_end * caps[n])
    out = np.zeros((1, size))
    out[0, v(n)] = 1.0
    dt = ui / osr / fine
    t = np.arange(n_ui * osr * fine + 1) * dt
    ramp = lambda x: np.clip(x / t_ctl, 0.0, 1.0)
    u = spec.swing / 2.0 * (ramp(t) - ramp(t - ui))
    _, y, _ = signal.lsim((a, b, out, np.zeros((1, 1))), u, t, interp=True)
    return y[::fine]


# --------------------------------------------------------------------- PyBERT
def pybert(spec, path, rs, rin, vod, nbits=12000):
    """A PyBERT set for the case with the Touchstone file `path` as its
    channel, no noise; nothing run yet."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from pybert.pybert import PyBERT
    osr, ui, dt, _ = grid(spec)
    p = PyBERT(run_simulation=False, gui=False)
    p.bit_rate = spec.rate / 1e9
    p.nspui = osr
    p.nbits = nbits
    p.eye_bits = nbits // 2
    p.mod_type = "NRZ"
    p.pattern = PATTERN          # its jitter analysis wants the whole pattern twice in the bits it keeps
    p.vod = vod
    p.rn = 0.0
    p.pn_mag = 0.0
    # Its frequencies: the engine's own spacing, and as high as its sampling allows.  Its time
    # vector for the inverse transform is an arange() of floats, which has to come out as long
    # as the transform: the highest frequency is lowered a step at a time until it does.
    step = spec.rate / 64.0 / 1e6               # MHz
    for count in range(min(64 * (osr // 2) - 1, int(999e3 / step)), 0, -1):     # and it takes nothing over 1 THz
        top = count * step / 1e3                # GHz
        fs = np.arange(0, top * 1e9 + step * 1e6, step * 1e6)
        if len(np.arange(0, 1 / fs[1], 0.5 / fs[-1])) == 2 * (len(fs) - 1):
            break
    p.f_step, p.f_max = step, top
    p.rs, p.rin = rs, rin
    p.cout, p.cin = 0.001, 1e-6                 # pF: as little as it takes (the pads are in the file)
    p.use_window = False
    p.inter_sel = "single"
    p.ch_file = path
    return p


def unilateral(path, f, h, z0=50.0):
    """A Touchstone file whose S21 is h and whose other terms are zero: the
    only thing PyBERT reads of a channel is S21 and the reference."""
    with open(path, "w") as fh:
        fh.write("! a loaded response as S21 (written by tools/linkcheck/compare.py)\n# Hz S RI R %g\n" % z0)
        for fk, hk in zip(f, h):
            fh.write("%.12e 0 0 %.12e %.12e 0 0 0 0\n" % (fk, hk.real, hk.imag))


def shifted(a, b):
    """max |a - b'| over shifts of b by -2 .. 2 samples in steps of an eighth
    (b' = b moved, by interpolation), and the shift (samples) it is least at."""
    x = np.arange(len(a), dtype=float)
    best = None
    for s in np.arange(-2.0, 2.0001, 0.125):
        err = float(np.max(np.abs(a - np.interp(x, x + s, b, left=0.0, right=0.0))[4:-4]))
        if best is None or err < best[0]:
            best = (err, float(s))
    return best


def run(key, out=print, work=None):
    import skrf as rf
    spec = LinkSpec(**CASES[key]).resolved()
    osr, ui, dt, t_ctl = grid(spec)
    work = work or tempfile.mkdtemp(prefix="pgrin-linkcheck-")
    res = dict(case=key)
    out("== %s: %s over %s of %s, driver %s, %s, pads %s and %s; %d sections" % (
        key, eng(spec.rate, "b/s"), eng(spec.length, "m"), spec.channel, eng(spec.r_tx, "ohm"),
        "ended by %s" % eng(spec.r_end, "ohm") if spec.r_end > 0 else "open at the far pad",
        eng(spec.c_pad_tx, "F"), eng(spec.c_pad_rx, "F"), channel.n_segments(spec)))

    # ---- the engine
    design = engine.design_link(spec)
    p_eng, _ = channel.pulse_response(spec, osr, t_ctl)
    peak = float(np.max(np.abs(p_eng)))
    h_eng, w_eng, _ = eye(p_eng, osr)
    res.update(peak=peak, eye_engine=h_eng, width_engine=w_eng, margin=design.report["v_margin_min"],
               q=design.report["q_min"])
    out("  engine           symbol's peak at the pad %s; worst-case eye %s high, %.3f UI wide; "
        "margin at the integrators %s, %.2f sigma" % (eng(peak, "V"), eng(h_eng, "V"), w_eng,
                                                       eng(res["margin"], "V"), res["q"]))

    # ---- the transfer function: the file loaded by scikit-rf, and its own ladder
    f = channel.touchstone_frequencies(spec)
    path = os.path.join(work, "%s.s2p" % spec.name)
    with open(path, "w") as fh:
        fh.write(channel.touchstone(spec, f))
    t_eng = channel.responses(spec, f)[0]
    t_file = loaded(rf.Network(path), spec)
    t_own = loaded(ladder(spec, f), spec)
    res["tf_file"] = float(np.max(np.abs(t_file - t_eng)))
    res["tf_ladder"] = float(np.max(np.abs(t_own - t_eng)))
    out("  scikit-rf        transfer function, 0 to %s: the file loaded differs from the engine's by at most %.1e, "
        "its own ladder by %.1e (of a gain of %.3f at rest)" % (eng(f[-1], "Hz"), res["tf_file"], res["tf_ladder"],
                                                               abs(t_eng[0])))

    # ---- the pulse in time, with no transform
    p_t = transient(spec, osr, t_ctl, len(p_eng) // osr)[:len(p_eng)]
    res["pulse_transient"] = float(np.max(np.abs(p_t - p_eng)))
    h_t, w_t, _ = eye(p_t, osr)
    res.update(eye_transient=h_t, width_transient=w_t)
    out("  scipy transient  the symbol's response differs from the engine's by at most %s (%.4f%% of its peak); "
        "eye %s, %.3f UI" % (eng(res["pulse_transient"], "V"), 100 * res["pulse_transient"] / peak, eng(h_t, "V"), w_t))

    # ---- PyBERT on the file as it is
    try:
        pb = pybert(spec, path, spec.r_tx, spec.r_end if spec.r_end > 0 else Z_OPEN, spec.swing / 2.0)
        pb.calc_chnl_h()
        h_naive = np.asarray(pb.chnl_H)
        t_on_pb = np.interp(pb.f, f, t_eng.real) + 1j * np.interp(pb.f, f, t_eng.imag)
        res["pybert_naive_dc"] = float(abs(h_naive[0]))
        res["pybert_naive_err"] = float(np.max(np.abs(h_naive - t_on_pb)))
        out("  PyBERT, the file its transfer function is %.3f at rest where the circuit's is %.3f, and differs by up "
            "to %.3f: it takes S21 for a matched line's" % (res["pybert_naive_dc"], abs(t_eng[0]), res["pybert_naive_err"]))

        # ---- PyBERT on the loaded response, the driver's edge in it
        edge = np.sinc(f * t_ctl) * np.exp(-1j * math.pi * f * t_ctl) / (1.0 + 2j * math.pi * f * spec.t_edge)
        pre = os.path.join(work, "%s_loaded.s2p" % spec.name)
        unilateral(pre, f, t_own * edge)
        pb = pybert(spec, pre, 50.0, 50.0, spec.swing)          # matched at both ends: its formula is then S21 / 2
        with open(os.devnull, "w") as quiet, contextlib.redirect_stdout(quiet):
            pb.simulate(initial_run=True, update_plots=False)   # it prints its jitter analysis's workings
        # its pulse response for one symbol, where the engine's is in time
        pulse = spec.swing * np.asarray(pb.chnl_p)
        start = int(pb.start_ix)
        p_pb = np.zeros(len(p_eng))
        n = min(len(pulse), len(p_eng) - start)
        if n > 0:
            p_pb[start:start + n] = pulse[:n]
        res["pulse_pybert"] = float(np.max(np.abs(p_pb - p_eng)))
        res["pulse_pybert_shifted"], res["pybert_shift"] = shifted(p_eng, p_pb)
        h_p, w_p, _ = eye(p_pb, osr)
        h_s, w_s = pattern_eye(np.asarray(pb.chnl_out), np.asarray(pb.symbols), osr)
        res.update(eye_pybert_pulse=h_p, width_pybert_pulse=w_p, eye_pybert_pattern=h_s, width_pybert_pattern=w_s)
        out("  PyBERT, loaded   its pulse differs from the engine's by at most %s (%.2f%% of the peak); moved by %+.3f "
            "of a sample, %s (%.2f%%)" % (eng(res["pulse_pybert"], "V"), 100 * res["pulse_pybert"] / peak,
                                           res["pybert_shift"], eng(res["pulse_pybert_shifted"], "V"),
                                           100 * res["pulse_pybert_shifted"] / peak))
        out("                   worst-case eye of its pulse %s, %.3f UI; the eye %d bits of %s leave: %s, %.3f UI"
            % (eng(h_p, "V"), w_p, pb.nbits, PATTERN, eng(h_s, "V"), w_s))
    except ImportError as e:
        out("  PyBERT           not there (%s)" % e)

    # ---- what the constant R, L and C leave out
    rows = []
    for label, kw in (("distributed, R L C as given", dict()),
                      ("with the skin effect", dict(skin=True)),
                      ("and tan delta %.2g" % TAN_D, dict(skin=True, tan_d=TAN_D))):
        through = lambda ff, kw=kw: loaded(distributed(spec, ff, **kw), spec)
        with channel_is(through):
            p_v, _ = channel.pulse_response(spec, osr, t_ctl)
            d_v = engine.design_link(spec)
        h_v, w_v, _ = eye(p_v, osr)
        n = min(len(p_v), len(p_eng))
        dev = float(np.max(np.abs(p_v[:n] - p_eng[:n])))
        loss = 20.0 * math.log10(abs(through(np.array([0.5 * spec.rate]))[0]) / abs(channel.responses(spec, np.array([0.5 * spec.rate]))[0][0]))
        rows.append(dict(line=label, eye=h_v, width=w_v, pulse=dev, margin=d_v.report["v_margin_min"], q=d_v.report["q_min"],
                         nyquist_db=loss))
        out("  %-28s pulse off by %s (%.2f%% of the peak), %+.3f dB at Nyquist; eye %s (%+.2f%%), %.3f UI; "
            "margin %s (%+.2f%%), %.2f sigma" % (label, eng(dev, "V"), 100 * dev / peak, loss, eng(h_v, "V"),
                                                 100 * (h_v / h_eng - 1), w_v, eng(rows[-1]["margin"], "V"),
                                                 100 * (rows[-1]["margin"] / res["margin"] - 1), rows[-1]["q"]))
    res["lines"] = rows
    w, t = CONDUCTOR[spec.channel]
    out("  (assumed: copper of %s ohm m, %g x %g um; skin resistance as in skin_resistance(); inductance and "
        "capacitance unchanged; tan delta %.2g at every frequency)" % (RHO, w * 1e6, t * 1e6, TAN_D))
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--case", choices=sorted(CASES), action="append", help="default: all of them")
    ap.add_argument("--keep", help="a directory to leave the Touchstone files in")
    args = ap.parse_args(argv)
    if args.keep:
        os.makedirs(args.keep, exist_ok=True)
    for key in args.case or list(CASES):
        run(key, work=args.keep)
    return 0


if __name__ == "__main__":
    sys.exit(main())
