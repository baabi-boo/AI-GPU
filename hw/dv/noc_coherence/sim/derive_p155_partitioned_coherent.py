#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the exact optional programmable coherent route onto a static aperture table."""
import argparse
import hashlib
import json
from pathlib import Path

OLD = "p2_guarded_rs_single_die_programmable_top"
NEW = "p2_guarded_rs_single_die_partitioned_top"
PRODUCT = "4033c3bf3f8037dad9d9f410fa17502e332955cc66af42e766ad56135178f5e8"
BOARD = "8b54fd591eb7d0bd75f2b020963193c4e0148de0a585a51e95a88bcd0dd632a3"
CADENCE = "887df3e5ffd65c00faaad4d80cfdfe8da351f43e85ca721a32638d1a50bdb66b"
PORT = "    output wire patrol_owner_protocol_fault,\n"
PORTS = PORT + "    output wire aperture_configuration_ok,\n    output wire [1:0] scope_aperture_mask,\n"
M1 = "        .protocol_fault(patrol_owner_protocol_fault),\n"
M2 = "        .patrol_owner_protocol_fault,\n"
CONNECT = "        .aperture_configuration_ok,\n        .scope_aperture_mask,\n"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def project(data, pin, sites):
    if sha(data) != pin:
        raise ValueError("not the reviewed programmable source")
    source = data.decode("ascii")
    for before, after in sites:
        if source.count(before) != 1:
            raise ValueError(f"unbound product anchor: {before!r}")
        source = source.replace(before, after, 1)
    recovered = source
    for before, after in reversed(sites):
        if recovered.count(after) != 1:
            raise ValueError(f"ambiguous reverse product anchor: {after!r}")
        recovered = recovered.replace(after, before, 1)
    if recovered.encode("ascii") != data:
        raise ValueError("reverse projection did not recover frozen source")
    return source.encode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for option in ("programmable-product", "programmable-board", "partitioned-cadence", "out-dir"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    if sha(args.partitioned_cadence.read_bytes()) != CADENCE:
        raise ValueError("not the verified partitioned cadence")
    product = project(args.programmable_product.read_bytes(), PRODUCT, [
        ("module VX_" + OLD, "module VX_" + NEW),
        (PORT, PORTS),
        ("""    VX_hbm3e_rs_background_programmable_span_owner #(
        .APERTURE_BASE(33'h000002440), .APERTURE_END(33'h000002500),
        .LEASE_MAX_BEATS(27'd3),""",
         """    VX_hbm3e_rs_background_partitioned_span_owner #(
        .APERTURE_ENABLE(2'b11),
        .APERTURE_BASE({33'h000002480, 33'h000002440}),
        .APERTURE_END({33'h000002500, 33'h000002480}),
        .APERTURE_MAX_BEATS({27'd2, 27'd1}),"""),
        (M1, M1 + CONNECT),
    ])
    board = project(args.programmable_board.read_bytes(), BOARD, [
        ("module tb_" + OLD, "module tb_" + NEW),
        ("    VX_" + OLD + " u_dut (", "    VX_" + NEW + " u_dut ("),
        (PORT, PORTS),
        (M2, M2 + CONNECT),
    ])
    args.out_dir.mkdir(exist_ok=False)
    artifacts = {"VX_" + NEW + ".sv": product, "tb_" + NEW + ".sv": board}
    for name, data in artifacts.items():
        (args.out_dir / name).write_bytes(data)
    print(json.dumps({"inverse_verified": True, "programmable_product_sha256": PRODUCT,
                      "programmable_board_sha256": BOARD, "partitioned_cadence_sha256": CADENCE,
                      "derived_sha256": {name: sha(data) for name, data in artifacts.items()}},
                     sort_keys=True))


if __name__ == "__main__":
    main()
