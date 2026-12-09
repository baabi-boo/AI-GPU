#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Give the original scoped POST owner a checked successor rearm."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="f10ef052c0a5c55c5e6cc0462de9ae28927ae558e650115493d418a07d8744f5"

def project(s):
    def one(a,b):
        nonlocal s
        if s.count(a)!=1:raise ValueError(f"unbound P197 rearm role {a!r}")
        z=s.replace(a,b,1)
        if z.count(b)!=1 or z.replace(b,a,1)!=s:raise ValueError("non-reversible board rearm")
        s=z
    one("    output wire scoped_actual_previous_routes_quiet, scoped_actual_original_activate,",
        """    output wire fifth_scope_armed, fifth_rearm_fire,
    output wire scoped_actual_previous_routes_quiet, scoped_actual_original_activate,""")
    one("    assign publish_ready = scoped_publish_ready && tick_scope && alloc_stage_allowed;",
        """    // Only fresh fifth intake waits for the actual same-owner rearm.
    // No downstream debt, host READY, held POST or memory reply is gated here.
    wire dynamic_fresh = (alloc_generation_count === 8'd5) ? fifth_scope_fresh_allowed
                        : (alloc_generation_count < 8'd5);
    assign publish_ready = scoped_publish_ready && tick_scope && alloc_stage_allowed && dynamic_fresh;""")
    one("        .ingest_valid(publish_valid && tick_scope && alloc_stage_allowed), .ingest_ready(scoped_publish_ready),",
        "        .ingest_valid(publish_valid && tick_scope && alloc_stage_allowed && dynamic_fresh), .ingest_ready(scoped_publish_ready),")
    one("    wire [63:0] fourth_req_base, fourth_req_first, fourth_req_last, fourth_granted_first, fourth_granted_last;",
        """    wire [63:0] fourth_req_base, fourth_req_first, fourth_req_last, fourth_granted_base,
                fourth_granted_first, fourth_granted_last;
    wire fifth_rearm_eligible,fifth_scope_fresh_allowed;""")
    one("""    wire fourth_owned_scope = (alloc_generation_count === 8'd4) && alloc_current_valid &&
        (page_epoch === alloc_current_epoch) && allocation_identity;""",
        """    wire fourth_owned_scope = ((alloc_generation_count === 8'd4) || (alloc_generation_count === 8'd5))
        && alloc_current_valid && (page_epoch === alloc_current_epoch) && allocation_identity;""")
    one("    wire safe_writer_transition = fourth_owned_scope && old_third_paid && warm_post_route &&",
        """    // The AXI-Lite mux can transition only once, on the real earlier scope.
    wire safe_writer_transition = (alloc_generation_count === 8'd4) && fourth_owned_scope && old_third_paid && warm_post_route &&""")
    one("    VX_dxa_v2_b2_scoped_post_owner fourth_post (",
        """    wire old_writer_rearm_quiet = writer_idle && !master_taken && !master_result_valid &&
        !warm_axil.awvalid && !warm_axil.wvalid && !warm_axil.bvalid && !third_req_valid &&
        !write_req_valid_p187 && !fourth_req_valid && !fourth_post_rsp_valid;
    VX_dxa_v2_b2_scoped_post_rearm_check exact_rearm_candidate (
        .reset,.independent_fault(handoff_fault || writer_fault || metadata_protocol_fault ||
                     ledger_protocol_fault || ledger_transport_fault || ledger_terminal_failed || fourth_post_fault),
        .physical_route(fourth_route && (alloc_generation_count === 8'd5)),.writer_quiet(old_writer_rearm_quiet),
        .old_paths_quiet(old_routes_quiet && !rotate_rsp_valid && !boot_rsp_valid),
        .granted_valid(fourth_post_host_allowed),.granted_epoch(fourth_granted_epoch),
        .granted_base(fourth_granted_base),.granted_first(fourth_granted_first),.granted_last(fourth_granted_last),
        .previous_valid(alloc_previous_valid),.previous_epoch(alloc_previous_epoch),
        .previous_base(alloc_previous_base),.previous_last(alloc_previous_last),
        .seal_valid(ledger_sealed),.seal_epoch(ledger_sealed_epoch),.seal_end(ledger_sealed_end_ticket),
        .activate_report_valid(alloc_last_report_valid),.activate_report_activated(alloc_last_report_activated),
        .activate_report_from_epoch(alloc_last_report_from_epoch),.activate_report_to_epoch(alloc_last_report_to_epoch),
        .activate_report_status(alloc_last_report_status),.activate_report_mask(alloc_last_report_paid_mask),
        .activate_report_revoke_paid(alloc_last_report_revoke_paid),
        .activate_report_install_paid(alloc_last_report_install_paid),
        .current_live(alloc_current_live),.reader_open(metadata_read_window_open),.current_identity(allocation_identity),
        .current_epoch(alloc_current_epoch),.current_base(alloc_current_base),
        .current_first(alloc_current_first),.current_last(alloc_current_last),
        .current_ingress_seen(ledger_ingress_seen),.current_stage_seen(ledger_stage_seen),
        .current_ingest_paid(ledger_ingest_paid),.current_dispatched(ledger_dispatched),
        .current_host_paid(ledger_host_paid),.current_retire_seen(ledger_retire_seen),.current_metadata_paid(ledger_metadata_paid),
        .stock_tail(fourth_actual_stock_tail),.staged_tail,.qualified_tail,.retired_tail,.slot_live,.dispatch_owed,.queue_busy,
        .rearm_eligible(fifth_rearm_eligible)
    );
    VX_dxa_v2_b2_scoped_post_owner fourth_post (""")
    one("        .page_active,.page_epoch,.scope_checked(fourth_checked_q),",
        """        .page_active,.page_epoch,.scope_checked(fourth_checked_q),
        .arm_required(alloc_generation_count === 8'd5),.rearm_eligible(fifth_rearm_eligible),
        .scope_armed(fifth_scope_armed),.scope_fresh_allowed(fifth_scope_fresh_allowed),.rearm_fire(fifth_rearm_fire),""")
    one("        .granted_first(fourth_granted_first),.granted_last(fourth_granted_last),",
        """        .granted_base(fourth_granted_base),
        .granted_first(fourth_granted_first),.granted_last(fourth_granted_last),""")
    return s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P197 fifth-stage board")
    with a.out.open("x") as f:f.write(project(raw.decode()))

if __name__=="__main__":
    main()
