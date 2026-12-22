# Peregrine

Peregrine generates Smart SERDES IP. The tool is `pgrin`: you describe a link
(rate, channel, swing) and choose a name, and it writes a Verilog-AMS model of
the transmitter and receiver under that name. Every key block is behavioral
and stands alone, so that it can later be replaced by a transistor-level twin
with the same name and ports.

The first target is short-reach die-to-die links in chiplet systems, where the
channel is fixed hardware and known when the IP is generated.

## What it generates

The receiver follows US 12,206,442 B2 ("Smart SERDES"). It does not recover a
clock and sample an eye. For each symbol it could be receiving it holds an
expected waveform, integrates the squared difference between the line and each
expected waveform over the symbol, and takes the symbol whose waveform differs
least. Because the channel is known, `pgrin` works the expected waveforms out
from the channel and builds them into the IP.

The receiver stays aligned with the method of a later provisional application:

- **Timing.** The expected waveform for rising edges is skewed late and the
  one for falling edges early. When the timing is right the two mismatches are
  equal; when it drifts one grows and the other shrinks. Their difference,
  integrated, sets a voltage-controlled delay on the symbol clock.
- **Amplitude.** The expected waveforms are scaled up and down by a few
  percent on alternate symbols. The difference between the two mismatches,
  integrated, sets their gain.

Both loops are slow (150 symbols by default) and need no clock faster than
the symbol clock. The receiver has no clock recovery of its own: no per-lane
PLL and no phase interpolator. It does need each symbol divided into ticks
(`<name>_tgen`), which in hardware is a multi-phase delay line or phases
taken from the system clock generator.

## Quick start

```sh
./pgrin gen --name falco --rate 16G --channel interposer --length 2m
./pgrin check falco            # simulate it and compare it with its design
./pgrin rate --channel organic --length 10m     # highest rate at the BER target

./pgrin gen --name gyr --rate 4G --process sg13g2     # a link meant for IHP SG13G2
./pgrin twin gyr dint          # build the transistor twin of its difference integrator
./pgrin check gyr --twin dint  # the link again, with the twin in place of the block
```

`pgrin gen` prints the design summary and writes:

| path | contents |
|---|---|
| `falco/vams/` | the Verilog-AMS model |
| `falco/vamos/` | what runs the model on vamos: `./run.sh` |
| `falco/falco.json` | the design record: the specification, every block parameter, the templates |
| `falco/falco.md` | the same as a report |

`pgrin gen -h` lists the options. Numbers take SI suffixes (`16G`, `100f`,
`2m` for 2 mm). Two channel presets exist, `interposer` and `organic`; their
values are illustrative, worked out from a stated geometry, and each can be
overridden (`--r-per-m`, `--c-rx`, `--r-term` and so on).

