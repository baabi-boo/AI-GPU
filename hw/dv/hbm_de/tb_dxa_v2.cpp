// SPDX-License-Identifier: Apache-2.0

#include "VVX_dxa_v2_top.h"
#include "verilated.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <map>
#include <optional>
#include <random>
#include <stdexcept>
#include <string>
#include <tuple>
#include <vector>

namespace {
constexpr unsigned kDimBits = 16;
constexpr unsigned kAddressBits = 32;
constexpr unsigned kLmemBits = 12;
constexpr unsigned kCountBits = kLmemBits + 1;
constexpr unsigned kNcta = 5;

enum Status { kOk, kBadDescriptor, kAddressOverflow, kReadError, kWriteError, kCodecError, kLengthError };

using U5 = std::array<uint32_t, 5>;
using I5 = std::array<int32_t, 5>;

struct Descriptor {
    unsigned rank = 1;
    unsigned elem_log2 = 0;
    uint32_t source = 0x100;
    unsigned destination = 0x100;
    U5 shape{1, 1, 1, 1, 1};
    U5 extent{1, 1, 1, 1, 1};
    I5 origin{};
    U5 strides{1, 8, 64, 512, 4096};
    unsigned mask = 1;
    std::optional<unsigned> expected;
    uint64_t fill = 0x77665544332211ee;
    unsigned swizzle = 0;
    bool im2col = false;
    unsigned batch = 0;
    std::array<unsigned, 2> step{1, 1};
    std::array<unsigned, 2> dilation{1, 1};
    std::array<unsigned, 2> pad{};
    std::optional<unsigned> codec;
    std::vector<uint8_t> compressed;

    unsigned tile_bytes() const {
        uint64_t total = 1u << elem_log2;
        for (unsigned d = 0; d < std::min(rank, 5u); ++d) {
            total *= extent[d];
        }
        return static_cast<unsigned>(total);
    }
};

struct Read {
    uint32_t address;
    unsigned bytes;
    bool operator==(const Read&) const = default;
};

struct Write {
    unsigned cta;
    unsigned address;
    unsigned bytes;
    uint64_t data;
    bool operator==(const Write&) const = default;
};

struct Run {
    unsigned arms = 0;
    unsigned status = 0;
    unsigned codec_status = 0;
    std::array<unsigned, kNcta> counts{};
    std::vector<Read> reads;
    std::vector<Write> writes;
};

struct Faults {
    std::optional<std::size_t> read;
    std::optional<std::size_t> write;
};

template<class Wide, class Vector>
void pack(Wide& target, const Vector& fields, unsigned width) {
    for (unsigned word = 0; word < (fields.size() * width + 31) / 32; ++word) {
        target[word] = 0;
    }
    for (unsigned field = 0; field < fields.size(); ++field) {
        const auto value = static_cast<uint64_t>(fields[field]);
        for (unsigned bit = 0; bit < width; ++bit) {
            const unsigned offset = field * width + bit;
            target[offset / 32] |= static_cast<uint32_t>((value >> bit) & 1) << (offset % 32);
        }
    }
}

template<class Wide>
unsigned unpack(const Wide& source, unsigned offset, unsigned width) {
    unsigned result = 0;
    for (unsigned bit = 0; bit < width; ++bit) {
        result |= ((source[(offset + bit) / 32] >> ((offset + bit) % 32)) & 1u) << bit;
    }
    return result;
}

uint8_t memory_byte(uint32_t addr) {
    return ((addr * 29u) ^ (addr >> 7) ^ 0xa3u) & 255u;
}

uint64_t mask_for(unsigned bytes) {
    return bytes == 8 ? std::numeric_limits<uint64_t>::max() : (uint64_t{1} << (8 * bytes)) - 1;
}

uint64_t memory_value(uint32_t addr, unsigned bytes) {
    uint64_t value = 0;
    for (unsigned i = 0; i < bytes; ++i) {
        value |= uint64_t{memory_byte(addr + i)} << (8 * i);
    }
    return value;
}

class Bench {
public:
    Bench() {
        dut_.reset = 1;
        dut_.cmd_valid = 0;
        dut_.expect_ready = 0;
        dut_.gmem_req_ready = 0;
        dut_.gmem_rsp_valid = 0;
        dut_.lmem_req_ready = 0;
        dut_.lmem_rsp_valid = 0;
        dut_.done_ready = 0;
        clock();
        clock();
        dut_.reset = 0;
        dut_.clk = 0;
        dut_.eval();
    }

    void check(bool good, const std::string& label) {
        if (!good) {
            throw std::runtime_error(current_ + ": " + label);
        }
        ++checks_;
    }

