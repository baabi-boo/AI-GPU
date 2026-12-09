#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Source-bound configured gate for the optional guarded 64-byte TMEM import."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import runpy
import shlex
import sys

DV = Path("hw/dv/hbm_de")
RTL = Path("hw/rtl")
WRAPPER = RTL / "dxa/v2/VX_dxa_v2_guarded_gzip_tmem_top.sv"
OWNER = RTL / "de/VX_de_gzip64_tmem_import_owner.sv"
BOARD = DV / "tb_guarded_gzip_tmem_top.sv"
CHECKER = DV / "tb_guarded_gzip_tmem.cpp"
SCOPE = Path("hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py")
TOP = "tb_guarded_gzip_tmem_top"
# Updated from independently reviewed exact strict direct receipts, not estimates.
INPUT_SHA = {
    "hw/dv/hbm_de/tb_guarded_gzip_tmem.cpp": "ed4e185ddfceaa80238f1c3a4da4f195c1c5fadf40fef4b77158bde4904957f9",
    "hw/dv/hbm_de/tb_guarded_gzip_tmem_top.sv": "ab8f6161e98e069ed7ef3e161e9e4acbd397eb14f8e582bfe20779a0517e9a14",
    "hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py": "af2166e1ae28848c91a26a43e5ddea9bb3d80d8d368a55eabfd162f4f39c8c5f",
    "hw/rtl/VX_platform.vh": "0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e",
    "hw/rtl/VX_scope.vh": "14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008",
    "hw/rtl/de/VX_de_deflate_parser.sv": "fb25c85c5e7c1f9c50a919cf47d001ffa728a61314389efb936d07a555b95803",
    "hw/rtl/de/VX_de_gzip.sv": "9fef3505990934a0e34f661be1f5b92356eaa47e5b226e928925a564e0c1cffe",
    "hw/rtl/de/VX_de_gzip64_tmem_import_owner.sv": "bbc1d792af4ac30276b04c5da495f4d113a1f2bc78b43f425c301c9205387155",
    "hw/rtl/de/VX_de_gzip_readahead_record.sv": "903b7365ae2c1fce8cf909de29519e157f3a7099acac33e6911c28b3194356f3",
    "hw/rtl/de/VX_de_lz_parser.sv": "a4fa637435542e1b1516b28432d6a723c100d95d6d24fc9c4d16b12470285066",
    "hw/rtl/de/VX_de_top.sv": "bb3efb060dd2549f401b7fb19e3fe155b5a8109cc15e2765e39fa6f117cca2f3",
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip_tmem_top.sv": "8ce1e289cee5de720094d5e45b51179135bd888e5792ae430f47d9ade60426d2",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_read.sv": "f8c2e83212fbce1f26ef3c9825afe9ce5dd5d94177405e5a56a5444286d77b56",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_two_slot_frame_feed.sv": "d6031f333edf2fbc848644d81ec8b86e97144cb7945064b9bdbe8777d73bb372",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_two_slot_read.sv": "f629f2c3aac39fc25d62b13824e994820204e00aa59186418095bab8a8087380",
    "hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv": "696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e",
    "hw/rtl/hbm3e/VX_hbm3e_controller.sv": "3362bed3e9e1364df63906ff096e109022154f2568e9af580cbcb8255575409b",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv": "e32ab05d3e89b1b08c6190ca743fdc8f64ff43b4384ed2bc73801299f5af4226",
    "hw/rtl/hbm3e/VX_hbm3e_scheduler.sv": "3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68",
    "hw/rtl/hbm3e/VX_hbm3e_secded.sv": "fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024",
    "hw/rtl/libs/VX_dp_ram.sv": "2708a65f9788390a1d6d52f14f5c80e5c12e24d6c2da0d5024df810b136e7c31",
    "hw/rtl/tcu/v2/VX_tcu_v2_pkg.sv": "d7365e7d0443f26dd3796a0a76db3648d015399d80c14f0e541fbef858fc568a",
    "hw/rtl/tmem/VX_tmem_pkg.sv": "daf62858cabaa954b31ff0d80a12205942262e6054321c7d45935457225af351",
    "hw/rtl/tmem/VX_tmem_top.sv": "b6e706acfc06271d1ca46b11119653f26eab957fd7bdfbd244e9d0d265688686",
    "hw/rtl/tmem/banks/VX_tmem_bank_array.sv": "fdc20429e3dbd820ed7f7e3bce00afbda334570c3f0a06e79d3199eb5983196c",
    "hw/rtl/tmem/banks/VX_tmem_bank_conflict.sv": "5793f93c55812e5b1e70d8e502790f631845126a5a228e6ad1d80221c7c76fd1",
    "hw/rtl/tmem/banks/VX_tmem_bank_power_ctrl.sv": "8598c6b24c4c9119cc6d1ebf6a679723a3e3578f1d38cdaa89f84b9d555bea57",
    "hw/rtl/tmem/banks/VX_tmem_ecc_dec.sv": "5db9deab95385885651ff7d1cf4d6b1b41b6ffd7244d93f8d2520cd4910329aa",
    "hw/rtl/tmem/banks/VX_tmem_ecc_enc.sv": "4bc4d09ff56804666b0f436979f12afecfc30f2c0e85219efc191c5a7b13862a",
    "hw/rtl/tmem/banks/VX_tmem_ecc_scrubber.sv": "73dcfa6da9e1598345f36179b438693887a1e0f40c153d65a7a8b763a09d4221",
    "hw/rtl/tmem/banks/VX_tmem_rd_xbar.sv": "0841e07ee174b8b1c60e980ed2ec3bc048d9224c26e97ca7650b46c9db0907e6",
    "hw/rtl/tmem/banks/VX_tmem_rw_bypass.sv": "085a3fe29ae6a702a9576cdf59e434ed403a5b574136178c4aeb5e4e2d5796a8",
    "hw/rtl/tmem/banks/VX_tmem_sram_bank.sv": "c9258611d58374d72e0e37102601379254dd60c3fee3550c5dae5b03b5f6728f",
    "hw/rtl/tmem/banks/VX_tmem_swizzle_addr.sv": "0643a282a7eddf684ead2735ddd68e81dea15dd52cacae795633ff7840840a75",
    "hw/rtl/tmem/banks/VX_tmem_wr_xbar.sv": "de115a3a190bae5df3835d00659c6ba75c6699b6a6ca96c6203deb2855bd01c4",
    "hw/rtl/tmem/ctrl/VX_tmem_allocator.sv": "13256dc6cfcfbd4286ad5a7a959db2072a74a644616c44b584c4769b5c019ee9",
    "hw/rtl/tmem/ctrl/VX_tmem_arbiter.sv": "81e24586def39cdc07336b26be6f29258b728a86d0471690b9e5a23061a8acd0",
    "hw/rtl/tmem/ctrl/VX_tmem_bounds_chk.sv": "2c9504ff37685ab0b8fa91db371b43bff13d721e07ba4299e38fee588bc7e766",
    "hw/rtl/tmem/ctrl/VX_tmem_hazard_unit.sv": "552ad0fed2f7ad6a2e2bd28e16da542730b8af64f8d338467315ee5af9f834f4",
    "hw/rtl/tmem/ctrl/VX_tmem_layout_xform.sv": "5de5956a874402f84a0d403e8710002c0589a18f586e9741c54aced0d20ad358",
    "hw/rtl/tmem/ctrl/VX_tmem_ld_engine.sv": "3b6e86f80ad828af7fad32fbe30e68ef175b1236a52c888a94ceb66055923482",
    "hw/rtl/tmem/ctrl/VX_tmem_mma_feeder.sv": "9ca423f7060373a32bac7827db16beb9294c5ee4503e175db0fe2cb5132b248c",
    "hw/rtl/tmem/ctrl/VX_tmem_perf_mon.sv": "15946052c59756bc1fa2f0114e4e08bf3634e30d8cda6b38488865bebf5087af",
    "hw/rtl/tmem/ctrl/VX_tmem_st_engine.sv": "bbd29be63aea91e3444bda3593bfbecd2b2d9e1866219620c1ee7399695e2bfe",
    "hw/rtl/tmem/ctrl/VX_tmem_wait_barrier.sv": "346b0be91c72c0976c8986ce4006118cc760188bf33617efcfcfd09a15338ba9",
    "hw/unittest/verilator.vlt.in": "fc877bfb369afbe82da6d6e6eeee6389d55a74d262da32bd1522d3c508a397a2"
}
NATIVE_SHA = {
    "mounted": "4950338308b26e0a7fc1f9417efd37d1b702c17d6a0077072de41953f3aca979",
    "bad_crc": "87f5abee789366a4bd1b927b1d657b5d814c27e1489fc2c6d65c02813078eb33",
    "missing_bank_commit": "f2a3d7f6f04855fe2f6eabffbe2edd44dc6afc01c69c6372d06abf3627210f9c"
}
ORDERED = [
    "hw/rtl/tcu/v2/VX_tcu_v2_pkg.sv",
    "hw/rtl/tmem/VX_tmem_pkg.sv",
    "hw/rtl/libs/VX_dp_ram.sv",
    "hw/rtl/tmem/banks/VX_tmem_swizzle_addr.sv",
    "hw/rtl/tmem/banks/VX_tmem_ecc_enc.sv",
    "hw/rtl/tmem/banks/VX_tmem_ecc_dec.sv",
    "hw/rtl/tmem/banks/VX_tmem_bank_power_ctrl.sv",
    "hw/rtl/tmem/banks/VX_tmem_sram_bank.sv",
    "hw/rtl/tmem/banks/VX_tmem_bank_conflict.sv",
    "hw/rtl/tmem/banks/VX_tmem_rd_xbar.sv",
    "hw/rtl/tmem/banks/VX_tmem_wr_xbar.sv",
    "hw/rtl/tmem/banks/VX_tmem_rw_bypass.sv",
    "hw/rtl/tmem/banks/VX_tmem_ecc_scrubber.sv",
    "hw/rtl/tmem/banks/VX_tmem_bank_array.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_allocator.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_bounds_chk.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_hazard_unit.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_arbiter.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_ld_engine.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_st_engine.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_mma_feeder.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_layout_xform.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_wait_barrier.sv",
    "hw/rtl/tmem/ctrl/VX_tmem_perf_mon.sv",
    "hw/rtl/tmem/VX_tmem_top.sv",
    "hw/rtl/hbm3e/VX_hbm3e_scheduler.sv",
    "hw/rtl/hbm3e/VX_hbm3e_secded.sv",
    "hw/rtl/hbm3e/VX_hbm3e_controller.sv",
    "hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_read.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_two_slot_read.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_two_slot_frame_feed.sv",
    "hw/rtl/de/VX_de_lz_parser.sv",
    "hw/rtl/de/VX_de_deflate_parser.sv",
    "hw/rtl/de/VX_de_top.sv",
    "hw/rtl/de/VX_de_gzip.sv",
    "hw/rtl/de/VX_de_gzip_readahead_record.sv",
    "hw/rtl/de/VX_de_gzip64_tmem_import_owner.sv",
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_gzip_tmem_top.sv",
    "hw/dv/hbm_de/tb_guarded_gzip_tmem_top.sv"
]
IMPLICIT = ['hw/rtl/VX_platform.vh', 'hw/rtl/VX_scope.vh', 'hw/unittest/verilator.vlt.in']


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def cut_observation(source, target):
    anchored = source.read_text()
    start = anchored.index("    VX_de_gzip64_tmem_import_owner u_import (")
    end = anchored.index("    VX_tmem_top #(", start)
    part = anchored[start:end]
    before = ".full_write_commit_valid       (full_write_commit_valid)"
    after = ".full_write_commit_valid       (full_write_commit_valid & 32'hffffff7f)"
    require(part.count(before) == 1 and after not in anchored, "ambiguous observer cut")
    projected = anchored[:start] + part.replace(before, after) + anchored[end:]
    require(projected.replace(after, before) == anchored, "observer cut modified another role")
    target.parent.mkdir()
    target.write_text(projected)
    return target


