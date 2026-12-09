// SPDX-License-Identifier: Apache-2.0

// One-shot setup for an exclusive, fixed row-striped K-pair TMEM instance.
// A registered native ALLOC receipt is not sufficient: QUERY must also
// report the exact owned region, and the host must accept the setup receipt.
module VX_dxa_v2_tmem_kpair_lease
    import VX_tmem_pkg::*;
(
    input  wire clk, reset,
    input  wire independent_fault,
    input  wire prepare_valid,
    output wire prepare_ready,
    input  wire [31:0] prepare_id,
    output wire prepare_rsp_valid,
    input  wire prepare_rsp_ready,
    output wire [31:0] prepare_rsp_id,
    output wire [1:0] prepare_rsp_status, prepare_rsp_stock_seen,
    output wire tmem_status_e prepare_rsp_alloc_status, prepare_rsp_query_status,
    output wire allocation_live, lease_protocol_fault,

    output wire stock_alloc_valid,
    input  wire stock_alloc_ready,
    output wire [2:0] stock_alloc_op,
    output wire tmem_alloc_req_t stock_alloc_req,
    input  tmem_alloc_rsp_t stock_alloc_rsp,
    input  wire stock_query_valid,
    input  tmem_region_entry_t stock_query_entry
);
    localparam logic [TMEM_REGION_ID_W-1:0] REGION_ID = TMEM_REGION_ID_W'(1);
    localparam logic [4:0] OWNER_WARP = 5'd2;
    localparam logic [2:0] OP_ALLOC=3'd0, OP_QUERY=3'd2;
    localparam logic [1:0] PREP_OK=2'd0, PREP_ALLOC_DENIED=2'd1,
                            PREP_QUERY_DENIED=2'd2, PREP_PROTOCOL=2'd3;
    localparam tmem_alloc_req_t FIXED_REQUEST = '{
        is_dealloc:1'b0, region_id:REGION_ID, col_offset:'0, num_columns:10'd64,
        num_rows:8'd32, swizzle:TMEM_SWIZZLE_NONE, double_buf_en:1'b0, owner_warp:OWNER_WARP
    };
    localparam tmem_region_entry_t FIXED_REGION = '{
        allocated:1'b1, active_buf:1'b0, double_buf_en:1'b0, region_id:REGION_ID,
        col_offset:'0, num_columns:10'd64, num_rows:8'd32, swizzle:TMEM_SWIZZLE_NONE,
        owner_warp:OWNER_WARP, granule_mask:TMEM_NUM_ALLOC_UNITS'(3)
    };
    typedef enum logic [2:0] {
        IDLE, OFFER_ALLOC, WAIT_ALLOC, OFFER_QUERY, WAIT_QUERY, HOLD, LEASED, PARK
    } state_t;
    state_t state_q;
    logic [31:0] id_q;
    logic [1:0] status_q, stock_seen_q;
    tmem_status_e alloc_status_q, query_status_q;
    logic fault_q, stock_offer_held_q;

    function automatic bit known(input logic v);
        return (v === 1'b0) || (v === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire waiting = state_q == WAIT_ALLOC || state_q == WAIT_QUERY;
    wire quiet = (stock_alloc_rsp.valid === 1'b0) && (stock_query_valid === 1'b0);
    wire id_ok = known(^prepare_id) && (prepare_id != 0);
    wire bad_setup = (state_q == IDLE) &&
        ((prepare_valid !== 1'b0) && ((prepare_valid !== 1'b1) || !id_ok));
    wire external_fault = independent_fault !== 1'b0;
    wire unsolicited = !waiting && !quiet;
    wire none_pending = !(external_fault || unsolicited || bad_setup || fault_q);

    // The dedicated stock allocator registers the reply on the take edge.
    // WAIT_* observes that one pulse on the following edge, with no READY.
    wire same_window = (stock_alloc_rsp.valid === 1'b1)
        && (stock_alloc_rsp.region_id === REGION_ID)
        && (stock_alloc_rsp.col_offset === '0)
        && (stock_alloc_rsp.buf_b_col_offset === '0);
    wire shape_ok = same_window && (stock_alloc_rsp.num_columns === 10'd64);
    wire alloc_ok = shape_ok && (stock_alloc_rsp.status === TMEM_STATUS_OK)
        && (stock_query_valid === 1'b0);
    wire alloc_denied = shape_ok && (stock_query_valid === 1'b0)
        && ((stock_alloc_rsp.status === TMEM_STATUS_OVERLAP) || (stock_alloc_rsp.status === TMEM_STATUS_FULL));
    wire query_ok = shape_ok && (stock_alloc_rsp.status === TMEM_STATUS_OK)
        && (stock_query_valid === 1'b1) && (stock_query_entry === FIXED_REGION);
    wire query_denied = same_window && (stock_alloc_rsp.num_columns === 10'd0)
        && (stock_alloc_rsp.status === TMEM_STATUS_NOT_ALLOCED)
        && (stock_query_valid === 1'b1) && (stock_query_entry === '0);
    wire bad_reply = ((state_q == WAIT_ALLOC) && !(alloc_ok || alloc_denied))
        || ((state_q == WAIT_QUERY) && !(query_ok || query_denied));
    wire violation = external_fault || unsolicited || bad_setup || bad_reply;

    assign prepare_ready = live && (state_q == IDLE) && none_pending && id_ok;
    wire setup_take = prepare_ready && (prepare_valid === 1'b1);
    // Suppress a new lower effect on current fault, but never withdraw
    // an offer already presented on a sampled edge with READY low.
    assign stock_alloc_valid = live && (state_q == OFFER_ALLOC || state_q == OFFER_QUERY)
        && (stock_offer_held_q || !(fault_q || violation));
    wire stock_take = stock_alloc_valid && (stock_alloc_ready === 1'b1);
    assign stock_alloc_op = (state_q == OFFER_QUERY) ? OP_QUERY : OP_ALLOC;
    assign stock_alloc_req = stock_alloc_valid ? FIXED_REQUEST : '0;

    assign prepare_rsp_valid = live && (state_q == HOLD);
    wire setup_pay = prepare_rsp_valid && (prepare_rsp_ready === 1'b1);
    assign prepare_rsp_id = prepare_rsp_valid ? id_q : '0;
    assign prepare_rsp_status = prepare_rsp_valid ? status_q : '0;
    assign prepare_rsp_stock_seen = prepare_rsp_valid ? stock_seen_q : '0;
    assign prepare_rsp_alloc_status = prepare_rsp_valid ? alloc_status_q : TMEM_STATUS_OK;
    assign prepare_rsp_query_status = prepare_rsp_valid ? query_status_q : TMEM_STATUS_OK;
    // A diagnostic does not retract the already earned, physically
    // retained lease. The client monitors the fault separately and does not
    // open new work, while existing stock transfer obligations may drain.
    assign allocation_live = live && (state_q == LEASED);
    assign lease_protocol_fault = live && (violation || fault_q);

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            state_q <= IDLE;
            id_q <= '0;
            status_q <= PREP_OK;
            stock_seen_q <= '0;
            alloc_status_q <= TMEM_STATUS_OK;
            query_status_q <= TMEM_STATUS_OK;
            fault_q <= 1'b0;
            stock_offer_held_q <= 1'b0;
        end else if (live) begin
            stock_offer_held_q <= stock_alloc_valid && !stock_take;
            if (violation)
                fault_q <= 1'b1;
            case (state_q)
                IDLE: if (setup_take) begin
                    id_q <= prepare_id;
                    state_q <= OFFER_ALLOC;
                end else if (violation) begin
                    state_q <= PARK;
                end
                OFFER_ALLOC: if (stock_take) begin
                    state_q <= WAIT_ALLOC;
                end else if (!stock_offer_held_q && (fault_q || violation)) begin
                    status_q <= PREP_PROTOCOL;
                    state_q <= HOLD;
                end
                WAIT_ALLOC: begin
                    if (alloc_ok || alloc_denied) begin
                        stock_seen_q[0] <= 1'b1;
                        alloc_status_q <= stock_alloc_rsp.status;
                    end
                    if (alloc_ok && !(fault_q || violation)) begin
                        state_q <= OFFER_QUERY;
                    end else begin
                        status_q <= (alloc_denied && !(fault_q || violation))
                            ? PREP_ALLOC_DENIED : PREP_PROTOCOL;
                        state_q <= HOLD;
                    end
                end
                OFFER_QUERY: if (stock_take) begin
                    state_q <= WAIT_QUERY;
                end else if (!stock_offer_held_q && (fault_q || violation)) begin
                    status_q <= PREP_PROTOCOL;
                    state_q <= HOLD;
                end
                WAIT_QUERY: begin
                    if (query_ok || query_denied) begin
                        stock_seen_q[1] <= 1'b1;
                        query_status_q <= stock_alloc_rsp.status;
                    end
                    if (fault_q || violation)
                        status_q <= PREP_PROTOCOL;
                    else
                        status_q <= query_ok ? PREP_OK : PREP_QUERY_DENIED;
                    state_q <= HOLD;
                end
                HOLD: if (setup_pay)
                    state_q <= ((status_q == PREP_OK) && !(fault_q || violation)) ? LEASED : PARK;
                LEASED, PARK: begin end
                default: begin
                    fault_q <= 1'b1;
                    state_q <= PARK;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        stock_alloc_valid && !stock_take |=> stock_alloc_valid && $stable({stock_alloc_op,stock_alloc_req}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        prepare_rsp_valid && !setup_pay |=> prepare_rsp_valid && $stable({
            prepare_rsp_id,prepare_rsp_status,prepare_rsp_stock_seen,
            prepare_rsp_alloc_status,prepare_rsp_query_status}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        $rose(allocation_live) |-> $past(setup_pay && (prepare_rsp_status == PREP_OK)
            && (prepare_rsp_stock_seen == 2'b11) && !lease_protocol_fault));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        allocation_live |=> allocation_live);
`endif
endmodule
