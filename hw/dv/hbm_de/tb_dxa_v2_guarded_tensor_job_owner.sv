// SPDX-License-Identifier: Apache-2.0

// Pin tests use controlled stage responses, not PHY or stock pipeline simulation.
module tb_dxa_v2_guarded_tensor_job_owner;
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;

    logic clk;
    logic reset;
    logic allocation_ready;
    logic window_installed;
    logic import_published;
    logic export_published;
    logic pipeline_protocol_fault;
    logic desc_valid;
    logic desc_ready;
    logic [7:0] desc_source_tag;
    logic [47:0] desc_source_base;
    logic [31:0] desc_source_bytes;
    logic [7:0] desc_compute_tag;
    logic [7:0] desc_export_tag;
    logic import_cmd_valid;
    logic import_cmd_ready;
    logic [7:0] import_cmd_tag;
    logic [47:0] import_cmd_base;
    logic [31:0] import_cmd_bytes;
    logic import_rsp_valid;
    logic import_rsp_ready;
    logic [7:0] import_rsp_tag;
    logic [2:0] import_rsp_status;
    logic compute_cmd_valid;
    logic compute_cmd_ready;
    logic [7:0] compute_cmd_tag;
    logic compute_rsp_valid;
    logic compute_rsp_ready;
    logic [7:0] compute_rsp_tag;
    logic [1:0] compute_rsp_status;
    logic compute_rsp_tile_paid;
    logic [1:0] compute_rsp_tile_status;
    tcu_v2_fp_flags_t compute_rsp_tile_flags;
    logic compute_rsp_tmem_paid;
    tmem_status_e compute_rsp_tmem_status;
    logic [7:0] compute_rsp_write_mask;
    logic export_cmd_valid;
    logic export_cmd_ready;
    logic [7:0] export_cmd_result_tag;
    logic [7:0] export_cmd_tag;
    logic export_result_valid;
    logic export_result_ready;
    logic [7:0] export_result_tag;
    logic [7:0] export_result_source_tag;
    logic [2:0] export_result_status;
    logic export_result_ld_paid;
    tmem_status_e export_result_ld_status;
    logic export_result_ld_ecc_ce;
    logic export_result_ld_ecc_ue;
    logic export_result_axi_b_paid;
    logic [1:0] export_result_axi_bresp;
    logic export_result_window_paid;
    logic [2:0] export_result_window_status;
    logic desc_rsp_valid;
    logic desc_rsp_ready;
    logic [7:0] desc_rsp_source_tag;
    logic [7:0] desc_rsp_compute_tag;
    logic [7:0] desc_rsp_export_tag;
    logic [2:0] desc_rsp_status;
    logic [2:0] desc_rsp_stages_paid;
    logic [2:0] desc_rsp_import_status;
    logic [1:0] desc_rsp_compute_status;
    logic [2:0] desc_rsp_export_status;
    logic descriptor_published;
    logic busy;
    logic parked;
    logic protocol_fault;

    VX_dxa_v2_guarded_tensor_job_owner dut (
        .clk (clk),
        .reset (reset),
        .allocation_ready (allocation_ready),
        .window_installed (window_installed),
        .import_published (import_published),
        .export_published (export_published),
        .pipeline_protocol_fault (pipeline_protocol_fault),
        .desc_valid (desc_valid),
        .desc_ready (desc_ready),
        .desc_source_tag (desc_source_tag),
        .desc_source_base (desc_source_base),
        .desc_source_bytes (desc_source_bytes),
        .desc_compute_tag (desc_compute_tag),
        .desc_export_tag (desc_export_tag),
        .import_cmd_valid (import_cmd_valid),
        .import_cmd_ready (import_cmd_ready),
        .import_cmd_tag (import_cmd_tag),
        .import_cmd_base (import_cmd_base),
        .import_cmd_bytes (import_cmd_bytes),
        .import_rsp_valid (import_rsp_valid),
        .import_rsp_ready (import_rsp_ready),
        .import_rsp_tag (import_rsp_tag),
        .import_rsp_status (import_rsp_status),
        .compute_cmd_valid (compute_cmd_valid),
        .compute_cmd_ready (compute_cmd_ready),
        .compute_cmd_tag (compute_cmd_tag),
        .compute_rsp_valid (compute_rsp_valid),
        .compute_rsp_ready (compute_rsp_ready),
        .compute_rsp_tag (compute_rsp_tag),
        .compute_rsp_status (compute_rsp_status),
        .compute_rsp_tile_paid (compute_rsp_tile_paid),
        .compute_rsp_tile_status (compute_rsp_tile_status),
        .compute_rsp_tile_flags (compute_rsp_tile_flags),
        .compute_rsp_tmem_paid (compute_rsp_tmem_paid),
        .compute_rsp_tmem_status (compute_rsp_tmem_status),
        .compute_rsp_write_mask (compute_rsp_write_mask),
        .export_cmd_valid (export_cmd_valid),
        .export_cmd_ready (export_cmd_ready),
        .export_cmd_result_tag (export_cmd_result_tag),
        .export_cmd_tag (export_cmd_tag),
        .export_result_valid (export_result_valid),
        .export_result_ready (export_result_ready),
        .export_result_tag (export_result_tag),
        .export_result_source_tag (export_result_source_tag),
        .export_result_status (export_result_status),
        .export_result_ld_paid (export_result_ld_paid),
        .export_result_ld_status (export_result_ld_status),
        .export_result_ld_ecc_ce (export_result_ld_ecc_ce),
        .export_result_ld_ecc_ue (export_result_ld_ecc_ue),
        .export_result_axi_b_paid (export_result_axi_b_paid),
        .export_result_axi_bresp (export_result_axi_bresp),
        .export_result_window_paid (export_result_window_paid),
        .export_result_window_status (export_result_window_status),
        .desc_rsp_valid (desc_rsp_valid),
        .desc_rsp_ready (desc_rsp_ready),
        .desc_rsp_source_tag (desc_rsp_source_tag),
        .desc_rsp_compute_tag (desc_rsp_compute_tag),
        .desc_rsp_export_tag (desc_rsp_export_tag),
        .desc_rsp_status (desc_rsp_status),
        .desc_rsp_stages_paid (desc_rsp_stages_paid),
        .desc_rsp_import_status (desc_rsp_import_status),
        .desc_rsp_compute_status (desc_rsp_compute_status),
        .desc_rsp_export_status (desc_rsp_export_status),
        .descriptor_published (descriptor_published),
        .busy (busy),
        .parked (parked),
        .protocol_fault (protocol_fault)
    );

    task automatic clear_inputs();
        allocation_ready = '0;
        window_installed = '0;
        import_published = '0;
        export_published = '0;
        pipeline_protocol_fault = '0;
        desc_valid = '0;
        desc_source_tag = '0;
        desc_source_base = '0;
        desc_source_bytes = '0;
        desc_compute_tag = '0;
        desc_export_tag = '0;
        import_cmd_ready = '0;
        import_rsp_valid = '0;
        import_rsp_tag = '0;
        import_rsp_status = '0;
        compute_cmd_ready = '0;
        compute_rsp_valid = '0;
        compute_rsp_tag = '0;
        compute_rsp_status = '0;
        compute_rsp_tile_paid = '0;
        compute_rsp_tile_status = '0;
        compute_rsp_tile_flags = '0;
        compute_rsp_tmem_paid = '0;
        compute_rsp_tmem_status = TMEM_STATUS_OK;
        compute_rsp_write_mask = '0;
        export_cmd_ready = '0;
        export_result_valid = '0;
        export_result_tag = '0;
        export_result_source_tag = '0;
        export_result_status = '0;
        export_result_ld_paid = '0;
        export_result_ld_status = TMEM_STATUS_OK;
        export_result_ld_ecc_ce = '0;
        export_result_ld_ecc_ue = '0;
        export_result_axi_b_paid = '0;
        export_result_axi_bresp = '0;
        export_result_window_paid = '0;
        export_result_window_status = '0;
        desc_rsp_ready = '0;
    endtask

    localparam logic [7:0] SOURCE=8'h31, COMPUTE=8'h67, EXPORT=8'ha4;
    localparam logic [47:0] FIRST=48'h242;
    int checks, cycles;

    task automatic expect_one(input logic ok, input string reason);
        ++checks;
        if (ok !== 1'b1) $fatal(1, "job owner cycle %0d: %s", cycles, reason);
    endtask

    task automatic tick();
        #1;
        clk = 1;
        #1;
        clk = 0;
        #1;
        ++cycles;
    endtask

    task automatic init();
        reset = 1;
        clear_inputs();
        tick();
        tick();
        reset = 0;
        allocation_ready = 1;
        window_installed = 1;
        tick();
    endtask

    task automatic offer_descriptor();
        desc_source_tag = SOURCE;
        desc_source_base = FIRST;
        desc_source_bytes = 87;
        desc_compute_tag = COMPUTE;
        desc_export_tag = EXPORT;
        desc_valid = 1;
        #1;
        for (int i=0; i<8 && !desc_ready; ++i) tick();
        expect_one(desc_ready && !descriptor_published && !desc_rsp_valid, "outer admission");
        tick();
        // Hold a distinct younger legal descriptor for the remainder of
        // this reset, including beyond payment of the older result.
        desc_source_tag = SOURCE + 8'd1;
        desc_source_base = FIRST + 48'd8;
        desc_compute_tag = COMPUTE + 8'd1;
        desc_export_tag = EXPORT + 8'd1;
        #1;
    endtask

    task automatic pay_import(input logic [2:0] status, input int stall);
        for (int i=0; i<8 && !import_cmd_valid; ++i) tick();
        repeat (stall) begin
            expect_one(import_cmd_valid && import_cmd_tag==SOURCE && import_cmd_base==FIRST
                       && import_cmd_bytes==87 && !desc_ready && !compute_cmd_valid && !export_cmd_valid,
                       "held import identity and no downstream issue");
            tick();
        end
        import_cmd_ready = 1;
        #1;
        expect_one(import_cmd_valid && import_cmd_ready, "import command payment");
        tick();
        import_cmd_ready = 0;
        import_rsp_valid = 1;
        import_rsp_tag = SOURCE;
        import_rsp_status = status;
        #1;
        for (int i=0; i<8 && !import_rsp_ready; ++i) tick();
        expect_one(import_rsp_ready && !compute_cmd_valid && !export_cmd_valid, "actual import result only");
        tick();
        import_rsp_valid = 0;
        import_published = status==0;
        #1;
    endtask

    task automatic pay_compute(input logic [1:0] status, input int stall, input logic late_fault);
        for (int i=0; i<8 && !compute_cmd_valid; ++i) tick();
        for (int i=0; i<stall; ++i) begin
            expect_one(compute_cmd_valid && compute_cmd_tag==COMPUTE && !export_cmd_valid && !desc_ready,
                       "held compute identity and no export");
            tick();
            if (late_fault && i==0) begin
                pipeline_protocol_fault=1;
                #1;
            end
        end
        compute_cmd_ready = 1;
        #1;
        expect_one(compute_cmd_valid && compute_cmd_ready, "actual older held compute command");
        tick();
        compute_cmd_ready = 0;
        compute_rsp_valid = 1;
        compute_rsp_tag = COMPUTE;
        compute_rsp_status = status;
        compute_rsp_tile_paid = 1;
        compute_rsp_tile_status = status==1 ? 2'd1 : 2'd0;
        compute_rsp_tile_flags = '0;
        compute_rsp_tmem_paid = status!=1;
        compute_rsp_tmem_status = status==2 ? TMEM_STATUS_NOT_ALLOCED : TMEM_STATUS_OK;
        compute_rsp_write_mask = status==0 ? 8'hff : '0;
        #1;
        for (int i=0; i<8 && !compute_rsp_ready; ++i) tick();
        expect_one(compute_rsp_ready && !export_cmd_valid, "actual guarded compute retirement");
        tick();
        compute_rsp_valid = 0;
        #1;
    endtask

    task automatic pay_export(input logic media_error, input logic foreign_echo);
        for (int i=0; i<8 && !export_cmd_valid; ++i) tick();
        repeat (3) begin
            expect_one(export_cmd_valid && export_cmd_tag==EXPORT && export_cmd_result_tag==COMPUTE
                       && !desc_rsp_valid && !descriptor_published && !desc_ready,
                       "held export identity echoes compute, not decode tag");
            tick();
        end
        export_cmd_ready = 1;
        #1;
        expect_one(export_cmd_valid && export_cmd_ready, "actual private export command");
        tick();
        export_cmd_ready = 0;
        export_result_valid = 1;
        export_result_tag = EXPORT;
        export_result_source_tag = foreign_echo ? SOURCE : COMPUTE;
        export_result_status = media_error ? 3'd2 : 3'd0;
        export_result_ld_paid = 1;
        export_result_ld_status = TMEM_STATUS_OK;
        export_result_ld_ecc_ce = 0;
        export_result_ld_ecc_ue = 0;
        export_result_axi_b_paid = 1;
        export_result_axi_bresp = media_error ? 2'd2 : 2'd0;
        export_result_window_paid = 1;
        export_result_window_status = media_error ? 3'd5 : 3'd0;
        #1;
        if (foreign_echo) begin
            // A valid without the correct compute echo is not paid debt.
            repeat (4) begin
                expect_one(!export_result_ready && !descriptor_published && !desc_ready,
                           "foreign compute echo does not retire or open admission");
                tick();
            end
        end else begin
            for (int i=0; i<8 && !export_result_ready; ++i) tick();
            expect_one(export_result_ready && !desc_rsp_valid, "actual separate export retirement");
            tick();
            export_result_valid = 0;
            export_published = !media_error;
            #1;
        end
    endtask

    task automatic check_rsp(input logic [2:0] status, mask,
                             input logic [2:0] raw_import, input logic [1:0] raw_compute,
                             input logic [2:0] raw_export, input logic fault_after_offer);
        for (int i=0; i<12 && !desc_rsp_valid; ++i) tick();
        for (int i=0; i<6; ++i) begin
            expect_one(desc_rsp_valid && desc_rsp_source_tag==SOURCE && desc_rsp_compute_tag==COMPUTE
                       && desc_rsp_export_tag==EXPORT && desc_rsp_status==status
                       && desc_rsp_stages_paid==mask && desc_rsp_import_status==raw_import
                       && desc_rsp_compute_status==raw_compute && desc_rsp_export_status==raw_export
                       && !descriptor_published && !desc_ready && !import_cmd_valid
                       && !compute_cmd_valid && !export_cmd_valid,
                       "stable held terminal, real per-stage mask, no younger or repeated command");
            tick();
            if (fault_after_offer && i==0) begin
                pipeline_protocol_fault=1;
                #1;
            end
        end
        desc_rsp_ready = 1;
        #1;
        expect_one(desc_rsp_valid && !descriptor_published, "outer response pays before host admission");
        tick();
        desc_rsp_ready = 0;
        repeat (3) begin
            expect_one(!desc_rsp_valid && !desc_ready && !import_cmd_valid && !compute_cmd_valid
                       && !export_cmd_valid, "one job and one receipt per coordinated reset");
            expect_one(descriptor_published==((status==0)&&!fault_after_offer),
                       "only paid clean correlated success grants host permission");
            tick();
        end
    endtask

    initial begin
        clk=0;
        checks=0;
        cycles=0;
        init(); offer_descriptor(); pay_import(0,3); pay_compute(0,3,0); pay_export(0,0);
        check_rsp(0,7,0,0,0,0);
        expect_one(!busy && !parked && !protocol_fault, "normal final idle result");
        init(); offer_descriptor(); pay_import(1,2);
        check_rsp(1,1,1,0,0,0);
        init(); offer_descriptor(); pay_import(0,2); pay_compute(2,2,0);
        check_rsp(2,3,0,2,0,0);
        init(); offer_descriptor(); pay_import(0,2); pay_compute(0,2,0); pay_export(1,0);
        check_rsp(3,7,0,0,2,0);
        init(); offer_descriptor(); pay_import(0,2); pay_compute(0,3,1);
        check_rsp(4,3,0,0,0,0);
        expect_one(protocol_fault && parked, "late fault suppresses only new unowned stage");
        init(); offer_descriptor(); pay_import(0,2); pay_compute(0,2,0); pay_export(0,1);
        expect_one(protocol_fault && parked && !desc_rsp_valid, "foreign receipt leaves genuine debt outstanding");
        init(); offer_descriptor(); pay_import(0,2); pay_compute(0,2,0); pay_export(0,0);
        check_rsp(0,7,0,0,0,1);
        expect_one(protocol_fault && parked, "late fault cannot rewrite held success or publish host");
        $display("PASS p148_tensor_job_owner_boundary scenarios=7 checks=%0d cycles=%0d", checks, cycles);
        $finish;
    end
endmodule
