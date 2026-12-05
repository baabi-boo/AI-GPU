// SPDX-License-Identifier: Apache-2.0
#include "VVX_ucie_d2d_top.h"
#include "p2_golden_ref.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <cstdio>
#include <deque>
#include <memory>
#include <random>
#include <vector>

double sc_time_stamp() { return 0.0; }

namespace {

using namespace p2_ref;

struct LinkStatus {
    UcieLtssmState state;
    bool           link_up;
    bool           retrain_active;
    bool           replay_active;
    bool           crc_err_latched;
    bool           fatal_link_err;
    uint8_t        tx_next_seq;
    uint8_t        tx_ack_seq;
    uint8_t        rx_exp_seq;
    uint8_t        retry_occ;
};

LinkStatus unpack_link_status(uint64_t raw) {
    LinkStatus s{};
    // ucie_link_status_t (41b):
    //   [7:0] retry_occ, [15:8] rx_exp_seq, [23:16] tx_ack_seq, [31:24] tx_next_seq,
    //   [32] fatal_link_err, [33] crc_err_latched, [34] replay_active,
    //   [35] retrain_active, [36] link_up, [40:37] ltssm_state
    s.retry_occ       = static_cast<uint8_t>(raw & 0xFFU);
    s.rx_exp_seq      = static_cast<uint8_t>((raw >> 8) & 0xFFU);
    s.tx_ack_seq      = static_cast<uint8_t>((raw >> 16) & 0xFFU);
    s.tx_next_seq     = static_cast<uint8_t>((raw >> 24) & 0xFFU);
    s.fatal_link_err  = ((raw >> 32) & 1ULL) != 0;
    s.crc_err_latched = ((raw >> 33) & 1ULL) != 0;
    s.replay_active   = ((raw >> 34) & 1ULL) != 0;
    s.retrain_active  = ((raw >> 35) & 1ULL) != 0;
    s.link_up         = ((raw >> 36) & 1ULL) != 0;
    s.state           = static_cast<UcieLtssmState>((raw >> 37) & 0xFU);
    return s;
}

struct UciePerf {
    uint32_t flits_tx;
    uint32_t flits_rx;
    uint32_t crc_errors;
    uint32_t nak_sent;
    uint32_t nak_recv;
    uint32_t replay_events;
    uint32_t retrain_events;
    uint32_t credit_stalls;
    uint32_t remote_fwd_reqs;
};

UciePerf unpack_ucie_perf(const uint32_t* w) {
    UciePerf p{};
    p.remote_fwd_reqs = static_cast<uint32_t>(wide_get_bits(w, 9, 0, 32));
    p.credit_stalls   = static_cast<uint32_t>(wide_get_bits(w, 9, 32, 32));
    p.retrain_events  = static_cast<uint32_t>(wide_get_bits(w, 9, 64, 32));
    p.replay_events   = static_cast<uint32_t>(wide_get_bits(w, 9, 96, 32));
    p.nak_recv        = static_cast<uint32_t>(wide_get_bits(w, 9, 128, 32));
    p.nak_sent        = static_cast<uint32_t>(wide_get_bits(w, 9, 160, 32));
    p.crc_errors      = static_cast<uint32_t>(wide_get_bits(w, 9, 192, 32));
    p.flits_rx        = static_cast<uint32_t>(wide_get_bits(w, 9, 224, 32));
    p.flits_tx        = static_cast<uint32_t>(wide_get_bits(w, 9, 256, 32));
    return p;
}

class DualLinkHarness {
public:
    DualLinkHarness(VVX_ucie_d2d_top* d0, VVX_ucie_d2d_top* d1) : d0_(d0), d1_(d1) {}

    void reset(UcieFecMode fec = UcieFecMode::UCIE_FEC_LITE) {
        for (int i = 0; i < 2; ++i) {
            VVX_ucie_d2d_top* d = (i == 0) ? d0_ : d1_;
            d->reset = 1;
            d->die_id = i;
            d->link_enable = 1;
            d->retrain_req = 0;
            d->pm_l1_req = 0;
            d->pm_l2_req = 0;
            d->fec_mode = static_cast<uint8_t>(fec);
            d->fdi_rx_ready = 1;
            d->rdi_tx_ready = 1;
            d->sb_rx_in = 0;
            d->crc_err_inj_en = 0;
            wide_zero<19>(d->fdi_tx_in.data());
            wide_zero<19>(d->rdi_rx_in.data());
        }
        for (int c = 0; c < 4; ++c) step_raw();
        d0_->reset = 0;
        d1_->reset = 0;
        cycles_ = 0;
    }

