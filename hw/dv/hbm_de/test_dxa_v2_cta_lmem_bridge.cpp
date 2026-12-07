// SPDX-License-Identifier: Apache-2.0
#include "Vtb_dxa_v2_cta_lmem_bridge.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <deque>
#include <initializer_list>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>

namespace {
using u32 = std::uint32_t;
constexpr unsigned ncta = 3, rows = 128, row_bytes = 32;
constexpr u32 source_base = 0x100003c1;
constexpr unsigned destination = 60;
constexpr std::array<u32, 5> source = {0x6107bf99, 0xe0214d32, 0x8401cc11, 0x9a5f0023, 0x4dbb25ed};
using Row = std::array<std::uint8_t, row_bytes>;

struct Job {
    unsigned cta, row;
    u32 strobe;
    Row bytes;
    bool expected_error = false;
};

struct Active {
    Job job;
    bool bank_seen = false;
};

struct Sample {
    unsigned lsu_accepted, lsu_responded, tag = 0, mask = 0;
    Row data{};
};

template <typename Wide>
Row from_wide(const Wide& value) {
    Row out{};
    for (unsigned i = 0; i < row_bytes; ++i)
        out[i] = static_cast<std::uint8_t>(value[i / 4] >> (8 * (i % 4)));
    return out;
}

template <typename Wide>
void to_wide(Wide& target, const Row& value) {
    for (unsigned word = 0; word < row_bytes / 4; ++word) {
        target[word] = 0;
        for (unsigned j = 0; j < 4; ++j)
            target[word] |= u32{value[4 * word + j]} << (8 * j);
    }
}

class Bench {
public:
    Bench() {
        dut.clk = 0;
        dut.reset = 1;
        dut.cmd_valid = dut.expect_ready = dut.done_ready = 0;
        dut.raw_mode = dut.raw_valid = dut.commit_allow = 0;
        dut.raw_id = dut.raw_row = dut.raw_strb = 0;
        to_wide(dut.raw_data, Row{});
        dut.gmem_req_ready = dut.gmem_rsp_valid = 0;
        dut.gmem_rsp_data = 0;
        dut.lsu_valid = dut.lsu_write = dut.lsu_row = dut.lsu_tag = dut.lsu_rsp_ready = 0;
        to_wide(dut.lsu_wdata, Row{});
        dut.eval();
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.reset = 0;
        dut.eval();
    }

    void check(bool ok, const char* what) {
        ++checks;
        if (!ok)
            throw std::runtime_error(std::string(what) + " at cycle " + std::to_string(cycles));
    }

    template <typename Condition>
    void wait(Condition predicate, const char* why) {
        for (unsigned n = 0; n < 1000 && !predicate(); ++n)
            tick();
        check(predicate(), why);
    }

    void seed_all() {
        for (unsigned q = 0; q < ncta; ++q) {
            for (unsigned row = 0; row < rows; ++row) {
                auto& line = image[q][row];
                for (unsigned b = 0; b < row_bytes; ++b)
                    line[b] = static_cast<std::uint8_t>((57 * q + 19 * row + 13 * b) ^ 0xa5);
                lsu_request(q, row, true, line);
                ++seed_stores;
            }
        }
    }

    void read_all() {
        for (unsigned q = 0; q < ncta; ++q)
            for (unsigned row = 0; row < rows; ++row)
                read(q, row);
    }

    void read(unsigned q, unsigned row, unsigned hold = 0) {
        const auto tag = lsu_request(q, row, false, {});
        wait([&] { return bool(dut.lsu_rsp_valid & (1u << q)); }, "stock LSU read did not respond");
        while (hold-- > 0) {
            check(dut.lsu_rsp_valid == (1u << q) && dut.lsu_rsp_tag[q] == tag &&
                  from_wide(dut.lsu_rsp_data[q]) == image[q][row], "held stock LSU data differed from SRAM oracle");
            ++lsu_read_hold;
            tick();
        }
        dut.lsu_rsp_ready = 1u << q;
        const auto sample = tick();
        dut.lsu_rsp_ready = 0;
        check(sample.lsu_responded == (1u << q) && sample.tag == tag && sample.mask == 0xf,
              "stock readback lost row request metadata");
        for (unsigned byte = 0; byte < row_bytes; ++byte)
            check(sample.data[byte] == image[q][row][byte], "actual bank readback differs from byte oracle");
        ++readbacks;
    }

