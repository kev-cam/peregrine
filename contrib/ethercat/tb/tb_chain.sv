// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// Two dies in a row, joined die to die: the master's PHY at die A's port 0,
// the link between A's port 1 and B's port 0, and a PHY at B's port 1 for
// whatever comes after.  Each die has a clock of its own.
`timescale 1ns/1fs
module tb_chain;
    parameter int RETRAIN_LOG2 = 10;                               // a burst every 41 us here

    import "DPI-C" function int  tb_cfg(input int what);
    import "DPI-C" function real die_period(input int die);
    import "DPI-C" function int  die_reset(input int die);
    import "DPI-C" function int  pdi_poll_die(input int die, output int we, output int addr, output int wdata);
    import "DPI-C" function void pdi_done(input int rdata, input int err);
    import "DPI-C" function void tb_status_die(input int die, input int al_status, input int flags, input int sm_evt);
    import "DPI-C" function void tb_link(input int die, input int up, input int state, input int burst,
                                         input int tx_en, input int rx_dv, input int busy, input int soon);

    logic [1:0] clk;
    logic       rst_a, rst_b;
    wire  [1:0] rst_n = {rst_b, rst_a};
    initial begin
        clk = 0; rst_a = 0; rst_b = 0;
        fork
            forever #(die_period(0) / 2.0) clk[0] = ~clk[0];
            begin #7.3; forever #(die_period(1) / 2.0) clk[1] = ~clk[1]; end
        join
    end
    always @(posedge clk[0]) rst_a <= (die_reset(0) == 0) && ($realtime > 300.0);
    always @(posedge clk[1]) rst_b <= (die_reset(1) == 0) && ($realtime > 300.0);

    wire pair_p, pair_n;

    for (genvar d = 0; d < 2; d++) begin : g_die
        localparam int LP = (d == 0) ? 1 : 0;                      // the port with the link
        localparam int PP = (d == 0) ? 0 : 1;                      // the port with a PHY
        logic [1:0]  rx_clk, rx_dv, rx_er, tx_en, link;
        logic [7:0]  rxd, txd;
        logic        scl, sda_esc, sda_ee, frame_soon;
        wire         sda = ~(sda_esc | sda_ee);
        logic        pdi_cs = 0, pdi_we = 0, pdi_ack, pdi_err, pdi_irq, al_op, wd_pd_ok;
        logic [15:0] pdi_addr = 0, al_status;
        logic [7:0]  pdi_wdata = 0, pdi_rdata;
        logic [3:0]  sm_wr_evt;
        logic [15:0] app_out_len, app_in_len;
        logic [7:0]  tx_data, rx_data;
        logic        m_rx_clk, m_lock, m_train_req, m_train_busy, l_burst;
        logic [2:0]  l_state;

        tb_phy #(.PORT(d)) u_phy (
            .clk(clk[d]), .rx_clk(rx_clk[PP]), .rx_dv(rx_dv[PP]), .rx_er(rx_er[PP]), .rxd(rxd[4*PP +: 4]),
            .tx_en(tx_en[PP]), .txd(txd[4*PP +: 4]), .link(link[PP]));

        d2d_link #(.RETRAIN_LOG2(RETRAIN_LOG2)) u_link (
            .clk(clk[d]), .rst_n(rst_n[d]),
            .tx_en(tx_en[LP]), .tx_er(1'b0), .txd(txd[4*LP +: 4]),
            .rx_clk_o(rx_clk[LP]), .rx_dv(rx_dv[LP]), .rx_er(rx_er[LP]), .rxd(rxd[4*LP +: 4]),
            .link(link[LP]), .frame_soon(frame_soon),
            .tx_data(tx_data), .rx_data(rx_data), .rx_clk(m_rx_clk), .lock(m_lock),
            .train_req(m_train_req), .train_busy(m_train_busy), .state(l_state), .burst(l_burst));

        d2d_serdes u_serdes (
            .ref_clk(clk[d]), .rst_n(rst_n[d]), .tx_data(tx_data), .rx_data(rx_data), .rx_clk(m_rx_clk),
            .lock(m_lock), .train_req(m_train_req), .train_busy(m_train_busy), .pad_p(pair_p), .pad_n(pair_n));

        tb_eeprom u_ee (.scl(scl), .sda(sda), .sda_oe(sda_ee));

        esc_top #(.NP(2), .SII_DIV(2), .OP_WAIT(14)) u_esc (
            .clk(clk[d]), .rst_n(rst_n[d]),
            .rx_clk(rx_clk), .rx_dv(rx_dv), .rx_er(rx_er), .rxd(rxd), .tx_en(tx_en), .txd(txd), .link(link),
            .frame_soon(frame_soon),
            .ee_size(1'b0), .ee_scl(scl), .ee_sda_oe(sda_esc), .ee_sda_i(sda),
            .pdi_cs(pdi_cs), .pdi_we(pdi_we), .pdi_addr(pdi_addr), .pdi_wdata(pdi_wdata),
            .pdi_ack(pdi_ack), .pdi_rdata(pdi_rdata), .pdi_err(pdi_err), .pdi_irq(pdi_irq),
            .app_out_len(app_out_len), .app_in_len(app_in_len),
            .al_status(al_status), .al_op(al_op), .sm_wr_evt(sm_wr_evt), .wd_pd_ok(wd_pd_ok));

        int we_i, addr_i, wdata_i;
        always @(posedge clk[d]) begin
            app_out_len <= 16'(tb_cfg(0)); app_in_len <= 16'(tb_cfg(1));
            tb_status_die(d, int'(al_status), {28'd0, frame_soon, wd_pd_ok, al_op, pdi_irq}, int'(sm_wr_evt));
            tb_link(d, int'(link[LP]), int'(l_state), int'(l_burst), int'(tx_en[LP]), int'(rx_dv[LP]), int'(m_train_busy),
                    int'(frame_soon));
            if (!rst_n[d]) pdi_cs <= 0;
            else if (pdi_cs) begin
                if (pdi_ack) begin pdi_done(int'(pdi_rdata), int'(pdi_err)); pdi_cs <= 0; end
            end else if (!pdi_ack && pdi_poll_die(d, we_i, addr_i, wdata_i) != 0) begin
                pdi_cs <= 1; pdi_we <= we_i[0]; pdi_addr <= addr_i[15:0]; pdi_wdata <= wdata_i[7:0];
            end
        end
    end
endmodule
