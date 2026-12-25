# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""A device's description, once, and from it the two things a master reads:
the EEPROM image (SII, as ETG.2010 lays it out) and the ESI file (XML, as
ETG.2000 has it).

The device described is one this controller can be without a processor: no
mailbox, fixed process data, outputs through SyncManager 0 and inputs through
SyncManager 1.  It has no distributed clocks: the ESI file has no Dc element
and the EEPROM no DC category, so a master offers "free run" and
"SM-synchronous" and nothing else.
"""
import struct
from xml.sax.saxutils import escape

from ecat import crc8_sii

# The vendor id is not ours: ETG assigns them.  This one is a placeholder
# that must be replaced before a device is given to anybody.
PLACEHOLDER_VENDOR = 0x00000C5C


class Device:
    def __init__(self, name="D2D digital I/O", out_bytes=4, in_bytes=2, vendor_id=PLACEHOLDER_VENDOR,
                 vendor_name="(vendor)", product_code=0x00010001, revision=0x00000001, serial=0,
                 group="D2D", out_start=0x1000, in_start=0x1010, pdi_ctrl=0x0080, eeprom_bytes=2048,
                 ports=2):
        self.name, self.out_bytes, self.in_bytes = name, out_bytes, in_bytes
        self.vendor_id, self.vendor_name = vendor_id, vendor_name
        self.product_code, self.revision, self.serial, self.group = product_code, revision, serial, group
        self.out_start, self.in_start, self.pdi_ctrl = out_start, in_start, pdi_ctrl
        self.eeprom_bytes, self.ports = eeprom_bytes, ports
        if out_bytes and in_bytes:
            assert in_start >= out_start + 3 * out_bytes or out_start >= in_start + 3 * in_bytes, \
                "a buffered SyncManager takes three times its length"

    # SyncManagers as (start, length, control, enable, type): 3 = outputs, 4 = inputs
    def sms(self):
        out = (self.out_start, self.out_bytes, 0x64, 1 if self.out_bytes else 0, 3 if self.out_bytes else 0)
        inp = (self.in_start, self.in_bytes, 0x20, 1 if self.in_bytes else 0, 4 if self.in_bytes else 0)
        return [out, inp]

    def pdos(self):
        """(receive PDOs, transmit PDOs), each [(index, name, SyncManager, [(index, sub, name, bits)])]."""
        rx = [(0x1600, "Outputs", 0, [(0x7000, i + 1, "Output %d" % i, 8) for i in range(self.out_bytes)])] \
            if self.out_bytes else []
        tx = [(0x1A00, "Inputs", 1, [(0x6000, i + 1, "Input %d" % i, 8) for i in range(self.in_bytes)])] \
            if self.in_bytes else []
        return rx, tx

    # ------------------------------------------------------------------ SII
    def sii(self):
        w = [0] * 64
        w[0], w[4] = self.pdi_ctrl, 0
        raw = b"".join(struct.pack("<H", x) for x in w[:7])
        w[7] = crc8_sii(raw)
        w[8], w[9] = self.vendor_id & 0xFFFF, self.vendor_id >> 16
        w[10], w[11] = self.product_code & 0xFFFF, self.product_code >> 16
        w[12], w[13] = self.revision & 0xFFFF, self.revision >> 16
        w[14], w[15] = self.serial & 0xFFFF, self.serial >> 16
        w[0x3E] = self.eeprom_bytes * 8 // 1024 - 1
        w[0x3F] = 1
        img = b"".join(struct.pack("<H", x) for x in w)

        strings = []

        def s_idx(text):
            if text not in strings:
                strings.append(text)
            return strings.index(text) + 1

        def cat(kind, data):
            data = data + b"\x00" * (len(data) & 1)
            return struct.pack("<HH", kind, len(data) // 2) + data

        rx, tx = self.pdos()
        name_i, group_i = s_idx(self.name), s_idx(self.group)

        def pdo_cat(kind, pdos):
            d = b""
            for index, name, sm, entries in pdos:
                d += struct.pack("<HBBBBH", index, len(entries), sm, 0, s_idx(name), 0)
                for e_index, sub, e_name, bits in entries:
                    d += struct.pack("<HBBBBH", e_index, sub, s_idx(e_name), 0x05, bits, 0)    # USINT
            return cat(kind, d) if pdos else b""

        pdo_rx, pdo_tx = pdo_cat(51, rx), pdo_cat(50, tx)
        general = bytearray(32)
        general[0], general[2], general[3] = group_i, name_i, name_i
        general[11] = 0x00
        port_nibbles = sum(0x1 << (4 * p) for p in range(self.ports))          # MII at each port
        general[16:18] = struct.pack("<H", port_nibbles)
        fmmu = bytes([1 if self.out_bytes else 0xFF, 2 if self.in_bytes else 0xFF])
        sm = b"".join(struct.pack("<HHBBBB", start, length, ctrl, 0, en, typ) for start, length, ctrl, en, typ in self.sms())
        st = bytes([len(strings)]) + b"".join(bytes([len(t)]) + t.encode("ascii") for t in strings)
        img += cat(10, st) + cat(30, bytes(general)) + cat(40, fmmu) + cat(41, sm) + pdo_tx + pdo_rx
        img += struct.pack("<H", 0xFFFF)
        assert len(img) <= self.eeprom_bytes, "the EEPROM is too small for this description"
        return img + b"\xff" * (self.eeprom_bytes - len(img))

    # ------------------------------------------------------------------ ESI
    def esi(self):
        rx, tx = self.pdos()
        x = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<EtherCATInfo xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
             'xsi:noNamespaceSchemaLocation="EtherCATInfo.xsd" Version="1.6">',
             "  <Vendor>", "    <Id>#x%08X</Id>" % self.vendor_id, "    <Name>%s</Name>" % escape(self.vendor_name),
             "  </Vendor>", "  <Descriptions>", "    <Groups>", "      <Group>",
             "        <Type>%s</Type>" % escape(self.group), "        <Name>%s</Name>" % escape(self.group),
             "      </Group>", "    </Groups>", "    <Devices>",
             '      <Device Physics="%s">' % ("Y" * self.ports),
             '        <Type ProductCode="#x%08X" RevisionNo="#x%08X">%s</Type>' % (
                 self.product_code, self.revision, escape(self.name)),
             "        <Name>%s</Name>" % escape(self.name),
             "        <GroupType>%s</GroupType>" % escape(self.group)]
        if self.out_bytes:
            x.append("        <Fmmu>Outputs</Fmmu>")
        if self.in_bytes:
            x.append("        <Fmmu>Inputs</Fmmu>")
        for (start, length, ctrl, en, typ), label in zip(self.sms(), ("Outputs", "Inputs")):
            if typ:
                x.append('        <Sm StartAddress="#x%04X" ControlByte="#x%02X" DefaultSize="%d" Enable="%d">%s</Sm>' % (
                    start, ctrl, length, en, label))
            else:
                x.append("        <Sm/>")
        for tag, pdos in (("RxPdo", rx), ("TxPdo", tx)):
            for index, name, sm, entries in pdos:
                x += ['        <%s Fixed="1" Mandatory="1" Sm="%d">' % (tag, sm),
                      "          <Index>#x%04X</Index>" % index, "          <Name>%s</Name>" % escape(name)]
                for e_index, sub, e_name, bits in entries:
                    x += ["          <Entry>", "            <Index>#x%04X</Index>" % e_index,
                          "            <SubIndex>%d</SubIndex>" % sub, "            <BitLen>%d</BitLen>" % bits,
                          "            <Name>%s</Name>" % escape(e_name), "            <DataType>USINT</DataType>",
                          "          </Entry>"]
                x.append("        </%s>" % tag)
        # No <Dc> element: the device has no distributed clocks, and a master
        # reading this file offers no DC mode for it.
        img = self.sii()
        x += ["        <Eeprom>", "          <ByteSize>%d</ByteSize>" % self.eeprom_bytes,
              "          <ConfigData>%s</ConfigData>" % img[:14].hex().upper(),
              "        </Eeprom>", "      </Device>", "    </Devices>", "  </Descriptions>", "</EtherCATInfo>", ""]
        return "\n".join(x)


if __name__ == "__main__":
    import sys
    d = Device()
    if len(sys.argv) > 2:
        open(sys.argv[1], "w").write(" ".join("%02x" % b for b in d.sii()))
        open(sys.argv[2], "w").write(d.esi())
    else:
        sys.stdout.write(d.esi())
