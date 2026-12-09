#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run the optional P141 clean SRAM placement and compiled fixed-way control."""

from argparse import ArgumentParser
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time

PLACEMENT = "hw/scripts/derive_p141_clean_sram_empty_way.py"
ASSEMBLER = "hw/scripts/assemble_p139_clean_paired_buffer_profile.py"
DV = "hw/dv/noc_coherence/sim"
SEEDS = DV + "/prepare_p141_reference_seeds.py"
BOARD_RECIPE = DV + "/derive_p141_empty_way_passive_board.py"
CPP_RECIPE = DV + "/derive_p141_clean_paired_sram_empty_way_cpp.py"
STOCK = "hw/rtl/coherence/l2_slc/VX_l2_sector_residency.sv"
SELECTOR = "hw/rtl/coherence/l2_slc/VX_l2_clean_fill_way_select.sv"
RTL_TOP = "VX_p2_clean_paired_buffer_guarded_rs_soc_top.sv"
TOP = "tb_p2_clean_paired_sram_empty_way_top"
MODEL = "V" + TOP
PINS = {
    ASSEMBLER: "91c6c24895facf76c87a9e383d1efdf5dcf3e87d06d79b15cc101e634eddc9a7",
    PLACEMENT: "e4e8489353cd1043d0d463d4a8348ef2bbf123863ef2f8eab5007787501acb64",
    SEEDS: "feac90a912d4a7f80aee602db8652049178990d63bd172a666067d0847fca585",
    BOARD_RECIPE: "4465a0f87953df3c6121495e38ca77800eb602ecc8320f9c0e8b32d21ff72184",
    CPP_RECIPE: "d1293403859d4c8903ad51ff925d2a748f20a5c3c7e9ca0d5c7872021ba0dff7",
    STOCK: "bf50d30b01e9a2061917aedb796b4bbd0ff175d643809d69b77254a60b18db6d",
    SELECTOR: "b6fdb5d534e9826d0ec53e86a58dd9630cb38b3ad489ed4aa8385b3a1dd4d66c",
    DV + "/p2_golden_ref.cpp": "8f9681ca24c22953e34689c75e6271665cea4cf390e7653ad58fd5558d546852",
    DV + "/p2_golden_ref.h": "bdaad94d8386a7795659882f9b933439ac5a4e8bc598961027849bca5e28de22",
    "hw/dv/hbm_de/p102_rs_codeword_ref.hpp": "f2bb9211af02e650515dfd3aba5ae386207161168029f253c98270d37e7fbe51",
}
TOOL_FILES = {
    "bin/verilator": "fb2cc573b1055cf096c90e1efc9966fe56bdb4b265c83590cf2a49f7a0defcdf",
    "bin/verilator_bin": "40a25f2221a514b53ccf4f1ca459f3b9f3060cb0bafd1d8b8f41016664c90586",
    "share/verilator/include/verilated_std.sv": "1872ad8e8a22c658b652850ef2557669a1b7909684089691d5447cbf4bbacf94",
    "share/verilator/include/verilated_std_waiver.vlt": "1f277392ff57efb247d3727265e162eed0459d068757bca49d743105916b7ce8",
    "share/verilator/include/verilated.cpp": "689d3f48fe0da03ec085c26b197e8a3f11cc88baa55c6d836845570511e7ab0f",
    "share/verilator/include/verilated_threads.cpp": "fa179d4c223c110f6566837a55a522e7842b4ed68a33fd0bb910fc5be1df2ce3",
}
NATIVE_EXECUTABLES = {
    "/usr/bin/g++": "6b3696e4dcb85e1c949c732a02befa50e3983ecf94ce7e8e58d9d503b954b79d",
    "/usr/bin/make": "8a229baf64671988cfb5af43ba3070c6ce7214cf32bcf96155115559d1466fa7",
}
BOARD_SHA = "14bc8cd1bcfa04e3a23173f606981b54fb7d612cdf36fddb4d78c01061e9fcb2"
CPP_SHA = "6fd904a9e5fac6bbc99cf8367c45fb11fc5a820327f180a7297867f4f621d0b2"
ABI_SHA = "08fc6829bdc029f756f52960457aad003ad179a34897921f10036f467d86a9b4"
START, ABORT, CAP = 11274289152, 10871635968, 384 << 20
PATH = re.compile(r"/[a-zA-Z0-9_./+-]+")
DIAGNOSTICS = frozenset((
    "a605365e73ef6d9a648e2d995f2648be0849aece9fafa8c458ffda24f7733d76",
    "a1115cb528088c91c2e0dd5699e78c2175bd29c525c30f97af2c341ac9e11773",
    "e9e9afbc933bfc7e17f7915397d778072d3845d94149ec9c922786fad4af42a5",
))
EXPECTED_CONTROL = (
    "FAIL p2_clean_paired_sram_empty_way different-line B misses in the same real SRAM set "
    "with the preferred paired way still occupied c362: "
    "same-set B install did not select empty bank0 row0 instead of live A bank0 row4"
)
POSITIVE_CHECKS = {
    "checks": 51075, "cycles": 555, "declarations": 1,
    "init_low_physical_rows": 32, "init_high_physical_rows": 32,
    "core_take": 6, "core_pay": 6, "shared": 6, "guard": 6, "order_alloc": 6, "order_retire": 6,
    "storage_take": 6, "storage_pay": 6, "p2_read": 3, "backing_read": 3, "foreground_read": 3,
    "typed_read": 3, "phy_read": 3, "phy_pay": 3, "backing_write": 0, "phy_write": 0,
    "phy_read_lanes": 3, "autonomous_refresh_lanes": 15, "bank_installs": 3, "warm_bank_reads": 3,
    "dir_take": 6, "dir_pay": 6, "dir_lookup": 6, "dir_write": 3, "dir_verify_reads": 3,
    "dir_verified": 3, "dir_already": 3, "a_dir_set": 0, "a_dir_way": 0, "b_dir_set": 4,
    "b_dir_way": 0, "a_lower_row": 4, "a_upper_row": 5, "b_lower_row": 0, "b_encoded_way": 0,
    "a_final_valid": 3, "b_final_valid": 1, "b_phy_lane": 0, "b_phy_col": 34, "b_phy_hold": 8,
    "a_ejection_hold": 8, "a_public_at": 150, "u_accepted_at": 151, "b_cas_at": 306,
    "b_phy_pay_at": 315, "b_typed_pay_at": 360, "b_bank_write_at": 362, "b_bank_ack_at": 363,
    "b_storage_pay_at": 366, "b_dir_pay_at": 378, "b_public_at": 398, "last_warm_public_at": 546,
}


