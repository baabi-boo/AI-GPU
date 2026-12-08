#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind exact P129 upper-clean storage transport to disjoint physical homes."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

LANE = "VX_l2_upper_clean_typed_storage_lane"
LANE_NEW = "VX_l2_disjoint_clean_typed_storage_lane"
BACKEND = "VX_p2_upper_clean_rs_storage_backend"
BACKEND_NEW = "VX_p2_disjoint_clean_rs_storage_backend"

PINS = {
    LANE: "f12dd8a00781a52a016833ed229db8011f1f9daebca21a9a08b543e56bd215f0",
    BACKEND: "65983daeb11c93c51855b58d852ad543a1261744e1482eace5f774e35d02895d",
}
NAMES = {LANE: LANE_NEW, BACKEND: BACKEND_NEW}

EDITS = {
    LANE: (
        ("""// Optional typed storage client for one trusted lower-sector directory lane.
// The directory establishes PUTM authority and retains it until a genuine
// successful storage outcome. This leaf never creates a coherence grant,
// updates directory state, or derives owner authority from incoming data.
//
// Reuse the paired endpoint for normal reads and resident dirty writes. Only
// an already accepted, authorized PUTM whose endpoint reports a sector/line
// miss may take the same mounted owner's idle slot for a direct full WRITE.
// The direct route has its own accepted debt and never spends READ or old
// endpoint WRITE credit. Reset is coordinated; exact replay after identity
// reuse is outside scope and a modeled failure implies no media rollback.
""", """// Opt-in GETS-only typed storage client for one physical home. Only
// the selected clean sector can enter the frozen paired READ endpoint.
// Clean PUTS releases directory authority above this lane and does not
// issue a storage command. The retained broader typed route below does
// not confer PUTM or WRITE admission in this profile. Reset is shared.
"""),
        ("""module """ + LANE + """ #(
    parameter int SLICE_INDEX = 0,
    parameter logic [2:0] TRUSTED_PARTITION = 3'd1,
    parameter logic [47:0] WINDOW_BASE = 48'h0000_0000_2000,
    parameter logic [47:0] WINDOW_END = 48'h0000_0000_2840
""", """module """ + LANE_NEW + """ #(
    parameter int SLICE_INDEX = 0,
    parameter logic [2:0] TRUSTED_PARTITION = 3'd1,
    parameter VX_p2_disjoint_clean_home_policy_pkg::p2_clean_pa_t WINDOW_BASE = 48'h0000_0000_2000,
    parameter VX_p2_disjoint_clean_home_policy_pkg::p2_clean_pa_t WINDOW_END = 48'h0000_0000_2100
"""),
        ("""    import VX_p2_coh_bridge_pkg::*;

    localparam logic [48:0] PHYSICAL_END = 49'h1_0000_0000;
    localparam logic [63:0] FULL_STROBE = '1;
    localparam logic [1:0] UPPER_MASK = 2'b10;""",
         """    import VX_p2_coh_bridge_pkg::*;
    import VX_p2_disjoint_clean_home_policy_pkg::*;

    localparam logic PHYSICAL_HOME = 1'(SLICE_INDEX);
    localparam bit PROFILE_OK = (SLICE_INDEX == 0 || SLICE_INDEX == 1)
        && p2_clean_window_valid(WINDOW_BASE, WINDOW_END);
    localparam logic [63:0] FULL_STROBE = '1;"""),
        ("""    wire command_shape = command_is_defined && !cmd_src_die && cmd_src_node < 5'd2
        && cmd_sector_mask == UPPER_MASK && cmd_data == '0 && !cmd_putm_authorized;
    wire command_home = 1'(l2_hash_slice_id(cmd_addr, 1'b0));
    wire [48:0] command_end = {1'b0, cmd_addr} + 49'd64;
    wire address_ok = cmd_addr[6:0] == 7'h40 && command_home == 1'(SLICE_INDEX)
        && {1'b0, cmd_addr} >= {1'b0, WINDOW_BASE}
        && command_end <= {1'b0, WINDOW_END} && command_end <= PHYSICAL_END;""",
         """    // Keep op/sector-shape, partition, and address denials distinct.
    wire command_shape = command_is_defined && !cmd_src_die && cmd_src_node < 5'd2
        && p2_clean_mask_matches(PHYSICAL_HOME, cmd_sector_mask)
        && cmd_data == '0 && !cmd_putm_authorized;
    wire address_ok = p2_clean_home_address_ok(PHYSICAL_HOME, cmd_addr, WINDOW_BASE, WINDOW_END);"""),
        ("    assign configuration_ok = endpoint_configuration_ok && L2_NODE_ID_W == 5;",
         "    assign configuration_ok = PROFILE_OK && endpoint_configuration_ok && L2_NODE_ID_W == 5;"),
        ("""            if (endpoint_issue && op_q == COH_REQ_PUTM)
                assert (putm_authorized_q);
""", """            if (endpoint_issue)
                assert (op_q == COH_REQ_GETS && !putm_authorized_q
                    && p2_clean_request_ok(PHYSICAL_HOME, addr_q, sector_mask_q, partition_q,
                        TRUSTED_PARTITION, WINDOW_BASE, WINDOW_END));
            assert (!(direct_offer || direct_issue || direct_pay));
            if (endpoint_issue && op_q == COH_REQ_PUTM)
                assert (putm_authorized_q);
"""),
    ),
    BACKEND: (
        ("""// Optional two-slice typed storage backend for a trusted directory client.
// The client supplies PUTM authority; this top does not create or retain
// directory ownership, issue coherence grants, or replace the stock path.
// One real per-slice owner arbitrates each lane's endpoint and direct WRITE
// across separate READ and WRITE terminals. Reset is coordinated.
""", """// Opt-in two-home GETS-only backing through the real paired endpoint and
// unchanged owner/media service. The same passed profile parameters bind
// all three layers. Reader release above this boundary performs no media
// operation. Disjoint whole-line windows do not confer a sharer or owner.
"""),
        ("""module """ + BACKEND + """ import VX_p2_coh_bridge_pkg::*; (
""", """module """ + BACKEND_NEW + """ import VX_p2_coh_bridge_pkg::*;
    import VX_p2_disjoint_clean_home_policy_pkg::*; #(
    parameter p2_clean_partitions_t TRUSTED_PARTITIONS = {3'd6, 3'd1},
    parameter p2_clean_windows_t WINDOW_BASE = {48'h0000_ffff_ff00, 48'h0000_0000_2000},
    parameter p2_clean_windows_t WINDOW_END = {48'h0001_0000_0000, 48'h0000_0000_2100}
) (
"""),
        ("""    localparam integer NUM_SLICES = 2;
    localparam logic [NUM_SLICES-1:0][2:0] TRUSTED_PARTITIONS = {3'd6, 3'd1};
    localparam logic [NUM_SLICES-1:0][47:0] WINDOW_BASE =
        {48'h0000_ffff_ff00, 48'h0000_0000_2000};
    localparam logic [NUM_SLICES-1:0][47:0] WINDOW_END =
        {48'h0001_0000_0000, 48'h0000_0000_2840};
""", """    localparam integer NUM_SLICES = 2;
    localparam bit PROFILE_WINDOWS_OK = p2_clean_pair_valid(WINDOW_BASE, WINDOW_END);
"""),
        ("""    assign configuration_ok = (&lane_config_ok) && owner_configuration_ok && backing_windows_ok;""",
         """    assign configuration_ok = PROFILE_WINDOWS_OK && (&lane_config_ok)
        && owner_configuration_ok && backing_windows_ok;"""),
        ("        " + LANE + " #(", "        " + LANE_NEW + " #("),
    ),
}


