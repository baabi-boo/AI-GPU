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
