# B2 PyTorch device and execution contract

The opt-in `aigpu_torch` module uses PyTorch's process-wide PrivateUse1
dispatch slot. Its allocator, reference kernels and transfers execute
synchronously on the **host**. The logical ordinals are separate budgets,
stream selections and generator states in one process. Device discovery
here says nothing about physical accelerators. There is no simulator
launch simply from moving a tensor to `aigpu`.

## Build and load

Use Linux with a C++17 compiler, Python 3.11+ and a compatible PyTorch
installation with development headers. The exercised combination is
x86-64 Linux, GCC 14, Python 3.12 and PyTorch 2.9.1+cpu. The plugin uses
internal ATen interfaces. Rebuild for a different installation.

From a [configured build directory](../project/developer-guide.md), set
`SRC` to the absolute path of the checkout. Keep all generated objects
outside that checkout.

```sh
export PYTHONPATH="$SRC/python:$SRC/compiler:$SRC"
python -m aigpu_torch.build --output "$PWD/torch-plugin"
export AIGPU_TORCH_PLUGIN="$PWD/torch-plugin/libaigpu_torch.so"
```

The builder compiles serially under an exclusive directory lock. It
tracks the compiler, flags, PyTorch version, C++ ABI, installation path
and content hashes of the translation units, project headers, objects and
linked library. Rebuilding rechecks hashes and replaces the library only
after a successful link. System includes and PyTorch headers are treated
as part of the toolchain. Use `--force` after an in-place toolchain
change. `--mode debug` builds with symbols into a separate object directory
and updates the same plugin. The JSON report records reuse and link status.

Load only trusted local libraries. The sibling `aigpu_torch.json` file
lets the loader detect accidental changes to a standard build, including
a different PyTorch version, machine, ABI or library hash. It is no
authenticity guarantee. Loading machine code and registering a dispatch
slot are permanent for that process. Do not rebuild a live plugin in use,
load another backend for the same slot, or use device state inherited
through `fork`. Use fresh processes with `spawn`. Python entry points check
the process ID. A failed load may require a new Python process.

```python
import torch
import aigpu_torch

cfg = aigpu_torch.register(devices=2, memory_bytes=1 << 25)
x = torch.arange(20, dtype=torch.float32).reshape(4, 5)
y = x.t().to("aigpu")
v = y[1:4, 1:3]
v.fill_(3.)
x.t()[1:4, 1:3].fill_(3.)
torch.testing.assert_close(y.cpu(), x.t())
with torch.aigpu.device(1):
    other = y.to("aigpu")
    assert other.device == torch.device("aigpu:1")
    print(torch.aigpu.get_device_properties().as_record())
    print(torch.aigpu.memory_stats(), torch.aigpu.counters())
```

Import alone leaves the slot unclaimed. The caller can also pass an
absolute library path as the first argument of `register`. Repeating
registration with identical arguments returns the existing configuration.
A different configuration, invalid path or prior PrivateUse1 rename is
rejected. Select one to eight ordinals. Each starts with the supplied
byte limit, defaulting to 1 GiB.

## Allocation, movement and aliasing

Strided, real and integral tensors support basic creation, scalar fill,
`copy_`, CPU and cross-ordinal movement, `view`, `as_strided`, `unfold`,
storage binding and resizing. Tensor copies use ATen's host dtype
conversion and broadcasting semantics. Float8 storage can be transported
bit-for-bit. The available arithmetic depends on the operator and dtype.
Only explicit PrivateUse1 kernels and applicable PyTorch composites are
available. No catch-all dispatch handler is installed.

A storage allocation is charged once irrespective of aliases. Zero-byte
storage incurs no charge. A live address range is validated before host
access. A smaller storage can invalidate an existing view, in which case
attempting to read it fails. Overlapping writes and partial overlap of
contiguous copies are rejected as in ATen. Shared-storage copies with
nontrivial strides use a snapshot. Mutating an allocation or resizing
storage concurrently with an access requires caller synchronization.

Growth allocates the replacement before releasing the old block. Both
must fit the limit. Denial leaves the old data, extents and views usable.
`torch.aigpu.set_memory_limit(nbytes, device)` cannot lower the budget
below charged bytes. `memory_stats` reports current and peak allocated
bytes and blocks, successful allocations, releases and denials. The
allocator has no idle cache. Temporary CPU tensors, Python objects and
external library workspaces are outside this budget. Checkpoints created
by `torch.save` preserve shared storage and strides through
`torch.load(..., weights_only=True)`. Use `map_location="cpu"` to inspect
on a CPU.

## Ordering, randomness and observability

The active device and active stream per ordinal are thread-local.
`torch.aigpu.device` and `torch.aigpu.stream` restore prior selections at
scope exit. Only normal stream priority is implemented. Streams identify
synchronous submission contexts. They do not schedule work or serialize
other host threads. A nonblocking copy hint is counted and completes
before returning. Event times use host steady-clock milliseconds and have
no relationship to hardware cycle counts.

```python
with torch.aigpu.stream(torch.aigpu.Stream(1)) as stream:
    start = torch.aigpu.Event(enable_timing=True)
    stop = torch.aigpu.Event(enable_timing=True)
    start.record(stream)
    torch.aigpu.manual_seed(47)
    state = torch.aigpu.get_rng_state()
    first = torch.randn(7, device="aigpu")
    torch.aigpu.set_rng_state(state)
    again = torch.randn(7, device="aigpu")
    stop.record(stream)
    assert torch.equal(first.cpu(), again.cpu())
    assert start.elapsed_time(stop) >= 0
```

Each default and explicit generator owns a separate CPU MT19937 state.
The reference operations cover uniform, normal, exponential, integer
and Bernoulli draws. Explicit generators must match the target ordinal.
Counter offsets are unsupported. Use `torch.manual_seed` to seed the CPU
and all logical devices or `torch.aigpu.manual_seed` for just the current
ordinal. RNG state is a contiguous CPU byte tensor. An invalid state in
`set_rng_state_all` rolls back previously restored ordinals. Coordinate
other RNG users before multi-device snapshots or restores.

`torch.aigpu.counters(device)` reports cumulative activity since
`reset_counters`. A local or uploaded copy is charged to the destination
ordinal and a download to the source, using destination tensor bytes.
Individual reads are synchronized, an entire snapshot can include
concurrent updates. These counters describe requested work.

## Verification

Run in the same environment and build directory as above.

```sh
export PYTHONPATH="$SRC/tests/python/aigpu_torch:$PYTHONPATH"
python -X faulthandler -W error -m unittest -v test_build test_device test_random test_storage
```

The build suite compiles small isolated translation units to check
header changes, stale objects, interrupted builds and library integrity.
Device checks include eight concurrent host threads, invalid ordinals,
state restoration, generator replay, noncontiguous movement, failed
resize with live aliases and remapped checkpoints. These tests exercise
the actual C++ dispatch plugin and require no simulator.
