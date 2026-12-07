// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_fp4_b_tile_reader_top.h"
#include "af4s.hpp"
#include "tcu_layout/mxfp4_b_layout.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <cstdint>
#include <deque>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using namespace aigpu::quant::af4s;
constexpr unsigned N = 24, K = 160, KB = K / 32, L = N * KB;
constexpr unsigned BeatBytes = 64, Beats = 96, Lanes = 2, Columns = 8, WeightBytes = 16, MetaBytes = 32;
constexpr unsigned Source = 0x003e, BBase = 0x0810, RawBase = 0x12c9, MXBase = 0x1400;
constexpr unsigned BBytes = 16 * L, RawBytes = L, MXBytes = 4 * L, FrameBytes = 1387, Hold = 8;
constexpr unsigned GoodJob = 0x62, BadJob = 0x11, ReadPort = 5;
constexpr uint64_t CycleLimit = 60000;
enum Status : unsigned { Ok, BadPublication, BadGeometry, BadSpans, ReadError, BadPadding };
enum PhyOp : unsigned { Act, Pre, Rd, Wr, Ref };
using Beat = std::array<uint8_t, BeatBytes>;
using Code = std::array<uint32_t, 18>;
using Image = std::array<Beat, Beats>;
using BTile = std::array<uint8_t, Columns * WeightBytes>;

bool bit(uint64_t bits, unsigned index) { return (bits >> index) & 1u; }

template <std::size_t Size, class Words>
std::array<uint8_t, Size> read_bytes(const Words& data) {
    std::array<uint8_t, Size> bytes{};
    for (unsigned i = 0; i < Size; ++i) bytes[i] = uint8_t(data[i / 4] >> (8 * (i % 4)));
    return bytes;
}

void overlay(Image& memory, unsigned base, const Bytes& bytes) {
    for (unsigned i = 0; i < bytes.size(); ++i)
        memory.at((base + i) / BeatBytes).at((base + i) % BeatBytes) = bytes[i];
}

bool in_span(unsigned beat, unsigned base, unsigned bytes) {
    return beat >= base / BeatBytes && beat <= (base + bytes - 1) / BeatBytes;
}

Code encode_beat(const Beat& data) {
    // Independent Hamming(72,64) placement, not the RTL's encoder.
    Code result{};
    const auto set = [&](unsigned pos) { result[pos / 32] |= uint32_t{1} << (pos % 32); };
    for (unsigned word = 0; word < 8; ++word) {
        unsigned input = 0, syndrome = 0, parity = 0;
        for (unsigned pos = 1; pos < 72; ++pos) {
            if (std::has_single_bit(pos)) continue;
            if (bit(data[word * 8 + input / 8], input % 8)) {
                set(word * 72 + pos - 1);
                syndrome ^= pos;
                parity ^= 1;
            }
            ++input;
        }
        for (unsigned pos = 1; pos < 72; pos <<= 1) {
            if (syndrome & pos) {
                set(word * 72 + pos - 1);
                parity ^= 1;
            }
        }
        if (parity) set(word * 72 + 71);
    }
    return result;
}

struct Fixture {
    Planes planes;
    Bytes frame, metadata;
};

Fixture fixture() {
    constexpr unsigned Seed = 71;
    Fixture f;
    f.planes.weights.resize(BBytes);
    f.planes.scales.resize(RawBytes);
    for (unsigned col = 0; col < N; ++col) {
        for (unsigned k = 0; k < KB; ++k) {
            const unsigned block = col * KB + k;
            f.planes.scales[block] = uint8_t((Seed + 29 * col + 113 * k) ^ (k / 2));
            for (unsigned b = 0; b < WeightBytes; ++b) {
                if (block % 4 > 1 || (block % 4 == 1 && (b == 1 || b == 12)))
                    f.planes.weights[WeightBytes * block + b] = uint8_t(Seed + 17 * block + 57 * b);
            }
        }
    }
    f.planes.scales[1] = 0xff;
    f.planes.scales.back() = uint8_t(Seed ^ 0x8c);
    f.planes.weights[45] = 0x80;
    f.frame = encode(f.planes).bytes;
    f.metadata = Bytes(MXBytes, 0);
    for (unsigned col = 0; col < N; ++col)
        for (unsigned k = 0; k < KB; ++k)
            f.metadata[(col / Columns * KB + k) * MetaBytes + col % Columns] = f.planes.scales[col * KB + k];
    const auto via_host = tcu_layout::metadata_to_le_bytes(tcu_layout::pack_mxfp4_b_metadata(f.planes, {N, K}));
    if (f.frame.size() != FrameBytes || via_host != f.metadata)
        throw std::runtime_error("published seed71 frame or host MX byte fixture changed");
    return f;
}

