# SPDX-License-Identifier: Apache-2.0
"""Self-contained RV64 tile executables with an embedded, replayable compiler recipe."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .. import rv64
from ..bundle import publish_new, read_file
from ..ir import fingerprint, loads
from ..ir.codec import decode_json, encode_json
from ..rv64.artifact import _FILE_LIMITS, _input_files
from ..rv64.build import Identity, Records, sha256
from ..rv64.elf import MAX_ELF, resolve
from ..rv64.plan import PROFILE, TARGET
from ..rv64.process import Deadline
from ..rv64.repository import file_records
from .encoding import Directory, NOTE, emit, require
from .footprint import Constraints, Footprint, Signature


FORMAT = "aigpu.rv64x.executable.v1"
MAX_NOTE = 64 << 10
MAX_OPTIONS = 1 << 20
MAX_IDENTITY = 1 << 20
_SECTIONS = {
    ".aigpu.graph": "graph.json",
    ".aigpu.launch": "launch.bin",
    ".aigpu.dump": "kernel.dump",
    ".aigpu.transcript": "build.log",
    ".aigpu.rt": "records/runtime.stamp",
    ".aigpu.simx": "records/model.stamp",
    ".aigpu.app": "records/application.stamp",
}


def _note(module, fields):
    plan = module.plan
    record = {
        "format": FORMAT,
        "target": TARGET,
        "profile": PROFILE,
        "graph_sha256": fingerprint(plan.source),
        "plan_sha256": plan.digest(),
        "vxbin_sha256": module.image.vxbin_sha256,
        "runtime_root": module.records.runtime_root,
        "identity_sha256": module.identity.digest(),
        "stage_count": len(plan.stages),
        "build_inputs": file_records(_input_files(plan)),
        "sections": file_records(fields),
    }
    data = encode_json(record)
    require(len(data)+24 <= MAX_NOTE, "deployment note exceeds limit")
    return data


def encode(module: rv64.Module) -> bytes:
    """Emit ELF64 from a compiler-linked module without relinking its instructions."""
    require(type(module) is rv64.Module, "expected a compiled RV64 module")
    fields = {name: module.files[key] for name, key in _SECTIONS.items()}
    fields[".aigpu.options"] = encode_json(module.plan.options.describe())
    fields[".aigpu.identity"] = encode_json(dict(module.identity.files))
    require(len(fields[".aigpu.options"]) <= MAX_OPTIONS, "scheduling options exceed byte limit")
    require(len(fields[".aigpu.identity"]) <= MAX_IDENTITY, "build identity exceeds byte limit")
    functions = tuple(s.symbol for s in module.plan.stages)
    image = resolve(module.files["kernel.elf"], functions)
    require(image.flatten() == module.vxbin, "source module disagrees with ELF recovery")
    data = emit(image, _note(module, fields), fields)
    recovered = resolve(data, functions)
    require(recovered.flatten() == module.vxbin, "emission changed launch memory or export order")
    return data


def _restore(data, directory, deadline):
    """Replay the frontend, scheduling and host validators without a compiler subprocess."""
    note = decode_json(directory.metadata(NOTE, limit=MAX_NOTE), limit=MAX_NOTE)
    require(type(note) is dict and note.get("format") == FORMAT and note.get("target") == TARGET
            and note.get("profile") == PROFILE, "unknown compiler note")
    fields = {name: directory.metadata(name, limit=_FILE_LIMITS[key]) for name, key in _SECTIONS.items()}
    fields[".aigpu.options"] = directory.metadata(".aigpu.options", limit=MAX_OPTIONS)
    fields[".aigpu.identity"] = directory.metadata(".aigpu.identity", limit=MAX_IDENTITY)
    require(note.get("sections") == file_records(fields), "embedded record lengths or digests differ")
    graph = loads(fields[".aigpu.graph"])
    require(fingerprint(graph) == note.get("graph_sha256"), "graph differs from note")
    identity = Identity.parse(decode_json(fields[".aigpu.identity"], limit=MAX_IDENTITY))
    require(identity.digest() == note.get("identity_sha256"), "unexpected build identity")
    options = rv64.Options.parse(decode_json(fields[".aigpu.options"], limit=MAX_OPTIONS))
    plan = rv64.lower(graph, options)
    require(plan.digest() == note.get("plan_sha256"), "lowering differs from deployment plan")
    inputs = _input_files(plan)
    require(file_records(inputs) == note.get("build_inputs"), "host or device sources changed")
    require(inputs["launch.bin"] == fields[".aigpu.launch"], "inconsistent launch records")
    records = Records(note.get("runtime_root"), fields[".aigpu.rt"], fields[".aigpu.simx"],
                      fields[".aigpu.app"])
    functions = tuple(s.symbol for s in plan.stages)
    contents = resolve(data, functions)
    vxbin = contents.flatten()
    require(sha256(vxbin) == note.get("vxbin_sha256"), "linked image differs from note")
    files = {
        **inputs, **records.files(),
        "kernel.elf": data, "kernel.vxbin": vxbin,
        "kernel.dump": fields[".aigpu.dump"], "build.log": fields[".aigpu.transcript"],
    }
    module = rv64.Module(plan, identity, records, files, deadline)
    require(data == encode(module), "noncanonical executable bytes or metadata")
    return module


@dataclass(frozen=True, slots=True, init=False, eq=False)
class Program:
    """A revalidated device-side ELF and the exact matching launch contract.

    Use only compiler output from a trusted producer. Structural replay
    and content digests detect mismatches. They cannot authenticate a
    producer or prove a native function implements its claimed source.
    """

    module: rv64.Module = field(repr=False)
    directory: Directory = field(repr=False)
    signature: Signature
    footprint: Footprint
    graph_sha256: str
    digest: str

    def __init__(self, data: bytes, *, expected_sha256: str | None = None, timeout_s=30):
        self._load(data, expected_sha256, Deadline.after(timeout_s))

    def _load(self, data, expected, deadline):
        require(not hasattr(self, "module"), "cannot replace a verified executable")
        directory = Directory(data)
        digest = sha256(data)
        if expected is not None:
            require(digest == expected, "ELF differs from expected digest")
        deadline.remaining("executable validation")
        module = _restore(data, directory, deadline)
        footprint = Footprint.of(module)
        Constraints().check(footprint)
        deadline.remaining("executable validation")
        object.__setattr__(self, "module", module)
        object.__setattr__(self, "directory", directory)
        object.__setattr__(self, "footprint", footprint)
        object.__setattr__(self, "signature", Signature.of(module.plan.source))
        object.__setattr__(self, "graph_sha256", fingerprint(module.plan.source))
        object.__setattr__(self, "digest", digest)

    @classmethod
    def read(cls, path: str | Path, *, expected_sha256=None, timeout_s=30):
        return cls(read_file(path, limit=MAX_ELF), expected_sha256=expected_sha256, timeout_s=timeout_s)

    @classmethod
    def from_module(cls, module: rv64.Module, *, timeout_s=30):
        """Emit, reopen, reconstruct and independently check a deployment image."""
        image = cls(encode(module), timeout_s=timeout_s)
        require(image.module.vxbin == module.vxbin and image.module.inventories == module.inventories,
                "deployment changed instruction selection")
        require(image.module.plan.descriptor() == module.plan.descriptor(),
                "deployment changed launch geometry")
        return image

    @property
    def data(self):
        return self.module.files["kernel.elf"]

    @property
    def loader(self):
        """Return the aligned footer variant used by the SimX dispatcher."""
        return self.module.image.loader_bytes(self.module.vxbin)

    @property
    def note(self):
        return decode_json(self.directory.metadata(NOTE, limit=MAX_NOTE), limit=MAX_NOTE)

    @property
    def name(self):
        return self.module.plan.source.name

    def write(self, path: str | Path):
        publish_new(path, self.data)

    def section(self, name: str):
        return self.directory.read(name)

    def run(self, session: rv64.Session, inputs, destination=None, *, timeout_s=120,
            constraints=Constraints()):
        """Use the native session only. No hidden reference or fallback execution."""
        require(type(session) is rv64.Session, "a live RV64 session is required")
        require(type(constraints) is Constraints, "invalid dispatch constraints")
        constraints.check(self.footprint)
        self.signature.check(inputs)
        return session.run(self.module, inputs, destination, timeout_s=timeout_s)

    def verify(self, inputs, destination, *, expected_sha256=None, tolerance=rv64.Tolerance()):
        """Reopen and verify a published native run using the original TensorIR graph."""
        self.signature.check(inputs)
        return rv64.verify_run(self.module, inputs, destination, expected_sha256=expected_sha256,
                               tolerance=tolerance)

    def describe(self):
        return {
            "format": FORMAT, "name": self.name, "target": TARGET, "profile": PROFILE,
            "graph_sha256": self.graph_sha256, "elf_sha256": self.digest,
            "module_sha256": self.module.digest(), "identity_sha256": self.module.identity.digest(),
            "plan_sha256": self.module.plan.digest(), "vxbin_sha256": self.module.image.vxbin_sha256,
            "signature": self.signature.describe(), "footprint": self.footprint.describe(),
        }
