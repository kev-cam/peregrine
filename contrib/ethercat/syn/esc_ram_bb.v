// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// The process memory as a black box for synthesis: one of the PDK's two-port
// SRAMs stands here in a chip (see esc_ram.v for the pins' meaning).
(* blackbox *)
module esc_ram #(parameter AW = 10) (
    input  wire          clk,
    input  wire          a_en,
    input  wire          a_we,
    input  wire [AW-1:0] a_addr,
    input  wire [7:0]    a_din,
    input  wire [7:0]    a_bm,
    output wire [7:0]    a_dout,
    input  wire          b_en,
    input  wire          b_we,
    input  wire [AW-1:0] b_addr,
    input  wire [7:0]    b_din,
    output wire [7:0]    b_dout
);
endmodule