struct Tile {
    unsigned job, tag, n, k, status, context;
    bool corrected = false;
    bool uses_bus() const { return status == Ok || status == ReadError || status == BadPadding; }
    unsigned address(unsigned ordinal) const {
        if (ordinal == Columns) return MXBase + (n * KB + k) * MetaBytes;
        return BBase + ((n * Columns + ordinal) * KB + k) * WeightBytes;
    }
};

struct Payload {
    BTile b{};
    uint64_t scales = 0;
};

Payload expected_payload(const Fixture& f, const Tile& tile) {
    Payload answer;
    if (tile.status != Ok) return answer;
    for (unsigned col = 0; col < Columns; ++col) {
        const unsigned index = (tile.n * Columns + col) * KB + tile.k;
        std::copy_n(f.planes.weights.begin() + index * WeightBytes, WeightBytes,
                    answer.b.begin() + col * WeightBytes);
        answer.scales |= uint64_t(f.planes.scales[index]) << (8 * col);
    }
    return answer;
}

struct Descriptor {
    unsigned tag, error, version, b, b_bytes, mx, mx_bytes;
    bool publish, corrected;
    bool operator==(const Descriptor&) const = default;
};

struct ReaderRead {
    unsigned index, beat, tag;
    bool issued = false, completed = false;
    bool error, corrected;
};

struct PhyCommand {
    unsigned op, bank, row, col, token;
    Code payload;
    bool operator==(const PhyCommand&) const = default;
    unsigned beat(unsigned lane) const { return ((row * 8 + bank) * 64 + col) * Lanes + lane; }
};

struct PhyReply {
    unsigned address, token;
    uint64_t due;
    bool reader, write, error;
    Code code;
};

