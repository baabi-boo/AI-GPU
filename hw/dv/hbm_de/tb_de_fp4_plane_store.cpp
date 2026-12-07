// SPDX-License-Identifier: Apache-2.0
#include "VVX_de_fp4_plane_store.h"

#include <algorithm>
#include <array>
#include <charconv>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <map>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
enum Plane { Weight, Scale };
using Bytes = std::vector<uint8_t>;

uint32_t parse(std::string s, int base = 10) {
    uint32_t n = 0;
    const auto result = std::from_chars(s.data(), s.data() + s.size(), n, base);
    if (result.ec != std::errc{} || result.ptr != s.data() + s.size())
        throw std::runtime_error("invalid numerical fixture field");
    return n;
}

Bytes bytes(const std::string& text) {
    if (text == "-") return {};
    if (text.empty() || text.size() % 2) throw std::runtime_error("invalid byte fixture field");
    Bytes out;
    for (size_t i = 0; i < text.size(); i += 2)
        out.push_back(static_cast<uint8_t>(parse(text.substr(i, 2), 16)));
    return out;
}

struct Fixture {
    std::string name;
    uint32_t error, size, blocks;
    Bytes compressed, weights, scales;
};

std::vector<Fixture> load(const char* path) {
    std::ifstream file(path);
    std::vector<Fixture> fixtures;
    for (std::string line; std::getline(file, line);) {
        std::istringstream row(line);
        std::string name, error, extent, blocks, content, golden, extra;
        if (!(row >> name >> error >> extent >> blocks >> content >> golden) || row >> extra)
            throw std::runtime_error("invalid AF4S corpus row");
        Fixture f{name, parse(error), parse(extent), parse(blocks), bytes(content), {}, {}};
        const auto flattened = bytes(golden);
        if (flattened.size() % 17 || flattened.size() / 17 > f.blocks || f.blocks > 65535 || f.error > 3
            || (f.error != 3 && f.size != f.compressed.size())
            || (f.error == 0 && flattened.size() != 17u * f.blocks))
            throw std::runtime_error("inconsistent AF4S corpus fields");
        // The decoder oracle lists interleaved block records. Form the two
        // expected *uncompressed* byte planes independently of RTL offsets.
        for (size_t i = 0; i < flattened.size(); i += 17) {
            f.scales.push_back(flattened[i]);
            f.weights.insert(f.weights.end(), flattened.begin() + i + 1, flattened.begin() + i + 17);
        }
        fixtures.push_back(f);
    }
    if (!file.eof() || file.bad() || fixtures.empty()) throw std::runtime_error("missing or incomplete AF4S corpus");
    return fixtures;
}

struct AddressPlan {
    uint32_t weight_base = 0x0010'1000, scale_base = 0x0080'0103;
    bool invalid_range = false;
    bool alternate_first_completion = false;
    std::optional<std::pair<Plane, unsigned>> failed_write;
};

struct Put {
    uint32_t address;
    uint16_t index;
    bool last;
    std::array<uint8_t, 16> data;
    bool operator==(const Put& p) const {
        return address == p.address && index == p.index && last == p.last && data == p.data;
    }
};

struct Pending {
    Put put;
    unsigned due;
};

class Bench {
public:
    VVX_de_fp4_plane_store d;
    uint64_t cycles = 0, checks = 0, consumed = 0, committed_blocks = 0;
    unsigned jobs = 0, successful = 0, unsuccessful = 0, resets = 0;
    unsigned wait_publish = 0, rsp_stalls = 0, zero_latency = 0;
    std::array<unsigned, 2> stalls{}, completed_ahead{};
    std::string label;

    Bench() {
        d.clk = 0;
        clear_inputs();
        evaluate_reset();
    }

    void require(bool okay, const char* reason) {
        if (!okay) throw std::runtime_error(label + ": " + reason + " at cycle " + std::to_string(cycles));
        ++checks;
    }

    void tick() {
        d.clk = 1;
        d.eval();
        d.clk = 0;
        d.eval();
        ++cycles;
    }

