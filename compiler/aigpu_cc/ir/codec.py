# SPDX-License-Identifier: Apache-2.0
"""Versioned TensorIR interchange, structural fingerprints and readable assembly."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from pathlib import Path

from .graph import Constant, Graph, Input, Node
from .tensor import Tensor
from .types import InvalidIR, TensorType


FORMAT = "aigpu.tensor-ir.v1"
MAX_DOCUMENT = 64 << 20


def type_record(spec: TensorType) -> dict:
    return {"shape": list(spec.shape), "dtype": spec.dtype.value, "layout": spec.layout.value}


def _definition(value) -> dict:
    record = {"name": value.name, "type": type_record(value.type)}
    if isinstance(value, Constant):
        record["data"] = base64.b64encode(value.value.data).decode("ascii")
    if isinstance(value, Node):
        record.update(
            op=value.kind,
            inputs=list(value.inputs),
            attrs={k: list(v) if isinstance(v, tuple) else v for k, v in value.attrs},
        )
    return record


def to_record(graph: Graph) -> dict:
    return {
        "format": FORMAT,
        "name": graph.name,
        "inputs": [_definition(v) for v in graph.inputs],
        "constants": [_definition(v) for v in graph.constants],
        "nodes": [_definition(n) for n in graph.nodes],
        "outputs": list(graph.outputs),
    }


def _fields(record, keys: set[str], role: str):
    if type(record) is not dict or set(record) != keys:
        raise InvalidIR(f"{role} must contain exactly {sorted(keys)}")


def parse_type(record) -> TensorType:
    _fields(record, {"shape", "dtype", "layout"}, "tensor type")
    if type(record["shape"]) is not list:
        raise InvalidIR("shape must be an array")
    return TensorType(record["shape"], record["dtype"], record["layout"])


def _parse_constant(record) -> Constant:
    _fields(record, {"name", "type", "data"}, "constant")
    spec = parse_type(record["type"])
    encoded = record["data"]
    if type(encoded) is not str or len(encoded) != (spec.nbytes + 2) // 3 * 4:
        raise InvalidIR("invalid base64 length for constant")
    try:
        payload = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise InvalidIR("invalid base64 constant") from exc
    if base64.b64encode(payload).decode("ascii") != encoded:
        raise InvalidIR("non-canonical base64 constant")
    return Constant(record["name"], Tensor(spec, payload))


def from_record(record) -> Graph:
    _fields(record, {"format", "name", "inputs", "constants", "nodes", "outputs"}, "graph")
    if record["format"] != FORMAT:
        raise InvalidIR(f"unsupported document format {record['format']!r}")
    for field in ("inputs", "constants", "nodes", "outputs"):
        if type(record[field]) is not list:
            raise InvalidIR(f"{field} must be an array")
    inputs = []
    for obj in record["inputs"]:
        _fields(obj, {"name", "type"}, "input")
        inputs.append(Input(obj["name"], parse_type(obj["type"])))
    constants = tuple(_parse_constant(c) for c in record["constants"])
    nodes = []
    for obj in record["nodes"]:
        _fields(obj, {"name", "op", "inputs", "type", "attrs"}, "operation")
        if type(obj["inputs"]) is not list or type(obj["attrs"]) is not dict:
            raise InvalidIR("operation expects operand array and attribute object")
        nodes.append(Node(obj["name"], obj["op"], tuple(obj["inputs"]),
                          parse_type(obj["type"]), tuple(obj["attrs"].items())))
    return Graph(record["name"], tuple(inputs), constants, tuple(nodes), tuple(record["outputs"]))


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise InvalidIR(f"duplicate key {key!r}")
        result[key] = value
    return result


def _nonfinite(text):
    raise InvalidIR(f"{text!r} is not a JSON number")


def decode_json(data: bytes | str, *, limit: int = MAX_DOCUMENT):
    if type(data) not in (str, bytes) or len(data) > limit:
        raise InvalidIR(f"expected JSON data up to {limit} bytes")
    try:
        if isinstance(data, bytes):
            data = data.decode("utf-8")
        elif len(data.encode("utf-8")) > limit:
            raise InvalidIR(f"document exceeds {limit} bytes")
        return json.loads(data, object_pairs_hook=_unique, parse_constant=_nonfinite)
    except InvalidIR:
        raise
    except (ValueError, RecursionError) as exc:
        raise InvalidIR(f"invalid JSON document: {exc}") from exc


def encode_json(record, *, pretty: bool = False) -> bytes:
    if pretty:
        return (json.dumps(record, sort_keys=True, allow_nan=False, indent=2) + "\n").encode("ascii")
    return json.dumps(record, sort_keys=True, allow_nan=False, separators=(",", ":")).encode("ascii")


def dumps(graph: Graph, *, pretty=False) -> bytes:
    if sum(c.type.nbytes for c in graph.constants) > MAX_DOCUMENT * 3 // 4:
        raise InvalidIR("constants alone exceed interchange limit")
    data = encode_json(to_record(graph), pretty=pretty)
    if len(data) > MAX_DOCUMENT:
        raise InvalidIR("serialized graph exceeds interchange limit")
    return data


def loads(data: str | bytes) -> Graph:
    return from_record(decode_json(data))


def load(path: str | Path) -> Graph:
    with Path(path).open("rb") as stream:
        return loads(stream.read(MAX_DOCUMENT + 1))


def fingerprint(graph: Graph) -> str:
    """Include every operand, result type and constant, independent of JSON spacing."""
    return hashlib.sha256(dumps(graph)).hexdigest()


def format_ir(graph: Graph) -> str:
    lines = [f"tensor.func @{graph.name} {{"]
    for value in graph.inputs:
        lines.append(f"  %{value.name} = input : {value.type}")
    for value in graph.constants:
        lines.append(f"  %{value.name} = constant #{value.value.digest()} : {value.type}")
    for node in graph.nodes:
        operands = ", ".join("%" + name for name in node.inputs)
        attrs = " " + encode_json(node.options).decode("ascii") if node.attrs else ""
        lines.append(f"  %{node.name} = {node.kind}({operands}){attrs} : {node.type}")
    results = ", ".join("%" + name for name in graph.outputs)
    lines.extend([f"  return {results}", "}"])
    return "\n".join(lines)
