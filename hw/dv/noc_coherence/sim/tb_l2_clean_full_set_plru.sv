// SPDX-License-Identifier: Apache-2.0

module tb_l2_clean_full_set_plru;
    logic clk, reset, query_eligible, update_paid, update_is_hit;
    logic [1:0] query_set, fallback_way, update_set, update_way;
    logic [2:0] query_partition;
    logic [3:0][1:0] way_valid_mask, way_dirty_mask;
    logic [3:0][2:0] way_partition;
    wire [1:0] selected_way;
    wire plru_selected;

    VX_l2_clean_full_set_plru u_dut (
        .clk, .reset, .query_eligible, .query_set, .query_partition,
        .way_valid_mask, .way_dirty_mask, .way_partition, .fallback_way,
        .selected_way, .plru_selected, .update_paid, .update_is_hit, .update_set, .update_way
    );

    int unsigned age[4][4];
    int unsigned stamp, checks, hit_count, fill_count;
    logic [3:0] victims_seen;

    function automatic int unsigned newest(input int unsigned a, input int unsigned b);
        return a > b ? a : b;
    endfunction

    // Independently derive the victim from last-touch timestamps. The
    // least-recent half wins, then the older of its two ways. On reset
    // ties the stock reset denotes the lower half/way as recently used.
    function automatic logic [1:0] reference_victim(input logic [1:0] set_id);
        int half_base;
        half_base = newest(age[set_id][0], age[set_id][1])
                  >= newest(age[set_id][2], age[set_id][3]) ? 2 : 0;
        return 2'(half_base + int'(age[set_id][half_base] >= age[set_id][half_base+1]));
    endfunction

    task automatic qualified_query(input logic [1:0] set_id, input logic [2:0] part);
        query_eligible = 1'b1;
        query_set = set_id;
        query_partition = part;
        way_valid_mask = 8'b11_10_01_11;
        way_dirty_mask = '0;
        way_partition = {4{part}};
        fallback_way = reference_victim(set_id) ^ 2'b11;
    endtask

    task automatic check_way(input bit use_plru);
        logic [1:0] expected;
        expected = use_plru ? reference_victim(query_set) : fallback_way;
        #1;
        if (plru_selected !== use_plru || selected_way !== expected)
            $fatal(1, "set=%b part=%b eligible=%b live_masks=%h dirty=%h way_parts=%h got=%b/%b want=%b/%b",
                query_set, query_partition, query_eligible, way_valid_mask, way_dirty_mask,
                way_partition, plru_selected, selected_way, use_plru, expected);
        if (use_plru)
            victims_seen[selected_way] = 1'b1;
        ++checks;
    endtask

    task automatic inspect_sets();
        for (int s = 0; s < 4; ++s) begin
            qualified_query(2'(s), 3'd1);
            check_way(1'b1);
        end
        if (u_dut.u_policy.hit_promote_cnt_r !== hit_count
            || u_dut.u_policy.fill_insert_cnt_r !== fill_count)
            $fatal(1, "stock policy counter disagrees with actual paid hit/fill updates");
        ++checks;
    endtask

    task automatic tick();
        #1 clk = 1'b1;
        #1 clk = 1'b0;
        #1;
    endtask

`ifdef P143_FOUR_STATE
`ifdef VERILATOR
    initial $fatal(1, "P143_FOUR_STATE requires a true four-state runtime");
`endif
`endif

    initial begin : test_policy
        clk = 1'b0;
        reset = 1'b1;
        update_paid = 1'b0;
        update_is_hit = 1'b0;
        update_set = '0;
        update_way = '0;
        stamp = 0;
        hit_count = 0;
        fill_count = 0;
        checks = 0;
        victims_seen = '0;
        for (int s = 0; s < 4; ++s)
            for (int w = 0; w < 4; ++w)
                age[s][w] = 0;

        qualified_query(2'd0, 3'd1);
        check_way(1'b0);
        tick();
        reset = 1'b0;
        inspect_sets();

        for (int pass = 0; pass < 4; ++pass) begin
            for (int s = 0; s < 4; ++s) begin
                update_set = 2'(s);
                update_way = 2'(pass + 2*s);
                update_is_hit = ((pass+s) & 1) != 0;
                update_paid = 1'b0;
                tick();
                inspect_sets();  // Inputs looked like an offer; no pay.
                update_paid = 1'b1;
                inspect_sets();  // Even with pay high, no edge yet.
                tick();
                age[update_set][update_way] = ++stamp;
                if (update_is_hit)
                    ++hit_count;
                else
                    ++fill_count;
                update_paid = 1'b0;
                inspect_sets();
            end
        end

        qualified_query(2'd2, 3'd5);
        for (int masks = 0; masks < 256; ++masks) begin
            bit full;
            full = 1'b1;
            way_valid_mask = 8'(masks);
            for (int w = 0; w < 4; ++w)
                if (way_valid_mask[w] == 2'b00) full = 1'b0;
            check_way(full);
        end

        qualified_query(2'd2, 3'd5);
        for (int masks = 0; masks < 256; ++masks) begin
            way_dirty_mask = 8'(masks);
            check_way(masks == 0);
        end

        for (int part = 0; part < 8; ++part) begin
            qualified_query(2'd1, 3'(part));
            for (int w = 0; w < 4; ++w) begin
                for (int check_part = 0; check_part < 8; ++check_part) begin
                    way_partition = {4{query_partition}};
                    way_partition[w] = 3'(check_part);
                    check_way(check_part == part);
                end
            end
        end
        qualified_query(2'd0, 3'd1);
        query_eligible = 1'b0;
        check_way(1'b0);
        tick();
        inspect_sets();

`ifdef P143_FOUR_STATE
        qualified_query(2'd0, 3'd1);
        query_eligible = 1'bx;
        check_way(1'b0);
        qualified_query(2'd0, 3'd1);
        query_set = 2'b0z;
        check_way(1'b0);
        qualified_query(2'd0, 3'd1);
        fallback_way = 2'bx1;
        check_way(1'b0);
        qualified_query(2'd0, 3'd1);
        way_valid_mask[1] = 2'b1x;
        check_way(1'b0);
        qualified_query(2'd0, 3'd1);
        way_dirty_mask[2] = 2'bz0;
        check_way(1'b0);
        qualified_query(2'd0, 3'd1);
        way_partition[3] = 3'b0x1;
        check_way(1'b0);
        qualified_query(2'd0, 3'd1);
        query_partition = 3'b0x1;
        way_partition = {4{query_partition}};
        check_way(1'b0);
        qualified_query(2'd0, 3'd1);
        reset = 1'bz;
        check_way(1'b0);
        reset = 1'b0;

        update_paid = 1'b1;
        update_is_hit = 1'bx;
        tick();
        inspect_sets();
        update_is_hit = 1'b1;
        update_set = 2'b0z;
        tick();
        inspect_sets();
        update_set = 2'd0;
        update_way = 2'bx1;
        tick();
        inspect_sets();
        update_way = 2'd0;
        update_paid = 1'bz;
        tick();
        inspect_sets();
        update_paid = 1'b0;
`endif

        if (hit_count != 8 || fill_count != 8 || victims_seen != 4'b1111)
            $fatal(1, "missing actual hit, fill or victim coverage");
        $display("PASS l2_clean_full_set_plru checks=%0d paid_hits=%0d paid_fills=%0d victim_mask=%h",
            checks, hit_count, fill_count, victims_seen);
        $finish;
    end
endmodule
