// SPDX-License-Identifier: Apache-2.0

// Bind a separate stock write-only destination grant to a real second
// result-row receipt and a closed primary window. No data plane port is
// exposed here. The lower shared CFG switch must map cfg_window_idle to
// actual first-window closure and no older accepted lower debt.
module VX_dxa_v2_second_result_write_authority (
    input wire clk, reset, independent_fault,
    input wire first_close_take, first_host_paid,
    output wire first_close_qualified,
    input wire [31:0] first_host_epoch, first_close_epoch,
    input wire [63:0] first_closed_base, first_closed_end,
    input wire [6:0] first_verified_bytes,
    input wire [7:0] first_install_tag, first_revoke_tag,
    input wire cfg_window_idle,

    input wire lease_live,
    input wire [31:0] lease_epoch, lease_prepare_id,
    input wire row_take,
    input wire [31:0] row_epoch, row_prepare_id,
    input wire [7:0] row_desc, row_tag,
    input wire [1:0] row_status,
    input wire row_ld_paid, row_ecc_ce, row_ecc_ue,
    input wire [2:0] row_ld_status,
    input wire [511:0] row_bytes,

    input wire auth_valid,
    output wire auth_ready,
    input wire [31:0] auth_epoch, auth_prepare_id,
    input wire [7:0] auth_desc, auth_tag,
    input wire cfg_terminal_allow,

    output wire cfg_valid,
    input wire cfg_ready,
    output wire cfg_enable, cfg_allow_read, cfg_allow_write,
    output wire [31:0] cfg_window_base, cfg_window_end,
    output wire [7:0] cfg_tag,
    input wire cfg_rsp_valid,
    output wire cfg_rsp_ready,
    input wire [7:0] cfg_rsp_tag,
    input wire [1:0] cfg_rsp_status,

    output wire auth_rsp_valid,
    input wire auth_rsp_ready,
    output wire [31:0] auth_rsp_epoch, auth_rsp_prepare_id,
    output wire [7:0] auth_rsp_desc, auth_rsp_tag,
    output wire [1:0] auth_rsp_status, auth_rsp_cfg_status,
    output wire auth_rsp_cfg_paid,
    output wire dest_grant_live,
    output wire [31:0] dest_grant_epoch,
    output wire [63:0] dest_grant_base, dest_grant_end,
    output wire protocol_fault,
    // Only the real stock lease-retire take, after native W revoke.
    input wire lease_retire_take
);
    localparam logic [63:0] PRIMARY_BASE=64'h300, PRIMARY_END=64'h340,
        SECOND_BASE=64'h340, SECOND_END=64'h380, SECOND_SOURCE=64'h240;
    typedef enum logic [2:0] { WAIT_FIRST, WAIT_ROW, ARMED, INFLIGHT, RETIRED, PARK, SEALED } phase_t;
    phase_t phase_q;
    logic [31:0] first_epoch_q, epoch_q, prepare_q;
    logic [6:0] first_install_q, first_revoke_q, load_tag_q;
    logic [7:0] desc_q;
    logic quiet_q, fault_q;
    wire lower_auth_ready, lower_fault, core_grant_live;
    wire [31:0] core_grant_epoch;
    wire [63:0] core_grant_base, core_grant_end;

    function automatic bit known(input logic x);
        return x===1'b0 || x===1'b1;
    endfunction

    wire live = reset===1'b0;
    wire first_exact = phase_q==WAIT_FIRST && first_close_take===1'b1 && first_host_paid===1'b1
        && known(^{first_host_epoch,first_close_epoch,first_install_tag,first_revoke_tag})
        && first_host_epoch!=32'd0 && first_host_epoch===first_close_epoch
        && first_closed_base===PRIMARY_BASE && first_closed_end===PRIMARY_END
        && first_verified_bytes===7'd64 && first_install_tag[6:0]!=first_revoke_tag[6:0];
    wire row_owned = phase_q==WAIT_ROW && row_take===1'b1 && lease_live===1'b1
        && known(^{row_epoch,row_prepare_id,row_desc,row_tag,row_status,lease_epoch,lease_prepare_id})
        && row_epoch!=32'd0 && row_epoch!=first_epoch_q
        && row_epoch===lease_epoch && row_prepare_id!=32'd0 && row_prepare_id===lease_prepare_id;
    wire row_exact = row_owned && row_status===2'd0 && row_ld_paid===1'b1
        && row_ld_status===3'd0 && {row_ecc_ce,row_ecc_ue}===2'b00 && known(^row_bytes);
    wire row_failed = row_owned && (row_status===2'd1 || row_status===2'd2)
        && row_ld_paid===1'b1 && row_bytes==='0;
    wire owned_lease = lease_live===1'b1 && lease_epoch===epoch_q && lease_prepare_id===prepare_q;
    wire auth_shape = known(^{auth_epoch,auth_prepare_id,auth_desc,auth_tag})
        && auth_epoch===epoch_q && auth_prepare_id===prepare_q && auth_desc===desc_q
        && auth_tag[6:0]!=first_install_q && auth_tag[6:0]!=first_revoke_q
        && auth_tag[6:0]!=load_tag_q;
    wire bound_phase = phase_q==ARMED || phase_q==INFLIGHT || phase_q==RETIRED;
    // cfg_window_idle is a pre-booking condition only. A real installation
    // will change it; that must not invalidate a legitimately owed receipt.
    wire terminal=phase_q==RETIRED && owned_lease && lease_retire_take===1'b1;
    wire bad = independent_fault!==1'b0 || (lease_retire_take!==1'b0 && !terminal)
        || (first_close_take!==1'b0 && !first_exact)
        || (row_take!==1'b0 && !(row_exact || row_failed))
        || (bound_phase && !owned_lease)
        || (phase_q==ARMED && auth_valid!==1'b0 && (auth_valid!==1'b1 || !auth_shape));
    wire eligible = live && phase_q==ARMED && owned_lease && !bad && !fault_q
        && quiet_q && cfg_window_idle===1'b1 && auth_shape;
    assign first_close_qualified = live && first_exact && !bad && !fault_q;
    assign auth_ready = eligible && lower_auth_ready;
    wire auth_take = auth_ready && auth_valid===1'b1;
    assign auth_rsp_prepare_id = auth_rsp_valid ? prepare_q : '0;
    assign auth_rsp_desc = auth_rsp_valid ? desc_q : '0;
    assign dest_grant_live = phase_q==RETIRED && core_grant_live && owned_lease && !bad && !fault_q;
    assign dest_grant_epoch = dest_grant_live ? core_grant_epoch : '0;
    assign dest_grant_base = dest_grant_live ? core_grant_base : '0;
    assign dest_grant_end = dest_grant_live ? core_grant_end : '0;
    assign protocol_fault = live && (fault_q || lower_fault);

    wire source_booked;
    wire [31:0] booked_source_epoch;
    wire [63:0] booked_source_base, booked_source_end;
    wire unused_source = &{1'b0,source_booked,booked_source_epoch,booked_source_base,booked_source_end};
    VX_dxa_v2_hbm_result_write_grant u_lower (
        .clk, .reset, .source_launch(live && row_exact && !bad && !fault_q),
        .source_launch_epoch(row_epoch), .source_window_base(SECOND_SOURCE), .source_window_end(PRIMARY_BASE),
        .write_retired(bound_phase && owned_lease), .write_retired_epoch(epoch_q),
        .independent_fault(bad || fault_q),
        .auth_valid(eligible && auth_valid===1'b1), .auth_ready(lower_auth_ready),
        .auth_epoch, .auth_tag, .auth_base(SECOND_BASE), .auth_end(SECOND_END), .cfg_terminal_allow,
        .cfg_valid, .cfg_ready, .cfg_enable, .cfg_allow_read, .cfg_allow_write,
        .cfg_window_base, .cfg_window_end, .cfg_tag, .cfg_rsp_valid, .cfg_rsp_ready, .cfg_rsp_tag, .cfg_rsp_status,
        .auth_rsp_valid, .auth_rsp_ready, .auth_rsp_epoch, .auth_rsp_tag, .auth_rsp_status,
        .auth_rsp_cfg_paid, .auth_rsp_cfg_status,
        .dest_grant_live(core_grant_live), .dest_grant_epoch(core_grant_epoch),
        .dest_grant_base(core_grant_base), .dest_grant_end(core_grant_end),
        .source_booked, .booked_source_epoch, .booked_source_base, .booked_source_end,
        .grant_protocol_fault(lower_fault)
    );

    always_ff @(posedge clk) begin
        if (reset===1'b1) begin
            phase_q<=WAIT_FIRST;
            {first_epoch_q,epoch_q,prepare_q,first_install_q,first_revoke_q,desc_q,load_tag_q,quiet_q,fault_q}<='0;
        end else if (live) begin
            quiet_q<=phase_q==ARMED && cfg_window_idle===1'b1;
            if (bad || lower_fault) fault_q<=1'b1;
            case (phase_q)
                WAIT_FIRST: if (bad || fault_q) phase_q<=PARK;
                    else if (first_exact) begin
                        first_epoch_q<=first_close_epoch;
                        first_install_q<=first_install_tag[6:0];
                        first_revoke_q<=first_revoke_tag[6:0];
                        phase_q<=WAIT_ROW;
                    end
                WAIT_ROW: if (bad || fault_q || row_failed) phase_q<=PARK;
                    else if (row_exact) begin
                        {epoch_q,prepare_q,desc_q,load_tag_q}<={row_epoch,row_prepare_id,row_desc,row_tag[6:0]};
                        phase_q<=ARMED;
                    end
                ARMED: if (bad || fault_q || lower_fault) phase_q<=PARK;
                    else if (auth_take) phase_q<=INFLIGHT;
                INFLIGHT: if (auth_rsp_valid && auth_rsp_ready===1'b1) begin
                    if (auth_rsp_status===2'd0 && auth_rsp_cfg_status===2'd0 && auth_rsp_cfg_paid
                        && !bad && !fault_q && !lower_fault) phase_q<=RETIRED;
                    else phase_q<=PARK;
                end
                RETIRED: if (terminal) phase_q<=SEALED;
                PARK,SEALED: ;
                default: begin fault_q<=1'b1; phase_q<=PARK; end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        cfg_valid |-> cfg_enable && cfg_allow_write && !cfg_allow_read &&
                     cfg_window_base==32'h340 && cfg_window_end==32'h380);
    assert property (@(posedge clk) disable iff (reset)
        dest_grant_live |-> dest_grant_base==SECOND_BASE && dest_grant_end==SECOND_END && !auth_ready);
`endif
endmodule
