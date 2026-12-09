#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Use one retained allocation across the original shared warm lifecycle."""
import argparse
from hashlib import sha256
from pathlib import Path

BANK_PIN="9170a453124eea8acdfcbe11ed0fbca26a3d60e5b9383e2f940faf7a505328b4"
BOARD_PIN="1702d7b265fc1cd0ac65ad4fde16535efee2e3092a9ebdb828a5f53bdaaa6bcf"

class Projection:
    def __init__(self,s): self.s=s
    def swap(self,a,b):
        if self.s.count(a)!=1: raise ValueError(f"unbound reusable board role {a!r}")
        z=self.s.replace(a,b,1)
        if b and (z.count(b)!=1 or z.replace(b,a,1)!=self.s):raise ValueError("irreversible board edit")
        self.s=z
    def region(self,first,last,b):
        if self.s.count(first)!=1 or self.s.count(last)!=1:raise ValueError("non-unique region boundary")
        i=self.s.index(first);j=self.s.index(last,i+len(first));self.swap(self.s[i:j],b)

def bank(s):
    p=Projection(s);r=p.swap
    p.region("    input wire ledger_booked, ledger_drained_now, ledger_sealed_valid,",
             "    input wire ingress_enabled,",
             """    input wire window_booked, window_drained, generation_offer,
    input wire [31:0] window_epoch,
    input wire [7:0] old_generation,
""")
    r("    wire [31:0] warm_start_epoch;\n",
      """    wire [31:0] warm_start_epoch, warm_start_old_epoch;
    wire [7:0] warm_start_install_tag, warm_start_write_base;
""")
    p.region("    wire repeat_first_activated, repeat_use_paid, true_repeat_take, first_activation_only_fire;",
             "    wire true_cold_activate =",
             """    wire first_activation_only_fire;
    wire before_first_warm = (old_generation === 8'd1);
    wire old_page_booked = before_first_warm ? (cold_page_booked && window_booked) : window_booked;
    wire old_page_drained = before_first_warm ? (cold_page_drained && window_drained) : window_drained;
    wire [31:0] old_page_epoch = before_first_warm ? cold_page_epoch : window_epoch;
""")
    r(".warm_seed_start_fire(warm_start_take && !repeat_first_activated)",
      ".warm_seed_start_fire(warm_start_take && before_first_warm)")
    r("""        .repeat_admit_gate(repeat_eligible),.repeat_activate_gate(repeat_use_paid),
        .true_repeat_take,.first_activation_only_fire,""",
      """        .generation_offer,.old_generation,.first_activation_only_fire,""")
    r("        .seed_start_epoch(warm_start_epoch),.seed_rsp_valid(is_warm_q && seed_rsp_valid_internal),",
      """        .seed_start_epoch(warm_start_epoch),.seed_start_old_epoch(warm_start_old_epoch),
        .seed_start_install_tag(warm_start_install_tag),.seed_start_write_base(warm_start_write_base),
        .seed_rsp_valid(is_warm_q && seed_rsp_valid_internal),""")
    p.region("    VX_dxa_v2_b2_repeat_metadata_admission repeat_admission (",
             "    VX_dxa_v2_b2_descriptor_media_seed_owner #(",
             "")
    r("        .warm_start_valid,.warm_start_ready,.warm_start_epoch,",
      """        .warm_start_valid,.warm_start_ready,.warm_start_epoch,.warm_start_old_epoch,
        .warm_start_install_tag,.warm_start_write_base,""")
    # Preserve the legacy first-warm witness as an explicit observation.
    r("    wire first_activation_only_fire;\n",
      "    wire first_activation_only_fire;\n    `UNUSED_VAR (first_activation_only_fire)\n")
    return p.s