    void transact(const Fixture& f, const AddressPlan& plan = {}, const std::string& title = {}) {
        label = title.empty() ? f.name : title;
        start(f, plan);
        const unsigned error = plan.invalid_range ? 4u : (f.error ? f.error : (plan.failed_write ? 5u : 0u));
        const size_t expected_input = plan.invalid_range || f.error == 3 ? 0 : f.compressed.size();
        size_t expected_puts = plan.invalid_range ? 0 : f.scales.size();
        if (plan.failed_write) expected_puts = std::min(expected_puts, size_t(plan.failed_write->second) + 1);
        size_t input_index = 0;
        std::array<unsigned, 2> offered{}, settled{};
        std::array<std::optional<Put>, 2> held{};
        std::array<std::optional<Pending>, 2> pending{};
        std::map<uint32_t, uint8_t> private_memory;
        bool in_held = false;
        unsigned response_cycles = 0;

        for (unsigned time = 0; time < 1200 + 50 * (f.compressed.size() + f.weights.size()); ++time) {
            if (!in_held && input_index < f.compressed.size() && time % 7 != 2) in_held = true;
            d.in_valid = in_held;
            if (in_held) d.in_data = f.compressed[input_index];

            // Deliberately independent input and destination timing; at
            // block 0 one scenario holds scale until weight has finished,
            // and at block 1 it holds weight until scale has finished.
            std::array<bool, 2> ready{time % 13 >= 5, time % 19 < 9};
            if (plan.alternate_first_completion && offered[Scale] == 0 && settled[Weight] == 0)
                ready[Scale] = false;
            if (plan.alternate_first_completion && offered[Weight] == 1 && settled[Scale] < 2)
                ready[Weight] = false;
            d.weight_wr_ready = ready[Weight];
            d.scale_wr_ready = ready[Scale];
            d.weight_cpl_valid = 0;
            d.scale_cpl_valid = 0;
            d.weight_cpl_error = 0;
            d.scale_cpl_error = 0;
            d.eval();

            const std::array<bool, 2> valid{bool(d.weight_wr_valid), bool(d.scale_wr_valid)};
            const std::array<Put, 2> puts{get(Weight), get(Scale)};
            std::array<bool, 2> immediate{}, completion{}, failed{};
            for (const Plane p : {Weight, Scale}) {
                if (held[p]) require(valid[p] && puts[p] == *held[p], "offered write changed under backpressure");
                if (valid[p]) {
                    check_put(p, puts[p], f, plan, offered[p], expected_puts);
                    if (!ready[p]) ++stalls[p];
                }
                held[p] = valid[p] && !ready[p] ? std::optional<Put>(puts[p]) : std::nullopt;
                immediate[p] = valid[p] && ready[p] && !puts[p].last && time % 3 == unsigned(p);
                completion[p] = immediate[p] || (pending[p] && pending[p]->due <= time);
                if (completion[p] && plan.failed_write) {
                    const auto index = immediate[p] ? puts[p].index : pending[p]->put.index;
                    failed[p] = *plan.failed_write == std::make_pair(p, unsigned(index));
                }
            }
            d.weight_cpl_valid = completion[Weight];
            d.scale_cpl_valid = completion[Scale];
            d.weight_cpl_error = failed[Weight];
            d.scale_cpl_error = failed[Scale];
            d.eval();

            const std::array<bool, 2> cpl_ready{bool(d.weight_cpl_ready), bool(d.scale_cpl_ready)};
            if (input_index == expected_input && (pending[Weight] || pending[Scale])) {
                require(!d.rsp_valid, "result published before terminal staging completion");
                ++wait_publish;
            }
            if (!d.rsp_valid)
                require(d.rsp_blocks == 0 && d.rsp_weight_bytes == 0 && d.rsp_scale_bytes == 0,
                        "provisional plane sizes exposed before result");
            if (d.in_valid && d.in_ready) {
                require(input_index < expected_input, "rejected/trailing descriptor byte admitted");
                ++input_index;
                ++consumed;
                in_held = false;
            }
            for (const Plane p : {Weight, Scale}) {
                if (valid[p] && ready[p]) {
                    require(!pending[p], "new write overtook an in-flight completion");
                    ++offered[p];
                    if (!immediate[p]) pending[p] = Pending{puts[p], time + (puts[p].last ? 23u : (p == Weight ? 4u : 8u))};
                }
                if (completion[p]) {
                    require(cpl_ready[p], "completion not accepted by its matching plane");
                    const Put put = immediate[p] ? puts[p] : pending[p]->put;
                    if (immediate[p]) ++zero_latency;
                    if (offered[p == Weight ? Scale : Weight] <= put.index) ++completed_ahead[p];
                    if (!failed[p]) {
                        for (size_t i = 0; i < (p == Weight ? 16u : 1u); ++i)
                            require(private_memory.emplace(put.address + uint32_t(i), put.data[i]).second,
                                    "duplicate or aliased staging byte");
                    }
                    pending[p].reset();
                    ++settled[p];
                }
            }

            if (d.rsp_valid) {
                require(!d.req_ready && !d.in_ready && !valid[Weight] && !valid[Scale]
                        && !cpl_ready[Weight] && !cpl_ready[Scale], "response was not quiescent");
                require(input_index == expected_input && !pending[Weight] && !pending[Scale]
                        && settled[Weight] == expected_puts && settled[Scale] == expected_puts,
                        "result returned before declared input and both write planes drained");
                require(d.rsp_error == error, "wrong final decode/staging status");
                require(d.rsp_blocks == (error ? 0u : f.blocks)
                        && d.rsp_weight_bytes == (error ? 0u : 16u * f.blocks)
                        && d.rsp_scale_bytes == (error ? 0u : f.blocks), "invalid publication sizes");
                if (response_cycles++ < 5) {
                    ++rsp_stalls;
                    tick();
                    continue;
                }
                if (!error) {
                    require(private_memory.size() == f.weights.size() + f.scales.size(), "plane byte-count mismatch");
                    for (size_t i = 0; i < f.weights.size(); ++i)
                        require(private_memory.at(plan.weight_base + uint32_t(i)) == f.weights[i], "final weight plane differs");
                    for (size_t i = 0; i < f.scales.size(); ++i)
                        require(private_memory.at(plan.scale_base + uint32_t(i)) == f.scales[i], "final scale plane differs");
                    committed_blocks += f.blocks;
                    ++successful;
                } else {
                    ++unsuccessful;
                }
                d.rsp_ready = 1;
                tick();
                clear_inputs();
                d.eval();
                require(d.req_ready && !d.rsp_valid && !d.weight_wr_valid && !d.scale_wr_valid,
                        "transaction did not restore clean idle");
                ++jobs;
                return;
            }
            tick();
        }
        require(false, "bounded frame did not terminate");
    }

