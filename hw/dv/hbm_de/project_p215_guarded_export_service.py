#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Replace only the three testboard instances with the tracked export service."""
import argparse
from hashlib import sha256
from pathlib import Path
import re

SOURCE="5b7c21824e1600ba09cf2c8eae15b3edd41b5555a73d72853a612949c5190c54"
RECOGNIZED={'u_dut': ('u_service.u_export', 71), 'u_verify': ('u_service.u_verify', 13)}
MOUNT=r"""    VX_dxa_v2_guarded_kpair_export_service #(
        .ALLOW_VERIFIED_READ_ERROR_CLOSE(1'b1), .ALLOW_EXPORT_WRITE_MEDIA_CLOSE(1'b@)
    ) u_service (
        .clk, .reset, .allocation_live, .tmem_protocol_fault(bounds_fault || deadlock_fault),
        .memory_protocol_fault(backend_fault || (|phy_protocol_fault) || (|refresh_overdue)),
        .import_valid, .import_ready, .import_tag, .import_epoch, .import_base, .import_bytes,
        .import_window_base, .import_window_end, .source_terminal_allow, .gzip_terminal_allow,
        .record_terminal_allow, .store_terminal_allow, .result_valid, .result_ready, .result_tag,
        .result_epoch, .result_status, .result_de_status, .result_de_paid, .result_gzip_status,
        .result_raw_error, .result_source_prefix_corrected, .result_tmem_paid, .result_row_qualified,
        .result_tmem_status(result_tmem_status_t), .result_write_mask, .published, .published_epoch,
        .import_busy, .import_parked, .import_protocol_fault, .guard_req_valid, .guard_req_ready,
        .guard_req_op, .guard_req_beat, .guard_req_tag, .guard_req_data, .guard_req_strobe,
        .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op, .guard_rsp_tag, .guard_rsp_data,
        .guard_rsp_corrected, .guard_rsp_error, .guard_protocol_fault, .source_protocol_fault,
        .write_destination_route, .readback_destination_route, .route_fault, .st_req_valid,
        .st_req_ready, .st_req, .st_ack_valid, .st_ack_ready, .st_ack, .full_write_commit, .ld_valid,
        .ld_ready, .ld_req, .ld_rsp_valid, .ld_rsp_ready, .ld_rsp, .compute_valid, .compute_ready,
        .tile_terminal_allow(tile_gate), .write_store_terminal_allow, .readback_terminal_allow,
        .compute_epoch, .compute_desc_id, .ld_terminal_allow, .array_terminal_allow, .write_rsp_valid,
        .write_rsp_ready, .write_rsp_epoch, .write_rsp_desc_id, .write_rsp_status, .write_rsp_tile_paid,
        .write_rsp_tile_status, .write_rsp_tile_flags(write_rsp_tile_flags_t), .write_rsp_tile_ld_paid,
        .write_rsp_tile_ld_status(write_rsp_tile_ld_status_t), .write_rsp_tile_ld_ecc_ce,
        .write_rsp_tile_ld_ecc_ue, .write_rsp_tile_uop_paid, .write_rsp_tile_array_paid,
        .write_rsp_st_paid, .write_rsp_st_status(write_rsp_st_status_t), .write_rsp_write_mask,
        .write_retired, .result_access, .compute_busy, .compute_parked, .compute_protocol_fault,
        .retirement_busy, .retirement_parked, .retirement_protocol_fault, .auth_valid, .auth_ready,
        .auth_epoch, .auth_base, .auth_end, .cfg_terminal_allow, .auth_rsp_valid, .auth_rsp_ready,
        .auth_rsp_epoch, .auth_rsp_tag, .auth_rsp_status, .auth_rsp_cfg_paid, .auth_rsp_cfg_status,
        .dest_grant_live, .grant_protocol_fault, .export_cmd_valid, .export_cmd_ready,
        .export_cmd_epoch, .export_cmd_desc_id, .export_cmd_tag, .export_cmd_dst, .read_terminal_allow,
        .write_terminal_allow, .export_rsp_valid, .export_rsp_ready, .export_rsp_epoch,
        .export_rsp_desc_id, .export_rsp_tag, .export_rsp_dst, .export_rsp_status,
        .export_rsp_verified_bytes, .export_rsp_read_paid, .export_rsp_read_status, .export_rsp_ld_paid,
        .export_rsp_ld_status(export_rsp_ld_status_t), .export_rsp_ld_lane_mask, .export_rsp_ld_ecc_ce,
        .export_rsp_ld_ecc_ue, .export_rsp_write_paid, .export_rsp_write_status,
        .export_rsp_write_error, .export_rsp_write_corrected, .export_busy, .export_parked,
        .export_protocol_fault, .write_close_terminal_allow(p212_close_cfg_terminal_allow),
        .write_close_busy(p212_close_cfg_busy), .write_close_complete(p212_close_complete),
        .close_identity_fault(p212_close_identity_fault), .verify_cmd_valid, .verify_cmd_ready,
        .verify_cmd_epoch, .verify_cmd_desc_id, .verify_cmd_export_tag, .verify_cmd_tag,
        .verify_cmd_dst, .verify_cfg_terminal_allow(verify_cfg_allow),
        .verify_read_terminal_allow(verify_data_allow), .verify_rsp_valid, .verify_rsp_ready,
        .verify_rsp_epoch, .verify_rsp_desc_id, .verify_rsp_export_tag, .verify_rsp_tag,
        .verify_rsp_dst, .verify_rsp_status, .verify_rsp_verified_bytes, .verify_rsp_cfg_paid,
        .verify_rsp_cfg_status, .verify_rsp_read_paid, .verify_rsp_read_status, .verify_rsp_read_error,
        .verify_rsp_read_corrected, .verify_busy, .verify_parked, .verify_protocol_fault(verify_fault)
    );
    assign p212_close_cfg_pay = u_service.write_close_cfg_pay;
    assign p212_write_close_seen = u_service.write_close_seen;

"""


def project(raw,enable_media):
    if sha256(raw).hexdigest()!=SOURCE:
        raise ValueError("expected exact P214 mounted board")
    board=raw.decode()
    start=board.index("    wire p212_close_valid,")
    c2=board.index("    assign {p212_c2_active",start)
    verify=board.index("    VX_dxa_v2_guarded_kpair_result_verify_core",c2)
    c3=board.index("    assign {p211_cfg_enable",verify)
    prefix=board[:start]
    monitors=board[c2:verify]+board[c3:]
    for name,(path,count) in RECOGNIZED.items():
        monitors,n=re.subn(r"\b"+name+r"(?=\.)",path,monitors)
        if n!=count:
            raise ValueError("unexpected original passive monitor count for "+name)
    return prefix+MOUNT.replace("@",str(int(enable_media)))+monitors


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--default-write-media",action="store_true")
    a=p.parse_args()
    with a.out.open("x") as f:
        f.write(project(a.source.read_bytes(),not a.default_write_media))


if __name__=="__main__":
    main()
