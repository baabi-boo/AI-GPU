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

## Scalar RV64 tile backend

The separate `aigpu_cc.rv64` target takes the same TensorIR graph,
optimizes it, selects a serial arena schedule and emits a multi-entry
Vortex C++ program. Each materialized operation has a kernel symbol.
The device reads and writes the planned physical storage directly.
Each grid-stride loop distributes independent elements or groups.
Reductions walk the reduction domain inside one logical task.
Convolution handles grouped filters and padding. Attention streams dot
products in several passes without a score matrix. Top-k rescans the
axis with stable index tie breaking. FP16 and BF16 values use explicit
storage conversions, with FP32 working arithmetic. Integer computation
uses wider intermediates and checked result narrowing.

This baseline uses scalar RV64IMAFD code and Vortex SIMT control. The
cross compiler emits the instructions and allocates registers. The
backend has no implicit operator fallback. It rejects programs with no
materialized operations after optimization. A successful run is SimX
evidence for this four-core profile. It establishes neither RTL parity
nor measured hardware performance.

### Build and run

Use the configured, out-of-tree application build from above. The
application and the prebuilt SimX tree must use the same source root,
toolchain directory, generated headers and effective B2 tile
configuration, including `WGMMA_RS`. Use a matching host compiler in
`PATH`. The default runtime root is the application build. To build
both from scratch in one root, start in that root and run

```sh
APP_BUILD=$(pwd -P)
SIM_BUILD="$APP_BUILD"
make -j1 -C hw
make -j1 -C sw/kernel CONFIGS=-DWGMMA_RS
make -j1 -C sw/runtime stub simx CONFIGS=-DWGMMA_RS
```

For a separate matching prebuilt runtime, build only the headers with
`make -j1 -C hw`, set `APP_BUILD` to the configured application build
root, and set `SIM_BUILD` to the separate runtime build root. Application
compilation uses private job directories and reads the prebuilt kernel
archive and runtime libraries in place. Run the following in the
directory containing `projection.json`, `weights` and `example`.

```sh
python3 -m aigpu_cc.rv64 plan projection.json --weights weights --bind w=proj.weight > plan.json
python3 -m aigpu_cc.rv64 compile projection.json --weights weights --bind w=proj.weight \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" --mode serial --cache native-cache -o native-module
python3 -m aigpu_cc.rv64 inspect native-module --format inventory
python3 -m aigpu_cc.rv64 run native-module --build "$APP_BUILD" --runtime "$SIM_BUILD" \
  --checkpoint example -o native-run
python3 -m aigpu_cc.rv64 verify native-module --checkpoint example --run native-run
python3 -m aigpu_cc.rv64 profile native-module --checkpoint example --run native-run --trace > trace.json
python3 -m aigpu_cc.rv64 export native-module --checkpoint example --run native-run -o native-output
```

The example uses a separate fence per launch. The default grouped mode
submits a single command list. `--block` chooses a whole number of
eight-lane warps, from 8 to 64 threads. `--max-blocks` caps the grid
for each stage at up to 1,024 CTAs. A module can contain at most 256
kernels with at most 64 operands each, 256 MiB of arena storage and
1,048,576 logical thread completion records. The default estimated
scalar work budget is 100 million. `--max-work` adjusts this admission
limit. The estimate does not predict simulator run time. `--timeout`
bounds external tool execution in seconds. Define larger budgets
explicitly for long applications.

`--cache` enables a cooperative, owner-controlled native module cache.
Its keys include the lowered graph and options, generated source, tool
and dependency identities, configuration, runtime stamps, native source
and validator snapshots. A writer holds an advisory directory lock
across compilation and publication. Entries are immutable. A bad hit
raises an error. A full cache requires another directory or a larger
explicit budget via the Python API. By default the cache admits 256
entries totaling up to 1 GiB in declared manifest and member sizes.
`--require-cached` rejects cold variants. The Python `rv64.Family`
can warm a bounded shape grid and select by exact runtime tensor types.
A running family requires a warm cache by default.

### Inspection, protocol checks and numerical evidence

Compile and run only trusted programs with known builds. Content checks
and optional digest pins provide integrity. They cannot establish
producer identity or prove that arbitrary machine code implements a
graph safely. Use `--sha256` to pin a module and `--run-sha256` to pin
an archived run. The native module directory contains the source graph,
launch descriptor, generated C++, ELF, packed image, disassembly,
compiler records, source snapshots and a canonical `module.json`.
Reading checks records with the current local validator, reconstructs
the plan and emitted source, rebuilds initialized bytes from ELF
sections, resolves all launch aliases and verifies the packed footer.
For the Vortex2 loader, the host aligns the footer by padding its name
blob and adjusting every name offset. The loadable bytes stay identical.
Instruction counts refer to the static entry bodies. Called library
functions are outside those counts.

`Session` compiles a local host launcher once and runs each invocation
in a fresh process with `VORTEX_DRIVER=simx`. The launcher resolves
every entry PC through the dispatcher and submits using Vortex2 queues.
Every logical thread, including inactive tail lanes, records a stage
ordinal, error status and completed work count. The launcher checks the
completion buffer before reading back the data arena. An arithmetic or
index fault leaves diagnostic files and no result set. A fault can occur
in a command list whose later kernels have already executed. Device
writes cannot be rolled back.

A complete transcript has `run.json`, named output binaries, initial
and returned arena images, launch and completion buffers, native event
timestamps, sampled per-core counters, and build and simulation logs.
The run directory contains input data and can contain sensitive weights.
The host checks that launch descriptors, entry addresses, capabilities,
counter progression, event ordering and per-thread records agree with
the plan and that bytes outside all writable intervals are unchanged.
Only a final manifest marks a complete result. `profile` correlates
these records with static code size and grid geometry. Its trace uses
the host event clock. SimX MCYCLE and MINSTRET are simulator counters
sampled at command fences. A grouped submission has a single set of
counter deltas for the complete list.

`verify` additionally reconstructs the input arena and evaluates the
original graph on the CPU. Integer, boolean and movement-only paths
require byte equality. Floating comparison defaults to byte equality.
To allow a numerical tolerance for floating computations, specify
`--rtol` and/or `--atol`. Finite acceptance uses the absolute error
bound `atol + rtol * abs(reference)`. `--equal-nan` permits different NaN
payloads at matching NaN locations. Infinities must have matching signs.
A mismatch returns status 3, an external process or device fault returns
status 2, and a rejected input returns status 1. Export requires the
same independent check.

The live integration is invoked explicitly from the application build.
It exercises the full operation inventory, grouped and serial modes,
a shape cache, all six fault codes, tampered artifacts and offline replay.
One fixture uses relative tolerance `2e-5` and absolute tolerance
`1e-6` for floating computations. It also reports the bit-exact count.
The regular host suite tests pure conversion routines across all FP16
and BF16 words using a local C++17 compiler.

```sh
cd "$APP_BUILD"
python3 "$SRC/tests/compiler/test_rv64_simx.py" --runtime "$SIM_BUILD"
```

## Cooperative matrix products

The optional `--shared` lowering replaces every surviving matrix product
with cooperative Vortex CTA loops. Other operators keep their scalar
kernels. Compilation fails if there is no live product or if a product
has no admissible schedule. Integer multiplication uses widened INT8 or
UINT8 operands, an INT32-bounded dot product and checked bias addition.
Floating multiplication widens FP16 and BF16 to FP32 and accumulates
separate products in increasing K order. Output activation applies
after bias. The selected instructions are scalar arithmetic, shared
loads and stores, barriers and SIMT control. This path does not require
a tensor-core instruction or a DMA engine.

The [tile package](../../compiler/aigpu_cc/tile/) recovers affine operand
and result maps from the planned graph. It carries transpose flags,
column layouts and broadcast batch dimensions through blocking and
checks the result ownership mapping. A typed region program clears a
distributed register tile, stages the operands, publishes both panels,
accumulates outer products, retires the local reads and applies the
epilogue. Its verifier checks SSA use order, types, panel provenance,
result flow and barrier tokens. The textual assembly is for inspection.
Native compilation always starts from the checked graph.

### Block shape, storage and ordering

An explicit `--tile WYxWXxRYxRXxK` assigns a rectangle of WY by WX
eight-lane warps and RY by RX accumulators per thread. It implies a
block width of `8 * WY * WX`. Each output tile covers `WY * RY` rows
and `8 * WX * RX` columns, with one reduction panel up to K elements
deep. There are at most eight warps and 16 accumulators per thread.
Without `--tile`, the planner searches shapes for the requested block
width. It checks the work, logical item, local-memory and residency
budgets before detailed layout scoring. Its dimensionless ranking
uses predicted warp requests, bank passes, arithmetic and
synchronization costs. `--shortlist` bounds the number of candidates
selected for detailed layout analysis, default 12.

The default placement stages both panels in aligned 32-bit scalars
inside 16 KiB of CTA-local memory. The search considers transpose,
word interleaving and XOR bank permutations. The model uses eight
8-byte banks. Simultaneous scalar reads of the same word can share
service. Separate writes each need a grant. `--layout-policy linear`
uses unswizzled row order. `--layout-policy conflict_free` rejects
any placement with modeled replays. `--shared-limit` caps workspace
per block and `--min-resident` sets a lower bound on block capacity
predicted from warps and local bytes. This bound omits register and
scheduler effects.

Each logical CTA owns a complete output tile. `--tile-order` chooses
row, column, snake or grouped traversal. Use `--group-rows` with
grouped traversal to advance across columns after a short row group.
If the logical grid exceeds the block budget, each launched block
continues at a stride of the physical grid size. The last M and N
tiles predicate global transfers and stores. Masked fills initialize
the whole local panel. K tails stop at the last real reduction term.

With `--slots 1`, each pair of copies is followed by a publication
barrier, then computation and a retirement barrier. With `--slots 2`,
the first publication is a prologue and the loop copies the next pair
into a distinct slot before consuming the current pair. A common
barrier both publishes the new pair and releases the previous slot.
The schedule verifier checks ownership through periodic steady state
and the tail. The copies are ordinary instructions with explicit
fences. Two slots alone do not establish asynchronous execution or a
speedup.

### Inspection and replay

Use the same projection inputs and configured builds as the scalar
example. All `tiles` commands imply cooperative lowering. Use
`--node NAME` when more than one product survives scheduling. The
region listing includes every surviving product.

```sh
python3 -m aigpu_cc.rv64 tiles ir projection.json --weights weights --bind w=proj.weight \
  --tile 2x1x2x1x3 --slots 2
python3 -m aigpu_cc.rv64 tiles search projection.json --weights weights --bind w=proj.weight > trials.json
python3 -m aigpu_cc.rv64 tiles window projection.json --weights weights --bind w=proj.weight \
  --ordinal 0 --tile 2x1x2x1x3 --step 1
python3 -m aigpu_cc.rv64 tiles route projection.json --weights weights --bind w=proj.weight \
  --point 2,3 --tile 2x1x2x1x3 --slots 2
python3 -m aigpu_cc.rv64 tiles requests projection.json --weights weights --bind w=proj.weight \
  --count 1 > requests.jsonl
python3 -m aigpu_cc.rv64 tiles locality projection.json --weights weights --bind w=proj.weight > locality.json
python3 -m aigpu_cc.rv64 tiles orders projection.json --weights weights --bind w=proj.weight > orders.json
python3 -m aigpu_cc.rv64 tiles replay projection.json --weights weights --bind w=proj.weight \
  --checkpoint example --tile 2x1x2x1x3 --slots 2
python3 -m aigpu_cc.rv64 compile projection.json --weights weights --bind w=proj.weight \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" --shared --tile 2x1x2x1x3 --slots 2 -o tiled-module
python3 -m aigpu_cc.rv64 inspect tiled-module --format tile-ir
python3 -m aigpu_cc.rv64 run tiled-module --build "$APP_BUILD" --runtime "$SIM_BUILD" \
  --checkpoint example -o tiled-run
python3 -m aigpu_cc.rv64 verify tiled-module --checkpoint example --run tiled-run
```

`route` traces one output coordinate through its writer, register slots,
cooperative copies and local addresses. Its global byte offsets are
relative to each tensor. Use `--k-start` and `--k-count` for a bounded
segment of a long dot product. Each completion item represents one
thread of one logical tile. `tiles item --index I` lists every valid
store for that item. A cooperative arithmetic failure record includes
these possible stores for the first reported fault. The device does
not identify a particular accumulator within that fragment.

`requests` streams semantic memory operations in JSON Lines format.
Global addresses in these requests are offsets into the planned arena.
They include masking and local zero fills. `locality` estimates cache
transactions and bank arbitration in logical tile order. The cache is
initially empty, set-associative and LRU. Modify the example with
`--sets`, `--ways`, `--line-bytes` and `--write-allocate`. Use
`--first`, `--count`, `--global-only` or `--request-limit` to bound an
inspection. `orders` ranks complete traversal alternatives under the
same analytic cache model. These traces precede native instruction
selection. They do not model register spills, prefetching, actual warp
issue order or concurrent requests from different CTAs.

`tiles replay` explicitly runs the required operand slice on the CPU,
then interprets physical local storage, per-thread registers, fences
and output ownership for the selected product. It checks the traffic
totals against compilation estimates and compares the result with
TensorIR. The CPU replay is bounded separately from the device and
reference budgets. It is never invoked by a device launch.

## Measured schedule selection

The [experiment API](../../compiler/aigpu_cc/rv64/experiment.py)
compares up to 64 choices of CTA width, grid cap and tiling policy
against a single graph. It keeps optimization, memory planning,
launch mode and numerical acceptance fixed. The pruning stage rejects
infeasible schedules, suppresses duplicate code and launch descriptors,
then admits candidates under the compile count, aggregate work and
aggregate arena limits. A limit of four selected variants is the
default, including cache hits. Use `--widths`, `--grids`,
`--ring-sizes` and `--traversals` to vary launch parameters. An axis
replaces its individual option. For grouped traversal use
`--traversals row column snake grouped/2`.

```sh
python3 -m aigpu_cc.rv64 prune projection.json --weights weights --bind w=proj.weight \
  --widths 8 16 --compile-count 2 --repetitions 2 > selection.json
python3 -m aigpu_cc.rv64 measure projection.json --weights weights --bind w=proj.weight \
  --widths 8 16 --compile-count 2 --repetitions 2 --checkpoint example \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" --cache tuning-cache -o measurements
python3 -m aigpu_cc.rv64 verify-measurement projection.json --weights weights --bind w=proj.weight \
  --widths 8 16 --compile-count 2 --repetitions 2 --checkpoint example --measurement measurements
```

`prune` executes no device code. `measure` builds or reads the selected
native modules, launches them on the requested SimX build and checks
every sample independently against the original graph. All repetitions
of one variant must return identical bytes. The command ranks variants
by median maximum final per-core MCYCLE, then worst such MCYCLE,
median summed MINSTRET and finally input order. These are whole-graph
simulator counters. They do not establish throughput on physical
hardware. The selected module is an ordinary RV64 module.

Each measured variant has its own module and one complete transcript
per repetition. A failed build, launch, comparison or reproducibility
check aborts the experiment without publishing `measurement.json`.
The aggregate arena limit covers initial and returned arena payloads.
Allow additional disk space for binaries, cached modules, outputs,
manifests and logs. The measurement directory can contain inputs and
weights. `verify-measurement` rebuilds the design, validates each
record, recomputes the numerical comparisons and repeats the ranking.
Supply `--sha256` to pin the measurement manifest.

The optional device suites exercise masked and transposed operands,
all input formats, both pipeline depths, serial and grouped submissions,
checked bias overflow, recovery and replay of a two-variant experiment.
Run them from the configured application root.

```sh
cd "$APP_BUILD"
python3 "$SRC/tests/compiler/test_tile_simx.py" --runtime "$SIM_BUILD"
python3 "$SRC/tests/compiler/test_tune_simx.py" --runtime "$SIM_BUILD"
```

## Dense eight-lane WMMA

Select `--wmma` to lower every live TensorIR matrix product to a Vortex
warp matrix instruction. Other operators keep their scalar kernels.
The lowering rejects a missing product, FP32 source matrices and
incompatible block or local memory constraints. It supports row and
column layouts, transposed operands, batch broadcasting, optional bias
and the TensorIR epilogue. It targets this RV64 B2 tile configuration.

| Source | Accumulator | M × N × K per warp | Machine word |
| --- | --- | --- | --- |
| Signed INT8 | INT32 | 8 × 8 × 32 | `0x0408880b` |
| Unsigned INT8 | INT32 | 8 × 8 × 32 | `0x0409080b` |
| FP16 | FP32 | 8 × 8 × 16 | `0x0401000b` |
| BF16 | FP32 | 8 × 8 × 16 | `0x0401800b` |

[RV64X](../../compiler/aigpu_cc/rv64x/matrix.py) represents the dense
register form of WMMA. The emitter prepares 24 fixed floating registers
per lane at the boundary of an inline assembly instruction. The machine
word selects the input and accumulator formats. Register groups are
implicit. The compiler uses f10–f17 for A, f24–f31 for B and f0–f7 for
the accumulator. Logical fragment words have an explicit permutation
within each group. This arrangement leaves register allocation elsewhere
and final machine code generation to the configured compiler. Module
validation checks the assembly dump against the linked bytes and
requires a compatible matrix instruction in every WMMA entry. Static
inventory counts are independent of dynamic operation counts.

The [SIMT dialect](../../compiler/aigpu_cc/simt/ir.py) has an initial
region, a reduction loop with a carried accumulator fragment and a
masked epilogue. Verification checks fragment formats, definitions and
uses, panel visibility and retirement, warp predicates and uniform CTA
barriers. A and B can come directly from global memory or from packed
slots in local memory. A single aligned 32-bit read needs a contiguous
and aligned K group. Other layouts gather the individual scalars.
Ragged tiles zero-fill inactive inputs, execute the full collective
and mask individual output stores. TensorIR bounds integer reductions.
The device checks bias overflow before applying ReLU.

Set `--warp-shape WYxWX` for a specific rectangle of consumer warps.
Each consumer accumulates an 8 × 8 output tile. Use `--producer-warps P`
to dedicate additional warps to cooperative copies. For example,
`--warp-shape 1x2 --producer-warps 1` uses 24 threads. An explicit
`--block` includes both consumers and producers. Without a specified
rectangle, the search considers the factorizations of the remaining
consumer count. The per-core limit is eight total warps.

