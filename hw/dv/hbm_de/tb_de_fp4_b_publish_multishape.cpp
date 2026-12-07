// SPDX-License-Identifier: Apache-2.0
#include "VVX_de_fp4_b_publish.h"
#include "af4s.hpp"
#include "tcu_layout/mxfp4_b_layout.hpp"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using namespace aigpu::quant::af4s;
constexpr unsigned Ports = 5, Weight = 1, RawPut = 2, RawGet = 3, Meta = 4;
constexpr unsigned MetaTagCount = 128; // Runner deliberately uses the minimum seven-bit width.
constexpr uint8_t Read = 0, Write = 1, BadDescriptor = 3, BadShape = 9, BadSpan = 10, MetaError = 13;
using Beat = std::array<uint8_t, 64>;
using Memory = std::map<unsigned, Beat>;

bool bit(uint64_t v, unsigned i) { return ((v >> i) & 1u) != 0; }

template <typename Port>
void drive(Port& dest, const Beat& bytes) {
    for (unsigned i = 0; i < 16; ++i) {
        uint32_t w = 0;
        for (unsigned b = 0; b < 4; ++b) w |= uint32_t(bytes[4 * i + b]) << (8 * b);
        dest[i] = w;
    }
}
template <typename Port>
Beat take(const Port& src) {
    Beat bytes{};
    for (unsigned i = 0; i < 64; ++i) bytes[i] = uint8_t(src[i / 4] >> (8 * (i % 4)));
    return bytes;
}

Beat blank(unsigned beat) {
    Beat bytes{};
    for (unsigned i = 0; i < 64; ++i) bytes[i] = uint8_t((beat >> 2) + i * 73u + 97u);
    return bytes;
}
Beat read(const Memory& memory, unsigned beat) {
    const auto p = memory.find(beat);
    return p == memory.end() ? blank(beat) : p->second;
}
void write(Memory& memory, unsigned addr, uint8_t value) {
    const unsigned beat = addr & ~63u;
    memory.try_emplace(beat, blank(beat)).first->second[addr % 64] = value;
}
void load(Memory& memory, unsigned base, const Bytes& bytes) {
    for (unsigned i = 0; i < bytes.size(); ++i) write(memory, base + i, bytes[i]);
}

struct Fixture {
    unsigned n, k;
    Planes planes;
    Bytes frame, mx;
};

Fixture fixture(unsigned n, unsigned k, unsigned seed) {
    Fixture f{n, k, {}, {}, {}};
    const unsigned kb = k / 32, blocks = n * kb;
    f.planes.weights.resize(16 * blocks);
    f.planes.scales.resize(blocks);
    for (unsigned col = 0; col < n; ++col) {
        for (unsigned j = 0; j < kb; ++j) {
            const unsigned block = col * kb + j;
            f.planes.scales[block] = uint8_t((seed + 29 * col + 113 * j) ^ (j / 2));
            for (unsigned b = 0; b < 16; ++b)
                if (block % 4 > 1 || (block % 4 == 1 && (b == 1 || b == 12)))
                    f.planes.weights[16 * block + b] = uint8_t(seed + 17 * block + 57 * b);
        }
    }
    f.planes.scales[1] = 0xff;
    f.planes.scales.back() = uint8_t(seed ^ 0x8c);
    f.planes.weights[45] = 0x80;
    f.frame = encode(f.planes).bytes;
    f.mx = tcu_layout::metadata_to_le_bytes(tcu_layout::pack_mxfp4_b_metadata(f.planes, {n, k}));
    Bytes independent(4 * blocks, 0);
    for (unsigned col = 0; col < n; ++col)
        for (unsigned j = 0; j < kb; ++j)
            independent[(col / 8 * kb + j) * 32 + col % 8] = f.planes.scales[col * kb + j];
    const Planes decoded = decode(f.frame);
    if (independent != f.mx || decoded.weights != f.planes.weights || decoded.scales != f.planes.scales)
        throw std::runtime_error("disagreement between host layout, independent byte predicate or producer");
    return f;
}

struct Job {
    const Fixture* f;
    unsigned n, k, source, b, raw, mx, b_cap, raw_cap, mx_cap, input_bytes;
    uint8_t tag, error = 0;
    bool corrected = false;

    unsigned blocks() const { return f->planes.scales.size(); }
    unsigned b_bytes() const { return f->planes.weights.size(); }
    unsigned mx_bytes() const { return f->mx.size(); }
    unsigned tiles() const { return mx_bytes() / 32; }
};

