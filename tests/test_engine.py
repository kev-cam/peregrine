# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The specification parser, the channel and the design engine."""

import math
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peregrine import channel, engine, lanes
from peregrine.spec import LinkSpec, parse_si


class TestRawFile(unittest.TestCase):
    """The simulator's raw file is read a column at a time."""

    def write(self, text, table, name="run.raw"):
        import tempfile
        d = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        path = os.path.join(d, name)
        with open(path, "wb") as f:
            f.write(text.encode())
            f.write(np.asarray(table, dtype="<f8").tobytes())
        return path

    HEAD = ("Title: a run\nDate: today\nPlotname: Transient Analysis\nFlags: real\n"
            "No. Variables: 3\nNo. Points: %s\nVariables:\n"
            "\t0\ttime\ttime\n\t1\tn_u_chan_b\tvoltage\n\t2\tx1:flow(br)\tcurrent\nBinary:\n")

    def test_columns_come_out_of_the_file_one_at_a_time(self):
        from peregrine import rawfile
        table = np.arange(30.0).reshape(10, 3) * 1.5
        raw = rawfile.RawFile(self.write(self.HEAD % 10, table))
        self.assertEqual(raw.names(), ["time", "n_u_chan_b", "x1:flow(br)"])
        self.assertEqual(raw.points, 10)
        for k, name in enumerate(raw.names()):
            col = raw.column(name)
            self.assertEqual(col.tolist(), table[:, k].tolist())
            col[0] = -1.0                                   # a copy: the file is not written
        self.assertEqual(raw.column("time")[0], 0.0)
        self.assertEqual(raw.table().tolist(), table.tolist())
        with self.assertRaises(ValueError):
            raw.column("n_u_chan_a")
        # Read in pieces when the file cannot be mapped: the same numbers.
        raw._map = None
        self.assertEqual(raw.column("n_u_chan_b").tolist(), table[:, 1].tolist())

    def test_the_point_count_is_the_data_s_when_the_header_s_is_wrong(self):
        from peregrine import rawfile
        table = np.arange(21.0).reshape(7, 3)
        for said in ("", "0000000000", "12", "5"):
            raw = rawfile.RawFile(self.write(self.HEAD % said, table))
            self.assertEqual(raw.points, 7, said)
        # A count short of the data is right when another plot follows it.
        two = self.write(self.HEAD % 2, table[:2])
        with open(two, "ab") as f:
            f.write((self.HEAD % 1).encode() + np.zeros(3).tobytes())
        raw = rawfile.RawFile(two)
        self.assertEqual(raw.points, 2)
        self.assertEqual(raw.column("n_u_chan_b").tolist(), table[:2, 1].tolist())
        # A header longer than the first piece read.
        long = self.HEAD.replace("Title: a run", "Title: " + "x" * 200000) % 7
        self.assertEqual(rawfile.RawFile(self.write(long, table)).column("time").tolist(),
                         table[:, 0].tolist())

    def test_runs_go_to_disk_where_the_temporary_directory_is_in_memory(self):
        import tempfile
        from unittest import mock
        from peregrine import check
        if os.path.isdir("/dev/shm") and os.path.exists("/proc/self/mountinfo"):
            self.assertTrue(check.in_memory("/dev/shm"))
        self.assertFalse(check.in_memory(os.path.dirname(os.path.abspath(__file__))))
        home = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(__import__("shutil").rmtree, home, True)
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": home}):
            with mock.patch.object(check, "in_memory", return_value=True):
                d = check.run_directory("pgrin-check-")
            self.assertEqual(os.path.dirname(d), os.path.join(home, "pgrin"))
            with mock.patch.object(check, "in_memory", return_value=False):
                d2 = check.run_directory("pgrin-check-")
            self.addCleanup(__import__("shutil").rmtree, d2, True)
            self.assertEqual(os.path.dirname(d2), tempfile.gettempdir())

    def test_another_kind_of_file_goes_to_the_reader_that_reads_all(self):
        from peregrine import rawfile
        ascii_file = self.write(self.HEAD.replace("Binary:", "Values:") % 1, [])
        cplx = self.write(self.HEAD.replace("Flags: real", "Flags: complex") % 1, np.zeros(6))
        for path in (ascii_file, cplx):
            with self.assertRaises(rawfile.NotBinaryReal):
                rawfile.RawFile(path)
            with self.assertRaises(rawfile.NotBinaryReal):
                rawfile.read(path)

        class Whole:                                        # stands for vamos's reader
            points = [(0.0, 1.0), (1.0, 3.0)]

            def names(self):
                return ["time", "v"]

            def column(self, name):
                return [p[self.names().index(name)] for p in self.points]

        class Reader:
            @staticmethod
            def read(path):
                return Whole()

        raw = rawfile.read(ascii_file, fallback=Reader)
        self.assertEqual(raw.column("v").tolist(), [1.0, 3.0])
        self.assertEqual(raw.table().tolist(), [[0.0, 1.0], [1.0, 3.0]])
        self.assertEqual(raw.points, 2)