def board(s):
    p=Projection(s);r=p.swap
    p.region("    // The ledger samples actual ingress acceptance.",
             "    wire handoff_fault, writer_fault",
             """    // Only current paid ownership authorizes new intake. The exact staged
    // frontier still requires first then second and rejects duplicates.
    wire tick_scope = alloc_current_valid &&
        (((staged_tail === alloc_current_base) && (stage_ticket === alloc_current_first)) ||
         ((staged_tail === alloc_current_first) && (stage_ticket === alloc_current_last)));
    wire scoped_publish_ready;
    assign publish_ready = scoped_publish_ready && tick_scope && alloc_stage_allowed;

    // Samples the settled P189 drain independently of the lower rotate.
    // Keep the original old scope while the reader is deliberately closed.
    logic generation_drained_sample_q;
    wire allocation_identity = alloc_current_valid && (ledger_booked === 1'b1) &&
        (ledger_booked_epoch === alloc_current_epoch) && (ledger_booked_base === alloc_current_base) &&
        (ledger_first_ticket === alloc_current_first) && (ledger_last_ticket === alloc_current_last);
    wire exact_old_end = allocation_identity &&
        (ledger_sealed === 1'b1) && (ledger_sealed_epoch === alloc_current_epoch) &&
        (ledger_sealed_end_ticket === alloc_current_last) &&
        (staged_tail === alloc_current_last) && (qualified_tail === alloc_current_last) &&
        (retired_tail === alloc_current_last) && (slot_live === 2'b00) &&
        (dispatch_owed === 1'b0) && (queue_busy === 1'b0);
    always_ff @(posedge clk) begin
        if (reset === 1'b1) generation_drained_sample_q <= 1'b0;
        else if (reset === 1'b0)
            generation_drained_sample_q <= (ledger_drained === 1'b1) && exact_old_end;
    end
    wire generation_drain_fence = generation_drained_sample_q && exact_old_end &&
        old_routes_quiet && !ledger_protocol_fault && !ledger_transport_fault && !ledger_terminal_failed;

    // Keep old fixture telemetry scoped to the actual fourth-independent
    // third episode. Never feed these aliases back into allocator policy.
    assign repeat_eligible = (alloc_generation_count === 8'd2) && alloc_lower_valid && generation_drain_fence;
    assign repeat_owned = (alloc_generation_count === 8'd2) && alloc_prospective_valid;
    assign repeat_page_permit = (alloc_generation_count === 8'd3) && alloc_current_valid &&
        (page_epoch === alloc_current_epoch) && metadata_read_window_open;
    assign repeat_released = (alloc_generation_count >= 8'd3);
    assign repeat_failed = (alloc_generation_count === 8'd2) && alloc_last_report_valid &&
        (alloc_last_report_from_epoch === alloc_current_epoch) && !alloc_last_report_activated;
    assign repeat_protocol_fault = alloc_protocol_fault;
    assign repeat_transport_fault = repeat_owned && alloc_transport_fault;

""")
    r("""        .ledger_booked,.ledger_booked_epoch,.ledger_booked_base,
        .ledger_last_ticket,.ledger_drained_now(repeat_drained_fence),
        .ledger_sealed_valid(ledger_sealed),.ledger_sealed_epoch,.ledger_sealed_end_ticket,
        .repeat_eligible,.repeat_owned,.repeat_page_permit,.repeat_released,.repeat_failed,
        .repeat_protocol_fault,.repeat_transport_fault,""",
      """        .window_booked(allocation_identity),.window_drained(generation_drain_fence),
        .window_epoch(alloc_current_epoch),.old_generation(alloc_generation_count),
        .generation_offer(alloc_prospective_valid),""")
    r("    VX_dxa_v2_b2_generation_window_allocator allocator (",
      "    VX_dxa_v2_b2_generation_window_allocator #(.MAX_GENERATIONS(4)) allocator (")
    r("""        .clk,.reset,.independent_fault(metadata_protocol_fault || repeat_protocol_fault ||
             repeat_transport_fault || ledger_protocol_fault || ledger_transport_fault || ledger_terminal_failed ||
             warm_post_fault || third_episode_fault),""",
      """        .clk,.reset,.independent_fault(metadata_protocol_fault ||
             ledger_protocol_fault || ledger_transport_fault || ledger_terminal_failed ||
             warm_post_fault || third_episode_fault),""")
    return p.s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("bank","board","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args()
    for f,pin,project in ((a.bank,BANK_PIN,bank),(a.board,BOARD_PIN,board)):
        raw=f.read_bytes()
        if sha256(raw).hexdigest()!=pin:raise ValueError("changed exact P193 mounted board role")
        with (a.out/f.name).open("x") as o:o.write(project(raw.decode()))

if __name__=="__main__":
    main()
