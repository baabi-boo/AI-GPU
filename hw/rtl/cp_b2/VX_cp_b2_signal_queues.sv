// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Opt-in, two-path EVENT_SIGNAL-only composition for a modeled endpoint.
// An optional 64-slot control bank uses the same CP-local byte offsets,
// but only the two selected QIDs have data paths. Data ports stay separate.
module VX_cp_b2_signal_queues
    import VX_cp_pkg::*;
#(
    parameter bit WIDE_BANK = 1'b0,
    parameter int QID_0 = 0,
    parameter int QID_1 = 1
)
(
    input wire clk,
    input wire reset,
    VX_cp_axil_s_if.slave control_s,
    VX_mem_axi_if.master ring_m [2],
    VX_mem_axi_if.master event_m,
    VX_mem_axi_if.master completion_m
);
    localparam int QUEUES = 2;
    localparam int BANK_QUEUES = WIDE_BANK ? 64 : QUEUES;
    cpe_state_t state [BANK_QUEUES];
    wire [63:0] head [QUEUES];
    wire [63:0] seqnum [QUEUES];
    wire [63:0] bank_head [BANK_QUEUES];
    wire [63:0] bank_seqnum [BANK_QUEUES];
    wire q_reset_pulse [BANK_QUEUES];
    wire [63:0] unused_satp;
    wire [QUEUES-1:0] fetch_idle, engine_idle, queue_busy;
    wire [QUEUES-1:0] bids, grants, event_rsp;
    cmd_t bid_cmd [QUEUES];
    wire event_valid, event_done;
    cmd_t event_cmd;
    wire retire_evt [QUEUES];
    wire [63:0] retire_seqnum [QUEUES];
    wire retire_ready [QUEUES];
    wire [63:0] cmpl_addr [QUEUES];

    if (QID_0 < 0 || QID_0 >= BANK_QUEUES || QID_1 < 0 || QID_1 >= BANK_QUEUES ||
        QID_0 == QID_1) begin : g_invalid_qid_mapping
        initial $fatal(1, "VX_cp_b2_signal_queues requires two distinct QIDs in its selected bank");
    end

    VX_cp_axil_regfile #(.NUM_QUEUES(BANK_QUEUES)) u_control (
        .clk, .reset, .axil_s(control_s), .cp_busy(|queue_busy), .cp_error(1'b0),
        .q_head(bank_head), .q_seqnum(bank_seqnum), .q_error('{default: 32'b0}), .last_dcr_rsp('0),
        .q_state(state), .satp(unused_satp), .q_reset_pulse,
        .dbg_host_w_counts('0), .dbg_host_r_counts('0), .q_clear_ack('{default: 1'b0})
    );
    `UNUSED_VAR (unused_satp)

    for (genvar id = 0; id < BANK_QUEUES; ++id) begin : g_control_slot
        if (id == QID_0) begin : g_path_0
            assign bank_head[id] = head[0];
            assign bank_seqnum[id] = seqnum[0];
        end else if (id == QID_1) begin : g_path_1
            assign bank_head[id] = head[1];
            assign bank_seqnum[id] = seqnum[1];
        end else begin : g_inactive
            assign bank_head[id] = '0;
            assign bank_seqnum[id] = '0;
            `UNUSED_VAR (state[id])
        end
        `UNUSED_VAR (q_reset_pulse[id])
`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset) !q_reset_pulse[id]);
`endif
    end

    for (genvar q = 0; q < QUEUES; ++q) begin : g_queue
        localparam int QID = q == 0 ? QID_0 : QID_1;
        wire fetched_valid, fetched_ready, engine_ready;
        wire unused_submit, unused_start, unused_end;
        wire [63:0] unused_profile;
        cmd_t fetched_cmd;
        wire supported = fetched_cmd.hdr.opcode == CMD_EVENT_SIGNAL;
        VX_cp_engine_bid_if event_bid();
        VX_cp_engine_bid_if kmu_bid();
        VX_cp_engine_bid_if dma_bid();
        VX_cp_engine_bid_if dcr_bid();

        assign queue_busy[q] = !fetch_idle[q] || !engine_idle[q] ||
                               (state[QID].enabled && head[q] < state[QID].tail);
        assign cmpl_addr[q] = state[QID].cmpl_addr;
        assign fetched_ready = engine_ready && supported;

        // Queue-local reset/drain is deliberately not exposed by this
        // bring-up composition. Use a coordinated global reset only.
        VX_cp_fetch #(.QID(QID)) u_fetch (
            .clk, .reset, .state_in(state[QID]), .head_out(head[q]),
            .stop_req(1'b0), .clear(1'b0), .idle(fetch_idle[q]),
            .cmd_out_valid(fetched_valid), .cmd_out(fetched_cmd), .cmd_out_ready(fetched_ready),
            .axi_m(ring_m[q])
        );

        VX_cp_engine #(.QID(QID)) u_engine (
            .clk, .reset, .prio_in(state[QID].prio), .seqnum_out(seqnum[q]),
            .cmd_in_valid(fetched_valid && supported), .cmd_in(fetched_cmd), .cmd_in_ready(engine_ready),
            .bid_kmu(kmu_bid), .bid_dma(dma_bid), .bid_dcr(dcr_bid), .bid_event(event_bid),
            .kmu_done_i(1'b0), .dma_done_i(1'b0), .dcr_done_i(1'b0), .event_done_i(event_rsp[q]),
            .retire_evt(retire_evt[q]), .retire_seqnum(retire_seqnum[q]), .retire_ready_i(retire_ready[q]),
            .submit_evt(unused_submit), .start_evt(unused_start), .end_evt(unused_end),
            .profile_slot(unused_profile), .clear(1'b0), .idle(engine_idle[q])
        );

        assign bids[q] = event_bid.valid;
        assign bid_cmd[q] = event_bid.cmd;
        assign event_bid.grant = grants[q];
        assign kmu_bid.grant = 0;
        assign dma_bid.grant = 0;
        assign dcr_bid.grant = 0;

        `UNUSED_VAR (unused_submit)
        `UNUSED_VAR (unused_start)
        `UNUSED_VAR (unused_end)
        `UNUSED_VAR (unused_profile)
        `UNUSED_VAR (event_bid.priority_)
        `UNUSED_VAR (kmu_bid.valid)
        `UNUSED_VAR (kmu_bid.priority_)
        `UNUSED_VAR (kmu_bid.cmd)
        `UNUSED_VAR (dma_bid.valid)
        `UNUSED_VAR (dma_bid.priority_)
        `UNUSED_VAR (dma_bid.cmd)
        `UNUSED_VAR (dcr_bid.valid)
        `UNUSED_VAR (dcr_bid.priority_)
        `UNUSED_VAR (dcr_bid.cmd)

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset) fetched_valid |-> supported);
`endif
    end

    VX_cp_b2_event_owner #(.CLIENTS(QUEUES)) u_event_owner (
        .clk, .reset,
        .req_valid(bids), .req_ready(grants), .req_cmd(bid_cmd),
        .rsp_valid(event_rsp), .rsp_ready('1),
        .event_valid, .event_ready(1'b1), .event_cmd, .event_done
    );
    VX_cp_event_unit u_event (
        .clk, .reset, .grant(event_valid), .cmd(event_cmd), .done(event_done), .axi_m(event_m)
    );
    VX_cp_completion #(.NUM_QUEUES(QUEUES)) u_completion (
        .clk, .reset, .retire_evt, .retire_seqnum, .cmpl_addr, .retire_ready, .axi_m(completion_m)
    );
endmodule
