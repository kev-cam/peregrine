# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""A picture of a placed and routed die from its DEF: python3 pnr/picture.py build/pnr/die.def out.png"""
import os
import sys

import klayout.db as db
import klayout.lay as lay

PDK = os.path.join(os.environ.get("PDK_ROOT", "/usr/local/src/IHP-Open-PDK"), "ihp-sg13g2", "libs.ref")
LEFS = [PDK + "/sg13g2_stdcell/lef/sg13g2_tech.lef", PDK + "/sg13g2_stdcell/lef/sg13g2_stdcell.lef",
        PDK + "/sg13g2_sram/lef/RM_IHPSG13_2P_512x8_c2_bm_bist.lef",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "build", "d2d", "macro", "d2d_serdes.lef")]
COLOURS = {"Metal1": 0x3060C0, "Metal2": 0xC04040, "Metal3": 0x30A050, "Metal4": 0xB08020, "Metal5": 0x8040B0,
           "TopMetal1": 0x808080, "TopMetal2": 0xC0A060, "OUTLINE": 0x000000}

src, dst = sys.argv[1], sys.argv[2]
view = lay.LayoutView()
opt = db.LoadLayoutOptions()
opt.lefdef_config.lef_files = LEFS
opt.lefdef_config.read_lef_with_def = False
view.load_layout(src, opt, True)
view.max_hier()
it = view.begin_layers()
while not it.at_end():
    p = it.current()
    name = p.source_name.split(".")[0] if p.source_name else ""
    full = p.source_name or ""
    show = name in COLOURS and (full == name or full.endswith(".PIN") or full.endswith(".OBS") or name == "OUTLINE")
    p.visible = show
    if show:
        c = COLOURS[name]
        p.fill_color = p.frame_color = c
        # 0 is solid, 1 hollow: the outline and what is closed to routing are drawn as frames
        p.dither_pattern = 1 if (name == "OUTLINE" or full.endswith(".OBS")) else (9 if name.startswith("Top") else 0)
        p.transparent = True
        p.width = 1
    view.set_layer_properties(it, p)
    it.next()
view.set_config("background-color", "#ffffff")
view.set_config("grid-visible", "false")
view.set_config("text-visible", "false")
view.set_config("ghost-cells-visible", "false")       # the standard cells, which the LEF gives no shapes for
view.set_config("inst-visible", "false")
view.zoom_fit()
view.save_image(dst, 2400, 1600)
print("wrote", dst)
