# SPDX-License-Identifier: Apache-2.0
"""Reproducible multi-batch accuracy qualification of a packed TensorIR deployment."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import hashlib
from pathlib import Path

from aigpu_sdk.weights import open_weights

from ..bundle import publish_new, read_file
from ..frontend import read_checkpoint
from ..ir import Graph, InvalidIR, Tensor, TensorType, fingerprint
from ..ir.codec import encode_json
from ..ir.types import MAX_ADDRESS, check_name, integer
from ..reference import Limits, element_work, evaluate
from .checkpoint import Archive
from .classes import Classification, Scores, classify
from .deployment import Deployment
from .drift import Assessment, Thresholds, difference
from .manifest import _digest


VERSION = "aigpu.packed-qualification.v1"
MAX_EVIDENCE = 64 << 20


@dataclass(frozen=True, slots=True)
class Gates:
    numeric: Thresholds = Thresholds()
    classification: Classification | None = None
    taps: bool = False

    def __post_init__(self):
        if (type(self.numeric) is not Thresholds or type(self.taps) is not bool
                or self.classification is not None and type(self.classification) is not Classification):
            raise InvalidIR("expected numeric, classification and tap settings")

    @classmethod
    def parse(cls, item):
        if type(item) is not dict or set(item)-{"numeric", "classification", "taps"}:
            raise InvalidIR("gates may specify numeric, classification and taps")
        numeric = item.get("numeric", {})
        if type(numeric) is not dict or set(numeric)-set(Thresholds.__slots__):
            raise InvalidIR("unrecognized numeric threshold")
        classes = item.get("classification")
        if classes is not None:
            if (type(classes) is not dict or "output" not in classes
                    or set(classes)-set(Classification.__slots__)):
                raise InvalidIR("classification requires output and valid class gates")
            classes = Classification(**classes)
        return cls(Thresholds(**numeric), classes, item.get("taps", False))


@dataclass(frozen=True, slots=True)
class Bounds:
    """Resource policy independent of the deployment's conversion settings."""

    reference: Limits = Limits()
    max_batches: int = 1024
    max_read: int = 256 << 20
    max_results: int = 256 << 20
    max_classes: int = 262_144
    max_total_work: int = 5_000_000_000
    max_records: int = 32_768

    def __post_init__(self):
        if type(self.reference) is not Limits:
            raise InvalidIR("expected reference evaluation limits")
        integer(self.max_batches, "batch count", 1, 16_384)
        integer(self.max_read, "batch read bytes", 1, MAX_ADDRESS)
        integer(self.max_results, "batch result bytes", 1, MAX_ADDRESS)
        integer(self.max_classes, "class limit", 1, 1 << 24)
        integer(self.max_total_work, "corpus work", 1, (1 << 63)-1)
        integer(self.max_records, "comparison records", 1, 65_536)


@dataclass(frozen=True, slots=True)
class Batch:
    """An exact baseline input checkpoint and optional checkpoint containing only 'labels'."""

    name: str
    inputs: Path | None
    labels: Path | None = None
    sha256: str | None = None

    def __post_init__(self):
        check_name(self.name, "batch")
        for key in ("inputs", "labels"):
            value = getattr(self, key)
            if value is not None:
                if not isinstance(value, (str, Path)) or not str(value):
                    raise InvalidIR(f"provide a path for {key}")
                object.__setattr__(self, key, Path(value))
        if self.sha256 is not None:
            _digest(self.sha256)

    def _labels(self, spec: TensorType | None):
        if self.labels is None:
            return None
        if spec is None:
            raise InvalidIR(f"{self.name}: labels supplied without classification settings")
        with open_weights(self.labels) as data:
            if set(data) != {"labels"}:
                raise InvalidIR(f"{self.name}: expected a single labels checkpoint key")
            shape = data.info("labels")
            if shape.dtype != "I32" or shape.shape != spec.shape:
                raise InvalidIR(f"{self.name}: expected labels with type {spec}")
            return Tensor(spec, data.raw("labels"))

    def load(self, graph: Graph, label_type: TensorType | None, maximum: int):
        inputs = read_checkpoint(graph, self.inputs, max_bytes=maximum) if graph.inputs else {}
        labels = self._labels(label_type)
        key = _digest_inputs(inputs, labels)
        if self.sha256 is not None and self.sha256 != key:
            raise InvalidIR(f"{self.name}: input digest mismatch")
        return inputs, labels, key


