# TensorIR and the B2 compiler

This experimental, source-tree compiler keeps its dependencies separate from
the installed `vortex_ai` package. The static tensor dialect can be used
with Python 3.12 and the standard library. Converting logical arrays and
running the CPU interpreter require NumPy. Use the compiler directory on
`PYTHONPATH` in a configured build directory.

```sh
SRC=$(pwd -P)
mkdir -p ../build-compiler
cd ../build-compiler
"$SRC/configure" --xlen=64 --profile=aigpu-b2-tile --osversion=ubuntu/focal --tooldir="$TOOLS"
export PYTHONPATH="$SRC/compiler:$SRC/python"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
python3 -m unittest discover -s "$SRC/tests/compiler" -p 'test_*.py'
```

## Compile a static graph and inspect its types

```python
from aigpu_cc.ir import Builder, Tensor, dumps, loads, format_ir
from aigpu_cc.reference import evaluate

b = Builder("projection")
a = b.input("a", (3, 5), "i8")
w = b.input("w", (4, 5), "i8", "column")
bias = b.constant("bias", Tensor.from_array([-1, 0, 1, 2], dtype="i32"))
acc = b.op("matmul", a, w, bias, transpose_b=True, name="acc")
y = b.op("requantize", acc, shift=2, minimum=0, name="y")
graph = loads(dumps(b.finish(y)))
print(format_ir(graph))
inputs = {a: Tensor.splat(graph.types[a], 2), w: Tensor.splat(graph.types[w], 3)}
print(evaluate(graph, inputs)["y"].array())
```

The three rows are all `[7, 8, 8, 8]`. Here `evaluate` explicitly selects
the CPU reference interpreter. It provides a numerical baseline and never
starts the accelerator, SimX or an RTL model.

## Program contract

`aigpu_cc.ir` uses immutable, single-result definitions in topological
order. A definition must be unique across inputs, constants and operations.
Every operand refers to an earlier definition. An output can refer to any
value including an input. Repeated output names are rejected. Every
construction and load checks the op signature, infers result types,
normalizes negative axes and defaults, and rejects unconsumed attributes.
Graph slicing preserves the order of retained definitions. Input
specialization binds exact types, including layout, to immutable constants.

The JSON format is `aigpu.tensor-ir.v1`. Use `dumps` and `loads` for
round trips, `to_record` and `from_record` for structured interchange,
and `format_ir` for human inspection. The latter replaces constant
payloads with hashes. An interchange object has exactly `format`, `name`,
`inputs`, `constants`, `nodes` and `outputs`. Value records include their
name and type. Constants also carry standard padded base64 data. Nodes
include `op`, ordered `inputs` and `attrs`. Duplicate JSON keys, extra
fields and noncanonical binary encodings are invalid. Canonical JSON
fingerprints include the input and output order and the complete constant
bytes. They establish content identity, with no producer authentication.
A graph admits up to 65,536 definitions, 1,048,576 operand uses, and a
64 MiB JSON document.

Shapes are static, with up to eight positive dimensions or `()` for a
scalar. Each extent fits positive signed INT32 and the tensor byte size
fits a 48-bit address. Empty slices and empty reductions are rejected.
Logical indices use row-major axis order. Column storage swaps just the
last two physical axes. All outer batch axes retain row order. Reshaping
uses logical C order. Transpose, reshape, slice, broadcast, squeeze,
unsqueeze, gather, concatenate, stack and repetition materialize row
layout. Use `relayout` to change physical storage explicitly.

Tensor payloads are immutable bytes. Supported types are `bool` (a byte
equal to zero or one), `i8`, `u8`, `i32`, `fp16`, `bf16` and `fp32`.
Multiple-byte elements are little-endian. `Tensor.from_array` accepts
logical elements and checks integer ranges. Explicit floating conversions
can lose precision. BF16 is rounded from FP32 to nearest even and its
NaNs are quieted. `Tensor.array()` exposes a read-only logical NumPy
array. BF16 is widened to FP32. Use the raw byte constructor to preserve
an arbitrary payload including signaling NaNs. Reindexing copies the
stored bits.

## CPU arithmetic

The CPU interpreter evaluates only definitions needed for outputs and
retains the full input signature. `Limits` constrains the maximum elements
per operand or result, estimated scalar work and attention score matrix
size. It does not certify a process memory ceiling. Each invocation owns
its argument bindings and optional observation callback. A failed
arithmetic operation aborts the run and returns no output mapping.

