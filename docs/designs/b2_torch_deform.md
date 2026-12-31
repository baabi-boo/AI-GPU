# Deformable convolution on B2

A deformable filter samples a different position at each tap and output
site. The image, filter, sample coordinates, modulation and bias can all
receive first derivatives in the native training kernel. The operation
uses [convolution geometry](b2_torch_vision.md) and accepts one to three
spatial dimensions.

## Predict displacements from a guide

```python
import os
import torch
from torch import nn
from aigpu_torch.kernels import Session
from aigpu_torch.vision import DeformConvNd, DeformPredictor

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    base = nn.Conv2d(4, 8, 3, padding=1, groups=2)
    layer = DeformConvNd.from_module(session, base, offset_groups=4)
    model = DeformPredictor(layer, guide_channels=2, modulated=True, limit=2.)
    x = torch.randn(2, 4, 8, 6)
    guide = torch.randn(2, 2, 8, 6)
    y = model(x, guide)
    torch.testing.assert_close(y, base(x))
    y.square().mean().backward()
    assert model.projection.weight.grad is not None
    assert model.filter.weight.grad is not None
```

The predictor uses the same convolution window as the filter. Omitting
`guide` feeds the image to both modules. `limit` bounds the physical
offset in pixels through a hyperbolic tangent. With raw modulation,
`reset_prediction()` restores zero offsets and unit gains. Sigmoid and
softmax policies receive zero logits initially, so each tap has gain
one half or the inverse tap count respectively. `regular(input)` on the
filter gives an ordinary convolution without these fields.

## Provide your own fields

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision import DeformConv

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    spec = DeformConv(padding="same", shared=True, modulation="softmax",
                      offset_groups=2, indexed=True, lowered=True)
    x = torch.randn(3, 4, 5, 6)
    w = torch.randn(8, 4, 3, 3)
    fields = spec.fields(x, w.shape[2:])
    flow = torch.zeros(5, 6, 2, requires_grad=True)
    offset = fields.displace(flow)
    logits = torch.randn(fields.mask_shape, requires_grad=True)
    cost = spec.estimate(session, x, offset, w, mask=logits)
    y = spec(session, x, offset, w, mask=logits)
    y.sum().backward()
    assert flow.grad.shape == flow.shape
    assert cost == session.calls()[-1].footprint
```

For spatial rank `D`, `H` offset groups, `K` taps and output axes `R`,
the offset shape is `[B,H*K*D,*R]` and the mask shape is `[B,H*K,*R]`.
Omit the batch axis for a shared field or an unbatched image. Mask
values can be signed multipliers, sigmoid logits or softmax logits.
Softmax normalizes across taps independently for each site and offset
group. A separate boolean `enabled` tensor with shape `[B,*R]` disables
output sites including bias. Omit its batch axis only for an unbatched
image.

`fields.unpack` restores distinct group, tap and axis dimensions.
Displacements follow spatial axis order, so a 2D pair is `(dy,dx)`.
`fields.displace` accepts a Cartesian pull flow `(dx,dy)` in input pixels
and expands it across all groups and taps. `locations` and
`from_locations` convert packed offsets to and from absolute sampling
locations before folding at the boundaries. Geometry helpers compute
integer origins and apply offsets in FP64 before returning FP32.
The kernel computes the base from the stride, tap, dilation and
leading padding, then adds `offset_scale * offset`.

Channel groups for the convolution and for the fields partition input
channels independently. The native ABI accepts zero extension,
replication, reflection and circular wrapping. The interpolation
derivative at an exact integer takes the interval on its right in the
extended domain. `indexed` caches interpolation stencils and `lowered`
stages sampled columns. Both are optional. `estimate` queries the actual
workspace for the requested gradients before executing an operator.
The predictor and filter are separate calls, each subject to session
admission. Python field construction and tensor layout conversions
outside the kernel have separate memory costs.

Use the [session setup](b2_torch_kernels.md) with a library and RV64
module built together. Run `python -m unittest discover -s
tests/python/aigpu_torch -p test_deform.py -v` for host coverage, then
`python tests/python/aigpu_torch/deform_roundtrip.py` for a masked
softmax filter with shared offsets. The latter compares all five
derivatives and the result to an FP64 PyTorch grid sampler.
