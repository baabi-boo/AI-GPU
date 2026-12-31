# Experimental B2 kernel libraries

The headers under [sw/libs](../../sw/libs) are opt-in C++17 components.
They do not change the installed Vortex API, the accepted matmul profiles,
or the simulator defaults. Use a matching RV64 toolchain and runtime for
the named device entries. Calling a header function from a host program
executes on the host. There is no implicit choice of backend.

## Build and run

Start from the source root with the [pinned tools and initialized
dependencies](../project/developer-guide.md). Use a clean out-of-tree
directory with a compatible host compiler. The generated Makefiles
use the configured tile profile on both sides of a launch.

```sh
SRC=$(pwd -P)
mkdir -p "$BUILD"
cd "$BUILD"
"$SRC/configure" --xlen=64 --profile=aigpu-b2-tile \
  --tooldir="$TOOLS" --osversion=ubuntu/focal
make -j1 -C hw
make -j1 -C tests/libs/aigpu_moe_dnn quant-host
make -j1 -C tests/libs/aigpu_quant all
make -j1 -C tests/libs/aigpu_quant run-simx
```

`quant-host` compiles the C++ tests with undefined-behavior sanitization.
`all` builds the host launcher and a RISC-V module. Only `run-simx` in
this sequence runs the module. It requires the simulator dependencies.
The tests are separate from the full project governance suite.

## Storage and lifetime

Pass element counts to `aigpu::kernels::Span<T>`, element strides to
`Matrix<T>` and byte sizes to the device `Buffer`. The caller must
supply real accessible allocations and keep the descriptors, storage
and launch arguments alive and unchanged during use. Put descriptors
and output parameters outside the data regions. Empty matrices, strides
shorter than the contiguous dimension and wrapping address ranges are
rejected. A matrix occupies the range from its first through its last
element, including internal pitch padding for alias checks. Use
`read_only()` to convert a writable view to an input view.

## Quantized matrices

[formats.hpp](../../sw/libs/aigpu_quant/formats.hpp) accepts finite
binary32 inputs. Conversion rounds to nearest with ties to even and
clips overflow to the finite range. Nonfinite inputs are rejected.
Floating codes preserve the sign of zero. INT4 and INT8 store signed
two's-complement values. TF32 uses a 32-bit word with the low 13 bits
clear. FP8 E4M3FN and E5M2 have maxima 448 and 57,344 respectively.
FP6 E3M2 and E2M3 have maxima 28 and 7.5. FP4 E2M1 has maximum 6.

[planes.hpp](../../sw/libs/aigpu_quant/planes.hpp) defines a line as a
row or column according to the packed layout. Lanes are consecutive
little-endian bit strings, including FP6 across byte boundaries.
Each new line starts on a byte. `storage_for` computes exact capacities
for the data and scale planes. Tail bits and padded lanes must be zero.
A numerical `Reader` validates all codes and scales on opening the view.
Keep the planes immutable while using the reader.

The reconstructed value is the lane value times the product of a
per-group scale and a positive finite tensor scale. Intermediate
products use binary32. Invalid or unrepresentable scales and nonfinite
reconstructions fail validation.

| Scaling | Lanes per group | Scale rule |
| --- | ---: | --- |
| Uniform | No grouping | Tensor scale only |
| MX | 32 | E8M0 exponent from the difference of the binary exponents of the normalized peak and largest finite lane |
| NVFP4 | 16 | E4M3FN nearest to the normalized peak divided by 6, bounded to positive finite values |

MX supports FP4, both FP6 encodings and both FP8 encodings. The MX
exponent is limited to −127 through 127. Code 255 is rejected. Zero
blocks in both scaled modes use a unit group scale. The last group in
each line is padded. Group scales follow the data order, major line
first. This exponent policy can clip the largest lane and differs from
the separate Vortex host helper's ceiling policy.

[quantize.hpp](../../sw/libs/aigpu_quant/quantize.hpp) validates a whole
requested range before writing. `quantize` covers the matrix,
`quantize_lines` covers an interval of physical lines and
`requantize` converts a decoded view directly into another blocking.
Statistics count logical lanes only. `DelayedScale` keeps caller-owned
FP8 peak history. The current scale applies before the next observation.
After each interval, the recent maximum selects the next scale, with
an optional power-of-two ceiling and a configurable headroom margin.

[WeightMatrix](../../sw/libs/aigpu_quant/af4s_matrix.hpp) is a host
adapter for K × N float weights. It writes MXFP4 blocks down columns,
splits the planes across [AF4S v1](../../sw/libs/aigpu_quant/fp4_sparse/README.md)
frames and can extract a contiguous, stock-compatible panel. All frames
except the last hold 1,024 blocks. AF4S stores neither dimensions nor
an ordering checksum. Keep K, N and the frame order with the workload.
The numeric reader checks tail zeros and E8M0 codes, which an opaque
byte-level AF4S decoder need not interpret. Stock panels require
eight-column and 32-depth alignment and at most 1,024 blocks each.
The returned `logical_k` counts elements. A packed kernel K argument
counts half that many bytes.

### RV64 conversion

The module exposes `aigpu_quantize` and `aigpu_dequantize` using the
[96-byte Conversion structure](../../sw/libs/aigpu_quant/device.hpp).
The scalar kernel assigns whole packed lines to workers so sub-byte
writes never race. It issues no tensor instructions. Supply the same
one-dimensional block and grid sizes in the descriptor and launch.
Validate the descriptor with `check()`, clear one 32-bit report per
worker, wait for completion and read all reports. `Dispatch::collect`
rejects any incomplete or erroneous report. A malformed launch may
leave all reports zero. A failing worker may coexist with other
workers that wrote their lines. Discard the entire output on failure.
The caller owns device allocation permissions and synchronization.
These paths do not provide a DMA, TFRv2, FPGA or silicon result.

## Signed INT8 paired transfers

The [cold pair API](../../sw/libs/aigpu_blas/cold_pair.hpp) provides C++
tiling, stored gzip packing and checked accumulation for the existing
[paired tile file protocol](dxa_int8_gemm.md). It accepts independently
pitched row- or column-major inputs. A transfer plan keeps the original
512-tile and 98,304-byte limits. Each job has one nonzero generation and
one zero-based pair number per request. The generation and pair number
are local metadata. They do not travel in the DXARSLT1 response, whose
two endpoint identities repeat at each fresh reset.

1. Validate `SignedProduct` with `cold::Plan::create`. Allocate exclusive
   scratch for `workspace_cells()` signed 32-bit elements. The scratch
   must stay private, including on error.
2. Begin a new `cold::Reduction`. Call `issue` once per pair, retaining
   the ticket with the transport instance. Each returned member contains
   a complete 151-byte gzip file for the corresponding tile.
3. Validate transport, process status and event evidence separately.
   On failure call `reject`. Otherwise pass the exact 200-byte frame and
   its matching ticket to `receive`. Calls are serialized but replies
   may arrive in any order. Both endpoint records and all signed cells,
   including dummy and edge zeros, are checked before either record
   contributes to scratch. A stale, duplicate or erroneous response
   fences the reduction. Use a new reduction after failure.
4. Call `finish` only after the complete set arrives. This copies the
   observed contributions into a separate destination or applies a
   projection. The independent scalar comparisons supply no result.
   The API does not launch a model or establish its provenance.

[int8.hpp](../../sw/libs/aigpu_blas/int8.hpp) supports per-row symmetric
or asymmetric input quantization. Use transposed views for a weight
column. For affine correction, compute `AxisSums` from the same signed
operands and supply both zero points, the sums and logical K to
`Compensation`. Integer bias and fixed-point rescaling operate on
corrected integer accumulators. FP32 projection uses the product of
the two channel scales. Values outside signed 32-bit range fail before
fixed-point requantization. `FixedScale` uses a nonnegative multiplier
and right shift in [0,62]. Validate it before calling the scalar
`apply` method. The checked matrix path validates all scales and
arithmetic before publication.

From the configured directory, `make -j1 -C tests/libs/aigpu_blas int8-host`
requires host zlib headers and Python 3.11 or newer. It tests synthesized
host records, independent gzip inflation and Python wire compatibility.
It launches no RTL. To compare the C++ implementation with a successful
stored-encoding archive, preserve the Python client's original trace
directory and run the following command from the build directory.

```sh
tests/libs/aigpu_blas/test_cold_capture 7 19 5 A.i8 B.i8 C.i32le trace
```

The checker compares the submitted gzip bytes, receives frames in
reverse order and compares every output byte. It is an offline data
check. Use the original client and its model admission checks for
transport and execution evidence.

## Warp matrix products

The [WMMA implementation](../../sw/libs/aigpu_blas/wmma_device.cpp)
targets RV64 with eight threads per warp and the TFR, MX and sparse
features of `aigpu-b2-tile`. The module combines stock
`vortex::tensor::wmma_context` specializations with a common cropped
store, persistent work distribution and optional deterministic
reduction. The ISA query exposes TCU presence but cannot identify
every enabled precision. Build and run against matching profiles.

| Input | K per 8 × 8 tile | Internal group scaling | Accumulator |
| --- | ---: | --- | --- |
| FP16, BF16 | 16 | None | FP32 |
| TF32 | 8 | None | FP32 |
| E4M3FN, E5M2 | 32 | None or MX | FP32 |
| E2M1 | 64 | MX or NVFP4 | FP32 |
| Signed INT8 | 32 | None | Signed INT32 |

Both operands use the same row of this table and the same group
scaling policy. INT8 requires a unit tensor scale and logical depth
at most 131,071. The bound covers every possible signed input pair.
Integer results are raw accumulators. FP6 and FP32 input requests are
rejected by this WMMA path.

### Preparing operands

Use [Panel](../../sw/libs/aigpu_blas/pack_wmma.hpp) on the host or
[Repack](../../sw/libs/aigpu_blas/repack.hpp) on the device. A left
panel stores M input rows. A right panel stores N columns. Both have
K logical elements per line. Quantization runs down K, with tensor
scales kept separately. Scaled planes and all device repacks require
this physical orientation. `Panel::from_float` accepts either source
orientation. `Panel::from_planes` can transpose a uniform plane while
packing. Call `combine` to check the pair and obtain a problem and the
tensor-scale product.

The packed layout pads all three dimensions to tile boundaries.
Each K step occupies 32 bytes per dense line or 16 per sparse left
line. A TF32 lane contains the upper 19 bits of the logical word,
right justified for the tensor load. A 32-byte metadata record holds
the scale bytes of each eight-line group and K step. Selector bits
use the Vortex NT8 gather banks. Use `PanelMap` to compute the exact
three capacities. `PackedBuffers::bind` splits one allocation in
values, scales, selectors order.

Only the left matrix may be sparse. `require_sparse` rejects any
quartet that cannot be represented without dropping a nonzero lane.
`prune` retains the largest two encoded magnitudes in each quartet,
breaking ties by increasing K. TF32 has one 32-bit gather slot for
each pair and retains the larger magnitude of each pair. The
`Pruning` metrics describe changes to the already quantized input.
The retained-nonzero count applies only to sparse operands. Dense
metrics are zero. The `aigpu_prepare_panel` kernel assigns entire
eight-line groups to workers. If requesting metrics, pass one
`Pruning` entry per worker and call `summarize` on the readback only
after collecting successful completion reports.

### Launching and reducing

`aigpu_gemm` takes a [Gemm](../../sw/libs/aigpu_blas/wmma.hpp)
descriptor. Use a one-dimensional launch of eight threads per block.
Each block computes whole output tiles and advances by the grid
size. A row grouping height greater than one cycles through adjacent
tile rows at the same column. Both GEMV orientations use the same
entry with one logical row or column. Results use an ordinary
row-major pitch in elements. Internal tile padding is never written
to the destination.

For floating-point output the epilogue applies

```text
activation((accumulator × tensor_scale) × alpha + beta × residual + column_bias)
```

Omit the residual exactly when beta is zero. Bias is optional.
Activations are identity, ReLU and bounded clamp. Nonfinite
epilogue values and arithmetic overflow fail the worker report.
Results must be disjoint from all input and report regions.

[Plan](../../sw/libs/aigpu_blas/plan.hpp) builds one immutable table
for mixed shapes, formats and schedules. Use `build` for individual
groups or `batches` for strided buffers. Strides are in bytes. A
read-only stride of zero broadcasts that input. A batch's backing
buffers span every member. The plan extracts exact per-member
ranges. A sorted interval check rejects any overlap involving a
writable region across the entire table.

| Schedule | First pass | Second pass |
| --- | --- | --- |
| Direct | One task per tile | None |
| Split-K | Split each tile into the requested number of nearly equal K intervals | Reduce each tile |
| Stream-K | Split the flattened sequence of tile K steps into nearly equal tasks and write whole tiles directly | Reduce only tiles crossed by task boundaries |

Split tiles write raw 8 × 8 accumulator arrays. Reduction follows
increasing K and applies the epilogue once. Floating-point rounding
can change when the partition changes. Stream-K reserves scratch for
at most two edges per partition or a tile plus partition index,
whichever is smaller. Some reserved slots and reduction indices can
be unused. These slots are never read. `choose` compares a bounded
set of schedules using maximum K work per wave, a caller-provided
reduction cost and a workspace limit. The estimate is structural
and makes no throughput claim.

For manual launches, obtain `resources(max_blocks)`, allocate the
table, scratch and reports, and use `bind` to get both descriptors.
Upload the plan table unchanged. Keep it immutable across both
passes. The device checks the active record and its neighboring
offsets. Cross-group alias analysis is performed by the host plan.
Run `aigpu_grouped_gemm` with the multiply descriptor, collect all
reports, and run it again with the reduce descriptor only if needed
and the first pass succeeded. Clear reports before **each** pass.
Discard all destination and scratch data after any failure.
A new plan is required if any referenced allocation moves.

### Vortex2 host bridge

[resident.hpp](../../sw/libs/aigpu_blas/resident.hpp) borrows a device,
queue and module from the caller. Use a matching module with the
conversion, repacking and grouped entries. The caller retains all
three handles through the lifetime of the objects. Calls are
synchronous, await the submitted events and validate every worker
report. `Outcome` preserves runtime errors separately from kernel
status and identifies the failed stage. A group or worker index of
`UINT32_MAX` means no such index was available.

- `Resident::upload` transfers a previously packed host panel.
  `Resident::repack` uses existing device planes.
  `Resident::quantize` uploads logical host FP32 elements and runs
  both conversion and panel preparation on the device.
- `product` binds resident operands to an external device destination.
  Leave its tensor scale at one or pass the exact scale product.
  Use `Prepared::prepare` on a plan to upload and resolve once.
  `execute` can reuse the allocation and launch records while
  epilogue data change at the same addresses. Serialize calls and
  keep all operands and external allocations live.
- `project` accepts host result views for a collection of independent
  operations. Supply `integers` for signed INT8 or `values` for other
  formats. Host residuals and bias are staged before use. This allows
  a residual to alias its host output. Publication waits for success
  of the entire collection, including readback. A device failure
  leaves every host output unchanged.

The standalone tests build from the same configured tile directory.

```sh
make -j1 -C tests/libs/aigpu_gemm gemm-host
make -j1 -C tests/libs/aigpu_gemm all
make -j1 -C tests/libs/aigpu_gemm run-simx
```

`gemm-host` runs the undefined-behavior-sanitized packing, work
partition and repack tests. `run-simx` runs a real RV64 kernel
module in the functional simulator. The checks use deliberately
small matrices and exact dyadic products, plus rejection and
publication cases. They do not establish general numerical
tolerances, performance, RTL parity or hardware qualification.

## Pitched tensors, mixed products and activation gradients

The scalar entry points use the same finite formats as the packed
quantizer. They issue ordinary RV64 arithmetic and optional warp
shuffles. A caller explicitly selects one of these entries or the
WMMA path above. Successful scalar FP6 execution establishes no
native FP6 tensor instruction support.

[Tensor](../../sw/libs/aigpu_quant/tensor.hpp) describes two independently
pitched planes. Pitches are bytes. A zero pitch at bind time selects
tight storage. Transposition changes the logical orientation and
retains all physical bytes. `lines_view` extracts a contiguous range of
whole lines. A writable view also permits reading. Use default-constructed
tensors for absent optional arguments. A reader checks each accessed
code and group scale, plus padding on reaching the last real lane.
Call `validate` to check an entire plane explicitly. Readers, writers,
epilogue evaluators and operand readers borrow their descriptors.

Each worker owns complete 32-lane segments of physical output lines,
including all their scale groups, final tails and padding bits. One
segment can represent two NVFP4 groups. Internal pitch padding is
never written. Source and destination regions must be disjoint.
`tensor::run_host` executes a checked operation on host-accessible
storage. A [Launch](../../sw/libs/aigpu_quant/tensor_store.hpp) sends
the same operation descriptor with device addresses, a one-dimensional
dispatch and optional per-worker metrics. Initialize the reports to
zero and use `collect` after completion. Conversion statistics cover
all written logical values across enabled outputs, including optional
saved products and derivatives. Sparse compression counts retained
slots, including explicitly selected zeros. Discard all destinations
after any failure. Incomplete, malformed or failing worker reports
never establish a usable result.

| Entry | Operation | Work ownership |
| --- | --- | --- |
| `aigpu_convert` | Row affine, column affine, reordering and requantization | Output chunks |
| `aigpu_compress` | Exact or magnitude-selected 2:4 compression | Compressed physical lines |
| `aigpu_expand` | Logical expansion with optional requantization | Output chunks |
| `aigpu_linear` | Mixed GEMM or GEMV, adapter update and activation | Output chunks |
| `aigpu_warp_vector` | Fused FP32 GEMV with a butterfly reduction | One vector element per cooperating warp at a time |
| `aigpu_pointwise` | Standalone epilogue | Output chunks |
| `aigpu_pointwise_backward` | Input, gate, residual and preactivation derivatives | Matching output chunks |
| `aigpu_affine_gradient` | Row or column bias and gain derivatives | Parameter chunks |

### Structured operands and arithmetic

[Structured operands](../../sw/libs/aigpu_blas/structured.hpp) pack
one four-bit membership mask per quartet, with the earlier quartet
in the low nibble. Two set bits select two stored values in increasing
physical lane order. Exact mode rejects any quartet with more than
two nonzero values. Magnitude selection breaks ties in favor of the
earlier lane. Optional per-line loss reports measure the discarded
nonzero values **before** conversion. Block scales are chosen over
the compressed values. This storage has different grouping and mask
ordering from a sparse WMMA panel. Both sides of a scalar product
can be sparse, including after transposition.

[Product](../../sw/libs/aigpu_blas/linear.hpp) accepts separate
formats, grouping policies and physical orientations for both inputs
and the output. The accumulator traverses logical depth in increasing
order. Choose FP32 fused multiply-add, compensated FP32 with product
and addition residuals, or FP64 with a final FP32 conversion. All
input formats, including integer codes, are decoded to FP32 first.
Use the signed INT8 interfaces when exact integer accumulation is
required. The warp variant requires a destination of physical width
one, one full warp per block, and fused FP32 arithmetic. Lanes visit
interleaved quartets and then exchange partial sums at decreasing
power-of-two distances. Its rounding order differs from serial GEMV.

### Layer derivatives

[Layer](../../sw/libs/aigpu_blas/layer.hpp) composes dense or structured
products with a low-rank update and [epilogue](../../sw/libs/aigpu_dnn/epilogue.hpp).
Use `main.adapter.down` as an unscaled writable FP32 intermediate for
the projection. Omit the factor and adapter for a plain linear layer.
The mathematical order is

```text
P = X W + adapter_weight × (X A) B
U = (alpha × P) × row_gain + row_bias
Z = U × column_gain + column_bias + beta × residual
Y = activation(Z) × gate
```

Absent gains and gates act as one. Absent biases act as zero. Supply a
residual exactly when beta is nonzero. Activate with identity, ReLU,
clamp, leaky ReLU, ELU, sigmoid, tanh, softplus, SiLU, GELU, tanh GELU,
hard swish, Mish or squared ReLU. The hard swish boundary derivatives
are zero at −3 and one at 3. ReLU and clamp use the zero derivative at
their boundaries. The nonpositive branches determine the leaky ReLU
and ELU derivatives at zero.

For backward execution, provide an unscaled FP32 saved P in the same
orientation as Y. Keep it, X, W, A, B, the projection and epilogue
inputs unchanged until all derivatives have completed. The upstream
gradient is with respect to Y before its final encoding. Derivatives
refer to the decoded logical matrix elements, including structural
zeros. The graph does not differentiate selection or rounding. Bias
and gain derivatives use FP64 summation of the appropriate partials.
`GradientPlan` computes dependencies and byte offsets for the requested
leaves. Shared intermediates use FP32 even if the leaves use a lower
precision. Supply a single allocation via `bind`, separate views via
`bind_slots`, or independent explicit tensors in `Gradients`.

### Resident execution

[Engine](../../sw/libs/aigpu_blas/engine.hpp) targets the same RV64
eight-thread tile context as the WMMA bridge. It owns the worker
report and statistics buffers and caches resolved module entries.
It borrows the device, queue and module. Include
[linear_runner.hpp](../../sw/libs/aigpu_blas/linear_runner.hpp) for the
typed operation bindings. Use one `DeviceRunner` for ordered steps in
a layer and check the returned status and native outcome. Preserve all
referenced device allocations until return. Use `DeviceGradients` to
allocate and reuse a gradient plan, run the reverse pass and publish
selected leaves. A failed run invalidates its prior ready state.

[Arena](../../sw/libs/aigpu_blas/arena.hpp) creates one device allocation
from a list of shapes. The shapes' indices select disjoint slots. Upload
validated host planes or use `encode` for explicit host quantization.
For conversion on the device use `device::convert` between slots.
`publish` validates disjoint host destinations, stages every device read
and checks every encoded lane before publishing FP32 matrices. The
caller supplies compatible contexts and real allocations, keeps device
data unchanged during publication and serializes access.

```sh
make -j1 -C tests/libs/aigpu_linear linear-host
make -j1 -C tests/libs/aigpu_linear all
make -j1 -C tests/libs/aigpu_linear run-simx
```

The host suite checks pitched conversions, all supported sparse
encodings, mixed products, numerical activation derivatives and complete
layer finite differences with and without an adapter. The RV64 suite
uses small fixtures, malformed metadata, both warp vector orientations,
a resident layer and multi-result publication. It establishes simulator
functionality for those cases only.

## Masked row operations

[Row descriptors](../../sw/libs/aigpu_dnn/rows.hpp) support a different
segment per sample and a packed bitmap per row. Bit zero selects the
earliest column of each byte. Clear any unused tail bits. The segment
intersects the bitmap. Omit both for a full row. Inactive coordinates
produce zero, including for log probabilities, so pass the mask to the
consumer too. Input tensors may use either physical orientation. Use
row-major outputs for the streaming operations. The same chunk alignment,
report handling and disjoint allocation rules described above apply.

