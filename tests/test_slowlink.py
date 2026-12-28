# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""A link far below the process's fastest (200 Mb/s on SG13G2): what its long
symbol asks of the testbench, of the integrator's twin and of several twins
built at once.  No simulator is needed.
"""

import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peregrine import engine
from peregrine.emit import write_all
from peregrine.pdk import sg13g2
from peregrine.spec import LinkSpec
from peregrine.twin import cmp_sg13g2, dint_sg13g2, ngspice


def link(rate, **kw):
    return engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=rate, **kw))


class TestTestbench(unittest.TestCase):
    def test_its_watchdog_counts_symbols(self):
        # (symbols + 40) * 5 000 000 fs is more than 32 bits hold: as one delay it wrapped and
        # ended the run after 81 symbols
        for kw in (dict(), dict(lanes=3)):
            tmp = tempfile.mkdtemp(prefix="pgrin-slow-")
            self.addCleanup(shutil.rmtree, tmp, True)
            write_all(link(200e6, **kw), tmp)
            with open(os.path.join(tmp, "vams", "tk_tb.vams")) as f:
                tb = f.read()
            self.assertRegex(tb, r"repeat \(`PGRIN_NSYM \+ (\d+ \+ )?40\) #\(5000000\) ;")
            self.assertNotRegex(tb, r"#\(\(`PGRIN_NSYM[^;]*\*")


class TestSlowIntegrator(unittest.TestCase):
    def test_how_much_less_current_to_begin_with(self):
        self.assertEqual(dint_sg13g2.slow_for(link(4e9)), 1)
        self.assertEqual(dint_sg13g2.slow_for(link(4e9, hold_ticks=4)), 1)
        self.assertEqual(dint_sg13g2.slow_for(link(3e9)), 1)
        self.assertEqual(dint_sg13g2.slow_for(link(2e9)), 2)
        self.assertEqual(dint_sg13g2.slow_for(link(1e9)), 2)
        self.assertEqual(dint_sg13g2.slow_for(link(200e6)), 10)

    def test_a_fast_link_s_twin_is_as_it_was(self):
        size = dict(units=1, c_int=10e-15, w_rst=6e-6)
        net = dint_sg13g2.netlist("x", size, dialect="ngspice")
        self.assertIn("iref2 vbq 0 dc 5e-05\n", net)
        self.assertRegex(net, r"\nxo1 q b to vdd sg13_lv_pmos w=4e-06 l=1.3e-07 ng=4 m=1\n")
        self.assertEqual(dint_sg13g2.bias(size), dint_sg13g2.BIAS)
        self.assertEqual(net, dint_sg13g2.netlist("x", dict(size, slow=1), dialect="ngspice"))

    def test_a_slowed_pair(self):
        size = dict(units=1, c_int=10e-15, w_rst=2e-6, slow=10, pieces=4)
        net = dint_sg13g2.netlist("x", size, dialect="ngspice")
        # a tenth of the bias current into the same mirror, the pair as wide and longer
        self.assertIn("iref2 vbq 0 dc 5e-06\n", net)
        self.assertIn("iref1 vbp 0 dc 0.0001\n", net)
        self.assertRegex(net, r"\nxo1 q b to vdd sg13_lv_pmos w=4e-06 l=5e-07 ng=4 m=1\n")
        self.assertRegex(net, r"\nxo2 0 s to vdd sg13_lv_pmos w=4e-06 l=5e-07 ng=4 m=1\n")
        self.assertRegex(net, r"\nxmb2 vbq vbq vdd vdd sg13_lv_pmos w=4e-06 l=5e-07 ng=5 m=1\n")
        # nothing else of it moves
        fast = dint_sg13g2.netlist("x", dict(size, slow=1), dialect="ngspice")
        differ = [(a, b) for a, b in zip(net.splitlines(), fast.splitlines()) if a != b]
        self.assertEqual(sorted(a.split()[0] for a, _ in differ), ["iref2", "xo1", "xo2"])
        self.assertEqual(dint_sg13g2.bias(size), (("vbp", 100e-6), ("vbq", 5e-6)))

    def test_the_sizing_finds_the_current(self):
        # runs of the twin stood in for: an output that stands too high at first, and a pair
        # whose gain falls nearly as fast as its current
        d = link(200e6)
        k = d.blocks["dint"]["k_int"]
        tried = []
        r4 = dint_sg13g2.passives(dict(units=1, c_int=1e-15, pieces=4))["unit"]

        def gain(design, twins_dir, sub):
            with open(os.path.join(twins_dir, sub + ".sp")) as f:
                net = f.read()
            i = float(re.search(r"iref2 vbq 0 dc (\S+)", net).group(1))
            c = float(re.search(r"cint out 0 (\S+)", net).group(1)) + 7e-15
            pieces = 4.0 * float(re.search(r"rs s 0 (\S+)", net).group(1)) / r4
            tried.append((round(50e-6 / i), round(pieces)))
            gm2 = 3.0e-5 * (pieces / 4.0) * (i / 5e-6) ** 0.9
            # at a tenth of the current and four pieces, 0.29 V on the capacitance the gain asks for
            return gm2 / c, 0.29 * (i / 5e-6) * (3.0e-5 / k / c)

        cards = lambda *a: mock.Mock(mos=lambda *a: "m", text=lambda *a: "")
        tmp = tempfile.mkdtemp(prefix="pgrin-slow-")
        self.addCleanup(shutil.rmtree, tmp, True)
        said = []
        with mock.patch.object(dint_sg13g2, "_gain", gain), mock.patch.object(dint_sg13g2.sg13g2, "Cards", cards):
            size, gm2, c_par = dint_sg13g2.size_twin(d, tmp, "x", said.append, None, dict(load=12e-15))
        # less current was tried and did not help: more pieces did
        self.assertEqual([x for k_, x in enumerate(tried) if k_ % 2 == 0], [(10, 4), (18, 4), (10, 5), (14, 5), (10, 6)])
        self.assertEqual((size["slow"], size["pieces"]), (10, 6))
        self.assertTrue(any("would stand at" in line for line in said), said)
        self.assertTrue(any("would still stand at" in line for line in said), said)
        self.assertAlmostEqual(c_par, 7e-15, delta=0.1e-15)
        c_total = gm2 / k
        self.assertLessEqual(0.29 * (3.0e-5 / k / c_total), dint_sg13g2.STANDING)
        self.assertAlmostEqual(dint_sg13g2.passives(size)["cint"][2] + 7e-15 + 12e-15, c_total, delta=0.5e-15)
        # a pair whose gain holds up takes less current and keeps its pieces
        tried.clear()

        def strong(design, twins_dir, sub):
            g, base = gain(design, twins_dir, sub)
            i = 50e-6 / tried[-1][0]
            return g * (i / 5e-6) ** -0.5, base             # the gain as the 0.4th power of the current
        with mock.patch.object(dint_sg13g2, "_gain", strong), mock.patch.object(dint_sg13g2.sg13g2, "Cards", cards):
            less, _, _ = dint_sg13g2.size_twin(d, tmp, "x", lambda *a: None, None, dict(load=12e-15))
        self.assertGreater(less["slow"], 10)
        self.assertEqual(less["pieces"], 4)
        # a size that is given its current keeps it
        tried.clear()
        with mock.patch.object(dint_sg13g2, "_gain", gain), mock.patch.object(dint_sg13g2.sg13g2, "Cards", cards):
            again, _, _ = dint_sg13g2.size_twin(d, tmp, "x", lambda *a: None, None, dict(load=12e-15, slow=10))
        self.assertEqual((again["slow"], again["pieces"]), (10, 4))
        self.assertEqual(len(tried), 2)


FAKE = """#!/bin/sh
# openvaf-r, stood in for: its object files are beside its output, under the output's name
out="$3"
obj="${out%.osdi}.o"
if [ -e "$obj" ]; then echo "another compile is using $obj" >&2; exit 1; fi
: > "$obj"
sleep 0.2
echo model > "$out"
rm -f "$obj"
"""


class TestReadingTheComparatorsBits(unittest.TestCase):
    def test_a_bench_reads_a_set_s_bit_while_its_flip_flop_has_it(self):
        # A set's flip-flop takes bit n two symbols after its strobe and the next bit two symbols
        # later, each a clock buffer, a delay cell and a flip-flop after the clock.  At 4 Gb/s and
        # faster the benches read where they always did: half a symbol after the second clock.
        for rate in (4e9, 5e9, 8e9):
            ui = 1.0 / rate
            self.assertAlmostEqual(2.0 * ui + cmp_sg13g2.read_after(ui), 2.5 * ui, delta=1e-18)
        # On a slow link half a symbol is nanoseconds, and the flip-flop has the next bit by
        # then: the read stays as near the clock as it is at 4 Gb/s.
        for rate in (200e6, 1e9, 2e9):
            self.assertEqual(cmp_sg13g2.read_after(1.0 / rate), 125e-12)
        self.assertEqual(cmp_sg13g2.READ_AFTER, 0.5 / 4e9)

    def test_a_slow_link_s_strobes_go_to_the_end_of_its_hold(self):
        fast = link(4e9, hold_ticks=4)
        at = cmp_sg13g2.strobes(fast)
        # at 4 Gb/s as they were: a tick apart, all sent before the integrators stop
        self.assertEqual(at, [k * fast.tick for k in range(-17, -1)])
        self.assertEqual(cmp_sg13g2.clock_edge(fast), fast.tick)
        slow = link(200e6)
        at = cmp_sg13g2.strobes(slow)
        self.assertEqual(len(at), 16)
        # from as early as a 4 Gb/s link's first to the end of the hold: the clock buffers take a
        # fraction of one of its ticks
        self.assertAlmostEqual(at[0], -17 * 15.625e-12, delta=1e-15)
        self.assertAlmostEqual(at[-1], slow.spec.hold_ticks * slow.tick, delta=1e-15)
        self.assertGreater(at[-1], 0.5e-9)
        steps = [b - a for a, b in zip(at, at[1:])]
        self.assertAlmostEqual(min(steps), max(steps), delta=1e-15)
        self.assertLess(max(steps), slow.tick / 4.0)
        # and the clock the benches give the comparators has a cell's edge, not a tick of 312 ps
        self.assertEqual(cmp_sg13g2.clock_edge(slow), 15.625e-12)


class TestCompilingAtOnce(unittest.TestCase):
    def test_twins_built_at_once_share_one_compile(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-slow-")
        self.addCleanup(shutil.rmtree, tmp, True)
        src = os.path.join(tmp, "pdk", "psp103")
        os.makedirs(src)
        os.makedirs(os.path.join(tmp, "pdk", "r3_cmc"))
        for path in (os.path.join(src, "psp103.va"), os.path.join(src, "psp103_nqs.va"),
                     os.path.join(tmp, "pdk", "r3_cmc", "r3_cmc.va")):
            with open(path, "w") as f:
                f.write("// model\n")
        bindir = os.path.join(tmp, "bin")
        os.makedirs(bindir)
        exe = os.path.join(bindir, "openvaf-r")
        with open(exe, "w") as f:
            f.write(FAKE)
        os.chmod(exe, os.stat(exe).st_mode | stat.S_IXUSR)
        cache = os.path.join(tmp, "cache")
        got, failed = [], []

        def build():
            try:
                got.append(ngspice.compile_models(cache))
            except ValueError as e:
                failed.append(str(e))

        with mock.patch.object(sg13g2, "psp_source", lambda root=None: os.path.join(src, "psp103.va")), \
                mock.patch.dict(os.environ, {"PATH": bindir + os.pathsep + os.environ["PATH"]}):
            threads = [threading.Thread(target=build) for _ in range(5)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(failed, [])
        self.assertEqual(len(got), 5)
        for paths in got:
            self.assertEqual([os.path.basename(p) for p in paths], ["psp103.osdi", "psp103_nqs.osdi", "r3_cmc.osdi"])
            for p in paths:
                self.assertTrue(os.path.isfile(p))
        # nothing of a compile is left beside the models
        self.assertEqual(sorted(n for n in os.listdir(cache) if not n.startswith(".lock")),
                         ["psp103.osdi", "psp103_nqs.osdi", "r3_cmc.osdi"])


if __name__ == "__main__":
    unittest.main()
