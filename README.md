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

./pgrin gen --name osprey --channel ucie-a --lanes 4 --xtalk-db -23 --lane-skew 0.07 \
            --mm-offset 5m --mm-gain 0.02       # four lanes on one alignment, matchers with errors
./pgrin check osprey           # all four lanes, and where their shared loops settle
./pgrin gen --name merlin --channel ucie-a --lanes 4 --lane-skew 0.12 --trim-steps 12 \
            --mm-offset 5m                      # the same, each lane finding a trim of its own skew
./pgrin gen --name kite --channel ucie-a --lanes 4 --lane-skew 0.12 --trim-steps 12 --track \
            --mm-offset 5m                      # each lane keeping its own timing: no shared timing loop
./pgrin check kite --drift 3f  # the receiver's clock going later all the time, the lanes following

./pgrin gen --name harrier --lanes 4 --repair 64       # a parity bit after every 64: each lane repairs
                                                       # the least certain bit of a block whose parity fails
./pgrin check harrier --noise 62m   # noise on the lines: the bits wrong before the repair and after it
./pgrin swing --channel ucie-a --repair 64             # the least swing that meets the BER target, with and without
./pgrin net --throughput 256G --channel organic --length 50m --lane-defect 1e-3 -o conn   # a requirement worked out and written: lanes, rate, swing, frames sent again, lanes to spare

./pgrin gen --name gyr --rate 4G --process sg13g2     # a link meant for IHP SG13G2
./pgrin twin gyr dint          # build the transistor twin of its difference integrator
./pgrin check gyr --twin dint  # the link again, with the twin in place of the block

./pgrin gen --name hobby --rate 4G --process sg13g2 --hold-ticks 4
./pgrin twin hobby drv --layout   # the line driver in transistors, sized to the block's resistance and edge,
                                  # laid out, sized again on its layout, and measured from the layout
./pgrin twin hobby cmp --layout   # the comparators, their trims and the selection among them, as transistors
                                  # and laid out: a comparator on its own, the selection with the comparators
                                  # set against each other, then the lane's decisions from the line to the bits
./pgrin twin hobby dint --layout  # the difference integrator laid out, and sized on its layout for what the
                                  # comparators' layout puts on its output
./pgrin check hobby --twin drv --twin dint   # the link with its line and its matching both in transistors
./pgrin twin hobby cmp            # the comparators measured again: the lane now with the integrators' layout

./pgrin gen --name gyrt --rate 4G --process sg13g2 --word 8 --ser tree --des tree --pattern 7
                                  # trees for serializer and deserializer, and a test pattern generator
./pgrin twin gyrt tree --layout   # the serializer's tree as the process's standard cells, placed and routed,
                                  # and the circuit extracted from the layout run at 4 Gb/s and faster
./pgrin twin gyrt dtree --layout  # the deserializer's tree likewise
./pgrin twin gyrt pat --layout    # and the pattern generator with the serializer's tree it sends through
./pgrin check gyrt --pattern      # the link sent the IP's own pattern
```

`pgrin gen` prints the design summary and writes:

| path | contents |
|---|---|
| `falco/vams/` | the Verilog-AMS model |
| `falco/vamos/` | what runs the model on vamos: `./run.sh` |
| `falco/falco.json` | the design record: the specification, every block parameter, the templates |
| `falco/falco.md` | the same as a report |

`pgrin gen -h` lists the options. Numbers take SI suffixes (`16G`, `100f`,
`2m` for 2 mm). Four channel presets exist. `interposer` and `organic` are
illustrative, worked out from a stated geometry. `ucie-a` and `ucie-s` put
the same two lines between the ends UCIe specifies for its advanced and
standard packages (see "Many lanes" below). Every value of a preset can be
overridden (`--r-per-m`, `--c-rx`, `--r-term` and so on).

`pgrin` needs Python 3.10 or later with NumPy and SciPy. `pgrin check` and
`pgrin twin` also need vamos (from [sv2ghdl](https://github.com/kev-cam/sv2ghdl))
with nvc, VACASK and OpenVAF-r: put `vamos` on `PATH` or set `VAMOS`, and set
`VAMOS_NVC`, `VAMOS_IVERILOG` and `VAMOS_VACASK_HOME` if the builds vamos
should use are not the ones on `PATH`. `pgrin twin` reads the process's
device models from your own copy of the PDK: set `PDK_ROOT` to the directory
that holds `ihp-sg13g2`. With ngspice and openvaf-r on `PATH` it also runs
each twin on ngspice with the PDK's own library, and with KLayout on `PATH`
it has the PDK's cell generators draw the twin's devices, to say what they
cover. The line driver's twin and the comparators' are sized and measured on
ngspice and need it. The serializer's tree, the deserializer's and the pattern generator
are standard cells and need only ngspice. A layout of any of the five
(`--layout`) needs OpenROAD on `PATH`, a layout extractor of ours (layopt,
wherever `PGRIN_LAYOPT` says) and, for the GDS and the design rules,
KLayout. The PDK's own LVS of a layout asks for KLayout 0.30.2 or later:
where the one on `PATH` is older, `PGRIN_LVS_KLAYOUT` names the directory of
a newer one (`tools/klayout-box` makes one in a container, without touching
the machine's), and without one a layout's record says that check was not
run. Where the layout tools and the processors are not on one machine,
`--layout --no-run` makes the layout and `pgrin twin DIR BLOCK` then
measures it where the directory is copied to (not the line driver, which is
sized on its layout by running it). The
runs are a dozen or more each, of a few minutes apiece: `PGRIN_JOBS` says
how many may go at once (one, unless it is set), and
`PGRIN_NGSPICE_THREADS` how many threads each has, where one is the best use
of a machine's processors when several runs share it.

## The model

Every analog block is a module with one `analog` block and electrical ports,
written without analog events so that it also compiles with OpenVAF. Every
digital block is plain Verilog. The structural modules (`_tx`, `_rx`, `_tb`)
only wire blocks together; they declare their analog nets `electrical` under
`` `ifdef __VAMS_ENABLE__ ``, so the same files read as plain Verilog.

| block | kind | what it does |
|---|---|---|
| `<name>_ser` | digital | serializer, bit 0 first: a shift register on a clock at the bit rate, or with `--ser tree` the tree and what feeds it |
| `<name>_tree` | digital | with `--ser tree`: a tree of 2:1 multiplexers on divided clocks, its own clock at half the bit rate |
| `<name>_frm` | digital | with `--ser tree` and `--repair`: makes the line's words of the data's, a parity bit after every block |
| `<name>_drv` | analog | line driver: swing, edge time constant, output resistance |
| `<name>_chan` | analog, testbench | pads, line (a ladder of pi sections) and termination; with crosstalk, the neighbouring lane on each side as well |
| `<name>_pred00`, `01`, `10`, `11` | analog | expected waveform of a symbol after a previous symbol: a set of levels selected in turn by one-hot phases |
| `<name>_dint` | analog | difference integrator: the mismatch between the line and one expected waveform |
| `<name>_cmp`, `_cmpql`, `_cmpqh` | analog | rank two mismatches; the last two bracket a difference too small to trust |
| `<name>_vcdl` | analog | voltage-controlled delay of the symbol clock |
| `<name>_sync` | analog | holds the winning mismatches and integrates them into the delay and gain controls |
| `<name>_tgen` | digital | divides the symbol into ticks: reset, integrate, hold, decide, and the template phases |
| `<name>_des` | digital | decision, deserializer, "dubious" tags and the alignment strobes |
| `<name>_dtree` | digital | with `--des tree`: the deserializer as a tree of 1:2 cells on divided clocks, its own clock at half the bit rate |
| `<name>_pat` | digital | with `--pattern`: a test pattern for the transmitter, a pseudo-random sequence made a word at a time |

With `--history 0` the receiver has two matchers instead of four.

`--ser tree` makes the serializer a tree of 2:1 multiplexers on divided
clocks in place of the shift register. A shift register needs a clock at the
bit rate and a path from one flip-flop to the next inside a bit, which the
standard cells of a 130 nm process cannot do at 4 Gb/s. In the tree only the
last 2:1 cell works at the bit rate, and on a clock at half of it: a bit goes
out on each edge of that clock, so its two halves have to be the same
length. Each 2:1 cell holds its two inputs in flip-flops, gives one of them
half a period more in a latch, and sends first the one and then the other;
each stage's clock is the one before divided by two, and the last stage's
inputs are the word, whose width is then a power of two. Three things differ
from the shift register for whatever drives the transmitter:

- `clk` of `_tx` and `_ser` is at half the bit rate.
- The serializer makes the word clock, `tclk`. A word is taken on its rising
  edge; the next is to be presented after that edge and before the next one
  (the testbench does on the falling edge). `tnext` says the word was taken:
  without a repair it is always high.
- The first bit of a word is on the line 2W - 3 bits after the edge that took
  it, for words of W bits. With `--repair` the parity bits are put in by a
  framer (`_frm`) before the tree, which holds a word for one word clock more
  and now and then takes none.

The bits on the line are the shift register's, only later: the generated
tree and the generated shift register, given the same words on Icarus
Verilog, send the same stream for words of 2 to 64 bits, with a repair's
parity and without. `pgrin check` allows for the delay when it compares the
line with the engine's.

`--des tree` makes the deserializer the same thing the other way round: a
tree of 1:2 cells on divided clocks in place of the shift register that
fills at the bit rate. Each 1:2 cell takes one bit on the falling edge of
its clock, in a latch that is open while the clock is high, and the next on
the rising edge, in a flip-flop; the same rising edge moves the first from
the latch to a flip-flop of its own, so the two leave together. Each stage's
clock is the one before divided by two and changes on its falling edges,
half way between the changes of what the stage takes; the last stage's
outputs are the word. The decision block (`_des`) makes the tree's clock, at
half the bit rate with an edge half a symbol after each decision, and sends
the bits through one tree and their "dubious" tags through another. For
whatever takes the words:

- `rvalid` is the trees' word clock. `rdata` and `rdub` are new on its rising
  edge and stay for a word: take them on its falling edge. (With the shift
  register it is a pulse of one symbol when a word is complete.)
- Bit 0 of a word is the first received, as before, and a word is given
  3W/2 - 2 bits after the edge that took its first bit.
- The testbench checks the words as well as the bits: read on that falling
  edge and strung together, they have to be the stream that was sent.

`--pattern N` gives the IP a generator of a test pattern for its transmitter
(`_pat`): the pseudo-random sequence of 2^N - 1 bits, for N of 7, 9, 11, 15,
23 or 31, made a word at a time, so that it runs at the word rate. It holds
the last bits it made and works out the next word from them, each bit from
the two that the sequence's polynomial names. The sequence is sent inverted
(a bit is the inverse of the sum of the two), so that the flip-flops' reset,
all zeros, is a state it goes through and not the one it would stay in. It
is a block beside the transmitter, not inside it: give it the serializer's
word clock and `tnext`, and its word to `tdata`. `pgrin check --pattern`
runs the link with it in place of the testbench's words, and checks what is
received by the same rule.

With `--lanes N`, or with matcher errors (`--mm-offset`, `--mm-gain`,
`--mm-swing`), the receiver is a module: lanes, and what they share.

| block | kind | what it does |
|---|---|---|
| `<name>_lane` | structural | one lane: its matchers, comparators, `_des` and `_asmp` |
| `<name>_timing` | structural | what the lanes share: `_vcdl`, `_tgen` and `_loop` |
| `<name>_asmp` | analog | a lane's alignment sampler: holds its winning mismatches and adds its share of the two loop currents |
| `<name>_loop` | analog | the two loop capacitors of the module: the delay and gain controls |
| `<name>_mis<k>` | analog | lane k's matcher errors: each integrator's output with the gain error and offset drawn for it |
| `<name>_tdly` | digital | with `--trim-steps`: a lane's skew trim, a delay of the module's clock by the lane's code |
| `<name>_trn` | digital | a lane's trim trainer: moves the window late and early, counts the detector's verdicts, steps the code; holds it when training ends, or with `--track` goes on |
| `<name>_tsmp` | analog | a lane's trim detector: late minus early of the same matcher's mismatch, gathered on a capacitor |
| `<name>_rx` | structural | `N` lanes, their error blocks and one `_timing` |
| `<name>_chan` | analog, testbench | `N` lines in a row, each coupled to the next |
| `<name>_wm` | analog | with `--repair`: a lane's keeper of the least margin of the block going by |
| `<name>_fix` | digital | a lane's repair logic: finds the blocks from their parity, marks the least certain bit, flips it if the parity fails |
| `<name>_nz` | analog, testbench | noise on a lane's line, for runs that give the repair something to do |

`<name>_sync` is then not used: `_asmp` and `_loop` are its two halves. With
`--trim-steps` every lane has its own `_tgen` behind its `_tdly`, its own
`_trn` and `_tsmp`, and `_timing` is the delay line and the loops alone. With
`--track` as well there is no `_timing` and no `_vcdl`: the clock goes to
every lane's `_tdly`, and `_asmp` and `_loop` are of the gain alone. With
`--repair` the receiver is always written as a module (of one lane, if it
has one), `_ser` sends a parity bit after every block, and each lane has a
`_wm` and a `_fix`.

## The receiver's own noise

The BER estimate has the line's noise (`--noise-density`, `--noise-slow`,
`--jitter`) and the channel's own interference. It also has the thermal
noise of the receiver's circuits, which the behavioral blocks do not have. A
matcher's reading is a charge gathered on its integration capacitor over one
symbol, and two things in the circuit make it uncertain, both new every
symbol:

- **The reset.** The capacitor is emptied through a switch, which leaves
  kT/C on it: 455 uV rms on 20 fF (`--c-int`) at 300 K (`--temperature`).
- **The bias currents.** The devices that feed the capacitor carry standing
  current, and its noise is integrated with the signal. They have to be able
  to charge the capacitor through its range V in one integration time T, a
  full-scale current of C V / T, and their noise transconductance goes with
  that current: `--rx-gm` of it for each ampere (20 per volt). Gathered over
  T that comes to 2 x rx_gm x V times the reset noise, whatever C and T are:
  19 times for a range of 0.48 V, 5 times for the 0.12 V of SG13G2.

