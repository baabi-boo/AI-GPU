#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Compose the common guard, native RTL controller and simulated dual PHY.
set -euo pipefail

if [[ $# != 2 ]]; then
    echo "usage: $0 /path/to/pinned/verilator /path/to/evidence-parent" >&2
    exit 2
fi

verilator=$(realpath -- "$1")
version=$(env -u VERILATOR_BIN "$verilator" --version)
[[ "$version" == "Verilator 5.050 "* ]] || { printf 'wrong tool: %s\n' "$version" >&2; exit 2; }
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)
parent=$(realpath -m -- "$2")
[[ "$parent/" != "$root/"* ]] || { echo "evidence parent belongs outside checkout" >&2; exit 2; }
mkdir -p -- "$parent"
parent=$(cd -- "$parent" && pwd -P)
[[ "$parent/" != "$root/"* ]] || { echo "evidence parent resolves inside checkout" >&2; exit 2; }
out=$(mktemp -d "$parent/guarded-top.XXXXXX")
printf 'evidence: %s\n' "$out"
printf '%s\n' "$version" > "$out/toolchain.txt"

cd "$root"
top=VX_hbm3e_guarded_top
rtl=(hw/rtl/hbm3e/VX_hbm3e_{scheduler,secded,controller,beat_guard,guarded_top}.sv)
bench=hw/dv/hbm_de/tb_hbm3e_guarded_top.cpp
sha256sum "${rtl[@]}" "$bench" hw/dv/hbm_de/run_hbm_guarded_top.sh > "$out/source.sha256"
sources=()
for f in "${rtl[@]}"; do sources+=("$root/$f"); done

(
    cd "$out"
    timeout 120 env -u VERILATOR_BIN "$verilator" --lint-only -Wall --assert \
        --top-module "$top" "${sources[@]}" > lint.log 2>&1
    timeout 180 env -u VERILATOR_BIN OBJCACHE="" "$verilator" --cc --exe --build --assert -j 1 \
        --top-module "$top" --Mdir "$out/obj" "${sources[@]}" "$root/$bench" -MAKEFLAGS 'OBJCACHE=' \
        > build.log 2>&1
    timeout 60 "$out/obj/V$top" 2>&1 | tee sim.log
    python3 -B - <<'PY'
import json
from pathlib import Path
import re

lines = Path("sim.log").read_text(encoding="utf-8").splitlines()
records = [line for line in lines if re.match(r"\s*(?:PASS|FAIL)\b", line)]
keys = ("checks", "terminal_responses", "phy_returns_ch0", "phy_returns_ch1", "corrected_scrubs")
format_ = r"PASS hbm3e_guarded_top " + " ".join(key + r"=([0-9]+)" for key in keys)
record = re.fullmatch(format_, records[0]) if len(records) == 1 else None
if not record or min(map(int, record.groups())) == 0 or any(
    re.match(r"\s*(?:ERROR|%Error|%Fatal|Assertion failed)\b", line) for line in lines
):
    raise SystemExit("missing, malformed, duplicate or contradictory guarded top result")
Path("result.json").write_text(json.dumps(dict(zip(keys, map(int, record.groups()))), indent=2) + "\n")
PY
    sha256sum lint.log build.log sim.log toolchain.txt result.json > verification.sha256
)
sha256sum -c "$out/source.sha256"
