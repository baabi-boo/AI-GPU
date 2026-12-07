// SPDX-License-Identifier: Apache-2.0
//
// Trusted control for exactly two AXI guarded window-drain ports. These
// buses must be the exclusive configuration inputs of the two P42 ports,
// using the same physical beat address space and coordinated reset. The
// AXI and guard data paths are not routed through this block.
//
// An intersecting pair is legal only if both are read-only. Compare the
// new grant to the other installed grant at trusted command acceptance;
// a conflicting proposal does not touch even the selected old grant.
// The mirrored table changes on the exact selected P42 result's shared
// host acceptance edge, never while a result is merely offered.
//
// No global firewall, allocator, replay or upstream-queue ownership is
// provided. A missing or untrustworthy selected result cannot be canceled
// here; recovery requires coordinated reset of this block and both ports.
module VX_hbm3e_axi_window_pair_cfg #(
    parameter integer GUARD_ADDR_BITS = 25,
    parameter integer CFG_TAG_BITS = 8,
    localparam integer WINDOW_BITS = GUARD_ADDR_BITS + 7
) (
    input  wire                                 clk,
    input  wire                                 reset,

    input  wire                                 cfg_valid,
    output wire                                 cfg_ready,
    input  wire                                 cfg_target,
    input  wire                                 cfg_enable,
    input  wire                                 cfg_allow_read,
    input  wire                                 cfg_allow_write,
    input  wire [WINDOW_BITS-1:0]               cfg_window_base,
    input  wire [WINDOW_BITS-1:0]               cfg_window_end,
    input  wire [CFG_TAG_BITS-1:0]              cfg_tag,
    output wire                                 cfg_rsp_valid,
    input  wire                                 cfg_rsp_ready,
    output wire                                 cfg_rsp_target,
    output wire [CFG_TAG_BITS-1:0]              cfg_rsp_tag,
    // 0..3 mirror P42; 4 is the local overlap conflict.
    output wire [2:0]                           cfg_rsp_status,

    output wire [1:0]                           port_cfg_valid,
    input  wire [1:0]                           port_cfg_ready,
    output wire [1:0]                           port_cfg_enable,
    output wire [1:0]                           port_cfg_allow_read,
    output wire [1:0]                           port_cfg_allow_write,
    output wire [1:0][WINDOW_BITS-1:0]          port_cfg_window_base,
    output wire [1:0][WINDOW_BITS-1:0]          port_cfg_window_end,
    output wire [1:0][CFG_TAG_BITS-1:0]         port_cfg_tag,
    input  wire [1:0]                           port_cfg_rsp_valid,
    output wire [1:0]                           port_cfg_rsp_ready,
    input  wire [1:0][CFG_TAG_BITS-1:0]         port_cfg_rsp_tag,
    input  wire [1:0][1:0]                      port_cfg_rsp_status,

    output wire                                 cfg_busy,
    output logic [1:0]                          grant_active,
    output logic [1:0]                          grant_read,
    output logic [1:0]                          grant_write,
    output logic [1:0][WINDOW_BITS-1:0]         grant_window_base,
    output logic [1:0][WINDOW_BITS-1:0]         grant_window_end,
    output logic                                protocol_fault
);
    localparam [1:0] INSTALLED = 2'd0, REVOKED = 2'd1,
                     BAD_WINDOW = 2'd2, BAD_PERMISSIONS = 2'd3;
    localparam [2:0] CONFLICT = 3'd4;
    localparam [WINDOW_BITS-1:0] APERTURE_END = WINDOW_BITS'(1) << (GUARD_ADDR_BITS + 6);

    typedef enum logic [1:0] {CFG_IDLE, CFG_SEND, CFG_WAIT, CFG_CONFLICT} cfg_state_t;
    cfg_state_t cfg_state_q;
    logic target_q, enable_q, allow_read_q, allow_write_q;
    logic [WINDOW_BITS-1:0] window_base_q, window_end_q;
    logic [CFG_TAG_BITS-1:0] tag_q;
    logic [1:0] expected_status_q;
    logic selected_blocked_q;

    // Match P31's precedence to recognize candidates and to check its
    // typed reply. Invalid/revoke commands still go to that actual port
    // and let its existing drain and fail-closed policy take effect.
    wire candidate_geometry_ok = cfg_window_base[5:0] == 0 && cfg_window_end[5:0] == 0
                                && cfg_window_base < cfg_window_end && cfg_window_end <= APERTURE_END;
    wire [1:0] candidate_status = !cfg_enable ? REVOKED
                               : !candidate_geometry_ok ? BAD_WINDOW
                               : !(cfg_allow_read || cfg_allow_write) ? BAD_PERMISSIONS : INSTALLED;
    wire peer = !cfg_target;
    wire candidate_conflict = candidate_status == INSTALLED && grant_active[peer]
                           && (cfg_allow_write || grant_write[peer])
                           && cfg_window_base < grant_window_end[peer]
                           && grant_window_base[peer] < cfg_window_end;

    assign cfg_ready = !reset && cfg_state_q == CFG_IDLE;
    assign cfg_busy = !reset && cfg_state_q != CFG_IDLE;
    wire cfg_fire = cfg_valid && cfg_ready;
    wire [1:0] selected = target_q ? 2'b10 : 2'b01;
    assign port_cfg_valid = !reset && cfg_state_q == CFG_SEND ? selected : '0;
    wire port_cfg_fire = |(port_cfg_valid & port_cfg_ready);

    for (genvar p = 0; p < 2; ++p) begin : g_cfg
        assign port_cfg_enable[p] = port_cfg_valid[p] && enable_q;
        assign port_cfg_allow_read[p] = port_cfg_valid[p] && allow_read_q;
        assign port_cfg_allow_write[p] = port_cfg_valid[p] && allow_write_q;
        assign port_cfg_window_base[p] = port_cfg_valid[p] ? window_base_q : '0;
        assign port_cfg_window_end[p] = port_cfg_valid[p] ? window_end_q : '0;
        assign port_cfg_tag[p] = port_cfg_valid[p] ? tag_q : '0;
    end

    // P42 applies its grant on its own result handshake. Do not accept
    // an early, foreign or malformed reply even for diagnosis: that could
    // change the actual port without changing the local mirror. Once this
    // selected phase is suspect, none of its replies can complete it.
    wire selected_match = port_cfg_rsp_tag[target_q] == tag_q
                       && port_cfg_rsp_status[target_q] == expected_status_q;
    wire selected_eligible = !reset && cfg_state_q == CFG_WAIT && !selected_blocked_q && selected_match;
    wire [1:0] eligible_replies = selected_eligible ? selected : '0;
    wire unexpected_reply = |(port_cfg_rsp_valid & ~eligible_replies);
    wire selected_bad_offer = port_cfg_rsp_valid[target_q]
                           && (cfg_state_q == CFG_SEND || (cfg_state_q == CFG_WAIT && !selected_match));
    assign port_cfg_rsp_ready = cfg_rsp_ready ? eligible_replies : '0;
    wire port_rsp_fire = |(port_cfg_rsp_valid & port_cfg_rsp_ready);

    wire local_conflict = !reset && cfg_state_q == CFG_CONFLICT;
    assign cfg_rsp_valid = local_conflict || (selected_eligible && port_cfg_rsp_valid[target_q]);
    assign cfg_rsp_target = cfg_rsp_valid && target_q;
    assign cfg_rsp_tag = !cfg_rsp_valid ? '0 : local_conflict ? tag_q : port_cfg_rsp_tag[target_q];
    assign cfg_rsp_status = !cfg_rsp_valid ? '0 : local_conflict ? CONFLICT : {1'b0, port_cfg_rsp_status[target_q]};
    wire cfg_rsp_fire = cfg_rsp_valid && cfg_rsp_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            cfg_state_q <= CFG_IDLE;
            {target_q, enable_q, allow_read_q, allow_write_q} <= '0;
            {window_base_q, window_end_q, tag_q, expected_status_q} <= '0;
            selected_blocked_q <= 1'b0;
            grant_active <= '0;
            grant_read <= '0;
            grant_write <= '0;
            grant_window_base <= '0;
            grant_window_end <= '0;
            protocol_fault <= 1'b0;
        end else begin
            if (unexpected_reply)
                protocol_fault <= 1'b1;
            if (selected_bad_offer)
                selected_blocked_q <= 1'b1;

            case (cfg_state_q)
                CFG_IDLE: if (cfg_fire) begin
                    target_q <= cfg_target;
                    enable_q <= cfg_enable;
                    allow_read_q <= cfg_allow_read;
                    allow_write_q <= cfg_allow_write;
                    window_base_q <= cfg_window_base;
                    window_end_q <= cfg_window_end;
                    tag_q <= cfg_tag;
                    expected_status_q <= candidate_status;
                    selected_blocked_q <= !candidate_conflict && port_cfg_rsp_valid[cfg_target];
                    cfg_state_q <= candidate_conflict ? CFG_CONFLICT : CFG_SEND;
                end
                CFG_SEND: if (port_cfg_fire)
                    cfg_state_q <= CFG_WAIT;
                CFG_WAIT: if (port_rsp_fire) begin
                    if (port_cfg_rsp_status[target_q] == INSTALLED) begin
                        grant_active[target_q] <= 1'b1;
                        grant_read[target_q] <= allow_read_q;
                        grant_write[target_q] <= allow_write_q;
                        grant_window_base[target_q] <= window_base_q;
                        grant_window_end[target_q] <= window_end_q;
                    end else begin
                        grant_active[target_q] <= 1'b0;
                        grant_read[target_q] <= 1'b0;
                        grant_write[target_q] <= 1'b0;
                        grant_window_base[target_q] <= '0;
                        grant_window_end[target_q] <= '0;
                    end
                    cfg_state_q <= CFG_IDLE;
                end
                CFG_CONFLICT: if (cfg_rsp_fire)
                    cfg_state_q <= CFG_IDLE;
                default: begin
                    protocol_fault <= 1'b1;
                    selected_blocked_q <= 1'b1;
                    cfg_state_q <= CFG_WAIT;
                end
            endcase
        end
    end

