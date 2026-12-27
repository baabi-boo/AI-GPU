// SPDX-License-Identifier: Apache-2.0
// Drive only the public gzip ready/valid interface. The image oracle stays in Python.
#include "VVX_de_gzip.h"

#include <charconv>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <stdexcept>
#include <vector>

namespace {
void need(bool condition, const char* detail) {
    if (!condition)
        throw std::runtime_error(detail);
}

void edge(VVX_de_gzip& dut, bool high) {
    dut.clk = high;
    dut.eval();
    Verilated::timeInc(1);
}

void idle(VVX_de_gzip& dut, bool reset) {
    dut.reset = reset;
    dut.req_valid = 0;
    dut.in_valid = 0;
    dut.out_ready = 1;
    dut.rsp_ready = 1;
    for (unsigned i = 0; i < 4; ++i) {
        edge(dut, false);
        if (!reset)
            need(dut.req_ready && !dut.in_ready && !dut.out_valid && !dut.rsp_valid, "non-idle tail");
        edge(dut, true);
    }
}

void run(VVX_de_gzip& dut, unsigned index, unsigned seed, const std::vector<uint8_t>& member) {
    std::vector<uint8_t> decoded;
    unsigned sent = 0, input_stalls = 0, output_stalls = 0, last_stalls = 0, held = 0;
    unsigned output = 0, last = 0, status = 0, raw = 0;
    bool issued = false, sending = false, blocked = false;
    dut.reset = 0;
    dut.req_input_bytes = unsigned(member.size());
    dut.req_output_bytes = 128;
    for (unsigned cycle = 1; cycle <= 8192; ++cycle) {
        const unsigned phase = cycle + index + seed;
        dut.req_valid = !issued;
        sending = sending || (issued && sent < member.size() && phase % 5 != 0);
        dut.in_valid = sending;
        dut.in_data = sending ? member[sent] : 0;
        dut.out_ready = phase % 7 > 1 && (decoded.size() != 127 || last_stalls >= 7);
        dut.rsp_ready = held >= 11;
        edge(dut, false);

        need(!issued || !dut.req_ready, "request slot reused early");
        if (dut.req_valid && dut.req_ready)
            issued = true;
        if (dut.in_valid && !dut.in_ready)
            ++input_stalls;
        if (dut.in_valid && dut.in_ready) {
            ++sent;
            sending = false;
        }
        if (blocked)
            need(dut.out_valid && dut.out_data == output && dut.out_last == last, "output changed under stall");
        blocked = dut.out_valid && !dut.out_ready;
        if (dut.out_valid) {
            need(issued && decoded.size() < 128 && dut.out_last == (decoded.size() == 127), "wrong LAST");
            output = dut.out_data;
            last = dut.out_last;
            if (blocked) {
                ++output_stalls;
                last_stalls += last;
            } else {
                decoded.push_back(uint8_t(output));
            }
        }
        if (held)
            need(dut.rsp_valid && dut.rsp_status == status && dut.rsp_raw_error == raw, "response changed under stall");
        const bool paid = dut.rsp_valid && dut.rsp_ready;
        if (dut.rsp_valid) {
            need(issued && !dut.out_valid && sent == member.size(), "premature terminal");
            status = dut.rsp_status;
            raw = dut.rsp_raw_error;
            held += !paid;
        }
        edge(dut, true);
        if (paid) {
            need(held == 11, "wrong response hold");
            std::printf("%u %u %u %u %u %u %u %u %u ", index, cycle, sent, input_stalls,
                        output_stalls, last_stalls, held, status, raw);
            if (decoded.empty())
                std::putchar('-');
            for (const auto value : decoded)
                std::printf("%02x", unsigned(value));
            std::putchar('\n');
            idle(dut, false);
            return;
        }
    }
    throw std::runtime_error("member timeout");
}
} // namespace

int main(int argc, char** argv) {
    unsigned count = 0;
    try {
        need(argc == 3, "expected corpus and stall seed");
        unsigned seed = 0;
        const char* end = argv[2] + std::strlen(argv[2]);
        const auto number = std::from_chars(argv[2], end, seed);
        need(number.ec == std::errc() && number.ptr == end, "invalid stall seed");
        std::ifstream file(argv[1], std::ios::binary);
        need(file.is_open(), "cannot open corpus");
        Verilated::commandArgs(argc, argv);
        VVX_de_gzip dut;
        idle(dut, true);
        while (true) {
            const int n = file.get();
            if (n == std::char_traits<char>::eof())
                break;
            need(n >= 20 && n <= 161 && count < 8192, "invalid member length or count");
            std::vector<uint8_t> member(static_cast<size_t>(n));
            file.read(reinterpret_cast<char*>(member.data()), n);
            need(file.gcount() == n, "truncated member");
            run(dut, count, seed, member);
            ++count;
        }
        need(count && !file.bad() && file.eof(), "empty or unreadable corpus");
        dut.final();
        need(std::fflush(stdout) == 0, "cannot publish decoder trace");
        return 0;
    } catch (const std::exception& error) {
        std::fprintf(stderr, "gzip member %u failed: %s\n", count, error.what());
        return 1;
    }
}
