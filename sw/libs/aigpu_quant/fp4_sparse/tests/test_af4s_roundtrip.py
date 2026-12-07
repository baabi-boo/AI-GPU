#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check standalone AF4S software and optionally decode its actual files in RTL."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

TESTS = Path(__file__).resolve().parent
PACKAGE = TESTS.parent
ROOT = PACKAGE.parents[3]
SOURCES = [PACKAGE / x for x in ("af4s.hpp", "af4s.cpp", "af4s_tool.cpp", "README.md")]
SOURCES += [TESTS / "test_af4s.cpp", Path(__file__).resolve()]
RTL = ROOT / "hw/rtl/de/VX_de_fp4_sparse.sv"
RTL_BENCH = ROOT / "hw/dv/hbm_de/tb_de_fp4_sparse.cpp"
RTL_FROZEN = {
    RTL: "11a4fc90b000bdf95d4381b618a48d5cbf90cf6ca987a0cbe239bfddd936feab",
    RTL_BENCH: "9c2545e4b4a91a6f5dd611a690468c4bdeb8eb0c2ee50a08b194438d15512bc7",
}
API_KNOWN = {"checks": 4848, "round_trips": 598, "rejected_frames": 14, "rejected_planes": 3}
# Exact reviewed tuples from the deterministic software suite and the same
# three fixture frames through the frozen 5.050 RTL driver. These are test
# accounting anchors, not user-path performance or compression claims.
RTL_KNOWN = dict(zip(
    ("checks", "jobs", "valid_jobs", "failed_jobs", "checked_blocks", "bytes_consumed",
     "block_stalls", "response_stalls", "reset_aborts", "cycles"),
    (62580, 3, 3, 0, 1029, 2429, 1722, 15, 2, 6104),
))
SPARSE_GOLDEN = bytes.fromhex("414634530100010001ff01200080830f")


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def executable(value):
    found = shutil.which(value)
    if found is None:
        raise RuntimeError(f"cannot resolve executable {value}")
    return str(Path(found).absolute())


def pass_record(target, keys, stdout):
    body = "|".join(re.escape(key) for key in keys)
    related = re.compile(
        fr"\b(?:PASS|FAIL)\s+{target}\b|\b(?:{body})\s*=|\b(?:CHECKS_(?:PASSED|FAILED)|SVA_FAILURES)\b",
        flags=re.IGNORECASE,
    )
    expected = re.compile(fr"PASS {target}" + "".join(fr" {key}=(0|[1-9][0-9]*)" for key in keys))
    rows = [line for line in stdout.splitlines() if related.search(line)]
    match = expected.fullmatch(rows[0]) if len(rows) == 1 else None
    if match is None:
        raise RuntimeError(f"{target}: missing, duplicate or invalid check record")
    return dict(zip(keys, map(int, match.groups())))


def audited_counts(target, expected, stdout):
    result = pass_record(target, expected, stdout)
    if result != expected:
        mismatch = [key for key, value in result.items() if value != expected[key]]
        raise RuntimeError(f"{target}: deterministic checks differ: " + ", ".join(mismatch))
    return result


def verify_receipt_parser(target, expected):
    exact = f"PASS {target}" + "".join(f" {key}={n}" for key, n in expected.items())
    audited_counts(target, expected, exact)
    bad = {
        "empty": "",
        "duplicate": exact + "\n" + exact,
        "generic_failure": exact + "\nCHECKS_FAILED=1 SVA_FAILURES=1",
        "generic_checks_failure": exact + "\nCHECKS_FAILED=1",
        "generic_sva_failure": exact + "\nSVA_FAILURES=1",
        "implausible_checks": re.sub(r"checks=\d+", "checks=1", exact, count=1),
        "partial": exact.rsplit(" ", 1)[0],
    }
    for kind, candidate in bad.items():
        try:
            audited_counts(target, expected, candidate)
        except RuntimeError:
            continue
        raise RuntimeError(f"{target}: parser accepted invalid fixture {kind}")
    return sorted(bad)


