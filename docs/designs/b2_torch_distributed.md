# PyTorch process groups for local B2 training

This optional backend runs PyTorch collectives over the
[B2 collective library](b2_distributed.md). One Linux process owns
one rank. Each pair of local ranks communicates over connected Unix
stream sockets. Tensor movement and arithmetic take place on the host,
including for the [logical PyTorch devices](b2_torch.md). The backend
does not implicitly enter a simulator, use hardware DMA, or launch
remote workers.

## Start a group

In a configured build tree, set `SRC` to the checkout path. Use the
PyTorch installation and plugin from the device build instructions.
The CCL Python module needs NumPy and the distributed native library.

```sh
make -j1 -C sw/ccl/capi DISTRIBUTED=1
export PYTHONPATH="$SRC/sw/ccl/python:$SRC/python:$SRC/compiler:$SRC"
export AIGPU_CCL_LIBRARY="$PWD/sw/ccl/capi/obj/release-dist/libaigpu_ccl_dist.so"
export AIGPU_TORCH_PLUGIN="$PWD/torch-plugin/libaigpu_torch.so"
```

The following program runs once in each of two fresh processes under
a local launcher. Use a new, private shared path every time. Do not
reuse an existing file as the rendezvous. Both workers must use the
same backend, size and library build. Start workers with `spawn`, never
with an inherited parent process group.

```python
from datetime import timedelta
import torch
import torch.distributed as dist
import aigpu_torch
from aigpu_torch import distributed as b2

def train_rank(rank, path):
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    b2.register()
    dist.init_process_group(
        "aigpu", store=dist.FileStore(path, 2), world_size=2, rank=rank,
        timeout=timedelta(seconds=60), pg_options=b2.Settings(history=8),
    )
    try:
        value = torch.full((2,), rank + 1., device=f"aigpu:{rank}")
        job = dist.all_reduce(value, async_op=True)
        job.wait()
        torch.testing.assert_close(value.cpu(), torch.tensor([3., 3.]))
        print(dist.group.WORLD.stats())
    finally:
        dist.destroy_process_group()
```

Use a trusted Store shared only with the participating processes. It
carries local listener advertisements. Each rank creates a fresh
abstract Unix stream address and random epoch. Higher ranks connect
to lower ranks and send their rank, target, size and both epochs.
Both endpoints verify peer PID and effective user ID using Linux
peer credentials. Workers must share the same network and PID
namespaces. These consistency checks assume trusted participants.
Each rank hands one connected descriptor per peer to a CCL session.
The session duplicates the descriptors before Python closes its copies.
A rendezvous barrier completes before any tensor commands can run.

`init_process_group` supplies the timeout, overriding the one in
`pg_options`. Use `distributed.local(size, settings=...)` as a context
manager to exercise rank methods directly with host threads without a
global process group. Do not share a CCL session with another user.
The process group closes it at shutdown.

## Operations

| PyTorch operation | B2 behavior |
|---|---|
| `barrier` | Synchronize the ordered group after prior work |
| `all_reduce` and `reduce` | Elementwise arithmetic on equal shapes, with root-only publication for reduce |
| `broadcast` | Copy one root tensor to every rank |
| `gather`, `scatter` and `all_gather` | Route a list of tensors in rank order, with per-rank shape agreement |
| `all_gather_into_tensor` | Stack or concatenate equal-sized contributions along the first dimension |
| `reduce_scatter` and `reduce_scatter_tensor` | Reduce corresponding input blocks to each destination |
| `all_to_all` and `all_to_all_single` | Transpose the source-destination grid, including zero-length and uneven splits |

The group also implements coalesced all-reduce, all-gather and
reduce-scatter methods. All ranks must enter the same operation
and variant, with the same root, reduction, reduction window and
number of entries. A metadata round compares the dtype and **shape**
of every corresponding source and destination. A group cannot combine
two different shapes merely because they carry the same byte count.
One entry uses one device per rank. Device ordinals can differ
across ranks. Root-only operands must be omitted elsewhere.

Dense strided destinations may be permuted or sliced. Keep each
destination's entire address span disjoint from other destinations.
In-place source and destination aliases are staged before publication.
The binding rejects overlapping writes, inappropriate inference tensors,
sparse tensors and invalid partitions. It supports bool, uint8, signed
8/16/32/64 bit integers, FP16, BF16, FP32, FP64, complex64, complex128
and E4M3FN and E5M2 movement. Cast FP8 before reducing it.

