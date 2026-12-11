// SPDX-License-Identifier: Apache-2.0

// Sends one matured second result row through the actual write-only window
// installed by a separate owner. It cannot read the window or emit a host
// payload. A paid WRITE is not a readback/fence or a close certificate.
module VX_dxa_v2_second_guarded_result_write_owner (
    input wire clk, reset, independent_fault,
    input wire lease_live,
    input wire [31:0] lease_epoch, lease_prepare_id,

    input wire row_take,
    input wire [31:0] row_epoch, row_prepare_id,
    input wire [7:0] row_desc, row_tag,
    input wire [1:0] row_status,
    input wire row_ld_paid, row_ecc_ce, row_ecc_ue,
    input wire [2:0] row_ld_status,
    input wire [511:0] row_bytes,

    input wire grant_take,
    input wire [31:0] grant_epoch, grant_prepare_id,
    input wire [7:0] grant_desc, grant_tag,
    input wire [1:0] grant_status, grant_cfg_status,
    input wire grant_cfg_paid, grant_live,
    input wire [31:0] live_grant_epoch,
    input wire [63:0] live_grant_base, live_grant_end,
    input wire [127:0] excluded_data_tag_classes,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_epoch, cmd_prepare_id,
    input wire [7:0] cmd_desc, cmd_tag,

    output wire req_valid,
    input wire req_ready,
    output wire [1:0] req_op,
    output wire [24:0] req_beat,
    output wire [7:0] req_tag,
    output wire [511:0] req_data,
    output wire [63:0] req_strobe,
    input wire wnd_rsp_valid,
    output wire wnd_rsp_ready,
    input wire [1:0] wnd_rsp_op,
    input wire [7:0] wnd_rsp_tag,
    input wire [511:0] wnd_rsp_data,
    input wire [2:0] wnd_rsp_status,
    input wire wnd_rsp_error, wnd_rsp_corrected,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [31:0] rsp_epoch, rsp_prepare_id,
    output wire [7:0] rsp_desc, rsp_tag,
    output wire [63:0] rsp_destination,
    output wire [1:0] rsp_status,
    output wire rsp_write_paid,
    output wire [2:0] rsp_write_status,
    output wire protocol_fault
);
    localparam logic [1:0] WRITE=2'd1, OK=2'd0, DEVICE_ERROR=2'd1, PROTOCOL=2'd2;
    localparam logic [2:0] WND_OK=3'd0, WND_MEDIA_ERROR=3'd5;
    localparam logic [63:0] BASE=64'h340, END_EXCL=64'h380;
    localparam logic [24:0] BEAT=25'hd;
    typedef enum logic [2:0] { WAIT_ROW, WAIT_GRANT, ARMED, OFFER, WAIT_WND, REPORT, SEALED, PARK } phase_t;
    phase_t phase_q;
    logic [31:0] epoch_q, prepare_q;
    logic [7:0] desc_q, command_tag_q;
    logic [6:0] read_class_q, grant_class_q;
    logic [127:0] excluded_q;
    logic [511:0] bytes_q;
    logic offer_held_q, refused_q, fault_q, write_paid_q;
    logic [1:0] status_q;
    logic [2:0] write_status_q;

    function automatic bit known(input logic x);
        return x===1'b0 || x===1'b1;
    endfunction

    wire live = reset===1'b0;
    wire row_owned = phase_q==WAIT_ROW && row_take===1'b1 && lease_live===1'b1
        && known(^{row_epoch,row_prepare_id,row_desc,row_tag,row_status})
        && row_epoch!=0 && row_prepare_id!=0 && row_epoch===lease_epoch && row_prepare_id===lease_prepare_id;
    wire row_ok = row_owned && row_status===2'd0 && row_ld_paid===1'b1
        && row_ld_status===3'd0 && {row_ecc_ce,row_ecc_ue}===2'b00 && known(^row_bytes);
    wire row_failed = row_owned && (row_status===2'd1 || row_status===2'd2)
        && row_ld_paid===1'b1 && row_bytes==='0;
    wire lease_ok = lease_live===1'b1 && lease_epoch===epoch_q && lease_prepare_id===prepare_q;
    wire grant_owned = phase_q==WAIT_GRANT && grant_take===1'b1 && lease_ok
        && known(^{grant_epoch,grant_prepare_id,grant_desc,grant_tag,grant_status})
        && grant_epoch===epoch_q && grant_prepare_id===prepare_q && grant_desc===desc_q
        && grant_tag[6:0]!=read_class_q;
    wire grant_ok = grant_owned && grant_status===2'd0 && grant_cfg_paid===1'b1
        && grant_cfg_status===2'd0 && known(^excluded_data_tag_classes);
    wire grant_rejected = grant_owned && grant_status===2'd2 && grant_cfg_paid===1'b1
        && known(^grant_cfg_status) && grant_cfg_status!=2'd0;
    wire grant_scope = lease_ok && grant_live===1'b1 && live_grant_epoch===epoch_q
        && live_grant_base===BASE && live_grant_end===END_EXCL;
    wire cmd_owned = known(^{cmd_epoch,cmd_prepare_id,cmd_desc,cmd_tag})
        && cmd_epoch===epoch_q && cmd_prepare_id===prepare_q && cmd_desc===desc_q
        && cmd_tag[6:0]!=read_class_q && cmd_tag[6:0]!=grant_class_q
        && excluded_q[cmd_tag[6:0]]===1'b0 && excluded_data_tag_classes[cmd_tag[6:0]]===1'b0;

    wire wnd_offer = wnd_rsp_valid===1'b1;
    wire wnd_owned = phase_q==WAIT_WND && !refused_q && wnd_offer && wnd_rsp_op===WRITE
        && wnd_rsp_tag===command_tag_q && known(^{wnd_rsp_status,wnd_rsp_error,wnd_rsp_corrected})
        && wnd_rsp_data==='0 && wnd_rsp_corrected===1'b0
        && ((wnd_rsp_status===WND_OK && wnd_rsp_error===1'b0) ||
            (wnd_rsp_status!=WND_OK && wnd_rsp_error===1'b1));
    wire bad_head = wnd_rsp_valid!==1'b0 && !wnd_owned;
    wire bad = independent_fault!==1'b0 || bad_head
        || (row_take!==1'b0 && !(row_ok || row_failed))
        || (grant_take!==1'b0 && !(grant_ok || grant_rejected))
        || ((phase_q==OFFER || phase_q==WAIT_WND) && !grant_scope)
        || ((phase_q==WAIT_GRANT || phase_q==ARMED) && !lease_ok)
        || (phase_q==ARMED && cmd_valid!==1'b0 && (cmd_valid!==1'b1 || !cmd_owned));

    assign cmd_ready = live && phase_q==ARMED && grant_scope && cmd_owned && !bad && !fault_q;
    wire arm = cmd_ready && cmd_valid===1'b1;
    assign req_valid = live && phase_q==OFFER && (offer_held_q || (grant_scope && !bad && !fault_q));
    assign req_op = req_valid ? WRITE : '0;
    assign req_beat = req_valid ? BEAT : '0;
    assign req_tag = req_valid ? command_tag_q : '0;
    assign req_data = req_valid ? bytes_q : '0;
    assign req_strobe = req_valid ? '1 : '0;
    wire send = req_valid && req_ready===1'b1;
    assign wnd_rsp_ready = live && wnd_owned;
    assign rsp_valid = live && phase_q==REPORT;
    assign rsp_epoch = rsp_valid ? epoch_q : '0;
    assign rsp_prepare_id = rsp_valid ? prepare_q : '0;
    assign rsp_desc = rsp_valid ? desc_q : '0;
    assign rsp_tag = rsp_valid ? command_tag_q : '0;
    assign rsp_destination = rsp_valid ? BASE : '0;
    assign rsp_status = rsp_valid ? status_q : OK;
    assign rsp_write_paid = rsp_valid && write_paid_q;
    assign rsp_write_status = rsp_write_paid ? write_status_q : WND_OK;
    assign protocol_fault = live && fault_q;

    always_ff @(posedge clk) begin
        if (reset===1'b1) begin
            phase_q<=WAIT_ROW;
            {epoch_q,prepare_q,desc_q,command_tag_q,read_class_q,grant_class_q,excluded_q,bytes_q,
             offer_held_q,refused_q,fault_q,write_paid_q,status_q,write_status_q}<='0;
        end else if (live) begin
            if (bad) fault_q<=1'b1;
            if (wnd_rsp_valid===1'b0) refused_q<=1'b0;
            else if (bad_head) refused_q<=1'b1;
            case (phase_q)
                WAIT_ROW: if (bad || fault_q || row_failed) phase_q<=PARK;
                    else if (row_ok) begin
                        {epoch_q,prepare_q,desc_q,read_class_q,bytes_q}
                            <={row_epoch,row_prepare_id,row_desc,row_tag[6:0],row_bytes};
                        phase_q<=WAIT_GRANT;
                    end
                WAIT_GRANT: if (bad || fault_q || grant_rejected) phase_q<=PARK;
                    else if (grant_ok) begin
                        grant_class_q<=grant_tag[6:0];
                        excluded_q<=excluded_data_tag_classes;
                        phase_q<=ARMED;
                    end
                ARMED: if (bad || fault_q) phase_q<=PARK;
                    else if (arm) begin command_tag_q<=cmd_tag; phase_q<=OFFER; end
                OFFER: if (send) begin offer_held_q<=1'b0; phase_q<=WAIT_WND; end
                    else if (req_valid) offer_held_q<=1'b1;
                    else if (bad || fault_q) begin status_q<=PROTOCOL; phase_q<=REPORT; end
                WAIT_WND: if (wnd_rsp_ready) begin
                    write_paid_q<=1'b1;
                    write_status_q<=wnd_rsp_status;
                    if (bad || fault_q || (wnd_rsp_status!=WND_OK && wnd_rsp_status!=WND_MEDIA_ERROR)) begin
                        status_q<=PROTOCOL;
                        fault_q<=1'b1;
                    end else if (wnd_rsp_status==WND_MEDIA_ERROR) status_q<=DEVICE_ERROR;
                    else status_q<=OK;
                    phase_q<=REPORT;
                end
                REPORT: if (rsp_ready===1'b1) phase_q<=SEALED;
                SEALED,PARK: ;
                default: begin phase_q<=PARK; fault_q<=1'b1; end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        req_valid |-> req_op==WRITE && req_beat==BEAT && req_strobe=='1);
    assert property (@(posedge clk) disable iff (reset)
        req_valid && !(req_ready===1'b1) |=> req_valid && $stable({req_op,req_beat,req_tag,req_data,req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !(rsp_ready===1'b1) |=> rsp_valid &&
         $stable({rsp_epoch,rsp_prepare_id,rsp_desc,rsp_tag,rsp_destination,rsp_status,rsp_write_paid,rsp_write_status}));
`endif
endmodule
