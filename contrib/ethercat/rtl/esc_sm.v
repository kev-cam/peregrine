// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// One SyncManager.
//
// It guards a range of the process memory that the EtherCAT side and the
// application side (PDI) exchange data through, one of them writing and the
// other reading.  Two modes:
//   buffered   three buffers of the range's length, the range itself and the
//              two after it.  The writer always has a free one; the reader
//              always gets the newest that was written whole.  Neither waits.
//   mailbox    one buffer and a handshake: the writer may write only when it
//              is empty, the reader may read only when it is full.
// An access has to begin at the range's first byte, which opens the buffer,
// and ends it at its last byte.  What the EtherCAT side ends takes effect only
// when its frame has ended without error (e_commit).
`default_nettype none
module esc_sm (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [15:0] start,       // 0x0800+8n
    input  wire [15:0] len,         // 0x0802+8n
    input  wire [7:0]  ctrl,        // 0x0804+8n
    input  wire        act,         // enabled by the master and not deactivated by the PDI
    // EtherCAT side: a read and a write may come in one cycle, at addresses of
    // their own.  A SyncManager is the master's to read or to write, never both.
    input  wire [15:0] e_raddr,
    input  wire        e_rd,
    output wire        e_rhit,      // the address is this SyncManager's
    output wire        e_rok,       // and the read is allowed
    output wire [1:0]  e_rbuf,      // which of the three buffers it is from
    input  wire [15:0] e_waddr,
    input  wire        e_wr,
    output wire        e_whit,
    output wire        e_wok,
    output wire [1:0]  e_wbuf,
    input  wire        e_commit,    // the frame ended well
    input  wire        e_discard,   // the frame ended badly
    // application side
    input  wire [15:0] p_addr,
    input  wire        p_rd,
    input  wire        p_wr,
    output wire        p_hit,
    output wire        p_ok,
    output wire [1:0]  p_buf,
    output wire [7:0]  status,      // 0x0805+8n
    output wire        ev_ecat,     // to the ECAT event request register
    output wire        ev_pdi,      // to the AL event request register
    output reg         wd_trig,     // one cycle: a write by the master that restarts the watchdog
    output reg         wr_evt       // one cycle: the master's write took effect
);
    wire mbx  = (ctrl[1:0] == 2'b10);
    wire wdir = ctrl[2];                    // 1: the master writes, the PDI reads
    wire [15:0] er_rel = e_raddr - start;
    wire [15:0] ew_rel = e_waddr - start;
    wire [15:0] e_rel = wdir ? ew_rel : er_rel;          // of the kind of access that is the master's here
    wire [15:0] p_rel = p_addr - start;
    wire        on    = act && (len != 16'd0);
    // the two buffers after the range are this SyncManager's too: nothing
    // may be read or written there by its address
    wire [17:0] span  = mbx ? {2'd0, len} : ({2'd0, len} + {1'b0, len, 1'b0});
    wire        e_in  = on && ((wdir ? e_waddr : e_raddr) >= start) && (e_rel < len);
    wire        p_in  = on && (p_addr >= start) && (p_rel < len);
    assign e_rhit = on && (e_raddr >= start) && ({2'd0, er_rel} < span);
    assign e_whit = on && (e_waddr >= start) && ({2'd0, ew_rel} < span);
    assign p_hit = on && (p_addr >= start) && ({2'd0, p_rel} < span);
    wire e_first = (e_rel == 16'd0);
    wire p_first = (p_rel == 16'd0);
    wire e_last  = (e_rel == len - 16'd1);
    wire p_last  = (p_rel == len - 16'd1);

    reg [1:0] nbuf, rbuf, wbuf;
    reg       nvalid, rlock, mfull, irq_w, irq_r;
    reg       e_open, e_done, e_began, p_open;

    // the EtherCAT side
    wire e_acc = wdir ? e_wr : e_rd;
    wire e_start_ok = wdir ? (mbx ? (!mfull && !e_done) : 1'b1)
                           : (mbx ? (mfull && !e_done)  : nvalid);
    wire e_acc_ok = e_in && e_acc && (e_first ? e_start_ok : e_open);
    assign e_rok  = !wdir && e_acc_ok;
    assign e_wok  = wdir && e_acc_ok;
    assign e_rbuf = mbx ? 2'd0 : (e_first ? nbuf : rbuf);
    assign e_wbuf = mbx ? 2'd0 : wbuf;

    // the application side
    wire p_is_w = p_wr && !wdir, p_is_r = p_rd && wdir;
    wire p_start_ok = wdir ? (mbx ? mfull : nvalid) : (mbx ? !mfull : 1'b1);
    wire p_acc_ok = p_in && (p_is_w || p_is_r) && (p_first ? p_start_ok : p_open);
    assign p_ok  = p_acc_ok;
    assign p_buf = mbx ? 2'd0 : wdir ? (p_first ? nbuf : rbuf) : wbuf;

    assign status = {wdir ? e_open : p_open, wdir ? p_open : e_open,
                     mbx ? 2'b00 : (nvalid ? nbuf : 2'b11), mbx & mfull, 1'b0, irq_r, irq_w};
    assign ev_ecat = ctrl[4] & (wdir ? irq_r : irq_w);
    assign ev_pdi  = ctrl[5] & (wdir ? irq_w : irq_r);

    // a buffer that is neither the newest nor the one being read
    function [1:0] free_buf(input [1:0] n, input [1:0] r, input lock);
        begin
            if (n != 2'd0 && !(lock && r == 2'd0)) free_buf = 2'd0;
            else if (n != 2'd1 && !(lock && r == 2'd1)) free_buf = 2'd1;
            else free_buf = 2'd2;
        end
    endfunction

    // what happens this cycle
    wire rd_open  = wdir ? (p_acc_ok && p_first) : (e_acc_ok && e_first);     // the reader opens
    wire rd_close = wdir ? (p_acc_ok && p_last)
                         : (e_commit && (e_done || (e_acc_ok && e_last)));    // the reader has finished
    wire rd_drop  = !wdir && (e_commit || e_discard);                         // the master's read is over
    wire wr_close = wdir ? (e_commit && (e_done || (e_acc_ok && e_last)))
                         : (p_acc_ok && p_last);                              // the writer has finished
    wire       lock_n = rd_open ? 1'b1 : (rd_close || rd_drop) ? 1'b0 : rlock;
    wire [1:0] rbuf_n = rd_open ? nbuf : rbuf;

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            nbuf <= 2'd0; rbuf <= 2'd0; wbuf <= 2'd0; nvalid <= 1'b0; rlock <= 1'b0; mfull <= 1'b0;
            irq_w <= 1'b0; irq_r <= 1'b0; e_open <= 1'b0; e_done <= 1'b0; e_began <= 1'b0; p_open <= 1'b0;
            wd_trig <= 1'b0; wr_evt <= 1'b0;
        end else if (!on) begin
            nbuf <= 2'd0; rbuf <= 2'd0; wbuf <= 2'd0; nvalid <= 1'b0; rlock <= 1'b0; mfull <= 1'b0;
            irq_w <= 1'b0; irq_r <= 1'b0; e_open <= 1'b0; e_done <= 1'b0; e_began <= 1'b0; p_open <= 1'b0;
            wd_trig <= 1'b0; wr_evt <= 1'b0;
        end else begin
            wd_trig <= 1'b0; wr_evt <= 1'b0;
            rlock <= lock_n; rbuf <= rbuf_n;

            // the master's access, within its frame
            if (e_acc_ok) begin
                if (e_first) e_began <= 1'b1;
                if (e_last) begin e_done <= 1'b1; e_open <= 1'b0; end
                else if (e_first) e_open <= 1'b1;
            end
            if (e_commit || e_discard) begin e_open <= 1'b0; e_done <= 1'b0; e_began <= 1'b0; end

            // the application's access
            if (p_acc_ok) begin
                if (p_last) p_open <= 1'b0;
                else if (p_first) p_open <= 1'b1;
            end

            // the first byte read takes the writer's event away, the first
            // byte written the reader's
            if (wdir) begin
                if (p_acc_ok && p_first) irq_w <= 1'b0;
                if (e_commit && (e_began || (e_acc_ok && e_first))) irq_r <= 1'b0;
            end else begin
                if (e_commit && (e_began || (e_acc_ok && e_first))) irq_w <= 1'b0;
                if (p_acc_ok && p_first) irq_r <= 1'b0;
            end

            if (rd_close) begin
                irq_r <= 1'b1;
                if (mbx) mfull <= 1'b0;
            end
            if (wr_close) begin
                irq_w <= 1'b1;
                if (mbx) mfull <= 1'b1;
                else begin
                    nbuf <= wbuf; nvalid <= 1'b1;
                    wbuf <= free_buf(wbuf, rbuf_n, lock_n);
                end
                if (wdir) begin wr_evt <= 1'b1; wd_trig <= ctrl[6]; end
            end
        end
endmodule
`default_nettype wire