Finite FP16, BF16 and FP32 reductions use CCL arithmetic within
conservative magnitude bounds. Irregular values including infinities,
possible overflow and the other arithmetic types use a rank-ordered
CCL gather in bounded windows followed by PyTorch CPU arithmetic.
This preserves modular integer addition, integer bitwise operations
and the overflow information needed for loss scaling. Floating results
can vary by reduction order and rounding. Averages require floating
or complex inputs. Min and max exclude complex numbers.

## Point-to-point transfers

Use `dist.isend`, `dist.irecv`, `dist.batch_isend_irecv` or their
blocking counterparts. One pair can communicate without requiring
the participation of any other rank. Each directed pair and tag gets
its own lazily opened two-rank CCL session. Tensor data travels over
that session. The Store carries offer counts and connection metadata.
Each FIFO has its own sequence space independent of group collectives.
The two participants agree on source, target, tag, ordinal, dtype and
shape at the process-group boundary before either publishes data.
PyTorch 2.9.1 converts complex tensors to real views before calling
the group, so a complex vector and a matching two-column real matrix
can have the same transfer signature. Tags range from zero to 2³¹−1.
Use the asynchronous operations for loopback.

Omit the source on a receive to accept any rank offering the matching
tag. `recv` returns the sender's global rank. After an asynchronous
receive, `work.source_rank()` returns the rank inside the group. The
matcher considers posted receives in order and rotates between eligible
senders. A new offer cannot bypass an earlier compatible receive. The
matcher checks active offers about every five milliseconds while a
receive is outstanding. Keep the Store available until group shutdown.
If constructing `ProcessGroupAIGPU` directly, provide a shared Store
with a fresh prefix to use these operations.

`peer_channels` defaults to 32 directional channels per rank. Each
distinct route retains its worker, socket and at most two cached
programs until shutdown. Reuse tags within the bound. A loopback
route consumes two channels. Set the limit to zero to disable peer
traffic. `pending` bounds the peer queue separately from collectives.
`peer_stats()` reports operations and transport bytes separately,
and `peer_history()` holds the most recent transfer records. Traffic
includes returned CCL reports for the operation and excludes connection
setup and Store probes. The peer timeout starts at admission, including
time waiting for the other endpoint. Order dependent work explicitly
across different channels and collectives. Wait before reading or
reusing the tensor, including after an asynchronous send. A group
barrier does not drain peer traffic.

## Progress and limits

One worker per rank processes commands in submission order. `Work`
supports `wait`, `result`, `get_future` and completion queries. A
positive wait timeout limits only the caller's wait. The command
stays live. Wait for successful completion before accessing its buffers
or changing storage. Future callbacks must be short, must not wait
on later work and may not submit or shut down from the progress
thread. Calls through the low-level backend do not record an autograd
graph for communications.

`Settings.tensor_bytes` limits the sum of input and output bytes
per command. It is not an allocation ceiling. CPU staging, intermediate
CCL arrays, reduction windows and destination temporaries use additional
storage. CCL packet, agreement and gathered-record bounds apply
independently. `pending` limits admitted work, `history` bounds recent
observations, and `cache_entries` and `manifest_bytes` bound the local
program cache. `stats()` reports rank-local submission, completion,
failure, traffic and cache counts. `history()` includes queue time,
execution time and traffic from returned CCL reports. A failed call
can send or receive additional bytes before raising an exception.
These times measure host work.

The worker checks a monotonic deadline between CCL calls. A CCL
operation can have separate metadata and tensor rounds, each with
its own timeout. Queue residence and CPU staging are not preempted.
If a rank rejects a collective, it aborts its session to wake waiting
peers. Peer failure, command timeout or a limit error requires creating
a new group. All entries are staged and every participant must enter
a final barrier before the worker copies results into the original
tensors. A failing application or copy during publication cannot be
rolled back across processes. Never use failed results.

## Reproduce

```sh
export PYTHONPATH="$SRC/tests/python/aigpu_torch:$PYTHONPATH"
python -X faulthandler -W error -m unittest -v test_distributed_reductions test_distributed_moves test_distributed_errors test_distributed_peers
python -X faulthandler "$SRC/tests/python/aigpu_torch/distributed_roundtrip.py"
```

The threaded checks include partial failure, whole-command shape
agreement, empty output ranks, non-contiguous storage, asynchronous
callbacks, bidirectional rings, wildcard ordering and cancellation.
The separate-process script checks tagged transfers and uses
`DistributedDataParallel`, rank-dependent initialization, two
microbatches per rank with `no_sync` and momentum SGD. It compares
each gradient, updated parameter and momentum tensor to a full-batch
CPU PyTorch reference. The reference loss is printed separately.
PyTorch's built-in DDP timer may warn that only CPU and CUDA have
timing statistics. The logical device test makes no performance claim.
