# SPDX-License-Identifier: Apache-2.0
"""Bind the user-selected ELF to its build receipt, compiled features and compatible sources."""

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import file_digest
from importlib.resources import files
import json
import os
from pathlib import Path
import re
import stat

from . import digest, require

CONTRACT = json.loads(files(__package__).joinpath("contract.json").read_bytes())
ARCHIVE = Path(__file__).parents[1]
CPP_ORDER = tuple(Path(role).stem for role in CONTRACT["cpp_units"])
COMPILERS = {"compile-" + stem for stem in CPP_ORDER}
STAGES = COMPILERS | {"verilator-version", "product-translate", "compile-product-rtl",
                      "model-members", "runtime-members", "link"}
COMPILE_LIMIT = {"strict": 900, "serial-extended": 1350}
FEATURES = (
    "paid_lease_retire", "paid_source_retire", "paid_boot_rearm", "second_stock_lease",
    "second_import", "second_readback", "second_compute", "second_writeback",
    "second_result_readback", "second_result_auth", "second_result_write",
    "second_result_verify", "second_result_write_close", "second_host_result",
)


@dataclass(frozen=True)
class Profile:
    retire: bool
    windows: bool
    failure: bool
    error_revoke: bool = False

    def options(self):
        if self.windows:
            args = ["--second-source-windows"]
            if self.failure:
                args.append("--second-read-failure")
            if self.error_revoke:
                args.append("--second-source-error-revoke")
            return args
        return ["--second-tmem-lease-retire" if self.retire else "--second-result-host"]


@dataclass(frozen=True)
class Model:
    path: Path
    fd: int
    profile: Profile
    identity: dict


@contextmanager
def regular(path):
    require(path.resolve(strict=True) == path, f"symlink or noncanonical file path: {path}")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(fd)
        require(stat.S_ISREG(before.st_mode), f"expected a regular file: {path}")
        yield stream
        after = path.lstat()
        require(os.path.samestat(before, after) and before.st_ctime_ns == after.st_ctime_ns,
                f"file changed during use: {path}")


def read_bytes(path, limit, *, exact=False):
    with regular(path) as f:
        size = os.fstat(f.fileno()).st_size
        require(size == limit if exact else size <= limit,
                f"{path}: expected {'exactly' if exact else 'at most'} {limit} bytes, got {size}")
        data = f.read(size + 1)
        require(len(data) == size, f"incomplete or changing file: {path}")
        return data


def load_receipt(raw):
    def pairs(items):
        result = dict(items)
        require(len(result) == len(items), "duplicate field in model receipt")
        return result

    def invalid(value):
        raise ValueError("unexpected JSON number in model receipt")

    try:
        record = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs,
                            parse_float=invalid, parse_constant=invalid)
    except RecursionError as error:
        raise ValueError("excess nesting in model receipt") from error
    require(isinstance(record, dict), "expected a JSON object for the model receipt")
    return record


def check_profile(receipt):
    extras = ("second_tmem_lease_retire", "second_source_windows", "second_read_failure",
              "second_source_error_revoke")
    active = [name for name in extras if name in receipt]
    required = (*FEATURES, "result_egress", "require_import_write_origin", *active)
    require(all(receipt.get(k) is True for k in required)
            and receipt["second_slot"] is False and receipt["write_error_close"] is False
            and receipt["raw_profile"] == 3 and tuple(active) == extras[:len(active)],
            "expected the paired host result build or its complete retirement/window extension")
    keys = set(required) | {
        "second_slot", "raw_profile", "write_error_close", "source_head", "source_tree",
        "manifest_sha256", "ordered_rtl", "actual_opens", "commands", "cpp_roles", "model_members",
        "header_sha256", "elf_sha256", "second_host_egress_headers",
    }
    # Error-side revocation uses the same 134 roles as the held diagnosis.
    companions = ("second_tmem_evidence_header", "second_source_evidence_header",
                  "second_read_failure_manifest_sha256")
    keys.update(companions[:len(active)])
    if "resource_profile" in receipt:
        keys.update(("resource_profile", "supervisor_sha256"))
        require(receipt["resource_profile"] in COMPILE_LIMIT and
                receipt.get("supervisor_sha256") == CONTRACT["supervisor_sha256"],
                "unknown resource profile or mismatched build supervisor")
        if "compile_inputs_sha256" in receipt:
            keys.add("compile_inputs_sha256")
    if "second_source_error_revoke" in active:
        require("compile_inputs_sha256" in receipt, "source error revoke profile requires a compile inventory")
    require(receipt.keys() == keys, "missing or unexpected fields in paired build receipt")
    return Profile(*(name in active for name in extras)), active


