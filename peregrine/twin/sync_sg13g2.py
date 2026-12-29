# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The alignment loops on IHP SG13G2 (1.2 V CMOS): two switched-capacitor
integrators.

The block holds the mismatch of the matcher that won, apart for rising and
falling edges and for the two halves of the amplitude dither, and works the
delay's control (vph) by what the falling edges' holds are more than the
rising ones', and the gain control (vgn) by what one half's are more than
the other's.  In the link's model a millivolt wrong in the first of those
differences is a hundredth of a symbol in where the timing rests: pairs of
transistors each on its own hold, which are millivolts apart, will not do.

Holds.  Four capacitors, each put on its matcher's output by its strobe
through one small switch.  The matcher's output is a capacitor too, and
smaller: a hold takes a part of the way to each new value, the same part in
all four.

Differences.  Each loop has two capacitors.  One plate of each is on the
loop's integrator's input, for good; the other is driven by a source
follower whose gate a pair of switches puts on one hold or on another.
Once in eight symbols every follower goes from the hold it is on to its
other one, and what goes into the integrator is the capacitor times what
the follower's output moved by: the difference of the two holds, with
nothing of the follower's own offset in it, since both come through the
one follower, nor of the amplifier's, whose input does not move.

Integrators.  An amplifier (a PMOS pair, an NMOS mirror, an NMOS second
stage) with a capacitor from its output to its input.  A follower goes
from its first hold to its second in one round of eight symbols and back
in the next, so what goes in is the difference one round and its opposite
the next; and between the two the capacitor is turned over, input end for
output end.  The differences then add up on it.  What does not change sign
from round to round does not: what the switches on the input leave there
each time they open (tenths of a femtocoulomb, which is millivolts of
difference on capacitors of this size, and what a switched-capacitor
integrator is ordinarily off by), what the amplifier's input is from its
reference, and what a hold is higher by while its switches are closed.

Holds again.  A hold is refreshed by a matcher's 20 fF once in eight
symbols or so, and anything that moves a few attocoulombs a round from one
hold to another is a part of a millivolt between them.  A follower's gate
carries charge with it from the hold it leaves to the one it goes to: a
part of what the switch that opens puts on it.  So the two lines that work
the switches are made alike, each rising only when the other has been low
for the same time, from gates of one kind with one load each (with one gap
shorter than the other the holds two followers go to together stood 5 mV
above those two leave together; with edges of two kinds, a millivolt), and
their edges are slowed, so that less of a switch's charge is on the gate's
side when it opens.  Every hold also has a second switch and a gate that
goes nowhere for each follower it serves, closed while the follower is on
its other hold: a hold is then on as many gates one half of the time as the
other, and does not stand higher while two followers are on it.

Output.  With the capacitor one way round the amplifier's output is the
reference and what has been added up; the other way round, the reference
less that.  A switch takes it in the rounds of the first kind to the gate
of a PMOS source follower, which holds it and drives the control; what
that follower is up from its gate, and what the switch leaves on the gate,
are inside the loop and are not added up.  It is taken after the turn has
died away and before the followers move: a switch that opens as the
capacitor is turned over, in every other round, leaves something that does
not cancel.  The integrators work near
ground, where NMOS switches work: the controls are half the supply, which
is where the follower puts them.

Sequence.  A ring of four flip-flops on the symbols' strobe (smp) counts
the eight symbols of a round; two more say which way round a round is.  It
steps when the strobe falls: a hold is on its matcher while the strobe is
high, and must not be shaken then.  The capacitors are turned over as a
round begins, the outputs taken in its third and fourth symbols, and the
followers moved at its middle.  The block has no such input: the link
check gives the receiver's strobe to the twin.  A counter of thirty-two
rounds holds the loops as they start while the holds fill: a hold comes a
quarter of the way to its matcher at each strobe, and four holds part
filled are tens of millivolts apart.

Start.  While init is high the holds are emptied; from then until the
counter is full the integrators' capacitors are short and the output
switches closed: the controls are each at its amplifier's reference and a
follower above, and each reference is sized so that this is where the
design's loop rests.

Size.  The input capacitors are sized by simulation, so that with the
holds a given amount apart the controls move, a symbol, as the block's do.

