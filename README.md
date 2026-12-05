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

### Wave 15 replay checkpoint (2026-12-05 UTC)

**Opt-in ordinary two-die trace:** The [standalone planner, capture runner and passive verifier](hw/dv/noc_coherence/sim/ordinary_result/README.md) leave the seven default benches unchanged. Two independent clean local Verilator captures on the [same source revision](https://github.com/baabi-boo/AI-GPU/commit/9fbcd31fc16132b7843f129575b7cbd4a43170b3) produced identical trace files. Separate verification accepted 258 measured edges under v2 in each run, with two stalled grant edges and all eight final data words checked. All 31 host-only tests passed. The historical 160-edge result remains rejected. This is repeatability for the ordinary case only; retry, complete Wave 15 replays and hosted qualification remain pending.

**Stock DV launcher fix:** The runner keeps the selected Verilator executable and its original flags, but does not forward its selector into Verilator’s child environment. All 21 focused host tests passed. On the [tested source revision](https://github.com/baabi-boo/AI-GPU/commit/a75600e7e3194ad8bfd9e3588e6e2b4fd07c9691), native router lint passed and four separately rebuilt stock simulations passed: router 3,531/3,531, mesh 481/481, L2 datapath 361/361, and UCIe link 1,593/1,593. These are four distinct default targets, not a full seven-target replay or independent assertion activation.

**Current stock formal checks:** Three fresh local stock harnesses passed separately. Link state passed 20 bounded assertion steps and reached all 13 authored covers within 28 steps. XY routing passed four bounded assertion steps and reached all 12 authored covers at exact frame five. VC credit passed six bounded assertion steps and reached all nine authored covers: eight at frame six, one at its existing frame-eight bound. The full six-harness suite and hosted qualification remain open.

**Passive retry fixtures:** An [optional host-only checker](hw/dv/noc_coherence/sim/ordinary_retry/README.md) checks that synthetic observations contain an accepted replay, preserve transaction order and deliver each expected result once within a bounded capture. All 33 local tests passed, including negative controls for replay offers without accepted replay and a second request arriving too late. The checker does not run or stimulate RTL, change the seven default benches or qualify a real retry. A fresh native trace with independently bound transfer and endpoint observations remains needed.

**Bounded L2 evidence:** Twelve separate original datapath properties now have individual five-frame proof results and separate native guard examples. The latest full old-sector return passed its bounded check, and a separate native activation matched the entire captured 512-bit sector for an all-zero example. This does not establish varied-payload coverage, an aggregate L2 proof or full Wave 15 qualification.

**Leaf synthesis:** All eight stock Wave 15 leaf targets completed fresh local Yosys/Slang synthesis, explicit post-synthesis checks and final top-module statistics on the same tested source revision. These are leaf-level structure checks, not full-chip synthesis, timing, formal assertions, or functional results.

**Warm admission and readiness test fixtures:** Only the designated synthetic tests now select pinned warm measurements for their temporary source trees. Current helpers, proofs and prerequisites retain their original identity, and a failed fixture load cannot fall back to a current-source copy. All 25 focused tests passed locally. The real current-source checks remain unchanged and still reject newer SimX sources against the frozen proof. This does not qualify the live source or pass hosted Governance.

**Counter admission test fixtures:** The two counter admission test classes explicitly stage historical measured inputs in temporary synthetic trees, while keeping the current proof, helper and prerequisite identities intact. The default fixture and all real admission and readiness checks are unchanged. All 33 focused tests passed locally, including rejection controls. The unchanged current-source checks still reject SimX source drift. This is not fresh qualification or a hosted Governance pass.

**Two-die simulation host refactor:** The stock stress test now shares a tick helper that keeps required queue and bridge updates separate from optional observation. A fresh local Verilator 5.050 build and run of the unchanged stock scenario passed all 150 checks in 4,018 cycles. The stock entry point and default seven-test suite are unchanged. This verifies the stock path only, not the opt-in ordinary bridge, a second replay, or hardware qualification.

**MOESI formal cover inventory:** Before issuing native cover queries, the runner now binds all 13 original MOESI cover statements to their own sampled signals and rejects missing or ambiguous mappings. The authored frame-six queries, ten-frame assertion bound and assumptions are unchanged. All 25 focused tests passed locally, and the mapper accepted all 13 sites in a retained native model. Separate original frame-six runs verified four witnesses and seven no-model results; two interrupted results earned no credit. Those cover queries are not a hosted check pass. A separate fresh local run completed all ten bounded assertion steps with 30 compiled obligations and all 22 original assumptions per frame. The cover verdict remains separate and is not passing.

**Formal file-list portability:** The tracked generated-header include list now has a text filename so the existing clean RTL handoff exporter audits and includes it. Its two lines and include behavior are unchanged. All six exporter checks and the focused formal tests passed locally; this is not a hosted Governance pass or hardware sign-off.

**Historical Governance test fixtures:** The synthetic P06 counter and warm replay tests now read pinned historical inputs instead of mixing them with the current checkout. The reader verifies all 69 source identities per profile, and any file that is also an actual executing helper must still match its current checkout bytes. This changes test fixtures only. Current-source admission, readiness and release checks remain unchanged and still reject the newer SimX source against the frozen proof. Across focused local runs, all 39 historical replay cases and nine fixture tests recorded successful outcomes. This is not fresh measurement, hosted Governance approval, or Wave 15 qualification.

**Native formal assertion receipts:** The Yosys SAT runner now requires a complete, mode-specific bounded proof transcript and records the frames that actually passed. Missing, truncated, or ambiguous transcripts receive zero accepted frames. This checks transcript consistency, not independent authentication of the compiled property inventory. A fresh local Yosys 0.69 run on the XY routing harness accepted all four base-case frames and reached all 12 covers at frame five. Twenty focused tests passed, including live reachable and impossible-cover controls. This is one bounded harness; it is not hosted CI, full Wave 15 qualification, or an unbounded proof. SMTBMC and cover checking are unchanged. The helper now carries the repository’s Apache-2.0 SPDX header; the 680-file clean-IP scan and all 20 focused tests passed locally after adding it. Hosted Governance is not yet clear. See [native assertion receipts](hw/dv/noc_coherence/formal/NATIVE_ASSERTION_RECEIPTS.md).

**[PR #13](https://github.com/baabi-boo/AI-GPU/pull/13) candidate, tested at [`1dcd0ae`](https://github.com/baabi-boo/AI-GPU/commit/1dcd0ae9a0c4dd6426a6232880500d15500cf7a0):** Six of seven assertion-enabled Verilator benches passed locally on this commit: router (3,531/3,531), 2×2 mesh (481/481), L2 datapath (361/361), UCIe link (1,593/1,593), P2 integration (64/64) and two-die stress (150/150 at 4,018 cycles). All eight individual modules passed generic Yosys synthesis checks. These checks do not establish full-chip synthesis, timing or hardware performance.

This checkpoint does not credit a same-commit `moesi_coherence` pass. The earlier classifier-only test below is preserved as historical evidence; the cache-coherence changes in [draft PR #10](https://github.com/baabi-boo/AI-GPU/pull/10) are not part of this commit, and a cross-address replacement case remains unresolved. Wave 15 remains in progress: cache coherence, full formal proofs and cover witnesses, repeatable candidate replays and independent review remain open. The test totals above are local evidence for the pinned source commit, not GitHub CI approval.

**VC credit formal coverage update:** The virtual-channel credit harness now binds each of its nine authored cover sites to its original source predicate and requires all nine witnesses. Eight sites keep frame six; only the clean credit-empty site uses frame eight, allowing the post-reset counter to drain and the monitor to sample that state. The assertion bound remains six. Separate native Yosys stages verified the six-step assertion terminal and all nine witnesses on the unchanged cover model. Thirteen local parser/runner tests passed; the opt-in native test was not run in that unit suite. This is staged solver evidence, not a completed end-to-end runner report, hosted CI, or full Wave 15 qualification.

**Verification runner configuration:** The simulation and lint runner accepts an explicit generated-header directory via `--config-dir`. It rejects missing headers and, for simulation, rejects header locations that a selected build cleanup could remove. Omitting the option preserves the previous commands. Sixteen focused test groups passed. Local assertion-enabled simulations using the explicit option passed 3,531/3,531 router checks and 481/481 checks on the 2×2 mesh (resumed compilation). No RTL changed, and this does not count as a fresh run of all Wave 15 benches.

**Optional nominal replay for the router and P2:** After building either target, the [receipt helper](hw/dv/noc_coherence/sim/nominal_receipt/receipt_run.py) can run that trusted executable again. It requires its expected SHA-256, saves stdout and stderr separately, and rejects a nonzero exit, missing or duplicate footer, unexpected output, or timeout. This checks one replay, not the original build or assertion coverage: both benches print a literal `SVA_FAILURES=0`. Keep the paired P2 assertion canary and all CI gates. To run locally on Linux with Python 3.10+, set `TARGET` to `noc_router` or `p2_sva_integration`, `BUILD` to the build root, `SHA256` to the trusted digest of `$BUILD/$TARGET/sim_$TARGET`, and `OUT` to a new directory outside that build:

```sh
python3 -B hw/dv/noc_coherence/sim/nominal_receipt/receipt_run.py \
  --target "$TARGET" --build-dir "$BUILD" --binary-sha256 "$SHA256" --out-dir "$OUT"
```

Accept only a zero helper exit and `VALID_NOMINAL_FOOTER` in the new `receipt.json`. By default the check and cycle counts must be positive; add `--pin-counts` to require the historical router (3,531/4) or P2 (64/1,218) pair. The synthetic controls can run from a read-only checkout; set `TMPDIR` to a writable location that allows executing the fixture binaries. Run them with `python3 -B -m unittest discover -s hw/dv/noc_coherence/sim/nominal_receipt`.

**P2 assertion activation update:** A paired negative control now checks the integrated simulated deadlock assertion. Normal traffic passed 64/64 checks at 1,218 cycles. With an intentionally short QoS starvation limit, the simulated alarm appeared at cycle 23 and the exact named assertion stopped the simulator. The new checker rejects a run with assertions disabled, unrelated failure or malformed output; seven parser test groups passed. This witnesses one active monitor, not actual design deadlock, full assertion coverage or a silicon result.

**XY routing formal coverage update:** The runner retains its four-step bounded assertion check and evaluates all 12 authored covers at frame five. The unmodified four-frame cover run reached 8/12; the updated runner passed the same four-step assertions and reached 12/12 at the later sampling edge. Nine focused parser and runner tests passed. No RTL or assumptions changed; this is one bounded harness, not a five-step assertion proof or Wave 15 qualification.

**Formal replay update:** The Wave 15 runner now labels each Yosys SAT cover query and records its individual solver result. Missing, truncated or ambiguous output cannot produce a passing cover count. It also accepts an explicit generated-header directory via `--config-dir`, avoiding a machine-specific path. Eight local tests passed with native Yosys/Slang, including an intentionally unreachable cover that was correctly rejected. The L2 harness reached 10/10 cover conditions at depth 5, but its separate assertion job timed out at that depth. This is a reporting and portability change, not formal qualification.

**Two-die framing update:** The NoC collective classifier now distinguishes a native single-flit tree request from an ordinary split coherent tensor request. An assertion-enabled Verilator 5.050 test of the classifier-only RTL change passed 150/150 dual-die stress checks at 4,018 cycles (the baseline failed the alert check, 149/150). A focused regression passed 20/20 versus 13/20 on the original classifier; genuine tree and multicast traffic and the timeout watchdog still work in the directed test. The stress bench footer does not independently prove SVA activation. Wave 15 qualification remains open, including formal and cache-upgrade cases.

**Link regression update:** The wraparound stimulus now advances the actual wire sequence, injects one CRC fault, and checks sequence and acknowledgment progression during replay. A clean-generated local Verilator 5.050 build of the updated testbench passed 1,593/1,593 checks in 2,458 cycles: all 796 slots arrived exactly once, wire sequences 254/255/0/1 appeared twice each, acknowledgments crossed wrap while replay was active, and final replay occupancy was zero. No UCIe RTL changed. The table below records the earlier PR #7 baseline, not results for the PR #13 candidate.

Wave 15 remains **in progress**. A clean, out-of-tree Verilator 5.050 replay of the [PR #7 merge source](https://github.com/baabi-boo/AI-GPU/commit/456d6d42850ca5d3a49fddf5886e11bf4a2bb661) using the `aigpu-b2-tile` generated RV64 configuration produced these results:

| Target | Result |
| --- | --- |
| `noc_router` | Pass, 3,531/3,531 checks |
| `noc_mesh` | Pass, 481/481 checks |
| `l2_slc_datapath` | Pass, 361/361 checks; the five archived FP16 failures did not reproduce |
| `moesi_coherence` | Fail, 177/178 checks; the concurrent upgrade test observed two grants instead of one grant and one NACK |
| `ucie_d2d_link` | Fail, 1,053/1,054 checks; all 262 slots arrived, but added diagnostic logging showed the link sequence ended at 88 without exercising the required wrap/replay |
| `dual_die_mesh_stress` | Fail, 149/150 checks; the zero-uncorrectable-NoC-error-alert check failed |
| `p2_sva_integration` | No completed result in this replay checkpoint |

These are local simulation observations, not full Wave 15 qualification. The older result packets remain historical. The [historical formal transcript](docs/project/evidence/b2-wave-15/formal_results.json) contains no-model results in covers reported as reached; fresh per-cover witnesses and independent review are still required. The newer candidate and its outstanding checks are listed above. No physical FPGA, foundry or silicon gate changed.

### Historical verified progress at the PR #7 merge (`456d6d4`)

| Metric | Current Verified Value | Program Target (`ADR-007`) | Authoritative Verifier |
|---|---:|---:|---|
| **Net non-test production LOC** *(vs. `96424fa`)* | **`72,880`** (`14.58%`) | `>= 500,000` | [`ci/project/b2_program_tracker.py`](ci/project/b2_program_tracker.py) |
| — `bootstrap` *(profiles, spec, roofline, PPA, gates)* | `8,812` | `10,000` | [`docs/project/b2_program_ledger.json`](docs/project/b2_program_ledger.json) |
| — `rtl_silicon` *(Pillar 1 + Pillar 2 SystemVerilog RTL)* | `64,068` | `150,000` | `hw/rtl/{tcu/v2,tmem,noc,coherence,ucie}/` |
| — `simx`, `compiler`, `kernels`, `driver_runtime`, `frameworks_tools` | `0` *(Waves 19–31)* | `365,000` | Scheduled in Waves 19–31 |
| **Net verification / DV / formal / test LOC** *(tracked separately)* | **`26,860`** | `~130,000` | `hw/dv/{tcu_v2,noc_coherence}/`, `ci/project/test_b2_*.py` |
| **Completed / In-Progress / Remaining Waves** | **`2` / `1` / `17`** | `20` (`Waves 13–32`) | [`docs/project/b2-commercial-master-plan.md`](docs/project/b2-commercial-master-plan.md) |
| **Anti-bloat / Frozen-path / Clean-IP Violations** | **`0` / `0` / `0`** | `0` | `check_project.py`, `b2_program_tracker.py --verify` |

---

### 1. What Has Been Completed and Merged to `master`

#### Prior Foundation Preserved (`P00`–`P06` + `ADR-006` Tracks A–F @ `96424fa`)
- Completed `P00`, `P02`–`P06` and `ADR-006` pre-silicon Tracks A–F (`aigpu-b1` 64-core & `aigpu-b1-tile` 4-core profiles, native RV64 `p02-tfr` `rtlsim` AI/LLM kernels through 2-layer Llama `.safetensors` inference, `python/aigpu_sdk/` ONNX/FX compiler, standalone `hw/asic/` SRAM/SDC/UPF/JTAG/SoC shell, 4 OpenROAD 0-DRC PDN-routed ASAP7/Nangate45 GDSII macros, 70 SVA monitors + 4 Z3 formal proofs, and the investor/RFQ data room under [`docs/dataroom/aigpu-b1-architecture-datasheet.md`](docs/dataroom/aigpu-b1-architecture-datasheet.md) and [`docs/dataroom/foundry-rfq-package.md`](docs/dataroom/foundry-rfq-package.md)).

#### `ADR-007` Charter & Program Infrastructure (`605b628`)
- Ratified [ADR-007](docs/project/decisions.md#adr-007--reticle-class-blackwell-competing-aigpu-b2-commercial-pre-silicon--full-stack-program), [20-wave Master Plan (`Waves 13–32`)](docs/project/b2-commercial-master-plan.md), [machine-readable wave ledger](docs/project/b2_program_ledger.json), and anti-bloat net-production-LOC tracker ([`ci/project/b2_program_tracker.py`](ci/project/b2_program_tracker.py) + [`ci/project/test_b2_program_tracker.py`](ci/project/test_b2_program_tracker.py)).

#### Wave 13 — Toolchain/EDA Bootstrap & `aigpu-b2` Architecture Freeze (`0a0077f` — **`complete`**)
- **Net LOC:** `+8,550` production LOC (`8,812` cumulative) / `+3,105` test LOC (`3,164` cumulative).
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

#### Wave 15 — Pillar 2 RTL: Coherent 2D Mesh NoC, Distributed L2/SLC MOESI Directory & UCIe 2.0 D2D (`faa15c9` — **`in_progress`**)
- **Net LOC:** `+33,790` production RTL LOC (`72,880` cumulative) / `+11,539` DV/formal LOC (`26,860` cumulative).
- **Production RTL (`100` `.sv` files, `96/96` modules instantiated under [`hw/rtl/ucie/bridge/VX_p2_coherent_soc_top.sv`](hw/rtl/ucie/bridge/VX_p2_coherent_soc_top.sv)):**
  - [`hw/rtl/noc/`](hw/rtl/noc): Parameterized 2D Mesh NoC with wormhole VC routers, XY dimension-order deadlock-free routing, escape-VC control, credit-based flow control, 512-bit SECDED ECC (`VX_noc_flit_ecc_{enc,dec}.sv`), multicast fork & collective tree engine, congestion control, token-bucket QoS, and deadlock watchdog.
  - [`hw/rtl/coherence/`](hw/rtl/coherence): 128 MiB/die Distributed L2/SLC slices, MOESI coherence directory FSM, sharer tracker, protocol checker, atomic FP16/INT ALU-in-L2, and writeback/invalidation ordering.
  - [`hw/rtl/ucie/`](hw/rtl/ucie): UCIe 2.0 die-to-die coherent streaming link layer (FDI/RDI adapters, LTSSM, CRC/RS-FEC, replay buffer, ack/nak & credit managers, lane deskew/repair, flit authentication, home proxy, and dual-die address interleaver).
- **Verification Progress Before Wind-Down ([`docs/project/evidence/b2-wave-15/summary.json`](docs/project/evidence/b2-wave-15/summary.json)):**
  - **Stages 0–2B (`3c1740d`):** The pre-remediation packet reported `7/7` Verilator lint, `7/7` Verilator+SVA binaries (`5,499/5,499` checks, `0` SVA failures), `6/6` formal harnesses (`68/68` covers reported, not independently validated), `8/8` Yosys leaf synth smokes, and `2/2` mutation checks.
  - **Stage 3 Cycle 1 4-agent `pro` review (`3c1740d`):** Surfaced real RTL & formal defects across NoC ECC/escape-VC/multicast, MOESI upgrade race & O-owner PutS SWMR, WB snoop/AMO loss, FP16 subnormal shift, UCIe credit/replay/auth/dedup, and Auditor VETO-1..4 (`run_noc_coh_formal.py` cover-parser case mismatch & `formal_ucie_crc_replay` depth).
  - **Cycle 1 Remediation Landed (`faa15c9`):** Fixed **20 RTL files** across `noc/`, `coherence/`, and `ucie/` (including full 512-bit 8-lane SECDED ECC disambiguation in `VX_noc_flit_ecc_{enc,dec}.sv`) and **10 DV/SVA files**; post-remediation **`7/7` Verilator lint PASS (`0` warnings)**, **`noc_router` `3,531/3,531` PASS (`0` SVA)**, **`noc_mesh` `481/481` PASS (`0` SVA)**, and `l2_slc_datapath` at `354/359` (`0` SVA).

---

### 2. Original PR #7 handoff (historical; see the replay checkpoint above)

#### Immediate Step 1 — Complete Wave 15 (`status: in_progress` → `complete`)
1. **Wave 15 Cycle 1 Phase A (Verilator + SVA Sims):**
   - Historical checkpoint: five FP16 subnormal / RNE tie-to-even checks were reported in [the archived simulation log](docs/project/evidence/b2-wave-15/sim_results.json). They did not reproduce in the fresh 361/361 L2 replay; keep the vectors and do not change arithmetic based on the archived failures alone:
     - `0x0001 + 0.0 == 0x0001`, `0x0200 + 0.0 == 0x0200`, `0x03FF + 0.0 == 0x03FF`, `0x0001 + 0x0001 == 0x0002`, and odd-LSB `0x3801 + half-ULP -> 0x3802`.
   - Run all 7 fresh Verilator+SVA binaries (`noc_router`, `noc_mesh`, `l2_slc_datapath`, `moesi_coherence`, `ucie_d2d_link`, `dual_die_mesh_stress`, `p2_sva_integration`) via `python3 hw/dv/noc_coherence/sim/run_dv.py --sim-only --test all --clean` and confirm `7/7` PASS (`0` check failures, `0` SVA failures, all binaries `mtime > sources`).
2. **Wave 15 Cycle 1 Phase B (Formal VETO-1..4 Remediation):**
   - The original cover parser could misclassify no-model results. The candidate reports individual query verdicts and binds each authored MOESI cover; proof depth, missing witnesses, CRC/replay non-vacuity and the remaining auditor checks still need independent evidence.
   - Re-run end-to-end `run_noc_coh_formal.py` (`6/6` formal harnesses + all covers + `8/8` leaf synth smokes + 3 live mutation non-vacuity checks) and update [`docs/project/evidence/b2-wave-15/formal_results.json`](docs/project/evidence/b2-wave-15/formal_results.json) and `summary.json`.
3. **Wave 15 Cycle 2 Independent 4-Agent `pro` Sign-Off:**
   - Run fresh Primary RTL Reviewer, Secondary RTL Reviewer, Adversarial Challenger, and Forensic Integrity Auditor (`APPROVE` / `APPROVE` / `CONFIRM` / `CLEAN`), then mark `W15` `complete` in [`docs/project/b2_program_ledger.json`](docs/project/b2_program_ledger.json).

#### Ordered Remaining Program Waves (`Waves 16–32`, `~427,120+` Net Production LOC Remaining to Clear `>=500,000`)

| Wave | Pillar & Subsystem Scope | Planned Prod LOC | Planned Test LOC | Key Verification Gates |
|---|---|---:|---:|---|
| **W16** | Pillar 3 RTL: HBM3E multi-channel FR-FCFS controller/scheduler + SECDED/Chipkill ECC, Hardware Decompression Engine (`LZ4`/Snappy/Deflate/Bitcomp), 5D DXA/TMA multicast (`hw/rtl/{hbm3e,de,dxa/v2}/`) | `28,000` | `8,000` | Verilator lint, `rtlsim` unit + SVA, Yosys synth, `pro` RTL review |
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

# 2. Resume Wave 15 Cycle 1 Phase A (Verilator + SVA) and Phase B (Yosys + Z3 formal)
python3 hw/dv/noc_coherence/sim/run_dv.py --lint-only
python3 hw/dv/noc_coherence/sim/run_dv.py --sim-only --test all --clean
python3 hw/dv/noc_coherence/formal/run_noc_coh_formal.py --config-dir "$B2_BUILD_DIR/hw"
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

