// SPDX-License-Identifier: Apache-2.0

// Observe one paid WRITE and the following verification on the actual
// second destination. This owner has no data, grant, release or reuse
// actuator. Each input ending in _take or _pay is an accepted transfer.
module VX_dxa_v2_second_read_failure_owner #(
    parameter bit ENABLE_FAILURE       = 1'b0,
    parameter bit ENABLE_SOURCE_REVOKE = 1'b0
) (
    input  wire        clk,
    input  wire        reset,
    input  wire        independent_fault,

    // The source closer has checked the real installs, last byte, matching
    // feeder terminal, Guard payments and route handoff. The lease is live.
    input  wire        source_fence_valid,
    input  wire [31:0] source_fence_epoch,
    input  wire [31:0] source_fence_prepare,
    input  wire [7:0]  source_fence_tag,
    input  wire [1:0]  source_installed,
    input  wire [1:0]  source_revoked,
    input  wire [1:0]  source_cfg_owed,
    input  wire [1:0]  source_guard_owed,
    input  wire        data_quiet,
    input  wire        lease_live,
    input  wire [31:0] lease_epoch,
    input  wire [31:0] lease_prepare,
    input  wire        write_grant_live,
    input  wire [31:0] write_grant_epoch,
    input  wire [63:0] write_grant_base,
    input  wire [63:0] write_grant_end,
    input  wire        host_valid,
    input  wire        reuse_witness,

    // The closer owns both CFG sockets. It can claim this permission
    // only with a separate, matching command after the quiet interval.
    input  wire        source_revoke_take,
    input  wire        source_revoke_active,
    input  wire [1:0]  source_revoke_known,
    output wire        source_revoke_permit,
    output wire [31:0] source_revoke_epoch,
    output wire [31:0] source_revoke_prepare,
    output wire [7:0]  source_revoke_tag,
    output wire [2:0]  source_revoke_status,
    output wire        source_revoke_fault_sample,

    input  wire        write_pay,
    input  wire [31:0] write_epoch,
    input  wire [31:0] write_prepare,
    input  wire [7:0]  write_desc,
    input  wire [7:0]  write_tag,
    input  wire [63:0] write_destination,
    input  wire [1:0]  write_status,
    input  wire        write_paid,
    input  wire [2:0]  write_window_status,

    // Sample the selection only on this particular accepted command.
    input  wire        cmd_take,
    input  wire        cmd_enable,
    input  wire [31:0] cmd_epoch,
    input  wire [31:0] cmd_prepare,
    input  wire [7:0]  cmd_desc,
    input  wire [7:0]  cmd_write_tag,
    input  wire [7:0]  cmd_read_tag,

    // The CFG, client and post-selection Guard identities are distinct.
    input  wire        cfg_take,
    input  wire        cfg_enable,
    input  wire        cfg_allow_read,
    input  wire        cfg_allow_write,
    input  wire [31:0] cfg_base,
    input  wire [31:0] cfg_end,
    input  wire [7:0]  cfg_tag,
    input  wire        cfg_pay,
    input  wire [7:0]  cfg_rsp_tag,
    input  wire [1:0]  cfg_rsp_status,
    input  wire        read_take,
    input  wire [1:0]  read_op,
    input  wire [24:0] read_beat,
    input  wire [7:0]  read_tag,
    input  wire        guard_take,
    input  wire [1:0]  guard_op,
    input  wire [24:0] guard_beat,
    input  wire [7:0]  guard_tag,
    input  wire        guard_pay,
    input  wire [7:0]  guard_rsp_tag,
    input  wire [1:0]  guard_rsp_op,
    input  wire        guard_rsp_error,
    input  wire        guard_rsp_corrected,
    input  wire        guard_rsp_zero,
    input  wire        read_pay,
    input  wire [1:0]  read_rsp_op,
    input  wire [7:0]  read_rsp_tag,
    input  wire [2:0]  read_rsp_status,
    input  wire        read_rsp_error,
    input  wire        read_rsp_corrected,
    input  wire        read_rsp_zero,

    input  wire        verify_pay,
    input  wire [31:0] verify_epoch,
    input  wire [31:0] verify_prepare,
    input  wire [7:0]  verify_desc,
    input  wire [7:0]  verify_write_tag,
    input  wire [7:0]  verify_read_tag,
    input  wire [63:0] verify_destination,
    input  wire [1:0]  verify_status,
    input  wire        verify_install_paid,
    input  wire        verify_read_paid,
    input  wire        verify_revoke_paid,
    input  wire [2:0]  verify_read_status,
    input  wire        verify_corrected,
    input  wire        verify_empty,
    input  wire        verify_full,

    // Unresolved debt is observable even if no terminal can be offered.
    // Bits 3:0 are Guard, read client, CFG and verification respectively.
    output wire [3:0]  verify_owed,
    output wire        quarantined,
    output wire        protocol_fault,
    output wire        rsp_valid,
    input  wire        rsp_ready,
    output wire [31:0] rsp_epoch,
    output wire [31:0] rsp_prepare,
    output wire [7:0]  rsp_source_tag,
    output wire [7:0]  rsp_desc,
    output wire [7:0]  rsp_write_tag,
    output wire [7:0]  rsp_read_tag,
    output wire [63:0] rsp_destination,
    output wire [1:0]  rsp_op,
    output wire [2:0]  rsp_read_status,
    output wire [1:0]  rsp_installed,
    output wire [1:0]  rsp_revoked,
    output wire [1:0]  rsp_cfg_owed,
    output wire [1:0]  rsp_guard_owed,
    output wire [3:0]  rsp_verify_owed,
    output wire        rsp_data_fenced,
    output wire        rsp_read_revoked,
    output wire        rsp_write_grant_live,
    output wire        rsp_host_visible,
    output wire        rsp_tmem_live,
    output wire        rsp_reuse,
    output wire        rsp_reset_required,
    output wire        rsp_ownership_known,
    output wire        rsp_cleanup_fault
);
    localparam logic [63:0] DEST = 64'h340;
    localparam logic [63:0] LIMIT = 64'h380;
    localparam logic [24:0] BEAT = 25'd13;
    localparam logic [1:0] READ = 2'd0;
    localparam logic [1:0] DEVICE_ERROR = 2'd1;
    localparam logic [1:0] PROTOCOL = 2'd3;
    localparam logic [2:0] MEDIA_ERROR = 3'd5;
    if (ENABLE_SOURCE_REVOKE && !ENABLE_FAILURE) begin : g_invalid_revoke
        initial $fatal(1, "source revoke requires the failure observer");
    end

    typedef enum logic [3:0] {
        ARMED, INSTALL, INSTALL_WAIT, CLIENT, NATIVE, NATIVE_WAIT, CLIENT_WAIT,
        REVOKE, REVOKE_WAIT, VERIFY_WAIT, REPORT, SEALED, INACTIVE, PARK
    } phase_t;
    phase_t phase_q;
    logic write_seen_q, write_ok_q, error_q, corrected_q, revoked_q, fault_q, host_seen_q;
    logic [31:0] epoch_q, prepare_q;
    logic [7:0] desc_q, source_tag_q, write_tag_q, read_tag_q, native_tag_q;
    logic [1:0] operation_q;
    logic [2:0] status_q;
    logic [3:0] debt_q;
    logic [1:0] installed_q, source_revoked_q, cfg_owed_q, guard_owed_q;
    logic fenced_q, grant_q, host_q, lease_q, known_q, cleanup_fault_q, ownership_lost_q;
    logic [5:0] quiet_q;
    logic permit_q, transferred_q;

    function automatic bit known(input logic parity);
        return parity === 1'b0 || parity === 1'b1;
    endfunction

    wire live = ENABLE_FAILURE && reset === 1'b0;
    wire tracking = phase_q >= INSTALL && phase_q <= SEALED;
    wire exact_lease = lease_live === 1'b1 && {lease_epoch,lease_prepare} === {epoch_q,prepare_q};
    wire exact_grant = write_grant_live === 1'b1 && write_grant_epoch === epoch_q
        && {write_grant_base,write_grant_end} === {DEST,LIMIT};
    wire source_exact = source_fence_valid === 1'b1
        && {source_fence_epoch,source_fence_prepare} === {epoch_q,prepare_q}
        && source_installed === 2'b11 && source_revoked === 2'b00
        && {source_cfg_owed,source_guard_owed} === '0;
    wire good_write = !write_seen_q && known(^{write_epoch,write_prepare,write_desc,write_tag})
        && write_epoch != 0 && write_prepare != 0 && write_destination === DEST
        && {write_status,write_paid,write_window_status} === {2'd0,1'b1,3'd0};
    wire [6:0] class_delta = cmd_read_tag[6:0] ^ write_tag_q[6:0];
    wire bookable = write_ok_q && cmd_enable === 1'b1 && independent_fault === 1'b0
        && known(^{cmd_read_tag,source_fence_tag}) && exact_lease && exact_grant && source_exact
        && {host_valid,reuse_witness} === 2'b00
        && {cmd_epoch,cmd_prepare,cmd_desc,cmd_write_tag} === {epoch_q,prepare_q,desc_q,write_tag_q}
        && class_delta != 7'h00 && class_delta != 7'h40 && class_delta != 7'h20;

    // The stock Guard port also accepts stray returns to diagnose them.
    // Once the matched error has paid, there is no outstanding Guard
    // reservation. A second return is collateral even on the edge that
    // pays the real client, revoke or verification. It cannot consume
    // their obligations. A malformed head with Guard debt still parks.
    wire stray_return = error_q && !debt_q[3] && guard_pay === 1'b1;
    wire [8:0] events = {write_pay,cmd_take,cfg_take,cfg_pay,read_take,guard_take,
                         guard_pay && !stray_return,read_pay,verify_pay};
    wire install = phase_q == INSTALL && events === 9'h040 && cfg_tag === (read_tag_q ^ 8'h40)
        && {cfg_enable,cfg_allow_read,cfg_allow_write} === 3'b110
        && {cfg_base,cfg_end} === {DEST[31:0],LIMIT[31:0]};
    wire installed = phase_q == INSTALL_WAIT && events === 9'h020
        && cfg_rsp_tag === (read_tag_q ^ 8'h40) && cfg_rsp_status === 2'd0;
    wire issue = phase_q == CLIENT && events === 9'h010
        && {read_op,read_beat,read_tag} === {READ,BEAT,read_tag_q};
    wire outer_issue = phase_q == NATIVE && events === 9'h008 && known(^guard_tag)
        && {guard_op,guard_beat} === {READ,BEAT};
    wire outer_response = phase_q == NATIVE_WAIT && events === 9'h004
        && {guard_rsp_op,guard_rsp_tag} === {READ,native_tag_q}
        && ((guard_rsp_error === 1'b0 && known(guard_rsp_corrected))
            || {guard_rsp_error,guard_rsp_corrected,guard_rsp_zero} === 3'b101);
    wire response = phase_q == CLIENT_WAIT && events === 9'h002
        && {read_rsp_op,read_rsp_tag} === {READ,read_tag_q}
        && (error_q ? {read_rsp_error,read_rsp_corrected,read_rsp_zero,read_rsp_status} === {3'b101,MEDIA_ERROR}
                    : {read_rsp_error,read_rsp_status,read_rsp_corrected} === {4'd0,corrected_q});
    wire revoke = phase_q == REVOKE && events === 9'h040 && cfg_tag === (read_tag_q ^ 8'h20)
        && {cfg_enable,cfg_allow_read,cfg_allow_write,cfg_base,cfg_end} === '0;
    wire revoked = phase_q == REVOKE_WAIT && events === 9'h020
        && cfg_rsp_tag === (read_tag_q ^ 8'h20) && cfg_rsp_status === 2'd1;
    wire verify_owned = phase_q == VERIFY_WAIT && events === 9'h001 && revoked_q
        && {verify_epoch,verify_prepare,verify_desc,verify_write_tag,verify_read_tag}
            === {epoch_q,prepare_q,desc_q,write_tag_q,read_tag_q}
        && verify_destination === DEST && verify_corrected === corrected_q
        && {verify_install_paid,verify_read_paid,verify_revoke_paid} === 3'b111
        && verify_read_status === status_q && debt_q === 4'b0001;
    wire empty = {verify_empty,verify_full} === 2'b10;
    wire verified_error = verify_owned && error_q && empty
        && (verify_status === DEVICE_ERROR || verify_status === PROTOCOL);
    wire other_verify = verify_owned && !error_q
        && ((verify_status === 2'd0 && !corrected_q && {verify_empty,verify_full} === 2'b01)
            || (known(^verify_status) && verify_status != 2'd0 && empty));
    wire event_bad = events !== '0 && !(install || installed || issue || outer_issue || outer_response
        || response || revoke || revoked || verified_error || other_verify);

    wire fenced = source_exact && source_fence_tag === source_tag_q && data_quiet === 1'b1;
    wire scope_intact = exact_lease && exact_grant && !host_seen_q && {host_valid,reuse_witness} === 2'b00;
    // The shared PHY can be busy on C3. The spent source identity and
    // its own permissions and debts must remain intact throughout.
    wire source_held = {source_fence_epoch,source_fence_prepare,source_fence_tag}
            === {epoch_q,prepare_q,source_tag_q}
        && {source_installed,source_revoked,source_cfg_owed,source_guard_owed} === 8'hc0
        && (source_fence_valid === 1'b1 || (source_fence_valid === 1'b0 && data_quiet === 1'b0));
    // Only the registered transfer can explain a departure from
    // WAIT_RETIRE. The original identity, no-data fence, grant and lease
    // stay live while the closer independently pays its two CFG debts.
    wire revoke_owned = source_revoke_active === 1'b1 && source_revoke_known === 2'b11
        && source_fence_valid === 1'b0 && data_quiet === 1'b1
        && {source_fence_epoch,source_fence_prepare,source_fence_tag} === {epoch_q,prepare_q,source_tag_q}
        && source_installed === 2'b11 && source_guard_owed === 2'b00
        && known(^{source_cfg_owed,source_revoked}) && (source_cfg_owed & source_revoked) === 2'b00;
    wire lost = !scope_intact || (ENABLE_SOURCE_REVOKE && transferred_q
        ? !revoke_owned : (!source_held || (phase_q >= VERIFY_WAIT && !fenced)));
    wire ownership_known = !ownership_lost_q && scope_intact && fenced;
    wire fault_now = independent_fault !== 1'b0 || lost || event_bad || stray_return
        || (verified_error && verify_status === PROTOCOL)
        || (ENABLE_SOURCE_REVOKE && source_revoke_active !== transferred_q);

    // Count 64 intact edges strictly after payment of the original
    // failure. A newly observed fault vetoes even an already held token.
    wire eligible = live && ENABLE_SOURCE_REVOKE && phase_q == SEALED && !transferred_q
        && !fault_q && !fault_now && !cleanup_fault_q && ownership_known && known_q
        && error_q && status_q == MEDIA_ERROR && revoked_q && debt_q == '0;
    assign source_revoke_permit = permit_q && eligible;
    assign {source_revoke_epoch,source_revoke_prepare,source_revoke_tag,source_revoke_status} =
        source_revoke_permit ? {epoch_q,prepare_q,source_tag_q,status_q} : '0;
    wire transfer = source_revoke_permit && source_revoke_take === 1'b1;
    wire bad_transfer = ENABLE_SOURCE_REVOKE && source_revoke_take !== 1'b0 && !transfer;
    // Include collateral observed on the last native CFG edge in the
    // closer's registered snapshot. Never feed this back to an actuator.
    assign source_revoke_fault_sample = live && ENABLE_SOURCE_REVOKE && transferred_q
        && (fault_q || fault_now || bad_transfer);

    assign verify_owed = live ? debt_q : '0;
    assign quarantined = live && error_q;
    assign protocol_fault = live && fault_q;
    assign rsp_valid = live && phase_q == REPORT;
    assign {rsp_epoch,rsp_prepare,rsp_source_tag,rsp_desc,rsp_write_tag,rsp_read_tag,rsp_destination,
            rsp_op,rsp_read_status} = rsp_valid
        ? {epoch_q,prepare_q,source_tag_q,desc_q,write_tag_q,read_tag_q,DEST,operation_q,status_q} : '0;
    assign {rsp_installed,rsp_revoked,rsp_cfg_owed,rsp_guard_owed,rsp_verify_owed,rsp_data_fenced,
            rsp_read_revoked,rsp_write_grant_live,rsp_host_visible,rsp_tmem_live,
            rsp_ownership_known,rsp_cleanup_fault} = rsp_valid
        ? {installed_q,source_revoked_q,cfg_owed_q,guard_owed_q,debt_q,fenced_q,
           revoked_q,grant_q,host_q,lease_q,known_q,cleanup_fault_q} : '0;
    assign rsp_reset_required = rsp_valid;
    assign rsp_reuse = 1'b0;
    wire pay = rsp_valid && rsp_ready === 1'b1;

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            phase_q <= ARMED;
            {quiet_q,permit_q,transferred_q} <= '0;
            {write_seen_q,write_ok_q,error_q,corrected_q,revoked_q,fault_q,host_seen_q,epoch_q,prepare_q,
             desc_q,source_tag_q,write_tag_q,read_tag_q,native_tag_q,operation_q,status_q,debt_q,
             installed_q,source_revoked_q,cfg_owed_q,guard_owed_q,fenced_q,grant_q,host_q,lease_q,
             known_q,cleanup_fault_q,ownership_lost_q} <= '0;
        end else if (live) begin
            if (eligible && !permit_q) begin
                if (&quiet_q) begin
                    permit_q <= 1'b1;
                end else begin
                    quiet_q <= quiet_q + 6'd1;
                end
            end
            if (transfer) begin
                permit_q <= 1'b0;
                transferred_q <= 1'b1;
            end
            if (bad_transfer) begin
                fault_q <= 1'b1;
            end else if (tracking) begin
                fault_q <= fault_q || fault_now;
            end
            if (tracking) begin
                host_seen_q <= host_seen_q || host_valid !== 1'b0;
                ownership_lost_q <= ownership_lost_q || lost;
            end
            if (phase_q == ARMED) begin
                if (write_pay !== 1'b0) begin
                    write_seen_q <= 1'b1;
                    write_ok_q <= write_pay === 1'b1 && good_write;
                    {epoch_q,prepare_q,desc_q,write_tag_q} <= {write_epoch,write_prepare,write_desc,write_tag};
                end
                if (cmd_take !== 1'b0) begin
                    if (cmd_enable === 1'b0) begin
                        phase_q <= INACTIVE;
                    end else if (events === 9'h080 && bookable) begin
                        {source_tag_q,read_tag_q} <= {source_fence_tag,cmd_read_tag};
                        debt_q[0] <= 1'b1;
                        phase_q <= INSTALL;
                    end else begin
                        fault_q <= 1'b1;
                        phase_q <= PARK;
                    end
                end
            end else if (phase_q == REPORT) begin
                if (pay) begin
                    phase_q <= SEALED;
                end
            end else if (phase_q >= INSTALL && phase_q <= VERIFY_WAIT) begin
                if (event_bad) begin
                    // Keep the last proven debt. No later head may fill a
                    // hole opened by a malformed or contradictory payment.
                    phase_q <= PARK;
                end else if (install) begin
                    debt_q[1] <= 1'b1;
                    phase_q <= INSTALL_WAIT;
                end else if (installed) begin
                    debt_q[1] <= 1'b0;
                    phase_q <= CLIENT;
                end else if (issue) begin
                    debt_q[2] <= 1'b1;
                    operation_q <= read_op;
                    phase_q <= NATIVE;
                end else if (outer_issue) begin
                    debt_q[3] <= 1'b1;
                    native_tag_q <= guard_tag;
                    phase_q <= NATIVE_WAIT;
                end else if (outer_response) begin
                    debt_q[3] <= 1'b0;
                    error_q <= guard_rsp_error;
                    corrected_q <= guard_rsp_corrected;
                    phase_q <= CLIENT_WAIT;
                end else if (response) begin
                    debt_q[2] <= 1'b0;
                    status_q <= read_rsp_status;
                    phase_q <= REVOKE;
                end else if (revoke) begin
                    debt_q[1] <= 1'b1;
                    phase_q <= REVOKE_WAIT;
                end else if (revoked) begin
                    debt_q[1] <= 1'b0;
                    revoked_q <= 1'b1;
                    phase_q <= VERIFY_WAIT;
                end else if (other_verify) begin
                    debt_q[0] <= 1'b0;
                    phase_q <= INACTIVE;
                end else if (verified_error) begin
                    debt_q[0] <= 1'b0;
                    // Freeze even if another fault arrives during a stall.
                    // Unknown ownership denies all release claims.
                    installed_q <= known(^source_installed) ? source_installed : '0;
                    source_revoked_q <= known(^source_revoked) ? source_revoked : '0;
                    cfg_owed_q <= known(^source_cfg_owed) ? source_cfg_owed : '1;
                    guard_owed_q <= known(^source_guard_owed) ? source_guard_owed : '1;
                    fenced_q <= fenced;
                    grant_q <= write_grant_live === 1'b1;
                    host_q <= host_seen_q || host_valid !== 1'b0;
                    lease_q <= lease_live === 1'b1;
                    known_q <= ownership_known;
                    cleanup_fault_q <= fault_q || fault_now;
                    phase_q <= REPORT;
                end
            end
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (!live)
        rsp_valid && !pay |=> rsp_valid && $stable({rsp_epoch,rsp_prepare,rsp_source_tag,rsp_desc,
            rsp_write_tag,rsp_read_tag,rsp_destination,rsp_op,rsp_read_status,rsp_installed,rsp_revoked,
            rsp_cfg_owed,rsp_guard_owed,rsp_verify_owed,rsp_data_fenced,rsp_read_revoked,rsp_write_grant_live,
            rsp_host_visible,rsp_tmem_live,rsp_reuse,rsp_reset_required,rsp_ownership_known,rsp_cleanup_fault}));
    assert property (@(posedge clk) disable iff (!live)
        rsp_valid |-> quarantined && rsp_read_status == MEDIA_ERROR && rsp_op == READ
            && rsp_read_revoked && rsp_verify_owed == 0 && rsp_reset_required && !rsp_reuse);
    assert property (@(posedge clk) disable iff (!live)
        rsp_valid && !rsp_cleanup_fault |-> rsp_ownership_known && rsp_data_fenced
            && rsp_installed == 3 && rsp_revoked == 0 && rsp_cfg_owed == 0 && rsp_guard_owed == 0
            && rsp_write_grant_live && !rsp_host_visible && rsp_tmem_live);
    assert property (@(posedge clk) disable iff (!live) pay |=> phase_q == SEALED);
    assert property (@(posedge clk) disable iff (!live) phase_q == SEALED |=> !rsp_valid && phase_q == SEALED);
    assert property (@(posedge clk) disable iff (!live) quarantined |=> quarantined);
    assert property (@(posedge clk) disable iff (!live) outer_response |-> debt_q[3]);
    assert property (@(posedge clk) disable iff (!live)
        stray_return |=> protocol_fault && quarantined && !verify_owed[3]);
    assert property (@(posedge clk) disable iff (!live) response |-> debt_q[2] && !debt_q[3]);
    assert property (@(posedge clk) disable iff (!live) installed || revoked |-> debt_q[1]);
    assert property (@(posedge clk) disable iff (!live) verified_error |=> rsp_valid && verify_owed == '0);
    assert property (@(posedge clk) disable iff (!live)
        source_revoke_permit |-> quarantined && !rsp_valid && !protocol_fault && fenced && scope_intact
            && source_revoke_status == MEDIA_ERROR && verify_owed == 0 && &quiet_q);
    assert property (@(posedge clk) disable iff (!live)
        transfer |=> transferred_q && !source_revoke_permit && quarantined);
    assert property (@(posedge clk) disable iff (!live)
        source_revoke_fault_sample |=> protocol_fault && quarantined);
    assert property (@(posedge clk) disable iff (!live)
        transferred_q |=> transferred_q && !source_revoke_permit && quarantined);
`endif
endmodule
