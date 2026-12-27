#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Assemble an isolated, deterministic Python zipapp and the compatible model contract."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import time
import zipfile

HOME = Path(__file__).resolve().parent
ROOT = HOME.parents[2]
SIM = Path("sim/common/dxa_cold_kpair")
IMPLICIT = ("hw/rtl/VX_scope.vh", "hw/rtl/VX_platform.vh", "hw/unittest/verilator.vlt.in")
HOST_ROLES = "sw/common/dxa_cold_product.py"
HEADERS = tuple(str(SIM / (name + ".h")) for name in (
    "dxa_cold_kpair_second_host_frame", "dxa_cold_kpair_sim_runner",
    "dxa_cold_kpair_second_tmem_evidence", "dxa_cold_kpair_second_source_evidence"))


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=ROOT, text=True).strip()


def read(role):
    path = ROOT / role
    if path.resolve(strict=True) != path or not path.is_relative_to(ROOT) or not path.is_file():
        raise ValueError(f"invalid source role {role}")
    return path.read_bytes()


def contract():
    head, tree = git("rev-parse", "HEAD", "HEAD^{tree}").splitlines()
    table = read(HOST_ROLES)
    roles = runpy.run_path(str(ROOT / HOST_ROLES))
    cpp = tuple(map(str, roles["CPP_UNITS"]))
    tools = roles["VERILATOR_INPUTS"]
    if (len(cpp) != 4 or len({Path(p).stem for p in cpp}) != 4 or read(HOST_ROLES) != table
            or set(tools) != {"bin/verilator_bin", "share/verilator/include/verilated_std.sv",
                              "share/verilator/include/verilated_std_waiver.vlt"}):
        raise ValueError("invalid or changing host role table")
    meta = dict(source_head=head, source_tree=tree, dirty=bool(git("status", "--porcelain", "-uall")),
                cpp_units=cpp, client_include=str(roles["CLIENT_INCLUDE"]),
                host_roles_sha256=sha256(table).hexdigest(), verilator_inputs=tools,
                implicit={role: sha256(read(role)).hexdigest() for role in IMPLICIT},
                host={role: sha256(read(role)).hexdigest() for role in (*cpp, *HEADERS)})
    for key, name in (("manifest", "product-rtl.json"), ("failure", "product-read-failure-rtl.json")):
        if key == "failure" and not (ROOT / SIM / name).exists():
            continue
        content = read(SIM / name)
        rows = json.loads(content)
        if len({role for role, _ in rows}) != len(rows):
            raise ValueError(f"duplicate RTL role in {name}")
        for role, digest in rows:
            if not role.startswith("hw/rtl/") or digest != sha256(read(role)).hexdigest():
                raise ValueError(f"changed RTL role {role}")
        meta[key] = dict(sha256=sha256(content).hexdigest(), rows=rows)
    return meta


def main():
    start = time.monotonic()
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", required=True, type=Path)
    output = parser.parse_args().output.absolute()
    if (output.name != "dxa-int8-gemm" or output.parent.resolve(strict=True).is_relative_to(ROOT)
            or output.is_symlink() or (output.exists() and not output.is_file())):
        parser.error("use dxa-int8-gemm in a configured directory outside the source tree")
    meta = contract()
    meta["builder_sha256"] = sha256(read(HOME / "build.py")).hexdigest()
    supervisor = read("sw/common/dxa_process.py")
    meta["supervisor_sha256"] = sha256(supervisor).hexdigest()
    files = {"__main__.py": b"from dxa_gemm.cli import main\nraise SystemExit(main())\n",
             "dxa_process.py": supervisor,
             "dxa_gemm/contract.json": json.dumps(meta, sort_keys=True).encode()}
    for name in ("__init__", "cli", "client", "model", "monitor", "reference", "tiles", "transport", "wire"):
        role = f"dxa_gemm/{name}.py"
        files[role] = read(HOME / role)
    for role, data in files.items():
        if role.endswith(".py"):
            compile(data, role, "exec")
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        path = Path(directory) / output.name
        with path.open("xb") as stream:
            stream.write(b"#!/usr/bin/env -S python3 -I -S -B\n")
            with zipfile.ZipFile(stream, "w") as archive:
                for role, data in files.items():
                    archive.writestr(zipfile.ZipInfo(role), data)
        path.chmod(0o755)
        subprocess.run([path, "--help"], stdout=subprocess.DEVNULL, check=True, timeout=10)
        os.replace(path, output)
    print(f"Built experimental host client {output} sha256={sha256(output.read_bytes()).hexdigest()} "
          f"build_seconds={time.monotonic() - start:.6f}")


if __name__ == "__main__":
    main()
