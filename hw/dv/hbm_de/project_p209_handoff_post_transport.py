#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Use the tracked connected handoff/writer in the optional mounted board."""
import argparse
from hashlib import sha256
from pathlib import Path


def only(s,old,new):
    if s.count(old)!=1:
        raise ValueError(f"ambiguous physical interface binding: {old[:80]!r}")
    return s.replace(old,new)


def project(s):
    s=only(s,"    VX_cp_axil_s_if #(.ADDR_W(16)) warm_axil();",
           """    wire warm_awvalid, warm_awready, warm_wvalid, warm_wready, warm_bvalid, warm_bready;
    wire [15:0] warm_awaddr;
    wire [31:0] warm_wdata;
    wire [3:0] warm_wstrb;
    wire [1:0] warm_bresp;""")
    s=only(s,"""    VX_dxa_v2_b2_warm_axil_handoff handoff (
        .clk, .reset, .warm_route(warm_post_route), .protocol_fault(handoff_fault),
        .cold(cold_axil), .warm(warm_axil), .queue(axil)
    );
""","")
    s=only(s,"    VX_dxa_v2_b2_shared_post_writer warm_writer (",
           "    VX_dxa_v2_b2_handoff_post_transport warm_transport (")
    s=only(s,"""        .idle(writer_idle), .busy(writer_lane_busy), .protocol_fault(writer_fault),
        .debt_lane(p201_writer_debt_lane), .book_fire(p201_writer_book), .release_fire(p201_writer_release), .axil(warm_axil)""",
           """        .writer_idle, .writer_busy(writer_lane_busy), .writer_fault,
        .debt_lane(p201_writer_debt_lane), .book_fire(p201_writer_book), .release_fire(p201_writer_release),
        .warm_route(warm_post_route), .handoff_fault,
        .warm_awvalid, .warm_awready, .warm_awaddr, .warm_wvalid, .warm_wready, .warm_wdata, .warm_wstrb,
        .warm_bvalid, .warm_bready, .warm_bresp, .cold(cold_axil), .queue(axil)""")
    return s.replace("warm_axil.","warm_")


def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--source",type=Path,required=True)
    a.add_argument("--out",type=Path,required=True)
    args=a.parse_args()
    raw=args.source.read_bytes()
    if sha256(raw).hexdigest()!="3f65c171c539fa484ee2eef660934c0dd188bb92214b464443d66f91617705d6":
        raise ValueError("expected the exact P208 mounted initial scoped route board")
    source=raw.decode()
    with args.out.open("x") as f:
        f.write(project(source))


if __name__=="__main__":
    main()
