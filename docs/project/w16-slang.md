# Selecting a Wave 16 SystemVerilog frontend

Use a fresh configured build directory and an absolute path to the Yosys
executable. The toolchain v3.0.2 Ubuntu focal Yosys 0.69 implements
`read_slang` directly. It cannot load a separate `slang.so` with
`-m slang`. A suite with a plugin can support both invocation forms.

```bash
make -j1 wave16-slang-test W16_YOSYS="$YOSYS"
make -j1 wave16-a W16_YOSYS="$YOSYS" W16_VERILATOR="$VERILATOR"
```

Each invocation makes a new evidence directory. Before elaborating the DUT,
the shared helper in `hw/dv/hbm_de/run_w16_a.py` probes both forms on a fixed
SystemVerilog XOR. It checks hierarchy, `check -assert`, the success markers,
the number and type of cells and their input/output wiring in a fresh JSON
netlist. The explicit plugin keeps priority when both probes work. A direct
invocation can also be an auto-loaded frontend. See `slang` in each summary
for the selected flags, both command lines, exits and file digests. The
probe records the executable or launcher. Reproducing a suite also requires
its matching libraries, plugin, ABC and device data.

If neither probe succeeds, the gate fails. A timeout aborts selection.
DUT diagnostics, mutations, unsupported-parameter tests and assertion
failures never cause a second attempt through another frontend. The
standalone test checks the undeclared-identifier diagnostic on each working
route. It also rejects a command that exits zero without producing a design
and a command that exits nonzero.

The shared selection covers `wave16-a`, `wave16-native`, `wave16-axi`,
`wave16-guard`, `wave16-dxa`, the port, channel, array and guarded
`wave16-codeword-*` gates, `wave16-af4s-plane` and `wave16-af4s-native`.
The mapped flows that pin an explicit plugin and the Wave 15 formal
receipts retain their own tool requirements. A successful probe establishes
frontend support only. Each design still needs its own simulation and
synthesis evidence.