    Run execute(const std::string& label, const Descriptor& job, Faults faults = {}) {
        current_ = label;
        ++cases_;
        const uint8_t tag = next_tag_++;
        const unsigned expected = job.expected.value_or(job.tile_bytes());
        dut_.cmd_valid = 1;
        dut_.cmd_tag = tag;
        dut_.cmd_rank = job.rank;
        dut_.cmd_elem_log2 = job.elem_log2;
        dut_.cmd_source_base = job.source;
        dut_.cmd_lmem_base = job.destination;
        pack(dut_.cmd_shape, job.shape, kDimBits);
        pack(dut_.cmd_extent, job.extent, kDimBits);
        pack(dut_.cmd_origin, job.origin, kDimBits + 1);
        pack(dut_.cmd_strides, job.strides, kAddressBits);
        dut_.cmd_cta_mask = job.mask;
        dut_.cmd_expected_bytes = expected;
        dut_.cmd_oob_fill = job.fill;
        dut_.cmd_swizzle = job.swizzle;
        dut_.cmd_im2col = job.im2col;
        dut_.cmd_batch = job.batch;
        dut_.cmd_step = (job.step[1] << kDimBits) | job.step[0];
        dut_.cmd_dilation = (job.dilation[1] << kDimBits) | job.dilation[0];
        dut_.cmd_pad = (job.pad[1] << kDimBits) | job.pad[0];
        dut_.cmd_decompress = job.codec.has_value();
        dut_.cmd_codec = job.codec.value_or(0);
        dut_.cmd_input_bytes = job.compressed.size();

        struct MemoryReply {
            uint64_t data;
            bool bad;
            unsigned cycle;
        };
        struct WriteReply {
            Write payload;
            bool bad;
            unsigned cycle;
        };

        std::optional<MemoryReply> read_back;
        std::optional<WriteReply> write_back;
        unsigned write_attempts = 0;
        unsigned done_wait = 0;
        Run result;

        for (unsigned cycle = 0; cycle < 160000; ++cycle) {
            dut_.expect_ready = cycle > 15 && allow();
            dut_.gmem_req_ready = allow();
            dut_.lmem_req_ready = allow();
            dut_.done_ready = done_wait >= 4 && allow();
            dut_.gmem_rsp_valid = read_back && cycle >= read_back->cycle;
            dut_.gmem_rsp_data = read_back ? read_back->data : 0;
            dut_.gmem_rsp_error = read_back && read_back->bad;
            dut_.lmem_rsp_valid = write_back && cycle >= write_back->cycle;
            dut_.lmem_rsp_error = write_back && write_back->bad;
            dut_.clk = 0;
            dut_.eval();
            const bool cmd_fire = dut_.cmd_valid && dut_.cmd_ready;
            const bool done_fire = dut_.done_valid && dut_.done_ready;

            if (dut_.expect_valid && dut_.expect_ready) {
                check(result.arms++ == 0, "duplicate barrier arm");
                check(dut_.expect_tag == tag && dut_.expect_cta_mask == job.mask
                      && dut_.expect_bytes == expected, "incorrect barrier arm");
            }
            if (dut_.gmem_req_valid && dut_.gmem_req_ready) {
                check(result.arms == 1 && !read_back, "read without arm or before previous response");
                Read read{dut_.gmem_req_addr, 1u << dut_.gmem_req_size};
                const bool error = faults.read == std::optional<std::size_t>(result.reads.size());
                uint64_t value = memory_value(read.address, read.bytes);
                if (job.codec) {
                    check(read.address >= job.source
                          && uint64_t{read.address} + read.bytes <= uint64_t{job.source} + job.compressed.size(),
                          "compressed input over-read");
                    check((read.address & (read.bytes - 1)) == 0, "misaligned compressed fetch");
                    value = 0;
                    for (unsigned i = 0; i < read.bytes; ++i) {
                        value |= uint64_t{job.compressed[read.address - job.source + i]} << (8 * i);
                    }
                }
                read_back = MemoryReply{value, error, cycle + latency()};
                result.reads.push_back(read);
            }
            if (dut_.gmem_rsp_valid && dut_.gmem_rsp_ready) {
                read_back.reset();
            }
            if (dut_.lmem_req_valid && dut_.lmem_req_ready) {
                check(result.arms == 1 && !write_back, "write without arm or before previous commit");
                const unsigned bytes = 1u << dut_.lmem_req_size;
                Write write{dut_.lmem_req_cta, dut_.lmem_req_addr, bytes, dut_.lmem_req_data & mask_for(bytes)};
                check(write.cta < kNcta && ((job.mask >> write.cta) & 1u), "write to an unselected CTA");
                check(write.address + write.bytes <= (1u << kLmemBits), "write outside local memory");
                const bool error = faults.write == std::optional<std::size_t>(write_attempts++);
                write_back = WriteReply{write, error, cycle + latency()};
            }
            if (dut_.lmem_rsp_valid && dut_.lmem_rsp_ready) {
                if (!write_back->bad) {
                    result.writes.push_back(write_back->payload);
                }
                write_back.reset();
            }
            if (dut_.done_valid) {
                ++done_wait;
                check(!read_back && !write_back, "completion before outstanding request retired");
                check(dut_.done_tag == tag && dut_.done_cta_mask == job.mask, "wrong completion ownership");
            }
            if (done_fire) {
                result.status = dut_.done_status;
                result.codec_status = dut_.done_codec_status;
                std::array<unsigned, kNcta> from_commits{};
                for (const auto& w : result.writes) {
                    from_commits[w.cta] += w.bytes;
                }
                for (unsigned cta = 0; cta < kNcta; ++cta) {
                    result.counts[cta] = unpack(dut_.done_bytes, cta * kCountBits, kCountBits);
                }
                check(result.counts == from_commits, "barrier counted writes not committed by LMEM");
                dut_.clk = 1;
                dut_.eval();
                return result;
            }
            dut_.clk = 1;
            dut_.eval();
            if (cmd_fire) {
                dut_.cmd_valid = 0;
                dut_.cmd_tag ^= 255;
                dut_.cmd_rank = 0;
                dut_.cmd_cta_mask = 0;
            }
        }
        throw std::runtime_error(current_ + ": transfer timed out");
    }

