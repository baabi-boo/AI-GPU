// SPDX-License-Identifier: Apache-2.0
module tb_second_cold_import_admission;
    logic clk, reset, independent_fault, first_import_take;
    logic [31:0] first_epoch;
    logic [7:0] first_tag;
    logic second_boot_lifetime, second_lease_confirmed, allocation_live, import_route_idle;
    logic [31:0] confirmed_boot_id, confirmed_prepare_id;
    logic desc_valid, desc_crc_present, job_ready;
    logic [31:0] desc_epoch, desc_bytes, desc_crc;
    logic [7:0] desc_tag;
    logic [47:0] desc_base;
    logic [1:0] desc_codec;
    wire desc_ready, job_valid, job_crc_present, protocol_fault;
    wire [31:0] job_epoch, job_bytes, job_prepare_id, job_crc;
    wire [7:0] job_tag;
    wire [47:0] job_base;
    wire [1:0] job_codec;
    int checks = 0;
    int takes = 0;

    VX_dxa_v2_second_cold_import_admission dut (.*);

    always @(posedge clk) begin
        if (reset === 1'b1)
            takes <= 0;
        else if (job_valid === 1'b1)
            takes <= takes + 1;
    end

    task automatic ck(input logic ok, input string why);
        checks++;
        if (ok !== 1'b1)
            $fatal(1, "%s", why);
    endtask

    task automatic step;
        #1; clk = 1'b1;
        #1; clk = 1'b0;
        #1;
    endtask

    task automatic fresh;
        clk=0; reset=1; independent_fault=0; first_import_take=0;
        first_epoch=32'h107; first_tag=8'h1c;
        second_boot_lifetime=0; second_lease_confirmed=0; allocation_live=0; import_route_idle=0;
        confirmed_boot_id=32'h108; confirmed_prepare_id=32'h200;
        desc_valid=0; job_ready=0; desc_epoch=32'h108; desc_tag=8'h40;
        desc_bytes=32'hc0; desc_base=48'h240; desc_codec=0; desc_crc_present=0; desc_crc='x;
        step();
        ck({desc_ready,job_valid,protocol_fault} === '0, "reset is quiet");
        reset=0;
    endtask

    task automatic paid_first;
        first_import_take=1;
        step();
        first_import_take=0;
    endtask

    task automatic open_new_lease;
        second_boot_lifetime=1;
        second_lease_confirmed=1;
        allocation_live=1;
        step();
    endtask

    task automatic reject(input int which);
        fresh();
        paid_first();
        open_new_lease();
        job_ready=1; import_route_idle=1; desc_valid=1;
        case (which)
            0: desc_epoch=32'h107;
            1: desc_tag=first_tag;
            2: desc_tag=first_tag ^ 8'h80;
            3: desc_base=48'h23f;
            4: desc_bytes=32'hc1;
            5: desc_bytes=0;
            6: desc_base='1;
            7: desc_tag='x;
            8: desc_crc_present=1;
            9: desc_codec=2'd1;
            10: begin desc_codec=2'd2; desc_crc_present=1; desc_crc='x; end
            11: desc_codec=2'd3;
            12: desc_valid=1'bx;
            13: confirmed_prepare_id=32'h201;
            14: allocation_live=1'b0;
            15: independent_fault=1'bx;
            default: confirmed_boot_id=32'h109;
        endcase
        #1;
        ck(!job_valid && !desc_ready, "bad descriptor or lease cannot be accepted");
        step();
        ck(protocol_fault && takes==0 && !job_valid, "failure must be sticky without a take");
        desc_valid=0; desc_epoch=32'h108; desc_tag=8'h40;
        #1;
        ck(!desc_ready && protocol_fault, "repaired live pins cannot revive a faulted authority");
    endtask

    initial begin
        fresh();
        desc_valid=1; job_ready=1; import_route_idle=1;
        #1; ck(!desc_ready && !job_valid, "first boot is not second authority");
        paid_first();
        second_boot_lifetime=1;
        allocation_live=1;
        step();
        ck(!desc_ready && !job_valid && !protocol_fault, "second boot alone is not a paid lease");
        import_route_idle=0; job_ready=0;
        open_new_lease();
        ck(!desc_ready && !job_valid, "closed route and stalled consumer block joint take");
        import_route_idle=1; #1;
        ck(!desc_ready && !job_valid && job_epoch==desc_epoch && job_prepare_id==32'h200,
            "held descriptor metadata must not depend on lower ready");
        job_ready=1; #1;
        ck(desc_ready && job_valid && job_bytes==32'hc0 && job_base==48'h240
            && job_tag==8'h40 && job_codec==0 && job_crc_present==0 && job_crc==0,
            "exact gzip identity and half-open range take together");
        step();
        ck(takes==1 && !desc_ready && !job_valid, "held duplicate must not spend a second job");
        desc_valid=0; step();
        desc_valid=1; step();
        ck(takes==1 && !desc_ready && !job_valid, "reoffer remains excluded after payment");

        fresh(); paid_first(); open_new_lease();
        desc_codec=2'd1; desc_crc_present=1; desc_crc=32'h89abcdef; desc_valid=1;
        desc_base=48'h2ff; desc_bytes=1; import_route_idle=1;
        reset=1'bx; job_ready=1; #1;
        ck(!desc_ready && !job_valid, "unknown reset must not admit work");
        reset=0; #1;
        ck(job_valid && job_crc==32'h89abcdef && job_crc_present && job_codec==2'd1,
            "raw expected CRC and end-exclusive boundary preserved");
        step();
        ck(takes==1, "valid last aperture byte paid");

        fresh(); open_new_lease();
        ck(protocol_fault && !desc_ready, "unexpected lease before first admission is not authority");
        fresh(); paid_first(); confirmed_boot_id=first_epoch; open_new_lease();
        ck(protocol_fault && !desc_ready, "recycled boot identity is rejected at the lease boundary");
        fresh(); paid_first(); confirmed_prepare_id='x; open_new_lease();
        ck(protocol_fault && !desc_ready, "unknown allocator identity is rejected at the lease boundary");

        for (int mode=0; mode<17; ++mode)
            reject(mode);
        $display("P235_SECOND_IMPORT_ADMISSION_PASS checks=%0d", checks);
        $finish;
    end
endmodule