def checked_reads(manifest, cwd, command, expected):
    rows = manifest.read_text().splitlines()
    recorded = [shlex.split(row) for row in rows if row.startswith("C ")]
    require(len(recorded) == 1 and len(recorded[0]) == 2
            and shlex.split(recorded[0][1]) == [str(x) for x in command[1:]],
            "actual recorded frontend invocation differs")
    found = {}
    for row in rows:
        if row.startswith("S "):
            path = (cwd / shlex.split(row)[-1]).resolve(strict=True)
            require(path not in found and path.is_file(), "duplicate or unbindable recorded input")
            found[path] = digest(path)
    require(found == expected, "actual input role or byte hash changed")
    return {str(p): sha for p, sha in sorted(found.items())}


def counters(raw, case):
    prefix = b"PASS guarded_gzip_tmem_" + case.encode()
    match = re.fullmatch(re.escape(prefix) + rb"((?: [a-z0-9_]+=-?\d+)+)\n", raw)
    require(match is not None, f"invalid {case} native transcript")
    fields = re.findall(rb" ([a-z0-9_]+)=(-?\d+)", match[1])
    values = {k.decode(): int(v) for k, v in fields}
    require(len(fields) == len(values)
            and hashlib.sha256(raw).hexdigest() == NATIVE_SHA[case],
            f"{case} native counts or exact transcript changed")
    return values


