"""Link specification: what the user asks `pgrin` for."""

from dataclasses import dataclass, asdict
import re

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
    r_term: float = None             # ohm to vterm at the receiver; 0 = unterminated
    vdd: float = 0.8                 # V, logic supply of the control signals
    swing: float = 0.4               # V, driver swing (0 .. swing at the driver)
    t_edge: float = None             # s, driver edge time constant (None = UI/10)
    history: int = 1                 # earlier symbols a template knows (0 or 1)
    ticks: int = 16                  # timing ticks per UI
    steps: int = 8                   # template steps per UI
    template_bits: int = 6           # template level resolution; 0 = ideal
    skew_ticks: int = 1              # template skew used for phase alignment
    gain_dither: float = 0.04        # relative amplitude dither for gain alignment
    sync_tc: float = 150.0           # alignment loop time constant, in UI
    ber: float = 1e-15               # target bit error rate
    noise_density: float = 4e-9      # V/sqrt(Hz), white, at the receiver input
    noise_slow: float = 3e-3         # V rms, slow (constant over a UI): supply, crosstalk
    jitter: float = 0.01             # UI rms, transmit + timing jitter
    word: int = 16                   # parallel word width

    def resolved(self):
        """Return a copy with every None filled from the channel preset."""
        if self.channel not in CHANNEL_PRESETS:
            raise ValueError("unknown channel %r (have: %s)"
                             % (self.channel, ", ".join(sorted(CHANNEL_PRESETS))))
        d = asdict(self)
        for k, v in CHANNEL_PRESETS[self.channel].items():
            if d.get(k) is None:
                d[k] = v
        if d["t_edge"] is None:
            d["t_edge"] = 0.1 / d["rate"]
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
        if self.rate <= 0 or self.length <= 0 or self.swing <= 0:
            raise ValueError("rate, length and swing must be positive")
        if self.word < 2:
            raise ValueError("word must be at least 2")