Choose `--staging direct`, `left`, `right`, `both` or `auto`.
The direct path allocates no local storage. One staged slot serializes
the copy and compute phases. Two slots prefetch the following operands
before consuming the current ones and use a uniform publication fence.
Dedicated producers serve a single operand or share work between both
panels. The partition search considers disjoint producer teams and a
single shared team. Without dedicated producers, every warp helps pack
the panels. The CPU cost model weights transfer groups, local arbitration,
synchronization and issued microtiles. Use `measure` for actual SimX
comparisons. The tuning axes `--staging-modes` and `--producer-counts`
accept multiple choices. Every requested combination must be valid.

Use the projection graph, weight archive and inputs from the preceding
examples. Run these commands from a directory with no existing outputs.

```sh
python3 -m aigpu_cc.rv64 wmma decode --format i8 --expand > wmma-machine.json
python3 -m aigpu_cc.rv64 wmma fragment --role right --format u8 --point 8,3
python3 -m aigpu_cc.rv64 wmma ir projection.json --weights weights --bind w=proj.weight \
  --warp-shape 1x2 --producer-warps 1 --staging both --slots 2
python3 -m aigpu_cc.rv64 wmma balance projection.json --weights weights --bind w=proj.weight \
  --warp-shape 1x2 --producer-warps 1 --staging both --slots 2 > wmma-balance.json
python3 -m aigpu_cc.rv64 wmma registers projection.json --weights weights --bind w=proj.weight \
  --checkpoint example --lane 0
python3 -m aigpu_cc.rv64 wmma dot projection.json --weights weights --bind w=proj.weight \
  --checkpoint example --point 2,3 --terms > wmma-dot.json
python3 -m aigpu_cc.rv64 compile projection.json --weights weights --bind w=proj.weight \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" --wmma \
  --warp-shape 1x2 --producer-warps 1 --staging both --slots 2 -o wmma-module
python3 -m aigpu_cc.rv64 inspect wmma-module --format simt-ir
python3 -m aigpu_cc.rv64 inspect wmma-module --format inventory > wmma-inventory.json
python3 -m aigpu_cc.rv64 run wmma-module --build "$APP_BUILD" --runtime "$SIM_BUILD" \
  --checkpoint example -o wmma-run
python3 -m aigpu_cc.rv64 verify wmma-module --checkpoint example --run wmma-run
python3 -m aigpu_cc.rv64 profile wmma-module --checkpoint example --run wmma-run > wmma-profile.json
python3 -m aigpu_cc.rv64 prune projection.json --weights weights --bind w=proj.weight \
  --wmma --block 24 --producer-counts 0 1 2 --staging-modes left both > wmma-pruning.json
```

`wmma search` shows every trial and rejection. `wmma window` displays
the valid output region, input address envelopes and assigned warp
groups. `wmma item` maps a logical completion item to a physical worker
and its possible stores. Producers and fully masked consumers have no
destinations. `wmma route` recovers the packed source locations of a
specific output. `wmma local` inverts a local byte address into the
writer and all consuming FPRs. `wmma source` traces a single FPR slot
back to its global operand. Use `--node` to select a scheduled product.

`wmma requests` and `wmma locality` use the same logical memory model
as their cooperative scalar counterparts. `wmma balance` computes
launch-wide arithmetic and traffic counts per CTA warp index without
materializing a trace. It accounts for masking, padded operations and
local bank arbitration. The profile retains this static breakdown
alongside the actual SimX batch counters.

`wmma replay`, `wmma registers` and `wmma dot` explicitly run the
selected operands and register simulation on the CPU. Register images
capture each warp's packed A, B, incoming C and outgoing C in physical
FPR order. The bounded dot diagnostic checks packed word extraction
against the source tensors and the selected accumulator against the
replayed register. It reports exact rational dot sums for finite
operands, magnitudes, lost addends and FP32 rounding error before the
epilogue. The replay rounds products and sums in ascending K order.
Native floating reductions can differ. Check the original TensorIR
graph with suitable explicit tolerances for each workload.

The device suite checks integer results byte for byte and uses
`rtol=2e-5`, `atol=1e-6` for its floating fixtures. It exercises
linked machine words, direct, dedicated and mixed schedules, masked
tails, overflow recovery and a two-candidate measured producer sweep.

```sh
cd "$APP_BUILD"
python3 "$SRC/tests/compiler/test_wmma_simx.py" --runtime "$SIM_BUILD"
```

## Python block kernels and DXA

The [Python frontend](../../python/aigpu_triton/kernel.py) specializes
a restricted set of Triton-style block operations to checked TensorIR.
Use it from a Python file with NumPy and the source paths shown above.
Interactive shells can use `gpu.from_source` with a single kernel and
optional [device helpers](b2_compiler_inline.md). The linked frontend
supports custom merge operators, segmented prefix networks, call-site
inspection, register pressure tuning and recurrence derivatives.
Neither path executes the kernel body as Python. A callable grid, if
provided, is ordinary host Python and receives a read-only mapping of
the compile-time parameters.

```python
import numpy as np
import aigpu_triton as gpu
import aigpu_triton.language as tl

@gpu.jit
def add(x, y, out, n: tl.constexpr, width: tl.constexpr = 16):
    offsets = tl.program_id(0) * width + tl.arange(0, width)
    mask = offsets < n
    left = tl.load(x + offsets, mask, 0)
    right = tl.load(y + offsets, mask, 0)
    tl.store(out + offsets, left + right, mask)

x = np.arange(21, dtype="f4")
y = x.copy()
out = np.empty_like(x)
grid = lambda m: (gpu.cdiv(m["n"], m["width"]),)
result = add[grid](x, y, out, len(x), launch=gpu.Reference(writeback=True))
np.testing.assert_array_equal(out, x+y)
print(result.compilation.text())
```

Use a configured environment for an actual SimX launch.

```python
from aigpu_cc import rv64
import os

env = rv64.Environment.open(os.environ["APP_BUILD"], os.environ["SIM_BUILD"])
with gpu.SimX(env, cache="add-cache") as device:
    request = device.launch(writeback=True, compare=rv64.Tolerance())
    report = add[grid](x, y, out, len(x), launch=request)
    print(report.profile.describe())
```

### Data and execution contract

An unannotated argument is a pointer to the physical storage of a
TensorIR tensor. A `tl.constexpr` parameter is a scalar, small tuple or
language dtype fixed during specialization. Other supported annotations
are scalar types, including `tl.int32` and `tl.float32`. Each program sees
its own block. TensorIR carries a leading program dimension. The grid
can have up to three axes with X varying fastest. Different shapes,
dtypes, storage layouts, static arguments and grids select distinct
specializations. Changing just a runtime value preserves the key.

`kernel.compile(grid, ...)` accepts `TensorType` placeholders, immutable
`Tensor` values or contiguous NumPy arrays. It returns a graph, input and
output maps, checked memory effects, transfer descriptors and resource
usage. Each kernel's thread-safe LRU limits both the entry count and
retained constant, coordinate and serialized call-trace bytes. It
never retains user buffers.
The native module cache is a separate, optional private directory.
Pin the expected module digest when reusing a cached executable.

An invocation requires an explicit backend. `gpu.Reference()` evaluates
the graph on the CPU. `gpu.SimX` builds or reuses a native module and
runs the checked launcher. `compare` requests independent CPU verification
after device completion. Device failures propagate to the caller. The
result contains immutable tensors keyed by original pointer names.
Opt into writeback to update writable, disjoint NumPy destinations after
successful execution and requested checks. Partial stores require the
previous buffer contents. A fully overwritten output needs no input
payload. Multiple uses of a pointer share one sequence of SSA versions.

The frontend supports locally bound variables, tuple unpacking,
compile-time branches, bounded `range` and `tl.static_range` loops,
broadcasting, positive-stride slices, static pointer expressions,
arithmetic, reductions, scans, shape changes, normalization, matrix
products and explicit load and store operations. Block arithmetic
uses TensorIR's checked integer narrowing. Static indices are signed
INT32. A runtime predicate can select a load or store only if all
potential addresses are in bounds. The compiler rejects ordinary
overlapping stores within a vector and conflicting ordinary accesses
across programs. It checks `multiple_of` and `max_contiguous` assertions
against static addresses.

`atomic_add`, `atomic_min`, `atomic_max` and `atomic_xchg` accept FP32 or
INT32, and `atomic_cas` accepts INT32. Within a launch their updates
are ordered by source statement, program number and row-major lane.
A masked update returns zero. Equal addresses are processed in
successive graph steps, with one update per target per step. This is
a deterministic lowering for a closed launch and provides no native
atomic synchronization with other kernels. Indexing through a
data-dependent pointer and arbitrary Python callbacks are unsupported.
`Limits` bounds syntax and unrolling, program count, memory references,
index tables, constants and definition count before native compilation.

### Block pointers and launch records

`make_block_ptr` specifies the source shape, strides in elements,
per-program origins, block extents and an axis order from fastest to
slowest. `advance` adds offsets to this origin. The programmer names
potentially clipped axes with `boundary_check`. An out-of-range position
on an unchecked axis is an error. An eligible zero-padded load produces
`block_load` in TensorIR. Set `dxa=True` to require representability and
`dxa=False` to request indexed loads. Negative or program-varying base
displacements, nonpositive strides, noncontiguous innermost axes, NaN
padding and oversized tiles can require ordinary indexed loads.
`effects` records the selected representation and any reason a block
request could not use DXA.

TensorIR `block_load` consumes flat physical storage and an INT32 matrix
of [programs, rank] origins. It supports ranks one through five. The
descriptor counts dimensions from the contiguous axis, uses positive
byte strides, and limits the local tile to 16 KiB. The result restores
logical block order and adds one leading program axis. A negative
dynamic origin faults. The emitter suppresses a DXA transaction for
a completely empty window and checks bounds per element when restoring
the local tile. The latter handles clipped tails within a packed span.
Every issued tile uses one warp-gather issue, a transaction-aware CTA
barrier and cooperative local reads. A CTA that reuses its tile waits
for all readers before entering the next iteration.

The [scheduler](../../compiler/aigpu_cc/rv64/dxa.py) assigns one of 16
descriptor slots after arena planning. A changing origin needs no DCR
update. When all slots are occupied, the descriptor with the most
distant next use is evicted. A launch record with mode bit 1 set
carries an extension of stage ordinals, slots, ranks and canonical
DCR sequences. The launcher checks the register addresses, geometry,
arena-relative bounds and local capacity. It relocates the base words
and submits the required DCR writes immediately before the dependent
kernel. Linked entries are checked for the appropriate DXA instruction.
The profile distinguishes static machine sites and planned windows
from measured command-batch counters. Window diagnostics describe the
useful bytes of a source request and its hypothetical line occupancy.
They do not count physical bus transactions.

A block load is a separate stage. It restores results to the global
arena for subsequent operations such as WMMA. Source syntax alone does
not imply fusion, pipelined load overlap or native Triton compatibility.

### Portable launch example

The command-line frontend reads one function definition and a JSON
signature. Omit imports from the source file. The default language
alias is `tl`. Use a new working directory, the `PYTHONPATH` from above
and absolute paths for `APP_BUILD` and `SIM_BUILD`. The commands below
check an INT8 tail and the three resulting INT32 sums.

```sh
cat > pool.py <<'PY'
def pool(x, y, N: tl.constexpr):
    p = tl.program_id(0)
    block = tl.make_block_ptr(x, (N,), (1,), (p*8,), (8,), (0,))
    values = tl.load(block, boundary_check=(0,), padding_option="zero", dxa=True)
    tl.store(y + p, tl.sum(values))
PY
cat > pool.json <<'JSON'
{
  "format": "aigpu.jit.signature.v1",
  "grid": [3],
  "buffers": {
    "x": {"shape": [19], "dtype": "i8"},
    "y": {"shape": [3], "dtype": "i32"}
  },
  "constexpr": {"N": 19}
}
JSON
python3 - <<'PY'
from aigpu_cc import Tensor
from aigpu_cc.frontend import write_checkpoint
write_checkpoint("pool-input", {"x": Tensor.from_array(list(range(19)), dtype="i8")})
PY
python3 -m aigpu_triton compile pool.py pool.json -o pool.jit
python3 -m aigpu_triton inspect pool.jit --format ir
python3 -m aigpu_triton dxa pool.jit --program 2 --point 4 --base 0x1000
python3 -m aigpu_triton export pool.jit -o pool.ir.json
python3 -m aigpu_triton plan pool.jit --block 16 --max-blocks 2 > pool-plan.json
python3 -m aigpu_triton reference pool.jit --inputs pool-input -o pool-host
python3 -m aigpu_triton verify pool.jit pool-host --target reference --inputs pool-input
python3 -m aigpu_triton simx pool.jit --inputs pool-input --cache pool-cache \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" --block 16 --max-blocks 2 -o pool-run
python3 -m aigpu_triton verify pool.jit pool-run --target simx-rv64 --inputs pool-input
python3 -m aigpu_triton verify pool.jit pool-run --target simx-rv64 --inputs pool-input \
  --format profile > pool-profile.json
python3 - <<'PY'
from aigpu_sdk.weights import open_weights
with open_weights("pool-run/outputs") as values:
    assert values.array("y").tolist() == [28, 92, 51]
PY
```

Reading a specialization archive recompiles the source and checks the
canonical signature, graph and memory effects. A capture keeps the
safetensors outputs and their receipt. A device capture also retains
the native module and run transcript. `verify` checks both the raw
device readback and the exported tensors against the supplied inputs.
Specify `--sha256` and `--capture-sha256` to pin known archive and capture
digests. The archive digest alone does not authenticate its producer.
Device comparison defaults to exact storage equality. Use explicit
`--rtol` and `--atol` for floating results when appropriate.

The host suite exercises the compiler and interpreter. The two
opt-in native tests include register comparison against the public
`program_Nd` interface, rank-one through rank-five transfers, descriptor
replacement, fault recovery, clipped INT8 and FP16 block products with
WMMA, masked vector code, softmax, ordered updates and cached execution.

```sh
cd "$APP_BUILD"
python3 -m unittest discover -s "$SRC/tests/python/triton" -p 'test_*.py'
python3 "$SRC/tests/compiler/test_block_load_simx.py" --runtime "$SIM_BUILD"
python3 "$SRC/tests/python/triton/test_jit_simx.py" --runtime "$SIM_BUILD"
```

## Measured JIT tuning and deployment

[The tuner](../../python/aigpu_triton/tuning/__init__.py) specializes a
single JIT kernel several ways and ranks actual RV64 SimX readbacks.
Call it with immutable Tensor inputs or contiguous NumPy arrays. The
source grid counts logical programs. `num_warps` sets the physical
eight-lane warps per CTA in each lowered stage. The two axes are
independent.

```python
import numpy as np

import aigpu_triton as gpu
import aigpu_triton.language as tl
from aigpu_triton import tuning
from aigpu_cc import rv64


@gpu.autotune(
    [gpu.Config({"BLOCK": 8}, num_warps=1), gpu.Config({"BLOCK": 16}, num_warps=2)],
    key=["count"],
    policy=tuning.Policy(
        tuning.Budget(builds=2, repetitions=3),
        tuning.Race(cuts=(1,), margin_ppm=10_000),
    ),
)
@gpu.jit
def saxpy(x, y, result, alpha: tl.float32, count: tl.constexpr, BLOCK: tl.constexpr):
    offsets = tl.program_id(0) * BLOCK + tl.arange(0, BLOCK)
    keep = offsets < count
    a = tl.load(x + offsets, keep, 0)
    b = tl.load(y + offsets, keep, 0)
    tl.store(result + offsets, a * alpha + b, keep)


grid = tuning.Geometry((tuning.Axis("count", "BLOCK"),))
x = np.arange(13, dtype=np.float32)
y = x.copy()
out = np.empty_like(x)
env = rv64.Environment.open(APP_BUILD, SIM_BUILD)
store = tuning.Store("measurements")
with gpu.SimX(env, cache="native-cache", build_timeout_s=240) as device:
    launch = gpu.Tune(device, store, writeback=True, expected={"result": 4*x})
    first = saxpy[grid](x, y, out, 3., len(x), launch=launch)
    np.testing.assert_array_equal(out, 4*x)
    print(first.decision.study.summary())
```

Define the kernel in a Python file so the JIT can retrieve its source.
Set `APP_BUILD` and `SIM_BUILD` to the configured paths before running
the setup. The native cache and tuning store require separate private
out-of-tree directories. A measurement uses frozen inputs, excludes
warmups from the ranking and checks the outputs of every invocation.
Only the final independently checked invocation can write the caller's
arrays. This preserves initial values during tuning of in-place and
atomic operations.

### Selection and correctness

Each configuration sets the same constexpr names. The others retain
their caller values or source defaults. A grid callback sees just
these constants. `tuning.expand` forms a Cartesian product of literal
and schedule choices. Scalar, cooperative shared and WMMA schedules
share a calling convention. Matrix-specific options include traversal,
buffer slots and per-core residency. WMMA also allows staged operands
and dedicated producer warps.

`plan` performs type and memory checks and derives a per-stage cost
estimate. Identical emitted code, launch descriptors, scheduled graphs,
bindings and storage plans consume only one build slot. Admission
reserves the full measurement count before any elimination, including
warmups, and limits device work, reference operations, arena transfers,
source size and calibration bytes. The image budget covers retained
native module payloads. These bounds do not limit all process memory
or filesystem overhead. The static score is a heuristic. Its units
are independent of measured cycles.

The selected configurations must have identical external runtime,
input and output sets. The interpreter compares each specialization
with a common baseline before measuring. A caller can also provide an
independent expected tensor for every output. Every measured readback
is checked against its own source graph, the baseline and the supplied
expectations. Data movement from unmodified input tensors uses exact
storage comparison. A mismatch aborts the study. Agreement on a finite
calibration set does not establish equivalence on arbitrary inputs.
A deployment repeats the checks on each actual payload.

By default the ranked statistic is the weighted sum of the per-case
median maximum core MCYCLE. Alternatives use nearest-rank p95 cycles,
median sum of MINSTRET, or the product of the two medians. Fractions
are retained exactly. Each round rotates configuration order. At a
cut the tuner keeps at least the requested fraction and any other
candidates within the specified margin of the leader. Analysis pairs
a pruned candidate with the reference over their common prefix. Only
finalists that completed every repetition are eligible for deployment.
Host event durations are diagnostics and never affect the ranking.

