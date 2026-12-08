#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project passive P124 pins from exact P123 R4; no stimulus or drive through hierarchy."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

OLD = "VX_dxa_stock_failed_source_audit_revoke"
NEW = "VX_dxa_stock_failed_source_window_maintenance"
OLD_BOARD = "tb_" + OLD.removeprefix("VX_") + "_top"
NEW_BOARD = "tb_" + NEW.removeprefix("VX_") + "_top"
SHA = "000fbd47a633ffcdecdf968bcc4e4a7350f85c4ab6db2bc2255c0095bbe58b7f"

# Exact P124 production top public declarations; refresh only on ABI change.
PUBLIC = """    input wire p124_cmd_valid,
    output wire p124_cmd_ready,
    input wire [31:0] p124_cmd_tag,
    input wire p124_cmd_slot,
    input wire [31:0] p124_cmd_source_epoch,
    input wire [31:0] p124_cmd_group_epoch,
    input wire [31:0] p124_cmd_source_base,
    input wire [31:0] p124_cmd_source_end,
    output wire p124_result_valid,
    input wire p124_result_ready,
    output wire [31:0] p124_result_tag,
    output wire p124_result_slot,
    output wire [31:0] p124_result_source_epoch,
    output wire [31:0] p124_result_group_epoch,
    output wire [31:0] p124_result_source_base,
    output wire [31:0] p124_result_source_end,
    output wire [2:0] p124_result_status,
    output wire [1:0] p124_result_write_issued_mask,
    output wire [1:0] p124_result_write_paid_mask,
    output wire [1:0] p124_result_write_confirmed_mask,
    output wire [1:0] p124_result_read_issued_mask,
    output wire [1:0] p124_result_read_paid_mask,
    output wire [1:0] p124_result_verified_mask,
    output wire p124_busy,
    output wire p124_parked,
    output wire p124_fault,
    output wire p124_issue_safe,
    output wire p124_execution_safe,
"""
PUBLIC_PIN = re.compile(
    r"^    (?:input|output) wire (?:\[[0-9]+:0\](?:\[[0-9]+:0\])* )?(p124_[a-z][a-z0-9_]*),$",
    re.MULTILINE,
)
BRIDGE8 = """    output wire [7:0] bridge_req_valid, bridge_req_fire, bridge_rsp_valid, bridge_rsp_fire,
    output wire [1:0] bridge_req_op [8], bridge_rsp_op [8],
    output wire [25:0] bridge_req_beat [8],
    output wire [7:0] bridge_req_tag [8], bridge_rsp_tag [8],
    output wire [511:0] bridge_req_data [8], bridge_rsp_data [8],
    output wire [63:0] bridge_req_strobe [8],
    output wire [7:0] bridge_rsp_error, bridge_rsp_corrected,
"""
BRIDGE9 = """    output wire [8:0] bridge_req_valid, bridge_req_ready, bridge_req_fire,
    output wire [8:0] bridge_rsp_valid, bridge_rsp_ready, bridge_rsp_fire,
    output wire [1:0] bridge_req_op [9], bridge_rsp_op [9],
    output wire [25:0] bridge_req_beat [9],
    output wire [7:0] bridge_req_tag [9], bridge_rsp_tag [9],
    output wire [511:0] bridge_req_data [9], bridge_rsp_data [9],
    output wire [63:0] bridge_req_strobe [9],
    output wire [8:0] bridge_rsp_error, bridge_rsp_corrected,
"""
LANES12 = """    output wire [11:0] lane_guard_valid [4], lane_guard_ready [4], lane_guard_fire [4],
    output wire [1:0] lane_guard_op [4][12],
    output wire [23:0] lane_guard_beat [4][12],
    output wire [7:0] lane_guard_tag [4][12],
"""
LANES13 = """    output wire [12:0] lane_guard_valid [4], lane_guard_ready [4], lane_guard_fire [4],
    output wire [1:0] lane_guard_op [4][13],
    output wire [23:0] lane_guard_beat [4][13],
    output wire [7:0] lane_guard_tag [4][13],
    output wire [511:0] lane_c8_req_data [4],
    output wire [63:0] lane_c8_req_strobe [4],
    output wire [3:0] lane_c8_rsp_valid, lane_c8_rsp_ready, lane_c8_rsp_fire, lane_c8_rsp_corrected, lane_c8_rsp_error,
    output wire [1:0] lane_c8_rsp_op [4],
    output wire [7:0] lane_c8_rsp_tag [4],
    output wire [511:0] lane_c8_rsp_data [4],
    output wire [3:0] lane_native_req_c8_owner,
"""
BANK = "u_dut.u_memory.u_patrol_service.u_banked"
GUARD = BANK + ".g_lane[l].u_guard"
NATIVE = f"        assign lane_native_req_valid[l] = {BANK}.g_lane[l].native_req_valid;\n"
C8 = f"""        assign lane_c8_req_data[l] = {BANK}.lane_req_data[l][8];
        assign lane_c8_req_strobe[l] = {BANK}.lane_req_strobe[l][8];
        assign lane_c8_rsp_valid[l] = {BANK}.lane_rsp_valid[l][8];
        assign lane_c8_rsp_ready[l] = {BANK}.lane_rsp_ready[l][8];
        assign lane_c8_rsp_fire[l] = lane_c8_rsp_valid[l] && lane_c8_rsp_ready[l];
        assign lane_c8_rsp_op[l] = {BANK}.lane_rsp_op[l][8];
        assign lane_c8_rsp_tag[l] = {BANK}.lane_rsp_tag[l][8];
        assign lane_c8_rsp_data[l] = {BANK}.lane_rsp_data[l][8];
        assign lane_c8_rsp_corrected[l] = {BANK}.lane_rsp_corrected[l][8];
        assign lane_c8_rsp_error[l] = {BANK}.lane_rsp_error[l][8];
        assign lane_native_req_c8_owner[l] = lane_native_req_valid[l]
            && {GUARD}.owner[
                {GUARD}.issued_slot] == 4'd8;
"""

