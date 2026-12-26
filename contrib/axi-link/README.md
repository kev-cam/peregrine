# AXI4 between two dies, on one pair

An AXI4 link from one die to another, and a comparison of it with an open
one that does the same job: PULP's serial link
([pulp-platform/serial_link](https://github.com/pulp-platform/serial_link),
the die-to-die link of their Occamy chiplets). PULP's link is all digital:
data wires with a clock sent along, eight wires and a clock each way as it
ships. Here the same AXI4 and link layers, PULP's own, run on a Smart SERDES
pair instead: two wires, both directions at once, 4 Gb/s.

Both are built for the same process (IHP SG13G2) with the same tools, carry
the same traffic in the same test bench, and are checked by PULP's own
checker; PULP's own test bench passes on both.

## What is whose

PULP's sources are fetched when this is built (`make`: git at a fixed
commit, then their `bender`) and are not in this repository. They are under
the Solderpad Hardware License 0.51.

| | |
|---|---|
| PULP's | the configuration registers (`slink_reg`), the protocol and data link layers with their credits (`slink_serializer`, which they offer "for other consumers that want to drive a different physical backend"), the clock gate, the reset and the AXI isolation of their top (`slink_isolate`); for the comparison, all of their link as it ships, physical layer included; their AXI and APB libraries; in the tests their checker `axi_chan_compare` and their test bench `tb_axi_slink` |
| ours | `rtl/d2d_pkt.v`: the serializer's 16-bit packets in the macro's 32-bit words; `rtl/axi_d2d.sv`: PULP's layers, that, and the macro put together, with `slink_isolate`'s ports and the pair in place of its eighteen wires; the macro (`d2d_serdes`, whose views `pgrin macro` writes); the test benches and the scripts |

## The pair's packet layer

The macro takes a word of 32 bits in each cycle of its reference, which is
the die's 125 MHz clock, and puts it on the pair at 32 times that; what it
receives it hands over the same way on the other end's clock, recovered,
its words beginning at any bit. `d2d_pkt` makes a link of that:

- **A word is four code words** of the line code the EtherCAT project has
  (`../ethercat/tools/d2dcode.py`: eight bits, four of them ones, so the
  line has no DC content and any one wrong bit is seen). Three carry a
  packet: a data code word is one of 48, a nibble and one of three, so three
  of them are 12 bits and one of 27, and 16 of those 27 are the packet's
  other four bits. The fourth marks the word and can ask the other end for a
  training burst. A packet a cycle: 16 bits of every 32 on the line.
- **The word boundary** is found on the patterns an end sends before it has
  anything to say (three sync words and an idle one, then three idle and a
  sync): of the 32 bit positions only one reads so.
- **Bring-up, link down, retraining** as in the EtherCAT link: training
  pattern until the macro has lock, sync until the boundary is found, idle
  until the other end is there; down on loss of lock or boundary, on too
  many words that are not words, or when the other end starts again. A
  training burst now and then, and when the other end asks: the layer above
  is held off for it (its ready goes low), which a frame of Ethernet could
  not be.
- **The crossing** from the recovered clock to the die's is a buffer of 16
  packets. PULP's credits keep what is on its way within that.
- **A packet with a wrong bit** is dropped and counted, and the receiver
  asks for a burst. Nothing sends it again: PULP's link layer does not, on
  its own wires or on these.

The receiver takes three cycles over a word (the bit position, the four
code words, what they are together), because one cycle of 8 ns does not
hold all three on these cells.

## The two beside each other

At 125 MHz on both dies. "As it ships" is one channel of eight data wires
and a clock each way, both edges of the clock used.

| | PULP's serial link | the same layers on the pair |
|---|---|---|
| wires between the dies | 18 | 2 |
| on a wire | 62.5 Mb/s: the clock that goes with the data is made from the die's and is a quarter of it at most (an eighth as it comes out of reset) | 4 Gb/s, both directions at once |
| packets of 16 bits | one in four cycles (in eight out of reset) | one a cycle |
| AXI carried, both ways together, nothing holding it back (simulation) | 685 Mb/s (336 out of reset) | 2 608 Mb/s |
| the same for each wire | 38 Mb/s | 1 304 Mb/s, 34 times as much |
| with valids and readys at random | 648 Mb/s | 1 583 Mb/s |
| logic of one end (yosys with the slang front end, SG13G2 cells) | 8 970 cells, 2 225 flip-flops, 0.182 mm2 | 9 301 cells, 2 107 flip-flops, 0.183 mm2, the macro not counted |
| placed and buffered (OpenROAD; clocks ideal, wires from the placement): worst slack on the die's clock, typical and slow corner | 3.6 and 2.3 ns of 8 | 3.4 and 2.0 ns of 8 |
| the same on the clock the data comes in on | 15.2 and 14.7 ns of 32 | 5.1 and 3.4 ns of 8 |
| the two dies' clocks | need have nothing to do with each other (PULP's test has them 8% apart) | two references of one nominal frequency: run 2000 ppm apart either way and on one clock |
| one wrong bit on the wires | is not noticed: wrong data comes out of the AXI port | is noticed by the receiver, which drops the packet, says so and asks for a burst; the layers above still lose it, and the traffic goes wrong or stops |
| analogue circuits | none | the macro, which is not built: see below |