class TestSpec(unittest.TestCase):
    def test_parse_si(self):
        for text, unit, want in (("16G", "b/s", 16e9), ("16Gb/s", "b/s", 16e9), ("16Gbps", "", 16e9),
                                 ("2m", "m", 2e-3), ("2mm", "m", 2e-3), ("2", "m", 2.0),
                                 ("100f", "F", 100e-15), ("100fF", "F", 100e-15), ("0.4V", "V", 0.4),
                                 ("40ohm", "ohm", 40.0), ("5ps", "s", 5e-12), ("1M", "", 1e6),
                                 ("3.5e-7", "H", 3.5e-7), ("150UI", "UI", 150.0)):
            self.assertAlmostEqual(parse_si(text, unit) / want, 1.0, places=12, msg=text)
        for bad in ("fast", "16Q", ""):
            with self.assertRaises(ValueError):
                parse_si(bad)

    def test_validation(self):
        for kw in (dict(name="9lives"), dict(signalling="pam4"), dict(history=2),
                   dict(ticks=16, steps=5), dict(skew_ticks=4), dict(channel="backplane"),
                   dict(rate=-1.0)):
            with self.assertRaises(ValueError, msg=kw):
                LinkSpec(**kw).resolved()

    def test_preset_fills_only_what_is_missing(self):
        s = LinkSpec(channel="organic", length=5e-3).resolved()
        self.assertEqual(s.length, 5e-3)
        self.assertEqual(s.r_term, 50.0)
        self.assertAlmostEqual(s.t_edge, 0.1 / s.rate)


class TestChannel(unittest.TestCase):
    def test_pulse_area_is_the_dc_gain(self):
        # The area of the response to one symbol is swing/2 * UI * DC gain.
        for kw in (dict(), dict(channel="organic"), dict(rate=32e9)):
            s = LinkSpec(**kw).resolved()
            p, dt = channel.pulse_response(s, 128, 1e-12)
            want = s.swing / 2.0 * channel.dc_gain(s) / s.rate
            self.assertAlmostEqual(p.sum() * dt / want, 1.0, places=3, msg=kw)

    def test_pulse_is_causal_and_delayed_by_the_line(self):
        s = LinkSpec(channel="organic").resolved()
        p, dt = channel.pulse_response(s, 128, 1e-12)
        flight = s.length * math.sqrt(s.l_per_m * s.c_per_m)
        start = np.nonzero(np.abs(p) > 0.02 * np.abs(p).max())[0][0] * dt
        self.assertGreater(start, 0.7 * flight)
        self.assertLess(start, flight + 4 * s.t_edge)
        self.assertLess(np.abs(p[:int(0.5 * flight / dt)]).max(), 1e-3 * np.abs(p).max())

    def test_unterminated_line_settles_to_the_driver_level(self):
        s = LinkSpec().resolved()
        self.assertEqual(channel.dc_gain(s), 1.0)
        h0 = channel.transfer(s, np.array([0.0]))[0]
        self.assertAlmostEqual(abs(h0), 1.0, places=9)


def nodal(spec, f, lane=None):
    """V(a line's far pad) for a volt on each line's driver in turn: the
    coupled ladders solved node by node at one frequency.  With no `lane`,
    the three-line case: (own, one neighbour, the other)."""
    m = channel.lines(spec)
    n, r, l, c = channel.segment_values(spec)
    cm, lm = spec.xtalk_c * spec.length / n, spec.xtalk_l * spec.length / n
    s = 2j * np.pi * f
    adj = np.zeros((m, m))
    for i in range(m - 1):
        adj[i, i + 1] = adj[i + 1, i] = 1.0
    cap = c * np.eye(m) - cm * adj
    yser = np.linalg.inv(r * np.eye(m) + s * (l * np.eye(m) + lm * adj))
    y = np.zeros((m * (n + 1), m * (n + 1)), complex)
    src = np.zeros((m * (n + 1), m), complex)
    for i in range(m):
        y[i, i] += 1.0 / spec.r_tx + s * spec.c_tx
        src[i, i] = 1.0 / spec.r_tx
        y[m * n + i, m * n + i] += s * spec.c_rx + (1.0 / spec.r_term if spec.r_term > 0 else 0.0)
    for k in range(n):
        near, far = slice(m * k, m * k + m), slice(m * k + m, m * k + 2 * m)
        y[near, near] += s * cap / 2 + yser
        y[far, far] += s * cap / 2 + yser
        y[near, far] -= yser
        y[far, near] -= yser
    v = np.linalg.solve(y, src)
    if lane is None:
        return v[m * n + 1, 1], v[m * n + 1, 0], v[m * n + 1, 2]
    return v[m * n + lane]


