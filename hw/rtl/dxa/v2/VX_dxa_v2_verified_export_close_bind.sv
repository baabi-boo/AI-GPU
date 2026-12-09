// SPDX-License-Identifier: Apache-2.0

// Passive one-job binder for the original write-grant close. The upstream
// verifier in this profile is the concrete readback owner with its own paid
// read-window revocation enabled. None of these observations drives READY.
module VX_dxa_v2_verified_export_close_bind #(
    parameter int DESC_ID_W = 8,
    parameter bit ALLOW_VERIFIED_READ_ERROR_CLOSE = 1'b0,
    parameter bit ALLOW_EXPORT_WRITE_MEDIA_CLOSE = 1'b0
) (
    input wire clk,
    input wire reset,
    input wire independent_fault,

    input wire write_grant_live,
    input wire [31:0] write_grant_epoch,
    input wire [63:0] write_grant_base, write_grant_end,
    input wire source_booked,
    input wire [31:0] source_epoch,
    input wire [63:0] source_base, source_end,

    input wire export_valid, export_ready,
    input wire [31:0] export_epoch,
    input wire [DESC_ID_W-1:0] export_desc,
    input wire [7:0] export_tag,
    input wire [63:0] export_dst,

    input wire export_rsp_valid, export_rsp_ready,
    input wire [31:0] export_rsp_epoch,
    input wire [DESC_ID_W-1:0] export_rsp_desc,
    input wire [7:0] export_rsp_tag,
    input wire [63:0] export_rsp_dst,
    input wire [2:0] export_rsp_status,
    input wire [6:0] export_rsp_verified_bytes,
    input wire export_rsp_write_paid,
    input wire [2:0] export_rsp_write_status,
    input wire export_rsp_write_error, export_rsp_write_corrected,

    input wire verify_valid, verify_ready,
    input wire [31:0] verify_epoch,
    input wire [DESC_ID_W-1:0] verify_desc,
    input wire [7:0] verify_export_tag, verify_tag,
    input wire [63:0] verify_dst,

    input wire verify_rsp_valid, verify_rsp_ready,
    input wire [31:0] verify_rsp_epoch,
    input wire [DESC_ID_W-1:0] verify_rsp_desc,
    input wire [7:0] verify_rsp_export_tag, verify_rsp_tag,
    input wire [63:0] verify_rsp_dst,
    input wire [2:0] verify_rsp_status,
    input wire [6:0] verify_rsp_verified_bytes,
    input wire verify_rsp_cfg_paid, verify_rsp_read_paid,
    input wire [1:0] verify_rsp_cfg_status,
    input wire [2:0] verify_rsp_read_status,
    input wire verify_rsp_read_error, verify_rsp_read_corrected,
    input wire verify_protocol_fault,

    output wire close_valid,
    input wire close_ready,
    output wire [31:0] close_epoch,
    output wire [63:0] close_source_base, close_source_end,
    output wire [63:0] close_dest_base, close_dest_end,
    output wire identity_fault
);
    typedef enum logic [2:0] {UNBOOKED, EXPORT_OWED, VERIFY_ARMED,
                              VERIFY_OWED, AUTHORIZE_OWED, AUTH_SENT, DENIED} state_t;
    state_t state_q;
    logic [31:0] epoch_q;
    logic [DESC_ID_W-1:0] desc_q;
    logic [63:0] base_q, end_q, src_base_q, src_end_q;
    logic [7:0] export_tag_q, verify_tag_q;
    logic fault_q;

    function automatic bit known(input logic v);
        return (v === 1'b0) || (v === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire export_take = (export_valid === 1'b1) && (export_ready === 1'b1);
    wire export_pay = (export_rsp_valid === 1'b1) && (export_rsp_ready === 1'b1);
    wire verify_take = (verify_valid === 1'b1) && (verify_ready === 1'b1);
    wire verify_pay = (verify_rsp_valid === 1'b1) && (verify_rsp_ready === 1'b1);

    wire candidate_known = known(^{export_epoch,export_desc,export_tag,export_dst,
                                    write_grant_base,write_grant_end,source_base,source_end});
    wire candidate_grant = candidate_known && (write_grant_live === 1'b1)
        && (source_booked === 1'b1) && (export_epoch != 0)
        && (write_grant_epoch === export_epoch) && (source_epoch === export_epoch)
        && (export_dst === write_grant_base) && (write_grant_base[5:0] === 0)
        && (({1'b0,write_grant_base}+65'd64) === {1'b0,write_grant_end})
        && (source_base < source_end)
        && ((source_end <= write_grant_base) || (write_grant_end <= source_base));
    wire same_grant = (write_grant_live === 1'b1) && (write_grant_epoch === epoch_q)
        && (write_grant_base === base_q) && (write_grant_end === end_q)
        && (source_booked === 1'b1) && (source_epoch === epoch_q)
        && (source_base === src_base_q) && (source_end === src_end_q);

    wire export_echo = (export_rsp_epoch === epoch_q) && (export_rsp_desc === desc_q)
        && (export_rsp_tag === export_tag_q) && (export_rsp_dst === base_q)
        && known(^export_rsp_status);
    wire export_clean = (export_rsp_status === 3'd0) && (export_rsp_verified_bytes === 7'd64)
        && (export_rsp_write_paid === 1'b1) && (export_rsp_write_status === 3'd0)
        && (export_rsp_write_error === 1'b0) && (export_rsp_write_corrected === 1'b0);
    // Trusted egress reports WRITE_MEDIA only for its actual paid, owned
    // stock WRITE terminal. This close is independent of any readback.
    wire permitted_write_media_code = ALLOW_EXPORT_WRITE_MEDIA_CLOSE && (export_rsp_status === 3'd4);
    wire export_write_media = permitted_write_media_code && (export_rsp_verified_bytes === 7'd0)
        && (export_rsp_write_paid === 1'b1) && (export_rsp_write_status === 3'd5)
        && (export_rsp_write_error === 1'b1) && (export_rsp_write_corrected === 1'b0);
    wire verify_offer = (verify_epoch === epoch_q) && (verify_desc === desc_q)
        && (verify_export_tag === export_tag_q) && (verify_dst === base_q) && known(^verify_tag);
    wire verify_echo = (verify_rsp_epoch === epoch_q) && (verify_rsp_desc === desc_q)
        && (verify_rsp_export_tag === export_tag_q) && (verify_rsp_tag === verify_tag_q)
        && (verify_rsp_dst === base_q) && known(^verify_rsp_status);
    wire verify_clean = (verify_rsp_status === 3'd0) && (verify_rsp_verified_bytes === 7'd64)
        && (verify_rsp_cfg_paid === 1'b1) && (verify_rsp_cfg_status === 2'd0)
        && (verify_rsp_read_paid === 1'b1) && (verify_rsp_read_status === 3'd0)
        && (verify_rsp_read_error === 1'b0) && (verify_rsp_read_corrected === 1'b0);
    // These codes are usable only as exact, completed read terminals from
    // the opted-in verifier. They never turn an error into a success report.
    wire clean_mismatch = (verify_rsp_status === 3'd1) && (verify_rsp_read_status === 3'd0)
        && (verify_rsp_read_error === 1'b0) && (verify_rsp_read_corrected === 1'b0);
    wire matched_media = (verify_rsp_status === 3'd2) && (verify_rsp_read_status === 3'd5)
        && (verify_rsp_read_error === 1'b1) && (verify_rsp_read_corrected === 1'b0);
    wire matched_corrected = (verify_rsp_status === 3'd3) && (verify_rsp_read_status === 3'd0)
        && (verify_rsp_read_error === 1'b0) && (verify_rsp_read_corrected === 1'b1);
    wire permitted_error_code = ALLOW_VERIFIED_READ_ERROR_CLOSE &&
        ((verify_rsp_status === 3'd1) || (verify_rsp_status === 3'd2) || (verify_rsp_status === 3'd3));
    wire verified_error = permitted_error_code && (verify_rsp_verified_bytes === 7'd0)
        && (verify_rsp_cfg_paid === 1'b1) && (verify_rsp_cfg_status === 2'd0)
        && (verify_rsp_read_paid === 1'b1) && (clean_mismatch || matched_media || matched_corrected);
    wire verify_close_exact = verify_clean || verified_error;

    wire broken_order = (export_take && (state_q != UNBOOKED || !candidate_grant))
        || (export_pay && (state_q != EXPORT_OWED || !export_echo || !same_grant))
        || (verify_take && (state_q != VERIFY_ARMED || !verify_offer || !same_grant))
        || (verify_pay && (state_q != VERIFY_OWED || !verify_echo || !same_grant));
    wire mismatch = (export_pay && (((export_rsp_status === 3'd0) && !export_clean)
                                 || (permitted_write_media_code && !export_write_media)))
        || (verify_pay && ((verify_rsp_status === 3'd0) || permitted_error_code) && !verify_close_exact);
    wire active = state_q == EXPORT_OWED || state_q == VERIFY_ARMED ||
                  state_q == VERIFY_OWED || state_q == AUTHORIZE_OWED;
    wire upstream_fault = (independent_fault !== 1'b0) || (verify_protocol_fault !== 1'b0);
    wire fault_now = broken_order || mismatch || (export_take && upstream_fault)
        || (active && (!same_grant || upstream_fault));

    wire authorize_now = (state_q == VERIFY_OWED) && verify_pay && verify_close_exact && !fault_q && !fault_now;
    wire authorize_export_now = (state_q == EXPORT_OWED) && export_pay && export_write_media && !fault_q && !fault_now;
    assign close_valid = live && (state_q == AUTHORIZE_OWED);
    wire close_take = close_valid && (close_ready === 1'b1);
    // Capture on original report payment, then hold the exact new authority
    // until the original grant owner can actually accept the close command.
    assign close_epoch = close_valid ? epoch_q : '0;
    assign close_source_base = close_valid ? src_base_q : '0;
    assign close_source_end = close_valid ? src_end_q : '0;
    assign close_dest_base = close_valid ? base_q : '0;
    assign close_dest_end = close_valid ? end_q : '0;
    assign identity_fault = live && fault_q;

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            state_q <= UNBOOKED;
            {epoch_q,desc_q,base_q,end_q,src_base_q,src_end_q,export_tag_q,verify_tag_q} <= '0;
            fault_q <= 1'b0;
        end else if (live) begin
            if (fault_now)
                fault_q <= 1'b1;
            if (state_q == AUTHORIZE_OWED) begin
                // Never withdraw an already exposed typed offer on fault.
                // The grant owner's independent physical checks may keep
                // READY low until a coordinated reset.
                if (close_take)
                    state_q <= AUTH_SENT;
            end else if (fault_now) begin
                state_q <= DENIED;
            end else begin
                case (state_q)
                    UNBOOKED: if (export_take && (independent_fault === 1'b0)
                                  && (verify_protocol_fault === 1'b0)) begin
                        {epoch_q,desc_q,export_tag_q} <= {export_epoch,export_desc,export_tag};
                        {base_q,end_q,src_base_q,src_end_q} <=
                            {write_grant_base,write_grant_end,source_base,source_end};
                        state_q <= EXPORT_OWED;
                    end
                    EXPORT_OWED: if (export_pay) begin
                        if (authorize_export_now)
                            state_q <= AUTHORIZE_OWED;
                        else
                            state_q <= export_clean ? VERIFY_ARMED : DENIED;
                    end
                    VERIFY_ARMED: if (verify_take) begin
                        verify_tag_q <= verify_tag;
                        state_q <= VERIFY_OWED;
                    end
                    VERIFY_OWED: if (verify_pay) state_q <= authorize_now ? AUTHORIZE_OWED : DENIED;
                    AUTH_SENT,DENIED: begin end
                    default: begin
                        fault_q <= 1'b1;
                        state_q <= DENIED;
                    end
                endcase
            end
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        authorize_now |-> verify_pay && same_grant && verify_echo && verify_close_exact);
    if (ALLOW_EXPORT_WRITE_MEDIA_CLOSE) begin : g_assert_export_media
        assert property (@(posedge clk) disable iff (reset !== 1'b0)
            authorize_export_now |=> close_valid);
    end
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        close_valid && !close_take |=> close_valid && $stable({
            close_epoch,close_source_base,close_source_end,close_dest_base,close_dest_end}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        close_take |=> !close_valid);
`endif
endmodule
