# SPDX-License-Identifier: Apache-2.0
"""Bridge packed PyTorch parameters to the serving inventory and SDK checkpoint writer."""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import sys
import tempfile

import torch

from aigpu_sdk.checkpoint import save_weights
from aigpu_sdk.safetensors_io import TensorData
from aigpu_serve.inventory import EMBEDDINGS, HEAD, NORM
from aigpu_serve.parameters import ParameterSource, SafeWeights, Storage

from ..kernels import ResourceError
from ..kernels.execution import check, integer
from ..nn.base import boolean
from .configuration import checkpoint_config


_TYPES = {torch.float32: "F32", torch.bfloat16: "BF16", torch.float16: "F16"}


@dataclass(frozen=True, slots=True, eq=False)
class Segment:
    """A contiguous row interval of a canonical tensor in training storage."""

    parameter: torch.Tensor
    first: int
    length: int
    expert: int | None = None

    def view(self, gradient=False):
        data = self.parameter.grad if gradient else self.parameter
        if data is None:
            return None
        if self.expert is not None:
            data = data[self.expert]
        return data.narrow(0, self.first, self.length)


def _regular(attention, projection, field):
    index = ("q_proj", "k_proj", "v_proj").index(projection)
    qkv = attention.qkv
    parameter = qkv.matrix.weight if field == "weight" else qkv.bias
    layout = qkv.layout
    if not layout.grouped:
        yield Segment(parameter, sum(layout.lengths[:index]), layout.lengths[index])
        return
    widths = layout.group_widths
    offset = sum(widths[:index])
    for group in range(layout.kv_heads):
        yield Segment(parameter, group * sum(widths) + offset, widths[index])


def _mlp(mlp, spec, path):
    if spec.expert is not None:
        op = path[-2].removesuffix("_proj")
        key = op if path[-1] == "weight" else op + "_bias"
        return getattr(mlp.routed, key)
    if path[0] == "gate":
        return mlp.routed.router.weight if path[-1] == "weight" else mlp.routed.correction
    if path[0] == "shared_expert_gate":
        return mlp.shared_gate.weight
    if path[0] in ("shared_expert", "shared_experts"):
        mlp = mlp.shared
    return getattr(getattr(mlp, path[-2]), path[-1])


def _resolve(model, spec):
    if spec.name == EMBEDDINGS:
        parameter = model.embed_tokens.weight
    elif spec.name == HEAD:
        parameter = model.lm_head.weight
    elif spec.name == NORM:
        parameter = model.norm.weight
    else:
        layer = model.layers[spec.layer]
        path = spec.name.split(".")[3:]
        if path[0] == "mlp":
            parameter = _mlp(layer.mlp, spec, path[1:])
        elif path[0] == "self_attn" and model.config.latent is None and path[1] != "o_proj":
            yield from _regular(layer.self_attn, *path[1:])
            return
        else:
            parameter = layer.get_parameter(".".join(path))
    yield Segment(parameter, 0, spec.shape[0], spec.expert)


def segments(model, name):
    """Map a serving weight to training views in canonical row order."""
    spec = model.inventory[name]
    pieces = tuple(_resolve(model, spec))
    check(sum(p.length for p in pieces) == spec.shape[0], f"wrong number of rows for {name}")
    for part in pieces:
        check(isinstance(part.parameter, torch.Tensor) and part.parameter.dtype in _TYPES,
              f"unsupported parameter type for {name}")
        check(tuple(part.view().shape) == (part.length, *spec.shape[1:]), f"shape mismatch for {name}")
    return pieces


@torch.no_grad()
def copy_into(model, source):
    """Initialize a new, unpublished decoder using bounded rows from a validated source."""
    check(isinstance(source, ParameterSource) and source.config == model.config, "weight source mismatch")
    for spec in model.inventory:
        if spec.alias:
            continue
        row = 0
        for part in segments(model, spec.name):
            target = part.view()
            for start, array in source.tiles(spec.name, row, row + part.length):
                values = torch.from_numpy(array.copy()).to(dtype=target.dtype)
                check(torch.isfinite(values).all().item(), f"{spec.name} overflows {target.dtype}")
                target.narrow(0, start - row, len(values)).copy_(values)
            row += part.length


