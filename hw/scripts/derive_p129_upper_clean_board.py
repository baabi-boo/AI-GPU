#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Use the exact paired storage board with passive real mesh edge observers."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

OLD = "tb_p2_typed_coherent_rs_slice_top"
NEW = "tb_p2_upper_clean_guarded_rs_soc_top"
PIN = "052c4334a00c1cd73546b99b4861be1e49b8ca73f8d070b552643cc1466f6d6b"
EXTRA = """    input  VX_noc_pkg::noc_qos_cfg_t qos_cfg,
    output wire [1:0] core_busy,
    output wire [1:0] core_protocol_fault,
    output wire mesh_deadlock,
    output wire mesh_ecc_ue,
    output wire [31:0] accepted_local_hits,
    output wire [31:0] forwarded_remote,
    output wire unsupported_traffic,
    output wire [1:0] actual_guarded_issue,
    output wire [1:0] actual_mesh_req_in,
    output wire [1:0] actual_mesh_req_out,
    output wire [1:0] actual_slice_accept,
    output wire [1:0] actual_slice_response,
    output wire [1:0] actual_core_ejection,
    output wire [1:0] actual_public_payment,
    output wire [1:0] actual_saved_home,
"""
TAPS = """
    for (genvar n=0; n<2; ++n) begin : g_mesh_observer
        assign actual_guarded_issue[n] = u_dut.u_transport.guarded_req[n].valid
                                       && u_dut.u_transport.guarded_req_ready[n];
        assign actual_mesh_req_in[n] = u_dut.u_transport.tx_req[n].valid
                                     && u_dut.u_transport.tx_req_ready[n];
        assign actual_mesh_req_out[n] = u_dut.u_transport.rx_req[n].valid
                                      && u_dut.u_transport.rx_req_ready[n];
        assign actual_slice_accept[n] = u_dut.slice_req[n].valid && u_dut.slice_req_ready[n];
        assign actual_slice_response[n] = u_dut.slice_rsp[n].valid && u_dut.slice_rsp_ready[n];
        assign actual_core_ejection[n] = u_dut.u_transport.guarded_rsp[n].valid
                                      && u_dut.u_transport.guarded_rsp_ready[n];
        assign actual_public_payment[n] = packed_rsp_out[n].valid && rsp_out_ready[n];
        assign actual_saved_home[n] = u_dut.u_transport.u_admission.g_core[n].accepted_home_q;
    end
"""
def replace(s,b,a,expected=1):
    if s.count(b)!=expected:
        raise ValueError(f"expected {expected} exact board sites of {b!r}, got {s.count(b)}")
    return s.replace(b,a)

def project(raw):
    if sha256(raw).hexdigest()!=PIN:
        raise ValueError("wrong exact P118 stock storage board")
    s=raw.decode("utf-8")
    old_instance="    VX_p2_typed_coherent_rs_slice_top u_dut (\n        .clk, .reset, .req_in(packed_req_in), .req_ready,\n        .rsp_out(packed_rsp_out), .rsp_out_ready,"
    new_instance="""    VX_p2_upper_clean_guarded_rs_soc_top u_dut (
        .clk, .reset, .qos_cfg, .core_req(packed_req_in), .core_req_ready(req_ready),
        .core_rsp(packed_rsp_out), .core_rsp_ready(rsp_out_ready), .core_busy, .core_protocol_fault,
        .mesh_deadlock, .mesh_ecc_ue, `UNUSED_PIN (mesh_perf),
        .accepted_local_hits, .forwarded_remote, .unsupported_traffic,
""".rstrip("\n")
    head="    input wire [658:0] req_in [2],\n"
    count=s.count("u_dut.")
    plan=[
        ("module "+OLD+" (","module "+NEW+" (",1),
        (head,EXTRA+head,1),
        ("u_dut.","u_dut.u_coherent_slices.",count),
        (old_instance,new_instance,1),
        ("endmodule\n",TAPS+"endmodule\n",1),
    ]
    result=s
    for x,y,n in plan:
        result=replace(result,x,y,n)
    inverse=result
    for x,y,n in reversed(plan):
        inverse=replace(inverse,y,x,n)
    if inverse!=s:
        raise ValueError("can't restore exact old board")
    return result.encode("utf-8"),len(plan),count

if __name__=="__main__":
    parser=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("output",type=Path)
    a=parser.parse_args()
    if a.source.name!=OLD+".sv" or a.output.name!=NEW+".sv":
        raise ValueError("wrong exact board role")
    x,n,m=project(a.source.read_bytes())
    with a.output.open("xb") as f:
        f.write(x)
    print(json.dumps({"input":PIN,"output":sha256(x).hexdigest(),"inverse_sites":n,"moved_unchanged_storage_taps":m}))
