// SPDX-License-Identifier: Apache-2.0

module tb_l2_clean_demand_repair_admit;
    logic demand_read_qualified, dec_valid, dec_ce, dec_ue, selected_dirty;
    logic [7:0] dec_ce_word_mask;
    wire repair_admit;
    wire [7:0] repair_word_mask;

    VX_l2_clean_demand_repair_admit u_dut (
        .demand_read_qualified, .dec_valid, .dec_ce, .dec_ue, .dec_ce_word_mask,
        .selected_dirty, .repair_admit, .repair_word_mask
    );

    function automatic logic [8:0] reference_result(
        input logic [4:0] flags, input logic [7:0] mask
    );
        int corrected_words;
        corrected_words = 0;
        case (flags)
            5'b11100: begin
                for (int word_index = 0; word_index < 8; ++word_index) begin
                    case (mask[word_index])
                        1'b0: ;
                        1'b1: ++corrected_words;
                        default: return 9'd0;
                    endcase
                end
                if (corrected_words != 0)
                    return {1'b1, mask};
            end
            default: ;
        endcase
        return 9'd0;
    endfunction

    task automatic check_case(input logic [4:0] flags, input logic [7:0] mask, output bit accepted);
        logic [8:0] expected;
        {demand_read_qualified, dec_valid, dec_ce, dec_ue, selected_dirty} = flags;
        dec_ce_word_mask = mask;
        expected = reference_result(flags, mask);
        #1;
        if ({repair_admit, repair_word_mask} !== expected)
            $fatal(1, "qual,valid,ce,ue,dirty=%b mask=%b got=%b%08b expected=%b",
                flags, mask, repair_admit, repair_word_mask, expected);
        accepted = repair_admit;
    endtask

`ifdef P142_FOUR_STATE
`ifdef VERILATOR
    initial $fatal(1, "P142_FOUR_STATE requires a true four-state runtime");
`endif

    function automatic logic four_symbol(input logic [1:0] code);
        case (code)
            2'd0: return 1'b0;
            2'd1: return 1'b1;
            2'd2: return 1'bx;
            default: return 1'bz;
        endcase
    endfunction

    function automatic logic [7:0] sample_mask(input int sample);
        case (sample)
            0: return 8'h00;
            1: return 8'h01;
            2: return 8'h80;
            3: return 8'hff;
            4: return 8'h5a;
            5: return 8'b1000_00x1;
            default: return 8'b010z_0000;
        endcase
    endfunction
`endif

    initial begin : test_admission
        int binary_count, binary_admit, four_mask_count, four_mask_admit, four_flags_count, four_flags_admit;
        bit accepted;

        binary_count = 0;
        binary_admit = 0;
        four_mask_count = 0;
        four_mask_admit = 0;
        four_flags_count = 0;
        four_flags_admit = 0;

        for (int flag_code = 0; flag_code < 32; ++flag_code) begin
            for (int mask_code = 0; mask_code < 256; ++mask_code) begin
                check_case(5'(flag_code), 8'(mask_code), accepted);
                ++binary_count;
                if (accepted)
                    ++binary_admit;
            end
        end
        if (binary_count != 8192 || binary_admit != 255)
            $fatal(1, "incomplete binary coverage");

`ifdef P142_FOUR_STATE
        for (int code = 0; code < 65536; ++code) begin
            logic [7:0] mask;
            for (int w = 0; w < 8; ++w)
                mask[w] = four_symbol(2'(code >> (2*w)));
            check_case(5'b11100, mask, accepted);
            ++four_mask_count;
            if (accepted)
                ++four_mask_admit;
        end
        for (int code = 0; code < 1024; ++code) begin
            logic [4:0] flags;
            for (int i = 0; i < 5; ++i)
                flags[i] = four_symbol(2'(code >> (2*i)));
            for (int sample = 0; sample < 7; ++sample) begin
                check_case(flags, sample_mask(sample), accepted);
                ++four_flags_count;
                if (accepted)
                    ++four_flags_admit;
            end
        end
        if (four_mask_count != 65536 || four_mask_admit != 255
            || four_flags_count != 7168 || four_flags_admit != 4)
            $fatal(1, "incomplete four-state bank qualifier coverage");
`endif

        $display("PASS l2_clean_demand_repair_admit binary=%0d binary_admit=%0d four_mask=%0d four_mask_admit=%0d four_flags=%0d four_flags_admit=%0d",
            binary_count, binary_admit, four_mask_count, four_mask_admit,
            four_flags_count, four_flags_admit);
        $finish;
    end
endmodule