[Reduce](../../sw/libs/aigpu_dnn/reduce.hpp) can retain FP64 moments,
a compensated sum and absolute sum, extrema and their first indices.
The scalar output selects sum, mean, either extremum, population or
sample variance, population standard deviation, L1 or L2 norm, RMS or
sum of squares. Empty selections return zero with sentinel extrema
indices. Sample variance requires two values. For parallel reduction
across a wide row, size scratch via `Partitions::bytes`, submit
`PartialRows`, then `CombineRows`. The merge checks the absolute
indices and coverage of each recorded partition. Never reuse a
partition array until the consumer completes.

### Layer and RMS normalization

[Normalize](../../sw/libs/aigpu_dnn/normalize.hpp) evaluates the
following equations for each active element.

```text
U = FP32(alpha × input + beta × residual + pre_bias)
X = (U − center) / sqrt(variance + epsilon)
Y = (gain × X + bias) × gate
```

Layer normalization uses the group mean and population variance. RMS
uses zero and the mean of the squares. Groups partition a row into
contiguous slices, with extra columns assigned to the first groups.
Only selected elements contribute. Supply a positive epsilon, residual
exactly when beta is nonzero, optional column vectors and an optional
elementwise gate. A unit-offset gain adds one to the supplied gain.
Use `pre_norm` to tap the residual stream U. Each output gets its own
encoding. Statistics are computed before those conversions.

The backward kernels require the same inputs, mask and parameters.
Keep them and any saved records immutable. State metadata validation
can detect configuration and order mismatches, but cannot prove that
the input contents are unchanged. `NormalizeBackward` uses the saved
records or recomputes the statistics. It can incorporate a derivative
from a separate consumer of U. The optional `d_sum` is the derivative
with respect to U including this contribution. Sum it across samples
to obtain the pre-bias gradient. `NormParameters` requires saved records
and reduces affine derivatives across samples. `WarpNormalize` targets
one group per row. It merges partial FP64 moments via warp shuffles
and distributes complete output chunks among the lanes.
`WarpNormalizeBackward` uses a saved record for each of those rows.
It merges the compensated sums of the weighted derivative and its
projection onto the normalized input. Each lane then writes complete
strips of every enabled derivative, including residual and gate.

### Distributions and cross entropy

[Softmax](../../sw/libs/aigpu_dnn/softmax.hpp) and
[CrossEntropy](../../sw/libs/aigpu_dnn/cross_entropy.hpp) share an
online exponential sum and score transformations.

```text
raw = input × scale × row_scale + column_bias + bias
score = cap × tanh(raw / cap)    when cap > 0
score = raw                      when cap = 0
```

Both scales must be positive. The backward operations use the original
scores, with optional saved FP64 distribution parameters for softmax.
Softmax derivatives include all scaling and the soft-cap derivative.
A requested bias derivative is an elementwise result. Reduce it over
samples for a column bias. Rounding and selection are held fixed.

For a selected row, let `a` be the first maximum score and let
`t = sum(exp(score[i] - score[a]), i != a)`. Store this tail separately
from the full mass `1 + t`. This preserves the log probability
`-log1p(t)` even when adding the unit term would round the mass to one.
For probability gradients, shift every incoming derivative by
`dy[a]` before the weighted reduction. For log probabilities, collect
the differences `dy[i] - dy[a] * exp(score[i] - score[a])`. For
nearly equal scores use `expm1` to preserve the difference from one.
At the maximum, the derivative with respect to the capped score is the
negative of this sum divided by `1 + t`. This prevents a large upstream
signal on one or more dominant classes from masking a small residual.
When large positive and negative upstream terms cancel, their common
shift can instead erase a small gradient. The kernels also keep a
compensated sum in the original basis and use the subtraction with
the smaller combined operand magnitudes for each output.

`SoftmaxRecord` occupies 48 bytes. A partial or merged `ScoreShard`
occupies 112 bytes. Use the same headers for host and RV64 builds,
query the current plan sizes and discard saved records across builds.

Use a uint32 label array with a configurable ignore value, or a dense
nonnegative target matrix. Dense masses must have positive row totals
and be zero outside the selection. They are normalized before label
smoothing. Smoothing assigns a uniform fraction over active classes.
Class weights multiply the resulting targets. The per-sample loss is
the sample weight times the sum of the weighted cross entropy and
`z_loss × log_partition²`. The gradient is for the sum of losses.
Ignored samples emit zeros. `ReduceLoss` aggregates the optional
`LossRecord` array. Its mean divides by the sum of nonignored sample
weights. Accuracy uses the number of nonignored samples, including
zero-weight ones, and the primary target is the first maximum mass.
`LossSummary::merge` combines microbatches. Use `MeanGradient` with the
same aggregate on each batch to scale the gradients. A zero denominator
produces zero mean and gradient.

[ScorePlan](../../sw/libs/aigpu_dnn/score_plan.hpp) can select independent
rows, one warp per row or a three-launch reduction across pieces of each
row. The automatic policy estimates parallelism from the supplied block,
lane, column and memory limits. It makes no measured speed prediction.
Warp execution supports both directions. For backward with a saved
record the automatic policy selects independent rows. An explicit
`Topology::warp` uses the recorded maximum and scale in every lane.
Without a saved record, warp and split backward accumulate scores and
derivative terms together in one pass, then emit gradients in a second
pass. Split backward requires an absent saved state. Each merge adjusts
the derivative anchor and exponential weights to a common maximum.
Supply a disjoint workspace of at least `plan.bytes()`
and a fresh nonzero generation per split call. For other topologies
supply an absent buffer and generation zero. Worker order affects rounding.
All three steps must complete successfully. A shard's generation and
bounds are checked at merge and final application.

Include [runner.hpp](../../sw/libs/aigpu_dnn/runner.hpp) for typed
`Engine` bindings. [ScoreRunner](../../sw/libs/aigpu_dnn/score_runner.hpp)
retains device workspace and advances generations across synchronous calls.
Use the engine's block limit and the tile's actual warp width when planning.
The host path uses `tensor::run_host` for individual operations and
`ScorePlan::run_host` for a planned distribution.

```sh
make -j1 -C tests/libs/aigpu_dnn dnn-host
make -j1 -C tests/libs/aigpu_dnn all
make -j1 -C tests/libs/aigpu_dnn run-simx
```

The host suite includes finite differences for normalization, softmax
and both label forms, packed tails and negative state checks. The RV64
suite exercises the reduction, classification, normalization and warp
entries on small fixtures including a split forward and backward.
For example, a two-class fixture with scores `[0,-40]` and incoming
derivative `[1e20,0]` checks gradients near `[424.835,-424.835]`.
These checks cover execution and numerical agreement on their fixtures.

## Streaming attention

The [flash library](../../sw/libs/aigpu_flash/training.hpp) runs an
online attention reduction with no materialized score matrix. It uses
ordinary scalar instructions on the RV64 path. The reference tests
materialize the full probability matrix on the host. This path makes
no tensor-core, asynchronous copy or throughput claim.

### Inputs and visibility

[Geometry](../../sw/libs/aigpu_flash/geometry.hpp) flattens the leading
three dimensions of each operand into rows. Choose token-major
`[batch, token, head, channel]` or head-major
`[batch, head, token, channel]`. The query head count must be divisible
by the KV head count. Consecutive query heads share one KV head in
equal groups. Query and key channel widths agree. Value width is
independent. Encoded inputs can use either physical layout. The main
output and the query, key, value and bias gradients are row-major,
with independent pitches, formats and scale choices.

An optional `Sequence` per batch specifies leading query/key lengths
and absolute position origins. Padding and fully masked queries produce
zero outputs and zero upstream contributions. Empty rows have zero
normalizer count. [Mask](../../sw/libs/aigpu_flash/mask.hpp)
intersects the following constraints.

* Left and right position distances are inclusive. A causal window
  has right distance zero. A sink prefix bypasses only the left bound.
* A block-CSR list selects logical key blocks. Block coordinates refer
  to local token ordinals within a batch. Each list must be sorted
  without duplicates. Empty lists prohibit every key. Omitting the
  entire block pattern permits all blocks.
* Optional per-query segments and little-endian bitmaps further
  restrict the visible logical keys.

[Pattern](../../sw/libs/aigpu_flash/pattern.hpp) builds canonical CSR
arrays from a union of runs or compresses a host mask, window and
batch. Compression drops only blocks that every member of the sharing
group excludes. Keep the original lengths, window and token mask.
Offsets index query-block rows within a batch/head sharing group.
`PatternLimits` bounds encoded bytes, temporary payload and work.
`bind` accepts addresses of separately uploaded metadata.

[Rotary](../../sw/libs/aigpu_flash/rotary.hpp) applies a shared
position table to Q and K. Select a contiguous even-sized range of
features with interleaved or split-half pairs. `BuildRotary` fills a
window of absolute positions from explicit inverse frequencies or
from a geometric spectrum. Optional stretching interpolates linearly
in wavelength between the two cutoffs. `Rotate` also exposes the
standalone transform and its transpose. Table amplitudes need not be
unit length. The table must cover every active query and key position.

For rotated Q and K, the computation at each visible key is

```text
raw = dot(Q, K) × scale × head_scale + slope × (key_position − query_position) + bias
score = cap × tanh(raw / cap)       when cap > 0
score = raw                          when cap = 0
P = softmax(score)
Y = sum(P × keep × dropout_multiplier × V)
```

The head multipliers and global scale must be positive. Additive bias
has one row per query, one row per query head or a single shared row.
Slopes, head multipliers and bias are optional. Dropout uses an explicit
caller-owned keep domain and a multiplier of at least one. Dropped
keys still participate in normalization. Reuse identical decisions
throughout differentiation.

### Execution and scratch

Use `forward(runner, Attention{dense, output, state})` for one direct
operation. The optional state holds one `Record` per query row.
`Inspect` exports log partition, entropy, peak score or peak probability.
Empty rows export zero for each statistic. Each task streams the keys
for one strip of up to 32 output channels, rescaling compensated FP64
numerators at each new maximum. The first strip publishes the tape.
The mass of all keys except a single peak is stored separately, allowing
small entropy and winning-score derivatives to survive rounding near
probability one.

Supply a `Partitions` pointer to split each row over contiguous key
ranges. The first launch writes separate partial records and FP64
numerators. The second combines them at a common maximum and encodes
the final output. Rounding can differ from direct execution. For
query row count R, value width D and partition count P, the split
workspace needs `R × P × (sizeof(Record) + D × sizeof(double))` bytes.
No state or scratch is required for direct inference.

[Plan::choose](../../sw/libs/aigpu_flash/plan.hpp) validates explicit
direct or split requests and supports an automatic policy with
worker, partition and byte limits. Automatic selection considers direct
execution and at most one wave of split tasks. It ranks estimated
feature visits for a dense mask. The score excludes launch overhead
and has no time units. The byte limit includes any training tape.
A direct plan reports one part and zero workspace parts.
`HostStorage::allocate` owns typed objects for a plan. On device use
[Workspace::allocate](../../sw/libs/aigpu_flash/runner.hpp) with its
geometry, training flags and `workspace_parts()` when space is needed.

### Differentiation

`Training::record` saves descriptors and a tape only after a successful
forward pass. `backward` accepts dY, optional derivatives of the log
partition and entropy, and a nonempty subset of the six `Leaves`.
The first step recomputes scores and caches one correction per query.
A query-owned reduction accumulates dQ. A KV-owned reduction sums
all contributing queries and grouped heads for dK and dV without
atomic writes. Rotary pullbacks apply the table transpose. The bias
gradient sums its broadcast axes. The optional parameter reduction
emits a two-column tensor per head for head scale and slope, and a
single two-column row for global scale and cap. Absent parameters
give zero derivatives. Gradients refer to decoded values before
output quantization.

Choose a fresh nonzero generation for a new set of operands or
controls. Keep all referenced buffers immutable and alive for the
lifetime of the tape. Pass numbers distinguish repeated backward
calls. State checks detect missing or misplaced records and selected
inconsistencies with recomputed scores. They cannot detect arbitrary
changes to borrowed memory. Reset the session before replacing its
storage. Check the returned `Report` before consuming any output.
Failure may leave partially written results.

### Running attention tests

```sh
make -j1 -C tests/libs/aigpu_flash flash-host
make -j1 -C tests/libs/aigpu_flash all
make -j1 -C tests/libs/aigpu_flash run-simx
```

The host cases include mixed formats, multiple channel strips, shared
heads, empty rows, synthesis of block patterns, arbitrary position
origins, finite differences for every gradient family and invalid
metadata. The RV64 suite executes all twelve entry points on small
fixtures with direct and split forwards and compares backward outputs
to independent finite differences.

## Paged attention and cache updates

The [paged kernels](../../sw/libs/aigpu_flash/paged/read.hpp) operate
on physical KV tensors. Queries, output, masks, positional transforms
and split reductions use the same logical geometry as dense attention.
The caller chooses the physical order independently of the logical order.
The source resolves each key through its page table before reading the
requested head. A direct or split forward does not need a dense copy of
the history. `Gather` can explicitly materialize logical K and V, including
zero padding, for inspection or a subsequent dense operation.

### Addressing and leases

A [Pool](../../sw/libs/aigpu_flash/paged/table.hpp) has P pages of S
tokens each and G KV heads. Cache tensors are row major, with P×S×G
rows and independent feature widths, pitches, formats and scales.
Token-major storage uses row `(page × S + inner) × G + head`.
Head-major uses `(page × G + head) × S + inner`. For logical token i,
divide `first_offset + i` by S. The quotient selects an entry of the
sequence's table row and the remainder gives `inner`. A nonempty row
needs `ceil((first_offset + keys) / S)` entries. Empty slots have zero
offset. Unused entries are entirely zero.

Each live entry carries the generation of its page, and a lease carries
that generation and a nonzero owner count. The `Validate` operation
checks the entire table, including masked positions and padding. It
accepts views covering a subset of live references. A complete
[Snapshot](../../sw/libs/aigpu_flash/paged/catalog.hpp) additionally
checks exact reference counts. Its occupancy report counts the union
of live physical token intervals, so cropped forks sharing only part
of a page receive the correct memory saving.

### Transactional session

Use [HostCache](../../sw/libs/aigpu_flash/paged/session.hpp) with
`Local{workers}` or [DeviceCache](../../sw/libs/aigpu_flash/paged/resident.hpp)
with `Resident{engine}`. The engine must collect per-worker metrics.
Serialize operations on a session and keep the engine and writable cache
tensors alive and exclusive to that session. Device descriptors belong
to the same address space as the engine. The session owns its metadata.
Borrowed descriptors expire on mutation.

1. Open a cache with the maximum logical geometry, physical pool and
   budgets for one table and one write schedule. One active and one
   prospective table can coexist. A prune can briefly need a third table.
   Budgets describe payloads and exclude allocator overhead and host
   accounting scratch.
2. Prepare one [Change](../../sw/libs/aigpu_flash/paged/changes.hpp) per
   destination slot. The default clears it. `fresh` inserts a new stream,
   `suffix` retains the end of an old one, and direct fields allow a
   cropped interval. Several slots may reference the same old slot.
   The first retained token keeps its absolute position.
3. Check `demand` for counts of new pages, shared pages, incoming tokens
   and copy operations. A page shortfall is reported before writes.
   Released old pages can be reused only after a successful commit.
4. Supply incoming KV in slot order, each token followed by all its
   heads. Use an absent pair if there are no new tokens. `stage` executes
   the writes and exposes a preview. The default policy shares read-only
   pages and copies a partial tail before extending it. `Retention::compact`
   moves every retained token to a fresh zero-offset range. Copies preserve
   packed bytes and scale codes. New tokens are encoded in the cache's
   representation.
5. Read the preview for speculative attention, or `prune` to a shared
   subset of it. Decide with `commit(epoch)` or `cancel(epoch)`. Each
   successful proposal has its own epoch, including proposals later
   canceled. `update` performs stage and commit in one call.

A rejected operation can leave writes in unallocated storage. It never
publishes that storage as an active sequence. Callers requiring erased
memory must explicitly clear the underlying allocation before reuse
outside this session. The stored generation is checked on lookup. It
cannot extend the lifetime of a borrowed descriptor or detect external
overwrites of the storage.

### Packed projections

[PrefixPlan](../../sw/libs/aigpu_flash/paged/projection.hpp) owns lengths
and a token prefix scan for a captured batch or pending cache edit.
`self_attention` requires one query per appended key at matching positions.
`appended` describes the incoming KV stream for an independent update.
`DevicePrefix::upload` mirrors the scan for device launches.

`Projection` splits a fused token matrix with contiguous Q, K and V
channel groups. It pads queries in logical grid order and writes compact
incoming K and V. The KV-only form omits Q. `Repack` also converts among
compact head rows, padded head rows and packed token matrices. It can
read a channel interval of a wider matrix, including a range that cuts
through an encoded block. Empty slots consume no packed rows. Skip a
transfer when the entire batch has no active tokens.

### C17 and Python interoperability

[The C API](../../sw/libs/aigpu_flash/native.h) accepts contiguous FP32
arrays, a single sequence, grouped heads and an optional immutable page
map. It uses a causal mask, the last T query positions of L keys, a
positive score multiplier, optional local window and optional soft cap.
A positive window includes the current key. Choose one partition for
direct execution or up to L partitions for a split. All physical storage
passed through this interface must contain finite values, including
unused pages. Use `aigpu_flash_requirements` before allocation. Its
device total excludes the module, queue, worker state and runtime overhead.

Open one live handle using a trusted matching RV64 module. Each call to
`aigpu_flash_run` stages inputs and reads back the checked output only on
success. A nonzero return code leaves the output untouched. Inspect
`aigpu_flash_error()` on the calling thread before another call.
Close the handle before unloading the library. Python callers use
`ctypes.CDLL(path, mode=ctypes.RTLD_GLOBAL)` so the dynamically loaded
driver can resolve the runtime's symbols.

### Exercising the page paths

From a configured RV64 build with the Vortex2 runtime and kernel library
available, run

```sh
make -j1 -C tests/libs/aigpu_paged paged-host
make -j1 -C tests/libs/aigpu_paged all
make -j1 -C tests/libs/aigpu_paged run-simx
make -j1 -C tests/libs/aigpu_paged python-simx
```

`native` builds the shared library and matching kernel module. The host
suite checks C17 layout and sizing, ragged conversion, independent dense
attention, malformed page maps and schedules, randomized cache edits,
rollback and low-bit packing. The SimX suite executes all six paged
entry points plus the shared split reduction. The Python suite exercises
the C interface on actual RV64 launches. These are small correctness
tests and provide no throughput or large-model capacity measurement.

## Multi-head latent attention

[The latent kernels](../../sw/libs/aigpu_flash/latent/contract.hpp)
consume one normalized latent vector L of rank R and one positional
key P of width Dr per token. Every projection group shares those vectors.
The external geometry has H query heads, G groups, query width Dc + Dr,
and value width Dv. G divides H. The projection has shape
`[G × (Dc + Dv), R]` with a Dc-row key matrix Wk followed by a Dv-row
value matrix Wv in every group. It matches the row order of a grouped
`kv_b_proj`. Latent normalization is upstream of this interface.

The cache is either dense with one row per logical token, or paged with
one physical head per token. For a transactional pool use
`Contract::storage()` as its geometry and place L in the key tensor and
P in the value tensor. Use the original expanded geometry for scoring
rules. Rotary transforms, if enabled, must lie entirely within the
positional suffix. Already rotated inputs omit the transform.

### Choosing a basis

[Inference](../../sw/libs/aigpu_flash/latent/inference.hpp) uses the
absorbed form. For each query `[Qc | Qp]` it computes

```text
A = [transpose(Wk) × Qc | Qp]
score(j) = dot(A, [L(j) | P(j)])
Hlatent = sum(probability(j) × keep(j) × multiplier × L(j))
Y = Wv × Hlatent
```

The score expression precedes the normal attention scaling, bias,
mask and soft cap. The inner attention geometry uses one KV head,
width R + Dr and value width R. Inference reads the disjoint L and P
vectors directly, without storing their concatenation or expanding
history per head. `Expanded` instead materializes
`K = [Wk × L | P]` and `V = Wv × L` for the logical history, then runs
standard grouped attention. Floating-point rounding can differ between
the two forms.

[Plan::choose](../../sw/libs/aigpu_flash/latent/plan.hpp) accepts a
contract, attention budget, mode and intermediate encodings. The automatic
mode compares the estimated work of both inference paths within the same
workspace limit. Its estimate assumes a dense mask, includes projection
work and excludes launch latency and memory locality. The selected basis
determines the layout of the split workspace. Request a specific mode or
split count when deterministic placement is important.

`HostMemory` and `DeviceMemory` bind tensors and normalization storage
for the chosen plan. The byte count includes projected intermediates,
any split scratch, and any training and backward storage. It excludes
inputs, final outputs, runtime resources, persistent weights and the
optional reverse page index. Keep the owner alive until the last use of
its borrowed views. To run absorbed inference on a configured runner,
use the following call after allocating an absorbed plan.

```cpp
auto views = memory.views();
auto operation = views.absorbed(input, destination);
auto result = operation.run(runner, memory.split());
```

Check `result.success()` before using the output. Failed operations
can leave partially written intermediate and destination tensors.

### Compact training and shared pages

[Training::record](../../sw/libs/aigpu_flash/latent/training.hpp)
materializes a logical single-head tape with K = [L | P] and V = L.
The pullback reuses dense grouped attention with rank-width upstream
gradients. Its query and parameter projections use the original groups.
For each logical token, dL sums the first R components of dK and all of
dV. The positional derivative uses the suffix of dK. Select any nonempty
subset of query, projection, cache pair, bias, head or global gradients.
The upstream can also supply derivatives of the log partition and entropy.

Paged cache gradients use a [reverse index](../../sw/libs/aigpu_flash/latent/reverse_index.hpp)
with one compressed sparse row per physical page. Each link names a
sequence and logical block. Build one using `ReversePlan::build` on
the host storage batch and page table. Upload with `DeviceReverse`
for a device run. The kernel verifies both directions of the mapping
and its epoch before accepting a result. Each physical gradient cell
has one writer. Its reduction includes all matching logical references,
including partial first pages, cropped forks and repeated pages. Unused
physical cells get zero. The index costs four bytes per offset, including
the trailing offset, and eight bytes per logical page reference.

One successful record can feed several backward passes. Keep every input,
table, mask, recorded intermediate and normalization record unchanged
throughout those passes. Use FP32 intermediates for gradient comparison.
Lower precision intermediates differentiate the decoded quantities and
treat encoding as an identity for gradient propagation. Reverse scratch
in the planner always uses FP32.

### Folding linear weights

