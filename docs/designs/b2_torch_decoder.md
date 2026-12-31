# Training local B2 decoder checkpoints

`aigpu_torch.decoder.Decoder` trains a full sequence using the serving
engine's model configuration, exact parameter inventory and local weight
reader. It understands the supported Llama, Qwen2, Qwen2 MoE, DeepSeek,
DeepSeek V2 and DeepSeek V3 layouts. This covers the configurations the
local parser accepts. Production-scale checkpoints and remote model
code are outside these tests.

## Train on packed examples

`next_token` predicts the next ID within a document. The last activation
of each document and every padded slot receive the ignore index. A
token's optional sample weight moves with that token when forming the
target. `classify` and `forward` with explicit labels use aligned targets
instead. `score` gives differentiable completion log likelihoods.

```python
import os
import torch
from aigpu_torch.decoder import Decoder, Options
from aigpu_torch.kernels import Session
from aigpu_torch.qkv import Documents

config = dict(model_type="llama", vocab_size=17, hidden_size=8,
              num_hidden_layers=2, num_attention_heads=2,
              num_key_value_heads=1, intermediate_size=16,
              max_position_embeddings=64, tie_word_embeddings=True)
docs = Documents([[3, 2], [4]])
tokens = torch.tensor([[3, 1, 5, 6, 7], [2, 9, 4, 8, -1]])
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    model = Decoder(session, config, options=Options(chunk=5, checkpoint_layers=True))
    optimizer = torch.optim.SGD(model.parameters(), lr=.01)
    result = model.next_token(tokens, docs)
    assert result.language.summary.loss.active == 6
    result.loss.backward()
    optimizer.step()
    print(result.loss.item(), model.logits(tokens, docs, last=True).shape)
```

The [QKV path](b2_torch_qkv.md) can store projection channels either by
stream or by KV group. Latent layers expand the normalized KV bottleneck
and share the positional projection across heads. The optional query
bottleneck uses a separate RMS normalization. Attention windows and
caps follow each layer's serving policy. The [vocabulary loss](b2_torch_lm.md)
can reuse the embedding parameter and split both class and row ranges.
Shared weights remain tied through module conversion and ordinary or
assigning state-dictionary loads.

Routed layers apply the configured expert selection, per-expert
feed-forward network and optional dense shared expert. The optional
`balance` loss is the expert count times the inner product of mean
probabilities and normalized assignment counts. The optional `router_z`
term is the mean squared log partition of raw gate logits. Only enabled
rows contribute. Assignment counts are held fixed during differentiation.
Auxiliary terms average over routed layers and add to the token loss.
For sigmoid routing, the balance statistic normalizes probabilities over
all experts before applying selection. These penalties are selectable
training objectives. The pretrained inference function is unchanged.

## Pass a checkpoint to serving

```python
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import torch
from aigpu_serve.model import Decoder as ServingDecoder
from aigpu_torch.decoder import Decoder
from aigpu_torch.kernels import Session

config = dict(model_type="qwen2", vocab_size=27, hidden_size=12,
              num_hidden_layers=1, num_attention_heads=3,
              num_key_value_heads=1, intermediate_size=14,
              max_position_embeddings=32)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session, TemporaryDirectory() as root:
    path = Path(root) / "snapshot"
    trained = Decoder(session, config)
    receipt = trained.save_pretrained(path, max_shard_bytes=4096)
    receipt.verify()
    restored = Decoder.open(session, path)
    tokens = torch.tensor([[2, 1, 7, 9]])
    with ServingDecoder.from_arrays(restored.config, restored.arrays()) as serving:
        reference = torch.from_numpy(serving.logits(tokens[0].tolist()))
    torch.testing.assert_close(trained(tokens)[0], reference, rtol=3.e-5, atol=3.e-5)
```

The importer copies bounded decoded slices into a fresh model, checks
representability in the training dtype and splits grouped projections
without retaining checkpoint storage. `segments` exposes canonical row
ranges, including expert stack indices. `arrays(gradients=True)` returns
copies of the gradients present in the serving inventory. A tied head
has a single embedding entry. The routed score correction is a buffer.

`save_pretrained` publishes a new directory for a single local writer.
Pause training while taking the snapshot. The SDK writes a complete
dictionary of F32, BF16 or F16 tensors, checks digests and reopens the
staged directory via the serving reader before publication. A shard
must fit its largest tensor. Export packs all payloads in host memory.
The generated configuration contains only fields needed to recreate
the supported model. Supply tokenization separately. Optimizer state
and trained rotary offsets require a PyTorch checkpoint. A nonzero
offset prevents silently exporting a different serving function.

`Options` limits initial parameter storage including correction buffers,
token count, document visibility and requested dense vocabulary scores.
These limits exclude autograd state, diagnostic tensors, parameter
conversions, the SDK writer's temporary copies and allocator overhead.
Use `Storage` to bound decoded reads and checkpoint payloads. A
`Session` budget applies to each native call. A device module runs the
explicit kernels on RV64. Module orchestration, tensor packing and
auxiliary objectives still use PyTorch.

## Reproduce

Use the [kernel setup](b2_torch_kernels.md#reproduce) with a matching
library and RV64 tile module. Include `tests/python/aigpu_torch` in
`PYTHONPATH`. The final comparison optionally uses locally initialized
Transformers 4.57.6 models without any downloaded weights.

```sh
python -W error -m unittest -v test_decoder test_decoder_load
VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank VORTEX_CP_POLL_TIMEOUT_S=240 \
  python "$SRC/tests/python/aigpu_torch/decoder_roundtrip.py"
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  python "$SRC/tests/python/aigpu_torch/decoder_transformers.py"
```
