// SPDX-License-Identifier: Apache-2.0
//
// Isolated fixed-profile resident drain. The DUT owns the real SRAM and ECC;
// only the typed downstream writer is a model. Its bytes change exclusively
// on a genuinely accepted successful write receipt, not on an offered write.

#include "Vtb_l2_sector_residency_drain_top.h"
#include "p2_golden_ref.h"
#include "verilated.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {
using Top = Vtb_l2_sector_residency_drain_top;
using Data = std::array<uint32_t, 16>;
using Code = std::array<uint32_t, 18>;
using RawWrite = std::array<uint32_t, 20>;

constexpr uint64_t A = 0x2000, Upper = A + 64, FullStrobe = UINT64_MAX;
constexpr unsigned Part = 1, Way = 2, Hold = 8, Timeout = 96;
constexpr unsigned DrainId = 0xe6;
enum Op : unsigned { Read = 0, Install = 1, WriteHit = 2, Drain = 3 };
enum Status : unsigned {
    ReadHit = 0, LineMiss = 1, SectorMiss = 2, Installed = 3, DirtyWritten = 4,
    BadCmd = 5, ReadCleaned = 14, DrainFailed = 15
};
enum class Mode { Clean, Media, WrongSector };

Data pattern(unsigned salt) {
    Data bytes{};
    for (unsigned i = 0; i < 64; ++i)
        bytes[i / 4] |= uint32_t(uint8_t((0x23 + 37 * i + 11 * (i / 8)) ^ salt))
            << (8 * (i % 4));
    return bytes;
}

const Data clean_l = pattern(0x15), clean_u = pattern(0xa9);
const Data dirty_l = pattern(0xc7), dirty_u = pattern(0x82);
const Data media_l = pattern(0x36), media_u = pattern(0x58);

template <std::size_t N, typename V>
std::array<uint32_t, N> wide(const V& v) {
    std::array<uint32_t, N> a{};
    for (std::size_t i = 0; i < N; ++i)
        a[i] = v[i];
    return a;
}

Code codeword(const Data& data) {
    Code code{};
    for (unsigned w = 0; w < 8; ++w) {
        const uint64_t word = uint64_t(data[2 * w]) | (uint64_t(data[2 * w + 1]) << 32);
        p2_ref::wide_set_bits(code.data(), code.size(), 72 * w, 64, word);
        p2_ref::wide_set_bits(code.data(), code.size(), 72 * w + 64, 8, p2_ref::hsiao_parity(word));
    }
    return code;
}

struct Meta {
    uint64_t tag;
    unsigned part, valid, dirty, parity;
    bool operator==(const Meta& b) const {
        return tag == b.tag && part == b.part && valid == b.valid && dirty == b.dirty
            && parity == b.parity;
    }
};

Meta entry(unsigned valid, unsigned dirty) {
    constexpr uint64_t tag = A >> 9;
    uint64_t packed = (tag << 7) | (Part << 4) | (valid << 2) | dirty;
    unsigned parity = 0;
    for (unsigned i = 0; packed; ++i, packed >>= 1)
        parity ^= unsigned(packed & 1) << (i % 2);
    return {tag, Part, valid, dirty, parity};
}

struct Cmd {
    unsigned op, id;
    uint64_t addr;
    unsigned candidate;
    Data operand{};
};

struct Result {
    unsigned status, way;
    bool dirty;
    Data data{};
};

struct BankOp {
    bool write;
    unsigned sector;
    Code code;
    std::optional<Meta> next;
};

BankOp bank_write(unsigned sector, const Data& data, unsigned valid, unsigned dirty) {
    return {true, sector, codeword(data), entry(valid, dirty)};
}

BankOp bank_read(unsigned sector, const Data& data) {
    return {false, sector, codeword(data), std::nullopt};
}

struct Counts {
    unsigned checks = 0, cycles = 0, cmds = 0, rsp = 0;
    unsigned rd = 0, wr = 0, ack = 0, commit = 0;
    unsigned posted = 0, good = 0, media = 0, cleanup = 0;
    unsigned offer_hold = 0, owed_hold = 0, rsp_hold = 0, wrong_hold = 0, closed_hold = 0;
};