def _digest_field(value):
    return bool(re.fullmatch("[0-9a-f]{64}", value) and int(value, 16))


def _recorded_path(text):
    path = Path(text)
    require(path.is_absolute() and ".." not in path.parts and "\0" not in text and str(path) == text,
            "noncanonical build path")
    return path


def check_roles(receipt, profile, active):
    host = CONTRACT["host"]
    require(receipt["cpp_roles"] == {p: h for p, h in host.items() if p.endswith(".cpp")},
            "model host sources differ from this client's contract")
    headers = {"second_host_egress_headers": ("host_frame.h", "sim_runner.h")}
    if profile.retire:
        headers["second_tmem_evidence_header"] = ("tmem_evidence.h",)
    if profile.windows:
        headers["second_source_evidence_header"] = ("source_evidence.h",)
    for key, suffixes in headers.items():
        require(receipt[key] == {p: h for p, h in host.items() if p.endswith(suffixes)},
                f"wrong {key} in model receipt")

    roles = CONTRACT["manifest"]["rows"].copy()
    require(receipt["manifest_sha256"] == CONTRACT["manifest"]["sha256"], "changed product manifest")
    if profile.failure:
        require("failure" in CONTRACT and
                receipt["second_read_failure_manifest_sha256"] == CONTRACT["failure"]["sha256"],
                "missing or changed read-failure manifest")
        roles[-1:-1] = CONTRACT["failure"]["rows"]
    ordered = [p for p, _ in roles]
    require(receipt["ordered_rtl"] == ordered, "unexpected ordered RTL roles")
    argv = receipt["commands"]["product-translate"]["argv"]
    root = argv[-1].removesuffix(ordered[-1])
    opened = receipt["actual_opens"]
    require(root.startswith("/") and root.endswith("/") and len(opened) == len(roles) + 6
            and argv[-len(roles):] == [root + name for name in ordered]
            and all(opened[root + name] == h for name, h in roles), "actual RTL inputs disagree")
    implicit = CONTRACT["implicit"]
    require(all(opened[root + role] == h for role, h in implicit.items()), "changed implicit RTL inputs")
    source = _recorded_path(root.removesuffix("/"))
    prefix = check_recipe(receipt["commands"], source, ordered, active)
    tools = CONTRACT["verilator_inputs"]
    require(all(opened.get(str(prefix / role)) == h for role, h in tools.items()),
            "missing or changed Verilator component identity")
    return tools


