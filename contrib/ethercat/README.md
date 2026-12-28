# EtherCAT slave controller with a die-to-die link, for IHP SG13G2

An EtherCAT slave controller (ESC) as RTL, and the link layer that lets its
ports talk die to die through a Smart SERDES hard macro instead of through
Ethernet PHYs. The target is a die on SG13G2 that sits in a row of dies: each
die is an EtherCAT slave, and the frames go from die to die over one pair
each.

It is an IP project in Peregrine's `contrib`: the controller is its own
design, and its link's SERDES macro is one that `pgrin` writes.

## What is in it

| | |
|---|---|
| `rtl/esc_*.v` | the controller |
| `rtl/d2d_link.v`, `rtl/d2d_code.vh` | the die-to-die link between a port and the macro, and its line code |
| `rtl/esc_d2d_die.v` | a die of the row: the controller, a link at each of its two ports, two macros |
| `build/d2d/macro/` | the macro's views, which `make` has `pgrin` write: LEF, Liberty, black box, the model of its pins, GDS, CDL |
| `sim/sii.py` | a device's description, and from it the EEPROM image and the ESI file |
| `tb/`, `sim/` | the simulation: Verilator, a harness in C++, a master and the tests in Python |
| `soem/` | SOEM, somebody else's master, run against the model |
| `syn/`, `pnr/` | synthesis on the SG13G2 standard cells (yosys), timing (OpenSTA), a die placed and routed (OpenROAD) |
| `tools/d2dcode.py` | the line code, and the Verilog table made from it |

## The controller

**Kept:** frame forwarding with a port that closes and turns frames round
when its link is gone, the datagram parser with all fourteen commands, FMMUs,
SyncManagers (three-buffer and mailbox), the AL state machine in hardware,
the SII EEPROM interface (I2C), watchdogs, error counters, events to the
master (IRQ field) and to the application (interrupt line).

**Left out, as asked:** distributed clocks. Registers 0x0900 to 0x09FF read
as zero and take no write, the feature register (0x0008) says no DC and no
64 bit DC, and there are no SYNC0/1 or latch pins. The ESI file has no `Dc`
element and the EEPROM no DC category, so a master offers no DC mode. The
application is told of new outputs by a pulse for each SyncManager write
that took effect (`sm_wr_evt`) and by the interrupt line: it can run on that
event or run free.

**Not there either, and not asked for:**

- FMMUs map bits, with two limits. The FMMUs of one direction that meet in
  one logical byte may need two physical bytes between them that the byte
  before did not leave (a controller with a faster clock inside has time for
  more): three that read from three places in one byte are too many. What
  is over is not done, and the datagram's working counter then does not
  count that direction, so a master sees it and gets no wrong data unawares.
  And a register is written through an FMMU by whole bytes only.
- EtherCAT in UDP is not recognised (EtherType 0x88A4 only, with or without
  one VLAN tag).
- No MII management interface, no register write protection (0x0020,
  0x0030), no reset by the master (0x0040), no user RAM at 0x0F80, no LED
  outputs.
- The state machine in hardware is for a device without a mailbox: outputs
  on SyncManager 0, inputs on SyncManager 1, no CoE. With `HW_ESM = 0` the
  AL registers are left to a processor on the application bus, as in other
  controllers: three tests of that, and no slave stack has been run on it.

Frames go Port 0, processing unit, Port 3, Port 1, Port 2 and back to
Port 0 through the ports that are open; `NP` is 1 to 4 and only 2 has been
simulated. A frame is changed as it passes, one clock period late in the
processing unit; a port's receiver adds the lag of its elastic buffer and
four bytes that it holds back to take the check sequence off. From a port's
input to another's output is 19 periods of the 25 MHz clock through the
processing unit (0.78 us, measured in simulation) and 18 without it (0.73 us):
two to three times what a controller with a 100 MHz clock inside needs.

What the master writes to a register takes effect when its frame has ended
with a right check sequence, as the standard has it; a frame that came
damaged changes nothing, is sent on with a wrong check sequence and one
nibble more, and the next station counts it as forwarded.

An FMMU maps a run of logical bits on a run of physical ones that begins at
any bit, so a logical byte is eight bits out of two physical bytes, and what
is written goes to bits of two. The processing unit has two fetches and two
writes for each byte that passes; a mapping keeps the upper of its two
physical bytes for the next logical byte, and holds back the bits for a
physical byte until the next logical byte has completed it, so that a byte
of a SyncManager's buffer is written once. The master's reads go to the
memory first; its writes wait their turn in a queue of eight, and a frame's
effect is taken over when the queue is empty. A mapping that goes on needs
one fetch and one write a byte, which the queue keeps up with; it fills
only where mappings begin, end and meet, and a write that finds it full is
refused and the datagram's writes not counted.

The process memory has two ports, the master's and the application's, each
reading or writing a byte in a clock period. `rtl/esc_ram.v` is a model;
`rtl/sg13g2/esc_ram.v` has the same pins on two of the PDK's two-port SRAMs
(`RM_IHPSG13_2P_512x8`, 1 kB), and the tests of one controller pass with the
PDK's Verilog model of them (`make build/esc_sim_sram`), the writes under a
mask of bits included. The macros do
nothing about both ports at one address in the same cycle.

