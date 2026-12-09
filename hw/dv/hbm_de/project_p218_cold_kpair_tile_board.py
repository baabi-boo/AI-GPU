#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Attach the test harness to the actual product tile, with passive probes only."""
import argparse
from hashlib import sha256
from pathlib import Path
import re

PIN="58a72c9bc5edff60d2a042ad1dc7d333f53701fd00a7136c44944ccf3c56e7cb"
REMOVE=set("""source_terminal_allow gzip_terminal_allow record_terminal_allow store_terminal_allow
tile_gate write_store_terminal_allow readback_terminal_allow ld_terminal_allow array_terminal_allow
cfg_terminal_allow read_terminal_allow write_terminal_allow p212_close_cfg_terminal_allow
verify_cfg_allow verify_data_allow auth_base auth_end export_cmd_dst verify_cmd_dst""".split())
FROM_TILE=r"""    VX_dxa_v2_guarded_cold_kpair_tile #(
        .ALLOW_VERIFIED_READ_ERROR_CLOSE(1'b1),
        .ALLOW_EXPORT_WRITE_MEDIA_CLOSE(1'b1)
    ) u_tile (
        .clk, .reset, .allocation_live, .phy_platform_ready(cold_platform_ready), .boot_start_valid,
        .boot_start_ready, .boot_start_id, .boot_data_valid, .boot_data_ready, .boot_data_id, .boot_data_addr,
        .boot_data, .boot_next_addr, .boot_rsp_valid, .boot_rsp_ready, .boot_rsp_id, .boot_rsp_status,
        .boot_rsp_committed_beats, .boot_rsp_verified_beats, .boot_rsp_fault_addr_valid, .boot_rsp_fault_addr,
        .source_open, .prepare_valid(alloc_valid), .prepare_ready(alloc_ready), .prepare_id(alloc_id),
        .prepare_rsp_valid(alloc_rsp_valid), .prepare_rsp_ready(alloc_rsp_ready),
        .prepare_rsp_id(alloc_rsp_id), .prepare_rsp_status(alloc_status),
        .prepare_rsp_stock_seen(alloc_stock_seen), .prepare_rsp_alloc_status(p216_alloc_status_t),
        .prepare_rsp_query_status(p216_query_status_t), .import_valid, .import_ready, .import_tag,
        .import_epoch, .import_base, .import_bytes, .result_valid, .result_ready, .result_tag, .result_epoch,
        .result_status, .result_de_status, .result_de_paid, .result_gzip_status, .result_raw_error,
        .result_source_prefix_corrected, .result_tmem_paid, .result_row_qualified,
        .result_tmem_status(result_tmem_status_t), .result_write_mask, .published, .published_epoch,
        .compute_valid, .compute_ready, .compute_epoch, .compute_desc_id, .write_rsp_valid, .write_rsp_ready,
        .write_rsp_epoch, .write_rsp_desc_id, .write_rsp_status, .write_rsp_tile_paid, .write_rsp_tile_status,
        .write_rsp_tile_flags(write_rsp_tile_flags_t), .write_rsp_tile_ld_paid,
        .write_rsp_tile_ld_status(write_rsp_tile_ld_status_t), .write_rsp_tile_ld_ecc_ce,
        .write_rsp_tile_ld_ecc_ue, .write_rsp_tile_uop_paid, .write_rsp_tile_array_paid, .write_rsp_st_paid,
        .write_rsp_st_status(write_rsp_st_status_t), .write_rsp_write_mask, .auth_valid, .auth_ready,
        .auth_epoch, .auth_rsp_valid, .auth_rsp_ready, .auth_rsp_epoch, .auth_rsp_tag, .auth_rsp_status,
        .auth_rsp_cfg_paid, .auth_rsp_cfg_status, .dest_grant_live, .export_cmd_valid, .export_cmd_ready,
        .export_cmd_epoch, .export_cmd_desc_id, .export_cmd_tag, .export_rsp_valid, .export_rsp_ready,
        .export_rsp_epoch, .export_rsp_desc_id, .export_rsp_tag, .export_rsp_dst, .export_rsp_status,
        .export_rsp_verified_bytes, .export_rsp_read_paid, .export_rsp_read_status, .export_rsp_ld_paid,
        .export_rsp_ld_status(export_rsp_ld_status_t), .export_rsp_ld_lane_mask, .export_rsp_ld_ecc_ce,
        .export_rsp_ld_ecc_ue, .export_rsp_write_paid, .export_rsp_write_status, .export_rsp_write_error,
        .export_rsp_write_corrected, .write_close_complete(p212_close_complete), .verify_cmd_valid,
        .verify_cmd_ready, .verify_cmd_epoch, .verify_cmd_desc_id, .verify_cmd_export_tag, .verify_cmd_tag,
        .verify_rsp_valid, .verify_rsp_ready, .verify_rsp_epoch, .verify_rsp_desc_id, .verify_rsp_export_tag,
        .verify_rsp_tag, .verify_rsp_dst, .verify_rsp_status, .verify_rsp_verified_bytes,
        .verify_rsp_cfg_paid, .verify_rsp_cfg_status, .verify_rsp_read_paid, .verify_rsp_read_status,
        .verify_rsp_read_error, .verify_rsp_read_corrected, .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op,
        .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid,
        .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error, .protocol_fault(model_fault)
    );

"""
COLD="""boot_mount_fire boot_mounted boot_quarantined boot_protocol_fault boot_guard_active
source_prepared native_debt_clear phy_witness_fault""".split()
TMEM={"st_req":"tile_store_t","st_ack":"tile_store_ack_t","full_write_commit":"tile_full_commit_t",
      "ld_req":"tile_load_t","ld_rsp":"tile_load_rsp_t"}