`pgrin` needs Python 3.10 or later with NumPy and SciPy. `pgrin check` and
`pgrin twin` also need vamos (from [sv2ghdl](https://github.com/kev-cam/sv2ghdl))
with nvc, VACASK and OpenVAF-r: put `vamos` on `PATH` or set `VAMOS`, and set
`VAMOS_NVC`, `VAMOS_IVERILOG` and `VAMOS_VACASK_HOME` if the builds vamos
should use are not the ones on `PATH`. `pgrin twin` reads the process's
device models from your own copy of the PDK: set `PDK_ROOT` to the directory
that holds `ihp-sg13g2`. With ngspice and openvaf-r on `PATH` it also runs
each twin on ngspice with the PDK's own library.

## The model

Every analog block is a module with one `analog` block and electrical ports,
written without analog events so that it also compiles with OpenVAF. Every
digital block is plain Verilog. The structural modules (`_tx`, `_rx`, `_tb`)
only wire blocks together; they declare their analog nets `electrical` under
`` `ifdef __VAMS_ENABLE__ ``, so the same files read as plain Verilog.

| block | kind | what it does |
|---|---|---|
| `<name>_ser` | digital | serializer, bit 0 first |
| `<name>_drv` | analog | line driver: swing, edge time constant, output resistance |
| `<name>_chan` | analog, testbench | pads, line (a ladder of pi sections) and termination |
| `<name>_pred00`, `01`, `10`, `11` | analog | expected waveform of a symbol after a previous symbol: a set of levels selected in turn by one-hot phases |
| `<name>_dint` | analog | difference integrator: the mismatch between the line and one expected waveform |
| `<name>_cmp`, `_cmpql`, `_cmpqh` | analog | rank two mismatches; the last two bracket a difference too small to trust |
| `<name>_vcdl` | analog | voltage-controlled delay of the symbol clock |
| `<name>_sync` | analog | holds the winning mismatches and integrates them into the delay and gain controls |
| `<name>_tgen` | digital | divides the symbol into ticks: reset, integrate, hold, decide, and the template phases |
| `<name>_des` | digital | decision, deserializer, "dubious" tags and the alignment strobes |

With `--history 0` the receiver has two matchers instead of four.

## Transistor twins

A twin is a SPICE subckt with the ports of the block it stands in for, built
from a process's devices. On vamos each analog block runs as a SPICE cell
chosen by one line of `vamos/vcsAD.init`, so a block is swapped by naming
another subckt:

```sh
./pgrin check falco --twin falco_chan=chan_rlc.sp:chan_rlc
```

runs the link with `falco_chan` replaced by the subckt `chan_rlc` of that
file and applies the same checks.

`pgrin twin DIR BLOCK` builds a twin itself. The link has to be generated
for a process (`--process sg13g2`), which sets the supply and the integrator
timing and range that suit it. The twin is sized by simulation to the
block's parameters, measured beside the block on the same inputs, and written
to `DIR/twins/` with a record of what was measured. `pgrin check DIR --twin
BLOCK` then runs the link with it.

One twin exists so far.

### The difference integrator on IHP SG13G2

`<name>_dint_sg13g2`, 1.2 V CMOS, about 0.5 mW. The inputs sit between
ground and the swing, so they are PMOS. Two source-coupled pairs, each with
one device eight times the other, feed two resistors in the same ratio; the
voltage between the resistors is zero when the inputs are equal, whatever
their common level does to the pairs, and grows as the square of their
difference. A second pair turns that voltage into a current that NMOS
switches steer onto the integration capacitor while `en` is high; a wide NMOS
resets the capacitor to ground.

For a 4 Gb/s link (2 mm interposer, 0.4 V swing), against the behavioral
block:

| measured | result |
|---|---|
| gain, differences up to half the swing | 0.97 of the block's |
| gain at the full swing | 0.68: the response flattens for large differences |
| either sign of the same difference | within 1.8 mV |
| reading against the level of the inputs, ground to the swing | within 0.8 mV, 1.0 mV more in the first symbol after the level changes |
| both inputs stepping together mid-window, rising against falling | 1.5 mV apart |
| left at the end of the reset | under 0.1 mV |
| droop while holding | 0.1 mV per tick |
| twin minus block over all tested points | 8 mV rms, 37 mV at the full swing |
| the same run on ngspice with the PDK's own library | 2 mV apart on average, 0.8 mV rms about that |

In the link, with all four integrators replaced: 450 bits checked and none
wrong. The alignment loops stay in range but do not sit where they do with
ideal blocks: the timing settles 1.6% of a symbol away and moves over 1.2%,
and the gain settles 3.2% away. `pgrin check` reports this and each
integrator's output against the integral of the waveforms it was given.

The device models are the PDK's. `pgrin` reads the PDK's ngspice model files
and writes one model card for each transistor geometry the twin uses, to go
with the PDK's own PSP 103 source. A card for each geometry, not for each
device type: the PDK's device wrapper works two model parameters out from
the instance (the fringe capacitance is divided by the number of fingers).
When ngspice is installed, `pgrin twin` runs the twin a second time there,
with the PDK's library and wrappers untouched, and reports the difference;
that run is what showed that one card per device type gave every
multi-finger switch too much capacitance.

The cards are no longer a necessity: vamos now reads the PDK's ngspice
library and device wrappers as shipped (sv2ghdl c62c359). With them in place
of the cards the twin reads the same on vamos, to less than a microvolt over
twelve cycles; so the 2 mV against ngspice is between the two simulators,
not between the cards and the library. The twin keeps its cards because a
run with them takes 12 s where the library takes 31 s (two model sources to
compile), and because the file then stands on its own; the tests hold the
two together.

Not circuits yet inside this twin: the supply and the two bias currents are
ideal sources, and the resistors and capacitors are ideal elements. The
blocks have no supply pins, so each twin carries its own supply.

### What the twin showed

- **Rate.** At 16 Gb/s a timing tick is 3.9 ps, a quarter of a 130 nm gate
  delay; the behavioral blocks' control edges, a tick apart, cannot be built
  there. SG13G2 CMOS fits about 5 Gb/s and below with 16 ticks, and `pgrin
  gen --process sg13g2` says so above that.
- **Control inputs are loads.** The reset switches of four integrators are
  tens of microns of gate on one signal. The co-simulation's default 500 ohm source
  could not drive them in two ticks: the integrators kept half of the
  previous symbol and the link made errors. The harness now drives control
  signals from 20 ohm; a transistor timing generator will need real drivers,
  and their delay has to be taken out of the timing.
- **The squarer must not see the level of the line.** The first version let
  the pairs' tail currents set a pedestal. At a high line level the tail
  sources run out of headroom, so the pedestal followed the level by 23 mV,
  the timing detector read that as a timing error, and the loop ran to its
  limit. A test with the inputs held in the middle of their range did not
  show it. The twin's measurements now include every level from ground to
  the swing and both inputs moving together.
- **The alignment signals are small.** With the integrator's range set by
  the wrong template's mismatch, 1% of a symbol of timing error is 0.1 mV at
  the integrator outputs, and 1% of gain error 0.2 mV. Ideal blocks resolve
  that; a circuit with millivolt effects only just does, and device mismatch
  between the rising-edge and falling-edge matchers (not simulated here: one
  typical corner, no mismatch) would be larger still. Two changes follow
  from this, neither made yet: let the integrators saturate on the wrong
  template and spend their range on the template that fits, and find the
  timing error by moving one matcher's template back and forth in time
  (the provisional's alternative) so that each matcher is compared only with
  itself.

## How it has been checked

`pgrin check` runs the PRBS7 testbench on vamos (nvc for the digital blocks,
VACASK for the analog ones) and compares the run with the design record. For
the default link (16 Gb/s NRZ, 2 mm interposer, 0.4 V swing, four matchers):

| check | result |
|---|---|
| bits | 450 checked after settling, none wrong |
| line at the receiver pad | within 1.3 mV rms (0.3% of the swing) of the engine's waveform |
| expected waveforms | within 0.4 mV rms and 6 fs of the engine's |
| integrator outputs | within 0.3% of the integral of the simulated waveforms |
| timing lock | within 0.2% of a symbol of the engine's prediction |
| receiver clock moved by +3 ps and by -3 ps | delay control moves to within 0.2% of a symbol of the offset; no bit errors |
| driver swing 10% up and 10% down | gain control follows to within 0.2%; no bit errors |
| receiver clock moved by 25 ps | reported as a failure: beyond the delay range |

The two-matcher receiver, the terminated organic channel and 32 Gb/s on the
interposer also run without bit errors. A run of 900 symbols takes 10 to 30
seconds.

The BER estimate has been compared with a Monte Carlo of the decision rule at
noise levels where errors can be counted; they agree to a few percent.

Run the tests with `python3 -m unittest discover -s tests`. The end-to-end
tests are skipped when vamos is not found, the twin tests when `PDK_ROOT` is
not set, and the comparisons with ngspice when ngspice is not installed.

## Design notes

- **Amplitude dither moves the timing lock.** On a ground-referenced line the
  rising-edge and falling-edge expected waveforms carry different energy, so
  an amplitude error adds more mismatch to one than to the other, and the
  timing loop reads that as a timing error. With a 4% dither the lock point
  sits about 2% of a symbol from where the waveforms match best. The engine
  solves the two loops together, so the generated starting voltages and the
  BER estimate are taken at the real lock point.
- **Integration window.** Of the 16 ticks in a symbol, one resets the
  integrators (two on SG13G2) and two hold the result for the decision and
  the alignment samples; the rest integrate. Two integrators per matcher,
  used in turn, would get the whole symbol.

## License

Peregrine is dual-licensed. Noncommercial use is free under the
[PolyForm Noncommercial License 1.0.0](LICENSE); commercial use, and
commercial use of the patented method (US 12,206,442 B2), needs a separate
license: a negotiated one, or the default terms of
[COMMERCIAL.md](COMMERCIAL.md), a royalty of 0.5% of the revenue from the
integrated circuits that contain generated IP (2.5% if paid more than a year
after the revenue). The same holds for what `pgrin` generates; every model
and twin file it writes carries the license tag.

A transistor twin also holds device model parameters from the process's
design kit, and a copy of the kit's compact-model source is written beside
it. Those keep their owners' terms (IHP Open PDK: Apache-2.0, a copy of
which `pgrin twin` puts in the `twins` directory).

## Not done yet

- Signalling other than NRZ (the engine and the model are NRZ only), and more
  than one earlier symbol in a template.
- Acquisition. The coarse window position is the generator's value; the loop
  then pulls in about a sixth of a symbol either way. A receiver that has to
  find the window itself needs the ranking search of the provisional.
- The sub-channel, resend requests, power control and repair of dubious bits.
  The dubious tags are produced but nothing uses them.
- Expected waveforms set at run time from a down-sampled capture: here they
  are fixed when the IP is generated.
- Channel detail: the line is a lumped ladder with constant R, L and C. There
  is no skin effect, dielectric loss or crosstalk, and no S-parameter input.
- The BER estimate covers the noise given in the specification and the
  channel's own interference. It leaves out offsets, mismatch and the noise
  of the receiver's own circuits, which the behavioral blocks do not have.
- The model has been simulated on vamos only, not on a commercial Verilog-AMS
  simulator.
- Twins of the other blocks, corners and mismatch for the one that exists,
  supply pins on the blocks, and layout.
