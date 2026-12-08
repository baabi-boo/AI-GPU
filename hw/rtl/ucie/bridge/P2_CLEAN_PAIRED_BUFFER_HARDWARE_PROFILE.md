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
