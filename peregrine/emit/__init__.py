# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Emitters: the Verilog-AMS model and the harness that runs it."""

import json
import os

from .vams import emit_blocks
from .vamos import emit_harness
from .report import design_record, report_text


def write_all(design, outdir):
    """Write the model, the harness, the design record and the report.

    Returns the list of paths written, relative to outdir.
    """
    name = design.spec.name
    written = []

    def put(rel, text, mode=0o644):
        path = os.path.join(outdir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        os.chmod(path, mode)
        written.append(rel)

    blocks = emit_blocks(design)
    for fname, text in sorted(blocks.items()):
        put(os.path.join("vams", fname), text)
    for fname, (text, mode) in sorted(emit_harness(design, sorted(blocks)).items()):
        put(os.path.join("vamos", fname), text, mode)
    put(name + ".json", json.dumps(design_record(design), indent=1) + "\n")
    put(name + ".md", report_text(design))
    return written
