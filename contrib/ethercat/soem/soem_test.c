// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
/* SOEM, as it is, against the simulated controller: find the slave, read its
 * EEPROM, configure it from what the EEPROM says, take it to Operational,
 * exchange process data, let the watchdog run out, and take it down again.
 * The steps are those of SOEM's own slaveinfo and simple_test.
 * Prints what it found and "RESULT pass" or "RESULT fail". */
#include <stdio.h>
#include <string.h>
#include "ethercat.h"

void   sim_start(int argc, char** argv);
void   sim_finish(void);
void   sim_link(int port, int up);
void   sim_cfg(int out_len, int in_len);
void   sim_run_us(double us);
double sim_now_us(void);
int    sim_pdi_r(int addr, int* err);
int    sim_pdi_w(int addr, int data);
int    sim_al_status(void);
long   sim_sm_evts(int n);
long   sim_bad_frames(void);
long   sim_frames_sent(void);
long   sim_frames_received(void);

static char IOmap[4096];
static int fails = 0;
#define CHECK(cond, ...) do { if (!(cond)) { fails++; printf("FAIL: " __VA_ARGS__); printf("\n"); } } while (0)

int main(int argc, char** argv)
{
   int n, i, k, wkc, expected, chk, err;
   sim_start(argc, argv);
   sim_cfg(4, 2);
   sim_link(0, 1);
   sim_run_us(400.0);

   if (!ec_init("sim")) { printf("RESULT fail (ec_init)\n"); return 1; }
   n = ec_config_init(FALSE);
   printf("slaves found: %d\n", n);
   CHECK(n == 1, "one slave expected");
   if (n < 1) { printf("RESULT fail\n"); return 1; }

   printf("name '%s'  vendor %8.8x  product %8.8x  revision %8.8x\n", ec_slave[1].name,
          (int)ec_slave[1].eep_man, (int)ec_slave[1].eep_id, (int)ec_slave[1].eep_rev);
   printf("configured address %4.4x  alias %4.4x  has DC %d  topology %d  active ports %x  mailbox length %d  protocols %x\n",
          ec_slave[1].configadr, ec_slave[1].aliasadr, ec_slave[1].hasdc, ec_slave[1].topology,
          ec_slave[1].activeports, ec_slave[1].mbx_l, ec_slave[1].mbx_proto);
   CHECK(ec_slave[1].eep_man == 0x00000C5C && ec_slave[1].eep_id == 0x00010001, "identity from the EEPROM");
   CHECK(ec_slave[1].hasdc == 0, "the slave must not claim distributed clocks");
   CHECK(ec_slave[1].mbx_l == 0, "no mailbox");
   CHECK(ec_slave[1].configadr == 0x1001, "configured address");
   CHECK(strcmp(ec_slave[1].name, "D2D digital I/O") == 0, "name from the EEPROM's strings");
   CHECK(ec_slave[1].topology == 1 && ec_slave[1].activeports == 1, "one open port");

   /* what an application does before Safe-Operational: give its inputs once */
   sim_pdi_w(0x1010, 0x00); sim_pdi_w(0x1011, 0x00);

   ec_config_map(&IOmap);
   CHECK(ec_configdc() == 0, "ec_configdc found a clock");
   printf("outputs %d bits (%d bytes)  inputs %d bits (%d bytes)\n", ec_slave[1].Obits, (int)ec_slave[1].Obytes,
          ec_slave[1].Ibits, (int)ec_slave[1].Ibytes);
   for (i = 0; i < 4; i++)
      printf("  SM%d: start %4.4x length %4d flags %8.8x type %d\n", i, ec_slave[1].SM[i].StartAddr,
             ec_slave[1].SM[i].SMlength, (int)ec_slave[1].SM[i].SMflags, ec_slave[1].SMtype[i]);
   for (i = 0; i < ec_slave[1].FMMUunused; i++)
      printf("  FMMU%d: logical %8.8x length %d bits %d..%d -> physical %4.4x bit %d type %d active %d\n", i,
             (int)ec_slave[1].FMMU[i].LogStart, ec_slave[1].FMMU[i].LogLength, ec_slave[1].FMMU[i].LogStartbit,
             ec_slave[1].FMMU[i].LogEndbit, ec_slave[1].FMMU[i].PhysStart, ec_slave[1].FMMU[i].PhysStartBit,
             ec_slave[1].FMMU[i].FMMUtype, ec_slave[1].FMMU[i].FMMUactive);
   CHECK(ec_slave[1].Obits == 32 && ec_slave[1].Ibits == 16, "process data sizes from the EEPROM's PDOs");

   ec_statecheck(0, EC_STATE_SAFE_OP, EC_TIMEOUTSTATE * 4);
   ec_readstate();
   printf("state %2.2x  AL status code %4.4x (%s)\n", ec_slave[1].state, ec_slave[1].ALstatuscode,
          ec_ALstatuscode2string(ec_slave[1].ALstatuscode));
   CHECK(ec_slave[1].state == EC_STATE_SAFE_OP, "Safe-Operational not reached");

   expected = (ec_group[0].outputsWKC * 2) + ec_group[0].inputsWKC;
   printf("expected working counter %d\n", expected);
   ec_slave[0].state = EC_STATE_OPERATIONAL;
   ec_send_processdata();
   ec_receive_processdata(EC_TIMEOUTRET);
   ec_writestate(0);
   chk = 200;
   do {
      ec_send_processdata();
      ec_receive_processdata(EC_TIMEOUTRET);
      ec_statecheck(0, EC_STATE_OPERATIONAL, 50000);
   } while (chk-- && (ec_slave[0].state != EC_STATE_OPERATIONAL));
   printf("state %2.2x after %d tries\n", ec_slave[0].state, 200 - chk);
   CHECK(ec_slave[0].state == EC_STATE_OPERATIONAL, "Operational not reached");

   if (ec_slave[0].state == EC_STATE_OPERATIONAL) {
      int bad_wkc = 0, bad_out = 0, bad_in = 0;
      for (i = 0; i < 200; i++) {
         for (k = 0; k < 4; k++) ec_slave[1].outputs[k] = (uint8)(i * 7 + k * 31 + 1);
         sim_pdi_w(0x1010, (i * 3 + 5) & 0xFF); sim_pdi_w(0x1011, (i * 11 + 9) & 0xFF);
         ec_send_processdata();
         wkc = ec_receive_processdata(EC_TIMEOUTRET);
         if (wkc != expected) bad_wkc++;
         for (k = 0; k < 4; k++) if (sim_pdi_r(0x1000 + k, &err) != ec_slave[1].outputs[k] || err) bad_out++;
         if (ec_slave[1].inputs[0] != ((i * 3 + 5) & 0xFF) || ec_slave[1].inputs[1] != ((i * 11 + 9) & 0xFF)) bad_in++;
         sim_run_us(50.0);
      }
      printf("200 cycles: %d with a wrong working counter, %d outputs wrong at the application, %d inputs wrong at the master\n",
             bad_wkc, bad_out, bad_in);
      CHECK(bad_wkc == 0 && bad_out == 0 && bad_in == 0, "process data");
      printf("the application saw %ld output events\n", sim_sm_evts(0));

      /* no more outputs: the slave's watchdog (100 ms) takes it to Safe-Operational with an error */
      sim_run_us(120000.0);
      ec_readstate();
      printf("without outputs: state %2.2x  AL status code %4.4x (%s)\n", ec_slave[1].state, ec_slave[1].ALstatuscode,
             ec_ALstatuscode2string(ec_slave[1].ALstatuscode));
      CHECK(ec_slave[1].state == (EC_STATE_SAFE_OP + EC_STATE_ERROR) && ec_slave[1].ALstatuscode == 0x001B, "watchdog");
      ec_slave[1].state = EC_STATE_SAFE_OP + EC_STATE_ACK;
      ec_writestate(1);
      ec_statecheck(1, EC_STATE_SAFE_OP, EC_TIMEOUTSTATE);
      CHECK(ec_slave[1].state == EC_STATE_SAFE_OP, "error not acknowledged");
   }

   ec_slave[0].state = EC_STATE_INIT;
   ec_writestate(0);
   ec_statecheck(0, EC_STATE_INIT, EC_TIMEOUTSTATE);
   CHECK(ec_slave[0].state == EC_STATE_INIT, "Init not reached");
   ec_close();
   printf("frames sent %ld, received %ld, damaged %ld; simulated time %.1f ms\n", sim_frames_sent(), sim_frames_received(),
          sim_bad_frames(), sim_now_us() / 1000.0);
   CHECK(sim_bad_frames() == 0, "damaged frames");
   printf(fails ? "RESULT fail (%d)\n" : "RESULT pass\n", fails);
   sim_finish();
   return fails ? 1 : 0;
}