[Fold](../../sw/libs/aigpu_flash/latent/fold.hpp) accepts the query
up-projection, grouped KV projection and output projection in checkpoint
order. It precomputes the products of Wk transposed with the corresponding
query content rows, and of each output head block with Wv. The positional
query rows pass through unchanged. This transformation requires linear
maps with no intervening nonlinearity or bias. Supply normalized adapter
states when using a low-rank query projection.

`FoldedInference` consumes token matrices in batch-major time order and
produces a model-width token matrix. Either logical order is supported
for the intermediate attention heads. Rebuild folded parameters whenever
the original projections change. Folding may increase parameter size or
the number of operations. `FoldCost::describe` reports storage and the
multiply-add counts for a single-use conversion and per-token projections.
`FoldedMap` exposes both transpose paths. `FoldedGradient` computes
parameter contributions across active tokens and `UnfoldGradient`
transfers them to the three original matrices, summing shared groups.

### Native MLA interface and tests

The [MLA C17 extension](../../sw/libs/aigpu_flash/latent/native.h) shares
the open handle and status functions of the regular attention interface.
The `aigpu_latent` build enables the extension and includes both families
of RV64 entries. Use its shared library and matching module together.
`aigpu_mla_requirements` gives host element counts and device bytes.
`aigpu_mla_run` takes FP32 Q, normalized L, P, grouped projection,
an optional page map and Y. Q and P have already been rotated. The
causal alignment, page-offset convention and output publication contract
are the same as for `aigpu_flash_run`. Grouped projections can use G = H
for independent matrices or G less than H for weight sharing.

```sh
make -j1 -C tests/libs/aigpu_latent latent-host
make -j1 -C tests/libs/aigpu_latent all
make -j1 -C tests/libs/aigpu_latent run-simx
make -j1 -C tests/libs/aigpu_latent python-simx
```

The tests compare against explicit expansion, finite differences of the
original projections, physical page alias reductions, malformed reverse
indices and exact scratch budgets. The Python test calls compressed and
expanded attention on the same native session. Simulation exercises
small fixtures and makes no large-model performance claim.

## Grouped mixture-of-experts routing

The [router](../../sw/libs/aigpu_moe/routing.hpp) takes a matrix of
token logits, an optional enabled mask and an optional vector of expert
ranking biases. It builds a bidirectional map between original tokens
and aligned rows grouped by expert. The same code runs in explicit
host mode or as a sequence of RV64 launches on a Vortex2 device.

### Selection and capacity

For T tokens, E experts and K requested experts per token, provide a
[T, E] logit tensor. An absent mask enables every token. Otherwise
supply one byte per row, 0 or 1. Disabled tokens do not participate
in ranking, capacity or the router losses. Use any supported input
format, including block-scaled tensors.

[Spec](../../sw/libs/aigpu_moe/policy.hpp) selects softmax or sigmoid
scores. The softmax subtracts the row maximum. The sigmoid uses an
exponential of the negative absolute value. Ranking and normalization
use double precision and the final mixing weights use FP32. Exact
ties favor smaller indices.

- With `Grouping::maximum`, the largest score determines the priority
  of each contiguous group. Set both group counts to one for global
  greedy selection.
- With `Grouping::corrected_pair`, supply [1, E] biases. The group
  priority sums its two strongest bias-corrected sigmoid scores. The
  final top K uses the corrected ranking within the winning groups.
  Mixing uses the original scores.
- A nonzero capacity limits each expert independently. To derive an
  integer capacity from a rational factor, use `capacity_factor` with
  a minimum and a numerator and denominator. It uses the declared
  token count, including any disabled rows.
- `Priority::token` admits earlier tokens first. `Priority::probability`
  selects the strongest original scores. `Priority::choice` gives first
  choices precedence over second choices and so on. Token index breaks
  admission ties. A selected zero score still reserves a slot.

The accepted coefficient is the original score times the common scale,
divided by the chosen normalization mass. `Normalize::off` uses one,
`selected` uses all K selected scores and `accepted` uses only the scores
remaining after capacity enforcement. Disabled and completely dropped
tokens yield zero expert contribution. A required zero mass causes a
failed operation, including a sigmoid row with every score rounded to
zero.

### Planning and execution

The [plan](../../sw/libs/aigpu_moe/storage.hpp) computes three disjoint
sections. The first stores the compact map and aggregate statistics.
The next retains dense bids, per-token state and expert loads for
training. The last holds temporary heaps and admission lists. All three
are needed during construction. The map can be copied independently
into an eight-byte-aligned buffer for inference.

Rows are aligned by expert. Let A be the alignment, C the per-expert
capacity or T for unlimited capacity, and F = min(E, T × K).
The configured packed row bound is A times the smaller of the
following tile counts.

- E × ceil(C / A)
- F + floor((T × K − F) / A)

The first tile of a new expert needs only one row. Each additional
tile requires another A assignments to that expert. The bound allows
a fixed output allocation before any device counts are available.
Each `Range` stores the first row, accepted count and padded stride.
Every position beyond the actual admitted ranges is initialized as
padding. `none` marks inactive IDs and missing rows.

For a host run, after preparing a valid `Spec` and `Inputs`, check
every status before using the produced views.

```cpp
namespace m = aigpu::moe;
m::Plan plan;
m::HostStorage owner;
m::Host runner{16};
auto status = m::Plan::build(spec, budget, plan);
if (status == aigpu::kernels::Status::ok) {
  status = owner.allocate(plan);
}
if (status == aigpu::kernels::Status::ok) {
  auto route = m::Routing{inputs, owner.workspace()};
  auto report = route.run(runner, true);
  status = report.status;
}
```

The final boolean enables an additional structural audit of both
directions, all intervals and global counts. Normal routing needs five
steps. A per-token heap selects groups and experts. An expert-owned
admission pass orders requests. A prefix pass builds aligned ranges.
A token pass assigns rows and coefficients. Finally a row-owned gather
builds the inverse map. No phase scatters stores through user-supplied
indices.

For device execution, construct `Device` with a metrics-enabled
`blas::device::Engine` and allocate
[DeviceStorage](../../sw/libs/aigpu_moe/device_storage.hpp) with the
plan, optional sequence count and byte budget. Supply device-resident
inputs. `download` copies and verifies a compact map. `DeviceMap::upload`
checks the host map and allocates only its compact prefix. The tables
are borrowed views. Keep the owning allocations alive and unchanged
through the last dependent operation. Advance the nonzero epoch on
reuse. The epoch is a caller-controlled identity check. It does not
detect arbitrary changes to inputs. Discard all incomplete outputs
on failure.

### Permutations and training

[Scatter and Combine](../../sw/libs/aigpu_moe/transfer.hpp) accept
different source and destination encodings and optional residuals.
Scatter with identity weighting gathers [T, H] rows into the grouped
matrix and clears padding. Combine with route weighting sums the
grouped expert outputs per token. It may add a residual, including a
separately computed shared-expert output. The two adjoints use weighted
scatter and unweighted combine. Scatter also clears padding when a
residual is present.

`WeightGradient` reduces each accepted expert output against the
corresponding upstream vector. The resulting [T, K] tensor drives
[RouterGradient](../../sw/libs/aigpu_moe/gradient.hpp) to produce
a row-major [T, E] logit gradient. Top-k, group membership and
capacity decisions remain fixed. The gradient includes the effect of
dropped scores on a pre-drop denominator. A centered reduction retains
small softmax tail terms when the largest probability rounds to one.
Encoding is treated as an identity in the derivative.

For N active tokens, let p be the full row distribution before routing,
normalizing independent sigmoid scores by their sum. Let r be the expert
request counts before capacity. The balance objective is the following
scalar.

```text
E × sum_e(r[e] × sum_t(p[t,e])) / (K × N²)
```

The z loss is the active-token mean squared log-sum-exp of the logits.
The summary also reports mean entropy, load imbalance and drop fraction.
Nonnegative balance and z multipliers add their gradients to the logit
pullback. An auxiliary-only call may omit the incoming [T, K] tensor.

For [sequence objectives](../../sw/libs/aigpu_moe/sequence_loss.hpp),
provide an ordered array of sequence boundaries starting at zero and
ending at T, and optional nonnegative FP32 sequence weights. Run
`Measure` then `SequenceReduce` on a `Local` allocation. Each sequence
uses its own active population and request frequencies. Empty sequences
and zero weights are excluded from the weighted mean. Supply the same
local records to `RouterGradient` for the corresponding pullback. The
capacity limit still applies across the whole batch.

[Feedback](../../sw/libs/aigpu_moe/feedback.hpp) updates ranking biases
for the next batch using the signed or proportional deviation of
pre-drop demand from uniform load. Optional momentum, a relative dead
band and a magnitude limit control the response. An inactive batch
leaves the supplied bias and history unchanged. This update is separate
from differentiating the mixing weights.

### Routing tests

```sh
make -j1 -C tests/libs/aigpu_moe moe-host
make -j1 -C tests/libs/aigpu_moe all
make -j1 -C tests/libs/aigpu_moe run-simx
```

The host suite uses independent sorted routes, padded and quantized
permutations, adjoint identities, finite differences, malformed maps and
exact storage limits. The device suite exercises all thirteen routing,
transfer and training entries on small inputs, including compact map
round trips and a deliberately stale epoch. These are single-device
functional checks. They do not measure distributed expert throughput.

## Gated experts

[Expert layers](../../sw/libs/aigpu_moe/experts/forward.hpp) consume a
checked routing map. This lets one router serve different expert
weights without reranking tokens. In the following shapes T denotes
tokens, E experts, K requested routes per token and R the packed row
bound from the map. H, F and O denote input, hidden and output widths.

| Operand | Logical shape | Storage |
| --- | --- | --- |
| Token features | T × H | Or R × H with `Source::packed` |
| Gate and up projections | E × F × H | Two matrices with E × F rows and H columns |
| Down projection | E × O × F | One matrix with E × O rows and F columns |
| Projection biases | E × F, E × F, E × O | Each optional in C++ |
| Gated activations | R × F | Zeroes on unassigned and padding rows |
| Packed expert outputs | R × O | Optional conversion point |
| Output and optional residual | T × O | One sum per token and output channel |

`Expand` uses the inverse map to find the token and expert. It reads
each input feature once per hidden channel and performs two FP32
multiply-adds. The bias initializes each dot product. The default
activation is SiLU. Set a positive clip magnitude for symmetric
clamping of both preactivations. The product is the activation of
the first branch multiplied by the second branch. Training retains the
unclipped preactivations.

`Down` multiplies by the output projection. In fused mode the token
owner evaluates just the accepted projections. It combines them with
the map weights using compensated FP64 sums, applies alpha, adds the
optional residual times beta and converts to the requested encoding.
Packed mode materializes the expert results first, then runs
`Combine`. These two modes agree with FP32 intermediate results. A
lower precision packed encoding intentionally rounds an additional time.
Different matrices may use different formats and physical pitches.
The three hidden outputs, when recorded together, share one layout.

### Workspace and execution

[Plan](../../sw/libs/aigpu_moe/experts/workspace.hpp) computes the
activation storage before any launch. Its byte budget excludes routing,
external features, weights, requested output tensors and persistent
engine state. `Mode::fused` reserves the gated product. `Mode::packed`
adds the projected rows. `Mode::training` adds both raw preactivations,
the three packed FP32 projection adjoints and a T × K FP32 coefficient
gradient. Use `slot` for each region's offset and encoding and
`forward_bytes` for the forward prefix. Both `HostMemory` and
[DeviceMemory](../../sw/libs/aigpu_moe/experts/runner.hpp) expose
borrowed views into a single allocation.

```cpp
namespace e = aigpu::moe::experts;
using aigpu::kernels::Status;
e::Plan layout;
e::HostMemory storage;
auto status = e::Plan::build(map.spec, geometry, e::Mode::training, {}, budget, layout);
if (status == Status::ok) {
  status = storage.allocate(layout);
}
if (status == Status::ok) {
  aigpu::moe::Host runner{8};
  auto memory = storage.views();
  e::Network network{map, geometry, parameters, input};
  e::Forward layer{network, {output, {}, 1, 0}, memory.forward};
  auto result = layer.run(runner);
  if (result.success()) {
    e::Backward pullback{layer, memory.reverse, upstream, gradients, {tape, {}, {}}};
    result = pullback.run(runner);
  }
  status = result.status;
}
```

The device path uses the same operation descriptors over native
addresses and an `aigpu::moe::Device` runner. Keep the map, inputs,
parameters, saved activations and any auxiliary routing tables
unchanged through the last backward operation. A failed multi-launch
C++ operation reports its step and leaves incomplete destinations
unsuitable for reuse as results.

### Training

[Backward](../../sw/libs/aigpu_moe/experts/backward.hpp) supports
independent requests for input, logits, residual and projection
gradients. Each projection request includes its matrix and optionally
its bias. The program skips branches that do not contribute to the
requested leaves. It checks the complete training scratch layout even
for a partial request.

1. The coefficient gradient contracts the saved expert results with
   the token adjoint, including alpha. The router pullback accepts the
   same global or per-sequence penalties as standalone routing.
2. Weighted scatter forms the packed projection adjoints. A transposed
   down projection feeds both activation derivatives. The clipping
   subgradient is zero on either boundary.
3. The input pullback sums both transposed expansion projections across
   accepted experts, or preserves separate rows for packed inputs.
   The route weight has already been applied. When `tied` is set, an
   identical residual and token input view yields one combined adjoint.
4. Matrix gradients reduce outer products over each expert's admitted
   rows. Empty experts receive zeros. Bias gradients reduce incoming
   values over the same rows.

Assignments and clipping decisions remain fixed during differentiation.
Conversion boundaries use straight-through gradients evaluated on
the saved tensors. A quantized record can therefore differ from a
higher precision derivative.

### Combined C17 module

The opt-in [expert ABI](../../sw/libs/aigpu_moe/experts/native.h)
shares a handle, queue, error diagnostics and module with paged and
latent attention. Build from a configured tree.

```sh
make -j1 -C tests/libs/aigpu_experts native
make -j1 -C tests/libs/aigpu_experts experts-host
make -j1 -C tests/libs/aigpu_experts all
make -j1 -C tests/libs/aigpu_experts run-simx
make -j1 -C tests/libs/aigpu_experts python-simx
```

The `native` target produces `libaigpu_flash_native.so` and
`kernel.vxbin` in that build directory. Call `aigpu_moe_requirements`
before allocating host arrays. Counts are elements except for fields
ending in `_bytes`. The mask uses one byte per token. Device byte totals
cover per-request arrays, routing and temporary records. They exclude
allocation overhead and the persistent engine, module and queue.

All external matrices are contiguous FP32 in C order. Initialize all
values to finite numbers, including unused expert weights.
`aigpu_moe_host` selects CPU execution explicitly. `aigpu_moe_run`
requires the open native attention session. Supply router logits,
optional ranking correction for corrected-pair groups, token features
and projection weights. Flags enable all three biases, a unit residual
and a binary activity mask. Optional readbacks provide requested expert
IDs, mixing weights and admitted counts. Disabled tokens use the
maximum uint32 ID. Dropped requests preserve the selected expert ID
with zero weight. Keep all writable arrays disjoint from one another
and from inputs. Failed calls leave their contents unchanged.

The host tests compare all supported quantized input formats to a
scalar implementation, check intermediate encoding boundaries and
differentiate a separate FP64 objective by central differences. The
device test compares five expert entries plus routing, transfer,
router-gradient and residual kernels against that objective. A Python
ctypes test alternates grouped experts with attention in one live
session. These are functional RV64 scalar kernels. No timing or
tensor-core utilization claim follows from these checks.

### Selecting expert gradients from C17

The [training interface](../../sw/libs/aigpu_moe/training/native.h)
extends the same library and module. `aigpu_moe_train_requirements`
reports the forward storage with a training tape, the additional
gradient arena and their combined device byte count. Leave room for
the runtime and allocation overhead. Each call recomputes the forward
pass and returns its outputs together with the selected gradients.

Set `leaves` to a bitwise union of the requested derivative flags.
Supply a finite FP32 upstream matrix with the same shape as the output.
Use the same dimensions for each selected gradient as for its forward
operand. Initialize every other destination pointer to null. A bias
gradient also requires the associated weight gradient. The optional
load-balancing and router z-loss coefficients apply to the logit
derivative and use the batch-wide active-token mean. Ranking correction,
discrete choices and capacity decisions remain fixed.

For a residual tied to the token input, set `tied=1`, pass the identical
pointer in both forward slots and request only the combined input
gradient for those slots. An untied request can ask for either or both
gradients separately. All writes, including forward metadata, wait for
the last successful step. A late gradient overflow therefore leaves
every caller destination unchanged.

Use `aigpu_moe_train_host` for explicit host execution and
`aigpu_moe_train` for an existing device handle. The `experts-host`
and `python-simx` targets also exercise training. They compare the
pullback against central differences of a separate objective with
grouped routing, dropped requests, both auxiliary penalties and a
shared input and residual.

## Linear and row operators from C17

The [operator ABI](../../sw/libs/aigpu_blas/operators/native.h)
exposes matrix products, pointwise activations, layer and RMS
normalization, softmax and log-softmax. A combined module supplies
the paged, latent and expert entries along with the operators. Build
and test from a configured RV64 B2 tile directory.

```sh
make -j1 -C tests/libs/aigpu_operators native
make -j1 -C tests/libs/aigpu_operators operators-host
make -j1 -C tests/libs/aigpu_operators all
make -j1 -C tests/libs/aigpu_operators run-simx
make -j1 -C tests/libs/aigpu_operators python-simx
```

Open `kernel.vxbin` once through `aigpu_flash_open` from that
directory's `libaigpu_flash_native.so`. Pass the handle to
`aigpu_op_run`. The synchronous `aigpu_op_host` entry evaluates the
same typed sequence on host-accessible arrays with an explicit worker
count. The API uses finite FP32 arrays in contiguous C order. Internal
products use scalar code on RV64. The device path makes no tensor-core
performance claim.

### Shapes and memory

Zero-initialize the configuration and pointer structures. Set rows M,
output columns N and the desired operation. Choose `alpha=1` for an
unscaled input. Use `1u << AIGPU_ARG_*` to form the optional operand
mask and the independent derivative mask. The input X is implicit.
The linear operator also requires the weight and, for positive rank,
both adapter matrices. Keep mandatory bits out of the optional mask.

Call `aigpu_op_requirements` before allocating the arrays. The elements
table gives the count for each input and any selected derivative.
The result and, for differentiation, the upstream both have M × N
elements. Three byte counts sum to the per-call device budget.

| Field | Contents |
| --- | --- |
| `external_bytes` | All supplied input arrays and all output arrays in a single aligned arena |
| `temporary_bytes` | Additional arena space for internal projections, saved products and partial gradients |
| `record_bytes` | Saved statistics for normalization or softmax differentiation |

The computation also requires host staging for the result and each
requested derivative. Every output must be disjoint from the other
outputs and all inputs. Read operands can share their storage. These
rules apply to both execution paths. Individual arrays publish only
after all operations and all readbacks succeed.

### Operations

For linear maps, set depth K and supply X[M,K] and weight[N,K]. The
parameter order allows the projection to consume the transposed view
of a framework weight. Its gradient writes in the original weight order.
For rank R, supply down[R,K], up[N,R] and a nonzero adapter scale. The
low-rank update projects to R columns first, then adds the second product
to the main matrix result. The dot selector applies to all forward and
reverse matrix products. Its choices are FP32 fused multiply-add,
compensated FP32 and FP64 accumulation.

Pointwise takes an M × N input. Pointwise and linear share the same
postprocessing order. Apply alpha first, optional row gain and bias,
optional column gain and bias, scaled residual addition, activation
and finally the optional elementwise gate. The activation selector
supports all functions listed in the header. Parameter gradients
reduce over the opposite axis. A gain-only request uses private
storage for the bias reduction and leaves the bias pointer null.

Layer and RMS normalization use positive epsilon and a group count
from one through N. Group widths differ by at most one. The normalized
input is the sum of the scaled token matrix and an optional scaled
residual. Column gain and bias, then a gate, act on each normalized
value. The gain can be expressed relative to one. Group-specific
statistics are reused during the pullback.

Softmax and log-softmax operate over complete rows. Multiply by
positive alpha, add optional column and per-entry biases, then apply
an optional positive soft cap. The backward operation reconstructs
probabilities from the scores and row records. A column bias gradient
sums the score derivatives over all rows.

The C17 example test checks matrix and parameter gradients and a late
overflow. The Python test independently evaluates each operator,
perturbs individual operands to check selected gradients and compares
host and device calls. The C++ test verifies plan immutability after
a failed shape query, exact scratch choices and rejection before
launch when the device budget is short.

## Classification objectives and derivatives

The combined operator library also exposes
[`aigpu_dnn/objectives/native.h`](../../sw/libs/aigpu_dnn/objectives/native.h).
Use `aigpu_ce_requirements` to plan, `aigpu_ce_host` to evaluate on the host
and `aigpu_ce_run` to execute on the selected Vortex session. The two
execution paths accept the same contiguous FP32 arrays. The sizing query
includes the aligned tensor arena, unsigned labels if present, one
40-byte evidence record per sample and a final 96-byte reduction record.
The total covers per-call tensor and record storage. Device context,
kernel, dispatch metadata and host staging are separate.

```sh
make -C tests/libs/aigpu_operators objectives-host
make -C tests/libs/aigpu_operators native
cd tests/libs/aigpu_operators
VORTEX_DRIVER=simx LD_LIBRARY_PATH=../../../sw/runtime python3 -B \
  "$VORTEX_HOME/tests/libs/aigpu_objectives/test_native.py" \
  ./libaigpu_flash_native.so ./kernel.vxbin
```

Use a configured RV64 build tree and set `VORTEX_HOME` to the source
checkout. The combined `operators-host` and `python-simx` targets
include these tests.

Each row starts with the logits scaled by a positive scalar and optional
positive per-row multiplier. Add optional per-class and per-entry
biases, then apply optional tanh soft-capping. Supply either unsigned
class indices with a configured ignore value, or a matrix of
nonnegative target masses with positive total on every row. For a
signed index API, convert its chosen negative sentinel and the ignored
labels to the same unsigned value. Dense targets use `UINT32_MAX` in
the ignore field. All floating inputs must be finite, even on ignored
rows. Sample and class weights must be nonnegative.

For an active row with normalized target distribution `t`, smoothing
fraction `s`, class weights `w` and sample weight `a`, compute
`u_i = w_i ((1 - s) t_i + s / classes)`. Let `p` denote the softmax
and `z` the log-partition. The loss is
`a (-sum_i u_i log p_i + z_loss z²)`. An ignored row contributes zero
loss, probabilities, derivatives and sample weight. A zero-weight
active row still produces probabilities and participates in accuracy.