"AXI carried" is the bits of the five channels' beats that crossed, as
PULP's test bench counts them, over the time the traffic took: a beat is 96
bits of packets for 71 to 74 of AXI, and the read and write bursts have 1 to
16 beats; 1 600 bursts on each. With a training burst every 1024 cycles,
a thousand times as often as it has them, the pair carries 2 598 Mb/s.

The logic is the same size and as fast: the layers above are the same, and
the packet layer costs what PULP's physical layer does. What the pair buys
is wires, nine for one, each carrying 34 times as much; what it costs is the
macro.

### What the pair's side stands on

The logic is real: it is what was synthesised, placed and simulated. The
macro is not built. What stands in for it:

- **In simulation** the model `pgrin macro` writes: the macro's pins and
  their timing, with a receiver that follows the other end's clock. It says
  nothing of margins or noise.
- **That 4 Gb/s both ways on 2 mm of interposer works** is pgrin's engine:
  18.8 sigma at the decision with this end's own signal taken off by a
  replica 2% and 0.02 UI off, 115 fJ a bit on the line (`pgrin gen --rate
  4G --length 2m --word 32 --ser tree --des tree --bidir`). The engine's
  channel arithmetic has been checked against other tools (the main README,
  "The channel beside other tools"); its receiver has not.
- **Circuits** exist for one direction of a 4 Gb/s lane, as transistors
  laid out on SG13G2 (the main README's twins): the line driver 270 um2, the
  four integrators 1 810, the comparators and the selection 2 504, a
  serializer's tree 1 910 and a deserializer's 1 717 for words of eight:
  0.008 mm2 and 9.7 mW. At the slow corner the comparators do not keep 4
  Gb/s. Not designed: the clock multiplier and the timing loops, the
  generators of the expected waveforms, bias and calibration, the replica
  that both directions on one pair need, the trees for words of 32, the
  pads.
- **The macro's views** allow 0.167 mm2 (0.56 by 0.30 mm, a coil of 180 um
  in it as a stand-in; a word of 32 has 70 pins on its side, which is what
  makes it 0.30 mm high).

So the comparison of the digital parts is like for like, and the pair's
rate and what it costs in silicon and power are an estimate with the gaps
named.

## How it is checked

`make` fetches PULP's sources, has pgrin write the macro's views and builds
the test benches with Verilator; `make test` runs them (20 s):

- **The packet layer by itself** (`tb/tb_pkt.sv`): two of them, each one's
  words reaching the other 0 to 31 bits late. Every one of the 65 536
  packets crosses each way in order at each of the 32, with training bursts
  from both ends among them. A wrong bit in a word costs exactly one packet,
  the receiver says so, and the other end sends one burst more.
- **Both links in one test bench** (`tb/tb_axi_link.sv`): two dies, random
  write and read bursts from both ends (`tb/axi_traffic.sv`: a manager and
  a subordinate as clocked machines), and PULP's `axi_chan_compare` on each
  direction: every beat of every channel that goes into one die has to come
  out of the other. 800 bursts on each; the pair with its references 2000
  ppm apart either way, 300 ppm, and on one clock; a training burst every
  1024 cycles while the traffic runs.
- **A wrong bit on the wires** of each: on PULP's the checker finds wrong
  read data; on the pair the receiver reports the lost packet at once, and
  then the checker finds a beat wrong or the traffic stops for want of the
  packet, as it falls.

`make their-tb` runs **PULP's own test bench** (`test/tb_axi_slink.sv`:
their random manager and subordinate, their checks) on their link and on
the pair. `tools/their_tb.py` says what is changed in it for that: two
counters made static, which Verilator insists on, and for the pair the two
dies' clock periods and the two instances. It ends with nothing reported on
both, five write and five read bursts from each end. It is slow, four or
five minutes each: their classes ask a constraint solver at every
randomisation, and Verilator hands each question to z3.

`make synth`, `make sta` and `make place` are the figures of the table:
yosys with the slang front end (PULP's SystemVerilog is more than yosys's
own reads, and more than sv2v does), OpenSTA, and OpenROAD placing each
netlist and buffering its heavy nets before it is timed. Before placement
the timing says little: PULP's reset register drives every flip-flop of the
link through no buffer.

## What it needs

`bender` (PULP's), Verilator 5 and, for `make their-tb`, `z3` on `PATH`;
for `make synth` the slang plug-in of yosys (`YOSYS_SLANG` says where
`slang.so` is; with yosys 0.58 the plug-in's revision 731cb24 builds),
OpenSTA and OpenROAD, and the PDK (`PDK_ROOT`).

## Not done

- The macro (above), and so nothing of the pair's side in silicon terms
  beyond the logic.
- More than one channel on PULP's side or more than one pair on this: their
  link is made to be widened (Occamy's has many channels), and so is a lane.
  The table is one of each as they come.
- Anything that sends a lost packet again.
- Clock trees, routing, the slow corner's own buffering: the placed timing
  has ideal clocks and estimated wires.
- A run of PULP's test bench longer than five bursts of each kind from each
  end.
