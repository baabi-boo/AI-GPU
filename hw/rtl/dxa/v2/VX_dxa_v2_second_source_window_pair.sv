// SPDX-License-Identifier: Apache-2.0

// Insert only on the already-selected second owner leg of the existing
// two-client route. The first owner stays outside this block. Enabled
// second data has no bypass mux; both original guards keep their lane.
module VX_dxa_v2_second_source_window_pair #(
    parameter bit ENABLE_WINDOWS = 1'b0
) (
    input wire clk, reset,
    input wire start_take, start_allowed, feed_terminal_take, feed_terminal_success,
    input wire independent_data_fault,
    output wire start_ready,
    input wire installer_release, close_switch_valid,
    output wire close_switch_ready, close_selected, data_active, data_quiet, protocol_fault,

    // Owner 0 installs (and can roll back before any use); owner 1 may
    // only control CFG after a separate proved handoff, never the data.
    input wire [1:0] install_cfg_valid, closer_cfg_valid,
    input wire [1:0][1:0] owner_cfg_rsp_ready,
    output wire [1:0][1:0] owner_cfg_ready,
    input wire [1:0][1:0] owner_cfg_enable, owner_cfg_read, owner_cfg_write,
    input wire [1:0][1:0][31:0] owner_cfg_base, owner_cfg_end,
    input wire [1:0][1:0][7:0] owner_cfg_tag,

    // Unmodified same-adapter native take/header/pay audit for both owners.
    output wire [1:0] cfg_native_take, cfg_native_rsp_valid, cfg_native_rsp_take,
    output wire [1:0] cfg_native_enable, cfg_native_read, cfg_native_write,
    output wire [1:0][31:0] cfg_native_base, cfg_native_end,
    output wire [1:0][7:0] cfg_native_tag, cfg_native_rsp_tag,
    output wire [1:0][1:0] cfg_native_rsp_status,

    input wire [1:0] client_req_valid, client_rsp_ready,
    output wire [1:0] client_req_ready, client_rsp_valid,
    input wire [1:0][1:0] client_req_op,
    input wire [1:0][24:0] client_req_beat,
    input wire [1:0][7:0] client_req_tag,
    input wire [1:0][511:0] client_req_data,
    input wire [1:0][63:0] client_req_strobe,
    output wire [1:0][1:0] client_rsp_op,
    output wire [1:0][7:0] client_rsp_tag,
    output wire [1:0][511:0] client_rsp_data,
    output wire [1:0] client_rsp_corrected, client_rsp_error,

    output wire [1:0] guard_req_valid, guard_rsp_ready,
    input wire [1:0] guard_req_ready, guard_rsp_valid,
    output wire [1:0][1:0] guard_req_op,
    output wire [1:0][24:0] guard_req_beat,
    output wire [1:0][7:0] guard_req_tag,
    output wire [1:0][511:0] guard_req_data,
    output wire [1:0][63:0] guard_req_strobe,
    input wire [1:0][1:0] guard_rsp_op,
    input wire [1:0][7:0] guard_rsp_tag,
    input wire [1:0][511:0] guard_rsp_data,
    input wire [1:0] guard_rsp_corrected, guard_rsp_error
);
    if (ENABLE_WINDOWS) begin : g_pair
        wire live = reset === 1'b0;
        logic selected_q, run_q, started_q, ended_q, end_ok_q, fault_q;
        wire [1:0] stock_ready, stock_fault, bound_cfg_valid, bound_cfg_rsp_ready;
        wire [1:0] raw_client_ready, raw_client_valid;
        wire [1:0][1:0] raw_client_op;
        wire [1:0][7:0] raw_client_tag;
        wire [1:0][511:0] raw_client_data;
        wire [1:0] raw_client_ce, raw_client_error, data_owed, client_held, wrong_data;
        wire cfg_probe_idle = {bound_cfg_valid,cfg_native_rsp_valid} === '0 && stock_ready === 2'b11;
        // Admission occurs only while CFG owner 0 is selected. Excluding
        // unused close-owner offers cuts consume -> close VALID -> READY,
        // without weakening the actual stock-ready and held-reply tests.
        wire start_cfg_idle = {install_cfg_valid,cfg_native_rsp_valid} === '0 && stock_ready === 2'b11;
        assign data_quiet = live && {client_req_valid,raw_client_valid,
                                      guard_req_valid,guard_rsp_valid,data_owed,client_held} === '0;
        // CFG changes are not allowed to race the first data transfer;
        // under this contract both actual prior payments already settled.
        assign start_ready = live && !started_q && !selected_q && !fault_q
            && independent_data_fault === 1'b0 && stock_fault === 2'b00
            && start_allowed === 1'b1 && data_quiet && start_cfg_idle;
        wire terminal_owned = run_q && data_quiet && cfg_probe_idle;
        assign close_switch_ready = live && !selected_q && ended_q && end_ok_q && installer_release === 1'b1
            && install_cfg_valid === 2'b00 && !fault_q && stock_fault === 2'b00 && data_quiet && cfg_probe_idle;
        wire close_take = close_switch_ready && close_switch_valid === 1'b1;
        assign close_selected = live && selected_q;
        assign data_active = live && run_q;
        assign protocol_fault = live && (fault_q || (|stock_fault));
        // Control stays selected through a fault. Only the first joint
        // intake and a truly settled source terminal change data access.
        always_ff @(posedge clk) begin
            if (reset === 1'b1)
                {selected_q,run_q,started_q,ended_q,end_ok_q,fault_q} <= '0;
            else if (live) begin
                if ((start_take !== 1'b0 && !(start_ready && start_take === 1'b1))
                    || (feed_terminal_take !== 1'b0 && !(terminal_owned && feed_terminal_take === 1'b1))
                    || (|wrong_data) || (|stock_fault) || (started_q && independent_data_fault !== 1'b0)
                    || (!run_q && client_req_valid !== 2'b00)
                    || (started_q && install_cfg_valid !== 2'b00)
                    || (!selected_q && close_switch_valid !== 1'b0 && close_switch_valid !== 1'b1))
                    fault_q <= 1'b1;
                if (start_ready && start_take === 1'b1) begin started_q <= 1'b1; run_q <= 1'b1; end
                if (terminal_owned && feed_terminal_take === 1'b1) begin
                    ended_q <= 1'b1; run_q <= 1'b0;
                    end_ok_q <= feed_terminal_success === 1'b1;
                end
                if (close_take) selected_q <= 1'b1;
            end
        end
        // No lower handshakes from an unselected owner. In particular,
        // the close owner may audit an install but cannot consume it.
        wire cfg_phase_open = live && (!started_q || selected_q);
        assign bound_cfg_valid = cfg_phase_open ? (selected_q ? closer_cfg_valid : install_cfg_valid) : '0;
        assign bound_cfg_rsp_ready = cfg_phase_open ? owner_cfg_rsp_ready[selected_q] : '0;
        assign owner_cfg_ready[0] = live && !started_q && !selected_q ? stock_ready : '0;
        assign owner_cfg_ready[1] = live && selected_q ? stock_ready : '0;
        assign cfg_native_take = bound_cfg_valid & stock_ready;
        assign cfg_native_rsp_take = bound_cfg_rsp_ready & cfg_native_rsp_valid;
        assign cfg_native_enable = owner_cfg_enable[selected_q] & bound_cfg_valid;
        assign cfg_native_read = owner_cfg_read[selected_q] & bound_cfg_valid;
        assign cfg_native_write = owner_cfg_write[selected_q] & bound_cfg_valid;
        wire [1:0][31:0] selected_cfg_base = owner_cfg_base[selected_q];
        wire [1:0][31:0] selected_cfg_end = owner_cfg_end[selected_q];
        wire [1:0][7:0] selected_cfg_tag = owner_cfg_tag[selected_q];
        for (genvar g=0; g<2; ++g) begin : g_lane
            assign cfg_native_base[g] = bound_cfg_valid[g] ? selected_cfg_base[g] : '0;
            assign cfg_native_end[g] = bound_cfg_valid[g] ? selected_cfg_end[g] : '0;
            assign cfg_native_tag[g] = bound_cfg_valid[g] ? selected_cfg_tag[g] : '0;
            assign client_rsp_op[g] = client_rsp_valid[g] ? raw_client_op[g] : '0;
            assign client_rsp_tag[g] = client_rsp_valid[g] ? raw_client_tag[g] : '0;
            assign client_rsp_data[g] = client_rsp_valid[g] ? raw_client_data[g] : '0;
            assign client_rsp_corrected[g] = client_rsp_valid[g] && raw_client_ce[g];
            assign client_rsp_error[g] = client_rsp_valid[g] && raw_client_error[g];

            logic owed_q, client_held_q;
            wire fresh_client = independent_data_fault === 1'b0 && !fault_q && stock_fault === 2'b00;
            // Fault can veto new work, not a sampled stalled client offer or
            // the fixed stock window transaction already booked behind it.
            wire apply_client = data_active && (fresh_client || client_held_q);
            wire client_offer = apply_client && client_req_valid[g] === 1'b1;
            assign client_req_ready[g] = apply_client && raw_client_ready[g] === 1'b1;
            assign client_held[g] = client_held_q;
            logic [7:0] tag_q;
            logic [1:0] op_q;
            wire take = client_req_valid[g] === 1'b1 && client_req_ready[g] === 1'b1;
            wire returned = raw_client_valid[g] === 1'b1;
            wire [2:0] adapter_status;
            wire typed = ((^adapter_status) === 1'b0 || (^adapter_status) === 1'b1)
                && raw_client_error[g] === (adapter_status != 3'd0);
            wire same_debt = owed_q && typed && raw_client_tag[g] === tag_q && raw_client_op[g] === op_q;
            assign client_rsp_valid[g] = data_active && returned && same_debt;
            wire pay = client_rsp_valid[g] && client_rsp_ready[g] === 1'b1;
            assign data_owed[g] = owed_q;
            assign wrong_data[g] = (take && owed_q) || (raw_client_valid[g] !== 1'b0 && !(returned && same_debt));
            always_ff @(posedge clk) begin
                if (reset === 1'b1) {owed_q,client_held_q,tag_q,op_q} <= '0;
                else if (live) begin
                    client_held_q <= client_offer && !take;
                    if (take && !owed_q) begin
                        owed_q <= 1'b1;
                        tag_q <= client_req_tag[g];
                        op_q <= client_req_op[g];
                    end else if (pay) owed_q <= 1'b0;
                end
            end

`ifdef ASSERTIONS
            assert property (@(posedge clk) disable iff (!live)
                client_offer && !take |=> client_offer);
            assert property (@(posedge clk) disable iff (!live)
                independent_data_fault !== 1'b0 && !client_held_q |-> !client_offer);
`endif
            VX_hbm3e_guarded_window_port u_window (
                .clk,.reset,.cfg_valid(bound_cfg_valid[g]),.cfg_ready(stock_ready[g]),
                .cfg_enable(cfg_native_enable[g]),.cfg_allow_read(cfg_native_read[g]),.cfg_allow_write(cfg_native_write[g]),
                .cfg_window_base(cfg_native_base[g]),.cfg_window_end(cfg_native_end[g]),.cfg_tag(cfg_native_tag[g]),
                .cfg_rsp_valid(cfg_native_rsp_valid[g]),.cfg_rsp_ready(bound_cfg_rsp_ready[g]),
                .cfg_rsp_tag(cfg_native_rsp_tag[g]),.cfg_rsp_status(cfg_native_rsp_status[g]),
                .client_req_valid(client_offer),.client_req_ready(raw_client_ready[g]),
                .client_req_op(client_req_op[g]),.client_req_beat(client_req_beat[g]),.client_req_tag(client_req_tag[g]),
                .client_req_data(client_req_data[g]),.client_req_strobe(client_req_strobe[g]),
                .client_rsp_valid(raw_client_valid[g]),.client_rsp_ready(pay),
                .client_rsp_op(raw_client_op[g]),.client_rsp_tag(raw_client_tag[g]),.client_rsp_data(raw_client_data[g]),
                .client_rsp_corrected(raw_client_ce[g]),.client_rsp_error(raw_client_error[g]),
                .client_rsp_status(adapter_status),.guard_req_valid(guard_req_valid[g]),.guard_req_ready(guard_req_ready[g]),
                .guard_req_op(guard_req_op[g]),.guard_req_beat(guard_req_beat[g]),.guard_req_tag(guard_req_tag[g]),
                .guard_req_data(guard_req_data[g]),.guard_req_strobe(guard_req_strobe[g]),
                .guard_rsp_valid(guard_rsp_valid[g]),.guard_rsp_ready(guard_rsp_ready[g]),.guard_rsp_op(guard_rsp_op[g]),
                .guard_rsp_tag(guard_rsp_tag[g]),.guard_rsp_data(guard_rsp_data[g]),
                .guard_rsp_corrected(guard_rsp_corrected[g]),.guard_rsp_error(guard_rsp_error[g]),.protocol_fault(stock_fault[g])
            );
        end

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (!live)
            !started_q |-> {client_req_ready,client_rsp_valid,guard_req_valid} === '0);
        assert property (@(posedge clk) disable iff (!live)
            close_take |-> !data_active && data_quiet && cfg_probe_idle);
        assert property (@(posedge clk) disable iff (!live)
            close_selected |=> close_selected && !data_active && owner_cfg_ready[0] == 2'b00);
`endif
    end else begin : g_legacy
        // Compile-time only: preserve every bit of the original second
        // wire connection, including ready-to-valid behavior and X values.
        assign {guard_req_valid,guard_req_op,guard_req_beat,guard_req_tag,guard_req_data,guard_req_strobe} =
               {client_req_valid,client_req_op,client_req_beat,client_req_tag,client_req_data,client_req_strobe};
        assign client_req_ready = guard_req_ready;
        assign {client_rsp_valid,client_rsp_op,client_rsp_tag,client_rsp_data,client_rsp_corrected,client_rsp_error} =
               {guard_rsp_valid,guard_rsp_op,guard_rsp_tag,guard_rsp_data,guard_rsp_corrected,guard_rsp_error};
        assign guard_rsp_ready = client_rsp_ready;
        assign {start_ready,close_switch_ready,close_selected,data_active,data_quiet,protocol_fault,owner_cfg_ready,
            cfg_native_take,cfg_native_rsp_valid,cfg_native_rsp_take,cfg_native_enable,cfg_native_read,cfg_native_write,
            cfg_native_base,cfg_native_end,cfg_native_tag,cfg_native_rsp_tag,cfg_native_rsp_status} = '0;
        wire unused_control = &{1'b0,clk,reset,start_take,start_allowed,feed_terminal_take,feed_terminal_success,installer_release,close_switch_valid,
            independent_data_fault,install_cfg_valid,closer_cfg_valid,owner_cfg_rsp_ready,
            owner_cfg_enable,owner_cfg_read,owner_cfg_write,
            owner_cfg_base,owner_cfg_end,owner_cfg_tag};
    end
endmodule
