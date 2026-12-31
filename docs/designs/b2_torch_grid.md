# Spatial transforms and displacement fields

These [vision operators](b2_torch_vision.md) call the B2
`aigpu_grid` and `aigpu_affine_grid` interfaces. Use a matching kernel
library and module. Coordinate and flow utilities use PyTorch tensor
operations. Label encoding and random draws use the host explicitly.
All B2 sampling jobs support first-order gradients through the same
open session. Device execution here refers to RV64 SimX.

## Coordinate conventions

A grid contains **pull coordinates**. Each output point asks for a
sample at the specified input position. Image shapes follow spatial
axis order, for example `[N,C,H,W]`. Components are ordered x, y, z
with x referring to the innermost spatial axis. For a rank-D image
the field has shape `[N,*output,D]` and the affine matrix has shape
`[N,D,D+1]`. Drop the leading N on either to share one transform across
all images. A leading size of one is an explicit one-image batch.
Gradients of shared transforms sum the contributions across images.

Normalized component u maps to input pixel
`(length-1)/2 + u*(length-align_corners)/2`. The default endpoints
describe the outside edges of the image. With aligned corners they
describe the first and last pixel centers. A singleton output axis
has normalized center zero. `Coordinates` converts positions, offsets
and affine matrices. Inverting the coordinate scale of an aligned
singleton axis raises an error. `compose(outer, inner)` returns
`outer(inner(point))` in FP32. The caller keeps the frames consistent.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision import AffineGrid, GridSample, affine_2d

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    x = torch.randn(2, 3, 5, 6, requires_grad=True)
    angles = torch.tensor([.1, -.3], requires_grad=True)
    matrix = affine_2d(angles)
    offset = torch.zeros(4, 5, 2, requires_grad=True)
    grid = AffineGrid((4, 5))(session, matrix, field=offset)
    sampler = GridSample(offset=True, boundary="replicate")
    result = sampler(session, x, offset, matrix=matrix)
    expected = torch.nn.functional.grid_sample(x, grid, padding_mode="border",
                                                align_corners=False)
    torch.testing.assert_close(result, expected, atol=5.e-6, rtol=5.e-6)
    result.square().mean().backward()
    assert offset.grad.shape == (4, 5, 2)
    assert angles.grad.shape == (2,)
```

`AffineGrid` returns normalized coordinates with a batch dimension.
The optional field adds a normalized displacement. `GridSample` accepts
a matrix alone, a field alone or the two together. A field alone
supplies absolute coordinates by default. `offset=True` adds a field to
the identity or the supplied matrix. It is mandatory for a combined
map. `units="pixels"` changes only the field. Matrices are always
normalized. Omit both inputs for an identity mapping between grids.

Choose nearest, linear or cubic sampling in one to three dimensions.
Supported boundaries are zeros, replicate, reflect and circular. The
zero extension also accepts a differentiable per-channel fill. Masks
cover the output lattice and suppress both values and gradients. The
fused operation avoids rounding an intermediate grid to image storage
precision. Near interpolation knots the standalone grid can round to
a different side of a derivative or nearest-sample boundary.

## Learning and replaying transforms

`Warp` stores a trainable affine map and optionally a dense normalized
displacement and border fill. Parameters can be shared or allocated
for a fixed batch count. `reset_parameters` restores the identity and
zero displacement. `coordinates` evaluates the corresponding normalized
lattice. This operation can be used in a separate regularization term.

`Jitter.draw` takes a CPU generator, samples six FP32 uniforms per
example and returns normalized matrices for later reuse. Zoom, angle,
flips and translation are first combined in pixel units about the
image center. Apply the matrices to an image with `apply` and to an
integer segmentation mask with `labels`. A compact local vocabulary
preserves large integer class IDs through nearest sampling. A caller
using unsigned labels should supply a representable outside value.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision import Jitter, Flow

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    generator = torch.Generator().manual_seed(419)
    aug = Jitter(horizontal=1.)
    matrix = aug.draw((3, 4), 2, generator)
    labels = torch.arange(24).reshape(2, 3, 4) + 2 ** 40
    assert torch.equal(aug.labels(session, labels, matrix), labels.flip(-1))
    displacement = torch.tensor([.5, -.25]).expand(3, 4, 2)
    flow = Flow()
    inverse = flow.invert(session, displacement, iterations=2)
    residual = flow.compose(session, displacement, inverse)
    torch.testing.assert_close(residual, torch.zeros_like(residual))
    torch.testing.assert_close(flow.determinant(displacement), torch.ones(3, 4))
```

`Flow` operates on component-last displacement fields. `resize`
preserves normalized displacements across lattices. `compose` samples
the outer field at locations displaced by the inner field.
`integrate` uses scaling and squaring for a stationary velocity.
`invert` runs a fixed number of fixed-point iterations. Convergence
depends on the field and border extension. Check the cycle residual
explicitly. `jacobian` and `determinant` use centered finite differences
inside the lattice, one-sided differences at its boundaries and zero
offset derivative on singleton axes. Local orientation checks do not
establish global invertibility.

## Checks

Use the [vision build environment](b2_torch_vision.md#reproduce).
The native example compares a shared affine matrix, separate batched
displacements, a learned fill and a mask against FP64 PyTorch. It
checks coordinates, sampled values and four gradients.

```sh
python -W error -m unittest -v test_grid
python -W error "$SRC/tests/python/aigpu_torch/grid_roundtrip.py"
```
