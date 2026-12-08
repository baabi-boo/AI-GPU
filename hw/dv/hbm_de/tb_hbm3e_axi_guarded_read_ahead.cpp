// SPDX-License-Identifier: Apache-2.0
//
// Drive the optional duplex bridge only through AXI and its modeled PHY.
// Use accepted commands, naturally returned data, and passive guard audits
// to distinguish physical completion, result holding and host retirement.
#include "Vtb_hbm3e_axi_guarded_read_ahead_top.h"
#include "verilated.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using Address = std::uint64_t;
using Beat = std::array<std::uint8_t, 64>;
using Code = std::array<std::uint8_t, 72>;
using Dut = Vtb_hbm3e_axi_guarded_read_ahead_top;

constexpr unsigned kChannels = 2, kBanks = 8, kColumns = 64;
constexpr unsigned kWriter = 0, kReader = 1;
constexpr Address kBurstAddress = 0x5123b200, kWriteAddress = 0x1134a140;
constexpr Address kAperture = Address{1} << 31;
constexpr unsigned kBurstBeat = kBurstAddress / 64, kWriteBeat = kWriteAddress / 64;
constexpr unsigned kMediaBeat = kBurstBeat + 2;
constexpr unsigned kReadId = 0xa3, kWriteId = 0xd9, kReadbackId = 0xe6;
constexpr std::uint64_t kStrobe = 0x8080000080000201ULL;
constexpr unsigned kHoldHead = 23, kTimeout = 300;
constexpr unsigned kRead = 0, kWrite = 1;
constexpr unsigned kOkay = 0, kSlaveError = 2, kDecodeError = 3;
enum Command : unsigned { Act, Pre, Rd, Wr, Ref };
static_assert(kBurstBeat % kChannels == 0 && kWriteBeat % kChannels == 1);
static_assert(kWriteBeat + 4 < kBurstBeat && kStrobe != 0 && kStrobe != ~std::uint64_t{0});

bool bit(unsigned value, unsigned index) { return (value >> index) & 1u; }

template <std::size_t Size, typename Wide>
std::array<std::uint8_t, Size> unpack(const Wide& from) {
    std::array<std::uint8_t, Size> result{};
    for (std::size_t i = 0; i < Size; ++i)
        result[i] = std::uint8_t(from[i / 4] >> (8 * (i % 4)));
    return result;
}

template <std::size_t Size, typename Wide>
void pack(Wide& to, const std::array<std::uint8_t, Size>& from) {
    static_assert(Size % 4 == 0);
    for (std::size_t word = 0; word < Size / 4; ++word) {
        std::uint32_t value = 0;
        for (unsigned lane = 0; lane < 4; ++lane)
            value |= std::uint32_t(from[4 * word + lane]) << (8 * lane);
        to[word] = value;
    }
}

Beat pattern(unsigned seed) {
    Beat result{};
    for (unsigned i = 0; i < result.size(); ++i)
        result[i] = std::uint8_t((seed + 0x57u * i) ^ (i * i + 3 * (i >> 2)));
    return result;
}

// Independent extended-Hamming oracle: choose each parity-check row,
// then overall even parity. The modeled medium stores complete codewords.
Code encode(const Beat& data) {
    Code result{};
    unsigned input_bit = 0;
    for (unsigned lane = 0; lane < 8; ++lane) {
        std::array<bool, 73> bits{};
        for (unsigned p = 1; p <= 71; ++p) {
            if (p & (p - 1)) {
                bits[p] = bit(data[input_bit / 8], input_bit % 8);
                ++input_bit;
            }
        }
        for (unsigned mask = 1; mask <= 64; mask <<= 1)
            for (unsigned p = 1; p <= 71; ++p)
                if (p != mask && (p & mask)) bits[mask] ^= bits[p];
        for (unsigned p = 1; p <= 71; ++p) bits[72] ^= bits[p];
        for (unsigned p = 0; p < 72; ++p)
            if (bits[p + 1]) result[9 * lane + p / 8] |= std::uint8_t(1u << (p % 8));
    }
    return result;
}

Beat replacement(const Beat& original) {
    Beat patch{};
    for (unsigned i = 0; i < patch.size(); ++i)
        patch[i] = original[i] ^ std::uint8_t(1 + (19 * i) % 255);
    return patch;
}

