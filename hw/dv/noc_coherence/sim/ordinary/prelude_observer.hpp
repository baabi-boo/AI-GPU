// SPDX-License-Identifier: Apache-2.0
#pragma once
#include <array>
#include <cstdint>
#include <locale>
#include <ostream>
#include <sstream>
#include <stdexcept>

namespace normal_prelude {
using U64 = std::uint64_t;
struct PostRise {
    std::array<unsigned, 2> clock, reset, id;
    std::array<U64, 2> status;
};
template<class Dut> constexpr PostRise read_post_rise(const Dut& a, const Dut& b) {
    return {{unsigned(a.clk), unsigned(b.clk)}, {unsigned(a.reset), unsigned(b.reset)},
            {unsigned(a.die_id), unsigned(b.die_id)}, {U64(a.ucie_status_out), U64(b.ucie_status_out)}};
}
// Same training completion predicate as the pinned harness: BOTH links up and
// LTSSMs ACTIVE on the SAME observed rising edge. Keep the entire public status.
constexpr unsigned ltssm(U64 status) { return unsigned((status >> 37) & 15); }
constexpr bool link_up(U64 status) { return ((status >> 36) & 1) != 0; }
constexpr bool active(U64 status) { return ltssm(status) == 5 && link_up(status); }

enum class Next { Training, Setup, Measured, Reject };
enum class Code { Waiting, Trained, Baseline, TrainingLimit, SetupLimit, Sequence,
                  BadPins, BadBridge, WrongPhase };
constexpr const char* label(Next n) {
    switch (n) {
    case Next::Training: return "training"; case Next::Setup: return "setup";
    case Next::Measured: return "measured"; case Next::Reject: return "rejected";
    } return "invalid";
}
constexpr const char* label(Code c) {
    switch (c) {
    case Code::Waiting: return "waiting"; case Code::Trained: return "trained";
    case Code::Baseline: return "baseline"; case Code::TrainingLimit: return "training_bound";
    case Code::SetupLimit: return "setup_bound"; case Code::Sequence: return "edge_sequence";
    case Code::BadPins: return "clock_reset_or_identity"; case Code::BadBridge: return "bridge_accounting";
    case Code::WrongPhase: return "phase_order";
    } return "invalid";
}
struct BridgeRise { unsigned warm, stable; bool started; };

// Pure transition core; it cannot drive or evaluate the design. Its absolute
// counter is checked against the harness's post-reset count, not an eval count.
class Account {
    Next stage_ = Next::Training;
    unsigned train_ = 0, setup_ = 0, stable_ = 0;
    constexpr Code reject(Code c) { stage_ = Next::Reject; return c; }
    constexpr Code common(U64 edge, const PostRise& in) const {
        if (edge != U64(train_) + setup_) return Code::Sequence;
        if (in.clock[0] != 1 || in.clock[1] != 1 || in.reset[0] || in.reset[1] ||
            in.id[0] != 0 || in.id[1] != 1) return Code::BadPins;
        return Code::Waiting;
    }
public:
    static constexpr unsigned TrainingBound = 220, SetupBound = 220, RequiredQuiet = 4;
    constexpr Next stage() const { return stage_; }
    constexpr unsigned training() const { return train_; }
    constexpr unsigned setup() const { return setup_; }
    constexpr Code training_rise(U64 edge, const PostRise& in) {
        if (stage_ != Next::Training) return reject(Code::WrongPhase);
        ++train_;
        const auto pre = common(edge, in);
        if (pre != Code::Waiting) return reject(pre);
        if (active(in.status[0]) && active(in.status[1])) { stage_ = Next::Setup; return Code::Trained; }
        return train_ == TrainingBound ? reject(Code::TrainingLimit) : Code::Waiting;
    }
    constexpr Code setup_rise(U64 edge, const PostRise& in, BridgeRise bridge) {
        if (stage_ != Next::Setup) return reject(Code::WrongPhase);
        ++setup_;
        const auto pre = common(edge, in);
        if (pre != Code::Waiting) return reject(pre);
        // The existing bridge computes stability from exactly this edge's settled
        // PRE-rise sample. Never synthesize quiet from post-rise link status.
        if (bridge.warm != setup_ || bridge.stable > RequiredQuiet ||
            (bridge.stable > 1 && bridge.stable != stable_ + 1) ||
            bridge.started != (bridge.stable == RequiredQuiet)) return reject(Code::BadBridge);
        stable_ = bridge.stable;
        if (bridge.started) { stage_ = Next::Measured; return Code::Baseline; }
        return setup_ == SetupBound ? reject(Code::SetupLimit) : Code::Waiting;
    }
};

class Observer {
    Account account_;
    std::ostream& out_;
    void row(Next phase, U64 absolute, const PostRise& p, BridgeRise b, Code code) {
        std::ostringstream s;
        s.imbue(std::locale::classic());
        s << "{\"schema\":\"ordinary_prelude_v1\",\"phase\":\"" << label(phase)
          << "\",\"sample\":\"post_rise\",\"after_reset_edge\":" << absolute
          << ",\"phase_edge\":" << (phase == Next::Training ? account_.training() : account_.setup())
          << ",\"training_edges\":" << account_.training() << ",\"setup_edges\":" << account_.setup()
          << ",\"clock\":[" << p.clock[0] << ',' << p.clock[1] << "],\"reset\":[" << p.reset[0] << ',' << p.reset[1]
          << "],\"die_id\":[" << p.id[0] << ',' << p.id[1] << "],\"link_status_u64\":[" << p.status[0] << ',' << p.status[1]
          << "],\"ltssm\":[" << ltssm(p.status[0]) << ',' << ltssm(p.status[1])
          << "],\"link_up\":[" << (link_up(p.status[0]) ? "true" : "false") << ',' << (link_up(p.status[1]) ? "true" : "false") << ']';
        if (phase == Next::Setup) {
            s << ",\"raw_setup_seq\":" << (account_.setup() - 1)
              << ",\"bridge_warm\":" << b.warm << ",\"bridge_stable_pre\":" << b.stable
              << ",\"bridge_started\":" << (b.started ? "true" : "false");
        }
        s << ",\"result\":\"" << label(code) << "\",\"next\":\"" << label(account_.stage()) << "\"}\n";
        out_ << s.str();
        out_.flush(); // partial attempts never masquerade as complete evidence
        if (!out_) throw std::runtime_error("cannot persist ordinary prelude receipt");
        if (account_.stage() == Next::Reject) throw std::runtime_error(label(code));
    }
public:
    explicit Observer(std::ostream& out) : out_(out) {}
    const Account& counts() const { return account_; }
    void training_rise(U64 absolute, const PostRise& p) {
        if (account_.stage() != Next::Training) throw std::logic_error("not a training edge");
        const auto code = account_.training_rise(absolute, p);
        row(Next::Training, absolute, p, {}, code);
    }
    void setup_rise(U64 absolute, const PostRise& p, BridgeRise b) {
        if (account_.stage() != Next::Setup) throw std::logic_error("not a setup edge");
        const auto code = account_.setup_rise(absolute, p, b);
        row(Next::Setup, absolute, p, b, code);
    }
};
} // namespace normal_prelude
