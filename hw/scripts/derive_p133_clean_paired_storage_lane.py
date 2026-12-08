#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the P133 GETS-only typed storage lane from exact P131 R2.

This is an address-admission overlay, not another cache or directory.
The real storage endpoint and every typed response/debt path stay exact.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

ORIGINAL = "VX_l2_disjoint_clean_typed_storage_lane"
TARGET = "VX_l2_clean_paired_typed_storage_lane"
SOURCE_SHA256 = "906b2b489f68affe491f0b814f3732ae779f541af9e70de4f7336fc79c532fee"

BEFORE_SCOPE = """// Opt-in GETS-only typed storage client for one physical home. Only
// the selected clean sector can enter the frozen paired READ endpoint.
// Clean PUTS releases directory authority above this lane and does not
// issue a storage command. The retained broader typed route below does
// not confer PUTM or WRITE admission in this profile. Reset is shared.
module VX_l2_disjoint_clean_typed_storage_lane #(
"""
AFTER_SCOPE = """// Opt-in GETS-only typed storage client for one physical home. Either
// original 64B half of a granted line can enter the frozen paired READ
// endpoint, with its exact original address and one-hot sector mask.
// Clean PUTS is exclusively a directory operation above this lane.
// There is no PUTM, WRITE or grant authority. Reset is shared.
module VX_l2_clean_paired_typed_storage_lane #(
"""

BEFORE_ADMISSION = """    wire command_is_defined = cmd_op == COH_REQ_GETS;
    // Keep op/sector-shape, partition, and address denials distinct.
    wire command_shape = command_is_defined && !cmd_src_die && cmd_src_node < 5'd2
        && p2_clean_mask_matches(PHYSICAL_HOME, cmd_sector_mask)
        && cmd_data == '0 && !cmd_putm_authorized;
    wire address_ok = p2_clean_home_address_ok(PHYSICAL_HOME, cmd_addr, WINDOW_BASE, WINDOW_END);
"""
AFTER_ADMISSION = """    wire command_is_defined = cmd_op == COH_REQ_GETS;
    // Keep op/sector-shape, partition, and address denials distinct.
    wire command_shape = command_is_defined && !cmd_src_die && cmd_src_node < 5'd2
        && p2_clean_mask_matches(cmd_addr[6], cmd_sector_mask)
        && cmd_data == '0 && !cmd_putm_authorized;
    wire [48:0] command_end = {1'b0, cmd_addr} + 49'd64;
    // The physical home selects the aperture, not the half. Check the
    // original full beat within that aperture before any child offer.
    wire address_ok = cmd_addr[5:0] == 6'd0 && p2_clean_home_for_addr(cmd_addr) == PHYSICAL_HOME
        && {1'b0, cmd_addr} >= {1'b0, WINDOW_BASE}
        && command_end <= {1'b0, WINDOW_END} && command_end <= P2_CLEAN_PHYSICAL_LIMIT;
"""

BEFORE_ASSERT = """            if (endpoint_issue)
                assert (op_q == COH_REQ_GETS && !putm_authorized_q
                    && p2_clean_request_ok(PHYSICAL_HOME, addr_q, sector_mask_q, partition_q,
                        TRUSTED_PARTITION, WINDOW_BASE, WINDOW_END));
"""
AFTER_ASSERT = """            if (endpoint_issue)
                assert (PROFILE_OK && op_q == COH_REQ_GETS && !putm_authorized_q
                    && !src_die_q && src_node_q < 5'd2 && payload_q == '0
                    && partition_q == TRUSTED_PARTITION
                    && addr_q[5:0] == 6'd0 && p2_clean_home_for_addr(addr_q) == PHYSICAL_HOME
                    && sector_mask_q == (addr_q[6] ? 2'b10 : 2'b01)
                    && {1'b0, addr_q} >= {1'b0, WINDOW_BASE}
                    && ({1'b0, addr_q} + 49'd64) <= {1'b0, WINDOW_END}
                    && ({1'b0, addr_q} + 49'd64) <= P2_CLEAN_PHYSICAL_LIMIT);
"""

EDITS = tuple((before.encode("ascii"), after.encode("ascii")) for before, after in (
    (BEFORE_SCOPE, AFTER_SCOPE),
    (BEFORE_ADMISSION, AFTER_ADMISSION),
    (BEFORE_ASSERT, AFTER_ASSERT),
))


def edit_at(contents: bytes, before: bytes, after: bytes) -> bytes:
    if contents.count(before) != 1 or after in contents:
        raise ValueError("expected exactly one reversible P133 storage anchor")
    return contents.replace(before, after, 1)


def invert(projected: bytes) -> bytes:
    for before, after in reversed(EDITS):
        projected = edit_at(projected, after, before)
    return projected


def project(original: bytes) -> bytes:
    if sha256(original).hexdigest() != SOURCE_SHA256:
        raise ValueError("not the exact P131 disjoint clean typed storage lane R2")
    projected = original
    for before, after in EDITS:
        projected = edit_at(projected, before, after)
    if invert(projected) != original:
        raise ValueError("P133 storage projection did not restore exact P131 bytes")
    return projected


def main() -> None:
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="compare an existing projection without writing")
    args = parser.parse_args()
    try:
        if args.source.name != ORIGINAL + ".sv":
            raise ValueError("wrong P131 typed-storage source basename")
        data = project(args.source.read_bytes())
        target = args.out_dir / (TARGET + ".sv")
        if not args.check:
            args.out_dir.mkdir()
            with target.open("xb") as stream:
                stream.write(data)
        if target.read_bytes() != data:
            raise ValueError("output differs from the exact P133 storage projection")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
    print(json.dumps({
        "input": SOURCE_SHA256, "name": target.name, "output": sha256(data).hexdigest(),
        "sites": len(EDITS), "inverse": True,
    }, sort_keys=True))


if __name__ == "__main__":
    main()
