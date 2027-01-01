# Prefix sums on Vortex

Use the `segmented_sum` TensorIR operation for prefix sums that restart
inside an array. Use `cumsum` for a single run per row. Both have a
serial implementation and an optional eight-lane packet schedule on
RV64 SimX. Prefix results, workspace limits and native fault reports are
checked by the [compiler](b2_compiler.md). These examples require NumPy
and the configured RV64 tile build described there.

## Values and derivatives

`b.op("segmented_sum", x, heads, seed, axis=1, reverse=False, exclusive=False)`
takes numeric data, boolean flags broadcastable to the input shape,
and an optional accumulator broadcastable to the shape with the scan
axis removed. Each tuple of remaining indices defines a row. The row
starts at its seed or positive zero. A true flag replaces the subtotal
with positive zero **before** that sample. This applies even at the
first visited sample. A reverse traversal uses decreasing indices with
the same reset-before rule. Supply end flags instead of start flags
to traverse the same segments in reverse.

An inclusive output includes the current sample. An exclusive output
uses the subtotal after any reset and before adding the current sample.
Integer operands use signed 64-bit partial sums. Only published elements
must fit in I32. A failed conversion rejects the result and the native
launcher records its worker and fault. FP16, BF16 and FP32 inputs give
FP32 results. Layout is preserved for the numeric result. The initial
state, if present, uses the result dtype.

Reverse mode scans cotangents in the opposite direction and shifts the
boundaries to preserve the original segments. Only outputs visited
before the first reset contribute to the seed derivative. Broadcast
contributions are summed back to the supplied seed shape. This derivative
is for the mathematical sum and fixed flags. It ignores rounding.

Inside a JIT kernel, `tl.segmented_sum(x, heads, axis, initial=seed)`
uses the same operation within each program. The grid axis is implicit.
The function accepts `reverse` and `exclusive` booleans. To supply an
arbitrary associative operator, use the separate `tl.segmented_scan`
merge network in the [DSL](b2_compiler.md) instead.

## Cooperative schedule

`rv64.Options(scan=scan.Policy(chunk=2, wide=False, min_width=1))`
selects the prefix network for both operations. An explicit policy
requires at least one eligible node. Shorter rows keep their ordinary
implementation. A request for wide floating accumulation must actually
select a floating scan.

One warp owns each row. Each wave covers eight contiguous packets in
traversal order. A lane handles `chunk` consecutive samples, with
`chunk` chosen from 1, 2, 4 and 8. All lanes execute the exchanges,
including workers without live samples.

1. Compute the subtotal and presence of a reset in each packet.
2. Merge neighbouring summaries by shift-up distances 1, 2 and 4.
   A reset in the right summary invalidates the preceding subtotal.
3. Shift the inclusive summaries by one lane to supply each predecessor.
   Merge with the previous wave's carry where no reset intervenes.
4. Replay each packet serially from its incoming value and write
   its live results. Broadcast the last live lane's completion to form
   the next carry.

An exchange transfers one word for FP32, two for FP64 or I64 and one
extra reset word on each shift for a segmented operation. Linked module
validation checks the number of shift-up and indexed exchange sites.
Packet boundaries and merges change the floating-point addition order.
A later publication in one lane and a neighbouring lane's independently
formed incoming total can differ by rounding. `--scan-wide` keeps FP64
accumulators until the individual FP32 stores. Wide addition can still round before large terms cancel.

## Inspect a schedule

Set `SRC`, `APP_BUILD` and `SIM_BUILD` to absolute paths for the source,
configured application and matching RV64 simulation builds. This
example compares two accumulation orders and verifies a real native run.

