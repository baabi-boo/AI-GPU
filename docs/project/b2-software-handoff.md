# B2 software integration handoff

## Measured scope

The [ADR-007 tracker](../../ci/project/b2_program_tracker.py) measured
**167,841** production lines and **350,633** separate verification lines
at `401302dbb`. This is **33.57%** of the 500,000-line minimum.
The initial checkout `54fbcecf6` had 147,948 and 342,441 respectively.
Both measurements use the same `96424fa` base and committed files.
The audit returned no errors, anti-bloat warnings or frozen-path violations.

| Sector | Lines at `401302dbb` |
|---|---:|
| Bootstrap | 9,712 |
| RTL and silicon | 127,178 |
| SimX | 7,705 |
| Compiler | 5,166 |
| Kernels | 5,821 |
| Driver and runtime | 8,317 |
| Frameworks and tools | 3,942 |

These are local preparatory increments. Wave 16 is still in progress.
The [ledger](b2_program_ledger.json), acceptance criteria and release
requirements are unchanged. P01-A03 still requires vendor XRT `hw_emu`.
No board, silicon, foundry or external maintainer approval is implied.

## What runs

| Revision | Component and evidence | Scope |
|---|---|---|
| `12544371a` | [Typed tensor graphs](../designs/b2_compiler.md), interchange and evaluation. 32 host tests passed. | Python and NumPy |
| `a5c748af1` | [Stream and pool runtime](../designs/b2_runtime.md). Stream and memory tests passed. | C++ host |
| `d3cd6ebfe` | [Quantization and INT8](../designs/b2_kernels.md). 6,135,355 conversion checks, 721,005 cold-pair checks, four host captures and 2,678 device checks passed. | Host and 15 RV64 SimX launches |
| `7280e5a39` | [Grouped WMMA](../designs/b2_kernels.md#warp-matrix-products). 545,971 packing, 9,311,225 scheduling, 1,884 repacking and 222,625 device checks passed. | Host with UBSan and RV64 SimX |
| `d936ad55d` | [Compilation and checkpoints](../designs/b2_compiler.md). 83 compiler, 15 checkpoint and 12 SDK tests passed, including shared concatenation with 1,024 consumers. | Host, simulated DXA transport fixtures |
| `e2183c93a` | [Graph replay, strided tensors, host paging and trace export](../designs/b2_runtime.md#graphs-and-capture). Seven binaries plus live trace validation passed, including separate ASan with UBSan and TSan runs. | C++ host |
| `401302dbb` | [Counter and DXA profiles](../designs/b2_profiler.md). 49 tests passed. Nine matching SimX runs yielded 276 measurements. Eight rejection controls passed. | Host, native SimX and offline inspection |

Check totals refer to assertions inside the named suites. The later suites
include prior coverage. They are neither additive test counts nor a full
[governance qualification](governance-runbook.md).

## Reproduce the checkpoint

From the source root, set `TOOLS` to the Vortex tool directory and `BUILD`
to a new out-of-tree directory. Use the [developer guide](developer-guide.md)
for dependencies. This run used Python 3.12, NumPy 2.3.5 and GCC 12 for
the timing simulator. GCC 14 hit a bundled fmt warning treated as an
error in this environment. The compiler warning policy is unchanged.

```sh
SRC=$(pwd -P)
python3 ci/project/b2_program_tracker.py --verify --json
mkdir -p "$BUILD"
cd "$BUILD"
"$SRC/configure" --xlen=64 --profile=aigpu-b2-tile \
  --osversion=ubuntu/focal --tooldir="$TOOLS"
export PYTHONPATH="$SRC:$SRC/python:$SRC/compiler"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
make -j1 -C hw
make -j1 -C sw/kernel
make -j1 -C sw/runtime stub
make -j1 -C tests/runtime_b2 run
python3 -m unittest discover -s "$SRC/tests/compiler" -p 'test_*.py'
python3 -m unittest discover -s "$SRC/tests/python/sdk" -p 'test_*.py'
python3 "$SRC/ci/project/test_aigpu_compiler.py"
make -j1 -C tests/libs/aigpu_moe_dnn quant-host
make -j1 -C tests/libs/aigpu_blas int8-host
make -j1 -C tests/libs/aigpu_gemm gemm-host
make -j1 -C tests/libs/aigpu_quant run-simx
make -j1 -C tests/libs/aigpu_gemm run-simx
make -j1 -C tests/tools/aigpu_prof run
```

The integration run built the two applications with `all` and launched
`quant_device` and `gemm_device` with `VORTEX_DRIVER=simx` and
`LD_LIBRARY_PATH` set to the matching, separately built RV64 tile
`sw/runtime`. The grouped product image SHA-256 was
`a854effff01d11a9b0954f671ab708cadb64464b68e4012f641cdfcb71452890`.
Use a separate [PMU build](../designs/b2_profiler.md#native-counters) for
instrumented runs. Nine `demo -n16` runs matched at 5,856 instructions
and 10,326 cycles. Three `sgemm_tcu -m32 -n32 -k32` runs matched at
3,168 instructions and 2,121 cycles. No conversion of these cycle
counts to physical throughput has been established.

## Review and open work

Non-author reviewers examined each candidate before local integration.
The runtime reviewer checked the compiler and kernels. The compiler
reviewer checked the runtime. The kernel reviewer checked the profiler.
Findings corrected and rechecked included direct graph result bounds,
worker shutdown, ILP32 partition arithmetic, shared concatenation limits
and valid zero-cycle idle cores. This internal review does not supply
a formal wave review, an external sign-off or a waiver.

The [P248 public build](dxa-cold-pair-replay.md) passed the cold build,
pair replay and INT8 client test targets. The live demo on the original
checkout exceeded its 230-second translation limit under Verilator 5.050,
including the serial-extended profile. A separate direct diagnostic build
with translation statistics completed translation in 333 seconds. Its
file runner can supply raw pin transcripts for decoder checks only. It
has no qualifying receipt. Keep the original time limit and repeat the
public demo on a host that meets it before claiming live client coverage.

Next, check delayed local-memory requests in SimX against RTL, exercise
native runtime integration and extend trace analysis to instruction
locations. Retain evidence of both failed and successful launches.