### Persistent decisions

`reuse="exact"` keys on the complete payload and expected values. The
optional `reuse="signature"` mode stores a separate calibration
checkpoint and reuses a decision across new values with the same
design and scalar key. Shapes and constexpr arguments always specialize
the design. Named scalar key entries use their exact storage bits.
The signature mode also matches case names, weighting and whether
each case has independent expectations. Both modes replay the original
measurements on a hit. A corrupt retained entry fails the request.
`require_measured=True` prohibits new searches. `require_cached=True`
prohibits a native cache miss during measurement. An explicit study
digest pins an existing decision. A directory lock serializes cooperating
store writers. `inventory` reads metadata and byte counts. `audit`
performs full replay, requiring the original calibration for exact entries.

Raw native transcripts include arena contents. Treat measurement,
cache and deployment-run directories as sensitive. Use trusted
checkpoints, cache roots and source inputs. A digest can identify a
known artifact when supplied by a trusted producer.

### Multiple workloads and storage-constrained selection

A campaign checks aggregate admission and semantic agreement across
every workload before the first native measurement. Each workload
has a dispatch key, a relative arrival frequency and optional limits
on peak cycles, per-CTA local memory, arena bytes, VXBIN size, stage
count, observed within-case cycle spread and minimum repetitions.
The [portfolio optimizer](../../python/aigpu_triton/tuning/portfolio.py)
chooses one eligible configuration per key. It minimizes weighted
average cost subject to the total bytes of distinct VXBIN images.
Two scalar keys can share one image. The optimizer tracks previously
paid images that may still appear later, which lets it choose a
slower option for one key if sharing improves the full portfolio.
It raises on exhausted state or transition budgets. The
`breakpoints` iterator exposes every optimal storage interval.
The budget measures file payload bytes, excluding driver state and
runtime allocations.

The resulting dispatch table binds each key to a study, specialization,
native module digest, image and launch plan. The transport directory
contains the map and one copy of each distinct VXBIN. A table run
requires a pinned digest and the matching native cache. It has no
path for executing transport files or starting a new search.
`verify-run` independently checks the returned arena, output
checkpoint and table decision. `Application.drift` compares a repeat
of an original calibration input against the measured counter range.
It requires identical payload, image and output bytes.

### File interface

Continue from the portable `pool.py`, `pool.json` and `pool-input`
above. This example holds the source tile size fixed and searches
physical block widths. All output paths must be new. Workload paths
are relative to the campaign document. Keep source paths stable
through verification. Source locations are part of the archive.

```sh
python3 - <<'PY'
import json
from pathlib import Path

search = json.loads(Path("pool.json").read_text())
search.update(
    format="aigpu.jit.search.v1",
    space={
        "configs": [{"num_warps": 1}, {"num_warps": 2}],
        "key": ["N"],
        "policy": {"budget": {"builds": 2, "repetitions": 2}, "race": {"cuts": [1]}},
    },
)
Path("search.json").write_text(json.dumps(search))
campaign = {
    "format": "aigpu.jit.campaign.v1",
    "storage": {"max_bytes": 1048576},
    "jobs": [{
        "name": "pool_19", "source": "pool.py", "request": "search.json",
        "calibration": "pool-cases", "weight": 1,
    }],
}
Path("campaign.json").write_text(json.dumps(campaign))
PY
aigpu_tune_pool() {
    python3 -m aigpu_triton.tuning "$@"
}
aigpu_tune_pool plan pool.py search.json > admission.json
aigpu_tune_pool explain pool.py search.json 1 > stages.json
aigpu_tune_pool pack pool.py search.json --inputs pool-input -o pool-cases
aigpu_tune_pool preflight pool.py search.json --calibration pool-cases > preflight.json
aigpu_tune_pool measure pool.py search.json --calibration pool-cases -o pool-study \
  --cache tuned-native --build "$APP_BUILD" --runtime "$SIM_BUILD" > measurement.json
aigpu_tune_pool verify pool-study --calibration pool-cases
aigpu_tune_pool analyze pool-study --calibration pool-cases > comparison.json
aigpu_tune_pool profile pool-study 0 --calibration pool-cases --format trace > trial-trace.json
aigpu_tune_pool campaign-plan campaign.json --preflight
aigpu_tune_pool campaign campaign.json -o pool-campaign --cache tuned-native --require-cached \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" > decision.json
aigpu_tune_pool verify-campaign campaign.json pool-campaign > checked-decision.json
cmp decision.json checked-decision.json
pin=$(python3 -c 'import json; print(json.load(open("decision.json"))["dispatch_sha256"])')
table=pool-campaign/deployment/dispatch.json
aigpu_tune_pool table "$table" --table-sha256 "$pin" --audit pool-campaign/deployment
aigpu_tune_pool run pool.py search.json "$table" --table-sha256 "$pin" --inputs pool-input \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" --cache tuned-native -o deployed > application.json
aigpu_tune_pool verify-run pool.py search.json "$table" deployed \
  --table-sha256 "$pin" --inputs pool-input > checked-application.json
cmp application.json checked-application.json
```

For multi-case calibration, pass `--cases` with a JSON array of
`{"name": "example", "inputs": "input", "expected": "gold", "weight": 2}`
records. Expected outputs and weights are optional. Paths are relative
to the array document. The native suite exercises paired WMMA and
shared schedules, atomic writeback, signature and exact reuse, shared
deployment images, corrupted evidence and fresh readbacks.

```sh
cd "$APP_BUILD"
python3 "$SRC/tests/python/triton/test_tuning_simx.py" --runtime "$SIM_BUILD"
```

## Packed FP4, FP6 and FP8 programs

`aigpu_cc.lowp` implements finite microscaling in TensorIR. This path
supports CPU reference execution and scalar RV64IMAFD instructions on
SimX. It handles partial groups and can mix precisions within one
product. The scalar lowering issues no TCU operations. These tests
make no throughput, RTL or silicon claims. Recompile older native
artifacts to pick up the extended fault protocol.

| Format | Element | Positive range up to | Scale | Elements per scale |
|---|---|---:|---|---:|
| `mxfp4` | E2M1 | 6 | E8M0 | 32 |
| `nvfp4` | E2M1 | 6 | E4M3 | 16 |
| `mxfp6_e2m3` | E2M3 | 7.5 | E8M0 | 32 |
| `mxfp6_e3m2` | E3M2 | 28 | E8M0 | 32 |
| `mxfp8` | E4M3 | 448 | E8M0 | 32 |
| `mxbf8` | E5M2 | 57,344 | E8M0 | 32 |

E8M0 byte `s` means two to the power `s - 127` for codes 0 through
254. The `nvfp4` representation uses local nonnegative E4M3 factors
and a unit global multiplier. Divide by an application-specific
global factor explicitly before packing if needed. A factor of zero
can encode only signed zeros. A chosen scale covers the largest
absolute element with the smallest positive code available, clipping
at the scale limits and using a neutral multiplier for zero blocks.
Quantization rounds to nearest even in scaled value space with
finite saturation. Reserved nonfinite data, illegal scales, decoded
values beyond FP32 and nonzero high padding bits fail explicitly.

For a matrix of shape `(M,K)` packed on axis 1, values have type
`u8[M,ceil(K*bits/8)]`, and scales have type
`u8[M,ceil(K/group)]`. Values keep logical axis order. Scale axes
are the unpacked axes in their original order followed by group.
Consecutive elements occupy low bits first. Four FP6 elements span
three bytes. Last-byte padding is zero. `Blocks.locate` returns the
physical byte and bit offsets of one element, its continuation byte
when needed and its scale offset, including column storage.

The operations `block_scale` and `block_quantize` take a floating
source and the latter also takes an explicit U8 scale plane.
`block_dequantize` takes both U8 planes and a logical length.
`dot_scaled` takes left values, left scales, right values and right
scales. Each operand packs its logical reduction dimension. Leading
batch axes broadcast. Both `transpose_a` and `transpose_b` refer to
the unpacked operand. The scalar implementation multiplies in FP32
and adds in ascending K with separate rounding. A nonfinite sum
aborts execution. The [JIT fixture](../../tests/python/triton/test_microscale.py)
uses `tl.block_pack`, `tl.packed_width`, `tl.scale_count` and
`tl.dot_scaled` with a prepacked projection and FP32 residual.

### Calibrate and deploy

Run this example in a **new empty directory** with the same configured
`APP_BUILD`, `SIM_BUILD`, toolchain path and `PYTHONPATH` as the RV64
examples. The original graph accepts all three inputs. A deployed
program replaces `w` with a checked pair of U8 arguments and packs
`x` on each invocation. The bias and SiLU remain explicit FP32
operations. CPU assessment measures conversion drift. RV64 verification
compares the device run to the transformed CPU graph.

```sh
python3 - <<'PY'
import json
from pathlib import Path
import numpy as np
from aigpu_cc import Builder, Tensor, dumps
from aigpu_cc.frontend import write_checkpoint

rng = np.random.default_rng(47)
def tensor(shape):
    return Tensor.from_array(rng.normal(size=shape), dtype="fp32")
x = tensor((3, 35))
w = tensor((5, 35))
bias = tensor((5,))
b = Builder("projection")
b.input("x", x.type)
b.input("w", w.type)
b.input("bias", bias.type)
out = b.op("matmul", "x", "w", "bias", name="out", transpose_b=True, activation="silu")
Path("graph.json").write_bytes(dumps(b.finish(out)))
write_checkpoint("weights", {"model.weight": w})
write_checkpoint("ordinary", {"x": x, "bias": bias})
write_checkpoint("baseline", {"x": x, "bias": bias, "w": w})
Path("pack.json").write_text(json.dumps([
    {"name": "model.weight", "format": "mxfp4", "search": {"radius": 2}}
]))
Path("recipe.json").write_text(json.dumps({
    "rules": [{"node": "out", "lhs": "mxfp8", "rhs": "mxfp4"}],
    "weights": {"w": "model.weight"}
}))
PY
python3 -m aigpu_cc.lowp plan weights pack.json
python3 -m aigpu_cc.lowp convert weights pack.json -o packed
python3 -m aigpu_cc.lowp verify packed --source weights
python3 -m aigpu_cc.lowp rewrite graph.json recipe.json --packed packed -o deployed
python3 -m aigpu_cc.lowp verify-rewrite deployed --packed packed
python3 -m aigpu_cc.lowp assess deployed --packed packed --inputs baseline --min-cosine 0.9
python3 -m aigpu_cc.lowp inputs deployed --packed packed --inputs ordinary -o invocation
python3 -m aigpu_cc.rv64 compile deployed/graph.json --build "$APP_BUILD" \
  --runtime "$SIM_BUILD" -o module --timeout 240
python3 -m aigpu_cc.rv64 run module --build "$APP_BUILD" --runtime "$SIM_BUILD" \
  --checkpoint invocation -o result --timeout 240 --build-timeout 180
python3 -m aigpu_cc.rv64 verify module --checkpoint invocation --run result --rtol 2e-5 --atol 1e-6
```

`plan` inspects safetensors headers before reading values. `convert`
reserves a new output and streams group-preserving slabs through
immutable file extents and sharded safetensors. The first axis can
be split only when it is distinct from the packed axis. In particular
packing axis zero requires a chunk large enough for that tensor.
Each request specifies a key, format, optional axis, optional source
digest and optional scale search. Radius zero uses covering scales.
A positive radius considers nearby ordinal codes, compares MSE,
mean absolute error or maximum absolute error, and keeps the first
minimum in order of increasing distance from the covering scale.
`calibration.calibrate` also accepts a nonnegative vector of channel
importance values. These are multiplicative weights, with mean
objectives divided by the number of elements.

`inspect` checks catalog and header structure. `verify` checks
stored payloads, including bit validity. Supply `--source` to repeat
the conversion and compare all bytes. `sample packed model.weight 1 3`
reports physical offsets and the decoded value after validating the
tensor. `quality packed model.weight --source weights` reports
frequency distributions and numerical distortion. `unpack packed
-o decoded` reconstructs an FP32 checkpoint.

`rewrite` accepts only named live floating products. A source input
mapped to a checkpoint must be used exclusively by selected packed
operands with matching shape, type and axis. It cannot remain a
floating graph output. `options.embed` places these byte planes
in the graph as constants. Unbound values use dynamic scales unless
they are already graph constants, which are packed once with
`options.search`. Shared operands of the same format and axis reuse
their pair. Reopening a deployment repeats the conversion from the
original graph and verifies the rewritten graph and manifest byte
for byte. The `--sha256` argument pins the primary manifest and
`--catalog-sha256` pins any accompanying packed store.

### Select precision using measured error

`balance` measures reconstruction error independently for each
tensor and format in the requested search. It uses an exact discrete
frontier over those measured binary64 losses and payload sizes.
A positive integer weight rescales each tensor's objective. Mean
metrics contribute the weighted sum over all elements, and
`max_abs` contributes a weighted maximum over all tensors. The
capacity counts value and scale bytes, excluding file headers.
The chosen requests pin source digests. Use `--convert` to
recompute the winner and require the measured catalog digest
during publication. Limits on transitions and retained states
reject an excessive search.

For application-level quality, supply a representative suite of
held-out baseline inputs. This example reuses the small invocation
for a reproducible smoke test. Only `out` is treated as logits.
The optional checkpoint under `--labels` stores one I32 tensor named
`labels` with the class axis removed. The default ignored ID is
`-100`. For another batch repeat the input and label flags with a
different case name.

```sh
python3 - <<'PY'
import json
from pathlib import Path
from aigpu_cc import Tensor
from aigpu_cc.frontend import write_checkpoint

write_checkpoint("labels", {"labels": Tensor.from_array([1, 3, -100], dtype="i32")})
Path("gates.json").write_text(json.dumps({
    "numeric": {"min_cosine": 0.9},
    "classification": {"output": "out", "top_k": 2, "max_mean_kl": 0.5}
}))
Path("sweep.json").write_text(json.dumps([
    {"name": "model.weight", "formats": ["mxfp4", "mxfp6_e3m2", "mxfp8"]}
]))
recipe = json.loads(Path("recipe.json").read_text())
recipe["rules"][0]["rhs"] = "mxfp8"
Path("high.json").write_text(json.dumps(recipe))
Path("high-pack.json").write_text(json.dumps([
    {"name": "model.weight", "format": "mxfp8"}
]))
PY
python3 -m aigpu_cc.lowp balance weights sweep.json --capacity 160 --radius 2 -o selected.json
python3 -m aigpu_cc.lowp convert weights high-pack.json -o higher
python3 -m aigpu_cc.lowp rewrite graph.json high.json --packed higher -o high
python3 -m aigpu_cc.lowp qualify deployed --packed packed --gates gates.json \
  --batch example=baseline --labels example=labels -o evidence.json
python3 -m aigpu_cc.lowp qualify deployed --packed packed --gates gates.json \
  --batch example=baseline --labels example=labels --check evidence.json
python3 -m aigpu_cc.lowp compare --variant small=deployed --weights small=packed \
  --variant larger=high --weights larger=higher --batch example=baseline \
  --labels example=labels --gates gates.json --criterion error -o chosen.json
```

Every gate applies per batch. Nonfinite results and changes to
nonfloating outputs fail unconditionally. Numeric thresholds can
bound maximum absolute error, relative L2 error and minimum cosine.
Optional `taps` include the selected products after their epilogues.
For changed outputs with zero baseline norm the relative error is
undefined and fails an enabled relative gate. Undefined cosine for
a changed zero-norm output also fails an enabled cosine gate.

Classification compares final-axis logits with ties favoring smaller
class IDs. It measures top-one agreement, top-K overlap, retention
of the baseline top choice, mean KL divergence from baseline to
converted probabilities in nats and worst total variation. Labeled
cases also report accuracy drop and cross-entropy increase. An
entirely ignored batch is invalid. Use `--check` to compare a new
evaluation with saved evidence, optionally pinned by
`--evidence-sha256`.

`compare` admits all variants against a shared work bound and pins
input and label digests after the first trial. It requires identical
source graphs and, when enabled, identical intermediate taps.
Capacity here counts all distinct packed operand pairs including
dynamic operands. The frontier trades this byte count against pooled
output RMSE. Use `--criterion size` for the smallest accepted option
or `--criterion error` for the smallest measured RMSE within capacity.
A failed quality gate or absence of any acceptable variant returns
status 3. Validation and I/O errors return status 1.

### Device checks

```sh
cd "$APP_BUILD"
python3 "$SRC/tests/compiler/test_scaled_simx.py" --runtime "$SIM_BUILD"
python3 "$SRC/tests/python/triton/test_microscale_simx.py" --runtime "$SIM_BUILD"
```

The scalar suite compares packed bytes, scales, dequantization and
mixed products bitwise, exercises six malformed invocations, and
checks successful reuse after failure. The JIT suite covers an FP6
pack and unpack and a three-program MXFP8 by MXFP4 projection.

## Scaled tensor-core products

On the eight-lane `aigpu-b2-tile` SimX build with TFR and MX enabled,
`rv64.Options(mx=simt.WarpPolicy(...))` requests a tensor-core schedule
for every live `dot_scaled`. The CLI spelling is `--mx`. A JIT tuning
configuration uses `backend="mx"`. The compiler requires the same
format on both sides of each product. It rejects unsupported choices
during lowering. Choose the scalar backend explicitly for heterogeneous
formats or FP6.

| Packed format | Element | Scale | K per issue | Scales per row |
|---|---|---|---:|---:|
| `mxfp8` | E4M3 | E8M0 | 32 | 1 |
| `mxbf8` | E5M2 | E8M0 | 32 | 1 |
| `mxfp4` | E2M1 | E8M0 | 64 | 2 |
| `nvfp4` | E2M1 | E4M3 | 64 | 4 |

Each issue accumulates an 8×8 FP32 tile. The generated code packs both
scale panels into local memory with one 32-byte region per unique warp
row or column. Each lane supplies one word, including neutral filler
where the format needs fewer entries. A consumer warp loads the two
regions into the TCU with adjacent `TCU_LD` instructions before
`WMMA_SYNC`. The binary audit checks their order, format, register
selectors, independent address registers and matching matrix site.
The register constraints reserve A, B and C in 24 floating-point
registers per lane across that assembly sequence.

