#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compose the real paired metadata slices without legacy SF observations."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import json
import re

TOP="VX_p2_disjoint_clean_guarded_rs_soc_top"
SLICES="VX_p2_disjoint_clean_rs_slices_top"
NTOP="VX_p2_clean_paired_permission_guarded_rs_soc_top"
NSLICES="VX_p2_clean_paired_permission_rs_slices_top"
PINS={
 TOP:"d01905f77baf97ce4e90cacaeb2211969d315ebeffda453dc66c6290685cbb93",
 SLICES:"d75e5ac1f1cb73e39485c739a8be2daa89f0947d3b0b7f21da75fa1566b764f6",
}
PROVENANCE="""    output wire [1:0] rsp_storage_paid,
    output wire [1:0][3:0] rsp_storage_status,
    output wire [1:0] rsp_dir_paid,
    output wire [1:0][3:0] rsp_dir_status,
    output wire [1:0] directory_init_done,

"""
OLD_SIDEBAND=r"    output wire \[1:0\]\[2:0\] rsp_reason,\n[\s\S]*?    output wire moesi_dir_state_e \[1:0\] dir_obs_cur_dir_state_out,\n\n"
OLD_SETUP="""    wire [1:0] coherent_configuration_ok, coherent_busy, backend_busy, backend_parked;
    wire backend_configuration_ok;
    wire storage_admit = media_open && backend_configuration_ok && backing_windows_ok
        && !media_format_fault;
    assign configuration_ok = backend_configuration_ok && (&coherent_configuration_ok);
    assign slice_busy = coherent_busy | backend_busy;
    assign slice_parked = backend_parked | lane_protocol_fault | owner_protocol_fault | backing_protocol_fault;"""
NEW_SETUP="""    wire [1:0] coherent_configuration_ok, coherent_busy, coherent_parked;
    wire [1:0] backend_busy, backend_parked;
    wire backend_configuration_ok;
    wire storage_open = media_open && backend_configuration_ok && backing_windows_ok
        && !media_format_fault;
    wire [1:0] storage_fault = lane_protocol_fault | owner_protocol_fault | backing_protocol_fault;
    assign configuration_ok = backend_configuration_ok && (&coherent_configuration_ok);
    assign slice_busy = coherent_busy | backend_busy;
    assign slice_parked = coherent_parked | backend_parked | storage_fault | ~directory_init_done;"""
OLD_WIRING="""        VX_l2_coh_disjoint_clean_release_typed_slice_top #(
            .SLICE_ID(s), .TRUSTED_PARTITION(TRUSTED_PARTITIONS[s]),
            .WINDOW_BASE(WINDOW_BASE[s]), .WINDOW_END(WINDOW_END[s]), .REPL_WAY(2'd2)
        ) u_slice (
            .clk, .reset, .req_in(req_in[s]), .req_ready(req_ready[s]),
            .rsp_out(rsp_out[s]), .rsp_out_ready(rsp_out_ready[s]),
            .rsp_reason(rsp_reason[s]), .rsp_storage_valid(rsp_storage_valid[s]),
            .rsp_storage_status(rsp_storage_status[s]),
            .storage_admit, .storage_parked(slice_parked[s]),
            .configuration_ok(coherent_configuration_ok[s]), .profile_busy(coherent_busy[s]),
            .profile_protocol_fault(coherent_protocol_fault[s]),
            .ecc_status_out(ecc_status_out[s]), .perf_cnt_out(perf_cnt_out[s]),
            .dir_obs_upd_valid_out(dir_obs_upd_valid_out[s]), .dir_obs_upd_addr_out(dir_obs_upd_addr_out[s]),
            .dir_obs_prev_state_out(dir_obs_prev_state_out[s]), .dir_obs_new_entry_out(dir_obs_new_entry_out[s]),
            .dir_obs_cause_op_out(dir_obs_cause_op_out[s]), .dir_obs_cur_sharer_vec_out(dir_obs_cur_sharer_vec_out[s]),
            .dir_obs_cur_dir_state_out(dir_obs_cur_dir_state_out[s]),"""
NEW_WIRING="""        VX_l2_clean_paired_permission_slice #(
            .SLICE_INDEX(s), .TRUSTED_PARTITION(TRUSTED_PARTITIONS[s]),
            .WINDOW_BASE(WINDOW_BASE[s]), .WINDOW_END(WINDOW_END[s]), .STORAGE_REPL_WAY(2'd2)
        ) u_slice (
            .clk, .reset, .req_in(req_in[s]), .req_ready(req_ready[s]),
            .rsp_out(rsp_out[s]), .rsp_out_ready(rsp_out_ready[s]),
            .media_open(storage_open), .storage_configuration_ok(backend_configuration_ok),
            .storage_parked(backend_parked[s]), .storage_protocol_fault(storage_fault[s]),
            .configuration_ok(coherent_configuration_ok[s]), .init_done(directory_init_done[s]),
            .busy(coherent_busy[s]), .parked(coherent_parked[s]), .protocol_fault(coherent_protocol_fault[s]),
            .rsp_storage_paid(rsp_storage_paid[s]), .rsp_storage_status(rsp_storage_status[s]),
            .rsp_dir_paid(rsp_dir_paid[s]), .rsp_dir_status(rsp_dir_status[s]),"""
