// SPDX-License-Identifier: Apache-2.0
// Exact directed P69 guarded boot provisioning test on the modeled HBM PHY.
#include "Vtb_hbm3e_guarded_boot_provisioner_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Quad = std::uint64_t;
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;

constexpr std::array<Word, 6> addresses{{
    0x00030000, 0x00030040, 0x00031040, 0x7fffff40, 0x7fffff80, 0x7fffffc0
}};
constexpr unsigned hold = 7;
constexpr unsigned timeout = 1500;
constexpr unsigned read_op = 0;
constexpr unsigned write_op = 1;
constexpr unsigned ok = 0;
constexpr unsigned bad_stream = 1;
constexpr unsigned write_media = 2;
constexpr unsigned read_media = 3;
constexpr unsigned read_corrected = 4;
constexpr unsigned read_mismatch = 5;
constexpr unsigned protocol = 6;
constexpr unsigned transport = 7;
static_assert(addresses.back() / 64 == 0x1ffffff && addresses.front() / 64 == 0xc00);

enum class Mode {
    clean, bad_address, wrong_id, write_error, read_error, corrected, mismatch,
    wrong_wait_tag, early_type, transport_busy, late_transport
};

template<std::size_t N, class Wide>
std::array<Byte, N> unpack(const Wide& x) {
    std::array<Byte, N> out{};
    for (unsigned i = 0; i < N; ++i) out[i] = Byte(x[i / 4] >> (8 * (i % 4)));
    return out;
}
template<std::size_t N, class Wide>
void pack(Wide& x, const std::array<Byte, N>& bytes) {
    static_assert(N % 4 == 0);
    for (unsigned i = 0; i < N / 4; ++i) {
        Word v = 0;
        for (unsigned b = 0; b < 4; ++b) v |= Word(bytes[4 * i + b]) << (8 * b);
        x[i] = v;
    }
}
Beat image(Word id, unsigned index) {
    Beat bytes{};
    for (unsigned i = 0; i < bytes.size(); ++i) {
        bytes[i] = Byte((id >> (8 * (i % 4))) ^ (addresses[index] >> (8 * ((i + 1) % 4)))
                        ^ (index * 137u) ^ (i * 53u) ^ (i >> 2) ^ 0x2du);
    }
    return bytes;
}
Code encode(const Beat& bytes) {
    Code out{};
    for (unsigned lane = 0; lane < 8; ++lane) {
        std::array<unsigned, 73> bits{};
        unsigned in = 0;
        for (unsigned i = 1; i <= 71; ++i) {
            if (i & (i - 1)) {
                bits[i] = (bytes[lane * 8 + in / 8] >> (in % 8)) & 1u;
                ++in;
            }
        }
        for (unsigned parity = 1; parity <= 64; parity *= 2) {
            for (unsigned p = 1; p <= 71; ++p) {
                if (p != parity && (p & parity)) bits[parity] ^= bits[p];
            }
        }
        for (unsigned p = 1; p <= 71; ++p) bits[72] ^= bits[p];
        for (unsigned p = 0; p < 72; ++p)
            out[lane * 9 + p / 8] |= Byte(bits[p + 1] << (p % 8));
    }
    return out;
}

struct Offer {
    unsigned op, beat, tag;
    Quad strobe;
    Beat data;
    bool operator==(const Offer& b) const {
        return op == b.op && beat == b.beat && tag == b.tag && strobe == b.strobe && data == b.data;
    }
};
struct Echo {
    unsigned op, tag;
    bool corrected, error;
    Beat data;
    bool operator==(const Echo& b) const {
        return op == b.op && tag == b.tag && corrected == b.corrected && error == b.error && data == b.data;
    }
};
struct Report {
    Word id, addr;
    unsigned status, committed, verified;
    bool addr_valid;
    bool operator==(const Report& b) const {
        return id == b.id && status == b.status && committed == b.committed && verified == b.verified
            && addr_valid == b.addr_valid && (!addr_valid || addr == b.addr);
    }
};
struct Backing {
    Beat bytes;
    Code code;
};
struct Debt {
    unsigned index, op, tag;
    bool native_accepted = false;
    bool cas = false;
    bool phy_paid = false;
    bool native_paid = false;
    bool genuine_error = false;
    bool single_bit = false;
    unsigned next_cycle = 0, native_tag = 0, token = 0;
    Beat physical_read_data{};
    Code physical_read_code{};
};
struct LiveBeat {unsigned index, op;};

