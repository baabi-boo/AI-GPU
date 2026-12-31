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