OLD_TOP_CHANNEL="""        .rsp_reason, .rsp_storage_valid, .rsp_storage_status, .coherent_protocol_fault,
        .ecc_status_out, .perf_cnt_out,
        .dir_obs_upd_valid_out, .dir_obs_upd_addr_out, .dir_obs_prev_state_out,
        .dir_obs_new_entry_out, .dir_obs_cause_op_out,
        .dir_obs_cur_sharer_vec_out, .dir_obs_cur_dir_state_out,"""
NEW_TOP_CHANNEL="""        .rsp_storage_paid, .rsp_storage_status, .rsp_dir_paid, .rsp_dir_status, .directory_init_done,
        .coherent_protocol_fault,"""
def edit(text,a,b):
    if text.count(a)!=1:raise ValueError("non-unique anchored mount role")
    return text.replace(a,b,1)
def project(old,leaf_text):
    key=old.stem; blob=old.read_bytes();pin=PINS[key]
    if sha256(blob).hexdigest()!=pin:raise ValueError("wrong P131 mount input")
    oldtext=blob.decode()
    portblock=re.findall(OLD_SIDEBAND,oldtext)
    if len(portblock)!=1:raise ValueError("wrong stock observer region shape")
    if key==TOP:
        new=NTOP
        e=(
         ("module "+TOP+" import","module "+new+" import"),
         ("// Optional disjoint lower/upper clean homes from either physical core, through",
          "// Optional independent paired clean permissions from either physical core, through"),
         (portblock[0],PROVENANCE),
         ("VX_p2_disjoint_clean_mesh_channel #(","VX_p2_clean_paired_sector_mesh_channel #("),
         ("VX_p2_disjoint_clean_rs_slices_top #(",NSLICES+" #("),
         (OLD_TOP_CHANNEL,NEW_TOP_CHANNEL),
        )
    else:
        new=NSLICES
        wrapped=NEW_WIRING
        # Only deliberate diagnostics may be unconnected; the status and
        # all stable data/ownership ports are wired explicitly above/below.
        start=leaf_text.index(") (")
        end=leaf_text.index("\n);",start)
        header=leaf_text[start:end]
        telemetry=re.findall(r"\b(ord_[A-Za-z0-9_]+|dir_cmd_[A-Za-z0-9_]+|dir_rsp_[A-Za-z0-9_]+|dir_parked)\b",header)
        if len(telemetry)<30 or len(set(telemetry))!=len(telemetry):
            raise ValueError("exact passive slice telemetry ports not identified")
        wrapped+="\n"+"\n".join(f"            `UNUSED_PIN ({x})," for x in telemetry)
        e=(
         ("module "+SLICES+" import","module "+new+" import"),
         ("// Opt-in disjoint clean typed slice mount behind the real P2 mesh.\n// Home 0 accepts the lower half only and home 1 accepts the upper half\n// only. Clean GETS and directory-only PUTS never alias the other half.",
          "// Optional real paired clean directory slices behind the actual P2 mesh.\n// Each physical home accepts either half in only its own whole-line window.\n// A clean PUTS uses permission metadata only, never the data path."),
         ('// There is no dirty or snoop service in this mount.\nmodule',
          '// There is no dirty or snoop service in this mount.\n`include "VX_platform.vh"\nmodule'),
         (portblock[0],PROVENANCE+"    output wire [1:0] coherent_protocol_fault,\n\n"),
         (OLD_SETUP,NEW_SETUP),
         (OLD_WIRING,wrapped),
         ("VX_p2_disjoint_clean_rs_storage_backend #(","VX_p2_clean_paired_rs_storage_backend #("),
        )
    changed=oldtext
    for a,b in e:changed=edit(changed,a,b)
    inverse=changed
    for a,b in reversed(e):inverse=edit(inverse,b,a)
    if inverse.encode()!=blob:raise ValueError("not inverse-exact")
    body=changed.encode()
    return new+".sv",body,{"input":pin,"output":sha256(body).hexdigest(),"sites":len(e),"inverse":True}
def main():
    p=ArgumentParser(allow_abbrev=False,description=__doc__)
    for name in ("top","slices","leaf","out-dir"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--check",action="store_true")
    a=p.parse_args()
    if (a.top.stem,a.slices.stem,a.leaf.stem)!=(TOP,SLICES,"VX_l2_clean_paired_permission_slice"):
        raise ValueError("incorrect exact roles")
    source=a.leaf.read_bytes()
    result=[project(path,source.decode()) for path in (a.top,a.slices)]
    if not a.check:a.out_dir.mkdir()
    for name,data,_ in result:
        path=a.out_dir/name
        if a.check:
            if path.read_bytes()!=data: raise ValueError("wrong exact projection")
        else:
            with path.open("xb") as f:f.write(data)
    print(json.dumps({"leaf":sha256(source).hexdigest(),**{name:stamp for name,_,stamp in result}},sort_keys=True))
if __name__=="__main__":
    main()
