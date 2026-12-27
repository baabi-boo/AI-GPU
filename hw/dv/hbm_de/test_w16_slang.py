# SPDX-License-Identifier: Apache-2.0
"""Positive and negative capability tests with a real Yosys executable."""

import argparse
import json
import os
from pathlib import Path
import subprocess

from run_w16_a import ROOT, _check_slang_netlist, executable, select_slang, sha256


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yosys", required=True)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()
    output = args.out_dir.resolve()
    if output.is_relative_to(ROOT) or not output.is_dir() or any(output.iterdir()):
        parser.error("use a new empty output directory outside the checkout")
    env = os.environ.copy()
    yosys = executable(args.yosys)
    receipt = {"rejected_tools": [], "rejected_designs": {}}
    flags = select_slang(yosys, output, env, receipt, 15)
    for tool in ("true", "false"):
        folder = output / tool
        folder.mkdir()
        try:
            select_slang(executable(tool), folder, env, {}, 15)
        except RuntimeError as error:
            if "no working read_slang frontend" not in str(error):
                raise
            receipt["rejected_tools"].append(tool)
        else:
            raise RuntimeError(f"{tool} unexpectedly accepted as a synthesis tool")

    invalid = output / "invalid.sv"
    invalid.write_text("module frontend(output logic y);\n"
                       "    assign y = missing_signal;\nendmodule\n", encoding="ascii")
    for mode, probe in receipt["slang"]["attempts"].items():
        if not probe["supported"]:
            continue
        valid = (output / "slang-probe" / f"{mode}.json").read_text(encoding="utf-8")
        changed = json.loads(valid)
        cell, = changed["modules"]["frontend"]["cells"].values()
        cell["connections"]["A"][0] = float(cell["connections"]["A"][0])
        for label, data in (("duplicate", '{"modules":{},' + valid.lstrip()[1:]),
                            ("float", json.dumps(changed))):
            path = output / f"{mode}-{label}.json"
            path.write_text(data, encoding="utf-8")
            if _check_slang_netlist(path):
                raise RuntimeError(f"accepted a {label} netlist mutation")
        command = [*probe["argv"][:-1], "read_slang --top frontend invalid.sv; "
                   "hierarchy -check -top frontend; check -assert"]
        log = output / f"invalid-{mode}.log"
        with log.open("xb") as stream:
            result = subprocess.run(command, cwd=output, env=env, timeout=15, check=False,
                                    stdout=stream, stderr=subprocess.STDOUT)
        if result.returncode != 1 or b"use of undeclared identifier 'missing_signal'" not in log.read_bytes():
            raise RuntimeError(f"{mode} did not reject the undeclared signal for the expected reason")
        receipt["rejected_designs"][mode] = {
            "argv": command, "exit_code": result.returncode, "log_sha256": sha256(log),
        }
    preferred = "plugin" if "plugin" in receipt["rejected_designs"] else "direct"
    if preferred not in receipt["rejected_designs"] or flags != (["-m", "slang"] if preferred == "plugin" else []):
        raise RuntimeError("selection must preserve the explicit plugin route where supported")
    receipt["invalid_source_sha256"] = sha256(invalid)
    (output / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"PASS Slang selected={preferred} rejected_designs={len(receipt['rejected_designs'])} "
          f"rejected_tools=2 evidence={output}")


if __name__ == "__main__":
    main()