class Bench {
    Vtb_hbm3e_guarded_boot_provisioner_top d;
    Mode mode = Mode::clean;
    std::string label;
    Word boot_id = 0;
    unsigned cases = 0, cycles = 0, checks = 0;
    unsigned total_write = 0, total_read = 0, total_phy_error = 0, total_corrected = 0, total_mismatch = 0;
    unsigned total_guard_req = 0, total_guard_rsp = 0, total_native_req = 0, total_native_rsp = 0;
    unsigned total_stream = 0, total_starts = 0, total_mounts = 0, total_receipts = 0;
    unsigned req_held = 0, media_held = 0, stream_held = 0, report_held = 0;
    unsigned extra_echoes = 0, transport_cuts = 0, blocked_refill = 0, refused_cold = 0, refused_zero = 0;

    bool started = false, poisoned = false, mounted = false;
    unsigned abort_reason = ok, accepted = 0, stream_taken = 0, receipts = 0;
    unsigned commit = 0, verify = 0, physical_writes = 0, physical_reads = 0, request_count = 0, return_count = 0;
    std::optional<Word> abort_addr;
    std::optional<LiveBeat> owner;
    std::optional<Debt> debt;
    std::optional<Offer> held_req;
    std::optional<Echo> held_rsp;
    std::optional<Report> expected, held_report;
    std::array<Backing, addresses.size()> cells{};

