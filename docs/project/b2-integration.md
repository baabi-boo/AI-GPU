# B2 integration after PR #28

## Measured scope

The [tracker](../../ci/project/b2_program_tracker.py) at `f741fea75` counted
402,875 production and 453,062 verification lines against `96424fa`.
The baseline for this integration is the [PR #28 merge](https://github.com/baabi-boo/AI-GPU/commit/1d246c8515b532a24ac6df6e2364f22095eef2ff)
with 392,043 production and 446,932 verification lines. See the
[earlier handoff](b2-software-handoff.md) for the individual component
runs and outstanding limits.

All results here are local development checks unless a hosted run is
linked explicitly. They leave [wave acceptance](b2_program_ledger.json)
and [phase statuses](roadmap.json) unchanged.

## Hosted toolchain preparation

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

## SimX memory experiments

Both experiments are opt-in and leave the processor's timing path
unchanged. Run `make -j1 -C tests/unittest/simx_b2 run` in the configured
RV64 tile build with Verilator available.

- At `6ebbc266b`, [HBM timing](../designs/b2_simx_hbm.md) passed
  106,944 native checks. Two RTL comparisons covered 47,193 and
  47,832 edges respectively.
- At `6a7cb0f88`, [guarded transfers and patrol](../designs/b2_simx_guard.md)
  passed 199,834 native checks. Across four Verilated configurations,
  1,382,837 checks covered 105,113 edges. Both native suites and eight
  replay tests also passed with address and undefined behavior sanitizers.

## Remaining checks

Recheck the affected hosted workflows against the candidate revision.
Keep native and simulated execution distinct from hardware measurements.
[Wave 16](b2-wave-16.md) still needs integrated verification, and
P01-A03 still requires a qualified vendor XRT platform.