def exact(body, old, new):
    if old == new or body.count(old) != 1:
        raise ValueError("missing or ambiguous exact P131 storage projection site")
    return body.replace(old, new, 1)


def project(role, raw):
    if sha256(raw).hexdigest() != PINS[role]:
        raise ValueError(f"not the exact P129 source role {role}")
    source = raw.decode("ascii")
    result = source
    for old, new in EDITS[role]:
        result = exact(result, old, new)
    inverse = result
    for old, new in reversed(EDITS[role]):
        inverse = exact(inverse, new, old)
    if inverse != source:
        raise ValueError("P131 storage inverse did not restore exact P129")
    return result.encode("ascii")


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--lane", type=Path, required=True)
    parser.add_argument("--backend", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    inputs = {LANE: args.lane, BACKEND: args.backend}
    bodies = {}
    receipts = {}
    for role, source in inputs.items():
        if source.name != role + ".sv":
            parser.error(f"source for {role} must retain its exact basename")
        name = NAMES[role] + ".sv"
        raw = project(role, source.read_bytes())
        bodies[name] = raw
        receipts[role] = {"input": PINS[role], "output": sha256(raw).hexdigest(), "file": name,
                          "edits": len(EDITS[role]), "inverse": True}
    args.out_dir.mkdir()
    for name, raw in bodies.items():
        with (args.out_dir / name).open("xb") as sink:
            sink.write(raw)
    print(json.dumps(receipts, sort_keys=True))


if __name__ == "__main__":
    main()
