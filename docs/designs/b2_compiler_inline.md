# Device functions and associative blocks

The [B2 block frontend](b2_compiler.md) specializes source into ordinary
TensorIR. A kernel can import arithmetic and memory helpers and pass
an associative operator to a reduction or scan. All specialization
decisions are static. Runtime data, including segment flags, remain
tensor inputs to the lowered graph.

## An executable example

Run this in a configured application directory with
`PYTHONPATH="$SRC/compiler:$SRC/python"`, NumPy and Python 3.12.
The leading axis in the example selects independent programs.

```python
import numpy as np
import aigpu_triton as gpu

kernel = gpu.from_source('''
@inline(effects="pure")
def add(left, right):
    return left + right

@inline(effects="read")
def prefix(src, starts, i):
    values = tl.load(src+i)
    flags = tl.load(starts+i)
    return tl.segmented_scan(values, 0, add, flags)

def accumulate(src, starts, dst, width: tl.constexpr):
    i = tl.program_id(0)*width + tl.arange(0,width)
    tl.store(dst+i, prefix(src, starts, i))
''')
values = np.arange(1, 11, dtype="f4").reshape(2, 5)
flags = np.asarray([[False, False, True, False, False],
                    [True, True, False, False, True]])
report = kernel[2](values, flags, np.zeros_like(values), 5, launch=gpu.Reference())
expected = [[1, 3, 3, 7, 12], [6, 7, 15, 24, 10]]
np.testing.assert_array_equal(report.outputs["dst"].array(), expected)
entry = report.compilation
assert entry.calls.explain_effect(0)[0].alias == "prefix"
assert entry.calls.networks[0].merges == 10
archive = gpu.Archive(entry)
verified = gpu.Archive.decode(archive.encode(), expected_sha256=archive.digest())
assert verified.variant.key() == entry.key()
```

The capture path for Python files uses `@gpu.inline` for a device
function and `@gpu.jit` for the entry point. Definitions are ordinary
trusted Python declarations at import time. The compiler reads their
source and recognizes a restricted AST. It never invokes a device
function as Python during specialization. Use `gpu.inline_source` or
`gpu.from_source` for text. The optional `helpers` mapping binds a
local name to an already captured `Inline`. A text module can also
declare helpers in dependency order ahead of one final kernel.
Declarations in the file must be reachable.

### Bindings, effects and limits

A direct name at capture time selects one immutable helper. Closures
take precedence over module globals. Bindings survive subsequent
changes to the Python names. Recursive calls, reassignment of a
helper name, Python function arguments and indirect calls are
unsupported. Ordinary values and tuples can travel through helper
arguments and returns. An unannotated helper argument accepts a
device value such as a tensor, pointer, block pointer or index.
A language scalar annotation checks the element type without a
cast, including when the argument is a block. `tl.constexpr` requests
a static literal. Only these arguments can have defaults.

The default `effects="all"` allows any legal device memory operation.
`"read"` permits loads and `"pure"` disallows all memory operations.
The check covers specialized nested calls. Statically disabled branches
have no effects. Stores across helpers and the parent use one ownership
table. A helper cannot circumvent masking, alias or race checks.

The default maximum inline depth is 12. At most 128 reachable helper
definitions, 4,096 specialized calls and 65,536 argument and return
descriptors are allowed by the default frontend. Tuples incur a charge
per occurrence including every child. Source bytes and AST nodes are
charged over distinct reachable definitions. Grid, emission, loop and
memory budgets apply to the entire specialization. The specialization
LRU includes the encoded size of the linked call trace in its payload
budget. This is a logical retention measure, excluding Python object
overhead.

The [call tree](../../python/aigpu_triton/calls.py) numbers calls in
entry order after evaluating argument expressions. `children()` returns
calls made directly by the entry. `children(i)` returns direct children
of call i. `exclusive(i)` subtracts descendant work, including the cost
of nested merge callbacks. `explain_effect(i)` gives the path to one
memory operation in source order. Definition ownership tracks emission
before slicing and optimization. Diagnostics include the original
filename, line, unrolled loop indices and active call sites.

Single definitions retain the version 1 archive format. Linked kernels
use version 2 and store a bounded topological source table, lexical
binding edges, call trace and TensorIR. Loading validates the links,
repeats specialization and compares the complete archive identity.
Retain an expected digest separately if comparing to a prior run.

## Merge schedules

- `tl.reduce(input, axis, combine_fn, keep_dims=False)` contracts adjacent
  pairs and carries an odd tail. Use `axis=None` for all block elements
  in logical order.
- `tl.associative_scan(input, axis, combine_fn, reverse=False, *, strategy="tree")`
  computes each inclusive prefix.
- `tl.segmented_scan(input, axis, combine_fn, heads, reverse=False, *, strategy="tree")`
  restarts immediately before any true head in traversal order. The
  boolean flags must broadcast to the input shape. Reversing the
  traversal reverses both the inputs and their flags.

One input can be a block or a tuple of one to eight equal-shaped
blocks with independent element types. For m components, the combiner
takes 2m positional arguments. The earlier interval contributes its m
components first. The later interval follows in component order.
The return has one element per component with unchanged shape and
dtype. The function must declare pure effects and use pointwise
primitives only, including in any nested calls. No lane selection,
width inspection or nested merge is allowed. An axis of length one
checks the parameter contract and has no merge calls.

