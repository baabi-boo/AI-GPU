// SPDX-License-Identifier: Apache-2.0

#include <charconv>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "VVX_de_top.h"
#include "verilated.h"

using Bytes = std::vector<uint8_t>;

static uint8_t hex_digit(char c) {
    if (c >= '0' && c <= '9')
        return static_cast<uint8_t>(c - '0');
    if (c >= 'a' && c <= 'f')
        return static_cast<uint8_t>(c - 'a' + 10);
    if (c >= 'A' && c <= 'F')
        return static_cast<uint8_t>(c - 'A' + 10);
    throw std::runtime_error("invalid hex digit");
}

static Bytes unhex(const std::string& hex) {
    if (hex == "-")
        return {};
    if (hex.empty() || hex.size() % 2 || hex.size() / 2 > std::numeric_limits<uint32_t>::max())
        throw std::runtime_error("invalid hex field length");
    Bytes result;
    result.reserve(hex.size() / 2);
    for (size_t i = 0; i < hex.size(); i += 2)
        result.push_back(static_cast<uint8_t>((hex_digit(hex[i]) << 4) | hex_digit(hex[i + 1])));
    return result;
}

static uint32_t parse_uint(const std::string& field) {
    uint32_t value = 0;
    const char* end = field.data() + field.size();
    const auto result = std::from_chars(field.data(), end, value);
    if (result.ec != std::errc{} || result.ptr != end)
        throw std::runtime_error("invalid uint32 field");
    return value;
}

struct Fixture {
    std::string name;
    unsigned codec, expected_error;
    uint32_t decoded_size;
    Bytes expected, packed;
};

static std::vector<Fixture> load_tests(const std::string& path) {
    std::ifstream f(path);
    if (!f)
        throw std::runtime_error("cannot open vector corpus: " + path);
    std::vector<Fixture> tests;
    std::string line;
    for (size_t line_number = 1; std::getline(f, line); ++line_number) {
        std::istringstream row(line);
        Fixture test{};
        std::string codec, error, length, plain, packed, extra;
        try {
            if (!(row >> test.name >> codec >> error >> length >> plain >> packed) || (row >> extra))
                throw std::runtime_error("expected exactly six fixture fields");
            test.codec = parse_uint(codec);
            test.expected_error = parse_uint(error);
            test.decoded_size = parse_uint(length);
            if (test.codec >= 4 || test.expected_error > 4)
                throw std::runtime_error("codec or expected status outside the ABI");
            test.expected = unhex(plain);
            test.packed = unhex(packed);
            if (test.expected.size() > test.decoded_size ||
                (test.expected_error == 0 && test.expected.size() != test.decoded_size))
                throw std::runtime_error("decoded expectation disagrees with descriptor length");
        } catch (const std::exception& e) {
            throw std::runtime_error("invalid fixture at line " + std::to_string(line_number) +
                                     ": " + e.what());
        }
        tests.push_back(std::move(test));
    }
    if (!f.eof() || f.bad() || tests.empty())
        throw std::runtime_error("invalid vector corpus: " + path);
    return tests;
}

class Driver {
public:
    VVX_de_top dut;
    uint64_t ticks = 0;
    uint64_t checks = 0;
    uint64_t accepted_bytes = 0;
    uint64_t out_stalls = 0;

