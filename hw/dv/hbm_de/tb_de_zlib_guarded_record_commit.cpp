// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_zlib_guarded_record_commit_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
using Frame = std::array<Byte, 75>;
constexpr Word source = 0x241, source_lo = 0x200, source_hi = 0x300;
constexpr Word bad_record = 0x840, good_record = 0x800, error_record = 0x8c0;
constexpr unsigned read_tag = 0xd0, cap = 12000, wait_cap = 1800;
constexpr unsigned hold_tail = 8, hold_write = 8, hold_receipt = 8, hold_read = 8;
constexpr unsigned read_op = 0, write_op = 1, phy_read_op = 2, phy_write_op = 3;
constexpr unsigned ok = 0, bad_dst = 1, source_fail = 2, write_fail = 3;
constexpr unsigned src_decode_error = 5, bad_adler = 5;

constexpr std::array<Word, 12> input_slices{
    0x241, 0x242, 0x244, 0x248, 0x250, 0x258, 0x260, 0x268, 0x270, 0x278, 0x280, 0x288,
};
static_assert(source + 7 + 64 == input_slices.back());
static_assert(source + 75 == input_slices.back() + 4);

// Two readable stored members differ only in the last Adler byte. Fixed
// source media and write data below include independently calculated
// eight-lane Hamming SECDED encodings (parities at positions 1,2,4,...64;
// last bit overall parity). The record is not equal to either source beat.
constexpr char plain_hex[] = "285b9ce9b44bd82120db54d99c8bb021f85bace9c46b08a1f0dbc4b92cab00a1c81bfca9"
    "540b38e1809bf459bccb50e1989b4c29e46ba8e1509b24f9cc2b6061";
constexpr char good_hex[] = "7801014000bfff285b9ce9b44bd82120db54d99c8bb021f85bace9c46b08a1f0dbc4b92c"
    "ab00a1c81bfca9540b38e1809bf459bccb50e1989b4c29e46ba8e1509b24f9cc2b606174"
    "dc2301";
constexpr char bad_hex[] = "7801014000bfff285b9ce9b44bd82120db54d99c8bb021f85bace9c46b08a1f0dbc4b92c"
    "ab00a1c81bfca9540b38e1809bf459bccb50e1989b4c29e46ba8e1509b24f9cc2b606174"
    "dc2300";
constexpr char first_code_hex[] = "2b022fa00010c0efff48328bb33aed12f6900bb29b2a36e722ec90c23f8b353af11a42d0"
    "88bf9bb82ecb2a40d0c3bc83bf2ad502ce700238933e16ef32d4f0c3b993a90af91aea70";
constexpr char last_code_hex[] = "803593243ef30a58b0aa477b2480f90f5d665c812ad5394f9df08d8ce5f51c8fe23046a8"
    "7e4abc47227086d55725ae6611b0c7156b72158331580755abfe19c668f80395e83e4c44";
constexpr char wrong_last_hex[] = "803593243ef30a58b020c77b0480f90f5de65c812ad5394f9df08d8ce5f51c8fe23046a8"
    "7e4abc47227086d55725ae6611b0c7156b72158331580755abfe19c668f80395e83e4c44";
constexpr char record_code_hex[] = "48328bb33aed12f6900bb29b2a36e722ec90c23f8b353af11a42d088bf9bb82ecb2a40d0"
    "c3bc83bf2ad502ce700238933e16ef32d4f0c3b993a90af91aea70803593243ef30a58b0";
constexpr char sentinel_hex[] = "8cd71ea9f33a458cd661a8f33d448fd660abf23d478ed960aaf53c4791d863aaf43f4691"
    "db62adf43e4990db65acf73e4893da65aff6014892dd64aff9004b92";
constexpr char sentinel_code_hex[] = "e3f8da23eabc4e9146ba1d0c757c0fd1a36b003655becf916336b0d95a9ee75124f618d5"
    "aaffc728e4b658abfa7a9309f27619ebbd9fc2b4523bd9ab7d00a498d99b6c6b3ec092c9";

