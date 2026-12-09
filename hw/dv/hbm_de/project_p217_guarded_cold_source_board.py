#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Attach a dedicated real cold-source guard client to the exact mounted board."""
import argparse
from hashlib import sha256
from pathlib import Path
import re

SOURCE="c8709f69d3b81715f515d69e9e94e0a65fa42fce93143b038d104beb046f4b5d"
GUARD_PINS=(
    "guard_req_valid","guard_req_ready","guard_req_op","guard_req_beat","guard_req_tag",
    "guard_req_data","guard_req_strobe","guard_rsp_valid","guard_rsp_ready","guard_rsp_op",
    "guard_rsp_tag","guard_rsp_data","guard_rsp_corrected","guard_rsp_error",
)
PUBLIC=r'''
    input wire cold_platform_ready,
    input wire boot_start_valid, boot_data_valid, boot_rsp_ready,
    output wire boot_start_ready, boot_data_ready, boot_rsp_valid,
    input wire [31:0] boot_start_id, boot_data_id, boot_data_addr,
    input wire [511:0] boot_data,
    output wire [31:0] boot_next_addr, boot_rsp_id, boot_rsp_fault_addr,
    output wire [3:0] boot_rsp_status,
    output wire [7:0] boot_rsp_committed_beats, boot_rsp_verified_beats,
    output wire boot_rsp_fault_addr_valid, boot_mount_fire, boot_mounted,
    output wire boot_quarantined, boot_protocol_fault, boot_guard_active,
    output wire source_prepared, source_open, cold_protocol_fault, cold_import_identity_fault,
    output wire native_debt_clear,
    output wire [1:0] phy_witness_fault,
    output wire c4_req_valid, c4_req_ready, c4_rsp_valid, c4_rsp_ready,
    output wire [1:0] c4_req_op, c4_rsp_op,
    output wire [24:0] c4_req_beat,
    output wire [7:0] c4_req_tag, c4_rsp_tag,
    output wire c4_rsp_error, c4_rsp_corrected,
'''


def one(s,before,after):
    if s.count(before)!=1:
        raise ValueError(f"expected one exact P216 board anchor: {before!r}")
    return s.replace(before,after,1)


def project(s):
    s=one(s,"    input wire clk, reset,","    input wire clk, reset,\n"+PUBLIC.rstrip())
    s=one(s,"    input wire [31:0] import_epoch, import_bytes, import_window_base, import_window_end,",
          "    input wire [31:0] import_epoch, import_bytes,")
    s,n=re.subn(r"(?m)^(    wire )\[3:0\]((?:\[[^\]]+\])? guard_(?:req|rsp)_[^;]+;)$",r"\g<1>[4:0]\2",s)
    if n!=7:
        raise ValueError("unexpected packed guard traffic declarations")
    for row in ("req_op [4], rsp_op [4]","req_beat [4]","req_tag [4], rsp_tag [4]",
                "req_data [4], rsp_data [4]","req_strobe [4]"):
        s=one(s,row,row.replace("[4]","[5]"))
    s=one(s,"for (genvar c=0;c<4;++c)","for (genvar c=0;c<5;++c)")
    s=one(s,"VX_hbm3e_guarded_top #(.CLIENTS(4),","VX_hbm3e_guarded_top #(.CLIENTS(5),")
    marker="    VX_dxa_v2_guarded_kpair_export_service #("
    s=one(s,marker,'''    wire import_job_valid, import_job_ready;
    wire [7:0] import_job_tag;
    wire [31:0] import_job_epoch, import_job_bytes, import_job_window_base, import_job_window_end;
    wire [47:0] import_job_base;

    VX_dxa_v2_guarded_tensor_cold_source_service u_cold (
        .clk, .reset, .phy_platform_ready(cold_platform_ready),
        .fabric_protocol_fault(backend_fault || (|phy_protocol_fault) || (|refresh_overdue)),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_token,
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,
        .boot_start_valid, .boot_start_ready, .boot_start_id,
        .boot_data_valid, .boot_data_ready, .boot_data_id, .boot_data_addr, .boot_data,
        .boot_next_addr, .boot_rsp_valid, .boot_rsp_ready, .boot_rsp_id, .boot_rsp_status,
        .boot_rsp_committed_beats, .boot_rsp_verified_beats, .boot_rsp_fault_addr_valid,
        .boot_rsp_fault_addr, .boot_mount_fire, .boot_mounted, .boot_quarantined,
        .boot_protocol_fault, .boot_guard_active, .phy_witness_fault, .native_debt_clear,
        .source_prepared, .source_open, .protocol_fault(cold_protocol_fault),
'''+"\n".join(f"        .{pin}({pin}[4])"+("," if i+1<len(GUARD_PINS) else "")
               for i,pin in enumerate(GUARD_PINS))+'''
    );
    VX_dxa_v2_guarded_cold_import_gate u_admission (
        .clk, .reset, .source_open, .source_protocol_fault(cold_protocol_fault),
        .boot_rsp_valid, .boot_rsp_ready, .boot_rsp_id, .boot_rsp_status,
        .boot_rsp_committed_beats, .boot_rsp_verified_beats, .boot_rsp_fault_addr_valid,
        .import_valid, .import_ready, .import_tag, .import_epoch, .import_bytes, .import_base,
        .job_valid(import_job_valid), .job_ready(import_job_ready),
        .job_tag(import_job_tag), .job_epoch(import_job_epoch), .job_bytes(import_job_bytes),
        .job_base(import_job_base), .job_window_base(import_job_window_base),
        .job_window_end(import_job_window_end), .identity_fault(cold_import_identity_fault)
    );
    assign {c4_req_valid,c4_req_ready,c4_req_op,c4_req_beat,c4_req_tag} =
        {guard_req_valid[4],guard_req_ready[4],guard_req_op[4],guard_req_beat[4],guard_req_tag[4]};
    assign {c4_rsp_valid,c4_rsp_ready,c4_rsp_op,c4_rsp_tag,c4_rsp_error,c4_rsp_corrected} =
        {guard_rsp_valid[4],guard_rsp_ready[4],guard_rsp_op[4],guard_rsp_tag[4],guard_rsp_error[4],guard_rsp_corrected[4]};

'''+marker)
    pos=s.index(marker)
    head,tail=s[:pos],s[pos:]
    tail=one(tail,".tmem_protocol_fault(bounds_fault || deadlock_fault || p216_lease_fault)",
        ".tmem_protocol_fault(bounds_fault || deadlock_fault || p216_lease_fault\n"
        "            || cold_protocol_fault || cold_import_identity_fault)")
    tail=one(tail,".memory_protocol_fault(backend_fault || (|phy_protocol_fault) || (|refresh_overdue))",
        ".memory_protocol_fault(backend_fault || (|phy_protocol_fault) || (|refresh_overdue))")
    tail=one(tail,'''.import_valid, .import_ready, .import_tag, .import_epoch, .import_base, .import_bytes,
        .import_window_base, .import_window_end,''',
        '''.import_valid(import_job_valid), .import_ready(import_job_ready), .import_tag(import_job_tag),
        .import_epoch(import_job_epoch), .import_base(import_job_base), .import_bytes(import_job_bytes),
        .import_window_base(import_job_window_base), .import_window_end(import_job_window_end),''')
    for pin in GUARD_PINS:
        tail=one(tail,"."+pin+",","."+pin+"("+pin+"[3:0]),")
    return head+tail


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=SOURCE:
        raise ValueError("expected immutable P216 stock endpoint board")
    with a.out.open("x") as output:
        output.write(project(raw.decode()))


if __name__=="__main__":
    main()
