// SPDX-License-Identifier: Apache-2.0
// Directed native verification for the isolated paired-sector storage leaf.
// The bank, RAM and ECC are real stock RTL. The only backing peer here is a
// typed receipt model; this does not mount P97, a NoC, or a physical HBM PHY.
#include "Vtb_l2_sector_residency_top.h"
#include "p2_golden_ref.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <cstdlib>
#include <deque>
#include <iostream>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>

namespace {

using Data = std::array<uint32_t, 16>;
using Code = std::array<uint32_t, 18>;
using RawWb = std::array<uint32_t, 20>;
constexpr uint64_t A = 0x2000, U = A + 64, X = 0x2200;
constexpr uint64_t Y = 0x2140, Z = 0x20c0, Next = 0x2400;
constexpr unsigned kOldPart = 1, kNewPart = 6, kOldWay = 2;
constexpr unsigned kHold = 6, kTimeout = 100;

enum Op : unsigned { Read, InstallClean, WriteHit };
enum Status : unsigned {
    ReadHit, LineMiss, SectorMiss, Installed, DirtyWritten,
    BadCmd, PartitionRejected, AlreadyPresent, TagIntegrity, BankIntegrity, WritebackFailed
};
enum Receipt : unsigned { Committed = 0, BackingError = 2 };

Data pattern(unsigned salt) {
    Data result{};
    for (unsigned i = 0; i < 64; ++i) {
        const auto b = uint32_t(uint8_t((117 + 29 * i + 13 * (i / 8)) ^ salt));
        result[i / 4] |= b << (8 * (i % 4));
    }
    return result;
}

const Data lower = pattern(0x00), upper = pattern(0xff);
const Data lower_dirty = pattern(0x71), upper_dirty = pattern(0x6a);
const Data x_data = pattern(0xf3), y_data = pattern(0x50), z_data = pattern(0xe7);
const Data new_data = pattern(0x31), backing_old_l = pattern(0x66), backing_old_u = pattern(0xb9);

template <size_t N, typename V>
std::array<uint32_t, N> wide(const V& v) {
    std::array<uint32_t, N> result{};
    for (size_t i = 0; i < N; ++i)
        result[i] = v[i];
    return result;
}

Code encode(const Data& bytes) {
    // Eight native Hsiao codewords: each parity byte follows its own word.
    // Use the existing independent P2 golden parity oracle, not a DUT tap.
    Code out{};
    for (unsigned w = 0; w < 8; ++w) {
        const uint64_t x = uint64_t(bytes[2 * w]) | (uint64_t(bytes[2 * w + 1]) << 32);
        p2_ref::wide_set_bits(out.data(), out.size(), 72 * w, 64, x);
        p2_ref::wide_set_bits(out.data(), out.size(), 72 * w + 64, 8, p2_ref::hsiao_parity(x));
    }
    return out;
}

struct Command {
    unsigned op, id;
    uint64_t addr;
    unsigned partition, candidate;
    Data data{};
};

struct Response {
    unsigned status, id;
    uint64_t addr;
    unsigned partition, way;
    bool dirty, ce, ue;
    Data data;
    bool operator==(const Response& rhs) const {
        return status == rhs.status && id == rhs.id && addr == rhs.addr
            && partition == rhs.partition && way == rhs.way && dirty == rhs.dirty
            && ce == rhs.ce && ue == rhs.ue && data == rhs.data;
    }
};

struct Meta {
    uint64_t tag;
    unsigned partition, valid, dirty, parity;
    bool same_fields(const Meta& rhs) const {
        return tag == rhs.tag && partition == rhs.partition && valid == rhs.valid
            && dirty == rhs.dirty;
    }
    bool operator==(const Meta& rhs) const { return same_fields(rhs) && parity == rhs.parity; }
};

struct BankOp {
    bool write;
    unsigned bank, set, way, row, watch;
    Code code;
    std::optional<Meta> after_meta;
};

enum Watch : unsigned { ALo, AHi, SameBank, OtherBank, AlternateWay };

BankOp bank_op(bool write, uint64_t addr, unsigned logical_way, Watch watch, const Data& data,
               std::optional<Meta> after_meta = {}) {
    const unsigned set = (addr >> 7) & 3, sector = (addr >> 6) & 1;
    const unsigned way = 2 * logical_way + sector;
    return BankOp{write, set & 1, set, way, (set >> 1) * 8 + way,
                  unsigned(watch), encode(data), after_meta};
}

struct Write {
    unsigned id;
    uint64_t addr;
    unsigned partition;
    Data data;
};

constexpr uint64_t FullStrobe = UINT64_MAX;

struct Counts {
    unsigned checks = 0, cycles = 0, commands = 0, results = 0;
    unsigned bank_read = 0, bank_write = 0, bank_ack = 0, commits = 0;
    unsigned wb_lower = 0, wb_upper = 0, wb_accept = 0;
    unsigned receipt_clean = 0, receipt_fail = 0, refused = 0;
    unsigned wb_hold = 0, wait_receipt = 0, rsp_hold = 0;
};

class Bench {
public:
    explicit Bench(VerilatedContext& ctx) : dut_(&ctx) {
        dut_.clk = 0;
        dut_.reset = 1;
        dut_.cmd_valid = 0;
        dut_.cmd_op = 0;
        dut_.cmd_id = 0;
        dut_.cmd_addr = 0;
        dut_.cmd_partition = 0;
        dut_.cmd_repl_way = 0;
        for (unsigned i = 0; i < 16; ++i)
            dut_.cmd_data[i] = 0;
        dut_.rsp_ready = 0;
        dut_.wb_req_ready = 0;
        dut_.write_receipt_valid = 0;
        dut_.write_receipt_id = 0;
        dut_.write_receipt_addr = 0;
        dut_.write_receipt_partition = 0;
        dut_.write_receipt_strobe = 0;
        dut_.write_receipt_status = 0;
        for (unsigned i = 0; i < 4; ++i)
            tick();
        dut_.reset = 0;
        eval();
        need(dut_.configuration_ok && !dut_.busy && !dut_.parked && !dut_.protocol_fault,
             "fixed real bank geometry failed to open cleanly");
        need(meta() == Meta{} && !dut_.meta_site_live,
             "reset retained valid or dirty data-bank metadata");
        backing_.emplace(A, backing_old_l);
        backing_.emplace(U, backing_old_u);
        tick();
    }