Job job(const Fixture& f, unsigned region, uint8_t tag) {
    return {&f, f.n, f.k, region + 0x7d, region + 0x6010, region + 0xb03f, region + 0xc020,
            unsigned(f.planes.weights.size()), unsigned(f.planes.scales.size()), unsigned(f.mx.size()),
            unsigned(f.frame.size()), tag};
}

struct Request {
    unsigned addr, ordinal;
    uint8_t op, tag;
    uint64_t mask;
    Beat data;
    bool operator==(const Request&) const = default;
};
struct Pending {
    Request req;
    uint64_t due;
};
struct Descriptor {
    uint8_t tag, status, version;
    bool publish, corrected;
    unsigned b, b_bytes, mx, mx_bytes;
    bool operator==(const Descriptor&) const = default;
};

class Verify {
public:
    VVX_de_fp4_b_publish dut;
    std::array<unsigned, Ports> requests{}, terminals{}, committed{}, hold{}, fail{}, correction{};
    uint64_t cycles = 0, checks = 0, held_requests = 0, held_results = 0;
    unsigned jobs = 0, published = 0, rejected = 0, exact_bytes = 0, stage_fences = 0, meta_fences = 0;
    unsigned blocked_next = 0, wrong_echoes = 0, rejected_preflight = 0;

    Verify() {
        dut.clk = 0;
        dut.cmd_valid = 0;
        dut.rsp_ready = 0;
        dut.guard_req_ready = 0;
        dut.guard_rsp_valid = 0;
        dut.guard_rsp_error = 0;
        dut.guard_rsp_corrected = 0;
        for (unsigned p = 0; p < Ports; ++p) {
            dut.guard_rsp_op[p] = 0;
            dut.guard_rsp_tag[p] = 0;
            drive(dut.guard_rsp_data[p], Beat{});
        }
        dut.reset = 1;
        edge();
        dut.reset = 0;
        dut.eval();
    }

    void check(bool ok, const char* detail) {
        if (!ok) throw std::runtime_error(std::string(detail) + " cycle=" + std::to_string(cycles));
        ++checks;
    }

    void offer(const Job& j) {
        dut.cmd_valid = 1;
        dut.cmd_tag = j.tag;
        dut.cmd_n_columns = j.n;
        dut.cmd_logical_k = j.k;
        dut.cmd_source_base = j.source;
        dut.cmd_input_bytes = j.input_bytes;
        dut.cmd_b_base = j.b;
        dut.cmd_b_capacity = j.b_cap;
        dut.cmd_raw_scale_base = j.raw;
        dut.cmd_raw_scale_capacity = j.raw_cap;
        dut.cmd_mx_b_base = j.mx;
        dut.cmd_mx_b_capacity = j.mx_cap;
        dut.eval();
    }

    void start(const Job& j, bool already_offered = false) {
        check(!active && dut.cmd_ready && !dut.rsp_valid, "job did not have exclusive command ownership");
        if (already_offered)
            check(dut.cmd_valid && dut.cmd_tag == j.tag && dut.cmd_n_columns == j.n && dut.cmd_logical_k == j.k
                  && dut.cmd_source_base == j.source && dut.cmd_input_bytes == j.input_bytes
                  && dut.cmd_b_base == j.b && dut.cmd_b_capacity == j.b_cap && dut.cmd_mx_b_base == j.mx
                  && dut.cmd_mx_b_capacity == j.mx_cap && dut.cmd_raw_scale_base == j.raw
                  && dut.cmd_raw_scale_capacity == j.raw_cap, "queued host command changed under backpressure");
        else
            offer(j);
        active = &j;
        // No writes for rejected descriptors; the test need not pre-seed
        // fictitious memory beyond the valid aperture.
        if (j.error == 0 || j.error == MetaError) load(memory, j.source, j.f->frame);
        original = memory;
        requests.fill(0);
        terminals.fill(0);
        committed.fill(0);
        hold.fill(0);
        fail.fill(0);
        correction.fill(0);
        metadata_tags.fill(false);
        accepting_job = true;
        step();
        accepting_job = false;
        dut.cmd_valid = 0;
        dut.cmd_tag ^= 0xff;
        dut.cmd_n_columns ^= 0x188;
        dut.cmd_logical_k ^= 0x140;
        dut.cmd_b_base = 0;
        dut.cmd_raw_scale_base = 0;
        dut.cmd_mx_b_base = 0;
        dut.eval();
    }

