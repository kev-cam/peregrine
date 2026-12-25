// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// What stands at a port in simulation: it clocks nibbles from the harness
// into the controller's receiver on a clock of its own, and gives the
// harness every nibble the controller's transmitter sends.
`timescale 1ns/1fs
module tb_phy #(
    parameter int PORT = 0
) (
    input  logic       clk,
    output logic       rx_clk,
    output logic       rx_dv,
    output logic       rx_er,
    output logic [3:0] rxd,
    input  logic       tx_en,
    input  logic [3:0] txd,
    output logic       link
);
    import "DPI-C" function int  phy_rx_next(input int port);     // {link, er, dv, d[3:0]}
    import "DPI-C" function real phy_period(input int port);      // ns
    import "DPI-C" function void phy_tx(input int port, input int en, input int d);
    int v;
    initial begin
        rx_clk = 0; rx_dv = 0; rx_er = 0; rxd = 0; link = 0;
        #(3.7 + PORT * 5.3);                                       // no fixed phase to clk
        forever #(phy_period(PORT) / 2.0) rx_clk = ~rx_clk;
    end
    always @(negedge rx_clk) begin
        v = phy_rx_next(PORT);
        rxd <= v[3:0]; rx_dv <= v[4]; rx_er <= v[5]; link <= v[6];
    end
    always @(posedge clk) phy_tx(PORT, int'(tx_en), int'(txd));
endmodule
