# AI-GPU profiler

Run `python3 -m tools.aigpu_prof --help` from the source root. The package
uses Python 3.11 or later, the Python standard library and the repository's
file protocol readers. The optional live collector requires a standalone
Linux process. All other commands read retained files. No command builds a
model, changes a hardware configuration or updates a performance baseline.

The [source entry point](../../tools.py) loads the
[profiler package](../../python/aigpu_sdk/devtools/aigpu_prof/) directly.
The hosted toolchain cache can move out of `tools/` without affecting the
command or its report assets.

## Native counters

For a configured RV64 `aigpu-b2-tile` build, refresh the configuration with
the same options used to create the build. From that build directory, build
and run the stock demonstration with performance counters enabled.

```sh
make -j1 -C hw
make -j1 -C sw/kernel
make -j1 -C sw/runtime stub
./ci/blackbox.sh --driver=simx --app=demo --args=-n16 --perf=1 >demo.log 2>&1
cp sw/runtime/simx_config.stamp demo.stamp
```

Keep the matching runtime stamp alongside **each** log, before the next
build. Use the absolute build path for `B` in the source-root examples.

```sh
python3 -m tools.aigpu_prof pmu "$B/demo.log" --config "$B/demo.stamp" \
  --counter-class 1 --workload 'demo -n16' --driver simx \
  --format html -o "$B/demo.html"
```

The reader accepts the following native runtime counter classes.

| ID | Class | Counting scope |
| --- | --- | --- |
| 0 | Base | One global retirement and active-cycle summary |
| 1 | Core | Per-core counts on multi-core builds, plus aggregates |
| 3, 4 | Instruction and data caches | One representative per socket |
| 5 | L2 | One representative per cluster |
| 6 | L3 | One global record |
| 7 | Memory | Global traffic, per-core coalescer, optional local memory and virtual memory |
| 11 | Tensor unit | Per-core and global tensor-buffer activity |
| 16 | DXA | Per-cluster and global transfer, deduplication and slot metrics |

Each global IPC line terminates one native dump. Use `--sample 2` to pick
the second complete dump when a program prints several. Malformed lines,
repeated representatives, inconsistent counts, truncated dumps and unknown
counter groups fail the import. A disabled unit remains explicitly disabled.
Runtime stamps must include decimal values for XLEN, cores per cluster,
clusters, threads, warps, socket size and issue width. Extended classes
require `PERF_ENABLE`. With `--aggregate`, the reader still reconciles
per-unit records before omitting their individual table entries.

The runtime divides the total retired instruction count by the **largest**
active core cycle count for global IPC. Summing cycles gives a different
quantity, useful for balance analysis. SimX increments scheduler idle ticks
even outside the interval in which MCYCLE advances. The idle rate can exceed
100 per 100 active cycles. Subtracting it from 100 would be misleading.
The runtime rounds displayed occupancies and latencies. The profiler
checks weighted aggregates within the combined rounding error where the
necessary denominators are present. It never reconstructs unreported
raw counts from rounded percentages.

### Collect and replay

The collector runs an already built native regression once per selected
class. It launches the executable directly, supplies the matching SimX
libraries, stages the kernel in a fresh working directory and checks
the binary, kernel, driver, library and configuration hashes after each
run. Select a trusted application and arguments. The application runs
with the caller's privileges. For relative input files, repeat
`--data /path/to/file` and refer to the staged basename in program
arguments. Files accessed by the application outside the inventory are
outside the input comparison contract. Programs must run from the staged
directory and produce one native dump per run.

```sh
python3 -m tools.aigpu_prof collect --build "$B" --app demo \
  --counter-class 1 --counter-class 7 --counter-class 16 \
  --directory "$B/sample" --format html -o "$B/sample.html" -- -n16
python3 -m tools.aigpu_prof verify "$B/sample" --format metrics -o "$B/sample.csv"
```

`collect` requires a new destination. Each child has a 120-second default
deadline, adjustable with `--timeout`, and a 64 MiB log limit. A failed
collection retains partial logs and a failure marker. A completed
collection contains the raw logs, staged inputs, two configuration stamps,
a normalized profile and `collection.json`. The offline `verify` command
checks the retained inputs and stamps, re-parses all counters and
recomputes the normalized profile without executing any saved command.
These hashes check internal consistency. They provide no signature or
independent attestation of the original run.

For separately retained dumps, add `--join 7 memory.log memory.stamp` to
`pmu`. Joining requires distinct counter classes with identical runtime
stamps, retirement totals, cycle counts and displayed IPC. Counts common
to several classes enter the result once. The caller must ensure that all
runs used the same input. Performance output alone cannot establish
application correctness. In particular, the stock DXA copy workload
exercises transfers without checking the copied values.

### Roofline and balance

Pass `--ops` for the complete workload's useful operation count. For
example, one 32 by 32 by 32 matrix multiplication with one multiply and
one add per term contributes 65,536 operations. Sum repetitions before
providing the count. To estimate traffic, include class 7 and provide
`--block-bytes`. This assumes a full block per observed off-chip request
including writes. Supply both `--peak-ops` and `--peak-bytes`, in operations
and bytes **per cycle**, to render an interactive-report roofline plot.

