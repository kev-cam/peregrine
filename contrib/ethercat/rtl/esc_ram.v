// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// The process memory: two ports, each reading or writing one byte a cycle,
// data out the cycle after.  Port A is the master's, and writes under a mask
// of bits (an FMMU maps bits); port B is the application's.
// A model for simulation and for synthesis to flip-flops at small sizes; for a
// product it is one of the PDK's two-port SRAMs behind the same pins.
`default_nettype none
module esc_ram #(
    parameter AW = 10
) (
    input  wire          clk,
    input  wire          a_en,
    input  wire          a_we,
    input  wire [AW-1:0] a_addr,
    input  wire [7:0]    a_din,
    input  wire [7:0]    a_bm,          // the bits a write changes
    output reg  [7:0]    a_dout,
    input  wire          b_en,
    input  wire          b_we,
    input  wire [AW-1:0] b_addr,
    input  wire [7:0]    b_din,
    output reg  [7:0]    b_dout
);
    reg [7:0] mem [0:(1<<AW)-1];
`ifndef SYNTHESIS
    integer i;
    initial for (i = 0; i < (1<<AW); i = i + 1) mem[i] = 8'h00;
`endif
    always @(posedge clk) begin
        if (a_en) begin
            if (a_we) mem[a_addr] <= (mem[a_addr] & ~a_bm) | (a_din & a_bm);
            else a_dout <= mem[a_addr];
        end
    end
    always @(posedge clk) begin
        if (b_en) begin
            if (b_we) mem[b_addr] <= b_din;
            else b_dout <= mem[b_addr];
        end
    end
endmodule
`default_nettype wire
