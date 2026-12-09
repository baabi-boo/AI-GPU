// SPDX-License-Identifier: Apache-2.0

// Optional victim projection for an integrity-qualified unmatched INSTALL_CLEAN.
// Stock tree state is reset with this adapter and trained only on paid clean
// results supplied by the parent. This block neither admits a command nor
// changes metadata, ownership, writeback or the fallback replacement choice.
module VX_l2_clean_full_set_plru (
    input  wire                 clk,
    input  wire                 reset,
    input  wire                 query_eligible,
    input  wire [1:0]           query_set,
    input  wire [2:0]           query_partition,
    input  wire [3:0][1:0]      way_valid_mask,
    input  wire [3:0][1:0]      way_dirty_mask,
    input  wire [3:0][2:0]      way_partition,
    input  wire [1:0]           fallback_way,
    output wire [1:0]           selected_way,
    output wire                 plru_selected,
    input  wire                 update_paid,
    input  wire                 update_is_hit,
    input  wire [1:0]           update_set,
    input  wire [1:0]           update_way
);
    function automatic bit known_bit(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction

    // A reduction OR of a sector mask could hide X/Z alongside a known
    // one. Admit only the three exact nonempty masks for each physical way.
    wire [3:0] way_exact_live;
    for (genvar w = 0; w < 4; ++w) begin : g_live
        assign way_exact_live[w] = (way_valid_mask[w] === 2'b01)
            || (way_valid_mask[w] === 2'b10) || (way_valid_mask[w] === 2'b11);
    end

    wire query_set_known = known_bit(^query_set);
    wire [1:0] stock_query_set = query_set_known ? query_set : 2'd0;
    wire [1:0] stock_victim_way;
    wire stock_victim_invalid;
    wire stock_update = (reset === 1'b0) && (update_paid === 1'b1)
        && known_bit(^{update_set, update_way, update_is_hit});

    VX_l2_repl_policy #(.NUM_SETS(4), .NUM_WAYS(4), .SET_W(2), .WAY_W(2)) u_policy (
        .clk, .reset, .repl_policy(VX_l2_moesi_pkg::L2_REPL_PLRU),
        .query_set(stock_query_set), .ways_valid(way_exact_live), .ways_mig_allowed(4'b1111),
        .victim_way_out(stock_victim_way), .victim_from_invalid(stock_victim_invalid),
        .upd_en(stock_update), .upd_is_hit(update_is_hit), .upd_set(update_set), .upd_way(update_way)
    );

    assign plru_selected = (reset === 1'b0) && (query_eligible === 1'b1)
        && query_set_known && known_bit(^{query_partition, fallback_way})
        && (&way_exact_live) && (way_dirty_mask === 8'd0)
        && (way_partition === {4{query_partition}})
        && (stock_victim_invalid === 1'b0) && known_bit(^stock_victim_way);
    assign selected_way = plru_selected ? stock_victim_way : fallback_way;
endmodule
