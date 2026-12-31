# SPDX-License-Identifier: Apache-2.0
"""Bounded safetensors case packs for replaying a signature-based tuning decision."""

from __future__ import annotations

from pathlib import Path

from aigpu_cc.bundle import publish_new, read_file
from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_cc.rv64.build import sha256
from aigpu_cc.rv64.repository import MAX_MANIFEST, create

from ..contracts import flag, require
from .design import Design
from .policy import MAX_CASES
from .samples import Corpus


FORMAT = "aigpu.jit.calibration.v1"
MANIFEST = "calibration.json"


def _index(corpus: Corpus) -> bytes:
    data = encode_json({
        "format": FORMAT,
        "design_sha256": corpus.design.digest(),
        "corpus_sha256": corpus.digest(),
        "cases": [{
            "name": case.name,
            "weight": case.weight,
            "inputs": bool(case.inputs),
            "expected": case.expected is not None,
        } for case in corpus.cases],
    })
    require(len(data) <= MAX_MANIFEST, "calibration metadata exceeds the byte limit")
    return data


def _member(index: int, key: str) -> str:
    return f"case-{index:02d}-{key}"


def save(corpus: Corpus, destination: str | Path) -> str:
    """Save frozen arguments and any independent results. Never serialize Python objects."""
    from aigpu_cc.frontend import write_checkpoint

    require(type(corpus) is Corpus, "expected checked tuning cases")
    raw = _index(corpus)
    root = create(destination)
    for i, case in enumerate(corpus.cases):
        if case.inputs:
            write_checkpoint(root / _member(i, "inputs"), case.inputs).verify()
        if case.expected is not None:
            write_checkpoint(root / _member(i, "expected"), case.expected).verify()
    publish_new(root / MANIFEST, raw)
    return sha256(raw)


def load(design: Design, directory: str | Path, *, expected_sha256: str | None = None,
         max_bytes: int | None = None) -> Corpus:
    """Reconstruct only canonical case paths underneath a caller-selected directory."""
    require(type(design) is Design, "calibration requires a search design")
    root = Path(directory).absolute()
    require(root == root.resolve(strict=True) and root.is_dir(), "invalid calibration directory")
    raw = read_file(root / MANIFEST, limit=MAX_MANIFEST)
    require(expected_sha256 is None or sha256(raw) == expected_sha256,
            "calibration differs from supplied digest")
    index = decode_json(raw, limit=MAX_MANIFEST)
    require(type(index) is dict and index.get("format") == FORMAT
            and index.get("design_sha256") == design.digest(), "calibration uses a different design")
    rows = index.get("cases")
    require(type(rows) is list and 1 <= len(rows) <= MAX_CASES, "invalid calibration size")
    members = {MANIFEST}
    files = []
    for i, row in enumerate(rows):
        require(type(row) is dict and set(row) == {"name", "weight", "inputs", "expected"},
                "invalid calibration record")
        entry = {"name": row["name"], "weight": row["weight"]}
        for key in ("inputs", "expected"):
            if flag(row[key], key):
                name = _member(i, key)
                node = root / name
                require(node.resolve(strict=True) == node and node.is_dir(), "invalid case checkpoint")
                members.add(name)
                entry[key] = str(node)
            else:
                entry[key] = None
        files.append(entry)
    for item in root.iterdir():
        require(item.name in members and not item.is_symlink(), "unexpected calibration member")
    restored = Corpus.read(design, files, max_bytes=max_bytes)
    require(_index(restored) == raw, "calibration differs from stored tensors")
    return restored
