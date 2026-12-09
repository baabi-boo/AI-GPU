#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Add optional four-way clean-set replacement to the exact P142 residency."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

TOP = "VX_p2_clean_paired_buffer_guarded_rs_soc_top.sv"
RESIDENCY = "VX_l2_sector_residency.sv"
PINS = {
    TOP: "2015eb3a01c3469280a2ec8b0d48d088c06c835abfe564415e6e2c9642be417d",
    RESIDENCY: "105a8e05c151eb29d95dd30651507bb642552c2f7a09ecc8d4fd593bfbe0347d",
}
OLD_WINDOW = "WINDOW_END = {48'h0001_0000_0000, 48'h0000_0000_2280}"
NEW_WINDOW = "WINDOW_END = {48'h0001_0000_0000, 48'h0000_0000_2880}"
GOOD_TOUCH = "        .update_paid(clean_owned_result_pay), .update_is_hit(status_q == READ_HIT),"
FIXED_TOUCH = (
    "        // Verification-only comparison: keep install touches but suppress read-hit touches.\n"
    "        .update_paid(clean_owned_result_pay && status_q == INSTALLED),\n"
    "        .update_is_hit(status_q == READ_HIT),"
)
PAY = "    wire rsp_fire = rsp_valid && rsp_ready;\n"
SUBSYSTEM = """
    // Full-set policy consumes the live, integrity-checked metadata for the
    // incoming accepted install. No persistent policy state replaces the tags.
    wire [LOGICAL_WAYS-1:0][1:0] policy_valid, policy_dirty;
    wire [LOGICAL_WAYS-1:0][2:0] policy_partition;
    for (genvar w = 0; w < LOGICAL_WAYS; ++w) begin : g_plru_way_meta
        assign policy_valid[w] = meta_q[lookup_set][w].valid_mask;
        assign policy_dirty[w] = meta_q[lookup_set][w].dirty_mask;
        assign policy_partition[w] = meta_q[lookup_set][w].partition;
    end

    wire [TAG_W-1:0] completed_line_tag = cmd_addr_q[47:7+SET_W];
    wire line_meta_t completed_line = meta_q[owned_set][way_q];
    wire completed_known_clean = (
        (completed_line.tag == completed_line_tag)
        && (completed_line.partition == cmd_partition_q)
        && completed_line.valid_mask[cmd_addr_q[6]]
        && (completed_line.dirty_mask == 2'b00)
        && (completed_line.parity == tag_parity(completed_line.tag, completed_line.partition,
                                               completed_line.valid_mask, completed_line.dirty_mask))
    ) === 1'b1;
    // Consume the real resident result once. A repaired read naturally
    // takes this path only after its already-matched local scrub ACK.
    wire clean_owned_result_pay = rsp_fire && completed_known_clean
        && ((status_q === READ_HIT) || (status_q === INSTALLED));
    wire query_identity_known = (^{cmd_addr, cmd_id, cmd_partition, meta_q[lookup_set]}) !== 1'bx;
    wire plru_selected;
    VX_l2_clean_full_set_plru u_clean_full_set_plru (
        .clk, .reset,
        .query_eligible(cmd_fire && query_identity_known && (cmd_op === INSTALL_CLEAN)
                                 && (cmd_addr[5:0] === 6'd0)
                                 && (lookup_bad === 1'b0) && (lookup_line === 1'b0)),
        .query_set(lookup_set), .query_partition(cmd_partition),
        .way_valid_mask(policy_valid), .way_dirty_mask(policy_dirty),
        .way_partition(policy_partition), .fallback_way(hinted_clean_fill_way),
        .selected_way(clean_fill_way), .plru_selected,
        .update_paid(clean_owned_result_pay), .update_is_hit(status_q == READ_HIT),
        .update_set(owned_set), .update_way(way_q)
    );
    `UNUSED_VAR (plru_selected)
"""


def pin(path, role):
    data = path.read_bytes()
    if path.name != role or sha256(data).hexdigest() != PINS[role]:
        raise ValueError(f"incorrect frozen P142 product role: {role}")
    return data


def edit(data, replacements):
    original = data.decode("utf-8")
    changed = original
    for old, new in replacements:
        if changed.count(old) != 1 or new in changed:
            raise ValueError("missing unique full-clean policy anchor")
        changed = changed.replace(old, new, 1)
    inverse = changed
    for old, new in reversed(replacements):
        if inverse.count(new) != 1:
            raise ValueError("ambiguous clean policy inverse")
        inverse = inverse.replace(new, old, 1)
    if inverse != original:
        raise ValueError("clean policy inverse changed frozen baseline")
    return changed.encode("utf-8")


def project(args):
    root = edit(pin(args.root, TOP), ((OLD_WINDOW, NEW_WINDOW),))
    original = pin(args.residency, RESIDENCY)
    selected = edit(original, (
        ("    wire [WAY_W-1:0] clean_fill_way;\n",
         "    wire [WAY_W-1:0] clean_fill_way, hinted_clean_fill_way;\n"),
        ("        .selected_way(clean_fill_way)\n", "        .selected_way(hinted_clean_fill_way)\n"),
        (PAY, PAY + SUBSYSTEM),
    ))
    if args.control_no_hit_touch:
        selected = edit(selected, ((GOOD_TOUCH, FIXED_TOUCH),))
    result = {TOP: root, RESIDENCY: selected}
    report = {"schema_version": 1,
              "comparison_suppresses_read_hit_touches": args.control_no_hit_touch,
              "inputs": PINS, "outputs": {name: sha256(value).hexdigest() for name, value in result.items()}}
    result["projection.json"] = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
    if args.check:
        if args.out_dir.is_symlink() or {f.name for f in args.out_dir.iterdir()} != set(result):
            raise ValueError("wrong exact clean policy directory")
        for name, data in result.items():
            path = args.out_dir / name
            if path.is_symlink() or path.read_bytes() != data:
                raise ValueError(f"modified full-clean policy projection: {name}")
    else:
        args.out_dir.mkdir()
        for name, data in result.items():
            (args.out_dir / name).write_bytes(data)
    print(json.dumps(report, sort_keys=True))


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--residency", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--control-no-hit-touch", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        project(args)
    except (OSError, ValueError) as error:
        parser.exit(1, f"full clean PLRU: {error}\n")


if __name__ == "__main__":
    main()