    void phase(const char* label) { phase_ = label; }
    void need(bool yes, const char* why) {
        ++count_.checks;
        if (!yes)
            throw std::runtime_error(std::string(phase_) + " c" + std::to_string(count_.cycles)
                                     + ": " + why);
    }

    void expect(BankOp op) { bank_plan_.push_back(op); }
    void send(const Command& command);
    void hold_next(const Command& command);
    void accept_offered();
    void result(Status status, unsigned way, bool dirty = false, const Data& data = {});
    void hold_result(unsigned n);
    void verify_live(unsigned mask);
    void query_ways(uint64_t addr, unsigned mask);
    void verify_meta(uint64_t tag, unsigned partition, unsigned valid, unsigned dirty);
    void verify_storage();
    void wb_offer(const Write& want);
    void accept_write(const Write& want);
    void wait_receipt(unsigned n);
    void settle(unsigned status);
    void refuse(unsigned status, bool early);
    void verify_backing(const Data& l, const Data& u);
    void freeze_old();
    void authorize_replacement() { permit_commit_ = true; }
    void wait_parked(const Command& candidate);
    void finish(const char* label, bool parked = false, bool protocol = false);

    const Counts& counts() const { return count_; }

private:
    void tick();
    void eval() { dut_.eval(); }
    void sample();
    void drive_offer(const Command& command);
    void check_write(const Write& want);
    void receipt(const Write& want, unsigned status);
    Response response() const;
    RawWb write_bits() const { return wide<20>(dut_.wb_req_out); }
    bool wb_valid() const { return (dut_.wb_req_out[19] >> 29) & 1u; }
    Meta meta() const;
    void wait_for_response();
    void wait_for_write(const Write& want);

