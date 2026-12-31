# Compiling Einstein sums

Use the static [TensorIR compiler](b2_compiler.md) to turn a floating
Einstein equation into an ordinary graph. The front end can search for
a parenthesization, trace specific products and produce the reverse
pass for every input. The device benchmark compares different trees
against the **same exact expression**. It uses RV64 SimX and reports
simulator counters. Native execution is optional and explicitly selected.

## First graph

Use Python 3.12 and NumPy with `SRC` set to this checkout and
`PYTHONPATH="$SRC/compiler:$SRC/python"` exported. In this example two
batches share the same keys. The last two logical axes of the key
array use column-major storage.

```python
import numpy as np
from aigpu_cc import Builder, Tensor, TensorType
from aigpu_cc.ir import format_ir
from aigpu_cc.passes import einsum as es

q = TensorType((2, 2, 3, 5), "fp16")
k = TensorType((1, 2, 4, 5), "fp16", "column")
equation = es.Equation("bhqd,bhkd->bhqk", [q, k])
plan = es.Plan(equation)
graph = plan.graph(names=("queries", "keys"))
print(format_ir(graph))
assert len(graph.nodes) == 1 and graph.nodes[0].options["transpose_b"]
assert plan.winner.cost.flops == 480
assert plan.winner.cost.peak == 192
path = es.witness(plan, 34, 4)
address = path.visits[-1].product.right
assert address.coordinate == (0, 0, 2, 4)
assert address.byte == k.byte_offset(address.coordinate)

# Compose the contraction with other operators, sharing the same input.
b = Builder("squared_distance")
x = b.input("x", q)
y = b.input("y", q)
e = b.op("sub", x, y)
loss = es.einsum(b, "bhqd,bhqd->", e, e)
assert b.type(loss).shape == ()
print(format_ir(b.finish(loss)))

rng = np.random.default_rng(9)
def sample(spec):
    return Tensor.from_array(rng.integers(-4, 5, size=spec.shape)/4., spec)

case = es.Case(equation, sample(q), sample(k), seed=sample(equation.output.type))
program = es.Program(plan, gradients=True)
raw = program.interpret(case)
assert program.check(case, raw).require().exact
outputs = program.public(raw)
assert outputs["dx1"].type == TensorType(k.shape, "fp32", "column")
```

`es.einsum(builder, expression, *values)` infers the signature. To reuse
a path, first make a `Plan` from concrete types and call
`plan.append(builder, *values, choice=0)`. Separate input slots can refer
to the same symbolic name. Applying TensorIR autodiff to the composed
graph then accumulates all contributions to that name. A standalone
`Program` has one distinct parameter per slot, named `x0`, `x1`, and so on.

### Expression syntax

- Use ASCII letters, commas, at most one `...` per term and an optional
  `->` followed by a result subscript. Whitespace is insignificant.
  An empty term denotes a scalar. For example, `,i->i` scales a vector.
- Repeated labels within one term take a diagonal and require equal
  extents. A label shared between operands broadcasts size one. Ellipses
  align on the right. The trace names the anonymous dimensions `@0`,
  `@1`, etc., from left to right.
- An implicit result retains the ellipsis and all letters occurring
  exactly once, in ASCII order. Explicit result labels must be unique
  and present in the operands. All other labels are summed, including
  implicit dimensions if an explicit result omits the ellipsis.
- Up to 16 operands are supported. Each original operand and the final
  result must fit TensorIR's positive static dimensions and rank limit
  of eight. Shapes never imply broadcasting between different labels.
  Inputs may be FP16, BF16 or FP32 in either supported layout. The
  result is row-major FP32.

## What the planner optimizes

Each leaf takes diagonals by permutation, reshape and strided gather.
The index vector uses an `arange` operation. A flattened diagonal must
fit a signed I32 dimension. For three or more equal axes, the compiler
can use repeated smaller gathers. A label local to only one input and
absent from the result is summed before combining that input with others.

For each binary split, shared labels that remain live are batch axes.
Other shared labels are the inner reduction. A split with no reduction
uses broadcast multiplication. A reduction uses a batched matrix
product after aligning singleton dimensions and grouping the free and
summed axes. A transpose flag can keep a suitable existing operand
permutation. More than six batch axes require batch flattening. After
each join, the result retains just the labels required by remaining
inputs or the final answer. Singleton dimensions stay small until an
operand introduces the larger extent.

