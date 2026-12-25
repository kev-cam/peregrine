// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// The register space, 0x0000 to 0x0FFF.
//
// What the master writes goes to a shadow first and is taken over when its
// frame has ended without error (e_commit); a frame that ends badly leaves the
// registers as they were (e_discard).  The application side (PDI) writes the
// few registers that are its own at once.
//
// There are no distributed clocks: 0x0900 to 0x09FF read as zero, the feature
// register says so, and nothing here has SYNC or latch signals.
`default_nettype none
module esc_regs #(
    parameter NP = 2,                   // ports, 1 to 4
    parameter NF = 4,                   // FMMUs, 1 to 16
    parameter NS = 4,                   // SyncManagers, 1 to 16
    parameter RAM_KB = 1,
    parameter [7:0]  ESC_TYPE = 8'hC5,
    parameter [7:0]  ESC_REV  = 8'h01,
    parameter [15:0] ESC_BUILD = 16'h0001,
    parameter [2:0]  LAG_RESET = 3'd3,
    parameter HW_ESM = 1                // the AL state machine is the controller's own
) (
    input  wire        clk,
    input  wire        rst_n,
    // the master's read: address a cycle before the byte's slot, data in it
    input  wire [11:0] er_addr,
    input  wire        er_en,
    // the master's write, in the byte's slot
    input  wire [11:0] ew_addr,
    input  wire        ew_en,
    input  wire [7:0]  ew_data,
    output wire        ew_ack,          // the write is to something the master may write
    input  wire        e_commit,
    input  wire        e_discard,
    // the application's access.  A read is granted in a cycle the master does
    // not read in (p_rgnt) and its data is there the cycle after.
    input  wire [11:0] p_addr,
    input  wire        p_rreq,
    output wire        p_rgnt,
    input  wire        p_wr,
    input  wire [7:0]  p_wdata,
    output reg  [7:0]  rd_data,         // of the master's read or the application's
    // station
    output wire [15:0] station_addr,
    output wire [15:0] station_alias,
    output wire        alias_en,
    output wire        fwd_rule,
    output wire [2:0]  fifo_lag,
    output wire [7:0]  loop_ctl,        // two bits a port
    output reg         dlctl_evt,       // one cycle: DL control was written
    // FMMUs
    output wire [32*NF-1:0] fm_ls,
    output wire [16*NF-1:0] fm_len,
    output wire [16*NF-1:0] fm_ps,
    output wire [9*NF-1:0]  fm_bits,    // {physical start bit, logical stop bit, logical start bit}
    output wire [2*NF-1:0]  fm_type,    // {write, read}
    output wire [NF-1:0]    fm_act,
    // SyncManagers
    output wire [16*NS-1:0] sm_start,
    output wire [16*NS-1:0] sm_len,
    output wire [8*NS-1:0]  sm_ctrl,
    output wire [NS-1:0]    sm_act,
    output wire [NS-1:0]    sm_en_ecat, // the master's enable alone, for the state machine's checks
    input  wire [8*NS-1:0]  sm_status,
    input  wire [NS-1:0]    sm_ev_ecat,
    input  wire [NS-1:0]    sm_ev_pdi,
    input  wire [NS-1:0]    sm_wd_trig,
    // ports
    input  wire [NP-1:0]    link,
    input  wire [NP-1:0]    loop_closed,
    input  wire [NP-1:0]    ev_invalid,
    input  wire [NP-1:0]    ev_rxerr,
    input  wire [NP-1:0]    ev_fwderr,
    input  wire [NP-1:0]    ev_lostlink,
    input  wire             ev_puerr,
    // AL
    output wire [15:0] al_ctrl,
    output reg         al_ctrl_evt,     // one cycle: AL control was written
    input  wire        al_evt_clr,      // the controller's own state machine has taken it
    input  wire [15:0] al_status_i,     // from the controller's own state machine (HW_ESM)
    input  wire [15:0] al_code_i,
    output wire [15:0] al_status,
    output wire [15:0] irq_field,       // what goes into a datagram's IRQ field
    output wire        pdi_irq,
    // watchdog
    output wire        wd_pd_ok,        // process data watchdog has not run out
    output wire        wd_pd_en,
    output wire        wd_pdi_ok,
    input  wire        pdi_access,      // one cycle for each access the application makes
    // EEPROM
    input  wire        ee_size,         // strap: 1 = two address bytes
    output reg         ee_cmd_rd,
    output reg         ee_cmd_wr,
    output reg         ee_cmd_reload,
    output wire [31:0] ee_addr,
    output wire [15:0] ee_wdata,
    input  wire        ee_busy,
    input  wire        ee_rd_done,      // one cycle, with ee_rdata
    input  wire [31:0] ee_rdata,
    input  wire        ee_nack,         // one cycle: the device did not answer
    input  wire        ee_loaded,       // the configuration was loaded and its checksum was right
    input  wire        ee_cksum_err,
    input  wire        cfg_load,        // one cycle, with the configuration words
    input  wire [15:0] cfg_pdi_ctrl,    // word 0 -> 0x0140
    input  wire [15:0] cfg_pdi_cfg,     // word 1 -> 0x0150
    input  wire [15:0] cfg_ext,         // word 3 -> 0x0152
    input  wire [15:0] cfg_alias,       // word 4 -> 0x0012
    output wire        dev_emul         // 0x0141[0]: AL status follows AL control
);
    // ------------------------------------------- what the master may write
    localparam S_STADR = 0, S_DLCTL = 2, S_ALCTL = 6, S_EMASK = 8, S_WDDIV = 10, S_WDPDI = 12,
               S_WDPD = 14, S_EECFG = 16, S_EECTL = 17, S_EEADR = 19, S_EEDAT = 23,
               S_CLR0 = 25, S_CLR1 = 26, S_CLR2 = 27, S_CLR3 = 28, S_FMMU = 32,
               S_SM = S_FMMU + 16 * NF, NSLOT = S_SM + 8 * NS;
    localparam [9:0] NONE = 10'h3FF;

    function [9:0] slot_of(input [11:0] a);
        begin
            slot_of = NONE;
            if (a[11:1] == 11'h008) slot_of = S_STADR + a[0];
            else if (a[11:2] == 10'h040) slot_of = S_DLCTL + a[1:0];
            else if (a[11:1] == 11'h090) slot_of = S_ALCTL + a[0];
            else if (a[11:1] == 11'h100) slot_of = S_EMASK + a[0];
            else if (a[11:1] == 11'h200) slot_of = S_WDDIV + a[0];
            else if (a[11:1] == 11'h208) slot_of = S_WDPDI + a[0];
            else if (a[11:1] == 11'h210) slot_of = S_WDPD + a[0];
            else if (a == 12'h500) slot_of = S_EECFG;
            else if (a[11:1] == 11'h281) slot_of = S_EECTL + a[0];
            else if (a[11:2] == 10'h141) slot_of = S_EEADR + a[1:0];
            else if (a[11:1] == 11'h284) slot_of = S_EEDAT + a[0];
            else if (a >= 12'h300 && a <= 12'h30B) slot_of = S_CLR0;
            else if (a == 12'h30C) slot_of = S_CLR1;
            else if (a[11:1] == 11'h221) slot_of = S_CLR2;       // 0x0442, 0x0443
            else if (a[11:2] == 10'h0C4) slot_of = S_CLR3;
            else if (a[11:8] == 4'h6 && a[7:4] < NF && a[3:0] <= 4'd12)
                slot_of = S_FMMU + 16 * a[7:4] + a[3:0];
            else if (a[11:8] == 4'h8 && a[7:3] < NS && (a[2:0] <= 3'd4 || a[2:0] == 3'd6))
                slot_of = S_SM + 8 * a[7:3] + a[2:0];
        end
    endfunction

    function [8*NSLOT-1:0] reset_values(input dummy);
        reg [8*NSLOT-1:0] v;
        begin
            v = {(8*NSLOT){1'b0}};
            v[8*S_DLCTL +: 8] = 8'h01;                       // non-EtherCAT frames are not forwarded
            v[8*(S_DLCTL+2) +: 8] = {5'd0, LAG_RESET};
            v[8*S_ALCTL +: 8] = 8'h01;
            v[8*S_WDDIV +: 16] = 16'h09C2;                   // 100 us
            v[8*S_WDPDI +: 16] = 16'h03E8;
            v[8*S_WDPD +: 16] = 16'h03E8;
            reset_values = v;
        end
    endfunction

    reg [8*NSLOT-1:0] rg, sh;
    reg [NSLOT-1:0]   pend;

    assign station_addr = rg[8*S_STADR +: 16];
    wire [31:0] dl_ctl  = rg[8*S_DLCTL +: 32];
    assign fwd_rule = dl_ctl[0];
    assign loop_ctl = dl_ctl[15:8];
    assign fifo_lag = dl_ctl[18:16];
    assign alias_en = dl_ctl[24];
    assign al_ctrl  = rg[8*S_ALCTL +: 16];
    wire [15:0] ecat_mask = rg[8*S_EMASK +: 16];
    wire [15:0] wd_div    = rg[8*S_WDDIV +: 16];
    wire [15:0] wd_t_pdi  = rg[8*S_WDPDI +: 16];
    wire [15:0] wd_t_pd   = rg[8*S_WDPD +: 16];
    wire [7:0]  ee_cfg    = rg[8*S_EECFG +: 8];

    genvar g;
    generate
        for (g = 0; g < NF; g = g + 1) begin : g_fm
            assign fm_ls[32*g +: 32]  = rg[8*(S_FMMU + 16*g) +: 32];
            assign fm_len[16*g +: 16] = rg[8*(S_FMMU + 16*g + 4) +: 16];
            assign fm_ps[16*g +: 16]  = rg[8*(S_FMMU + 16*g + 8) +: 16];
            assign fm_bits[9*g +: 9]  = {rg[8*(S_FMMU + 16*g + 10) +: 3], rg[8*(S_FMMU + 16*g + 7) +: 3],
                                         rg[8*(S_FMMU + 16*g + 6) +: 3]};
            assign fm_type[2*g +: 2]  = rg[8*(S_FMMU + 16*g + 11) +: 2];
            assign fm_act[g]          = rg[8*(S_FMMU + 16*g + 12)];
        end
    endgenerate

    reg [NS-1:0] sm_pdi_deact, sm_rep_ack;
    generate
        for (g = 0; g < NS; g = g + 1) begin : g_sm
            assign sm_start[16*g +: 16] = rg[8*(S_SM + 8*g) +: 16];
            assign sm_len[16*g +: 16]   = rg[8*(S_SM + 8*g + 2) +: 16];
            assign sm_ctrl[8*g +: 8]    = rg[8*(S_SM + 8*g + 4) +: 8];
            assign sm_en_ecat[g]        = rg[8*(S_SM + 8*g + 6)];
            assign sm_act[g]            = rg[8*(S_SM + 8*g + 6)] & ~sm_pdi_deact[g];
        end
    endgenerate

    // ------------------------------------------- registers of other kinds
    reg [15:0] alias_r, pdi_ctrl, pdi_cfg, ext_cfg;
    reg [15:0] al_status_r, al_code_r;
    reg [31:0] al_mask;
    reg        ee_pdi_acc;                              // 0x0501[0]
    reg        ee_err_ack, ee_err_wen;
    reg [31:0] ee_data_hi;                              // 0x0508..0x050B as read from the device
    reg        ev_alctl, ev_smact, ev_wdpd, ev_dl, ev_als;
    reg [7:0]  c_inv [0:3], c_rxe [0:3], c_fwd [0:3], c_lost [0:3];
    reg [7:0]  c_pu, c_wdpd, c_wdpdi;

    assign station_alias = alias_r;
    assign dev_emul = pdi_ctrl[8];
    assign al_status = HW_ESM ? al_status_i : al_status_r;
    wire [15:0] al_code = HW_ESM ? al_code_i : al_code_r;

    wire ee_pdi_owns = ee_cfg[0] & ee_pdi_acc;
    assign ee_addr  = rg[8*S_EEADR +: 32];
    assign ee_wdata = rg[8*S_EEDAT +: 16];

    // DL status
    wire [3:0] link4 = {{(4-NP){1'b0}}, link};
    wire [3:0] loop4 = {{(4-NP){1'b1}}, loop_closed};
    wire [15:0] dl_status = {link4[3] & ~loop4[3], loop4[3], link4[2] & ~loop4[2], loop4[2],
                             link4[1] & ~loop4[1], loop4[1], link4[0] & ~loop4[0], loop4[0],
                             link4, 1'b0, 1'b0, wd_pdi_ok, ee_loaded};
    reg [15:0] dl_status_q, al_status_q;

    // events
    wire [15:0] sm_ev_e16 = {{(16-NS){1'b0}}, sm_ev_ecat};
    wire [15:0] sm_ev_p16 = {{(16-NS){1'b0}}, sm_ev_pdi};
    wire [15:0] ecat_event = {4'd0, sm_ev_e16[7:0], ev_als, ev_dl, 2'b00};
    wire [31:0] al_event   = {8'd0, sm_ev_p16, 1'b0, ev_wdpd, 1'b0, ev_smact, 3'b000, ev_alctl};
    assign irq_field = ecat_event & ecat_mask;
    assign pdi_irq   = |(al_event & al_mask);

    // ------------------------------------------- watchdogs
    reg [15:0] wd_pre, wd_c_pd, wd_c_pdi;
    reg        wd_pd_run, wd_pdi_run;
    wire       wd_tick = (wd_pre == 16'd0);
    assign wd_pd_ok  = wd_pd_run;
    assign wd_pd_en  = (wd_t_pd != 16'd0);
    assign wd_pdi_ok = wd_pdi_run || (wd_t_pdi == 16'd0);

    // ------------------------------------------- reading
    wire [11:0] ra = er_en ? er_addr : p_addr;
    assign p_rgnt = p_rreq && !er_en;
    wire rd_e = er_en, rd_p = p_rgnt;

    wire [7:0] ee_stat_lo = {ee_size, 6'd0, 1'b0};
    wire [7:0] ee_stat_hi = {ee_busy, ee_err_wen, ee_err_ack, ~ee_loaded, ee_cksum_err, 3'b000};
    wire [31:0] ee_data_rd = {ee_data_hi[31:16], ee_data_hi[15:0]};

    reg [7:0] rmux;
    wire [9:0] rslot = slot_of(ra);
    always @* begin
        rmux = 8'h00;
        casez (ra)
            12'h000: rmux = ESC_TYPE;
            12'h001: rmux = ESC_REV;
            12'h002: rmux = ESC_BUILD[7:0];
            12'h003: rmux = ESC_BUILD[15:8];
            12'h004: rmux = NF;
            12'h005: rmux = NS;
            12'h006: rmux = RAM_KB;
            12'h007: rmux = {NP > 3 ? 2'b11 : 2'b00, NP > 2 ? 2'b11 : 2'b00, NP > 1 ? 2'b11 : 2'b00, 2'b11};
            // features: FMMUs by the byte; no distributed clocks; frames that
            // came bad are counted apart from those that went bad here
            12'h008: rmux = 8'h81;
            12'h009: rmux = 8'h00;
            12'h012: rmux = alias_r[7:0];
            12'h013: rmux = alias_r[15:8];
            12'h110: rmux = dl_status[7:0];
            12'h111: rmux = dl_status[15:8];
            12'h130: rmux = al_status[7:0];
            12'h131: rmux = al_status[15:8];
            12'h134: rmux = al_code[7:0];
            12'h135: rmux = al_code[15:8];
            12'h140: rmux = pdi_ctrl[7:0];
            12'h141: rmux = pdi_ctrl[15:8];
            12'h150: rmux = pdi_cfg[7:0];
            12'h151: rmux = pdi_cfg[15:8];
            12'h152: rmux = ext_cfg[7:0];
            12'h153: rmux = ext_cfg[15:8];
            12'h204: rmux = al_mask[7:0];
            12'h205: rmux = al_mask[15:8];
            12'h206: rmux = al_mask[23:16];
            12'h207: rmux = al_mask[31:24];
            12'h210: rmux = ecat_event[7:0];
            12'h211: rmux = ecat_event[15:8];
            12'h220: rmux = al_event[7:0];
            12'h221: rmux = al_event[15:8];
            12'h222: rmux = al_event[23:16];
            12'h223: rmux = al_event[31:24];
            12'b0011_0000_0??0: rmux = (ra[2:1] < NP) ? c_inv[ra[2:1]] : 8'h00;
            12'b0011_0000_0??1: rmux = (ra[2:1] < NP) ? c_rxe[ra[2:1]] : 8'h00;
            12'b0011_0000_10??: rmux = (ra[1:0] < NP) ? c_fwd[ra[1:0]] : 8'h00;
            12'h30C: rmux = c_pu;
            12'b0011_0001_00??: rmux = (ra[1:0] < NP) ? c_lost[ra[1:0]] : 8'h00;
            12'h440: rmux = {7'd0, wd_pd_run};
            12'h442: rmux = c_wdpd;
            12'h443: rmux = c_wdpdi;
            12'h501: rmux = {7'd0, ee_pdi_acc};
            12'h502: rmux = ee_stat_lo;
            12'h503: rmux = ee_stat_hi;
            12'h508: rmux = ee_data_rd[7:0];
            12'h509: rmux = ee_data_rd[15:8];
            12'h50A: rmux = ee_data_rd[23:16];
            12'h50B: rmux = ee_data_rd[31:24];
            default: begin
                if (ra[11:8] == 4'h8 && ra[7:3] < NS && ra[2:0] == 3'd5)
                    rmux = sm_status[8*ra[7:3] +: 8];
                else if (ra[11:8] == 4'h8 && ra[7:3] < NS && ra[2:0] == 3'd7)
                    rmux = {6'd0, sm_rep_ack[ra[7:3]], sm_pdi_deact[ra[7:3]]};
                else if (rslot != NONE && rslot != S_EECTL && rslot != S_EECTL + 1 &&
                         rslot != S_CLR0 && rslot != S_CLR1 && rslot != S_CLR2 && rslot != S_CLR3)
                    rmux = rg[8*rslot +: 8];
            end
        endcase
    end

    // ------------------------------------------- writing
    wire [9:0] wslot = slot_of(ew_addr);
    wire sm_cfg_slot = (ew_addr[11:8] == 4'h8) && (ew_addr[2:0] <= 3'd4);
    wire ee_slot     = (wslot >= S_EECTL) && (wslot < S_CLR0);
    wire sm_w_act = (ew_addr[7:3] < NS) ? rg[8*(S_SM + 8*ew_addr[7:3] + 6)] : 1'b0;
    wire ew_ok = ew_en && (wslot != NONE)
                 && !(sm_cfg_slot && sm_w_act)                              // only while it is disabled
                 && !(ee_slot && ee_pdi_owns);
    assign ew_ack = ew_ok;

    // an EEPROM command, from the master's frame or from the application
    wire        e_eecmd  = e_commit && pend[S_EECTL + 1];
    wire [2:0]  e_eebits = sh[8*(S_EECTL + 1) +: 3];
    wire        e_eewen  = pend[S_EECTL] && sh[8*S_EECTL];
    wire        p_eecmd  = p_wr && (p_addr == 12'h503) && ee_pdi_owns;
    reg         p_wen;                                  // the application's write enable, 0x0502[0]
    wire        eecmd    = e_eecmd || p_eecmd;
    wire [2:0]  eebits   = e_eecmd ? e_eebits : p_wdata[2:0];
    wire        eewen    = e_eecmd ? e_eewen : p_wen;

    wire sm_act_wr_any;
    generate
        wire [NS-1:0] smw;
        for (g = 0; g < NS; g = g + 1) begin : g_smw
            assign smw[g] = pend[S_SM + 8*g + 6];
        end
        assign sm_act_wr_any = |smw;
    endgenerate

    integer i;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            rg <= reset_values(1'b0); sh <= {(8*NSLOT){1'b0}}; pend <= {NSLOT{1'b0}};
            rd_data <= 8'd0;
            alias_r <= 16'd0; pdi_ctrl <= 16'd0; pdi_cfg <= 16'd0; ext_cfg <= 16'd0;
            al_status_r <= 16'h0001; al_code_r <= 16'd0; al_mask <= 32'h00FFFF0F;
            ee_pdi_acc <= 1'b0; ee_err_ack <= 1'b0; ee_err_wen <= 1'b0; ee_data_hi <= 32'd0; p_wen <= 1'b0;
            ev_alctl <= 1'b0; ev_smact <= 1'b0; ev_wdpd <= 1'b0; ev_dl <= 1'b0; ev_als <= 1'b0;
            for (i = 0; i < 4; i = i + 1) begin
                c_inv[i] <= 8'd0; c_rxe[i] <= 8'd0; c_fwd[i] <= 8'd0; c_lost[i] <= 8'd0;
            end
            c_pu <= 8'd0; c_wdpd <= 8'd0; c_wdpdi <= 8'd0;
            sm_pdi_deact <= {NS{1'b0}}; sm_rep_ack <= {NS{1'b0}};
            dl_status_q <= 16'd0; al_status_q <= 16'h0001;
            al_ctrl_evt <= 1'b0; dlctl_evt <= 1'b0;
            ee_cmd_rd <= 1'b0; ee_cmd_wr <= 1'b0; ee_cmd_reload <= 1'b0;
            wd_pre <= 16'd0; wd_c_pd <= 16'd0; wd_c_pdi <= 16'd0; wd_pd_run <= 1'b0; wd_pdi_run <= 1'b0;
        end else begin
            al_ctrl_evt <= 1'b0; dlctl_evt <= 1'b0;
            ee_cmd_rd <= 1'b0; ee_cmd_wr <= 1'b0; ee_cmd_reload <= 1'b0;

            // reading, and what a read clears
            if (rd_e || rd_p) rd_data <= rmux;
            if (rd_e && ra == 12'h110) ev_dl <= 1'b0;
            if (rd_e && ra == 12'h130) ev_als <= 1'b0;
            if ((rd_p && ra == 12'h120) || al_evt_clr) ev_alctl <= 1'b0;
            if (rd_p && ra[11:8] == 4'h8 && ra[2:0] == 3'd6) ev_smact <= 1'b0;
            if (rd_p && ra == 12'h440) ev_wdpd <= 1'b0;

            // the master's writes: to the shadow, then taken over or dropped
            if (ew_ok) begin sh[8*wslot +: 8] <= ew_data; pend[wslot] <= 1'b1; end
            if (e_commit) begin
                for (i = 0; i < NSLOT; i = i + 1)
                    if (pend[i] && i != S_EECTL && i != S_EECTL + 1 && i != S_CLR0 && i != S_CLR1 &&
                        i != S_CLR2 && i != S_CLR3)
                        rg[8*i +: 8] <= sh[8*i +: 8];
                if (pend[S_ALCTL] || pend[S_ALCTL + 1]) begin al_ctrl_evt <= 1'b1; ev_alctl <= 1'b1; end
                if (pend[S_DLCTL] || pend[S_DLCTL + 1]) dlctl_evt <= 1'b1;
                if (sm_act_wr_any) ev_smact <= 1'b1;
                if (pend[S_EECFG] && sh[8*S_EECFG + 1]) ee_pdi_acc <= 1'b0;
                if (pend[S_CLR0]) for (i = 0; i < 4; i = i + 1) begin
                    c_inv[i] <= 8'd0; c_rxe[i] <= 8'd0; c_fwd[i] <= 8'd0;
                end
                if (pend[S_CLR1]) c_pu <= 8'd0;
                if (pend[S_CLR3]) for (i = 0; i < 4; i = i + 1) c_lost[i] <= 8'd0;
            end
            if (e_commit || e_discard) pend <= {NSLOT{1'b0}};

            // the application's writes
            if (p_wr) case (p_addr)
                12'h012: alias_r[7:0] <= p_wdata;
                12'h013: alias_r[15:8] <= p_wdata;
                12'h130: if (!HW_ESM) al_status_r[7:0] <= p_wdata;
                12'h131: if (!HW_ESM) al_status_r[15:8] <= p_wdata;
                12'h134: if (!HW_ESM) al_code_r[7:0] <= p_wdata;
                12'h135: if (!HW_ESM) al_code_r[15:8] <= p_wdata;
                12'h204: al_mask[7:0] <= p_wdata;
                12'h205: al_mask[15:8] <= p_wdata;
                12'h206: al_mask[23:16] <= p_wdata;
                12'h207: al_mask[31:24] <= p_wdata;
                12'h501: if (ee_cfg[0]) ee_pdi_acc <= p_wdata[0];
                12'h502: if (ee_pdi_owns) p_wen <= p_wdata[0];
                12'h504, 12'h505, 12'h506, 12'h507:
                    if (ee_pdi_owns) rg[8*(S_EEADR + p_addr[1:0]) +: 8] <= p_wdata;
                12'h508, 12'h509:
                    if (ee_pdi_owns) rg[8*(S_EEDAT + p_addr[0]) +: 8] <= p_wdata;
                default:
                    if (p_addr[11:8] == 4'h8 && p_addr[7:3] < NS && p_addr[2:0] == 3'd7) begin
                        sm_pdi_deact[p_addr[7:3]] <= p_wdata[0];
                        sm_rep_ack[p_addr[7:3]]   <= p_wdata[1];
                    end
            endcase

            // EEPROM commands and what comes back
            if (eecmd && !ee_busy) begin
                ee_err_ack <= 1'b0; ee_err_wen <= 1'b0; p_wen <= 1'b0;
                case (eebits)
                    3'b001: ee_cmd_rd <= 1'b1;
                    3'b010: if (eewen) ee_cmd_wr <= 1'b1; else ee_err_wen <= 1'b1;
                    3'b100: ee_cmd_reload <= 1'b1;
                    3'b000: ;
                    default: ee_err_ack <= 1'b1;
                endcase
            end
            if (ee_rd_done) ee_data_hi <= ee_rdata;
            if (ee_nack) ee_err_ack <= 1'b1;
            // a write of the data registers shows in them until the next read
            if (e_commit && (pend[S_EEDAT] || pend[S_EEDAT + 1])) begin
                if (pend[S_EEDAT]) ee_data_hi[7:0] <= sh[8*S_EEDAT +: 8];
                if (pend[S_EEDAT + 1]) ee_data_hi[15:8] <= sh[8*(S_EEDAT + 1) +: 8];
            end
            if (p_wr && ee_pdi_owns && p_addr[11:1] == 11'h284) begin
                if (!p_addr[0]) ee_data_hi[7:0] <= p_wdata; else ee_data_hi[15:8] <= p_wdata;
            end
            if (cfg_load) begin
                pdi_ctrl <= cfg_pdi_ctrl; pdi_cfg <= cfg_pdi_cfg; ext_cfg <= cfg_ext; alias_r <= cfg_alias;
            end

            // error counters stop at 0xFF
            for (i = 0; i < NP; i = i + 1) begin
                if (ev_invalid[i] && c_inv[i] != 8'hFF && !(e_commit && pend[S_CLR0])) c_inv[i] <= c_inv[i] + 8'd1;
                if (ev_rxerr[i] && c_rxe[i] != 8'hFF && !(e_commit && pend[S_CLR0])) c_rxe[i] <= c_rxe[i] + 8'd1;
                if (ev_fwderr[i] && c_fwd[i] != 8'hFF && !(e_commit && pend[S_CLR0])) c_fwd[i] <= c_fwd[i] + 8'd1;
                if (ev_lostlink[i] && c_lost[i] != 8'hFF && !(e_commit && pend[S_CLR3])) c_lost[i] <= c_lost[i] + 8'd1;
            end
            if (ev_puerr && c_pu != 8'hFF && !(e_commit && pend[S_CLR1])) c_pu <= c_pu + 8'd1;

            // events on a change of DL status and of AL status
            dl_status_q <= dl_status;
            if (dl_status_q != dl_status) ev_dl <= 1'b1;
            al_status_q <= al_status;
            if (al_status_q != al_status) ev_als <= 1'b1;

            // watchdogs: a tick is wd_div + 2 clock periods
            if (wd_tick) wd_pre <= wd_div + 16'd1; else wd_pre <= wd_pre - 16'd1;
            if (|sm_wd_trig) begin wd_c_pd <= 16'd0; wd_pd_run <= wd_pd_en; end
            else if (wd_tick && wd_pd_run) begin
                if (wd_c_pd + 16'd1 >= wd_t_pd) begin
                    wd_pd_run <= 1'b0; ev_wdpd <= 1'b1;
                    if (c_wdpd != 8'hFF) c_wdpd <= c_wdpd + 8'd1;
                end else wd_c_pd <= wd_c_pd + 16'd1;
            end
            if (!wd_pd_en) wd_pd_run <= 1'b0;
            if (pdi_access) begin wd_c_pdi <= 16'd0; wd_pdi_run <= 1'b1; end
            else if (wd_tick && wd_pdi_run) begin
                if (wd_c_pdi + 16'd1 >= wd_t_pdi) begin
                    wd_pdi_run <= 1'b0;
                    if (c_wdpdi != 8'hFF) c_wdpdi <= c_wdpdi + 8'd1;
                end else wd_c_pdi <= wd_c_pdi + 16'd1;
            end
            if (e_commit && pend[S_CLR2]) begin c_wdpd <= 8'd0; c_wdpdi <= 8'd0; end
        end
endmodule
`default_nettype wire
