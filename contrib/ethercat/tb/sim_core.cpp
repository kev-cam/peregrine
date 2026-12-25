// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
#include "sim_core.h"
#ifdef TB_CHAIN
#include "Vtb_chain.h"
typedef Vtb_chain Top;
#else
#include "Vtb_esc.h"
typedef Vtb_esc Top;
#endif
#include "verilated.h"
#include <fstream>
#include <iostream>

SimCore g_sim;
static VerilatedContext* ctx = nullptr;
static Top* top = nullptr;

extern "C" {
int phy_rx_next(int port) {
    int v = 0;
    auto& q = g_sim.rxq[port];
    if (!q.empty()) { v = q.front(); q.pop_front(); }
    bool dv = (v & 0x10) != 0;
    if (dv && !g_sim.rx_dv_q[port]) g_sim.rx_start[port] = g_sim.now_ns();
    g_sim.rx_dv_q[port] = dv;
    return v | (g_sim.link[port] << 6);
}
double phy_period(int port) { return g_sim.period[port]; }
void phy_tx(int port, int en, int d) {
    if (en) {
        if (!g_sim.tx_on[port]) g_sim.tx_start[port] = g_sim.now_ns();
        g_sim.tx_on[port] = true; g_sim.tx_nib[port].push_back(d & 15);
    } else if (g_sim.tx_on[port]) {
        g_sim.tx_on[port] = false;
        g_sim.caps.push_back({port, g_sim.now_ns(), g_sim.tx_nib[port], g_sim.tx_start[port]});
        g_sim.tx_nib[port].clear();
    }
}
int ee_init_byte(int addr) { return g_sim.eeprom[addr & 0xFFFF]; }
void ee_store(int addr, int data) { g_sim.eeprom[addr & 0xFFFF] = data; g_sim.ee_writes++; }
int tb_cfg(int what) { return what == 0 ? g_sim.out_len : g_sim.in_len; }
int pdi_poll_die(int die, int* we, int* addr, int* wdata) {
    if (g_sim.pdi_busy || g_sim.pdi_ops.empty() || g_sim.pdi_ops.front()[3] != die) return 0;
    auto op = g_sim.pdi_ops.front(); g_sim.pdi_ops.pop_front();
    *we = op[0]; *addr = op[1]; *wdata = op[2]; g_sim.pdi_busy = true;
    return 1;
}
int pdi_poll(int* we, int* addr, int* wdata) { return pdi_poll_die(0, we, addr, wdata); }
void pdi_done(int rdata, int err) { g_sim.pdi_rdata = rdata; g_sim.pdi_err = err; g_sim.pdi_busy = false; g_sim.pdi_ready = true; }
void tb_status_die(int die, int al, int flags, int sm_evt) {
    g_sim.al_status_d[die] = al; g_sim.flags_d[die] = flags;
    for (int i = 0; i < 16; i++) if (sm_evt & (1 << i)) g_sim.sm_evts_d[die][i]++;
}
void tb_status(int al, int flags, int sm_evt) { tb_status_die(0, al, flags, sm_evt); }
double die_period(int die) { return g_sim.die_per[die]; }
int die_reset(int die) { return g_sim.die_rst[die]; }
void tb_link(int die, int up, int state, int burst, int tx_en, int rx_dv, int busy, int soon) {
    auto& o = g_sim.lobs[die];
    o.cycle++;
    if (soon && !o.soon) o.soon_at = o.cycle;
    if (tx_en && !o.tx_en && o.soon_at >= 0 && o.cycle - o.soon_at < o.min_lead) o.min_lead = o.cycle - o.soon_at;
    o.soon = soon; o.tx_en = tx_en;
    if (up && !o.up) o.ups++;
    if (!up && o.up) o.downs++;
    if (burst && !o.burst) o.bursts++;
    if (burst && tx_en) o.tx_in_burst++;
    if (busy && rx_dv) o.rx_in_busy++;
    o.up = up; o.state = state; o.burst = burst;
}
}

void SimCore::init(int argc, char** argv) {
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a.rfind("+ee=", 0) == 0) {
            std::ifstream f(a.substr(4));
            std::string tok; int n = 0;
            while (f >> tok) eeprom[n++ & 0xFFFF] = std::stoi(tok, nullptr, 16);
        }
    }
    ctx = new VerilatedContext;
    ctx->commandArgs(argc, argv);
    top = new Top{ctx};
}
double SimCore::now_ns() const { return ctx ? ctx->time() * 1e-6 : 0.0; }    // time in fs
void SimCore::run_ns(double ns) {
    uint64_t until = ctx->time() + (uint64_t)(ns * 1e6);
    while (!ctx->gotFinish()) {
        top->eval();
        if (!top->eventsPending()) break;
        uint64_t nt = top->nextTimeSlot();
        if (nt > until) { ctx->time(until); break; }
        ctx->time(nt);
    }
}
bool SimCore::quiet() const {
    for (int p = 0; p < MAXP; p++) if (!rxq[p].empty() || tx_on[p]) return false;
    return true;
}
void SimCore::queue_frame(int port, const std::vector<int>& bytes, int gap, int pre, bool drib, int er_at) {
    auto& q = rxq[port];
    for (int i = 0; i < gap; i++) q.push_back(0);
    for (int i = 0; i < pre - 1; i++) q.push_back(0x15);
    if (pre > 0) q.push_back(0x1D);
    int n = 0;
    for (int b : bytes) {
        q.push_back(0x10 | (b & 15) | (n == er_at ? 0x20 : 0)); n++;
        q.push_back(0x10 | ((b >> 4) & 15) | (n == er_at ? 0x20 : 0)); n++;
    }
    if (drib) q.push_back(0x10);
}
int SimCore::pdi(bool we, int addr, int wdata, int* err, int die) {
    pdi_ready = false;
    pdi_ops.push_back({we ? 1 : 0, addr, wdata, die});
    for (int i = 0; i < 100000 && !pdi_ready; i++) run_ns(40.0);
    if (err) *err = pdi_ready ? pdi_err : -1;
    return pdi_ready ? pdi_rdata : -1;
}
void SimCore::finish() { if (top) { top->final(); delete top; top = nullptr; } }

bool nibbles_to_bytes(const std::vector<int>& nib, std::vector<int>& bytes, bool& odd) {
    size_t i = 0;
    while (i < nib.size() && nib[i] == 5) i++;
    if (i >= nib.size() || nib[i] != 0xD) return false;
    i++;
    bytes.clear();
    for (; i + 1 < nib.size(); i += 2) bytes.push_back(nib[i] | (nib[i + 1] << 4));
    odd = (i < nib.size());
    return true;
}
uint32_t eth_crc32(const std::vector<int>& bytes) {
    uint32_t c = 0xFFFFFFFFu;
    for (int b : bytes) { c ^= (uint32_t)(b & 0xFF); for (int k = 0; k < 8; k++) c = (c & 1) ? (c >> 1) ^ 0xEDB88320u : (c >> 1); }
    return ~c;
}
