# SPDX-License-Identifier: Apache-2.0
"""Positive and negative capability tests with a real Yosys executable."""

import argparse
import json
import os
from pathlib import Path
import sys

from run_w16_a import ROOT, RUN_LOGGED, _check_slang_netlist, executable, select_slang, sha256


def corrupt_netlists(valid):
    yield "duplicate", '{"modules":{},' + valid.lstrip()[1:]
    for label in ("float", "direction", "width", "negative-index"):
        module = json.loads(valid)["modules"]["frontend"]
        cell, = module["cells"].values()
        if label == "float":
            cell["connections"]["A"][0] = float(cell["connections"]["A"][0])
        elif label == "direction":
            cell["port_directions"]["Y"] = "input"
        elif label == "width":
            cell["parameters"]["A_WIDTH"] = format(2, "032b")
        else:
            module["ports"]["y"]["bits"] = cell["connections"]["Y"] = [-3]
        yield label, json.dumps({"modules": {"frontend": module}})


def check_broken_probes(output, env, valid):
    """A failed first route cannot seed a success or leave a detached worker."""
    rejected = {}
    for label, expected, script in (
        ("preload", "direct probe output already present",
         "import pathlib, sys\n"
         "if '-m' in sys.argv:\n"
         "    pathlib.Path('direct.json').write_bytes(pathlib.Path('../valid.json').read_bytes())\n"
         "    sys.exit(1)\n"
         "print('Found and reported 0 problems.\\nEnd of script.')\n"),
        ("timeout", "plugin probe timed out",
         "import os, pathlib, time\n"
         "if not os.fork():\n"
         "    os.setsid()\n"
         "    pathlib.Path('worker').write_text(str(os.getpid()))\n"
         "    time.sleep(10)\n"
         "    os._exit(0)\n"
         "os.wait()\n"),
    ):
        folder = output / label
        folder.mkdir()
        (folder / "valid.json").write_text(valid, encoding="utf-8")
        tool = folder / "launcher"
        tool.write_text("#!" + sys.executable + "\n" + script, encoding="utf-8")
        tool.chmod(0o700)
        evidence = {}
        try:
            select_slang(str(tool), folder, env, evidence, 1)
        except RuntimeError as error:
            if expected not in str(error) or evidence["slang"]["selected"] is not None:
                raise
        else:
            raise RuntimeError(f"accepted {label} probe")
        if label == "timeout":
            pid = int((folder / "slang-probe/worker").read_text())
            if Path(f"/proc/{pid}").exists() or "direct" in evidence["slang"]["attempts"]:
                raise RuntimeError("probe timeout leaked a worker or retried the tool")
        rejected[label] = evidence["slang"]
    return rejected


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
        for label, data in corrupt_netlists(valid):
            path = output / f"{mode}-{label}.json"
            path.write_text(data, encoding="utf-8")
            if _check_slang_netlist(path):
                raise RuntimeError(f"accepted a {label} netlist mutation")
        command = [*probe["argv"][:-1], "read_slang --top frontend invalid.sv; "
                   "hierarchy -check -top frontend; check -assert"]
        log = output / f"invalid-{mode}.log"
        code, failure = RUN_LOGGED(command, cwd=output, env=env, output=log, timeout=15)
        if failure or code != 1 or b"use of undeclared identifier 'missing_signal'" not in log.read_bytes():
            raise RuntimeError(f"{mode} did not reject the undeclared signal for the expected reason")
        receipt["rejected_designs"][mode] = {
            "argv": command, "exit_code": code, "log_sha256": sha256(log),
        }
    preferred = "plugin" if "plugin" in receipt["rejected_designs"] else "direct"
    if preferred not in receipt["rejected_designs"] or flags != (["-m", "slang"] if preferred == "plugin" else []):
        raise RuntimeError("selection must preserve the explicit plugin route where supported")
    receipt["broken_probes"] = check_broken_probes(output, env, valid)
    receipt["invalid_source_sha256"] = sha256(invalid)
    (output / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"PASS Slang selected={preferred} rejected_designs={len(receipt['rejected_designs'])} "
          f"rejected_tools=2 evidence={output}")


if __name__ == "__main__":
    main()
