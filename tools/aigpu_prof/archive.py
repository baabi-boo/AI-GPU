# SPDX-License-Identifier: Apache-2.0
"""Recheck a retained PMU collection without loading any executable or library."""

from __future__ import annotations

from pathlib import Path
import shlex

from .collector import MANIFEST_FORMAT, _fingerprint, attach, matching_stamps
from .pmu import Source, capture
from .pmu_decode import CLASSES
from .profile import Capture
from .records import (check, digest, hex_id, json_bytes, mapping, read_bytes, read_json,
                      same, sequence, string, uint)
from .roofline import Work


def _directory(path: Path) -> None:
    check(path.is_dir() and not path.is_symlink(), f"expected a collection directory at {path}")


def _manifest(root: Path) -> dict:
    _directory(root)
    marker = root / "failure.json"
    check(not marker.exists() and not marker.is_symlink(), "collection has a failure marker")
    manifest = read_json(root / "collection.json", 1 << 20)
    mapping(manifest, "collection", required=("format", "driver", "application", "arguments", "build",
            "inputs", "runs", "detail", "work", "timeout", "profile_sha256"), exact=True)
    same(manifest["format"], MANIFEST_FORMAT, "collection format")
    same(manifest["driver"], "simx", "driver")
    string(manifest["application"], "application", limit=127)
    for arg in sequence(manifest["arguments"], "program arguments", 128):
        string(arg, "program argument", limit=2048)
    uint(manifest["timeout"], "timeout", positive=True, maximum=3600)
    build = mapping(manifest["build"], "build", required=("application", "kernel", "program_options",
                    "runtime_options", "stub", "driver", "simulator"), exact=True)
    for role, fingerprint in build.items():
        hex_id(fingerprint, role)
    inputs = mapping(manifest["inputs"], "input inventory", required=("kernel.vxbin",))
    check(len(inputs) <= 65, "unexpected number of staged files")
    for key, sha in inputs.items():
        string(key, "input name")
        check(Path(key).name == key and key not in (".", "..", "ramulator.stats.log"), "invalid staged name")
        hex_id(sha, key)
    same(inputs["kernel.vxbin"], build["kernel"], "program image")
    hex_id(manifest["profile_sha256"], "profile digest")
    return manifest


def _check_work(value: dict) -> Work:
    mapping(value, "work")
    check(value.keys() <= {"operations", "block_bytes", "peak_ops", "peak_bytes"}, "unknown work parameter")
    work = Work(**value)
    same(value, work.assumptions(), "assumptions")
    return work


def _runs(root: Path, manifest: dict) -> list[Source]:
    sources = []
    seen = set()
    stamp = root / "runtime.stamp"
    runtime = read_bytes(stamp, 1 << 20)
    program = read_bytes(root / "program.stamp", 1 << 20)
    same(digest(runtime), manifest["build"]["runtime_options"], "runtime options")
    same(digest(program), manifest["build"]["program_options"], "program options")
    matching_stamps(runtime, program)
    for record in sequence(manifest["runs"], "runs", len(CLASSES), minimum=1):
        mapping(record, "class replay", required=("counter_class", "log_sha256", "transcript_sha256",
                "elapsed_ns", "outcome", "totals"), exact=True)
        mode = uint(record["counter_class"], "counter class")
        check(mode in CLASSES and mode not in seen, "invalid or repeated class")
        seen.add(mode)
        same(record["outcome"], "returned", "class status")
        uint(record["elapsed_ns"], "elapsed", positive=True, maximum=manifest["timeout"] * 10**9)
        folder = root / f"class-{mode}"
        _directory(folder)
        working = folder / "work"
        _directory(working)
        for name, expected in manifest["inputs"].items():
            same(_fingerprint(working / name), expected, f"staged {name}")
        source = Source(mode, folder / "runtime.log", stamp)
        checked, log_hash = source.read()
        same(record["log_sha256"], log_hash, "class log digest")
        same(record["transcript_sha256"], checked.sample.sha256, "counter transcript")
        same(record["totals"], checked.totals, "runtime totals")
        sources.append(source)
    return sources


def verify(folder: Path) -> Capture:
    """Reconstruct every counter and compare the result to the original normalized profile."""
    metadata = _manifest(folder)
    work = _check_work(metadata["work"])
    sources = _runs(folder, metadata)
    label = shlex.join((metadata["application"], *metadata["arguments"]))
    result = capture(sources, workload=label, driver="simx", work=work, detail=metadata["detail"])
    result = attach(result, metadata["build"], metadata["inputs"])
    raw = read_bytes(folder / "profile.json", 32 << 20)
    same(digest(raw), metadata["profile_sha256"], "saved profile digest")
    check(raw == json_bytes(result.as_record()), "profile disagrees with reconstructed data")
    return result