* Binary arithmetic requires equal types and follows trailing-axis
  broadcasting. Integers are widened and range checked. Overflow,
  integer division by zero and out-of-bounds gather or scatter indices
  raise `ArithmeticFault`. Signed division rounds down with the
  associated remainder. Negative dynamic indices are invalid.
  Float-to-integer casts truncate finite values with optional saturation.
  Nonfinite input to an integer cast raises a fault.
* Floating arithmetic uses FP32 working values before result conversion,
  with NumPy's floating exception values. Reduction order, elementary
  functions and NaN payload selection can depend on the host library.
  These are reference calculations with no TFR bit-equivalence claim.
  Numeric comparisons and logical operations produce booleans. Sums,
  cumulative sums and matrix or convolution products accumulate to
  INT32 or FP32. A conservative worst-case integer product bound is
  checked statically. Bias overflow is checked before activation.
* Matrix batch axes broadcast. Transposition affects the two innermost
  axes only. The optional third operand is an accumulator-typed,
  broadcastable bias. INT8 and UINT8 support no activation or ReLU.
  Floating matrices additionally admit SiLU and exact-formula GELU.
  Grouped 2D convolution uses NCHW and OIHW. Spatial padding is in
  top, left, bottom, right order. Max pooling excludes padding. Average
  pooling includes zero padding only with `include_pad=True`.
* Reduction axes are unique. Top-k returns INT32 indices with original
  position breaking exact ties and rejects NaNs. Scatter-add processes
  duplicate destinations cumulatively. Norms use all axes from
  `axis` through the final dimension. Scale and bias have this exact
  suffix shape. SwiGLU and GeGLU apply the activation to operand zero.
* Attention uses batch, head, sequence, feature order and contiguous
  groups of query heads per KV head. Causal and window masks align the
  last key with the last query. Boolean masks use true for visible keys.
  FP32 masks are additive. An entirely masked row has zero weights.
  Rotations support adjacent pairs or half-split pairs with a preserved
  tail.
* Quantization uses a positive finite FP32 scale and an optional integer
  zero point. Both broadcast to the source shape. Values round to
  nearest even before addition of the zero point and saturation.
  `requantize` instead multiplies INT32 by a positive 31-bit integer,
  shifts by zero to 62 places with floor or nearest-even rounding,
  adds a zero point and clamps to the chosen byte range.

## Compile, run, replay and export a bundle

Continue the Python example in a fresh directory to prepare a graph, a
weight checkpoint and a runtime input checkpoint.

```python
from pathlib import Path
from aigpu_cc.frontend import write_checkpoint

Path("projection.json").write_bytes(dumps(graph))
write_checkpoint("weights", {"proj.weight": inputs[w]})
write_checkpoint("example", {"a": inputs[a]})
```

Run these commands in the same directory with the previous environment.
The compiler and CLI use NumPy. The Python SDK adapters also require
`$SRC/python` on `PYTHONPATH`.

```sh
python3 -m aigpu_cc weights weights --digests
python3 -m aigpu_cc compile projection.json --target reference --weights weights --bind w=proj.weight -o host.bundle
python3 -m aigpu_cc inspect host.bundle --format plan
python3 -m aigpu_cc run host.bundle --checkpoint example -o host-run
python3 -m aigpu_cc verify host.bundle --checkpoint example --run host-run
python3 -m aigpu_cc export host.bundle --checkpoint example --run host-run -o checked
python3 -m aigpu_cc weights checked --digests
```

An explicit `reference` target runs the optimized graph on the CPU.
The CLI also accepts `--inputs DIR` with one `NAME.bin` per input in
physical layout. Checkpoints store logical row-major arrays. Repacking
moves storage words, preserving BF16 payload bits. The example embeds
the projection weight at compile time. Every other input remains in the
compiled signature. Specify one `--bind INPUT[=KEY]` per embedded key.
The CLI embeds up to 48 MiB of new parameter bytes, subject to the graph
and bundle size limits.

