# Exact ranking on one table owner

[This library](../../sw/ccl/owner) selects the best items on a consecutive
range of global row IDs. Use it to score one shard of an embedding
table, to stream a larger table from storage, or to check a partition's
candidate list before a distributed merge. The caller owns the table.
A scan copies the query vectors and exclusion lists once, then consumes
row tiles in order. There is no dense matrix of pairwise scores.
For reduced-precision inputs and workloads larger than one scan,
see [typed storage and query scheduling](b2_distributed_owner_typed.md).

The portable C++ backend and the optional RV64 SimX kernel share the
same accumulator, filter cursor and selection algorithm. The simulator
executes one query per device thread. Queries, exclusions, cursors and
selected candidates stay resident between launches. The host uploads
each tile into a reusable buffer. It reads back the final cursors and
candidates, validates them and releases the resident buffers. Each
backend requires explicit selection. The simulator path exercises the
[Vortex2 queue adapter](b2_runtime.md#native-vortex2-queues) on the B2
tile configuration. No hardware throughput or RTL equivalence follows
from this test.

## Build and check

Set `SRC` to the checkout and work in a configured Linux build
directory. A host build requires C++17. The Python tests additionally
need Python 3.10 or newer and NumPy on a little-endian 64-bit host.
Neither a process group nor a separate CCL library is required.

```sh
make -j1 -C tests/ccl/owner check-host check-python
make -j1 -C tests/ccl/owner check-host SANITIZE=address,undefined
make -j1 -C tests/ccl/owner check-host SANITIZE=thread
export AIGPU_OWNER_LIBRARY="$PWD/sw/ccl/owner/obj/release/libaigpu_ccl_owner.so"
export PYTHONPATH="$SRC/sw/ccl/python:$PYTHONPATH"
```

For the simulator, use an RV64 `aigpu-b2-tile` build with its matching
kernel and runtime. To share previously built libraries, set
`VORTEX_KN_PATH` to their `sw/kernel` directory and `VORTEX_RT_LIB` to
their `sw/runtime` directory and omit the first two commands below.

```sh
make -j1 -C sw/kernel
make -j1 -C sw/runtime stub simx
make -j1 -C tests/ccl/owner check-native check-python-simx
export AIGPU_OWNER_SIMX="$PWD/sw/ccl/owner/obj/release-simx/libaigpu_ccl_owner.so"
export AIGPU_OWNER_IMAGE="$PWD/tests/ccl/owner/kernel.vxbin"
export VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank
export LD_LIBRARY_PATH="${VORTEX_RT_LIB:-$PWD/sw/runtime}:$LD_LIBRARY_PATH"
```

Use trusted, matching shared libraries and the image built from
[owner_kernel.cpp](../../sw/ccl/owner/owner_kernel.cpp). The
simulator build also supports host selection. Build just a library
with `make -j1 -C sw/ccl/owner` or add `NATIVE=1` for the simulator
build with matching runtime libraries already available.

## Python

```python
import os
import numpy as np
from aigpu_ccl.owner import Engine, Shape

queries = np.array([[1, 0], [0, 1]], dtype="f4")
catalog = np.array([[2, 0], [0, 1], [9, 9], [-1, 3], [0, 1]], dtype="f4")
shape = Shape(rows=12, first=3, owned=5, width=2, queries=2, k=3,
              tile=3, metric="dot", padding=5, exclusions=3)
offsets = np.array([0, 1, 3], dtype="u8")
excluded = np.array([7, 3, 6], dtype="u4")

def rank(engine):
    print(engine.estimate(shape))
    with engine.begin(shape, queries, offsets=offsets, exclusions=excluded) as scan:
        scan.push(3, catalog[:2])
        assert scan.inspect().next == 5
        scan.push(5, catalog[2:])
        result = scan.finish()
    np.testing.assert_array_equal(result.rows, [[3, 4, 6], [4, 7, -1]])
    np.testing.assert_array_equal(result.scores, [[2, 0, -1], [1, 1, -np.inf]])
    print(result.receipt)
    return result

with Engine.host(os.environ["AIGPU_OWNER_LIBRARY"]) as engine:
    host = rank(engine)
```

With the simulator environment set, continue using the same inputs.

```python
with Engine.simx(os.environ["AIGPU_OWNER_SIMX"], os.environ["AIGPU_OWNER_IMAGE"],
                 block_threads=4) as engine:
    native = rank(engine)
assert native.entries.tobytes() == host.entries.tobytes()
assert native.receipt.launches == 2
assert native.receipt.issued_threads == 8
```

Inputs must be aligned, C-contiguous arrays of the indicated dtype.
The filters are optional only when there are no exclusions. Otherwise
provide both arrays. The offsets partition one flat array of global
IDs, start at zero and end at the exact exclusion count. IDs for each
query must be strictly increasing and omit the padding ID. They may
refer to any other global row, including rows outside this shard.
The query and tile matrices default to FP32. Every coordinate must
be finite, even for padding.
The caller must maintain a consistent table version across all tiles.

The scan accepts shorter tiles than the maximum in its plan. When
`scan_rows` is positive, submit exactly that many rows starting at
`first`. Include the padding row. A query batch of size zero, an idle
owner or a shard containing only padding requires no pushes. The
library still validates every query and exclusion supplied at begin.
The result is an independent query-major NumPy record array. Its
`rows` and `scores` views share storage with `entries`.

## C17 and lifetime

Include [aigpu/ccl/owner.h](../../sw/ccl/include/aigpu/ccl/owner.h)
and link `-laigpu_ccl_owner` from the chosen build. The twelve base
entry points and three [typed calls](b2_distributed_owner_typed.md#c17)
use the status codes from
[aigpu/ccl.h](../../sw/ccl/include/aigpu/ccl.h) and have their own
registry. Use neither a CCL communicator nor a runtime handle in
place of an owner handle. See the [C17 client](../../tests/ccl/owner/client.c)
for a complete example.

1. Check `Version` against `AIGPU_CCL_OWNER_VERSION` and the desired
   bit in `Backends`. Call `Defaults` with one backend, adjust budgets
   or the trusted SimX image path and open the engine. Capabilities
   are checked on `Open`. A second simultaneous simulator open fails.
2. Zero-initialize the shape, set `struct_size` and dimensions and
   use `AIGPU_CCL_OWNER_NO_PADDING` if there is no reserved row. Use
   `Estimate` for the exact reply count and admitted array sizes.
3. `Begin` snapshots the input and issues a token scoped to the
   engine. Each `Push` is synchronous, so its storage may be reused
   upon return. Supply valid pointers, extents and alignment for the
   entire call. Avoid concurrent writes to any submitted array.
4. `Inspect` reports the next expected row, remaining row count,
   successful pushes and abort flag. Tile input errors leave a
   healthy prefix available for retry. Failure after starting tile
   execution or final readback aborts the scan. `Cancel` discards a
   healthy or aborted scan.
5. `Finish` requires exact candidate capacity and disjoint reply and
   receipt buffers. It consumes the token on success. An empty result
   permits a null reply. The receipt is required. An incomplete scan
   or a wrong output size can be corrected and retried.
6. `Close` retires the engine and discards any remaining scan.
   A C call admitted before a concurrent close may still finish using
   its own retained reference. Synchronize callers before reopening
   the simulator or unloading a library.

Check the returned status of every fallible operation. A failure leaves
a thread-local message available through `LastError` until the next
status-returning call on that thread. Python converts these statuses
to `aigpu_ccl.CollectiveError`. Python context exit closes the engine
or cancels an incomplete scan. The owners cannot be copied or passed
between processes. Use one active scan per engine, and a dedicated
process per SimX device. Avoid simultaneous use of other Vortex
clients or independently loaded copies of a native library within
that process. Calls wait for backend completion. Use an external
process deadline for a potentially stalled simulator.

## Ranking and numerical contract

For dot ranking, multiply the two 24-bit significands of each finite
FP32 pair and accumulate the signed products in units of 2^-298. The
positive and negative partial sums each use ten unsigned 64-bit words.
A product needs at most 554 bits, and the admitted width is below
2^31. Subtract the smaller sum and round once to binary64, nearest
with ties to even. Exact cancellation yields positive zero. All
nonzero multiples in range are normal binary64 values.

Cosine ranking uses the same accumulator for the two sums of squares.
Take a binary64 square root of each rounded sum. Divide the rounded
dot product by the binary64 product of these lengths and clamp to
[-1, 1]. If either length is zero the score is zero. Use the default
IEEE rounding mode on the host. Query lengths persist across tiles.

Return the highest scores, breaking ties by smaller global ID. The
capacity per query is the lesser of `k` and the number of nonpadding
rows on this shard. A weakest-first heap retains this many candidates
per query and sorts them on the last tile. Exclusions can leave
unused slots, marked with row −1 and score −∞. The host validates
the order, uniqueness, row membership, exclusions, score range and
unused suffix before publishing a result. It cross-checks cursor and
traffic counters without recomputing every returned score.

## Budgets and counters

The catalogue size and width are positive and bounded by `INT32_MAX`.
Depth is in 1 through the lesser of 65,536 and the catalogue size.
Maximum tile size is 2^20 rows. A scan accepts up to 2^24 queries and
2^27 total exclusion IDs. The default coordinate budget is 2^26 and
can be raised to 2^40. It limits the pre-filter product of query count,
scanned rows and width. Additional norm computations are counted
separately. The host and SimX array budgets default to 256 MiB each
and are bounded by 4 GiB. A host-only configuration has zero device
budget. In Python pass `Limits(device_bytes=0, ...)` for a customized
host budget.

The storage limits cover logical active arrays. Host storage includes
query and exclusion snapshots, cursor and bound records, reply storage
and the larger of duplicate-check scratch and peak transfer staging.
Device storage includes the resident inputs, cursors, heaps and one
maximum tile. The limits exclude caller arrays, the kernel image and
arguments, queues, allocator overhead, runtime bookkeeping and process
overhead. Allocation may still fail if less memory is available.

The receipt counts coordinate products after filtering, additional
squares, filtered and considered rows across queries, candidates that
replaced a full heap's weakest item, retained rows and unused slots.
The simulator also reports payload traffic, launches and logical
issued threads, including tail threads outside the query range. These
counts exclude driver and argument traffic. `execution_ns` measures
host steady-clock time inside successful pushes from the start of
backend processing through completion, including each simulator tile
upload and wait. Initial transfers, final downloads, host validation
and caller-side packing lie outside that interval.

## Verification scope

The C++ tests exercise cross-limb carries, ties, subnormal inputs,
repeatable ordering, rejected readbacks, concurrent calls and budgets.
The C17 client checks both implementations, cancellation, stale tokens,
padding, empty scans and ill-formed requests. The optional native
comparison uses deterministic finite FP32 bit patterns with different
host and simulated tile boundaries and checks every candidate bit.
The Python [oracle](../../tests/ccl/owner/oracle.py) uses exact rational
products and an independent full sort. Its SimX test runs only with an
explicit image.
