#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build an isolated, reversible P185 observation/LSU routing projection."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

DV = Path("hw/rtl/dxa/v2")
HOST = DV / "VX_dxa_v2_b2_host_descriptor_queue.sv"
BANK = DV / "VX_dxa_v2_b2_banked_descriptor_queue.sv"
SIM = Path("sim/common/dxa_guarded")
TOP = SIM / "VX_dxa_guarded_sim_top.sv"
RUNNER_H = SIM / "dxa_guarded_sim_runner.h"
RUNNER_CPP = SIM / "dxa_guarded_sim_runner.cpp"
MAIN_CPP = SIM / "dxa_guarded_sim_main.cpp"
PINS = {
    HOST: "0d03d131a377b6eb97475b38f989786bc449412330b19acf81d88cd10d7e710e",
    BANK: "0215bf468915c3da19cfa66e9e877f78c6c4226cce5946260c3a09fa1fd00e3e",
    TOP: "b954b53ebad5c193a3cbef8ac871265eec732e2561f0019b6c5a4d84fb5bc8bf",
    RUNNER_H: "2e4db3ef45cd9074e5bf6b7d0523d38cd525f3479bbdfcee85002be1b8c38729",
    RUNNER_CPP: "367c8ceca254190f1f02c7e8b7450fa8332a6fa73f9bd324fb3bc9ad8836b82e",
    MAIN_CPP: "cfbc8e512a433ec5ade80373d112011c5c69d8b5cde805434a8a36831175c389",
}
PORTS = """    output wire p185_stage_fire,
    output wire [63:0] p185_stage_ticket,
    output wire [31:0] p185_stage_epoch,
    output wire [7:0] p185_stage_tag,
    output wire p185_stage_a_plain64,
"""
WIRES = """.p185_stage_fire,.p185_stage_ticket,.p185_stage_epoch,.p185_stage_tag,.p185_stage_a_plain64,"""
HOST_TAPS = """
    assign p185_stage_fire = stage_in_valid && stage_in_ready;
    assign p185_stage_ticket = stage_in_ticket;
    assign p185_stage_epoch = stage_in_epoch;
    assign p185_stage_tag = incoming.tag;
    assign p185_stage_a_plain64 = incoming.rank === 3'd1
        && incoming.elem_log2 === 2'd0 && incoming.shape[0] === 8'd64
        && incoming.extent[0] === 8'd64 && incoming.origin[0] === 9'sd0
        && incoming.strides[0] === 32'd1 && incoming.expected_bytes === 14'd64
        && incoming.swizzle === 2'd0 && incoming.im2col === 1'b0
        && incoming.decompress === 1'b0;
"""
TOP_PORTS = """    output wire p185_tile_valid,
    input wire p185_tile_ready,
    output wire [7:0] p185_tile_tag,
    output wire [1:0] p185_tile_status,
    output wire [3:0][3:0][31:0] p185_tile_data,
    output wire p185_tile_ld_paid,
    output wire [7:0] p185_store_mask,
    output wire p185_tile_published,
    output wire p185_snapshot_ls_take,
    output wire p185_snapshot_ls_pay,
    output wire p185_store_take,
    output wire p185_load_take,
    output wire p185_array_take,
    output wire p185_ineligible,
    output wire p185_failed,
"""
TOP_GUARD = """    wire p185_stage_fire, p185_stage_a_plain64;
    wire [63:0] p185_stage_ticket;
    wire [31:0] p185_stage_epoch;
    wire [7:0] p185_stage_tag;
"""
TOP_CHAIN = """    wire p185_start_valid, p185_start_ready;
    wire [63:0] p185_start_ticket;
    wire [31:0] p185_start_epoch;
    wire [7:0] p185_start_tag;
    wire p185_gate_fault;
    VX_dxa_v2_lmem64_compute_permit u_p185_permit (
        .clk,.reset,
        .stage_fire(p185_stage_fire),.stage_ticket(p185_stage_ticket),.stage_epoch(p185_stage_epoch),
        .stage_tag(p185_stage_tag),.stage_a_plain64(p185_stage_a_plain64),
        .completion_fire(completion_valid && completion_ready),.completion_ticket,.completion_epoch,
        .completion_tag,.completion_success,.completion_b0,.completion_b1,
        .completion_child(service_child_valid),.completion_ctas(service_cta_mask),
        .completion_notified(service_notified_mask),.completion_outcome(service_aggregate_outcome),
        .completion_status(service_aggregate_status),
        .completion_a_bytes(service_bytes[0]),.completion_b_bytes(service_bytes[1]),
        .completion_c_bytes(service_bytes[2]),.completion_lease_fault(service_lease_fault),
        .snapshot_valid(p185_start_valid),.snapshot_ready(p185_start_ready),
        .snapshot_ticket(p185_start_ticket),.snapshot_epoch(p185_start_epoch),.snapshot_tag(p185_start_tag),
        .ineligible(p185_ineligible),.protocol_fault(p185_gate_fault)
    );

    wire p185_req_valid, p185_req_ready, p185_rsp_valid, p185_rsp_ready;
    wire [6:0] p185_req_row;
    wire [7:0] p185_req_tag, p185_rsp_tag;
    wire [3:0] p185_rsp_mask;
    wire [255:0] p185_rsp_data;

    wire p185_snapshot_valid, p185_snapshot_ready, p185_snapshot_success, p185_snapshot_fault;
    wire [63:0] p185_snapshot_ticket;
    wire [31:0] p185_snapshot_epoch;
    wire [7:0] p185_snapshot_tag;
    wire [511:0] p185_snapshot_data;
    wire p185_backend_failed, p185_backend_fault;

    wire p185_cta0_owner, p185_host_open, p185_host_response, p185_lease_fault;
    wire p185_lease_start_valid, p185_lease_start_ready, p185_host_native_ready;
    VX_dxa_v2_lmem64_lsu_lease u_p185_cta0_lease (
        .clk,.reset,.acquire_valid(p185_start_valid),.acquire_ready(p185_start_ready),
        .snapshot_start_valid(p185_lease_start_valid),.snapshot_start_ready(p185_lease_start_ready),
        .snapshot_result_paid(p185_snapshot_valid && p185_snapshot_ready),
        .snapshot_owns(p185_cta0_owner),.host_req_valid(lsu_valid[0]),
        .host_native_ready(p185_host_native_ready),
        .host_response_paid(lsu_rsp_valid[0] && lsu_rsp_ready[0]),
        .host_request_open(p185_host_open),.host_response_owned(p185_host_response),
        .protocol_fault(p185_lease_fault)
    );

    VX_dxa_v2_cta_lmem64_snapshot_owner u_p185_snapshot (
        .clk,.reset,.start_valid(p185_lease_start_valid),.start_ready(p185_lease_start_ready),
        .start_ticket(p185_start_ticket),.start_epoch(p185_start_epoch),.start_tag(p185_start_tag),
        .lsu_req_valid(p185_req_valid),.lsu_req_ready(p185_req_ready),.lsu_req_row(p185_req_row),
        .lsu_req_tag(p185_req_tag),.lsu_rsp_valid(p185_rsp_valid),.lsu_rsp_ready(p185_rsp_ready),
        .lsu_rsp_tag(p185_rsp_tag),.lsu_rsp_mask(p185_rsp_mask),.lsu_rsp_data(p185_rsp_data),
        .result_valid(p185_snapshot_valid),.result_ready(p185_snapshot_ready),
        .result_success(p185_snapshot_success),.result_ticket(p185_snapshot_ticket),
        .result_epoch(p185_snapshot_epoch),.result_tag(p185_snapshot_tag),.result_data(p185_snapshot_data),
        .protocol_fault(p185_snapshot_fault)
    );

    VX_dxa_v2_lmem64_tmem_i8_backend u_p185_backend (
        .clk,.reset,.snapshot_valid(p185_snapshot_valid),.snapshot_ready(p185_snapshot_ready),
        .snapshot_success(p185_snapshot_success),.snapshot_ticket(p185_snapshot_ticket),
        .snapshot_epoch(p185_snapshot_epoch),.snapshot_tag(p185_snapshot_tag),.snapshot_data(p185_snapshot_data),
        .tile_valid(p185_tile_valid),.tile_ready(p185_tile_ready),.tile_tag(p185_tile_tag),
        .tile_status(p185_tile_status),.tile_data(p185_tile_data),.tile_ld_paid(p185_tile_ld_paid),
        .store_mask(p185_store_mask),.published(p185_tile_published),.store_take(p185_store_take),
        .load_take(p185_load_take),.array_take(p185_array_take),.failed(p185_backend_failed),
        .protocol_fault(p185_backend_fault)
    );
    assign p185_snapshot_ls_take = p185_req_valid && p185_req_ready;
    assign p185_snapshot_ls_pay = p185_rsp_valid && p185_rsp_ready;
    assign p185_failed = p185_gate_fault || p185_lease_fault || p185_snapshot_fault || p185_backend_failed || p185_backend_fault;

"""


