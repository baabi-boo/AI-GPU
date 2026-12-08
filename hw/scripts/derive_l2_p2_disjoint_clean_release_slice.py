#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the disjoint-home clean typed slice from exact P130 RTL.

Keep the P130 directory, order queue and typed storage protocol intact.
Only the static per-home request shape and whole-line window change.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

FSM = "VX_l2_moesi_upper_clean_release_typed_fsm"
FSM_OUT = "VX_l2_moesi_disjoint_clean_release_typed_fsm"
SLICE = "VX_l2_coh_upper_clean_release_typed_slice_top"
SLICE_OUT = "VX_l2_coh_disjoint_clean_release_typed_slice_top"
PINS = {
    FSM: "3c625c0371d9d52ed22a0ebc1be648cdae4708c317e048c7086e1e1a7e1fd7dd",
    SLICE: "fa14f86bd3176caaef56195cbf6d537108c15e07659ba07eeb9ffc093a41c692",
}

FSM_SHAPE = """    wire profile_eval_home = 1'(l2_hash_slice_id(eval_req.addr, 1'b0));
    wire [48:0] profile_eval_end = {1'b0, eval_req.addr} + 49'd64;
    wire profile_eval_shape = !local_die_id && !eval_req.src_die && eval_req.src_node < L2_NODE_ID_W'(2)
        && !eval_req.poison && (profile_eval_read || profile_eval_release)
        && eval_req.amo_op == L2_AMO_NONE && eval_req.cmp_data == '0
        && eval_req.wdata == '0
        && eval_req.addr[6:0] == 7'h40 && eval_req.sector_mask == 2'b10
        && eval_req.mig_part_id == TRUSTED_PARTITION && profile_eval_home == 1'(SLICE_ID)
        && {1'b0, eval_req.addr} >= {1'b0, WINDOW_BASE}
        && profile_eval_end <= {1'b0, WINDOW_END} && profile_eval_end <= PHYSICAL_END;
"""
DISJOINT_FSM_SHAPE = """    wire profile_eval_shape = !local_die_id && !eval_req.src_die && eval_req.src_node < L2_NODE_ID_W'(2)
        && !eval_req.poison && (profile_eval_read || profile_eval_release)
        && eval_req.amo_op == L2_AMO_NONE && eval_req.cmp_data == '0
        && eval_req.wdata == '0 && eval_req.mig_part_id == TRUSTED_PARTITION
        && (SLICE_ID == 0 || SLICE_ID == 1)
        && VX_p2_disjoint_clean_home_policy_pkg::p2_clean_mask_matches(PROFILE_HOME, eval_req.sector_mask)
        && VX_p2_disjoint_clean_home_policy_pkg::p2_clean_home_address_ok(
            PROFILE_HOME, eval_req.addr, WINDOW_BASE, WINDOW_END);
"""
SLICE_WINDOW = """        && WINDOW_BASE[6:0] == 0 && WINDOW_END[5:0] == 0 && WINDOW_BASE < WINDOW_END
        && {1'b0, WINDOW_END} <= 49'h1_0000_0000
        && (WINDOW_BASE >> 12) == ((WINDOW_END - 48'd1) >> 12);
"""
DISJOINT_SLICE_WINDOW = """        && VX_p2_disjoint_clean_home_policy_pkg::p2_clean_window_valid(WINDOW_BASE, WINDOW_END);
"""

SPECS = {
    FSM: (FSM_OUT, (
        ("module " + FSM + " #(", "module " + FSM_OUT + " #("),
        ("    localparam logic [48:0] PHYSICAL_END = 49'h1_0000_0000;\n",
         "    localparam logic PROFILE_HOME = 1'(SLICE_ID);\n"),
        (FSM_SHAPE, DISJOINT_FSM_SHAPE),
    )),
    SLICE: (SLICE_OUT, (
        ("module " + SLICE + " #(", "module " + SLICE_OUT + " #("),
        (SLICE_WINDOW, DISJOINT_SLICE_WINDOW),
        ("    " + FSM + " #(", "    " + FSM_OUT + " #("),
    )),
}


def replace_unique(contents, original, revised):
    if contents.count(original) != 1:
        raise ValueError(f"nonunique disjoint slice anchor: {original!r}")
    return contents.replace(original, revised, 1)


def invert(role, derived):
    contents = derived.decode("utf-8")
    for original, revised in reversed(SPECS[role][1]):
        contents = replace_unique(contents, revised, original)
    return contents.encode("utf-8")


def project(role, original):
    if sha256(original).hexdigest() != PINS[role]:
        raise ValueError(f"not the exact P130 source for {role}")
    target, edits = SPECS[role]
    contents = original.decode("utf-8")
    for old, new in edits:
        contents = replace_unique(contents, old, new)
    result = contents.encode("utf-8")
    if invert(role, result) != original:
        raise ValueError(f"failed byte-exact P130 inverse for {role}")
    return target, result, len(edits)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--fsm", type=Path, required=True)
    parser.add_argument("--slice", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="compare existing outputs without writing")
    args = parser.parse_args()

    results = {}
    receipts = {}
    for role, path in ((FSM, args.fsm), (SLICE, args.slice)):
        if path.name != role + ".sv":
            raise ValueError(f"wrong input basename for {role}")
        name, data, sites = project(role, path.read_bytes())
        results[name] = data
        receipts[role] = {
            "input": PINS[role], "output": sha256(data).hexdigest(), "sites": sites, "name": name,
        }
    if args.check:
        for name, data in results.items():
            if (args.out_dir / (name + ".sv")).read_bytes() != data:
                raise ValueError(f"existing derived {name} does not match the exact projection")
    else:
        args.out_dir.mkdir()
        for name, data in results.items():
            with (args.out_dir / (name + ".sv")).open("xb") as f:
                f.write(data)
    print(json.dumps(receipts, sort_keys=True))


if __name__ == "__main__":
    main()
