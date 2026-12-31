<p align="center">
  <img src="docs/assets/img/vortex_framework_stack.svg" alt="Vortex framework stack" width="100%">
</p>

# AI-GPU

A Vortex-derived, programmable AI-accelerator project: **prove the math, run useful
models, validate real hardware, then evaluate custom silicon.**

In plain language, this repository contains the blueprints and software for a
parallel math engine. The development goal is to turn those building blocks into
a dependable system that runs AI models—not merely add more cores or rename a
simulator configuration. “NVIDIA-style” describes the ambition of programmable
compute, specialized matrix units, fast memory and usable software. It does not
mean NVIDIA performance, CUDA compatibility, product equivalence or affiliation.

---

## Current Program Status — ADR-007 (`aigpu-b2` Commercial Pre-Silicon Program, Merged via [PR #7](https://github.com/baabi-boo/AI-GPU/pull/7))

All development from `feat/aigpu-b2-commercial` has been merged cleanly into `master` at commit [`456d6d4`](https://github.com/baabi-boo/AI-GPU/commit/456d6d42850ca5d3a49fddf5886e11bf4a2bb661) (`faa15c9` branch tip, `251` changed files relative to ADR-006 base `96424fa`).

> **Strict Evidence Honesty (ADR-002 / ADR-006 / ADR-007):**
> Every completed artifact below is strictly bounded to pre-silicon evidence levels (`source_present`, `simulated`, `rtl_verified`, and `open_source_synth_pnr_gds`). **`foundry_signoff: false`**, **`fpga_measured: false`**, **`silicon_measured: false`**, **`P01-A03`** (vendor XRT `hw_emu`) remains **`blocked`**, and **`P07`–`P11`** remain **`not_started`** and unwaived. Frozen P05 [`python/vortex_ai/`](python/vortex_ai) and [`docs/assets/img/vortex_framework_stack.svg`](docs/assets/img/vortex_framework_stack.svg) remain byte-identical and untouched.

### Software integration checkpoint

The [software handoff](docs/project/b2-software-handoff.md) records
**392,043 verified production lines** and 446,932 separate verification
lines at `9f4623037` against the ADR-007 base. Try the
[PyTorch device](docs/designs/b2_torch.md),
[compiled training and exported models](docs/designs/b2_torch_compile.md),
[native autograd bindings](docs/designs/b2_torch_kernels.md),
[trainable transformer layers](docs/designs/b2_torch_layers.md),
[mixed-precision optimizer](docs/designs/b2_torch_optimizer.md),
[delayed scaling](docs/designs/b2_torch_precision.md),
[packed matrix training](docs/designs/b2_torch_packed.md),
[low-bit calibration and GPTQ](docs/designs/b2_torch_weights.md),
[sparse embedding training](docs/designs/b2_torch_embedding.md),
[packed-document attention](docs/designs/b2_torch_qkv.md),
[chunked vocabulary loss](docs/designs/b2_torch_lm.md),
[training from local model weights](docs/designs/b2_torch_decoder.md),
[fused feed-forward blocks](docs/designs/b2_torch_feedforward.md),
[streaming state-space layers](docs/designs/b2_torch_sequence.md),
[gated delta mixers](docs/designs/b2_torch_delta.md),
[tiled and transposed PyTorch convolution](docs/designs/b2_torch_vision.md),
[weighted patches and adaptive pooling](docs/designs/b2_torch_patches.md),
[image pyramids and resampling](docs/designs/b2_torch_resize.md),
[affine grids and trainable warps](docs/designs/b2_torch_grid.md),
[standard PyTorch layers on B2](docs/designs/b2_torch_dispatch.md),
[spatial normalization](docs/designs/b2_torch_channel.md),
[adapting a local model](docs/designs/b2_torch_models.md),
[deformable filters](docs/designs/b2_torch_deform.md),
[region alignment and multiscale pooling](docs/designs/b2_torch_roi.md),
[compiled image training](docs/designs/b2_torch_fx_vision.md),
[functional normalization and running state](docs/designs/b2_torch_fx_norm.md),
[encoder-decoder attention](docs/designs/b2_torch_cross.md),
[packed and streaming recurrent layers](docs/designs/b2_torch_recurrent.md),
[CTC training](docs/designs/b2_torch_ctc.md),
[transcript search and timing](docs/designs/b2_torch_search.md),
[fused transducer training](docs/designs/b2_torch_transducer.md),
[streaming Fourier analysis](docs/designs/b2_torch_spectral.md),
[trainable acoustic features](docs/designs/b2_torch_features.md),
[sample-rate conversion](docs/designs/b2_torch_resample.md),
[acoustic encoders and speech objectives](docs/designs/b2_torch_recognizer.md),
[streaming energy normalization](docs/designs/b2_torch_pcen.md),
[transducer beam search](docs/designs/b2_torch_transducer_search.md),
[differentiable time alignment](docs/designs/b2_torch_alignment.md),
[contrastive training](docs/designs/b2_torch_contrast.md),
[triplet mining](docs/designs/b2_torch_triplet.md),
[distributed ranking evaluation](docs/designs/b2_distributed.md#distributed-ranking-evaluation),
[incremental grouped-query attention](docs/designs/b2_compiler.md#incremental-grouped-query-attention),
[multi-adapter inference](docs/designs/b2_compiler.md#route-live-batches-across-adapter-slots),
[sparse optimizer recovery](docs/designs/b2_distributed.md#sparse-training-on-table-owners),
[distributed retrieval](docs/designs/b2_distributed.md#exhaustive-distributed-retrieval),
[resumable compiled optimization](docs/designs/b2_compiler.md#execute-a-resumable-optimizer-step),
[distributed checkpoint recovery](docs/designs/b2_distributed.md#recovery-across-changes-in-rank-count),
[automatic differentiation](docs/designs/b2_compiler.md#differentiate-and-compile-a-training-graph),
[compiled convolution and gradients](docs/designs/b2_compiler.md#grouped-convolution-and-its-two-adjoints),
[sparse matrix compilation](docs/designs/b2_compiler.md#structured-sparse-matrix-instructions),
[routed expert compilation](docs/designs/b2_compiler.md#routed-expert-layers),
[PyTorch distributed training](docs/designs/b2_torch_distributed.md),
[distributed collectives](docs/designs/b2_distributed.md),
[local decoder commands](docs/designs/b2_serving_cli.md),
[paged decoder](docs/designs/b2_serving.md),
[packed gated experts](docs/designs/b2_serving_experts.md),
[compressed DeepSeek attention](docs/designs/b2_latent.md),
[model parallelism with B2 collectives](docs/designs/b2_parallel.md),
[local completion API](docs/designs/b2_http.md),
[tensor compiler and Triton-style kernels](docs/designs/b2_compiler.md),
[quantization and grouped matrix kernels](docs/designs/b2_kernels.md),
[embedding tables and bags](docs/designs/b2_kernels.md#embeddings-and-variable-length-bags),
[host and native runtime](docs/designs/b2_runtime.md),
[typed memory and queue transfers](docs/designs/b2_runtime.md#numpy-views-on-software-board-storage),
[file-backed tensor histories](docs/designs/b2_runtime.md#file-backed-tensor-histories-on-linux),
[sparse checkpoints and migration](docs/designs/b2_runtime.md#sparse-checkpoints-and-migration),
[C17](docs/designs/b2_runtime.md#c17-software-drm-client) and
[Python software-device clients](docs/designs/b2_runtime.md#python-software-board-client),
[Linux driver and PCI mock](docs/designs/b2_driver.md),
[SimX profiler](docs/designs/b2_profiler.md) or
[trace debugger](docs/designs/b2_debugger.md).
These opt-in components leave Wave 16 in progress. The P246 table
below retains its original release counts.

### Run an experimental signed INT8 matrix

[Configure an RV64 tile and run the 7 × 19 × 5 example](docs/project/dxa-cold-pair-replay.md).
From that build directory, `make -j1 wave16-dxa-int8-gemm-demo` with the
documented Verilator path builds one reusable model and tests both successful
and rejected multiplies. The [matrix client](docs/designs/dxa_int8_gemm.md)
packs inputs on the host. Each Verilated process computes two signed 4 × 4
partials. The host checks them and sums across the reduction dimension.
The [optional error path](docs/project/dxa-cold-second-source-error-revoke.md)
can revoke source access while keeping a failed output quarantined.
The [8 × 32 by 32 × 8 example](docs/project/dxa-cold-handoff.md) includes
the expected output hash and measured tile and memory counts.
Wave 16 remains in progress.

### Cumulative Verified Progress Snapshot (P246 release tree)

The prior [banked DXA snapshot](https://github.com/baabi-boo/AI-GPU/commit/5b3f5401630089df45ca76acbbd6dcbd63445e7a) remains historical: 78,991 production lines and 43,202 verification lines.

| Metric | Current Verified Value | Program Target (`ADR-007`) | Authoritative Verifier |
|---|---:|---:|---|
| **Net non-test production LOC** *(vs. `96424fa`)* | **`143,988`** (`28.80%`) | `>= 500,000` | [`ci/project/b2_program_tracker.py`](ci/project/b2_program_tracker.py) |
| — `bootstrap` *(profiles, spec, roofline, PPA, gates)* | `8,821` | `10,000` | [`docs/project/b2_program_ledger.json`](docs/project/b2_program_ledger.json) |
| — `rtl_silicon` *(SystemVerilog RTL)* | `126,261` | `150,000` | `hw/rtl/{tcu/v2,tmem,noc,coherence,ucie,hbm3e,de,dxa/v2,cp_b2}/` |
| — `simx`, `compiler`, `kernels`, `driver_runtime`, `frameworks_tools` | `332` in `kernels`; `3,021` in `driver_runtime`; `5,553` in `simx`; others `0` | `365,000` | [AF4S C++ producer and host layout](sw/libs/aigpu_quant/fp4_sparse); remaining work in Waves 19–31 |
| **Net verification / DV / formal / test LOC** *(tracked separately)* | **`331,687`** | `~130,000` | `hw/dv/{tcu_v2,noc_coherence,hbm_de,cp_b2}/`, `ci/project/test_b2_*.py`, [AF4S producer tests](sw/libs/aigpu_quant/fp4_sparse/tests) |
| **Completed / In-Progress / Remaining Waves** | **`3` / `1` / `16`** | `20` (`Waves 13–32`) | [Wave ledger](docs/project/b2_program_ledger.json) |
| **Tracker anti-bloat / frozen-path violations** | **`0` / `0`** | `0` | `b2_program_tracker.py --verify` |

---

### 1. What Has Been Completed and Merged to `master`

#### Prior Foundation Preserved (`P00`–`P06` + `ADR-006` Tracks A–F @ `96424fa`)
- Completed `P00`, `P02`–`P06` and `ADR-006` pre-silicon Tracks A–F (`aigpu-b1` 64-core & `aigpu-b1-tile` 4-core profiles, native RV64 `p02-tfr` `rtlsim` AI/LLM kernels through 2-layer Llama `.safetensors` inference, `python/aigpu_sdk/` ONNX/FX compiler, standalone `hw/asic/` SRAM/SDC/UPF/JTAG/SoC shell, 4 OpenROAD 0-DRC PDN-routed ASAP7/Nangate45 GDSII macros, 70 SVA monitors + 4 Z3 formal proofs, and the investor/RFQ data room under [`docs/dataroom/aigpu-b1-architecture-datasheet.md`](docs/dataroom/aigpu-b1-architecture-datasheet.md) and [`docs/dataroom/foundry-rfq-package.md`](docs/dataroom/foundry-rfq-package.md)).

#### `ADR-007` Charter & Program Infrastructure (`605b628`)
- Ratified [ADR-007](docs/project/decisions.md#adr-007--reticle-class-blackwell-competing-aigpu-b2-commercial-pre-silicon--full-stack-program), [20-wave Master Plan (`Waves 13–32`)](docs/project/b2-commercial-master-plan.md), [machine-readable wave ledger](docs/project/b2_program_ledger.json), and anti-bloat net-production-LOC tracker ([`ci/project/b2_program_tracker.py`](ci/project/b2_program_tracker.py) + [`ci/project/test_b2_program_tracker.py`](ci/project/test_b2_program_tracker.py)).

#### Wave 13 — Toolchain/EDA Bootstrap & `aigpu-b2` Architecture Freeze (`0a0077f` — **`complete`**)
- **Net LOC:** `+8,550` production LOC (`8,821` cumulative) / `+3,105` test LOC (`3,164` cumulative).
- **Target Architecture Profiles (`ci/profile_check.py` `+0.0%` error across all 5 B1/B2 profiles):**
  - [`profiles/aigpu-b2.json`](profiles/aigpu-b2.json): Full-reticle single-die datacenter AI GPU (`128` RV64X cores, `512` `TFRv2`/`tcgen05` tensor pipes, `1,152` TFLOPS FP16 / `2,304` FP8 / `4,608` TOPS FP4 dense @ `2.0 GHz`, `128 MiB` L2/SLC + `32 MiB` TMEM, `4.0 TB/s` modeled HBM3E).
  - [`profiles/aigpu-b2-dual.json`](profiles/aigpu-b2-dual.json): Dual-die CoWoS/UCIe 2.0 unified GPU (`256` cores, `2,304` TFLOPS FP16 / `9,216` TOPS FP4 dense, `256 MiB` unified L2/SLC + `64 MiB` TMEM, `8.0 TB/s` HBM3E + `10 TB/s` UCIe 2.0 D2D).
  - [`profiles/aigpu-b2-tile.json`](profiles/aigpu-b2-tile.json): 4-core RTL-verifiable compute tile & MPW slice.
- **Engineering & Gate Tooling:** [`ci/project/b2_arch_spec.py`](ci/project/b2_arch_spec.py), [`ci/project/b2_roofline_compare.py`](ci/project/b2_roofline_compare.py), [`ci/project/b2_ppa_model.py`](ci/project/b2_ppa_model.py), [`ci/project/b2_wave_gates.py`](ci/project/b2_wave_gates.py), [`ci/project/b2_toolchain_verify.py`](ci/project/b2_toolchain_verify.py), and unit suites (`122/122` `test_b2_*.py` PASS, `183/183` core governance tests PASS).
- **Live Toolchain & Sim/RTL Smoke Verification ([`docs/project/evidence/b2-wave-13/summary.json`](docs/project/evidence/b2-wave-13/summary.json)):** Verified Verilator 5.050, Yosys 0.69, OpenSTA 3.1.0, CIRCT/slang, Z3 4.8.12, OpenROAD ORFS + KLayout Docker, RISC-V GCC 12.2, Clang 20.1.8, and CPU PyTorch 2.15 + ML stack; passed live 4-core `aigpu-b2-tile` SimX (`demo`, `sgemm_tcu`), 1-core RV64 `p02-tfr` `rtlsim` (`demo`, `sgemm_tcu`), and unanimous 4/4 Cycle 2 independent `pro` review (`APPROVE` / `APPROVE` / `CONFIRMED 111/111` / `CLEAN`).

#### Wave 14 — Pillar 1 RTL: 5th-Gen `TFRv2`/`tcgen05` Tensor Core & Dedicated `TMEM` (`27c15b2` — **`complete`**)
- **Net LOC:** `+30,278` production RTL LOC (`39,090` cumulative) / `+12,157` DV/formal LOC (`15,321` cumulative).
- **Production RTL (`80` `.sv` files, `78/78` modules instantiated, `0` dead/sink-only modules, `101/101` Clean-IP clean):**
  - [`hw/rtl/tcu/v2/`](hw/rtl/tcu/v2): `16×8×8` `TFRv2`/`tcgen05`-class systolic Tensor Core (`VX_tcu_v2_top.sv`, `VX_tcu_tmem_cluster_slice.sv`) supporting `NVFP4`, `MXFP4`, `MXFP6` (`E2M3`/`E3M2`), `FP8` (`E4M3`/`E5M2`), `MXFP8`, `BF16`, `FP16`, `TF32`, `INT8`, `2:4` structured sparsity (compressor/decompressor/validator/selector), exact 640-bit wide signed Kulisch FP8/BF16 CSA reduction, hardware block microscaling (`UE8M0`/`E4M3`), asynchronous 2-CTA warp-group WGMMA descriptor queue/scoreboard/barrier control, and fused bias/activation/cast epilogue.
  - [`hw/rtl/tmem/`](hw/rtl/tmem): Dedicated 256 KiB/core 32-bank **Tensor Memory (`TMEM`)** (`VX_tmem_top.sv`) decoupled from the register file with `ld`/`st`/`mma`/`wait` engines, region allocator, bounds/hazard units, swizzled bank crossbars, and Hsiao `(72,64)` SECDED ECC encoder/decoder/scrubber.
- **Verification & Unanimous 4/4 `pro` Sign-Off ([`docs/project/evidence/b2-wave-14/summary.json`](docs/project/evidence/b2-wave-14/summary.json)):**
  - `7/7` Verilator 5.050 `--lint-only -Wall --assert` zero-warning PASS.
  - `8/8` fresh Verilator C++20 + active SVA (`-DASSERTIONS`) binaries PASS with zero-tolerance exact wide-integer oracle checks (`golden_selftest`, `fp4_fp6_fedp` `2,137` vectors, `fp8_bf16_fedp` `3,345` vectors, `systolic_array` `25` tiles, `sparse_wgmma` `20` tests, `tmem_subsystem` `63` checks w/ `CE=6/UE=1` SECDED, `cluster_slice` end-to-end TCU↔TMEM routing, `epilogue_and_sva` `14` checks / `0` SVA failures).
  - `6/6` non-vacuous Yosys 0.69 + Z3 4.8.12 formal proofs + `56/56` `$cover` points + live mutation non-vacuity check + `6/6` Yosys leaf synthesis smokes PASS.
  - Unanimous 4/4 Cycle 5 independent `pro` sign-off (`w14_rev1_c5` `APPROVE`, `w14_rev2_c5` `APPROVE`, `w14_challenger_c5` `CONFIRM 9,840/9,840`, `w14_auditor_c5` `CLEAN`; **18 real RTL bugs caught & fixed** across Cycles 1–5).

#### Wave 15 — Pillar 2 RTL: Coherent 2D Mesh NoC, Distributed L2/SLC MOESI Directory & UCIe 2.0 D2D (**`complete`**, verified pre-silicon)
- **Net LOC:** `+33,841` production RTL LOC (`72,931` cumulative) / `+12,599` DV/formal LOC (`27,920` cumulative).
- **Production RTL (`100` `.sv` files, `96/96` modules instantiated under [`hw/rtl/ucie/bridge/VX_p2_coherent_soc_top.sv`](hw/rtl/ucie/bridge/VX_p2_coherent_soc_top.sv)):**
  - [`hw/rtl/noc/`](hw/rtl/noc): Parameterized 2D Mesh NoC with wormhole VC routers, XY dimension-order deadlock-free routing, escape-VC control, credit-based flow control, 512-bit SECDED ECC (`VX_noc_flit_ecc_{enc,dec}.sv`), multicast fork & collective tree engine, congestion control, token-bucket QoS, and deadlock watchdog.
  - [`hw/rtl/coherence/`](hw/rtl/coherence): 128 MiB/die Distributed L2/SLC slices, MOESI coherence directory FSM, sharer tracker, protocol checker, atomic FP16/INT ALU-in-L2, and writeback/invalidation ordering.
  - [`hw/rtl/ucie/`](hw/rtl/ucie): UCIe 2.0 die-to-die coherent streaming link layer (FDI/RDI adapters, LTSSM, CRC/RS-FEC, replay buffer, ack/nak & credit managers, lane deskew/repair, flit authentication, home proxy, and dual-die address interleaver).
- **Verification Progress Before Wind-Down ([`docs/project/evidence/b2-wave-15/summary.json`](docs/project/evidence/b2-wave-15/summary.json)):**
  - **Stages 0–2B (`3c1740d`):** Pre-remediation baseline passed `7/7` Verilator lint, `7/7` Verilator+SVA binaries (`5,499/5,499` checks, `0` SVA failures), `6/6` formal harnesses (`68/68` covers), `8/8` Yosys leaf synth smokes, and `2/2` mutation checks.
  - **Stage 3 Cycle 1 4-agent `pro` review (`3c1740d`):** Surfaced real RTL & formal defects across NoC ECC/escape-VC/multicast, MOESI upgrade race & O-owner PutS SWMR, WB snoop/AMO loss, FP16 subnormal shift, UCIe credit/replay/auth/dedup, and Auditor VETO-1..4 (`run_noc_coh_formal.py` cover-parser case mismatch & `formal_ucie_crc_replay` depth).
  - **Cycle 1 Remediation Landed (`faa15c9`):** Fixed **20 RTL files** across `noc/`, `coherence/`, and `ucie/` (including full 512-bit 8-lane SECDED ECC disambiguation in `VX_noc_flit_ecc_{enc,dec}.sv`) and **10 DV/SVA files**; post-remediation **`7/7` Verilator lint PASS (`0` warnings)**, **`noc_router` `3,531/3,531` PASS (`0` SVA)**, **`noc_mesh` `481/481` PASS (`0` SVA)**, and `l2_slc_datapath` at `354/359` (`0` SVA).

---

### 2. What Comes Next

Wave 15 passed 7 clean lint targets, 11 Verilator/SVA targets (8,102 checks; no assertion failures),
10 bounded formal targets with 70 covers, and 8 synthesis checks. Four independent reviews and
four live mutation controls are recorded in the [Wave 15 evidence](docs/project/evidence/b2-wave-15/summary.json).
The checked-in tests cover directory ordering, dirty writeback, collective framing, replay credits
and sequence wrap. The actual receive sequence wrap was exercised in simulation, not proven by the bounded reset-start run.

**Current: [Wave 16, memory and tensor transfers](docs/project/b2-wave-16.md).**
The standalone HBM scheduler and SECDED checkpoint passed 92,826 checks across two targets
(`make wave16-a`; [evidence](docs/project/evidence/b2-wave-16/w16-a.json)). The standalone
decompression checkpoint passed 221 raw LZ4, Snappy and DEFLATE jobs, including 35 expected
rejections (`make wave16-de`; [evidence](docs/project/evidence/b2-wave-16/w16-de.json)).
The two-channel native HBM controller passed 16,502 checks with a simulated PHY and a
generic mapped Yosys synthesis check (`make wave16-native`;
[evidence](docs/project/evidence/b2-wave-16/w16-native.json)). The reduced AXI4 bridge
passed standalone protocol, address geometry and native composition checks
(`make wave16-axi`; [evidence](docs/project/evidence/b2-wave-16/w16-axi.json)). Only aligned,
unlocked full-width INCR bursts are supported; this is not full AXI4 or physical PHY
qualification. The opt-in DXA/TMA v2 endpoint passed standalone and native HBM-to-modeled-CTA
checks (`make wave16-dxa`; [evidence](docs/project/evidence/b2-wave-16/w16-dxa.json)). It is not
on the legacy ISA/SoC path; failed commands may have written partial output. A separate
[DXA-to-local-memory checkpoint](docs/project/evidence/b2-wave-16/w16-dxa-cta-lmem.json)
passed 75,142 checks using a modeled source and three real stock LMEM RTL endpoints
(`make wave16-dxa-cta-lmem`). Commit follows the selected DMA write, not row acceptance.
The separate [combined HBM-to-LMEM test](docs/project/evidence/b2-wave-16/w16-dxa-hbm-cta-lmem.json)
passed 64,093 checks: nine matched modeled PHY reads reached 18 real bank writes,
with 770 independent LSU readbacks. No consumer barrier or physical memory is qualified.
The [opt-in DXA completion receiver](docs/project/evidence/b2-wave-16/w16-dxa-completion-receiver.json)
checks exact committed counts, separates success from failure, and holds the result
until the consumer accepts it. Its real-engine test uses modeled memory responses;
it does not bind the stock consumer barrier.
The optional [per-CTA completion dispatcher](docs/project/evidence/b2-wave-16/w16-dxa-cta-completion-dispatch.json)
delivers one typed result to each actually armed CTA and waits for every
selected handshake before exposing aggregate completion. It does not
change or drive the stock barrier.
A shared native
beat guard now verifies masked writes and on-demand scrub without releasing the addressed beat
before the real write result (`make wave16-guard`; [evidence](docs/project/evidence/b2-wave-16/w16-guard.json)).
The default AXI bridge still rejects nonzero partial strobes. An opt-in AXI wrapper passes actual
byte masks to the shared guard (`make wave16-axi-guarded`;
[evidence](docs/project/evidence/b2-wave-16/w16-axi-guarded.json)). It is not a coherent SoC or
physical PHY integration. A standalone logical symbol ECC codec
passed independent checks (`make wave16-symbol-ecc`;
[evidence](docs/project/evidence/b2-wave-16/w16-symbol-ecc.json)). The standalone tagged
codeword port passed 25,341 checks over default SECDED-512, explicit symbol-512 and
SECDED-128 (`make wave16-codeword-port`;
[evidence](docs/project/evidence/b2-wave-16/w16-codeword-port.json)). The two codeword
formats are not interchangeable. The optional single-channel model connects the scheduler
and codeword port to modeled encoded storage and passed 5,528 checks with separate SECDED
and symbol configurations (`make wave16-codeword-channel`;
[evidence](docs/project/evidence/b2-wave-16/w16-codeword-channel.json)). The separate
two-channel array passed 1,336 checks for interleaved addresses, distinct live host tags
and independently stalled channels (`make wave16-codeword-array`;
[evidence](docs/project/evidence/b2-wave-16/w16-codeword-array.json)). The optional
shared guard over that array passed 2,531 checks for ordinary reads and full or masked
writes to modeled storage (`make wave16-codeword-guarded`;
[evidence](docs/project/evidence/b2-wave-16/w16-codeword-guarded.json)). None of these
checkpoints changes the native controller or qualifies a physical PHY or device. The project-specific AF4S
C++ producer and standalone RTL decoder passed byte-exact tests on pre-quantized MXFP4
weights (`make wave16-af4s`; [evidence](docs/project/evidence/b2-wave-16/w16-af4s.json)).
The opt-in AF4S plane store now verifies actual CLI frames into modeled private
weight and scale destinations after terminal write acknowledgments
(`make wave16-af4s-plane`; [evidence](docs/project/evidence/b2-wave-16/w16-af4s-plane.json)).
The native-source checkpoint reads AF4S bytes and stages both planes through actual guarded
HBM RTL with a simulated PHY (`make wave16-af4s-native`;
[evidence](docs/project/evidence/b2-wave-16/w16-af4s-native.json)). It does not attach to a
real TCU or coherent SoC, qualify a physical PHY, change the raw DE ABI, or implement Bitcomp.
The host-only MXFP4 B layout helper matched the stock host metadata packer on 646 cases
(`make wave16-mxfp4-b-layout`; [evidence](docs/project/evidence/b2-wave-16/w16-mxfp4-b-layout.json)).
That compares buffer bytes on the CPU, not stock kernel execution. The optional
[AF4S B publisher](docs/project/evidence/b2-wave-16/w16-af4s-b-publish.json) passed 12,348
checks at a modeled five-port client boundary. For the tested B shape, it exposes a
descriptor only after the packed weights, private scales and derived metadata are
acknowledged (`make wave16-af4s-b-publish`). The guard was only linted in that first
checkpoint. A separate [test-only guarded composition](docs/project/evidence/b2-wave-16/w16-af4s-b-publish-guarded.json)
passed 16,167 checks with the unchanged five-client guard and native controller RTL
on two modeled PHY lanes (`make wave16-af4s-b-publish-guarded`). It verified one exact
descriptor and one final matching write error that produced no descriptor. This adds
verification, not production code, stock kernel execution, or physical hardware evidence.

The [opt-in multi-shape publisher](docs/project/evidence/b2-wave-16/w16-af4s-b-publish-multishape.json)
passed 65,045 checks at a modeled guard-client boundary, including all 128
seven-bit metadata tags for the largest tested job and scratch reuse on a smaller
job. Both fixed-shape transcripts matched their prior baselines byte for byte.
The separate [guarded opt-in test](docs/project/evidence/b2-wave-16/w16-af4s-b-publish-multishape-guarded.json)
passed 46,447 checks for N24/K160 through the unchanged real guard and controller
with a dual modeled PHY. It matched 703 PHY returns and verified 2,520 plane bytes.

The opt-in [AF4S B tile reader](docs/project/evidence/b2-wave-16/w16-af4s-b-tile-reader.json)
passed 51,378 checks on the actual publisher, native guard, and compact TCU
prefetch RTL with a modeled PHY. It delivered two exact tiles and withheld
output on read and padding errors. This does not exercise TCU arithmetic or
stock-kernel execution.

The opt-in [MXFP4 operand grouper](docs/project/evidence/b2-wave-16/w16-mxfp4-operand-groups.json)
passed 336 checks with unchanged compact prefetch and eight-lane FEDP RTL.
It compared twelve separate FP32 group results and 192 exact operand bytes.
It does not implement a fused K32 dot product or exercise a stock kernel.

The opt-in [MXFP4 serial accumulator](docs/project/evidence/b2-wave-16/w16-mxfp4-serial-accum.json) passed 1,006 checks
through real compact prefetch and unchanged FEDP. It feeds each accepted
FP32 result into the next group, keeps sticky flags and retires only after
the fourth return. The test distinguishes four rounded updates from a
fused K32 dot product. It does not run a stock kernel or physical device.

The opt-in [AF4S-to-MXFP4 tile path](docs/project/evidence/b2-wave-16/w16-af4s-mxfp4-tile-execute.json) passed 75,188 checks.
One modeled memory trace reaches the real compact prefetch and FEDP, with
exact FP32 output after B correction. Read/padding/geometry failures and a
separate poisoned reader reply never reach arithmetic. A and C are fixtures;
no physical DRAM or stock kernel was run.

The opt-in [AF4S multi-K32 reducer](docs/project/evidence/b2-wave-16/w16-af4s-mxfp4-k-tile-reduce.json) passed 100,482 checks
while carrying one column's rounded FP32 result across consecutive K32
tiles. A real modeled K2 failure prevents the next A request. The three-tile
success differs from a hypothetical single-round result. A is supplied by
a tagged test source, and the PHY is modeled.

The opt-in [AF4S masked column reuse](docs/project/evidence/b2-wave-16/w16-af4s-mxfp4-masked-tile-execute.json) passed 107,286 checks.
A full mask used 9 modeled reader transactions versus 72 for the same
eight columns executed as separate one-hot requests. All 32 intermediate
FP32/flag results and eight final columns matched. The comparison measures
modeled requests, not hardware speed.

The opt-in [guarded A source](docs/project/evidence/b2-wave-16/w16-af4s-mxfp4-k-tile-reduce-guarded-a.json) passed 117,490 checks.
It feeds the existing reducer from actual guard client 6 with a modeled
PHY, keeping A correction separate from B. An A read failure at K2
prevents both K2 B and K3 A requests. This does not run a stock kernel.

The opt-in [guarded masked vector reducer](docs/project/evidence/b2-wave-16/w16-af4s-mxfp4-guarded-mask-k-reduce.json) passed 150,297 checks.
The same modeled three-column problem used 3 A and 27 B reads as one
masked run, versus 9 A and 81 B reads as three separate one-hot runs,
with matching FP32 outcomes. A and B K2 faults each stop before K3.
These are modeled read counts, not hardware speed.

The opt-in [guarded result store](docs/project/evidence/b2-wave-16/w16-af4s-mxfp4-guarded-result-store.json) passed 181,808 checks.
It writes only the selected FP32 words through the existing masked memory
guard and holds completion until the matching response. The modeled tests
also cover a rejected destination and separate read/write media errors.

The [independent AXI result readback](docs/project/evidence/b2-wave-16/w16-af4s-mxfp4-guarded-result-axi-readback.json) passed 152,305 checks.
A separate client read the selected results and preserved bytes through
the modeled memory path, and returned an error for a matching read fault.

The opt-in [guarded DXA-to-CTA service](docs/project/evidence/b2-wave-16/w16-dxa-guarded-cta-service.json) passed 64,732 checks
for four real RTL transfer cases with a modeled PHY. It binds one
command through banked local memory and through each CTA's independent
completion. A separate wrong-echo test proves the genuine READ remains owed.

The opt-in [AXI codeword path](docs/project/evidence/b2-wave-16/w16-axi-codeword.json) verifies a one-time format declaration
and the real masked write and read path in two separately provisioned formats.
The modeled fault patterns distinguish SECDED and logical-symbol behavior;
this is not physical Chipkill or validation of stored format by inspection.

The opt-in [zlib envelope](docs/project/evidence/b2-wave-16/w16-de-zlib.json) passed 123,390 checks on exact frame
validation and Adler-32. It accepts one dictionary-free member with a
32 KiB declaration and keeps decoded bytes provisional until the final result.

The opt-in [guarded zlib source](docs/project/evidence/b2-wave-16/w16-de-zlib-guarded-source.json) passed 29,231 checks through
the actual RTL memory path with a modeled PHY. A genuine read error stops
new work without withdrawing a byte already offered to the consumer.

The [fixed/dynamic DEFLATE DXA test](docs/project/evidence/b2-wave-16/w16-dxa-deflate-huffman.json) passed 46,398 checks
through real guards, banked memory, and typed completion RTL with a
modeled PHY. The service reported failure for a late extra byte even
though the destination writes had completed.

The [directed RS codeword repair test](docs/project/evidence/b2-wave-16/w16-codeword-rs-scrub.json)
passed 3,876 checks: the unchanged guard wrote the exact repaired codeword,
waited for an actual modeled write acknowledgment, and read the same beat
without a correction. A clean and an uncorrectable scrub never rewrote media.
This does not qualify background scrub or physical memory.

The [directed RS repair retry test](docs/project/evidence/b2-wave-16/w16-codeword-rs-scrub-retry.json)
passed 3,817 checks. A matched failed write held the same-beat reservation
through the real native error. The next read still needed correction; a
fresh requested repair then produced a clean read. This is modeled media.

The [opt-in DXA CTA read gate](docs/project/evidence/b2-wave-16/w16-dxa-cta-read-gate.json)
passed 39,163 checks, including six real stock LSU reads after accepted
per-CTA success. A late failure denied reads even after all destination
bytes had been written. This is a local read path, not a stock barrier.

The [bounded CTA ownership proof](docs/project/evidence/b2-wave-16/w16-dxa-cta-read-gate-formal.json)
checks 106 assertions through step 32 in reduced one- and three-CTA
configurations. Nine independent reachable scenarios include a held
read and release, a matching preflight cancellation, and malformed
returns that cannot clear the outstanding read. This is a bounded
interface proof, not a full-width or stock barrier qualification.

The [reusable guarded DXA read service](docs/project/evidence/b2-wave-16/w16-dxa-cta-read-service.json)
now binds transfer and consumer through one opt-in production interface.
All 39,163 prior directed checks passed on the newly elaborated
composition. Its internal launch and completion wires cannot be supplied
independently by the caller. The stock/default path is unchanged.

An [opt-in zlib-to-CTA path](docs/project/evidence/b2-wave-16/w16-dxa-zlib-cta-service.json)
passed 19,073 checks against real stock banks and a modeled PHY.
A readable bad Adler checksum produced a typed failure after every
destination byte had already been written. The stock codec IDs are unchanged.

The [mid-frame zlib read-error test](docs/project/evidence/b2-wave-16/w16-dxa-zlib-cta-media-fault.json)
passed 16,596 checks. After a matched modeled media error, the selected
CTAs retained only their previously committed 36 bytes each, and the
unfinished row stayed untouched. A separate job succeeded without a shared reset.

The [zlib integrity-to-read composition](docs/project/evidence/b2-wave-16/w16-dxa-zlib-cta-read-service.json)
passed 26,028 checks. Its gated stock LSU never offered a read for a bad
checksum even though a separate fixture port could read the bytes.
Matching successful CTA events authorized two actual reads.

The [wrapped Huffman CTA regression](docs/project/evidence/b2-wave-16/w16-dxa-zlib-cta-huffman.json) passed 42,107 checks.
It decoded valid fixed and dynamic zlib frames. With the correct Adler
checksum and all destination writes already complete, one extra raw
byte still forced a typed size failure and blocked both gated reads.
A clean dynamic frame succeeded without a shared reset.

The [guarded zlib record writer](docs/project/evidence/b2-wave-16/w16-de-zlib-guarded-record-commit.json) stages 64 bytes
before offering any destination write. Its directed suite passed 8,281
checks: a bad checksum never writes, a clean guarded write is read
back independently, and a matched media write error earns no success
credit. The PHY is modeled and the stock/default path is unchanged.

The [aligned 64-bit AXI bridge](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-scalar.json) passed 1,634
checks with the real HBM guard and a modeled PHY. Its masked write
preserves neighboring bytes, and reads return data to its original
bus lane. The tests cover the last legal word, rejection of an
address above the aperture, exact malformed three-beat drain, and
real matched read/write failures. The full-width adapter is unchanged.

The [validated zlib-to-MXFP4 import](docs/project/evidence/b2-wave-16/w16-de-mxfp4-zlib-a-import.json) passed 42,393
checks. The existing compute path read the two native A rows from
the actual acknowledged write, then matched all 24 arithmetic groups
and three independently checked output columns. Bad checksum,
overlapping ranges, and a matched A write error never launched the
consumer. This is an opt-in, modeled pre-silicon checkpoint.

The [four-row MXFP4 A publisher](docs/project/evidence/b2-wave-16/w16-de-mxfp4-zlib-a4-commit.json) passed 82,097
checks. Both guarded writes had to acknowledge before the actual
K128 compute path launched. A real error on the second write
retained exactly 64 acknowledged bytes and authorized no compute,
while a valid-checksum frame with bad native padding issued no
write. All 16 tested groups and the selected output matched the host
oracle. The PHY is modeled.

The [guarded FP32 feedback path](docs/project/evidence/b2-wave-16/w16-mxfp4-guarded-c-feedback.json) passed 29,611
checks. One real MXFP4 reduction stored its selected values. A
matching guarded read returned those bytes as the second pass's
C input, whose checked result differs from the zero-input case.
A failed first write or failed feedback read did not launch the
second pass. The PHY is modeled.

The [explicit HBM guard handoff](docs/project/evidence/b2-wave-16/w16-hbm3e-guard-owner-handoff.json) passed 3,672
checks. The new requester could not enter until the original owner
accepted its real result and the switch receipt was accepted, even
with a repeated local tag and address. Independent guarded traffic
continued during the wait. The reverse handoff drained a real
matched write error without a rollback claim.

The [per-port HBM address windows](docs/project/evidence/b2-wave-16/w16-hbm3e-guarded-window.json) passed 5,160 checks.
Closed, out-of-range and read-only write requests emitted no guard
VALID. A narrowed grant did not become active until its held
configuration receipt was accepted; a configuration offer waited
through the old native request and its held result, independently
of the outer AXI B. This is not a global fence or an upstream AXI
queue drain.

The [guarded device-memory descriptor fetch](docs/project/evidence/b2-wave-16/w16-dxa-guarded-descriptor.json) passed
64,808 checks against the unchanged CTA service and actual stock banked
LMEM, with modeled HBM. A held or failed upper metadata read could not
launch the child. An overlong stride, a reserved record byte, and a
short trusted metadata window were rejected before child acceptance.
Two real transfers committed 74 bank writes and were checked through
the stock read path. Fetch acceptance is not transfer completion.

The [guarded descriptor publisher](docs/project/evidence/b2-wave-16/w16-dxa-guarded-descriptor-publish.json) passed 68,398
checks through actual guarded writes and readback. Both real write
acknowledgments were needed before fetch; an upper write error left
64 acknowledged bytes and no fetch. The unchanged fetcher rejected
an out-of-range canonical descriptor after both writes, and a held
fetch result fenced publication while older CTA work progressed.
Neither publication acceptance nor the acknowledged prefix establishes
a completed transfer, rollback, or hardware visibility.

The [one-use foreground HBM scrub permit](docs/project/evidence/b2-wave-16/w16-hbm3e-guarded-scrub-port.json) passed 2,265
checks. Bad tickets, wrong or unaligned addresses and a spent permit
never reached the guard. An ordinary read of the repaired beat
completed after the real write acknowledgment while the scrub receipt
was still held. A second scrub remained blocked during that hold.
A separate real repair write error returned a typed media failure;
the failed beat was not probed. No background patrol was enabled.

The [bounded HBM scrub patrol](docs/project/evidence/b2-wave-16/w16-hbm3e-guarded-scrub-patrol.json) passed 2,239 checks.
An accepted pause or stop did not cancel actual repair debt; an
independent AXI read completed while one repair acknowledgment
waited. A deadline revoked an unused real permit without issuing
to memory. An actual uncorrectable read stopped at its first
unconfirmed address without a rewrite. The cycle limit constrains
new work, not how long an already-issued repair may take.

The [guarded scrub synthesis check](docs/project/evidence/b2-wave-16/w16-hbm3e-guarded-scrub-synthesis.json) mapped the exact
foreground permit port and bounded patrol, at default and narrow
settings. All four generic maps passed the structural checks with
no latches or unresolved cells. The patrol map includes its real
permit-port child; the guard and PHY remain outside the maps.
This added verification, not production lines or device evidence.

The [bounded patrol proof](docs/project/evidence/b2-wave-16/w16-hbm3e-guarded-scrub-patrol-formal.json) checked 23 assertions
through step 32 under two source-hold assumptions, with no fairness
or response deadline. Six separate reachable witnesses guard
against an empty proof. Removing the armed deadline veto produced
a real counterexample. This is a two-beat abstract guard proof,
not a proof that hardware always responds or physically repairs.

The [fixed-header gzip envelope](docs/project/evidence/b2-wave-16/w16-de-gzip.json) passed 27,864 checks
against the unchanged raw DEFLATE decoder and pinned libz. Separate
CRC32 and decoded-size failures rejected members that had already
emitted all 64 provisional bytes. The fixture also checked empty,
stored, fixed and dynamic bodies, declared truncation, surplus data
and held results. This adds an opt-in subset, not a default route,
full gzip compatibility or verified memory publication.

The [guarded gzip record](docs/project/evidence/b2-wave-16/w16-de-gzip-guarded-record-commit.json) passed 21,359 checks. It stages
one 64-byte record privately, rejects separate late CRC32 and ISIZE
failures without a destination write, and credits bytes only after
the matching clean write acknowledgment. A separate guard client
read back the committed record from modeled memory.

The [guarded DXA service](docs/project/evidence/b2-wave-16/w16-dxa-guarded-descriptor-service.json) passed 15,364 checks in 889 cycles.
One trusted submission stays owned across metadata publication,
the true CTA aggregate if a child accepted, and the final held
host result. The modeled HBM fixture checked both receipt orders, 14 real stock
bank writes and a genuine media failure that preserved the committed
prefix. Publication alone cannot release that lease.

The [AXI window drain](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-guarded-window-drain.json) passed 2,090 checks.
It waits for the host to accept the old write response and the
last read beat before changing the native memory grant. The
fixture checked an old masked write against later modeled
readback, independent peer progress, and a write denied by the new
read-only grant.

The [two-client AXI window coordinator](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-window-pair-cfg.json) passed
3,521 checks. It preserves existing grants on writable overlap,
allows concurrent reads under overlapping read-only grants, and
waits for the real revocation receipt before authorizing the
queued writer. The accepted write was read back from modeled memory.

The [production two-port AXI aperture](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-window-pair-aperture.json) reproduced
the existing 3,521-check workload through one actual RTL instance.
It joins the two window drains and the grant coordinator to the
shared guard and existing modeled PHY. It is opt-in and does not
switch the stock SoC memory path.

The [AXI window synthesis check](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-window-synthesis.json) reproduced four
generic maps: default and narrow profiles of the real AXI drain
hierarchy and of the standalone two-window controller. Both runs
matched all four path-normalized design and flow fingerprints.
This adds verification, not production lines or physical results.

The [two-slot DXA reader](docs/project/evidence/b2-wave-16/w16-dxa-hbm-two-slot-read.json) passed 2,090 checks.
A younger read became ready while an older physical return was
held, but the host still received the older result first. The
same run verified cross-beat assembly, correction, media faults
and an aperture reject with no lower traffic.

The [DXA read-ahead frame feed](docs/project/evidence/b2-wave-16/w16-dxa-hbm-two-slot-frame-feed.json) passed 5,033 checks.
In one case, an error blocked a new request despite a free read
slot. Other cases drained already accepted younger reads. Older
clean bytes remained available and only the accepted prefix was
reported. No bytes from a
failed or discarded fragment were emitted.

The [checked read-ahead gzip path](docs/project/evidence/b2-wave-16/w16-de-gzip-readahead-record.json) passed 30,852
checks. It exposes a 64-byte record only after both real success
receipts. The fixture separates CRC, size and source failures
and exercises both receipt orders. No destination write occurs.

The [guarded gzip writeback path](docs/project/evidence/b2-wave-16/w16-de-gzip-readahead-store.json) passed 13,897 checks.
It credits 64 bytes only after the matching clean write acknowledgment.
A separate guarded port read back the stored codeword after host success;
the rejected CRC frame launched no write, and the actual write error
earned zero credit.

The [gzip-to-CTA import path](docs/project/evidence/b2-wave-16/w16-dxa-gzip-readahead-cta-import.json) passed
30,989 checks. A real guarded writeback receipt starts the fixed
CTA transfer. A true downstream read error preserves the 64-byte
HBM commit and reports actual CTA credits of 8, 0 and 8 bytes.
A later successful job delivers 64, 0 and 64 bytes.

The [committed-beat tensor import](docs/project/evidence/b2-wave-16/w16-dxa-gzip-readahead-tensor-import.json) passed 16,657 checks.
Real metadata selects rank-five im2col and SW32 for the
acknowledged 64-byte HBM beat. The two selected CTAs each
received 48 bytes, including out-of-bounds fill. A wider
descriptor span was rejected despite a larger write grant.

The [shared RS patrol service](docs/project/evidence/b2-wave-16/w16-hbm3e-guarded-rs-patrol-service.json) passed 3,022 checks.
A younger same-beat read waited for the actual modeled repair
acknowledgment, while a disjoint AXI write and read both completed.
A separate failed repair took precedence over STOP and earned no credit.

The [private RV64 CTA mailbox](docs/project/evidence/b2-wave-16/w16-dxa-rv64-cta-mailbox.json) passed 11,548 checks.
Two stock launches of the same RV64 program used ordinary loads
and stores to consume typed test results. The successful program read
stock local memory; the failure case did not. An accepted
program ACK did not release the lease until the old core drained.

The [guarded RV64 CTA service](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-service.json) passed 17,369 checks.
The stock program gets a typed result from the real guarded
transfer rather than a test result provider. A matched modeled
media error left one four-byte bank write and the kernel did
not read LMEM. The clean job delivered both words.

The [RS slice backing port](docs/project/evidence/b2-wave-16/w16-hbm3e-rs-slice-backing-port.json) passed 6,528 checks.
Two independent slice ports share guarded RS backing and bounded patrol.
A masked write waited for an older same-beat repair while a disjoint
read progressed; a genuine media error returned a poisoned completion.

The [paired guarded RV64 CTA service](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-pair-service.json) passed 36,324 checks.
Two independent stock programs consumed one rank-five transfer. A real
modeled shared-source read failure left 24 bytes in each selected
local memory, and both programs reported the error without loading
it. Both owners had to drain before the next group could start.

The [RS slice synthesis checkpoint](docs/project/evidence/b2-wave-16/w16-hbm3e-rs-slice-synthesis.json) reproduced three
generic netlists and passed 17 bounded SAT checks. At the leaf
interface, falsely corrected full- and zero-strobe write replies
could not retire an outstanding request. A later canonical reply
returned poison, while a genuinely partial write allowed correction.

The [paired raw LZ4 conformance gate](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-pair-lz4.json) passed 34,927
checks. The unchanged guarded path decoded 48 bytes into each
selected SRAM. A separate decoder failure retained 32 bytes per
recipient while the underlying memory operations all completed
cleanly. Both stock programs reported the error and skipped LMEM.

The [guarded stock-local transaction barrier bridge](docs/project/evidence/b2-wave-16/w16-dxa-guarded-cta-txbar-bridge.json)
passed 5,111 checks. Genuine stock barrier operations accepted
EXPECT and ARRIVE before the bridge issued one stock barrier
notification. A matched modeled read failure retained its four-byte
local-memory prefix but did not release the barrier.

The [private RV64 firmware and TXBAR test](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-txbar.json) passed
23,144 checks. In the isolated core build, successful firmware waited
at the actual stock barrier, resumed on one TXBAR, and loaded the
completed local data. The failed kernel read a typed error reporting
four committed bytes, skipped WAIT and the local load, and drained
without clearing the quarantined barrier.

The [reusable guarded RV64 TXBAR service](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-txbar-service.json) passed
24,084 checks. It held the accepted descriptor stable while the host
changed inactive inputs, required a matching drain certificate, and
kept the successful barrier leased through the held host receipt.
A modeled read failure retained four committed bytes and stayed
quarantined after the error receipt retired.

The [grouped CTA role projector](docs/project/evidence/b2-wave-16/w16-dxa-guarded-cta-role-projector.json) passed 9,672 checks.
One true raw terminal is preserved while each recipient can take
its own typed result. A matched modeled source read error left
32 committed bytes in slot 0 and 24 in slot 2; actual SRAM
readbacks verified each prefix and the untouched middle slot.

The [private RV64 grouped role endpoint](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-txbar-endpoint.json) passed 23,127 checks.
One real stock RV64 core took its typed result, issued WAIT, woke on
one stock TXBAR and loaded destination SRAM while its peer result and
the original group receipt remained held. A modeled read failure left
32 committed bytes on the core's role and 24 on the peer. The failed
firmware issued no WAIT or destination-SRAM load, the scheduler did
not wake, and the owned slot stayed quarantined. The peer is a live sink, not a second stock core.

The [paired private RV64 role service](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-service.json) passed 53,478 checks.
Two real private stock cores each completed first in a different group
while the other's mailbox read was held. Across two successful groups,
the cores independently waited, woke and loaded their own SRAM. One
modeled source read failure left 32 and 24 bytes in the two selected
SRAMs. Neither failed core waited, woke or loaded destination data.
Successful groups retired both members together after host acceptance;
the failed group did not admit a new lease.

The [private RV64 mailbox aperture](docs/project/evidence/b2-wave-16/w16-dxa-rv64-mailbox-aperture.json) passed 4,406 checks
against the real P53 mailbox and stock DCR flush producer. Equal
native tags stayed associated with their original ports. A held
private read kept the flush from advancing, and an ordinary posted
write did not release the owner until its separate completion
certificate arrived. The ordinary backing was modeled; the fixture
did not execute firmware or qualify a production core route.

The [opt-in production stock RV64 island](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-island.json) passed 28,891 checks.
Real RV64 firmware read ordinary data before its private mailbox claim.
Successful firmware waited, woke on the actual stock TXBAR and loaded
its destination SRAM; a modeled guarded read failure did not wake it.
Two real posted firmware outputs had to retire in modeled ordinary
backing before their independently attested owner drains. Separate
stock probes observed unsupported global and legacy requests without
granting their hardware handshakes.

The [opt-in RV64 role-pair tile](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-tile.json) passed 54,293 checks
with two actual stock processors. The first processor to finish changed
across two successful groups while an actual peer instruction return
was withheld. Four stock WAIT/TXBAR sequences woke and read back local
SRAM. One modeled source failure preserved 32 bytes in each selected
stock SRAM and neither failed kernel waited, woke or read destination
SRAM. Both successful groups retired only after both lane drains
and the genuine host receipt. Ordinary backing and the guarded PHY
were modeled.

The [native ordinary RV64 D-memory adapter](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-ordinary-dmem.json) passed
5,146 checks through the real HBM guard/controller and a modeled PHY.
A masked store preserved every other byte in its physical beat. An
independent read completed while the final PHY write was held; the real
stock DCR's local D-side fence stayed pending until that matching write
acknowledgment. Three modeled media failures and separate bad echoes
did not produce a new successful stock result. This fixture exercises
the stock D interface and DCR block; it does not run CPU firmware.

The [five-client guarded RV64/HBM tile](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-hbm-tile.json) passed
94,803 checks with two real stock processors and one real
guard/controller using a modeled PHY. Both processors' ordinary data
now uses the same guard as the three DXA services. A held final write
blocked exact tagged owner drains even after the cores exited and other
proofs were ready. The stock I-side flush returned while the D-side and
full DCR receipt waited for that same write. Two separate ordinary media
failures parked the group. An unrelated true DXA source failure kept
32 bytes in each stock destination and did not wake either kernel.
Instruction backing and cold media were modeled.

The [guarded HBM boot provisioner](docs/project/evidence/b2-wave-16/w16-hbm3e-guarded-boot-provisioner.json) passed 12,003
checks. Through the real guard/controller and a modeled PHY, the host
wrote every word in three selected windows and the provisioner read
each one back for a clean full-beat comparison. Real media errors,
a correctable read, and a clean ECC codeword with wrong data did not
qualify boot. A held success receipt did not mount until host
acceptance, and accepting one during a current transport fault did
not mount. This is a standalone boot block, not a CPU boot test.

The [shared boot and paired RV64 tile](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-boot-tile.json) passed
78,047 checks through one real HBM guard/controller with a
modeled PHY. The host provisioned the cold memory and both stock
processors then used it without resetting or reseeding the controller.
A bad physical write, clean-but-wrong readback, or a fault at acceptance
of a held success receipt could not authorize runtime. Metadata could
not overlap any of the prepared payload, even outside the current
job's subset. The existing five-client command also reproduced its
full 94,803-check result on the shared
fabric without enabling the boot client.

The [guarded stock RV64 instruction endpoint](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-instruction-mem.json) passed
3,112 checks. It returned the requested 32-bit word
and complete stock tag through the real guard/controller with a
modeled PHY. The actual stock I-side flush waited for both the
lower read and the held upper response. A genuinely corrected
read returned the right word, while a separate genuine media
failure produced no instruction or local fence completion.
This is an isolated stock-shaped I endpoint with no CPU execution.

The [paired RV64 execution tile](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-tile.json) passed **74,990 checks**.
One HBM guard with a modeled PHY loaded two distinct stock programs
and their data at cold boot. Two stock processors then fetched **98 real
instruction reads** through their private guarded ports without a board
instruction responder. The run verified real local I/D flush receipts,
two ordinary stores, 12 stock SRAM commits and host-accepted group
retirement. The five- and six-client targets reproduced their previous
94,803- and 78,047-check results byte-for-byte.

The [paired RV64 instruction media-failure test](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-media.json) passed
**72,268 checks**. A matching physical failure on the
role-1 instruction read produced one held, typed fault and no stock
instruction. While runtime admission stayed closed, the independent,
already-issued role-0 EXIT read completed normally. The fixture left
a separate genuine D write and the failed instruction's stock debt
outstanding; it did not certify group retirement or reset recovery.

The [guarded AXI read-ahead endpoint](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-guarded-read-ahead.json) passed **1,670 checks**.
It gathered two real reads through one guard and a modeled PHY. The younger
completion arrived first, but the host received the original order;
24 cycles with RVALID held and RREADY low did not free a third credit. The same
run checked real masked-write completion and readback, a matching
read error reported as zero/SLVERR, and three aligned geometry rejections (4 KiB crossing, high start,
and high end) with six zero response beats and no physical read.

The [128-byte guarded gzip store](docs/project/evidence/b2-wave-16/w16-de-gzip-readahead-store-128.json) passed **26,343 checks**.
It held the true footer after all output bytes were staged, waited
for real full-beat write acknowledgments, and read back both beats
through a separate guard client. A bad CRC caused no writes. An
upper write error returned only 64 acknowledged bytes, not full
success. All four existing 64-byte gzip workloads reproduced their
prior output exactly.

The [128-byte gzip tensor import](docs/project/evidence/b2-wave-16/w16-dxa-gzip-readahead-tensor-import-128.json) passed **51,270 checks**.
Two full guarded write acknowledgments made exactly 128 bytes
available to the existing rank-five descriptor fetcher. A descriptor
whose fifth-axis stride exceeded the paid span was rejected even
though the write window was larger. A real upper write error gave
64 bytes of qualified credit and started no fetch or CTA.
The valid transposed case read both payload halves and committed
64 real stock local-memory writes across the two selected lanes.
The default 64-byte tensor run reproduced its original output exactly.

The [banked guarded HBM wrapper](docs/project/evidence/b2-wave-16/w16-hbm3e-banked-guarded.json) passed **1,909 checks**.
Three peer lanes completed actual work while lane zero's physical
read command was held, and again while its accepted read still
owed a physical return. Peer lanes accepted three refresh commands
in each modeled stall. A same-client duplicate tag remained blocked through a
nine-cycle host response hold; a separate real masked write
preserved the unselected bytes on readback.

The [native queue-capacity comparison](docs/project/evidence/b2-wave-16/w16-hbm3e-banked-guard-capacity.json) used the same
four-lane geometry with one native controller slot per lane and a
real held lane-zero return in both topologies. Three peers completed reads during the actual native
VALID-without-READY block in the banked topology. In the unchanged
shared topology, the peers were admitted but none issued or completed
a data read until lane zero could advance. Healthy lane refresh
continued in both, and both drained all five genuine requests.
This is a verification-only checkpoint, not a throughput benchmark.

The [banked SECDED patrol service](docs/project/evidence/b2-wave-16/w16-hbm3e-banked-secded-patrol-service.json) passed **2,251 checks**.
Two opted-in patrols corrected and rewrote real modeled codewords
through separate guards. One genuine uncorrectable read produced a
typed failure and no rewrite. A younger same-beat foreground read
was admitted by its lane guard but did not issue natively until the
matching repair write completed. The peer repair and clean readback
completed while that write return was still owed.

The [banked SECDED span service](docs/project/evidence/b2-wave-16/w16-hbm3e-banked-secded-span-service.json) passed **2,515 checks**.
Five genuine reads covered the last five beats below the aligned
4 GiB exclusive boundary without wrapping. A separate three-stripe requested span paid
only the two capped reads. A genuine uncorrectable lane did not
retire the group while another lane's correction write was owed.
A malformed span generated no demand traffic; refresh stayed
independent.

The [four-lane guarded RS codeword path](docs/project/evidence/b2-wave-16/w16-hbm3e-banked-rs-codeword-top.json) passed **5,356 checks**.
It verified two full modeled repair writes, one corrected ordinary
read with no rewrite, and one known uncorrectable read. Four peer
requests retired, and the three peer lanes accepted refresh, while
a distinct lane-zero native request was held behind an unpaid
repair. A separate same-beat read stayed behind the real rewrite
terminal. A rejected format declaration kept data closed while
all four lane schedulers still refreshed.

The [banked RS patrol service](docs/project/evidence/b2-wave-16/w16-hbm3e-banked-rs-patrol-service.json) passed **6,016 checks**.
All four lanes refreshed while the format was unbound, with no
patrol or foreground admission. Three lanes later ran patrols.
A paused lane accepted its own tagged RESUME while a peer's
repair write was still owed. A genuinely blocked foreground offer
deferred its target patrol, with the pressure signal confined to
that lane. The two held patrol
results kept independent credit, and a separate known
uncorrectable read returned a typed media failure without rewrite.

The [banked AXI SECDED path](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-secded-patrol-top.json) passed **3,049 checks**.
An older read of a scrubbing beat waited behind the true repair
return. A younger read paid its guard receipt but could not pass
the older host beat or free a third credit. An independent masked
write returned B, and peers accepted refresh, while the repair
was still owed. The last aligned beat below 4 GiB wrote and read
back on lane three. Out-of-range and in-range page crossings
returned their respective AXI errors without demand traffic.

The [stock-role Snappy verification](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-snappy.json) passed **132,744 checks**.
The rank-five raw stream produced 48 bytes and committed exact
swizzled writes to each selected stock bank. Both roles woke on
their real barriers and each executed an independently checked
load. The second job used clean modeled memory but contained an
invalid zero-distance copy. It paid the declared input tail,
reported a real typed error, and produced no tensor writes, wakes,
or successful group retirement. No production logic changed.

The [stock-role DEFLATE verification](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-deflate.json) passed **187,903 checks**.
One fixed-Huffman and one dynamic-Huffman raw block each produced
the independently checked 32 bytes. Each job committed 32 bytes to
each selected bank. In each job, both roles woke on their real
barriers and each executed one independently checked stock load. Both groups
retired under distinct identities without a second boot. This was
verification only; no production logic changed.

The [gzip128-to-stock im2col service](docs/project/evidence/b2-wave-16/w16-dxa-gzip128-stock-pair-im2col-service.json) passed **40,120**
checks on its success path and **15,158** on an independent
matched upper-write-error run. The stock pair did not start until
the exact 128-byte scratch store was acknowledged and checked.
It used real im2col source reads and committed 48 bytes to stock LMEM
in each selected CTA (slots 0 and 2). Each role executed one checked
stock LMEM load after its own wake.
Scratch was released after the original group result and native
retirement. On upper-write failure the modeled lower 64-byte
prefix remained, and no stock launch or scratch release occurred.

The [open AF4S-to-stock B-load service](docs/project/evidence/b2-wave-16/w16-dxa-af4s-stock-pair-b-load.json) passed **50,936**
checks in **2,008** cycles. A fixed 89-byte N8/K32 frame
produced the exact 128-byte B plane and 32-byte scale plane in modeled
HBM. The masked scale write preserved the untouched upper 32 bytes of
its physical beat. Each selected stock CTA (slots 0 and 2) received 160
checked bytes in local memory and executed one checked load after its
own wake. The original group result and native retirement preceded
scratch release. The test did not read back every local-memory byte
or execute tensor arithmetic.

The [AF4S MX transport error comparison](docs/project/evidence/b2-wave-16/w16-dxa-af4s-mx-transport-errors.json) passed
**19,229** checks when the final modeled MX write failed and
**18,978** when the read before that write failed. The second
case never issued an MX write. Both returned the same preparation error,
retained the scratch lease, and started no stock work. The existing
positive case still passed **50,936** checks. No production RTL changed.

The [owned AF4S scratch reclaim path](docs/project/evidence/b2-wave-16/w16-dxa-af4s-stock-pair-b-reclaim.json) passed **82,771**
checks on recovery and a newer stock job. After one matched modeled MX
write error, the trusted owner authorized four guarded cleanup writes.
For each of the four cleaned beats, the newer job's normal read-modify-write
traffic verified the reclaimed bytes and untouched neighboring bytes before
writing to that beat. It then executed both
checked stock loads. Separate runs denied an old command, denied reclaim
after an MX read error, and kept scratch locked after the second cleanup
write failed. The previous healthy stock load also passed.

The [optional AXI path to four guarded RS lanes](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-patrol-top.json)
passed **9,084** checks after mounting and **1,091**
with a rejected first format declaration. When mounted, an older
read waited for its beat's repair. A younger guard read completed
first, and an independent masked write completed, but the younger
read could not pass the older AXI response. A separate uncorrectable
read returned zero data and SLVERR without a rewrite. The rejected
format accepted no AXI transaction while all four lanes still refreshed.

The [four-lane RS span service](docs/project/evidence/b2-wave-16/w16-hbm3e-banked-guarded-rs-span-service.json) passed **5,691**
checks after mounting and **1,022** with a rejected first
format. The mounted test covered the last five beats below 4 GiB
without wrapping and a capped span that dispatched only two lanes.
A lane reported an uncorrectable error, but the group waited for a
peer's genuine repair write to finish. The rejected format accepted
no span or demand operation while all four lanes refreshed.

The [combined AXI and RS patrol path](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-top.json) passed **12,971**
checks while mounted and **1,314** when the first format
declaration was rejected. An older read waited for its beat's repair.
A younger guard read and a separate masked write completed while that
repair was owed, without letting the younger AXI response pass the older
one. Later, one new read address and four ordered read responses were
accepted while the completed span result stayed held. The rejected format
accepted neither AXI nor maintenance work; all four lanes still refreshed.

The [two-read AXI/RS span path](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-read-pair-top.json) passed **17,993**
checks while mounted and **1,509** when the first format
declaration was rejected. A younger distinct ID returned a real R beat
while two older PHY reads remained owed. With its final response held,
a real preferred contender could not replace it. A third distinct AR
waited for capacity, and a matching ID waited through the old accepted
RLAST even with a spare reader. An independent masked write completed while the older final PHY read
still owed. All four AR, six R and the B handshake paid while the already
completed span's result stayed held. The rejected
format accepted neither AXI nor maintenance work; all four lanes refreshed.

The [scalar and bulk AXI path](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-top.json) passed **14,317**
checks while mounted and **2,095** when the first format
declaration was rejected. On the final beat below 4 GiB, a real RS
repair had to finish before the scalar four-byte masked write and the
waiting bulk read. A high-alias scalar read returned local DECERR
while the true masked write was still owed. After write payment, a
full-beat bulk read and a separate lane-7 scalar read both completed
while the old scalar B stayed held. The high-alias write and wrong-lane
strobe were rejected, and a fresh bulk media read confirmed all 64
merged bytes. Before a rejected format, early scalar W did not fill
its private slot; all four modeled lanes still refreshed.

The [protected host upload](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-fill-top.json) passed **15,631**
checks while mounted and three separate cases for zero-strobe,
matched physical write error, and a rejected first format. An older
same-ID B could not pay a later arm. The actual full lower WRITE and
original accepted AXI B were separate prerequisites for the later
loan. An independent bulk read completed while the WRITE was owed,
and a real scalar audit read the filled word while B stayed held.
Five protected client writes were denied without lower work. A
real loan, matching release and later newer arm accepted in order;
an overlapping maintenance offer remained blocked. This covers
the host upload and explicit loan boundary, not stock execution.

The [protected upload to two stock tensor cores](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-host-tile.json) passed
**46,875** mounted checks. The original accepted host B and a real lower
WRITE were prerequisites for the loan; an older DCR flush blocked joint
acceptance until the real matching transport returned. Two genuine metadata
writes and two reads preceded the stock payload. A scalar audit and bulk peer
read completed while the first actual payload return was held. The exact
48-byte decode was checked across six bank writes for each stock consumer.
Each role executed WAIT and TXBAR, woke, and issued one checked architectural
load. The unchanged original result and both tagged drains led to retirement,
followed by a separate checked loan release. A first payload
read failure passed **24,602** checks without producing a useful
prefix or authorizing release; no rollback is implied. The rejected-first
format passed **1,530** checks without accepting a job or data while
all four modeled lanes refreshed.

The [packed slice-facing RS adapter](docs/project/evidence/b2-wave-16/w16-hbm3e-banked-guarded-rs-p2-backing-top.json) passed
**11,426** mounted checks. Two slices accepted the same local ID
independently. A peer completed while an older actual repair held the
last legal 64-byte beat below 4 GiB; the corresponding masked write
waited, then read and updated the repaired word. Exact upper and lower
readbacks confirmed the merged and unchanged bytes. Five locally invalid
records returned their original address and ID, with zero data and
error/poison and no lower operation. A zero-mask write was a genuine
logical no-op. A separate uncorrectable word and a matched modeled
transport error both returned error/poison without a rewrite.
The rejected-first format passed **1,254** checks with no
accepted records or data operations and real refresh on all four lanes.
This opt-in path shares packed record types with P2, not the legacy
fill-only response path or a physical-memory qualification.

The [clean L2 read through guarded memory](docs/project/evidence/b2-wave-16/w16-l2-p2-guarded-clean-fill-top.json) passed
**5,123** mounted checks. A real frozen cache miss waited for its
original physical read return while the separate typed peer completed.
The matching result fed one genuine cache-bank fill and its acknowledgment.
The original DATA_E reply stayed held. The same address under a different
transaction ID then read the actual cached bank and returned DATA_S
without another backing read. A second genuine modeled memory read failed
and produced the original poisoned cache result without a fill.
Three unsupported addresses returned tagged local errors without touching
the cache or memory. The rejected-first format passed **1,131**
checks with no application traffic and refresh on all four lanes. The
scope is the aligned lower 64-byte sector and one read-only requester.
It does not change legacy writeback, default routing, or physical gates.

The [posted-write owner on guarded memory](docs/project/evidence/b2-wave-16/w16-l2-p2-guarded-posted-write-owner-top.json) passed
**4,823** mounted checks. The original depth-two FIFO accepted
four writes and dequeued three into the new owner; dequeue did not mean
memory committed them. A separate read completed while the first write
owed a real return. The first write's held audit blocked the second
dequeue; only its actual acceptance allowed the real full-FIFO pop and
push. Two matching writes committed in the model. The third got its own
true write error and held failed audit, leaving the fourth record in the
old FIFO. The separate typed-producer case passed **2,392**
checks for real partial read-modify-write, a matched zero-mask no-op
without physical data work, and a local address rejection. The
rejected-first format passed **1,252** checks: the old FIFO
could fill, but the new owner accepted nothing, no data went to memory,
and all four modeled lanes refreshed. This does not qualify dirty-cache
coherence, legacy mixed routing or physical HBM.

The [joint clean-read and posted-write path](docs/project/evidence/b2-wave-16/w16-l2-p2-clean-read-posted-write-top.json)
passed **5,412** mounted checks. A low-window write remained
owed while a lower-sector read in the disjoint high window used the same
local ID and completed an actual frozen cache fill. A later read with a new
ID hit that cache without a second backing READ. After the real write
return, its held audit did not block a second high-window lower-sector
cache miss. The separate write-error case passed **5,684**
checks: the actual matching modeled error parked only the writer. Cold
and warm cache reads finished during the held failed audit, and another
cache miss paid after the audit while a new posted write was denied.
The rejected-first format passed **1,129** checks with no new
owner, no physical data operation, and refresh on all four modeled lanes.
The result covers the selected disjoint stripes and independent
endpoints, not writable cache aliases, legacy mixed routing, or hardware.

The [protected raw Snappy path](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-host-snappy-tile.json) passed
**49,379** mounted checks. An accepted host write and its original
B preceded a genuine joint stock bind. The original two metadata writes
and two reads led to five actual clean payload reads. The same stock
decoder produced 48 bytes from 30 raw Snappy bytes; each stock role
performed its own WAIT, TXBAR, wake, checked load, and owner drain.
The accepted original result and both drains allowed real group retirement,
followed by a separate checked source release. The clean-media malformed case passed **34,431**
checks. After 28 input bytes, the final matching physical read was held
while no useful bytes, DMA commit or wake were offered; consuming all
30 produced the original DISTANCE diagnostic and two stock drains,
without permitting release. The past host write was not undone.
The rejected-first format passed **1,530** checks with no
accepted job, loan or physical data and refresh on all four modeled
lanes. This is an opt-in one-beat source and raw Snappy, not a default
route, a new decoder, framed Snappy, or physical memory qualification.

The [protected two-beat host upload](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-fill-burst-top.json) passed
**6,254** mounted checks. An older same-ID AXI B did not pay a
newly armed upload. The two selected full writes earned separate real
modeled returns. An independent read and a local scalar write rejection
settled while the first selected write still owed its return. Both new
beats were read back while the selected true AXI B was held. Only after
accepting that B could the consumer take the loan. A separate checked
release allowed a strictly newer arm.

The upper zero-strobe case passed **2,366** checks: its original
OKAY B did not award a second write credit. The upper media-error case
passed **3,286** checks: the genuine failed upper write yielded
the original SLVERR B. Each retained the genuinely paid 64-byte lower
prefix without lending the allocation or rolling back the lower write.
The rejected-first format passed **915** checks with no
accepted host demand, and actual refresh on all four modeled lanes.
This checkpoint covers the opt-in protected upload and external loan,
not stock decoding, arbitrary bursts or physical memory.

The [protected cross-beat raw Snappy path](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-host-burst-snappy-tile.json) passed
**71,136** mounted checks. Two distinct protected host writes and
the original accepted B preceded the actual stock handoff. The existing
decoder read 70 compressed bytes from two real modeled memory beats in
ten smaller slices, decoded 72 bytes, and committed 72 bytes to each
selected stock consumer. Two actual stock loads checked distinct words,
including the final word derived from the upper source beat. Both stock
owners drained; true group retirement preceded a separate checked release.

The matched upper-read media-error case passed **44,770** checks.
The first upper physical READ remained owed after five clean lower slices.
When that error paid, 37 bytes had decoded but only 32 bytes per selected
consumer had actually committed; track these as different counts. Both
original members reported the same typed memory error and drained, without
success-path stock loads, retirement, or source release. Earlier writes
remained part of the actual history; no rollback is claimed. The
rejected-first case passed **1,708** checks with no demand
acceptance and actual refresh on all four modeled lanes. This is an
opt-in modeled raw Snappy frame crossing two physical source beats,
not one native read crossing a beat or full stock-memory readback.

The [two-resident protected host upload](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-fill-pair-top.json) passed
**16,285 checks across 557 modeled cycles**. One real serial AXI writer
kept its first accepted AW through its original B acceptance while a peer
offered a later AW with the same numeric ID. Each slot paid its own two
final guard WRITE credits, not intermediate filter events. One source
remained loaned while its peer completed and took a separate checked
release. Four genuine modeled readbacks also checked the backing data.
In this mounted case, accepted local scalar errors did not reach the media
guard, and repeated samples of a single offered overlapping span showed
it was not accepted.

The matched upper-B physical WRITE media error passed **14,172 checks
across 487 modeled cycles**. Three of four physical WRITE attempts paid
cleanly. B returned its original AXI error, kept exactly the acknowledged
lower 64-byte prefix without granting a loan, and stayed parked while
the independent accepted A loan completed its checked release. Four
modeled readbacks checked prior data, including the unchanged B upper
beat. This does not establish general rollback. The cold case passed
**1,823 checks across 64 modeled cycles**: the first wrong-format
declaration itself was accepted, no host data or lease edge was accepted,
and all four modeled lanes refreshed. This opt-in path does not claim
concurrent AW acceptance, stock execution, default integration, or
physical HBM qualification.

The [selected resident-source path](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-resident-snappy-tile.json) passed **217,659**
checks across three modeled runs. In the **155,641**-check mounted
run, one serial AXI writer prepared A and B before the existing stock pair
selected B, then A. Two increasing stock group epochs remained distinct
from the decreasing source lease epochs. Each job read ten guarded slices
from two source beats, decoded 72 bytes, and committed all 72 bytes to
each of its two selected consumers. Four real architectural loads checked
distinct words across the two jobs, not full memory readback. Each job
drained and retired before the matching checked source release. A was
submitted after B's scope cleared; its actual loan then waited behind
an older I/D/DCR exchange.

In the **59,729**-check upper-B media-error run, five lower
reads paid cleanly before the accepted typed error from the matching first
upper physical READ. The decoder reached 37 bytes, but only 32 bytes per
selected consumer actually committed. Both members reported failure and
drained. B's already acknowledged 128-byte upload remained paid. Its
stock route parked without retirement or source release. A stayed prepared
and no alternate A stock job was attempted in this failure case. The cold
run passed **2,289** checks: it accepted the wrong first declaration
as a declaration, not an open mount, accepted no data or stock demand, and
refreshed all four modeled lanes. Separately, the selector unit passed 232
checks over ten boundary cases; those are not mounted stock checks.

The [protected source reuse path](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-resident-buffered-snappy-tile.json) passed **319,648**
checks across four modeled cases. In the **126,848**-check clean
case, both original source uploads preceded the two sequential stock
jobs. The twenty original payload reads still returned. Sixteen were
served from earlier clean snapshots, so the modeled payload path issued
four physical READs instead of twenty in the previous unbuffered fixture.
The four metadata reads remained physical and unchanged. Each selected
consumer received all 72 useful bytes per job. Actual architectural loads,
member drains, group retirement and checked source releases remained in
the trace. This is a transaction count for this tested scope, not measured
throughput or a new media observation for each hit.

In the **136,660**-check corrected case, the first B lower
physical READ returned a modeled RS1 codeword with one bit flipped
in one symbol; resident backing stayed clean. The original typed corrected result
passed through without filling the buffer. The
next original lower demand incurred a distinct real READ, held for
eight modeled cycles. Only its clean return filled that line. The two
groups consumed the same useful bytes and released as in the clean case.

In the **53,619**-check upper-B error case, four of the six
logical B returns were earlier lower-line hits. One genuine clean lower
READ and one genuine matching upper READ media error paid. The decoder
reached 37 bytes, but exactly 32 bytes per selected consumer committed.
B stayed parked without successful retirement or release, and A remained
prepared without a new stock submission. The cold case passed
**2,521** checks: the wrong first declaration was accepted as
a declaration, no data or stock demand was accepted, and all four modeled
lanes refreshed. Separately, the buffer unit passed 327 interface checks;
it is not part of the mounted result.

The [mixed-profile host ingress](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-mixed-top.json) passed **25,582**
checks across two modeled cases. In the **23,850**-check mounted
case, a younger scalar read returned while two original bulk reads held
three already accepted physical-model CAS operations. A held scalar
result stayed unchanged through eight samples with a real bulk result
eligible. A scalar request with the same full ID as the earlier bulk
request could not take until after the bulk final response was accepted.

The original scalar B remained held while a subsequent bulk AW/W was
blocked over 65 observations. The scalar readback still returned, and
the following bulk AW took only after actual B retirement. The modeled
backing observed 11 READs and three WRITEs, including physical-model
readbacks confirming untouched bytes following the masked scalar write.
Three locally rejected read beats and one locally rejected write result
did not reach the backing. The **1,732**-check cold case
accepted only the wrong first format declaration, not host work, and
observed one refresh on each modeled lane. Dispatcher unit tests,
including the two directed invalid-head boundaries, are separate.

The [bounded two-write host path](docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-mixed-write-pair-top.json) passed
**25,240** checks across two modeled cases. In the
**23,508**-check mounted case, one real bulk AW and one real
scalar AW with distinct full IDs were live together. The second bulk W
stayed with the older AW for eight forced wait samples, despite genuine
scalar W readiness, and through the observed first bulk WRITE return
sample. The older bulk W paid before the scalar W.

The younger scalar masked write reached its matching modeled memory
completion and offered its original B while the earlier bulk WRITE on
another modeled lane was still owed. A scalar readback paid under that
held B and older WRITE debt. Returning the bulk WRITE made both original
Bs eligible; the held scalar B stayed selected for eight samples and was
accepted first. A new scalar AW with the same full ID as the live bulk B
was refused through that B's acceptance edge, then took on a later edge.
The modeled backing saw 11 READs and three WRITEs. Actual readbacks
verified both bulk beats and all untouched bytes of the masked scalar
beat. The **1,732**-check wrong-first declaration admitted no
demand while all four modeled lanes refreshed. Separately, the writer
unit had three invocations; its malformed private-head checks did not
contribute mounted evidence.

The [mixed protected-stock ingress](docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-resident-mixed-buffered-snappy-tile.json) passed
**346,447** checks across four modeled cases. In each
mounted run, a true scalar masked write to the protected B upload
window returned its original local error with the same numeric ID as
the fill. It issued no downstream media write and earned no bulk
upload credit.

After both genuine original bulk WRITEs for B returned, a separate
scalar read used the other profile while the original bulk B stayed
held. The one matching modeled READ returned the expected eight bytes,
in their original lane, and the scalar R paid before the old bulk B.
B was still not prepared at that edge. It became eligible only after
its own original bulk B was accepted. In the **140,573**-check
clean case, real stock groups B and A then completed sequentially,
with four architectural load probes, checked drains and source
releases.

The **60,831**-check error case injected a matching error
into the later original c6 upper-B READ, distinct from the earlier
successful scalar audit of the same upper beat. The decoder reached
37 bytes; exactly 32 per selected consumer committed. B did not
retire normally or release, and A remained prepared but unlaunched.
The **142,348**-check corrected-first case preserved the
typed first c6 correction. A distinct second original READ returned
clean during B; B then A completed normally. The
**2,695**-check cold case accepted the wrong first declaration,
refused the tested data and stock offers, and observed one refresh
on each modeled lane.

The [bounded frame reader](docs/project/evidence/b2-wave-16/w16-dxa-v2-guarded-frame-pair-reader-mounted-rs.json) passed
**3,401** checks across six mounted model cases.
The normal 70-byte command accepted two distinct READs on the same
foreground client. Both modeled physical requests were outstanding
before either paid. The upper return arrived first, but the reader
waited for the earlier beat and delivered 40 lower bytes, then 30
upper bytes, with correct lane positions and zero unrequested bytes.

A matching modeled upper media error still allowed the 40-byte lower
prefix, without a success LAST. A matching modeled lower media error
delivered zero bytes and the truly outstanding upper request still
drained. The media test drove each matched model error flag, not a
claim about uncorrectable RS corruption. In the corrected case,
one perturbed bit in the returned upper codeword yielded the correct
data with a usable LAST and explicit correction status. An accepted
bad span produced no memory work. When the trusted scope fault input
was asserted late, an already-offered LAST remained stable
and was accepted unchanged, while the complete request's terminal receipt
reported TRANSPORT and the 70 bytes already delivered. The receipt,
not the previously offered LAST alone, reports overall success.
Separately, all **340** isolated unit checks passed.

The [protected upload readback](docs/project/evidence/b2-wave-16/w16-hbm3e-audited-fill-pair.json) passed
**113,311** native checks over five mounted model runs.
For each admitted audit, both original WRITE payments and acceptance
of the original public bulk B came first. The separate guarded client
then paid two dedicated c4 READs. With the original bind offered and the consumer ready,
a held audit result could not make a source available. In the clean run,
accepting the results allowed the original loans and checked releases;
A completed its readback while B still owed a lower physical-model WRITE.

A clean but different stored upper B word, encoded independently by the
memory fixture, and an actual modeled upper B audit READ error both left a
64-byte audit match prefix and no B loan or release. A separately injected
original upper WRITE error prevented B audit admission altogether. A still
completed its own audit and release in those failure cases. The first
unsupported format declaration handshook as a declaration, but did not
open memory. The held tested requests were refused and each modeled lane
refreshed once. Separately, **567**
isolated boundary checks passed. These are optional modeled upload and loan
results, not stock execution, default-route qualification, or physical memory evidence.

The [audited stock upload](docs/project/evidence/b2-wave-16/w16-dxa-audited-stock-upload.json) passed **338,517** checks across
four mounted model runs. In the normal and later-stock-error cases, the
same B stock offer stayed unaccepted while the original bulk B was held,
through both dedicated c7 READ payments, and during eight observations
when the typed report remained unaccepted with READY low. The first stock reservation came
after that report accepted, not merely after the original write response.

In the clean run, B and A each borrowed and released its own source,
decoded 72 bytes, and completed normal stock execution and retirement.
A separately encoded clean but wrong upper B readback gave a 64-byte
audit match prefix and no B loan. A executed and released independently;
the later exact B request was held refused. In the distinct later c6
error run, B had already passed both c7 reads. The later modeled stock
read failed, after 37 transient decoded bytes and 32 committed bytes at
each selected destination. Both failure roles drained, but neither a
normal group retirement nor a source release took place. A was not
consumed. In the cold run, the unsupported declaration handshook without
opening the path, no tested demand was accepted, and each lane refreshed
once. This is an optional modeled stock integration, not a default-path
or physical HBM result.

The [two-slice P2 response owner](docs/project/evidence/b2-wave-16/w16-hbm3e-p2-response-owner.json) passed **3,702** asserted
checks in four standalone modes. A true accepted request records which slice
owns it and whether it is a read or write. Matching read results feed only the
fill output; modeled write results use a separate held receipt. The tests
covered equal numeric IDs across independent slices, later reuse at different
addresses, held results, typed no-op and error outcomes, and early or malformed
replies that cannot spend the original debt while the healthy peer continues.

A fresh generic Yosys map found 25 ports and 9,008 generic cells including
2,316 flip-flops. Its mapped register cones were disjoint across slices:
1,158 flip-flops each with no opposite-slice input dependence. These results
qualify the optional isolated owner only, not a connection to the actual
coherent SoC or physical memory, a mapped equivalence proof, or hardware
performance.

The [paired second source windows](docs/project/evidence/b2-wave-16/w16-dxa-cold-second-source-windows.json) paid two READ-only stock installs on the original reader slots before the second import took. Actual source reads delivered the exact input bytes. Both separate stock disables paid after the healthy modeled P245 retirement and empty witness. The existing later result media error still withheld retirement and source closure. The 64-byte first-only output and the explicit 200-byte pair stayed byte-identical. No third generation, additional host result, or physical memory qualification was established. See [the exact replay and scope](docs/project/dxa-cold-second-source-windows.md).

The [paid second tensor-memory retirement](docs/project/evidence/b2-wave-16/w16-dxa-cold-second-tmem-lease-retire.json) fenced one exact lease after the separate second host result paid. The modeled stock allocator paid a distinct DEALLOC and then an independent empty QUERY; the lower and public receipts paid separately. The retired-row replay raised an upper fault but the same owned stock cleanup paid, without a clean frame or reuse witness. The existing 64-byte first-only output and explicit 200-byte pair stayed byte-identical. No third setup, new host packet, new native data access, hardware approval, or zeroization was established. See [the exact replay and scope](docs/project/dxa-cold-second-tmem-lease-retire.md).

The [second paid host result](docs/project/evidence/b2-wave-16/w16-dxa-cold-second-paid-host-result.json) paid one distinct modeled endpoint after the actual read-only and WRITE-only revokes and the successful typed close. The explicit `--framed-results` mode emitted the first and second 64-byte results in one 200-byte envelope; ordinary binary output still held only the first 64 bytes. An already offered packet under late fault drained without a clean envelope. Failed predecessors and a stale host tag could not pay a new packet. This added no native data operation or second lease retirement. See [the exact file ABI and replay](docs/project/dxa-cold-second-paid-host-result.md).

The [second guarded WRITE-window retirement](docs/project/evidence/b2-wave-16/w16-dxa-cold-second-guarded-result-write-close.json) paid the exact modeled stock WRITE-only revoke after the second verified result and its separate read-only revoke. The booked fault paid the same native cleanup as a typed protocol diagnostic, not success. The close added no data-plane work or host packet; the second allocation remained live and successful stdout still held only the first 64 bytes. See [the exact replay guide](docs/project/dxa-cold-second-guarded-result-write-close.md).

The [second guarded result verification](docs/project/evidence/b2-wave-16/w16-dxa-cold-second-guarded-result-verify.json) paid one modeled read of beat 13 at 0x340 after the exact P241 write and a distinct read-only native permission install. It verified 64 internal bytes against independent signed I32 and all 576 returned physical bits, then paid a read-only revoke. A separate actual modeled read error paid native status 5, verified no bytes, and paid the same scoped revoke. The successful binary still emitted only the original 64-byte packet. This does not revoke the distinct second write grant or deliver a second host result. See [the exact replay guide](docs/project/dxa-cold-second-guarded-result-verify.md).

The [second guarded result WRITE](docs/project/evidence/b2-wave-16/w16-dxa-cold-second-guarded-result-write.json) committed one modeled beat at byte address 0x340 after the exact P240 write-only grant. All 576 physical write bits matched a reference built from the independent signed I32 result. The separate modeled media error paid native status 5 without committing; two accepted scoped protocol probes drained without promoting their outcomes to success. Only the original 64-byte packet remained on stdout. This adds no second HBM readback, host result or revoke. See [the exact replay guide](docs/project/dxa-cold-second-guarded-result-write.md).

The [second guarded destination authorization](docs/project/evidence/b2-wave-16/w16-dxa-cold-second-result-auth.json) paid one exact modeled stock configuration after the distinct P239 result-row load and the original destination's verified retirement. It installed only the second write permission for [0x340, 0x380); its data path remained disconnected. The canceled compute, retired-tag and bad-CRC cases installed nothing. The result remained in the model, and stdout still contained only the original 64-byte result. See [the replay and scope guide](docs/project/dxa-cold-second-result-auth.md).

The [second stock result-row readback](docs/project/evidence/b2-wave-16/w16-dxa-cold-second-result-readback.json) paid one actual modeled stock load after P238's paid store. Its 64 bytes matched the prior stock-store data and independent arithmetic for all 16 signed I32 values. The explicit pre-native abort, retired tag and CRC rejection did not reach the second result-row load. Only the original 64-byte result was emitted to stdout. This did not add a second result destination, HBM transfer or host packet. See [the exact replay guide](docs/project/dxa-cold-second-result-readback.md).

The [second stock result writeback](docs/project/evidence/b2-wave-16/w16-dxa-cold-second-result-writeback.json) paid a stock store acknowledgement and all eight origin-qualified bank bits for the 64-byte second result. All 16 signed I32 values matched independent arithmetic. The exact pre-native abort paid once without a new compute or store; the only successful stdout payload remains the original first result. No second-result HBM transfer or second host output was tested. See [the exact replay guide](docs/project/dxa-cold-second-result-writeback.md).

The [second native compute](docs/project/evidence/b2-wave-16/w16-dxa-cold-second-native-compute.json) matched independent arithmetic for all 16 signed I32 values. An exact explicit abort paid one held local cancellation before native execution, with zero new native compute work. Earlier stock readback still paid. The only successful host output is the unchanged first 64-byte result. See [the exact replay guide](docs/project/dxa-cold-second-native-compute.md).

The [second import's stock readback](docs/project/evidence/b2-wave-16/w16-dxa-cold-second-import-readback.json) paid two actual stock LD terminals after the separate second import. All 128 observed bytes matched independent gzip decompression. The alias and CRC failures authorized no second-import stock LDs. The named source is [`56f1636`](https://github.com/baabi-boo/AI-GPU/commit/56f1636d1c7e49bd6cd5c402b972b4181729da72); the 64-byte host result still belongs to the first job. This does not execute a second compute or qualify physical hardware. See [the replay guide](docs/project/dxa-second-import-stock-readback.md).

The [second guarded import](docs/project/evidence/b2-wave-16/w16-dxa-cold-second-import.json) pays after the second stock lease, for a different decoded image and fresh store identity. Both matching stock store ACKs and all 16 modeled bank commit bits qualify. The second lease remains live; this proof does not admit a second compute or second host result. See [the replay guide](docs/project/dxa-cold-second-import.md).

The [origin-qualified guarded import](docs/project/evidence/b2-wave-16/w16-dxa-stock-origin-qualified-import.json) requires the actual stock writer tag in addition to the existing paid ACK, address and data. That earlier opt-in mounted proof preserved the first job and the second lease without admitting a second import. See [the replay guide](docs/project/dxa-stock-origin-qualified-import.md).

The optional [stock store origin proof](docs/project/evidence/b2-wave-16/w16-tmem-stock-store-origin.json) matched both real stock store tags to 16 bank commits and checked stock load readback. The stores used the same warp, addresses and data, with different tags. That proof did not authorize a mounted import. See [the replay guide](docs/project/tmem-stock-store-origin.md).

The [passive full-write origin witness](docs/project/evidence/b2-wave-16/w16-tmem-full-write-origin.json) follows accepted nonzero-mask lanes through the real stock serializer, crossbar and ECC SRAM without affecting writes. The test fixture supplies the writer identity; it is not an importer credential. See [the replay guide](docs/project/tmem-full-write-origin.md).

The [second stock tensor-memory lease](docs/project/evidence/b2-wave-16/w16-dxa-cold-second-stock-lease.json) admits one distinct prepare cookie after the second boot proof is paid. The real stock ALLOC and QUERY completed before the lease was confirmed; that proof did not admit a second import, compute, or result. See [the replay guide](docs/project/dxa-cold-second-stock-lease.md).

The [paid source boot rearm](docs/project/evidence/b2-wave-16/w16-dxa-cold-paid-boot-rearm.json) authorized a second readback-verified image only after the first job's source-close receipt paid. That proof did not admit a second job. See [the replay guide](docs/project/dxa-cold-paid-boot-rearm.md).

The [two-image guarded boot wrapper](docs/project/evidence/b2-wave-16/w16-hbm3e-guarded-second-boot-image.json) verifies a new image after an exact retirement and lower-idle witness. It never recycles the first tag bank for the second image. See [the replay guide](docs/project/hbm3e-guarded-second-boot-image.md).

The [paid cold-source retirement](docs/project/evidence/b2-wave-16/w16-dxa-cold-paid-source-retirement.json) follows the original stock lease close. All three modeled codec cases paid the separate logical retirement. See [the replay guide](docs/project/dxa-cold-paid-source-retirement.md).

The [paid cold-job lease close](docs/project/evidence/b2-wave-16/w16-dxa-cold-paid-result-lease-retire.json) ties the original completed result to a separate stock tensor-memory release. All three modeled codec cases retained their original payload and paid a close. See [the replay guide](docs/project/dxa-cold-paid-result-lease-retire.md).

The [paid tensor-memory close owner](docs/project/evidence/b2-wave-16/w16-dxa-paid-tmem-lease-close.json) lets a caller release and reopen the fixed stock allocation after deallocation and a separate empty query. This is allocator-level scope, not a second cold tile job. See [the replay guide](docs/project/dxa-paid-tmem-lease-close.md).

The [reusable guarded record service](docs/project/evidence/b2-wave-16/w16-dxa-guarded-record-reuse.json) reads gzip, raw LZ4 and raw Snappy records in one coordinated reset. It rejects an old lower read tag instead of spending newer read debt. See [the replay guide](docs/project/dxa-guarded-record-reuse.md).

The [selectable cold codec profile](docs/project/evidence/b2-wave-16/w16-dxa-selectable-cold-codec-record.json) uses one optional model build to request gzip, raw LZ4, or raw Snappy. All three returned the expected 16 values in separate runs; malformed inputs returned no payload. See [the replay guide](docs/project/dxa-selectable-cold-codec-record.md).

The [checked raw input profiles](docs/project/evidence/b2-wave-16/w16-dxa-checked-raw-cold-records.json) run LZ4 or Snappy through the guarded source, stock tensor memory and result delivery. Both valid inputs returned all 16 expected values. Changed and truncated blocks returned no payload. See [the replay guide](docs/project/dxa-checked-raw-cold-records.md).

The [optional destination selector](docs/project/evidence/b2-wave-16/w16-dxa-cold-destination-slots.json) books either of two fixed guarded output slots. Both modeled PHY lanes returned the same independently checked result, with no traffic to the unselected slot. A failed lane-1 destination write returned no bytes. See [the replay guide](docs/project/dxa-cold-destination-slots.md).

The [optional paid-result port](docs/project/evidence/b2-wave-16/w16-dxa-cold-paid-result.json) lets a file caller receive the actual guarded tile result after verification and the stock write close. Sixteen signed 32-bit values matched an independent calculation. Neither a bad CRC nor a failed output write emitted payload bytes. See [the replay guide](docs/project/dxa-cold-paid-result.md).

The [modeled output WRITE fault](docs/project/evidence/b2-wave-16/w16-dxa-cold-output-write-error.json) pays the held failure from the stock tile, then closes the write grant without starting verification. The failed destination word is not committed. See [the replay guide](docs/project/dxa-cold-output-write-error.md).

The [file-fed K-pair simulator](docs/project/evidence/b2-wave-16/w16-dxa-cold-kpair-host-sim.json) runs the optional guarded tile from an ordinary gzip file and empty modeled media. The valid file paid all seven host receipts, verified 64 result bytes and closed the write grant. A CRC trailer fault stopped before compute or output. See [the replay guide](docs/project/dxa-cold-kpair-host-sim.md).

The [optional guarded cold tile](docs/project/evidence/b2-wave-16/w16-dxa-guarded-cold-product-tile.json) composes source upload, stock TMEM, export and verified close behind the product interface, without exposing the raw guard or allocation authority. See [the replay guide](docs/project/dxa-guarded-cold-product-tile.md).

The [guarded cold source upload](docs/project/evidence/b2-wave-16/w16-dxa-guarded-cold-source-upload.json) uses real accepted source writes and verification reads through a fifth client of the modeled memory controller. The original import waits for the paid boot report and settled mount. See [the replay guide](docs/project/dxa-guarded-cold-source-upload.md).

The [stock TMEM lease](docs/project/evidence/b2-wave-16/w16-dxa-stock-tmem-lease.json) gates the guarded export service on an actual ALLOC, a separate exact QUERY and a paid setup report. The mounted service no longer infers allocation from a testbench hierarchy probe. See [the replay guide](docs/project/dxa-stock-tmem-lease.md).

The [reusable guarded export service](docs/project/evidence/b2-wave-16/w16-dxa-guarded-export-service.json) now owns the original export, readback and window-close wiring inside production RTL. Its optional mounted replay also checked the early write-media opt-out. See [the replay guide and scope](docs/project/dxa-guarded-export-service.md).

The [paid write-media close](docs/project/evidence/b2-wave-16/w16-dxa-paid-write-media-close.json) retires the original write window after acceptance of a matching early media failure, without issuing readback or turning failure into success. See [the replay guide and scope](docs/project/dxa-paid-write-media-close.md).

The [verified read-error close](docs/project/evidence/b2-wave-16/w16-dxa-verified-read-error-close.json) can also retire the earlier write window after acceptance of an identity-matched readback error, without changing the failed report. See [the replay guide and scope](docs/project/dxa-verified-read-error-close.md).

The [verified write-window close](docs/project/evidence/b2-wave-16/w16-dxa-verified-write-close.json) preserves the earlier write grant through the accepted matching verification report and then pays the separate stock write-window revoke. See [the replay guide and scope](docs/project/dxa-verified-write-close.md).

The [opt-in readback close-out](docs/project/evidence/b2-wave-16/w16-dxa-readback-revoke.json) pays the actual HBM read-window revoke response before reporting verification. The earlier install and read evidence stay intact. See [the replay guide and limits](docs/project/dxa-readback-revoke.md).

The [mapped TMEM retirement repair](docs/project/evidence/b2-wave-16/w16-dxa-tmem-paid-route.json) preserves acceptance of a valid paid import identity in generic synthesis. The protected result export and verification cases repeat on the repaired RTL. See [the replay guide](docs/project/dxa-tmem-paid-route.md).

The [connected handoff and POST writer](docs/project/evidence/b2-wave-16/w16-dxa-handoff-post-transport.json) blocks warm admission until the original cold write handoff is paid. The connected directed and mapped cuts preserve the booked response owner. See [the replay guide and limits](docs/project/dxa-handoff-post-transport.md).

The [initial scoped writer claim](docs/project/evidence/b2-wave-16/w16-dxa-scoped-writer-route-claim.json) uses the paid retained activation, exact prior retirement and the idle original writer. The mounted check withheld authority for eight samples, then accepted one route claim. See [the replay guide](docs/project/dxa-scoped-writer-route-claim.md).

The [mapped handoff and ingress repairs](docs/project/evidence/b2-wave-16/w16-dxa-mapped-ingress-chain.json) restore two independent paths: the paid cold-to-warm writer switch and the checked descriptor fetch. See [the replay guide and proof limits](docs/project/dxa-mapped-ingress-chain.md).

The [shared POST writer](docs/project/evidence/b2-wave-16/w16-dxa-shared-post-writer.json) selects return readiness from the booked lane. Its directed mounted case held the original scoped response despite eager wrong-lane readiness. Separate mapped checks prove that both writer entry points can pay a known AXI-Lite response. See [the replay guide and limits](docs/project/dxa-shared-post-writer.md).

The [public dispatch observation](docs/project/evidence/b2-wave-16/w16-dxa-dispatch-observation.json) distinguishes a genuine held dispatch from acceptance. With test-only backpressure, the mounted case held an original offer for eight edges and accepted it once. See [the directed tests and replay guide](docs/project/dxa-dispatch-observation.md).

The [public retirement observation](docs/project/evidence/b2-wave-16/w16-dxa-retire-observation.json) distinguishes a real stock retirement from a paid original result that cannot release its slot. See [the directed tests and replay guide](docs/project/dxa-retire-observation.md).

The [public stage observation](docs/project/evidence/b2-wave-16/w16-dxa-stage-observation.json) distinguishes a genuine held offer from a stage acceptance. The optional mounted test held an exact stage with READY low, then resumed one genuine transfer. See [the observation and replay guide](docs/project/dxa-stage-observation.md).

The [checked ledger witnesses](docs/project/evidence/b2-wave-16/w16-dxa-checked-ledger-witness.json) supply the real scoped POST gate and retained host lookup. The optional model withheld a POST with both stock stages paid but the second ledger receipt absent. See [the witness and replay guide](docs/project/dxa-checked-ledger-witness.md).

The [writer debt-lane controller](docs/project/evidence/b2-wave-16/w16-dxa-post-writer-debt-lane.json) routes the held response to the requester that actually booked it. A new prospective warm selection did not steal the old scoped response in the mounted model. See [the acceptance and replay guide](docs/project/dxa-post-writer-debt-lane.md).

The [tracked scoped AXI-Lite writer](docs/project/evidence/b2-wave-16/w16-dxa-tracked-axil-writer.json) now uses the same registered split-write implementation for bounded POST and the original fixed transport. Both the mounted proof and the separate real cold simulator passed. See [the writer and compatibility guide](docs/project/dxa-tracked-axil-writer.md).

The [tracked shared POST controller](docs/project/evidence/b2-wave-16/w16-dxa-tracked-post-owner.json) now supplies the bounded and reusable owners through one RTL state-machine implementation. The optional configured proof matched all 18 prior mounted outcomes. See [the replay and compatibility guide](docs/project/dxa-tracked-post-owner.md).

The [rearmed scoped POST](docs/project/evidence/b2-wave-16/w16-dxa-rearmed-scoped-post.json) reused the existing modeled writer and owner for the fifth pair, then actually retired 576 and 640 in the healthy run. See [the verified scope and failure case](docs/project/dxa-rearmed-scoped-post.md).

The [settled generation drain fence](docs/project/evidence/b2-wave-16/w16-dxa-fifth-generation-fence.json) bounded a fifth modeled window against the real previous fourth retirements. Checked staging reached 576 and 640; stock qualification and retirement stayed at 512. See [the exact scope](docs/project/dxa-fifth-generation-fence.md).

The [reusable scoped C++ POST client](docs/project/evidence/b2-wave-16/w16-dxa-scoped-post-client.json) drove the fourth modeled POST after actual checked intake and observed the original host results and stock retirement separately. See [the client contract and proof](docs/project/dxa-scoped-post-client.md).

The [scoped fourth POST](docs/project/evidence/b2-wave-16/w16-dxa-scoped-fourth-post.json) used the same stock split writer to publish tail 512, then paid the actual original results and retired 448 and 512 in the healthy modeled run. See [the measured scope](docs/project/dxa-scoped-fourth-post.md).

The [reused protected warm lifecycle](docs/project/evidence/b2-wave-16/w16-dxa-reusable-warm-lifecycle.json) opened a fourth modeled metadata generation and staged 448 and 512 after real guarded writes and checked reads. The qualified and retired frontiers stayed at 384. See [the measured scope](docs/project/dxa-reusable-warm-lifecycle.md).

The [prospective generation allocator](docs/project/evidence/b2-wave-16/w16-dxa-generation-windows.json) mounted in front of the original protected rotate path and verified three contiguous, actually activated windows. It refused stale, gapped, aliased and over-capacity proposals without starting the lower transaction. See the [configuration and limits](docs/project/dxa-generation-windows.md).

The [typed third host client](docs/project/evidence/b2-wave-16/w16-dxa-typed-third-client.json) issued the modeled third POST and observed the genuine original completions and retirements at 320 and 384. It uses separate actual activation, checked stage, POST, host grant and retirement witnesses. See the [typed client guide](sw/runtime/include/experimental/DXA_THIRD_POST_CLIENT.md).

The [third-page stock POST proof](docs/project/evidence/b2-wave-16/w16-dxa-third-post.json) posted, dispatched and retired tickets 320 and 384 without another reset. A first-job completion-write error instead kept both slots owned and prevented ticket 384 from dispatching. See the [third POST guide](docs/project/third-protected-page-post.md).

The [repeat protected metadata proof](docs/project/evidence/b2-wave-16/w16-dxa-repeat-metadata.json) reopened a third modeled descriptor page without a reset and staged tickets 320 and 384. Qualification and retirement stayed at 256: the new jobs did not dispatch. A failed replacement write kept the page closed, and a separate failed metadata read denied new staging and retry. See the [repeat lifecycle guide](docs/project/repeat-protected-metadata.md).

The [generation drain ledger](docs/project/evidence/b2-wave-16/w16-dxa-generation-ledger.json) independently observed accepted stock work on the cold and warm pages. A genuine matched warm completion error did not earn a new clean seal. A control hid one real retirement only from the ledger: stock still reached ticket 256, but the ledger retained the prior seal at 128. See the [ledger guide](docs/project/generation-drain-ledger.md).

The [typed warm host client](docs/project/evidence/b2-wave-16/w16-dxa-warm-client.json) drove the actual optional modeled rollover and both replacement jobs through genuine accepted receipts. The client kept page activation, POST authorization, original completion, and each stock retirement separate. A reload error issued no new jobs; a completion write error preserved the original reported service without reusing the slot. See the [client guide](sw/runtime/include/experimental/DXA_WARM_CLIENT.md).

The [warm-page POST proof](docs/project/evidence/b2-wave-16/w16-dxa-warm-post.json) dispatched and retired both replacement jobs without another reset. The genuine HI write advanced the stock queue while B was held, but the original warm host retirement remained blocked until the typed POST receipt was accepted. A matched original completion B error left the first replacement slot owned and the younger job undispatched. See the [warm POST guide](docs/project/guarded-warm-post.md).

The [guarded metadata rollover proof](docs/project/evidence/b2-wave-16/w16-dxa-metadata-warm.json) replaced the 256-byte descriptor page without reset. It kept both old jobs and their held completion receipts live until they retired, paid a real read-window revoke, wrote four replacement codewords, and paid a separate read reinstall. Only acceptance of the held activation receipt admitted the two replacement descriptors. A matched failed third replacement write preserved the two paid writes without reopening the page. The new descriptors were staged, not submitted. See the [rollover guide](docs/project/guarded-metadata-rollover.md).

The [guarded DXA-to-INT8 proof](docs/project/evidence/b2-wave-16/w16-dxa-lmem64-tmem-i8.json) moved modeled stock CTA0 local-memory data into native tensor memory and ran the stock signed 4×4×8 array without a host operand copy. Two input cases matched all 16 independently scored I32 cells; the original slot B report was held for four cycles before acceptance. Rank-two input, an original completion-write error and an original source ECC failure performed no optional import or compute. See the [integration guide](docs/project/guarded-lmem-int8.md).

The [modeled SECDED proof](docs/project/evidence/b2-wave-16/w16-dxa-modeled-ecc.json) exercised the actual stock ECC result on paid payload reads. One altered bit was corrected and both selected CTAs returned unchanged bytes. Two altered bits in the same codeword lane were detected in two separate slot tests, with no lower PHY error flag and no final LSU readback. See the [modeled ECC guide](docs/project/guarded-simulator.md#exercise-modeled-secded-correction-and-detection).

The [modeled completion-error option](docs/project/evidence/b2-wave-16/w16-dxa-modeled-completion-error.json) returns a matched failed host write response while retaining the original inner CTA byte report. All four response positions were verified. Failure in A left both slots live; failure in B retained A's retirement. Neither case exposed final LSU readback. See the [simulator guide](docs/project/guarded-simulator.md#inject-one-modeled-host-completion-error).

The [one-shot modeled read-error option](docs/project/evidence/b2-wave-16/w16-dxa-modeled-read-error.json) reaches the stock fault path without changing the input bytes. A late slot A failure retained 80 acknowledged bytes per selected CTA while B completed. A still completed successfully in the separate case that failed B's first payload read. Both batches retained their original completion reports and exposed no final LSU readback. An armed but unused beat did not change the ordinary result. See the [simulator fault guide](docs/project/guarded-simulator.md#inject-one-modeled-payload-read-error).

The [wide guarded simulator profile](docs/project/evidence/b2-wave-16/w16-dxa-guarded-sim-wide.json) raises the opt-in result limit to 96 bytes per selected CTA while preserving the 36-byte default. In the actual stock model, CTA 0 and CTA 2 each returned all 96 plain bytes and 95 raw-Snappy decoded bytes across 16 accepted modeled LSU row replies in total. The default binary rejected the same wide inputs before model traffic; the wide binary still rejected a stock source-span violation. See the [wide simulator guide](docs/project/guarded-simulator.md#use-the-opt-in-wide-profile).

The [payload image builder](docs/project/evidence/b2-wave-16/w16-dxa-payload-image.json) assembles exact 384-byte simulator inputs from bounded, non-overlapping binary segments. The host tool builds without Verilator. The optional stock-model test read a padded plain image and a raw Snappy stream ending at the window boundary; both selected CTAs returned the expected bytes. See the [simulator guide](docs/project/guarded-simulator.md#assemble-payload-images).

The [image-to-column round trip](docs/project/evidence/b2-wave-16/w16-dxa-le128-im2col-tool.json) authors no-swizzle rank-five records and verifies the stock modeled tensor mapper.
It passed **295** CLI checks for padding, dilation, signed origins, batch selection, and a full-physical-image span rejection. Both selected CTAs returned the expected bytes.
See the [descriptor authoring guide](docs/project/guarded-le128-tool.md).

The [ordered affine round trip](docs/project/evidence/b2-wave-16/w16-dxa-le128-affine-tool.json) authors and runs plain records with up to five dimensions.
The suite passed **258** CLI checks, including real stock rank-three, rank-four, and rank-five readbacks and a full-shape source denial.
See the [descriptor authoring guide](docs/project/guarded-le128-tool.md).

The [two-dimensional affine round trip](docs/project/evidence/b2-wave-16/w16-dxa-le128-affine2-tool.json) creates plain rank-two records and checks the stock modeled reads.
The CLI suite passed **230** checks across both-selected-CTA readback, mixed ranks, a full-physical-shape span denial, and the rank-one-only compression limit.
See the [descriptor authoring guide](docs/project/guarded-le128-tool.md).

The [raw DEFLATE round trip](docs/project/evidence/b2-wave-16/w16-dxa-le128-deflate-tool.json) creates descriptors with `pack-deflate` and runs caller blocks through the stock modeled decoder.
Its **218** CLI checks covered fixed-Huffman and stored-block readbacks and separate rejection tests for malformed, truncated, zlib-wrapped, and out-of-window inputs.
See the [descriptor authoring guide](docs/project/guarded-le128-tool.md).

The [raw LZ4 round trip](docs/project/evidence/b2-wave-16/w16-dxa-le128-lz4-tool.json) creates descriptors with `pack-lz4` and uses the stock modeled decompressor on caller input.
Its **183** CLI checks covered exact readback, a real LZ4 format error with original `[32,0,32]` committed counts and no LSU readback, a wrong-codec result, and stock source-span rejection.
See the [descriptor authoring guide](docs/project/guarded-le128-tool.md).

The [LE128 command-line tool](docs/project/evidence/b2-wave-16/w16-dxa-le128-snappy-tool.json) now writes descriptors for raw Snappy blocks with `pack-snappy`.
An end-to-end proof passed **150** checks using descriptors emitted by the tool. The modeled stock path accepted valid inputs, retained the real partial report for a bad copy offset, and rejected an out-of-window source span.
See the [descriptor authoring guide](docs/project/guarded-le128-tool.md).

The [opt-in raw Snappy simulator proof](docs/project/evidence/b2-wave-16/w16-dxa-guarded-snappy.json) passed **408** checks in seven CLI processes.
Modeled CTA readback matched the caller blocks, including after a literal changed. The bad copy offset produced the original failed report with `[4,0,4]` committed counts and no LSU readback.
See the [simulator guide](docs/project/guarded-simulator.md).

The [host LE128 descriptor tool](docs/project/evidence/b2-wave-16/w16-dxa-le128-tool.json) creates and inspects canonical input files without building the simulator.
The real modeled path accepted records authored by the tool and returned the expected 12- and 36-byte results on both selected CTAs. It separately rejected a canonical record whose source span was one byte too long.
See the [descriptor authoring and inspection guide](docs/project/guarded-le128-tool.md).

The [variable-size guarded DXA simulator](docs/project/evidence/b2-wave-16/w16-dxa-guarded-sim-sizes.json) supports **1–36 result bytes per selected CTA** with rank-one, uncompressed 8-, 16-, or 32-bit elements.
It reads only the modeled local-memory rows that contain committed bytes. Eight fresh CLI invocations passed **493** checks, and the original seven-invocation CLI suite still passed **275** checks.
See the [simulator build and input guide](docs/project/guarded-simulator.md).

The [standalone guarded DXA simulator](docs/project/evidence/b2-wave-16/w16-dxa-guarded-sim.json) passed **275** checks across seven CLI runs, plus **398** separate helper checks.
Changing only the input payload files changed all four readbacks from the modeled LSU in each successful run. A canonical record with an out-of-window span was rejected before device PHY reads or writes, completion writes, or LSU reads.
See the [simulator build and input guide](docs/project/guarded-simulator.md).

The [opt-in detailed host client](docs/project/evidence/b2-wave-16/w16-dxa-transport-client.json) passed **89,378** checks across eight modeled runs and **6,498** separate host-only checks.
It preserves the original partial [8,0,8] service result after a modeled payload-read error. In a separate run it retains the clean inner [20,0,20] result when the original completion writer's second B returns SLVERR.
See the [host client guide](sw/runtime/include/experimental/DXA_TRANSPORT_CLIENT.md).

The [opt-in trusted host transport](docs/project/evidence/b2-wave-16/w16-dxa-guarded-transport.json) passed **65,957** checks across eight modeled runs, plus **847** independent writer checks.
Command capture, actual stock transfer, and accepted typed result are separate. The older stock HOST receipt cannot pay ahead of the original unpaid HI B.
See the [transport guide](hw/rtl/dxa/v2/B2_GUARDED_HOST_TRANSPORT.md).

The [opt-in guarded host batch](docs/project/evidence/b2-wave-16/w16-dxa-guarded-batch.json) passed **45,830** checks across five actual modeled runs, plus **2,055** separate host-only checks.
The C++17 session drives protected provisioning, checked staging, the stock split doorbell, and exact typed completion summaries. No default backend or device transport changed.
See the [host submission guide](sw/runtime/include/experimental/DXA_GUARDED_BATCH.md).

The [opt-in DXA LE128 C++17 codec](docs/project/evidence/b2-wave-16/w16-dxa-le128.json) passed **7,294** host-only checks and **8,311** separate differential checks against the unchanged stock RTL publisher and fetcher.
The optional package builds and installs independently of the default runtime. It validates record structure, not address authorization or dynamic span admission.
See the [codec guide](sw/runtime/include/experimental/DXA_LE128.md).

The [opt-in banked descriptor queue](docs/project/evidence/b2-wave-16/w16-banked-descriptor-queue.json) passed **27,494** checks through independently paid protected writes and real four-lane modeled metadata reads.
New intake requires all four successful seed-write receipts, the paid read-only configuration, and acceptance of the typed activation report. Neither tested media failure staged a descriptor.
See the [design guide](hw/rtl/dxa/v2/B2_BANKED_DESCRIPTOR_QUEUE.md).

The [opt-in checked host descriptor intake](docs/project/evidence/b2-wave-16/w16-host-descriptor-ingress.json) passed **23,100** checks across seven modeled runs.
It stages only a record validated after its two matching host reads, not on a raw return or doorbell write. Malformed responses and clean invalid records did not stage work.
See the [design guide](hw/rtl/dxa/v2/B2_HOST_DESCRIPTOR_INGRESS.md).

The [opt-in trusted descriptor queue](docs/project/evidence/b2-wave-16/w16-guarded-descriptor-queue.json) passed **24,024** checks through the stock doorbell, guarded descriptor service, and completion writer.
Slot reuse requires two matched successful B responses and acceptance of the separate typed host report. A wrong ID on the second B or an accepted partial high-half tail write did not release either slot.
See the [design guide](hw/rtl/dxa/v2/B2_GUARDED_DESCRIPTOR_QUEUE.md).

The [opt-in modeled K16 memory readback](docs/project/evidence/b2-wave-16/w16-gzip128-tmem-verify.json) passed **51,933** checks across six runs.
It verifies 64 bytes only after a paid guarded write and a separate matching read from the modeled memory, and distinguishes clean wrong data from a read media error.
See the [design guide](hw/rtl/dxa/v2/GZIP128_TMEM_VERIFY.md).

The [opt-in checked K16 result export](docs/project/evidence/b2-wave-16/w16-gzip128-tmem-export.json) passed **7,265** modeled checks with one full guarded write.
A modeled write error ended with zero verified bytes; the clean TMEM read mismatch and corrupt gzip each issued no destination write.
See the [design guide](hw/rtl/dxa/v2/GZIP128_TMEM_EXPORT.md).

The [opt-in signed K16 tile writeback and readback](docs/project/evidence/b2-wave-16/w16-gzip128-tmem-retired.json) passed **5,244** modeled checks.
The separate clean-but-wrong read scenario passed **5,244** modeled checks, ending in `READ_MISMATCH` and zero public data.
The corrupt-gzip case passed **3,496** checks without destination work. See the [design guide](hw/rtl/dxa/v2/GZIP128_TMEM_RETIRED.md).

The [opt-in guarded gzip128 to INT8 K16 path](docs/project/evidence/b2-wave-16/w16-guarded-gzip128-tmem-kpair.json) passed **3,244** modeled checks.
A checked 128-byte record supplied two real tensor-memory rows and the existing signed array.
A corrupt gzip trailer passed **2,288** rejection checks, with no stores, loads or compute. See the [design guide](hw/rtl/dxa/v2/GUARDED_GZIP128_TMEM_KPAIR.md).

The [opt-in two-row signed INT8 K16 tile](docs/project/evidence/b2-wave-16/w16-tmem-i8-kpair.json) passed **1,045** modeled checks.
Two native tensor-memory reads fed the unchanged array. A separate upper-row ECC case passed **857** checks
with no array work issued and an exact no-tile receipt. See the [design guide](hw/rtl/dxa/v2/TMEM_I8_KPAIR.md).

The [opt-in coherent P2 pause and resume check](docs/project/evidence/b2-wave-16/w16-p2-guarded-rs-paused.json) passed **9,732** modeled checks.
An independent coherent read completed while patrol was paused. Resume restarted the entire interval,
and an accepted disable prevented a third round. See the [design guide](hw/rtl/ucie/bridge/P2_GUARDED_RS_PAUSED.md).

The [opt-in coherent P2 repair check](docs/project/evidence/b2-wave-16/w16-p2-guarded-rs-repair.json) passed **5,054** modeled checks.
An unrelated coherent read completed while the original corrective write was held. The same-address
read waited for the matching native write receipt before issuing. See the [design guide](hw/rtl/ucie/bridge/P2_GUARDED_RS_REPAIR.md).

The [opt-in coherent P2 partitioned patrol](docs/project/evidence/b2-wave-16/w16-p2-guarded-rs-partitioned.json) passed **6,525** focused modeled checks.
A separate **3,459**-check simulation refused one window crossing the two permitted ranges, despite an
unrelated coherent read completing normally. See the [design guide](hw/rtl/ucie/bridge/P2_GUARDED_RS_PARTITIONED.md).

The [opt-in coherent P2 programmable patrol](docs/project/evidence/b2-wave-16/w16-p2-guarded-rs-programmable.json) passed **5,155** modeled checks.
A new epoch waited for the first report to be accepted. An unrelated coherent read completed while
the second patrol read was held; a refill and warm hit followed. See the [design guide](hw/rtl/ucie/bridge/P2_GUARDED_RS_PROGRAMMABLE.md).

The [opt-in programmable patrol windows](docs/project/evidence/b2-wave-16/w16-hbm3e-rs-programmable-patrol.json) passed **6,811** mounted modeled checks.
Two authorized epochs selected one and two patrol beats respectively. An independent AXI read completed
while each older report was held. See the [design and reproduction guide](hw/rtl/hbm3e/RS_PROGRAMMABLE_PATROL.md).

The [opt-in coherent P2 patrol](docs/project/evidence/b2-wave-16/w16-p2-guarded-rs-autonomous.json) passed **4,492** modeled checks.
Two periodic patrol rounds shared the original guarded memory path with three coherent replies.
A peer read completed while the first patrol read was held. The target then refilled and hit warm
while the first patrol report was held. See the [design and reproduction guide](hw/rtl/ucie/bridge/P2_GUARDED_RS_AUTONOMOUS.md).

The [opt-in audited rank-five affine profile](docs/project/evidence/b2-wave-16/w16-dxa-audited-affine5.json) passed **381,577** modeled checks.
Each of two uploads fed two stock consumers: 32 source bytes and 16 fill bytes per consumer.
A modeled backing-read error preserved exactly 28 acknowledged bytes per consumer; an out-of-range
offer did not start stock work. See the [design and reproduction guide](hw/rtl/dxa/v2/AUDITED_AFFINE5_STOCK.md).

The [opt-in autonomous logical-RS patrol](docs/project/evidence/b2-wave-16/w16-hbm3e-rs-autonomous-patrol.json) passed **11,002**
modeled two-round checks and **4,815** in a matching READ-error and explicit-rearm case.
One ARM produced two rounds; the second read the modeled data cleaned by the first round.
Disable prevented a third round; the already-owned read and its original round report still completed.
See the [guide](hw/rtl/hbm3e/RS_AUTONOMOUS_PATROL.md).

The [opt-in guarded cold source](docs/project/evidence/b2-wave-16/w16-guarded-tensor-job-cold.json) passed **48,176**
modeled end-to-end checks and **14,386** for a matching final boot READ error.
The successful run wrote and verified all three source beats through the stock guard.
In the error run, the third verification READ failed after all three writes, so the descriptor stayed blocked.
See the [guide](hw/rtl/dxa/v2/GUARDED_TENSOR_JOB_COLD_SOURCE.md).

The [opt-in guarded tensor job](docs/project/evidence/b2-wave-16/w16-guarded-tensor-job.json) passed **38,908**
modeled end-to-end checks, **28,000** for a readable bad CRC,
and **38,324** for a matching modeled write failure.
A single job descriptor drove the real import, compute, and export stages.
The stock read remained closed until the outer success was paid. See the [guide](hw/rtl/dxa/v2/GUARDED_TENSOR_JOB.md).

The [opt-in protected result export](docs/project/evidence/b2-wave-16/w16-guarded-gzip-tmem-i32-result-export.json) passed **37,513**
modeled write-and-refetch checks and **37,459** for a matched modeled write failure.
The independent stock AXI read refetched all 64 bytes from memory in the success case.
The offered host read address stayed unaccepted in the failure case, so no backing read or host response occurred. See the [guide](hw/rtl/dxa/v2/I32_RESULT_EXPORT.md).

The [opt-in I32 tile writeback](docs/project/evidence/b2-wave-16/w16-guarded-gzip-tmem-i32-writeback.json) passed **25,535**
modeled store-and-readback checks and **20,236** for CRC rejection.
The separately compiled **25,591** comparison still completed all eight
real modeled result writes, but hiding one write observation from the result
owner blocked result publication and readback over the measured interval. See the [guide](hw/rtl/dxa/v2/I32_TILE_WRITEBACK.md).

The [opt-in INT8 tile from TMEM](docs/project/evidence/b2-wave-16/w16-guarded-gzip-tmem-i8-tile.json) passed **16,668**
modeled read-and-compute checks and **14,196** for CRC rejection.
A separate **16,672** read-bound comparison changed just one returned byte,
leaving SRAM unchanged and changing exactly four predicted outputs in one tile row.
The stock array stayed in its existing broadcast mode. See the [design guide](hw/rtl/dxa/v2/I8_TILE_FROM_TMEM.md).

The [opt-in guarded gzip TMEM import](docs/project/evidence/b2-wave-16/w16-guarded-gzip-tmem-import.json) passed **14,878**
modeled import/readback checks, plus **13,539** for CRC rejection.
A separate **14,488** comparison withheld only one write observation:
all eight modeled SRAM writes and the stock ACK still occurred, but no
result or load was authorized during the bounded comparison. See the [design guide](hw/rtl/dxa/v2/GUARDED_GZIP_TMEM.md).

The [optional full clean-set policy](docs/project/evidence/b2-wave-16/w16-p2-clean-paired-sram-full-set-plru.json) passed **112,036** modeled SoC checks.
Two paid warm reads changed which clean line a fifth fill replaced.
The evicted line refetched through backing without rewriting its existing
directory permission. The control without warm updates diverged at the
bank write offer, before acceptance. The default and dirty behavior
remain unchanged; see the [design guide](hw/rtl/coherence/l2_slc/P2_CLEAN_FULL_SET_PLRU.md).

The [optional clean demand repair](docs/project/evidence/b2-wave-16/w16-p2-clean-paired-sram-demand-repair.json) passed **56,782** modeled SoC checks.
A correctable SRAM read repaired the affected word locally before the
normal response paid. The next read used the repaired row, reported
no correction, and did not trigger more backing traffic. The original
no-repair control offered a corrected endpoint hit without a scrub acknowledgment.
The checker stopped before accepting it; no public result was sampled.
The [design guide](hw/rtl/coherence/l2_slc/P2_CLEAN_DEMAND_REPAIR.md) separates this modeled result from physical qualification.

The [optional clean-fill placement](docs/project/evidence/b2-wave-16/w16-p2-clean-paired-sram-empty-way.json) passed **51,075** checks.
An occupied clean way kept both sectors in SRAM rows 4 and 5 while a
different line in the same data-SRAM set used empty row 0. The three later warm
reads required no further backing reads. A separately compiled fixed-way
control diverged at B's bank-write offer before that write was accepted.
The [design guide](hw/rtl/coherence/l2_slc/P2_CLEAN_FILL_EMPTY_WAY.md) describes the unchanged default and dirty handling.

The [buffered P2 structural target](docs/project/evidence/b2-wave-16/w16-p2-clean-paired-buffer-structural.json) accepted the production SoC with **80 ordered RTL inputs**.
The retained netlist contains **eight 8-by-72 directory memories** and
**four 16-by-576 stock data memories**. Yosys reported zero structural
problems before the topology check. This is not technology mapping,
timing, or hardware qualification.

The [optional buffered P2 hardware target](docs/project/evidence/b2-wave-16/w16-p2-clean-paired-buffer-hardware-profile.json) elaborated the production SoC root with **71 ordered RTL inputs** and
**88 actual frontend reads**, including support headers and tools.
It builds through the ordinary hardware Make entry point without
a testbench, C++ driver, or fault variant; default hardware and
simulation targets are unchanged. This is elaboration, not a native or hardware result. See the [hardware profile guide](hw/rtl/ucie/bridge/P2_CLEAN_PAIRED_BUFFER_HARDWARE_PROFILE.md).

The [buffered readback fault check](docs/project/evidence/b2-wave-16/w16-p2-clean-paired-buffer-verify-fault.json) passed **58,393** checks in each independently linked mounted run.
The younger distinct-line request was genuinely accepted before the
older directory write. When the selected readback check failed, the
older clean NACK was held and accepted unchanged. The buffered
request remained pending, unoffered, and unanswered through that
payment and eight later samples. This is not recovery or hardware qualification. See the [profile guide](hw/rtl/ucie/bridge/P2_CLEAN_PAIRED_BUFFER_VERIFY_FAULT.md).

The [optional same-home ingress buffer](docs/project/evidence/b2-wave-16/w16-p2-clean-paired-buffer-guarded-rs-soc.json) passed **52,885** checks in each independently built mounted set,
across two clean GETS scenarios. A different line was captured while
the older modeled read was still owed. It made no offer to the mesh
until after the predecessor's guarded return was accepted, and paid
while the older public result was held. The same-line control stayed
unaccepted through the older public payment. The downstream
transport kept one owner per home; this is not a throughput measurement. See the [profile guide](hw/rtl/ucie/bridge/P2_CLEAN_PAIRED_BUFFER_GUARDED_RS_SOC.md).

The [paired release readback fault check](docs/project/evidence/b2-wave-16/w16-p2-clean-paired-release-verify-fault.json) passed **61,760** checks in each independently linked mounted run.
A real directory write in the model was followed by one test-only
decoder-input error on its same-way reread. The exact verification
failed and kept the public result a NACK while the written row
persisted. The other home completed a warm request; the failed home
remained parked after its NACK was accepted. This does not qualify rollback or recovery. See the [profile guide](hw/rtl/ucie/bridge/P2_CLEAN_PAIRED_RELEASE_VERIFY_FAULT.md).

The [optional atomic paired cache-line release](docs/project/evidence/b2-wave-16/w16-p2-clean-paired-release-guarded-rs-soc.json) passed **66,874** checks in each independently linked mounted run.
A reader of only one half received a clean rejection without changing
the shared permission row. Two successful paired releases each used
one real same-way write and verified reread: the first preserved the
other reader, and the last cleared the row. The public held ACK kept
the same-line contender fenced until the older ACK was accepted. The release
itself issued no storage request. The 135 standalone policy checks are separate. See the [profile guide](hw/rtl/ucie/bridge/P2_CLEAN_PAIRED_RELEASE_GUARDED_RS_SOC.md).

The [mounted paired-permission fault checks](docs/project/evidence/b2-wave-16/w16-p2-clean-paired-permission-mount-faults.json) passed **70,056** checks in each direct or freshly configured two-model set.
A matched modeled READ error paid a held clean NACK without failed-home
directory access or data installation. A separately simulated correctable
directory lookup denied the one selected request without mutation, then
a fresh unaffected request paid DATA_S after a warm hit and verified
permission reread. These tests do not add production code or qualify hardware recovery. See the [reproduction guide](hw/rtl/ucie/bridge/P2_CLEAN_PAIRED_PERMISSION_MOUNT_FAULTS.md).

The [optional P2 paired permission mesh](docs/project/evidence/b2-wave-16/w16-p2-clean-paired-permission-guarded-rs-soc.json) passed **55,958** checks in each independently linked mounted run.
Two cores acquired clean read permissions for opposite halves of one
physical line, with independently observed valid data rows and a
common directory way. The last lower release left the upper permission
and data intact; the last upper release cleared metadata only. The
other home paid a genuine response while the older lower modeled read
was still owed. The protocol waits for actual data and permission
receipts before granting. Separate pin-level guard and coordinator
tests do not imply hardware or mounted fault recovery. See the [profile design](hw/rtl/ucie/bridge/P2_CLEAN_PAIRED_PERMISSION_GUARDED_RS_SOC.md).

The [optional L2 clean paired permission directory](docs/project/evidence/b2-wave-16/w16-l2-clean-paired-permission-dir.json) passed **6,729** checks per direct or configured verification set.
The standalone controller stores independent lower and upper reader
masks in one ECC-protected physical RAM row; the final lower release
preserved the upper reader. An `APPLIED` mutation receipt required a
write and separate verified same-way reread. Four separately compiled
diagnostics exercised corrected, uncorrectable and malformed read
returns, including verification failure after a real write without
granting permission or claiming rollback. A separate generic structural
check retained four 8-by-72 memories in the default geometry. This is
not a live SoC mount, default routing, or hardware qualification. See the [directory design](hw/rtl/coherence/dir/L2_CLEAN_PAIRED_PERMISSION_DIR.md).

The [optional disjoint clean P2 windows](docs/project/evidence/b2-wave-16/w16-p2-disjoint-clean-guarded-rs-soc.json) passed **31,323** checks per direct or configured verification set.
The two homes separately served lower and upper sectors over the same
mesh, including warm SRAM hits and real directory-only reader releases.
The upper request completed while the modeled lower READ error was still
withheld, then served a warm SRAM read after that error paid. In a
separately compiled overlapping-window
case, the wrapper withheld public READY and downstream VALID while all
four modeled lanes still refreshed. The separate leaf exercised **1,425,408**
policy input combinations. This is not same-line mixed-sector authority,
default routing, dirty ownership, or physical qualification. See the [profile design](hw/rtl/ucie/bridge/P2_DISJOINT_CLEAN_GUARDED_RS_SOC.md).

The [optional upper clean reader release](docs/project/evidence/b2-wave-16/w16-p2-upper-clean-release-guarded-rs-soc.json) passed **23,970** checks in each of two independently linked mounted runs, including
`make wave16-p2-upper-clean-release-guarded-rs-soc` with a fresh configured build.
The first real same-way PUTS update kept the peer reader; the final PUTS
waited through acceptance of the previous acknowledgment and invalidated
only that directory permission. A new GETS then used retained upper SRAM
without another modeled backing read. Another **21,723** isolated checks
and a compiled early-admission control tested the guard's response types
and acceptance fence. This option adds no dirty writeback, mixed-half
ownership, snoops, default routing, or physical HBM qualification. See the [profile design](hw/rtl/ucie/bridge/P2_UPPER_CLEAN_RELEASE_GUARDED_RS_SOC.md).

The [optional upper clean P2 mesh](docs/project/evidence/b2-wave-16/w16-p2-upper-clean-guarded-rs-soc.json) passed **17,237** checks
in each of two fresh mounted builds, including
`make wave16-p2-upper-clean-guarded-rs-soc`. Two real RTL mesh paths
carried equal-ID upper reads from separate modeled core ports. The
younger port's public response paid while the older modeled READ was
still owed.
Two later warm upper requests used actual SRAM rows without a new
backing READ. A separate matched modeled upper READ error returned a
clean NACK without installing a row. This is an opt-in upper GETS
profile, not default routing, release, writes, snoop service, or
physical HBM qualification.

The [optional failed-pair receipt detachment](docs/project/evidence/b2-wave-16/w16-dxa-stock-failed-pair-receipt-detachment.json) passed
**1,432,858** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-pair-receipt-detachment`. The actual original
public host and later private pair responses paid separately. After a
genuine paid P127 success and distinct command, the original collector
cleared all three real receipt-valid bits on a single checked edge, keeping the
receipt data, both endpoint tombstones, active route and old leases.
A genuine P127 BAD_COMMAND, with no route-state transition, left the
collector intact. A separate **103,559**-check native simulation
blocked otherwise payable ACK payment on a late sealed DCR without undoing
the collector's state. No resource release or reuse is claimed.

The [optional failed-source route custody transition](docs/project/evidence/b2-wave-16/w16-dxa-stock-failed-source-route-custody.json) passed
**1,225,217** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-source-route-custody`. A true paid P126
success and a separate command moved the actual selector into
FAILED_ROUTE_CUSTODY while retaining its original active route,
source and metadata windows, binder, both lender leases, and peer.
A genuinely paid P126 BAD_COMMAND, with no binder-state transition,
did not authorize the selector change. In a separate **103,069**-check
native test, current sealed DCR blocked an otherwise payable selector
acknowledgment payment without undoing the observed state. No release, reset,
or reuse is claimed.

The [optional failed-source binder custody transition](docs/project/evidence/b2-wave-16/w16-dxa-stock-failed-source-binder-custody.json) passed
**1,018,637** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-source-binder-custody`. After the true paid
P125 success and a separately accepted command, the actual binder for
the selected 128-byte source entered FAILED_CUSTODY, still active under
its original group epoch and both member sequences. The prior lender
state, peer, old lender leases, and held route were unchanged. A genuine
paid P125 BAD_COMMAND, with no lender-state transition, did not establish
binder authority. A separate **102,540**-check
native test blocked an otherwise payable binder acknowledgment on a
current sealed DCR offer while retaining the observed binder state.
There is no release, rearm or reuse.

The [optional failed-source lender custody transition](docs/project/evidence/b2-wave-16/w16-dxa-stock-failed-source-lender-custody.json) passed
**812,835** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-source-lender-custody`. After the true paid
P124 OK and a separate exact administrative command, the actual selected
128-byte lender moved to FAILED_HELD and withdrew its stored prepared
bit. Both original leases, epochs, paid write/B history and peer state
were retained. A held newer arm stayed denied without blocking the separate
transition. A genuine matched upper WRITE error granted no custody authority.
A separate **102,168**-check native test blocked the otherwise eligible
lower acknowledgment on a current sealed DCR offer while retaining the
actual FAILED_HELD state. No source was released or made reusable.

The [optional failed-source logical maintenance](docs/project/evidence/b2-wave-16/w16-dxa-stock-failed-source-window-maintenance.json) passed
**610,487** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-source-window-maintenance`. After the real
P123 receipt was accepted, a distinct explicit command verified two
full-strobe zero writes and two protected readbacks in the selected modeled
128-byte window. The matched upper WRITE error confirmed only the lower
write and made no readback requests. Both cases preserved the peer, failed
group and original source loan, without release, restart or reuse. A
separate **101,791**-check native test blocked success on a current sealed
DCR offer after all four clean payments, while retaining the actual write
and readback progress. This does not claim erase, reader isolation or
physical memory qualification.

The [optional failed-source audit revocation](docs/project/evidence/b2-wave-16/w16-dxa-stock-failed-source-audit-revoke.json) passed
**408,995** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-source-audit-revoke`. The modeled upper-B
READ fault left both earlier resident audits in place. Only after the
host actually accepted the matching P122 snapshot receipt did the real
auditor update the selected qualification mask from `11` to `01`. The
separate typed receipt remained held for eight cycles. Both original audit
record epochs, the peer's qualification, the modeled source bytes and the
failed source lease were retained. No source was released or made reusable.
A separate **94,906**-check test verified that a real current DCR offer
blocked an otherwise eligible write and retained `11`.

The [optional failed-source snapshot invalidation](docs/project/evidence/b2-wave-16/w16-dxa-stock-snapshot-disposal.json) passed
**401,368** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-snapshot-disposal`. In the modeled upper-B READ
failure, the original P121 execution-abort receipt was accepted before one
actual selected snapshot validity update from `01` to `00`. The matching
disposal receipt was held separately before acceptance. It removed cached
read authority only. The modeled backing bytes, selected source loan,
failed group fence and sticky original media error were retained. It did
not erase data, release the source, or start another job. A separate
**92,436**-check live control-offer test blocked the otherwise eligible
invalidation on the same edge and kept the old valid mask.

The [optional stock DXA execution-abort checkpoint](docs/project/evidence/b2-wave-16/w16-dxa-stock-abort-tombstone.json)
passed **393,798** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-abort-tombstone`. Only the directed modeled media
failure took the new path. The two independently accepted P120 discard
receipts were both required before the paired endpoint states recorded
one execution abort. The host accepted its separate abort receipt after
both recorded states were observed. The original failed group and selected
source ownership remained fenced: no ordinary retirement, source release,
barrier phase write, wake, or new job followed from the abort. A separate
**90,018**-check native test verified that a real modeled lane's unowned
completion blocked an otherwise eligible abort edge. This does not qualify
physical HBM or recovery of the failed job.

The [optional paid stock DXA barrier discard](docs/project/evidence/b2-wave-16/w16-dxa-stock-failure-discard.json)
passed **373,087** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failure-discard`. The decoder emitted 37 transient
bytes, while each selected destination committed exactly 32 bytes before
the matching modeled upper backing READ error paid. The original
unsuccessful host result and the matching role
drains paid before each real reserved barrier state RAM was cleared. Both
receipts were held independently. Neither discard wrote the phase port,
woke a warp, retired the group, or released the source. A separate real stock
barrier fixture passed **1,552** checks including ordinary local reuse of its
slot after discard; it is not a second full-stock job or recovery proof.
Generated copies do not count toward the production LOC target.

The [optional ownerless dirty-resident read drain](docs/project/evidence/b2-wave-16/w16-p2-typed-coherent-rs-resident-drain.json)
passed **25,128** checks in each of two fresh mounted builds, including
`make wave16-p2-typed-coherent-rs-resident-drain`. A genuine resident PUTM
left dirty data in the real cache. A later ordered lower-sector GETS with
no directory owner returned that data only after a matching modeled
backing WRITE paid. In a separate run the matching WRITE error preserved
the dirty SRAM row and invalidated only the new directory transient before
returning NACK. The directed mounted workload was on slice 0, not the
default route or physical HBM. Generated copies are not counted as new
production lines.

The [optional local typed coherent slices](docs/project/evidence/b2-wave-16/w16-p2-typed-coherent-rs-slice.json)
passed **34,760** checks in each of two fresh mounted builds, including
`make wave16-p2-typed-coherent-rs-slice`. Directed slice 0 traffic exercised
the real directory and order table, stock cache rows and modeled banked RS
memory. In the clean run, a rightful owner completed a direct WRITE after
a cache miss. In a separate run, a matching modeled WRITE error restored
the original Modified authority. A modeled READ failure invalidated the actual newly allocated
directory way without installing data. None of these checks qualifies
default routing, snoops, dirty reacquisition, the mesh, or physical HBM.

The [optional paired-sector storage profile](docs/project/evidence/b2-wave-16/w16-p2-paired-sector-guarded-rs-storage.json) passed **21,766**
checks in each of two fresh builds, including the configured
`make wave16-p2-paired-sector-guarded-rs-storage` target. It couples distinct
stock cache rows to the banked modeled RS backing. An actual upper-sector
victim paid one full-strobe modeled write before replacement. Later separate
modeled reads returned the changed upper word and unchanged lower word. A matching
modeled upper read error did not install a row, and an independent upper
request on the other slice completed while the first read was held. A
separate second-write failure kept both old dirty cache rows, without
undoing the first modeled write. This is not default or upper-sector
coherent SoC support, cache recovery, or a physical memory result.

The [paired-sector residency leaf](docs/project/evidence/b2-wave-16/w16-l2-sector-residency.json) passed **5,256** checks in
each of two fresh builds, including `make wave16-l2-sector-residency`. Two
distinct 64-byte sectors can share a line tag but occupy separate rows in
the existing RTL SRAM bank. An upper-only dirty victim writes back only
the upper sector. A both-dirty replacement waits for both typed write
completions. The simulated second-write failure retains both old cache rows
and dirty bits without undoing the first modeled completion. This is
isolated verification with a modeled backing responder, not mounted
upper-sector SoC support.

The [opt-in lower-sector core guard](docs/project/evidence/b2-wave-16/w16-p2-single-sector-guarded-rs.json) passed **7,520**
checks in each fresh mounted build, including
`make wave16-p2-single-sector-guarded-rs`. It refused an upper-half request
before the stock cache. A request on another line, slice and stripe returned
while the local error was held, and a later lower-half cache hit returned the
original 64 bytes without another memory read. The test observed an original stock PUTM
acknowledgment but no modeled PHY WRITE. Another **3,605** checks
exercised the isolated guard, including same-line arbitration and early reply
refusal. This does not add upper-half storage or modify the default route.

The [opt-in coherent SoC and modeled HBM](docs/project/evidence/b2-wave-16/w16-p2-guarded-rs-single-die.json)
passed **30,037** checks in each of two fresh builds, including the configured
`make wave16-p2-guarded-rs-single-die` target. A real cache victim caused one
full modeled WRITE; its held write receipt was separate from the original
coherence acknowledgment. The later cache refill read the changed data back.
A peer on another slice and stripe retired while the older read was held.
The tests also checked a matched modeled READ error without a successful fill
and refusal of backing work after an unsupported format declaration. This is
a single-die simulation: it leaves the default route unchanged and does not
qualify physical memory.

**Wave 17 preparation only:** the [optional two-client event owner](docs/project/b2-wave-17-preparation.md)
passed 10,029 checks against the unchanged stock event unit with a modeled AXI partner
(`make wave17-cp-event-owner`). The separate [two-queue `EVENT_SIGNAL` dry run](docs/project/evidence/b2-wave-17/w17-cp-signal-queues.json)
passed 1,883 checks from stock doorbell registers through eight modeled event acknowledgments
and 16 completion acknowledgments (`make wave17-cp-signal-queues`). The separate
[CP-local aperture decoder](docs/project/evidence/b2-wave-17/w17-cp-queue-aperture.json)
passed 284,826 checks over all 65,536 address inputs, including the optional geometry for
queue IDs 60–63 (`make wave17-cp-queue-aperture`). An opt-in modeled
[high-pair dry run](docs/project/evidence/b2-wave-17/w17-cp-signal-queues-high.json)
passed 14,721 checks across three selected pairs (`make wave17-cp-signal-queues-high`).
It connects two execution paths to selected slots of a 64-slot control bank, not 64
active queues. The default pair and stock 4 KiB window are unchanged. The separate
[passive completion observer](docs/project/evidence/b2-wave-17/w17-cp-completion-observer.json)
passed 2,656 checks against the unchanged stock writer with a modeled AXI responder
(`make wave17-cp-completion-observer`). It reports a matched receipt after both
write responses, not host visibility or queue drain. The separate
[typed event service](docs/project/evidence/b2-wave-17/w17-cp-event-service.json)
passed 2,857 checks against a modeled AXI target, including a bounded `EVENT_WAIT`
that lets a peer signal proceed between polls (`make wave17-cp-event-service`).
It is opt-in and is not connected to the stock queues or host. Wave statuses are unchanged.
The LOC snapshot is from the P246 release tree. The configured paired second modeled source-window proof ran at [`e915253`](https://github.com/baabi-boo/AI-GPU/commit/e915253a19d17d2c3ae45cb45a05502bb7ffe9b1). These are local pre-silicon checks, not hosted governance or hardware results.

The scoped [governance repair receipt](docs/project/evidence/governance/rtl-export-p06-fixtures.json)
records the clean RTL exporter and historical P06 test fixture checks. It does
not establish current-source P06 qualification or a green hosted run.

#### Ordered Remaining Program Waves (`Waves 16–32`, `389,509` Net Production LOC Remaining at `4c8b8e3`)

| Wave | Pillar & Subsystem Scope | Planned Prod LOC | Planned Test LOC | Key Verification Gates |
|---|---|---:|---:|---|
| **W16** | Pillar 3 RTL: HBM3E multi-channel FR-FCFS controller/scheduler + SECDED/Chipkill ECC, hardware decompression (raw LZ4/Snappy/DEFLATE in the standalone checkpoint; planned Bitcomp compatibility remains open), 5D DXA/TMA multicast (`hw/rtl/{hbm3e,de,dxa/v2}/`) | `28,000` | `8,000` | Verilator lint, `rtlsim` unit + SVA, Yosys synth, independent RTL review |
| **W17** | Pillar 4 RTL: Hardware GigaThread Command Processor (64 work queues, persistent CTAs), MIG spatial/QoS isolation, PCIe Gen6 DMA/IOMMU(SV48/ATS/PRI)/SR-IOV, full `VX_asic_b2_soc_top` integration (`hw/rtl/{cp_b2,mig,pcie}/`, `hw/asic/soc/b2/`) | `34,000` | `10,000` | Verilator lint, SoC B2 integration sim + SVA, Yosys+Z3 formal, `pro` RTL review |
| **W18** | Pillar 5 RTL & ASIC Collateral: RAS/ECC scrubbers & poison propagation, DVFS/thermal PMU, Confidential Computing AES-256-GCM/SPDM hooks, full `aigpu-b2` SRAM manifest/SDC/UPF 2.1/DFT/OpenROAD PnR (`hw/rtl/{ras,pmu,sec}/`, `hw/asic/b2/`) | `30,000` | `7,000` | Verilator lint, SVA, Yosys/OpenSTA, OpenROAD macro PnR, `pro` RTL review |
| **W19** | Cycle-Accurate SimX B2 Lockstep Models (`sim/simx/b2/`, `sim/common/b2/`): full `SimChannel` timing/functional models for Pillars 1–5 + dual-die coherence | `75,000` | `15,000` | SimX B2 build, SimX↔RTL instruction/cycle parity (`<5%`), Cardinal Rule `pro` review |
| **W20–W22** | Commercial GPU Compiler & DSL (`compiler/aigpu_cc/`, `python/aigpu_triton/`): multi-level SSA IR (`TensorIR`→`TileIR`→`SimtIR`→`Rv64xIR`), fusion/tiling/swizzling, warp specialization, async DXA+TMEM pipelining, regalloc, RV64X ELF codegen, `@aigpu.jit` Triton-like DSL & autotuner | `90,000` | `20,000` | Compiler build, IR/codegen unit suites, end-to-end DSL execution on SimX, `pro` review |
| **W23–W25** | Production AI/Math Kernel Libraries (`sw/libs/aigpu_{blas,flash,moe,dnn,quant}/`): CUTLASS-class dense & `2:4` sparse GEMM (`FP16`/`BF16`/`TF32`/`FP8`/`MXFP8`/`MXFP6`/`MXFP4`/`NVFP4`/`INT8`), FlashAttention-3/4 fwd+bwd + GQA/MLA + PagedAttention, MoE top-k/grouped GEMM, fused norms/SwiGLU/CrossEntropy/AdamW, dynamic FP4/FP8 quantizers | `80,000` | `18,000` | Numeric reference tests vs FP64, SimX execution across FP4/FP8/BF16/sparse/grad, `pro` review |
| **W26–W28** | OS Driver, Async Runtime & Collectives (`sw/driver/aigpu_drm/`, `sw/runtime_b2/`, `sw/ccl/`): Linux DRM/KFD-style driver (GEM/TTM/HMM, IOMMU page faults, MIG/RAS sysfs/UAPI + mock-PCI harness), `libaigpu` async streams/events/DAG graphs/VMM, `aigpuCCL` Ring/Tree/UCIe collectives | `65,000` | `15,000` | Driver harness, fault/MIG isolation, stream/graph/VMM lifecycle, multi-die `aigpuCCL` SimX tests, `pro` review |
| **W29–W31** | Frameworks, LLM Serving, Training & Dev Tools (`python/aigpu_{torch,serve}/`, `tools/aigpu_{prof,dbg}/`): PyTorch `PrivateUse1` + `torch.compile` Inductor + autograd/AMP + `ProcessGroupAIGPU`, `aigpu_serve` continuous-batching/PagedAttention/prefix-cache/speculative serving (Llama-3/Qwen/DeepSeek-MoE), `aigpu-prof` roofline/timeline profiler & `aigpu-dbg` debugger/sanitizer | `55,000` | `12,000` | PyTorch `PrivateUse1` + training convergence, LLM serving tests, profiler/debugger tests, P05 `vortex_ai` untouched, `pro` review |
| **W32** | Final Pre-Silicon Qualification & Data Room (`tools/dashboard/`, `docs/dataroom/`): OpenROAD 0-DRC GDSII on `aigpu-b2` macros (`foundry_signoff: false`), full-stack LLM serve+train+collective qualification, clean Apache-2.0 RTL export (`0` violations), investor dashboard & updated Foundry RFQ | `5,000` | `2,500` | `b2_program_tracker.py --verify --require-500k` PASS, OpenROAD 0-DRC, `check_project.py` PASS, `pro` final sign-off |

#### Quick Resume Verification Commands
Run from the repository root (`master` branch):
```bash
# 1. Verify governance, ADR-006 presilicon ledger, ADR-007 LOC/anti-bloat tracker, and B2 tests
python3 ci/project/check_project.py
python3 ci/project/check_presilicon.py
python3 ci/project/b2_program_tracker.py --verify --json
python3 -m unittest discover -s ci/project -p 'test_b2_*.py'

# 2. Generate the B2 tile configuration outside the checkout.
# On an unrecognized Linux host, configure also needs a supported --osversion.
W15_REPO="$PWD"
W15_RUN=$(mktemp -d)
mkdir "$W15_RUN/config"
(cd "$W15_RUN/config" && "$W15_REPO/configure" --xlen=64 --profile=aigpu-b2-tile)
CONFIG_HW="$W15_RUN/config/hw"
python3 hw/dv/noc_coherence/sim/run_dv.py --config-hw "$CONFIG_HW" \
  --lint-only --out-dir "$W15_RUN"
python3 hw/dv/noc_coherence/sim/run_dv.py --config-hw "$CONFIG_HW" \
  --sim-only --test all --clean --build-dir "$W15_RUN/sim" --out-dir "$W15_RUN"
python3 hw/dv/noc_coherence/formal/run_noc_coh_formal.py --config-hw "$CONFIG_HW" \
  --yosys "$(command -v yosys)" --smtbmc "$(command -v yosys-smtbmc)" \
  --work-dir "$W15_RUN/formal" --out-dir "$W15_RUN" --timeout 240
# The full sim suite also includes ucie_replay_wrap, ucie_replay_credit,
# noc_collective_framing, and moesi_order_handshake. Rerun any by target name:
python3 hw/dv/noc_coherence/sim/run_dv.py --config-hw "$CONFIG_HW" \
  --sim-only --test ucie_replay_wrap --build-dir "$W15_RUN/sim" --out-dir "$W15_RUN/replay-evidence"
```

*Repository branch note:* All ADR-007 work (`feat/aigpu-b2-commercial`) is merged into `master` via [PR #7](https://github.com/baabi-boo/AI-GPU/pull/7). The 6 older November 22–26 `audit/*`, `codex/*`, `dev/*`, and `recovery/*` remote branches (`19`–`80` commits behind `master`) are superseded historical P06 archival/audit snapshots intentionally left unmerged to preserve accepted P06/ADR-006/ADR-007 integrity.

---

## Historical P05 / P06 Status Records (Preserved Below)

**Latest completed phase: P05 — Python and framework integration (`complete`
at bounded simulated scope).** The copying Python binding, two eager PyTorch
operators, six matmul signatures and fixed model have their own
[source-scoped acceptance and replay evidence](docs/project/evidence/p05-torch-replay/README.md).
This result applies to the documented PyTorch/CPython/Linux/RV64 SimX
configuration; it does not establish a general PyTorch device backend or physical
accelerator performance.

**Current work: P06-T01 — execute the qualified warm-workspace experiment.**
The [host reliability continuation](docs/project/p06-host-reliability-audit.md)
repairs cached submodule metadata in CI and descriptor ownership during Python
bundle verification, production, encrypted-evidence reading and governance
archive traversal. CI now also requires
every planned prerequisite to succeed; cancellation or unexpected skipping can
no longer produce a successful aggregate check. Independent host checks reproduce
the original defects and exercise the repaired behavior. The
[evidence packet](docs/project/evidence/p06-host-reliability/README.md) records
their scope; these changes do not execute or accept the warm experiment.

The frozen measurement sources, native population and resource/performance
requirements are preserved. The next native action still requires the selected
revision's own strict governance and original replay, verified private control
delivery, the intended public age recipient and an adequately provisioned runner.

**Earlier checkpoint-publication continuation (historical).**
The [checkpoint publication continuation](docs/project/p06-checkpoint-publication-audit.md)
and [evidence packet](docs/project/evidence/p06-checkpoint-publication/README.md)
repair interrupted report writes that previously left an exclusive temporary
file blocking final closeout. The shared writer now cleans only its own failed
temporary, preserves the last committed report and original failure, and keeps
write/search-only directory compatibility. Existing finalization can record
failure without repeating child work. The installed Python launcher also forwards
PID-directed `SIGTERM` to its direct child and reaps that child before returning,
with existing exit-status and verified-environment behavior preserved.

Final focused integration passed **258 tests and 752 subtests**, including all
**32 new methods**, with zero failures, errors or skips and stable source/process
state. Canonical discovery finds **5,547 unique test IDs**, exactly 32 additions and no
removals from the independently replayed base. Discovery is not execution;
these focused results do not replace the published revision's own strict
qualification and original replay.

The frozen experiment remains **unstarted: 24 processes, 792 launches and
25,344 checked FP32 words**. All **69 frozen measurement sources, 21 dependency
descriptors**, proofs, goldens, resource gates and performance predicates remain
unchanged. P06-A02/A03 remain open and P01 vendor integration remains blocked.
Cleanup remains best effort under repeated interruptions, unknown ownership or
persistent filesystem failure; the change makes no crash-durability promise.

Next, qualify the selected published revision, verify the exact private control
archive and public age recipient, and execute one complete attempt on a runner
admitted by the unchanged **15 GiB free-disk and 4 GiB available-memory** gates.
Those private inputs were not supplied to this continuation. Retain complete or
explicitly partial originals through encrypted delivery and independently replay
a complete native original before the frozen performance decision. Follow the
[qualified warm handoff](docs/project/p06-qualified-warm-handoff.md).
The [preceding closeout audit](docs/project/p06-closeout-reliability-audit.md)
retains its historical results and the now-addressed temporary-file limitation.

### Earlier launch-readiness continuation (historical)

The frozen experiment remains **unstarted: 24 processes, 792 launches and
25,344 checked FP32 words**. The
[launch-readiness audit](docs/project/p06-launch-readiness-audit.md) and
[evidence packet](docs/project/evidence/p06-launch-readiness/README.md) document
implemented fixes that distinguish confirmed nonstarts from unresolved launch
failures, preserve observations and counts through cooperative cancellation and
bounded finalization recovery, and repeat the unchanged capacity gate immediately
before native supervision. These development checks establish no new native or
performance acceptance.

Each selected revision requires its own full strict governance result and
independent original replay before native admission. The
[earlier governance audit](docs/project/p06-governance-replay-audit.md),
[reader contract](docs/designs/governance_artifact_replay_v1.md) and
[evidence packet](docs/project/evidence/p06-governance-replay/README.md) retain
the exact provider binding and trusted-source replay details.

Next, verify or configure private delivery of the exact historical control
archive and the public age recipient, then run one complete attempt on a runner
meeting the unchanged **15 GiB free-disk and 4 GiB available-memory** gates.
These inputs were not supplied to this session; live provider secrets were not
inspected. Preserve complete or explicitly partial originals through encrypted
delivery. After private restoration, independently replay a complete native
original from trusted reader code before evaluating the frozen performance
predicates. Follow the
[governance replay guide](docs/project/governance-artifact-replay.md) and
[qualified warm handoff](docs/project/p06-qualified-warm-handoff.md).

[P06-A01](docs/project/evidence/p06-baseline/acceptance.json) remains accepted;
P06-A02/A03 remain open, P01 vendor integration remains blocked, and physical
hardware obligations remain open. Use [current status](docs/project/status.md)
and the [ordered backlog](docs/project/backlog.md) for the execution handoff.

### Earlier native model evidence (P04)

The frozen synthetic, bias-free batch-16 **16 → 8 → 4 MLP** now runs through
three native matmuls per model on SimX and native processor RTL, in FP16 and BF16.
The fresh matrix at
[`c9d139c`](https://github.com/baabi-boo/AI-GPU/commit/c9d139cc9f84839b6a56b6228dd304460cbfe45c)
passed **20 case/backend pairs, 40 model runs and 120 launches**, with exact
hidden, bridge and final-output comparisons and 600 event/profile pairs.
The complete host suite also passed **1,816 tests** at that revision.
[P04-A02](docs/project/evidence/p04-executor/acceptance-numerics.json) and
[P04-A03](docs/project/evidence/p04-executor/acceptance-dispatch.json) accept this
bounded native processor RTL scope after independent review.

ReLU, exact format conversion and output-row assembly remain explicit host work;
there is no CPU matmul fallback or native activation claim. The
[executor packet](docs/project/evidence/p04-executor/README.md) retains original
archives, build provenance, independent audits and replay instructions. The
earlier [P04-A01 fixture acceptance](docs/project/evidence/p04-fixture/acceptance.json)
and [hashed manifest](ci/project/p04_model_manifest.json) remain unchanged.

### Earlier P06 prerequisites

The following records precede the completed fresh dependency and counter
qualification work described in the current handoff above.
The [native lifetime witness](docs/designs/managed_counter_lifetime_v1.md) is
implemented at `b4127b19a004b5aebb8d52eab9ceda0da3ff4561`.
[Run 45130300651, attempt 1](https://github.com/baabi-boo/AI-GPU/actions/runs/45130300651)
passed the FP16/BF16 × allocation-policy matrix: **four processes, 132 launches
and 4,224 exact FP32 result words**. Independent
[original reviews](docs/project/evidence/p06-native-lifetime/README.md) reconcile
all 33 run/reset pairs per process, pending balance, terminal ownership and actual
destruction. A separate accessor probe observed outstanding reads, preserved
`gp` 7 and −1, and rejected its always-zero control for the exact assertion;
its operations are outside the managed matrix counts.

The preceding [complete inert managed-preflight reader](docs/designs/managed_counter_preflight_replay_v1.md)
verifies the retained original from source
`57248e73dfce4ae2d21d2cbdb82c3953eef2e3db`,
[run 45085300171, attempt 1](https://github.com/baabi-boo/AI-GPU/actions/runs/45085300171):
FP16/BF16 × both allocation policies, **four processes, 132 launches and 4,224
exact output words**. It binds independently selected source inventories and
derivations to complete build-command graphs, generated configuration, process
observations and all archive members. The
[evidence packet](docs/project/evidence/p06-managed-preflight-replay/README.md)
also preserves the original failed build at `8756f400`, run `45084009157`,
which the reader must reject. This verification executes no retained code and
does not repeat the native run or grant counter qualification.

That replay continuation's host verification passed **3,725 project tests**
before the final standalone source-export repair, then **203 dedicated replay
tests** including that repair.
The [completion summary](docs/project/evidence/p06-managed-preflight-replay/completion-summary.md)
retains both exact source revisions, raw logs and independent reviews.

The [dependency handoff](docs/project/p06-dependency-provenance-handoff.md)
specifies fresh source, compile, archive and link receipts joined to the products
actually linked and loaded. At that historical checkpoint, complete qualification
of all 40 backing components remained open.
[Full governance](https://github.com/baabi-boo/AI-GPU/actions/runs/45130300117)
passes **3,813 tests in 2,498.078 seconds** at the implementation revision.
[Generic CI](https://github.com/baabi-boo/AI-GPU/actions/runs/45130300144) was still
in progress when that checkpoint was recorded. The existing cold acceptance
remains scoped as follows.

Independent review qualifies the original
[run 44901052221, attempt 1](https://github.com/baabi-boo/AI-GPU/actions/runs/44901052221)
at source `84b6ca0ca75fba248ba330642bbf8764db3d459c`. The frozen
[benchmark contract](docs/designs/native_benchmark_v1.md),
[manifest](ci/project/p06_benchmark_contract.json) and
[runner](ci/project/p06_execute.py) reuse the accepted native matmuls and fixed
model on the RV64 `p02-tfr` SimX timing model. Eight workloads each use one warm-up
and five measured fresh processes: **48 processes and 72 launches**, including
40 measured processes and 60 measured launches. The counter inventory has
**45 rows: 33 available and 12 explicitly unavailable**.

The [qualification packet](docs/project/evidence/p06-baseline/README.md) retains
unchanged original archives, source/numerical/counter review and full-matrix
analysis. The new [analyzer and timing checks](docs/designs/native_baseline_analysis_v1.md)
replay those originals and reject impossible serial timing totals without changing
their measurements. Host durations include supervision with a documented
exit-observation limitation; these results establish modeled counters, not
physical speed.

The managed runtime now enforces serial context/operation ownership and offers
an opt-in `(8,4,8)` workspace with **320 requested A/B/D bytes**. Independent
[original workspace reviews](docs/project/evidence/p06-warm-workspace/README.md)
cover source `13dc0d1fdb6d5322104e381aa342dc139c7bb80c`,
[run 44925627664](https://github.com/baabi-boo/AI-GPU/actions/runs/44925627664):
**8 processes, 32 native launches, 1,024 exact output words and 60 reconciled
buffer lifetimes**. The default six signatures and model allocation policy remain
available. The separate [warm measurement contract](docs/designs/warm_workspace_benchmark_v1.md)
and runner are implemented, but warm v1 qualification remains blocked by
`P06-WARM-RV64-MPM-HIGH-HALF`.

The [counter transport audit](docs/project/p06-mpm-transport-audit.md) found and
repaired the RV64 high-word defect in SimX and the host RTL decoder. At `18c8880`,
all eight strict native cells pass, both old-production targets demonstrate the
expected numeric defect, and 2,910 immutable governance tests pass. Paired circuit
and alternative reviews retain the direct decoder; raw area failures remain
visible in the [transport evidence packet](docs/project/evidence/p06-mpm-transport/README.md),
which retains that repair's separate integration and publication history.

The [completion audit](docs/project/p06-simulator-completion-audit.md) found a
prerequisite: simulator exceptions could disappear, an immediately completed
task could miss the command processor's busy edge, and abandoned channel
accounting could survive full teardown. The
[completion implementation](docs/designs/simulator_completion_v1.md) consumes
execution results, preserves valid `gp` values including `-1`, retains processor
failure, joins pending work, and retires abandoned accounting only after complete
platform disposal. The narrowed error boundary also preserves the existing
recoverable command-processor allocation-error path and same-device continuation.

At repaired checkpoint
[`4781ca9`](https://github.com/baabi-boo/AI-GPU/commit/4781ca96db15a1d130626edc7a73411a4f6c2e7c),
all **83 focused host tests** and the eight compiled-parent failure controls pass.
The unchanged lifecycle suite verifies recoverable allocation errors and
same-device continuation; separate processor-fault controls keep execution
failures terminal. The fresh
[native completion run 45009314161](https://github.com/baabi-boo/AI-GPU/actions/runs/45009314161)
also passed independent original-artifact review: a real model exception is
followed by successful fresh-context execution, and six public launches produce
exact outputs with nonzero `gp`. This is RV64 `p02-tfr`, timing SimX, `PERF=1`,
one worker and direct-RAM CP scope. It does not qualify native RTL or a native
public-runtime injected fault.

The [completion evidence packet](docs/project/evidence/p06-simulator-completion/README.md)
retains both checkpoints, original failures, source/tool identities and reviews.
Both repaired-checkpoint Project Governance runs passed **2,993 tests each**,
including all 83 focused completion tests; independent review checked the
original complete logs. The earlier 2,988-test `db5ebb3` result remains historical.
The broader CI matrix is separate and is not represented as wholly passing.
Subsequent documentation/evidence additions preserve the tested execution inputs
and are checked separately; the
native result remains bound to `4781ca9`. The
[delivery ledger](docs/project/evidence/p06-simulator-completion/delivery-ledger.md)
records **60 actual agents across ten logical waves**, six assignments per wave.

The checked-counter prerequisite was implemented at
[`9fd7eac20`](https://github.com/baabi-boo/AI-GPU/commit/9fd7eac203c77fa54c7af80fa0220ae09553cd55):
opt-in `SIMX_CHECKED_COUNTERS=1` guards counter sources and intermediate sums,
throws before an affected field wraps, and propagates failure through simulator
completion and public-runtime cleanup. Ordinary builds retain the exact
`uint64_t` alias. The [checked-counter contract](docs/designs/simx_checked_counters_v1.md),
[development audit](docs/project/p06-checked-counters-audit.md) and
[evidence packet](docs/project/evidence/p06-checked-counters/README.md) define
this scope; the earlier completion repair alone did not implement these guards.

The final implementation's [hosted governance run](docs/project/evidence/p06-checked-counters/hosted/governance-index.json)
passed **3,062 tests** at actual published `9fd7eac20`, with independent
original-log review. The earlier local run passed **3,043 tests** at `53f4ad08c`
(tree `80553bb237af44b187dd6d18178e851cd6671ec8`); published `a9227933c`
has that identical tree, with the local execution identity preserved. Including
later focused additions, **64 new focused methods** pass: 12 primitive, six
production-header, 27 runner, 14 workflow and five public-runtime methods.
The five public methods exercise **10 RAM/LLC cells** through the actual runtime
with controlled Processor/RAM components. They do not inject native model faults.
[Native run 45017731063, attempt 1](https://github.com/baabi-boo/AI-GPU/actions/runs/45017731063)
passed at `9fd7eac20`; the [independent original-artifact review](docs/project/evidence/p06-checked-counters/reviews/native-review.md)
confirms its behavior and source/build bindings. That checkpoint seeded
19 available selectors; the subsequent diagnostic continuation closes its
fourteen remaining backing-source gaps.

The [counter diagnostic audit](docs/project/p06-counter-diagnostics-audit.md) and
[evidence packet](docs/project/evidence/p06-counter-diagnostics/README.md) now
record **all 33 available selectors and all 40 backing components**, with the
12 unavailable L2/L3 rows unqueried. The corrected original
[run 45031746149](https://github.com/baabi-boo/AI-GPU/actions/runs/45031746149)
at `e5f152464dda5e488d6d1a030c1fcdc49b5a9701` passes seven model cases and six
public-runner cases: one boundary control plus five actual Processor/RAM public
modes. The public modes record ten actual context disposals and seven terminal
snapshots. Its separate [host governance receipt](docs/project/evidence/p06-counter-diagnostics/host/index.json)
passes **3,158 tests in 1,305.183 seconds**; that receipt excludes the later
offline replay and explicit source-inventory additions at `4268d2d5`.

The latest audited diagnostic [run 45034575685](https://github.com/baabi-boo/AI-GPU/actions/runs/45034575685)
at `4268d2d5d811063bb886cde7bd0e27e61a79c9b4` separately passes all **13 diagnostic
process cases**. Its [independent original-packet audit](docs/project/evidence/p06-counter-diagnostics/native/w10-native-checkpoint-audit.md)
matches all 270 model and 683 public source bodies to that immutable tree.
Model replay passes; public replay passes with the independently Git-pinned
683-source manifest, while the original fixed 676-name route rejects the
expanded packet. The separate [completed host receipt](docs/project/evidence/p06-counter-diagnostics/host/checkpoint-4268d2d/receipt.json)
for run `45034575638` records **3,312 executed tests in 1,811.712 seconds:
3,310 pass and two fail**, with no errors or skips. Two test isolation guards
mistook a current trusted helper for a recorded producer path when the checkout
pathnames coincided. The [test-only repair](docs/project/evidence/p06-counter-diagnostics/reviews/wave10/w10-replay-guard-review.md)
is independently reviewed and published at `142b2d6`, closing both F2 findings;
89 affected methods pass in 139.141 seconds. The subsequent
[clean local governance run](docs/project/evidence/p06-counter-diagnostics/host/local-clean-142b2d6/receipt.json)
at `142b2d6` passes **all 3,318 tests in 1,918.414 seconds on CPython 3.12.14**.
Independent review confirms four commands with exit 0, a clean detached checkout
before/after and 365 unchanged source records matching immutable Git. The
separate [retained retry receipt](docs/project/evidence/p06-counter-diagnostics/host/checkpoint-142b2d6/pending-receipt-20261122T165509Z.json)
lists hosted `45040805357` and native `45040805341` as queued at that checkpoint,
without executed results. The latest audited native diagnostic cases remain at
`4268d2d5`, whose original hosted failure is preserved.

The [conditional lifetime argument](docs/designs/simx_counter_lifetime_v1.md)
requires the managed caller's complete source/binary-bound lifetime premises.
The historical `57248e73` v1 original lacks per-run pending/reset observations;
the [new lifetime original](docs/project/evidence/p06-native-lifetime/README.md)
supplies those bounded observations without qualifying all 40 components.
The [dependency handoff](docs/project/p06-dependency-provenance-handoff.md) and
[qualification plan](docs/project/p06-mpm-qualification-plan.md) recorded three
obligations then unresolved: complete lifetime/pending balance, dependency
source-to-loaded-binary provenance, and independent complete counter
qualification. Cached product hashes alone do not prove compilation origin.

The next planned step at that checkpoint was to join independently reviewed
fresh dependency provenance and complete admission/validation rules to the
implemented lifetime witness in a fresh preflight before the unchanged
warm matrix: **24 processes, 792 launches and 25,344 exact output words**.
All seven claims remain false: `qualified`, `ready_for_warm`, `warm_execution`,
`full_warm_coverage`, `acceptance_claimed`, `phase_acceptance` and
`performance_acceptance`. **P06 and P06-T01 remain `in_progress`; P06-A02/A03
remain open.** Warm v1 stays unconditionally blocked by
`P06-WARM-RV64-MPM-HIGH-HALF`; the lifetime original and historical replay establish
no warm speedup.

**Completed P05-T01 — the bounded Python/custom-op bridge.**
[P05-A01 preserves the accepted copying binding](docs/project/evidence/p06-serial-workspace/a01-retained-binding.json).
[P05-A02](docs/project/evidence/p05-torch-replay/acceptance-torch.json) and
[P05-A03](docs/project/evidence/p05-torch-replay/acceptance-compatibility.json)
accept the independently reviewed installed **PyTorch 2.15.0+cpu / CPython
3.12.14 / Linux x86_64 / RV64 SimX** matrix at
[`c6fb039e`](https://github.com/baabi-boo/AI-GPU/commit/c6fb039e706e812b6b3f4d2a5db1828076fe50df).
Both formats cover the six declared matmul signatures and fixed `16 → 8 → 4`
model: **32 framework calls, 72 framework-route native launches and 216 distinct
recorded launches** including the separate native and plain-Python comparisons.
Packet copies and subsequent replay contribute no new launches.

The [audit](docs/project/p05-torch-replay-audit.md),
[compatibility matrix](docs/project/p05-torch-compatibility.md),
[original-artifact evidence](docs/project/evidence/p05-torch-replay/README.md)
and [inert replay handoff](docs/project/p05-torch-replay-handoff.md) retain exact
source/package identities, independent reviews, explicit failures and limits.
The reader checks retained bytes without running archived code or granting
acceptance; the separate criterion records make the source-scoped decision.
Use the [binding handoff](docs/project/p05-entry-handoff.md),
[API contract](docs/designs/python_binding_v1.md) and [package guide](python/README.md)
for the supported interface. This result establishes no autograd, training,
general framework device backend, Python RTL/XRT qualification or physical GPU
performance. The
[executor audit](docs/project/p04-executor-audit.md) preserves the unresolved
inherited tensor **267 → 283 DSP** area-gate failure.

**Earlier completed phase: P03 — native AI operator library (`complete`).**
The [v1 operator contract](docs/designs/ai_operator_contract_v1.md) now has a matching
device reader and managed matmul wrapper over the native runtime. Its six bounded
FP16/BF16 signatures passed **176 case executions, 352 launches and 14,336 exact
output-word comparisons** on SimX and native processor RTL. Actual RV32/RV64
lifecycle checks and all **1,669 host tests** passed; independent review accepts
[P03-A02/A03](docs/project/evidence/p03-managed-matmul/README.md).
The [handoff](docs/project/p03-operators-handoff.md) records the accepted scope and
ownership/error behavior used by the P04 contract.

**Completed milestone: P02 — tensor numerical contract (`complete`).**
P02-T01 is complete with [source-level P02-A01 evidence](docs/project/evidence/p02-numerics/acceptance.json).
[P02-A02 is accepted](docs/project/evidence/p02-wmma/acceptance.json) for matching
full SimX/native processor ordinary WMMA arithmetic and layout checks.
The full witnessed WGMMA matrix has finished with passing arithmetic, metadata
ordering and paired performance checks: 12 builds, 24 case executions, 48 launches
and 24,576 exact output-word comparisons.
[P02-A03 is accepted](docs/project/evidence/p02-wgmma/processor/acceptance.json)
after independent engineering and publication-integrity review, completing
P02-T02 and P02; see the
[WGMMA handoff](docs/project/p02-wgmma-handoff.md).
The accepted P01 clean-build (`A01`) and native numerical (`A02`) results now
unlock software/RTL development without waiting for a vendor FPGA emulator.
**P01 remains `blocked` on `A03`**, and that proof is required before the
physical-FPGA stage (P07) can close. The baseline tooling is implemented. Its
accepted historical
six-case FP16/BF16 GEMM and TF32 attention matrix passed on SimX and native
processor RTL, and its fresh generated-build check passed. [P01-A01](docs/project/evidence/p01-build.json)
and [P01-A02](docs/project/evidence/p01-native.json) are accepted after independent
review. [P01-A03](docs/project/evidence/p01-xrt-blocked.json) remains blocked by
missing qualified vendor XRT `hw_emu` tools/platform.
The authoritative [status](docs/project/status.md) and
[phase gates](docs/project/roadmap.json) separate implementation from acceptance;
P00, P02, P03, P04 and P05 are complete, P01 is blocked, P06 is in progress,
and P07–P11 are not started.

## Start here

- Understand the goal: [project charter](docs/project/charter.md).
- See the development sequence: [roadmap](ROADMAP.md).
- Build on the accepted native operators: [P03 handoff](docs/project/p03-operators-handoff.md)
  and [operator manifest](ci/project/p03_operator_manifest.json).
- Inspect the accepted [P04 tiny-model contract](docs/designs/tiny_mlp_fixture_v1.md),
  [manifest](ci/project/p04_model_manifest.json) and
  [source qualification](docs/project/evidence/p04-fixture/README.md), then follow the
  [executor packet](docs/project/evidence/p04-executor/README.md),
  [executor plan](docs/project/p04-executor-plan.md) and [phase guide](docs/project/phases/p04-inference.md).
- Review the accepted WGMMA results:
  [WGMMA handoff](docs/project/p02-wgmma-handoff.md) and
  [P02-A03 evidence](docs/project/evidence/p02-wgmma/processor/README.md).
- Review the accepted ordinary processor checks: [WMMA handoff](docs/project/p02-wmma-handoff.md)
  and [P02 WMMA evidence](docs/project/evidence/p02-wmma/README.md).
- Read the earlier contract checkpoint: [P02 numerical handoff](docs/project/p02-numerics-handoff.md)
  and [A01 evidence](docs/project/evidence/p02-numerics/README.md).
- Continue with the [qualified warm handoff](docs/project/p06-qualified-warm-handoff.md)
  and its [execution runbook](docs/project/evidence/p06-qualified-warm/runbook.md).
  Earlier prerequisites remain in the
  [dependency provenance handoff](docs/project/p06-dependency-provenance-handoff.md),
  [native lifetime packet](docs/project/evidence/p06-native-lifetime/README.md),
  [counter qualification plan](docs/project/p06-mpm-qualification-plan.md),
  [diagnostic audit](docs/project/p06-counter-diagnostics-audit.md),
  [evidence packet](docs/project/evidence/p06-counter-diagnostics/README.md) and
  [handoff](docs/project/p06-counter-diagnostics-handoff.md). The
  [checked-counter contract](docs/designs/simx_checked_counters_v1.md) retains
  the underlying guard's separate scope.
  The [simulator completion audit](docs/project/p06-simulator-completion-audit.md),
  [contract](docs/designs/simulator_completion_v1.md) and
  [source-bound verification packet](docs/project/evidence/p06-simulator-completion/README.md)
  retain that prerequisite's separate scope.
  The [transport handoff](docs/project/p06-mpm-transport-handoff.md) and
  [transport evidence](docs/project/evidence/p06-mpm-transport/README.md) retain
  the earlier counter repair's separate scope.
  The [reviewed workspace packet](docs/project/evidence/p06-warm-workspace/README.md),
  [warm measurement contract](docs/designs/warm_workspace_benchmark_v1.md) and
  [accepted cold baseline](docs/project/evidence/p06-baseline/README.md) retain
  their separate scopes; [status](docs/project/status.md) and
  [backlog](docs/project/backlog.md) track the open gates.
- Use the accepted framework scope: [P05 binding handoff](docs/project/p05-entry-handoff.md)
  and [original-artifact replay](docs/project/p05-torch-replay-handoff.md).
- Reproduce the accepted baseline: [P01 baseline runbook](docs/project/p01-baseline-runbook.md).
- Follow current supplemental work: [P01 tensor-oracle hardening](docs/project/p01-tensor-oracles.md)
  and its [evidence index](docs/project/evidence/p01-tensor-oracles/README.md).
- Follow earlier supplemental local coverage: [P01 local qualification](docs/project/p01-local-qualification.md)
  and [handoff](docs/project/p01-local-qualification-handoff.md) cover vendor-free
  full-AFU `xrtsim` and focused unit checks; vendor `hw_emu` remains a separate
  P01-A03 requirement, not an entry requirement for P02.
- Review the earlier compiler-record tooling checkpoint:
  [compiler-record handoff](docs/project/p01-compiler-records-handoff.md); the
  accepted numerical baseline remains in the [P01 handoff](docs/project/p01-handoff.md).
- Check retained evidence: [packet verification guide](docs/project/p01-packet-verification.md) and [packet continuation handoff](docs/project/p01-packet-handoff.md).
- Inspect vendor preparation inputs: [hw_emu runbook](docs/project/p01-hwemu-runbook.md), [manifest contract](docs/project/p01-hwemu-manifest.md) and [preparation handoff](docs/project/p01-hwemu-handoff.md).
- Use the prepared-artifact execution route: [vendor XRT guide](docs/project/p01-xrt-integration.md).
- Begin contributing: [developer guide](docs/project/developer-guide.md), [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md).
- Find everything else: [project documentation](docs/project/index.md) and [technical documentation](docs/index.md).

## What exists, and what must be built

The inherited [Vortex](https://github.com/vortexgpgpu/vortex) source provides a
substantial foundation. The [baseline audit](docs/project/baseline.md) identifies
the exact starting revision and evidence boundaries.

| Area | Current building blocks | AI-GPU development work |
|---|---|---|
| Compute | RISC-V parallel cores; WMMA/WGMMA tensor units and structured sparsity | Reproduce a supported native configuration and prove its numerical behavior |
| Memory and platform | Caches, shared memory, asynchronous tile copies and FPGA integration | Measure useful data movement, usable external memory and real-board behavior |
| Software | Accepted bounded matmul library, fixed tiny-model execution, copying Python binding and scoped PyTorch custom operators; existing OpenCL/basic HIP routes | Preserve explicit placement/lifetimes and independently qualify any expanded framework scope |
| Verification | Simulators, RTL tests and regression catalogs | Attach reproducible results to every claimed capability and preserve inherited gates |

Source presence is not a fresh passing test. Tensor acceleration is not enabled
in the inherited default configuration, and format definitions do not establish
support on every arithmetic backend. Existing graphics and ray-tracing sources,
tests, licenses and illustrations remain preserved.

The current HIP route does not expose Vortex-specific tensor intrinsics, so the
first model uses the existing **native kernel and runtime path**. A new HIP
compiler is not its prerequisite. The accepted PyTorch custom-op bridge has a
bounded eager inference scope; a complete framework device backend remains
separate work.

## The first model milestone

Run one small, fixed, redistributable AI model through native operators. Compare
its intermediate layers and final output against a frozen CPU reference, and
retain traces proving where each accelerated operation executed. Unsupported
operations must be explicit; silent CPU fallback cannot satisfy an accelerator
claim. P04 now satisfies this milestone for the fixed MLP and the accepted
SimX/native processor RTL configuration.

Then reproduce the workload on a selected physical FPGA: a reconfigurable chip
that lets the design be tested before manufacturing a custom chip. Real memory,
host transfers and measured behavior are P07 obligations. No board, memory
capacity, clock speed, process node or manufacturing order is approved by this
README.

## Development roadmap

The plan contains **12 phases and 36 acceptance gates**. Each phase has an owner
role, dependencies, work packages, deliverables, required evidence and stop rules.
Exact dependencies and completion records live in the
[machine-readable roadmap](docs/project/roadmap.json); see [ROADMAP.md](ROADMAP.md)
for the full reader-facing guide.

| Phases | Outcome to earn |
|---|---|
| P00–P02 | An auditable project, reproducible baseline and verified tensor arithmetic contract |
| P03–P05 | Reusable AI operators, end-to-end tiny-model inference and a tested Python/custom-op route |
| P06–P08 | Measured optimization, a physical FPGA prototype and a hardened experimental release |
| P09 | Separately demonstrated training and multi-device research |
| P10–P11 | Approved ASIC feasibility, then funded manufacturing and measured silicon bring-up |

P09 is not a prerequisite for a bounded inference ASIC. P10/P11 require qualified
hardware/IP/foundry work and explicit human funding and manufacturing decisions;
simulation or a generated layout file cannot replace them.

## Quick start: lightweight repository checks

For a new checkout, use authorized access to this repository's existing `master`
branch. Python 3.12 matches the lightweight CI environment. Use Linux, Python's
standard library and Git. The full unit suite also needs a native C++17 compiler
with UBSan support/runtime libraries and at least 1 GiB free temporary storage
for bounded tensor host-oracle checks. GPU toolchains and initialized submodules
are not required.

```sh
git clone --branch master https://github.com/baabi-boo/AI-GPU.git
cd AI-GPU
python3 ci/project/preflight.py --tier governance
python3 ci/project/check_project.py
python3 -m unittest discover -s ci/project -p 'test_*.py'
```

These commands inspect prerequisites, validate project metadata/links/evidence,
and test the governance tools and bounded tensor host oracles.
**They do not build or run the GPU.** Missing GPU
dependencies are reported separately. Follow the [developer guide](docs/project/developer-guide.md)
before downloads or execution: approve a disk/RAM/job budget, use pinned tools
and separate build directories, and start with bounded cases. Do not begin with
an unrestricted toolchain install or full synthesis sweep.

## P02 numerical contract and processor milestones

The contract and A01 results below preserve the original numerical checkpoint;
the subsequent ordinary WMMA and WGMMA processor results follow it.

The [v1 specification](docs/designs/tensor_numerics_v1.md) defines native TFR
FP16/BF16-to-FP32 arithmetic for a fixed four-product unit profile. Its
[machine manifest](ci/project/p02_tensor_contract.json) binds 98 deterministic
fixtures to an independent integer/rational producer and strict bit comparisons.
The contract describes the fixed alignment window, RNE rounding, cancellation,
input subnormals, signed output flush-to-zero, infinities and canonical NaNs.
It does not promise an exact real dot product or universal IEEE behavior.

The runnable [p02-tfr profile](profiles/p02-tfr.json) also freezes one core,
four warps of four threads, native TFR/STD arithmetic and the ordinary
`8 x 4 x 8` WMMA tile. Twenty independently generated
[matrix-layout fixtures](ci/project/fixtures/p02_layout_v1.json) define compact
row-major A, column-major B and row-major output across single and multiple
tiles. Their source-level checks do not claim that those matrices ran on a GPU.

The [unit harness](hw/unittest/tcu_contract/main.cpp) checks those constants on
native TFR RTL and separately on the production model function. Its enable-stall
checks cover the leaf pipeline. Native WMMA/WGMMA C++ contexts now reject input
formats absent from the compiled TFR configuration; this compile-boundary check
does not create a hardware trap for unsupported raw instructions.

Formal validation used clean source
[`a25321496d802f43830c1658487f1adf79c838c3`](https://github.com/baabi-boo/AI-GPU/commit/a25321496d802f43830c1658487f1adf79c838c3):

| Check | Observed result | Scope |
|---|---|---|
| Full offline suite | 1,343 tests passed; zero failures, errors or skips | Project tooling, source contracts and host model-function checks |
| Native TFR leaf | 98 dense cases and the same 98 stalled cases passed; 306 hold checks passed | Exact-bit direct FEDP RTL, without DPI arithmetic |
| Production model function | 98 cases passed | Host `TfrFedp`; full SimX processor execution remains separate |
| Actual RISC-V API matrix | 47 cases passed: 17 positive compilations and 30 intended rejections | Both WMMA and WGMMA contexts, 94 context checks |
| Existing native kernels | Four FP16/BF16 WMMA/WGMMA objects compiled | Compile-only; WGMMA overrides are outside the ordinary profile |

The [evidence packet](docs/project/evidence/p02-numerics/README.md) preserves
the initial stall-context failure and the first clean profile-build failure,
their corrections, independent reviews and exact source/tool/configuration
identities. The profile build now passes resolved enum selectors to C++ while
preserving raw disabling and diagnostic flags. Production arithmetic, inherited
goldens and accepted P01 tolerances remain unchanged.

```sh
python3 ci/project/p02_fixture_oracle.py --check
python3 ci/project/p02_layout_fixture_oracle.py --check
python3 -m unittest discover -s ci/project -p 'test_p02_*.py'
```

The subsequent [P02-A02 record](docs/project/evidence/p02-wmma/acceptance.json)
binds ordinary WMMA processor validation to clean source
`58faf6d68879e1db92122df493172eab59c02458`: 88 cases, 176 case/backend
executions, 352 launches and 14,336 exact output-word checks passed. The scope is
RV64 FP16/BF16-to-FP32, initial C = +0, K = 8 or 16 and the `8 x 4 x 8` tile,
using native TFR tensor and STD scalar floating-point paths with integer DPI
helpers still present. The separate API matrix met 47 expectations in 94
contexts, including 30 intended compiler rejections.

The first 1,448-test offline run retained one source-contract failure. A
reporting-only child restores the legacy host report; its full-suite rerun and
new-host fixture revalidation passed at `c9cf9ba`: 1,448 offline tests and
352 repeated launches with 14,336 exact word comparisons; see [status](docs/project/status.md).
The [WMMA handoff](docs/project/p02-wmma-handoff.md) separates those checks from
the formal processor result.

The completed [WGMMA processor packet](docs/project/evidence/p02-wgmma/processor/README.md)
uses clean source `4af2307e57202c1269e20f893267a5583ad3cba0`: all 113 commands,
12 backend/configuration builds, 24 case executions, 48 launches and 24,576 exact
output-word comparisons passed. All 12 performance pairs have exact instruction
counts and cycle differences within the unchanged 5% bound; the largest observed
difference is 1.356484%. The two sparse RTL cases record 64 completed metadata
transactions, all with observed waits. The separately reviewed
[native unit](docs/project/evidence/p02-wgmma/unit/README.md) retains its original
`9006939` execution: 392 accepted/committed transactions and 3,072 checked words.
Its forced compute-pressure case is dense NRC16 RS; sparse forced compute
pressure is unclaimed.

The corrected offline verifier validates 1,103 retained packet files against the
independently supplied report digest. Independent engineering and publication
reviews support the [P02-A03 acceptance](docs/project/evidence/p02-wgmma/processor/acceptance.json),
completing P02-T02 and P02. P01-A03 remains blocked and required before P07.

## P03 accepted native operators

**P03-T01 is complete and P03-A01 is [accepted at source scope](docs/project/evidence/p03-operators/acceptance.json).**
The frozen implementation passed all 1,636 offline tests; four actual RV32/RV64
object compilations passed separately. [Evidence and source mapping](docs/project/evidence/p03-operators/README.md)
keep those historical source checks distinct from the later accepted device
execution and lifetime results.

The [internal C++17 planner](sw/runtime/ai/contract.h) validates FP16/BF16-to-FP32
matmul for exactly `(M,N,K) = (8,4,8), (8,4,16), (16,8,16)`. It checks tensor
shape, layout, strides, allocation extents and permissions, device/profile
identity, alignment, overflow and overlapping accessed ranges. Rejections leave
the caller’s output unchanged. A separate encoder produces a versioned 56-byte
little-endian argument block with checked 32/64-bit address representation.

The pure planner still reports `execution_available=false`. The separate
[managed wrapper](sw/runtime/ai/runtime.h) now supplies owned allocations,
transfers, dispatch and completion, and the [device reader](sw/kernel/ai/matmul.cpp)
consumes the shared argument bytes. The trusted runner binds the actual compiled
profile and module to each launch; a timeout retains in-flight resources.
GEMV, reductions, softmax, normalization, activations, conversions and attention
are explicitly unavailable in the [manifest](ci/project/p03_operator_manifest.json).
**P03-T02 and P03 are complete** after the clean-source matrix and independent
review. [P03-A02](docs/project/evidence/p03-managed-matmul/acceptance-numerics.json)
accepts the four SimX/native-RTL format builds and exact arithmetic checks;
[P03-A03](docs/project/evidence/p03-managed-matmul/acceptance-lifecycle.json)
accepts twelve actual lifecycle groups in each of RV32/RV64 SimX, with host mocks
separately scoped. The [packet](docs/project/evidence/p03-managed-matmul/README.md)
retains raw results, compiler records, source identities and earlier failed or
interrupted attempts. See the [handoff](docs/project/p03-operators-handoff.md).

```sh
python3 -m unittest discover -s ci/project -p 'test_p03*.py'
```

## P01 supplemental tensor-oracle hardening

The [tensor-oracle guide](docs/project/p01-tensor-oracles.md) covers class-aware
nonfinite comparison, overflow-safe ULP distances, FP32 accumulator bit preservation,
independent FP16/BF16 fixtures and modular integer reference arithmetic. Strict
CLI validation rejects empty or disabled-format selections, and selected random
cases replay the full run's input stream. The
[evidence index](docs/project/evidence/p01-tensor-oracles/README.md) binds results to source.

Matrix/full-suite source: `ca8686d668ed9f2ff733ce7e3c12dd458b9776d8`; native matrix: **pass — nine builds, 62 commands and 95 CLI checks**;
full tooling suite: **1,272 tests passed, zero failures/errors/skips in 336.269 seconds**. This is supplemental P01 evidence;
the later staging decision opened P02 without accepting P01-A03.

## P01 baseline implementation

The [frozen RV64 matrix](ci/project/p01_baseline.json) pairs FP16 and BF16 GEMM
and a small TF32 attention workload on SimX and processor RTL. It explicitly
selects TFR tensor and STD scalar arithmetic, preserving the existing numerical
references and tolerances. The [toolchain lock](ci/project/p01_toolchain.lock.json)
identifies the minimal immutable tool bundles; the
[bootstrap](ci/project/baseline_bootstrap.py) verifies their identities, and the
[runner](ci/project/baseline.py) retains configuration hashes, command results,
bounded logs and failure checkpoints.

Follow the [runbook](docs/project/p01-baseline-runbook.md) for preparation and
execution. The historical reviewed baseline delivery records 346 passing
tooling/governance tests; that count describes its recorded revision, and those
tests do not establish a numerical baseline. The attention kernel uses
shared-memory operands for both GEMMs; its original matrix prose is corrected
by the [operand coverage erratum](docs/project/evidence/p01/attention-operand-erratum.md).
P01 also requires full XRT `hw_emu` integration; unavailable vendor tools or a
missing platform remain an explicit blocker to phase closure. A supplemental
16-point integer demo passed through the full-AFU vendor-free `xrtsim` model;
that result does not close the vendor-emulation gate.

The offline [packet verifier](docs/project/p01-packet-verification.md) checks
retained evidence without running a GPU. Use `verify` and `seal` for original
bytes, or explicit `verify-export` for a published derivative. From the source
root, check the published native and clean-build packets together with:

```sh
python3 ci/project/check_baseline_packets.py
```

This consistency check is also part of Project Governance CI. It retains
`phase_complete: false` and does not prove original log bytes or their redaction
relationship. The [continuation handoff](docs/project/p01-packet-handoff.md)
tracks the packet implementation's validation, independent review and publication
state separately from the accepted execution evidence.

## P01 vendor hardware-emulation preparation

The read-only [hwemu.py](ci/project/hwemu.py) `inventory` and `plan` commands
report prerequisites and check a strict input manifest. Planning checks source
and submodule state, an existing generated build, file identities, the retained
build receipt and declared resource bounds. It launches no workload and does
not enforce execution budgets. A `planned` result describes one candidate
integer smoke; it keeps execution, launch readiness, vendor qualification and
P01-A03 acceptance unearned. Follow the
[runbook](docs/project/p01-hwemu-runbook.md) and
[manifest contract](docs/project/p01-hwemu-manifest.md).

The XRT INI now references the actual `sw/runtime/xrt/xsim.tcl` hook and uses
lean tracing defaults. Waveform collection requires an explicit debug
configuration and `VORTEX_XRT_WAVEFORM=1`. These source changes establish no new
GPU, vendor-emulation or physical-device result. The next action is to qualify a
vendor release/platform, retain an actual matching build packet, then review
and execute the DMA/launch/completion smoke under bounded supervision. P01-A03
remains blocked; P02 was `not_started` at that earlier checkpoint. The
[preparation handoff](docs/project/p01-hwemu-handoff.md) records this continuation.

### Prepared-artifact execution runner

The separate [vendor integration runner](ci/project/xrt_baseline.py) implements
a prepared-artifact P01-T05 execution route. It checks a pinned platform, vendor
runtime, matching emulation artifacts and a strict reviewed build receipt,
creates a fresh host/kernel build, then runs the fixed 16-point integer demo
through XRT `hw_emu`. It records bounded commands, configuration and reference
results while keeping acceptance separate. The
[guide](docs/project/p01-xrt-integration.md) explains its manifest and budgets.
Inspect local prerequisites without invoking vendor tools with:

```sh
python3 ci/project/xrt_baseline.py probe
```

The two routes have separate manifest, receipt and report schemas, even though
both use `schema_version: 1`. There is no automatic adapter or promotion from
a preparation plan to execution. `xrt_baseline.py` requires its own independently
reviewed inputs and constructs fixed commands instead of consuming a `hwemu.py`
candidate.

The shared [compiler-record validator](docs/project/p01-compiler-records.md)
resolves the preparation planner's compiler-glob follow-up and strengthens the
execution runner. Runtime, kernel and host records must each establish the
frozen configuration; an apparent definition consumed as an include operand
does not count. The kernel must select the exact RV64 ISA/ABI, and the linker
must select the generated runtime. Ambiguous shell syntax and unsupported
record separators are rejected before launch.

The clean implementation checkpoint `f11190c87778ef049237650bbba4234ca62026b2`
passed **1,120 tooling tests, with zero failures, errors or skips**, including
real compiler-preprocessor checks, fresh Make-generated stamps, launch-blocking
regressions and helper-snapshot checks. The
[verification record](docs/project/evidence/p01-compiler-records/verification.json)
and [handoff](docs/project/p01-compiler-records-handoff.md) retain the tested
identity and evidence boundaries. These tooling results establish no new GPU
or vendor-emulation execution.
The identical source tree is published as
[`623544c`](https://github.com/baabi-boo/AI-GPU/commit/623544cdd51f9c70a4e2fcef29ed3b56d8cce3fe).

Missing prerequisites produce a blocked result and nonzero exit. The development
environment lacks the required vendor installation and platform artifacts, so
this earlier tooling delivery did not close P01-A03 or begin P02 qualification;
the subsequent staged-entry decision is recorded in [ADR-004](docs/project/decisions.md#adr-004--staged-native-development-entry-with-vendor-integration-retained).

## Evidence and engineering rules

- Keep source inspection, simulation, native RTL verification, physical FPGA
  measurements and silicon measurements distinct. DPI software arithmetic and
  XRT `hw_emu` are not proof of a physical native accelerator.
- Freeze numerical and benchmark contracts before measurement; retain failures,
  exact revisions/configurations, commands, logs, hashes and limitations.
- Preserve existing tests, tolerances and golden data. Use independent review
  where required; update status and the next action with every milestone.
- Commercial GPU names in inherited simulation profiles are configuration labels,
  not evidence that AI-GPU matches those products.

| Engineering topic | Guide |
|---|---|
| Scope and traceability | [Requirements](docs/project/requirements.md), [decisions](docs/project/decisions.md), [risks](docs/project/risks.md) |
| Implementation direction | [Architecture](docs/project/architecture.md), [software](docs/project/software.md), [hardware](docs/project/hardware.md) |
| Development configuration | [Unqualified native AI profile](docs/project/configurations.md); no global default or hardware qualification changes |
| Qualification | [Acceptance](docs/project/acceptance.md), [verification](docs/project/verification.md), [benchmarks](docs/project/benchmarks.md), [evidence format](docs/project/evidence/README.md) |
| Safe delivery | [Release policy](docs/project/releases.md), [security policy](SECURITY.md), [review policy](docs/review/code-review-policy.md) |
| Repository operation | [CI contract](docs/project/ci-contract.md), [maintainer checklist](docs/project/maintainer-checklist.md), [changelog](CHANGELOG.md) |

## Repository map

`hw/` contains hardware sources and implementation flows; `sw/` contains kernel,
runtime and driver code; `sim/` contains simulators; `tests/` and `ci/` hold tests
and automation. `profiles/`, `VX_config.toml` and `VX_types.toml` configure the
machine. `docs/project/` holds plans and evidence; `docs/designs/` describes the
inherited implemented subsystems. See the [codebase guide](docs/codebase.md).

## License and upstream credit

AI-GPU builds on the work of the [Vortex contributors](https://github.com/vortexgpgpu/vortex)
under [Apache License 2.0](LICENSE), with third-party licenses and notices retained.
The original illustration above is preserved; it is a design illustration, not
a photograph or proof of manufactured AI-GPU hardware.

Foundational research: B. Tine et al., *Vortex: Extending the RISC-V ISA for GPGPU
and 3D-Graphics*, MICRO-54 (2021), pp. 754–766,
[doi:10.1145/3466752.3480128](https://doi.org/10.1145/3466752.3480128).
See the [upstream website](https://vortexgpgpu.github.io/index.html) and
[technical references](docs/references.md). Historical upstream results are not
measurements of this fork.
