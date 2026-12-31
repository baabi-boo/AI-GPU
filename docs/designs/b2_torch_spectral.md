# Fourier analysis on the B2 operator session

[Native spectral kernels](b2_kernels.md#short-time-fourier-analysis-and-synthesis)
support short-time Fourier transforms of real signals, overlap-add
synthesis and first derivatives with respect to both input and window.
Use the [training library setup](b2_torch_kernels.md). These examples
exercise the explicit host library. Supplying the matched image to
`Session` selects RV64 execution instead.

## Batched analysis

```python
import os
import torch
from aigpu_torch.audio import Fourier, STFT
from aigpu_torch.kernels import Session

spec = STFT(fft=9, hop=3, window=7, preemphasis=.25)
wave = torch.randn(2, 32, requires_grad=True)
lengths = torch.tensor([32, 19])
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    layer = Fourier(session, spec, coefficients=torch.hamming_window(7), trainable=True)
    spectrum, envelope = layer(wave, lengths, envelope=True)
    assert spectrum.shape == (2, 11, 5, 2)
    assert spec.frame_lengths(lengths).tolist() == [11, 7]
    restored = layer.inverse(spectrum, 32, lengths)
    mask = torch.arange(32)[None, :] < lengths[:, None]
    torch.testing.assert_close(restored, wave * mask, atol=3.e-6, rtol=2.e-5)
    spectrum.square().mean().backward()
    assert layer.coefficients.grad is not None and not envelope.requires_grad
```

The input shape is `[batch, samples]`. A one-sided transform uses
`floor(fft/2)+1` bins. Outputs are FP32 with layout
`[batch, frames, bins, 2]`, real then imaginary. Supply lengths in
samples to both directions to ignore padded signal tails. Use
`frame_lengths` to pass valid prefixes to a downstream feature layer.
The detached envelope is the sum of squared window taps at each sample.
The inverse requires this value to exceed `minimum` at each active
sample. With `allow_gaps=True`, uncovered samples become zero and
reset the inverse preemphasis scan.

The default hop is one quarter of the transform length, rounded down
and clamped to one. Windows shorter than the transform are centered
inside each frame. `clock(rate)` gives the support of the window taps,
excluding the preceding filter sample. `sample_range` reports all
representable positive lengths mapping to a given frame count. Use an
explicit sample count for synthesis to preserve the original length.

`as_complex` returns frequency-major complex64 spectra. `as_pairs`
returns batched time-major FP32 pairs and accepts unbatched or batched
complex64 input. The `stft` and `istft` functions follow PyTorch's
frequency-major layout and use a rectangular window when none is given.
The inverse requires a consistent frame count. Supplying different
signal lengths that would drop or add frames is unsupported. Use native
pairs where the PyTorch device lacks complex views.

## Streaming with bounded overlap

```python
import os
import torch
from aigpu_torch.audio import Fourier, STFT
from aigpu_torch.audio.stream import StreamingFourier
from aigpu_torch.kernels import Session

spec = STFT(8, 3, mode="hamming", center=False, pad_end=True, padding="zero", preemphasis=.4)
wave = torch.randn(2, 33)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    layer = Fourier(session, spec)
    stream = StreamingFourier(layer, max_frames=2)
    chunks = wave.split((1, 2, 11, 19), dim=1)
    outputs = [part.spectrum for part in stream.transform_chunks(chunks)]
    torch.testing.assert_close(torch.cat(outputs, dim=1), layer(wave), atol=0., rtol=0.)
```

Streaming accepts equal-length rows, no centering and a hop at most
the transform size. Optional terminal padding must use zeros. `push`
accepts an explicit prior state and returns newly emitted frames plus
the next state. A short block may emit no frames. Mark the last block
`final=True` or call `finish` once. `transform_chunks` handles this
transition and yields only nonempty blocks. Keep the window fixed
through the entire stream. Retained samples use FP32. With trainable
low-precision windows, all pushes share one FP32 cast until the
state is detached. Backpropagate together through connected pushes
or detach the state to truncate gradients before another backward.

For preemphasis, each later segment includes a preceding hop and drops
one duplicate frame. The retained tail contains fewer than `fft + hop`
samples per row. The per-call bound covers new frames. Autograd can
retain earlier inputs through its computation graph. A call's native
staging and workspace are measured by `STFT.estimate`. Streaming
concatenation and the PyTorch output allocation remain outside that
budget.

The [tests](../../tests/python/aigpu_torch/test_spectral.py) compare
generated windows, Bluestein and radix-two sizes, gradients and
coverage. Run [spectral_roundtrip.py](../../tests/python/aigpu_torch/spectral_roundtrip.py)
with the dispatch plugin and a matching image to compare a masked
analysis/synthesis pair with a separate FP64 FFT reference.