Beat selected_merge(Beat old, const Beat& patch) {
    for (unsigned i = 0; i < old.size(); ++i)
        if ((kStrobe >> i) & 1u) old[i] = patch[i];
    return old;
}

struct Expected { Beat data; unsigned status; };
struct ReadEdge {
    std::optional<unsigned> tag, guard_return;
    unsigned held = 0;
};
struct ReadTxn {
    Address address;
    unsigned id;
    std::optional<unsigned> local_status;
    std::vector<Expected> expected;
    std::vector<ReadEdge> edge;
    bool ar_paid = false;
    unsigned issued = 0, retired = 0;

    bool live() const { return ar_paid && retired < expected.size(); }
};
struct WireCmd {
    unsigned op, bank, row, col, token;
    Code code;
    bool operator==(const WireCmd& other) const {
        return op == other.op && bank == other.bank && row == other.row
            && col == other.col && token == other.token && code == other.code;
    }
};
struct PhyDebt {
    unsigned op, beat, token, due;
    bool error;
    Code code;
};
struct Counts {
    unsigned ar = 0, r = 0, aw = 0, w = 0, b = 0;
    unsigned guard_read = 0, guard_read_rsp = 0, guard_write = 0, guard_write_rsp = 0;
    unsigned media = 0, geometry = 0, b_held = 0, phy_wr = 0, phy_wr_ack = 0;
    std::array<unsigned, kChannels> phy_rd{}, phy_rd_ack{};
};

class Bench {
    VerilatedContext ctx_;
    Dut d_{&ctx_};
    unsigned cycle_ = 0, checks_ = 0;
    Counts n_{};
    const Beat original_ = pattern(0x4b);
    const Beat patch_ = replacement(original_);
    const Beat merged_ = selected_merge(original_, patch_);
    std::optional<ReadTxn> read_;
    std::optional<unsigned> writer_tag_;
    bool release_head_ = false, release_write_ = false;
    bool held_r_ = false, held_b_ = false, younger_first_ = false;
    unsigned head_hold_ = 0;
    std::array<std::vector<PhyDebt>, kChannels> media_;
    std::array<std::array<std::optional<unsigned>, kBanks>, kChannels> row_;
    std::array<std::optional<WireCmd>, kChannels> held_cmd_;
    std::map<unsigned, Code> backing_;
    std::map<unsigned, unsigned> read_cas_, read_ack_;

    void check(bool condition, const char* reason) {
        ++checks_;
        if (!condition)
            throw std::runtime_error("cycle " + std::to_string(cycle_) + ": " + reason);
    }

    bool owed(unsigned op, unsigned beat) const {
        const auto& q = media_[beat % kChannels];
        return std::any_of(q.begin(), q.end(), [&](const PhyDebt& p) {
            return p.op == op && p.beat == beat;
        });
    }

    std::array<std::optional<std::size_t>, kChannels> drive_phy() {
        std::array<std::optional<std::size_t>, kChannels> selected{};
        // Bounded stalls on distinct channels exercise accepted PHY edges;
        // delaying a return below is independent of command readiness.
        d_.phy_cmd_ready = cycle_ % 7 == 2 ? 2 : cycle_ % 11 == 4 ? 1 : 3;
        d_.phy_cpl_valid = d_.phy_cpl_error = 0;
        for (unsigned ch = 0; ch < kChannels; ++ch) {
            d_.phy_cpl_token[ch] = 0;
            pack(d_.phy_cpl_rcode[ch], Code{});
            for (std::size_t i = 0; i < media_[ch].size(); ++i) {
                const auto& p = media_[ch][i];
                if (p.due > cycle_ || (p.op == Rd && p.beat == kBurstBeat && !release_head_)
                    || (p.op == Wr && !release_write_)) continue;
                selected[ch] = i;
                d_.phy_cpl_valid |= 1u << ch;
                if (p.error) d_.phy_cpl_error |= 1u << ch;
                d_.phy_cpl_token[ch] = p.token;
                pack(d_.phy_cpl_rcode[ch], p.code);
                break;
            }
        }
        return selected;
    }

