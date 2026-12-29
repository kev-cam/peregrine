# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Run a twin on ngspice with the PDK's own model library.

This is a second opinion: another simulator, and the PDK's device wrappers
and model files as the PDK ships them, where the vamos runs use cards that
pgrin worked out from those files.
"""

import fcntl
import os
import re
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
    """The PDK's PSP 103 models, and its resistors' (r3_cmc), compiled for
    ngspice; returns the .osdi paths.

    They are compiled into `cache_dir`, not into the PDK.
    """
    src = os.path.dirname(sg13g2.psp_source(pdk_root))
    # ngspice is run in a directory of its own: the paths it is given must
    # not depend on where pgrin was started.
    cache_dir = os.path.abspath(cache_dir)
    os.makedirs(cache_dir, exist_ok=True)
    out = []
    # Several twins may be built at once on one IP.  The compiler keeps its
    # object files beside its output under the output's name, so two of them
    # at work in one directory spoil each other's: one compiles at a time
    # (the lock), in a directory of its own, and a model is moved into the
    # cache whole.
    with open(os.path.join(cache_dir, ".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for stem, where in (("psp103", src), ("psp103_nqs", src),
                            ("r3_cmc", os.path.join(os.path.dirname(src), "r3_cmc"))):
            osdi = os.path.join(cache_dir, stem + ".osdi")
            if not os.path.isfile(osdi):
                if stem == "r3_cmc" and not os.path.isfile(os.path.join(where, stem + ".va")):
                    continue                # a PDK without it: only a layout's resistors ask for it
                work = tempfile.mkdtemp(prefix=".compile-", dir=cache_dir)
                try:
                    made = os.path.join(work, stem + ".osdi")
                    run = subprocess.run(["openvaf-r", "-D__NGSPICE__", "-o", made, os.path.join(where, stem + ".va")],
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
                    if run.returncode != 0 or not os.path.isfile(made):
                        raise ValueError("openvaf-r could not compile %s.va:\n%s" % (stem, run.stdout[-800:]))
                    os.replace(made, osdi)
                finally:
                    shutil.rmtree(work, ignore_errors=True)
            out.append(osdi)
    return out


_KLU = {}


def has_klu():
    """True if the ngspice on PATH was built with the KLU solver (its
    version text says so)."""
    exe = shutil.which("ngspice")
    if exe not in _KLU:
        try:
            said = subprocess.run([exe, "--version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  universal_newlines=True, timeout=60).stdout
        except (OSError, TypeError, subprocess.SubprocessError):
            said = ""
        _KLU[exe] = "KLU" in said
    return _KLU[exe]


def at(t):
    """A time as a deck has it: a whole number of femtoseconds.  Two sources
    meant to move at one instant then do, to the last digit; a simulator
    that finds them a rounding error apart gives up on the time step."""
    return "%.12g" % (round(t * 1e15) * 1e-15)


def _threads(n=None):
    """A line that tells ngspice how many threads to evaluate devices with:
    `n`, or $PGRIN_NGSPICE_THREADS, or nothing (ngspice's own choice).
    Several runs at once ($PGRIN_JOBS) are better off with few threads each,
    and a circuit of a few dozen transistors with one: on a machine that is
    busy, threads that wait for each other take many times longer."""
    if n is None:
        n = os.environ.get("PGRIN_NGSPICE_THREADS", "")
    n = str(n)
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
          temp=None, large=False, threads=None, seed=None):
    """Simulate `netlist` at a corner of the PDK's library and return
    (time, [the waveform of each of `signals`]); a signal is what ngspice
    calls it, v(node) or i(source).

    timeout: seconds the run may take; by default $PGRIN_NGSPICE_TIMEOUT, or
    three hours (a circuit extracted from a layout, on one thread of a
    machine that is running a dozen others, takes the better part of one).
    large: a circuit of thousands of transistors, solved with KLU where
    ngspice has it (as batch() does).  threads: how many ngspice evaluates
    devices with, if not $PGRIN_NGSPICE_THREADS or its own choice.  seed:
    what the errors of the transistors of a *_mismatch corner are drawn
    from (as batch() has it).  A netlist in which transistors have their
    errors given (sg13g2.mos_line()) is given the wrappers that take them
    (sg13g2.own_wrappers()), at any corner.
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
                    ".lib cornerMOSlv.lib %s\n.temp %g\n%s%s%s\n.save %s\n.end\n"
                    % (corner, sg13g2.TEMP if temp is None else temp,
                       ".options klu\n" if large and has_klu() else "",
                       sg13g2.own_wrappers(pdk_root) + "\n" if any(" %s " % n in netlist for n in sg13g2.OWN.values())
                       else "", netlist, " ".join(signals)))
        with open(os.path.join(work, "run.sp"), "w") as f:
            f.write("* run\n.control\n%s%s%s\nsource deck.cir\ntran %.6g %.6g\nwrdata out.txt %s\nquit\n.endc\n.end\n"
                    % (_threads(threads), "setseed %d\n" % seed if seed is not None else "",
                       "\n".join("osdi " + m for m in models), tstep, tstop, " ".join(signals)))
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