    bool bit(unsigned x, unsigned n) const { return (x & (1u << n)) != 0; }
    void need(bool pass, const char* what) {
        ++checks;
        if (!pass) throw std::runtime_error("case=" + label + " cycle=" + std::to_string(cycles) + " " + what);
    }
    void settle() {
        d.clk = 0;
        d.phy_cmd_ready = 3;
        d.phy_cpl_valid = 0; d.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            d.phy_cpl_token[lane] = 0;
            Code data{};
            if (debt && debt->cas && !debt->phy_paid && debt->next_cycle <= cycles
                && ((addresses[debt->index] / 64) & 1) == lane) {
                d.phy_cpl_valid |= 1u << lane;
                d.phy_cpl_error |= unsigned(debt->genuine_error) << lane;
                d.phy_cpl_token[lane] = debt->token;
                if (debt->op == read_op) data = debt->physical_read_code;
            }
            pack(d.phy_cpl_rcode[lane], data);
        }
        d.eval();
    }
    template<class F> void until(F done, const char* failure) {
        for (unsigned attempt = 0; attempt < timeout && !done(); ++attempt) tick();
        need(done(), failure);
    }
    void step(unsigned n) {while (n--) tick();}
    void make_expected(unsigned status, std::optional<Word> addr) {
        need(!expected, "duplicate source of boot receipt");
        expected = Report{boot_id, addr.value_or(0), status, commit, verify, bool(addr)};
    }
    void abort(unsigned status, std::optional<Word> addr) {
        need(!poisoned, "duplicate deliberately injected boot fault");
        poisoned = true; abort_reason = status; abort_addr = addr;
        if (!owner && !expected) make_expected(status, addr);
    }
    Report observed() const {
        return {d.boot_rsp_id, d.boot_rsp_fault_addr, d.boot_rsp_status, d.boot_rsp_committed_beats,
                d.boot_rsp_verified_beats, bool(d.boot_rsp_fault_addr_valid)};
    }
    void accept_stream() {
        if (d.boot_start_valid && d.boot_start_ready) {
            need(!started && !expected && !debt && d.transport_ready && !d.transport_fault
                 && d.boot_start_id == boot_id && boot_id != 0, "wrong, zero or duplicate start spent a live boot");
            started = true;
            ++total_starts;
        }
        if (d.boot_data_ready) {
            need(started && !poisoned && !expected && !owner && !debt && accepted < addresses.size()
                 && commit == verify && verify == accepted && d.boot_next_addr == addresses[accepted],
                 "next frame became writable before exact old write/readback settlement or wrong whole window");
        }
        if (d.boot_data_valid && !d.boot_data_ready) ++stream_held;
        if (!(d.boot_data_valid && d.boot_data_ready)) return;
        ++stream_taken; ++total_stream;
        const auto i = accepted;
        const bool address_match = d.boot_data_addr == addresses[i];
        const bool id_match = d.boot_data_id == boot_id;
        if (!address_match || !id_match) {
            need((mode == Mode::bad_address && !address_match && id_match)
                 || (mode == Mode::wrong_id && address_match && !id_match),
                 "took an unexpected out-of-order or foreign stream word");
            abort(bad_stream, d.boot_data_addr);
            return;
        }
        need(unpack<64>(d.boot_data) == image(boot_id, i), "test program supplied wrong independent boot image");
        owner = LiveBeat{i, write_op};
        ++accepted;
    }
    void drive_extra_and_scope() {
        if (d.extra_valid)
            need(d.extra_fire && !d.real_rsp_ready && !d.transport_fault,
                 "extra leaf echo either failed to drain or also accepted real hardware echo");
        if (d.extra_fire) {
            need(owner && (mode == Mode::wrong_wait_tag || mode == Mode::early_type),
                 "unexpected extra boot guard transport");
            if (mode == Mode::wrong_wait_tag) {
                need(debt && debt->native_paid && d.real_rsp_valid && d.extra_op == debt->op
                     && d.extra_tag == (debt->tag ^ 0x80u),
                     "wrong complete tag was not independent of genuine stored original echo");
            } else {
                need(!debt && d.mem_req_valid && !d.mem_req_ready && d.extra_tag == d.mem_req_tag
                     && d.extra_op != d.mem_req_op,
                     "wrong type occurred after admission or accidentally matched held offer");
            }
            abort(protocol, addresses[owner->index]);
            ++extra_echoes;
        }
        if ((d.transport_fault || (started && !d.transport_ready)) && !poisoned) {
            need(started && (mode == Mode::transport_busy || mode == Mode::late_transport),
                 "unscheduled trusted transport loss");
            auto addr = owner ? std::optional<Word>(addresses[owner->index]) : std::nullopt;
            abort(transport, addr);
            ++transport_cuts;
        }
    }
    void receive_physical() {
        for (unsigned lane = 0; lane < 2; ++lane) {
            if (!bit(d.phy_cpl_valid & d.phy_cpl_ready, lane)) continue;
            need(debt && debt->cas && !debt->phy_paid && debt->token == d.phy_cpl_token[lane]
                 && ((addresses[debt->index] / 64) & 1) == lane
                 && debt->genuine_error == bit(d.phy_cpl_error, lane),
                 "modeled PHY completion did not match true currently owned CAS/channel/token");
            if (debt->genuine_error) ++total_phy_error;
            if (debt->op == write_op && !debt->genuine_error) {
                const auto bytes = image(boot_id, debt->index);
                cells[debt->index] = Backing{bytes, encode(bytes)};
            }
            debt->phy_paid = true;
        }
    }
    void receive_native() {
        if (!d.native_rsp_valid) return;
        need(debt && debt->native_accepted && debt->phy_paid && !debt->native_paid
             && d.native_rsp_tag == debt->native_tag && bool(d.native_rsp_write) == (debt->op == write_op)
             && bool(d.native_rsp_error) == debt->genuine_error && bool(d.native_rsp_corrected) == debt->single_bit
             && unpack<64>(d.native_rsp_data) == ((debt->op == write_op || debt->genuine_error) ? Beat{} : debt->physical_read_data),
             "actual native controller response departed from matching HBM token, physical data or ECC/error class");
        if (d.native_rsp_ready) {
            debt->native_paid = true;
            ++total_native_rsp;
        }
    }
    void receive_guard() {
        if (held_rsp)
            need(d.real_rsp_valid, "true guard retracted an already held terminal");
        if (!d.real_rsp_valid) return;
        const Echo echo{d.real_rsp_op, d.real_rsp_tag, bool(d.real_rsp_corrected), bool(d.real_rsp_error),
                        unpack<64>(d.real_rsp_data)};
        need(debt && owner && debt->native_paid && echo.op == debt->op && echo.tag == debt->tag
             && echo.error == debt->genuine_error && echo.corrected == debt->single_bit
             && echo.data == ((echo.op == write_op || echo.error) ? Beat{} : debt->physical_read_data),
             "true guard delivered a different tag, phase or full codeword outcome from hardware");
        if (held_rsp) need(*held_rsp == echo, "real matched lower terminal changed under hold");
        if (!d.real_rsp_ready) {
            held_rsp = echo;
            ++media_held;
            return;
        }
        held_rsp.reset();
        ++return_count; ++total_guard_rsp;
        const auto index = debt->index;
        debt.reset();
        if (poisoned) {
            owner.reset();
            make_expected(abort_reason, abort_addr);
            return;
        }
        if (echo.error) {
            owner.reset();
            abort(echo.op == write_op ? write_media : read_media, addresses[index]);
            return;
        }
        if (echo.op == write_op) {
            need(!echo.corrected && commit == index && verify == index && cells[index].bytes == image(boot_id, index),
                 "boot prepared readback before exact genuine successful full-beat write");
            ++commit;
            owner->op = read_op;
            return;
        }
        owner.reset();
        need(commit == index + 1 && verify == index, "readback advanced unexpected place in exact whole-image prefix");
        if (echo.corrected) {
            need(echo.data == image(boot_id, index), "single ECC bit error did not repair to independent expected data");
            ++total_corrected;
            abort(read_corrected, addresses[index]);
        } else if (echo.data != image(boot_id, index)) {
            ++total_mismatch;
            abort(read_mismatch, addresses[index]);
        } else {
            ++verify;
            if (verify == addresses.size()) make_expected(ok, std::nullopt);
        }
    }
    void issue_guard() {
        if (held_req) need(d.mem_req_valid, "escrowed boot guard offer withdrawn before actual acceptance");
        if (!d.mem_req_valid) return;
        const Offer offered{d.mem_req_op, d.mem_req_beat, d.mem_req_tag, d.mem_req_strobe, unpack<64>(d.mem_req_data)};
        need(owner && !debt && !expected && d.boot_guard_active,
             "unguarded or repeated boot media offer without one accepted host beat");
        const auto index = owner->index;
        const bool write = owner->op == write_op;
        const Offer want{owner->op, unsigned(addresses[index] / 64), 2 * index + unsigned(!write),
                         write ? ~Quad(0) : 0, write ? image(boot_id, index) : Beat{}};
        need(offered == want, "boot lower offer skipped route/address/phase/full tag or ignored retained source bytes");
        if (held_req) need(offered == *held_req, "held boot lower offer changed");
        if (!d.mem_req_ready) {
            held_req = offered;
            ++req_held;
            return;
        }
        held_req.reset();
        debt = Debt{};
        debt->index = index; debt->op = offered.op; debt->tag = offered.tag;
        ++request_count; ++total_guard_req;
    }
    void issue_native() {
        if (!d.native_req_valid) return;
        need(debt && !debt->native_accepted && d.native_req_beat == addresses[debt->index] / 64
             && bool(d.native_req_write) == (debt->op == write_op)
             && unpack<64>(d.native_req_data) == (debt->op == write_op ? image(boot_id, debt->index) : Beat{}),
             "native controller saw different physical address, direction, data or duplicate lower offer");
        if (d.native_req_ready) {
            debt->native_accepted = true; debt->native_tag = d.native_req_tag;
            ++total_native_req;
        }
    }
    void issue_physical() {
        for (unsigned lane = 0; lane < 2; ++lane) {
            if (!bit(d.phy_cmd_valid & d.phy_cmd_ready, lane)) continue;
            const unsigned op = d.phy_cmd_op[lane];
            if (op != 2 && op != 3) continue; // maintenance cannot represent paid data traffic
            const unsigned beat = ((unsigned(d.phy_cmd_row[lane]) * 8 + d.phy_cmd_bank[lane]) * 64
                                   + d.phy_cmd_col[lane]) * 2 + lane;
            need(debt && debt->native_accepted && !debt->cas && addresses[debt->index] / 64 == beat
                 && (op == 3) == (debt->op == write_op),
                 "true HBM PHY command was not for exact accepted whole beat, lane and operation");
            auto& x = *debt;
            x.cas = true; x.token = d.phy_cmd_token[lane]; x.next_cycle = cycles + 4;
            if (op == 3) {
                need(unpack<72>(d.phy_cmd_wcode[lane]) == encode(image(boot_id, x.index)),
                     "full independently encoded write violated physical boot image payload");
                x.genuine_error = mode == Mode::write_error && x.index == 2;
                ++total_write; ++physical_writes;
            } else {
                x.genuine_error = mode == Mode::read_error && x.index == 3;
                x.single_bit = mode == Mode::corrected && x.index == 4;
                x.physical_read_data = cells[x.index].bytes;
                x.physical_read_code = cells[x.index].code;
                if (mode == Mode::mismatch && x.index == 5) {
                    x.physical_read_data.back() ^= 0x80;
                    x.physical_read_code = encode(x.physical_read_data); // clean ECC, intentionally wrong content
                }
                if (x.single_bit) x.physical_read_code[12] ^= 0x08;
                ++total_read; ++physical_reads;
            }
        }
    }
    void observe_report() {
        if (d.boot_protocol_fault)
            need(poisoned && abort_reason == protocol, "clean or media-specific class raised false protocol diagnostic");
        need(bool(d.boot_quarantined) == poisoned, "boot trust did not park exactly on the independent fatal cause");
        if (!d.boot_data_ready) need(d.boot_next_addr == 0, "private next address remained enabled across closed stream");
        if (held_report) need(d.boot_rsp_valid, "held boot receipt vanished");
        const bool taking = d.boot_rsp_valid && d.boot_rsp_ready;
        const bool qualify = taking && expected && expected->status == ok && !poisoned
                           && d.transport_ready && !d.transport_fault && verify == addresses.size();
        need(bool(d.boot_mount_fire) == qualify, "mount did not occur exclusively on real, still-qualified complete host acceptance");
        if (d.boot_mounted)
            need(mounted && !poisoned && receipts == 1 && d.transport_ready,
                 "actual active boot permit escaped trust-one-shot host settlement");
        if (!d.boot_rsp_valid) return;
        const auto x = observed();
        need(expected && !debt && !owner && x == *expected && !receipts,
             "held boot status, prefix, epoch or validity not backed by exact settled media and input");
        if (held_report) need(*held_report == x, "an already offered typed boot result changed under host backpressure");
        if (taking) {
            held_report.reset();
            ++receipts; ++total_receipts;
            if (qualify) {mounted = true; ++total_mounts;}
        } else {
            held_report = x;
            ++report_held;
        }
    }
    void tick() {
        need(cycles < 15000, "bounded boot provisioning matrix exceeded physical cycle budget");
        settle();
        if (!d.reset) {
            need(!d.guard_protocol_fault && !d.phy_protocol_fault && !d.refresh_overdue,
                 "unchanged actual guard/PHY diagnosed unexpected protocol or refresh failure");
            need(bool(d.boot_guard_active) == (bool(d.mem_req_valid) || bool(debt)),
                 "private guard activity did not correspond to held offer or real admitted transport");
            drive_extra_and_scope();
            receive_physical();
            receive_native();
            receive_guard();
            accept_stream();
            issue_guard();
            issue_native();
            issue_physical();
            observe_report();
        }
        d.clk = 1;
        d.eval();
        ++cycles;
        settle();
    }
    void reset_case(Mode next, const char* what) {
        mode = next; label = what;
        ++cases;
        boot_id = 0x66100037u + 0x00010100u * cases;
        started = false; poisoned = false; mounted = false; abort_reason = ok; abort_addr.reset();
        accepted = 0; stream_taken = 0; receipts = 0; commit = 0; verify = 0;
        physical_writes = 0; physical_reads = 0; request_count = 0; return_count = 0;
        owner.reset(); debt.reset(); held_req.reset(); held_rsp.reset(); expected.reset(); held_report.reset();

        d.reset = 1; d.clk = 0; d.transport_ready = 0; d.transport_fault = 0;
        d.boot_start_valid = 0; d.boot_start_id = boot_id;
        d.boot_data_valid = 0; d.boot_data_id = 0; d.boot_data_addr = 0;
        d.boot_rsp_ready = 0; d.extra_valid = 0; d.extra_op = 0; d.extra_tag = 0;
        d.guard_request_allow = 1; d.guard_return_allow = 1;
        pack(d.boot_data, Beat{});
        for (unsigned i = 0; i < cells.size(); ++i) {
            const auto old = image(boot_id ^ 0x01ffae4cu, i);
            cells[i] = Backing{old, encode(old)};
        }
        step(6);
        d.reset = 0;
        settle();
        need(!d.boot_mounted && !d.boot_quarantined && !d.boot_rsp_valid && !d.boot_data_ready,
             "explicit coordinated chip/guard and modeled PHY reset did not return to cold non-mounted state");
    }
    void launch(Mode next, const char* what, bool check_cold = false) {
        reset_case(next, what);
        d.boot_start_valid = 1;
        if (check_cold) {
            for (unsigned i = 0; i < hold; ++i) {
                settle();
                need(!d.boot_start_ready && !d.mem_req_valid && !d.boot_mount_fire && !started,
                     "unqualified transport admitted a real boot");
                ++refused_cold; tick();
            }
            d.boot_start_valid = 0; tick();
            d.transport_ready = 1; d.boot_start_id = 0; d.boot_start_valid = 1;
            for (unsigned i = 0; i < hold; ++i) {
                settle();
                need(!d.boot_start_ready && !d.boot_data_ready && !d.boot_quarantined && !started,
                     "zero full boot identity admitted or poisoned an unclaimed cold context");
                ++refused_zero; tick();
            }
            d.boot_start_valid = 0; tick();
        }
        d.transport_ready = 1; d.boot_start_id = boot_id; d.boot_start_valid = 1;
        settle();
        until([&]{return started;}, "eligible identified trusted board failed to accept one real boot start");
        d.boot_start_valid = 0;
        d.boot_start_id = boot_id ^ 0x80000000u;
        settle();
    }
    void frame_offer(unsigned i, Word id, Word a) {
        d.boot_data_valid = 1; d.boot_data_id = id; d.boot_data_addr = a;
        pack(d.boot_data, image(boot_id, i));
        settle();
    }
    void clear_frame() {
        d.boot_data_valid = 0;
        d.boot_data_id = boot_id ^ 0x00800000u; d.boot_data_addr = 0x80000000u;
        pack(d.boot_data, Beat{}); // poison all live host input bits after exact acceptance
        settle();
    }
    void frame(unsigned i, Word id, Word a) {
        const auto before = stream_taken;
        frame_offer(i, id, a);
        until([&]{return stream_taken == before + 1;}, "exact active boot stream beat or owned typed malformed beat did not transfer");
        clear_frame();
    }
    void frame(unsigned i) {frame(i, boot_id, addresses[i]);}
    void reject_refill() {
        d.boot_start_valid = 1; d.boot_start_id = boot_id ^ 0x80000000u; settle();
        for (unsigned i = 0; i < hold; ++i) {
            need(!d.boot_start_ready && !d.boot_mount_fire, "duplicate/fresh boot identity reused live or parked phase");
            ++blocked_refill; tick();
        }
        d.boot_start_valid = 0;
        settle();
    }
    void verify_report(unsigned kind, unsigned c, unsigned v, std::optional<Word> fault,
                       bool expect_mount, bool lose_qualification_on_accept = false) {
        until([&]{return bool(d.boot_rsp_valid);}, "exact typed terminal never arose after real physical settlement");
        const Report want{boot_id, fault.value_or(0), kind, c, v, bool(fault)};
        need(expected && *expected == want && observed() == want && request_count == return_count,
             "public boot terminal failed exact directed status/prefix/address/identity transport proof");
        for (unsigned n = 0; n < hold; ++n) {
            need(d.boot_rsp_valid && observed() == want && !d.boot_mount_fire && !d.boot_mounted
                 && !d.boot_data_ready && !d.boot_start_ready && !d.mem_req_valid,
                 "unaccepted boot receipt could mint run authority, new boot or media");
            tick();
        }
        if (lose_qualification_on_accept) d.transport_fault = 1;
        d.boot_rsp_ready = 1; settle();
        if (lose_qualification_on_accept)
            need(d.boot_quarantined && !d.boot_mount_fire && d.boot_rsp_valid && observed() == want,
                 "same-edge external transport fault altered old success or allowed stale mount");
        tick();
        d.boot_rsp_ready = 0;
        settle();
        need(receipts == 1 && !d.boot_rsp_valid && bool(d.boot_mounted) == expect_mount,
             "real host acceptance failed expected held result consumption or mount mode");
        if (!expect_mount) need(d.boot_quarantined && !d.boot_mount_fire && !d.boot_data_ready,
                               "failed/unsafe receipt reopened a boot lease");
        reject_refill();
    }
    void positive() {
        launch(Mode::clean, "positive", true);
        d.guard_request_allow = 0;
        frame(0);
        reject_refill();
        need(d.mem_req_valid && d.mem_req_op == write_op && d.mem_req_tag == 0 && !d.mem_req_ready
             && !d.boot_rsp_valid && !d.boot_mounted, "held first exact complete write was not escrowed");
        const auto first = stream_taken;
        frame_offer(1, boot_id, addresses[1]);
        for (unsigned k = 0; k < hold; ++k) {
            need(!d.boot_data_ready && stream_taken == first && !d.native_req_valid,
                 "next source beat or actual PHY bypassed withheld first guarded request");
            tick();
        }
        d.guard_return_allow = 0; d.guard_request_allow = 1; settle();
        until([&]{return d.real_rsp_valid && d.real_rsp_op == write_op;},
              "exact physical first write did not produce an actual retained guard ACK");
        for (unsigned k = 0; k < hold; ++k) {
            need(debt && debt->phy_paid && debt->native_paid && cells[0].bytes == image(boot_id, 0)
                 && !commit && !verify && !d.real_rsp_ready && !d.boot_data_ready && stream_taken == first,
                 "physical completion substituted for actual guarded WRITE settlement or skipped readback");
            tick();
        }
        d.guard_return_allow = 1;
        tick();
        d.guard_return_allow = 0; settle();
        until([&]{return d.real_rsp_valid && d.real_rsp_op == read_op;},
              "actual full readback of physically written first beat never arose");
        for (unsigned k = 0; k < hold; ++k) {
            need(debt && debt->phy_paid && debt->native_paid && commit == 1 && !verify
                 && d.real_rsp_tag == 1 && !d.real_rsp_ready && !d.boot_data_ready && stream_taken == first,
                 "first held true full compare did not keep next host payload independently backpressured");
            tick();
        }
        d.guard_return_allow = 1; settle();
        until([&]{return stream_taken == first + 1;}, "same held next payload never accepted after true clean readback");
        clear_frame();
        for (unsigned i = 2; i < addresses.size(); ++i) frame(i);
        verify_report(ok, 6, 6, std::nullopt, true);
        need(physical_writes == 6 && physical_reads == 6 && total_mounts == 1, "healthy image missed exact physical boot accounting");
        for (unsigned i = 0; i < cells.size(); ++i)
            need(cells[i].bytes == image(boot_id, i) && cells[i].code == encode(image(boot_id, i)),
                 "post-transfer real modeled backing image was incomplete");
        mode = Mode::late_transport;
        d.transport_fault = 1; settle();
        need(!d.boot_mounted && d.boot_quarantined && !d.boot_start_ready,
             "new fatal external media revoked neither run permission nor admission");
        tick();
        d.transport_fault = 0; settle();
        need(!d.boot_mounted && d.boot_quarantined && !d.boot_rsp_valid,
             "previous mount or immutable accepted receipt was replayed after later trust loss");
    }
    void reject_stream() {
        launch(Mode::bad_address, "wrong-full-address");
        frame(0, boot_id, 0x80000000u);
        verify_report(bad_stream, 0, 0, 0x80000000u, false);
        need(!physical_writes && !physical_reads && !request_count,
             "out-of-range advertised beat engaged actual physical media");
        launch(Mode::wrong_id, "foreign-full-data-id");
        frame(0);
        frame(1, boot_id ^ 0x10000u, addresses[1]);
        verify_report(bad_stream, 1, 1, addresses[1], false);
        need(physical_writes == 1 && physical_reads == 1 && cells[1].bytes != image(boot_id, 1),
             "foreign complete stream ID stood in for another physical beat owner");
    }
    void physical_failure(Mode next, const char* what, unsigned index, unsigned status,
                          unsigned c, unsigned v, unsigned wr, unsigned rd) {
        launch(next, what);
        for (unsigned i = 0; i <= index; ++i) frame(i);
        verify_report(status, c, v, addresses[index], false);
        need(physical_writes == wr && physical_reads == rd &&
             (cells[index].bytes == image(boot_id, index)) == (next != Mode::write_error),
             "actual physical failure paid wrong final WRITE/READ phase or touched failed complete storage");
        for (unsigned i = index + 1; i < cells.size(); ++i)
            need(cells[i].bytes != image(boot_id, i), "failed boot bypassed prior complete matching readback");
    }
    void hold_poisoned_debt(bool offer_not_accepted) {
        for (unsigned k = 0; k < hold; ++k) {
            need(d.boot_quarantined && d.boot_guard_active && !d.boot_rsp_valid && !d.boot_data_ready && !d.boot_mounted
                 && bool(debt) != offer_not_accepted
                 && (offer_not_accepted ? (d.mem_req_valid && !d.mem_req_ready) : (d.real_rsp_valid && !d.real_rsp_ready)),
                 "bad extra input/transport spent or canceled true existing guarded work");
            tick();
        }
    }
    void wrong_wait() {
        launch(Mode::wrong_wait_tag, "extra-wrong-tag-before-real-echo");
        d.guard_return_allow = 0; frame(0);
        until([&]{return d.real_rsp_valid && d.real_rsp_op == write_op;},
              "true complete physical WRITE response was not retained as initial debt");
        d.extra_valid = 1; d.extra_op = write_op; d.extra_tag = d.real_rsp_tag ^ 0x80u;
        d.guard_return_allow = 1; settle();
        tick();
        d.extra_valid = 0; d.guard_return_allow = 0; settle();
        hold_poisoned_debt(false);
        need(d.boot_protocol_fault && request_count == 1 && !return_count,
             "wrong full echo tag spent owed guard transfer or was not diagnosed");
        d.guard_return_allow = 1; settle();
        verify_report(protocol, 0, 0, addresses[0], false);
        need(physical_writes == 1 && !physical_reads && cells[0].bytes == image(boot_id, 0),
             "truthful already issued write did not settle independently without extending trusted prefix");
    }
    void early_bad_type() {
        launch(Mode::early_type, "extra-type-during-true-offer");
        frame(0);
        until([&]{return bool(debt);}, "initial real write did not enter shared guard");
        d.guard_request_allow = 0; settle();
        until([&]{return d.mem_req_valid && d.mem_req_op == read_op && !d.mem_req_ready;},
              "exact verification offer after real WRITE was not retained");
        d.extra_valid = 1; d.extra_op = write_op; d.extra_tag = d.mem_req_tag; settle();
        tick(); d.extra_valid = 0; settle();
        hold_poisoned_debt(true);
        need(d.boot_protocol_fault && request_count == 1 && return_count == 1,
             "wrong phase before handshake gained a guard admission credit");
        d.guard_request_allow = 1; settle();
        verify_report(protocol, 1, 0, addresses[0], false);
        need(physical_writes == 1 && physical_reads == 1,
             "previously offered genuine verification read was withdrawn or replaced after added wrong phase");
    }
    void transport_with_debt() {
        launch(Mode::transport_busy, "withdrawn-qualified-transport-with-debt");
        d.guard_return_allow = 0; frame(0);
        until([&]{return d.real_rsp_valid && d.real_rsp_op == write_op;},
              "true matched old WRITE was not present when qualified transport was lost");
        d.transport_ready = 0; settle(); tick();
        hold_poisoned_debt(false);
        d.guard_return_allow = 1; settle();
        verify_report(transport, 0, 0, addresses[0], false);
        need(!d.boot_protocol_fault && physical_writes == 1 && !physical_reads,
             "transport revocation became a false protocol/media fault or started another native request");
    }
    void late_loss() {
        launch(Mode::late_transport, "loss-at-held-ok-acceptance");
        for (unsigned i = 0; i < addresses.size(); ++i) frame(i);
        verify_report(ok, 6, 6, std::nullopt, false, true);
        d.transport_fault = 0; settle();
        need(d.boot_quarantined && !d.boot_mounted && !d.boot_start_ready
             && physical_writes == 6 && physical_reads == 6,
             "one already accepted unsafe success report could incorrectly remount on live transport restoration");
    }