    void observe_return(unsigned ch, std::optional<std::size_t> selected) {
        if (!selected) return;
        auto& q = media_[ch];
        const auto p = q.at(*selected);
        check(bit(d_.phy_cpl_valid & d_.phy_cpl_ready, ch) && d_.phy_cpl_token[ch] == p.token
              && bit(d_.phy_cpl_error, ch) == p.error && unpack<72>(d_.phy_cpl_rcode[ch]) == p.code,
              "true accepted full PHY return did not echo an actual retained command");
        if (p.op == Wr) {
            check(!p.error && n_.phy_wr == 1 && !n_.phy_wr_ack && p.beat == kWriteBeat
                  && backing_.at(p.beat) == encode(original_), "masked write committed without its old backing");
            backing_.at(p.beat) = p.code;
            ++n_.phy_wr_ack;
        } else {
            ++read_ack_[p.beat];
            ++n_.phy_rd_ack[ch];
        }
        q.erase(q.begin() + *selected);
    }

    void observe_command(unsigned ch) {
        if (!bit(d_.phy_cmd_valid, ch)) {
            check(!held_cmd_[ch], "stalled PHY command withdrew");
            return;
        }
        WireCmd c{d_.phy_cmd_op[ch], d_.phy_cmd_bank[ch], d_.phy_cmd_row[ch], d_.phy_cmd_col[ch],
                  d_.phy_cmd_token[ch], unpack<72>(d_.phy_cmd_wcode[ch])};
        if (held_cmd_[ch]) check(*held_cmd_[ch] == c, "stalled PHY command payload changed");
        if (!bit(d_.phy_cmd_ready, ch)) {
            held_cmd_[ch] = c;
            return;
        }
        held_cmd_[ch].reset();
        check(c.bank < kBanks && c.col < kColumns && c.op <= Ref, "invalid accepted PHY geometry");
        auto& open = row_[ch][c.bank];
        if (c.op == Act) {
            check(!open, "accepted ACT over an open modeled row");
            open = c.row;
            return;
        }
        if (c.op == Pre) {
            check(open.has_value(), "accepted PRE without an open modeled row");
            open.reset();
            return;
        }
        if (c.op == Ref) {
            check(!open, "accepted per-bank REF over an open modeled row");
            return;
        }

        check(open && *open == c.row, "accepted CAS without its real activated row");
        const unsigned beat = ((c.row * kBanks + c.bank) * kColumns + c.col) * kChannels + ch;
        auto& q = media_[ch];
        check(std::none_of(q.begin(), q.end(), [&](const PhyDebt& p) { return p.token == c.token; }),
              "full PHY token reused before acknowledgement on its own channel");
        check(backing_.count(beat) == 1, "PHY CAS escaped actual initialized backing");
        if (c.op == Wr) {
            check(writer_tag_ && !n_.phy_wr && beat == kWriteBeat && read_ack_[beat] == 1
                  && c.code == encode(merged_), "masked WR did not follow genuine RMW or preserve all 576 bits");
            ++n_.phy_wr;
        } else {
            check(c.code == Code{}, "READ carried spurious write code");
            if (beat == kWriteBeat && n_.b == 0) {
                check(writer_tag_ && read_cas_[beat] == 0 && backing_.at(beat) == encode(original_),
                      "masked write did not read its original full beat exactly once");
            } else {
                check(read_ && read_->live() && !read_->local_status
                      && beat >= read_->address / 64 && beat < read_->address / 64 + read_->issued
                      && read_cas_[beat] == (beat == kWriteBeat ? 1u : 0u),
                      "PHY read did not belong to the exact normalized accepted guard beat");
                if (beat == kWriteBeat)
                    check(n_.b == 1 && n_.phy_wr_ack == 1 && backing_.at(beat) == encode(merged_),
                          "post-B readback did not see the physically committed full beat");
            }
            ++read_cas_[beat];
            ++n_.phy_rd[ch];
        }
        q.push_back({c.op, beat, c.token, cycle_ + (ch == 0 ? 5u : 3u),
                     c.op == Rd && beat == kMediaBeat, c.op == Wr ? c.code : backing_.at(beat)});
    }