    void command() {
        for (unsigned e = 0; e < source.size(); ++e) {
            const unsigned byte = destination + 4 * e;
            for (const unsigned q : {0u, 2u}) {
                Job j{q, byte / row_bytes, 0xfu << (byte % row_bytes), {}};
                for (unsigned b = 0; b < 4; ++b)
                    j.bytes[(byte % row_bytes) + b] = static_cast<std::uint8_t>(source[e] >> (8 * b));
                plan.push_back(j);
            }
        }
        dut.cmd_valid = 1;
        wait([&] { return commands == 1; }, "real DXA did not take descriptor");
        dut.cmd_valid = 0;
        wait([&] { return expect_hold >= 4; }, "expect edge was not demonstrably backpressured");
        dut.expect_ready = 1;
        wait([&] { return expect == 1; }, "real DXA expectation did not handshake");
        wait([&] { return bool(dut.commit_valid); }, "missing first real bank commit");
        check(bank_writes == 1 && landed == 0 && dma_cta[0] == 1 && !dut.done_valid,
              "first terminal row was not held behind the true bank write");
        read(0, 1, 3);
        read(2, 1);
        check(dut.commit_valid && bank_writes == 1 && landed == 0 && !dut.done_valid,
              "held CTA commit allowed early next request or command completion");
        dut.commit_allow = 1;
        wait([&] { return bool(dut.done_valid); }, "real sparse DXA did not reach terminal");
        for (unsigned n = 0; n < 4; ++n)
            tick();
        check(dut.done_valid && landed == 10 && dma_cta == std::array<unsigned, 3>{5, 0, 5},
              "terminal did not follow exactly five real writes on both selected CTAs");
        dut.done_ready = 1;
        tick();
        dut.done_ready = 0;
        check(dones == 1 && commits == 10 && plan.empty() && !active, "real sparse command left row debt");
    }

    void raw(Job job) {
        check(dones == 1 && !active && plan.empty(), "raw diagnostic mode overlapped pending DXA work");
        dut.raw_mode = 1;
        dut.raw_id = job.cta;
        dut.raw_row = job.row;
        dut.raw_strb = job.strobe;
        to_wide(dut.raw_data, job.bytes);
        plan.push_back(job);
        dut.raw_valid = 1;
        dut.commit_allow = 0;
        wait([&] { return active.has_value(); }, "raw CTA request was not accepted");
        dut.raw_valid = 0;
        // Inputs have no transaction after acceptance; the owned row may
        // not follow these newly presented payload bits during the bank wait.
        dut.raw_id = 3;
        dut.raw_row = 255;
        dut.raw_strb = 0;
        to_wide(dut.raw_data, Row{});
        wait([&] { return bool(dut.commit_valid); }, "raw result never became visible");
        for (unsigned n = 0; n < 4; ++n)
            tick();
        dut.commit_allow = 1;
        tick();
        check(!active && plan.empty(), "held raw result did not discharge exactly once");
        dut.commit_allow = 0;
    }

