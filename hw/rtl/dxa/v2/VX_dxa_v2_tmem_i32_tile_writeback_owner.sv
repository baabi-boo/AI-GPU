// SPDX-License-Identifier: Apache-2.0

// Optional one-shot P145 result writeback into the exclusive P144 allocation.
// The wrapper binds the real compute acceptance and owns the shared TMEM
// route. ACK and observer inputs are this store's route only; bank evidence
// is untagged and must come from the real noninjected full-write observer.
// Success is local store evidence, not a fence, readback, or rollback.
module VX_dxa_v2_tmem_i32_tile_writeback_owner
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
(
    input  wire                                  clk,
    input  wire                                  reset,
    input  wire                                  published,
    input  wire                                  tile_protocol_fault,

    output wire                                  begin_ready,
    input  wire                                  begin_fire,
    input  wire [TCU_V2_DESC_ID_W-1:0]            begin_tag,

    input  wire                                  tile_terminal_allow,
    input  wire                                  tile_rsp_valid,
    output wire                                  tile_rsp_ready,
    input  wire [TCU_V2_DESC_ID_W-1:0]            tile_rsp_tag,
    input  wire [1:0]                            tile_rsp_status,
    input  wire [3:0][3:0][31:0]                 tile_rsp_data,
    input  tcu_v2_fp_flags_t                     tile_rsp_flags,
    input  wire                                  tile_rsp_ld_paid,
    input  tmem_status_e                         tile_rsp_ld_status,
    input  wire                                  tile_rsp_ld_ecc_ce,
    input  wire                                  tile_rsp_ld_ecc_ue,

    output wire                                  st_req_valid,
    input  wire                                  st_req_ready,
    output wire [TMEM_TAG_W-1:0]                 st_req_tag,
    output wire [TMEM_REGION_ID_W-1:0]           st_req_region_id,
    output wire [4:0]                            st_req_warp_id,
    output wire [TMEM_ROW_W-1:0]                 st_req_row_base,
    output wire [TMEM_COL_W-1:0]                 st_req_col_base,
    output wire [7:0]                            st_req_num_rows,
    output wire [9:0]                            st_req_num_cols,
    output wire                                  st_req_col_major,
    output wire                                  st_req_cell32_mode,
    output wire [7:0][63:0]                      st_req_data,
    output wire [7:0][7:0]                       st_req_be,
    output wire                                  st_req_last,
    input  wire                                  st_ack_valid,
    output wire                                  st_ack_ready,
    input  wire [TMEM_TAG_W-1:0]                 st_ack_tag,
    input  wire [4:0]                            st_ack_warp_id,
    input  tmem_status_e                         st_ack_status,

    input  wire [TMEM_NUM_BANKS-1:0]             full_write_commit_valid,
    input  wire [7:0][TMEM_BANK_ADDR_W-1:0]      full_write_commit_addr,
    input  wire [7:0][63:0]                      full_write_commit_data,

    output wire                                  result_valid,
    input  wire                                  result_ready,
    output wire [TMEM_TAG_W-1:0]                 result_tag,
    output wire [1:0]                            result_status,
    output wire                                  result_tile_paid,
    output wire [1:0]                            result_tile_status,
    output wire tcu_v2_fp_flags_t                result_tile_flags,
    output wire                                  result_tmem_paid,
    output wire tmem_status_e                    result_tmem_status,
    output wire [7:0]                            result_write_mask,
    output wire                                  busy,
    output wire                                  parked,
    output wire                                  protocol_fault
);
    localparam logic [1:0] WRITEBACK_OK = 2'd0, TILE_FAIL = 2'd1,
        STORE_FAIL = 2'd2, PROTOCOL_FAIL = 2'd3;
    localparam logic [1:0] TILE_OK = 2'd0, TILE_LD_FAIL = 2'd1;
    localparam logic [TMEM_REGION_ID_W-1:0] REGION = TMEM_REGION_ID_W'(1);
    localparam logic [4:0] WARP = 5'd2;
    localparam logic [TMEM_ROW_W-1:0] ROW = TMEM_ROW_W'(4);
    localparam logic [TMEM_COL_W-1:0] COLUMN = '0;
    localparam logic [TMEM_BANK_ADDR_W-1:0] WORD_ADDR = tmem_bank_word_addr(ROW, COLUMN);

    if (TMEM_TAG_W != 8 || TCU_V2_DESC_ID_W != TMEM_TAG_W
        || TMEM_REGION_ID_W != 4 || TMEM_ROW_W != 7 || TMEM_COL_W != 9
        || TMEM_NUM_BANKS != 32 || TMEM_BANK_ADDR_W != 10 || TMEM_BANK_DEPTH_WORDS != 1024
        || TMEM_BANK_WIDTH_BITS != 64 || TMEM_BANK_WIDTH_BYTES != 8 || WORD_ADDR != 10'd32)
        begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_tmem_i32_tile_writeback_owner: incompatible fixed profile");
    end

    typedef enum logic [2:0] {IDLE, WAIT_TILE, OFFER_STORE, WAIT_STORE, HOLD, DONE, PARK} state_t;
    state_t state_q;
    logic [TMEM_TAG_W-1:0] tag_q;
    logic [3:0][3:0][31:0] tile_q;
    logic [7:0] write_mask_q;
    logic [1:0] status_q, tile_status_q;
    tcu_v2_fp_flags_t tile_flags_q;
    tmem_status_e ack_status_q;
    logic tile_paid_q, ack_paid_q;
    logic fault_q, tile_refused_q, ack_refused_q, store_held_q;

    function automatic bit known_bit(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire pub_live = published === 1'b1;
    wire active_scope = state_q == WAIT_TILE || state_q == OFFER_STORE
                     || state_q == WAIT_STORE || state_q == HOLD;
    wire bad_source = (tile_protocol_fault !== 1'b0) || (active_scope && !pub_live);

    wire tile_head_owned = live && state_q == WAIT_TILE && !tile_refused_q
        && (tile_rsp_tag === tag_q) && known_bit(^{tile_rsp_status, tile_rsp_flags});
    wire tile_offer = tile_rsp_valid === 1'b1;
    assign tile_rsp_ready = tile_head_owned && tile_offer && (tile_terminal_allow === 1'b1);
    wire tile_pay = tile_offer && tile_rsp_ready;
    wire bad_tile_head = (tile_rsp_valid !== 1'b0) && (!tile_head_owned || !tile_offer);

    wire known_ld = known_bit(^{tile_rsp_ld_status, tile_rsp_ld_ecc_ce, tile_rsp_ld_ecc_ue});
    wire clean_ld = (tile_rsp_ld_paid === 1'b1) && (tile_rsp_ld_status === TMEM_STATUS_OK)
        && (tile_rsp_ld_ecc_ce === 1'b0) && (tile_rsp_ld_ecc_ue === 1'b0);
    wire failed_ld = (tile_rsp_ld_paid === 1'b1) && known_ld
        && (((tile_rsp_ld_status === TMEM_STATUS_OK)
             && (tile_rsp_ld_ecc_ce === 1'b1) && (tile_rsp_ld_ecc_ue === 1'b0))
         || ((tile_rsp_ld_status === TMEM_STATUS_ECC_UE) && (tile_rsp_ld_ecc_ue === 1'b1))
         || ((tile_rsp_ld_status === TMEM_STATUS_NOT_ALLOCED)
             && (tile_rsp_ld_ecc_ce === 1'b0) && (tile_rsp_ld_ecc_ue === 1'b0)));
    wire tile_good = (tile_rsp_status === TILE_OK) && clean_ld && known_bit(^tile_rsp_data);
    wire tile_failed = (tile_rsp_status === TILE_LD_FAIL) && failed_ld
        && (tile_rsp_data === 512'd0) && (tile_rsp_flags === '0);
    wire bad_tile_payload = tile_head_owned && tile_offer && !tile_good && !tile_failed;

    wire store_owned = live && state_q == WAIT_STORE;
    wire ack_match = store_owned && !ack_paid_q && !ack_refused_q
        && (st_ack_tag === tag_q) && (st_ack_warp_id === WARP) && known_bit(^st_ack_status);
    assign st_ack_ready = ack_match && (st_ack_valid === 1'b1);
    wire ack_take = st_ack_ready && (st_ack_valid === 1'b1);
    wire bad_ack_head = (st_ack_valid !== 1'b0) && !ack_take;
    wire ack_paid_after = ack_paid_q || ack_take;
    wire tmem_status_e ack_status_after = ack_take ? st_ack_status : ack_status_q;

    wire [7:0] write_take, bad_write;
    for (genvar r = 0; r < 4; ++r) begin : g_row
        for (genvar pair = 0; pair < 2; ++pair) begin : g_pair
            // The even result column is the little-endian low I32.
            assign st_req_data[2*r+pair] = {tile_q[r][2*pair+1], tile_q[r][2*pair]};
        end
    end
    for (genvar b = 0; b < 8; ++b) begin : g_observe_bank
        assign write_take[b] = store_owned && !write_mask_q[b]
            && (full_write_commit_valid[b] === 1'b1)
            && (full_write_commit_addr[b] === WORD_ADDR)
            && (full_write_commit_data[b] === st_req_data[b]);
        assign bad_write[b] = (full_write_commit_valid[b] !== 1'b0) && !write_take[b];
    end
    wire [7:0] write_mask_after = write_mask_q | write_take;
    wire bad_write_observer = (|bad_write) || (full_write_commit_valid[31:8] !== 24'd0);
    wire bad_store_failure = store_owned && ack_paid_after && ack_status_after != TMEM_STATUS_OK
        && write_mask_after != 8'd0;

    wire bad_route = bad_tile_head || bad_tile_payload || bad_ack_head
                  || bad_write_observer || bad_store_failure;
    // Book jointly with the P145 command READY. The original P145 diagnostic
    // can depend on its gated command VALID, so it cannot feed this capacity
    // output. A claimed actual acceptance still has to pass the live check.
    assign begin_ready = live && state_q == IDLE && pub_live && !fault_q
        && !bad_route && known_bit(^begin_tag);
    wire begin_take = (begin_fire === 1'b1) && begin_ready && !bad_source;
    wire bad_begin = (begin_fire !== 1'b0) && !begin_take;
    wire fault_now = live && (bad_source || bad_route || bad_begin);
    wire fault_active = fault_q || fault_now;
    assign protocol_fault = live && fault_active;

    assign st_req_valid = live && state_q == OFFER_STORE && (store_held_q || !fault_active);
    assign st_req_tag = tag_q;
    assign st_req_region_id = REGION;
    assign st_req_warp_id = WARP;
    assign st_req_row_base = ROW;
    assign st_req_col_base = COLUMN;
    assign st_req_num_rows = 8'd1;
    assign st_req_num_cols = 10'd8;
    assign st_req_col_major = 1'b0;
    assign st_req_cell32_mode = 1'b0;
    assign st_req_be = {8{8'hff}};
    assign st_req_last = 1'b1;
    wire store_take = st_req_valid && (st_req_ready === 1'b1);

    assign result_valid = live && state_q == HOLD;
    assign result_tag = result_valid ? tag_q : '0;
    assign result_status = result_valid ? status_q : WRITEBACK_OK;
    assign result_tile_paid = result_valid && tile_paid_q;
    assign result_tile_status = result_tile_paid ? tile_status_q : TILE_OK;
    assign result_tile_flags = result_tile_paid ? tile_flags_q : '0;
    assign result_tmem_paid = result_valid && ack_paid_q;
    assign result_tmem_status = result_tmem_paid ? ack_status_q : TMEM_STATUS_OK;
    assign result_write_mask = result_valid ? write_mask_q : '0;
    wire result_take = result_valid && (result_ready === 1'b1);
    assign busy = live && state_q != IDLE && state_q != DONE;
    assign parked = live && (fault_active || state_q == PARK
        || (result_valid && status_q != WRITEBACK_OK));

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            tag_q <= '0;
            tile_q <= '0;
            write_mask_q <= '0;
            status_q <= WRITEBACK_OK;
            tile_status_q <= TILE_OK;
            tile_flags_q <= '0;
            ack_status_q <= TMEM_STATUS_OK;
            tile_paid_q <= 1'b0;
            ack_paid_q <= 1'b0;
            fault_q <= 1'b0;
            tile_refused_q <= 1'b0;
            ack_refused_q <= 1'b0;
            store_held_q <= 1'b0;
        end else if (live) begin
            if (fault_now) fault_q <= 1'b1;
            if (bad_tile_head) tile_refused_q <= 1'b1;
            if (bad_ack_head) ack_refused_q <= 1'b1;
            store_held_q <= st_req_valid && !store_take;

            case (state_q)
                IDLE: if (begin_take) begin
                    tag_q <= begin_tag;
                    state_q <= WAIT_TILE;
                end else if (fault_active) begin
                    state_q <= PARK;
                end
                WAIT_TILE: if (tile_pay) begin
                    tile_paid_q <= 1'b1;
                    tile_status_q <= tile_rsp_status;
                    tile_flags_q <= tile_rsp_flags;
                    if (fault_active || !tile_good) begin
                        status_q <= fault_active ? PROTOCOL_FAIL : TILE_FAIL;
                        state_q <= HOLD;
                    end else begin
                        tile_q <= tile_rsp_data;
                        state_q <= OFFER_STORE;
                    end
                end
                OFFER_STORE: if (store_take) begin
                    state_q <= WAIT_STORE;
                end else if (!st_req_valid) begin
                    status_q <= PROTOCOL_FAIL;
                    state_q <= HOLD;
                end
                WAIT_STORE: begin
                    write_mask_q <= write_mask_after;
                    if (ack_take) begin
                        ack_paid_q <= 1'b1;
                        ack_status_q <= st_ack_status;
                    end
                    if (ack_paid_after && ack_status_after != TMEM_STATUS_OK) begin
                        status_q <= fault_active ? PROTOCOL_FAIL : STORE_FAIL;
                        state_q <= HOLD;
                    end else if (ack_paid_after && (&write_mask_after)) begin
                        // Even after a late fault, a matching OK ACK is not
                        // enough to end the wait for physical bank payments.
                        status_q <= fault_active ? PROTOCOL_FAIL : WRITEBACK_OK;
                        state_q <= HOLD;
                    end
                end
                HOLD: if (result_take)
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
    assert property (@(posedge clk) disable iff (reset) begin_take |=> state_q == WAIT_TILE);
    assert property (@(posedge clk) disable iff (reset)
        st_req_valid |-> tile_paid_q && tile_status_q == TILE_OK);
    assert property (@(posedge clk) disable iff (reset)
        (ack_take || (|write_take)) |-> store_owned);
    assert property (@(posedge clk) disable iff (reset)
        result_valid && result_status == WRITEBACK_OK |-> result_tile_paid
        && result_tile_status == TILE_OK && result_tmem_paid
        && result_tmem_status == TMEM_STATUS_OK && (&result_write_mask));
    assert property (@(posedge clk) disable iff (reset)
        st_req_valid && !store_take |=> st_req_valid && $stable({st_req_tag, st_req_data}));
    assert property (@(posedge clk) disable iff (reset)
        result_valid && !result_take |=> result_valid && $stable({result_tag, result_status,
            result_tile_paid, result_tile_status, result_tile_flags, result_tmem_paid,
            result_tmem_status, result_write_mask}));
`endif
endmodule
