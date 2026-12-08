// SPDX-License-Identifier: Apache-2.0
//
// Fixed-format banked RS1 patrol. Only port handshakes book requests;
// stored modeled symbols change only on an exact accepted PHY WRITE echo.
#include "Vtb_hbm3e_banked_guarded_rs_patrol_service_top.h"
#include <verilated.h>

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Data = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
constexpr unsigned lanes = 4, clients = 2, all_lanes = 15;
constexpr unsigned local = 0xc10234, local_start = local * 64, local_end = local_start + 64;
constexpr unsigned shared_run_tag = 0x35, failed_run_tag = 0xce, foreground_tag = 0x72;
constexpr unsigned run_budget = 900, wait_budget = 1550, model_budget = 4400, hold_edges = 12;
enum Id {Repair0, Scan1, Bad2, Prior3, Follow1, Jobs};
enum Phy {ACT, PRE, RD, WR, REF};
enum Control {Pause, Resume};
struct Job { unsigned physical; bool patrol; };
constexpr std::array<Job, Jobs> work{{
    {(local << 2) | 0u, true}, {(local << 2) | 1u, true}, {(local << 2) | 2u, true},
    {(local << 2) | 3u, false}, {((local + 7) << 2) | 1u, false},
}};
constexpr bool bit(unsigned flags, unsigned l) { return (flags & (1u << l)) != 0; }
constexpr unsigned lane(unsigned id) { return work[id].physical & 3u; }
constexpr unsigned normalized(unsigned id) { return work[id].physical >> 2; }
static_assert(local > (1u << 23) && local_end < 0x40000000u);
static_assert(lane(Prior3) != lane(Follow1) && normalized(Scan1) != normalized(Follow1));

template <std::size_t N, class T> std::array<Byte,N> unpack(const T& p) {
    std::array<Byte,N> out{};
    for (unsigned i=0;i<N;++i) out[i]=Byte(p[i/4] >> (8*(i%4)));
    return out;
}
template <class T, std::size_t N> void pack(T& p,const std::array<Byte,N>& bytes) {
    static_assert(N%4==0);
    for (unsigned w=0;w<N/4;++w) {
        std::uint32_t v=0;
        for(unsigned b=0;b<4;++b) v|=std::uint32_t(bytes[4*w+b]) << (8*b);
        p[w]=v;
    }
}

// Independent parity oracle: solve four zero-syndrome equations in GF(256)
// separately for the alternating bytes. This is not the RTL's generator
// shift register, and the expected encoding is never copied from DUT output.
Byte gf_mul(Byte a,Byte b) {
    unsigned x=a, y=b, v=0;
    while(y) { if (y&1) v^=x; y>>=1; x<<=1; if(x&0x100) x^=0x11d; }
    return Byte(v);
}
Byte power(Byte a,unsigned e) {
    Byte v=1;
    while(e) { if(e&1) v=gf_mul(v,a); a=gf_mul(a,a); e>>=1; }
    return v;
}
Code encode(const Data& data) {
    Code code{};
    std::copy(data.begin(),data.end(),code.begin());
    for(unsigned lane=0;lane<2;++lane) {
        std::array<std::array<Byte,5>,4> m{};
        for(unsigned r=0;r<4;++r) {
            const Byte root=power(2,r+1);
            for(unsigned s=0;s<32;++s) m[r][4]^=gf_mul(data[2*s+lane],power(root,35-s));
            for(unsigned k=0;k<4;++k) m[r][k]=power(root,3-k);
        }
        for(unsigned col=0;col<4;++col) {
            unsigned pivot=col;
            while(pivot<4 && !m[pivot][col]) ++pivot;
            if(pivot==4) throw std::logic_error("singular parity oracle");
            std::swap(m[col],m[pivot]);
            const Byte inv=power(m[col][col],254);
            for(unsigned k=0;k<5;++k) m[col][k]=gf_mul(m[col][k],inv);
            for(unsigned r=0;r<4;++r) if(r!=col) {
                const Byte scale=m[r][col];
                for(unsigned k=0;k<5;++k) m[r][k]^=gf_mul(scale,m[col][k]);
            }
        }
        for(unsigned k=0;k<4;++k) code[64+2*k+lane]=m[k][4];
    }
    return code;
}

