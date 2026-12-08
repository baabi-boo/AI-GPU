// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Optional clean paired-permission home behind the real local mesh.
// This wraps the stock order queue, P132 authority SRAM, and the typed
// coordinator. Its one accepted request is custody, never a sharer row.
module VX_l2_clean_paired_permission_slice import VX_l2_moesi_pkg::*;
    import VX_l2_clean_paired_dir_row_pkg::*; #(
    parameter int SLICE_INDEX = 0,
    parameter int DIRECTORY_SETS = 8,
    parameter int DIRECTORY_WAYS = 4,
    parameter logic [1:0] STORAGE_REPL_WAY = 2'd2,
    parameter logic [2:0] TRUSTED_PARTITION = 3'd1,
    parameter logic [47:0] WINDOW_BASE = 48'h0000_0000_2000,
    parameter logic [47:0] WINDOW_END = 48'h0000_0000_2100
) (
    input wire clk,
    input wire reset,
    input wire media_open,
    input wire storage_configuration_ok,
    input wire storage_parked,
    input wire storage_protocol_fault,

    input wire l2_coh_req_t req_in,
    output wire req_ready,
    output wire l2_coh_rsp_t rsp_out,
    input wire rsp_out_ready,
    output wire configuration_ok,
    output wire init_done,
    output wire busy,
    output wire parked,
    output wire protocol_fault,
    output wire rsp_storage_paid,
    output wire [3:0] rsp_storage_status,
    output wire rsp_dir_paid,
    output wire [3:0] rsp_dir_status,

    output wire storage_cmd_valid,
    input wire storage_cmd_ready,
    output wire coh_req_op_e storage_cmd_op,
    output wire [7:0] storage_cmd_id,
    output wire [4:0] storage_cmd_src_node,
    output wire storage_cmd_src_die,
    output wire [47:0] storage_cmd_addr,
    output wire [2:0] storage_cmd_partition,
    output wire [1:0] storage_cmd_sector_mask,
    output wire [511:0] storage_cmd_data,
    output wire [1:0] storage_cmd_repl_way,
    output wire storage_cmd_putm_authorized,

    input wire storage_rsp_valid,
    output wire storage_rsp_ready,
    input wire [3:0] storage_rsp_status,
    input wire coh_req_op_e storage_rsp_op,
    input wire [7:0] storage_rsp_id,
    input wire [4:0] storage_rsp_src_node,
    input wire storage_rsp_src_die,
    input wire [47:0] storage_rsp_addr,
    input wire [2:0] storage_rsp_partition,
    input wire [1:0] storage_rsp_sector_mask,
    input wire [1:0] storage_rsp_way,
    input wire [511:0] storage_rsp_data,
    input wire storage_rsp_dirty,
    input wire storage_rsp_ecc_ce,
    input wire storage_rsp_ecc_ue,

    // Passive views of the actual order handshakes and stock table ports.
    output wire ord_req_take,
    output wire ord_issue_valid,
    output wire ord_issue_ready,
    output wire l2_coh_req_t ord_issue_req,
    output wire ord_alloc_valid,
    output wire [47:0] ord_alloc_addr,
    output wire [7:0] ord_alloc_id,
    output wire moesi_dir_state_e ord_alloc_state,
    output wire ord_retire_valid,
    output wire [47:0] ord_retire_addr,
    output wire [7:0] ord_retire_id,
    output wire ord_race_bypass_valid,
    output wire [4:0] ord_q_occ_count,
    output wire [31:0] ord_retired_count,

    // The actual P132 ports, exposed for passive observation only.
    output wire dir_parked,
    output wire dir_cmd_valid,
    output wire dir_cmd_ready,
    output wire [1:0] dir_cmd_op,
    output wire [7:0] dir_cmd_id,
    output wire [47:0] dir_cmd_addr,
    output wire [2:0] dir_cmd_partition,
    output wire [4:0] dir_cmd_requester,
    output wire [1:0] dir_cmd_sector_mask,
    output wire dir_rsp_valid,
    output wire dir_rsp_ready,
    output wire [1:0] dir_rsp_op,
    output wire [7:0] dir_rsp_id,
    output wire [47:0] dir_rsp_addr,
    output wire [2:0] dir_rsp_partition,
    output wire [4:0] dir_rsp_requester,
    output wire [1:0] dir_rsp_sector_mask,
    output wire [3:0] dir_rsp_status,
    output wire dir_rsp_way_valid,
    output wire [$clog2(DIRECTORY_WAYS > 1 ? DIRECTORY_WAYS : 2)-1:0] dir_rsp_way,
    output wire l2_clean_paired_dir_row_t dir_rsp_before_row,
    output wire l2_clean_paired_dir_row_t dir_rsp_after_row,
    output wire dir_rsp_commit_verified,
    output wire dir_rsp_fault_valid,
    output wire [$clog2(DIRECTORY_WAYS > 1 ? DIRECTORY_WAYS : 2)-1:0] dir_rsp_fault_way,
    output wire dir_rsp_ecc_ce,
    output wire dir_rsp_ecc_ue,
    output wire [7:0] dir_rsp_ecc_syndrome
);
    localparam int ORDER_DEPTH = 16;
    localparam int ACTIVE_DEPTH = 2;

    logic owned_q, issued_q, order_fault_q;
    l2_coh_req_t owned_req_q;

    wire ord_input_ready, ord_q_empty;
    wire coord_req_ready, coord_busy, coord_parked, coord_protocol_fault;
    wire coord_rsp_storage_paid, coord_rsp_dir_paid;
    wire [3:0] coord_rsp_storage_status, coord_rsp_dir_status;
    wire l2_coh_rsp_t coord_rsp;
    wire dir_configuration_ok, dir_init_done, dir_busy;

    // The sole captured record follows the stock issue register. Do not
    // consume or authorize a substituted issue, and do not condition an
    // already offered, matching issue on a new admission/health gate.
    wire issue_owned = owned_q && !issued_q && (ord_issue_req === owned_req_q);
    wire issue_offer = !reset && (ord_issue_valid === 1'b1) && issue_owned;
    wire l2_coh_req_t coord_req = issue_offer ? ord_issue_req : '0;
    assign ord_issue_ready = issue_offer && coord_req_ready;
    assign ord_alloc_valid = ord_issue_valid && ord_issue_ready;
    assign ord_alloc_addr = owned_req_q.addr;
    assign ord_alloc_id = owned_req_q.txn_id;
    // Pending labels for the stock order table only, not directory state.
    assign ord_alloc_state = owned_req_q.op == COH_REQ_GETS ? DIR_ST_IS_D
        : (owned_req_q.op == COH_REQ_PUTS ? DIR_ST_SI_A : DIR_ST_II_A);

    wire result_owned = owned_q && issued_q
        && ((coord_rsp.txn_id == owned_req_q.txn_id
            && coord_rsp.addr == owned_req_q.addr
            && coord_rsp.sector_mask == owned_req_q.sector_mask
            && coord_rsp.dst_node == owned_req_q.src_node
            && coord_rsp.src_node == L2_NODE_ID_W'(SLICE_INDEX)) === 1'b1);
    wire result_offer = !reset && (coord_rsp.valid === 1'b1) && result_owned;
    wire coord_rsp_ready = result_offer && rsp_out_ready;
    assign rsp_out = result_offer ? coord_rsp : '0;
    assign ord_retire_valid = rsp_out.valid && rsp_out_ready;
    assign ord_retire_addr = owned_req_q.addr;
    assign ord_retire_id = owned_req_q.txn_id;
    assign rsp_storage_paid = rsp_out.valid && coord_rsp_storage_paid;
    assign rsp_storage_status = rsp_storage_paid ? coord_rsp_storage_status : '0;
    assign rsp_dir_paid = rsp_out.valid && coord_rsp_dir_paid;
    assign rsp_dir_status = rsp_dir_paid ? coord_rsp_dir_status : '0;

    // An impossible foreign issue, return, or bypass parks the affected
    // slice. An already visible exact result can still pay; terminal
    // READY, stock retire and both child response paths ignore fresh gates.
    wire order_fault_now = !reset && (
        (ord_issue_valid !== 1'b0 && !issue_owned)
        || (coord_rsp.valid !== 1'b0 && !result_owned) || (ord_race_bypass_valid !== 1'b0));
    wire order_fault = order_fault_now || order_fault_q;
    assign protocol_fault = !reset && (coord_protocol_fault || order_fault);
    assign parked = !reset && (coord_parked || order_fault);
    assign busy = !reset && (owned_q || coord_busy || dir_busy);
    assign req_ready = !reset && init_done && media_open && !parked && !busy
        && ord_q_empty && !ord_issue_valid && !coord_rsp.valid && ord_input_ready;
    assign ord_req_take = (req_in.valid === 1'b1) && req_ready;
    wire l2_coh_req_t ord_req = ord_req_take ? req_in : '0;

    always_ff @(posedge clk) begin
        if (reset) begin
            owned_q <= 1'b0;
            issued_q <= 1'b0;
            owned_req_q <= '0;
            order_fault_q <= 1'b0;
        end else begin
            if (order_fault_now)
                order_fault_q <= 1'b1;
            if (ord_req_take) begin
                owned_q <= 1'b1;
                owned_req_q <= req_in;
            end
            if (ord_alloc_valid)
                issued_q <= 1'b1;
            if (ord_retire_valid) begin
                owned_q <= 1'b0;
                issued_q <= 1'b0;
                owned_req_q <= '0;
            end
        end
    end

    VX_l2_coh_order_q #(
        .Q_DEPTH(ORDER_DEPTH), .ACTIVE_DEPTH(ACTIVE_DEPTH), .SF_SETS(DIRECTORY_SETS)
    ) u_coh_order_q (
        .clk, .reset, .req_in(ord_req), .req_ready(ord_input_ready),
        .issue_valid(ord_issue_valid), .issue_ready(ord_issue_ready), .issue_req(ord_issue_req),
        `UNUSED_PIN (issue_was_requeued),
        .lookup_pending_valid(1'b0), .lookup_pending_addr('0),
        .evaluation_pending_valid(1'b0), .evaluation_pending_addr('0),
        .fsm_request_valid(issued_q), .fsm_request_addr(owned_req_q.addr),
        .active_alloc_valid(ord_alloc_valid), .active_alloc_addr(ord_alloc_addr),
        .active_alloc_txn_id(ord_alloc_id), .active_alloc_state(ord_alloc_state),
        .active_retire_valid(ord_retire_valid), .active_retire_addr(ord_retire_addr),
        .active_retire_txn_id(ord_retire_id),
        .race_bypass_valid(ord_race_bypass_valid), .race_bypass_ready(1'b0), `UNUSED_PIN (race_bypass_req),
        .q_empty(ord_q_empty), `UNUSED_PIN (q_full), .q_occ_count(ord_q_occ_count),
        `UNUSED_PIN (conflict_stalls_out), `UNUSED_PIN (ooo_bypasses_out), .retired_txns_out(ord_retired_count)
    );

    VX_l2_clean_paired_permission_dir #(
        .NUM_SETS(DIRECTORY_SETS), .NUM_WAYS(DIRECTORY_WAYS), .WINDOW_BASE(WINDOW_BASE), .WINDOW_END(WINDOW_END)
    ) u_directory (
        .clk, .reset, .configuration_ok(dir_configuration_ok), .init_done(dir_init_done),
        .busy(dir_busy), .parked(dir_parked),
        .cmd_valid(dir_cmd_valid), .cmd_ready(dir_cmd_ready), .cmd_op(dir_cmd_op),
        .cmd_id(dir_cmd_id), .cmd_addr(dir_cmd_addr), .cmd_partition(dir_cmd_partition),
        .cmd_requester(dir_cmd_requester), .cmd_sector_mask(dir_cmd_sector_mask),
        .rsp_valid(dir_rsp_valid), .rsp_ready(dir_rsp_ready), .rsp_op(dir_rsp_op),
        .rsp_id(dir_rsp_id), .rsp_addr(dir_rsp_addr), .rsp_partition(dir_rsp_partition),
        .rsp_requester(dir_rsp_requester), .rsp_sector_mask(dir_rsp_sector_mask),
        .rsp_status(dir_rsp_status), .rsp_way_valid(dir_rsp_way_valid), .rsp_way(dir_rsp_way),
        .rsp_before_row(dir_rsp_before_row), .rsp_after_row(dir_rsp_after_row),
        .rsp_commit_verified(dir_rsp_commit_verified), .rsp_fault_valid(dir_rsp_fault_valid),
        .rsp_fault_way(dir_rsp_fault_way), .rsp_ecc_ce(dir_rsp_ecc_ce), .rsp_ecc_ue(dir_rsp_ecc_ue),
        .rsp_ecc_syndrome(dir_rsp_ecc_syndrome)
    );

    VX_l2_clean_paired_permission_coordinator #(
        .SLICE_INDEX(SLICE_INDEX), .DIRECTORY_WAYS(DIRECTORY_WAYS), .STORAGE_REPL_WAY(STORAGE_REPL_WAY),
        .TRUSTED_PARTITION(TRUSTED_PARTITION), .WINDOW_BASE(WINDOW_BASE), .WINDOW_END(WINDOW_END)
    ) u_coordinator (
        .clk, .reset, .media_open, .storage_configuration_ok, .storage_parked,
        .storage_protocol_fault(storage_protocol_fault || order_fault),
        .dir_configuration_ok, .dir_init_done, .dir_parked,
        .configuration_ok, .init_done, .busy(coord_busy), .parked(coord_parked),
        .protocol_fault(coord_protocol_fault),
        .req_in(coord_req), .req_ready(coord_req_ready), .rsp_out(coord_rsp), .rsp_ready(coord_rsp_ready),
        .rsp_storage_paid(coord_rsp_storage_paid), .rsp_storage_status(coord_rsp_storage_status),
        .rsp_dir_paid(coord_rsp_dir_paid), .rsp_dir_status(coord_rsp_dir_status),
        .storage_cmd_valid, .storage_cmd_ready, .storage_cmd_op, .storage_cmd_id, .storage_cmd_src_node,
        .storage_cmd_src_die, .storage_cmd_addr, .storage_cmd_partition, .storage_cmd_sector_mask,
        .storage_cmd_data, .storage_cmd_repl_way, .storage_cmd_putm_authorized,
        .storage_rsp_valid, .storage_rsp_ready, .storage_rsp_status, .storage_rsp_op, .storage_rsp_id,
        .storage_rsp_src_node, .storage_rsp_src_die, .storage_rsp_addr, .storage_rsp_partition,
        .storage_rsp_sector_mask, .storage_rsp_way, .storage_rsp_data, .storage_rsp_dirty,
        .storage_rsp_ecc_ce, .storage_rsp_ecc_ue,
        .dir_cmd_valid, .dir_cmd_ready, .dir_cmd_op, .dir_cmd_id, .dir_cmd_addr, .dir_cmd_partition,
        .dir_cmd_requester, .dir_cmd_sector_mask,
        .dir_rsp_valid, .dir_rsp_ready, .dir_rsp_op, .dir_rsp_id, .dir_rsp_addr, .dir_rsp_partition,
        .dir_rsp_requester, .dir_rsp_sector_mask, .dir_rsp_status, .dir_rsp_way_valid, .dir_rsp_way,
        .dir_rsp_before_row, .dir_rsp_after_row, .dir_rsp_commit_verified, .dir_rsp_fault_valid,
        .dir_rsp_fault_way, .dir_rsp_ecc_ce, .dir_rsp_ecc_ue, .dir_rsp_ecc_syndrome
    );

`ifdef ASSERTIONS
    always_ff @(posedge clk) begin
        if (!reset) begin
            assert (ord_q_occ_count <= 5'd1);
            assert (!issued_q || owned_q);
            assert (!ord_race_bypass_valid);
            if (ord_req_take)
                assert (!owned_q && !issued_q && !ord_alloc_valid && !ord_retire_valid);
            if (ord_alloc_valid)
                assert (owned_q && !issued_q && (coord_req === owned_req_q) && !ord_retire_valid);
            if (ord_retire_valid)
                assert (result_owned && coord_rsp_ready && !ord_alloc_valid && !ord_req_take);
            if (storage_cmd_valid)
                assert (owned_q && issued_q && owned_req_q.op == COH_REQ_GETS
                    && storage_cmd_op == COH_REQ_GETS && !storage_cmd_putm_authorized
                    && storage_cmd_data == '0 && storage_cmd_addr == owned_req_q.addr);
            if (dir_cmd_valid)
                assert (owned_q && issued_q && dir_cmd_addr == owned_req_q.addr
                    && dir_cmd_sector_mask == owned_req_q.sector_mask
                    && dir_cmd_requester == owned_req_q.src_node
                    && ((owned_req_q.op == COH_REQ_GETS && dir_cmd_op == 2'd0)
                        || (owned_req_q.op == COH_REQ_PUTS && dir_cmd_op == 2'd1)));
        end
    end
`endif
endmodule
