# Reading a rectangle from a checkpoint

`aigpu_sdk.weights.open_weights` opens a local safetensors file or a
Hugging Face shard index. In a transposed or bit-packed matrix, a small
group of logical output rows can occupy a column range across many rows
on disk. Use the matrix methods to load those columns into one contiguous
buffer. The original row-range methods still read complete physical rows.

## Read columns of a transposed matrix

Run from a configured build with `$SRC/python` on `PYTHONPATH` and
NumPy installed. The example stores four input rows by six outputs,
then reads a slice of just one output column under a 12-byte limit.

```python
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from aigpu_sdk.safetensors_io import write_safetensors
from aigpu_sdk.weights import WeightLimits, open_weights

with TemporaryDirectory() as folder:
    path = Path(folder) / "model.safetensors"
    data = np.arange(24, dtype="<i4").reshape(4, 6)
    write_safetensors(path, {"proj": ("I32", data.shape, data.tobytes())})
    with open_weights(path, limits=WeightLimits(max_read=12)) as store:
        bounds = dict(rows=(1, 4), columns=(2, 3))
        area = store.matrix_region("proj", **bounds)
        assert area.stride == 24 and area.nbytes == 12
        assert list(area.spans()) == [(area.offset + 24 * r, 4) for r in range(3)]
        column = store.matrix_array("proj", **bounds)
        assert column.tolist() == [[8], [14], [20]]
        assert store.matrix_raw("proj", **bounds) == data[1:4, 2:3].tobytes()
```

## Bounds and ownership

Both ranges are half-open pairs of ordinary integers. Omitting either
range selects its full axis. Empty ranges are valid. Negative or reversed
ranges, out-of-bounds endpoints and nonmatrix tensors are rejected.

- `matrix_region` returns immutable metadata. Its `offset` and `spans()`
  use absolute byte positions in the named shard, including the header.
  The stride is the spacing between physical row starts. The packed
  `nbytes` excludes unselected columns. Empty selections have no spans.
  A contiguous rectangle has one span.
- `matrix_raw` returns row-major encoded bytes with gaps removed.
  `matrix_array` returns an independent writable NumPy array. BF16 and
  E4M3FN widen to FP32. I32 preserves signed packed words, including
  their top bit. Only selected boolean bytes are checked for validity.
- `max_read` applies to encoded bytes and, for array reads, also to
  `array_bytes` after any widening. Each output must fit the limit.
  An encoded staging buffer and a decoded result can coexist. This
  bound is per buffer. Filesystem read-ahead and Python allocation
  overhead can affect actual I/O and memory use.
- Each payload read checks the same regular file before and after reading. A
  strided read uses one descriptor and seeks between selected runs.
  A replaced or changed file raises an error. Keep all shards and
  directories private and immutable for the lifetime of a store.

From the configured build, exercise all supported formats, zero extents,
replacement, truncation, malformed ranges, byte limits and sharding.

```sh
python3 -B -W error -m unittest discover -s "$SRC/tests/python/sdk" -p 'test_weight*.py'
```