    void abort_staged(const Fixture& f) {
        label = "coordinated reset after only weight ingress";
        start(f, {});
        for (auto byte : f.compressed) {
            d.in_valid = 1;
            d.in_data = byte;
            d.eval();
            require(d.in_ready, "raw fixture input failed to drain for reset drive");
            tick();
        }
        d.in_valid = 0;
        d.weight_wr_ready = 1;
        d.eval();
        for (unsigned i = 0; i < 50 && !d.weight_wr_valid; ++i) tick();
        require(d.weight_wr_valid && d.scale_wr_valid, "reset did not reach the staged pair");
        tick();
        require(!d.weight_wr_valid && d.weight_cpl_ready && d.scale_wr_valid && !d.rsp_valid,
                "fixture did not hold one accepted and one unaccepted write");
        evaluate_reset();
        ++resets;
    }

private:
    void clear_inputs() {
        d.req_valid = 0;
        d.in_valid = 0;
        d.rsp_ready = 0;
        d.weight_wr_ready = 0;
        d.scale_wr_ready = 0;
        d.weight_cpl_valid = 0;
        d.scale_cpl_valid = 0;
        d.weight_cpl_error = 0;
        d.scale_cpl_error = 0;
    }

    void evaluate_reset() {
        clear_inputs();
        d.reset = 1;
        d.eval();
        require(!d.req_ready && !d.in_ready && !d.rsp_valid && !d.weight_wr_valid && !d.scale_wr_valid
                && !d.weight_cpl_ready && !d.scale_cpl_ready, "reset permitted an interface handshake");
        tick();
        d.reset = 0;
        d.eval();
        require(d.req_ready && !d.in_ready && !d.rsp_valid && !d.weight_wr_valid && !d.scale_wr_valid,
                "reset retained old transaction state");
    }

    void start(const Fixture& f, const AddressPlan& plan) {
        clear_inputs();
        d.req_valid = 1;
        d.req_input_bytes = f.size;
        d.req_blocks = f.blocks;
        d.req_weight_base = plan.weight_base;
        d.req_scale_base = plan.scale_base;
        d.eval();
        require(d.req_ready, "descriptor start was not accepted");
        tick();
        d.req_valid = 0;
        // Prove offsets use saved descriptor metadata, not the idle bus.
        d.req_weight_base = 0;
        d.req_scale_base = 0;
        d.req_blocks = 0;
        d.req_input_bytes = 0;
    }

    Put get(Plane p) const {
        Put put{};
        if (p == Scale) {
            put = {d.scale_wr_addr, d.scale_wr_index, bool(d.scale_wr_last), {d.scale_wr_data}};
        } else {
            put = {d.weight_wr_addr, d.weight_wr_index, bool(d.weight_wr_last), {}};
            for (unsigned i = 0; i < 16; ++i)
                put.data[i] = static_cast<uint8_t>(d.weight_wr_data[i / 4] >> (8 * (i % 4)));
        }
        return put;
    }