`ifndef SYNTHESIS
    initial begin
        if (GUARD_ADDR_BITS < 1 || GUARD_ADDR_BITS > 25 || CFG_TAG_BITS < 1)
            $fatal(1, "VX_hbm3e_axi_window_pair_cfg: unsupported address or tag width");
    end
`endif

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        $onehot0(port_cfg_valid) && $onehot0(port_cfg_rsp_ready));
    assert property (@(posedge clk) disable iff (reset)
        (cfg_rsp_fire && !local_conflict) == port_rsp_fire);
    assert property (@(posedge clk) disable iff (reset)
        local_conflict |-> port_cfg_valid == '0 && port_cfg_rsp_ready == '0 && !cfg_ready);
    assert property (@(posedge clk) disable iff (reset)
        port_rsp_fire |-> cfg_state_q == CFG_WAIT && selected_match && cfg_rsp_target == target_q);
    assert property (@(posedge clk) disable iff (reset)
        !port_rsp_fire |=> $stable({grant_active, grant_read, grant_write, grant_window_base, grant_window_end}));
    assert property (@(posedge clk) disable iff (reset)
        !(grant_active[0] && grant_active[1] && (grant_write[0] || grant_write[1])
        && grant_window_base[0] < grant_window_end[1] && grant_window_base[1] < grant_window_end[0]));
    assert property (@(posedge clk) disable iff (reset)
        cfg_rsp_valid && !cfg_rsp_ready |=> cfg_rsp_valid &&
        $stable({cfg_rsp_target, cfg_rsp_tag, cfg_rsp_status}));
    assert property (@(posedge clk) disable iff (reset)
        cfg_state_q == CFG_WAIT && selected_blocked_q |-> port_cfg_rsp_ready == '0 && !cfg_rsp_valid);
    for (genvar p = 0; p < 2; ++p) begin : g_hold
        assert property (@(posedge clk) disable iff (reset)
            port_cfg_valid[p] && !port_cfg_ready[p] |=> port_cfg_valid[p]
            && $stable({port_cfg_enable[p], port_cfg_allow_read[p], port_cfg_allow_write[p],
                        port_cfg_window_base[p], port_cfg_window_end[p], port_cfg_tag[p]}));
    end
`endif
endmodule