`--staging direct` reads the value planes straight into input registers.
Scale panels always use local memory. Specify `left`, `right` or `both`
to reuse value panels along an axis, enable two rotating slots or
allocate producer warps. The scheduler compares joint packing against
splitting dedicated producers, charging separate issue counts for
scale gathers, aligned or strided value reads, validation and local
bank grants. The double-buffered loop packs the next tile into the
other slot before the CTA fence. Every participating warp executes
each fence, including boundary warps with no valid output cells.
The planner verifies publication, use and release of all slots.
Its occupancy, work, bank and memory estimates are static models.
Use `tune` or the measured JIT tuner to choose with SimX observations.

The hardware path accepts NVFP4 zero scales by clearing their value
words and substituting a unit scale in the hardware metadata.
NVFP4 scale codes 1 through 7 denote subnormal E4M3 magnitudes.
They require a different significand rule from the implemented
TFR scale multiply and report an invalid-scale fault. Reserved
scales, reserved elements, nonzero padding and nonfinite casts
also fail the launch. A failure record identifies the cooperative
work item and the applicable producer or consumer work. Collected
results are published only after successful completion.

### Inspect packed inputs and register routing

In a new directory under the configured application build, prepare two
packed FP8 matrices whose rows are all ones. Each output is 32.

```sh
python3 - <<'PY'
from pathlib import Path
from aigpu_cc import Builder, Tensor, lowp
from aigpu_cc.ir import dumps

x = Tensor.from_array([[1.0]*32]*8, dtype="fp32")
lhs = lowp.pack(x, "mxfp8")
rhs = lowp.pack(x, "mxfp8")
builder = Builder("unit_rows")
feeds = Path("streams")
feeds.mkdir()
operands = []
for side, planes in (("a", lhs), ("b", rhs)):
    for key, tensor in ((side, planes.values), (side+"_scale", planes.scales)):
        operands.append(builder.input(key, tensor.type))
        (feeds / (key+".bin")).write_bytes(tensor.data)
out = builder.op("dot_scaled", *operands, name="out", transpose_b=True,
                 length=32, lhs_format="mxfp8", rhs_format="mxfp8")
Path("unit.json").write_bytes(dumps(builder.finish(out)))
PY
python3 -m aigpu_cc.rv64 mx ir unit.json --warp-shape 1x1 --staging direct
python3 -m aigpu_cc.rv64 mx preflight unit.json --inputs streams --require-valid
python3 -m aigpu_cc.rv64 mx route unit.json --point 3,4 --k 20
python3 -m aigpu_cc.rv64 mx dot unit.json --point 3,4 --inputs streams --terms
python3 -m aigpu_cc.rv64 mx registers unit.json --lane 6 --inputs streams
python3 -m aigpu_cc.rv64 mx balance unit.json
```

`mx preflight` reports raw magnitude and scale histograms and the first
physical byte and logical coordinate of each class of malformed input.
Its scan uses windows of at most 65,536 logical samples per operand,
counting broadcast sources once per role. The default report includes
invalid streams. Add `--require-valid` for an error on the first reported
defect. Preflight checks the source encodings only. A well-formed
product can still overflow during the contraction.

Use `--node` when inspecting one of several products. `mx route` links
a logical term to the output owner, source and metadata addresses,
producer assignments and physical registers. `mx window` describes
the selected tile and pipeline step. `mx source` starts with a warp,
lane and FPR. `mx local` starts with a local byte address. `mx pack`
starts with a panel copy ordinal. `mx events` expands a bounded interval
of the pipeline. `mx requests` streams predicted traffic and `mx locality`
applies the cache and bank models. `mx balance` weights representative
full and edge tiles to compute per-warp active and masked work across
the complete grid without walking every batch or output element.

`mx registers` replays one tile to the requested warp boundary.
`mx decode --format mxfp8 --expand` shows all 32 micro-ops for a
matrix instruction. `mx fedp` accepts hexadecimal source register
pairs, two scale bytes and an optional prior FP32 word. It exposes
the four 16-bit product lanes, accumulator alignment, sticky bits,
round-to-nearest-even decision and final FP32 word.

### Verify both arithmetic contracts

```sh
python3 -m aigpu_cc.rv64 compile unit.json --mx --warp-shape 1x1 --staging direct \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" -o module
python3 -m aigpu_cc.rv64 inspect module --format mx-ir
python3 -m aigpu_cc.rv64 run module --inputs streams --build "$APP_BUILD" \
  --runtime "$SIM_BUILD" -o result
python3 -m aigpu_cc.rv64 verify-mx module --inputs streams --run result
python3 -m aigpu_cc.rv64 verify module --inputs streams --run result
```

`verify-mx` reopens the SimX run and requires byte-exact results from
a host model of the scheduled scaled operations. Replay checks every
local write, warp consumer, fence and modeled byte count. It propagates
the modeled result through dependencies, using ordinary TensorIR CPU
semantics for the other operations. It checks final outputs, with no
claim that predicted traffic or intermediate FPRs were observed on
the device. `mx simulate` performs this bounded replay independently
of any built module or run. `--matrix-limit` and `--output-limit` bound
aggregate work, including earlier scaled operators needed to compute
the requested inputs.

`verify` compares the same run with the original source graph. The
scalar reference rounds products and additions in ascending K order.
TFR instead aligns product lanes and rounds a fused sum four times per
matrix issue for each output, flushing underflows to signed zero.
These can differ even for well-scaled finite inputs. `mx replay`
compares a scheduled product to the scalar reference using identical
operands. `mx dot --terms` follows one result through each boundary,
separating local arithmetic errors and comparing both answers against
an exact rational dot. Its physical-register cross-check covers the
requested warp output.

```sh
cd "$APP_BUILD"
python3 "$SRC/tests/compiler/test_mx_oracle.py"
python3 "$SRC/tests/compiler/test_mx_simx.py" --runtime "$SIM_BUILD"
python3 "$SRC/tests/python/triton/test_mx_schedule_simx.py" --runtime "$SIM_BUILD"
```

The opt-in host test builds a temporary C++ shim against the shared
`TfrFedp` implementation and compares raw reductions across all four
formats. The native tests include batched, transposed and column
layouts, partial tiles, producer specialization, exact rounding
differences, dynamic packing, malformed input, recovery and measured
variant selection. They cover the functional SimX tile configuration.
RTL arithmetic and cycle parity remain separate verification work.

## Dense WGMMA and physical issue replay

The RV64 backend can lower dense TensorIR `matmul` stages to the
Vortex `wgmma_sync` instruction in the eight-lane B2 tile profile.
Each consumer warp computes eight rows with 8, 16 or 32 accumulators
per lane. FP16 and BF16 inputs produce FP32, advancing eight elements
in K per issue. Signed and unsigned 8-bit inputs produce signed I32,
advancing sixteen elements. A CTA can combine several consumer warps
to cover distinct rows of an output tile. They share one local B
descriptor. An optional group of producer warps fills local slots.
The native path requires TFR and the standard two-word half reduction.
The compiler rejects unsupported types, incompatible build profiles
and products that do not fit the configured work or storage budget.

| Mode | A | B | Results |
| --- | --- | --- | --- |
| SS | Local descriptor in x10 | Local descriptor in x11 | f0 through f7, f15 or f31 |
| RS | Four packed words per lane in f24 to f27 | Local descriptor in x11 | f0 through f7 or f15 |

A block descriptor has zero pitch. It stores the first two words of
every line followed by the second two words of every line. For A,
one descriptor covers eight rows. For B, the same descriptor covers
all columns in the warp output. A linear descriptor stores each
line contiguously, with a pitch of at least 16 bytes. The low 18 bits
hold the byte offset from the local memory origin. The upper 14 bits
encode the pitch in words. The CLI takes offsets and pitches in bytes.

### Plan a dense product

For this example, use a fresh subdirectory of the configured
application build, with the Python environment set up above.

```sh
python3 - <<'PY'
from pathlib import Path
import numpy as np
from aigpu_cc import Builder, Tensor
from aigpu_cc.ir import dumps

rng = np.random.default_rng(10)
b = Builder("halves")
feeds = Path("streams")
feeds.mkdir()
operands = []
for name in ("a", "b"):
    value = Tensor.from_array(rng.normal(0, .5, (1, 17)), dtype="fp16")
    (feeds / (name+".bin")).write_bytes(value.data)
    operands.append(b.input(name, value.type))
result = b.op("matmul", *operands, transpose_b=True, name="y")
Path("dense.json").write_bytes(dumps(b.finish(result)))
PY
python3 -m aigpu_cc.rv64 wgmma search dense.json --fixed-fprs 20
python3 -m aigpu_cc.rv64 wgmma dot dense.json --point 0,0 --inputs streams --terms
python3 -m aigpu_cc.rv64 wgmma registers dense.json --inputs streams --step 2 \
  --acc-registers 8 --a-source block --issue-output ss.json
python3 -m aigpu_cc.rv64 wgmma registers dense.json --inputs streams --step 2 \
  --acc-registers 8 --a-source register --issue-output rs.json
python3 -m aigpu_cc.rv64 wgmma difference ss.json rs.json --lane 0 --fpr 0
python3 -m aigpu_cc.rv64 wgmma issue rs.json --lane 0 --fpr 0 -o expected.bin
```

The two exported instructions consume the same logical inputs. Their
physical origins differ. Both return `0x3ea28337` in lane 0 of f0.
The dense `dot` command compares the result of two TFR reductions per
issue with scalar ascending-K FP32 additions and the exact finite dot.
For the given input the TFR value is 0.3174073398113251 and the scalar
value is 0.3174072802066803. The graph interpreter separately uses
NumPy matrix multiplication, whose reduction order can vary.

`wgmma search` reports the feasible layouts, admission failures, copy
permutations and ranking terms. The compiler compares all permitted
A/B layouts and accumulator counts, with optional limits on fixed
FPRs, work, CTA residency and shared bytes. For one slot the schedule
uses separate publication and release barriers. Two to four slots
allow preloading up to three steps. Each subsequent iteration writes
a free slot, consumes the oldest ready one, then synchronizes the CTA.
The prologue and drain respect the actual K extent. Boundary warps
participate even if none of their result elements are live.

Use `wgmma ir` for warp masks, source layouts, register ranges and
the loop. Use `events` for a bounded portion of the expanded schedule,
`item` for a specific completion and `window` for tile extents.
`route` maps output terms to both input bytes. `source` starts
from a lane and micro-op. `local` resolves a byte to its writer and
consumers across successive uses of one ring slot. `requests` and
`locality` cover global accesses and local pack writes. The descriptor
fetches use separate tile buffers, inspected with `refills`. The
`balance` report includes active and masked work and per-warp
descriptor traffic. These static reports distinguish independent B
reads from the idealized case of simultaneous consumers sharing a
single fetch. Neither estimate is a device timing measurement.

### Inspect a raw register snapshot

`registers --issue-output` emits the modeled operands of one warp
at one K step. Its local image contains the complete range covering
the descriptors read by that warp. Gaps are zero. Select a relocated
CTA base with `--local-origin`. The `aigpu.wgmma-issue.v1` JSON record
contains a 32-bit instruction, descriptor words, local offset and
hex-encoded byte strings. The checked decoder rejects missing source
operands, misalignment, invalid register counts or out-of-range reads.

To import existing dumps, use `wgmma pack-issue` with `--word`, `--x11`,
`--local`, `--local-offset`, `--prior` and either `--x10` or `--f24`.
Instruction and descriptor values are hexadecimal. The local file is
a contiguous SRAM slice from the specified byte offset. Register files
hold the low 32 bits of each lane in little-endian order, lanes 0 to
7 for each register, registers ascending. The prior and result files
start at f0. The RS input file contains f24 to f27, 128 bytes.

`wgmma issue` follows the raw descriptor and FPR selectors directly
and can compare a separate result dump with `--observed`. A mismatch
reports the expected reductions, affected lanes and physical words.
The command returns failure and withholds the requested output file.
`wgmma difference` compares logical operands across two issues of
matching type and width. It counts relocated words independently of
value changes. A changed source word can affect the corresponding row
or column. Cancellation can leave some or all results unchanged.
These tools operate on supplied or modeled bytes. The native runner
does not extract internal register values from SimX.

### Run and verify

```sh
python3 -m aigpu_cc.rv64 compile dense.json --wgmma --block 24 --producer-warps 1 \
  --slots 3 --acc-registers 8 --a-source register --b-layout block \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" -o module
python3 -m aigpu_cc.rv64 inspect module --format wgmma-ir
python3 -m aigpu_cc.rv64 run module --inputs streams --build "$APP_BUILD" \
  --runtime "$SIM_BUILD" -o run
python3 -m aigpu_cc.rv64 verify-tfr module --inputs streams --run run
```

The linker audit checks the instruction words in every generated
entry. The native result verifier checks counters and completion records.
`verify-tfr` compares final output bytes against a scheduled host replay.
It models all WGMMA and MX stages, including operand publication,
refills and raw reductions, and uses the TensorIR CPU implementation
for ordinary operators and epilogues. Math libraries can differ for
activations such as GELU and SiLU. Supply explicit `--atol` and
`--rtol` to permit numerical comparisons. Integer and pure movement
outputs always require exact bytes. `verify-mx` remains byte-exact.
`wgmma simulate` and `wgmma replay` run host diagnostics only.

Use `--acc-counts`, `--a-sources`, `--b-layouts`, `--ring-sizes` and
`--producer-counts` with `prune` or `measure` for bounded native
searches. The JIT tuner accepts `backend="wgmma"` with
`acc_registers`, `a_source`, `b_layout`, `fixed_fprs`, `num_stages`
and `producers`. Measured selection verifies candidates on SimX.
The following opt-in checks exercise raw arithmetic against the
shared C++ implementation, register and descriptor variants, mixed
MX and WGMMA stages, device overflow and recovery, and a measured JIT
race against ordinary WMMA.

```sh
cd "$APP_BUILD"
python3 "$SRC/tests/compiler/test_mx_oracle.py"
python3 "$SRC/tests/compiler/test_wgmma_simx.py" --runtime "$SIM_BUILD"
python3 "$SRC/tests/python/triton/test_wgmma_schedule_simx.py" --runtime "$SIM_BUILD"
```

## Online grouped-query attention

Use `--flash` to assign a score row to each eight-lane reader warp.
This opt-in schedule requires a live attention stage. It accepts FP16,
BF16 and FP32 operands in row or column layout, query widths up to 256
and arbitrary positive value widths within the compiler's work and
arena limits. A CTA visits heads belonging to one KV group. The key
panel and a strip of values occupy a swizzled LMEM ring with one to
three slots. Dedicated producers are optional. A wide value result
needs several channel passes, each with its own score reductions.
Every key is visited, including those outside the structural window.
Masking changes its weight, without skipping the key or value loads.

The CPU planner checks the number of writer and reader warps, panel
padding, scratch, residency, barriers, active row passes and padded
work. One slot requires separate publish and retire barriers. With
more slots the CTA prefills part of the ring and publishes subsequent
copies at retirement. The last partial query block and partial head
group still run all CTA barriers. There is no materialized score matrix
in this native operation. A caller-supplied dense mask may itself have
the size of a score matrix.

### Try the schedule

In a new directory, with the same `PYTHONPATH` as above, create
a grouped-query graph with an explicit predicate and a suffix-aligned
causal window. Search, assembly and CPU replay do not require a device.

```sh
python3 - <<'PY'
from pathlib import Path
import numpy as np
from aigpu_cc import Builder, Tensor
from aigpu_cc.ir import dumps

rng = np.random.default_rng(818)
b = Builder("context")
q = b.input("q", (1, 4, 3, 9))
k = b.input("k", (1, 2, 6, 9))
v = b.input("v", (1, 2, 6, 10))
m = b.input("mask", (3, 6), "bool")
out = b.op("attention", q, k, v, m, name="out", causal=True)
graph = b.finish(out)
Path("context.json").write_bytes(dumps(graph))
Path("feeds").mkdir()
for arg in graph.inputs:
    data = rng.standard_normal(arg.type.shape)
    t = Tensor.from_array(data > 0 if arg.name == "mask" else data, arg.type)
    Path("feeds", arg.name+".bin").write_bytes(t.data)
PY
python3 -m aigpu_cc.rv64 flash search context.json --limit 2
python3 -m aigpu_cc.rv64 flash ir context.json --block 24 --kv-tile 2 \
  --query-heads 2 --value-registers 1 --producer-warps 1 --slots 3
python3 -m aigpu_cc.rv64 flash watch context.json --inputs feeds \
  --point 0,2,1,7 --first 3 --count 3
python3 -m aigpu_cc.rv64 flash sensitivity context.json --inputs feeds \
  --point 0,2,1,7 --top 2
python3 -m aigpu_cc.rv64 flash replay context.json --inputs feeds --rtol 1e-5 --atol 5e-7
```

TensorIR uses `[batch, heads, tokens, width]`. Query heads must be a
multiple of KV heads. Key and value lengths agree. A boolean mask
keeps true elements, and an FP32 mask adds a score bias. Both broadcast
to `[batch, query_heads, queries, keys]`. Window distances are relative
to `query + keys - queries`. The explicit attention operation gives an
empty row zero mass and, for finite values, a zero output by default.
Use `empty="nan"` to propagate an undefined softmax. Positive infinity
and NaN scores poison a row unless excluded by a predicate or window.
A nonfinite value can poison a channel even at a masked key through the
multiplication by zero.

The fusion pass recognizes private FP32 chains of a matrix product
using a transposed key, optional positive scalar multiplication,
optional additive bias or `where` with negative infinity, a final-axis
softmax and a value product. It inserts singleton batch axes as needed
for rank-two or rank-three matrices and restores the result shape.
Returned or shared intermediates, incompatible broadcast dimensions,
and changes to precision or nonlinear epilogues block fusion. Ordinary
softmax produces NaNs on all-negative-infinity rows, so the pass sets
`empty="nan"`. It also recognizes KV heads repeated in contiguous
groups and removes constant boolean masks proven equivalent to a
structural window. Window matching checks coverage and cardinality,
under a shared bound of 4,194,304 mask entries. Use `flash fuse` to
inspect matches, rejections and compaction, or `--no-flash-fusion`
to request only explicitly authored attention stages.

