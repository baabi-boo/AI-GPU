# Compile PyTorch convolutions and pooling

The [FX backend](b2_torch_compile.md) lowers static functional ATen
graphs to [TensorIR](b2_compiler.md). The same program can run through
the checked reference evaluator or the B2 RV64 compiler and SimX.
Use ordinary CPU tensors. The examples use PyTorch 2.9.1+cpu and
NumPy, with both `$SRC/python` and `$SRC/compiler` in `PYTHONPATH`.

## Train a grouped encoder

```python
import torch
from torch import nn
from aigpu_torch.fx import Backend

model = nn.Sequential(
    nn.Conv2d(2, 4, 3, padding=1, groups=2),
    nn.ReLU(),
    nn.MaxPool2d(2),
    nn.ConvTranspose2d(4, 2, 2, stride=2, groups=2),
)
x = torch.randn(1, 2, 4, 6, requires_grad=True)
with Backend.reference() as backend:
    fn = backend.compile(model)
    prediction = fn(x)
    torch.testing.assert_close(prediction, model(x))
    prediction.square().mean().backward()
    assert x.grad is not None
    assert all(p.grad is not None for p in model.parameters())
    assert [r.phase for r in backend.invocations] == ["forward", "backward"]
```

The filtered image, filter and input derivatives use the same
grouped linear map. Direct convolution emits `conv2d`, with its
adjoints `conv2d_dx` and `conv2d_dw` selected by the ATen output
mask. A transposed convolution evaluates the input adjoint with a
specified destination shape. Its derivative with respect to the
upstream activation uses the direct map. Bias reductions span
the batch and spatial axes. Products and reductions accumulate in
FP32. Outputs and saved intermediate activations return to their
declared floating types.

One-dimensional signals acquire a unit height. Volumes are decomposed
into overlapping depth planes and the corresponding adjoint sums.
A depth plane with no contributors receives a zero tensor, then any
forward bias. Input depth and output depth times filter depth are
bounded by 512 in the direct map. Other limits on graph size, work,
rank and bytes still apply. Strides and dilation must be positive.
Transposed output padding is restricted to less than stride in each
axis. Direct exported `same` padding requires unit stride.

## Reuse an exported pool

```python
import torch
from torch import nn
from aigpu_torch.fx import Backend

pool = nn.AdaptiveMaxPool2d((2, 3), return_indices=True)
x = torch.randn(2, 4, 5, 7)
graph = torch.export.export(pool, (x,))
with Backend.reference() as backend:
    fn = backend.exported(graph)
    for value in (x, x.flip(-1)):
        y, indices = fn(value)
        torch.testing.assert_close((y, indices), pool(value))
        assert indices.dtype == torch.long
```

Fixed and adaptive pooling in one to three dimensions use an address
table shared by the batch and channels. The table is limited to
1,048,576 slots per operation before expansion over those two axes.
Adaptive bins use floor and ceiling of exact rational boundaries.
For ceil-mode averaging, partial windows count the explicit pad only
when requested. Zero and negative divisor overrides are unsupported.
Masks remove invalid positions before reduction. Max pooling uses
the first tied maximum or the last NaN, including near padded edges.
Every bin must contain a valid site. Returned indices address the
un-padded spatial plane or volume and are checked against signed
32-bit storage. The max derivative uses the saved winner array.
Both derivatives scatter-add to handle overlapping bins.

## Reproduce

Use the configured B2 tile environment and trusted cache described
in the [FX setup](b2_torch_compile.md#native-execution).

```sh
export PYTHONPATH="$SRC/tests/python/aigpu_torch:$SRC/python:$SRC/compiler"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -W error -m unittest -v test_fx_vision test_fx
python -W error "$SRC/tests/python/aigpu_torch/fx_conv_roundtrip.py"
```

The native comparison selects a direct warp schedule for a small
FP16 encoder and decoder, then requires native cache reuse. It
checks a forward pass and two pullbacks against FP64 PyTorch with
explicit FP16 rounding of the intermediate sensitivity. Dyadic weights
and inputs isolate accumulation from source rounding. General reduced
precision CPU and RV64 results can differ. The other spatial shapes,
pooling and export cases have separate reference-target tests.