    void step(std::optional<unsigned> fake = {}) {
        dut.guard_req_ready = 0;
        dut.guard_rsp_valid = 0;
        dut.guard_rsp_error = 0;
        dut.guard_rsp_corrected = 0;
        for (unsigned p = 0; p < Ports; ++p) {
            if (!pending[p] && (cycles + p * 2) % 7 != 3) dut.guard_req_ready |= uint8_t(1u << p);
            if (!pending[p]) continue;
            const auto& q = pending[p]->req;
            const bool false_echo = fake && p == *fake;
            if (!false_echo && (q.ordinal == hold[p] || cycles < pending[p]->due)) continue;
            dut.guard_rsp_valid |= uint8_t(1u << p);
            dut.guard_rsp_op[p] = false_echo ? uint8_t(q.op ^ 1u) : q.op;
            dut.guard_rsp_tag[p] = q.tag; // live tag, but intentionally wrong direction
            if (!false_echo && fail[p] == q.ordinal) dut.guard_rsp_error |= uint8_t(1u << p);
            if (!false_echo && correction[p] == q.ordinal) dut.guard_rsp_corrected |= uint8_t(1u << p);
            drive(dut.guard_rsp_data[p], q.op == Read ? read(memory, q.addr) : Beat{});
        }
        dut.eval();
        check_result();
        for (unsigned p = 0; p < Ports; ++p) {
            if (held_req[p])
                check(bit(dut.guard_req_valid, p) && request(p) == *held_req[p], "guard output changed while held");
            if (bit(dut.guard_req_valid, p)) {
                const auto q = request(p);
                if (bit(dut.guard_req_ready, p)) {
                    held_req[p].reset();
                    accept(p, q);
                } else {
                    held_req[p] = q;
                    ++held_requests;
                }
            }
            if (!(bit(dut.guard_rsp_valid, p) && bit(dut.guard_rsp_ready, p))) continue;
            check(pending[p].has_value(), "terminal completion had no accepted request");
            if (fake && p == *fake) {
                ++wrong_echoes;
                continue;
            }
            const auto q = pending[p]->req;
            if (q.op == Write && !bit(dut.guard_rsp_error, p)) {
                for (unsigned i = 0; i < 64; ++i)
                    if (bit(q.mask, i)) write(memory, q.addr + i, q.data[i]);
                ++committed[p];
            }
            ++terminals[p];
            pending[p].reset();
        }
        edge();
    }

    void held_plane_fence(unsigned release_first) {
        hold[Weight] = hold[RawPut] = active->blocks();
        wait_offer(Weight, active->blocks());
        wait_offer(RawPut, active->blocks());
        assert_unpublished(5, true);
        hold[release_first] = 0;
        for (unsigned t = 0; t < 200 && terminals[release_first] != active->blocks(); ++t) step();
        check(terminals[release_first] == active->blocks(), "selected plane had no terminal acknowledgment");
        assert_unpublished(11, true);
        hold[Weight] = hold[RawPut] = 0;
        ++stage_fences;
    }

    void held_final_meta(bool false_echo = false) {
        wait_offer(Meta, active->tiles());
        check(terminals[Meta] + 1 == active->tiles(), "last metadata did not follow every earlier terminal write");
        if (false_echo) step(Meta);
        assert_unpublished(19, false);
        ++meta_fences;
        hold[Meta] = 0;
    }

    void await_result() {
        for (unsigned i = 0; i < 250000 && !dut.rsp_valid; ++i) step();
        check(dut.rsp_valid, "no result after requested terminal completions");
    }