def _digest_inputs(values: Mapping[str, Tensor], labels: Tensor | None) -> str:
    record = {
        "inputs": {name: tensor.digest() for name, tensor in values.items()},
        "labels": labels.digest() if labels is not None else None,
    }
    return hashlib.sha256(encode_json(record)).hexdigest()


def _work(graph: Graph):
    return sum(element_work(node, tuple(graph.types[i] for i in node.inputs)) for node in graph.nodes)


@dataclass(frozen=True, slots=True)
class Admission:
    baseline: Graph
    converted: Graph
    label_type: TensorType | None
    batches: tuple[Batch, ...]
    read_bytes: int
    result_bytes: int
    total_work: int

    def describe(self):
        return {
            "batch_count": len(self.batches),
            "batch_read_bytes": self.read_bytes,
            "batch_result_bytes": self.result_bytes,
            "total_reference_work": self.total_work,
            "compared": self.baseline.outputs,
            "labeled": self.label_type is not None,
        }


def admit(deployment: Deployment, batches: tuple[Batch, ...] | list[Batch], *,
          gates: Gates = Gates(), bounds: Bounds = Bounds()) -> Admission:
    """Perform shape, work and result admission for the entire suite before any tensor reads."""
    if type(deployment) is not Deployment or type(gates) is not Gates or type(bounds) is not Bounds:
        raise InvalidIR("provide a deployment, accuracy gates and resource bounds")
    if (type(batches) not in (tuple, list) or not 1 <= len(batches) <= bounds.max_batches
            or any(type(b) is not Batch for b in batches)):
        raise InvalidIR(f"provide 1–{bounds.max_batches} batches")
    if len({b.name for b in batches}) != len(batches):
        raise InvalidIR("duplicate qualification batch")
    change = deployment.change
    graph = change.selection.graph
    if any(bool(graph.inputs) != (b.inputs is not None) for b in batches):
        raise InvalidIR("provide exactly one checkpoint per batch for a graph with inputs")
    outputs = set(graph.outputs)
    taps = tuple(p.node for p in change.selection.products if gates.taps and p.node not in outputs)
    names = (*graph.outputs, *taps)
    if (len(names) + int(gates.classification is not None))*len(batches) > bounds.max_records:
        raise InvalidIR("too many comparison records for qualification")
    a = graph.slice(names, keep_inputs=True)
    b = change.graph.slice(names, keep_inputs=True)
    bounds.reference.check(a)
    bounds.reference.check(b)
    labels = {batch.labels is not None for batch in batches}
    if len(labels) != 1:
        raise InvalidIR("supply labels for every batch or for none")
    labeled = labels.pop()
    label_type = None
    classes = gates.classification
    if classes is not None:
        if classes.output not in outputs:
            raise InvalidIR(f"{classes.output}: choose a graph output for classification")
        spec = a.types[classes.output]
        expected = classes.check(spec, labeled=labeled)
        if spec.shape[-1] > bounds.max_classes:
            raise InvalidIR("classification exceeds class limit")
        if labeled:
            label_type = expected
    elif labeled:
        raise InvalidIR("labels require classification gates")
    read_bytes = sum(v.type.nbytes for v in a.inputs)
    external = set(change.external)
    read_bytes += sum(v.type.nbytes for v in b.inputs if v.name in external)
    if label_type is not None:
        read_bytes += label_type.nbytes
    if read_bytes > bounds.max_read:
        raise InvalidIR("qualification inputs exceed batch read limit")
    result_bytes = 2*sum(a.types[name].nbytes for name in names)
    if result_bytes > bounds.max_results:
        raise InvalidIR("qualification outputs exceed batch result limit")
    work = (_work(a) + _work(b))*len(batches)
    if work > bounds.max_total_work:
        raise InvalidIR("invocations exceed corpus work limit")
    return Admission(a, b, label_type, tuple(batches), read_bytes, result_bytes, work)


