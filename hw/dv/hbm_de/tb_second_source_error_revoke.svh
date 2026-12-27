// SPDX-License-Identifier: Apache-2.0

// The stock profile shares both window ports and the feeder with
// ordinary close so each disable must reach the installed window.
logic [3:0] verify_event;
logic selected, media_error, grant_live, failure_ready, extra_fault;
logic [7:0] permit_tag_mask;
logic [2:0] permit_status_mask;
wire [7:0] permit_tag;
wire [2:0] permit_status;
wire [3:0] failure_owed;
wire failure_valid, quarantine, failure_fault, exact_failure, cleanup_fault;
`ifdef P248_REAL_VERIFY
logic row_begin, row_replay, return_alias;
wire row_paid, row_fault;
// Mirror the tile's raw C3 return and retired row VALID veto. Neither
// registered owner fault is visible on the first stale command edge.
assign retained_scope = error_scope_live && quarantine && !failure_valid && !failure_fault
    && failure_owed == 0 && verify_event != 7 && !row_replay;
`endif
wire error_take = error_cmd_valid === 1'b1 && error_cmd_ready;
int failure_count, error_count, command_count;
assign error_permit_tag = permit_tag ^ permit_tag_mask;
assign error_permit_status = permit_status ^ permit_status_mask;

second_source_error_verification verification (
    .clk,
    .reset,
    .independent_fault          (independent_fault || protocol_fault || extra_fault),
`ifdef P248_REAL_VERIFY
    .row_begin,
    .row_replay,
    .return_alias,
    .row_paid,
    .row_fault,
`endif
    .verify_event,
    .selected,
    .media_error,
    .data_quiet                 (source_phy_idle && verify_event != 7),
    .grant_live,
    .lease_live                 (second_lease_confirmed),
    .lease_epoch                (second_lease_epoch),
    .lease_prepare              (second_lease_prepare),
    .source_fence_valid,
    .source_fence_epoch,
    .source_fence_prepare,
    .source_fence_tag,
    .source_installed,
    .source_revoked,
    .source_cfg_owed            (cfg_owed),
    .source_guard_owed,
    .source_revoke_take         (error_take),
    .source_revoke_active       (error_active),
    .source_revoke_known        (error_known),
    .source_revoke_permit       (error_permit),
    .source_revoke_epoch        (error_permit_epoch),
    .source_revoke_prepare      (error_permit_prepare),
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

always @(posedge clk) begin
    if (reset === 1'b1) begin
        failure_count <= 0;
        error_count <= 0;
        command_count <= 0;
    end else if (reset === 1'b0) begin
        if (failure_valid && failure_ready === 1'b1) begin
            failure_count <= failure_count + 1;
        end
        if (error_rsp_valid && error_rsp_ready === 1'b1) begin
            error_count <= error_count + 1;
        end
        if (error_take) begin
            command_count <= command_count + 1;
        end
        if (error_active && ({cmd_ready,rsp_valid,source_closed,source_close_ack,source_fence_valid,
                              source_guard_owed,error_cmd_ready,error_permit,failure_valid,failure_owed} !== '0
                || !cfg_route_pinned || !quarantine || failure_count != 1 || command_count != 1
                || error_count > 1 || error_rsp_valid && error_count != 0)) begin
            $fatal(1, "error transfer reopened a route or repeated a payment");
        end
        if (quarantine && !error_active && {cfg_native_take,cfg_native_rsp_take,actual_revoke_paid} !== '0) begin
            $fatal(1, "unowned source permission traffic during quarantine");
        end
    end
end

task automatic reset_error_driver;
`ifdef P248_REAL_VERIFY
    row_begin = 0;
    row_replay = 0;
    return_alias = 0;
`endif
    verify_event = 0;
    selected = 1;
    media_error = 1;
    grant_live = 1;
    failure_ready = 0;
    extra_fault = 0;
    permit_tag_mask = 0;
    permit_status_mask = 0;
endtask

task automatic error_source;
    fresh();
    check(error_idle && !quarantine && !failure_valid && !error_permit, "joint reset forgets both diagnostic scopes");
    p245_lower_paid = 0;
`ifdef P246_REAL_SOURCE
    lease();
    install_offer();
    install_pays();
    actual_stream();
`ifdef P248_REAL_VERIFY
    row_begin = 1;
    tick();
    row_begin = 0;
    repeat (6) begin
        tick();
    end
    if (!row_paid || row_fault) begin
        $fatal(1, "result row must genuinely pay before starting C3");
    end
`endif
`else
    stream_through();
    source_ended();
`endif
endtask

task automatic c3_history(input int first, last);
    for (int i = first; i <= last; ++i) begin
        verify_event = 4'(i);
        tick();
        check(!error_permit && !error_cmd_ready && !error_active && cfg_req_valid == 0,
              "a C3 event cannot grant source revoke permission");
    end
    verify_event = 0;
    #1;
endtask

task automatic failure_offer;
    error_source();
    c3_history(1, 11);
    check(exact_failure && quarantine && !failure_fault && !cleanup_fault && failure_owed == 0,
          "the read observer must offer the original paid media error");
endtask

task automatic failure_pay;
    repeat (11) begin
        tick();
        check(exact_failure && failure_count == 0 && !error_permit && !error_cmd_ready,
              "held read failure cannot transfer the spent source");
    end
    failure_ready = 1;
    tick();
    failure_ready = 0;
    check(!failure_valid && quarantine && failure_count == 1 && !error_permit,
          "read failure payment alone is insufficient");
endtask

task automatic quiet_permission;
    repeat (63) begin
        tick();
        check(!error_permit && !error_cmd_ready && cfg_req_valid == 0,
              "source permission appeared before 64 quiet edges");
    end
    tick();
    check(error_permit && error_cmd_ready && !error_active && !failure_fault
          && {error_permit_epoch,error_permit_prepare,error_permit_tag,error_permit_status}
             === {consume_epoch,consume_prepare,consume_tag,3'd5},
          "missing the registered, fully matched source-only permission");
endtask

task automatic wait_for_permission;
    failure_offer();
    failure_pay();
    quiet_permission();
    repeat (7) begin
        tick();
    end
    check(error_cmd_ready && error_permit && !cfg_route_pinned && !error_active && cfg_req_valid == 0,
          "a permit without a public command must never launch");
endtask

task automatic accept_error;
    cfg_terminal_allow = 0;
    error_cmd_valid = 1;
    #1;
    check(error_take && !cfg_route_pinned && cfg_native_take == 0, "claim precedes disable acceptance");
    tick();
    error_cmd_valid = 0;
    #1;
    check(command_count == 1 && error_active && !error_protocol_fault && !error_permit && !source_fence_valid
          && error_known == 3 && error_booked == 0 && error_cfg_owed == 0 && source_installed == 3
          && {source_fence_epoch,source_fence_prepare,source_fence_tag} === {consume_epoch,consume_prepare,consume_tag}
          && cfg_req_valid == 3 && cfg_req_tag === EXPECTED_REVOKE
          && {cfg_req_enable,cfg_req_read,cfg_req_write,cfg_req_base,cfg_req_end} === '0,
          "the exact claim alone permits two same-socket canonical disables");
endtask

task automatic command_error;
    wait_for_permission();
    accept_error();
endtask

task automatic stock_heads(input logic [1:0] lanes);
`ifndef P246_REAL_SOURCE
    respond(lanes, EXPECTED_REVOKE, 4'b0101);
`endif
    #1;
    check(cfg_native_rsp_valid == lanes && cfg_native_rsp_take == 0 && error_cfg_owed == lanes,
          "post-mux native heads and outstanding disabled grants must agree");
endtask

task automatic both_owed(input logic [1:0] first);
    command_error();
    allow_cfg = first;
    tick();
    allow_cfg = 0;
    stock_heads(first);
    repeat (9) begin
        tick();
        check(cfg_req_valid == ~first && error_booked == first && error_revoked == 0 && !error_rsp_valid
              && cfg_native_take == 0 && cfg_native_rsp_take == 0 && !failure_fault,
              "unaccepted disable remains offered and a held reply is not a payment");
    end
    allow_cfg = ~first;
    tick();
    allow_cfg = 3;
    stock_heads(3);
    check(error_booked == 3 && cfg_native_rsp_status === 4'b0101 && cfg_native_rsp_tag === EXPECTED_REVOKE
          && error_known == 3 && !error_protocol_fault && cfg_req_valid == 0 && !error_rsp_valid,
          "both stock adapters hold full-tag REVOKED independently");
endtask

task automatic discharge(input logic [1:0] lanes);
    logic [1:0] after_mask;
    after_mask = error_cfg_owed & ~lanes;
    cfg_terminal_allow = lanes;
    #1;
    check(cfg_native_rsp_take == lanes && actual_revoke_paid == lanes
          && (error_cfg_owed & lanes) == lanes && (error_revoked & lanes) == 0,
          "only actual owned native payments can retire a permission");
    tick();
    cfg_terminal_allow = 0;
    stock_heads(after_mask);
    check(error_revoked == ~after_mask && error_known == 3 && error_booked == 3 && !error_protocol_fault
          && !failure_fault && error_rsp_valid == (after_mask == 0), "wrong independent disable history");
endtask

task automatic error_receipt(input logic [1:0] booked, known_mask, revoked, input logic collateral);
    check(error_rsp_valid && error_cfg_owed == 0 && !source_closed && !source_close_ack
          && error_report === {consume_epoch,consume_prepare,consume_tag,ORIGINAL_INSTALL,EXPECTED_REVOKE,
                              3'd5,booked,known_mask,revoked,collateral},
          "held error result lost the original status or invented a release");
endtask

task automatic hold_error(input int cycles);
    logic [113:0] before_hold;
    before_hold = error_report;
    repeat (cycles) begin
        tick();
        check(error_rsp_valid && error_report === before_hold && error_count == 0
              && cfg_req_valid == 0 && cfg_native_rsp_take == 0, "held error receipt changed before READY");
    end
endtask

task automatic pay_error;
    hold_error(11);
    error_rsp_ready = 1;
    tick();
    check(error_count == 1 && !error_rsp_valid && error_report === '0, "typed error must pay exactly once");
    repeat (64) begin
        tick();
        check(error_active && error_count == 1 && quarantine && !error_rsp_valid && cfg_req_valid == 0
              && cfg_native_rsp_take == 0 && guard_req_valid == 0, "post-payment quarantine must stay inert");
    end
    error_rsp_ready = 0;
endtask

task automatic split_payments(input logic [1:0] first);
    both_owed(~first);
    discharge(first);
    repeat (128) begin
        tick();
        check(error_cfg_owed == ~first && error_revoked == first && error_known == 3 && !error_rsp_valid
              && cfg_native_rsp_valid == ~first && cfg_native_rsp_take == 0 && !error_protocol_fault,
              "denied native reply lost unresolved ownership");
    end
    discharge(~first);
    error_receipt(3, 3, 3, 0);
    hold_error(128);
    pay_error();
`ifdef P246_REAL_SOURCE
    // Probe the same physical client pins only after the error response
    // pays. Both adapters must locally deny reads as well as writes.
    probe_denied(2'b00, 3'd1);
    probe_denied(2'b11, 3'd1);
`endif
    check(requests[0] == 1 && requests[1] == 1 && payments[0] == 1 && payments[1] == 1
          && acknowledgements == 0 && paid_reports == 0 && !failure_fault && error_revoked == 3,
          "wrong actual per-lane issue count or false healthy acknowledgment");
    error_cmd_valid = 1;
    tick();
    error_cmd_valid = 0;
    check(error_protocol_fault && !error_cmd_ready && command_count == 1 && error_count == 1,
          "the paid identity cannot be spent twice");
endtask

task automatic reject_claim(input string reason);
    error_cmd_valid = 1;
    #1;
    check(!error_cmd_ready && !error_take, reason);
    tick();
    error_cmd_valid = 0;
    check(error_protocol_fault && !error_active && !cfg_route_pinned && cfg_req_valid == 0 && command_count == 0,
          "stale or unqualified claim crossed the old release boundary");
endtask

task automatic stall_before_fault;
    command_error();
    allow_cfg = 1;
    tick();
    allow_cfg = 0;
    stock_heads(1);
    independent_fault = 1;
    repeat (13) begin
        tick();
        check(cfg_req_valid == 2 && cfg_req_tag[1] === EXPECTED_REVOKE[15:8] && cfg_native_rsp_valid == 1
              && error_known == 3 && error_booked == 1 && error_cfg_owed == 1 && !error_rsp_valid,
              "scope fault retracted a stalled disable or consumed the other reply");
    end
    cfg_terminal_allow = 1;
    tick();
    cfg_terminal_allow = 0;
    stock_heads(0);
    allow_cfg = 2;
    tick();
    stock_heads(2);
    cfg_terminal_allow = 2;
    tick();
    cfg_terminal_allow = 0;
    stock_heads(0);
    check(error_protocol_fault && failure_fault && error_revoked == 3 && error_known == 3,
          "a later fault must record both honest disables without rehabilitating ownership");
    error_receipt(3, 3, 3, 1);
    pay_error();
endtask

`ifndef P246_REAL_SOURCE
task automatic ambiguous_lane(input int mode);
    both_owed(3);
    tick();
    cfg_terminal_allow = 3;
    case (mode)
        0: fixture_rsp_tag[0] = EXPECTED_REVOKE[7:0] ^ 8'h80;
        1: fixture_rsp_tag[0] = EXPECTED_REVOKE[15:8];
        2: fixture_rsp_status[0] = 2'd2;
        3: fixture_rsp_valid[0] = 0;
        4: fixture_rsp_status[0] = 2'bxx;
        5: fixture_rsp_tag[0] = 8'hzz;
        6: cfg_route_owned[0] = 0;
        7: begin
            cfg_terminal_allow = 2;
            extra_payment = 1;
        end
        8: dropped_payment = 1;
        9: extra_request = 1;
        10: fixture_rsp_valid[0] = 1'bx;
        default: $fatal(1, "unknown adversarial case");
    endcase
    #1;
    check(actual_revoke_paid == 2, "an ambiguous head or crossed take cannot cancel the unrelated honest lane");
    tick();
    cfg_route_owned = 3;
    extra_payment = 0;
    extra_request = 0;
    dropped_payment = 0;
    cfg_terminal_allow = 3;
    respond(1, EXPECTED_REVOKE, 4'b0101);
    repeat (128) begin
        tick();
        check(error_protocol_fault && failure_fault && error_booked == 3 && error_known == 2
              && error_revoked == 2 && error_cfg_owed == 1 && cfg_rsp_ready == 0
              && !error_rsp_valid && cfg_req_valid == 0 && actual_revoke_paid == 0,
              "a later restored head paid an ambiguous debt");
    end
endtask

task automatic four_state_errors;
    for (int mode = 0; mode < 11; ++mode) begin
        ambiguous_lane(mode);
    end
    command_error();
    corrupt_disable = 1;
    tick();
    corrupt_disable = 0;
    respond(3, EXPECTED_REVOKE, 4'b0101);
    cfg_terminal_allow = 3;
    #1;
    check(actual_revoke_paid == 2 && error_known == 2 && error_booked == 2,
          "a noncanonical physical disable cannot earn a matching payment");
    tick();
    respond(1, EXPECTED_REVOKE, 4'b0101);
    repeat (128) begin
        tick();
    end
    check(error_cfg_owed == 1 && error_revoked == 2 && error_known == 2 && !error_rsp_valid
          && failure_fault && error_protocol_fault, "corrupted actuator lost unresolved quarantine");

    // A known but unsuccessful physical payment discharges the response
    // debt. Unlike an exact REVOKED, it proves no permission state.
    both_owed(1);
    respond(3, EXPECTED_REVOKE, {2'd2,2'd1});
    cfg_terminal_allow = 3;
    #1;
    check(cfg_native_rsp_take == 3 && actual_revoke_paid == 1, "a non-REVOKED payment proved a permission");
    tick();
    respond(0, 0, 0);
    error_receipt(3, 1, 1, 1);
    check(error_protocol_fault && error_known == 1 && error_revoked == 1, "partial physical result was lost");
    pay_error();

    both_owed(3);
    cfg_terminal_allow = 2'bxz;
    repeat (9) begin
        tick();
        check(cfg_native_rsp_take == 0 && error_cfg_owed == 3 && error_revoked == 0 && !error_rsp_valid,
              "unknown native READY spent a disable response");
    end
    discharge(3);
    error_rsp_ready = 1'bx;
    hold_error(4);
    error_rsp_ready = 1'bz;
    hold_error(4);
    error_rsp_ready = 0;
    respond(1, EXPECTED_REVOKE, 4'b0101);
    hold_error(3);
    respond(0, 0, 0);
    check(error_protocol_fault && failure_fault && error_revoked == 3 && error_known == 2,
          "duplicate after the final edge needs a separate sticky diagnosis");
    error_receipt(3, 3, 3, 0);
    pay_error();

    wait_for_permission();
    error_cmd_prepare = 'x;
    reject_claim("unknown prepare ID claimed a source");
    wait_for_permission();
    permit_tag_mask = 'z;
    reject_claim("unknown private tag claimed a source");
    wait_for_permission();
    error_scope_live = 1'bx;
    reject_claim("ambiguous retained ownership supplied a command");
    wait_for_permission();
    grant_live = 1'bz;
    reject_claim("unknown C2 grant supplied a command");
    wait_for_permission();
    error_cmd_valid = 1'bx;
    tick();
    error_cmd_valid = 0;
    check(error_protocol_fault && !error_active && !error_cmd_ready && command_count == 0,
          "ambiguous command VALID created authority");
endtask
`endif

// A prior owner can discover collateral on the very edge that settles
// the last native response. Both receipts must describe their own edge.
task automatic observer_race(input logic [1:0] remaining, input logic duplicate);
    both_owed(3);
    if (remaining != 3) begin
        discharge(~remaining);
    end
    cfg_terminal_allow = remaining;
    verify_event = duplicate ? 7 : 0;
    extra_fault = !duplicate;
    #1;
    check(error_fault_sample && cfg_native_rsp_take == remaining && actual_revoke_paid == remaining
          && !error_rsp_valid && !error_protocol_fault && !failure_fault,
          "current collateral suppressed an actual native payment or arrived too early");
    tick();
    verify_event = 0;
    extra_fault = 0;
    cfg_terminal_allow = 0;
    stock_heads(0);
    check(failure_fault && error_protocol_fault && error_known == 3 && error_revoked == 3
          && payments[0] == 1 && payments[1] == 1 && !source_close_ack && !source_closed,
          "final native payment lost collateral, invented credit or permitted reuse");
    error_receipt(3, 3, 3, 1);
    pay_error();
endtask

`ifdef P248_REAL_VERIFY
task automatic stock_payment_boundaries;
    // Stall the physical return and the verifier receipt separately
    // so neither can discharge the other obligation.
    error_source();
    c3_history(1, 6);
    repeat (17) begin
        tick();
        check(failure_owed == 4'b1101 && !failure_valid && !error_permit && !error_active,
              "a delayed physical return discharged a verification debt");
    end
    c3_history(7, 10);
    repeat (11) begin
        tick();
        check(failure_owed == 1 && !failure_valid && !error_permit && !failure_fault,
              "the held verifier receipt completed the error early");
    end
    c3_history(11, 11);
    check(exact_failure && failure_owed == 0 && quarantine, "the verifier paid without a failure report");
    failure_pay();
    repeat (64) begin
        tick();
    end
    accept_error();
    allow_cfg = 3;
    tick();
    repeat (2) begin
        stock_heads(3);
        tick();
    end
    discharge(2);
    repeat (2) begin
        stock_heads(1);
        tick();
    end
    discharge(1);
    error_receipt(3, 3, 3, 0);
    pay_error();
    both_owed(3);
    discharge(1);
    media_error = 0;
    return_alias = 1;
    verify_event = 7;
    cfg_terminal_allow = 2;
    #1;
    check(actual_revoke_paid == 2 && error_fault_sample,
          "a stale C3 success canceled an independent CFG payment");
    tick();
    cfg_terminal_allow = 0;
    verify_event = 0;
    return_alias = 0;
    check(error_protocol_fault && failure_fault && !row_fault && error_revoked == 3,
          "a wrong upper-bit success erased the paid error or the current native payment");
    error_receipt(3, 3, 3, 1);
    pay_error();
endtask

task automatic retained_row_replays;
    logic [1:0] last;
    wait_for_permission();
    row_replay = 1;
    #1;
    check(row_paid && !row_fault && !failure_fault && error_permit && !error_cmd_ready,
          "waiting for a registered replay fault let the simultaneous claim through");
    reject_claim("a retired row command must veto the error transfer on its first edge");
    check(row_fault && !failure_fault && !error_permit, "wrong first replay diagnosis");
    tick();
    check(failure_fault && !error_active && !error_rsp_valid && cfg_req_valid == 0,
          "claim replay exposed a request or a fabricated receipt");
    command_error();
    row_replay = 1;
    #1;
    check(cfg_req_valid == 0 && cfg_native_take == 0, "replay created a new native request");
    tick();
    error_receipt(0, 3, 0, 1);
    pay_error();
    for (int mask = 1; mask <= 3; ++mask) begin
        last = 2'(mask);
        both_owed(3);
        if (last != 3) begin
            discharge(~last);
        end
        row_replay = 1;
        cfg_terminal_allow = last;
        #1;
        check(!row_fault && !failure_fault && actual_revoke_paid == last && cfg_native_rsp_take == last,
              "simultaneous stale command changed actual native credit");
        tick();
        cfg_terminal_allow = 0;
        check(row_fault && !failure_fault && error_protocol_fault && error_revoked == 3
              && error_known == 3 && payments[0] == 1 && payments[1] == 1,
              "missing current-edge veto or incorrect slot identity");
        error_receipt(3, 3, 3, 1);
        tick();
        check(failure_fault && row_fault, "lost the original observer's separate diagnosis");
        pay_error();
    end
    both_owed(3);
    discharge(3);
    hold_error(1);
    row_replay = 1;
    tick();
    error_receipt(3, 3, 3, 0);
    check(row_fault && error_protocol_fault && !failure_fault, "held packet replay was not diagnosed");
    tick();
    check(failure_fault, "held packet replay did not reach the prior owner");
    pay_error();
    both_owed(3);
    discharge(3);
    pay_error();
    row_replay = 1;
    repeat (64) begin
        tick();
        check(row_fault && error_protocol_fault && !error_rsp_valid && !error_permit && error_active
              && error_count == 1 && error_revoked == 3 && cfg_req_valid == 0,
              "a stale command reopened the sealed second result");
    end
endtask
`include "tb_second_source_error_timing.svh"
`endif

task automatic error_exercise;
    int prior_cases, prior_checks;
`ifdef P248_REAL_VERIFY
    int unsigned timing_seed;
`endif
    prior_cases = cases;
    prior_checks = checks;
    split_payments(2'b01);
    split_payments(2'b10);
    for (int pending = 1; pending <= 3; ++pending) begin
        observer_race(2'(pending), 1'b0);
        observer_race(2'(pending), 1'b1);
    end
    both_owed(3);
    discharge(3);
    hold_error(4);
    verify_event = 7;
    error_rsp_ready = 1;
    #1;
    error_receipt(3, 3, 3, 0);
    tick();
    verify_event = 0;
    check(error_count == 1 && error_protocol_fault && failure_fault && !error_rsp_valid
          && error_revoked == 3 && quarantine && !source_close_ack && !source_closed,
          "late return changed the accepted report or escaped quarantine");
    stall_before_fault();
    command_error();
    error_scope_live = 0;
    #1;
    check(cfg_req_valid == 0 && cfg_native_take == 0, "new disables issued after loss of scope");
    tick();
    error_receipt(0, 3, 0, 1);
    pay_error();
    both_owed(3);
    discharge(3);
    error_receipt(3, 3, 3, 0);
    independent_fault = 1;
    hold_error(17);
    check(error_protocol_fault && failure_fault, "late protocol fault must remain separate from the held report");
    pay_error();
    // Joint reset during each kind of unresolved ownership.
    both_owed(1);
    discharge(2);
    both_owed(2);
    discharge(1);
    both_owed(3);
    discharge(3);
    hold_error(4);
    command_error();
    failure_offer();
    repeat (128) begin
        tick();
    end
    reject_claim("unpaid failure must never grant cleanup");
    failure_offer();
    failure_pay();
    repeat (63) begin
        tick();
    end
    reject_claim("a command before the 64th quiet edge launched");
    reject_claim("an early held command became a later command");
    error_source();
    c3_history(1, 6);
    repeat (128) begin
        tick();
    end
    check(failure_owed == 4'b1101 && !failure_valid && !error_active, "denied native C3 response lost its debts");
    reject_claim("unpaid C3 read authorized source removal");
    failure_offer();
    grant_live = 0;
    tick();
    grant_live = 1;
    failure_pay();
    repeat (68) begin
        tick();
    end
    check(failure_fault && !error_permit, "scope recovery revived a paid but disqualified permission");
    reject_claim("earlier C2 grant loss was forgotten");
    wait_for_permission();
    verify_event = 7;
    reject_claim("a duplicate C3 response became source ownership");
    wait_for_permission();
    error_cmd_tag = error_cmd_tag ^ 8'h80;
    reject_claim("a low-seven alias cannot spend the permission");
    error_cmd_tag = consume_tag;
    reject_claim("restoring a stale command must not recover authority");
    wait_for_permission();
    error_cmd_epoch = error_cmd_epoch + 1;
    reject_claim("wrong epoch claimed the spent source");
    wait_for_permission();
    error_cmd_prepare = error_cmd_prepare + 1;
    reject_claim("wrong prepare ID claimed the spent source");
    wait_for_permission();
    permit_tag_mask = 8'h80;
    reject_claim("private permission alias crossed the identity check");
    wait_for_permission();
    permit_status_mask = 3'd1;
    reject_claim("private permission did not carry the actual read error");
    wait_for_permission();
    cmd_valid = 1;
    reject_claim("competing ordinary close crossed the transfer");
    wait_for_permission();
    p245_take = 1;
    reject_claim("P245 response competed with cleanup");
    wait_for_permission();
    error_handoff_ok = 0;
    reject_claim("unreleased installer allowed a claim");
    wait_for_permission();
    extra_fault = 1;
    reject_claim("fault coincident with a valid permission failed to veto it");
    error_source();
    selected = 0;
    c3_history(1, 11);
    repeat (66) begin
        tick();
    end
    reject_claim("unselected failure authorized cleanup");
    error_source();
    media_error = 0;
    c3_history(1, 11);
    repeat (66) begin
        tick();
    end
    reject_claim("verified success authorized error cleanup");
`ifndef P246_REAL_SOURCE
    four_state_errors();
`endif
    fresh();
    check(error_idle && !quarantine && !error_permit, "joint reset left an error receipt live");
`ifdef P246_REAL_SOURCE
    $display("SECOND_SOURCE_ERROR_STOCK_PASS cases=%0d checks=%0d", cases - prior_cases, checks - prior_checks);
`ifdef P248_REAL_VERIFY
    prior_cases = cases;
    prior_checks = checks;
    stock_payment_boundaries();
    retained_row_replays();
    fresh();
    check(error_idle && !row_paid && !row_fault && !failure_fault && !quarantine,
          "joint reset failed to clear the result and both terminal scopes");
    $display("SECOND_SOURCE_ERROR_ROW_PASS cases=%0d checks=%0d", cases - prior_cases, checks - prior_checks);
    if ($value$plusargs("TIMING_SEED=%d", timing_seed)) begin
        timed_schedules(timing_seed);
    end
`endif
`else
    $display("SECOND_SOURCE_ERROR_FOUR_PASS cases=%0d checks=%0d", cases - prior_cases, checks - prior_checks);
`endif
endtask
