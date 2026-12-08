#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run generic retained-memory structural synthesis of the selected P2 SoC."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import resource
import shutil
import signal
import subprocess
import sys
import time
from types import ModuleType

ELABORATOR = "ad0198c7721f36ba16ea7277f583022d1018387b1b7224e887c153e0a7fd699d"
VALIDATOR_SHA256 = "55e53a5b544d27bb513319149311487b352e87a705a7d2ac07d5deef566dfa43"
TOOL_SHA256 = {
    "bin/yosys": "7c3e3396b38c129dd7485be5a0a0f0da8e495a94c8fd486059e3bea043a588d6",
    "libexec/yosys": "f530db107f363749925193a5f3964edc4de3a257a3b2465ff533ca977ad01d85",
    "share/yosys/plugins/slang.so": "7a12fdbdd08e0f515e1271d515ab5d08244959d22a9045bc9c59584f76f91f3d",
    "lib/ld-linux-x86-64.so.2": "c5e80a563850d6ab5c2f2482e4202d9c1b71fbf44854b8c399e63527202c64e1",
    "lib/libffi.so.8": "1a0dc86f787f73e025a6e521056360afcbe70f2a82cd808132fefc2b4ee95daa",
    "lib/libz.so.1": "fbf56b0e59287033b6579bbbeae2f9de2fe86ad5bf2bd44d44aad67a15109318",
    "lib/libtcl8.6.so": "6dfbe2faf2a776485be94cb87bed369337bcf9236ee4c955e45004f8253ade8a",
    "lib/libreadline.so.8": "d2e865b97bc4631f9eec46a202d69f5407695734a3bbaeb8c838a93d1bfe5902",
    "lib/libstdc++.so.6": "5bb0d21308f123b6ad46c6f35b42cedfcb8d6d439a53aa3dae04d880aaffdde3",
    "lib/libm.so.6": "beea4eeacfcfa2cd96011b959a826c97cf4a774017e214f6a34d7eea3d49cd88",
    "lib/libgcc_s.so.1": "9d339ecb409578d6a5d587e6c537a8f9589b8a13fefba30d167433a4b5758bee",
    "lib/libc.so.6": "a3947513a02831ec692ebf13053c07614882ab54a2101fb91a1b15724062ed0c",
    "lib/libtinfo.so.6": "085dbbe5dc38619276bdd0af37ae588969b1308baded09a2990ce8824a602912",
}
VERSION = "Yosys 0.71+211 (git sha1 bc7e35f27, Release, Clang /usr/bin/clang++ 21.1.8)"
MIB = 1 << 20
MAX_FILE = 768 * MIB
MAX_OUTPUT = 1024 * MIB
SECONDS = 540
NETLIST = "retained-structural.json"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return sha256_file(stream)


def sha256_file(stream):
    result = sha256()
    for chunk in iter(lambda: stream.read(1 * MIB), b""):
        result.update(chunk)
    return result.hexdigest()


def load_module(path, expected):
    # Compile exactly the measured bytes: -B alone can still read cached bytecode.
    source = path.read_bytes()
    require(sha256(source).hexdigest() == expected, f"unexpected source bytes: {path.name}")
    module = ModuleType(path.stem)
    module.__file__ = str(path)
    sys.modules[module.__name__] = module
    try:
        exec(compile(source, str(path), "exec"), module.__dict__)
    except BaseException:
        del sys.modules[module.__name__]
        raise
    return module


def tool_receipt(tool, canonical):
    tool = canonical(tool)
    base = tool.parents[1]
    require(tool == base / "bin/yosys", "expected pinned OSS CAD Suite bin/yosys")
    paths = {base / key: value for key, value in TOOL_SHA256.items()}
    for path, expected in paths.items():
        require(path.resolve(strict=True) == path and path.is_file() and digest(path) == expected,
                f"wrong pinned tool asset: {path.relative_to(base)}")
    return tool, base / "share/yosys/plugins/slang.so", paths


