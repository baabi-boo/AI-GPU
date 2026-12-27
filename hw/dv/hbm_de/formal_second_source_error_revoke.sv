// SPDX-License-Identifier: Apache-2.0

// A fixed two-beat import and C3 sequence isolate the effect of
// independent stalls on each native lane and the public receipt.
module formal_second_source_error_revoke (
    input  wire       clk,
    input  wire [2:0] scenario,
    input  wire [1:0] requests_allowed,
    input  wire [1:0] replies_allowed,
    input  wire [1:0] late_event,
    input  wire       report_ready
);
    localparam logic [2:0] CLEAN = 0, STALE = 1, DENIED = 2, ALIAS = 3;
    localparam logic [2:0] PARTIAL = 4, COLLATERAL = 5, HEALTHY = 6, UNSELECTED = 7;
    localparam logic [31:0] EPOCH = 32'h33, PREPARE = 32'h305;
    localparam logic [7:0] TAG = 8'h72;
    localparam logic [15:0] INSTALL = 16'hdbd8, DISABLE = INSTALL ^ 16'h3d3d;
    logic [7:0] step = 0;
    logic [2:0] mode;
    wire reset = step == 0;
    wire installed = step == 4;
    wire install_paid = step == 5;
    wire guard_read = step == 7;
    wire guard_paid = step == 8;
    // Once both requests are visible, a duplicate Guard response or
    // a protocol fault can coincide with either payment or the receipt.
    wire duplicate = mode == CLEAN && step >= 91 && late_event[0];
    wire observer_fault = mode == CLEAN && step >= 91 && late_event[1];
    wire [3:0] verify_event = step >= 12 && step <= 22 ? 4'(step - 8'd11) : (duplicate ? 4'd7 : 4'd0);
    wire selected = mode != UNSELECTED;
    wire media_error = mode != HEALTHY;
    wire lease = step >= 3;
    wire incident = mode == COLLATERAL && step == 45;
    wire allowed = mode == CLEAN || mode == ALIAS || mode == PARTIAL;

    wire source_fence_valid, permit, error_cmd_ready, error_active, error_protocol_fault, protocol_fault;
    wire [31:0] source_fence_epoch, source_fence_prepare, permit_epoch, permit_prepare;
    wire [7:0] source_fence_tag, permit_tag;
    wire [2:0] permit_status;
    wire [1:0] source_installed, source_revoked, source_guard_owed, cfg_owed;
    wire [1:0] error_booked, error_cfg_owed, error_known, error_revoked;
    wire [3:0] failure_owed;
    wire failure_valid, quarantine, failure_fault, exact_failure, cleanup_fault, error_fault_sample;
    wire failure_ready = step >= 24 && mode != DENIED;
    wire error_cmd_valid = step == 89;
    wire claim = error_cmd_valid && error_cmd_ready;
    wire [7:0] claim_tag = mode == STALE ? (TAG ^ 8'h80) : TAG;

    second_source_error_verification verification (
        .clk,
        .reset,
        .independent_fault          (incident || protocol_fault || observer_fault),
        .verify_event,
        .selected,
        .media_error,
        .data_quiet                 (!duplicate),
        .grant_live                 (1'b1),
        .lease_live                 (lease),
        .lease_epoch                (EPOCH),
        .lease_prepare              (PREPARE),
        .source_fence_valid,
        .source_fence_epoch,
        .source_fence_prepare,
        .source_fence_tag,
        .source_installed,
        .source_revoked,
        .source_cfg_owed            (cfg_owed),
        .source_guard_owed,
        .source_revoke_take         (claim),
        .source_revoke_active       (error_active),
        .source_revoke_known        (error_known),
        .source_revoke_permit       (permit),
        .source_revoke_epoch        (permit_epoch),
        .source_revoke_prepare      (permit_prepare),
        .source_revoke_tag          (permit_tag),
        .source_revoke_status       (permit_status),
        .source_revoke_fault_sample (error_fault_sample),
        .verify_owed                (failure_owed),
        .quarantined                (quarantine),
        .protocol_fault             (failure_fault),
        .rsp_valid                  (failure_valid),
        .rsp_ready                  (failure_ready),
        .exact_receipt              (exact_failure),
        .rsp_cleanup_fault          (cleanup_fault)
    );

    wire [1:0] cfg_req_valid, cfg_rsp_ready, cfg_req_enable, cfg_req_read, cfg_req_write, actual_revoke_paid;
    wire [1:0][7:0] cfg_req_tag;
    wire [1:0][31:0] cfg_req_base, cfg_req_end;
    wire cfg_route_pinned, cmd_ready, rsp_valid, source_closed, source_close_ack;
    wire error_rsp_valid, error_rsp_cleanup_fault;
    wire [31:0] error_rsp_epoch, error_rsp_prepare;
    wire [7:0] error_rsp_source_tag;
    wire [1:0][7:0] error_rsp_install_tag, error_rsp_revoke_tag;
    wire [2:0] error_rsp_read_status;
    wire [1:0] error_rsp_booked, error_rsp_known, error_rsp_revoked;
    wire [113:0] report = {error_rsp_epoch,error_rsp_prepare,error_rsp_source_tag,error_rsp_install_tag,
        error_rsp_revoke_tag,error_rsp_read_status,error_rsp_booked,error_rsp_known,error_rsp_revoked,
        error_rsp_cleanup_fault};
    logic [1:0] issued, pending, proved;
    wire [1:0] take = cfg_req_valid & requests_allowed;
    wire [1:0] pay = pending & cfg_rsp_ready;
    wire [15:0] response_tag = mode == ALIAS ? (DISABLE ^ 16'h0080) : DISABLE;
    wire [3:0] response_status = mode == PARTIAL ? 4'b0110 : 4'b0101;

    VX_dxa_v2_second_source_window_close_owner #(
        .ENABLE_CLOSE        (1'b1),
        .ENABLE_ERROR_REVOKE (1'b1)
    ) closer (
        .clk,
        .reset,
        .independent_fault         (1'b0),
        .first_source_close_take   (step == 1),
        .first_closed_boot_id      (32'h13),
        .first_closed_epoch        (32'h15),
        .second_boot_take          (step == 2),
        .second_boot_id            (EPOCH),
        .second_lease_confirmed    (lease),
        .second_lease_epoch        (EPOCH),
        .second_lease_prepare      (PREPARE),
        .excluded_cfg_classes      (128'd1),
        .retired_guard_classes     ({2{128'd1 << 7'h50}}),
        .retired_guard_frozen      (1'b1),
        .cfg_native_take           (installed ? 2'b11 : take),
        .cfg_native_rsp_valid      (install_paid ? 2'b11 : pending),
        .cfg_native_rsp_take       (install_paid ? 2'b11 : pay),
        .cfg_native_enable         ({2{installed}}),
        .cfg_native_read           ({2{installed}}),
        .cfg_native_write          ('0),
        .cfg_native_base           (installed ? {2{32'h240}} : '0),
        .cfg_native_end            (installed ? {2{32'h300}} : '0),
        .cfg_native_tag            (installed ? INSTALL : cfg_req_tag),
        .cfg_native_rsp_tag        (install_paid ? INSTALL : response_tag),
        .cfg_native_rsp_status     (install_paid ? 4'd0 : response_status),
        .consume_take              (step == 6),
        .consume_epoch             (EPOCH),
        .consume_prepare           (PREPARE),
        .consume_tag               (TAG),
        .consume_base              (48'h27f),
        .consume_bytes             (32'd2),
        .source_byte_take          (step == 9 || step == 10),
        .source_byte_last          (step == 10),
        .source_terminal_take      (step == 11),
        .source_terminal_tag       (TAG),
        .source_terminal_status    (2'd0),
        .source_terminal_bytes     (32'd2),
        .source_terminal_corrected (1'b0),
        .guard_req_valid           ({2{guard_read}}),
        .guard_req_take            ({2{guard_read}}),
        .guard_rsp_valid           ({2{guard_paid}}),
        .guard_rsp_take            ({2{guard_paid}}),
        .guard_req_op              ('0),
        .guard_rsp_op              ('0),
        .guard_req_beat            ({25'd10,25'd9}),
        .guard_req_tag             (16'h8182),
        .guard_rsp_tag             (16'h8182),
        .guard_req_strobe          ('0),
        .guard_rsp_error           ('0),
        .guard_rsp_corrected       ('0),
        .source_slot_idle          (2'b11),
        .source_phy_idle           (1'b1),
        .p245_take                 (1'b0),
        .p245_epoch                ('0),
        .p245_prepare              ('0),
        .p245_desc                 ('0),
        .p245_region               ('0),
        .p245_owner                ('0),
        .p245_status               ('0),
        .p245_seen                 ('0),
        .p245_lower_paid           (1'b0),
        .p245_stock_empty          (1'b0),
        .p245_reuse_witness        (1'b0),
        .previous_routes_fenced    (1'b0),
        .cmd_valid                 (1'b0),
        .cmd_ready,
        .cmd_epoch                 (EPOCH),
        .cmd_prepare               (PREPARE),
        .cmd_source_tag            (TAG),
        .cfg_route_owned           (2'b11),
        .cfg_req_ready             (requests_allowed),
        .cfg_terminal_allow        (replies_allowed),
        .cfg_req_valid,
        .cfg_rsp_ready,
        .cfg_req_tag,
        .cfg_req_enable,
        .cfg_req_read,
        .cfg_req_write,
        .cfg_req_base,
        .cfg_req_end,
        .cfg_route_pinned,
        .cfg_owed,
        .actual_revoke_paid,
        .reserved_cfg_classes      (),
        .accepted_guard_classes    (),
        .rsp_valid,
        .rsp_ready                 (1'b1),
        .rsp_epoch                 (),
        .rsp_prepare               (),
        .rsp_source_tag            (),
        .rsp_p245_desc             (),
        .rsp_install_tag           (),
        .rsp_revoke_tag            (),
        .rsp_status                (),
        .rsp_native_revoked        (),
        .source_closed,
        .source_close_ack,
        .protocol_fault,
        .second_closed_epoch       (),
        .second_closed_prepare     (),
        .source_fence_valid,
        .source_fence_epoch,
        .source_fence_prepare,
        .source_fence_tag,
        .source_installed,
        .source_revoked,
        .source_guard_owed,
        .error_permit              (permit),
        .error_permit_epoch        (permit_epoch),
        .error_permit_prepare      (permit_prepare),
        .error_permit_tag          (permit_tag),
        .error_permit_status       (permit_status),
        .error_scope_live          (quarantine && !failure_fault && !duplicate),
        .error_handoff_ok          (1'b1),
        .error_fault_sample,
        .error_cmd_valid,
        .error_cmd_ready,
        .error_cmd_epoch           (EPOCH),
        .error_cmd_prepare         (PREPARE),
        .error_cmd_tag             (claim_tag),
        .error_active,
        .error_protocol_fault,
        .error_booked,
        .error_cfg_owed,
        .error_known,
        .error_revoked,
        .error_rsp_valid,
        .error_rsp_ready           (report_ready),
        .error_rsp_epoch,
        .error_rsp_prepare,
        .error_rsp_source_tag,
        .error_rsp_install_tag,
        .error_rsp_revoke_tag,
        .error_rsp_read_status,
        .error_rsp_booked,
        .error_rsp_known,
        .error_rsp_revoked,
        .error_rsp_cleanup_fault
    );

    logic seen_failure, claimed, reported, stalled, late_seen, before_offer;
    logic [113:0] held;
    wire [1:0] proven_pay = pay & (mode == PARTIAL ? 2'b10 : 2'b11);
    wire report_pay = error_rsp_valid && report_ready;
    always_ff @(posedge clk) begin
        if (step != 8'hff) begin
            step <= step + 8'd1;
        end
        if (reset) begin
            mode <= scenario;
            {issued,pending,proved,seen_failure,claimed,reported,stalled,held,late_seen,before_offer} <= '0;
        end else begin
            issued <= issued | take;
            pending <= (pending | take) & ~pay;
            proved <= proved | proven_pay;
            seen_failure <= seen_failure || (failure_valid && failure_ready);
            claimed <= claimed || claim;
            reported <= reported || report_pay;
            stalled <= error_rsp_valid && !report_ready;
            held <= report;
            late_seen <= late_seen || duplicate || observer_fault;
            if (!reported && !error_rsp_valid && (duplicate || observer_fault)) begin
                before_offer <= 1'b1;
            end
            ordinary_closed: assert ({cmd_ready,rsp_valid,source_closed,source_close_ack} == 0);
            exact_time: assert (claim == (allowed && step == 89));
            no_cutthrough: assert (!permit || (seen_failure && step >= 89 && !claimed && quarantine));
            original_identity: assert (!failure_valid || (exact_failure && !cleanup_fault && !seen_failure));
            booked_once: assert (error_active == claimed && cfg_route_pinned == claimed && !(claim && claimed));
            sealed: assert (!claimed || (quarantine && !failure_valid && failure_owed == 0 && !source_fence_valid));
            no_unowned_issue: assert ((cfg_req_valid & issued) == 0 && (claimed || cfg_req_valid == 0));
            retained_offer: assert (!claimed || cfg_req_valid == ~issued);
            canonical_disable: assert ({cfg_req_enable,cfg_req_read,cfg_req_write,cfg_req_base,cfg_req_end} == 0);
            lane_zero: assert (!cfg_req_valid[0] || cfg_req_tag[0] == DISABLE[7:0]);
            lane_one: assert (!cfg_req_valid[1] || cfg_req_tag[1] == DISABLE[15:8]);
            actual_book: assert (error_booked == issued && error_cfg_owed == pending);
            matching_payment: assert (actual_revoke_paid == proven_pay && error_revoked == proved);
            independent_drain: assert (pay == (pending & replies_allowed & (mode == ALIAS ? 2'b10 : 2'b11)));
            no_alias: assert (mode != ALIAS || (!pay[0] && !error_rsp_valid));
            no_early_result: assert (!error_rsp_valid || (claimed && issued == 3 && pending == 0 && !reported));
            one_edge_offer: assert (issued != 3 || pending != 0 || reported || error_rsp_valid);
            stable: assert (!stalled || (error_rsp_valid && report == held));
            sticky_late: assert (!late_seen || (quarantine && failure_fault && error_protocol_fault));
            current_fault: assert (!(duplicate || observer_fault) || error_fault_sample);
            no_repeat: assert (!reported || (!error_rsp_valid && cfg_req_valid == 0 && cfg_rsp_ready == 0));
            if (error_rsp_valid) begin
                identity: assert ({error_rsp_epoch,error_rsp_prepare,error_rsp_source_tag,error_rsp_read_status}
                    == {EPOCH,PREPARE,TAG,3'd5});
                tags: assert ({error_rsp_install_tag,error_rsp_revoke_tag} == {INSTALL,DISABLE});
                frozen_mask: assert (error_rsp_booked == 3 && error_rsp_known == error_known
                    && error_rsp_revoked == proved && error_rsp_cleanup_fault == (mode == PARTIAL || before_offer));
                exact_status: assert (mode == CLEAN ? (proved == 3 && error_known == 3 && error_protocol_fault == late_seen)
                    : (mode == PARTIAL && proved == 2 && error_known == 2 && error_protocol_fault));
            end
            original_held: cover (mode == DENIED && step >= 94 && failure_valid && !claimed);
            collateral_veto: cover (mode == COLLATERAL && step >= 94 && seen_failure && failure_fault && !claimed);
            stale_veto: cover (mode == STALE && step >= 94 && error_protocol_fault && !claimed);
            both_owed: cover (mode == CLEAN && pending == 3 && error_known == 3);
            denied_zero: cover (mode == CLEAN && pending == 1 && proved == 2 && !error_rsp_valid);
            denied_one: cover (mode == CLEAN && pending == 2 && proved == 1 && !error_rsp_valid);
            wrong_head: cover (mode == ALIAS && error_known == 2 && pending == 1 && proved == 2);
            typed_hold: cover (mode == CLEAN && stalled && error_rsp_valid && !report_ready);
            partial_pay: cover (mode == PARTIAL && report_pay);
            full_pay: cover (mode == CLEAN && reported && error_active && proved == 3);
            final_incident: cover (!late_seen && observer_fault && !duplicate && pay != 0 && (proved | pay) == 3);
            held_incident: cover (stalled && error_rsp_valid && !error_rsp_cleanup_fault && late_seen);
        end
    end
endmodule
