// SPDX-License-Identifier: Apache-2.0

// A passive admission fence for the fixed three-beat cold source used by
// the guarded tensor job. The original provisioner and PHY remain the
// owners of memory transfers; this module never drives their handshakes.
module VX_dxa_v2_guarded_cold_source_fence #(
    parameter bit ENABLE_PAID_SOURCE_RETIRE = 1'b0
) (
    input  wire           clk,
    input  wire           reset,
    input  wire           phy_platform_ready,
    input  wire           fabric_protocol_fault,

    input  wire           boot_start_valid,
    input  wire           boot_start_ready,
    input  wire [31:0]    boot_start_id,
    input  wire           boot_rsp_valid,
    input  wire           boot_rsp_ready,
    input  wire [31:0]    boot_rsp_id,
    input  wire [3:0]     boot_rsp_status,
    input  wire [7:0]     boot_rsp_committed_beats,
    input  wire [7:0]     boot_rsp_verified_beats,
    input  wire           boot_rsp_fault_addr_valid,
    input  wire           boot_mount_fire,
    input  wire           boot_mounted,
    input  wire           boot_guard_active,
    input  wire           boot_quarantined,

    input  wire [1:0]     phy_cmd_valid,
    input  wire [1:0]     phy_cmd_ready,
    input  wire [2:0]     phy_cmd_op [2],
    input  wire [5:0]     phy_cmd_token [2],
    input  wire [1:0]     phy_cpl_valid,
    input  wire [1:0]     phy_cpl_ready,
    input  wire [5:0]     phy_cpl_token [2],

    output wire [1:0]     phy_witness_fault,
    output wire           native_debt_clear,
    output wire           source_prepared,
    output wire           source_open,
    output wire           protocol_fault,

    input wire source_use_take,
    input wire [31:0] source_use_epoch,
    input wire retire_valid,
    output wire retire_ready,
    input wire [31:0] retire_boot_id, retire_epoch,
    input wire retire_job_paid, retire_client_idle,
    output wire retire_rsp_valid,
    input wire retire_rsp_ready,
    output wire [31:0] retire_rsp_boot_id, retire_rsp_epoch
);
    localparam logic [2:0] PHY_ACT = 3'd0, PHY_PRE = 3'd1,
        PHY_RD = 3'd2, PHY_WR = 3'd3, PHY_REF = 3'd4;
    localparam logic [7:0] SOURCE_BEATS = 8'd3;

    function automatic bit known_bit(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire [1:0] native_debt, accepted_cas, retirement_phy_quiet;

    // Same native geometry and echo ownership as the P65 guarded boot
    // mount. Slot is token[2:0]; compare all six bits within the actual
    // lane. ACT/PRE/REF do not owe a completion. A data completion can
    // pay an older slot or the exact paid CAS for a previously free slot
    // on the same edge; a live slot cannot be reissued on its pay edge.
    for (genvar c = 0; c < 2; ++c) begin : g_native
        logic [7:0] pending_q;
        logic [7:0][5:0] token_q;
        logic witness_fault_q;
        wire [2:0] cmd_slot = phy_cmd_token[c][2:0];
        wire [2:0] cpl_slot = phy_cpl_token[c][2:0];

        wire cmd_take = live && (phy_cmd_valid[c] === 1'b1) && (phy_cmd_ready[c] === 1'b1);
        wire cpl_take = live && (phy_cpl_valid[c] === 1'b1) && (phy_cpl_ready[c] === 1'b1);
        wire cas_op = (phy_cmd_op[c] === PHY_RD) || (phy_cmd_op[c] === PHY_WR);
        wire maintenance_op = (phy_cmd_op[c] === PHY_ACT) || (phy_cmd_op[c] === PHY_PRE)
            || (phy_cmd_op[c] === PHY_REF);
        // No outstanding decoded data offer may straddle the source close.
        // A known maintenance CMD is unrelated to source data and owes no
        // completion. An offered return blocks regardless of READY.
        assign retirement_phy_quiet[c] = ((phy_cmd_valid[c] === 1'b0)
            || ((phy_cmd_valid[c] === 1'b1) && maintenance_op))
            && (phy_cpl_valid[c] === 1'b0);
        assign accepted_cas[c] = cmd_take && cas_op;
        wire book_cas = accepted_cas[c] && known_bit(^phy_cmd_token[c])
            && (pending_q[cmd_slot] === 1'b0);
        wire old_cpl = cpl_take && known_bit(^phy_cpl_token[c])
            && (pending_q[cpl_slot] === 1'b1) && (phy_cpl_token[c] === token_q[cpl_slot]);
        wire new_cpl = cpl_take && book_cas && (phy_cpl_token[c] === phy_cmd_token[c]);
        wire bad_cpl = cpl_take && !(old_cpl || new_cpl);
        wire bad_cmd = (cmd_take && !(cas_op || maintenance_op))
            || (accepted_cas[c] && !book_cas);
        wire unknown_edge = ((phy_cmd_valid[c] === 1'b1) && !known_bit(phy_cmd_ready[c]))
            || ((phy_cmd_ready[c] === 1'b1) && !known_bit(phy_cmd_valid[c]))
            || ((phy_cpl_valid[c] === 1'b1) && !known_bit(phy_cpl_ready[c]))
            || ((phy_cpl_ready[c] === 1'b1) && !known_bit(phy_cpl_valid[c]));

        assign native_debt[c] = |pending_q;
        assign phy_witness_fault[c] = live && (witness_fault_q || bad_cmd || bad_cpl || unknown_edge);

        always_ff @(posedge clk) begin
            if (reset) begin
                pending_q <= '0;
                token_q <= '0;
                witness_fault_q <= 1'b0;
            end else if (live) begin
                if (bad_cmd || bad_cpl || unknown_edge)
                    witness_fault_q <= 1'b1;
                for (int s = 0; s < 8; ++s) begin
                    if (old_cpl && cpl_slot == 3'(s))
                        pending_q[s] <= 1'b0;
                    else if (book_cas && cmd_slot == 3'(s)) begin
                        pending_q[s] <= !new_cpl;
                        token_q[s] <= phy_cmd_token[c];
                    end
                end
            end
        end
    end
    assign native_debt_clear = live && (native_debt === 2'b00) && (accepted_cas === 2'b00);

    typedef enum logic [2:0] { COLD, WAIT_BOOT, VERIFY_MOUNT, PREPARED, CLOSED, HOLD_RETIRE } phase_t;
    phase_t phase_q;
    logic [31:0] boot_id_q;
    logic prepared_q, protocol_fault_q;
    logic use_booked_q, retire_fault_q;
    logic [31:0] use_epoch_q;

    wire platform_ready = phy_platform_ready === 1'b1;
    wire fabric_healthy = (fabric_protocol_fault === 1'b0) && (phy_witness_fault === 2'b00);
    wire mounted = boot_mounted === 1'b1;
    wire boot_idle = boot_guard_active === 1'b0;
    wire boot_healthy = boot_quarantined === 1'b0;
    wire visible_scope = phase_q == WAIT_BOOT || phase_q == VERIFY_MOUNT || phase_q == PREPARED;
    wire healthy = platform_ready && fabric_healthy && boot_healthy;

    wire boot_start_take = live && (boot_start_valid === 1'b1) && (boot_start_ready === 1'b1);
    wire boot_start_owned = phase_q == COLD && known_bit(^boot_start_id) && (boot_start_id != 32'd0);
    wire boot_report_take = live && (boot_rsp_valid === 1'b1) && (boot_rsp_ready === 1'b1);
    wire boot_report_owned = phase_q == WAIT_BOOT && (boot_rsp_id === boot_id_q);
    wire boot_report_ok = (boot_rsp_status === 4'd0)
        && (boot_rsp_committed_beats === SOURCE_BEATS) && (boot_rsp_verified_beats === SOURCE_BEATS)
        && (boot_rsp_fault_addr_valid === 1'b0);
    wire boot_report_failure = known_bit(^{boot_rsp_status, boot_rsp_committed_beats,
        boot_rsp_verified_beats, boot_rsp_fault_addr_valid})
        && (boot_rsp_status >= 4'd1) && (boot_rsp_status <= 4'd7)
        && (boot_rsp_verified_beats <= boot_rsp_committed_beats)
        && (boot_rsp_committed_beats <= SOURCE_BEATS);

    wire boot_mount_ready = boot_report_take && boot_report_owned && boot_report_ok
        && healthy && boot_idle && native_debt_clear && !protocol_fault_q;
    wire unexpected_report = (boot_rsp_valid !== 1'b0)
        && ((boot_rsp_valid !== 1'b1) || !boot_report_owned || !(boot_report_ok || boot_report_failure));
    // A held OK tuple can still pay after losing transport. That authentic
    // payment does not mount the controller and is not a wrong report.
    wire bad_mount = ((boot_mount_fire !== 1'b0) && (!boot_mount_ready || boot_mount_fire !== 1'b1))
        || (boot_mount_ready && (boot_mount_fire !== 1'b1))
        || (mounted && (phase_q == COLD || phase_q == WAIT_BOOT))
        || ((phase_q == VERIFY_MOUNT || phase_q == PREPARED) && (!mounted || !boot_idle))
        || (phase_q == VERIFY_MOUNT && !native_debt_clear);
    wire wrong_boot = (boot_start_take && !boot_start_owned) || unexpected_report || bad_mount;
    wire lost_transport = !fabric_healthy || ((visible_scope || boot_start_take) && !platform_ready);
    wire fault_now = live && (wrong_boot || lost_transport);
    wire qualify_boot_pay = boot_mount_ready && (boot_mount_fire === 1'b1) && !fault_now;
    wire qualify_prepared = phase_q == VERIFY_MOUNT && mounted && boot_idle && native_debt_clear
        && healthy && !fault_now && !protocol_fault_q;

    // The certificate stays historical through later faults. The live
    // permission closes only fresh descriptor admission. Runtime PHY
    // work after preparation is not a reason to withdraw that history.
    assign source_prepared = live && prepared_q;
    wire live_source_scope = source_prepared && (phase_q == PREPARED) && mounted && boot_idle
        && healthy && !protocol_fault_q && !fault_now && !retire_fault_q;
    assign source_open = live_source_scope;
    wire use_owned = live_source_scope && !use_booked_q && known_bit(^source_use_epoch) && source_use_epoch!=0;
    wire use_pay = ENABLE_PAID_SOURCE_RETIRE && (source_use_take === 1'b1) && use_owned;
    wire retire_identity_ok = use_booked_q && (retire_boot_id === boot_id_q) && (retire_epoch === use_epoch_q);
    wire bad_use = ENABLE_PAID_SOURCE_RETIRE && (source_use_take !== 1'b0) && !use_pay;
    // Offering a correctly scoped close while real debt or payment is
    // outstanding is ordinary backpressure, not a failed transaction.
    wire bad_retire = ENABLE_PAID_SOURCE_RETIRE && (retire_valid !== 1'b0) &&
        ((retire_valid !== 1'b1) || !retire_identity_ok || phase_q != PREPARED ||
          !known_bit(retire_job_paid) || !known_bit(retire_client_idle));
    assign retire_ready = ENABLE_PAID_SOURCE_RETIRE && live_source_scope && retire_identity_ok &&
        !bad_use && !bad_retire && (retire_job_paid === 1'b1) &&
        (retire_client_idle === 1'b1) && native_debt_clear && (retirement_phy_quiet === 2'b11);
    wire retire_take = (retire_valid === 1'b1) && retire_ready;
    assign retire_rsp_valid = ENABLE_PAID_SOURCE_RETIRE && live && phase_q == HOLD_RETIRE;
    assign retire_rsp_boot_id = retire_rsp_valid ? boot_id_q : '0;
    assign retire_rsp_epoch = retire_rsp_valid ? use_epoch_q : '0;
    wire retire_pay = retire_rsp_valid && (retire_rsp_ready === 1'b1);
    // Monitor errors through a register so a take generated by the
    // downstream-ready handshake cannot feed its own permission.
    assign protocol_fault = live && (protocol_fault_q || fault_now || retire_fault_q);

    always_ff @(posedge clk) begin
        if (reset) begin
            phase_q <= COLD;
            boot_id_q <= '0;
            prepared_q <= 1'b0;
            protocol_fault_q <= 1'b0;
            {use_booked_q,retire_fault_q,use_epoch_q} <= '0;
        end else if (live) begin
            if (fault_now)
                protocol_fault_q <= 1'b1;
            if (bad_use || bad_retire)
                retire_fault_q <= 1'b1;
            if (use_pay) begin
                use_booked_q <= 1'b1;
                use_epoch_q <= source_use_epoch;
            end
            case (phase_q)
                COLD: begin
                    if (boot_start_take && boot_start_owned && healthy && !fault_now) begin
                        boot_id_q <= boot_start_id;
                        phase_q <= WAIT_BOOT;
                    end else if (fault_now || !boot_healthy) begin
                        phase_q <= CLOSED;
                    end
                end
                WAIT_BOOT: if (boot_report_take)
                    phase_q <= qualify_boot_pay ? VERIFY_MOUNT : CLOSED;
                VERIFY_MOUNT: begin
                    if (qualify_prepared) begin
                        prepared_q <= 1'b1;
                        phase_q <= PREPARED;
                    end else begin
                        phase_q <= CLOSED;
                    end
                end
                PREPARED: if (retire_take)
                    phase_q <= HOLD_RETIRE;
                else if (fault_now || !healthy || bad_use || bad_retire)
                    phase_q <= CLOSED;
                HOLD_RETIRE: if (retire_pay)
                    phase_q <= CLOSED;
                CLOSED: begin end
                default: begin
                    phase_q <= CLOSED;
                    protocol_fault_q <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        retire_take |-> source_prepared && native_debt_clear && !boot_guard_active
        && (retirement_phy_quiet === 2'b11));
    assert property (@(posedge clk) disable iff (reset)
        retire_take |=> !source_open && retire_rsp_valid && source_prepared);
    assert property (@(posedge clk) disable iff (reset)
        retire_rsp_valid && !retire_pay |=> retire_rsp_valid &&
        $stable({retire_rsp_boot_id, retire_rsp_epoch}));
    assert property (@(posedge clk) disable iff (reset)
        qualify_boot_pay |-> !source_open && !source_prepared);
    assert property (@(posedge clk) disable iff (reset)
        $rose(source_prepared) |-> $past(qualify_prepared));
    assert property (@(posedge clk) disable iff (reset)
        qualify_prepared |-> $past(qualify_boot_pay));
    assert property (@(posedge clk) disable iff (reset)
        source_open |-> source_prepared && mounted && boot_idle && healthy && !protocol_fault);
    assert property (@(posedge clk) disable iff (reset)
        source_prepared |=> source_prepared);
`endif
endmodule
