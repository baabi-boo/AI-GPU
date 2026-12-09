#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Create byte-locked opt-in cold-source views of the frozen job composition."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--tensor-job-source", required=True, type=Path)
parser.add_argument("--result-export-source", required=True, type=Path)
parser.add_argument("--out-dir", required=True, type=Path)
args = parser.parse_args()
out = args.out_dir
if out.exists() or out.is_symlink():
    parser.error("output directory must be new")
for source in (args.tensor_job_source,args.result_export_source):
    if source.is_symlink() or not source.is_file() or source.resolve(strict=True) != source:
        parser.error("supply exact canonical absolute source files")
N148="VX_dxa_v2_guarded_tensor_job_top"
N147="VX_dxa_v2_guarded_gzip_tmem_i32_result_export_top"
P149="VX_dxa_v2_guarded_tensor_job_cold_top"
P147X="VX_dxa_v2_guarded_gzip_tmem_i32_result_export_cold_path"
base={
    N148:"20b409048fe326b7b525dc3d3fdc3336f2fe4f20c5ed00128d50ef0ce6150e8a",
    N147:"af20d7ba35487009895443f6f3ad1269943c0c4ee13739e9aa1fbada8ace7bcd",
}

sources={N148:args.tensor_job_source,N147:args.result_export_source}
expected={
    P149:"77a771d7a425a9298fb8c0bab8c9647a235fb59145325eece4e32ccd09d17273",
    P147X:"9bcdd15caf7cdf2f3eec5c1442a964bc8bb99fcef3aadb74c22ced3b0388659e",
}
for name,path in sources.items():
    if sha256(path.read_bytes()).hexdigest()!=base[name]:
        parser.error(f"frozen source changed: {name}")
out.mkdir()

PORTS="""    input wire phy_platform_ready,
    input wire boot_start_valid,
    output wire boot_start_ready,
    input wire [31:0] boot_start_id,
    input wire boot_data_valid,
    output wire boot_data_ready,
    input wire [31:0] boot_data_id,
    input wire [31:0] boot_data_addr,
    input wire [511:0] boot_data,
    output wire [31:0] boot_next_addr,
    output wire boot_rsp_valid,
    input wire boot_rsp_ready,
    output wire [31:0] boot_rsp_id,
    output wire [3:0] boot_rsp_status,
    output wire [7:0] boot_rsp_committed_beats,
    output wire [7:0] boot_rsp_verified_beats,
    output wire boot_rsp_fault_addr_valid,
    output wire [31:0] boot_rsp_fault_addr,
    output wire boot_mount_fire,
    output wire boot_mounted,
    output wire boot_quarantined,
    output wire boot_protocol_fault,
    output wire boot_guard_active,
    output wire [1:0] phy_witness_fault,
    output wire native_debt_clear,
    output wire source_prepared,
    output wire source_open,
"""
PINS=[line.strip().rstrip(",").split()[-1] for line in PORTS.splitlines()]
BIND="".join(f"        .{n:<28} ({n}),\n" for n in PINS)
NATIVE=("phy_cmd_valid","phy_cmd_ready","phy_cmd_op","phy_cmd_token","phy_cpl_valid","phy_cpl_ready","phy_cpl_token")
GUARD={"guard_req_valid":"guard_req_valid","guard_req_ready":"guard_req_ready","guard_req_op":"req_op",
      "guard_req_beat":"req_beat","guard_req_tag":"req_tag","guard_req_data":"req_data","guard_req_strobe":"req_strobe",
      "guard_rsp_valid":"guard_rsp_valid","guard_rsp_ready":"guard_rsp_ready","guard_rsp_op":"rsp_op",
      "guard_rsp_tag":"rsp_tag_native","guard_rsp_data":"rsp_data_native",
      "guard_rsp_corrected":"guard_rsp_corrected","guard_rsp_error":"guard_rsp_error"}
outcomes={}
def project(name,target,edits):
    original=sources[name].read_bytes()
    assert sha256(original).hexdigest()==base[name],name
    old=original.decode("ascii")
    text=old
    for a,b in edits:
        assert text.count(a)==1,(name,a,text.count(a))
        text=text.replace(a,b,1)
    inv=text
    for a,b in reversed(edits):
        assert inv.count(b)==1,(name,b,inv.count(b))
        inv=inv.replace(b,a,1)
    assert inv==old
    targetp=out/(target+".sv");blob=text.encode("ascii")
    assert sha256(blob).hexdigest()==expected[target]
    with targetp.open("xb") as f:
        f.write(blob)
    outcomes[targetp.name]={"sha256":sha256(targetp.read_bytes()).hexdigest(),"old":base[name],"edits":len(edits),"inverted":True}