Data pattern(unsigned seed) {
    Data out{};
    std::uint32_t x=0xb197d32du ^ seed;
    for(auto& b:out) {x^=x<<13; x^=x>>17; x^=x<<5; b=Byte(x>>11);}
    return out;
}
struct JobState {
    bool escrow = false, lower = false, read_sent = false, read_paid = false;
    bool write_sent = false, write_paid = false, raw = false, retired = false;
    unsigned guard_tag = 0, escrow_cycle = 0;
};
struct Run {
    bool accepted = false, reserved = false, visible = false;
    unsigned held = 0;
};
struct Flight {
    unsigned owner, tag, accepted_at;
    bool write;
    bool cas = false, phy_paid = false;
    unsigned token = 0, due = 0;
    Code bytes{};
};
struct NativeOffer {
    unsigned owner, tag;
    bool write;
    Data data;
    bool operator==(const NativeOffer& q) const {
        return owner == q.owner && tag == q.tag && write == q.write && data == q.data;
    }
};
struct Receipt {
    unsigned tag, status, next, attempts, clean, repaired, failed_addr, port, elapsed;
    bool failed;
    bool operator==(const Receipt& q) const {
        return tag == q.tag && status == q.status && next == q.next && attempts == q.attempts
            && clean == q.clean && repaired == q.repaired && failed_addr == q.failed_addr
            && port == q.port && elapsed == q.elapsed && failed == q.failed;
    }
};

class Bench {
    VerilatedContext context_;
    Vtb_hbm3e_banked_guarded_rs_patrol_service_top d_{&context_};
    std::array<Data, Jobs> payload_{};
    std::array<Code, Jobs> clean_{}, initial_{}, media_{};
    std::array<JobState, Jobs> state_{};
    std::array<Run, lanes> runs_{};
    std::array<std::optional<Flight>, lanes> flight_{};
    std::array<std::optional<NativeOffer>, lanes> held_native_{};
    std::array<std::array<std::optional<unsigned>, 8>, lanes> rows_{};
    std::array<std::optional<Receipt>, lanes> held_patrol_{};
    std::optional<Id> fg_offer_{Prior3}, fg_live_, held_fg_;
    std::optional<Control> control_{Pause};

    std::array<unsigned, lanes> reads_{}, writes_{}, phy_paid_{}, native_paid_{}, closed_ref_{}, ref_{};
    unsigned cycles_ = 0, checks_ = 0, mount_count_ = 0, run_offer_ = 3;
    unsigned patrol_ready_ = 0, patrol_accept_mask_ = 0, patrol_done_mask_ = 0, raw_done_mask_ = 0;
    unsigned fg_accepts_ = 0, fg_retires_ = 0, closed_edges_ = 0, pause_accept_ = 0, resume_accept_ = 0;
    unsigned corrected_ = 0, uncorrectable_ = 0, repair_acks_ = 0, fg_duplicate_edges_ = 0;
    unsigned raw_deferral_edges_ = 0, pause_during_debt_ = 0, repair_while_peer_held_ = 0;
    unsigned clean_while_repair_owed_ = 0, prior_fg_held_edges_ = 0, native_started_ = 0;
    bool mount_offer_ = false, fg_ready_ = false, withhold_repair_ = true, watch_pressure_ = false;
    std::string phase_ = "closed reset";

    void need(bool ok, const char* message) {
        ++checks_;
        if (!ok) throw std::runtime_error(phase_ + " cycle " + std::to_string(cycles_) + ": " + message);
    }
    template<class Pred>
    void until(Pred done, const char* message) {
        for (unsigned i = 0; i < wait_budget && !done(); ++i) tick();
        need(done(), message);
    }
    unsigned job_of(unsigned l, unsigned loc) {
        for (unsigned j = 0; j < Jobs; ++j)
            if (lane(j) == l && normalized(j) == loc) return j;
        need(false, "unexpected or misrouted actual local physical address");
        return 0;
    }
    static unsigned run_tag(unsigned l) { return l == 2 ? failed_run_tag : shared_run_tag; }

