#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind exact P130 core ingress to the optional P131 disjoint-home profile."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

OLD = "VX_p2_upper_clean_release_core_guard"
NEW = "VX_p2_disjoint_clean_core_guard"
PIN = "6871c47dca246bd060d3884aaf689c2696999ce299d6bc35b44c27bc3895b9ce"

EDITS = (
    ("""// Optional die-zero, two-core upper clean GETS/PUTS admission.
// The mounted real mesh still uses one 128-byte directory identity while
// the paired SRAM can address the individual upper 64B sector. PUTS is
// an exact clean reader release. Only the real directory owns approval;
// this guard cannot infer a sharer, commit an update or generate WB_ACK.
// Do not admit lower, writable, or snoop operations in this profile.
""", """// Optional die-zero, two-core clean GETS/PUTS in disjoint home regions.
// Home 0 can address only lower sectors in its whole-line window; home 1
// can address only upper sectors in its disjoint window. That is not
// independent authority for two halves of one line. Only the actual
// directory can approve a clean reader release. No dirty/snoop support.
"""),
    ("""module """ + OLD + """ import VX_l2_moesi_pkg::*; #(
    parameter logic [1:0][2:0] TRUSTED_PARTITIONS = {3'd6, 3'd1},
    parameter logic [1:0][47:0] WINDOW_BASE = {48'h0000_ffff_ff00, 48'h0000_0000_2000},
    parameter logic [1:0][47:0] WINDOW_END = {48'h0001_0000_0000, 48'h0000_0000_2840}
""", """module """ + NEW + """ import VX_l2_moesi_pkg::*;
    import VX_p2_disjoint_clean_home_policy_pkg::*; #(
    parameter p2_clean_partitions_t TRUSTED_PARTITIONS = {3'd6, 3'd1},
    parameter p2_clean_windows_t WINDOW_BASE = {48'h0000_ffff_ff00, 48'h0000_0000_2000},
    parameter p2_clean_windows_t WINDOW_END = {48'h0001_0000_0000, 48'h0000_0000_2100}
"""),
    ("""    localparam logic [48:0] PHYSICAL_END = 49'h1_0000_0000;
    localparam logic [1:0] UPPER_SECTOR = 2'b10;
    localparam bit GEOMETRY_OK = L2_PA_W == 48 && L2_NODE_ID_W == 5 && L2_TXN_ID_W == 8
        && L2_LINE_BYTES == 128 && L2_SECTOR_BYTES == 64 && L2_SECTORS_PER_LINE == 2
        && L2_INTERLEAVE_BYTES == 256 && $bits(l2_coh_req_t) == 659 && $bits(l2_coh_rsp_t) == 592;

    // Share the exact grant parameters with both mounted backing leaves.
    // Compare the last included byte for the page test so the exclusive
    // 4 GiB endpoint stays representable without admitting that address.
    function automatic bit valid_windows();
        bit ok;
        ok = GEOMETRY_OK;
        for (int i = 0; i < 2; ++i) begin
            if (WINDOW_BASE[i][5:0] != 6'd0 || WINDOW_END[i][5:0] != 6'd0
                || WINDOW_BASE[i] >= WINDOW_END[i] || {1'b0, WINDOW_END[i]} > PHYSICAL_END
                || (WINDOW_BASE[i] >> 12) != ((WINDOW_END[i] - 48'd1) >> 12))
                ok = 1'b0;
        end
        return ok && !(WINDOW_BASE[0] < WINDOW_END[1] && WINDOW_BASE[1] < WINDOW_END[0]);
    endfunction

    function automatic bit qualified_operation(input coh_req_op_e op);
        return op == COH_REQ_GETS || op == COH_REQ_PUTS;
    endfunction
""", """    localparam bit GEOMETRY_OK = P2_CLEAN_GEOMETRY_OK && L2_NODE_ID_W == 5 && L2_TXN_ID_W == 8
        && $bits(l2_coh_req_t) == 659 && $bits(l2_coh_rsp_t) == 592;
"""),
    ("    localparam bit WINDOWS_OK = valid_windows();",
     "    localparam bit WINDOWS_OK = GEOMETRY_OK && p2_clean_pair_valid(WINDOW_BASE, WINDOW_END);"),
    ("""        wire home = 1'(l2_hash_slice_id(core_req_in[p].addr, 1'b0));
        wire [48:0] last_exclusive = {1'b0, core_req_in[p].addr} + 49'd64;
        wire lawful = qualified_operation(core_req_in[p].op) && !core_req_in[p].poison
            && !core_req_in[p].src_die && core_req_in[p].src_node == NODE
            && core_req_in[p].addr[6:0] == 7'h40 && core_req_in[p].sector_mask == UPPER_SECTOR
            && core_req_in[p].amo_op == L2_AMO_NONE && core_req_in[p].dtype == L2_DTYPE_INT32
            && core_req_in[p].wdata == '0 && core_req_in[p].cmp_data == '0
            && core_req_in[p].mig_part_id == TRUSTED_PARTITIONS[home]
            && {1'b0, core_req_in[p].addr} >= {1'b0, WINDOW_BASE[home]}
            && last_exclusive <= {1'b0, WINDOW_END[home]} && last_exclusive <= PHYSICAL_END;
""", """        wire home = p2_clean_home_for_addr(core_req_in[p].addr);
        wire lawful = p2_clean_core_op_allowed(core_req_in[p].op) && !core_req_in[p].poison
            && !core_req_in[p].src_die && core_req_in[p].src_node == NODE
            && core_req_in[p].amo_op == L2_AMO_NONE && core_req_in[p].dtype == L2_DTYPE_INT32
            && core_req_in[p].wdata == '0 && core_req_in[p].cmp_data == '0
            && p2_clean_request_ok(home, core_req_in[p].addr, core_req_in[p].sector_mask,
                core_req_in[p].mig_part_id, TRUSTED_PARTITIONS[home], WINDOW_BASE[home], WINDOW_END[home]);
"""),
    ("""                if (capture[p] && lawful)
                    assert (media_open && !slice_parked[home] && !conflicts && !home_conflicts);""",
     """                if (capture[p] && lawful) begin
                    assert (media_open && !slice_parked[home] && !conflicts && !home_conflicts);
                    assert (WINDOWS_OK && core_req_in[p].addr[6:0] == (home ? 7'h40 : 7'h00)
                        && core_req_in[p].sector_mask == (home ? 2'b10 : 2'b01)
                        && core_req_in[p].mig_part_id == TRUSTED_PARTITIONS[home]);
                end"""),
    ("""            if (tie)
                assert (capture == (tie_next_q ? 2'b10 : 2'b01));""",
     """            if (!WINDOWS_OK)
                assert (core_req_ready == '0 && capture == '0 && stock_live == '0);
            if (tie)
                assert (capture == (tie_next_q ? 2'b10 : 2'b01));"""),
)


def exact(source, old, new):
    if source.count(old) != 1:
        raise ValueError("missing or ambiguous source-bound P131 guard site")
    return source.replace(old, new, 1)


def project(original):
    if sha256(original).hexdigest() != PIN:
        raise ValueError("not the exact P130 clean-release guard")
    source = original.decode("ascii")
    new = source
    for old, replacement in EDITS:
        new = exact(new, old, replacement)
    inverse = new
    for old, replacement in reversed(EDITS):
        inverse = exact(inverse, replacement, old)
    if inverse != source:
        raise ValueError("disjoint clean ingress did not restore all P130 bytes")
    return new.encode("ascii")


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.source.name != OLD + ".sv" or args.output.name != NEW + ".sv":
        parser.error("use the exact P130 ingress and a fresh P131 output filename")
    raw = project(args.source.read_bytes())
    with args.output.open("xb") as sink:
        sink.write(raw)
    print(json.dumps({"input": PIN, "output": sha256(raw).hexdigest(), "edits": len(EDITS),
                      "inverse": True, "file": args.output.name}, sort_keys=True))


if __name__ == "__main__":
    main()