    Driver() {
        dut.clk = 0;
        dut.req_valid = 0;
        dut.in_valid = 0;
        dut.out_ready = 0;
        dut.rsp_ready = 0;
        reset();
    }

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++ticks;
    }

    void reset() {
        dut.reset = 1;
        dut.eval();
        tick();
        dut.reset = 0;
        dut.eval();
    }

    void require(bool ok, const Fixture& f, const std::string& reason) {
        if (!ok)
            throw std::runtime_error(f.name + " @cycle " + std::to_string(ticks) + ": " + reason);
        ++checks;
    }

    void begin(const Fixture& f) {
        require(dut.req_ready, f, "descriptor not ready");
        dut.req_valid = 1;
        dut.req_codec = f.codec;
        dut.req_input_bytes = static_cast<uint32_t>(f.packed.size());
        dut.req_output_bytes = f.decoded_size;
        dut.eval();
        tick();
        dut.req_valid = 0;
        dut.eval();
        require(!dut.req_ready, f, "opened a second descriptor");
    }

    void run(const Fixture& f, uint32_t seed) {
        begin(f);
        size_t src = 0, dst = 0;
        bool holding_in = false;
        bool held_out = false;
        uint8_t held_byte = 0;
        bool held_last = false;
        unsigned held_rsp_cycles = 0;
        uint8_t held_status = 0;
        const uint64_t timeout = 4000 + (f.expected.size() + f.packed.size()) * 70;
        for (uint64_t cyc = 0; cyc < timeout; ++cyc) {
            // Deterministic producer gaps and sustained consumer stalls,
            // preserving valid and the data byte until each handshake.
            seed ^= seed << 13;
            seed ^= seed >> 17;
            seed ^= seed << 5;
            if (!holding_in && src < f.packed.size() && (seed & 3) != 0)
                holding_in = true;
            dut.in_valid = holding_in;
            dut.in_data = holding_in ? f.packed[src] : 0;
            dut.out_ready = ((seed >> 6) & 3) != 0 && (cyc % 29 >= 8);
            dut.rsp_ready = held_rsp_cycles >= 5;
            dut.eval();

            if (held_out) {
                require(dut.out_valid && dut.out_data == held_byte &&
                        static_cast<bool>(dut.out_last) == held_last, f, "unstable stalled output");
            }
            held_out = dut.out_valid && !dut.out_ready;
            if (held_out) {
                ++out_stalls;
                held_byte = dut.out_data;
                held_last = dut.out_last;
            }
            if (dut.in_ready && dut.in_valid) {
                require(src < f.packed.size(), f, "read past declared input");
                ++src;
                holding_in = false;
            }
            if (dut.out_valid && dut.out_ready) {
                require(dst < f.expected.size(), f, "extra output at index " + std::to_string(dst));
                require(dut.out_data == f.expected[dst], f, "output byte mismatch at " + std::to_string(dst));
                ++dst;
                ++accepted_bytes;
                require(static_cast<bool>(dut.out_last) == (dst == f.decoded_size), f, "wrong last flag");
            }

            const bool response = dut.rsp_ready && dut.rsp_valid;
            if (dut.rsp_valid) {
                require(src == f.packed.size(), f, "completion before exact input drain");
                require(!dut.out_valid, f, "data pending with completion");
                require(dst == f.expected.size(), f, "missing output, got " + std::to_string(dst));
                require(dut.rsp_error == f.expected_error, f, "wrong error status, got " + std::to_string(dut.rsp_error));
                require(!dut.req_ready, f, "request accepted before response retired");
                if (held_rsp_cycles == 0)
                    held_status = dut.rsp_error;
                else
                    require(dut.rsp_error == held_status, f, "unstable stalled response");
                ++held_rsp_cycles;
            } else {
                require(held_rsp_cycles == 0, f, "stalled response disappeared");
            }
            tick();
            if (response) {
                dut.in_valid = 0;
                dut.rsp_ready = 0;
                dut.out_ready = 0;
                dut.eval();
                require(dut.req_ready, f, "descriptor did not retire");
                return;
            }
        }
        throw std::runtime_error(f.name + ": transaction watchdog expired, input=" +
                                 std::to_string(src) + " output=" + std::to_string(dst));
    }

    void abort_pending_output() {
        const Fixture aborted{"reset_with_backpressure", 0, 0, 5, {},
                              {0x50, 's', 't', 'a', 'l', 'e'}};
        begin(aborted);
        size_t src = 0;
        dut.out_ready = 0;
        for (unsigned i = 0; i < 80; ++i) {
            dut.in_valid = src < aborted.packed.size();
            dut.in_data = dut.in_valid ? aborted.packed[src] : 0;
            dut.eval();
            if (dut.out_valid) {
                reset();
                dut.in_valid = 0;
                dut.eval();
                require(dut.req_ready && !dut.out_valid && !dut.rsp_valid, aborted,
                        "reset left stale job or output");
                return;
            }
            if (dut.in_valid && dut.in_ready)
                ++src;
            tick();
        }
        throw std::runtime_error("failed to create backpressured reset case");
    }
};

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        if (argc != 2)
            throw std::runtime_error("usage: tb_de_stream CORPUS.txt");
        auto fixtures = load_tests(argv[1]);
        Driver driver;
        // Reset while an actual output byte cannot be accepted.
        driver.abort_pending_output();
        unsigned valid = 0, malformed = 0;
        unsigned codec_cases[4] = {};
        uint32_t seed = 0x9b0786d1;
        for (const auto& f : fixtures) {
            driver.run(f, seed);
            seed = seed * 1664525u + 1013904223u;
            ++codec_cases[f.codec];
            f.expected_error == 0 ? ++valid : ++malformed;
        }
        driver.dut.final();
        if (!driver.out_stalls || !valid || !malformed)
            throw std::runtime_error("corpus did not reach required coverage");
        std::cout << "DE corpus: good=" << valid << " error=" << malformed
                  << " LZ4=" << codec_cases[0] << " Snappy=" << codec_cases[1]
                  << " Deflate=" << codec_cases[2] << " unsupported=" << codec_cases[3]
                  << " decoded_checked=" << driver.accepted_bytes << " output_stalls=" << driver.out_stalls
                  << " cycles=" << driver.ticks << '\n';
        std::cout << "CHECKS_PASSED=" << driver.checks << " CHECKS_FAILED=0 SVA_FAILURES=0\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "tb_de_stream: " << e.what() << '\n';
        return 1;
    }
}