The programmer supplies an associative operation. The compiler checks
the structural contract and cannot prove its mathematical properties.
The tree schedule contracts neighboring pairs and reconstructs missing
prefixes in fewer than twice the axis length in binary merges.
`strategy="doubling"` combines prefixes separated by powers of two,
using fewer rounds on long axes with more arithmetic. The merge order
of noncommuting operands is preserved. Floating-point results can
differ across schedules due to grouping. Inspect `entry.calls.networks`
for the independent axis count, extent, layers, merge count and call
IDs. `Layer.operands(i)` gives the local source pair in a layer.

[Reusable operators](../../python/aigpu_triton/sequence/operators.py)
include real and complex affine composition, stable smallest-index
argmax, scaled Euclidean norm, moments, log-sum-exp and softmax-weighted
prefix means. Import the selected helper under a direct name. These
examples assume finite input and representable intermediate values.
The scaled norm avoids directly squaring a large input.

## Segmented recurrence and sensitivities

For each sequence, channel and step, multiply the previous state by
the current scale and add the current shift. A reset substitutes zero
for the previous state. `sequence.Plan` takes batch, steps, channels,
time tile and strategy. It lowers at most sixteen tiles per launch.
The final tile specializes to its actual size. The forward tape stores
scale, initial state, reset bits and all computed states. The JVP
propagates perturbations of scale, shift and the initial state. The
VJP sweeps in reverse and adds the optional terminal seed to the last
state's upstream derivative. Both products differentiate the real
recurrence at the saved states. They do not model discontinuities
from FP32 rounding.

```python
import numpy as np
import aigpu_triton as gpu
from aigpu_triton import sequence as seq

launch = gpu.Reference()
initial = np.ones((1, 2), dtype="f4")
history = seq.Recording(initial, tile=3, strategy="doubling")
parts = []
for length in (5, 2):
    inputs = np.ones((1, length, 2), dtype="f4")
    flags = np.zeros((1, length), dtype=bool)
    if length == 2:
        flags[0, 1] = True
    update = history.append(inputs, inputs, flags, launch=launch)
    history = update.recording
    parts.append(inputs)
assert history.boundaries == (0, 5, 7)
np.testing.assert_array_equal(history.after(6).array(), [[7., 7.]])
np.testing.assert_array_equal(history.final.array(), initial)
direction = history.jvp(parts, parts, initial, launch=launch)
gradient = history.vjp(parts, initial, launch=launch)
np.testing.assert_array_equal(gradient[0].initial.array(), [[6., 6.]])
assert not seq.check_recording(direction, gradient).failures(rtol=0.)
```

`Recording` holds only the persistent chain of tapes and the terminal
state. `append` preflights the new retained byte and chunk totals,
runs one explicit backend and checks terminal bits against the last
recorded step. The previous version stays valid on failure. Branches
share their common prefix. `detach()` begins a new record at the same
state and cuts off gradients to older steps. `Retention` limits the
logical tape bytes of one version. Retaining old branches, update
reports or derivative products requires additional memory.

Inputs use contiguous row-major FP32 arrays and boolean reset arrays
or matching immutable TensorIR tensors. Nonfinite inputs and outputs
raise errors. A derivative sweep accepts one explicit launch target
or a sequence of targets in chronological order. Native capture
directories must be distinct for each chunk. The VJP returns products
in chronological order even though execution proceeds backward.

`check_recording` verifies primal and derivative continuity, cancels
internal boundary terms and compares the two external inner products
for each batch item. It accumulates finite FP32 products as exact
integer multiples of 2 to the power of −298. The residual is computed
before rounding the reported dots. Relative tolerance scales by the
larger sum of absolute products. The check detects transpose
inconsistency and cannot rule out errors shared by both products.

## Inspect and measure

The archive CLI supports `inspect ARCHIVE --format calls` and
`inspect ARCHIVE --format networks`. Use
`plan ARCHIVE --scalar-map --map-registers 2 --format registers`
to inspect register pressure and traffic. The equivalent Python
configuration is `gpu.Config(backend="map", map_registers=2)`.
The tuner exposes allocation, order, local byte limits, fusion sizes
and peepholes. The map estimate counts 32-byte global sectors and
local spill passes. It samples up to sixteen eight-lane warps per
map by default, always including the last warp. `all_warps` marks
exhaustive request counts. The estimate omits inter-warp cache reuse.
Compute and memory service weights guide candidate pruning only.

From the configured application tree, use the matching RV64 tile
runtime for the native test.

```sh
export PYTHONPATH="$SRC/compiler:$SRC/python"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
python3 -B -W error -m unittest discover -s "$SRC/tests/python/triton" -p 'test_*.py'
python3 -B -W error "$SRC/tests/python/triton/test_inline_simx.py" --runtime "$SIM_BUILD"
```

The native fixture builds a measured two-choice register study, reopens
the linked archive, verifies exact readback and loads the winning
module from a private cache. It then launches separate forward, tangent
and adjoint programs and reuses each for two connected chunks.
On the RV64 WGMMA-RS SimX build, the standalone dyadic recurrence ran
56, 67 and 84 stages respectively with exact reference agreement. The
streamed transpose check used 192 external products with zero residual.
The results cover this compiler configuration and software simulation.
They establish no RTL throughput or physical hardware timing.
