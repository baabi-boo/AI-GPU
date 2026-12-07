// SPDX-License-Identifier: Apache-2.0

#include "VVX_de_fp4_sparse.h"
#include "verilated.h"

#include <array>
#include <charconv>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <limits>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
using Bytes = std::vector<uint8_t>;
constexpr unsigned block_bytes = 17;

uint32_t number(const std::string& s) {
    uint32_t n = 0;
    const char* end = s.data() + s.size();
    const auto p = std::from_chars(s.data(), end, n);
    if (p.ec != std::errc{} || p.ptr != end)
        throw std::runtime_error("noncanonical or overflowing integer field");
    return n;
}

Bytes parse_hex(const std::string& s) {
    if (s == "-") return {};
    if (s.empty() || s.size() % 2 != 0)
        throw std::runtime_error("invalid hex field length");
    Bytes out;
    out.reserve(s.size() / 2);
    for (size_t i = 0; i < s.size(); i += 2) {
        unsigned value = 0;
        const auto p = std::from_chars(s.data() + i, s.data() + i + 2, value, 16);
        if (p.ec != std::errc{} || p.ptr != s.data() + i + 2 || value > 255)
            throw std::runtime_error("invalid byte field");
        out.push_back(static_cast<uint8_t>(value));
    }
    return out;
}

struct Fixture {
    std::string name;
    unsigned error;
    uint32_t input_size;
    unsigned blocks;
    Bytes compressed;
    Bytes expected;
};

std::vector<Fixture> load(const char* path) {
    std::ifstream stream(path);
    if (!stream)
        throw std::runtime_error("could not open AF4S vectors");
    std::vector<Fixture> cases;
    std::string line;
    for (unsigned i = 1; std::getline(stream, line); ++i) {
        std::istringstream row(line);
        Fixture t{};
        std::string error, extent, blocks, bytes, golden, extra;
        try {
            if (!(row >> t.name >> error >> extent >> blocks >> bytes >> golden) || row >> extra)
                throw std::runtime_error("need six complete fields");
            t.error = number(error);
            t.input_size = number(extent);
            t.blocks = number(blocks);
            t.compressed = parse_hex(bytes);
            t.expected = parse_hex(golden);
            if (t.blocks > std::numeric_limits<uint16_t>::max() || t.error > 3 ||
                t.expected.size() % block_bytes != 0 || t.expected.size() / block_bytes > t.blocks)
                throw std::runtime_error("fixture is inconsistent with the AF4S descriptor");
            if (t.error != 3 && t.compressed.size() != t.input_size)
                throw std::runtime_error("test input must supply admitted descriptor bytes");
            if ((t.error == 0 && t.expected.size() / block_bytes != t.blocks) ||
                (t.error == 3 && !t.expected.empty()))
                throw std::runtime_error("error expectation contradicts output count");
        } catch (const std::exception& e) {
            throw std::runtime_error("invalid fixture at line " + std::to_string(i) + ": " + e.what());
        }
        cases.push_back(std::move(t));
    }
    if (!stream.eof() || stream.bad() || cases.empty())
        throw std::runtime_error("missing or corrupted AF4S fixture set");
    return cases;
}

struct Block {
    std::array<uint8_t, 16> weights{};
    uint8_t scale;
    unsigned index;
    bool last;
    bool operator==(const Block& b) const {
        return weights == b.weights && scale == b.scale && index == b.index && last == b.last;
    }
};

class Bench {
public:
    VVX_de_fp4_sparse d;
    unsigned jobs = 0, valid_jobs = 0, failed_jobs = 0, blocks = 0, reset_aborts = 0;
    uint64_t cycles = 0, checks = 0, bytes = 0, block_stalls = 0, rsp_stalls = 0;
    std::string label = "initial reset";

    Bench() {
        d.clk = 0;
        d.req_valid = 0;
        d.in_valid = 0;
        d.block_ready = 0;
        d.rsp_ready = 0;
        reset();
    }

    void require(bool ok, const char* diagnostic) {
        if (!ok)
            throw std::runtime_error(label + ": " + diagnostic + " at cycle " + std::to_string(cycles));
        ++checks;
    }

    void tick() {
        d.clk = 1;
        d.eval();
        d.clk = 0;
        d.eval();
        ++cycles;
    }

    void reset() {
        d.reset = 1;
        d.req_valid = 0;
        d.in_valid = 0;
        d.rsp_ready = 0;
        d.block_ready = 0;
        d.eval();
        require(!d.req_ready && !d.in_ready && !d.block_valid && !d.rsp_valid,
                "reset permitted an interface handshake");
        tick();
        d.reset = 0;
        d.eval();
        require(d.req_ready && !d.block_valid && !d.rsp_valid, "reset retained old state");
    }

    void start(const Fixture& f) {
        label = f.name;
        require(d.req_ready && !d.block_valid && !d.rsp_valid, "previous descriptor still active");
        d.req_input_bytes = f.input_size;
        d.req_blocks = f.blocks;
        d.req_valid = 1;
        d.eval();
        tick();
        d.req_valid = 0;
        d.req_input_bytes = 0;
        d.req_blocks = 0;
        d.eval();
    }

    Block block() const {
        Block b{{}, d.block_scale, d.block_index, static_cast<bool>(d.block_last)};
        for (unsigned i = 0; i < 16; ++i)
            b.weights[i] = static_cast<uint8_t>(d.block_weights[i / 4] >> (8 * (i % 4)));
        return b;
    }