The crossover intensity is the compute ceiling divided by the bandwidth
ceiling. The memory bound at the estimated intensity is bandwidth times
operations per byte. The lower of the memory and compute bounds defines
the denominator for attainment. Results above 100% are preserved with
an assumption warning. No frequency, hardware peak, bank bandwidth or
device throughput is inferred. A low attainment value alone cannot
identify a bottleneck.

## Signed INT8 cold-pair results

For a matrix report and retained pair files produced by the experimental
[INT8 client](../project/dxa-cold-pair-replay.md), run the following.

```sh
python3 -m tools.aigpu_prof dxa "$JOB/report.json" \
  --trace-dir "$JOB/traces" --check-output "$JOB/C.i32le" \
  --format json -o "$JOB/profile.json"
python3 -m tools.aigpu_prof show "$JOB/profile.json" \
  --format html -o "$JOB/profile.html"
```

The report loader checks dimensions, exact tile order, input identities,
transaction and operation counts, launch outcomes, host-time accounting
and the publication state. It opens only paths supplied on the command
line. A report without retained traces supplies counters only.
`--check-output` checks the final file against its reported digest.

With `--trace-dir`, the audit joins each `pair-NNNN` to its recorded hashes,
decodes both compressed members, reconstructs repeated A and B bytes,
checks zero padding and every signed partial product, replays the native
receipt monitor, reduces in depth order and checks the final dense
matrix. A failed pair returns no frame. The error-side store is checked
as diagnostic data only. Earlier confirmed pairs contribute cost and
coverage but no published result. An incomplete failure prefix can only
authenticate operand bytes present in the retained streams.

A single file-runner exchange can be inspected independently.

```sh
python3 -m tools.aigpu_prof dxa-stream "$JOB/traces/pair-0001" \
  --instrumentation error-revoke --format html -o "$JOB/pair.html"
```

Choose the recorded instrumentation from `host`, `retire`, `windows`,
`read-failure` or `error-revoke`. Inputs are `first.gz`, `second.gz`,
`stdout.bin` and `stderr.log`. This reader checks both packed 4 by 16 by 4
products on success and the second write on a checked device failure.
It makes no assertion about build qualification, original matrix shape
or the useful fraction of the deliberately padded tile. Its bounded
DEFLATE reader distinguishes stored bytes, fixed-Huffman literals, copy
codes, overlapping dictionary references, alignment, wrapper and trailer
bits. It cross-checks the complete decoded tile with zlib.

Each fresh process has an independent cycle origin. A timeline phase
measures the interval between named observations. The first payment
includes setup and first-tile work. Read occupancy uses a sweep over
half-open Guard transactions, counting simultaneous reads once in busy
time. Reissuing the same slot identifies a previous serializer load.
The last two fragments have no reissue, so their markers give earliest
possible times. Unobserved periods remain unresolved.

## Exports and comparisons

The formats are `text`, `json`, `html`, `metrics` (CSV), `intervals` (CSV)
and `trace` (Chrome trace JSON). Timeline exports require actual event
boundaries. Use `--clock-hz` with `--format trace` for cycle timelines.
Each process occupies its own trace process, with original cycle values
in the event arguments. The supplied frequency sets the display scale.
HTML is self-contained and supports measurement filtering, interval
selection, panning, zoom and an accessible event table. Files named
with `-o` are created without overwriting existing outputs.

```sh
python3 -m tools.aigpu_prof compare base.json candidate.json \
  --pair base-2.json candidate-2.json --format json -o changes.json
```

Only completed, matched profiles may be compared. Matrix operands,
results, replay policy and dimensions must agree. PMU comparisons
require matching workload, driver, topology, available counter classes,
detail policy and all work and roofline assumptions. A build change
requires `--allow-build-change`. Each side keeps a single variant across
repetitions. The comparison shows median values, median paired changes,
direction counts and unmatched measurements. Zero denominators suppress
relative changes. With at least six distinct matched repetitions, the
JSON export includes conservative 95% sign-test bounds on the median
paired change. Reusing a capture in multiple pairs is rejected.

## Tests

From a freshly configured out-of-tree build, run the following.

```sh
make -j1 -C tests/tools/aigpu_prof run
make -j1 -C tests/tools/aigpu_prof collect PMU_BUILD="$B" OUT="$B/pmu-check"
make -j1 -C tests/tools/aigpu_prof streams MODEL="$PAIR_MODEL" OUT="$B/stream-check"
make -j1 -C tests/tools/aigpu_prof dxa CLIENT="$CLIENT" MODEL="$PAIR_MODEL" OUT="$B/matrix-check"
```

The host unit suite uses synthetic streams and logs. `collect` requires
the prebuilt performance-enabled SimX demo. `streams` exercises a native
file runner with source-window and error-revocation support directly,
including injected read failures. It emits no build receipt or matrix job
report. The separate `dxa` target invokes the public client, which requires
its normal complete build receipt and qualified inputs.
