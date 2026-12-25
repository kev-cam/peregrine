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
//              EtherCAT in UDP, bit-wise FMMUs.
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
    wire             ev_puerr, e_commit, e_discard;
    wire [7:0]       reg_rd;
    wire             ee_cmd_rd, ee_cmd_wr, ee_cmd_reload, ee_busy, ee_rd_done, ee_nack, ee_loaded, ee_cksum_err, cfg_load;
    wire [31:0]      ee_addr, ee_rdata;
    wire [15:0]      ee_wdata, cfg_w0, cfg_w1, cfg_w3, cfg_w4;

    // the processing unit's memory port
    wire        mem_re, mem_we;
    wire [15:0] mem_ra, mem_wa;
    wire [7:0]  mem_wd;
    wire [15:0] e_addr = mem_we ? mem_wa : mem_ra;
    wire        e_isreg = (e_addr[15:12] == 4'd0);

    // the application's access, as its bus sequencer makes it
    reg         p_go;                   // one cycle: the access is made now
    wire        p_isreg = (pdi_addr[15:12] == 4'd0);
    wire        p_rreq, p_rgnt;
    wire        p_reg_wr = p_go && pdi_we && p_isreg;

    esc_regs #(.NP(NP), .NF(NF), .NS(NS), .RAM_KB((RAM_BYTES + 1023) / 1024), .ESC_TYPE(ESC_TYPE),
               .ESC_REV(ESC_REV), .ESC_BUILD(ESC_BUILD), .HW_ESM(HW_ESM)) u_regs (
        .clk(clk), .rst_n(rst_n),
        .er_addr(e_addr[11:0]), .er_en(mem_re && e_isreg),
        .ew_addr(e_addr[11:0]), .ew_en(mem_we && e_isreg), .ew_data(mem_wd),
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
    wire [NS-1:0]   se_hit, se_ok, sp_hit, sp_ok;
    wire [2*NS-1:0] se_buf, sp_buf;
    wire            e_isram = (e_addr >= 16'h1000) && ((e_addr - 16'h1000) < RAM_BYTES);
    wire            p_isram = (pdi_addr >= 16'h1000) && ((pdi_addr - 16'h1000) < RAM_BYTES);
    genvar g;
    generate
        for (g = 0; g < NS; g = g + 1) begin : g_sm
            esc_sm u_sm (
                .clk(clk), .rst_n(rst_n),
                .start(sm_start[16*g +: 16]), .len(sm_len[16*g +: 16]), .ctrl(sm_ctrl[8*g +: 8]), .act(sm_act[g]),
                .e_addr(e_addr), .e_rd(mem_re && e_isram), .e_wr(mem_we && e_isram),
                .e_hit(se_hit[g]), .e_ok(se_ok[g]), .e_buf(se_buf[2*g +: 2]),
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
    reg         e_smhit, e_smok, p_smhit, p_smok;
    reg  [16:0] e_off, p_off;
    integer k;
    always @* begin
        e_smhit = 1'b0; e_smok = 1'b0; e_off = 17'd0;
        p_smhit = 1'b0; p_smok = 1'b0; p_off = 17'd0;
        for (k = NS - 1; k >= 0; k = k - 1) begin
            if (se_hit[k]) begin
                e_smhit = 1'b1; e_smok = se_ok[k];
                e_off = (se_buf[2*k +: 2] == 2'd0) ? 17'd0 : (se_buf[2*k +: 2] == 2'd1) ? {1'b0, sm_len[16*k +: 16]}
                                                           : {sm_len[16*k +: 16], 1'b0};
            end
            if (sp_hit[k]) begin
                p_smhit = 1'b1; p_smok = sp_ok[k];
                p_off = (sp_buf[2*k +: 2] == 2'd0) ? 17'd0 : (sp_buf[2*k +: 2] == 2'd1) ? {1'b0, sm_len[16*k +: 16]}
                                                           : {sm_len[16*k +: 16], 1'b0};
            end
        end
    end
    wire [17:0] e_ramx = {2'd0, e_addr} - 18'h1000 + {1'b0, e_off};
    wire [17:0] p_ramx = {2'd0, pdi_addr} - 18'h1000 + {1'b0, p_off};
    wire        e_ram_ok = e_isram && (!e_smhit || e_smok) && (e_ramx < RAM_BYTES);
    wire        p_ram_ok = p_isram && (!p_smhit || p_smok) && (p_ramx < RAM_BYTES);

    wire [7:0] ram_a, ram_b;
    esc_ram #(.AW(RAM_AW)) u_ram (
        .clk(clk),
        .a_en((mem_re || mem_we) && e_ram_ok), .a_we(mem_we), .a_addr(e_ramx[RAM_AW-1:0]), .a_din(mem_wd), .a_dout(ram_a),
        .b_en(p_go && p_ram_ok), .b_we(pdi_we), .b_addr(p_ramx[RAM_AW-1:0]), .b_din(pdi_wdata), .b_dout(ram_b)
    );

    // every register address can be read; a write counts where it is allowed
    reg  e_rok_q, e_rreg_q;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin e_rok_q <= 1'b0; e_rreg_q <= 1'b0; end
        else begin e_rok_q <= mem_re && (e_isreg || e_ram_ok); e_rreg_q <= e_isreg; end
    wire [7:0] mem_rdata = e_rreg_q ? reg_rd : ram_a;
    wire       mem_rok = e_rok_q;
    wire       mem_wok = mem_we && (e_isreg ? reg_wok : e_ram_ok);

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
        .mem_re(mem_re), .mem_ra(mem_ra), .mem_rdata(mem_rdata), .mem_rok(mem_rok),
        .mem_we(mem_we), .mem_wa(mem_wa), .mem_wd(mem_wd), .mem_wok(mem_wok),
        .e_commit(e_commit), .e_discard(e_discard), .ev_puerr(ev_puerr), .busy(pu_busy)
    );
endmodule
`default_nettype wire
