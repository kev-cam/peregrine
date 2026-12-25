// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// A die of the row: the controller with a die-to-die link at each of its two
// ports, and the two SERDES macros.  Port 0 is towards the master, port 1
// away from it.  What is not here: the process memory's SRAM (inside
// esc_top as a model), the pads, the clock's source.
`default_nettype none
module esc_d2d_die #(
    parameter NF = 4,
    parameter NS = 4,
    parameter RAM_AW = 10,
    parameter SII_DIV = 62,
    parameter RETRAIN_LOG2 = 20
) (
    input  wire        clk,             // 25 MHz: the controller's clock and both macros' reference
    input  wire        rst_n,
    inout  wire        p0_pad_p,        // the pair towards the master
    inout  wire        p0_pad_n,
    inout  wire        p1_pad_p,        // the pair away from it
    inout  wire        p1_pad_n,
    input  wire        ee_size,
    output wire        ee_scl,
    output wire        ee_sda_oe,
    input  wire        ee_sda_i,
    input  wire        pdi_cs,
    input  wire        pdi_we,
    input  wire [15:0] pdi_addr,
    input  wire [7:0]  pdi_wdata,
    output wire        pdi_ack,
    output wire [7:0]  pdi_rdata,
    output wire        pdi_err,
    output wire        pdi_irq,
    input  wire [15:0] app_out_len,
    input  wire [15:0] app_in_len,
    output wire [15:0] al_status,
    output wire        al_op,
    output wire [NS-1:0] sm_wr_evt,
    output wire        wd_pd_ok,
    output wire [1:0]  link_up
);
    wire [1:0] rx_clk, rx_dv, rx_er, tx_en, link;
    wire [7:0] rxd, txd;
    wire       frame_soon;
    assign link_up = link;

    esc_top #(.NP(2), .NF(NF), .NS(NS), .RAM_AW(RAM_AW), .SII_DIV(SII_DIV)) u_esc (
        .clk(clk), .rst_n(rst_n),
        .rx_clk(rx_clk), .rx_dv(rx_dv), .rx_er(rx_er), .rxd(rxd), .tx_en(tx_en), .txd(txd), .link(link),
        .frame_soon(frame_soon),
        .ee_size(ee_size), .ee_scl(ee_scl), .ee_sda_oe(ee_sda_oe), .ee_sda_i(ee_sda_i),
        .pdi_cs(pdi_cs), .pdi_we(pdi_we), .pdi_addr(pdi_addr), .pdi_wdata(pdi_wdata),
        .pdi_ack(pdi_ack), .pdi_rdata(pdi_rdata), .pdi_err(pdi_err), .pdi_irq(pdi_irq),
        .app_out_len(app_out_len), .app_in_len(app_in_len),
        .al_status(al_status), .al_op(al_op), .sm_wr_evt(sm_wr_evt), .wd_pd_ok(wd_pd_ok)
    );

    genvar p;
    generate
        for (p = 0; p < 2; p = p + 1) begin : g_port
            wire [7:0] tx_data, rx_data;
            wire       m_rx_clk, m_lock, m_train_req, m_train_busy;
            d2d_link #(.RETRAIN_LOG2(RETRAIN_LOG2)) u_link (
                .clk(clk), .rst_n(rst_n),
                .tx_en(tx_en[p]), .tx_er(1'b0), .txd(txd[4*p +: 4]),
                .rx_clk_o(rx_clk[p]), .rx_dv(rx_dv[p]), .rx_er(rx_er[p]), .rxd(rxd[4*p +: 4]),
                .link(link[p]), .frame_soon(frame_soon),
                .tx_data(tx_data), .rx_data(rx_data), .rx_clk(m_rx_clk), .lock(m_lock),
                .train_req(m_train_req), .train_busy(m_train_busy), .state(), .burst()
            );
            if (p == 0) begin : g_m0
                d2d_serdes u_serdes (
                    .ref_clk(clk), .rst_n(rst_n), .tx_data(tx_data), .rx_data(rx_data), .rx_clk(m_rx_clk),
                    .lock(m_lock), .train_req(m_train_req), .train_busy(m_train_busy),
                    .pad_p(p0_pad_p), .pad_n(p0_pad_n));
            end else begin : g_m1
                d2d_serdes u_serdes (
                    .ref_clk(clk), .rst_n(rst_n), .tx_data(tx_data), .rx_data(rx_data), .rx_clk(m_rx_clk),
                    .lock(m_lock), .train_req(m_train_req), .train_busy(m_train_busy),
                    .pad_p(p1_pad_p), .pad_n(p1_pad_n));
            end
        end
    endgenerate
endmodule
`default_nettype wire