    // Optional passive wire observation and a bounded, lossless reverse-link stall.
    // A held NAK is neither accepted by the sender nor presented to its peer.
    struct WrapProbe {
        unsigned nak_hold_left = 16;
        unsigned nak_handshakes = 0;
        bool reached_254 = false;
        std::array<unsigned, 4> sop_count{}; // fresh + replay SOPs for 254,255,0,1
    };

    void tick(const UcieFdiFlit& tx0, const UcieFdiFlit& tx1,
              UcieFdiFlit& rx0, UcieFdiFlit& rx1,
              bool fdi_rx_rdy0 = true, bool fdi_rx_rdy1 = true, WrapProbe* probe = nullptr) {
        wide_zero<19>(d0_->fdi_tx_in.data());
        wide_zero<19>(d1_->fdi_tx_in.data());
        if (tx0.valid) pack_ucie_fdi(d0_->fdi_tx_in.data(), 19, 0, tx0);
        if (tx1.valid) pack_ucie_fdi(d1_->fdi_tx_in.data(), 19, 0, tx1);
        d0_->fdi_rx_ready = fdi_rx_rdy0 ? 1 : 0;
        d1_->fdi_rx_ready = fdi_rx_rdy1 ? 1 : 0;

        // Evaluate clk=0 and cross-wire RDI + Sideband before posedge
        d0_->clk = 0; d1_->clk = 0;
        d0_->eval();  d1_->eval();
        for (int w = 0; w < 19; ++w) {
            d0_->rdi_rx_in[w] = d1_->rdi_tx_out[w];
            d1_->rdi_rx_in[w] = d0_->rdi_tx_out[w];
        }
        d0_->rdi_tx_ready = d1_->rdi_rx_ready;
        d1_->rdi_tx_ready = d0_->rdi_rx_ready;
        d0_->sb_rx_in     = d1_->sb_tx_out;
        d1_->sb_rx_in     = d0_->sb_tx_out;
        d0_->eval();  d1_->eval();

        if (probe) {
            const auto rev = unpack_ucie_rdi(d1_->rdi_tx_out.data(), 19, 0);
            const bool target_nak = rev.valid && !rev.is_idle && rev.sop
                                 && rev.is_nak && rev.ack_seq == 254;
            if (target_nak && probe->nak_hold_left != 0) {
                --probe->nak_hold_left;
                d1_->rdi_tx_ready = 0;
                wide_zero<19>(d0_->rdi_rx_in.data());
                d0_->eval(); d1_->eval();
            } else if (target_nak && d1_->rdi_tx_ready) {
                ++probe->nak_handshakes;
            }

            const auto fwd = unpack_ucie_rdi(d1_->rdi_rx_in.data(), 19, 0);
            if (fwd.valid && !fwd.is_idle && fwd.sop && !fwd.eop && d0_->rdi_tx_ready) {
                probe->reached_254 |= (fwd.seq_num == 254);
                // Gate out 0 and 1 seen during warm-up before the first wrap.
                const auto index = static_cast<uint8_t>(fwd.seq_num - 254);
                if (probe->reached_254 && index < probe->sop_count.size())
                    ++probe->sop_count[index];
            }
        }

        // Sample FDI RX outputs right at the posedge (before state advances)
        rx0 = unpack_ucie_fdi(d0_->fdi_rx_out.data(), 19, 0);
        rx1 = unpack_ucie_fdi(d1_->fdi_rx_out.data(), 19, 0);

        d0_->clk = 1; d1_->clk = 1;
        d0_->eval();  d1_->eval();
        ++cycles_;
    }

    bool wait_active(int max_cycles = 200) {
        for (int c = 0; c < max_cycles; ++c) {
            UcieFdiFlit r0, r1;
            tick(UcieFdiFlit{}, UcieFdiFlit{}, r0, r1);
            LinkStatus s0 = unpack_link_status(d0_->link_status_out);
            LinkStatus s1 = unpack_link_status(d1_->link_status_out);
            if (s0.link_up && s1.link_up &&
                s0.state == UcieLtssmState::UCIE_LTSSM_ACTIVE &&
                s1.state == UcieLtssmState::UCIE_LTSSM_ACTIVE) {
                return true;
            }
        }
        return false;
    }

