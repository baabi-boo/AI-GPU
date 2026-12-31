# PyTorch quantization and delayed scaling on B2

Use the [kernel setup](b2_torch_kernels.md#reproduce) with a fresh
`tests/libs/aigpu_operators` build including `delayed-host native`.
These explicit casts use the C17 host implementation or the RV64
encoder. The PyTorch device keeps its existing host-backed storage.
Encoded payloads and scales are CPU byte tensors. Reconstructed values
are FP32. The differentiable module returns the original device and
dtype and raises on narrowing overflow.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.precision import Quantizer, Recipe, encode, report, set_phase

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    values = torch.linspace(-1., 1., 51).reshape(3, 17).requires_grad_()
    recipe = Recipe("nvfp4", history=4, interval=2)
    first = encode(session, values, recipe, columns=True, restore=False)
    second = encode(session, values * 8, first.history, peers=(10.,))
    assert second.rows.scale == first.history.scale
    assert second.rows.scale != second.history.scale
    assert torch.equal(second.decode(), second.restored)
    weights_t = first.columns.transpose()
    assert weights_t.dequantize().shape == (17, 3)

    q = Quantizer(session, Recipe("e4m3fn"), gradient=Recipe("e5m2"))
    set_phase(q, "calibrate")
    q(values).square().mean().backward()
    set_phase(q, "frozen")
    current = q(values)
    print(current.shape, report(q))
```

## Layout

Flatten all leading dimensions into rows. The last dimension is the
reduction dimension. Each row starts a fresh little-endian bit string
with zeroed unused bits. With `columns=True`, the encoder also traverses
the original inputs by column. Independent block selection means this
second encoding can have a different reconstruction. Both optional
reconstructions use the original logical shape. Select them separately
with `restore` and `restore_columns`.

| Format | Lane bits | Group | Block multiplier |
|---|---:|---:|---|
| `e4m3fn`, `e5m2`, `int8` | 8 | 1 | None |
| `fp16`, `bf16` | 16 | 1 | None |
| `int4` | 4 | 1 | None |
| `mxe4m3fn`, `mxe5m2` | 8 | 32 | UE8M0 |
| `mxe2m3`, `mxe3m2` | 6 | 32 | UE8M0 |
| `mxfp4` | 4 | 32 | UE8M0 |
| `nvfp4` | 4 | 16 | E4M3FN |

Each physical line occupies a whole number of groups. Integer payloads
are signed two's complement. `Plane.codes()` exposes the unsigned bit
patterns in the logical order. `Plane.dequantize()` is a PyTorch decoder
independent of the native reconstruction. `transpose()` and `select_lines`
share storage with the source. `as_record()` captures independent tensors
for `torch.save`. Use `torch.load(..., weights_only=True, map_location="cpu")`
and `Plane.from_record` to verify shape, padding, legal codes and finite
reconstructions. Treat archives as trusted data subject to memory limits.
A decoder chunk always contains at least one complete physical line.

## Scaling and state

The scale is a dequantization multiplier. The native encoder multiplies
each decoded block factor by the tensor scale and rounds that product
in FP32 before applying it to a decoded value. The scale in each plane
and `report.used_scale` always describes the current bytes. Use
`result.history` for the following invocation. Peer observations are a
bounded sequence of absolute maxima supplied by the caller.

* `current` recalibrates for each tensor. `fixed` uses a positive initial
  multiplier. Both have interval one.
* `delayed_max`, `delayed_last` and `delayed_rms` compute the next
  multiplier on interval boundaries from the ring including this step.
  Zero initial scale requests immediate first-use calibration. A zero
  reference retains any positive multiplier.
* A positive margin reserves binary headroom. `power_of_two` rounds
  upward within the requested and representable range. The native plan
  validates format-specific bounds before staging tensors.

The detached API leaves the incoming history unchanged. A `ScaleBank`
serializes calls per layer and commits observations only when the
operation succeeds. `get_extra_state` saves the recipe, physical ring,
next scale, count and precision phase. Recreate the same layer options
and use PyTorch state dictionaries. Save checkpoints between completed
steps. Diagnostic reports are transient.

`Quantizer` uses a first-order straight-through approximation. Its
backward either passes the incoming derivative through or encodes it
with its own independent policy. Hard clipping also uses this same
surrogate derivative. The precision phase is independent of
`module.training` and autocast. In `calibrate` the module observes peaks
and returns unchanged values. In `train` it quantizes and updates state.
In `frozen` it holds calibrated scales fixed. `off` bypasses all casts.
Calibrate each gradient stream with a backward before freezing. Finish
backward before loading state, rebinding sessions or changing phases.
Each recomputation counts as another observation, including recomputation
during activation checkpointing. Use frozen scales when replay is needed.
A failed call rolls back its own stream changes. Earlier completed calls
in a multi-layer model retain their observations.

## Reproduce

```sh
python -B -m unittest -v test_kernel_precision
python -B "$SRC/tests/python/aigpu_torch/precision_roundtrip.py"
```

The host tests check every layout, malformed records, peak windows,
rollback, admission, concurrency and PyTorch dtype references. The live
RV64 comparison covers dual NVFP4 layouts over two steps and an E4M3FN
forward with MX E2M3 column-encoded upstream. It compares bytes,
histories, restored values and first derivatives. These are simulated
casts. This test makes no tensor-core throughput claim.
