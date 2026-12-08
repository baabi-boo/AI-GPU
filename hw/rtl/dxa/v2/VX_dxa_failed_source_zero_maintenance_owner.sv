// SPDX-License-Identifier: Apache-2.0
//
// One explicit opt-in zero-write/readback on a retained failed loan.
// The mount supplies authentic P123 payment, current source custody and
// the dedicated guarded route. Physical model evidence belongs to DV.
// This leaf only accepts the
// dedicated guarded client records; it cannot erase, release or rearm.
//
// A private stage edge makes one guard offer irrevocable. A late fault
// may stop all younger work, but must not withdraw that already booked
// offer or its actual accepted debt. No safety signal suppresses a
// later exact accepted guard reply. Reset is not a rollback.
module VX_dxa_failed_source_zero_maintenance_owner #(
    parameter integer GUARD_TAG_WIDTH = 8
) (
    input wire clk,
    input wire reset,
    output wire busy,
    output wire parked,
    output wire protocol_fault,

    input wire revoke_result_paid,
    input wire revoke_result_slot,
    input wire [31:0] revoke_result_source_epoch,
    input wire [31:0] revoke_result_group_epoch,
    input wire [31:0] revoke_result_source_base,
    input wire [31:0] revoke_result_source_end,
    input wire [1:0] revoke_result_before_mask,
    input wire [1:0] revoke_result_after_mask,
    input wire [1:0] revoke_result_status,

    input wire scope_live,
    input wire scope_slot,
    input wire [31:0] scope_source_epoch,
    input wire [31:0] scope_group_epoch,
    input wire [31:0] scope_source_base,
    input wire [31:0] scope_source_end,
    input wire snapshot_disposed,
    input wire [1:0] snapshot_valid_mask,
    input wire [1:0] audit_record_live,
    input wire [1:0][31:0] audit_record_epoch,
    input wire [1:0] audit_qualified,
    input wire [1:0] audit_revoked,
    // Admission and final quiescence may examine idle PHY; runtime
    // safety must exclude this c8 request, registered return and PHY pay.
    // Neither safety input may depend on the accepted-edge READY.
    input wire issue_safe,
    input wire execution_safe,
    input wire transport_fault,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_tag,
    input wire cmd_slot,
    input wire [31:0] cmd_source_epoch,
    input wire [31:0] cmd_group_epoch,
    input wire [31:0] cmd_source_base,
    input wire [31:0] cmd_source_end,

    output wire guard_req_valid,
    input wire guard_req_ready,
    output wire [1:0] guard_req_op,
    output wire [25:0] guard_req_beat,
    output wire [GUARD_TAG_WIDTH-1:0] guard_req_tag,
    output wire [511:0] guard_req_data,
    output wire [63:0] guard_req_strobe,
    input wire guard_rsp_valid,
    output wire guard_rsp_ready,
    input wire [1:0] guard_rsp_op,
    input wire [GUARD_TAG_WIDTH-1:0] guard_rsp_tag,
    input wire [511:0] guard_rsp_data,
    input wire guard_rsp_corrected,
    input wire guard_rsp_error,

    output wire result_valid,
    input wire result_ready,
    output wire [31:0] result_tag,
    output wire result_slot,
    output wire [31:0] result_source_epoch,
    output wire [31:0] result_group_epoch,
    output wire [31:0] result_source_base,
    output wire [31:0] result_source_end,
    output wire [2:0] result_status,
    output wire [1:0] result_write_issued_mask,
    output wire [1:0] result_write_paid_mask,
    output wire [1:0] result_write_confirmed_mask,
    output wire [1:0] result_read_issued_mask,
    output wire [1:0] result_read_paid_mask,
    output wire [1:0] result_verified_mask
);
    localparam logic [1:0] READ = 2'd0, WRITE = 2'd1, AUDIT_REVOKED = 2'd0;
    localparam logic [2:0] OK = 3'd0, BAD_COMMAND = 3'd1, UNSAFE = 3'd2,
        WRITE_ERROR = 3'd3, READ_ERROR = 3'd4, READ_MISMATCH = 3'd5,
        PROTOCOL = 3'd6, READ_CORRECTED = 3'd7;
    localparam logic [32:0] LOW_HALF_END = 33'h08000_0000;
    if (GUARD_TAG_WIDTH < 2 || GUARD_TAG_WIDTH > 32) begin : g_bad_tag
        initial $fatal(1, "failed zero maintenance: four distinct guard tags required");
    end

    typedef struct packed {
        logic slot;
        logic [31:0] source_epoch;
        logic [31:0] group_epoch;
        logic [31:0] source_base;
        logic [31:0] source_end;
    } source_t;

    typedef struct packed {
        logic [1:0] live;
        logic [1:0][31:0] epoch;
        logic [1:0] qualified;
        logic [1:0] revoked;
    } audit_t;

    typedef struct packed {
        logic [1:0] write_issued;
        logic [1:0] write_paid;
        logic [1:0] write_confirmed;
        logic [1:0] read_issued;
        logic [1:0] read_paid;
        logic [1:0] verified;
    } progress_t;

    typedef struct packed {
        logic [31:0] tag;
        source_t source;
        logic [2:0] status;
        progress_t progress;
    } result_t;

    typedef enum logic [3:0] {IDLE, WAIT_CMD, ISSUE_CHECK, OFFER, WAIT_GUARD,
                              FINAL_CHECK, HOLD_RESULT, TOMBSTONE, STOPPED} state_t;

    state_t state_q;
    source_t owner_q, command_q;
    audit_t audit_q;
    progress_t progress_q;
    logic [31:0] command_tag_q;
    logic [2:0] status_q;
    logic [1:0] step_q;
    logic fault_q, unsafe_q, parked_q, refused_head_q;

    wire source_t observed_scope = {
        scope_slot, scope_source_epoch, scope_group_epoch, scope_source_base, scope_source_end
    };
    wire source_t revoked_scope = {
        revoke_result_slot, revoke_result_source_epoch, revoke_result_group_epoch,
        revoke_result_source_base, revoke_result_source_end
    };
    wire source_t host_scope = {cmd_slot, cmd_source_epoch, cmd_group_epoch, cmd_source_base, cmd_source_end};
    wire audit_t observed_audit = {audit_record_live, audit_record_epoch, audit_qualified, audit_revoked};
    wire [1:0] offered_slot_mask = scope_slot ? 2'b10 : 2'b01;
    wire [32:0] allowed_end = {1'b0, scope_source_base} + 33'd128;
    wire window_shape = scope_source_epoch != 0 && scope_group_epoch != 0
        && scope_source_base[6:0] == 0 && allowed_end <= LOW_HALF_END
        && scope_source_end == allowed_end[31:0];
    wire retained_snapshot_fence = scope_live && snapshot_disposed && snapshot_valid_mask == 2'b00;
    wire proof_exact = state_q == IDLE && retained_snapshot_fence && window_shape && revoked_scope == observed_scope
        && revoke_result_status == AUDIT_REVOKED && revoke_result_after_mask == audit_qualified
        && !(|(audit_qualified & offered_slot_mask))
        && revoke_result_before_mask == (revoke_result_after_mask | offered_slot_mask)
        && audit_record_live[scope_slot] && audit_record_epoch[scope_slot] == scope_source_epoch
        && audit_revoked[scope_slot];
    wire scope_exact = retained_snapshot_fence && observed_scope == owner_q && observed_audit == audit_q;
    wire running = state_q == ISSUE_CHECK || state_q == OFFER
                || state_q == WAIT_GUARD || state_q == FINAL_CHECK;
    wire safety_lost = (running && (!scope_exact || !execution_safe || transport_fault))
        || (state_q == WAIT_CMD && (!scope_exact || transport_fault));

    wire step_is_write = !step_q[1];
    wire [1:0] expected_op = step_is_write ? WRITE : READ;
    wire [25:0] expected_beat = owner_q.source_base[31:6] + 26'(step_q[0]);
    // Four unique c8 tags for this one scope, even if epochs alias after
    // truncation. No cross-reset replay or repeated-scope contract.
    wire [GUARD_TAG_WIDTH-1:0] expected_tag =
        (GUARD_TAG_WIDTH'(owner_q.source_epoch) << 2) | GUARD_TAG_WIDTH'(step_q);
    wire rsp_no_data = guard_rsp_data == '0;
    wire rsp_canonical = (step_is_write || guard_rsp_error)
        ? (!guard_rsp_corrected && rsp_no_data) : 1'b1;
    wire rsp_exact = state_q == WAIT_GUARD && !refused_head_q
        && guard_rsp_op == expected_op && guard_rsp_tag == expected_tag && rsp_canonical;
    assign guard_rsp_ready = !reset && guard_rsp_valid && rsp_exact;
    wire guard_paid = guard_rsp_valid && guard_rsp_ready;

    // A foreign or early held head is not transformed into an owed
    // response when a later request pays. Once it leaves, a new exact
    // head can still drain the genuine debt even with sticky diagnostics.
    wire bad_reply = guard_rsp_valid && !rsp_exact;
    wire incomplete_final = state_q == FINAL_CHECK && !(&progress_q);
    wire protocol_now = bad_reply || (revoke_result_paid && !proof_exact) || incomplete_final;
    wire protocol_stop = fault_q || protocol_now;
    wire unsafe_stop = unsafe_q || safety_lost;
    wire proof_book = !reset && revoke_result_paid && proof_exact && !protocol_stop && !transport_fault;

    assign busy = !reset && state_q != IDLE && state_q != TOMBSTONE && state_q != STOPPED;
    assign parked = !reset && parked_q;
    assign protocol_fault = !reset && fault_q;
    assign cmd_ready = !reset && state_q == WAIT_CMD && !protocol_stop;
    wire cmd_paid = cmd_valid && cmd_ready;
    wire command_exact = host_scope == owner_q;
    wire offer_book = !reset && state_q == ISSUE_CHECK && !protocol_stop && !unsafe_stop && issue_safe;
    wire final_publish = !reset && state_q == FINAL_CHECK && !protocol_stop && !unsafe_stop && issue_safe;

    assign guard_req_valid = !reset && state_q == OFFER;
    assign guard_req_op = guard_req_valid ? expected_op : READ;
    assign guard_req_beat = guard_req_valid ? expected_beat : '0;
    assign guard_req_tag = guard_req_valid ? expected_tag : '0;
    assign guard_req_data = '0;
    assign guard_req_strobe = guard_req_valid && step_is_write ? '1 : '0;
    wire guard_issued = guard_req_valid && guard_req_ready;

    // Receipt errors and clean confirmation are distinct from scope
    // failure. Report paid/confirmed progress honestly even if this
    // authentic return arrives after scope loss and cannot give success.
    wire write_confirmed = !guard_rsp_error;
    wire read_verified = !guard_rsp_error && !guard_rsp_corrected && rsp_no_data;
    wire [2:0] paid_status = protocol_stop ? PROTOCOL : unsafe_stop ? UNSAFE
        : guard_rsp_error ? (step_is_write ? WRITE_ERROR : READ_ERROR)
        : !step_is_write && guard_rsp_corrected ? READ_CORRECTED
        : !step_is_write && !rsp_no_data ? READ_MISMATCH : OK;

    assign result_valid = !reset && state_q == HOLD_RESULT;
    wire result_t result_head = result_valid ? result_t'({command_tag_q, command_q, status_q, progress_q}) : '0;
    assign {result_tag, result_slot, result_source_epoch, result_group_epoch, result_source_base, result_source_end,
            result_status, result_write_issued_mask, result_write_paid_mask, result_write_confirmed_mask,
            result_read_issued_mask, result_read_paid_mask, result_verified_mask} = result_head;
    wire result_paid = result_valid && result_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            owner_q <= '0;
            command_q <= '0;
            audit_q <= '0;
            progress_q <= '0;
            command_tag_q <= '0;
            status_q <= '0;
            step_q <= '0;
            fault_q <= 1'b0;
            unsafe_q <= 1'b0;
            parked_q <= 1'b0;
            refused_head_q <= 1'b0;
        end else begin
            if (protocol_now)
                fault_q <= 1'b1;
            if (safety_lost)
                unsafe_q <= 1'b1;
            if (protocol_now || safety_lost || transport_fault)
                parked_q <= 1'b1;
            if (!guard_rsp_valid)
                refused_head_q <= 1'b0;
            else if (bad_reply)
                refused_head_q <= 1'b1;

            case (state_q)
                IDLE: if (proof_book) begin
                    owner_q <= revoked_scope;
                    audit_q <= observed_audit;
                    state_q <= WAIT_CMD;
                end else if (protocol_stop || transport_fault)
                    state_q <= STOPPED;
                WAIT_CMD: if (cmd_paid) begin
                    command_q <= host_scope;
                    command_tag_q <= cmd_tag;
                    if (!command_exact || unsafe_stop || !execution_safe) begin
                        status_q <= command_exact ? UNSAFE : BAD_COMMAND;
                        parked_q <= 1'b1;
                        state_q <= HOLD_RESULT;
                    end else begin
                        state_q <= ISSUE_CHECK;
                    end
                end else if (protocol_stop)
                    state_q <= STOPPED;
                // A temporarily nonidle admission boundary is a wait,
                // not a failure while continuous execution remains safe.
                ISSUE_CHECK: if (offer_book)
                    state_q <= OFFER;
                else if (protocol_stop || unsafe_stop) begin
                    status_q <= protocol_stop ? PROTOCOL : UNSAFE;
                    parked_q <= 1'b1;
                    state_q <= HOLD_RESULT;
                end
                OFFER: if (guard_issued) begin
                    if (step_is_write)
                        progress_q.write_issued[step_q[0]] <= 1'b1;
                    else
                        progress_q.read_issued[step_q[0]] <= 1'b1;
                    state_q <= WAIT_GUARD;
                end
                WAIT_GUARD: if (guard_paid) begin
                    if (step_is_write) begin
                        progress_q.write_paid[step_q[0]] <= 1'b1;
                        progress_q.write_confirmed[step_q[0]] <= write_confirmed;
                    end else begin
                        progress_q.read_paid[step_q[0]] <= 1'b1;
                        progress_q.verified[step_q[0]] <= read_verified;
                    end
                    if (paid_status != OK) begin
                        status_q <= paid_status;
                        parked_q <= 1'b1;
                        state_q <= HOLD_RESULT;
                    end else if (step_q == 2'd3)
                        state_q <= FINAL_CHECK;
                    else begin
                        step_q <= step_q + 2'd1;
                        state_q <= ISSUE_CHECK;
                    end
                end
                // The last clean reply is not a success offer yet. This
                // later debt-free edge sees a genuine newly latched
                // platform fault before publishing the certificate.
                FINAL_CHECK: if (protocol_stop || unsafe_stop) begin
                    status_q <= protocol_stop ? PROTOCOL : UNSAFE;
                    parked_q <= 1'b1;
                    state_q <= HOLD_RESULT;
                end else if (final_publish) begin
                    status_q <= OK;
                    state_q <= HOLD_RESULT;
                end
                HOLD_RESULT: if (result_paid)
                    state_q <= TOMBSTONE;
                TOMBSTONE, STOPPED: ;
                default: begin
                    fault_q <= 1'b1;
                    parked_q <= 1'b1;
                    state_q <= STOPPED;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    localparam integer GUARD_BUNDLE_WIDTH = 2 + 26 + GUARD_TAG_WIDTH + 512 + 64;
    wire [GUARD_BUNDLE_WIDTH-1:0] guard_head = {
        guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe
    };
    logic check_proof_q, check_host_q, check_offer_q, check_debt_q, check_terminal_paid_q, check_final_q;
    logic check_guard_hold_q, check_result_hold_q;
    logic [GUARD_BUNDLE_WIDTH-1:0] check_guard_q;
    result_t check_result_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            check_proof_q <= 1'b0;
            check_host_q <= 1'b0;
            check_offer_q <= 1'b0;
            check_debt_q <= 1'b0;
            check_terminal_paid_q <= 1'b0;
            check_final_q <= 1'b0;
            check_guard_hold_q <= 1'b0;
            check_result_hold_q <= 1'b0;
            check_guard_q <= '0;
            check_result_q <= '0;
        end else begin
            if (proof_book) begin
                assert (!check_proof_q && !cmd_paid && !guard_req_valid);
                check_proof_q <= 1'b1;
            end
            if (cmd_paid) begin
                assert (check_proof_q && !check_host_q && !guard_req_valid);
                check_host_q <= 1'b1;
            end
            if (offer_book) begin
                assert (check_host_q && !check_offer_q && !check_debt_q && !guard_req_valid);
                assert (scope_exact && execution_safe && issue_safe && !unsafe_stop && !protocol_stop);
                check_offer_q <= 1'b1;
            end
            if (guard_issued) begin
                assert (check_offer_q && !check_debt_q && !guard_paid);
                check_offer_q <= 1'b0;
                check_debt_q <= 1'b1;
            end
            if (guard_paid) begin
                assert (check_debt_q && rsp_exact && !guard_issued);
                check_debt_q <= 1'b0;
            end
            if (final_publish) begin
                assert (check_host_q && !check_final_q && !check_debt_q && !guard_paid
                    && !guard_req_valid && (&progress_q) && scope_exact && execution_safe && issue_safe);
                check_final_q <= 1'b1;
            end
            if (result_paid)
                check_terminal_paid_q <= 1'b1;

            if (check_guard_hold_q)
                assert (guard_req_valid && guard_head == check_guard_q);
            check_guard_hold_q <= guard_req_valid && !guard_req_ready;
            if (guard_req_valid && !guard_req_ready)
                check_guard_q <= guard_head;
            if (check_result_hold_q)
                assert (result_valid && result_head == check_result_q);
            check_result_hold_q <= result_valid && !result_ready;
            if (result_valid && !result_ready)
                check_result_q <= result_head;

            assert ((progress_q.write_paid & ~progress_q.write_issued) == 0
                && (progress_q.write_confirmed & ~progress_q.write_paid) == 0
                && (progress_q.read_paid & ~progress_q.read_issued) == 0
                && (progress_q.verified & ~progress_q.read_paid) == 0);
            if (guard_req_valid) begin
                assert (check_offer_q && !check_debt_q && !result_valid && guard_req_data == '0);
                assert (step_is_write ? (&guard_req_strobe) : (guard_req_strobe == 0 && (&progress_q.write_confirmed)));
            end
            if (result_valid) begin
                assert (check_host_q && !check_debt_q && !guard_req_valid);
                assert (result_status != OK || ((&progress_q) && check_final_q));
            end
            if (check_terminal_paid_q)
                assert (!busy && !cmd_ready && !guard_req_valid && !result_valid && !guard_rsp_ready);
        end
    end
`endif
endmodule