def check_recipe(commands, root, ordered, active):
    """Reconstruct the ten invocations without requiring files from the original build host."""
    def exact(name, argv, message):
        require(commands[name]["argv"] == list(map(str, argv)), message)

    output = _recorded_path(commands["link"]["argv"][-1])
    require(output.name == "dxa-cold-kpair-sim", "wrong recorded link destination")
    build = output.parent
    obj = build / "obj"
    module = Path(ordered[-1]).stem
    archive = "V" + module + "__ALL.a"
    translate = commands["product-translate"]["argv"]
    ver = _recorded_path(translate[0])
    require(ver.name == "verilator" and ver.parent.name == "bin", "wrong Verilator launcher")
    include = ver.parents[1] / "share/verilator/include"
    cfg = _recorded_path(translate[14].removeprefix("-I"))
    require(cfg.name == "hw", "wrong generated configuration include")
    require(not cfg.parent.is_relative_to(root) and not build.is_relative_to(root),
            "expected out-of-tree configuration and model build")
    rtl = root / "hw/rtl"
    features = [name.upper() for name in (*FEATURES, *active)]
    params = ["-GENABLE_HOST_RESULT=1'b1", *(f"-GENABLE_{x}=1'b1" for x in features)]
    params.insert(5, "-GREQUIRE_IMPORT_WRITE_ORIGIN=1'b1")
    defines = ["-DAIGPU_DXA_PAID_RESULT=1", *(f"-DAIGPU_DXA_{x}=1" for x in features),
               "-DAIGPU_DXA_RAW_PROFILE=3"]
    exact("verilator-version", [ver, "--version"], "translation and version disagree")
    exact("product-translate", [
        ver, "--cc", "--assert", "--language", "1800-2012", "--x-initial", "unique", "--x-assign", "unique",
        "-Wall", "-DASSERTIONS", "-DSIMULATION", "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64",
        *("-I" + str(p) for p in (cfg, rtl, rtl / "libs", rtl / "tmem", rtl / "tcu/v2")),
        root / "hw/unittest/verilator.vlt.in", "--Mdir", obj, "--top-module", module,
        *params, "-GRAW_RECORD_PROFILE=3", "--output-split", "20000", *(root / p for p in ordered)],
        "unexpected translation recipe or assertion settings")
    exact("compile-product-rtl", [
        "/usr/bin/make", "-C", obj, "-j1", "-f", "V" + module + ".mk", "-f", build / "split-no-pch.mk",
        "VM_DEFAULT_RULES=0", "VM_PARALLEL_BUILDS=1", "OBJCACHE=", "CXX=/usr/bin/g++", "LINK=/usr/bin/g++",
        "AR=/usr/bin/ar --thin", "OPT_FAST=-O0", "OPT_SLOW=-O0", archive, "libverilated.a"],
        "unexpected product compilation")
    for name, lib in (("model-members", archive), ("runtime-members", "libverilated.a")):
        exact(name, ["/usr/bin/ar", "t", "obj/" + lib], f"unexpected archive for {name}")
    objects = []
    for stem, role in zip(CPP_ORDER, CONTRACT["cpp_units"], strict=True):
        target = build / (stem + ".o")
        exact("compile-" + stem, [
            "/usr/bin/g++", "-std=c++17", "-O0", "-Wall", "-Wextra", "-Werror", "-pedantic",
            *defines, "-I" + str(obj), "-I" + str(root / CONTRACT["client_include"]),
            "-isystem", include, "-isystem", include / "vltstd", "-c", root / role, "-o", target],
            f"unexpected compile role or build flags for {stem}")
        objects.append(target)
    exact("link", ["/usr/bin/g++", *objects, obj / archive, obj / "libverilated.a",
                   "-pthread", "-lpthread", "-latomic", "-o", output], "unexpected host link inputs")
    return ver.parents[1]


def check_members(directory, receipt):
    members = []
    module = "obj/V" + Path(receipt["ordered_rtl"][-1]).stem
    for name in ("model-members", "runtime-members"):
        raw = read_bytes(directory / (name + ".log"), 1 << 20)
        require(raw and digest(raw) == receipt["commands"][name]["output_sha256"],
                f"missing or inconsistent {name}")
        listed = raw.decode("utf-8").splitlines()
        if name == "runtime-members":
            require(listed == ["obj/verilated.o", "obj/verilated_threads.o"],
                    "wrong runtime archive ownership")
        else:
            pattern = re.compile(re.escape(module) + r"(?:_[A-Za-z0-9_]+)?\.o")
            require(module + ".o" in listed and all(map(pattern.fullmatch, listed)),
                    "wrong model archive ownership")
        members.extend(listed)
    recorded = receipt["model_members"]
    require(len(members) == len(recorded) and recorded.keys() == set(members)
            and all(name == "obj/" + Path(name).name and name.endswith(".o") and _digest_field(h)
                    for name, h in recorded.items())
            and _digest_field(receipt["header_sha256"]),
            "incomplete or inconsistent model object inventory")
    # The member inventory records dependency-file hashes. It supplies
    # names only for the separate inventory of actual compilation inputs.
    if "compile_inputs_sha256" not in receipt:
        return dict(entries=0, sha256=None, scope="absent in legacy receipt")
    inputs = receipt["compile_inputs_sha256"]
    roles = set(members) | {name + ".o" for name in CPP_ORDER}
    roles.update(name[:-2] + ".cpp" for name in members if name.startswith(module))
    roles.update((module + "__ALL.a", "obj/libverilated.a"))
    require(type(inputs) is dict and inputs.keys() == roles
            and all(type(value) is str and _digest_field(value) for value in inputs.values()),
            "incomplete or invalid compilation input inventory")
    canonical = json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode("ascii")
    return dict(entries=len(inputs), sha256=digest(canonical), scope="recorded paths and digest syntax")


def check_stage_metadata(stage, name, profile):
    keys = {"argv", "exit_code", "output_sha256"}
    if profile is not None:
        limits = {"compile-product-rtl": COMPILE_LIMIT[profile], "product-translate": 230}
        keys.update(("timeout_seconds", "elapsed_ns", "peak_child_kib_so_far", "disk_free_after"))
        require(stage.get("timeout_seconds") == limits.get(name, 180)
                and all(type(stage.get(k)) is int and stage[k] > 0 for k in ("elapsed_ns", "peak_child_kib_so_far"))
                and stage["elapsed_ns"] <= stage["timeout_seconds"] * 10**9
                and type(stage.get("disk_free_after")) is int and stage["disk_free_after"] >= 0,
                f"invalid resource measurements or lifetime for {name}")
    require(stage.keys() == keys, f"missing or unexpected stage fields for {name}")