unsigned nibble(char c) {
    if (c >= '0' && c <= '9') return unsigned(c - '0');
    if (c >= 'a' && c <= 'f') return unsigned(c - 'a' + 10);
    throw std::runtime_error("non-hex literal");
}

template <std::size_t N, std::size_t M>
std::array<Byte, N> bytes(const char (&hex)[M]) {
    static_assert(M == 2 * N + 1);
    std::array<Byte, N> out{};
    for (unsigned i = 0; i < N; ++i) out[i] = Byte((nibble(hex[2*i]) << 4) | nibble(hex[2*i+1]));
    return out;
}

template <std::size_t N, typename Wide>
std::array<Byte, N> unpack(const Wide& wire) {
    std::array<Byte, N> out{};
    for (unsigned i = 0; i < N; ++i) out[i] = Byte(wire[i/4] >> (8*(i%4)));
    return out;
}

template <std::size_t N, typename Wide>
void pack(Wide& wire, const std::array<Byte, N>& data) {
    static_assert(N % 4 == 0);
    for (unsigned w = 0; w < N/4; ++w) {
        wire[w] = 0;
        for (unsigned b = 0; b < 4; ++b) wire[w] |= Word(data[4*w+b]) << (8*b);
    }
}

struct Job {
    enum Kind { Range, Align, Overlap, Adler, Good, WriteError } kind;
    unsigned tag;
    Word dst, lo, hi;

    bool uses_source() const { return kind == Adler || kind == Good || kind == WriteError; }
    bool writes() const { return kind == Good || kind == WriteError; }
    unsigned status() const {
        return kind == Adler ? source_fail : kind == Good ? ok : kind == WriteError ? write_fail : bad_dst;
    }
};
constexpr std::array<Job, 6> jobs{{
    {Job::Range,      0x31, bad_record,     0x800, 0x840},
    {Job::Align,      0x72, bad_record + 1, 0x800, 0x900},
    {Job::Overlap,    0x49, 0x2c0,          0x2c0, 0x340},
    {Job::Adler,      0xa4, bad_record,     0x800, 0x900},
    {Job::Good,       0x53, good_record,    0x800, 0x900},
    {Job::WriteError, 0xe1, error_record,   0x800, 0x900},
}};

struct Progress {
    unsigned command = 0, result = 0, source_commands = 0, source_results = 0, provisional = 0;
    unsigned p0_req = 0, p0_rsp = 0, p1_req = 0, p1_rsp = 0, trailer_acks = 0, write_acks = 0;
    bool source_accepted = false;
};

struct Totals {
    unsigned jobs = 0, results = 0, preflight = 0, ok = 0, adler = 0, write_error = 0;
    unsigned source_commands = 0, source_results = 0, provisional = 0, source_last = 0;
    unsigned p0_req = 0, p0_rsp = 0, p1_req = 0, p1_rsp = 0, p2_req = 0, p2_rsp = 0;
    unsigned phy_reads = 0, phy_writes = 0, phy_returns = 0, phy_errors = 0;
    unsigned trailer_acks = 0, trailer_hold = 0, write_ack_hold = 0, result_hold = 0, p2_hold = 0;
    unsigned commits = 0, sentinel_reads = 0, record_reads = 0;
    std::array<unsigned, 2> lane{};
};

struct Debt {
    unsigned beat, tag, ordinal;
    bool write, error, issued = false, completed = false;
};
struct Physical {
    unsigned client, token, due;
    Code bytes;
};
struct Readback {
    unsigned beat, tag;
    Beat expected;
    unsigned requests = 0, responses = 0;
};

