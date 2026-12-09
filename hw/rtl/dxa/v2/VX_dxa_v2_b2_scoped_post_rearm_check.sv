// SPDX-License-Identifier: Apache-2.0

// Qualify a later rearm candidate for the same scoped POST writer. This
// checks retained observations; it does not acknowledge or arm any route.
module VX_dxa_v2_b2_scoped_post_rearm_check (
    input  wire        reset,
    input  wire        independent_fault,
    input  wire        physical_route,
    input  wire        writer_quiet,
    input  wire        old_paths_quiet,

    input  wire        granted_valid,
    input  wire [31:0] granted_epoch,
    input  wire [63:0] granted_base, granted_first, granted_last,
    input  wire        previous_valid,
    input  wire [31:0] previous_epoch,
    input  wire [63:0] previous_base, previous_last,
    input  wire        seal_valid,
    input  wire [31:0] seal_epoch,
    input  wire [63:0] seal_end,

    // The original paid report retained by the allocator, not raw VALID.
    input  wire        activate_report_valid,
    input  wire        activate_report_activated,
    input  wire [31:0] activate_report_from_epoch, activate_report_to_epoch,
    input  wire [3:0]  activate_report_status, activate_report_mask,
    input  wire        activate_report_revoke_paid,
    input  wire        activate_report_install_paid,

    input  wire        current_live,
    input  wire        reader_open,
    input  wire        current_identity,
    input  wire [31:0] current_epoch,
    input  wire [63:0] current_base, current_first, current_last,
    input  wire [1:0]  current_ingress_seen, current_stage_seen, current_ingest_paid,
                       current_dispatched, current_host_paid, current_retire_seen,
    input  wire [1:0][1:0] current_metadata_paid,

    input  wire [63:0] stock_tail, staged_tail, qualified_tail, retired_tail,
    input  wire [1:0]  slot_live,
    input  wire        dispatch_owed,
    input  wire        queue_busy,

    output wire        rearm_eligible
);
    function automatic bit known(input logic reduced);
        return (reduced === 1'b0) || (reduced === 1'b1);
    endfunction

    function automatic bit pair_shape(
        input logic [63:0] base, first_ticket, last_ticket
    );
        logic [64:0] full_first, full_last;
        full_first = {1'b0, base} + 65'd64;
        full_last  = {1'b0, base} + 65'd128;
        return known(^{base, first_ticket, last_ticket}) && (base[6:0] == 7'd0)
            && (full_first === {1'b0, first_ticket}) && (full_last === {1'b0, last_ticket});
    endfunction

    wire exact_successor = known(^{granted_epoch, current_epoch}) && (granted_epoch != 32'd0)
        && (current_epoch > granted_epoch) && (current_base === granted_last)
        && pair_shape(granted_base, granted_first, granted_last)
        && pair_shape(current_base, current_first, current_last);

    wire paid_predecessor = (granted_valid === 1'b1) && (previous_valid === 1'b1)
        && (previous_epoch === granted_epoch) && (previous_base === granted_base)
        && (previous_last === granted_last) && (seal_valid === 1'b1)
        && (seal_epoch === granted_epoch) && (seal_end === granted_last);

    wire paid_activation = (activate_report_valid === 1'b1) && (activate_report_activated === 1'b1)
        && (activate_report_from_epoch === granted_epoch) && (activate_report_to_epoch === current_epoch)
        && (activate_report_status === 4'd0) && (activate_report_mask === 4'hf)
        && (activate_report_revoke_paid === 1'b1) && (activate_report_install_paid === 1'b1);

    // This is the newly rebooked ledger, not the prior drained one. Its
    // historical seal above is retained independently of these live fields.
    wire empty_current = (current_live === 1'b1) && (reader_open === 1'b1)
        && (current_identity === 1'b1)
        && ({current_ingress_seen, current_stage_seen, current_ingest_paid, current_dispatched,
             current_host_paid, current_retire_seen, current_metadata_paid} === 16'd0)
        && (stock_tail === current_base) && (staged_tail === current_base)
        && (qualified_tail === current_base) && (retired_tail === current_base)
        && (slot_live === 2'b00) && (dispatch_owed === 1'b0) && (queue_busy === 1'b0);

    assign rearm_eligible = (reset === 1'b0) && (independent_fault === 1'b0)
        && (physical_route === 1'b1) && (writer_quiet === 1'b1) && (old_paths_quiet === 1'b1)
        && exact_successor && paid_predecessor && paid_activation && empty_current;
endmodule
