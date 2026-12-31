# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Link specification: what the user asks `pgrin` for."""

from dataclasses import dataclass, asdict
import re

from .pattern import POLYNOMIALS as PATTERNS

_SI = {
    "T": 1e12, "G": 1e9, "M": 1e6, "k": 1e3, "K": 1e3, "": 1.0,
    "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15, "a": 1e-18,
}

_NUM = re.compile(r"^\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*([A-Za-z/]*)\s*$")

_UNITS = ("b/s", "bps", "ohm", "Hz", "UI", "s", "V", "F", "H", "m")


def parse_si(text, unit=""):
    """Parse '16G', '2m', '100f', '0.4', '40ohm', '2mm', '16Gb/s' into a float.

    The suffix is an SI prefix, a unit, or a prefix followed by a unit.  A
    single letter that is an SI prefix is always read as the prefix: '2m' is
    2e-3 (2 mm for a length), '2' is 2, '100f' is 1e-13.  'M' is mega and 'm'
    is milli.
    """
    if isinstance(text, (int, float)):
        return float(text)
    m = _NUM.match(str(text))
    if not m:
        raise ValueError("not a number: %r" % (text,))
    val, suffix = float(m.group(1)), m.group(2)
    if suffix in _SI:
        return val * _SI[suffix]
    for u in (unit,) + _UNITS:
        if u and suffix.endswith(u) and suffix[:-len(u)] in _SI:
            return val * _SI[suffix[:-len(u)]]
    raise ValueError("unknown suffix %r in %r" % (suffix, text))


