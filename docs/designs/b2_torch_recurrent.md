# Recurrent modules and variable-length batches

The [native recurrent kernel](b2_kernels.md#directional-recurrent-layers)
supports one directional or bidirectional scan. The PyTorch adapter
stacks scans, reconstructs packed sequences and passes terminal-state
gradients across time partitions. Use the [training ABI environment](b2_torch_kernels.md)
with a matched library and RV64 image. The examples use CPU tensors and
the native host library.

## Copy an existing model

```python
import os
import torch
from torch import nn
from torch.nn.utils.rnn import pack_padded_sequence
from aigpu_torch.kernels import Session
from aigpu_torch.recurrent import Chunks, Recurrent

source = nn.GRU(5, 3, num_layers=2, bidirectional=True, batch_first=True)
x = torch.randn(3, 6, 5, requires_grad=True)
packed = pack_padded_sequence(x, [3, 6, 2], batch_first=True, enforce_sorted=False)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    layer = Recurrent.from_torch(session, source, chunks=Chunks(max_tokens=3))
    y, terminal = layer(packed)
    expected, h = source(packed)
    torch.testing.assert_close(y.data, expected.data)
    torch.testing.assert_close(terminal, h)
    (y.data.square().mean() + terminal.square().mean()).backward()
    assert x.grad is not None and layer.weight_hh_l1_reverse.grad is not None
```

Ordinary `nn.RNN`, `nn.GRU` and `nn.LSTM` modules keep their parameter
names and PyTorch gate order. Copying preserves trainability and does
not draw random numbers. Select `share=True` to retain the original
Parameter objects and an existing optimizer. Copying rejects aliased
parameters and parameter hooks. Conversion does not support child
module hooks or parametrizations. Reconstruct the same cell, direction
and clipping policy when loading a state dictionary. The session and
execution settings live outside the parameters.

Unbatched input has shape `[time, features]`. Dense batched inputs
honor `batch_first`. An optional lengths vector enables the leading
tokens, with zero allowed. Packed data uses its original sorting
and inverse permutations. It is expanded internally to batch-major
padded data under the `max_tokens` limit. Explicit lengths and masks
are mutually exclusive with packed inputs.

## Keep document boundaries independent

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.recurrent import Recurrence, Recurrent, reset_boundaries

docs = torch.tensor([[1, 1, 2, 2, -1], [4, 4, -1, 5, 5]])
enabled, reset = reset_boundaries(docs, direction="both")
spec = Recurrence("coupled", "both", forget_bias=.5, cell_clip=2., recompute=True)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    layer = Recurrent(session, 3, 5, spec=spec, projection=2, peephole=True,
                      num_layers=2, dropout=.1, batch_first=True)
    x = torch.randn(2, 5, 3)
    keep = layer.sample(2, 5, locked=True)
    y, (hidden, cell) = layer(x, enabled=enabled, reset=reset, masks=keep)
    assert y.shape == (2, 5, 4)
    assert hidden.shape == (4, 2, 2) and cell.shape == (4, 2, 5)
    assert y[~enabled].count_nonzero().item() == 0
```

Masks always use chronological indexing. A disabled slot yields zero
and retains the state, ignoring any reset at that slot. An enabled
reset clears the incoming state. `reset_boundaries` marks the beginning
of each contiguous document in the forward scan and its end in the
reverse scan. Interlayer dropout can use externally supplied masks.
A locked mask repeats a decision over time.

## Direct control and chunking

`Recurrence` accepts input activations of shape `[B,T,I]`. The input
and hidden weights have shapes `[D,G,H,I]` and `[D,G,H,P]`. Directions
are forward then reverse. The hidden width `P` is the projection size
or `H`. The cell tag selects the gate order in the native header.
`gru` applies reset after the recurrent affine mapping. `gru_before`
applies it before that mapping. The two LSTM variants support
peepholes and projected hidden states. Direct input and hidden scale
tensors implement differentiable per-sequence scaling. The result
holds chronological activations and an optional packed terminal
state. `result.unpack()` returns the final hidden or hidden/cell pair.

`Chunks.estimate` considers the forward and requested backward jobs,
including carry costs. It can recompute gates. For a split scan it
schedules one direction at a time, connects consecutive pieces
through FP32 state, and assembles chronological output. A backward
pass differentiates through all pieces. The policy bounds each
native launch. Autograd retains inputs and boundary states outside
the native budget. Native reductions and FP32 rounding across chunk
boundaries can produce small differences from a single scan.

## Reproduce

```sh
export PYTHONPATH="$SRC/python:$SRC/compiler:$SRC/tests/python/aigpu_torch"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -W error -m unittest -v test_recurrent
python -W error "$SRC/tests/python/aigpu_torch/recurrent_roundtrip.py"
```

The second command compares a bidirectional projected LSTM on
the host and RV64 SimX against independent PyTorch gate equations.
It checks sequence output, terminal state and all eleven gradients
from independent upstream tensors. Module conversion and packed
and chunked scheduling have separate host tests.
