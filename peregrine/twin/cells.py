# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""What a twin's devices cover, as the process's own cell generators draw them.

This is not a layout.  Each device of a twin is drawn alone by the generator
the PDK gives KLayout for it (IHP's `sg13g2_pycell_lib`), and the bounding
boxes are added up: transistors with their contacts and wells, resistors with
their ends, capacitors with their plates.  Nothing is placed, shared or wired.
A layout is larger, by the wiring, the spacing between unlike devices and
whatever matching asks for; by how much is not known until one is made.  The
sum is the least a twin could cover, and gives the size of the thing.

It needs KLayout (`klayout` on PATH) and the PDK (`PDK_ROOT`).
"""

import json
import os
import shutil
import subprocess
import tempfile

from ..pdk import sg13g2

# Run by KLayout, which has the `pya` module the PDK's generators are written to.
_SCRIPT = r'''
import json, os, sys
import pya
root = os.path.join(os.environ["PGRIN_PDK"], "libs.tech", "klayout", "python")
for p in (root, os.path.join(root, "pycell4klayout-api", "source", "python")):
    sys.path.insert(0, p)
import sg13g2_pycell_lib
from sg13g2_pycell_lib.ihp import utility_functions as uf
lib = pya.Library.library_by_name("SG13_dev", "sg13g2")
layout = pya.Layout()
layout.dbu = 0.001
out = []
for dev in json.load(open(os.environ["PGRIN_DEVICES"])):
    decl = lib.layout().pcell_declaration(dev["cell"])
    given = dict(dev["params"])
    values = {p.name: p.default for p in decl.get_parameters()}
    if "R" in given:
        # A resistor by its value: the length the PDK works out for it.
        r = float(given.pop("R"))
        w = given.get("w", values["w"])
        given["l"] = "%.4gu" % (1e6 * uf.CbResCalc("l", r, 0, w, 0, values["ps"], dev["cell"]))
    values.update(given)
    cell = layout.cell(layout.add_pcell_variant(lib, lib.layout().pcell_id(dev["cell"]),
                                                [values[p.name] for p in decl.get_parameters()]))
    box = cell.dbbox()
    out.append(dict(dev, params=given, width=box.width(), height=box.height()))
json.dump(out, open(os.environ["PGRIN_OUT"], "w"))
'''


def _library(pdk_root=None):
    return os.path.join(sg13g2.pdk_root(pdk_root), sg13g2.PDK)


def available(pdk_root=None):
    """True when KLayout and the PDK's cell generators are both there."""
    try:
        lib = os.path.join(_library(pdk_root), "libs.tech", "klayout", "python", "sg13g2_pycell_lib")
    except ValueError:
        return False
    return bool(shutil.which("klayout")) and os.path.isdir(lib)


def draw(devices, pdk_root=None, timeout=300.0):
    """Draw each device with the PDK's generator and measure it.

    devices: [dict(name, cell, params, count)]: cell is the generator's name
    (pmos, nmos, rppd, cmim ...) and params its parameters as the PDK spells
    them (w and l as '8u', ng, a capacitor's C as '40f'); a resistor may be
    given by its value, R in ohms, and its width.
    Returns the same dicts with width and height in micrometres.
    """
    with tempfile.TemporaryDirectory(prefix="pgrin-cells-") as tmp:
        script, wanted, got = (os.path.join(tmp, f) for f in ("cells.py", "devices.json", "drawn.json"))
        with open(script, "w") as f:
            f.write(_SCRIPT)
        with open(wanted, "w") as f:
            json.dump(devices, f)
        env = dict(os.environ, PGRIN_PDK=_library(pdk_root), PGRIN_DEVICES=wanted, PGRIN_OUT=got)
        try:
            run = subprocess.run(["klayout", "-zz", "-r", script], env=env, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, universal_newlines=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ValueError("KLayout did not draw the devices: %s" % e)
        if run.returncode != 0 or not os.path.exists(got):
            raise ValueError("KLayout did not draw the devices:\n%s" % run.stdout[-800:])
        with open(got) as f:
            return json.load(f)


def cover(devices, pdk_root=None):
    """What the devices cover: dict(total, by kind, cells), areas in m^2."""
    cells = draw(devices, pdk_root)
    kinds = {}
    for c in cells:
        area = c["width"] * c["height"] * c["count"] * 1e-12
        kinds[c["kind"]] = kinds.get(c["kind"], 0.0) + area
    return dict(total=sum(kinds.values()), kinds=kinds, cells=cells)
