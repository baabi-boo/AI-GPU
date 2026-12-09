// SPDX-License-Identifier: Apache-2.0

// Two serial store/LD owners in one physical-model TMEM interface. Phase
// grants follow paid public receipts; lower traffic follows accepted debt,
// not address matching or a combinational vote from the other endpoint.
module VX_dxa_v2_tmem_tile_router
    import VX_tmem_pkg::*, VX_dxa_v2_tmem_shared_ports_pkg::*;
(
    input  logic clk,
    input  logic reset,
    input  logic import_retired,
    input  logic result_retired,
    input  logic block_new,

    input  logic [1:0] owner_st_valid,
    output logic [1:0] owner_st_ready,
    input  tile_store_t [1:0] owner_st,
    output logic [1:0] owner_st_ack_valid,
    input  logic [1:0] owner_st_ack_ready,
    output tile_store_ack_t [1:0] owner_st_ack,
    output tile_full_commit_t [1:0] owner_commit,

    output logic stock_st_valid,
    input  logic stock_st_ready,
    output tile_store_t stock_st,
    input  logic stock_st_ack_valid,
    output logic stock_st_ack_ready,
    input  tile_store_ack_t stock_st_ack,
    input  tile_full_commit_t stock_commit,

    input  logic [1:0] owner_ld_valid,
    output logic [1:0] owner_ld_ready,
    input  tile_load_t [1:0] owner_ld,
    output logic [1:0] owner_ld_rsp_valid,
    input  logic [1:0] owner_ld_rsp_ready,
    output tile_load_rsp_t [1:0] owner_ld_rsp,

    output logic stock_ld_valid,
    input  logic stock_ld_ready,
    output tile_load_t stock_ld,
    input  logic stock_ld_rsp_valid,
    output logic stock_ld_rsp_ready,
    input  tile_load_rsp_t stock_ld_rsp,

    output logic result_access,
    output logic route_protocol_fault
);
    typedef enum logic [1:0] { STORE_IMPORT, STORE_RESULT, STORE_CLOSED } store_phase_t;
    store_phase_t store_phase_q;

    logic store_inflight_q, store_owner_q, store_stalled_q, store_ack_paid_q;
    logic [TMEM_TAG_W-1:0] st_tag_q;
    logic [4:0] st_warp_q;
    logic ld_inflight_q, ld_owner_q, ld_stalled_q;
    logic result_access_q;
    logic [1:0] ld_taken_q;
    logic fault_q, ack_refused_q, commit_refused_q, ld_rsp_refused_q;
    // A head that arrives before its real lower request can never
    // become that request's later receipt merely by staying on VALID.
    wire orphan_ack = !store_inflight_q && (stock_st_ack_valid !== 1'b0);
    wire orphan_commit = !store_inflight_q && (stock_commit.valid !== '0);
    wire orphan_ld_rsp = !ld_inflight_q && (stock_ld_rsp_valid !== 1'b0);
    wire open = !reset;
    wire orphan_now = orphan_ack || orphan_commit || orphan_ld_rsp;
    wire allow_new = !fault_q && !orphan_now && !block_new;
    wire st_next = (store_phase_q == STORE_RESULT);
    wire ld_next = result_access_q;
    wire st_open = open && (store_phase_q != STORE_CLOSED) && !store_inflight_q
                 && (store_stalled_q || allow_new);
    wire ld_open = open && !ld_inflight_q && !ld_taken_q[ld_next]
                 && ((store_phase_q == STORE_RESULT) || result_access_q)
                 && (ld_stalled_q || allow_new);
    wire st_pay = stock_st_valid && stock_st_ready;
    wire st_ack_pay = stock_st_ack_valid && stock_st_ack_ready;
    wire ld_pay = stock_ld_valid && stock_ld_ready;
    wire ld_rsp_pay = stock_ld_rsp_valid && stock_ld_rsp_ready;
    wire import_can_retire = (store_phase_q == STORE_IMPORT) && store_inflight_q && !store_owner_q
                           && store_ack_paid_q;
    wire result_can_retire = (store_phase_q == STORE_RESULT) && store_inflight_q && store_owner_q
                           && store_ack_paid_q
                           && ld_taken_q[0] && !ld_inflight_q && !ld_stalled_q;

    assign route_protocol_fault = open && (fault_q || orphan_now);
    assign result_access = open && result_access_q && allow_new;
    assign stock_st_valid = st_open && owner_st_valid[st_next];
    assign stock_st = stock_st_valid ? owner_st[st_next] : '0;
    assign stock_st_ack_ready = open && store_inflight_q && !ack_refused_q && owner_st_ack_ready[store_owner_q];
    assign stock_ld_valid = ld_open && owner_ld_valid[ld_next];
    assign stock_ld = stock_ld_valid ? owner_ld[ld_next] : '0;
    assign stock_ld_rsp_ready = open && ld_inflight_q && !ld_rsp_refused_q && owner_ld_rsp_ready[ld_owner_q];

    always_comb begin
        owner_st_ready = '0;
        owner_st_ack_valid = '0;
        owner_st_ack = '0;
        owner_commit = '0;
        owner_ld_ready = '0;
        owner_ld_rsp_valid = '0;
        owner_ld_rsp = '0;
        if (st_open)
            owner_st_ready[st_next] = stock_st_ready;
        if (open && store_inflight_q) begin
            if (!ack_refused_q) begin
                owner_st_ack_valid[store_owner_q] = stock_st_ack_valid;
                owner_st_ack[store_owner_q] = stock_st_ack;
            end
            if (!commit_refused_q)
                owner_commit[store_owner_q] = stock_commit;
        end
        if (ld_open)
            owner_ld_ready[ld_next] = stock_ld_ready;
        if (open && ld_inflight_q && !ld_rsp_refused_q) begin
            owner_ld_rsp_valid[ld_owner_q] = stock_ld_rsp_valid;
            owner_ld_rsp[ld_owner_q] = stock_ld_rsp;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            store_phase_q <= STORE_IMPORT;
            store_inflight_q <= 1'b0;
            store_owner_q <= 1'b0;
            store_stalled_q <= 1'b0;
            store_ack_paid_q <= 1'b0;
            st_tag_q <= '0;
            st_warp_q <= '0;
            ld_inflight_q <= 1'b0;
            ld_owner_q <= 1'b0;
            ld_stalled_q <= 1'b0;
            ld_taken_q <= '0;
            result_access_q <= 1'b0;
            fault_q <= 1'b0;
            ack_refused_q <= 1'b0;
            commit_refused_q <= 1'b0;
            ld_rsp_refused_q <= 1'b0;
        end else begin
            if (orphan_ack) ack_refused_q <= 1'b1;
            if (orphan_commit) commit_refused_q <= 1'b1;
            if (orphan_ld_rsp) ld_rsp_refused_q <= 1'b1;
            if (orphan_now
                || (import_retired && !import_can_retire)
                || (result_retired && !result_can_retire)
                || (import_retired && result_retired))
                fault_q <= 1'b1;

            store_stalled_q <= stock_st_valid && !stock_st_ready;
            if (st_ack_pay && stock_st_ack.tag == st_tag_q && stock_st_ack.warp_id == st_warp_q
             && stock_st_ack.status == TMEM_STATUS_OK)
                store_ack_paid_q <= 1'b1;
            if (st_pay) begin
                store_ack_paid_q <= 1'b0;
                st_tag_q <= stock_st.tag;
                st_warp_q <= stock_st.warp_id;
                store_inflight_q <= 1'b1;
                store_owner_q <= st_next;
            end
            if (import_retired && import_can_retire) begin
                store_phase_q <= STORE_RESULT;
                store_inflight_q <= 1'b0;
            end
            if (result_retired && result_can_retire) begin
                store_phase_q <= STORE_CLOSED;
                store_inflight_q <= 1'b0;
                result_access_q <= 1'b1;
            end

            ld_stalled_q <= stock_ld_valid && !stock_ld_ready;
            if (ld_pay) begin
                ld_taken_q[ld_next] <= 1'b1;
                ld_inflight_q <= 1'b1;
                ld_owner_q <= ld_next;
            end
            if (ld_rsp_pay && stock_ld_rsp.last)
                ld_inflight_q <= 1'b0;
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff(reset)
        stock_st_valid && !stock_st_ready |=> stock_st_valid && $stable(stock_st));
    assert property (@(posedge clk) disable iff(reset)
        stock_ld_valid && !stock_ld_ready |=> stock_ld_valid && $stable(stock_ld));
    assert property (@(posedge clk) disable iff(reset)
        $onehot0(owner_st_ack_valid) && $onehot0(owner_ld_rsp_valid));
    assert property (@(posedge clk) disable iff(reset)
        owner_ld_ready[1] |-> result_access_q);
`endif
endmodule