    void transact(const Fixture& f, uint32_t rng) {
        start(f);
        size_t input_index = 0, output_index = 0;
        bool held_input = false;
        std::optional<Block> held_block;
        std::optional<unsigned> held_error;
        unsigned waiting_for_response = 0;
        const size_t expected_input_bytes = f.error == 3 ? 0 : f.compressed.size();
        const size_t expected_blocks = f.expected.size() / block_bytes;
        const size_t limit = 1200 + 65 * (f.expected.size() + f.compressed.size());
        for (size_t cyc = 0; cyc < limit; ++cyc) {
            rng ^= rng << 13;
            rng ^= rng >> 17;
            rng ^= rng << 5;
            if (!held_input && input_index < f.compressed.size() && ((rng & 3) != 0 || cyc == 0))
                held_input = true;
            d.in_valid = held_input;
            d.in_data = held_input ? f.compressed[input_index] : 0;
            d.block_ready = ((rng >> 7) & 3) != 0 && cyc % 29 >= 9;
            d.rsp_ready = waiting_for_response >= 5;
            d.eval();
            require(!d.req_ready, "accepted another descriptor before response");

            if (held_block)
                require(d.block_valid && block() == *held_block, "held weight block changed before acceptance");
            if (held_error)
                require(d.rsp_valid && d.rsp_error == *held_error, "held response changed before acceptance");
            if (f.error == 3)
                require(!d.in_ready, "invalid descriptor admitted a byte");

            if (held_input && d.in_ready) {
                require(input_index < expected_input_bytes, "consumed bytes outside the descriptor");
                ++input_index;
                ++bytes;
                held_input = false;
            }

            held_block.reset();
            if (d.block_valid) {
                const auto out = block();
                require(output_index < expected_blocks, "unexpected output block");
                require(out.index == output_index && out.last == (output_index + 1 == f.blocks),
                        "invalid block index or last");
                const size_t offset = block_bytes * output_index;
                require(out.scale == f.expected[offset], "scale was changed");
                for (unsigned i = 0; i < out.weights.size(); ++i)
                    require(out.weights[i] == f.expected[offset + 1 + i], "weight payload mismatch");
                if (d.block_ready) {
                    ++output_index;
                    ++blocks;
                } else {
                    held_block = out;
                    ++block_stalls;
                }
            }

            const bool response_fired = d.rsp_valid && d.rsp_ready;
            if (d.rsp_valid) {
                require(input_index == expected_input_bytes, "response before advertised input was consumed");
                require(output_index == expected_blocks && !d.block_valid, "response before expected output retirement");
                require(d.rsp_error == f.error, "wrong AF4S response status");
                held_error = d.rsp_error;
                if (!d.rsp_ready) ++rsp_stalls;
                ++waiting_for_response;
            }
            tick();
            if (response_fired) {
                d.in_valid = 0;
                d.block_ready = 0;
                d.rsp_ready = 0;
                d.eval();
                require(d.req_ready && !d.rsp_valid && !d.block_valid, "terminal response did not retire");
                ++jobs;
                if (f.error == 0) ++valid_jobs;
                else ++failed_jobs;
                return;
            }
        }
        throw std::runtime_error(f.name + ": transaction exceeded bounded watchdog (" +
                                 std::to_string(input_index) + " input bytes, " +
                                 std::to_string(output_index) + " output blocks)");
    }

    void abort_after_header() {
        Fixture f{"reset_with_abandoned_source", 0, 10, 1, {'A', 'F'}, {}};
        start(f);
        unsigned i = 0;
        for (unsigned cyc = 0; cyc < 10; ++cyc) {
            d.in_valid = i < f.compressed.size();
            d.in_data = d.in_valid ? f.compressed[i] : 0;
            d.eval();
            if (d.in_ready && d.in_valid) ++i;
            tick();
        }
        require(i == 2 && d.in_ready && !d.block_valid && !d.rsp_valid,
                "reset did not reach an incomplete source transaction");
        reset();
        ++reset_aborts;
    }

    void abort_held_block() {
        Fixture f{"reset_with_held_output", 0, 10, 1, {'A', 'F', '4', 'S', 1, 0, 1, 0, 2, 0x5a}, {}};
        start(f);
        unsigned i = 0;
        d.block_ready = 0;
        for (unsigned cyc = 0; cyc < 30; ++cyc) {
            d.in_valid = i < f.compressed.size();
            d.in_data = d.in_valid ? f.compressed[i] : 0;
            d.eval();
            if (d.block_valid) {
                tick();
                require(d.block_valid && d.block_scale == 0x5a && d.block_last,
                        "reset did not reach an actual stalled block");
                reset();
                ++reset_aborts;
                return;
            }
            if (d.in_ready && d.in_valid) ++i;
            tick();
        }
        throw std::runtime_error("test could not reach held block prior to reset");
    }
};

} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        if (argc != 2) throw std::runtime_error("usage: tb_de_fp4_sparse PATH_TO_VECTORS");
        const auto fixtures = load(argv[1]);
        Bench b;
        b.abort_after_header();
        b.abort_held_block();
        uint32_t rng = 0x31534641;
        for (const auto& f : fixtures) {
            b.transact(f, rng);
            rng = rng * 1664525u + 1013904223u;
        }
        b.d.final();
        std::cout << "PASS de_fp4_sparse checks=" << b.checks << " jobs=" << b.jobs
                  << " valid_jobs=" << b.valid_jobs << " failed_jobs=" << b.failed_jobs
                  << " checked_blocks=" << b.blocks << " bytes_consumed=" << b.bytes
                  << " block_stalls=" << b.block_stalls << " response_stalls=" << b.rsp_stalls
                  << " reset_aborts=" << b.reset_aborts << " cycles=" << b.cycles << '\n';
    } catch (const std::exception& e) {
        std::cerr << "tb_de_fp4_sparse: " << e.what() << '\n';
        return 1;
    }
}