def eng(value, unit=""):
    """Format a value with an engineering prefix."""
    if value == 0:
        return "0 %s" % unit
    for scale, prefix in ((1e12, "T"), (1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""),
                          (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p"),
                          (1e-15, "f"), (1e-18, "a")):
        if abs(value) >= scale * 0.9995:
            return "%.4g %s%s" % (value / scale, prefix, unit)
    return "%.4g %s" % (value, unit)


# Channel presets.  These are illustrative per-length values worked out from
# the stated geometry (copper, rho = 1.7e-8 ohm m); replace them with
# extracted values (--r-per-m, --l-per-m, --c-per-m ...) for a real package.
CHANNEL_PRESETS = {
    # Silicon interposer / fine-line RDL: 2 um x 1 um copper, about 48 ohm.
    "interposer": dict(r_per_m=8.5e3, l_per_m=3.5e-7, c_per_m=1.5e-10,
                       length=2e-3, c_tx=100e-15, c_rx=100e-15,
                       r_tx=40.0, r_term=0.0),
    # Organic substrate: 20 um x 15 um copper, 50 ohm, eps_r about 3.3.
    "organic": dict(r_per_m=57.0, l_per_m=3.0e-7, c_per_m=1.2e-10,
                    length=10e-3, c_tx=250e-15, c_rx=250e-15,
                    r_tx=50.0, r_term=50.0),
    # The two package classes of UCIe, as scenarios: the ends of the link are
    # the specification's, the line between them is the illustrative one
    # above.  They say what a link of that class asks of this receiver; they
    # do not make the IP a UCIe PHY.
    # Advanced package (bridge or interposer, bumps at 25 to 55 um): at most
    # 2 mm, no receiver termination, 250 fF at the transmitter pad and 200 fF
    # at the receiver's.  The driver resistance is left to the design there;
    # 25 ohm is taken here.
    "ucie-a": dict(r_per_m=8.5e3, l_per_m=3.5e-7, c_per_m=1.5e-10,
                   length=2e-3, c_tx=250e-15, c_rx=200e-15,
                   r_tx=25.0, r_term=0.0),
    # Standard package (organic substrate, bumps at 100 to 130 um): at most
    # 25 mm of 50 ohm line, a 30 ohm driver, 50 ohm to ground at the receiver
    # and 200 fF pads (a design for 16 Gb/s).
    "ucie-s": dict(r_per_m=57.0, l_per_m=3.0e-7, c_per_m=1.2e-10,
                   length=25e-3, c_tx=200e-15, c_rx=200e-15,
                   r_tx=30.0, r_term=50.0, v_term=0.0),
}


# What a process asks of the link, where the specification leaves it open.
# The entry with no name is the process-free default: ideal blocks only.
PROCESS_PROFILES = {
    None: dict(vdd=0.8, int_range=None, reset_ticks=1, hold_ticks=2),
    # IHP SG13G2, 1.2 V low-voltage CMOS.  The integrators reset through a
    # switch, and their output carries a pedestal that leaves about 0.12 V
    # for the mismatch.
    "sg13g2": dict(vdd=1.2, int_range=0.12, reset_ticks=2, hold_ticks=2),
}


# What a process cannot do, for the notes a design carries.
PROCESS_LIMITS = {
    # A 130 nm CMOS gate takes about 15 ps: control edges a tick apart need
    # ticks of at least that order.
    "sg13g2": dict(min_tick=12e-12),
}


@dataclass
class LinkSpec:
    name: str = "pgrin_d2d"          # the IP name: prefix of every module and file
    rate: float = 16e9               # bit/s (NRZ: one bit per symbol)
    signalling: str = "nrz"
    channel: str = "interposer"
    length: float = None             # m; None = the preset's
    r_per_m: float = None            # ohm/m
    l_per_m: float = None            # H/m
    c_per_m: float = None            # F/m
    c_tx: float = None               # F, transmitter pad
    c_rx: float = None               # F, receiver pad
    r_tx: float = None               # ohm, driver output resistance
    r_term: float = None             # ohm to v_term at the receiver; 0 = unterminated
    v_term: float = None             # V, what the termination returns to; None = mid-swing
    xtalk_c: float = None            # F/m, capacitance to the neighbouring lane on each side
    xtalk_l: float = None            # H/m, mutual inductance with each of them
    xtalk_db: float = None           # dB, or: the crosstalk the two neighbours give at Nyquist
    xtalk_skew: float = 0.1          # UI, how far a neighbour's data edges may sit from this lane's
    lane_skew: float = 0.0           # UI, how far the lane may sit from where its alignment puts it
    bidir: bool = False              # both directions on the one line at once: each end drives it and
                                     # listens, taking a replica of its own drive off what it hears
    echo_gain: float = 0.02          # relative error of that replica's size
    echo_skew: float = 0.02          # UI, and how far it is from its drive in time
    both: bool = False               # with bidir: the model written has both ends sending, and the
                                     # expected waveforms take their own end's data: a set of levels
                                     # for that end's driver low and one for it high
    lanes: int = 1                   # lanes of a module on one timing generator and one alignment
    mm_offset: float = 0.0           # V rms, offset of a matcher's reading (its comparator's included)
    mm_gain: float = 0.0             # rms, relative error of a matcher's gain
    mm_swing: float = 0.0            # rms, relative difference of a lane's swing from the others'
    mm_trials: int = 300             # modules drawn for the yield estimate
    mm_seed: int = 1                 # draws the module that is written out
    trim_steps: int = 0              # codes either side of a lane's skew trim; 0 = no trim
    trim_step: float = 1.0 / 64.0    # UI, delay of one trim code
    trim_dither: int = 1             # codes the window is moved either way while a trim is trained
    trim_avg: int = 32               # symbols a trim's detector gathers for each verdict
    trim_votes: int = 4              # verdicts one way, over those the other, that move the code
    track: bool = False              # the lanes' trims keep following: each lane's own timing loop
    process: str = None              # process the twins are built on; None = none yet
    vdd: float = None                # V, logic supply of the control signals
    swing: float = 0.4               # V, driver swing (0 .. swing at the driver)
    t_edge: float = None             # s, driver edge time constant (None = UI/10)
    history: int = 1                 # earlier symbols a template knows (0 or 1)
    ticks: int = 16                  # timing ticks per UI
    reset_ticks: int = None          # ticks that reset the integrators
    hold_ticks: int = None           # ticks that hold the result (decision, alignment)
    int_range: float = None          # V, largest integrator excursion (None = 0.6 vdd)
    steps: int = 8                   # template steps per UI
    template_bits: int = 6           # template level resolution; 0 = ideal
    skew_ticks: int = 1              # template skew used for phase alignment
    gain_dither: float = 0.04        # relative amplitude dither for gain alignment
    sync_tc: float = 150.0           # alignment loop time constant, in UI
    ber: float = 1e-15               # target bit error rate
    noise_density: float = 4e-9      # V/sqrt(Hz), white, at the receiver input
    noise_slow: float = 3e-3         # V rms, slow (constant over a UI): supply, crosstalk
    jitter: float = 0.01             # UI rms, transmit + timing jitter
    temperature: float = 300.0       # K, of the receiver's circuits; 0 = they add no noise
    c_int: float = 20e-15            # F, a matcher's integration capacitor
    rx_gm: float = 20.0              # 1/V, a matcher's noise transconductance for each ampere of
                                     # full-scale integrator current (the SG13G2 twin has 21)
    cmp_noise: float = 0.5e-3        # V rms, a comparator's noise at its input
    repair: int = 0                  # data bits in a block that carries a parity bit, for the repair
                                     # of its least certain bit; 0 = no repair
    repair_common: float = 1.0       # share of the slow noise's variance that is the same for all
                                     # the bits of a block
    frame: int = 0                   # repair blocks to a frame that carries a check and is sent again
                                     # if it arrives wrong; 0 = no frames
    crc: int = 32                    # bits of a frame's check: 16, 24, 32 or 64
    window: int = 4                  # rows sent again for one that failed: those on their way
    spares: int = 0                  # of the lanes, how many are to spare: the others carry the data
    again: float = 0.01              # the largest share of rows that may arrive wrong and be sent again
    power: int = 0                   # steps a connection may take its drivers' swing down by, from the swing
                                     # given to 0.6 of it, as long as few blocks are repaired and few rows sent
                                     # again; 0 = it does not
    word: int = 16                   # parallel word width
    ser: str = "shift"               # the serializer: "shift", a shift register on a clock at the bit
                                     # rate, or "tree", a tree of 2:1 multiplexers on divided clocks,
                                     # whose input clock is at half the bit rate
    des: str = "shift"               # the deserializer: "shift", a shift register that fills at the bit
                                     # rate, or "tree", a tree of 1:2 cells on divided clocks, which
                                     # takes a bit on each edge of a clock at half the bit rate
    pattern: int = 0                 # the order of the test pattern the IP makes for itself (a
                                     # pseudo-random sequence of 2**order - 1 bits); 0 = none

    # The ends of the line.  With both directions on it each pad carries a
    # driver and a receiver, and the far driver's output resistance, to its
    # level, is what ends the line: the level is taken at rest, mid-swing.
    @property
    def c_pad_tx(self):
        """F at the pad a symbol is sent from."""
        return self.c_tx + (self.c_rx if self.bidir else 0.0)

    @property
    def c_pad_rx(self):
        """F at the pad it is received at."""
        return self.c_rx + (self.c_tx if self.bidir else 0.0)

    @property
    def r_end(self):
        """ohm that ends the line at the receiver: the termination, or the
        driver that stands there too; 0 = none."""
        return self.r_tx if self.bidir else self.r_term

    @property
    def v_end(self):
        """V that it returns to."""
        return self.swing / 2.0 if self.bidir else self.v_term

    @property
    def mismatch(self):
        """True when matchers or lanes are given errors of their own."""
        return self.mm_offset > 0 or self.mm_gain > 0 or self.mm_swing > 0

    @property
    def is_module(self):
        """True when the receiver is lanes and what they share, not a lane
        with its own timing generator and loops."""
        return self.lanes > 1 or self.mismatch or self.trim_steps > 0 or self.repair > 0

    @property
    def block(self):
        """Bits a repair block has on the line: its data and their parity."""
        return self.repair + 1 if self.repair else 0

    @property
    def lane_ber(self):
        """The error rate a lane must keep, after its repair if it has one.
        Without frames that is the target itself.  With them the target is
        for what the frames deliver, and a lane may be wrong as often as
        still gives that with no more than `again` of the rows sent twice."""
        if not self.frame:
            return self.ber
        from . import frames
        return frames.lane_target(self.ber, frames.layout(self.repair, self.frame, self.crc, self.window, self.power),
                                  self.lanes - self.spares, self.again, self.pairs)

    @property
    def pairs(self):
        """True when a block the repair gets wrong has two wrong bits and no
        more: none of the noise is the same for all the bits of a block."""
        return self.noise_slow == 0.0 or self.repair_common == 0.0

    @property
    def data_rate(self):
        """bit/s of data: the line's rate less the parity bits of the repair."""
        return self.rate * self.repair / (self.repair + 1.0) if self.repair else self.rate

    @property
    def skew_left(self):
        """UI: how far a lane may still sit from its alignment once its skew
        trim, if it has one, is set: half a code, or what the trim cannot
        reach.  A lane whose trim keeps following (track) is never still: its
        window goes trim_dither codes either way of a code that itself steps
        between the two either side of where it should be."""
        if not self.trim_steps:
            return self.lane_skew
        reach = (self.trim_steps - self.trim_dither) * self.trim_step
        if self.track:
            return max((self.trim_dither + 1) * self.trim_step,
                       self.lane_skew - reach + self.trim_dither * self.trim_step)
        if not self.lane_skew:
            return 0.0
        return max(0.5 * self.trim_step, self.lane_skew - reach)

    @property
    def trim_train(self):
        """Symbols of training that take a trim from the middle to either end
        of its codes, with some over."""
        return self.trim_avg * self.trim_votes * (self.trim_steps + 4)

    @property
    def trim_delay(self):
        """Delay of one trim code in seconds, a whole number of femtoseconds
        as the model's delays are."""
        return round(self.trim_step / self.rate * 1e15) * 1e-15

    def resolved(self):
        """Return a copy with every None filled from the channel preset."""
        if self.channel not in CHANNEL_PRESETS:
            raise ValueError("unknown channel %r (have: %s)"
                             % (self.channel, ", ".join(sorted(CHANNEL_PRESETS))))
        if self.process not in PROCESS_PROFILES:
            raise ValueError("unknown process %r (have: %s)" % (
                self.process, ", ".join(sorted(p for p in PROCESS_PROFILES if p))))
        d = asdict(self)
        for k, v in list(CHANNEL_PRESETS[self.channel].items()) + list(PROCESS_PROFILES[self.process].items()):
            if d.get(k) is None:
                d[k] = v
        if d["int_range"] is None:
            d["int_range"] = 0.6 * d["vdd"]
        if d["t_edge"] is None:
            d["t_edge"] = 0.1 / d["rate"]
        if d["v_term"] is None:
            d["v_term"] = d["swing"] / 2.0
        # Crosstalk: the coupling itself, or the level it is to reach, from
        # which the coupling is worked out (the same fraction of the line's
        # capacitance and of its inductance, as between lines in one
        # dielectric).  The coupling given wins: a record holds both.
        if d["xtalk_c"] is None and d["xtalk_l"] is None and d["xtalk_db"] is not None:
            from . import channel
            quiet = LinkSpec(**{**d, "xtalk_c": 0.0, "xtalk_l": 0.0})
            quiet.validate()
            k = channel.coupling_for(quiet, d["xtalk_db"])
            d["xtalk_c"], d["xtalk_l"] = k * d["c_per_m"], k * d["l_per_m"]
        for key in ("xtalk_c", "xtalk_l"):
            if d[key] is None:
                d[key] = 0.0
        s = LinkSpec(**d)
        s.validate()
        return s

    def validate(self):
        if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", self.name):
            raise ValueError("IP name %r must be a Verilog identifier" % self.name)
        if self.signalling != "nrz":
            raise ValueError("signalling %r: only nrz is implemented" % self.signalling)
        if self.history not in (0, 1):
            raise ValueError("history must be 0 or 1")
        if self.ticks % self.steps:
            raise ValueError("ticks (%d) must be a multiple of steps (%d)"
                             % (self.ticks, self.steps))
        if self.ticks < 8:
            raise ValueError("ticks must be at least 8")
        if not 1 <= self.skew_ticks <= self.ticks // 8:
            raise ValueError("skew_ticks must be between 1 and ticks/8")
        if self.reset_ticks < 1 or self.hold_ticks < 2:
            raise ValueError("reset_ticks must be at least 1 and hold_ticks at least 2")
        if self.skew_ticks > min(self.reset_ticks, self.hold_ticks):
            raise ValueError("skew_ticks must not exceed reset_ticks or hold_ticks")
        if self.reset_ticks + self.hold_ticks > self.ticks // 2:
            raise ValueError("reset_ticks + hold_ticks must leave half the symbol to integrate")
        if not 0 < self.int_range <= self.vdd:
            raise ValueError("int_range must be positive and at most vdd")
        if self.rate <= 0 or self.length <= 0 or self.swing <= 0:
            raise ValueError("rate, length and swing must be positive")
        if self.word < 2:
            raise ValueError("word must be at least 2")
        if self.ser not in ("shift", "tree"):
            raise ValueError("ser is shift or tree")
        if self.ser == "tree" and self.word & (self.word - 1):
            # Each stage of the tree halves the streams: the word is a power of two.
            raise ValueError("a tree serializer takes words of 2, 4, 8, 16 ... bits (word is %d)" % self.word)
        if self.des not in ("shift", "tree"):
            raise ValueError("des is shift or tree")
        if self.des == "tree" and self.word & (self.word - 1):
            raise ValueError("a tree deserializer gives words of 2, 4, 8, 16 ... bits (word is %d)" % self.word)
        if self.pattern and self.pattern not in PATTERNS:
            raise ValueError("pattern is one of %s (the order of the sequence), or 0 for none"
                             % ", ".join(str(n) for n in sorted(PATTERNS)))
        if self.temperature < 0 or self.rx_gm < 0 or self.cmp_noise < 0:
            raise ValueError("temperature, rx_gm and cmp_noise must not be negative")
        if self.c_int <= 0:
            raise ValueError("c_int must be positive")
        if self.repair:
            # A block is whole words: the transmitter sends its parity after
            # the last of them, and the receiver gives the block back as words.
            if self.repair < 2 or self.repair > 1024 or self.repair % self.word:
                raise ValueError("repair must be a whole number of words (word is %d), "
                                 "at most 1024 bits" % self.word)
        if not 0.0 <= self.repair_common <= 1.0:
            raise ValueError("repair_common is a share: between 0 and 1")
        if self.frame:
            from . import frames
            if not self.repair:
                raise ValueError("frames are made of repair blocks (frame): they want a repair")
            frames.layout(self.repair, self.frame, self.crc, self.window, self.power)
            if self.frame > 4096 or self.window > 16:
                raise ValueError("a frame is at most 4096 blocks, and at most 16 rows are sent again")
            if self.frame < 2:
                # the next row is made while a frame's last block goes, and there has to be a block
                # before it: a connection of single blocks does not come up
                raise ValueError("a frame is two repair blocks or more: one block to a frame is not built")
        if not 0.0 < self.again < 0.5:
            raise ValueError("again is the share of rows that may be sent twice: more than 0, under a half")
        if not 0 <= self.power <= 31:
            raise ValueError("power is the steps the swing may come down by: 0 (it does not) to 31")
        if self.power and not self.frame:
            raise ValueError("the swing is turned down by the frames' logic (power): it wants frames (frame)")
        if self.power and self.mm_swing > 0:
            raise ValueError("lanes with swings of their own (mm_swing) are not worked out with a swing that "
                             "the connection turns down (power)")
        if self.spares < 0 or self.spares >= self.lanes:
            raise ValueError("the lanes to spare (spares) are some of the lanes, not all of them")
        if self.spares and not self.frame:
            raise ValueError("lanes to spare (spares) are chosen by the frames' logic: they want frames (frame)")
        if self.xtalk_c < 0 or self.xtalk_l < 0:
            raise ValueError("xtalk_c and xtalk_l must not be negative")
        if 2.0 * self.xtalk_c >= self.c_per_m or 2.0 * self.xtalk_l >= self.l_per_m:
            raise ValueError("the coupling to the two neighbours must be less than the line's own "
                             "capacitance and inductance (xtalk_c < c_per_m / 2, xtalk_l < l_per_m / 2)")
        if not 0.0 <= self.xtalk_skew <= 0.5:
            raise ValueError("xtalk_skew must be between 0 and 0.5 UI")
        if not 0.0 <= self.lane_skew <= 0.25:
            raise ValueError("lane_skew must be between 0 and 0.25 UI")
        if not 0.0 <= self.echo_gain < 0.5 or not 0.0 <= self.echo_skew <= 0.25:
            raise ValueError("echo_gain is a fraction under 0.5 and echo_skew at most 0.25 UI")
        if self.both and not self.bidir:
            raise ValueError("both ends sending (both) is for a line that carries both directions (bidir)")
        if self.bidir and (self.lanes > 1 or self.mismatch or self.trim_steps > 0 or self.repair > 0):
            # A module's analysis (lanes.py) does not have the echo in it yet.
            raise ValueError("both directions on a line (bidir) are worked out for a lane on its own: "
                             "not with lanes > 1, matchers' errors, trims or repair")
        if not 1 <= self.lanes <= 128:
            raise ValueError("lanes must be between 1 and 128")
        if self.mm_offset < 0 or self.mm_gain < 0 or self.mm_swing < 0:
            raise ValueError("mm_offset, mm_gain and mm_swing must not be negative")
        if self.mm_gain >= 0.25 or self.mm_swing >= 0.25:
            raise ValueError("mm_gain and mm_swing are rms fractions and must be under 0.25")
        if self.mm_trials < 1:
            raise ValueError("mm_trials must be at least 1")
        if self.trim_steps < 0 or self.trim_step <= 0:
            raise ValueError("trim_steps must not be negative and trim_step must be positive")
        if 2 * self.trim_steps * self.trim_step > 0.6:
            raise ValueError("the trim's range (2 * trim_steps * trim_step) must be at most 0.6 UI: "
                             "a lane's delayed clock has to fit in the symbol")
        if self.trim_steps:
            if not 1 <= self.trim_dither < self.trim_steps:
                raise ValueError("trim_dither must be at least 1 and less than trim_steps")
            # Training moves a lane's ticks by a code and the dither both ways at
            # once; a tick generator has a tick to spare between symbols.
            if (2 * self.trim_dither + 1) * self.trim_step >= 1.0 / self.ticks:
                raise ValueError("a training step moves the ticks by (2 * trim_dither + 1) codes, "
                                 "which must be less than a tick (1 / ticks UI)")
            # The window goes late for four symbols and early for four.
            if self.trim_avg < 8 or self.trim_avg % 8:
                raise ValueError("trim_avg must be a multiple of 8, at least 8")
            if not 1 <= self.trim_votes <= 16:
                raise ValueError("trim_votes must be between 1 and 16")
        elif self.track:
            raise ValueError("track is of a lane's skew trim: give trim_steps as well")