class Bench {
public:
    explicit Bench(const Fixture& fixture) : f(fixture) {
        for (unsigned beat = 0; beat < Beats; ++beat)
            for (unsigned byte = 0; byte < BeatBytes; ++byte)
                golden[beat][byte] = uint8_t((113u * (beat + byte) + 89u) ^ (17u * beat));
        overlay(golden, Source, f.frame);
        for (unsigned beat = 0; beat < Beats; ++beat) storage[beat] = encode_beat(golden[beat]);
        dut.clk = 0;
        dut.reset = 1;
        dut.pub_cmd_valid = 0;
        dut.pub_forward = 0;
        dut.inject_enable = 0;
        dut.inject_launch_valid = 0;
        dut.inject_result_valid = 0;
        dut.release_valid = 0;
        dut.tile_valid = 0;
        dut.rsp_permit = 0;
        dut.prefetch_ready = 0;
        dut.phy_cmd_ready = 0;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            dut.phy_cpl_token[lane] = 0;
            for (unsigned i = 0; i < Code{}.size(); ++i) dut.phy_cpl_rcode[lane][i] = 0;
        }
        dut.eval();
        edge();
        dut.reset = 0;
        dut.eval();
        require(!dut.lease_valid && dut.pub_cmd_ready && !dut.tile_ready && !dut.prefetch_valid,
                "reset left lease or buffered tile state");
    }

    void run() {
        launch_publisher(false, std::nullopt);
        run_tile({BadJob, 0x21, 0, 0, BadPublication, 0x20});
        release();

        acquire_bad_leases();

        const Tile first{GoodJob, 0x41, 1, 3, Ok, 0x51, true};
        const Tile second{GoodJob, 0x42, 2, 4, Ok, 0x96};
        launch_publisher(true, first);
        run_tile(first, true);
        run_tile(second);
        require(dut.prefetch_occupancy == 2 && dut.prefetch_valid && prefetch_pops == 0,
                "two good tiles did not occupy both true prefetch slots");
        for (; prefetch_hold < Hold; ++prefetch_hold) step();
        dut.prefetch_ready = 1;
        for (unsigned tick = 0; tick < 2; ++tick) step();
        dut.prefetch_ready = 0;
        dut.eval();
        require(!dut.prefetch_valid && !dut.prefetch_occupancy && dut.prefetch_swaps == 2 && dut.prefetch_stalls >= Hold,
                "real TCU ping-pong drain/hold witness missing");

        run_tile({GoodJob, 0x51, 3, 1, BadGeometry, 0x30});
        run_tile({GoodJob, 0x52, 2, 5, BadGeometry, 0x31});
        run_tile({GoodJob, 0x53, 2, 4, ReadError, 0x32});
        const Tile bad_pad{GoodJob, 0x54, 0, 1, BadPadding, 0x33};
        const unsigned bad_byte = bad_pad.address(Columns) + 8;
        const unsigned beat = bad_byte / BeatBytes, offset = bad_byte % BeatBytes;
        require(beat == 80 && offset == 40 && golden[beat][offset] == 0, "padding control no longer selects the high MX half");
        run_tile(bad_pad);
        require(storage[beat] == encode_beat(golden[beat]), "reader altered stored MX while bad padding was returned");
        release();
        check_stored();

        require(publisher_jobs == 2 && publications == 1 && injected_leases == 6 && tile_jobs == 13
                && successes == 2 && preflight_failures == 9 && read_failures == 1 && padding_failures == 1
                && reader_requests == 36 && reader_responses == 36 && positive_reads == 18
                && reader_returns == std::array<unsigned, Lanes>{18, 18} && reader_writes == 0 && corrections == 1
                && prefetch_pushes == 2 && prefetch_pops == 2 && b_bytes == 256 && scale_bytes == 16 && padding_bytes == 48
                && publisher_hold == 16 && reader_hold == 104 && prefetch_hold == 8 && prefetch_max_occupancy == 2
                && !read && !active && !pending[0] && !pending[1] && sink.empty(), "incomplete tile reader witnesses");
        dut.final();
    }

    void report() const {
        std::cout << "PASS de_fp4_b_tile_reader checks=" << checks << " cycles=" << cycles
                  << " publisher_jobs=" << publisher_jobs << " publications=" << publications
                  << " injected_leases=" << injected_leases << " tile_jobs=" << tile_jobs
                  << " tile_success=" << successes << " tile_preflight_fail=" << preflight_failures
                  << " tile_read_error=" << read_failures << " tile_padding_error=" << padding_failures
                  << " reader_requests=" << reader_requests << " reader_responses=" << reader_responses
                  << " positive_reads=" << positive_reads << " phy_reader_0=" << reader_returns[0]
                  << " phy_reader_1=" << reader_returns[1] << " reader_writes=" << reader_writes
                  << " reader_corrected=" << corrections << " prefetch_pushes=" << prefetch_pushes
                  << " prefetch_pops=" << prefetch_pops << " b_bytes=" << b_bytes << " scale_bytes=" << scale_bytes
                  << " padding_bytes=" << padding_bytes << " publisher_hold=" << publisher_hold
                  << " reader_hold=" << reader_hold << " prefetch_hold=" << prefetch_hold
                  << " prefetch_max_occupancy=" << prefetch_max_occupancy << '\n';
    }

