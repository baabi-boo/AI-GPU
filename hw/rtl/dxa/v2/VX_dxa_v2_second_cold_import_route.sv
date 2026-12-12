// SPDX-License-Identifier: Apache-2.0

// Transfer the shared stock ST port and the two import/source guard clients
// from the retired first job to a fresh import-only context. This selects
// owners; it never treats a raw ACK or an ECC bank pulse as a receipt.
module VX_dxa_v2_second_cold_import_route
    import VX_tmem_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
(
    input wire clk, reset,
    input wire first_terminal_closed, second_lease_confirmed, independent_fault,
    input wire first_load_valid, stock_load_rsp_valid,
    output wire second_route_live, protocol_fault,

    input wire [1:0] owner_st_valid, owner_ack_ready,
    output wire [1:0] owner_st_ready, owner_ack_valid,
    input tile_store_t owner_store [2],
    output tile_store_ack_t owner_ack [2],
    output tile_full_commit_t owner_commit [2],
    output tile_commit_origin_t owner_origin [2],
    output wire stock_st_valid,
    input wire stock_st_ready,
    output tile_store_t stock_store,
    input wire stock_ack_valid,
    output wire stock_ack_ready,
    input tile_store_ack_t stock_ack,
    input tile_full_commit_t stock_commit,
    input tile_commit_origin_t stock_origin,

    input wire [1:0][1:0] owner_guard_req_valid, owner_guard_rsp_ready,
    output wire [1:0][1:0] owner_guard_req_ready, owner_guard_rsp_valid,
    input wire [1:0][1:0][1:0] owner_guard_req_op,
    input wire [1:0][1:0][24:0] owner_guard_req_beat,
    input wire [1:0][1:0][7:0] owner_guard_req_tag,
    input wire [1:0][1:0][511:0] owner_guard_req_data,
    input wire [1:0][1:0][63:0] owner_guard_req_strobe,
    output wire [1:0][1:0][1:0] owner_guard_rsp_op,
    output wire [1:0][1:0][7:0] owner_guard_rsp_tag,
    output wire [1:0][1:0][511:0] owner_guard_rsp_data,
    output wire [1:0][1:0] owner_guard_rsp_corrected, owner_guard_rsp_error,
    output wire [1:0] guard_req_valid, guard_rsp_ready,
    input wire [1:0] guard_req_ready, guard_rsp_valid,
    output wire [1:0][1:0] guard_req_op,
    output wire [1:0][24:0] guard_req_beat,
    output wire [1:0][7:0] guard_req_tag,
    output wire [1:0][511:0] guard_req_data,
    output wire [1:0][63:0] guard_req_strobe,
    input wire [1:0][1:0] guard_rsp_op,
    input wire [1:0][7:0] guard_rsp_tag,
    input wire [1:0][511:0] guard_rsp_data,
    input wire [1:0] guard_rsp_corrected, guard_rsp_error,
    // Sole stock-port transition for a later qualified second lease close.
    input wire second_lease_retire_take
);
    logic select_q, quiet_q, fault_q, retired_q;
    wire live = reset === 1'b0;
    // Only pre-existing debt-free native routes may be switched. Other
    // memory ports are governed by the original paid retirement observer.
    wire quiet = ({owner_st_valid, stock_ack_valid, first_load_valid, stock_load_rsp_valid,
                    owner_guard_req_valid, guard_rsp_valid, stock_commit.valid,
                    stock_origin.valid, stock_origin.conflict} === '0);
    wire handover = live && !select_q && !fault_q && quiet_q && quiet
        && (first_terminal_closed === 1'b1) && (second_lease_confirmed === 1'b1)
        && (independent_fault === 1'b0);
    wire retire_exact = select_q && !retired_q && second_lease_retire_take===1'b1 &&
        second_lease_confirmed===1'b1;
    wire fresh_route_fault = (independent_fault !== 1'b0)
        || (second_lease_retire_take!==1'b0 && !retire_exact)
        || (!select_q && ((owner_st_valid[1] !== 1'b0) || (owner_guard_req_valid[1] !== '0)))
        || (select_q && ((owner_st_valid[0] !== 1'b0) || (owner_guard_req_valid[0] !== '0)
                        || (first_load_valid !== 1'b0) || (stock_load_rsp_valid !== 1'b0)
                        || (first_terminal_closed !== 1'b1) ||
                           (second_lease_confirmed !== 1'b1 && !retired_q)));
    assign second_route_live = live && select_q;
    // A diagnostic cannot retract a held offer or redirect a paid reply.
    // The selected owner's independent authority logic blocks new work.
    assign protocol_fault = live && fault_q;

    always_ff @(posedge clk) begin
        if (reset === 1'b1)
            {select_q, quiet_q, fault_q, retired_q} <= '0;
        else if (live) begin
            quiet_q <= quiet;
            fault_q <= fault_q || fresh_route_fault;
            if (handover)
                select_q <= 1'b1;
            if (retire_exact)
                retired_q <= 1'b1;
        end
    end

    assign stock_st_valid = live && owner_st_valid[select_q];
    assign stock_store = stock_st_valid ? owner_store[select_q] : '0;
    assign stock_ack_ready = live && owner_ack_ready[select_q];
    assign guard_req_valid = live ? owner_guard_req_valid[select_q] : '0;
    assign guard_rsp_ready = live ? owner_guard_rsp_ready[select_q] : '0;
    for (genvar port_id=0; port_id<2; ++port_id) begin : g_port
        assign guard_req_op[port_id] = guard_req_valid[port_id] ? owner_guard_req_op[select_q][port_id] : '0;
        assign guard_req_beat[port_id] = guard_req_valid[port_id] ? owner_guard_req_beat[select_q][port_id] : '0;
        assign guard_req_tag[port_id] = guard_req_valid[port_id] ? owner_guard_req_tag[select_q][port_id] : '0;
        assign guard_req_data[port_id] = guard_req_valid[port_id] ? owner_guard_req_data[select_q][port_id] : '0;
        assign guard_req_strobe[port_id] = guard_req_valid[port_id] ? owner_guard_req_strobe[select_q][port_id] : '0;
    end
    for (genvar owner=0; owner<2; ++owner) begin : g_owner
        wire owns = live && (select_q === 1'(owner));
        assign owner_st_ready[owner] = owns && stock_st_ready;
        assign owner_ack_valid[owner] = owns && stock_ack_valid;
        assign owner_ack[owner] = owner_ack_valid[owner] ? stock_ack : '0;
        assign owner_commit[owner] = owns ? stock_commit : '0;
        assign owner_origin[owner] = owns ? stock_origin : '0;
        assign owner_guard_req_ready[owner] = owns ? guard_req_ready : '0;
        assign owner_guard_rsp_valid[owner] = owns ? guard_rsp_valid : '0;
        for (genvar port_id=0; port_id<2; ++port_id) begin : g_port
            wire send = owner_guard_rsp_valid[owner][port_id];
            assign owner_guard_rsp_op[owner][port_id] = send ? guard_rsp_op[port_id] : '0;
            assign owner_guard_rsp_tag[owner][port_id] = send ? guard_rsp_tag[port_id] : '0;
            assign owner_guard_rsp_data[owner][port_id] = send ? guard_rsp_data[port_id] : '0;
            assign owner_guard_rsp_corrected[owner][port_id] = send && guard_rsp_corrected[port_id];
            assign owner_guard_rsp_error[owner][port_id] = send && guard_rsp_error[port_id];
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        second_route_live |=> second_route_live);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        handover |-> !stock_st_valid && !stock_ack_valid && guard_req_valid == 0 && guard_rsp_valid == 0);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        stock_st_valid && !stock_st_ready |=> stock_st_valid && $stable(stock_store));
`endif
endmodule
