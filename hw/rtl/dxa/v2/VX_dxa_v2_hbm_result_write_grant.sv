// SPDX-License-Identifier: Apache-2.0

// Own one explicit write-only stock grant for an optional row4 result.
// Source bounds are captured on the actual original accepted import;
// configuration is not a data WRITE and cannot pay an export command.
module VX_dxa_v2_hbm_result_write_grant #(
    parameter integer ADDR_BITS = 25,
    localparam integer WINDOW_BITS = ADDR_BITS + 7
) (
    input wire clk,
    input wire reset,
    input wire source_launch,
    input wire [31:0] source_launch_epoch,
    input wire [63:0] source_window_base,
    input wire [63:0] source_window_end,
    input wire write_retired,
    input wire [31:0] write_retired_epoch,
    input wire independent_fault,

    input wire auth_valid,
    output wire auth_ready,
    input wire [31:0] auth_epoch,
    input wire [7:0] auth_tag,
    input wire [63:0] auth_base,
    input wire [63:0] auth_end,
    input wire cfg_terminal_allow,

    output wire cfg_valid,
    input wire cfg_ready,
    output wire cfg_enable,
    output wire cfg_allow_read,
    output wire cfg_allow_write,
    output wire [WINDOW_BITS-1:0] cfg_window_base,
    output wire [WINDOW_BITS-1:0] cfg_window_end,
    output wire [7:0] cfg_tag,
    input wire cfg_rsp_valid,
    output wire cfg_rsp_ready,
    input wire [7:0] cfg_rsp_tag,
    input wire [1:0] cfg_rsp_status,

    output wire auth_rsp_valid,
    input wire auth_rsp_ready,
    output wire [31:0] auth_rsp_epoch,
    output wire [7:0] auth_rsp_tag,
    output wire [1:0] auth_rsp_status,
    output wire auth_rsp_cfg_paid,
    output wire [1:0] auth_rsp_cfg_status,

    output wire dest_grant_live,
    output wire [31:0] dest_grant_epoch,
    output wire [63:0] dest_grant_base,
    output wire [63:0] dest_grant_end,
    output wire source_booked,
    output wire [31:0] booked_source_epoch,
    output wire [63:0] booked_source_base,
    output wire [63:0] booked_source_end,
    output wire grant_protocol_fault
);
    localparam [1:0] OK = 2'd0, BAD_AUTH = 2'd1, STOCK_REJECTED = 2'd2, PROTOCOL = 2'd3;
    localparam [1:0] INSTALLED = 2'd0;
    localparam [64:0] APERTURE_END = 65'd1 << (ADDR_BITS + 6);
    if (ADDR_BITS < 1 || ADDR_BITS > 25) begin : g_bad_aperture
        initial $fatal(1,"unsupported stock guarded window width");
    end

    typedef enum logic [2:0] {IDLE,OFFER_CFG,WAIT_CFG,HOLD,DONE,PARK} state_t;
    state_t state_q;
    logic source_booked_q, installed_q, fault_q, cfg_refused_q, cfg_held_q, cfg_paid_q;
    logic [31:0] epoch_q;
    logic [63:0] source_base_q, source_end_q, auth_base_q, auth_end_q;
    logic [7:0] auth_tag_q;
    logic [1:0] auth_status_q, cfg_status_q;

    function automatic bit known(input logic v);
        return v === 1'b0 || v === 1'b1;
    endfunction

    wire live = reset === 1'b0;
    wire source_shape = known(^{source_launch_epoch, source_window_base, source_window_end}) &&
        source_launch_epoch != '0 && source_window_base[5:0] == '0 && source_window_end[5:0] == '0 &&
        ({1'b0,source_window_base} < {1'b0,source_window_end}) &&
        ({1'b0,source_window_end} <= APERTURE_END);
    wire bad_launch = (source_launch !== 1'b0) &&
        ((source_launch !== 1'b1) || source_booked_q || !source_shape);
    wire retired_qualified = (write_retired === 1'b1) && source_booked_q &&
        (write_retired_epoch === epoch_q);
    wire auth_geometry = auth_base[5:0] == '0 && auth_end[5:0] == '0 &&
        ({1'b0,auth_base} + 65'd64 == {1'b0,auth_end}) &&
        ({1'b0,auth_end} <= APERTURE_END) &&
        (({1'b0,auth_end} <= {1'b0,source_base_q}) || ({1'b0,source_end_q} <= {1'b0,auth_base}));

    wire cfg_owned = state_q == WAIT_CFG && !cfg_refused_q &&
        (cfg_rsp_tag === auth_tag_q) && known(^cfg_rsp_status);
    wire bad_cfg = (cfg_rsp_valid !== 1'b0) && ((cfg_rsp_valid !== 1'b1) || !cfg_owned);
    wire fault_now = (independent_fault !== 1'b0) || bad_launch || bad_cfg;
    wire fault = fault_q || fault_now;
    wire auth_fields_ok = known(^{auth_epoch,auth_tag,auth_base,auth_end}) && (auth_epoch === epoch_q);
    assign auth_ready = live && state_q == IDLE && retired_qualified && auth_fields_ok && !fault;
    wire auth_pay = (auth_valid === 1'b1) && auth_ready;

    assign cfg_valid = live && state_q == OFFER_CFG && (cfg_held_q || !fault);
    assign cfg_enable = cfg_valid;
    assign cfg_allow_write = cfg_valid;
    assign cfg_allow_read = 1'b0;
    assign cfg_window_base = cfg_valid ? auth_base_q[WINDOW_BITS-1:0] : '0;
    assign cfg_window_end = cfg_valid ? auth_end_q[WINDOW_BITS-1:0] : '0;
    assign cfg_tag = cfg_valid ? auth_tag_q : '0;
    wire cfg_request = cfg_valid && (cfg_ready === 1'b1);
    assign cfg_rsp_ready = live && (cfg_rsp_valid === 1'b1) && cfg_owned && (cfg_terminal_allow === 1'b1);
    wire cfg_pay = cfg_rsp_ready && cfg_rsp_valid;

    assign auth_rsp_valid = live && state_q == HOLD;
    assign auth_rsp_epoch = auth_rsp_valid ? epoch_q : '0;
    assign auth_rsp_tag = auth_rsp_valid ? auth_tag_q : '0;
    assign auth_rsp_status = auth_rsp_valid ? auth_status_q : '0;
    assign auth_rsp_cfg_paid = auth_rsp_valid && cfg_paid_q;
    assign auth_rsp_cfg_status = auth_rsp_cfg_paid ? cfg_status_q : '0;
    wire auth_rsp_pay = auth_rsp_valid && (auth_rsp_ready === 1'b1);

    assign dest_grant_live = live && installed_q && !fault && retired_qualified;
    assign dest_grant_epoch = dest_grant_live ? epoch_q : '0;
    assign dest_grant_base = dest_grant_live ? auth_base_q : '0;
    assign dest_grant_end = dest_grant_live ? auth_end_q : '0;
    assign source_booked = live && source_booked_q;
    assign booked_source_epoch = source_booked ? epoch_q : '0;
    assign booked_source_base = source_booked ? source_base_q : '0;
    assign booked_source_end = source_booked ? source_end_q : '0;
    // The binding can use the registered diagnosis without feeding live
    // independent inputs through its own selection and transport outputs.
    assign grant_protocol_fault = live && fault_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            source_booked_q <= 1'b0;
            installed_q <= 1'b0;
            fault_q <= 1'b0;
            cfg_refused_q <= 1'b0;
            cfg_held_q <= 1'b0;
            cfg_paid_q <= 1'b0;
            epoch_q <= '0;
            source_base_q <= '0;
            source_end_q <= '0;
            auth_base_q <= '0;
            auth_end_q <= '0;
            auth_tag_q <= '0;
            auth_status_q <= OK;
            cfg_status_q <= '0;
        end else if (live) begin
            if (fault_now) fault_q <= 1'b1;
            if (bad_cfg) cfg_refused_q <= 1'b1;
            cfg_held_q <= cfg_valid && !cfg_request;
            if ((source_launch === 1'b1) && !bad_launch && !fault) begin
                source_booked_q <= 1'b1;
                epoch_q <= source_launch_epoch;
                source_base_q <= source_window_base;
                source_end_q <= source_window_end;
            end
            case (state_q)
                IDLE: if (auth_pay) begin
                    auth_base_q <= auth_base;
                    auth_end_q <= auth_end;
                    auth_tag_q <= auth_tag;
                    auth_status_q <= auth_geometry ? OK : BAD_AUTH;
                    state_q <= auth_geometry ? OFFER_CFG : HOLD;
                end else if (fault) begin
                    state_q <= PARK;
                end
                OFFER_CFG: if (cfg_request) begin
                    state_q <= WAIT_CFG;
                end else if (fault && !cfg_held_q) begin
                    auth_status_q <= PROTOCOL;
                    state_q <= HOLD;
                end
                WAIT_CFG: if (cfg_pay) begin
                    cfg_paid_q <= 1'b1;
                    cfg_status_q <= cfg_rsp_status;
                    auth_status_q <= fault ? PROTOCOL : ((cfg_rsp_status == INSTALLED) ? OK : STOCK_REJECTED);
                    state_q <= HOLD;
                end
                HOLD: if (auth_rsp_pay) begin
                    if (auth_status_q == OK && cfg_paid_q && !fault && retired_qualified) begin
                        installed_q <= 1'b1;
                        state_q <= DONE;
                    end else begin
                        state_q <= PARK;
                    end
                end
                DONE, PARK: ;
                default: begin
                    fault_q <= 1'b1;
                    state_q <= PARK;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        cfg_valid |-> source_booked && cfg_enable && cfg_allow_write && !cfg_allow_read);
    assert property (@(posedge clk) disable iff (reset)
        cfg_valid && !cfg_ready |=> cfg_valid && $stable({cfg_window_base,cfg_window_end,cfg_tag}));
    assert property (@(posedge clk) disable iff (reset)
        auth_rsp_valid && !auth_rsp_ready |=> auth_rsp_valid &&
        $stable({auth_rsp_epoch,auth_rsp_tag,auth_rsp_status,auth_rsp_cfg_paid,auth_rsp_cfg_status}));
    assert property (@(posedge clk) disable iff (reset)
        dest_grant_live |-> installed_q && cfg_paid_q && cfg_status_q == INSTALLED &&
        (dest_grant_end - dest_grant_base == 64'd64) &&
        ((dest_grant_end <= booked_source_base) || (booked_source_end <= dest_grant_base)));
`endif
endmodule
