// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// The harness on a pipe: one command a line in, its answer and "ok" out.
//   rx PORT HEX [gap=N] [pre=N] [drib=1] [er=K]   a frame for a port's receiver (the bytes as given)
//   run NS | idle MAXNS QUIETNS                  let time pass
//   cap                                          what the ports sent since the last cap
//   link PORT 0|1 | ppm PORT X | cfg OUT IN      a port's link, its clock's error, the application's sizes
//   pdi r ADDR | pdi w ADDR DATA                 an access by the application
//   stat [DIE] | quit
//   die DIE ppm X | die DIE reset 0|1 | lstat DIE   the two-die bench: a die's clock, its reset, its link
#include "sim_core.h"
#include <cstdio>
#include <iostream>
#include <sstream>

int main(int argc, char** argv) {
    g_sim.init(argc, argv);
    std::string line;
    std::cout << "ready\nok" << std::endl;
    while (std::getline(std::cin, line)) {
        std::istringstream in(line);
        std::string cmd; in >> cmd;
        if (cmd == "quit") break;
        else if (cmd == "rx") {
            int port; std::string hex, opt; in >> port >> hex;
            int gap = 24, pre = 16, er = -1; bool drib = false;
            while (in >> opt) {
                auto eq = opt.find('=');
                std::string k = opt.substr(0, eq); int v = std::stoi(opt.substr(eq + 1));
                if (k == "gap") gap = v; else if (k == "pre") pre = v; else if (k == "drib") drib = v; else if (k == "er") er = v;
            }
            std::vector<int> bytes;
            for (size_t i = 0; i + 1 < hex.size(); i += 2) bytes.push_back(std::stoi(hex.substr(i, 2), nullptr, 16));
            g_sim.queue_frame(port, bytes, gap, pre, drib, er);
        } else if (cmd == "run") { double ns; in >> ns; g_sim.run_ns(ns); }
        else if (cmd == "idle") {
            double maxns, quiet; in >> maxns >> quiet;
            double t0 = g_sim.now_ns(), tq = -1;
            while (g_sim.now_ns() - t0 < maxns) {
                g_sim.run_ns(40.0);
                if (g_sim.quiet()) { if (tq < 0) tq = g_sim.now_ns(); if (g_sim.now_ns() - tq >= quiet) break; }
                else tq = -1;
            }
        } else if (cmd == "cap") {
            while (!g_sim.caps.empty()) {
                auto c = g_sim.caps.front(); g_sim.caps.pop_front();
                std::vector<int> bytes; bool odd = false;
                bool ok = nibbles_to_bytes(c.nib, bytes, odd);
                std::printf("cap %d %.1f %zu %d %d ", c.port, c.t_ns, c.nib.size(), ok ? 1 : 0, odd ? 1 : 0);
                for (int b : bytes) std::printf("%02x", b);
                std::printf(" %.1f\n", c.t_start_ns);
            }
        } else if (cmd == "link") { int p, v; in >> p >> v; g_sim.link[p] = v; }
        else if (cmd == "ppm") { int p; double x; in >> p >> x; g_sim.period[p] = 40.0 / (1.0 + x * 1e-6); }
        else if (cmd == "cfg") { in >> g_sim.out_len >> g_sim.in_len; }
        else if (cmd == "pdi") {
            std::string rw; int addr, data = 0, err = 0, die = 0; in >> rw >> std::hex >> addr;
            if (rw == "w") in >> std::hex >> data;
            in >> std::dec >> die;
            if (in.fail()) die = 0;
            int r = g_sim.pdi(rw == "w", addr, data, &err, die);
            std::printf("pdi %02x %d\n", r & 0xFF, err);
        } else if (cmd == "stat") {
            int die = 0; in >> die; if (in.fail()) die = 0;
            std::printf("stat %.1f %04x %x", g_sim.now_ns(), g_sim.al_status_d[die], g_sim.flags_d[die]);
            for (int i = 0; i < 8; i++) std::printf(" %ld", g_sim.sm_evts_d[die][i]);
            std::printf(" %d\n", g_sim.ee_writes);
        } else if (cmd == "die") {
            int die; std::string what; double v; in >> die >> what >> v;
            if (what == "ppm") g_sim.die_per[die] = 40.0 / (1.0 + v * 1e-6);
            else if (what == "reset") g_sim.die_rst[die] = (int)v;
        } else if (cmd == "lstat") {
            int die = 0; in >> die;
            auto& o = g_sim.lobs[die];
            std::printf("lstat %d %d %ld %ld %ld %ld %ld %ld\n", o.up, o.state, o.ups, o.downs, o.bursts, o.tx_in_burst,
                        o.rx_in_busy, o.min_lead);
        } else if (cmd == "rxstart") {
            int p = 0; in >> p;
            std::printf("rxstart %.1f\n", g_sim.rx_start[p]);
        } else if (!cmd.empty()) std::printf("error unknown command %s\n", cmd.c_str());
        std::cout << "ok" << std::endl;
    }
    g_sim.finish();
    return 0;
}
