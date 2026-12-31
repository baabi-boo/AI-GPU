# Region features on B2

`ROI` extracts one fixed-size feature grid per region from batched
1D, 2D or 3D features. Alignment uses multilinear interpolation and
can differentiate the box coordinates. Integer pooling rounds the
corners and requires detached boxes. Both methods support position-
sensitive features, grouped bin weights and suppression of padded
regions.

## Train rotated boxes

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision import ROI, RegionPool

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    spec = ROI((3, 4), rotated=True, degrees=True, aligned=True,
               samples=2, groups=2, offset_scale=.1, sigmoid=True)
    layer = RegionPool(session, spec)
    image = torch.randn(2, 8, 9, 12, requires_grad=True)
    boxes = torch.tensor([[1., 6., 4., 7., 3., 30.],
                          [0., 4., 4., 6., 5., -20.]], requires_grad=True)
    logits = torch.zeros(2, 2, 3, 4, requires_grad=True)
    shift = torch.zeros(2, 2, 2, 3, 4, requires_grad=True)
    features = layer(image, boxes, weight=logits, offset=shift)
    features.square().mean().backward()
    assert features.shape == (2, 8, 3, 4)
    assert boxes.grad[:, 0].count_nonzero().item() == 0
    assert layer.estimate(image, boxes, weight=logits, offset=shift) == session.calls()[-1].footprint
```

An axis-aligned box starts with a zero-based integer image ID, followed
by the lower Cartesian coordinates and the upper coordinates. In 2D
this is `[id,x1,y1,x2,y2]`. Rotated boxes use `[id,cx,cy,width,height,angle]`.
Both dimensions must be positive. Rotation follows scaling. Positive
angles rotate counterclockwise in the image, in radians unless `degrees`
is set. `clockwise=True` reverses the convention. Alternatively, pass a
list of per-image coordinate matrices without the ID column. Empty
matrices are allowed for individual images. The full batch must contain
at least one region.

Sizes, sample counts and coordinate scales follow spatial order, such
as `(height,width)`. A scalar scale broadcasts over all axes. Offsets
use Cartesian order `[regions,groups,rank,*size]`. The operator multiplies
each offset by the scaled box extent and `offset_scale` before rotation.
Bin weights or logits have shape `[regions,groups,*size]`. Groups divide
the number of output channels. `position_sensitive=True` assigns a
separate input channel to each output-channel and flattened-bin pair.
A byte or boolean vector `enabled` can suppress entire regions. Disabled
rows may contain finite sentinel geometry and yield zero.

| Mode | Sampling and reduction |
|---|---|
| `align` | Mean of samples at sub-bin centers |
| `align_max` | Maximum with first-winner gradients |
| `pool` | Maximum in a clipped integer bin |
| `pool_mean` | Mean of a clipped integer bin |

With `aligned=True` the coordinates shift by half a pixel toward the
origin. Otherwise alignment clamps scaled side lengths to at least one.
The `clip` policy extends the nearest edge for coordinates from −1 to
the input extent and returns zero beyond. Alignment also supports the
four [convolution borders](b2_torch_vision.md). A zero sample count on
an axis selects the ceiling of its scaled length divided by the pooled
size. The sample count product in any bin must fit `sample_limit`.
The default limit is the fixed grid size, or at least 256 for an
adaptive grid. `indexed=True` caches stencils for the full capacity.
Integer pooling includes both rounded endpoints, with ties rounded
away from zero. It supports clipped axis-aligned boxes without offsets
or a sampling grid.

## Pool a feature pyramid

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision import PyramidROI, ROI

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    levels = {"fine": 1, "coarse": 2}
    model = PyramidROI(session, ROI((2, 2), aligned=True, samples=2),
                       levels, canonical_size=8, canonical_level=2)
    features = {"fine": torch.randn(1, 4, 8, 8), "coarse": torch.randn(1, 4, 4, 4)}
    boxes = torch.tensor([[0., 1., 1., 13., 13.], [0., 2., 2., 6., 6.]])
    route, footprints = model.estimate(features, boxes)
    assert route.labels() == ("coarse", "fine")
    pooled = model(features, boxes)
    assert pooled.shape == (2, 4, 2, 2)
```

Pass names matching the fine-to-coarse order of a
[feature pyramid](b2_torch_resize.md). Each level specifies a stride
exponent `k` and divides coordinate scales by `2**k`. A box goes to the
coarsest available level where its geometric mean side length in the
reference frame is at least `canonical_size * 2**(k - canonical_level)`.
Smaller boxes go to the finest level. Assignment compares volumes on
the host and resolves near-threshold decisions with exact arithmetic
on the supplied coordinates and FP32 scales. Assignment is discrete.
Gather and restoration preserve gradients to
features, weights, offsets and alignable coordinates. The module issues
one native call per occupied level. Unused trainable features receive
zero gradients. Per-call footprints exclude framework operations such
as packing, gather and concatenation.

## Checks

After [setting up the native library](b2_torch_kernels.md), run
`python -m unittest discover -s tests/python/aigpu_torch -p test_roi.py -v`.
The tests cover exact sample knots, clipping, grids, position-sensitive
volumes and end-to-end multiscale gradients. Run
`python tests/python/aigpu_torch/roi_roundtrip.py` to compare the host
and RV64 rotated-region paths against a separate FP64 bilinear sampler.
