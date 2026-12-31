# Image resampling and pyramids

These [vision operators](b2_torch_vision.md) use the separable resize
and deterministic scatter [native kernels](b2_kernels.md). As with
[pooling](b2_torch_patches.md), a spatial tuple specifies the rank and
allows unbatched images. Scalar sizes without a rank assume a batch.
Image layout, optional byte masks, first-order gradients and FP32
staging follow the convolution interface.

## Sampling policies

`Resize` accepts an exact target size. `Scale` floors each input
extent times the corresponding factor, then derives sampling weights
from the resulting integer target. Fractional scales can therefore
differ from a direct application of the input scale. Zero-sized output
axes are rejected. `ResizeNd.from_module` accepts plain torch.nn
upsampling modules when this recomputation convention is valid.

| Mode | Sample rule |
| --- | --- |
| `nearest` | Floor of scaled output site |
| `nearest-exact` | Floor of scaled cell center |
| `linear` | Linear, bilinear or trilinear interpolation |
| `cubic` | Keys cubic over each spatial axis |
| `lanczos3` | Windowed sinc with radius three |

The last three modes default to half-pixel coordinates with edge
replication. They accept either `align_corners=True` or
`antialias=True`. Anti-aliasing widens the filter when shrinking and
normalizes its clipped support. A learned `gain` and `bias` apply per
channel after the last pass. An optional mask covers output sites.
The kernel chooses axis order to limit intermediate storage. The
Python planner verifies the permutation and the intermediate byte
count. Call `estimate` with `gradients=()` for a forward cost or with
a subset of `x`, `gain` and `bias` for a pullback.

## Scattering a maximum pool back to its input grid

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision import Pooling, MaxUnpoolNd, Resize

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    x = torch.randn(1, 3, 5, 7, requires_grad=True)
    pooled = Pooling("max", 2, return_indices=True)(session, x)
    restore = MaxUnpoolNd(session, (2, 2))
    sparse = restore(*pooled, output_size=x.shape)
    target = torch.nn.functional.max_unpool2d(*pooled, 2, output_size=x.shape)
    torch.testing.assert_close(sparse, target)
    small = Resize((3, 4), antialias=True)(session, sparse)
    small.square().mean().backward()
    assert x.grad.shape == x.shape
```

Unpool returns a sparse reconstruction. Flattened int64 indices refer
to spatial sites within an output channel. A value of −1 skips the
source. `Unpool` accepts an explicit size and defaults to summing
duplicate writes. A mask covers the input spatial axes. An optional
`fill` vector supplies one value per channel for unassigned sites.
The native plan accounts for the int64 input, the private FP32 digit
buffer and the device transfer when applicable.

Select `sum`, `mean`, `first`, `last`, `max` or `reject` for collisions.
The first maximal value wins a tie. `MaxUnpoolNd` uses the kernel,
stride and padding to infer an extent, optionally disambiguated by a
full or spatial `output_size`. It defaults to rejecting collisions.
Use `from_module` for plain torch.nn.MaxUnpool layers. The interface
does not reproduce nondeterministic duplicate-index writes.

## Multiscale images and features

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision import FeaturePyramid, Pyramid

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    x = torch.randn(1, 3, 9, 7)
    spec = Pyramid(2, reduction="cubic")
    bands = spec.decompose(session, x)
    torch.testing.assert_close(spec.reconstruct(session, bands), x)
    features = FeaturePyramid(session, {"fine": 3, "coarse": 3}, 4, extra_levels=1)
    result = features({"fine": x, "coarse": bands.coarse})
    assert tuple(result) == ("fine", "coarse", "extra1")
    assert result["extra1"].shape == (1, 4, 2, 1)
```

`Pyramid` accepts one factor per axis, with integer ceiling division
at each reduction. Anisotropic factors can leave selected axes intact.
`lowpasses` returns the original image and the successive anti-aliased
reductions. `decompose` subtracts an expanded coarse level from each
finer level. `Bands.map` allows editing the resulting high-frequency
details and coarse approximation. `reconstruct` validates every level
before the first native call. A round trip can have finite precision
rounding error. `blend` combines two images using a differentiable
one-channel or full-channel mask at successive resolutions. Values
are unrestricted. A constant one selects the left image.

`FeaturePyramid` expects a batched mapping in fine-to-coarse order.
Each level projects into a common channel count. The top-down path
resizes the previous projection to the precise skip resolution and
adds it inside the lateral convolution. Each result then passes
through a width-three spatial filter. Optional extra levels apply
stride-two filters to the coarsest features. Parameters and gradients
use the same session as the resize path.

## Checks

Use the [configured environment](b2_torch_vision.md#reproduce) with
a matching library and image that export the resize and unpool kernels.

```sh
python -W error -m unittest -v test_resize
python -W error "$SRC/tests/python/aigpu_torch/resize_roundtrip.py"
```

The native example averages duplicate indices, fills missing sites
and applies anti-aliased bilinear sampling, learned channel parameters
and a mask. It compares the intermediate, final result and four
gradients on both backends against FP64 PyTorch operations.