def loader_receipt(tool, plugin, assets, env):
    base = tool.parents[1]
    lib = base / "lib"
    expected = {path for path in assets if path.parent == lib}
    loader = lib / "ld-linux-x86-64.so.2"
    invocation = [str(loader), "--inhibit-cache", "--inhibit-rpath", "",
                  "--library-path", str(lib), "--list"]
    dependencies = {}
    for file in (base / "libexec/yosys", plugin):
        result = subprocess.run(invocation + [str(file)], env=env, check=True, timeout=10,
                                capture_output=True, text=True)
        require(not result.stderr, f"unexpected dynamic loader diagnostic for {file.name}")
        resolved = set()
        for line in result.stdout.splitlines():
            entry = line.strip().split(" (0x", 1)[0]
            if entry == "linux-vdso.so.1":
                continue
            target = Path(entry.split(" => ", 1)[-1])
            require(target in expected, f"unbound resolved tool library: {target}")
            resolved.add(target)
        require(loader in resolved and resolved <= expected and len(resolved) > 1,
                f"incomplete dynamic loader receipt for {file.name}")
        dependencies[file.name] = sorted(map(str, resolved))
    require(set().union(*(set(paths) for paths in dependencies.values())) == set(map(str, expected)),
            "tool runtime library set changed")
    return dependencies


def build_flow(top, includes, files):
    frontend = ["read_slang", "-D", "SYNTHESIS", "--keep-hierarchy", "--top", top]
    frontend.extend("-I" + x.removeprefix("+incdir+") for x in includes)
    frontend.extend(files)
    return "\n".join((
        " ".join(frontend),
        f"hierarchy -check -top {top}",
        "proc",
        "opt",
        "memory_collect",
        "check -assert",
        f"stat -top {top}",
        f"write_json {NETLIST}",
        "",
    ))


def child_limits():
    resource.setrlimit(resource.RLIMIT_AS, (7680 * MIB, 7680 * MIB))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_FILE, MAX_FILE))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def run_flow(command, output, env):
    free = shutil.disk_usage(output).free
    require(free >= 2 * (1 << 30), "structural synthesis requires at least 2 GiB free")
    deadline = time.monotonic() + SECONDS
    started = time.monotonic()
    peak = 0
    with (output / "yosys.log").open("xb") as log:
        process = subprocess.Popen(
            command, cwd=output, stdout=log, stderr=subprocess.STDOUT, env=env,
            start_new_session=True, preexec_fn=child_limits,
        )
        try:
            while True:
                free = min(free, shutil.disk_usage(output).free)
                size = 0
                for entry in output.iterdir():
                    try:
                        size += entry.stat().st_size
                    except FileNotFoundError:
                        continue
                peak = max(peak, size)
                require(free >= 1024 * MIB and peak <= MAX_OUTPUT and time.monotonic() < deadline,
                        "structural synthesis exceeded the elapsed/output/free-space budget")
                code = process.poll()
                if code is not None:
                    break
                time.sleep(0.5)
        finally:
            if process.returncode is None:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                    process.wait(timeout=5)
                except ProcessLookupError:
                    process.wait()
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
    require(code == 0, f"Yosys exited {code}; see yosys.log")
    return {"minimum_free_bytes": free, "peak_output_bytes": peak,
            "elapsed_seconds": round(time.monotonic() - started, 3)}


