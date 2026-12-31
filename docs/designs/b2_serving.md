# B2 serving

The [Wave 30 plan](../project/b2-commercial-master-plan.md) calls for a
serving stack. This page describes the implemented interfaces and their
test boundaries. The NumPy implementation executes on the host. Its
numbers do not establish accelerator throughput, board measurements or
end-to-end qualification.

## Paged grouped-query attention

Run from a configured build with `SRC` set to the source checkout.

```sh
export PYTHONPATH="$SRC/python:$SRC/compiler:$SRC"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python3 -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p 'test_*.py'
```

The following example publishes a two-token prefix across requests. A
cache has one scheduler owner. One batch holds a reservation while the
model visits its layers. The context manager commits on success and rolls
back if a layer is missing or the body raises an exception.

```python
import numpy as np
from aigpu_serve import Cache, Geometry, attend_batch

geo = Geometry(layers=1, heads=2, key_width=8, value_width=4, page_size=2)
with Cache(geo, pages=8, vocab=64, context=16, prefix_pages=4) as cache:
    cache.create("q1", namespace="weights-A")
    with cache.begin({"q1": [17, 19, 31]}) as batch:
        q = np.ones((3, 4, 8), np.float32)
        k = np.zeros((3, 2, 8), np.float32)
        v = np.arange(24, dtype=np.float32).reshape(3, 2, 4)
        batch.write_batch(0, k, v)
        out, costs = attend_batch(q, batch, 0)
        assert out.shape == (3, 4, 4)
        assert out[2, 0, 0] == 8
    cache.release("q1", publish=True)
    ready = cache.create("q2", [17, 19, 33], namespace="weights-A")
    assert ready == 2
    cache.audit()
```

### Storage and ownership

`Geometry` specifies separate key and value widths and is constant across
layers. `Capacity.plan` accounts for the arena bytes and an explicit guard.
Model weights, Python objects, accelerator workspace, snapshots and
trigonometric tables require separate budgets. A slot stores one key and
one value vector per KV head per layer. Formats are FP32, FP16, BF16
(round to nearest even), or symmetric INT8 with separate FP32 scales
per vector. Zero vectors use a scale of one. Reading a tile widens only
that tile. Writes reject nonfinite values and overflow.

Page handles contain a slot and generation. The pool counts references
from live sequences, prefix entries and outstanding reservations.
`Cache.audit` reconciles all owners with that ledger, the free list and
the radix tree. The cache permits one append transaction at a time.
Readers of a committed sequence see its old length until commit. A
reservation can read a layer only after supplying it for the complete
suffix of that sequence. Batch packing follows the input mapping order.
Growth into a shared partial page first copies the visible portion.
The full batch must fit including any such copies. A failed reservation
can evict reusable prefixes, but leaves live sequences intact.

`fork` shares all covered pages. `truncate` releases whole discarded pages
and shortens the logical tail. `spill` makes a detached host checkpoint,
zeroes unused slots and releases the sequence. `restore` validates geometry,
namespace if supplied, shapes, types and scales before publishing the new
page table. A checkpoint is trusted local model state. Do not accept
checkpoints from clients. `View.tiles` yields borrowed arrays that must be
consumed before the next mutation. `materialize` and `gather` return
detached arrays with a caller-configurable byte limit.

The prefix radix tree uses full pages of token IDs as edges. Lookups
normally leave the last prompt token for logits. The caller must
separate different model revisions, adapters, positional bases and
security domains by namespace. A shared name asserts identical KV values
for the same input prefix. Reuse is invalid for noncausal history or
request-dependent masks. Least recently used leaves lose their index
references first. Evicting the last prefix reference to an active page
does not release its live sequence reference.

### Computation and validation

Query heads form contiguous groups per KV head. `attend` tiles queries
and streams intersecting pages while maintaining per-row maxima, mass and
weighted sums in FP64. It supports causal or bidirectional windows,
retained initial positions, ALiBi, soft caps, boolean and additive masks
and independently merged key partitions. Fully masked rows have a zero
output and negative-infinite log partition. The score limit bounds the
number of elements in a score tile. It does not bound all NumPy
temporaries or an optional user-supplied dense mask.

`Rotary` stores a bounded set of FP32 sin/cos chunks. It supports split
and interleaved pairs, partial rotary dimensions, linear interpolation,
Llama 3 scaling, YaRN and fixed-target dynamic NTK scaling. The dynamic
basis uses the configured maximum context for every page. Reinitializing
that basis requires invalidating earlier entries.

Tests compare paged attention to a scalar loop oracle, including
non-contiguous physical pages, differential masks, mixed head widths and
empty rows. Other checks exercise 600 randomized ownership operations,
prefix reuse across namespaces, failure rollback, stale views, overflow,
checkpoint restore and frequency transforms against complex arithmetic.