| Reduction | Returned loss | Upstream |
| --- | --- | --- |
| `ROWS` | One loss per sample | One value per sample |
| `SUM` | Sum of sample losses | Scalar |
| `MEAN` | Sum divided by active count | Scalar |
| `SAMPLE_MEAN` | Sum divided by active sample weight | Scalar |
| `LABEL_MEAN` | Sum divided by the sum of sample weight times original class weight | Scalar |

The last reduction requires integer labels. Its denominator uses the
original class before smoothing. An empty denominator produces a zero
scalar and zero gradients. Summary fields include the unnormalized
entropy and penalty totals, active and ignored counts, correct count,
sum of active sample weights, denominator and scalar objective. Ties
for the predicted class and largest dense target mass use the first
class. `ROWS` reports the sum in the summary objective field.

The row classifier retains the winning score separately from its
exponential tail. The reduction consumes FP64 evidence. The logit
pullback recomputes row distributions and applies upstream scaling
and the reduction denominator before narrowing the derivative. This
allows a sample weight times a class weight outside FP32 range to
cancel in a weighted mean. The optional dense-target pullback includes
the Jacobian of normalization. For class costs `c_i = -w_i log p_i`,
its local derivative is proportional to
`(1 - s) (c_i - sum_j t_j c_j) / sum_j mass_j`. Costs are centered
at the largest target mass before accumulation. The partition penalty
has zero derivative with respect to target masses.

The C++ operations also support encoded tensor views with row-major
destinations. For the C API, keep every unselected pointer null and all
output regions disjoint from one another and all inputs. The library
publishes losses, derivatives, probabilities and optional summary only
after every requested computation and readback succeeds. Host tests
cover noncontiguous views and assert that a late target-gradient
overflow leaves all destinations unchanged. The ctypes tests check
both derivative families against independently perturbed scalar
objectives and exercise tiny and large weighted means.

## Contiguous attention training through C17

Use [`aigpu_flash/attention/native.h`](../../sw/libs/aigpu_flash/attention/native.h)
for contiguous FP32 input and output arrays. `aigpu_attn_requirements` sizes the
tensor arena, packed metadata, optional forward and backward records, and
optional split workspace separately. The sum excludes device context, loaded
module, dispatch metadata and host staging. `aigpu_attn_host` runs an explicit
host computation. `aigpu_attn_run` uses the same handle as the other calls in
the combined library.

```sh
make -C tests/libs/aigpu_operators attention-host native
cd tests/libs/aigpu_operators
VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank LD_LIBRARY_PATH=../../../sw/runtime \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_attention/test_native.py" \
  ./libaigpu_flash_native.so ./kernel.vxbin
```

Run from a configured RV64 build tree with `VORTEX_HOME` pointing to the
source checkout. The combined `operators-host` and `python-simx` targets
also exercise this interface.

Choose head-major `[batch, head, token, feature]` or token-major
`[batch, token, head, feature]` order for all four arrays. Query heads
map in contiguous groups to KV heads. Key and query widths agree.
Output and value widths agree and may differ from query width.
A sequence record supplies valid prefix lengths and absolute origins
for one batch slot. The default uses full lengths and both origins zero.
For suffix queries set the query origin to key length minus query length
and leave the key origin zero. Set `right = 0` for causal attention and
`left = UINT32_MAX` for unbounded history. Empty or padded rows have
zero output, zero log-partition and zero entropy.

The bias, visibility and dropout controls have independent axis masks.
Preserve the selected axes of the query in physical order, then append
key position. For example, selecting only batch and query gives
`[batch, queries, keys]` in either order. With no selected axes a single
vector of length `keys` applies throughout. The bridge checks the binary
visibility and keep inputs, then packs each into one bit per query-key
pair with byte-aligned rows. The device footprint for either bitmap is
`query_rows * ceil(keys / 8)` even for a broadcast source. Keep operates
after softmax, with a supplied multiplier for the retained values.
Log-partition and entropy describe the distribution before dropout.

An optional block-CSR mask lists permitted key blocks per query block.
Each plane stores `ceil(queries / query_block)` rows. Batch-and-head
planes run in batch-major order. Use one global offset vector starting
at zero, terminating at `block_entries`, and sorted unique column
indices per row. For rotary position transforms provide cosine and
sine pairs covering every active absolute position. Pairs use adjacent
features or the corresponding features of two halves within the
selected subrange.

Request gradients by setting the leaf bits and supplying an output
adjoint. The call computes the forward pass, optionally with split
reduction, then consumes its own tape. Log-partition and entropy
adjoints are optional and require the matching statistics flag.
The bias adjoint reduces over the omitted axes. The C++ helper
`Scoring::bias_row` takes the geometry together with the query to
resolve these projections. Head gradients are pairs of scale
multiplier and relative-position slope. The shared pair contains
scale and cap gradients. Disabled optional parameters in a requested
pair receive zero. Leave omitted pointers null and keep all writes
disjoint from one another and all sources. The bridge publishes the
results together after all selected work succeeds.

The C++ tests invert all eight projections in both orders and exercise
mask tails at byte boundaries. The C17 tests cover all-hidden rows and
late overflow without output publication. The Python test independently
computes scores, statistics and finite differences and compares both an
inference case and a split training case on the requested device.

## Optimizer steps, clipping and loss scaling

The combined library exposes the
[optimizer C17 API](../../sw/libs/aigpu_dnn/optim/native.h).
Use `aigpu_opt_requirements` with the shape and group table for the
state mask and allocation sizes. `aigpu_opt_host` runs on the host.
`aigpu_opt_run` selects the existing live Vortex session. Both accept
contiguous FP32 arrays and update parameters and state in place.
The working copy is private. A failed call publishes no array writes
and leaves the summary intact. Serialize concurrent access to the
arrays, group descriptors and session.

```sh
make -C tests/libs/aigpu_operators optimizer-host native
cd tests/libs/aigpu_operators
VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank LD_LIBRARY_PATH=../../../sw/runtime \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_optimizer/test_native.py" \
  ./libaigpu_flash_native.so ./kernel.vxbin
```

Run these commands from a configured RV64 build tree with
`VORTEX_HOME` pointing to the source tree. The combined
`operators-host` and `python-simx` targets include the optimizer checks.

### Storage and groups

The logical array has `rows * cols` entries. Each group ends at an
exclusive offset in the flattened array. Offsets strictly increase
and the last offset equals the element count. A boundary can split
a row or a quantization block. A group with algorithm `HOLD` preserves
its parameters and states and excludes its gradient entries from
the norm. Zero its other fields. Each active group supplies its
own one-based step counter and learning rate. Update the counters
only after successful steps with `skipped == 0`.

State arrays have the same shape as parameters. Supply a plane when
any group requires it, otherwise supply null. An entry used by another
algorithm retains its old value. Initialize all planes to finite
values, normally zeros. Keep the squared-gradient and AMSGrad maximum
entries nonnegative. When changing an algorithm or partition, initialize
the state in each affected range for the new semantics.

| Algorithm | First plane | Second plane | Third plane |
| --- | --- | --- | --- |
| SGD | Momentum when beta1 is positive | | |
| Adam or AdamW | First moment | Second moment | AMSGrad maximum if selected |
| Lion | Moving mean | | |
| AdaGrad | | Accumulated squares | |
| RMSProp | Momentum when beta1 is positive | Mean square | Centered mean if selected |

The query reports arena bytes for the old and new parameter and state
planes, four gradient bytes per element, 80 bytes per group and
`88 * ceil(elements / 256) + 160` bytes of reduction storage. Context,
loaded image, per-worker dispatch storage and host staging are separate.
The native step uploads gradients directly to preserve IEEE NaNs and
infinities for the device's overflow decision.

### Gradient processing

Unscale active gradient entries by the positive loss scale. Detect
nonfinite inputs and unscaled magnitudes greater than the largest
finite FP32 value before any clipping. A positive value limit clamps
each finite entry symmetrically. The first kernel reduces these values
over fixed tiles of 256 flattened entries. The second combines tiles
in index order using compensated FP64 totals. The mandatory summary
returns active, overflow and clamp counts, the first overflowing
index and the L1, L2 and infinity norms of the finite entries.

For a positive norm limit, apply
`min(1, limit / (selected_norm + clip_epsilon))`, with factor one
for a zero denominator. Zero disables the limit. With
`AIGPU_OPT_ALLOW_SKIP`, any active gradient overflow sets
`skipped = 1` and `coefficient = 0`. Only the summary is published
and the update launch is omitted. Without that flag gradient overflow
is an error. Nonfinite parameters or state, malformed settings and
overflow in the optimizer calculations remain errors in both modes.
Nonnegative second moments and AMSGrad maxima are caller preconditions.
The update kernel rejects a negative value in either live state.
A skipped step bypasses that kernel, so the sign of a finite state
entry is unchecked and any such caller error persists until repaired.

Use `aigpu_opt_advance` for optional dynamic loss scaling. Pass the
skipped flag once per attempt. A skipped step backs off immediately.
A run of `interval` consecutive good steps grows the scale. Both events
clear the tracker. The new scale saturates at the configured bounds.
For model-wide clipping and skip decisions, flatten all relevant
parameters and gradients into one call.

### Update arithmetic

The update kernel applies norm clipping before maximization or weight
decay. Maximization negates the gradient. SGD, Adam, RMSProp and AdaGrad
add coupled weight decay to it. AdamW and Lion instead multiply the old
parameter by `1 - learning_rate * weight_decay` before subtracting the
step. The kernel computes direction and state in FP64 and narrows
results separately to FP32. This can differ slightly from frameworks
that round each intermediate to FP32.

SGD initializes momentum from the full first gradient and subsequently
applies dampening. Nesterov requires momentum and zero dampening. Adam
and AdamW correct both moment estimates. The implementation computes
`1 - beta**step` by doubling and combining geometric intervals to retain
precision for beta close to one. AMSGrad tracks the largest uncorrected
second moment. Lion uses beta1 for the signed proposal and beta2 for
the stored mean. AdaGrad divides its learning rate by
`1 + (step - 1) * lr_decay`. Centered RMSProp updates the variance from
the prior mean and the squared change in gradient, clamping any negative
incoming variance from rounded state to zero. All adaptive denominators
add epsilon after taking the square root.

### Direct C++ use

The operations in [`optim/runner.hpp`](../../sw/libs/aigpu_dnn/optim/runner.hpp)
can be submitted to the typed RV64 engine. Keep the group table,
gradients and source planes immutable through the scan, reduction
and update. Use a new nonzero generation when reusing storage.
A successful reduction produces the skip decision. Submit the update
only for an accepted step. Direct callers own disjoint source and
destination planes and must discard private destinations after errors.

The C++ update supports independent source pitches and a common output
orientation. Set an optional model tensor to emit a second, potentially
low-precision copy of the updated master weights in the same traversal.
Encoded gradients retain the codec's normal validation rules. The host
tests exercise all 17 format and scaling combinations in both orders.
The C17 tests verify loss-scale transitions and publication on late
failure. The Python checks compare several successive updates against
an independent reference including mixed algorithms and skipped steps.

## Delayed scaling and dual-orientation quantization

Use the C17 interface in [delayed/native.h](../../sw/libs/aigpu_quant/delayed/native.h)
to encode a nonempty, contiguous FP32 matrix. First call
`aigpu_q_requirements` to obtain plane sizes in bytes and admissible
tensor scales. Use `aigpu_q_host` for explicit host execution or
`aigpu_q_run` for the live Vortex session. Keep all supplied arrays
disjoint and serialize calls that share history or a session.
The input, all peer peaks, history and scale must be finite.

Run from a configured RV64 build tree with `VORTEX_HOME` pointing to
the source tree and the combined operators module selected.

```sh
make -C tests/libs/aigpu_operators delayed-host native
cd tests/libs/aigpu_operators
VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank LD_LIBRARY_PATH=../../../sw/runtime \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_delayed/test_native.py" \
  ./libaigpu_flash_native.so ./kernel.vxbin
```

### Committed history

Allocate one state record and a history vector of 1–4096 FP32 entries
per tensor. Start both at zero for immediate calibration or set a
positive initial scale. Keep the recipe fixed. Save the complete ring,
step count and scale when checkpointing. Each successful call computes
the maximum of the local absolute peak and up to 4096 optional peer
peaks. The caller supplies any cross-rank observations. The new peak
replaces the slot at the old step count modulo the history length.

`CURRENT` chooses the scale from this peak before encoding. `FIXED`
requires a positive supplied scale and zero margin. Both modes require
interval one. Delayed modes use the current positive scale or calibrate
from the current observation on a cold start. Every `interval` committed
calls they choose a new scale from the updated ring.

- `DELAYED_MAX` selects the highest retained observation.
- `DELAYED_LAST` selects the most recent observation.
- `DELAYED_RMS` computes the root mean square over filled slots. It
  accumulates squares in physical ring order with FP64 compensation.

A zero calibration reference preserves a positive scale or starts at
one within bounds. Otherwise the target reconstruction multiplier is
`reference * 2^margin / range`, rounded upward to FP32 or an optional
power of two. Range uses the largest positive code value, multiplied
by 448 for NVFP4. The permitted interval intersects the caller's
bounds with limits for finite reconstruction. Signed integers reserve
room for the extra negative code. In the summary, `used_scale`
describes the returned bytes. `next_scale` is the committed state
scale. Storing the latter with an older payload can change its values.

### Layout and conversion

The mandatory row encoding groups along columns. Request
`AIGPU_Q_COLUMNS` to encode independently along rows from the same
original values. Each physical line starts on a byte boundary.
Both optional restored matrices have the original row-major shape.

| Formats | Group width | Scale plane |
| --- | ---: | --- |
| E4M3FN, E5M2, FP16, BF16, INT8, INT4 | uniform | absent |
| MX E4M3FN, E5M2, E3M2, E2M3, FP4 | 32 | E8M0 |
| NVFP4 | 16 | positive E4M3FN |

MX uses the difference of the base-two exponents of the
tensor-normalized block peak and the largest positive code. The
encoder limits the exponent to the representable range with a
positive effective multiplier and finite reconstructed lanes. NVFP4
uses the nearest positive E4M3FN factor to the tensor-normalized
block peak divided by six. All-zero blocks use factor one. The
effective multiplier is the FP32 product of tensor and block scales.

The encoder divides in FP64 and rounds each payload lane to nearest
with ties to even. It compares adjacent midpoints against the original
quotient to correct ties introduced by narrowing to FP32. Each
orientation reports clipping before rounding, nonzero inputs restored
as zero, total restored zeros, saturated block scales, local input
peak and maximum absolute reconstruction error.

### Execution and evidence

The typed operations in [delayed/runner.hpp](../../sw/libs/aigpu_quant/delayed/runner.hpp)
scan tiles of 256 logical cells, reduce the resulting maxima and
calibrate, then encode each requested orientation. The C17 launcher
checks the returned decision against the live ring and validates
the packed representations and optional reconstructions before
publishing any outputs. A failed call leaves state and payloads
unchanged. Direct C++ callers own immutable sources during all stages
and must discard partial destinations after errors.

`workspace_bytes` counts 24 bytes per scan tile, a 32-byte decision
and four bytes per ring slot and peer peak. `device_bytes` also counts
the FP32 input, requested reconstructions and all encoded planes. Host
staging, loaded image and per-worker dispatch storage are separate.

The host tests probe format midpoints, endpoint clipping, underflow,
mixed pitches and both orientations. Independent Python checks cover
all twelve recipes and multistep scale histories. The RV64 subset
runs delayed E4M3FN with peers, current NVFP4 with both orientations
and fixed MXFP4 through the shared module.

## Packed linear maps and broadcast gradients

[packed/native.h](../../sw/libs/aigpu_blas/packed/native.h) accepts
the row or column bytes from the delayed encoder directly. Use
`aigpu_mm_requirements` to plan a request. Select `aigpu_mm_host`
for an explicit host call or `aigpu_mm_run` for the live combined
module. Each invocation owns its working storage. Caller-owned
outputs change only after the entire batch succeeds.

Run from a configured RV64 build with `VORTEX_HOME` set to the
source tree.

```sh
make -C tests/libs/aigpu_operators packed-host native
cd tests/libs/aigpu_operators
VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank LD_LIBRARY_PATH=../../../sw/runtime \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_packed/test_native.py" \
  ./libaigpu_flash_native.so ./kernel.vxbin
```

### Specifying a request

