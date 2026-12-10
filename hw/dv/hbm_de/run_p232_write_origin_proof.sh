#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
if (($# != 5)); then
    printf 'usage: %s VERILATOR IVERILOG VVP CONFIGURED_HW BUILD_DIR\n' "$0" >&2
    exit 2
fi
v=$(realpath "$(command -v "$1")")
iverilog=$(realpath "$(command -v "$2")")
vvp=$(realpath "$(command -v "$3")")
cfg=$(realpath "$4")
dv=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
root=$(cd -- "$dv/../../.." && pwd -P)
rtl="$root/hw/rtl"
bank="$rtl/tmem/banks"
mkdir -p -- "$5"
out=$(mktemp -d -- "$(realpath "$5")/run.XXXXXX")
test -s "$cfg/VX_config.vh"
test -s "$cfg/VX_types.vh"
"$v" --version >"$out/verilator-version.log"
grep -Fq 'Verilator 5.050 ' "$out/verilator-version.log"
export OBJCACHE=
leaf="$bank/VX_tmem_full_write_origin_reduce.sv"
serializer="$bank/VX_tmem_write_origin_serializer.sv"
companion="$bank/VX_tmem_full_write_origin.sv"
base=(--timing --binary -j 1 --assert -DASSERTIONS -DSIMULATION -Wall
      -I"$cfg" -I"$rtl" -I"$rtl/libs" "$root/hw/unittest/verilator.vlt.in")
run() {
    local top=$1
    shift
    local work="$out/$top"
    mkdir "$work"
    local expect=$1
    shift
    printf '%s\n' "$@" "$dv/$top.sv" >"$work/ordered-rtl.list"
    if ! "$v" "${base[@]}" --top-module "$top" --Mdir "$work/obj" "$@" "$dv/$top.sv" >"$work/build.log" 2>&1; then
        cat "$work/build.log" >&2
        return 1
    fi
    "$work/obj/V$top" >"$work/run.log" 2>&1
    grep -Fx "$expect" "$work/run.log"
    if grep -Eiq '^%|[[:space:]](warning|error|fatal):' "$work/build.log"; then
        printf 'Unexpected build diagnostics: %s\n' "$work" >&2
        return 1
    fi
    python3 -I -S -B - "$work" "$root" "$cfg" <<'PYTHON'
from hashlib import file_digest
from pathlib import Path
from shlex import split
import sys

work,root,config=map(Path,sys.argv[1:])
dat,=work.glob("obj/*__verFiles.dat")
opened=[Path(split(s)[-1]).resolve(strict=True)
        for s in dat.read_text().splitlines() if s.startswith("S ")]
roles=[Path(s).resolve(strict=True) for s in (work/"ordered-rtl.list").read_text().splitlines()]
assert len(set(opened))==len(opened) and len(set(roles))==len(roles)
assert {p for p in opened if p.suffix==".sv" and p.is_relative_to(root)}==set(roles)
assert root/"hw/unittest/verilator.vlt.in" in opened
assert all(p.parent==config for p in opened if p.name in ("VX_config.vh","VX_types.vh"))
with (work/"actual-opens.sha256").open("w") as dst:
    for path in opened:
        with path.open("rb") as src:
            print(file_digest(src,"sha256").hexdigest(),path,file=dst)
PYTHON
    (
        cd "$work"
        sha256sum build.log run.log ordered-rtl.list actual-opens.sha256 \
            "obj/V$top" obj/*__verFiles.dat >checksums.sha256
        sha256sum --status -c checksums.sha256
    )
}
package="$rtl/tmem/VX_tmem_pkg.sv"
run tb_tmem_full_write_origin_reduce 'P232_FULL_WRITE_ORIGIN_REDUCE_PASS checks=8' "$leaf"
run tb_tmem_full_write_origin_crossbar 'P232_FULL_WRITE_ORIGIN_XBAR_PASS checks=9' \
    "$package" "$bank/VX_tmem_wr_xbar.sv" "$leaf"
run tb_tmem_write_origin_serializer 'P232_WRITE_ORIGIN_SERIALIZER_PASS checks=8' \
    "$package" "$bank/VX_tmem_bank_conflict.sv" "$serializer"
run tb_tmem_full_write_origin_native 'P232_FULL_WRITE_ORIGIN_NATIVE_PASS checks=9' \
    "$package" "$rtl/libs/VX_dp_ram.sv" "$bank/VX_tmem_ecc_enc.sv" "$bank/VX_tmem_ecc_dec.sv" \
    "$bank/VX_tmem_sram_bank.sv" "$bank/VX_tmem_bank_conflict.sv" "$bank/VX_tmem_wr_xbar.sv" \
    "$serializer" "$leaf" "$companion"
"$iverilog" -g2012 -DP232_FOUR_STATE -s tb_tmem_full_write_origin_reduce -o "$out/origin-four-state.vvp" \
    "$leaf" "$dv/tb_tmem_full_write_origin_reduce.sv" >"$out/four-state-build.log" 2>&1
"$vvp" "$out/origin-four-state.vvp" >"$out/four-state.log" 2>&1
grep -Fx 'P232_FULL_WRITE_ORIGIN_REDUCE_PASS checks=11' "$out/four-state.log"
(
    cd "$out"
    sha256sum "$leaf" "$dv/tb_tmem_full_write_origin_reduce.sv" \
        origin-four-state.vvp four-state.log four-state-build.log >four-state-custody.sha256
    sha256sum --status -c four-state-custody.sha256
)
# The real stock serializer can take a known lane with uncertain peer
# control. Check the attribution companion against that same stock logic
# in a four-state simulator, not only its two-state happy path.
bench="$dv/tb_tmem_write_origin_serializer.sv"
stock="$bank/VX_tmem_bank_conflict.sv"
"$iverilog" -g2012 -DP232_SERIALIZER_FOUR_STATE -s tb_tmem_write_origin_serializer \
    -I"$cfg" -I"$rtl" -I"$rtl/libs" -o "$out/serializer-four-state.vvp" \
    "$package" "$stock" "$serializer" "$bench" >"$out/serializer-four-state-build.log" 2>&1
"$vvp" "$out/serializer-four-state.vvp" >"$out/serializer-four-state.log" 2>&1
grep -Fx 'P232_WRITE_ORIGIN_SERIALIZER_FOUR_STATE_PASS checks=20' "$out/serializer-four-state.log"
(
    cd "$out"
    sha256sum "$package" "$stock" "$serializer" "$bench" \
        serializer-four-state.vvp serializer-four-state.log serializer-four-state-build.log \
        >serializer-four-state-custody.sha256
    sha256sum --status -c serializer-four-state-custody.sha256
)
printf 'P232 full-write origin evidence: %s\n' "$out"
