#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the optional clean-install policy from frozen production RTL roles."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

TOP = "VX_p2_clean_paired_buffer_guarded_rs_soc_top.sv"
RESIDENCY = "VX_l2_sector_residency.sv"
SELECTOR = "VX_l2_clean_fill_way_select.sv"
PINS = {
    TOP: "e185cf01fea823ac03506f78ad17955b197667a0bce61600fe770cc142ff309a",
    RESIDENCY: "bf50d30b01e9a2061917aedb796b4bbd0ff175d643809d69b77254a60b18db6d",
    SELECTOR: "b6fdb5d534e9826d0ec53e86a58dd9630cb38b3ad489ed4aa8385b3a1dd4d66c",
}
OLD_WINDOW = "WINDOW_END = {48'h0001_0000_0000, 48'h0000_0000_2100}"
NEW_WINDOW = "WINDOW_END = {48'h0001_0000_0000, 48'h0000_0000_2280}"
OLD_VICTIM = """    wire [TAG_W-1:0] repl_tag = meta_q[lookup_set][cmd_repl_way].tag;
    wire [2:0] repl_partition = meta_q[lookup_set][cmd_repl_way].partition;
    wire [1:0] repl_valid_mask = meta_q[lookup_set][cmd_repl_way].valid_mask;
    wire [1:0] repl_dirty_mask = meta_q[lookup_set][cmd_repl_way].dirty_mask;
"""
NEW_VICTIM = """    // This advisory choice only affects a qualified clean install with no line hit.
    // Keep it inside the set lookup; no combinational telemetry drives a held command.
    wire [WAY_W-1:0] clean_fill_way;
    wire [1:0] preferred_dirty = meta_q[lookup_set][cmd_repl_way].dirty_mask;
    VX_l2_clean_fill_way_select u_clean_fill_way_select (
        .preferred_way(cmd_repl_way), .ways_live, .preferred_dirty,
        .selected_way(clean_fill_way)
    );
    wire [TAG_W-1:0] repl_tag = meta_q[lookup_set][clean_fill_way].tag;
    wire [2:0] repl_partition = meta_q[lookup_set][clean_fill_way].partition;
    wire [1:0] repl_valid_mask = meta_q[lookup_set][clean_fill_way].valid_mask;
    wire [1:0] repl_dirty_mask = meta_q[lookup_set][clean_fill_way].dirty_mask;
"""
OLD_INSTALL = """                            end else begin
                                way_q <= cmd_repl_way;
                                next_meta_q <= make_meta(lookup_tag, cmd_partition, lookup_sector_mask, 2'b00);
"""
NEW_INSTALL = OLD_INSTALL.replace("way_q <= cmd_repl_way;", "way_q <= clean_fill_way;")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def pin(path, role):
    require(path.name == role and path.is_file() and not path.is_symlink(),
            f"missing exact production role: {role}")
    data = path.read_bytes()
    require(sha256(data).hexdigest() == PINS[role], f"wrong frozen production role: {role}")
    require(b"SPDX-License-Identifier: Apache-2.0" in data[:450], f"wrong license: {role}")
    return data


def exact_edit(data, edits):
    before = data.decode("utf-8")
    after = before
    for old, new in edits:
        require(after.count(old) == 1 and new not in after, "unbound projection anchor")
        after = after.replace(old, new, 1)
    inverse = after
    for old, new in reversed(edits):
        require(inverse.count(new) == 1, "ambiguous projection inverse")
        inverse = inverse.replace(new, old, 1)
    require(inverse == before and before != after, "projection is not exact and reversible")
    return after.encode("utf-8")


def produce(args):
    root = pin(args.root, TOP)
    stock = pin(args.residency, RESIDENCY)
    chosen = args.mode == "empty-way"
    require(chosen == (args.selector is not None), "only the empty-way variant takes a selector role")
    roles = {TOP: exact_edit(root, ((OLD_WINDOW, NEW_WINDOW),))}
    roles[RESIDENCY] = (exact_edit(stock, ((OLD_VICTIM, NEW_VICTIM), (OLD_INSTALL, NEW_INSTALL)))
                        if chosen else stock)
    inputs = {TOP: PINS[TOP], RESIDENCY: PINS[RESIDENCY]}
    if chosen:
        roles[SELECTOR] = pin(args.selector, SELECTOR)
        inputs[SELECTOR] = PINS[SELECTOR]
    receipt = {
        "schema_version": 1, "profile": args.mode,
        "inputs": inputs,
        "outputs": {name: sha256(data).hexdigest() for name, data in roles.items()},
        "slice0_half_open_window": ["0x2000", "0x2280"],
        "unchanged_slice1_half_open_window": ["0xffffff00", "0x100000000"],
        "fixed_hint_control": not chosen,
    }
    roles["projection.json"] = (json.dumps(receipt, sort_keys=True, indent=2) + "\n").encode()
    if args.check:
        require(args.out_dir.is_dir() and not args.out_dir.is_symlink(), "missing checked variant")
        require({path.name for path in args.out_dir.iterdir()} == set(roles),
                "unexpected projected role set")
        for name, data in roles.items():
            candidate = args.out_dir / name
            require(candidate.is_file() and not candidate.is_symlink() and candidate.read_bytes() == data,
                    f"changed projected role: {name}")
    else:
        args.out_dir.mkdir()
        for name, data in roles.items():
            (args.out_dir / name).write_bytes(data)
    return receipt


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--residency", required=True, type=Path)
    parser.add_argument("--selector", type=Path)
    parser.add_argument("--mode", choices=("empty-way", "fixed-control"), required=True)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--check", action="store_true", help="regenerate and verify without writing")
    args = parser.parse_args()
    try:
        print(json.dumps(produce(args), sort_keys=True))
    except (OSError, ValueError) as error:
        parser.exit(1, f"clean SRAM empty-way profile: {error}\n")


if __name__ == "__main__":
    main()