class Bench {
public:
    Bench();
    void phase(const char* label) { phase_ = label; }
    void command(Cmd cmd, std::optional<Result> result, std::optional<BankOp> bank = {},
                 bool drain = false);
    void take(unsigned hold = 0);
    void hold_owned_write();
    void settle(Mode mode);
    void finish(Mode mode);

private:
    void eval() { dut_.clk = 0; dut_.eval(); }
    void tick();
    void sample();
    void observe_storage();
    void observe_bank();
    void observe_write();
    void observe_receipt();
    void observe_result();
    void drive(Cmd cmd);
    bool wb_valid() const { return (dut_.wb_req_out[19] >> 29) & 1u; }
    void need(bool pass, const char* reason) {
        ++n_.checks;
        if (!pass)
            throw std::runtime_error("cycle " + std::to_string(n_.cycles) + " phase=" + phase_
                + ": " + reason);
    }

    template <typename Predicate>
    void wait(Predicate p, const char* reason) {
        for (unsigned i = 0; i < Timeout; ++i) {
            eval();
            if (p())
                return;
            tick();
        }
        need(false, reason);
    }

    Top dut_;
    Counts n_;
    std::string phase_ = "reset";
    std::optional<Cmd> staged_, owned_;
    std::optional<Result> result_;
    std::optional<BankOp> bank_plan_, bank_ack_;
    std::optional<unsigned> read_ack_cycle_;
    std::optional<RawWrite> held_write_;
    std::optional<Data> issued_write_;
    std::array<Code, 5> rows_{};
    std::array<Data, 2> backing_{media_l, media_u};
    Meta meta_{};
    unsigned paid_ = 0;
    bool expect_drain_ = false, pinned_ = false, write_offered_ = false;
    bool model_matches_ = false, parked_ = false, protocol_ = false;
};

Bench::Bench() {
    dut_.reset = 1;
    dut_.cmd_valid = 0;
    dut_.rsp_ready = 0;
    dut_.wb_req_ready = 0;
    dut_.write_receipt_valid = 0;
    dut_.write_receipt_id = 0;
    dut_.write_receipt_addr = 0;
    dut_.write_receipt_partition = 0;
    dut_.write_receipt_strobe = 0;
    dut_.write_receipt_status = 0;
    drive({Read, 0, A, 0});
    for (unsigned i = 0; i < 3; ++i)
        tick();
    dut_.reset = 0;
    tick();
    need(dut_.cmd_ready && !dut_.busy, "fixed real storage not empty after shared reset");
}

void Bench::drive(Cmd cmd) {
    dut_.cmd_op = cmd.op;
    dut_.cmd_id = cmd.id;
    dut_.cmd_addr = cmd.addr;
    dut_.cmd_partition = Part;
    dut_.cmd_repl_way = cmd.candidate;
    for (std::size_t i = 0; i < cmd.operand.size(); ++i)
        dut_.cmd_data[i] = cmd.operand[i];
}

void Bench::tick() {
    eval();
    if (!dut_.reset)
        sample();
    dut_.clk = 1;
    dut_.eval();
    eval();
    ++n_.cycles;
}

void Bench::observe_storage() {
    const Meta actual{dut_.meta_a_tag, dut_.meta_a_partition, dut_.meta_a_valid,
                      dut_.meta_a_dirty, dut_.meta_a_parity};
    need(actual == meta_ && dut_.meta_site_live == unsigned(meta_.valid != 0),
         "actual tag, partition, valid/dirty masks or parity changed without the earned edge");
    for (std::size_t i = 0; i < rows_.size(); ++i)
        need(wide<18>(dut_.raw_codeword[i]) == rows_[i],
             "actual 576-bit SRAM row changed outside a qualified real bank write");
    need(dut_.configuration_ok && bool(dut_.parked) == parked_
         && bool(dut_.protocol_fault) == protocol_,
         "qualified matching media failure and wrong typed response were conflated");
    need(bool(dut_.resident_drain_pinned) == pinned_ && dut_.victim_paid_mask == paid_,
         "actual resident row pin or original typed payment mask has false authority");
    need(bool(dut_.busy) == bool(owned_),
         "actual storage live state diverged from accepted command/terminal ledger");
}