    void observe_guard() {
        const auto offered = d_.audit_req_valid;
        const auto admitted = unsigned(offered & d_.audit_req_ready);
        const auto returned = unsigned(d_.audit_rsp_valid & d_.audit_rsp_ready);
        check((admitted & (admitted - 1u)) == 0, "more than one shared guard request accepted on one edge");
        if (bit(offered, kReader)) {
            check(read_ && read_->live() && !read_->local_status && read_->issued < read_->expected.size(),
                  "unowned guard READ or malformed AR reached actual guard");
            auto& r = *read_;
            const bool host_r = d_.s_rvalid && d_.s_rready;
            check(r.issued >= r.retired && r.issued - r.retired < (host_r ? 3u : 2u),
                  "third read credit offered before actual AXI R handshake");
            check(d_.audit_req_op[kReader] == kRead && d_.audit_req_beat[kReader] == r.address / 64 + r.issued
                  && !d_.audit_req_strobe[kReader] && unpack<64>(d_.audit_req_data[kReader]) == Beat{},
                  "guard read authority was not the exact sequential normalized full beat");
            if (bit(admitted, kReader)) {
                const unsigned tag = d_.audit_req_tag[kReader];
                for (const auto& prior : r.edge)
                    check(!prior.tag || prior.guard_return || *prior.tag != tag,
                          "client tag reused while its native read debt remained");
                r.edge[r.issued++].tag = tag;
                ++n_.guard_read;
            }
        }
        if (bit(offered, kWriter)) {
            check(n_.w == 1 && !writer_tag_ && d_.audit_req_op[kWriter] == kWrite
                  && d_.audit_req_beat[kWriter] == kWriteBeat && d_.audit_req_strobe[kWriter] == kStrobe
                  && unpack<64>(d_.audit_req_data[kWriter]) == patch_,
                  "guard writer captured the wrong accepted AXI bytes, beat, mask or op");
            if (bit(admitted, kWriter)) {
                writer_tag_ = d_.audit_req_tag[kWriter];
                ++n_.guard_write;
            }
        }
        if (bit(returned, kReader)) {
            check(read_ && read_->live() && d_.audit_rsp_op[kReader] == kRead,
                  "unexpected actual guard read result owner/op");
            auto& r = *read_;
            const auto found = std::find_if(r.edge.begin(), r.edge.end(), [&](const ReadEdge& e) {
                return e.tag && !e.guard_return && *e.tag == d_.audit_rsp_tag[kReader];
            });
            check(found != r.edge.end(), "actual guard READ did not return its admitted full tag");
            const auto i = std::size_t(found - r.edge.begin());
            const auto beat = unsigned(r.address / 64) + unsigned(i);
            const auto& e = r.expected[i];
            check(read_ack_[beat] == (beat == kWriteBeat ? 2u : 1u)
                  && bit(d_.audit_rsp_error, kReader) == (e.status == kSlaveError)
                  && !bit(d_.audit_rsp_corrected, kReader)
                  && unpack<64>(d_.audit_rsp_data[kReader]) == e.data,
                  "true guard result differed from paid PHY data or media status");
            found->guard_return = cycle_;
            ++n_.guard_read_rsp;
        }
        if (bit(returned, kWriter)) {
            check(writer_tag_ && d_.audit_rsp_tag[kWriter] == *writer_tag_ && d_.audit_rsp_op[kWriter] == kWrite
                  && n_.phy_wr_ack == 1 && !n_.guard_write_rsp && backing_.at(kWriteBeat) == encode(merged_)
                  && !bit(d_.audit_rsp_error | d_.audit_rsp_corrected, kWriter)
                  && unpack<64>(d_.audit_rsp_data[kWriter]) == Beat{},
                  "guard writer returned before its exact tagged physical WR acknowledgement");
            ++n_.guard_write_rsp;
        }
    }

