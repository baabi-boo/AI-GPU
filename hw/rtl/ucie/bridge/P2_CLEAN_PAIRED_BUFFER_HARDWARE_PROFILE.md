# Optional buffered P2 hardware build

The buffered P2 SoC is available as an explicitly selected hardware
target. The ordinary Vortex hardware and simulation targets, default
routes, and older verification targets are unchanged.

From a fresh build directory outside the checkout:

```sh
/path/to/AI-GPU/configure --xlen=64 --profile=aigpu-b2-tile --osversion=ubuntu/focal
make hardware-p2-clean-paired-buffered P2_PROFILE_VERILATOR=/path/to/verilator
```

The target assembles the ordered production RTL and its configured
headers, then rechecks the bundle against the pinned source assembler
before it invokes Verilator 5.050. It elaborates the raw two-core
`VX_p2_clean_paired_buffer_guarded_rs_soc_top`, with its typed core and
modeled PHY interfaces. The manifest and actual frontend read ledger
contain no testbench, C++ oracle, or fault variant. Derived files are not
checked in as duplicate RTL.

The command prints the evidence directory under
`hw/p2-profile-builds/`. The bundle contains the ordered sources,
includes, defines, and byte hashes. The elaboration receipt names the
actual root, header, and open inputs. This is asserted pre-silicon RTL
elaboration; it does not link or run a native simulation, map a netlist,
measure timing, or qualify hardware. Use the separate Wave 16 targets
for the functional and fault-injection scenarios.

## Generic structure

In the same kind of out-of-tree RV64 build, select the retained-memory
check explicitly:

```sh
make hardware-p2-clean-paired-buffered-structural \
  P2_PROFILE_YOSYS=/path/to/oss-cad-suite/bin/yosys
```

Use the Linux x86-64 OSS CAD Suite **2026-12-06** archive
(`oss-cad-suite-linux-x64-20261206.tgz`, SHA-256
`887e88efc5dce62d18823d8a0a9d68c4c822c5a69fd81fe47072bdc4048cfdf5`).
The driver verifies Yosys 0.71+211, the Slang plugin, and the bundled ELF dependencies
before running. It assembles the same P139 production bundle, names the
nine previously implicit SystemVerilog modules explicitly, and passes
80 ordered RTL files and the bound include directories to Slang.
The declared closure is not an operating-system file-open trace.

Only `SYNTHESIS` is defined for this frontend; the Verilator assertion
profile is not used. Yosys checks hierarchy, lowers processes, performs
generic optimization, collects memories, and rejects structural
problems before it writes the retained JSON netlist. The topology
check validates the reachable top, interfaces, coherence and backing
instances, and retained memories instead of trusting a printed count.
The selected target produces `structural/summary.json`, the exact flow,
the declared input ledger, the tool log, and a retained netlist in its
run directory. It does not use a Liberty library, map memories to
macros or gates, or establish timing, equivalence, or physical signoff.
The prior Verilator target and ordinary/default build are unchanged.