void Bench::observe_result() {
    if (!dut_.rsp_valid)
        return;
    need(owned_ && result_ && !bank_plan_ && !bank_ack_ && !write_offered_ && !issued_write_,
         "lookup exposed a terminal before its actual bank or typed write debt paid");
    const auto& e = *result_;
    const auto& c = *owned_;
    need(dut_.rsp_status == e.status && dut_.rsp_id == c.id && dut_.rsp_addr == c.addr
         && dut_.rsp_partition == Part && dut_.rsp_way == e.way && bool(dut_.rsp_dirty) == e.dirty
         && !dut_.rsp_ecc_ce && !dut_.rsp_ecc_ue && wide<16>(dut_.rsp_data) == e.data,
         "held public terminal changed exact status, identity, way, real data or ECC");
    if (dut_.rsp_ready) {
        ++n_.rsp;
        result_.reset();
        owned_.reset();
    }
}

void Bench::observe_bank() {
    need(dut_.bank_rsp_valid == unsigned(bank_ack_.has_value()),
         "expected exactly one registered bank-0 ACK per real enable");
    if (bank_ack_) {
        const auto op = *bank_ack_;
        const unsigned row = 2 * Way + op.sector;
        need(bool(dut_.bank_rsp_was_write & 1) == op.write && !(dut_.bank_rsp_was_scrub & 1)
             && dut_.bank_rsp_set[0] == 0 && dut_.bank_rsp_way[0] == row,
             "genuine stock bank ACK changed its read/write, set or physical sector way");
        if (!op.write) {
            need(wide<18>(dut_.bank_rsp_rdata_cw[0]) == op.code,
                 "actual SRAM response did not carry the chosen 576-bit sector codeword");
            read_ack_cycle_ = n_.cycles;
        }
        ++n_.ack;
        bank_ack_.reset();
    }

    if (!dut_.bank_req_valid) {
        need(!dut_.commit_fire, "data commit fired without an actual bank write");
        return;
    }
    need(owned_ && bank_plan_, "unexpected real bank enable, reread, scrub or install");
    const auto op = *bank_plan_;
    const unsigned row = 2 * Way + op.sector;
    need(owned_->addr == A + 64 * op.sector && dut_.bank_req_valid == 1
         && !(dut_.bank_req_is_scrub & 1) && bool(dut_.bank_req_write & 1) == op.write
         && dut_.bank_req_set[0] == 0 && dut_.bank_req_way[0] == row && dut_.bank_req_row[0] == row,
         "actual bank enable aliased a sibling, way, row or scrub path");
    need(bool(dut_.commit_fire) == op.write, "old bank commit differs from real write enable");
    if (op.write) {
        need(op.next && !pinned_ && dut_.bank_req_word_en[0] == 0xff
             && wide<18>(dut_.bank_req_wdata_cw[0]) == op.code,
             "authentic old install/dirty bank write changed parity, codeword or full word mask");
        rows_[op.sector] = op.code;
        meta_ = *op.next;
        ++n_.wr;
        ++n_.commit;
    } else {
        need(!dut_.bank_req_word_en[0] && wide<18>(dut_.bank_req_wdata_cw[0]) == Code{},
             "authentic selected bank lookup was not a plain read");
        ++n_.rd;
    }
    bank_ack_ = op;
    bank_plan_.reset();
}

void Bench::observe_write() {
    if (!wb_valid()) {
        need(!held_write_, "held original packed WRITE was retracted");
        return;
    }
    need(write_offered_ && pinned_ && owned_ && !issued_write_ && read_ack_cycle_
         && *read_ack_cycle_ < n_.cycles && !bank_plan_ && !bank_ack_ && !dut_.rsp_valid,
         "physical-sourced WRITE was duplicated, unowned or offered without earlier SRAM ACK");
    const auto raw = wide<20>(dut_.wb_req_out);
    auto bits = [&raw](unsigned offset, unsigned width) {
        return p2_ref::wide_get_bits(raw.data(), raw.size(), offset, width);
    };
    Data payload{};
    for (unsigned w = 0; w < payload.size(); ++w)
        payload[w] = uint32_t(bits(68 + 32 * w, 32));
    need(bits(637, 1) && bits(636, 1) && bits(628, 8) == owned_->id
         && bits(580, 48) == A && bits(1, 3) == Part && bits(4, 64) == FullStrobe
         && !bits(0, 1) && payload == dirty_l,
         "resident WRITE did not capture exact ID/lower address/partition/full strobe and dirty SRAM bytes");
    need(!held_write_ || raw == *held_write_, "full packed WRITE changed while held");
    if (dut_.wb_req_ready) {
        issued_write_ = payload;
        held_write_.reset();
        write_offered_ = false;
        ++n_.posted;
    } else {
        held_write_ = raw;
        ++n_.offer_hold;
    }
}

