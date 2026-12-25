# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Read a placed and routed die back and say what of the chip's lies over each SERDES macro: over an
inductor and its margin there must be nothing, on any layer.
python3 pnr/check_clear.py build/pnr/die.def"""
import json
import os
import sys

import klayout.db as db

HERE = os.path.dirname(os.path.abspath(__file__))
PDK = os.path.join(os.environ.get("PDK_ROOT", "/usr/local/src/IHP-Open-PDK"), "ihp-sg13g2", "libs.ref")
LEFS = [PDK + "/sg13g2_stdcell/lef/sg13g2_tech.lef", PDK + "/sg13g2_stdcell/lef/sg13g2_stdcell.lef",
        PDK + "/sg13g2_sram/lef/RM_IHPSG13_2P_512x8_c2_bm_bist.lef", os.path.join(HERE, "..", "build", "d2d", "macro", "d2d_serdes.lef")]
rec = json.load(open(os.path.join(HERE, "..", "build", "d2d", "macro", "d2d_serdes.json")))

ly = db.Layout()
opt = db.LoadLayoutOptions()
opt.lefdef_config.lef_files = LEFS
opt.lefdef_config.read_lef_with_def = False
ly.read(sys.argv[1], opt)
top, dbu = ly.top_cell(), ly.dbu
macros = [i for i in top.each_inst() if i.cell.name == "d2d_serdes"]
zones, wholes = [], []
for inst in macros:
    t = db.DCplxTrans(inst.cplx_trans.to_itrans(dbu)) if hasattr(inst.cplx_trans, "to_itrans") else None
    tr = db.DCplxTrans(inst.dcplx_trans)
    for ind in rec["inductors"]:
        zones.append(db.DBox(*ind["closed_um"]).transformed(tr))
    wholes.append(db.DBox(0, 0, rec["size_um"][0], rec["size_um"][1]).transformed(tr))
    print("macro at", wholes[-1], "closed over", zones[-1])
everywhere, over_zone, over_macro = {}, {}, {}
for li in ly.layer_indexes():
    name = ly.get_info(li).name
    if name == "OUTLINE":
        continue
    it = ly.begin_shapes(top, li)
    while not it.at_end():
        cell = ly.cell(it.cell_index())
        if cell.name != "d2d_serdes" and not cell.name.startswith("sg13g2_") and not cell.name.startswith("RM_IHP"):
            box = it.shape().bbox().transformed(it.trans()).to_dtype(dbu)
            everywhere[name] = everywhere.get(name, 0) + 1
            if any(box.overlaps(z) for z in zones):
                over_zone[name] = over_zone.get(name, 0) + 1
            if any(box.overlaps(w) for w in wholes):
                over_macro[name] = over_macro.get(name, 0) + 1
        it.next()
print("shapes of the chip:", dict(sorted(everywhere.items())))
print("over the macros:", dict(sorted(over_macro.items())))
print("over an inductor or its margin:", dict(sorted(over_zone.items())) or "nothing")
sys.exit(1 if over_zone else 0)