    Sample tick() {
        dut.clk = 0;
        dut.gmem_req_ready = expect != 0 && !gmem && cycles % 3 != 0;
        dut.gmem_rsp_valid = gmem && cycles >= gmem->second;
        dut.gmem_rsp_data = dut.gmem_rsp_valid ? (0xc8b8a89800000000ULL | source[gmem->first]) : 0;
        dut.eval();
        if (dut.cmd_valid && dut.cmd_ready)
            ++commands;
        if (dut.expect_valid) {
            check(dut.expect_tag == 0xa7 && dut.expect_cta_mask == 5 && dut.expect_bytes == 20,
                  "wrong real DXA expectation metadata");
            if (dut.expect_ready)
                ++expect;
            else
                ++expect_hold;
        }
        if (dut.gmem_req_valid) {
            check(expect == 1 && !gmem && gmem_req < source.size() &&
                  dut.gmem_req_addr == source_base + 4 * gmem_req && dut.gmem_req_size == 2,
                  "modeled source request not the next ordinary DXA word");
            if (dut.gmem_req_ready) {
                gmem = std::pair<unsigned, unsigned>{gmem_req++, cycles + 3};
            }
        }
        if (dut.gmem_rsp_valid && dut.gmem_rsp_ready) {
            gmem.reset();
            ++gmem_rsp;
        }
        if (dut.done_valid) {
            check(landed == 10 && gmem_rsp == 5 && !active && dut.done_tag == 0xa7 &&
                  dut.done_cta_mask == 5 && !dut.done_status && !dut.done_codec_status &&
                  dut.done_bytes[0] == 20 && dut.done_bytes[1] == 0 && dut.done_bytes[2] == 20,
                  "DXA done lacked exact committed bytes per selected CTA");
            if (dut.done_ready)
                ++dones;
            else
                ++done_hold;
        }

        // Commit is checked before this edge's bank activity: a success
        // requires the previous selected SRAM edge, never merely admission.
        if (dut.commit_valid) {
            check(active.has_value(), "commit without accepted CTA row");
            const auto& job = active->job;
            check(dut.commit_id == job.cta && bool(dut.commit_error) == job.expected_error &&
                  (job.expected_error ? !active->bank_seen : active->bank_seen),
                  "commit preceded the selected bank write or reported the wrong result");
            if (dut.commit_ready) {
                if (job.expected_error)
                    ++rejected;
                else
                    ++landed;
                ++commits;
                active.reset();
            } else {
                ++commit_hold;
                check(!dut.ingress_ready, "held result unexpectedly released the outstanding row slot");
            }
        }
        const unsigned fire = dut.bank_valid & dut.bank_ready;
        check(dut.bank_fire == fire, "DMA port handshake differed from stock bank fire");
        for (unsigned q = 0; q < ncta; ++q)
            if (!(fire & (1u << q)))
                check(dut.bank_write_mask[q] == 0, "unselected or stalled endpoint wrote SRAM");
        if (dut.bank_valid) {
            check(active && !active->job.expected_error && !active->bank_seen,
                  "unexpected or duplicate data-port offer");
            const auto& job = active->job;
            const unsigned q = job.cta;
            check(dut.bank_valid == (1u << q) && dut.bank_row[q] == job.row &&
                  dut.bank_strb[q] == job.strobe && from_wide(dut.bank_data[q]) == job.bytes,
                  "selected DMA request differs from original unscaled row/data/strobes");
            if (fire) {
                unsigned mask = 0;
                for (unsigned b = 0; b < row_bytes; ++b)
                    if (job.strobe & (u32{1} << b)) {
                        image[q][job.row][b] = job.bytes[b];
                        mask |= 1u << (b / 8);
                        ++written_bytes;
                    }
                check(dut.bank_write_mask[q] == mask, "stock physical bank strobes differ from byte lanes");
                for (unsigned bank = 0; bank < 4; ++bank)
                    bank_wren += (mask >> bank) & 1u;
                active->bank_seen = true;
                ++bank_writes;
                ++dma_cta[q];
            } else {
                ++grant_wait;
                check(!dut.commit_valid, "commit offered while real bank grant stalled");
            }
        }
        if (dut.ingress_valid && dut.ingress_ready) {
            check(!active && !plan.empty(), "unscheduled CTA ingress or duplicate outstanding row");
            const Job job = plan.front();
            plan.pop_front();
            check(dut.ingress_id == job.cta && dut.ingress_row == job.row && dut.ingress_strb == job.strobe &&
                  from_wide(dut.ingress_data) == job.bytes, "real CTA request changed before bridge acceptance");
            active = Active{job};
            ++requests;
        }

        Sample sample{static_cast<unsigned>(dut.lsu_valid & dut.lsu_ready),
                      static_cast<unsigned>(dut.lsu_rsp_valid & dut.lsu_rsp_ready)};
        for (unsigned q = 0; q < ncta; ++q)
            if (sample.lsu_responded & (1u << q)) {
                check(sample.lsu_responded == (1u << q), "overlapped fixture LSU read responses");
                sample.tag = dut.lsu_rsp_tag[q];
                sample.mask = dut.lsu_rsp_mask[q];
                sample.data = from_wide(dut.lsu_rsp_data[q]);
            }
        dut.clk = 1;
        dut.eval();
        ++cycles;
        return sample;
    }