def fixtures():
    # Independent of the software encoder and of the decoder test vector
    # generator. Planes are the user-facing interface for this round-trip.
    sparse = bytearray(16)
    sparse[0] = 0x03
    sparse[6] = 0x80
    sparse[15] = 0xf0
    dense = bytes.fromhex("1032547698badcfe1032547698badcfe")
    zero = bytes(16)
    # 11 bytes each store two nonzero patterns, so this hits the sparse
    # cutoff of 22. A nonzero nibble after that requires raw encoding.
    boundary = bytes([0x84] * 11 + [0] * 5)
    beyond = bytes([0x84] * 11 + [0x06] + [0] * 4)
    return {
        "sparse_example": (bytes(sparse), b"\xff"),
        "mixed_records": (zero + dense + boundary + beyond, bytes((0x00, 0x7f, 0xff, 0xd3))),
        "maximum_frame": (
            b"".join(dense if i % 73 == 0 else bytes(sparse) if i % 113 == 0 else zero
                     for i in range(1024)),
            bytes((i * 29) % 256 for i in range(1024)),
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="new or empty directory outside the checkout")
    parser.add_argument("--cxx", default=os.environ.get("CXX", "c++"))
    parser.add_argument("--verilator", help="pinned Verilator 5.050 for existing decoder equivalence")
    args = parser.parse_args()

    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        parser.error("--out-dir must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    cxx = executable(args.cxx)
    env = dict(os.environ)
    for variable in ("VERILATOR_BIN", "MAKEFLAGS"):
        env.pop(variable, None)
    source_paths = [*SOURCES, *(RTL_FROZEN if args.verilator else ())]
    hashes = {str(p.relative_to(ROOT)): digest(p) for p in source_paths}
    steps = {}

    def run(label, argv, *, status=0, exact=None):
        command = [str(a) for a in argv]
        log = out / f"{label}.log"
        with log.open("w", encoding="utf-8") as stream:
            result = subprocess.run(command, cwd=out, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                    check=False, timeout=180)
        text = log.read_text(encoding="utf-8", errors="replace")
        if result.returncode != status:
            raise RuntimeError(f"{label} exited with {result.returncode}; expected {status}; see {log}")
        if exact is not None and text.splitlines() != [exact]:
            raise RuntimeError(f"{label} emitted an unexpected result; see {log}")
        steps[label] = {"argv": command, "returncode": result.returncode, "log_sha256": digest(log)}
        return text

    compiler = run("compiler", [cxx, "--version"]).splitlines()[0]
    flags = [cxx, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror", "-pedantic", "-I", PACKAGE]
    cli = out / "af4s"
    api = out / "api-tests"
    run("build_cli", [*flags, PACKAGE / "af4s.cpp", PACKAGE / "af4s_tool.cpp", "-o", cli])
    run("build_api_tests", [*flags, PACKAGE / "af4s.cpp", TESTS / "test_af4s.cpp", "-o", api])
    api_controls = verify_receipt_parser("af4s_cpp_api", API_KNOWN)
    api_counts = audited_counts("af4s_cpp_api", API_KNOWN, run("cpp_api", [api]))

    fixture_records = []
    sizes = {}
    for name, (weights, scales) in fixtures().items():
        dest = out / name
        dest.mkdir()
        original_weights, original_scales = dest / "weights.input", dest / "scales.input"
        original_weights.write_bytes(weights)
        original_scales.write_bytes(scales)
        frame = dest / "frame.af4s"
        packed = run(f"pack_{name}", [cli, "pack", original_weights, original_scales, frame])
        wire = frame.read_bytes()
        improve = "yes" if len(wire) < len(weights) + len(scales) else "no"
        wanted = (f"packed blocks={len(scales)} plaintext_bytes={len(weights) + len(scales)} "
                  f"frame_bytes={len(wire)} smaller={improve}")
        if packed.splitlines() != [wanted]:
            raise RuntimeError(f"{name}: incorrect whole-frame size accounting")
        if name == "sparse_example" and wire != SPARSE_GOLDEN:
            raise RuntimeError("producer differs from the published literal wire example")

        recovered_w, recovered_s = dest / "weights.recovered", dest / "scales.recovered"
        run(f"unpack_{name}", [cli, "unpack", frame, recovered_w, recovered_s],
            exact=f"unpacked blocks={len(scales)} weight_bytes={len(weights)} scale_bytes={len(scales)}")
        if recovered_w.read_bytes() != weights or recovered_s.read_bytes() != scales:
            raise RuntimeError(f"{name}: CLI round-trip did not preserve both planes")
        expected_rtl = b"".join(bytes([scale]) + weights[16 * i:16 * (i + 1)]
                                for i, scale in enumerate(scales))
        fixture_records.append(f"{name} 0 {len(wire)} {len(scales)} {wire.hex()} {expected_rtl.hex()}")
        sizes[name] = {
            "blocks": len(scales), "plain_bytes": len(weights) + len(scales), "frame_bytes": len(wire),
            "weights_sha256": digest(original_weights), "scale_sha256": digest(original_scales),
            "af4s_sha256": digest(frame),
        }

    # A rejected CLI invocation must not accidentally replace an input or
    # turn malformed bytes into published output files.
    sample = out / "sparse_example"
    filled = sample / "frame.af4s"
    run("exclusive_create", [cli, "pack", sample / "weights.input", sample / "scales.input", filled], status=1)
    if filled.read_bytes() != SPARSE_GOLDEN:
        raise RuntimeError("pack overwrote existing frame")
    bad = out / "bad.af4s"
    bad.write_bytes(b"\0" + SPARSE_GOLDEN[1:])
    weight_out, scale_out = out / "bad.weights", out / "bad.scales"
    run("bad_input_to_unpack", [cli, "unpack", bad, weight_out, scale_out], status=1)
    if weight_out.exists() or scale_out.exists():
        raise RuntimeError("malformed frame produced output files")
    run("existing_scale_destination",
        [cli, "unpack", filled, out / "partial.weights", sample / "scales.recovered"], status=1)
    if (out / "partial.weights").exists() or (sample / "scales.recovered").read_bytes() != b"\xff":
        raise RuntimeError("unpack wrote outputs despite existing destination")
    (out / "alias_parent").mkdir()
    # Keep original spellings in argv: constructing a Path would remove "./".
    aliases = (
        ("same_destination", "same", "same"),
        ("dot_relative_destination", "dot-alias", "./dot-alias"),
        ("relative_absolute_destination", "absolute-alias", str(out / "absolute-alias")),
        ("parent_relative_destination", "parent-alias", "alias_parent/../parent-alias"),
    )
    for label, first, second in aliases:
        run(label, [cli, "unpack", filled, first, second], status=1,
            exact="af4s: weight and scale destinations must differ")
        if os.path.lexists(out / first) or os.path.lexists(out / second):
            raise RuntimeError(f"{label}: unpack created an aliased plane destination")
    wrong_plane = out / "wrong.weights"
    wrong_plane.write_bytes(bytes(17))
    no_frame = out / "not_packed.af4s"
    run("invalid_plane", [cli, "pack", wrong_plane, sample / "scales.input", no_frame], status=1)
    if no_frame.exists():
        raise RuntimeError("pack wrote a frame despite malformed input plane size")

    receipt = {
        "schema": 1,
        "scope": "Standalone project-native AF4S producer/reference. No Bitcomp or hardware runtime integration.",
        "compiler": compiler,
        "source_sha256": hashes,
        "producer_sha256": digest(cli),
        "cpp_api": api_counts,
        "cpp_api_rejected_counter_controls": api_controls,
        "cli_roundtrips": sizes,
        "steps": steps,
        "rtl_roundtrip": "NOT_RUN",
    }

    if args.verilator:
        for path, old_digest in RTL_FROZEN.items():
            if digest(path) != old_digest:
                raise RuntimeError(f"already-qualified RTL source changed: {path.relative_to(ROOT)}")
        verilator = executable(args.verilator)
        version = run("verilator_version", [verilator, "--version"]).strip()
        if not re.match(r"Verilator 5\.050(?:\s|$)", version):
            raise RuntimeError("standalone RTL comparison requires qualified Verilator 5.050")
        sim = out / "sim_cli_frames"
        vectors = out / "cli_generated_vectors.txt"
        vectors.write_text("\n".join(fixture_records) + "\n", encoding="ascii")
        run("rtl_build", [verilator, "--cc", "--exe", "--build", "-j", "1", "-MAKEFLAGS", "OBJCACHE=",
                         "--assert", "-DASSERTIONS", "-Wall", "--top-module", "VX_de_fp4_sparse",
                         "--Mdir", out / "rtl_obj", "-o", sim, RTL, RTL_BENCH])
        rtl_controls = verify_receipt_parser("de_fp4_sparse", RTL_KNOWN)
        rtl_counts = audited_counts("de_fp4_sparse", RTL_KNOWN, run("rtl_cli_frames", [sim, vectors]))
        static_counts = {
            "jobs": len(sizes), "valid_jobs": len(sizes), "failed_jobs": 0,
            "checked_blocks": sum(f["blocks"] for f in sizes.values()),
            "bytes_consumed": sum(f["frame_bytes"] for f in sizes.values()),
            "response_stalls": len(sizes) * 5, "reset_aborts": 2,
        }
        if any(rtl_counts[k] != v for k, v in static_counts.items()) or (
                rtl_counts["block_stalls"] == 0 or rtl_counts["cycles"] < static_counts["bytes_consumed"] or
                rtl_counts["checks"] < 17 * static_counts["checked_blocks"]):
            raise RuntimeError("RTL did not score all producer-generated planes or expected stalls")
        receipt["rtl_roundtrip"] = {
            "status": "PASS", "verilator": version, "compiled_sim_sha256": digest(sim),
            "cli_vectors_sha256": digest(vectors), "counts": rtl_counts,
            "rejected_counter_controls": rtl_controls,
        }

    if hashes != {str(p.relative_to(ROOT)): digest(p) for p in source_paths}:
        raise RuntimeError("source changed during verification")
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"AF4S producer: {api_counts['checks']} API checks, {len(sizes)} CLI round-trips")
    if args.verilator:
        print(f"RTL decoded {rtl_counts['checked_blocks']} blocks from the CLI's actual output bytes")
    print(f"Verified result: {out / 'summary.json'}")


if __name__ == "__main__":
    main()
