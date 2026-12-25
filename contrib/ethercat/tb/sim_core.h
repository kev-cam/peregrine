// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// The harness: what the simulated controller's surroundings ask of it (DPI),
// and a way to run the model and talk to it, shared by the command-line
// driver (sim_main.cpp) and by an EtherCAT master linked to the model.
#pragma once
#include <cstdint>
#include <deque>
#include <string>
#include <vector>

struct Capture { int port; double t_ns; std::vector<int> nib; double t_start_ns; };

struct SimCore {
    static const int MAXP = 4;
    std::deque<int> rxq[MAXP];
    int link[MAXP] = {0, 0, 0, 0};
    double period[MAXP] = {40.0, 40.0, 40.0, 40.0};
    bool tx_on[MAXP] = {false, false, false, false};
    double tx_start[MAXP] = {0, 0, 0, 0};        // when the transmission under way began
    double rx_start[MAXP] = {0, 0, 0, 0};        // when the last frame given to a receiver began
    bool rx_dv_q[MAXP] = {false, false, false, false};
    std::vector<int> tx_nib[MAXP];
    std::deque<Capture> caps;
    std::vector<int> eeprom = std::vector<int>(65536, 0xFF);
    int ee_writes = 0;
    int out_len = 0, in_len = 0;
    std::deque<std::vector<int>> pdi_ops;        // {we, addr, wdata, die}
    bool pdi_busy = false, pdi_ready = false;
    int pdi_rdata = 0, pdi_err = 0;
    // per die (one die in the single-controller bench)
    static const int MAXD = 2;
    int al_status_d[MAXD] = {0, 0}, flags_d[MAXD] = {0, 0};
    long sm_evts_d[MAXD][16] = {{0}};
    int& al_status = al_status_d[0];
    int& flags = flags_d[0];
    long* sm_evts = sm_evts_d[0];
    double die_per[MAXD] = {40.0, 40.0};
    int die_rst[MAXD] = {0, 0};
    // what the die-to-die link was seen to do
    struct LinkObs {
        int up = 0, state = 0, burst = 0;
        long ups = 0, downs = 0, bursts = 0;
        long tx_in_burst = 0;                    // cycles a frame was being sent during a burst: must stay 0
        long rx_in_busy = 0;                     // cycles a frame was being received while the macro was busy: must stay 0
        long soon_at = -1, cycle = 0;            // the cycle frame_soon rose
        long min_lead = 1000000;                 // least cycles from frame_soon to the link's transmitter starting
        int soon = 0, tx_en = 0;
    } lobs[MAXD];

    void init(int argc, char** argv);
    void run_ns(double ns);
    double now_ns() const;
    bool quiet() const;                           // nothing queued to send, nothing being sent
    // a frame for a port's receiver: preamble, the bytes, low nibble first
    void queue_frame(int port, const std::vector<int>& bytes, int gap = 24, int pre = 16, bool drib = false, int er_at = -1);
    int pdi(bool we, int addr, int wdata, int* err = nullptr, int die = 0);
    void finish();
};
extern SimCore g_sim;
// a captured transmission as bytes: what follows the start delimiter; odd says a nibble was left over
bool nibbles_to_bytes(const std::vector<int>& nib, std::vector<int>& bytes, bool& odd);
uint32_t eth_crc32(const std::vector<int>& bytes);