### Trace a result

`flash item` decodes one logical thread's destinations. `window`
reports per-reader clipping and ring epochs for a tile. `events`
expands a bounded range of copy, consume and barrier commands.
`route --point B,H,Q,V --key K` resolves the physical output owner,
each feature of the selected score and the value copied to scratch.
Use `local --ordinal T --step S --byte N` for the inverse writer map.
`requests` streams logical warp traffic in JSON lines, and `locality`
runs the compiler's cache and scratch bank models. `balance` reports
unused query rows, value lanes, producer work and repeated scores.
These are static diagnostics. Measured ranking uses device execution.

A lane accumulates every eighth feature in FP32. Three XOR shuffles
reduce the dot in order 4, 2, 1. Ascending key visits update a running
maximum, mass and value numerator. The rescale, exponential and
unnormalized sums use binary64 so a finite mean can survive large
intermediate sums. The normalized result passes through FP32 before
storage. `watch` traces one output channel, including individual
butterfly levels, peak changes and online weights. `sensitivity`
compares one row to binary64 dot products with a compensated sum. It
reports softmax total variation, a bound derived from the spread of
the score errors, per-key contributions, and online and output rounding.
It requires finite values and finite active reductions. This model
does not bound the error of a device math library.

### Run and verify

Using the graph and input streams above, a configured RV64 application
tree and a built tile runtime, run the native backend on SimX.

```sh
python3 -m aigpu_cc.rv64 compile context.json --flash --block 24 --kv-tile 2 \
  --query-heads 2 --value-registers 1 --producer-warps 1 --slots 3 \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" -o module
python3 -m aigpu_cc.rv64 inspect module --format flash-ir
python3 -m aigpu_cc.rv64 run module --inputs feeds --build "$APP_BUILD" \
  --runtime "$SIM_BUILD" -o run
python3 -m aigpu_cc.rv64 verify-flash module --inputs feeds --run run
python3 -m aigpu_cc.rv64 verify module --inputs feeds --run run --rtol 1e-5 --atol 5e-7
```

`verify-flash` replays the physical schedule, including any MX and
WGMMA producers selected through the Python API. `verify` compares
against the original TensorIR before fusion. The different reduction
order, exponential evaluation and rounding can change outputs.
Both checks default to exact comparison. Choose application-specific
tolerances explicitly and enable `--equal-nan` when testing intentional
undefined rows. `flash simulate` is the corresponding offline graph
replay. The replay limits separately bound padded attention work,
attention output elements, ordinary operations and TFR instructions.

The RV64 planner accepts `--kv-tiles`, `--value-counts`, `--head-counts`,
`--ring-sizes` and `--producer-counts` in the tuning commands. The JIT
frontend provides `tl.attention`, `tl.attention_mask`, `tl.rope` and
`tl.alibi`. Its rank-two to rank-four QKV blocks permit head-major or
token-major layout. Each program has its own batch domain. The JIT
tuner accepts `backend="flash"` with `kv_tile`, `value_registers`,
`query_heads`, `num_stages`, `producers` and `attention_fusion`.
Run the opt-in checks for three floating formats, dynamic visibility,
projection and score fusion, mixed WGMMA replay and measured choices.

```sh
cd "$APP_BUILD"
python3 "$SRC/tests/compiler/test_flash_simx.py" --runtime "$SIM_BUILD"
python3 "$SRC/tests/python/triton/test_flash_schedule_simx.py" --runtime "$SIM_BUILD"
```

## Fused row normalization and activation packing

With `--norm`, the RV64 compiler lowers each live `layer_norm` or
`rms_norm` to `normalize_apply`. A private operand addition can become
a residual read inside the same kernel. An exclusive integer quantizer
or last-axis group quantizer can become the output writer. A shared
floating result blocks this latter fusion. Explicit `--no-residual-fusion`
and `--no-quant-fusion` controls leave the respective edges in the graph.

Integer results support signed and unsigned bytes, FP32 broadcast
scales and optional matching zero points. A fixed group quantizer reads
external scale bytes. The dynamic form consumes a `block_scale` and
`block_quantize` pair over the same normalized tensor. It computes and
stores the packed bytes and group scales together. TensorIR exposes
the two planes through slices and reshapes with the original names.
The scale plane starts at the next aligned offset, with zero bytes in
between. With normal arena aliasing these views need no extra launch.
FP4 and FP6 tails also clear unused high bits. The ABI supports all
six scalar group formats described above.

### Choose an arithmetic order

Each team owns a row spanning a suffix of the input shape. The row
uses one, two, four or eight adjacent warps. Its width in threads must
divide the CTA width. The final partial tile still participates in all
barriers. Choose the arithmetic order with `--norm-order`.

* `ordered` sums FP32 samples on worker zero in feature order. The
  team receives the result by warp shuffle and, for multiple warps,
  shared memory.
* `tree` forms lane-strided FP32 partials, then combines lanes using XOR
  distances 4, 2, 1. The second reduction combines warp partials with
  distances below the team's warp count in the same descending order.
* `wide` follows the tree schedule in FP64. Each exchange shuffles both
  32-bit halves. Normalization and affine arithmetic use FP64, then
  round through FP32 to the declared element type.

The residual sum rounds through the declared element type before
computing statistics. LayerNorm computes a mean and a second centered
sum of squares. RMSNorm uses an uncentered sum of squares. Epsilon is a
positive FP32 value. Packing observes the normalized value after its
storage rounding. A reordered reduction can change both codes and
scales near encoding boundaries. An invalid scale or nonfinite cast
produces a device failure report and withholds outputs.

A shared cache can hold inputs, normalized values before packing, or both
in succession. `--norm-cache stream` bypasses the cache. Use `input`,
`output` or `both` for fixed placement. The planner normally enumerates
the eligible placements with explicit work, local storage and CTA
residency constraints. Each warp publishes its reduction in one aligned
64-bit exchange word. Row caches store pairs of eight consecutive FP32
features across the eight banks. The emitter holds shuffle results live
on participating lanes before conditional publication. Linked image
validation checks butterfly sites and the expected CTA fence count.

### Calibrate one node and export its graph

Run this example in an empty directory. The two input directories are
complete calibration cases. Both use the same static tensor types.

```sh
python3 - <<'PY'
from pathlib import Path
import numpy as np
from aigpu_cc import Builder, Tensor
from aigpu_cc.ir import dumps

b = Builder("pack_rows")
x = b.input("x", (3, 37))
r = b.input("r", (37,))
w = b.input("w", (37,))
s = b.op("add", x, r)
h = b.op("rms_norm", s, w, axis=-1)
scale = b.op("block_scale", h, format="mxfp6_e3m2", name="scale")
codes = b.op("block_quantize", h, scale, format="mxfp6_e3m2", name="codes")
graph = b.finish(codes, scale)
Path("rows.json").write_bytes(dumps(graph))
rng = np.random.default_rng(91)
for case in ("first", "next"):
    Path(case).mkdir()
    for arg in graph.inputs:
        data = rng.standard_normal(arg.type.shape)
        tensor = Tensor.from_array(data, arg.type)
        Path(case, arg.name+".bin").write_bytes(tensor.data)
PY
python3 -m aigpu_cc.rv64 norm fuse rows.json
python3 -m aigpu_cc.rv64 norm ir rows.json --norm-order wide --row-warps 2
python3 -m aigpu_cc.rv64 norm route rows.json --feature 9 --row 1
python3 -m aigpu_cc.rv64 norm counts rows.json
python3 -m aigpu_cc.rv64 norm study rows.json --inputs first --feature 9 --row 1
python3 -m aigpu_cc.rv64 norm select rows.json --inputs first \
  --extra-inputs next --block 32 > selection.json
selection=$(python3 -c 'import json; print(json.load(open("selection.json"))["selection_sha256"])')
python3 -m aigpu_cc.rv64 norm select rows.json --inputs first \
  --extra-inputs next --block 32 --sha256 "$selection" --graph-only > selected.json
python3 -m aigpu_cc.rv64 norm ir selected.json --block 32 --authored
```

`norm study` isolates one row and reports lane and warp statistics,
encoded samples, and differences from a compensated FP64 calculation
after the residual boundary. `--all-teams` exercises all twelve legal
arithmetic and team combinations on the host, independently of a CTA
size. `norm select` instead restricts the choices to those compatible
with the requested block. Specify `--node NAME` when the plan contains
multiple normalization launches.

For each compatible mode, selection compares all logical rows to the
compensated target and records worst-case witnesses, RMS error, changed
logical codes and changed dynamic scale bytes. FP6 comparisons count a
single changed element even when two output bytes differ. The default
limits permit zero changed encodings compared with rounding the target
through storage and its codec. Use `--code-changes` and `--scale-changes`
for explicit absolute allowances across the entire corpus. The
`--max-normalized`, `--rms-normalized`, `--max-reconstructed` and
`--rms-reconstructed` limits compare floating or decoded values with
the unrounded target. A nonfinite normalized sample disqualifies its
mode. Rows with such samples have no codec observations.

Candidates satisfying the local limits enter complete graph checks
in static cost order. Each confirmation recompiles a typed schedule,
replays its producers and verifies the calibrated operand bytes.
All graph outputs must then match the source CPU reference on every
case. Floating output tolerances use `--rtol` and `--atol`. Integer
and packed comparisons require exact bytes. A failed candidate does
not consume another candidate's reserved cases. Limits bound the
number of examples, aggregate input and operand bytes, isolated row
width, total rows, scheduled feature evaluations and confirmations.
These checks are finite sample observations, with no timing guarantee.

The confirmed graph stores the selected arithmetic and leaves any
other normalization orders explicit. `norm select --graph-only` fails
without a confirmed candidate. The digest binds the original plan,
ordered cases, accuracy policy, scores, proposals and checks. Reusing
`--sha256` recomputes the selection before export. Compile the resulting
graph at the calibration block width with automatic cache placement.
Use `--authored` on `norm` diagnostics for graphs already carrying
their own orders. The source for `verify` on that artifact is the
exported graph. To compare against pre-fusion numerics use the original
graph and inputs with `rv64.compare_graph`.

```sh
python3 -m aigpu_cc.rv64 compile selected.json --block 32 --timeout 240 \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" -o module
python3 -m aigpu_cc.rv64 inspect module --format norm-ir
python3 -m aigpu_cc.rv64 run module --inputs first --build "$APP_BUILD" \
  --runtime "$SIM_BUILD" --timeout 240 -o run
python3 -m aigpu_cc.rv64 verify-scheduled module --inputs first --run run
```

`verify-scheduled` checks a saved transcript against schedule replay.
Replay includes physical MX and WGMMA products and online attention
when those backends are active in the Python plan. Other TensorIR
operations use their CPU definitions. `norm simulate` provides the
corresponding offline evaluation.

### Inspect storage and tune

`norm item` decodes a completion index. `norm group` locates a
microscale and its assigned warp. `route` traces one feature to
individual stored bits, and `destination` maps a stored byte back to
its writer and contributing features. `local` inverts shared memory
addresses. `counts` sizes a range analytically before generating any
trace. `requests` streams JSON lines and `locality` estimates cache
and bank activity. A full trace checks byte counts against the planner.

Use `prune` and `measure` with `--norm --row-teams 1 2 --norm-caches
stream input` to compare placement and team choices. The JIT frontend
supports shared `weight` and `bias` pointers for `tl.layer_norm` and
`weight` for `tl.rms_norm`. A scalar pointer denotes the consecutive
normalized suffix. A pointer block can specify a different mapping
when every program uses the same addresses. Single-program grids may
also supply a computed block. The regular ownership checker processes
these reads. Use `tl.quantize`, `tl.dequantize` and `tl.block_pack` for
integer and group conversion. The JIT tuner takes `backend="norm"` with
`row_warps`, `norm_order`, `norm_cache`, `residual_fusion` and
`quant_fusion` controls. Exercise the native kernels, fault handling,
measured choices and JIT bindings from the application tree.

```sh
cd "$APP_BUILD"
python3 "$SRC/tests/compiler/test_norm_simx.py" --runtime "$SIM_BUILD"
python3 "$SRC/tests/python/triton/test_norm_schedule_simx.py" --runtime "$SIM_BUILD"
```

## Routed expert layers

The `--moe` schedule lowers a routed feed-forward layer to a single
RV64 kernel. Use `moe.expand` to express the same computation as
ordinary TensorIR. The fusion pass recognizes private gathers,
projections, activation, rank mixing and an optional residual. Returned
or shared router data can stay live as external input to the fused
contractions. Use `--external-routes` to keep a separate router or
`--separate-skip` to retain a following residual add. The `moe fuse`
report counts the intermediate bytes removed, including a separate
count for the gathered weight tensors. This counts SSA values before
storage reuse.

The token matrix has shape `[T,H]`. Up and optional gate tables
have shape `[E,H,I]` with the same FP32, FP16 or BF16 dtype as the
tokens. The down table has shape `[E,I,O]` and can independently
choose any of those three dtypes. Every selected expert computes a
hidden vector, using one of the following expressions.

- With a gate, compute `activation(x @ gate) * (x @ up)`.
- Without a gate, compute `activation(x @ up)`.

The activation can be identity, ReLU, SiLU or GELU. Products accumulate
in FP32. Hidden values round to the down dtype before the second
projection. Multiplying each output by its route weight, summing in
rank order and adding the optional broadcast FP32 residual yields
`[T,O]` FP32 output.

The two internal routers rank FP32 logits of shape `[T,E]`, breaking
ties by smaller logical ID and rejecting NaNs. The selected router
normalizes the top K logits. The full router normalizes over all E
experts before selecting the K weights. Both take at most 16 routes
per token. The external form takes I32 expert IDs and FP32 weights
of shape `[T,K]`. It preserves duplicates and checks each ID, even
when the corresponding weight is zero.

One CTA owns a token and a stripe of at most `block * expert_columns`
outputs. Worker zero publishes routes in local memory. Threads project
a band of hidden features, synchronize, accumulate their down columns
and synchronize again before overwriting the band. The compiled entry
must have all three static barrier sites. Different stripes repeat the
input projections. The planner reports this additional work and the
shared footprint with and without token caching. This schedule uses
scalar RV64 arithmetic and cooperative local memory.

### Compact and place a constant bank

Run in a new directory with the compiler on `PYTHONPATH`. The two
calibration cases below visit three of eight experts.

```sh
python3 - <<'PY'
from pathlib import Path
import numpy as np
from aigpu_cc import Builder, Tensor, dumps, moe

rng = np.random.default_rng(87)
b = Builder("route_pair")
x = b.input("x", (2, 5), "bf16")
logits = b.input("logits", (2, 8))

def bank(name, shape):
    data = rng.integers(-4, 5, size=shape) / 8
    return b.constant(name, Tensor.from_array(data, dtype="bf16", layout="column"))

up = bank("up", (8, 5, 7))
gate = bank("gate", (8, 5, 7))
down = bank("down", (8, 7, 9))
out = moe.expand(b, x, up, down, logits, router="full", k=2,
                 gate=gate, activation="relu", name="out")
graph = b.finish(out)
Path("routed.json").write_bytes(dumps(graph))
for folder, pairs in (("first", ((4, 7), (4, 2))), ("next", ((2, 4), (7, 2)))):
    Path(folder).mkdir()
    scores = np.full((2, 8), -1.)
    for row, (i, j) in enumerate(pairs):
        scores[row, i] = 1.
        scores[row, j] = 2.
    values = rng.integers(-4, 5, size=(2, 5)) / 8
    for key, data in (("x", values), ("logits", scores)):
        tensor = Tensor.from_array(data, graph.types[key])
        Path(folder, key + ".bin").write_bytes(tensor.data)
PY
python3 -m aigpu_cc.rv64 moe fuse routed.json
python3 -m aigpu_cc.rv64 moe ir routed.json
python3 -m aigpu_cc.rv64 moe route routed.json --inputs first --token 1
python3 -m aigpu_cc.rv64 moe place routed.json --inputs first --extra-inputs next \
  --constant-bytes 1024 --sets 4 --ways 1 --line-bytes 32 --candidate-limit 6 \
  --block 8 --hidden-tile 4 --expert-columns 1 --token-cache local --max-blocks 1 \
  > selection.json
selection=$(python3 -c 'import json; print(json.load(open("selection.json"))["selection_sha256"])')
python3 -m aigpu_cc.rv64 moe place routed.json --inputs first --extra-inputs next \
  --constant-bytes 1024 --sets 4 --ways 1 --line-bytes 32 --candidate-limit 6 \
  --block 8 --hidden-tile 4 --expert-columns 1 --token-cache local --max-blocks 1 \
  --graph-only --sha256 "$selection" > selected.json
```

`moe compact` retains the union of observed logical IDs in decreasing
frequency order, resolving ties by ID. A bank must be private and
constant. Aliased parameters occupy one allocation. `--constant-bytes`
covers the retained rows and an I32 map across the original E IDs.
A successful reduction must also save space after mapping overhead.
In the example, each expert costs 266 bytes and the map costs 32 bytes,
so three experts fit in 830 bytes. The router still sees all eight
logits. Selecting an omitted expert faults on the device and prevents
output publication. Calibration gives no guarantee of future coverage.

`moe place` also ranks physical row permutations using a set-associative
LRU model, resetting state at each case. Candidate orders relocate
the captured warp references without replicating the weight payloads.
The search exhausts all permutations when its candidate and address
budgets permit. Larger banks use first-touch and frequency orders
followed by pairwise exchanges. The report includes the explored
orders, per-case line counts and whether the search was exhaustive.
The compiler lowers the chosen layout again if it moved any rows.
It regenerates the logical address stream to verify the winning cache
prediction. These are model estimates with a specified reference
order. They provide no cycle or hardware cache guarantee.

Both commands independently replay the original and compacted
schedules on every case. Logical route digests, expert results and
all output bytes must match. The selection digest binds the ordered
cases, policy, plans, placements and confirmations. Reusing `--sha256`
recomputes and checks the selection before export. Preserve the
schedule controls when compiling the selected graph.

