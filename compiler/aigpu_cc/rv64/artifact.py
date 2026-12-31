# SPDX-License-Identifier: Apache-2.0
"""Compile checked graphs into archived RV64 application images for Vortex SimX."""

from __future__ import annotations

from dataclasses import InitVar, dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from ..bundle import read_file
from ..ir import Graph, InvalidIR, dumps, loads
from ..ir.codec import MAX_DOCUMENT, decode_json
from .audit import MAX_DUMP, Inventory, audit
from .build import MAX_RECORD, SUPPORT, Environment, Identity, Records, sha256, supporting_sources
from .dxa import MAX_ISSUE_RECORD
from .elf import MAX_ELF, MAX_VXBIN, Image, inspect_image
from .plan import MAX_STAGES, Options, Plan, lower
from .process import Deadline
from .repository import MAX_MANIFEST, collect, create, manifest_bytes, publish
from .source import MAX_SOURCE, emit_source


FORMAT = "aigpu.simx-rv64.module.v1"
MANIFEST = "module.json"
_FILE_LIMITS = {
    "graph.json": MAX_DOCUMENT,
    "device.cpp": MAX_SOURCE,
    "launch.bin": 28 + (20 + MAX_ISSUE_RECORD) * MAX_STAGES,
    "kernel.elf": MAX_ELF,
    "kernel.vxbin": MAX_VXBIN,
    "kernel.dump": MAX_DUMP,
    "build.log": 4 << 20,
    "records/runtime.stamp": MAX_RECORD,
    "records/model.stamp": MAX_RECORD,
    "records/application.stamp": MAX_RECORD,
    **{name: MAX_RECORD for name in SUPPORT},
}


def _input_files(plan: Plan) -> dict[str, bytes]:
    return {
        "graph.json": dumps(plan.source),
        "device.cpp": emit_source(plan),
        "launch.bin": plan.descriptor(),
        **supporting_sources(),
    }


def _canonical(files: Mapping[str, bytes], expected: Mapping[str, bytes]):
    for name, reference in expected.items():
        if files[name] != reference:
            raise InvalidIR(f"{name}: differs from the current canonical compiler input")