### Numbers

Two ports, four FMMUs, four SyncManagers, on the SG13G2 standard cells with
yosys (no placement, no wires):

| | |
|---|---|
| controller | 26 792 cells, 4 604 flip-flops, 0.453 mm2 of cells |
| process memory, 1 kB | not in that: two `RM_IHPSG13_2P_512x8`, 0.115 mm2 |
| link adapter, one port | 936 cells, 150 flip-flops, 0.015 mm2 |
| a die's logic: the controller and two adapters | 28 658 cells, 4 900 flip-flops, 0.482 mm2 of cells |
| the two macros | not built: 0.146 mm2 each is what their views allow, a coil of 180 um in it |
| timing at 25 MHz | see the die below: this netlist has no buffers, and one gate in it drives 305 others |

Most of the flip-flops are the registers a master writes, each with its
shadow. Mapping bits and not bytes is over a quarter of the cells: with
FMMUs by the byte the controller was 19 478. `make sta` times this netlist
as it is (6.6 ns of slack at the typical corner, 6.0 ns short at 1.08 V and
125 C), which says little: the path is from the application's address
through the one gate that selects among the registers for 305 others, and
place and route gives such nets their buffers.

### A die, placed and routed

`make pnr` is a first place and route of a whole die with OpenROAD
(`syn/synth.tcl`, then `pnr/die.tcl` in `build/pnr`): the logic of
`rtl/esc_d2d_die.v` on standard cells, the process memory as the PDK's two
SRAMs, and the two SERDES macros by their views. The die is 1.7 x 1.1 mm,
which was chosen and not shrunk: the macro towards the master is at the left
edge, mirrored so that its pins face the core, the other at the right, the
memory at the top.

| | |
|---|---|
| cells | 29 479 from synthesis; 2 813 buffers added for long and heavy nets, 1 466 for the clocks |
| core used | 56% (0.95 mm2 of cells and macros in 1.7 mm2) |
| clock skew | 0.05 ns on the 25 MHz clock |
| the 25 MHz clock's paths, wires estimated from global routing | worst slack 18.0 ns of 40 (typical corner) |
| the routed die timed afresh (`make corner`), wires estimated from the placement, typical corner | 24.0 ns on the 25 MHz clock, 15.5 ns of the half period on the macros' receive clocks; hold met by 0.02 ns |
| the same at 1.08 V and 125 C | 20.0 ns and 14.2 ns; hold misses by 0.02 ns |
| routing | 2.33 m of wire on Metal2 to Metal5, 251 823 vias, no violation left by the router after seven passes |
| over the macros' inductors and their margins | nothing of the chip's on any layer (`pnr/check_clear.py`) |

![The die placed and routed: logic round the two SRAMs at the top and between the two SERDES macros at left and right; over each macro only the power straps that reach its supply pins, and nothing over the part with the inductor](doc/die_routed.png)

Hold needed repair because the macro's Liberty view assumes 0.5 ns of hold
at its data pins, which a register next to it does not give by itself; it
was repaired at the typical corner only, and at the slow one a path is
0.02 ns short. The cells have to be spread (a placement density of 0.40)
and part of each layer's tracks kept back from the global router: packed
tighter, the detailed router was left with thousands of shorts on Metal2.

The words from a macro change on its receive clock's falling edge, by its
Liberty view, so the registers that take them have half a period. OpenROAD's
reports in the session that built the clock trees leave those paths out;
`pnr/corner.tcl` reads the routed die back and times all of it, at either
corner. The slow corner's figures are of cells placed and buffered for the
typical one, with wires estimated from the placement: by that estimate the
25 MHz clock has 24.0 ns at the typical corner, where the global router's
wires leave 18.0.