    unsigned cases() const {
        return cases_;
    }

    unsigned checks() const {
        return checks_;
    }

private:
    bool allow() {
        return (random_() & 3u) != 0;
    }

    unsigned latency() {
        return 1 + random_() % 9;
    }

    void clock() {
        dut_.clk = 0;
        dut_.eval();
        dut_.clk = 1;
        dut_.eval();
    }

    VVX_dxa_v2_top dut_;
    std::mt19937 random_{0x5da6a15};
    unsigned checks_ = 0;
    unsigned cases_ = 0;
    uint8_t next_tag_ = 1;
    std::string current_;
};

unsigned destination_at(const Descriptor& job, unsigned ordinal) {
    const unsigned byte = ordinal << job.elem_log2;
    if (job.swizzle == 0) {
        return job.destination + byte;
    }
    const unsigned groups = 1u << job.swizzle;
    const unsigned row_bytes = 16u * groups;
    const unsigned row = byte / row_bytes;
    const unsigned group = (byte % row_bytes) / 16u;
    return job.destination + row * row_bytes + 16u * (group ^ (row % groups)) + byte % 16u;
}

void expect_write(std::vector<Write>& writes, const Descriptor& job, unsigned ordinal, uint64_t data) {
    const unsigned bytes = 1u << job.elem_log2;
    for (unsigned cta = 0; cta < kNcta; ++cta) {
        if ((job.mask >> cta) & 1u) {
            writes.push_back(Write{cta, destination_at(job, ordinal), bytes, data & mask_for(bytes)});
        }
    }
}

std::pair<std::vector<Read>, std::vector<Write>> tensor_oracle(const Descriptor& job) {
    std::vector<Read> reads;
    std::vector<Write> writes;
    const unsigned bytes = 1u << job.elem_log2;
    for (unsigned ordinal = 0; ordinal < job.tile_bytes() / bytes; ++ordinal) {
        unsigned value = ordinal;
        std::array<int64_t, 5> point{};
        for (unsigned axis = 0; axis < job.rank; ++axis) {
            point[axis] = int64_t{job.origin[axis]} + value % job.extent[axis];
            value /= job.extent[axis];
        }
        unsigned source_rank = job.rank;
        if (job.im2col) {
            point = {point[0],
                     point[1] * job.step[0] + point[3] * job.dilation[0] - job.pad[0],
                     point[2] * job.step[1] + point[4] * job.dilation[1] - job.pad[1],
                     job.batch, 0};
            source_rank = 4;
        }
        bool oob = false;
        int64_t address = job.source;
        for (unsigned axis = 0; axis < source_rank; ++axis) {
            oob |= point[axis] < 0 || point[axis] >= job.shape[axis];
            address += point[axis] * job.strides[axis];
        }
        if (!oob) {
            reads.push_back(Read{static_cast<uint32_t>(address), bytes});
        }
        expect_write(writes, job, ordinal, oob ? job.fill : memory_value(address, bytes));
    }
    return {reads, writes};
}

void tensor_test(Bench& bench, const std::string& label, const Descriptor& job) {
    const auto [reads, writes] = tensor_oracle(job);
    const auto got = bench.execute(label, job);
    bench.check(got.arms == 1 && got.status == kOk, "ordinary DMA did not complete");
    bench.check(got.reads == reads, "GMEM addresses or element sizes differ from the oracle");
    bench.check(got.writes == writes, "LMEM address, ordering, mask, or data differs from the oracle");
}

std::vector<Write> decoded_oracle(const Descriptor& job, const std::vector<uint8_t>& plain) {
    std::vector<Write> writes;
    const unsigned bytes = 1u << job.elem_log2;
    for (unsigned ord = 0; (ord + 1) * bytes <= plain.size(); ++ord) {
        uint64_t data = 0;
        for (unsigned i = 0; i < bytes; ++i) {
            data |= uint64_t{plain[ord * bytes + i]} << (8 * i);
        }
        expect_write(writes, job, ord, data);
    }
    return writes;
}

void decoder_test(Bench& bench, const std::string& label, const Descriptor& job,
                  const std::vector<uint8_t>& plain) {
    const auto got = bench.execute(label, job);
    bench.check(got.arms == 1 && got.status == kOk && got.codec_status == 0, "decode did not complete: DMA status " + std::to_string(got.status)
                + ", codec status " + std::to_string(got.codec_status));
    bench.check(got.writes == decoded_oracle(job, plain), "decompressed multicast differed from oracle");
    uint32_t addr = job.source;
    for (const auto& read : got.reads) {
        bench.check(read.address == addr, "compressed stream skipped or repeated bytes");
        addr += read.bytes;
    }
    bench.check(addr == job.source + job.compressed.size(), "compressed frame truncated");
}

void run_tests(Bench& bench) {
    std::mt19937 random(0x542e61);
    for (unsigned test = 0; test < 72; ++test) {
        Descriptor job;
        job.rank = 1 + test % 5;
        job.elem_log2 = (test / 5) % 4;
        job.mask = 1 + random() % ((1u << kNcta) - 1);
        job.swizzle = (test / 4) % 4;
        job.source += (random() % 16) * 8;
        for (unsigned axis = 0; axis < job.rank; ++axis) {
            job.shape[axis] = 2 + random() % 5;
            job.extent[axis] = 1 + random() % 3;
            job.origin[axis] = static_cast<int>(random() % (job.shape[axis] + 2)) - 1;
            job.strides[axis] *= 1u << job.elem_log2;
        }
        tensor_test(bench, "seeded tensor " + std::to_string(test), job);
    }

    Descriptor plane;
    plane.rank = 5;
    plane.shape = {3, 5, 4, 2, 0};
    plane.extent = {2, 3, 2, 3, 2};
    plane.strides = {2, 8, 64, 512, 0};
    plane.elem_log2 = 1;
    plane.origin = {1, 0, -1, -1, 1};
    plane.batch = 1;
    plane.step = {2, 1};
    plane.dilation = {2, 2};
    plane.pad = {1, 1};
    plane.im2col = true;
    plane.swizzle = 3;
    plane.mask = 0b10101;
    tensor_test(bench, "5D im2col: padding, dilation, batch and 128B swizzle", plane);

    Descriptor wide;
    wide.shape[0] = 65535;
    wide.origin[0] = 65534;
    wide.strides[0] = 32768;
    wide.extent[0] = 2;
    tensor_test(bench, "large unsigned coordinate then positive OOB", wide);
    wide.origin[0] = -65536;
    tensor_test(bench, "most-negative signed origin", wide);

    Descriptor capacity;
    capacity.shape[0] = 1;
    capacity.extent[0] = 1 << kLmemBits;
    capacity.destination = 0;
    capacity.origin[0] = -65536;
    capacity.swizzle = 3;
    tensor_test(bench, "full LMEM capacity and 128B swizzle", capacity);

    for (unsigned bad = 0; bad < 9; ++bad) {
        Descriptor job;
        switch (bad) {
        case 0: job.rank = 0; break;
        case 1: job.rank = 6; break;
        case 2: job.mask = 0; break;
        case 3: job.extent[0] = 0; break;
        case 4: job.expected = 2; break;
        case 5: job.shape[0] = 0; break;
        case 6: job.swizzle = 3; job.destination = 0x110; break;
        case 7: job.extent[0] = 129; job.destination = 3968; job.swizzle = 3; break;
        case 8: job.codec = 0; job.source = 0xffffffffu; job.compressed = {0, 0}; break;
        default: std::abort();
        }
        const auto end = bench.execute("invalid descriptor " + std::to_string(bad), job);
        bench.check(end.arms == 0 && end.status == kBadDescriptor && end.reads.empty() && end.writes.empty(),
                    "invalid descriptor had side effects");
    }

    Descriptor overflow;
    overflow.elem_log2 = 1;
    overflow.source = 0xffffffffu;
    const auto truncated = bench.execute("two-byte source crosses address boundary", overflow);
    bench.check(truncated.arms == 1 && truncated.status == kAddressOverflow
                && truncated.reads.empty() && truncated.writes.empty(), "wrapped source read escaped");
    overflow.rank = 2;
    overflow.origin[1] = -1;
    tensor_test(bench, "a padded element does not try the overflowing source address", overflow);

    Descriptor failures;
    failures.shape[0] = 2;
    failures.extent[0] = 2;
    failures.mask = 0b10011;
    const auto read_error = bench.execute("ordinary source error", failures, Faults{0, {}});
    bench.check(read_error.status == kReadError && read_error.writes.empty() && read_error.reads.size() == 1,
                "source error did not stop the job");
    const auto write_error = bench.execute("one selected endpoint fails commit", failures, Faults{{}, 1});
    bench.check(write_error.status == kWriteError && write_error.writes.size() == 1
                && write_error.writes.front().cta == 0 && write_error.reads.size() == 1,
                "write error was counted or did not stop fanout");
    tensor_test(bench, "ordinary reset-free recovery", failures);

    Descriptor lz;
    lz.rank = 2;
    lz.extent = {4, 2, 1, 1, 1};
    lz.elem_log2 = 1;
    lz.mask = 0b10001;
    lz.source = 0x731;
    lz.codec = 0;
    lz.compressed = {0x43, 'A', 'B', 'C', 'D', 4, 0, 0x50, 'V', 'W', 'X', 'Y', 'Z'};
    const std::vector<uint8_t> lz_plain{'A','B','C','D','A','B','C','D','A','B','C','V','W','X','Y','Z'};
    decoder_test(bench, "real raw LZ4, 2-byte elements, unaligned input and sparse fanout", lz, lz_plain);

    Descriptor snappy;
    snappy.extent[0] = 1;
    snappy.elem_log2 = 3;
    snappy.mask = 0b10110;
    snappy.source = 0x800;
    snappy.codec = 1;
    snappy.compressed = {8, 0x0c, 'F', 'G', 'H', 'I', 0x01, 4};
    decoder_test(bench, "real Snappy, overlapping copy and 8-byte lane", snappy,
                 {'F','G','H','I','F','G','H','I'});

    Descriptor deflate = snappy;
    deflate.source = 0x837;
    deflate.codec = 2;
    deflate.compressed = {0x01, 0x08, 0x00, 0xf7, 0xff, 1, 3, 5, 7, 9, 11, 13, 15};
    decoder_test(bench, "real stored Deflate block, 8-byte output", deflate,
                 {1, 3, 5, 7, 9, 11, 13, 15});

    Descriptor bad_lz = lz;
    bad_lz.compressed = {0x40, 'A', 'B', 'C', 'D', 0, 0};
    const auto malformed = bench.execute("codec fails after tentative writes", bad_lz);
    const auto prefix = decoded_oracle(bad_lz, {'A','B','C','D'});
    bench.check(malformed.status == kCodecError && malformed.codec_status != 0 && !malformed.writes.empty()
                && malformed.writes.size() <= prefix.size()
                && std::equal(malformed.writes.begin(), malformed.writes.end(), prefix.begin()),
                "malformed compressed stream committed unexplained bytes or reported success");

    const auto feed_error = bench.execute("raw compressed frame backing read fails", lz, Faults{1, {}});
    bench.check(feed_error.status == kReadError && feed_error.writes.empty() && feed_error.reads.size() == 2,
                "codec feed failure not drained");
    decoder_test(bench, "codec succeeds after backing read failure", lz, lz_plain);
    const auto codec_write_error = bench.execute("sink commit error cancels codec", lz, Faults{{}, 1});
    bench.check(codec_write_error.status == kWriteError && codec_write_error.writes.size() == 1,
                "codec sink failure did not stop fanout");
    decoder_test(bench, "codec succeeds after sink commit failure", lz, lz_plain);
}
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench bench;
        run_tests(bench);
        std::cout << "CHECKS_PASSED=" << bench.checks() << " CHECKS_FAILED=0 SVA_FAILURES=0 CASES=" << bench.cases() << '\n';
        return 0;
    } catch (const std::runtime_error& error) {
        std::cerr << "DXA v2: " << error.what() << '\n';
        return 1;
    }
}
