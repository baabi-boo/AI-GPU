#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Exact AXI-sidecar, shared guard, native RTL and simulated dual-PHY receipt.
set -euo pipefail

unset MAKEFLAGS

if [[ $# != 2 ]]; then
    echo "usage: $0 /path/to/pinned/verilator /path/to/evidence-parent" >&2
    exit 2
fi

tool=$(realpath -- "$1")
version=$(env -u VERILATOR_BIN "$tool" --version)
[[ "$version" == 'Verilator 5.050 '* ]] || { printf 'wrong tool: %s\n' "$version" >&2; exit 2; }
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)
parent=$(realpath -m -- "$2")
[[ "$parent/" != "$root/"* ]] || { echo 'evidence must not be inside the checkout' >&2; exit 2; }
mkdir -p -- "$parent"
parent=$(cd -- "$parent" && pwd -P)
[[ "$parent/" != "$root/"* ]] || { echo 'evidence resolves inside the checkout' >&2; exit 2; }
out=$(mktemp -d -- "$parent/axi-guarded.XXXXXX")
printf 'evidence: %s\n' "$out"
printf '%s\n' "$version" > "$out/toolchain.txt"

cd -- "$root"
top=tb_hbm3e_axi_guarded
rtl=(hw/rtl/hbm3e/VX_hbm3e_{scheduler,secded,controller,beat_guard,guarded_top,axi,axi_guarded}.sv)
bench=hw/dv/hbm_de/$top.sv
sha256sum "${rtl[@]}" "$bench" hw/dv/hbm_de/run_hbm_axi_guarded.sh > "$out/source.sha256"
files=()
for f in "${rtl[@]}" "$bench"; do files+=("$root/$f"); done

(
    cd -- "$out"
    common=(--timing --assert -DASSERTIONS --top-module "$top")
    timeout 120 env -u VERILATOR_BIN "$tool" --lint-only -Wall "${common[@]}" "${files[@]}" > lint.log 2>&1
    bridge=("$root/hw/rtl/hbm3e/VX_hbm3e_axi.sv" "$root/hw/rtl/hbm3e/VX_hbm3e_axi_guarded.sv")
    timeout 120 env -u VERILATOR_BIN "$tool" --lint-only -Wall --assert --top-module VX_hbm3e_axi_guarded \
        -GAXI_ADDR_BITS=12 -GGUARD_ADDR_BITS=6 "${bridge[@]}" > narrow_aperture.log 2>&1
    timeout 120 env -u VERILATOR_BIN "$tool" --lint-only -Wall --assert --top-module VX_hbm3e_axi_guarded \
        -GAXI_ADDR_BITS=18 -GGUARD_ADDR_BITS=15 -GDATA_BITS=64 -GGUARD_TAG_BITS=1 "${bridge[@]}" > narrow_data.log 2>&1
    timeout 180 env -u VERILATOR_BIN OBJCACHE='' "$tool" --binary -j 1 "${common[@]}" \
        --Mdir "$out/obj" "${files[@]}" -MAKEFLAGS 'OBJCACHE=' > build.log 2>&1
    ulimit -c 0
    timeout 60 "$out/obj/V$top" 2>&1 | tee sim.log
    python3 -B - <<'PY'
import hashlib
import json
from pathlib import Path
import re

expected = dict(checks=158, guard_writes=7, held_mask_cycles=9, b_responses=11, r_beats=7, corrected_writes=1)
canonical = 'PASS hbm3e_axi_guarded ' + ' '.join(f'{name}={value}' for name, value in expected.items())
marker = re.compile(r'^\s*(?:PASS|FAIL)\b|\b(?:CHECKS_(?:PASSED|FAILED)|SVA_FAILURES)\b', re.I)
diagnostic = re.compile(r'%(?:Warning|Error|Fatal)\b|^\s*ERROR\b|Assertion failed', re.I | re.M)

def parse(text):
    records = [line for line in text.splitlines() if marker.search(line)]
    if records != [canonical] or diagnostic.search(text):
        raise ValueError('missing, malformed, duplicate, or contradictory guarded AXI result')

controls = {
    'duplicate': canonical + '\n' + canonical,
    'wrong_tuple': canonical.replace('guard_writes=7', 'guard_writes=1'),
    'check_failure': canonical + '\nCHECKS_FAILED=1',
    'sva_failure': 'sva_failures=1\n' + canonical,
    'contradictory': canonical + '\nFAIL guarded_axi',
}
parse(canonical)
for label, report in controls.items():
    try:
        parse(report)
    except ValueError:
        continue
    raise SystemExit(f'counter guard accepted negative control: {label}')
try:
    parse(Path('sim.log').read_text(encoding='utf-8'))
except ValueError as exc:
    raise SystemExit(str(exc)) from exc
for name in ('lint.log', 'narrow_aperture.log', 'narrow_data.log', 'build.log'):
    if diagnostic.search(Path(name).read_text(encoding='utf-8')):
        raise SystemExit(f'{name} has a simulator diagnostic')
binary = hashlib.sha256(Path('obj/Vtb_hbm3e_axi_guarded').read_bytes()).hexdigest()
result = {'status': 'PASS', 'scope': 'simulated dual-channel PHY', **expected,
          'binary_sha256': binary, 'rejected_counter_controls': sorted(controls)}
Path('result.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
PY
)
sha256sum -c "$out/source.sha256" > "$out/source-check.log"
(cd -- "$out" && sha256sum toolchain.txt lint.log narrow_aperture.log narrow_data.log build.log sim.log \
    source.sha256 source-check.log result.json "obj/V$top" > verification.sha256)
