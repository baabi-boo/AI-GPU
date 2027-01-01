# Rank compact tables with bounded query batches

The [owner engine](b2_distributed_owner.md) accepts six independent
choices for each operand. A query snapshot, one table tile and their
device transfers retain the supplied storage precision. Each ranking
thread decodes a coordinate when it needs it. The FP32 path and
[scoring rules](b2_distributed_owner.md#ranking-and-numerical-contract)
stay the same.

| Storage | Encoding name | CCL type suffix | NumPy or ml_dtypes | Bytes |
| --- | --- | --- | --- | --- |
| FP32 | f32 | F32 | float32 | 4 |
| FP16 | f16 | F16 | float16 | 2 |
| BF16 | bf16 | BF16 | uint16 bits or bfloat16 | 2 |
| E4M3FN | e4m3fn | E4M3FN | float8_e4m3fn | 1 |
| E5M2 | e5m2 | E5M2 | float8_e5m2 | 1 |
| Signed integer | i8 | I8 | int8 | 1 |

Floating-point storage uses the [shared scalar decoder](../../sw/ccl/include/aigpu/ccl/detail/value.hpp).
The signed INT8 encoding represents integers from −128 through 127.
No scales, zero points or implicit rounding are applied. A uint16
array stores raw BF16 bits. A uint8 array has no implied FP8 type in
the Python API. Install the optional `ml_dtypes` package in the
application environment to use the two distinct FP8 dtypes.
All typed inputs use little-endian storage.

Input validation checks finiteness on the host before a token is
issued or a tile advances. No full matrix is expanded. A successful
scan gives the same ordered rows and scores as the corresponding
exactly widened FP32 operands. This guarantee concerns the supplied
encodings. Quantizing a full-precision catalogue before running a
search can change its best matches.

## A compact scan

Build as in the [owner instructions](b2_distributed_owner.md#build-and-check).
Use a private process per SimX engine and a matching kernel image
from this checkout. The first example runs on the host.

```python
import os
import numpy as np
from aigpu_ccl import owner

queries = np.array([[1, -2, 4], [-1, .5, 2]], dtype=np.float16)
table = np.array([[-1, -1, 3], [2, -3, 1], [1, -3, 0]], dtype=np.int8)
encoding = owner.Encoding.from_dtypes(queries.dtype, table.dtype)
shape = owner.Shape(5, 1, 3, 3, 2, 3, 3, encoding=encoding)

def scan(engine):
    assert engine.typed
    with engine.begin(shape, queries) as pending:
        pending.push(1, table)
        result = pending.finish()
    np.testing.assert_array_equal(result.rows, [[1, 2, 3], [1, 2, 3]])
    np.testing.assert_array_equal(result.scores, [[13, 12, 7], [6.5, -1.5, -2.5]])
    return result

with owner.Engine.host(os.environ["AIGPU_OWNER_LIBRARY"]) as cpu:
    host = scan(cpu)
```

Continue in the same Python session with the simulator environment.

```python
with owner.Engine.simx(os.environ["AIGPU_OWNER_SIMX"], os.environ["AIGPU_OWNER_IMAGE"],
                       block_threads=4) as device:
    measured = scan(device)
    assert measured.entries.tobytes() == host.entries.tobytes()
    assert measured.receipt.upload_bytes == queries.nbytes + table.nbytes + 2 * 40
    assert measured.receipt.download_bytes == 2 * 40 + measured.entries.nbytes
    assert measured.receipt.launches == 1
```

## C17

Pass the `AIGPU_CCL_` constants from
[the C header](../../sw/ccl/include/aigpu/ccl.h) for the query and table
types. The extension adds three exports in `AIGPU_CCL_OWNER_TYPED_1`.

1. `aigpuCclOwnerEstimateTyped` takes the same logical shape and
   plan as the FP32 estimate and two type codes.
2. `aigpuCclOwnerBeginTyped` snapshots an
   `aigpuCclOwnerTypedInput` and binds the query and table types to
   the transaction. The query length counts **bytes**. The two filter
   lengths still count uint64 offsets and uint32 IDs.
3. `aigpuCclOwnerPushTyped` takes the row count, the declared table
   type and a borrowed byte span. The length must exactly match the
   rows times the width times the byte size of a table coordinate.
   A mismatched type is rejected even when its byte size agrees.

The two matrix buffers passed to these calls can be unaligned.
Filters, structs and output arrays retain normal C alignment. Call
`Inspect`, `Finish` and `Cancel` as for an FP32 scan. A table
declared FP32 also accepts the original FP32 `Push` call. The base
API retains its symbol versions, structure layouts and element counts.
See the [C17 example](../../tests/ccl/owner/typed.c).

The Python binding checks for all three symbols. An original FP32
library can still score FP32 requests. A compact request requires
the extension. A legacy kernel image recognizes only the FP32
dispatch tag. When it skips a compact job, final readback detects
the missing cursor progress and aborts the scan. Cancel that token
and reopen with the correct image. Capability checks provide no
authentication of libraries or images.

## Choose ordered query windows

A batch may exceed the engine's per-scan product limit even when a
smaller query matrix fits. When transfers matter, favor fewer table
passes. Use `owner.schedule` for complete in-memory matrices or
aligned C-contiguous NumPy views over read-only mappings.

```python
import os
import numpy as np
from aigpu_ccl import owner

rng = np.random.default_rng(78)
queries = rng.normal(size=(7, 8)).astype(np.float16)
table = rng.integers(-128, 128, (9, 8), dtype=np.int8)
offsets = np.array([0, 1, 2, 2, 5, 7, 8, 10], dtype=np.uint64)
denied = np.array([0, 9, 0, 2, 4, 1, 5, 6, 3, 10], dtype=np.uint32)
shape = owner.Shape(11, 1, 9, 8, 7, 3, 9, metric="cosine", exclusions=10,
                    encoding=owner.Encoding("f16", "i8"))
limits = owner.Limits(device_bytes=360)
with owner.Engine.simx(os.environ["AIGPU_OWNER_SIMX"], os.environ["AIGPU_OWNER_IMAGE"],
                       block_threads=4, limits=limits) as engine:
    plan = owner.schedule(engine, shape, offsets=offsets)
    traffic = plan.traffic()
    assert (traffic.passes, traffic.max_pushes) == (3, 2)
    assert (traffic.launches, traffic.issued_threads) == (4, 16)
    sent = received = 0
    for window, result in plan.replay(engine, queries, table,
                                      offsets=offsets, exclusions=denied):
        print(window.first, window.stop, result.rows)
        sent += result.receipt.upload_bytes
        received += result.receipt.download_bytes
    assert sent == traffic.upload_bytes == 648
    assert received == traffic.download_bytes == 616
```

The schedule preserves query order. Its windows cover consecutive
query intervals and include the exact boundary offsets for exclusion
IDs. Each window scans the full owner if it has queries and the owner
has nonpadding rows. A zero-query matrix has a single empty window.
Owners with only padding or no rows take no table passes. Normal
validation still applies to the queries and filter lists.

For any fixed tile height, removing queries from either end of an
admissible window cannot increase an array charge or a product
count. The solver takes the longest legal prefix repeatedly. After
each step it has covered at least as many queries as any other
ordered partition of that length. With one row per tile this gives
the minimum number of windows. Raising a common tile height cannot
add legal partitions. A binary search therefore finds the largest
common height at the same minimum window count. The solver then
widens each tile independently where budget remains.

On an active owner that minimizes table passes first and the maximum
number of pushes in any pass second. It does not optimize total
launch count or elapsed time. The constraints are logical array
budgets and product counts. There is no model of allocator failures
or competing users. `Scheduling` supplies four additional limits.

- `passes` bounds the number of retained query windows.
- `probes` bounds planning attempts to admit a particular interval
  and tile height. Exhaustion raises a resource error.
- `reply_bytes` bounds the returned NumPy candidate records for one
  window. These are in addition to the engine's own result buffer.
- `offset_bytes` bounds the temporary rebased uint64 offsets for a
  window with exclusion IDs. Unfiltered windows use no such buffer.

The traffic report counts every complete table pass. Each active
SimX window uploads its query bytes, table bytes, four bytes per
exclusion ID and 40 cursor bytes per query. It downloads 40 cursor
bytes per query and 16 bytes per reply slot. Peaks are per-window
charges. Caller-owned arrays, Python objects and retained earlier
results are outside these limits.

Replay validates shape, filter boundaries, engine configuration and
each admission before the first yield. It checks actual coordinates
and individual exclusion lists when each scan begins or advances.
Keep all input arrays unchanged during iteration. Each yield retires
that token and returns an independent result. A later failure can
leave earlier results already delivered. To reuse a schedule on new
data, preserve the window boundaries and exclusion counts. Replan
for optimal partitioning when list lengths change.

## Verification

Use the configured test commands in
[the engine guide](b2_distributed_owner.md#build-and-check).
Set `AIGPU_TEST_ML_DTYPES=1` for the extended Python precision matrix.
An original FP32 library and original RV64 image, if available, can
be supplied in `AIGPU_OWNER_V1_LIBRARY` and `AIGPU_OWNER_V1_IMAGE`
to exercise compatibility.

The C++ tests check every compact code against independently decoded
values, including signed zero, subnormals, nonfinite codes and INT8
endpoints. The C17 client runs all 36 type pairs. The
[typed oracle](../../tests/ccl/owner/typed_oracle.py) uses exact
rational products and full sorting. The
[partition suite](../../tests/ccl/owner/partition.py) enumerates every
ordered cut for small cases and checks replay, delayed input errors,
limits and actual simulator traffic.