    void check_put(Plane p, const Put& put, const Fixture& f, const AddressPlan& plan,
                   unsigned expected_index, size_t limit) {
        require(expected_index < limit && put.index == expected_index, "unexpected or out-of-order plane block");
        require(put.last == (expected_index + 1 == f.blocks), "last marker did not describe the declared frame");
        if (p == Weight) {
            require(put.address == uint64_t(plan.weight_base) + 16u * expected_index, "weight address/stride mismatch");
            require(std::equal(put.data.begin(), put.data.end(), f.weights.begin() + 16 * expected_index),
                    "weight plane payload mismatch");
        } else {
            require(put.address == uint64_t(plan.scale_base) + expected_index, "scale address/stride mismatch");
            require(put.data[0] == f.scales.at(expected_index), "opaque scale byte mismatch");
        }
    }
};
}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc != 2) throw std::runtime_error("usage: fp4-plane-store AF4S_VECTORS");
        Bench bench;
        const auto fixtures = load(argv[1]);
        auto find = [&](const std::string& label) -> const Fixture& {
            const auto found = std::find_if(fixtures.begin(), fixtures.end(), [&](const Fixture& f) { return f.name == label; });
            if (found == fixtures.end()) throw std::runtime_error("required AF4S fixture missing: " + label);
            return *found;
        };
        for (const auto& f : fixtures) bench.transact(f);
        const auto& mixed = find("gold_mixed_modes");
        const auto& raw = find("gold_raw_full_nibble_domain");
        const auto& sparse = find("gold_sparse_signed_zero");
        const auto& late = find("malformed_second_block_after_provisional_output");
        bench.transact(mixed, {.alternate_first_completion = true}, "both plane orders, independent completion stalls");
        bench.transact(mixed, {.weight_base = 0x700, .scale_base = 0x740}, "touching reserved planes, no padding");
        bench.transact(raw, {.weight_base = 0xffff'fff0, .scale_base = 3}, "last legal full weight word");
        bench.transact(sparse, {.weight_base = 0x300, .scale_base = 0xffff'ffff}, "last legal byte scale");
        bench.transact(mixed, {.weight_base = 0xffff'fff0, .scale_base = 3, .invalid_range = true}, "reject wrapped weight extent");
        bench.transact(mixed, {.weight_base = 0x300, .scale_base = 0xffff'fffe, .invalid_range = true}, "reject wrapped scale extent");
        bench.transact(mixed, {.weight_base = 0x300, .scale_base = 0x33f, .invalid_range = true}, "reject one-byte overlap");
        bench.transact(mixed, {.weight_base = 0x302, .invalid_range = true}, "reject unaligned weight destination");
        bench.transact(mixed, {.failed_write = std::make_pair(Weight, 0u)}, "weight error, drain decoder without more staging");
        bench.transact(mixed, {.failed_write = std::make_pair(Scale, 3u)}, "last scale error, suppress publication");
        bench.transact(late, {.failed_write = std::make_pair(Weight, 0u)}, "late decoder error has status priority");
        bench.abort_staged(raw);
        bench.transact(sparse, {}, "post-reset exact recovery");
        bench.require(bench.stalls[Weight] && bench.stalls[Scale] && bench.completed_ahead[Weight] && bench.completed_ahead[Scale]
                      && bench.wait_publish && bench.zero_latency && bench.resets == 1,
                      "independent plane timing or reset fixture did not run");
        bench.d.final();
        std::cout << "PASS de_fp4_plane_store checks=" << bench.checks << " jobs=" << bench.jobs
                  << " successful=" << bench.successful << " unsuccessful=" << bench.unsuccessful
                  << " blocks=" << bench.committed_blocks << " bytes_consumed=" << bench.consumed
                  << " weight_stalls=" << bench.stalls[Weight] << " scale_stalls=" << bench.stalls[Scale]
                  << " weight_ahead=" << bench.completed_ahead[Weight] << " scale_ahead=" << bench.completed_ahead[Scale]
                  << " ack_wait=" << bench.wait_publish << " zero_latency=" << bench.zero_latency
                  << " response_stalls=" << bench.rsp_stalls << " reset_aborts=" << bench.resets
                  << " cycles=" << bench.cycles << '\n';
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL de_fp4_plane_store: " << e.what() << '\n';
        return 1;
    }
}