edit148=[
    ("module "+N148,"module "+P149),
    ("    input logic desc_valid,\n",PORTS+"    input logic desc_valid,\n"),
    ("    logic job_protocol_fault;","    logic job_protocol_fault;\n    wire cold_source_fault;\n"
        "    wire desc_to_job_ready;\n    wire desc_to_job_valid;\n\n"
        "    // Forward only an atomic fresh descriptor admission. P148's\n"
        "    // descriptor READY is independent of its candidate VALID; no\n"
        "    // cold offer is presented internally while that gate is closed.\n"
        "    assign desc_ready = source_open && desc_to_job_ready;\n"
        "    assign desc_to_job_valid = (desc_valid === 1'b1) && desc_ready;"),
    ("    assign protocol_fault = job_protocol_fault || pipeline_protocol_fault;",
     "    assign protocol_fault = job_protocol_fault || pipeline_protocol_fault || cold_source_fault;"),
    ("        .pipeline_protocol_fault      (pipeline_protocol_fault),\n",
     "        .pipeline_protocol_fault      (pipeline_protocol_fault || cold_source_fault),\n"),
    ("        .desc_valid                   (desc_valid),\n","        .desc_valid                   (desc_to_job_valid),\n"),
    ("        .desc_ready                   (desc_ready),\n","        .desc_ready                   (desc_to_job_ready),\n"),
    ("    assert property (@(posedge clk) disable iff (reset)\n        !descriptor_published",
     "    assert property (@(posedge clk) disable iff (reset)\n"
     "        !source_open |-> !desc_to_job_valid && !desc_ready);\n"
     "    assert property (@(posedge clk) disable iff (reset)\n"
     "        boot_mount_fire |-> !desc_to_job_valid && !desc_ready);\n"
     "    assert property (@(posedge clk) disable iff (reset)\n"
     "        desc_to_job_valid |-> desc_to_job_ready && desc_valid);\n"
     "    assert property (@(posedge clk) disable iff (reset)\n        !descriptor_published"),
    (N147+" u_pipeline (",P147X+" u_pipeline (\n"+BIND+
       "        .cold_source_fault           (cold_source_fault),"),
]
edit147=[
    ("module "+N147,"module "+P147X),
    ("    input wire cmd_valid,\n",PORTS+"    output wire cold_source_fault,\n    input wire cmd_valid,\n"),
    ("    logic [2:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready, guard_rsp_corrected, guard_rsp_error;",
     "    logic [3:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready, guard_rsp_corrected, guard_rsp_error;"),
]
orig=sources[N147].read_text()
decls=[]
for line in orig.splitlines():
    if line.lstrip().startswith("logic") and line.endswith(" [3];"):
        keys=set(line.split("[3]")[0].replace(";","").replace(","," ").split())
        if keys & set(GUARD.values()):
            decls.append(line)
assert len(decls)==5 and sum(line.count(" [3]") for line in decls)==8,decls
edit147.extend((line,line.replace(" [3]"," [4]")) for line in decls)
edit147.extend([
    ("VX_hbm3e_guarded_top #(.CLIENTS(3)) u_guarded","VX_hbm3e_guarded_top #(.CLIENTS(4)) u_guarded"),
    ("    VX_hbm3e_axi_guarded_window_drain #","    // Cold upload is one more peer on the same stock beat guard.\n"
        "    VX_dxa_v2_guarded_tensor_cold_source_service u_cold (\n"
        "        .clk, .reset,\n"+BIND+
        "        .fabric_protocol_fault (shared_guard_fault || (|phy_protocol_fault) || (|refresh_overdue)),\n"
        "        .protocol_fault (cold_source_fault),\n"+
        "".join(f"        .{n},\n" for n in NATIVE)+
        ",\n".join(f"        .{k:<22} ({v}[3])" for k,v in GUARD.items())+
        "\n    );\n\n    VX_hbm3e_axi_guarded_window_drain #"),
])
project(N148,P149,edit148);project(N147,P147X,edit147)
print(json.dumps({"format_version":1,"inverse_verified":True,"artifacts":outcomes},sort_keys=True))