The default `Policy(strategy="exact")` considers all ordered binary
splits of each subset. It evaluates the child with the better live
memory ordering first. Every path for a given subset presents the same
typed result and retained size to its parent. Three monotonically
increasing costs therefore suffice to prune dominated alternatives.

| Quantity | Charge |
| --- | --- |
| `flops` | One per input to a sum, one per pointwise product, two per multiply-accumulate |
| `traffic` | Full logical inputs and output of every emitted operation, even potential views |
| `peak` | Maximum temporary bytes including a producing step and the operands it retires |

Peak excludes external arguments. `largest` limits an individual
generated tensor. These logical costs precede optimization, aliasing
and aligned arena allocation. None represents measured cache or
memory bus traffic. Each standalone graph's reported costs are checked
against a separate walk of its emitted SSA lifetimes.

The solver retains a frontier of undominated triples. Pick
`objective="flops"`, `"traffic"` or `"peak"` to put that cost first.
`Limits` cap logical cost and search work separately. Exact search on
`n` inputs visits `3**n - 2*2**n + 1` ordered partitions. `trials`
bound combinations of child alternatives, `comparisons` bound dominance
checks and `states` count retained insertions including later evictions.
An exhausted search fails. Use `strategy="greedy"` explicitly for
larger problems, or supply a binary path such as
`path=((0, 2), (1, 3))`. Greedy selection prices one join at a time
and can miss feasible or better trees.

This optimality is over the specified deterministic local recipes,
operand orientations and contiguous subtree evaluation orders. It
does not include arbitrary fusion, alternative index groupings,
permutations within a group or generated kernel schedules.

## Numeric checks

FP32 reductions and pointwise products round within each emitted
operator. For matrix inputs, `precision="auto"` keeps matching formats
and promotes unlike formats to FP32. `"fp32"`, `"fp16"` and `"bf16"`
explicitly select a common matrix input format, including for
intermediate products. Choosing a tree can change rounding and
overflow. Low-precision operands in a generated reverse pass also
require the [autodiff policy](b2_compiler.md) option
`low_precision_products=True`.

The independent checker enumerates the **original**, unoptimized
sum, decoding each selected input directly from its physical bytes.
Every finite FP32, FP16 or BF16 is an integer multiple of
`2**-149`. Python integer products and sums retain all bits until
one final nearest-even rounding to FP32. Exact zero becomes positive
zero. Nonfinite selected values and finite-range overflow fail.
A supplied FP32 seed substitutes for each input factor in turn,
accumulating into the input's actual physical coordinates. No division
by a factor is required, including for zero inputs. An adjoint for a
diagonal has zero off-diagonal entries. The check measures the ideal
real multilinear operation and its derivative, including when reduced
precision was selected in the compiled graph.

`es.charge(equation, gradients=True)` reports the work and payload
needed before allocating adjoints. The oracle budget counts factor
operations and the mathematical bit storage of the accumulators plus
FP32 output payloads. Input tensor storage, Python object overhead,
temporary immutable copies and interpreter or device execution have
separate costs. This enumerator is intended for small diagnostic
cases. `es.point` and `es.Routing.offsets` allow examining individual
outputs or slices of a reduction.

```python
from aigpu_cc import Tensor, TensorType
from aigpu_cc.passes import einsum as es

eq = es.Equation("i->", [TensorType((3,), "fp32")])
x = Tensor.from_array([2.**100, 1., -2.**100], dtype="fp32")
point = es.point(eq, x, ordinal=0)
assert point.lost_bits == 101 and point.word == 0x3f800000
print(point.describe())
```

`lost_bits` is the floor of the base-two logarithm of the sum of
absolute products divided by the magnitude of the exact sum. It
describes cancellation, independent of the compiler's chosen tree.
It is zero for an all-zero fiber and absent for exact cancellation
of nonzero products. The case summary identifies the earliest result
with the worst ratio. Zero tolerances request byte equality, including
the sign of zero. Positive tolerances compare against the magnitude of
the correctly rounded answer.

## Command line and native comparison

Set `APP_BUILD` and `SIM_BUILD` to absolute paths for the
[configured application and RV64 SimX runtime](b2_compiler.md). The
following workload trades a lower operation count against lower
temporary storage. It runs both candidate trees and every input
gradient.

