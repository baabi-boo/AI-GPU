// SPDX-License-Identifier: Apache-2.0
#include "Vtb_hbm3e_guarded_boot_rearm_native.h"
#include "dxa_hbm_phy_media.h"
#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>

namespace {
using Top = Vtb_hbm3e_guarded_boot_rearm_native;
namespace hbm = vortex::dxa::sim;

template <size_t N, typename Wire> auto unpack(const Wire& x) {
    std::array<std::uint8_t,N> out{};
    for (size_t i=0;i<N;++i) out[i] = std::uint8_t(x[i/4] >> (8*(i%4)));
    return out;
}
template <typename Wire, std::size_t N> void pack(Wire& x, const std::array<std::uint8_t,N>& a) {
    static_assert(N%4 == 0);
    for (size_t i=0;i<N;i+=4) {
        x[i/4] = std::uint32_t(a[i]) | (std::uint32_t(a[i+1])<<8)
            | (std::uint32_t(a[i+2])<<16) | (std::uint32_t(a[i+3])<<24);
    }
}
using DataBeat=std::array<std::uint8_t,64>;
DataBeat image_beat(std::uint32_t id,unsigned index) {
    DataBeat beat{};
    for (unsigned n=0;n<beat.size();++n)
        beat[n]=std::uint8_t((id*91u)^(index*47u)^(n*53u)^(n/4));
    return beat;
}
hbm::MediaConfig config() {
    hbm::MediaConfig c{};
    c.latency=11; c.lanes=2;
    c.windows[0]={64,256,false,true};
    return c;
}

class Bench {
    Top t;
    hbm::PhyMedia media{config()};
    unsigned cycles=0, checks=0, native_issued=0, native_paid=0;
    unsigned guard_issued=0, guard_paid=0;
    std::array<std::uint8_t,12> outgoing_tags{}, returned_tags{};
    std::optional<std::uint8_t> native_owner;
    static DataBeat reference(unsigned transfer) {
        return image_beat(71+transfer/6,(transfer%6)/2);
    }
    static unsigned beat_address(unsigned transfer) {return 1+(transfer%6)/2;}
public:
    void require(bool ok,const char* why) {
        ++checks;
        if (!ok) throw std::runtime_error(why);
    }
    void settle() {
        t.clk=0; t.phy_cmd_ready=0; t.phy_cpl_valid=0; t.phy_cpl_error=0;
        for (unsigned lane=0;lane<2;++lane) {
            if (media.ready(lane)) t.phy_cmd_ready |= 1u<<lane;
            const auto response=media.completion(lane);
            if (response) {
                t.phy_cpl_valid |= 1u<<lane;
                if (response->media_error) t.phy_cpl_error |= 1u<<lane;
            }
            t.phy_cpl_token[lane] = response ? response->token : 0;
            pack(t.phy_cpl_rcode[lane],response ? response->read_codeword : hbm::Codeword{});
        }
        t.eval();
    }
    void tick() {
        settle();
        std::array<std::optional<hbm::PhyCommand>,2> offered{};
        std::array<std::optional<std::uint8_t>,2> paid{};
        if (!t.reset) {
            require(!t.boot_protocol_fault && !t.guard_protocol_fault && !t.phy_protocol_fault,
                    "clean transport");
            if (t.mem_req_valid && t.mem_req_ready) {
                require(guard_issued < outgoing_tags.size(),"extra client request");
                const bool write=(guard_issued%2)==0;
                require(t.mem_req_op==(write ? 1 : 0) && t.mem_req_beat==beat_address(guard_issued)
                     && t.mem_req_strobe==(write ? UINT64_MAX : 0) && unpack<64>(t.mem_req_data)==
                        (write ? reference(guard_issued) : DataBeat{}),"exact client address/opcode/mask/data");
                outgoing_tags[guard_issued++]=t.mem_req_tag;
            }
            if (t.real_rsp_valid && t.real_rsp_ready) {
                require(guard_paid < returned_tags.size() && !t.real_rsp_error && !t.real_rsp_corrected,
                        "clean actual guard receipt");
                const bool write=(guard_paid%2)==0;
                require(t.real_rsp_op==(write ? 1 : 0) && unpack<64>(t.real_rsp_data)==
                    (write ? DataBeat{} : reference(guard_paid)),"exact client readback data or empty write echo");
                returned_tags[guard_paid++]=t.real_rsp_tag;
            }
            if (t.native_req_valid && t.native_req_ready) {
                const bool write=(native_issued%2)==0;
                require(!native_owner && native_issued<outgoing_tags.size(),"one true native owner per transfer");
                require(t.native_req_write==write && t.native_req_beat==beat_address(native_issued)
                    && unpack<64>(t.native_req_data)==(write ? reference(native_issued) : DataBeat{}),
                    "exact native address/write data");
                native_owner=t.native_req_tag;
                ++native_issued;
            }
            if (t.native_rsp_valid && t.native_rsp_ready) {
                const bool write=(native_paid%2)==0;
                require(native_owner && t.native_rsp_tag==*native_owner && !t.native_rsp_error
                        && !t.native_rsp_corrected && t.native_rsp_write==write
                        && unpack<64>(t.native_rsp_data)==(write ? DataBeat{} : reference(native_paid)),
                    "exact paid native identity/data");
                native_owner.reset();
                ++native_paid;
            }
            for (unsigned lane=0;lane<2;++lane) {
                const unsigned bit=1u<<lane;
                if (t.phy_cpl_valid & t.phy_cpl_ready & bit) paid[lane]=t.phy_cpl_token[lane];
                if (t.phy_cmd_valid & t.phy_cmd_ready & bit) {
                    require(t.phy_cmd_op[lane] <= unsigned(hbm::PhyOp::refresh),"ordinary HBM opcode");
                    offered[lane]=hbm::PhyCommand{hbm::PhyOp(t.phy_cmd_op[lane]),t.phy_cmd_bank[lane],
                        t.phy_cmd_row[lane],t.phy_cmd_col[lane],t.phy_cmd_token[lane],
                        unpack<hbm::codeword_size>(t.phy_cmd_wcode[lane])};
                }
            }
        }
        t.clk=1; t.eval();
        for (unsigned lane=0;lane<2;++lane)
            if (paid[lane]) require(media.pay(lane,*paid[lane]),"actual PHY payment");
        for (unsigned lane=0;lane<2;++lane)
            if (offered[lane]) require(media.accept(lane,*offered[lane]),"actual PHY accept");
        require(media.advance(),"modeled media edge");
        ++cycles;
        settle();
    }
    template<typename Predicate> void await(Predicate p,const char* why) {
        settle();
        for (unsigned i=0; i<350 && !p(); ++i) tick();
        require(p(),why);
    }
    void image(std::uint32_t id) {
        t.boot_start_id=id; t.boot_start_valid=1;
        await([&]{return t.boot_start_ready;},"new boot accepted");
        tick(); t.boot_start_valid=0;
        for (unsigned i=0;i<3;++i) {
            const unsigned addr=64*(i+1);
            t.boot_data_id=id; t.boot_data_addr=addr; t.boot_data_valid=1;
            pack(t.boot_data,image_beat(id,i));
            await([&]{return t.boot_data_ready;},"native image beat accepted");
            require(t.boot_next_addr==addr,"native image address");
            tick(); t.boot_data_valid=0;
        }
        await([&]{return t.boot_rsp_valid;},"native proof offered");
        for (unsigned i=0;i<7;++i) {
            require(t.boot_rsp_status==0 && t.boot_rsp_id==id && t.boot_rsp_verified_beats==3
                && t.boot_rsp_committed_beats==3 && !t.boot_rsp_fault_addr_valid
                && !t.boot_mount_fire && !t.boot_mounted,"fresh proof held");
            tick();
        }
        t.boot_rsp_ready=1; settle();
        require(t.boot_mount_fire,"source mounts only on real payment");
        tick(); t.boot_rsp_ready=0;
        require(t.boot_mounted && media.idle() && !t.real_rsp_valid
            && !native_owner && native_issued==native_paid && guard_issued==guard_paid,"physical traffic drained");
    }
    void run() {
        t.reset=1; t.transport_ready=1; t.transport_fault=0;
        t.rearm_valid=0; t.rearm_retired_id=0; t.lower_idle=0;
        t.boot_start_valid=0; t.boot_data_valid=0; t.boot_rsp_ready=0;
        t.guard_request_allow=1; t.guard_return_allow=1; t.extra_valid=0;
        tick(); t.reset=0; tick();
        image(71);
        t.rearm_valid=1; t.rearm_retired_id=71;
        settle(); require(!t.rearm_ready,"no drain witness means no rearm");
        t.lower_idle=media.idle() && native_issued==native_paid && guard_issued==guard_paid;
        settle(); require(t.rearm_ready,"exact retirement plus real lower drain");
        tick(); t.rearm_valid=0; t.lower_idle=0;
        require(!t.boot_mounted && !t.boot_start_ready,"rearm interlock");
        tick();
        image(72);
        for (unsigned i=0;i<outgoing_tags.size();++i) {
            const unsigned expected=i<6 ? i : 0x80+(i-6);
            require(outgoing_tags[i]==expected && returned_tags[i]==expected,"actual disjoint client tag banks");
        }
        const auto& stats=media.stats();
        require(native_issued==12 && native_paid==12 && guard_issued==12 && guard_paid==12
            && stats.read_commands==6 && stats.write_commands==6 && stats.paid_completions==12
            && stats.committed_writes==6 && !stats.paid_media_errors,"exact real traffic across both images");
        t.rearm_valid=1; t.rearm_retired_id=72; t.lower_idle=1; settle();
        require(!t.rearm_ready && t.boot_mounted,"cannot recycle to a third image");
        std::cout << "P229_GUARDED_BOOT_REARM_NATIVE_PASS checks=" << checks << " cycles=" << cycles
                  << " image_mounts=2 guard_pay=12 native_pay=12 phy_pay=12\n";
        t.final();
    }
};
}

int main() {
    try { Bench{}.run(); }
    catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
}