private:
    Vtb_de_fp4_b_tile_reader_top dut;
    const Fixture& f;
    Image golden{};
    std::array<Code, Beats> storage{};
    std::array<std::array<std::optional<unsigned>, 8>, Lanes> banks{};
    std::array<std::optional<PhyReply>, Lanes> pending{};
    std::array<std::optional<PhyCommand>, Lanes> stalled{};
    std::optional<Tile> offered, active;
    std::optional<ReaderRead> read;
    std::deque<Tile> sink;
    std::array<unsigned, Lanes> reader_returns{}, publisher_reads{}, publisher_writes{};
    const std::array<unsigned, 5> publish_counts{175, 120, 120, 18, 15};
    std::array<unsigned, 5> pub_accepts{}, pub_retires{};
    uint64_t cycles = 0, checks = 0;
    unsigned publisher_jobs = 0, publications = 0, injected_leases = 0, tile_jobs = 0;
    unsigned successes = 0, preflight_failures = 0, read_failures = 0, padding_failures = 0;
    unsigned reader_requests = 0, reader_responses = 0, positive_reads = 0, reader_writes = 0, corrections = 0;
    unsigned prefetch_pushes = 0, prefetch_pops = 0, b_bytes = 0, scale_bytes = 0, padding_bytes = 0;
    unsigned publisher_hold = 0, reader_hold = 0, prefetch_hold = 0, prefetch_max_occupancy = 0;
    unsigned issued = 0, retired = 0;
    bool publisher_running = false, publisher_good = false, allow_tile = false;

    void require(bool ok, const char* why) {
        if (!ok) throw std::runtime_error(std::string(why) + " cycle=" + std::to_string(cycles));
        ++checks;
    }

    template <class Predicate>
    void wait(Predicate ready, const char* why) {
        while (!ready() && cycles < CycleLimit) step();
        require(ready(), why);
    }

    void edge() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    void check_stored() {
        for (unsigned beat = 0; beat < Beats; ++beat)
            require(storage[beat] == encode_beat(golden[beat]), "physical image changed outside byte-exact writes");
    }

    void step() {
        require(cycles < CycleLimit, "model cycle budget exhausted");
        dut.phy_cmd_ready = 0;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (!pending[lane] && (cycles + lane) % 7 != 3) dut.phy_cmd_ready |= uint8_t(1u << lane);
            if (!pending[lane] || pending[lane]->due > cycles) continue;
            const auto& q = *pending[lane];
            dut.phy_cpl_valid |= uint8_t(1u << lane);
            if (q.error) dut.phy_cpl_error |= uint8_t(1u << lane);
            dut.phy_cpl_token[lane] = q.token;
            for (unsigned i = 0; i < q.code.size(); ++i) dut.phy_cpl_rcode[lane][i] = q.code[i];
        }
        dut.eval();
        require(!dut.refresh_overdue && !dut.phy_protocol_fault && !dut.guard_protocol_fault && !dut.reader_fault,
                "ordinary tile workflow signaled a guard/PHY/reader protocol fault");
        observe_prefetch();
        observe_reader();
        observe_guard();
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (bit(dut.phy_cpl_valid, lane)) acknowledge_phy(lane);
            if (stalled[lane])
                require(bit(dut.phy_cmd_valid, lane) && phy_command(lane) == *stalled[lane],
                        "PHY command changed while held");
            if (!bit(dut.phy_cmd_valid, lane)) continue;
            const auto c = phy_command(lane);
            if (bit(dut.phy_cmd_ready, lane)) {
                stalled[lane].reset();
                accept_phy(lane, c);
            } else {
                stalled[lane] = c;
            }
        }
        edge();
    }

    void observe_prefetch() {
        require(bool(dut.prefetch_valid) == !sink.empty() && dut.prefetch_occupancy == sink.size()
                && dut.prefetch_swaps == prefetch_pops, "prefetch queue occupancy or transfer count changed");
        prefetch_max_occupancy = std::max(prefetch_max_occupancy, unsigned(dut.prefetch_occupancy));
        if (sink.empty()) return;
        const auto& tile = sink.front();
        const auto payload = expected_payload(f, tile);
        require(dut.prefetch_slot == prefetch_pops % 2 && read_bytes<128>(dut.prefetch_b) == payload.b
                && dut.prefetch_scale_b == payload.scales, "real TCU prefetched wrong B tile or opaque scale codes");
        require(dut.prefetch_scale_a == (tile.context ^ 0x59u) && dut.prefetch_metadata == 0,
                "prefetch mixed context or sparse metadata");
        const auto a = 0x4a007c11u | (tile.context << 16);
        for (unsigned word = 0; word < 4; ++word)
            require(dut.prefetch_a[word] == a && dut.prefetch_a_candidates[word] == 0, "prefetch lost A context");
        for (unsigned col = 0; col < Columns; ++col)
            require(dut.prefetch_c[col] == (0xc30000d4u | (tile.context << 16) | (col << 8))
                    && dut.prefetch_bias[col] == (0xb500006eu | (tile.context << 16) | (col << 8)),
                    "prefetch lost C or bias context under backpressure");
        if (dut.prefetch_ready) {
            sink.pop_front();
            ++prefetch_pops;
        }
    }

    void observe_reader() {
        if (dut.tile_valid && dut.tile_ready) {
            require(allow_tile && offered && !active && dut.lease_valid && !read,
                    "tile admitted without its lease or alongside live work");
            require(dut.tile_tag == offered->tag && dut.tile_n == offered->n && dut.tile_k == offered->k
                    && dut.context_id == offered->context, "held tile launch changed");
            active = offered;
            issued = retired = 0;
            ++tile_jobs;
        }
        if (!dut.rsp_valid) {
            require(!dut.prefetch_push, "prefetch accepted an unvalidated tile");
            return;
        }
        require(active && !read && !dut.tile_ready && !dut.release_ready && !dut.pub_cmd_ready,
                "a result is not exclusively owned while held");
        const auto& tile = *active;
        const auto payload = expected_payload(f, tile);
        require(dut.rsp_job_tag == tile.job && dut.rsp_tile_tag == tile.tag && dut.rsp_tile_n == tile.n
                && dut.rsp_tile_k == tile.k && dut.rsp_status == tile.status && dut.rsp_corrected == tile.corrected,
                "wrong lease/tag/coordinate/status/corrected report");
        require(issued == (tile.uses_bus() ? 9u : 0u) && retired == issued
                && read_bytes<128>(dut.rsp_b_tile) == payload.b && dut.rsp_scale_b == payload.scales,
                "early or inexact reader result, or a failed tile exposed data");
        require(bool(dut.prefetch_push) == (dut.rsp_ready && tile.status == Ok), "invalid tile reached actual prefetch");
        if (!dut.rsp_ready) return;
        if (tile.status == Ok) {
            require(sink.size() < 2 && dut.context_id == tile.context, "prefetch admitted with full or wrong context");
            sink.push_back(tile);
            ++prefetch_pushes;
            ++successes;
            corrections += tile.corrected;
            b_bytes += Columns * WeightBytes;
            scale_bytes += Columns;
        } else if (tile.status == ReadError) {
            ++read_failures;
        } else if (tile.status == BadPadding) {
            ++padding_failures;
        } else {
            ++preflight_failures;
        }
        active.reset();
    }

    Beat reader_image(const Tile& tile, const ReaderRead& transaction) const {
        Beat image = golden[transaction.beat];
        if (tile.status == BadPadding && transaction.index == Columns)
            image[(tile.address(Columns) % BeatBytes) + Columns] = 0x71;
        return image;
    }

    void observe_guard() {
        for (unsigned port = 0; port < ReadPort; ++port) {
            if (bit(dut.guard_accept | dut.guard_retire, port))
                require(publisher_running && publisher_good, "publisher traffic escaped its admitted valid job");
            pub_accepts[port] += bit(dut.guard_accept, port);
            pub_retires[port] += bit(dut.guard_retire, port);
        }
        require((dut.guard_errors & 31u) == 0, "publisher unexpectedly received a guard error");
        if (bit(dut.guard_retire, ReadPort)) {
            require(active && read && read->completed && dut.read_rsp_op == 0 && dut.read_rsp_tag == read->tag
                    && bit(dut.guard_errors, ReadPort) == read->error && dut.read_rsp_corrected == read->corrected,
                    "client 5 terminal did not match the actual PHY acknowledgment");
            const Beat payload = read_bytes<64>(dut.read_rsp_data);
            const Beat expected = read->error ? Beat{} : reader_image(*active, *read);
            require(payload == expected, "corrected/error guard response does not match physical beat oracle");
            if (active->status == Ok) {
                ++positive_reads;
                if (read->index == Columns) {
                    const unsigned off = active->address(Columns) % BeatBytes;
                    for (unsigned b = Columns; b < MetaBytes; ++b)
                        require(!payload[off + b], "nonzero selected padding in positive tile");
                    padding_bytes += MetaBytes - Columns;
                }
            }
            ++retired;
            ++reader_responses;
            read.reset();
        }
        if (bit(dut.guard_accept, ReadPort)) {
            require(active && active->uses_bus() && !read && issued < 9 && retired == issued
                    && dut.read_req_op == 0 && dut.read_req_tag == issued && dut.read_req_strobe == 0
                    && read_bytes<64>(dut.read_req_data) == Beat{}, "unexpected write, non-sequential or extra client read");
            const unsigned address = active->address(issued);
            require(dut.read_req_beat == address / BeatBytes, "reader stride or selected tile beat differs from launch oracle");
            read = ReaderRead{issued, address / BeatBytes, issued, false, false,
                              active->status == ReadError && issued == Columns, active->corrected && issued == 0};
            ++issued;
            ++reader_requests;
        }
    }

    PhyCommand phy_command(unsigned lane) const {
        PhyCommand c{dut.phy_cmd_op[lane], dut.phy_cmd_bank[lane], dut.phy_cmd_row[lane],
                     dut.phy_cmd_col[lane], dut.phy_cmd_token[lane], {}};
        for (unsigned word = 0; word < c.payload.size(); ++word) c.payload[word] = dut.phy_cmd_wcode[lane][word];
        return c;
    }

    void accept_phy(unsigned lane, const PhyCommand& c) {
        auto& row = banks[lane].at(c.bank);
        if (c.op == Act) {
            require(!row, "ACT to an open bank");
            row = c.row;
            return;
        }
        if (c.op == Pre) {
            require(row.has_value(), "PRE to a closed bank");
            row.reset();
            return;
        }
        if (c.op == Ref) {
            require(!row, "REF to an open bank");
            return;
        }
        require((c.op == Rd || c.op == Wr) && row == c.row && !pending[lane],
                "CAS not accepted by the modeled open-bank lane");
        const unsigned beat = c.beat(lane);
        require(beat < Beats, "PHY command outside modeled space");
        const bool write = c.op == Wr;
        Code packet = write ? c.payload : storage[beat];
        bool err = false;
        const bool reader = !publisher_running;
        if (reader) {
            reader_writes += write;
            require(!write && active && read && !read->issued && read->beat == beat,
                    "physical read has no matching live sixth-client owner");
            read->issued = true;
            err = read->error;
            if (active->status == BadPadding && read->index == Columns)
                packet = encode_beat(reader_image(*active, *read)); // valid ECC for a malformed returned MX record
            if (read->corrected) packet[0] ^= uint32_t{1} << 11;
        } else {
            const bool destination = in_span(beat, BBase, BBytes) || in_span(beat, RawBase, RawBytes)
                                  || in_span(beat, MXBase, MXBytes);
            require(publisher_good && (destination || (!write && in_span(beat, Source, FrameBytes))),
                    "publisher physical access outside fixture extents");
            if (write) ++publisher_writes[lane];
            else ++publisher_reads[lane];
        }
        pending[lane] = PhyReply{beat, c.token, cycles + 3 + lane, reader, write, err, packet};
    }

    void acknowledge_phy(unsigned lane) {
        require(bit(dut.phy_cpl_ready, lane) && pending[lane] && dut.phy_cpl_token[lane] == pending[lane]->token,
                "PHY completion lost its real lane/token");
        const auto q = *pending[lane];
        if (q.reader) {
            require(read && read->issued && !read->completed && read->beat == q.address && !q.write,
                    "PHY completed an unrelated sixth-client transaction");
            read->completed = true;
            ++reader_returns[lane];
        } else if (q.write) {
            storage[q.address] = q.code;
        }
        pending[lane].reset();
    }

    Descriptor publication() const {
        return {dut.pub_tag, dut.pub_error, dut.pub_version, dut.pub_b_base, dut.pub_b_bytes,
                dut.pub_mx_base, dut.pub_mx_bytes, bool(dut.pub_publish), bool(dut.pub_corrected)};
    }

    void launch_publisher(bool good, const std::optional<Tile>& waiting_tile) {
        require(!dut.inject_enable && dut.pub_cmd_ready && !dut.lease_valid, "publisher escaped exclusive launch admission");
        publisher_running = true;
        publisher_good = good;
        pub_accepts.fill(0);
        pub_retires.fill(0);
        publisher_reads.fill(0);
        publisher_writes.fill(0);
        dut.pub_cmd_tag = good ? GoodJob : BadJob;
        dut.pub_cmd_n = good ? N : 25;
        dut.pub_cmd_k = K;
        dut.pub_cmd_source = Source;
        dut.pub_cmd_input_bytes = FrameBytes;
        dut.pub_cmd_b_base = BBase;
        dut.pub_cmd_b_capacity = BBytes;
        dut.pub_cmd_raw_base = RawBase;
        dut.pub_cmd_raw_capacity = RawBytes;
        dut.pub_cmd_mx_base = MXBase;
        dut.pub_cmd_mx_capacity = MXBytes;
        dut.pub_cmd_valid = 1;
        dut.eval();
        require(dut.pub_cmd_ready, "true shared publisher launch is blocked");
        step();
        ++publisher_jobs;
        dut.pub_cmd_valid = 0;
        // Equal L=120 but not the accepted shape. No new launch may sample this.
        dut.pub_cmd_n = 40;
        dut.pub_cmd_k = 96;
        dut.pub_cmd_tag = 0xfd;
        if (waiting_tile) offer_tile(*waiting_tile);
        else dut.eval();
        wait([&] { return dut.pub_valid; }, "publisher did not return a real output");
        const Descriptor expected = good ? Descriptor{GoodJob, 0, 1, BBase, BBytes, MXBase, MXBytes, true, false}
                                         : Descriptor{BadJob, 9, 0, 0, 0, 0, 0, false, false};
        for (unsigned tick = 0; tick < Hold; ++tick) {
            require(dut.pub_valid && !dut.pub_ready && !dut.lease_valid && !dut.tile_ready && publication() == expected,
                    "lease appeared before authentic publisher result or publisher changed while held");
            step();
            ++publisher_hold;
        }
        require(!pending[0] && !pending[1] && publication() == expected && pub_accepts == pub_retires,
                "publisher result was not backed by actual retired traffic");
        if (good) {
            require(pub_accepts == publish_counts && publisher_reads == std::array<unsigned, Lanes>{227, 221}
                    && publisher_writes == std::array<unsigned, Lanes>{132, 123}, "published fixture traffic changed");
            overlay(golden, BBase, f.planes.weights);
            overlay(golden, RawBase, f.planes.scales);
            overlay(golden, MXBase, f.metadata);
            ++publications;
        } else {
            require(pub_accepts == std::array<unsigned, 5>{}, "invalid real publication leaked memory traffic");
        }
        check_stored();
        dut.pub_forward = 1;
        dut.eval();
        require(dut.pub_valid && dut.pub_ready && !dut.lease_valid, "actual publication never reached joint handshake");
        step();
        dut.pub_forward = 0;
        publisher_running = false;
        dut.eval();
        require(!dut.pub_valid && dut.lease_valid && dut.lease_status == (good ? Ok : BadPublication),
                "captured authentic publisher result did not establish its expected lease");
    }

    void release() {
        require(dut.lease_valid && dut.release_ready && !dut.rsp_valid && !read && !active,
                "release before reader quiescence");
        dut.release_valid = 1;
        step();
        dut.release_valid = 0;
        dut.eval();
        require(!dut.lease_valid && !dut.tile_ready && !dut.release_ready,
                "release left a reusable stale descriptor");
    }

    void acquire_bad_leases() {
        struct Rejection { unsigned version, n, k, b, bsize, mx, mxsize, status; };
        const std::array<Rejection, 6> tests{{
            {2, N, K, BBase, BBytes, MXBase, MXBytes, BadPublication},
            {1, N, 161, BBase, BBytes, MXBase, MXBytes, BadGeometry},
            {1, N, K, BBase + 1, BBytes, MXBase, MXBytes, BadSpans},
            {1, N, K, BBase, BBytes, 0x0820, MXBytes, BadSpans},
            {1, N, K, 0x7fffff90, BBytes, MXBase, MXBytes, BadSpans},
            {1, N, K, BBase, BBytes, MXBase, MXBytes - 1, BadSpans},
        }};
        dut.inject_enable = 1;
        dut.eval();
        for (unsigned i = 0; i < tests.size(); ++i) {
            const auto& c = tests[i];
            const unsigned tag = 0x80 + i;
            require(dut.inject_launch_ready && !dut.lease_valid, "injected lease overwrote a live owner");
            dut.inject_launch_valid = 1;
            dut.inject_launch_tag = tag;
            dut.inject_launch_n = c.n;
            dut.inject_launch_k = c.k;
            step();
            ++injected_leases;
            dut.inject_launch_valid = 0;
            dut.inject_result_valid = 1;
            dut.inject_result_tag = tag;
            dut.inject_result_publish = 1;
            dut.inject_result_error = 0;
            dut.inject_result_version = c.version;
            dut.inject_result_b_base = c.b;
            dut.inject_result_b_bytes = c.bsize;
            dut.inject_result_mx_base = c.mx;
            dut.inject_result_mx_bytes = c.mxsize;
            dut.eval();
            require(dut.inject_result_ready && !dut.lease_valid, "injected result was not a matched owned acquisition");
            step();
            dut.inject_result_valid = 0;
            dut.eval();
            require(dut.lease_valid && dut.lease_status == c.status && !dut.inject_launch_ready,
                    "invalid descriptor did not occupy one explicit failed lease");
            run_tile({tag, 0x30 + i, 0, 0, c.status, 0x20 + i});
            release();
        }
        dut.inject_enable = 0;
        dut.eval();
    }

    void offer_tile(const Tile& tile) {
        offered = tile;
        dut.tile_valid = 1;
        dut.tile_tag = tile.tag;
        dut.tile_n = tile.n;
        dut.tile_k = tile.k;
        dut.context_id = tile.context;
        dut.eval();
    }

    void run_tile(const Tile& tile, bool previously_offered = false) {
        if (!previously_offered) offer_tile(tile);
        require(offered && offered->tag == tile.tag && dut.tile_ready && dut.lease_valid, "held reader request not ready");
        allow_tile = true;
        step();
        allow_tile = false;
        require(active && active->tag == tile.tag, "tile launch missing");
        dut.tile_valid = 0;
        dut.eval();
        wait([&] { return dut.rsp_valid; }, "reader did not return a terminal tile result");
        for (unsigned tick = 0; tick < Hold; ++tick) {
            require(dut.rsp_valid && !dut.rsp_ready, "held result changed valid or ownership");
            step();
            ++reader_hold;
        }
        dut.rsp_permit = 1;
        dut.eval();
        require(dut.rsp_valid && dut.rsp_ready, "result could not transfer to its real consumer");
        step();
        dut.rsp_permit = 0;
        dut.eval();
        require(!active && !dut.rsp_valid && dut.lease_valid && !dut.pub_cmd_ready, "result released lease or repeated");
        offered.reset();
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        const auto f = fixture();
        Bench proof(f);
        proof.run();
        proof.report();
    } catch (const std::exception& error) {
        std::cerr << "FAIL de_fp4_b_tile_reader " << error.what() << '\n';
        return 1;
    }
    return 0;
}
