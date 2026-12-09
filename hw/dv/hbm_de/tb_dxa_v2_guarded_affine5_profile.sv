// SPDX-License-Identifier: Apache-2.0

// Isolated admission predicate only; all descriptor, buffer and consumer
// transport in the mounted profile is verified separately.
module tb_dxa_v2_guarded_affine5_profile;
    localparam int ADDR_WIDTH=48, LMEM_ADDR_WIDTH=12, DIM_WIDTH=16;
    localparam int COUNT_WIDTH=LMEM_ADDR_WIDTH+1;
    logic [LMEM_ADDR_WIDTH-1:0] bind_lmem_base;
    logic [COUNT_WIDTH-1:0] bind_lmem_window_base, bind_lmem_window_end;
    logic [2:0] bind_rank;
    logic [1:0] bind_elem_log2;
    logic [ADDR_WIDTH-1:0] bind_source_base;
    logic [4:0][DIM_WIDTH-1:0] bind_shape, bind_extent;
    logic [4:0][DIM_WIDTH:0] bind_origin;
    logic [4:0][ADDR_WIDTH-1:0] bind_strides;
    logic [COUNT_WIDTH-1:0] bind_expected_bytes;
    logic [63:0] bind_oob_fill;
    logic [1:0] bind_swizzle;
    logic bind_im2col;
    logic [DIM_WIDTH-1:0] bind_batch;
    logic [1:0][DIM_WIDTH-1:0] bind_step,bind_dilation,bind_pad;
    logic bind_decompress;
    logic [1:0] bind_codec;
    logic [31:0] bind_input_bytes;
    logic [31:0] offered_source_base;
    logic [32:0] offered_source_end;
    logic bind_profile_ok;
    int checks;

    VX_dxa_v2_guarded_affine5_profile #(
        .ADDR_WIDTH(ADDR_WIDTH),.LMEM_ADDR_WIDTH(LMEM_ADDR_WIDTH),.DIM_WIDTH(DIM_WIDTH)
    ) dut (.*);

    task automatic check(input logic expected,input string tag);
        #1;
        ++checks;
        if (bind_profile_ok !== expected) $fatal(1,"affine admission %s expected=%b",tag,expected);
    endtask

    task automatic seed();
        bind_lmem_base=12'h160;
        bind_lmem_window_base=13'h160;
        bind_lmem_window_end=13'h200;
        bind_rank=5; bind_elem_log2=0;
        bind_source_base=48'h3080;
        bind_shape={5{16'd2}};
        bind_extent={16'd3,16'd2,16'd2,16'd2,16'd2};
        bind_origin='0;
        bind_strides={48'd40,48'd17,48'd8,48'd3,48'd1};
        bind_expected_bytes=48;
        bind_oob_fill=64'he7;
        bind_swizzle=0;bind_im2col=0;bind_batch=0;
        bind_step='0;bind_dilation='0;bind_pad='0;
        bind_decompress=0;bind_codec=0;bind_input_bytes=0;
        offered_source_base=32'h3080;offered_source_end=33'h3100;
    endtask

    initial begin
        checks=0;
        seed(); check(1,"five full strides and outer OOB extent");
        seed(); bind_extent[4]=16'd2;bind_expected_bytes=32;check(1,"full 32 in-bounds bytes");
        seed(); bind_strides[4]=48'd98;check(1,"exact source end is exclusive");
        bind_strides[4]=48'd99;check(0,"one byte past exclusive source end");
        seed(); bind_strides[4]=48'hffff_ffff_ffff;check(0,"full width sum must not wrap");
        seed(); bind_source_base=48'h0100_0000_3080;check(0,"source upper bits cannot alias");
        seed(); bind_source_base=48'h307f;check(0,"source below selected lease");
        seed(); bind_source_base=48'(offered_source_end);check(0,"source at exclusive end");
        seed(); offered_source_end=33'h30ff;check(0,"malformed exact source lease");
        seed(); offered_source_base=32'h80000000;offered_source_end=33'h80000080;
        bind_source_base=48'h80000000;check(0,"source not representable by lower guard");
        seed(); bind_expected_bytes=47;check(0,"transfer count must match extent");
        seed(); bind_extent[1]=16'd3;check(0,"unexpected inner extent");
        seed(); bind_shape[4]=16'd3;check(0,"unexpected source shape");
        seed(); bind_origin[0]=17'h1ffff;check(0,"negative origin rejected in narrow profile");
        seed(); bind_strides[2]=0;check(0,"all five strides must be active");
        seed(); bind_rank=4;check(0,"rank mismatch");
        seed(); bind_elem_log2=1;check(0,"not byte element");
        seed(); bind_decompress=1;check(0,"codec path separate");
        seed(); bind_input_bytes=1;check(0,"compressed length not admitted");
        seed(); bind_codec=1;check(0,"compressed selector not admitted");
        seed(); bind_im2col=1;check(0,"im2col path separate");
        seed(); bind_step[0]=1;check(0,"image controls absent");
        seed(); bind_swizzle=1;check(0,"swizzle path separate");
        seed(); bind_oob_fill=64'h1e7;check(0,"only byte fill supported");
        seed(); bind_lmem_base=12'h161;check(0,"destination 8-byte alignment");
        seed(); bind_lmem_window_base=13'h161;check(0,"destination outside starting bound");
        seed(); bind_lmem_window_end=13'h18f;check(0,"destination exclusive end too small");
        seed(); bind_lmem_window_end=13'h190;check(1,"destination exact exclusive end");
        seed(); bind_lmem_window_end=13'h1001;check(0,"destination bound outside LMEM");
        $display("PASS p151_guarded_affine5_profile vectors=%0d",checks);
        $finish;
    end
endmodule
