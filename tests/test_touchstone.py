# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The channel as S-parameters (channel.sparameters(), channel.touchstone(),
`pgrin touchstone`): what is inside the ports, that loading them as the
engine's circuit is loaded gives the engine's own responses, and the file."""

import os
import shutil
import tempfile
import unittest
from unittest import mock

import numpy as np

from peregrine import channel
from peregrine.cli import main
from peregrine.spec import LinkSpec

try:
    import skrf
except ImportError:
    skrf = None


def at_the_pads(spec, f, z0=50.0):
    """V(each port) / V(a driver's level), for a driver at each sending pad in
    turn: [source line][port], from the S-parameters alone.  Every sending
    pad has a driver's resistance to its (quiet) level, every receiving pad
    what ends the line.  With voltage waves a and b at the ports, V = a + b,
    b = S a and a = G b + a_s, where G holds each port's reflection and a_s
    the wave the one source sends into z0."""
    s = channel.sparameters(spec, f, z0)
    m = s.shape[1] // 2
    g_s = (spec.r_tx - z0) / (spec.r_tx + z0)
    g_l = (spec.r_end - z0) / (spec.r_end + z0) if spec.r_end > 0 else 1.0
    gamma = np.diag([g_s] * m + [g_l] * m)
    eye = np.eye(2 * m)
    out = np.empty((m, len(f), 2 * m), dtype=complex)
    for j in range(m):
        a_s = np.zeros(2 * m)
        a_s[j] = (1.0 - g_s) / 2.0
        for k in range(len(f)):
            out[j, k] = (eye + s[k]) @ np.linalg.solve(eye - gamma @ s[k], a_s)
    return out


class TestSparameters(unittest.TestCase):
    def freqs(self, spec, n=200):
        return np.linspace(0.0, 8.0 * spec.rate, n)

    def test_a_line_at_rest_is_its_resistance(self):
        s = LinkSpec(name="t", process="sg13g2", rate=4e9).resolved()
        sp = channel.sparameters(s, np.array([0.0]))
        r = s.r_per_m * s.length                    # 17 ohm between ports of 50
        self.assertEqual(sp.shape, (1, 2, 2))
        self.assertAlmostEqual(sp[0, 1, 0], 100.0 / (100.0 + r), places=12)
        self.assertAlmostEqual(sp[0, 0, 0], r / (100.0 + r), places=12)
        np.testing.assert_allclose(sp[0], sp[0].T)

    def test_it_is_reciprocal_and_loses_power(self):
        for kw in (dict(process="sg13g2", rate=4e9), dict(channel="ucie-s"), dict(channel="ucie-a", c_tx=250e-15)):
            s = LinkSpec(name="t", **kw).resolved()
            sp = channel.sparameters(s, self.freqs(s))
            np.testing.assert_allclose(sp[:, 0, 1], sp[:, 1, 0], rtol=1e-12, atol=1e-15)
            # no more comes out of the two ports than goes into one
            self.assertTrue(np.all(np.abs(sp[:, 0, 0]) ** 2 + np.abs(sp[:, 1, 0]) ** 2 <= 1.0 + 1e-12))

    def test_the_pads_are_inside_the_ports(self):
        s = LinkSpec(name="t", process="sg13g2", rate=4e9).resolved()
        bare = LinkSpec(**{**s.__dict__, "c_tx": 0.0, "c_rx": 0.0})
        f = np.array([20e9])
        self.assertGreater(abs(channel.sparameters(s, f)[0, 0, 0] - channel.sparameters(bare, f)[0, 0, 0]), 0.05)
        # and they are not alike when the pads are not: more is reflected where there is more of it
        lop = LinkSpec(**{**s.__dict__, "c_tx": 400e-15})
        sp = channel.sparameters(lop, f)[0]
        self.assertGreater(abs(sp[0, 0]), abs(sp[1, 1]) + 0.05)

    def test_loaded_as_the_engines_circuit_it_gives_the_engines_response(self):
        """The driver's resistance at one port and what ends the line at the
        other: the same ratio channel.responses() has, whatever the ports
        are referred to."""
        for kw in (dict(process="sg13g2", rate=4e9),                                # open at the far pad
                   dict(process="sg13g2", rate=200e6, length=2e-3),
                   dict(channel="ucie-s"), dict(channel="organic"),                  # terminated
                   dict(process="sg13g2", rate=4e9, bidir=True)):                    # the far driver ends it
            s = LinkSpec(name="t", **kw).resolved()
            f = self.freqs(s)
            want = channel.responses(s, f)[0]
            for z0 in (50.0, 75.0, 10.0):
                got = at_the_pads(s, f, z0)[0, :, 1]
                np.testing.assert_allclose(got, want, rtol=1e-9, atol=1e-12, err_msg="%s at %g ohm" % (kw, z0))

    def test_the_sending_pad_is_the_one_a_drivers_echo_is_at(self):
        s = LinkSpec(name="t", process="sg13g2", rate=4e9, bidir=True).resolved()
        f = self.freqs(s)
        np.testing.assert_allclose(at_the_pads(s, f)[0, :, 0], channel.responses(s, f, near=True)[0], rtol=1e-9, atol=1e-12)

    def test_lines_side_by_side_are_one_network(self):
        """Three lines (a lane and its neighbours), and a module of four: the
        through response and every neighbour's crosstalk from the one matrix."""
        for kw, m in ((dict(channel="organic", xtalk_db=-30.0), 3), (dict(lanes=4, xtalk_db=-28.0), 4)):
            s = LinkSpec(name="t", **kw).resolved()
            f = self.freqs(s, 60)
            sp = channel.sparameters(s, f)
            self.assertEqual(sp.shape, (60, 2 * m, 2 * m))
            np.testing.assert_allclose(sp, np.transpose(sp, (0, 2, 1)), rtol=1e-10, atol=1e-14)
            v = at_the_pads(s, f)
            for lane in range(m):
                through, xts = channel.responses(s, f, lane)
                np.testing.assert_allclose(v[lane, :, m + lane], through, rtol=1e-9, atol=1e-12)
                for j, xt in zip(channel.aggressors(s, lane), xts):
                    np.testing.assert_allclose(v[j, :, m + lane], xt, rtol=1e-9, atol=1e-12)
                # and at the drivers' own end
                near, nxts = channel.responses(s, f, lane, near=True)
                np.testing.assert_allclose(v[lane, :, lane], near, rtol=1e-9, atol=1e-12)
                for j, xt in zip(channel.aggressors(s, lane), nxts):
                    np.testing.assert_allclose(v[j, :, lane], xt, rtol=1e-9, atol=1e-12)

    def test_the_engines_own_response_is_what_it_was(self):
        """_chain() was taken apart for this; a value from before."""
        s = LinkSpec(name="t", process="sg13g2", rate=4e9).resolved()
        got = channel.responses(s, np.array([0.0, 2e9, 10e9]))[0]
        self.assertEqual(got[0], 1.0)
        np.testing.assert_allclose(got[1:], [0.9433135385 - 0.2941154512j, 0.1795324164 - 0.8599763381j], rtol=1e-9)


class TestTouchstone(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pgrin-touchstone-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_the_frequencies_are_the_engines_unless_given(self):
        s = LinkSpec(name="t", process="sg13g2", rate=4e9).resolved()
        f = channel.touchstone_frequencies(s)
        self.assertEqual((f[0], f[-1], len(f)), (0.0, 256e9, 4097))
        self.assertAlmostEqual(f[1], 4e9 / 64)
        f = channel.touchstone_frequencies(s, 20e9, 201)
        self.assertEqual((f[0], f[-1], len(f)), (0.0, 20e9, 201))
        self.assertEqual(len(channel.touchstone_frequencies(s, 20e9)), 321)

    def test_a_two_ports_file(self):
        s = LinkSpec(name="saker", process="sg13g2", rate=4e9).resolved()
        f = np.array([0.0, 1e9, 2e9])
        lines = channel.touchstone(s, f).splitlines()
        notes = [l for l in lines if l.startswith("!")]
        data = [l for l in lines if not l.startswith(("!", "#"))]
        self.assertEqual([l for l in lines if l.startswith("#")], ["# Hz S RI R 50"])
        self.assertEqual(len(data), 3)
        self.assertIn("2 mm of line: 8.5 kohm, 350 nH and 150 pF a metre, as 4 pi sections", notes[1])
        text = " ".join(notes)
        self.assertIn("The pads' capacitances are inside the ports", text)
        self.assertIn("Not in the file: the driver (40 ohm in series", text)
        self.assertIn("nothing: it is open", text)
        row = [float(x) for x in data[1].split()]
        self.assertEqual(row[0], 1e9)
        sp = channel.sparameters(s, f)[1]
        np.testing.assert_allclose(row[1:], [sp[0, 0].real, sp[0, 0].imag, sp[1, 0].real, sp[1, 0].imag,
                                             sp[0, 1].real, sp[0, 1].imag, sp[1, 1].real, sp[1, 1].imag], rtol=1e-11)
        self.assertIn("# Hz S RI R 75", channel.touchstone(s, f, 75.0))

    def test_a_two_port_has_s21_before_s12(self):
        s = LinkSpec(name="t", process="sg13g2", rate=4e9).resolved()
        odd = np.array([[[11 + 1j, 12 + 2j], [21 + 3j, 22 + 4j]]])
        with mock.patch.object(channel, "sparameters", return_value=odd):
            row = [l for l in channel.touchstone(s, np.array([1e9])).splitlines() if not l.startswith(("!", "#"))][0]
        self.assertEqual([float(x) for x in row.split()], [1e9, 11, 1, 21, 3, 12, 2, 22, 4])

    def test_a_terminated_line_says_what_ends_it(self):
        text = channel.touchstone(LinkSpec(name="t", channel="ucie-s").resolved(), np.array([0.0, 1e9]))
        self.assertIn("what ends the line at the receiving pad (50 ohm to 0 V)", text)

    def test_more_lines_are_rows_of_four(self):
        s = LinkSpec(name="t", channel="organic", xtalk_db=-30.0).resolved()        # a lane and a neighbour each side
        f = np.array([0.0, 1e9])
        lines = channel.touchstone(s, f).splitlines()
        self.assertTrue(any("3 lines side by side" in l for l in lines))
        self.assertTrue(any("Ports 1 to 3" in l and "ports 4 to 6" in l for l in lines))
        data = [l for l in lines if not l.startswith(("!", "#"))]
        self.assertEqual(len(data), 2 * 6 * 2)                  # each of six rows on two lines, twice
        first = [float(x) for x in data[12].split()]            # the second frequency's first line
        self.assertEqual(first[0], 1e9)
        sp = channel.sparameters(s, f)[1]
        np.testing.assert_allclose(first[1:], np.ravel([[sp[0, j].real, sp[0, j].imag] for j in range(4)]), rtol=1e-11)
        rest = [float(x) for x in data[13].split()]             # the row goes on without the frequency
        np.testing.assert_allclose(rest, np.ravel([[sp[0, j].real, sp[0, j].imag] for j in (4, 5)]), rtol=1e-11)

    @unittest.skipUnless(skrf, "needs scikit-rf")
    def test_scikit_rf_reads_it_and_loads_it_to_the_engines_response(self):
        for kw, ports in ((dict(process="sg13g2", rate=4e9), 2), (dict(channel="ucie-s"), 2),
                          (dict(channel="organic", xtalk_db=-30.0), 6)):
            s = LinkSpec(name="t", **kw).resolved()
            f = channel.touchstone_frequencies(s, 8 * s.rate, 161)
            path = os.path.join(self.tmp, "t.s%dp" % ports)
            with open(path, "w") as fh:
                fh.write(channel.touchstone(s, f))
            n = skrf.Network(path)
            self.assertEqual(n.s.shape, (161, ports, ports))
            np.testing.assert_allclose(n.f, f, rtol=1e-12)
            np.testing.assert_allclose(n.z0, 50.0)
            np.testing.assert_allclose(n.s, channel.sparameters(s, f), rtol=1e-10, atol=1e-12)
            if ports != 2:
                continue
            # its ports referred to the driver's resistance and to what ends the line (or to a
            # resistance that stands for an open pad): S21 is then twice the ratio, times sqrt(z1 / z2)
            z2 = s.r_end if s.r_end > 0 else 1e9
            n.renormalize([s.r_tx, z2])
            got = n.s[:, 1, 0] / 2.0 * np.sqrt(z2 / s.r_tx)
            # 1e9 ohm is not quite an open pad (a few parts in 1e8), and more would cost scikit-rf digits
            np.testing.assert_allclose(got, channel.responses(s, f)[0], rtol=1e-6, atol=1e-7)


class TestCommand(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pgrin-touchstone-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.said = []

    def run_it(self, *args):
        with mock.patch("builtins.print", lambda *a, **k: self.said.append(" ".join(str(x) for x in a))):
            return main(["touchstone"] + list(args))

    def test_it_writes_the_file_and_says_what_is_in_it(self):
        path = os.path.join(self.tmp, "x.s2p")
        self.assertEqual(self.run_it("--process", "sg13g2", "--rate", "4G", "--name", "saker", "-o", path), 0)
        self.assertIn("1 line between its pads, 4097 frequencies from 0 to 256 GHz, referred to 50 ohm", self.said[0])
        self.assertIn("100 fF where a symbol is sent, 100 fF where it is received", self.said[1])
        self.assertIn("the driver (40 ohm in series, its edge) and what ends the line (nothing: the far pad is open)",
                      self.said[2])
        with open(path) as f:
            text = f.read()
        s = LinkSpec(name="saker", process="sg13g2", rate=4e9).resolved()
        self.assertEqual(text, channel.touchstone(s))

    def test_the_name_and_the_ports_make_the_files_name(self):
        was = os.getcwd()
        os.chdir(self.tmp)
        try:
            self.assertEqual(self.run_it("--channel", "organic", "--name", "kite", "--xtalk-db", "-30",
                                         "--fmax", "20G", "--points", "11", "--z0", "75"), 0)
        finally:
            os.chdir(was)
        with open(os.path.join(self.tmp, "kite.s6p")) as f:
            text = f.read()
        self.assertIn("# Hz S RI R 75", text)
        self.assertIn("3 lines between their pads, 11 frequencies from 0 to 20 GHz, referred to 75 ohm", self.said[0])
        self.assertIn("what ends the line (50 ohm to 200 mV)", self.said[2])


if __name__ == "__main__":
    unittest.main()
