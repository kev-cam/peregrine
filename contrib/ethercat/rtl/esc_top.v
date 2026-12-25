// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// EtherCAT slave controller.
//
//   ports      NP of them, each MII-equivalent: 4 data, DV, ER and a clock in,
//              4 data and EN out on clk.  A port's partner is an Ethernet PHY
//              or a die-to-die link that carries the same signals; `link` is
//              the PHY's link signal or the die-to-die link's lock.  A port
//              without a link is closed and frames turn round in front of it.
//   frames     go Port 0 -> processing unit -> Port 3 -> Port 1 -> Port 2 ->
//              Port 0, through the ports that are open.
//   memory     registers 0x0000..0x0FFF, process memory from 0x1000.
//   PDI        a byte-wide bus on clk for the logic or processor on this die.
//   no         distributed clocks, SYNC or latch signals, MII management,
//              EtherCAT in UDP.
`default_nettype none
module esc_top #(
    parameter NP = 2,
    parameter NF = 4,
    parameter NS = 4,
    parameter RAM_AW = 10,              // process memory of 2^RAM_AW bytes
    parameter SII_DIV = 62,
    parameter HW_ESM = 1,
    parameter SM_OUT = 0,
    parameter SM_IN = 1,
    parameter OP_WAIT = 25,
    parameter WQ = 8,                   // places in the queue of the master's writes: a power of two
    parameter [7:0]  ESC_TYPE = 8'hC5,
    parameter [7:0]  ESC_REV = 8'h01,
    parameter [15:0] ESC_BUILD = 16'h0001
) (
    input  wire            clk,         // 25 MHz
    input  wire            rst_n,
    // ports
    input  wire [NP-1:0]   rx_clk,
    input  wire [NP-1:0]   rx_dv,
    input  wire [NP-1:0]   rx_er,
    input  wire [4*NP-1:0] rxd,
    output wire [NP-1:0]   tx_en,
    output wire [4*NP-1:0] txd,
    input  wire [NP-1:0]   link,
    output wire            frame_soon,  // a frame has begun to arrive at some port
    // EEPROM
    input  wire            ee_size,
    output wire            ee_scl,
    output wire            ee_sda_oe,
    input  wire            ee_sda_i,
    // PDI
    input  wire            pdi_cs,
    input  wire            pdi_we,
    input  wire [15:0]     pdi_addr,
    input  wire [7:0]      pdi_wdata,
    output reg             pdi_ack,
    output reg  [7:0]      pdi_rdata,
    output reg             pdi_err,     // with pdi_ack: a SyncManager refused the access
    output wire            pdi_irq,
    // application
    input  wire [15:0]     app_out_len,
    input  wire [15:0]     app_in_len,
    output wire [15:0]     al_status,
    output wire            al_op,
    output wire [NS-1:0]   sm_wr_evt,   // one cycle: the master's write to SyncManager n took effect
    output wire            wd_pd_ok
);
    localparam RAM_BYTES = (1 << RAM_AW);
    // ------------------------------------------------------------ registers
    wire [15:0] station_addr, station_alias, al_ctrl, irq_field, al_status_i, al_code_i;
    wire        alias_en, fwd_rule, dlctl_evt, al_ctrl_evt, al_evt_clr, dev_emul, wd_pd_en, wd_pdi_ok;
    wire [2:0]  fifo_lag;
    wire [7:0]  loop_ctl;
    wire [32*NF-1:0] fm_ls;
    wire [16*NF-1:0] fm_len, fm_ps;
    wire [9*NF-1:0]  fm_bits;
    wire [2*NF-1:0]  fm_type;
    wire [NF-1:0]    fm_act;
    wire [16*NS-1:0] sm_start, sm_len;
    wire [8*NS-1:0]  sm_ctrl, sm_status;
    wire [NS-1:0]    sm_act, sm_en_ecat, sm_ev_ecat, sm_ev_pdi, sm_wd_trig;
    wire [NP-1:0]    ev_invalid, ev_rxerr, ev_fwderr, ev_underrun, ev_overflow;
    reg  [NP-1:0]    ev_lostlink;
    reg  [NP-1:0]    closed;
    reg  [NP-1:0]    link_s1, link_s, link_q, ac_closed;
    wire             reg_wok;
    wire             ev_puerr, pu_commit, pu_discard;
    reg              e_commit, e_discard;
    wire [7:0]       reg_rd;
    wire             ee_cmd_rd, ee_cmd_wr, ee_cmd_reload, ee_busy, ee_rd_done, ee_nack, ee_loaded, ee_cksum_err, cfg_load;
    wire [31:0]      ee_addr, ee_rdata;
    wire [15:0]      ee_wdata, cfg_w0, cfg_w1, cfg_w3, cfg_w4;

    // the processing unit's memory port: a read and a write in any cycle
    wire        mr_en, mw_en;
    wire [15:0] mr_addr, mw_addr;
    wire [7:0]  mw_data, mw_mask;
    wire        r_isreg = (mr_addr[15:12] == 4'd0);
    wire        w_isreg = (mw_addr[15:12] == 4'd0);

    // the application's access, as its bus sequencer makes it
    reg         p_go;                   // one cycle: the access is made now
    wire        p_isreg = (pdi_addr[15:12] == 4'd0);
    wire        p_rreq, p_rgnt;
    wire        p_reg_wr = p_go && pdi_we && p_isreg;

    esc_regs #(.NP(NP), .NF(NF), .NS(NS), .RAM_KB((RAM_BYTES + 1023) / 1024), .ESC_TYPE(ESC_TYPE),
               .ESC_REV(ESC_REV), .ESC_BUILD(ESC_BUILD), .HW_ESM(HW_ESM)) u_regs (
        .clk(clk), .rst_n(rst_n),
        .er_addr(mr_addr[11:0]), .er_en(mr_en && r_isreg),
        // a register is written by the byte: a write of some of its bits is not taken
        .ew_addr(mw_addr[11:0]), .ew_en(mw_en && w_isreg && mw_mask == 8'hFF), .ew_data(mw_data),
        .ew_ack(reg_wok), .e_commit(e_commit), .e_discard(e_discard),
        .p_addr(pdi_addr[11:0]), .p_rreq(p_rreq), .p_rgnt(p_rgnt), .p_wr(p_reg_wr), .p_wdata(pdi_wdata),
        .rd_data(reg_rd),
        .station_addr(station_addr), .station_alias(station_alias), .alias_en(alias_en),
        .fwd_rule(fwd_rule), .fifo_lag(fifo_lag), .loop_ctl(loop_ctl), .dlctl_evt(dlctl_evt),
        .fm_ls(fm_ls), .fm_len(fm_len), .fm_ps(fm_ps), .fm_bits(fm_bits), .fm_type(fm_type), .fm_act(fm_act),
        .sm_start(sm_start), .sm_len(sm_len), .sm_ctrl(sm_ctrl), .sm_act(sm_act), .sm_en_ecat(sm_en_ecat),
        .sm_status(sm_status), .sm_ev_ecat(sm_ev_ecat), .sm_ev_pdi(sm_ev_pdi), .sm_wd_trig(sm_wd_trig),
        .link(link_s), .loop_closed(closed), .ev_invalid(ev_invalid), .ev_rxerr(ev_rxerr),
        .ev_fwderr(ev_fwderr), .ev_lostlink(ev_lostlink), .ev_puerr(ev_puerr),
        .al_ctrl(al_ctrl), .al_ctrl_evt(al_ctrl_evt), .al_evt_clr(al_evt_clr),
        .al_status_i(al_status_i), .al_code_i(al_code_i), .al_status(al_status),
        .irq_field(irq_field), .pdi_irq(pdi_irq),
        .wd_pd_ok(wd_pd_ok), .wd_pd_en(wd_pd_en), .wd_pdi_ok(wd_pdi_ok), .pdi_access(p_go),
        .ee_size(ee_size), .ee_cmd_rd(ee_cmd_rd), .ee_cmd_wr(ee_cmd_wr), .ee_cmd_reload(ee_cmd_reload),
        .ee_addr(ee_addr), .ee_wdata(ee_wdata), .ee_busy(ee_busy), .ee_rd_done(ee_rd_done),
        .ee_rdata(ee_rdata), .ee_nack(ee_nack), .ee_loaded(ee_loaded), .ee_cksum_err(ee_cksum_err),
        .cfg_load(cfg_load), .cfg_pdi_ctrl(cfg_w0), .cfg_pdi_cfg(cfg_w1), .cfg_ext(cfg_w3), .cfg_alias(cfg_w4),
        .dev_emul(dev_emul)
    );

    esc_sii #(.DIV(SII_DIV)) u_sii (
        .clk(clk), .rst_n(rst_n), .ee_size(ee_size),
        .cmd_rd(ee_cmd_rd), .cmd_wr(ee_cmd_wr), .cmd_reload(ee_cmd_reload), .addr(ee_addr), .wdata(ee_wdata),
        .busy(ee_busy), .rd_done(ee_rd_done), .rdata(ee_rdata), .nack(ee_nack),
        .loaded(ee_loaded), .cksum_err(ee_cksum_err), .cfg_load(cfg_load),
        .cfg_w0(cfg_w0), .cfg_w1(cfg_w1), .cfg_w3(cfg_w3), .cfg_w4(cfg_w4),
        .scl(ee_scl), .sda_oe(ee_sda_oe), .sda_i(ee_sda_i)
    );

    generate
        if (HW_ESM) begin : g_esm
            esc_al #(.NS(NS), .SM_OUT(SM_OUT), .SM_IN(SM_IN), .OP_WAIT(OP_WAIT)) u_al (
                .clk(clk), .rst_n(rst_n), .al_ctrl(al_ctrl), .al_ctrl_evt(al_ctrl_evt), .al_evt_clr(al_evt_clr),
                .dev_emul(dev_emul), .sm_len(sm_len), .sm_ctrl(sm_ctrl), .sm_en(sm_en_ecat),
                .sm_wr_evt(sm_wr_evt), .app_out_len(app_out_len), .app_in_len(app_in_len),
                .wd_pd_ok(wd_pd_ok), .wd_pd_en(wd_pd_en),
                .al_status(al_status_i), .al_code(al_code_i), .op(al_op)
            );
        end else begin : g_noesm
            assign al_status_i = 16'd0; assign al_code_i = 16'd0; assign al_evt_clr = 1'b0;
            assign al_op = (al_status[3:0] == 4'd8);
        end
    endgenerate

    // ------------------------------------------- SyncManagers and the memory
    wire [NS-1:0]   sr_hit, sr_ok, sw_hit, sw_ok, sp_hit, sp_ok;
    wire [2*NS-1:0] sr_buf, sw_buf, sp_buf;
    wire            r_isram = (mr_addr >= 16'h1000) && ((mr_addr - 16'h1000) < RAM_BYTES);
    wire            w_isram = (mw_addr >= 16'h1000) && ((mw_addr - 16'h1000) < RAM_BYTES);
    wire            p_isram = (pdi_addr >= 16'h1000) && ((pdi_addr - 16'h1000) < RAM_BYTES);
    wire            wq_full;
    genvar g;
    generate
        for (g = 0; g < NS; g = g + 1) begin : g_sm
            esc_sm u_sm (
                .clk(clk), .rst_n(rst_n),
                .start(sm_start[16*g +: 16]), .len(sm_len[16*g +: 16]), .ctrl(sm_ctrl[8*g +: 8]), .act(sm_act[g]),
                .e_raddr(mr_addr), .e_rd(mr_en && r_isram),
                .e_rhit(sr_hit[g]), .e_rok(sr_ok[g]), .e_rbuf(sr_buf[2*g +: 2]),
                .e_waddr(mw_addr), .e_wr(mw_en && w_isram && !wq_full),
                .e_whit(sw_hit[g]), .e_wok(sw_ok[g]), .e_wbuf(sw_buf[2*g +: 2]),
                .e_commit(e_commit), .e_discard(e_discard),
                .p_addr(pdi_addr), .p_rd(p_go && !pdi_we && p_isram), .p_wr(p_go && pdi_we && p_isram),
                .p_hit(sp_hit[g]), .p_ok(sp_ok[g]), .p_buf(sp_buf[2*g +: 2]),
                .status(sm_status[8*g +: 8]), .ev_ecat(sm_ev_ecat[g]), .ev_pdi(sm_ev_pdi[g]),
                .wd_trig(sm_wd_trig[g]), .wr_evt(sm_wr_evt[g])
            );
        end
    endgenerate

    // the first SyncManager that has the address decides, and says which of
    // its buffers the access goes to
    reg         r_smhit, r_smok, w_smhit, w_smok, p_smhit, p_smok;
    reg  [16:0] r_off, w_off, p_off;
    function [16:0] buf_off(input [1:0] which, input [15:0] len);
        buf_off = (which == 2'd0) ? 17'd0 : (which == 2'd1) ? {1'b0, len} : {len, 1'b0};
    endfunction
    integer k;
    always @* begin
        r_smhit = 1'b0; r_smok = 1'b0; r_off = 17'd0;
        w_smhit = 1'b0; w_smok = 1'b0; w_off = 17'd0;
        p_smhit = 1'b0; p_smok = 1'b0; p_off = 17'd0;
        for (k = NS - 1; k >= 0; k = k - 1) begin
            if (sr_hit[k]) begin r_smhit = 1'b1; r_smok = sr_ok[k]; r_off = buf_off(sr_buf[2*k +: 2], sm_len[16*k +: 16]); end
            if (sw_hit[k]) begin w_smhit = 1'b1; w_smok = sw_ok[k]; w_off = buf_off(sw_buf[2*k +: 2], sm_len[16*k +: 16]); end
            if (sp_hit[k]) begin p_smhit = 1'b1; p_smok = sp_ok[k]; p_off = buf_off(sp_buf[2*k +: 2], sm_len[16*k +: 16]); end
        end
    end
    wire [17:0] r_ramx = {2'd0, mr_addr} - 18'h1000 + {1'b0, r_off};
    wire [17:0] w_ramx = {2'd0, mw_addr} - 18'h1000 + {1'b0, w_off};
    wire [17:0] p_ramx = {2'd0, pdi_addr} - 18'h1000 + {1'b0, p_off};
    wire        r_ram_ok = r_isram && (!r_smhit || r_smok) && (r_ramx < RAM_BYTES);
    wire        w_ram_ok = w_isram && (!w_smhit || w_smok) && (w_ramx < RAM_BYTES);
    wire        p_ram_ok = p_isram && (!p_smhit || p_smok) && (p_ramx < RAM_BYTES);

    // The master's port of the memory does one thing a cycle, and its reads
    // cannot wait: they go first.  Its writes go through a queue, each with
    // the place its SyncManager gave it when it was let in, and are made in
    // the cycles that have no read.  What a frame wrote is taken over, or
    // dropped, when the queue is empty.
    //
    // A byte of a datagram comes every other cycle and brings two fetches and
    // two writes at most.  A mapping that goes on takes one of each, so the
    // queue neither grows nor shrinks; it grows where mappings begin, end or
    // meet in a byte, by two at most, and four FMMUs have few such bytes in a
    // datagram; between datagrams there are twenty cycles and more without a
    // read.  Eight places are not filled by mappings a master makes.  If they
    // are, the write is refused and the processing unit told (mw_full): the
    // datagram's working counter then does not count its writes.
    localparam QW = $clog2(WQ);
    reg  [RAM_AW+15:0] wq [0:WQ-1];
    reg  [QW-1:0] wq_r, wq_w;
    reg  [QW:0]   wq_n;
    reg         c_pend, d_pend;
    assign wq_full = (wq_n == WQ);
    wire        ram_rd = mr_en && r_ram_ok;
    wire        wq_push = mw_en && w_ram_ok && !wq_full;
    wire        wq_pop = !ram_rd && (wq_n != {(QW+1){1'b0}});
    wire        mw_full = mw_en && w_ram_ok && wq_full;
    wire [RAM_AW+15:0] wq_head = wq[wq_r];
    wire [7:0] ram_a, ram_b;
    esc_ram #(.AW(RAM_AW)) u_ram (
        .clk(clk),
        .a_en(ram_rd || wq_pop), .a_we(!ram_rd), .a_addr(ram_rd ? r_ramx[RAM_AW-1:0] : wq_head[RAM_AW+15:16]),
        .a_din(wq_head[15:8]), .a_bm(wq_head[7:0]), .a_dout(ram_a),
        .b_en(p_go && p_ram_ok), .b_we(pdi_we), .b_addr(p_ramx[RAM_AW-1:0]), .b_din(pdi_wdata), .b_dout(ram_b)
    );
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            wq_r <= {QW{1'b0}}; wq_w <= {QW{1'b0}}; wq_n <= {(QW+1){1'b0}}; c_pend <= 1'b0; d_pend <= 1'b0;
            e_commit <= 1'b0; e_discard <= 1'b0;
        end else begin
            if (wq_push) begin wq[wq_w] <= {w_ramx[RAM_AW-1:0], mw_data, mw_mask}; wq_w <= wq_w + 1'b1; end
            if (wq_pop) wq_r <= wq_r + 1'b1;
            wq_n <= wq_n + {{QW{1'b0}}, wq_push} - {{QW{1'b0}}, wq_pop};
            e_commit <= 1'b0; e_discard <= 1'b0;
            if (pu_commit) c_pend <= 1'b1;
            if (pu_discard) d_pend <= 1'b1;
            if ((c_pend || d_pend) && wq_n == {(QW+1){1'b0}} && !wq_push) begin
                e_commit <= c_pend; e_discard <= d_pend; c_pend <= 1'b0; d_pend <= 1'b0;
            end
        end

    // every register address can be read; a write counts where it is allowed
    reg  r_ok_q, r_reg_q;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin r_ok_q <= 1'b0; r_reg_q <= 1'b0; end
        else begin r_ok_q <= mr_en && (r_isreg || r_ram_ok); r_reg_q <= r_isreg; end
    wire [7:0] mr_data = r_reg_q ? reg_rd : ram_a;
    wire       mr_ok = r_ok_q;
    wire       mw_ok = mw_en && (w_isreg ? (reg_wok && mw_mask == 8'hFF) : (w_ram_ok && !wq_full));

    // ---------------------------------------------- the application's bus
    // pdi_cs with the address (and data) is held until pdi_ack, then taken
    // away for a cycle.
    localparam B_IDLE = 2'd0, B_RREG = 2'd1, B_DATA = 2'd2, B_DONE = 2'd3;
    reg [1:0] bst;
    reg       b_ok, b_reg;
    assign p_rreq = (bst == B_RREG);
    always @* p_go = ((bst == B_IDLE) && pdi_cs && !(p_isreg && !pdi_we)) || (p_rreq && p_rgnt);
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin bst <= B_IDLE; pdi_ack <= 1'b0; pdi_rdata <= 8'd0; pdi_err <= 1'b0; b_ok <= 1'b0; b_reg <= 1'b0; end
        else begin
            pdi_ack <= 1'b0;
            case (bst)
                B_IDLE: if (pdi_cs) begin
                    b_reg <= p_isreg; b_ok <= p_isreg || p_ram_ok;
                    bst <= (p_isreg && !pdi_we) ? B_RREG : B_DATA;
                end
                B_RREG: if (p_rgnt) bst <= B_DATA;
                B_DATA: begin
                    pdi_rdata <= b_reg ? reg_rd : ram_b; pdi_err <= !b_ok; pdi_ack <= 1'b1; bst <= B_DONE;
                end
                B_DONE: if (!pdi_cs) bst <= B_IDLE;
            endcase
        end

    // ---------------------------------------------------------------- ports
    wire [NP-1:0] rs_sop, rs_vld, rs_eof, rs_err, rx_busy, tx_busy;
    wire [8*NP-1:0] rs_dat;
    wire [NP-1:0] want_closed;
    // stage i is the port at place i of the frames' way; in_* is what reaches it
    wire [NP-1:0] in_sop, in_vld, in_eof, in_err, out_sop, out_vld, out_eof, out_err;
    wire [8*NP-1:0] in_dat, out_dat;
    reg  [NP-1:0] in_busy;
    wire pu_sop, pu_vld, pu_eof, pu_err;
    wire [7:0] pu_dat;
    wire pu_busy;

    assign frame_soon = |rx_busy;

    generate
        for (g = 0; g < NP; g = g + 1) begin : g_port
            localparam P = (NP == 4) ? ((g == 0) ? 0 : (g == 1) ? 3 : (g == 2) ? 1 : 2) : g;
            wire [1:0] lc = loop_ctl[2*P +: 2];
            assign want_closed[P] = (lc == 2'b11) ? 1'b1 : (lc == 2'b10) ? 1'b0
                                  : (lc == 2'b01) ? ac_closed[P] : !link_s[P];

            esc_rx u_rx (
                .clk(clk), .rst_n(rst_n), .rx_clk(rx_clk[P]), .rx_dv(rx_dv[P]), .rx_er(rx_er[P]),
                .rxd(rxd[4*P +: 4]), .enable(link_s[P]), .fifo_lag(fifo_lag),
                .s_sop(rs_sop[P]), .s_vld(rs_vld[P]), .s_dat(rs_dat[8*P +: 8]), .s_eof(rs_eof[P]), .s_err(rs_err[P]),
                .busy(rx_busy[P]), .ev_invalid(ev_invalid[P]), .ev_rxerr(ev_rxerr[P]), .ev_fwderr(ev_fwderr[P]),
                .ev_underrun(ev_underrun[P]), .ev_overflow(ev_overflow[P])
            );
            esc_tx u_tx (
                .clk(clk), .rst_n(rst_n),
                .s_sop(in_sop[g] && !closed[P]), .s_vld(in_vld[g] && !closed[P]), .s_dat(in_dat[8*g +: 8]),
                .s_eof(in_eof[g] && !closed[P]), .s_err(in_err[g]),
                .tx_en(tx_en[P]), .txd(txd[4*P +: 4]), .busy(tx_busy[P])
            );
            // what leaves the stage: the port's own reception, or, closed, what came to it
            assign out_sop[g] = closed[P] ? in_sop[g] : rs_sop[P];
            assign out_vld[g] = closed[P] ? in_vld[g] : rs_vld[P];
            assign out_dat[8*g +: 8] = closed[P] ? in_dat[8*g +: 8] : rs_dat[8*P +: 8];
            assign out_eof[g] = closed[P] ? in_eof[g] : rs_eof[P];
            assign out_err[g] = closed[P] ? in_err[g] : rs_err[P];

            // a port opens and closes only between frames
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    closed[P] <= 1'b1; in_busy[g] <= 1'b0; link_s1[P] <= 1'b0; link_s[P] <= 1'b0; link_q[P] <= 1'b0;
                    ac_closed[P] <= 1'b1; ev_lostlink[P] <= 1'b0;
                end else begin
                    link_s1[P] <= link[P]; link_s[P] <= link_s1[P]; link_q[P] <= link_s[P];
                    ev_lostlink[P] <= link_q[P] && !link_s[P];
                    if (in_sop[g]) in_busy[g] <= 1'b1; else if (in_eof[g]) in_busy[g] <= 1'b0;
                    if (!link_s[P]) ac_closed[P] <= 1'b1;
                    else if (dlctl_evt || (rs_eof[P] && !rs_err[P])) ac_closed[P] <= 1'b0;
                    if (want_closed[P] != closed[P] && !in_busy[g] && !in_sop[g] && !rx_busy[P] &&
                        !rs_sop[P] && !rs_eof[P])
                        closed[P] <= want_closed[P];
                end
        end
        // the way round: stage 0 (Port 0), the processing unit, then the others
        for (g = 0; g < NP; g = g + 1) begin : g_way
            if (g == 0) begin : g_first
                assign in_sop[0] = (NP == 1) ? pu_sop : out_sop[NP-1];
                assign in_vld[0] = (NP == 1) ? pu_vld : out_vld[NP-1];
                assign in_dat[7:0] = (NP == 1) ? pu_dat : out_dat[8*(NP-1) +: 8];
                assign in_eof[0] = (NP == 1) ? pu_eof : out_eof[NP-1];
                assign in_err[0] = (NP == 1) ? pu_err : out_err[NP-1];
            end else if (g == 1) begin : g_second
                assign in_sop[1] = pu_sop; assign in_vld[1] = pu_vld; assign in_dat[15:8] = pu_dat;
                assign in_eof[1] = pu_eof; assign in_err[1] = pu_err;
            end else begin : g_rest
                assign in_sop[g] = out_sop[g-1]; assign in_vld[g] = out_vld[g-1];
                assign in_dat[8*g +: 8] = out_dat[8*(g-1) +: 8];
                assign in_eof[g] = out_eof[g-1]; assign in_err[g] = out_err[g-1];
            end
        end
    endgenerate

    esc_pu #(.NF(NF)) u_pu (
        .clk(clk), .rst_n(rst_n),
        .i_sop(out_sop[0]), .i_vld(out_vld[0]), .i_dat(out_dat[7:0]), .i_eof(out_eof[0]), .i_err(out_err[0]),
        .o_sop(pu_sop), .o_vld(pu_vld), .o_dat(pu_dat), .o_eof(pu_eof), .o_err(pu_err),
        .station_addr(station_addr), .station_alias(station_alias), .alias_en(alias_en),
        .fwd_rule(fwd_rule), .port0_closed(closed[0]), .irq_field(irq_field),
        .fm_ls(fm_ls), .fm_len(fm_len), .fm_ps(fm_ps), .fm_bits(fm_bits), .fm_type(fm_type), .fm_act(fm_act),
        .mr_en(mr_en), .mr_addr(mr_addr), .mr_data(mr_data), .mr_ok(mr_ok),
        .mw_en(mw_en), .mw_addr(mw_addr), .mw_data(mw_data), .mw_mask(mw_mask), .mw_ok(mw_ok), .mw_full(mw_full),
        .e_commit(pu_commit), .e_discard(pu_discard), .ev_puerr(ev_puerr), .busy(pu_busy)
    );
endmodule
`default_nettype wire