A bundle stores the source graph, exact compiler options, schedule, arena
plan, program steps, change history and canonical SHA-256. Loading verifies
the digest, recompiles the graph and requires an exact plan match.
Supply `--sha256` to pin a known bundle on inspect, run, verify or export.
Stored hashes provide consistency checks. They cannot identify the author
of an untrusted report. Bundles and output directories require fresh paths.
Runtime outputs and the success report are published together in
`RUN/outputs` after all steps succeed. A failed execution can leave a
failure marker and diagnostic commands in the run directory.

Verification checks input bytes and types, replays scheduled operations
and compares every output byte against a fresh evaluation of the original
graph. It checks each retained DXA panel and response against the stored
report, reconstructs both 64-byte input rows for every slot, validates
reported command counts and recomputes split reductions. This is an offline
consistency check. For full raw model event auditing retain the separate
device traces. Export repeats verification and publishes only the checked
outputs, with the bundle and report digests in checkpoint metadata.

## Rewrites and placement

Use `aigpu_cc.program.compile_graph(graph, target="reference")` or pass
an explicit `Options` object. Graphs are pure SSA programs. The optimizer
prunes unreachable work, composes shape changes and slices, eliminates
identical expressions and folds bounded exact constants. Matrix,
convolution and attention products retain operator provenance. It can
fold integer operand transposes into a product, then combine single-user
bias and activation chains without crossing a cast or public result.
`--no-constant-folding` and `--no-epilogue-fusion` disable these passes.
The verification graph and optimized graph must both fit the scalar work
limits.

The scheduler compares source, depth-first and greedy dependency orders.
`--order` selects one. Each trial allocates an aligned arena with inclusive
last-use intervals. Inputs and constants are packed before execution.
Byte-preserving aligned views extend the underlying allocation's lifetime.
A separate interval sweep checks the final addresses for conflicts.
`--no-views` requests materialization, `--preserve-inputs` prevents reuse
of input and constant storage, and `--max-bytes` caps the compiled arena.
The execution `--arena-limit` also bounds aggregate input bytes. Host
scratch, interpreter arrays and report storage are additional.

The following command only compiles a DXA program. It requires no model.

```sh
python3 -m aigpu_cc compile projection.json --target dxa --weights weights --bind w=proj.weight --authorize-host add --authorize-host requantize -o dxa.bundle
python3 -m aigpu_cc inspect dxa.bundle --format plan
```

The DXA target is a host driver for the existing P248
`dxa-int8-gemm` client and its checked, reusable
`dxa-cold-kpair-sim` build. It requires live signed INT8 matrix or
grouped convolution products. All products must meet that contract.
Other live computation, including fused bias and activation, requires
explicit host permissions. There is no retry on the CPU. Packing,
layout views, address arithmetic, panel extraction, checked split-K
reduction and final placement are host operations. Every native tile
is 4 by 16 by 4 with zero-filled tails. Convolutions collect just the
current panel from NCHW and OIHW inputs. The tiler searches rectangular
blocks and minimizes pair count, command count, host bytes and depth
splits in that order. The default budgets allow 512 useful tiles per
call, 128 calls and 256 paired model processes per program. Smaller
`--tiles-per-call` limits can add commands or padding. Use `--max-calls`,
`--max-pairs` and `--encoding stored|fixed|tail` to set transport policy.

To submit the device bundle, point `CLIENT` and `MODEL` at trusted
absolute build paths with a matching build receipt. The run directory
must be outside the model directory. The compiler invokes executable
code from those paths. Choose trusted builds. The optional `--trace`
flag retains the raw model streams per command.

```sh
python3 -m aigpu_cc run dxa.bundle --checkpoint example --client "$CLIENT" --model "$MODEL" --trace -o dxa-run
python3 -m aigpu_cc verify dxa.bundle --checkpoint example --run dxa-run
```

The model invocation is conditional on a valid external model build.
Host tests exercise panel packing, scalar differential checks, receipt
validation, failure handling and offline replay with controlled transport
fixtures. These tests establish no successful model execution, SimX
parity, hardware throughput or completed roadmap wave.

## Checkpoint and SDK adapters

`aigpu_sdk.weights.open_weights` accepts a file, a Hugging Face
`.index.json` with sibling shard names, or a directory with exactly one
of `model.safetensors` and `model.safetensors.index.json`. All headers
are validated at open. Indexed names and the optional total byte count
must match the actual shards. The store opens ordinary regular files,
rejects symlink shard names and checks file identity during reads.
`WeightLimits` bounds the index, headers, tensors, shards, payload and
individual or combined eager reads. The working set also includes
temporary arrays and Python objects.