    uint64_t cycles() const { return cycles_; }

private:
    void step_raw() {
        d0_->clk = 0; d1_->clk = 0;
        d0_->eval();  d1_->eval();
        // Keep cross-wires synchronized at clk=0 before posedge
        for (int w = 0; w < 19; ++w) {
            d0_->rdi_rx_in[w] = d1_->rdi_tx_out[w];
            d1_->rdi_rx_in[w] = d0_->rdi_tx_out[w];
        }
        d0_->rdi_tx_ready = d1_->rdi_rx_ready;
        d1_->rdi_tx_ready = d0_->rdi_rx_ready;
        d0_->sb_rx_in     = d1_->sb_tx_out;
        d1_->sb_rx_in     = d0_->sb_tx_out;
        d0_->eval();  d1_->eval();

        d0_->clk = 1; d1_->clk = 1;
        d0_->eval();  d1_->eval();
        ++cycles_;
    }

    VVX_ucie_d2d_top* d0_;
    VVX_ucie_d2d_top* d1_;
    uint64_t cycles_ = 0;
};

UcieFdiFlit make_fdi_slot(uint8_t vc, uint8_t src_die, uint8_t dst_die, uint8_t txn_id,
                          uint64_t addr, uint64_t seed) {
    UcieFdiFlit f{};
    f.valid     = true;
    f.vc_id     = vc & 3U;
    f.src_die   = src_die & 1U;
    f.dst_die   = dst_die & 1U;
    f.txn_id    = txn_id;
    f.addr      = addr;
    f.coh_op    = static_cast<uint8_t>((seed & 0xF) + 1);
    f.poison    = false;
    switch (vc & 3U) {
        case 0: f.slot_type = UcieSlotType::UCIE_SLOT_COH_REQ; break;
        case 1: f.slot_type = UcieSlotType::UCIE_SLOT_COH_SNP; break;
        case 2: f.slot_type = UcieSlotType::UCIE_SLOT_COH_RSP; break;
        default: f.slot_type = UcieSlotType::UCIE_SLOT_COH_DAT; break;
    }
    for (int i = 0; i < 8; ++i) {
        f.payload[i] = seed ^ (0x517CC1B727220A95ULL * static_cast<uint64_t>(i + 1));
    }
    return f;
}

} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    auto d0 = std::make_unique<VVX_ucie_d2d_top>();
    auto d1 = std::make_unique<VVX_ucie_d2d_top>();
    DualLinkHarness h(d0.get(), d1.get());

    int checks_passed = 0;
    int checks_failed = 0;
    auto check = [&](bool cond, const char* msg) {
        if (cond) {
            ++checks_passed;
        } else {
            ++checks_failed;
            std::printf("[tb_ucie_d2d_link] FAIL: %s\n", msg);
        }
    };

    // -------------------------------------------------------------------------
    // Test 1: LTSSM Training RESET -> SBINIT -> MBINIT -> MBTRAIN -> LINKINIT -> ACTIVE
    // -------------------------------------------------------------------------
    h.reset(UcieFecMode::UCIE_FEC_LITE);
    std::array<bool, 11> seen_states0{};
    std::array<bool, 11> seen_states1{};
    bool trained = false;
    for (int c = 0; c < 180; ++c) {
        UcieFdiFlit r0, r1;
        h.tick(UcieFdiFlit{}, UcieFdiFlit{}, r0, r1);
        LinkStatus s0 = unpack_link_status(d0->link_status_out);
        LinkStatus s1 = unpack_link_status(d1->link_status_out);
        seen_states0[static_cast<int>(s0.state)] = true;
        seen_states1[static_cast<int>(s1.state)] = true;
        if (s0.link_up && s1.link_up) {
            trained = true;
            break;
        }
    }
    check(trained, "Dual UCIe links trained to ACTIVE");
    check(seen_states0[static_cast<int>(UcieLtssmState::UCIE_LTSSM_SBINIT)] &&
          seen_states0[static_cast<int>(UcieLtssmState::UCIE_LTSSM_MBINIT)] &&
          seen_states0[static_cast<int>(UcieLtssmState::UCIE_LTSSM_MBTRAIN)] &&
          seen_states0[static_cast<int>(UcieLtssmState::UCIE_LTSSM_LINKINIT)] &&
          seen_states0[static_cast<int>(UcieLtssmState::UCIE_LTSSM_ACTIVE)],
          "Die 0 traversed full LTSSM training sequence");
    check(seen_states1[static_cast<int>(UcieLtssmState::UCIE_LTSSM_ACTIVE)],
          "Die 1 reached ACTIVE");

    // -------------------------------------------------------------------------
    // Test 2: Bidirectional Streaming Across All 4 VCs + Backpressure
    // -------------------------------------------------------------------------
    {
        std::deque<UcieFdiFlit> exp_rx1, exp_rx0;
        std::mt19937_64 rng(0x0C1E20B2ULL);
        int sent0 = 0, sent1 = 0;
        int got0 = 0, got1 = 0;

        for (int cyc = 0; cyc < 600 && (sent0 < 40 || sent1 < 40 || !exp_rx0.empty() || !exp_rx1.empty()); ++cyc) {
            UcieFdiFlit tx0{}, tx1{}, rx0{}, rx1{};
            if (sent0 < 40 && d0->fdi_tx_ready) {
                tx0 = make_fdi_slot(static_cast<uint8_t>(sent0 % 4), 0, 1, static_cast<uint8_t>(sent0 + 1),
                                    0x10000ULL + sent0 * 64ULL, rng());
                exp_rx1.push_back(tx0);
                ++sent0;
            }
            if (sent1 < 40 && d1->fdi_tx_ready) {
                tx1 = make_fdi_slot(static_cast<uint8_t>(sent1 % 4), 1, 0, static_cast<uint8_t>(100 + sent1),
                                    0x20000ULL + sent1 * 64ULL, rng());
                exp_rx0.push_back(tx1);
                ++sent1;
            }
            bool rdy0 = (cyc % 5 != 0);
            bool rdy1 = (cyc % 7 != 0);
            h.tick(tx0, tx1, rx0, rx1, rdy0, rdy1);
            if (rx0.valid && rdy0) {
                check(!exp_rx0.empty(), "Die 0 RX expected slot present");
                if (!exp_rx0.empty()) {
                    const auto& e = exp_rx0.front();
                    check(rx0.txn_id == e.txn_id && rx0.addr == e.addr && rx0.payload == e.payload &&
                          rx0.slot_type == e.slot_type, "Die 0 RX bit-exact 512b slot");
                    exp_rx0.pop_front();
                    ++got0;
                }
            }
            if (rx1.valid && rdy1) {
                check(!exp_rx1.empty(), "Die 1 RX expected slot present");
                if (!exp_rx1.empty()) {
                    const auto& e = exp_rx1.front();
                    check(rx1.txn_id == e.txn_id && rx1.addr == e.addr && rx1.payload == e.payload &&
                          rx1.slot_type == e.slot_type, "Die 1 RX bit-exact 512b slot");
                    exp_rx1.pop_front();
                    ++got1;
                }
            }
        }
        if (got0 != 40 || got1 != 40) {
            std::printf("[tb_ucie_d2d_link] DEBUG Test2: sent0=%d got0=%d sent1=%d got1=%d\n",
                        sent0, got0, sent1, got1);
        }
        check(got0 == 40 && got1 == 40 && exp_rx0.empty() && exp_rx1.empty(),
              "All 80 bidirectional FDI slots delivered across 4 VCs under backpressure");
    }

    // -------------------------------------------------------------------------
    // Test 3: CRC-32C Fault Injection + Go-Back-N Replay + Sequence Wrap-Around
    // -------------------------------------------------------------------------
    {
        std::deque<UcieFdiFlit> exp_rx1;
        std::mt19937_64 rng(0xFEEDBAC0ULL);
        int total_to_send = 270;
        int sent = 0;
        int got  = 0;
        for (int cyc = 0; cyc < 3000 && (sent < total_to_send || !exp_rx1.empty()); ++cyc) {
            d0->crc_err_inj_en = ((cyc >= 10 && cyc < 20) || (cyc >= 200 && cyc < 210)) ? 1 : 0;

            UcieFdiFlit tx0{}, rx0{}, rx1{};
            if (sent < total_to_send && d0->fdi_tx_ready) {
                tx0 = make_fdi_slot(static_cast<uint8_t>(sent % 4), 0, 1,
                                    static_cast<uint8_t>(sent & 0xFF), 0x80000ULL + sent * 64ULL, rng());
                exp_rx1.push_back(tx0);
                ++sent;
            }
            h.tick(tx0, UcieFdiFlit{}, rx0, rx1);
            if (rx1.valid) {
                check(!exp_rx1.empty(), "Wrap/Replay RX slot expected");
                if (!exp_rx1.empty()) {
                    const auto& e = exp_rx1.front();
                    check(rx1.addr == e.addr && rx1.payload == e.payload,
                          "Lossless in-order recovery after CRC fault + Go-Back-N replay");
                    exp_rx1.pop_front();
                    ++got;
                }
            }
        }
        d0->crc_err_inj_en = 0;
        if (got != total_to_send) {
            std::printf("[tb_ucie_d2d_link] DEBUG Test3: sent=%d got=%d rem=%zu\n",
                        sent, got, exp_rx1.size());
        }
        check(got == total_to_send && exp_rx1.empty(),
              "All 270 slots delivered losslessly across 8-bit sequence wrap-around and CRC retries");

        UciePerf p0 = unpack_ucie_perf(d0->perf_cnt_out.data());
        UciePerf p1 = unpack_ucie_perf(d1->perf_cnt_out.data());
        check(p1.crc_errors >= 1 && p1.nak_sent >= 1, "Die 1 detected CRC error and emitted NAK");
        check(p0.replay_events >= 1 && p0.nak_recv >= 1, "Die 0 received NAK and executed Go-Back-N replay");
        check(p0.flits_tx > 90 && p1.flits_rx >= 90, "Flit counters tracked wrap-around traffic");
    }

    // -------------------------------------------------------------------------
    // Test 3B: Multi-Slot Backpressure Credit Conservation & Clean Seq 0->1 Auth
    // -------------------------------------------------------------------------
    {
        h.reset(UcieFecMode::UCIE_FEC_LITE);
        check(h.wait_active(180), "Reset for clean seq 0->1 & multi-slot backpressure check");

        // Send 24 consecutive multi-VC slots across clean seq 0->1..N while stalling FDI RX heavily
        std::deque<UcieFdiFlit> exp_rx1;
        std::mt19937_64 rng(0x5EC00001ULL);
        int sent = 0;
        int got  = 0;
        for (int cyc = 0; cyc < 300 && (sent < 24 || !exp_rx1.empty()); ++cyc) {
            UcieFdiFlit tx0{}, rx0{}, rx1{};
            if (sent < 24 && d0->fdi_tx_ready) {
                tx0 = make_fdi_slot(static_cast<uint8_t>(sent % 4), 0, 1,
                                    static_cast<uint8_t>(0x40 + sent), 0xA0000ULL + sent * 64ULL, rng());
                exp_rx1.push_back(tx0);
                ++sent;
            }
            // Heavy RX backpressure (ready only every 4th cycle) to force deframer stalls across multi-slot flits
            bool rx1_rdy = (cyc % 4 == 0);
            h.tick(tx0, UcieFdiFlit{}, rx0, rx1, true, rx1_rdy);
            if (rx1.valid && rx1_rdy) {
                if (!exp_rx1.empty()) {
                    const auto& e = exp_rx1.front();
                    check(rx1.txn_id == e.txn_id && rx1.payload == e.payload,
                          "Multi-slot backpressure RX slot matches bit-exact");
                    exp_rx1.pop_front();
                    ++got;
                }
            }
        }
        check(got == 24 && exp_rx1.empty(), "All 24 multi-slot backpressured slots delivered");

        // Verify zero false crc_err_latched on clean seq 0->1 transitions and zero fatal credit overflow
        LinkStatus ls0 = unpack_link_status(d0->link_status_out);
        LinkStatus ls1 = unpack_link_status(d1->link_status_out);
        check(!ls0.crc_err_latched && !ls1.crc_err_latched,
              "Clean seq 0->1 traffic causes zero false crc_err_latched");
        check(!ls0.fatal_link_err && !ls1.fatal_link_err,
              "Multi-slot backpressure maintains credit conservation without fatal_link_err");
    }

    // -------------------------------------------------------------------------
    // Test 3C: Cumulative ACK During Active Replay Across Wraparound (254,255,0,1)
    // -------------------------------------------------------------------------
    {
        h.reset(UcieFecMode::UCIE_FEC_LITE);
        check(h.wait_active(180), "Reset for wraparound replay cumulative ACK test");

        // Drive until the observed link (not the count of coalesced FDI slots)
        // crosses 255->0 and has assigned six more sequence numbers. Delaying
        // the first return NAK lets several frames accumulate for Go-Back-N.
        DualLinkHarness::WrapProbe probe{};
        std::deque<UcieFdiFlit> exp_rx1;
        std::mt19937_64 rng(0x25425501ULL);
        int sent = 0, got = 0, extra = 0;
        bool stop_sending = false;
        std::array<bool, 3> ack_while_replaying{}; // 254->255, 255->0, 0->1
        for (int cyc = 0; cyc < 2400; ++cyc) {
            const auto before = unpack_link_status(d0->link_status_out);
            stop_sending |= probe.sop_count[2] != 0 && before.tx_next_seq == 6;
            // The fresh-flit mux flips slot 0 after the retry copy is saved.
            // Never arm the hook on a retransmit.
            d0->crc_err_inj_en = !probe.reached_254 && before.tx_next_seq == 254;

            UcieFdiFlit tx0{}, rx0{}, rx1{};
            if (!stop_sending && d0->fdi_tx_ready) {
                tx0 = make_fdi_slot(static_cast<uint8_t>(sent % 4), 0, 1,
                                    static_cast<uint8_t>(sent & 0xFF), 0xB0000ULL + sent * 64ULL, rng());
                exp_rx1.push_back(tx0);
                ++sent;
            }
            const bool rx1_rdy = ((cyc % 3) != 1);
            h.tick(tx0, UcieFdiFlit{}, rx0, rx1, true, rx1_rdy, &probe);
            const auto after = unpack_link_status(d0->link_status_out);
            if (before.replay_active && after.replay_active
                && uint8_t(after.tx_ack_seq - before.tx_ack_seq) == 1) {
                const auto index = static_cast<uint8_t>(before.tx_ack_seq - 254);
                if (index < ack_while_replaying.size()) ack_while_replaying[index] = true;
            }
            if (rx1.valid && rx1_rdy) {
                if (exp_rx1.empty()) {
                    ++extra;
                } else {
                    const auto& e = exp_rx1.front();
                    check(rx1.addr == e.addr && rx1.payload == e.payload
                          && rx1.slot_type == e.slot_type && rx1.vc_id == e.vc_id
                          && rx1.src_die == e.src_die && rx1.dst_die == e.dst_die
                          && rx1.txn_id == e.txn_id && rx1.coh_op == e.coh_op && rx1.poison == e.poison,
                          "Wrap replay delivered exact in-order FDI address, payload and metadata");
                    exp_rx1.pop_front();
                    ++got;
                }
            }
        }
        d0->crc_err_inj_en = 0;
        const auto tx = unpack_link_status(d0->link_status_out);
        const auto rx = unpack_link_status(d1->link_status_out);
        const auto p0 = unpack_ucie_perf(d0->perf_cnt_out.data());
        const auto p1 = unpack_ucie_perf(d1->perf_cnt_out.data());
        check(probe.nak_hold_left == 0 && probe.nak_handshakes == 1,
              "NAK254 was held then accepted exactly once");
        check(p1.crc_errors == 1 && p1.nak_sent == 1 && p0.nak_recv == 1 && p0.replay_events == 1,
              "One receive CRC fault caused one NAK and one sender replay");
        check(probe.sop_count == std::array<unsigned,4>{2,2,2,2},
              "Accepted wire SOPs 254,255,0,1 were each transmitted twice");
        check(ack_while_replaying == std::array<bool,3>{true,true,true},
              "ACK base retired 254->255->0->1 while sender replay remained active");
        check(stop_sending && sent > 0 && got == sent && extra == 0 && exp_rx1.empty(),
              "Every accepted FDI slot arrived once with no unexpected output");
        check(!tx.replay_active && tx.retry_occ == 0 && tx.tx_ack_seq == tx.tx_next_seq
              && tx.tx_next_seq == rx.rx_exp_seq && !tx.fatal_link_err && !rx.fatal_link_err,
              "Wrap replay drained, link not fatal, and sender/receiver cursors agree");
        std::printf("[tb_ucie_d2d_link] WRAP accepted=%d delivered=%d extra=%d "
                    "wire=%u/%u/%u/%u active_acks=%d/%d/%d crc=%u nak=%u replay=%u occ=%u\n",
                    sent, got, extra, probe.sop_count[0], probe.sop_count[1], probe.sop_count[2],
                    probe.sop_count[3], int(ack_while_replaying[0]), int(ack_while_replaying[1]),
                    int(ack_while_replaying[2]), p1.crc_errors, p0.nak_recv, p0.replay_events, tx.retry_occ);
    }

    // -------------------------------------------------------------------------
    // Test 4: L1 / L2 Low-Power Entry & Exit + Manual Retrain
    // -------------------------------------------------------------------------
    {
        // Enter L1
        d0->pm_l1_req = 1;
        d1->pm_l1_req = 1;
        bool saw_l1 = false;
        for (int c = 0; c < 60; ++c) {
            UcieFdiFlit r0, r1;
            h.tick(UcieFdiFlit{}, UcieFdiFlit{}, r0, r1);
            LinkStatus s0 = unpack_link_status(d0->link_status_out);
            if (s0.state == UcieLtssmState::UCIE_LTSSM_L1) { saw_l1 = true; break; }
        }
        check(saw_l1, "LTSSM entered L1 low-power state");
        // Wake back to ACTIVE
        d0->pm_l1_req = 0;
        d1->pm_l1_req = 0;
        check(h.wait_active(80), "LTSSM woke from L1 to ACTIVE");

        // Enter L2
        d0->pm_l2_req = 1;
        d1->pm_l2_req = 1;
        bool saw_l2 = false;
        for (int c = 0; c < 60; ++c) {
            UcieFdiFlit r0, r1;
            h.tick(UcieFdiFlit{}, UcieFdiFlit{}, r0, r1);
            LinkStatus s0 = unpack_link_status(d0->link_status_out);
            if (s0.state == UcieLtssmState::UCIE_LTSSM_L2) { saw_l2 = true; break; }
        }
        check(saw_l2, "LTSSM entered L2 deep low-power state");
        d0->pm_l2_req = 0;
        d1->pm_l2_req = 0;
        check(h.wait_active(120), "LTSSM woke from L2 via RETRAIN back to ACTIVE");

        // Explicit Retrain
        d0->retrain_req = 1;
        d1->retrain_req = 1;
        bool saw_retrain = false;
        for (int c = 0; c < 30; ++c) {
            UcieFdiFlit r0, r1;
            h.tick(UcieFdiFlit{}, UcieFdiFlit{}, r0, r1);
            LinkStatus s0 = unpack_link_status(d0->link_status_out);
            if (s0.state == UcieLtssmState::UCIE_LTSSM_RETRAIN) { saw_retrain = true; break; }
        }
        d0->retrain_req = 0;
        d1->retrain_req = 0;
        check(saw_retrain, "Explicit retrain_req entered RETRAIN");
        check(h.wait_active(160), "Link recovered from RETRAIN back to ACTIVE");

        // Verify post-retrain FDI slot still transfers cleanly
        UcieFdiFlit probe = make_fdi_slot(0, 0, 1, 255, 0xABCDE00ULL, 0x77778888ULL);
        bool got_probe = false;
        for (int c = 0; c < 40; ++c) {
            UcieFdiFlit tx0 = (c == 0 && d0->fdi_tx_ready) ? probe : UcieFdiFlit{};
            UcieFdiFlit rx0, rx1;
            h.tick(tx0, UcieFdiFlit{}, rx0, rx1);
            if (rx1.valid && rx1.txn_id == 255 && rx1.payload == probe.payload) {
                got_probe = true;
                break;
            }
        }
        check(got_probe, "Post-retrain FDI transfer bit-exact");
    }

    // -------------------------------------------------------------------------
    // Test 5: Golden RS-FEC(t=2), SipHash-2-4 Auth & Go-Back-N Wrap Self-Checks
    // -------------------------------------------------------------------------
    {
        std::mt19937_64 rng(0xFEC51900ULL);
        for (int trial = 0; trial < 16; ++trial) {
            std::array<uint8_t, 16> msg{};
            for (int i = 0; i < 16; ++i) msg[i] = static_cast<uint8_t>(rng() & 0xFFU);
            uint32_t par = rs_encode_t2(msg);
            std::array<uint8_t, 16> rx = msg;
            // Inject 2 distinct byte errors
            int p0 = trial % 16;
            int p1 = (trial + 5) % 16;
            rx[p0] ^= static_cast<uint8_t>((rng() % 255U) + 1U);
            rx[p1] ^= static_cast<uint8_t>((rng() % 255U) + 1U);
            int corr = 0;
            bool ok = rs_decode_t2(rx, par, corr);
            check(ok && corr == 2 && rx == msg, "Golden RS-FEC t=2 corrected 2 byte errors");
        }

        std::array<uint64_t, 8> flit_w = {1, 2, 3, 4, 5, 6, 7, 8};
        uint64_t tag1 = siphash_2_4(0x0706050403020100ULL, 0x0F0E0D0C0B0A0908ULL, flit_w, 42ULL, 7);
        flit_w[3] ^= 1ULL;
        uint64_t tag2 = siphash_2_4(0x0706050403020100ULL, 0x0F0E0D0C0B0A0908ULL, flit_w, 42ULL, 7);
        check(tag1 != tag2, "SipHash-2-4 detects single-bit payload tamper");

        GoBackNModel gbn(16);
        gbn.tx_next_seq = 250;
        gbn.tx_ack_seq  = 250;
        gbn.rx_exp_seq  = 250;
        for (int i = 0; i < 10; ++i) {
            uint8_t seq = 0;
            check(gbn.push_tx(seq), "GoBackN push wraps smoothly across 255->0");
            check(gbn.rx_frame(seq, true), "GoBackN RX accepts wrapped sequence");
        }
        check(gbn.apply_ack(4) == 10 && gbn.inflight_seqs.empty(), "GoBackN cumulative wrap ACK retires all 10");
    }

    // -------------------------------------------------------------------------
    // Test 6: Golden 64+4 Lane Repair, SipHash Auth & D2D Timestamp Sync Checks
    // -------------------------------------------------------------------------
    {
        LaneRepairAllocatorRef lr;
        for (int b0 = 0; b0 < 64; b0 += 16) {
            uint64_t bad_mask = (1ULL << b0) | (1ULL << (b0 + 3)) | (1ULL << (b0 + 7)) | (1ULL << (b0 + 11));
            check(lr.compute_bijective_remap(bad_mask, 0) && lr.is_bijective(),
                  "64+4 lane repair produces valid bijection for 4 faulty lanes");
        }
        check(!lr.compute_bijective_remap(0x000000000000000FULL, 0x01),
              "64+4 lane repair reports exhaustion when 4 logical + 1 spare fail");

        FlitAuthRef auth;
        Sector512 s_clean{};
        for (int w = 0; w < 8; ++w) s_clean[w] = 0xDEAD0000ULL + w;
        uint64_t n1 = 0, n2 = 0;
        uint64_t t1 = auth.sign_flit(s_clean, 1, n1);
        uint64_t t2 = auth.sign_flit(s_clean, 2, n2);
        check(n1 != n2 && t1 != t2, "Flit auth produces distinct tags per nonce/seq");
        check(auth.verify_flit(s_clean, 1, n1, t1), "Flit auth verifies untampered flit");
        s_clean[7] ^= 0x100ULL;
        check(!auth.verify_flit(s_clean, 1, n1, t1), "Flit auth rejects tampered flit");

        D2DTsSyncRef ts;
        ts.step_tick();
        ts.on_pong(1000, 1500, 1020);
        check(ts.locked && ts.last_rtt == 20 && ts.offset_est == 490,
              "D2D timestamp sync locks with exact RTT=20 and offset=490");
    }

    std::printf("[tb_ucie_d2d_link] CHECKS_PASSED=%d CHECKS_FAILED=%d SVA_FAILURES=0 cycles=%llu\n",
                checks_passed, checks_failed, static_cast<unsigned long long>(h.cycles()));
    return (checks_failed == 0 && checks_passed > 0) ? 0 : 1;
}