def need(ok, error):
    if not ok:
        raise ValueError(error)


def pin(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def root_path(value, *, directory=False):
    candidate = Path(value)
    need(candidate.is_absolute() and PATH.fullmatch(str(candidate)) and candidate.resolve(strict=True) == candidate
         and (candidate.is_dir() if directory else candidate.is_file()), f"unbound path: {candidate}")
    return candidate


class ScopedRun:
    def __init__(self, path, environment):
        self.path, self.environment, self.steps = path, environment, {}
        self.start = shutil.disk_usage(path).free
        self.min_free, self.peak = self.start, 0
        need(self.start >= START, "native proof needs at least 10 GiB plus 512 MiB free")

    def sample(self, deadline):
        self.min_free = min(self.min_free, shutil.disk_usage(self.path).free)
        size = 0
        for entry in self.path.rglob("*"):
            try:
                if entry.is_file():
                    size += entry.stat().st_size
            except FileNotFoundError:
                continue
        self.peak = max(self.peak, size)
        need(self.min_free >= ABORT and self.peak < CAP and time.monotonic() < deadline,
             f"mounted resource guard: {self.min_free=} {self.peak=}")

    def exec(self, phase, command, cwd, *, expected=0, maximum=60):
        need(phase not in self.steps, f"duplicate executable phase {phase}")
        argv = list(map(str, command))
        keep = cwd / (phase + ".log")
        now = time.monotonic()
        with keep.open("xb") as log:
            child = subprocess.Popen(argv, cwd=cwd, env=self.environment, stdout=log,
                                     stderr=subprocess.STDOUT, start_new_session=True)
            try:
                while True:
                    self.sample(now + maximum)
                    rc = child.poll()
                    if rc is not None:
                        break
                    time.sleep(.2)
            finally:
                if child.returncode is None:
                    try:
                        os.killpg(child.pid, signal.SIGTERM)
                        child.wait(timeout=5)
                    except ProcessLookupError:
                        child.wait()
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait()
        data = keep.read_bytes()
        self.steps[phase] = {"argv": argv, "exit_code": rc,
                             "stdout_sha256": pin(keep), "elapsed_seconds": round(time.monotonic() - now, 3)}
        (self.path / "subprocesses.json").write_text(json.dumps(self.steps, indent=2) + "\n")
        need(rc == expected, f"{phase}: exited {rc}; expected {expected}; see {keep.name}")
        return data


def check_warnings(raw, source):
    chunks = []
    for line in raw.decode().replace(str(source), "{SOURCE}").splitlines():
        need(not line.startswith("%Error"), line)
        if line.startswith("%Warning-"):
            chunks.append([line])
        elif line.startswith("- V e r") or line.startswith("- Verilator:"):
            break
        elif chunks:
            chunks[-1].append(line)
    from hashlib import sha256
    found = {sha256(("\n".join(chunk) + "\n").encode()).hexdigest() for chunk in chunks}
    need(len(chunks) == 3 and found == DIAGNOSTICS, "unexpected frontend diagnostic")
    return sorted(found)


def archive_phase(run, mode):
    current = run.path / mode
    payload = sorted(p.relative_to(current).as_posix() for p in current.rglob("*") if p.is_file())
    hashes = {p: pin(current / p) for p in payload}
    need(payload and all(re.fullmatch(r"[A-Za-z0-9_./+-]+", p) and ".." not in Path(p).parts for p in payload),
         "unsafe scoped archive role")
    role_list = run.path / f"{mode}.archive-files"
    role_list.write_text("\n".join(payload) + "\n")
    archive = run.path / f"{mode}.tar.zst"
    deadline = time.monotonic() + 45
    # Check actual producer compression and every archived member's readback.
    with archive.open("xb") as target:
        tar = subprocess.Popen(["/usr/bin/tar", "-cf", "-", "-T", str(role_list)], cwd=current,
                               stdout=subprocess.PIPE)
        try:
            with subprocess.Popen(["/usr/bin/zstd", "-q", "-3", "-T1"], stdin=tar.stdout, stdout=target) as compressor:
                tar.stdout.close()
                need(compressor.wait(timeout=45) == 0 and tar.wait(timeout=5) == 0,
                     "could not archive the exact scoped outputs")
        finally:
            if tar.poll() is None:
                tar.kill()
                tar.wait()
    import tarfile
    with subprocess.Popen(["/usr/bin/zstd", "-q", "-dc", str(archive)], stdout=subprocess.PIPE) as decompressor:
        with tarfile.open(fileobj=decompressor.stdout, mode="r|") as items:
            seen = []
            for item in items:
                need(item.name in hashes and item.isfile() and item.name not in seen,
                     f"unexpected custody member: {item.name}")
                with items.extractfile(item) as content:
                    need(file_digest(content, "sha256").hexdigest() == hashes[item.name],
                         f"custody byte mismatch: {item.name}")
                seen.append(item.name)
            need(seen == payload and decompressor.wait(timeout=5) == 0, "incomplete archive readback")
    run.sample(deadline)
    (run.path / f"{mode}.archive-sha256.json").write_text(json.dumps(hashes, sort_keys=True, indent=2) + "\n")
    # Only the locally generated large model tree is reclaimed; all receipts, native
    # binary, test logs, and independently checked archive bytes remain available.
    shutil.rmtree(current / "obj")
    return {"archive_sha256": pin(archive), "members": len(payload),
            "member_ledger_sha256": pin(run.path / f"{mode}.archive-sha256.json")}


def parse_native(mode, raw):
    lines = raw.decode("ascii").splitlines()
    need(len(lines) == 1, "unexpected native terminal shape")
    if mode == "fixed-control":
        need(lines[0] == EXPECTED_CONTROL, "wrong fixed-way rejection")
        return {"expected_divergence": lines[0], "accepted_failed_bank_edge": False}
    fields = lines[0].split()
    need(fields[:2] == ["PASS", "p2_clean_paired_sram_empty_way_mounted"], "missing positive terminal")
    pairs = [re.fullmatch(r"([a-z0-9_]+)=(0|[1-9][0-9]*)", x) for x in fields[2:]]
    need(all(pairs) and len(pairs) == len(POSITIVE_CHECKS), "wrong positive counter schema")
    data = {p[1]: int(p[2]) for p in pairs}
    need(data == POSITIVE_CHECKS, "changed measured positive P141 causal result")
    return data


def frontend_inputs(dat, selected, manifest, verilator, root):
    allowed = {str(path): pin(path) for path in selected}
    allowed.update((entry["path"], entry["sha256"]) for entry in manifest["implicit_sources"])
    actual_tools = [verilator.with_name("verilator_bin"), root / "include/verilated_std.sv",
                    root / "include/verilated_std_waiver.vlt"]
    allowed.update((str(path), pin(path)) for path in actual_tools)
    rows = [shlex.split(line) for line in dat.read_text().splitlines() if line.startswith("S ")]
    need(all(len(row) == 9 and row[1].isdigit() for row in rows), "invalid frontend source ledger row")
    found = [row[-1] for row in rows]
    need(len(found) == len(set(found)) == len(allowed) and set(found) == set(allowed),
         "unexpected actual frontend source role")
    for row in rows:
        path = root_path(row[-1])
        need(path.stat().st_size == int(row[1]) and pin(path) == allowed[str(path)],
             f"frontend readback changed {path}")
    return allowed


def run_mode(mode, scope, src, manifest, board, cpp, root, verilator, make):
    where = scope.path / mode
    where.mkdir()
    before = [root_path(row["path"]) for row in manifest["sources"]]
    projection = where / "variant"
    py = [sys.executable, "-I", "-S", "-B"]
    cmd = [*py, src / PLACEMENT, "--root", before[-1], "--residency", src / STOCK,
           "--mode", mode, "--out-dir", projection]
    if mode == "empty-way":
        cmd.extend(("--selector", src / SELECTOR))
    scope.exec(mode + "-project", cmd, where)
    scope.exec(mode + "-replay", [*cmd, "--check"], where)
    selected = []
    for path in before:
        if path.name == Path(STOCK).name:
            if mode == "empty-way":
                selected.append(projection / Path(SELECTOR).name)
            path = projection / path.name
        elif path.name == RTL_TOP:
            path = projection / path.name
        selected.append(path)
    selected.append(board)
    need(len(selected) == len(set(selected)) == (73 if mode == "empty-way" else 72),
         "incorrect real mounted HDL closure")
    rtl = src / "hw/rtl"
    obj = where / "obj"
    command = [verilator, "--cc", "--output-split", "20000", "--language", "1800-2012", "--assert",
               "-Wall", "-Wno-fatal", "--top-module", TOP, "--Mdir", obj,
               *manifest["includes"], *manifest["defines"], "-y", rtl / "libs", "-y", rtl / "coherence/dir", *selected]
    ordered_hdl = {str(q): pin(q) for q in selected}
    (where / "ordered-hdl.json").write_text(json.dumps(ordered_hdl, indent=2) + "\n")
    warnings = check_warnings(scope.exec(mode + "-translate", command, where, maximum=120), src)
    head = obj / (MODEL + ".h")
    need(pin(head) == ABI_SHA, "actual generated ABI changed")
    dat = obj / (MODEL + "__verFiles.dat")
    opened = frontend_inputs(dat, selected, manifest, verilator, root)
    (where / "actual-frontend-inputs.json").write_text(json.dumps(opened, sort_keys=True, indent=2) + "\n")
    refs = [src / DV / "p2_golden_ref.cpp", src / DV / "p2_golden_ref.h",
            src / "hw/dv/hbm_de/p102_rs_codeword_ref.hpp"]
    frozen = {**opened, **{str(q): pin(q) for q in (cpp, head, dat, *refs)}}
    compiler = "/usr/bin/g++"
    common = [compiler, "-std=c++17", "-O0", "-Wall", "-Wextra", "-Werror",
              "-I" + str(obj), "-I" + str(src / DV), "-I" + str(src / "hw/dv/hbm_de"),
              "-isystem", root / "include", "-isystem", root / "include/vltstd"]
    scope.exec(mode + "-compile-rtl", [make, "-C", obj, "-j2", "-f", MODEL + ".mk",
             "VM_PARALLEL_BUILDS=0", "OBJCACHE=", "CXX=" + compiler, "LINK=" + compiler,
             "OPT_FAST=-O0", "OPT_SLOW=-O0"], where, maximum=300)
    scope.exec(mode + "-compile-driver", [*common, "-c", cpp, "-o", "driver.o"], where)
    scope.exec(mode + "-compile-oracle", [*common, "-c", refs[0], "-o", "oracle.o"], where)
    binary = where / MODEL
    scope.exec(mode + "-link", [compiler, "driver.o", "oracle.o", obj / (MODEL + "__ALL.a"),
             obj / "libverilated.a", "-pthread", "-lpthread", "-latomic", "-o", binary], where)
    expected_exit = 0 if mode == "empty-way" else 1
    terminal = parse_native(mode, scope.exec(mode + "-run", [binary], where, expected=expected_exit))
    need(all(pin(Path(q)) == h for q, h in frozen.items()), "input changed during scoped build")
    result = {"root": TOP, "expected_exit": expected_exit, "result": terminal, "abi_sha256": pin(head),
              "file_manifest_sha256": pin(dat), "binary_sha256": pin(binary),
              "actual_frontend_inputs": len(opened),
              "actual_frontend_inputs_sha256": pin(where / "actual-frontend-inputs.json"),
              "ordered_hdl_sha256": pin(where / "ordered-hdl.json"), "diagnostics": warnings}
    result.update(archive_phase(scope, mode))
    return result


def build(args):
    src = root_path(args.source_root, directory=True)
    configured = root_path(args.build_root, directory=True)
    out = root_path(args.out_dir, directory=True)
    need(not configured.is_relative_to(src) and out.is_relative_to(configured) and out != configured
         and not any(out.iterdir()), "choose a fresh empty output within the out-of-tree configure")
    for path, digest in PINS.items():
        need(pin(root_path(src / path)) == digest, f"changed source role: {path}")
    verilator = root_path(args.verilator)
    make = root_path(args.make)
    root = root_path(args.verilator_root, directory=True)
    suite = verilator.parents[1]
    need(verilator == suite / "bin/verilator" and root == suite / "share/verilator"
         and make == Path("/usr/bin/make"), "wrong pinned native tool roots")
    native_assets = {suite / path: value for path, value in TOOL_FILES.items()}
    native_assets.update((Path(path), value) for path, value in NATIVE_EXECUTABLES.items())
    need(all(pin(path) == value for path, value in native_assets.items()), "changed native tool asset")
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "LANG": "C", "TZ": "UTC",
           "VERILATOR_ROOT": str(root)}
    scope = ScopedRun(out, env)
    py = [sys.executable, "-I", "-S", "-B"]
    tool = scope.exec("verilator-version", [verilator, "--version"], out)
    need(tool.startswith(b"Verilator 5.050 2026-07-01 rev v5.050"), "wrong native Verilator")
    bundle = out / "bundle"
    compose = [*py, src / ASSEMBLER, "--source-root", src, "--build-root", configured, "--out-dir", bundle]
    scope.exec("production-assembly", compose, out)
    scope.exec("independent-production-replay", [*compose, "--check"], out)
    manifest = json.loads((bundle / "manifest.json").read_text())
    need(manifest["top"] == RTL_TOP.removesuffix(".sv") and len(manifest["sources"]) == 71
         and len(manifest["implicit_sources"]) == 14, "changed frozen production closure")
    bound = {}
    for entry in [*manifest["sources"], *manifest["implicit_sources"]]:
        path = root_path(entry["path"])
        need(pin(path) == entry["sha256"], "mismatched frozen production manifest")
        bound[path] = entry["sha256"]
    seed_out = out / "varied-seeds"
    seeds = json.loads(scope.exec("reference-seeds", [*py, src / SEEDS,
                       "--source-root", src, "--out-dir", seed_out], out))
    board = out / (TOP + ".sv")
    scope.exec("passive-board", [*py, src / BOARD_RECIPE, "--source", seeds["board"], "--out", board], out)
    scope.exec("driver-projection", [*py, src / CPP_RECIPE, seeds["driver"], out / "driver"], out)
    cpp = out / "driver" / (TOP + ".cpp")
    need(pin(board) == BOARD_SHA and pin(cpp) == CPP_SHA, "wrong passive board or test source")
    results = {mode: run_mode(mode, scope, src, manifest, board, cpp, root, verilator, make)
               for mode in ("empty-way", "fixed-control")}
    need(results["empty-way"]["binary_sha256"] != results["fixed-control"]["binary_sha256"],
         "same binary cannot represent both variants")
    need(all(pin(path) == value for path, value in bound.items())
         and all(pin(src / path) == value for path, value in PINS.items())
         and all(pin(path) == value for path, value in native_assets.items()), "inputs changed across variants")
    scope.exec("final-production-replay", [*compose, "--check"], out)
    receipt = {"schema_version": 1, "outcome": "pass",
               "scope": "modeled buffered SoC positive empty-way and pre-edge original-way control only",
               "minimum_free_bytes": scope.min_free, "peak_output_bytes": scope.peak,
               "native_asset_pins": {str(q): h for q, h in native_assets.items()},
               "results": results}
    (out / "summary.json").write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    print("P141 mounted gate PASS: verified clean placement and separately compiled fixed-way control")


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    for opt in ("source-root", "build-root", "out-dir", "verilator", "verilator-root", "make"):
        parser.add_argument(f"--{opt}", required=True)
    try:
        build(parser.parse_args())
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, f"P141 mounted gate: {error}\n")


if __name__ == "__main__":
    main()
