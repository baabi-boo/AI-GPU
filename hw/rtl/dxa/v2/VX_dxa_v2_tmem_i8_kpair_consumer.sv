// SPDX-License-Identifier: Apache-2.0

// One exclusive resident job per coordinated reset. The mount attests to the
// published epoch and supplies dedicated, registered stock TMEM/TCU terminals.
// Both 64-byte rows must pay cleanly before the first irreversible K offer.
// The physical tag interfaces do not carry epochs: exclusivity and the one-shot
// reset domain are required; this block cannot detect same-tag fabric replay.
module VX_dxa_v2_tmem_i8_kpair_consumer
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
#(
    parameter bit ATOMIC_COMMAND_INTAKE = 1'b0
) (
    input  wire                                  clk,
    input  wire                                  reset,
    input  wire                                  published,
    input  wire [31:0]                           published_epoch,
    input  wire                                  source_protocol_fault,

    input  wire                                  cmd_valid,
    output wire                                  cmd_ready,
    input  wire [31:0]                           cmd_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0]            cmd_desc_id,

    output wire                                  rsp_valid,
    input  wire                                  rsp_ready,
    output wire [31:0]                           rsp_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0]            rsp_desc_id,
    output wire [1:0]                            rsp_status,
    output wire [3:0][3:0][31:0]                 rsp_d_tile,
    output wire tcu_v2_fp_flags_t                 rsp_flags,
    output wire [1:0]                            rsp_ld_paid,
    output wire tmem_status_e [1:0]               rsp_ld_status,
    output wire [1:0]                            rsp_ld_ecc_ce,
    output wire [1:0]                            rsp_ld_ecc_ue,
    output wire [1:0]                            rsp_uop_paid,
    output wire                                  rsp_array_paid,
    output wire                                  busy,
    output wire                                  parked,
    output wire                                  protocol_fault,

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
    input  wire [TCU_V2_DESC_ID_W-1:0]            out_desc_id,
    input  tcu_v2_fp_flags_t                     flags_out
);
    localparam logic [1:0] RSP_OK = 2'd0, RSP_LD_FAIL = 2'd1, RSP_PROTOCOL = 2'd2;
    if (TMEM_TAG_W != 8 || TCU_V2_DESC_ID_W != TMEM_TAG_W
        || TMEM_ROW_W != 7 || TMEM_COL_W != 9 || TCU_V2_ELEM_LANE_W != 32)
        begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_tmem_i8_kpair_consumer: incompatible fixed profile");
    end

    typedef enum logic [3:0] {
        IDLE, LD_OFFER, LD_WAIT, K0_OFFER, K1_OFFER, ARRAY_WAIT, HOLD, DONE, PARK
    } phase_t;
    phase_t phase_q;
    logic [31:0] epoch_q;
    logic [TCU_V2_DESC_ID_W-1:0] desc_id_q;
    logic upper_ld_q;
    logic [1:0][7:0][63:0] rows_q;
    logic [1:0] ld_paid_q, ld_ce_q, ld_ue_q, uop_paid_q;
    tmem_status_e [1:0] ld_status_q;
    logic array_paid_q;
    logic [1:0] result_status_q;
    logic [3:0][3:0][31:0] result_tile_q;
    tcu_v2_fp_flags_t result_flags_q;
    logic fault_q, ld_refused_q, array_refused_q, ld_held_q, k0_held_q;

    function automatic bit known_bit(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire publication_ready = (published === 1'b1)
        && known_bit(^published_epoch) && (published_epoch != 32'd0);
    wire active_scope = phase_q == LD_OFFER || phase_q == LD_WAIT
        || phase_q == K0_OFFER || phase_q == K1_OFFER || phase_q == ARRAY_WAIT
        || phase_q == HOLD;
    wire bad_source = (source_protocol_fault !== 1'b0)
        || ((published !== 1'b0) && !publication_ready)
        || (active_scope && (!publication_ready || (published_epoch !== epoch_q)));
    wire cmd_known = known_bit(^{cmd_epoch, cmd_desc_id});
    wire bad_cmd = phase_q == IDLE && publication_ready && (cmd_valid !== 1'b0)
        && ((cmd_valid !== 1'b1) || !cmd_known);

    // LD phase is a registered debt; no response can qualify on request take.
    // The serial rows have distinct tags even though both K uops share a desc.
    assign ld_tag = desc_id_q ^ (upper_ld_q ? 8'h80 : 8'h00);
    assign ld_row = upper_ld_q ? TMEM_ROW_W'(6) : TMEM_ROW_W'(3);
    assign ld_col = '0;
    wire ld_owned = phase_q == LD_WAIT && !ld_refused_q && (ld_rsp_tag === ld_tag)
        && (ld_rsp_last === 1'b1) && known_bit(^{ld_rsp_status, ld_rsp_ecc_ce, ld_rsp_ecc_ue});
    wire ld_offered = ld_rsp_valid === 1'b1;
    wire ld_full = (ld_rsp_lane_mask === 8'hff) && known_bit(^ld_rsp_data);
    wire ld_clean = ld_full && (ld_rsp_status === TMEM_STATUS_OK)
        && (ld_rsp_ecc_ce === 1'b0) && (ld_rsp_ecc_ue === 1'b0);
    wire ld_typed_error = (ld_full && (((ld_rsp_status === TMEM_STATUS_OK)
        && (ld_rsp_ecc_ce === 1'b1) && (ld_rsp_ecc_ue === 1'b0))
        || ((ld_rsp_status === TMEM_STATUS_ECC_UE) && (ld_rsp_ecc_ue === 1'b1))))
        || ((ld_rsp_status === TMEM_STATUS_NOT_ALLOCED) && (ld_rsp_lane_mask === 8'd0)
        && (ld_rsp_data === 512'd0) && (ld_rsp_ecc_ce === 1'b0) && (ld_rsp_ecc_ue === 1'b0));
    wire bad_ld_head = (ld_rsp_valid !== 1'b0) && (!ld_offered || !ld_owned);
    wire bad_ld_payload = ld_offered && ld_owned && !ld_clean && !ld_typed_error;
    assign ld_rsp_ready = live && ld_owned && ld_offered && (ld_terminal_allow === 1'b1);
    wire ld_pay = ld_offered && ld_rsp_ready;

    // Only the final stock output belongs here. Early or foreign heads never
    // acquire ownership later, even if the missing request subsequently takes.
    wire array_owned = phase_q == ARRAY_WAIT && !array_refused_q
        && (out_desc_id === desc_id_q);
    wire array_offered = out_valid === 1'b1;
    wire bad_array_head = (out_valid !== 1'b0) && (!array_offered || !array_owned);
    wire bad_array_payload = array_offered && array_owned && !known_bit(^{d_tile_out, flags_out});
    assign out_ready = live && array_owned && array_offered && (array_terminal_allow === 1'b1);
    wire array_pay = array_offered && out_ready;

    // The atomic caller proves known identity before making a transfer pulse.
    // Its acceptance permit must not depend on the pulse itself. Generic
    // callers retain the strict VALID-aware READY behavior.
    wire independent_fault_now = bad_source || bad_ld_head || bad_ld_payload
        || bad_array_head || bad_array_payload;
    wire fault_now = live && (independent_fault_now || bad_cmd);
    wire fault_active = fault_q || fault_now;
    // In atomic mode a malformed pulse still latches fault_q. Exclude
    // the pulse from the combinational fault/acceptance feedback path.
    assign protocol_fault = live && (fault_q || independent_fault_now
        || (!ATOMIC_COMMAND_INTAKE && bad_cmd));
    assign cmd_ready = live && phase_q == IDLE && publication_ready
        && !fault_q && !independent_fault_now && (ATOMIC_COMMAND_INTAKE || !bad_cmd)
        && cmd_known && (cmd_epoch === published_epoch);
    wire cmd_take = (cmd_valid === 1'b1) && cmd_ready;
    assign ld_valid = live && phase_q == LD_OFFER && (ld_held_q || !fault_active);
    wire ld_take = ld_valid && (ld_ready === 1'b1);

    // A held first K cannot be withdrawn. Its take makes the captured second K
    // necessary to drain the old partial accumulator, not a fresh transaction.
    wire k1 = phase_q == K1_OFFER;
    assign uop_valid = live && (k1 || (phase_q == K0_OFFER && (k0_held_q || !fault_active)));
    wire uop_take = uop_valid && (uop_ready === 1'b1);
    assign uop_in = '{
        desc_id: desc_id_q, step_m: 4'd0, step_n: 4'd0, step_k: {7'd0, k1},
        fmt_a: TCU_V2_FMT_INT8, fmt_b: TCU_V2_FMT_INT8, fmt_d: TCU_V2_FMT_I32,
        scale_fmt: TCU_V2_SCALE_NONE, rm: TCU_V2_RM_RNE, act: TCU_V2_ACT_NONE,
        is_first_k: !k1, is_last_k: k1,
        accum_en: 1'b0, bias_en: 1'b0, sparse_en: 1'b0, int_saturate: 1'b0,
        clamp_min_fp32: 32'd0, clamp_max_fp32: 32'd0
    };
    assign scale_a_in = '0;
    assign scale_b_in = '0;
    assign c_tile_in = '0;
    assign bias_in = '0;
    for (genvar i = 0; i < 4; ++i) begin : g_operand
        for (genvar k = 0; k < 8; ++k) begin : g_k
            assign a_tile_in[i][32*k +: 32] = {24'd0, rows_q[k1][i][8*k +: 8]};
            assign b_tile_in[i][32*k +: 32] = {24'd0, rows_q[k1][i+4][8*k +: 8]};
        end
    end

    assign rsp_valid = live && phase_q == HOLD;
    assign rsp_epoch = rsp_valid ? epoch_q : '0;
    assign rsp_desc_id = rsp_valid ? desc_id_q : '0;
    assign rsp_status = rsp_valid ? result_status_q : RSP_OK;
    assign rsp_d_tile = rsp_valid && result_status_q == RSP_OK ? result_tile_q : '0;
    assign rsp_flags = rsp_valid && result_status_q == RSP_OK ? result_flags_q : '0;
    assign rsp_ld_paid = rsp_valid ? ld_paid_q : '0;
    assign rsp_ld_status[0] = rsp_ld_paid[0] ? ld_status_q[0] : TMEM_STATUS_OK;
    assign rsp_ld_status[1] = rsp_ld_paid[1] ? ld_status_q[1] : TMEM_STATUS_OK;
    assign rsp_ld_ecc_ce = rsp_valid ? ld_ce_q : '0;
    assign rsp_ld_ecc_ue = rsp_valid ? ld_ue_q : '0;
    assign rsp_uop_paid = rsp_valid ? uop_paid_q : '0;
    assign rsp_array_paid = rsp_valid && array_paid_q;
    wire rsp_pay = rsp_valid && (rsp_ready === 1'b1);
    assign busy = live && active_scope;
    assign parked = live && (fault_active || phase_q == PARK || (rsp_valid && rsp_status != RSP_OK));

    always_ff @(posedge clk) begin
        if (reset) begin
            phase_q <= IDLE;
            epoch_q <= '0;
            desc_id_q <= '0;
            upper_ld_q <= 1'b0;
            rows_q <= '0;
            ld_paid_q <= '0;
            ld_status_q <= '{default: TMEM_STATUS_OK};
            ld_ce_q <= '0;
            ld_ue_q <= '0;
            uop_paid_q <= '0;
            array_paid_q <= 1'b0;
            result_status_q <= RSP_OK;
            result_tile_q <= '0;
            result_flags_q <= '0;
            fault_q <= 1'b0;
            ld_refused_q <= 1'b0;
            array_refused_q <= 1'b0;
            ld_held_q <= 1'b0;
            k0_held_q <= 1'b0;
        end else if (live) begin
            if (fault_now) fault_q <= 1'b1;
            if (bad_ld_head) ld_refused_q <= 1'b1;
            if (bad_array_head) array_refused_q <= 1'b1;
            ld_held_q <= ld_valid && !ld_take;
            k0_held_q <= phase_q == K0_OFFER && uop_valid && !uop_take;
            case (phase_q)
                IDLE: if (cmd_take) begin
                    epoch_q <= cmd_epoch;
                    desc_id_q <= cmd_desc_id;
                    phase_q <= LD_OFFER;
                end else if (fault_active) begin
                    phase_q <= PARK;
                end
                LD_OFFER: if (ld_take) begin
                    phase_q <= LD_WAIT;
                end else if (fault_active && !ld_held_q) begin
                    result_status_q <= RSP_PROTOCOL;
                    phase_q <= HOLD;
                end
                LD_WAIT: if (ld_pay) begin
                    ld_paid_q[upper_ld_q] <= 1'b1;
                    ld_status_q[upper_ld_q] <= ld_rsp_status;
                    ld_ce_q[upper_ld_q] <= ld_rsp_ecc_ce;
                    ld_ue_q[upper_ld_q] <= ld_rsp_ecc_ue;
                    if (fault_active || !ld_clean) begin
                        result_status_q <= fault_active ? RSP_PROTOCOL : RSP_LD_FAIL;
                        phase_q <= HOLD;
                    end else begin
                        rows_q[upper_ld_q] <= ld_rsp_data;
                        if (upper_ld_q) begin
                            phase_q <= K0_OFFER;
                        end else begin
                            upper_ld_q <= 1'b1;
                            phase_q <= LD_OFFER;
                        end
                    end
                end
                K0_OFFER: if (uop_take) begin
                    uop_paid_q[0] <= 1'b1;
                    phase_q <= K1_OFFER;
                end else if (fault_active && !k0_held_q) begin
                    result_status_q <= RSP_PROTOCOL;
                    phase_q <= HOLD;
                end
                K1_OFFER: if (uop_take) begin
                    uop_paid_q[1] <= 1'b1;
                    phase_q <= ARRAY_WAIT;
                end
                ARRAY_WAIT: if (array_pay) begin
                    array_paid_q <= 1'b1;
                    if (fault_active) begin
                        result_status_q <= RSP_PROTOCOL;
                    end else begin
                        result_status_q <= RSP_OK;
                        result_tile_q <= d_tile_out;
                        result_flags_q <= flags_out;
                    end
                    phase_q <= HOLD;
                end
                HOLD: if (rsp_pay)
                    phase_q <= parked ? PARK : DONE;
                DONE, PARK: begin end
                default: begin
                    fault_q <= 1'b1;
                    phase_q <= PARK;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        cmd_take |=> busy && {epoch_q, desc_id_q} == $past({cmd_epoch, cmd_desc_id}));
    assert property (@(posedge clk) disable iff (reset)
        ld_take |=> phase_q == LD_WAIT && $stable({ld_tag, ld_row}));
    assert property (@(posedge clk) disable iff (reset)
        ld_pay |-> phase_q == LD_WAIT && !ld_paid_q[upper_ld_q]);
    assert property (@(posedge clk) disable iff (reset)
        uop_valid |-> ld_paid_q == 2'b11 && ld_status_q[0] == TMEM_STATUS_OK
        && ld_status_q[1] == TMEM_STATUS_OK && !(|{ld_ce_q, ld_ue_q}));
    assert property (@(posedge clk) disable iff (reset)
        uop_take && !k1 |=> uop_valid && k1 && uop_paid_q == 2'b01);
    assert property (@(posedge clk) disable iff (reset)
        uop_take && k1 |=> phase_q == ARRAY_WAIT && uop_paid_q == 2'b11);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && rsp_status == RSP_LD_FAIL |-> uop_paid_q == 2'b00 && !array_paid_q);
    assert property (@(posedge clk) disable iff (reset)
        array_pay |-> uop_paid_q == 2'b11);
    assert property (@(posedge clk) disable iff (reset)
        array_pay && !fault_active |=> rsp_valid && rsp_status == RSP_OK
        && {rsp_desc_id, rsp_d_tile, rsp_flags} == $past({out_desc_id, d_tile_out, flags_out}));
    assert property (@(posedge clk) disable iff (reset)
        ld_valid && !ld_take |=> ld_valid && $stable({ld_tag, ld_row, ld_col}));
    assert property (@(posedge clk) disable iff (reset)
        uop_valid && !uop_take |=> uop_valid && $stable({uop_in, a_tile_in, b_tile_in}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_pay |=> rsp_valid && $stable({rsp_epoch, rsp_desc_id, rsp_status,
            rsp_d_tile, rsp_flags, rsp_ld_paid, rsp_ld_status, rsp_ld_ecc_ce,
            rsp_ld_ecc_ue, rsp_uop_paid, rsp_array_paid}));
`endif
endmodule