    void finish() {
        await_result();
        for (unsigned j = 0; j < 10; ++j) {
            check(!dut.cmd_ready && dut.rsp_valid && !dut.rsp_ready, "held result released ownership early");
            blocked_next += dut.cmd_valid;
            step();
        }
        if (active->error == 0 || active->error == MetaError) {
            Memory expected = original;
            load(expected, active->b, active->f->planes.weights);
            load(expected, active->raw, active->f->planes.scales);
            for (unsigned tile = 0; tile < active->tiles(); ++tile) {
                if (tile + 1 == fail[Meta]) continue;
                for (unsigned j = 0; j < 32; ++j)
                    write(expected, active->mx + 32 * tile + j, active->f->mx[32 * tile + j]);
            }
            check(memory == expected && committed[Weight] == active->blocks() && committed[RawPut] == active->blocks()
                  && requests[Meta] == active->tiles() && terminals[Meta] == active->tiles(),
                  "exact native planes, padded metadata, unchanged bytes or terminal counts disagreed");
            if (active->tiles() == MetaTagCount)
                check(std::all_of(metadata_tags.begin(), metadata_tags.end(), [](bool seen) { return seen; }),
                      "maximum job did not exercise the entire seven-bit tag space");
        } else {
            check(memory == original && requests == std::array<unsigned, Ports>{}, "preflight rejection leaked traffic");
            ++rejected_preflight;
        }
        if (active->error == 0) {
            ++published;
            exact_bytes += active->b_bytes() + active->blocks() + active->mx_bytes();
        } else {
            ++rejected;
        }
        dut.rsp_ready = 1;
        step();
        dut.rsp_ready = 0;
        dut.eval();
        check(!dut.rsp_valid && dut.cmd_ready && requests == terminals, "result transfer lost accepted transaction");
        for (auto& p : pending) check(!p, "result preceded a real terminal echo");
        active = nullptr;
    }

private:
    const Job* active = nullptr;
    bool accepting_job = false;
    Memory memory, original;
    std::array<std::optional<Pending>, Ports> pending{};
    std::array<std::optional<Request>, Ports> held_req{};
    std::optional<Descriptor> held_rsp;
    std::array<bool, MetaTagCount> metadata_tags{};

    void edge() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    void wait_offer(unsigned p, unsigned count) {
        for (unsigned i = 0; i < 250000 && requests[p] < count && !dut.rsp_valid; ++i) step();
        check(requests[p] == count && pending[p] && pending[p]->req.ordinal == count,
              "expected distinct held guard request did not appear");
    }

    void assert_unpublished(unsigned duration, bool before_pack) {
        for (unsigned i = 0; i < duration; ++i) {
            check(!dut.rsp_valid && !dut.rsp_publish && !dut.cmd_ready, "published before terminal ACK");
            if (before_pack)
                check(requests[RawGet] == 0 && requests[Meta] == 0, "packing before both staged planes committed");
            step();
        }
    }

    Request request(unsigned p) const {
        return {unsigned(dut.guard_req_beat[p]) * 64, requests[p] + 1,
                dut.guard_req_op[p], dut.guard_req_tag[p], dut.guard_req_strobe[p], take(dut.guard_req_data[p])};
    }

    void accept(unsigned p, const Request& q) {
        check(active && !pending[p], "unexpected or duplicate modeled request");
        if (p == 0 || p == RawGet) {
            const unsigned base = p == 0 ? active->source : active->raw;
            const unsigned bytes = p == 0 ? active->input_bytes : active->blocks();
            check(q.op == Read && q.mask == 0 && q.data == Beat{} && q.addr <= base + bytes - 1
                  && uint64_t(q.addr) + 64 > base, "unrelated frame or raw-scale beat");
            if (p == RawGet)
                check(committed[Weight] == active->blocks() && committed[RawPut] == active->blocks(),
                      "raw read before both matched native stage fences");
        } else {
            const unsigned span = p == Weight ? 16 : p == RawPut ? 1 : 32;
            const unsigned base = p == Weight ? active->b : p == RawPut ? active->raw : active->mx;
            const Bytes& bytes = p == Weight ? active->f->planes.weights : p == RawPut ? active->f->planes.scales : active->f->mx;
            const unsigned at = (q.ordinal - 1) * span;
            const unsigned addr = base + at;
            check(q.op == Write && at + span <= bytes.size() && q.addr == (addr & ~63u),
                  "wrong packed-beat address, extent or operation");
            const unsigned off = addr % 64;
            Beat expected{};
            std::copy_n(bytes.begin() + at, span, expected.begin() + off);
            check(q.mask == (((uint64_t{1} << span) - 1) << off) && q.data == expected,
                  "wrong masked bytes, shape stride, padding or stale scratch");
            if (p == Meta) {
                check(committed[Weight] == active->blocks() && committed[RawPut] == active->blocks()
                      && terminals[RawGet] == requests[RawGet] && terminals[RawGet] > 0,
                      "metadata put before both stage planes and raw reads settled");
                check(q.tag < metadata_tags.size() && !metadata_tags[q.tag],
                      "metadata tag repeated within a job");
                metadata_tags[q.tag] = true;
            }
        }
        pending[p] = Pending{q, cycles + 2 + p % 3};
        ++requests[p];
    }

