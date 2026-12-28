# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
#
# EtherCAT slave controller with a die-to-die link.
#   make                    the simulators (Verilator) and the SERDES macro's views (pgrin)
#   make test               the tests
#   make build/soem_test    SOEM as the master of the model; SOEM_DIR says where a checkout is
#   make synth | sta | pnr  on IHP SG13G2: yosys, OpenSTA, OpenROAD; PDK_ROOT says where the PDK is
PGRIN     ?= ../../pgrin
VERILATOR ?= $(shell command -v verilator 2>/dev/null || echo /usr/local/src/verilator/bin/verilator)
PDK_ROOT  ?= /usr/local/src/IHP-Open-PDK
export PDK_ROOT
SRAM_V    := $(PDK_ROOT)/ihp-sg13g2/libs.ref/sg13g2_sram/verilog

RTL  := $(wildcard rtl/*.v)
CORE := $(filter-out rtl/esc_d2d_die.v,$(RTL))
TB   := tb/tb_esc.sv tb/tb_phy.sv tb/tb_eeprom.sv
HARNESS := tb/sim_main.cpp tb/sim_core.cpp tb/sim_core.h
VFLAGS := --cc --exe --build -j 8 --timing -Wno-fatal -Wno-WIDTH -Wno-SYNCASYNCNET -Wno-TIMESCALEMOD -Wno-ZERODLY \
          --x-assign unique --x-initial unique -O2 -Irtl -CFLAGS "-O2 -std=c++20"
# The makefile Verilator writes is run with GNU make.
VERILATE := MAKE=/usr/bin/make MAKEFLAGS= $(VERILATOR) $(VFLAGS)
CPP := $(abspath tb/sim_main.cpp) $(abspath tb/sim_core.cpp) -CFLAGS -I$(abspath tb)

all: build/esc_sim build/chain_sim build/esc_sim_noesm build/esc_sim_wq2

# ---------------------------------------------------------------- the macro
# One end of the link as pgrin writes it: 200 Mb/s, words of eight on a 25 MHz
# reference, both directions on one pair, one inductor of 180 um as a stand-in.
# The driver's edge is the one its circuit has (pgrin twin build/d2d drv), not a
# tenth of the symbol.
MACRO := build/d2d/macro
VIEWS := $(MACRO)/d2d_serdes.sv
$(MACRO)/d2d_serdes.sv: $(wildcard ../../peregrine/*.py) $(wildcard ../../peregrine/emit/*.py)
	mkdir -p build
	$(PGRIN) gen --name d2d --process sg13g2 --rate 200M --length 2m --word 8 --ser tree --des tree --bidir \
	    --t-edge 50p --output build/d2d > build/d2d.log
	$(PGRIN) macro build/d2d --inductor 180 >> build/d2d.log
views: $(VIEWS)

# ------------------------------------------------------------- simulation
build/esc_sim: $(CORE) $(TB) $(HARNESS)
	mkdir -p build/obj
	$(VERILATE) --Mdir build/obj --top-module tb_esc -o ../esc_sim $(TB) $(CORE) $(CPP)

# The controller with the AL registers left to a processor on the application bus (HW_ESM = 0).
build/esc_sim_noesm: $(CORE) $(TB) $(HARNESS)
	mkdir -p build/obj_noesm
	$(VERILATE) -GHW_ESM=0 --Mdir build/obj_noesm --top-module tb_esc -o ../esc_sim_noesm $(TB) $(CORE) $(CPP)

# With two places in the queue of the master's writes and not eight, so that the
# tests can fill it (sim/test_fmmu.py).
build/esc_sim_wq2: $(CORE) $(TB) $(HARNESS)
	mkdir -p build/obj_wq2
	$(VERILATE) -GWQ=2 --Mdir build/obj_wq2 --top-module tb_esc -o ../esc_sim_wq2 $(TB) $(CORE) $(CPP)

# With the PDK's two-port SRAMs as the process memory (their Verilog models):
#   ESC_SIM=$PWD/build/esc_sim_sram python3 -m unittest discover -s sim
build/esc_sim_sram: $(CORE) rtl/sg13g2/esc_ram.v $(TB) $(HARNESS)
	mkdir -p build/obj_sram
	$(VERILATE) -Wno-lint -Wno-style --Mdir build/obj_sram --top-module tb_esc -o ../esc_sim_sram $(TB) \
	    $(filter-out rtl/esc_ram.v,$(CORE)) rtl/sg13g2/esc_ram.v $(SRAM_V)/RM_IHPSG13_2P_512x8_c2_bm_bist.v \
	    $(SRAM_V)/RM_IHPSG13_2P_core_behavioral_bm_bist_ideal.v $(CPP)

# Two dies joined die to die, with the macro's model.
CHAIN_TB := tb/tb_chain.sv tb/tb_phy.sv tb/tb_eeprom.sv
build/chain_sim: $(CORE) rtl/d2d_code.vh $(CHAIN_TB) $(MACRO)/d2d_serdes.sv $(HARNESS)
	mkdir -p build/obj_chain
	$(VERILATE) --Mdir build/obj_chain --top-module tb_chain -o ../chain_sim $(CHAIN_TB) $(MACRO)/d2d_serdes.sv \
	    $(CORE) $(abspath tb/sim_main.cpp) $(abspath tb/sim_core.cpp) -CFLAGS "-I$(abspath tb) -DTB_CHAIN"

# SOEM (github.com/OpenEtherCATsociety/SOEM, v1.4.0) as the master of the one-controller model.  SOEM
# is not part of this repository.
SOEM_DIR ?= $(HOME)/SOEM
SOEM_INC := -I$(SOEM_DIR)/soem -I$(SOEM_DIR)/osal -I$(SOEM_DIR)/osal/linux -I$(SOEM_DIR)/oshw/linux
SOEM_NIC := -Dsocket=sim_socket -Dsetsockopt=sim_setsockopt -Dioctl=sim_ioctl -Dbind=sim_bind \
            -Dsend=sim_send -Drecv=sim_recv -Dclose=sim_close
SOEM_OS  := -Dnanosleep=sim_nanosleep -Dclock_gettime=sim_clock_gettime
SOEM_OBJS := $(notdir $(patsubst %.c,%.o,$(wildcard $(SOEM_DIR)/soem/*.c))) nicdrv.o oshw.o osal.o soem_test.o

build/soem_test: $(CORE) $(TB) soem/sim_os.cpp soem/soem_test.c tb/sim_core.cpp tb/sim_core.h
	mkdir -p build/soem build/obj_soem
	for f in $(SOEM_DIR)/soem/*.c; do gcc -O2 -w -c $(SOEM_INC) $$f -o build/soem/$$(basename $$f .c).o || exit 1; done
	gcc -O2 -w -c $(SOEM_INC) $(SOEM_NIC) $(SOEM_DIR)/oshw/linux/nicdrv.c -o build/soem/nicdrv.o
	gcc -O2 -w -c $(SOEM_INC) $(SOEM_DIR)/oshw/linux/oshw.c -o build/soem/oshw.o
	gcc -O2 -w -c $(SOEM_INC) $(SOEM_OS) $(SOEM_DIR)/osal/linux/osal.c -o build/soem/osal.o
	gcc -O2 -Wall -c $(SOEM_INC) soem/soem_test.c -o build/soem/soem_test.o
	$(VERILATE) --Mdir build/obj_soem --top-module tb_esc -o ../soem_test $(TB) $(CORE) \
	    $(abspath soem/sim_os.cpp) $(abspath tb/sim_core.cpp) $(addprefix $(CURDIR)/build/soem/,$(SOEM_OBJS)) \
	    -CFLAGS -I$(abspath tb) -LDFLAGS -lpthread

test: all
	python3 -m unittest discover -s sim

# ------------------------------------------------- synthesis, timing, layout
synth: $(VIEWS)
	mkdir -p build/syn
	TOP=esc_top yosys -q -l build/syn/esc_top.log -c syn/synth.tcl
	TOP=d2d_link yosys -q -l build/syn/d2d_link.log -c syn/synth.tcl
	TOP=esc_d2d_die yosys -q -l build/syn/esc_d2d_die.log -c syn/synth.tcl
	grep -h "cells$$\|dfrbpq\|Chip area" build/syn/*.stat

sta: synth
	STA_LIB=sg13g2_stdcell_typ_1p20V_25C.lib sta -no_init -exit syn/sta.tcl | grep "worst slack"
	STA_LIB=sg13g2_stdcell_slow_1p08V_125C.lib sta -no_init -exit syn/sta.tcl | grep "worst slack"

# A die placed and routed (some minutes), then read back: nothing may be over the macros' inductors.
DROUTE_ITERS ?= 64
pnr: $(VIEWS)
	mkdir -p build/pnr
	TOP=esc_d2d_die PNR=1 yosys -q -l build/pnr/synth.log -c syn/synth.tcl
	cd build/pnr && DROUTE_ITERS=$(DROUTE_ITERS) openroad -exit ../../pnr/die.tcl > die.log 2>&1
	grep "STAGE\|worst slack\|Number of violations\|Design area" build/pnr/die.log | tail -20
	python3 pnr/check_clear.py build/pnr/die.def

# The routed die timed afresh, at the typical corner and the slow one: the cells as placed and
# buffered at the typical one, the wires estimated from where the cells are.
corner:
	cd build/pnr && CORNER=typ_1p20V_25C openroad -exit ../../pnr/corner.tcl | grep "^CORNER\|worst slack\|^Path Group\|slack ("
	cd build/pnr && CORNER=slow_1p08V_125C openroad -exit ../../pnr/corner.tcl | grep "^CORNER\|worst slack\|^Path Group\|slack ("

clean:
	rm -rf build

.PHONY: all views test synth sta pnr corner clean
