# SPDX-License-Identifier: Apache-2.0
"""Named factor interchange with conventional linear and Conv2d safetensors layouts."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib

from ..ir import InvalidIR, Tensor, TensorType
from ..ir.codec import decode_json, encode_json
from ..ir.types import check_name
from ..training.data import signature
from .bank import Bank
from .config import MAX_TARGETS
from .plan import Plan


FORMAT = "aigpu.adapters.named.v1"
MAX_MAP = 4 << 20


@dataclass(frozen=True, slots=True)
class Binding:
    """Exact external keys. Deltas, scaling and transpose flags remain in the recipe."""

    weight: str
    a: str
    b: str
    magnitude: str | None = None

    def __post_init__(self):
        check_name(self.weight, "projection name")
        for key in self.keys:
            if (type(key) is not str or not key or len(key) > 512 or key == "__metadata__"
                    or not key.isascii() or not key.isprintable() or key.strip() != key):
                raise InvalidIR("expected a printable external tensor key of at most 512 bytes")

    @property
    def keys(self):
        return (self.a, self.b) if self.magnitude is None else (self.a, self.b, self.magnitude)

    def resolve(self, layer):
        """Use module-style A and B shapes, with groups encoded in output channels."""
        if (layer.magnitude is None) != (self.magnitude is None):
            raise InvalidIR(f"{self.weight}: incorrect magnitude binding for direction mode")
        g = layer.geometry
        rank = layer.target.rank
        if g.convolution:
            a = (rank*g.groups, *g.base.shape[1:])
            b = (g.outputs*g.groups, rank, 1, 1)
        else:
            a, b = (rank, g.features), (g.outputs, rank)
        yield layer.a, self.a, TensorType(a, layer.dtype)
        yield layer.b, self.b, TensorType(b, layer.dtype)
        if self.magnitude is not None:
            yield layer.magnitude, self.magnitude, TensorType((g.outputs*g.groups,), "fp32")


@dataclass(frozen=True, slots=True)
class NameMap:
    bindings: tuple[Binding, ...]

    def __post_init__(self):
        if (type(self.bindings) not in (tuple, list) or not 1 <= len(self.bindings) <= MAX_TARGETS
                or not all(type(b) is Binding for b in self.bindings)):
            raise InvalidIR("expected a nonempty sequence of adapter bindings")
        if len(set(b.weight for b in self.bindings)) != len(self.bindings):
            raise InvalidIR("duplicate source projection")
        names = [key for b in self.bindings for key in b.keys]
        if len(set(names)) != len(names):
            raise InvalidIR("each external factor key must be unique")
        object.__setattr__(self, "bindings", tuple(sorted(self.bindings, key=lambda b: b.weight)))

    @classmethod
    def modules(cls, plan, *, prefix=""):
        """Generate deterministic module keys for a caller-selected prefix."""
        if type(plan) is not Plan or type(prefix) is not str:
            raise InvalidIR("expected an adapter plan and optional key prefix")
        bindings = []
        for layer in plan.layers:
            weight = layer.geometry.weight
            stem = prefix+weight.removesuffix(".weight")
            magnitude = stem+".lora_magnitude_vector" if layer.magnitude is not None else None
            bindings.append(Binding(weight, stem+".lora_A.weight", stem+".lora_B.weight", magnitude))
        return cls(bindings)

    def dumps(self, *, pretty=False):
        payload = encode_json({"format": FORMAT, "bindings": [asdict(b) for b in self.bindings]},
                              pretty=pretty)
        if len(payload) > MAX_MAP:
            raise InvalidIR("named adapter map exceeds the document limit")
        return payload

    @classmethod
    def loads(cls, raw):
        data = decode_json(raw, limit=MAX_MAP)
        if (type(data) is not dict or set(data) != {"format", "bindings"}
                or data["format"] != FORMAT or type(data["bindings"]) is not list
                or len(data["bindings"]) > MAX_TARGETS):
            raise InvalidIR("invalid named adapter mapping")
        entries = []
        for item in data["bindings"]:
            if type(item) is not dict or set(item) != {"weight", "a", "b", "magnitude"}:
                raise InvalidIR("malformed adapter key binding")
            entries.append(Binding(**item))
        return cls(entries)

    def resolve(self, plan):
        if type(plan) is not Plan or tuple(b.weight for b in self.bindings) != tuple(plan.base):
            raise InvalidIR("adapter binding list differs from the selected projection set")
        return tuple(record for b, layer in zip(self.bindings, plan.layers, strict=True)
                     for record in b.resolve(layer))

    def _metadata(self, plan):
        return {"format": FORMAT, "plan_sha256": plan.digest,
                "bindings_sha256": hashlib.sha256(self.dumps()).hexdigest()}

    def export(self, bank, path, *, max_shard_bytes=2 << 30):
        from ..frontend import write_checkpoint

        if type(bank) is not Bank:
            raise InvalidIR("expected an adapter bank to export")
        ports = self.resolve(bank.plan)
        # Canonical row-major group prefixes fold into the first axis
        # without any arithmetic, preserving BF16 and signed zero bits.
        data = {key: Tensor(spec, bank.values[name].data) for name, key, spec in ports}
        metadata = {**self._metadata(bank.plan), "bank_sha256": bank.digest}
        return write_checkpoint(path, data, metadata=metadata, max_shard_bytes=max_shard_bytes)

    def read(self, plan, path, *, foreign=False, allow_extra=False, expected_sha256=None):
        """Foreign weights require explicit opt-in to unverified base and scaling provenance."""
        from aigpu_sdk.weights import open_weights
        from ..frontend import load_bindings

        if type(foreign) is not bool or type(allow_extra) is not bool or (allow_extra and not foreign):
            raise InvalidIR("only foreign checkpoints can include additional keys")
        ports = self.resolve(plan)
        specs = {name: spec for name, _, spec in ports}
        bindings = {name: key for name, key, _ in ports}
        with open_weights(path) as store:
            metadata = dict(store.metadata)
            if not foreign:
                expected = self._metadata(plan)
                if (set(metadata) != {*expected, "bank_sha256"}
                        or any(metadata[k] != value for k, value in expected.items())):
                    raise InvalidIR("named adapter provenance disagrees with this plan or mapping")
                for key in bindings.values():
                    if key not in store or dict(store.shard_metadata(key)) != metadata:
                        raise InvalidIR("named adapter shard metadata mismatch")
            recorded = load_bindings(signature(specs), store, bindings, exact=not allow_extra,
                                     max_bytes=plan.parameter_bytes)
        result = plan.bind({k: Tensor(t, recorded[k].data) for k, t in plan.parameters.items()})
        if not foreign and result.digest != metadata["bank_sha256"]:
            raise InvalidIR("named tensors do not reconstruct the exported adapter bank")
        if expected_sha256 is not None and result.digest != expected_sha256:
            raise InvalidIR("named tensors differ from the pinned adapter identity")
        return result
