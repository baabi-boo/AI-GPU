#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Add a passive joined-correction tap to the frozen partitioned SoC mount."""
import argparse
from hashlib import sha256
from pathlib import Path

STOCK = "d2610670ebe7ca04761bf1c979e85e0fe8c3e8aaa580ceb6b54481aa7e25fd34"
OLD = "tb_p2_guarded_rs_single_die_partitioned_top"
TOP = "tb_p2_guarded_rs_single_die_partitioned_repair_top"
PORT = "    output wire maintenance_rsp_error [4],\n"
TAP = ("        assign maintenance_rsp_error[l] = "
       "u_dut.u_backing.u_span.u_patrol_service.u_banked.lane_rsp_error[l][2+l];\n")


def project(raw):
    if sha256(raw).hexdigest() != STOCK:
        raise ValueError("expected exact P155 passive coherent board")
    plan = (("module " + OLD + " (", "module " + TOP + " ("),
            (PORT, PORT + "    output wire maintenance_rsp_corrected [4],\n"),
            (TAP, TAP + ("        assign maintenance_rsp_corrected[l] = "
                         "u_dut.u_backing.u_span.u_patrol_service.u_banked.lane_rsp_corrected[l][2+l];\n")))
    text = raw.decode("ascii")
    for old, new in plan:
        if text.count(old) != 1:
            raise ValueError("unbound passive probe")
        text = text.replace(old, new, 1)
    inverse = text
    for old, new in reversed(plan):
        if inverse.count(new) != 1:
            raise ValueError("ambiguous passive probe")
        inverse = inverse.replace(new, old, 1)
    if inverse.encode("ascii") != raw:
        raise ValueError("unexpected stock board mutation")
    return text.encode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()
    data = project(args.source.read_bytes())
    args.out_dir.mkdir(exist_ok=False)
    path = args.out_dir / (TOP + ".sv")
    path.write_bytes(data)
    print(sha256(data).hexdigest(), path.name)


if __name__ == "__main__":
    main()
