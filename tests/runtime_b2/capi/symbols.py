# SPDX-License-Identifier: Apache-2.0
"""Match the public C declarations, versioned DSO and actual C client imports."""

import re
import subprocess
import sys
from pathlib import Path


def symbols(path, mode):
    output = subprocess.check_output(["nm", "-D", mode, path], text=True)
    return {line.split()[-1] for line in output.splitlines() if line.strip()}


def expect(actual, wanted, description):
    if actual != wanted:
        missing = ", ".join(sorted(wanted - actual))
        extra = ", ".join(sorted(actual - wanted))
        raise SystemExit(f"{description} mismatch: missing [{missing}], unexpected [{extra}]")


def main(public, library, *programs, native=False):
    headers = ["aigpu.h", "aigpu/graph.h", "aigpu/profile.h", "aigpu/memory.h", "aigpu/tensor.h",
               "aigpu/codec.h", "aigpu/partition.h"]
    if native:
        headers.extend(["aigpu/native.h", "aigpu/native_kernel.h", "aigpu/native_pool.h"])
    names = set()
    pattern = re.compile(r"^(?:aigpuResult|uint32_t|const char\*)\s+(aigpu[A-Z]\w+)\(", re.M)
    for header in headers:
        found = pattern.findall((Path(public) / header).read_text())
        if not found or len(found) != len(set(found)) or names.intersection(found):
            raise SystemExit(f"Missing or duplicate declarations in {header}")
        names.update(found)

    version = "AIGPU_1.0"
    exported = symbols(library, "--defined-only")
    expect(exported, {version} | {f"{name}@@{version}" for name in names}, "exports")
    used = set()
    for program in programs:
        used.update(symbol for symbol in symbols(program, "-u") if symbol.startswith("aigpu"))
    expect(used, {f"{name}@{version}" for name in names}, "C client references")
    print(f"runtime_b2 C ABI: {len(names)} public symbols, {len(programs)} clients: PASS")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--native"]:
        main(*sys.argv[2:], native=True)
    else:
        main(*sys.argv[1:])
