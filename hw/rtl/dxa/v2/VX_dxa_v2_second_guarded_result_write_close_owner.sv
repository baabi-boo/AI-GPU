// SPDX-License-Identifier: Apache-2.0

// Retire only the second W-only stock guarded window. The original CFG
// owner remains transparent until an exact close command is jointly booked
// after the successful, paid P242 read-only verification AND its own revoke.
// This block cannot read/write a beat, emit a host packet, or close a lease.
module VX_dxa_v2_second_guarded_result_write_close_owner (
    input wire clk, reset, independent_fault,
    input wire write_route_owned, write_path_quiet,
    input wire lease_live,
    input wire [31:0] lease_epoch, lease_prepare_id,
    input wire [127:0] retired_tag_classes,

    // Existing P240 CFG master. Forward exactly, including response
    // backpressure, until its actual native W-only config is fully paid.
    input wire install_valid,
    output wire install_ready,
    input wire install_enable, install_allow_read, install_allow_write,
    input wire [31:0] install_base, install_end,
    input wire [7:0] install_tag,
    output wire install_rsp_valid,
    input wire install_rsp_ready,
    output wire [7:0] install_rsp_tag,
    output wire [1:0] install_rsp_status,

    // Consumed public P240 authorization, P241 WRITE, and P242 verify
    // receipts. These are observations of existing VALID/READY payments.
    input wire grant_take,
    input wire [31:0] grant_epoch, grant_prepare_id,
    input wire [7:0] grant_desc, grant_tag,
    input wire [1:0] grant_status, grant_cfg_status,
    input wire grant_cfg_paid,
    // Unmasked P240 scope. Do not derive this input from our policy fence.
    input wire grant_live,
    input wire [31:0] live_grant_epoch,
    input wire [63:0] live_grant_base, live_grant_end,

    input wire write_take,
    input wire [31:0] write_epoch, write_prepare_id,
    input wire [7:0] write_desc, write_tag,
    input wire [63:0] write_destination,
    input wire [1:0] write_status,
    input wire write_paid,
    input wire [2:0] write_window_status,

    input wire verify_take,
    input wire [31:0] verify_epoch, verify_prepare_id,
    input wire [7:0] verify_desc, verify_write_tag, verify_read_tag,
    input wire [63:0] verify_destination,
    input wire [1:0] verify_status,
    input wire verify_install_paid, verify_read_paid, verify_revoke_paid,
    input wire [2:0] verify_read_status,
    input wire verify_read_corrected,
    input wire [6:0] verify_bytes,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_epoch, cmd_prepare_id,
    input wire [7:0] cmd_desc, cmd_install_tag, cmd_write_tag, cmd_read_tag,

    // This must be the SAME physical stock adapter's CFG interface used
    // for the installation above. No independently addressed revoke.
    output wire cfg_valid,
    input wire cfg_ready,
    output wire cfg_enable, cfg_allow_read, cfg_allow_write,
    output wire [31:0] cfg_base, cfg_end,
    output wire [7:0] cfg_tag,
    input wire cfg_rsp_valid,
    output wire cfg_rsp_ready,
    input wire [7:0] cfg_rsp_tag,
    input wire [1:0] cfg_rsp_status,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [31:0] rsp_epoch, rsp_prepare_id,
    output wire [7:0] rsp_desc, rsp_install_tag, rsp_write_tag, rsp_read_tag, rsp_close_tag,
    output wire [63:0] rsp_base, rsp_end,
    output wire [1:0] rsp_status, rsp_cfg_status,
    output wire rsp_cfg_paid,

    // A policy fence can precede or outlive a failed physical operation.
    // Only the known matching paid REVOKED edge proves stock window close.
    output wire write_policy_fenced, actual_revoke_paid, close_complete,
    output wire protocol_fault
);
    localparam logic [63:0] BASE=64'h340, END_EXCL=64'h380;
    localparam logic [1:0] OK=2'd0, PROTOCOL=2'd2, INSTALLED=2'd0, REVOKED=2'd1;
    localparam logic [2:0] WINDOW_OK=3'd0, WINDOW_MEDIA_ERROR=3'd5;
    localparam logic [7:0] WRITE_CLOSE_XOR=8'h3d;
    localparam logic [6:0] READ_INSTALL_XOR=7'h40, READ_CLOSE_XOR=7'h20;
    typedef enum logic [3:0] {WAIT_INSTALL, WAIT_CONFIG, WAIT_GRANT, WAIT_WRITE, WAIT_VERIFY,
        ARMED, OFFER_REVOKE, WAIT_REVOKE, REPORT, SEALED, PARK} phase_t;
    phase_t phase_q;

    logic [31:0] epoch_q, prepare_q;
    logic [7:0] desc_q, install_q, write_q, read_q, close_q;
    logic [127:0] retired_q;
    logic [1:0] status_q;
    logic quiet_q, owned_q, held_q, refused_q, paid_q, fault_q;

    function automatic bit known(input logic bit_parity);
        return bit_parity===1'b0 || bit_parity===1'b1;
    endfunction

    wire live = reset===1'b0;
    wire own = owned_q===1'b1;
    wire old_req_take = !own && install_valid===1'b1 && cfg_ready===1'b1;
    wire old_rsp_take = !own && cfg_rsp_valid===1'b1 && install_rsp_ready===1'b1;
    wire lease_shape = lease_live===1'b1 && known(^{lease_epoch,lease_prepare_id})
        && lease_epoch!=0 && lease_prepare_id!=0;
    wire lease_exact=lease_shape && lease_epoch===epoch_q && lease_prepare_id===prepare_q;
    wire route_quiet=write_route_owned===1'b1 && write_path_quiet===1'b1;
    wire quiet_now=route_quiet && install_valid===1'b0 && cfg_rsp_valid===1'b0;
    wire live_grant_exact=lease_exact && grant_live===1'b1 && live_grant_epoch===epoch_q
        && live_grant_base===BASE && live_grant_end===END_EXCL;

    wire install_exact = phase_q==WAIT_INSTALL && old_req_take && lease_shape && route_quiet
        && {install_enable,install_allow_read,install_allow_write}===3'b101
        && install_base===BASE[31:0] && install_end===END_EXCL[31:0] && known(^install_tag);
    wire installed_exact = phase_q==WAIT_CONFIG && old_rsp_take && lease_exact && route_quiet
        && cfg_rsp_tag===install_q && cfg_rsp_status===INSTALLED;
    wire grant_exact = phase_q==WAIT_GRANT && grant_take===1'b1 && lease_exact && route_quiet
        && known(^grant_desc) && grant_epoch===epoch_q && grant_prepare_id===prepare_q
        && grant_tag===install_q && grant_status===OK && grant_cfg_paid===1'b1 && grant_cfg_status===INSTALLED;

    wire write_owned = phase_q==WAIT_WRITE && write_take===1'b1 && live_grant_exact
        && write_epoch===epoch_q && write_prepare_id===prepare_q && write_desc===desc_q
        && write_destination===BASE && known(^{write_tag,write_status,write_window_status,write_paid})
        && write_tag[6:0]!=install_q[6:0] && write_tag[6:0]!=close_q[6:0];
    wire write_ok = write_owned && write_status===OK && write_paid===1'b1 && write_window_status===WINDOW_OK;
    wire write_failed = write_owned && write_status===2'd1 && write_paid===1'b1
        && write_window_status===WINDOW_MEDIA_ERROR;
    wire write_protocol = write_owned && write_status===PROTOCOL &&
        (write_paid===1'b1 || write_window_status===WINDOW_OK);

    wire [6:0] verify_install_class=verify_read_tag[6:0]^READ_INSTALL_XOR;
    wire [6:0] verify_close_class=verify_read_tag[6:0]^READ_CLOSE_XOR;
    wire [127:0] verify_classes = (128'b1 << verify_read_tag[6:0]) |
        (128'b1 << verify_install_class) | (128'b1 << verify_close_class);
    wire [127:0] write_classes = (128'b1 << install_q[6:0]) | (128'b1 << write_q[6:0]);
    wire verify_owned = phase_q==WAIT_VERIFY && verify_take===1'b1 && live_grant_exact
        && verify_epoch===epoch_q && verify_prepare_id===prepare_q && verify_desc===desc_q
        && verify_destination===BASE && verify_write_tag===write_q
        && known(^{verify_read_tag,verify_status,verify_install_paid,verify_read_paid,
                   verify_revoke_paid,verify_read_status,verify_read_corrected,verify_bytes})
        && (verify_classes & write_classes)==='0 && verify_classes[close_q[6:0]]===1'b0;
    wire verify_ok = verify_owned && verify_status===OK && verify_install_paid===1'b1
        && verify_read_paid===1'b1 && verify_revoke_paid===1'b1
        && verify_read_status===WINDOW_OK && verify_read_corrected===1'b0 && verify_bytes===7'd64
        && known(^retired_tag_classes) && retired_tag_classes[close_q[6:0]]===1'b0;
    // A genuine failed or diagnostic P242 report is not a successful
    // authority, even if it happened to pay its separate R-only revoke.
    wire verify_failed = verify_owned && verify_status!=OK && verify_bytes==='0;

    wire close_class_fresh = retired_q[close_q[6:0]]===1'b0
        && retired_tag_classes[close_q[6:0]]===1'b0;
    wire cmd_exact = known(^{cmd_epoch,cmd_prepare_id,cmd_desc,cmd_install_tag,cmd_write_tag,cmd_read_tag})
        && cmd_epoch===epoch_q && cmd_prepare_id===prepare_q && cmd_desc===desc_q
        && cmd_install_tag===install_q && cmd_write_tag===write_q && cmd_read_tag===read_q && close_class_fresh;

    wire revoke_exact = own && phase_q==WAIT_REVOKE && !refused_q
        && cfg_rsp_valid===1'b1 && cfg_rsp_status===REVOKED && cfg_rsp_tag===close_q;
    wire bad_head = own && cfg_rsp_valid!==1'b0 && !revoke_exact;
    wire after_install = phase_q!=WAIT_INSTALL && phase_q!=REPORT && phase_q!=SEALED && phase_q!=PARK;
    wire settled_grant = phase_q==WAIT_WRITE || phase_q==WAIT_VERIFY || phase_q==ARMED ||
        phase_q==OFFER_REVOKE || phase_q==WAIT_REVOKE;
    wire revoke_phase = phase_q==OFFER_REVOKE || phase_q==WAIT_REVOKE;
    wire bad = independent_fault!==1'b0 || bad_head
        || (old_req_take && !install_exact) || (old_rsp_take && !installed_exact)
        || (grant_take!==1'b0 && !grant_exact)
        || (write_take!==1'b0 && !(write_ok || write_failed || write_protocol))
        || (verify_take!==1'b0 && !(verify_ok || verify_failed))
        || (after_install && (!lease_exact || write_route_owned!==1'b1))
        || (settled_grant && !live_grant_exact)
        || (revoke_phase && (!route_quiet || !close_class_fresh || install_valid!==1'b0))
        || (phase_q==ARMED && cmd_valid!==1'b0 && (cmd_valid!==1'b1 || !cmd_exact));

    assign cmd_ready = live && phase_q==ARMED && quiet_q && quiet_now && cfg_ready===1'b1
        && !bad && !fault_q && cmd_exact;
    wire take = cmd_ready && cmd_valid===1'b1;
    // The close cannot withdraw a lower VALID once exposed. A behind-
    // the-fence legacy request cannot be forwarded or open a new window.
    // An unrelated fault alone never re-enables a window or cancels safe
    // monotonic permission removal on the same captured quiet adapter.
    wire revoke_valid = live && phase_q==OFFER_REVOKE &&
        (held_q || (quiet_now && !bad_head && !refused_q && close_class_fresh));
    wire revoke_take = revoke_valid && cfg_ready===1'b1;
    assign cfg_valid = own ? revoke_valid : install_valid;
    assign cfg_enable = own ? 1'b0 : install_enable;
    assign cfg_allow_read = own ? 1'b0 : install_allow_read;
    assign cfg_allow_write = own ? 1'b0 : install_allow_write;
    assign cfg_base = own ? 32'b0 : install_base;
    assign cfg_end = own ? 32'b0 : install_end;
    assign cfg_tag = own ? (revoke_valid ? close_q : 8'b0) : install_tag;
    assign cfg_rsp_ready = own ? (live && revoke_exact) : install_rsp_ready;
    assign {install_ready,install_rsp_valid,install_rsp_status,install_rsp_tag} =
        own ? '0 : {cfg_ready,cfg_rsp_valid,cfg_rsp_status,cfg_rsp_tag};

    assign write_policy_fenced = live && own;
    assign actual_revoke_paid = live && revoke_exact;
    assign close_complete = live && paid_q;
    assign protocol_fault = live && fault_q;
    assign rsp_valid = live && phase_q==REPORT;
    assign rsp_epoch = rsp_valid ? epoch_q : '0;
    assign rsp_prepare_id = rsp_valid ? prepare_q : '0;
    assign rsp_desc = rsp_valid ? desc_q : '0;
    assign rsp_install_tag = rsp_valid ? install_q : '0;
    assign rsp_write_tag = rsp_valid ? write_q : '0;
    assign rsp_read_tag = rsp_valid ? read_q : '0;
    assign rsp_close_tag = rsp_valid ? close_q : '0;
    assign rsp_base = rsp_valid ? BASE : '0;
    assign rsp_end = rsp_valid ? END_EXCL : '0;
    assign rsp_status = rsp_valid ? status_q : OK;
    assign rsp_cfg_paid = rsp_valid && paid_q;
    assign rsp_cfg_status = rsp_cfg_paid ? REVOKED : '0;

    always_ff @(posedge clk) begin
        if (reset===1'b1) begin
            phase_q<=WAIT_INSTALL;
            {epoch_q,prepare_q,desc_q,install_q,write_q,read_q,close_q,retired_q,status_q,
                quiet_q,owned_q,held_q,refused_q,paid_q,fault_q}<='0;
        end else if (live) begin
            quiet_q<=phase_q==ARMED && quiet_now && cfg_ready===1'b1;
            if (bad) fault_q<=1'b1;
            if (cfg_rsp_valid===1'b0) refused_q<=1'b0;
            else if (bad_head) refused_q<=1'b1;
            if (phase_q==OFFER_REVOKE) held_q<=revoke_valid && !revoke_take;
            case (phase_q)
                WAIT_INSTALL: if (bad || fault_q) phase_q<=PARK;
                    else if (install_exact) begin
                        {epoch_q,prepare_q,install_q}<={lease_epoch,lease_prepare_id,install_tag};
                        phase_q<=WAIT_CONFIG;
                    end
                WAIT_CONFIG: if (bad || fault_q) phase_q<=PARK;
                    else if (installed_exact) begin
                        // The next tag is derived from the actual paid stock
                        // CONFIG receipt, not chosen by the caller or verifier.
                        close_q<=cfg_rsp_tag ^ WRITE_CLOSE_XOR;
                        phase_q<=WAIT_GRANT;
                    end
                WAIT_GRANT: if (bad || fault_q) phase_q<=PARK;
                    else if (grant_exact) begin desc_q<=grant_desc; phase_q<=WAIT_WRITE; end
                WAIT_WRITE: if (bad || fault_q || write_failed || write_protocol) phase_q<=PARK;
                    else if (write_ok) begin write_q<=write_tag; phase_q<=WAIT_VERIFY; end
                WAIT_VERIFY: if (bad || fault_q || verify_failed) phase_q<=PARK;
                    else if (verify_ok) begin
                        read_q<=verify_read_tag;
                        retired_q<=retired_tag_classes | verify_classes | write_classes;
                        phase_q<=ARMED;
                    end
                ARMED: if (bad || fault_q) phase_q<=PARK;
                    else if (take) begin owned_q<=1'b1; phase_q<=OFFER_REVOKE; end
                OFFER_REVOKE: if (revoke_take) phase_q<=WAIT_REVOKE;
                    else if (!revoke_valid) begin
                        // No lower valid/ready ever occurred on this path.
                        status_q<=PROTOCOL;
                        fault_q<=1'b1;
                        phase_q<=REPORT;
                    end
                WAIT_REVOKE: if (actual_revoke_paid) begin
                    paid_q<=1'b1;
                    status_q<=bad || fault_q ? PROTOCOL : OK;
                    phase_q<=REPORT;
                end
                REPORT: if (rsp_ready===1'b1) phase_q<=SEALED;
                SEALED,PARK: ;
                default: begin phase_q<=PARK; fault_q<=1'b1; end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        write_policy_fenced && cfg_valid |-> !cfg_enable && !cfg_allow_read && !cfg_allow_write &&
        cfg_base=='0 && cfg_end=='0 && cfg_tag==(install_q ^ WRITE_CLOSE_XOR));
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        write_policy_fenced && cfg_valid && cfg_ready!==1'b1 |=> cfg_valid &&
        $stable({cfg_enable,cfg_allow_read,cfg_allow_write,cfg_base,cfg_end,cfg_tag}));
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        close_complete && !$past(close_complete) |-> $past(actual_revoke_paid));
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        write_policy_fenced |=> write_policy_fenced);
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        close_complete |=> close_complete);
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        !own |-> {cfg_valid,cfg_enable,cfg_allow_read,cfg_allow_write,cfg_base,cfg_end,cfg_tag,cfg_rsp_ready}
        === {install_valid,install_enable,install_allow_read,install_allow_write,install_base,install_end,
             install_tag,install_rsp_ready} &&
        {install_ready,install_rsp_valid,install_rsp_status,install_rsp_tag}
        === {cfg_ready,cfg_rsp_valid,cfg_rsp_status,cfg_rsp_tag});
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        rsp_valid && rsp_status==OK |-> rsp_cfg_paid && close_complete && rsp_cfg_status==REVOKED);
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        rsp_valid && rsp_ready!==1'b1 |=> rsp_valid &&
        $stable({rsp_epoch,rsp_prepare_id,rsp_desc,rsp_install_tag,rsp_write_tag,rsp_read_tag,rsp_close_tag,
            rsp_base,rsp_end,rsp_status,rsp_cfg_status,rsp_cfg_paid}));
`endif
endmodule