```sh
set -eu
export PYTHONPATH="$SRC/compiler:$SRC/python" PYTHONDONTWRITEBYTECODE=1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
work=$(mktemp -d "$APP_BUILD/scan-example.XXXXXXXX")
cd "$work"
python3 - <<'PY'
from pathlib import Path
from aigpu_cc import Builder, Tensor, dumps

b = Builder("prefix")
x = b.input("x", (2, 21))
h = b.input("reset", (21,), "bool")
s = b.input("seed", (2,))
y = b.op("segmented_sum", x, h, s, name="totals", axis=1)
g = b.finish(y)
Path("program.json").write_bytes(dumps(g))
Path("inputs").mkdir()
numbers = [[2.**30, 1., -2.**30, -1.] + [1.]*17, list(range(21))]
for name, data in [(x, numbers), (h, [i == 5 for i in range(21)]), (s, [0., 2.])]:
    Path(f"inputs/{name}.bin").write_bytes(Tensor.from_array(data, g.types[name]).data)
PY
python3 -m aigpu_cc.rv64 scan route program.json --scan-chunk 2 --index 1 18
python3 -m aigpu_cc.rv64 scan capture program.json --inputs inputs --scan-chunk 2 \
  --row 1 --wave 1 > wave.json
python3 -m aigpu_cc.rv64 scan compare program.json --inputs inputs --scan-chunk 4 > narrow.json
python3 -m aigpu_cc.rv64 scan calibrate program.json --inputs inputs --chunks 1 2 4 > choices.json
python3 -m aigpu_cc.rv64 prune program.json --scan --scan-chunks 1 2 \
  --scan-precisions fp32 fp64 > costs.json
python3 - <<'PY'
import json
from pathlib import Path

wave, narrow, study, costs = (json.loads(Path(f"{name}.json").read_bytes())
                              for name in ("wave", "narrow", "choices", "costs"))
assert wave["wave"]["producer"] == 2
assert narrow["first_failure"]["prefix"]["step"] == 2
assert len(costs["predictions"]) == 4
assert len(study["trials"]) == 6 and study["passed"]
print(study["trials"][study["selected"]]["policy"])
PY
python3 -m aigpu_cc.rv64 compile program.json --build "$APP_BUILD" --runtime "$SIM_BUILD" \
  --scan --scan-chunk 2 --scan-wide --timeout 420 -o module
python3 -m aigpu_cc.rv64 inspect module --format scan-ir
python3 -m aigpu_cc.rv64 run module --build "$APP_BUILD" --runtime "$SIM_BUILD" \
  --inputs inputs --build-timeout 420 --timeout 420 -o run
python3 -m aigpu_cc.rv64 verify-scheduled module --inputs inputs --run run
```

The two large opposite terms in row zero expose a lost unit in the
narrow schedule. `scan exact` reports one exact finite prefix in units of
2^-149 with a single round-to-nearest-even result. `scan compare`
streams every prefix and counts failures, including error streaks,
cancellations, nonfinite outputs and optional zero sign differences.
`scan calibrate` checks a bounded set of packet sizes and precisions
using the selected node's actual operands after replaying its producers.
It minimizes a static per-warp dependency estimate among passing choices.
This is a decision for one snapshot. The static estimates do not predict
native cycle counts. Use `prune` to inspect whole-program choices and
`tune` for real device comparisons. A failed numerical assessment is
returned as `passed=false` in the JSON report.

`scan route` maps a logical coordinate to an input, flag, seed and
result byte offset and an owning worker. `scan task` expands a completion
item. `scan requests` produces JSON lines of warp memory addresses.
`scan locality` aggregates that stream under the selected cache model.
These are logical requests before instruction selection. For example,
eight lanes can load the same seed. `scan capture` exposes accumulator
words for a single wave, including padding in the per-lane summaries.
`--packet-cells` bounds replay batches in scalar slots per packet array.
It excludes the result tensor, inputs and the selected wave's trace.

## Packed variable-length sequences

`scan.Partition` accepts nonnegative lengths, or construct one from
nondecreasing CSR offsets starting at zero. At least one token must be
present. Empty segments return zero in endpoint, sum, mean and population
variance results. `bind` emits shared, budgeted constants on demand.
The default budget is 16 MiB of control tensor payloads. All intermediate
prefixes for `sum` and `mean` are subject to normal publication rules.

