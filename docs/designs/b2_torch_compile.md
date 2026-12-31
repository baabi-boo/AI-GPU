# Static PyTorch graphs for B2

`aigpu_torch.fx` turns functional ATen graphs into the project's
[TensorIR](b2_compiler.md). Dynamo captures the Python function.
AOTAutograd lifts parameters and produces separate forward and
backward graphs for training. Each graph is checked again by
TensorIR. Choose the NumPy reference evaluator or the native
RV64 SimX compiler and runner explicitly.

Use Python 3.12 with PyTorch 2.9.1+cpu and NumPy. Include both
`$SRC/python` and `$SRC/compiler` in `PYTHONPATH`. The examples
use ordinary CPU tensors and require no PrivateUse1 registration.

## Compile a training step

```python
import torch
from aigpu_torch.fx import Backend

x = torch.randn(3, 4)
w = torch.randn(4, 2, requires_grad=True)

def objective(features, matrix):
    return (features @ matrix).sin().square().mean()

with Backend.reference() as backend:
    compute = torch.compile(objective, backend=backend, dynamic=False, fullgraph=True)
    loss = compute(x, w)
    torch.testing.assert_close(loss, objective(x, w))
    loss.backward()
    assert [item.phase for item in backend.invocations] == ["forward", "backward"]
    assert w.grad is not None
    with torch.no_grad():
        w.add_(w.grad, alpha=-.1)
    torch.testing.assert_close(compute(x, w), objective(x, w))
```

`backend.compile(f)` supplies the static and full graph options above.
Different concrete shapes can trigger new compilations. Tensor values
are read on each invocation, including parameter updates. Keep the
backend open through the backward pass. Compilation of a derivative
can occur on its first use, so a successful inference call does not
establish gradient coverage.

Inspect `backend.compilations` for the graph, build time, native module
digest and cache hit. `backend.invocations` describes successfully
restored calls. For native programs each record includes the verified
run digest, simulated launch count and retired instructions. Elapsed
time covers staging, execution and restoration on the caller's system.
The history is bounded. `backend.stats()` retains cumulative counts.

## Exported inference

```python
import torch
from aigpu_torch.fx import Backend

model = torch.nn.Sequential(torch.nn.Linear(4, 8), torch.nn.GELU()).eval()
x = torch.randn(2, 4)
exported = torch.export.export(model, (x,))
with Backend.reference() as backend:
    run = backend.exported(exported)
    torch.testing.assert_close(run(x), model(x))
    other = torch.nn.Sequential(torch.nn.Linear(4, 8), torch.nn.GELU()).eval()
    run.rebind(other.state_dict())
    torch.testing.assert_close(run(x), other(x))
```

The exported adapter reads the lifted parameters, persistent and
nonpersistent buffers and tensor constants. It checks the input tree
and specialized scalar arguments and restores the original output
tree. `rebind` replaces the full parameter and persistent buffer set
after checking metadata. It leaves the source model intact. Values
initially share their source tensors. Avoid concurrent mutation during
execution. Exported calls use inference semantics. Use the Dynamo
backend for differentiation.

## Contract

* Only dense, positive, static extents up to rank eight are accepted.
  Scalar tensors are supported. Keep tensors on a single supported
  device. The wire format is little-endian. BF16 payloads pass directly
  through staging. A signed 64-bit index tensor must fit signed 32-bit
  storage when sent to TensorIR.
* Lowering covers floating pointwise expressions, matrix products,
  common activations and their derivatives, shape and slice operations,
  reductions, embedding lookup and dense gradients, LayerNorm, RMSNorm,
  softmax, class and regression losses, and selected scaled dot-product
  attention graphs. The exact ATen overload matters. Some constructs
  work through decompositions provided by the tested PyTorch version.
* An attention mask or the upper-left causal triangle acts on scores
  before normalization. Empty rows of scaled dot-product attention
  contribute zero. The backward graph regenerates centered probabilities.
  It does not differentiate a rounded log-partition. The explicit
  score matrix used for training can dominate temporary memory.
* Only supported functional operators are compiled. AOTAutograd owns
  functionalization for Dynamo calls. Direct `backend.lower` takes an
  already functional ATen GraphModule and examples, producing an
  unboxed callable. It does not implement autograd itself. Static
  metadata views at graph outputs are reconstructed on the supplied
  tensors or returned base tensors. Input strides are guarded if they
  affect an ATen view or reshape. View replay keeps the input alias.
  A reshape can allocate a copy when required by its layout. A view-only
  return may require zero kernel launches.
* Nonzero attention dropout, arbitrary Python call targets, symbolic
  integers, general int64 arithmetic, sparse updates and exported
  mutations are outside the contract. Unsupported nodes raise with the
  graph phase and operator. Keep full graph capture enabled and PyTorch
  error suppression disabled when checking coverage.
* `Limits` bounds graph size, staging payload and the sum of TensorIR
  result byte sizes. The reference and RV64 targets apply additional
  work and storage policies. PyTorch's capture, staging copies, Python
  objects, output views, compiled modules and retained autograd context
  use memory outside the TensorIR arena. A backend cannot cross a fork.
  The numeric path uses TensorIR's rounding rules, including FP32 dot
  accumulation. Reduced precision results may differ from eager CPU
  implementations.

## Native execution

Use a configured [RV64 B2 tile build](b2_compiler.md) with its matching
kernel archive and SimX runtime. Set `AIGPU_FX_BUILD` to its absolute
directory and `AIGPU_FX_CACHE` to an owner-controlled directory outside
the source tree. An optional `AIGPU_FX_RUNTIME` selects a separately
configured compatible runtime. The tests below use an explicit native
runner and fresh device processes.

```sh
export PYTHONPATH="$SRC/python:$SRC/compiler:$SRC/tests/python/aigpu_torch"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -W error -m unittest -v test_fx
python -W error "$SRC/tests/python/aigpu_torch/fx_roundtrip.py"
```

Use `Backend.simx(build, cache, runtime=runtime)` in either example.
Supply `options` for a checked `aigpu_cc.rv64.Options` policy. The
roundtrip executable first runs a small classifier with an ignored label
and a causal attention example. It then requires cache hits on all four
graphs and repeats the forward and backward comparisons. The cache
contains trusted local executable artifacts. Use a new directory when
testing cold compilation. A native failure propagates to the caller.
