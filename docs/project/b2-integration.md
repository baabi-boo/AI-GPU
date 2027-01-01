# B2 integration after PR #28

## Measured scope

The [tracker](../../ci/project/b2_program_tracker.py) at `87bf370b8` counted
448,517 production and 479,029 verification lines against `96424fa`.
The baseline for this integration is the [PR #28 merge](https://github.com/baabi-boo/AI-GPU/commit/1d246c8515b532a24ac6df6e2364f22095eef2ff)
with 392,043 production and 446,932 verification lines. See the
[earlier handoff](b2-software-handoff.md) for the individual component
runs and outstanding limits.

All results here are local development checks unless a hosted run is
linked explicitly. They leave [wave acceptance](b2_program_ledger.json)
and [phase statuses](roadmap.json) unchanged.

## Hosted toolchain preparation

At `1d246c851` the [hosted governance invocation](https://github.com/baabi-boo/AI-GPU/actions/runs/53030698170/job/164206106173)
passed all 5,978 tests in 2,794 seconds. It covers the merged PR #28
source. The [cache fix](https://github.com/baabi-boo/AI-GPU/pull/29)
and later integration checks use different revisions.

On `1d246c851` the [P04 workflow](https://github.com/baabi-boo/AI-GPU/actions/runs/53030698175)
and [P06 dependency workflow](https://github.com/baabi-boo/AI-GPU/actions/runs/53030698371)
failed before native execution. Hosted jobs restore a compiler cache to
`tools/` and move that directory out of the checkout for source verification.
The profiler and debugger had 43 tracked files in that same directory.
Both preparation helpers correctly refused to move source files.

At `b46e64f15` both packages moved intact to the [SDK](../../python/aigpu_sdk/devtools/).
The [compatibility entry point](../../tools.py) preserves `python -m tools.aigpu_prof`
and `python -m tools.aigpu_dbg`. Keep the entire `tools/` directory untracked.
The preparation checks and source isolation rules remain in force.

From the repository root, run the layout regression and the existing
preparation suites with Python 3.12.

```sh
python3 -B ci/project/test_hosted_toolchain_layout.py -v
for suite in test_p04_ci_prepare.py 'test_p06_dependency_prepare*.py' test_p06_mpm_ci.py
do
    python3 -B -m unittest discover -s ci/project -p "$suite" || exit 1
done
```

The regression reproduced the conflict before the move. Both layout
tests and 69 preparation tests passed afterward. In a separate clean
checkout with pinned submodules and a locally staged toolchain, P04
preparation passed and P06 passed relocation but stopped at the
`yaml-cpp` fetch because the isolated environment lacked Git credentials.
A subsequent local run at `52ed75804` repeated P04 preparation and ran
the fixed model on RV64 SimX and the processor RTL simulator. Each passed
all five FP16 and all five BF16 cases. This checkout used the pinned
Vortex 3.0.2 tools, GCC 12.2 and one build job. These results cover
the local executor, independently of the hosted P04 workflow.

At `52ed75804` GitHub completed [fresh dependency provenance](https://github.com/baabi-boo/AI-GPU/actions/runs/53033325577),
[managed preflight replay](https://github.com/baabi-boo/AI-GPU/actions/runs/53033325548),
[frozen baseline replay](https://github.com/baabi-boo/AI-GPU/actions/runs/53033325539)
and [warm workspace](https://github.com/baabi-boo/AI-GPU/actions/runs/53033325595).
These runs passed after moving the tracked packages. The fresh build
reached native lifetime execution on GitHub.

The [branch governance run](https://github.com/baabi-boo/AI-GPU/actions/runs/53033039828/job/164213909154)
at `52ed75804` passed 5,980 tests in 2,466 seconds. The hosted
[Python](https://github.com/baabi-boo/AI-GPU/actions/runs/53033325571),
[PyTorch](https://github.com/baabi-boo/AI-GPU/actions/runs/53033325578)
and [native counter lifetime](https://github.com/baabi-boo/AI-GPU/actions/runs/53033325601)
jobs passed on the same source. Separately, a local P06 retry with
the dependency sources available passed preparation and built SoftFloat.
Ramulator exceeded the 1,800-second build limit. This local retry did
not reach native execution.

The initial hosted [checked counters](https://github.com/baabi-boo/AI-GPU/actions/runs/53033325630/job/164214873809)
and [BF16 processor RTL](https://github.com/baabi-boo/AI-GPU/actions/runs/53033325519/job/164214873632)
attempts on the repair branch both reached the 15-minute dependency
installation limit while downloading Ubuntu packages. Both jobs were
retried. These attempts stopped before executing the project tests.

In an out-of-tree RV64 `aigpu-b2-tile` build with LLVM available, run
the [profiler](../designs/b2_profiler.md) and [debugger](../designs/b2_debugger.md)
checks. Supply a matched trace and image from the same run.

```sh
make -j1 -C tests/tools/aigpu_prof run
make -j1 -C tests/tools/aigpu_dbg run elf
make -j1 -C tests/tools/aigpu_dbg native TRACE="$TRACE" IMAGE="$IMAGE"
```

All 49 profiler and 46 debugger tests passed. The ELF comparison checked
244 addresses across nine RV32 and RV64 images. The RV64 `dxa_copy`
replay matched 76 fetched words, 1,024 instructions and 960 accesses.

## Training and inference

- `7927d2c36` fixes cancellation when decoupled weight decay removes the
  old FP32 master. The regression covers SGD, Nesterov, Lion and AdamW
  with positive and negative weights of magnitude 2⁸⁰. All 36
  [dense training tests](../../tests/ccl/training/) passed on the host.
  Follow the [distributed training guide](../designs/b2_distributed.md)
  for the runtime and collective library setup.
- At the same revision, all 184 [serving tests](../../tests/python/aigpu_serve/)
  passed on Python 3.12 with NumPy 2.3.5, one BLAS thread and warnings
  treated as errors. The [README quick start](../../README.md#quick-start)
  also passed separately in a fresh RV64 tile build with
  `--osversion=ubuntu/focal`. See the [serving guide](../designs/b2_serving.md)
  for the wider suite.

## Resizing local worker groups

At `e53fa0b00`, 45 [live migration tests](../designs/b2_distributed_elastic.md)
passed, including training across changes from two to three workers
and back to two. At `08b6392dc`, the
[checkpoint reader](../designs/b2_distributed_checkpoint.md) restored
shards directly to their new owners on a shared local filesystem.
The release collective library passed the checkpoint (36), dense
training (36), sparse (42) and migration (45) suites. The worker
launches covered two, four and three owners in sequence and restored
unfinished gradient accumulation from three to two owners. The
workers ran on one Linux host.

The [session ranker](../designs/b2_distributed_ranker.md) passed 38
tests at `6ffc81284`. At `32a8c806c`, the
[restart benchmark](../designs/b2_distributed_rankbench.md) passed 30
tests. A run across two, three and then one worker preserved model,
optimizer and holdout results exactly. It exercised 471 local collective
calls, 2,511 socket frames and 19 checkpoint frames.

At `e2b164503` the [ownership planner](../designs/b2_distributed_rankplan.md)
passed 19 tests. A three-to-two-worker run measured charges of 83,348
and 21,056 against bounds of 95,848 and 21,056. These are accounting
units and do not predict elapsed time. At `439ec621d` the
[snapshot reader](../designs/b2_distributed_snapshots.md) passed 64
checkpoint tests. It read 2,921 bytes of index and stored data for
8,192 selected bytes from a 98,304-byte logical snapshot. A separate
full check verified all 24 frames. Both changes passed the 30 restart tests.

`080672d02` adds [paired placement checks](../designs/b2_distributed_rankcheck.md).
All 252 tests across seven suites passed. On the local three-to-two
worker example, moving table ownership preserved the measured training
results and reduced transmitted data from 742,975 to 708,179 bytes.

`6e75cf89d` implements [exact ranking on one owner](../designs/b2_distributed_owner.md).
The host passed 72,168 C++ and 159 C17 checks in release builds,
with address and undefined behavior sanitizers and separately with
the thread sanitizer. C17 and numerical tests exercised 15 RV64
SimX launches. The comparison covered 3,580 dot products. The Python
tests included four more launches. Both backends returned identical
candidate bytes in the example.

At `69c90084b` all 41 [distributed scoring](../designs/b2_distributed_scorer.md)
tests passed. Two SimX processes used eight kernel launches to check
61 candidate pairs. A regression covers peak memory on an idle owner
with 4,096 input coordinates. The standalone C17 and C++ tests also
passed 162 and 421 checks in 15 RV64 launches with sanitized host code.

At `869e20ccb`, 27 [backend and placement tests](../designs/b2_distributed_nativebench.md)
and 68 default benchmark, placement and comparison tests passed. The
simulated cases used 27 launches. A checkpoint passed from a host
process to two simulated owners and then to three Python workers.
Training state and predictions matched a separate one-worker replay.

At `a555515ee`, [typed storage](../designs/b2_distributed_owner_typed.md)
passed 24 Python tests with a native image and C17 and C++ checks
across 55 RV64 SimX launches. Host checks passed with address and
undefined behavior sanitizers and separately with the thread sanitizer.
The native clients repeated all 55 launches with the first two sanitizers.
At `dae4c0bca`, [compact scoring](../designs/b2_distributed_compact.md)
passed 39 checks including two RV64 owners and six launches. The planner
compared 160 schedules against 3,030 feasible partitions. All 164
retrieval, scoring, evaluation, ranking and benchmark regressions passed.

## Adapter selection and attention

- `8fa882923` reads and composes [PEFT factors](../designs/b2_serving_adapters.md).
  PEFT 0.18.0 comparisons on tied and untied Llama and untied Qwen2
  checked 621 outputs. Maximum absolute error was below 5.97 × 10⁻⁸. Reload in
  PEFT reproduced the original PEFT outputs exactly.
- `7d8ec8d84` adds [sequence-owned KV histories](../designs/b2_compiler_decode.md).
  The compiler passed 32 host checks and a 35-stage incremental
  attention graph across nine RV64 SimX runs.
- `90062b3e1` mixes [base and adapted requests](../designs/b2_serving_live.md)
  in a decoder batch. In the native comparison, Llama and DeepSeek V2
  each used eight simulated RV64 attention calls. Token selections
  matched the independent reference. Maximum absolute error in selected
  log probabilities was below 2.86 × 10⁻⁷. Each repeated mixed prompt
  reused four tokens. The host executed all low-rank updates.
  Separate parallel decoder comparisons with Transformers passed on
  nine local checkpoints and four compressed-cache cases.
- `f741fea75` connects [local model aliases](../designs/b2_serving_manifest.md)
  to the CLI, JSONL and HTTP interfaces. The 54 adapter tests include
  a loopback server reloading after malformed Unicode and a separate
  test rejecting larger factors before they replace usable weights.
  The optional tokenizer checks and OpenAI client examples exercised
  byte splits, text, chat and ten simultaneous chat streams.

## Constrained generation and ranking

- `68cef4a0d` and `ddf1f55bb` add [token constraints and full-match patterns](../designs/b2_serving_guided.md).
  The optional tokenizer suite passed eight checks. `8ffa40877` adds a
  [JSON Schema subset](../designs/b2_serving_json.md). An independent
  validator checked 768 generated documents across 24 schemas. A local
  OpenAI client parsed a typed Pydantic response and ten chat streams.
- `7c0c8b08c` shares the prompt and partial pages in
  [beam search](../designs/b2_serving_beam.md). All 104 returned token
  sequences matched Transformers 4.57.6 across the local, parallel and
  compressed-cache comparisons. Maximum absolute score error was below
  7.40 × 10⁻⁷. An RV64 SimX run matched six host paths, parent ranks and
  scores exactly. Llama and DeepSeek V2 each used 11 native attention
  launches across eight decoder calls.
- `b34cd6244` adds [ranked generation on the command line](../designs/b2_serving_cli.md#ranked-generation).
  The host suite passed 300 tests and the collective suite passed 22,
  including a comparison with a logical eight-rank mesh. The seven
  command tests passed again after rejecting unsupported streaming
  options in JSON Lines input.

## Prompt reuse and checkpoint reads

- `4d2eb0cb8` adds [cache transfers](../designs/b2_serving_kv.md).
  Both Llama and DeepSeek V2 matched logits after seven positions on
  the sender and four more on the receiver.
- At `bf6ddb861`, [separate workers](../designs/b2_serving_prefill.md)
  shared a seven-token prefix across two requests per model. With RV64
  SimX attention, one prefill and six decode calls per model reproduced
  token choices. Maximum absolute log probability error was below 6.18 × 10⁻⁸.
  `e2d14d199` exposes the handoff on the command line. `2e385fbc4` adds
  automatic lookup. The example reused six of seven prompt tokens.
- At `bf03b1446` the [placement planner](../designs/b2_serving_placement.md)
  matched exhaustive search across 50 budget combinations. Under a
  one-file limit the example saved 54 of 67 prompt tokens across the
  profile. The unoptimized selection saved 30.
- At `a726f3951` the [checkpoint reader](../designs/b2_weight_windows.md)
  passed 25 SDK tests, including 720 rectangular reads over eight dtypes.

## Packed local checkpoints

- `5271f44e5` and `85b2d0099` read [GPTQ and AWQ](../designs/b2_serving_lowbit.md)
  tiles. The independent C++ and PyTorch import checked 20,736 GPTQ
  values bit for bit. PyTorch reconstructed 14,208 AWQ values exactly.
  All token choices matched Transformers on 480 logits over three
  local models. AWQ maximum absolute logit error was below 3.58 × 10⁻⁷
  on the host and below 2.69 × 10⁻⁷ with RV64 SimX attention.
  Each format ran six native attention launches. The host expanded weights.
- `e4a4909ec` adds [group-wise fitting](../designs/b2_serving_quantize.md).
  Eight tests include scalar loss checks and 17 checkpoint round trips.
  `9201f05ae` adds conversion and verification. Eleven tests passed,
  including rejection of changed retained and packed weights. In the
  example, fitting 14 projections reduced the tensor payload from 19,776
  to 7,536 bytes across four shards.
- At `6c6ff2d9c` the [activation calibration](../designs/b2_serving_quantize.md#calibrate-on-token-sequences)
  tests covered 57 projections, 765 input rows and 1,824 channels
  against Transformers hooks. The largest absolute difference in
  mean square was below 5.97 × 10⁻⁷. The three exported checkpoints
  passed physical and decoded checks.
- `01ec49320` supports individual output rows during conversion.
  All 16 conversion tests passed, including 32 buffer and format
  combinations compared with whole-matrix conversion. Tensor digests
  and decoded FP32 bytes matched. All three Transformers comparisons
  also passed at a 4,096-byte weight read limit.
- `ac8076474` and `dc4d812cb` add [reusable activation profiles](../designs/b2_activation_archive.md)
  and [conversion commands](../designs/b2_serving_cli.md#calibrate-and-pack-a-local-checkpoint).
  The example combined two batches with 11 tokens in three documents,
  wrote an 8,496-byte tensor payload and generated two tokens.
- At `155edceef` and `3bb2aceed` the [paired comparison](../designs/b2_decoder_comparison.md)
  used a held-out set of 18 targets each for seeded Llama, Qwen2 and
  Qwen2 MoE fixtures. Nine metrics agreed with independent GPTQ v2
  unpacking and eager PyTorch within 2.99 × 10⁻⁸ on the host and with
  36 SimX attention launches for the candidates. These fixtures check
  the calculations. They do not measure trained model quality.
- At `38aec31ed` the [projection planner](../designs/b2_quantize_budget.md)
  matched exhaustive searches over 100 small option sets. In the example
  it selected six projections for a 14,136-byte cap. Both the plan and
  published checkpoint contained 14,104 tensor bytes and 17,896 total
  safetensors bytes. Seven of eight greedy choices matched the dense
  reference. All 448 serving tests and 29 SDK tests passed.

## Compiled maps, scans and reductions

`9ad936ac4` adds [FP32 map compilation](../designs/b2_compiler_maps.md).
Five linked RV64F runs matched, including one reverse-mode calculation
with four gradient outputs.
`7915aa691` adds [device functions and segmented scans](../designs/b2_compiler_inline.md).
All 123 Triton frontend tests passed. SimX checked the forward,
directional and reverse calculations through 56, 67 and 84 stages.
The comparison covered 192 paired products with zero residual.

`4c6f53f9e` adds [ELF inspection](../designs/b2_compiler_elf.md).
The checks included 23 ELF tests, 19 compiler core tests and ten RV64
SimX launches. At `e85c6b265`, four [cooperative reduction](../designs/b2_compiler_fold.md)
programs produced 69 bit-exact scheduled results. The RV64 runs also
checked two fault paths, recovery and selection between two schedules.

`17bd1e74e` adds [cooperative scans](../designs/b2_compiler_scan.md).
SimX checked 37 bit-exact output tensors over 38 linked networks and six exact
prefix outputs across three reverse windows. The broader RV64 run
matched all 143 expected outputs, 129 of them bit-exact, and verified
six device faults and subsequent recovery.

At `59b949184` the [variable-length row programs](../designs/b2_compiler_ragged.md)
passed 31 host tests and six SimX comparisons over 22 cooperative stages. Four
operations matched exactly. Softmax and its derivative met the
floating-point limits. A measured schedule was reused on changed
input while all three application tiles ran again. The complete
Triton suite passed 157 tests.

At `720af215d`, [Einstein contraction planning](../designs/b2_compiler_einsum.md)
passed all 39 focused tests and the 828-test compiler suite. Three
RV64 SimX comparisons checked 12 exact outputs across 43 stages.
A separate run measured two alternative contraction trees twice each.

At `87bf370b8`, [streamed contractions](../designs/b2_compiler_streaming.md)
passed 27 focused compiler tests and all 34 SDK tests. Three variants
for matrix and diagonal operations ran 175 stages, including 12 WMMA
stages, then repeated them from cache on RV64 SimX. All 30 tile
outputs and six final tensors matched exactly.

## SimX memory and interconnect experiments

The experiments are opt-in and leave the processor's timing path
unchanged. Run `make -j1 -C tests/unittest/simx_b2 run` in the configured
RV64 tile build with Verilator available.

- At `6ebbc266b`, [HBM timing](../designs/b2_simx_hbm.md) passed
  106,944 native checks. Two RTL comparisons covered 47,193 and
  47,832 edges respectively.
- At `6a7cb0f88`, [guarded transfers and patrol](../designs/b2_simx_guard.md)
  passed 199,834 native checks. Across four Verilated configurations,
  1,382,837 checks covered 105,113 edges. Both native suites and eight
  replay tests also passed with address and undefined behavior sanitizers.
- `b4491f1a9` connects [AXI traffic](../designs/b2_simx_axi.md) to the
  guarded memory. Five RTL tops covered 152,938 edges and 3,325,477
  comparisons. The native run passed 402,478 checks.
- `288951c57` adds [direct network interfaces](../designs/b2_simx_niu.md).
  The native model passed 383,741 checks and six RTL tops passed
  4,036,024 comparisons. Agreement includes two **open RTL faults**.
  One accepted ACK crosses the link twice when it overlaps a data tail.
  A native request between escape beats can replace the write payload.
  The optional serialized source schedule avoids the first trigger.
  Neither RTL fault has been repaired. Requalify the evidence tied to
  the original RTL hashes before transferring any hardware conclusion.
- `d14d93c72` adds [router ingress](../designs/b2_simx_router.md). Six
  RTL tops passed 16,895,627 comparisons. `50a59a00a` covers the full
  router and link with 12,708,118 further comparisons. These include a
  third **open RTL fault**. A waiting [multicast](../designs/b2_simx_router.md#multicast-admission-hazard)
  leaves the router busy at cycle 24 after every credit returns. A
  one-cycle shift in admission drains by cycle eight. The optional
  serialized schedule drains by cycle 11. The original RTL is unchanged.
- At `9f19eda94`, [control and telemetry](../designs/b2_simx_monitor.md)
  passed 128,573 native checks and 8,206,016 comparisons against seven
  RTL units. The native checks also passed with address and undefined
  behavior sanitizers.
- At `017c2d061` [collectives](../designs/b2_simx_collective.md)
  passed 266,548 native checks and 8,460,169 comparisons against the
  existing RTL. The [held-valid comparison](../designs/b2_simx_collective.md#held-valid-replay-and-mitigation)
  exposes a fourth **open RTL fault**. In the standalone extension
  the reorder path can stall while the tree counts an input again.
  Two accepted ones sum to three. Waiting for the reorder path to
  drain restores a sum of two. The integrated mesh disables the
  collective function and excludes this particular sequence.
- At `d024d2224` the [tensor memory layout tests](../designs/b2_simx_tmem.md)
  covered every coordinate and swizzle, plus all 256 transform descriptors.
  They passed 1,893,353 native checks and 12,705,525 RTL comparisons.
  At `6e1e1fefc` the storage suite passed 604,364 native checks and
  8,901,294 comparisons. A fifth **open RTL fault** affects a
  [partial write after an uncorrectable error](../designs/b2_simx_tmem.md#uncorrectable-partial-write).
  The simulated client rejected 1,330 unsafe merges and completed 954
  scrub repairs in the replay. The original bank remains unchanged.
  At `ab841d8d3` routing passed 231,262 native checks and 13,770,005
  comparisons on six Verilated instances. All three native suites passed
  again under address and undefined behavior sanitizers. Run
  `make -j1 -C tests/unittest/simx_b2 run-tmem` for the combined suite.

## Remaining checks

Recheck the affected hosted workflows against the candidate revision.
Keep native and simulated execution distinct from hardware measurements.
[Wave 16](b2-wave-16.md) still needs integrated verification, and
P01-A03 still requires a qualified vendor XRT platform.