    void observe_axi() {
        const bool read_live = read_ && read_->live();
        check(bool(d_.s_arready) == !read_live && bool(d_.axi_read_drained) == !read_live,
              "active AXI read context or held response did not retain ownership");
        if (held_r_) check(d_.s_rvalid, "stalled AXI R withdrew");
        if (d_.s_rvalid) {
            check(read_live, "AXI R appeared without its actual AR");
            auto& r = *read_;
            const unsigned i = r.retired;
            const auto& e = r.expected[i];
            check(d_.s_rid == r.id && bool(d_.s_rlast) == (i + 1 == r.expected.size())
                  && d_.s_rresp == e.status && unpack<64>(d_.s_rdata) == e.data,
                  "AXI R order, full data, status, ID or last beat differed");
            check(r.local_status ? r.issued == 0 : r.edge[i].guard_return.has_value(),
                  "AXI R offered before its actual guard result or after rejected media activity");
            held_r_ = !d_.s_rready;
            if (held_r_) {
                ++r.edge[i].held;
            } else {
                ++n_.r;
                if (r.local_status) ++n_.geometry;
                else if (e.status == kSlaveError) ++n_.media;
                ++r.retired;
            }
        }
        if (d_.s_arvalid && d_.s_arready) {
            check(read_ && !read_->ar_paid && d_.s_arid == read_->id && d_.s_araddr == read_->address
                  && unsigned(d_.s_arlen) + 1 == read_->expected.size()
                  && d_.s_arsize == 6 && d_.s_arburst == 1 && !d_.s_arlock,
                  "wrong AR context accepted");
            read_->ar_paid = true;
            ++n_.ar;
        }

        if (d_.s_awvalid && d_.s_awready) {
            check(!n_.aw && d_.s_awaddr == kWriteAddress && d_.s_awid == kWriteId && d_.s_awlen == 0
                  && d_.s_awsize == 6 && d_.s_awburst == 1 && !d_.s_awlock,
                  "wrong or duplicate AW accepted");
            ++n_.aw;
        }
        if (d_.s_wvalid && d_.s_wready) {
            check(n_.aw == 1 && !n_.w && d_.s_wlast && d_.s_wstrb == kStrobe
                  && unpack<64>(d_.s_wdata) == patch_, "accepted W lost AW ownership, data, mask or last");
            ++n_.w;
        }
        if (held_b_) check(d_.s_bvalid, "stalled AXI B withdrew");
        if (d_.s_bvalid) {
            check(n_.w == 1 && n_.guard_write_rsp == 1 && n_.phy_wr_ack == 1 && !n_.b
                  && d_.s_bid == kWriteId && d_.s_bresp == kOkay, "B without true write ACK or wrong ID/status");
            held_b_ = !d_.s_bready;
            if (held_b_) ++n_.b_held;
            else ++n_.b;
        }
    }

    void step() {
        d_.clk = 0;
        const auto selected = drive_phy();
        d_.eval();
        if (!d_.reset) {
            check(!d_.phy_protocol_fault && !d_.refresh_overdue && !d_.guard_protocol_fault
                  && !d_.axi_write_protocol_fault && !d_.axi_read_protocol_fault
                  && !d_.axi_read_corrected_pulse,
                  "bounded traffic, local geometry or matching media failure raised unrelated telemetry");
            for (unsigned ch = 0; ch < kChannels; ++ch) {
                observe_return(ch, selected[ch]);
                observe_command(ch);
            }
            observe_guard();
            observe_axi();
        }
        ctx_.timeInc(1);
        d_.clk = 1;
        d_.eval();
        ctx_.timeInc(1);
        ++cycle_;
    }

    template <typename Condition>
    void wait_until(Condition met, const char* description) {
        for (unsigned t = 0; t < kTimeout && !met(); ++t) step();
        check(met(), description);
    }

    void submit_read(Address address, unsigned id, const std::vector<Expected>& expected,
                     std::optional<unsigned> local_status = {}) {
        check(!d_.s_arvalid && (!read_ || (read_->ar_paid && !read_->live()))
              && !expected.empty() && expected.size() <= 256, "fixture tried to replace an active read");
        read_ = ReadTxn{address, id, local_status, expected, std::vector<ReadEdge>(expected.size())};
        d_.s_araddr = address;
        d_.s_arid = id;
        d_.s_arlen = unsigned(expected.size() - 1);
        d_.s_arsize = 6;
        d_.s_arburst = 1;
        d_.s_arlock = 0;
        d_.s_arvalid = 1;
        wait_until([&] { return read_->ar_paid; }, "AR did not handshake");
        d_.s_arvalid = 0;
        d_.s_araddr = 0x123456789ab0ULL;
        d_.s_arid = 0x19;
        d_.s_arlen = 0xfe;
    }

