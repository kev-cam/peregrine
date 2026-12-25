# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""SOEM, somebody else's master, against the model (see soem/).  Skipped where
the program has not been built (`make build/soem_test`, which needs a SOEM
checkout)."""
import os
import subprocess
import tempfile
import unittest
from xml.dom import minidom

from sii import Device

HERE = os.path.dirname(os.path.abspath(__file__))
PROG = os.path.join(HERE, "..", "build", "soem_test")


@unittest.skipUnless(os.path.exists(PROG), "build/soem_test is not built")
class TestSoem(unittest.TestCase):
    def test_soem_brings_the_slave_up_and_exchanges_process_data(self):
        with tempfile.NamedTemporaryFile("w", suffix=".hex", delete=False) as f:
            f.write(" ".join("%02x" % b for b in Device().sii()))
        try:
            out = subprocess.run([PROG, "+ee=" + f.name], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 universal_newlines=True, timeout=300).stdout
        finally:
            os.unlink(f.name)
        self.assertIn("RESULT pass", out, out)
        self.assertIn("has DC 0", out)
        self.assertIn("200 cycles: 0 with a wrong working counter, 0 outputs wrong at the application, "
                      "0 inputs wrong at the master", out)
        self.assertIn("AL status code 001b (Sync manager watchdog)", out)


class TestDescription(unittest.TestCase):
    def test_the_esi_file_has_no_distributed_clocks(self):
        doc = minidom.parseString(Device().esi().encode("utf-8"))
        self.assertEqual(len(doc.getElementsByTagName("Dc")), 0)
        self.assertEqual(len(doc.getElementsByTagName("OpMode")), 0)
        self.assertEqual([e.firstChild.data for e in doc.getElementsByTagName("Fmmu")], ["Outputs", "Inputs"])
        self.assertEqual(len(doc.getElementsByTagName("RxPdo")), 1)
        self.assertEqual(len(doc.getElementsByTagName("TxPdo")), 1)

    def test_the_eeprom_image_has_no_dc_category_and_a_right_checksum(self):
        import struct
        from ecat import crc8_sii
        img = Device().sii()
        self.assertEqual(crc8_sii(img[:14]), img[14])
        a, cats = 0x80, []
        while True:
            kind, words = struct.unpack("<HH", img[a:a + 4])
            if kind == 0xFFFF:
                break
            cats.append(kind)
            a += 4 + 2 * words
        self.assertEqual(cats, [10, 30, 40, 41, 50, 51])
        self.assertNotIn(60, cats)                                  # 60 is the DC category


if __name__ == "__main__":
    unittest.main()