class Bench {
public:
    Bench() {
        verify_members();
        media.emplace(bad_record / 64, bytes<72>(sentinel_code_hex));
        d.clk = 0;
        d.reset = 1;
        d.cmd_valid = d.rsp_ready = d.p2_req_valid = d.p2_rsp_ready = 0;
        d.cmd_tag = d.cmd_source_base = d.cmd_source_window_base = d.cmd_source_window_end = 0;
        d.cmd_input_bytes = d.cmd_dst_addr = d.cmd_dst_window_base = d.cmd_dst_window_end = 0;
        d.p2_req_tag = d.p2_req_beat = 0;
        d.phy_cmd_ready = d.phy_cpl_valid = d.phy_cpl_error = 0;
        for (unsigned l = 0; l < 2; ++l) {
            d.phy_cpl_token[l] = 0;
            pack(d.phy_cpl_rcode[l], Code{});
        }
        for (unsigned i = 0; i < 4; ++i) { d.clk = 0; d.eval(); d.clk = 1; d.eval(); }
        d.clk = 0;
        d.reset = 0;
        d.eval();
    }

    void run() {
        for (const auto& j : jobs) {
            start(j);
            if (j.uses_source()) release_checksum_after_staging();
            if (j.writes()) release_write_after_hold();
            take_receipt();
            verify(p.command == 1 && p.result == 1 &&
                   p.source_commands == unsigned(j.uses_source()) && p.source_results == unsigned(j.uses_source()) &&
                   p.provisional == (j.uses_source() ? 64u : 0u) &&
                   p.p0_req == (j.uses_source() ? input_slices.size() : 0u) && p.p0_req == p.p0_rsp &&
                   p.trailer_acks == unsigned(j.uses_source()) &&
                   p.p1_req == unsigned(j.writes()) && p.p1_rsp == p.p1_req && p.write_acks == p.p1_req &&
                   empty_debt(), "record result failed to close precisely the accepted source and write debts");
            job = nullptr;
            if (j.kind == Job::Adler) {
                readback(bad_record, 0x91, sentinel);
                ++total.sentinel_reads;
            }
            if (j.kind == Job::Good) {
                readback(good_record, 0xc3, plain);
                ++total.record_reads;
            }
            // Deliberately do not read the write-error record or infer rollback.
            hold(3);
        }
        verify(total.jobs == 6 && total.results == 6 && total.preflight == 3 && total.ok == 1 &&
               total.adler == 1 && total.write_error == 1 && total.source_commands == 3 &&
               total.source_results == 3 && total.provisional == 192 && total.source_last == 3,
               "exact directed owner and independent provisional-byte counts differ");
        verify(total.p0_req == 36 && total.p0_rsp == 36 && total.p1_req == 2 && total.p1_rsp == 2 &&
               total.p2_req == 2 && total.p2_rsp == 2 && total.phy_reads == 38 && total.phy_writes == 2 &&
               total.phy_returns == 40 && total.phy_errors == 1 &&
               total.lane == std::array<unsigned, 2>{8, 32} && total.trailer_acks == 3 &&
               total.commits == 1 && total.sentinel_reads == 1 && total.record_reads == 1,
               "actual guard/PHY read/write/return workload differs");
        verify(total.trailer_hold >= 3*hold_tail && total.write_ack_hold >= 2*hold_write &&
               total.result_hold >= 6*hold_receipt && total.p2_hold >= 2*hold_read,
               "causal trailer, write acknowledgment, or independent read/result backpressure was not exercised");
    }