def batch(netlist, control, cache_dir, pdk_root=None, corner="mos_tt", temp=None, timeout=None, seed=None,
          threads=1, save=None, large=False):
    """Run ngspice commands on `netlist` at a corner of the PDK's library.

    control: the commands, analyses and `wrdata NAME.txt ...` lines among
    them.  Returns {NAME: the table that wrdata wrote}: a time, sweep or
    frequency column before each vector's own (two for a complex one).
    corner: a section of the PDK's cornerMOSlv.lib; those named *_mismatch
    give every transistor an error of its own, drawn from `seed`.
    threads: how many ngspice evaluates devices with, unless
    $PGRIN_NGSPICE_THREADS says: one suits a circuit of a few dozen
    transistors, and several such runs at once.  save: the signals to
    keep (all of them, if not given: a long run of a large circuit is then
    hundreds of megabytes in memory).  large: a circuit of thousands of
    nodes, as one extracted from a layout is: solved with KLU where this
    ngspice has it, three or four times as fast there as its own sparse
    solver, with waveforms the same to microvolts.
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
            f.write("* pgrin: a twin on ngspice with the PDK's library\n"
                    ".lib cornerMOSlv.lib %s\n.temp %g\n%s%s\n%s.end\n"
                    % (corner, sg13g2.TEMP if temp is None else temp,
                       ".options klu\n" if large and has_klu() else "", netlist,
                       ".save %s\n" % " ".join(save) if save else ""))
        with open(os.path.join(work, "run.sp"), "w") as f:
            f.write("* run\n.control\n%s%s%s\nsource deck.cir\n%s\nquit\n.endc\n.end\n"
                    % (_threads() or "set num_threads=%d\n" % threads,
                       # the command, not the variable rndseed: with the variable
                       # two runs of one seed draw differently
                       "setseed %d\n" % seed if seed is not None else "",
                       "\n".join("osdi " + m for m in models), control.strip("\n")))
        proc = subprocess.Popen(["ngspice", "-b", "run.sp"], cwd=work, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True, start_new_session=True)
        try:
            log, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            raise ValueError("ngspice gave no result after %g s" % timeout)
        out, stop = {}, None
        for line in control.splitlines():
            word = line.split()
            if not word:
                continue
            if word[0] in ("tran", "dc", "ac", "noise", "op"):
                # a transient is to run to its end: ngspice writes what it
                # has of one it gave up on
                stop = float(word[2]) if word[0] == "tran" and len(word) > 2 else None
            if word[0] != "wrdata" or len(word) < 2 or not word[1].endswith(".txt"):
                continue
            name = word[1][:-4]
            path = os.path.join(work, name + ".txt")
            if not os.path.isfile(path) or os.path.getsize(path) == 0:
                tail = "\n".join(l[:200] for l in log.strip().splitlines()[-12:])
                raise ValueError("ngspice wrote no %s:\n%s" % (name, tail))
            data = np.loadtxt(path, ndmin=2)
            if not np.all(np.isfinite(data)):
                raise ValueError("ngspice's %s cannot be read" % name)
            if stop is not None and data[-1, 0] < 0.999 * stop:
                why = [l for l in log.splitlines() if "Timestep too small" in l or "aborted" in l]
                raise ValueError("ngspice stopped at %g s of %g%s" % (data[-1, 0], stop,
                                                                     ": " + why[0].strip()[:160] if why else ""))
            out[name] = data
        return out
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