A decision compares two readings and adds its comparator's noise
(`--cmp-noise`, 0.5 mV rms: assumed when no comparator had been built; the
one built since comes out nearer 1.4 mV, see "The comparators and the
selection" below). The
whole is a voltage at the integrators' outputs, so it counts against the
margin there:

| | at a decision | worst margin | of the noise, worst pattern | margin in sigma, without and with |
|---|---|---|---|---|
| default link, 16 Gb/s, 0.48 V range | 2.9 mV rms | 395 mV | 13% | 53.1, 49.5 |
| SG13G2, 4 Gb/s, 0.12 V range | 1.6 mV rms | 101 mV | 45% | 56.6, 41.9 |

**What it rests on.** `pgrin twin` runs a noise analysis of the SG13G2 twin
(on ngspice, with the PDK's library): the twin integrating, its inputs
equal, its output held. Its noise current is 2.4 pA/sqrt(Hz), flat from
100 MHz up: a noise transconductance of 0.36 mS for a full-scale current of
17 uA, 22 per volt. Gathered over its 187 ps window on its 26 fF that is
0.91 mV rms, and the reset leaves 0.40 mV: 0.99 mV on a reading, where the
model gives that design 1.10 mV. `--rx-gm` 20 is this twin's figure; another
circuit will have another. Below 10 MHz the twin's noise is flicker, 0.17 mV
more counted from 10 kHz; from one symbol to the next that is an offset, and
belongs with the matchers' offsets (`--mm-offset`).

**What it shows.**

- The noise goes as one over the square root of the capacitor, and the
  margin in volts does not change with it (the squarer is scaled with the
  capacitor). A tenth of the capacitor, and with it of the squarer's size
  and current, is 3.2 times the noise.
- At 20 fF it is a small part of the noise on these links. It would take a
  capacitor near 0.1 fF for it to bring the 16 Gb/s advanced-package lane to
  1e-15 (0.3 fF for the standard package at 32 Gb/s), far below what
  offsets, mismatch and the circuit's own capacitance (11 fF in the twin)
  allow. The thermal noise is not what sets a matcher's size.
- A reading that is held is noisier than one that is compared: the hold's
  own 5 fF adds 0.91 mV. On a lane's trim detector that is 2.2 mV rms on
  every reading, twice its scatter from the data on the advanced package at
  16 Gb/s, so a trim wanders further than the noiseless simulations show.

**Not in it.** Flicker noise, the noise of the expected-waveform generators
and of the timing generator's edges, noise that comes in on the receiver's
own supply, and the noise the alignment loops take from their samplers (they
average it over their time constant). `pgrin check` compares simulations
with the engine's figures without this noise, since the simulated blocks
have none.

## Repairing the least certain bit

A receiver that compares two matchers knows more than which of them read
less: it knows by how much. `--repair N` uses that. The transmitter sends,
after every N bits of data (a whole number of words), one more: their
parity. As a block goes by, each lane keeps the place of the bit whose two
matchers read most alike, in a map of the block with one bit set. If the
parity fails at the end of the block, the block is XORed with the map: the
least certain bit is flipped. The line may then carry errors that the data
does not, and the swing can be set for the data's error rate, not the
line's.

In the model, `<name>_wm` holds the least margin so far on a capacitor (a
hold like the alignment samplers') and compares each new margin with it;
`<name>_fix` marks the place, finds where the blocks begin from the parity
itself (every place a block could end is tried at once, and the one that
holds for 8 blocks is taken), and gives each block's data on `fdata` with
`fvalid`. The bits as decided, the parity bits among them, still come out on
`bitv`. The data arrives a block late and at N/(N+1) of the line's rate.

**What it buys.** Call a bit's decision statistic x: positive when the bit
is right, and as large as its margin. One wrong bit is repaired when it is
also the least certain of its block. So a block comes out wrong only when
two of its bits are bad together, x_i + x_j < 0 for some pair, and it then
has two wrong bits. A pair's sum has twice the margin and, for noise that is
new with every bit, only root two times the noise: where the line's error
rate is Q(q), the data's is near (n - 1) Q(1.41 q) for blocks of n. For one
wrong bit in 1e15 that is a margin of 6.0 sigma with blocks of 65, where 7.9
are needed without, and one bit in 1e9 wrong on the line. The engine works
it out pattern by pattern (`peregrine/repair.py`), and counts three things
that take from it:

- **Noise the whole block shares.** Noise that is the same for every bit of
  a block does not average in a pair's sum. It moves each bit by that bit's
  own sensitivity to the line's level, one way for a one and the other for a
  zero, so it cancels between unlike bits and adds between like ones.
  `--repair-common` is the share of the slow noise (`--noise-slow`: supply
  noise, in the UCIe scenario) taken as common to a block. The default is
  all of it, the cautious end; what it is in a real system depends on how
  fast that noise is against a block's 4 ns.
- **The bit after a wrong one.** A lane whose templates know the symbol
  before reads the next bit with the other history's pair of matchers. That
  pair fails when the first bit is wrong and the second, read that way, is
  wrong too (two wrong bits pass the parity) or less sure than the first
  (the wrong one is flipped). The second bit's margin there is nine tenths
  of the right pair's at 16 Gb/s; at 32 Gb/s, with the window at the early
  end of the lane skew, it is two thirds, and then this pair is the one
  that counts. The report gives that margin.
- **The keeper.** The held margin has its capacitor's kT/C and the
  comparator's noise in every comparison: 1 mV rms.

`pgrin gen` then reports both rates, judges the target on the data's, and
does the same for every lane of a module. `pgrin swing` walks the swing down
and gives the least one that meets the target each way. For the UCIe
scenarios below (blocks of 64, target 1e-15, everything else as in "The
scenario"):

| least swing for 1e-15, and the line's energy for a bit of data | no repair | repair, all the slow noise shared by a block | half of it shared | none of it shared |
|---|---|---|---|---|
| advanced package, 16 Gb/s | 52 mV, 0.51 fJ | 52 mV, x1.02 | 48 mV, x0.85 | 39 mV, x0.55 |
| advanced package, 32 Gb/s | 59 mV, 0.66 fJ | 59 mV, x1.02 | 55 mV, x0.85 | 48 mV, x0.66 |
| standard package, 16 Gb/s | 96 mV, 8.3 fJ | 96 mV, x1.02 | 84 mV, x0.78 | 71 mV, x0.55 |
| standard package, 32 Gb/s | 100 mV, 6.9 fJ | 92 mV, x0.85 | 81 mV, x0.66 | 68 mV, x0.47 |

(Swings in steps of 4.4%; the energies count the parity bit, which is the
2% where the repair buys nothing.) At 16 Gb/s the supply noise is most of
the noise at such a swing, so the answer turns on how much of it a block
shares: nothing saved if all of it, nearly half the line's energy if none.
At 32 Gb/s on the standard package jitter and the line's own noise count
for more, and the repair is worth 15% of the energy even at the cautious
end. With none of the slow noise shared the line there has a wrong bit in
3e9 where the data has one in 1e15.

These are the line's energy only, and the swing is taken down with nothing
else changed. They are with the alignment where it locks (see below), and
without matcher offsets, which do not shrink with the swing.

**How it was checked.**

- *The rule.* Blocks played out bit by bit (random patterns of unlike
  margin, noise new for each bit and noise shared by the block, the least
  certain bit flipped when the parity fails) against the rule: the rule has
  1.06 to 1.2 times what is counted where the noise is new for each bit, and
  1.8 times where half of it is shared (it counts pairs as if no two failed
  together, which with shared noise they do). Against a sum over every pair
  of the UCIe scenarios' patterns, the few patterns the engine lets stand
  for the rest give 1.0 to 1.4 times as much. All of that is on the safe
  side.
- *The logic.* The generated `_ser` and `_fix` run on their own (Icarus
  Verilog) with planted errors and margins: 300 blocks, each compared with
  the rule, for one wrong bit that is the least sure (repaired), one that is
  not (the wrong bit flipped: two wrong), two wrong bits (the parity holds),
  a wrong parity bit, and three. A bit dropped on the way loses the blocks
  after 8 of them and they are found again 9 later.
- *The model.* On vamos a lane finds its blocks and gives its data with none
  wrong. The behavioral blocks have no noise, so the testbench has a noise
  source on each line (`pgrin check --noise`): a new level every symbol, the
  sum of 16 coin tosses. For that noise the engine gives the two counts
  exactly, pattern by pattern. Three lanes, 17,088 bits of data each run,
  0.4 V swing, blocks of 16:

  | noise on each line | wrong as decided | the engine has | wrong after repair | the engine has | blocks repaired |
  |---|---|---|---|---|---|
  | 62.5 mV rms | 20 | 20.1 | 6 | 2.2 | 20 |
  | 68.8 mV rms | 37 | 35.7 | 14 | 12.9 | 33 |

  Noise large enough to make errors in a few thousand bits is a sixth of the
  swing, and the repair is worth less there than at the rates a link runs
  at: that is the rule, not a fault of the model.

**What the simulation showed besides.** With that much noise on the line the
shared alignment loops do not stay put. At 31 mV rms, where no bit was
wrong, the delay control wandered over 3.3% of a symbol and its average sat
2.6% early; at 47 mV, 8% and 6.4%; at 62 mV the loops walked off, the errors
they caused feeding them. A loop time constant of 150 symbols is too fast
for a link that runs this near its noise. The runs above therefore hold the
loops where they start (`--noise` does), and the engine's figures, here and
from `pgrin swing`, take the alignment to sit where it locks. What the
line's noise does to the loops is not modelled.

**Not in it.** Errors that come in bursts (a pair of them passes the
parity). The keeper's own offsets, between its two pairs of matchers and
between a positive and a negative difference. Finding the blocks during
training, and telling the far end that they are lost: the logic finds them
from the parity of running data alone. A transistor keeper.

## From a requirement to a connection

A link is usually specified from the line upward: an error rate for the
line, one in 10^15 or less, with everything above taking the line for
right. That figure is what sets the swing a rate needs and the rate a
channel carries, and nearly all of it is margin against errors that could
be put right for far less. `pgrin net` starts from the other end: so much
data a second, no more than one bit in so many of it delivered wrong, a
share of assembled parts that must work. The line's own error rate is then
something to choose, like the rate and the swing, and so is the size of
the circuits that read it: power comes down until the errors that are put
right begin to climb.

```sh
./pgrin net --throughput 256G --channel organic --length 50m --lane-defect 1e-3 --parts 0.9999
./pgrin net --throughput 32G --process sg13g2 --length 2m --lane-defect 1e-3 --parts 0.9999
./pgrin net --throughput 32G --process sg13g2 --length 2m --lane-defect 1e-3 --parts 0.9999 -o myconn
```

It walks the line rates the process makes, four to the octave, and works a
lane out three ways:

- **a line right by itself**: nothing repaired, nothing sent again;
- **the repair alone**: a parity bit a block, and the block's least certain
  bit turned over when it fails ("Repairing the least certain bit");
- **the repair and frames**: the repaired blocks go in frames, each with a
  header and a check (a CRC). A row is a frame on every lane that carries
  data, under one number. A row with a frame that fails its check is not
  delivered: the receiving end asks for it again, and the sending end,
  which keeps the last few rows, goes back to it on every lane. What is
  delivered wrong is only what the check does not see.

A lane's rate of data is its line rate less the parity bits, the header
and the check, and less what is sent twice. The lanes follow from the
requirement; of the three ways it takes the one with the fewest lanes and
then the least power, at the least swing that still delivers, with no more
than one row in a hundred sent again (`--most-again`). With `-o` it writes
the connection it took, as `pgrin gen` would, with a swing a third above
the plan's that the connection turns down itself ("The swing, turned down
by the connection"); `--fixed-swing` writes it at the plan's swing.

**Lanes to spare.** A lane that does not work after assembly is a part
lost unless another stands in for it. Given each lane's chance of not
working (`--lane-defect`) and the share of parts that must have the lanes
they need (`--parts`), it adds the fewest lanes that give it. The frames'
logic finds the lanes that work and puts the data on them.

**The size of the circuits.** Where a process has a lane's power measured
(SG13G2: 9.7 mW at 4 Gb/s from the layouts, 2.14 mW of it the four
integrators), the integrators are made smaller as well as the swing less:
an integrator a k-th the size is as fast, takes a k-th, and adds k times
the noise power, which the engine has in the integration capacitor. Sizes
to an eighth are tried and what takes the least power is taken. That is
the kT/C rule and not a measurement: no circuit has been made at those
sizes. The comparators' block is left as it is, because what part of its
power is the comparators' own has not been measured.

On 50 mm of the organic channel, for 256 Gb/s of data with one bit in
10^15 wrong at the most, and no process to limit the rate:

| | lanes | line rate | swing | the line's own error rate | rows again | the lines take |
|---|---|---|---|---|---|---|
| a line right by itself | 10 | 26.9 Gb/s | 319 mV | 9.7e-16 | | 24.1 mW |
| the repair alone | 9 | 32 Gb/s | 310 mV | 2.8e-11 | | 24.0 mW |
| the repair and frames | 7 | 45.3 Gb/s | 190 mV | 1.4e-05 | 1 in 100 | 9.6 mW |

Seven lanes for ten, on a line that is wrong fourteen thousand million
times as often, for two fifths of the lines' power. With one lane in a
thousand not working, one lane more (8 in all) has 99.997% of parts with
their seven; none to spare, 99.3%. On 150 mm it is twelve lanes at 22.6
Gb/s with the line right by itself, ten with the repair alone and seven
with the repair and frames, at 45.3 Gb/s on 284 mV. There lanes are what
it saves and not power: the seven lines take 55.9 mW where the twelve took
38.2, since a line that long wants its swing at twice the rate.

Where the channel is not what limits, it buys less. On IHP SG13G2 a gate's
delay holds a lane to 5.2 Gb/s, and 2 mm of interposer is right by itself
there with margin to give away: 32 Gb/s is seven lanes any of the three
ways. Frames take the swing from 55 mV to 30 mV and the lines from 13.9 uW
to 4.1 uW, but the lanes' circuits are nearly all of the power, and those
come down the same any way: the integrators' noise is little of what
there is on this line, so they go to the smallest size tried (2.5 fF for
20), and seven lanes take 70.4 mW where at full size they took 87.5. The
repair alone gets nothing there: the engine has the slow noise the same
for all the bits of a block, which a parity cannot average.

### The frames

`--frame` (repair blocks to a frame) puts the frames in what is generated,
with `--crc`, `--window`, `--spares`, `--again` and `--power`; `pgrin net
-o` sets them from its plan. A frame's bits, in the order they go: the
payload; a header (the row's number, the number of the row this end waits
for, a flag that it wants that row again, whether this end's receiver has
found the frames on this lane, whether the lane carries data, the state
of the connection, the swing this end asks of the other end's drivers);
and the check. For 16 blocks of 64 bits, a check of 64 and a swing of 15
steps that is 943 bits of payload in 1040 on the line.

- **Scrambled.** The payload and the header are XORed with the bits sent
  39 and 58 before them, so that the line has no long runs and no two
  frames are alike on it whatever the data is: the repair finds its blocks
  by their parity, which frames that repeat would let it find in the
  wrong place. The check is of the bits as sent, so a wrong bit on the
  line is one wrong bit to it; a frame after a wrong one may be
  unscrambled with wrong bits and is not taken (its row is sent again in
  any case).
- **The check.** CRCs of 16, 24, 32 or 64 bits, the fewest that meet the
  requirement. How many wrong bits each is sure of is found by search and
  not taken from a table: 4 for the 16-bit one, 6 for the others on frames
  to 2048 bits (the 24-bit one passes two wrong bits on a frame of 4096).
  What it is not sure of is reckoned the careful way. The slow noise is
  taken as the same for all the bits of a block, so a block the repair
  gets wrong may have any number of wrong bits: a check as long as a
  block's data is sure of every frame with one such block, a shorter one
  of none, and of what a check is not sure of one pattern in 2^(bits - 1)
  is taken to pass. That is why the plans above take 64 bits. With
  `--repair-common 0` (noise new for every bit, wrong bits two to a
  block) the count is by wrong bits, and the SG13G2 plan takes 24.
- **Sent again.** The sending end keeps the last six rows (for a window
  of four). The other end's frames carry the number of the row it waits
  for and whether it wants it again; on that the rows go again from it on,
  on every lane, and no such word is heard for the next three rows, which
  were on their way. All lanes going back together costs rows on the
  lanes that were right, and wants no store at the receiving end for rows
  that arrive out of turn. `--window` must cover the rows on their way
  for the line's delay and the frame's length, and the generator refuses
  one that does not.
- **The lanes.** A lane is a line each way: the word that a row is wanted
  again rides in the other direction's frames. A lane works when this end
  has found its frames and the other end says the same. In training both
  ends send frames with no data; when the lanes that work have been the
  same for ten rows and are enough, the first of them carry the data and
  the rest are to spare. If a lane stops working later, both ends go back
  to training and choose again; the rows' numbers and the rows kept go on
  through that, and nothing is lost.

The blocks: `<name>_ftx` (a lane's frames, to its serializer), `<name>_frx`
(the frames found in what the repair gives, and checked), `<name>_conn`
(one end: the rows it sends and keeps, the rows it takes, which lanes
carry them). Two testbenches come with them. `<name>_net_tb` is two ends
and their lanes in logic alone, with the IP's serializers and repair logic
and a stand-in for a line and its matchers that turns bits over at a rate
that is set (`vamos/run_frames.sh`, on Icarus Verilog). `<name>_conn_tb`
sends one end's frames through the model's lanes, with the testbench's
noise on the lines, and the other end's back in logic
(`vamos/run_conn.sh`, on vamos).

In logic, three lanes of which one is to spare, frames of four blocks,
each end's stream checked at the other row for row:

| | what came of it |
|---|---|
| lines that are right | every row sent is a new one; no bit delivered wrong |
| one bit in 1000 wrong on every line, 3000 rows each way | no bit delivered wrong. A block in sixteen is repaired (5.6% to 6.2% of them, lane by lane), a frame in 50 to 80 arrives wrong; the ends went back 48 and 54 times, four rows each time; 94.0% and 93.3% of the rows sent were new, where 94.3% and 93.6% are reckoned from how often they went back |
| one bit in 10 000 wrong, half of them not known to the matchers for unsure (the repair then turns another bit over) | no bit delivered wrong: the check has them |
| a lane dead one way from the start | the other two carry the data, at both ends |
| two lanes dead | the connection does not come up, and says so |
| a lane dies during the run, with wrong bits on the lines as well | both ends choose again, the spare takes its place, no row lost or delivered twice |
| the ends' clocks 160 parts in a million apart, their frames anywhere against one another | no bit delivered wrong; three or four rows go again each time, by where the frames fall |
| a tree serializer; words of 16; no history; checks of 16 and 64 bits; blocks of 8 bits; a window of six; six lanes with two to spare | all the same |

Through the model's lanes (`<name>_conn_tb`, two lanes at 4 Gb/s, frames
of four blocks): end a's frames go through the lanes' transmitters, the
channel and the receiver with its repair, and end b's come back in logic.
With no noise on the lines both ends come up, each takes 20 rows of the
other's and no bit is wrong, 10 500 symbols a lane. With the testbench's
noise on the lines to end b, where the repair and the sending again have
work to do:

| noise on a line, rms | rows end b was to take | frames not taken | blocks the repair put right | times end a went back | rows that were new, of those sent | bits delivered wrong |
|---|---|---|---|---|---|---|
| 50 mV | 200 | 14 of 432 | 26 of 1728 | 5 | 196 of 216 (91%) | 0 |
| 56 mV | 100 | 49 of 323 | 85 of 1288 | 17, and the lanes were chosen again once | 96 of 164 (59%) | 0 |
| 62.5 mV | 20 | 58 of 122 | 85 of 488 | 13, and the lanes were chosen again twice | 16 of 68 (24%) | 0 |

A frame not taken is one whose check fails or the one after it. At 50 mV
each going back cost four rows, the window, and the share of rows that
were new is what (1 - P) / (1 + 3 P) gives for five rows in 216 (91.4%).
The two higher levels are far past where a connection would be planned,
with a seventh and a half of the frames lost: nothing wrong is delivered
there either, and the rows are few because the lanes are chosen again as
well. The noise is a coarse one (a count that is new every symbol and
held for it, 16 coin tosses), so these runs try the frames on the model's
lanes; they do not check the engine's reckoning of error rates.

A run of it keeps no analog waveform (vamos's `--vamos-no-analog-waves`,
which `run_conn.sh` gives): vamos otherwise keeps every net between the
logic and the circuit, about a gigabyte for a microsecond of the link
(15 rows of these frames). `PGRIN_WAVES=1` keeps them. The 200 rows are
15.6 us of the link and took 21 minutes.

### The swing, turned down by the connection

Power can come down until the errors that are put right begin to climb,
and the connection can find that place itself: each lane's repair says
when it has turned a bit over, and the connection counts those. With
`--power` (steps, 15 say) each end asks a swing of the other end's
drivers, as a code in its frames' headers: the highest is the swing as
designed, each code down the same ratio less (3.3% for 15 steps), the
lowest 0.6 of it, which the gain of the expected waveforms follows. The
driver block takes the code (`<name>_drv`), through the transmitter.

What an end goes by is the blocks repaired on the lanes that carry data,
counted over so many rows (each lane's frames say how many of their blocks
were repaired: `nfix` of `<name>_frx`). The count that is too many follows
from the requirement. A lane may be wrong as often as still delivers the
error rate asked for with no more rows sent again than may be (`--again`),
and a lane that bad has a known share of its blocks repaired: a block
comes out wrong when two of its bits are bad together, which is far rarer
than one, so by the rule for noise that is new for every bit the share
repaired follows from the share that come out wrong. More blocks repaired
than that, and the end asks one code more; fewer than a quarter of it, one
code less. The rows it could not take are counted beside them: more than
may be sent again, and it asks two codes more, and it asks for less only
while those are under a quarter too. If it loses a lane's frames
altogether, two more at once. The first four rows after a change are not
counted. For two lanes that carry data and frames of four blocks of 64
bits:

| the requirement | what holds the lanes | blocks repaired on a lane as wrong as it may be | rows counted over | repairs that are too many | too few |
|---|---|---|---|---|---|
| 1e-15 delivered, a check of 32 bits (as given) | the error rate to deliver: a row is lost three times in 100 000 | 0.094% | 4096 | 31 | 7 |
| the same with a check of 64 bits, or 1e-12 delivered | the rows sent again: one in a hundred | 1.9% | 1024 | 156 | 39 |
| one row in ten sent again, a check of 64 bits | the rows sent again | 6.1% | 1024 | 503 | 125 |
| 1e-18 delivered, a check of 32 bits | the error rate to deliver | 0.0028% | 131 072 | 29 | 5 |

The rows counted over are 1024 or as many more as it takes for the
repairs that are too many to be 16 at the least (`frames.gauge`).

The repairs are the better gauge on two counts. They can be counted where
rows cannot: with the requirement as given a row is lost too seldom to be
seen in any window, because what holds the lanes is what a check of 32
bits lets through. A connection that goes by the rows alone, as it did
before 0.28, takes the swing down to where one row in a hundred is lost,
and there the engine reckons 3.6e-13 of what is delivered wrong where
1e-15 was asked for. And they are many: where one row in a hundred is
lost, sixteen blocks are repaired for each, so the count is steadier and
the code comes to rest where the rows alone leave it going round.

In logic, the stand-in for a line has twice the wrong bits for each code
down (a 3.3% step in swing is about that, near four sigma), and a block
comes out wrong when two of its bits are. Two lanes, frames of four
blocks with a check of 64 bits, one bit in a million wrong at the full
swing, 5000 rows each way, counted over 128 rows (1024 blocks: more than
20 repaired are too many and fewer than 5 too few, which is what the
generator's counts for 1024 rows come to; a row lost and the code does
not come down, two and it goes up two):

| what it goes by | the code | blocks repaired | rows lost |
|---|---|---|---|
| lines that are right | down a step a window to 0, and stays | none | none |
| the rows alone (the repairs' counts set out of reach) | down a step a window to 5, then round 5, 7, 6, and at times to 4 | 3.4% of them; 6.2% at code 5, 12% at code 4 | 48 and 29 of 5200 sent, nearly all of them at codes 5 and 4; 96% and 98% of the rows sent were new |
| the repairs | down to 8 in seven windows; one direction stays there, the other goes between 8 and 7 | 0.8% of them; 0.7% to 0.9% at code 8, 1.7% at code 7 | none and 1 of 5000 sent |

No bit was delivered wrong in any of them. And with the counts as they
are generated for the requirement as given (4096 rows, 31 repairs too
many and 7 too few), one bit in ten million wrong at the full swing: the
code comes down a step a window to 8 (one direction waits a window at 10),
where 0.08% of the blocks are repaired (26 a window), stays there six
windows in one direction and four in the other, goes to 9 when a window
has more than 31, and stays for the rest (0.035% repaired). No row was
lost in 70 000 each way.

That is the logic of it. Through the model's lanes the swing is the
driver's (two lanes at 4 Gb/s, frames of four blocks; end b asks the swing
of end a's drivers, whose frames go through the model). With no noise on
the lines and the rows counted over two, so that it moves in a short run,
the code comes down a step every six rows, from 15 to 5 in 57 rows, the
swing with it from 400 mV to 285 mV; both ends stay up and no bit is
delivered wrong. The gain of the expected waveforms follows it: at every
code from 14 to 6 the receiver's gain control comes to within 0.1% of
where the swing's ratio puts it, in about 100 ns (400 symbols) from the
step. A step pulls the timing by 1.1% of a symbol, and it is back in
200 ns.

With the testbench's noise on the lines to end b, counted over 64 rows
(512 blocks), one run for each noise. First by the rows alone, as it was
in 0.27 (none that it could not take and end b asks one code less, two or
more and it asks two more):

| noise on a line, rms | rows end b took | the code end b asks | the swing there | rows end b could not take, of those sent | rows that were new, of those sent | blocks the repair put right | bits delivered wrong |
|---|---|---|---|---|---|---|---|
| 50 mV | 500 | 15, 14, 15, 14: it stays at the top | 400 and 387 mV | 10 of 536 (1.9%) | 93% | 45 of 4288 | 0 |
| 44 mV | 1000 | down to 10 in five windows, then 12, 11, 10 twice round and 12 again | 361 to 337 mV | 10 of 1036 (1.0%) | 96% | 76 of 8288 | 0 |
| 37.5 mV | 1500 | down to 6 in nine windows, where the first row is lost; then 5, 4 (five windows), 3 (three), 2, and up again to 4 and 6 | 294 to 257 mV | 16 of 1572 (1.0%) | 95% | 153 of 12 576 | 0 |
| 31 mV | 1500 | down to 0 in fifteen windows; 0 for six windows, then 2 and 1 | 240 to 257 mV | 5 of 1516 (0.3%) | 99% | 38 of 12 128 | 0 |

Whatever the noise, it comes to rest where the swing is seven to eight
times the noise's rms. Rows begin to be lost at eight times: 5 of 401 at
50 mV and the full swing, 2 of 340 at 44 mV and code 11, 2 of 219 at
37.5 mV and code 6, 1 of 95 at 31 mV and code 1. A code or two under
that, between one and four in a hundred are. With 31 mV, where 50 mV is
what the swing as designed stands, the connection has the line at 0.6 of
the swing, which is as far as the driver goes: 36% of the line's energy.

The repair has work to do before rows are lost. The testbench says each
change of the code with its counts so far (`PGRIN net swing end=a code=...
sent=... lost=... blocks=... repairs=...`), so what came of a code is the
difference between two of those lines. With 44 mV on the lines:

| code | swing | blocks the repair put right | rows end b could not take |
|---|---|---|---|
| 15 and 14 | 400 and 387 mV | 1 of 1032 | 0 of 129 |
| 13 | 374 mV | 6 of 544 | 0 of 68 |
| 12 | 361 mV | 8 of 1816 | 0 of 227 |
| 11 | 349 mV | 31 of 2720 | 2 of 340 |
| 10 | 337 mV | 30 of 2176 | 8 of 272 |

The blocks repaired are five to ten times the rows lost and begin two
codes sooner (at 37.5 mV as well: code 8 and code 6).

Then by the repairs, the same noise and the same rows, with the counts the
generator gives where it is the rows sent again that hold the lanes (these
lanes with a check of 64 bits; brought to 64 rows that is more than 10
blocks repaired of the 512 and end b asks a code more, fewer than 2 and no
row lost and it asks one less; two rows lost and it asks two more, as
before):

| noise on a line, rms | the code end b asks | rows end b could not take, of those sent | by the rows alone | rows that were new, of those sent | blocks the repair put right | bits delivered wrong |
|---|---|---|---|---|---|---|
| 50 mV | 15, two windows at 14, and 15 again | 6 of 520 (1.2%) | 10 of 536 | 95% | 49 of 4160 | 0 |
| 44 mV | down to 11 in five windows, then 13, 12 (five windows), 11, 10 and 12 | 7 of 1024 (0.7%) | 10 of 1036 | 97% | 36 of 8192 | 0 |
| 37.5 mV | down to 7 in nine windows, then 9, 8, 7, 6, 5 (four windows) and 7 | 10 of 1536 (0.7%) | 16 of 1572 | 97% | 66 of 12 288 | 0 |
| 31 mV | down a code a window to 0, and there for the last seven windows | 1 of 1500 (0.07%) | 5 of 1516 | 99.7% | 26 of 12 000 | 0 |

It loses fewer rows at every noise, and at 37.5 mV it stays higher: 5 is
the lowest code it asks, where the rows alone took it to 2. At 31 mV it
holds the lowest swing the driver has with 0.6% of the blocks repaired and
one row lost in 487. But a window of 64 rows leaves it small numbers to
go by, ten repairs and two, and at 44 and 37.5 mV it still moves over
four or five codes: what sends it up there is two rows lost in a window,
not the repairs. Counted over the 1024 rows it is generated with, the
numbers are 156 and 39; that has been run in logic (above), not through
the model.

What these runs are. The noise is a coarse one (a count that is new every
symbol, 16 coin tosses), so a line's wrong bits rise in jumps as the swing
comes down, seventeen times at the one where rows begin to be lost, and
the place is sharper than Gaussian noise would leave it. The rows are
counted over 64; over the 1024 or 4096 a connection is generated with it
has not been run through the model (a window of 1024 is 67 us of the
link, over an hour of simulation). Each level was run once for each way
of counting, and the two sets differ in more than that: those by the rows
alone were made with 0.27's logic and frames with a check of 32 bits,
those by the repairs with 0.28's and a check of 64. The lanes, the noise
and the rows asked for are the same. The counts by code include rows lost
in the four rows after a change, while the gain settles, which the
connection leaves out of its own count. The noise is on the lines of one
direction: the other direction's lines are the stand-in with no wrong
bits, and its code goes down to 0. And the count of repairs that is too
many is by the rule for noise that is new for every bit, with all bits of
one margin: it is not the engine's own figure for these lanes.

What this is and is not. The plans are the engine's figures for a lane
alone, and arithmetic on them. What the frames' logic takes in area and
power is not counted in them; for one connection it has been measured
("The frames' logic as hardware"), and there it is from a half of what
the lanes themselves take, with words of 32 bits, to three quarters with
words of 8. The two
directions carry the same amount: there is no way yet to say that an end
has nothing to send. The connection turns the drivers' swing down and
nothing else: the receiver's currents and the integrators' size are set
once, by the plan, and the driver's transistor twin has no code for its
swing. A low swing leaves the timing and gain loops less to go by, and
what the line's noise does to them is not in the plans' figures.

### The frames' logic as hardware

The three blocks that make a lane's frames, find them, and keep an end's
rows (`<name>_ftx`, `<name>_frx`, `<name>_conn`) are written as hardware:
every register with its width and a reset (`rstb`), a frame made a word at
a time and checked a block at a time, the check a tree of XORs for each of
its bits, the rows kept for sending again as so many registers. `pgrin
frames DIR` puts them on the IHP SG13G2 standard cells and says what they
take:

- yosys synthesises each, with the registers that are written only now
  and then behind the library's clock gate, and those of a clock's
  falling edge on that clock inverted once (the library's flip-flops and
  its gate take the rising edge);
- OpenROAD places it at 40% of the rows, buffers its long and heavy nets
  and repairs the paths that are too slow. The clocks' trees are built
  in it by `pgrin frames` itself: a clock net with more than eight loads
  gets a buffer for every eight that lie together, and those a buffer for
  every eight, until what drives the net has eight or fewer. It is timed
  with the clocks as the trees bring them and wires estimated from the
  placement, at 1.2 V and 25 C and at 1.08 V and 125 C. Nothing is
  routed;
- the placed netlists are run in the IP's own frames' testbench in place of
  the blocks as written (Icarus Verilog, the PDK's models of the cells),
  and must say the same, line for line;
- OpenROAD gives the power of the placed blocks with the switching of that
  run.

For the connection of the runs above (two lanes at 4 Gb/s, frames of four
blocks of 64 with a check of 32 bits, the swing turned down), with words
of 8, 16 and 32 bits. Six rows are kept, and seven with words of 32: the
serializer then holds 96 bits of a frame's 260, five rows are on their way
when one is asked for again, and the connection has to be given `--window
5`.

| | words of 8 bits | 16 | 32 |
|---|---|---|---|
| `_ftx`, one a lane: cells, flip-flops | 927, 321 | 1111, 320 | 1366, 319 |
| `_frx`, one a lane | 1648, 527 | 1648, 527 | 1648, 527 |
| `_conn`, one an end | 6917, 3445 | 6991, 3444 | 7458, 3857 |
| cells in the clocks' trees: `_ftx`, `_frx`, `_conn` | 46, 75, 489 | 45, 75, 489 | 46, 75, 548 |
| cells' area placed: `_ftx`, `_frx`, `_conn` | 23 999, 42 419, 215 758 um2 | 26 664, 42 419, 216 157 | 30 828, 42 419, 239 804 |
| an end of two lanes | 0.349 mm2 | 0.354 mm2 | 0.386 mm2 |

The time each clock has, and the least it could be given as placed, at
1.2 V and 25 C and at 1.08 V and 125 C:

| | words of 8 bits | 16 | 32 |
|---|---|---|---|
| `_ftx`, a word's time | 2 ns: 1.98, 2.10 | 4 ns: 1.85, 2.91 | 8 ns: 1.97, 3.08 |
| `_frx`, a block's | 16.25 ns: 3.29, 5.15 | the same | the same |
| `_conn` sending, a frame's | 65 ns: 6.42, 10.03 | 65 ns: 6.60, 10.30 | 65 ns: 6.85, 10.69 |
| `_conn` receiving, a word's | 2 ns: 1.92, 2.56 | 4 ns: 1.90, 3.03 | 8 ns: 1.90, 3.01 |

The power at 1.2 V and 25 C, with its three parts (the flip-flops, the
gates between them, the clocks' cells):

| | words of 8 bits | 16 | 32 |
|---|---|---|---|
| `_ftx`, one a lane | 4.67 mW (2.92, 1.08, 0.67) | 3.15 mW (1.80, 0.91, 0.44) | 2.27 mW (1.21, 0.72, 0.33) |
| `_frx`, one a lane | 1.62 mW (0.95, 0.48, 0.19) | the same | the same |
| `_conn`, one an end | 2.14 mW (1.51, 0.21, 0.42) | 1.80 mW (1.29, 0.20, 0.31) | 1.66 mW (1.21, 0.20, 0.25) |
| an end of two lanes | 14.7 mW | 11.3 mW | 9.4 mW |
| a lane | 7.4 mW | 5.7 mW | 4.7 mW |
| each bit on the lines | 1.8 pJ | 1.4 pJ | 1.2 pJ |

At each word the placed netlists said what the blocks as written say over
100 rows each way with wrong bits on the lines. The connection's block is
also run alone, with rows a clock apart, a lane lost while it counts and
rows that time out, which two ends' frames never do to it: what it counts
for the swing is then held against the rule applied all at once, and the
rows it takes against the rows sent in turn (20 000 rows, four ways). And
a frame's maker is run alone, its words held against the frame as
`frames.py` has it, bit for bit (frames whose check begins on a word and
inside one, and a frame of two words). The blocks as they were in 0.29,
with words of 8 bits, carried the connection through the model's lanes on
vamos (40 rows with noise on the lines, nothing delivered wrong); that
has not been run again with the connection's block and the frame's maker
as they are now, which are the same at their ports and said the same in
the frames' testbench, line for line.

What that says:

- **Words of 16 bits meet their clock at both corners, and words of 8 at
  one.** A frame's maker needs 1.85 to 1.98 ns at 1.2 V and 25 C and
  2.10 to 3.08 at 1.08 V and 125 C, and the connection's receiving half
  1.90 to 1.92 and 2.56 to 3.03, whatever the word. Against the 4 ns of
  16-bit words and the 8 of 32 that is met at both corners with 0.97 ns
  or more to spare.
  Against the 2 ns of 8-bit words it is met at 1.2 V and 25 C, in a
  frame's maker with 0.02 ns over, and missed at 1.08 V and 125 C, by
  0.10 ns in a frame's maker and 0.56 in the receiving half. And the
  power goes with the word's clock: an end takes 14.7, 11.3 and 9.4 mW.
- **A frame's maker has the scrambling and the check in a word's clock,
  and little else.** It had all of it in one: which word it is, that
  word's bits picked from the payload held (or from the payload as it
  comes, for a frame's first), scrambled, taken into the check, and at
  the end the check itself: 2.4 to 3.6 ns at 1.2 V and 25 C and 3.9 to
  5.5 at 1.08 V and 125 C. Now a word's bits are picked while the word
  before it is made, and the check takes each word in when the next is
  made, from the output's own register. What it sends, and when it takes
  the payload, are what they were, bit for bit. The first two words of a
  frame are of the payload as it comes and are not held, and the rest is
  loaded once a frame where it was clocked with every word (208 of the
  block's 321 flip-flops with words of 8 bits, behind a clock gate of
  their own): the block is a fifth smaller with words of 8 bits and a
  twelfth with words of 16, and with the clocks' trees as they were then
  built it took 5.98, 5.29 and 3.39 mW where it had taken 11.00, 6.03 and
  3.69.
- **The receiving half's work is over three clocks.** It was in one: a
  row's arrival seen, its headers read and the counts for the swing kept,
  some thirty cells in a row, 3.2 to 4.1 ns at 1.2 V and 25 C and 5.0 to
  6.5 at 1.08 V and 125 C, the same at every word. Now a row is looked at
  in one clock, counted in the next, and the counts weighed in the one
  after when a window of rows is full. Whether the row is taken, the
  number waited for and the nak are the other end's to wait for, and they
  are out in the clock they were: no more rows are on their way than
  before, and the window is what it was. A lane's loss goes the same way
  a clock behind, so that what is counted, and from where, is what it
  would be all at once. The two counts are no wider than what they are
  held against (6 bits each here, where they were 13 and 16: neither goes
  on once it is past what is too many), and more of the block is behind
  clock gates, 17 where there were 13: with the trees as they were then
  built it took 4.74, 3.37 and 2.74 mW where it had taken 5.50, 3.76 and
  2.88. What is longest now is the row's own
  clock: its arrival seen, the number waited for held against each lane's
  header, and the clock let through to the registers that take it, a
  dozen cells.
- **It is a half to three quarters of what the lane takes.** What exists
  of a lane as layouts takes 9.7 mW at this rate, 2.4 pJ a bit ("The
  comparators and the selection"), and the line itself 20 fJ a bit. The
  frames' logic takes 7.4, 5.7 and 4.7 mW a lane. Turning the swing down
  to 0.6 saves 13 fJ a bit on the line: a ninetieth of what the logic
  that does it takes at the best. On this process, at this rate, the
  power to be had is in the lanes' circuits and in this logic, not on the
  line.
- **It is the registers.** With words of 8 bits the flip-flops take
  9.3 mW of an end's 14.7, the gates between them 3.3 and the clocks'
  cells 2.1; with words of 32, 5.5, 2.6 and 1.3 of 9.4. Of the connection's 3445
  flip-flops 2484 are the six rows kept, and the rest nearly all a row
  going out and a row coming in; a flip-flop of this library is 49 um2 and
  takes 21 to 32 fJ for each clock it is given and does nothing with. The
  area goes with the length of a frame times the rows kept: frames of
  sixteen blocks would be four times this, and the seventh row that words
  of 32 bits ask for is 412 flip-flops and a ninth more area in the
  connection.
- **The finder of frames is the same at every word,** 1.6 mW a lane: it
  takes the lane's bits a block at a time whatever the word is. It and
  the connection's sending half have time to spare at both corners. It
  is written on its clock's falling edge, for which the library has no
  flip-flop and no gate. The synthesis gave each of its 527 flip-flops an
  inverter of its own on the clock and put none of them behind a gate,
  and the block took 3.5 mW. Now the clock is inverted once, and the last
  good frame (224 flip-flops), the frame's blocks (192) and what every
  block changes (90) are each behind a gate: 1648 cells where there were
  2911, over a quarter less area placed, and less than half the power.
- **The clocks' trees are built here, and take a quarter to a sixth of
  what they did.** They were OpenROAD's tree builder's (TritonCTS), with
  the library's largest buffers, and took more than they served: 17 of
  those buffers for the 112 flip-flops on the word clock of a frame's
  maker and 49 for the 127 of 16-bit words, where it halves the
  flip-flops until a buffer has fewer than eight; and on the
  connection's word clock 23 of them, 2.3 mW of the block's 4.7, ten of
  them in chains whose only work was to make the clock as late at the
  flip-flops behind no gate, and behind the small gates, as it is behind
  the large ones, at the word's rate. Given small buffers
  it made deeper trees, and the row's path, which ends at a gate, grew
  by a tenth of a nanosecond. The trees are now as said above: the
  library's `buf_2` at the registers and `buf_4` above, eight loads to
  each, which is the most the library lets a cell drive, and nothing
  to bring one net level with another. The word clock of a frame's maker
  has 16, 18 and 23 buffers for its 112, 127 and 158 flip-flops. An
  end's clocks' cells take 2.1, 1.6 and 1.3 mW where they took 9.1, 9.1
  and 6.3 (the finder's inverters among them). The word's paths are
  within 0.05 ns of what they were at 1.2 V and 25 C and within 0.11 at
  1.08 V and 125 C; the frame's, which have 65 ns, are 0.2 to 0.4 ns
  longer.

Against 0.29 to 0.29.3. The blocks are as they were written: the finder
of frames in 0.29, the connection's block in 0.29.2, a frame's maker in
0.29.3. What is new in 0.29.4 is how `pgrin frames` puts them on the
cells: the clocks' trees, and the finder's clock inverted once with its
registers behind gates. An end was 34.5, 22.8 and 17.3 mW in 0.29.1,
33.8, 22.4 and 17.1 in 0.29.2 and 23.7, 21.0 and 16.5 in 0.29.3, all
with the trees as TritonCTS built them. What `pgrin frames` says of the
blocks was put right in 0.29.1:
0.29 gave 6.45, 3.86 and 4.03 mW for them with words of 8 bits, 24.6 mW
an end, and that was wrong three ways, which the runs at 16 and 32 bits
showed (the flip-flops of a frame's maker came to 4.55, 4.06 and 3.19 mW
for a clock at a half, a quarter and an eighth of a gigahertz).

- There were no clock trees, so a clock gate drove the three hundred
  registers behind it by itself, with edges of 3 to 4 ns. OpenROAD's power
  takes a flip-flop's energy at the edge it is given, which is more for a
  slow one, and allows a net no more edges than such slopes have room
  for: 0.33 in a nanosecond here, where the gated clock of the 8-bit
  words has 0.98. The two errors went opposite ways, and with words of 8
  bits nearly cancelled.
- The library gives the energy of a pin's edge for each state of the
  cell's other pins, and once more as a default for the states it does
  not name. OpenROAD's timing engine adds the default to every state's
  where the pin is an input, so a flip-flop's clock, whose states are all
  named, is reckoned at about twice what the library says. `pgrin frames`
  now gives the power step a copy of the library in which the default is
  written out for the states that are not named (91 of them in this
  library), and a flip-flop that holds its bit then takes what the
  library's table says: 5.3 uW at a quarter of a gigahertz, where it was
  13.2.
- And the trees themselves take power, which was not counted: 1.0 to
  3.9 mW in a frame's maker as they were built then, a third of what it
  took.

What it is not. One connection was measured, at three words. The clocks'
trees are not balanced: every load of a clock net is behind as many
buffers as the rest of that net, but the registers behind a gate get
their clock later than those behind none, by up to 0.4 ns in a frame's
maker, 0.5 in its finder and in the connection's receiving half and 0.6
in its sending half at 1.2 V and 25 C, and by 0.6, 0.7, 0.8 and 1.0 at
1.08 V and 125 C. The paths are timed with the clocks as they come, and
none is left too short. A frame's maker behind a serializer that shifts gets
the bit clock and two gates, one that lets a word's edge through and
one a frame's: the bit clock goes to those and to one flip-flop (`soon`)
with no buffer (a tree from the port was eleven buffers at 4 GHz,
7.7 mW, to bring the clock to three cells), and that flip-flop is the
one ahead of the rest. Nothing is routed, and there
is no scan. The finder of frames is given the lane's sample clock, of
which one edge a block does anything: it is timed and weighed as that
clock gated to the blocks, and that gate is not in it. The connection's two halves read each
other's registers as they are: an implementation whose two clocks are not
one has to bring those across. And the rows kept are flip-flops: a memory
would be smaller. The least time a clock could be given is what the tools
left it at once the time it has was met, not the least they could reach.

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

Ten exist so far. Six are transistors: the difference integrator, the
line driver, the expected-waveform generators, the delay ahead of the
timing generator and the alignment loops, which the link check takes in
their blocks' places, and the comparators with the selection among them,
which are clocked where the blocks are not and run on benches of their
own, one of them a lane's whole decision path. Four are the
process's standard cells, each on a bench of its own: the serializer's
multiplexer tree, the deserializer's tree, the pattern generator and the
timing generator, which is a delay-locked loop. All but the generators,
the delay and the alignment loops have a layout (`pgrin twin DIR BLOCK
--layout`), and what is said of them below is measured on the circuit
extracted from it, at 4 Gb/s unless it says otherwise; the timing
generator's, the generators', the delay's and the alignment loops' are at
200 Mb/s.

### Layouts of the transistor twins

The line driver, the comparators and the difference integrator are not
standard cells, and no placer is given their transistors. Each is drawn as
cells of its own that sit in the standard cells' rows
(`peregrine/twin/rows.py`): the same height, the same supply rails with
their well and substrate ties, the same well and implants, so that they abut
the PDK's cells and each other.

- **The cells.** Transistors are two strips of diffusion, PMOS above and
  NMOS below, crossed by polysilicon gates a contact pitch apart (0.51 um).
  Each source and drain is a column of contacts under first metal, each gate
  has a contact between the strips. A transistor wider than its strip (1.12
  um above, 0.74 um below) is several fingers that share their columns, and
  the twin's netlist gives it at the width its fingers come to. A column on
  a supply reaches its rail in first metal. Every other column and every
  gate has a pin: a strip of Metal2 over it, long enough to hold two of the
  router's Metal3 tracks. Or the cell is wired by hand and has no such pins
  (see Wiring).
- **Resistors and capacitors** are drawn as the PDK's own generators draw
  them, in cells of a row's height. A resistor is pieces of unsilicided
  polysilicon standing side by side, each as long as a row has room for
  (1.55 um: 936 ohm at 0.5 um wide), joined in turn at the top and at the
  bottom, with a piece that is no part of the circuit at each end of a bank.
  A capacitor is the PDK's, between Metal5 and TopMetal1: its lower plate
  fills the row's height and is on the lower rail, and its upper plate comes
  down beyond the lower one's end onto a pin. It lies over whatever is in
  its cell: the integrator's loads are under theirs.
- **Placement** is the twin's own: it says which cell goes where in which
  row. The comparators on one pair of integrators stand over one another
  with their inputs in a column, because those wires are part of what an
  integrator integrates on. Where a twin is more than one row, the rows'
  rails are joined by a pair of straps on Metal4.
- **Wiring**: OpenROAD's router on Metal2 to Metal5, from pin to pin. The
  line driver's output stage is one cell, its current's path drawn in it.
  A comparator's nets are all drawn in its cell, by hand (`rows.Hand`):
  strips of Metal2 on the columns and gates, joined along the cell by
  Metal3 on the router's own tracks, eight to a row. A strip reaches the
  two tracks over its own part of the row, or more where nothing beside it
  is in the way: a column and the gate next to it are 255 nm apart, nearer
  than two strips may be, so a gate's strip sometimes stands over the
  supplies' column beside its pad instead. What is drawn is checked before
  it goes into the cell (no two nets too near, every via with its metal
  round it, every net one piece), and then by the PDK's rules and against
  the twin's netlist like any layout. The router is left what goes from
  cell to cell: pieces of Metal3 to come down on, and Metal4 for the wires
  two comparators share.
- **Extraction, the circuit, stream out** as for the standard cells (see
  the serializer's tree below), with two things more. The contacts and vias
  have the process specification's typical resistances (17 ohm a contact, 9
  ohm a via), where the technology file has its largest (22 and 20): they
  are in a 40 ohm driver's path, and the transistors are at their typical.
  The driver's and the integrator's resistors are the PDK's polysilicon
  resistor, and the integrator's capacitors the PDK's, each with its model:
  the twin says where they are, and what nets the extraction finds them on
  is checked against the twin (the comparison of transistors does not see
  them).

- **The PDK's own LVS.** The extractor is ours, and so is what it is told
  about resistors and capacitors. The GDS is therefore also given to IHP's
  KLayout LVS deck (`peregrine/twin/pdk_lvs.py`), which finds the devices by
  the PDK's own rules and compares them with the twin: every transistor,
  every piece of resistor and each capacitor by kind and size, every
  connection, and the block's pins by name. The reference it is given is the
  twin's transistors and its resistors and capacitors as the twin says they
  are drawn (the piece of polysilicon at each end of a bank too: one end on
  the rail, the other on nothing), with the DEF's pins and the two supplies.
  The deck is run flat, where a standard cell's own pin names (A, X, CLK)
  would be read as pins of the block: it is given the GDS with the texts
  inside the cells taken out, the supplies' names left, and no shape
  changed. A layout that is not its twin is found: a transistor or a
  resistor of another size, a unit of load too few, a capacitor on another
  net, two pins under each other's names (`tests/test_lvs.py`). A pin the
  twin names and nothing is on is not. `pgrin lvs DIR` runs the check on
  the layouts an IP already has and writes the result into their records.

What a layout's circuit leaves out is the same too: capacitance between
neighbouring wires (every wire's is to the substrate), and the resistance of
the supply rails.

What a twin and its layout leave in `DIR/twins/`, for a block `B` of the IP
`name` (`S` is `name_B_sg13g2`):

| path | contents |
|---|---|
| `S.sp` | the twin: a SPICE subckt with the block's ports |
| `S.json` | its record: its sizes and everything measured on it and, with a layout, the layout's size, checks and wiring and everything measured on the circuit extracted from it |
| `S_layout.sp` | the circuit extracted from the layout: the subckt `S_layout`, with the twin's ports, to simulate with the PDK's library |
| `S_layout/S.def`, `S.gds`, `S.png` | the layout placed and wired, the same as one GDS with the cells in it, and a picture |
| `S_layout/S_drc/` | the PDK's design-rule run on that GDS |
| `S_layout/S_lvs.cdl`, `S_lvs.gds`, `S_lvs/`, `S_lvs.log` | the PDK's LVS: the twin as it is given to it, the GDS without the texts inside its cells, the run, and what the runner said |
| `S_layout/S_ref.cir` | the twin's transistors, which the extracted ones are compared with |
| `S_layout/S_cells.gds`, `S_cells.lef`, `S_placed.def` | for the line driver, the comparators and the integrator: the cells drawn for them, and where pgrin put them before the router wired them |
| `S_layout/S_wire.tcl`, `S_wire.log` | what OpenROAD was given and what it said (`S_pnr.tcl`, `S_pnr.log` and `S.v` for a twin of standard cells, which it also places) |
| `S_c_layout.sp`, `S_c_layout/`, `S_q_layout.sp`, `S_q_layout/` | for the comparators: one plain and one offset comparator each laid out alone |

A layout made before is kept when the twin is built again without
`--layout`, as long as it is still that twin's, and is measured again.

Three things came out of making these, and each changed numbers that were
here before:

- **A router does not wire a pair alike.** The comparators were first laid
  out with a pin on every column and gate and the router between them. A
  comparator's first stage is a race between two nodes; what one has in
  wiring that the other has not goes almost whole to its input, 15 mV for
  0.2 fF. The router gave each comparator an offset of its own, 18 mV for
  one of them. Drawn in the cell, by the same lines for both sides, the two
  nodes extract alike to the attofarad: the plain comparator has no offset
  of its own left, and the one with the second pair 1.25 mV (see the
  comparators).
- **Pins on first metal do not wire.** The first cells had their columns
  and gates as the pins. The router reaches a first-metal pin with a via of
  its own on every column, 0.51 um apart where its tracks are 0.48: twelve
  comparators were left with over three hundred spacing errors on Metal2
  that no number of passes removed. With the vias drawn in the cell and the
  pins on Metal2 it wires them in half a minute with none.
- **A finger is not a transistor of one finger.** The PDK's transistor
  model depends on how many fingers a transistor has (the capacitance of a
  gate's edges is divided by it), and the PDK's own netlists of its cells
  give a transistor whole, fingers counted. The circuits extracted from
  layouts here had each finger as a transistor of one finger, on its own
  nodes. A chain of ten-finger inverters written that way is a fifth slower
  than the same chain written the PDK's way; the line driver's layout came
  out 28 ps later than its twin with the wiring taken out of both. A finger
  is now written as its share of the whole transistor (the whole one, a
  tenth of it for one of ten fingers), still on its own nodes: the same
  chain is then the same to a tenth of a picosecond. The three standard-cell
  layouts below were measured the old way before; their clock buffers are
  transistors of four to sixteen fingers. Measured again, they take 2% less
  power than was said here (1.49 mW for the serializer's tree, where it was
  1.52), and the rates they reach and their eyes are what they were: their
  limit is a flip-flop's, and a flip-flop's transistors have one finger.

### The difference integrator on IHP SG13G2

`<name>_dint_sg13g2`, 1.2 V CMOS, 0.54 mW from its layout. The inputs sit
between ground and the swing, so they are PMOS. Two source-coupled pairs,
each with one device eight times the other, feed two resistors in the same
ratio; the voltage between the resistors is zero when the inputs are equal,
whatever their common level does to the pairs, and grows as the square of
their difference. A second pair turns that voltage into a current that NMOS
switches steer onto the integration capacitor while `en` is high; a wide NMOS
resets the capacitor to ground.

![The difference integrator laid out on SG13G2: three rows, the bias branches and the tails at the bottom, the squarer with the second pair in its middle and the switches above them, and at the top the loads under their capacitor and the small integration capacitor](docs/dint_layout_sg13g2.png)

The twin is the netlist of a layout. Every transistor is as wide as its
fingers in a standard cells' row come to, a mirror's fingers are all alike,
and every well is on the supply (the second pair's were on its sources: with
them on the supply it reads the same, and a row needs no second well). The
loads are units of the PDK's polysilicon resistor, two pieces of 936 ohm one
after the other, one unit for the small devices and eight side by side for
the large ones; the capacitors are the PDK's, between Metal5 and TopMetal1.
Three rows: the two bias branches with the tails they mirror into; the
squarer's two pairs, each large device as eight copies of the small one two
to a piece of diffusion, with the second pair between the two small devices,
and the switches; the loads under the capacitor that is on the larger one's
node, and the integration capacitor. The router wires it, and a pair of
straps joins the rows' rails.

`pgrin twin DIR dint --layout` then sizes the twin again on that layout, for
two things a netlist does not have:

- **Its own wiring.** On the output, and on the node between the second pair
  and its switches, it is part of what is integrated on. On the squarer's
  two loads it has to be in the loads' own ratio, one to eight, or the two
  do not follow a step of the input level alike: the capacitor on the larger
  load makes up the difference, 58 fF where the twin without wiring has 40.
  What the router puts on the smaller load counts eight times, which is why
  the second pair, whose gate is on it, stands between the two small
  devices.
- **The comparators.** Their inputs and the wires to them were 12.2 fF on
  each integrator's output when it was sized (the record of their layout
  says so: build theirs first; with the trim they have now it is 11.7 fF,
  near enough for the integrator to be kept as drawn, and the lane is run
  with the two layouts as they are). With the integrator's own 15.3 fF, 9.2 of them its transistors'
  and the rest its wiring, that is 27.5 fF before any capacitor is drawn,
  and its gain lets it integrate on 19.7: it would have two thirds of the
  gain. So the second pair and its tail are made twice as large: twice the
  current for the same voltage from the squarer, 35.6 fF to integrate on,
  and room for the least capacitor the process draws, 2.2 fF, with 0.98 of
  the gain. That is 40 uA more, 0.54 mW where the twin took 0.48. A third
  piece of resistor in each unit of the loads does it without the current,
  but costs the squarer more of its range: in a lane from layouts the least
  difference between a template that fits and one that does not was 46 mV
  that way and 52 mV this (with the comparators' layout as it was before its
  trim).

The layout is made again with the capacitors that asks for until they are
the ones it has, four layouts here at a quarter of a minute each. The twin
is left with the layout's wiring as a capacitor on each net and with the
comparators' load on its output, and the link check runs it so.

For a 4 Gb/s link (2 mm interposer, 0.4 V swing), against the behavioral
block. The last column is the circuit extracted from the layout, its
resistors and capacitors the PDK's devices, on ngspice with the PDK's
library and with the comparators' 12.2 fF on its output:

| measured | the twin, sized on its layout | from the layout |
|---|---|---|
| what it is | 18 transistors, loads of 2 pieces of polysilicon resistor a unit (1.87 kohm), capacitors of 58.1 fF and 2.2 fF; alone, its devices cover 240 um2 (transistors 136, resistors 45, capacitors 60) | 39.8 x 11.3 um of cells (452 um2): three rows; 18 transistors of 97 fingers, 18 pieces of resistor, 2 capacitors; 0.32 mm of wire from the router |
| checks |  | wired with no violations; clean on the PDK's KLayout design rules (density left out); the transistors extracted are the twin's, net for net, and the resistors and capacitors are on the twin's nets; by the PDK's own LVS the layout is the twin's netlist, resistors and capacitors too |
| wiring | what the layout has, as a capacitor on each net | 4.0 fF on the small devices' load and 13.8 fF on the large ones'; 4.3 fF on the output; 76 fF in all |
| gain, differences up to half the swing | 0.82 of the block's | 0.81 of the block's |
| gain at the full swing | 0.64 | 0.64 |
| gain against the level of the inputs: at a quarter, half and three quarters of the swing | 0.87, 0.82, 0.81 | 0.87, 0.81, 0.82 |
| reading with no difference; the output's range over the tested points | -27 mV; -208 mV to 50 mV | -31 mV; -209 mV to 46 mV |
| either sign of the same difference | within 2.5 mV | within 1.4 mV |
| reading against the level of the inputs, ground to the swing | within 0.3 mV, 1.2 mV more in the first symbol after the level changes | within 0.1 mV, 1.3 mV more in the first symbol after the level changes |
| both inputs stepping together mid-window, rising against falling | 1.2 mV apart | 2.4 mV apart |
| left at the end of the reset | under 1 uV | 1 uV |
| droop while holding | 16 uV per tick | 21 uV per tick |
| against the block, or the twin | twin minus block over all tested points: 10 mV rms, 42 mV at the full swing | layout minus twin, both on ngspice: -0.5 mV on average, 0.13 mV rms about that |
| supply | 447 uA, 0.54 mW | 447 uA, 0.54 mW |
| its own noise on a reading (noise analysis on ngspice) | 0.95 mV rms: 0.34 mV of reset on its 36 fF, 0.89 mV from its bias currents | 0.95 mV rms: 0.34 mV of reset on its 36 fF, 0.89 mV from its bias currents |

From its layout it reads as its twin does: over the tested points the two
are 0.5 mV apart on average and 0.13 mV rms about that, on the same 447 uA.
Against the block it has 0.81 of the gain for differences up to half the
swing and 0.64 at the full swing. The twin as it was sized before it had a
layout, with one second pair, no wiring and nothing on its output, had 0.96
and 0.69. What it lost is the wiring's: the same circuit with the layout's
capacitors and no wiring has 1.05 and 0.78. Put on alone, the wiring of the
output and of the node before it takes 12% of that, the wiring of the two
loads 5% and the wiring of the pairs' tails 5%. The capacitor is sized for
small differences that change little from one symbol to the next; the
tested points change sign every symbol, as a line's do.

In the link, with all four integrators replaced by the twin: 450 bits
checked and none wrong. The alignment loops stay in range. The timing
settles 0.4% of a symbol from where it does with ideal blocks and the gain
1.1%, but the timing moves over 8.2% of a symbol, where with the twin as it
was before its layout it moved over 1.2%: the matchers' outputs are 0.65 of
the ideal integral, and what tells the loop which way to go is that much
smaller. `pgrin check` reports this and each integrator's output against
the integral of the waveforms it was given.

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
twelve cycles; so what there is against ngspice is between the two
simulators, not between the cards and the library. The twin keeps its cards
because a run with them takes 12 s where the library takes 31 s (two model
sources to compile), and because the file then stands on its own; the tests
hold the two together.

Not circuits yet inside this twin: the supply and the two bias currents are
ideal sources. The blocks have no supply pins, so each twin carries its own
supply. A lane has four of these integrators: 2.14 mW and 1810 um2 at
4 Gb/s, for that one block.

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

**On a slow link** the twin is not the 4 Gb/s one with a larger capacitor.
The second pair's current is integrated whole, and half of it flows whatever
the inputs do. A unit's 40 uA suits a window of 190 ps; over the 3.75 ns of
a 200 Mb/s symbol it fills any capacitor that can be drawn before the window
ends (as first built at that rate the twin "did not integrate": its output
was at the top of its range in every reading). So for a window more than
half as long again as the unit's, `pgrin twin` divides the pair's bias
current, by half as many times as the window is longer to begin with, and
gives the pair gates of 0.5 um, which hold a small current better. A pair on
so little current has all the gain its current can give, and what the
standing half leaves on the capacitor the gain asks for is then the same
whatever the current: a fifth of a volt with the unit's loads, too much once
the comparators' capacitance is on the output as well. So a slowed twin's
loads are of four pieces of resistor, not two, for twice the voltage from the
squarer, and the sizing lowers the current further, or adds a piece, until
the output stands at 0.2 V or under.

At 200 Mb/s (`d2d`, the link of `contrib/ethercat`) that is a tenth of the
bias current and a capacitor of 22.9 fF. The twin has 0.91 of the block's
gain for small differences and stands at 190 mV with none. Its own noise is
1.57 mV rms on a reading where the design's model has 1.10 mV: a pair that
works where its gain for its current is highest is noisier for the current
it integrates (69 /V for each ampere of full scale against the 20 /V the
model assumes, which was measured on the 4 Gb/s twin). In the link (`pgrin
check d2d --twin dint`) 450 bits are checked and none is wrong; the timing
loop locks 1.6% of a symbol from the design's place and moves over 0.8%, and
the matchers' outputs are 0.956 of the ideal integral. It takes 0.36 mW,
nearly all of it the squarer's, which is as it is at 4 Gb/s: at this rate
the squarer could do with a fraction of that, with longer transistors, and
that is not done. Nor has the slowed twin a layout yet, or been run at the
corners.

### The line driver on IHP SG13G2

`<name>_drv_sg13g2`, 0.50 mW at 4 Gb/s from its layout. The line goes from
ground to the swing, 0.4 V: a third of the supply. A PMOS with its source on
a supply that low has no gate drive, so both switches of the output stage are
NMOS, one from a supply at the swing to the output and one from the output
to ground, with a resistor from there to the pad. The switches and the
resistor together are the block's output resistance, half of it each. A
pre-driver of four stages brings the data to the two gates: one inverter,
then three more for the upper switch and a transmission gate and two for
the lower one, so that the two phases arrive together.

`pgrin twin DIR drv` sizes it on ngspice with the PDK's library: the two
switches from the resistance a finger of each is measured to have where the
line has settled, the resistor from what they leave, and the last inverter
of each phase by trying a few and keeping the pair whose line is least
different from the behavioral block's.

With `--layout` it is then laid out, and sized again on the layout (see
"Layouts of the transistor twins" below for how a layout is made). The
contacts, vias and bars of a layout add to both switches' resistance: the
first layout of the size above measured 43 ohm with the data low and 46 ohm
with it high where the schematic had 40. The resistor is made smaller by
what the wiring adds on average, so that the two together stay half of the
output resistance; each switch gets the fingers that make up the rest; the
layout is made again, and so on until its extracted circuit is within 1.25%
of the resistance wanted both ways (here the third layout). The twin's
netlist then carries what the layout was found to have, a resistance beside
each switch and each net's capacitance, so that the twin stays the layout's
schematic: the two agree below to a tenth of an ohm, a quarter of a
millivolt and 2 ps.

![The line driver's layout on SG13G2: the pre-driver at the left, the two switches as one row of fingers under their bars, the resistor's thirteen pieces at the right](docs/drv_layout_sg13g2.png)

For a 4 Gb/s link (2 mm interposer, 0.4 V swing, 40 ohm), at the typical
corner unless a row says otherwise:

| measured | the twin, with the layout's wiring | from the layout |
|---|---|---|
| what it is | switches of 102 um to the swing and 32 um to ground (a finger of 2 um is 948 ohm up there and 333 ohm at ground), 16.2 ohm of resistor in 13 pieces | 71.5 x 3.8 um of cells (270 um2): one row; 16 transistors of 114 fingers, 107 um of wire |
| checks | | wired with no violations; clean on the PDK's KLayout design rules (density left out); the transistors extracted are the twin's, net for net; by the PDK's own LVS the layout is the twin's netlist, its resistor too |
| output resistance, data low and high | 39.8 ohm and 40.3 ohm (the block: 40 ohm) | 39.8 ohm and 40.2 ohm |
| to the middle of the swing | 42.2 ohm from low and 37.9 ohm from high | 42.2 ohm and 37.0 ohm |
| the receiver's pad against the block's, a pseudo-random sequence | 8.8 mV rms (2.2% of the swing), 52 mV at most, once the block's is taken 195 ps later | 9.1 mV rms (2.3%), 53 mV at most, 197 ps later |
| edges there, 20% to 80% | rise 32 ps, fall 42 ps (the block: 41 ps) | rise 32 ps, fall 42 ps |
| power at 4 Gb/s | 0.50 mW: 0.41 mW from the 1.2 V supply (the pre-driver), 0.10 mW from the one at the swing (the line) | 0.50 mW: 0.41 mW and 0.10 mW |
| its input | 6.6 fF | 6.6 fF |
| its own capacitance on the pad | 57 fF low, 53 fF high: of the pad's 100 fF | 51 fF low, 57 fF high |
| slow corner (0.9 of the supply, 125 C, the resistor at its highest) | 52 ohm and 66 ohm; 314 ps later than the block; 0.39 mW | 52 ohm and 65 ohm; 316 ps later; 0.39 mW |
| fast corner (1.1 of the supply, -40 C, the resistor at its lowest) | 34 ohm and 31 ohm; 120 ps later; 0.63 mW | 34 ohm and 31 ohm; 122 ps later; 0.63 mW |

The transistors and the resistor alone, each drawn by the PDK's cell
generators, cover 158 um2 (transistors 126, the resistor 32): the layout is
1.7 times that.

In the link, in place of the block (`pgrin check DIR --twin drv`):
450 bits checked and none wrong, and the words the deserializer gives all
right. What runs there is the twin, with the layout's wiring in it (the
link's simulator takes the twin's own model cards, not the PDK's library the
extracted circuit is written for). The receiver's clock is moved by the
delay measured for the twin, as finding the window would move it; the timing
then settles 2.2% of a symbol from where it does with the block and the gain
0.9% away, and the line is within 2.2% of the swing of the engine's. With
the four integrators' twins in as well (`--twin drv --twin dint`), a link
whose line and whose matching are both transistors: 450 bits and none wrong
again, the timing 1.0% of a symbol away and moving over 5.6%, the gain 0.6%
away.

What it showed:

- **The edges are not alike.** The upper switch has its source on the
  line. With the line low it has the whole supply on its gate and the swing
  across it, and is half again as strong as once the line is up; the lower
  one starts with the swing across it and is weakest then. A rising edge
  begins fast and a falling one slowly: with last inverters of one strength
  the line rose in 22 ps and fell in 33, where the block's takes 40 for
  both. The sizing brings the two together by the strengths of those two
  inverters; what is left is the rise, still quicker than the block's
  first-order edge.
- **It is late.** Four stages of pre-driver are 197 ps, four fifths of a
  symbol at 4 Gb/s. The loop that keeps the timing pulls in a sixth of a
  symbol; the rest is for finding the window, which this receiver does not
  do yet (see "Not done yet").
- **Nothing holds its resistance.** At the slow corner, where the upper
  switch has 0.68 V between its gate and the line, the output is 65 ohm
  with the data high; at the fast one it is 31. A driver of this kind is
  built in slices that are switched in until it measures right. There are
  none here, and no regulator for the supply at the swing.
- **Most of its power is not the line's.** The line takes 0.10 mW at this
  swing (the engine has 0.08); the pre-driver, for the gates of two
  switches wide enough for 20 ohm, takes 0.41 mW.
- **The layout costs a quarter more power than the schematic said.** Sized
  as a schematic alone, before any layout, the same driver was 0.40 mW with
  94 um and 34 um of switch and 20 ohm of resistor. The wiring's resistance
  beside the upper switch, 5.5 ohm, takes fingers to make up; their gates
  and 21 fF of wire are the last inverter's to drive, and with them to
  drive the last inverters came out stronger.
- **Its own metal is most of what it puts on the pad.** The bars that carry
  the line's current are Metal2 to Metal5 one over the other: 47 fF on the
  node between the switches and 10 fF on the pad, where the transistors'
  own is 22 to 26 fF. They are as wide as the current of an edge would need
  if it flowed all the time (5 mA, which is 1.9 mA a um of bar where the
  process allows 2). The line is not terminated, so the supply at the swing
  gives 0.24 mA on average: narrower bars would do, at more resistance.

**On a slow link** the driver's edge does not slow with the rate. Its last
inverters are what they are at 4 Gb/s, and the edge at the pad has a time
constant of some 30 ps, where a link's is a tenth of the symbol unless it is
told otherwise: 500 ps at 200 Mb/s. Against that block the twin's line is 17
mV rms and at most 92 mV off, nearly a quarter of the swing. The engine has
little use for the slow edge (both ways on 2 mm at 200 Mb/s: 18.8 sigma with
it, 17.3 with an edge of 50 ps), so the link is generated with the edge the
driver has, `--t-edge 50p`. The twin's line is then 2.5 mV rms from the
block's (0.6% of the swing), 160 ps later, and the link passes with it, and
with it and the integrator's twin together. It takes 0.41 mW at 200 Mb/s
with the line ended by another driver, 0.40 mW of it the current that
stands in the line between two ends at different levels. At the slow corner
it is 52 and 68 ohm, at the fast one 34 and 30.

Not circuits yet inside this twin: the two supplies are ideal sources, and
in the twin the resistor is an ideal element of the value its pieces are
drawn to (in the circuit from the layout it is the PDK's resistor). There is
no protection device on the pad and no pad. The layout's own limits are
those of every layout here: no capacitance between neighbouring wires, and
supply rails without resistance.

### The comparators and the selection on IHP SG13G2

`pgrin twin DIR cmp` builds what stands between a lane's integrators and its
bits: the comparators (`<name>_cmp`, `_cmpql`, `_cmpqh`) and the choice
among their verdicts that `<name>_des` makes. It is one subckt,
`<name>_cmp_sg13g2`, with a comparator, an offset comparator, a keeper and
a bit of a trim's memory beside it in the same file.

**A comparator.** What it compares is two integrators' outputs, which sit
within a tenth of a volt of ground and are held for a few ticks only: it is
clocked, and its inputs are PMOS. A first stage, a PMOS pair under a
clocked tail, lets its two outputs rise from ground, each at the rate its
input sets. A second, two cross-coupled inverters standing on two NMOS that
those outputs turn on, starts at the supply; the side that rose first falls
and the other is restored. Each side then goes through two inverters, and
while the comparator has a verdict one side's two stand the other way. They
switch the verdict onto two wires, a bit and its opposite, through one
transistor above and one below that let it. The two comparators that tag a
decision as not to be trusted have a second PMOS pair beside the first, on a
reference voltage and ground, which moves their threshold from no difference
to the block's `v_q` either way. 31 transistors, or 33 with the second pair,
and four more for its trim.

**Two sets.** There are twice the comparators the model has. One set
decides the even symbols and one the odd, on the two phases of a clock at
half the symbol rate, as the deserializer's tree has it.

**Selection.** The bit is the verdict of the comparators that belong to the
bit before. The two comparators of a set that differ in that earlier bit
share their two wires, which two weak inverters keep between verdicts (the
keeper), and one of the two is let onto them: the one the other set's bit
selects. That bit is on the other set's two wires, and an inverter on each
gives it, both ways, to the comparators. Nothing else is between one set's
bit and the other set's choice. The comparators that tag are selected the
same way, and a gate makes the tag of their two pairs of wires. A flip-flop
takes each set's bit and its tag as the set's next decision begins: the
bit's a buffer after that, and the tag's, which comes through the gate, two.
The bits leave as two streams at half the rate, even symbols and odd, each
a little more than two symbols after it was decided, which is what the
first stage of the deserializer's tree would have made of them; so do the
tags. The inverters, gates, flip-flops and buffers are the PDK's standard
cells (4 flip-flops, 4 inverters that give a set's bit to the other set, 2
gates that make a tag, 2 clock buffers, 4 buffers that make the flip-flops'
clocks later, 4 inverters for the trims' data lines, and a cell that ties
the flip-flops' resets); the comparators, the six keepers and the trims'
bits are cells of their own.

**Trim.** A comparator's transistors are as small as the integrators can
drive, and what they differ by from one comparator to the next is an offset
of tens of millivolts. Each comparator has a trim for it: four NMOS whose
gates are on the two nodes under the second stage's outputs, two on each,
and whose sources and drains are on a bit. While its bit is low such a
transistor is a capacitor on its node, and that side of the second stage
falls later; while it is high it is next to none. What one does goes with
its gate's length, and the four lengths (0.21 to 0.86 um) are chosen for
effects as 5 and 1 on one side and 4 and 2 on the other: the sixteen codes
then give thirteen thresholds a step apart, six either way from the code
that has every bit high. At that code nothing is switched in, and a
comparator without error has no offset there: a comparator that needs no
trim carries none of it. A comparator's four bits
are kept beside it, each in a cell of six transistors as a static memory
keeps one, written from four data lines (and their opposites, which four
inverters make) while a line of the comparator's own is high. A capacitor's
other plate reaches the supply only through the transistor of its cell that
holds the bit low, and it does less than a capacitor tied there would, the
longest a tenth less: wherever a comparator is run alone here its bits are
held by such cells, as in the block. (A first version had one more
transistor on each side that was always a capacitor, so that all sixteen
codes gave thresholds and the code of no offset was in the middle of them.
Measured with the bits on ideal sources it was right; with the bits in
their cells the comparators of the block stood 7 to 9 mV off at that code,
and the block laid out with it got two bits of 52 wrong on the selection's
bench.) What finds a comparator's code and writes it is not built. It has
nothing to work out: with nothing between the inputs it tries the thirteen
codes in the order of their thresholds, up and down again, and takes the one
at which the verdict changes, or one between where it changes going up and
where it changes back. That is done here, in simulation, for comparators
whose transistors' errors are drawn from the PDK's mismatch models (table
below).

**Its layout** (`--layout`; see "Layouts of the transistor twins" above). A
comparator is one cell of the standard cells' rows, 33 um long, or 34 um
with the second pair, and every net in it is drawn in the cell. From its
left end: two of the trim's transistors; what brings one output of the
second stage back to the supply; that side of the second stage; two fingers
of the tail over the two transistors that empty a first-stage output, with
a finger of the clock's inverter; the input pair, or the two pairs, each
pair's two transistors sharing the column that brings them the tail's
current; and all of that again the other way round, the trim's other two
transistors last. After it, at the right end, are the inverters and what
puts the verdict on the two wires. The two sides are drawn by the same
lines of the generator, each the image of the other about the pair; the
trim's transistors differ from one side to the other in their gates'
lengths and in nothing else that is drawn. The two outputs of the second
stage each cross to the other side's gates and go on to their inverters: on
two tracks, the shorter drawn as long as the other. The router is left
eleven or twelve pins: the two inputs, the clock, the two enables, the two
wires, the trim's four bits, and the reference. A bit of the trim's memory
is a cell of four gates, 2.9 um long, that the router wires whole.

The six comparators on one pair of integrators stand over one another in
six rows with their inputs in a column, which the integrators' two outputs
come up from the lower edge. The second column is drawn the other way
round, so that the two comparators of a row, which share their wires, have
their outputs facing each other; between them stand that row's keeper and
the standard cells, under the supplies' straps, and at each comparator's
outer end the four cells of its trim's bits. The even symbols' set is the
lower three rows and the odd ones' the upper three, with the two rows whose
bits select each other's comparators next to each other in the middle. One
plain and one offset comparator are also laid out each alone, for what a
comparator on its own measures.

![The comparators and the selection laid out on SG13G2: six rows, two columns of six comparators facing each other, the keepers and the standard cells between them, each comparator's four memory cells at its outer end](docs/cmp_layout_sg13g2.png)

![One offset comparator alone, wired by hand: its two sides images of each other about the two input pairs in the middle, two of the trim's transistors at each end of them, the inverters and the output at the right](docs/cmp_one_layout_sg13g2.png)

It is not run in the link: the block compares all the time and is read at
once, and this is clocked and more than two symbols late. It has three
benches of its own on ngspice, with the PDK's library. On the first a
comparator stands alone. On the second the decision circuit is given
differences by ideal sources, so that the comparators for the two earlier
bits are set against each other: at 28 of the 52 symbols counted they give
opposite verdicts, at 28 opposite tags, and 20 of the decisions are of 12 mV
(to be tagged; the bit's comparator and the tag's are then as far from
their thresholds as each other), the rest of 61 mV. A selection by the
wrong bit, or by a bit that came too late, gives a wrong answer there. On
the third is the decision path of a lane: the line from the driver's twin,
the four integrators with their expected waveforms from ideal sources, and
the twelve comparators with the selection, on the timing the design has
where its loops lock, with the comparators' strobe at sixteen positions a
tick apart. All three are run on the twin and on the circuits extracted from
the layouts; in the lane the integrators are their twins beside the
comparators' twin, and the circuits extracted from their own layout beside
the comparators' layout.

A comparator alone is simulated with tight tolerances (a relative 1e-5,
0.01 pA, 10 nV), and with those ngspice gives up on some circuits in their
first picoseconds: nearly all of them comparators extracted from the layout
with their transistors' errors drawn and their trim's memory beside them.
Such a run is made again with looser ones (0.1 pA and 100 nV; failing that,
a relative 1e-4). 222 of the layout's 437 runs of a comparator alone were,
and none of the twin's 435. On 30 runs that the tight ones complete, the
second set gave the same verdict at every cycle and delays within 0.01 ps,
and the third the same verdicts and delays within 0.2 ps. The two larger
benches are solved with ngspice's KLU where it has it. On the first 2 ns of
the lane from the layouts that gave the waveforms of the solver it replaces
to 25 uV in under a third of the time; without it none of that lane's
sixteen runs had finished after three hours.

For a 4 Gb/s link (2 mm interposer, 0.4 V swing)
generated with a hold of four ticks (`--hold-ticks 4`), at the typical
corner unless a row says otherwise:

| measured | the twin | from the layout |
|---|---|---|
| what it is | 12 comparators of 35 or 37 transistors, 6 keepers, 48 bits of memory of 6 transistors each and 21 standard cells; alone, their devices cover 1405 um2 (the transistors 1057, the standard cells 348) | 110.4 x 22.7 um of cells (2504 um2): six rows; 932 transistors of 1228 fingers; 4.0 mm of wire from the router, the rest drawn in the comparators' cells; a comparator is 33.1 x 3.8 um, or 34.1 with the second pair, and a bit of memory 2.9 um |
| checks |  | wired with no violations; clean on the PDK's KLayout design rules (density left out); the transistors extracted are the twin's, net for net; by the PDK's own LVS the layout is the twin's netlist, and so is each comparator's alone |
| wiring on a comparator's nodes, one side and the other | none | a first-stage output 1.659 fF and 1.659 fF, the node under the second stage's output, which has the trim, 2.209 fF and 2.221 fF, that output 4.077 fF and 4.077 fF; with the second pair 1.968 fF and 1.968 fF on the first stage's |
| a comparator alone: least difference decided right after either verdict | 2.5 mV | 5 mV |
| its verdict for 100 mV | on its wires 195 ps after its clock; the first stage hands over after 32 ps, with a gain of 1.7 | 246 ps; 43 ps, gain 1.6 |
| slow corner (0.9 of the supply, 125 C) | 25 mV and more; 305 ps for 100 mV | 50 mV and more; 386 ps for 100 mV; at 3 Gb/s, 10 mV and more |
| fast corner | 2.5 mV and more; 130 ps for 100 mV | 2.5 mV and more; 165 ps for 100 mV |
| a comparator's own offset, its transistors without error and nothing of its trim switched in (looked for in steps of 0.5 mV) | 0.25 mV; 0.25 mV with the second pair | 0.25 mV; 1.75 mV with the second pair |
| the trim: where its codes put the threshold, the bits held by their memory cells (looked for in steps of 1.25 mV) | at 13 places from -62.5 mV to 62.5 mV, no two more than 11.87 mV apart; with the second pair at 13 from -98.12 mV to 98.12 mV, 18.13 mV apart; with nothing switched in none, and none | at 13 places from -45 mV to 46.25 mV, no two more than 8.75 mV apart; with the second pair at 13 from -70 mV to 73.75 mV, 12.5 mV apart; with nothing switched in none, and 1.25 mV |
| the code a calibration gives a comparator without error | 15 (nothing switched in); 15 with the second pair | 15; 15 with the second pair |
| what a verdict leaves behind: a difference under this does not change it | 0.5 mV; 1 mV with the second pair | 3 mV; 5.5 mV with the second pair |
| threshold of an offset comparator: the middle of where it is with the difference going up and coming down | 24.0 mV (25.2 mV going up, 22.7 mV coming down) for a reference of 24.6 mV (the block: 24.6 mV); with the inputs 30 mV lower 22.5 mV (the two 2.1 mV apart), and higher 24.6 mV (the two 2.1 mV apart); at the slow corner 23.5 mV (the two 45.8 mV apart), at the fast one 23.5 mV (the two less than 2.1 mV apart) | 24.6 mV (29.9 mV going up, 19.3 mV coming down) for a reference of 23.4 mV (the block: 24.6 mV); with the inputs 30 mV lower 23.4 mV (the two 10.4 mV apart), and higher 25.5 mV (the two 10.4 mV apart); at the slow corner 23.4 mV (the two 97.9 mV apart), at the fast one 26.5 mV (the two less than 2.1 mV apart) |
| an input, while the comparator waits | 1.0 fF on an integrator's output: 5.9 fF for the six on each | 11.7 fF on each output for the six and the wires to them; the integrators of this bench are their own layout's, which was sized for 12.2 fF there |
| offset, 48 comparators drawn from the PDK's mismatch models | 23 mV rms about a mean of 1 mV, the largest 51 mV | 17 mV rms about a mean of -1 mV, the largest 41 mV |
| the same 48, each with the code a calibration finds | 3.6 mV rms about a mean of 4.9 mV, the largest 11.9 mV | 2.3 mV rms about a mean of 4.5 mV, the largest 8.1 mV |
| 48 with the second pair: as they are; calibrated | 30 mV rms about a mean of -2 mV, the largest 66 mV; 5.2 mV rms about a mean of 7.8 mV, the largest 18.1 mV | 30 mV rms about a mean of 3 mV, the largest 71 mV; 3.9 mV rms about a mean of 5.8 mV, the largest 14.4 mV, of 47: the one that is 71 mV off as it comes is past what the trim reaches on that side, 70 mV |
| calibrated at the typical conditions, then with its code kept | the 8 trimmed by most (34 mV to 51 mV): at 125 C 6.1 mV rms, 8.8 mV at most; on 0.9 of the supply 8.1 mV rms, 11.2 mV at most; at the slow corner 7.4 mV rms, 10.0 mV at most; at the fast one 6.3 mV rms, 13.8 mV at most | the 8 trimmed by most (21 mV to 41 mV): at 125 C 3.5 mV rms, 7.5 mV at most; on 0.9 of the supply 4.4 mV rms, 7.5 mV at most; at the slow corner 5.9 mV rms, 11.2 mV at most; at the fast one 6.8 mV rms, 13.8 mV at most |
| its own noise at its input | about 1.4 mV, worked out from the first stage's gain and its 6.4 fF outputs: not simulated | about 1.2 mV, worked out from the first stage's gain and its 8.5 fF outputs: not simulated |
| the clock at the comparators | 80 ps after the strobe, through one buffer for each set | 93 ps after |
| the selection: differences given, opposite verdicts from the two earlier bits' comparators at 28 of 52 symbols, 20 of the decisions of 12 mV | every bit and tag right | every bit and tag right |
| a set's bit, from its comparators' clock | on its wires after 277 ps at the latest, with the other set's comparators after 335 ps, 120 ps before those can have a verdict of their own | 367 ps and 450 ps; 73 ps before |
| the same at the other corners, and slower where it is not right | fast corner: every bit and tag right; slow corner: 11 bits and 19 tags wrong of 52, 7 of them of the large difference; slow corner at 3.5 Gb/s: 9 bits and 7 tags wrong of 52, 3 of them of the large difference; slow corner at 3 Gb/s: every bit and tag right | fast corner: every bit and tag right; slow corner: 28 bits and 31 tags wrong of 52, 14 of them of the large difference; slow corner at 3.5 Gb/s: 24 bits and 24 tags wrong of 52, 13 of them of the large difference; slow corner at 3 Gb/s: 8 bits and 18 tags wrong of 52, 2 of them of the large difference; slow corner at 2 Gb/s: every bit and tag right |
| in the lane (the integrators: their twins; from the layout: the circuits extracted from their layout): bits and tags, 60 symbols a run | all right with the clock at the comparators anywhere from 92 ps before the integrators stop to 18 ps after (8 of the 16 positions); the bits alone to 49 ps after | all right with the clock at the comparators anywhere from 95 ps before the integrators stop to 15 ps after (8 of the 16 positions); the bits alone to 31 ps after |
| difference at the comparators between a template that fits and one that does not | 53 mV at the least, 67 mV the median | 54 mV and 69 mV |
| the same with the reference at twice the difference | 60 of 60 decisions tagged, 0 bits wrong | 60 of 60 decisions tagged, 0 bits wrong |
| power at 4 Gb/s, in the lane | 3.24 mW: the twelve comparators, the keepers, the trims' memory and the standard cells | 4.24 mW |

**From its layout it decides right at the typical corner and at the fast
one, with little to spare; at the slow corner it does not keep the rate.**
In the lane, where the integrators are now their layout's too, every bit and
tag is right over 110 ps of strobe positions (8 of the 16; 109 ps as twins).
On the selection's bench, which is the harder of the two, every bit and tag
is right at both corners. How little there is to spare is in the times: a
set's bit is with the other set's comparators 450 ps after its clock, 73 ps
before the earliest verdict those could put on their wires, where the twin
has 335 ps and 120 ps.

The reference of the offset comparators is set for the middle of two
thresholds. An offset comparator's threshold is not the same with the
difference going up and coming down: from the layout it is 30 mV going up
and 19 mV coming down for a reference of 23.4 mV, and the small differences
of the selection's bench are 12 mV. Set so that the one going up was the
block's 25 mV, an earlier layout had every bit right there and 2 of the 52
tags wrong, each of a small difference at a comparator whose verdict before
had been of a large one of the same sign.

At the slow corner (0.9 of the supply, 125 C) a comparator alone takes 386
ps from its clock to a verdict for 100 mV, a symbol and a half, and no
selection is in time after that: the layout's bench is wrong at 4, 3.5 and 3
Gb/s and right at 2 Gb/s (nothing between was tried). The twin is wrong at 4
and 3.5 Gb/s and right at 3 Gb/s. The trims are not free: the circuit takes
4.24 mW from the layout where the layout before them took 4.10, and 3.24 mW
as a twin where that was 3.17.

Three things were wrong with the circuit that was here before, and the
first hid the second:

- **A lane's run does not put the selection to the test.** On this line
  the comparators for the other earlier bit nearly always give the same
  verdict as those for the right one: in the lane's runs kept from before,
  the two never differed at any of the flip-flops' clocks. Whatever selects
  among them is then right. The second bench is there for that. The twin
  that was here, which had every bit of the lane right over 126 ps of strobe
  positions, has 10 of the 52 bits and 13 of the tags wrong on it at the
  typical corner, and 10 and 9 at the fast one.
- **The selection went through a multiplexer and a flip-flop, and they take
  longer than a symbol.** A set's bit came from its flip-flop to the other
  set's multiplexer and on to that set's flip-flop, with one symbol, 250 ps,
  to get round. This library's flip-flop alone has its output 216 ps after
  its clock, before the multiplexer and the next flip-flop's setup. Now a
  set's bit is on two wires that the selected comparator drives itself, and
  an inverter on each takes it to the other set's comparators: from a
  comparator's verdict to the other set's choice is what its output
  transistors and one inverter take.
- **A router's wiring gave every comparator an offset of its own.** The
  first stage is a race between two nodes, and its gain is 1.6: whatever one
  side has that the other has not goes almost whole to the input, 15 mV for
  0.2 fF on a first-stage output. Wired by a router between pins on every
  column and gate, the plain comparator laid out alone was 2 mV off and the
  offset comparator 18 mV, and of twelve in a trial one gave 0 for +64 mV.
  With every net drawn in the cell, the two sides by the same lines, the
  extractor finds the same on both sides of each pair of nodes to the
  attofarad, but for the nodes the trim's gates are on, which differ in
  their lengths (2.21 fF and 2.22 fF). With no error in its transistors and
  nothing of its trim switched in, the plain comparator then has its
  threshold 0.25 mV off and the one with the second pair 1.75 mV off (as
  twins: 0.25 mV off and 0.25 mV off).

What it took, and what did not work:

- **Each comparator lets itself onto the wires.** Two transistors in each
  comparator, one above its output transistors and one below, are on while
  the other set's bit is the one the comparator belongs to. That puts no
  stage of logic between the verdict and the wires. The price is that the
  two comparators of a pair must not both be on for long with opposite
  verdicts, and that a set's wires must stand still while the other set's
  comparators have a verdict to put out: the other set's bit has to be
  there before.
- **The flip-flops are clocked later.** They take a set's wires as its next
  decision begins: the bit's a buffer after that, the tag's, which comes
  through a gate, two. Clocked on the edge itself, a layout of this circuit
  had 6 bits and 11 tags of the 52 wrong.
- **Three things tried on the way did not help** and are not in it. Letting
  a set onto its wires only in a half of the clock, made from the clock by
  gates, was right as a twin and had 19 of 52 bits wrong from its layout,
  where the scheme above had 6 at the time. Enables that need both of the
  other set's wires to agree were worse too. Output transistors twice as
  wide gained nothing: they load what drives them by as much as they give.
- **The layout's wiring was put into the twin to try these.** A run of the
  bench on the circuit extracted from the block took 25 minutes then, on
  the twin four. With a capacitor on each net of the twin for what the
  extraction found on it, the twin did much as the layouts tried had done,
  and each idea was tried there first. With the capacitors as extracted it
  had every bit and tag right, as that layout had; with them 15% larger it
  had 5 bits wrong, which says how near to that a layout of this circuit is.

What it showed as a twin still holds, with the layout's numbers beside the
twin's where they differ:

- **A comparator is slower than a symbol.** From its clock to its verdict on
  the wires is 195 ps for a large difference (246 ps from the layout) and
  longer for a small one, 277 ps (367 ps) at the longest on the selection's
  bench; and it then has to be emptied again. That is more than the 250 ps
  of a symbol, in this process and with inputs at ground. A first version
  with one set, clocked every symbol, kept some of each verdict into the
  next. Hence the two sets: a comparator has 250 ps to look and decide and
  250 ps to be emptied, and its verdict is not taken for two symbols. At the
  slow corner the twin's comparator still decides 25 mV and more at this
  rate, the layout's 50 mV and more, and 10 mV at 3 Gb/s.
- **A verdict leaves something behind.** A set's wires keep the last verdict
  until the next changes them, and a difference too small to be decided in
  time leaves them as they are. So a comparator's threshold is not the same
  going up and coming down: the two are 1.0 mV apart as a twin and 6.0 mV
  from the layout, and 2.0 mV and 11.0 mV with the second pair. The
  reference of the offset comparators is set for the middle of the two
  (above).
- **The integrators must not be emptied while the first stage looks.** A
  comparator's first stage hands over 32 ps after its clock (43 ps from
  the layout), and the two comparators that tag need the difference to stay
  as it is until then and a little longer, since their reference does. With
  the four ticks of hold this link was generated with (62 ps), every bit
  and tag is right with the clock at the comparators anywhere over 109 ps
  (110 ps from the layout), from before the integrators stop to after: they
  can look at finished readings. With the two ticks the process profile
  gives (31 ps), the twin that was here before was right over 110 ps, but
  only up to 13 ps before the integrators stop: the comparators then decide
  on readings that are still growing. Later than that every decision is
  tagged, because the difference is gone before the first stage has
  finished and the reference is not, though the bits stay right for
  another tick. Much earlier, the readings are not yet far enough apart,
  and decisions are tagged for that. Four ticks of hold leave ten of
  integration where there were twelve; the engine has the worst margin at
  40.6 sigma where it had 41.9.
- **The bit comes more than two symbols after its strobe, and the model has
  it at once.** For the bits that is latency and no more. It is more for
  the alignment: the model's decision block tells the alignment loops to
  keep the winning matcher's reading while the integrators still hold it,
  and here they have been emptied twice by the time the winner is known. A
  circuit has to keep each reading until then, or use a timing detector
  that does not ask which symbol it was (the trim's, `--track`). Neither is
  built, and the model does not have the delay.
- **The clock has to be sent early.** The buffer that drives a set's six
  comparators takes 80 ps (93 ps from the layout), a third of a symbol and
  more than the hold. The strobe has to be given that much ahead; what gives
  it, a timing generator for this rate, is not built (the one there is
  makes the ticks of a 200 Mb/s link).
- **The offsets, and what the trim leaves of them.** As they come the
  comparators are 23 mV rms off over 48 draws of the transistors' errors (17
  mV for the layout's circuit), against the 67 mV between a right template
  and a wrong one, and those with the second pair 30 mV (30 mV). On an
  earlier version of the twin the input pair's errors alone gave 14 mV of it
  and the second stage's two pairs of NMOS 8 and 6 mV. With the code a
  calibration finds for each, the same 48 are 3.6 mV rms about a mean of 4.9
  mV, the largest 11.9 mV (from the layout 2.3 mV rms about a mean of 4.5
  mV, the largest 8.1 mV), and those with the second pair 5.2 mV rms about a
  mean of 7.8 mV, the largest 18.1 mV (3.9 mV rms about a mean of 5.8 mV,
  the largest 14.4 mV). As twins none of the 48 of either kind was beyond its
  trim's range. From the layout one with the second pair was: it is 71 mV
  off as it comes and the trim reaches 70 mV on that side, so those figures
  are of the other 47. The mean is the calibration's: it stops at the first code whose threshold
  is past the comparator's own, so what it leaves is between nothing and a
  step of the trim, always on one side. A calibration that also looked with
  half a step between the inputs would leave half as much; this one does
  not. A code is a ratio of capacitances and an offset is a voltage, so a
  code found at one temperature and supply is not right at another: for the
  eight comparators trimmed by most (34 mV to 51 mV), with their codes kept,
  the thresholds are off by 6.1 mV rms and 8.8 mV at most at 125 C, 8.1 mV
  rms and 11.2 mV at most on 0.9 of the supply, 7.4 mV rms and 10.0 mV at
  most at the slow corner and 6.3 mV rms and 13.8 mV at most at the fast one
  as twins, and from the layout by 3.5 mV rms and 7.5 mV at most at 125 C,
  4.4 mV rms and 7.5 mV at most on 0.9 of the supply, 5.9 mV rms and 11.2 mV
  at most at the slow corner and 6.8 mV rms and 13.8 mV at most at the fast
  one. What finds the codes and writes them is not built, nor anything that
  would find them again when the temperature has moved.
- **At the slow corner the tags say little.** The middle of the two
  thresholds stays near where it is set, 24 mV as a twin and 23 mV from the
  layout, but the two are 46 mV apart there as a twin (46 mV going up, 1 mV
  coming down) and 98 mV from the layout (72 mV going up, -26 mV coming
  down): a comparator that is too slow for the rate keeps the verdict it
  had. At the fast corner the two are in the same step of 2.1 mV, as a twin
  and from the layout. Nothing uses the tags yet.
- **Its noise is more than was assumed.** The model takes 0.5 mV rms for a
  comparator (`--cmp-noise`); the first stage's gain of 1.7 and its small
  outputs make it about 1.4 mV (1.2 mV from the layout, where those outputs
  are heavier). With 1.4 mV in its place the engine's worst margin is 36.0
  sigma where it was 40.6.
- **The comparators and the wires to them are an integrator's capacitor.**
  As a twin their six inputs are 5.9 fF. In the layout the six inputs with
  the wires that bring an integrator's output to them are 11.7 fF: more than
  the 11.5 fF an integrator was to integrate on. The comparators' inputs
  stand over one another for that reason, and the integrator's layout is
  sized for it, with a second pair and a tail of twice the size and the
  least capacitor the process draws (see the integrator's layout). It was
  sized for the 12.2 fF the comparators' layout put there before their trim
  was made smaller; what is there now is 4% less, and the lane's bench runs
  the two layouts as they are. From the layouts the least difference between
  a right template and a wrong one is 54 mV, where the twins have 53 mV.

**On a slow link** it was the benches that had to change, not the circuit.
They read a set's bit four and a half symbols after its strobe, which at 4
Gb/s is while the flip-flop has it (its clock takes a symbol and more to
come through) and at 200 Mb/s is when it has had the next one for two
nanoseconds: the selection's bench had 25 bits of 52 wrong on a circuit
that had none. They tried strobes from 266 ps before the
integrators stop to 31 ps before, the span the clock buffers' delay makes
right at 4 Gb/s and no part of a hold of 625 ps. And they gave the
comparators a clock with an edge of a tick, 312 ps. Now a bit is read
shortly after its flip-flop's next clock at any rate, a slow link's strobes
go to the end of its hold, and the clock's edge is a cell's; at 4 Gb/s all
three are what they were. At 200 Mb/s (`pgrin twin d2d cmp`, after `dint`
and `drv`) a comparator decides 2.5 mV and more at the three corners, with
its verdict out 196 ps after its clock for 100 mV (304 ps slow, 129 ps
fast); the offsets are 23 mV rms as they come and 3.6 mV rms calibrated, as
at 4 Gb/s; and the selection's bench has every bit and tag right at the
three corners. In the lane, with the line from the driver's twin and the
four integrators' twins, every bit and tag is right with the comparators'
clock anywhere from 179 ps before the integrators stop to 650 ps after (60
bits at each of 16 positions, the typical corner), the least difference at
the comparators 79 mV. The comparators, the selection and their clock
buffers take 0.16 mW there. That is as twins: the layout is the one drawn
for 4 Gb/s and has not been run at this rate, nor has this lane at the
slow and fast corners.

Not circuits yet: the reference of the offset comparators is an ideal
source, the two clock phases come from outside, and nothing finds a
comparator's code or writes it; the benches write the code a calibration in
simulation found.

What exists of a lane in transistors takes, at 4 Gb/s and each from its
layout: the serializer's tree 1.49 mW, the line driver 0.50 mW, the four
integrators 2.14 mW, the comparators with their trims and the selection 4.24
mW (3.24 mW as a twin) and the deserializer's tree 1.31 mW. That is 9.7 mW,
2.4 pJ for a bit. Not in that sum, because not built: the generators of the
expected waveforms, a timing generator for this rate, the delay and the
alignment loops, what calibrates the comparators, a second deserializer for
the tags, the clocks' distribution, the references and the supplies.

### The serializer's tree as SG13G2 standard cells, and its layout

`pgrin twin DIR tree` writes the tree of a `--ser tree` link as the PDK's own
standard cells (`sg13g2_stdcell`), cell for cell what `<name>_tree.v`
describes: two flip-flops, a latch and a multiplexer for each 2:1 cell, and a
flip-flop with an inverter for each divided clock (two flip-flops for the
first, as below). It runs it on ngspice
with the cells' transistor netlists and the PDK's models. The words come
from a shift register with feedback, in cells of its own on a supply of its
own, clocked by the tree's word clock as the testbench's words are; the bits
that come out are read back as that register's words, each of which has to
be the one that follows the one before.

With `--layout` it also lays the tree out and runs the circuit extracted
from the layout:

- **Place and route**: OpenROAD with the PDK's LEF and Liberty files. The
  cells go in as they are: nothing is resized or buffered and no clock tree
  is made, since the netlist's own buffers are the clock's. The rows' supply
  rails are on Metal1, joined by straps on Metal4; signals are on Metal2 and
  Metal3.
- **Extraction**: layopt, a layout extractor of ours in pure Python (not in
  this repository: `PGRIN_LAYOPT` says where it is). It flattens the routed
  design with the cells' own GDS, recognizes the transistors from the
  geometry and follows every net's wiring. What it finds is compared with
  the twin's netlist, device for device.
- **The extracted circuit**: the transistors on the PDK's wrappers, each
  finger on its own nodes as its share of the transistor it is a finger of,
  source and drain as drawn; every conducting rectangle a node, with the
  resistance of the wire and the vias between them and each one's
  capacitance to the substrate.
- **Stream out**: KLayout writes the GDS and a picture, and runs the PDK's
  design-rule deck on it (without the density rules, which a block this
  small cannot meet alone).
- **The PDK's own LVS**: IHP's KLayout deck on that GDS against the
  netlist's transistors, as for the twins drawn in rows (see Layouts of the
  transistor twins): a second opinion on what layopt found, from a tool
  that is not ours.

For 8-bit words at 4 Gb/s (`pgrin gen --rate 4G --process sg13g2 --word 8
--ser tree`):

![The 8-bit tree placed and routed on SG13G2: ten rows of standard cells, the pins along the lower edge](docs/tree_layout_sg13g2.png)

| | as cells | from the layout |
|---|---|---|
| what it is | 40 cells: 17 flip-flops, 7 latches, 7 multiplexers, 6 buffers, 2 inverters and a tie cell, which cover 1261 um2 | the same cells placed and routed: 43.7 x 43.7 um (1910 um2), its rows 86% cells, 1123 um of wire |
| checks | | routed with no violations; clean on the PDK's KLayout design rules (density left out); the 800 transistors extracted are the netlist's, net for net, and by the PDK's own LVS too; 376 fF of wiring |
| at 4 Gb/s | serializes; the eye is 193 ps of the 250 ps wide and 1.20 V high | serializes; the eye is 184 ps of the 250 ps wide and 1.19 V high |
| supply at 1.2 V | 1.26 mW, 0.31 pJ a bit | 1.49 mW, 0.37 pJ a bit |
| faster | serializes at 6 Gb/s (eye 104 ps of 167 ps), the fastest tried | serializes at 5 Gb/s (eye 132 ps of 200 ps), not at 5.5 |
| slow corner (ss transistors, 1.08 V, 125 C) | does not serialize at 4 Gb/s; does at 3 (eye 246 ps of 333 ps) | does not serialize at 4 Gb/s; does at 3 (eye 229 ps of 333 ps) |
| fast corner (ff transistors, 1.32 V, -40 C) | serializes; eye 216 ps wide | serializes; eye 210 ps wide |

A bit at 4 Gb/s is 250 ps, and a flip-flop of this library takes 160 ps from
its clock to its output with next to nothing to drive and 250 ps with a
stage's worth of clock pins on it. Three things are therefore in the twin
that the Verilog has no use for:

- **The clock is taken at three taps, a buffer apart.** The path with least
  time runs from the first divider through stage 2's multiplexers to stage
  1's flip-flops: 400 ps of the clock's 500. The divider has the earliest
  tap and those flip-flops the latest, which gives that path 130 ps more.
  Stage 1's latch has the middle one, so that its output changes after the
  multiplexer has left it and well before it comes back. A first version,
  with one buffer between the divider's clock and those flip-flops' and the
  divider driving all of stage 2, serialized at 4 Gb/s and failed at 4.5.
- **Stage 2's multiplexers are switched by the divider itself**, and what
  else that clock drives is on a buffer.
- **The first divider is two flip-flops with one input.** A divider is a
  flip-flop with its output inverted to its input, and the first has one
  period of the clock to go round that loop. One flip-flop goes round it
  with only the inverter to drive; the other, given the same input, drives
  the divided clock's loads. This came from the layout: as cells alone, one
  flip-flop doing both serialized up to 5.5 Gb/s, but with the layout's
  wires on it the circuit extracted from the layout worked at 4 Gb/s and at
  5 lost count, its word clock coming every 10 bits.

What then sets the limit as cells is the last flip-flop, which has half a
period of the clock to bring out its bit before the multiplexer turns to it.
From the layout it is the divided clock again: at 5.5 Gb/s the word clock
comes every 9.4 bits and not every 8. The eye is some 60 ps short of the bit
at every rate, and that is the multiplexer's: it answers its select 110 to
160 ps after the edge, according to which way it turns and which way the
output goes.

The shift register it replaces, mapped to the same cells by yosys (26 cells,
789 um2, no layout), serializes up to 1.3 Gb/s for 0.69 mW and fails at 1.4.

What the extracted circuit leaves out: capacitance between neighbouring
wires (every wire's capacitance is to the substrate: the LEF's figures for
the metals, the PDK's Magic extraction file's for polysilicon over field),
the resistance of the supply rails, and any error in the clock's two halves,
which are exactly equal here. Nothing drives a pad from it: its output has
5 fF on it. The framer of a repair is logic at the word rate and has not
been mapped to cells.

### The deserializer's tree and the pattern generator in the same cells

`pgrin twin DIR dtree` writes the tree of a `--des tree` link as the same
standard cells, cell for cell what `<name>_dtree.v` describes: a latch and
two flip-flops for each 1:2 cell, and a flip-flop with an inverter for each
divided clock. `pgrin twin DIR pat` writes the pattern generator of a
`--pattern` link together with the serializer's tree it sends through, as
one block: the flip-flops that hold the pattern, an exclusive-NOR gate for
each bit of the next word, and the tree's cells as above. A clock at half
the bit rate and a reset go in, and the pattern comes out a bit at a time.
`--layout` lays each out and extracts its circuit as for the serializer's
tree.

Each has a bench of its own on ngspice. The deserializer's bits come from an
ideal source, a pseudo-random sequence with edges as long as the clock's,
and its clock is ideal too: the words it gives, read on the falling edge of
its word clock, have to be that sequence, each where the one before left
off. At the rate it is run eight times, with the clock's edge at each eighth
of the bit, which says where in a bit the edge may be. The pattern generator
needs no source: every bit that comes out has to be the inverse of the sum
of the two that make it.

For 8-bit words at 4 Gb/s (`pgrin gen --rate 4G --process sg13g2 --word 8
--ser tree --des tree --pattern 7`):

| the deserializer's tree | the pattern generator with the serializer's tree |
|---|---|
| ![The 1:8 tree placed and routed on SG13G2: rows of standard cells, the pins along the lower edge](docs/dtree_layout_sg13g2.png) | ![The pattern generator and its 8:1 tree placed and routed on SG13G2](docs/pat_layout_sg13g2.png) |

The deserializer's tree, 1:8:

| | as cells | from the layout |
|---|---|---|
| what it is | 31 cells: 17 flip-flops, 7 latches, 3 buffers, 3 inverters and a tie cell, which cover 1121 um2 | the same cells placed and routed: 41.4 x 41.4 um (1717 um2), its rows 89% cells, 919 um of wire |
| checks | | routed with no violations; clean on the PDK's KLayout design rules (density left out); the 692 transistors extracted are the netlist's, net for net, and by the PDK's own LVS too; 326 fF of wiring |
| at 4 Gb/s | deserializes: 24 words read, each where the one before left off | deserializes: 24 words read, each where the one before left off |
| supply at 1.2 V | 1.09 mW, 0.27 pJ a bit | 1.31 mW, 0.33 pJ a bit |
| the clock's edge may be | anywhere from 0.125 to 0.875 of a bit after the bit begins: over 188 ps of the 250 ps | anywhere from 0.125 to 0.75 of a bit after the bit begins: over 156 ps of the 250 ps |
| faster | deserializes at 6 Gb/s, the fastest tried | deserializes at 5 Gb/s, not at 5.5 |
| slow corner (ss transistors, 1.08 V, 125 C) | does not deserialize at 4 Gb/s; does at 3 | does not deserialize at 4 Gb/s; does at 3 |
| fast corner (ff transistors, 1.32 V, -40 C) | deserializes | deserializes |

The pattern generator (the sequence of 2^7 - 1 bits) with its 8:1 tree:

| | as cells | from the layout |
|---|---|---|
| what it is | 57 cells: 25 flip-flops, 7 latches, 7 multiplexers, 8 exclusive-NOR gates, 6 buffers, 3 inverters and a tie cell, which cover 1776 um2 | the same cells placed and routed: 51.1 x 51.1 um (2613 um2), its rows 92% cells, 1498 um of wire |
| checks | | routed with no violations; clean on the PDK's KLayout design rules (density left out); the 1138 transistors extracted are the netlist's, net for net, and by the PDK's own LVS too; 522 fF of wiring |
| at 4 Gb/s | sends its pattern; the eye is 193 ps of the 250 ps wide and 1.20 V high | sends its pattern; the eye is 186 ps of the 250 ps wide and 1.19 V high |
| supply at 1.2 V | 1.47 mW, 0.37 pJ a bit | 1.77 mW, 0.44 pJ a bit |
| faster | sends its pattern at 6 Gb/s (eye 104 ps of 167 ps), the fastest tried | sends its pattern at 5 Gb/s (eye 133 ps of 200 ps), not at 5.5 |
| slow corner (ss transistors, 1.08 V, 125 C) | does not send its pattern at 4 Gb/s; does at 3 (eye 246 ps of 333 ps) | does not send its pattern at 4 Gb/s; does at 3 (eye 232 ps of 333 ps) |
| fast corner (ff transistors, 1.32 V, -40 C) | sends its pattern; eye 216 ps wide | sends its pattern; eye 211 ps wide |

As in the serializer's tree, the clocks are taken where each path has its
time:

- **Stage 1 has the clock through a buffer, and the first divider has it
  inverted from the pin**, a buffer's delay earlier. Stage 2 is clocked by
  that divider and so takes stage 1's two streams about half way between
  their changes, with a bit's time on either side; each later divider is
  clocked by the inverter of the one before, and changes while the stage
  before holds its outputs.
- **The first divider is two flip-flops with one input**, as in the
  serializer's tree: one goes round the loop that divides, and the other
  drives stage 2.

The first cell takes a bit in a flip-flop on the clock's rising edge and the
next in a latch as the clock falls, both a buffer's delay after the edge at
the pin. As cells the words are right with that edge anywhere from an eighth
to seven eighths of the way through the bit, and with the layout's wires
from an eighth to three quarters, 156 ps of the 250; with the edge on the
bit's own boundary they are wrong. Whatever makes the bits has to put the
edge there: in the model the decision block does, half a symbol after each
decision.

What gives out first from the layout is the first divider, as in the
serializer's tree: at 5.5 Gb/s the extracted circuit's word clock comes
every 12 bits and not every 8, though as cells alone the tree still counts
at 6 Gb/s, the fastest tried. Its loop's inverter has more to drive here
than there: both of the first divider's flip-flops and the next divider's
clock. The slow corner at 4 Gb/s fails the same way.

The pattern's flip-flops step on the falling edge of the tree's word clock,
half a word from where the tree takes the word, and the gates between them
have the rest of the word's time, so the pattern generator is as fast as its
tree: from the layout its word clock, too, loses count at 5.5 Gb/s. It is 17
cells more than the tree alone: eight flip-flops, eight gates and the
inverter that clocks them. From the layouts that is 0.28 mW more at 4 Gb/s,
1.77 mW against the tree's 1.49, and 700 um2 more of block. A longer pattern
is more flip-flops: the sequence of 2^31 - 1 bits holds 31 where this one
holds 8, which makes 82 cells and 2932 um2 of them (not laid out).

What these leave out, beyond what the serializer's tree leaves out: the
deserializer's bits and its clock are ideal here. In a receiver they come
from the decision circuit and the timing generator, and how well those
place the clock's edge in the bit is not known: the two have not been run
together. The receiver has a second tree for the "dubious" tags, which doubles
the first's figures. The pattern generator has no checker at the other end:
the testbench checks what is received.

### The timing generator as a delay-locked loop of the same cells

`pgrin twin DIR tgen` writes the timing generator of a link as standard
cells. The block counts sixteen ticks from each edge of the delayed symbol
clock. At 200 Mb/s a tick is 312 ps, a few gates' delay, and there is no
clock at sixteen times the rate to count with: the ticks are the taps of a
delay line as long as the symbol, and a loop keeps it that long.

```sh
./pgrin gen --name d2d --rate 200M --process sg13g2 --length 2m --word 8 --ser tree --des tree --bidir --t-edge 50p
./pgrin twin d2d tgen --layout
./pgrin check d2d --twin tgen     # the link, with the block's edges where the twin's are
```

It is made for a tick its stages can be at every corner, 250 to 400 ps: a
link of 156 to 250 Mb/s. For another, `pgrin twin` says so and runs nothing.

**The line** is sixteen stages, a tick each. A stage has four paths from
its input to its output, each behind a gate, and one of them is open: the
gate alone, or the gate and one, two or three delay cells. On ngspice a
stage is 133, 254, 440 or 620 ps long at the typical corner, 210 to 983 ps
at the slow one and 88 to 412 ps at the fast one, so that a tick of 312 ps
lies between two of its paths at every corner. The gates are on the stage's
input: only the open path moves, and a stage's paths are changed while its
input is low, when no gate passes anything: on the falling edge of the
stage's own output, when what goes down the line has left it. A change
never makes an edge.

**The loop** compares the end of the line with the line's input a symbol
later, each through one more stage: a fine one, of eight paths 70 ps apart.
The input's fine stage is left at its middle. The loop works the line's, and
once it has locked that is all it works: a loop that only knows early from
late has to keep stepping, and it steps the fine stage, which no tick goes
through. When the fine stage comes within two steps of an end of its range,
one coarse stage is made a path longer or shorter and the fine stage goes
back to its middle. The coarse steps are spread along the line, each stage
on one of two neighbouring paths, in an order that keeps any run of stages
near its share and takes the line's first stages last.

**What goes down the line** is not the clock but a pulse that the clock's
rising edge starts and the line's own fifth tap ends. It is five stages and
two gates long whatever the clock's shape and whatever the line's length
while the loop is still finding it. It is not the same length all the way
down: a stage is slower for a falling edge than for a rising one, by 15 to
50 ps at the typical corner and by up to 100 ps at the slow one, so the
pulse is longer at each tap than at the one before, and by the line's end
half as long again. The flip-flop that starts it is held reset from the
fifth tap's rise to the seventh's, and takes a 0 from the clock if the line
is high from end to end, so that such a line empties itself.

**The outputs**, `rst`, `en`, `smp` and the three sets of eight template
phases, are each one tap's rising edge to a later one's of the same pulse:
a gate that is high while one tap is and the later one is not. Only rising
edges place an output's edges, and the gate is made so that its two edges
take as long from their taps: an inverter of the output's own on the first
tap and a buffer of its own on the second, into a NOR, so that a template
phase ends as the next one, cut from the same tap, begins (within 10 ps at
the three corners). The first tap has to be high still when the
second rises, so a window is four ticks at most; a longer one is several,
each begun before the last ends, and an OR of them; and one of more than
half the symbol, the integration's twelve ticks, is made as the four it
leaves: high except from its end to its beginning. A window that runs past
the symbol's end ends on a tap past the line's end, for which the line has
three more stages, copies of its first three, that only the outputs take.
Which tap is tick 0 is the generator's `coarse`, and here it is wiring.

**The controller** is logic: Verilog that pgrin writes
(`tgen_sg13g2.controller_verilog()`), synthesised once onto the library
with yosys and kept with the generator
(`peregrine/twin/tgen_ctl_sg13g2.json`), so that building a twin needs no
synthesis tool. From reset the line is at its shortest and is lengthened a
coarse step every two symbols until the detector says "long"; then the fine
stage takes over. It only ever comes to the symbol from below: the detector
knows where the line's end is among the clock's edges and no more, and a
line a symbol and a third long reads as short again. **For test** the loop
can be put aside (`ovr`) and the line held at a code given on pins (`ovc`,
`ovf`), with the detector's verdict on a pin (`early`).

As cells it is 758 of them, 9447 um2, 375 of them the controller, and it
is run on ngspice at the three corners (5778 transistors). A run of the
loop from its reset is four to six hours of ngspice, so the twin is
measured with the line held: the setting the loop would rest on is found by
the loop's own rule, a run of twelve symbols a step, and the outputs are
read there. The runs from reset were made on the version before this one,
which has the same line, loop and controller and other gates on its
outputs: there the two ways of measuring agree to the picosecond.

| 200 Mb/s, a tick of 312 ps | typical | slow (ss, 1.08 V, 125 C) | fast (ff, 1.32 V, -40 C) |
|---|---|---|---|
| the loop rests on coarse code (0 to 48) | 22, between fine settings 4 and 5 | 11, between 2 and 3 | 35, between 4 and 5 |
| every output has one pulse a symbol | yes | yes | yes |
| its edges from their places, the delay all share taken out | within 154 ps (0.49 tick), 70 ps rms | within 259 ps (0.83 tick), 125 ps rms | within 84 ps (0.27 tick), 39 ps rms |
| a phase's end from the next one's beginning, both cut from one tap | under 6 ps | under 6 ps | under 6 ps |
| the line's end from the next pulse's beginning | 103 ps after it (0.33 tick) | 288 ps (0.92 tick) | 28 ps (0.09 tick) |
| supply, the line held | 1.30 mW | 0.96 mW | 1.76 mW |
| the clock high for 30% and for 70% of the symbol | the same code, edges within 154 ps | | |
| the loop from its reset (the version before) | locks in 595 ns; over the 89 symbols after, every output has its pulse and its edges move 0.06 ps rms from symbol to symbol; 1.08 mW | locks in 515 ns; 85 symbols, 0.09 ps rms; 0.78 mW | locks in 824 ns; 103 symbols, 0.04 ps rms; 1.48 mW |

![The timing generator placed and routed on SG13G2: twenty-eight rows of standard cells, 113 um square](docs/tgen_layout_sg13g2.png)

The layout is 112.7 x 112.7 um, 12695 um2, with 13.4 mm of wire, no
routing violation, clean by the PDK's design rules, and the PDK's LVS finds
the twin's netlist in it; the circuit extracted from it has 3.1 pF of
wiring to the substrate and 125 thousand pieces of wire resistance. It is
run as the cells are, with the line held (a run is some 35 minutes of
ngspice), and not from its reset:

| from the layout, 200 Mb/s | typical | slow | fast |
|---|---|---|---|
| the loop rests on coarse code | 18, between fine settings 2 and 3 | 6, between 2 and 3 | 29, between 4 and 5 |
| every output has one pulse a symbol | yes | yes | yes |
| its edges from their places, the delay all share taken out | within 192 ps (0.62 tick), 86 ps rms | within 301 ps (0.96 tick), 138 ps rms | within 142 ps (0.45 tick), 56 ps rms |
| a phase's end from the next one's beginning, both cut from one tap | within 33 ps, all but two within 12 ps | within 52 ps | within 19 ps |
| the line's end from the next pulse's beginning | 241 to 286 ps after it (0.8 to 0.9 tick) | 345 to 426 ps (1.1 to 1.4 tick) | 51 to 78 ps (0.2 tick) |
| supply, the line held | 1.56 mW | 1.13 mW | 2.07 mW |
| the clock high for 30% and for 70% of the symbol | the same code, edges within 192 ps | | |

The wires make the line longer, so the loop rests four to six codes lower
than as cells, and the line's end comes later after the next pulse's
beginning. They also differ from output to output, which the cells' run
has nothing of: a phase no longer ends within 6 ps of the next one's
beginning.

They set the range too. Held at its shortest at the slow corner, with the
fine stage at its middle, the layout's line is shorter than a symbol of
250 Mb/s and longer than one of 260 Mb/s (a stage of the cells alone is
210 ps there, some 35 ps less); with the fine stage at its end it is still
shorter than a symbol of 284 Mb/s, which would leave the loop nothing to
work with. Held at its longest at the fast corner it is longer
than a symbol of 156 Mb/s. Hence 156 to 250 Mb/s.

**In the link** the twin stands by its edges. It is some 5700 transistors,
and ten symbols of it are a quarter of an hour of ngspice, so `pgrin check
DIR --twin tgen` does not put it in the link: it runs the link's model with
the timing generator's block rewritten to have each edge of each output
where the twin's run had it (from the layout's circuit if that was run).
What all the edges are late by together is left out, since a receiver takes
that up where it finds its window. The block is written to do three things
the block it stands for does, each of which the link turned out to need:
every edge is timed from the clock's edge of its own symbol (the receiver's
delayed clock moves by some 15 ps from symbol to symbol while the timing
loop is at work), a second crossing of the clock's threshold is not taken
for a second symbol, and until the clock's first edge the integrators are
held empty. With every edge in its place it gives the link without it: the
timing loop rests within a tenth of a picosecond of where it does then.

With the edges of the twin's cells no bit is wrong and none is tagged, at
any of the three corners. At the typical corner the link passes with its
timing loop 6.5% of a symbol from where the design has it and its amplitude
loop 7.0% off; at the fast corner with 2.3% and 1.5%. At the slow corner
the loops are 13.5% and 15.6% off, which is more than the check allows.
With the edges of the layout's circuit no bit is wrong or tagged either,
and the link passes at the fast corner (4.0% and 4.2%); at the typical
corner the loops are 10.8% and 14.6% off and at the slow one 13.5% and
19.6%, both more than the check allows.

- **What is left is at the symbol's end.** The line is not exactly a symbol
  long. The loop holds its end, through the fine stage, on the next pulse's
  beginning through the other fine stage, as a flip-flop sees the two: so
  the line is longer than the symbol by that flip-flop's set-up time, and
  by what the fine stage is under its middle where it rests. That is 103 ps
  at the typical corner, 288 ps at the slow one and 28 ps at the fast one
  as cells, and with the layout's wires up to 286, 426 and 78 ps (the
  tables). A window that ends on the line's last taps and the next,
  which begins on the next pulse's first, then overlap by that much once a
  symbol, in each set of phases; and the block that makes an expected
  waveform, a sum of levels each times its phase, gives two levels at once
  there. With every phase made to end where the next begins, the same run
  passes at the three corners, the timing loop 0.8%, 2.9% and 1.4% of a
  symbol off and the amplitude within 0.2% (with the layout's edges 0.4%,
  1.8% and 0.4%).
- **What was there before.** The outputs' gates had their rising edge 70 ps
  later than their falling one (an inverter more, and the slower way
  through the gate), which left a gap between every two phases: the timing
  loop was 18% off at the typical corner, at the end of its range at the
  slow one and 7% off at the fast one. Made as they are now, a phase ends
  within 6 ps of the next one's beginning wherever both are cut from the
  same tap.
- **Uneven ticks cost the 1 to 3%.** At the slow corner a stage is 205 or
  390 ps, a third less or a quarter more than a tick, and eleven of the
  sixteen are the longer where the loop rests: within a pulse a template's
  level lasts anything from 1.6 to 2.6 ticks where it should last two, and
  still no bit is wrong. A model of the line (its stages' delays, the order they are
  lengthened in, a gap) put through the same run agrees with the twin's
  edges where the gaps were in (17.6% and 7.6% against 17.9% and 7.4%); by
  it, eight paths a fifth to a quarter apart in place of these four would
  leave 1.5% at most. That has not been built.

That overlap is a fault only of generators that add. The block as written
gives the sum of its levels, each times its phase, and with two phases high
it gives two levels at once, which no circuit would. A string of resistors
with a switch for each phase gives, while two switches are closed, a level
between the two; `--levels mean` has the blocks give the mean of the levels
whose phases are high, which is the same as the sum wherever one phase is
high at a time:

```sh
./pgrin check d2d --twin tgen --levels mean
```

With that and the edges of the twin's cells the link passes at the three
corners, the timing loop 1.1% of a symbol from its place at the typical
corner, 2.9% at the slow one and 1.6% at the fast one, and the amplitude
loop within 0.3%. With the edges of the layout's circuit, which the command
takes once the layout has been run, it passes at the three corners too:
0.4%, 1.8% and 0.4%, the amplitude within 0.2%. So the generators of the
expected waveforms have to be of that kind, as their twin is (the next
section, where the link is run with it), or the line has to be a symbol
long: by
the fine stage put inside its last stage, with the flip-flop's set-up time
made up on the way to it, or by a window whose beginning is the pulse's, so
that the overlap falls where the integrators are being emptied (which asks
the clock, and not the taps, to be turned round).

The same run with edges made up says how much of each the link takes. With
every tap put up to four tenths of a tick from its place, and each window's
two edges those of its two taps, as a delay line with no gaps gives them,
no bit is wrong or tagged and the timing loop rests within about 1% of a
symbol of where the design has it. With each output's edges out of place on their
own by a tenth of a tick (31 ps), every bit is still right but the timing
loop is 8 to 11% of a symbol off, and with a twentieth of a tick 4 to 6%.
The windows that try the data a tick early and a tick late are the same
windows a tick apart when they are cut from the same taps, and the loop
balances the one against the other; gates, buffers and wires that differ
from output to output, or from an output's rising edge to its falling one,
undo that.

What the twin showed, each found on ngspice and then put into the logic
bench (`tests/test_tgen.py`), which now has a falling edge slower than a
rising one, the clock's way to the line, the selects' way to the stages and
the outputs themselves, counted:

- **A window must be cut from one pulse.** The first version made a window
  that runs past the symbol's end from a tap near the line's end and an
  early tap of the next pulse. By the line's end the pulse is 0.6 to 0.8 ns
  longer than at its input, so the late tap was still high when the early
  one had fallen again, and the gate made a second pulse in every symbol.
  Hence the three stages past the line's end, and the long window made as
  what it leaves.
- **A stage's paths change when the pulse has left it, not so many ticks
  after it came.** The first version changed them on the rising edge of a
  tap twelve or thirteen stages on. For the second half of the line that is
  an early tap of the next pulse, three stages before the stage's own input
  rises: time enough once the line is a symbol long, and less than the
  selects take while it is still at its shortest. Each stage, and each of
  the three past the end, now has its own clock, the falling edge of its
  own output.
- **The pulse's flip-flop must be free again long before the next clock.**
  The second version held it reset for as long as the fifth tap was high.
  At the slow corner the pulse is 2.2 ns at the line's input and 2.6 ns at
  that tap, and the reset ended after the next clock's edge while the line
  was still 65 ps short of the symbol: every other pulse was lost, and the
  loop could not have locked. It is reset over two stages now, whatever
  the pulse's length.
- **Which stages are lengthened first matters to the pulse.** Its length is
  that of the line's first five stages, and the order that lengthens the
  line from its input makes four of those five long where the loop locks at
  the slow corner. The order now runs from the line's end.
- **An output's two edges have to take as long**, and the link's run, not
  the bench, showed it: every output had its pulse and its edges were
  within a tick, and the gaps of 70 ps between the phases still moved the
  link's timing loop a fifth of a symbol.
- **The outputs' gates belong on the taps' buffers.** On the stages' own
  outputs, where they were tried first, they are not the same number on
  every stage, and the ticks were less even for it: edges within 227 ps at
  the typical corner where the line's own paths give 154.

What this is not:

- **In the link, as transistors.** It is run on a bench of its own: a clock,
  a reset, 10 fF on each output. What the link is run with, and the
  generators' twin with it, is the block with the twin's edges (above),
  which has what the twin's run measured and nothing it did not: no edge
  that moves from symbol to symbol, no start.
- **Even ticks, or good enough for the link at every corner.** A stage is
  on one of two paths some 120 to 190 ps apart, so a tick is one of two
  lengths, and the line as a whole is off by what the fine stage is from
  its middle. The table says how far the edges are from their places, and
  the link's run what that costs: 1 to 3% of a symbol in where the timing
  loop rests, and more for the line's end not being where the next pulse
  begins.
- **Moving the window.** `coarse` is the generator's value. A receiver that
  has to find its window, or follow a transmitter whose clock is not its
  own, has to turn the taps round; that is not built, and neither is the
  delay ahead of this block that the timing loop works.
- **Cheap.** A delay line of standard cells burns what its gates burn at
  every edge. A line of cells drawn for the purpose, starved of current,
  would take a fraction of it.

### The expected-waveform generators as two strings of resistors and switches

`pgrin twin DIR pred` writes a link's expected-waveform generators, all of
them, as one circuit. A generator's block gives a level for each of eight
phases, the levels steps of 7.9 mV, all of them scaled by the gain control
and, a symbol about, 4% up or 4% down (the dither the amplitude loop works
by). The circuit is what the timing generator's twin asked for: switches
on a string of resistors, which leave an output between two levels while
two phases are high, where the block adds them.

```sh
./pgrin twin d2d pred
./pgrin check d2d --twin pred                 # the link, the twin in the four blocks' place
./pgrin check d2d --twin pred --twin tgen     # and the timing generator's edges where its twin's are
./pgrin check d2d --twin pred --drawn 1020    # the twin with every part's error drawn, as the bench ran seed 1020
```

It is made for a tick of 220 ps or more and for levels that are steps
(`--template-bits`). For another link `pgrin twin` says so.

**A buffer** holds the top of the strings on the gain control, which is a
capacitor of tens of femtofarads at about half the supply: an NMOS pair, a
PMOS mirror, and a PMOS to the strings that is the mirror's device
nineteen times over, as the strings' current is to half the pair's, so
that its gate stands where the mirror's does and the pair is balanced. A
capacitor of 0.5 pF from that gate to the strings' top keeps the loop
steady, and 1 pF from the top to ground takes what the switches put there.

**Two strings**, of 73 and of 79 units of 165 ohm (a piece of the PDK's
polysilicon resistor 2 um wide and 1 um long), go from that top to ground.
A level's tap is as many units up as its code: this link's are 15, 19, 31
and 36. A tap of the shorter string is 1.082 of the same tap of the
longer, which is the dither's two halves, and each level has a line that
one switch puts on its tap of the one string and another on its tap of
the other. Nothing that settles slowly takes part in the dither, which
has to be over in the two ticks for which the integrators are held empty:
both strings carry their current all the time. The units being whole, the
levels are all 0.4% low; that, and what the buffer is off by, the link's
amplitude loop takes up.

**A generator** is eight switches, one for each phase, from that phase's
level's line to the output: 32 for the four, 49 transistors in all with
the buffer's and the dither's. They are 1 um wide and no wider. A gate's
edge puts on a line a charge its width sets, and a line with its outputs
is some tens of femtofarads: with switches of 2 and 4 um the lines were
40 to 70 mV out after each change of the dither and not back when the
integrators began.

On ngspice, ten symbols with the phases as the block's and 20 fF on each
output (a run is two seconds):

| 200 Mb/s | typical | slow (ss, 1.08 V, 125 C) | fast (ff, 1.32 V, -40 C) |
|---|---|---|---|
| an output from the block's, a window's mean, as a share of the highest level | within 1.3% | within 1.6% | within 1.1% |
| all the outputs together | 0.6% low | 0.7% low | 0.6% low |
| the dither (the block's is 4% each way) | 3.6% | 3.4% | 3.6% |
| the strings' top from the gain control | 0.5 mV | 1.0 mV | 0.2 mV |
| supply | 115 uA: 138 uW | 124 uW | 153 uW |
| with the phases where the timing generator's layout has them | within 1.3% | within 1.9% | within 1.3% |

What an output is short of is a change of level that is not over. The
taps share their strings, so the lines' capacitances add: a line comes to
a new level with a time constant of some 330 ps. The generator of a
rising edge goes from 31 steps to 36 after its first phase, inside the
window. The dither changes 0.5 ns before the integrators begin, and a
fifth of its step, 5 mV at the highest level, is still to come then; the
switches' own charge pushes every line up some 4 mV at the change, so in
the integrators' first tick a level is 1 mV from its place where the
dither went up and 10 mV where it went down. Over a window that makes the
dither 3.6% where the strings' is 4.0%. Strings of half the resistance
leave about half of it (5 mV where it was 10, the dither 3.8%) for 253 uW
in place of 138, and were not taken. The buffer follows the
gain control within 1% from 0.36 V to 0.97 V; after a step of 30 mV the
strings' top is within 3 mV of its place in 17 ns, and does not ring.

**In the link** (`pgrin check d2d --twin pred`) the receiver is given the
one block in the four's place. Every bit is right, and the link passes
with the timing loop 0.8% of a symbol from where the design has it and the
gain control 0.8% above, which is the levels' 0.6% taken up. With the
timing generator's edges as well, from its layout's circuit, it passes at
the three corners:

| the link with the generators' twin and the timing generator's edges of its | typical corner | slow | fast |
|---|---|---|---|
| wrong or tagged bits of 450 | none | none | none |
| the timing loop from the design's | 0.9% of a symbol | 2.7% | 0.6% |
| the gain control from the design's | +0.7% | +0.6% | +0.8% |
| with the driver's and the four integrators' twins in the link too: the timing loop | 0.9% | 0.8% | 0.9% |
| and the gain control | +0.6% | +1.5% | +0.6% |

(The corners are those of the timing generator's run. In the link the
twins' own transistors are the typical corner's; the generators' corners
are in the table before.) With the driver's, the integrators' and the
generators' twins and the block's own ticks the timing loop is 0.3% from
the design's and the gain control 1.1% above. That is the driver, the
generators and the integrators as transistors and the ticks as a layout
made them; the comparators, the delay and the alignment loops are still
their blocks there.

As the blocks are written the same edges left the loops 11 to 20% off at
the typical and slow corners (above). In this link the phase that ends on
the line's last taps and the one that begins on the next pulse's first
are of one level in every generator, so the switches leave the output
where it is while both are closed; where they are of two, it is between
them, which is what `--levels mean` has the blocks do.

A 200 Mb/s link that goes one way only has other levels: none at all for
a 0 after a 0, which is ground itself and needs no line, and up to 50
steps, with three changes of level in the generator of a rising edge. Its
twin's outputs are within 1.6%, 2.1% and 1.3% at the three corners, and
the link passes with it; with phases made to overlap by nine tenths of a
tick across a change of level it passes too, the timing loop within 3% of
a symbol of its place, where the blocks as written leave it more than
twice as far off (`tests/test_pred.py`).

**With parts that are not alike.** A build also runs thirty-two twins at
each corner in which every transistor, every piece of the strings and each
capacitor has an error of its own. A transistor's threshold, gain, width
and length are off as the PDK's mismatch models have them for its size; a
piece of a string is off by the PDK's figures for its polysilicon resistor
(1.2% for a unit of 2 um by 1 um, and less by the root of the units in a
piece), and a capacitor by its figure for one of its area:

| 32 twins, 200 Mb/s | typical | slow | fast |
|---|---|---|---|
| all the outputs together, from the block's | 0.9% rms about -0.5%; from -2.7% to +0.7% | 0.9% rms about -0.6%; -2.8% to +0.6% | 0.8% rms about -0.5%; -2.6% to +0.8% |
| the strings' top, from one twin to the next | 5.0 mV rms | 5.1 mV | 5.0 mV |
| one output against the others, of the highest level | 0.05% rms; at the most 0.12% | 0.05%; 0.12% | 0.05%; 0.12% |
| the dither (the twin as drawn: 3.6%, 3.4%, 3.6%) | 3.4% to 3.7% | 3.2% to 3.5% | 3.4% to 3.7% |

All 96 ran. (A sigma from thirty-two twins is good to an eighth of itself:
128 at the typical corner gave 1.0% and 5.8 mV for the first two rows.)
The first two rows are the buffer: its pair and its mirror are some 5 mV
rms from balance, and the strings' top is that far from the gain control,
so every level is 0.9% rms from where the control would have it. The gain
loop takes that up, its control as far the other way, where the check
allows a link with twins in it a tenth. What it cannot take up is one
output against another, and that is a twentieth of a percent of the
highest level: the resistors', a tap being tens of units from either end
(with the transistors' errors alone, in runs made before the resistors'
were added, it was 0.01 to 0.02%). The two strings being two, the
resistors also make the dither up to a twentieth of itself larger or
smaller.

**In the link with its parts' errors.** The errors are drawn by `pgrin`,
each part's from the seed and the part's name, and written into the
netlist: a seed is one twin on ngspice and on VACASK, and `pgrin check
d2d --twin pred --drawn SEED` puts in the link the twin that the bench ran
with that seed (a build's thirty-two are 1001 to 1032). Of the typical
corner's thirty-two, the one whose levels are lowest together, the one
whose are highest, and the one with an output furthest from the others,
in a run of 1800 symbols:

| the generators' twin in the link | as it is drawn | seed 1020 | seed 1011 | seed 1004 |
|---|---|---|---|---|
| on the bench: all its outputs together, from the twin's as drawn | | 2.1% lower | 1.3% higher | 0.1% lower; one output 0.12% of the highest level from the others |
| the gain control rests, from the design's | +0.80% | +2.81% | -0.60% | +0.92% |
| where the bench's figure puts it | | +2.91% | -0.54% | +0.88% |
| the timing loop, from the design's | -0.79% of a symbol | -0.80% | -0.76% | -0.66% |

Every bit is right in each and none tagged. The gain loop does take up
levels that are all too large or too small, its control as far the other
way and the timing where it was; an output that is a tenth of a percent
from the others moves the timing by a tenth of a percent of a symbol.

What this is not:

- **Laid out.** It is the netlist: 49 transistors, 152 units of resistor,
  two capacitors. Its resistors and capacitors are ideal elements of the
  values they would be drawn to, and its supply and the pair's bias
  current are ideal sources inside it, as in the other twins.
- **Levels that can be changed.** A phase's switch is wired to its level's
  line when the IP is generated, as the block's levels are parameters.
- **For a faster link.** A line and the outputs on it come to a new level
  with a time constant of some 330 ps: enough for a tick of 312 ps and
  levels that change once a symbol, not for a tick of 16 ps.

#### With its own end's data, for a link with both ends sending

For a link generated with `--both` ("The model with both ends sending") the
twin has each level twice, as it is with the receiver's own end's driver
low and with it high, and that end's data says which:

```sh
./pgrin twin d2b pred          # d2b: the 200 Mb/s link generated with --bidir --both
./pgrin check d2b --twin pred
```

- **The levels** of both sets are taps of the same two strings: ground and
  seven lines, where the link with one end sending has four lines (steps
  0, 4, 16 and 21 with the driver low, 30, 34, 46 and 50 with it high).
- **A generator** has its phases' switches twice, to one node from the
  levels with the driver low and to another from those with it high, and a
  switch from each node to its output, one on the data and one on its
  inverse: 64 switches for the phases and 8 for the data, 99 transistors
  in all.
- **A capacitor carries the output.** The data changes when its own clock
  has it change, and the line's level goes with it in a driver's edge. A
  line is a tap behind a switch: left to it, an output is 0.19 ns behind
  the block's in getting to the other set (0.29 ns for the slowest of
  them, and 0.28 and 0.44 ns at the slow corner). So 5.8 fF goes from the
  data, a gate's output, to each output, and with the 24 fF taken to be on
  an output it divides the supply to the step between the sets: the edge
  itself carries the output there, and the lines have what is left to add.
- **The strings are stiffer.** With nearly twice the lines to move at each
  change of the dither, and levels up to the swing, the dither came to
  3.0% where the block's is 4%; with units of resistor twice as wide
  (82 ohm) it is 3.5%, and the strings take twice the current.

On the bench this end's data changes every third symbol, in the middle of
the integrators' window:

| | typical | slow | fast |
|---|---|---|---|
| an output from the block's, a window's mean, where the data does not change | 1.0% of the highest level | 1.5% | 0.8% |
| all the outputs together | -0.6% | -0.7% | -0.5% |
| the dither (the block's is 4% each way) | 3.5% | 3.0% | 3.6% |
| behind the block's as the data changes, the mean | 15 ps | 67 ps | -14 ps |
| from one output and change to another | -6 to 41 ps | 35 to 96 ps | -32 to 7 ps |
| the same over 32 twins with every part's error drawn, rms | 2.9 ps | 4.4 ps | 2.3 ps |
| with the timing generator's edges as its layout has them: an output from the block's | 1.0% | 1.7% | 0.9% |
| and behind the block's as the data changes | 28 ps | 97 ps | -11 ps |
| supply | 256 uW | 230 uW | 283 uW |

What it is behind by is what the capacitor leaves to the lines, and that
goes with the supply (the slow corner's is a tenth lower, and the step the
capacitor makes with it) and with what is on the output: 7 ps for each
femtofarad more or less than the 24 it was sized for (-57 ps with 10 fF
less, 83 ps with 10 fF more). An integrator's twin has 7 fF on that input;
the rest is taken to be the wire, which a link of twins without a layout
has not got, so `pgrin check` puts it on the outputs (13 fF beside the
integrators' twin, 20 fF beside their blocks, which take nothing).

In the link, with both ends sending (1800 symbols a run, 500 bits counted;
every bit is right in each and none tagged):

| as twins | the own end's edges at | the timing loop, from the design's | the gain control |
|---|---|---|---|
| nothing: the link of blocks | 0.5 of a symbol | -0.56% of a symbol | +0.90% |
| the generators | 0, 0.25, 0.5, 0.75 | -0.89%, -0.97%, -0.94%, -0.92% | +1.41%, +1.14%, +1.31%, +1.58% |
| the integrators | 0.5 | +1.60% | +1.80% |
| the driver, at both ends | 0.5 | -0.93% | +2.28% |
| the generators and the integrators | 0.5 | +1.44% | +1.56% |
| the generators and the driver | 0.5 | -1.43% | +2.87% |
| all of them: those three, the delay and the alignment loops, with the timing generator's edges as its layout has them | 0.5, 0.25 | +0.27%, +0.25% | +2.77%, +2.50% |
| the same, with nothing put on the generators' outputs (the integrators' 7 fF alone, for capacitors sized for 24) | 0.5 | -0.41% | +0.69% |

The integrators' twin has the line's level moving under it by more than the
other end's symbol, in a driver's edge, and reads as it did with one end
sending: 0.94 of the block's gain, within 1.6 mV rms. With the driver's
twin at both ends the line is 7.3 mV rms from the engine's (1.8% of the
swing), and the gain loop takes up what its levels are from the block's.
With every twin the link takes in it at once, the integrators read 0.91 of
the ideal integral within 3.2 mV rms and the timing moves over 0.13% and
0.20% of a symbol: the comparators and the logic apart, that is the link
in transistors with both ends sending, and every bit is right.

What is on the outputs matters. The same runs with the generators' twin
beside integrators as blocks and nothing put on its outputs, where the
capacitors carry them more than twice too far: every bit still right, but
the timing loop 4.3% of a symbol from the design's with the own end's edges
inside the window (2.0% and 0.8% with them at 0 and at 0.75), and moving
over 1.4% of a symbol as that end's data comes and goes.

What this is not, beyond what the twin is not: a capacitor sized on a
layout, as the integrators' are once they have one; and a twin whose step
between the sets follows the line's. The capacitor's step is a share of
the supply, the line's of the driver's swing.

### The delay ahead of the timing generator as a ramp and a comparator

`pgrin twin DIR vcdl` writes the delay that the timing loop works. The
block delays the symbol clock's rising edge by 2.08 ns for each volt of
the loop's control: the clock starts a ramp, and the output rises when the
ramp passes the control. The twin is that, in 21 transistors.

```sh
./pgrin twin d2d vcdl
./pgrin check d2d --twin vcdl      # the link with it; the receiver's clock earlier by what it adds
./pgrin check d2d --twin vcdl --drawn 1004    # with every part's error drawn, as the bench ran seed 1004
```

**The ramp** is 48 uA from a PMOS current source into a capacitor while
the clock is high; an NMOS empties it, and takes the current, while the
clock is low. The capacitor is sized by simulation, so that the delay
grows with the control, where the design's loop rests, as the block's
does: 85 fF for this link.

**The comparator** is an NMOS pair on 60 uA, a PMOS mirror and two
inverters. The pair is wide for its current (16 um), so that it works with
its gates as low as it can; the mirror has to be wide enough to carry the
pair's whole current with little voltage (with one of 1 um nothing came
out with the control at 0.9 V).

**A follower** stands between the control and the comparator. When the
ramp passes the control the pair's current changes sides and the gate on
the control's side gives up its charge, some tens of femtofarads' worth,
and the loop's control is a capacitor of 50 fF: in the link, with the
comparator's gate on it, the loop's voltage moved over 0.2 V in every
symbol (every bit was still right: the charge is back before the next
edge). The follower is a pair and a mirror on 10 uA with 2 pF on its
output, which takes that charge and gives it back when the ramp is
emptied; it is slow on purpose and hardly answers in between. On a bench
with the control a capacitor of 50 fF it moves 0.4 mV in a symbol with
the follower, and 206 mV without.

| 200 Mb/s, the control where the design's loop rests (0.595 V) | typical | slow (ss, 1.08 V, 125 C) | fast (ff, 1.32 V, -40 C) |
|---|---|---|---|
| the delay grows by (the block's 2.08 ns a volt) | 2.08 ns a volt | 2.08 | 2.09 |
| the edge comes later than the block's by | 589 ps | 648 ps | 523 ps |
| it works with the control from | 0.45 V to 0.90 V | 0.45 V to 0.85 V | 0.40 V to 0.90 V |
| supply | 132 uA: 159 uW | 140 uW | 182 uW |

"Works" is where an edge comes for every clock, stays high 150 ps at
least, and the delay grows within half of the block's rate: the lower end
is the NMOS pairs', and the upper is the clock's own high half, in which
the ramp has to pass the control and the comparator answer. Round the
loop's resting place that is 0.15 V down and 0.25 V up at the worst, 0.3
and 0.5 ns: a tick down and more than one up.

What the comparator takes is 0.59 to 0.62 ns over that range at the
typical corner, so the edge is that much later than the block's and
little else. A
receiver that finds its window takes it up; `pgrin check --twin vcdl`
gives the receiver's clock that much earlier, as finding the window would.
**In the link** every bit is then right and the timing loop rests 0.01% of
a symbol from where the design has it, its voltage moving over 0.02% of a
symbol. With the generators' twin and the timing generator's edges from
its layout as well (`--twin vcdl --twin pred --twin tgen`) it passes with
the timing loop 0.5% off and the gain control 0.7% above the design's.

With all five of the twins the link takes in it at once (the driver, the
four integrators, the generators and the delay) every bit is right and
none tagged:

| the link with the five twins and | the block's ticks | the timing generator's edges, typical | slow | fast |
|---|---|---|---|---|
| the timing loop from the design's | 1.2% of a symbol | 1.4% | 0.4% | 1.4% |
| the gain control from the design's | +0.4% | +0.5% | +1.3% | +0.8% |

(The twins' own transistors are the typical corner's there; the corners
are those of the timing generator's run.) What is still a block in that
run: the comparators, the alignment loops, the timing generator's logic
with the twin's edges, and the line.

**With parts that are not alike.** A build also runs thirty-two twins at
each corner in which every transistor and capacitor has an error of its
own, by the PDK's models of them:

| 32 twins, 200 Mb/s | typical | slow | fast |
|---|---|---|---|
| the edge, with the control where the design's loop rests | 40 ps rms about 1.84 ns; from 1.77 to 1.92 ns | 37 ps rms about 1.89 ns; 1.83 to 1.98 ns | 42 ps rms about 1.77 ns; 1.70 to 1.86 ns |
| which is, of the loop's control | 19 mV rms | 18 mV | 20 mV |
| the delay grows by | 2.09 ns a volt, 2.2% rms; from 2.00 to 2.20 | 2.08, 2.1% rms; 2.00 to 2.19 | 2.10, 2.3% rms; 2.01 to 2.22 |

Every one of the 96 gives an edge for each clock. (128 twins at the
typical corner gave 39 ps and 2.3%.) The edge is 0.8% of a symbol rms from
one twin to the next, and every edge of a twin alike: the timing loop
takes it up as it takes up the comparator's own time, with its control
19 mV rms from where the design has it, of the 0.15 V down and 0.25 V up
over which the twin works. How fast the delay grows, which is the loop's
gain, is a fiftieth off rms.

**In the link with its parts' errors** (`pgrin check d2d --twin vcdl
--drawn SEED`: the twin that the bench ran with that seed, as for the
generators). The latest and the earliest of the typical corner's
thirty-two, in a run of 1800 symbols:

| the delay's twin in the link | as it is drawn | seed 1004 | seed 1023 |
|---|---|---|---|
| on the bench: its edge from the twin's as drawn, and its slope | | 89 ps later, 5.7% more | 61 ps sooner, 3.9% less |
| the timing loop rests, from the design's | 0.00% of a symbol | -1.64% | +1.23% |
| where the bench's two figures put it | | -1.68% | +1.28% |
| the gain control, from the design's | +0.02% | +0.01% | +0.02% |

Every bit is right in each and none tagged. The loop takes the twin's own
delay up with its control, to a twentieth of a percent of a symbol of
where the bench says.

What this is not:

- **Laid out.**
- **Its own noise.** The comparator's noise on a ramp of half a volt a
  nanosecond is the edge's jitter; it has not been run.
- **The window found.** The 0.6 ns is given to the receiver's clock by the
  check. What finds the window, turning the timing generator's taps or the
  clock, is not built.

### The alignment loops as two switched-capacitor integrators

`pgrin twin DIR sync` writes the block that keeps the timing and the
amplitude: it holds the mismatch of the matcher that won, apart for rising
and falling edges and for the two halves of the amplitude dither, and works
the delay's control by what the falling edges' holds are more than the
rising ones', and the gain control by what one half's are more than the
other's.

```sh
./pgrin twin d2d sync
./pgrin check d2d --twin sync      # the link with it; the receiver gives it its symbols' strobe
./pgrin check d2d --twin sync --drawn 1013 --symbols 1800 --settle 1300 --nodes read --timeout 7200
                                   # with every part's error drawn, as the bench ran seed 1013
```

**How small the differences are.** The link's model, run with a voltage
added to one of the block's two errors, says what the circuit may be off
by. A millivolt on the timing error moves where the timing rests by 1.1%
of a symbol, and five fail the check; a millivolt on the amplitude error
moves the gain by 1.7%. Pairs of transistors each looking
at its own hold are millivolts apart, and so are the switches of an
ordinary sample-and-hold. So the block is not built as the model is
written, a transconductor on four holds: it is two switched-capacitor
integrators in which whatever is the same from one round to the next is
made to cancel.

**Holds.** Four capacitors of 60 fF, each put on its matcher's output by
its strobe through one small NMOS switch. The matcher's output is a
capacitor of 20 fF itself, so a hold comes a quarter of the way to each new
value: all four alike, which is all the loops ask.

**Differences.** Each loop has two input capacitors. One plate of each is
on the loop's integrator's input, for good; the other is driven by a PMOS
source follower whose gate two switches put on one hold or on another.
Once in a round of eight symbols every follower goes over to its other
hold, and what goes into the integrator is the capacitor times what its
follower's output moved by: the difference of two holds, with nothing in it
of the follower's own offset, since both come through the one follower, nor
of the amplifier's, whose input does not move.

**Integrators.** A follower goes from its first hold to its second in one
round and back in the next, so the difference goes in one round and its
opposite the next; between the two the integrating capacitor is turned
over, input end for output end, and the differences add up on it. What
does not change sign from round to round does not add up: what the
switches leave on the amplifier's input when they open, the amplifier's
offset, the followers' offsets.

**Output.** One way round, the amplifier's output is its reference and
what has been added up; the other way round, the reference less that. A
switch takes it, in the rounds of the first kind, to the gate of a PMOS
source follower that drives the control; what that follower is up from its
gate is inside the loop. The integrators work at 0.2 V, where NMOS switches
work at any corner, and the follower puts the controls at half the supply.

**Sequence.** A ring of four flip-flops on the symbols' strobe counts the
eight symbols; two more say which way round a round is. The block has no
such input, so the link check gives the twin the receiver's strobe. A
counter holds the loops where they start for 256 symbols while the holds
fill. In all it is 415 transistors, 334 of them the twelve flip-flops and
their gates.

Each loop's reference is sized so that its control starts where the
design's loop rests, and the input capacitors so that each loop moves its
control, for a given error, as fast as the block does: 262 fF on an
integrating capacitor of 150 fF for the timing, 189 fF on 250 fF for the
gain. On ngspice, on a
bench in which each matcher's output is a 20 fF capacitor charged anew each
symbol and there is one edge of each kind in ten symbols (a run is 520
symbols and five minutes):

| 200 Mb/s | typical | slow (ss, 1.08 V, 125 C) | fast (ff, 1.32 V, -40 C) |
|---|---|---|---|
| a loop's rate over the block's: timing, gain | 0.99, 1.02 | 0.83, 1.01 | 0.93, 0.97 |
| the loops stand still at an error of | -0.06 mV, +0.11 mV | -0.11 mV, +0.03 mV | +0.20 mV, -0.04 mV |
| the controls about their lines | within 1.4 mV and 1.0 mV | 1.7 mV, 0.4 mV | 1.6 mV, 1.2 mV |
| supply | 282 uA: 338 uW | 284 uW | 411 uW |

One loop's difference does nothing to the other's control. The timing
control can go from 0.44 V to 0.76 V and the gain's from 0.43 V to 0.80 V:
the integrators' outputs are as far below their references in one round as
above them in the next, and the references are 0.2 V from ground.

**With parts that are not alike.** A build also runs thirty-two twins at
each corner in which every transistor, capacitor and resistor has an error
of its own: a transistor's threshold, gain, width and length off as the
PDK's mismatch models have them for its size, a capacitor and a resistor
by the PDK's figures for theirs (a tenth of a percent, more or less, for
these capacitors and for the references' resistors). On the same bench
with nothing to find:

| 32 twins, 200 Mb/s | typical | slow | fast |
|---|---|---|---|
| the timing loop stands still at an error of | 0.80 mV rms about -0.21 mV; at the most 1.9 mV | 0.72 mV rms about -0.29 mV; 1.7 mV | 0.94 mV rms about +0.01 mV; 1.8 mV |
| the gain loop, at | 0.83 mV rms about +0.12 mV; 1.8 mV | 0.78 mV rms about +0.07 mV; 1.5 mV | 1.02 mV rms about +0.05 mV; 2.0 mV |
| where the controls start, about the design's rest | 3.7 mV rms and 4.1 mV rms | 3.9 mV, 4.0 mV | 3.6 mV, 4.1 mV |

All 96 ran. By the link's figures above that would be 0.8% to 1.1% of a
symbol rms in where the timing rests and 1.3% to 1.7% of the gain, and at
the most 2.1% and 3.5%, where the check allows a link with twins in it a
tenth of each; four of these twins have since been put in the link (below)
and rest nearer than that. A sigma from thirty-two twins is good to an
eighth of itself: the thirty-two that 0.23.1 had the simulator draw, in
the transistors only, gave 0.66 to 0.89 mV and 0.65 to 0.83 mV. The
estimate made before any were run was half a millivolt. The loops' rates
were measured for the thirty-two that 0.23.1 drew at the typical corner:
1.03 of the rate with the transistors alike for both loops, 0.06 rms about
that for the timing and 0.03 for the gain.

Where it comes from: sixteen of the typical corner's twins again for each
kind of part, with the errors in that kind only. A part's error is its
own for a seed whatever else is drawn, so these are the same errors, a
kind at a time (`simulate()` with `drawn`):

| errors only in | timing loop, mV rms | gain loop, mV rms |
|---|---|---|
| the switches that put a follower's gate on a hold, and those to the gates that go nowhere: 24 transistors of 0.15 um by 0.13 um | 0.73 | 0.79 |
| the holds' own switches (8) | 0.25 | 0.29 |
| the four switches on each integrator's capacitor (8) | 0.17 | 0.21 |
| the logic (334), which makes the lines that work those switches | 0.11 | 0.11 |
| the amplifiers and the bias (27) | 0.003 | 0.007 |
| the capacitors | 0.004 | 0.007 |
| the input capacitors' followers and their sources (8) | 0.002 | 0.003 |
| the outputs' switches, followers and sources (6) | 0.001 | 0.001 |
| the resistors | 0.001 | 0.001 |

What was made to cancel does. A follower, an amplifier and an output are
each millivolts from the next one (the controls start 4 mV rms from where
their references put them), and all of that leaves microvolts; so do the
capacitors and the resistors, each a tenth of a percent from what it is
drawn to be. What is left is charge: a switch leaves on what it opens from
a charge that is its own, and two of the least switches there are still
differ by attocoulombs. The ones on the followers' gates carry theirs from
hold to hold once a round, against a hold's 20 fF of refreshment once in
ten symbols. Seed by seed the kinds add up to the twin with all of them:
over the sixteen the sums are within 0.08 mV rms of it for the timing and
0.05 mV for the gain, and 0.25 mV at the most. The logic's errors move
the two loops opposite ways, the lines it makes being common to both, and
the gates' switches do more often than not: over the thirty-two twins the
two loops' errors go together as -0.4.

**In the link** (`pgrin check d2d --twin sync`) every bit is right and none
tagged; the timing is 0.7% of a symbol from where the design has it and
the gain control 0.3% below, the timing's control moving over 0.1% of a
symbol. The loops are held for the first 256 symbols of the run's 900 and
are still coming in at its end: in a run of 1800 symbols (`--symbols 1800
--settle 1300 --nodes read`) the timing rests 0.51% of a symbol from the
design's and the gain control on it. The link of blocks rests 0.48% and
0.05% from them in the same run, so the twin's loops come to rest within
0.03% of a symbol and 0.05% of where the blocks' do. Where their templates
fit, the matchers of rising and of falling edges read 0.5 mV apart at the
instant the check reads them, which is the instant the twin's holds take
them; with the blocks they read alike.

With every twin the link takes in it at once (the driver, the four
integrators, the generators, the delay and the alignment loops) and the
timing generator's edges as its layout has them, every bit is right and
none tagged: the timing 0.6% of a symbol from the design's and the gain
control 0.4% above it. What is still a block in that run is the
comparators, the timing generator's logic and the line. (It is an hour and
a quarter of simulation. With every node of the twins kept it writes 24 GB
of waveforms, and with `--nodes read`, as this run was made, 0.6 GB;
`PGRIN_RUNS` names the directory such runs are made in, if not the
temporary one.)

**In the link with its parts' errors** (`pgrin check d2d --twin sync
--drawn SEED`: the twin that the bench ran with that seed, as for the
generators). The four of the typical corner's thirty-two that are furthest
off on the bench, each way for each loop, in runs of 1800 symbols
(`--symbols 1800 --settle 1300 --nodes read --timeout 7200`: half an hour
each on a machine with nothing else to do):

| the alignment loops' twin in the link | as it is drawn | seed 1013 | seed 1012 | seed 1028 | seed 1020 |
|---|---|---|---|---|---|
| on the bench, from the twin's as drawn: timing, gain | | -1.81 mV, +0.97 mV | +1.11 mV, -1.05 mV | -0.61 mV, +1.73 mV | +0.66 mV, -1.64 mV |
| the timing rests, from the design's | -0.52% of a symbol | +1.27% | -1.23% | -0.32% | -0.93% |
| where the bench and the link of blocks put it | | +1.48% | -1.73% | +0.11% | -1.21% |
| the gain control, from the design's | +0.06% | +1.62% | -1.55% | +2.74% | -2.74% |
| where they put it | | +2.21% | -2.03% | +3.18% | -2.93% |

Every bit is right in each and none tagged. (The bench's figure is the
error at which a loop would stand still. The link of blocks was run with a
millivolt added to each error: it moves the timing by 1.12% of a symbol
and the gain by 0.27% for the timing's, and the gain by 1.71% the other
way for the amplitude's.) The loops rest on the side the bench says and
nearer the twin's as drawn than it says: the gain's moves by 0.73 to 0.94
of what the bench gives, the timing's by 0.6 to 0.9, and by a third in the
one where it hardly moves. The bench gives each hold an edge in ten
symbols and the link's data one in eight or so, and what the switches
carry is set against how often a hold is refreshed, which would make it
0.8; that has not been run apart. (The twin as it is drawn was run again
for this table: 0.52% and +0.06% where the run above had 0.51% and 0.00%,
which is how nearly a link with twins in it repeats.)

Seed 1020 is one of sixteen in the first 256 with which the link did not
start: VACASK could not find the operating point the run begins from
(ngspice found the bench's in every run made). After an attempt that
ended far from any solution it began the next with the pivots of that
attempt's matrix; with that mended in VACASK (its commit 9996da4) all 256
start, and `pgrin check` says so where an older VACASK fails that way.

The three twins that have no layout in the link at once, each with its
parts' errors of the one seed (`pgrin check d2d --twin sync --twin vcdl
--twin pred --drawn SEED`), in runs of 1800 symbols:

| the alignment loops', the delay's and the generators' twins in the link | as they are drawn | seed 1013 | seed 1020 |
|---|---|---|---|
| the timing rests, from the design's | -0.33% of a symbol | +1.03% | -0.27% |
| what the alignment twin's own run above and the bench's figures for the other two add up to | | +1.36% | -0.20% |
| the gain control, from the design's | +0.80% | +1.40% | -0.19% |
| what they add up to | | +1.31% | +0.01% |

Every bit is right in each and none tagged. With seed 1020 the generators'
levels are 2.1% low and the alignment twin's gain loop rests 2.8% low, and
the two all but cancel. (An hour and a half to two hours each, on a
machine doing other work.)

A link's block may be quicker than the twin is let be. For the tests'
one-way 200 Mb/s link the loops move at 0.14 and 0.62 of the block's rates
with the input capacitors at the 400 fF that is the most they are made;
its link passes with the twin too, every bit right, the loops coming in
later.

What it took, each found on ngspice:

- **An ordinary switched-capacitor integrator is millivolts off.** The
  first version let go of its capacitor, put the amplifier's output on its
  input, moved the followers, and put the capacitor back. The switches on
  the input leave some 0.3 fC there each time, which on input capacitors
  of 150 fF is 2 mV of difference, always the same way. Hence the
  capacitor turned over: nothing is switched on the input but that, and
  what it leaves changes sign with it.
- **An amplifier of little gain forgets.** Turning the capacitor over
  takes the output from one side of the reference to the other, and the
  input moves by that over the gain, taking charge back. With a pair
  straight into a mirror and a second stage the integrators lost what they
  held, the faster the larger their input capacitors, and at the slow
  corner the timing's moved at 0.08 of the block's rate. The first stage
  is folded now, its mirror behind cascodes.
- **A follower's gate carries charge from hold to hold.** A hold is
  refreshed by 20 fF once in eight symbols or so, and ten electrons a
  round carried one way are a tenth of a millivolt between two holds.
  With the two lines that work the switches overlapping one way and not
  the other, the holds were 20 mV apart; with unequal gaps, 5 mV; with
  edges from gates of two kinds, 1 mV. They are made by one kind of gate
  with one load each, and their edges are slowed.
- **Two followers on one hold lift it.** Two of the four holds are the
  first hold of two followers, or the second of two, and stood 5 mV higher
  while both were on them. Every hold has a second switch, to a gate that
  goes nowhere, for each follower it serves, closed while that follower is
  away.
- **Nothing may move while a hold is being taken.** The ring first stepped
  on the strobe's rising edge, which is when the holds' switches close:
  what the ring set off reached the holds through the followers' gates and
  a part of it stayed. It steps on the falling edge.
- **When the outputs are taken.** After the followers move, the outputs
  are 7 mV out for a moment; and a switch that opens as the capacitor is
  turned over, which it does in every other round, leaves half a millivolt
  of error that does not cancel. They are taken between the two.
- **The holds have to fill first.** Let go at once, the integrators ran to
  the ends of their ranges on four holds part filled.

What this is not:

- **Many twins in the link, or another corner.** Four seeds of the typical
  corner's thirty-two, and two more with the other twins drawn too; a run
  is half an hour and more.
- **Errors that go with place.** Each part's error is its own, as the
  PDK's models of mismatch have it. What changes across a layout is not in
  them, and there is no layout.
- **With fewer edges.** The bench gives each hold an edge in ten symbols,
  about what random data does. What the switches carry each round is set
  against how often a hold is refreshed, so data with fewer edges should
  be off by more; that has not been run. Nor has what would lessen it:
  rounds twice as long, which carry half as often, with input capacitors
  twice the size for the same rate.
- **Laid out.** The capacitors are 4.5 pF in all, ideal elements here, and
  the supply and one bias current are ideal sources inside the twin.
- **Quiet without edges.** The holds are refreshed by the data's edges;
  with none, the loops go on adding up what the holds last had, as the
  block's do.
- **Wide.** The controls go 0.15 V either side of where they start, which
  is 0.3 ns of the delay and a quarter of the gain; the block's go further.

## Both directions on one line

`--bidir` puts both directions on the one line at once: each end drives it
and listens, and takes a replica of its own drive off what it hears.

```sh
./pgrin gen --name d2d --rate 200M --process sg13g2 --word 8 --ser tree --des tree --bidir
```

What changes in the design:

- **The other end's driver ends the line.** Each pad carries a driver and a
  receiver, so both pad capacitances are at each end, and the line is ended
  by the far driver's output resistance to its level (a termination given
  with `--r-term` is not used). The symbols arrive at half the size.
- **A receiver hears its own end.** A symbol of its own driver is at its pad
  at once and larger than the other end's (117 mV beside 82 mV on 2 mm of
  interposer), and it is on this end's clock, not on the clock of the
  symbols received. A replica takes it off. What the replica leaves, for a
  replica wrong in size by `--echo-gain` (2% unless given) and in time by
  `--echo-skew` (0.02 UI), is treated as the neighbours' crosstalk is: its
  worst data at the worst place in the symbol comes off the margin. Every
  place counts, the two clocks being what they are, and of large or small
  and early or late the worst is taken.
- **Neighbours that drive at this end** add to that with nothing to take
  them off, when the lane has neighbours (`--xtalk-db`).
- **The line is held between two drivers.** Half the time they are at
  different levels, with the swing across both output resistances and the
  line, whatever the rate.

For that link (200 Mb/s, 2 mm of interposer, 0.4 V swing):

| | worst margin | line energy for a bit |
|---|---|---|
| one direction | 99.9 mV, 41.3 sigma | 20 fJ |
| both, the replica exact | 88.2 mV, 21.1 sigma | 2.07 pJ |
| both, the replica 2% and 0.02 UI off | 79.2 mV, 18.8 sigma | 2.07 pJ |
| both, the replica 5% and 0.05 UI off | 65.5 mV, 15.4 sigma | 2.07 pJ |

That is with the edge a link has unless it is told another, a tenth of the
symbol. With the driver's own edge of 50 ps (`--t-edge 50p`, as the link the
twins are built for is generated) the four rows are 84.7 mV and 22.5 sigma,
89.9 mV and 19.6, 79.6 mV and 17.3, and 64.0 mV and 13.9: much the same
margins and fewer sigma, the engine's noise at a decision being larger with
the faster edge.

So the margin is there, with sigmas to spare over the 8 that the target
takes, and the cost is the line's standing current: 0.41 mW for each
direction, nearly all of it standing, where one direction on an
unterminated line takes 4 uW at this rate. At 4 Gb/s the same line gives
18.8 sigma both ways, at 115 fJ for a bit (0.46 mW).

What this is and is not. It is the engine's estimate with a bound for the
echo, tested against a search over every place and against the dividers the
line makes. Its noise is not counted. The model written (`vams/`) is of one
direction with the other end's driver at rest, unless `--both` is given: it
has the line as both directions load it and no echo, so `pgrin check` checks
that direction alone. A module of lanes, matchers with errors, trims and the
repair are not worked out with both directions and are refused.

### The model with both ends sending

`--both`, with `--bidir`, writes the model with both ends sending:

```sh
./pgrin gen --name d2b --rate 200M --process sg13g2 --length 2m --word 8 --ser tree --des tree --bidir --both --t-edge 50p
./pgrin check d2b                                   # the receiver's own end sends a stream of its own
./pgrin check d2b --own-at 0.25                     # its edges a quarter of a symbol after the other end's
./pgrin check d2b --own-size 1.05 --own-late 250p   # the receiver's copy of it 5% too large and 250 ps late
```

Nothing is taken off the line. A matcher integrates the square of the line
less an expected waveform, so what a receiver knows to be on the line can
be put in the expected waveform as well as be taken off the line, and the
line then goes to the integrators as it is, with no amplifier in its way.
The receiver is given its own end's data (`own`), and each expected
waveform has its levels twice: as the line has them with this end's driver
low, and with it high. The data takes a generator's output from the one set
to the other with the driver's edge, when this end's clock has it change,
wherever in the other end's symbol that is. Each set is in whole steps of
its own, so the two need not be one set moved: a driver whose resistance
is not the same high as low does not make them so.

In the testbench the receiver's end has a serializer and a driver of its
own on the receiver's pad, sending a PRBS9 stream on a clock of its own,
and the line ends in that driver, not in a resistor to mid-swing. The
stream from the other end is checked as before. The other end's receiver
is not in the model: the link is the same from there.

For the 200 Mb/s link (`d2b` above; 450 bits counted in each run):

| run | bits wrong | the timing loop, from the design's | the gain control |
|---|---|---|---|
| the own end's edges half a symbol after the other end's | 0 | -0.54% of a symbol | +1.14% |
| at each eighth of a symbol, 0 to 7/8 | 0 in each | -0.37% to -0.59% | +0.86% to +1.18% |
| generators that take no notice of their own end (`--own-size 0`) | 189 | | |
| the step between the sets 2% small, and 2% large | 0, 0 | -0.60%, -0.50% | +1.54%, +0.65% |
| 5% small, and large | 0, 0 | -0.91%, -0.45% | +1.88%, +0.07% |
| 10% small, and large | 0, 0 | -1.57%, -0.44% | +2.49% (past the check's 2%), -1.08% |
| the data 100 ps late to the generators, and early (0.02 of a symbol) | 0, 0 | -0.60%, -0.68% | +0.61%, +0.99% |
| 250 ps (0.05 of a symbol) | 0, 0 | -1.80%, -1.54% | -0.89%, +0.02% |
| 500 ps (0.1 of a symbol) | 18, 6 | | |

The line is the engine's: the pad is within 0.25 mV rms (0.06% of the
swing) of the other end's symbols and this end's own drive together as the
engine has them, the own drive 117 mV rms of it and the larger of the two.
The loops rest half a percent of a symbol and a percent of the gain from
where the design has them, which is the levels': a step is 7.9 mV, and each
set is rounded to it by itself. The gain loop scales both sets as one, so a
step between them that is wrong moves it, and it takes most of that up:
at 10% the bits are still right. The data's timing is what has to be kept:
right at 0.05 of a symbol, wrong at 0.1.

What this is not. The engine's margin for both directions is the bound it
was, not worked out again with these levels. The two ends' swings are
taken to be alike: nothing finds the step between the sets from the line
(the gain loop has one control). The generators' twin with its own end's
data is in its section; a driver that holds its resistance, and the
receiver's data as a circuit from its driver's, are not built.

## A link as a hard macro

`pgrin macro DIR` writes one end of a generated link as a hard macro, in the
six views a chip's flow takes: the abstract (LEF), Liberty, a Verilog black
box, a model, a layout (GDS) and a netlist (CDL), into `DIR/macro`.

```sh
./pgrin gen --name d2d --rate 200M --process sg13g2 --word 8 --ser tree --des tree
./pgrin macro d2d --bidir --inductor 180     # both directions on one pair; a coil of 180 um in it
                                             # (a link generated with --bidir has the one pair anyway)
```

**What they are today is the macro's outside.** The circuits of a whole
transceiver do not exist: of a lane pgrin has the serializer, the driver, the
integrators, the comparators, the deserializer and the timing generator as
layouts, and nothing of its clocks, its timing loops or its expected
waveforms (the table below says where each stands for the 200 Mb/s link). So
the macro's size is an
allowance (300 x 200 um for the circuits unless told otherwise, and each
inductor as given; higher where the pins of the parallel side need it, 4.2
um apart on one edge: a word of 32 bits has 70 of them and makes the macro
0.3 mm high), the Liberty timing is assumed and not characterised
(1 ns of set-up and 0.5 ns of hold for the data sent, 2 ns from the recovered
clock to the data received), the layout is a frame with no circuit and no
coil in it, and the netlist has pins and no devices. Each file says so in its
head, and `NAME.json` lists what is not built. They are enough to floorplan a
chip round the macro and to simulate what stands round it.

The pins are those of a link with a parallel side and a training handshake:
the word clock `ref_clk` (the bit rate divided by the word: 25 MHz for 200
Mb/s in words of eight), `rst_n`, `tx_data` on that clock, `rx_data` on the
recovered clock `rx_clk`, `lock`, `train_req` and `train_busy`, the pair
(`pad_p` and `pad_n` with `--bidir`, or a pair each way), and the supplies.
The words received begin at any bit of the other end's word: whoever uses
the macro finds the boundary.

**Inductors** (`--inductor UM`, once for each, and `--keepout UM`, 40 by
default) are what the views take most care of. Round each coil, with the
margin, the abstract closes every layer up to TopMetal2, and the layout has
a no-fill shape on each of the nine layers the PDK's fill script fills. The
rest of the macro is closed on Metal1 to TopMetal1; TopMetal2 is left open
over the circuits, so that the chip's power straps can cross them and come
down onto the macro's supply pins. No pin is over an inductor.

This has been tried with the tools: OpenSTA reads the Liberty file and times
a register into `tx_data` against `ref_clk` and `rx_data` into a register on
`rx_clk` (declared as a clock at the macro's pin); and OpenROAD takes the
abstract into a floorplan with power straps on both top metals at 60 um and
the macro's 21 signal pins routed, without a violation. Read back from that
run, nothing of the chip's is over the inductor or its margin on any layer;
over the rest of the macro are the 21 wires that end at its pins and the
straps on TopMetal2 that come down onto its supplies. The fill script itself
has not been run on it: it takes its no-fill regions from the layers the
frame uses (datatype 23), by reading.

The model has the pins' behaviour and not the circuit's: both directions on
the pair as a line of three states, a recovered clock that follows the other
end's, lock after 2000 bits of training pattern and gone when the line stops
changing. Two wires that say "someone sends 0" and "someone sends 1" say
less than a line does: an end whose bit changes at the very instant of this
end's own, to the same level, looks like an end that sends nothing. So each
end's bits leave its reference's edge a little late, by an amount of its own
(`TX_LATE`, or one made from the instance's name, up to a quarter of a bit),
as two real ends are never at the same instant; two dies on one clock then
hear each other, and an end with nobody at the other does not hear itself
(`tests/test_macro.py`). It says nothing of margins, of noise or of the echo of the macro's
own transmitter: those are the engine's (see "Both directions on one line"),
for a link generated with `--bidir`, whose macro then has the one pair
without being told.

### What there is of a macro's inside: the 200 Mb/s link

The first macro being filled is the one `contrib/ethercat` uses: 200 Mb/s,
both directions on one pair of 2 mm, words of eight (`d2d`: `pgrin gen
--name d2d --rate 200M --process sg13g2 --length 2m --word 8 --ser tree
--des tree --bidir --t-edge 50p`). That is a twentieth of the rate the
twins were first drawn for, and three things had to change before anything
ran at it: the testbench's watchdog, whose delay of so many symbols wrapped
at 32 bits and ended every run after 81 of them; the integrator, which
integrates its own standing current (its section says what was done); and
the driver's edge, which the link now takes from the driver. `pgrin check`
then passes on the model, and with the driver's and the integrator's twins
in it, one and both.

| Block | Circuit | At 200 Mb/s |
|---|---|---|
| Serializer's tree | cells; laid out for 4 Gb/s | as cells 64 uW; works at the slow and fast corners, and at 300 Mb/s |
| Line driver | transistors; laid out for 4 Gb/s | in the link; 0.41 mW with the line held between two ends; 40 ohm, 52 and 68 at the slow corner, 34 and 30 at the fast |
| Difference integrators, four | transistors; slowed for this rate, no layout at it | in the link; 0.36 mW each; 0.91 of the block's gain, 1.6 mV rms of its own noise |
| Comparators and selection | transistors; laid out for 4 Gb/s | as twins, in a lane with the driver's and the integrators': every bit and tag right over 830 ps of strobe; 0.16 mW; the selection right at the three corners |
| Deserializer's tree | cells; laid out for 4 Gb/s | as cells 56 uW; both corners; its clock's edge anywhere in three quarters of a bit |
| Timing generator | cells, a delay-locked loop; laid out for this rate | from its layout makes the ticks at the three corners, edges within 0.6, 1.0 and 0.5 of a tick (0.5, 0.8 and 0.3 as cells); locks from reset as cells; 1.6 mW; with the layout's edges and the generators' twin below the link passes at the three corners (as the generators' blocks are written, at the fast one only) |
| Expected-waveform generators, four | transistors, one circuit for the four: a buffer, two strings of resistors, switches; no layout | in the link in the four blocks' place, and with the timing generator's edges at the three corners; its outputs within 1.6% of the blocks' at the three corners; with every part's error drawn, 32 twins a corner, all its levels together 0.9% rms, which the gain loop takes up (in the link with three of those twins, to a tenth of a percent of where the bench says), and one output against the others 0.05% of the highest level; 0.14 mW |
| The delay ahead of the timing generator | transistors: a ramp and a comparator behind a follower; no layout | in the link; 2.08 ns a volt of the control as the block, at the three corners; its edge 0.6 ns later than the block's, which the receiver's clock is given; with every part's error drawn, 32 twins a corner, the edge 0.8% of a symbol rms from twin to twin, which the timing loop takes up (in the link with two of those twins, to 0.05% of a symbol of where the bench says), and the slope 2% rms; 0.16 mW |
| The alignment loops | transistors: four holds and two switched-capacitor integrators whose capacitors are turned over each round, on a ring of flip-flops; no layout | in the link, every bit right, its loops at rest within 0.03% of a symbol and 0.05% of where the blocks' are; off by 0.03 to 0.20 mV of the block's error at the three corners with its parts alike, and by 0.7 to 1.0 mV rms over 32 twins at each corner with every part's error drawn; the four of those twins furthest off, in the link: every bit right, the timing 1.3% of a symbol from the design's at the most and the gain control 2.7%; 0.34 mW |
| The end's own drive at its receiver | in the expected-waveform generators (`--both`): each level twice, for that end's driver low and high, its data between them; blocks, and the generators' twin with them | in the link with both ends sending (`d2b`), as blocks and with the generators' twin: every bit right wherever in the symbol the own end's edges fall; the twin's outputs 15, 67 and -14 ps behind the block's at the three corners as that end's data changes; 0.26 mW for the generators then; with every twin in the link, every bit right, the timing 0.3% of a symbol from the design's |
| Clock from the 25 MHz reference | none | |
| Bias currents, the supply at the swing, the comparators' reference | ideal sources inside the twins | |
| What finds the comparators' trims; pads and their protection | none | |
| The blocks placed together, and the six views from that | none | the views are the outside |

## IP projects round the generator

`contrib/` holds designs that use a `pgrin` link and are not the generator.

- **`contrib/ethercat`**: an EtherCAT slave controller whose ports talk die
  to die at 200 Mb/s, both directions on one pair, through the macro that
  `pgrin macro` writes. The controller is RTL (no distributed clocks), with
  its link layer, an independent master (SOEM) run against it in
  simulation, synthesis on SG13G2 and a die placed and routed round two
  macro frames. Its README says what is checked and what is not. It has its
  own `make` and tests, which the generator's tests do not run.
- **`contrib/axi-link`**: AXI4 between two dies on one pair, beside an open
  link that does the same job, PULP's serial link (eight data wires and a
  clock each way). PULP's own AXI and link layers, fetched when it is
  built, run on a 4 Gb/s pair in place of their physical layer; both are
  synthesised and placed on SG13G2 the same way and carry the same traffic,
  checked by PULP's checker, and PULP's own test bench passes on both. At
  one system clock the pair carries 2.6 Gb/s of AXI on 2 wires where PULP's
  link carries 0.69 Gb/s on 18, in logic of the same size; the macro is
  what that costs, and it is not built. Its README has the table and what
  the pair's side of it stands on.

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

Links whose serializer is the tree (`--ser tree`) pass the same checks: a
lane at 4 and at 16 Gb/s, trees of one stage and of five, a lane with the
repair's framer, and a lane beside neighbours that send from trees too. The
line is within 0.2 to 0.4% of the swing of the engine's once the tree's
delay is allowed for.

So do links whose deserializer is the tree (`--des tree`), and there the
words are checked too: a lane with words of 2, 8 and 16 bits, with a tree at
the other end as well, and the lanes of a module. On Icarus Verilog the
decision block gives the bits it decided as words, in order, for words of 2
to 64 bits, each word as many bits after its first as the block says. The
pattern generator (`--pattern`) sends its sequence through the shift
register and through the tree, with a repair's parity and without, for
every sequence it has, and holds while it is told to; a link sent its own
pattern, of 2^7 - 1 bits through a shift register and of 2^31 - 1 through
trees at both ends, recovers it without error, the line again as the engine
has it. The twins' netlists are also run as gates, on Icarus Verilog with
the PDK's own Verilog models of the cells, before any transistor is
simulated: the deserializer's words are its bits in order, the pattern
generator sends its pattern, and the serializer's tree its words.

The transistor twins are measured beside the blocks they stand for. The
integrator's and the line driver's also run in the link, each alone and the
two together, with no bit wrong. The comparators and the selection run on
the decision path of a lane, from the driver's transistors through the line
and the four integrators to the bits: 60 symbols at each of 16 positions of
their strobe. That run has no alignment loops, no generators of the
expected waveforms and no timing generator; what those would give is given
as the design has it where its loops lock. A lane hardly ever asks the
selection anything, since the comparators for either earlier bit mostly
agree, so the two also run on a bench that does: differences from ideal
sources, with opposite verdicts from the two at more than half the symbols.

All six twins are laid out. Each layout is wired with no violations, passes
the PDK's KLayout design rules with the density rules left out, and gives
back, extracted, the transistors of the twin's netlist net for net, and the
integrator's resistors and capacitors on the twin's nets; the comparison
does not look at names, so it would not tell a circuit from its mirror
image. That is our extractor's word. The PDK's own LVS, IHP's KLayout deck,
says the same of all six, and of each comparator laid out alone: devices by
kind and size, the resistors piece by piece, the capacitors, every
connection, and the pins by name, which the mirror image would not have.
The circuit extracted from each layout is run on the bench its twin
is run on. Four do what their twins do: the two trees, the pattern generator
and the line driver. The integrator's wiring costs it gain, 0.81 of the
block's from the layout where the twin before any layout had 0.96; its twin
is sized on the layout and has the same, and the link check passes with it.
The comparators and the selection do at the typical corner and the fast one,
with less to spare than their twin: every bit and tag of the lane is right
over 110 ps of strobe positions, the integrators there their layout's too,
and every bit and tag of the selection's bench. At the slow corner they do
not keep 4 Gb/s, and neither does their twin (see its section).

The BER estimate has been compared with a Monte Carlo of the decision rule at
noise levels where errors can be counted; they agree to a few percent.

A run's raw file is large: about 1 GB for a lane and 6 to 8 GB for a
three-lane module that trains its trims or keeps its own timing. `pgrin check` has the simulator write it plain,
into a run directory on disk (under `~/.cache/pgrin` where the temporary
directory is kept in memory, as `/tmp` often is), and reads from it only the
columns it needs. An earlier version read the whole file into memory, 24 GB
for such a module. With every transistor twin in a lane the file is 24 GB
on disk too, every node of them being kept: set `PGRIN_RUNS` to a directory
on a disk with room, and the runs are made there (a slow one does).

`pgrin check --nodes read` (or `PGRIN_NODES=read`) has a run keep the nets
the checks read and those between the logic and the circuit, and no
others: 0.6 GB for that lane of twins, and the end-to-end tests in half
the time (29 minutes against 56, side by side on one machine). It is not what the check does unasked,
because the figures are then not quite the same. VACASK takes slightly
different time steps for another list of what to save (7537 against 7541
of them for one of its own examples, `demo/sc`, told to save its default
and told to save one node). A link of blocks comes out the same to
four digits either way. One with the four integrators' twins in it, whose
timing control is still moving over 0.8% of a symbol when the run ends,
comes out 1.6% of a symbol from the design's timing one way and 1.2% the
other, every bit right both ways. A figure of a link with twins in it is
good to some tenths of a percent of a symbol, then, and no better.

Run the tests with `python3 -m unittest discover -s tests`. The end-to-end
tests are skipped when vamos is not found, the twin tests when `PDK_ROOT` is
not set, the comparisons with ngspice when ngspice is not installed, the
layouts when OpenROAD, layopt or KLayout is missing, and the PDK's LVS where
no KLayout is new enough for it (`PGRIN_LVS_KLAYOUT`).

### The channel beside other tools

The line, the pulse a symbol makes of it and the eye that pulse leaves are
the engine's own arithmetic, and the model the link check runs has the same
ladder in it. `pgrin touchstone` writes the channel the engine works on as
S-parameters, for tools that are not ours to read:

    pgrin touchstone --process sg13g2 --rate 4G --name saker        # saker.s2p

The file is the line between its pads: each pad's capacitance and the
ladder are inside the ports (port 1 where the symbols are sent, port 2
where they are received; `.s<2m>p` for m coupled lines, the sending pads
first). The driver, with its output resistance and its edge, and what ends
the line at the receiver are not in it: whoever reads the file supplies
them. `tools/linkcheck/compare.py` does, with scikit-rf, scipy and PyBERT,
for three links: the die-to-die link of `contrib/ethercat`, the 4 Gb/s
link the twins are built for, and the longest preset as the case where a
line matters most.

| | 200 Mb/s, 2 mm of interposer, open at the far pad | 4 Gb/s, the same line | 16 Gb/s, 25 mm (`ucie-s`), 30 ohm into 50 ohm |
|---|---|---|---|
| the engine: a symbol's peak at the pad; the worst-case eye its pulse leaves there | 200 mV; 400.0 mV, 1.000 UI | 200 mV; 399.9 mV, 1.000 UI | 123.0 mV; 224.8 mV, 0.984 UI |
| transfer function: scikit-rf loading the file, against the engine's | within 6e-8 | within 6e-8 | within 3e-8 |
| transfer function: the ladder built again from scikit-rf's own elements | within 6e-8 | within 6e-8 | within 2e-8 |
| a symbol's response: the ladder's differential equations solved in time (scipy), against the engine's | within 0.03% of the peak | within 1e-9 of it | within 3e-8 of it |
| PyBERT given the file as it is: its gain at rest (the circuit's) | 0.878 (1.000) | 0.878 (1.000) | 0.616 (0.614) |
| PyBERT given the loaded response: its pulse against the engine's, as it stands and moved half a sample | 3.5% and 0.29% of the peak | 2.4% and 0.10% | 1.4% and 0.10% |
| the worst-case eye PyBERT's pulse leaves | 400.2 mV | 399.7 mV | 225.8 mV, 0.992 UI |
| the eye its 12 000 bits of PRBS-11 leave | 400.2 mV | 399.7 mV | 230.7 mV, 0.992 UI |

What agrees. The engine's transfer function is the circuit's: scikit-rf,
loading the file with the driver's resistance and the line's end, and
building the ladder again from its own capacitors, resistors and inductors,
has the same to eight digits (the last of them is the 1 Gohm that stands
for an open pad). The symbol's response the templates are built from is the
solution of the ladder's differential equations, which uses no transform.
At 200 Mb/s it is 0.03% of the peak off: the engine has 128 samples to a
symbol, so its transform ends at 64 times the bit rate, 12.8 GHz there,
where 2 mm of line still passes 0.88 and only the driver's slow edge leaves
little to pass; with 1024 samples to a symbol the two agree to 1e-9.
PyBERT's pulse is the engine's to 0.1 to 0.3% of the peak once it is moved
half a sample (it sums its impulse response into a step, which puts the
step half a sample late), and the worst-case eye its pulse leaves is within
0.5% of the engine's. Its random pattern leaves 2% more on the long line:
a symbol's response there is 160 symbols long, what lies beyond eleven of
them takes 8 mV of the worst case, and PRBS-11 need not line that up.

What does not, and why. PyBERT cannot be given the line and left to load
it: of a Touchstone file it reads S21 and the reference impedance and takes
them for a matched line's, which the 25 mm line nearly is and 2 mm of
resistive line with an open end is not (0.878 at rest for 1). So it was
given the loaded response, worked out by scikit-rf from the file, with the
driver's edge in it, since PyBERT's transmitter has none. What PyBERT
checks is therefore the step from a transfer function to a pulse and to an
eye, with its own transform, interpolation and bit-by-bit simulation; the
loading is scikit-rf's check.

What the line of constant R, L and C leaves out, with scikit-rf's
distributed line in the engine's place, then the skin effect, then
dielectric loss as well:

| the line | 200 Mb/s: eye at the pad; the engine's margin, sigma | 4 Gb/s | 16 Gb/s, 25 mm |
|---|---|---|---|
| the engine's ladder | 400.0 mV; 99.92 mV, 41.26 | 399.9 mV; 101.4 mV, 41.88 | 224.8 mV; 355.6 mV, 28.23 |
| distributed, the same R, L and C | 400.0 mV; 99.92 mV, 41.26 | 399.9 mV; 101.4 mV, 41.87 | 237.0 mV; 353.5 mV, 27.93 |
| with the skin effect | 400.0 mV; 99.92 mV, 41.26 | 399.4 mV; 101.4 mV, 41.88 | 220.4 mV; 347.7 mV, 29.99 |
| and a loss tangent of 0.02 | 399.8 mV; 99.90 mV, 41.25 | 398.0 mV; 101.5 mV, 42.05 | 202.7 mV; 338.4 mV, 28.89 |

On 2 mm of interposer nothing of this matters: half a percent of the eye
at 4 Gb/s with both losses, and a tenth of a percent of the margin. On 25
mm at 16 Gb/s two things do. The ladder is lumped: a section is a fifth of
the driver's edge long at most, 120 sections here, and a symbol's response
is still 2.8% of its peak away from the distributed line's. The worst-case
eye at the pad is 224.8 mV for 237.0 mV, 5% low: it adds up what 160
symbols leave, and a ladder rings a little after every edge where a line
does not (240 sections give 231.7 mV, 480 give 236.5). What the receiver
decides on moves far less: the margin at the integrators is within 0.6% of
the distributed line's and the sigma within 1.1%. The emitted model has the
same sections, so the engine is right about the circuit that is simulated.
(Until 0.19.0 a line had 40 sections at most: this one's eye was then 216.0
mV, 9% low, and its sigma 26.9.) And the losses take more than the lumping
does: 1.4 dB at Nyquist and 14% of the distributed line's eye, 10% below
the engine's figure. In the engine's own terms the margin is 2% lower with
the skin effect and 5% with both losses, and the sigma is higher (30.0 and
28.9 for 28.2): the losses damp the reflections that arrive after the
symbols a template knows, which the engine counts as noise, 1.5 mV rms of
them where the lossless lines leave 4 mV. The losses are assumptions, not a
package's data: copper of 1.7e-8 ohm m in the conductor the preset names
(20 um by 15 um; 2 um by 1 um on the interposer), a skin resistance that is
the root of the squares of the conductor's own and of a shell one skin
depth thick, inductance and capacitance unchanged, the return path free,
and a loss tangent of 0.02 at every frequency.

What this does not cover: the receiver. PyBERT's samples the line once a
symbol; pgrin's integrates over the symbol and matches, and nothing here
says anything of that detector, of its noise or of the BER estimate.
Crosstalk is in the file (the tests load the coupled lines' matrix and get
the engine's crosstalk back) but was not put to PyBERT. Both directions on
a line, and a channel measured or extracted rather than given as R, L and
C a metre, are not in it either: the engine still reads no S-parameters.
`tools/linkcheck/README.md` says how to run the comparison again.

## Many lanes: a UCIe module

A lane in a module is not alone. Its neighbours couple into it, and the lanes
are skewed against one another. `pgrin` takes both into the design:

- **Neighbours.** `--xtalk-c` and `--xtalk-l` give the capacitance and the
  mutual inductance per metre between the lane and the lane on each side. Or
  `--xtalk-db -23` gives the crosstalk the two are to produce at the Nyquist
  frequency, and the coupling is worked out from it (the same share of the
  line's capacitance and of its inductance). The engine takes the
  neighbours' worst data off the margin: crosstalk is bounded and its worst
  pattern is common, so it is not counted as noise. Their data edges may sit
  within `--xtalk-skew` (0.1 UI by default) of the lane's own, and the worst
  place counts. The testbench then has three lanes: the channel holds the
  neighbouring lines, and two more transmitters drive them with one PRBS9
  stream, so that both push the same way at once.
- **Lane skew.** `--lane-skew 0.07` says the lane may sit 0.07 UI either way
  from where its alignment puts it, as lanes that share one alignment do.
  The margin and the BER are then the worst over that range.
- **How far off a lane may be.** Every design reports the timing offset and
  the swing error at which its BER estimate reaches the target, each taken
  alone. `pgrin check --hold --skew 4p` runs the lane with its alignment
  loops held and its clock moved, as a lane aligned by another's would be.
- **The channel as UCIe grades one.** The voltage transfer at DC and at the
  Nyquist frequency, and the neighbours' crosstalk there as a power sum.

### The scenario

`--channel ucie-a` and `--channel ucie-s` set the ends of the link to what
UCIe specifies for its two package classes. The numbers are from public
summaries of the specification (the consortium's Hot Chips 2023 tutorial,
and a Keysight white paper that quotes the tables of revision 3.0), not from
the specification itself: check them there before relying on them. A link
generated this way is a study of what such a module asks of this receiver.
It is not a UCIe PHY.

| | advanced package, `ucie-a` | standard package, `ucie-s` |
|---|---|---|
| data lanes in a module | 64 | 16 |
| bump pitch | 25 to 55 um | 100 to 130 um |
| reach | 2 mm | 25 mm |
| pads, transmitter / receiver | 250 / 200 fF | 200 fF (125 fF for 32 Gb/s) |
| driver | 25 ohm, taken here: UCIe leaves it to the design | 30 ohm |
| receiver termination | none | 50 ohm to ground |
| swing | 0.4 V, UCIe's minimum | 0.4 V |
| voltage transfer at Nyquist, at least | -3 dB to 16 Gb/s, -5 dB at 24 and 32 | -7.5 dB (-6.5 dB at 16 Gb/s), and -4.5 dB at DC |
| crosstalk at Nyquist, at most | -23 dB to 16 Gb/s, -24 dB above | 3 x the transfer - 11.5 dB |
| lane-to-lane skew at the receiver | 0.07 UI either way to 16 Gb/s, 0.12 UI above | the same |
| supply noise, peak to peak | 80 mV at 4 and 8 Gb/s, 50 at 12, 40 at 16, 30 above | the same |

What the runs below take from it:

- The line between those ends is this README's illustrative interposer wire
  or organic trace. Both are inside UCIe's transfer limits (0 to -2 dB at
  Nyquist on the advanced package, where -3 to -5 dB is allowed), so the
  loss is not at its limit.
- The crosstalk is at its limit, all of it from the two neighbours. UCIe
  sums 19 aggressors; if 19 equal ones all pushed together they would move a
  decision as two neighbours 9.8 dB stronger would.
- The supply noise is counted as slow noise at the receiver, its rms the
  peak-to-peak value over 15.9. White noise (4 nV/sqrt(Hz)) and jitter (0.01
  UI rms) are the defaults.
- UCIe's lane-to-lane skew is given to `--lane-skew`: every lane of a module
  on one alignment.

### What it gives

Worst margin in sigma: blocks without offsets or mismatch, their thermal
noise as modelled above (it is 4% to 18% of the noise on the advanced
package, 2% to 7% on the standard one). A BER of 1e-15 needs 7.9 and 1e-27
needs 10.9.

Advanced package, 2 mm:

| rate | transfer at Nyquist | lane alone | crosstalk at the limit | and the lane skew | off the margin for crosstalk |
|---|---|---|---|---|---|
| 4 Gb/s | 0.0 dB | 32.3 | 28.5 | 22.0 | 10% |
| 8 Gb/s | 0.0 dB | 35.0 | 31.5 | 27.0 | 9% |
| 12 Gb/s | +0.1 dB | 51.9 | 46.5 | 38.3 | 10% |
| 16 Gb/s | +0.3 dB | 58.7 | 53.3 | 42.2 | 11% |
| 24 Gb/s | +0.3 dB | 55.1 | 50.9 | 32.3 | 8% |
| 32 Gb/s | -2.0 dB | 43.7 | 37.2 | 23.1 | 13% |

With crosstalk 9.8 dB over the limit (the 19 aggressors all at once) and the
lane skew, 16 Gb/s keeps 31.2 sigma and 32 Gb/s 13.8.

Standard package, 25 mm, receiver terminated:

| rate | transfer at Nyquist | lane alone | crosstalk at the limit | and the lane skew | off the margin for crosstalk |
|---|---|---|---|---|---|
| 4 Gb/s | -4.3 dB | 21.5 | 17.0 | 14.9 | 18% |
| 8 Gb/s | -4.1 dB | 21.0 | 15.2 | 13.3 | 23% |
| 12 Gb/s | -4.9 dB | 31.2 | 25.5 | 21.0 | 17% |
| 16 Gb/s | -4.2 dB | 31.6 | 28.7 | 24.3 | 15% |
| 24 Gb/s, 125 fF pads | -4.8 dB | 34.6 | 33.3 | 23.1 | 14% |
| 32 Gb/s, 125 fF pads | -5.7 dB | 17.4 | 15.3 | 12.4 | 15% |

On the long line crosstalk has nulls in frequency, and one falls at the
Nyquist frequency of 8 Gb/s: no coupling gives the limit there, so that row
uses the coupling of the 4 Gb/s row. With 200 fF pads 24 Gb/s still keeps
17.4 sigma, and 32 Gb/s misses the target (6.7): the pads reflect, and
reflections that arrive more than nine symbols late are counted as noise.
The line of these rows has a section to every fifth of the driver's edge,
60 sections at 8 Gb/s and 240 at 32. Until 0.19.0 it had 40 at most, which
cost the fast rows margin they have: 27.6 sigma alone at 24 Gb/s and 11.3
at 32, for 34.6 and 17.4.

Beside its neighbours, a lane may be 25% to 35% of a symbol from its timing
lock before the estimate reaches the target on the advanced package, and 19%
to 30% on the standard package (the least at 8 Gb/s). Its swing may be off
by 47% or more on the advanced package and by 32% (at 8 Gb/s) to 50% on the
standard one.

At the low rates the crosstalk limit takes more coupling than lines have: 40%
of the line's capacitance to each neighbour at 4 Gb/s on the advanced
package, against 8% at 16 Gb/s. A real module is quieter there.

Simulated on vamos, the lane with both neighbours driven, 450 bits checked in
each run and none wrong or tagged dubious:

| link | run | simulated line against the engine's |
|---|---|---|
| advanced, 16 Gb/s, crosstalk -23 dB | as generated | 1.3 mV rms, with 12 mV rms of crosstalk in it |
| | neighbours' edges 0.1 UI late, then early | 1.3 mV |
| | loops held, lane 0.07 UI late, then early | 1.2 mV |
| advanced, 32 Gb/s, -24 dB | as generated; held 0.12 UI late, then early | 1.3 mV, 12 mV of crosstalk |
| standard, 16 Gb/s, -24 dB | as generated; held 0.07 UI late, then early | 5 mV, 10 mV of crosstalk |
| standard, 32 Gb/s, 125 fF pads, -28.5 dB | as generated; held 0.12 UI late | 7 mV, 9 mV of crosstalk |

So the crosstalk the engine takes off the margin is the crosstalk on the
simulated line. With the neighbours driven the timing loop settles where it
does without them, and wanders more (0.3% of a symbol in place of 0.1%).

Three things the runs showed about the tool itself:

- The simulation has no noise, so it cannot show the tolerance figures. With
  its loops held, the 16 Gb/s lane still reads every bit 45% of a symbol
  off, by then tagging a quarter to a half of them dubious; at 30% it tags
  none.
- The longer the line, the further the simulated waveform is from the
  engine's, with or without neighbours: 1.1 mV rms at 2 mm, 2.2 mV at 10 mm,
  3.6 to 5.0 mV at 25 mm. A simulator time step four times smaller leaves it
  there, and so did three times as many line sections (40 on 25 mm until
  0.19.0, 120 since, at 16 Gb/s). The cause has not been found, so the
  standard-package figures rest on a less well checked line. It shows in
  the gain loop: a lane alone on 25 mm at 32 Gb/s (125 fF pads) reads every
  bit and settles its gain 2.1% under the engine's, where `pgrin check`
  allows 2% and so reports the link as failed (0.8% under with the 40
  sections of 0.18.0). Beside its neighbours, the row above, it is 1.0%
  under.
- A line of many sections found a fault in the model. As the forerunner of
  a first edge reaches the far pad, the pad is for a moment at a number too
  small for a double to hold whole (1e-320). The integrator squared its
  input with `pow()`, and of such a number, against a template that is
  exactly zero, OpenVAF's model has a derivative that is not a number: the
  simulator halved its step without end before that moment. The 32 Gb/s
  lanes on 25 mm stopped there with 220 sections or more; the square is a
  product now.

### A module on one alignment, and matchers with errors

`--lanes N` generates N lanes on one timing generator and one pair of
alignment loops, and `--mm-offset`, `--mm-gain` and `--mm-swing` give every
matcher and every lane errors of its own:

- `--mm-offset 5m`: rms offset of a matcher's reading at the decision (the
  integrator's pedestal and its comparator's offset together).
- `--mm-gain 0.02`: rms relative error of a matcher's gain.
- `--mm-swing 0.03`: rms relative difference of a lane's swing from the
  others'.

Two things follow from a matcher's errors, and the engine works both out
(`peregrine/lanes.py`):

- The decision compares two readings, so their errors come off its margin.
- The timing detector is the rising-edge matcher's reading against the
  falling-edge matcher's. An offset between those two looks like a timing
  error, and the loop moves the window until it cancels: 0.6 mV at a matcher
  for 1% of a symbol at 16 Gb/s. The gain detector compares one matcher with
  itself at the two ends of the amplitude dither, so offsets drop out of it.

On one alignment every lane's sampler adds its share of current to the same
two capacitors, so the loops settle where the lanes' detectors sum to zero:
the offsets average over the lanes, and each lane then sits off the shared
lock by its own skew and swing. With a loop to itself a lane takes out its
own skew and swing and gets the whole of its own offset.

The engine draws `--mm-trials` modules (300 by default), with every lane at
one end or the other of the lane skew, finds where each module's loops
settle and what margin each lane keeps, and says how many modules have every
lane inside the BER target: on one alignment, and with a loop to each lane.
A lane whose delay control would have to leave its range (0.12 to 0.88 of
the supply, about 19% of a symbol either way) has lost lock. It also draws
one module from `--mm-seed` and writes that one out: its errors are in the
`_mis<k>` blocks, its skews and swings in the testbench, and the engine's
prediction of where its loops settle is what `pgrin check` compares the
simulation with.

`--trim-steps 12` adds a third arrangement: one alignment, and under it a
fixed trim of each lane's own skew.

- **What it is.** Each lane makes its own ticks from the module's one delayed
  clock, later by its trim code times `--trim-step` (1/64 UI by default; 12
  codes either way reach 18.8% of a symbol). The delay line and the two
  loops are still the module's; the tick generator is then each lane's.
- **How it is set.** Each lane finds its own code, in a training phase with
  the loops held where they start (`train` high on `<name>_rx`). The lane's
  trainer puts its window a code late for four symbols and a code early for
  four, and its detector gathers the difference between the matched mismatch
  read at the two. Every 32 symbols (`--trim-avg`) that is a verdict: late
  read more, or less. The two readings are of the same matcher, so its
  offset is in both and drops out: what misleads a timing loop does not
  mislead the trim. Held loops leave a lane's whole skew to its trim, and the
  loops, once let go, have only the lanes' averaged errors to take.
- **Its verdicts are noisy, so they are counted.** Late and early are read on
  different symbols, and a matched reading changes from one symbol to the
  next: with the data before the edge, and above all with the other lanes'
  data. With crosstalk at UCIe's limit a reading scatters by 40% of its own
  size at 16 Gb/s (55% at 32), two to three times what it does on a lane
  alone. A code off its place moves the verdict by less than half its
  scatter (a fifth at 32 Gb/s), so near the right code a verdict is little
  better than a coin's. A code that stepped at every verdict wandered two to
  three codes either way in simulation (up to 5% of a symbol). So the code
  steps only when the verdicts one way are `--trim-votes` (4) more than
  those the other: far from its place that is 4 verdicts, 128 symbols a
  code; near it the code stays for long, on three or four codes in all.
  2048 symbols take it from the middle to either end.
- **The receiver's own noise makes them noisier still.** The simulated
  blocks have none. A reading that the detector holds carries 2.2 mV rms of
  it (see *The receiver's own noise*), twice its 1.0 mV of scatter from the
  data at 16 Gb/s on the advanced package. With it the engine has a trim's
  code spread by 0.9 to 1.2 codes rms, for 0.7 to 1.0 without: five to seven
  codes in all. The yields and margins below have it; the comparisons with
  simulation do not.
- **A window is not one clock cycle.** It runs over two cycles of the
  lane's delayed clock, and a new delay is taken up at the next clock edge,
  so the first two windows after the trainer moves the delay are partly at
  the old place. The detector skips them (the first version did not, and
  walked every lane to the same end). Of four symbols at a place two count,
  one in each half of the amplitude dither.
- **What the engine does.** It puts random data through the line and its
  neighbours and measures how a matched reading scatters at each window
  position, once for a design. From that, and from how the detector's holds
  average what they are given, it has the chance of each verdict at each
  code, and from the votes how much of the time the loop is on each code. An
  emulation of the trainer, hold by hold, agrees with it to within 8% in how
  far the code wanders (it is one of the tests). Training leaves a lane on
  one of the codes it wanders over,
  and each lane of each module drawn is given one by chance. For the module
  written out the engine gives each lane's likeliest code and the codes it
  may be left on, and `pgrin check` compares those with the codes the
  simulated lanes end on, and the shared lock with where their codes put it.

`--track` with it is a fourth arrangement: each lane keeps its own timing,
and the module has no timing loop.

- **What it is.** The trim's loop left running, on the data: the same
  trainer and detector, with `train` left high. It is the one-matcher form
  of the timing detector, the window dithered in time as the template's
  amplitude is for the gain. The module's delay control and its loop are
  not generated; the clock goes to every lane's trim delay as it comes, and
  what the lanes share is the gain loop.
- **Why not both loops.** A lane that follows its own data undoes whatever
  the shared loop does to it, so the shared detector's error never goes
  away and its control keeps moving. Simulated with both running, two of
  three lanes' codes were driven to their last and the third went about ten
  codes the same way.
- **What it does not suffer.** A matcher's offset is in the late reading and
  in the early one, so the lanes' timing does not move with the offsets. In
  the runs below the errors move it by 0.2% to 0.6% of a symbol rms whatever
  the offset (that is the swing and gain differences), against 0.6% to 9%
  for a module on one alignment.
- **What it costs.** The window is never still: a code late and a code early
  in turn, about a code that itself moves over three or four (five to seven
  with the receiver's own noise). One window in
  four spans a change of delay, part of it at the old place and the tick
  between a half longer or shorter. The engine averages the error rate over
  where the window is and gives as the margin the least it has anywhere it
  is a thousandth of the time; the window that spans a change it does not
  model, and the simulation, which has it, gave no wrong and no dubious bit.
- **What has to fit in the codes.** Everything a lane's window is off by: its
  own skew, and what all the lanes have in common, which the shared loop
  took before. 12 codes of 1/64 UI either way held UCIe's 0.12 UI (7.7
  codes), what the coarse tick leaves (up to 2) and the wander in every
  module drawn below, with little over: a receiver clock that is itself off
  needs more (`--trim-steps 16` reaches 23% of a symbol). A lane that needs
  more than it has stays at its last code. On the standard package at
  32 Gb/s there is nothing over: the coarse tick leaves the middle two codes
  to one side, and 5% to 7% of the lanes are on their last code, still
  inside the target.
- **What it follows.** At most a code in 128 symbols: 7.6 fs a symbol at
  16 Gb/s, 120 parts in a million between the two clocks. Simulated at 3 fs
  a symbol (`pgrin check --drift 3f`), the lanes followed the clock by 4 to
  5 codes (4.5 ps) with no bit wrong.
- **Where it settles.** Where the matched mismatch is least. That is not
  quite where the two edge matchers read alike, which is where a module on
  one alignment settles (2% of a symbol apart on a line terminated to
  ground), so the design's lock, its coarse tick and its margins are worked
  out for this detector.

Share of 2000 modules (advanced package) and 1000 (standard package) with
every lane inside 1e-15. Crosstalk at UCIe's limit, every lane at an end of
UCIe's lane skew, 2% rms gain error, 3% rms swing difference. The offset is
given also as a share of the integrators' range (0.48 V with ideal blocks,
0.12 V on SG13G2: there the same shares are a quarter of these millivolts).
The four arrangements are of the same modules: on one alignment, the same
with each lane's skew trimmed, each lane keeping its own timing, and a loop
of the first kind (two matchers compared) to each lane.

64 lanes, advanced package, 2 mm:

| matcher offset, rms | share of range | 16 Gb/s: one alignment | trimmed | own timing | a loop each | 32 Gb/s: one alignment | trimmed | own timing | a loop each |
|---|---|---|---|---|---|---|---|---|---|
| 1 mV | 0.2% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 99.7% |
| 2 mV | 0.4% | 100% | 100% | 100% | 98.8% | 100% | 100% | 100% | 27.7% |
| 5 mV | 1.0% | 100% | 100% | 100% | 0.1% | 100% | 100% | 100% | 0% |
| 10 mV | 2.1% | 100% | 100% | 100% | 0% | 99.6% | 100% | 100% | 0% |
| 20 mV | 4.2% | 99.95% | 99.95% | 100% | 0% | 75.8% | 98.2% | 99.8% | 0% |

16 lanes, standard package, 25 mm (125 fF pads at 32 Gb/s):

| matcher offset, rms | share of range | 16 Gb/s: one alignment | trimmed | own timing | a loop each | 32 Gb/s: one alignment | trimmed | own timing | a loop each |
|---|---|---|---|---|---|---|---|---|---|
| 1 mV | 0.2% | 100% | 100% | 100% | 99.5% | 99.5% | 100% | 100% | 100% |
| 2 mV | 0.4% | 100% | 100% | 100% | 49.0% | 99.6% | 100% | 100% | 73.6% |
| 5 mV | 1.0% | 99.8% | 100% | 100% | 0.4% | 95.0% | 100% | 100% | 1.1% |
| 10 mV | 2.1% | 92.4% | 94.4% | 100% | 0% | 75.0% | 97.0% | 100% | 0% |
| 20 mV | 4.2% | 68.2% | 77.3% | 100% | 0% | 33.7% | 71.3% | 99.9% | 0% |

The worst lane's margin in the median module, in sigma:

| | 5 mV: one alignment | trimmed | own timing | 20 mV: one alignment | trimmed | own timing |
|---|---|---|---|---|---|---|
| advanced, 16 Gb/s | 35.7 | 42.1 | 37.4 | 28.5 | 34.9 | 32.7 |
| advanced, 32 Gb/s | 18.4 | 28.0 | 23.7 | 10.9 | 19.8 | 19.4 |
| standard, 16 Gb/s | 20.9 | 23.7 | 21.7 | 12.0 | 15.5 | 19.1 |
| standard, 32 Gb/s | 10.2 | 13.0 | 12.2 | 5.9 | 9.4 | 10.9 |

All of these have the receiver's thermal noise in them, in the decisions and
in the trim detectors' readings.

What the tables show:

- **A loop to each lane fails on its timing, not on its decisions.** At 5 mV
  the offsets move a lane's lock by 8% of a symbol rms. At 16 Gb/s on the
  advanced package 10% of lanes then miss the target, and one module of 64
  in a thousand has every lane's delay control inside its range.
- **One alignment averages the offsets.** Over 64 lanes the same 5 mV move
  the lock by 1.5% of a symbol rms. The module takes about ten times the
  matcher offset.
- **One alignment alone leaves the lane skew in**, and where the margin is
  thinner that costs with the offsets. On 25 mm at 32 Gb/s a lane at 0.12 UI
  of skew keeps 12.4 sigma of the 15.3 it has beside its neighbours (the
  table further up); with the swing differences and 5 mV of offset one
  module in twenty then fails, and at 10 mV one in four.
- **The trim gives both.** On 25 mm at 32 Gb/s it takes the modules that
  pass at 10 mV from three in four to 97%, and at 5 mV to all of them.
  Where the margin was there already it gives the skew's share of it back.
- **A lane that keeps its own timing needs no shared timing loop.** As many
  modules pass as with the trim (to within the draw) wherever both pass
  nearly all, and more where offsets are large: they still move the one
  alignment of a trimmed module, and do not move these lanes. On 25 mm at
  20 mV every module passes at 16 Gb/s and all but one in a thousand at 32,
  for three in four and seven in ten trimmed.
- **It pays for that with a moving window**: against the trim, 4 to 5 sigma
  of the worst lane's margin on the advanced package at 5 mV (a ninth to a
  sixth of it) and 0.8 to 2.0 on the standard one. At 20 mV it is 2 sigma or
  less on the advanced package, and on the standard one these lanes keep 1.5
  to 3.6 sigma more than trimmed ones, whose alignment the offsets move.
- **The cost in circuits** of a trim is a tick generator, a trim delay, a
  trainer and its detector in every lane, and 2048 symbols of training.
  Trimmed, what stays shared is the part that mismatch hurts: the timing
  detector's loop. With each lane keeping its own timing the delay line and
  that loop go, and the trainer runs all the time.

Simulated on vamos, each module as drawn, every lane's bits checked and none
wrong or dubious:

| module | drawn errors | lock, predicted | simulated lock against it |
|---|---|---|---|
| advanced 16 Gb/s, 3 lanes | 3 mV, 2% gain, skew 0.07 UI | +16.2% of a symbol | +0.3% of a symbol; gain +0.3% |
| advanced 16 Gb/s, 4 lanes | 5 mV, 2% gain, 3% swing, skew 0.07 UI | +2.5% | +0.3%; gain -0.4% |
| advanced 32 Gb/s, 4 lanes | 5 mV, 2% gain, 3% swing, skew 0.12 UI | +2.9% | -0.7%; gain -0.1% |
| standard 16 Gb/s, 3 lanes | 5 mV, 2% gain, 3% swing, skew 0.07 UI | -0.8% | +1.1%; gain +0.5% |
| advanced 16 Gb/s, 1 lane, own loops | 1.5 mV | +6.2% | inside 1.5% |
| advanced 16 Gb/s, 3 lanes, each training its trim (a step a verdict) | 3 mV, 2% gain, skew 0.12 UI at both ends | codes +8 +8 -7 | codes +9 +7 -8; lock -0.1% of a symbol from where those put it; gain +0.5% |

Lanes keeping their own timing: three lanes on the advanced package with
3 mV of offset and 2% of gain error, their skews at both ends (0.07 UI, 4.5
codes, at 16 Gb/s; 0.12 UI, 7.7 codes, at 32 Gb/s). The codes are those each
lane was on while its bits were counted:

| run | codes, the engine's without the receiver's own noise | codes, simulated |
|---|---|---|
| 16 Gb/s, 4 votes, 450 symbols counted | +3 to +5, +3 to +6, -6 to -3 | +3 to +4, +3 to +4, -6 to -5 |
| the same, 3200 symbols counted | the same | +3 to +4, +3 to +5, -6 to -4 |
| a step a verdict, 1000 symbols counted | +2 to +7, +2 to +7, -7 to -2 | +2 to +6, +1 to +7, -7 to -3 |
| 4 votes, the receiver's clock 3 fs later every symbol | -2 to +2, -2 to +2, -10 to -7 | -1 to +1, -1 to +2, -9 to -7 |
| 32 Gb/s, 4 votes, 450 symbols counted | +5 to +10, +5 to +10, -10 to -5 | +5 to +6, +5, -7 |

In the first table's first row the three lanes' offsets and skews put the
shared lock a sixth of a symbol from the design's, and the simulation
settles there. In its last each lane starts at the middle code and finds
its own, a code from the engine's, with matcher offsets of 3 mV in the
readings; the lanes' skews are 0.12 UI either way, 7.7 codes. In the second
table each lane comes in from the middle code and stays where the engine
has it, the gain loop within 0.3% of the engine's; in the row with the
drifting clock that clock is 4.5 ps later by the end, and every lane's code
is 4 or 5 lower. Averaged over these and seven shorter runs (a lane alone,
lanes with and without crosstalk, skew and errors) the simulated lanes sit
a third of a code, 0.5% of a symbol, earlier than the engine has them; the
cause has not been looked for. No run had a wrong or a dubious bit. On
the short lines every lane's simulated waveform is within 1.3 mV rms of the
engine's, with 9 mV rms of the other lanes' crosstalk in it; on 25 mm it is
4.0 mV away (see above).

Not in this:

- Errors of the expected-waveform generators (their levels and their
  timing), and of the ticks from lane to lane, which with a tick generator
  in every lane are no longer the same ticks. A lane's matcher errors stand
  for all of its errors.
- How a trim that is found once holds over temperature and supply. (One
  that keeps following has no such question.)
- The receiver's own noise in the trim detector, and its comparator's
  offset: what scatters a reading here is the data, the other lanes and the
  line's noise. Jitter is not in the scatter either.
- A window that spans a change of the trim delay, as one in four does while
  a trim is trained or followed: the engine has the margins either side of
  it; only the simulation has the window itself.
- Lanes keeping their own timing on the long line, or with more than three
  lanes, in simulation: those figures are the engine's.
- What the errors of a real matcher are. The offsets are a parameter; one
  transistor matcher exists, at one corner, with no mismatch simulated.
- More than a few lanes in simulation. The yield figures are the engine's;
  the simulated modules have 1, 3 and 4 lanes.
- Lanes between the ends are taken to be alike, and crosstalk is counted
  from the three nearest lanes on each side.

### What this says, and what it does not

- **The decision has room.** At UCIe's conditions the least-mismatch decision
  keeps 40% to 70% of the integrators' range as margin after crosstalk and
  skew. Crosstalk at UCIe's limit takes about a tenth of the margin on the
  advanced package and 14% to 23% on the standard one.
- **Lanes should not be aligned one by one by comparing two matchers.** The
  skew UCIe allows between the lanes of a module is a fraction of what a
  lane tolerates, and that detector, which the transistor twin showed to be
  the delicate part, reads matcher offsets as timing error. One alignment
  for the module averages them (the tables above); the exception is a link
  whose margin the lane skew uses up.
- **They can be by dithering one.** A lane that compares its matched
  mismatch a little late with a little early is not misled by offsets, takes
  out its own skew, and follows a drifting clock; the module then needs no
  timing loop. Its verdicts are noisy and have to be counted, and its window
  moves, which costs a few sigma.
- **Blocks without offsets.** The margin tables leave out the offsets and
  mismatch of the matchers, which differ from lane to lane (the yield tables
  have them as a parameter). The receiver's thermal noise is in every figure
  as a model with one measured constant, from one circuit in 130 nm.
- **Ticks.** A symbol is divided into 16 ticks: 3.9 ps at 16 Gb/s and 2 ps
  at 32 Gb/s. With 8 ticks the margins are about the same (25 sigma for 23
  at 32 Gb/s on the advanced package), and a tick is still 3.9 ps there.
  Making and distributing those phases to 64 lanes is not designed.
- **Running nearer the noise.** With a parity bit to a block and the least
  certain bit flipped when it fails, the line can carry a wrong bit in a
  thousand million where the data has one in 1e15. How much swing that saves
  depends on how much of the noise a whole block shares: at UCIe's 16 Gb/s
  conditions nothing if the supply noise is the same for a whole block of
  65 bits, 15% to 22% of the line's energy if half of it is, and 45% if
  none is. The alignment loops would have to be slower than they are here
  to stay put at such a swing.
- **Power and area** of the receiver in a process UCIe is built in are not
  known. Its blocks that exist as transistors are in 130 nm, each with a
  layout: the integrator, and the comparators, which keep 4 Gb/s at the
  typical corner and not at the slow one.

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
- The sub-channel and power control. The dubious tags are produced but
  nothing uses them: the repair (`--repair`) keeps its own measure of the
  least certain bit. Frames that fail their check are sent again and data
  is kept off lanes that do not work (`--frame`, `--spares`), and the
  connection turns its drivers' swing down while few blocks are repaired
  and few rows sent again (`--power`): through the model's lanes that has
  been run against the testbench's coarse noise, counted over 64 rows and
  not the thousands it is generated with. The count of repairs it goes by
  is from a rule and not from the engine's figures for the lanes, and
  nothing turns a receiver's currents down. The frames' logic has been
  through synthesis and placement for one connection at three words, where
  it takes from a half of what the lane does to three quarters
  ("The frames' logic as hardware"): the plans do not count it, it is not
  routed, its clocks' trees are not balanced, words of 8 bits miss their
  clock at the slow corner (words of 16 and 32 meet it at both), and the
  connection's two halves' clocks are not brought to one. An end has no way to say it has nothing to send,
  and a frame is two blocks or more: a connection of single blocks does
  not come up, and is refused.
- Expected waveforms set at run time from a down-sampled capture: here they
  are fixed when the IP is generated.
- Channel detail: the line is a lumped ladder with constant R, L and C. There
  is no skin effect or dielectric loss, and no S-parameter input (`pgrin
  touchstone` writes the channel out; nothing reads one in). A section of
  the ladder is a fifth of the driver's edge long at most (and a line has 400
  of them at most: one that wants more says so in its report). On the 25 mm
  preset at 16 Gb/s that leaves the margin within 1% of a distributed
  line's and the worst-case eye at the pad 5% under it (see "The channel
  beside other tools"). Crosstalk comes from the lane on each side only,
  coupled along the line; bumps, vias and lanes further away are not modelled.
- A module's timing in circuits. `--lanes` shares the alignment loops, and
  without a trim the timing generator, among the lanes as blocks; how the
  ticks and template phases reach 16 or 64 lanes, and the delay cell of a
  lane's trim, are not designed. A lane that keeps its own timing (`--track`)
  has only its trim's codes to do it with: the coarse tick is still the
  generator's value, so a lane cannot go round the symbol, and it still
  skews its two edge templates, which this detector does not need. The
  lanes' bits come out on
  each lane's own clock and are not brought to one. Nothing of a UCIe link
  layer, training, sideband or lane repair exists.
- The BER estimate covers the noise given in the specification, the
  channel's own interference and the thermal noise of the matchers and
  comparators as modelled. It leaves out offsets and mismatch unless they
  are given, and flicker noise, the noise of the expected-waveform and
  timing generators, and what comes in on the receiver's supply. It takes
  the alignment to sit where it locks: how far the line's noise moves the
  shared loops about is not modelled, and at a swing trimmed towards the
  noise that is no longer small.
- The model has been simulated on vamos only, not on a commercial Verilog-AMS
  simulator.
- A transceiver macro's inside. `pgrin macro` writes the six views of one,
  and they are its outside: an allowance for a size, assumed timing, a frame
  for a layout, a netlist with no devices. The first one being filled is the
  200 Mb/s link of `contrib/ethercat`; "A link as a hard macro" lists what
  of it is a circuit and what is not.
- Both directions on a line beyond the model with both ends sending
  (`--both`): the engine's margin with the two sets of levels in it, a
  driver that holds its resistance, something that finds the step between
  the sets from the line, and modules, trims and repair with it.
- The timing generator beyond its twin. With its edges every bit of the
  link is right, and the link passes at the three corners with the
  generators' twin, which leaves an output between two levels where two
  phases overlap; as the generators' blocks are written it passes at the
  typical and fast corners with the cells' edges and at the fast one only
  with the layout's. It makes the ticks of a window whose place in the symbol is
  fixed when the IP is generated: the taps are not turned round, so a
  receiver cannot find its window with it or follow a clock that is not
  its own. The loop from its reset was
  run on the version before the outputs' gates were changed, as cells; the
  layout's circuit has been run with the line held only. It takes 1.3 mW
  as standard cells and 1.6 mW from its layout.
- Layouts for the generators', the delay's and the alignment loops' twins
  (each has runs with its parts' errors drawn, on its bench and in the
  link: see its section), the delay's own noise, corners and mismatch for
  the integrator's, and supply pins on the blocks. The integrator's
  layout has been run at the typical corner only, and its wiring leaves it
  less gain than the block has: the timing loop moves further about its
  lock with it (see its section).
- The comparators and the selection at the slow corner, and with more to
  spare at the typical one. From its layout the circuit decides right at
  4 Gb/s at the typical and the fast corner. At 0.9 of the supply and 125 C
  it is right at 2 Gb/s: a comparator alone takes a symbol and a half to
  its verdict there. Described with the comparators.
- The driver and the comparators beyond that. The driver has nothing
  that holds its output resistance over the corners, no regulator for its
  supply at the swing, and no pad or protection on it. The comparators'
  trims have nothing that finds their codes and writes them, and a code
  found once is some millivolts off when the temperature or the supply has
  moved; their reference and their two clock phases come from ideal
  sources. The model
  still has the block that compares all the time: it does not have the two
  symbols the circuit takes to give a bit, and its alignment loops are told
  which matcher's reading to keep while the integrators still hold it, which
  a circuit cannot do without keeping the readings longer.
- The serializer, the deserializer and the pattern generator beyond their
  blocks. The trees (`--ser tree`, `--des tree`) and the pattern generator
  (`--pattern`) have cells and layouts, and the circuits extracted from the
  layouts work at 4 Gb/s on SG13G2 at the typical and fast corners, and up
  to 5 Gb/s; at the slow corner they reach 3 Gb/s, not 4. The extractions
  have no capacitance between wires and ideal supplies (nor have the
  driver's and the comparators'), nothing drives a pad
  from a block, the deserializer's bits and clock are ideal, and no block
  has been placed beside another. The framer of a repair and the repair
  logic have not been mapped to cells at all, and the pattern generator has
  no checker. The default serializer and deserializer are still the shift
  registers; the serializer's, in those cells, goes to 1.3 Gb/s.