void Bench::observe_receipt() {
    const bool should_pay = dut_.write_receipt_valid && model_matches_;
    const bool should_clean = should_pay && !dut_.write_receipt_status;
    need(bool(dut_.write_receipt_ready) == should_pay,
         "otherwise-identical wrong-sector receipt was accepted or true owned receipt refused");
    need(bool(dut_.resident_cleanup_fire) == should_clean,
         "resident cleanup happened without exact successful original receipt");
    if (!dut_.write_receipt_valid)
        return;
    need(owned_ && issued_write_ && pinned_ && !wb_valid() && !dut_.rsp_valid
         && !dut_.commit_fire && !dut_.bank_req_valid,
         "modeled typed result substituted or overtook the original still-owned WRITE");
    if (should_pay) {
        need(dut_.write_receipt_id == owned_->id && dut_.write_receipt_addr == A
             && dut_.write_receipt_partition == Part && dut_.write_receipt_strobe == FullStrobe,
             "real accepted typed receipt was not the original captured full WRITE tuple");
        if (should_clean) {
            backing_[0] = *issued_write_;
            meta_ = entry(3, 2);
            paid_ = 1;
            pinned_ = false;
            ++n_.cleanup;
            ++n_.good;
        } else {
            need(dut_.write_receipt_status == 2, "modeled result is not a genuine WRITE media failure");
            parked_ = true;
            ++n_.media;
        }
        issued_write_.reset();
    } else {
        need(dut_.write_receipt_id == owned_->id && dut_.write_receipt_addr == Upper
             && dut_.write_receipt_partition == Part && dut_.write_receipt_strobe == FullStrobe
             && !dut_.write_receipt_status,
             "foreign head is not the retained, otherwise exact wrong-sector status0 receipt");
        parked_ = protocol_ = true;
        ++n_.wrong_hold;
    }
}

void Bench::sample() {
    observe_storage();
    observe_result();
    observe_bank();
    observe_write();
    observe_receipt();
    if (dut_.cmd_valid && dut_.cmd_ready) {
        need(staged_ && !owned_ && !dut_.rsp_valid && !dut_.bank_req_valid && !wb_valid()
             && !dut_.write_receipt_valid && !parked_,
             "an unrelated fresh command paid inside old debt, response or park");
        owned_ = staged_;
        staged_.reset();
        pinned_ = expect_drain_;
        paid_ = 0;
        read_ack_cycle_.reset();
        ++n_.cmds;
    }
}

void Bench::command(Cmd cmd, std::optional<Result> result, std::optional<BankOp> bank, bool drain) {
    eval();
    need(!owned_ && !staged_ && !dut_.cmd_valid && !dut_.rsp_valid && !dut_.wb_req_ready
         && !dut_.write_receipt_valid && !issued_write_ && !parked_,
         "bench started a new phase before the authentic previous owner retired");
    staged_ = cmd;
    result_ = result;
    bank_plan_ = bank;
    expect_drain_ = drain;
    write_offered_ = drain;
    drive(cmd);
    dut_.cmd_valid = 1;
    wait([this] { return dut_.cmd_ready; }, "actual open command was never ready");
    if (drain)
        need(dut_.cmd_ways_live == (1u << Way) && cmd.candidate != Way,
             "bench did not present a resident lookup distinct from the replacement hint");
    tick();
    dut_.cmd_valid = 0;
    eval();
    need(owned_ && !staged_, "opening valid was not actually accepted");
}

void Bench::take(unsigned hold) {
    wait([this] { return dut_.rsp_valid; }, "expected real held terminal never appeared");
    for (unsigned i = 0; i < hold; ++i) {
        need(dut_.rsp_valid && !dut_.rsp_ready && !dut_.cmd_ready,
             "held public result was withdrawn or allowed an overlapping command");
        ++n_.rsp_hold;
        tick();
    }
    need(dut_.rsp_valid && !dut_.cmd_ready, "public result changed before true acceptance");
    dut_.rsp_ready = 1;
    tick();
    dut_.rsp_ready = 0;
    eval();
    need(!owned_ && !dut_.rsp_valid, "accepted public result did not retire exactly once");
}

