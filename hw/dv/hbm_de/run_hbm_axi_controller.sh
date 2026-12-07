#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Two-channel AXI-to-native HBM RTL composition with a simulated PHY.
set -euo pipefail

if [[ $# != 2 ]]; then
    echo "usage: $0 /path/to/pinned/verilator /path/to/evidence-parent" >&2
    exit 2
fi

tool=$(realpath "$1")
if [[ ! -x "$tool" ]]; then
    echo "not an executable Verilator: $tool" >&2
    exit 2
fi
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)
parent=$(realpath -m -- "$2")
case "$parent/" in
    "$root/"*) echo "evidence parent must be outside the source checkout" >&2; exit 2 ;;
esac
mkdir -p -- "$parent"
parent=$(cd -- "$parent" && pwd -P)
case "$parent/" in
    "$root/"*) echo "evidence parent resolves inside the source checkout" >&2; exit 2 ;;
esac
out=$(mktemp -d "$parent/axi-controller.XXXXXX")
printf 'evidence: %s\n' "$out"
version=$(env -u VERILATOR_BIN "$tool" --version)
printf '%s\n' "$version" > "$out/toolchain.txt"
if [[ "$version" != "Verilator 5.050 "* ]]; then
    echo "expected pinned Verilator 5.050, got $version" >&2
    exit 2
fi

cd "$root"
top=tb_hbm3e_axi_controller_top
rtl=(
    hw/rtl/hbm3e/VX_hbm3e_scheduler.sv
    hw/rtl/hbm3e/VX_hbm3e_secded.sv
    hw/rtl/hbm3e/VX_hbm3e_controller.sv
    hw/rtl/hbm3e/VX_hbm3e_axi.sv
    hw/dv/hbm_de/tb_hbm3e_axi_controller_top.sv
)
bench=hw/dv/hbm_de/tb_hbm3e_axi_controller.cpp
sha256sum "${rtl[@]}" "$bench" hw/dv/hbm_de/run_hbm_axi_controller.sh > "$out/source.sha256"
files=()
for f in "${rtl[@]}" "$bench"; do files+=("$root/$f"); done

(
    cd "$out"
    timeout 120 env -u VERILATOR_BIN "$tool" --lint-only -Wall --assert \
        --top-module "$top" "${files[@]:0:${#rtl[@]}}" > lint.log 2>&1
    timeout 180 env -u VERILATOR_BIN OBJCACHE="" "$tool" --cc --exe --build --assert -j 1 \
        --top-module "$top" --Mdir "$out/obj" "${files[@]}" -MAKEFLAGS 'OBJCACHE=' \
        > build.log 2>&1
    timeout 60 "$out/obj/V$top" 2>&1 | tee sim.log
    python3 -B - <<'PY'
import json
from pathlib import Path
import re

lines = Path("sim.log").read_text(encoding="utf-8").splitlines()
record = [line for line in lines if re.match(r"\s*(?:PASS|FAIL)\b", line)]
fields = ("checks", "r_beats", "b_responses", "phy_returns_ch0", "phy_returns_ch1", "corrected")
pattern = r"^PASS hbm3e_axi_controller " + " ".join(f"{field}=([0-9]+)" for field in fields) + "$"
match = re.fullmatch(pattern, record[0]) if len(record) == 1 else None
if not match or min(map(int, match.groups())) == 0 or any(
    re.match(r"\s*(?:ERROR|%Error|%Fatal|Assertion failed)\b", line) for line in lines
):
    raise SystemExit("missing, malformed, duplicate, or contradictory composition result")
Path("result.json").write_text(json.dumps(dict(zip(fields, map(int, match.groups()))), indent=2) + "\n")
PY
    sha256sum lint.log build.log sim.log toolchain.txt result.json > verification.sha256
)
sha256sum -c "$out/source.sha256"
