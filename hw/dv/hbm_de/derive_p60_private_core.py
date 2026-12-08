#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the private P60 verification core from one exact stock source."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

STOCK_PATH = Path("hw/rtl/core/VX_core.sv")
STOCK_COMMIT = "25434c841409037b8ee0a3d712d9043463f07f79"
STOCK_BLOB = "14696e0825cbd3d82e19804c5df46f23a50192c7"
STOCK_SHA256 = "7fb6d4b1752a8b20875691e146fd6351609b35f119b16f5c724d1ed5ceda103f"
MODULE = "VX_core_p60_private"
OUTPUT_NAME = f"{MODULE}.sv"
RECEIPT_NAME = "p60-core-wiring.json"
SCHEMA = "ai-gpu.wave16.p60-private-core-wiring.v1"

# These are the entire change. Keep the stock execute-facing array and all
# three of its producers across supported source branches untouched.
EDITS = (
    (
        "unique_module_name",
        b"module VX_core import VX_gpu_pkg::*, VX_tlb_pkg::*;\n",
        b"// P60 generated verification composition; not a stock default route.\n"
        b"module VX_core_p60_private import VX_gpu_pkg::*, VX_tlb_pkg::*;\n",
    ),
    (
        "dedicated_private_ports",
        b"    VX_mem_bus_if.slave     dxa_lmem_bus_if,\n",
        b"    VX_mem_bus_if.slave     dxa_lmem_bus_if,\n\n"
        b"    // P60 private point-to-point interposer, present only in this derived module.\n"
        b"    VX_warp_shared_if.master p60_wctl_if [`VX_CFG_NUM_SFU_BLOCKS],\n"
        b"    VX_warp_shared_if.slave  p60_shared_if [`VX_CFG_NUM_SFU_BLOCKS],\n"
        b"    VX_txbar_bus_if.slave    p60_txbar_if,\n"
        b"    output wire             p60_legacy_txbar_valid,\n"
        b"    output wire             p60_legacy_txbar_ready,\n"
        b"    output wire [BAR_ADDR_W-1:0] p60_legacy_txbar_addr,\n"
        b"    output wire             p60_legacy_txbar_done,\n",
    ),
    (
        "expose_stock_wctl_and_park_legacy_source",
        b"    VX_txbar_bus_if     dxa_txbar_bus_if();\n",
        b"    VX_txbar_bus_if     dxa_txbar_bus_if();\n\n"
        b"    if (`VX_CFG_XLEN != 64 || `VX_CFG_NUM_SFU_BLOCKS != 1\n"
        b"        || (`VX_CFG_NUM_CORES * `VX_CFG_NUM_CLUSTERS) != 1) begin : g_p60_bad_geometry\n"
        b"        initial $fatal(1, \"P60 requires one private RV64 core and one stock shared requester\");\n"
        b"    end\n"
        b"    for (genvar p60_idx = 0; p60_idx < `VX_CFG_NUM_SFU_BLOCKS; ++p60_idx) begin : g_p60_wctl\n"
        b"        assign p60_wctl_if[p60_idx].req_valid = warp_shared_if[p60_idx].req_valid;\n"
        b"        assign p60_wctl_if[p60_idx].req_data = warp_shared_if[p60_idx].req_data;\n"
        b"        assign warp_shared_if[p60_idx].req_ready = p60_wctl_if[p60_idx].req_ready;\n"
        b"        assign warp_shared_if[p60_idx].rsp_valid = p60_wctl_if[p60_idx].rsp_valid;\n"
        b"        assign warp_shared_if[p60_idx].rsp_phase = p60_wctl_if[p60_idx].rsp_phase;\n"
        b"    end\n\n"
        b"    // This dedicated experiment issues no legacy DXA traffic. Keep the\n"
        b"    // actual stock source attached and unconsumed, so the checker sees\n"
        b"    // a genuine unexpected offer rather than an artificially idle mux.\n"
        b"    assign dxa_txbar_bus_if.ready = 1'b0;\n"
        b"    assign p60_legacy_txbar_valid = dxa_txbar_bus_if.valid;\n"
        b"    assign p60_legacy_txbar_ready = dxa_txbar_bus_if.ready;\n"
        b"    assign p60_legacy_txbar_addr = dxa_txbar_bus_if.data.addr;\n"
        b"    assign p60_legacy_txbar_done = dxa_txbar_bus_if.data.is_done;\n",
    ),
    (
        "issue_shared_requests_through_p59",
        b"        .warp_shared_if (warp_shared_if),\n",
        b"        .warp_shared_if (p60_shared_if),\n",
    ),
    (
        "scheduler_uses_only_accepted_private_txbar",
        b"        .txbar_bus_if   (dxa_txbar_bus_if),\n",
        b"        .txbar_bus_if   (p60_txbar_if),\n",
    ),
)


def git_blob(data: bytes) -> str:
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data, usedforsecurity=False).hexdigest()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def replace_exact_once(data: bytes, anchor: bytes, replacement: bytes, label: str) -> bytes:
    if data.count(anchor) != 1:
        raise ValueError(f"not exactly one byte anchor for {label}")
    return data.replace(anchor, replacement, 1)


def derive(data: bytes) -> tuple[bytes, dict[str, object]]:
    if sha256(data) != STOCK_SHA256 or git_blob(data) != STOCK_BLOB:
        raise ValueError("not the exact reviewed stock VX_core source")
    generated = data
    for label, before, after in EDITS:
        generated = replace_exact_once(generated, before, after, label)

    inverse = generated
    for label, before, after in reversed(EDITS):
        inverse = replace_exact_once(inverse, after, before, "reverse " + label)
    if inverse != data:
        raise ValueError("inverse does not reconstruct the exact stock source")
    manifest = {
        "schema": SCHEMA,
        "scope": "verification-only; no main or default routing change",
        "source": {
            "baseline_commit": STOCK_COMMIT,
            "path": STOCK_PATH.as_posix(),
            "git_blob": STOCK_BLOB,
            "sha256": STOCK_SHA256,
            "bytes": len(data),
        },
        "generated": {
            "path": OUTPUT_NAME,
            "module": MODULE,
            "git_blob": git_blob(generated),
            "sha256": sha256(generated),
            "bytes": len(generated),
        },
        "changed_sites": [label for label, _, _ in EDITS],
        "inverse_byte_identical": True,
    }
    return generated, manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help="fresh checkout's stock VX_core.sv")
    parser.add_argument("--out-dir", required=True, type=Path, help="new, out-of-tree directory")
    args = parser.parse_args()
    try:
        source = args.source.resolve(strict=True)
        out = args.out_dir.resolve()
        if Path(*source.parts[-len(STOCK_PATH.parts):]) != STOCK_PATH:
            raise ValueError("source is not at canonical stock path")
        checkout = source.parents[len(STOCK_PATH.parts) - 1]
        if out == checkout or checkout in out.parents:
            raise ValueError("output must be outside the stock checkout")
        generated, receipt = derive(source.read_bytes())
        out.mkdir()
        with (out / OUTPUT_NAME).open("xb") as f:
            f.write(generated)
        with (out / RECEIPT_NAME).open("xb") as f:
            f.write((json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"P60 source projection: {exc}\n")
    print(f"{OUTPUT_NAME}: {receipt['generated']['sha256']}")


if __name__ == "__main__":
    main()
