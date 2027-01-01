# AI-GPU

AI-GPU is a programmable RISC-V AI accelerator built on [Vortex](https://github.com/vortexgpgpu/vortex).
The repository includes SystemVerilog hardware, simulators, a compiler,
kernel libraries, a runtime, PyTorch integration and a local language model server.

**Current stage — pre-silicon.** A fixed neural network has run through native
operators on SimX and processor RTL. You can also train small models and
serve local checkpoints with the experimental B2 stack. Each path has its
own execution limits. There are no measured FPGA or silicon results.

[Project status](docs/project/status.md) · [Roadmap](ROADMAP.md) ·
[Software guides](docs/project/b2-software-guides.md) · [Evidence](docs/project/b2-integration.md) ·
[CI runs](https://github.com/baabi-boo/AI-GPU/actions?query=branch%3Amaster)

## B2 progress

At `87bf370b8`, the [ADR-007 tracker](ci/project/b2_program_tracker.py)
verified **448,517 of 500,000 production lines** (89.70%). **51,483 remain.**
The **479,029 verification lines** are counted separately.
The audit reported zero anti-bloat warnings and zero frozen-path violations.

| Production area | Lines | Implementation and examples |
|---|---:|---|
| RTL and silicon design | 127,178 | [Tensor cores](hw/rtl/tcu/v2/), [tensor memory](hw/rtl/tmem/), [coherence](hw/rtl/coherence/), [HBM](hw/rtl/hbm3e/) and [tensor transfers](hw/rtl/dxa/v2/) |
| Kernel libraries | 76,150 | [Matrix multiplication, attention, quantization and expert routing](docs/designs/b2_kernels.md) |
| Compiler | 79,015 | [Tensor graphs, automatic differentiation and RV64 code generation](docs/designs/b2_compiler.md) |
| Driver and runtime | 74,717 | [Streams and storage](docs/designs/b2_runtime.md), [collectives](docs/designs/b2_distributed.md) and [Linux driver](docs/designs/b2_driver.md) |
| Frameworks and tools | 56,753 | [PyTorch](docs/designs/b2_torch.md), [serving](docs/designs/b2_serving.md), [profiler](docs/designs/b2_profiler.md) and [debugger](docs/designs/b2_debugger.md) |
| Profiles and project tools | 9,712 | [Tile](profiles/aigpu-b2-tile.json), [single-die](profiles/aigpu-b2.json) and [dual-die](profiles/aigpu-b2-dual.json) design targets |
| SimX | 24,992 | [Instruction simulation](sim/simx/), [shared models](sim/common/), [HBM timing](docs/designs/b2_simx_hbm.md), [memory scrubbing](docs/designs/b2_simx_guard.md), [AXI](docs/designs/b2_simx_axi.md), [network interfaces](docs/designs/b2_simx_niu.md) and [tensor memory](docs/designs/b2_simx_tmem.md) |

The tracker compares committed source with `96424fa`. It ignores blank and
comment-only lines and excludes documentation, third-party code and tests
from the production total. The [plan](docs/project/b2-commercial-master-plan.md)
also requires independent reviews, hardware integration and workload evidence.
The [wave ledger](docs/project/b2_program_ledger.json) records **3 of 20 waves
complete**. Waves 13–15 cover profiles, tensor hardware and the coherent
interconnect. [Wave 16](docs/project/b2-wave-16.md) is integrating memory and
tensor transfers. Work on later software and simulator components is preparatory.

## What you can run

| Goal | Starting point | Execution boundary |
|---|---|---|
| Reproduce the first model | [Tiny MLP and reference outputs](docs/project/evidence/p04-executor/README.md) | Fixed native RV64 configuration on SimX and processor RTL |
| Train a model | [Decoder training](docs/designs/b2_torch_decoder.md), [optimizer](docs/designs/b2_torch_optimizer.md) and [compiled graphs](docs/designs/b2_torch_compile.md) | CPU reference comparisons and selected native kernels on RV64 SimX |
| Generate text | [Command line](docs/designs/b2_serving_cli.md), [HTTP API](docs/designs/b2_http.md), [adapter variants](docs/designs/b2_serving_manifest.md) and [parallel execution](docs/designs/b2_parallel.md) | Local weights, host execution by default, optional native attention |
| Compress model weights | [Calibrate and convert](docs/designs/b2_serving_quantize.md), [fit a byte budget](docs/designs/b2_quantize_budget.md) or [read GPTQ and AWQ files](docs/designs/b2_serving_lowbit.md) | Host fitting and row-by-row FP32 expansion |
| Compare decoder quality | [Measure predictions on held-out tokens](docs/designs/b2_decoder_comparison.md) | Host reference with host or RV64 SimX attention for the candidate |
| Reuse long prompts | [Prefill workers](docs/designs/b2_serving_prefill.md) and [prefix placement](docs/designs/b2_serving_placement.md) | Compatible local decoders sharing verified cache files |
| Constrain or rank answers | [Patterns](docs/designs/b2_serving_guided.md), [JSON Schema](docs/designs/b2_serving_json.md) and [beam search](docs/designs/b2_serving_beam.md) | Local token constraints and host ranking, including simulated RV64 attention comparisons |
| Compile a scan or reduction | [Device helpers](docs/designs/b2_compiler_inline.md), [segmented scans](docs/designs/b2_compiler_scan.md), [variable-length rows](docs/designs/b2_compiler_ragged.md), [cooperative sums](docs/designs/b2_compiler_fold.md) and [ELF inspection](docs/designs/b2_compiler_elf.md) | Host specialization and RV64 SimX execution for supported graphs |
| Plan a tensor contraction | [Einstein expressions and gradients](docs/designs/b2_compiler_einsum.md) and [streaming large operands](docs/designs/b2_compiler_streaming.md) | Host planning and measured RV64 SimX alternatives |
| Search an embedding table | [Rank a local shard](docs/designs/b2_distributed_owner.md), [batch across owners](docs/designs/b2_distributed_scorer.md), [retain compact storage](docs/designs/b2_distributed_compact.md) or [compare ownership plans](docs/designs/b2_distributed_rankcheck.md) | Each process can score a shard on the host or RV64 SimX |
| Test distributed recovery | [Training](docs/designs/b2_distributed.md), [live migration](docs/designs/b2_distributed_elastic.md) and [checkpoint recovery](docs/designs/b2_distributed_checkpoint.md) | Local CPU processes and software devices |
| Exercise a hardware block | [Signed INT8 matrix demo](docs/project/dxa-cold-pair-replay.md) | A Verilated model computes pairs of 4 × 4 partial products. The host accumulates and checks them. |

**Open interconnect issues.** [Direct RTL comparisons](docs/designs/b2_simx_niu.md)
reproduce a duplicate acknowledgment on overlapping replies and a corrupted
delivery when a native request arrives between two escape-channel beats.
A [router comparison](docs/designs/b2_simx_router.md#multicast-admission-hazard)
also shows a multicast reservation that stays busy after its last flit leaves.
The [standalone collective extension](docs/designs/b2_simx_collective.md#held-valid-replay-and-mitigation)
can count an input twice while the reorder path stalls. The integrated
mesh disables this collective path. All four cases require RTL correction
and requalification.

**Open tensor memory issue.** After a double-bit error, a partial write
can preserve corrupted bytes and clear the error indication. The
[bank test and checked simulator path](docs/designs/b2_simx_tmem.md#uncorrectable-partial-write)
reproduce the failure and demonstrate a software safeguard. The RTL still
needs a fix.

**Hosted builds.** The [toolchain repair](https://github.com/baabi-boo/AI-GPU/pull/29)
moves tracked developer tools out of the restored compiler cache after
[PR #28](https://github.com/baabi-boo/AI-GPU/pull/28). The [integration
record](docs/project/b2-integration.md) links the affected runs and
distinguishes local results from GitHub checks.

## Quick start

Use a checkout with history back to `96424fa`. Run these checks from the
repository root with Linux, Git and Python 3.12. They validate metadata,
evidence and source counts without compiling the GPU.

```sh
git clone --branch master https://github.com/baabi-boo/AI-GPU.git
cd AI-GPU
python3 ci/project/preflight.py --tier governance
python3 ci/project/check_project.py
python3 ci/project/check_presilicon.py
python3 ci/project/b2_program_tracker.py --verify --json
```

To exercise the decoder without downloading weights, use Python with NumPy
and a separate build directory. The CLI tests create small local checkpoints.
On a host the configuration script cannot identify, specify a supported
target OS with `--osversion` as described in the [build guide](docs/install_vortex.md).

```sh
export SRC="$PWD"
BUILD=$(mktemp -d)
cd "$BUILD"
"$SRC/configure" --xlen=64 --profile=aigpu-b2-tile
export PYTHONPATH="$SRC/python:$SRC/compiler:$SRC"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
python3 -m aigpu_serve --help
python3 -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p 'test_cli.py'
python3 -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p 'test_cache.py'
```

For native execution, follow the [developer guide](docs/project/developer-guide.md)
and use the pinned toolchain. The [governance runbook](docs/project/governance-runbook.md)
describes full qualification in a clean checkout.

## Roadmap and open gates

The [phase roadmap](docs/project/roadmap.json) defines **12 phases and 36 acceptance gates**.
It tracks system readiness separately from the B2 engineering waves.

- **Complete within the recorded scope** — P00 and P02–P06 cover project
  governance, tensor numerics, operators, the first model, Python bindings
  and [measured optimization](docs/project/evidence/p06-fused-optimization/README.md).
- **Blocked** — P01-A03 needs [vendor XRT hardware emulation](docs/project/p01-xrt-integration.md).
  The [staged entry decision](docs/project/decisions.md#adr-004--staged-native-development-entry-with-vendor-integration-retained)
  keeps this requirement in force.
- **Not started** — P07–P11 include a physical FPGA prototype, an experimental
  release, training and multi-device qualification, ASIC feasibility and
  manufacturing. Architecture targets are estimates. There is no foundry sign-off.

See the [next tasks](docs/project/backlog.md), [project index](docs/project/index.md),
[technical reference](docs/index.md), [hardware history](docs/project/b2-rtl-history.md)
and [phase history](docs/project/p01-p06-history.md). To contribute, start with
[CONTRIBUTING.md](CONTRIBUTING.md), [AGENTS.md](AGENTS.md) and the
[review policy](docs/review/code-review-policy.md). Report security issues
through the [security policy](SECURITY.md).

<details>
<summary>Engineering and release references</summary>

| Topic | Guides |
|---|---|
| Scope | [Requirements](docs/project/requirements.md), [decisions](docs/project/decisions.md), [risks](docs/project/risks.md) |
| Implementation | [Architecture](docs/project/architecture.md), [software](docs/project/software.md), [hardware](docs/project/hardware.md), [configurations](docs/project/configurations.md) |
| Qualification | [Acceptance](docs/project/acceptance.md), [verification](docs/project/verification.md), [benchmarks](docs/project/benchmarks.md), [evidence format](docs/project/evidence/README.md) |
| Delivery | [CI contract](docs/project/ci-contract.md), [release policy](docs/project/releases.md), [maintainer checklist](docs/project/maintainer-checklist.md), [changelog](CHANGELOG.md) |

</details>

## Vortex foundation

<p align="center">
  <img src="docs/assets/img/vortex_framework_stack.svg" alt="Vortex framework stack" width="100%">
</p>

The upstream illustration shows the Vortex framework. The [baseline audit](docs/project/baseline.md)
identifies the inherited code and the [codebase guide](docs/codebase.md) maps the source tree.
Tensor acceleration requires an appropriate profile. The project makes no
claim of CUDA binary compatibility or performance parity with commercial GPUs.

## License and upstream credit

AI-GPU builds on the work of the [Vortex contributors](https://github.com/vortexgpgpu/vortex)
under [Apache License 2.0](LICENSE), with third-party licenses and notices retained.

B. Tine et al., *Vortex: Extending the RISC-V ISA for GPGPU and 3D-Graphics*,
MICRO-54 (2021), pp. 754–766, [doi:10.1145/3466752.3480128](https://doi.org/10.1145/3466752.3480128).
See the [upstream website](https://vortexgpgpu.github.io/index.html) and
[technical references](docs/references.md).
