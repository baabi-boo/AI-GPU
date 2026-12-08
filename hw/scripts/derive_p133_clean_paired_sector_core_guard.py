#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive optional clean paired-sector admission from the exact P131 guard.

Only the address/sector qualification changes; the stock transport and
whole-line admission lifetimes are carried through without a new owner.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

ORIGINAL = "VX_p2_disjoint_clean_core_guard"
TARGET = "VX_p2_clean_paired_sector_core_guard"
SOURCE_SHA256 = "188b574c01ee4acb72cc73918849b48d0d540492bf4ebc714eb38cb73fd9a7ba"

BEFORE_SCOPE = """// Optional die-zero, two-core clean GETS/PUTS in disjoint home regions.
// Home 0 can address only lower sectors in its whole-line window; home 1
// can address only upper sectors in its disjoint window. That is not
// independent authority for two halves of one line. Only the actual
// directory can approve a clean reader release. No dirty/snoop support.
"""
AFTER_SCOPE = """// Optional die-zero, two-core clean GETS/PUTS in disjoint home regions.
// Either original 64B half may be routed to its actual home, with the
// exact corresponding mask. Both halves still share a 128B transport
// fence. A typed directory above storage owns permission, not this guard.
// No dirty/snoop support.
"""
HELPER = """    // Check the original full physical address before any projection.
    // The trusted home selects window and partition, not the sector.
    function automatic bit paired_sector_request_ok(
        input logic home, input p2_clean_pa_t addr,
        input logic [1:0] mask, input logic [2:0] partition,
        input logic [2:0] trusted_partition,
        input p2_clean_pa_t base, input p2_clean_pa_t limit
    );
        logic [48:0] beat_limit;
        beat_limit = {1'b0, addr} + 49'd64;
        return p2_clean_window_valid(base, limit) && addr[5:0] == 6'd0
            && p2_clean_home_for_addr(addr) == home && partition == trusted_partition
            && p2_clean_mask_matches(addr[6], mask)
            && {1'b0, addr} >= {1'b0, base}
            && beat_limit <= {1'b0, limit} && beat_limit <= P2_CLEAN_PHYSICAL_LIMIT;
    endfunction

"""
OLD_ASSERT = """                    assert (WINDOWS_OK && core_req_in[p].addr[6:0] == (home ? 7'h40 : 7'h00)
                        && core_req_in[p].sector_mask == (home ? 2'b10 : 2'b01)
                        && core_req_in[p].mig_part_id == TRUSTED_PARTITIONS[home]);
"""
NEW_ASSERT = """                    assert (WINDOWS_OK && core_req_in[p].addr[5:0] == 6'd0
                        && core_req_in[p].sector_mask == (core_req_in[p].addr[6] ? 2'b10 : 2'b01)
                        && core_req_in[p].mig_part_id == TRUSTED_PARTITIONS[home]
                        && {1'b0, core_req_in[p].addr} >= {1'b0, WINDOW_BASE[home]}
                        && ({1'b0, core_req_in[p].addr} + 49'd64) <= {1'b0, WINDOW_END[home]}
                        && ({1'b0, core_req_in[p].addr} + 49'd64) <= P2_CLEAN_PHYSICAL_LIMIT);
"""

EDITS = (
    (BEFORE_SCOPE, AFTER_SCOPE),
    ("module " + ORIGINAL + " import", "module " + TARGET + " import"),
    ("    function automatic l2_coh_rsp_t local_rejection(\n",
     HELPER + "    function automatic l2_coh_rsp_t local_rejection(\n"),
    ("            && p2_clean_request_ok(home, core_req_in[p].addr, core_req_in[p].sector_mask,\n",
     "            && paired_sector_request_ok(home, core_req_in[p].addr, core_req_in[p].sector_mask,\n"),
    (OLD_ASSERT, NEW_ASSERT),
)


def exact(contents, old, new):
    if contents.count(old) != 1:
        raise ValueError("expected exactly one P133 guard projection anchor")
    return contents.replace(old, new, 1)


def invert(projected):
    contents = projected.decode("utf-8")
    for old, new in reversed(EDITS):
        contents = exact(contents, new, old)
    return contents.encode("utf-8")


def project(original):
    if sha256(original).hexdigest() != SOURCE_SHA256:
        raise ValueError("not the exact P131 disjoint home guard")
    contents = original.decode("utf-8")
    for old, new in EDITS:
        contents = exact(contents, old, new)
    result = contents.encode("utf-8")
    if invert(result) != original:
        raise ValueError("P133 guard projection did not invert to exact P131 bytes")
    return result


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="compare existing projection without writing")
    args = parser.parse_args()

    if args.source.name != ORIGINAL + ".sv":
        raise ValueError("wrong P131 guard source role basename")
    data = project(args.source.read_bytes())
    target = args.out_dir / (TARGET + ".sv")
    if args.check:
        if target.read_bytes() != data:
            raise ValueError("existing guard differs from the exact P133 projection")
    else:
        args.out_dir.mkdir()
        with target.open("xb") as f:
            f.write(data)
    print(json.dumps({
        "input": SOURCE_SHA256, "name": target.name, "output": sha256(data).hexdigest(),
        "sites": len(EDITS), "inverse": True,
    }, sort_keys=True))


if __name__ == "__main__":
    main()