@dataclass(frozen=True, slots=True)
class Observation:
    name: str
    input_sha256: str
    numeric: Assessment
    classification: Scores | None

    @property
    def accepted(self):
        return self.numeric.accepted and (self.classification is None or self.classification.accepted)

    def describe(self):
        return {
            "name": self.name,
            "input_sha256": self.input_sha256,
            "accepted": self.accepted,
            "numeric": self.numeric.describe(),
            "classification": None if self.classification is None else self.classification.describe(),
        }


@dataclass(frozen=True, slots=True)
class Evidence:
    deployment_sha256: str
    source_sha256: str
    packed_bytes: int
    gates: Gates
    bounds: Bounds
    admission: Admission
    observations: tuple[Observation, ...]

    @property
    def accepted(self):
        return all(o.accepted for o in self.observations)

    @property
    def rejected(self):
        return tuple(o.name for o in self.observations if not o.accepted)

    def cases(self):
        """Re-issue the suite pinned to exact input and label bytes, independent of file location."""
        from dataclasses import replace

        return tuple(replace(batch, sha256=metric.input_sha256)
                     for batch, metric in zip(self.admission.batches, self.observations, strict=True))

    def describe(self):
        return {
            "format": VERSION,
            "execution": "cpu_reference",
            "deployment_sha256": self.deployment_sha256,
            "source_sha256": self.source_sha256,
            "packed_bytes": self.packed_bytes,
            "policy": asdict(self.gates),
            "bounds": asdict(self.bounds),
            "admission": self.admission.describe(),
            "accepted": self.accepted,
            "rejected": self.rejected,
            "batches": [obs.describe() for obs in self.observations],
        }

    def encode(self):
        raw = encode_json(self.describe())
        if len(raw) > MAX_EVIDENCE:
            raise InvalidIR("qualification evidence exceeds the size limit")
        return raw

    def digest(self):
        return hashlib.sha256(self.encode()).hexdigest()

    def write(self, path):
        publish_new(Path(path), self.encode())

    def check(self, path, *, expected_sha256: str | None = None):
        """Compare a fresh run with recorded evidence in full, including every prediction metric."""
        saved = read_file(Path(path), limit=MAX_EVIDENCE)
        if expected_sha256 is not None and hashlib.sha256(saved).hexdigest() != expected_sha256:
            raise InvalidIR("qualification evidence differs from supplied digest")
        if saved != self.encode():
            raise InvalidIR("qualification evidence differs from recomputation")


def _observe(deployment: Deployment, plan: Admission, batch: Batch, gates: Gates, bounds: Bounds,
             archive: Archive | None):
    args, labels, key = batch.load(plan.baseline, plan.label_type, bounds.max_read)
    packed = deployment.change.replay_inputs(args, archive=archive)
    original = evaluate(plan.baseline, args, limits=bounds.reference)
    converted = evaluate(plan.converted, packed, limits=bounds.reference)
    del args, packed
    comparisons = tuple(difference(name, original[name], converted[name], gates.numeric)
                        for name in plan.baseline.outputs)
    count = len(deployment.source.outputs)
    assessment = Assessment(gates.numeric, comparisons[:count], comparisons[count:])
    classification = None
    config = gates.classification
    if config is not None:
        classification = classify(original[config.output], converted[config.output], config,
                                  labels=labels, max_classes=bounds.max_classes)
    return Observation(batch.name, key, assessment, classification)


def qualify(deployment: Deployment, batches: tuple[Batch, ...] | list[Batch], *,
            gates: Gates = Gates(), bounds: Bounds = Bounds(), archive: Archive | None = None) -> Evidence:
    """Run every baseline/packed pair one batch at a time and record all failed gates."""
    plan = admit(deployment, batches, gates=gates, bounds=bounds)
    if not deployment.change.external and archive is not None:
        deployment._parameters(archive)
        archive = None
    results = tuple(_observe(deployment, plan, b, gates, bounds, archive) for b in plan.batches)
    return Evidence(deployment.digest(), fingerprint(deployment.source), deployment.change.selection.nbytes,
                    gates, bounds, plan, results)