TMEM_WIRES="""st_req_valid st_req_ready st_ack_valid st_ack_ready ld_valid ld_ready ld_rsp_valid ld_rsp_ready""".split()
SERVICE="""import_busy import_parked import_protocol_fault compute_busy compute_parked compute_protocol_fault
retirement_busy retirement_parked retirement_protocol_fault grant_protocol_fault export_busy export_parked
export_protocol_fault write_retired result_access route_fault write_destination_route readback_destination_route
verify_busy verify_parked""".split()
RENAMED={"p212_close_cfg_busy":"write_close_busy","p212_close_identity_fault":"close_identity_fault",
         "verify_fault":"verify_protocol_fault"}


def project(s):
    first=s.index("\n);")
    header=s[:first]
    out=[]
    dropped=set()
    for line in header.splitlines():
        if not line.lstrip().startswith("input ") or not set(re.findall(r"\b\w+\b",line))&REMOVE:
            out.append(line)
            continue
        pattern=re.search(r"([A-Za-z_]\w*(?:, +[A-Za-z_]\w*)*),$",line)
        if not pattern:
            raise ValueError("unexpected prior input declaration")
        names=pattern.group(1).split(", ")
        dropped.update(set(names)&REMOVE)
        keep=[n for n in names if n not in REMOVE]
        if keep:
            out.append(line[:pattern.start()]+", ".join(keep)+",")
    if dropped!=REMOVE:
        raise ValueError("production boundary still exposes a test-only or fixed input")
    body=s[first+1:]
    kept_types=body[body.index("    tmem_status_e p216_alloc_status_t"):body.index("    wire bounds_fault")]
    kept_assign=body[body.index("    assign p216_alloc_status"):body.index("    VX_hbm3e_guarded_top")]
    kept_assign,n=re.subn(r"(?m)^    assign model_fault=[^;]+;\n","",kept_assign)
    if n!=1:
        raise ValueError("unexpected prior aggregate diagnostic")
    lease_mon=body[body.index("    assign p216_stock_valid"):body.index("    wire import_job_valid")]
    cold_mon=body[body.index("    assign {c4_req_valid"):body.index("    VX_dxa_v2_guarded_kpair_export_service")]
    old_mon=body[body.index("    assign p212_close_cfg_pay"):]
    monitors=lease_mon+cold_mon+old_mon
    paths={"u_service":"u_tile.u_export_service","u_stock":"u_tile.u_stock","u_memory":"u_tile.u_memory"}
    monitors=re.sub(r"\b(?:u_service|u_stock|u_memory)(?=\.)",lambda m:paths[m.group()],monitors)
    monitors=re.sub(r"(?<![.\w])guard_(?:req|rsp)_\w+(?=\[)",lambda m:"u_tile."+m.group(),monitors)
    monitors=re.sub(r"(?<![.\w])(?:st_req|st_ack|full_write_commit|ld_req|ld_rsp)(?=\.)",lambda m:"u_tile."+m.group(),monitors)
    alias="".join(f"    assign {port} = u_tile.u_cold.{port};\n" for port in COLD)
    alias+="".join(f"    assign {port} = u_tile.{port};\n" for port in (
        "cold_protocol_fault","cold_import_identity_fault"))
    alias+="    assign p216_lease_fault = u_tile.lease_protocol_fault;\n"
    alias+="".join(f"    assign {port} = u_tile.{port};\n" for port in TMEM_WIRES)
    alias+="".join(f"    assign {port} = u_tile.u_export_service.{port};\n" for port in SERVICE)
    alias+="".join(f"    assign {port} = u_tile.u_export_service.{target};\n" for port,target in RENAMED.items())
    return "\n".join(out)+"\n);\n"+kept_types+"\n"+kept_assign+FROM_TILE+alias+"\n"+monitors


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:
        raise ValueError("expected exact P217 hold-rich board")
    with a.out.open("x") as f:
        f.write(project(raw.decode()))


if __name__=="__main__":
    main()