```sh
python3 -m aigpu_cc.rv64 compile selected.json --block 8 --moe --hidden-tile 4 \
  --expert-columns 1 --token-cache local --max-blocks 1 --timeout 240 \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" -o module
python3 -m aigpu_cc.rv64 inspect module --format expert-ir
python3 -m aigpu_cc.rv64 run module --inputs first --build "$APP_BUILD" \
  --runtime "$SIM_BUILD" --timeout 240 -o run
python3 -m aigpu_cc.rv64 verify-scheduled module --inputs first --run run
```

### Inspect and measure the schedule

`moe route` explains a token's ranking margin. `balance` counts ties,
repeated pairs and zero weights, reports entropy and identifies the
hottest expert. `value` traces one output column through the selected
hidden feature and rank reduction. `destination` and `item` map
between output ownership and completion IDs. `local` identifies the
shared-memory cell at a byte offset. `counts` computes trace sizes
before accessing inputs. `requests` and `locality` use the actual
routes for global addresses, including any logical-to-physical map.
`simulate` provides offline scheduled replay. `verify-scheduled`
checks a saved device run against that arithmetic. Use `verify` for
a separate comparison with the compilation input graph.

`prune` and `measure` accept `--moe` with `--hidden-tiles`,
`--column-counts` and `--token-caches`. In the JIT frontend use
`tl.expert_mlp` with `gpu.Config(backend="moe", ...)` and vary
`hidden_tile`, `expert_columns` and `cache_tokens`. Exercise the
native execution, rejection and recovery paths, calibrated banks,
measurements and JIT integration from the application build.

```sh
cd "$APP_BUILD"
python3 "$SRC/tests/compiler/test_moe_simx.py" --runtime "$SIM_BUILD"
python3 "$SRC/tests/python/triton/test_moe_schedule_simx.py" --runtime "$SIM_BUILD"
```

## Structured sparse matrix instructions

A two-of-four projection has two distinct representations. TensorIR
stores a portable row-wise encoding. The backend translates that
encoding to eight-lane selector loads and named registers for
`WMMA_SP` in the RV64 B2 tile SimX build. The path uses no host GEMM
when running the linked module. It covers FP16, BF16, I8 and U8
inputs with FP32 or I32 accumulators.

### Storage and numerical semantics

Let K be the original reduction length. A compressed row has
`2*(K//4) + min(2, K%4)` stored elements. Each group of four takes one
U8 mask. The least significant bit names the first feature. Exactly
two bits must be set in the low nibble and all upper bits must be zero.
Store the selected values in increasing feature order. The final group
of three permits masks 3, 5 or 6. A group of two or one requires 3,
and a single remaining feature occupies only one value slot. The warp
uses zero for the missing slot. The device checks dynamic masks before
they reach the selector hardware. Invalid packing faults the launch
and suppresses publication.

`sparse.pack(t)` requires all omitted bit patterns to be zero. This
preserves signed zero and nonfinite payloads as occupied positions.
`mode="magnitude"` prunes finite rows by magnitude, and
`mode="weighted"` accepts a vector of feature weights. Use
`sparse.select` for an existing mask tensor. `Packed.unpack` expands
an encoding to a requested layout.

`dot_sparse(values, masks, b[, bias])` infers K from the dense
operand, validates the compressed width and broadcasts the leading
batch dimensions. `transpose_b` orients the last two axes of B.
`transpose_out` swaps the final two result axes before broadcasting
the optional bias and applying the activation. These transformations
allow a compressed right weight in `x @ w.T` without materializing
a transposed output. Use `tl.dot_sparse`, `tl.sparse_width` and
`tl.sparse_groups` when constructing an equivalent JIT kernel.

The TensorIR evaluator multiplies selected pairs in increasing K.
An omitted coordinate never consumes the corresponding B value.
A dense zero multiplied by infinity or NaN can consequently differ
from the sparse result, even on a bit-preserving weight conversion.
The physical replay instead gathers pairs from the named candidate
lanes and executes the two hardware dot reductions for each result
register. Floating output can differ from the TensorIR order.
The checker rejects unsafe integer depth and both execution paths
fault on I32 bias overflow.

### Select, qualify and export a projection

`sparse projection` accepts a live matmul with a constant rank-two
weight. Select `--side left` for a left weight and `--node NAME`
when there are multiple candidates. `convert` rewrites the graph
in exact or magnitude mode. `assess` also checks every source output
against both the converted TensorIR and its scheduled host replay.
`--require-saving` counts actual live constant bytes, including the
original dense weight when still used elsewhere.

`fit` evaluates the activation-producing prefix on its fitting cases.
For each row and group it scores every admissible pair on the original
activation vectors. `--refit` also solves for a correction to each
retained pair using least squares. `--ridge` adds a penalty on the
correction, scaled by the number of vectors and squared peak group
activation. Selection scores include rounding and clipping back to
the operand format. Limits on vectors, input elements and estimated
work apply before fitting. A lower sum of group residuals alone
does not bound the error of the final outputs.

The example uses two distinct sets of affine sequences. A fitted
pair can recover the contribution of pruned features on both sets.
Weights occupy 28 raw bytes, compressed values take 16 and masks take
four. The optional digest check repeats fitting and comparison before
emitting the graph. Use an empty working directory.

```sh
python3 - <<'PY'
from pathlib import Path
import numpy as np
from aigpu_cc import Builder, Tensor, dumps

b = Builder("projection")
x = b.input("x", (4, 7), "fp16")
raw = [[2, 1, 2, 3, 4, 5, 0], [7, 6, 5, 4, 1, 0, 3]]
w = b.constant("w", Tensor.from_array(raw, dtype="fp16"))
graph = b.finish(b.op("matmul", x, w, transpose_b=True, name="fc"))
Path("fc.json").write_bytes(dumps(graph))
for j in (0, 3):
    path = Path(f"set{j}")
    path.mkdir()
    (path / "x.bin").write_bytes((np.arange(28) + j).astype("<f2").tobytes())
PY
python3 -m aigpu_cc.rv64 sparse projection fc.json
python3 -m aigpu_cc.rv64 sparse fit fc.json --inputs set0 --validation set3 \
  --refit --require-saving --block 8 --staging direct > assessment.json
digest=$(python3 -c 'import json; print(json.load(open("assessment.json"))["assessment_sha256"])')
python3 -m aigpu_cc.rv64 sparse fit fc.json --inputs set0 --validation set3 \
  --refit --require-saving --block 8 --staging direct \
  --sha256 "$digest" --graph-only > sparse.json
python3 -m aigpu_cc.rv64 sparse ir sparse.json --block 8 --staging direct
python3 -m aigpu_cc.rv64 sparse locality sparse.json --block 8 --staging direct
python3 -m aigpu_cc.rv64 sparse route sparse.json --block 8 --staging direct \
  --inputs set3 --point 2,1 --k 4
python3 -m aigpu_cc.rv64 sparse capture sparse.json --block 8 --staging direct \
  --inputs set3 > issue.json
python3 -m aigpu_cc.rv64 sparse execute issue.json
```

Repeat `--extra-inputs` to extend the fitting corpus. `--validation`
cases are held out of the fit. Exact duplicate input sets across
these groups are rejected. By default `--atol` and `--rtol` are
zero. Accuracy decisions cover the supplied examples, and physical
replay is still a host prediction. Compile the selected graph with the
same schedule to evaluate actual SimX execution.

```sh
python3 -m aigpu_cc.rv64 compile sparse.json --sparse --block 8 --staging direct \
  --timeout 240 --build "$APP_BUILD" --runtime "$SIM_BUILD" -o module
python3 -m aigpu_cc.rv64 inspect module --format sparse-ir
python3 -m aigpu_cc.rv64 run module --inputs set3 --build "$APP_BUILD" \
  --runtime "$SIM_BUILD" --timeout 240 -o run
python3 -m aigpu_cc.rv64 verify-tfr module --inputs set3 --run run
```

### Inspect selectors and measure execution

Each consumer warp computes an 8 by 8 tile. One issue spans K=16 for
16-bit operands and K=32 for bytes. Four accumulator rows and two
columns participate in one micro-operation. Each lane reads a packed
A word, gathers selected elements from two B words and accumulates into
a named destination. Sixteen micro-operations cover two depth steps,
two row groups and four column groups. The linked-image audit requires
a matching `TCU_LD` and `WMMA_SP` pair in order. The selector packet
uses 32 local bytes and four banks. The active half for 16-bit inputs
has zero padding in the unused words.

`--staging direct` leaves the value panels in global memory, with
selectors still in local memory. `left`, `right` and `both` stage
packed words using an XOR permutation. Optional producer warps and
two pipeline slots require panel staging. `sparse search` lists
isolated candidates, `item` and `destination` map logical outputs to
threads and registers, and `local` and `selector` identify shared
memory owners. `requests` and `locality` model the schedule's memory
accesses under a bounded reference order. These estimates exclude
instruction timing and physical cache effects.

`sparse route` traces a term in final output coordinates. `capture`
records a replayed issue's input register files and selectors.
Choose `--ordinal`, `--warp` and `--step` to target another tile.
`execute --observed FILE` checks an independent physical destination
fragment, reporting the first differing lanes and their reductions.
`sparse decode --format fp16 --expand` lists the micro-operations.
`packet` reads a raw 32-byte little-endian selector packet. `value`
explains the two depth steps of a single output, and `simulate`
replays the complete scheduled graph.

Use `prune --sparse` and `measure --sparse` for the warp search axes,
or `gpu.Config(backend="sparse", ...)` in the JIT. Exercise both native
launch and measured JIT selection from the configured application build.

```sh
cd "$APP_BUILD"
python3 "$SRC/tests/compiler/test_sparse_simx.py" --runtime "$SIM_BUILD"
python3 "$SRC/tests/python/triton/test_sparse_schedule_simx.py" --runtime "$SIM_BUILD"
```

## Grouped convolution and its two adjoints

Use `conv2d` for NCHW cross-correlation with OIHW filters. The filter's
second dimension is the number of input channels per group. Padding is
ordered top, left, bottom, right. A channel bias has the accumulator
dtype. With strides larger than one, the output shape alone can describe
several input shapes. TensorIR makes this distinction explicit.

| Operation | Inputs | Additional argument | Result |
|---|---|---|---|
| `conv2d` | X, W, optional bias | Optional activation | Y, FP32 or I32 |
| `conv2d_dx` | dY, W | `input_shape` | dX, FP32 |
| `conv2d_dw` | X, dY | `filter_shape` | dW, FP32 |

The gradients apply to the affine output before nonlinear activation.
`conv.backward` takes that derivative directly and can append a bias
sum. `conv.training` takes a derivative at the activated output and
constructs the pullback for identity, ReLU, SiLU or exact-form GELU.
The ReLU derivative at zero is zero. The GELU and SiLU derivatives are
compositions of FP32 TensorIR operations and retain their rounding and
underflow behavior. With `narrow=True` the graph explicitly casts the
preactivation derivative to the input dtype before forming gradients.
`conv.transpose` expresses a linear transposed convolution through
`conv2d_dx`. The output remainder on either axis must be smaller than
the corresponding stride. Each gradient supports row or column storage
within its last two axes.

### Implicit contractions

The default RV64 backend assigns each result element to a scalar thread.
This covers FP32, FP16 and BF16 gradients with an incoming derivative
in FP32 or the forward operand dtype. `--conv` selects a warp schedule
for every live forward and adjoint. Both matrix operands must use the
same FP16 or BF16 format. Signed I8 forward convolution is also supported.
An ineligible stage rejects the requested policy before compilation.

Write N for the image count, C and F for channels and filters per group,
H and W for image size, P and Q for output size, and R and S for the
filter footprint in taps. Each group yields one implicit product of
shape M by N′ over depth K.

| Direction | M | N′ | K | First panel | Gathered panel |
|---|---:|---:|---:|---|---|
| Forward | F | N P Q | C R S | W | X |
| Input adjoint | C | N H W | F R S | W | dY |
| Filter adjoint | F | C R S | N P Q | dY | X |

Each warp issues dense Vortex WMMA. Only packed fragments and chosen
LMEM panels exist at runtime. The virtual operand shapes in the
listing require no arena allocations. Clipped windows and input-adjoint
stride holes inject zero bits. A complete aligned first-panel word can
be fetched as one 32-bit value. Other cases use per-slot gathers.
`--conv-order spatial` walks adjacent taps or output pixels first.
`--conv-order outer` makes the channel, filter or batch index fastest.
This can change both address locality and rounding. `--conv-orders`
sweeps the two choices during `prune` or `measure`.

All lanes participate in synchronization. The first detected nonfinite
packed floating operand signals a device fault and contributes a safe
zero word so the block can finish. This check covers values actually
loaded by the gather. The I8 path checks accumulator bias overflow
before activation. TFR replay reconstructs packed registers and
per-micro-operation carry rounding. `verify-tfr` also replays floating
point sums and means in scalar RV64 index order, including the bias
gradient, with 65,536-element working windows. Other ordinary nodes
use the TensorIR host evaluator. The standard `verify` command retains
its independent NumPy reduction and may require tolerances.

### Trace and check a training graph

The following commands assume the compiler Python path from above and
a fresh directory under the application build.

```sh
python3 - <<'PY'
from pathlib import Path
import numpy as np
from aigpu_cc import Builder, conv, dumps

b = Builder("spatial")
x = b.input("image", (1, 4, 4, 5), "fp16")
w = b.input("filters", (4, 2, 2, 2), "fp16")
dy = b.input("upstream", (1, 4, 3, 4), "fp16")
args = dict(groups=2, stride=(2, 1), padding=(1, 1, 2, 0), dilation=(1, 2))
y = b.op("conv2d", x, w, name="logits", **args)
dx = b.op("conv2d_dx", dy, w, input_shape=b.type(x).shape, name="dx", **args)
dw = b.op("conv2d_dw", x, dy, filter_shape=b.type(w).shape, name="dw", **args)
graph = b.finish(y, dx, dw)
assert conv.Triplet.find(graph).results == ("logits", "dx", "dw")
Path("spatial.json").write_bytes(dumps(graph))
Path("feed").mkdir()
for value in graph.inputs:
    data = (np.arange(value.type.numel) % 11 - 5) / 4
    Path("feed", value.name + ".bin").write_bytes(data.astype("<f2").tobytes())
PY
python3 -m aigpu_cc.rv64 conv ir spatial.json --staging both --producer-warps 1
python3 -m aigpu_cc.rv64 conv edge spatial.json --node logits --point 0,0,0,0 \
  --k 3 --link dx --link dw
python3 -m aigpu_cc.rv64 conv duality spatial.json --inputs feed
python3 -m aigpu_cc.rv64 prune spatial.json --conv --widths 8 16 \
  --conv-orders spatial outer --staging-modes direct both
```

`conv edge` joins a real image, weight and output location to the
physical consumer in each requested stage. This is a geometric join.
For the stronger check, `conv duality` verifies matching shapes,
attributes and SSA operands for a forward and two adjoints. It compares
the three pairings of Y minus bias with dY, X with dX and W with dW to
an independent exact sum of X × W × dY. The host uses integer multiples
of 2^-447 to preserve even FP32 subnormal products. It validates each
group separately against `atol + rtol × sum(abs(X × W × dY))` before
rounding report numbers. The default accepts zero error. Use explicit
error budgets for non-dyadic test data or rounded outputs. A passing
scalar identity alone cannot establish element-wise agreement. Also
compare full outputs and run independent directional derivatives.

For larger examples, set `--product-limit`, `--element-limit` and
`--group-limit` for the audit, independently of arena, matrix and CPU
replay limits. `conv destination` and `conv item` recover output
ownership. `conv route` follows a bounded K interval. `conv input`
decodes a specific physical register slot. `conv capture` reconstructs
registers at one warp issue and `conv simulate` runs a bounded replay.
`conv requests` and `conv locality` model addresses and memory effects.
Profile fields with estimated costs are static predictions.

With the RV64 tile-profile runtime from above, build a staged module
and verify the resulting SimX data.

```sh
python3 -m aigpu_cc.rv64 compile spatial.json --conv --block 24 --staging both \
  --slots 2 --producer-warps 1 --timeout 240 --build "$APP_BUILD" --runtime "$SIM_BUILD" -o module
python3 -m aigpu_cc.rv64 inspect module --format conv-ir
python3 -m aigpu_cc.rv64 run module --inputs feed --timeout 240 \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" -o run
python3 -m aigpu_cc.rv64 verify-tfr module --inputs feed --run run
```

The JIT language supports `tl.conv2d`, `tl.conv2d_dx`, `tl.conv2d_dw`
and `tl.conv_transpose2d`. Each program sees its own CHW or NCHW image
block and filter set. The compiler folds program IDs into channel
groups, keeping explicit batch and program coordinates independent.
Use `tl.conv_length` and `tl.conv_remainder` for static sizes and
`gpu.Config(backend="conv", conv_order="outer")` for tuning. The
following checks include a multi-warp producer pipeline, independent
SimX readbacks and JIT measurement with cache validation.

```sh
cd "$APP_BUILD"
python3 "$SRC/tests/compiler/test_conv_simx.py" --runtime "$SIM_BUILD"
python3 "$SRC/tests/python/triton/test_conv_schedule_simx.py" --runtime "$SIM_BUILD"
```


## Differentiate and compile a training graph

Use `aigpu_cc.autodiff` with NumPy to transform a checked static graph.
The result is a new TensorIR function. Its ports and operations follow
the same rules as the forward program. The reference methods below
run on the host. The subsequent RV64 commands compile and execute one
of these functions on SimX.

Run this example in a fresh working directory with the environment
from the beginning of this document.