    void seed() {
        Data anchor{};
        for (unsigned i = 0; i < anchor.size(); ++i) anchor[i] = Byte(i);
        const std::array<Byte, 8> parity{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        const auto known = encode(anchor);
        need(std::equal(parity.begin(), parity.end(), known.begin() + 64),
             "independent RS1 oracle disagrees with the known parity orientation");
        for (unsigned i = 0; i < Jobs; ++i) {
            payload_[i] = pattern(5 + i);
            clean_[i] = encode(payload_[i]);
            initial_[i] = clean_[i];
            for (unsigned j = 0; j < i; ++j)
                need(clean_[j] != clean_[i] && work[j].physical != work[i].physical,
                     "modeled physical backings must all be distinguishable");
        }
        initial_[Repair0][0] ^= 0xa1; // One bad byte in each alternating interleave.
        initial_[Repair0][1] ^= 0x13;
        initial_[Bad2][0] ^= 4; // Two distinct byte symbols, same even interleave.
        initial_[Bad2][10] ^= 1;
        media_ = initial_;
    }

    bool repair_owed() const {
        const auto& f = flight_[0];
        return f && f->owner == Repair0 && f->write && f->cas && !f->phy_paid;
    }
    bool raw_duplicate() const {
        return fg_offer_ && *fg_offer_ == Follow1 && fg_live_ && *fg_live_ == Prior3
            && bit(d_.fg_req_valid, 0) && !bit(d_.fg_req_ready, 0)
            && d_.fg_req_tag[0] == foreground_tag && d_.fg_req_beat[0] == work[Follow1].physical
            && bit(d_.fg_rsp_valid, 0) && d_.fg_rsp_tag[0] == foreground_tag && !bit(d_.fg_rsp_ready, 0);
    }

    void drive() {
        d_.clk = 0;
        d_.media_format = 1;
        d_.media_format_valid = mount_offer_;
        d_.patrol_run_valid = run_offer_;
        d_.patrol_rsp_ready = patrol_ready_;
        d_.foreground_busy_hint = 0;
        d_.patrol_ctrl_valid = control_ ? 2 : 0;
        d_.fg_req_valid = fg_offer_ ? 1 : 0;
        d_.fg_req_write = 0;
        d_.fg_rsp_ready = fg_ready_ ? 1 : 0;
        d_.phy_cmd_ready = all_lanes;
        d_.phy_cpl_valid = d_.phy_cpl_write = d_.phy_cpl_error = 0;
        for (unsigned c = 0; c < clients; ++c) {
            d_.fg_req_tag[c] = c == 0 && fg_offer_ ? foreground_tag : 0;
            d_.fg_req_beat[c] = c == 0 && fg_offer_ ? work[*fg_offer_].physical : 0;
            d_.fg_req_strobe[c] = 0;
            pack(d_.fg_req_data[c], Data{});
        }
        for (unsigned l = 0; l < lanes; ++l) {
            d_.patrol_run_tag[l] = run_tag(l);
            d_.patrol_run_start_addr[l] = local_start;
            d_.patrol_run_end_addr[l] = local_end;
            d_.patrol_run_max_attempts[l] = 1;
            d_.patrol_run_max_cycles[l] = run_budget;
            d_.patrol_run_gap_cycles[l] = 1;
            d_.patrol_ctrl_tag[l] = run_tag(l);
            d_.patrol_ctrl_op[l] = l == 1 && control_ ? unsigned(*control_) : 0;
            d_.phy_cpl_token[l] = 0;
            Code code{};
            const auto& f = flight_[l];
            if (f && f->cas && !f->phy_paid && f->due <= cycles_ && !(f->write && withhold_repair_)) {
                d_.phy_cpl_valid |= 1u << l;
                d_.phy_cpl_token[l] = f->token;
                if (f->write) d_.phy_cpl_write |= 1u << l;
                else code = f->bytes;
            }
            pack(d_.phy_cpl_rcode[l], code);
        }
        d_.eval();
    }

    void check_boundary() {
        need(d_.storage_format == 1 && !(d_.media_format_fault || d_.guard_protocol_fault
             || d_.lane_guard_protocol_fault || d_.router_protocol_fault || d_.phy_protocol_fault
             || d_.refresh_overdue || d_.patrol_protocol_fault || d_.patrol_control_fault),
             "directed legal RS1 workload raised unexpected format/transport/timing diagnostics");
        if (!d_.media_open) {
            ++closed_edges_;
            need(!mount_count_ && d_.media_format_ready && !d_.patrol_run_ready && !d_.patrol_ctrl_ready
                 && !d_.observed_run_fire && !d_.observed_ctrl_fire && !d_.observed_reserve_fire
                 && !d_.patrol_busy && !d_.patrol_paused && !d_.patrol_rsp_valid && !d_.scrub_req_valid
                 && !d_.fg_req_ready && !d_.fg_rsp_valid && !d_.native_req_valid,
                 "closed format permitted RUN, CTRL, ordinary or native demand");
        } else {
            need(mount_count_ == 1 && !d_.media_format_ready,
                 "media opened without its unique prior format acceptance, or format reopened");
        }

        const unsigned expected = fg_offer_ ? (1u << lane(*fg_offer_)) : 0;
        need(!d_.foreground_busy_hint && d_.observed_foreground_busy == expected,
             "hints were not zero or real raw foreground offer was not lane-specific");
        if (raw_duplicate()) ++fg_duplicate_edges_;
        if (repair_owed() && withhold_repair_) {
            if (bit(d_.patrol_paused, 1)) ++pause_during_debt_;
            need(!bit(d_.phy_cpl_valid | d_.patrol_rsp_valid, 0) && !state_[Repair0].raw
                 && !state_[Repair0].write_paid && media_[Repair0] == initial_[Repair0],
                 "old corrected repair completed or altered backing before its physically owed token");
        }
        if (watch_pressure_) {
            need(repair_owed() && withhold_repair_ && raw_duplicate() && resume_accept_ == 1
                 && bit(d_.patrol_busy, 1) && !bit(d_.patrol_paused, 1)
                 && d_.observed_foreground_busy == 2 && !runs_[1].reserved
                 && !bit(d_.observed_reserve_fire | d_.scrub_req_valid | d_.patrol_rsp_valid
                         | d_.native_req_valid, 1),
                 "unaccepted duplicate raw pressure did not defer only its unpaused physical patrol lane");
            ++raw_deferral_edges_;
        }
    }

    void scrub_offers() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (bit(d_.observed_reserve_fire, l)) {
                need(l < 3 && runs_[l].accepted && !runs_[l].reserved && !bit(d_.observed_foreground_busy, l),
                     "a wrong lane or foreground-pressured lane took a real reservation");
                runs_[l].reserved = true;
            }
            if (!bit(d_.scrub_req_valid, l)) continue;
            need(l < 3 && runs_[l].reserved, "outbound SCRUB did not come from a real accepted/local reserved run");
            auto& st = state_[l];
            need(!st.escrow && d_.scrub_req_op[l] == 2 && d_.scrub_req_beat[l] == work[l].physical
                 && bit(d_.scrub_req_zero, l),
                 "P34 SCRUB lost its full high physical beat, lane stripe or zero payload shape");
            if (bit(d_.scrub_req_ready, l)) {
                st.escrow = true;
                st.guard_tag = d_.scrub_req_tag[l];
                st.escrow_cycle = cycles_;
            }
        }
    }

    void stock_guard() {
        for (unsigned l = 0; l < lanes; ++l) {
            const unsigned v = d_.lane_req_valid[l], accepted = v & d_.lane_req_ready[l];
            need(!accepted || !(accepted & (accepted - 1)), "one real lane guard accepted multiple clients");
            for (unsigned c = 0; c < clients + lanes; ++c) {
                if (!bit(v, c)) continue;
                const auto id = job_of(l, d_.lane_req_local[l][c]);
                auto& st = state_[id];
                need(st.escrow && !st.lower && st.escrow_cycle < cycles_
                     && d_.lane_req_tag[l][c] == st.guard_tag
                     && d_.lane_req_op[l][c] == (work[id].patrol ? 2 : 0)
                     && c == (work[id].patrol ? clients + l : 0),
                     "actual banked guard did not preserve its exact earlier owner tag/address/op");
                if (bit(accepted, c)) st.lower = true;
            }
        }
    }

    void native_offers() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (held_native_[l]) need(bit(d_.native_req_valid, l), "a held native offer withdrew");
            if (!bit(d_.native_req_valid, l)) continue;
            const auto id = job_of(l, d_.native_req_beat[l]);
            const bool write = bit(d_.native_req_write, l);
            const NativeOffer observed{id, d_.native_req_tag[l], write, unpack<64>(d_.native_req_data[l])};
            auto& st = state_[id];
            need(st.lower && observed.data == (write ? payload_[id] : Data{})
                 && (write ? (id == Repair0 && st.read_paid && !st.write_sent) : !st.read_sent),
                 "unexpected native reissue, unowned operation or incorrect full repair data");
            if (held_native_[l]) need(*held_native_[l] == observed, "native held operation/data/tag/address changed");
            if (!bit(d_.native_req_ready, l)) {
                held_native_[l] = observed;
                continue;
            }
            need(!flight_[l], "serialized real RS1 channel accepted work with an older native result still owed");
            held_native_[l].reset();
            flight_[l] = Flight{id, observed.tag, cycles_, write};
            if (write) st.write_sent = true;
            else st.read_sent = true;
            ++native_started_;
        }
    }

    void physical_commands() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.phy_cmd_valid & d_.phy_cmd_ready, l)) continue;
            const unsigned op = d_.phy_cmd_op[l], b = d_.phy_cmd_bank[l], r = d_.phy_cmd_row[l], col = d_.phy_cmd_col[l];
            const unsigned token = d_.phy_cmd_token[l];
            const auto code = unpack<72>(d_.phy_cmd_wcode[l]);
            need(op <= REF && b < 8, "unknown physical bank/operation");
            if (!d_.media_open) need(op == REF, "closed mount issued real physical demand, not a refresh");
            auto& row = rows_[l][b];
            if (op == RD || op == WR) {
                auto& f = flight_[l];
                need(f && !f->cas && f->accepted_at < cycles_ && row && *row == r
                     && normalized(f->owner) == (r * 8 + b) * 64 + col && lane(f->owner) == l
                     && token < 256 && (op == WR) == f->write
                     && code == (f->write ? clean_[f->owner] : Code{}),
                     "actual PHY CAS lost exact native owner/address, open row, full token or independent RS1 code");
                f->cas = true;
                f->token = token;
                f->due = cycles_ + 4;
                f->bytes = f->write ? code : media_[f->owner];
                if (f->write) ++writes_[l];
                else ++reads_[l];
            } else {
                need(code == Code{} && token == 0, "ACT/PRE/REF unexpectedly carried a data token");
                if (op == ACT) {
                    need(!row, "ACT accepted into open physical bank");
                    row = r;
                } else if (op == PRE) {
                    need(bool(row), "PRE accepted for closed physical bank");
                    row.reset();
                } else {
                    need(!row, "real REF issued before the physical bank closed");
                    ++ref_[l];
                    if (!d_.media_open) ++closed_ref_[l];
                }
            }
        }
    }

    void native_results() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.native_rsp_valid, l)) continue;
            auto& f = flight_[l];
            need(f && f->cas && f->phy_paid && d_.native_rsp_tag[l] == f->tag
                 && bit(d_.native_rsp_write, l) == f->write, "native terminal lacked actual earlier matching physical payment");
            const auto id = f->owner;
            const bool corrected = !f->write && id == Repair0;
            const bool error = !f->write && id == Bad2;
            need(bit(d_.native_rsp_corrected, l) == corrected && bit(d_.native_rsp_error, l) == error
                 && unpack<64>(d_.native_rsp_data[l]) == ((f->write || error) ? Data{} : payload_[id]),
                 "actual corrected/failed RS1 native response lost exact decoded bytes or status");
            if (!bit(d_.native_rsp_ready, l)) continue;
            auto& st = state_[id];
            if (f->write) {
                need(media_[id] == clean_[id] && !st.write_paid, "true repair return lacked a durable model ACK or was repeated");
                st.write_paid = true;
                ++repair_acks_;
                if (held_patrol_[1] && !state_[Scan1].retired) ++repair_while_peer_held_;
            } else {
                need(!st.read_paid, "actual native READ retired twice");
                st.read_paid = true;
                corrected_ += corrected;
                uncorrectable_ += error;
            }
            ++native_paid_[l];
            f.reset();
        }
    }

    void physical_returns() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.phy_cpl_valid, l)) continue;
            auto& f = flight_[l];
            need(f && f->cas && !f->phy_paid && f->due <= cycles_ && d_.phy_cpl_token[l] == f->token
                 && bit(d_.phy_cpl_write, l) == f->write && !bit(d_.phy_cpl_error, l)
                 && unpack<72>(d_.phy_cpl_rcode[l]) == (f->write ? Code{} : f->bytes),
                 "modeled codeword return did not echo original physical token, direction and complete media symbols");
            if (!bit(d_.phy_cpl_ready, l)) continue;
            if (f->write) {
                need(!withhold_repair_ && f->owner == Repair0 && media_[f->owner] == initial_[f->owner]
                     && f->bytes == clean_[f->owner], "modeled backing changed before an exact real final repair completion");
                media_[f->owner] = f->bytes;
            }
            f->phy_paid = true;
            ++phy_paid_[l];
        }
    }

    void raw_patrol_results() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.scrub_rsp_valid, l)) continue;
            need(l < 3, "a lane without an active run returned a patrol guard result");
            auto& st = state_[l];
            const bool repaired = l == 0, failed = l == 2;
            need(st.lower && st.read_paid && !st.raw && st.write_paid == repaired
                 && d_.scrub_rsp_op[l] == 2 && d_.scrub_rsp_tag[l] == st.guard_tag
                 && bit(d_.scrub_rsp_zero, l) && bit(d_.scrub_rsp_corrected, l) == repaired
                 && bit(d_.scrub_rsp_error, l) == failed,
                 "true SCRUB result did not match paid native work/flags and exact guard identity");
            if (bit(d_.scrub_rsp_ready, l)) {
                raw_done_mask_ |= 1u << l;
                st.raw = true;
            }
        }
    }

    void external_patrol_results() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (held_patrol_[l]) need(bit(d_.patrol_rsp_valid, l), "held typed patrol result withdrew");
            if (!bit(d_.patrol_rsp_valid, l)) continue;
            const Receipt q{d_.patrol_rsp_tag[l], d_.patrol_rsp_status[l], d_.patrol_rsp_next_addr[l],
                            d_.patrol_rsp_attempted[l], d_.patrol_rsp_clean[l], d_.patrol_rsp_repaired[l],
                            d_.patrol_rsp_failed_addr[l], d_.patrol_rsp_port_status[l], d_.patrol_rsp_elapsed_cycles[l],
                            bit(d_.patrol_rsp_failed_valid, l)};
            const bool repaired = l == 0, failed = l == 2;
            need(l < 3 && runs_[l].accepted && state_[l].raw && !state_[l].retired
                 && bit(d_.patrol_busy, l) && !bit(d_.patrol_run_ready, l)
                 && q.tag == run_tag(l) && q.attempts == 1 && q.elapsed > 0 && q.elapsed < run_budget,
                 "typed lane receipt lacked genuine guard result or paid owned run");
            need(q.status == (failed ? 5u : 0u) && q.port == (failed ? 4u : 0u) && q.failed == failed
                 && q.failed_addr == (failed ? local_start : 0u) && q.next == (failed ? local_start : local_end)
                 && q.clean == (l == 1 ? 1u : 0u) && q.repaired == unsigned(repaired),
                 "typed run lost the generic media error, repaired count or original local cursor");

            if (!runs_[l].visible) {
                runs_[l].visible = true;
                if (l == 1) {
                    need(repair_owed() && withhold_repair_, "peer clean run waited for the other lane's real repair credit");
                    ++clean_while_repair_owed_;
                }
            }
            if (held_patrol_[l]) need(*held_patrol_[l] == q, "a backpressured typed result tuple changed");
            if (bit(d_.patrol_rsp_ready, l)) {
                if (l == 0)
                    need(held_patrol_[1] && !state_[Scan1].retired, "peer result had to retire before original same-tag result");
                state_[l].retired = true;
                patrol_done_mask_ |= 1u << l;
                held_patrol_[l].reset();
            } else {
                held_patrol_[l] = q;
                ++runs_[l].held;
            }
        }
    }

    void foreground_results() {
        const bool valid = bit(d_.fg_rsp_valid, 0);
        need(!bit(d_.fg_rsp_valid, 1), "unexpected result for untouched foreground client");
        if (held_fg_) need(valid && fg_live_ == held_fg_, "held actual foreground result withdrew or changed owner");
        if (!valid) return;
        need(fg_live_.has_value(), "unowned foreground response");
        const auto id = *fg_live_;
        auto& st = state_[id];
        need(st.lower && st.read_paid && !st.retired && d_.fg_rsp_tag[0] == foreground_tag
             && !bit(d_.fg_rsp_write | d_.fg_rsp_corrected | d_.fg_rsp_error, 0)
             && unpack<64>(d_.fg_rsp_data[0]) == payload_[id], "foreground read lost its exact actual native owner/bytes");
        if (bit(d_.fg_rsp_ready, 0)) {
            st.retired = true;
            fg_live_.reset();
            held_fg_.reset();
            ++fg_retires_;
        } else {
            held_fg_ = id;
            if (id == Prior3) ++prior_fg_held_edges_;
        }
    }

    void host_inputs() {
        if (d_.media_format_valid && d_.media_format_ready) {
            need(mount_offer_ && !d_.media_open && d_.media_format == 1 && !mount_count_,
                 "format credit was not the exact first RS1 declaration");
            ++mount_count_;
            mount_offer_ = false;
        }
        const unsigned run_fire = d_.patrol_run_valid & d_.patrol_run_ready;
        const unsigned ctrl_fire = d_.patrol_ctrl_valid & d_.patrol_ctrl_ready;
        need(run_fire == d_.observed_run_fire && ctrl_fire == d_.observed_ctrl_fire,
             "public mount qualification differs from genuine existing child RUN/CTRL acceptance");
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(run_fire, l)) continue;
            need(d_.media_open && l < 3 && bit(run_offer_, l) && !runs_[l].accepted
                 && d_.patrol_run_tag[l] == run_tag(l) && d_.patrol_run_start_addr[l] == local_start
                 && d_.patrol_run_end_addr[l] == local_end && d_.patrol_run_max_attempts[l] == 1
                 && d_.patrol_run_max_cycles[l] == run_budget && d_.patrol_run_gap_cycles[l] == 1,
                 "actual RUN changed exact lane, tag, local window or budgets");
            runs_[l].accepted = true;
            patrol_accept_mask_ |= 1u << l;
            run_offer_ &= ~(1u << l);
        }
        if (ctrl_fire) {
            need(d_.media_open && ctrl_fire == 2 && control_ && runs_[1].accepted
                 && d_.patrol_ctrl_tag[1] == shared_run_tag && d_.patrol_ctrl_op[1] == unsigned(*control_),
                 "real matching control was not delivered exclusively to the intended same-tag owner");
            if (*control_ == Pause) {
                need(!pause_accept_ && !runs_[1].reserved, "pause was not paid at its actual pre-reservation boundary");
                ++pause_accept_;
            } else {
                need(pause_accept_ == 1 && !resume_accept_ && repair_owed() && raw_duplicate()
                     && bit(d_.patrol_paused, 1) && !bit(d_.patrol_paused, 0),
                     "per-lane RESUME was not paid while the different lane's real repair was owed");
                ++resume_accept_;
            }
            control_.reset();
        }
        if (bit(d_.fg_req_valid & d_.fg_req_ready, 0)) {
            need(d_.media_open && fg_offer_ && !fg_live_
                 && (unsigned(*fg_offer_) != Follow1 || state_[Prior3].retired),
                 "foreground duplicate accepted with actual older public credit still owed");
            const auto id = *fg_offer_;
            auto& st = state_[id];
            need(!st.escrow && d_.fg_req_beat[0] == work[id].physical && d_.fg_req_tag[0] == foreground_tag
                 && !bit(d_.fg_req_write, 0) && !d_.fg_req_strobe[0] && unpack<64>(d_.fg_req_data[0]) == Data{},
                 "foreground escrow changed original route, tag, op or payload");
            st.escrow = true;
            st.guard_tag = foreground_tag;
            st.escrow_cycle = cycles_;
            fg_live_ = id;
            fg_offer_.reset();
            ++fg_accepts_;
        }
    }

    void tick() {
        need(cycles_ < model_budget, "bounded banked RS1 patrol fixture did not finish");
        drive();
        if (!d_.reset) {
            check_boundary();
            if (fg_offer_ && *fg_offer_ == Follow1 && !state_[Prior3].retired)
                need(!bit(d_.fg_req_ready, 0), "fresh same-client tag opened before earlier real public response edge");
            native_offers();
            physical_commands();
            native_results();
            physical_returns();
            stock_guard();
            scrub_offers();
            raw_patrol_results();
            external_patrol_results();
            foreground_results();
            host_inputs();
        }
        context_.timeInc(1);
        d_.clk = 1;
        d_.eval();
        context_.timeInc(1);
        ++cycles_;
    }

