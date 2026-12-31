# SPDX-License-Identifier: Apache-2.0
"""Isolated entry for the repository's shared compiler record validator."""

from __future__ import annotations

import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[3]
CHECKS = ROOT / "ci/project"
VALIDATOR_FILES = (
    "compiler_records.py",
    "baseline_packet_contract.py",
    "baseline_matrix.py",
    "baseline_packet_io.py",
)
PROFILE_FILE = ROOT / "profiles/aigpu-b2-tile.json"


def required_definitions() -> dict[str, str]:
    profile = json.loads(PROFILE_FILE.read_bytes())
    if profile["name"] != "aigpu-b2-tile" or profile["xlen"] != 64:
        raise ValueError("expected the RV64 compute tile profile")
    expected = {
        "VX_PROFILE": profile["name"],
        "VX_CFG_XLEN": "64",
        "VX_CFG_XLEN_64": "1",
        "VX_CFG_TCU_TYPE_TFR": "1",
        "VX_CFG_FPU_TYPE_STD": "1",
        "WGMMA_RS": "1",
    }
    for name, value in {**profile["core"], **profile["chip"]}.items():
        if type(value) is bool:
            if not value:
                if not name.endswith("_ENABLE"):
                    raise ValueError(f"unknown boolean profile selector {name}")
                name = name.removesuffix("_ENABLE") + "_DISABLE"
            value = 1
        expected[name] = str(value)
    return expected


def _validate(data: dict):
    # Run in an isolated interpreter so these project modules cannot collide
    # with a similarly named module from the application importing aigpu_cc.
    sys.path.insert(0, str(CHECKS))
    from baseline_packet_contract import _stamp_defines
    from compiler_records import validate_records

    expected = required_definitions()
    configs = [f"-D{name}={value}" for name, value in sorted(expected.items())]
    for key in ("runtime", "model"):
        validate_records(data[key], data["application"], data["runtime_root"], configs)
    kernel, host, _ = (line for line in data["application"].split("\n") if line.strip())

    def configuration(raw: str, name: str) -> dict[str, str]:
        flags = _stamp_defines(raw, name)
        if "WGMMA_SS" in flags or "DEBUG_LEVEL" in flags:
            raise ValueError(f"{name} selects an unsupported simulator mode")
        for option in flags:
            if option.endswith("_DISABLE") and option[:-8] + "_ENABLE" in flags:
                raise ValueError(f"{name} both enables and disables {option[:-8]}")
        return {k: v for k, v in flags.items() if k.startswith(("VX_", "WGMMA_"))}

    runtime = configuration(data["runtime"], "simx runtime")
    for label, flags in (("device", kernel), ("host", host)):
        if configuration(flags, label) != runtime:
            raise ValueError(f"{label} configuration differs from the runtime")
    model = configuration(data["model"], "simx model")
    # The model stamp contains direct profile options. The three compilation
    # records above also contain the generated, fully resolved defaults.
    if any(runtime.get(k) != v for k, v in model.items()):
        raise ValueError("model configuration differs from the runtime")
    return runtime


def main() -> int:
    try:
        data = json.load(sys.stdin)
        resolved = _validate(data)
    except (KeyError, OSError, TypeError, ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    json.dump(resolved, sys.stdout, sort_keys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
