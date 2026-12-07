// SPDX-License-Identifier: Apache-2.0
#include "Vtb_hbm3e_axi_scalar_top.h"
#include <verilated.h>
#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Addr = std::uint64_t;
using Word = std::uint32_t;
using Beat = std::array<Byte,64>;
using Code = std::array<Byte,72>;
constexpr unsigned OKAY = 0, SLVERR = 2, DECERR = 3, INCR = 1;
constexpr Addr aperture = Addr{1} << 31;
constexpr unsigned beat_a = 0x1448eca, beat_b = 0x1ffffff;
constexpr Addr addr_a = (Addr{beat_a} << 6) | 48, addr_b = aperture - 8;
static_assert((addr_b >> 6) == beat_b && (addr_b & 63) == 56);
constexpr Addr strobe_a = Addr{0xa5} << 48, strobe_b = Addr{0x69} << 56;
constexpr unsigned max_cycles = 4096;
constexpr std::array<Byte,8> patch_a{0xde,0x27,0xb4,0x19,0x5a,0xc8,0xe3,0x6f};
constexpr std::array<Byte,8> patch_b{0x07,0x61,0xca,0x94,0x3a,0xb3,0x5d,0xf8};
// Independent lane-interleaved legacy SECDED codewords: original A/B,
// successful A merge, and exact would-be B merge for its genuine WRITE error.
constexpr std::array<const char*,4> codewords{
    "8fa36f984395e73998cfa7780155a7f90b3c05ac618a67b9cb1de0c4a06a13798bddaf04"
    "0fa5739c4b9def012844297c855dafc1934c072e650e6f81d3a570cf226e174193e53794",
    "53df1bf8a8611a539793d11efbae6720d923da52017eb46d26dfaf13d404e1ba732ce5bb"
    "515507648079326bc712570ae7867f387153d3580dea8c453e77df13da106d924b04fd6b",
    "8fa36f984395e73998cfa7780155a7f90b3c05ac618a67b9cb1de0c4a06a13798bddaf04"
    "0fa5739c4b9def012844297c855dafc1934c70ad85166f01f2e537cf226e174193e53794",
    "53df1bf8a8611a539793d11efbae6720d923da52017eb46d26dfaf13d404e1ba732ce5bb"
    "515507648079326bc712570ae7867f387153d3580dea8c453e77dfbf50100da5cb6cd7eb"
};
constexpr Beat original(bool b) {
    Beat data{};
    for (unsigned i = 0; i < data.size(); ++i)
        data[i] = Byte(b ? 0xfau - 29u*i : 0x31u + 73u*i);
    return data;
}
constexpr Beat merged(bool b) {
    Beat data = original(b);
    const unsigned off = b ? 56 : 48, mask = b ? 0x69 : 0xa5;
    const auto& patch = b ? patch_b : patch_a;
    for (unsigned i = 0; i < patch.size(); ++i)
        if ((mask >> i) & 1u) data[off+i] = patch[i];
    return data;
}
constexpr Beat narrow(const Beat& full, Addr addr) {
    Beat data{};
    const unsigned off = addr & 63;
    for (unsigned i = 0; i < 8; ++i) data[off+i] = full[off+i];
    return data;
}
enum GuardJob : unsigned { WriteA, ReadA, ReadB, ErrorRead, ErrorWrite, Local };
enum MediaJob : unsigned { OldA, PutA, NewA, CleanB, FailedReadB, OldB, FailedPutB, MediaJobs };
struct GuardSpec {
    unsigned beat, terminal;
    bool write, error;
};
constexpr std::array<GuardSpec,Local> guard_plan{{
    {beat_a,PutA,true,false}, {beat_a,NewA,false,false}, {beat_b,CleanB,false,false},
    {beat_b,FailedReadB,false,true}, {beat_b,FailedPutB,true,true}
}};
struct MediaSpec {
    GuardJob owner;
    unsigned image;
    bool write, error;
};
constexpr std::array<MediaSpec,MediaJobs> media_plan{{
    {WriteA,0,false,false}, {WriteA,0,true,false}, {ReadA,0,false,false},
    {ReadB,1,false,false}, {ErrorRead,1,false,true}, {ErrorWrite,1,false,false}, {ErrorWrite,1,true,true}
}};
struct WSpec {
    const char* name;
    Addr addr, strobe;
    unsigned id, len, response;
    GuardJob route;
};
struct RSpec {
    const char* name;
    Addr addr;
    unsigned id, len, response;
    GuardJob route;
};
constexpr WSpec masked_a{"W-before-AW masked lane6",addr_a,strobe_a,0xa5,0,OKAY,WriteA};
constexpr WSpec noop{"zero-mask legal lane7",addr_b,0,0xba,0,OKAY,Local};
constexpr WSpec off_lane{"illegal off-lane WSTRB",addr_a,strobe_a|1,0x73,0,SLVERR,Local};
constexpr WSpec bad_write_burst{"unsupported three-W burst with early WLAST",addr_a,strobe_a,0x22,2,SLVERR,Local};
constexpr WSpec write_error{"matched media WRITE error",addr_b,strobe_b,0xf4,0,SLVERR,ErrorWrite};
constexpr RSpec read_a{"same-address lane6 readback",addr_a,0xc1,0,OKAY,ReadA};
constexpr RSpec read_b{"lane7 read at exact aperture end",addr_b,0x4d,0,OKAY,ReadB};
constexpr RSpec unaligned{"unaligned narrow read",addr_b-1,0x78,0,SLVERR,Local};
constexpr RSpec outside{"out-of-range alias must not truncate",addr_a+aperture,0xe7,0,DECERR,Local};
constexpr RSpec bad_read_burst{"unsupported three-R burst",addr_b,0x19,2,SLVERR,Local};
constexpr RSpec read_error{"matched media READ error",addr_b,0x96,0,SLVERR,ErrorRead};

