# Compile PyTorch batch and group normalization

Use the [static FX backend](b2_torch_compile.md) for functional training
graphs and inference. Channel normalization composes with
[compiled convolution and spatial reductions](b2_torch_fx_vision.md)
inside one captured model. AOTAutograd produces the functional updates
to the running statistics and the batch counter. The compiler never
updates input buffers in place.

## Run two batches

```python
import torch
from torch import nn
from aigpu_torch.fx import Backend

model = nn.Sequential(nn.BatchNorm2d(4), nn.GroupNorm(2, 4))
with Backend.reference() as backend:
    compute = backend.compile(model)
    for step in range(2):
        x = torch.randn(2, 4, 3, 3, requires_grad=True)
        compute(x).square().mean().backward()
        assert x.grad is not None
        assert model[0].num_batches_tracked.item() == step + 1
        model.zero_grad(set_to_none=True)
    assert len(backend.compilations) == 2
```

Inputs use batch and channel as the two leading dimensions.
GroupNorm splits each sample into equal contiguous groups of
channels. BatchNorm reduces every axis except the channel dimension.
Optional gain and bias are vectors with one entry per channel.
Statistics, products and reductions use FP32. The floating inputs
can be FP32, FP16 or BF16. Parameter and running-state tensors share
one dtype, either the input type or FP32. Saved statistics are
rounded to the declared parameter type before the backward graph.
When only a bias is present, the backward schema omits that tensor.
The compiler reads the saved mean type to recover its precision.
In PyTorch 2.9.1, mixed FP32 parameters with reduced-precision input
work for direct functional graphs with real statistic metadata.
AOTAutograd can report the input type for the saved statistics,
which conflicts with the FP32 tensors produced by eager execution.
AOT can also report FP32 updates for reduced-precision running state.
The compiler rejects both mismatches. For `torch.compile` use FP32
when tracking batch statistics. With tracking disabled or for
GroupNorm, use matching parameter and activation types. Bias-only
mixed GroupNorm can also fail in eager autograd before a backward
graph is available.

During training BatchNorm uses the population variance for the
current output and the sample variance for the running estimate.
Running updates require at least two observations per channel.
A static momentum is required. Using `momentum=None` can introduce
a data-dependent scalar outside the captured graph. The batch
counter is a scalar `torch.long` staged through a range-checked
signed 32-bit increment. Counter overflow or an out-of-range input
fails the invocation. No general int64 arithmetic is implied.

## Export a frozen model

```python
import torch
from torch import nn
from aigpu_torch.fx import Backend

model = nn.Sequential(nn.Conv1d(2, 3, 3), nn.BatchNorm1d(3)).eval()
x = torch.randn(2, 2, 7)
with Backend.reference() as backend, torch.no_grad():
    evaluate = backend.exported(torch.export.export(model, (x,)))
    torch.testing.assert_close(evaluate(x), model(x))
    state = model.state_dict()
    state["1.running_mean"].fill_(.25)
    evaluate.rebind(state)
    torch.testing.assert_close(evaluate(x), model(x))
```

Evaluation uses the running variance and mean when tracking is
enabled. For an AOT backward graph in evaluation mode the two empty
saved buffers are typed placeholders. They occupy no TensorIR
storage. The only ATen consumer supported for them is the evaluation
BatchNorm derivative. General empty tensors remain unsupported.
A stateful training graph must pass through AOT functionalization.
All normalization paths require a positive normal FP32 epsilon.

## Check the targets

From the environment in the [native setup](b2_torch_compile.md#native-execution)
use the same build and cache variables as the convolution example.

```sh
export PYTHONPATH="$SRC/tests/python/aigpu_torch:$SRC/python:$SRC/compiler"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -W error -m unittest -v test_fx_spatial test_fx_vision test_fx
python -W error "$SRC/tests/python/aigpu_torch/fx_spatial_roundtrip.py"
```

The second command executes a small FP32 image block in RV64 SimX.
It compares the output, input and parameter gradients, running
statistics, counter and post-training evaluation to eager CPU PyTorch.
Two training steps use different activations and updated weights in
the original compiled graphs. Parameter updates run in Python
outside the graphs. These checks do not qualify other configurations
or the entire framework.