def validate_netlist(topology, netlist):
    def timed_out(_signum, _frame):
        raise ValueError("retained topology validation exceeded 180 seconds")

    previous = signal.signal(signal.SIGALRM, timed_out)
    signal.setitimer(signal.ITIMER_REAL, 180)
    try:
        return topology.validate_topology(netlist)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def run(args):
    script = Path(__file__).resolve()
    p139 = script.with_name("elaborate_p139_clean_paired_buffer_profile.py")
    bind = load_module(p139, ELABORATOR)
    source = bind.canonical(args.source_root, True)
    build = bind.canonical(args.build_root, True)
    bundle = bind.canonical(args.bundle, True)
    require(script.parent == source / "hw/scripts", "runner must come from the bound source tree")
    require(build != source and not build.is_relative_to(source)
            and bundle.is_relative_to(build), "expected a configured out-of-tree bundle")
    manifest = bind.canonical(bundle / "manifest.json")
    contents, frozen = bind.freeze(manifest, source, build, bundle)
    assembler, assembly = bind.bind_assembler(source, build, bundle, frozen[manifest])
    validator = bind.canonical(script.with_name("validate_p140_clean_paired_buffer_topology.py"))
    topology = load_module(validator, VALIDATOR_SHA256)
    frozen.update({p139: ELABORATOR, assembler: bind.ASSEMBLER_SHA,
                   script: digest(script), validator: VALIDATOR_SHA256})
    active = [row["path"] for row in contents["sources"]]
    implicit = [row["path"] for row in contents["implicit_sources"] if row["path"].endswith(".sv")]
    headers = [row["path"] for row in contents["implicit_sources"] if row["path"].endswith(".vh")]
    require(len(active) == 71 and all(p.endswith(".sv") for p in active)
            and len(implicit) == 9 and len(headers) == 5, "unexpected synthesizable closure")
    tool, plugin, tools = tool_receipt(args.yosys, bind.canonical)
    frozen.update(tools)
    # Do not let caller-provided Tcl/plugin settings change the selected tool.
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "LANG": "C", "TZ": "UTC"}
    dynamic_libraries = loader_receipt(tool, plugin, tools, env)
    version = subprocess.run([str(tool), "-V"], env=env, check=True, timeout=10, capture_output=True,
                             text=True)
    require(version.stdout.strip() == VERSION and not version.stderr, "unexpected Yosys version")
    desired = Path(args.out_dir)
    parent = bind.canonical(desired.parent, True)
    require(parent.is_relative_to(build) and not parent.is_relative_to(bundle)
            and bind.SAFE.fullmatch(desired.name) and desired.name not in (".", ".."),
            "output must be a fresh sibling outside the source bundle")
    out = parent / desired.name
    out.mkdir()
    flow = out / "flow.ys"
    flow.write_text(build_flow(bind.TOP, contents["includes"], active + implicit), encoding="ascii")
    ledger = {
        "schema_version": 1,
        "top": bind.TOP,
        "mode": "generic-retained-memory",
        "defines": ["SYNTHESIS"],
        "explicit_production_sv": active + implicit,
        "immediate_header_roles": headers,
        "includes": contents["includes"],
        "assembly": assembly,
        "bound_inputs": {str(path): value for path, value in frozen.items()},
        "yosys_version": VERSION,
        "resolved_native_libraries": dynamic_libraries,
    }
    ledger_path = out / "structural-inputs.json"
    ledger_path.write_text(json.dumps(ledger, sort_keys=True, indent=2) + "\n", encoding="ascii")
    command = [str(tool), "-Q", "-T", "-m", str(plugin), "-s", flow.name]
    actual = run_flow(command, out, env)
    for path, expected in frozen.items():
        require(digest(path) == expected, f"input changed during structural synthesis: {path}")
    with (out / "yosys.log").open("rb") as stream:
        checks = sum(line.rstrip() == b"Found and reported 0 problems." for line in stream)
    require(checks == 1, "missing unique clean Yosys structural check receipt")
    netlist = out / NETLIST
    require(netlist.is_file() and netlist.stat().st_size > 0, "Yosys returned no structural netlist")
    topology_summary = validate_netlist(topology, netlist)
    receipt = {"schema_version": 1, "status": "passed", "mode": ledger["mode"],
               "top": bind.TOP, "summary": topology_summary, "resources": actual,
               "artifacts": {path.name: {"sha256": digest(path), "bytes": path.stat().st_size}
                             for path in (flow, ledger_path, out / "yosys.log", netlist)}}
    (out / "summary.json").write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n",
                                      encoding="ascii")
    print(json.dumps({"top": bind.TOP, "mode": ledger["mode"], "receipt": str(out / "summary.json")},
                     sort_keys=True))


def main():
    parser = ArgumentParser(description=__doc__)
    for option in ("source-root", "build-root", "bundle", "yosys", "out-dir"):
        parser.add_argument(f"--{option}", required=True)
    args = parser.parse_args()
    try:
        run(args)
    except (KeyError, OSError, subprocess.SubprocessError, TypeError, ValueError) as error:
        parser.exit(1, f"retained-memory synthesis failed: {error}\n")


if __name__ == "__main__":
    main()