Beat w_payload(const WSpec& s, unsigned ordinal) {
    Beat data{};
    for (unsigned i = 0; i < data.size(); ++i) data[i] = Byte(0x9du + 17u*i + 37u*ordinal + s.id);
    const auto& patch = s.route == ErrorWrite ? patch_b : patch_a;
    const unsigned off = s.addr & 63;
    for (unsigned i = 0; i < patch.size(); ++i) data[off+i] = patch[i] ^ Byte(ordinal);
    return data;
}
bool w_last(const WSpec& s, unsigned ordinal) {
    return ordinal == s.len || (s.len != 0 && ordinal == 0);
}
unsigned nibble(char c) {
    if (c >= '0' && c <= '9') return unsigned(c - '0');
    if (c >= 'a' && c <= 'f') return unsigned(c - 'a') + 10;
    throw std::runtime_error("invalid literal codeword");
}

Code code_from_hex(const char* hex) {
    Code out{};
    for (unsigned i = 0; i < out.size(); ++i)
        out[i] = static_cast<Byte>((nibble(hex[2*i]) << 4) | nibble(hex[2*i+1]));
    if (hex[2*out.size()] != '\0')
        throw std::runtime_error("extra media code bytes");
    return out;
}

template <unsigned N, typename Wide>
std::array<Byte, N> unpack(const Wide& wide) {
    std::array<Byte, N> bytes{};
    for (unsigned b = 0; b < N; ++b)
        bytes[b] = static_cast<Byte>(wide[b / 4] >> (8*(b % 4)));
    return bytes;
}

template <unsigned N, typename Wide>
void pack(Wide& wide, const std::array<Byte, N>& bytes) {
    static_assert(N % 4 == 0);
    for (unsigned w = 0; w < N / 4; ++w) {
        wide[w] = 0;
        for (unsigned b = 0; b < 4; ++b)
            wide[w] |= Word(bytes[4*w + b]) << (8*b);
    }
}


