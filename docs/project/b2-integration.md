# B2 integration after PR #28

## Measured scope

The [tracker](../../ci/project/b2_program_tracker.py) at `7915aa691` counted
415,450 production and 459,448 verification lines against `96424fa`.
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
These checks stopped before native qualification.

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

## Compiled maps and scans

`9ad936ac4` adds [FP32 map compilation](../designs/b2_compiler_maps.md).
Five linked RV64F runs matched, including one reverse-mode calculation
with four gradient outputs.
`7915aa691` adds [device functions and segmented scans](../designs/b2_compiler_inline.md).
All 123 Triton frontend tests passed. SimX checked the forward,
directional and reverse calculations through 56, 67 and 84 stages.
The comparison covered 192 paired products with zero residual.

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

## Remaining checks

Recheck the affected hosted workflows against the candidate revision.
Keep native and simulated execution distinct from hardware measurements.
[Wave 16](b2-wave-16.md) still needs integrated verification, and
P01-A03 still requires a qualified vendor XRT platform.
