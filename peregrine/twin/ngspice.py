# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Run a twin on ngspice with the PDK's own model library.

This is a second opinion: another simulator, and the PDK's device wrappers
and model files as the PDK ships them, where the vamos runs use cards that
pgrin worked out from those files.
"""

import os
import shutil
import signal
import subprocess
import tempfile

import numpy as np

from ..pdk import sg13g2


def available():
    """ngspice and a Verilog-A compiler are both there."""
    return bool(shutil.which("ngspice") and shutil.which("openvaf-r"))


def compile_models(cache_dir, pdk_root=None):
    """The PDK's PSP 103 models compiled for ngspice; returns the .osdi paths.

    They are compiled into `cache_dir`, not into the PDK.
    """
    src = os.path.dirname(sg13g2.psp_source(pdk_root))
    # ngspice is run in a directory of its own: the paths it is given must
    # not depend on where pgrin was started.
    cache_dir = os.path.abspath(cache_dir)
    os.makedirs(cache_dir, exist_ok=True)
    out = []
    for stem in ("psp103", "psp103_nqs"):
        osdi = os.path.join(cache_dir, stem + ".osdi")
        if not os.path.isfile(osdi):
            run = subprocess.run(["openvaf-r", "-D__NGSPICE__", "-o", osdi, os.path.join(src, stem + ".va")],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
            if run.returncode != 0 or not os.path.isfile(osdi):
                raise ValueError("openvaf-r could not compile %s.va:\n%s" % (stem, run.stdout[-800:]))
        out.append(osdi)
    return out


def _threads():
    """A line that tells ngspice how many threads to evaluate devices with:
    $PGRIN_NGSPICE_THREADS, or nothing (ngspice's own choice).  Several runs
    at once ($PGRIN_JOBS) are better off with few threads each."""
    n = os.environ.get("PGRIN_NGSPICE_THREADS", "")
    return "set num_threads=%d\n" % int(n) if n.isdigit() and int(n) > 0 else ""


class Trace:
    """One node's waveform, with the calls the twin's measurements use."""

    def __init__(self, t, v):
        self.t, self._v = t, v

    def col(self, suffix):
        return self._v

    def at(self, suffix, times):
        return np.interp(times, self.t, self._v)


def run(netlist, node, tstep, tstop, cache_dir, pdk_root=None, timeout=600.0):
    """Simulate `netlist` (SPICE text using the PDK's wrappers; no models, no
    analysis) and return the Trace of `node`.
    """
    models = compile_models(cache_dir, pdk_root)
    lib = os.path.join(sg13g2.pdk_root(pdk_root), sg13g2.PDK, "libs.tech", "ngspice", "models")
    work = tempfile.mkdtemp(prefix="pgrin-ngspice-")
    try:
        with open(os.path.join(work, ".spiceinit"), "w") as f:
            f.write("setcs sourcepath = ( $sourcepath %s )\n" % lib)
        with open(os.path.join(work, "deck.cir"), "w") as f:
            f.write("* pgrin: a twin on ngspice with the PDK's library\n"
                    ".lib cornerMOSlv.lib mos_tt\n.temp %g\n%s\n.end\n" % (sg13g2.TEMP, netlist))
        # The models have to be loaded before the netlist is read.
        with open(os.path.join(work, "run.sp"), "w") as f:
            f.write("* run\n.control\n%s\nsource deck.cir\ntran %.6g %.6g\nwrdata out.txt v(%s)\nquit\n.endc\n.end\n"
                    % ("\n".join("osdi " + m for m in models), tstep, tstop, node))
        proc = subprocess.Popen(["ngspice", "-b", "run.sp"], cwd=work, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True, start_new_session=True)
        try:
            log, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            raise ValueError("ngspice gave no result after %g s" % timeout)
        out = os.path.join(work, "out.txt")
        # ngspice 44 can crash while quitting after the data is written, so
        # the data, not the exit status, says whether the run worked.
        if not os.path.isfile(out) or os.path.getsize(out) == 0:
            tail = "\n".join(l[:200] for l in log.strip().splitlines()[-12:])
            raise ValueError("ngspice wrote no waveform:\n%s" % tail)
        data = np.loadtxt(out)
        if data.ndim != 2 or len(data) < 10 or data[-1, 0] < 0.99 * tstop:
            raise ValueError("ngspice stopped at %s of %g s" % (data[-1, 0] if data.ndim == 2 else "?", tstop))
        return Trace(data[:, 0], data[:, 1])
    finally:
        shutil.rmtree(work, ignore_errors=True)


def waves(netlist, signals, tstep, tstop, cache_dir, pdk_root=None, timeout=None, corner="mos_tt",
          temp=None):
    """Simulate `netlist` at a corner of the PDK's library and return
    (time, [the waveform of each of `signals`]); a signal is what ngspice
    calls it, v(node) or i(source).

    timeout: seconds the run may take; by default $PGRIN_NGSPICE_TIMEOUT, or
    three hours (a circuit extracted from a layout, on one thread of a
    machine that is running a dozen others, takes the better part of one).
    """
    if timeout is None:
        try:
            timeout = float(os.environ.get("PGRIN_NGSPICE_TIMEOUT", "") or 10800.0)
        except ValueError:
            timeout = 10800.0
    models = compile_models(cache_dir, pdk_root)
    lib = os.path.join(sg13g2.pdk_root(pdk_root), sg13g2.PDK, "libs.tech", "ngspice", "models")
    work = tempfile.mkdtemp(prefix="pgrin-ngspice-")
    try:
        with open(os.path.join(work, ".spiceinit"), "w") as f:
            f.write("setcs sourcepath = ( $sourcepath %s )\n" % lib)
        with open(os.path.join(work, "deck.cir"), "w") as f:
            # Only what is asked for is kept: a circuit extracted from a layout has
            # thousands of nodes, and their waveforms are gigabytes.
            f.write("* pgrin: a twin on ngspice with the PDK's library\n"
                    ".lib cornerMOSlv.lib %s\n.temp %g\n%s\n.save %s\n.end\n"
                    % (corner, sg13g2.TEMP if temp is None else temp, netlist, " ".join(signals)))
        with open(os.path.join(work, "run.sp"), "w") as f:
            f.write("* run\n.control\n%s%s\nsource deck.cir\ntran %.6g %.6g\nwrdata out.txt %s\nquit\n.endc\n.end\n"
                    % (_threads(), "\n".join("osdi " + m for m in models), tstep, tstop, " ".join(signals)))
        proc = subprocess.Popen(["ngspice", "-b", "run.sp"], cwd=work, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True, start_new_session=True)
        try:
            log, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            raise ValueError("ngspice gave no result after %g s" % timeout)
        out = os.path.join(work, "out.txt")
        if not os.path.isfile(out) or os.path.getsize(out) == 0:
            tail = "\n".join(l[:200] for l in log.strip().splitlines()[-12:])
            raise ValueError("ngspice wrote no waveform:\n%s" % tail)
        data = np.loadtxt(out)
        if data.ndim != 2 or len(data) < 10 or data[-1, 0] < 0.99 * tstop:
            raise ValueError("ngspice stopped at %s of %g s" % (data[-1, 0] if data.ndim == 2 else "?", tstop))
        return data[:, 0], [data[:, 2 * i + 1] for i in range(len(signals))]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def noise_current(netlist, sense, source, cache_dir=None, pdk_root=None, f_lo=1e4, f_hi=1e11,
                  models=True, timeout=300.0):
    """Noise current through the voltage source `sense` of `netlist` (SPICE
    text with its sources, at a DC operating point), by ngspice's noise
    analysis with `source` as the input: (frequencies in Hz, A/sqrt(Hz)).

    models: load the PDK's library and compiled models (a netlist of plain
    elements needs neither).
    """
    work = tempfile.mkdtemp(prefix="pgrin-ngspice-")
    try:
        load, lib = "", ""
        if models:
            osdi = compile_models(cache_dir, pdk_root)
            path = os.path.join(sg13g2.pdk_root(pdk_root), sg13g2.PDK, "libs.tech", "ngspice", "models")
            with open(os.path.join(work, ".spiceinit"), "w") as f:
                f.write("setcs sourcepath = ( $sourcepath %s )\n" % path)
            load, lib = "\n".join("osdi " + m for m in osdi), ".lib cornerMOSlv.lib mos_tt\n"
        with open(os.path.join(work, "deck.cir"), "w") as f:
            # A current-controlled source turns the current into a voltage
            # the analysis can take as its output, and adds no noise.
            f.write("* pgrin: noise of a twin\n%s.temp %g\n%s\nhnz nz 0 %s 1\n.end\n"
                    % (lib, sg13g2.TEMP, netlist, sense))
        with open(os.path.join(work, "run.sp"), "w") as f:
            f.write("* run\n.control\n%s\nsource deck.cir\nnoise v(nz) %s dec 10 %.6g %.6g\n"
                    "setplot noise1\nwrdata out.txt onoise_spectrum\nquit\n.endc\n.end\n"
                    % (load, source, f_lo, f_hi))
        proc = subprocess.Popen(["ngspice", "-b", "run.sp"], cwd=work, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True, start_new_session=True)
        try:
            log, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            raise ValueError("ngspice gave no result after %g s" % timeout)
        out = os.path.join(work, "out.txt")
        if not os.path.isfile(out) or os.path.getsize(out) == 0:
            tail = "\n".join(l[:200] for l in log.strip().splitlines()[-12:])
            raise ValueError("ngspice wrote no noise spectrum:\n%s" % tail)
        data = np.loadtxt(out)
        if data.ndim != 2 or len(data) < 10 or not np.all(np.isfinite(data)):
            raise ValueError("ngspice's noise spectrum cannot be read")
        return data[:, 0], data[:, 1]
    finally:
        shutil.rmtree(work, ignore_errors=True)