struct WLive {
    const WSpec* spec;
    unsigned w = 0;
    bool aw = false;
};
struct RLive {
    const RSpec* spec;
    unsigned r = 0;
    bool ar = false;
};
struct Token {
    unsigned step, token, due;
    Code code;
};
struct Counts {
    unsigned aw = 0, w = 0, b = 0, ar = 0, r = 0, b_hold = 0, r_hold = 0;
    unsigned zero = 0, off_lane = 0, malformed_aw = 0, malformed_w = 0, premature_wlast = 0;
    unsigned align = 0, alias = 0, malformed_r = 0, malformed_last = 0;
    unsigned guard_req = 0, guard_rsp = 0, native_req = 0, native_rsp = 0, media_req = 0, media_rsp = 0;
    unsigned phy_read = 0, phy_write = 0, phy_error = 0, model_commit = 0;
    unsigned early_w = 0, early_w_hold = 0, write_pending = 0, read_while_b = 0;
    std::array<unsigned,2> lane{};
};

class Bench {
public:
    Bench() {
        for (unsigned i = 0; i < reference.size(); ++i) reference[i] = code_from_hex(codewords[i]);
        backing = {reference[0],reference[1]};
        decoded = {original(false),original(true)};
        unsigned changed = 0;
        for (unsigned i = 0; i < 64; ++i) changed += unsigned(decoded[0][i] != merged(false)[i]);
        verify(changed == 4 && addr_a == 0x5123b2b0ULL && addr_b == 0x7ffffff8ULL,
               "independent selected-lane/physical-address fixture changed");
        dut.clk = 0;
        dut.reset = 1;
        dut.s_awvalid = dut.s_wvalid = dut.s_arvalid = dut.s_bready = dut.s_rready = 0;
        dut.s_awaddr = dut.s_awid = dut.s_awlen = dut.s_awlock = 0;
        dut.s_araddr = dut.s_arid = dut.s_arlen = dut.s_arlock = 0;
        dut.s_awsize = dut.s_arsize = 3;
        dut.s_awburst = dut.s_arburst = INCR;
        dut.s_wstrb = dut.s_wlast = 0;
        pack<64>(dut.s_wdata,Beat{});
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            dut.phy_cpl_token[lane] = 0;
            pack<72>(dut.phy_cpl_rcode[lane],Code{});
        }
        for (unsigned n = 0; n < 4; ++n) {
            dut.clk = 0; dut.eval(); dut.clk = 1; dut.eval();
        }
        dut.clk = 0; dut.reset = 0; dut.eval();
    }
    void run() {
        begin(masked_a);
        send_w(0);
        verify(writer && !writer->aw, "W was not independently accepted before even offering AW");
        pack<64>(dut.s_wdata,original(true)); // invalid bus payload must not replace saved data/strobes.
        dut.s_wstrb = 0;
        dut.s_wlast = 0;
        hold(9);
        verify(!dut.s_bvalid && total.guard_req == 0 && total.native_req == 0 && total.media_req == 0,
               "unpaired W buffer issued actual guard/PHY work");
        send_aw();
        wait([&] { return pending[0] && pending[0]->step == PutA; }, "genuine old-read/decode/merged-WRITE not accepted");
        hold(18);
        verify(pending[0] && pending[0]->step == PutA && !media_done[PutA] && !native_done[PutA] &&
               !guard_done[WriteA] && !dut.s_bvalid && backing[0] == reference[0],
               "AXI B or encoded store escaped the real held matched WRITE ACK");
        release_a = true;
        wait([&] { return bool(dut.s_bvalid); }, "clean matched WRITE did not offer typed B");
        verify(backing[0] == reference[2] && decoded[0] == merged(false), "matching media ACK did not store full merged beat");
        read_job(read_a,7);
        verify(dut.s_bvalid && writer && total.read_while_b == 1,
               "same-address real narrow read did not complete with earlier B retained");
        take_b(4);

        read_job(read_b,5);
        write_job(noop,3);
        write_job(off_lane,3);
        read_job(unaligned,3);
        read_job(outside,3);
        write_job(bad_write_burst,5);
        read_job(bad_read_burst,5);
        read_job(read_error,7);
        write_job(write_error,7);
        hold(8);
        totals();
    }
    void report() const {
        std::cout << "PASS hbm3e_axi_scalar checks=" << checks << " cycles=" << cycles
                  << " aw=" << total.aw << " w=" << total.w << " b=" << total.b
                  << " ar=" << total.ar << " r=" << total.r << " b_hold=" << total.b_hold << " r_hold=" << total.r_hold
                  << " zero=" << total.zero << " off_lane=" << total.off_lane
                  << " malformed_aw=" << total.malformed_aw << " malformed_w=" << total.malformed_w
                  << " premature_wlast=" << total.premature_wlast
                  << " unaligned=" << total.align << " aperture_alias=" << total.alias
                  << " malformed_r=" << total.malformed_r << " malformed_rlast=" << total.malformed_last
                  << " guard_req=" << total.guard_req << " guard_rsp=" << total.guard_rsp
                  << " native_req=" << total.native_req << " native_rsp=" << total.native_rsp
                  << " phy_reads=" << total.phy_read << " phy_writes=" << total.phy_write
                  << " phy_returns=" << total.media_rsp << " phy_errors=" << total.phy_error
                  << " lane0=" << total.lane[0] << " lane1=" << total.lane[1]
                  << " model_commits=" << total.model_commit << " w_before_aw=" << total.early_w
                  << " early_w_hold=" << total.early_w_hold << " write_ack_hold=" << total.write_pending
                  << " read_while_b_held=" << total.read_while_b << '\n';
    }