    std::array<unsigned, ncta> dma_cta{};
    unsigned cycles = 0, checks = 0, commands = 0, expect = 0, expect_hold = 0, dones = 0, done_hold = 0;
    unsigned gmem_req = 0, gmem_rsp = 0, requests = 0, bank_writes = 0, bank_wren = 0;
    unsigned written_bytes = 0, commits = 0, landed = 0, rejected = 0, grant_wait = 0, commit_hold = 0;
    unsigned seed_stores = 0, readbacks = 0, lsu_read_hold = 0;

private:
    Vtb_dxa_v2_cta_lmem_bridge dut;
    std::array<std::array<Row, rows>, ncta> image{};
    std::deque<Job> plan;
    std::optional<Active> active;
    std::optional<std::pair<unsigned, unsigned>> gmem;
    unsigned next_tag = 0;

    unsigned lsu_request(unsigned q, unsigned row, bool write, const Row& data) {
        const unsigned bit = 1u << q;
        const unsigned tag = next_tag++ & 0xff;
        dut.lsu_valid = bit;
        dut.lsu_write = write;
        dut.lsu_row = row;
        dut.lsu_tag = tag;
        to_wide(dut.lsu_wdata, data);
        for (unsigned n = 0; n < 100; ++n) {
            const auto sample = tick();
            if (sample.lsu_accepted == bit) {
                dut.lsu_valid = 0;
                return tag;
            }
        }
        check(false, "stock LSU port did not accept request");
        return 0;
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench b;
        b.seed_all();
        b.read_all();
        b.command();
        b.read_all();
        Row pattern{};
        for (unsigned i = 0; i < row_bytes; ++i)
            pattern[i] = static_cast<std::uint8_t>(0xf3 - 7 * i);
        b.raw(Job{1, 127, 0x8101a581u, pattern});
        b.raw(Job{1, 0, 0x80000001u, pattern});
        b.raw(Job{3, 1, 0xffffffffu, pattern, true});
        b.raw(Job{1, 128, 0xffffffffu, pattern, true});
        b.raw(Job{2, 255, 0xffffffffu, pattern, true});
        b.raw(Job{0, 2, 0, pattern, true});
        b.read_all();
        b.check(b.commands == 1 && b.expect == 1 && b.dones == 1 && b.gmem_req == 5 && b.gmem_rsp == 5 &&
                b.requests == 16 && b.commits == 16 && b.landed == 12 && b.rejected == 4 &&
                b.bank_writes == 12 && b.bank_wren == 16 && b.written_bytes == 51 &&
                b.dma_cta == std::array<unsigned, 3>{5, 2, 5} &&
                b.grant_wait >= 12 && b.commit_hold >= 24 && b.done_hold >= 4 &&
                b.seed_stores == 384 && b.readbacks == 1154 && b.lsu_read_hold == 3,
                "wrong exact workload, bank coverage or independent readback accounting");
        std::cout << "PASS dxa_v2_cta_lmem_bridge checks=" << b.checks << " cycles=" << b.cycles
                  << " commands=" << b.commands << " gmem_reads=" << b.gmem_rsp
                  << " row_requests=" << b.requests << " commits=" << b.commits
                  << " rejections=" << b.rejected << " dma_writes=" << b.bank_writes
                  << " physical_bank_writes=" << b.bank_wren << " written_bytes=" << b.written_bytes
                  << " cta0=" << b.dma_cta[0] << " cta1=" << b.dma_cta[1] << " cta2=" << b.dma_cta[2]
                  << " grant_hold=" << b.grant_wait << " commit_hold=" << b.commit_hold
                  << " done_hold=" << b.done_hold << " seed_stores=" << b.seed_stores
                  << " readbacks=" << b.readbacks << " lsu_read_hold=" << b.lsu_read_hold << '\n';
    } catch (const std::exception& e) {
        std::cerr << "test_dxa_v2_cta_lmem_bridge: " << e.what() << '\n';
        return 1;
    }
}