```python
from aigpu_sdk.weights import open_weights
from aigpu_sdk.checkpoint import save_weights

with open_weights("weights") as store:
    print(store.metadata, store.index_metadata, store.keys())
    print(store.info("proj.weight"), store.shard_metadata("proj.weight"))
    print(store.array("proj.weight", rows=(0, 2)))
    receipt = save_weights("repacked", store, names={"w": "proj.weight"})
receipt.verify()
```

The store returns owned raw bytes, bounded byte chunks, or independent
NumPy arrays. BF16 and FP8 E4M3FN widen to FP32 on array access. The
other supported encodings are F32, F16, I8, U8, I32 and BOOL. Use
`raw` for exact bytes. Common file metadata and index metadata remain
separate. `save_weights` takes an open store or a mapping of SDK
`TensorData` values and writes a new directory. It streams whole
tensors in sorted key order and rejects a tensor larger than
`max_shard_bytes`. Resharding defaults to common file metadata.

`aigpu_cc.frontend.WeightBinding` optionally selects first-axis rows,
pins their raw SHA-256 and applies an axis permutation before converting
to the argument's physical layout. `plan_bindings` checks the full
selection before loading payloads. `read_checkpoint` requires the exact
argument set. FP8 requires an explicit conversion outside TensorIR.

Use `import_sdk` on a validated SDK `CompiledGraph` from
`aigpu_sdk.compiler`. The returned object retains original external
names and translates arguments with `feeds`, model weights with `bind`
and results with `results`. The adapter follows the SDK graph's 2D
matrix views, explicit normalization and cast boundaries and statically
growing cache appends. A packed SwiGLU splits gate then up. Rank-three
attention means batch, sequence, width. Attention variants lower to
the TensorIR attention calculation. Rotary embedding needs explicit
cosine and sine operands. Unsupported attributes and ambiguous
non-square causal attention are rejected. This adapter is scoped to the
information retained by the SDK graph. It does not interpret arbitrary
PyTorch programs or guarantee framework operator coverage.

## Shape specialization

A shape template pairs a fully checked witness graph with bounded
dimensions and optional integer attribute formulas. Every symbol must
occur directly on an input axis. Repeated occurrences enforce equal
extents. Derived expressions support checked signed arithmetic,
positive-divisor floor and ceiling division, modulo, minimum and
maximum. The remaining canonical attributes stay fixed, including
normalized reshape extents and slice endpoints. Parameterize these
explicitly when they must track runtime shapes.

```python
from aigpu_cc.shapes import Dim, Family, ShapeTemplate
from aigpu_cc.program import Options

batch = Dim("batch", 1, 4)
template = ShapeTemplate(graph, {"a": {0: batch}})
Path("projection.template").write_bytes(template.dumps())
family = Family(template, Options("reference"), max_entries=4)
print(family.run(inputs).outputs["y"].array())
write_checkpoint("full-inputs", inputs)
```

Matching checks argument names, rank, dtype, layout, fixed dimensions
and all equality constraints. Specialization reinfers every node and
can reject individual assignments. `Family` coalesces concurrent
compilations and evicts the least recently used specialization by count
and encoded bundle bytes. `require_cached=True` rejects a cold shape.

```sh
python3 -m aigpu_cc compile projection.template --dim batch=2 --target reference -o two.bundle
python3 -m aigpu_cc audit-shapes projection.template --target reference
python3 -m aigpu_cc compile-shapes projection.template --target reference -o family
python3 -m aigpu_cc verify-shapes family
python3 -m aigpu_cc select family --checkpoint full-inputs -o selected.bundle
python3 -m aigpu_cc run selected.bundle --checkpoint full-inputs -o selected-run
python3 -m unittest discover -s "$SRC/tests/python/sdk" -p 'test_*.py'
```

Grid enumeration checks the Cartesian product size before allocation.
The CLI defaults to 256 assignments. An audit reports rejected variants
and returns status 3 when any fail. Compilation publishes a complete
archive only if all requested assignments fit. The Python
`ShapeArchive.build` API also accepts an explicit subset. Selection
uses checkpoint headers alone, then verifies the chosen bundle against
the specialized source and exact compilation options. Pin a trusted
archive digest with `--sha256` for selection or full verification.