    void report() const {
        std::cout << "PASS de_zlib_guarded_record_commit checks=" << checks << " cycles=" << cycles
                  << " jobs=" << total.jobs << " results=" << total.results << " bad_dst=" << total.preflight
                  << " ok=" << total.ok << " bad_adler=" << total.adler << " write_error=" << total.write_error
                  << " source_commands=" << total.source_commands << " source_results=" << total.source_results
                  << " provisional_bytes=" << total.provisional << " provisional_last=" << total.source_last
                  << " p0_req=" << total.p0_req << " p0_rsp=" << total.p0_rsp
                  << " p1_req=" << total.p1_req << " p1_rsp=" << total.p1_rsp
                  << " p2_req=" << total.p2_req << " p2_rsp=" << total.p2_rsp
                  << " phy_reads=" << total.phy_reads << " phy_writes=" << total.phy_writes
                  << " phy_returns=" << total.phy_returns << " phy_errors=" << total.phy_errors
                  << " lane0=" << total.lane[0] << " lane1=" << total.lane[1]
                  << " trailer_acks=" << total.trailer_acks << " trailer_hold=" << total.trailer_hold
                  << " write_ack_hold=" << total.write_ack_hold << " result_hold=" << total.result_hold
                  << " p2_hold=" << total.p2_hold << " model_commits=" << total.commits
                  << " sentinel_reads=" << total.sentinel_reads << " record_reads=" << total.record_reads << '\n';
    }

private:
    Vtb_de_zlib_guarded_record_commit_top d;
    const Beat plain = bytes<64>(plain_hex), sentinel = bytes<64>(sentinel_hex);
    const Frame clean = bytes<75>(good_hex), corrupt = bytes<75>(bad_hex);
    const Code first = bytes<72>(first_code_hex), last = bytes<72>(last_code_hex);
    const Code wrong_last = bytes<72>(wrong_last_hex), record_code = bytes<72>(record_code_hex);
    std::map<unsigned, Code> media;
    std::array<std::optional<Debt>, 3> debt;
    std::array<std::optional<Physical>, 2> phy;
    std::optional<Readback> read_job;
    const Job* job = nullptr;
    Progress p;
    Totals total;
    unsigned cycles = 0, checks = 0;

    void verify(bool pass, const char* detail) {
        ++checks;
        if (!pass) throw std::runtime_error(std::string(detail) + " at model cycle " + std::to_string(cycles));
    }

    void verify_members() {
        verify(clean[0] == 0x78 && clean[1] == 1 && clean[2] == 1 && clean[3] == 64 &&
               clean[4] == 0 && clean[5] == 0xbf && clean[6] == 0xff,
               "literal frame is not one final stored 64-byte member");
        unsigned a = 1, b = 0;
        for (unsigned i = 0; i < plain.size(); ++i) {
            verify(clean[7+i] == plain[i], "literal raw payload differs from the independent record");
            a = (a + plain[i]) % 65521u;
            b = (b + a) % 65521u;
        }
        verify(clean[71] == (b >> 8) && clean[72] == (b & 255) &&
               clean[73] == (a >> 8) && clean[74] == (a & 255), "independent stored Adler calculation differs");
        for (unsigned i = 0; i < 74; ++i)
            verify(corrupt[i] == clean[i], "bad member changes bytes other than its trailer digest");
        verify((corrupt[74] ^ clean[74]) == 1 && first != record_code &&
               last != record_code && last != wrong_last, "literal fault or record shape is not independent");
        for (unsigned i = 0; i < input_slices.size(); ++i) {
            const Word end = i+1 < input_slices.size() ? input_slices[i+1] : source + 75;
            const Word n = end - input_slices[i];
            verify(n != 0 && n <= 8 && (n & (n-1)) == 0 && input_slices[i] % n == 0,
                   "unaligned byte-slice oracle is invalid");
        }
    }

    bool empty_debt() const {
        return !debt[0] && !debt[1] && !debt[2] && !phy[0] && !phy[1];
    }

    template <typename Predicate>
    void wait(Predicate done, const char* detail) {
        for (unsigned n = 0; n < wait_cap; ++n) {
            if (done()) return;
            tick();
        }
        verify(false, detail);
    }

    void hold(unsigned n) {
        for (unsigned i = 0; i < n; ++i) tick();
    }

    void start(const Job& j) {
        verify(!job && !read_job && empty_debt(), "prior owner or readback was not drained");
        job = &j;
        p = {};
        d.cmd_tag = j.tag;
        d.cmd_source_base = source;
        d.cmd_source_window_base = source_lo;
        d.cmd_source_window_end = source_hi;
        d.cmd_input_bytes = clean.size();
        d.cmd_dst_addr = j.dst;
        d.cmd_dst_window_base = j.lo;
        d.cmd_dst_window_end = j.hi;
        d.cmd_valid = 1;
        wait([&] { return p.command == 1; }, "record descriptor did not accept");
        d.cmd_valid = 0;
    }

    bool pending_held(unsigned client) const {
        return debt[client] && debt[client]->issued && !debt[client]->completed &&
               phy[debt[client]->beat & 1u] && phy[debt[client]->beat & 1u]->client == client &&
               phy[debt[client]->beat & 1u]->due == 0;
    }

