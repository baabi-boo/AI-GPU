#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Observe the real two-slot owner from the exact passive P102 mount board."""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path

OLD="hbm3e_axi_banked_guarded_rs_span_u64_fill_burst_top"
NEW="hbm3e_axi_banked_guarded_rs_span_u64_fill_pair_top"
INPUT_SHA256="c8c97f330073ecaddb8ea945f41af57733ed68e592b385f778c6a44aead83ee6"
OUTPUT_SHA256="b30bc4b41616b0f471ceaeeab190045b4efe3de22a451a4d2cd90532638268ea"


def plan(raw: bytes):
    # Deliberately independent of the mutable DUT hierarchy. Exact former
    # pins are audited by matching unique byte ranges and their inverse.
    start=b"    input wire fill_arm_valid,"
    stop=b"    // Pre-filter client tuples"
    a,b=(raw.index(v) for v in (start,stop))
    old_ports=raw[a:b]
    fields=[
      ("input","","fill_arm_valid"),("output","","fill_arm_ready"),
      ("input","[31:0]","fill_arm_epoch"),("input","[7:0]","fill_arm_awid"),
      ("input","","fill_bind_valid"),("output","","fill_bind_ready"),
      ("input","[31:0]","fill_bind_epoch"),("output","","loan_valid"),("input","","loan_ready"),
      ("output","[31:0]","loan_epoch"),("output","[31:0]","loan_source_base"),
      ("output","[31:0]","loan_source_end"),("input","","loan_release_valid"),
      ("output","","loan_release_ready"),("input","[31:0]","loan_release_epoch"),
      ("output","","fill_source_write_paid"),("output","[1:0]","fill_source_write_paid_mask"),
      ("output","[7:0]","fill_source_paid_prefix_bytes"),("output","","fill_source_b_paid"),
      ("output","","fill_source_prepared"),("output","[3:0]","fill_status"),
      ("output","","fill_lease_active"),("output","[31:0]","fill_lease_epoch"),
      ("output","","fill_release_fire"),("output","","fill_quarantined"),
      ("output","","fill_protocol_fault"),
    ]
    new_ports="".join(f"    {direction:<6} wire [1:0]{width} {k},\n" for direction,width,k in fields)
    new_ports+="""    output wire span_pool_disjoint,
    output wire fill_pair_configuration_ok,
    output wire fill_common_protocol_fault,
    output wire bulk_aw_active,
    output wire [1:0] bulk_aw_window,
    output wire [1:0][1:0] exchange_filter_protocol_fault,
    output wire [1:0][1:0] exchange_fill_capture, exchange_deny_capture, exchange_filter_idle,
    output wire lease_aw_fire, lease_w_fire, lease_b_fire, lease_fill_req_fire, lease_fill_rsp_fire,
    output wire [1:0] lease_permit_source_fill,
    output wire [1:0][25:0] lease_permit_source_beat,
    output wire [1:0] slot_aw_fire, slot_w_fire, slot_b_fire, slot_guard_req_fire, slot_guard_rsp_fire,
    output wire [25:0] exchange_stage_beat [2][2],
    output wire [7:0] exchange_stage_tag [2][2],
    output wire [63:0] exchange_stage_strobe [2][2],
"""
    a=raw.index(b"    assign lease_aw_fire = ")
    b=raw.index(b"    assign exchange_req_fire = ")
    old_observers=raw[a:b]
    new_observers="""    assign lease_aw_fire = u_dut.u_fill_pair.aw_fire;
    assign lease_w_fire = u_dut.u_fill_pair.w_fire;
    assign lease_b_fire = u_dut.u_fill_pair.b_fire;
    assign lease_fill_req_fire = u_dut.u_fill_pair.fill_req_fire;
    assign lease_fill_rsp_fire = u_dut.u_fill_pair.fill_rsp_fire;
    assign lease_permit_source_fill = u_dut.u_fill_pair.permit_source_fill;
    assign lease_permit_source_beat = u_dut.u_fill_pair.permit_source_beat;
    for (genvar l = 0; l < 2; ++l) begin : g_lease_observe
        assign slot_aw_fire[l] = u_dut.u_fill_pair.g_slot[l].u_fill.aw_fire;
        assign slot_w_fire[l] = u_dut.u_fill_pair.g_slot[l].u_fill.w_fire;
        assign slot_b_fire[l] = u_dut.u_fill_pair.g_slot[l].u_fill.b_fire;
        assign slot_guard_req_fire[l] = u_dut.u_fill_pair.g_slot[l].u_fill.fill_req_fire;
        assign slot_guard_rsp_fire[l] = u_dut.u_fill_pair.g_slot[l].u_fill.fill_rsp_fire;
    end
    for (genvar x = 0; x < 2; ++x) begin : g_exchange_observe
        for (genvar y = 0; y < 2; ++y) begin : g_stage
            assign exchange_stage_beat[x][y] = u_dut.exchange_req_beat[x][y];
            assign exchange_stage_tag[x][y] = u_dut.exchange_req_tag[x][y];
            assign exchange_stage_strobe[x][y] = u_dut.exchange_req_strobe[x][y];
        end
"""
    for fld in ("req_valid","req_ready","rsp_valid","rsp_ready","req_op","rsp_op",
                "req_beat","req_tag","rsp_tag","req_data","rsp_data","req_strobe",
                "rsp_corrected","rsp_error"):
        new_observers+=f"        assign exchange_{fld}[x] = u_dut.exchange_{fld}[x][0];\n"
    new_observers+="    end\n"
    return (
     (OLD.encode(),NEW.encode(),2),
     (old_ports,new_ports.encode(),1),
     (b"        .span_pool_disjoint, .exchange_filter_protocol_fault,\n",
      b"        .span_pool_disjoint, .fill_pair_configuration_ok, .fill_common_protocol_fault,\n"
      b"        .bulk_aw_active, .bulk_aw_window, .exchange_filter_protocol_fault,\n"
      b"        .exchange_fill_capture, .exchange_deny_capture, .exchange_filter_idle,\n",1),
     (old_observers,new_observers.encode(),1),
    )


def apply(raw: bytes, edits, reverse=False):
    for a,b,repeats in reversed(edits) if reverse else edits:
        x,y=(b,a) if reverse else (a,b)
        if raw.count(x)!=repeats:
            raise ValueError(f"bad exact board anchor {x[:65]!r}")
        raw=raw.replace(x,y)
    return raw


def main() -> int:
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path);p.add_argument("out",type=Path)
    a=p.parse_args()
    if a.source.name!="tb_"+OLD+".sv" or not a.source.is_file() or a.source.is_symlink():
        raise ValueError("expected exact regular original board")
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=INPUT_SHA256:
        raise ValueError("wrong original board bytes")
    edits=plan(raw)
    board=apply(raw,edits)
    if sha256(board).hexdigest()!=OUTPUT_SHA256 or apply(board,edits,True)!=raw:
        raise ValueError("projected paired board or restoration mismatch")
    a.out.mkdir()
    f=a.out/("tb_"+NEW+".sv")
    with f.open("xb") as fd:
        fd.write(board)
    print(OUTPUT_SHA256,f.name,len(board))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
