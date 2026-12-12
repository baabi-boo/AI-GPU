// SPDX-License-Identifier: Apache-2.0
module tb_second_source_window_pair_off;
    logic clk, reset, start_take, start_allowed, feed_terminal_take, feed_terminal_success;
    logic installer_release, close_switch_valid, independent_data_fault;
    wire start_ready;
    wire close_switch_ready, close_selected, data_active, data_quiet, protocol_fault;
    logic [1:0] install_cfg_valid, closer_cfg_valid;
    logic [1:0][1:0] owner_cfg_rsp_ready, owner_cfg_enable, owner_cfg_read, owner_cfg_write;
    wire [1:0][1:0] owner_cfg_ready;
    logic [1:0][1:0][31:0] owner_cfg_base, owner_cfg_end;
    logic [1:0][1:0][7:0] owner_cfg_tag;
    wire [1:0] cfg_native_take, cfg_native_rsp_valid, cfg_native_rsp_take;
    wire [1:0] cfg_native_enable, cfg_native_read, cfg_native_write;
    wire [1:0][31:0] cfg_native_base, cfg_native_end;
    wire [1:0][7:0] cfg_native_tag, cfg_native_rsp_tag;
    wire [1:0][1:0] cfg_native_rsp_status;
    logic [1:0] client_req_valid, client_rsp_ready;
    wire [1:0] client_req_ready, client_rsp_valid;
    logic [1:0][1:0] client_req_op;
    logic [1:0][24:0] client_req_beat;
    logic [1:0][7:0] client_req_tag;
    logic [1:0][511:0] client_req_data;
    logic [1:0][63:0] client_req_strobe;
    wire [1:0][1:0] client_rsp_op;
    wire [1:0][7:0] client_rsp_tag;
    wire [1:0][511:0] client_rsp_data;
    wire [1:0] client_rsp_corrected, client_rsp_error;
    wire [1:0] guard_req_valid, guard_rsp_ready;
    logic [1:0] guard_req_ready, guard_rsp_valid;
    wire [1:0][1:0] guard_req_op;
    wire [1:0][24:0] guard_req_beat;
    wire [1:0][7:0] guard_req_tag;
    wire [1:0][511:0] guard_req_data;
    wire [1:0][63:0] guard_req_strobe;
    logic [1:0][1:0] guard_rsp_op;
    logic [1:0][7:0] guard_rsp_tag;
    logic [1:0][511:0] guard_rsp_data;
    logic [1:0] guard_rsp_corrected, guard_rsp_error;
    VX_dxa_v2_second_source_window_pair dut (.*);

    int seed=32'h14be7dc0, checks=0;
    task automatic verify_pins;
        #1;
        if ({guard_req_valid,guard_req_op,guard_req_beat,guard_req_tag,guard_req_data,guard_req_strobe} !==
            {client_req_valid,client_req_op,client_req_beat,client_req_tag,client_req_data,client_req_strobe})
            $fatal(1,"disabled request pin difference");
        if ({client_rsp_valid,client_rsp_op,client_rsp_tag,client_rsp_data,client_rsp_corrected,client_rsp_error} !==
            {guard_rsp_valid,guard_rsp_op,guard_rsp_tag,guard_rsp_data,guard_rsp_corrected,guard_rsp_error})
            $fatal(1,"disabled response pin difference");
        if ({client_req_ready,guard_rsp_ready} !== {guard_req_ready,client_rsp_ready})
            $fatal(1,"disabled backpressure differs");
        if ({start_ready,close_switch_ready,close_selected,data_active,data_quiet,protocol_fault,owner_cfg_ready,
             cfg_native_take,cfg_native_rsp_valid,cfg_native_rsp_take,cfg_native_enable,cfg_native_read,
             cfg_native_write,cfg_native_base,cfg_native_end,cfg_native_tag,cfg_native_rsp_tag,cfg_native_rsp_status} !== '0)
            $fatal(1,"disabled control not inert");
        checks+=4;
    endtask
    initial begin
        for (int i=0;i<64;++i) begin
            {clk,reset,start_take,start_allowed,feed_terminal_take,feed_terminal_success,
             installer_release,close_switch_valid,independent_data_fault}=9'($random(seed));
            {install_cfg_valid,closer_cfg_valid,owner_cfg_rsp_ready,owner_cfg_enable,
                owner_cfg_read,owner_cfg_write}=20'($random(seed));
            {owner_cfg_base,owner_cfg_end}={8{$random(seed)}};
            owner_cfg_tag=$random(seed);
            {client_req_valid,client_rsp_ready,client_req_op,client_req_tag}=24'($random(seed));
            {guard_req_ready,guard_rsp_valid,guard_rsp_op,guard_rsp_tag,guard_rsp_corrected,guard_rsp_error}=28'($random(seed));
            client_req_beat=50'({$random(seed),$random(seed)});
            client_req_data={32{$random(seed)}};
            guard_rsp_data={32{$random(seed)}};
            client_req_strobe={4{$random(seed)}};
            verify_pins();
        end
        reset=1'bx; guard_req_ready=2'bx1; client_rsp_ready=2'bz0;
        client_req_data[1][63:0]='x; guard_rsp_data[0][127:0]='z;
        install_cfg_valid='x; closer_cfg_valid='z; owner_cfg_base='z; independent_data_fault=1'bx;
        verify_pins();
        $display("P246 compile-off source pair identity PASS: %0d checks",checks);
        $finish;
    end
endmodule
