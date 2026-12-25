// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// One controller with what stands round it in simulation: a PHY model at each
// port, the EEPROM, and the application's bus driven by the harness.
`timescale 1ns/1fs
module tb_esc;
    parameter int NP = 2;
    parameter int NF = 4;
    parameter int NS = 4;
    parameter int RAM_AW = 10;
    parameter int HW_ESM = 1;
    parameter int WQ = 8;
    parameter bit EE_TWO_BYTE = 0;

    import "DPI-C" function int  tb_cfg(input int what);          // 0: output bytes, 1: input bytes
    import "DPI-C" function int  pdi_poll(output int we, output int addr, output int wdata);
    import "DPI-C" function void pdi_done(input int rdata, input int err);
    import "DPI-C" function void tb_status(input int al_status, input int flags, input int sm_evt);

    logic clk = 0, rst_n = 0;
    always #20 clk = ~clk;
    initial #333 rst_n = 1;

    logic [NP-1:0]   rx_clk, rx_dv, rx_er, tx_en, link;
    logic [4*NP-1:0] rxd, txd;
    logic            scl, sda_esc, sda_ee, frame_soon;
    wire             sda = ~(sda_esc | sda_ee);
    logic            pdi_cs = 0, pdi_we = 0, pdi_ack, pdi_err, pdi_irq, al_op, wd_pd_ok;
    logic [15:0]     pdi_addr = 0, al_status;
    logic [7:0]      pdi_wdata = 0, pdi_rdata;
    logic [NS-1:0]   sm_wr_evt;
    logic [15:0]     app_out_len, app_in_len;

    for (genvar p = 0; p < NP; p++) begin : g_phy
        tb_phy #(.PORT(p)) u_phy (
            .clk(clk), .rx_clk(rx_clk[p]), .rx_dv(rx_dv[p]), .rx_er(rx_er[p]), .rxd(rxd[4*p +: 4]),
            .tx_en(tx_en[p]), .txd(txd[4*p +: 4]), .link(link[p]));
    end

    tb_eeprom #(.TWO_BYTE(EE_TWO_BYTE)) u_ee (.scl(scl), .sda(sda), .sda_oe(sda_ee));

    esc_top #(.NP(NP), .NF(NF), .NS(NS), .RAM_AW(RAM_AW), .SII_DIV(2), .HW_ESM(HW_ESM), .OP_WAIT(14), .WQ(WQ)) dut (
        .clk(clk), .rst_n(rst_n),
        .rx_clk(rx_clk), .rx_dv(rx_dv), .rx_er(rx_er), .rxd(rxd), .tx_en(tx_en), .txd(txd), .link(link),
        .frame_soon(frame_soon),
        .ee_size(EE_TWO_BYTE), .ee_scl(scl), .ee_sda_oe(sda_esc), .ee_sda_i(sda),
        .pdi_cs(pdi_cs), .pdi_we(pdi_we), .pdi_addr(pdi_addr), .pdi_wdata(pdi_wdata),
        .pdi_ack(pdi_ack), .pdi_rdata(pdi_rdata), .pdi_err(pdi_err), .pdi_irq(pdi_irq),
        .app_out_len(app_out_len), .app_in_len(app_in_len),
        .al_status(al_status), .al_op(al_op), .sm_wr_evt(sm_wr_evt), .wd_pd_ok(wd_pd_ok)
    );

    // the application's bus, one access at a time
    int we_i, addr_i, wdata_i;
    always @(posedge clk) begin
        app_out_len <= 16'(tb_cfg(0)); app_in_len <= 16'(tb_cfg(1));
        tb_status(int'(al_status), {28'd0, frame_soon, wd_pd_ok, al_op, pdi_irq}, int'(sm_wr_evt));
        if (!rst_n) begin pdi_cs <= 0; end
        else if (pdi_cs) begin
            if (pdi_ack) begin pdi_done(int'(pdi_rdata), int'(pdi_err)); pdi_cs <= 0; end
        end else if (!pdi_ack && pdi_poll(we_i, addr_i, wdata_i) != 0) begin
            pdi_cs <= 1; pdi_we <= we_i[0]; pdi_addr <= addr_i[15:0]; pdi_wdata <= wdata_i[7:0];
        end
    end
endmodule