Set `op` to an `AIGPU_OP_LINEAR` configuration as described under
[Linear and row operators](#linear-and-row-operators-from-c17).
Use one or more batches. Per batch the base map multiplies
`X[M,K]` by the transpose of `weight[N,K]`. The adapter, affine
maps, residual, activation and gate retain the same order and
derivative masks. Set `alpha=1` for an unscaled product.

Each entry of `types` corresponds to an operand index, with an extra
entry `AIGPU_MM_UPSTREAM` for the incoming derivative. A zero record
selects contiguous row-major FP32. To use packed storage, set
`flags=AIGPU_MM_PACKED` and `format` to the delayed encoder's format
number. Include `AIGPU_MM_COLUMNS` to use the column representation.
Select each operand separately. The input, weight, both adapter
matrices, gate, residual and upstream can be packed. Biases and
gains use FP32.

For example, to share one encoded weight matrix across all batches,
set the weight bit in `shared`, then supply the following entries at
`AIGPU_ARG_WEIGHT`.

| Field | Row representation | Column representation |
| --- | --- | --- |
| `data` | Encoder rows | Encoder columns |
| `scales` | Row block factors or NULL | Column block factors or NULL |
| `multipliers` | Address of `used_scale` | Address of `used_scale` |

Physical orientation never changes the logical shape. A column
matrix uses its own block scales. Unshared operands have one complete
slice per batch, concatenated without gaps in each array. For packed
values this includes one tensor multiplier per slice. Leave every
unused pointer null and every absent type record zero. Input buffers
may be shared between arguments. Keep all reads immutable for the
entire call and every write disjoint from every other array.

### Execution and derivatives

The host validates complete packed slices, including unused tail
bits, reserved codes and representable tensor multipliers. The
device receives the original encoded data and block factors. It
reuses the same uploaded slice for every batch of a shared operand.
The scalar mixed-format linear kernels decode directly during the
forward and transposed contractions. The operator returns contiguous
FP32 results and requested derivatives of the reconstructed values.
The caller chooses any surrogate derivative for quantization.

An unshared argument receives one gradient slice per batch.
For shared operands, one reduction kernel processes all requested
shared gradients together after each pullback. Each cell accumulates
FP32 contributions in batch order with a compensated FP64 sum and
rounds to FP32 after the last contribution. The records carry both
position and next batch to reject missing or exchanged contributions.

`device_bytes` covers one set of source planes and writable tensors,
including all FP32 scratch and reduction records. The `scratch_bytes`
field counts the internal FP32 temporaries. `reduction_bytes` counts
32 bytes per requested broadcast gradient element when there are
multiple batches. Tensor multipliers travel in launch arguments.
`staging_bytes` counts all private FP32 results and derivatives on
the host. Session state, per-launch arguments and the loaded image
are separate.

The host tests cover all twelve encodings, row and column storage,
mixed per-batch scales, partial publication failures, layout
overflow, compensated cancellation and finite-difference derivatives
of a fused low-rank layer. The live RV64 cases exercise NVFP4 inputs,
column-oriented MX E2M3 weights, E5M2 upstream, broadcast weight and
bias gradients, and a second projection with INT4 weights and an MXFP4
adapter factor. These are correctness runs of scalar mixed-precision
kernels.

## Embeddings and variable-length bags

[Embedding C17 interface](../../sw/libs/aigpu_dnn/embedding/native.h)
uses the combined operator library. `aigpu_emb_requirements` sizes a
request from its geometry, `aigpu_emb_host` runs on the caller's CPU
and `aigpu_emb_run` uses an open native flash session. All operations
are synchronous. The native library keeps a single live session.

```sh
make -j1 -C tests/libs/aigpu_operators embedding-host
make -j1 -C tests/libs/aigpu_operators native
```

### Caller layout

Use an immutable vocabulary table of shape `[rows,width]` and
`tokens` unsigned 32-bit row indices. Positive rows and width are
required. Empty token lists are legal. The ordinary representation
is contiguous row-major FP32. For delayed encodings set
`AIGPU_EMB_PACKED`, the encoder's format number and the multiplier
used to produce the payload. Supply the matching scale bytes, if any.
Set `AIGPU_EMB_COLUMNS` to consume the column payload with its own
scale bytes. The implementation reads encoded values on demand.
Keep packed lines canonical and all participating values finite.
Unused table elements are outside the numerical checks.

| Mode | Output rows | Padding behavior | Reduction |
| --- | ---: | --- | --- |
| LOOKUP | tokens | Read stored row | None |
| SUM | bags | Skip | Weighted or unweighted sum |
| MEAN | bags | Skip | Sum divided by active token count |
| MAX | bags | Skip | First occurrence of each column maximum |

For LOOKUP set `bags=0` and omit offsets. For the other modes use
positive `bags` and a nondecreasing unsigned array of `bags+1`
offsets with endpoints 0 and `tokens`. Bags containing zero active
entries emit zeros. The optional MAX source gives an absolute token
position per output element or `UINT32_MAX` for an empty bag. SUM
accepts optional FP32 sample weights, including signed and zero values.

`AIGPU_EMB_RENORM` normalizes a private copy of each referenced row,
including a referenced padding row. It divides by the peak absolute
element while computing the p-norm, with a separate infinity-norm
case. Set p at least 1. If the norm exceeds `max_norm`, the row is
multiplied by `max_norm / (norm + epsilon)`. The updated FP32 rows
are returned separately. Apply them to the caller's model only when
the entire request succeeds. A packed caller chooses how to reencode
them. The returned derivatives treat these updated rows as leaves.

### Gradients and execution

Set `AIGPU_EMB_TABLE_GRAD` for dense FP32 table derivatives. Add
`AIGPU_EMB_SPARSE` for sorted distinct active rows only. Set
`AIGPU_EMB_FREQUENCY` to divide each table derivative by that row's
total occurrence count across the whole input. The padding row
always receives zero derivative. In weighted SUM mode,
`AIGPU_EMB_SAMPLE_GRAD` returns an independent derivative per sample
weight, including zero weights. Both derivative requests consume
an FP32 upstream tensor matching the output shape.

Compact outputs reserve `min(tokens,rows)` rows. The first
`summary.unique` row IDs are sorted active IDs. With renormalization,
a referenced padding row follows those active IDs. In this case
`summary.touched` gives the length of the update list. Unused row
IDs equal `UINT32_MAX`, and unused compact rows are zero. Supply the
summary on every call. Omit all unused pointers, including pointers
to zero-length arrays. Caller writes must be disjoint from all other
array ranges. Outputs are published together after successful
validation, execution and readback.

The host groups token positions by row, breaking ties by original
position. Forward walks each segment in its original order. The
gradient walk uses those same positions grouped by row, with one
owner per output strip and compensated FP64 sums. Table gradients
need no atomics or vocabulary-sized histogram. Row-major tables
with fewer tokens than vocabulary rows use compacted whole lines
for device transfer. Column encodings preserve the complete
physical groups. Empty token lists skip table upload entirely.

The reported byte counts have separate uses.

| Field | Scope |
| --- | --- |
| `workspace_bytes` | Routing records, norm summaries and private MAX winners |
| `device_bytes` | Workspace plus resident table planes, side inputs and device outputs |
| `planning_bytes` | Host workspace and any compact table copy |
| `staging_bytes` | Private caller results, row IDs and summary |

These counts exclude container overhead, allocator rounding, stacks,
the native session, per-launch arguments and the loaded image.
The typed C++ operations accept pitched inputs and designated output
formats. Validate a hand-built `Index` with `Cursor::validate` before
launch. Keep routing buffers and borrowed descriptors live and
immutable through every dependent operation.

## Packed QKV, normalization and learned rotary tables

The [QKV C17 interface](../../sw/libs/aigpu_dnn/qkv/native.h)
splits a projected transformer row and computes optional derivatives.
Use `aigpu_qkv_requirements` to size the arrays. Choose either
`aigpu_qkv_host` for explicit CPU execution or `aigpu_qkv_run` with
an open native session. The device path uses the combined operator
image and four RV64 entry points. All functions are synchronous.

```sh
make -j1 -C tests/libs/aigpu_operators qkv-host native
```

### Layout and arithmetic

The activation has shape `[B,T,C]`. Each row holds H query heads of
width D, K key heads of width D and K value heads of width V.
All dimensions are positive. H must be divisible by K and
`C = H*D + K*(D+V)`. The default packed order concatenates Q, K and
V. The grouped order concatenates K groups, each holding H/K query
heads followed by a key and a value. The output order is independent.
Select head-major `[B,H,T,D]` or token-major `[B,T,H,D]` for Q, with
K heads for keys and values and V channels for values.

Each packed element combines the input, optional scaled residual
and optional channel bias. Compensated FP64 addition precedes one
round to FP32. V receives the combined values directly. Q and K
use independent per-token, per-head statistics. RMS divides by
`sqrt(mean(x²) + epsilon)`. Layer normalization centers each head
before RMS. Set epsilon positive for these two modes, zero for the
linear mode. An optional gain and bias then apply independently to
Q and K. Each parameter has D features shared across heads, or one
vector per head when `AIGPU_QKV_PER_HEAD` is set. Unit-offset mode
adds one to supplied gains. Missing gains always act as one.

The final Q and K operation applies rotary coefficients to a contiguous
feature interval. The table is `[positions, rotary_features/2, 2]`
in cosine, sine order. Its first row corresponds to `first_position`.
Explicit unsigned position IDs can repeat within and across batches.
The implicit position is `first_position + t`. Interleaved pairs
rotate adjacent coordinates. Split-half pairs combine corresponding
coordinates from the two halves of the interval. Coefficients can
be learned and need not have unit norm. A disabled token ignores its
position, emits zero outputs and contributes zero to every derivative.

### Derivatives and memory

The reverse operation consumes all three upstream tensors in output
order. It uses the transpose of each applied rotation. For one
normalized head with centered activation z, upstream g and width D,
the input gradient before the residual split is

```text
inverse * (g - z * dot(z,g) / (dot(z,z) + D*epsilon))
```

Layer normalization also centers g. The implementation computes
direct and pivot-relative forms, using the larger-magnitude
activation coordinate as a pivot. This retains the regularization
term when g is parallel to z. A separate reduction per packed
channel sums the same FP64 gradients for the bias. Affine parameters
sum in token then head order. An optional index groups enabled tokens
by position and preserves token order within each group. This permits
one task per rotary coefficient pair without atomics. Unused table
rows have zero derivative.

Supply contiguous finite FP32 arrays and leave every unused pointer
null. Position IDs use uint32 and the activation mask uses uint8
values zero or one. The flattened token count must fit uint32.
Writable arrays must be disjoint from one another and from every
input. Forward outputs and requested derivatives publish together
after validation and successful execution.

| Size field | Contents |
| --- | --- |
| `workspace_bytes` | Optional 64-byte normalization and 56-byte pullback records per Q/K head per token, plus the position index for rotary gradients |
| `staging_bytes` | Contiguous FP32 outputs and requested gradients |
| `planning_bytes` | Host workspace plus a typed copy of the rotary table |
| `device_bytes` | Workspace, staging and all input arrays |

These counts exclude container overhead, allocation rounding, native
session state, the image and per-launch arguments. The C++ operations
borrow arrays. Build and validate a `PositionIndex` before running
a direct rotary reduction, and preserve the tape and immutable inputs
through the dependent launches.

### Incremental operator builds

For iterative work in a configured tree, the combined operator target
accepts `OPERATOR_CACHE=1`. The normal build remains available. Keep
the option consistent when repeating builds in one directory.

```sh
make -j1 -C tests/libs/aigpu_operators OPERATOR_CACHE=1 qkv-host native
```

Separate translation units keep compiler-produced header dependencies
and stamps for the compiler command, target, reported version and flags.
The startup and final link still use the common kernel rules. Changing
the enabled operator list rebuilds the entry tables. Switching layouts
rebuilds the startup object and native library. After replacing a
compiler with another binary reporting the same version and path,
use `clean-operator-cache` before rebuilding. This target removes
cached objects for the selected configuration. The operator tests and
device session do not read the cache at run time.

## Vocabulary projection and cross entropy

[The LM head interface](../../sw/libs/aigpu_dnn/lm/native.h) combines a
linear vocabulary projection with the sparse-label objective. Starting
in the configured build root with the combined library prerequisites
above, run the host checks and the RV64 test separately.

```sh
make -j1 -C tests/libs/aigpu_operators lm-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_lm/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

### Objective

For T tokens, D input features and V classes, supply X[T,D], W[V,D],
optional b[V] and uint32 labels[T]. X and W may share a source buffer.
The scores are `scale * X @ W.T + b`. A positive cap C applies
`C * tanh(score / C)`. Scores and the cross-entropy calculation stay
in FP64 until output conversion. The optional FP32 logit array reflects
the capped values. Two additional options return the first winning
class and the log partition per token. Classification uses the FP64
scores, so narrowing very close logits can create a new tie. These
diagnostics include ignored tokens.

Each active row has a unit target at its label, mixed with the uniform
distribution according to `smoothing`. Apply class weights after this
mix. The sample weight multiplies the whole objective including
`z_loss * log_partition^2`. All five sparse CE reductions apply.
A zero denominator yields zero objective and gradients. The required
summary contains the global CE evidence and the **sum** of unweighted,
unsmoothed hard-label negative log probabilities over active tokens.
For multiple batches, sum their `hard_nll` values, divide by the total
active count and exponentiate once to compute perplexity. Perplexity
is undefined for zero active tokens.

### Execution and storage

`aigpu_lm_requirements` reports the chosen class chunk K. Zero requests
`min(V,256)`. Each token has up to eight independent vocabulary segments,
allocated in units of whole chunks including the final short chunk.
Each segment retains a distinguished maximum, the exponential tail
excluding that maximum and enough weighted target statistics to compute
the loss. Merging adjacent segments preserves the lowest index on ties.
A final reduction across tokens computes all denominators.

Request any combination of derivatives with respect to X, W and b.
Bias gradients require a bias. Supply the loss upstream only for
derivative calls. It is scalar for reduced losses and length T for
the row reduction. The reverse schedule recomputes the projection in
K-class blocks, deriving each score gradient once for both transposes.
For input gradients a second, centered accumulation uses the fact that
uncapped derivatives sum to the derivative of the log-partition
penalty before the per-class cap slopes are applied. This protects
small residuals when all classes have similar weights.

| Workspace use | Bytes |
| --- | --- |
| Segment records | 104 × T × min(8, ceil(V/K)) |
| Final distributions, row evidence and batch statistics | 136 × T + 96 |
| Any gradient | 24 × T × K |
| Input gradient with more than one block | 64 × T × D |

`staging_bytes` includes the 72-byte summary, predictions when selected,
losses and every other requested output. Only the logit option requests
an explicit T × V score matrix. Choosing K equal to V for training
makes the gradient block full width. `device_bytes` adds input bytes to
workspace and staging, with a separate copy for each source descriptor.
Counts exclude allocation overhead, session state and launch records.

Use contiguous finite FP32 values for every floating-point array.
Weights for classes and samples must be nonnegative and the projection
scale strictly positive. Set omitted pointers to null. All destinations
must be disjoint from each other and the sources. The C17 calls stage
results privately and publish only after full validation. Direct C++
operations require a checked descriptor, immutable sources and ordered
completion from projection through classification and batch reduction,
then differentiation and both requested transposes for each block.
Coordinate checks on the tape diagnose stale block or token order.
They cannot detect arbitrary mutations of valid input values.

## Feed-forward training

[The FFN interface](../../sw/libs/aigpu_dnn/ffn/native.h) runs a dense
feed-forward branch and optional derivatives on the combined native
session. The host and RV64 paths use the same sequence of synchronous
passes. The explicit host path partitions work by the requested worker
count. In a configured build with the runtime and kernel libraries ready,
use the following commands.

```sh
make -j1 -C tests/libs/aigpu_operators ffn-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_ffn/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

### Equations and choices

With T tokens and widths D, H and O, supply X[T,D], GATE[H,D] and
DOWN[O,H]. Supplying UP[H,D] selects a gated MLP. Each weight matrix
has an independently optional bias on its output channels. Use
`1u << AIGPU_FFN_...` for each optional operand or derivative and
the literal `AIGPU_FFN_...` masks for controls. For example, a
SwiGLU branch can set the UP operand bit, select SILU and use alpha
one with the other unused configuration fields zero.

1. Normalize X by token using RMS, layer normalization or the identity.
   Apply optional gain and offset to obtain Z. Unit-offset mode adds one
   to each supplied gain.
2. Compute the gate and optional up projections from Z. A positive
   gate limit clips both signs, or just the upper end with
   `AIGPU_FFN_GATE_MAX_ONLY`. The up limit clips both signs. Apply
   the optional up shift after clipping. The derivative at a clipping
   boundary is zero.
3. Activate the gate with the identity, ReLU, squared ReLU, sigmoid,
   SiLU, Gaussian GELU or tanh-approximated GELU. SiLU accepts a
   positive coefficient k for `x * sigmoid(k*x)`. Zero selects k=1.
   Multiply by the shifted up projection when supplied. For an asymmetric
   gate with k=1.702, set both limits to 7, the up shift to 1 and
   enable upper-only gate clipping.
4. Apply the hidden keep mask and multiplier. Project through DOWN and
   add its bias. Multiply by alpha and the optional learned O-element
   channel scale. Apply the output keep mask and multiplier.
5. Add the optional scaled residual. Disabled tokens have zero output
   and make no gradient contribution to any branch.

Each keep mask has one byte per element in row-major order. A value of
one retains the element with the specified multiplier, usually the
reciprocal keep probability. Zero drops it. The caller supplies masks,
allowing exact replay under a framework's generator policy.
Residual inputs may share storage with X at matching widths. In that
case the API still returns the two separate derivatives for the caller
to combine.

### Schedules and memory

The forward expansion fuses the two projection reads, activation,
optional clipping and hidden dropout. The contraction combines the
final projection, channel scaling, output dropout and residual.
In reverse, the down-weight reduction consumes the hidden values
before the local activation pullback can overwrite them. One task
owns each output parameter across all tokens. Only the selected
derivatives are returned. A zero channel scale preserves its own
derivative. Normalization uses the same pivot-relative transpose as
the QKV kernel.

The [batch layout](../../sw/libs/aigpu_dnn/batch/layout.hpp) separates
FP64 working storage, FP32 output staging, read-only FP32 inputs and
byte masks. All sizes below exclude session objects, launch arguments,
alignment rounding by the allocator and container overhead.

- The hidden array costs 8 × T × H bytes. A reverse pass normally adds
  one such array per differentiated hidden branch. Checkpoint mode
  recomputes local slopes and reuses the hidden array, saving exactly
  one such allocation. It requires at least one derivative through a
  hidden branch.
- Each transformed input, standardized gain operand and saved input
  gradient costs 8 × T × D bytes when needed. Requesting the channel
  gradient saves an additional 8 × T × O bytes.
- Staging contains the output and selected gradients. Device capacity
  also includes one copy of every enabled input and mask. Use
  `aigpu_ffn_requirements` for the exact byte counts.

Use finite FP32 values and canonical zero or one bytes. Leave unused
pointers null. Writable arrays must be disjoint from every other array.
Every C17 output is private until all passes, readback and validation
succeed. Direct C++ users must also preserve source values and masks
during replay and use the pass order in
[runner.hpp](../../sw/libs/aigpu_dnn/ffn/runner.hpp).
These are functional kernels for the specified simulator profile.

## Selective state-space scan

[The SSM interface](../../sw/libs/aigpu_dnn/ssm/native.h) evaluates
diagonal continuous-time state transitions with input-dependent
coefficients, independent output gates and optional derivatives.
The C17 operations use the same explicit host or native session
choice as the feed-forward branch. Run the numerical checks from
a configured build as follows.

```sh
make -j1 -C tests/libs/aigpu_operators ssm-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_ssm/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

### State and sharing

Each of B sequences has T steps and D input channels, split evenly
among H contiguous heads. Each channel maintains N states. Each head
has its own duration at each step. A rate can be shared over a head
or given per head and state. B and C coefficients can each be fixed
per channel and state or vary with the sequence, step, group and
state. Each of G contiguous groups contains H/G heads.

Choose H=D and G=1 for a per-channel selective scan with one dynamic
input and output vector per token. For a scalar decay shared across
a multidimensional head, set H equal to the head count and enable
`AIGPU_SSM_SCALAR_A`. The optional skip can be per head or per channel.

For each enabled step, add an optional learned head bias to the
duration input, optionally apply softplus and clamp to any supplied
positive bounds. The effective duration must be nonnegative. The
effective rate a must be nonpositive and representable in FP64.
Use `AIGPU_SSM_LOG_A` when the stored parameter is log(-a). Input
arrays must be finite everywhere. Rate and duration transformations
are evaluated at enabled steps only.

For input x and duration dt, each state updates to
`exp(dt*a) * previous + scale * B * x`. The default scale is dt.
Exact hold uses the integral of the exponential for a constant drive,
including its limit at a=0. The
[transition derivatives](../../sw/libs/aigpu_dnn/ssm/transition.hpp)
use a local series near zero to avoid subtracting nearly equal terms.
The output sums C times the updated states, adds any skip contribution
and applies the optional SiLU gate multiplicatively.

An enabled reset starts a fresh segment. Disabled steps keep the
current state, ignore resets and return zero. Set FINAL to return the
terminal FP32 state, ordered by sequence, channel and state. Pass it
as INITIAL for the next piece. In reverse, the gradient on that initial
state is the previous piece's FINAL_UPSTREAM. Sum the derivatives of
shared parameters across pieces. A boundary rounds the FP64 carry
to FP32, so chunked and unchunked evaluations can differ slightly.

### Differentiation and storage

Each phase selects a group, head or channel as its work unit so that
a worker owns every contribution to a shared parameter in one
sequence. The scan collects C, gate and skip derivatives during the
forward pass. A reverse pass computes derivatives of the initial state,
input, B, rate and duration parameters when requested. A separate
reduction combines static parameter contributions across sequences in
fixed order. There are no concurrent additions to output buffers.

- Forward-only inference retains B × D × N binary64 states. The same
  state footprint suffices in training unless A, DELTA or BIAS needs
  a derivative. Those derivatives save T state rows, or
  `ceil(T / K) + K - 1` rows for checkpoint interval K. A checkpointed
  reverse pass regenerates interior states of each earlier interval.
- A reverse pass keeps one additional B × D × N row of adjoints.
  The static parameter reduction uses a pair of FP64 numbers for each
  selected parameter element and sequence. A dynamic B or C gradient
  uses B × G × N such pairs, reused across steps and directions.
- `aigpu_ssm_requirements` reports workspace, publication storage and
  combined device payload with the same accounting conventions as
  the feed-forward API above. A failed operation leaves every public
  output unchanged. Keep sources stable through the complete scan.

## Streaming causal convolution

The [causal interface](../../sw/libs/aigpu_dnn/causal/native.h) applies
a grouped filter before a selective scan or as an independent sequence
layer. It uses row-major X[B,T,I], filters [O,I/G,W] and output [B,T,O].
G equal contiguous groups partition the I inputs and O outputs.
G=I and O=I give depthwise filters. G=1 gives full mixing. A group may
produce more channels than it consumes.

Run the following checks from a configured build.

```sh
make -j1 -C tests/libs/aigpu_operators causal-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_causal/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

### History in packed sequences

The history length M is `(width - 1) * dilation`. Supply the optional
initial state in [B,I,M] order, with the oldest value first. The last
tap of each filter sees the current input. Earlier taps move back by
the dilation interval. With width one there is no history and state
arguments are invalid. For longer kernels, FINAL returns the newest
M input values, including prior history if fewer than M new inputs
arrived. The final history contains every sampled time step, including
those between a filter's dilated taps.

The default input is X. With an input gate, store the product of X
and the activated gate in history. In the default forward pass, the
input gate sees each enabled input once. RECOMPUTE trades repeated input
gate evaluations for a smaller workspace. A filter response includes
the optional bias. Activate the response, multiply by the optional
activated output gate and add the scaled residual. Use the identity
activation when supplying a multiplier directly.

Disabled tokens emit zero, keep history and ignore resets. A reset on
an enabled token starts a segment with zero history. Consequently, a
caller can use the same enable and reset arrays on the causal filter
and selective scan. Both terminal states have independent upstream
operands. To train across a split, pass each later piece's initial
state gradient to its own preceding piece and sum shared parameter
gradients. The boundary stores FP32 history, which rounds any gated
input computed in FP64 before the split.

### Work and memory

[Compaction](../../sw/libs/aigpu_dnn/causal/timeline.hpp) indexes
active tokens by sequence and records the latest reset in compact
order. A tap reads its source in constant time, even when disabled
tokens separate two active tokens. The transpose gathers contributions
from outputs at the dilated offsets of each source and stops at the
next segment. Independent reductions accumulate each filter parameter
and bias over all sequences. A source present in final history also
receives the terminal adjoint, including an untouched initial state.

Exact sizes come from `aigpu_causal_requirements`. The optional enable
index costs two B × T binary64 arrays and B lengths. Reset boundaries
add B × T elements. Cached input gates add a B × T × I drive array.
The pre-activation derivative uses B × T × O elements when needed.
Inference with no masks or input gate needs no FP64 scratch allocation.
All C17 sources must be finite, masks binary and destinations separate.
The normal operator staging and publication guarantees apply.

The combined native library links the causal exports as a separate
translation unit. The [call adapter](../../sw/libs/aigpu_flash/calls/adapter.hpp)
forwards a typed request synchronously through the shared diagnostic
boundary and live device lock. Host calls do not acquire a Vortex2
device. The adapter keeps no request pointer after return.

## Frozen grouped weights and mixed projections

The [C17 weight API](../../sw/libs/aigpu_blas/weights/native.h) packs a
row-major FP32 linear weight [N,K], imports an explicitly supported
GPTQ layout, describes and validates the resulting image, or unpacks
it into logical [N,K] order. Host and native projections consume
opaque tokens for immutable copies of this image. They visit codes in
place and require no dense N by K workspace. Only the input, bias,
gate and residual are differentiable.

Run the following from a configured build.

```sh
make -j1 -C tests/libs/aigpu_operators weights-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_weights/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

### Portable image format

All multibyte fields use little-endian byte order. The image has no
external alignment requirement. The [layout](../../sw/libs/aigpu_blas/weights/layout.hpp)
uses a fixed 64-byte header and the exact length returned by
`aigpu_weight_requirements`. Integers are unsigned. FP32 fields use
IEEE binary32 bits.

| Byte offset | Type | Meaning |
| --- | --- | --- |
| 0 | 8 bytes | ASCII AIGPUW01 |
| 8 | u32 | header size, 64 |
| 12 | u32 | rows N |
| 16 | u32 | columns K |
| 20 | u32 | group width W in [1,K] |
| 24 | u32 | code width b in bits |
| 28 | u32 | 0 signed, 1 affine, 2 NF4, 3 E2M1 |
| 32 | u32 | exact override capacity E in [0,min(32,W)] |
| 36 | u32 | 0 or 1 for an explicit permutation |
| 40 | u64 | total image bytes |
| 48 | u64 | fixed record stride in bytes |
| 56 | u64 | reserved zero |

When ORDER is set, two arrays of K u32 indices immediately follow
the header. The first maps packed column to logical input column.
The second is its inverse. Without ORDER the permutation is identity
and both arrays are absent. With G = ceil(K / W), records begin at
offset 64 + 8K for ORDER or 64 otherwise. The record index for output
row n and packed group g is n × G + g.

Each record starts with a positive finite FP32 scale and a u32 zero
point. The next ceil(W × b / 8) bytes hold low bits first, with code j
starting at bit j × b relative to record byte 8. The record reserves
this entire region even for a short final group. Set unused bits and
any bytes up to the next four-byte boundary to zero. At that boundary
place E entries of u32 local column followed by an exact FP32 value.
Use strictly increasing in-range columns, then pairs of UINT32_MAX
and positive zero for unused slots. An overridden column's packed code
must equal the zero point. The record ends immediately after these
entries. The parser rejects malformed permutations, padding, overrides
and reconstructed nonfinite values before unpack or load.

Signed and affine encodings accept two through eight bits and decode
as scale times (code minus zero). Signed weights use offset binary
with zero at 2^(b-1). Affine zero may be any b-bit integer. NF4 and
E2M1 both use four bits. NF4 indexes the ordered FP32 table in
[unit](../../sw/libs/aigpu_blas/weights/layout.hpp) with zero at 7.
E2M1 uses sign magnitude with positive magnitudes 0, 0.5, 1, 1.5, 2,
3, 4, 6 and a zero point field of 0. Multiply the decoded floating
unit by the record scale in FP32. An exact override replaces this
product.

### Calibration and GPTQ

For each record the [packer](../../sw/libs/aigpu_blas/weights/pack.cpp)
retains the E largest values of weight squared times importance,
breaking ties by smaller local column. In a short group retain at
most its actual population. Optional nonnegative importance values
are indexed by logical input column. The remaining extrema include
zero. Signed scaling fits the unequal positive and negative ranges.
Affine uses the span divided by the maximum code, with a rounded
zero point. Floating formats use the maximum magnitude divided by
the largest unit. Scales have a floor of the smallest positive FP32.
All-zero ranges use unit scale. Rounding selects the nearest code with
ties to even. At FP32 overflow move codes inward to a finite product.

Use zero or one trial with minimum zero for full range. Otherwise set
2 through 128 trials and a fractional minimum strictly between zero and
one. The grid visits uniform fractions of the range in descending
order. Keep a smaller range only for strictly lower weighted squared
error. Statistics report errors against final FP32 reconstruction,
reconstructed zero count, exact override count and clipped group count.

The [GPTQ importer](../../sw/libs/aigpu_blas/weights/gptq.cpp) accepts
unsigned 32-bit bit patterns from affine 2, 3, 4 or 8-bit weights with
no overrides. Pack the K axis low bits first for each output row,
producing qweight [ceil(K × b / 32),N]. Pack N for each group's
zero points into qzeros [G,ceil(N × b / 32)]. Fields may cross a
word boundary. High padding bits must be zero. Supply finite positive
FP32 scales [G,N]. ADD_ONE represents legacy stored zero minus one
and rejects a result beyond the b-bit range. With ORDER, group_index
assigns each logical column to a group, filling exactly W slots in
every full group and the true remainder in the last. Import groups
columns stably. Without ORDER supply no indices. This API expects
plain packed tensors with these shapes and counts. External kernel
swizzles, alternate padding and model file parsing are outside it.

### Lifetime, accounting and gradients

Host loads retain process-local bytes and serialize host projections,
loads and releases. A native load uploads once through the live
Vortex2 session. The session lock serializes native launches, releases
and close. Close clears retained resources before destroying engine
and device handles. A released token cannot be reused. A host token
does not authorize a native projection or vice versa. Releasing one
of two copies of an image does not affect the other. Keep inputs and
descriptors stable until the synchronous call returns. The original
image can be discarded immediately after a successful load.

Cache queries report live images and payload bytes. Successful calls
and avoided bytes are cumulative through releases and saturate at
UINT64_MAX. Avoided bytes count one complete image per successful
reuse after its first projection. Treat this as a copy volume
estimate. Other operators see the session's
available payload budget reduced by retained images. Runtime memory
allocation remains authoritative for device overheads.

For X [T,K], output Y [T,N] is activation(alpha × X Wᵀ + bias) times
an optional raw gate, plus beta times an optional residual. Both
optional matrices are [T,N] and bias is [N]. Use nonzero alpha and
set nonzero beta exactly with a residual. The declared weight shape
must match the token. Optional and gradient bits select operand slots.
Disabled rows produce zero and receive zero gradients. Sources must be
finite even when masked. Provide an upstream [T,N] exactly with
derivatives. All destinations commit together after validation.

Round X and reconstructed W independently to FP32, FP16, BF16 or
TF32 with finite saturation. PRECAST stores rounded non-FP32 X in
packed order in T × K doubles. Use one partition for a direct dot or
P in [2,G] for group-aligned pieces storing high and correction terms
in 2 × T × N × P doubles. The forward pass uses compensated FP64
sums and the feed-forward activation formulas. X and bias derivatives
retain T × N pre-activation adjoints in FP64. The X transpose uses the
inverse permutation to gather a single packed column at a time.
Derivatives are with respect to the rounded arithmetic operands.
`aigpu_weight_plan` separately reports resident bytes, temporary
storage, staged FP32 outputs and per-call device payload. The scalar
RV64 implementation establishes numeric and API behavior without a
tensor-instruction performance claim.

## Grouped gated delta rule and gated linear attention

The [delta sequence API](../../sw/libs/aigpu_dnn/delta/native.h)
supports training, recurrent inference and streaming across calls with
a carried matrix per sequence and head. Use `aigpu_delta_requirements`
to validate a shape and size its buffers. Run the following from a
configured build.

```sh
make -j1 -C tests/libs/aigpu_operators delta-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_delta/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

### Head layout and equations

Q and K have shape [B,T,G,D]. V and the result have shape [B,T,H,V].
Each contiguous group of H/G value heads uses a common query and key.
The carry has shape [B,H,D,V]. At an enabled token the optional reset
mask first clears its matrix. A disabled token emits zeros and passes
its previous matrix through, ignoring reset. Select NORMALIZE_Q or
NORMALIZE_K independently to divide each vector by the square root of
epsilon plus its sum of squares. Supply a positive epsilon exactly when
normalizing. A positive scale multiplies the readout.

* DECAY supplies a nonpositive log retention per [B,T,H], or per
  [B,T,H,D] with KEY_DECAY. In SOFTPLUS mode supply arbitrary finite
  steps instead. The log retention becomes
  `-exp(LOG_A) * softplus(DECAY + DT_BIAS)` with the two optional
  [H] parameters defaulting to zero. VALUE_DECAY is an additional
  nonpositive log retention per [B,T,H,V]. Omitted log retentions
  default to zero.
* Multiply each prior state entry by its key and value retention
  factors to form P. Set r to `V - Kᵀ P`. ADDITIVE uses r = V,
  giving the gated linear attention recurrence.
* Update the matrix to `S = P + beta × outer(K,r)`. BETA is [B,T,H].
  It defaults to one and accepts [0,2] directly or finite logits with
  SIGMOID_BETA. The result is `scale × Qᵀ S` times an optional output
  gate [B,T,H,V]. SILU_GATE transforms that gate before multiplication.

Use finite row-major FP32 arrays, binary [B,T] masks and null pointers
for absent operands. Direct beta and log gate ranges apply even to
disabled tokens. Supply an upstream tensor matching the result exactly
when requesting derivatives. FINAL returns the last matrix. To connect
two pieces during training, pass the first final state into the second
INITIAL. Return the second INITIAL derivative through FINAL_UPSTREAM
on the first. Sum any LOG_A and DT_BIAS derivatives across pieces.
An inter-call state boundary rounds to FP32.

### Execution and storage

The combined operator module can run up to four passes. A signal pass
computes normalization factors and gate coefficients at independent
token positions. The [forward pass](../../sw/libs/aigpu_dnn/delta/forward.hpp)
assigns one column to a worker for its whole sequence. It produces
the output gate derivative immediately. Reverse owners process one
sequence and one head, or one full group when accumulating Q or K
derivatives across repeated heads. A final reduction combines any
per-sequence LOG_A and DT_BIAS contributions. All destinations remain
private until successful publication.

The [shape model](../../sw/libs/aigpu_dnn/delta/model.hpp) keeps one
FP64 state matrix per batch and head in inference. Q, K, BETA, DECAY,
VALUE_DECAY, LOG_A or DT_BIAS gradients need forward state history.
Select checkpoint 0 for all T matrices or an interval C in [2,T-1]
for ceil(T/C) retained terminals plus C−1 reusable replay slots. Block
replay uses the same recurrence as the forward pass. V, GATE and
INITIAL derivatives alone need no additional forward history.

The signal calculation combines rates and durations in log space
to avoid overflow from separately exponentiating a large log rate.
Compensated sums carry the prediction residual and the recurrent
adjoint. The complementary sigmoid tail remains explicit when beta
is near one. For cancellation along a normalized key, the
[projection](../../sw/libs/aigpu_dnn/delta/history.hpp) evaluates
its diagonal from epsilon and the other raw coordinates. The transpose
uses the same correction. This scalar implementation still has finite
FP64 range and precision. No device failure triggers a CPU retry.

## Grouped, depthwise and transposed convolution

The [convolution API](../../sw/libs/aigpu_dnn/conv/native.h) accepts
contiguous FP32 tensors with one to three spatial axes. A call can
compute any subset of the input, filter, bias, gain and residual
derivatives together with the result. Build and run the independent
C, C++ and Python tests from a configured tree.

```sh
make -j1 -C tests/libs/aigpu_operators conv-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_conv/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

### Shape and grouping

Use `aigpu_conv_requirements` before allocating the results. Set rank
to one, two or three. Use the first rank entries of each
[window](../../sw/libs/aigpu_dnn/spatial/window.h) field. Set unused
entries and reserved to zero. For each axis use positive image size
L, kernel width K, stride S and dilation D. The effective width is
W = 1 + (K−1)D. The unscaled operation sums the products of filter
coefficients and input values at coordinates `r*S + k*D - before`,
where k is a tap in [0,K) and r is an output coordinate.

* Direct cross-correlation has output extent
  `R = floor((L + before + after - W) / S) + 1`. Output padding
  must be zero. Filters have shape [O,I/G,\*K].
* TRANSPOSE takes R input sites and produces
  `L = (R-1)*S + W + output_padding - before - after` sites.
  Output padding must be less than S. The filter shape is [I,O/G,\*K].
  The operation applies the transpose of the sampling map, including
  all repeated boundary contributions.
* The boundary rule applies to the L domain. ZERO skips positions
  outside it. EDGE clamps, CIRCULAR wraps, and REFLECT mirrors without
  repeating the edge. Both reflection pads must be smaller than L.
  Every computed spatial extent must fit a positive uint32.

Input and output channels I and O must be multiples of G. Each group
connects I/G consecutive channels to O/G consecutive channels. Use
G = I for depthwise convolution. CHANNEL_LAST moves the channel axis
of input, result, upstream and residual to the end. Filters keep their
channel axes before the spatial dimensions. The batch is always first.

### Fused operation and execution

The pre-activation is alpha times the grouped sum plus optional
per-channel bias. Multiply the activation by an optional output
channel gain and add beta times an optional residual. Supported
activations are identity, ReLU, SiLU, exact or tanh GELU, sigmoid and
squared ReLU. Alpha must be nonzero. Beta must be nonzero exactly
when a residual is present. ENABLED supplies one binary
byte per batch and output site. Disabled sites contribute zero output
and zero upstream signal across all channels. All input tensors must
be finite, even at disabled sites.

Set optional and gradient bits by operand index. Set absent pointers
to null. Supply upstream exactly with derivatives. Destinations may
not overlap inputs or one another. Outputs publish together on
success. Native execution uses the loaded module and propagates any
device failure. Host execution explicitly chooses the worker count.

The [spatial walker](../../sw/libs/aigpu_dnn/spatial/walk.hpp) computes
neighbors analytically by default. INDEX requests a map of right
sites and taps to left sites for each axis. Indexed reverse traversal
also stores prefix offsets and edge lists by left site. Reverse
traversal of a nonzero boundary requires this index automatically.
Its size is proportional to the sum of the per-axis products R × K
plus reverse row offsets, independent of batch and channel counts.
LOWER optionally caches every direct sampling patch in row-major
[batch,channel,site,tap] order for reuse across output channels and
filter derivatives. LOWER cannot be combined with TRANSPOSE.

The default direct inference path needs no temporary arrays. The
requirements call reports index and lowered bytes separately within
the total FP64 workspace, plus FP32 staging and total device payload.
The forward pass stores pre-activation adjoints for input, weight or
bias gradients, and activation values for gain gradients. Independent
workers gather the reverse relation at each input or reduce the terms
for a filter or channel. The scalar implementation uses compensated
sums and writes FP32 results. It makes no tensor-core throughput claim.

## Window extraction, overlap-add and pooling

The [patch](../../sw/libs/aigpu_dnn/patch/native.h) and
[pool](../../sw/libs/aigpu_dnn/pool/native.h) APIs share the
convolution window convention. Use finite contiguous FP32 arrays,
one binary byte per enabled location, null pointers for absent
operands and disjoint destinations. Optional and derivative bits
use the operand index. Supply an upstream matching the primary
result exactly when requesting derivatives. The requirements calls
validate geometry without reading any inputs. The host and device
entry points stage all outputs until every pass has succeeded.

```sh
make -j1 -C tests/libs/aigpu_operators patch-host pool-host native
for operation in patch pool
do
  LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
    python3 -B "$VORTEX_HOME/tests/libs/aigpu_$operation/test_native.py" \
    "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
    "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
done
```

### Weighted extraction and synthesis

For both directions the input extents in `window` name the image.
The returned extents in `sizes.output` name the patch grid. Flatten
the grid to R sites, and the kernel to K taps in row-major order.
Use [B,C,K,R] patch storage or [B,C,R,K] with TAP_LAST. Images are
[B,C,\*L] or [B,\*L,C] with CHANNEL_LAST. ENABLED masks entire patch
sites [B,R]. INDEX selects precomputed tables using the convolution
indexing rules. All output padding fields are zero.

Extraction copies weighted image samples to their patch slots,
writing zeros for gaps and disabled patches. Omitted weights are
one. Use a shared [K] window or PER_CHANNEL weights [C,K]. FOLD
performs overlap-add synthesis. Each pixel accumulates every mapped
patch value times its window coefficient. The default SUM is the
linear transpose for fixed weights. MEAN divides by the number of
active contributions. ENERGY divides by epsilon plus the sum of the
squared weights at the pixel. Epsilon must be nonnegative for ENERGY
and zero otherwise. A zero divisor gives zero output and derivative.

Using the same window and mask for extraction and ENERGY synthesis
with zero epsilon reconstructs covered pixels up to FP32 rounding.
When a window gradient is requested, synthesis differentiates both
numerator and denominator. The [gradient pass](../../sw/libs/aigpu_dnn/patch/analysis.hpp)
retains the corrections to each sum through the quotient rule.
This matters when epsilon is the only surviving term after cancellation.
The window gradient combines all batches and any channels sharing
the same coefficients.

### Fixed and adaptive reductions

Pool output uses the input channel layout with the computed spatial
extents. ENABLED masks one output site in every channel. Disabled
or empty windows produce zero and contribute no gradient.

* In fixed mode each window visits the same samples as the direct
  convolution. CEIL permits a partial final window under ZERO padding
  and excludes windows starting in trailing padding. Explicit zero
  pads and the partial extension contribute no samples. INCLUDE_PAD
  counts only the explicit padding in MEAN or RMS divisors. A positive
  divisor overrides either count. Nonzero boundary extensions supply
  real samples. Each repeated occurrence contributes separately.
* In ADAPTIVE mode set only `window.rank`, `window.input` and
  `target` for the spatial geometry. For source extent L and target
  extent R, target site j covers the half-open interval
  [floor(jL/R),ceil((j+1)L/R)). The
  [inverse traversal](../../sw/libs/aigpu_dnn/spatial/bins.hpp)
  swaps the extents. This supports both expansion and contraction
  without materializing the incidence matrix. In adaptive mode
  leave CEIL, INDEX and INCLUDE_PAD clear.
* MAX and MIN select the first row-major tap among ties.
  RETURN_INDICES writes signed 64-bit positions flattened within the
  spatial image, or −1 for a missing selection. This option limits
  a channel to UINT32_MAX pixels. The checked adapter transports a
  pair of exact 16-bit digits in the common FP32 staging format.
  The host also reserves `indices_bytes` for conversion. Winner
  gradients use the selected tap, so repeated edges do not duplicate
  a gradient.
* SUM, MEAN and RMS use compensated sums. LP computes the p-norm
  for p in [1,128] after scaling by the largest absolute sample.
  Both RMS and LP use a zero derivative for an all-zero window.
  At p = 1 the zero subgradient is selected at zero.
* LOGMEANEXP computes `T * log(mean(exp(x/T)))`. SOFTMAX computes
  the expectation of x under probabilities proportional to
  `exp(x/T)`. Use positive scalar T or a positive learned [C] vector
  in its place. The latter supports a gradient accumulated across
  sites and batches. The
  [thermal reduction](../../sw/libs/aigpu_dnn/pool/thermal.hpp)
  shifts by the peak for broad distributions and uses small-argument
  exponential and logarithm remainders near uniformity.

The size reports distinguish spatial index tables, FP64 scratch,
staged outputs and total array payload. These operators use scalar
RV64 kernels and share the same limits on precision, launch overhead
and per-session memory as the other synchronous native calls.

## Unpool and separable resize

[Unpool](../../sw/libs/aigpu_dnn/unpool/native.h) and
[resize](../../sw/libs/aigpu_dnn/resize/native.h) use a shared
[image pair](../../sw/libs/aigpu_dnn/spatial/sampling.h). Active
dimensions are positive, outermost first, followed by zeros up to
three dimensions. Use contiguous FP32 images [B,C,\*S] or [B,\*S,C]
with CHANNEL_LAST. Use one bit per operand in optional and gradients,
and null pointers for absent fields. Only X is mandatory. Provide
an output-shaped upstream exactly when requesting derivatives.
All FP32 inputs must be finite, even at masked sites. Output arrays
must be disjoint from all other arrays. The host and device calls
stage all selected results before publishing any of them.

```sh
make -j1 -C tests/libs/aigpu_operators unpool-host resize-host native
for operation in unpool resize
do
  LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
    python3 -B "$VORTEX_HOME/tests/libs/aigpu_$operation/test_native.py" \
    "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
    "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
done
```

### Scatter from pooling indices

Supply signed 64-bit indices matching X, optionally using those
returned by the pooling API. Each names a flattened output pixel
within the same batch and channel, or −1 to skip the sample. The
adapter validates even disabled indices and packs each as two
exact FP32 digits. This needs `indices_bytes` on the host as well
as its share of the total device payload. Each output plane has
at most UINT32_MAX sites. Each input plane has at most 2^53 sites
so insertion counts and source indices remain exact in FP64.

ENABLED supplies [B,\*input] binary bytes. Each disabled source
contributes nothing. A
[plane owner](../../sw/libs/aigpu_dnn/unpool/scatter.hpp)
processes sources in increasing spatial order. SUM accumulates
all samples with compensation. It is the transpose of max or min
pooling for a fixed selection. MEAN divides by the number of
contributors. FIRST and LAST pick one source, MAX selects the
earliest occurrence of the maximum, and REJECT fails the entire
call on a duplicate. Output sites without a contributor get the
learned FILL value for the channel or zero. The input gradient
uses the same assignments and collision policy. FILL gradients
reduce the upstream on empty sites only.

### Separable interpolation

NEAREST selects floor(jL/R) from L input samples for output j of
R. NEAREST_EXACT uses floor((j+0.5)L/R). The other methods sample
at (j+0.5)L/R − 0.5. ALIGN_CORNERS changes the latter coordinate
to j(L−1)/(R−1), using zero if R is one. The
[coordinate helpers](../../sw/libs/aigpu_dnn/spatial/interpolation.hpp)
retain the integer part and rational remainder through the tap
selection. LINEAR uses a triangle kernel, CUBIC uses Keys cubic
with a = −0.75, and LANCZOS3 uses a normalized windowed sinc.
All three replicate edges by default and normalize filter rows.
ANTIALIAS clips to the input before normalization, widens the
support for each shrinking dimension by L/R and uses a = −0.5 for
CUBIC. ALIGN_CORNERS and ANTIALIAS exclude each other. Neither
control is available with the nearest modes.

The [planner](../../sw/libs/aigpu_dnn/resize/geometry.hpp) orders
axes by increasing R/L, which minimizes the number of intermediate
pixels after every step. Equal ratios retain axis order. A
[table pass](../../sw/libs/aigpu_dnn/resize/table.hpp) constructs
the compact support and weights for each axis. For X gradients a
second pass finds the first and last intersecting filter rows by
binary search. Forward and transpose gathers share coefficients
and reuse the same FP64 intermediate storage. The size query reports
both table costs, the intermediate cost, and the total workspace
including a pre-affine FP64 image when differentiating GAIN.

The final value is the interpolated pixel times an optional [C]
GAIN plus an optional [C] BIAS, defaulting to one and zero. ENABLED
masks [B,\*output] sites across all channels. Disabled samples give
zero output and gradient. The native kernels use scalar arithmetic
and ordered launches on the shared RV64 session. These are functional
simulation checks with no hardware throughput claim.

## Grid sampling and affine coordinates

Use [grid/native.h](../../sw/libs/aigpu_dnn/grid/native.h) for
position-dependent sampling in one, two or three dimensions. Images
follow the same shape and channel conventions as resize. Grid points
carry D = rank components in the reverse of spatial extent order.
For instance an image [B,C,Z,Y,X] uses a field [B,Z′,Y′,X′,3] of
(x,y,z) coordinates. All operands and results are finite FP32 arrays
except ENABLED, an optional single binary byte per output position
shared by the channels. Disabled positions give zero output and
contribute no gradients. Use null pointers for absent fields,
disjoint destinations, and exactly one output-shaped upstream when
requesting derivatives.

```sh
make -j1 -C tests/libs/aigpu_operators grid-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_grid/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

### Coordinate conventions

The default normalized coordinates of the outer pixel edges are
−1 and 1. For extent L a normalized coordinate u maps to an input
pixel (u+1)L/2 − 0.5. ALIGN_CORNERS uses (u+1)(L−1)/2 instead. The
canonical grid places output pixels at their centers using the same
convention, with normalized zero on a singleton axis.

* `aigpu_affine_grid_host` and `aigpu_affine_grid_run` generate a
  [B,\*output,D] normalized grid. MATRIX [B,D,D+1] maps the canonical
  coordinates with a trailing homogeneous one. An optional FIELD adds
  displacements to that result. SHARED_MATRIX or SHARED_FIELD omits
  its operand's batch dimension and sums its derivative over batches.
* `aigpu_grid_host` and `aigpu_grid_run` sample X directly. With only
  FIELD, its values specify absolute input positions. With no FIELD
  use MATRIX or the identity. With OFFSET add FIELD to the matrix map
  or identity. This flag is required when both are present. PIXEL
  changes only the field units to input pixels, including its
  derivative's coordinate scale.
* The [mapping code](../../sw/libs/aigpu_dnn/grid/mapping.hpp)
  projects directly into pixel coordinates using FP64. For identity
  rows plus translation it starts from the exact rational resize
  positions prior to applying translation and offsets. Direct sampling
  thus avoids an intervening FP32 grid rounding. At an interpolation
  knot this can change the selected one-sided derivative compared with
  calling the generator and sampler separately.

### Interpolation and derivatives

The supported one-dimensional interpolation factors compose by
tensor product. NEAREST breaks exact ties to even and takes zero
coordinate derivative. LINEAR uses the interval starting at a sample
when evaluating exactly at that sample. CUBIC uses Keys cubic with
a = −0.75.

* ZERO extends the image with zero or an optional learned [C] FILL.
  FILL receives contributions from all outside taps.
* EDGE repeats the boundary value. REFLECT mirrors around the outside
  pixel edges, or around the end centers with ALIGN_CORNERS. For
  NEAREST and LINEAR the coordinate is first folded if reflecting,
  then clamped to the end centers. The derivative on either clamping
  boundary is zero. CUBIC maps individual integer taps.
* CIRCULAR wraps taps with period L. NEAREST wraps the continuous
  coordinate into [0,L) before rounding and wraps the selected integer.

The [stencil pass](../../sw/libs/aigpu_dnn/grid/stencil.hpp) stores
a compact list per axis and point, merging coincident taps. If X or
FILL gradients are selected, a single plane owner accumulates every
scatter into compensated FP64 sums. The
[coordinate derivative](../../sw/libs/aigpu_dnn/grid/gradient.hpp)
uses differences along each interpolation line so a constant channel
contributes no slope. A final pass reduces matrix, shared field and
fill gradients. The size query reports stencil, scatter and slope
storage separately. Standalone generation and its pullback need no
intermediate arrays. Both interfaces use staged publication and
the shared RV64 session for native calls.

## Image normalization and running statistics

Use [channel_norm/native.h](../../sw/libs/aigpu_dnn/channel_norm/native.h)
for batch, instance, group or frozen normalization. One call can
compute the forward image, saved statistics, running-state updates
and selected derivatives. Images use [B,C,\*spatial] or [B,\*spatial,C]
with LAST. Zero to three spatial dimensions are supported. All
numeric arrays are finite FP32. The optional ENABLED mask contains
one byte per [B,\*spatial] location. Give disabled sites a zero byte
and enabled sites one. A disabled site is omitted from all reductions
and receives a zero output and zero image and residual derivatives.

```sh
make -j1 -C tests/libs/aigpu_operators channel_norm-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_channel_norm/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

The statistic records and optional SAVE results have these shapes.

| Mode | Records | Observations |
|---|---|---|
| BATCH | [C] | Active sites across the batch |
| INSTANCE | [B,C] | Active sites within each image |
| GROUP | [B,groups] | Active sites across each contiguous channel group |
| FROZEN | [C] | Supplied population mean and variance |

BATCH, INSTANCE and GROUP normalize using the population variance
of the observations. GROUP with RMS uses a zero mean and the second
moment. Epsilon must be positive. SAVE returns the actual mean and
inverse standard deviation or inverse root mean square used in each
record. Empty records save zero in both arrays. FROZEN requires a
pair of [C] state vectors and supports differentiating each.
Negative supplied variances are invalid in every mode, including
when all sites are disabled.

Supplying state vectors to BATCH or INSTANCE requests a new pair of
running statistics. For each channel, the update blends the old mean
and variance with the observed mean and unbiased sample variance
using the same momentum as the weight of each observation. INSTANCE
first averages these two statistics equally across nonempty images.
An empty channel preserves its previous state. An update rejects
singleton records even at zero momentum. Singletons are valid for
normalization without updates. Running and saved statistics receive
no upstream derivatives.

The normalized value is scaled by GAIN, shifted by BIAS, added to
RESIDUAL and passed through the chosen activation. Optional GAIN and
BIAS default to one and zero. Enable identity, ReLU, SiLU, exact GELU
or tanh-approximated GELU. ReLU has zero derivative at the origin.
Provide an output-shaped upstream exactly when selecting derivatives.
Keep all destination ranges disjoint from one another and from inputs.
The host and device paths publish results together only on success.

The [partitioned reduction](../../sw/libs/aigpu_dnn/channel_norm/partitions.hpp)
combines centered moments in FP64, retaining low parts of sums and
quotients. Training permits 1 to 256 partitions up to the maximum
observation count per record. FROZEN requires zero. The X pullback
reuses forward scratch for centered covariances. The projection keeps
the regularization term separate until after cancellation and uses
the exact one-dimensional reduction for centered pairs and singleton
RMS groups. As elsewhere, the FP64 intermediate arithmetic has
finite precision, particularly for nearly cancelling gradients.
The query gives partial storage, total workspace including those
partials, staging and total device bytes separately. On the shared
RV64 session the most general training path uses seven ordered
kernel launches. The tests check functionality under simulation.

## Grouped deformable convolution

The [C interface](../../sw/libs/aigpu_dnn/deform/native.h) accepts a
one-, two- or three-dimensional spatial window and a learned displacement
for every output site, kernel tap and offset group. The image and result
can use channels first or last. The filter is always
`[output, input / groups, taps]` in row-major order. At zero displacement
and unit modulation, the operator and its input, weight and bias
derivatives agree with the forward cross-correlation in the convolution
interface. There is no transposed mode.

Offset groups and convolution groups partition the input channels
independently. For example, with six input channels, two convolution
groups and three offset groups, channels two and three use the same
offsets and different filter rows. Let `F` be one for shared fields
and the batch count otherwise, `H` the number of offset groups, `K`
the product of kernel extents, `D` the rank and `R` the output shape.
The offset layout is `[F,H,K,D,*R]` and the optional modulation layout
is `[F,H,K,*R]`. A conventional 2D offset tensor with adjacent vertical
and horizontal components in its channel dimension can be viewed as
this layout without moving elements. A one-byte mask `[batch,*R]` can
suppress outputs and all associated gradient contributions, including
the contribution to a broadcast bias.

Per axis the sampling point is the integer center
`output * stride + tap * dilation - before` plus
`offset_scale * offset`. The interpolation kernel keeps signed fractional
parts separate from integer centers, even for offsets too small to move
the rounded center in binary64. Reflection and circular extension reduce
large shifts before converting to integer addresses. Zero padding
interpolates against zeros outside the domain. Edge padding repeats
endpoints. Reflection excludes the endpoints on the returning branch.
The displacement derivative at a lattice point uses its right-hand
slope in this extended image, including at the first and last pixels.

RAW uses the modulation directly, defaulting to one. SIGMOID multiplies
by a logistic gate and retains its small complement for differentiation.
SOFTMAX normalizes over taps within each offset group at each output
site. The reverse projection forms a compensated difference of weighted
sums to preserve the gradient of a dominant tap. The offset and modulation
adjoints reduce over the actual offset-group channel interval and all
batches sharing the field. A single task per input plane accumulates
scattered image gradients in deterministic order with a separate
correction per pixel. A task per filter or bias element reduces all of
its uses, without atomics.

The requirements call reports the unpadded output dimensions, active
operand lengths, exact workspace and staging byte counts and the
combined resident frame size. INDEX uses four binary64 cells per offset
element for the two endpoint addresses and their weights. LOWER uses
one binary64 value per `[batch,input,tap,*R]` sample, then overwrites
it with the filter-transpose result after the last sample reader.
Omitting either option recomputes its values in each consumer. Softmax
reserves two binary64 values per row, plus one per logit when requesting
its derivative. The image derivative uses two binary64 values per input
element. These are separate scratch regions. Caller outputs are
published only when the entire requested job succeeds.

With a configured tile build, kernel library and runtime available,
run the host checks and the opt-in native client from the build root.

```sh
make -j1 -C tests/libs/aigpu_operators deform-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_deform/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

The C17 client covers signed tiny offsets, one-sided knots, sigmoid and
softmax tails and a failing gradient after a finite result. The C++
checks exercise the interpolation buffers, pass dependencies, overflow
and workspace accounting. Python enumerates an independent set of
weighted edges for the output and all five derivatives, checks direct
and cached variants and compares zero offsets with ordinary convolution.
The RV64 route exercises shared softmax fields with both caches, a
sigmoid field without caches and rejection of a malformed mask. These
are software scalar kernels with a checked Vortex launch path. They
supply functional evidence only.

## Region alignment and pooling

The [region operator](../../sw/libs/aigpu_dnn/roi/native.h) reduces a
dense feature map to a fixed one-, two- or three-dimensional grid
for every box. It accepts finite contiguous FP32 arrays and an optional
byte mask with one value per region. A disabled box produces zero and
contributes no gradient. It may contain finite sentinel coordinates.
A live box starts with an exactly integral batch index followed by
the lower and upper corners, each in x,y,z order, with the innermost
axis first. Each upper coordinate must strictly exceed its lower one.
The shape arrays for input, output, scale and sampling use tensor order
instead, with the outermost axis first.

Two-dimensional aligned sampling also accepts
`[batch,cx,cy,width,height,angle]`. Width and height must be positive.
Scale each center and extent before rotation. Positive angles are
counterclockwise in an image with increasing y down the page.
CLOCKWISE reverses that direction. Angles and their derivatives use
radians unless DEGREES is set. Integer quarter turns in degrees get
exact cosine and sine, including large equivalent turns. In both box
formats ALIGNED shifts the scaled origin by minus one half. Without
that flag, extents below one pixel are clamped to one. Their derivative
through the width is zero. The coordinate of each aligned sample uses
the center of its subinterval. A zero sampling count along an axis
selects the ceiling of extent divided by pooled width on that axis.
The positive sample limit bounds the product of counts in each bin.
A box that exceeds it fails before caller outputs are published.

The four spatial extension modes follow the deformable convolution
convention. CLIP returns zero when any coordinate is outside the closed
interval from -1 to input length. Within it, CLIP replicates the
extreme samples. The interpolator uses the right-hand slope at a knot.
An optional displacement field `[regions,groups,rank,*pooled]` moves
a bin in units of the box extents before rotation, multiplied by a
positive offset scale. Its vector components use x,y,z order.
WEIGHT multiplies a pooled bin by one scalar per group and bin.
SIGMOID treats that scalar as a logit. Each group covers an equal
contiguous interval of output channels.

Quantized pooling rounds both scaled endpoints to nearest, with
halfway cases away from zero. The upper endpoint is included. Both
rounded coordinates must have magnitude at most UINT32_MAX and the
integer extent must fit a positive uint32. Each bin begins at a floor
and ends at a ceiling, then intersects the unpadded image. Empty bins
give zero. Nonempty bins use the maximum or the mean over just that
intersection. The two alignment modes instead reduce all interpolation
samples, including zeros outside the image. Maxima choose the first
ordinal on ties. Position-sensitive pooling and alignment use a distinct
input channel for each output bin, grouped by output channel.
Otherwise all bins of a channel share its input. Input and result can
use channels first or last.

The transpose assigns one worker per input plane, accumulates through
all referencing regions and uses two binary64 cells per input pixel
for a compensated scatter. A maximum retains one sample ordinal per
output only if the selected derivatives need it. The coefficient
derivative retains unweighted values. Box gradients merge the local
coordinate and angular derivatives of each bin and group in fixed
order, with a zero derivative for the discrete batch index. Adaptive
sample counts and winner selection are held fixed during the reverse
pass. Quantized pooling has no box or displacement gradient. TABLE
stores the interpolation stencils once across grouped channels. It
uses `1 + 4 * rank` binary64 slots per possible sample in each field
bin. Omitting TABLE trades that allocation for coordinate recomputation.
The checked requirements call returns each allocation and the total
frame size in bytes.

Run from a configured build root with the kernel and runtime available.

```sh
make -j1 -C tests/libs/aigpu_operators roi-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_roi/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

The C tests cover clipped negative maxima, adaptive limits, mask-free
box and offset gradients, exact quarter turns and repeated maxima.
C++ checks exercise bounded sample tables, bin enumeration, winner
validation and selective passes. A separate Python scalar derivative
tape checks randomly selected fields and projection layouts. The
native client covers a rotated, weighted displacement field, a rejected
batch index, adaptive alignment and a position-sensitive quantized
maximum on the same resident context. This evidence covers functional
software execution on the selected simulator.

## Projected cross-attention

The [cross-attention ABI](../../sw/libs/aigpu_dnn/cross/native.h)
takes query features, encoder memory, projection weights and optional
parameters in one request. Activations have shape `[batch,time,width]`.
Output rows come first in each affine map. Every numeric input is
finite FP32. All selected gradients and outputs use the same format
and publish together. The memory may have a separate row bank for
each batch or broadcast across batches. Heads consume equal contiguous
groups of key and value projections. Query depth equals key depth.
Value, input, memory and output widths can all differ.

Either source may use a separate RMS normalization with optional
post-normalization gain. The score is the query-key dot product
multiplied by the configured scale and an optional positive gain for
the query head. An optional learned head slope multiplies key position
minus the translated query position and is added before the optional
`cap * tanh(score / cap)` transform. With no soft cap, the key bias
would add a common shift to the row. It has zero derivative and is
omitted to avoid destroying small differences. The query and offset
part of the slope is also a common shift in this case. The uncapped
path uses the key index alone for that term and its derivative. The
cap path retains the bias and full signed distance. The output
projection applies its bias, then the optional
channel scale, then adds an optional residual.

Key positions belong to the inclusive left and right window about
`query_position + offset`. Set either distance to UINT32_MAX to leave
that side unrestricted. For suffix causality choose `offset = K - Q`
and `right = 0`. Any subset of four independent byte masks can further
restrict the operation.

* A zero in `queries[B,Q]` suppresses the entire result and pullback
  for this query, including the residual.
* A zero in `keys[B,K]` excludes a key for this sample, even when all
  samples share one memory bank.
* A zero in `visible[B,Q,K]` excludes an edge across all heads.
* A one in `keep[B,Q,H,K]` applies the supplied multiplier to a
  probability. A zero drops that value contribution. Dropped entries
  still participate in softmax and in the score derivative. The caller
  owns the randomness and can replay any chosen mask.

An enabled row with no visible keys has zero context. The output bias,
channel scale and residual remain live for this row. No all-masked
softmax is evaluated.

### Storage and execution

The device call allocates one frame. Only the raw inputs, the selected
masks and any requested upstream cross into that frame. Projection,
attention, output and gradient stages communicate within it. One
contiguous read returns the result and selected derivatives. There is
no score or probability matrix, even for training. The optional dense
masks have their own byte counts and are caller inputs. For
`B` batches, `Q` queries, `K` keys, `H` query heads, `G` KV heads,
depths `D,V` and memory batches `F`, the three projected caches hold
`B*Q*H*D + F*K*G*(D+V)` binary64 values. RECOMPUTE removes all three
and repeats their dot products as needed. This reduces workspace at the
cost of additional arithmetic and reads.

Each head scans visible scores for a maximum and then accumulates
unnormalized weights and values. A compensated denominator and weighted
upstream retain small softmax tails. A pair of binary64 components
per context feature also carries normalization residuals into the
output map. After completing the output parameter gradients the same
cells hold the context transpose. Query owners gather over keys.
KV owners gather over their group of query heads and all referencing
batches. No cross-task scatter or atomic reduction is required.
Normalization transposes use a largest-coordinate pivot to retain
the epsilon derivative. The checked shape query reports projection,
row statistics, context and adjoint bytes separately. It also gives
the full device and publication sizes before allocation. Extreme
inputs can exceed intermediate binary64 precision or range. A
nonfinite result or failed narrowing aborts publication.

Run from a configured build root with the kernel and runtime available.

```sh
make -j1 -C tests/libs/aigpu_operators cross-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_cross/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

C17 examples exercise dominant probabilities, a large shared key
bias, RMS regularization, empty attention and late rollback. C++
checks cover signed window arithmetic, fan-out, record validation and
pass dependencies. The Python reference constructs a scalar reverse
tape over independent affine maps and softmax expressions. The native
route exercises shared memory, distinct key masks, soft cap, dropout,
all sixteen derivatives, a rejected head scale and a second request
without projection caches. These are scalar functional checks and
do not establish tensor-core throughput.

## Directional recurrent layers

The [recurrent ABI](../../sw/libs/aigpu_dnn/recurrent/native.h)
executes a single tanh RNN, ReLU RNN, GRU or LSTM layer. A direction
can read the tokens in forward or reverse order. Bidirectional mode
keeps independent parameters for both, with the forward bank first.
The result has shape `[batch,time,direction,output]` in chronological
order. Flatten the last two dimensions to feed a stacked layer. All
inputs, state, outputs and gradients are finite contiguous FP32.
Intermediate values and recurrent feedback remain in binary64 within
one execution. Carrying a public state across calls introduces the
FP32 conversion at that boundary.

Two byte controls express sequence boundaries. ENABLED selects active
tokens by batch and time. Inactive tokens produce zero and preserve
both states. They can be interleaved with active tokens. RESET selects
a boundary independently per direction, batch and time. Immediately
before processing an enabled token marked for reset, the stream uses
zero prior state and disconnects the preceding state derivative. A
bidirectional packed input should mark the first token of each new
forward segment and the last token of each new reverse segment.
Terminal states are the last states in traversal order. For a sequence
without enabled tokens they are exactly the initial states.

Weights store output rows first. The optional input and recurrent
biases are independent. Input and hidden factors are shared across
tokens in each stream. They multiply the inputs to the respective
matrix operations. This supports caller-supplied locked dropout masks
with rescaling, or learned factors. A zero multiplier blocks the
corresponding activation gradient. The factor itself can still have a
nonzero gradient.

* Tanh and ReLU cells use one affine plane per matrix. The ReLU slope
  is zero at the origin.
* GRU gate order is reset, update, candidate. The update gate weights
  the unscaled prior hidden state. GRU_AFTER multiplies the recurrent
  candidate affine including its bias by reset. GRU_BEFORE multiplies
  the incoming recurrent features by reset before the candidate matrix.
  The latter reset gradient gathers over all candidate rows.
* LSTM order is input, forget, candidate, output. COUPLED omits the
  input gate and uses the logistic complement of forget. The forget
  bias is added after the two affines. Optional diagonal peepholes
  connect the prior cell to input and forget and the new cell to
  output. An optional projection maps the gated hidden vector to a
  smaller or equal width. The per-stream public state concatenates
  the projected or direct hidden vector and the complete cell.
  Symmetric clipping applies to the new cell before output and
  separately to a projected hidden vector. Its derivative vanishes
  at and outside each bound.

The forward pass owns one stream per task and uses two alternating
state rows during inference. Its workspace is independent of sequence
length when no gradients are selected. Training retains the state
trajectory. RECOMPUTE replaces the gate trajectory with one row and
replays its affine evaluations in the transpose. Two rolling adjoint
rows carry the terminal seed through each stream. Input owners gather
both directions. Parameter owners gather one direction across streams
and skip all masked visits. Unrequested gradients have no destination,
and scratch used exclusively for those reductions is omitted. The
shape query accounts for private workspace, public staging and total
device storage. Nonfinite operands, noncanonical masks and overflow
stop the operation before publication.

Run from a configured build root with the kernel and runtime available.

```sh
make -j1 -C tests/libs/aigpu_operators recurrent-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_recurrent/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

C17 controls distinguish the two reset conventions with a recurrent
bias, check a clipped cell and projection, and propagate final seeds
through a masked bidirectional ReLU sequence. The C++ checks cover
direction indexing, parameter ownership and shape bounds. A separate
scalar differentiation tape compares forward values and all selected
derivatives. The native route uses a projected bidirectional LSTM with
peepholes, recomputed gates and both masks, followed by a reverse
reset-after GRU with a terminal seed. These are software functional
tests with one layer per request.

## Connectionist temporal classification

The [CTC ABI](../../sw/libs/aigpu_dnn/ctc/native.h) accepts finite
FP32 class scores in batch, time, class order. Unsigned 32-bit input
and transcript lengths select active prefixes independently. A target
is an ordered list of nonblank labels, with repeats allowed. Collapse
each maximal run of an identical emitted symbol to one symbol and
then remove blanks. A path contributes to the objective exactly when
its collapsed transcript matches the target. Optional target windows
require every frame in each nonblank run to lie between its inclusive
first and exclusive stop. Active windows satisfy
`first <= stop <= input_length`. An empty window makes the transcript
unreachable. Padded labels and window entries are ignored.

LOGITS applies a positive multiplier, optional learned class bias and
optional tanh soft cap followed by log softmax. LOG_PROBS takes supplied
nonpositive active log probabilities and returns the negative posterior
as the local derivative. PROJECTED uses the log-softmax input derivative
`exp(score) - posterior` on that same input, for clients expecting the
PyTorch convention. For either supplied mode the caller owns log
probability normalization. The posterior itself is conditional on the
transcript and independent of sample weights. Padded frames give zero.

The loss is the negative log mass times a nonnegative sample weight,
defaulting to one. ROWS returns each weighted item. SUM adds them.
BATCH_MEAN divides the sum by the number of items. MEAN first divides
each item by its target length clamped to at least one, then averages.
The upstream matches the selected reduction. Weight gradients include
the unweighted loss even for zero weights. Impossible transcripts fail
the request unless ZERO_INFINITY is enabled. In that case the item
contributes zero to all outputs and remains in the batch count. An
empty transcript with zero active frames has mass one.

Each task owns a sequence of alternating blank and label states.
The forward scan combines incoming paths in log space. Adjacent
identical transcript labels require a separating blank. Near unit
acceptance the direct loss can erase rare competing paths. For logits
the forward scan also accumulates the probability of first rejection
at each frame and of unfinished states at termination. A legal prefix
has at most three possible next classes. Separating the three largest
scores from the tail keeps the excluded mass well conditioned without
revisiting the entire vocabulary per state.

The forward-only workspace uses two rolling state rows and one
likelihood pair per sequence. Requesting a posterior or a score or
bias derivative enables the reverse scan. A checkpoint stride of one
retains all prefixes. For stride `k` the retained prefix storage is
`ceil(T/k)` rows per sequence plus `max(2,k-1)` shared rolling and
replay rows. Each row has `2*S+1` binary64 pairs. The reverse scan
aggregates states by class while omitting the current emission, then
uses the log ratio to evaluate small score differences. Replaying
prefixes takes at most one extra forward step per active frame.
The requirements query reports checkpoint rows per sequence, bytes
by workspace purpose across the batch, publication bytes and total
device bytes. Class bias reduction uses a fixed sequence order.
Binary64 arithmetic remains finite precision. Unrepresentable outputs,
invalid metadata and failed native calls abort publication.

Run from a configured build root with the kernel and runtime available.

```sh
make -j1 -C tests/libs/aigpu_operators ctc-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_ctc/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

C17 tests cover rare rejection, repeated labels and empty transcripts.
The C++ tests check the state transitions, path arithmetic, bounded
storage and selected passes. The Python oracle enumerates raw short
paths and sums their masses independently. The host suite also compares
full and checkpointed execution on a longer transcript. Native cases
exercise constrained logits, score, bias and sample derivatives,
projected log probabilities, padding and an invalid window. These
functional checks use scalar arithmetic on the selected backend.

## Transcript search and forced alignment

The [decoder ABI](../../sw/libs/aigpu_dnn/decode/native.h) consumes
the same batch-major CTC acoustic emissions, blank ID, input lengths,
optional class bias, multiplier and tanh cap as the objective. Choose
LOGITS or caller-normalized LOG_PROBS. Nonpositive finite log scores
are required on active frames in the latter mode. Padding is finite
but ignored. Each batch item returns a count and the labels, lengths
and log rank scores for up to the requested number of transcripts.
A real empty transcript has length zero and consumes one rank. Extra
slots past the count are padding.

* GREEDY chooses the largest score on each frame, favoring lower
  class IDs on exact ties. It collapses runs and removes blanks. The
  rank score is the sum of the selected frame log probabilities.
* PREFIX keeps separate blank-ending and nonblank-ending masses
  for each active transcript. A repeated symbol extends a prefix only
  from a preceding blank. Continuing the same run incurs no insertion
  score. A genuine extension can add a constant log bonus and an
  optional bigram score. The start symbol for the latter is blank.
  The rank score sums retained paths in log space, including bonuses.
  The beam can return fewer than the requested number of paths.
* FORCED checks a reference transcript and optional label windows
  using the CTC objective's admissibility rules. Its rank score is the
  best matching path's acoustic log probability. ALLOW_MISSING changes
  an impossible match to count zero. Invalid metadata always fails.

Prefix search can filter the extensions at each frame to the top
nonblank classes. Ties favor lower class IDs. All blank and repeat
continuations remain eligible. A positive threshold drops candidates
more than that many log units below the leader. Each surviving prefix
is interned in a trie. A newly expanded prefix may already have a
continuation in the beam. Active parent-child links make this merge
before final ranking. Exact candidate ties retain prior prefixes first
in their preceding rank order, then extensions in parent rank and
class ID order. The search keeps at most `1 + T * beam` trie nodes
per sequence and a bounded candidate heap. No vocabulary-sized
collection of extended transcripts is needed.

TIMESTAMPS runs a separate exact acoustic alignment for every returned
transcript. It is required in FORCED mode. The outputs include both
the Viterbi and total acoustic log likelihoods, the best path's frame
symbols and log scores, and inclusive starts and exclusive stops of
nonblank runs. Alignment ignores beam pruning, transition weights
and insertion bonuses. Ties between predecessors favor stay, advance
and then skip. A terminal tie favors the last label over the last blank.
Consequently a tied optimal alignment can differ from a greedy path.

The alignment takes checkpoints before each chunk of `stride` frames
and retains traceback decisions only for the chunk currently being
replayed. The workspace is reused between hypotheses of a batch item.
The requirements query separates search, candidates including saved
normalizers, and traceback bytes. Index arrays carry all 32 bits through
staging. Metadata, arithmetic and storage failures prevent publication
of both indices and floating-point outputs.

Run from a configured build root with the kernel and runtime available.

```sh
make -j1 -C tests/libs/aigpu_operators decode-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_decode/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

C17 cases cover blank separation, boosted extensions, forced timing
and rollback. C++ checks compare heap ordering with a stable sort,
exercise trie reactivation and verify the memory bounds. Python
enumerates complete short paths, prunes by collapsed transcript after
each step and compares reported alignments against all legal paths.
Native checks cover all three modes, transition scores, optional and
required matches, and a rejected window-constrained transcript.

## Recurrent neural transducer objective

The [RNN-T ABI](../../sw/libs/aigpu_dnn/rnnt/native.h) evaluates a
batch of transcripts with independent frame and target lengths. Start
at frame zero with no targets emitted. A blank consumes one frame.
An emission consumes the next target at the current frame, so repeated
targets can occupy the same frame. A path must take a final blank
after emitting the complete transcript. An empty transcript with zero
frames has a single empty path. Optional label windows constrain each
emission time to a half-open interval. Delay downweights late emissions
by subtracting `delay * time / max(1, frames - 1)` from their log mass.
This changes the objective after normalization. It leaves blanks alone.

Direct scores have layout `[batch, time, position, class]`, including
one extra position after the last label. The three direct modes use the
same score conventions as CTC. LOGITS performs its own log softmax.
LOG_PROBS takes nonpositive finite log probabilities and differentiates
their entries independently. PROJECTED uses the same inputs with the
log-softmax pullback. Supply normalized values in the latter two modes
when interpreting the resulting path sums as probabilities.

JOINT combines an encoder row for the frame and a prediction row for
the position, adds optional hidden bias and applies linear, tanh, ReLU
or SiLU activation. ReLU uses zero slope at zero. A matrix with one
row per class projects this vector to logits. Both LOGITS and JOINT
apply scale, optional class bias and optional tanh cap in that order
before log softmax. The joint mode retains only one hidden vector and
one score row per sequence for this calculation. Its input and output
volumes exclude the full four-dimensional vocabulary tensor.

The forward scan extends same-frame prefixes from left to right,
sending blanks to the next frame. It tracks log mass in compensated
binary64 pairs. For normalized scores near certainty it also measures
rejected probability, including the effect of delay, to retain small
losses. The reverse scan walks frames and positions in descending order
and computes two conditional edge marginals per cell. Their sum is the
cell visit probability. A direct LOG_PROBS score gradient is the
negative marginal on that edge. The log-softmax pullback adds visit
probability times class probability for each class. The joint mode
propagates class derivatives through the projection and activation.
Each sequence owns its frame gradients, prediction gradients and local
parameter partials. The final pass reduces parameter partials in fixed
batch order. Sample weights, reduction and upstream scale affect the
loss or its derivatives, never the reported path marginals.

The requirements query reports lattice, joint and derivative scratch
separately. Stride one stores every completed prefix row. Larger
strides retain rows arriving by blank at chunk boundaries and replay
one chunk at a time during reverse. The two rolling suffix rows are
independent of the chunk size. A loss or sample-weight-only request
without posteriors skips reverse and its tape. ZERO_INFINITY maps an
impossible transcript to zero loss, zero derivatives and zero posterior
without shrinking the reduction denominator. Invalid active metadata,
nonfinite input or unrepresentable output fails before publication.

Run from a configured build root with the kernel and runtime available.

```sh
make -j1 -C tests/libs/aigpu_operators rnnt-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_rnnt/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

C17 tests cover repeated labels, impossible windows, rare rejection,
joint activation tails and rollback. C++ checks cover storage bounds,
legal combinations and scheduling. Python enumerates all nondecreasing
emission times for short transcripts and independently differentiates
each joint cell. A longer host case checks probability conservation
and bitwise equality across replay schedules. The native cases include
a constrained repeated target with all joint gradients, rejection of a
blank target and direct projected log probabilities.

## Short-time Fourier analysis and synthesis

The [STFT interface](../../sw/libs/aigpu_dnn/stft/native.h) maps
contiguous real signals to frame-major complex spectra. The last axis
is the real and imaginary pair. INVERSE accepts this layout and emits
a real signal with the requested sample count. The shape determines
the frame count in both directions. Lengths, when present, restrict
each record independently. A zero-length record has no active frames.
Padding is zero on output and must be finite on input.

CENTER extends each end by half the transform length rounded down.
Complete frames start every hop from the extended origin. PAD_END
rounds the last hop up and lets a nonempty short input use one frame.
A shorter window is centered in each transform, with the extra zero
on the right in the odd case. Generated tapers are periodic by
default. SYMMETRIC includes both endpoints. A length-one generated
window has value one. CUSTOM accepts an arbitrary shared FP32 window
and supports a window derivative. The optional envelope reports
the sum of squared taps over actual signal samples. It is diagnostic
and has no upstream.

Analysis first applies preemphasis, using zero for the predecessor
of the first sample. ZERO, BORDER, CIRCULAR or REFLECT extends this
filtered record to the frames. Reflection excludes duplicate boundary
samples and repeats as often as needed. Synthesis crops before
overlap-add, divides by the local window energy and finally applies
the inverse preemphasis recurrence. Set the synthesis padding field
to ZERO. Energy at or below the specified minimum rejects the whole
operation unless ALLOW_GAPS is set. With this option an uncovered
sample and its gradient are zero and the filter state resets.

The Fourier implementation uses an in-place radix-two FFT and
Bluestein convolution for other sizes. Its planning query accepts
lengths up to 1,048,576. It reports the internal transform length,
shared table bytes, work vectors and overlap storage separately.
Both signs reuse the same chirp spectrum. One task owns the frames
of each batch record, reusing one complex vector in frame order.
The native path prepares tables, processes sequences and optionally
reduces window partials in a final pass. The inverse window pullback
recomputes each frame and includes the derivative of the denominator.

By default the forward transform is unscaled and synthesis divides
by the FFT length. UNITARY divides both by its square root. Full
synthesis takes the real part of the inverse even for non-Hermitian
inputs. ONE_SIDED synthesizes the negative frequencies by conjugation.
The synthesis transpose doubles the interior bin gradients in this
case. The analysis transpose treats the reported coordinates as
independent real components. Imaginary DC and even-length imaginary
Nyquist have zero effect. FFT arithmetic uses binary64 internally,
so accuracy in near-canceling bins depends on the input norm. A
small energy threshold or inverse filter near unity can amplify
rounding error. Staged FP32 results publish together on success.

Run from a configured build root with the kernel and runtime available.

```sh
make -j1 -C tests/libs/aigpu_operators stft-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_stft/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

C17 checks cover single-frame values, pullbacks, filtered length masks
and uncovered samples. C++ compares the transform against long-double
DFTs, checks taper formulas and exercises schedule and capacity limits.
Python uses direct sine and cosine matrices for analysis, overlap-add,
window gradients and input transposes. The native cases exercise a
prime-length frame with reflection, preemphasis, a trainable window,
unitary one-sided synthesis and rollback on a missing denominator.

## Mel spectra, cepstra and temporal derivatives

The [Mel feature ABI](../../sw/libs/aigpu_dnn/mel/native.h) can take
the one-sided complex output of STFT directly. A real input contains
nonnegative magnitudes. Use power one for an existing power spectrum.
The magnitude exponent is in the closed interval from one to four.
At zero, the complex magnitude pullback is zero. The real power-one
path has the identity derivative even at zero.

HTK and Slaney space triangular peaks on their respective Mel scales.
LINEAR_HZ spaces them uniformly in Hertz. The lower and upper bounds
are the outer feet of the first and last bands. All triangles are
linear in Hertz between adjacent vertices. AREA normalizes each by
its continuous area. The generated form stores one interval number
and two weights per bin. It supports the input transpose without a
dense filter matrix. CUSTOM accepts a nonnegative dense matrix,
including zero entries with nonzero gradients. REQUIRE_NONEMPTY
can reject any band with no positive weight on the discrete FFT grid.
RETURN_BANK reports the weights for inspection.

Compression can be identity, natural log, base-ten log, decibels
or natural log of one plus energy. The three plain logarithmic modes
floor energy before taking the logarithm. Decibels use a multiplier
of 20 divided by the configured power on the base-ten logarithm.
A positive `top` limits the range in compressed units relative to the
largest active value in the same record. The gradient of every
strictly clipped element propagates through that maximum, divided
equally among ties. The derivative at the energy floor itself is zero.

Gain and bias follow clipping. An optional DCT-II projects to the
leading cepstral coefficients with optional orthonormal scaling and
sinusoidal liftering. Zero cepstra selects the band values directly.
Order one appends a temporal regression slope and order two also
appends a slope of that slope. The result layout is
`[batch, frame, order+1, channel]` where channel indexes bands or
cepstra. Missing taps near a sequence end repeat the closest active
frame. The transpose accumulates every repeated tap into the same
endpoint. Optional lengths are frame counts, so padding does not
participate in clipping, temporal neighborhoods or filter gradients.

The requirements query reports table, energy, temporal and pullback
scratch separately. One kernel builds the shared filter and cosine
tables. Each record then processes its active frames in order. A
final pass computes independent custom filter derivatives from retained
bin powers and energy adjoints. Diagnostic bank results, features and
requested derivatives are staged until the entire operation succeeds.

Run from a configured build root with the kernel and runtime available.

```sh
make -j1 -C tests/libs/aigpu_operators mel-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_mel/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

The C17 checks exercise tied maxima, empty bands, clipping and large
feature offsets. C++ compares triangle supports against dense slopes
and checks the temporal transpose on short records. Python computes
a dense filter, projection and explicit temporal Jacobian for comparison.
Native cases include complex input, a learned filter, decibel clipping,
orthonormal cepstra, second derivatives in time, a rejected negative
weight and a generated Slaney filter on an odd FFT grid.

## Rational resampling and its transpose

The [resampler](../../sw/libs/aigpu_dnn/resample/native.h) accepts
batch-major, channel-major real signals and positive integral sample
rates. The shape query reduces the ratio to `up / down`. For a source
of length S the output length is the ceiling of `S * up / down`.
Use first and count to select a contiguous interval on the **global**
output grid. Every call reads the original source layout. Adjacent
output slices can therefore be concatenated without a phase restart.
Input derivatives from separate slices must be summed. Optional active
lengths shorten the valid prefixes of both input and output. A delay
of half a sample moves all centers forward by half a source sample.

For output index j the center is `j * down / up + delay`. Integer
quotient and remainder track its location without accumulating drift.
Let a be rolloff times the smaller of one and the rate ratio. For a
source index i, evaluate `x = a * (i - center)`. The tap is a times
the normalized sinc at x times a Hann, Kaiser or Blackman taper on
the configured number of lobes. Both tap and derivative are zero at
and outside the support boundary. The derivative convention there
matters for a Kaiser taper. The radius in source samples is limited
to 1,048,576. The implementation separates integer sinc zeros from
small offsets to preserve sensitivity to fractional shifts.

ZERO, REFLECT, BORDER and CIRCULAR supply the samples outside each
valid record. RAW applies the filter directly. NORMALIZE divides by
the sum of all taps. VALID requires ZERO padding and normalizes just
the in-range taps. A zero denominator rejects a normalized call.
The pullback covers the input signal, per-record delays, rolloff and
Kaiser beta. It differentiates the normalization and adds every
reflected or repeated contribution to its original source position.
Each channel owns its input transpose. Channel partials are combined
for delay and the two shared scalar parameters in fixed order.

TABLE builds at most one complete cycle of phases for the chosen crop
and retains only the requested coefficient derivatives. Without delay
inputs all records share one table. Omitting TABLE recomputes the taps,
saving the coefficient workspace. Both modes report their staging,
transpose and reduction storage before execution. Results publish
together after data validation and every kernel completes.

Run from a configured build root with the kernel and runtime available.

```sh
make -j1 -C tests/libs/aigpu_operators resample-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_resample/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

C17 checks cover constant preservation, tiny delays, exact integer
phases and failed-call rollback. C++ verifies the integer grid against
direct rate products and the Kaiser series against Bessel functions.
Python builds dense matrices and checks parameter derivatives by finite
differences. Longer host cases reconstruct entire outputs from crops.
Native cases cover a delayed Kaiser downsample, invalid delay and a
cropped two-channel Hann upsample with the transpose.

## Streaming per-channel energy normalization

The [PCEN interface](../../sw/libs/aigpu_dnn/pcen/native.h) accepts
FP32 energy in batch, frame, channel order. A forward pass returns
normalized frames and the final smoother state. For continuity across
calls, supply that state as the next initial state. State crossing
the API rounds to FP32. Inside one call both words of a compensated
binary64 state survive chunk boundaries.

Each frame uses a sliding maximum across the channel radius. The
reference may be a separate signal or the energy itself. A monotone
deque selects the lowest channel on ties in linear time per frame.
The smoothing rate, normalization strength, bias, exponent and
epsilon may each be scalar or per-channel. With selected energy R,
input E and smoother M, the recurrence and compressor are

```text
M = (1 - smoothing) * prior + smoothing * R
X = E * (epsilon + M)^(-strength)
Y = (bias + X)^exponent - bias^exponent
```

An active reset uses the same initial state as frame zero. Priming
overrides the smoothing rate with one at each start and excludes an
explicit initial state. Empty records return the initial state or
zero. Prefix lengths exclude padding from the recurrence and all
objectives. Inactive outputs, traces and signal gradients are zero.

Request any subset of signal, reference, initial and five parameter
derivatives. The optional final-state seed adds to the output seed
and passes directly through empty records. Reset boundaries terminate
the recurrence gradient and accumulate at the shared initial state.
A trace is a diagnostic output and receives no cotangent. The
compressor uses `log1p` and `expm1` to retain weak foreground terms.
Where an input selects itself, the transpose combines the direct and
feedback paths algebraically so near-total cancellation leaves the
sensitivity to epsilon.

One task owns a complete example. Parameter reductions merge these
private sums in fixed batch and channel order. A derivative run with
stride S saves the prior state at each group of S frames. A replay
buffer of S rows recovers the intervening states, with no replay
storage for S equal to one. A stride near the square root of the
frame count reduces tape space for long sequences. Requirements
separate checkpoints, replay, recurrent scratch and shared reductions.

```sh
make -j1 -C tests/libs/aigpu_operators pcen-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_pcen/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

The host tests compare against a direct full-history implementation,
exercise split streaming and verify exact replay with different worker
counts. The RV64 client checks mixed sharing and eight pullbacks,
empty and reset records, primed self-reference and rejection of an
invalid length without publishing outputs.

## Bidirectional contrastive retrieval

The [contrastive objective](../../sw/libs/aigpu_dnn/contrast/native.h)
compares two contiguous FP32 embedding matrices with a shared feature
width. Each bank acts as both query and candidate. Omit the ID vectors
for square diagonal batches. Supply explicit uint32 IDs for rectangular
batches or multiple positives. Equal ordinary IDs form matches.
`UINT32_MAX` drops an example and `UINT32_MAX-1` supplies a negative
candidate that can never match. An unmatched query contributes zero
loss. Strict mode rejects unmatched ordinary IDs in either direction.

Choose dot product, cosine or negative half squared distance. Cosine
uses a smooth denominator with epsilon added to the squared norm.
A nonnegative diagonal metric scales pair components after any
normalization. A positive learned scale multiplies the similarity,
then the candidate bias is added and a margin is subtracted from
positive logits. Each matched query uses either the mean negative
log probability of its positives or the negative log of their
combined probability. Label smoothing mixes either loss with the
mean negative log probability across all active candidates.

Per-direction sums include nonnegative example weights. The default
divisor is the number of matched queries on that side, including
zero-weight matches. Sum mode removes the division. A linear
combination of the two directions gives a scalar objective. Its
optional pullback accepts a scalar seed. Request either bank's
embedding, candidate bias and query weight gradients independently,
along with the scale and metric gradients. Row diagnostics include
unweighted loss, positive count, best candidate, confidence, positive
mass and first positive rank. Lower row numbers win ties. Statistics
require each bank to fit within 2^24 examples for exact FP32 indices.

The implementation scans each row twice to find peaks and accumulate
shifted probabilities. It retains two partitions per row, including
the positive-only distribution. Reverse mode replays each pair from
each endpoint. The endpoint owner combines incoming and outgoing
derivatives and stores private shared-parameter partials. One fixed
order reduction then produces gradients for the scale and metric.
With bank sizes N and M and feature width D, score evaluation costs
O(NMD) and workspace scales as O((N+M)D). No pair matrix is saved.
The requirement report distinguishes normalization, partition,
embedding transpose and shared-parameter space.

The positive-set derivative uses the separately reduced negative
probability. Uniform-target derivatives use centered exponential
increments near flat rows. A common feature across a row cancels
algebraically in the outgoing embedding derivative. For cosine
normalization the largest coordinate uses an independent sum of
the remaining squares. All results undergo finite FP32 checks
before publication.

```sh
make -j1 -C tests/libs/aigpu_operators contrast-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_contrast/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

The host client compares with a dense independent score matrix,
checks worker invariance and covers optional subsets of the eight
derivatives. The RV64 client runs rectangular multi-positive cosine
training, a strict missing-label failure and diagonal distance
training. The C17 controls also cover tiny differences on large
common scores, weak negatives and dominant normalized coordinates.

## Triplet selection and metric learning

The [triplet interface](../../sw/libs/aigpu_dnn/triplet/native.h)
accepts explicit ordered triples or mines one triple per embedding.
Choose the farthest same-label positive, optionally requiring a
different group, then the closest different-label negative. Semi-hard
selection requires a negative strictly farther than the selected
positive. It can either fall back to the farthest negative or skip
the anchor. Swap compares each negative to both endpoints. Lower
row numbers win ties. The report shows all choices and distances.

A diagonal metric weights absolute or squared coordinate differences.
The Euclidean mode takes the square root after summation and compares
squared norms before any root rounding. An optional smooth unit-vector
projection shares the cosine derivative implementation. The hinge is
inactive at zero. Positive temperature selects a smooth softplus
penalty. Optional per-item weights scale the summands. Average by
available terms or by active terms, or return the unnormalized sum.

The scalar loss can seed derivatives for embeddings, metric, weights
and a shared or per-item margin. Selection and counts remain fixed.
An incidence index links contributing triples to embedding rows in
item order. Each embedding task gathers its own contributions, then
applies the transpose of normalization. Mining never stores a full
pair matrix. Explicit triples avoid a mining pass altogether.

```sh
make -j1 -C tests/libs/aigpu_operators triplet-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_triplet/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

The host compares against a full distance matrix and direct gradient
scatter. The RV64 run includes cross-group semi-hard mining, swapped
distances, four gradients, disabled explicit triples and rollback
on a malformed index.

## Differentiable dynamic time warping

The [alignment API](../../sw/libs/aigpu_dnn/soft_dtw/native.h) takes
two batches of FP32 sequences with a shared feature dimension. It
aligns active lengths from the first frame pair to the last. Each
step advances one stream or both. A diagonal band and optional
binary mask restrict the available cells. The cell cost is a metric-
weighted squared or absolute difference, summed across features.
Advances on only one stream can incur a learned gap penalty for that
stream. Two empty sequences match at zero cost. Other pairs without
a complete path reject the call or contribute zero under the explicit
zero-infinity option.

For positive gamma the cost is the negative, gamma-scaled logarithm
of the partition over all paths. The result may be negative because
several paths contribute. Gamma zero selects the cheapest path and
breaks predecessor ties in the order diagonal, left stream, right
stream. Optional length normalization divides by the sum of active
lengths. Per-example weights apply before returning one loss per
pair, a batch sum or a mean over all pairs.

A forward sweep retains two rows of compensated costs and explicit
reachability. Each soft minimum shifts by the least predecessor and
uses `log1p` for the remaining mass. Alignment and derivative requests
also store the three predecessor probabilities and their entropy per
cell, except for weight-only derivatives which need only the final
cost. A descending sweep transports expected visits through these
conditional distributions. Separate rolling rows collect vertical,
diagonal and horizontal flows. Optional alignment diagnostics show
the unweighted expected visits, or the chosen path in hard mode.

The transpose differentiates both sequences, the metric, both gap
penalties, example weights and positive gamma. The gamma derivative
accumulates negative local entropy weighted by expected visits.
Only the losses accept upstream seeds. Shared parameter reductions
use fixed batch order. Requirements report rolling state, transition
storage, signal gradients and parameter partials separately.

```sh
make -j1 -C tests/libs/aigpu_operators soft_dtw-host native
LD_LIBRARY_PATH="$PWD/sw/runtime" VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python3 -B "$VORTEX_HOME/tests/libs/aigpu_soft_dtw/test_native.py" \
  "$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so" \
  "$PWD/tests/libs/aigpu_operators/kernel.vxbin"
```

The independent Python client enumerates complete paths on tiny
rectangular problems, including uneven lengths, hard ties, masking,
soft alignments and all six gradient arrays. The C17 client checks
the uniform three-path distribution, a weak off-diagonal tail and
failure before publication. RV64 covers both positive gamma and a
hard alignment, plus an invalid active mask.
