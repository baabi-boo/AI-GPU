// SPDX-License-Identifier: Apache-2.0

// One-shot handoff of the physical VERIFY client, not of either WRITE grant.
// cfg_take is a payment between the first native window and its existing
// verify owner; a command or a cleared "busy" flag is not that payment.
module VX_dxa_v2_second_verify_lane_handoff (
    input  wire clk, reset, independent_fault, first_terminal_closed,
    input  wire cfg_take,
    input  wire [1:0] cfg_status,
    input  wire [7:0] cfg_tag,
    input  wire [31:0] cfg_epoch,
    input  wire [63:0] cfg_base, cfg_end,

    input  wire old_req_valid, old_req_ready,
    input  wire [1:0] old_req_op,
    input  wire [24:0] old_req_beat,
    input  wire [7:0] old_req_tag,
    input  wire [511:0] old_req_data,
    input  wire [63:0] old_req_strobe,
    input  wire lane_rsp_valid, old_rsp_ready,
    input  wire [1:0] old_rsp_op,
    input  wire [7:0] old_rsp_tag,
    input  wire [511:0] old_rsp_data,
    input  wire old_rsp_error, old_rsp_corrected,

    input  wire report_valid, report_ready,
    input  wire [31:0] report_epoch,
    input  wire [7:0] report_desc, report_export_tag, report_verify_tag,
    input  wire [63:0] report_dst,
    input  wire [2:0] report_status, report_read_status,
    input  wire [6:0] report_bytes,
    input  wire report_cfg_paid, report_read_paid, report_error, report_corrected,
    input  wire [1:0] report_cfg_status,
    input  wire host_valid, host_ready,
    input  wire [31:0] host_epoch,
    input  wire [7:0] host_desc, host_export_tag, host_verify_tag,
    input  wire [63:0] host_dst,

    output wire second_selected,
    output wire [7:0] native_xor,
    output wire [127:0] retired_tag_classes,
    output wire protocol_fault
);
    localparam logic [1:0] INSTALLED=2'd0, REVOKED=2'd1, READ=2'd0;
    localparam logic [63:0] PRIMARY=64'h300, END_EXCL=64'h340;
    typedef enum logic [3:0] {INSTALL, NATIVE_REQUEST, NATIVE_RETURN, REVOKE,
        REPORT, HOST, SETTLE, SECOND, DECLINED} state_t;
    state_t state_q;
    logic quiet_q, fault_q;
    logic [31:0] epoch_q;
    logic [7:0] install_q, native_q, desc_q, export_q, verify_q;
    logic [6:0] revoke_q;
    function automatic bit known(input logic parity);
        return parity===1'b0 || parity===1'b1;
    endfunction
    function automatic logic [127:0] tag_class(input logic [6:0] low);
        return 128'b1 << low;
    endfunction
    wire live = reset===1'b0;
    wire cfg_shape = known(^{cfg_epoch,cfg_tag,cfg_status})
        && cfg_epoch!=0 && cfg_base===PRIMARY && cfg_end===END_EXCL;
    wire cfg_install = state_q==INSTALL && cfg_take===1'b1 && cfg_shape && cfg_status===INSTALLED;
    // Native owner itself validates its fixed install tag and its revoke tag
    // before asserting cfg_rsp_ready. Both actual echoes are retained.
    wire cfg_revoke = state_q==REVOKE && cfg_take===1'b1 && cfg_shape &&
        cfg_epoch===epoch_q && cfg_status===REVOKED && cfg_tag===(install_q^8'h01);
    wire req_pay = old_req_valid===1'b1 && old_req_ready===1'b1;
    wire req_ok = state_q==NATIVE_REQUEST && old_req_op===READ && old_req_beat===25'd12
        && known(^old_req_tag) && old_req_strobe==='0 && old_req_data==='0;
    wire rsp_pay = state_q!=SECOND && lane_rsp_valid===1'b1 && old_rsp_ready===1'b1;
    wire rsp_owned = state_q==NATIVE_RETURN && old_rsp_op===READ && old_rsp_tag===native_q;
    wire rsp_ok = rsp_owned && {old_rsp_error,old_rsp_corrected}===2'b00 && known(^old_rsp_data);
    wire rsp_device = rsp_owned && ((old_rsp_error===1'b1 && old_rsp_corrected===1'b0 && old_rsp_data==='0)
        || (old_rsp_error===1'b0 && old_rsp_corrected===1'b1 && known(^old_rsp_data)));
    wire report_pay = report_valid===1'b1 && report_ready===1'b1;
    wire report_ok = state_q==REPORT && report_epoch===epoch_q && report_dst===PRIMARY
        && known(^{report_desc,report_export_tag,report_verify_tag}) && report_bytes===7'd64
        && report_status===3'd0 && report_cfg_paid===1'b1 && report_cfg_status===INSTALLED
        && report_read_paid===1'b1 && report_read_status===3'd0 && {report_error,report_corrected}===2'b00;
    wire host_pay = host_valid===1'b1 && host_ready===1'b1;
    wire host_ok = state_q==HOST && host_epoch===epoch_q && host_dst===PRIMARY
        && {host_desc,host_export_tag,host_verify_tag}==={desc_q,export_q,verify_q};
    wire quiet = first_terminal_closed===1'b1 && {old_req_valid,lane_rsp_valid,cfg_take,report_valid,host_valid}==='0;
    wire late_old = state_q==SECOND && {old_req_valid,cfg_take,report_valid,host_valid}!=='0;
    // A genuine failed first path declines the second route; genuine read
    // data mismatch is known only at the first verifier's typed report.
    wire cfg_declined = state_q==INSTALL && cfg_take===1'b1 && cfg_shape
        && (cfg_status===2'd2 || cfg_status===2'd3);
    wire report_declined = report_pay && known(^report_status) && report_status!=3'd0;
    wire bad_observation = state_q!=DECLINED &&
        ((cfg_take!==1'b0 && !(cfg_install || cfg_revoke || cfg_declined))
        || (req_pay && !req_ok) || (rsp_pay && !(rsp_ok || rsp_device))
        || (report_pay && !(report_ok || report_declined)) || (host_pay && !host_ok));
    wire settle_intrusion = state_q==SETTLE && {old_req_valid,lane_rsp_valid,cfg_take,report_valid,host_valid}!=='0;
    wire fault_now = independent_fault!==1'b0 || late_old || settle_intrusion || bad_observation;
    assign second_selected = live && state_q==SECOND;
    // New one-shot stock window resets its sole local native token to zero.
    // Present a distinct low-seven physical class even for two fresh
    // same-op windows, and inverse-translate the echo at the new window.
    assign native_xor = second_selected ? (native_q ^ 8'h01) : '0;
    assign retired_tag_classes = second_selected ? tag_class(install_q[6:0]) | tag_class(revoke_q)
        | tag_class(native_q[6:0]) | tag_class(export_q[6:0]) | tag_class(verify_q[6:0]) : '0;
    assign protocol_fault = live && (fault_q || fault_now);
    always_ff @(posedge clk) begin
        if (reset===1'b1) begin
            state_q<=INSTALL;
            {epoch_q,install_q,revoke_q,native_q,desc_q,export_q,verify_q,quiet_q,fault_q}<='0;
        end else if (live) begin
            quiet_q<=state_q==SETTLE && quiet;
            if (fault_now) fault_q<=1'b1;
            if (state_q!=SECOND && (fault_q || fault_now || cfg_declined || (rsp_device && rsp_pay) || report_declined))
                state_q<=DECLINED;
            else case (state_q)
                INSTALL: if (cfg_install) begin
                    {epoch_q,install_q}<={cfg_epoch,cfg_tag};
                    state_q<=NATIVE_REQUEST;
                end
                NATIVE_REQUEST: if (req_pay && req_ok) begin native_q<=old_req_tag; state_q<=NATIVE_RETURN; end
                NATIVE_RETURN: if (rsp_pay && rsp_ok) state_q<=REVOKE;
                REVOKE: if (cfg_revoke) begin revoke_q<=cfg_tag[6:0]; state_q<=REPORT; end
                REPORT: if (report_pay && report_ok) begin
                    {desc_q,export_q,verify_q}<={report_desc,report_export_tag,report_verify_tag};
                    state_q<=HOST;
                end
                HOST: if (host_pay && host_ok) state_q<=SETTLE;
                SETTLE: if (quiet && quiet_q) state_q<=SECOND;
                SECOND,DECLINED: ;
                default: begin state_q<=DECLINED;fault_q<=1'b1;end
            endcase
        end
    end
endmodule
