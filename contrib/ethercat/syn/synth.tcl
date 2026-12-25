# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
#
# Synthesis on the IHP SG13G2 standard cells: TOP=esc_top|d2d_link|esc_d2d_die yosys -c syn/synth.tcl
# from this directory.  esc_top: the controller, its process memory a black box.  d2d_link: one
# link adapter.  esc_d2d_die: a die's logic, the two SERDES macros black boxes.  With PNR set the
# die is made for place and route: the memory as the PDK's two SRAMs, constants from tie cells,
# gates chosen for 25 MHz.
yosys -import
set top $::env(TOP)
set pnr [info exists ::env(PNR)]
set pdk $::env(PDK_ROOT)/ihp-sg13g2/libs.ref
set lib $pdk/sg13g2_stdcell/lib/sg13g2_stdcell_typ_1p20V_25C.lib
set esc {rtl/esc_top.v rtl/esc_regs.v rtl/esc_pu.v rtl/esc_sm.v rtl/esc_rx.v rtl/esc_tx.v rtl/esc_sii.v rtl/esc_al.v}
set out [expr {$pnr ? "build/pnr/die" : "build/syn/$top"}]

if {$top eq "d2d_link"} {
    read_verilog -DSYNTHESIS -Irtl rtl/d2d_link.v
} elseif {$top eq "esc_top"} {
    read_verilog -DSYNTHESIS -Irtl {*}$esc syn/esc_ram_bb.v
} else {
    read_liberty -lib build/d2d/macro/d2d_serdes.lib
    if {$pnr} {
        read_liberty -lib $pdk/sg13g2_sram/lib/RM_IHPSG13_2P_512x8_c2_bm_bist_typ_1p20V_25C.lib
        read_verilog -DSYNTHESIS -Irtl rtl/esc_d2d_die.v rtl/d2d_link.v {*}$esc rtl/sg13g2/esc_ram.v
    } else {
        read_verilog -DSYNTHESIS -Irtl rtl/esc_d2d_die.v rtl/d2d_link.v {*}$esc syn/esc_ram_bb.v
    }
}
hierarchy -check -top $top
synth -top $top -flatten
dfflibmap -liberty $lib
if {$pnr} {
    abc -D 40000 -liberty $lib
    hilomap -hicell sg13g2_tiehi L_HI -locell sg13g2_tielo L_LO
} else {
    abc -liberty $lib
}
opt_clean -purge
tee -o $out.stat stat -liberty $lib
if {$pnr} {
    write_verilog -noattr -noexpr -nohex -nodec $out.v
} else {
    # the timing tool's reader takes no parameters on an instance
    setparam -unset AW t:esc_ram
    write_verilog -noattr $out.syn.v
}