```sh
set -eu
work=$(mktemp -d "$APP_BUILD/einsum-example.XXXXXXXX")
cd "$work"
python3 - <<'PY'
import numpy as np
from aigpu_cc import Tensor, TensorType as T
from aigpu_cc.frontend import write_checkpoint
from aigpu_cc.passes import einsum as es

eq = es.Equation("abc,bd,ce,def->af", [
    T((2, 3, 4), "bf16"), T((3, 5), "fp32"), T((4, 2), "fp16"), T((5, 2, 3), "fp16")])
plan = es.Plan(eq)
assert len(plan.frontier) == 2
assert [(p.cost.flops, p.cost.peak) for p in plan.frontier] == [(336, 320), (348, 264)]
rng = np.random.default_rng(593)
def value(spec):
    return Tensor.from_array(rng.integers(-4, 5, size=spec.shape)/4., spec)
args = [value(term.type) for term in eq.terms]
case = es.Case(eq, *args, seed=value(eq.output.type))
es.write_request("request.json", plan)
write_checkpoint("vectors", case.inputs)
PY
contract() {
    python3 -m aigpu_cc.passes.einsum "$@"
}
contract plan request.json --details --choice 1 --freeze small.json > frontier.json
contract route small.json 3 --summand 5 > route.json
contract compile small.json --gradients --output graph.json > graph-info.json
contract reference small.json --gradients --inputs vectors --output checked > reference.json
contract estimate request.json --gradients --repetitions 2 > estimate.json
contract measure request.json --gradients --repetitions 2 --inputs vectors \
  --archive runs --build "$APP_BUILD" --runtime "$SIM_BUILD" --cache cache --timeout 420 > measured.json
digest=$(python3 -c 'import json; print(json.load(open("measured.json"))["report_sha256"])')
contract replay request.json --gradients --repetitions 2 --inputs vectors \
  --archive runs --timeout 420 --report-sha256 "$digest" > replay.json
cmp measured.json replay.json
python3 - <<'PY'
from pathlib import Path
import json
def read(name):
    return json.loads(Path(name+".json").read_text())
assert read("estimate")["invocations"] == 4
assert read("reference")["verification"]["raw_exact"]
assert len(read("route")["visits"]) == 7
assert len(read("replay")["accepted"]) == 2
print("Selected path", read("measured")["best"])
PY
```

Requests use `aigpu.einsum.request.v1`. Supply the expression and an
`operands` list of objects with `shape`, `dtype` and optional `layout`.
The `policy` object and explicit `path` are optional. `--freeze` writes
a selected binary path with expanded search settings. The selected
tree then has index zero when loaded. Use `--tree-sha256` or
`--case-sha256` where available to require the recorded identity.
`--gradients` adds an FP32 `seed` argument matching the result. Native
and host checks consume the same safetensors names. A compiled raw
TensorIR graph can use generated seed and result names. See the
`compile` output for that mapping.

Use `--choices` for a nonempty subset of the frontier. `--wmma`
requests WMMA explicitly and requires compatible graph operands.
`--paths` and `--invocations` bound the campaign size. `--work`
limits aggregate lowered work. `--arena-bytes` counts two full arenas
per invocation, independent of compilation, executable, transcript
and archive sizes. All selected paths must lower within the given
limits before the first build. Keep caches in trusted private
directories outside the source checkout.

Each path uses a fresh result directory per repetition. The ranking
uses the median final maximum core cycle counter, then the worst such
count, median summed instructions and path index. It excludes paths
that miss the requested tolerance on any output. Every repetition of
a path must agree byte for byte. A complete report with no accepted
path returns status 3. A failed `reference` check also returns status
3 and withholds the output checkpoint. Invalid requests and launch
errors return status 2. An interrupted measurement can leave a partial
directory without a final report. `replay` rechecks the lowered
programs, modules, arenas, metrics, exact comparisons and ranking
from the archive. It does not establish the provenance of stored
data. Keep the report digest separately.

For the tests, run the following from a configured application
directory using the same environment.

```sh
cd "$APP_BUILD"
python3 -W error -m unittest discover -s "$SRC/tests/compiler" -p 'test_einsum*.py'
python3 -W error -u "$SRC/tests/compiler/test_einsum_simx.py" --runtime "$SIM_BUILD"
```