def edits(path):
    if path == RUNNER_H:
        return [
            ("struct SimulationResult {\n", """struct TensorReceipt {
    unsigned lsu_take = 0, lsu_pay = 0, store_take = 0, load_take = 0, array_take = 0;
    unsigned b_held = 0;
    std::uint64_t a_paid_cycle = 0, b_paid_cycle = 0, first_snapshot_cycle = 0;
    bool paid = false, ld_paid = false, published = false, ineligible = false, failed = false;
    std::uint8_t tag = 0, status = 0, store_mask = 0;
    std::array<std::uint32_t,16> cells{};
};
struct SimulationResult {
    TensorReceipt tensor{};
"""),
        ]
    if path == RUNNER_CPP:
        return [
            ("    unsigned paid_payload_corrections_=0,paid_payload_guard_errors_=0;\n",
             """    unsigned paid_payload_corrections_=0,paid_payload_guard_errors_=0;
    TensorReceipt tensor_{};
    std::optional<std::array<std::uint64_t,22>> held_b_;
"""),
            ("        drive_host();\n        dut_.eval();\n", """        drive_host();
        dut_.eval();
        // Observe every live pin of the single original held B-slot report.
        // Decide READY and re-evaluate before sampling any other interface.
        const auto report_bits=[this]() -> std::array<std::uint64_t,22> {
            return {dut_.completion_ticket,dut_.completion_epoch,dut_.completion_tag,
                    dut_.completion_success,dut_.completion_b0,dut_.completion_b1,
                    dut_.service_publish_status,dut_.service_publish_committed_bytes,
                    dut_.service_fetch_valid,dut_.service_fetch_status,
                    dut_.service_fetch_meta_beats,dut_.service_fetch_corrected,
                    dut_.service_child_valid,dut_.service_cta_mask,dut_.service_notified_mask,
                    dut_.service_aggregate_outcome,dut_.service_aggregate_status,dut_.service_codec_status,
                    dut_.service_bytes[0],dut_.service_bytes[1],dut_.service_bytes[2],dut_.service_lease_fault};
        };
        if(dut_.completion_valid && dut_.completion_ticket==128 && !held_b_)
            held_b_=report_bits();
        if(held_b_ && tensor_.b_paid_cycle==0) {
            if(!dut_.completion_valid || report_bits()!=*held_b_)model_fault_=true;
            if(tensor_.b_held<4) {
                dut_.completion_ready=0;
                dut_.eval();
                if(!dut_.completion_valid || report_bits()!=*held_b_ ||
                   dut_.p185_snapshot_ls_take || dut_.p185_store_take || dut_.p185_tile_published ||
                   dut_.p185_load_take || dut_.p185_array_take || dut_.p185_tile_valid)
                    model_fault_=true;
                ++tensor_.b_held;
            }
        }
"""),
            ("        const auto events=capture_host();\n", """        if(dut_.p185_snapshot_ls_take) {
            if(tensor_.lsu_take==0)tensor_.first_snapshot_cycle=cycles_+1;
            if(tensor_.a_paid_cycle==0 || tensor_.b_paid_cycle==0)model_fault_=true;
            ++tensor_.lsu_take;
        }
        if(dut_.p185_snapshot_ls_pay)++tensor_.lsu_pay;
        if(dut_.p185_store_take)++tensor_.store_take;
        if(dut_.p185_load_take)++tensor_.load_take;
        if(dut_.p185_array_take)++tensor_.array_take;
        if(dut_.p185_tile_valid && dut_.p185_tile_ready) {
            if(tensor_.paid)model_fault_=true;
            tensor_.paid=true;
            tensor_.tag=dut_.p185_tile_tag;
            tensor_.status=dut_.p185_tile_status;
            tensor_.ld_paid=dut_.p185_tile_ld_paid;
            for(std::size_t i=0;i<tensor_.cells.size();++i)tensor_.cells[i]=dut_.p185_tile_data[i];
        }
        const auto events=capture_host();
        if(events.completion) {
            const auto ticket=events.completion->original.identity.ticket;
            if(ticket==64)tensor_.a_paid_cycle=cycles_+1;
            if(ticket==128)tensor_.b_paid_cycle=cycles_+1;
        }
"""),
            ("        dut_.clk=0; dut_.reset=1; dut_.stop_new=0;\n",
             "        dut_.clk=0; dut_.reset=1; dut_.stop_new=0; dut_.p185_tile_ready=1;\n"),
            ("        if(result.status==SimulationStatus::complete)copy_real_readback(result,jobs);\n",
             """        if(result.status==SimulationStatus::complete) {
            // The compound profile waits for the stock compute receipt
            // before the diagnostic host is allowed to issue its LSU reads.
            while(!tensor_.paid && !dut_.p185_ineligible && !dut_.p185_failed
                  && !model_fault_ && cycles_<cycle_limit)edge();
            if(dut_.p185_failed || (tensor_.paid && tensor_.status!=0))
                result.status=SimulationStatus::rejected;
            else if(!tensor_.paid && !dut_.p185_ineligible)
                result.status=SimulationStatus::cycle_limit;
        }
        if(result.status==SimulationStatus::complete)copy_real_readback(result,jobs);
        tensor_.published=dut_.p185_tile_published;
        tensor_.store_mask=dut_.p185_store_mask;
        tensor_.ineligible=dut_.p185_ineligible;
        tensor_.failed=dut_.p185_failed;
        result.tensor=tensor_;
"""),
        ]
    if path == MAIN_CPP:
        return [
            ('"Usage: dxa-guarded-sim-wide A.le128 A.payload B.le128 B.payload\\n"',
             '"Usage: dxa-guarded-tmem-sim A.le128 A.payload B.le128 B.payload\\n"'),
            ("        report(result);\n", """        report(result);
        const auto& tile=result.tensor;
        std::cout<<"TENSOR published="<<tile.published<<" ineligible="<<tile.ineligible
                 <<" failed="<<tile.failed<<" snapshot_take="<<tile.lsu_take<<" snapshot_pay="<<tile.lsu_pay
                 <<" st_take="<<tile.store_take<<" store_mask="<<unsigned(tile.store_mask)
                 <<" ld_take="<<tile.load_take<<" array_take="<<tile.array_take<<" paid="<<tile.paid
                 <<" b_held="<<tile.b_held<<" a_paid_cycle="<<tile.a_paid_cycle
                 <<" b_paid_cycle="<<tile.b_paid_cycle<<" first_snapshot_cycle="<<tile.first_snapshot_cycle;
        if(tile.paid) {
            std::cout<<" tag="<<unsigned(tile.tag)<<" status="<<unsigned(tile.status)
                     <<" ld_paid="<<tile.ld_paid<<" data=";
            for(std::size_t i=0;i<tile.cells.size();++i) {
                if(i!=0)std::cout<<',';
                std::cout<<std::hex<<std::setfill('0')<<std::setw(8)<<tile.cells[i];
            }
            std::cout<<std::dec;
        }
        std::cout<<'\\n';
"""),
        ]
    if path == HOST:
        return [
            ("    input wire clk,\n", PORTS + "    input wire clk,\n"),
            ("    stage_desc_t incoming;\n", "    stage_desc_t incoming;\n" + HOST_TAPS),
        ]
    if path == BANK:
        key = "    ) host (\n"
        return [
            ("    input wire clk,\n", PORTS + "    input wire clk,\n"),
            (key, key + "        " + WIRES + "\n"),
        ]
    key = "    ) queue (\n"
    gen = "    for (genvar c=0;c<3;++c) begin : g_cta\n"
    return [
        ("    input wire clk,\n", TOP_PORTS + "    input wire clk,\n"),
        ("    wire host_valid, host_ready;\n", "    wire host_valid, host_ready;\n" + TOP_GUARD),
        (key, key + "        " + WIRES + "\n"),
        (gen, TOP_CHAIN + gen + """        wire chain_owner = (c == 0) && p185_cta0_owner;
        wire host_open = (c != 0) || p185_host_open;
        wire host_owes_response = (c != 0) || p185_host_response;
        wire [6:0] selected_lsu_row = chain_owner ? p185_req_row : lsu_row;
"""),
        ("        assign port_lsu[0].req_valid = lsu_valid[c];\n",
         "        assign port_lsu[0].req_valid = chain_owner ? p185_req_valid : (host_open && lsu_valid[c]);\n"),
        ("        assign port_lsu[0].req_data.tag = lsu_tag;\n",
         "        assign port_lsu[0].req_data.tag = chain_owner ? p185_req_tag : lsu_tag;\n"),
        ("        assign lsu_ready[c] = port_lsu[0].req_ready;\n",
         "        assign lsu_ready[c] = host_open && port_lsu[0].req_ready;\n"),
        ("        assign lsu_rsp_valid[c] = port_lsu[0].rsp_valid;\n",
         "        assign lsu_rsp_valid[c] = host_owes_response && port_lsu[0].rsp_valid;\n"),
        ("        assign port_lsu[0].rsp_ready = lsu_rsp_ready[c];\n",
         """        assign port_lsu[0].rsp_ready = chain_owner ? p185_rsp_ready : (host_owes_response && lsu_rsp_ready[c]);
        if (c == 0) begin : g_p185_snapshot_cut
            assign p185_req_ready = chain_owner && port_lsu[0].req_ready;
            assign p185_host_native_ready = port_lsu[0].req_ready;
            assign p185_rsp_valid = chain_owner && port_lsu[0].rsp_valid;
            assign p185_rsp_tag = port_lsu[0].rsp_data.tag;
            assign p185_rsp_mask = port_lsu[0].rsp_data.mask;
            assign p185_rsp_data = port_lsu[0].rsp_data.data;
        end
"""),
        ("            assign port_lsu[0].req_data.addr[bank] = {lsu_row,2'(bank)};\n",
         "            assign port_lsu[0].req_data.addr[bank] = {selected_lsu_row,2'(bank)};\n"),
    ]


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"ambiguous fixed projection role: {old[:75]!r}")
    return text.replace(old,new,1)


