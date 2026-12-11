// SPDX-License-Identifier: Apache-2.0

// Bind a separate, read-only stock window to an observed second WRITE.
// The lower read and matching revoke both have to pay before bytes qualify.
// This owner is an internal verifier, not a host result latch.
module VX_dxa_v2_second_guarded_result_verify_owner (
    input wire clk, reset, independent_fault,
    input wire lease_live,
    input wire [31:0] lease_epoch, lease_prepare_id,

    input wire row_take,
    input wire [31:0] row_epoch, row_prepare_id,
    input wire [7:0] row_desc, row_tag,
    input wire [1:0] row_status,
    input wire row_ld_paid,
    input wire [511:0] row_payload,

    input wire write_take,
    input wire [31:0] write_epoch, write_prepare_id,
    input wire [7:0] write_desc, write_tag,
    input wire [63:0] write_destination,
    input wire [1:0] write_status,
    input wire write_paid,
    input wire [2:0] write_window_status,
    input wire [127:0] retired_tag_classes,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_epoch, cmd_prepare_id,
    input wire [7:0] cmd_desc, cmd_write_tag, cmd_read_tag,

    output wire cfg_valid,
    input wire cfg_ready,
    output wire cfg_enable, cfg_allow_read, cfg_allow_write,
    output wire [31:0] cfg_base, cfg_end,
    output wire [7:0] cfg_tag,
    input wire cfg_rsp_valid,
    output wire cfg_rsp_ready,
    input wire [7:0] cfg_rsp_tag,
    input wire [1:0] cfg_rsp_status,

    output wire read_valid,
    input wire read_ready,
    output wire [1:0] read_op,
    output wire [24:0] read_beat,
    output wire [7:0] read_tag,
    input wire read_rsp_valid,
    output wire read_rsp_ready,
    input wire [1:0] read_rsp_op,
    input wire [7:0] read_rsp_tag,
    input wire [511:0] read_rsp_payload,
    input wire [2:0] read_rsp_status,
    input wire read_rsp_error, read_rsp_corrected,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [31:0] rsp_epoch, rsp_prepare_id,
    output wire [7:0] rsp_desc, rsp_write_tag, rsp_read_tag,
    output wire [63:0] rsp_destination,
    output wire [1:0] rsp_status,
    output wire rsp_install_paid, rsp_read_paid, rsp_revoke_paid,
    output wire [2:0] rsp_read_status,
    output wire rsp_read_corrected,
    output wire [6:0] rsp_verified_bytes,
    output wire [511:0] rsp_verified_payload,
    output wire protocol_fault
);
    localparam logic [1:0] READ=2'd0, OK=2'd0, DEVICE_ERROR=2'd1, DIFFERENT=2'd2, PROTOCOL=2'd3;
    localparam logic [1:0] CFG_INSTALLED=2'd0, CFG_REVOKED=2'd1;
    localparam logic [2:0] READ_OK=3'd0, MEDIA_ERROR=3'd5;
    localparam logic [31:0] BASE=32'h340, END_EXCL=32'h380;
    localparam logic [24:0] BEAT=25'd13;
    typedef enum logic [3:0] {
        WAIT_ROW, WAIT_WRITE, ARMED, OFFER_INSTALL, WAIT_INSTALL,
        OFFER_READ, WAIT_READ, OFFER_REVOKE, WAIT_REVOKE, REPORT, SEALED, PARK
    } phase_t;
    phase_t phase_q;
    logic [31:0] epoch_q, prepare_q;
    logic [7:0] desc_q, write_tag_q, read_tag_q;
    logic [6:0] tmem_tag_class_q;
    logic [127:0] retired_q;
    logic [511:0] expected_q, observed_q;
    logic [1:0] outcome_q;
    logic [2:0] lower_status_q;
    logic cfg_held_q, read_held_q, cfg_refused_q, read_refused_q, fault_q;
    logic installed_q, revoked_q, read_paid_q, corrected_q;

    function automatic bit known(input logic x);
        return x===1'b0 || x===1'b1;
    endfunction

    wire live = reset===1'b0;
    wire owned_lease = lease_live===1'b1 && lease_epoch===epoch_q && lease_prepare_id===prepare_q;
    wire row_owned = phase_q==WAIT_ROW && row_take===1'b1 && lease_live===1'b1
        && known(^{row_epoch,row_prepare_id,row_desc,row_tag,row_status})
        && row_epoch!=0 && row_prepare_id!=0 && row_epoch===lease_epoch && row_prepare_id===lease_prepare_id;
    wire row_ok = row_owned && row_status===OK && row_ld_paid===1'b1 && known(^row_payload);
    wire row_failed = row_owned && (row_status===DEVICE_ERROR || row_status===DIFFERENT)
        && row_ld_paid===1'b1 && row_payload==='0;
    wire write_owned = phase_q==WAIT_WRITE && write_take===1'b1 && owned_lease
        && known(^{write_epoch,write_prepare_id,write_desc,write_tag,write_status})
        && write_epoch===epoch_q && write_prepare_id===prepare_q && write_desc===desc_q
        && write_tag[6:0]!=tmem_tag_class_q && write_destination==={32'd0,BASE};
    wire write_ok = write_owned && write_status===OK && write_paid===1'b1
        && write_window_status===READ_OK && known(^retired_tag_classes);
    wire write_failed = write_owned && write_status===DEVICE_ERROR && write_paid===1'b1
        && write_window_status===MEDIA_ERROR;

    wire [6:0] offer_install_tag=cmd_read_tag[6:0]^7'h40, offer_revoke_tag=cmd_read_tag[6:0]^7'h20;
    wire [7:0] booked_install_tag=read_tag_q^8'h40, booked_revoke_tag=read_tag_q^8'h20;
    wire [127:0] blocked = retired_q | retired_tag_classes | (128'b1 << tmem_tag_class_q)
        | (128'b1 << write_tag_q[6:0]);
    wire cmd_good = known(^{cmd_epoch,cmd_prepare_id,cmd_desc,cmd_write_tag,cmd_read_tag})
        && cmd_epoch===epoch_q && cmd_prepare_id===prepare_q && cmd_desc===desc_q && cmd_write_tag===write_tag_q
        && blocked[cmd_read_tag[6:0]]===1'b0 && blocked[offer_install_tag]===1'b0
        && blocked[offer_revoke_tag]===1'b0;

    wire cfg_has_valid = cfg_rsp_valid===1'b1;
    wire install_owned = phase_q==WAIT_INSTALL && cfg_has_valid && !cfg_refused_q
        && cfg_rsp_tag===booked_install_tag && known(^cfg_rsp_status) && cfg_rsp_status!=CFG_REVOKED;
    wire revoke_owned = phase_q==WAIT_REVOKE && cfg_has_valid && !cfg_refused_q
        && cfg_rsp_tag===booked_revoke_tag && cfg_rsp_status===CFG_REVOKED;
    wire bad_cfg = cfg_rsp_valid!==1'b0 && !(install_owned || revoke_owned);
    wire read_has_valid = read_rsp_valid===1'b1;
    wire read_clean_shape = read_rsp_status===READ_OK && read_rsp_error===1'b0 && known(^read_rsp_payload);
    wire read_error_shape = known(^read_rsp_status) && read_rsp_status!=READ_OK && read_rsp_error===1'b1
        && read_rsp_corrected===1'b0 && read_rsp_payload==='0;
    wire read_owned = phase_q==WAIT_READ && read_has_valid && !read_refused_q
        && read_rsp_tag===read_tag_q && read_rsp_op===READ && known(read_rsp_corrected)
        && (read_clean_shape || read_error_shape);
    wire bad_read = read_rsp_valid!==1'b0 && !read_owned;
    wire scope_needed = phase_q==WAIT_WRITE || phase_q==ARMED || phase_q==OFFER_INSTALL || phase_q==WAIT_INSTALL
        || phase_q==OFFER_READ || phase_q==WAIT_READ || phase_q==OFFER_REVOKE || phase_q==WAIT_REVOKE;
    wire bad = independent_fault!==1'b0 || bad_cfg || bad_read
        || (row_take!==1'b0 && !(row_ok || row_failed))
        || (write_take!==1'b0 && !(write_ok || write_failed))
        || (scope_needed && !owned_lease)
        || (phase_q==ARMED && cmd_valid!==1'b0 && (cmd_valid!==1'b1 || !cmd_good));

    assign cmd_ready = live && phase_q==ARMED && !fault_q && !bad && cmd_good;
    wire install_offer = live && phase_q==OFFER_INSTALL && (cfg_held_q || (!fault_q && !bad));
    // A real install has to be disabled even after its public scope faults.
    wire revoke_offer = live && phase_q==OFFER_REVOKE && (cfg_held_q || (!cfg_refused_q && !bad_cfg));
    assign cfg_valid = install_offer || revoke_offer;
    assign cfg_enable = install_offer;
    assign cfg_allow_read = install_offer;
    assign cfg_allow_write = 1'b0;
    assign cfg_base = install_offer ? BASE : '0;
    assign cfg_end = install_offer ? END_EXCL : '0;
    assign cfg_tag = install_offer ? booked_install_tag : revoke_offer ? booked_revoke_tag : '0;
    wire cfg_issue=cfg_valid && cfg_ready===1'b1;
    assign cfg_rsp_ready = live && (install_owned || revoke_owned);
    assign read_valid = live && phase_q==OFFER_READ && (read_held_q || (!fault_q && !bad));
    assign read_op = READ;
    assign read_beat = read_valid ? BEAT : '0;
    assign read_tag = read_valid ? read_tag_q : '0;
    wire read_issue = read_valid && read_ready===1'b1;
    assign read_rsp_ready = live && read_owned;
    assign rsp_valid = live && phase_q==REPORT;
    assign rsp_epoch = rsp_valid ? epoch_q : '0;
    assign rsp_prepare_id = rsp_valid ? prepare_q : '0;
    assign rsp_desc = rsp_valid ? desc_q : '0;
    assign rsp_read_tag = rsp_valid ? read_tag_q : '0;
    assign rsp_write_tag = rsp_valid ? write_tag_q : '0;
    assign rsp_destination = rsp_valid ? {32'd0,BASE} : '0;
    assign rsp_status = rsp_valid ? outcome_q : OK;
    assign rsp_install_paid = rsp_valid && installed_q;
    assign rsp_read_paid = rsp_valid && read_paid_q;
    assign rsp_revoke_paid = rsp_valid && revoked_q;
    assign rsp_read_status = rsp_read_paid ? lower_status_q : READ_OK;
    assign rsp_read_corrected = rsp_read_paid && corrected_q;
    assign rsp_verified_bytes = rsp_valid && revoked_q && outcome_q==OK ? 7'd64 : '0;
    assign rsp_verified_payload = rsp_verified_bytes==7'd64 ? observed_q : '0;
    assign protocol_fault = live && fault_q;

    always_ff @(posedge clk) begin
        if (reset===1'b1) begin
            phase_q<=WAIT_ROW;
            {epoch_q,prepare_q,desc_q,write_tag_q,read_tag_q,tmem_tag_class_q,retired_q,expected_q,observed_q,
             outcome_q,lower_status_q,cfg_held_q,read_held_q,cfg_refused_q,read_refused_q,fault_q,
             installed_q,revoked_q,read_paid_q,corrected_q}<='0;
        end else if (live) begin
            if (bad) fault_q<=1'b1;
            if (cfg_rsp_valid===1'b0) cfg_refused_q<=1'b0;
            else if (bad_cfg) cfg_refused_q<=1'b1;
            if (read_rsp_valid===1'b0) read_refused_q<=1'b0;
            else if (bad_read) read_refused_q<=1'b1;
            cfg_held_q<=cfg_valid && !cfg_issue;
            read_held_q<=read_valid && !read_issue;
            case (phase_q)
                WAIT_ROW: if (bad || fault_q || row_failed) phase_q<=PARK;
                    else if (row_ok) begin
                        {epoch_q,prepare_q,desc_q,tmem_tag_class_q,expected_q}
                            <={row_epoch,row_prepare_id,row_desc,row_tag[6:0],row_payload};
                        phase_q<=WAIT_WRITE;
                    end
                WAIT_WRITE: if (bad || fault_q || write_failed) phase_q<=PARK;
                    else if (write_ok) begin
                        {write_tag_q,retired_q}<={write_tag,retired_tag_classes};
                        phase_q<=ARMED;
                    end
                ARMED: if (bad || fault_q) phase_q<=PARK;
                    else if (cmd_ready && cmd_valid===1'b1) begin
                        read_tag_q<=cmd_read_tag;
                        phase_q<=OFFER_INSTALL;
                    end
                OFFER_INSTALL: if (cfg_issue) phase_q<=WAIT_INSTALL;
                    else if ((bad || fault_q) && !cfg_held_q) begin
                        outcome_q<=PROTOCOL;phase_q<=REPORT;
                    end
                WAIT_INSTALL: if (cfg_rsp_ready) begin
                    if (cfg_rsp_status===CFG_INSTALLED) begin
                        installed_q<=1'b1;
                        if (bad || fault_q) begin outcome_q<=PROTOCOL;phase_q<=OFFER_REVOKE;end
                        else phase_q<=OFFER_READ;
                    end else begin
                        if (bad || fault_q) outcome_q<=PROTOCOL;
                        else outcome_q<=DEVICE_ERROR;
                        phase_q<=REPORT;
                    end
                end
                OFFER_READ: if (read_issue) phase_q<=WAIT_READ;
                    else if ((bad || fault_q) && !read_held_q) begin
                        outcome_q<=PROTOCOL;phase_q<=OFFER_REVOKE;
                    end
                WAIT_READ: if (read_rsp_ready) begin
                    read_paid_q<=1'b1;
                    {lower_status_q,corrected_q}<={read_rsp_status,read_rsp_corrected};
                    if (bad || fault_q || (read_rsp_status!=READ_OK && read_rsp_status!=MEDIA_ERROR)) begin
                        outcome_q<=PROTOCOL;fault_q<=1'b1;
                    end else if (read_rsp_status==MEDIA_ERROR || read_rsp_corrected) outcome_q<=DEVICE_ERROR;
                    else if (read_rsp_payload!==expected_q) outcome_q<=DIFFERENT;
                    else observed_q<=read_rsp_payload;
                    phase_q<=OFFER_REVOKE;
                end
                OFFER_REVOKE: if (cfg_issue) phase_q<=WAIT_REVOKE;
                WAIT_REVOKE: if (cfg_rsp_ready) begin
                    revoked_q<=1'b1;
                    if (bad || fault_q) outcome_q<=PROTOCOL;
                    phase_q<=REPORT;
                end
                REPORT: if (rsp_ready===1'b1) phase_q<=SEALED;
                SEALED,PARK: ;
                default:begin phase_q<=PARK;fault_q<=1'b1;end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        cfg_valid |-> !cfg_allow_write && (!cfg_enable ||
                    (cfg_allow_read && cfg_base==BASE && cfg_end==END_EXCL)));
    assert property (@(posedge clk) disable iff (reset)
        rsp_verified_bytes==7'd64 |-> rsp_install_paid && rsp_read_paid && rsp_revoke_paid);
`endif
endmodule