void Bench::hold_owned_write() {
    wait([this] { return wb_valid(); }, "dirty resident lookup never offered its real typed WRITE");
    for (unsigned i = 0; i < Hold; ++i) {
        need(wb_valid() && !dut_.wb_req_ready && !dut_.write_receipt_ready && !dut_.rsp_valid,
             "old WRITE offer was retracted, paid itself or exposed early data");
        tick();
    }
    need(n_.offer_hold == Hold && wb_valid(), "original typed WRITE was not actually held");
    dut_.wb_req_ready = 1;
    tick();
    dut_.wb_req_ready = 0;
    eval();
    need(issued_write_ && !wb_valid() && n_.posted == 1, "actual write did not admit exactly once");
    for (unsigned i = 0; i < Hold; ++i) {
        need(!wb_valid() && !dut_.write_receipt_ready && !dut_.rsp_valid && !dut_.cmd_ready
             && backing_[0] == media_l && backing_[1] == media_u,
             "held original debt produced data, duplicate WRITE or changed modeled bytes");
        ++n_.owed_hold;
        tick();
    }
}

void Bench::settle(Mode mode) {
    const bool wrong = mode == Mode::WrongSector;
    need(owned_ && issued_write_ && !dut_.write_receipt_valid && !dut_.rsp_valid,
         "bench cannot respond without a genuine old WRITE debt");
    model_matches_ = !wrong;
    dut_.write_receipt_id = DrainId;
    dut_.write_receipt_addr = wrong ? Upper : A;
    dut_.write_receipt_partition = Part;
    dut_.write_receipt_strobe = FullStrobe;
    dut_.write_receipt_status = mode == Mode::Media ? 2 : 0;
    dut_.write_receipt_valid = 1;
    tick();
    if (wrong) {
        for (unsigned i = 1; i < Hold; ++i) {
            need(dut_.parked && dut_.protocol_fault && !dut_.write_receipt_ready && !dut_.rsp_valid,
                 "wrong-sector head did not leave the authentic original owed and permanently refused");
            tick();
        }
        return; // Held wrong VALID is intentionally not withdrawn or replaced.
    }
    dut_.write_receipt_valid = 0;
    model_matches_ = false;
    eval();
    need(dut_.rsp_valid && !issued_write_ && !dut_.bank_req_valid,
         "matched terminal did not publish after the paid edge without an extra SRAM write");
    take(Hold);
}

void Bench::finish(Mode mode) {
    const bool wrong = mode == Mode::WrongSector;
    const bool clean = mode == Mode::Clean;
    phase("post_receipt_storage");
    if (!clean) {
        drive({Read, 0xf3, Upper, Way});
        dut_.cmd_valid = 1;
        for (unsigned i = 0; i < Hold; ++i) {
            eval();
            need(dut_.parked && !dut_.cmd_ready && !dut_.rsp_valid && !wb_valid(),
                 "parked original admitted a fresh command or forged recovery");
            ++n_.closed_hold;
            tick();
        }
    } else {
        for (unsigned i = 0; i < 3; ++i)
            tick();
    }
    eval();
    observe_storage();
    need(!dut_.rsp_valid && !wb_valid() && !bank_plan_ && !bank_ack_ && !staged_ && !held_write_
         && bool(owned_) == wrong && bool(issued_write_) == wrong
         && bool(dut_.write_receipt_valid) == wrong && bool(dut_.protocol_fault) == wrong,
         "public, old request, real SRAM and original WRITE ledgers did not settle truthfully");
    need(backing_[0] == (clean ? dirty_l : media_l) && backing_[1] == media_u
         && rows_[0] == codeword(dirty_l) && rows_[1] == codeword(dirty_u)
         && meta_ == entry(3, clean ? 2 : 3),
         "matching terminal changed sibling, dirty bytes, source rows or paired metadata");
    need(n_.cmds == (clean ? 10u : 5u) && n_.rsp + unsigned(wrong) == n_.cmds
         && n_.wr == 4 && n_.commit == 4 && n_.rd == (clean ? 3u : 1u) && n_.ack == n_.wr + n_.rd
         && n_.posted == 1 && n_.good == unsigned(clean) && n_.cleanup == unsigned(clean)
         && n_.media == unsigned(mode == Mode::Media) && n_.offer_hold == Hold && n_.owed_hold == Hold
         && n_.rsp_hold == (wrong ? 0u : Hold) && n_.wrong_hold == (wrong ? 2 * Hold : 0u)
         && n_.closed_hold == (clean ? 0u : Hold),
         "exact directed accepted-operation, held-transport or distinct receipt counts diverged");

    const char* label = clean ? "lower_cleaned" : wrong ? "wrong_sector" : "write_failure";
    std::cout << "PASS l2_sector_residency_drain_" << label
              << " checks=" << n_.checks << " cycles=" << n_.cycles
              << " commands=" << n_.cmds << " results=" << n_.rsp
              << " bank_read=" << n_.rd << " bank_write=" << n_.wr << " bank_ack=" << n_.ack
              << " bank_commits=" << n_.commit << " write_accepted=" << n_.posted
              << " receipt_clean=" << n_.good << " receipt_media=" << n_.media
              << " resident_cleanup=" << n_.cleanup << " offer_hold=" << n_.offer_hold
              << " owed_hold=" << n_.owed_hold << " rsp_hold=" << n_.rsp_hold
              << " wrong_hold=" << n_.wrong_hold << " closed_hold=" << n_.closed_hold
              << " final_dirty=" << meta_.dirty << " parked=" << parked_
              << " protocol_fault=" << protocol_ << "\n";
    dut_.final();
}

