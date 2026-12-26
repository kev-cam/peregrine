# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
#
# AXI4 between two dies: PULP's serial link on its own wires, and the same layers on the
# Smart SERDES pair.
#   make             PULP's serial link fetched (git, bender), the macro's views (pgrin), and the
#                    test bench built for both links (Verilator)
#   make test        the tests: the same traffic through both, every beat compared
#   make their-tb    PULP's own test bench, with its random manager and subordinate, on both
#                    (a quarter of an hour: Verilator asks z3 at every one of their randomisations)
#   make synth       both on IHP SG13G2: yosys with the slang front end; make sta: OpenSTA on that;
#                    make place: OpenROAD places and buffers both and times them
# Needs bender and, for their-tb, z3 on PATH; for synth, YOSYS_SLANG says where slang.so is.
PGRIN     ?= ../../pgrin
VERILATOR ?= $(shell command -v verilator 2>/dev/null || echo /usr/local/src/verilator/bin/verilator)
BENDER    ?= bender
PDK_ROOT  ?= /usr/local/src/IHP-Open-PDK
YOSYS_SLANG ?= slang
export PDK_ROOT

# PULP's serial link: what is fetched, and where
SLINK_URL := https://github.com/pulp-platform/serial_link.git
SLINK_REV := 521908b92919ac143cbc489623d2300f17589c52
SLINK     := build/serial_link
MACRO     := build/d2d/macro
OURS      := $(MACRO)/d2d_serdes.sv rtl/d2d_pkt.v rtl/axi_d2d.sv
TB        := tb/axi_traffic.sv tb/tb_axi_link.sv
INC       := +incdir+$(SLINK)/src/regs +incdir+../ethercat/rtl
VFLAGS    := --binary --timing -j 8 -Wno-fatal -Wno-lint -Wno-style -Wno-TIMESCALEMOD
# The makefile Verilator writes is run with GNU make.
VERILATE  := MAKE=/usr/bin/make MAKEFLAGS= $(VERILATOR) $(VFLAGS)

all: build/tb_pkt build/tb_pulp build/tb_d2d

$(SLINK)/Bender.yml:
	mkdir -p build
	git clone -q $(SLINK_URL) $(SLINK)
	git -C $(SLINK) checkout -q $(SLINK_REV)
build/rtl.f: $(SLINK)/Bender.yml
	cd $(SLINK) && $(BENDER) checkout
	cd $(SLINK) && $(BENDER) script verilator -t simulation > ../rtl.f
fetch: build/rtl.f

# One end of the pair as pgrin writes it: 4 Gb/s, both directions at once, words of 32 on a
# 125 MHz reference, one inductor of 180 um as a stand-in.
$(MACRO)/d2d_serdes.sv: $(wildcard ../../peregrine/*.py) $(wildcard ../../peregrine/emit/*.py)
	mkdir -p build
	$(PGRIN) gen --name d2d --process sg13g2 --rate 4G --length 2m --word 32 --ser tree --des tree --bidir \
	    --output build/d2d > build/d2d.log
	$(PGRIN) macro build/d2d --inductor 180 >> build/d2d.log
views: $(MACRO)/d2d_serdes.sv

# ------------------------------------------------------------- simulation
# the packet layer by itself, two of them back to back
build/tb_pkt: rtl/d2d_pkt.v tb/tb_pkt.sv
	mkdir -p build
	$(VERILATE) --top-module tb_pkt -I../ethercat/rtl rtl/d2d_pkt.v tb/tb_pkt.sv --Mdir build/obj_pkt -o ../tb_pkt > build/tb_pkt.log 2>&1
build/tb_pulp: build/rtl.f $(TB)
	$(VERILATE) --top-module tb_axi_link -f build/rtl.f $(INC) $(TB) --Mdir build/obj_pulp -o ../tb_pulp > build/tb_pulp.log 2>&1
build/tb_d2d: build/rtl.f $(OURS) $(TB)
	$(VERILATE) --top-module tb_axi_link +define+D2D -f build/rtl.f $(INC) $(OURS) $(TB) --Mdir build/obj_d2d -o ../tb_d2d \
	    > build/tb_d2d.log 2>&1

test: all
	python3 -m unittest discover -s test

# PULP's own test bench: on their link as it is, and on the pair (tools/their_tb.py says what is changed)
build/their_pulp.sv: build/rtl.f tools/their_tb.py
	python3 tools/their_tb.py $(SLINK)/test/tb_axi_slink.sv $@
build/their_d2d.sv: build/rtl.f tools/their_tb.py
	python3 tools/their_tb.py $(SLINK)/test/tb_axi_slink.sv $@ --d2d
build/their_pulp: build/their_pulp.sv
	$(VERILATE) --top-module tb_axi_slink -f build/rtl.f $(INC) $< --Mdir build/obj_their_pulp -o ../their_pulp > $@.log 2>&1
build/their_d2d: build/their_d2d.sv $(OURS)
	$(VERILATE) --top-module tb_axi_slink -f build/rtl.f $(INC) $(OURS) $< --Mdir build/obj_their_d2d -o ../their_d2d > $@.log 2>&1
THEIR_N ?= 5
# Their test bench ends with $stop, which Verilator reports as an error: what counts is that
# it got there and that nothing was reported before (tools/their_run.py).
their-tb: build/their_pulp build/their_d2d
	python3 tools/their_run.py build/their_pulp $(THEIR_N)
	python3 tools/their_run.py build/their_d2d $(THEIR_N)

# ------------------------------------------------------------- synthesis
synth: build/rtl.f $(MACRO)/d2d_serdes.sv
	mkdir -p build/syn
	cd $(SLINK) && $(BENDER) script flist-plus -t rtl -t synthesis > ../syn.f
	TOP=top_pulp yosys -m $(YOSYS_SLANG) -q -l build/syn/top_pulp.log -c syn/synth.tcl
	TOP=top_d2d yosys -m $(YOSYS_SLANG) -q -l build/syn/top_d2d.log -c syn/synth.tcl
	grep -h "cells$$\|dfrbpq\|Chip area" build/syn/*.stat
sta: synth
	python3 syn/sta.py
# placed and buffered by OpenROAD, then timed: some minutes
place: synth
	python3 syn/place.py

clean:
	rm -rf build

.PHONY: all fetch views test their-tb synth sta place clean