def check_commands(directory, commands, profile):
    require(set(commands) == STAGES, "incomplete or unexpected model build stages")
    for name in sorted(STAGES):
        stage = commands[name]
        check_stage_metadata(stage, name, profile)
        argv = stage["argv"]
        require(type(stage["exit_code"]) is int and stage["exit_code"] == 0
                and isinstance(argv, list) and argv and all(type(x) is str for x in argv),
                f"unsuccessful build stage {name}")
        with regular(directory / f"{name}.log") as log:
            require(os.fstat(log.fileno()).st_size <= 32 << 20
                    and file_digest(log, "sha256").hexdigest() == stage["output_sha256"],
                    f"changed build log for {name}")
            if name == "product-translate":
                log.seek(0)
                require(all(not line.lstrip().lower().startswith((b"%warning", b"%error")) for line in log),
                        "unexpected product RTL frontend diagnostics")
    version = read_bytes(directory / "verilator-version.log", 4096)
    require(version == b"Verilator 5.050 2026-07-01 rev v5.050\n"
            and digest(version) == commands["verilator-version"]["output_sha256"],
            "expected pinned Verilator 5.050")
    return version.decode("ascii").strip()


def require_no_failure_marker(directory):
    marker = directory / "build-failure.json"
    try:
        marker.lstat()  # A dangling link is still an entry in this build.
    except FileNotFoundError:
        return
    raise ValueError(f"model build failure marker present: {marker}")


@contextmanager
def open_model(path):
    require(path.name == "dxa-cold-kpair-sim", "provide the dxa-cold-kpair-sim ELF with its build receipt")
    require_no_failure_marker(path.parent)
    raw = read_bytes(path.parent / "build-receipt.json", 4 << 20)
    rec = load_receipt(raw)
    try:
        profile, active = check_profile(rec)
        require(all(re.fullmatch("[0-9a-f]{40}", rec[key]) and int(rec[key], 16)
                    for key in ("source_head", "source_tree")),
                "invalid model source identity")
        require(rec["source_head"] != CONTRACT["source_head"] or rec["source_tree"] == CONTRACT["source_tree"],
                "model source commit and tree disagree")
        version = check_commands(path.parent, rec["commands"], rec.get("resource_profile"))
        tools = check_roles(rec, profile, active)
        inventory = check_members(path.parent, rec)
        claimed = rec["elf_sha256"]
    except (KeyError, IndexError, AttributeError, TypeError) as error:
        raise ValueError(f"malformed or incomplete paired model receipt ({error})") from error
    with regular(path) as elf:
        info = os.fstat(elf.fileno())
        require(os.access(path, os.X_OK) and info.st_size <= 1 << 30 and elf.read(4) == b"\x7fELF"
                and not info.st_mode & (stat.S_ISUID | stat.S_ISGID), "expected executable model ELF")
        elf.seek(0)
        require(file_digest(elf, "sha256").hexdigest() == claimed, "ELF differs from build receipt")
        data = {k: rec[k] for k in ("elf_sha256", "source_head", "source_tree", "manifest_sha256")}
        data.update(build_receipt_sha256=digest(raw), profile="aigpu-b2-tile", xlen=64,
                    options=profile.options(), verilator=version, verilator_bin_sha256=tools["bin/verilator_bin"],
                    verilator_input_digests=tools,
                    rtl_files=len(rec["ordered_rtl"]), actual_opens=len(rec["actual_opens"]),
                    object_inventory_entries=len(rec["model_members"]), compile_inputs=inventory,
                    successful_build_stages=len(STAGES))
        if profile.failure:
            data["second_read_failure_manifest_sha256"] = rec["second_read_failure_manifest_sha256"]
        data["resource_profile"] = rec.get("resource_profile", "legacy")
        if "resource_profile" in rec:
            stages = rec["commands"]
            data.update(supervisor_sha256=rec["supervisor_sha256"],
                        build_stages_elapsed_ns=sum(s["elapsed_ns"] for s in stages.values()),
                        build_peak_child_kib=max(s["peak_child_kib_so_far"] for s in stages.values()))
        yield Model(path, elf.fileno(), profile, data)
        require_no_failure_marker(path.parent)
