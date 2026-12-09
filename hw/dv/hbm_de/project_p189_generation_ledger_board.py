#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Populate a passive generation ledger from exact stock accepted boundaries."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="de209eb87cb3b2cc4211d13c09ba6579c82561813be3fc36a578a054d469cdac"

def one(s,a,b):
    if s.count(a)!=1:raise ValueError(f"unbound board role {a!r}")
    result=s.replace(a,b,1)
    if result.count(b)!=1 or result.replace(b,a,1)!=s:raise ValueError("non-reversible splice")
    return result

def project(s):
    s=one(s,"    input wire warm_post_valid,\n","""    input wire fixture_hide_ledger_retire,
    output wire ledger_generation_fire,
    output wire ledger_booked,
    output wire [31:0] ledger_booked_epoch,
    output wire [63:0] ledger_booked_base,
    output wire [63:0] ledger_first_ticket,
    output wire [63:0] ledger_last_ticket,
    output wire ledger_drained,
    output wire ledger_sealed,
    output wire [31:0] ledger_sealed_epoch,
    output wire [63:0] ledger_sealed_end_ticket,
    output wire ledger_protocol_fault,
    output wire ledger_transport_fault,
    output wire ledger_terminal_failed,
    output wire [1:0] ledger_ingress_seen,
    output wire [1:0] ledger_stage_seen,
    output wire [1:0] ledger_ingest_paid,
    output wire [1:0] ledger_dispatched,
    output wire [1:0] ledger_host_paid,
    output wire [1:0] ledger_retire_seen,
    output wire [1:0][1:0] ledger_metadata_paid,
    input wire warm_post_valid,
""")
    return one(s,"    assign actual_dispatch_ticket = u_banked.host.queue.dispatch_ticket;\n","""    // Only observations. Not one output on this instance feeds back into
    // the original transport, five-channel interfaces or acceptance FSMs.
    // The fixture can withhold only the ledger copy of a genuine retire;
    // stock retirement itself remains connected exactly as in P188.
    assign ledger_generation_fire = u_banked.true_cold_activate || u_banked.rotate_activate_fire;
    wire [31:0] ledger_gen_from = u_banked.rotate_activate_fire ? rotate_rsp_from_epoch : '0;
    wire [31:0] ledger_gen_next = u_banked.rotate_activate_fire ? rotate_rsp_to_epoch
                                                               : u_banked.seed_rsp_epoch_internal;
    VX_dxa_v2_b2_generation_drain_ledger stock_generation_ledger (
        .clk, .reset, .independent_fault(metadata_protocol_fault || warm_post_fault),
        .generation_fire(ledger_generation_fire), .generation_from_epoch(ledger_gen_from),
        .generation_epoch(ledger_gen_next), .generation_base_ticket(retired_tail),
        .ingress_fire(publish_valid && publish_ready), .ingress_page_epoch(ingest_page_epoch),
        .ingress_ticket(stage_ticket), .ingress_epoch(stage_epoch), .ingress_tag(publish_tag),
        .meta_ar_valid(src_axi_arvalid), .meta_ar_ready(src_axi_arready),
        .meta_ar_addr(src_axi_araddr), .meta_ar_id(src_axi_arid), .meta_ar_len(src_axi_arlen),
        .meta_ar_size(src_axi_arsize), .meta_ar_burst(src_axi_arburst),
        .meta_r_valid(src_axi_rvalid), .meta_r_ready(src_axi_rready),
        .meta_r_id(src_axi_rid), .meta_r_last(src_axi_rlast), .meta_r_resp(src_axi_rresp),
        .stage_valid(u_banked.host.stage_in_valid), .stage_ready(u_banked.host.stage_in_ready),
        .stage_ticket(u_banked.host.stage_in_ticket), .stage_epoch(u_banked.host.stage_in_epoch),
        .stage_tag(u_banked.host.incoming.tag),
        .ingest_rsp_valid(ingress_report_valid), .ingest_rsp_ready(ingress_ready_to_report),
        .ingest_rsp_ticket(ingress_report_ticket), .ingest_rsp_epoch(ingress_report_epoch),
        .ingest_rsp_tag(ingress_report_tag), .ingest_rsp_status(ingress_report_status),
        .ingest_rsp_meta_beats(ingress_report_meta_beats), .ingest_rsp_stage_paid(ingress_report_stage_paid),
        .dispatch_valid(u_banked.host.queue.dispatch_valid), .dispatch_ready(u_banked.host.queue.dispatch_ready),
        .dispatch_ticket(u_banked.host.queue.dispatch_ticket), .dispatch_epoch(u_banked.host.queue.dispatch_epoch),
        .dispatch_tag(u_banked.host.queue.desc.tag),
        .host_valid(raw_host_valid), .host_ready(raw_host_ready),
        .host_ticket,.host_epoch,.host_tag(rsp_tag),.host_success,.host_first_bresp,.host_second_bresp,
        .host_lease_protocol_fault(rsp_lease_protocol_fault),
        .retire_fire(!fixture_hide_ledger_retire && u_banked.host.queue.retire_valid
                      && u_banked.host.queue.retire_ready),
        .retire_ticket(u_banked.host.queue.retire_ticket), .retire_epoch(u_banked.host.queue.retire_epoch),
        .staged_tail,.qualified_tail,.retired_tail,.slot_live,.dispatch_owed,.queue_busy,
        .booked(ledger_booked), .booked_epoch(ledger_booked_epoch), .booked_base(ledger_booked_base),
        .first_ticket(ledger_first_ticket), .last_ticket(ledger_last_ticket), .drained_now(ledger_drained),
        .sealed_valid(ledger_sealed), .sealed_epoch(ledger_sealed_epoch), .sealed_end_ticket(ledger_sealed_end_ticket),
        .protocol_fault(ledger_protocol_fault), .transport_fault(ledger_transport_fault),
        .terminal_failed(ledger_terminal_failed),
        .ingress_seen(ledger_ingress_seen), .stage_seen(ledger_stage_seen), .ingest_paid(ledger_ingest_paid),
        .dispatched(ledger_dispatched),.host_paid(ledger_host_paid),.retire_seen(ledger_retire_seen),
        .metadata_paid(ledger_metadata_paid)
    );
    assign actual_dispatch_ticket = u_banked.host.queue.dispatch_ticket;
""")

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P188 board")
    result=project(raw.decode())
    with a.out.open("x") as f:f.write(result)

if __name__=="__main__":
    main()
