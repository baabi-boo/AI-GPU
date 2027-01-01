# Ragged rows on the RV64 tile

The [Python DSL](b2_compiler.md#python-block-kernels-and-dxa) can execute a
flat array of variable-length rows without padding the entire input
to its largest row. The dispatcher finds a partition, specializes one
kernel for each distinct rectangle, and returns compact results in the
original order. Choose a host reference, a host replay of the selected
warp arithmetic, a native SimX run or calibration on SimX. All four
paths use explicit calls.

## Check a workload on the host

Set `SRC` to this checkout and export
`PYTHONPATH="$SRC/compiler:$SRC/python"`. Use Python 3.12 and NumPy.
The following example selects two entries per row. Ties resolve to
the smaller column index. Empty rows are legal.

```python
import numpy as np

import aigpu_triton as gpu
from aigpu_triton import ragged as r

shape = r.Shape.from_offsets([0, 3, 3, 8, 9])
limits = r.Limits(widths=(2, 4, 8), programs=2)
program = r.Program(shape, r.Operation("ranking", k=2), limits=limits, penalty=0)
scores = np.array([3, 2, 3, 5, 6, -4, 2, -1, 9], dtype="f4")
call = program.bind(scores)
scores.fill(0)
reference = r.execute(call, launch=gpu.Reference())
result = r.simulate(call, config=program.config(fold_warps=2))
assert r.check(call, result).exact
assert result.outputs == reference.outputs
np.testing.assert_equal(result.row("ids", 0), [0, 2])
np.testing.assert_equal(result.row("ids", 1), [-1, -1])
np.testing.assert_equal(result.row("scores", 2), [6, 5])
for index in range(shape.elements):
    where = program.layout.route(index)
    assert program.layout.position(where.tile, where.program, where.column) == where
print(program.layout.selected, r.explain(program)["shift_words"])
```

`Shape(lengths)` and `Shape.from_offsets(offsets)` require Python
integers, at least one live sample and no more than 65,536 rows or
65,536 samples per row. `Program.inputs` lists the exact types to
bind. Use dense C-order NumPy arrays of matching native dtype or
immutable TensorIR `Tensor` values. BF16 uses a `Tensor`. Binding takes
an immutable snapshot before validating ticket ranges. Supply only
finite floating inputs. Nonfinite returned fields or an arithmetic
fault prevent publication of a compressed result. A failed call may
still have compiled images, recorded timings or run earlier tiles.

### Logical operations

`data` contains one scalar per live sample, with the rows concatenated.
Indices in the following table start at zero within each original row.
The first four operations accept FP16, BF16 and FP32, promote to FP32
for arithmetic, and return floating values in FP32 and indices in I32.

| Operation | Additional inputs | Results |
| --- | --- | --- |
| `moments` | None | Row `totals`, `means`, population `variances`, `minima`, `maxima`, `imin`, `imax` |
| `ranking` | Set `k` and optionally `largest=False` on the operation | `ids` and `scores` of shape `(rows, k)` |
| `softmax` | None | Sample `probabilities`, row `peak` and `log_partition` |
| `derivative` | FP32 `gradients` per probability | Sample `probabilities` and logits gradient `dx` |
| `prefix` | Boolean `resets` per sample and one accumulator `seeds` value per row | Sample `inclusive` and `exclusive` segmented sums |
| `inverse_cdf` | I32 `tickets` per row | Sample `cumulative`, row `totals`, `selected`, `starts`, `stops` |

Missing selections use index −1 and value zero. Empty row statistics
and both empty normalization fields are zero. The logarithm of the
unscaled partition is `peak + log_partition`. The second field uses
`log1p` on the scaled mass excluding one winning entry, preserving a
small residual even if its addition to one would round away. The
gradient centers its input against the winning entry before evaluating
the dot product. Intermediate FP32 overflow remains possible.

For `prefix`, supply floating values with FP32 seeds, or I8, U8 or I32
values with I32 seeds. `reverse=True` traverses each row backwards.
In either direction a reset clears the accumulator to zero immediately
before processing its element. The seed applies only until the first
reset. See [prefix schedules](b2_compiler_scan.md) for the floating
reassociation and signed overflow rules.

`inverse_cdf` uses I32 nonnegative masses. Each total must fit I32.
The first cumulative mass greater than the ticket identifies its
entry. `starts <= ticket < stops` identifies the winning interval.
For zero mass, pass ticket −1. The result is index −1 and interval
[0, 0). A zero-mass entry can never win. No random numbers are drawn.

## Launch admission

Within a stable sort by row length, the planner computes the minimum
number of physical cells at each feasible exact launch count. The
last row of a rectangular tile determines the smallest permitted
width that can cover the entire tile. For ranking this width must
also cover `k`. Larger widths only increase charges and restrict
capacity. The width choices need not be powers of two.

A tile covering sorted rows `[j, i)` at width `w` costs `(i-j)*w`.
For each group of equal ending widths, an increasing deque maintains
the minimum of `prior[j] - j*w` over legal starts, discarding starts
that would violate the program count, dense cell cap or staging byte
cap. A predecessor table reconstructs the chosen intervals. The
planner adds `penalty` cells per launch, favors fewer launches on a
tie and then uses the earliest start for each final interval. Static
pricing predicts neither compilation time nor simulated cycles.

- `Limits.programs`, `tile_elements` and `staging_bytes` apply to one
  launch. Staging charges the physical tile's logical runtime input
  and output ports, including the length vector.
- `launches`, `padded_elements` and `transitions` bound tile count,
  total dense cells including live samples, and visits to candidate
  starts. The transition cap applies before allocating the predecessor
  table.
- `input_bytes` and `result_bytes` apply separately to the logical
  inputs and compressed results. Temporary packing copies, immutable
  publication copies, comparison outputs, JIT caches, calibration
  cases and driver allocations are separate. These caps do not
  limit total process memory.
- The JIT, graph interpreter and RV64 backend apply their own resource
  limits to each specialized program. A feasible rectangle may still
  exceed one of these limits. `r.explain(program)` lowers every distinct
  shape and estimates cooperative work and packet utilization.

A native launch can use `device.launch(config.options(program.specialize(0)))`
with a selected `gpu.SimX` session. `config` is a `tuning.Config` with
no constexpr overrides. The schedule is common to every tile and the
kernel's static constants come from `Program`. The optional
`compare=rv64.Tolerance(...)` also compares device outputs against
the unscheduled graph, one dense tile at a time. Use `r.check` for
a separate compressed logical-row check. Its oracle uses FP64
statistics and softmax, sequential FP32 prefix arithmetic, and exact
integer sums. A failed output reports the first discrepancy in the
original row, including its tile and program.

## Choose and measure schedules

Use `backend="fold"` for cooperative reductions, `"scan"` for prefix
networks or `"rows"` for graphs containing both. Set `fold_warps`,
`fold_chunk`, `fold_wide`, `fold_min_width`, `fold_local_bytes`,
`scan_chunk`, `scan_wide` or `scan_min_width` as needed. The backend
requires each requested family to lower at least one live operation.
The ordinary tuning CLI reports per-stage packet and traffic estimates
with `explain SOURCE REQUEST INDEX --format rows`.

```python
from dataclasses import replace

import numpy as np

from aigpu_triton import ragged as r, tuning as t

p = r.Program(r.Shape([3, 0, 1, 7, 4, 2]), r.Operation("inverse_cdf"),
              dtype="i32", limits=r.Limits(programs=2))
values = np.arange(p.shape.elements, dtype="i4") % 5
draws = np.array([values[p.shape.row(i)].sum()-1 for i in range(p.shape.rows)], dtype="i4")
call = p.bind(values, tickets=draws)
base = p.config()
other = replace(base, scan_chunk=2, fold_chunk=2, fold_warps=2)
policy = t.Policy(t.Budget(repetitions=1, builds=2))
search = r.Search(t.Space([base, other], policy=policy), representatives=2)
selection = search.plan(p)
assert selection.reservation.invocations == 4
assert selection.describe()["application_runs"] == 3
checked = r.screen(call, search)
assert checked.passed == (0, 1)
print(checked.best, checked.digest())
```

`Search.plan` groups identical rectangles. Per group it sorts by live
samples, partitions into nearly equal counts and takes the lower median
of each band. Each representative's weight is its band population.
Per-study budgets and the aggregate `tuning.Quota` bound calibration.
These exclude the final checked invocation of each tile.

`screen` replays the cooperative schedules admitted for every shape,
ordering passing choices by static price. Every live result participates,
including tiles outside the calibration corpus. `work` bounds aggregate
predicted device work across replays. `compared_bytes` bounds the sum of
their compact output sizes. The search space's tolerance applies. Use
`checked.narrow()` to keep the passing choices. This test covers the
supplied call only. Actual measurement uses the selected SimX session,
a native cache and a distinct persistent study store. The tuning backend
checks every final payload against its current oracle, even on cache
hits. Signature reuse can carry timing choices across new values with
the same design, calibration names and weights. Exact reuse binds
measurement to the calibration inputs. Both still execute the final
tiles. Reported application instruction counts and peak cycles exclude
the calibration runs.

## Command line

The following commands use a new temporary directory. Keep the
environment variables from the first example. `APP_BUILD` and
`SIM_BUILD` are absolute configured application and matching RV64
tile runtime directories. Use the [native setup](b2_compiler.md).
This workload has three applications with the same two-row geometry.

```sh
set -eu
work=$(mktemp -d "$APP_BUILD/ragged-example.XXXXXXXX")
cd "$work"
python3 - <<'PY'
from dataclasses import replace
from pathlib import Path
import numpy as np
from aigpu_cc.frontend import write_checkpoint
from aigpu_cc.ir.codec import encode_json
from aigpu_triton import ragged as r, tuning as t

p = r.Program(r.Shape([3, 0, 1, 7, 4, 2]), r.Operation("inverse_cdf"),
              dtype="i32", limits=r.Limits(programs=2))
x = np.arange(p.shape.elements, dtype="i4") % 5
ticket = np.array([x[p.shape.row(i)].sum()-1 for i in range(p.shape.rows)], dtype="i4")
call = p.bind(x, tickets=ticket)
r.write_request("request.json", p)
write_checkpoint("inputs", call.inputs)
cfg = p.config()
alt = replace(cfg, scan_chunk=2, fold_chunk=2, fold_warps=2)
space = t.Space([cfg, alt], policy=t.Policy(t.Budget(repetitions=1, builds=2)))
Path("space.json").write_bytes(encode_json(space.describe()))
PY
rows() {
    python3 -m aigpu_triton.ragged "$@"
}
rows plan request.json > plan.json
rows route request.json --offset 4
rows route request.json --cell 0 0 3
rows explain request.json > explanation.json
rows reserve request.json --space space.json > reserve.json
rows screen request.json --space space.json --inputs inputs --accepted choices.json > screen.json
rows reference request.json --inputs inputs -o ref > reference.json
rows simulate request.json --inputs inputs -o sim > simulated.json
rows verify request.json --inputs inputs --results sim > audit.json
rows run request.json --inputs inputs -o device --build "$APP_BUILD" --runtime "$SIM_BUILD" \
  --cache cache --timeout 420 > device.json
rows tune request.json --inputs inputs -o first --space choices.json --store studies \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" --cache cache --timeout 420 > measured.json
rows tune request.json --inputs inputs -o repeat --space choices.json --store studies \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" --cache cache --timeout 420 \
  --require-cached --require-measured > repeated.json
python3 - <<'PY'
import json
from pathlib import Path

def read(name):
    return json.loads(Path(name + ".json").read_text())

assert read("screen")["screen"]["passed"] == [0, 1]
receipt = read("repeated")
assert receipt["result"]["decisions"][0]["hit"]
assert len(receipt["result"]["receipts"]) == 3
for name in ("simulated", "device", "measured", "repeated"):
    value = read(name)
    assert value["verification"]["exact"]
    assert value["result"]["output_sha256"] == read("reference")["result"]["output_sha256"]
print(receipt["result"]["application_instructions"])
PY
```

The request format is `aigpu.ragged.request.v1`. Supply `dtype`, an
`operation` object containing `kind` and its optional controls, and
exactly one of `lengths` and `offsets`. Optional `limits` and `penalty`
use the Python API defaults. The planner rebuilds the placement from
these inputs, even if a previous placement report already exists.
Use `--program-sha256` to pin its digest or `--call-sha256` to pin the
program and live inputs together.

`reference`, `simulate`, `run` and `tune` publish safetensors only
after comparing all compressed outputs. `verify` repeats this comparison
without relying on checkpoint metadata. Zero tolerances select raw
equality, including the sign of zero. Use `--atol` and `--rtol` for
floating checks. The separate tuning space policy applies during the
race, screen and winning image recheck. A comparison mismatch returns
exit code 3. The CLI does not independently attest who built or ran a
program. Keep native caches and tuning directories private.

```sh
cd "$APP_BUILD"
python3 -W error -m unittest discover -s "$SRC/tests/python/triton" -p 'test_ragged*.py'
python3 -W error -u "$SRC/tests/python/triton/test_ragged_simx.py" --runtime "$SIM_BUILD"
```