@dataclass(frozen=True, slots=True)
class Module:
    """Immutable, checked module. Only accept native code from a trusted producer."""

    plan: Plan
    identity: Identity
    records: Records = field(repr=False)
    files: Mapping[str, bytes] = field(repr=False)
    deadline: InitVar[Deadline]
    image: Image = field(init=False)
    inventories: tuple[Inventory, ...] = field(init=False)
    _manifest: bytes = field(init=False, repr=False)

    def __post_init__(self, deadline: Deadline):
        if (type(self.plan) is not Plan or type(self.identity) is not Identity
                or type(self.records) is not Records):
            raise InvalidIR("expected an RV64 plan, build identity and compiler records")
        files = dict(self.files)
        if set(files) != set(_FILE_LIMITS):
            raise InvalidIR("inconsistent module files")
        for name, limit in _FILE_LIMITS.items():
            if type(files[name]) is not bytes or len(files[name]) > limit:
                raise InvalidIR(f"invalid native artifact {name}")
        object.__setattr__(self, "files", MappingProxyType(files))
        _canonical(files, _input_files(self.plan))
        _canonical(files, self.records.files())
        resolved = self.records.verify(deadline)
        symbols = tuple(s.symbol for s in self.plan.stages)
        image = inspect_image(files["kernel.elf"], self.vxbin, symbols)
        inventories = audit(image, self.vxbin, files["kernel.dump"])
        for stage, inventory in zip(self.plan.stages, inventories, strict=True):
            matrix = stage.warp_program or stage.mx or stage.wgmma or stage.sparse
            inventory.check_matrix(matrix.instruction if matrix is not None else None)
            if stage.conv:
                barriers = 2 if stage.conv.allocation.slots else 0
                inventory.check_collectives("implicit convolution", 0, barriers)
                if dict(inventory.mix).get("barrier", 0) != barriers:
                    raise InvalidIR(f"{stage.symbol}: an implicit convolution fence was duplicated")
            if stage.sparse:
                inventory.check_collectives("sparse matrix", 0, 2)
                if dict(inventory.mix).get("barrier", 0) != 2:
                    raise InvalidIR(f"{stage.symbol}: a sparse CTA fence was duplicated")
            inventory.check_dxa(stage.dxa.rank if stage.dxa is not None else None)
            if stage.maps is not None:
                entry = image.entries[stage.ordinal-1]
                offset = 16 + entry.pc - image.entry_pc
                stage.maps.verify(self.vxbin[offset:offset+entry.size], pc=entry.pc)
            if stage.flash is not None:
                inventory.check_attention()
            if stage.scan is not None:
                inventory.check_scan(stage.scan.up_sites, stage.scan.index_sites)
            if stage.fold is not None:
                shuffles = stage.fold.butterfly_sites
                barriers = stage.fold.fence_sites
                inventory.check_collectives("cooperative reduction", shuffles, barriers)
                if (len(inventory.butterfly_sites) != shuffles
                        or dict(inventory.mix).get("barrier", 0) != barriers):
                    raise InvalidIR(f"{stage.symbol}: a reduction collective was duplicated")
            if stage.moe is not None:
                inventory.check_collectives("routed expert", 0, stage.moe.barriers)
                if dict(inventory.mix).get("barrier", 0) != stage.moe.barriers:
                    raise InvalidIR(f"{stage.symbol}: an expert CTA fence was duplicated")
            if stage.norm is not None:
                wide = stage.norm.problem.algorithm.value == "wide"
                schedule = stage.norm.candidate.events
                barriers = sum(event.phase.value == "sync" for event in schedule)
                inventory.check_collectives("normalization", 6 if wide else 3, barriers)
                if dict(inventory.mix).get("barrier", 0) != barriers:
                    raise InvalidIR(f"{stage.symbol}: a normalization CTA fence was duplicated")
        object.__setattr__(self, "image", image)
        object.__setattr__(self, "inventories", inventories)
        content = {
            "plan": self.plan.describe(),
            "identity": dict(self.identity.files),
            "runtime_root": self.records.runtime_root,
            "definitions": resolved,
            "image": image.describe(),
            "loader_sha256": sha256(image.loader_bytes(self.vxbin)),
            "instruction_inventory": [item.describe() for item in inventories],
        }
        object.__setattr__(self, "_manifest", manifest_bytes(FORMAT, files, content))

    @property
    def vxbin(self) -> bytes:
        return self.files["kernel.vxbin"]

    def describe(self) -> dict:
        return decode_json(self._manifest, limit=MAX_MANIFEST)

    def digest(self) -> str:
        return sha256(self._manifest)

    def write(self, path: str | Path):
        publish(create(path), self.files, MANIFEST, self._manifest)

    @classmethod
    def read(cls, path: str | Path, *, expected_sha256: str | None = None,
             timeout_s: int = 30) -> Module:
        """Check archives against current source and validator code; never import archived code."""
        deadline = Deadline.after(timeout_s)
        files, raw, content = collect(path, MANIFEST, FORMAT, _FILE_LIMITS,
                                      expected_sha256=expected_sha256)
        if type(content.get("plan")) is not dict:
            raise InvalidIR("missing compilation plan")
        options = Options.parse(content["plan"].get("options"))
        plan = lower(loads(files["graph.json"]), options)
        records = Records(content.get("runtime_root"), files["records/runtime.stamp"],
                          files["records/model.stamp"], files["records/application.stamp"])
        identity = Identity.parse(content.get("identity"))
        result = cls(plan, identity, records, files, deadline)
        if raw != result._manifest:
            raise InvalidIR("module differs from checked compiler plan and image")
        return result


def compile_native(graph: Graph, environment: Environment, options: Options = Options(), *,
                   timeout_s: int = 120) -> Module:
    """Lower, emit and compile one graph against a matching read-only runtime."""
    if type(environment) is not Environment:
        raise InvalidIR("select a configured RV64 build environment")
    deadline = Deadline.after(timeout_s)
    plan = lower(graph, options)
    inputs = _input_files(plan)
    identity = environment.identify()
    with environment.new_job("aigpu-kernel-") as directory:
        job = Path(directory)
        (job / "device.cpp").write_bytes(inputs["device.cpp"])
        transcript = environment.make(job, deadline, kernel=True, runner=False)
        records = environment.records(job)
        files = {
            **inputs,
            **records.files(),
            "build.log": transcript,
        }
        for name in ("kernel.elf", "kernel.vxbin", "kernel.dump"):
            files[name] = read_file(job / name, limit=_FILE_LIMITS[name])
        if read_file(job / "device.cpp", limit=MAX_SOURCE) != inputs["device.cpp"]:
            raise InvalidIR("kernel source changed during compilation")
    identity.compare(environment.identify())
    return Module(plan, identity, records, files, deadline)