def run(args):
    source = Path(args.source_root)
    require(source.is_absolute() and source.resolve(strict=True) == source, "unbound source root")
    require(digest(source / SCOPE) == INPUT_SHA[SCOPE.as_posix()], "runner base changed")
    helpers = runpy.run_path(str(source / SCOPE))
    identity = helpers["root_path"]
    source, build, out = (identity(x, directory=True) for x in (source, args.build_root, args.out_dir))
    ver = identity(args.verilator)
    kit = identity(args.verilator_root, directory=True)
    require(out.is_relative_to(build) and out != build and not build.is_relative_to(source)
            and out.parent.name == "wave16-guarded-gzip-tmem-import" and not any(out.iterdir()),
            "need fresh configured out-of-tree output")
    config = (build / "config.mk").read_text()
    require(re.search(r"^PROFILE\s*[:?+]?=\s*aigpu-b2-tile\s*$", config, re.M)
            and re.search(r"^XLEN\s*[:?+]?=\s*64\s*$", config, re.M)
            and (build / "hw/VX_config.vh").is_file() and (build / "hw/VX_types.vh").is_file(),
            "requires a generated aigpu-b2-tile XLEN=64 configuration")
    pins = {identity(source / path): sha for path, sha in INPUT_SHA.items()}
    tool = {
        identity(ver.parent / "verilator_bin"): helpers["TOOL_FILES"]["bin/verilator_bin"],
        identity(kit / "include/verilated_std.sv"): helpers["TOOL_FILES"]["share/verilator/include/verilated_std.sv"],
        identity(kit / "include/verilated_std_waiver.vlt"): helpers["TOOL_FILES"]["share/verilator/include/verilated_std_waiver.vlt"],
    }
    release_inputs = {**pins, **tool, ver: helpers["TOOL_FILES"]["bin/verilator"]}
    require(all(digest(p) == h for p, h in release_inputs.items()), "source/tool pin changed")
    compiler = "/usr/bin/g++"
    make = "/usr/bin/make"
    require(all(digest(Path(p)) == h for p, h in helpers["NATIVE_EXECUTABLES"].items()), "native executable changed")
    for role in ("verilated.cpp", "verilated_threads.cpp"):
        p = identity(kit / "include" / role)
        require(digest(p) == helpers["TOOL_FILES"][f"share/verilator/include/{role}"], "native runtime changed")
    temp = out / "tmp"
    temp.mkdir()
    env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}
    env.update(CCACHE_DISABLE="1", LC_ALL="C", PYTHONDONTWRITEBYTECODE="1",
               TMPDIR=str(temp), VERILATOR_ROOT=str(kit))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    scope = helpers["ScopedRun"](out, env)
    text = scope.exec("verilator-version", [ver, "--version"], out)
    require(re.match(rb"Verilator 5\.050(?:\s|$)", text), "unexpected Verilator version")
    model_paths = [source / p for p in ORDERED]
    implicit = [source / p for p in IMPLICIT]
    expected = {p: pins[p] for p in (*model_paths, *implicit)} | tool
    result = {}
    for mode, is_cut in (("normal", False), ("missing-commit", True)):
        folder = out / mode
        folder.mkdir()
        projection = cut_observation(source / WRAPPER, folder / "control" / WRAPPER.name) if is_cut else source / WRAPPER
        ordered = [projection if p == source / WRAPPER else p for p in model_paths]
        bound = dict(expected)
        if is_cut:
            del bound[source / WRAPPER]
            bound[projection] = digest(projection)
        obj = folder / "obj"
        rtl = source / RTL
        vlt = source / "hw/unittest/verilator.vlt.in"
        include = (build / "hw", rtl, rtl / "libs", rtl / "tmem", rtl / "tcu/v2")
        translate = [ver, "--cc", "--assert", "--language", "1800-2012",
                     "--x-initial", "unique", "--x-assign", "unique", "-Wall",
                     "-DASSERTIONS", "-DSIMULATION", "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64",
                     *("-I" + str(p) for p in include), vlt, "--Mdir", obj,
                     "--top-module", TOP, "--output-split", "20000", *ordered]
        raw = scope.exec(f"{mode}-translate", translate, folder, maximum=120)
        require(not re.search(rb"(?im)^\s*%(?:warning|error)", raw), "strict frontend diagnostic")
        model = "V" + TOP
        reads = checked_reads(obj / (model + "__verFiles.dat"), folder, translate, bound)
        require(len(reads) == 47, "wrong mounted input count")
        (folder / "recorded-inputs.json").write_text(json.dumps(reads, indent=2) + "\n")
        scope.exec(f"{mode}-compile-driver", [compiler, "-std=c++17", "-O0", "-Wall", "-Wextra", "-Werror",
                   "-I" + str(obj), "-isystem", kit / "include", "-isystem", kit / "include/vltstd",
                   "-c", source / CHECKER, "-o", "driver.o"], folder)
        scope.exec(f"{mode}-compile-rtl", [make, "-C", obj, "-j2", "-f", model + ".mk",
                   "VM_PARALLEL_BUILDS=0", "OBJCACHE=", "CXX=" + compiler, "LINK=" + compiler,
                   "OPT_FAST=-O0", "OPT_SLOW=-O0"], folder, maximum=300)
        exe = folder / model
        scope.exec(f"{mode}-link", [compiler, "driver.o", obj / (model + "__ALL.a"), obj / "libverilated.a",
                   "-pthread", "-lpthread", "-latomic", "-o", exe], folder)
        outcomes = {}
        chosen = (("missing_bank_commit", ("--missing-bank-commit",)),) if is_cut else (
            ("mounted", ()), ("bad_crc", ("--bad-crc",)))
        for case, argv in chosen:
            outcomes[case] = counters(scope.exec(case, [exe, *argv], folder), case)
        require(all(digest(p) == sha for p, sha in bound.items()), "mounted inputs changed after run")
        result[mode] = {"actual_frontend_roles": len(reads),
                        "frontend_manifest_sha256": digest(folder / "recorded-inputs.json"),
                        "native_elf_sha256": digest(exe), "outcomes": outcomes, **helpers["archive_phase"](scope, mode)}
    require(result["normal"]["native_elf_sha256"] != result["missing-commit"]["native_elf_sha256"],
            "diagnostic binary was not independently built")
    require(all(digest(p) == h for p, h in release_inputs.items()), "final source provenance changed")
    summary = {"outcome": "pass", "scope": "optional guarded gzip to modeled TMEM; no hardware qualification",
               "proofs": result, "minimum_free_bytes": scope.min_free, "peak_output_bytes": scope.peak}
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source-root", "build-root", "out-dir", "verilator", "verilator-root"):
        parser.add_argument("--" + name, required=True)
    try:
        run(parser.parse_args())
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(f"P144 mounted gate: {error}")


if __name__ == "__main__":
    main()
