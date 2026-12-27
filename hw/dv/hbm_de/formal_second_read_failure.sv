// SPDX-License-Identifier: Apache-2.0

// Public-port monitor. The only environmental assumption is a sampled
// initial reset. All subsequent transactions, denials, faults and resets
// are unconstrained. Each solver step models one rising edge.
module formal_second_read_failure (
    input  wire        clk,
    input  wire        reset,
    input  wire        independent_fault,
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
    input  wire        write_pay,
    input  wire [31:0] write_epoch,
    input  wire [31:0] write_prepare,
    input  wire [7:0]  write_desc,
    input  wire [7:0]  write_tag,
    input  wire [63:0] write_destination,
    input  wire [1:0]  write_status,
    input  wire        write_paid,
    input  wire [2:0]  write_window_status,
    input  wire        cmd_take,
    input  wire        cmd_enable,
    input  wire [31:0] cmd_epoch,
    input  wire [31:0] cmd_prepare,
    input  wire [7:0]  cmd_desc,
    input  wire [7:0]  cmd_write_tag,
    input  wire [7:0]  cmd_read_tag,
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
    input  wire        rsp_ready
);
    wire [3:0] verify_owed;
    wire quarantined;
    wire protocol_fault;
    wire rsp_valid;
    wire [31:0] rsp_epoch;
    wire [31:0] rsp_prepare;
    wire [7:0] rsp_source_tag;
    wire [7:0] rsp_desc;
    wire [7:0] rsp_write_tag;
    wire [7:0] rsp_read_tag;
    wire [63:0] rsp_destination;
    wire [1:0] rsp_op;
    wire [2:0] rsp_read_status;
    wire [1:0] rsp_installed;
    wire [1:0] rsp_revoked;
    wire [1:0] rsp_cfg_owed;
    wire [1:0] rsp_guard_owed;
    wire [3:0] rsp_verify_owed;
    wire rsp_data_fenced;
    wire rsp_read_revoked;
    wire rsp_write_grant_live;
    wire rsp_host_visible;
    wire rsp_tmem_live;
    wire rsp_reuse;
    wire rsp_reset_required;
    wire rsp_ownership_known;
    wire rsp_cleanup_fault;
    wire source_revoke_take = 1'b0;
    wire source_revoke_active = 1'b0;
    wire [1:0] source_revoke_known = '0;
    wire source_revoke_permit;
    wire [31:0] source_revoke_epoch, source_revoke_prepare;
    wire [7:0] source_revoke_tag;
    wire [2:0] source_revoke_status;
    wire source_revoke_fault_sample;
    VX_dxa_v2_second_read_failure_owner #(
        .ENABLE_FAILURE (1'b1)
    ) dut (
        .*
    );

    wire [185:0] payload = {rsp_epoch,rsp_prepare,rsp_source_tag,rsp_desc,rsp_write_tag,rsp_read_tag,
        rsp_destination,rsp_op,rsp_read_status,rsp_installed,rsp_revoked,rsp_cfg_owed,rsp_guard_owed,
        rsp_verify_owed,rsp_data_fenced,rsp_read_revoked,rsp_write_grant_live,rsp_host_visible,
        rsp_tmem_live,rsp_reuse,rsp_reset_required,rsp_ownership_known,rsp_cleanup_fault};
    wire [3:0] requests = {guard_take,read_take,cfg_take,cmd_take};
    wire [3:0] returns = {guard_pay,read_pay,cfg_pay,verify_pay};
    wire pay = rsp_valid && rsp_ready;
    wire [79:0] write_id = {write_epoch,write_prepare,write_desc,write_tag};
    wire [79:0] cmd_id = {cmd_epoch,cmd_prepare,cmd_desc,cmd_write_tag};
    wire [87:0] returned_id = {verify_epoch,verify_prepare,verify_desc,verify_write_tag,verify_read_tag};

    logic started = 1'b0;
    logic [79:0] written;
    logic [87:0] selected;
    logic [7:0] source, token;
    logic wrote, purchased, install_sent, install_paid, client_sent;
    logic guard_sent, native_error, read_error, disable_sent, disable_paid;
    logic reported, paid;
    logic seen_error, extra_before_report, scope_changed;
    logic [2:0] remaining;
    logic [2:0] stalls, denial;
    wire [7:0] selected_tag = selected[7:0];
    wire report = verify_pay && disable_paid && returned_id == selected && verify_destination == 64'h340
        && verify_install_paid && verify_read_paid && verify_revoke_paid && verify_read_status == 5
        && (verify_status == 1 || verify_status == 3) && !verify_corrected && verify_empty && !verify_full;
    // After the paid bad read a Guard return is never an owned event.
    // Count the independent obligations from their public-port identities
    // even if a duplicate is accepted during any of their handshakes.
    wire extra = quarantined && guard_pay;
    wire report_only = report && !write_pay && requests == 0 && returns[2:0] == 1;
    wire [2:0] pending = quarantined && !seen_error ? 3'd1 : remaining;
    wire [7:0] stream = {write_pay,requests,returns[2:0]};
    wire client = stream == 8'h04 && read_rsp_op == 0 && read_rsp_tag == selected_tag
        && read_rsp_error && read_rsp_zero && !read_rsp_corrected && read_rsp_status == 5;
    wire disable_request = stream == 8'h10 && !cfg_enable && !cfg_allow_read && !cfg_allow_write
        && cfg_base == 0 && cfg_end == 0 && cfg_tag == (selected_tag ^ 8'h20);
    wire disable_reply = stream == 8'h02 && cfg_rsp_status == 1 && cfg_rsp_tag == (selected_tag ^ 8'h20);
    wire intact_source = source_installed == 3 && source_revoked == 0
        && source_cfg_owed == 0 && source_guard_owed == 0
        && {source_fence_epoch,source_fence_prepare,source_fence_tag} == {selected[87:24],source};

    always @(posedge clk) begin
        started <= 1'b1;
        if (!started) begin
            initial_reset: assume (reset);
        end
        if (reset) begin
            {wrote,purchased,install_sent,install_paid,client_sent,guard_sent,native_error,read_error,
             disable_sent,disable_paid,reported,paid,stalls,denial,written,selected,token,source} <= '0;
            {seen_error,extra_before_report,scope_changed,remaining} <= '0;
            reset_silent: assert ({payload,rsp_valid,quarantined,protocol_fault,verify_owed} == 0);
        end else begin
            // Track full byte tags at the public ports so high-bit aliases
            // remain distinguishable independently of the owner state.
            if (write_pay && !verify_owed[0] && !quarantined) begin
                wrote <= write_paid && write_window_status == 0 && write_status == 0
                    && write_destination == 64'h340 && write_epoch != 0 && write_prepare != 0;
                written <= write_id;
            end
            if (cmd_take && cmd_enable && !verify_owed[0] && !quarantined) begin
                purchased <= wrote && written == cmd_id && source_fence_valid
                    && source_fence_epoch == cmd_epoch && source_fence_prepare == cmd_prepare
                    && source_installed == 3 && source_revoked == 0
                    && source_cfg_owed == 0 && source_guard_owed == 0
                    && lease_live && lease_epoch == cmd_epoch && lease_prepare == cmd_prepare
                    && write_grant_live && write_grant_epoch == cmd_epoch
                    && write_grant_base == 64'h340 && write_grant_end == 64'h380;
                selected <= {cmd_id,cmd_read_tag};
                source <= source_fence_tag;
            end
            if (verify_owed[0] && cfg_take && cfg_enable && cfg_allow_read && !cfg_allow_write
                && cfg_base == 32'h340 && cfg_end == 32'h380 && cfg_tag == (selected_tag ^ 8'h40)) begin
                install_sent <= purchased;
            end
            if (verify_owed[1] && cfg_pay && cfg_rsp_tag == (selected_tag ^ 8'h40) && cfg_rsp_status == 0) begin
                install_paid <= install_sent;
            end
            if (verify_owed[0] && read_take && read_beat == 13 && read_op == 0 && read_tag == selected_tag) begin
                client_sent <= install_paid;
            end
            if (verify_owed[2] && guard_take && guard_beat == 13 && guard_op == 0) begin
                guard_sent <= client_sent;
                token <= guard_tag;
            end
            if (verify_owed[3] && guard_pay && guard_rsp_tag == token && guard_rsp_op == 0
                && guard_rsp_error && !guard_rsp_corrected && guard_rsp_zero) begin
                native_error <= guard_sent;
            end
            if (verify_owed[2] && read_pay && read_rsp_tag == selected_tag && read_rsp_op == 0
                && read_rsp_status == 5 && read_rsp_error && !read_rsp_corrected && read_rsp_zero) begin
                read_error <= native_error;
            end
            if (verify_owed[0] && cfg_take && !cfg_enable && !cfg_allow_read && !cfg_allow_write
                && cfg_base == 0 && cfg_end == 0 && cfg_tag == (selected_tag ^ 8'h20)) begin
                disable_sent <= read_error;
            end
            if (verify_owed[1] && cfg_pay && cfg_rsp_tag == (selected_tag ^ 8'h20) && cfg_rsp_status == 1) begin
                disable_paid <= disable_sent;
            end
            reported <= reported || report;
            paid <= paid || pay;
            seen_error <= seen_error || quarantined;
            extra_before_report <= extra_before_report || (extra && verify_owed[0]);
            scope_changed <= scope_changed || (verify_owed[0] && !intact_source);
            if (pending == 5) begin
                remaining <= 0;
                actual_drain: assert (rsp_valid && verify_owed == 0 && rsp_read_status == 5);
            end else if (stream == 0) begin
                remaining <= pending;
            end else if ((pending == 1 && client) || (pending == 2 && disable_request)
                || (pending == 3 && disable_reply) || (pending == 4 && report_only)) begin
                remaining <= pending + 1;
            end else begin
                remaining <= 0;
            end
            stalls <= rsp_valid && !rsp_ready ? {stalls[1:0],1'b1} : '0;
            denial <= verify_owed[1] && !cfg_pay && quarantined ? {denial[1:0],1'b1} : '0;

            if (rsp_valid) begin
                actual_history: assert (purchased && native_error && read_error && disable_paid && reported);
                exact_identity: assert ({rsp_epoch,rsp_prepare,rsp_desc,rsp_write_tag,rsp_read_tag} == selected
                    && rsp_source_tag == source && rsp_destination == 64'h340);
                no_synthetic_success: assert (rsp_op == 0 && rsp_read_status == 5 && rsp_read_revoked
                    && quarantined && rsp_reset_required && !rsp_reuse && !paid);
                drained_verify: assert (rsp_verify_owed == 0 && verify_owed == 0);
                if (extra_before_report) begin
                    collateral_recorded: assert (rsp_cleanup_fault && protocol_fault);
                end
                if (scope_changed) begin
                    broken_scope: assert (rsp_cleanup_fault && protocol_fault && !rsp_ownership_known);
                end
                if (!rsp_cleanup_fault) begin
                    quarantine_receipt: assert (rsp_installed == 3 && rsp_revoked == 0
                        && rsp_guard_owed == 0 && rsp_cfg_owed == 0 && rsp_data_fenced
                        && rsp_ownership_known && rsp_write_grant_live && !rsp_host_visible && rsp_tmem_live);
                end
            end else begin
                idle_zero: assert (payload == 0 && {source_revoke_permit,source_revoke_epoch,
                    source_revoke_prepare,source_revoke_tag,source_revoke_status,source_revoke_fault_sample} == '0);
            end
            if (paid) begin
                unique_terminal: assert (!rsp_valid && quarantined && verify_owed == 0);
            end
            if (quarantined && verify_owed == 0) begin
                no_unowned_gap: assert (rsp_valid || paid);
            end
            if (started && !$past(reset)) begin
                debt_creation: assert ((verify_owed & ~$past(verify_owed) & ~$past(requests)) == 0);
                debt_removal: assert (($past(verify_owed) & ~verify_owed & ~$past(returns)) == 0);
                if ($past(verify_owed[3]) && !verify_owed[3]) begin
                    native_identity: assert ($past(guard_rsp_tag == token && guard_rsp_op == 0));
                end
                if ($past(verify_owed[2]) && !verify_owed[2]) begin
                    client_identity: assert ($past(read_rsp_tag == selected_tag && read_rsp_op == 0));
                end
                if ($past(verify_owed[1]) && !verify_owed[1]) begin
                    cfg_identity: assert ($past((cfg_rsp_tag == (selected_tag ^ 8'h40) && cfg_rsp_status == 0)
                        || (cfg_rsp_tag == (selected_tag ^ 8'h20) && cfg_rsp_status == 1)));
                end
                if ($past(verify_owed[0]) && !verify_owed[0]) begin
                    verify_identity: assert ($past(returned_id == selected));
                end
                if ($past(rsp_valid && !rsp_ready)) begin
                    stalled_stable: assert (rsp_valid && payload == $past(payload));
                end
                if (rsp_valid && !$past(rsp_valid)) begin
                    no_early_offer: assert ($past(report_only && verify_owed == 1));
                    frozen_masks: assert ({rsp_installed,rsp_revoked,rsp_cfg_owed,rsp_guard_owed}
                        == $past({source_installed,source_revoked,source_cfg_owed,source_guard_owed}));
                end
                if ($past(report_only && !protocol_fault && quarantined && verify_owed == 1)) begin
                    one_edge_offer: assert (rsp_valid);
                end
                if ($past(quarantined)) begin
                    no_reopen: assert (quarantined);
                end
                if ($past(extra)) begin
                    extra_diagnosed: assert (protocol_fault && !verify_owed[3]);
                end
                if ($past(extra && stream == 0)) begin
                    original_debt: assert (verify_owed == $past(verify_owed));
                end
                if ($past(protocol_fault)) begin
                    sticky_fault: assert (protocol_fault);
                end
                if ($past(pay)) begin
                    paid_once: assert (!rsp_valid && paid);
                end
            end
            clean_paid: cover (pay && !rsp_cleanup_fault && !protocol_fault);
            stalled_paid: cover (pay && stalls == 7 && !rsp_cleanup_fault);
            cleanup_fault_paid: cover (pay && rsp_cleanup_fault && rsp_read_status == 5 && protocol_fault);
            cfg_denied: cover (denial == 7 && verify_owed == 3 && !protocol_fault && !rsp_valid);
            tag_fault: cover (protocol_fault && verify_owed == 13 && guard_sent && !rsp_valid
                && $past(!protocol_fault && guard_pay && guard_rsp_tag == (token ^ 8'h80)));
            late_completion: cover (paid && protocol_fault && !rsp_valid
                && $past(paid && !protocol_fault && verify_pay && verify_status == 0));
            extra_client: cover (pending == 2 && protocol_fault && $past(extra && client && !protocol_fault));
            extra_revoke: cover (pending == 4 && protocol_fault && $past(extra && disable_reply && !protocol_fault));
            extra_verify: cover (pending == 5 && pay && rsp_cleanup_fault && $past(extra && !protocol_fault));
            restored_scope: cover (pay && rsp_cleanup_fault && !rsp_ownership_known
                && scope_changed && intact_source && rsp_data_fenced);
        end
    end
endmodule