```sh
python3 - <<'PY'
from pathlib import Path

from aigpu_cc import Builder, Tensor, autodiff as ad, dumps

b = Builder("fit")
x = b.input("x", (2, 2))
w = b.input("w", (2, 1))
y = b.input("y", (2, 1))
prediction = b.op("matmul", x, w, name="prediction")
gap = b.op("sub", prediction, y, name="residual")
loss = b.op("mean", b.op("square", gap), name="loss")
source = b.finish(loss, prediction)
data = {
    x: Tensor.from_array([[1., 2.], [3., -1.]], b.type(x)),
    w: Tensor.from_array([[.5], [.25]], b.type(w)),
    y: Tensor.from_array([[.5], [.25]], b.type(y)),
}
pb = ad.grad(source, w, loss)
result = pb.run(data)
assert result.gradients[w].array().tolist() == [[3.5], [0.]]
split = ad.Checkpoint(pb, max_saved_bytes=8)
assert split.run(data).run() == result
h = ad.hessian(pb, data)
assert h.values.array().tolist() == [[10., -1.], [-1., 5.]]
local = ad.vjp(source, w, prediction)
normal = ad.NormalMap(local, shift=.25)
rhs = result.gradients
step = ad.solve(normal, data, rhs)
assert step.converged
assert ad.pairing(local, data, rhs, ad.directions(local.seed_types)).passed
Path("fit.json").write_bytes(dumps(source))
Path("feed").mkdir()
for key, tensor in data.items():
    Path("feed", key + ".bin").write_bytes(tensor.data)
PY
python3 -m aigpu_cc.autodiff check fit.json --mode grad --wrt w --root loss --inputs feed
python3 -m aigpu_cc.autodiff matrix fit.json --mode vjp --wrt w --root prediction --inputs feed
python3 -m aigpu_cc.autodiff emit fit.json --mode grad --wrt w --root loss -o derivative.json
python3 -m aigpu_cc.autodiff verify fit.json --mode grad --wrt w --root loss --candidate derivative.json
python3 -m aigpu_cc.autodiff stage fit.json --mode grad --wrt w --root loss --inputs feed -o prepared
```

Use a configured tile build and runtime for the optional device check.

```sh
python3 -m aigpu_cc.rv64 compile derivative.json --timeout 300 \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" -o module
python3 -m aigpu_cc.rv64 run module --checkpoint prepared --timeout 300 \
  --build "$APP_BUILD" --runtime "$SIM_BUILD" -o run
python3 -m aigpu_cc.rv64 verify module --checkpoint prepared --run run
```

### Semantics of derivatives

| Transform | Runtime vector inputs | Additional outputs |
|---|---|---|
| `grad` | None, one scalar root | Gradient per target |
| `Request(seed="ones", wrt=...)` | None, all root elements have unit cotangent | Gradient of the sum |
| `vjp` | One cotangent per selected root | Transposed Jacobian times cotangents |
| `jvp` | One direction per differentiation target | Jacobian times directions |
| `hvp` | One direction per input variable | Scalar gradient and its transposed Jacobian times directions |
| `NormalMap` | Direction and optional intermediate diagonal | Matrix-free normal product |

A pullback accepts selected roots even if the original graph did not
return them. Forward retention returns the original output list, including
discrete outputs. A target can be a real input, constant or intermediate.
`stop` blocks propagation through a definition. The value itself may
receive a cotangent. Discrete data and selector choices carry no gradient.
By default a disconnected target is an error. `allow_unused=True` emits
an explicit zero for that target.

`feed` binds directions or cotangents using their original names.
`split` checks and unpacks a complete output mapping from the device or
the interpreter. The public gradients are FP32 and use each target's
logical shape and physical layout. `Pullback.describe()` records the
source, policy, activity, generated ports and graph digest. `restore`
recompiles the transform from the source under the caller's approved
policy and checks every manifest field. The CLI accepts one `--wrt`
per target, one `--root` per chosen output and one `--stop` per cut.
`stage` prepares a joint call using original arguments and, when
required, an FP32 vector directory or a reproducible sign vector.
`emit` writes a fresh graph. `verify` rebuilds it and optionally
checks its canonical graph hash via `--sha256`.

The transformation counts operand occurrences, including aliases. It
combines contributions in reverse definition order with pairwise sums
by default. `Policy(accumulation="linear")` requests a left fold.
Each transformation bounds generated work, values, edges, attention
scores and pool taps. These bounds are independent of the compiler's
target limits. A large derivative can exceed the RV64 launch limit or
the available memory. No derivative selects a substitute target.

The scalar rules cover real elementwise operations, storage conversion,
broadcast, reductions and cumulative sums. Real casts have an identity
tangent. Rounding, absolute value at zero and ReLU at zero have zero
derivative. Clamp includes both endpoints. Minima, maxima and max pooling
split equally among tied real entries. Gather and indexed loads accumulate
repeated coordinates using scatter-add. Padding contributes no derivative.
DXA block gradients reconstruct physical addresses from the descriptor,
including overlaps and clipped tails. Scale gradients for dequantization
use the centered integer codes. Packed data and integer weights remain
discrete. Derivatives assume valid inputs to the primal. Dropping forward
results can also remove their data-dependent checks.

Matrix, convolution and transposed convolution derivatives use FP32
accumulation. `Policy(low_precision_products=True)` explicitly rounds
contraction inputs for low-precision matrix schedules. It can change the
numerical derivative. The 2:4 pullback keeps the supplied mask fixed.
Expert routing keeps the selected IDs fixed, sums gradients in physical
parameter order after remapping, and differentiates either selected or
full softmax mass, or external weights. Expanded expert products can
require more memory and a different reduction order than the fused
operator. The attention derivative expands the score matrix under a
batched limit and reduces grouped KV contributions. It preserves
structural masks, additive bias, and the specified empty-row convention.
Softmax centers incoming gradients at a mode to retain small tails.
Rotary embeddings support partial widths and either pairing order.
Layer, RMS and floating fused normalization use the real-valued formula
in FP32, including the residual storage conversion where applicable.
These rules do not model the derivatives of finite rounding errors.

### Split a step or inspect its sensitivity

`Checkpoint` constructs separate forward and backward programs.
A `Tape` accepts typed forward results and holds the public outputs,
the needed immutable original arguments and the selected activations.
To use a device, launch `split.forward`, bind its readback using
`tape = split.prepare(inputs, outputs)`, launch `split.backward` with
`tape.feed(cotangents)` and decode it with `tape.split(outputs)`.
`saved=` specifies an explicit set of shared definitions. The automatic
planner explores a bounded number of cuts and ranks recovered work per
additional byte. `max_saved_bytes` covers extra checkpoints only. The
report counts live-through input bytes and public outputs separately.
Recomputed work counts the shared logical operations before either
phase is independently optimized. The CLI emits the two functions using
`--phase forward` and `--phase backward` with the same `--saved-bytes`
or repeated `--save` selections.

`finite_difference` perturbs graph inputs and uses the actual
storage-rounded displacement on both sides. It freezes detached
intermediates and rejects an entirely vanished perturbation. Check
sensitivity to step size, especially near gates or internal format
conversions. `pairing` instead checks the two scalar contractions of a
pushforward and pullback. Small dense Jacobians can be assembled by rows
or columns. Curvature assembly retains both halves, so a loss of symmetry
remains observable. A `Budget` bounds logical elements, evaluations and
charged interpreter work per diagnostic.

`NormalMap` composes two derivative actions into one graph for either
`Jᵀ W J` or `J W Jᵀ`, with optional diagonal damping. `spectrum` runs
a bounded host power iteration and reports an eigenpair residual. A
stationary point alone does not establish the global maximum gain.
`solve` uses a damped conjugate gradient iteration, requiring nonnegative
weights and positive damping. It measures the residual again at every
rounded iterate. Check `converged` before using the result. Both iterative
diagnostics explicitly evaluate the TensorIR normal product on the host.

Run the operator, transform, CLI and optional native checks with

```sh
cd "$APP_BUILD"
python3 -m unittest discover -s "$SRC/tests/compiler" -p 'test_autodiff*.py'
python3 "$SRC/tests/compiler/test_autodiff_simx.py" --runtime "$SIM_BUILD"
```

## Execute a resumable optimizer step

Training here uses an ordinary scalar FP32 loss in TensorIR. The
training compiler differentiates that loss and adds the slot updates,
optional accumulation, global clipping and commit selection to **one
TensorIR graph**. The host binds step counters, scalar schedules and
the loss scale. Every model, master, moment and unfinished gradient
tensor is explicit in the graph interface. Each returned state is
validated before it becomes the next input. Choose the interpreter or
RV64 SimX explicitly. The reference path has no device claim.

### Train a small classifier

Run the following in a fresh directory with the SDK and compiler on
`PYTHONPATH`. The class indices omit the final axis. Each of the
three inputs is a different basis vector. The recipe fits a single
weight matrix without bias or synthetic data generation at runtime.

```sh
export PYTHONPATH="$SRC/compiler:$SRC/python"
python3 - <<'PY'
from pathlib import Path
import numpy as np
from aigpu_cc import Builder, Tensor, training as tr
from aigpu_cc.ir import dumps
from aigpu_cc.frontend import write_checkpoint

b = Builder("classify")
x = b.input("x", (3, 3))
w = b.input("w", (3, 3))
y = b.input("y", (3,), "i32")
logits = b.op("matmul", x, w, name="logits")
loss = tr.cross_entropy(b, logits, y, name="loss")
source = b.finish(loss, logits)
method = tr.Adafactor(power=.75, scale_parameter=False)
recipe = tr.Recipe(loss, [tr.Group(w, tr.Schedule(.125), method)])
Path("model.json").write_bytes(dumps(source))
Path("recipe.json").write_bytes(recipe.dumps(pretty=True))
write_checkpoint("weights", {w: Tensor.splat(b.type(w), 0.)})
write_checkpoint("batch", {x: Tensor.from_array(np.eye(3), b.type(x)),
                           y: Tensor.from_array(np.arange(3), b.type(y))})
PY

training() {
    python3 -m aigpu_cc.training "$1" model.json --recipe recipe.json "${@:2}"
}
training emit -o joint.json > plan.json
training init --checkpoint weights -o initial
training run --state initial --target reference --batch batch --count 2 \
    --min-updates 2 --max-skips 0 --min-loss-drop .05 --windows -o trial > report.json
digest=$(python3 -c 'import json; print(json.load(open("report.json"))["training_sha256"])')
training verify --state initial --target reference --batch batch --count 2 \
    --run trial --sha256 "$digest"
training changes --state initial --other trial/final --optimizer
training freeze --state trial/final --result logits -o inference.json
training export --state trial/final -o learned
```

For this example the state uses 60 bytes. The nine weights take
36 bytes. The three row and three column second moments take
24 bytes. A two-update check measures the pre-update batch losses
at each step. A positive drop on this repeated batch does not
establish held-out accuracy or general convergence.

For a live native run, keep the configured RV64 environment from
the earlier examples. Use a separate completion directory. The
module must have been compiled from the exact joint graph.

```sh
python3 -m aigpu_cc.rv64 compile joint.json --build "$APP_BUILD" \
    --runtime "$SIM_BUILD" --block 8 --max-blocks 1 --timeout 420 -o train-module
training run --state initial --target simx-rv64 --module train-module \
    --build "$APP_BUILD" --runtime "$SIM_BUILD" --timeout 300 \
    --batch batch --count 2 --compare --atol 2e-6 --rtol 1e-5 \
    --min-updates 2 --max-skips 0 --min-loss-drop .05 -o live > live.json
digest=$(python3 -c 'import json; print(json.load(open("live.json"))["training_sha256"])')
training verify --state initial --target simx-rv64 --module train-module \
    --timeout 300 --batch batch --count 2 --compare --atol 2e-6 --rtol 1e-5 \
    --run live --sha256 "$digest"
```

`--compare` explicitly evaluates the original joint graph on the
host for each returned device result. It checks every public output,
persistent value and control flag. Zero tolerances request exact
storage bytes. Verification reopens the checked module, reconstructs
each initial arena, checks the device transcript and reapplies the
original comparison policy. It also verifies the complete final
optimizer checkpoint. Reference verification recomputes the segment.
Both need the same initial state, input stream and a separately
retained manifest digest. An artifact's own digest alone cannot
attest its origin. A failed operation can leave diagnostics without
a completion manifest. Use a new destination to retry.

### Objective and optimizer semantics

`cross_entropy` accepts hard I32 labels, optional ignored labels and
class weights, or supplied floating distributions. With a weighted
hard-label mean, the denominator is the sum of the nonignored target
weights even with label smoothing. Use `empty="zero"` to choose zero
for empty mass. The default division gives NaN on an empty batch,
so the finite-loss check skips the update. Log probabilities collect
the exponential tail separately and use `log1p`, preserving small
nonzero loss and adjoints for a dominant class. The logistic loss
supports per-positive weighting and integer focal modulation.
Regression offers MSE, L1, Huber and smooth L1. Cosine distance and
paired contrastive objectives scale each embedding before computing
its length. Supply finite activations and valid, normalized targets.
The compiler checks tensor shapes and dtypes but does not renormalize
user distributions.

A `Group` selects disjoint trainable inputs. Other graph inputs
remain explicit microbatch arguments. SGD supports momentum with
first-step initialization, dampening or Nesterov, and optional
decoupled decay. AdamW includes bias correction and optional AMSGrad.
Lion uses the sign of a short momentum blend and keeps a separate
running blend. Adafactor uses a row and column moment per innermost
matrix when that saves space and the configured minimum dimension
is met. Otherwise it keeps the full second moment. Update `t`,
starting at one, contributes `t**(-power)`. It clips the conditioned
update by RMS and can scale the rate by parameter RMS. Its optional
momentum tracks the scaled, clipped update. Relative steps cap the
explicit learning rate at `1/sqrt(t)`. Model-dependent RMS scaling
comes after that cap. Reported rates exclude the RMS factor.

The recipe supports fixed or dynamic power-of-two loss scaling.
Reverse seeds use the current scale. FP32 master values retain small
updates to FP16 or BF16 weights. For an accumulation window of `N`,
each gradient is unscaled and divided by `N` before summation.
Global clipping uses the window's mean gradient across all groups,
prior to decay and the method's own conditioning. A peak and a
normalized vector length avoid the overflow of a raw sum of squares.
The global norm is reported before clipping. All device arithmetic
still obeys the selected TensorIR precisions. Overflow of a projected
slot, narrowed model, loss or accumulated gradient can discard a
window. A discarded window halves a dynamic scale down to its lower
bound and consumes the failing microbatch. It does not advance
optimizer time, decay or warmup. Successful windows grow the scale
at the configured interval. No numerical check substitutes host
updates after a device fault.

### Resume, data order and measurement

`Program.initial` can take explicit FP32 masters whose narrowing agrees
with the supplied model. `State.write` and `Program.read` use sharded
safetensors with the program fingerprint and clock. Resume includes
partial accumulators. `Trainer.train` uses an explicit `Reference` or
`Native` executor. For custom launch orchestration, call `Trainer.begin`,
execute the joint graph with `attempt.feed` and return its complete
results to `Trainer.commit`. The trainer checks that the input state
is still current before publishing. A competing update raises
`StaleState`. This check guards publication within that trainer.
External computations and filesystem side effects remain separate.

`train` and `replay` accept a finite list of microbatch dictionaries
or `Dataset.batches`. The CLI accepts repeated `--batch` checkpoints
or `--raw-batch` directories, or one `--dataset` checkpoint. Sampled
arguments must share a dataset size and a static leading batch
width. Mark fixed per-call arguments with `--shared NAME`. `--seed`
enables independent epoch permutations. `--tail drop` discards the
last incomplete batch in each epoch. `--tail wrap` continues filling
from the next epoch. The consumed-attempt counter selects the cursor
even after a discarded update. An exact restart requires the same
dataset and sampling policy.

`RunBudget` charges attempts, aggregate logical batch bytes, logical
graph work, native launches and the upper bound on native evidence
bytes. This last bound includes the per-call caps for logs and
manifests. Dataset storage, final checkpoint bytes, record metadata
and per-call reference limits have separate controls. The aggregate
work score uses the unscheduled graph and its result elements.
It does not estimate native instructions or simulation time.

Progress includes one norm per accepted update. Mean losses cover
only completed windows observed from their start. A partial prefix
loaded from a checkpoint has no retained loss history. `Criteria`
rejects unavailable measurements when a bound needs them. CLI gate
failure returns status 3 after retaining valid evidence. Runtime
errors return status 1. `freeze` slices the model to selected public
source results and binds only the needed accepted weights. `export`
emits parameter tensors only, optionally the FP32 masters. `average`
combines checkpoints and initializes fresh optimizer time and slots.
`warm_start` supports explicit renaming and new parameters when
changing recipes. `changes` distinguishes different storage words
from numerical differences, including the two signs of zero.

```sh
cd "$APP_BUILD"
python3 -W error -m unittest discover -s "$SRC/tests/compiler" -p 'test_training*.py'
python3 "$SRC/tests/compiler/test_training_simx.py" --runtime "$SIM_BUILD"
python3 "$SRC/tests/compiler/test_training_factor_simx.py" --runtime "$SIM_BUILD"
```


## Projection adapters

`aigpu_cc.adapters` rewrites eligible TensorIR operations into ordinary
TensorIR. A target is one named right-hand matrix of a floating
`matmul` or an OIHW filter of `conv2d`. An input or embedded weight
can be shared across several projections when the use, orientation
and group count are consistent. The target becomes a frozen value.
Other source arguments, including any unrelated parameters, remain
explicit. `discover` lists eligible targets and their maximum ranks.
Use a fresh directory with the compiler and SDK on `PYTHONPATH`.

```sh
python3 - <<'PY'
from pathlib import Path
from aigpu_cc import Builder, Tensor, training as tr
from aigpu_cc.frontend import write_checkpoint
from aigpu_cc.ir import dumps

b = Builder("project")
w = b.constant("head.weight", Tensor.from_array([[0., 0.], [0., 0.]], dtype="fp16"))
x = b.input("x", (2, 2), "fp16")
target = b.input("target", (2, 2))
y = b.op("matmul", x, w, transpose_b=True, name="projection")
loss = tr.regression(b, y, target, name="loss")
Path("model.json").write_bytes(dumps(b.finish(y, loss)))
write_checkpoint("batch", {
    x: Tensor.from_array([[1., 0.], [0., 1.]], b.type(x)),
    target: Tensor.from_array([[1., -1.], [-1., 1.]], b.type(target)),
})
PY
python3 -m aigpu_cc.adapters discover model.json
python3 -m aigpu_cc.adapters select model.json --rank 1 --precision base -o adapter.json
python3 -m aigpu_cc.adapters init model.json --recipe adapter.json --seed 7 -o initial
python3 -m aigpu_cc.adapters prepare initial --loss loss --method sgd --rate .25 \
    --low-precision-products -o job
python3 -m aigpu_cc.training run job/forward.json --recipe job/optimizer.json \
    --target reference --state job/initial --batch batch --count 4 -o steps
python3 -m aigpu_cc.adapters recover initial --optimizer job/optimizer.json \
    --state steps/final -o trained
python3 -m aigpu_cc.adapters audit trained --batch batch --atol .002 --deploy merged.json
```

