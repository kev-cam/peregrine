// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
//
// AXI4 traffic for the test bench: a manager that makes write and read bursts and a
// subordinate that answers them, as clocked machines with $urandom (no constraint
// solver: PULP's own random manager and subordinate ask Verilator for one at every
// beat).  With STALL the valids and readys come and go at random; without it they
// are held, to see what a link carries when nothing else holds it back.

module axi_traffic_mgr #(
  parameter type req_t  = logic,
  parameter type rsp_t  = logic,
  parameter int unsigned MaxLen = 15
) (
  input  logic        clk_i,
  input  logic        rst_ni,
  input  logic        go_i,
  input  logic        stall_i,
  input  int unsigned n_wr_i,
  input  int unsigned n_rd_i,
  output req_t        req_o,
  input  rsp_t        rsp_i,
  output logic        done_o,
  output longint unsigned bits_o      // of AW, W, AR sent and B, R received
);
  typedef enum logic [1:0] {Idle, Addr, Data, Resp} st_e;
  st_e wst, rst;
  int unsigned wr_done, rd_done, wbeat, wlen;
  wire hold = stall_i && ($urandom % 4 == 0);

  assign done_o = (wr_done == n_wr_i) && (rd_done == n_rd_i);

  always @(posedge clk_i or negedge rst_ni)
    if (!rst_ni) begin
      req_o <= '0; wst <= Idle; rst <= Idle; wr_done <= 0; rd_done <= 0; wbeat <= 0; wlen <= 0; bits_o <= 0;
    end else begin
      // ---- writes
      case (wst)
        Idle: if (go_i && wr_done < n_wr_i && !hold) begin
          req_o.aw       <= '0;
          req_o.aw.id    <= $urandom;
          req_o.aw.addr  <= {$urandom} & ~32'h7;
          req_o.aw.len   <= $urandom % (MaxLen + 1);
          req_o.aw.size  <= 3'd3;
          req_o.aw.burst <= 2'b01;
          req_o.aw_valid <= 1'b1;
          wst <= Addr;
        end
        Addr: if (rsp_i.aw_ready) begin
          req_o.aw_valid <= 1'b0; wlen <= req_o.aw.len; wbeat <= 0; wst <= Data;
          bits_o <= bits_o + $bits(req_o.aw);
        end
        Data: begin
          if (req_o.w_valid && rsp_i.w_ready) begin
            bits_o <= bits_o + $bits(req_o.w);
            req_o.w_valid <= 1'b0;
            wbeat <= wbeat + 1;
            if (req_o.w.last) wst <= Resp;
            else if (!hold) begin
              req_o.w <= '0; req_o.w.data <= {$urandom, $urandom}; req_o.w.strb <= '1;
              req_o.w.last <= (wbeat + 1 == wlen); req_o.w_valid <= 1'b1;
            end
          end else if (!req_o.w_valid && !hold) begin
            req_o.w <= '0; req_o.w.data <= {$urandom, $urandom}; req_o.w.strb <= '1;
            req_o.w.last <= (wbeat == wlen); req_o.w_valid <= 1'b1;
          end
        end
        Resp: begin
          if (req_o.b_ready && rsp_i.b_valid) begin
            req_o.b_ready <= 1'b0; wr_done <= wr_done + 1; wst <= Idle;
            bits_o <= bits_o + $bits(rsp_i.b);
          end else if (!hold) req_o.b_ready <= 1'b1;
        end
      endcase
      // ---- reads
      case (rst)
        Idle: if (go_i && rd_done < n_rd_i && !hold) begin
          req_o.ar       <= '0;
          req_o.ar.id    <= $urandom;
          req_o.ar.addr  <= {$urandom} & ~32'h7;
          req_o.ar.len   <= $urandom % (MaxLen + 1);
          req_o.ar.size  <= 3'd3;
          req_o.ar.burst <= 2'b01;
          req_o.ar_valid <= 1'b1;
          rst <= Addr;
        end
        Addr: if (rsp_i.ar_ready) begin
          req_o.ar_valid <= 1'b0; rst <= Data;
          bits_o <= bits_o + $bits(req_o.ar);
        end
        Data: begin
          if (req_o.r_ready && rsp_i.r_valid) begin
            bits_o <= bits_o + $bits(rsp_i.r);
            if (rsp_i.r.last) begin req_o.r_ready <= 1'b0; rd_done <= rd_done + 1; rst <= Idle; end
            else req_o.r_ready <= !hold;
          end else req_o.r_ready <= !hold;
        end
        default: rst <= Idle;
      endcase
    end
endmodule

module axi_traffic_sub #(
  parameter type req_t  = logic,
  parameter type rsp_t  = logic,
  parameter int unsigned IdWidth = 3
) (
  input  logic  clk_i,
  input  logic  rst_ni,
  input  logic  stall_i,
  input  req_t  req_i,
  output rsp_t  rsp_o
);
  logic [IdWidth-1:0] aw_ids [$];       // writes whose address has come
  int unsigned        w_done;           // write bursts whose last beat has come and that have no answer yet
  logic [IdWidth-1:0] ar_ids [$];
  logic [7:0]         ar_lens [$];
  int unsigned        rbeat;
  wire hold = stall_i && ($urandom % 4 == 0);

  always @(posedge clk_i or negedge rst_ni)
    if (!rst_ni) begin
      rsp_o <= '0; w_done <= 0; rbeat <= 0; aw_ids.delete(); ar_ids.delete(); ar_lens.delete();
    end else begin
      // addresses and write data are taken as they come
      rsp_o.aw_ready <= !hold;
      rsp_o.w_ready  <= !hold;
      rsp_o.ar_ready <= !hold;
      if (req_i.aw_valid && rsp_o.aw_ready) aw_ids.push_back(req_i.aw.id);
      if (req_i.ar_valid && rsp_o.ar_ready) begin ar_ids.push_back(req_i.ar.id); ar_lens.push_back(req_i.ar.len); end

      // a write is answered when its address and its last beat are both there
      if (rsp_o.b_valid && req_i.b_ready) begin
        rsp_o.b_valid <= 1'b0; void'(aw_ids.pop_front());
        w_done <= w_done - 1 + ((req_i.w_valid && rsp_o.w_ready && req_i.w.last) ? 1 : 0);
      end else begin
        if (req_i.w_valid && rsp_o.w_ready && req_i.w.last) w_done <= w_done + 1;
        if (!rsp_o.b_valid && w_done != 0 && aw_ids.size() != 0 && !hold) begin
          rsp_o.b <= '0; rsp_o.b.id <= aw_ids[0]; rsp_o.b_valid <= 1'b1;
        end
      end

      // read data: as many beats as were asked for
      if (rsp_o.r_valid && req_i.r_ready) begin
        rsp_o.r_valid <= 1'b0;
        if (rsp_o.r.last) begin void'(ar_ids.pop_front()); void'(ar_lens.pop_front()); rbeat <= 0; end
        else rbeat <= rbeat + 1;
      end else if (!rsp_o.r_valid && ar_ids.size() != 0 && !hold) begin
        rsp_o.r <= '0; rsp_o.r.id <= ar_ids[0]; rsp_o.r.data <= {$urandom, $urandom};
        rsp_o.r.last <= (rbeat == ar_lens[0]); rsp_o.r_valid <= 1'b1;
      end
    end
endmodule
