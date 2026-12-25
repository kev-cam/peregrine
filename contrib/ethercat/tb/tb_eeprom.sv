// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// An I2C EEPROM as the controller's SII sees it: one or two address bytes,
// sequential read, byte or word write, and no answer while it is writing.
`timescale 1ns/1fs
module tb_eeprom #(
    parameter bit  TWO_BYTE = 0,
    parameter int  BYTES = 2048,
    parameter real TWR_NS = 20000.0     // a real part takes 5 ms
) (
    input  logic scl,
    input  logic sda,                   // the line's level
    output logic sda_oe                 // 1: this device pulls it low
);
    import "DPI-C" function int  ee_init_byte(input int addr);
    import "DPI-C" function void ee_store(input int addr, input int data);
    logic [7:0] mem [BYTES];
    typedef enum {S_IDLE, S_DEV, S_AH, S_AL, S_WR, S_RD} st_t;
    st_t st;
    int bitn;
    logic [7:0] sr, ob;
    logic rw, nak, wrote, scl_q, sda_q;
    int addr;
    realtime busy_until;
    initial begin
        for (int i = 0; i < BYTES; i++) mem[i] = 8'(ee_init_byte(i));
        st = S_IDLE; sda_oe = 0; bitn = 0; busy_until = 0; wrote = 0; addr = 0; nak = 0; rw = 0;
        scl_q = 1; sda_q = 1; sr = 0; ob = 0;
    end
    always @(scl or sda) begin
        if (scl && scl_q && sda_q && !sda) begin                    // start
            st = S_DEV; bitn = -1; sda_oe = 0; nak = 0;      // SCL falls once before the first bit
`ifdef EE_DEBUG
            $display("%t ee start", $realtime);
`endif
        end else if (scl && scl_q && !sda_q && sda) begin           // stop
            if (st == S_WR && wrote) busy_until = $realtime + TWR_NS;
`ifdef EE_DEBUG
            $display("%t ee stop", $realtime);
`endif
            st = S_IDLE; sda_oe = 0; wrote = 0;
        end else if (scl && !scl_q && st != S_IDLE) begin           // SCL rises: a bit is there
            if (bitn < 8) sr = {sr[6:0], sda};
            else if (st == S_RD) nak = sda;                         // the master's answer to a byte read
        end else if (!scl && scl_q && st != S_IDLE) begin           // SCL falls: the next may be put out
            bitn++;
            if (bitn == 8) begin
`ifdef EE_DEBUG
                $display("%t ee byte %02x st=%0d addr=%0d", $realtime, sr, st, addr);
`endif
                if (st == S_RD) sda_oe = 0;                         // let the master answer
                else if (st == S_DEV && (sr[7:4] != 4'b1010 || $realtime < busy_until)) begin
                    st = S_IDLE; sda_oe = 0;                        // not for this device, or it is writing
                end else sda_oe = 1;
            end else if (bitn == 9) begin
                bitn = 0; sda_oe = 0;
                case (st)
                    S_DEV: begin
                        rw = sr[0];
                        if (!TWO_BYTE) addr = (addr & 'hFF) | (int'(sr[3:1]) << 8);
                        st = rw ? S_RD : (TWO_BYTE ? S_AH : S_AL);
                    end
                    S_AH: begin addr = (addr & 'hFF) | (int'(sr) << 8); st = S_AL; end
                    S_AL: begin addr = (addr & ~'hFF) | int'(sr); st = S_WR; end
                    S_WR: begin
                        mem[addr % BYTES] = sr; ee_store(addr % BYTES, int'(sr)); addr++; wrote = 1;
                    end
                    S_RD: if (nak) st = S_IDLE; else addr++;
                    default: ;
                endcase
                if (st == S_RD) begin ob = mem[addr % BYTES]; sda_oe = ~ob[7]; end
            end else if (st == S_RD) sda_oe = ~ob[7 - bitn];
        end
        scl_q = scl; sda_q = sda;
    end
endmodule