    void masked_write_while_read_owed() {
        d_.s_awvalid = 1;
        d_.s_awaddr = kWriteAddress;
        d_.s_awid = kWriteId;
        d_.s_awlen = 0;
        d_.s_awsize = 6;
        d_.s_awburst = 1;
        d_.s_awlock = 0;
        wait_until([&] { return n_.aw == 1; }, "AW stalled behind unrelated read PHY debt");
        d_.s_awvalid = 0;
        d_.s_awaddr = kBurstAddress;
        d_.s_awid = 0x34;
        d_.s_wvalid = d_.s_wlast = 1;
        d_.s_wstrb = kStrobe;
        pack(d_.s_wdata, patch_);
        wait_until([&] { return n_.w == 1; }, "masked W stalled behind unrelated read PHY debt");
        d_.s_wvalid = d_.s_wlast = 0;
        d_.s_wstrb = ~kStrobe;
        pack(d_.s_wdata, Beat{});
        wait_until([&] { return owed(Wr, kWriteBeat); }, "partial write never reached exact physical WR");
        for (unsigned i = 0; i < 11; ++i) {
            step();
            check(!d_.s_bvalid && !n_.phy_wr_ack && owed(Wr, kWriteBeat) && owed(Rd, kBurstBeat)
                  && read_->issued == 2 && !d_.s_rvalid && backing_.at(kWriteBeat) == encode(original_),
                  "physical RMW modified memory or exposed a response before its held real write acknowledgement");
        }
        release_write_ = true;
        wait_until([&] { return held_b_; }, "B did not progress independently of the withheld older READ");
        for (unsigned i = 0; i < 7; ++i) step();
        check(n_.b_held >= 8 && !n_.b && n_.phy_wr_ack == 1 && owed(Rd, kBurstBeat)
              && backing_.at(kWriteBeat) == encode(merged_), "the real write ACK did not hold its own B");
        d_.s_bready = 1;
        wait_until([&] { return n_.b == 1; }, "held B did not retire");
        d_.s_bready = 0;
        check(!n_.r && read_->issued == 2 && owed(Rd, kBurstBeat),
              "write receipt did not retire independently of both occupied read credits");
    }