    void check_result() {
        const Descriptor d{dut.rsp_tag, dut.rsp_error, dut.rsp_layout_version, bool(dut.rsp_publish),
                           bool(dut.rsp_read_corrected), dut.rsp_b_base, dut.rsp_b_bytes, dut.rsp_mx_b_base, dut.rsp_mx_b_bytes};
        if (!d.publish)
            check(d.version == 0 && d.b == 0 && d.b_bytes == 0 && d.mx == 0 && d.mx_bytes == 0 && !d.corrected,
                  "private descriptor leaked outside publish");
        if (held_rsp) check(dut.rsp_valid && d == *held_rsp, "held descriptor tuple changed");
        if (dut.rsp_valid) {
            check(active && d.tag == active->tag && d.status == active->error && d.publish == (d.status == 0),
                  "wrong accepted tag or error");
            if (d.publish)
                check(d.version == 1 && d.b == active->b && d.b_bytes == active->b_bytes()
                      && d.mx == active->mx && d.mx_bytes == active->mx_bytes() && d.corrected == active->corrected
                      && committed[Meta] == active->tiles(), "metadata descriptor preceded true commit or carried wrong extents");
            if (dut.rsp_ready) held_rsp.reset();
            else {
                held_rsp = d;
                ++held_results;
            }
        }
        if (dut.cmd_valid && dut.cmd_ready) {
            check(accepting_job, "new job handshook through a held result");
            ++jobs;
        }
    }
};

void preflight(Verify& t, const Fixture& f) {
    for (unsigned i = 0; i < 10; ++i) {
        Job j = job(f, 0x80000, uint8_t(0xa0 + i));
        j.error = BadShape;
        switch (i) {
            case 0: j.n = 0; break;
            case 1: j.k = 33; break;
            case 2: j.n = 25; break;
            case 3: j.n = 8; j.k = 4128; break;
            case 4: j.n = 32776; j.k = 64; break; // full product is 65552, NOT 16
            case 5: j.raw_cap -= 1; j.error = BadSpan; break;
            case 6: j.mx = j.raw & ~31u; j.error = BadSpan; break;
            case 7: j.mx = 0x7fffffc0; j.error = BadSpan; break;
            case 8: j.source = 0x7ffffff0; j.error = BadSpan; break;
            case 9: j.input_bytes = 247; j.error = BadDescriptor; break; // minimum is 248
        }
        t.start(j);
        t.finish();
    }
}

void exercise(Verify& t, const Fixture& max, const Fixture& odd) {
    Job m = job(max, 0, 0x31);
    m.mx = 0x7ffff000; // Aligned, ends exactly at the physical byte aperture.
    Job n = job(odd, 0x20000, 0x92);
    n.corrected = true;

    t.start(m);
    t.hold[Meta] = m.tiles();
    t.held_plane_fence(Weight);
    t.held_final_meta();
    t.await_result();
    t.offer(n);
    t.finish();

    t.start(n, true); // Smaller after maximal scratch, without reset.
    t.correction[RawGet] = 1;
    t.hold[Meta] = n.tiles();
    t.held_plane_fence(RawPut);
    t.held_final_meta();
    t.finish();

    Job failed = job(odd, 0x40000, 0x54);
    failed.error = MetaError;
    t.start(failed);
    t.fail[Meta] = failed.tiles();
    t.finish(); // Matched terminal error; no descriptor and no inferred rollback.

    Job poisoned = job(odd, 0x60000, 0x65);
    poisoned.error = MetaError;
    t.start(poisoned);
    t.hold[Meta] = poisoned.tiles();
    t.held_final_meta(true);
    t.finish(); // Wrong direction cannot replace the trusted completion.

    preflight(t, odd);
}
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        const auto max = fixture(8, 4096, 23), odd = fixture(24, 160, 71);
        Verify t;
        exercise(t, max, odd);
        t.dut.final();
        std::cout << "PASS de_fp4_b_publish_multishape checks=" << t.checks << " jobs=" << t.jobs
                  << " published=" << t.published << " rejected=" << t.rejected << " exact_bytes=" << t.exact_bytes
                  << " stage_fences=" << t.stage_fences << " meta_fences=" << t.meta_fences << " held_next=" << t.blocked_next
                  << " wrong_echoes=" << t.wrong_echoes << " bare_rejects=" << t.rejected_preflight
                  << " held_requests=" << t.held_requests << " held_results=" << t.held_results << " cycles=" << t.cycles << '\n';
    } catch (const std::exception& e) {
        std::cerr << "FAIL de_fp4_b_publish_multishape " << e.what() << '\n';
        return 1;
    }
    return 0;
}
