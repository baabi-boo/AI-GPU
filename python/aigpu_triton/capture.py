# SPDX-License-Identifier: Apache-2.0
"""Export and independently verify a launch against a source specialization and inputs."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Mapping

from aigpu_cc import Builder, Tensor, reference, rv64
from aigpu_cc.bundle import publish_new, read_file
from aigpu_cc.ir.codec import decode_json, encode_json, type_record
from aigpu_cc.rv64.repository import create

from .archive import Archive
from .contracts import require
from .kernel import Compilation
from .runtime import Native, Reference, Report


_FORMAT = "aigpu.jit.capture.v1"
_MAX_RECEIPT = 1 << 20


def feeds(variant: Compilation, path: str | Path | None) -> dict[str, Tensor]:
    """Read exactly the live pointer and scalar values, omitting pure destinations."""
    from aigpu_cc.frontend import read_checkpoint

    if not variant.input_names:
        require(path is None, "a constant kernel needs no input checkpoint")
        return {}
    require(path is not None, f"provide --inputs containing {variant.input_names}")
    return read_checkpoint(variant.graph, path, max_bytes=variant.usage.argument_bytes)


def _payload(values: Mapping[str, Tensor]) -> dict:
    return {k: {"type": type_record(v.type), "sha256": v.digest()} for k, v in values.items()}


def _receipt(variant: Compilation, inputs, outputs, module, result) -> bytes:
    body = {
        "format": _FORMAT,
        "archive_sha256": Archive(variant).digest(),
        "kernel_key": variant.key(),
        "target": "reference" if module is None else "simx-rv64",
        "inputs": _payload(inputs),
        "outputs": _payload(outputs),
        "module_sha256": module.digest() if module is not None else None,
        "run_sha256": result.digest() if result is not None else None,
    }
    raw = encode_json(body)
    require(len(raw) <= _MAX_RECEIPT, "capture receipt exceeds the size limit")
    return raw


@dataclass(frozen=True, slots=True)
class Capture:
    receipt: bytes
    outputs: Mapping[str, Tensor]
    comparisons: tuple[rv64.Comparison, ...]
    profile: rv64.Profile | None

    def digest(self) -> str:
        return hashlib.sha256(self.receipt).hexdigest()

    def describe(self) -> dict:
        return {
            **decode_json(self.receipt),
            "capture_sha256": self.digest(),
            "device_comparisons": [check.describe() for check in self.comparisons],
        }


def capture(variant: Compilation, arguments: Mapping[str, object], directory: str | Path, *,
            launch: Reference | Native, shard_bytes: int = 2 << 30) -> Capture:
    """Record validated returns under the pointer names. Publish the receipt last."""
    from aigpu_cc.frontend import write_checkpoint

    require(type(launch) in (Native, Reference) and not launch.writeback,
            "capture requires a reference or device backend without writeback")
    if type(launch) is Native:
        require(launch.destination is None, "the capture owns the transcript directory")
        require(launch.compare is not None, "a native capture requires an explicit comparison")
    inputs = variant.inputs(arguments)
    root = create(directory)
    if type(launch) is Native:
        from dataclasses import replace

        launch = replace(launch, destination=root / "run")
    report: Report = variant.run(inputs, launch=launch)
    module = profile = None
    if report.result is not None:
        module = report.executable.module
        module.write(root / "module")
        profile = report.profile
    raw = _receipt(variant, inputs, report.outputs, module, report.result)
    checked = Capture(raw, report.outputs, report.comparisons, profile)
    receipt = write_checkpoint(root / "outputs", report.outputs, max_shard_bytes=shard_bytes,
                               metadata={"kernel_key": variant.key(), "capture_sha256": checked.digest()})
    receipt.verify()
    publish_new(root / "capture.json", raw)
    return checked


def _read_outputs(variant, root: Path, digest: str):
    from aigpu_cc.frontend import load_bindings
    from aigpu_sdk.weights import open_weights

    builder = Builder("published")
    names = []
    for name in variant.output_names:
        arg = variant.signature.named(name)
        names.append(builder.input(name, arg.spec))
    witness = builder.finish(*names)
    with open_weights(root / "outputs") as checkpoint:
        require(dict(checkpoint.metadata) == {"kernel_key": variant.key(), "capture_sha256": digest},
                "checkpoint refers to another kernel or capture")
        return load_bindings(witness, checkpoint, exact=True, max_bytes=variant.usage.argument_bytes)


def verify(variant: Compilation, arguments: Mapping[str, object], directory: str | Path, *,
           expected_sha256: str | None = None, tolerance: rv64.Tolerance = rv64.Tolerance(),
           limits: reference.Limits = reference.Limits(), target: str) -> Capture:
    """Replay archived device bytes or reevaluate the selected reference. Never run an ELF."""
    require(target in ("simx-rv64", "reference"), "select reference or simx-rv64 for verification")
    root = Path(directory)
    raw = read_file(root / "capture.json", limit=_MAX_RECEIPT)
    digest = hashlib.sha256(raw).hexdigest()
    if expected_sha256 is not None:
        require(digest == expected_sha256, "capture differs from supplied digest")
    body = decode_json(raw)
    require(type(body) is dict and body.get("format") == _FORMAT, "invalid capture")
    require(body.get("archive_sha256") == Archive(variant).digest(),
            "capture refers to another specialization archive")
    require(body.get("target") == target, f"expected a {target} capture")
    inputs = variant.inputs(arguments)
    require(body.get("inputs") == _payload(inputs), "capture inputs changed")
    module = result = profile = None
    comparisons = ()
    if target == "simx-rv64":
        module = rv64.Module.read(root / "module", expected_sha256=body.get("module_sha256"))
        require(module.plan.source == variant.graph, "native module uses another graph")
        verified = rv64.verify_run(module, inputs, root / "run", expected_sha256=body.get("run_sha256"),
                                   tolerance=tolerance, limits=limits)
        result = verified.result
        comparisons = verified.comparisons
        profile = rv64.Profile(module, result)
        values = result.outputs
    else:
        require(tolerance == rv64.Tolerance(), "host capture verification uses bitwise comparison")
        values = reference.evaluate(variant.graph, inputs, limits=limits)
    outputs = variant.outputs(values)
    require(raw == _receipt(variant, inputs, outputs, module, result),
            "capture differs from the checked invocation")
    require(outputs == _read_outputs(variant, root, digest), "exported outputs differ from readback")
    return Capture(raw, outputs, comparisons, profile)
