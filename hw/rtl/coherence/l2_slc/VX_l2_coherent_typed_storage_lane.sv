// SPDX-License-Identifier: Apache-2.0
//
// Optional typed storage client for one trusted lower-sector directory lane.
// The directory establishes PUTM authority and retains it until a genuine
// successful storage outcome. This leaf never creates a coherence grant,
// updates directory state, or derives owner authority from incoming data.
//
// Reuse the paired endpoint for normal reads and resident dirty writes. Only
// an already accepted, authorized PUTM whose endpoint reports a sector/line
// miss may take the same mounted owner's idle slot for a direct full WRITE.
// The direct route has its own accepted debt and never spends READ or old
// endpoint WRITE credit. Reset is coordinated; exact replay after identity
// reuse is outside scope and a modeled failure implies no media rollback.
module VX_l2_coherent_typed_storage_lane #(
    parameter int SLICE_INDEX = 0,
    parameter logic [2:0] TRUSTED_PARTITION = 3'd1,
    parameter logic [47:0] WINDOW_BASE = 48'h0000_0000_2000,
    parameter logic [47:0] WINDOW_END = 48'h0000_0000_2840
) (
    input wire clk,
    input wire reset,
    output wire configuration_ok,
    output wire busy,
    output wire parked,
    output wire protocol_fault,

    input wire cmd_valid,
    output wire cmd_ready,
    input VX_l2_moesi_pkg::coh_req_op_e cmd_op,
    input wire [7:0] cmd_id,
    input wire [4:0] cmd_src_node,
    input wire cmd_src_die,
    input wire [47:0] cmd_addr,
    input wire [2:0] cmd_partition,
    input wire [1:0] cmd_sector_mask,
    input wire [511:0] cmd_data,
    input wire [1:0] cmd_repl_way,
    input wire cmd_putm_authorized,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [3:0] rsp_status,
    output wire VX_l2_moesi_pkg::coh_req_op_e rsp_op,
    output wire [7:0] rsp_id,
    output wire [4:0] rsp_src_node,
    output wire rsp_src_die,
    output wire [47:0] rsp_addr,
    output wire [2:0] rsp_partition,
    output wire [1:0] rsp_sector_mask,
    output wire [1:0] rsp_way,
    output wire [511:0] rsp_data,
    output wire rsp_dirty,
    output wire rsp_ecc_ce,
    output wire rsp_ecc_ue,

    output wire VX_p2_coh_bridge_pkg::p2_backing_mem_req_t p2_req_out,
    input wire p2_req_ready,
    input VX_p2_coh_bridge_pkg::p2_backing_mem_rsp_t p2_read_rsp_in,
    output wire p2_read_rsp_ready,
    input wire p2_owner_busy,

    input wire write_receipt_valid,
    output wire write_receipt_ready,
    input wire [7:0] write_receipt_id,
    input wire [47:0] write_receipt_addr,
    input wire [2:0] write_receipt_partition,
    input wire [63:0] write_receipt_strobe,
    input wire [2:0] write_receipt_status
);
    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    localparam logic [48:0] PHYSICAL_END = 49'h1_0000_0000;
    localparam logic [63:0] FULL_STROBE = '1;
    localparam logic [1:0] LOWER_MASK = 2'b01;

    // Outgoing typed result ABI. The two READ successes distinguish real
    // SRAM hit from a real mounted read and completed clean installation.
    localparam logic [3:0] READ_HIT = 4'd0, READ_FILLED = 4'd1, DIRTY_RESIDENT = 4'd2,
        DIRECT_WRITE_COMMITTED = 4'd3, BAD_CMD = 4'd4, WRITE_NOT_OWNER = 4'd5,
        ADDRESS_REJECT = 4'd6, PART_REJECTED = 4'd7, MEDIA_READ_ERROR = 4'd8,
        TAG_INTEGRITY = 4'd9, BANK_INTEGRITY = 4'd10, VICTIM_WRITE_FAILED = 4'd11,
        DIRECT_WRITE_FAILED = 4'd12, PROTOCOL_ERROR = 4'd13;

    // Frozen P117 endpoint ABI, intentionally not reused as the public
    // directory result encoding.
    localparam logic [1:0] EP_READ = 2'd0, EP_WRITE_HIT = 2'd2;
    localparam logic [3:0] EP_HIT = 4'd0, EP_LINE_MISS = 4'd1, EP_SECTOR_MISS = 4'd2,
        EP_FILLED = 4'd3, EP_DIRTY = 4'd4, EP_TAG_INTEGRITY = 4'd8,
        EP_BANK_INTEGRITY = 4'd9, EP_WB_FAILED = 4'd10, EP_MEDIA_ERROR = 4'd11,
        EP_PROTOCOL_ERROR = 4'd13;
    localparam logic [2:0] WRITE_COMMITTED = 3'd0, WRITE_BACKING_ERROR = 3'd2,
        WRITE_LOCAL_REJECT = 3'd3;

    typedef enum logic [2:0] {
        IDLE, OFFER_ENDPOINT, WAIT_ENDPOINT, DIRECT_QUIESCE,
        OFFER_DIRECT, WAIT_DIRECT, HOLD_RSP
    } state_t;

    state_t state_q;
    coh_req_op_e op_q;
    logic [7:0] id_q;
    logic [4:0] src_node_q;
    logic src_die_q, putm_authorized_q;
    logic [47:0] addr_q;
    logic [2:0] partition_q;
    logic [1:0] sector_mask_q, repl_way_q, rsp_way_q;
    logic [511:0] payload_q;
    logic [3:0] status_q;
    logic dirty_q, ecc_ce_q, ecc_ue_q;
    logic direct_owed_q, direct_refused_q, direct_failed_q, endpoint_refused_q;

    wire command_is_defined = cmd_op == COH_REQ_GETS || cmd_op == COH_REQ_GETM || cmd_op == COH_REQ_PUTM;
    wire command_shape = command_is_defined && !cmd_src_die && cmd_src_node < 5'd2
        && cmd_sector_mask == LOWER_MASK;
    wire command_home = 1'(l2_hash_slice_id(cmd_addr, 1'b0));
    wire [48:0] command_end = {1'b0, cmd_addr} + 49'd64;
    wire address_ok = cmd_addr[6:0] == 7'd0 && command_home == 1'(SLICE_INDEX)
        && {1'b0, cmd_addr} >= {1'b0, WINDOW_BASE}
        && command_end <= {1'b0, WINDOW_END} && command_end <= PHYSICAL_END;

    wire endpoint_route = !reset && (state_q == OFFER_ENDPOINT || state_q == WAIT_ENDPOINT);
    wire endpoint_cmd_valid = !reset && state_q == OFFER_ENDPOINT;
    wire endpoint_cmd_ready, endpoint_rsp_valid, endpoint_rsp_ready;
    wire endpoint_configuration_ok, endpoint_busy, endpoint_parked, endpoint_protocol_fault;
    wire [3:0] endpoint_rsp_status;
    wire [7:0] endpoint_rsp_id;
    wire [47:0] endpoint_rsp_addr;
    wire [2:0] endpoint_rsp_partition;
    wire [1:0] endpoint_rsp_way;
    wire [511:0] endpoint_rsp_data;
    wire endpoint_rsp_dirty, endpoint_rsp_ecc_ce, endpoint_rsp_ecc_ue;

    wire p2_backing_mem_req_t endpoint_p2_req;
    wire endpoint_read_ready, endpoint_receipt_ready;
    wire endpoint_issue = endpoint_cmd_valid && endpoint_cmd_ready;

    VX_l2_paired_sector_backing_endpoint #(
        .SLICE_INDEX(SLICE_INDEX), .TRUSTED_PARTITION(TRUSTED_PARTITION),
        .WINDOW_BASE(WINDOW_BASE), .WINDOW_END(WINDOW_END)
    ) u_endpoint (
        .clk, .reset,
        .configuration_ok(endpoint_configuration_ok), .busy(endpoint_busy),
        .parked(endpoint_parked), .protocol_fault(endpoint_protocol_fault),
        .cmd_valid(endpoint_cmd_valid), .cmd_ready(endpoint_cmd_ready),
        .cmd_op(op_q == COH_REQ_PUTM ? EP_WRITE_HIT : EP_READ),
        .cmd_id(id_q), .cmd_addr(addr_q), .cmd_partition(partition_q),
        .cmd_data(op_q == COH_REQ_PUTM ? payload_q : '0), .cmd_repl_way(repl_way_q),
        .rsp_valid(endpoint_rsp_valid), .rsp_ready(endpoint_rsp_ready),
        .rsp_status(endpoint_rsp_status), .rsp_id(endpoint_rsp_id),
        .rsp_addr(endpoint_rsp_addr), .rsp_partition(endpoint_rsp_partition),
        .rsp_way(endpoint_rsp_way), .rsp_data(endpoint_rsp_data), .rsp_dirty(endpoint_rsp_dirty),
        .rsp_ecc_ce(endpoint_rsp_ecc_ce), .rsp_ecc_ue(endpoint_rsp_ecc_ue),
        .p2_req_out(endpoint_p2_req), .p2_req_ready(endpoint_route && p2_req_ready),
        .p2_read_rsp_in(endpoint_route ? p2_read_rsp_in : '0), .p2_read_rsp_ready(endpoint_read_ready),
        .write_receipt_valid(endpoint_route && write_receipt_valid), .write_receipt_ready(endpoint_receipt_ready),
        .write_receipt_id, .write_receipt_addr, .write_receipt_partition, .write_receipt_strobe,
        .write_receipt_status
    );

    wire endpoint_miss = endpoint_rsp_status == EP_LINE_MISS || endpoint_rsp_status == EP_SECTOR_MISS;
    wire endpoint_read = endpoint_rsp_status == EP_HIT || endpoint_rsp_status == EP_FILLED;
    wire endpoint_integrity_error = endpoint_rsp_status == EP_TAG_INTEGRITY
        || endpoint_rsp_status == EP_BANK_INTEGRITY || endpoint_rsp_status == EP_PROTOCOL_ERROR;
    wire endpoint_kind = (op_q == COH_REQ_PUTM && putm_authorized_q
            && (endpoint_rsp_status == EP_DIRTY || endpoint_miss || endpoint_integrity_error))
        || ((op_q == COH_REQ_GETS || op_q == COH_REQ_GETM)
            && (endpoint_read || endpoint_integrity_error || endpoint_rsp_status == EP_WB_FAILED
                || endpoint_rsp_status == EP_MEDIA_ERROR));
    wire endpoint_shape = (endpoint_read || endpoint_rsp_data == '0)
        && (endpoint_rsp_status == EP_HIT || endpoint_rsp_dirty == (endpoint_rsp_status == EP_DIRTY))
        && (!endpoint_rsp_ecc_ue || endpoint_rsp_status == EP_BANK_INTEGRITY);
    wire endpoint_match = state_q == WAIT_ENDPOINT && !endpoint_refused_q && endpoint_kind && endpoint_shape
        && endpoint_rsp_id == id_q && endpoint_rsp_addr == addr_q && endpoint_rsp_partition == partition_q;
    assign endpoint_rsp_ready = !reset && endpoint_rsp_valid && endpoint_match;
    wire endpoint_pay = endpoint_rsp_valid && endpoint_rsp_ready;
    wire endpoint_refuse_now = !reset && ((endpoint_rsp_valid && !endpoint_match)
        || (endpoint_p2_req.valid && !endpoint_route));

    // Do not look through child result READY into owner request VALID. A
    // complete registered quiescent interval is required after the child's
    // WRITE_HIT miss, before the direct command can appear at the owner.
    wire handoff = !reset && state_q == DIRECT_QUIESCE && !endpoint_busy && !p2_owner_busy
        && !endpoint_p2_req.valid && !endpoint_rsp_valid && !endpoint_parked && !endpoint_protocol_fault
        && !endpoint_refused_q && !direct_refused_q && !p2_read_rsp_in.valid && !write_receipt_valid;
    wire direct_offer = !reset && state_q == OFFER_DIRECT;
    assign p2_req_out = direct_offer
        ? '{valid: 1'b1, is_write: 1'b1, txn_id: id_q, addr: addr_q,
            wdata: payload_q, wstrb: FULL_STROBE, mig_part_id: partition_q, poison: 1'b0}
        : (endpoint_route ? endpoint_p2_req : '0);
    wire direct_issue = direct_offer && p2_req_ready;
    assign p2_read_rsp_ready = endpoint_route && endpoint_read_ready;

    wire direct_commit = write_receipt_status == WRITE_COMMITTED;
    wire direct_error = write_receipt_status == WRITE_BACKING_ERROR || write_receipt_status == WRITE_LOCAL_REJECT;
    wire direct_match = state_q == WAIT_DIRECT && direct_owed_q && !direct_refused_q
        && !endpoint_refused_q && !endpoint_refuse_now && !p2_read_rsp_in.valid
        && (direct_commit || direct_error) && write_receipt_id == id_q && write_receipt_addr == addr_q
        && write_receipt_partition == partition_q && write_receipt_strobe == FULL_STROBE;
    wire direct_ready = !reset && write_receipt_valid && direct_match;
    assign write_receipt_ready = endpoint_route ? endpoint_receipt_ready : direct_ready;
    wire direct_pay = write_receipt_valid && direct_ready;

    // Anything arriving when the endpoint is not the selected owner
    // must be the outstanding direct WRITE receipt, or it is refused.
    // A refused head can never become payment on a later cycle.
    wire direct_refuse_now = !reset && !endpoint_route
        && (p2_read_rsp_in.valid || (write_receipt_valid && !direct_match));

    assign configuration_ok = endpoint_configuration_ok && L2_NODE_ID_W == 5;
    assign busy = !reset && state_q != IDLE;
    assign protocol_fault = !reset && (endpoint_protocol_fault || endpoint_refused_q || direct_refused_q);
    assign parked = !reset && (endpoint_parked || protocol_fault || direct_failed_q);
    assign cmd_ready = !reset && configuration_ok && state_q == IDLE && !parked && !endpoint_busy && !p2_owner_busy
        && !p2_read_rsp_in.valid && !write_receipt_valid && !endpoint_rsp_valid && !endpoint_p2_req.valid;
    wire cmd_pay = cmd_valid && cmd_ready;

    assign rsp_valid = !reset && state_q == HOLD_RSP;
    assign rsp_status = rsp_valid ? status_q : '0;
    assign rsp_op = rsp_valid ? op_q : COH_REQ_NONE;
    assign rsp_id = rsp_valid ? id_q : '0;
    assign rsp_src_node = rsp_valid ? src_node_q : '0;
    assign rsp_src_die = rsp_valid && src_die_q;
    assign rsp_addr = rsp_valid ? addr_q : '0;
    assign rsp_partition = rsp_valid ? partition_q : '0;
    assign rsp_sector_mask = rsp_valid ? sector_mask_q : '0;
    assign rsp_way = rsp_valid ? rsp_way_q : '0;
    assign rsp_data = rsp_valid && (status_q == READ_HIT || status_q == READ_FILLED) ? payload_q : '0;
    assign rsp_dirty = rsp_valid && dirty_q;
    assign rsp_ecc_ce = rsp_valid && ecc_ce_q;
    assign rsp_ecc_ue = rsp_valid && ecc_ue_q;
    wire public_pay = rsp_valid && rsp_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            op_q <= COH_REQ_NONE;
            id_q <= '0;
            src_node_q <= '0;
            src_die_q <= 1'b0;
            putm_authorized_q <= 1'b0;
            addr_q <= '0;
            partition_q <= '0;
            sector_mask_q <= '0;
            repl_way_q <= '0;
            rsp_way_q <= '0;
            payload_q <= '0;
            status_q <= '0;
            dirty_q <= 1'b0;
            ecc_ce_q <= 1'b0;
            ecc_ue_q <= 1'b0;
            direct_owed_q <= 1'b0;
            direct_refused_q <= 1'b0;
            direct_failed_q <= 1'b0;
            endpoint_refused_q <= 1'b0;
        end else begin
            if (direct_refuse_now)
                direct_refused_q <= 1'b1;
            if (endpoint_refuse_now)
                endpoint_refused_q <= 1'b1;

            case (state_q)
                IDLE: if (cmd_pay) begin
                    op_q <= cmd_op;
                    id_q <= cmd_id;
                    src_node_q <= cmd_src_node;
                    src_die_q <= cmd_src_die;
                    putm_authorized_q <= cmd_putm_authorized;
                    addr_q <= cmd_addr;
                    partition_q <= cmd_partition;
                    sector_mask_q <= cmd_sector_mask;
                    repl_way_q <= cmd_repl_way;
                    payload_q <= cmd_data;
                    rsp_way_q <= '0;
                    dirty_q <= 1'b0;
                    ecc_ce_q <= 1'b0;
                    ecc_ue_q <= 1'b0;
                    direct_owed_q <= 1'b0;
                    if (!command_shape) begin
                        status_q <= BAD_CMD;
                        state_q <= HOLD_RSP;
                    end else if (cmd_op == COH_REQ_PUTM && !cmd_putm_authorized) begin
                        status_q <= WRITE_NOT_OWNER;
                        state_q <= HOLD_RSP;
                    end else if (cmd_partition != TRUSTED_PARTITION) begin
                        status_q <= PART_REJECTED;
                        state_q <= HOLD_RSP;
                    end else if (!address_ok) begin
                        status_q <= ADDRESS_REJECT;
                        state_q <= HOLD_RSP;
                    end else begin
                        state_q <= OFFER_ENDPOINT;
                    end
                end
                OFFER_ENDPOINT: if (endpoint_issue)
                    state_q <= WAIT_ENDPOINT;
                WAIT_ENDPOINT: begin
                    if (endpoint_refuse_now && !endpoint_p2_req.valid) begin
                        status_q <= PROTOCOL_ERROR;
                        state_q <= HOLD_RSP;
                    end else if (endpoint_pay) begin
                        if (endpoint_miss) begin
                            // endpoint_match has established actual earlier
                            // owner-authorized PUTM and exact returned tuple.
                            state_q <= DIRECT_QUIESCE;
                        end else begin
                            case (endpoint_rsp_status)
                                EP_HIT: status_q <= READ_HIT;
                                EP_FILLED: status_q <= READ_FILLED;
                                EP_DIRTY: status_q <= DIRTY_RESIDENT;
                                EP_TAG_INTEGRITY: status_q <= TAG_INTEGRITY;
                                EP_BANK_INTEGRITY: status_q <= BANK_INTEGRITY;
                                EP_WB_FAILED: status_q <= VICTIM_WRITE_FAILED;
                                EP_MEDIA_ERROR: status_q <= MEDIA_READ_ERROR;
                                default: begin
                                    status_q <= PROTOCOL_ERROR;
                                    endpoint_refused_q <= 1'b1;
                                end
                            endcase
                            rsp_way_q <= endpoint_rsp_way;
                            dirty_q <= endpoint_rsp_dirty;
                            ecc_ce_q <= endpoint_rsp_ecc_ce;
                            ecc_ue_q <= endpoint_rsp_ecc_ue;
                            if (endpoint_read)
                                payload_q <= endpoint_rsp_data;
                            state_q <= HOLD_RSP;
                        end
                    end
                end
                DIRECT_QUIESCE: begin
                    if (direct_refused_q || direct_refuse_now || endpoint_refused_q || endpoint_refuse_now
                        || endpoint_protocol_fault || endpoint_parked) begin
                        status_q <= PROTOCOL_ERROR;
                        state_q <= HOLD_RSP;
                    end else if (handoff) begin
                        state_q <= OFFER_DIRECT;
                    end
                end
                OFFER_DIRECT: if (direct_issue) begin
                    // An already visible WRITE is never withdrawn by a
                    // later fault. That fault still prevents any debt pay.
                    direct_owed_q <= 1'b1;
                    state_q <= WAIT_DIRECT;
                end
                WAIT_DIRECT: if (direct_pay) begin
                    direct_owed_q <= 1'b0;
                    if (direct_commit) begin
                        status_q <= DIRECT_WRITE_COMMITTED;
                    end else begin
                        direct_failed_q <= 1'b1;
                        status_q <= DIRECT_WRITE_FAILED;
                    end
                    state_q <= HOLD_RSP;
                end
                HOLD_RSP: if (public_pay)
                    state_q <= IDLE;
                default: begin
                    state_q <= IDLE;
                    endpoint_refused_q <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    localparam int RSP_W = 4 + 5 + 8 + 5 + 1 + 48 + 3 + 2 + 2 + 512 + 3;
    wire [RSP_W-1:0] result_bits = {rsp_status, rsp_op, rsp_id, rsp_src_node, rsp_src_die,
        rsp_addr, rsp_partition, rsp_sector_mask, rsp_way, rsp_data, rsp_dirty, rsp_ecc_ce, rsp_ecc_ue};
    logic check_req_hold_q, check_rsp_hold_q, check_miss_q, check_handoff_q, check_issue_q;
    logic check_commit_q, check_fail_q, check_refused_q, check_read_hit_q, check_read_filled_q;
    logic check_denial_q;
    p2_backing_mem_req_t check_req_q;
    logic [RSP_W-1:0] check_rsp_q;
    always_ff @(posedge clk) begin
        if (reset) begin
            check_req_hold_q <= 1'b0;
            check_rsp_hold_q <= 1'b0;
            check_miss_q <= 1'b0;
            check_handoff_q <= 1'b0;
            check_issue_q <= 1'b0;
            check_commit_q <= 1'b0;
            check_fail_q <= 1'b0;
            check_refused_q <= 1'b0;
            check_read_hit_q <= 1'b0;
            check_read_filled_q <= 1'b0;
            check_denial_q <= 1'b0;
            check_req_q <= '0;
            check_rsp_q <= '0;
        end else begin
            check_req_hold_q <= p2_req_out.valid && !p2_req_ready;
            check_rsp_hold_q <= rsp_valid && !rsp_ready;
            check_miss_q <= endpoint_pay && endpoint_miss;
            check_handoff_q <= handoff;
            check_issue_q <= direct_issue;
            check_commit_q <= direct_pay && direct_commit;
            check_fail_q <= direct_pay && direct_error;
            check_refused_q <= direct_refused_q || direct_refuse_now;
            check_read_hit_q <= endpoint_pay && endpoint_rsp_status == EP_HIT;
            check_read_filled_q <= endpoint_pay && endpoint_rsp_status == EP_FILLED;
            check_denial_q <= cmd_pay && (!command_shape || (cmd_op == COH_REQ_PUTM && !cmd_putm_authorized)
                || cmd_partition != TRUSTED_PARTITION || !address_ok);
            if (p2_req_out.valid && !p2_req_ready)
                check_req_q <= p2_req_out;
            if (rsp_valid && !rsp_ready)
                check_rsp_q <= result_bits;

            if (check_req_hold_q)
                assert (p2_req_out.valid && p2_req_out == check_req_q);
            if (check_rsp_hold_q)
                assert (rsp_valid && result_bits == check_rsp_q);
            if (check_miss_q)
                assert (state_q == DIRECT_QUIESCE && !p2_req_out.valid && !rsp_valid && !endpoint_route);
            if (check_handoff_q)
                assert (state_q == OFFER_DIRECT && p2_req_out.valid && p2_req_out.is_write && !endpoint_route);
            if (check_issue_q)
                assert (state_q == WAIT_DIRECT && direct_owed_q);
            if (check_commit_q)
                assert (rsp_valid && rsp_status == DIRECT_WRITE_COMMITTED && !rsp_dirty && rsp_data == '0);
            if (check_fail_q)
                assert (rsp_valid && rsp_status == DIRECT_WRITE_FAILED && parked && !rsp_ecc_ue && rsp_data == '0);
            if (check_refused_q)
                assert (parked && protocol_fault && !direct_ready && !cmd_ready);
            if (check_read_hit_q)
                assert (rsp_valid && rsp_status == READ_HIT);
            if (check_read_filled_q)
                assert (rsp_valid && rsp_status == READ_FILLED);
            if (check_denial_q)
                assert (rsp_valid && !endpoint_cmd_valid && !p2_req_out.valid && rsp_data == '0);
            if (endpoint_issue && op_q == COH_REQ_PUTM)
                assert (putm_authorized_q);
            if (direct_offer)
                assert (putm_authorized_q && op_q == COH_REQ_PUTM && !endpoint_busy && !endpoint_route
                    && p2_req_out.addr == addr_q && p2_req_out.mig_part_id == partition_q
                    && p2_req_out.wstrb == FULL_STROBE && p2_req_out.txn_id == id_q);
            if (direct_pay)
                assert (direct_owed_q && !direct_issue && !endpoint_route && !p2_read_rsp_ready);
            if (rsp_valid) begin
                if (rsp_status != READ_HIT && rsp_status != READ_FILLED)
                    assert (rsp_data == '0);
                if (rsp_status == DIRTY_RESIDENT) begin
                    assert (rsp_dirty);
                end else if (rsp_status != READ_HIT) begin
                    assert (!rsp_dirty);
                end
            end
            assert (!(cmd_pay && (endpoint_issue || direct_issue || direct_pay || public_pay)));
        end
    end
`endif
endmodule
