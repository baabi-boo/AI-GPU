// SPDX-License-Identifier: Apache-2.0
//
// Native, full-beat HBM transaction controller. Each channel is an
// independently timed command domain. A PHY adapter owns data transfers
// and drives a completion for each accepted RD or WR, not for ACT/PRE/REF.
// This boundary is not an AXI adapter or a physical HBM interface.
// Controller reset cancels all outstanding native operations. The PHY must
// flush its old returns and reinitialize its command state at the same reset.
module VX_hbm3e_controller #(
    parameter integer CHANNELS = 2,
    parameter integer BANKS = 8,
    parameter integer GROUPS = 4,
    parameter integer ROW_BITS = 15,
    parameter integer COL_BITS = 6,
    parameter integer DATA_BITS = 512,
    parameter integer TAG_BITS = 8,
    parameter integer SLOTS = 8,
    parameter integer TOKEN_GENERATION_BITS = 3,
    parameter integer T_RCD = 8,
    parameter integer T_RP = 8,
    parameter integer T_RAS = 20,
    parameter integer T_FAW = 24,
    parameter integer T_REFI = 384,
    parameter integer T_RFC_PB = 36,
    parameter integer T_RRD_S = 4,
    parameter integer T_RRD_L = 6,
    parameter integer T_CCD_S = 2,
    parameter integer T_CCD_L = 4,
    parameter integer T_RTP = 6,
    parameter integer T_WR = 10,
    parameter integer T_WTR = 8,
    parameter integer T_RTW = 6,
    parameter integer AGE_LIMIT = 64,
    localparam integer CHANNEL_ADDR_BITS = $clog2(CHANNELS),
    localparam integer BANK_ADDR_BITS = $clog2(BANKS),
    localparam integer CHAN_BITS = (CHANNELS > 1 ? CHANNEL_ADDR_BITS : 1),
    localparam integer BANK_BITS = (BANKS > 1 ? BANK_ADDR_BITS : 1),
    localparam integer SLOT_BITS = (SLOTS > 1 ? $clog2(SLOTS) : 1),
    localparam integer ADDR_BITS = CHANNEL_ADDR_BITS + BANK_ADDR_BITS + ROW_BITS + COL_BITS,
    localparam integer LANES = DATA_BITS / 64,
    localparam integer CODE_BITS = LANES * 72,
    localparam integer TOKEN_BITS = SLOT_BITS + TOKEN_GENERATION_BITS
) (
    input wire clk,
    input wire reset,

    // Addresses count entire data beats. Low bits select channel, then column,
    // then bank, then row. Native tags must remain distinct until response.
    input  wire                 req_valid,
    output wire                 req_ready,
    input  wire                 req_write,
    input  wire [ADDR_BITS-1:0] req_addr,
    input  wire [TAG_BITS-1:0]  req_tag,
    input  wire [DATA_BITS-1:0] req_wdata,

    output reg                  rsp_valid,
    input  wire                 rsp_ready,
    output reg                  rsp_write,
    output reg  [TAG_BITS-1:0]  rsp_tag,
    output reg  [DATA_BITS-1:0] rsp_rdata,
    output reg                  rsp_corrected,
    output reg                  rsp_error,

    // Opcodes: 0 ACT, 1 PRE, 2 RD, 3 WR, 4 per-bank refresh.
    // Token is meaningful for RD/WR. Write code is meaningful for WR only.
    output wire [CHANNELS-1:0]  phy_cmd_valid,
    input  wire [CHANNELS-1:0]  phy_cmd_ready,
    output wire [2:0]            phy_cmd_op [CHANNELS],
    output wire [BANK_BITS-1:0]  phy_cmd_bank [CHANNELS],
    output wire [ROW_BITS-1:0]   phy_cmd_row [CHANNELS],
    output wire [COL_BITS-1:0]   phy_cmd_col [CHANNELS],
    output wire [TOKEN_BITS-1:0] phy_cmd_token [CHANNELS],
    output wire [CODE_BITS-1:0]  phy_cmd_wcode [CHANNELS],

    // Echo the accepted data command's token exactly once on the same channel.
    // Completions may reorder and may be coincident with the command.
    // A token's generation detects stale IDs until that slot wraps; the PHY
    // contract does not allow arbitrarily delayed duplicates across wrap.
    // Encoded read data is ignored for write completions and PHY errors.
    input  wire [CHANNELS-1:0]  phy_cpl_valid,
    output wire [CHANNELS-1:0]  phy_cpl_ready,
    input  wire [TOKEN_BITS-1:0] phy_cpl_token [CHANNELS],
    input  wire [CODE_BITS-1:0]  phy_cpl_rcode [CHANNELS],
    input  wire [CHANNELS-1:0]  phy_cpl_error,

    output wire [CHANNELS-1:0]  refresh_overdue,
    output reg  [CHANNELS-1:0]  phy_protocol_fault
);
    localparam [2:0] RD = 3'd2, WR = 3'd3;
    localparam integer TOTAL_SLOTS = CHANNELS * SLOTS;
    localparam integer RR_BITS = (TOTAL_SLOTS > 1 ? $clog2(TOTAL_SLOTS) : 1);

    typedef enum logic [1:0] { FREE, QUEUED, INFLIGHT, COMPLETE } slot_state_t;

    slot_state_t state [CHANNELS][SLOTS];
    reg [TOKEN_GENERATION_BITS-1:0] generation [CHANNELS][SLOTS];
    reg [TAG_BITS-1:0] native_tag [CHANNELS][SLOTS];
    reg is_write [CHANNELS][SLOTS];
    reg [CODE_BITS-1:0] write_code [CHANNELS][SLOTS];
    reg [DATA_BITS-1:0] read_data [CHANNELS][SLOTS];
    reg corrected [CHANNELS][SLOTS];
    reg failed [CHANNELS][SLOTS];

    wire [CHAN_BITS-1:0] req_channel = CHANNELS == 1 ? '0 : CHAN_BITS'(req_addr);
    wire [BANK_BITS-1:0] req_bank = BANKS == 1 ? '0 : BANK_BITS'(req_addr >> (CHANNEL_ADDR_BITS + COL_BITS));
    wire [COL_BITS-1:0] req_col = COL_BITS'(req_addr >> CHANNEL_ADDR_BITS);
    wire [ROW_BITS-1:0] req_row = ROW_BITS'(req_addr >> (CHANNEL_ADDR_BITS + COL_BITS + BANK_ADDR_BITS));
    wire [CHANNELS-1:0] channel_fault = refresh_overdue | phy_protocol_fault;

    reg duplicate_tag;
    reg [CHANNELS-1:0] free_valid;
    reg [SLOT_BITS-1:0] free_slot [CHANNELS];
    wire [CHANNELS-1:0] sched_ready;
    wire [CODE_BITS-1:0] encoded_beat;

    always_comb begin
        duplicate_tag = 0;
        for (integer c = 0; c < CHANNELS; c = c + 1) begin
            free_valid[c] = 0;
            free_slot[c] = '0;
            for (integer s = 0; s < SLOTS; s = s + 1) begin
                if (state[c][s] == FREE && !free_valid[c]) begin
                    free_valid[c] = 1;
                    free_slot[c] = SLOT_BITS'(s);
                end
                if (state[c][s] != FREE && native_tag[c][s] == req_tag)
                    duplicate_tag = 1;
            end
        end
    end

    assign req_ready = !reset && !duplicate_tag && free_valid[req_channel]
                     && (channel_fault[req_channel] || sched_ready[req_channel]);

    reg [CHAN_BITS-1:0] rsp_channel;
    reg [SLOT_BITS-1:0] rsp_slot;
    reg [RR_BITS-1:0] next_scan;
    wire retire_response = rsp_valid && rsp_ready;

    // Row hits and PHY completions can reorder requests. A round-robin scan
    // of completed slots gives every channel/slot service after backpressure.
    reg select_valid;
    reg [CHAN_BITS-1:0] selected_channel;
    reg [SLOT_BITS-1:0] selected_slot;
    reg [RR_BITS-1:0] selected_index;
    always_comb begin
        select_valid = 0;
        selected_channel = '0;
        selected_slot = '0;
        selected_index = '0;
        for (integer offset = 0; offset < TOTAL_SLOTS; offset = offset + 1) begin
            integer index;
            logic [CHAN_BITS-1:0] channel;
            logic [SLOT_BITS-1:0] slot;
            index = int'(next_scan) + offset;
            if (index >= TOTAL_SLOTS)
                index = index - TOTAL_SLOTS;
            channel = CHAN_BITS'(index / SLOTS);
            slot = SLOT_BITS'(index % SLOTS);
            if (!select_valid && state[channel][slot] == COMPLETE
                && !(rsp_valid && rsp_channel == channel && rsp_slot == slot)) begin
                select_valid = 1;
                selected_channel = channel;
                selected_slot = slot;
                selected_index = RR_BITS'(index);
            end
        end
    end

    always @(posedge clk) begin
        if (reset) begin
            rsp_valid <= 0;
            rsp_tag <= '0;
            rsp_write <= 0;
            rsp_rdata <= '0;
            rsp_corrected <= 0;
            rsp_error <= 0;
            rsp_channel <= '0;
            rsp_slot <= '0;
            next_scan <= '0;
        end else if (!rsp_valid || rsp_ready) begin
            rsp_valid <= select_valid;
            if (select_valid) begin
                rsp_channel <= selected_channel;
                rsp_slot <= selected_slot;
                rsp_tag <= native_tag[selected_channel][selected_slot];
                rsp_write <= is_write[selected_channel][selected_slot];
                rsp_rdata <= read_data[selected_channel][selected_slot];
                rsp_corrected <= corrected[selected_channel][selected_slot];
                rsp_error <= failed[selected_channel][selected_slot];
                next_scan <= selected_index == RR_BITS'(TOTAL_SLOTS - 1) ? '0 : selected_index + 1'b1;
            end
        end
    end

    for (genvar lane = 0; lane < LANES; lane = lane + 1) begin : g_write_ecc
        wire [63:0] unused_decoded_word;
        wire [71:0] unused_repaired_code;
        wire unused_corrected, unused_uncorrectable;
        VX_hbm3e_secded u_ecc (
            .data_in (req_wdata[lane*64 +: 64]),
            .encoded (encoded_beat[lane*72 +: 72]),
            .code_in ('0),
            .decoded (unused_decoded_word),
            .corrected_code (unused_repaired_code),
            .corrected (unused_corrected),
            .uncorrectable (unused_uncorrectable)
        );
    end

    for (genvar channel = 0; channel < CHANNELS; channel = channel + 1) begin : g_channel
        wire for_channel = req_valid && !reset && !duplicate_tag && free_valid[channel]
                        && req_channel == CHAN_BITS'(channel);
        wire accept = for_channel && req_ready;
        wire [SLOT_BITS-1:0] command_slot;
        wire cas_command = phy_cmd_op[channel] == RD || phy_cmd_op[channel] == WR;
        wire cas_sent = phy_cmd_valid[channel] && phy_cmd_ready[channel] && cas_command;

        assign phy_cmd_token[channel] = cas_command
            ? {generation[channel][command_slot], command_slot} : '0;
        assign phy_cmd_wcode[channel] = phy_cmd_op[channel] == WR
            ? write_code[channel][command_slot] : '0;

        VX_hbm3e_scheduler #(
            .BANKS(BANKS), .GROUPS(GROUPS), .ROW_BITS(ROW_BITS), .COL_BITS(COL_BITS),
            .TAG_BITS(SLOT_BITS), .DEPTH(SLOTS), .T_RCD(T_RCD), .T_RP(T_RP), .T_RAS(T_RAS),
            .T_FAW(T_FAW), .T_REFI(T_REFI), .T_RFC_PB(T_RFC_PB), .T_RRD_S(T_RRD_S), .T_RRD_L(T_RRD_L),
            .T_CCD_S(T_CCD_S), .T_CCD_L(T_CCD_L), .T_RTP(T_RTP), .T_WR(T_WR), .T_WTR(T_WTR),
            .T_RTW(T_RTW), .AGE_LIMIT(AGE_LIMIT)
        ) u_scheduler (
            .clk(clk), .reset(reset), .req_valid(for_channel && !channel_fault[channel]),
            .req_ready(sched_ready[channel]), .req_write(req_write), .req_bank(req_bank),
            .req_row(req_row), .req_col(req_col), .req_tag(free_slot[channel]),
            .cmd_valid(phy_cmd_valid[channel]), .cmd_ready(phy_cmd_ready[channel]),
            .cmd_op(phy_cmd_op[channel]), .cmd_bank(phy_cmd_bank[channel]),
            .cmd_row(phy_cmd_row[channel]), .cmd_col(phy_cmd_col[channel]), .cmd_tag(command_slot),
            .refresh_overdue(refresh_overdue[channel])
        );

        wire [LANES-1:0] lane_corrected, lane_failed;
        wire [DATA_BITS-1:0] decoded_beat;
        for (genvar lane = 0; lane < LANES; lane = lane + 1) begin : g_read_ecc
            wire [71:0] unused_encoded_word, unused_repaired_code;
            VX_hbm3e_secded u_ecc (
                .data_in ('0),
                .encoded (unused_encoded_word),
                .code_in (phy_cpl_rcode[channel][lane*72 +: 72]),
                .decoded (decoded_beat[lane*64 +: 64]),
                .corrected_code (unused_repaired_code),
                .corrected (lane_corrected[lane]),
                .uncorrectable (lane_failed[lane])
            );
        end

        wire [SLOT_BITS-1:0] cpl_slot = phy_cpl_token[channel][SLOT_BITS-1:0];
        wire [TOKEN_GENERATION_BITS-1:0] cpl_generation = phy_cpl_token[channel][TOKEN_BITS-1:SLOT_BITS];
        // A bad completion must be consumed and diagnosed, not stall this
        // interface indefinitely. It cannot retire a live but different slot.
        assign phy_cpl_ready[channel] = !reset;

        always @(posedge clk) begin
            if (reset) begin
                phy_protocol_fault[channel] <= 0;
                for (integer s = 0; s < SLOTS; s = s + 1) begin
                    state[channel][s] <= FREE;
                    generation[channel][s] <= '0;
                    native_tag[channel][s] <= '0;
                    is_write[channel][s] <= 0;
                    write_code[channel][s] <= '0;
                    read_data[channel][s] <= '0;
                    corrected[channel][s] <= 0;
                    failed[channel][s] <= 0;
                end
            end else begin
                if (retire_response && rsp_channel == CHAN_BITS'(channel))
                    state[channel][rsp_slot] <= FREE;

                if (accept) begin
                    // Once a channel is unreliable, admit a tagged error
                    // completion with no new PHY access. This keeps a faulted
                    // bank from blocking the command stream to healthy banks.
                    state[channel][free_slot[channel]] <= channel_fault[channel] ? COMPLETE : QUEUED;
                    generation[channel][free_slot[channel]] <= generation[channel][free_slot[channel]] + 1'b1;
                    native_tag[channel][free_slot[channel]] <= req_tag;
                    is_write[channel][free_slot[channel]] <= req_write;
                    write_code[channel][free_slot[channel]] <= req_write ? encoded_beat : '0;
                    read_data[channel][free_slot[channel]] <= '0;
                    corrected[channel][free_slot[channel]] <= 0;
                    failed[channel][free_slot[channel]] <= channel_fault[channel];
                end

                if (cas_sent)
                    state[channel][command_slot] <= INFLIGHT;

                if (phy_cpl_valid[channel] && phy_cpl_ready[channel]) begin
                    if (int'(cpl_slot) < SLOTS
                        && cpl_generation == generation[channel][cpl_slot]
                        && (state[channel][cpl_slot] == INFLIGHT || (cas_sent && cpl_slot == command_slot))) begin
                        logic read_beat, error_beat;
                        read_beat = !is_write[channel][cpl_slot];
                        error_beat = phy_cpl_error[channel] || channel_fault[channel]
                                     || (read_beat && (|lane_failed));
                        state[channel][cpl_slot] <= COMPLETE;
                        failed[channel][cpl_slot] <= error_beat;
                        corrected[channel][cpl_slot] <= read_beat && !error_beat && (|lane_corrected);
                        read_data[channel][cpl_slot] <= (read_beat && !error_beat) ? decoded_beat : '0;
                    end else begin
                        phy_protocol_fault[channel] <= 1;
                    end
                end
            end
        end

`ifndef SYNTHESIS
        assert property (@(posedge clk) disable iff (reset)
            cas_sent |-> state[channel][command_slot] == QUEUED
                         && (phy_cmd_op[channel] == WR) == is_write[channel][command_slot]);
        assert property (@(posedge clk) disable iff (reset)
            phy_cmd_valid[channel] && !phy_cmd_ready[channel]
            |=> phy_cmd_valid[channel] && $stable({phy_cmd_token[channel], phy_cmd_wcode[channel]}));
`endif
    end

`ifndef SYNTHESIS
    initial begin
        assert (CHANNELS >= 1 && (CHANNELS & (CHANNELS - 1)) == 0);
        assert (BANKS >= 1 && (BANKS & (BANKS - 1)) == 0);
        assert (DATA_BITS >= 64 && DATA_BITS % 64 == 0 && SLOTS >= 1 && TOKEN_GENERATION_BITS >= 1);
    end
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid
            && $stable({rsp_write, rsp_tag, rsp_rdata, rsp_corrected, rsp_error}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid |-> !(rsp_corrected && rsp_error) && (!rsp_error || rsp_rdata == '0));
`endif
endmodule
