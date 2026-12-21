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

`pgrin` needs Python 3.10 or later with NumPy and SciPy. `pgrin check` also
needs vamos (from [sv2ghdl](https://github.com/kev-cam/sv2ghdl)) with nvc,
VACASK and OpenVAF-r: put `vamos` on `PATH` or set `VAMOS`, and set
`VAMOS_NVC`, `VAMOS_IVERILOG` and `VAMOS_VACASK_HOME` if the builds vamos
should use are not the ones on `PATH`.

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

## Twinning a block

On vamos each analog block runs as a SPICE cell, chosen by one line of
`vamos/vcsAD.init`. To try another implementation of a block, name it:

```sh
./pgrin check falco --twin falco_chan=chan_rlc.sp:chan_rlc
```

This simulates the link with `falco_chan` replaced by the subckt `chan_rlc`
of that file (same ports, in the same order) and applies the same checks.
The tests do this with the channel written as plain R, L and C elements.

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
tests are skipped when vamos is not found.

## Design notes

- **Amplitude dither moves the timing lock.** On a ground-referenced line the
  rising-edge and falling-edge expected waveforms carry different energy, so
  an amplitude error adds more mismatch to one than to the other, and the
  timing loop reads that as a timing error. With a 4% dither the lock point
  sits about 2% of a symbol from where the waveforms match best. The engine
  solves the two loops together, so the generated starting voltages and the
  BER estimate are taken at the real lock point.
- **Integration window.** Of the 16 ticks in a symbol, one resets the
  integrators and two hold the result for the decision and the alignment
  samples; 13 integrate. Two integrators per matcher, used in turn, would get
  the whole symbol.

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
- Transistor twins, sizing for a process, and layout.