public:
    Bench(int argc, char** argv) { context_.commandArgs(argc, argv); }

    void run() {
        seed();
        d_.reset = 1;
        for (unsigned n = 0; n < 4; ++n) tick();
        d_.reset = 0;

        phase_ = "pending RUN/CTRL/ordinary demand while format is closed";
        until([&] { return *std::min_element(closed_ref_.begin(), closed_ref_.end()) > 0; },
              "not all four physical lanes performed a real REF while the mount remained closed");
        need(!patrol_accept_mask_ && !pause_accept_ && !fg_accepts_ && !native_started_
             && run_offer_ == 3 && control_ == Pause && fg_offer_ == Prior3 && media_ == initial_,
             "unaccepted offered closed work was consumed or changed modeled backing");

        phase_ = "RS1 mount, actual same-tag runs and lane 1 pause";
        mount_offer_ = true;
        until([&] {
            return d_.media_open && repair_owed() && pause_accept_ == 1
                && bit(d_.patrol_paused, 1) && held_fg_ == Prior3;
        }, "actual repaired lane, separately paused same-tag lane or older FG hold never reached its cut");
        need(patrol_accept_mask_ == 3 && !runs_[1].reserved && !bit(d_.patrol_paused, 0)
             && state_[Repair0].read_paid && !state_[Repair0].write_paid,
             "paused lane did not remain isolated while its same-tag peer genuinely progressed");

        phase_ = "held duplicate foreground and true per-lane resume under peer physical debt";
        fg_offer_ = Follow1;
        until([&] { return raw_duplicate(); }, "faultless duplicate foreground was not actually offered, held and unaccepted");
        control_ = Resume;
        until([&] { return resume_accept_ == 1 && !bit(d_.patrol_paused, 1); },
              "exclusive matching resume did not unpause the intended owner");
        watch_pressure_ = true;
        for (unsigned n = 0; n < hold_edges; ++n) tick();
        watch_pressure_ = false;
        need(raw_deferral_edges_ == hold_edges && fg_duplicate_edges_ >= hold_edges
             && pause_during_debt_ > 0 && !runs_[1].reserved && !state_[Follow1].escrow,
             "pressure case was not an unaccepted legal raw offer with no pause or hint fallback");

        phase_ = "old foreground credit opens its duplicate, and the peer patrol independently settles";
        fg_ready_ = true;
        until([&] { return state_[Prior3].retired && state_[Follow1].retired && held_patrol_[1].has_value(); },
              "ordinary cross-lane duplicate or its independently resumed clean patrol failed to retire");
        need(state_[Prior3].escrow && state_[Follow1].escrow && prior_fg_held_edges_ >= hold_edges
             && clean_while_repair_owed_ == 1 && repair_owed() && !state_[Scan1].retired,
             "clean same-tag peer did not precede unpaid physical repair or real outward booking");

        phase_ = "exact old repair pays while separately held same-tag result stays intact";
        withhold_repair_ = false;
        until([&] { return held_patrol_[0].has_value(); }, "matching real RS1 WRITE payment did not produce repaired result");
        for (unsigned n = 0; n < hold_edges; ++n) tick();
        need(held_patrol_[1].has_value() && repair_while_peer_held_ == 1 && !patrol_done_mask_
             && state_[Repair0].write_paid && runs_[0].held >= hold_edges && runs_[1].held >= hold_edges,
             "owed older repair could not independently complete through a held peer's result");
        patrol_ready_ = 1;
        until([&] { return patrol_done_mask_ == 1; }, "original same-tag result did not accept alone");
        need(!state_[Scan1].retired && held_patrol_[1].has_value(), "original lane's receipt spent the peer result");
        patrol_ready_ = 2;
        until([&] { return patrol_done_mask_ == 3; }, "peer exact result did not accept separately");
        patrol_ready_ = 0;

        phase_ = "standalone genuine RS1 failure produces only generic typed media status";
        run_offer_ = 4;
        until([&] { return held_patrol_[2].has_value(); }, "real modeled uncorrectable read did not produce generic typed failure");
        for (unsigned n = 0; n < hold_edges; ++n) tick();
        need(uncorrectable_ == 1 && state_[Bad2].read_paid && !state_[Bad2].write_sent
             && media_[Bad2] == initial_[Bad2] && runs_[2].held >= hold_edges,
             "true uncorrectable RS1 was rewritten, lost, or acknowledged without a real native READ");
        patrol_ready_ = 4;
        until([&] { return patrol_done_mask_ == 7; }, "generic media receipt did not retire exactly once");
        for (unsigned n = 0; n < hold_edges; ++n) tick();

        unsigned native_returns = 0, physical_returns_count = 0, closed_ref = 0, refresh = 0;
        for (unsigned l = 0; l < lanes; ++l) {
            need(!flight_[l] && !held_native_[l] && !held_patrol_[l] && closed_ref_[l] > 0 && ref_[l] >= closed_ref_[l]
                 && native_paid_[l] == phy_paid_[l] && phy_paid_[l] == reads_[l] + writes_[l],
                 "per-lane native/PHY debts, accepted closed REF or exact read/write phase counts did not balance");
            native_returns += native_paid_[l];
            physical_returns_count += phy_paid_[l];
            closed_ref += closed_ref_[l];
            refresh += ref_[l];
        }
        for (unsigned id = 0; id < Jobs; ++id)
            need(state_[id].retired && state_[id].lower && state_[id].read_paid
                 && state_[id].write_paid == (id == Repair0)
                 && media_[id] == (id == Repair0 ? clean_[id] : initial_[id]),
                 "legal scoped repair changed a different backing or a modeled job failed to settle");
        need(mount_count_ == 1 && d_.media_open && d_.patrol_run_ready == all_lanes && !d_.patrol_busy
             && !d_.patrol_rsp_valid && !d_.fg_rsp_valid && !run_offer_ && !fg_offer_ && !fg_live_ && !held_fg_
             && patrol_accept_mask_ == 7 && raw_done_mask_ == 7 && patrol_done_mask_ == 7 && fg_retires_ == 2
             && fg_accepts_ == 2 && pause_accept_ == 1 && resume_accept_ == 1
             && reads_ == std::array<unsigned, lanes>{1, 2, 1, 1}
             && writes_ == std::array<unsigned, lanes>{1, 0, 0, 0}
             && corrected_ == 1 && uncorrectable_ == 1 && repair_acks_ == 1
             && native_started_ == 6 && native_returns == 6 && physical_returns_count == 6,
             "full end-to-end RS1 patrol, native, media and public counts did not balance");
        d_.final();
        std::cout << "PASS hbm3e_banked_guarded_rs_patrol_service checks=" << checks_ << " cycles=" << cycles_
                  << " mount=" << mount_count_ << " closed_edges=" << closed_edges_
                  << " closed_refresh=" << closed_ref << " total_refresh=" << refresh
                  << " run_mask=" << patrol_accept_mask_ << " raw_mask=" << raw_done_mask_
                  << " retired_mask=" << patrol_done_mask_ << " fg_admits=" << fg_accepts_
                  << " fg_retires=" << fg_retires_ << " held_fg=" << prior_fg_held_edges_
                  << " pause=" << pause_accept_ << " resume=" << resume_accept_
                  << " pause_while_owed=" << pause_during_debt_ << " duplicate_hold=" << fg_duplicate_edges_
                  << " raw_deferral=" << raw_deferral_edges_ << " peer_clean=" << clean_while_repair_owed_
                  << " repair_while_held=" << repair_while_peer_held_ << " corrected=" << corrected_
                  << " uncorrectable=" << uncorrectable_ << " repair_acks=" << repair_acks_
                  << " held0=" << runs_[0].held << " held1=" << runs_[1].held << " held2=" << runs_[2].held
                  << " native_returns=" << native_returns << " physical_returns=" << physical_returns_count
                  << " failed_addr=" << local_start << '\n';
    }
};
} // namespace

int main(int argc, char** argv) {
    try {
        Bench(argc, argv).run();
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FAIL hbm3e_banked_guarded_rs_patrol_service " << error.what() << '\n';
        return 1;
    }
}