private:
    Vtb_hbm3e_axi_scalar_top dut;
    std::array<Code,4> reference{};
    std::array<Code,2> backing{};
    std::array<Beat,2> decoded{};
    std::optional<WLive> writer;
    std::optional<RLive> reader;
    std::array<std::optional<Token>,2> pending{};
    std::array<unsigned,MediaJobs> native_tags{};
    std::array<bool,Local> guard_done{};
    std::array<bool,MediaJobs> native_done{}, media_done{};
    Counts total{};
    unsigned checks = 0, cycles = 0;
    bool release_a = false, b_held = false, r_held = false;
    void verify(bool good, const char* why) {
        ++checks;
        if (!good) throw std::runtime_error(std::string(why) + " at cycle " + std::to_string(cycles) +
            " W=" + (writer ? writer->spec->name : "idle") + " R=" + (reader ? reader->spec->name : "idle") +
            " / guard, native, PHY " + std::to_string(total.guard_rsp) + "/" +
            std::to_string(total.native_rsp) + "/" + std::to_string(total.media_rsp));
    }
    template <typename Ready> void wait(Ready f, const char* why) {
        for (unsigned n = 0; n < 900 && !f(); ++n) tick();
        verify(f(),why);
    }
    void hold(unsigned n) { while (n--) tick(); }
    void begin(const WSpec& spec) {
        verify(!writer && !dut.s_awvalid && !dut.s_wvalid, "aw/w outstanding overwritten");
        writer = WLive{&spec};
    }
    void send_aw() {
        const auto& s = *writer->spec;
        dut.s_awaddr = s.addr;
        dut.s_awid = s.id;
        dut.s_awlen = s.len;
        dut.s_awvalid = 1;
        wait([&] { return writer->aw; }, "actual AW did not accept");
    }
    void send_w(unsigned i) {
        const auto& s = *writer->spec;
        verify(i == writer->w, "host skipped a W ordinal");
        pack<64>(dut.s_wdata,w_payload(s,i));
        dut.s_wstrb = s.strobe;
        dut.s_wlast = w_last(s,i);
        dut.s_wvalid = 1;
        wait([&] { return writer->w == i+1; }, "actual W did not accept");
    }
    void take_b(unsigned delay) {
        wait([&] { return bool(dut.s_bvalid); }, "typed B never offered");
        hold(delay);
        dut.s_bready = 1;
        tick();
        dut.s_bready = 0;
        verify(!writer, "held B not truly accepted");
    }
    void write_job(const WSpec& s, unsigned delay) {
        begin(s);
        send_aw();
        for (unsigned i = 0; i <= s.len; ++i) {
            send_w(i);
            if (i < s.len) {
                hold(5);
                verify(!dut.s_bvalid, "unsupported AW burst retired after premature WLAST, not declared drain");
            }
        }
        take_b(delay);
    }
    void read_job(const RSpec& s, unsigned delay) {
        verify(!reader && !dut.s_arvalid, "AR overwrote pending read");
        reader = RLive{&s};
        dut.s_araddr = s.addr; dut.s_arid = s.id; dut.s_arlen = s.len; dut.s_arvalid = 1;
        wait([&] { return reader->ar; }, "actual AR did not accept");
        for (unsigned i = 0; i <= s.len; ++i) {
            wait([&] { return bool(dut.s_rvalid); }, "R response missing");
            hold(delay + (i % 2));
            dut.s_rready = 1;
            tick();
            dut.s_rready = 0;
            verify(i == s.len ? !reader : (reader && reader->r == i+1),
                   "real R acceptance did not pay exactly one declared beat");
        }
    }

    unsigned observe_axi() {
        const unsigned fire_aw = unsigned(dut.s_awvalid && dut.s_awready);
        const unsigned fire_w = unsigned(dut.s_wvalid && dut.s_wready);
        const unsigned fire_ar = unsigned(dut.s_arvalid && dut.s_arready);
        verify(!b_held || dut.s_bvalid, "held B withdrew without handshake");
        verify(!r_held || dut.s_rvalid, "held R withdrew without handshake");
        b_held = dut.s_bvalid && !dut.s_bready;
        r_held = dut.s_rvalid && !dut.s_rready;

        if (dut.s_bvalid) {
            verify(writer && writer->aw && writer->w == writer->spec->len+1,
                   "B appeared before the actual declared AW/W debt had drained");
            const auto& s = *writer->spec;
            verify(s.route == Local || guard_done[s.route],
                   "AXI B was offered before the real matched guard WRITE terminal");
            verify(dut.s_bid == s.id && dut.s_bresp == s.response,
                   "B held wrong original ID or exact local/media status");
            if (dut.s_bready) {
                ++total.b;
                total.zero += unsigned(&s == &noop);
                total.off_lane += unsigned(&s == &off_lane);
                writer.reset();
            } else ++total.b_hold;
        }
        if (dut.s_rvalid) {
            verify(reader && reader->ar && reader->r <= reader->spec->len,
                   "R appeared before its accepted original address or past declared beats");
            const auto& s = *reader->spec;
            verify(s.route == Local || guard_done[s.route],
                   "AXI R offered before the actual matching guard READ response");
            const bool last = reader->r == s.len;
            const Beat expected = s.response == OKAY ? narrow(decoded[s.route == ReadB],s.addr) : Beat{};
            verify(dut.s_rid == s.id && dut.s_rresp == s.response && bool(dut.s_rlast) == last,
                   "R did not preserve source ID/status and exact declared last position");
            verify(unpack<64>(dut.s_rdata) == expected,
                   "narrow R failed exact original high-lane placement, zero other lanes, or zero-data error");
            if (dut.s_rready) {
                ++total.r;
                if (&s == &read_a) {
                    verify(writer && writer->spec == &masked_a && dut.s_bvalid && !dut.s_bready,
                           "narrow readback did not progress while matching prior B was held");
                    ++total.read_while_b;
                }
                if (&s == &bad_read_burst) {
                    ++total.malformed_r;
                    total.malformed_last += unsigned(last);
                }
                if (last) {
                    total.align += unsigned(&s == &unaligned);
                    total.alias += unsigned(&s == &outside);
                    reader.reset();
                } else ++reader->r;
            } else ++total.r_hold;
        }

        if (writer && writer->spec == &masked_a && writer->w == 1 && !writer->aw) {
            verify(!dut.guard_req_valid && !dut.native_req_valid && !dut.s_bvalid,
                   "prefetched early W escaped without AW");
            ++total.early_w_hold;
        }
        if (dut.s_awvalid) {
            verify(writer && !writer->aw && dut.s_awaddr == writer->spec->addr &&
                   dut.s_awid == writer->spec->id && dut.s_awlen == writer->spec->len &&
                   dut.s_awsize == 3 && dut.s_awburst == INCR && !dut.s_awlock, "AW owner or payload changed");
            if (fire_aw) {
                writer->aw = true;
                ++total.aw;
                total.malformed_aw += unsigned(writer->spec == &bad_write_burst);
            }
        }
        if (dut.s_wvalid) {
            verify(writer && writer->w <= writer->spec->len &&
                   unpack<64>(dut.s_wdata) == w_payload(*writer->spec,writer->w) &&
                   dut.s_wstrb == writer->spec->strobe && bool(dut.s_wlast) == w_last(*writer->spec,writer->w),
                   "actual host W offer lost its ordinal/payload/last");
            if (fire_w) {
                total.early_w += unsigned(!writer->aw);
                if (writer->spec == &bad_write_burst) {
                    ++total.malformed_w;
                    total.premature_wlast += unsigned(dut.s_wlast && writer->w < writer->spec->len);
                }
                ++writer->w; ++total.w;
            }
        }
        if (dut.s_arvalid) {
            verify(reader && !reader->ar && dut.s_araddr == reader->spec->addr &&
                   dut.s_arid == reader->spec->id && dut.s_arlen == reader->spec->len &&
                   dut.s_arsize == 3 && dut.s_arburst == INCR && !dut.s_arlock, "AR owner or payload changed");
            if (fire_ar) { reader->ar = true; ++total.ar; }
        }
        return fire_aw | (fire_w << 1) | (fire_ar << 2);
    }
    void observe_guard() {
        if (dut.guard_req_valid) {
            const unsigned i = total.guard_req;
            verify(i < Local && i == total.guard_rsp, "extra native guard direction or early second client debt");
            const auto& d = guard_plan[i];
            verify(dut.guard_req_op == unsigned(d.write) && dut.guard_req_beat == d.beat && dut.guard_req_tag == i,
                   "guard received wrong beat/direction or nonadmitted action consumed tag");
            if (d.write)
                verify(writer && writer->spec->route == i && writer->aw && writer->w == 1 &&
                       dut.guard_req_strobe == writer->spec->strobe &&
                       unpack<64>(dut.guard_req_data) == w_payload(*writer->spec,0),
                       "guard original accepted WDATA/high-lane strobes changed or local invalid wrote");
            else
                verify(reader && reader->spec->route == i && reader->ar && !dut.guard_req_strobe &&
                       unpack<64>(dut.guard_req_data) == Beat{},
                       "guard READ did not come from an actual legal scalar address or changed read request shape");
            if (dut.guard_req_ready) ++total.guard_req;
        }
        if (dut.guard_rsp_valid) {
            const unsigned i = total.guard_rsp;
            verify(i < Local && i < total.guard_req, "unowned logical guard receipt");
            const auto& d = guard_plan[i];
            verify(native_done[d.terminal] && media_done[d.terminal] && dut.guard_rsp_tag == i &&
                   dut.guard_rsp_op == unsigned(d.write) && bool(dut.guard_rsp_error) == d.error &&
                   !dut.guard_rsp_corrected, "logical response not backed by the true native/PHY terminal and status");
            const Beat expected = d.write || d.error ? Beat{} : decoded[d.beat == beat_b];
            verify(unpack<64>(dut.guard_rsp_data) == expected, "guard lost independent whole-beat readback or error zeroization");
            if (dut.guard_rsp_ready) {
                guard_done[i] = true;
                ++total.guard_rsp;
            }
        }
    }
    void observe_native() {
        if (dut.native_req_valid) {
            const unsigned i = total.native_req;
            verify(i < MediaJobs && i == total.native_rsp, "extra/native offer before debt paid (even stalled)");
            const auto& m = media_plan[i];
            const unsigned beat = m.image ? beat_b : beat_a;
            verify(unsigned(m.owner) < total.guard_req && dut.native_req_beat == beat &&
                   bool(dut.native_req_write) == m.write,
                   "guard issued wrong physical beat, direction or native stage");
            const Beat expected = m.write ? merged(bool(m.image)) : Beat{};
            verify(unpack<64>(dut.native_req_data) == expected,
                   "guard did not preserve independent whole 512b RMW merge/sentinels");
            // Guard depth eight: RMW handoff flips only the phase bit
            // above three slot bits, not the already accepted slot/generation.
            if (m.write)
                verify(i > 0 && native_done[i-1] && dut.native_req_tag == (native_tags[i-1] ^ 8u),
                       "masked RMW split old READ and WRITE across different live native ownership");
            if (dut.native_req_ready) {
                native_tags[i] = dut.native_req_tag;
                ++total.native_req;
            }
        }
        if (dut.native_rsp_valid) {
            const unsigned i = total.native_rsp;
            verify(i < MediaJobs && i < total.native_req && media_done[i], "native terminal arrived before real PHY ACK");
            const auto& m = media_plan[i];
            verify(dut.native_rsp_tag == native_tags[i] && bool(dut.native_rsp_write) == m.write &&
                   bool(dut.native_rsp_error) == m.error && !dut.native_rsp_corrected,
                   "matching PHY token's native return changed identity/phase/status");
            const Beat expected = m.write || m.error ? Beat{} : decoded[m.image];
            verify(unpack<64>(dut.native_rsp_data) == expected, "native response changed exact modeled backing bytes or error zero");
            if (dut.native_rsp_ready) {
                native_done[i] = true;
                ++total.native_rsp;
            }
        }
    }
    void drive_phy() {
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned c = 0; c < 2; ++c) {
            const unsigned bit = 1u << c;
            if ((cycles + 2*c) % 5 != 1) dut.phy_cmd_ready |= bit;
            if (!pending[c] || pending[c]->due > cycles || (pending[c]->step == PutA && !release_a)) continue;
            const auto& m = media_plan[pending[c]->step];
            dut.phy_cpl_valid |= bit;
            if (m.error) dut.phy_cpl_error |= bit;
            dut.phy_cpl_token[c] = pending[c]->token;
            pack<72>(dut.phy_cpl_rcode[c],m.write ? Code{} : pending[c]->code);
        }
    }
    void observe_phy() {
        if (pending[0] && pending[0]->step == PutA && !release_a) {
            verify(backing[0] == reference[0] && !dut.phy_cpl_valid && !dut.native_rsp_valid &&
                   !dut.guard_rsp_valid && !dut.s_bvalid && !dut.s_rvalid,
                   "pending real held WRITE ACK allowed premature media, native or AXI completion");
            ++total.write_pending;
        }
        for (unsigned c = 0; c < 2; ++c) {
            const unsigned bit = 1u << c;
            if (dut.phy_cpl_valid & dut.phy_cpl_ready & bit) {
                verify(pending[c] && pending[c]->step == total.media_rsp &&
                       dut.phy_cpl_token[c] == pending[c]->token,
                       "genuine PHY ACK did not match accepted channel-local token");
                const auto& m = media_plan[pending[c]->step];
                verify(bool(dut.phy_cpl_error & bit) == m.error &&
                       unpack<72>(dut.phy_cpl_rcode[c]) == (m.write ? Code{} : backing[m.image]),
                       "actual matched media receipt changed expected direction/status or encoded readback");
                if (m.write && !m.error) {
                    verify(pending[c]->step == PutA && release_a && total.write_pending >= 18,
                           "positive store did not wait for the true delayed WRITE ACK");
                    backing[m.image] = pending[c]->code;
                    decoded[m.image] = merged(bool(m.image));
                    ++total.model_commit;
                }
                // On the matched WRITE error this model declines to commit.
                // No promise about real media or rollback is made or probed.
                media_done[pending[c]->step] = true;
                pending[c].reset();
                ++total.media_rsp;
                total.phy_error += unsigned(m.error);
            }
            if (!(dut.phy_cmd_valid & bit)) continue;
            const unsigned op = dut.phy_cmd_op[c];
            if (op != 2 && op != 3) continue; // No data debt on maintenance.
            const unsigned i = total.media_req;
            const unsigned beat = (((unsigned(dut.phy_cmd_row[c])*8 + dut.phy_cmd_bank[c])*64 +
                                    dut.phy_cmd_col[c])*2) + c;
            verify(i < MediaJobs && i < total.native_req && i == total.media_rsp && !pending[c],
                   "extra/stale physical command offer when no true native operation owned it");
            const auto& m = media_plan[i];
            verify(beat == (m.image ? beat_b : beat_a) && c == m.image && (op == 3) == m.write,
                   "actual translated PHY row/bank/column/lane or direction changed");
            const Code exact = m.write ? unpack<72>(dut.phy_cmd_wcode[c]) : backing[m.image];
            verify(!m.write || exact == reference[2+m.image], "whole physical encoded WRITE lost masked-merge bytes/sentinels");
            if (dut.phy_cmd_ready & bit) {
                pending[c] = Token{i,dut.phy_cmd_token[c],cycles+5,exact};
                ++total.media_req;
                ++total.lane[c];
                total.phy_write += unsigned(m.write);
                total.phy_read += unsigned(!m.write);
            }
        }
    }

    void tick() {
        verify(cycles < max_cycles, "directed scalar workload exceeded watchdog");
        dut.clk = 0;
        drive_phy();
        dut.eval();
        verify(!dut.axi_protocol_fault && !dut.guard_protocol_fault && !dut.phy_protocol_fault && !dut.refresh_overdue,
               "ordinary local reject or genuinely matched media error raised unrelated sticky fault");
        const unsigned ax = observe_axi();
        observe_guard();
        observe_native();
        observe_phy();
        dut.clk = 1;
        dut.eval();
        ++cycles;
        if (ax & 1u) dut.s_awvalid = 0;
        if (ax & 2u) dut.s_wvalid = 0;
        if (ax & 4u) dut.s_arvalid = 0;
    }
    void totals() {
        verify(!writer && !reader && !pending[0] && !pending[1] && !b_held && !r_held &&
               total.aw == 5 && total.w == 7 && total.b == 5 && total.ar == 6 && total.r == 8 &&
               total.zero == 1 && total.off_lane == 1 && total.align == 1 && total.alias == 1 &&
               total.malformed_aw == 1 && total.malformed_w == 3 && total.premature_wlast == 1 &&
               total.malformed_r == 3 && total.malformed_last == 1 && total.b_hold >= 22 && total.r_hold >= 41,
               "actual AXI local/error/held and declared malformed drain workload differs");
        verify(guard_done == std::array<bool,Local>{true,true,true,true,true} &&
               native_done == std::array<bool,MediaJobs>{true,true,true,true,true,true,true} && media_done == native_done &&
               total.guard_req == 5 && total.guard_rsp == 5 && total.native_req == 7 && total.native_rsp == 7 &&
               total.media_req == 7 && total.media_rsp == 7 && total.phy_read == 5 && total.phy_write == 2 &&
               total.phy_error == 2 && total.lane == std::array<unsigned,2>{3,4} && total.model_commit == 1 &&
               backing[0] == reference[2] && decoded[0] == merged(false),
               "actual guard/RMW/media workload, error attribution or positive full stored merge differs");
        verify(total.early_w == 1 && total.early_w_hold >= 9 &&
               total.write_pending >= 18 && total.read_while_b == 1,
               "actual W-before-AW, held WRITE ACK, or independent retained B/read causality missing");
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc,argv);
    try {
        Bench bench;
        bench.run();
        bench.report();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_hbm3e_axi_scalar: " << e.what() << '\n';
        return 1;
    }
}
