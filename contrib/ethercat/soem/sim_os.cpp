// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// What SOEM's Linux layer asks of the operating system, answered by the
// simulation.  SOEM's own driver (oshw/linux/nicdrv.c) and timing
// (osal/linux/osal.c) are compiled as they are, with these names in place of
// the system's: a frame it sends goes into the model's port 0 nibble by
// nibble, what the model sends at port 0 is what it receives, and its clock
// is the simulation's.
#include "sim_core.h"
#include <cerrno>
#include <cmath>
#include <cstdarg>
#include <cstring>
#include <net/if.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <time.h>

static long g_bad_frames = 0, g_sent = 0, g_received = 0;

extern "C" {
int sim_socket(int, int, int) { return 100; }
int sim_setsockopt(int, int, int, const void*, socklen_t) { return 0; }
int sim_bind(int, const struct sockaddr*, socklen_t) { return 0; }
int sim_close(int) { return 0; }
int sim_ioctl(int, unsigned long req, ...) {
    va_list ap; va_start(ap, req);
    struct ifreq* ifr = va_arg(ap, struct ifreq*);
    va_end(ap);
    if (req == SIOCGIFINDEX) ifr->ifr_ifindex = 1;
    if (req == SIOCGIFFLAGS) ifr->ifr_flags = 0;
    return 0;
}
ssize_t sim_send(int, const void* buf, size_t len, int) {
    const unsigned char* b = (const unsigned char*)buf;
    std::vector<int> bytes(b, b + len);
    while (bytes.size() < 60) bytes.push_back(0);
    uint32_t c = eth_crc32(bytes);
    for (int i = 0; i < 4; i++) bytes.push_back((c >> (8 * i)) & 0xFF);
    g_sim.queue_frame(0, bytes);
    g_sent++;
    return (ssize_t)len;
}
ssize_t sim_recv(int, void* buf, size_t len, int) {
    for (int pass = 0; pass < 2; pass++) {
        while (!g_sim.caps.empty()) {
            Capture c = g_sim.caps.front(); g_sim.caps.pop_front();
            if (c.port != 0) continue;
            std::vector<int> bytes; bool odd = false;
            if (!nibbles_to_bytes(c.nib, bytes, odd) || odd || bytes.size() < 64) { g_bad_frames++; continue; }
            std::vector<int> body(bytes.begin(), bytes.end() - 4);
            uint32_t want = eth_crc32(body), got = 0;
            for (int i = 0; i < 4; i++) got |= (uint32_t)bytes[bytes.size() - 4 + i] << (8 * i);
            if (want != got) { g_bad_frames++; continue; }         // a network card would drop it
            size_t n = body.size() < len ? body.size() : len;
            for (size_t i = 0; i < n; i++) ((unsigned char*)buf)[i] = (unsigned char)body[i];
            g_received++;
            return (ssize_t)n;
        }
        if (pass == 0) g_sim.run_ns(1000.0);                       // the socket's timeout: a microsecond
    }
    errno = EAGAIN;
    return -1;
}
int sim_nanosleep(const struct timespec* ts, struct timespec*) {
    g_sim.run_ns(ts->tv_sec * 1e9 + ts->tv_nsec);
    return 0;
}
int sim_clock_gettime(clockid_t, struct timespec* ts) {
    double ns = g_sim.now_ns();
    ts->tv_sec = (time_t)std::floor(ns / 1e9);
    ts->tv_nsec = (long)(ns - ts->tv_sec * 1e9);
    return 0;
}
// for the program that runs the master
void   sim_start(int argc, char** argv) { g_sim.init(argc, argv); }
void   sim_finish(void) { g_sim.finish(); }
void   sim_link(int port, int up) { g_sim.link[port] = up; }
void   sim_cfg(int out_len, int in_len) { g_sim.out_len = out_len; g_sim.in_len = in_len; }
void   sim_run_us(double us) { g_sim.run_ns(us * 1000.0); }
double sim_now_us(void) { return g_sim.now_ns() / 1000.0; }
int    sim_pdi_r(int addr, int* err) { return g_sim.pdi(false, addr, 0, err); }
int    sim_pdi_w(int addr, int data) { int err = 0; g_sim.pdi(true, addr, data, &err); return err; }
int    sim_al_status(void) { return g_sim.al_status; }
int    sim_flags(void) { return g_sim.flags; }
long   sim_sm_evts(int n) { return g_sim.sm_evts[n]; }
long   sim_bad_frames(void) { return g_bad_frames; }
long   sim_frames_sent(void) { return g_sent; }
long   sim_frames_received(void) { return g_received; }
}
