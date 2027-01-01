# SPDX-License-Identifier: Apache-2.0
"""Portable, deterministic ragged requests and exact safetensors exchange."""

from __future__ import annotations

from dataclasses import asdict, fields
from pathlib import Path

from aigpu_cc import Builder, rv64
from aigpu_cc.bundle import publish_new, read_file
from aigpu_cc.frontend import read_checkpoint, write_checkpoint
from aigpu_cc.ir.codec import decode_json, encode_json

from ..contracts import require
from .check import oracle
from .layout import Limits, Shape
from .operations import Operation
from .program import Call, Program
from .result import Result


FORMAT = "aigpu.ragged.request.v1"
MAX_REQUEST = 2 << 20


def request(program: Program) -> dict:
    """A request regenerates the exact layout instead of trusting saved tile positions."""
    require(type(program) is Program, "expected a ragged program")
    return {
        "format": FORMAT,
        "operation": program.operation.describe(),
        "dtype": program.signature.dtype.value,
        "lengths": list(program.shape.lengths),
        "limits": asdict(program.layout.limits),
        "penalty": program.layout.penalty,
    }


def _settings(value, record):
    names = {f.name for f in fields(record) if f.init}
    require(type(value) is dict and set(value) <= names, f"unexpected settings for {record.__name__}")
    return value


def parse(data: bytes | str) -> Program:
    record = decode_json(data, limit=MAX_REQUEST)
    required = {"format", "operation", "dtype"}
    allowed = required | {"lengths", "offsets", "limits", "penalty"}
    require(type(record) is dict and required <= set(record) <= allowed,
            "invalid ragged request fields")
    require(record["format"] == FORMAT, "unknown ragged request format")
    require(("lengths" in record) != ("offsets" in record), "specify exactly one of lengths or offsets")
    shape = Shape(record["lengths"]) if "lengths" in record else Shape.from_offsets(record["offsets"])
    spec = _settings(record["operation"], Operation)
    require("kind" in spec, "expected an operation kind")
    for key in set(spec)-{"kind"}:
        require(spec[key] is not None, f"null operation control {key}")
    limits = Limits(**_settings(record.get("limits", {}), Limits))
    return Program(shape, Operation(**spec), record["dtype"], limits=limits, penalty=record.get("penalty", 128))


def write_request(path: str | Path, program: Program):
    publish_new(path, encode_json(request(program)))


def read_request(path: str | Path, *, expected_sha256: str | None = None):
    program = parse(read_file(path, limit=MAX_REQUEST))
    require(expected_sha256 is None or program.digest() == expected_sha256,
            "reconstructed program differs from the pinned digest")
    return program


def _load(path, specs, limit):
    witness = Builder("compressed_ports")
    fields = [witness.input(name, spec.shape, spec.dtype) for name, spec in specs.items()]
    return read_checkpoint(witness.finish(*fields), path, max_bytes=limit)


def read_call(program: Program, inputs: str | Path, *, expected_sha256: str | None = None):
    """Read live sample and per-row inputs, checking all types before any tensor payload."""
    require(type(program) is Program, "expected a ragged program")
    call = Call(program, _load(inputs, program.inputs, program.input_bytes))
    require(expected_sha256 is None or call.digest() == expected_sha256,
            "call inputs differ from the pinned digest")
    return call


def publish(directory: str | Path, result: Result):
    """Publish live outputs and provenance together after successful assembly."""
    require(type(result) is Result, "expected a complete ragged result")
    return write_checkpoint(directory, result.outputs, metadata={
        "program": result.program.digest(),
        "call": result.call_sha256,
        "result": result.digest(),
        "target": result.target,
    })


def verify(call: Call, directory: str | Path, *, tolerance=rv64.Tolerance()):
    """Check raw checkpoint contents against logical rows without trusting run metadata."""
    require(type(call) is Call and type(tolerance) is rv64.Tolerance,
            "expected a ragged call and a tolerance")
    p = call.program
    actual = _load(directory, p.outputs, p.output_bytes)
    comparisons = tuple(rv64.compare_tensor(k, v, actual[k], tolerance)
                        for k, v in oracle(call).items())
    if not all(c.passed for c in comparisons):
        raise rv64.Mismatch(comparisons)
    return comparisons