def _exportable(model):
    if model.config.tied:
        check(model.embed_tokens.weight is model.lm_head.weight, "decoder embedding tie was broken")
    offset = model.rotary.log_offset
    if offset is not None:
        check(not torch.count_nonzero(offset.detach().cpu()).item(),
              "learned rotary frequencies need a PyTorch state dictionary")


def _snapshot(model, spec, dtype, gradient=False):
    parts = segments(model, spec.name)
    if gradient and parts[0].parameter.grad is None:
        return None
    result = torch.empty(spec.shape, dtype=dtype, device="cpu")
    row = 0
    for segment in parts:
        values = segment.view(gradient)
        check(values is not None and values.layout == torch.strided, f"expected dense data for {spec.name}")
        result.narrow(0, row, segment.length).copy_(values.detach())
        row += segment.length
    check(torch.isfinite(result).all().item(), f"nonfinite checkpoint data in {spec.name}")
    return result


def arrays(model, *, gradients=False, byte_limit=1 << 30):
    """Copy canonical FP32 arrays, omitting aliases and parameters with no gradient."""
    boolean(gradients, "gradients")
    integer(byte_limit, "snapshot byte limit", 1, (1 << 63) - 1)
    if not gradients:
        _exportable(model)
    if model.inventory.summarize().expanded_bytes > byte_limit:
        raise ResourceError("decoder arrays exceed snapshot budget")
    values = {}
    for spec in model.inventory:
        if not spec.alias:
            result = _snapshot(model, spec, torch.float32, gradients)
            if result is not None:
                values[spec.name] = result.numpy()
    return values


def _pack(model, dtype, storage):
    check(sys.byteorder == "little", "writing B2 tensors requires a little-endian host")
    check(dtype is None or dtype in _TYPES, "unsupported export dtype")
    payload = {}
    used = 0
    for spec in model.inventory:
        if spec.alias:
            continue
        target = dtype or segments(model, spec.name)[0].parameter.dtype
        used += spec.elements * target.itemsize
        if used > storage.payload_limit:
            raise ResourceError("decoder exceeds checkpoint payload budget")
        tensor = _snapshot(model, spec, target)
        data = tensor.view(torch.uint8).numpy().tobytes()
        payload[spec.name] = TensorData(_TYPES[target], spec.shape, data)
    return payload


def save_pretrained(model, directory, *, dtype=None, max_shard_bytes=2 << 30, storage=Storage()):
    """Stage parameters, re-read every tensor and publish one new local checkpoint directory."""
    check(isinstance(storage, Storage), "invalid checkpoint storage limits")
    _exportable(model)
    data = checkpoint_config(model.config)
    target = Path(directory).absolute()
    if target.parent != target.parent.resolve(strict=True):
        raise ValueError("ambiguous output parent")
    if os.path.lexists(target):
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        stage = Path(work) / "decoder"
        receipt = save_weights(stage, _pack(model, dtype, storage), metadata={"format": "pt"},
                               max_shard_bytes=max_shard_bytes, chunk_bytes=storage.chunk_bytes,
                               limits=storage.limits())
        (stage / "config.json").write_text(json.dumps(data, sort_keys=True, indent=2, allow_nan=False)
                                            + "\n", encoding="utf-8")
        receipt.verify(limits=storage.limits())
        with SafeWeights.open(stage, storage=storage) as saved:
            check(saved.config == model.config, "exported configuration changed")
            saved.audit(scan=True)
        if os.path.lexists(target):
            raise FileExistsError(target)
        stage.rename(target)
    return replace(receipt, path=target)
