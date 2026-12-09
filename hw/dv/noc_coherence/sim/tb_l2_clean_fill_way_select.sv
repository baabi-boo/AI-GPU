// SPDX-License-Identifier: Apache-2.0

module tb_l2_clean_fill_way_select;
    logic [1:0] preferred_way;
    logic [3:0] ways_live;
    logic [1:0] preferred_dirty;
    wire [1:0] selected_way;

    VX_l2_clean_fill_way_select u_dut (
        .preferred_way, .ways_live, .preferred_dirty, .selected_way
    );

    // A separate oracle for binary inputs, with an explicit priority table.
    function automatic logic [1:0] binary_reference(
        input logic [1:0] preferred,
        input logic [3:0] occupied,
        input logic [1:0] dirty
    );
        if (dirty != 2'b00 || !occupied[preferred])
            return preferred;
        casez (~occupied)
            4'b???1: return 2'd0;
            4'b??10: return 2'd1;
            4'b?100: return 2'd2;
            4'b1000: return 2'd3;
            default: return preferred;
        endcase
    endfunction

`ifdef P141_FOUR_STATE
`ifdef VERILATOR
    initial $fatal(1, "P141_FOUR_STATE requires a true four-state runtime");
`endif

    function automatic logic four_symbol(input logic [1:0] code);
        case (code)
            2'd0: return 1'b0;
            2'd1: return 1'b1;
            2'd2: return 1'bx;
            default: return 1'bz;
        endcase
    endfunction

    // Independently enumerate consistent binary occupancies. Only a
    // unanimous redirect can displace a known live, clean preferred way.
    function automatic logic [1:0] four_reference(
        input logic [1:0] preferred,
        input logic [3:0] occupied,
        input logic [1:0] dirty
    );
        logic [1:0] first_result, candidate_result;
        bit any_result, disagreement, compatible;
        if ((^preferred) === 1'bx || dirty !== 2'b00)
            return preferred;
        first_result = preferred;
        any_result = 1'b0;
        disagreement = 1'b0;
        for (int candidate = 0; candidate < 16; ++candidate) begin
            compatible = 1'b1;
            for (int way = 0; way < 4; ++way) begin
                case (occupied[way])
                    1'b0, 1'b1: if (occupied[way] != candidate[way]) compatible = 1'b0;
                    default: ;
                endcase
            end
            if (compatible) begin
                candidate_result = binary_reference(preferred, 4'(candidate), 2'b00);
                if (any_result && first_result != candidate_result)
                    disagreement = 1'b1;
                if (!any_result)
                    first_result = candidate_result;
                any_result = 1'b1;
            end
        end
        return disagreement ? preferred : first_result;
    endfunction
`endif

    initial begin : check_way_selection
        int known_count, dirty_count, vacant_count, full_count, redirect_count, four_count;
        logic [1:0] expected;

        known_count = 0;
        dirty_count = 0;
        vacant_count = 0;
        full_count = 0;
        redirect_count = 0;
        four_count = 0;

        for (int pref = 0; pref < 4; ++pref) begin
            for (int occupied = 0; occupied < 16; ++occupied) begin
                for (int dirty = 0; dirty < 4; ++dirty) begin
                    preferred_way = 2'(pref);
                    ways_live = 4'(occupied);
                    preferred_dirty = 2'(dirty);
                    expected = binary_reference(preferred_way, ways_live, preferred_dirty);
                    #1;
                    if (selected_way !== expected)
                        $fatal(1, "known pref=%b live=%b dirty=%b got=%b expected=%b",
                            preferred_way, ways_live, preferred_dirty, selected_way, expected);
                    ++known_count;
                    if (preferred_dirty != 2'b00)
                        ++dirty_count;
                    else if (!ways_live[preferred_way])
                        ++vacant_count;
                    else if (&ways_live)
                        ++full_count;
                    else
                        ++redirect_count;
                end
            end
        end
        if (known_count != 256 || dirty_count != 192 || vacant_count != 32
            || full_count != 4 || redirect_count != 28)
            $fatal(1, "incomplete known Cartesian coverage");

`ifdef P141_FOUR_STATE
        for (int pref = 0; pref < 16; ++pref) begin
            for (int occupied = 0; occupied < 256; ++occupied) begin
                for (int dirty = 0; dirty < 16; ++dirty) begin
                    for (int w = 0; w < 2; ++w) begin
                        preferred_way[w] = four_symbol(2'(pref >> (2*w)));
                        preferred_dirty[w] = four_symbol(2'(dirty >> (2*w)));
                    end
                    for (int w = 0; w < 4; ++w)
                        ways_live[w] = four_symbol(2'(occupied >> (2*w)));
                    expected = four_reference(preferred_way, ways_live, preferred_dirty);
                    #1;
                    if (selected_way !== expected)
                        $fatal(1, "four-state pref=%b live=%b dirty=%b got=%b expected=%b",
                            preferred_way, ways_live, preferred_dirty, selected_way, expected);
                    ++four_count;
                end
            end
        end
        if (four_count != 65536)
            $fatal(1, "incomplete four-state Cartesian coverage");
`endif
        $display("PASS l2_clean_fill_way_select known=%0d dirty=%0d vacant=%0d full=%0d redirect=%0d four_state=%0d",
            known_count, dirty_count, vacant_count, full_count, redirect_count, four_count);
        $finish;
    end
endmodule
