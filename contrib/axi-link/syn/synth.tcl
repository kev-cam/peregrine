# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
#
# One end of an AXI4 link on the IHP SG13G2 standard cells, the same way for both:
#   TOP=top_pulp|top_d2d yosys -m slang -c syn/synth.tcl      (from this directory; make synth)
# top_pulp: PULP's serial link as it ships, its physical layer and all.  top_d2d: the same
# layers on the Smart SERDES pair, all but the macro (which is not in the figures).
# The sources are read by the slang front end (PULP's are SystemVerilog that yosys's own
# does not read); build/syn.f is bender's list of them.  Gates are chosen for 125 MHz.
yosys -import
set top $::env(TOP)
set pdk $::env(PDK_ROOT)/ihp-sg13g2/libs.ref
set lib $pdk/sg13g2_stdcell/lib/sg13g2_stdcell_typ_1p20V_25C.lib
set slink build/serial_link

set args [list --top $top -D SYNTHESIS -I $slink/src/regs -I ../ethercat/rtl]
set f [open build/syn.f]
foreach line [split [read $f] "\n"] {
    set line [string trim $line]
    if {[string match "+incdir+*" $line]} {
        lappend args -I [string range $line 8 end]
    } elseif {[string match "+define+*" $line]} {
        lappend args -D [string range $line 8 end]
    } elseif {$line ne ""} {
        lappend args $line
    }
}
close $f
if {$top eq "top_d2d"} {
    lappend args rtl/d2d_pkt.v rtl/axi_d2d.sv build/d2d/macro/d2d_serdes_bb.v
}
lappend args syn/tops.sv
read_slang {*}$args

synth -top $top -flatten
dfflibmap -liberty $lib
techmap -map syn/latch_map.v
abc -D 8000 -liberty $lib
hilomap -hicell sg13g2_tiehi L_HI -locell sg13g2_tielo L_LO
opt_clean -purge
tee -o build/syn/$top.stat stat -liberty $lib
write_verilog -noattr build/syn/$top.syn.v
