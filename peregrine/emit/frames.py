# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Emit the frames: what a connection sends its data in, checks, and sends
again (frames.py has what a frame is).

  <name>_ftx    a lane's frames, as the words its serializer takes
  <name>_frx    finds the frames in the blocks a lane's repair gives, and
                checks each
  <name>_conn   one end of a connection: the rows it sends and keeps, the
                rows it takes, which lanes carry them
  <name>_net_tb two ends and the lanes between them, in logic alone: the
                serializers and the repair logic are the IP's, and the lines
                and the matchers are stood in for by something that turns
                bits over

All of it is logic, and none of it depends on how the lanes are made.
"""

from .. import frames
from ..repair import NOISE_BITS as _NOISE_BITS
from .vams import _fs, _header, num


def frame_blocks(design, out):
    """Add the frames' blocks and their testbench to `out` ({file: text})."""
    s = design.spec
    n = s.name
    lay = frames.layout(s.repair, s.frame, s.crc, s.window, s.power)
    g = frames.gauge(s)
    fb = int(s.frame).bit_length()          # bits of a frame's count of blocks repaired
    f = frames.fields(lay)
    nl, nd = s.lanes, s.lanes - s.spares
    w = s.word
    tree = s.ser == "tree"
    P, H, C, F, S = lay["payload"], lay["header"], lay["crc"], lay["bits"], lay["seq"]
    N, M = lay["kept"], lay["numbers"]
    nw, nwb = F // w, s.repair // w
    xb = -(-58 // s.repair)                 # blocks kept before a frame, for the 58 bits its unscrambling wants
    v = dict(n=n, w=w, wm1=w - 1, p=P, pm1=P - 1, h=H, hm1=H - 1, c=C, cm1=C - 1, cm2=C - 2, f=F, fm1=F - 1,
             ph=P + H, phm1=P + H - 1, poly=frames.POLYS[C], nw=nw, first=nw - nwb, b=s.frame, nd=s.repair,
             dm1=s.repair - 1, nb=s.block, s=S, sm1=S - 1, kept=N, m=M, nl=nl, nlm1=nl - 1, ndl=nd,
             rp=nd * P, rpm1=nd * P - 1, np=nl * P, npm1=nl * P - 1, nh=nl * H, nhm1=nl * H - 1,
             rqm1=2 * nl - 1, keepm1=N * nd * P - 1, hold=s.window - 1, settle=2 * s.window + 2,
             tmo=(3 * lay["line"]) // 2, window=s.window,
             xm1=F + 57, p58=P + 58, p19=P + 19, ph58=P + H + 58,
             xb=xb, xpl="" if xb == 1 else "s", xare="is" if xb == 1 else "are", wnm1=F + xb * s.repair - 1,
             e=xb * s.repair, eph=xb * s.repair + P + H, e39=xb * s.repair - 39, e58=xb * s.repair - 58,
             ep=xb * s.repair + P, ep39=xb * s.repair + P - 39, ep58=xb * s.repair + P - 58,
             ck="tclk" if tree else "clk", edge="negedge tclk" if tree else "posedge clk",
             how=("tclk is the serializer's word clock: a word is taken on its rising edge, and the next\n"
                  "// is put there on the falling one." if tree else
                  "clk is the serializer's, at the bit rate: tnext is high in the clock after a word was\n"
                  "// taken, and the next is put there then."),
             seq_lo=f["seq"][0], ack_lo=f["ack"][0], ack_hi=f["ack"][0] + S - 1, nak=f["nak"][0],
             lok=f["lok"][0], act=f["act"][0], st_lo=f["st"][0], st_hi=f["st"][0] + 1,
             pw_lo=f["pw"][0], pw_hi=f["pw"][0] + lay["pw"] - 1, pwm1=lay["pw"] - 1, pwb=lay["pw"], top=s.power,
             pwin=g["rows"], phi=g["phi"], plo=g["plo"], rhi=g["rhi"], rlo=g["rlo"], fb=fb, fbm1=fb - 1,
             nfb=nl * fb, nfbm1=nl * fb - 1, share="%.2g" % (100.0 * g["repaired"]), pblocks=g["blocks"],
             low="%.3g" % (100.0 * frames.swing_at(0, s.power)),
             step="%.2g" % (100.0 * (1.0 - frames.swing_at(s.power - 1, s.power))) if s.power else "0")
    v["pwnote"] = ("""//
// The swing.  This end asks a swing of the other end's drivers, as a code in
// its frames' headers (ask): %(top)d is the swing as designed, each code down
// %(step)s%% less, 0 is %(low)s%% of it.  Over PWIN rows it counts two things: the
// blocks in which the repair turned a bit over, on the lanes that carry data
// (rfix: each lane's count for its last frame, from its %(n)s_frx), and the
// rows it could not take.  More blocks repaired than RHI, and it asks one
// code more; more rows than PHI, PUP codes more; fewer blocks than RLO and
// fewer rows than PLO, one code less.  RHI is what lanes as wrong as they may
// be have repaired (%(share)s%% of their blocks, %(pblocks)d in PWIN rows), and PHI the
// rows that may be sent again.  The first PDEAD rows after a change are not
// counted: the swing and the expected waveforms' gain are on their way.  If
// it loses a lane's frames altogether it asks PUP codes more at once.  What
// the other end asks comes out on swing, for this end's drivers.""" % v) if s.power else """//
// swing and ask are a code for the drivers' swing, which this connection does
// not turn down: both stay 0, and rfix (each lane's count of the blocks
// repaired in its last frame) is not looked at."""
    v["pwparams"] = ("""  parameter integer PWIN = %(pwin)d;
  parameter integer PHI = %(phi)d;
  parameter integer PLO = %(plo)d;
  parameter integer RHI = %(rhi)d;
  parameter integer RLO = %(rlo)d;
  parameter integer PUP = 2;
  parameter integer PDEAD = 4;
""" % v) if s.power else ""
    v["pwkick"] = """    if (kick != kicked) begin
      // a lane's frames were lost: more swing asked for at once
      kicked = kick;
      ask_r = (ask_r + PUP > %(top)d) ? %(top)d : ask_r + PUP;
      prow = -PDEAD;
      plost = 0;
      pfix = 0;
    end
""" % v if s.power else ""
    v["pwcount"] = """        // the swing asked of the other end
        if (prow >= 0) begin
          if (!ok && miss && !nak) plost = plost + 1;
          for (rk = 0; rk < %(nl)d; rk = rk + 1) if (act_r[rk] && got[rk]) begin
            for (ri = 0; ri < %(fb)d; ri = ri + 1) fw[ri] = rfix[rk * %(fb)d + ri];
            pfix = pfix + fw;
          end
        end
        prow = prow + 1;
        if (prow >= PWIN) begin
          if (plost > PHI) ask_r = (ask_r + PUP > %(top)d) ? %(top)d : ask_r + PUP;
          else if (pfix > RHI) ask_r = (ask_r < %(top)d) ? ask_r + 1 : %(top)d;
          else if (plost < PLO && pfix < RLO && ask_r > 0) ask_r = ask_r - 1;
          prow = -PDEAD;
          plost = 0;
          pfix = 0;
        end
""" % v if s.power else ""

    out[n + "_ftx.v"] = _header(design, (n + "_ftx", "a lane's frames, for its serializer"), "Digital") + """`timescale 1fs/1fs

// Makes a lane's frames and gives them to its serializer a word at a time.
// A frame is %(b)d repair blocks: %(f)d bits, of which the first %(p)d are the
// payload (pay), the next %(h)d the header (hdr) and the last %(c)d a check.
//
// The payload and the header are scrambled: each bit is XORed with the bits
// sent 39 and 58 before it (x^58 + x^39 + 1, the frames' bits counted, the
// check with them), so that the line has no long runs and no two frames are
// alike on it whatever the data is; the repair finds its blocks by that.  The
// lanes start from different bits (SEED), and then never send the same.  The
// check is a CRC of the bits as sent (polynomial %(c)d'h%(poly)x: the register
// starts all ones and its complement is sent, the highest bit first), so a
// wrong bit on the line is one wrong bit to it.
//
// %(how)s
// A frame is made when the last word of the one before has gone, from what
// pay and hdr then are; soon is high while that last block goes, which is
// when the connection's end (%(n)s_conn) makes the next row.  The first frame
// begins a block after the start: the serializer counts its blocks from the
// start, and a frame is whole blocks.
module %(n)s_ftx (%(ck)s, tnext, tdata, pay, hdr, soon);
  input %(ck)s, tnext;
  output [%(wm1)d:0] tdata;
  input [%(pm1)d:0] pay;
  input [%(hm1)d:0] hdr;
  output soon;
  parameter integer SEED = 1;                 // where the lane's scrambling starts: each lane its own
  reg [%(xm1)d:0] fr = 0;                     // the 58 bits before the frame, and the frame
  reg [%(wm1)d:0] td = 0;
  reg [%(cm1)d:0] crc;
  reg [22:0] l;
  reg soon_r = 1'b1, fb;
  integer k = %(first)d, i;
  assign tdata = td;
  assign soon = soon_r;
  initial begin
    l = SEED;
    for (i = 0; i < 58; i = i + 1) begin
      fr[%(f)d + i] = l[22] ^ l[17];
      l = {l[21:0], l[22] ^ l[17]};
    end
  end
  always @(%(edge)s) if (tnext) begin
    if (k == %(nw)d - 1) begin
      for (i = 0; i < 58; i = i + 1) fr[i] = fr[%(f)d + i];
      for (i = 0; i < %(p)d; i = i + 1) fr[58 + i] = pay[i] ^ fr[19 + i] ^ fr[i];
      for (i = 0; i < %(h)d; i = i + 1) fr[%(p58)d + i] = hdr[i] ^ fr[%(p19)d + i] ^ fr[%(p)d + i];
      crc = {%(c)d{1'b1}};
      for (i = 0; i < %(ph)d; i = i + 1) begin
        fb = crc[%(cm1)d] ^ fr[58 + i];
        crc = {crc[%(cm2)d:0], 1'b0};
        if (fb) crc = crc ^ %(c)d'h%(poly)x;
      end
      for (i = 0; i < %(c)d; i = i + 1) fr[%(ph58)d + i] = ~crc[%(cm1)d - i];
      k = 0;
      soon_r <= 1'b0;
    end else begin
      k = k + 1;
      if (k == %(first)d) soon_r <= 1'b1;
    end
    for (i = 0; i < %(w)d; i = i + 1) td[i] = fr[58 + k * %(w)d + i];
  end
endmodule
""" % v

    out[n + "_frx.v"] = _header(design, (n + "_frx", "a lane's frames, found and checked"), "Digital") + """`timescale 1fs/1fs

// Finds the frames in the blocks the lane's repair gives (%(n)s_fix: fdata with
// fvalid, taken on bclk's falling edge) and checks each.  The last %(b)d blocks
// are a frame if their check (the CRC of %(n)s_ftx, of the bits as they were
// sent) comes out.  Its payload and header are then unscrambled: each bit
// XORed with those 39 and 58 before it, for which the %(xb)d block%(xpl)s before the
// frame %(xare)s kept too.
//
// Until the frames are found every block is tried as a frame's last.  Where
// one checks, the next is tried %(b)d blocks on, and LOCK of them right one
// after another are the frames (sync).  They are lost again after LOSE wrong
// ones together, or when the repair loses its blocks (flock low).
//
// For each frame done changes, with good saying that it checked and the one
// before it did: a frame after a wrong one may be unscrambled with wrong bits,
// and is not taken (the row it belongs to is sent again in any case).  pay
// and hdr are the last good frame's.  While the frames are not found done
// changes about once a frame's time, with good low.
//
// nfix is how many of the frame's blocks the repair turned a bit over in
// (fixed, with each block), whether the frame checked or not: the connection
// goes by it for the swing it asks.  (Of the blocks since the frame before,
// which are the frame's own once the frames are found.)
module %(n)s_frx (bclk, fdata, fvalid, fixed, flock, pay, hdr, good, sync, done, nfix);
  input bclk, fvalid, fixed, flock;
  input [%(dm1)d:0] fdata;
  output [%(pm1)d:0] pay;
  output [%(hm1)d:0] hdr;
  output good, sync, done;
  output [%(fbm1)d:0] nfix;
  parameter integer LOCK = 2;
  parameter integer LOSE = 4;
  reg [%(wnm1)d:0] win = 0;                   // the frame, and the %(xb)d block%(xpl)s before it in the low bits
  reg [%(pm1)d:0] pay_r = 0;
  reg [%(hm1)d:0] hdr_r = 0;
  reg [%(cm1)d:0] crc;
  reg [%(fbm1)d:0] nfix_r = 0;
  reg good_r = 1'b0, sync_r = 1'b0, done_r = 1'b0, prev = 1'b0, fb, ok;
  integer cnt = 0, run = 0, miss = 0, slid = 0, fx = 0, i;
  assign nfix = nfix_r;
  assign pay = pay_r;
  assign hdr = hdr_r;
  assign good = good_r;
  assign sync = sync_r;
  assign done = done_r;
  always @(negedge bclk) begin
    if (flock !== 1'b1) begin
      if (sync_r) begin
        good_r <= 1'b0;
        done_r <= ~done_r;
      end
      sync_r <= 1'b0;
      cnt = 0; run = 0; miss = 0; slid = 0; fx = 0;
    end else if (fvalid === 1'b1) begin
      win = {fdata, win[%(wnm1)d:%(nd)d]};
      cnt = cnt + 1;
      if (fixed === 1'b1) fx = fx + 1;
      if (cnt >= %(b)d) begin
        crc = {%(c)d{1'b1}};
        for (i = 0; i < %(ph)d; i = i + 1) begin
          fb = crc[%(cm1)d] ^ win[%(e)d + i];
          crc = {crc[%(cm2)d:0], 1'b0};
          if (fb) crc = crc ^ %(c)d'h%(poly)x;
        end
        ok = 1'b1;
        for (i = 0; i < %(c)d; i = i + 1) if (win[%(eph)d + i] !== ~crc[%(cm1)d - i]) ok = 1'b0;
        if (sync_r || ok) begin
          // a frame, or where one should be
          cnt = 0; slid = 0;
          nfix_r <= fx;
          fx = 0;
          if (ok) begin
            miss = 0;
            run = run + 1;
            if (!sync_r && run >= LOCK) sync_r <= 1'b1;
          end else begin
            run = 0;
            miss = miss + 1;
            if (miss >= LOSE) sync_r <= 1'b0;
          end
          if (ok && prev && (sync_r || run >= LOCK)) begin
            good_r <= 1'b1;
            for (i = 0; i < %(p)d; i = i + 1) pay_r[i] <= win[%(e)d + i] ^ win[%(e39)d + i] ^ win[%(e58)d + i];
            for (i = 0; i < %(h)d; i = i + 1)
              hdr_r[i] <= win[%(ep)d + i] ^ win[%(ep39)d + i] ^ win[%(ep58)d + i];
          end else
            good_r <= 1'b0;
          prev = ok;
          done_r <= ~done_r;
        end else begin
          // not a frame: try again with the next block
          run = 0;
          prev = 1'b0;
          cnt = %(b)d - 1;
          fx = 0;
          slid = slid + 1;
          if (slid >= %(b)d) begin
            slid = 0;
            good_r <= 1'b0;
            done_r <= ~done_r;
          end
        end
      end
    end
  end
endmodule
""" % v

    out[n + "_conn.v"] = _header(design, (n + "_conn", "one end of a connection"), "Digital") + """`timescale 1fs/1fs

// One end of a connection of %(nl)d lanes, each a line out and a line in, of
// which %(ndl)d carry the data and the others are to spare.
//
// Sending.  A row is %(ndl)d payloads of %(p)d bits, one for each lane that
// carries data, under one number (seq).  When the first lane's frame is in its
// last block (soon) the next row is made: a new one, taken from sdata (stake
// then changes, and the next data is wanted there), or one sent before.  The
// last %(kept)d rows sent are kept until the other end has them.  Its frames say
// which row it waits for (ack: it has all before) and whether rows have gone
// by since that it could not take (nak).  On a nak the rows are sent again
// from that one, on every lane, and no nak is heard for the next HOLD rows:
// those were on their way.  With %(kept)d rows kept and none acknowledged it
// goes back to the oldest without being asked.
//
// Receiving.  Each lane's frames come from its %(n)s_frx (done changes for
// each; good, the header, the payload).  When every lane whose frames are
// found has given one, or after TMO clocks, the row is looked at: it is taken
// (ddata, with dvalid high for a clock) if every lane that carries data gave
// a good frame of a data row with the number waited for.  A row that is
// short of that, or ahead of the number, sets nak until the row waited for
// comes; one already taken is passed over.
//
// The lanes.  A lane works when this end's receiver has found its frames
// (rsync) and the other end says the same of its own (lok in the header).
// In training (st 0) both ends send frames with no data; when the lanes that
// work have been the same for SETTLE rows and are enough, they are the map,
// and the first %(ndl)d of them carry data (act): st 1.  When the other end
// is out of training too, with the same lanes carrying data, the rows begin:
// st 2 (up).  If a lane of the map stops working, or the other end goes back
// to training, this end does too, and the lanes are chosen again.  The rows'
// numbers and the rows kept go on through that: nothing is lost by it.
%(pwnote)s
module %(n)s_conn (soon, clk, sdata, stake, ddata, dvalid, tpay, thdr, rpay, rhdr, rgood, rsync, rdone, rfix,
                   up, map, again, lost, swing, ask);
  input soon, clk;
  input [%(rpm1)d:0] sdata;
  output stake;
  output [%(rpm1)d:0] ddata;
  output dvalid;
  output [%(npm1)d:0] tpay;
  output [%(nhm1)d:0] thdr;
  input [%(npm1)d:0] rpay;
  input [%(nhm1)d:0] rhdr;
  input [%(nlm1)d:0] rgood, rsync, rdone;
  input [%(nfbm1)d:0] rfix;                    // blocks repaired in each lane's last frame: %(fb)d bits a lane
  output up;
  output [%(nlm1)d:0] map;
  output again, lost;                         // change when rows are sent again, and when a row is not taken
  output [%(pwm1)d:0] swing, ask;
  parameter integer HOLD = %(hold)d;
  parameter integer SETTLE = %(settle)d;
  parameter integer TMO = %(tmo)d;
%(pwparams)s  // sending
  reg [1:0] st = 2'd0;
  reg [%(nlm1)d:0] map_r = 0, act_r = 0, cand = 0, last = 0;
  reg [%(sm1)d:0] base = 0, nxt = 0, snd = 0, sq = 0, tick = 0;
  reg [%(keepm1)d:0] keep = 0;                // the rows sent and not yet acknowledged
  reg [%(rpm1)d:0] row = 0;
  reg [%(npm1)d:0] tpay_r = 0;
  reg [%(nhm1)d:0] thdr_r = 0;
  reg [%(hm1)d:0] hv, hw;
  reg stake_r = 1'b0, again_r = 1'b0, kick = 1'b0, kicked = 1'b0;
  integer hold = 0, stable = 0, wslot = 0, rslot, out, gap, nup, slot, i, k;
  // receiving
  reg [%(sm1)d:0] e = 0, pack = 0;
  reg [1:0] pst = 2'd0;
  reg [%(nlm1)d:0] plok = 0, pact = 0, pin = 0, got = 0, seen = 0, tog;
  reg [%(rpm1)d:0] ddata_r = 0;
  reg nak = 1'b0, pnak = 1'b0, pany = 1'b0, dvalid_r = 1'b0, lost_r = 1'b0, ok, miss, first;
  integer timer = 0, ahead, rslt, ri, rk, prow = 0, plost = 0, pfix = 0;
  reg [%(fbm1)d:0] fw;
  reg [%(pwm1)d:0] swing_r = %(top)d, ask_r = %(top)d;
  assign stake = stake_r;
  assign again = again_r;
  assign tpay = tpay_r;
  assign thdr = thdr_r;
  assign ddata = ddata_r;
  assign dvalid = dvalid_r;
  assign lost = lost_r;
  assign up = (st == 2'd2);
  assign map = map_r;
  assign swing = swing_r;
  assign ask = ask_r;

  always @(posedge soon) begin
    tick = tick + 1;
    // which lanes
    if (st == 2'd0) begin
      cand = rsync & plok;
      nup = 0;
      for (k = 0; k < %(nl)d; k = k + 1) if (cand[k]) nup = nup + 1;
      if (cand == last && nup >= %(ndl)d) stable = stable + 1; else stable = 0;
      last = cand;
      if (stable >= SETTLE) begin
        map_r = cand;
        act_r = 0;
        nup = 0;
        for (k = 0; k < %(nl)d; k = k + 1) if (cand[k] && nup < %(ndl)d) begin
          act_r[k] = 1'b1;
          nup = nup + 1;
        end
        st = 2'd1;
      end
    end else if ((rsync & plok & map_r) != map_r || (st == 2'd2 && pany && pst == 2'd0)) begin
      if (st == 2'd2 && (rsync & map_r) != map_r) kick = ~kick;     // a lane this end lost: it may want more swing
      st = 2'd0;
      stable = 0;
    end else if (st == 2'd1 && (pin & map_r) == map_r) begin
      if ((pact & map_r) == act_r) st = 2'd2;
      else begin
        st = 2'd0;
        stable = 0;
      end
    end
    // which row
    if (st == 2'd2) begin
      out = nxt - base;
      if (out < 0) out = out + %(m)d;
      gap = pack - base;
      if (gap < 0) gap = gap + %(m)d;
      if (pany && gap >= 1 && gap <= out) begin
        base = pack;                          // the other end has the rows before
        out = out - gap;
      end
      if (hold > 0) hold = hold - 1;
      else if (pnak && out > 0) begin
        snd = base;
        hold = HOLD;
        again_r <= ~again_r;
      end
      gap = snd - base;
      if (gap < 0) gap = gap + %(m)d;
      if (gap > out) begin                   // what was being sent again has been acknowledged meanwhile
        snd = base;
        gap = 0;
      end
      if (gap == out && out >= %(kept)d) begin
        snd = base;
        gap = 0;
        hold = HOLD;
        again_r <= ~again_r;
      end
      if (gap == out) begin
        row = sdata;
        for (i = 0; i < %(rp)d; i = i + 1) keep[wslot * %(rp)d + i] = sdata[i];
        wslot = (wslot == %(kept)d - 1) ? 0 : wslot + 1;
        sq = nxt;
        nxt = nxt + 1;
        snd = nxt;
        stake_r <= ~stake_r;
      end else begin
        rslot = wslot - (out - gap);
        if (rslot < 0) rslot = rslot + %(kept)d;
        for (i = 0; i < %(rp)d; i = i + 1) row[i] = keep[rslot * %(rp)d + i];
        sq = snd;
        snd = snd + 1;
      end
    end else begin
      row = 0;
      sq = tick;                              // so that the frames of training are not all alike
    end
    // the frames
    slot = 0;
    for (k = 0; k < %(nl)d; k = k + 1) begin
      if (st == 2'd2 && act_r[k]) begin
        for (i = 0; i < %(p)d; i = i + 1) tpay_r[k * %(p)d + i] = row[slot * %(p)d + i];
        slot = slot + 1;
      end else
        for (i = 0; i < %(p)d; i = i + 1) tpay_r[k * %(p)d + i] = 1'b0;
      hv = 0;
      hv[%(sm1)d:0] = sq;
      hv[%(ack_hi)d:%(ack_lo)d] = e;
      hv[%(nak)d] = nak;
      hv[%(lok)d] = rsync[k];
      hv[%(act)d] = (st != 2'd0) && act_r[k];
      hv[%(st_hi)d:%(st_lo)d] = st;
      hv[%(pw_hi)d:%(pw_lo)d] = ask_r;
      for (i = 0; i < %(h)d; i = i + 1) thdr_r[k * %(h)d + i] = hv[i];
    end
  end

  always @(posedge clk) begin
    dvalid_r <= 1'b0;
%(pwkick)s    tog = rdone ^ seen;
    seen = rdone;
    got = got | tog;
    timer = timer + 1;
    if ((got != 0 && (rsync & ~got) == 0) || timer >= TMO) begin
      timer = 0;
      // what the frames say of the other end
      first = 1'b1;
      for (rk = 0; rk < %(nl)d; rk = rk + 1) begin
        if (got[rk] && rgood[rk]) begin
          for (ri = 0; ri < %(h)d; ri = ri + 1) hw[ri] = rhdr[rk * %(h)d + ri];
          plok[rk] = hw[%(lok)d];
          pact[rk] = hw[%(act)d];
          pin[rk] = (hw[%(st_hi)d:%(st_lo)d] != 2'd0);
          if (first) begin
            pack = hw[%(ack_hi)d:%(ack_lo)d];
            pnak = hw[%(nak)d];
            pst = hw[%(st_hi)d:%(st_lo)d];
            swing_r <= (hw[%(pw_hi)d:%(pw_lo)d] > %(top)d) ? %(top)d : hw[%(pw_hi)d:%(pw_lo)d];
            pany = 1'b1;
            first = 1'b0;
          end
        end else if (!rsync[rk]) begin
          plok[rk] = 1'b0;
          pin[rk] = 1'b0;
        end
      end
      // the row
      if (st == 2'd2) begin
        ok = 1'b1;
        miss = 1'b0;
        for (rk = 0; rk < %(nl)d; rk = rk + 1) if (act_r[rk]) begin
          if (!(got[rk] && rgood[rk])) begin
            ok = 1'b0;
            miss = 1'b1;
          end else begin
            for (ri = 0; ri < %(h)d; ri = ri + 1) hw[ri] = rhdr[rk * %(h)d + ri];
            if (hw[%(st_hi)d:%(st_lo)d] != 2'd2 || !hw[%(act)d]) ok = 1'b0;
            else if (hw[%(sm1)d:0] != e) begin
              ok = 1'b0;
              ahead = hw[%(sm1)d:0] - e;
              if (ahead < 0) ahead = ahead + %(m)d;
              if (ahead <= %(kept)d) miss = 1'b1;
            end
          end
        end
%(pwcount)s        if (ok) begin
          rslt = 0;
          for (rk = 0; rk < %(nl)d; rk = rk + 1) if (act_r[rk]) begin
            for (ri = 0; ri < %(p)d; ri = ri + 1) ddata_r[rslt * %(p)d + ri] <= rpay[rk * %(p)d + ri];
            rslt = rslt + 1;
          end
          e = e + 1;
          nak = 1'b0;
          dvalid_r <= 1'b1;
        end else if (miss) begin
          if (!nak) lost_r <= ~lost_r;
          nak = 1'b1;
        end
      end
      got = 0;
    end
  end
endmodule
""" % v

    out[n + "_net_line.v"] = _line(design, v)
    out[n + "_net_tb.v"] = _testbench(design, lay, v)
    if model_testbench(s):
        out[n + "_conn_tb.vams"] = _testbench(design, lay, v, model=True)


def model_testbench(spec):
    """True when the connection's testbench through the model's lanes is
    written: for lanes on one alignment with no trims of their own, all on
    one swing, every line of the channel a lane."""
    from .. import channel
    return (spec.trim_steps == 0 and not spec.track and spec.mm_swing == 0
            and channel.lines(spec) == spec.lanes)


def _line(design, v):
    """The stand-in for a line and the matchers that read it."""
    s = design.spec
    ui = _fs(design.ui)
    cn = len(design.contexts)
    t = dict(v, cn=cn, cnm1=cn - 1, edge_line="ck" if s.ser == "tree" else "posedge ck", half=ui // 2,
             quarter=ui // 4)
    return _header(design, (s.name + "_net_line", "a line and its matchers, stood in for"), "Testbench") + """`timescale 1fs/1fs

// A line and what reads it, for the frames' testbenches: not part of the IP.
// Each bit of d is given on as the matchers' decision (c), wrong so many
// times in 2^32 (err, at the swing as designed), with low saying its margin is under the least kept
// (the repair's keeper, %(n)s_wm, stood in for: take keeps it).  A wrong bit
// has no margin if the matchers know it for unsure (mark of 256 times), and
// otherwise one like any other bit's.
module %(n)s_net_line (ck, d, dead, err, code, mark, take, c, low, smp);
  input ck, d, dead;
  input [%(pwm1)d:0] code;                    // the driver's swing: each code under %(top)d doubles the wrong bits
  input [31:0] err;
  input [8:0] mark;
  input [%(cnm1)d:0] take;
  output [%(cnm1)d:0] c, low;
  output smp;
  parameter integer SEED = 1;
  parameter integer LATE = 0;                 // fs the line takes
  reg [31:0] r = SEED, q, ee;
  integer j;
  reg [15:0] m = 0, h = 16'hffff;
  reg [%(cnm1)d:0] c_r = 0, low_r = 0;
  reg smp_r = 1'b0, x;
  assign c = c_r;
  assign low = low_r;
  assign smp = smp_r;
  always @(%(edge_line)s) begin
    #(LATE + %(half)d) ;
    // two numbers of 32 bits, new for each bit of the line
    r = r ^ (r << 13); r = r ^ (r >> 17); r = r ^ (r << 5);
    ee = err;
    for (j = code; j < %(top)d; j = j + 1) ee = ee[31] ? 32'hffffffff : ee << 1;
    x = (r < ee);
    q = r;
    r = r ^ (r << 13); r = r ^ (r >> 17); r = r ^ (r << 5);
    m = r[15:0] | 16'h0001;
    if (x && {1'b0, r[23:16]} < mark) m = 0;
    c_r = dead ? {%(cn)d{1'b0}} : {%(cn)d{d ^ x}};
    low_r = {%(cn)d{m < h}};
    smp_r = 1'b1;
    #(%(quarter)d) smp_r = 1'b0;
  end
  always @(take) if (take != 0) h = m;
endmodule
""" % t


def _model_lane(design, v, k, P, H, decl, inst):
    """A lane from end a to end b through the model: its frames to the
    lane's transmitter, the testbench's noise on its line, and the frames
    found in what the receiver's repair gives."""
    s, b = design.spec, design.blocks
    tree = s.ser == "tree"
    ui = _fs(design.ui)
    half = ui // 2
    nzb = b["repair"]["nz_bits"]
    e = dict(v, k=k, seed=frames.seed(k), plo=k * P, phi=(k + 1) * P - 1, hlo=k * H, hhi=(k + 1) * H - 1,
             flo=k * s.repair, fhi=(k + 1) * s.repair - 1, nzm1=nzb - 1, mid=2 ** (nzb - 1),
             xlo=k * v["fb"], xhi=(k + 1) * v["fb"] - 1,
             nseed=(0x2C0FFEE1 + 0x01234567 * k) % 0x7FFFFFFF or 1, tosses=_NOISE_BITS, htoss=_NOISE_BITS // 2,
             fs=_fs(b["module"]["late"][k] * design.ui), half=half, ui=ui,
             tck=".tclk(tclk_a%d)" % k if tree else ".clk(clk_t%d)" % k,
             wck=" .tclk(tclk_a%d)," % k if tree else "", pwcon=" .pw(sw_a)," if s.power else "",
             clock=("forever begin clk_t%d = ~clk_t%d; #(%d) ; end" % (k, k, ui) if tree else
                    "forever begin clk_t%d = 1'b1; #(%d) clk_t%d = 1'b0; #(%d - %d) ; end" % (k, half, k, ui, half)),
             pins=", ".join(".n%d(nz%d[%d])" % (i, k, i) for i in range(nzb)))
    decl.append("  reg clk_t%(k)d = 1'b0;\n  wire [%(wm1)d:0] td_a%(k)d;\n  wire tn_a%(k)d%(tw)s;\n"
                "  integer nfr_b%(k)d = 0, nbf_b%(k)d = 0, nrp_b%(k)d = 0, nbk_b%(k)d = 0, seen%(k)d = 0, nsum%(k)d, "
                "nj%(k)d;\n"
                "  reg [30:0] nlf%(k)d = 31'h%(nseed)08x;                // the lane's noise: x^31 + x^28 + 1\n"
                "  reg [%(nzm1)d:0] nzr%(k)d = %(mid)d;\n  wire [%(nzm1)d:0] nz%(k)d;\n  assign nz%(k)d = nzr%(k)d;"
                % dict(e, tw=", tclk_a%d" % k if tree else ""))
    inst.append("""  // lane %(k)d, from end a to end b: through the model
  %(n)s_ftx #(.SEED(%(seed)d)) u_ftx_a%(k)d (%(tck)s, .tnext(tn_a%(k)d), .tdata(td_a%(k)d),
      .pay(tpay_a[%(phi)d:%(plo)d]), .hdr(thdr_a[%(hhi)d:%(hlo)d]), .soon(soon_a[%(k)d]));
  %(n)s_tx u_tx%(k)d (.clk(clk_t%(k)d), .tdata(td_a%(k)d), .tnext(tn_a%(k)d),%(wck)s%(pwcon)s .pad(pad_t%(k)d));
  %(n)s_nz u_nz%(k)d (.a(pad_r%(k)d), .b(pad_n%(k)d), %(pins)s);
  %(n)s_frx u_frx_b%(k)d (.bclk(bclk[%(k)d]), .fdata(fdata[%(fhi)d:%(flo)d]), .fvalid(fvalid[%(k)d]),
      .fixed(fixed[%(k)d]), .flock(flock[%(k)d]), .pay(rpay_b[%(phi)d:%(plo)d]), .hdr(rhdr_b[%(hhi)d:%(hlo)d]),
      .good(rgood_b[%(k)d]), .sync(rsync_b[%(k)d]), .done(rdone_b[%(k)d]), .nfix(rfix_b[%(xhi)d:%(xlo)d]));
  initial begin
    #(%(half)d + (%(fs)d)) ;
    %(clock)s
  end
  always @(rdone_b[%(k)d]) if (up_b && counting) begin
    nfr_b%(k)d = nfr_b%(k)d + 1;
    if (!rgood_b[%(k)d]) nbf_b%(k)d = nbf_b%(k)d + 1;
  end
  // the lane's noise: new while its integrators are being reset
  always @(negedge bclk[%(k)d]) begin
    if (init === 1'b0) seen%(k)d = seen%(k)d + 1;
    if (fvalid[%(k)d] === 1'b1 && up_b && counting) begin
      nbk_b%(k)d = nbk_b%(k)d + 1;
      if (fixed[%(k)d] === 1'b1) nrp_b%(k)d = nrp_b%(k)d + 1;
    end
    nsum%(k)d = 0;
    for (nj%(k)d = 0; nj%(k)d < %(tosses)d; nj%(k)d = nj%(k)d + 1) begin
      nsum%(k)d = nsum%(k)d + (nlf%(k)d[30] ^ nlf%(k)d[27]);
      nlf%(k)d = {nlf%(k)d[29:0], nlf%(k)d[30] ^ nlf%(k)d[27]};
    end
    if (seen%(k)d >= `PGRIN_SETTLE) nzr%(k)d <= %(mid)d + (nsum%(k)d - %(htoss)d) * `PGRIN_NOISE;
    else nzr%(k)d <= %(mid)d;
  end""" % e)


def _model_top(design, v):
    """(declarations, instances, help, defines) of what the model's
    testbench has more than the one in logic: the channel, the receiver and
    its clock."""
    s, b = design.spec, design.blocks
    nl, w = s.lanes, s.word
    ui = _fs(design.ui)
    pads = ", ".join("pad_%s%d" % (x, k) for x in "trn" for k in range(nl))
    e = dict(v, pads=pads, bm1=nl * w - 1, fdm1=nl * s.repair - 1, ui=ui, half=ui // 2, coarse=b["tgen"]["coarse"],
             chan=", ".join([".a%d(pad_t%d)" % (k, k) for k in range(nl)] + [".b%d(pad_r%d)" % (k, k) for k in range(nl)]),
             rxpads=", ".join(".pad%d(pad_n%d)" % (k, k) for k in range(nl)), lsb=num(b["repair"]["nz_lsb"]),
             tosses=_NOISE_BITS, htoss=_NOISE_BITS // 2)
    decl = """  reg clk_rx = 1'b0, init_r = 1'b1, sync_en = 1'b0;
  wire init;
  assign init = init_r;                       // a wire: it goes to several analog blocks
  wire [%(nlm1)d:0] bitv, bclk, dub, rvalid, fvalid, fixed, flock;
  wire [%(bm1)d:0] rdata, rdub;
  wire [%(fdm1)d:0] fdata;
  wire [7:0] coarse = `PGRIN_COARSE;
`ifdef __VAMS_ENABLE__
  electrical %(pads)s, vph, vgn;
`else
  wire %(pads)s, vph, vgn;
`endif""" % e
    inst = """  // end b's receiver, and the lines to it
  %(n)s_chan u_chan (%(chan)s);
  %(n)s_rx   u_rx   (%(rxpads)s, .clk(clk_rx), .init(init), .sync_en(sync_en), .coarse(coarse),
      .bitv(bitv), .bclk(bclk), .dub(dub), .rdata(rdata), .rdub(rdub), .rvalid(rvalid),
      .fdata(fdata), .fvalid(fvalid), .fixed(fixed), .flock(flock), .vph(vph), .vgn(vgn));
  initial begin
    #(%(half)d + `PGRIN_SKEW_FS) ;
    forever begin clk_rx = 1'b1; #(%(half)d) clk_rx = 1'b0; #(%(ui)d - %(half)d) ; end
  end
  initial begin
    #(6 * %(ui)d) init_r = 1'b0;
`ifndef PGRIN_HOLD
    #(6 * %(ui)d) sync_en = 1'b1;
`endif
  end
""" % e
    helptext = """//   PGRIN_NOISE     noise put on each lane's line to end b once the settling is over: counts of
//                   %(lsb)s V for each step of a number that is the sum of %(tosses)d coin
//                   tosses less %(htoss)d, new every symbol (0: none)
//   PGRIN_SETTLE    symbols before the noise begins
//   PGRIN_SKEW_FS   end b's receiver clock offset from end a's transmitters', fs
//   PGRIN_COARSE    receiver coarse tick (the generator's value by default)
//   PGRIN_HOLD      defined: the alignment loops stay where they start
""" % e
    defs = """`ifndef PGRIN_NOISE
 `define PGRIN_NOISE 0
`endif
`ifndef PGRIN_SETTLE
 `define PGRIN_SETTLE 100
`endif
`ifndef PGRIN_SKEW_FS
 `define PGRIN_SKEW_FS 0
`endif
`ifndef PGRIN_COARSE
 `define PGRIN_COARSE %(coarse)d
`endif
""" % e
    return decl, inst, helptext, defs


def _testbench(design, lay, v, model=False):
    """Two ends and the lanes between them: in logic alone, or (model) with
    end a's frames going to end b through the model's lanes, and end b's
    coming back in logic."""
    s = design.spec
    n, nl, nd = s.name, s.lanes, s.lanes - s.spares
    tree = s.ser == "tree"
    ui = _fs(design.ui)
    cn = len(design.contexts)
    P, H = lay["payload"], lay["header"]
    decl, inst = [], []
    for end, far in (("a", "b"), ("b", "a")):
        for k in range(nl):
            if model and end == "a":
                _model_lane(design, v, k, P, H, decl, inst)
                continue
            e = dict(v, e=end, o=far, k=k, seed=frames.seed(k), nseed=1 + (0x1234567 + 0x0F1E2D3 * k
                                                                            + (0x2468ACE if end == "b" else 0)) % 0x7FFFFFFE,
                     plo=k * P, phi=(k + 1) * P - 1, hlo=k * H, hhi=(k + 1) * H - 1, cnm1=cn - 1,
                     xlo=k * v["fb"], xhi=(k + 1) * v["fb"] - 1,
                     late=(ui // 16) * ((3 * k + (1 if end == "b" else 0)) % 4),
                     tck=".tclk(tclk_%s%d)" % (end, k) if tree else ".clk(clk_%s)" % end,
                     sck=".clk(clk_%s), .tclk(tclk_%s%d)," % (end, end, k) if tree else ".clk(clk_%s)," % end)
            decl.append("  wire [%(wm1)d:0] td_%(e)s%(k)d;\n  wire tn_%(e)s%(k)d, d_%(e)s%(k)d, smp_%(o)s%(k)d, "
                        "fv_%(o)s%(k)d, fx_%(o)s%(k)d, fl_%(o)s%(k)d%(tw)s;\n"
                        "  wire [%(cnm1)d:0] c_%(o)s%(k)d, low_%(o)s%(k)d, take_%(o)s%(k)d;\n"
                        "  wire [%(dm1)d:0] fd_%(o)s%(k)d;\n"
                        "  integer nfr_%(o)s%(k)d = 0, nbf_%(o)s%(k)d = 0, nrp_%(o)s%(k)d = 0, nbk_%(o)s%(k)d = 0;"
                        % dict(e, tw=", tclk_%s%d" % (end, k) if tree else ""))
            inst.append("""  // lane %(k)d, from end %(e)s to end %(o)s
  %(n)s_ftx #(.SEED(%(seed)d)) u_ftx_%(e)s%(k)d (%(tck)s, .tnext(tn_%(e)s%(k)d), .tdata(td_%(e)s%(k)d),
      .pay(tpay_%(e)s[%(phi)d:%(plo)d]), .hdr(thdr_%(e)s[%(hhi)d:%(hlo)d]), .soon(soon_%(e)s[%(k)d]));
  %(n)s_ser u_ser_%(e)s%(k)d (%(sck)s .tdata(td_%(e)s%(k)d), .tnext(tn_%(e)s%(k)d), .d(d_%(e)s%(k)d));
  %(n)s_net_line #(.SEED(%(nseed)d), .LATE(%(late)d)) u_line_%(e)s%(k)d (.ck(clk_%(e)s), .d(d_%(e)s%(k)d),
      .dead(dead_%(e)s[%(k)d]), .err(err), .code(sw_%(e)s), .mark(mark), .take(take_%(o)s%(k)d), .c(c_%(o)s%(k)d), .low(low_%(o)s%(k)d), .smp(smp_%(o)s%(k)d));
  %(n)s_fix u_fix_%(o)s%(k)d (.smp(smp_%(o)s%(k)d), .c(c_%(o)s%(k)d), .low(low_%(o)s%(k)d), .take(take_%(o)s%(k)d),
      .fdata(fd_%(o)s%(k)d), .fvalid(fv_%(o)s%(k)d), .fixed(fx_%(o)s%(k)d), .flock(fl_%(o)s%(k)d));
  %(n)s_frx u_frx_%(o)s%(k)d (.bclk(smp_%(o)s%(k)d), .fdata(fd_%(o)s%(k)d), .fvalid(fv_%(o)s%(k)d),
      .fixed(fx_%(o)s%(k)d), .flock(fl_%(o)s%(k)d), .pay(rpay_%(o)s[%(phi)d:%(plo)d]), .hdr(rhdr_%(o)s[%(hhi)d:%(hlo)d]),
      .good(rgood_%(o)s[%(k)d]), .sync(rsync_%(o)s[%(k)d]), .done(rdone_%(o)s[%(k)d]), .nfix(rfix_%(o)s[%(xhi)d:%(xlo)d]));
  always @(rdone_%(o)s[%(k)d]) if (up_%(o)s && counting) begin
    nfr_%(o)s%(k)d = nfr_%(o)s%(k)d + 1;
    if (!rgood_%(o)s[%(k)d]) nbf_%(o)s%(k)d = nbf_%(o)s%(k)d + 1;
  end
  always @(negedge smp_%(o)s%(k)d) if (fv_%(o)s%(k)d === 1'b1 && up_%(o)s && counting) begin
    nbk_%(o)s%(k)d = nbk_%(o)s%(k)d + 1;
    if (fx_%(o)s%(k)d === 1'b1) nrp_%(o)s%(k)d = nrp_%(o)s%(k)d + 1;
  end""" % e)
    ends, tally = [], []
    for end, far, sd in (("a", "b", 0x5EED5EE), ("b", "a", 0x0BADCAFE & 0x7FFFFFFF)):
        slow = "" if end == "a" else " + `PGRIN_SLOW_B"
        e = dict(v, e=end, o=far, sd=sd, ui=ui, slow=slow,
                 pwset=(" #(.PWIN(`PGRIN_PWIN), .PHI(`PGRIN_PHI), .PLO(`PGRIN_PLO), .RHI(`PGRIN_RHI), "
                        ".RLO(`PGRIN_RLO))") if s.power else "",
                 # each change of an end's swing, with the counts so far: what came of a code is the
                 # difference between two of these lines
                 pwsay=('  always @(sw_%s) if ($time > 0) $display("PGRIN net swing end=%s code=%%0d rows=%%0d '
                        'sent=%%0d again=%%0d lost=%%0d frames=%%0d bad=%%0d blocks=%%0d repairs=%%0d",\n'
                        '      sw_%s, nrow_%s, nsent_%s, nagain_%s, nlost_%s, %s);\n'
                        % (end, end, end, end, end, end, far,
                           ", ".join(" + ".join("%s_%s%d" % (c, far, k) for k in range(nl))
                                     for c in ("nfr", "nbf", "nbk", "nrp")))) if s.power else "",
                 half=("(%d%s)" % (ui, slow)) if tree else ("(%d%s) / 2" % (ui, slow)),
                 off="0" if end == "a" else "%d + `PGRIN_LATE_B * %d" % ((5 * ui) // 16, ui))
        ends.append("""  // end %(e)s: its clocks, its data and the check of what end %(o)s delivers of it
  initial begin
    #(%(off)s + 1) ;
    forever begin clk_%(e)s = ~clk_%(e)s; #(%(half)s) ; end
  end
  initial begin
    #(%(off)s + 1) ;
    forever begin bck_%(e)s = 1'b1; #(%(ui)d / 2) bck_%(e)s = 1'b0; #(%(ui)d - %(ui)d / 2%(slow)s) ; end
  end
  %(n)s_conn%(pwset)s u_conn_%(e)s (.soon(soon_%(e)s[0]), .clk(bck_%(e)s), .sdata(sd_%(e)s), .stake(sk_%(e)s), .ddata(dd_%(e)s),
      .dvalid(dv_%(e)s), .tpay(tpay_%(e)s), .thdr(thdr_%(e)s), .rpay(rpay_%(e)s), .rhdr(rhdr_%(e)s),
      .rgood(rgood_%(e)s), .rsync(rsync_%(e)s), .rdone(rdone_%(e)s), .rfix(rfix_%(e)s), .up(up_%(e)s),
      .map(map_%(e)s), .again(ag_%(e)s), .lost(lo_%(e)s), .swing(sw_%(e)s), .ask(ask_%(e)s));
  task src_%(e)s;
    begin
      for (i_%(e)s = 0; i_%(e)s < %(rp)d; i_%(e)s = i_%(e)s + 1) begin
        sd_%(e)s[i_%(e)s] = sl_%(e)s[30] ^ sl_%(e)s[27];
        sl_%(e)s = {sl_%(e)s[29:0], sl_%(e)s[30] ^ sl_%(e)s[27]};
      end
    end
  endtask
  initial src_%(e)s;
  always @(sk_%(e)s) if ($time > 0) src_%(e)s;
  always @(posedge soon_%(e)s[0]) if (up_%(e)s && counting) nsent_%(e)s = nsent_%(e)s + 1;
  always @(ag_%(e)s) if (counting) nagain_%(e)s = nagain_%(e)s + 1;
  always @(lo_%(e)s) if (counting) nlost_%(e)s = nlost_%(e)s + 1;
  always @(posedge up_%(e)s) nup_%(e)s = nup_%(e)s + 1;
%(pwsay)s  // what end %(o)s delivers must be end %(e)s's data, row for row
  always @(posedge bck_%(o)s) if (dv_%(o)s === 1'b1) begin
    for (j_%(e)s = 0; j_%(e)s < %(rp)d; j_%(e)s = j_%(e)s + 1) begin
      if (dd_%(o)s[j_%(e)s] !== (cl_%(e)s[30] ^ cl_%(e)s[27])) nwrong_%(e)s = nwrong_%(e)s + 1;
      cl_%(e)s = {cl_%(e)s[29:0], cl_%(e)s[30] ^ cl_%(e)s[27]};
    end
    nrow_%(e)s = nrow_%(e)s + 1;
    if (counting) ncnt_%(e)s = ncnt_%(e)s + 1;
  end""" % e)
        decl.append("  reg clk_%(e)s = 1'b0, bck_%(e)s = 1'b0;\n"
                    "  wire [%(nlm1)d:0] soon_%(e)s, rgood_%(e)s, rsync_%(e)s, rdone_%(e)s, map_%(e)s;\n"
                    "  wire [%(npm1)d:0] tpay_%(e)s, rpay_%(e)s;\n  wire [%(nhm1)d:0] thdr_%(e)s, rhdr_%(e)s;\n"
                    "  wire [%(nfbm1)d:0] rfix_%(e)s;\n"
                    "  reg [%(rpm1)d:0] sd_%(e)s = 0;\n  wire [%(rpm1)d:0] dd_%(e)s;\n"
                    "  wire sk_%(e)s, dv_%(e)s, up_%(e)s, ag_%(e)s, lo_%(e)s;\n  wire [%(pwm1)d:0] sw_%(e)s, ask_%(e)s;\n"
                    "  reg [30:0] sl_%(e)s = 31'h%(sd)08x, cl_%(e)s = 31'h%(sd)08x;\n"
                    "  reg [%(nlm1)d:0] dead_%(e)s = 0;\n"
                    "  integer i_%(e)s, j_%(e)s, nrow_%(e)s = 0, ncnt_%(e)s = 0, nwrong_%(e)s = 0, nsent_%(e)s = 0, "
                    "nagain_%(e)s = 0, nlost_%(e)s = 0, nup_%(e)s = 0;" % e)
        tally.append("""    $display("PGRIN net from=%(e)s rows=%%0d wrong_bits=%%0d sent=%%0d taken=%%0d again=%%0d lost=%%0d up=%%0d map=%%b swing=%%0d",
             nrow_%(e)s, nwrong_%(e)s, nsent_%(e)s, ncnt_%(e)s, nagain_%(e)s, nlost_%(o)s, nup_%(e)s, map_%(e)s, sw_%(e)s);"""
                     % e)
        for k in range(nl):
            tally.append('    $display("PGRIN net from=%(e)s lane=%(k)d frames=%%0d bad=%%0d blocks=%%0d repairs=%%0d", '
                         'nfr_%(o)s%(k)d, nbf_%(o)s%(k)d, nbk_%(o)s%(k)d, nrp_%(o)s%(k)d);' % dict(e, k=k))
    mdecl, minst, mhelp, mdefs = _model_top(design, v) if model else ("", "", "", "")
    t = dict(v, decl="\n".join(([mdecl] if model else []) + decl), inst="\n".join(([minst] if model else []) + inst),
             ends="\n".join(ends), tally="\n".join(tally), ui=ui, mhelp=mhelp, mdefs=mdefs,
             tbname="conn_tb" if model else "net_tb", frame_fs=lay["line"] * ui,
             pwhelp=("""//   PGRIN_PWIN      rows over which an end counts, for the swing it asks: the blocks repaired on
//                   the lanes that carry data, and the rows it could not take
//   PGRIN_RHI       more blocks repaired than this, and it asks a code more swing
//   PGRIN_RLO       fewer than this (and fewer rows than PGRIN_PLO), and it asks a code less
//   PGRIN_PHI       more rows that it could not take than this, and it asks two codes more
//   PGRIN_PLO       fewer than this (and fewer blocks than PGRIN_RLO), and it asks a code less
//                   (the four counts are for PGRIN_PWIN rows: a run over fewer wants them less,
//                   and counts as large as the blocks leave the repairs out of it)
""" if s.power else ""),
             pwdefs=("""`ifndef PGRIN_PWIN
 `define PGRIN_PWIN %(pwin)d
`endif
`ifndef PGRIN_PHI
 `define PGRIN_PHI %(phi)d
`endif
`ifndef PGRIN_PLO
 `define PGRIN_PLO %(plo)d
`endif
`ifndef PGRIN_RHI
 `define PGRIN_RHI %(rhi)d
`endif
`ifndef PGRIN_RLO
 `define PGRIN_RLO %(rlo)d
`endif
""" % v if s.power else ""),
             what=("""// Two ends of a connection (%(n)s_conn) and their %(nl)d lanes.  End a's frames go
// to end b through the model: the lanes' transmitters, the channel, the
// testbench's noise and the receiver with its repair.  End b's come back in
// logic, a line with the matchers that read it stood in for by %(n)s_net_line,
// which turns bits over at a rate that is set.  Each end sends a stream of
// its own, and what the other delivers is checked against it row for row.
// The defines set the run (those of the lines apply to end b's):""" if model else
                   """// Two ends of a connection (%(n)s_conn) and their %(nl)d lanes, each a line
// either way.  The serializers, the repair logic and the frames are the IP's;
// a line with the matchers that read it is stood in for by %(n)s_net_line,
// which turns bits over at a rate that is set and says how sure each bit is.
// Each end sends a stream of its own, and what the other delivers is checked
// against it row for row.  The defines set the run:""") % v)
    title = ("the connection's testbench, through the model's lanes" if model else
             "the connection's testbench, in logic")
    return _header(design, (n + "_" + t["tbname"], title), "Testbench") + """`timescale 1fs/1fs

%(what)s
//   PGRIN_ROWS      rows each end must deliver for the run to end
//   PGRIN_SKIP      rows delivered before the counting begins
//   PGRIN_ERR       a line's wrong bits: so many in 2^32 bits (0: none)
//   PGRIN_MARK      of 256 wrong bits, how many the matchers know for the least sure of
//                   their block (the repair then puts them right): 256 is all
//   PGRIN_DEAD_A    lanes whose line from end a carries nothing (a bit a lane)
//   PGRIN_DEAD_B    the same, from end b
//   PGRIN_KILL      a lane whose line from end a goes dead during the run (-1: none)
//   PGRIN_KILL_AT   after so many rows delivered
//   PGRIN_LATE_B    bits end b starts after end a: where its frames fall against end a's
//   PGRIN_SLOW_B    fs end b's bit is longer than end a's
%(pwhelp)s%(mhelp)s%(mdefs)s%(pwdefs)s`ifndef PGRIN_ROWS
 `define PGRIN_ROWS 200
`endif
`ifndef PGRIN_SKIP
 `define PGRIN_SKIP 4
`endif
`ifndef PGRIN_ERR
 `define PGRIN_ERR 0
`endif
`ifndef PGRIN_MARK
 `define PGRIN_MARK 256
`endif
`ifndef PGRIN_DEAD_A
 `define PGRIN_DEAD_A 0
`endif
`ifndef PGRIN_DEAD_B
 `define PGRIN_DEAD_B 0
`endif
`ifndef PGRIN_KILL
 `define PGRIN_KILL -1
`endif
`ifndef PGRIN_KILL_AT
 `define PGRIN_KILL_AT 50
`endif
`ifndef PGRIN_LATE_B
 `define PGRIN_LATE_B 7
`endif
`ifndef PGRIN_SLOW_B
 `define PGRIN_SLOW_B 0
`endif

module %(n)s_%(tbname)s;
%(decl)s
  wire [31:0] err = `PGRIN_ERR;
  wire [8:0] mark = `PGRIN_MARK;
  reg counting = 1'b0;
  integer bad = 0;

%(inst)s

%(ends)s

  initial begin
    dead_a = `PGRIN_DEAD_A;
    dead_b = `PGRIN_DEAD_B;
  end
  always @(nrow_a) begin
    if (nrow_a == `PGRIN_KILL_AT && `PGRIN_KILL >= 0) dead_a[`PGRIN_KILL] = 1'b1;
  end
  always @(nrow_a or nrow_b) begin
    if (nrow_a >= `PGRIN_SKIP && nrow_b >= `PGRIN_SKIP) counting = 1'b1;
    if (nrow_a >= `PGRIN_ROWS && nrow_b >= `PGRIN_ROWS) finish;
  end
  // a connection that delivers nothing must not hold the run open
  initial begin
    repeat (40 * `PGRIN_ROWS + 4000) #(%(frame_fs)d / 8) ;
    $display("PGRIN TIMEOUT rows=%%0d and %%0d of %%0d", nrow_a, nrow_b, `PGRIN_ROWS);
    finish;
  end
  task finish;
    begin
%(tally)s
      if (nwrong_a != 0 || nwrong_b != 0 || nrow_a < `PGRIN_ROWS || nrow_b < `PGRIN_ROWS) bad = 1;
      if (bad == 0) $display("PGRIN PASS");
      else $display("PGRIN FAIL");
      $finish;
    end
  endtask
endmodule
""" % t
