#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Compile the bridge encoder and the collective leaf only. No generated
# configuration, golden model, internal hierarchy, or full dual-die build needed.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=${1:-"$(cd "$here/../../../.." && pwd)"}
rtl="$repo/hw/rtl"
if [[ -n "${BUILD_DIR:-}" ]]; then
    mkdir -p "$BUILD_DIR"
    obj=$(cd "$BUILD_DIR" && pwd)
else
    obj=$(mktemp -d)
    trap 'rm -rf "$obj"' EXIT
fi
"${VERILATOR:-verilator}" --binary --timing --assert -DSIMULATION -DASSERTIONS \
    -j 1 -I"$rtl" --top-module tb_collective_classifier --Mdir "$obj" \
    "$rtl/noc/VX_noc_pkg.sv" "$rtl/coherence/VX_l2_moesi_pkg.sv" \
    "$rtl/ucie/VX_ucie_pkg.sv" "$rtl/ucie/VX_p2_coh_bridge_pkg.sv" \
    "$rtl/noc/fabric/VX_noc_coh_bridge.sv" \
    "$rtl/noc/qos_coll/VX_noc_coll_tree_engine.sv" "$here/tb_collective_classifier.sv"
"$obj/Vtb_collective_classifier"