Parts that are not alike.  spread() runs the twin with every transistor,
capacitor and resistor given an error of its own, and a build does it for
DRAWS twins at each corner.  The errors are drawn here, each part's from
the seed and its own name (sg13g2.mos_errors(), rows.mim_spread(),
rows.rppd_spread(): the PDK's figures), and written into the netlist, so
that a seed is one twin on either simulator and redraw() gives the link the
twin a bench run had (`pgrin check --twin sync --drawn SEED`).  What the
followers, the amplifiers and the outputs are off by cancels as it does
when they are alike (microvolts of the block's error), and the capacitors'
and the resistors' errors leave a hundredth of a millivolt.  What is left
is the charge of the switches, which no two leave alike: most from the
least of them, which put a follower's gate on a hold and carry a little
from hold to hold each round, then the holds' own, then the four on an
integrator's capacitor.  In all some eight tenths of a millivolt rms on
each loop's error.

The twin is the netlist only: it has no layout yet.  Its supply and its
bias current are ideal sources inside it, as in the other twins, and its
resistors and capacitors are ideal elements.
"""

import json
import os
import re
import shutil
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .. import license_lines
from ..pdk import sg13g2
from ..spec import eng
from . import ngspice, rows, twin_paths
from .stdcell_sg13g2 import CORNERS

PROCESS = "sg13g2"
VA_FILE = "psp103_sg13g2.va"
PDK_LICENSE_FILE = "LICENSE.IHP-Open-PDK"
CARD_TAG = "sy_"              # before the names of this twin's model cards: other twins bring theirs

STATES = 8                    # symbols to one move of the integrators: the ring's states
HOLDS = ("1p", "1m", "0p", "0m")
# each loop's two input capacitors: (the follower's name, its first hold, its second): what is
# added to the integrator's output is the first less the second
PAIRS = {"p": (("pa", "0p", "1p"), ("pb", "0m", "1m")),      # falling edges' less rising ones': the timing
         "g": (("ga", "1m", "1p"), ("gb", "0m", "0p"))}      # the dither's lower half less its upper: the gain
PORT = {"p": "vph", "g": "vgn"}
C_HOLD = 60e-15               # F: a hold
C_INT = {"p": 150e-15, "g": 250e-15}          # F: each integrator's capacitor
C_IN = {"p": 250e-15, "g": 250e-15}           # F: an input capacitor before it is sized
C_MOST = 400e-15              # F: and the most it is made
C_COMP = 120e-15              # F and ohm: from an amplifier's first stage to its output
R_ZERO = 2.5e3
# F on each of the two lines that move the followers.  Not more: between one line's fall and
# the other's rise a follower's gate is on neither hold, and its output is 20 mV out until it is
# on one again; with 150 fF that was nanoseconds, and still there when the outputs were taken.
C_SLOW = 40e-15
C_OUT = 300e-15               # F on an output follower's gate: what its switch leaves there is a millivolt
C_REF = 1e-12                 # F on a reference
R_REF = 100e3                 # ohm from a reference to ground: the divider's lower resistor
RES_W = 0.5e-6                # m: how wide the resistors are taken to be drawn, of the PDK's polysilicon (for their errors)
V_REF = 0.2                   # V: a reference before it is sized
I_BIAS = 8e-6                 # A: the bias branch; every other current is so many of it
TAIL, SECOND = 2, 4           # an amplifier's pair and its second stage, in bias currents
DRIVE = 2                     # an input capacitor's follower
SWITCH = (0.3e-6, 0.13e-6, 1)                 # a hold's switch, a follower's, an output's
SWITCH_G = (0.15e-6, 0.13e-6, 1)              # from a hold to a follower's gate: the least there is
SWITCH_X = (0.5e-6, 0.13e-6, 1)               # the four on an integrator's capacitor
GATE_N, GATE_P = (0.5e-6, 0.13e-6, 1), (1e-6, 0.13e-6, 1)     # the logic's transistors
FOLLOW = (3e-6, 0.13e-6, 2)   # an input capacitor's follower: a small gate, which goes from hold to hold
OUT = (16e-6, 0.26e-6, 8)     # a control's follower
UNIT_P = (2e-6, 0.5e-6, 2)    # the PMOS that carries one bias current
UNIT_N = (4e-6, 0.5e-6, 4)    # and the NMOS
# An amplifier's input devices are wide for their current: the input has to be back where the
# amplifier holds it before the capacitor is turned over again, and with narrower ones (4 um) it
# was a millivolt out by then.
PAIR = (24e-6, 0.26e-6, 12)
# The amplifier's first stage is folded: the pair's currents go into NMOS sinks, and from those
# through NMOS that keep the sinks' drains still to a PMOS mirror.  A pair straight into a mirror
# was a gain of some hundreds with its second stage, and at every round, when the capacitor is
# turned over and the output goes from one side of the reference to the other, the input moved by
# that much less of it and took charge back: the integrators forgot a hundredth of what they held
# a round, and at the slow corner the timing's hardly moved at all.
CASCODE = (4e-6, 0.26e-6, 4)
MIRROR = (4e-6, 1e-6, 4)      # the PMOS mirror
BIAS_C = (1e-6, 1e-6, 1)      # the NMOS whose gate the cascodes' gates are on
STAGE = (16e-6, 0.5e-6, 16)   # the second stage's NMOS
CLOCK = 4                     # the clock's two inverters are so many of the logic's
# The loops are let go when a counter of so many stages, on the ring's rounds, is full: 256
# symbols.  After 128 the holds were still some millivolts from one another, and the controls
# went 30 mV in their first rounds.
WAIT = 6
CTL_R = 20.0                  # ohm: what drives a strobe, as the link's harness does
TICK = 220e-12                # s: the shortest tick the twin is made for (a state is a symbol long)
V_MATCH = 0.15                # V: about where a matcher's output is when it is taken, in the bench
EVENTS = ((0, "1p"), (2, "0p"), (5, "1m"), (7, "0m"))         # the bench's edges, in a round of ten symbols
ROUND = 10
SYMBOLS = 520                 # of a run of the bench: the loops are let go after 264, and the last third is read


def _mul(dev, k):
    return (dev[0] * k, dev[1], dev[2] * k)


class _Circuit:
    """Transistors and passives gathered as they are named."""

    def __init__(self):
        self.mos = []         # (name, "p" or "n", drain, gate, source, bulk, width, length, fingers)
        self.other = []       # SPICE lines of resistors, capacitors and sources

    def n(self, name, d, g, s, dev, b="vss"):
        self.mos.append((name, "n", d, g, s, b) + tuple(dev))

    def p(self, name, d, g, s, dev, b="vdd"):
        self.mos.append((name, "p", d, g, s, b) + tuple(dev))

    def inv(self, name, a, y, k=1):
        self.p(name + "p", y, a, "vdd", _mul(GATE_P, k))
        self.n(name + "n", y, a, "vss", _mul(GATE_N, k))

    def nand(self, name, a, b, y):
        self.p(name + "pa", y, a, "vdd", GATE_P)
        self.p(name + "pb", y, b, "vdd", GATE_P)
        self.n(name + "na", y, a, name + "_x", GATE_N)
        self.n(name + "nb", name + "_x", b, "vss", GATE_N)

    def nor(self, name, a, b, y):
        self.p(name + "pa", name + "_x", a, "vdd", GATE_P)
        self.p(name + "pb", y, b, name + "_x", GATE_P)
        self.n(name + "na", y, a, "vss", GATE_N)
        self.n(name + "nb", y, b, "vss", GATE_N)

    def gate(self, name, a, b, on, off):
        """A pass gate from a to b, open while `on` is high (`off` its inverse)."""
        self.n(name + "n", a, on, b, GATE_N)
        self.p(name + "p", a, off, b, GATE_P)

    def flop(self, name, d, q, c="c", cb="cb"):
        """A flip-flop that takes d on the rising edge of its clock (c, its
        inverse cb) and is 0 while rst is high (rstb its inverse)."""
        n1, n2, n3 = name + "_1", name + "_2", name + "_3"
        self.gate(name + "t1", d, n1, cb, c)
        self.nand(name + "m", n1, "rstb", n2)
        self.inv(name + "f", n2, name + "_f")
        self.gate(name + "t2", name + "_f", n1, c, cb)
        self.gate(name + "t3", n2, n3, c, cb)
        self.nor(name + "s", n3, "rst", q)
        self.inv(name + "g", q, name + "_g")
        self.gate(name + "t4", name + "_g", n3, cb, c)


def circuit(size):
    """The twin's parts: a _Circuit.  size: dict(c_p, c_g: farads of each
    input capacitor of the timing integrator and of the gain's, v_p, v_g:
    volts of each amplifier's reference)."""
    c = _Circuit()
    vdd = sg13g2.VDD
    # bias: one current into an NMOS, and from that a PMOS line (pb) all the sources are copies of
    c.other.append("ib vdd nb dc %.6g" % I_BIAS)
    c.n("bn", "nb", "nb", "vss", UNIT_N)
    c.n("bm", "pb", "nb", "vss", UNIT_N)
    c.p("bp", "pb", "pb", "vdd", UNIT_P)
    c.p("bq", "nc", "pb", "vdd", UNIT_P)
    c.n("bc", "nc", "nc", "vss", BIAS_C)
    # each amplifier's reference, a divider off the supply
    for loop in "pg":
        c.other += ["rrt%s vdd vx%s %.6g" % (loop, loop, R_REF * (vdd / size["v_" + loop] - 1.0)),
                    "rrb%s vx%s 0 %.6g" % (loop, loop, R_REF), "crf%s vx%s 0 %.6g" % (loop, loop, C_REF)]
    # the logic: the clock and the start, a ring of four flip-flops, the phases
    # (the clock goes to every flip-flop of the ring and to the two pass gates of each: with
    # inverters of the least size it did not get half way up in the strobe's time at the slow corner)
    # The ring steps on the strobe's falling edge.  A hold is on its matcher for most of the time
    # the strobe is high, and whatever the ring sets off then (a capacitor turned over, a follower
    # moved) reaches the hold through its follower's gate while it is being taken: a hold kept a
    # part of that, more at one corner than another and the more the further a control had gone.
    c.inv("kc", "smp", "c", CLOCK)
    c.inv("kd", "c", "cb", CLOCK)
    c.inv("kr", "init", "rstb")
    c.inv("ks", "rstb", "rst")
    c.inv("jd", "qd", "qdb")
    for name, d in (("a", "qdb"), ("b", "qa"), ("c", "qb"), ("d", "qc")):
        c.flop("f" + name, d, "q" + name)
    # a counter of the ring's rounds, which stops when its last stage is high: until then (wait)
    # the holds fill and the integrators are kept as they are at the start
    c.nor("wk", "qdb", "go", "w0")
    c.inv("wl", "w0", "w0b")
    ck, ckb = "w0", "w0b"
    for k in range(1, WAIT + 1):
        q = "go" if k == WAIT else "w%d" % k
        c.inv("wi%d" % k, q, q + "b")
        c.flop("fw%d" % k, q + "b", q, ck, ckb)
        ck, ckb = q + "b", q
    # which way round this round is: k turns over as each round begins and t half a round later.
    # (Not sooner: turning a capacitor over shakes the integrator's input, the input capacitors
    # pass that to the followers and their gates to the holds, and a follower that leaves its
    # hold while that has not died away takes some of it along.  A state after the turn, the
    # integrators gained two to six parts in a hundred a round of what they held.)
    c.inv("ka", "k", "kb")
    c.flop("fk", "kb", "k", "qdb", "qd")
    c.flop("ft", "k", "t", "qd", "qdb")
    # the integrators' capacitors one way round (fa) or the other (fb), never both but in the wait
    prev = "k"
    for j in range(2):
        c.inv("kd%d" % j, prev, "k%d" % j)
        prev = "k%d" % j
    c.nor("xa", "k", "k1", "fa_x")
    c.nand("xb", "fa_x", "fa_x", "fa_y")            # (an inverter of the NAND's own shape)
    c.nand("xc", "fa_y", "go", "fa")
    c.nand("xd", "k", "k1", "fb_x")
    c.nand("xe", "fb_x", "go", "fb")
    # the followers on their first holds (mf) or their second (ms).  Each line rises only when
    # the other has been low for two gates' time, so that the gap is the same both ways: a
    # follower's gate carries to the hold it goes to a part of what the switch it leaves puts
    # on it, and with one gap shorter than the other it carried more one way (the holds that
    # two followers go to together stood 5 mV from those they leave together; and both from an
    # inverter's edge, or the two switches open at different speeds and a millivolt of it is left)
    # (tt and tb each from an inverter that drives one gate and is driven by one that drives two)
    c.inv("ta", "t", "tb0")
    c.inv("tc", "tb0", "tt0")
    c.inv("te", "tb0", "tt")
    c.inv("tf", "tt0", "tb")
    c.inv("tg", "tt0", "tz")
    # The lines' edges are slow (a capacitor on each).  While a switch still conducts, what its
    # falling gate puts on its two sides divides as their capacitances, and nearly all of it stays
    # on the hold; opened at once, half goes to the follower's gate and is carried off to the
    # other hold.  The gate that lets the other line rise looks for this one well below where a
    # switch conducts (a wide NMOS, a narrow PMOS).
    for sig, out, other in (("tt", "mf", "ms"), ("tb", "ms", "mf")):
        c.p(out + "d0p", out + "_0", other, "vdd", SWITCH)
        c.n(out + "d0n", out + "_0", other, "vss", _mul(GATE_N, 4))
        c.inv(out + "d1", out + "_0", out + "_1")
        c.nor(out + "a", sig, out + "_1", out)
        c.other.append("c%s %s 0 %.6g" % (out, out, C_SLOW))
    # the outputs taken in the third and fourth states of the rounds in which the capacitors are
    # the second way round (and all through the wait): after the turn has died away and before the
    # followers move.  Taken later they caught the followers' move; taken last, the switch opened
    # as the capacitor was turned over, in every other round, and that does not cancel.
    c.inv("oh", "qb", "qbb")
    c.nor("ob", "qbb", "qd", "sh_x")
    c.nand("oc", "sh_x", "k", "sh_y")
    c.nand("od", "sh_y", "go", "sh")
    # the holds: a switch from a matcher's output on its strobe, and one to ground at the start
    for h in HOLDS:
        c.n("sh" + h, "m" + h[0], "s" + h, "h" + h, SWITCH)
        c.n("si" + h, "h" + h, "rst", "vss", SWITCH)
        c.other.append("ch%s h%s 0 %.6g" % (h, h, C_HOLD))
    for loop in "pg":
        x, o, u, w = "x" + loop, "o" + loop, "u" + loop, "w" + loop
        # the input capacitors, each behind its follower
        for name, first, second in PAIRS[loop]:
            c.n("m1" + name, "h" + first, "mf", "g" + name, SWITCH_G)
            c.n("m2" + name, "h" + second, "ms", "g" + name, SWITCH_G)
            # and each hold on a gate that goes nowhere while its follower is on the other: a hold
            # is then on as many gates one half of the time as the other (two of the four are the
            # first hold of two followers, or the second of two, and stood 3 mV higher while both
            # were on them than while neither was)
            for k, hold, line in (("1", first, "ms"), ("2", second, "mf")):
                c.n("n%s%s" % (k, name), "h" + hold, line, "j%s%s" % (k, name), SWITCH_G)
                c.p("j%s%s" % (k, name), "vdd", "j%s%s" % (k, name), "vdd", FOLLOW)
            c.p("fs" + name, "a" + name, "pb", "vdd", _mul(UNIT_P, DRIVE))
            c.p("ff" + name, "vss", "g" + name, "a" + name, FOLLOW, b="a" + name)
            c.other.append("ci%s a%s %s %.6g" % (name, name, x, size["c_" + loop]))
        # the amplifier: the pair's two currents into sinks, and on through the cascodes to the
        # mirror, the input's on the mirror's own side; then the second stage
        c.p("at" + loop, "t" + loop, "pb", "vdd", _mul(UNIT_P, TAIL))
        c.p("a1" + loop, "n" + loop, x, "t" + loop, PAIR)
        c.p("a2" + loop, "r" + loop, "vx" + loop, "t" + loop, PAIR)
        c.n("a3" + loop, "n" + loop, "nb", "vss", _mul(UNIT_N, TAIL))
        c.n("a4" + loop, "r" + loop, "nb", "vss", _mul(UNIT_N, TAIL))
        c.n("a7" + loop, "d" + loop, "nc", "n" + loop, CASCODE)
        c.n("a8" + loop, "e" + loop, "nc", "r" + loop, CASCODE)
        c.p("a9" + loop, "d" + loop, "d" + loop, "vdd", MIRROR)
        c.p("a0" + loop, "e" + loop, "d" + loop, "vdd", MIRROR)
        c.n("a5" + loop, o, "e" + loop, "vss", STAGE)
        c.p("a6" + loop, o, "pb", "vdd", _mul(UNIT_P, SECOND))
        c.other += ["cc%s e%s z%s %.6g" % (loop, loop, loop, C_COMP), "rz%s z%s %s %.6g" % (loop, loop, o, R_ZERO)]
        # its capacitor, and the four switches that put it between input and output either way round
        c.other.append("cf%s %s %s %.6g" % (loop, u, w, C_INT[loop]))
        c.n("ia" + loop, x, "fa", u, SWITCH_X)
        c.n("ib" + loop, x, "fb", w, SWITCH_X)
        c.n("ic" + loop, w, "fa", o, SWITCH_X)
        c.n("id" + loop, u, "fb", o, SWITCH_X)
        # the output: a switch to a follower's gate, and the follower on the control
        c.n("xo" + loop, o, "sh", "k" + loop, SWITCH)
        c.other.append("co%s k%s 0 %.6g" % (loop, loop, C_OUT))
        c.p("os" + loop, PORT[loop], "pb", "vdd", UNIT_P)
        c.p("of" + loop, "vss", "k" + loop, PORT[loop], OUT, b=PORT[loop])
    return c


PORTS = ("m1", "m0", "s1p", "s1m", "s0p", "s0m", "init", "smp", "vph", "vgn")
PARTS = ("holds", "gates", "followers", "amplifiers", "turn", "outputs", "logic")     # of the transistors
PASSIVE = ("capacitors", "resistors")
OWN = "sync."                 # before a part's name where its errors are drawn: another twin's parts have others


def parts():
    """The transistors by what they are for: {name: one of PARTS}.  holds:
    a hold's switches; gates: the switches that put a follower's gate, or
    one that goes nowhere, on a hold; followers: of the input capacitors,
    with their sources; amplifiers: and the bias; turn: the four switches
    on each integrator's capacitor; outputs: the switch, the follower and
    its source on each control; logic: the rest."""
    pair = [name for loop in "pg" for name, _, _ in PAIRS[loop]]
    named = {"holds": [k + h for h in HOLDS for k in ("sh", "si")],
             "gates": [k + n for n in pair for k in ("m1", "m2", "n1", "n2", "j1", "j2")],
             "followers": [k + n for n in pair for k in ("fs", "ff")],
             "amplifiers": [k + loop for loop in "pg" for k in ("at", "a1", "a2", "a3", "a4", "a5", "a6", "a7", "a8",
                                                                "a9", "a0")] + ["bn", "bm", "bp", "bq", "bc"],
             "turn": [k + loop for loop in "pg" for k in ("ia", "ib", "ic", "id")],
             "outputs": [k + loop for loop in "pg" for k in ("xo", "os", "of")]}
    of = {name: part for part, names in named.items() for name in names}
    return {t[0]: of.get(t[0], "logic") for t in circuit(dict(c_p=C_IN["p"], c_g=C_IN["g"], v_p=V_REF, v_g=V_REF)).mos}


def _not_alike(lines, seed, kinds):
    """The circuit's lines with each capacitor ("capacitors" in kinds) and
    each resistor ("resistors") off by an error of its own, drawn with
    `seed` by the PDK's figures: a capacitor's for one of its value
    (rows.mim_spread()), a resistor's for a piece of polysilicon RES_W wide
    of its value (rows.rppd_spread()).  A part's error is its own for the
    seed, whatever else is drawn."""
    out = []
    for line in lines:
        f = line.split()
        if line[0] in "cr" and len(f) == 4 and {"c": "capacitors", "r": "resistors"}[line[0]] in kinds:
            v = float(f[3])
            sigma = rows.mim_spread(v) if line[0] == "c" else rows.rppd_spread(RES_W, rows.rppd_length(v, RES_W))
            line = "%s %s %s %.6g" % (f[0], f[1], f[2], v * (1.0 + sigma * float(sg13g2.own(seed, OWN + f[0], 1)[0])))
        out.append(line)
    return out


def netlist(sub, size, note="", dialect="vamos", cards=None, vdd=None, drawn=None, seed=None):
    """The twin as a SPICE file.  size: see circuit().  dialect "vamos" has
    a model card for each geometry, worked out from the PDK's files
    (`cards`, an sg13g2.Cards, which the file then carries); "ngspice" the
    PDK's own device wrappers.  vdd: the supply inside it, if not the
    process's.  Its ports are the block's and the symbols' strobe (smp).
    seed: every transistor, capacitor and resistor is off by an error of
    its own, drawn with it: a transistor's as the PDK's models of two that
    are not alike have them (sg13g2.mos_errors()), a capacitor's and a
    resistor's by the PDK's figures (_not_alike()).  The same seed is the
    same twin in either dialect.  drawn: only the transistors of those of
    PARTS, and those of PASSIVE."""
    if dialect == "vamos" and cards is None:
        cards = sg13g2.Cards(tag=CARD_TAG)
    c = circuit(size)
    if drawn is not None and any(x not in PARTS + PASSIVE for x in drawn):
        raise ValueError("drawn: some of %s" % ", ".join(PARTS + PASSIVE))
    part = parts() if seed is not None and drawn is not None else None
    other = c.other if seed is None else _not_alike(c.other, seed, PASSIVE if drawn is None else drawn)

    def node(x):
        return "0" if x == "vss" else x

    def dev(t):
        name, kind, d, g, s_, b, w, l, ng = t
        nodes = [node(x) for x in (d, g, s_, b)]
        card = "sg13_lv_%smos" % kind
        own = (sg13g2.mos_errors(kind, w, l, seed, OWN + name)
               if seed is not None and (part is None or part[name] in drawn) else None)
        if dialect == "ngspice":
            return sg13g2.mos_line(name, nodes[0], nodes[1], nodes[2], nodes[3], card, w, l, ng, 1, own)
        return cards.mos(name, nodes[0], nodes[1], nodes[2], nodes[3], card, w, l, ng, 1, own=own)

    head = [
        "* %s -- transistor twin of the alignment loops, IHP SG13G2" % sub,
        "* Generated by pgrin.  Do not edit by hand.",
    ] + license_lines("*", "Apache-2.0" if dialect == "vamos" else None) + [
        note.rstrip("\n") if note else "*",
        "*",
        "* Not yet circuits: the supply and the bias current are ideal sources inside",
        "* the twin, and the resistors and capacitors are ideal elements.",
    ]
    lines = [".subckt %s %s" % (sub, " ".join(PORTS)), "vdd vdd 0 %.4g" % (sg13g2.VDD if vdd is None else vdd)]
    lines += other + [dev(t) for t in c.mos] + [".ends", ""]
    if dialect == "vamos":
        head += ["*", "* IHP SG13G2 low-voltage MOS models, typical corner, from the PDK's files.",
                 "* The parameter values are the IHP Open PDK's: Copyright 2023 IHP PDK Authors,",
                 "* licensed under the Apache License, Version 2.0",
                 "* (https://www.apache.org/licenses/LICENSE-2.0; %s beside this file)." % PDK_LICENSE_FILE,
                 "* The model source %s is the PDK's PSP 103 and keeps its own notice." % VA_FILE,
                 cards.text(VA_FILE).rstrip("\n")]
    return "\n".join(head + lines)


def simulate(design, twins_dir, sub, size, corner="typical", dp=0.0, dg=0.0, symbols=SYMBOLS, pdk_root=None,
             keep=None, seed=None, drawn=None):
    """A run of the twin on ngspice at a corner of the PDK.  Each matcher's
    output is a capacitor as the integrator's block has it, charged anew
    every symbol; in a round of ten symbols there is one edge of each kind
    (rising and falling, in each half of the dither), each with its strobe
    as the receiver's logic gives it.  The matcher of a falling edge is dp
    volts above that of a rising one, and both are dg volts higher in the
    dither's upper half than in its lower.  init is high for the first
    eight symbols.

    Returns dict(corner, start: the two controls while init is high (V),
    slope: volts a symbol each control moves over the run's last third,
    model: what the block's would for those dp and dg, ripple: what each is
    from its own line there at the most (V), supply (A), power (W)).
    keep: a dict that is given the waveforms (t, vph, vgn).  seed: every
    transistor, capacitor and resistor has an error of its own, drawn with
    it (netlist()); drawn: or only those of some of PARTS and PASSIVE."""
    s = design.spec
    lib, v_rel, temp = CORNERS[corner]
    vdd = sg13g2.VDD * v_rel
    tick = design.tick
    ui = tick * s.ticks
    ramp = design.t_ctl
    c_src = design.blocks["dint"]["c"]
    sync = design.blocks["sync"]
    t_end = (symbols + 1) * ui
    start = 8

    def pulses(times, width, v0=0.0, v1=None):
        v1 = vdd if v1 is None else v1
        pts = ["0 %g" % v0]
        for t in times:
            pts += ["%.9g %g %.9g %g" % (t, v0, t + ramp, v1), "%.9g %g %.9g %g" % (t + width, v1, t + width + ramp, v0)]
        return "pwl(" + " ".join(pts) + ")"

    smp = [k * ui + (s.ticks - 1) * tick for k in range(symbols + 1)]
    deck = [netlist(sub, size, dialect="ngspice", vdd=vdd, drawn=drawn, seed=seed),
            ".model pgsw sw vt=%g vh=0.05 ron=2e3 roff=1e13" % (vdd / 2),
            "vsmp smp0 0 " + pulses(smp, tick), "rsmp smp0 smp %g" % CTL_R,
            "vinit init0 0 pwl(0 %g %.9g %g %.9g 0)" % (vdd, start * ui, vdd, start * ui + ramp), "rinit init0 init %g" % CTL_R,
            # a matcher's output is charged while its integrator would be at work, and left alone when it is taken
            "vchg chg 0 " + pulses([k * ui + s.reset_ticks * tick for k in range(symbols + 1)],
                                   (s.ticks - s.hold_ticks - s.reset_ticks) * tick)]
    # the strobes: one edge of each kind in a round, from the first round after the start
    for h in HOLDS:
        at = [k * ui + (s.ticks - 1) * tick + 50e-12 for k in range(start + 2, symbols)
              if (k % ROUND, h) in EVENTS]
        deck += ["vs%s s%s0 0 %s" % (h, h, pulses(at, 0.75 * tick)), "rs%s s%s0 s%s %g" % (h, h, h, CTL_R)]
    # the matchers: the dither is in its upper half in even symbols
    for m, more in (("m1", 0.0), ("m0", dp)):
        pts = ["0 %g" % V_MATCH]
        for k in range(symbols + 1):
            v = V_MATCH + more + (dg if k % 2 == 0 else 0.0)
            pts.append("%.9g %g" % (k * ui + 0.5 * tick, v))
            pts.append("%.9g %g" % ((k + 1) * ui, v))
        deck += ["v%ss %ss 0 pwl(%s)" % (m, m, " ".join(pts)), "s%s %ss %s chg 0 pgsw" % (m, m, m),
                 "c%s %s 0 %.6g" % (m, m, c_src)]
    deck.append("xq %s %s" % (" ".join(PORTS), sub))
    t, (vph, vgn, i_vdd) = ngspice.waves("\n".join(deck), ["v(vph)", "v(vgn)", "i(v.xq.vdd)"], ui / 100.0, t_end,
                                         os.path.join(twins_dir, "ngspice-osdi"), pdk_root,
                                         corner=lib, temp=temp, threads=1)
    if keep is not None:
        keep.update(t=t, vph=vph, vgn=vgn)
    first = (t > 2 * ui) & (t < (start - 1) * ui)
    res = dict(corner=corner, dp=dp, dg=dg, start=(float(np.mean(vph[first])), float(np.mean(vgn[first]))))
    # once a symbol, in the middle of it, over the last third of the run
    ks = np.arange(symbols - symbols // 3, symbols)
    at = ks * ui + 0.5 * ui
    lines = []
    for v in (vph, vgn):
        y = np.interp(at, t, v)
        a, b = np.polyfit(ks, y, 1)
        lines.append((float(a), float(np.abs(y - (a * ks + b)).max())))
    step = ui / sync["c_loop"]
    res.update(slope=(lines[0][0], lines[1][0]), ripple=(lines[0][1], lines[1][1]),
               model=(sync["gp"] * step * 2.0 * dp, -sync["gg"] * step * 2.0 * dg))
    span = t > start * ui
    res["supply"] = float(-np.trapezoid(i_vdd[span], t[span]) / (t[span][-1] - t[span][0]))
    res["power"] = vdd * res["supply"]
    return res


# V: the difference the bench's matchers are given to find a loop's rate.  Small: nothing closes
# the loops in the bench, and with a larger one a control is at the end of its range before the
# run is over.
D_TRY = 0.5e-3
D_FAR = 6e-3                  # V: and the one that takes the controls to the ends of their ranges
# A loop's rate over the block's: it has to move, the right way, and not much faster than the
# block's.  A slower loop is a loop that comes in later, and is said, not failed: a link whose
# block is quick asks for more than the input capacitors are let be.
RATE = (0.05, 1.5)
OFFSET = 0.5e-3               # V on the block's error: the most the twin may be off by with nothing to find
RIPPLE = 3e-3                 # V: the most a control may move about its line
START = 40                    # symbols of the short run that reads the controls at the start
DRAWS = 32                    # twins drawn, at each corner, for what parts that are not alike do
DRAWN = 1.5e-3                # V on the block's error: the most the sigma of a loop's offset over them may be


def _jobs(n):
    try:
        most = int(os.environ.get("PGRIN_JOBS", "") or (os.cpu_count() or 2))
    except ValueError:
        most = 2
    return max(1, min(n, most))


def _three(design, twins_dir, sub, size, corner, pdk_root):
    """The bench with nothing to find, with the falling edges' matcher
    D_TRY above the rising ones', and with the dither's upper half D_TRY
    above its lower: what the three runs say of the two loops at a corner.

    dict(corner, start, rate: (timing, gain) each loop's volts a symbol for
    a volt of its error, over the block's; offset: (timing, gain) the
    block's error (the sum of the four holds with their signs, V) at which
    each loop stands still: with nothing to find a loop moves as for as
    much the other way, and a link's loop comes to rest with its error
    there; cross: what the other loop's
    difference moves each by, as a part of what its own does; ripple,
    supply, power)."""
    with ThreadPoolExecutor(_jobs(3)) as pool:
        zero, p, g = pool.map(lambda x: simulate(design, twins_dir, sub, size, corner, dp=x[0], dg=x[1], pdk_root=pdk_root),
                              ((0.0, 0.0), (D_TRY, 0.0), (0.0, D_TRY)))
    own = (p["slope"][0] - zero["slope"][0], g["slope"][1] - zero["slope"][1])      # V a symbol for D_TRY
    model = (p["model"][0], g["model"][1])
    rate = tuple(own[k] / model[k] for k in (0, 1))
    # the block's error is twice the bench's difference: two holds on each side
    offset = tuple(-zero["slope"][k] / (own[k] / (2.0 * D_TRY)) if own[k] else float("inf") for k in (0, 1))
    cross = ((g["slope"][0] - zero["slope"][0]) / own[0] if own[0] else float("inf"),
             (p["slope"][1] - zero["slope"][1]) / own[1] if own[1] else float("inf"))
    return dict(corner=corner, start=zero["start"], rate=rate, offset=offset, cross=cross, ripple=zero["ripple"],
                supply=zero["supply"], power=zero["power"])


def size_twin(design, twins_dir, sub, log=print, pdk_root=None):
    """The references at which the controls start where the design's loops
    rest, and the input capacitors with which each loop moves its control,
    for a given error, as fast as the block's: (size, the typical corner's
    three runs at that size)."""
    sync = design.blocks["sync"]
    want = (sync["vph0"], sync["vgn0"])
    size = dict(c_p=C_IN["p"], c_g=C_IN["g"], v_p=V_REF, v_g=V_REF)
    for _ in range(2):
        got = simulate(design, twins_dir, sub, size, symbols=START, pdk_root=pdk_root)["start"]
        for key, have, wanted in (("v_p", got[0], want[0]), ("v_g", got[1], want[1])):
            size[key] = float(size[key] + wanted - have)
    log("  references %s and %s: the controls start at %s and %s (the design's rest at %s and %s)" % (
        eng(size["v_p"], "V"), eng(size["v_g"], "V"), eng(got[0], "V"), eng(got[1], "V"), eng(want[0], "V"),
        eng(want[1], "V")))
    for left in (3, 2, 1, 0):
        m = _three(design, twins_dir, sub, size, "typical", pdk_root)
        log("  input capacitors %s and %s: the loops move at %.2f and %.2f of the block's rates" % (
            eng(size["c_p"], "F"), eng(size["c_g"], "F"), m["rate"][0], m["rate"][1]))
        if any(r <= 0.0 for r in m["rate"]):
            raise ValueError("the alignment loops' twin moves a control the wrong way, or not at all")
        # a loop whose capacitors are at their most is left at the rate that gives
        want_c = {key: min(C_MOST, size[key] / r) for key, r in zip(("c_p", "c_g"), m["rate"])}
        if not left or all(abs(want_c[key] / size[key] - 1.0) <= 0.05 for key in want_c):
            break
        size = dict(size, **{key: float(v) for key, v in want_c.items()})
    return size, m


def reach(design, twins_dir, sub, size, corner="typical", pdk_root=None):
    """((the lowest, the highest) the timing control gets to, the same of
    the gain control): two runs with the matchers D_FAR apart, one way and
    the other, in which nothing stops the integrators but their own ends."""
    with ThreadPoolExecutor(_jobs(2)) as pool:
        up, down = pool.map(lambda sign: _far(design, twins_dir, sub, size, corner, sign, pdk_root), (1.0, -1.0))
    return ((min(up[0][0], down[0][0]), max(up[0][1], down[0][1])), (min(up[1][0], down[1][0]), max(up[1][1], down[1][1])))


def _far(design, twins_dir, sub, size, corner, sign, pdk_root):
    keep = {}
    simulate(design, twins_dir, sub, size, corner, dp=sign * D_FAR, dg=-sign * D_FAR, pdk_root=pdk_root, keep=keep)
    ui = 1.0 / design.spec.rate
    late = keep["t"] > 20 * ui
    return [(float(v[late].min()), float(v[late].max())) for v in (keep["vph"], keep["vgn"])]


def spread(design, twins_dir, sub, size, at, draws=None, pdk_root=None, only=None):
    """The loops with nothing to find, over `draws` twins (DRAWS if not
    given) each of whose transistors, capacitors and resistors has an error
    of its own by the PDK's models of parts that are not alike.  at:
    _three() of the twin with its parts alike, at the corner the draws are
    made at.

    dict(corner, draws: those that ran, lost: those that did not, mean,
    sigma, worst: (timing, gain) of the block's error at which a loop
    stands still (_three()'s offset), by the rate of the twin with its
    parts alike, start:
    (timing, gain) the sigma of where the controls start (V), each:
    [(timing, gain) or None]).  only: the errors in those of PARTS and
    PASSIVE alone."""
    draws = DRAWS if draws is None else draws
    sync = design.blocks["sync"]
    step = design.tick * design.spec.ticks / sync["c_loop"]
    per_volt = (at["rate"][0] * sync["gp"] * step, -at["rate"][1] * sync["gg"] * step)

    def one(seed):
        try:
            r = simulate(design, twins_dir, sub, size, at["corner"], pdk_root=pdk_root, seed=seed, drawn=only)
        except ValueError:
            return None
        return tuple(-r["slope"][k] / per_volt[k] for k in (0, 1)), r["start"]

    with ThreadPoolExecutor(_jobs(draws)) as pool:
        got = list(pool.map(one, range(1001, 1001 + draws)))
    have = [x for x in got if x is not None]
    if len(have) < max(2, draws // 2):
        raise ValueError("the alignment loops' twin did not run with its parts' errors drawn (%d of %d draws did)"
                         % (len(have), draws))
    v, v0 = np.array([x[0] for x in have]), np.array([x[1] for x in have])
    return dict(corner=at["corner"], draws=len(have), lost=draws - len(have),
                mean=tuple(float(x) for x in v.mean(axis=0)), sigma=tuple(float(x) for x in v.std(axis=0, ddof=1)),
                worst=tuple(float(x) for x in np.abs(v).max(axis=0)),
                start=tuple(float(x) for x in v0.std(axis=0, ddof=1)),
                each=[None if x is None else [float(y) for y in x[0]] for x in got])


def measure(design, twins_dir, sub, size, typical=None, pdk_root=None, log=print):
    """The twin's runs: dict(at_rate: _three() at the typical corner,
    corners: {slow, fast}, reach: reach() at the typical corner, drawn:
    {corner: spread() there}, ok)."""
    out = dict(rate=design.spec.rate, at_rate=typical or _three(design, twins_dir, sub, size, "typical", pdk_root),
               corners={})
    with ThreadPoolExecutor(_jobs(3)) as pool:
        far = pool.submit(reach, design, twins_dir, sub, size, "typical", pdk_root)
        for r in pool.map(lambda c: _three(design, twins_dir, sub, size, c, pdk_root), ("slow", "fast")):
            out["corners"][r["corner"]] = r
        out["reach"] = far.result()
    log("  the controls reach from %s to %s (timing) and from %s to %s (gain)" % (
        eng(out["reach"][0][0], "V"), eng(out["reach"][0][1], "V"), eng(out["reach"][1][0], "V"), eng(out["reach"][1][1], "V")))
    for r in [out["at_rate"]] + [out["corners"][c] for c in ("slow", "fast")]:
        log("  %s corner: %s" % (r["corner"], _brief(r)))
    out["drawn"] = {}
    if DRAWS:
        log("  %d twins at each corner, every transistor, capacitor and resistor with an error of its own from the "
            "PDK's models" % DRAWS)
        for r in [out["at_rate"]] + [out["corners"][c] for c in ("slow", "fast")]:
            out["drawn"][r["corner"]] = d = spread(design, twins_dir, sub, size, r, pdk_root=pdk_root)
            log("  %s corner: %s" % (r["corner"], _drawn(d)))
    out["ok"] = bool(_good(out["at_rate"]) and all(_good(r) for r in out["corners"].values())
                     and all(max(d["sigma"]) <= DRAWN for d in out["drawn"].values()))
    return out


def _good(r):
    return (all(RATE[0] <= x <= RATE[1] for x in r["rate"]) and all(abs(x) <= OFFSET for x in r["offset"])
            and all(x <= RIPPLE for x in r["ripple"]))


def _brief(r):
    return ("the loops move at %.2f and %.2f of the block's rates; they stand still at %s and %s "
            "of the block's error; the controls within %s and %s of their lines; %s" % (
                r["rate"][0], r["rate"][1], eng(r["offset"][0], "V"), eng(r["offset"][1], "V"),
                eng(r["ripple"][0], "V"), eng(r["ripple"][1], "V"), eng(r["power"], "W")))


def _drawn(d):
    return ("the loops stand still at %s rms (timing) and %s rms (gain) of the block's error, at the "
            "most %s and %s, over %d twins%s" % (
                eng(d["sigma"][0], "V"), eng(d["sigma"][1], "V"), eng(d["worst"][0], "V"), eng(d["worst"][1], "V"),
                d["draws"], "; %d more did not run" % d["lost"] if d["lost"] else ""))


def wants_strobe(path, sub):
    """Whether the subckt `sub` of a SPICE file has the symbols' strobe among
    its ports, as this twin does and the block does not."""
    with open(path) as f:
        m = re.search(r"^\.subckt\s+%s\s+([^\n]*)$" % re.escape(sub), f.read(), re.M | re.I)
    return bool(m) and "smp" in m.group(1).split()


def in_the_link(rx, shells, name):
    """The receiver and the simulator's shell modules for the twin: (the
    receiver's module with the symbols' strobe given to the alignment
    block, the shells with that block's having the strobe as an input,
    where the twin's subckt has it)."""
    text, n = re.subn(r"^(  %s_sync u_sync \(.*?\.init\(init\),)" % re.escape(name), r"\1 .smp(smp),", rx,
                      flags=re.M | re.S)
    if n != 1:
        raise ValueError("the receiver has no alignment block as pgrin writes it")
    ins = [p for p in PORTS if p not in ("vph", "vgn")]
    shell = "module %s_sync (%s);\n%s%sendmodule\n" % (
        name, ", ".join(PORTS), "".join("  input %s;\n" % p for p in ins), "  output vph;\n  output vgn;\n")
    shells, n = re.subn(r"^module %s_sync \(.*?^endmodule\n" % re.escape(name), lambda m: shell, shells, flags=re.M | re.S)
    if n != 1:
        raise ValueError("the simulator's shells have no alignment block as pgrin writes it")
    return text, shells


def build(ip_dir, name, design, pdk_root=None, log=print):
    """Size, write and characterize the twin for one IP: its record."""
    if not ngspice.available():
        raise ValueError("the alignment loops' twin is sized by running it on ngspice, which was not found")
    if design.tick < TICK:
        raise ValueError("the alignment loops' twin is made for a tick of %s or more: this link's is %s" % (
            eng(TICK, "s"), eng(design.tick, "s")))
    twins_dir = os.path.join(ip_dir, "twins")
    os.makedirs(twins_dir, exist_ok=True)
    with open(os.path.join(twins_dir, VA_FILE), "w") as f:
        f.write(sg13g2.psp_single_file(pdk_root))
    # the twin holds parameter values of the PDK: its license goes with it
    pdk_license = os.path.join(sg13g2.pdk_root(pdk_root), "LICENSE")
    if os.path.isfile(pdk_license):
        shutil.copyfile(pdk_license, os.path.join(twins_dir, PDK_LICENSE_FILE))
    path, sub = twin_paths(ip_dir, name, "sync", PROCESS)
    log("%s: sizing its references and its input capacitors" % sub)
    size, typical = size_twin(design, twins_dir, sub, log, pdk_root)
    count = len(circuit(size).mos)
    note = ("* Sized for '%s': input capacitors %s (timing) and %s (gain) on integrators of %s and %s; the "
            "references %s and %s." % (name, eng(size["c_p"], "F"), eng(size["c_g"], "F"), eng(C_INT["p"], "F"),
                                        eng(C_INT["g"], "F"), eng(size["v_p"], "V"), eng(size["v_g"], "V")))
    with open(path, "w") as f:
        f.write(netlist(sub, size, note, cards=sg13g2.Cards(pdk_root, tag=CARD_TAG)))
    meas = measure(design, twins_dir, sub, size, typical, pdk_root, log)
    record = dict(block="sync", process=PROCESS, subckt=sub, file=os.path.basename(path),
                  size=dict(size, c_hold=C_HOLD, c_int=[C_INT["p"], C_INT["g"]], transistors=count, states=STATES,
                            wait=2 ** (WAIT - 1) * STATES),
                  measured=meas, layout=None)
    with open(os.path.join(twins_dir, sub + ".json"), "w") as f:
        json.dump(record, f, indent=1)
        f.write("\n")
    return record


def redraw(record, design, seed, cards):
    """The twin of a record as a file for the link, with every part's error
    drawn with `seed`: the twin simulate() runs with that seed."""
    size = {k: record["size"][k] for k in ("c_p", "c_g", "v_p", "v_g")}
    return netlist(record["subckt"], size, "* Every part's error drawn, with seed %d." % seed, cards=cards, seed=seed)


def summary(record, design):
    """What a twin's record says, as text."""
    z, m = record["size"], record["measured"]
    a = m["at_rate"]
    lines = [record["subckt"],
             "  holds             four of %s, each on its matcher's output for its strobe" % eng(z["c_hold"], "F"),
             "  integrators       two: %s and %s, with input capacitors of %s (timing) and %s (gain) behind followers "
             "that go from one hold to another once in %d symbols" % (
                 eng(z["c_int"][0], "F"), eng(z["c_int"][1], "F"), eng(z["c_p"], "F"), eng(z["c_g"], "F"), z["states"]),
             "  in all            %d transistors; the loops are let go %d symbols after the start" % (
                 z["transistors"], z["wait"]),
             "  start             the controls at %s and %s (the design's loops rest at %s and %s)" % (
                 eng(a["start"][0], "V"), eng(a["start"][1], "V"), eng(design.blocks["sync"]["vph0"], "V"),
                 eng(design.blocks["sync"]["vgn0"], "V")),
             "  at %s         typical corner: %s" % (eng(m["rate"], "b/s"), _brief(a)),
             "  supply            %s at 1.2 V: %s" % (eng(a["supply"], "A"), eng(a["power"], "W"))]
    if m.get("reach"):
        (pl, ph), (gl, gh) = m["reach"]
        lines.append("  the controls      can go from %s to %s (timing) and from %s to %s (gain)" % (
            eng(pl, "V"), eng(ph, "V"), eng(gl, "V"), eng(gh, "V")))
    for corner in ("slow", "fast"):
        r = m["corners"].get(corner)
        if r:
            lines.append("  %-17s %s transistors, %.4g V, %g C: %s" % (
                corner + " corner", CORNERS[corner][0][-2:], sg13g2.VDD * CORNERS[corner][1], CORNERS[corner][2], _brief(r)))
    for corner in ("typical", "slow", "fast"):
        d = (m.get("drawn") or {}).get(corner)
        if d:
            lines.append("  %-17s %s" % ("not alike" if corner == "typical" else "  %s corner" % corner,
                                         ("transistors, capacitors and resistors with errors of their own, from "
                                          "the PDK's models: " if corner == "typical" else "") + _drawn(d)))
    lines.append("  not in that       %sa layout, the bias current and the supply as circuits"
                 % ("" if m.get("drawn") else "parts that are not alike, "))
    return "\n".join(lines)