    void release_checksum_after_staging() {
        wait([&] { return pending_held(0) && p.provisional == 64; },
             "genuine final checksum read did not hold after all provisional bytes");
        verify(debt[0]->ordinal == input_slices.size()-1 && debt[0]->beat == 10 &&
               p.p0_req == input_slices.size() && p.p0_rsp + 1 == p.p0_req && d.staged_bytes == 64,
               "not the separate final 4-byte checksum read after exact provisional staging");
        hold(hold_tail);
        verify(pending_held(0) && p.trailer_acks == 0 && !p.source_results && !p.p1_req,
               "checksum debt escaped its real owned withheld PHY return");
        phy[debt[0]->beat & 1u]->due = cycles;
    }

    void release_write_after_hold() {
        wait([&] { return pending_held(1); }, "real full-strobe record write never reached the physical port");
        verify(p.source_accepted && p.p1_req == 1 && !p.p1_rsp && !p.write_acks &&
               !d.rsp_valid, "record result appeared before the actual matching write acknowledgment");
        hold(hold_write);
        verify(pending_held(1) && !p.p1_rsp && !p.write_acks && !d.rsp_valid,
               "record escaped held physical write debt");
        phy[debt[1]->beat & 1u]->due = cycles;
    }

    void take_receipt() {
        wait([&] { return bool(d.rsp_valid); }, "typed record terminal missing");
        hold(hold_receipt);
        verify(d.rsp_valid && !p.result, "typed record terminal withdrew during backpressure");
        d.rsp_ready = 1;
        wait([&] { return p.result == 1; }, "held typed record terminal did not transfer");
        d.rsp_ready = 0;
    }

    void readback(unsigned addr, unsigned tag, const Beat& data) {
        verify(!job && !read_job && empty_debt(), "independent readback started before terminal retirement");
        read_job = Readback{addr / 64, tag, data};
        d.p2_req_beat = read_job->beat;
        d.p2_req_tag = tag;
        d.p2_req_valid = 1;
        wait([&] { return read_job->requests == 1; }, "independent guard read was never accepted");
        d.p2_req_valid = 0;
        wait([&] { return bool(d.guard_rsp_valid & 4u); }, "independent native readback missing");
        hold(hold_read);
        verify((d.guard_rsp_valid & 4u) && !read_job->responses,
               "independent readback withdrew while its response was held");
        d.p2_rsp_ready = 1;
        wait([&] { return read_job->responses == 1; }, "held independent readback did not transfer");
        d.p2_rsp_ready = 0;
        verify(empty_debt(), "independent readback left outstanding debt");
        read_job.reset();
    }

    Beat source_plane(unsigned beat) const {
        Beat data{};
        const auto& frame = job->kind == Job::Adler ? corrupt : clean;
        for (unsigned i = 0; i < data.size(); ++i) {
            const Word a = 64*beat + i;
            data[i] = a >= source && a < source + frame.size()
                ? frame[a-source] : Byte((a*73u + (a >> 2) + 0x5du) ^ (a >> 6));
        }
        return data;
    }

    Code source_code(unsigned beat) const {
        if (beat == 9) return first;
        if (beat == 10) return job->kind == Job::Adler ? wrong_last : last;
        throw std::runtime_error("physical beat outside source fixture");
    }