`select` accepts repeated `--target NAME` and can initialize a common
rank across the entire list. For different ranks, alpha values or
modes, build `Recipe([Target(...), ...])` and write `recipe.dumps()`.
When projection weights are still graph arguments, `--base` names a
safetensors checkpoint containing exactly those targets. `init`
chooses bounded fan-in uniform input factors and zero output factors.
Its package includes source, recipe, selected external parameters and
the factors. `status` reconstructs the typed plan from this data
before accepting it. `emit` exports individual graph entry points or
checkpoint components, while `pack` restores a native factor archive.

### Execution and training semantics

The internal matrix is output-major. Dense transposition is inferred
from `transpose_b`. Convolution flattens channel and kernel dimensions
per group, with independent A and B matrices and the same rank for
each group. A maps input features to rank and B maps rank to output
features. Scaling defaults to one. Supplying `alpha` sets the factor
to `alpha/rank` or `alpha/sqrt(rank)` with rank stabilization.

* `parallel` adds the scaled factor path after the original projection
  and its bias, before activation. For convolution, A uses the
  original stride, dilation, padding and groups. B is grouped 1x1.
  With `precision="base"`, A, B and the intermediate activation
  use the original operand dtype. The default is FP32.
* `materialized` computes the updated weight once in the graph and
  shares the rounded result across all uses. The sum of the base
  and the scaled matrix update uses FP32.
* `dora` additionally normalizes each updated row by its length,
  bounded below by a positive floor, then applies a trainable
  magnitude. Initial magnitudes are the original row lengths clamped
  to that floor. The gradient includes the direction denominator.
  Magnitudes may be signed, and rounding can affect even the
  initial reconstruction.

Only parallel paths accept dropout. The training graph has explicit
boolean masks per site. Inverted dropout affects the factor branch
alone. Use `batch --batch DATA --seed N --attempt I` to emit a
training checkpoint for attempt I, starting at zero. Supply a
separate batch to the training command per attempt to avoid mask
reuse. `FineTune.batches` addresses draws by the state's attempt
clock so a skipped update still consumes its mask. Inference omits
dropout. `prepare --freeze-a` embeds input factors as constants before
differentiation. Choose `--b-rate` for separate matrix schedules or
`--magnitude-rate` for normalized layers. A full `--optimizer` recipe
can target any nonempty subset of the factors. `recover` extracts
accepted model parameters and restores the fixed factors. The
complete optimizer state remains necessary to resume training.

### Extraction and combination

`fit` reads an exact `--tuned` checkpoint of full floating target
weights. It computes reduced FP64 SVDs of the updates on the host.
Repeated `--batch` checkpoints enable diagonal activation weighting.
The compiler pools per-feature input squares across live tied sites
of the original model. Each convolution output location contributes
a receptive field, including zero padding. The square root of the
mean has a positive floor. Weighting scales each matrix column by
that value and reverses the scaling on the reconstructed right
factor. This models diagonal second moments and ignores cross terms.

`--byte-limit` enables bounded Pareto search for ranks from one up
to each requested ceiling. The search minimizes the exact sum of
the supplied binary64 squared residuals, breaking ties by fewer
bytes and then the lexicographic rank vector. Exhausting a search
limit fails. This objective concerns the truncated SVDs before
factor storage conversion and direction normalization. `fit` also
measures actual merged errors, including a worst-coordinate example
in the source's logical indexing. Repeated singular values can
yield different bases across LAPACK implementations. `FitBudget`
bounds reduced factors, order, matrix count, elements and an SVD
work proxy. Library workspace is separate.

`mix` accepts repeated packages and coefficients for the same frozen
source and selected weights. The additive forms concatenate factor
blocks, with rank equal to the sum. Direction-normalized layers and
oversized ranks require materialization. `--form blend` combines
resolved updates relative to the shared base, writing a frozen
graph. `--form compress` refits that combination to the first
package's recipe. `NameMap` and the `export` and `import` commands
handle conventional linear or convolution safetensors using explicit
keys. External checkpoints require `--foreign` when they lack this
compiler's provenance. The user supplies the corresponding base,
scale and orientation through the source and recipe.

### Deployment checks

An expanded projection and a merged projection can round differently.
`emit --member merged` gives an unchecked host materialization.
`audit` measures expanded versus merged outputs on explicit finite
host examples. `run` compiles three RV64 modules, uses the actual
device materialization in the deployed graph and records each launch.
`verify` rechecks the three recordings against the source graphs
without rerunning the device. Supply `--run` and `--run-sha256`
and repeat the original inputs and tolerances. `--oracle-atol` and
`--oracle-rtol` govern the individual interpreter comparisons.
`--atol` and `--rtol` govern model drift. A failed drift gate returns
status 3 and leaves `--deploy` unpublished. A passing gate applies
only to the measured examples. The opt-in test covers two native
optimizer updates, deployment, and replay with dense WMMA.

```sh
cd "$APP_BUILD"
python3 -W error -m unittest discover -s "$SRC/tests/compiler" -p 'test_adapters*.py'
python3 "$SRC/tests/compiler/test_adapters_simx.py" --runtime "$SIM_BUILD"
```

## Route live batches across adapter slots

`aigpu_cc.routing` lowers labeled adapter choices to ordinary gather,
matrix and convolution operations. It targets inference on a fixed
model and fixed batch geometry. The same compiled graph takes different
tables and control tensors at each invocation. A serving process can
replace a slot between invocations without changing the graph.

### Create a deployment

Run in a new directory with `compiler` and `python` on `PYTHONPATH`.
This example uses different factor ranks and a third choice that runs
the original projection.

```sh
python3 - <<'PY'
import json
import numpy as np
from aigpu_cc import Builder, Tensor, adapters as a
from aigpu_cc.frontend import write_checkpoint

b = Builder("customer_projection")
x = b.input("x", (3, 4), "fp16")
w = b.constant("w", Tensor.from_array(np.eye(4), dtype="fp16"))
g = b.finish(b.op("matmul", x, w, transpose_b=True, name="result"))
for label, rank in (("alpha", 1), ("beta", 2)):
    plan = a.Plan(g, a.Recipe([a.Target(w, rank, precision="base")]))
    bank = plan.bind({key: Tensor.splat(t, .25) for key, t in plan.parameters.items()})
    a.Package(bank).write(label)
data = Tensor.from_array(np.arange(12).reshape(3, 4), dtype="fp16")
write_checkpoint("samples", {"x": data})
with open("routes.json", "x") as out:
    json.dump({"client": ["alpha", "base", "beta"]}, out)
PY
python3 -m aigpu_cc.routing create --package alpha=alpha --package beta=beta \
    --group result=client --reserve w=3 -o deployment
python3 -m aigpu_cc.routing check deployment --source samples --routes routes.json \
    --results verified
python3 -m aigpu_cc.routing export deployment --member graph -o routed.json
python3 -m aigpu_cc.routing bind deployment --source samples --routes routes.json \
    -o launch
python3 -m aigpu_cc.routing replace deployment --package alpha=beta -o updated
```

The external labels are sorted, with `base` fixed at index zero.
Each control takes a uniform label or a flat list in logical row
order. Python also accepts a checked INT32 tensor of exactly the
declared shape. `--label` selects one slot for every projection.
In `row` mode dense sites index all dimensions except the output
feature. Convolution selects one filter bank per example. `batch`
uses the first output dimension of each projection and `global`
uses scalar controls. Sharing a control requires matching index
shapes. Tied projections can share gathers or choose different
slots at successive uses of the same base weight.

For parallel adapters the table stores A, B and one FP32 scale
per slot. A and B are padded with zero factors up to the reserved
rank. Base selections bypass the update. The factor dtype must match
across slots of a weight. The convolution lowering folds selected
examples into the group dimension and restores the original output
layout after projection. The compiler also supports complete
materialized tables, including direction-normalized updates. Supply
`--materialize` to convert parallel branches to merged weights during
host packing. This changes rounding. The selection checker compares
against the chosen form, so use the adapter merge audit separately
when qualifying that conversion.

The shared archive stores one unfrozen source graph, one frozen base
payload and the recipes and factors of all slots. Reading rebuilds
the tables and complete graph. `status` reports their identities and
the static gather volume before optimizer reuse. A digest pins a known
artifact, and the producer must be trusted. `--pin LABEL=SHA256` pins
all input packages. `--sha256` pins an existing deployment.
`export --member specialized` embeds the tables and pairs with
`bind --without-tables`. `bind --fixed-indices` instead freezes the
request's decisions and leaves table arguments available.

### Schedule independent clients

`Batcher` first checks independence of logical leading rows. It rejects
reductions over the batch, position-specific bias or scaling, indices
that can access other clients, scalar losses, global route controls
and any other dependence it cannot prove. A shared bias vector can
be declared with `shared=["bias"]`. All remaining arguments carry
the same leading extent. This is a shape and dependence check for
tensor operations. It provides no resource, timing or fault isolation
between clients. A fault can invalidate the entire launch.

The following example uses the deployment above. Client tensors may
have shorter first axes. Each item stays intact within one launch.

```python
from aigpu_cc import Tensor, TensorType, routing as r

model = r.Archive.read("deployment").model
queue = r.Batcher(model.plan)
items = [
    queue.item(f"c{i}", {"x": Tensor.splat(TensorType((1, 4), "fp16"), i)}, slot)
    for i, slot in enumerate(("alpha", "base", "beta", "alpha"))
]
schedule = queue.schedule(items, strategy="exact")
outcome = schedule.verify(model)
assert len(outcome.checks) == 2 and schedule.padding == 2
assert tuple(outcome.outputs) == ("c0", "c1", "c2", "c3")
assert outcome.outputs["c3"]["result"].array()[0, 0] == 3.75
registry = r.Registry(model)
prior = registry.read()
next_revision = registry.replace(prior, {"alpha": model.banks["beta"]})
assert prior.model.plan is next_revision.model.plan
```

The ordered strategy preserves submission order. Compact packing uses
first fit in descending row count, accelerated by subtree free-space
maxima. Exact packing accepts the greedy answer if a lower bound proves
it optimal. Otherwise it uses bounded subset search for a minimum
number of launches. Exhausting the state limit fails. The batcher
duplicates the final valid row and its route into spare positions.
Demultiplexing strips those rows and preserves column layouts and BF16
storage bits. The result mapping follows original client order. The
registry publishes a fully prepared model only if the caller's revision
is still current. Earlier requests retain their original model.

### Verify device execution

`check` interprets the packed graph and independently evaluates
the original bank programs one site at a time. Earlier routed outputs
become inputs at later sites. Each selected slot is evaluated over
the complete site before selecting rows, with that additional work
charged against a separate budget. Checks require finite results and
default to exact storage equality. Set explicit `--rtol` and `--atol`
for rounding changes from rank padding, contraction order or device
arithmetic.

The `run` and `verify` commands take a trusted, pinned generic RV64
module compiled from the exported graph, the deployment and the
original request. `Schedule.run` additionally checks all clients,
records individual launches and writes `response.json` last. Supply
the returned `digest` to `Schedule.replay` with the same inputs,
policy and tolerances. Replay checks the original ordering, split
points, input identities, verification results and delivered output
digests. The following opt-in test uses dense WMMA and grouped implicit
convolution on SimX, changes rank without recompiling and checks both
native index faults and complete client delivery.

```sh
cd "$APP_BUILD"
python3 -W error -m unittest discover -s "$SRC/tests/compiler" -p 'test_routing*.py'
python3 "$SRC/tests/compiler/test_routing_simx.py" --runtime "$SIM_BUILD"
```

## Incremental grouped-query attention

For a layer that also projects hidden states and tracks each sequence
across named adapter changes, see [adapter switching with sequence-owned KV history](b2_compiler_decode.md).

`aigpu_cc.kv` lowers a streaming layer to a fixed-shape TensorIR graph.
The caller supplies projected Q, K and V for each chunk and chooses
how many tokens to accept from each lane. The same executable handles
partial prompts, speculative scoring, decode and idle lanes. Each
invocation returns the contexts of every active query, the next keys and
values, and the updated occupancy. For example, this step scores five
tokens across two sequences and commits three.

```python
from aigpu_cc import Tensor, kv

spec = kv.Spec(batch=2, heads=2, kv_heads=1, width=4, values=3,
               chunk=3, capacity=4, history=3, rotary=kv.Rotary(4))
plan = kv.Plan(spec)
data = {k: Tensor.splat(t, .25) for k, t in spec.features.items()}
chunk = kv.Chunk(spec, data, active=[3, 2], accept=[1, 2])
step = plan.step(plan.empty(), chunk)
result = kv.check(step)
assert result.state.position == (1, 2)
assert result.lane(0).shape == (2, 3, 3)
assert result.lane(0, accepted_only=True).shape == (2, 1, 3)
assert kv.trace(step, 0, 0, 2).first == 0
```

The new queries and keys can use full or partial rotary encoding with
split halves or interleaved pairs. The host computes angles from absolute
positions in binary64 and supplies the sine and cosine in FP32. The graph
rotates the new vectors once, appends them to the right-aligned row-major
history and scores each active row against itself and up to `history`
preceding tokens. Optional per-head slopes add a relative position bias.
Padded queries produce zero context. The same vector of gather indices
selects the chronological suffix of K and V after the accepted prefix.
An unaccepted token can affect a later proposed query but cannot enter the
successor cache.

### Prefill, rollback and beam changes

Use `kv.Chunk.pack` to pad independent rank-three feature sets. Pass `None`
for idle lanes. `kv.Prefill` splits longer rank-four prompts at chunk
boundaries. `prefill.stream.verify()` checks the packed computation on the
host and `prefill.assemble(result)` returns contexts with the original
padded time extent. `prefill.decode(result, shorter_plan)` transfers the
state to a compatible decode specialization. The new program may change
the query chunk size, input layout and cache capacity while preserving
the attention window, precision and positional settings. Transfer and
`state.rewind` reject requests that would require evicted keys.

A `kv.Stream` takes a plan, the incoming state and a sequence of chunks
or turns. A turn can fork a beam by repeating a parent lane or start a
fresh stream using `None` in its parent list. The stream predicts token
positions, evictions, occupancy and visible score counts before the first
launch. Admission checks bound tensor volume, graph work and reference
score computation. Compact host snapshots omit padding. `kv.load` restores
it and verifies the canonical manifest and reconstructed tensor identities.
A caller retaining the digest from `kv.save` can pin the expected snapshot.

Use `python3 -m aigpu_cc.kv --help` to inspect the file interface. The
`graph` and `empty` commands take a geometry file written by `spec.dumps()`.
`inputs` exports the launch tensors for a checkpoint and a safetensors
archive containing `query`, `key` and `value`. `check` and `prefill` run
the interpreter with a separate chronological reference. `trace` gives
absolute token numbers, row scores, normalized weights and entropy.
`status`, `fork`, `rewind` and `transfer` operate on host checkpoints.

### Native verification

Compile `plan.graph` with `rv64.compile_native` and a Flash policy. Call
`stream.run(module, session, directory)` to execute each turn on RV64
SimX and `stream.replay(module, directory, expected_sha256=result.digest)`
to recheck the recorded runs. Both require exact agreement with scheduled
online attention replay, including the cache outputs. An independent
binary64 attention calculation uses the same rounded rotary coefficients
and checks the committed history exactly. Only context comparisons against
that calculation allow numerical tolerances. The default relative and
absolute tolerances are 1e-5 and 1e-6. The BF16 integration example
explicitly supplies 0.01 and 0.004.

The host transfers the full explicit state between launches. Beam remapping,
checkpoint handling and prefix decisions also run on the host. The tests
cover preprojected inputs and make no claim of persistent device storage,
end-to-end model inference or hardware speed.

```sh
cd "$APP_BUILD"
python3 -W error -m unittest discover -s "$SRC/tests/compiler" -p 'test_kv*.py'
python3 -u "$SRC/tests/compiler/test_kv_simx.py" --runtime "$SIM_BUILD"
```

## Allocating pointwise FP32 kernels

The [pointwise backend](b2_compiler_maps.md) fuses single-output TensorIR
expressions and emits linked RV64F instruction streams. Use
`rv64.Options(maps=scalar.Policy())` or `--scalar-map` to opt into automatic
fusion. Explicit `scalar_map` operations also support reference evaluation
and reverse mode. The `maps` subcommands expose live intervals, interference,
instruction selection, physical register placement, local spills and
per-element replay. The module checker inspects the linked words before
execution. This backend leaves grid control and integer addressing to
the configured Vortex C++ toolchain.

## Deploying RV64 kernels

The [ELF executable and catalog guide](b2_compiler_elf.md) covers
single-file module export, Vortex loader recovery, linked control
flow and physical register estimates. It also shows how to select
a graph variant under resource limits and compare qualified kernels
on a measured SimX workload.

## Cooperative reductions

The [row reduction guide](b2_compiler_fold.md) covers butterfly and
CTA reductions, stable top-k, winner addresses, mixed-precision
calibration and exact rational references. Use `--fold` to opt into
the cooperative schedule. The Python entry point is
`rv64.Options(fold=fold.Policy())`. The original sequential path
remains available for order-sensitive comparisons.

## Prefix scans and ragged sequences

The [prefix guide](b2_compiler_scan.md) covers resettable sums, seeded
reverse traversal, per-prefix accuracy checks and streaming windows.
Use `--scan` or `rv64.Options(scan=scan.Policy())` to select an
eight-lane prefix network. The Triton-like DSL exposes the same
operation within each program through `tl.segmented_sum`.

The [ragged row guide](b2_compiler_ragged.md) shows the compressed
input format, bounded tile partitioning, cooperative kernels and
measured SimX dispatch. It includes a CLI example for exact integer
selection from cumulative row weights.

## Named tensor contractions

The [Einstein summation front end](b2_compiler_einsum.md) plans binary
trees under arithmetic and storage limits. It emits typed TensorIR,
can produce all input gradients and checks alternative compiled paths
against one exact summation oracle.

For large tensors use the [streaming execution guide](b2_compiler_streaming.md).
It covers disk windows, partial sums in TensorIR, exact tails, streamed
adjoints and independent coordinate checks.
