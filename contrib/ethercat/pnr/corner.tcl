# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
# The routed die read back and timed afresh at a corner of the cells and the SRAMs: the cells as
# placed and buffered at the typical corner, the wires estimated from where the cells are.
#   make corner   (which is: cd build/pnr && CORNER=slow_1p08V_125C openroad -exit ../../pnr/corner.tcl,
#                  and the same for typ_1p20V_25C)
# die.tcl's own reports, made in the session that built the clock trees, leave out the paths from
# the macros' receive clocks; a session that reads the result has them.
# The SERDES macro's Liberty has one corner, and its numbers are assumed (see pgrin macro).
set corner $::env(CORNER)
set pdk $::env(PDK_ROOT)/ihp-sg13g2/libs.ref
set lib $pdk/sg13g2_stdcell
set ram RM_IHPSG13_2P_512x8_c2_bm_bist
read_lef $lib/lef/sg13g2_tech.lef
read_lef $lib/lef/sg13g2_stdcell.lef
read_lef $pdk/sg13g2_sram/lef/$ram.lef
read_lef ../d2d/macro/d2d_serdes.lef
read_liberty $lib/lib/sg13g2_stdcell_$corner.lib
read_liberty $pdk/sg13g2_sram/lib/${ram}_$corner.lib
read_liberty ../d2d/macro/d2d_serdes.lib
read_def die.def
read_sdc ../../pnr/die.sdc
# the layers' resistance and capacitance: the lines die.tcl has for them
set f [open ../../pnr/die.tcl]
foreach line [split [read $f] "\n"] {
    if {[string match "set_layer_rc *" $line] || [string match "set_wire_rc *" $line]} { eval $line }
}
close $f
set_propagated_clock [all_clocks]
estimate_parasitics -placement
puts "CORNER $corner"
report_worst_slack -max
report_worst_slack -min
report_tns
report_checks -path_delay max -group_path_count 1 -digits 2 -fields {fanout}
