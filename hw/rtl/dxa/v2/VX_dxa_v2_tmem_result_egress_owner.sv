// SPDX-License-Identifier: Apache-2.0

// One export per coordinated reset from a genuinely retired P146 row-4
// writeback. The wrapper owns the fixed RW grant and shared guarded AXI port:
// the sole writer here, and the host reader only after paid export success.
// An AXI B and the private window payment are separate proofs, not a fence.
module VX_dxa_v2_tmem_result_egress_owner
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
(
    input  wire                          clk,
    input  wire                          reset,
    input  wire                          p146_protocol_fault,
    input  wire                          p146_result_access,
    input  wire                          window_installed,
    input  wire                          window_protocol_fault,

    // These are observations of actual existing public handshakes, not
    // permissions to drive either existing producer's READY.
    input  wire                          compute_fire,
    input  wire [7:0]                    compute_tag,
    input  wire                          p146_result_fire,
    input  wire [7:0]                    p146_result_tag,
    input  wire [1:0]                    p146_result_status,
    input  wire                          p146_result_tile_paid,
    input  wire [1:0]                    p146_result_tile_status,
    input  tcu_v2_fp_flags_t             p146_result_tile_flags,
    input  wire                          p146_result_tmem_paid,
    input  tmem_status_e                 p146_result_tmem_status,
    input  wire [7:0]                    p146_result_write_mask,

    input  wire                          export_cmd_valid,
    output wire                          export_cmd_ready,
    input  wire [7:0]                    export_cmd_result_tag,
    input  wire [7:0]                    export_cmd_tag,
    input  wire                          ld_terminal_allow,
    input  wire                          b_terminal_allow,

    output wire                          result_ld_valid,
    input  wire                          result_ld_ready,
    output wire [7:0]                    result_ld_tag,
    input  wire                          result_ld_rsp_valid,
    output wire                          result_ld_rsp_ready,
    input  wire [7:0]                    result_ld_rsp_tag,
    input  tmem_status_e                 result_ld_rsp_status,
    input  wire [7:0][63:0]              result_ld_rsp_data,
    input  wire [7:0]                    result_ld_rsp_lane_mask,
    input  wire                          result_ld_rsp_last,
    input  wire                          result_ld_rsp_ecc_ce,
    input  wire                          result_ld_rsp_ecc_ue,

    output wire                          s_awvalid,
    input  wire                          s_awready,
    output wire [47:0]                   s_awaddr,
    output wire [7:0]                    s_awid,
    output wire [7:0]                    s_awlen,
    output wire [2:0]                    s_awsize,
    output wire [1:0]                    s_awburst,
    output wire                          s_awlock,
    output wire                          s_wvalid,
    input  wire                          s_wready,
    output wire [511:0]                  s_wdata,
    output wire [63:0]                   s_wstrb,
    output wire                          s_wlast,
    input  wire                          s_bvalid,
    output wire                          s_bready,
    input  wire [7:0]                    s_bid,
    input  wire [1:0]                    s_bresp,

    // Existing VX_hbm3e_axi_guarded_window_drain pulse: payment of a
    // private window result into the stock AXI adapter, never a B handshake.
    input  wire                          window_result_valid,
    input  wire [1:0]                    window_result_op,
    input  wire [7:0]                    window_result_tag,
    input  wire [2:0]                    window_result_status,
    input  wire                          window_result_corrected,

    output wire                          export_rsp_valid,
    input  wire                          export_rsp_ready,
    output wire [7:0]                    export_rsp_tag,
    output wire [7:0]                    export_rsp_result_tag,
    output wire [1:0]                    export_rsp_status,
    output wire                          export_rsp_ld_paid,
    output wire tmem_status_e            export_rsp_ld_status,
    output wire                          export_rsp_ld_ecc_ce,
    output wire                          export_rsp_ld_ecc_ue,
    output wire                          export_rsp_write_paid,
    output wire [2:0]                    export_rsp_write_status,
    output wire                          export_rsp_b_paid,
    output wire [1:0]                    export_rsp_b_status,
    output wire                          busy,
    output wire                          parked,
    output wire                          protocol_fault
);
    localparam logic [1:0] EXPORT_OK = 2'd0, LD_FAIL = 2'd1,
        WRITE_FAIL = 2'd2, PROTOCOL_FAIL = 2'd3;
    localparam logic [1:0] AXI_OKAY = 2'b00, AXI_SLVERR = 2'b10;
    localparam logic [1:0] WINDOW_READ = 2'd0, WINDOW_WRITE = 2'd1;
    localparam logic [7:0] WINDOW_RD_TAG = 8'd0, WINDOW_WR_TAG = 8'd1;
    localparam logic [2:0] WINDOW_OK = 3'd0, WINDOW_MEDIA_ERROR = 3'd5;

    typedef enum logic [3:0] {
        IDLE, WAIT_RESULT, ARMED, OFFER_LD, WAIT_LD, OFFER_AW, OFFER_W,
        WAIT_B, HOLD, DONE, PARK
    } state_t;
    state_t state_q;
    logic [7:0] compute_tag_q, export_tag_q;
    logic [511:0] data_q;
    logic [1:0] status_q, b_status_q;
    tmem_status_e ld_status_q;
    logic [2:0] write_status_q;
    logic result_paid_q, ld_paid_q, ld_ecc_ce_q, ld_ecc_ue_q;
    logic aw_paid_q, w_paid_q, write_paid_q, write_corrected_q, b_paid_q;
    logic fault_q, ld_refused_q, b_refused_q, ld_held_q, aw_held_q;

    function automatic bit known_bit(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire source_open = p146_result_access === 1'b1;
    wire store_open = window_installed === 1'b1;
    wire export_active = state_q == OFFER_LD || state_q == WAIT_LD
                      || state_q == OFFER_AW || state_q == OFFER_W
                      || state_q == WAIT_B || state_q == HOLD;
    wire bad_scope = (p146_protocol_fault !== 1'b0) || (window_protocol_fault !== 1'b0)
                  || (export_active && (!source_open || !store_open));

    wire compute_candidate = live && state_q == IDLE && (compute_fire === 1'b1)
        && known_bit(^compute_tag) && !fault_q && !bad_scope;
    wire p146_result_take = live && state_q == WAIT_RESULT && (p146_result_fire === 1'b1)
        && (p146_result_tag === compute_tag_q) && known_bit(^p146_result_status);
    wire p146_result_good = (p146_result_status === 2'd0)
        && (p146_result_tile_paid === 1'b1) && (p146_result_tile_status === 2'd0)
        && known_bit(^p146_result_tile_flags)
        && (p146_result_tmem_paid === 1'b1) && (p146_result_tmem_status === TMEM_STATUS_OK)
        && (p146_result_write_mask === 8'hff);
    wire bad_compute = (compute_fire !== 1'b0) && !compute_candidate;
    wire bad_result = (p146_result_fire !== 1'b0)
        && (!p146_result_take || ((p146_result_status === 2'd0) && !p146_result_good));

    wire ld_head_owned = live && state_q == WAIT_LD && !ld_refused_q
        && (result_ld_rsp_tag === export_tag_q) && (result_ld_rsp_last === 1'b1)
        && known_bit(^{result_ld_rsp_status, result_ld_rsp_ecc_ce, result_ld_rsp_ecc_ue});
    wire ld_offer = result_ld_rsp_valid === 1'b1;
    assign result_ld_rsp_ready = ld_head_owned && ld_offer && (ld_terminal_allow === 1'b1);
    wire ld_pay = ld_offer && result_ld_rsp_ready;
    wire bad_ld_head = (result_ld_rsp_valid !== 1'b0) && (!ld_offer || !ld_head_owned);
    wire full_ld = (result_ld_rsp_lane_mask === 8'hff) && known_bit(^result_ld_rsp_data);
    wire ld_good = full_ld && (result_ld_rsp_status === TMEM_STATUS_OK)
        && (result_ld_rsp_ecc_ce === 1'b0) && (result_ld_rsp_ecc_ue === 1'b0);
    wire ld_ecc_failed = full_ld && (((result_ld_rsp_status === TMEM_STATUS_OK)
        && (result_ld_rsp_ecc_ce === 1'b1) && (result_ld_rsp_ecc_ue === 1'b0))
        || ((result_ld_rsp_status === TMEM_STATUS_ECC_UE) && (result_ld_rsp_ecc_ue === 1'b1)));
    wire ld_alloc_failed = (result_ld_rsp_status === TMEM_STATUS_NOT_ALLOCED)
        && (result_ld_rsp_lane_mask === 8'd0) && (result_ld_rsp_data === 512'd0)
        && (result_ld_rsp_ecc_ce === 1'b0) && (result_ld_rsp_ecc_ue === 1'b0);
    wire bad_ld_payload = ld_head_owned && ld_offer && !ld_good && !ld_ecc_failed && !ld_alloc_failed;

    // The bound stock adapter books AW before it can accept W. Once AW
    // pays, its one W beat is an older obligation even under a late fault.
    wire aw_take = s_awvalid && (s_awready === 1'b1);
    assign s_awaddr = 48'h340;
    assign s_awid = export_tag_q;
    assign s_awlen = 8'd0;
    assign s_awsize = 3'd6;
    assign s_awburst = 2'b01;
    assign s_awlock = 1'b0;
    assign s_wvalid = live && state_q == OFFER_W;
    assign s_wdata = data_q;
    assign s_wstrb = '1;
    assign s_wlast = 1'b1;
    wire w_take = s_wvalid && (s_wready === 1'b1);

    // WR_TAG=1 is fixed by VX_hbm3e_axi, independent of the captured AWID.
    // In the frozen adapter the window pulse creates the B offer only on
    // the following registered cycle. An exact B lacking that older proof
    // may drain the AXI debt but must never qualify success.
    wire window_offer = window_result_valid === 1'b1;
    wire window_take = live && state_q == WAIT_B && w_paid_q && !write_paid_q && window_offer
        && (window_result_op === WINDOW_WRITE) && (window_result_tag === WINDOW_WR_TAG)
        && known_bit(^{window_result_status, window_result_corrected});
    wire host_read_receipt = state_q == DONE && window_offer
        && (window_result_op === WINDOW_READ) && (window_result_tag === WINDOW_RD_TAG);
    wire bad_window_head = (window_result_valid !== 1'b0) && !window_take && !host_read_receipt;
    wire bad_window_payload = window_take && ((window_result_corrected !== 1'b0)
        || ((window_result_status != WINDOW_OK) && (window_result_status != WINDOW_MEDIA_ERROR)));

    wire b_offer = s_bvalid === 1'b1;
    wire b_head_owned = live && state_q == WAIT_B && aw_paid_q && w_paid_q && !b_refused_q
        && (s_bid === export_tag_q) && known_bit(^s_bresp);
    assign s_bready = b_head_owned && b_offer && (b_terminal_allow === 1'b1);
    wire b_take = b_offer && s_bready;
    wire bad_b_head = (s_bvalid !== 1'b0) && (!b_offer || !b_head_owned);
    wire b_good = write_paid_q && !write_corrected_q
        && (write_status_q == WINDOW_OK) && (s_bresp === AXI_OKAY);
    wire b_failed = write_paid_q && !write_corrected_q
        && (write_status_q == WINDOW_MEDIA_ERROR) && (s_bresp === AXI_SLVERR);
    wire bad_b_payload = b_head_owned && b_offer && !b_good && !b_failed;

    wire fault_now = live && (bad_scope || bad_compute || bad_result || bad_ld_head
        || bad_ld_payload || bad_window_head || bad_window_payload || bad_b_head || bad_b_payload);
    wire fault_active = fault_q || fault_now;
    assign protocol_fault = live && fault_active;
    wire compute_take = compute_candidate && !fault_active;
    wire p146_result_book = p146_result_take && p146_result_good && !fault_active;

    assign export_cmd_ready = live && state_q == ARMED && result_paid_q && !fault_active
        && source_open && store_open && (export_cmd_result_tag === compute_tag_q)
        && known_bit(^export_cmd_tag);
    wire export_take = (export_cmd_valid === 1'b1) && export_cmd_ready;

    assign result_ld_valid = live && state_q == OFFER_LD && (ld_held_q || !fault_active);
    assign result_ld_tag = export_tag_q;
    wire ld_take = result_ld_valid && (result_ld_ready === 1'b1);
    assign s_awvalid = live && state_q == OFFER_AW && (aw_held_q || !fault_active);

    assign export_rsp_valid = live && state_q == HOLD;
    assign export_rsp_tag = export_rsp_valid ? export_tag_q : '0;
    assign export_rsp_result_tag = export_rsp_valid ? compute_tag_q : '0;
    assign export_rsp_status = export_rsp_valid ? status_q : EXPORT_OK;
    assign export_rsp_ld_paid = export_rsp_valid && ld_paid_q;
    assign export_rsp_ld_status = export_rsp_ld_paid ? ld_status_q : TMEM_STATUS_OK;
    assign export_rsp_ld_ecc_ce = export_rsp_ld_paid && ld_ecc_ce_q;
    assign export_rsp_ld_ecc_ue = export_rsp_ld_paid && ld_ecc_ue_q;
    assign export_rsp_write_paid = export_rsp_valid && write_paid_q;
    assign export_rsp_write_status = export_rsp_write_paid ? write_status_q : WINDOW_OK;
    assign export_rsp_b_paid = export_rsp_valid && b_paid_q;
    assign export_rsp_b_status = export_rsp_b_paid ? b_status_q : AXI_OKAY;
    wire rsp_take = export_rsp_valid && (export_rsp_ready === 1'b1);
    assign busy = live && state_q != IDLE && state_q != DONE;
    assign parked = live && (fault_active || state_q == PARK
        || (export_rsp_valid && status_q != EXPORT_OK));

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            compute_tag_q <= '0;
            export_tag_q <= '0;
            data_q <= '0;
            status_q <= EXPORT_OK;
            ld_status_q <= TMEM_STATUS_OK;
            write_status_q <= WINDOW_OK;
            b_status_q <= AXI_OKAY;
            result_paid_q <= 1'b0;
            ld_paid_q <= 1'b0;
            ld_ecc_ce_q <= 1'b0;
            ld_ecc_ue_q <= 1'b0;
            aw_paid_q <= 1'b0;
            w_paid_q <= 1'b0;
            write_paid_q <= 1'b0;
            write_corrected_q <= 1'b0;
            b_paid_q <= 1'b0;
            fault_q <= 1'b0;
            ld_refused_q <= 1'b0;
            b_refused_q <= 1'b0;
            ld_held_q <= 1'b0;
            aw_held_q <= 1'b0;
        end else if (live) begin
            if (fault_now) fault_q <= 1'b1;
            if (bad_ld_head) ld_refused_q <= 1'b1;
            if (bad_b_head) b_refused_q <= 1'b1;
            ld_held_q <= result_ld_valid && !ld_take;
            aw_held_q <= s_awvalid && !aw_take;

            case (state_q)
                IDLE: if (fault_active) begin
                    state_q <= PARK;
                end else if (compute_take) begin
                    compute_tag_q <= compute_tag;
                    state_q <= WAIT_RESULT;
                end
                WAIT_RESULT: if (fault_active) begin
                    state_q <= PARK;
                end else if (p146_result_take) begin
                    if (p146_result_book) begin
                        result_paid_q <= 1'b1;
                        state_q <= ARMED;
                    end else begin
                        state_q <= PARK;
                    end
                end
                ARMED: if (fault_active) begin
                    state_q <= PARK;
                end else if (export_take) begin
                    export_tag_q <= export_cmd_tag;
                    state_q <= OFFER_LD;
                end
                OFFER_LD: if (ld_take) begin
                    state_q <= WAIT_LD;
                end else if (!result_ld_valid) begin
                    status_q <= PROTOCOL_FAIL;
                    state_q <= HOLD;
                end
                WAIT_LD: if (ld_pay) begin
                    ld_paid_q <= 1'b1;
                    ld_status_q <= result_ld_rsp_status;
                    ld_ecc_ce_q <= result_ld_rsp_ecc_ce;
                    ld_ecc_ue_q <= result_ld_rsp_ecc_ue;
                    if (fault_active || !ld_good) begin
                        status_q <= fault_active ? PROTOCOL_FAIL : LD_FAIL;
                        state_q <= HOLD;
                    end else begin
                        data_q <= result_ld_rsp_data;
                        state_q <= OFFER_AW;
                    end
                end
                OFFER_AW: if (aw_take) begin
                    aw_paid_q <= 1'b1;
                    state_q <= OFFER_W;
                end else if (!s_awvalid) begin
                    status_q <= PROTOCOL_FAIL;
                    state_q <= HOLD;
                end
                OFFER_W: if (w_take) begin
                    w_paid_q <= 1'b1;
                    state_q <= WAIT_B;
                end
                WAIT_B: begin
                    if (window_take) begin
                        write_paid_q <= 1'b1;
                        write_status_q <= window_result_status;
                        write_corrected_q <= window_result_corrected;
                    end
                    if (b_take) begin
                        b_paid_q <= 1'b1;
                        b_status_q <= s_bresp;
                        status_q <= fault_active ? PROTOCOL_FAIL : (b_failed ? WRITE_FAIL : EXPORT_OK);
                        state_q <= HOLD;
                    end
                end
                HOLD: if (rsp_take)
                    state_q <= parked ? PARK : DONE;
                DONE: begin end
                PARK: begin end
                default: begin
                    fault_q <= 1'b1;
                    state_q <= PARK;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        export_take |-> result_paid_q && source_open && store_open);
    assert property (@(posedge clk) disable iff (reset)
        aw_take |-> ld_paid_q && ld_status_q == TMEM_STATUS_OK && !ld_ecc_ce_q && !ld_ecc_ue_q);
    assert property (@(posedge clk) disable iff (reset) s_wvalid |-> aw_paid_q && !w_paid_q);
    assert property (@(posedge clk) disable iff (reset) (window_take || b_take) |-> w_paid_q);
    assert property (@(posedge clk) disable iff (reset)
        export_rsp_valid && export_rsp_status == EXPORT_OK |-> export_rsp_ld_paid
        && export_rsp_write_paid && export_rsp_write_status == WINDOW_OK
        && export_rsp_b_paid && export_rsp_b_status == AXI_OKAY);
    assert property (@(posedge clk) disable iff (reset)
        result_ld_valid && !ld_take |=> result_ld_valid && $stable(result_ld_tag));
    assert property (@(posedge clk) disable iff (reset)
        s_awvalid && !aw_take |=> s_awvalid && $stable({s_awaddr, s_awid, s_awlen, s_awsize, s_awburst, s_awlock}));
    assert property (@(posedge clk) disable iff (reset)
        s_wvalid && !w_take |=> s_wvalid && $stable({s_wdata, s_wstrb, s_wlast}));
    assert property (@(posedge clk) disable iff (reset)
        export_rsp_valid && !rsp_take |=> export_rsp_valid
        && $stable({export_rsp_tag, export_rsp_result_tag, export_rsp_status,
            export_rsp_ld_paid, export_rsp_ld_status, export_rsp_ld_ecc_ce, export_rsp_ld_ecc_ue,
            export_rsp_write_paid, export_rsp_write_status, export_rsp_b_paid, export_rsp_b_status}));
`endif
endmodule
