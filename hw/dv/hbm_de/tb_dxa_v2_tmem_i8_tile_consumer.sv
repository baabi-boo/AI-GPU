// SPDX-License-Identifier: Apache-2.0

// Private boundary fixture: the driver models the dedicated LD and array
// terminal pins. It does not prove TMEM data, ECC hardware, or arithmetic.
module tb_dxa_v2_tmem_i8_tile_consumer;
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;

    logic clk, reset, published, import_protocol_fault;
    logic cmd_valid, cmd_ready;
    logic [7:0] cmd_desc_id;
    logic rsp_valid, rsp_ready, rsp_ld_paid, rsp_ld_ecc_ce, rsp_ld_ecc_ue;
    logic [7:0] rsp_desc_id;
    logic [1:0] rsp_status;
    logic [3:0][3:0][31:0] rsp_d_tile;
    tcu_v2_fp_flags_t rsp_flags;
    tmem_status_e rsp_ld_status;
    logic busy, parked, protocol_fault;
    logic ld_terminal_allow, array_terminal_allow;

    logic ld_valid, ld_ready, ld_rsp_valid, ld_rsp_ready, ld_rsp_last;
    logic [7:0] ld_tag, ld_rsp_tag, ld_rsp_lane_mask;
    logic [6:0] ld_row;
    logic [8:0] ld_col;
    tmem_status_e ld_rsp_status;
    logic [7:0][63:0] ld_rsp_data;
    logic ld_rsp_ecc_ce, ld_rsp_ecc_ue;

    logic uop_valid, uop_ready;
    tcu_v2_uop_t uop_in;
    logic [3:0][255:0] a_tile_in, b_tile_in;
    logic [3:0][7:0] scale_a_in, scale_b_in;
    logic [3:0][3:0][31:0] c_tile_in, d_tile_out;
    logic [3:0][31:0] bias_in;
    logic out_valid, out_ready;
    logic [7:0] out_desc_id;
    tcu_v2_fp_flags_t flags_out;

    VX_dxa_v2_tmem_i8_tile_consumer u_dut (.*);

    localparam tcu_v2_fp_flags_t NATIVE_FLAGS =
        '{nv: 1'b0, dz: 1'b0, of: 1'b1, uf: 1'b0, nx: 1'b1};

    int unsigned checks, cycles, scenarios;
    int unsigned n_cmd, n_load, n_ld_result, n_uop, n_array, n_rsp;

    task automatic require_true(input logic ok, input string desc);
        if (ok !== 1'b1)
            $fatal(1, "P145 consumer case=%0d cycle=%0d: %s", scenarios + 1, cycles, desc);
        checks++;
    endtask

    task automatic tick;
        #1;
        if (!reset) begin
            if (cmd_valid && cmd_ready) n_cmd++;
            if (ld_valid && ld_ready) n_load++;
            if (ld_rsp_valid && ld_rsp_ready) n_ld_result++;
            if (uop_valid && uop_ready) n_uop++;
            if (out_valid && out_ready) n_array++;
            if (rsp_valid && rsp_ready) n_rsp++;
        end
        cycles++;
        clk = 1;
        #1;
        clk = 0;
    endtask

    task automatic expect_edges(input int unsigned loads, ld_results, uops, arrays, results);
        require_true(n_cmd == 1 && n_load == loads && n_ld_result == ld_results
            && n_uop == uops && n_array == arrays && n_rsp == results,
            $sformatf("unexpected paid edges cmd/ld/LR/uop/array/rsp=%0d/%0d/%0d/%0d/%0d/%0d",
                n_cmd, n_load, n_ld_result, n_uop, n_array, n_rsp));
    endtask

    function automatic logic [7:0] source_byte(input int lane, input int k);
        return 8'(lane * 37 + k * 11 + 3);
    endfunction

    function automatic logic [31:0] native_cell(input int r, input int c);
        return 32'hdabc019d ^ 32'(r * 1027 + c * 73);
    endfunction

    function automatic tcu_v2_uop_t expected_uop(input logic [7:0] id);
        return '{desc_id: id, step_m: 4'd0, step_n: 4'd0, step_k: 8'd0,
            fmt_a: TCU_V2_FMT_INT8, fmt_b: TCU_V2_FMT_INT8, fmt_d: TCU_V2_FMT_I32,
            scale_fmt: TCU_V2_SCALE_NONE, rm: TCU_V2_RM_RNE, act: TCU_V2_ACT_NONE,
            is_first_k: 1'b1, is_last_k: 1'b1,
            accum_en: 1'b0, bias_en: 1'b0, sparse_en: 1'b0, int_saturate: 1'b0,
            clamp_min_fp32: 32'd0, clamp_max_fp32: 32'd0};
    endfunction

    task automatic begin_case(input logic [7:0] id, input bit hold_ld);
        reset = 1;
        published = 0;
        import_protocol_fault = 0;
        cmd_valid = 0;
        cmd_desc_id = id;
        rsp_ready = 0;
        ld_terminal_allow = 0;
        array_terminal_allow = 0;
        ld_ready = !hold_ld;
        ld_rsp_valid = 0;
        ld_rsp_tag = '0;
        ld_rsp_last = 0;
        ld_rsp_data = '0;
        ld_rsp_status = TMEM_STATUS_OK;
        ld_rsp_lane_mask = '0;
        ld_rsp_ecc_ce = 0;
        ld_rsp_ecc_ue = 0;
        uop_ready = 0;
        out_valid = 0;
        out_desc_id = '0;
        d_tile_out = '0;
        flags_out = '0;
        n_cmd = 0; n_load = 0; n_ld_result = 0;
        n_uop = 0; n_array = 0; n_rsp = 0;
        repeat (2) tick();
        reset = 0;
        cmd_valid = 1;
        #1;
        require_true(!cmd_ready && !ld_valid && !uop_valid && !rsp_valid
            && !busy && !parked && !protocol_fault, "cold valid offered before publication");
        tick();
        require_true(n_cmd == 0, "cold pending compute paid");
        published = 1;
        #1;
        require_true(cmd_ready && !ld_valid, "compute admission not distinct from real LD offer");
        tick();
        cmd_valid = 0;
        #1;
        require_true(busy && ld_valid && ld_tag == id && ld_row == 7'd3 && ld_col == 9'd0
            && !cmd_ready && !rsp_valid && !protocol_fault,
            "genuine owned LD descriptor does not match the accepted compute");
    endtask

    task automatic offer_ld_result(input logic [7:0] tag, input bit last);
        ld_rsp_valid = 1;
        ld_rsp_tag = tag;
        ld_rsp_last = last;
        ld_rsp_lane_mask = 8'hff;
        for (int l = 0; l < 8; ++l)
            for (int k = 0; k < 8; ++k)
                ld_rsp_data[l][8*k +: 8] = source_byte(l, k);
    endtask

    task automatic expect_rsp(input logic [7:0] id, input logic [1:0] status,
        input tmem_status_e ld_status, input bit ue);
        require_true(rsp_valid && rsp_desc_id == id && rsp_status == status
            && rsp_ld_paid && rsp_ld_status == ld_status && !rsp_ld_ecc_ce && rsp_ld_ecc_ue == ue,
            "public identity or true paid LD details differ");
        require_true(!ld_valid && !ld_rsp_ready && !uop_valid && !out_ready && !cmd_ready,
            "held result left an unrelated admission or terminal open");
        if (status != 0)
            require_true(rsp_d_tile == '0 && rsp_flags == '0,
                "failed transaction exposed an array value or flags");
    endtask

    task automatic pay_public_and_refuse_second(input logic [7:0] id);
        rsp_ready = 1;
        #1;
        require_true(rsp_valid, "old held result failed to remain valid on actual payment");
        tick();
        rsp_ready = 0;
        cmd_desc_id = id + 8'd1;
        cmd_valid = 1;
        #1;
        require_true(!rsp_valid && !cmd_ready && !ld_valid && !uop_valid,
            "one-shot consumer reused a paid compute");
        tick();
    endtask

    task automatic owned_ld_failure(input logic [7:0] id, input bit malformed_mask);
        begin_case(id, 0);
        tick();
        offer_ld_result(id, 1);
        ld_rsp_status = malformed_mask ? TMEM_STATUS_OK : TMEM_STATUS_ECC_UE;
        ld_rsp_ecc_ue = !malformed_mask;
        if (malformed_mask) ld_rsp_lane_mask = 8'h7f;
        #1;
        require_true(!ld_rsp_ready && !uop_valid && !rsp_valid
            && protocol_fault == malformed_mask, "held owned UE or malformed payload misclassified");
        repeat (2) tick();
        expect_edges(1, 0, 0, 0, 0);
        ld_terminal_allow = 1;
        #1;
        require_true(ld_rsp_ready && !rsp_valid, "owned final LD not paid on its separate edge");
        tick();
        ld_rsp_valid = 0;
        #1;
        expect_rsp(id, malformed_mask ? 2'd2 : 2'd1, ld_rsp_status, !malformed_mask);
        require_true(parked && protocol_fault == malformed_mask,
            "typed LD failure incorrectly promoted to (or hidden as) a protocol fault");
        repeat (2) tick();
        expect_rsp(id, malformed_mask ? 2'd2 : 2'd1, ld_rsp_status, !malformed_mask);
        pay_public_and_refuse_second(id);
        expect_edges(1, 1, 0, 0, 1);
        scenarios++;
    endtask

    task automatic wrong_ld_head(input logic [7:0] id, input bit use_foreign);
        begin_case(id, 0);
        tick();
        offer_ld_result(use_foreign ? (id ^ 8'h80) : id, use_foreign);
        ld_terminal_allow = 1;
        repeat (4) begin
            #1;
            require_true(!ld_rsp_ready && !uop_valid && !rsp_valid && busy
                && parked && protocol_fault, "foreign tag or non-final head falsely spent the old LD");
            tick();
        end
        expect_edges(1, 0, 0, 0, 0);
        // No producer withdrawal: the unchanged invalid head stays through reset.
        scenarios++;
    endtask

    task automatic early_exact_ld_head(input logic [7:0] id);
        begin_case(id, 1);
        require_true(ld_valid && !ld_ready, "old LD never offered with actual backpressure");
        tick();
        offer_ld_result(id, 1);
        ld_terminal_allow = 1;
        #1;
        require_true(ld_valid && !ld_rsp_ready && protocol_fault,
            "premature exact head revoked the already offered LD or paid it too early");
        tick();
        ld_ready = 1;
        #1;
        require_true(ld_valid && ld_tag == id && ld_row == 7'd3 && ld_col == 9'd0
            && !ld_rsp_ready, "old held LD changed identity");
        tick();
        repeat (4) begin
            #1;
            require_true(!ld_valid && !ld_rsp_ready && !rsp_valid && !uop_valid && parked
                && protocol_fault, "same exact premature head was requalified after actual LD payment");
            tick();
        end
        expect_edges(1, 0, 0, 0, 0);
        scenarios++;
    endtask

    task automatic expect_uop(input logic [7:0] id);
        require_true(uop_valid && (uop_in === expected_uop(id)) && scale_a_in == '0
            && scale_b_in == '0 && c_tile_in == '0 && bias_in == '0,
            "offered full uop changed operation, descriptor, or zero side operands");
        for (int i = 0; i < 4; ++i)
            for (int k = 0; k < 8; ++k) begin
                require_true(a_tile_in[i][32*k +: 32] === {24'd0, source_byte(i, k)},
                    "A must use LD lane i, eight little-endian signed low bytes");
                require_true(b_tile_in[i][32*k +: 32] === {24'd0, source_byte(i+4, k)},
                    "B must use LD lane i+4, eight little-endian signed low bytes");
            end
    endtask

    task automatic good_ld_then_array(input logic [7:0] id, input bit fault_before_array);
        begin_case(id, 0);
        tick();
        offer_ld_result(id, 1);
        repeat (2) begin
            #1;
            require_true(!ld_rsp_ready && !uop_valid && !rsp_valid && !protocol_fault,
                "captured the true LD offer without its capacity permit");
            tick();
        end
        ld_terminal_allow = 1;
        #1;
        require_true(ld_rsp_ready && !uop_valid, "uop offered on unpaid LD edge");
        tick();
        ld_rsp_valid = 0;
        ld_rsp_data = ~ld_rsp_data; // Poison idle live bus after the real debit.
        #1;
        expect_uop(id);
        require_true(!uop_ready && !protocol_fault, "uop not genuinely stalled before challenge");
        tick();
        if (fault_before_array) begin
            published = 0;
            import_protocol_fault = 1;
        end
        repeat (2) begin
            #1;
            expect_uop(id);
            require_true(protocol_fault == fault_before_array
                && !rsp_valid && !out_ready, "late fault withdrew an old uop or created a result");
            tick();
        end
        uop_ready = 1;
        #1;
        expect_uop(id);
        tick();
        expect_edges(1, 1, 1, 0, 0);
        uop_ready = 0;
        out_desc_id = id;
        out_valid = 1;
        flags_out = NATIVE_FLAGS;
        for (int r = 0; r < 4; ++r)
            for (int c = 0; c < 4; ++c)
                d_tile_out[r][c] = native_cell(r, c);
        repeat (3) begin
            #1;
            require_true(!out_ready && !uop_valid && !rsp_valid
                && protocol_fault == fault_before_array, "held modeled array return paid without permit");
            tick();
        end
        array_terminal_allow = 1;
        #1;
        require_true(out_ready && !rsp_valid, "old genuine owned array return not permitted to drain");
        tick();
        out_valid = 0;
        d_tile_out = ~d_tile_out;
        flags_out = '0;
        #1;
        expect_rsp(id, fault_before_array ? 2'd2 : 2'd0, TMEM_STATUS_OK, 0);
        require_true(protocol_fault == fault_before_array,
            "independent late fault incorrectly changed the real retirement decision");
        // Once the public result was genuinely offered, later quarantine
        // cannot rewrite it; a failure before array pay is different.
        published = 0;
        import_protocol_fault = 1;
        repeat (3) begin
            #1;
            expect_rsp(id, fault_before_array ? 2'd2 : 2'd0, TMEM_STATUS_OK, 0);
            require_true(parked && protocol_fault, "current late fault not visible as diagnostic");
            if (!fault_before_array) begin
                require_true(rsp_flags == NATIVE_FLAGS, "older good held flags were rewritten");
                for (int r = 0; r < 4; ++r)
                    for (int c = 0; c < 4; ++c)
                        require_true(rsp_d_tile[r][c] == native_cell(r, c),
                            "older good held tile was rewritten");
            end
            tick();
        end
        pay_public_and_refuse_second(id);
        expect_edges(1, 1, 1, 1, 1);
        scenarios++;
    endtask

    initial begin
        clk = 0;
        checks = 0;
        cycles = 0;
        scenarios = 0;
        owned_ld_failure(8'h81, 0);
        owned_ld_failure(8'h92, 1);
        wrong_ld_head(8'ha3, 1);
        wrong_ld_head(8'hb4, 0);
        early_exact_ld_head(8'hc5);
        good_ld_then_array(8'hd6, 1);
        good_ld_then_array(8'he7, 0);
        $display("PASS p145_tmem_i8_tile_consumer scenarios=%0d checks=%0d cycles=%0d",
            scenarios, checks, cycles);
        $finish;
    end
endmodule