    Vtb_l2_sector_residency_top dut_;
    Counts count_{};
    const char* phase_ = "reset";
    std::optional<Command> owned_;
    std::optional<Command> offered_;
    std::optional<Response> held_rsp_;
    std::optional<RawWb> held_wb_;
    std::optional<BankOp> arriving_bank_ack_;
    std::deque<BankOp> bank_plan_;
    std::optional<Write> wb_expected_, wb_owed_;
    std::array<Code, 5> rows_{};
    std::map<uint64_t, Data> backing_;
    Meta expected_meta_{};
    std::optional<Meta> frozen_old_;
    unsigned paid_ = 0;
    bool permit_park_ = false, permit_commit_ = true, permit_protocol_ = false;
    bool track_paid_ = false;
};
Meta Bench::meta() const {
    return Meta{dut_.meta_a_tag, dut_.meta_a_partition, dut_.meta_a_valid,
                dut_.meta_a_dirty, dut_.meta_a_parity};
}

Response Bench::response() const {
    return Response{dut_.rsp_status, dut_.rsp_id, dut_.rsp_addr, dut_.rsp_partition,
                    dut_.rsp_way, bool(dut_.rsp_dirty), bool(dut_.rsp_ecc_ce),
                    bool(dut_.rsp_ecc_ue), wide<16>(dut_.rsp_data)};
}

void Bench::verify_storage() {
    for (unsigned i = 0; i < rows_.size(); ++i)
        need(wide<18>(dut_.raw_codeword[i]) == rows_[i],
             "physical SRAM row differs from independently encoded accepted bank writes");
    need(meta() == expected_meta_, "shared physical line-way metadata or parity moved outside its accepted commit");
    if (frozen_old_)
        need(meta() == *frozen_old_, "retained victim tag, owner, masks or parity changed before replacement");
}

void Bench::check_write(const Write& want) {
    const auto raw = write_bits();
    auto get = [&raw](unsigned lo, unsigned n) {
        return p2_ref::wide_get_bits(raw.data(), raw.size(), lo, n);
    };
    Data data{};
    for (unsigned i = 0; i < data.size(); ++i)
        data[i] = uint32_t(get(68 + 32 * i, 32));
    need(get(637, 1) == 1 && get(636, 1) == 1 && !get(0, 1)
         && get(628, 8) == want.id && get(580, 48) == want.addr
         && get(1, 3) == want.partition && get(4, 64) == FullStrobe
         && data == want.data,
         "victim WRITE substituted original bit6/owner, parent ID, full strobe or real SRAM data");
}

void Bench::sample() {
    need(dut_.configuration_ok, "live fixed geometry unexpectedly invalid");
    need(permit_park_ || !dut_.parked, "storage parked without an owned failure");
    need(permit_protocol_ || !dut_.protocol_fault, "unexpected storage protocol fault");

    if (track_paid_ && !permit_protocol_)
        need(dut_.victim_paid_mask == paid_, "victim paid mask changed without an exact typed completion");

    const unsigned got_ack = dut_.bank_rsp_valid;
    need(got_ack == (arriving_bank_ack_ ? (1u << arriving_bank_ack_->bank) : 0u),
         "real stock bank ACK missing, unsolicited, duplicate, or on a wrong bank");
    if (arriving_bank_ack_) {
        const auto& op = *arriving_bank_ack_;
        const unsigned b = op.bank;
        need(bool((dut_.bank_rsp_was_write >> b) & 1u) == op.write
             && !(dut_.bank_rsp_was_scrub & (1u << b))
             && dut_.bank_rsp_set[b] == op.set && dut_.bank_rsp_way[b] == op.way,
             "registered real bank ACK lost set, widened way, op or scrub identity");
        if (!op.write)
            need(wide<18>(dut_.bank_rsp_rdata_cw[b]) == op.code,
                 "real stock SRAM read codeword is not the selected sector's 576-bit codeword");
        ++count_.bank_ack;
        arriving_bank_ack_.reset();
    }

    const unsigned bank = dut_.bank_req_valid;
    if (bank) {
        need(owned_.has_value() && !bank_plan_.empty(), "unowned or extra stock bank operation");
        const auto op = bank_plan_.front();
        bank_plan_.pop_front();
        const unsigned b = op.bank;
        need(bank == (1u << b) && bool((dut_.bank_req_write >> b) & 1u) == op.write
             && !(dut_.bank_req_is_scrub & (1u << b))
             && dut_.bank_req_set[b] == op.set && dut_.bank_req_way[b] == op.way
             && dut_.bank_req_row[b] == op.row,
             "real stock bank request substituted bank/set/widened-way/physical-row or type");
        need(bool(dut_.commit_fire) == op.write, "bank mutation was not the storage's real commit edge");
        if (op.write) {
            need(permit_commit_ && !wb_owed_ && !wb_valid(),
                 "old row was overwritten before the last genuine matching receipt");
            need(dut_.bank_req_word_en[b] == 0xff
                 && wide<18>(dut_.bank_req_wdata_cw[b]) == op.code,
                 "bank store did not write every exact 72-bit codeword lane");
            rows_[op.watch] = op.code;
            if (op.after_meta)
                expected_meta_ = *op.after_meta;
            if (frozen_old_)
                frozen_old_.reset();
            ++count_.bank_write;
            ++count_.commits;
        } else {
            ++count_.bank_read;
        }
        arriving_bank_ack_ = op;
    } else {
        need(!dut_.commit_fire, "metadata commit without an actual real bank storage write");
    }

    if (held_wb_)
        need(wb_valid() && write_bits() == *held_wb_, "held real victim request was retracted or changed");
    if (wb_valid()) {
        need(owned_.has_value() && wb_expected_.has_value() && !wb_owed_
             && !dut_.commit_fire && !arriving_bank_ack_ && !got_ack && !bank,
             "victim WRITE issued before its real bank read or before older receipt was paid");
        check_write(*wb_expected_);
        if (dut_.wb_req_ready) {
            wb_owed_ = wb_expected_;
            wb_expected_.reset();
            held_wb_.reset();
            ++count_.wb_accept;
            if (wb_owed_->addr & 64)
                ++count_.wb_upper;
            else
                ++count_.wb_lower;
        } else {
            held_wb_ = write_bits();
            ++count_.wb_hold;
        }
    }

    if (dut_.write_receipt_valid && dut_.write_receipt_ready) {
        need(wb_owed_.has_value() && !wb_valid() && !permit_protocol_,
             "typed receipt was accepted without previous matching WRITE acceptance");
        const auto want = *wb_owed_;
        need(dut_.write_receipt_id == want.id && dut_.write_receipt_addr == want.addr
             && dut_.write_receipt_partition == want.partition
             && dut_.write_receipt_strobe == FullStrobe,
             "accepted typed receipt did not exactly match its old debt");
        if (dut_.write_receipt_status == Committed) {
            backing_.at(want.addr) = want.data;
            paid_ |= (want.addr & 64) ? 2u : 1u;
            ++count_.receipt_clean;
        } else {
            need(dut_.write_receipt_status == BackingError, "unexpected receipt status paid");
            ++count_.receipt_fail;
        }
        wb_owed_.reset();
    }

    if (held_rsp_)
        need(dut_.rsp_valid && response() == *held_rsp_, "held public response lost its complete result tuple");
    if (dut_.rsp_valid) {
        need(owned_.has_value() && !arriving_bank_ack_ && !got_ack && !bank && bank_plan_.empty(),
             "public response preceded real registered stock-bank completion");
        if (dut_.rsp_ready) {
            need(!(dut_.cmd_valid && dut_.cmd_ready), "one-slot storage accepted a replacement on old result pay");
            ++count_.results;
            owned_.reset();
            held_rsp_.reset();
        } else {
            held_rsp_ = response();
            ++count_.rsp_hold;
        }
    }

    if (dut_.cmd_valid && dut_.cmd_ready) {
        need(offered_.has_value() && !owned_, "storage accepted a command while an older command was outstanding");
        const auto& cmd = *offered_;
        need(dut_.cmd_addr == cmd.addr && dut_.cmd_op == cmd.op && dut_.cmd_id == cmd.id
             && dut_.cmd_partition == cmd.partition && dut_.cmd_repl_way == cmd.candidate
             && wide<16>(dut_.cmd_data) == cmd.data,
             "actual offered command changed before acceptance");
        owned_ = offered_;
        offered_.reset();
        ++count_.commands;
    }
}

void Bench::tick() {
    dut_.clk = 0;
    eval();
    if (!dut_.reset)
        sample();
    dut_.clk = 1;
    eval();
    ++count_.cycles;
    dut_.clk = 0;
    eval();
    if (!dut_.reset)
        verify_storage();
}

void Bench::drive_offer(const Command& cmd) {
    need(!offered_ && !dut_.cmd_valid, "bench attempted to replace an unaccepted command");
    offered_ = cmd;
    dut_.cmd_op = cmd.op;
    dut_.cmd_id = cmd.id;
    dut_.cmd_addr = cmd.addr;
    dut_.cmd_partition = cmd.partition;
    dut_.cmd_repl_way = cmd.candidate;
    for (unsigned i = 0; i < cmd.data.size(); ++i)
        dut_.cmd_data[i] = cmd.data[i];
    dut_.cmd_valid = 1;
    eval();
}

void Bench::hold_next(const Command& cmd) {
    wait_for_response();
    drive_offer(cmd);
    for (unsigned n = 0; n < kHold; ++n) {
        need(dut_.cmd_valid && !dut_.cmd_ready && dut_.rsp_valid && !dut_.rsp_ready,
             "held public result reopened one-slot command admission");
        tick();
    }
}

void Bench::send(const Command& cmd) {
    need(!owned_, "bench attempted an unsupported second owned command");
    drive_offer(cmd);
    accept_offered();
}

void Bench::accept_offered() {
    need(!owned_ && offered_.has_value() && dut_.cmd_valid, "bench cannot accept absent or overlapping command");
    const auto cmd = *offered_;
    for (unsigned n = 0; !owned_ && n < kTimeout; ++n)
        tick();
    need(owned_.has_value() && !offered_ && dut_.busy, "directed legal command never received actual ingress credit");
    dut_.cmd_valid = 0;
    // Mutate only inactive inputs. Any later physical row, partition and ID
    // must be from the captured command, not the currently visible bus.
    dut_.cmd_addr = 0x1234000041c0;
    dut_.cmd_id ^= 0xff;
    dut_.cmd_partition ^= 0x7;
    dut_.cmd_repl_way ^= 0x3;
    for (unsigned i = 0; i < cmd.data.size(); ++i)
        dut_.cmd_data[i] ^= UINT32_MAX;
    eval();
}

void Bench::wait_for_response() {
    for (unsigned n = 0; !dut_.rsp_valid && n < kTimeout; ++n)
        tick();
    need(dut_.rsp_valid && owned_.has_value() && !dut_.cmd_ready,
         "public result missing or result ownership did not protect its one slot");
}

void Bench::hold_result(unsigned n) {
    wait_for_response();
    const auto held = response();
    for (unsigned i = 0; i < n; ++i) {
        need(dut_.rsp_valid && !dut_.rsp_ready && !dut_.cmd_ready && response() == held,
             "public result backpressure altered result or reopened ingress");
        tick();
    }
}

void Bench::result(Status status, unsigned way, bool dirty, const Data& data) {
    wait_for_response();
    const auto& cmd = *owned_;
    const Response want{status, cmd.id, cmd.addr, cmd.partition, way, dirty, false, false, data};
    need(response() == want, "public response status, identity, way, dirty, ECC or sector payload wrong");
    dut_.rsp_ready = 1;
    tick();
    dut_.rsp_ready = 0;
    eval();
    track_paid_ = false;
    need(!owned_ && !dut_.rsp_valid && bank_plan_.empty() && !arriving_bank_ack_,
         "accepted public result failed to clear its registered storage command");
}

void Bench::verify_live(unsigned mask) {
    need(dut_.meta_site_live == mask, "target line-way or an independent sentinel disagrees with actual metadata");
}

void Bench::query_ways(uint64_t addr, unsigned mask) {
    need(!owned_ && !dut_.cmd_valid && !dut_.busy && !dut_.parked,
         "advisory set lookup was sampled during ownership");
    dut_.cmd_addr = addr;
    eval();
    need(dut_.cmd_ways_live == mask, "advisory stock replacement candidate mask used an incorrect logical set");
}

void Bench::verify_meta(uint64_t tag, unsigned partition, unsigned valid, unsigned dirty) {
    need(meta().same_fields(Meta{tag, partition, valid, dirty, 0}),
         "actual paired line-way tag/owner or independent valid/dirty masks wrong");
}
void Bench::wait_for_write(const Write& want) {
    for (unsigned n = 0; !wb_valid() && n < kTimeout; ++n)
        tick();
    need(wb_valid() && !dut_.rsp_valid, "no actual bank-derived victim WRITE offer or premature install result");
    check_write(want);
}

void Bench::wb_offer(const Write& want) {
    need(!wb_expected_ && !wb_owed_ && !dut_.wb_req_ready, "bench armed two write owners");
    wb_expected_ = want;
    wait_for_write(want);
    const auto original = write_bits();
    for (unsigned n = 0; n < kHold; ++n) {
        need(wb_valid() && !dut_.wb_req_ready && !dut_.write_receipt_ready && write_bits() == original
             && !dut_.rsp_valid && !dut_.cmd_ready,
             "stalled actual victim offer lost exact original identity or granted early credit");
        tick();
    }
}

void Bench::accept_write(const Write& want) {
    need(wb_expected_.has_value() && !wb_owed_ && wb_valid(), "bench has no real victim offer to accept");
    check_write(want);
    dut_.wb_req_ready = 1;
    tick();
    dut_.wb_req_ready = 0;
    eval();
    need(wb_owed_.has_value() && !wb_expected_ && !wb_valid(),
         "actual victim WRITE did not become one prior-owned receipt after acceptance");
}

void Bench::wait_receipt(unsigned n) {
    need(wb_owed_.has_value() && !dut_.write_receipt_valid, "bench tried to delay an unowned completion");
    for (unsigned i = 0; i < n; ++i) {
        need(!wb_valid() && !dut_.rsp_valid && !dut_.cmd_ready && !dut_.commit_fire,
             "posted request acceptance spent unreturned typed victim write debt");
        ++count_.wait_receipt;
        tick();
    }
}

void Bench::receipt(const Write& want, unsigned status) {
    dut_.write_receipt_id = want.id;
    dut_.write_receipt_addr = want.addr;
    dut_.write_receipt_partition = want.partition;
    dut_.write_receipt_strobe = FullStrobe;
    dut_.write_receipt_status = status;
    dut_.write_receipt_valid = 1;
    eval();
}

void Bench::settle(unsigned status) {
    need(wb_owed_.has_value() && !dut_.write_receipt_valid, "bench tried to settle absent real debt");
    const auto old = *wb_owed_;
    if (status != Committed)
        permit_park_ = true;
    receipt(old, status);
    need(dut_.write_receipt_ready && !dut_.commit_fire && !wb_valid() && !dut_.rsp_valid,
         "matching typed receipt was not separately accepted from posts, replacement, and public result");
    tick();
    dut_.write_receipt_valid = 0;
    eval();
    need(!wb_owed_ && !dut_.protocol_fault,
         "canonical independent matching receipt failed to settle without protocol poison");
}

void Bench::refuse(unsigned status, bool early) {
    need(!dut_.write_receipt_valid && !dut_.rsp_valid
         && (early ? wb_expected_.has_value() && !wb_owed_ : wb_owed_.has_value() && !wb_expected_),
         "bench reused an unresolved typed receipt or lacked the true candidate old debt");
    Write wrong = early ? *wb_expected_ : *wb_owed_;
    if (!early)
        wrong.addr ^= 64;
    permit_protocol_ = true;
    permit_park_ = true;
    receipt(wrong, status);
    const auto posted_before = count_.wb_accept;
    for (unsigned i = 0; i < kHold; ++i) {
        need(!dut_.write_receipt_ready && !dut_.commit_fire && !dut_.rsp_valid
             && dut_.write_receipt_valid && dut_.write_receipt_addr == wrong.addr
             && dut_.victim_paid_mask == 0,
             "wrong-sector or too-early exact receipt was consumed, changed, or minted replacement");
        ++count_.refused;
        tick();
    }
    need(dut_.parked && dut_.protocol_fault && count_.wb_accept == posted_before,
         "unowned typed head did not independently fail-stop without new write credit");
    if (early) {
        // Keep the exact packet VALID across the genuine old WRITE acceptance;
        // the identical head must never be reinterpreted as a newer receipt.
        accept_write(wrong);
        for (unsigned i = 0; i < kHold; ++i) {
            need(dut_.write_receipt_valid && !dut_.write_receipt_ready && !wb_valid()
                 && !dut_.rsp_valid && !dut_.cmd_ready && dut_.victim_paid_mask == 0,
                 "already refused exact head was later reinterpreted as payment");
            ++count_.refused;
            tick();
        }
    }
}

void Bench::verify_backing(const Data& l, const Data& u) {
    need(backing_.at(A) == l && backing_.at(U) == u,
         "typed model spent an unaccepted/failed victim or rolled back an earlier accepted success");
}

void Bench::freeze_old() {
    need(!owned_ && !wb_valid() && !wb_owed_, "bench froze rows while prior commands were still active");
    frozen_old_ = meta();
    permit_commit_ = false;
    paid_ = 0;
    track_paid_ = true;
}

void Bench::wait_parked(const Command& c) {
    need(dut_.parked && !dut_.cmd_valid && !dut_.rsp_valid,
         "bench requested held successor study before park");
    dut_.cmd_addr = c.addr;
    dut_.cmd_id = c.id;
    dut_.cmd_op = c.op;
    dut_.cmd_partition = c.partition;
    dut_.cmd_repl_way = c.candidate;
    for (unsigned i = 0; i < c.data.size(); ++i)
        dut_.cmd_data[i] = c.data[i];
    dut_.cmd_valid = 1;
    for (unsigned i = 0; i < kHold; ++i) {
        eval();
        need(dut_.parked && !dut_.cmd_ready && !dut_.rsp_valid && !dut_.commit_fire,
             "parked victim admitted a fresh command or performed an unauthorized replacement");
        tick();
    }
}

void Bench::finish(const char* label, bool parked, bool protocol) {
    need(bool(dut_.parked) == parked && bool(dut_.protocol_fault) == protocol,
         "terminal park was not distinguished from protocol fault");
    need(!wb_valid() && !dut_.rsp_valid && !arriving_bank_ack_ && bank_plan_.empty() && !offered_,
         "directed final witness left unexplained upstream/bank traffic");
    need(bool(owned_) == protocol && bool(wb_owed_) == protocol,
         "wrong head magically freed old debt or clean proof ended with live debt");
    need(count_.commands == count_.results + unsigned(protocol) && count_.bank_ack == count_.bank_read + count_.bank_write
         && count_.commits == count_.bank_write
         && count_.wb_accept == count_.receipt_clean + count_.receipt_fail + unsigned(protocol)
         && count_.wb_accept == count_.wb_lower + count_.wb_upper,
         "accepted command, real stock bank, posted write, and typed receipt ledgers diverged");
    std::cout << "PASS l2_sector_residency_" << label
              << " checks=" << count_.checks << " cycles=" << count_.cycles
              << " commands=" << count_.commands << " results=" << count_.results
              << " bank_read=" << count_.bank_read << " bank_write=" << count_.bank_write
              << " bank_ack=" << count_.bank_ack << " commits=" << count_.commits
              << " wb_lower=" << count_.wb_lower << " wb_upper=" << count_.wb_upper
              << " wb_accept=" << count_.wb_accept << " receipt_clean=" << count_.receipt_clean
              << " receipt_fail=" << count_.receipt_fail << " refused=" << count_.refused
              << " wb_hold=" << count_.wb_hold << " wait_receipt=" << count_.wait_receipt
              << " rsp_hold=" << count_.rsp_hold << "\n";
    dut_.final();
}
Meta entry(uint64_t addr, unsigned partition, unsigned valid, unsigned dirty) {
    const uint64_t tag = addr >> 9;
    unsigned parity = 0;
    uint64_t fields = (tag << 7) | (partition << 4) | (valid << 2) | dirty;
    for (unsigned bit = 0; fields; fields >>= 1, ++bit)
        parity ^= unsigned(fields & 1u) << (bit & 1u);
    return Meta{tag, partition, valid, dirty, parity};
}

void install(Bench& b, unsigned id, uint64_t addr, unsigned part, unsigned elect,
             unsigned actual, Watch watch, const Data& data, std::optional<Meta> after = {}) {
    b.expect(bank_op(true, addr, actual, watch, data, after));
    b.send(Command{InstallClean, id, addr, part, elect, data});
    b.result(Installed, actual);
}

void write_hit(Bench& b, unsigned id, uint64_t addr, unsigned part, unsigned actual,
               Watch watch, const Data& data, const Meta& after) {
    b.expect(bank_op(true, addr, actual, watch, data, after));
    b.send(Command{WriteHit, id, addr, part, 3, data});
    b.result(DirtyWritten, actual, true);
}

void read_hit(Bench& b, unsigned id, uint64_t addr, unsigned part, unsigned actual,
              Watch watch, const Data& data, bool dirty, bool hold = false) {
    b.expect(bank_op(false, addr, actual, watch, data));
    b.send(Command{Read, id, addr, part, 3});
    if (hold)
        b.hold_result(kHold);
    b.result(ReadHit, actual, dirty, data);
}

void read_miss(Bench& b, unsigned id, uint64_t addr, unsigned part, Status status, unsigned way) {
    b.send(Command{Read, id, addr, part, 1});
    b.result(status, way);
}

void seed_dirty(Bench& b, bool both) {
    b.phase("shared_line_placement_and_dirty_rows");
    install(b, 0x69, A, kOldPart, kOldWay, kOldWay, ALo, lower, entry(A, kOldPart, 1, 0));
    install(b, 0x92, U, kOldPart, 3, kOldWay, AHi, upper, entry(A, kOldPart, 3, 0));
    write_hit(b, 0x85, U, kOldPart, kOldWay, AHi, upper_dirty, entry(A, kOldPart, 3, 2));
    if (both)
        write_hit(b, 0x79, A, kOldPart, kOldWay, ALo, lower_dirty, entry(A, kOldPart, 3, 3));
    b.verify_meta(A >> 9, kOldPart, 3, both ? 3 : 2);
    b.verify_live(1);
}

void residency(Bench& b) {
    b.phase("line_miss_then_real_upper_sibling_miss");
    read_miss(b, 0x39, A, kOldPart, LineMiss, 0);
    install(b, 0x68, A, kOldPart, kOldWay, kOldWay, ALo, lower, entry(A, kOldPart, 1, 0));
    read_miss(b, 0x6a, U, kOldPart, SectorMiss, kOldWay);
    b.send(Command{WriteHit, 0x6b, U, kOldPart, 3, upper_dirty});
    b.result(SectorMiss, kOldWay);
    b.send(Command{InstallClean, 0x6c, U, kNewPart, 1, upper});
    b.hold_result(kHold);
    b.result(PartitionRejected, 0);
    b.verify_meta(A >> 9, kOldPart, 1, 0);
    b.verify_live(1);
    b.query_ways(U, 1u << kOldWay);

    b.phase("independent_siblings_and_dirty_upper_only");
    install(b, 0x6d, U, kOldPart, 3, kOldWay, AHi, upper, entry(A, kOldPart, 3, 0));
    read_hit(b, 0x6e, A, kOldPart, kOldWay, ALo, lower, false, true);
    read_hit(b, 0x6f, U, kOldPart, kOldWay, AHi, upper, false);
    write_hit(b, 0x70, U, kOldPart, kOldWay, AHi, upper_dirty, entry(A, kOldPart, 3, 2));
    b.send(Command{InstallClean, 0x71, U, kOldPart, 1, new_data});
    b.result(AlreadyPresent, kOldWay);
    b.verify_meta(A >> 9, kOldPart, 3, 2);

    b.phase("same_bank_different_set_and_same_numeric_row_other_bank");
    install(b, 0x72, Y, 3, kOldWay, kOldWay, SameBank, y_data);
    read_miss(b, 0x73, Y - 64, 3, SectorMiss, kOldWay);
    install(b, 0x74, Z, 4, kOldWay, kOldWay, OtherBank, z_data);
    install(b, 0x75, X, 5, 1, 1, AlternateWay, x_data);
    b.verify_live(0xf);
    b.query_ways(A, (1u << kOldWay) | (1u << 1));
    b.query_ways(Y, 1u << kOldWay);
    b.query_ways(Z, 1u << kOldWay);
    read_hit(b, 0x76, U, kOldPart, kOldWay, AHi, upper_dirty, true);
    read_hit(b, 0x77, X, 5, 1, AlternateWay, x_data, false);
    read_hit(b, 0x78, A, kOldPart, kOldWay, ALo, lower, false);
    read_hit(b, 0x79, Y, 3, kOldWay, SameBank, y_data, false);
    read_hit(b, 0x7a, Z, 4, kOldWay, OtherBank, z_data, false);

    b.phase("upper_only_dirty_victim_replaces_with_new_lower");
    const Write high{0xea, U, kOldPart, upper_dirty};
    b.freeze_old();
    b.expect(bank_op(false, U, kOldWay, AHi, upper_dirty));
    b.send(Command{InstallClean, high.id, Next, kNewPart, kOldWay, new_data});
    b.wb_offer(high);
    b.accept_write(high);
    b.wait_receipt(kHold);
    b.verify_backing(backing_old_l, backing_old_u);
    b.settle(Committed);
    b.verify_backing(backing_old_l, upper_dirty);
    b.authorize_replacement();
    b.expect(bank_op(true, Next, kOldWay, ALo, new_data, entry(Next, kNewPart, 1, 0)));
    b.hold_result(kHold);
    b.result(Installed, kOldWay);
    b.verify_live(0xf);
    read_hit(b, 0xeb, Next, kNewPart, kOldWay, ALo, new_data, false);
    read_miss(b, 0xec, Next + 64, kNewPart, SectorMiss, kOldWay);
    read_miss(b, 0xed, U, kOldPart, LineMiss, 0);
    b.need(b.counts().wb_lower == 0 && b.counts().wb_upper == 1
           && b.counts().receipt_clean == 1 && b.counts().receipt_fail == 0,
           "upper-only dirty replacement emitted more than one original upper WRITE");
    b.finish("native");
}

void both_dirty(Bench& b, bool fail_second) {
    seed_dirty(b, true);
    b.phase("both_dirty_lower_first_retained_owed");
    const Write lo{0xb7, A, kOldPart, lower_dirty}, hi{0xb7, U, kOldPart, upper_dirty};
    b.freeze_old();
    b.expect(bank_op(false, A, kOldWay, ALo, lower_dirty));
    b.expect(bank_op(false, U, kOldWay, AHi, upper_dirty));
    b.send(Command{InstallClean, lo.id, Next + 64, kNewPart, kOldWay, new_data});
    b.wb_offer(lo);
    b.accept_write(lo);
    b.wait_receipt(kHold);
    b.verify_backing(backing_old_l, backing_old_u);
    b.settle(Committed);
    b.verify_backing(lower_dirty, backing_old_u);
    b.verify_meta(A >> 9, kOldPart, 3, 3);

    b.phase("both_dirty_independent_upper_debt_pins_both_old_rows");
    b.wb_offer(hi);
    b.accept_write(hi);
    b.wait_receipt(kHold);
    b.verify_meta(A >> 9, kOldPart, 3, 3);
    b.verify_backing(lower_dirty, backing_old_u);
    b.settle(fail_second ? BackingError : Committed);
    b.need(b.counts().wb_lower == 1 && b.counts().wb_upper == 1,
           "two-sector replacement did not emit exactly one write per old bit6");
    if (fail_second) {
        b.phase("second_typed_media_error_preserves_both_without_rollback");
        b.verify_backing(lower_dirty, backing_old_u);
        b.verify_meta(A >> 9, kOldPart, 3, 3);
        b.hold_result(kHold);
        b.result(WritebackFailed, kOldWay);
        b.wait_parked(Command{Read, 0xfb, U, kOldPart, 1});
        b.verify_meta(A >> 9, kOldPart, 3, 3);
        b.verify_live(1);
        b.verify_backing(lower_dirty, backing_old_u);
        b.need(b.counts().bank_write == 4 && b.counts().bank_read == 2
               && b.counts().receipt_clean == 1 && b.counts().receipt_fail == 1,
               "failed second receipt mutated cache, allowed new allocation, or rolled back modeled first success");
        b.finish("second_write_failure", true);
    } else {
        b.phase("last_accepted_receipt_permits_later_real_replacement_only");
        b.verify_backing(lower_dirty, upper_dirty);
        b.authorize_replacement();
        b.expect(bank_op(true, Next + 64, kOldWay, AHi, new_data, entry(Next, kNewPart, 2, 0)));
        b.hold_next(Command{Read, 0xc9, Next, kNewPart, 1});
        b.result(Installed, kOldWay);
        b.verify_live(1);
        b.accept_offered();
        b.result(SectorMiss, kOldWay);
        read_hit(b, 0xca, Next + 64, kNewPart, kOldWay, AHi, new_data, false);
        read_miss(b, 0xcb, A, kOldPart, LineMiss, 0);
        b.need(b.counts().bank_write == 5 && b.counts().bank_read == 3
               && b.counts().receipt_clean == 2 && b.counts().receipt_fail == 0,
               "successful two-debt path did not perform exactly one later real bank replacement");
        b.finish("both_dirty");
    }
}

void refuse_receipt(Bench& b, bool early) {
    seed_dirty(b, true);
    b.phase(early ? "early_exact_receipt_is_never_reinterpreted"
                  : "wrong_sector_cannot_spend_original_lower_debt");
    const Write lo{0x87, A, kOldPart, lower_dirty};
    b.freeze_old();
    b.expect(bank_op(false, A, kOldWay, ALo, lower_dirty));
    b.send(Command{InstallClean, lo.id, Next + 64, kNewPart, kOldWay, new_data});
    b.wb_offer(lo);
    if (!early) {
        b.accept_write(lo);
        b.wait_receipt(kHold);
    }
    b.refuse(Committed, early);
    b.verify_meta(A >> 9, kOldPart, 3, 3);
    b.verify_backing(backing_old_l, backing_old_u);
    b.wait_parked(Command{Read, 0x89, A, kOldPart, 1});
    b.need(b.counts().receipt_clean == 0 && b.counts().receipt_fail == 0
           && b.counts().wb_lower == 1 && b.counts().wb_upper == 0
           && b.counts().bank_write == 4 && b.counts().bank_read == 1,
           "refusing an impossible head introduced hidden media or new physical SRAM activity");
    b.finish(early ? "early_receipt" : "wrong_sector_receipt", true, true);
}

} // namespace

int main(int argc, char** argv) {
    const std::string mode = argc == 2 ? argv[1] : "";
    if ((argc != 1 && argc != 2)
        || (argc == 2 && mode != "--both-dirty" && mode != "--second-write-failure"
            && mode != "--early-receipt" && mode != "--wrong-sector-receipt")) {
        std::cerr << "usage: " << argv[0]
                  << " [--both-dirty|--second-write-failure|--early-receipt|--wrong-sector-receipt]\n";
        return EXIT_FAILURE;
    }
    try {
        VerilatedContext ctx;
        ctx.commandArgs(argc, argv);
        ctx.assertOn(true);
        Bench b(ctx);
        if (argc == 1)
            residency(b);
        else if (mode == "--both-dirty" || mode == "--second-write-failure")
            both_dirty(b, mode == "--second-write-failure");
        else
            refuse_receipt(b, mode == "--early-receipt");
    } catch (const std::exception& ex) {
        std::cerr << "FAIL l2_sector_residency " << ex.what() << "\n";
        return EXIT_FAILURE;
    }
    return EXIT_SUCCESS;
}
