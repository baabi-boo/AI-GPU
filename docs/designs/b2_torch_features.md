# Trainable acoustic features

The PyTorch front end connects [Fourier analysis](b2_torch_spectral.md)
to the [native Mel operators](b2_kernels.md). Both stages share one
[operator session](b2_torch_kernels.md). Postprocessing uses PyTorch
tensor operations. These examples use the host backend.

## Filter banks and cepstra

```python
import os
import torch
from aigpu_torch.audio.mel import FilterBank, Mel
from aigpu_torch.kernels import Session

spec = Mel(128, 16, scale="slaney", area=True, compression="decibel",
           cepstra=8, order=2, lifter=18., top=80.)
x = torch.randn(3, 11, spec.bins, 2, requires_grad=True)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    layer = FilterBank(session, spec, trainable=True)
    y, weights = layer(x, torch.tensor([11, 7, 0]), return_bank=True)
    assert y.shape == (3, 11, 24) and weights.shape == (16, 65)
    assert not weights.requires_grad
    y.square().mean().backward()
    assert layer.raw.grad is not None and x.grad[1, 7:].count_nonzero().item() == 0
```

`Mel` accepts real/imaginary pairs or nonnegative magnitudes with
one frequency axis of length `fft//2 + 1`. It raises each magnitude
to `power` before applying the bank. Use `power=1` for supplied
power spectra. The raw result layout is
`[batch, time, 1 + order, channels]` with static, first and second
differences in that order. `FilterBank` flattens the final two axes
unless `flatten=False`. Lengths always refer to active time frames.

The default bank uses HTK Mel spacing at 16 kHz. Select Slaney Mel
or linear frequency spacing and optionally normalize triangles by
area. `spec.filters(session)` queries native weights. Explicit custom
weights have shape `[bands, bins]` and must be nonnegative. Use
`spec.custom()` to replace generated geometry with supplied weights.
A fixed module copies weights into a buffer. Trainable weights use
softplus and start from the supplied or generated weights clamped
to the positive initialization floor. The returned inspection bank
is detached from autograd. Each native call publishes FP32 features.

Compression precedes temporal clipping and the affine transform.
The dynamic range limit applies per active utterance. The backward
pass divides a shared maximum's contribution over tied positions.
A positive cepstral count enables DCT-II, orthonormal by default.
Deltas use a centered regression window with repeated endpoints.

## From signal to a variable-length batch

```python
import os
import torch
from aigpu_torch.audio import Fourier, STFT
from aigpu_torch.audio.features import Splice
from aigpu_torch.audio.frontend import Augment, Frontend
from aigpu_torch.audio.mel import FilterBank, Mel
from aigpu_torch.kernels import Session

wave = torch.randn(2, 80)
sizes = torch.tensor([80, 57])
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    bank = FilterBank(session, Mel(32, 8, compression="log1p"))
    pipeline = Frontend(Fourier(session, STFT(32, 8)), bank, normalize="global_variance",
                        splice=Splice(1, 1, stride=2), augment=Augment(frames=2, bands=2))
    stats = pipeline.calibrate([(wave, sizes)])
    a, masks = pipeline(wave, sizes, stats=stats, generator=torch.Generator().manual_seed(11),
                        return_masks=True)
    b = pipeline(wave, sizes, stats=stats, masks=masks)
    torch.testing.assert_close(a.data, b.data)
    assert b.lengths.tolist() == [6, 4] and b.width == 24
```

`Frontend.extract` computes raw features. `prepare` applies optional
normalization, masks and context splicing. The module's normal call
performs both. Supply a sample rate explicitly when using custom
weights, including trainable banks. A `FeatureBatch` carries rank-three
data, active frame counts and the receptive field expressed in samples.
`Splice` can gather dilated past and future context while reducing the
frame rate. Empty and padded rows remain zero. Augmentation reuses
one band mask across derivative orders and draws from a CPU generator.
Evaluation disables augmentation.

Normalization statistics are calculated before masking or splicing.
The `mean` and `variance` modes use current utterance statistics.
Both global modes require fixed `Moments`, obtained by calibration
or by merging independent partitions. Moments contain detached FP64
host tensors. The variance uses the population denominator.
`CausalNormalization` instead normalizes on a sliding history of
valid frames. Carry its FP32 history into the next call, including
when the input channels use FP16 or BF16. Use
`detach=True` at a training boundary to truncate gradients. The
window budget bounds one centered reduction tile. Retained autograd
history requires separate memory.

See [feature tests](../../tests/python/aigpu_torch/test_audio_features.py).
Run [mel_roundtrip.py](../../tests/python/aigpu_torch/mel_roundtrip.py)
with the plugin and matching RV64 image to compare a custom bank,
cepstra, deltas and input and filter gradients against a dense FP64
PyTorch calculation.