def project(raw):
    if sha256(raw).hexdigest() != SHA:
        raise ValueError("exact P123 R4 board changed")
    text = raw.decode("utf-8")
    names = PUBLIC_PIN.findall(PUBLIC)
    if (len(PUBLIC.splitlines()) != 28 or len(names) != len(set(names)) or len(names) != 28
            or any(re.search(r"\b" + re.escape(name) + r"\b", text) for name in names)):
        raise ValueError("unbound or aliased exact P124 product ports")
    edits = []

    def put(before, after):
        nonlocal text
        if before == after or text.count(before) != 1:
            raise ValueError("nonunique exact P123 board projection anchor " + before[:90])
        text = text.replace(before, after, 1)
        edits.append((before, after))

    put(f"module {OLD_BOARD} import", f"module {NEW_BOARD} import")
    put(f"\n{OLD} #(\n", f"\n{NEW} #(\n")
    put("    output wire p123_result_valid,\n", PUBLIC + "    output wire p123_result_valid,\n")
    put("        .p123_result_valid,\n", "".join(f"        .{name},\n" for name in names)
        + "        .p123_result_valid,\n")
    put("    output wire [11:0]          router_protocol_fault,\n",
        "    output wire [12:0]          router_protocol_fault,\n")
    put(BRIDGE8, BRIDGE9)
    put(LANES12, LANES13)
    put("    assign bridge_req_valid = u_dut.req_valid;\n",
        "    assign bridge_req_valid = u_dut.req_valid;\n"
        "    assign bridge_req_ready = u_dut.req_ready;\n")
    put("    assign bridge_rsp_valid = u_dut.guard_rsp_valid;\n",
        "    assign bridge_rsp_valid = u_dut.guard_rsp_valid;\n"
        "    assign bridge_rsp_ready = u_dut.guard_rsp_ready;\n")
    put("    for (genvar c = 0; c < 8; ++c) begin : g_bridge\n",
        "    for (genvar c = 0; c < 9; ++c) begin : g_bridge\n")
    put("        localparam integer SCRUB_CLIENT = 8 + l;\n",
        "        localparam integer SCRUB_CLIENT = 9 + l;\n")
    put("        for (genvar c = 0; c < 12; ++c) begin : g_guard\n",
        "        for (genvar c = 0; c < 13; ++c) begin : g_guard\n")
    put(NATIVE, C8 + NATIVE)

    inverse = text
    for before, after in reversed(edits):
        if inverse.count(after) != 1:
            raise ValueError("nonunique P124 board inverse")
        inverse = inverse.replace(after, before, 1)
    if inverse.encode("utf-8") != raw:
        raise ValueError("P124 board inverse changed P123 source bytes")
    body = text.encode("utf-8")
    return body, {"edits": len(edits), "input": SHA, "inverse": True, "output": sha256(body).hexdigest(),
                  "product_ports_sha256": sha256(PUBLIC.encode("ascii")).hexdigest(), "product_ports": len(names)}

def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.out.name != NEW_BOARD + ".sv":
        parser.error("requires the exact passive P124 board basename")
    body, row = project(args.source.read_bytes())
    with args.out.open("xb") as handle:
        handle.write(body)
    print(json.dumps(row, sort_keys=True))

if __name__ == "__main__":
    main()
