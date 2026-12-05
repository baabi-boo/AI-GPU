// SPDX-License-Identifier: Apache-2.0
#pragma once
#include "ordinary_policy_v2.hpp"
#include <array>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>

namespace fabric_driver {
using Edge = unsigned;
constexpr unsigned A = 1, B = 6; // die*4 + local port
constexpr unsigned Address = 0x100, Mask = 3;
enum class Op { GetM, GetS };
struct Req {
    unsigned port, id, addr, mask;
    Op op;
    bool operator==(const Req&) const = default;
};
constexpr std::array<Req,3> Requests{{
    {A,17,Address,Mask,Op::GetM},
    {B,39,Address,Mask,Op::GetM},
    {A,65,Address,Mask,Op::GetS}
}};
using Sector = std::array<std::uint64_t,8>;
constexpr Sector pattern(bool p2) {
    Sector v{};
    for (unsigned i = 0; i < v.size(); ++i) {
        v[i] = p2 ? (0x32435465768798a9ULL + 0x30102ULL*i)
                  : (0x2132435465768798ULL + 0x10203ULL*i);
    }
    return v;
}
struct Store {
    unsigned port, addr;
    Sector data;
    bool operator==(const Store&) const = default;
};
enum class Response { DataM, DataS, Other };
enum class Access { M, S, Other };
struct Grant {
    unsigned id, addr, mask;
    Response kind;
    Access perm;
    bool poison{}, uncorrectable{};
    // Entire 592-bit sampled port word, least significant word first. Adapter
    // must zero the unused upper 16 bits, not trim fields it considers irrelevant.
    std::array<std::uint32_t,19> bits{};
    bool operator==(const Grant&) const = default;
};
struct Drive {
    std::optional<Req> offer;
    std::uint8_t rsp_ready = 0xff;
};
struct Quiet {
    // True only for active, retired links/no data or NAK and zero queued work.
    // This is to be derived from public pin/queue observations, not fixture intent.
    bool idle = false;
    // Per-die 3 cursor snapshots + 5 selected progress/retry counters.
    std::array<std::uint32_t,16> stamp{};
};
struct Sample {
    Edge edge{};
    std::array<std::optional<Req>,8> presented{};
    std::uint8_t req_ready{}, rsp_ready{};
    std::array<std::optional<Grant>,8> granted{};
    bool alarm{}, reset{};
    Quiet quiet;
};
struct Actions {
    std::optional<Store> store;
    bool phase{}, drain{}, end{};
};
enum class Stage { OfferA, WaitA, StoreA, PrearmB, OfferB, WaitB, StoreB,
                   Phase, OfferRead, WaitRead, Drain, Tail, Done, Failed };

class Scheduler {
    Stage state_{Stage::OfferA};
    Edge next_{}, anchor_{}, tail_;
    unsigned stalled_{};
    std::optional<Grant> held_{};
    std::array<std::uint32_t,16> drain_stamp_{};
    [[noreturn]] void stop(const char* why) {
        state_ = Stage::Failed;
        throw std::logic_error(why);
    }
    void require(bool b, const char* why) { if (!b) stop(why); }
    unsigned cap() const {
        switch (state_) {
        case Stage::Phase: return ordinary_policy_v2::store_b_to_phase;
        case Stage::Drain: return ordinary_policy_v2::final_grant_to_drain;
        case Stage::PrearmB: case Stage::OfferB: case Stage::WaitB: case Stage::StoreB:
            return ordinary_policy_v2::store_a_to_store_b;
        case Stage::OfferRead: case Stage::WaitRead: return ordinary_policy_v2::phase_to_final_grant;
        case Stage::Tail: return tail_;
        default: return ordinary_policy_v2::start_to_store_a;
        }
    }
    static Store store_for(bool second) { return {second ? B : A, Address, pattern(second)}; }
public:
    // Construct ONLY after a fresh reset/train, quiescent setup and actual P0 seed.
    // Observation begins with edge zero. Training/setup timing is external.
    explicit Scheduler(unsigned quiet_edges = 4): tail_(quiet_edges) {
        if (tail_ < ordinary_policy_v2::min_post_drain_quiet || tail_ > ordinary_policy_v2::max_post_drain_quiet) throw std::invalid_argument("tail outside [4,8]");
    }
    Stage stage() const { return state_; }
    bool done() const { return state_ == Stage::Done; }
    Drive drive() const {
        Drive d;
        if (state_ == Stage::OfferA) d.offer = Requests[0];
        if (state_ == Stage::OfferB) d.offer = Requests[1];
        if (state_ == Stage::OfferRead) d.offer = Requests[2];
        if (state_ == Stage::PrearmB || state_ == Stage::OfferB ||
            (state_ == Stage::WaitB && stalled_ < 2))
            d.rsp_ready &= ~(1U<<B);
        return d;
    }
    // Consume one settled pre-rising sample exactly once; never call again for the
    // same physical edge. Returned actions are for after THAT rising edge. drive()
    // for the new state is applied only in the following edge's settle phase.
    Actions sample(const Sample& s) {
        require(state_ != Stage::Failed && state_ != Stage::Done, "sample after terminal state");
        require(state_ != Stage::StoreA && state_ != Stage::StoreB, "store not confirmed");
        require(s.edge == next_, "missing or repeated edge");
        require(!s.alarm && !s.reset, "alarm or reset inside epoch");
        require(s.edge - anchor_ <= cap(), "phase deadline");
        const Stage old = state_;
        const Drive expected = drive();
        require(s.rsp_ready == expected.rsp_ready, "applied ready mismatch");
        bool accepted = false;
        int gp = -1;
        for (unsigned port=0; port<8; ++port) {
            bool offered = expected.offer && expected.offer->port==port;
            require(offered == s.presented[port].has_value(), "missing or extra offered request");
            if (offered) {
                require(*s.presented[port] == *expected.offer, "changed offered request");
                accepted = (s.req_ready & (1U<<port)) != 0;
            }
            if (s.granted[port]) {
                require(gp == -1, "multiple physical grants");
                gp = static_cast<int>(port);
            }
        }
        Actions out;
        if (gp != -1) {
            require(old == Stage::WaitA || old == Stage::WaitB || old == Stage::WaitRead,
                    "unsolicited or same-edge grant");
            const auto& exp = Requests[old == Stage::WaitA ? 0 : old == Stage::WaitB ? 1 : 2];
            const auto& g = *s.granted[gp];
            require(static_cast<unsigned>(gp)==exp.port && g.id==exp.id, "misrouted or stale grant");
            require((g.bits.back() >> 16)==0, "noncanonical grant bits");
            const bool wr = old != Stage::WaitRead;
            require(g.addr==Address && g.mask==Mask && !g.poison && !g.uncorrectable &&
                    g.kind==(wr?Response::DataM:Response::DataS) &&
                    g.perm==(wr?Access::M:Access::S), "invalid grant permission or fields");
            if (old == Stage::WaitB) {
                if (held_) require(*held_ == g, "B grant changed under backpressure");
                else held_ = g;
            }
            if (!(s.rsp_ready & (1U<<gp))) {
                require(old == Stage::WaitB && stalled_ < 2, "unexpected backpressure");
                ++stalled_;
            } else if (old == Stage::WaitRead) {
                state_ = Stage::Drain; anchor_ = s.edge;
            } else {
                if (old == Stage::WaitB) require(stalled_ == 2, "B response not held twice");
                state_ = old == Stage::WaitA ? Stage::StoreA : Stage::StoreB;
                out.store = store_for(old == Stage::WaitB);
            }
        } else if (old == Stage::WaitB && held_) {
            stop("B valid dropped before transfer");
        }
        if (accepted) {
            state_ = old == Stage::OfferA ? Stage::WaitA :
                     old == Stage::OfferB ? Stage::WaitB : Stage::WaitRead;
        }
        if (old == Stage::PrearmB) state_ = Stage::OfferB;
        if (old == Stage::Phase && s.quiet.idle) {
            out.phase = true; state_ = Stage::OfferRead; anchor_ = s.edge;
        }
        if (old == Stage::Drain && s.quiet.idle) {
            out.drain = true; state_ = Stage::Tail;
            anchor_ = s.edge; drain_stamp_ = s.quiet.stamp;
        }
        if (old == Stage::Tail) {
            require(s.quiet.idle && s.quiet.stamp == drain_stamp_, "activity in quiet tail");
            if (s.edge - anchor_ == tail_) { out.end = true; state_ = Stage::Done; }
        }
        ++next_;
        return out;
    }
    // Supply observed fixture-side operation, including stored bytes, after performing
    // the real modeled L1 store. A *requested* store is not an observed store event.
    void confirm_store(Edge actual_edge, const Store& actual) {
        require(state_ == Stage::StoreA || state_ == Stage::StoreB, "unsolicited store");
        const bool second = state_ == Stage::StoreB;
        require(actual_edge + 1 == next_ && actual == store_for(second), "fixture store mismatch");
        anchor_ = actual_edge;
        state_ = second ? Stage::Phase : Stage::PrearmB;
    }
};
} // namespace fabric_driver