    void four_read_credits() {
        std::vector<Expected> expected;
        for (unsigned i = 0; i < 4; ++i) {
            const auto data = pattern(0x21 + 29 * i);
            backing_.emplace(kBurstBeat + i, encode(data));
            expected.push_back(i == 2 ? Expected{Beat{}, kSlaveError} : Expected{data, kOkay});
        }
        submit_read(kBurstAddress, kReadId, expected);
        wait_until([&] { return owed(Rd, kBurstBeat) && read_->edge[1].guard_return.has_value(); },
                   "younger channel did not return a real read behind the withheld older channel");
        check(read_->issued == 2 && read_->edge[0].tag && read_->edge[1].tag
              && read_->edge[0].tag != read_->edge[1].tag && !read_->edge[0].guard_return
              && read_ack_[kBurstBeat] == 0 && read_ack_[kBurstBeat + 1] == 1 && !d_.s_rvalid,
              "real second channel was not observably complete while the older native token was still owed");
        younger_first_ = true;

        masked_write_while_read_owed();
        release_head_ = true;
        wait_until([&] { return held_r_; }, "head R did not become visible from the real older PHY return");
        for (unsigned i = 0; i < kHoldHead; ++i) {
            step();
            check(read_->retired == 0 && read_->issued == 2 && read_->edge[0].guard_return
                  && *read_->edge[1].guard_return < *read_->edge[0].guard_return
                  && read_cas_[kMediaBeat] == 0 && d_.s_rvalid,
                  "both guard returns released credit before an actual oldest R handshake");
        }
        head_hold_ = read_->edge[0].held;

        d_.s_rready = 1;
        step();
        check(read_->retired == 1, "first actual R handshake did not retire exactly one credit");
        d_.s_rready = 0;
        wait_until([&] { return read_->edge[2].guard_return.has_value() && read_->edge[1].held >= 5; },
                   "freed read credit did not admit and return the next real beat while R2 remained stalled");
        check(read_->issued == 3 && read_->retired == 1 && read_cas_[kBurstBeat + 3] == 0,
              "holding the second R did not retain the second batch of two credits");

        d_.s_rready = 1;
        step();
        check(read_->retired == 2, "second actual R handshake did not expose the ordered media result");
        d_.s_rready = 0;
        wait_until([&] { return read_->edge[2].held >= 5 && read_->edge[3].guard_return.has_value(); },
                   "held media-error R did not allow its next paid younger success");
        check(read_->issued == 4 && read_->retired == 2 && !n_.media, "media loss retired without actual R");
        d_.s_rready = 1;
        wait_until([&] { return !read_->live(); }, "the ordered tail did not finish");
        check(n_.r == 4 && n_.media == 1 && n_.guard_read == 4 && n_.guard_read_rsp == 4,
              "four ordered AXI beats did not exactly reconcile to four real lower results");
    }

public:
    void run() {
        d_.reset = 1;
        d_.s_awvalid = d_.s_wvalid = d_.s_arvalid = d_.s_bready = d_.s_rready = 0;
        step();
        step();
        d_.reset = 0;
        backing_.emplace(kWriteBeat, encode(original_));
        for (unsigned i = 0; i < merged_.size(); ++i)
            check((merged_[i] != original_[i]) == bool((kStrobe >> i) & 1u),
                  "fixture did not distinguish every selected lane from its backing");
        four_read_credits();

        check(n_.b == 1 && n_.b_held >= 8 && encode(original_) != encode(merged_),
              "post-B readback has no independently observed committed RMW");
        submit_read(kWriteAddress, kReadbackId, {{merged_, kOkay}});
        wait_until([&] { return !read_->live(); }, "post-B readback did not return the complete merged beat");

        // Aligned 4 KiB crossing, an out-of-aperture start with the same low
        // physical address, then an in-range start whose span falls outside.
        struct RejectedSpan { Address start; unsigned status; };
        constexpr RejectedSpan rejects[] = {
            {0x5123bfc0, kSlaveError}, {kAperture + kBurstAddress, kDecodeError}, {kAperture - 64, kDecodeError}
        };
        for (const auto& span : rejects) {
            submit_read(span.start, 0xb1 + n_.geometry, {{Beat{}, span.status}, {Beat{}, span.status}}, span.status);
            wait_until([&] { return !read_->live(); }, "local invalid span did not drain its exact declared length");
        }
        for (unsigned i = 0; i < 5; ++i) step();
        check(n_.aw == 1 && n_.w == 1 && n_.b == 1 && n_.ar == 5 && n_.r == 11 && n_.geometry == 6
              && n_.guard_read == 5 && n_.guard_read_rsp == 5 && n_.guard_write == 1 && n_.guard_write_rsp == 1
              && n_.phy_rd == std::array<unsigned, kChannels>{2, 4} && n_.phy_rd_ack == n_.phy_rd
              && n_.phy_wr == 1 && n_.phy_wr_ack == 1 && media_[0].empty() && media_[1].empty()
              && younger_first_ && head_hold_ > kHoldHead && n_.media == 1 && d_.axi_read_drained,
              "end-to-end AXI, guard and physical debt did not balance against the directed scope");
        d_.final();
        std::cout << "PASS hbm3e_axi_guarded_read_ahead checks=" << checks_ << " cycles=" << cycle_
                  << " axi_ar=" << n_.ar << " axi_r=" << n_.r << " axi_b=" << n_.b
                  << " guard_read=" << n_.guard_read << " guard_write=" << n_.guard_write
                  << " phy_rd_ch0=" << n_.phy_rd[0] << " phy_rd_ch1=" << n_.phy_rd[1] << " phy_wr=" << n_.phy_wr
                  << " slave_media=" << n_.media << " head_hold=" << head_hold_
                  << " younger_first=" << younger_first_ << " geometry=" << n_.geometry << "\n";
    }
};
} // namespace

int main() {
    try {
        Bench{}.run();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL hbm3e_axi_guarded_read_ahead " << e.what() << "\n";
        return 1;
    }
}
