// SPDX-License-Identifier: Apache-2.0
//
// Optional pre-NoC admission for the mounted two-node, die-zero P2 profile.
// The stock SLC keys a 128-byte line but stores one 64-byte data sector.
// Refusing an upper sibling at the backing port is too late for a warm hit.
// Pass only lower GETS/GETM/PUTM in the matching slice grant into that SoC;
// a rejected request becomes a local response and cannot reach the cache.
//
// One accepted request per physical core port, no zero-latency return, and
// a common reset with the stock SoC. Both ports can be active on different
// lines. Two stock requests to one line cannot overlap, including a PUTM
// that could otherwise feed the frozen synthetic snoop-ack path. Snoop
// channels remain outside this leaf: only genuine solicited lower-sector
// snoop replies are in scope. There is no protection against an exact
// replay after ID and address reuse, nor any implication of physical
// write completion from the original coherence WB_ACK.
module VX_p2_single_sector_core_guard import VX_l2_moesi_pkg::*; #(
    parameter logic [1:0][2:0] TRUSTED_PARTITIONS = {3'd6, 3'd1},
    parameter logic [1:0][47:0] WINDOW_BASE = {48'h0000_ffff_ff00, 48'h0000_0000_2000},
    parameter logic [1:0][47:0] WINDOW_END = {48'h0001_0000_0000, 48'h0000_0000_2840}
) (
    input wire clk,
    input wire reset,
    output wire configuration_ok,

    input l2_coh_req_t [1:0] core_req_in,
    output wire [1:0] core_req_ready,
    output wire l2_coh_req_t [1:0] soc_req_out,
    input wire [1:0] soc_req_ready,

    input l2_coh_rsp_t [1:0] soc_rsp_in,
    output wire [1:0] soc_rsp_ready,
    output wire l2_coh_rsp_t [1:0] core_rsp_out,
    input wire [1:0] core_rsp_ready,

    output wire [1:0] core_busy,
    output wire [1:0] core_protocol_fault
);
    localparam int LINE_KEY_W = L2_PA_W - 7;
    localparam logic [48:0] PHYSICAL_END = 49'h1_0000_0000;
    localparam logic [1:0] LOWER_SECTOR = 2'b01;
    localparam bit GEOMETRY_OK = L2_PA_W == 48 && L2_NODE_ID_W == 5 && L2_TXN_ID_W == 8
        && L2_LINE_BYTES == 128 && L2_SECTOR_BYTES == 64 && L2_SECTORS_PER_LINE == 2
        && L2_INTERLEAVE_BYTES == 256 && $bits(l2_coh_req_t) == 659 && $bits(l2_coh_rsp_t) == 592;

    // Share the exact grant parameters with both mounted backing leaves.
    // Compare the last included byte for the page test so the exclusive
    // 4 GiB endpoint stays representable without admitting that address.
    function automatic bit valid_windows();
        bit ok;
        ok = GEOMETRY_OK;
        for (int i = 0; i < 2; ++i) begin
            if (WINDOW_BASE[i][5:0] != 6'd0 || WINDOW_END[i][5:0] != 6'd0
                || WINDOW_BASE[i] >= WINDOW_END[i] || {1'b0, WINDOW_END[i]} > PHYSICAL_END
                || (WINDOW_BASE[i] >> 12) != ((WINDOW_END[i] - 48'd1) >> 12))
                ok = 1'b0;
        end
        return ok && !(WINDOW_BASE[0] < WINDOW_END[1] && WINDOW_BASE[1] < WINDOW_END[0]);
    endfunction

    function automatic bit qualified_operation(input coh_req_op_e op);
        return op == COH_REQ_GETS || op == COH_REQ_GETM || op == COH_REQ_PUTM;
    endfunction

    function automatic l2_coh_rsp_t local_rejection(
        input logic [L2_TXN_ID_W-1:0] txn_id,
        input logic [L2_PA_W-1:0] addr,
        input logic [1:0] sector_mask,
        input logic [L2_NODE_ID_W-1:0] node
    );
        l2_coh_rsp_t rsp;
        rsp = '0;
        rsp.valid = 1'b1;
        rsp.txn_id = txn_id;
        rsp.dst_node = node;
        rsp.rsp_op = COH_RSP_ERR;
        rsp.grant_state = MOESI_I;
        rsp.addr = addr;
        rsp.sector_mask = sector_mask;
        rsp.poison = 1'b1;
        return rsp;
    endfunction

    localparam bit WINDOWS_OK = valid_windows();
    assign configuration_ok = WINDOWS_OK;

    typedef enum logic [2:0] {
        IDLE, OFFER_SOC, WAIT_SOC, HOLD_SOC, HOLD_LOCAL
    } core_state_t;

    wire [1:0] idle_available, legal_offer, stock_live, capture;
    wire [1:0][LINE_KEY_W-1:0] stock_line;
    logic tie_next_q;
    wire tie = (&idle_available) && (&legal_offer)
        && core_req_in[0].addr[L2_PA_W-1:7] == core_req_in[1].addr[L2_PA_W-1:7];

    // Only an actual contested admission rotates priority. Uncontended
    // traffic may use either free port regardless of last tie history.
    always_ff @(posedge clk) begin
        if (reset)
            tie_next_q <= 1'b0;
        else if (tie && (|capture))
            tie_next_q <= capture[0];
    end

    for (genvar p = 0; p < 2; ++p) begin : g_core
        localparam logic PORT_SELECT = 1'(p);
        localparam logic [L2_NODE_ID_W-1:0] NODE = L2_NODE_ID_W'(p);
        core_state_t state_q;
        l2_coh_req_t accepted_req_q;
        l2_coh_rsp_t stock_rsp_q, reject_rsp_q;
        logic fault_q;

        // The frozen interleave truncates the stock single-die slice hash
        // to one bit. Core index is not the address's home-slice index.
        wire home = 1'(l2_hash_slice_id(core_req_in[p].addr, 1'b0));
        wire [48:0] last_exclusive = {1'b0, core_req_in[p].addr} + 49'd64;
        wire lawful = qualified_operation(core_req_in[p].op) && !core_req_in[p].poison
            && !core_req_in[p].src_die && core_req_in[p].src_node == NODE
            && core_req_in[p].addr[6:0] == 7'd0 && core_req_in[p].sector_mask == LOWER_SECTOR
            && core_req_in[p].mig_part_id == TRUSTED_PARTITIONS[home]
            && {1'b0, core_req_in[p].addr} >= {1'b0, WINDOW_BASE[home]}
            && last_exclusive <= {1'b0, WINDOW_END[home]} && last_exclusive <= PHYSICAL_END;

        assign stock_live[p] = state_q == OFFER_SOC || state_q == WAIT_SOC || state_q == HOLD_SOC;
        assign stock_line[p] = accepted_req_q.addr[L2_PA_W-1:7];
        assign idle_available[p] = !reset && WINDOWS_OK && state_q == IDLE
            && !fault_q && !soc_rsp_in[p].valid;
        assign legal_offer[p] = core_req_in[p].valid && lawful;
        wire conflicts = stock_live[1-p] && core_req_in[p].addr[L2_PA_W-1:7] == stock_line[1-p];
        assign core_req_ready[p] = idle_available[p]
            && (!legal_offer[p] || (!conflicts && (!tie || tie_next_q == PORT_SELECT)));
        assign capture[p] = core_req_in[p].valid && core_req_ready[p];

        // The request and both response holds derive only from previously
        // accepted records. A new fault cannot withdraw an existing offer.
        assign soc_req_out[p] = !reset && state_q == OFFER_SOC ? accepted_req_q : '0;
        wire issue = soc_req_out[p].valid && soc_req_ready[p];

        logic success_kind;
        wire no_data = soc_rsp_in[p].data == '0;
        wire clean = !soc_rsp_in[p].poison && !soc_rsp_in[p].ecc_ue;
        always_comb begin
            case (accepted_req_q.op)
                COH_REQ_GETS: success_kind =
                    (soc_rsp_in[p].rsp_op == COH_RSP_DATA_S && soc_rsp_in[p].grant_state == MOESI_S)
                    || (soc_rsp_in[p].rsp_op == COH_RSP_DATA_E && soc_rsp_in[p].grant_state == MOESI_E);
                COH_REQ_GETM: success_kind =
                    soc_rsp_in[p].rsp_op == COH_RSP_DATA_M && soc_rsp_in[p].grant_state == MOESI_M;
                COH_REQ_PUTM: success_kind =
                    soc_rsp_in[p].rsp_op == COH_RSP_WB_ACK && soc_rsp_in[p].grant_state == MOESI_I
                    && no_data && !soc_rsp_in[p].dirty;
                default: success_kind = 1'b0;
            endcase
        end

        // Both frozen slice producers use source node 0 in this die-zero
        // profile. The NoC's decoded ERR is poisoned/UE; NACK is neither.
        // The single-flit non-data messages carry no data. Preserve every
        // other genuine field, including CE and an ERR's possible dirty bit.
        wire stock_error = soc_rsp_in[p].rsp_op == COH_RSP_ERR
            && soc_rsp_in[p].grant_state == MOESI_I && no_data
            && soc_rsp_in[p].poison && soc_rsp_in[p].ecc_ue;
        wire stock_nack = soc_rsp_in[p].rsp_op == COH_RSP_NACK
            && soc_rsp_in[p].grant_state == MOESI_I && no_data && clean && !soc_rsp_in[p].dirty;
        wire matching_owner = soc_rsp_in[p].src_node == '0 && soc_rsp_in[p].dst_node == NODE
            && soc_rsp_in[p].txn_id == accepted_req_q.txn_id && soc_rsp_in[p].addr == accepted_req_q.addr
            && soc_rsp_in[p].sector_mask == accepted_req_q.sector_mask;
        wire matching_return = state_q == WAIT_SOC && !fault_q && matching_owner
            && ((clean && success_kind) || stock_error || stock_nack);

        // Refuse a wrong or early head without paying, draining or later
        // reinterpreting it. Healthy ports and prior held results are not
        // revoked. Leaving a corrupt head unaccepted can stall stock NoC
        // resources; this leaf does not offer an in-band recovery protocol.
        assign soc_rsp_ready[p] = !reset && soc_rsp_in[p].valid && matching_return;
        wire stock_pay = soc_rsp_in[p].valid && soc_rsp_ready[p];
        wire refuse = !reset && soc_rsp_in[p].valid && !matching_return;

        assign core_rsp_out[p] = reset ? '0
            : (state_q == HOLD_SOC ? stock_rsp_q : (state_q == HOLD_LOCAL ? reject_rsp_q : '0));
        wire core_pay = core_rsp_out[p].valid && core_rsp_ready[p];
        assign core_busy[p] = !reset && state_q != IDLE;
        assign core_protocol_fault[p] = !reset && fault_q;

        always_ff @(posedge clk) begin
            if (reset) begin
                state_q <= IDLE;
                accepted_req_q <= '0;
                stock_rsp_q <= '0;
                reject_rsp_q <= '0;
                fault_q <= 1'b0;
            end else begin
                if (refuse)
                    fault_q <= 1'b1;
                case (state_q)
                    IDLE: if (capture[p]) begin
                        if (lawful) begin
                            accepted_req_q <= core_req_in[p];
                            state_q <= OFFER_SOC;
                        end else begin
                            reject_rsp_q <= local_rejection(
                                core_req_in[p].txn_id, core_req_in[p].addr, core_req_in[p].sector_mask, NODE);
                            state_q <= HOLD_LOCAL;
                        end
                    end
                    OFFER_SOC: if (issue)
                        state_q <= WAIT_SOC;
                    WAIT_SOC: if (stock_pay) begin
                        stock_rsp_q <= soc_rsp_in[p];
                        state_q <= HOLD_SOC;
                    end
                    HOLD_SOC, HOLD_LOCAL: if (core_pay)
                        state_q <= IDLE;
                    default: begin
                        state_q <= IDLE;
                        fault_q <= 1'b1;
                    end
                endcase
            end
        end

`ifdef ASSERTIONS
        // Explicit per-port samples avoid a frontend sharing implicit
        // generated past/hold histories between the two independent ports.
        logic check_capture_q, check_lawful_q, check_issue_q, check_wait_q;
        logic check_stock_pay_q, check_core_pay_q, check_req_hold_q, check_rsp_hold_q, check_fault_q;
        l2_coh_req_t check_captured_req_q, check_held_req_q;
        l2_coh_rsp_t check_paid_rsp_q, check_held_rsp_q;
        always_ff @(posedge clk) begin
            if (reset) begin
                check_capture_q <= 1'b0;
                check_lawful_q <= 1'b0;
                check_issue_q <= 1'b0;
                check_wait_q <= 1'b0;
                check_stock_pay_q <= 1'b0;
                check_core_pay_q <= 1'b0;
                check_req_hold_q <= 1'b0;
                check_rsp_hold_q <= 1'b0;
                check_fault_q <= 1'b0;
                check_captured_req_q <= '0;
                check_held_req_q <= '0;
                check_paid_rsp_q <= '0;
                check_held_rsp_q <= '0;
            end else begin
                check_capture_q <= capture[p];
                check_lawful_q <= lawful;
                check_issue_q <= issue;
                check_wait_q <= state_q == WAIT_SOC && !stock_pay;
                check_stock_pay_q <= stock_pay;
                check_core_pay_q <= core_pay;
                check_req_hold_q <= soc_req_out[p].valid && !soc_req_ready[p];
                check_rsp_hold_q <= core_rsp_out[p].valid && !core_rsp_ready[p];
                check_fault_q <= fault_q || refuse;
                if (capture[p])
                    check_captured_req_q <= core_req_in[p];
                if (soc_req_out[p].valid && !soc_req_ready[p])
                    check_held_req_q <= soc_req_out[p];
                if (stock_pay)
                    check_paid_rsp_q <= soc_rsp_in[p];
                if (core_rsp_out[p].valid && !core_rsp_ready[p])
                    check_held_rsp_q <= core_rsp_out[p];

                if (check_capture_q && check_lawful_q)
                    assert (state_q == OFFER_SOC && soc_req_out[p] == check_captured_req_q);
                if (check_capture_q && !check_lawful_q) begin
                    assert (state_q == HOLD_LOCAL && !stock_live[p] && !soc_req_out[p].valid);
                    assert (core_rsp_out[p].valid && core_rsp_out[p].txn_id == check_captured_req_q.txn_id
                        && core_rsp_out[p].addr == check_captured_req_q.addr
                        && core_rsp_out[p].sector_mask == check_captured_req_q.sector_mask
                        && core_rsp_out[p].src_node == '0 && core_rsp_out[p].dst_node == NODE
                        && core_rsp_out[p].rsp_op == COH_RSP_ERR && core_rsp_out[p].grant_state == MOESI_I
                        && core_rsp_out[p].data == '0 && !core_rsp_out[p].dirty
                        && !core_rsp_out[p].ecc_ce && !core_rsp_out[p].ecc_ue && core_rsp_out[p].poison);
                end
                if (check_issue_q || check_wait_q)
                    assert (state_q == WAIT_SOC);
                if (check_stock_pay_q)
                    assert (state_q == HOLD_SOC && core_rsp_out[p] == check_paid_rsp_q);
                if (check_core_pay_q)
                    assert (state_q == IDLE);
                if (check_req_hold_q)
                    assert (soc_req_out[p].valid && soc_req_out[p] == check_held_req_q);
                if (check_rsp_hold_q)
                    assert (core_rsp_out[p].valid && core_rsp_out[p] == check_held_rsp_q);
                if (check_fault_q)
                    assert (core_protocol_fault[p] && !soc_rsp_ready[p] && !core_req_ready[p]);
                if (core_busy[p])
                    assert (!core_req_ready[p]);
                if (capture[p])
                    assert (!(issue || stock_pay || core_pay));
                if (stock_pay)
                    assert (state_q == WAIT_SOC && !issue && !fault_q && matching_owner);
                if (idle_available[p] && core_req_in[p].valid && !lawful)
                    assert (capture[p] && !tie);
                if (idle_available[p] && legal_offer[p] && !conflicts && !tie)
                    assert (capture[p]);
                if (legal_offer[p] && conflicts)
                    assert (!capture[p]);
            end
        end
`endif
    end

`ifdef ASSERTIONS
    always_ff @(posedge clk) begin
        if (!reset) begin
            assert (!(stock_live[0] && stock_live[1] && stock_line[0] == stock_line[1]));
            if (tie)
                assert (capture == (tie_next_q ? 2'b10 : 2'b01));
        end
    end
`endif
endmodule
