#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
if (($# != 3)); then
    echo "usage: $0 VERILATOR CONFIGURED_HW BUILD_DIR" >&2
    exit 2
fi
v=$(realpath "$(command -v "$1")")
cfg=$(realpath "$2")
mkdir -p -- "$3"
out=$(mktemp -d -- "$(realpath "$3")/run.XXXXXX")
dv=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
root=$(cd -- "$dv/../../.." && pwd -P)
rtl="$root/hw/rtl"; hbm="$rtl/hbm3e"; media="$root/sim/common/dxa_guarded"
stock="$hbm/VX_hbm3e_guarded_boot_provisioner.sv"
new="$hbm/VX_hbm3e_guarded_boot_rearm.sv"
unit=tb_hbm3e_guarded_boot_rearm
native=${unit}_native
test -s "$cfg/VX_config.vh"
test -s "$cfg/VX_types.vh"
"$v" --version >"$out/version.log"
grep -q '^Verilator 5\.050 ' "$out/version.log"
export OBJCACHE=
if ! "$v" --timing --binary -j 1 --assert -DASSERTIONS --top-module "$unit" \
    --Mdir "$out/unit" "$stock" "$new" "$dv/$unit.sv" >"$out/unit-build.log" 2>&1; then
    cat "$out/unit-build.log" >&2
    exit 1
fi
"$out/unit/V$unit" >"$out/unit.log" 2>&1
grep -Fx 'P229_GUARDED_BOOT_REARM_PASS checks=260 cases=3 guard_requests=25' "$out/unit.log"
if ! "$v" --cc --exe --build -j 1 --assert -DASSERTIONS -DSIMULATION \
    -DVX_CFG_XLEN=64 -DVX_CFG_XLEN_64 --top-module "$native" --Mdir "$out/native" \
    -I"$cfg" -I"$rtl" -I"$rtl/libs" -I"$rtl/interfaces" -I"$rtl/mem" -I"$rtl/vm" -I"$rtl/cache" \
    -I"$rtl/fpu" -I"$rtl/core" -I"$rtl/dxa" -I"$rtl/dxa/v2" \
    -CFLAGS "-std=c++17 -I$media" \
    "$rtl/VX_gpu_pkg.sv" "$hbm/VX_hbm3e_scheduler.sv" "$hbm/VX_hbm3e_secded.sv" \
    "$hbm/VX_hbm3e_controller.sv" "$hbm/VX_hbm3e_beat_guard.sv" "$hbm/VX_hbm3e_guarded_top.sv" \
    "$stock" "$new" "$dv/$native.sv" "$dv/$native.cpp" "$media/dxa_hbm_phy_media.cpp" \
    >"$out/native-build.log" 2>&1; then
    cat "$out/native-build.log" >&2
    exit 1
fi
"$out/native/V$native" >"$out/native.log" 2>&1
grep -Fx 'P229_GUARDED_BOOT_REARM_NATIVE_PASS checks=854 cycles=326 image_mounts=2 guard_pay=12 native_pay=12 phy_pay=12' "$out/native.log"
if grep -Eiq '(^[%]|(^|[[:space:]])(warning|error|fatal):)' "$out/unit-build.log" "$out/native-build.log"; then
    echo "unexpected compiler diagnostics; see $out" >&2
    exit 1
fi
(
    cd "$out"
    sha256sum version.log unit-build.log unit.log native-build.log native.log \
        "unit/V$unit" "native/V$native" unit/*__verFiles.dat native/*__verFiles.dat > checksums.sha256
    sha256sum --status -c checksums.sha256
)
printf 'P229 boot rearm evidence: %s\n' "$out"