class TestNeighbours(unittest.TestCase):
    def test_three_lanes_come_apart_into_modes(self):
        # The responses are worked out mode by mode; the whole circuit,
        # solved node by node, must give the same.
        for kw in (dict(channel="ucie-a", xtalk_c=3e-11, xtalk_l=3e-8),
                   dict(channel="ucie-s", xtalk_c=2.4e-11, xtalk_l=0.0),
                   dict(channel="organic", xtalk_c=0.0, xtalk_l=9e-8)):
            s = LinkSpec(**kw).resolved()
            self.assertEqual(channel.lines(s), 3)
            for f in (1e8, 3e9, 8e9, 21e9):
                thru, xts = channel.responses(s, np.array([f]))
                want_thru, want_xt, other = nodal(s, f)
                self.assertEqual(len(xts), 2)
                self.assertLess(abs(thru[0] - want_thru), 1e-9, (kw, f))
                self.assertLess(abs(xts[0][0] - want_xt), 1e-9, (kw, f))
                self.assertLess(abs(xts[1][0] - other), 1e-9, (kw, f))
                self.assertLess(abs(want_xt - other), 1e-9)       # either neighbour alike
                self.assertGreater(abs(want_xt), 1e-4)

    def test_a_row_of_lanes_comes_apart_into_modes(self):
        # A module's lanes are a row of lines, each coupled to the next.
        s = LinkSpec(channel="ucie-a", lanes=5, xtalk_c=3e-11, xtalk_l=3e-8).resolved()
        self.assertEqual(channel.lines(s), 5)
        self.assertEqual(channel.design_lane(s), 2)
        self.assertEqual(channel.aggressors(s, 2), [1, 3, 0, 4])
        self.assertEqual(channel.aggressors(s, 0), [1, 2, 3])
        for lane in (0, 2, 4):
            for f in (3e9, 8e9, 21e9):
                thru, xts = channel.responses(s, np.array([f]), lane)
                want = nodal(s, f, lane)
                self.assertLess(abs(thru[0] - want[lane]), 1e-9, (lane, f))
                for j, xt in zip(channel.aggressors(s, lane), xts):
                    self.assertLess(abs(xt[0] - want[j]), 1e-9, (lane, j, f))
        # The lane next door couples most, the one beyond it far less.
        _, xts = channel.responses(s, np.array([8e9]), 2)
        self.assertGreater(abs(xts[0][0]), 5 * abs(xts[2][0]))
        # Lanes that are not coupled are each the one line.
        plain = LinkSpec(channel="ucie-a", lanes=5).resolved()
        self.assertEqual(channel.lines(plain), 5)
        self.assertEqual(channel.aggressors(plain, 2), [])
        one = LinkSpec(channel="ucie-a").resolved()
        f = np.linspace(1e8, 3e10, 5)
        self.assertLess(np.abs(channel.responses(plain, f, 4)[0] - channel.responses(one, f)[0]).max(), 1e-12)

    def test_no_coupling_is_the_one_line(self):
        s = LinkSpec(channel="ucie-a").resolved()
        self.assertEqual((s.xtalk_c, s.xtalk_l), (0.0, 0.0))
        self.assertEqual(channel.lines(s), 1)
        p, xs, dt = channel.symbol_responses(s, 128, 1e-12)
        self.assertEqual(xs, [])
        self.assertIsNone(channel.vtf(s)["xtalk_nyq"])
        # A whisper of coupling leaves the lane's own response where it was.
        near = LinkSpec(channel="ucie-a", xtalk_c=1e-18).resolved()
        f = np.linspace(1e8, 3e10, 7)
        self.assertLess(np.abs(channel.responses(near, f)[0] - channel.responses(s, f)[0]).max(), 1e-6)

    def test_a_crosstalk_level_gives_the_coupling(self):
        for ch, db in (("ucie-a", -23.0), ("ucie-a", -30.0), ("ucie-s", -25.0)):
            s = LinkSpec(channel=ch, xtalk_db=db).resolved()
            self.assertAlmostEqual(channel.vtf(s)["xtalk_nyq"], db, places=6)
            # the same share of the capacitance and of the inductance
            self.assertAlmostEqual(s.xtalk_c / s.c_per_m, s.xtalk_l / s.l_per_m, places=12)
        weak, strong = (LinkSpec(channel="ucie-a", xtalk_db=db).resolved().xtalk_c for db in (-30.0, -23.0))
        self.assertGreater(strong, weak)
        with self.assertRaises(ValueError):
            LinkSpec(channel="ucie-a", xtalk_db=3.0).resolved()
        # A coupling given stands, whatever level is named beside it.
        s = LinkSpec(channel="ucie-a", xtalk_db=-23.0, xtalk_c=1e-11, xtalk_l=0.0).resolved()
        self.assertEqual((s.xtalk_c, s.xtalk_l), (1e-11, 0.0))
        for kw in (dict(xtalk_c=0.8e-10), dict(xtalk_l=2e-7), dict(xtalk_c=-1e-12),
                   dict(xtalk_skew=0.7), dict(lane_skew=0.4)):
            with self.assertRaises(ValueError, msg=kw):
                LinkSpec(**kw).resolved()

    def test_crosstalk_carries_no_dc(self):
        s = LinkSpec(channel="ucie-a", xtalk_db=-23.0).resolved()
        p, (x, x2), dt = channel.symbol_responses(s, 128, 1e-12)
        self.assertLess(np.abs(x - x2).max(), 1e-12)
        self.assertGreater(np.abs(x).max(), 0.01 * np.abs(p).max())
        self.assertLess(abs(x.sum()), 1e-4 * abs(p.sum()))
        self.assertAlmostEqual(channel.vtf(s)["loss_dc"], 0.0, places=6)

    def test_termination_to_ground_rests_below_mid_swing(self):
        s = LinkSpec(channel="ucie-s").resolved()
        self.assertEqual(s.v_term, 0.0)
        g = channel.dc_gain(s)
        self.assertAlmostEqual(channel.rest_level(s), 0.5 * s.swing * g, places=12)
        self.assertAlmostEqual(channel.vtf(s)["loss_dc"], 20.0 * math.log10(g), places=4)
        mid = LinkSpec(channel="organic").resolved()
        self.assertEqual(mid.v_term, 0.5 * mid.swing)
        self.assertAlmostEqual(channel.rest_level(mid), 0.5 * mid.swing, places=12)
        self.assertEqual(channel.rest_level(LinkSpec().resolved()), 0.2)
        # A held level dissipates swing^2 / R into ground half the time, and
        # (swing/2)^2 / R into mid-swing all the time: twice as much.
        e_gnd = channel.line_energy_per_bit(s)
        e_mid = channel.line_energy_per_bit(LinkSpec(channel="ucie-s", v_term=0.2).resolved())
        r_total = s.r_tx + s.r_per_m * s.length + s.r_term
        self.assertAlmostEqual((e_gnd - e_mid) / (0.25 * s.swing ** 2 / r_total / s.rate), 1.0, places=9)

    def test_the_ucie_scenarios_are_channels_ucie_allows(self):
        # Voltage transfer at Nyquist: at least -3 dB to 16 Gb/s and -5 dB
        # above on the advanced package; on the standard package with the
        # receiver terminated at least -4.5 dB at DC and -7.5 dB at Nyquist.
        for rate in (4e9, 8e9, 12e9, 16e9, 24e9, 32e9):
            v = channel.vtf(LinkSpec(channel="ucie-a", rate=rate).resolved())
            self.assertGreater(v["loss_nyq"], -3.0 if rate <= 16e9 else -5.0, rate)
            v = channel.vtf(LinkSpec(channel="ucie-s", rate=rate).resolved())
            self.assertGreater(v["loss_dc"], -4.5, rate)
            self.assertGreater(v["loss_nyq"], -7.5, rate)