public:
    void run() {
        positive();
        reject_stream();
        physical_failure(Mode::write_error, "true-write-error", 2, write_media, 2, 2, 3, 2);
        physical_failure(Mode::read_error, "true-read-error", 3, read_media, 4, 3, 4, 4);
        physical_failure(Mode::corrected, "real-ecc-correction", 4, read_corrected, 5, 4, 5, 5);
        physical_failure(Mode::mismatch, "clean-codeword-wrong-readback", 5, read_mismatch, 6, 5, 6, 6);
        wrong_wait();
        early_bad_type();
        transport_with_debt();
        late_loss();
        need(cases == 11 && total_starts == 11 && total_receipts == 11 && total_mounts == 1 && total_stream == 36
             && total_write == 34 && total_read == 31 && total_phy_error == 2 && total_corrected == 1 && total_mismatch == 1
             && total_guard_req == 65 && total_guard_rsp == 65 && total_native_req == 65 && total_native_rsp == 65
             && extra_echoes == 2 && transport_cuts == 3 && refused_zero == hold && refused_cold == hold
             && req_held >= 2 * hold && media_held >= 3 * hold && stream_held >= 3 * hold && report_held >= 11 * hold,
             "complete accepted-stream, native, independently coded PHY and held host accounting did not close");
        std::cout << "PASS hbm3e_guarded_boot_provisioner checks=" << checks << " cycles=" << cycles
                  << " boots=" << total_starts << " receipts=" << total_receipts << " mounts=" << total_mounts
                  << " stream_accepts=" << total_stream << " phy_writes=" << total_write << " phy_reads=" << total_read
                  << " phy_errors=" << total_phy_error << " rejected_corrected=" << total_corrected
                  << " rejected_clean_mismatch=" << total_mismatch << " guard_requests=" << total_guard_req
                  << " guard_returns=" << total_guard_rsp << " native_requests=" << total_native_req
                  << " native_returns=" << total_native_rsp << " extra_echoes=" << extra_echoes
                  << " transport_cuts=" << transport_cuts << " held_guard_offer=" << req_held
                  << " held_actual_media_echo=" << media_held << " held_stream=" << stream_held
                  << " held_receipt=" << report_held << " refused_cold=" << refused_cold
                  << " refused_zero=" << refused_zero << " refused_refill=" << blocked_refill << "\n";
        d.final();
    }
};
}

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench bench;
        bench.run();
        return 0;
    } catch (const std::exception& err) {
        std::cerr << "hbm3e_guarded_boot_provisioner: " << err.what() << "\n";
        return 1;
    }
}