```python
from aigpu_cc import Builder, Tensor, reference, scan
import numpy as np

parts = scan.Partition.from_offsets((0, 0, 3, 5, 5, 6))
b = Builder("ragged")
x = b.input("x", (6, 2), "fp16")
r = parts.bind(b, x)
totals = r.sum()
reverse = r.prefix(reverse=True, exclusive=True)
normalized = r.normalize(1.e-5)
g = b.finish(totals, reverse, normalized)
v = Tensor.from_array(np.arange(12).reshape(6, 2), g.types[x])
out = reference.evaluate(g, {x: v})
np.testing.assert_array_equal(out[totals].array(), [[0, 0], [6, 9], [14, 16], [0, 0], [10, 11]])
np.testing.assert_array_equal(out[reverse].array()[:3], [[6, 8], [4, 5], [0, 0]])
assert parts.locate(5) == (4, 0)
```

The variance graph uses a second pass over centered samples. `expand`
maps segment parameters back onto the token axis. `normalize` uses a
positive normal FP32 epsilon inside the square root.

## Stream beyond one static launch

`scan.Stream` specializes a row-major batch × time × channel window.
Flags have one channel per batch element and time step. State has one
accumulator per batch element and data channel. A window contains an
integral number of waves. Only the last window can be short. For a
reverse scan, submit the highest interval first, with ascending physical
columns within each interval. The caller can read each interval directly
from storage, then release it before requesting another.

```python
import numpy as np
from aigpu_cc import Tensor, scan

s = scan.Stream(2, 16, 3, chunk=2, reverse=True, both=True)
cursor = s.initial(47)
while not cursor.finished:
    span = cursor.next_interval()
    samples = Tensor.from_array(np.ones((2, span.count, 3), dtype="f4"))
    starts = Tensor.from_array(np.zeros((2, span.count, 1), dtype=bool))
    request = cursor.prepare(span.first, samples, starts)
    step = request.simulate()
    assert step.exclusive.type == step.inclusive.type
    cursor = step.cursor
    record, digest = cursor.checkpoint(), cursor.digest()
    cursor = s.restore(record, expected_sha256=digest)
assert cursor.windows == 3
np.testing.assert_array_equal(cursor.carry.array(), np.full((2, 3), 47))
```

For device execution compile `s.graph` once with `s.options()` and use
`step, result = request.execute(module, session)` in place of
`request.simulate()`. The interface checks the compiled graph and packet
policy before submission. `both=True` adds a second prefix network for
exclusive output. Both inclusive and exclusive outputs must fit, even
when the caller uses only the exclusive data. The I/O budget bounds
the raw launch arguments and outputs. Runtime workspace, compile limits,
caller buffers, checkpoint bytes and any padding copies are separate.

The cursor is immutable. A failed launch cannot change it. A checkpoint
contains the stream descriptor digest, total and consumed lengths,
a running transcript digest and raw FP32 or I32 carry words. Store
the expected checkpoint digest with the caller's committed input and
output positions. Only resume trusted records. Integrity checks do
not provide authentication or roll back external writes. FP64 carries
are excluded because narrowing them at a seam could change subsequent
prefixes. The continuation preserves the network arithmetic order,
including at a partial reverse window.

## Run the checks

```sh
cd "$APP_BUILD"
python3 -W error -m unittest discover -s "$SRC/tests/compiler" -p 'test_scan*.py'
python3 -W error -m unittest discover -s "$SRC/tests/python/triton" -p 'test_segmented.py'
python3 -B -u "$SRC/tests/compiler/test_scan_simx.py" --runtime "$SIM_BUILD"
python3 -B -u "$SRC/tests/python/triton/test_segmented.py" --runtime "$SIM_BUILD"
```