Not done on it: buffering and hold repair for the slow corner, timing with
extracted wires, antenna repair, fill, and the PDK's design-rule check of
the result (the router's "no violation" is of its own rules). The macros in it are frames, and the
SRAMs' supplies are connected by the power grid's defaults, unchecked.

## The die-to-die link

It carries an MII's six signals each way, the four data bits with DV and ER,
at 25 MHz: 150 Mb/s before the line code. The line code makes each symbol a
word of eight bits with four ones (`tools/d2dcode.py`): 200 Mb/s on the
pair, eight times the reference, no DC content, runs of five bits at most,
and any single wrong bit is seen. Both directions are on the one pair at
once; that is the macro's business, and the model has it as a line of three
states.

- **Elastic buffer.** The receive side runs on the macro's recovered clock
  up to the controller's port, whose FIFO is the one crossing to the die's
  own clock. It starts a frame a fixed lag behind and the lag is what the
  clocks may drift by in a frame. With the default lag the longest frame
  (1518 bytes) passes with the two clocks 1000 ppm apart; with none it runs
  empty at 1500 ppm, and the controller counts it.
- **Training only between frames.** A burst is six words of the training
  pattern and four for the macro to recover. It begins only when the port is
  not sending and the controller has no frame arriving at any port. A frame
  that begins to arrive just then reaches a transmitter 15 clock periods
  later (12 with the elastic buffer's lag set to its least; measured), and
  the burst with its recovery is 11: it is over by then. The bench counts
  every cycle in which a frame and a burst met, and the tests require none.
- **Loss of lock is link down.** The macro's lock gone, the word boundary
  gone, too many words that are not words, or the other end back at its
  training pattern: the link drops, the controller closes the port, and
  frames turn round in front of it. The other end sees the training pattern
  and does the same.

## How it has been checked

`make` builds the simulators (Verilator) and has `pgrin` write the macro's
views; `make test` runs 109 tests in a quarter of a minute:

- frames: addressing, the working counter for every kind of command, what is
  changed on the way, damaged frames, frames that are not EtherCAT, short
  preambles, frames with the least gap;
- ports: the way round, loop control, a port that loses its link, a frame
  that circulates, clocks that differ;
- process data: both SyncManager modes from both sides, a reader that is
  overtaken by the writer;
- FMMUs: 650 datagrams over mappings drawn at random (bit offsets, lengths,
  FMMUs that meet in a byte and overlap) against an account of the standard
  that looks up every bit on its own (`sim/fmmuref.py`): the data returned,
  the working counter and the memory afterwards; 80 frames of several such
  datagrams, each seeing what the one before wrote; the mappings masters
  make (bits packed after another slave's, a SyncManager under shifted bits,
  a register's bit among the inputs); and where more is asked than the
  controller does (120 mappings past the limit of two a byte, and a build
  with two places in the write queue), that what is not done whole is not
  counted;
- the state machine, the watchdog, the EEPROM;
- two dies joined by the link: bring-up, every nibble, longest frames with
  the least gap between clocks 200 ppm apart, a die that goes away and comes
  back.

The master in those tests was written with the RTL, from the same reading of
the standard. For a reading that is not mine, **SOEM** (1.4.0) is linked to
the model with its own Linux driver unchanged, its socket and clock calls
answered by the simulation (`make build/soem_test`, with a SOEM checkout at
`SOEM_DIR`). It finds the slave, reads the EEPROM, configures the
SyncManagers and FMMUs from the EEPROM's categories, takes the slave to
Operational, exchanges process data for 200 cycles with a right working
counter and right data both ways, sees the watchdog's error when it stops,
and takes the slave down again.

Not done: the EtherCAT conformance test tool, any master but those two, any
hardware. The macro in these simulations is a model of its pins: nothing
here says the link works electrically.

## The macro

The macro is `pgrin`'s. `make` writes its views into `build/d2d/macro` with

```sh
pgrin gen --name d2d --rate 200M --process sg13g2 --length 2m --word 8 --ser tree --des tree --bidir --t-edge 50p
pgrin macro d2d --inductor 180
```

**They are the macro's outside.** The size is an allowance, the Liberty
timing is assumed, the GDS is a frame and the CDL has no devices;
`d2d_serdes.json` beside them lists what is missing. Its circuits are being
built in the generator, block by block: the generator's README ("What there
is of a macro's inside") says which exist at this rate and what was measured
on each. The driver's edge is the one its circuit has, 50 ps, not a tenth of
the symbol. The engine gives the link 17.3 sigma of margin at 200 Mb/s with
both directions on the pair and a replica of each end's own drive that is 2%
and 0.02 UI off (22.5 sigma for one direction alone), at 2.07 pJ for a bit:
the line is held between two drivers. The one inductor of 180 um is a stand-in: what the
macro's inductors are for, and so how many and how large, is not settled.

The abstract closes every layer over an inductor and 40 um round it, and the
frame forbids fill there. In a trial floorplan (OpenROAD, power straps on
both top metals, the macro's pins routed) nothing of the chip's is over that
area on any layer.

### Its pins

```
ref_clk      in   25 MHz
rst_n        in
tx_data[7:0] in   on ref_clk; bit 0 goes first
rx_data[7:0] out  on rx_clk; begins at any bit of the other end's word
rx_clk       out  the other end's clock, recovered, a word long
lock         out  the receiver has the other end's bits
train_req    in   the other end is sending the training pattern: adapt
train_busy   out  adapting; rx_data means nothing
pad_p, pad_n      the pair
```

`train_req` is held from reset until `lock`; after that it comes in bursts.

## Licences and names that are not ours

This directory is under Peregrine's licence (see `LICENSE` and
`COMMERCIAL.md` at the top). That is a licence to what is written here and
to nothing of anybody else's: EtherCAT is a registered trademark and a
patented technology, licensed by Beckhoff Automation GmbH. A slave
controller needs their licence to be sold, and a device needs a vendor id
from the EtherCAT Technology Group: the one in `sim/sii.py` is a
placeholder. SOEM is GPL v2 with an exception for linking; it is not in this
repository, only the glue that lets its driver talk to the model
(`make build/soem_test SOEM_DIR=...`).
