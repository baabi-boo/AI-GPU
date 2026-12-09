// SPDX-License-Identifier: Apache-2.0

// One command per coordinated reset against a published, exclusive P144
// allocation. Operands come only from an accepted stock TMEM load result.
// The dedicated load and array routes must return registered terminals; neither
// a same-edge nor a foreign head can establish a debt or change its owner.
module VX_dxa_v2_tmem_i8_tile_consumer
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
(
    input  wire                                  clk,
    input  wire                                  reset,
    input  wire                                  published,
    input  wire                                  import_protocol_fault,

    input  wire                                  cmd_valid,
    output wire                                  cmd_ready,
    input  wire [TCU_V2_DESC_ID_W-1:0]             cmd_desc_id,

    output wire                                  rsp_valid,
    input  wire                                  rsp_ready,
    output wire [TCU_V2_DESC_ID_W-1:0]             rsp_desc_id,
    output wire [1:0]                            rsp_status,
    output wire [3:0][3:0][31:0]                 rsp_d_tile,
    output wire tcu_v2_fp_flags_t                 rsp_flags,
    output wire                                  rsp_ld_paid,
    output wire tmem_status_e                     rsp_ld_status,
    output wire                                  rsp_ld_ecc_ce,
    output wire                                  rsp_ld_ecc_ue,
    output wire                                  busy,
    output wire                                  parked,
    output wire                                  protocol_fault,

    // Independent capacity permits. An exact matching offer can stay held
    // without being paid. Tie both high unless the caller needs backpressure.
    input  wire                                  ld_terminal_allow,
    input  wire                                  array_terminal_allow,

    output wire                                  ld_valid,
    input  wire                                  ld_ready,
    output wire [TMEM_TAG_W-1:0]                  ld_tag,
    output wire [TMEM_ROW_W-1:0]                  ld_row,
    output wire [TMEM_COL_W-1:0]                  ld_col,
    input  wire                                  ld_rsp_valid,
    output wire                                  ld_rsp_ready,
    input  wire [TMEM_TAG_W-1:0]                  ld_rsp_tag,
    input  tmem_status_e                         ld_rsp_status,
    input  wire [7:0][63:0]                      ld_rsp_data,
    input  wire [7:0]                            ld_rsp_lane_mask,
    input  wire                                  ld_rsp_last,
    input  wire                                  ld_rsp_ecc_ce,
    input  wire                                  ld_rsp_ecc_ue,

    output wire                                  uop_valid,
    input  wire                                  uop_ready,
    output wire tcu_v2_uop_t                      uop_in,
    output wire [3:0][255:0]                     a_tile_in,
    output wire [3:0][255:0]                     b_tile_in,
    output wire [3:0][7:0]                       scale_a_in,
    output wire [3:0][7:0]                       scale_b_in,
    output wire [3:0][3:0][31:0]                 c_tile_in,
    output wire [3:0][31:0]                      bias_in,
    input  wire                                  out_valid,
    output wire                                  out_ready,
    input  wire [3:0][3:0][31:0]                 d_tile_out,
    input  wire [TCU_V2_DESC_ID_W-1:0]             out_desc_id,
    input  tcu_v2_fp_flags_t                      flags_out
);
    localparam logic [1:0] RSP_OK = 2'd0, RSP_LD_FAIL = 2'd1, RSP_PROTOCOL = 2'd2;

    if (TMEM_TAG_W != 8 || TCU_V2_DESC_ID_W != TMEM_TAG_W
        || TMEM_ROW_W != 7 || TMEM_COL_W != 9 || TCU_V2_ELEM_LANE_W != 32)
        begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_tmem_i8_tile_consumer: incompatible fixed profile");
    end

    typedef enum logic [2:0] {
        IDLE, OFFER_LD, WAIT_LD, OFFER_UOP, WAIT_ARRAY, HOLD, DONE, PARK
    } state_t;
    state_t state_q;
    logic [TCU_V2_DESC_ID_W-1:0] desc_id_q;
    logic [7:0][63:0] operands_q;
    logic [3:0][3:0][31:0] result_tile_q;
    tcu_v2_fp_flags_t result_flags_q;
    logic [1:0] result_status_q;
    logic ld_paid_q, ld_ecc_ce_q, ld_ecc_ue_q;
    tmem_status_e ld_status_q;
    logic fault_q, ld_refused_q, array_refused_q;
    logic ld_held_q, uop_held_q;

    function automatic bit known_bit(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire pub_live = published === 1'b1;
    wire active_scope = state_q == OFFER_LD || state_q == WAIT_LD
                     || state_q == OFFER_UOP || state_q == WAIT_ARRAY || state_q == HOLD;
    wire bad_import = (import_protocol_fault !== 1'b0) || (active_scope && !pub_live);
    wire bad_cmd = state_q == IDLE && pub_live && (cmd_valid !== 1'b0)
        && ((cmd_valid !== 1'b1) || !known_bit(^cmd_desc_id));

    // One real native LD for this descriptor. Identity includes the known
    // final-beat header; an unowned or nonterminal head never spends it.
    wire ld_head_owned = live && state_q == WAIT_LD && !ld_refused_q
        && (ld_rsp_tag === desc_id_q) && (ld_rsp_last === 1'b1)
        && known_bit(^{ld_rsp_status, ld_rsp_ecc_ce, ld_rsp_ecc_ue});
    wire ld_offer = ld_rsp_valid === 1'b1;
    assign ld_rsp_ready = ld_head_owned && ld_offer && (ld_terminal_allow === 1'b1);
    wire ld_pay = ld_offer && ld_rsp_ready;
    wire bad_ld_head = (ld_rsp_valid !== 1'b0) && (!ld_offer || !ld_head_owned);
    wire full_ld = (ld_rsp_lane_mask === 8'hff) && known_bit(^ld_rsp_data);
    wire ld_good = full_ld && (ld_rsp_status === TMEM_STATUS_OK)
        && (ld_rsp_ecc_ce === 1'b0) && (ld_rsp_ecc_ue === 1'b0);
    // Stock reports CE on an otherwise OK load, or ECC_UE with the same
    // full lane mask. Its native allocation fault has a zero payload/mask.
    wire ld_ecc_error = full_ld && (((ld_rsp_status === TMEM_STATUS_OK)
        && (ld_rsp_ecc_ce === 1'b1) && (ld_rsp_ecc_ue === 1'b0))
        || ((ld_rsp_status === TMEM_STATUS_ECC_UE) && (ld_rsp_ecc_ue === 1'b1)));
    wire ld_alloc_error = (ld_rsp_status === TMEM_STATUS_NOT_ALLOCED)
        && (ld_rsp_lane_mask === 8'd0) && (ld_rsp_data === 512'd0)
        && (ld_rsp_ecc_ce === 1'b0) && (ld_rsp_ecc_ue === 1'b0);
    wire ld_error = ld_ecc_error || ld_alloc_error;
    wire bad_ld_payload = ld_head_owned && ld_offer && !ld_good && !ld_error;

    wire array_head_owned = live && state_q == WAIT_ARRAY && !array_refused_q
        && (out_desc_id === desc_id_q);
    wire array_offer = out_valid === 1'b1;
    assign out_ready = array_head_owned && array_offer && (array_terminal_allow === 1'b1);
    wire array_pay = array_offer && out_ready;
    wire bad_array_head = (out_valid !== 1'b0) && (!array_offer || !array_head_owned);
    wire bad_array_payload = array_head_owned && array_offer
        && !known_bit(^{d_tile_out, flags_out});

    wire fault_now = live && (bad_import || bad_cmd || bad_ld_head
        || bad_ld_payload || bad_array_head || bad_array_payload);
    wire fault_active = fault_q || fault_now;
    assign protocol_fault = live && fault_active;

    assign cmd_ready = live && state_q == IDLE && pub_live && !fault_active
        && known_bit(^cmd_desc_id);
    wire cmd_take = (cmd_valid === 1'b1) && cmd_ready;

    // A late fault can block a fresh offer but cannot retract an earlier
    // sampled stalled offer, or prevent an authentic older terminal draining.
    assign ld_valid = live && state_q == OFFER_LD && (ld_held_q || !fault_active);
    assign ld_tag = desc_id_q;
    assign ld_row = TMEM_ROW_W'(3);
    assign ld_col = '0;
    wire ld_take = ld_valid && (ld_ready === 1'b1);

    assign uop_valid = live && state_q == OFFER_UOP && (uop_held_q || !fault_active);
    wire uop_take = uop_valid && (uop_ready === 1'b1);
    assign uop_in = '{
        desc_id: desc_id_q,
        step_m: 4'd0, step_n: 4'd0, step_k: 8'd0,
        fmt_a: TCU_V2_FMT_INT8, fmt_b: TCU_V2_FMT_INT8, fmt_d: TCU_V2_FMT_I32,
        scale_fmt: TCU_V2_SCALE_NONE, rm: TCU_V2_RM_RNE, act: TCU_V2_ACT_NONE,
        is_first_k: 1'b1, is_last_k: 1'b1,
        accum_en: 1'b0, bias_en: 1'b0, sparse_en: 1'b0, int_saturate: 1'b0,
        clamp_min_fp32: 32'd0, clamp_max_fp32: 32'd0
    };
    assign scale_a_in = '0;
    assign scale_b_in = '0;
    assign c_tile_in = '0;
    assign bias_in = '0;
    // The stock INT8 path interprets the low eight bits of each 32-bit
    // element as signed. Each lane's byte zero is K0, followed by K1..K7.
    for (genvar i = 0; i < 4; ++i) begin : g_operand
        for (genvar k = 0; k < 8; ++k) begin : g_k
            assign a_tile_in[i][32*k +: 32] = {24'd0, operands_q[i][8*k +: 8]};
            assign b_tile_in[i][32*k +: 32] = {24'd0, operands_q[i+4][8*k +: 8]};
        end
    end

    assign rsp_valid = live && state_q == HOLD;
    assign rsp_desc_id = rsp_valid ? desc_id_q : '0;
    assign rsp_status = rsp_valid ? result_status_q : RSP_OK;
    assign rsp_d_tile = rsp_valid && result_status_q == RSP_OK ? result_tile_q : '0;
    assign rsp_flags = rsp_valid && result_status_q == RSP_OK ? result_flags_q : '0;
    assign rsp_ld_paid = rsp_valid && ld_paid_q;
    assign rsp_ld_status = rsp_ld_paid ? ld_status_q : TMEM_STATUS_OK;
    assign rsp_ld_ecc_ce = rsp_ld_paid && ld_ecc_ce_q;
    assign rsp_ld_ecc_ue = rsp_ld_paid && ld_ecc_ue_q;
    wire rsp_pay = rsp_valid && (rsp_ready === 1'b1);
    assign busy = live && state_q != IDLE && state_q != DONE;
    assign parked = live && (fault_active || state_q == PARK
        || (rsp_valid && result_status_q != RSP_OK));

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            desc_id_q <= '0;
            operands_q <= '0;
            result_tile_q <= '0;
            result_flags_q <= '0;
            result_status_q <= RSP_OK;
            ld_paid_q <= 1'b0;
            ld_status_q <= TMEM_STATUS_OK;
            ld_ecc_ce_q <= 1'b0;
            ld_ecc_ue_q <= 1'b0;
            fault_q <= 1'b0;
            ld_refused_q <= 1'b0;
            array_refused_q <= 1'b0;
            ld_held_q <= 1'b0;
            uop_held_q <= 1'b0;
        end else if (live) begin
            if (fault_now) fault_q <= 1'b1;
            if (bad_ld_head) ld_refused_q <= 1'b1;
            if (bad_array_head) array_refused_q <= 1'b1;
            ld_held_q <= ld_valid && !ld_take;
            uop_held_q <= uop_valid && !uop_take;

            case (state_q)
                IDLE: if (cmd_take) begin
                    desc_id_q <= cmd_desc_id;
                    state_q <= OFFER_LD;
                end else if (fault_active) begin
                    state_q <= PARK;
                end
                OFFER_LD: if (ld_take) begin
                    state_q <= WAIT_LD;
                end else if (!ld_valid) begin
                    result_status_q <= RSP_PROTOCOL;
                    state_q <= HOLD;
                end
                WAIT_LD: if (ld_pay) begin
                    ld_paid_q <= 1'b1;
                    ld_status_q <= ld_rsp_status;
                    ld_ecc_ce_q <= ld_rsp_ecc_ce;
                    ld_ecc_ue_q <= ld_rsp_ecc_ue;
                    if (fault_active || !ld_good) begin
                        result_status_q <= fault_active ? RSP_PROTOCOL : RSP_LD_FAIL;
                        state_q <= HOLD;
                    end else begin
                        operands_q <= ld_rsp_data;
                        state_q <= OFFER_UOP;
                    end
                end
                OFFER_UOP: if (uop_take) begin
                    state_q <= WAIT_ARRAY;
                end else if (!uop_valid) begin
                    result_status_q <= RSP_PROTOCOL;
                    state_q <= HOLD;
                end
                WAIT_ARRAY: if (array_pay) begin
                    if (fault_active) begin
                        result_status_q <= RSP_PROTOCOL;
                    end else begin
                        result_status_q <= RSP_OK;
                        result_tile_q <= d_tile_out;
                        result_flags_q <= flags_out;
                    end
                    state_q <= HOLD;
                end
                HOLD: if (rsp_pay)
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
    assert property (@(posedge clk) disable iff (reset) ld_pay |-> state_q == WAIT_LD);
    assert property (@(posedge clk) disable iff (reset) uop_valid |-> ld_paid_q
        && ld_status_q == TMEM_STATUS_OK && !ld_ecc_ce_q && !ld_ecc_ue_q);
    assert property (@(posedge clk) disable iff (reset) array_pay |-> state_q == WAIT_ARRAY);
    assert property (@(posedge clk) disable iff (reset)
        array_pay && !fault_active |=> rsp_valid && rsp_status == RSP_OK
        && {rsp_desc_id, rsp_d_tile, rsp_flags} == $past({out_desc_id, d_tile_out, flags_out}));
    assert property (@(posedge clk) disable iff (reset)
        ld_valid && !ld_take |=> ld_valid && $stable({ld_tag, ld_row, ld_col}));
    assert property (@(posedge clk) disable iff (reset)
        uop_valid && !uop_take |=> uop_valid && $stable({uop_in, a_tile_in, b_tile_in}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_pay |=> rsp_valid && $stable({rsp_desc_id, rsp_status, rsp_d_tile,
            rsp_flags, rsp_ld_paid, rsp_ld_status, rsp_ld_ecc_ce, rsp_ld_ecc_ue}));
`endif
endmodule