def digest(data):
    return sha256(data).hexdigest()


def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("--source-root",required=True,type=Path)
    p.add_argument("--out",required=True,type=Path)
    a=p.parse_args()
    src=a.source_root.resolve(strict=True)
    out=a.out.resolve()
    if out.is_relative_to(src):
        raise ValueError("projection output must be isolated from source")
    out.mkdir()
    receipts={}
    for role,expected in PINS.items():
        exact=(src/role).read_bytes()
        if digest(exact)!=expected:
            raise ValueError(f"unchanged stock source does not match: {role}")
        edited=exact.decode("utf-8")
        for old,new in edits(role):
            edited=replace_once(edited,old,new)
        restored=edited
        for old,new in reversed(edits(role)):
            restored=replace_once(restored,new,old)
        if restored.encode()!=exact:
            raise ValueError(f"projection not perfectly reversible: {role}")
        new=edited.encode()
        f=out/role;f.parent.mkdir(parents=True,exist_ok=True)
        with f.open("xb") as fd:fd.write(new)
        receipts[role.as_posix()]={"original_sha256":expected,"projected_sha256":digest(new)}
    with (out/"roles.json").open("x") as fd:
        json.dump(receipts,fd,sort_keys=True,indent=2)
        fd.write("\n")


if __name__=="__main__":
    main()
