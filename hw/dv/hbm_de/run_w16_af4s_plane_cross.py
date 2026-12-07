# SPDX-License-Identifier: Apache-2.0
"""Replay exact C++ producer frames through the qualified AF4S staging bench."""

import argparse
import json
import os
from pathlib import Path
import sys

from run_de_fp4_plane_store import RESULT_BEARING
from run_w16_a import ROOT, VERILATOR_DIAGNOSTIC, run, sha256

CASES = ("sparse_example", "mixed_records", "maximum_frame")
COUNTERS = {
    "checks": 337199, "jobs": 108, "successful": 78, "unsuccessful": 30,
    "blocks": 3092, "bytes_consumed": 17262, "weight_stalls": 3689, "scale_stalls": 16907,
    "weight_ahead": 2383, "scale_ahead": 48, "ack_wait": 2157, "zero_latency": 2025,
    "response_stalls": 540, "reset_aborts": 1, "cycles": 70207,
}
PASS_LINE = "PASS de_fp4_plane_store" + "".join(f" {key}={n}" for key, n in COUNTERS.items())


def verify_manifest(receipt):
    hashes = receipt["source_sha256"]
    if not hashes:
        raise RuntimeError("missing build input manifest")
    for name, digest in hashes.items():
        source = (ROOT / name).resolve()
        if not source.is_relative_to(ROOT) or sha256(source) != digest:
            raise RuntimeError(f"source does not match the used build receipt: {name}")
    return hashes


def cross(out, plane, producer):
    plane_summary, producer_summary = plane / "summary.json", producer / "summary.json"
    baseline = json.loads(plane_summary.read_text(encoding="utf-8"))
    manifest = json.loads(producer_summary.read_text(encoding="utf-8"))
    if baseline["outcome"] != "pass" or not baseline["assertions_enabled"]:
        raise RuntimeError("need a successful assertion-enabled standalone plane run")
    inputs = verify_manifest(baseline)
    inputs.update(verify_manifest(manifest))
    this = Path(__file__).resolve()
    inputs[str(this.relative_to(ROOT))] = sha256(this)
    producer_binary = producer / "af4s"
    plane_binary = plane / "reference.obj/VVX_de_fp4_plane_store"
    base_corpus = plane / "vectors.txt"
    for path, digest in ((producer_binary, manifest["producer_sha256"]),
                         (plane_binary, baseline["binary_sha256"]),
                         (base_corpus, baseline["corpus_sha256"])):
        if sha256(path) != digest:
            raise RuntimeError(f"build artifact does not match receipt: {path.name}")

    cases = manifest["cli_roundtrips"]
    if set(cases) != set(CASES):
        raise RuntimeError("producer receipt does not contain the three exact CLI cases")
    extra = []
    for name in CASES:
        case, expected = producer / name, cases[name]
        leaves = (("frame.af4s", "af4s_sha256"), ("weights.input", "weights_sha256"),
                  ("scales.input", "scale_sha256"))
        for filename, key in leaves:
            if sha256(case / filename) != expected[key]:
                raise RuntimeError(f"{name}: producer frame or original plane hash mismatch")
        frame, weights, scales = ((case / f).read_bytes() for f, _ in leaves)
        if len(frame) != expected["frame_bytes"] or len(scales) != expected["blocks"] or len(weights) != 16 * len(scales):
            raise RuntimeError(f"{name}: producer frame or original plane length mismatch")
        # Expected payload is reconstructed from the original input planes,
        # not from the software decoder or the RTL output itself.
        original = b"".join(bytes([s]) + weights[16*i:16*i+16] for i, s in enumerate(scales))
        extra.append(f"{name} 0 {len(frame)} {len(scales)} {frame.hex()} {original.hex()}")
    producer_vectors = producer / "cli_generated_vectors.txt"
    if producer_vectors.exists() and extra != producer_vectors.read_text(encoding="ascii").splitlines():
        raise RuntimeError("producer vector file disagrees with independently reconstructed CLI cases")

    corpus = out / "vectors-with-producer.txt"
    corpus.write_bytes(base_corpus.read_bytes() + ("\n".join(extra) + "\n").encode("ascii"))
    log = out / "simulate_cross.log"
    env = {k: v for k, v in os.environ.items() if k not in ("VERILATOR_BIN", "MAKEFLAGS")}
    stdout = run([str(plane_binary), str(corpus)], log, cwd=out, env=env, timeout=60)
    rows = [line for line in stdout.splitlines() if RESULT_BEARING.search(line)]
    if rows != [PASS_LINE] or VERILATOR_DIAGNOSTIC.search(stdout):
        raise RuntimeError("cross replay has malformed/contradictory or unexpected check counters")
    if any(sha256(ROOT / path) != digest for path, digest in inputs.items()):
        raise RuntimeError("cross-replay inputs changed during execution")
    return {"outcome": "pass", "scope": "C++ CLI frames through AF4S RTL into modeled private staging",
            "source_sha256": inputs, "producer_binary_sha256": sha256(producer_binary),
            "producer_summary_sha256": sha256(producer_summary), "plane_summary_sha256": sha256(plane_summary),
            "baseline_binary_sha256": sha256(plane_binary), "corpus_sha256": sha256(corpus),
            "sim_log_sha256": sha256(log), "cases": cases, "counts": COUNTERS}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--plane-run", type=Path, required=True)
    p.add_argument("--producer-run", type=Path, required=True)
    args = p.parse_args()
    out, plane, producer = (d.resolve() for d in (args.out_dir, args.plane_run, args.producer_run))
    if any(d.is_relative_to(ROOT) for d in (out, plane, producer)):
        p.error("evidence directories must be outside the checkout")
    out.mkdir(exist_ok=True, parents=True)
    if any(out.iterdir()):
        p.error("cross output directory must be empty")
    try:
        result = cross(out, plane, producer)
    except (KeyError, OSError, RuntimeError, ValueError) as err:
        result = {"outcome": "fail", "failure": str(err)}
        print(err, file=sys.stderr)
    path = out / "result.json"
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"AF4S producer to modeled planes {result['outcome'].upper()}: {path}")
    return 0 if result["outcome"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
