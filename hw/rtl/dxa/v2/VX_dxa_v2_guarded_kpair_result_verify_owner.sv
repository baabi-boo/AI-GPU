// SPDX-License-Identifier: Apache-2.0

// One cold readback of one actually written P161 result, through a separate
// stock read-only window. All P161 inputs are passive payment observations.
// That path owns its READY, and the guard's c2 tag is not the public tag.
// The stock verification response only exposes typed evidence. The optional
// separate host egress remains private until its exact paid closure.
// The opt-in mode pays for revocation of its own installed window before
// publishing any terminal associated with that window.
// Coordinated reset only; no retry, rollback, or persistence guarantee.
module VX_dxa_v2_guarded_kpair_result_verify_owner
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
#(
    parameter integer HBM_ADDR_WIDTH = 25,
    parameter integer GUARD_TAG_BITS = 8,
    parameter logic [7:0] CFG_TAG = 8'h9e,
    parameter bit REVOKE_VERIFY_WINDOW = 1'b0,
    parameter bit ENABLE_HOST_RESULT = 1'b0,
    localparam integer WINDOW_BITS = HBM_ADDR_WIDTH + 7
) (
    input  wire clk,
    input  wire reset,
    input  wire independent_fault,

    // From the passive, exact P161 write-authority witness. Compare the
    // full original grant again before projecting an address for c3.
    input  wire dest_grant_live,
    input  wire [31:0] dest_grant_epoch,
    input  wire [63:0] dest_grant_base, dest_grant_end,

    input  wire p161_cmd_fire,
    input  wire [31:0] p161_cmd_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] p161_cmd_desc_id,
    input  wire [7:0] p161_cmd_tag,
    input  wire [63:0] p161_cmd_dst,

    input  wire p161_guard_req_fire,
    input  wire [1:0] p161_guard_req_op,
    input  wire [HBM_ADDR_WIDTH-1:0] p161_guard_req_beat,
    input  wire [GUARD_TAG_BITS-1:0] p161_guard_req_tag,
    input  wire [511:0] p161_guard_req_data,
    input  wire [63:0] p161_guard_req_strobe,
    input  wire p161_guard_rsp_fire,
    input  wire [1:0] p161_guard_rsp_op,
    input  wire [GUARD_TAG_BITS-1:0] p161_guard_rsp_tag,
    input  wire [511:0] p161_guard_rsp_data,
    input  wire p161_guard_rsp_corrected, p161_guard_rsp_error,

    input  wire p161_result_fire,
    input  wire [31:0] p161_result_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] p161_result_desc_id,
    input  wire [7:0] p161_result_tag,
    input  wire [63:0] p161_result_dst,
    input  wire [2:0] p161_result_status,
    input  wire [6:0] p161_result_verified_bytes,
    input  wire p161_result_read_paid,
    input  wire [1:0] p161_result_read_status,
    input  wire p161_result_ld_paid,
    input  tmem_status_e p161_result_ld_status,
    input  wire [7:0] p161_result_ld_lane_mask,
    input  wire p161_result_ld_ecc_ce, p161_result_ld_ecc_ue,
    input  wire p161_result_write_paid,
    input  wire [2:0] p161_result_write_status,
    input  wire p161_result_write_error, p161_result_write_corrected,

    input  wire verify_cmd_valid,
    output wire verify_cmd_ready,
    input  wire [31:0] verify_cmd_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] verify_cmd_desc_id,
    input  wire [7:0] verify_cmd_export_tag, verify_cmd_tag,
    input  wire [63:0] verify_cmd_dst,

    output wire cfg_valid,
    input  wire cfg_ready,
    output wire cfg_enable, cfg_allow_read, cfg_allow_write,
    output wire [WINDOW_BITS-1:0] cfg_window_base, cfg_window_end,
    output wire [7:0] cfg_tag,
    input  wire cfg_terminal_allow,
    input  wire cfg_rsp_valid,
    output wire cfg_rsp_ready,
    input  wire [7:0] cfg_rsp_tag,
    input  wire [1:0] cfg_rsp_status,

    output wire client_req_valid,
    input  wire client_req_ready,
    output wire [1:0] client_req_op,
    output wire [HBM_ADDR_WIDTH-1:0] client_req_beat,
    output wire [GUARD_TAG_BITS-1:0] client_req_tag,
    output wire [511:0] client_req_data,
    output wire [63:0] client_req_strobe,
    input  wire read_terminal_allow,
    input  wire client_rsp_valid,
    output wire client_rsp_ready,
    input  wire [1:0] client_rsp_op,
    input  wire [GUARD_TAG_BITS-1:0] client_rsp_tag,
    input  wire [511:0] client_rsp_data,
    input  wire client_rsp_corrected, client_rsp_error,
    input  wire [2:0] client_rsp_status,

    output wire verify_rsp_valid,
    input  wire verify_rsp_ready,
    output wire [31:0] verify_rsp_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] verify_rsp_desc_id,
    output wire [7:0] verify_rsp_export_tag, verify_rsp_verify_tag,
    output wire [63:0] verify_rsp_dst,
    output wire [2:0] verify_rsp_status,
    output wire [6:0] verify_rsp_verified_bytes,
    output wire verify_rsp_cfg_paid,
    output wire [1:0] verify_rsp_cfg_status,
    output wire verify_rsp_read_paid,
    output wire [2:0] verify_rsp_read_status,
    output wire verify_rsp_read_error, verify_rsp_read_corrected,
    output wire busy,
    output wire parked,
    output wire protocol_fault,

    output wire host_result_valid,
    input  wire host_result_ready,
    output wire [31:0] host_result_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] host_result_desc_id,
    output wire [7:0] host_result_export_tag, host_result_verify_tag,
    output wire [63:0] host_result_dst,
    output wire [511:0] host_result_payload,
    output wire host_result_protocol_fault,
    input  wire host_close_pay,
    input  wire [31:0] host_close_epoch,
    input  wire [63:0] host_close_base
);
    localparam logic [2:0] MATCH = 3'd0, DATA_MISMATCH = 3'd1, READ_MEDIA = 3'd2,
        READ_CORRECTED = 3'd3, CFG_REJECTED = 3'd4, PROTOCOL = 3'd5;
    localparam logic [2:0] P161_OK = 3'd0, P161_LAST_STATUS = 3'd5;
    localparam logic [1:0] INSTALLED = 2'd0, REVOKED = 2'd1;
    localparam logic [7:0] REVOKE_CFG_TAG = CFG_TAG ^ 8'h01;
    localparam logic [2:0] WINDOW_OK = 3'd0, WINDOW_MEDIA = 3'd5;
    localparam logic [1:0] READ = 2'd0, WRITE = 2'd1;
    localparam logic [64:0] APERTURE_END = 65'd1 << (HBM_ADDR_WIDTH + 6);

    if (HBM_ADDR_WIDTH < 1 || HBM_ADDR_WIDTH > 25 || GUARD_TAG_BITS < 8) begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_guarded_kpair_result_verify_owner: unsupported guard geometry");
    end

    typedef enum logic [3:0] {
        TRACK_CMD, TRACK_WRITE, TRACK_WRITE_RESULT, TRACK_RESULT,
        ARMED, OFFER_CFG, WAIT_CFG, OFFER_READ, WAIT_READ, HOLD, DONE, PARK,
        OFFER_REVOKE, WAIT_REVOKE
    } state_t;
    state_t state_q;
    logic [31:0] epoch_q;
    logic [TCU_V2_DESC_ID_W-1:0] desc_id_q;
    logic [63:0] grant_base_q, grant_end_q, dst_q;
    logic [7:0] export_tag_q, verify_tag_q;
    logic [GUARD_TAG_BITS-1:0] old_guard_tag_q;
    logic [511:0] expected_q;
    logic [2:0] status_q, read_status_q;
    logic [1:0] cfg_status_q;
    logic old_write_clean_q, cfg_paid_q, read_paid_q, read_error_q, read_corrected_q;
    logic cfg_held_q, read_held_q, cfg_refused_q, read_refused_q, fault_q;

    function automatic bit known(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction

    if (REVOKE_VERIFY_WINDOW && !known(^CFG_TAG)) begin : g_bad_cfg_tag
        initial $fatal(1, "VX_dxa_v2_guarded_kpair_result_verify_owner: unknown configuration tag");
    end

    wire live = reset === 1'b0;
    wire revoke_phase = REVOKE_VERIFY_WINDOW && (state_q == OFFER_REVOKE || state_q == WAIT_REVOKE);
    wire old_grant_live = dest_grant_live === 1'b1;
    wire same_old_grant = old_grant_live && (dest_grant_epoch === epoch_q)
        && (dest_grant_base === grant_base_q) && (dest_grant_end === grant_end_q);
    wire lost_old_grant = ((state_q >= TRACK_WRITE && state_q < DONE) || revoke_phase)
        && !same_old_grant;
    wire grant_geometry_ok = known(^{dest_grant_epoch, dest_grant_base, dest_grant_end})
        && (dest_grant_epoch != 32'd0) && (dest_grant_base[5:0] == 0)
        && ({1'b0, dest_grant_base} + 65'd64 == {1'b0, dest_grant_end})
        && ({1'b0, dest_grant_end} <= APERTURE_END);

    // A real P161 BAD_DEST can pay without a WRITE. Track that identity but
    // never populate the expected-data register from anything but c2 pay.
    wire export_cmd_owned = state_q == TRACK_CMD && old_grant_live && grant_geometry_ok
        && (p161_cmd_epoch === dest_grant_epoch) && known(^{p161_cmd_desc_id, p161_cmd_tag, p161_cmd_dst});
    wire observe_export_cmd = (p161_cmd_fire === 1'b1) && export_cmd_owned;
    wire old_write_owned = state_q == TRACK_WRITE && same_old_grant && (dst_q === grant_base_q)
        && (p161_guard_req_op === WRITE) && (p161_guard_req_strobe === 64'hffff_ffff_ffff_ffff)
        && known(^{p161_guard_req_beat, p161_guard_req_tag, p161_guard_req_data})
        && ((65'(p161_guard_req_beat) << 6) == {1'b0, dst_q});
    wire observe_old_write = (p161_guard_req_fire === 1'b1) && old_write_owned;
    wire old_write_result_owned = state_q == TRACK_WRITE_RESULT
        && (p161_guard_rsp_op === WRITE) && (p161_guard_rsp_tag === old_guard_tag_q)
        && (p161_guard_rsp_data === '0) && (p161_guard_rsp_corrected === 1'b0)
        && known(p161_guard_rsp_error);
    wire observe_old_write_result = (p161_guard_rsp_fire === 1'b1) && old_write_result_owned;

    wire export_result_owned = (state_q == TRACK_RESULT || state_q == TRACK_WRITE)
        && (p161_result_epoch === epoch_q) && (p161_result_desc_id === desc_id_q)
        && (p161_result_tag === export_tag_q) && (p161_result_dst === dst_q)
        && known(^p161_result_status) && (p161_result_status <= P161_LAST_STATUS);
    wire observe_export_result = (p161_result_fire === 1'b1) && export_result_owned;
    wire export_result_good = state_q == TRACK_RESULT && old_write_clean_q && same_old_grant
        && (p161_result_status === P161_OK) && (p161_result_verified_bytes === 7'd64)
        && (p161_result_read_paid === 1'b1) && (p161_result_read_status === 2'd0)
        && (p161_result_ld_paid === 1'b1) && (p161_result_ld_status === TMEM_STATUS_OK)
        && (p161_result_ld_lane_mask === 8'hff) && (p161_result_ld_ecc_ce === 1'b0)
        && (p161_result_ld_ecc_ue === 1'b0) && (p161_result_write_paid === 1'b1)
        && (p161_result_write_status === WINDOW_OK) && (p161_result_write_error === 1'b0)
        && (p161_result_write_corrected === 1'b0);
    wire bad_observation = ((p161_cmd_fire !== 1'b0) && !observe_export_cmd)
        || ((p161_guard_req_fire !== 1'b0) && !observe_old_write)
        || ((p161_guard_rsp_fire !== 1'b0) && !observe_old_write_result)
        || ((p161_result_fire !== 1'b0) &&
            (!observe_export_result || ((p161_result_status === P161_OK) && !export_result_good)));

    wire cfg_offer = cfg_rsp_valid === 1'b1;
    wire cfg_install_owned = state_q == WAIT_CFG && (cfg_rsp_tag === CFG_TAG)
        && known(^cfg_rsp_status);
    wire cfg_revoke_owned = REVOKE_VERIFY_WINDOW && state_q == WAIT_REVOKE
        && (cfg_rsp_tag === REVOKE_CFG_TAG) && (cfg_rsp_status === REVOKED);
    wire cfg_owned = !cfg_refused_q && (cfg_install_owned || cfg_revoke_owned);
    wire bad_cfg_head = (cfg_rsp_valid !== 1'b0) && (!cfg_offer || !cfg_owned);
    assign cfg_rsp_ready = live && cfg_owned && cfg_offer && (cfg_terminal_allow === 1'b1);
    wire cfg_pay = cfg_offer && cfg_rsp_ready;

    wire read_offer = client_rsp_valid === 1'b1;
    wire read_owned = state_q == WAIT_READ && !read_refused_q && (client_rsp_op === READ)
        && (client_rsp_tag === GUARD_TAG_BITS'(verify_tag_q))
        && known(^{client_rsp_error, client_rsp_corrected, client_rsp_status});
    wire bad_read_head = (client_rsp_valid !== 1'b0) && (!read_offer || !read_owned);
    wire usable_read = (client_rsp_status === WINDOW_OK) && (client_rsp_error === 1'b0)
        && known(^client_rsp_data);
    wire media_read = (client_rsp_status === WINDOW_MEDIA) && (client_rsp_error === 1'b1)
        && (client_rsp_corrected === 1'b0) && (client_rsp_data === '0);
    wire bad_read_result = read_offer && read_owned && !(usable_read || media_read);
    assign client_rsp_ready = live && read_owned && read_offer && (read_terminal_allow === 1'b1);
    wire read_pay = read_offer && client_rsp_ready;

    wire fault_now = (independent_fault !== 1'b0) || lost_old_grant || bad_observation
        || bad_cfg_head || bad_read_head || bad_read_result;
    wire fault_active = fault_q || fault_now;
    wire verify_match = (verify_cmd_epoch === epoch_q) && (verify_cmd_desc_id === desc_id_q)
        && (verify_cmd_export_tag === export_tag_q) && (verify_cmd_dst === dst_q) && known(^verify_cmd_tag);
    assign verify_cmd_ready = live && state_q == ARMED && !fault_active && verify_match;
    wire verify_take = verify_cmd_ready && (verify_cmd_valid === 1'b1);

    // A paid install owns cleanup of this independent R-only window. Loss
    // of fresh authority cannot block cleanup. An unowned configuration
    // head, however, cannot be allowed to requalify as the revoke receipt.
    wire install_cfg_offer = live && state_q == OFFER_CFG && (cfg_held_q || !fault_active);
    wire revoke_cfg_offer = live && REVOKE_VERIFY_WINDOW && state_q == OFFER_REVOKE
        && (cfg_held_q || (!cfg_refused_q && !bad_cfg_head));
    assign cfg_valid = install_cfg_offer || revoke_cfg_offer;
    assign cfg_enable = install_cfg_offer;
    assign cfg_allow_read = install_cfg_offer;
    assign cfg_allow_write = 1'b0;
    assign cfg_window_base = install_cfg_offer ? grant_base_q[WINDOW_BITS-1:0] : '0;
    assign cfg_window_end = install_cfg_offer ? grant_end_q[WINDOW_BITS-1:0] : '0;
    assign cfg_tag = install_cfg_offer ? CFG_TAG : revoke_cfg_offer ? REVOKE_CFG_TAG : '0;
    wire cfg_take = cfg_valid && (cfg_ready === 1'b1);

    assign client_req_valid = live && state_q == OFFER_READ && (read_held_q || !fault_active);
    assign client_req_op = READ;
    assign client_req_beat = client_req_valid ? dst_q[HBM_ADDR_WIDTH+5:6] : '0;
    assign client_req_tag = client_req_valid ? GUARD_TAG_BITS'(verify_tag_q) : '0;
    assign client_req_data = '0;
    assign client_req_strobe = '0;
    wire read_take = client_req_valid && (client_req_ready === 1'b1);

    assign verify_rsp_valid = live && state_q == HOLD;
    assign verify_rsp_epoch = verify_rsp_valid ? epoch_q : '0;
    assign verify_rsp_desc_id = verify_rsp_valid ? desc_id_q : '0;
    assign verify_rsp_export_tag = verify_rsp_valid ? export_tag_q : '0;
    assign verify_rsp_verify_tag = verify_rsp_valid ? verify_tag_q : '0;
    assign verify_rsp_dst = verify_rsp_valid ? dst_q : '0;
    assign verify_rsp_status = verify_rsp_valid ? status_q : MATCH;
    assign verify_rsp_verified_bytes = verify_rsp_valid && status_q == MATCH ? 7'd64 : 7'd0;
    assign verify_rsp_cfg_paid = verify_rsp_valid && cfg_paid_q;
    assign verify_rsp_cfg_status = verify_rsp_cfg_paid ? cfg_status_q : INSTALLED;
    assign verify_rsp_read_paid = verify_rsp_valid && read_paid_q;
    assign verify_rsp_read_status = verify_rsp_read_paid ? read_status_q : WINDOW_OK;
    assign verify_rsp_read_error = verify_rsp_read_paid && read_error_q;
    assign verify_rsp_read_corrected = verify_rsp_read_paid && read_corrected_q;
    wire verify_pay = verify_rsp_valid && (verify_rsp_ready === 1'b1);
    assign busy = live && ((state_q >= OFFER_CFG && state_q < DONE) || revoke_phase);
    assign parked = live && (fault_active || state_q == PARK || (verify_rsp_valid && status_q != MATCH));
    assign protocol_fault = live && fault_active;

    if (ENABLE_HOST_RESULT) begin : g_host_result
        if (!REVOKE_VERIFY_WINDOW) begin : g_invalid_scope
            initial $fatal(1, "host result requires the guarded read window close");
        end
        logic verify_armed_q;
        always_ff @(posedge clk) begin
            if (reset) verify_armed_q <= 1'b0;
            else if (verify_take) verify_armed_q <= 1'b1;
        end
        // host_close_pay already denotes a matching stock REVOKED config
        // response. Only the verify path can arm this optional host result.
        // Neither this sink nor its diagnostic drives a stock permit.
        VX_dxa_v2_paid_result_latch #(.DESC_BITS(TCU_V2_DESC_ID_W)) u_paid_result (
            .clk, .reset, .independent_fault(fault_active),
            .read_pay, .read_clean_match(usable_read && !client_rsp_corrected &&
                !fault_active && (client_rsp_data === expected_q)),
            .read_epoch(epoch_q), .read_desc(desc_id_q), .read_export_tag(export_tag_q),
            .read_verify_tag(verify_tag_q), .read_dst(dst_q), .read_payload(client_rsp_data),
            .report_pay(verify_pay), .report_clean_match(status_q == MATCH && cfg_paid_q &&
                read_paid_q && !read_error_q && !read_corrected_q && !fault_active),
            .report_epoch(verify_rsp_epoch), .report_desc(verify_rsp_desc_id),
            .report_export_tag(verify_rsp_export_tag), .report_verify_tag(verify_rsp_verify_tag),
            .report_dst(verify_rsp_dst),
            .close_pay(host_close_pay && verify_armed_q), .close_revoked(1'b1),
            .close_epoch(host_close_epoch), .close_dst(host_close_base),
            .result_valid(host_result_valid), .result_ready(host_result_ready),
            .result_epoch(host_result_epoch), .result_desc(host_result_desc_id),
            .result_export_tag(host_result_export_tag), .result_verify_tag(host_result_verify_tag),
            .result_dst(host_result_dst), .result_payload(host_result_payload),
            .protocol_fault(host_result_protocol_fault)
        );
    end else begin : g_no_host_result
        wire unused_host_inputs = &{1'b0,host_result_ready,host_close_pay,host_close_epoch,host_close_base};
        assign {host_result_valid,host_result_epoch,host_result_desc_id,host_result_export_tag,
            host_result_verify_tag,host_result_dst,host_result_payload,host_result_protocol_fault} = '0;
    end


    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= TRACK_CMD;
            {epoch_q, desc_id_q, export_tag_q, verify_tag_q} <= '0;
            {grant_base_q, grant_end_q, dst_q, old_guard_tag_q, expected_q} <= '0;
            {old_write_clean_q, cfg_paid_q, read_paid_q, read_error_q, read_corrected_q} <= '0;
            {cfg_held_q, read_held_q, cfg_refused_q, read_refused_q, fault_q} <= '0;
            {status_q, cfg_status_q, read_status_q} <= '0;
        end else if (live) begin
            if (fault_now) fault_q <= 1'b1;
            if (bad_cfg_head) cfg_refused_q <= 1'b1;
            if (bad_read_head) read_refused_q <= 1'b1;
            cfg_held_q <= cfg_valid && !cfg_take;
            read_held_q <= client_req_valid && !read_take;

            case (state_q)
                TRACK_CMD: if (observe_export_cmd && !fault_active) begin
                    epoch_q <= p161_cmd_epoch;
                    grant_base_q <= dest_grant_base;
                    grant_end_q <= dest_grant_end;
                    desc_id_q <= p161_cmd_desc_id;
                    export_tag_q <= p161_cmd_tag;
                    dst_q <= p161_cmd_dst;
                    state_q <= TRACK_WRITE;
                end else if (fault_active) begin
                    state_q <= PARK;
                end
                TRACK_WRITE: if (observe_old_write && !fault_active) begin
                    old_guard_tag_q <= p161_guard_req_tag;
                    expected_q <= p161_guard_req_data;
                    state_q <= TRACK_WRITE_RESULT;
                end else if (fault_active || observe_export_result) begin
                    state_q <= PARK;
                end
                TRACK_WRITE_RESULT: if (observe_old_write_result) begin
                    old_write_clean_q <= !p161_guard_rsp_error && !fault_active;
                    state_q <= TRACK_RESULT;
                end else if (fault_active) begin
                    state_q <= PARK;
                end
                TRACK_RESULT: if (fault_active || observe_export_result)
                    state_q <= (!fault_active && export_result_good) ? ARMED : PARK;
                ARMED: if (verify_take) begin
                    verify_tag_q <= verify_cmd_tag;
                    state_q <= OFFER_CFG;
                end else if (fault_active) begin
                    state_q <= PARK;
                end
                OFFER_CFG: if (cfg_take) begin
                    state_q <= WAIT_CFG;
                end else if (fault_active && !cfg_held_q) begin
                    status_q <= PROTOCOL;
                    state_q <= HOLD;
                end
                WAIT_CFG: if (cfg_pay) begin
                    cfg_paid_q <= 1'b1;
                    cfg_status_q <= cfg_rsp_status;
                    if (!fault_active && cfg_rsp_status == INSTALLED) begin
                        state_q <= OFFER_READ;
                    end else begin
                        status_q <= fault_active ? PROTOCOL : CFG_REJECTED;
                        state_q <= (REVOKE_VERIFY_WINDOW && cfg_rsp_status == INSTALLED)
                            ? OFFER_REVOKE : HOLD;
                    end
                end
                OFFER_READ: if (read_take) begin
                    state_q <= WAIT_READ;
                end else if (fault_active && !read_held_q) begin
                    status_q <= PROTOCOL;
                    state_q <= REVOKE_VERIFY_WINDOW ? OFFER_REVOKE : HOLD;
                end
                WAIT_READ: if (read_pay) begin
                    read_paid_q <= 1'b1;
                    read_status_q <= client_rsp_status;
                    read_error_q <= client_rsp_error;
                    read_corrected_q <= client_rsp_corrected;
                    if (fault_active) begin
                        status_q <= PROTOCOL;
                    end else if (media_read) begin
                        status_q <= READ_MEDIA;
                    end else if (client_rsp_corrected) begin
                        status_q <= READ_CORRECTED;
                    end else begin
                        status_q <= (client_rsp_data === expected_q) ? MATCH : DATA_MISMATCH;
                    end
                    state_q <= REVOKE_VERIFY_WINDOW ? OFFER_REVOKE : HOLD;
                end
                OFFER_REVOKE: if (cfg_take) begin
                    state_q <= WAIT_REVOKE;
                end else if (!cfg_held_q && (cfg_refused_q || bad_cfg_head)) begin
                    // No owned revoke can be credited on a corrupted head.
                    state_q <= PARK;
                end
                WAIT_REVOKE: if (cfg_pay) begin
                    // Keep the paid install and read evidence intact. The
                    // stock window closes on this exact REVOKED payment.
                    if (fault_active)
                        status_q <= PROTOCOL;
                    state_q <= HOLD;
                end
                HOLD: if (verify_pay)
                    state_q <= (!fault_active && status_q == MATCH) ? DONE : PARK;
                DONE, PARK: begin end
                default: begin
                    fault_q <= 1'b1;
                    state_q <= PARK;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        $rose(state_q == TRACK_WRITE_RESULT) |-> $past(observe_old_write && !fault_active)
        && (expected_q === $past(p161_guard_req_data)));
    assert property (@(posedge clk) disable iff (reset)
        $rose(state_q == ARMED) |-> $past(observe_export_result && export_result_good && !fault_active));
    assert property (@(posedge clk) disable iff (reset)
        install_cfg_offer |-> cfg_valid && old_write_clean_q && (dst_q == grant_base_q)
        && ({1'b0, grant_base_q} + 65'd64 == {1'b0, grant_end_q})
        && ({1'b0, grant_end_q} <= APERTURE_END) && cfg_enable && cfg_allow_read && !cfg_allow_write);
    assert property (@(posedge clk) disable iff (reset)
        cfg_valid && !cfg_take |=> cfg_valid
        && $stable({cfg_enable, cfg_allow_read, cfg_allow_write, cfg_window_base, cfg_window_end, cfg_tag}));
    assert property (@(posedge clk) disable iff (reset)
        client_req_valid |-> cfg_paid_q && cfg_status_q == INSTALLED
        && client_req_op == READ && client_req_data == '0 && client_req_strobe == '0);
    assert property (@(posedge clk) disable iff (reset)
        client_req_valid && !read_take |=> client_req_valid
        && $stable({client_req_op, client_req_beat, client_req_tag, client_req_data, client_req_strobe}));
    if (REVOKE_VERIFY_WINDOW) begin : g_assert_revoke
        assert property (@(posedge clk) disable iff (reset)
            revoke_cfg_offer |-> cfg_paid_q && cfg_status_q == INSTALLED && !client_req_valid
            && !cfg_enable && !cfg_allow_read && !cfg_allow_write
            && cfg_window_base == '0 && cfg_window_end == '0 && cfg_tag == REVOKE_CFG_TAG);
        assert property (@(posedge clk) disable iff (reset)
            $rose(state_q == OFFER_REVOKE) && status_q == MATCH |->
            $past(read_pay && usable_read && !client_rsp_corrected && !fault_active && (client_rsp_data === expected_q)));
        assert property (@(posedge clk) disable iff (reset)
            $rose(verify_rsp_valid) && verify_rsp_cfg_paid && verify_rsp_cfg_status == INSTALLED |->
            $past(cfg_pay && cfg_revoke_owned));
    end else begin : g_assert_direct
        assert property (@(posedge clk) disable iff (reset)
            $rose(verify_rsp_valid) && verify_rsp_status == MATCH |->
            $past(read_pay && usable_read && !client_rsp_corrected && !fault_active && (client_rsp_data === expected_q)));
    end
    assert property (@(posedge clk) disable iff (reset)
        verify_rsp_valid |-> ((verify_rsp_status == MATCH)
        ? (verify_rsp_verified_bytes == 7'd64 && verify_rsp_cfg_paid && verify_rsp_read_paid)
        : (verify_rsp_verified_bytes == 7'd0)));
    assert property (@(posedge clk) disable iff (reset)
        verify_rsp_valid && !verify_pay |=> verify_rsp_valid && $stable({verify_rsp_epoch, verify_rsp_desc_id,
        verify_rsp_export_tag, verify_rsp_verify_tag, verify_rsp_dst, verify_rsp_status, verify_rsp_verified_bytes,
        verify_rsp_cfg_paid, verify_rsp_cfg_status, verify_rsp_read_paid, verify_rsp_read_status,
        verify_rsp_read_error, verify_rsp_read_corrected}));
`endif
endmodule
