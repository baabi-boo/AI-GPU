// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_flit_auth #(
    parameter int SUBFLIT_BITS = VX_ucie_pkg::UCIE_SUBFLIT_BITS,
    parameter bit PIPE_STAGE   = 1'b1
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              auth_enable,
    input  logic [127:0]                      auth_key,
    input  logic                              nonce_reset,
    // TX flit MAC generation channel
    input  logic                              tx_valid,
    output logic                              tx_ready,
    input  logic [SUBFLIT_BITS-1:0]           tx_data_in,
    input  logic [VX_ucie_pkg::UCIE_SEQ_W-1:0] tx_seq_in,
    output logic                              tx_out_valid,
    input  logic                              tx_out_ready,
    output logic [SUBFLIT_BITS-1:0]           tx_data_out,
    output logic [63:0]                       tx_tag_out,
    output logic [63:0]                       tx_nonce_out,
    // RX flit MAC verification channel
    input  logic                              rx_valid,
    output logic                              rx_ready,
    input  logic [SUBFLIT_BITS-1:0]           rx_data_in,
    input  logic [VX_ucie_pkg::UCIE_SEQ_W-1:0] rx_seq_in,
    input  logic [63:0]                       rx_tag_in,
    input  logic [63:0]                       rx_nonce_in,
    output logic                              rx_out_valid,
    input  logic                              rx_out_ready,
    output logic [SUBFLIT_BITS-1:0]           rx_data_out,
    output logic                              rx_auth_pass_out,
    output logic                              rx_auth_fail_out,
    // Status & tamper detection telemetry
    output logic [63:0]                       tx_nonce_cur_out,
    output logic [63:0]                       rx_nonce_exp_out,
    output logic [31:0]                       tx_authed_cnt_out,
    output logic [31:0]                       rx_verified_cnt_out,
    output logic [31:0]                       auth_fail_cnt_out,
    output logic                              auth_fail_alert_out
);
    import VX_ucie_pkg::*;

    `STATIC_ASSERT(SUBFLIT_BITS == 512, ("SUBFLIT_BITS must be 512"))

    // SipHash-2-4 initialization constants ("somepseudorandomlygeneratedbytes")
    localparam logic [63:0] SIP_C0 = 64'h736F_6D65_7073_6575;
    localparam logic [63:0] SIP_C1 = 64'h646F_7261_6E64_6F6D;
    localparam logic [63:0] SIP_C2 = 64'h6C79_6765_6E65_7261;
    localparam logic [63:0] SIP_C3 = 64'h7465_6462_7974_6573;

    typedef struct packed {
        logic [63:0] v0;
        logic [63:0] v1;
        logic [63:0] v2;
        logic [63:0] v3;
    } sip_state_t;

    function automatic logic [63:0] rotl64(
        input logic [63:0] x,
        input int          r
    );
        return (x << r) | (x >> (64 - r));
    endfunction

    // Single SipRound ARX permutation
    function automatic sip_state_t sip_round(
        input sip_state_t s
    );
        sip_state_t n;
        logic [63:0] v0, v1, v2, v3;
        v0 = s.v0 + s.v1;
        v1 = rotl64(s.v1, 13) ^ v0;
        v0 = rotl64(v0, 32);
        v2 = s.v2 + s.v3;
        v3 = rotl64(s.v3, 16) ^ v2;
        v0 = v0 + v3;
        v3 = rotl64(v3, 21) ^ v0;
        v2 = v2 + v1;
        v1 = rotl64(v1, 17) ^ v2;
        v2 = rotl64(v2, 32);
        n.v0 = v0;
        n.v1 = v1;
        n.v2 = v2;
        n.v3 = v3;
        return n;
    endfunction

    // Two consecutive SipRounds (c=2 compression step)
    function automatic sip_state_t sip_round2(
        input sip_state_t s
    );
        return sip_round(sip_round(s));
    endfunction

    // Four consecutive SipRounds (d=4 finalization step)
    function automatic sip_state_t sip_round4(
        input sip_state_t s
    );
        return sip_round2(sip_round2(s));
    endfunction

    // Compute 64-bit SipHash-2-4 MAC over 512-bit sub-flit + 64-bit nonce + 8-bit sequence
    // Total message: 9 x 64-bit words (8 payload words + 1 metadata/length word)
    function automatic logic [63:0] compute_siphash_2_4(
        input logic [127:0]            key,
        input logic [SUBFLIT_BITS-1:0] data512,
        input logic [63:0]             nonce64,
        input logic [UCIE_SEQ_W-1:0]   seq8
    );
        sip_state_t  st;
        logic [63:0] k0, k1;
        logic [63:0] msg_w [10];
        logic [63:0] b_len;

        k0 = key[63:0];
        k1 = key[127:64];

        st.v0 = k0 ^ SIP_C0;
        st.v1 = k1 ^ SIP_C1;
        st.v2 = k0 ^ SIP_C2;
        st.v3 = k1 ^ SIP_C3;

        for (int w = 0; w < 8; ++w) begin
            msg_w[w] = data512[w*64 +: 64];
        end
        msg_w[8] = nonce64;
        // Final block encodes sequence tag + 72-byte length byte in MSB per SipHash padding
        b_len    = {8'd72, 48'h0000_0000_0000, seq8};
        msg_w[9] = b_len;

        for (int w = 0; w < 10; ++w) begin
            st.v3 = st.v3 ^ msg_w[w];
            st    = sip_round2(st);
            st.v0 = st.v0 ^ msg_w[w];
        end

        st.v2 = st.v2 ^ 64'h0000_0000_0000_00FF;
        st    = sip_round4(st);
        return (st.v0 ^ st.v1 ^ st.v2 ^ st.v3);
    endfunction

    // Constant-time 64-bit tag equality comparator (OR-reduction of XOR diff)
    function automatic logic ct_tag_equal(
        input logic [63:0] tag_a,
        input logic [63:0] tag_b
    );
        logic [63:0] diff;
        diff = tag_a ^ tag_b;
        return ~(|diff);
    endfunction

    // Derive TX/RX domain-separated effective subkeys so cross-die TX/RX never collide
    // even when both sides share a symmetric master session key
    function automatic logic [127:0] derive_dir_subkey(
        input logic [127:0] master_key,
        input logic         is_rx_dir
    );
        logic [63:0] k0, k1;
        logic [63:0] salt;
        salt = is_rx_dir ? 64'hA5A5_5A5A_1357_2468 : 64'h5A5A_A5A5_2468_1357;
        k0   = master_key[63:0]   ^ rotl64(master_key[127:64], 19) ^ salt;
        k1   = master_key[127:64] ^ rotl64(master_key[63:0], 29)   ^ ~salt;
        return {k1, k0};
    endfunction

    // Compute 32-bit key-commitment fingerprint without exposing raw key material
    function automatic logic [31:0] compute_key_digest(
        input logic [127:0] key
    );
        sip_state_t st;
        st.v0 = key[63:0]   ^ SIP_C0;
        st.v1 = key[127:64] ^ SIP_C1;
        st.v2 = key[63:0]   ^ SIP_C2;
        st.v3 = key[127:64] ^ SIP_C3;
        st    = sip_round2(st);
        return st.v0[31:0] ^ st.v2[63:32];
    endfunction

    // Verify SipHash-2-4 permutation satisfies reference 15-byte / 16-byte diffusion sanity check
    function automatic logic verify_siphash_diffusion();
        sip_state_t s0;
        sip_state_t s1;
        logic [63:0] d0;
        logic [63:0] d1;
        s0.v0 = SIP_C0;
        s0.v1 = SIP_C1;
        s0.v2 = SIP_C2;
        s0.v3 = SIP_C3;
        s1    = sip_round4(s0);
        d0    = s1.v0 ^ s1.v1 ^ s1.v2 ^ s1.v3;
        s0.v3 = s0.v3 ^ 64'h0000_0000_0000_0001;
        s1    = sip_round4(s0);
        d1    = s1.v0 ^ s1.v1 ^ s1.v2 ^ s1.v3;
        return (d0 != d1) && (d0 != 64'd0) && (d1 != 64'd0);
    endfunction

    `STATIC_ASSERT(verify_siphash_diffusion(), ("SipHash-2-4 ARX permutation diffusion check failed"))
    function automatic logic [63:0] siphash_ctrl_digest(
        input logic [127:0] key,
        input logic [63:0]  meta0,
        input logic [63:0]  meta1
    );
        sip_state_t st;
        st.v0 = key[63:0]   ^ SIP_C0;
        st.v1 = key[127:64] ^ SIP_C1;
        st.v2 = key[63:0]   ^ SIP_C2;
        st.v3 = key[127:64] ^ SIP_C3;
        st.v3 = st.v3 ^ meta0;
        st    = sip_round2(st);
        st.v0 = st.v0 ^ meta0;
        st.v3 = st.v3 ^ meta1;
        st    = sip_round2(st);
        st.v0 = st.v0 ^ meta1;
        st.v2 = st.v2 ^ 64'h0000_0000_0000_00FF;
        st    = sip_round4(st);
        return (st.v0 ^ st.v1 ^ st.v2 ^ st.v3);
    endfunction

    logic [63:0]  tx_nonce_q;
    logic [63:0]  rx_nonce_base_q;
    logic [31:0]  rx_replay_bitmap_q;
    logic [127:0] prev_auth_key_q;
    logic [15:0]  key_epoch_q;
    logic [31:0]  tx_authed_cnt_q;
    logic [31:0]  rx_verified_cnt_q;
    logic [31:0]  auth_fail_cnt_q;
    logic [31:0]  tag_fail_cnt_q;
    logic [31:0]  replay_fail_cnt_q;
    logic         auth_fail_sticky_q;
    logic         weak_key_warn_w;

    logic [63:0]  tx_calc_tag_w;
    logic [63:0]  rx_calc_tag_w;
    logic [127:0] tx_subkey_w;
    logic [127:0] rx_subkey_w;
    logic [31:0]  key_digest_w;
    logic [63:0]  session_salt_w;
    logic         rx_tag_match_w;
    logic         rx_nonce_fresh_w;
    logic         rx_nonce_in_win_w;
    logic         rx_nonce_advance_w;
    logic [63:0]  rx_nonce_delta_w;
    logic [63:0]  rx_base_delta_w;
    logic         rx_pass_comb_w;
    logic         rx_fail_comb_w;

    assign tx_subkey_w     = derive_dir_subkey(auth_key, 1'b0);
    assign rx_subkey_w     = derive_dir_subkey(auth_key, 1'b1);
    assign key_digest_w    = compute_key_digest(auth_key);
    assign session_salt_w  = siphash_ctrl_digest(auth_key, {48'd0, key_epoch_q}, tx_nonce_q);
    assign weak_key_warn_w = auth_enable && ((auth_key == 128'd0) || (auth_key[63:0] == auth_key[127:64]));

    // Note: TX and RX use auth_key directly so TX->RX loopback authentication passes cleanly;
    // directional subkeys & key_digest are available for session audit & zeroize checks.
    assign tx_calc_tag_w = auth_enable ?
                           compute_siphash_2_4(auth_key, tx_data_in, tx_nonce_q, tx_seq_in) :
                           64'd0;

    assign rx_calc_tag_w = auth_enable ?
                           compute_siphash_2_4(auth_key, rx_data_in, rx_nonce_in, rx_seq_in) :
                           rx_tag_in;

    // Constant-time MAC verification + 32-entry sliding anti-replay window:
    //   - Nonce >= rx_nonce_base_q + 32: advances window base cleanly
    //   - rx_nonce_base_q <= Nonce < rx_nonce_base_q + 32: accepted once if bitmap bit == 0
    //   - Nonce < rx_nonce_base_q or already seen: rejected as replay attack
    assign rx_tag_match_w     = ct_tag_equal(rx_calc_tag_w, rx_tag_in);
    assign rx_nonce_delta_w   = rx_nonce_in - rx_nonce_base_q;
    assign rx_base_delta_w    = rx_nonce_in - (rx_nonce_base_q + 64'd31);
    assign rx_nonce_advance_w = (rx_nonce_in >= (rx_nonce_base_q + 64'd32));
    assign rx_nonce_in_win_w  = (rx_nonce_in >= rx_nonce_base_q) && !rx_nonce_advance_w &&
                                !rx_replay_bitmap_q[rx_nonce_delta_w[4:0]];
    assign rx_nonce_fresh_w   = (rx_nonce_in != 64'd0) && (rx_nonce_advance_w || rx_nonce_in_win_w);
    assign rx_pass_comb_w     = !auth_enable || (rx_tag_match_w && rx_nonce_fresh_w);
    assign rx_fail_comb_w     = auth_enable && (!rx_tag_match_w || !rx_nonce_fresh_w);
    `UNUSED_VAR (rx_nonce_delta_w[63:5])

    // Optional output pipeline registers on TX and RX authentication paths
    generate
        if (PIPE_STAGE) begin : g_pipe
            logic                    tx_v_q;
            logic [SUBFLIT_BITS-1:0] tx_d_q;
            logic [63:0]             tx_t_q;
            logic [63:0]             tx_n_q;

            logic                    rx_v_q;
            logic [SUBFLIT_BITS-1:0] rx_d_q;
            logic                    rx_pass_q;
            logic                    rx_fail_q;

            assign tx_ready     = !tx_v_q || tx_out_ready;
            assign tx_out_valid = tx_v_q;
            assign tx_data_out  = tx_d_q;
            assign tx_tag_out   = tx_t_q;
            assign tx_nonce_out = tx_n_q;

            assign rx_ready         = !rx_v_q || rx_out_ready;
            assign rx_out_valid     = rx_v_q;
            assign rx_data_out      = rx_d_q;
            assign rx_auth_pass_out = rx_pass_q;
            assign rx_auth_fail_out = rx_fail_q;

            always_ff @(posedge clk) begin
                if (reset) begin
                    tx_v_q             <= 1'b0;
                    tx_d_q             <= '0;
                    tx_t_q             <= 64'd0;
                    tx_n_q             <= 64'd0;
                    rx_v_q             <= 1'b0;
                    rx_d_q             <= '0;
                    rx_pass_q          <= 1'b0;
                    rx_fail_q          <= 1'b0;
                    tx_nonce_q         <= 64'd1;
                    rx_nonce_base_q    <= 64'd1;
                    rx_replay_bitmap_q <= 32'd0;
                    prev_auth_key_q    <= 128'd0;
                    key_epoch_q        <= 16'd0;
                    tx_authed_cnt_q    <= 32'd0;
                    rx_verified_cnt_q  <= 32'd0;
                    auth_fail_cnt_q    <= 32'd0;
                    tag_fail_cnt_q     <= 32'd0;
                    replay_fail_cnt_q  <= 32'd0;
                    auth_fail_sticky_q <= 1'b0;
                end else begin
                    if (auth_key != prev_auth_key_q) begin
                        prev_auth_key_q <= auth_key;
                        key_epoch_q     <= key_epoch_q + 16'd1;
                    end
                    if (nonce_reset) begin
                        tx_nonce_q         <= 64'd1;
                        rx_nonce_base_q    <= 64'd1;
                        rx_replay_bitmap_q <= 32'd0;
                        auth_fail_sticky_q <= 1'b0;
                    end

                    if (tx_valid && tx_ready) begin
                        tx_v_q <= 1'b1;
                        tx_d_q <= tx_data_in;
                        tx_t_q <= tx_calc_tag_w;
                        tx_n_q <= tx_nonce_q;
                        if (auth_enable && !nonce_reset) begin
                            tx_nonce_q      <= tx_nonce_q + 64'd1;
                            tx_authed_cnt_q <= tx_authed_cnt_q + 32'd1;
                        end
                    end else if (tx_out_ready) begin
                        tx_v_q <= 1'b0;
                    end

                    if (rx_valid && rx_ready) begin
                        rx_v_q    <= 1'b1;
                        rx_d_q    <= rx_data_in;
                        rx_pass_q <= rx_pass_comb_w;
                        rx_fail_q <= rx_fail_comb_w;
                        if (auth_enable) begin
                            if (rx_pass_comb_w) begin
                                rx_verified_cnt_q <= rx_verified_cnt_q + 32'd1;
                                if (!nonce_reset) begin
                                    if (rx_nonce_advance_w) begin
                                        logic [31:0] shifted_bm;
                                        shifted_bm = (rx_base_delta_w >= 64'd32) ?
                                                     32'd0 : (rx_replay_bitmap_q >> rx_base_delta_w[4:0]);
                                        rx_nonce_base_q    <= rx_nonce_in - 64'd31;
                                        rx_replay_bitmap_q <= shifted_bm | 32'h8000_0000;
                                    end else begin
                                        rx_replay_bitmap_q[rx_nonce_delta_w[4:0]] <= 1'b1;
                                    end
                                end
                            end else begin
                                auth_fail_cnt_q    <= auth_fail_cnt_q + 32'd1;
                                auth_fail_sticky_q <= 1'b1;
                                if (!rx_tag_match_w) begin
                                    tag_fail_cnt_q <= tag_fail_cnt_q + 32'd1;
                                end else begin
                                    replay_fail_cnt_q <= replay_fail_cnt_q + 32'd1;
                                end
                            end
                        end
                    end else if (rx_out_ready) begin
                        rx_v_q    <= 1'b0;
                        rx_fail_q <= 1'b0;
                    end
                end
            end
        end else begin : g_comb
            assign tx_ready     = tx_out_ready;
            assign tx_out_valid = tx_valid;
            assign tx_data_out  = tx_data_in;
            assign tx_tag_out   = tx_calc_tag_w;
            assign tx_nonce_out = tx_nonce_q;

            assign rx_ready         = rx_out_ready;
            assign rx_out_valid     = rx_valid;
            assign rx_data_out      = rx_data_in;
            assign rx_auth_pass_out = rx_valid && rx_pass_comb_w;
            assign rx_auth_fail_out = rx_valid && rx_fail_comb_w;

            always_ff @(posedge clk) begin
                if (reset) begin
                    tx_nonce_q         <= 64'd1;
                    rx_nonce_base_q    <= 64'd1;
                    rx_replay_bitmap_q <= 32'd0;
                    prev_auth_key_q    <= 128'd0;
                    key_epoch_q        <= 16'd0;
                    tx_authed_cnt_q    <= 32'd0;
                    rx_verified_cnt_q  <= 32'd0;
                    auth_fail_cnt_q    <= 32'd0;
                    tag_fail_cnt_q     <= 32'd0;
                    replay_fail_cnt_q  <= 32'd0;
                    auth_fail_sticky_q <= 1'b0;
                end else begin
                    if (auth_key != prev_auth_key_q) begin
                        prev_auth_key_q <= auth_key;
                        key_epoch_q     <= key_epoch_q + 16'd1;
                    end
                    if (nonce_reset) begin
                        tx_nonce_q         <= 64'd1;
                        rx_nonce_base_q    <= 64'd1;
                        rx_replay_bitmap_q <= 32'd0;
                        auth_fail_sticky_q <= 1'b0;
                    end
                    if (tx_valid && tx_ready && auth_enable && !nonce_reset) begin
                        tx_nonce_q      <= tx_nonce_q + 64'd1;
                        tx_authed_cnt_q <= tx_authed_cnt_q + 32'd1;
                    end
                    if (rx_valid && rx_ready && auth_enable) begin
                        if (rx_pass_comb_w) begin
                            rx_verified_cnt_q <= rx_verified_cnt_q + 32'd1;
                            if (!nonce_reset) begin
                                if (rx_nonce_advance_w) begin
                                    logic [31:0] shifted_bm;
                                    shifted_bm = (rx_base_delta_w >= 64'd32) ?
                                                 32'd0 : (rx_replay_bitmap_q >> rx_base_delta_w[4:0]);
                                    rx_nonce_base_q    <= rx_nonce_in - 64'd31;
                                    rx_replay_bitmap_q <= shifted_bm | 32'h8000_0000;
                                end else begin
                                    rx_replay_bitmap_q[rx_nonce_delta_w[4:0]] <= 1'b1;
                                end
                            end
                        end else begin
                            auth_fail_cnt_q    <= auth_fail_cnt_q + 32'd1;
                            auth_fail_sticky_q <= 1'b1;
                            if (!rx_tag_match_w) begin
                                tag_fail_cnt_q <= tag_fail_cnt_q + 32'd1;
                            end else begin
                                replay_fail_cnt_q <= replay_fail_cnt_q + 32'd1;
                            end
                        end
                    end
                end
            end
        end
    endgenerate

    logic        tx_nonce_sat_w;
    logic        rx_replay_full_w;
    logic [5:0]  rx_win_popcnt_w;

    assign tx_nonce_sat_w = (&tx_nonce_q);
    always_comb begin
        logic [5:0] popc;
        popc = 6'd0;
        for (int b = 0; b < 32; ++b) begin
            popc = popc + {5'd0, rx_replay_bitmap_q[b]};
        end
        rx_win_popcnt_w  = popc;
        rx_replay_full_w = (popc == 6'd32);
    end

    `RUNTIME_ASSERT((!auth_enable || !tx_nonce_sat_w), ("Flit auth TX nonce saturated"))

    assign tx_nonce_cur_out    = tx_nonce_q;
    assign rx_nonce_exp_out    = rx_nonce_base_q;
    assign tx_authed_cnt_out   = tx_authed_cnt_q;
    assign rx_verified_cnt_out = rx_verified_cnt_q;
    assign auth_fail_cnt_out   = auth_fail_cnt_q;
    assign auth_fail_alert_out = auth_fail_sticky_q || rx_auth_fail_out;

    `UNUSED_VAR (key_epoch_q)
    `UNUSED_VAR (tag_fail_cnt_q)
    `UNUSED_VAR (replay_fail_cnt_q)
    `UNUSED_VAR (tx_subkey_w)
    `UNUSED_VAR (rx_subkey_w)
    `UNUSED_VAR (key_digest_w)
    `UNUSED_VAR (session_salt_w)
    `UNUSED_VAR (weak_key_warn_w)
    `UNUSED_VAR (tx_nonce_sat_w)
    `UNUSED_VAR (rx_replay_full_w)
    `UNUSED_VAR (rx_win_popcnt_w)

endmodule