class TestDesignWithNeighbours(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.quiet = engine.design_link(LinkSpec(channel="ucie-a"))
        cls.d = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-23.0))

    def test_crosstalk_comes_off_the_margin(self):
        r, q = self.d.report, self.quiet.report
        self.assertLess(r["q_min"], q["q_min"])
        self.assertLess(r["v_margin_min"], q["v_margin_min"])
        self.assertGreater(r["xtalk"]["v_worst"], 0.02 * r["v_margin_min"])
        # With the neighbours quiet the lane is about what it is without them.
        self.assertLess(abs(r["xtalk"]["q_quiet"] / q["q_min"] - 1.0), 0.05)
        self.assertIsNone(q["xtalk"])
        more = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-13.0)).report
        self.assertLess(more["q_min"], r["q_min"])
        self.assertTrue(more["meets_ber"])

    def test_the_bound_is_reached_by_the_worst_neighbour_data(self):
        # Fixed neighbour timing, so that one data pattern is the worst.
        d = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-23.0, xtalk_skew=0.0))
        tau_idx = int(round(d.tau / d.dt))
        ev = engine._Eval(d, tau_idx)
        used = engine._used_templates(d, d.levels)
        margin, _, _, xt = engine._margins(ev, d, used)
        rows, _ = ev.rows()
        w, osr, x = d.weights, d.osr, d.xpulses[0]
        worst = int(np.argmax(xt))
        ctx, sym = int(ev.prev[worst]), int(ev.cur[worst])
        dif = used[(ctx, sym)] - used[(ctx, 1 - sym)]
        # Each neighbour symbol takes the sign that lowers the margin.
        wave = np.zeros(osr)
        for j in range(-3, len(x) // osr + 2):
            idx = tau_idx + j * osr + np.arange(osr)
            ok = (idx >= 0) & (idx < len(x))
            seg = np.where(ok, x[np.clip(idx, 0, len(x) - 1)], 0.0)
            wave -= np.sign((w * dif * seg).sum()) * seg
        line = rows[worst] + 2.0 * wave                    # both neighbours alike
        mism = lambda s_: (w * (line - used[(ctx, s_)]) ** 2).sum() * d.dt
        self.assertGreater(xt[worst], 0.05 * margin[worst])
        self.assertAlmostEqual((mism(1 - sym) - mism(sym)) / (margin[worst] - xt[worst]), 1.0, places=9)
        # Any other data leaves more.
        rng = np.random.default_rng(3)
        for _ in range(20):
            wave = np.zeros(osr)
            for j in range(-3, len(x) // osr + 2):
                idx = tau_idx + j * osr + np.arange(osr)
                ok = (idx >= 0) & (idx < len(x))
                wave += rng.choice([-1.0, 1.0]) * np.where(ok, x[np.clip(idx, 0, len(x) - 1)], 0.0)
            line = rows[worst] + 2.0 * wave
            self.assertGreaterEqual(mism(1 - sym) - mism(sym), (margin[worst] - xt[worst]) * (1 - 1e-9))

    def test_neighbours_whose_edges_may_move_cost_no_less(self):
        still = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-23.0, xtalk_skew=0.0)).report
        moving = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-23.0, xtalk_skew=0.5)).report
        self.assertGreaterEqual(self.d.report["xtalk"]["v_worst"], still["xtalk"]["v_worst"] * (1 - 1e-9))
        self.assertGreaterEqual(moving["xtalk"]["v_worst"], self.d.report["xtalk"]["v_worst"] * (1 - 1e-9))

    def test_lane_skew_is_in_the_margin(self):
        shared = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-23.0, lane_skew=0.07)).report
        self.assertLess(shared["q_min"], self.d.report["q_min"])
        self.assertTrue(shared["meets_ber"])
        # The lock point and the templates are the lane's own, skew or not.
        self.assertEqual(shared["lock_offset"], self.d.report["lock_offset"])

    def test_how_far_off_a_lane_may_be(self):
        # Noise enough for the target to be lost well inside half a symbol.
        d = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-23.0, noise_slow=15e-3))
        r, s = d.report, d.spec
        self.assertTrue(r["meets_ber"])
        ev = engine._Eval(d, int(round(d.tau / d.dt)))
        lock = int(round(r["lock_offset"] / d.dt))

        def ber(shift, scale=1.0):
            return max(engine._figure(ev, d, engine._used_templates(
                d, d.levels, r["gain_lock"] * scale * (1 + sign * s.gain_dither)), lock + shift)[1]
                for sign in (+1, -1))

        for key, sign in (("early", -1), ("late", +1)):
            k = int(round(r["timing_tolerance"][key] / d.dt))
            self.assertGreater(k, d.osr // 20, key)
            self.assertLess(k, d.osr // 2, key)
            self.assertLessEqual(ber(sign * k), s.ber, key)
            self.assertGreater(ber(sign * (k + 1)), s.ber, key)
        for key, sign in (("low", -1), ("high", +1)):
            pc = int(round(100 * r["gain_tolerance"][key]))
            self.assertGreater(pc, 5, key)
            self.assertLessEqual(ber(0, 1.0 + sign * pc / 100.0), s.ber, key)
            if pc < 50:
                self.assertGreater(ber(0, 1.0 + sign * (pc + 1) / 100.0), s.ber, key)

    def test_a_link_that_misses_its_target_may_be_off_by_nothing(self):
        r = engine.design_link(LinkSpec(channel="ucie-s", rate=40e9)).report
        self.assertFalse(r["meets_ber"])
        self.assertEqual(r["timing_tolerance"], dict(early=0.0, late=0.0))
        self.assertEqual(r["gain_tolerance"], dict(low=0.0, high=0.0))


class TestModule(unittest.TestCase):
    """Lanes on one alignment, and matchers with errors of their own."""

    @classmethod
    def setUpClass(cls):
        cls.spec = dict(channel="ucie-a", xtalk_db=-23.0)
        cls.one = cls.module(lanes=1)

    @staticmethod
    def module(**kw):
        """(design, Module) for the test channel; errors come from the tests."""
        d = engine.design_link(LinkSpec(**{**TestModule.spec, **kw}))
        r, s = d.report, d.spec
        k_d = d.blocks["vcdl"]["k_d"]
        z_range = tuple((f * s.vdd - d.blocks["sync"]["vph0"]) * k_d for f in (0.12, 0.88))
        tau_idx, lock = int(round(d.tau / d.dt)), int(round(r["lock_offset"] / d.dt))
        return d, lanes.Module(d, d.levels, tau_idx, lock, r["gain_lock"], d.blocks["dint"]["k_int"], z_range)

    def test_without_errors_the_loops_settle_where_designed(self):
        d, mod = self.one
        res = mod.run(mod.none())
        self.assertTrue(res["locked"].all())
        self.assertLess(abs(res["z"][0]), 1.0)                    # samples: under 1% of a symbol
        self.assertAlmostEqual(res["gain"][0] / d.report["gain_lock"], 1.0, places=2)
        # The lane is what the design says of a lane alone.
        alone = engine.design_link(LinkSpec(**self.spec)).report
        self.assertLess(abs(res["q"][0] / alone["q_min"] - 1.0), 0.02)
        self.assertLessEqual(res["ber"][0], 1e-15)

    def test_margins_are_those_of_the_matchers_read_with_their_errors(self):
        # At a tabulated position: the decision worked out from the engine's
        # own mismatches, with each matcher's gain error and offset put on.
        d, mod = self.one
        s, r = d.spec, d.report
        k_int = d.blocks["dint"]["k_int"]
        ev = engine._Eval(d, int(round(d.tau / d.dt)))
        lock = int(round(r["lock_offset"] / d.dt))
        err = mod.none()
        err["off"][0] = [4e-3, -6e-3, 5e-3, -3e-3]
        err["gam"][0] = [0.03, -0.02, 0.04, -0.05]
        z, gain = 6.0, 1.03
        want = np.inf
        for sign in (+1, -1):
            g = gain * (1 + sign * s.gain_dither)
            used = engine._used_templates(d, d.levels, g)
            _, sigma, dd, xt = engine._margins(ev, d, used, lock + int(z))
            idx = np.arange(len(dd))
            right, wrong = 2 * ev.prev + ev.cur, 2 * ev.prev + 1 - ev.cur
            read = lambda m_, sym: (1 + err["gam"][0][m_]) * k_int * dd[idx, sym] + err["off"][0][m_]
            margin = read(wrong, 1 - ev.cur) - read(right, ev.cur) - k_int * xt
            want = min(want, float((margin / (k_int * sigma)).min()))
        got, _ = mod.margins(err, np.array([z]), np.array([gain]))
        self.assertAlmostEqual(got[0] / want, 1.0, places=6)

    def test_an_offset_between_the_edge_matchers_moves_the_timing(self):
        d, mod = self.one
        r = d.report
        k_int = d.blocks["dint"]["k_int"]
        base = mod.run(mod.none())
        err = mod.none()
        err["off"][0][2] = 2e-3                                  # the falling-edge matcher (10)
        res = mod.run(err)
        # The detector reads the offset as a timing error and the loop moves
        # the window until the two cancel: offset / (k_int * detector slope).
        want = -(2e-3 / k_int) / r["k_pd"] / d.dt
        self.assertGreater(want, 2.0)
        self.assertAlmostEqual((res["z"][0] - base["z"][0]) / want, 1.0, delta=0.08)
        self.assertAlmostEqual(res["moved"][0], res["z"][0] - base["z"][0], places=9)
        # The same offset on both edge matchers moves nothing: only their difference counts.
        err["off"][0][1] = 2e-3
        both = mod.run(err)
        self.assertAlmostEqual(both["z"][0], base["z"][0], places=6)
        # The gain loop compares a matcher with itself: offsets drop out of it.
        self.assertAlmostEqual(both["gain"][0], base["gain"][0], places=9)

    def test_a_lane_follows_its_own_swing_with_its_own_loop(self):
        d, mod = self.one
        err = mod.none()
        err["swing"][0] = 1.10
        res = mod.run(err)
        self.assertAlmostEqual(res["gain"][0] / d.report["gain_lock"], 1.10, places=2)
        self.assertLess(abs(res["z"][0]), 1.0)

    def test_one_alignment_settles_between_its_lanes(self):
        d, mod = self.module(lanes=4, lane_skew=0.07)
        osr = d.osr
        err = mod.none()
        err["late"] = np.array([0.07, 0.07, 0.07, -0.07])
        shared, own = mod.run(err, "shared"), mod.run(err, "own")
        # A loop to each lane takes the lane's skew out.
        self.assertLess(np.abs(own["z"]).max(), 1.0)
        # One loop settles near the middle of the lanes: each then sits off
        # it by its own skew less the mean.
        want = -(err["late"] - err["late"].mean()) * osr
        self.assertLess(np.abs(shared["z"] - want).max(), 1.5)
        self.assertLess(shared["q"].min(), own["q"].min())
        self.assertGreater(shared["q"].min(), 20.0)
        # Offsets: one loop takes the mean of what each lane would do.
        err = mod.none()
        rs = np.random.RandomState(7)
        err["off"] = rs.normal(0.0, 2e-3, (4, 4))
        shared, own = mod.run(err, "shared"), mod.run(err, "own")
        self.assertTrue(own["locked"].all())
        self.assertAlmostEqual(shared["z"][0], own["z"].mean(), delta=0.15 * np.abs(own["z"]).max() + 0.5)
        self.assertLess(np.abs(shared["z"]).max(), np.abs(own["z"]).max())

    def test_an_end_lane_has_one_neighbour(self):
        d, mod = self.module(lanes=4)
        res = mod.run(mod.none())
        self.assertAlmostEqual(res["q"][0], res["q"][3], places=6)
        self.assertAlmostEqual(res["q"][1], res["q"][2], places=6)
        self.assertGreater(res["q"][0], res["q"][1])               # less crosstalk at the ends
        # Every lane is in the design's margin, not only the one designed on.
        self.assertLessEqual(d.report["q_min"], min(d.report["module"]["nominal_q"]) + 1e-9)

    def test_more_modules_work_on_one_alignment(self):
        r = engine.design_link(LinkSpec(lanes=16, lane_skew=0.07, mm_offset=5e-3, mm_gain=0.02,
                                        mm_trials=120, **self.spec)).report
        t = r["module"]["trials"]
        self.assertEqual(t["shared"]["modules_ok"], 1.0)
        self.assertLess(t["own"]["modules_ok"], 0.8)
        self.assertGreater(t["own"]["lost_lock"], 0.2)
        self.assertLess(t["shared"]["lock_rms"], 0.5 * t["own"]["lock_rms"])
        self.assertGreater(t["shared"]["worst_q_median"], 20.0)
        self.assertTrue(r["module"]["instance"]["meets_ber"])
        # With matchers nearly without error every module works either way.
        small = engine.design_link(LinkSpec(lanes=16, lane_skew=0.07, mm_offset=1e-4, mm_trials=40,
                                            **self.spec)).report["module"]["trials"]
        self.assertEqual((small["shared"]["modules_ok"], small["own"]["modules_ok"]), (1.0, 1.0))

    def test_the_module_written_out_depends_on_the_seed_alone(self):
        kw = dict(lanes=3, lane_skew=0.07, mm_offset=3e-3, mm_gain=0.02, mm_swing=0.03, **self.spec)
        a = engine.design_link(LinkSpec(mm_trials=5, **kw)).blocks["module"]
        b = engine.design_link(LinkSpec(mm_trials=40, **kw)).blocks["module"]
        c = engine.design_link(LinkSpec(mm_trials=5, mm_seed=2, **kw)).blocks["module"]
        for key in ("off", "gam", "swing", "late"):
            self.assertEqual(a[key], b[key], key)
            self.assertNotEqual(a[key], c[key], key)
        self.assertEqual(a["lock_shift"], b["lock_shift"])
        self.assertEqual(np.shape(a["off"]), (3, 4))
        self.assertEqual(sorted(set(abs(v) for v in a["late"])), [0.07])
        # The draw itself, from the generator whose stream does not change.
        rs = np.random.RandomState(1)
        self.assertAlmostEqual(a["off"][0][0], rs.normal(0.0, 1.0) * 3e-3, places=15)

    def test_a_trim_takes_each_lane_s_skew_out(self):
        d, mod = self.module(lanes=4, lane_skew=0.12, trim_steps=12)
        osr = d.osr
        self.assertAlmostEqual(mod.trim_step, osr / 64.0, delta=0.01)
        err = mod.none()
        err["late"] = np.array([0.12, 0.12, -0.12, 0.12])
        code = mod.train(err)
        # 0.12 UI is 7.7 codes of 1/64 UI: a late lane's ticks are made later.
        self.assertTrue(all(abs(c - 7.68 * np.sign(l)) <= 1.0 for c, l in zip(code, err["late"])), code)
        plain, trimmed, own = (mod.run(err, how) for how in ("shared", "trim", "own"))
        # Untrimmed the lanes sit either side of the shared window; trimmed
        # each is within a code of its own lock, as with a loop to itself.
        self.assertGreater(np.abs(plain["z"]).max(), 0.1 * osr)
        self.assertLess(np.abs(trimmed["z"]).max(), 1.2 * mod.trim_step)
        self.assertGreater(trimmed["q"].min(), plain["q"].min() + 5.0)
        self.assertGreater(trimmed["q"].min(), 0.95 * own["q"].min())
        self.assertEqual(list(trimmed["code"]), list(code))
        self.assertEqual(list(plain["code"]), [0, 0, 0, 0])

    def test_offsets_do_not_mislead_the_trim(self):
        # A loop reads an offset between its two edge matchers as timing.  The
        # trim compares the same matchers at each code: the offsets drop out.
        d, mod = self.module(lanes=4, lane_skew=0.12, trim_steps=12)
        err = mod.none()
        err["late"] = np.array([0.12, -0.12, -0.12, 0.12])
        clean = mod.train(err)
        err["off"] = np.random.RandomState(4).normal(0.0, 10e-3, (4, 4))
        self.assertEqual(list(mod.train(err)), list(clean))
        own = mod.run(err, "own")
        self.assertGreater(np.abs(own["z"]).max(), 0.08 * d.osr)        # what the loops make of them
        # On the shared loop the trimmed lanes move together, by the mean.
        trimmed = mod.run(err, "trim")
        self.assertLess(np.ptp(trimmed["z"]), 2.5 * mod.trim_step)
        self.assertLess(abs(trimmed["z"].mean()), np.abs(own["z"]).max())

    def test_a_trim_that_cannot_reach_stops_at_its_last_code(self):
        d, mod = self.module(lanes=2, lane_skew=0.12, trim_steps=2)
        err = mod.none()
        err["late"] = np.array([0.12, -0.12])
        # The last code but the dither's: the window has to go a code beyond.
        self.assertEqual(list(mod.train(err)), [1, -1])
        s = d.spec
        self.assertAlmostEqual(s.skew_left, 0.12 - 1 / 64.0, places=12)
        self.assertAlmostEqual(LinkSpec(lane_skew=0.12, trim_steps=12).resolved().skew_left, 0.5 / 64, places=12)
        self.assertEqual(LinkSpec(lane_skew=0.12).resolved().skew_left, 0.12)
        self.assertEqual(LinkSpec(trim_steps=12).resolved().skew_left, 0.0)

    def test_trimmed_modules_work_where_the_skew_was_too_much(self):
        # Noise enough for a lane 0.12 UI off its window to miss the target.
        r = engine.design_link(LinkSpec(lanes=8, lane_skew=0.12, noise_slow=16e-3, mm_offset=2e-3,
                                        trim_steps=12, mm_trials=60, **self.spec)).report
        t = r["module"]["trials"]
        self.assertEqual(sorted(t), ["own", "shared", "trim"])
        self.assertLess(t["shared"]["modules_ok"], 0.9)
        self.assertEqual(t["trim"]["modules_ok"], 1.0)
        self.assertGreater(t["trim"]["worst_q_median"], t["shared"]["worst_q_median"] + 1.0)
        self.assertEqual(t["trim"]["at_end"], 0.0)
        # With the trim, the design's own margin has half a code of skew left in it.
        untrimmed = engine.design_link(LinkSpec(lanes=8, lane_skew=0.12, noise_slow=16e-3, mm_trials=1,
                                                **self.spec)).report
        self.assertGreater(r["q_min"], untrimmed["q_min"] + 1.0)

    def test_the_window_allows_for_the_middle_of_the_trim(self):
        # A lane's ticks are later by its trim, half its range at the middle
        # code: the start of the delay control and the coarse tick take that out.
        kw = dict(lanes=2, **self.spec)
        plain = engine.design_link(LinkSpec(mm_trials=1, **kw))
        trim = engine.design_link(LinkSpec(mm_trials=1, trim_steps=12, **kw))
        s = trim.spec
        self.assertAlmostEqual(s.trim_delay * 1e15, round(s.trim_delay * 1e15), places=6)

        def start(d, extra):
            b = d.blocks
            return (b["vcdl"]["k_d"] * b["sync"]["vph0"] + b["tgen"]["coarse"] * d.tick + extra) % d.ui

        self.assertAlmostEqual(start(plain, 0.0), start(trim, 12 * s.trim_delay), delta=1e-18)
        self.assertEqual(trim.blocks["module"]["trim"], [0, 0])
        self.assertNotIn("trim", plain.report["module"]["trials"])
        self.assertTrue(LinkSpec(trim_steps=4).resolved().is_module)
        for kw in (dict(trim_steps=-1), dict(trim_steps=30), dict(trim_step=0.0),
                   dict(trim_steps=12, trim_dither=0), dict(trim_steps=12, trim_dither=12),
                   dict(trim_steps=12, trim_dither=2),          # five codes at once: over a tick
                   dict(trim_steps=12, trim_avg=20), dict(trim_steps=12, trim_avg=4)):
            with self.assertRaises(ValueError, msg=kw):
                LinkSpec(**kw).resolved()
        self.assertEqual(s.trim_train, 32 * (12 + 4))

    def test_the_trim_settles_where_late_and_early_read_alike(self):
        # The rule the lane's trainer follows: the window a code late against
        # a code early, the same matchers read at both.
        d, mod = self.module(lanes=2, lane_skew=0.12, trim_steps=12)
        err = mod.none()
        err["late"] = np.array([0.12, -0.12])
        code = mod.train(err)
        tab, lanes_ = mod.groups[0]
        own = -err["late"] * d.osr
        gain = np.full((2, 1), d.report["gain_lock"])

        def read(c, sign):
            pos = own[:, None] + (np.array([c]).T + sign) * mod.trim_step
            return mod._detect(tab, lanes_, err, pos, gain)[3][:, 0]

        # At the code late reads no less than early; a code before, it read less.
        self.assertTrue((read(code, +1) >= read(code, -1)).all())
        self.assertTrue((read(code - 1, +1) < read(code - 1, -1)).all())

    def test_a_lane_alone_is_not_a_module(self):
        r = engine.design_link(LinkSpec(**self.spec))
        self.assertIsNone(r.report["module"])
        self.assertNotIn("module", r.blocks)
        for kw in (dict(lanes=0), dict(lanes=200), dict(mm_offset=-1e-3), dict(mm_gain=0.3),
                   dict(mm_trials=0)):
            with self.assertRaises(ValueError, msg=kw):
                LinkSpec(**kw).resolved()


class TestDesign(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d1 = engine.design_link(LinkSpec())
        cls.d0 = engine.design_link(LinkSpec(history=0))

    def test_default_link_meets_its_target(self):
        r = self.d1.report
        self.assertTrue(r["meets_ber"])
        self.assertGreater(r["q_min"], 8.0)
        self.assertEqual(r["matchers"], 4)
        self.assertEqual(self.d0.report["matchers"], 2)

    def test_lock_points_are_near_the_design(self):
        for d in (self.d1, self.d0):
            r = d.report
            self.assertLess(abs(r["lock_offset"]), 0.05 * r["ui"])
            self.assertLess(abs(r["gain_lock"] - 1.0), 0.05)
            # The detectors pull towards the lock point from either side.
            self.assertLess(r["k_pd"], 0.0)
            self.assertGreater(r["k_g"], 0.0)

    def test_templates_are_on_the_quantiser_grid(self):
        s = self.d1.spec
        lsb = engine.full_scale(s) / (2 ** s.template_bits - 1)
        for key, lv in self.d1.levels.items():
            self.assertEqual(len(lv), s.steps)
            codes = np.asarray(lv) / lsb
            self.assertTrue(np.allclose(codes, np.round(codes), atol=1e-9), key)
            self.assertTrue((np.asarray(lv) >= 0).all() and (np.asarray(lv) <= engine.full_scale(s)).all())

    def test_one_template_is_high_and_the_other_low(self):
        lv = self.d1.levels
        mid = self.d1.spec.swing / 2.0
        self.assertGreater(np.mean(lv[(1, 1)]), mid)
        self.assertLess(np.mean(lv[(0, 0)]), mid)

    def test_start_voltages_put_the_window_where_it_was_designed(self):
        # window start = clock + control ramp/2 + k_d * vph + coarse ticks
        d = self.d1
        b, r = d.blocks, d.report
        start = d.t_ctl / 2.0 + b["vcdl"]["k_d"] * b["sync"]["vph0"] + b["tgen"]["coarse"] * d.tick
        want = (r["tau"] + r["lock_offset"]) % d.ui
        self.assertAlmostEqual((start - want) / d.ui % 1.0, 0.0, places=6)
        self.assertGreater(b["sync"]["vph0"], 0.2 * d.spec.vdd)
        self.assertLess(b["sync"]["vph0"], 0.8 * d.spec.vdd)

    def test_ber_estimate_against_a_monte_carlo_of_the_decision(self):
        # With white noise large enough to count errors, the decision rule
        # (least integrated squared difference) is run on noisy waveforms.
        s = LinkSpec(noise_density=1e-6, noise_slow=0.0, jitter=0.0, template_bits=0)
        d = engine.design_link(s)
        ev = engine._Eval(d, int(round(d.tau / d.dt)))
        used = engine._used_templates(d, d.levels)
        _, est, *_ = engine._figure(ev, d, used)
        self.assertGreater(est, 1e-4)
        self.assertLess(est, 0.2)
        rows, _ = ev.rows()
        rng = np.random.default_rng(1)
        sigma = d.spec.noise_density * math.sqrt(1.0 / (2.0 * d.dt))
        wrong = total = 0
        for _ in range(40):
            noisy = rows + rng.normal(0.0, sigma, rows.shape)
            dd = np.zeros((len(rows), 2))
            for ctx in d.contexts:
                sel = ev.prev == ctx
                for sym in (0, 1):
                    dd[sel, sym] = (d.weights * (noisy[sel] - used[(ctx, sym)]) ** 2).sum(axis=1)
            wrong += int((np.argmin(dd, axis=1) != ev.cur).sum())
            total += len(rows)
        mc = wrong / total
        self.assertGreater(wrong, 100)
        self.assertLess(abs(math.log(mc / est)), math.log(1.3), "estimate %.3g, counted %.3g" % (est, mc))

    def test_rate_walk_stops_where_the_target_is_missed(self):
        s = LinkSpec(channel="organic", length=10e-3)
        best, table = engine.max_rate(s, steps=12)
        self.assertIsNotNone(best)
        self.assertGreater(best, 4e9)
        self.assertGreater(table[-1][1], s.ber)
        self.assertTrue(all(ber <= s.ber for _, ber in table[:-1]))
        self.assertFalse(engine.design_link(
            LinkSpec(channel="organic", length=10e-3, rate=table[-1][0])).report["meets_ber"])


if __name__ == "__main__":
    unittest.main()
