// SPDX-License-Identifier: Apache-2.0

module tb_guarded_cold_import_gate;
    logic clk=0, reset=1;
    logic source_open=0, source_protocol_fault=0;
    logic boot_rsp_valid=0, boot_rsp_ready=0;
    logic [31:0] boot_rsp_id=32'hb2170010;
    logic [3:0] boot_rsp_status=0;
    logic [7:0] boot_rsp_committed_beats=3, boot_rsp_verified_beats=3;
    logic boot_rsp_fault_addr_valid=0;
    logic import_valid=0;
    wire import_ready;
    logic [7:0] import_tag=8'hc7;
    logic [31:0] import_epoch=32'hb2170010, import_bytes=151;
    logic [47:0] import_base=48'h25f;
    wire job_valid, identity_fault;
    logic job_ready=0;
    wire [7:0] job_tag;
    wire [31:0] job_epoch, job_bytes, job_window_base, job_window_end;
    wire [47:0] job_base;

    VX_dxa_v2_guarded_cold_import_gate dut (.*);
    int checks=0, cases=0, imports=0;
    task automatic check(input bit ok,input string label);
        checks++;
        if(!ok) $fatal(1,"%s",label);
    endtask
    task automatic tick;
        #1;
        if(!reset && job_valid && job_ready) imports++;
        clk=1; #1; clk=0; #1;
    endtask
    task automatic no_job(input string label);
        check(!job_valid && !import_ready,label);
    endtask
    task automatic clean;
        cases++;
        reset=1; source_open=0; source_protocol_fault=0; boot_rsp_valid=0; boot_rsp_ready=0;
        boot_rsp_id=32'hb2170010; boot_rsp_status=0; boot_rsp_committed_beats=3;
        boot_rsp_verified_beats=3; boot_rsp_fault_addr_valid=0;
        import_valid=1; job_ready=1; import_tag=8'hc7;
        import_epoch=32'hb2170010; import_bytes=151; import_base=48'h25f;
        imports=0; tick(); reset=0; tick();
        no_job("allocated source was assumed before boot");
        check(!identity_fault,"cold legal held job was treated as malformed");
    endtask
    task automatic paying_boot;
        boot_rsp_valid=1; boot_rsp_ready=1; tick();
        boot_rsp_valid=0; boot_rsp_ready=0; #1;
    endtask

    initial begin
        clean();
        boot_rsp_valid=1;
        repeat(4) begin
            tick(); no_job("held boot reply was treated as paid");
        end
        paying_boot();
        no_job("paid boot reply bypassed the later source-open approval");
        job_ready=0; source_open=1; tick();
        check(!job_valid && !import_ready && job_tag==8'hc7 && job_epoch==32'hb2170010 &&
              job_base==48'h25f && job_bytes==151,"metadata depends on downstream ready");
        job_ready=1; #1;
        check(job_valid && import_ready && job_window_base==32'h240 &&
              job_window_end==32'h300 && !identity_fault,"paid original owner and exact aperture disagreed");
        tick(); no_job("same original request was accepted twice");
        check(imports==1,"wrong stock import ownership count");

        clean();
        boot_rsp_status=3; boot_rsp_verified_beats=2; boot_rsp_fault_addr_valid=1;
        paying_boot(); no_job("a real boot failure became new admission");
        check(!identity_fault,"typed boot failure was relabeled as protocol");
        source_open=1; tick();
        check(!job_valid && identity_fault,"unsupported open did not fault after failed boot");

        clean(); boot_rsp_verified_beats=2; paying_boot();
        check(identity_fault && !job_valid,"malformed success was accepted as an owner");

        clean(); paying_boot(); import_base=48'h00010000025f; source_open=1; tick();
        check(identity_fault && !job_valid && imports==0,"upper address alias escaped the full-width bound");

        clean(); paying_boot(); import_bytes=32'hffffffff; source_open=1; tick();
        check(identity_fault && !job_valid && imports==0,"wrapped range escaped posted aperture");

        clean(); paying_boot(); import_epoch=32'hb2170011; source_open=1; tick();
        check(identity_fault && !job_valid && imports==0,"a foreign job epoch consumed the prepared source");

        clean(); paying_boot(); job_ready=0; source_open=1; tick();
        source_open=0; source_protocol_fault=1; job_ready=1; tick();
        check(identity_fault && !job_valid && imports==0,"source loss authorized new import");

        clean(); boot_rsp_valid=1; tick(); source_open=1; tick();
        check(identity_fault && !job_valid && imports==0,"unsupported open bypassed original paid report");

        $display("P217_GUARDED_COLD_IMPORT_GATE_PASS cases=%0d checks=%0d",cases,checks);
        $finish;
    end
endmodule
