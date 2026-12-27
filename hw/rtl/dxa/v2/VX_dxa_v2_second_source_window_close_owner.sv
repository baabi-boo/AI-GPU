// SPDX-License-Identifier: Apache-2.0

// Close the two actual read-only adapters of one second source. Observe
// all earlier client/data handshakes passively. This owner can only issue
// a canonical disable on each already-installed native CFG transport.
module VX_dxa_v2_second_source_window_close_owner #(
    parameter bit ENABLE_CLOSE        = 1'b0,
    parameter bit ENABLE_ERROR_REVOKE = 1'b0
) (
    input wire clk, reset, independent_fault,
    input wire first_source_close_take,
    input wire [31:0] first_closed_boot_id, first_closed_epoch,
    input wire second_boot_take,
    input wire [31:0] second_boot_id,
    input wire second_lease_confirmed,
    input wire [31:0] second_lease_epoch, second_lease_prepare,
    input wire [127:0] excluded_cfg_classes,
    input wire [1:0][127:0] retired_guard_classes,
    input wire retired_guard_frozen,

    // Post-selection actual stock requests and responses. Installation
    // is owned elsewhere; the same permanently-associated adapter's
    // accepted fields are escrowed, not inferred from its status echo.
    input wire [1:0] cfg_native_take, cfg_native_rsp_valid, cfg_native_rsp_take,
    input wire [1:0] cfg_native_enable, cfg_native_read, cfg_native_write,
    input wire [1:0][31:0] cfg_native_base, cfg_native_end,
    input wire [1:0][7:0] cfg_native_tag, cfg_native_rsp_tag,
    input wire [1:0][1:0] cfg_native_rsp_status,

    // Actual selected second-source feeder, and its two real Guard
    // clients strictly below the source adapters, not target or boot.
    input wire consume_take,
    input wire [31:0] consume_epoch, consume_prepare,
    input wire [7:0] consume_tag,
    input wire [47:0] consume_base,
    input wire [31:0] consume_bytes,
    input wire source_byte_take, source_byte_last,
    input wire source_terminal_take,
    input wire [7:0] source_terminal_tag,
    input wire [1:0] source_terminal_status,
    input wire [31:0] source_terminal_bytes,
    input wire source_terminal_corrected,
    input wire [1:0] guard_req_valid, guard_req_take, guard_rsp_valid, guard_rsp_take,
    input wire [1:0][1:0] guard_req_op, guard_rsp_op,
    input wire [1:0][24:0] guard_req_beat,
    input wire [1:0][7:0] guard_req_tag, guard_rsp_tag,
    input wire [1:0][63:0] guard_req_strobe,
    input wire [1:0] guard_rsp_error, guard_rsp_corrected,
    input wire [1:0] source_slot_idle,
    input wire source_phy_idle,

    // The existing P245 report has paid; logical source/writer fences,
    // lower release, and physical emptiness are separate observations.
    input wire p245_take,
    input wire [31:0] p245_epoch, p245_prepare,
    input wire [7:0] p245_desc,
    input wire [3:0] p245_region,
    input wire [4:0] p245_owner,
    input wire [1:0] p245_status, p245_seen,
    input wire p245_lower_paid, p245_stock_empty, p245_reuse_witness,
    input wire previous_routes_fenced,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_epoch, cmd_prepare,
    input wire [7:0] cmd_source_tag,

    // Binder must never move either selected raw CFG request or reply
    // after book. Allowed terminal backpressure is not a replacement mux.
    input wire [1:0] cfg_route_owned, cfg_req_ready, cfg_terminal_allow,
    output wire [1:0] cfg_req_valid, cfg_rsp_ready,
    output wire [1:0][7:0] cfg_req_tag,
    output wire [1:0] cfg_req_enable, cfg_req_read, cfg_req_write,
    output wire [1:0][31:0] cfg_req_base, cfg_req_end,
    output wire cfg_route_pinned,
    output wire [1:0] cfg_owed, actual_revoke_paid,
    output wire [127:0] reserved_cfg_classes, accepted_guard_classes,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [31:0] rsp_epoch, rsp_prepare,
    output wire [7:0] rsp_source_tag, rsp_p245_desc,
    output wire [1:0][7:0] rsp_install_tag, rsp_revoke_tag,
    output wire [1:0] rsp_status, rsp_native_revoked,
    output wire source_closed, source_close_ack, protocol_fault,
    output wire [31:0]     second_closed_epoch,
    output wire [31:0]     second_closed_prepare,

    // Passive evidence of the spent data path while the same lease is
    // still held. Neither this witness nor a quiet PHY permits a close.
    output wire            source_fence_valid,
    output wire [31:0]     source_fence_epoch,
    output wire [31:0]     source_fence_prepare,
    output wire [7:0]      source_fence_tag,
    output wire [1:0]      source_installed,
    output wire [1:0]      source_revoked,
    output wire [1:0]      source_guard_owed,

    // The independent failure observer and the explicit command must
    // identify this spent source. Neither permits a healthy retirement.
    input  wire            error_permit,
    input  wire [31:0]     error_permit_epoch,
    input  wire [31:0]     error_permit_prepare,
    input  wire [7:0]      error_permit_tag,
    input  wire [2:0]      error_permit_status,
    input  wire            error_scope_live,
    input  wire            error_handoff_ok,
    input  wire            error_fault_sample,
    input  wire            error_cmd_valid,
    output wire            error_cmd_ready,
    input  wire [31:0]     error_cmd_epoch,
    input  wire [31:0]     error_cmd_prepare,
    input  wire [7:0]      error_cmd_tag,
    output wire            error_active,
    output wire            error_protocol_fault,
    output wire [1:0]      error_booked,
    output wire [1:0]      error_cfg_owed,
    output wire [1:0]      error_known,
    output wire [1:0]      error_revoked,
    output wire            error_rsp_valid,
    input  wire            error_rsp_ready,
    output wire [31:0]     error_rsp_epoch,
    output wire [31:0]     error_rsp_prepare,
    output wire [7:0]      error_rsp_source_tag,
    output wire [1:0][7:0] error_rsp_install_tag,
    output wire [1:0][7:0] error_rsp_revoke_tag,
    output wire [2:0]      error_rsp_read_status,
    output wire [1:0]      error_rsp_booked,
    output wire [1:0]      error_rsp_known,
    output wire [1:0]      error_rsp_revoked,
    output wire            error_rsp_cleanup_fault
);
    localparam logic [31:0] SOURCE_BASE = 32'h240, SOURCE_END = 32'h300;
    localparam logic [1:0] READ = 2'd0, INSTALLED = 2'd0, REVOKED = 2'd1;
    localparam logic [1:0] OK = 2'd0, PROTOCOL = 2'd3;
    localparam logic [7:0] REVOKE_XOR = 8'h3d;
    if (ENABLE_ERROR_REVOKE && !ENABLE_CLOSE) begin : g_invalid_revoke
        initial $fatal(1, "error revoke requires the source closer");
    end
    typedef enum logic [3:0] {WAIT_FIRST, WAIT_BOOT, WAIT_LEASE, WAIT_INSTALL, WAIT_CONSUME,
        STREAMING, WAIT_RETIRE, ARMED, CLOSE, REPORT, SETTLE, SEALED, PARK,
        ERROR_CLOSE, ERROR_REPORT, ERROR_SEALED} phase_t;
    phase_t phase_q;
    logic [31:0] first_boot_q, first_epoch_q, epoch_q, prepare_q;
    logic [31:0] source_bytes_q, bytes_q;
    logic [7:0] source_tag_q, p245_desc_q;
    logic [2:0] wanted_beats_q, covered_q;
    logic [1:0] reserved_q, installed_q, booked_q, mapped_q, held_q, terminal_q, revoked_q, refused_q;
    logic [1:0][7:0] install_tag_q;
    logic [1:0] status_q;
    logic source_last_q, fault_q, quiet_q, pinned_q, ack_q;
    logic error_rejected_q;
    logic [2:0] error_status_q;
    logic [1:0] error_unknown_q, error_unmapped_q, error_stalled_q, error_snapshot_q;
    logic [1:0][1:0] error_head_status_q;

    function automatic bit known(input logic parity);
        return parity === 1'b0 || parity === 1'b1;
    endfunction
    function automatic logic [127:0] classes(input logic [6:0] tag);
        return (128'd1 << tag) | (128'd1 << (tag ^ REVOKE_XOR[6:0]));
    endfunction
    function automatic logic [2:0] covered_by(input logic [47:0] base, input logic [48:0] limit);
        logic [2:0] result;
        for (int i=0; i<3; ++i)
            result[i] = {1'b0,base} < 49'(SOURCE_BASE + 32'((i+1)*64))
                && limit > 49'(SOURCE_BASE + 32'(i*64));
        return result;
    endfunction
    function automatic logic [2:0] beat_bit(input logic [24:0] beat);
        case (beat)
            25'd9: return 3'b001;
            25'd10: return 3'b010;
            25'd11: return 3'b100;
            default: return 3'b000;
        endcase
    endfunction

    wire live = ENABLE_CLOSE && reset === 1'b0;
    wire good_first = phase_q == WAIT_FIRST && first_source_close_take === 1'b1
        && known(^{first_closed_boot_id,first_closed_epoch}) && first_closed_boot_id != 0 && first_closed_epoch != 0;
    wire good_boot = phase_q == WAIT_BOOT && second_boot_take === 1'b1 && known(^second_boot_id)
        && second_boot_id > first_boot_q && second_boot_id > first_epoch_q;
    wire good_lease = phase_q == WAIT_LEASE && second_lease_confirmed === 1'b1
        && second_lease_epoch === epoch_q && known(^second_lease_prepare) && second_lease_prepare != 0;
    wire keep_lease = phase_q >= WAIT_INSTALL && phase_q <= STREAMING;
    wire exact_lease = second_lease_confirmed === 1'b1 && second_lease_epoch === epoch_q
        && second_lease_prepare === prepare_q;
    wire [48:0] consume_end = {1'b0,consume_base} + {17'd0,consume_bytes};
    wire good_consume = phase_q == WAIT_CONSUME && consume_take === 1'b1 && exact_lease
        && retired_guard_frozen === 1'b1 && known(^retired_guard_classes)
        && {consume_epoch,consume_prepare} === {epoch_q,prepare_q}
        && known(^{consume_tag,consume_base,consume_bytes}) && consume_bytes != 0
        && consume_base >= 48'(SOURCE_BASE) && consume_end <= 49'(SOURCE_END);
    wire good_byte = phase_q == STREAMING && source_byte_take === 1'b1 && !source_last_q
        && bytes_q < source_bytes_q && source_byte_last === (bytes_q + 32'd1 == source_bytes_q);

    wire [1:0] read_owed, bad_read;
    wire [1:0][2:0] paid_beats;
    wire [1:0][127:0] used_guard, cfg_classes;
    wire slots_idle = {guard_req_valid,guard_req_take,guard_rsp_valid,guard_rsp_take,read_owed} === '0
        && source_slot_idle === 2'b11;
    wire no_source_data = slots_idle && source_phy_idle === 1'b1;
    wire good_source_end = phase_q == STREAMING && source_terminal_take === 1'b1
        && source_last_q && bytes_q === source_bytes_q && covered_q === wanted_beats_q
        && no_source_data && source_terminal_tag === source_tag_q && source_terminal_bytes === source_bytes_q
        && {source_terminal_status,source_terminal_corrected} === 3'b000;
    wire safe_old = previous_routes_fenced === 1'b1 && p245_stock_empty === 1'b1 && no_source_data;
    wire good_p245 = phase_q == WAIT_RETIRE && p245_take === 1'b1 && safe_old
        && {p245_epoch,p245_prepare} === {epoch_q,prepare_q} && known(^p245_desc)
        && {p245_region,p245_owner,p245_status,p245_seen,p245_lower_paid} === {4'd1,5'd2,2'd0,2'b11,1'b1};
    wire good_cmd = {cmd_epoch,cmd_prepare,cmd_source_tag} === {epoch_q,prepare_q,source_tag_q};

    wire [1:0] want_install, native_install, install_seen, install_pay;
    wire [1:0] revoke_book, revoke_mapped, reply_owned, revoke_pay, revoke_proven, skipped;
    wire [1:0] bad_cfg_request, bad_cfg_head, bad_cfg_pay;
    wire [1:0] done_after = terminal_q | revoke_pay | skipped;
    wire [1:0] revoked_after = revoked_q | revoke_proven;
    wire [127:0] reservations = cfg_classes[0] | cfg_classes[1];
    wire complete_exclusions = known(^excluded_cfg_classes) && excluded_cfg_classes != '0;
    wire namespace_ok = complete_exclusions && (excluded_cfg_classes & reservations) === '0;
    wire raw_cfg_idle = {cfg_native_take,cfg_native_rsp_valid,cfg_native_rsp_take} === '0;
    wire route_ok = cfg_route_owned === 2'b11;
    wire error_live = live && ENABLE_ERROR_REVOKE;
    wire error_close = ENABLE_ERROR_REVOKE && phase_q == ERROR_CLOSE;
    assign error_active = error_live && (error_close || phase_q == ERROR_REPORT || phase_q == ERROR_SEALED);
    // Only sample this cross-owner input in state updates. In particular
    // it cannot cancel a held CFG, change READY or edit an offered report.
    wire error_incident = error_active && error_fault_sample !== 1'b0;
    wire close_phase = phase_q == CLOSE || error_close;
    wire [1:0] error_bad_head, error_bad_pay, error_ambiguous, error_unmapped;
    wire [1:0] unknown_after = error_unknown_q | error_ambiguous;
    wire [1:0] unmapped_after = error_unmapped_q | error_unmapped;
    wire safe_error = error_scope_live === 1'b1 && exact_lease && no_source_data
        && {cmd_valid,p245_take,p245_stock_empty,p245_reuse_witness,previous_routes_fenced} === '0
        && retired_guard_frozen === 1'b1 && known(^retired_guard_classes)
        && (reservations & (retired_guard_classes[0] | retired_guard_classes[1]
                         | used_guard[0] | used_guard[1])) === '0;
    wire veto_error = !safe_error || error_cmd_valid !== 1'b0 || error_rejected_q;
    wire event_fault = (first_source_close_take !== 1'b0 && !good_first)
        || (second_boot_take !== 1'b0 && !good_boot)
        || (phase_q == WAIT_LEASE && second_lease_confirmed !== 1'b0 && !good_lease)
        || (keep_lease && !exact_lease) || (consume_take !== 1'b0 && !good_consume)
        || (source_byte_take !== 1'b0 && !good_byte) || (source_terminal_take !== 1'b0 && !good_source_end)
        || (p245_take !== 1'b0 && !good_p245);
    // No actuator-to-audit return arc. Sampling the actual post-mux
    // take supplies the later proof, rather than controlling this VALID.
    wire block_new = fault_q || independent_fault !== 1'b0 || (error_close ? veto_error : !safe_old) || !route_ok
        || !namespace_ok || event_fault || (|bad_cfg_head) || (|bad_read);
    wire fault_now = independent_fault !== 1'b0 || event_fault
        || (|bad_read) || (|bad_cfg_request) || (|bad_cfg_head) || (|bad_cfg_pay)
        || (phase_q == SEALED && (previous_routes_fenced !== 1'b1 || !no_source_data))
        || (phase_q >= WAIT_INSTALL && phase_q <= SETTLE && !namespace_ok)
        || (phase_q >= ARMED && phase_q <= SETTLE && !safe_old)
        || (error_active && (veto_error || !namespace_ok || (|error_ambiguous)))
        || (pinned_q && !route_ok)
        || (phase_q == ARMED && cmd_valid !== 1'b0 && (cmd_valid !== 1'b1 || !good_cmd));
    wire fault_active = fault_now || fault_q;
    assign cmd_ready = live && phase_q == ARMED && !fault_active && quiet_q && good_cmd && safe_old
        && route_ok && raw_cfg_idle && p245_reuse_witness === 1'b1;
    wire book = cmd_ready && cmd_valid === 1'b1;
    assign cfg_route_pinned = live && pinned_q;
    assign cfg_owed = live ? booked_q & ~terminal_q : '0;
    assign actual_revoke_paid = live ? revoke_proven : '0;
    assign reserved_cfg_classes = live ? reservations : '0;
    assign accepted_guard_classes = live ? used_guard[0] | used_guard[1] : '0;
    // Keep the passive identity observable when the independent C3 read
    // occupies the shared PHY. A valid data fence still requires PHY idle.
    wire source_bound = live && phase_q == WAIT_RETIRE && !fault_active && exact_lease
        && source_last_q && slots_idle && route_ok && raw_cfg_idle && p245_take === 1'b0
        && installed_q === 2'b11 && revoked_q === 2'b00;
    assign source_fence_valid = source_bound && source_phy_idle === 1'b1;
    assign {source_fence_epoch,source_fence_prepare,source_fence_tag} =
        (source_bound || error_active) ? {epoch_q,prepare_q,source_tag_q} : '0;
    assign {source_installed,source_revoked,source_guard_owed} =
        live ? {installed_q,revoked_q,read_owed} : '0;

    // No presented but unaccepted request may silently become a command
    // for a later generation. Early, stale and competing claims leave
    // the ordinary path untouched and poison this option through reset.
    wire [71:0] identity = {epoch_q,prepare_q,source_tag_q};
    assign error_cmd_ready = error_live && source_fence_valid && safe_error && error_handoff_ok === 1'b1
        && !error_rejected_q && error_permit === 1'b1 && error_permit_status === 3'd5
        && {error_permit_epoch,error_permit_prepare,error_permit_tag} === identity
        && {error_cmd_epoch,error_cmd_prepare,error_cmd_tag} === identity;
    wire error_book = error_cmd_ready && error_cmd_valid === 1'b1;
    wire error_reject = error_live && error_cmd_valid !== 1'b0 && !error_book;
    assign error_protocol_fault = error_live && (error_rejected_q || (error_active && fault_q));
    assign error_booked = error_active ? mapped_q : '0;
    assign error_cfg_owed = error_active ? (cfg_owed | error_unmapped_q) : '0;
    assign error_known = error_active ? ~error_unknown_q : '0;
    assign error_revoked = error_active ? revoked_q : '0;

    // The only actuator in this block is a stock permission-removing
    // CFG. No data op/request, source reopen or alternative PHY port.
    assign {cfg_req_enable,cfg_req_read,cfg_req_write,cfg_req_base,cfg_req_end} = '0;
    for (genvar g=0; g<2; ++g) begin : g_lane
        localparam int OTHER=1-g;
        wire [7:0] disable_tag = install_tag_q[g] ^ REVOKE_XOR;
        wire [127:0] candidate = classes(cfg_native_tag[g][6:0]);
        assign cfg_classes[g] = reserved_q[g] ? classes(install_tag_q[g][6:0]) : '0;
        assign want_install[g] = phase_q == WAIT_INSTALL && !reserved_q[g] && cfg_native_take[g] === 1'b1
            && {cfg_native_enable[g],cfg_native_read[g],cfg_native_write[g]} === 3'b110
            && cfg_native_base[g] === SOURCE_BASE && cfg_native_end[g] === SOURCE_END
            && known(^cfg_native_tag[g]) && cfg_native_tag[g][6:0] != 7'd0
            && cfg_native_tag[g][6:0] != REVOKE_XOR[6:0] && complete_exclusions
            && (candidate & (excluded_cfg_classes | cfg_classes[OTHER])) === '0;
        assign native_install[g] = want_install[g] && (!want_install[OTHER]
            || (candidate & classes(cfg_native_tag[OTHER][6:0])) === '0);
        assign install_seen[g] = phase_q == WAIT_INSTALL && reserved_q[g] && !installed_q[g]
            && cfg_native_rsp_valid[g] === 1'b1 && cfg_native_rsp_tag[g] === install_tag_q[g]
            && cfg_native_rsp_status[g] === INSTALLED;
        assign install_pay[g] = install_seen[g] && cfg_native_rsp_take[g] === 1'b1;

        assign cfg_req_valid[g] = live && close_phase && !booked_q[g] && !terminal_q[g]
            && (held_q[g] || !block_new);
        assign cfg_req_tag[g] = cfg_req_valid[g] ? disable_tag : '0;
        // Even a contradictory native take prevents a second issue.
        // A receipt requires both edges and the actual selected fields.
        assign revoke_book[g] = cfg_req_valid[g] && (cfg_req_ready[g] === 1'b1
            || (error_close && cfg_native_take[g] === 1'b1));
        assign revoke_mapped[g] = revoke_book[g] && cfg_native_take[g] === 1'b1
            && (!error_close || {cfg_req_ready[g],cfg_route_owned[g]} === 2'b11)
            && {cfg_native_enable[g],cfg_native_read[g],cfg_native_write[g],
                cfg_native_base[g],cfg_native_end[g]} === '0 && cfg_native_tag[g] === disable_tag;
        assign error_bad_head[g] = error_close && error_stalled_q[g]
            && {cfg_native_rsp_valid[g],cfg_native_rsp_tag[g],cfg_native_rsp_status[g]}
                !== {1'b1,disable_tag,error_head_status_q[g]};
        assign reply_owned[g] = close_phase && booked_q[g] && !terminal_q[g] && !refused_q[g]
            && (!error_close || (mapped_q[g] && !error_unknown_q[g] && !error_bad_head[g]
                && cfg_route_owned[g] === 1'b1))
            && cfg_native_rsp_valid[g] === 1'b1 && cfg_native_rsp_tag[g] === disable_tag
            && known(^cfg_native_rsp_status[g]);
        assign cfg_rsp_ready[g] = live && reply_owned[g] && cfg_terminal_allow[g] === 1'b1;
        assign revoke_pay[g] = cfg_rsp_ready[g] && cfg_native_rsp_take[g] === 1'b1
            && (!error_close || !bad_cfg_request[g]);
        assign revoke_proven[g] = revoke_pay[g] && mapped_q[g] && cfg_native_rsp_status[g] === REVOKED;
        assign skipped[g] = close_phase && !booked_q[g] && !terminal_q[g] && !cfg_req_valid[g];
        assign bad_cfg_request[g] = (cfg_native_take[g] !== 1'b0 && !(native_install[g] || revoke_mapped[g]))
            || (revoke_book[g] && !revoke_mapped[g]);
        assign bad_cfg_head[g] = cfg_native_rsp_valid[g] !== 1'b0 && !(install_seen[g] || reply_owned[g]);
        assign bad_cfg_pay[g] = (cfg_native_rsp_take[g] !== 1'b0 && !(install_pay[g] || revoke_pay[g]))
            || (revoke_pay[g] && !revoke_proven[g]);
        // Never let a moved head, dropped take or recovered route fill
        // an ambiguous debt. The other lane remains independently payable.
        assign error_bad_pay[g] = error_close && cfg_rsp_ready[g] && cfg_native_rsp_take[g] !== 1'b1;
        assign error_unmapped[g] = error_active && cfg_native_take[g] !== 1'b0 && !revoke_mapped[g];
        assign error_ambiguous[g] = error_active && (bad_cfg_request[g] || bad_cfg_head[g] || bad_cfg_pay[g]
            || error_bad_head[g] || error_bad_pay[g] || cfg_route_owned[g] !== 1'b1);

        logic owed_q;
        logic [7:0] native_tag_q;
        logic [2:0] native_beat_q;
        logic [127:0] used_q;
        wire [2:0] offered_beat = beat_bit(guard_req_beat[g]);
        wire request_owned = phase_q == STREAMING && !owed_q && guard_req_valid[g] === 1'b1
            && guard_req_op[g] === READ && guard_req_strobe[g] === '0
            && offered_beat != 0 && (offered_beat & wanted_beats_q) === offered_beat
            && retired_guard_frozen === 1'b1 && known(^{guard_req_tag[g],retired_guard_classes[g]})
            && retired_guard_classes[g][guard_req_tag[g][6:0]] === 1'b0
            && used_q[guard_req_tag[g][6:0]] === 1'b0;
        wire read_book = request_owned && guard_req_take[g] === 1'b1;
        wire read_head = owed_q && guard_rsp_valid[g] === 1'b1
            && guard_rsp_op[g] === READ && guard_rsp_tag[g] === native_tag_q;
        wire read_pay = read_head && guard_rsp_take[g] === 1'b1;
        wire read_clean = read_pay && {guard_rsp_error[g],guard_rsp_corrected[g]} === 2'b00;
        assign read_owed[g] = owed_q;
        assign bad_read[g] = (guard_req_valid[g] !== 1'b0 && !request_owned)
            || (guard_req_take[g] !== 1'b0 && !read_book)
            || (guard_rsp_valid[g] !== 1'b0 && !read_head)
            || (guard_rsp_take[g] !== 1'b0 && !read_clean);
        assign paid_beats[g] = read_clean ? native_beat_q : '0;
        assign used_guard[g] = used_q;
        always_ff @(posedge clk) begin
            if (reset === 1'b1)
                {owed_q,native_tag_q,native_beat_q,used_q} <= '0;
            else if (live) begin
                if (read_book) begin
                    owed_q <= 1'b1;
                    native_tag_q <= guard_req_tag[g];
                    native_beat_q <= offered_beat;
                    used_q[guard_req_tag[g][6:0]] <= 1'b1;
                end else if (read_pay) owed_q <= 1'b0;
            end
        end
    end

    assign rsp_valid = live && phase_q == REPORT;
    assign {rsp_epoch,rsp_prepare,rsp_source_tag,rsp_p245_desc,rsp_status,rsp_native_revoked} = rsp_valid
        ? {epoch_q,prepare_q,source_tag_q,p245_desc_q,status_q,revoked_q} : '0;
    assign rsp_install_tag = rsp_valid ? install_tag_q : '0;
    assign rsp_revoke_tag = rsp_valid ? install_tag_q ^ {2{REVOKE_XOR}} : '0;
    wire pay = rsp_valid && rsp_ready === 1'b1;
    assign source_closed = live && phase_q == SEALED && !fault_active;
    assign source_close_ack = source_closed && ack_q;
    assign {second_closed_epoch,second_closed_prepare} = source_close_ack ? {epoch_q,prepare_q} : '0;
    assign protocol_fault = live && fault_q;

    // A healthy closure cannot be paid here. The error receipt describes
    // the last discharge edge. Later faults only affect the live monitors.
    assign error_rsp_valid = error_live && phase_q == ERROR_REPORT;
    assign {error_rsp_epoch,error_rsp_prepare,error_rsp_source_tag,error_rsp_read_status} =
        error_rsp_valid ? {identity,error_status_q} : '0;
    assign error_rsp_install_tag = error_rsp_valid ? install_tag_q : '0;
    assign error_rsp_revoke_tag = error_rsp_valid ? install_tag_q ^ {2{REVOKE_XOR}} : '0;
    assign {error_rsp_booked,error_rsp_known,error_rsp_revoked} =
        error_rsp_valid ? {mapped_q,error_snapshot_q,revoked_q} : '0;
    assign error_rsp_cleanup_fault = error_rsp_valid && status_q == PROTOCOL;
    wire error_pay = error_rsp_valid && error_rsp_ready === 1'b1;

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            phase_q <= WAIT_FIRST;
            {error_rejected_q,error_status_q,error_unknown_q,error_unmapped_q,error_stalled_q,
             error_snapshot_q,error_head_status_q} <= '0;
            {first_boot_q,first_epoch_q,epoch_q,prepare_q,source_bytes_q,bytes_q,source_tag_q,p245_desc_q,
             wanted_beats_q,covered_q,reserved_q,installed_q,booked_q,mapped_q,held_q,terminal_q,revoked_q,refused_q,
             install_tag_q,status_q,source_last_q,fault_q,quiet_q,pinned_q,ack_q} <= '0;
        end else if (live) begin
            if (error_reject) begin
                error_rejected_q <= 1'b1;
            end
            if (error_active) begin
                error_unknown_q <= unknown_after;
                error_unmapped_q <= unmapped_after;
                error_stalled_q <= reply_owned & ~revoke_pay;
                error_head_status_q <= cfg_native_rsp_status;
            end
            fault_q <= fault_active || error_incident;
            quiet_q <= phase_q == ARMED && safe_old && raw_cfg_idle && route_ok && p245_reuse_witness === 1'b1;
            ack_q <= 1'b0;
            held_q <= cfg_req_valid & ~revoke_book;
            for (int i=0; i<2; ++i) begin
                if (native_install[i]) install_tag_q[i] <= cfg_native_tag[i];
                if (cfg_native_rsp_valid[i] === 1'b0) refused_q[i] <= 1'b0;
                else if (bad_cfg_head[i]) refused_q[i] <= 1'b1;
            end
            reserved_q <= reserved_q | native_install;
            installed_q <= installed_q | install_pay;
            covered_q <= covered_q | paid_beats[0] | paid_beats[1];
            if (good_byte) begin
                bytes_q <= bytes_q + 32'd1;
                source_last_q <= source_byte_last;
            end
            if (close_phase) begin
                booked_q <= booked_q | revoke_book;
                mapped_q <= mapped_q | revoke_mapped;
                terminal_q <= done_after;
                revoked_q <= revoked_after;
            end

            case (phase_q)
                WAIT_FIRST: if (fault_active) phase_q <= PARK;
                    else if (good_first) begin
                        {first_boot_q, first_epoch_q} <= {first_closed_boot_id,first_closed_epoch};
                        phase_q <= WAIT_BOOT;
                    end
                WAIT_BOOT: if (fault_active) phase_q <= PARK;
                    else if (good_boot) begin epoch_q <= second_boot_id; phase_q <= WAIT_LEASE; end
                WAIT_LEASE: if (fault_active) phase_q <= PARK;
                    else if (good_lease) begin prepare_q <= second_lease_prepare; phase_q <= WAIT_INSTALL; end
                WAIT_INSTALL: if (fault_active) phase_q <= PARK;
                    else if ((installed_q | install_pay) === 2'b11) phase_q <= WAIT_CONSUME;
                WAIT_CONSUME: if (fault_active) phase_q <= PARK;
                    else if (good_consume) begin
                        {source_tag_q,source_bytes_q} <= {consume_tag,consume_bytes};
                        wanted_beats_q <= covered_by(consume_base,consume_end);
                        phase_q <= STREAMING;
                    end
                STREAMING: if (fault_active) phase_q <= PARK;
                    else if (good_source_end) phase_q <= WAIT_RETIRE;
                WAIT_RETIRE: if (fault_active) phase_q <= PARK;
                    else if (good_p245) begin p245_desc_q <= p245_desc; phase_q <= ARMED; end
                    else if (error_book) begin
                        pinned_q <= 1'b1;
                        error_status_q <= error_permit_status;
                        phase_q <= ERROR_CLOSE;
                    end
                ARMED: if (fault_active) phase_q <= PARK;
                    else if (book) begin pinned_q <= 1'b1; phase_q <= CLOSE; end
                CLOSE: if (done_after === 2'b11) begin
                    status_q <= revoked_after === 2'b11 && !fault_active ? OK : PROTOCOL;
                    phase_q <= REPORT;
                end
                REPORT: if (pay) begin
                    if (status_q == OK && !fault_active) phase_q <= SETTLE;
                    else phase_q <= PARK;
                end
                SETTLE: if (fault_active) phase_q <= PARK;
                    else begin phase_q <= SEALED; ack_q <= 1'b1; end
                ERROR_CLOSE: if (done_after === 2'b11 && unmapped_after === 2'b00) begin
                    status_q <= revoked_after === 2'b11 && !fault_active && !error_incident ? OK : PROTOCOL;
                    error_snapshot_q <= ~unknown_after;
                    phase_q <= ERROR_REPORT;
                end
                ERROR_REPORT: if (error_pay) begin
                    phase_q <= ERROR_SEALED;
                end
                SEALED, PARK, ERROR_SEALED: ;
                default: begin phase_q <= PARK; fault_q <= 1'b1; end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (!live)
        source_fence_valid |-> !cmd_ready && !source_closed && !rsp_valid && !cfg_route_pinned
            && cfg_owed == 2'b00 && source_guard_owed == 2'b00 && covered_q == wanted_beats_q
            && bytes_q == source_bytes_q && source_installed == 2'b11 && source_revoked == 2'b00);
    for (genvar slot=0; slot<2; ++slot) begin : g_contract
        assert property (@(posedge clk) disable iff (!live)
            cfg_req_valid[slot] && !revoke_book[slot] |=> cfg_req_valid[slot] && $stable(cfg_req_tag[slot]));
        assert property (@(posedge clk) disable iff (!live)
            actual_revoke_paid[slot] |-> cfg_owed[slot] && cfg_native_rsp_take[slot] && cfg_route_pinned);
    end
    assert property (@(posedge clk) disable iff (!live)
        rsp_valid && !pay |=> rsp_valid && $stable({rsp_epoch,rsp_prepare,rsp_source_tag,rsp_p245_desc,
                                                   rsp_install_tag,rsp_revoke_tag,rsp_status,rsp_native_revoked}));
    assert property (@(posedge clk) disable iff (!live)
        rsp_valid && rsp_status == OK |-> rsp_native_revoked == 2'b11 && cfg_owed == 2'b00);
    assert property (@(posedge clk) disable iff (!live)
        source_close_ack |-> source_closed && cfg_route_pinned && !rsp_valid && cfg_req_valid == 2'b00 && cfg_owed == 2'b00);
    assert property (@(posedge clk) disable iff (!live)
        cfg_route_pinned |=> cfg_route_pinned && !cmd_ready);
    assert property (@(posedge clk) disable iff (!live)
        error_book |-> source_fence_valid && !cmd_ready && !good_p245 && error_permit && cfg_owed == 0);
    assert property (@(posedge clk) disable iff (!live)
        error_active |-> cfg_route_pinned && !cmd_ready && !rsp_valid && !error_cmd_ready
            && !source_closed && !source_close_ack && !source_fence_valid);
    assert property (@(posedge clk) disable iff (!live)
        error_active |=> error_active);
    assert property (@(posedge clk) disable iff (!live)
        error_incident |=> error_protocol_fault);
    assert property (@(posedge clk) disable iff (!live)
        error_close && error_incident |=> !error_rsp_valid || error_rsp_cleanup_fault);
    assert property (@(posedge clk) disable iff (!live)
        error_rsp_valid && !error_pay |=> error_rsp_valid && $stable({error_rsp_epoch,error_rsp_prepare,
            error_rsp_source_tag,error_rsp_install_tag,error_rsp_revoke_tag,error_rsp_read_status,
            error_rsp_booked,error_rsp_known,error_rsp_revoked,error_rsp_cleanup_fault}));
    assert property (@(posedge clk) disable iff (!live)
        error_rsp_valid |-> error_active && error_rsp_read_status == 5 && cfg_req_valid == 0
            && (error_rsp_cleanup_fault || {error_rsp_booked,error_rsp_known,error_rsp_revoked} == 6'h3f));
    assert property (@(posedge clk) disable iff (!live)
        $rose(error_rsp_valid) |-> error_cfg_owed == 0);
    assert property (@(posedge clk) disable iff (!live)
        error_pay |=> error_active && !error_rsp_valid && phase_q == ERROR_SEALED);
`endif
endmodule
