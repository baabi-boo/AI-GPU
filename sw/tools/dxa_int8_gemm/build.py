#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Assemble an isolated, deterministic Python zipapp and the compatible model contract."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import zipfile

HOME = Path(__file__).resolve().parent
ROOT = HOME.parents[2]
SIM = Path("sim/common/dxa_cold_kpair")
IMPLICIT = ("hw/rtl/VX_scope.vh", "hw/rtl/VX_platform.vh", "hw/unittest/verilator.vlt.in")
HOST = (
    "sw/runtime/common/dxa_cold_kpair_client.cpp",
    "sim/common/dxa_guarded/dxa_hbm_phy_media.cpp",
    *(str(SIM / (name + ".cpp")) for name in ("dxa_cold_kpair_sim_main", "dxa_cold_kpair_sim_runner")),
    *(str(SIM / (name + ".h")) for name in ("dxa_cold_kpair_second_host_frame", "dxa_cold_kpair_sim_runner",
                                          "dxa_cold_kpair_second_tmem_evidence", "dxa_cold_kpair_second_source_evidence")),
)


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=ROOT, text=True).strip()


def read(role):
    path = ROOT / role
    if path.resolve(strict=True) != path or not path.is_relative_to(ROOT) or not path.is_file():
        raise ValueError(f"invalid source role {role}")
    return path.read_bytes()


def contract():
    head, tree = git("rev-parse", "HEAD", "HEAD^{tree}").splitlines()
    meta = dict(source_head=head, source_tree=tree, dirty=bool(git("status", "--porcelain", "-uall")),
                implicit={role: sha256(read(role)).hexdigest() for role in IMPLICIT},
                host={role: sha256(read(role)).hexdigest() for role in HOST})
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
