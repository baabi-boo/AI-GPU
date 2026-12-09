#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Mount prospective allocation ahead of the original protected-page rotate."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="92cdbf114a4855d92c6a53149b4684b58f5f5cd057e7e3d658a4fef13e507940"

def one(s,a,b):
    if s.count(a)!=1:raise ValueError(f"unbound allocator projection {a!r}")
    z=s.replace(a,b,1)
    if z.count(b)!=1 or z.replace(b,a,1)!=s:raise ValueError("non-reversible allocator projection")
    return z

def project(s):
    s=one(s,"    input wire rotate_valid,\n","""    input wire [63:0] alloc_request_prior_end, alloc_request_meta_base, alloc_request_meta_end,
    output wire alloc_lower_valid, alloc_lower_ready, alloc_lower_fire,
    output wire [31:0] alloc_lower_from_epoch, alloc_lower_to_epoch,
    output wire alloc_current_valid, alloc_current_live, alloc_stage_allowed,
    output wire [31:0] alloc_current_epoch,
    output wire [63:0] alloc_current_base, alloc_current_first, alloc_current_last,
    output wire [7:0] alloc_generation_count,
    output wire alloc_prospective_valid,
    output wire [31:0] alloc_prospective_from_epoch, alloc_prospective_to_epoch,
    output wire [63:0] alloc_prospective_base, alloc_prospective_first, alloc_prospective_last,
    output wire alloc_previous_valid,
    output wire [31:0] alloc_previous_epoch,
    output wire [63:0] alloc_previous_base, alloc_previous_last,
    output wire alloc_last_report_valid, alloc_last_report_revoke_paid,
    output wire alloc_last_report_install_paid, alloc_last_report_activated,
    output wire [31:0] alloc_last_report_from_epoch, alloc_last_report_to_epoch,
    output wire [3:0] alloc_last_report_status, alloc_last_report_paid_mask,
    output wire alloc_protocol_fault, alloc_transport_fault,
    input wire rotate_valid,
""")
    s=one(s,"    assign publish_ready = scoped_publish_ready && tick_scope;\n",
              "    assign publish_ready = scoped_publish_ready && tick_scope && alloc_stage_allowed;\n")
    s=one(s,"        .ingest_valid(publish_valid && tick_scope),",
              "        .ingest_valid(publish_valid && tick_scope && alloc_stage_allowed),")
    s=one(s,"        .rotate_valid,.rotate_ready,.rotate_from_epoch,.rotate_to_epoch,",
              """        .rotate_valid(alloc_lower_valid),.rotate_ready(alloc_lower_ready),
        .rotate_from_epoch(alloc_lower_from_epoch),.rotate_to_epoch(alloc_lower_to_epoch),""")
    s=one(s,"    assign ledger_generation_fire =",
           """    assign alloc_lower_fire = alloc_lower_valid && alloc_lower_ready;
    // None of these observed lower/raw debts uses prospective request
    // readiness. All original report and RAW host sides remain untouched.
    // Sticky handoff proves prior cold LO128 and HI0 writes paid their
    // real B records. Public read-only CSR AR/R remains independent.
    wire old_routes_quiet = (warm_post_route === 1'b1)
        && !src_axi_arvalid && !src_axi_rvalid && !ingress_report_valid
        && !u_banked.host.stage_in_valid && !u_banked.host.queue.dispatch_valid && !raw_host_valid
        && !cmp_awvalid && !cmp_wvalid && !cmp_bvalid
        && !warm_post_stock_b_visible && !third_post_stock_b_visible
        && !warm_post_busy && !third_busy && writer_idle;
    VX_dxa_v2_b2_generation_window_allocator allocator (
        .clk,.reset,.independent_fault(metadata_protocol_fault || repeat_protocol_fault ||
             repeat_transport_fault || ledger_protocol_fault || ledger_transport_fault || ledger_terminal_failed ||
             warm_post_fault || third_episode_fault),
        .old_routes_quiet,.page_active,.read_window_open(metadata_read_window_open),.page_epoch,
        .cold_activate_fire(u_banked.true_cold_activate),.cold_rsp_valid(boot_rsp_valid),
        .cold_rsp_ready(boot_rsp_ready),.cold_rsp_epoch(boot_rsp_epoch),.cold_rsp_status(boot_rsp_status),
        .cold_rsp_paid_mask(boot_rsp_paid_mask),.cold_rsp_write_cfg_paid(boot_rsp_write_cfg_paid),
        .cold_rsp_read_cfg_paid(boot_rsp_read_cfg_paid),
        .ledger_booked,.ledger_booked_epoch,.ledger_booked_base,.ledger_first_ticket,.ledger_last_ticket,
        .ledger_drained_now(ledger_drained),.ledger_sealed_valid(ledger_sealed),
        .ledger_sealed_epoch,.ledger_sealed_end_ticket,.ledger_host_paid,.ledger_retire_seen,
        .staged_tail,.qualified_tail,.retired_tail,.slot_live,.dispatch_owed,.queue_busy,
        .request_valid(rotate_valid),.request_ready(rotate_ready),
        .request_from_epoch(rotate_from_epoch),.request_to_epoch(rotate_to_epoch),
        .request_prior_end(alloc_request_prior_end),.request_meta_base(alloc_request_meta_base),
        .request_meta_end(alloc_request_meta_end),
        .rotate_valid(alloc_lower_valid),.rotate_ready(alloc_lower_ready),
        .rotate_from_epoch(alloc_lower_from_epoch),.rotate_to_epoch(alloc_lower_to_epoch),
        .rotate_rsp_valid,.rotate_rsp_ready,.rotate_rsp_from_epoch,.rotate_rsp_to_epoch,
        .rotate_rsp_status,.rotate_rsp_paid_mask,.rotate_rsp_revoke_paid,.rotate_rsp_install_paid,
        .rotate_activate_fire(u_banked.rotate_activate_fire),
        .current_valid(alloc_current_valid),.current_live(alloc_current_live),.current_epoch(alloc_current_epoch),
        .current_base(alloc_current_base),.current_first(alloc_current_first),.current_last(alloc_current_last),
        .generation_count(alloc_generation_count),
        .prospective_valid(alloc_prospective_valid),.prospective_from_epoch(alloc_prospective_from_epoch),
        .prospective_to_epoch(alloc_prospective_to_epoch),.prospective_base(alloc_prospective_base),
        .prospective_first(alloc_prospective_first),.prospective_last(alloc_prospective_last),
        .previous_valid(alloc_previous_valid),.previous_epoch(alloc_previous_epoch),
        .previous_base(alloc_previous_base),.previous_last(alloc_previous_last),
        .last_report_valid(alloc_last_report_valid),.last_report_from_epoch(alloc_last_report_from_epoch),
        .last_report_to_epoch(alloc_last_report_to_epoch),.last_report_status(alloc_last_report_status),
        .last_report_paid_mask(alloc_last_report_paid_mask),.last_report_revoke_paid(alloc_last_report_revoke_paid),
        .last_report_install_paid(alloc_last_report_install_paid),.last_report_activated(alloc_last_report_activated),
        .protocol_fault(alloc_protocol_fault),.transport_fault(alloc_transport_fault),
        .stage_query_epoch(ingest_page_epoch),.stage_query_ticket(stage_ticket),.stage_query_allowed(alloc_stage_allowed)
    );
    assign ledger_generation_fire =""")
    return s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P192 mounted board")
    text=project(raw.decode())
    with a.out.open("x") as f:f.write(text)

if __name__=="__main__":
    main()