    void drive_phy() {
        d.phy_cmd_ready = 3;
        d.phy_cpl_valid = d.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            const auto& slot = phy[lane];
            const unsigned line = 1u << lane;
            d.phy_cpl_token[lane] = 0;
            pack(d.phy_cpl_rcode[lane], Code{});
            if (slot && slot->due && slot->due <= cycles) {
                const auto& owner = *debt[slot->client];
                d.phy_cpl_valid |= line;
                d.phy_cpl_error |= owner.error ? line : 0;
                d.phy_cpl_token[lane] = slot->token;
                if (!owner.write) pack(d.phy_cpl_rcode[lane], slot->bytes);
            }
        }
    }

    void observe_physical_returns() {
        for (unsigned lane = 0; lane < 2; ++lane) {
            const unsigned line = 1u << lane;
            if (!(d.phy_cpl_valid & d.phy_cpl_ready & line)) continue;
            verify(phy[lane] && debt[phy[lane]->client], "physical return lacked an accepted command owner");
            const auto slot = *phy[lane];
            auto& q = *debt[slot.client];
            verify(q.issued && !q.completed && (q.beat & 1u) == lane && d.phy_cpl_token[lane] == slot.token &&
                   bool(d.phy_cpl_error & line) == q.error, "wrong actual matched physical token or status");
            if (q.write) {
                ++p.write_acks;
                if (!q.error) {
                    media[q.beat] = slot.bytes; // Store accepted device bytes, not the expected oracle.
                    ++total.commits;
                }
            } else if (slot.client == 0 && q.ordinal == input_slices.size()-1) {
                verify(p.provisional == 64 && p.p0_rsp + 1 == input_slices.size() && !p.source_results,
                       "actual trailer return was not behind all provisional staging");
                ++p.trailer_acks;
                ++total.trailer_acks;
            }
            q.completed = true;
            ++total.phy_returns;
            total.phy_errors += q.error;
            phy[lane].reset();
        }
    }

    void observe_guard_returns() {
        const unsigned fires = d.guard_rsp_valid & d.guard_rsp_ready;
        verify(bool(d.write_rsp_fire) == bool(fires & 2u), "passive write observation diverged from the actual p1 return");
        for (unsigned c = 0; c < 3; ++c) {
            const unsigned line = 1u << c;
            if (!(d.guard_rsp_valid & line)) continue;
            verify(debt[c] && debt[c]->completed, "guard published success before real physical acknowledgment");
            const auto& q = *debt[c];
            verify(d.guard_rsp_tag[c] == q.tag && d.guard_rsp_op[c] == (q.write ? write_op : read_op) &&
                   !(d.guard_rsp_corrected & line) && bool(d.guard_rsp_error & line) == q.error,
                   "guard did not return the exact uncorrected typed owner and status");
            if (c == 0) {
                verify(job && unpack<64>(d.guard_rsp_data[c]) == source_plane(q.beat),
                       "actual decoded source media bytes differ from the independent whole-beat oracle");
            } else if (c == 1) {
                verify(job && p.write_acks == 1 && unpack<64>(d.guard_rsp_data[c]) == Beat{},
                       "actual typed WRITE ACK reported payload or lacked the owned true terminal");
            } else {
                verify(read_job && read_job->requests == 1 && !read_job->responses &&
                       unpack<64>(d.guard_rsp_data[c]) == read_job->expected,
                       "actual independent p2 readback differs from the literal record/sentinel");
                if (!(fires & line)) ++total.p2_hold;
            }
            if (!(fires & line)) continue;
            if (c == 0) { ++p.p0_rsp; ++total.p0_rsp; }
            else if (c == 1) { ++p.p1_rsp; ++total.p1_rsp; }
            else { ++read_job->responses; ++total.p2_rsp; }
            debt[c].reset();
        }
    }

    void observe_guard_requests() {
        const unsigned fires = d.guard_req_valid & d.guard_req_ready;
        verify(bool(d.write_req_fire) == bool(fires & 2u), "passive write observation diverged from actual p1 request");
        for (unsigned c = 0; c < 3; ++c) {
            const unsigned line = 1u << c;
            if (!(d.guard_req_valid & line)) continue;
            const unsigned beat = d.guard_req_beat[c], tag = d.guard_req_tag[c], op = d.guard_req_op[c];
            if (c == 1) {
                verify(job && job->writes() && p.source_accepted && p.source_results == 1 && p.trailer_acks == 1,
                       "p1 WRITE offered before validated source or after failed/preflight source");
                verify(!p.p1_req && op == write_op && beat == job->dst / 64 && tag == total.p1_req &&
                       d.guard_req_strobe[c] == ~std::uint64_t{0} &&
                       unpack<64>(d.guard_req_data[c]) == plain,
                       "p1 did not offer one aligned full-strobe literal record with expected rolling tag");
            } else {
                verify(op == read_op && !d.guard_req_strobe[c] && unpack<64>(d.guard_req_data[c]) == Beat{},
                       "guard READ unexpectedly carries a write payload");
                if (c == 0) {
                    verify(job && job->uses_source() && p.source_commands == 1 && p.p0_req < input_slices.size() &&
                           beat == input_slices[p.p0_req] / 64 && tag == read_tag,
                           "p0 wrong beat/ordinal, unexpected source work, or wrong local tag");
                } else {
                    verify(read_job && !read_job->requests && read_job->beat == beat && read_job->tag == tag,
                           "p2 actual independent READ owner or address differs");
                }
            }
            if (!(fires & line)) continue;
            verify(!debt[c], "client accepted another transaction before its real terminal");
            if (c == 0) {
                debt[c] = Debt{beat, tag, p.p0_req++, false, false};
                ++total.p0_req;
            } else if (c == 1) {
                debt[c] = Debt{beat, tag, 0, true, job->kind == Job::WriteError};
                ++p.p1_req;
                ++total.p1_req;
            } else {
                debt[c] = Debt{beat, tag, 0, false, false};
                ++read_job->requests;
                ++total.p2_req;
            }
        }
    }

    void observe_physical_commands() {
        for (unsigned lane = 0; lane < 2; ++lane) {
            const unsigned line = 1u << lane;
            if (!(d.phy_cmd_valid & d.phy_cmd_ready & line)) continue;
            const unsigned op = d.phy_cmd_op[lane];
            if (op != phy_read_op && op != phy_write_op) continue;
            const unsigned beat = (((Word(d.phy_cmd_row[lane]) * 8 + d.phy_cmd_bank[lane]) * 64 +
                                    d.phy_cmd_col[lane]) * 2) + lane;
            unsigned client = 3, matches = 0;
            for (unsigned c = 0; c < 3; ++c) {
                if (debt[c] && !debt[c]->issued && debt[c]->beat == beat &&
                    debt[c]->write == (op == phy_write_op)) {
                    client = c;
                    ++matches;
                }
            }
            verify(matches == 1 && !phy[lane], "unowned/replayed physical READ/WRITE or a full write had RMW traffic");
            auto& q = *debt[client];
            q.issued = true;
            const bool held = q.write || (client == 0 && q.ordinal == input_slices.size()-1);
            Code data{};
            if (q.write) {
                data = unpack<72>(d.phy_cmd_wcode[lane]);
                verify(data == record_code && p.source_accepted,
                       "actual native SECDED WRITE bytes differ from the independent encoded record");
                ++total.phy_writes;
            } else {
                if (client == 0) {
                    verify(q.ordinal != input_slices.size()-1 || (q.beat == 10 && p.p0_rsp + 1 == input_slices.size()),
                           "final physical checksum did not follow the previous read of that same beat");
                    data = source_code(beat);
                } else {
                    const auto it = media.find(beat);
                    verify(it != media.end(), "gated independent readback reached uncommitted modeled storage");
                    data = it->second;
                }
                ++total.phy_reads;
            }
            ++total.lane[lane];
            phy[lane] = Physical{client, d.phy_cmd_token[lane], held ? 0u : cycles + 2, data};
        }
    }

    void observe_source() {
        if (d.source_cmd_fire) {
            verify(job && job->uses_source() && p.command == 1 && !p.source_commands,
                   "source started early, duplicated or escaped invalid destination preflight");
            ++p.source_commands;
            ++total.source_commands;
        }
        if (d.source_out_fire) {
            verify(job && p.source_commands == 1 && !p.source_results && p.provisional < plain.size() &&
                   d.source_out_data == plain[p.provisional] &&
                   bool(d.source_out_last) == (p.provisional + 1 == plain.size()),
                   "provisional source emitted wrong byte order, count or last");
            ++p.provisional;
            ++total.provisional;
            total.source_last += d.source_out_last;
        }
        if (d.source_rsp_fire) {
            verify(job && job->uses_source() && !p.source_results && p.provisional == 64 &&
                   d.staged_bytes == 64 && p.trailer_acks == 1 &&
                   p.p0_req == input_slices.size() && p.p0_rsp == p.p0_req,
                   "source retired before the checksum-only media completion and all actual staged bytes");
            const bool adler = job->kind == Job::Adler;
            verify(d.source_rsp_status == (adler ? src_decode_error : ok) &&
                   d.source_rsp_zlib_status == (adler ? bad_adler : ok) &&
                   d.source_rsp_raw_error == 0 && d.source_rsp_transferred_bytes == 64 &&
                   !d.source_rsp_source_corrected,
                   "owned source returned wrong success/Adler status, correction, or transferred count");
            p.source_accepted = !adler;
            ++p.source_results;
            ++total.source_results;
        }
    }

    void observe_record() {
        if (!d.rsp_valid) {
            verify(!receipt_held, "held record result disappeared before ready");
            return;
        }
        verify(job && p.command == 1 && !p.result, "record result lacked a live command owner");
        const bool src = job->uses_source(), adler = job->kind == Job::Adler;
        verify(p.source_results == unsigned(src) && p.p1_rsp == unsigned(job->writes()) &&
               p.write_acks == unsigned(job->writes()) && empty_debt(),
               "result offered before trusted source and actual p1 terminal or with outstanding debt");
        verify(d.rsp_tag == job->tag && d.rsp_status == job->status() &&
               bool(d.rsp_source_valid) == src && d.rsp_source_status == (adler ? src_decode_error : ok) &&
               d.rsp_zlib_status == (adler ? bad_adler : ok) && d.rsp_raw_error == 0 &&
               d.rsp_source_transferred_bytes == (src ? 64u : 0u) && !d.rsp_source_corrected &&
               d.rsp_committed_bytes == (job->kind == Job::Good ? 64u : 0u),
               "typed record receipt, source sideband or committed byte credit differs");
        receipt_held = !d.rsp_ready;
        if (receipt_held) { ++total.result_hold; return; }
        ++p.result;
        ++total.results;
        if (!src) ++total.preflight;
        else if (adler) ++total.adler;
        else if (job->kind == Job::Good) ++total.ok;
        else ++total.write_error;
    }

    void tick() {
        verify(cycles < cap, "record test exceeded global cycle watchdog");
        d.clk = 0;
        drive_phy();
        d.eval();
        verify(!d.source_protocol_fault && !d.store_protocol_fault && !d.guard_protocol_fault &&
               !d.phy_protocol_fault && !d.refresh_overdue, "unrelated protocol or refresh fault in the modeled path");
        if (d.cmd_valid && d.cmd_ready) {
            verify(job && !p.command && !d.rsp_valid, "unexpected, repeated, or overlapping record acceptance");
            ++p.command;
            ++total.jobs;
        }
        // Use pre-edge ownership: a write cannot be offered on, or before,
        // the edge that first consumes the true successful source result.
        if (pending_held(0) && p.provisional == 64) {
            verify(!(d.guard_req_valid & 2u) && !d.source_rsp_fire && !d.rsp_valid,
                   "p1 or public result escaped before the actual checksum-only PHY return");
            ++total.trailer_hold;
        }
        if (pending_held(1)) {
            verify(!d.rsp_valid && !(d.guard_rsp_valid & 2u) && !d.write_rsp_fire,
                   "p1 terminal or public record result escaped the held actual WRITE ACK");
            ++total.write_ack_hold;
        }
        observe_record();
        observe_physical_returns();
        observe_guard_returns();
        // The write-request acceptance check deliberately precedes recording
        // a source terminal on this same edge.
        observe_guard_requests();
        observe_physical_commands();
        observe_source();
        d.clk = 1;
        d.eval();
        ++cycles;
    }

    bool receipt_held = false;
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench bench;
        bench.run();
        bench.report();
    } catch (const std::exception& e) {
        std::cerr << "test_de_zlib_guarded_record_commit: " << e.what() << '\n';
        return 1;
    }
    return 0;
}