void run(Mode mode) {
    Bench b;
    const bool clean = mode == Mode::Clean;
    const bool wrong = mode == Mode::WrongSector;

    b.phase("seed_distinct_real_rows_and_dirty_siblings");
    if (clean) {
        b.command({Drain, 0x32, A, 1}, Result{LineMiss, 0, false});
        b.take();
    }
    b.command({Install, 0x81, A, Way, clean_l}, Result{Installed, Way, false},
              bank_write(0, clean_l, 1, 0));
    b.take();
    if (clean) {
        b.command({Drain, 0x71, Upper, 3}, Result{SectorMiss, Way, false});
        b.take();
    }
    b.command({Install, 0x92, Upper, 3, clean_u}, Result{Installed, Way, false},
              bank_write(1, clean_u, 3, 0));
    b.take();
    b.command({WriteHit, 0xb4, Upper, 1, dirty_u}, Result{DirtyWritten, Way, true},
              bank_write(1, dirty_u, 3, 2));
    b.take();
    b.command({WriteHit, 0xa3, A, 1, dirty_l}, Result{DirtyWritten, Way, true},
              bank_write(0, dirty_l, 3, 3));
    b.take();
    if (clean) {
        b.command({Drain, 0x7e, A, 1, dirty_u}, Result{BadCmd, 0, false});
        b.take();
    }

    b.phase("actual_lower_SRAM_read_then_held_full_typed_WRITE");
    const auto expected = wrong ? std::optional<Result>{}
        : std::optional<Result>{clean ? Result{ReadCleaned, Way, false, dirty_l}
                                      : Result{DrainFailed, Way, false}};
    b.command({Drain, DrainId, A, 1}, expected, bank_read(0, dirty_l), true);
    b.hold_owned_write();
    b.phase(wrong ? "wrong_bit6_receipt_never_spends_original"
                  : clean ? "matched_paid_lower_metadata_only" : "matched_media_failure_retains_both");
    b.settle(mode);
    if (clean) {
        b.phase("warm_lower_clean_and_original_upper_still_dirty");
        b.command({Drain, 0xe7, A, 1}, Result{ReadHit, Way, false, dirty_l}, bank_read(0, dirty_l));
        b.take();
        b.command({Read, 0xe8, Upper, 1}, Result{ReadHit, Way, true, dirty_u}, bank_read(1, dirty_u));
        b.take();
    }
    b.finish(mode);
}
}  // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        if (argc == 1)
            run(Mode::Clean);
        else if (argc == 2 && std::string_view(argv[1]) == "--write-failure")
            run(Mode::Media);
        else if (argc == 2 && std::string_view(argv[1]) == "--wrong-sector")
            run(Mode::WrongSector);
        else
            throw std::runtime_error("usage: tb_l2_sector_residency_drain [--write-failure|--wrong-sector]");
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL l2_sector_residency_drain: " << e.what() << '\n';
        return 1;
    }
}
