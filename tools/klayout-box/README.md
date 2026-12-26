# KLayout in a box

The PDK's LVS (`ihp-sg13g2/libs.tech/klayout/tech/lvs/run_lvs.py`) asks for
KLayout 0.30.2 or later. Where a machine's own is older and cannot be
changed (Debian 13 has 0.30.0), this makes a newer one without touching it:

    podman build -t klayout-box:0.30.14 tools/klayout-box
    export PGRIN_LVS_KLAYOUT=$PWD/tools/klayout-box

`klayout` here is a script that runs the container's KLayout with the home
directory, `/tmp` and the PDK (`PDK_ROOT`) at the same paths inside, so the
PDK's runner on the machine does not see a difference. Directories elsewhere
that a run reads or writes go in `PGRIN_BOX_DIRS`. Rootless podman is enough.

pgrin uses it only for the PDK's LVS: stream out and the design-rule check
stay with the `klayout` on `PATH`.
