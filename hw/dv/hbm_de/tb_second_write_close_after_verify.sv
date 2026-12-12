// SPDX-License-Identifier: Apache-2.0

// Small stock-bound chain: P241's real WRITE owner and P242's real READ
// verifier use separate actual window RTL around one modeled guard beat.
// P239's paid stock row and P240's upper AUTH are fixtures. Their claims
// do not replace the real stock W-only CFG or any later native payments.
module tb_second_write_close_after_verify;
    localparam [31:0] EPOCH=32'h1e2a0beb, PREP=32'h15e09032;
    localparam [7:0] DESC=8'h24, STORE=8'h52, AUTH=8'hb5, WR=8'h62, RD=8'h55, CLOSE=AUTH^8'h3d;
    localparam [63:0] BASE=64'h340, END_EXCL=64'h380;
    localparam [511:0] ROW=512'hde1301c50204efff583900260088197b2727b0ae43ee9c14b2ad05c00606fba00a88beed5ce106b804c50241ef9277da0378fa2a00df8b1b7e0000aadd7d56e5;
    localparam [127:0] CLASSES=(128'b1<<7'h1b)|(128'b1<<7'h07)|(128'b1<<7'h1d);
    logic clk,reset,row_take,grant_take,grant_live;
    logic install_valid,install_rsp_ready;
    wire install_ready,install_rsp_valid;
    wire [7:0] install_rsp_tag;
    wire [1:0] install_rsp_status;

    logic write_valid,write_rsp_ready,verify_valid,verify_rsp_ready,close_valid,close_rsp_ready;
    wire write_ready,write_rsp_valid,write_rsp_paid,write_fault;
    wire [31:0] write_rsp_epoch,write_rsp_prepare;
    wire [7:0] write_rsp_desc,write_rsp_tag;
    wire [63:0] write_rsp_destination;
    wire [1:0] write_rsp_status;
    wire [2:0] write_rsp_window_status;
    wire write_take=write_rsp_valid&&write_rsp_ready;

    wire verify_ready,verify_rsp_valid,verify_rsp_install_paid,verify_rsp_read_paid,verify_rsp_revoke_paid;
    wire verify_rsp_corrected,verify_fault;
    wire [31:0] verify_rsp_epoch,verify_rsp_prepare;
    wire [7:0] verify_rsp_desc,verify_rsp_write_tag,verify_rsp_read_tag;
    wire [63:0] verify_rsp_destination;
    wire [1:0] verify_rsp_status;
    wire [2:0] verify_rsp_read_status;
    wire [6:0] verify_rsp_bytes;
    wire [511:0] verify_rsp_payload;
    wire verify_take=verify_rsp_valid&&verify_rsp_ready;

    wire close_ready,close_rsp_valid,close_rsp_paid,close_fault,write_fenced,close_pay,close_complete;
    wire [31:0] close_rsp_epoch,close_rsp_prepare;
    wire [7:0] close_rsp_desc,close_rsp_install,close_rsp_write,close_rsp_read,close_rsp_tag;
    wire [63:0] close_rsp_base,close_rsp_end;
    wire [1:0] close_rsp_status,close_rsp_cfg;

    wire wc_valid,wc_ready,wc_enable,wc_read,wc_write,wc_rsp_valid,wc_rsp_ready;
    wire [31:0] wc_base,wc_end;
    wire [7:0] wc_tag,wc_rsp_tag;
    wire [1:0] wc_rsp_status;
    wire rw_valid,rw_ready,rw_rsp_valid,rw_rsp_ready,rw_rsp_error,rw_rsp_corrected;
    wire [1:0] rw_op,rw_rsp_op;
    wire [24:0] rw_beat;
    wire [7:0] rw_tag,rw_rsp_tag;
    wire [511:0] rw_payload,rw_rsp_payload;
    wire [63:0] rw_strobe;
    wire [2:0] rw_rsp_status;

    wire rc_valid,rc_ready,rc_enable,rc_read,rc_write,rc_rsp_valid,rc_rsp_ready;
    wire [31:0] rc_base,rc_end;
    wire [7:0] rc_tag,rc_rsp_tag;
    wire [1:0] rc_rsp_status;
    wire rr_valid,rr_ready,rr_rsp_valid,rr_rsp_ready,rr_rsp_error,rr_rsp_corrected;
    wire [1:0] rr_op,rr_rsp_op;
    wire [24:0] rr_beat;
    wire [7:0] rr_tag,rr_rsp_tag;
    wire [511:0] rr_rsp_payload;
    wire [2:0] rr_rsp_status;

    wire [1:0] native_valid,native_rsp_ready,stock_fault;
    logic [1:0] native_ready,native_rsp_valid;
    wire [1:0] native_op [2];
    wire [24:0] native_beat [2];
    wire [7:0] native_tag [2];
    wire [511:0] native_payload [2];
    wire [63:0] native_strobe [2];
    logic [7:0] native_rsp_tag [2];
    logic read_error,read_corrected,corrupt;
    logic [511:0] escrow,committed;
    int checks=0;
    int c2_install,c2_revoke,c3_install,c3_revoke,c2_write,c3_read,writer_report,verifier_report,close_report;
    wire [511:0] lower_read_payload = read_error ? '0 : (committed ^ {{511{1'b0}},corrupt});

    VX_dxa_v2_second_guarded_result_write_owner writer (
        .clk,.reset,.independent_fault(stock_fault[0]),.lease_live(1'b1),.lease_epoch(EPOCH),.lease_prepare_id(PREP),
        .row_take,.row_epoch(EPOCH),.row_prepare_id(PREP),.row_desc(DESC),.row_tag(STORE),
        .row_status(2'd0),.row_ld_paid(1'b1),.row_ecc_ce(1'b0),.row_ecc_ue(1'b0),.row_ld_status(3'd0),.row_bytes(ROW),
        .grant_take,.grant_epoch(EPOCH),.grant_prepare_id(PREP),.grant_desc(DESC),.grant_tag(AUTH),
        .grant_status(2'd0),.grant_cfg_status(2'd0),.grant_cfg_paid(c2_install==1),.grant_live,
        .live_grant_epoch(EPOCH),.live_grant_base(BASE),.live_grant_end(END_EXCL),.excluded_data_tag_classes(CLASSES | (128'b1<<CLOSE[6:0])),
        .cmd_valid(write_valid),.cmd_ready(write_ready),.cmd_epoch(EPOCH),.cmd_prepare_id(PREP),.cmd_desc(DESC),.cmd_tag(WR),
        .req_valid(rw_valid),.req_ready(rw_ready),.req_op(rw_op),.req_beat(rw_beat),.req_tag(rw_tag),
        .req_data(rw_payload),.req_strobe(rw_strobe),.wnd_rsp_valid(rw_rsp_valid),.wnd_rsp_ready(rw_rsp_ready),
        .wnd_rsp_op(rw_rsp_op),.wnd_rsp_tag(rw_rsp_tag),.wnd_rsp_data(rw_rsp_payload),.wnd_rsp_status(rw_rsp_status),
        .wnd_rsp_error(rw_rsp_error),.wnd_rsp_corrected(rw_rsp_corrected),
        .rsp_valid(write_rsp_valid),.rsp_ready(write_rsp_ready),.rsp_epoch(write_rsp_epoch),.rsp_prepare_id(write_rsp_prepare),
        .rsp_desc(write_rsp_desc),.rsp_tag(write_rsp_tag),.rsp_destination(write_rsp_destination),.rsp_status(write_rsp_status),
        .rsp_write_paid(write_rsp_paid),.rsp_write_status(write_rsp_window_status),.protocol_fault(write_fault)
    );
    VX_dxa_v2_second_guarded_result_verify_owner verifier (
        .clk,.reset,.independent_fault(stock_fault[1]||write_fault),.lease_live(1'b1),.lease_epoch(EPOCH),.lease_prepare_id(PREP),
        .row_take,.row_epoch(EPOCH),.row_prepare_id(PREP),.row_desc(DESC),.row_tag(STORE),
        .row_status(2'd0),.row_ld_paid(1'b1),.row_payload(ROW),.write_take,.write_epoch(write_rsp_epoch),
        .write_prepare_id(write_rsp_prepare),.write_desc(write_rsp_desc),.write_tag(write_rsp_tag),
        .write_destination(write_rsp_destination),.write_status(write_rsp_status),.write_paid(write_rsp_paid),
        .write_window_status(write_rsp_window_status),
        .retired_tag_classes(CLASSES | (128'b1<<AUTH[6:0]) | (128'b1<<CLOSE[6:0])),
        .cmd_valid(verify_valid),.cmd_ready(verify_ready),.cmd_epoch(EPOCH),.cmd_prepare_id(PREP),
        .cmd_desc(DESC),.cmd_write_tag(WR),.cmd_read_tag(RD),
        .cfg_valid(rc_valid),.cfg_ready(rc_ready),.cfg_enable(rc_enable),.cfg_allow_read(rc_read),.cfg_allow_write(rc_write),
        .cfg_base(rc_base),.cfg_end(rc_end),.cfg_tag(rc_tag),
        .cfg_rsp_valid(rc_rsp_valid),.cfg_rsp_ready(rc_rsp_ready),.cfg_rsp_tag(rc_rsp_tag),.cfg_rsp_status(rc_rsp_status),
        .read_valid(rr_valid),.read_ready(rr_ready),.read_op(rr_op),.read_beat(rr_beat),.read_tag(rr_tag),
        .read_rsp_valid(rr_rsp_valid),.read_rsp_ready(rr_rsp_ready),.read_rsp_op(rr_rsp_op),.read_rsp_tag(rr_rsp_tag),
        .read_rsp_payload(rr_rsp_payload),.read_rsp_status(rr_rsp_status),.read_rsp_error(rr_rsp_error),.read_rsp_corrected(rr_rsp_corrected),
        .rsp_valid(verify_rsp_valid),.rsp_ready(verify_rsp_ready),.rsp_epoch(verify_rsp_epoch),.rsp_prepare_id(verify_rsp_prepare),
        .rsp_desc(verify_rsp_desc),.rsp_write_tag(verify_rsp_write_tag),.rsp_read_tag(verify_rsp_read_tag),
        .rsp_destination(verify_rsp_destination),.rsp_status(verify_rsp_status),.rsp_install_paid(verify_rsp_install_paid),
        .rsp_read_paid(verify_rsp_read_paid),.rsp_revoke_paid(verify_rsp_revoke_paid),.rsp_read_status(verify_rsp_read_status),
        .rsp_read_corrected(verify_rsp_corrected),.rsp_verified_bytes(verify_rsp_bytes),.rsp_verified_payload(verify_rsp_payload),
        .protocol_fault(verify_fault)
    );
    VX_dxa_v2_second_guarded_result_write_close_owner closer (
        .clk,.reset,.independent_fault(write_fault||verify_fault||(|stock_fault)),
        .write_route_owned(1'b1),.write_path_quiet(!rw_valid&&!rw_rsp_valid&&!native_valid[0]&&!native_rsp_valid[0]),
        .lease_live(1'b1),.lease_epoch(EPOCH),.lease_prepare_id(PREP),.retired_tag_classes(CLASSES | (128'b1<<STORE[6:0])),
        .install_valid,.install_ready,.install_enable(1'b1),.install_allow_read(1'b0),.install_allow_write(1'b1),
        .install_base(BASE[31:0]),.install_end(END_EXCL[31:0]),.install_tag(AUTH),
        .install_rsp_valid,.install_rsp_ready,.install_rsp_tag,.install_rsp_status,
        .grant_take,.grant_epoch(EPOCH),.grant_prepare_id(PREP),.grant_desc(DESC),.grant_tag(AUTH),.grant_status(2'd0),
        .grant_cfg_paid(c2_install==1),.grant_cfg_status(2'd0),.grant_live,.live_grant_epoch(EPOCH),
        .live_grant_base(BASE),.live_grant_end(END_EXCL),
        .write_take,.write_epoch(write_rsp_epoch),.write_prepare_id(write_rsp_prepare),.write_desc(write_rsp_desc),
        .write_tag(write_rsp_tag),.write_destination(write_rsp_destination),.write_status(write_rsp_status),
        .write_paid(write_rsp_paid),.write_window_status(write_rsp_window_status),
        .verify_take,.verify_epoch(verify_rsp_epoch),.verify_prepare_id(verify_rsp_prepare),.verify_desc(verify_rsp_desc),
        .verify_write_tag(verify_rsp_write_tag),.verify_read_tag(verify_rsp_read_tag),.verify_destination(verify_rsp_destination),
        .verify_status(verify_rsp_status),.verify_install_paid(verify_rsp_install_paid),.verify_read_paid(verify_rsp_read_paid),
        .verify_revoke_paid(verify_rsp_revoke_paid),.verify_read_status(verify_rsp_read_status),
        .verify_read_corrected(verify_rsp_corrected),.verify_bytes(verify_rsp_bytes),
        .cmd_valid(close_valid),.cmd_ready(close_ready),.cmd_epoch(EPOCH),.cmd_prepare_id(PREP),.cmd_desc(DESC),
        .cmd_install_tag(AUTH),.cmd_write_tag(WR),.cmd_read_tag(RD),
        .cfg_valid(wc_valid),.cfg_ready(wc_ready),.cfg_enable(wc_enable),.cfg_allow_read(wc_read),.cfg_allow_write(wc_write),
        .cfg_base(wc_base),.cfg_end(wc_end),.cfg_tag(wc_tag),
        .cfg_rsp_valid(wc_rsp_valid),.cfg_rsp_ready(wc_rsp_ready),.cfg_rsp_tag(wc_rsp_tag),.cfg_rsp_status(wc_rsp_status),
        .rsp_valid(close_rsp_valid),.rsp_ready(close_rsp_ready),.rsp_epoch(close_rsp_epoch),.rsp_prepare_id(close_rsp_prepare),
        .rsp_desc(close_rsp_desc),.rsp_install_tag(close_rsp_install),.rsp_write_tag(close_rsp_write),.rsp_read_tag(close_rsp_read),
        .rsp_close_tag(close_rsp_tag),.rsp_base(close_rsp_base),.rsp_end(close_rsp_end),.rsp_status(close_rsp_status),
        .rsp_cfg_status(close_rsp_cfg),.rsp_cfg_paid(close_rsp_paid),.write_policy_fenced(write_fenced),
        .actual_revoke_paid(close_pay),.close_complete,.protocol_fault(close_fault)
    );

    VX_hbm3e_guarded_window_port #(.ADDR_BITS(25),.CLIENT_TAG_BITS(8)) stock_write (
        .clk,.reset,.cfg_valid(wc_valid),.cfg_ready(wc_ready),.cfg_enable(wc_enable),.cfg_allow_read(wc_read),.cfg_allow_write(wc_write),
        .cfg_window_base(wc_base),.cfg_window_end(wc_end),.cfg_tag(wc_tag),.cfg_rsp_valid(wc_rsp_valid),.cfg_rsp_ready(wc_rsp_ready),
        .cfg_rsp_tag(wc_rsp_tag),.cfg_rsp_status(wc_rsp_status),
        .client_req_valid(rw_valid),.client_req_ready(rw_ready),.client_req_op(rw_op),.client_req_beat(rw_beat),.client_req_tag(rw_tag),
        .client_req_data(rw_payload),.client_req_strobe(rw_strobe),.client_rsp_valid(rw_rsp_valid),.client_rsp_ready(rw_rsp_ready),
        .client_rsp_op(rw_rsp_op),.client_rsp_tag(rw_rsp_tag),.client_rsp_data(rw_rsp_payload),
        .client_rsp_corrected(rw_rsp_corrected),.client_rsp_error(rw_rsp_error),.client_rsp_status(rw_rsp_status),
        .guard_req_valid(native_valid[0]),.guard_req_ready(native_ready[0]),.guard_req_op(native_op[0]),
        .guard_req_beat(native_beat[0]),.guard_req_tag(native_tag[0]),.guard_req_data(native_payload[0]),
        .guard_req_strobe(native_strobe[0]),.guard_rsp_valid(native_rsp_valid[0]),.guard_rsp_ready(native_rsp_ready[0]),
        .guard_rsp_op(2'd1),.guard_rsp_tag(native_rsp_tag[0]),.guard_rsp_data(512'd0),
        .guard_rsp_corrected(1'b0),.guard_rsp_error(1'b0),.protocol_fault(stock_fault[0])
    );
    VX_hbm3e_guarded_window_port #(.ADDR_BITS(25),.CLIENT_TAG_BITS(8)) stock_read (
        .clk,.reset,.cfg_valid(rc_valid),.cfg_ready(rc_ready),.cfg_enable(rc_enable),.cfg_allow_read(rc_read),.cfg_allow_write(rc_write),
        .cfg_window_base(rc_base),.cfg_window_end(rc_end),.cfg_tag(rc_tag),.cfg_rsp_valid(rc_rsp_valid),.cfg_rsp_ready(rc_rsp_ready),
        .cfg_rsp_tag(rc_rsp_tag),.cfg_rsp_status(rc_rsp_status),
        .client_req_valid(rr_valid),.client_req_ready(rr_ready),.client_req_op(rr_op),.client_req_beat(rr_beat),.client_req_tag(rr_tag),
        .client_req_data(512'd0),.client_req_strobe(64'd0),.client_rsp_valid(rr_rsp_valid),.client_rsp_ready(rr_rsp_ready),
        .client_rsp_op(rr_rsp_op),.client_rsp_tag(rr_rsp_tag),.client_rsp_data(rr_rsp_payload),
        .client_rsp_corrected(rr_rsp_corrected),.client_rsp_error(rr_rsp_error),.client_rsp_status(rr_rsp_status),
        .guard_req_valid(native_valid[1]),.guard_req_ready(native_ready[1]),.guard_req_op(native_op[1]),
        .guard_req_beat(native_beat[1]),.guard_req_tag(native_tag[1]),.guard_req_data(native_payload[1]),
        .guard_req_strobe(native_strobe[1]),.guard_rsp_valid(native_rsp_valid[1]),.guard_rsp_ready(native_rsp_ready[1]),
        .guard_rsp_op(2'd0),.guard_rsp_tag(native_rsp_tag[1]),.guard_rsp_data(lower_read_payload),
        .guard_rsp_corrected(read_corrected),.guard_rsp_error(read_error),.protocol_fault(stock_fault[1])
    );

    task automatic ck(input logic okay,input string label);
        if(okay!==1'b1) $fatal(1,"chain %0d: %s",checks,label);
        checks++;
    endtask
    task automatic tick;
        #1;
        if(!reset) begin
            if(wc_rsp_valid&&wc_rsp_ready)
                if(wc_rsp_status==0) begin ck(wc_rsp_tag==AUTH,"real W-only install receipt");c2_install++;end
                else begin ck(wc_rsp_status==1&&wc_rsp_tag==CLOSE&&close_pay&&verifier_report==1&&c3_revoke==1,
                    "a paid real P242 result precedes the distinct native WRITE revoke");c2_revoke++;end
            if(rc_rsp_valid&&rc_rsp_ready)
                if(rc_rsp_status==0) begin ck(rc_rsp_tag==(RD^8'h40),"real R-only install receipt");c3_install++;end
                else begin ck(rc_rsp_status==1&&rc_rsp_tag==(RD^8'h20)&&!close_pay,"only R grant pays this revoke");c3_revoke++;end
            if(native_valid[0]&&native_ready[0]) begin
                ck(!wc_valid&&c2_install==1&&c2_revoke==0&&native_op[0]==1&&native_beat[0]==13&&
                    native_payload[0]===ROW&&native_strobe[0]=='1,"native WRITE of exact complete second row");
                escrow=native_payload[0]; c2_write++;
            end
            if(native_rsp_valid[0]&&native_rsp_ready[0]) committed=escrow;
            if(native_valid[1]&&native_ready[1]) begin
                ck(c3_install==1&&c3_revoke==0&&writer_report==1&&committed===ROW&&
                    native_op[1]==0&&native_beat[1]==13&&native_strobe[1]==0&&native_payload[1]==0,
                    "native READ consumes the actually modeled committed beat");
                c3_read++;
            end
            if(write_take) writer_report++;
            if(verify_take) verifier_report++;
            if(close_rsp_valid&&close_rsp_ready) close_report++;
        end
        clk=1;#1;clk=0;#1;
    endtask
    task automatic start;
        clk=0;reset=1;row_take=0;grant_take=0;grant_live=0;install_valid=0;install_rsp_ready=0;
        write_valid=0;write_rsp_ready=0;verify_valid=0;verify_rsp_ready=0;close_valid=0;close_rsp_ready=0;
        native_ready=0;native_rsp_valid=0;native_rsp_tag[0]=0;native_rsp_tag[1]=0;
        {read_error,read_corrected,corrupt,escrow,committed}=0;
        c2_install=0;c2_revoke=0;c3_install=0;c3_revoke=0;c2_write=0;c3_read=0;
        writer_report=0;verifier_report=0;close_report=0;
        tick();reset=0;row_take=1;tick();row_take=0;
        install_valid=1;#1;ck(install_ready&&wc_enable&&!wc_read&&wc_write&&wc_base==BASE[31:0]&&wc_end==END_EXCL[31:0],
            "interposer presents unmodified actual W-only install");tick();install_valid=0;
        ck(install_rsp_valid&&install_rsp_tag==AUTH&&install_rsp_status==0&&!close_ready,"old lower response remains unretired");
        install_rsp_ready=1;tick();install_rsp_ready=0;grant_take=1;tick();grant_take=0;grant_live=1;#1;
        write_valid=1;#1;ck(write_ready&&!close_ready,"P241 receipt path is separate");tick();write_valid=0;
        tick();
        ck(native_valid[0]&&!native_valid[1]&&!write_rsp_valid,"owned W grant is real PHY work");
        native_rsp_tag[0]=native_tag[0];native_ready[0]=1;tick();native_ready[0]=0;native_rsp_valid[0]=1;
        tick();native_rsp_valid[0]=0;tick();
        ck(write_rsp_valid&&write_rsp_paid&&write_rsp_status==0&&write_rsp_window_status==0&&
            !verify_ready&&!close_ready&&committed===ROW,"unpaid P241 report is not accepted verify authority");
        write_rsp_ready=1;tick();write_rsp_ready=0;
    endtask
    task automatic verify_real(input logic mismatched,input logic media_failed,input logic corrected);
        corrupt=mismatched;read_error=media_failed;read_corrected=corrected;
        verify_valid=1;#1;ck(verify_ready&&!close_ready,"P242 books before P243");tick();verify_valid=0;#1;
        ck(rc_valid&&rc_enable&&rc_read&&!rc_write&&rc_base==BASE[31:0]&&rc_end==END_EXCL[31:0]&&!wc_valid,
            "separate R-only stock config cannot touch W port");tick();tick();tick();
        ck(native_valid[1]&&!native_valid[0]&&!verify_rsp_valid&&!close_ready,"settled read offer is not yet verified");
        native_rsp_tag[1]=native_tag[1];native_ready[1]=1;tick();native_ready[1]=0;native_rsp_valid[1]=1;
        tick();native_rsp_valid[1]=0;tick();
        ck(rc_valid&&!rc_enable&&!wc_valid&&!close_ready,"P242 revokes only its R port");tick();tick();
        repeat(4) begin
            ck(verify_rsp_valid&&verify_rsp_install_paid&&verify_rsp_read_paid&&verify_rsp_revoke_paid&&
                verify_rsp_status==((media_failed||corrected)?1:mismatched?2:0)&&
                verify_rsp_read_status==(media_failed?5:0)&&verify_rsp_corrected==corrected&&
                verify_rsp_bytes==((mismatched||media_failed||corrected)?0:64)&&
                verify_rsp_payload===((mismatched||media_failed||corrected)?'0:committed),
                "real P242 terminal preserves raw status and exact content policy");
            ck(c3_revoke==1&&c2_revoke==0&&!write_fenced&&!close_complete&&!close_ready&&!wc_valid,
                "even real valid-but-unpaid P242 report cannot begin P243");tick();
        end
        verify_rsp_ready=1;tick();verify_rsp_ready=0;tick();
    endtask
    task automatic finish_success;
        close_valid=1;#1;ck(close_ready&&!wc_valid&&c3_revoke==1&&verifier_report==1,"only authentic paid clean read arms close");
        tick();close_valid=0;#1;
        ck(write_fenced&&!close_complete&&wc_valid&&!wc_enable&&!wc_read&&!wc_write&&
            wc_base==0&&wc_end==0&&wc_tag==CLOSE&&!rc_valid,"only original native W port receives matching disable");tick();tick();
        repeat(4) begin
            ck(close_rsp_valid&&close_rsp_paid&&close_rsp_status==0&&close_rsp_cfg==1&&close_complete&&
                close_rsp_epoch==EPOCH&&close_rsp_prepare==PREP&&close_rsp_desc==DESC&&close_rsp_base==BASE&&close_rsp_end==END_EXCL&&
                close_rsp_install==AUTH&&close_rsp_write==WR&&close_rsp_read==RD&&close_rsp_tag==CLOSE&&close_report==0,
                "stable one-shot typed close and actual payment");tick();
        end
        close_rsp_ready=1;tick();close_rsp_ready=0;
        ck(!close_rsp_valid&&!close_ready&&c2_install==1&&c3_install==1&&c2_revoke==1&&c3_revoke==1&&
            writer_report==1&&verifier_report==1&&close_report==1&&c2_write==1&&c3_read==1&&
            !write_fault&&!verify_fault&&!close_fault&&stock_fault==0,"one physical data transfer on each distinct route");
    endtask
    task automatic finish_blocked;
        close_valid=1;#1;
        repeat(5) begin
            ck(!close_ready&&!close_rsp_valid&&!write_fenced&&!close_complete&&!wc_valid&&c2_revoke==0&&c3_revoke==1&&
                c2_install==1&&c3_install==1&&writer_report==1&&verifier_report==1&&c2_write==1&&c3_read==1&&
                !write_fault&&!verify_fault&&!close_fault&&stock_fault==0,
                "paid failed VERIFY, even with exact R revoke, cannot close W stock window");tick();
        end
        close_valid=0;
    endtask
    initial begin
        start();verify_real(0,0,0);finish_success();
        start();verify_real(1,0,0);finish_blocked();
        start();verify_real(0,1,0);finish_blocked();
        start();verify_real(0,0,1);finish_blocked();
        $display("P243_AFTER_REAL_P242_VERIFY_PASS checks=%0d written_beat=13 good_close=1 failed_verify_blocked=3",checks);
        $finish;
    end
endmodule
