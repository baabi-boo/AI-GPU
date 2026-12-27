// SPDX-License-Identifier: Apache-2.0
#include "dxa_cold_kpair_sim_runner.h"
#include "VVX_dxa_v2_guarded_cold_kpair_tile.h"

#include <array>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <type_traits>
#include <tuple>
#include <utility>

#if defined(AIGPU_DXA_SECOND_SOURCE_WINDOWS) && !defined(AIGPU_DXA_SECOND_TMEM_LEASE_RETIRE)
#error "second source windows require the exact paid second retirement chain"
#endif

#ifndef AIGPU_DXA_RAW_PROFILE
#define AIGPU_DXA_RAW_PROFILE 0
#endif
static_assert(AIGPU_DXA_RAW_PROFILE>=0 && AIGPU_DXA_RAW_PROFILE<=3,
              "unsupported product decoder selection");

namespace vortex::dxa::cold_kpair::sim {
namespace {
using Tile=VVX_dxa_v2_guarded_cold_kpair_tile;
namespace backend=::vortex::dxa::sim;
using Ready=std::array<bool,7>;

template<class Wide,std::size_t N>
void to_wire(Wide& wire,const std::array<std::uint8_t,N>& bytes) {
    static_assert(N%4==0);
    for(std::size_t i=0;i<N;i+=4)
        wire[i/4]=std::uint32_t(bytes[i])|(std::uint32_t(bytes[i+1])<<8)|
                  (std::uint32_t(bytes[i+2])<<16)|(std::uint32_t(bytes[i+3])<<24);
}

template<class Bytes=backend::Codeword,class Wide>
Bytes from_wire(const Wide& wire) {
    Bytes bytes{};
    for(std::size_t i=0;i<bytes.size();++i)
        bytes[i]=std::uint8_t(wire[i/4]>>(8*(i%4)));
    return bytes;
}

void drive_command(Tile& t,const std::optional<Offer>& offer) {
    t.prepare_valid=0; t.boot_start_valid=0; t.boot_data_valid=0; t.import_valid=0;
    t.compute_valid=0; t.auth_valid=0; t.auth_secondary_slot=0; t.export_cmd_valid=0; t.verify_cmd_valid=0;
    if(!offer)
        return;
    std::visit([&](const auto& cmd) {
        using T=std::decay_t<decltype(cmd)>;
        if constexpr(std::is_same_v<T,Prepare>) {
            t.prepare_id=cmd.id;t.prepare_valid=1;
        } else if constexpr(std::is_same_v<T,BootStart>) {
            t.boot_start_id=cmd.id;t.boot_start_valid=1;
        } else if constexpr(std::is_same_v<T,BootData>) {
            t.boot_data_id=cmd.id;t.boot_data_addr=cmd.address;
            to_wire(t.boot_data,cmd.bytes);t.boot_data_valid=1;
        } else if constexpr(std::is_same_v<T,Import>) {
            t.import_epoch=cmd.epoch;t.import_base=cmd.address;
            t.import_bytes=cmd.bytes;t.import_tag=cmd.tag;t.import_expected_crc32=cmd.decoded_crc32;
            t.import_codec=static_cast<std::uint8_t>(cmd.codec);t.import_crc_present=cmd.crc_present;t.import_valid=1;
        } else if constexpr(std::is_same_v<T,Compute>) {
            t.compute_epoch=cmd.epoch;t.compute_desc_id=cmd.descriptor;t.compute_valid=1;
        } else if constexpr(std::is_same_v<T,Authorize>) {
            t.auth_epoch=cmd.epoch;t.auth_secondary_slot=cmd.slot==DestinationSlot::secondary;t.auth_valid=1;
        } else if constexpr(std::is_same_v<T,Export>) {
            t.export_cmd_epoch=cmd.epoch;t.export_cmd_desc_id=cmd.descriptor;
            t.export_cmd_tag=cmd.tag;t.export_cmd_valid=1;
        } else if constexpr(std::is_same_v<T,Verify>) {
            t.verify_cmd_epoch=cmd.epoch;t.verify_cmd_desc_id=cmd.descriptor;
            t.verify_cmd_export_tag=cmd.export_tag;t.verify_cmd_tag=cmd.tag;t.verify_cmd_valid=1;
        }
    },offer->command);
}

bool command_taken(const Tile& t) {
    return (t.prepare_valid && t.prepare_ready) || (t.boot_start_valid && t.boot_start_ready) ||
        (t.boot_data_valid && t.boot_data_ready) || (t.import_valid && t.import_ready) ||
        (t.compute_valid && t.compute_ready) || (t.auth_valid && t.auth_ready) ||
        (t.export_cmd_valid && t.export_cmd_ready) || (t.verify_cmd_valid && t.verify_cmd_ready);
}

void drive_responses(Tile& t,const Ready& r) {
    t.prepare_rsp_ready=r[0];t.boot_rsp_ready=r[1];t.result_ready=r[2];t.write_rsp_ready=r[3];
    t.auth_rsp_ready=r[4];t.export_rsp_ready=r[5];t.verify_rsp_ready=r[6];
}

Ready visible_responses(const Tile& t) {
    return {bool(t.prepare_rsp_valid),bool(t.boot_rsp_valid),bool(t.result_valid),bool(t.write_rsp_valid),
            bool(t.auth_rsp_valid),bool(t.export_rsp_valid),bool(t.verify_rsp_valid)};
}

Receipt read_response(const Tile& t,ReportKind kind) {
    switch(kind) {
        case ReportKind::prepare:return PrepareReport{t.prepare_rsp_id,t.prepare_rsp_status,
            t.prepare_rsp_stock_seen,t.prepare_rsp_alloc_status,t.prepare_rsp_query_status};
        case ReportKind::boot:return BootReport{t.boot_rsp_id,t.boot_rsp_status,t.boot_rsp_committed_beats,
            t.boot_rsp_verified_beats,bool(t.boot_rsp_fault_addr_valid),t.boot_rsp_fault_addr};
        case ReportKind::import_frame:return ImportReport{t.result_epoch,t.result_tag,t.result_status,
            t.result_de_status,t.result_gzip_status,t.result_tmem_paid,t.result_row_qualified,bool(t.result_de_paid),
            bool(t.result_verified_raw_codec_paid),bool(t.result_verified_raw_decoder_paid),
            t.result_verified_raw_codec_status,t.result_verified_raw_decoder_status,
            static_cast<FrameCodec>(t.result_record_codec)};
        case ReportKind::compute:return ComputeReport{t.write_rsp_epoch,t.write_rsp_desc_id,
            t.write_rsp_status,t.write_rsp_st_status,t.write_rsp_write_mask,bool(t.write_rsp_tile_paid),
            bool(t.write_rsp_tile_array_paid),bool(t.write_rsp_st_paid)};
        case ReportKind::authorize:return AuthorizeReport{t.auth_rsp_epoch,t.auth_rsp_tag,t.auth_rsp_status,
            t.auth_rsp_cfg_status,bool(t.auth_rsp_cfg_paid)};
        case ReportKind::export_result:return ExportReport{t.export_rsp_epoch,t.export_rsp_dst,
            t.export_rsp_desc_id,t.export_rsp_tag,t.export_rsp_status,t.export_rsp_verified_bytes,
            t.export_rsp_write_status,bool(t.export_rsp_write_paid),bool(t.export_rsp_write_error),
            bool(t.export_rsp_write_corrected)};
        case ReportKind::verify:return VerifyReport{t.verify_rsp_epoch,t.verify_rsp_dst,
            t.verify_rsp_desc_id,t.verify_rsp_export_tag,t.verify_rsp_tag,t.verify_rsp_status,
            t.verify_rsp_verified_bytes,t.verify_rsp_cfg_status,t.verify_rsp_read_status,
            bool(t.verify_rsp_cfg_paid),bool(t.verify_rsp_read_paid),bool(t.verify_rsp_read_error),
            bool(t.verify_rsp_read_corrected)};
    }
    throw std::logic_error("unrecognized typed report kind");
}

template<class T> auto receipt_fields(const T& r) {
    if constexpr(std::is_same_v<T,PrepareReport>)
        return std::tie(r.id,r.status,r.stock_seen,r.alloc_status,r.query_status);
    else if constexpr(std::is_same_v<T,BootReport>)
        return std::tie(r.id,r.status,r.committed,r.verified,r.fault_address_valid,r.fault_address);
    else if constexpr(std::is_same_v<T,ImportReport>)
        return std::tie(r.epoch,r.tag,r.status,r.de_status,r.gzip_status,r.tmem_paid,r.row_qualified,r.de_paid,
                        r.raw_codec_paid,r.raw_decoder_paid,r.raw_codec_status,r.raw_decoder_status,r.record_codec);
    else if constexpr(std::is_same_v<T,ComputeReport>)
        return std::tie(r.epoch,r.descriptor,r.status,r.store_status,r.write_mask,r.tile_paid,r.array_paid,r.store_paid);
    else if constexpr(std::is_same_v<T,AuthorizeReport>)
        return std::tie(r.epoch,r.tag,r.status,r.config_status,r.config_paid);
    else if constexpr(std::is_same_v<T,ExportReport>)
        return std::tie(r.epoch,r.dst,r.descriptor,r.tag,r.status,r.bytes,r.write_status,
                        r.write_paid,r.write_error,r.write_corrected);
    else
        return std::tie(r.epoch,r.dst,r.descriptor,r.export_tag,r.tag,r.status,r.bytes,r.config_status,r.read_status,
                        r.config_paid,r.read_paid,r.read_error,r.read_corrected);
}

bool same_receipt(const Receipt& a,const Receipt& b) {
    if(a.index()!=b.index()) return false;
    return std::visit([&](const auto& fields) {
        using T=std::decay_t<decltype(fields)>;
        return receipt_fields(fields)==receipt_fields(std::get<T>(b));
    },a);
}

void drive_phy(Tile& t,const backend::PhyMedia& media) {
    t.phy_cmd_ready=0;t.phy_cpl_valid=0;t.phy_cpl_error=0;
    for(std::size_t lane=0;lane<2;++lane) {
        if(media.ready(lane)) t.phy_cmd_ready|=1u<<lane;
        t.phy_cpl_token[lane]=0;
        const auto cpl=media.completion(lane);
        to_wire(t.phy_cpl_rcode[lane],cpl ? cpl->read_codeword : backend::Codeword{});
        if(cpl) {
            t.phy_cpl_valid|=1u<<lane;
            t.phy_cpl_token[lane]=cpl->token;
            if(cpl->media_error) t.phy_cpl_error|=1u<<lane;
        }
    }
}


#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
struct SourcePins {
    SourceTagLedgers retired{},current{};
    std::uint64_t feed=0,cfg_base=0,cfg_end=0,guard_beat=0;
    std::uint16_t cfg_tag=0,cfg_rsp_tag=0,guard_tag=0,guard_rsp_tag=0;
    std::uint8_t cfg_take=0,cfg_pay=0,cfg_status=0,cfg_enable=0,cfg_read=0,cfg_write=0;
    std::uint8_t install=0,rollback=0,revoke=0,guard_take=0,guard_pay=0,foreign=0;
    bool install_take=false,install_pay=false,consume=false,handoff=false,close_take=false,close_pay=false;
    bool ack=false,closed=false,fault=false,active=false;
};

SourcePins source_pins(const Tile& t) {
    SourcePins p;
    for(unsigned lane=0;lane<2;++lane)
        for(unsigned i=0;i<8;++i) {
            p.retired[lane][i]=t.second_source_retired_guard_full[lane*8+i];
            p.current[lane][i]=t.second_source_current_guard_full[lane*8+i];
        }
    p.feed=t.second_source_feed_audit;
    p.cfg_base=t.second_source_cfg_base;p.cfg_end=t.second_source_cfg_end;
    p.guard_beat=t.second_source_guard_req_beat;
    p.cfg_tag=t.second_source_cfg_tag;p.cfg_rsp_tag=t.second_source_cfg_rsp_tag;
    p.guard_tag=t.second_source_guard_req_tag;p.guard_rsp_tag=t.second_source_guard_rsp_tag;
    p.cfg_take=t.second_source_cfg_req_take;p.cfg_pay=t.second_source_cfg_rsp_take;
    p.cfg_status=t.second_source_cfg_rsp_status;p.cfg_enable=t.second_source_cfg_enable;
    p.cfg_read=t.second_source_cfg_read;p.cfg_write=t.second_source_cfg_write;
    p.install=t.second_source_actual_install;p.rollback=t.second_source_actual_rollback;p.revoke=t.second_source_actual_revoke;
    p.guard_take=t.second_source_guard_req_take;p.guard_pay=t.second_source_guard_rsp_take;
    p.foreign=t.second_source_foreign_head;
    p.install_take=t.second_source_install_cmd_valid && t.second_source_install_cmd_ready;
    p.install_pay=t.second_source_install_rsp_valid && t.second_source_install_rsp_ready;
    p.consume=t.second_source_consumed;p.handoff=t.second_source_cfg_close_selected;
    p.close_take=t.second_source_close_cmd_valid && t.second_source_close_cmd_ready;
    p.close_pay=t.second_source_close_rsp_valid && t.second_source_close_rsp_ready;
    p.ack=t.second_source_close_ack;p.closed=t.second_source_closed;
    p.fault=t.second_source_protocol_fault;p.active=t.second_source_data_active;
    return p;
}

void save_source_edge(const SourcePins& p,RunResult& out) {
    auto& a=out.second_source;
    const auto cycle=out.cycles;
    const auto once=[&](bool take,std::uint32_t& record) {
        if(!take) return;
        if(record) a.invalid=true;
        else record=cycle;
    };
    once(p.install_take,a.install_cmd);once(p.install_pay,a.install_paid);
    once(p.consume,a.consume);once(p.close_take,a.close_cmd);
    once(p.close_pay,a.close_paid);once(p.ack,a.ack);
    if(p.handoff && !a.handoff) a.handoff=cycle;
    a.closed=p.closed;a.fault|=p.fault;
    a.invalid|=(bool(a.handoff) && !p.handoff) ||
        (p.consume && (!a.install_paid || a.install_paid>=cycle || p.cfg_take || p.cfg_pay)) ||
        (p.handoff && (p.active || !a.terminal_cycle || p.guard_take)) ||
        (p.close_take && (!a.handoff || !out.second_tmem_retire_audit.reuse_cycle)) ||
        (p.ack && (!a.close_paid || a.close_paid>=cycle || a.raw_revoked!=3 || !p.closed));
    if(a.consume && a.consume<cycle && a.retired!=p.retired) a.invalid=true;
    a.retired=p.retired;a.current=p.current;

    constexpr std::uint64_t byte_pay=std::uint64_t{1}<<53,byte_last=std::uint64_t{1}<<52;
    constexpr std::uint64_t terminal=std::uint64_t{1}<<43;
    if(p.feed&byte_pay) {
        if(!a.consume || a.terminal_cycle || a.byte_count>=a.bytes.size() ||
           a.byte_count>=a.expected_bytes || ((p.feed&byte_last)!=0)!=(a.byte_count+1==a.expected_bytes))
            a.invalid=true;
        else {
            a.bytes[a.byte_count++]=std::uint8_t((p.feed>>44)&0xffu);
            if(p.feed&byte_last) a.last_cycle=cycle;
        }
    }
    if(p.feed&terminal) {
        if(a.terminal_cycle || !a.consume || (p.feed>>54)!=0) a.invalid=true;
        else {
            a.terminal_cycle=cycle;a.terminal_tag=std::uint8_t((p.feed>>35)&0xffu);
            a.terminal_status=std::uint8_t((p.feed>>33)&3u);
            a.terminal_bytes=std::uint32_t((p.feed>>1)&0xffffffffu);
            a.terminal_corrected=(p.feed&1u)!=0;
            a.invalid|=a.terminal_tag!=a.source_tag || a.terminal_bytes!=a.byte_count ||
                (a.terminal_status==0 && (a.byte_count!=a.expected_bytes || !a.last_cycle ||
                                         a.last_cycle>=cycle || a.terminal_corrected));
        }
    }

    const auto add_cfg=[&](const SourceCfgEvent& event) {
        if(a.cfg_count==a.cfg.size()) a.invalid=true;
        else a.cfg[a.cfg_count++]=event;
    };
    const auto add_guard=[&](const SourceGuardEvent& event) {
        if(a.guard_count==a.guard.size()) a.invalid=true;
        else a.guard[a.guard_count++]=event;
    };
    bool revoke = a.close_cmd != 0;
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
    // The error transfer is distinct from an ordinary close. Credit
    // either one only on the corresponding post-mux native payments.
    if (out.second_source_error.cmd_cycle) {
        a.invalid |= revoke || a.close_paid || a.closed || a.ack || !a.handoff || !a.consume
            || a.raw_installed != 3 || a.raw_rollback || !out.second_read_failure.paid
            || out.second_source_error.cmd_cycle >= cycle;
        revoke = true;
    }
#endif
    for(unsigned lane=0;lane<2;++lane) {
        const auto bit=std::uint8_t(1u<<lane);
        const auto wanted=std::uint8_t(a.install_tags>>(8*lane));
        if(p.cfg_take&bit) {
            const SourceCfgEvent x{cycle,std::uint32_t(p.cfg_base>>(32*lane)),
                std::uint32_t(p.cfg_end>>(32*lane)),std::uint8_t(lane),0,
                std::uint8_t(p.cfg_tag>>(8*lane)),0,0,
                bool(p.cfg_enable&bit),bool(p.cfg_read&bit),bool(p.cfg_write&bit)};
            const bool installing=x.enable && x.read && !x.write && x.base==source_begin && x.end==source_end
                && x.tag==wanted && a.install_cmd && !a.install_paid && !(a.raw_installed&bit);
            const bool removing=!x.enable && !x.read && !x.write && !x.base && !x.end &&
                x.tag==source_disable_tag(wanted) && ((revoke && a.handoff && !(a.raw_revoked&bit)) ||
                (!a.consume && (a.raw_installed&bit) && !(a.raw_rollback&bit)));
            if((a.cfg_pending&bit) || (!installing && !removing)) a.invalid=true;
            a.cfg_pending_commands[lane]=x;a.cfg_pending|=bit;
            add_cfg(x);
        }
        const auto proof=std::uint8_t(((p.install&bit)?1u:0u)|((p.rollback&bit)?2u:0u)|((p.revoke&bit)?4u:0u));
        if(p.cfg_pay&bit) {
            const SourceCfgEvent x{cycle,0,0,std::uint8_t(lane),1,std::uint8_t(p.cfg_rsp_tag>>(8*lane)),
                std::uint8_t((p.cfg_status>>(2*lane))&3u),proof,false,false,false};
            const auto& prior=a.cfg_pending_commands[lane];
            if(!(a.cfg_pending&bit) || prior.cycle>=cycle || prior.tag!=x.tag ||
                (prior.enable ? (x.status!=0 || proof!=1 || (a.raw_installed&bit))
                              : (x.status!=1 || proof!=(revoke?4:2) ||
                                    ((revoke?a.raw_revoked:a.raw_rollback)&bit))))
                a.invalid=true;
            if(proof==1) a.raw_installed|=bit;
            if(proof==2) a.raw_rollback|=bit;
            if(proof==4) a.raw_revoked|=bit;
            a.cfg_pending=std::uint8_t(a.cfg_pending&~bit);
            add_cfg(x);
        } else if(proof) a.invalid=true;

        if(p.guard_take&bit) {
            const auto tag=std::uint8_t(p.guard_tag>>(lane*8));
            const auto beat=std::uint32_t((p.guard_beat>>(lane*25))&0x1ffffffu);
            const auto begin=std::uint64_t(beat)*beat_bytes;
            if(!a.consume || a.terminal_cycle || !p.active || (a.guard_pending&bit) || (tag&1u)!=lane
                || tag_class_seen(a.retired,lane,tag) || tag_class_seen(a.tracked,lane,tag) ||
                begin<source_begin || begin>=source_begin+a.expected_bytes)
                a.invalid=true;
            record_tag(a.tracked,lane,tag);a.guard_pending_tags[lane]=tag;a.guard_pending|=bit;
            add_guard({cycle,beat,std::uint8_t(lane),0,tag});
        }
        if(p.guard_pay&bit) {
            const auto tag=std::uint8_t(p.guard_rsp_tag>>(lane*8));
            const bool exact=(a.guard_pending&bit) && a.guard_pending_tags[lane]==tag &&
                !(p.foreign&bit) && !(p.guard_take&bit);
            if(!exact) a.invalid=true;
            else a.guard_pending=std::uint8_t(a.guard_pending&~bit);
            add_guard({cycle,0,std::uint8_t(lane),1,tag});
        }
    }
    a.invalid|=p.foreign!=0 || (p.closed && (p.guard_take || p.guard_pay || p.cfg_take || p.cfg_pay));
}

#endif

struct PhyEdge {
    std::array<std::optional<std::uint32_t>,2> payments{};
    std::array<std::optional<backend::PhyCommand>,2> accepts{};
    bool bad_opcode=false;
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
    std::optional<SourcePins> source;
#endif
};

PhyEdge sample_phy(const Tile& t,[[maybe_unused]] const RunResult& out) {
    PhyEdge sample;
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
    if(out.second_source.enabled) sample.source=source_pins(t);
#endif
    for(std::size_t lane=0;lane<2;++lane) {
        const unsigned bit=1u<<lane;
        if(t.phy_cpl_valid&t.phy_cpl_ready&bit) sample.payments[lane]=t.phy_cpl_token[lane];
        if(t.phy_cmd_valid&t.phy_cmd_ready&bit) {
            const auto op=t.phy_cmd_op[lane];
            if(op>std::uint8_t(backend::PhyOp::refresh)) {
                sample.bad_opcode=true;
                continue;
            }
            sample.accepts[lane]=backend::PhyCommand{backend::PhyOp(op),t.phy_cmd_bank[lane],
                t.phy_cmd_row[lane],t.phy_cmd_col[lane],t.phy_cmd_token[lane],
                from_wire(t.phy_cmd_wcode[lane])};
        }
    }
    return sample;
}

bool commit_phy(const PhyEdge& edge,backend::PhyMedia& media,[[maybe_unused]] RunResult& out) {
    // Rejected model events latch a diagnostic. Keep it local so a
    // separate lane's valid event on this same clock still takes effect.
    bool good=!edge.bad_opcode;
    for(std::size_t lane=0;lane<edge.payments.size();++lane) {
        if(!edge.payments[lane]) continue;
        auto staged=media;
        if(staged.pay(lane,*edge.payments[lane])) media=std::move(staged);
        else good=false;
    }
    for(std::size_t lane=0;lane<edge.accepts.size();++lane) {
        if(!edge.accepts[lane]) continue;
        auto staged=media;
        if(staged.accept(lane,*edge.accepts[lane])) media=std::move(staged);
        else good=false;
    }
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
    if(edge.source) {
        save_source_edge(*edge.source,out);
        good&=!out.second_source.invalid;
    }
#endif
    return good;
}
#ifdef AIGPU_DXA_PAID_BOOT_REARM
void run_rearm(Tile& t,backend::PhyMedia& media,RunResult& out,
               unsigned hold_cycles,std::uint32_t budget,const SecondImportCase* second) {
    enum class Phase { authorize, start, image, report, done };
    Phase phase=Phase::authorize;
    const auto old_id=out.paid_source_retire->boot_id;
    if(!old_id || old_id==std::numeric_limits<std::uint32_t>::max()) {
        out.adapter_fault=true;
        return;
    }
    const auto new_id=old_id+1;
    unsigned beat=0;
    while(out.cycles<budget && !out.adapter_fault && phase!=Phase::done) {
        t.clk=0;
        drive_command(t,{});
        drive_responses(t,{});
        t.rearm_request_valid=phase==Phase::authorize;
        t.rearm_retired_id=phase==Phase::authorize ? old_id : 0u;
        t.boot_start_valid=phase==Phase::start;
        t.boot_start_id=phase==Phase::start ? new_id : 0u;
        if(phase==Phase::image) {
            t.boot_data_valid=1;
            t.boot_data_id=new_id;
            t.boot_data_addr=source_begin+64*beat;
            std::array<std::uint8_t,64> fresh{};
            for(unsigned i=0;i<fresh.size();++i) {
                const auto offset=beat*fresh.size()+i;
                if(second)
                    fresh[i]=offset<second->length ? second->bytes[offset] : 0u;
                else
                    fresh[i]=std::uint8_t((new_id>>(8*(i%4)))^(0x47u*(1+beat))^(i*0x5du));
            }
            to_wire(t.boot_data,fresh);
        }
        t.boot_rsp_ready=phase==Phase::report && out.held_rearmed_boot_samples>=hold_cycles;
        drive_phy(t,media);t.eval();
        const auto pins=sample_phy(t,out);
        const bool rearm=t.rearm_request_valid && t.rearm_request_ready;
        const bool boot=t.boot_start_valid && t.boot_start_ready;
        const bool data=t.boot_data_valid && t.boot_data_ready;
        const bool pay=t.boot_rsp_valid && t.boot_rsp_ready;
        std::optional<BootReport> proof;
        if(t.boot_rsp_valid)
            proof=BootReport{t.boot_rsp_id,t.boot_rsp_status,t.boot_rsp_committed_beats,t.boot_rsp_verified_beats,
                            bool(t.boot_rsp_fault_addr_valid),t.boot_rsp_fault_addr};
        const bool invalid=t.protocol_fault || t.source_open || t.published || t.allocation_live ||
            !t.write_close_complete || t.dest_grant_live || t.host_result_valid || t.source_retire_rsp_valid ||
            (t.second_boot_lifetime != out.accepted_boot_rearm) ||
            (data && t.boot_next_addr!=source_begin+64*beat) ||
            (proof && (phase!=Phase::report || proof->id!=new_id || proof->status!=0 ||
                       proof->committed!=3 || proof->verified!=3 || proof->fault_address_valid || proof->fault_address)) ||
            (out.held_rearmed_boot_samples && phase==Phase::report && !proof);
        t.clk=1;t.eval();++out.cycles;
        const bool phy_good=commit_phy(pins,media,out);
        const bool advanced=media.advance();
        // Count the actual handshakes even if this same clock also
        // exposed a protocol or modeled transport fault.
        out.accepted_commands+=unsigned(rearm)+unsigned(boot)+unsigned(data);
        out.sampled_report_payments+=unsigned(pay);
        out.accepted_boot_rearm|=rearm;
        if(pay) out.sampled_rearmed_boot=proof;
        out.adapter_fault|=invalid || !phy_good || !advanced;
        if(out.adapter_fault)
            break;
        if(rearm) {
            phase=Phase::start;
        } else if(boot) {
            phase=Phase::image;
        } else if(data) {
            if(++beat==3) phase=Phase::report;
        } else if(pay) {
            phase=Phase::done;
        } else if(proof) {
            ++out.held_rearmed_boot_samples;
        }
    }
    out.boot_rearm_timed_out=phase!=Phase::done && out.cycles>=budget && !out.adapter_fault;
    t.clk=0;drive_command(t,{});drive_responses(t,{});
    t.rearm_request_valid=0;t.rearm_retired_id=0;t.eval();
    out.adapter_fault|=phase!=Phase::done || !out.sampled_rearmed_boot || t.boot_rsp_valid || t.protocol_fault ||
        t.source_open || t.allocation_live || t.published || !t.second_boot_lifetime;
    if(!out.adapter_fault)
        out.paid_rearmed_boot=out.sampled_rearmed_boot;
}
#endif

#ifdef AIGPU_DXA_SECOND_TMEM_LEASE_RETIRE
NativeSecondStockSample native_second_stock_sample(const Tile& t,std::uint32_t cycle) {
    return {cycle,t.second_tmem_native_op,bool(t.second_tmem_native_take),bool(t.second_tmem_native_query_valid),
            t.second_tmem_native_req,t.second_tmem_native_rsp,t.second_tmem_native_query_entry};
}
bool native_second_stock_present(const Tile& t) {
    return t.second_tmem_native_take || t.second_tmem_native_op || t.second_tmem_native_req || t.second_tmem_native_rsp
        || t.second_tmem_native_query_valid || t.second_tmem_native_query_entry;
}
#endif

#ifdef AIGPU_DXA_SECOND_STOCK_LEASE
void run_second_stock_lease(Tile& t,backend::PhyMedia& media,RunResult& out,
                            unsigned hold_cycles,std::uint32_t budget,[[maybe_unused]] bool audit_tmem) {
    enum class Phase { setup, report, confirm, done };
    Phase phase=Phase::setup;
    const auto old_id=out.paid_lease_retire->prepare_id;
    const auto boot_id=out.paid_rearmed_boot->id;
    if(!old_id || old_id==std::numeric_limits<std::uint32_t>::max() || !boot_id) {
        out.adapter_fault=true;
        return;
    }
    const auto new_id=old_id+1;
    while(out.cycles<budget && !out.adapter_fault && phase!=Phase::done) {
        t.clk=0;drive_command(t,{});drive_responses(t,{});
        t.prepare_valid=phase==Phase::setup;t.prepare_id=phase==Phase::setup ? new_id : 0u;
        t.prepare_rsp_ready=phase==Phase::report && out.held_second_stock_lease_samples>=hold_cycles;
        drive_phy(t,media);t.eval();
        const auto pins=sample_phy(t,out);
        const bool take=t.prepare_valid && t.prepare_ready;
        const bool pay=t.prepare_rsp_valid && t.prepare_rsp_ready;
        std::optional<PrepareReport> offered;
        if(t.prepare_rsp_valid)
            offered=PrepareReport{t.prepare_rsp_id,t.prepare_rsp_status,t.prepare_rsp_stock_seen,
                                  t.prepare_rsp_alloc_status,t.prepare_rsp_query_status};
        const bool confirm=t.second_stock_lease_confirmed;
        bool wrong_audit=false;
#ifdef AIGPU_DXA_SECOND_TMEM_LEASE_RETIRE
        if(audit_tmem) {
            auto& audit=out.second_tmem_retire_audit;
            const auto cycle=out.cycles+1;
            if(take) {
                wrong_audit|=bool(audit.setup_cmd_cycle);
                audit.setup_cmd_cycle=cycle;
            }
            if(native_second_stock_present(t))
                wrong_audit|=phase!=Phase::report || !audit.setup_cmd_cycle || cycle<=audit.setup_cmd_cycle
                    || !append_second_stock_sample(audit.setup,native_second_stock_sample(t,cycle),false);
            if(pay) {
                wrong_audit|=audit.setup.size!=4 || bool(audit.setup_paid_cycle) || audit.setup.samples[3].cycle>=cycle;
                audit.setup_paid_cycle=cycle;
            }
            wrong_audit|=t.second_tmem_lower_cmd_take || t.second_tmem_lower_rsp_take
                || t.second_tmem_retire_fenced || t.second_tmem_retire_rsp_valid || t.second_tmem_retire_reuse_witness;
        }
#endif
        const bool bad=wrong_audit || t.protocol_fault || !t.second_boot_lifetime || t.source_open || t.import_ready ||
            t.published || t.dest_grant_live || t.host_result_valid || !t.write_close_complete ||
            (t.allocation_live != (phase==Phase::confirm)) ||
            (offered && (phase!=Phase::report || offered->id!=new_id || offered->status!=0 ||
                        offered->stock_seen!=3 || offered->alloc_status!=0 || offered->query_status!=0)) ||
            (out.held_second_stock_lease_samples && phase==Phase::report && !offered) ||
            (confirm && (phase!=Phase::confirm || t.second_stock_lease_prepare_id!=new_id ||
                         t.second_stock_lease_boot_id!=boot_id || !out.sampled_second_stock_lease));
        t.clk=1;t.eval();++out.cycles;
        const bool phy_good=commit_phy(pins,media,out);
        const bool advanced=media.advance();
        out.accepted_commands+=unsigned(take);
        out.sampled_report_payments+=unsigned(pay);
        if(pay) out.sampled_second_stock_lease=offered;
        out.adapter_fault|=bad || !phy_good || !advanced;
        if(out.adapter_fault)
            break;
        if(take) phase=Phase::report;
        else if(pay) phase=Phase::confirm;
        else if(confirm) {
            phase=Phase::done;
        } else if(offered) {
            ++out.held_second_stock_lease_samples;
        }
    }
    out.second_stock_lease_timed_out=phase!=Phase::done && out.cycles>=budget && !out.adapter_fault;
    t.clk=0;drive_command(t,{});drive_responses(t,{});t.eval();
    out.adapter_fault|=phase!=Phase::done || !out.sampled_second_stock_lease || !t.allocation_live ||
        !t.second_stock_lease_confirmed || t.source_open || t.import_ready || t.published ||
        t.dest_grant_live || t.prepare_rsp_valid || t.protocol_fault;
    if(!out.adapter_fault) {
        out.paid_second_stock_lease=out.sampled_second_stock_lease;
        out.second_stock_lease_live=true;
    }
}
#endif


#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
bool source_no_new_data(const Tile& t) {
    return !t.second_source_guard_req_take && !t.second_source_guard_rsp_take &&
        !t.second_import_ready && !t.second_import_rsp_valid && !t.second_import_published &&
        !t.second_host_result_valid && !t.host_result_valid;
}

template<class Report> bool same_held_report(const std::optional<Report>& held,const std::optional<Report>& visible) {
    return !held || (visible && *held==*visible);
}

bool offer_source_tags(Tile& t,SecondSourceAudit& a) {
    // Reserve the C++ transaction identifiers this exact replay will use
    // later. Hardware separately rejects collisions with actual older
    // traffic; a READY-only look does not issue any CFG or retire a token.
    constexpr std::array<std::uint8_t,7> future{0x35,0x08,0x62,0x55,0x15,0x75,0x52};
    const auto safe=[&](std::uint8_t tag) {
        for(auto x:future)
            if(x==(tag&0x7fu) || x==(source_disable_tag(tag)&0x7fu)) return false;
        return (tag&0x7fu)!=0u && (source_disable_tag(tag)&0x7fu)!=0u;
    };
    for(unsigned i=0;i<32;++i) {
        const auto x=std::uint8_t(0xa0u+i),y=std::uint8_t(0xc0u+i);
        if(!safe(x) || !safe(y) || (x&0x7fu)==(y&0x7fu) || source_disable_tag(x)==y) continue;
        const auto tags=std::uint16_t(x|(std::uint16_t(y)<<8));
        t.second_source_install_cmd_tag=tags;t.eval();
        if(t.second_source_install_cmd_ready) {
            a.install_tags=tags;
            return true;
        }
    }
    return false;
}

void run_second_source_install(Tile& t,backend::PhyMedia& media,RunResult& out,
                               const SecondImportCase& request,std::uint8_t old_tag,
                               unsigned hold,std::uint32_t budget) {
    auto& a=out.second_source;
    a.epoch=out.paid_rearmed_boot->id;a.prepare=out.paid_second_stock_lease->id;
    a.source_tag=std::uint8_t(old_tag^0x40u);
    a.expected_bytes=std::uint32_t(request.length);
    const auto before=media.stats();
    std::optional<SourceInstallReport> held;
    unsigned both_held=0,one_held=0;
    while(out.cycles<budget && !out.adapter_fault && !a.install_paid) {
        t.clk=0;drive_command(t,{});drive_responses(t,{});
        t.second_source_install_cmd_valid=0;t.second_source_install_rsp_ready=0;
        t.second_source_install_cmd_epoch=a.epoch;t.second_source_install_cmd_prepare=a.prepare;
        t.second_source_cfg_terminal_allow=0;
        drive_phy(t,media);t.eval();
        if(!a.install_cmd && offer_source_tags(t,a)) {
            t.second_source_install_cmd_valid=1;t.eval();
        }
        // Both stock heads must first be seen held before either pays;
        // preserve an additional witnessed lane-1 head after lane 0 pays.
        if(t.second_source_cfg_rsp_valid==3 && a.raw_installed==0) {
            if(both_held>=2) t.second_source_cfg_terminal_allow=1;
            else ++both_held;
        } else if(t.second_source_cfg_rsp_valid==2 && a.raw_installed==1) {
            if(one_held>=2) t.second_source_cfg_terminal_allow=2;
            else ++one_held;
        }
        std::optional<SourceInstallReport> report;
        if(t.second_source_install_rsp_valid)
            report=SourceInstallReport{t.second_source_install_rsp_epoch,t.second_source_install_rsp_prepare,
                t.second_source_install_rsp_install_tag,t.second_source_install_rsp_status,
                t.second_source_install_rsp_install_seen,t.second_source_install_rsp_rolled_back};
        const bool booked=bool(a.install_cmd);
        const bool exact=report && booked && report->epoch==a.epoch && report->prepare==a.prepare &&
            report->tags==a.install_tags && report->status==0 && report->seen==3 && !report->rollback
            && a.raw_installed==3 && !a.cfg_pending;
        const bool invalid=t.protocol_fault || !t.allocation_live || !t.second_stock_lease_confirmed ||
            t.second_stock_lease_boot_id!=a.epoch || t.second_stock_lease_prepare_id!=a.prepare ||
            !source_no_new_data(t) || t.second_source_data_active || t.second_source_consumed ||
            t.second_source_feed_audit>>43 || t.second_source_cfg_close_selected ||
            t.second_source_close_cmd_ready || t.second_source_close_rsp_valid ||
            (report && !exact) || !same_held_report(held,report);
        t.second_source_install_rsp_ready=exact && !invalid && a.install_held>=hold;
        t.eval();
        const auto edge=sample_phy(t,out);
        t.clk=1;t.eval();++out.cycles;
        const bool good=commit_phy(edge,media,out),advanced=media.advance();
        out.adapter_fault|=invalid || !good || !advanced;
        if(report && !t.second_source_install_rsp_ready && !out.adapter_fault) {
            held=report;++a.install_held;
        }
        out.accepted_commands+=unsigned(t.second_source_install_cmd_valid && !booked && bool(a.install_cmd));
        out.sampled_report_payments+=unsigned(a.install_paid==out.cycles);
    }
    t.clk=0;t.second_source_install_cmd_valid=0;t.second_source_install_rsp_ready=0;
    t.second_source_cfg_terminal_allow=0;drive_phy(t,media);t.eval();
    const auto& after=media.stats();
    a.timeout|=!a.install_paid && out.cycles>=budget;
    out.adapter_fault|=!a.install_paid || a.raw_installed!=3 || a.raw_rollback || a.cfg_pending ||
        both_held!=2 || one_held!=2 || a.install_held!=hold ||
        !media.idle() || after.read_commands!=before.read_commands || after.write_commands!=before.write_commands ||
        after.paid_completions!=before.paid_completions || t.protocol_fault || !source_no_new_data(t);
}

void run_second_source_close(Tile& t,backend::PhyMedia& media,RunResult& out,
                             unsigned hold,std::uint32_t budget) {
    auto& a=out.second_source;
    const auto& retiring=*out.paid_second_tmem_retire;
    a.desc=retiring.desc;
    const auto before=media.stats();
    std::optional<SourceCloseReport> held;
    unsigned both_held=0,one_held=0;
    const auto drive=[&](bool close_valid) {
        t.clk=0;drive_command(t,{});drive_responses(t,{});
        t.second_source_close_cmd_valid=close_valid;t.second_source_close_rsp_ready=0;
        t.second_source_close_cmd_epoch=a.epoch;t.second_source_close_cmd_prepare=a.prepare;
        t.second_source_close_cmd_tag=a.source_tag;t.second_source_cfg_terminal_allow=0;
        t.second_import_valid=0;t.second_import_rsp_ready=0;
        drive_phy(t,media);t.eval();
    };
    const auto scope=[&]() {
        return t.second_source_cfg_close_selected && !t.second_source_data_active
            && t.second_source_data_quiet && t.second_source_phy_quiet && source_no_new_data(t)
            && !t.allocation_live && !t.second_stock_lease_confirmed && t.second_tmem_retire_fenced
            && t.second_tmem_retire_stock_empty && t.second_tmem_retire_reuse_witness
            && !t.second_tmem_native_take && !t.second_tmem_native_rsp && !t.second_tmem_native_query_valid
            && !t.second_tmem_lower_cmd_take && !t.second_tmem_lower_rsp_take
            && !t.second_dest_grant_live && t.second_result_write_close_complete && !t.protocol_fault;
    };
    if(retiring.epoch!=a.epoch || retiring.prepare_id!=a.prepare || retiring.status
       || !retiring.lower_paid || retiring.stock_seen!=3 || !a.install_paid || !a.terminal_cycle ||
       a.terminal_status || a.terminal_corrected || a.guard_pending || a.raw_installed!=3 ||
       a.cfg_pending || !a.handoff || a.tracked!=a.current || a.fault || a.invalid)
        out.adapter_fault=true;
    while(out.cycles<budget && !out.adapter_fault && !a.close_paid) {
        drive(!a.close_cmd);
        // Reverse the observed terminal payout order from install.
        if(t.second_source_cfg_rsp_valid==3 && a.raw_revoked==0) {
            if(both_held>=2) t.second_source_cfg_terminal_allow=2;
            else ++both_held;
        } else if(t.second_source_cfg_rsp_valid==1 && a.raw_revoked==2) {
            if(one_held>=2) t.second_source_cfg_terminal_allow=1;
            else ++one_held;
        }
        std::optional<SourceCloseReport> report;
        if(t.second_source_close_rsp_valid)
            report=SourceCloseReport{t.second_source_close_rsp_epoch,t.second_source_close_rsp_prepare,
                t.second_source_close_rsp_install_tag,t.second_source_close_rsp_revoke_tag,
                t.second_source_close_rsp_source_tag,t.second_source_close_rsp_p245_desc,
                t.second_source_close_rsp_status,t.second_source_close_rsp_native_revoked};
        const bool booked=bool(a.close_cmd);
        const bool exact=report && booked && report->epoch==a.epoch && report->prepare==a.prepare &&
            report->source_tag==a.source_tag && report->p245_desc==a.desc && report->install_tags==a.install_tags &&
            report->revoke_tags==std::uint16_t(a.install_tags^0x3d3du) && !report->status &&
            report->revoked==3 && a.raw_revoked==3 && !a.cfg_pending;
        const bool invalid=!scope() || t.second_source_closed || t.second_source_close_ack ||
            (report && !exact) || !same_held_report(held,report);
        t.second_source_close_rsp_ready=exact && !invalid && a.close_held>=hold;
        t.eval();
        const auto edge=sample_phy(t,out);
        t.clk=1;t.eval();++out.cycles;
        const bool good=commit_phy(edge,media,out),advanced=media.advance();
        out.adapter_fault|=invalid || !good || !advanced;
        if(report && !t.second_source_close_rsp_ready && !out.adapter_fault) {held=report;++a.close_held;}
        out.accepted_commands+=unsigned(!booked && bool(a.close_cmd));
        out.sampled_report_payments+=unsigned(a.close_paid==out.cycles);
    }
    // Observe a quiet tail with every actuator deasserted. The ACK is
    // an actual separately sampled positive edge, not inferred from idle.
    while(a.close_paid && out.cycles<budget && !out.adapter_fault && a.quiet_tail_samples<4) {
        drive(false);
        const bool already_acknowledged=bool(a.ack);
        const bool quiet=scope() && !t.second_source_close_cmd_ready && !t.second_source_close_rsp_valid
            && !t.second_source_cfg_req_take && !t.second_source_cfg_rsp_valid && !t.second_source_cfg_rsp_take &&
            !t.second_source_feed_audit;
        const auto edge=sample_phy(t,out);
        t.clk=1;t.eval();++out.cycles;
        const bool good=commit_phy(edge,media,out),advanced=media.advance();
        out.adapter_fault|=!quiet || !good || !advanced;
        if(quiet && already_acknowledged && t.second_source_closed) ++a.quiet_tail_samples;
    }
    drive(false);
    const auto& after=media.stats();
    a.close_phy_reads=after.read_commands-before.read_commands;
    a.close_phy_writes=after.write_commands-before.write_commands;
    a.close_phy_paid=after.paid_completions-before.paid_completions;
    a.timeout|=(!a.close_paid || !a.ack) && out.cycles>=budget;
    out.adapter_fault|=!a.close_paid || a.ack<=a.close_paid || a.quiet_tail_samples!=4 || a.raw_revoked!=3 ||
        both_held!=2 || one_held!=2 || a.close_held!=hold || a.fault || a.invalid ||
        !t.second_source_closed || !scope() || t.second_source_close_cmd_ready || t.second_source_close_rsp_valid ||
        !media.idle() || a.close_phy_reads || a.close_phy_writes || a.close_phy_paid;
}
#endif

#ifdef AIGPU_DXA_SECOND_IMPORT
void run_second_import(Tile& t,backend::PhyMedia& media,RunResult& out,
                       const SecondImportCase& request,std::uint8_t old_tag,
                       unsigned hold_cycles,std::uint32_t budget) {
    const auto epoch=out.paid_rearmed_boot->id;
    const auto cookie=out.paid_second_stock_lease->id;
    const auto tag=std::uint8_t(old_tag^(request.use_retired_tag ? 0x80u : 0x40u));
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
    const auto source_before=media.stats();
#endif
    std::optional<SecondImportReceipt> held;
    while(out.cycles<budget && !out.adapter_fault && !out.paid_second_import) {
        t.clk=0; drive_command(t,{}); drive_responses(t,{});
        t.second_import_valid=!out.second_import_accepted;
        t.second_import_tag=tag;
        t.second_import_epoch=epoch;
        t.second_import_base=source_begin;
        t.second_import_bytes=std::uint32_t(request.length);
        t.second_import_codec=std::uint8_t(request.check.codec);
        t.second_import_crc_present=request.check.decoded_crc32.has_value();
        t.second_import_crc32=request.check.decoded_crc32.value_or(0);
        t.second_import_rsp_ready=out.held_second_import_samples>=hold_cycles;
        drive_phy(t,media); t.eval();
        const auto pins=sample_phy(t,out);
        const bool take=t.second_import_valid && t.second_import_ready;
        std::optional<SecondImportReceipt> report;
        if(t.second_import_rsp_valid)
            report=SecondImportReceipt{t.second_import_rsp_epoch,t.second_import_rsp_tag,
                t.second_import_rsp_status,t.second_import_tmem_paid,t.second_import_write_mask};
        const bool pay=report && t.second_import_rsp_ready;
        const bool invalid=t.protocol_fault || !t.allocation_live || !t.second_stock_lease_confirmed
            || t.second_stock_lease_boot_id!=epoch || t.second_stock_lease_prepare_id!=cookie
            || t.source_open || t.import_ready || t.published || t.host_result_valid
            || t.dest_grant_live || t.second_import_published || !t.write_close_complete
            || (report && (!out.second_import_accepted || report->epoch!=epoch || report->tag!=tag))
            || (held && (!report || report->status!=held->status || report->paid!=held->paid
                || report->write_mask!=held->write_mask));
        t.clk=1; t.eval(); ++out.cycles;
        const bool phy_good=commit_phy(pins,media,out);
        const bool advanced=media.advance();
        out.accepted_commands+=unsigned(take);
        out.sampled_report_payments+=unsigned(pay);
        out.second_import_accepted|=take;
        out.adapter_fault|=invalid || !phy_good || !advanced;
        if(pay && !out.adapter_fault)
            out.paid_second_import=report;
        else if(report && !t.second_import_rsp_ready) {
            held=report;
            ++out.held_second_import_samples;
        }
    }
    out.second_import_timed_out=!out.paid_second_import && out.cycles>=budget && !out.adapter_fault;
    t.clk=0; t.second_import_valid=0; t.second_import_rsp_ready=0; t.eval();
    out.second_import_lease_live=t.allocation_live && t.second_stock_lease_confirmed
        && t.second_stock_lease_prepare_id==cookie && t.second_stock_lease_boot_id==epoch;
    const bool qualified=out.paid_second_import && out.paid_second_import->status==0
        && out.paid_second_import->paid==3 && out.paid_second_import->write_mask==0xffff;
    // A typed decode failure legitimately retires the second receipt
    // without publishing rows or issuing the two stock STs. Keep it
    // distinct from an adapter fault or a timed-out/undrained terminal.
    const bool device_rejected=out.paid_second_import && out.paid_second_import->status==1
        && out.paid_second_import->paid==0 && out.paid_second_import->write_mask==0;
    out.adapter_fault|=(!qualified && !device_rejected) || bool(t.second_import_published)!=qualified
        || !out.second_import_lease_live || t.second_import_rsp_valid || t.second_import_ready
        || t.host_result_valid || t.protocol_fault || t.published;
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
    if(request.source_windows) {
        auto& a=out.second_source;
        const auto& after=media.stats();
        a.source_phy_reads=after.read_commands-source_before.read_commands;
        a.source_phy_writes=after.write_commands-source_before.write_commands;
        a.source_phy_paid=after.paid_completions-source_before.paid_completions;
        bool prefix_matches=a.byte_count<=request.length;
        for(std::size_t i=0;i<a.byte_count && prefix_matches;++i) prefix_matches=a.bytes[i]==request.bytes[i];
        unsigned beat_mask=0;
        for(std::size_t i=0;i<a.guard_count;++i) {
            const auto& op=a.guard[i];
            if(op.kind==0 && op.beat>=source_begin/beat_bytes && op.beat<source_end/beat_bytes)
                beat_mask|=1u<<(op.beat-source_begin/beat_bytes);
        }
        const unsigned needed_mask=(1u<<((request.length+beat_bytes-1u)/beat_bytes))-1u;
        if(qualified && (!a.consume || !a.terminal_cycle || a.terminal_status || a.terminal_corrected ||
            a.terminal_tag!=tag || a.terminal_bytes!=request.length || a.byte_count!=request.length ||
            !a.last_cycle || beat_mask!=needed_mask || !prefix_matches || !a.source_phy_reads ||
            a.source_phy_reads!=a.guard_count/2 || a.source_phy_paid!=a.source_phy_reads ||
            a.source_phy_writes || a.cfg_pending || a.guard_pending || a.fault || a.invalid ||
            a.tracked!=a.current || !t.second_source_data_quiet || !t.second_source_phy_quiet || !media.idle()))
            out.adapter_fault=true;
    }
#endif
}
#endif

#ifdef AIGPU_DXA_SECOND_READBACK
void run_second_readback(Tile& t,backend::PhyMedia& media,RunResult& out,
                         unsigned hold_cycles,std::uint32_t budget) {
    const auto epoch=out.paid_second_import->epoch;
    const auto cookie=out.paid_second_stock_lease->id;
    constexpr std::uint8_t tag=0x40;
    std::optional<SecondReadbackReceipt> held;
    while(out.cycles<budget && !out.adapter_fault && !out.paid_second_readback) {
        t.clk=0; drive_command(t,{}); drive_responses(t,{});
        t.second_readback_valid=!out.second_readback_accepted;
        t.second_readback_epoch=epoch; t.second_readback_prepare_id=cookie; t.second_readback_tag=tag;
        t.second_readback_rsp_ready=out.held_second_readback_samples>=hold_cycles;
        drive_phy(t,media); t.eval();
        const auto pins=sample_phy(t,out);
        const bool take=t.second_readback_valid && t.second_readback_ready;
        std::optional<SecondReadbackReceipt> report;
        if(t.second_readback_rsp_valid)
            report=SecondReadbackReceipt{t.second_readback_rsp_epoch,t.second_readback_rsp_prepare_id,
                t.second_readback_rsp_tag,t.second_readback_rsp_status,t.second_readback_rsp_paid,
                t.second_readback_rsp_corrected,
                from_wire<std::array<std::uint8_t,128>>(t.second_readback_rsp_rows)};
        const bool pay=report && t.second_readback_rsp_ready;
        const bool invalid=t.protocol_fault || !t.second_import_published || !t.allocation_live
            || !t.second_stock_lease_confirmed || t.second_stock_lease_boot_id!=epoch
            || t.second_stock_lease_prepare_id!=cookie || t.host_result_valid || t.published || t.dest_grant_live
            || t.second_import_ready || t.second_import_rsp_valid || t.source_open
            || (report && (!out.second_readback_accepted || report->epoch!=epoch || report->prepare_id!=cookie
                || report->tag!=tag))
            || (held && (!report || report->status!=held->status || report->paid!=held->paid
                || report->corrected!=held->corrected || report->rows!=held->rows));
        t.clk=1; t.eval(); ++out.cycles;
        const bool phy_good=commit_phy(pins,media,out);
        const bool advanced=media.advance();
        out.accepted_commands+=unsigned(take);
        out.sampled_report_payments+=unsigned(pay);
        out.second_readback_accepted|=take;
        out.adapter_fault|=invalid || !phy_good || !advanced;
        if(pay && !out.adapter_fault)
            out.paid_second_readback=report;
        else if(report && !t.second_readback_rsp_ready) {
            held=report;
            ++out.held_second_readback_samples;
        }
    }
    out.second_readback_timed_out=!out.paid_second_readback && out.cycles>=budget && !out.adapter_fault;
    t.clk=0; t.second_readback_valid=0; t.second_readback_rsp_ready=0; t.eval();
    const bool qualified=out.paid_second_readback && out.paid_second_readback->status==0
        && out.paid_second_readback->paid==3;
    const bool device_rejected=out.paid_second_readback && out.paid_second_readback->status==1
        && (out.paid_second_readback->paid==1 || out.paid_second_readback->paid==3)
        && out.paid_second_readback->rows==std::array<std::uint8_t,128>{};
    out.adapter_fault|=(!qualified && !device_rejected) || t.second_readback_rsp_valid || t.second_readback_ready
        || !t.second_import_published || t.host_result_valid || t.protocol_fault;
}
#endif

#ifdef AIGPU_DXA_SECOND_COMPUTE
void run_second_compute(Tile& t,backend::PhyMedia& media,RunResult& out,
                        unsigned hold_cycles,std::uint32_t budget,bool request_abort) {
    const auto epoch=out.paid_second_readback->epoch;
    constexpr std::uint8_t desc=0x24;
    std::optional<SecondComputeReceipt> held;
    while(out.cycles<budget && !out.adapter_fault && !out.paid_second_compute) {
        t.clk=0; drive_command(t,{}); drive_responses(t,{});
        t.second_compute_valid=!out.second_compute_accepted;
        t.second_compute_epoch=epoch; t.second_compute_desc_id=desc;
        t.second_compute_abort_valid=request_abort && out.second_compute_accepted
            && !out.second_compute_abort_accepted;
        t.second_compute_abort_epoch=epoch; t.second_compute_abort_desc_id=desc;
        t.second_tile_ready=out.held_second_compute_samples>=hold_cycles;
        drive_phy(t,media); t.eval();
        const auto pins=sample_phy(t,out);
        const bool take=t.second_compute_valid && t.second_compute_ready;
        const bool abort_take=t.second_compute_abort_valid && t.second_compute_abort_ready;
        const bool native_commit=t.second_compute_native_commit;
        std::optional<SecondComputeReceipt> report;
        if(t.second_tile_valid)
            report=SecondComputeReceipt{t.second_tile_epoch,t.second_tile_desc_id,t.second_tile_status,
                t.second_tile_ld_paid,t.second_tile_uop_paid,bool(t.second_tile_array_paid),
                bool(t.second_tile_canceled),from_wire<std::array<std::uint8_t,64>>(t.second_tile_data)};
        const bool pay=report && t.second_tile_ready;
        const bool exact_cancel=report && report->canceled && report->status==2
            && !report->ld_paid && !report->uop_paid && !report->array_paid
            && report->data==std::array<std::uint8_t,64>{};
        const bool cancel_debt=out.second_compute_accepted && (t.second_compute_cancel_pending || exact_cancel);
        const bool invalid=(!cancel_debt &&
               (t.protocol_fault || !t.second_import_published || !t.allocation_live
                || !t.second_stock_lease_confirmed || t.second_stock_lease_boot_id!=epoch))
            || (report && report->canceled && !exact_cancel)
            || t.host_result_valid || t.published || t.dest_grant_live || t.source_open
            || t.second_import_rsp_valid || t.second_readback_rsp_valid
            || (report && (!out.second_compute_accepted || report->epoch!=epoch || report->desc!=desc ||
               t.second_tile_ld_status!=0 || t.second_tile_ld_ecc_ce || t.second_tile_ld_ecc_ue))
            || (held && (!report || report->status!=held->status || report->ld_paid!=held->ld_paid
                || report->uop_paid!=held->uop_paid || report->array_paid!=held->array_paid
                || report->canceled!=held->canceled || report->data!=held->data));
        t.clk=1; t.eval(); ++out.cycles;
        const bool phy_good=commit_phy(pins,media,out);
        const bool advanced=media.advance();
        out.accepted_commands+=unsigned(take);
        out.sampled_report_payments+=unsigned(pay);
        out.second_compute_accepted|=take;
        out.second_compute_abort_accepted|=abort_take;
        out.native_second_compute_commits+=unsigned(native_commit);
        out.second_compute_fault_canceled|=cancel_debt && t.protocol_fault;
        out.adapter_fault|=invalid || !phy_good || !advanced;
        if(pay && !out.adapter_fault)
            out.paid_second_compute=report;
        else if(report && !t.second_tile_ready) {
            held=report;
            ++out.held_second_compute_samples;
        }
    }
    out.second_compute_timed_out=!out.paid_second_compute && out.cycles>=budget && !out.adapter_fault;
    t.clk=0; t.second_compute_valid=0; t.second_compute_abort_valid=0; t.second_tile_ready=0; t.eval();
    const bool canceled=out.paid_second_compute && out.paid_second_compute->canceled;
    const bool completed=out.paid_second_compute && out.paid_second_compute->status==0
        && out.paid_second_compute->ld_paid==3 && out.paid_second_compute->uop_paid==3
        && out.paid_second_compute->array_paid;
    out.adapter_fault|=out.native_second_compute_commits!=unsigned(completed) || (!(canceled || completed)) || t.second_tile_valid || t.second_compute_ready
        || t.second_compute_abort_ready || t.second_compute_cancel_pending || t.host_result_valid
        || (!canceled && t.protocol_fault)
        || (request_abort && (!canceled || !out.second_compute_abort_accepted));
}
#endif

#ifdef AIGPU_DXA_SECOND_WRITEBACK
void run_second_writeback(Tile& t,backend::PhyMedia& media,RunResult& out,
                          unsigned hold_cycles,std::uint32_t budget,bool request_abort) {
    const auto epoch=out.paid_second_readback->epoch;
    constexpr std::uint8_t desc=0x24;
    constexpr std::uint8_t store_tag=0x36;
    std::optional<SecondWritebackReceipt> held;
    std::optional<SecondComputeReceipt> cancel_held;
    while(out.cycles<budget && !out.adapter_fault && !out.paid_second_writeback && !out.paid_second_compute) {
        t.clk=0; drive_command(t,{}); drive_responses(t,{});
        t.second_compute_valid=!out.second_writeback_compute_accepted;
        t.second_compute_epoch=epoch; t.second_compute_desc_id=desc;
        t.second_result_store_tag=store_tag;
        t.second_compute_abort_valid=request_abort && out.second_writeback_compute_accepted
            && !out.second_compute_abort_accepted;
        t.second_compute_abort_epoch=epoch; t.second_compute_abort_desc_id=desc;
        t.second_tile_ready=out.held_second_compute_samples>=hold_cycles;
        t.second_write_rsp_ready=out.held_second_writeback_samples>=hold_cycles;
        drive_phy(t,media); t.eval();
        const auto pins=sample_phy(t,out);
        const bool take=t.second_compute_valid && t.second_compute_ready;
        std::optional<SecondWritebackReceipt> report;
        if(t.second_write_rsp_valid)
            report=SecondWritebackReceipt{t.second_write_rsp_epoch,t.second_write_rsp_desc_id,
                t.second_write_rsp_status,t.second_write_rsp_st_status,t.second_write_rsp_write_mask,
                bool(t.second_write_rsp_st_paid),
                from_wire<std::array<std::uint8_t,64>>(t.second_write_rsp_tile_data)};
        const bool pay=report && t.second_write_rsp_ready;
        const bool abort_take=t.second_compute_abort_valid && t.second_compute_abort_ready;
        const bool native_commit=t.second_compute_native_commit;
        std::optional<SecondComputeReceipt> cancel;
        if(t.second_tile_valid && t.second_tile_canceled)
            cancel=SecondComputeReceipt{t.second_tile_epoch,t.second_tile_desc_id,t.second_tile_status,
                t.second_tile_ld_paid,t.second_tile_uop_paid,bool(t.second_tile_array_paid),true,
                from_wire<std::array<std::uint8_t,64>>(t.second_tile_data)};
        const bool exact_cancel=cancel && out.second_writeback_compute_accepted
            && cancel->epoch==epoch && cancel->desc==desc && cancel->status==2
            && !cancel->ld_paid && !cancel->uop_paid && !cancel->array_paid
            && !t.second_tile_ld_status && !t.second_tile_ld_ecc_ce && !t.second_tile_ld_ecc_ue
            && cancel->data==std::array<std::uint8_t,64>{};
        const bool cancel_debt=out.second_writeback_compute_accepted
            && (t.second_compute_cancel_pending || exact_cancel);
        const bool cancel_pay=exact_cancel && t.second_tile_ready;
        const bool invalid=(!cancel_debt && (t.protocol_fault || !t.second_import_published
            || !t.allocation_live || !t.second_stock_lease_confirmed || t.second_stock_lease_boot_id!=epoch))
            || (t.second_tile_valid && !exact_cancel) || (cancel_held && !exact_cancel)
            || (cancel_debt && (report || native_commit || out.native_second_compute_commits))
            || t.host_result_valid || t.published || t.dest_grant_live || t.source_open
            || t.second_import_rsp_valid || t.second_readback_rsp_valid
            || (report && (!out.second_writeback_compute_accepted || report->epoch!=epoch || report->desc!=desc))
            || (held && (!report || report->status!=held->status || report->st_status!=held->st_status
                || report->mask!=held->mask || report->st_paid!=held->st_paid || report->tile_data!=held->tile_data));
        t.clk=1; t.eval(); ++out.cycles;
        const bool phy_good=commit_phy(pins,media,out);
        const bool advanced=media.advance();
        out.accepted_commands+=unsigned(take);
        out.sampled_report_payments+=unsigned(pay)+unsigned(cancel_pay);
        out.second_writeback_compute_accepted|=take;
        out.second_compute_abort_accepted|=abort_take;
        out.native_second_compute_commits+=unsigned(native_commit);
        out.second_compute_fault_canceled|=cancel_debt && t.protocol_fault;
        out.adapter_fault|=invalid || !phy_good || !advanced;
        if(cancel_pay && !out.adapter_fault)
            out.paid_second_compute=cancel;
        else if(exact_cancel && !t.second_tile_ready) {
            cancel_held=cancel;
            ++out.held_second_compute_samples;
        }
        if(pay && !out.adapter_fault)
            out.paid_second_writeback=report;
        else if(report && !t.second_write_rsp_ready) {
            held=report;
            ++out.held_second_writeback_samples;
        }
    }
    const bool canceled=out.paid_second_compute && out.paid_second_compute->canceled;
    out.second_writeback_timed_out=!out.paid_second_writeback && !canceled && out.cycles>=budget && !out.adapter_fault;
    t.clk=0; t.second_compute_valid=0; t.second_compute_abort_valid=0;
    t.second_tile_ready=0; t.second_write_rsp_ready=0; t.eval();
    const auto terminal=out.paid_second_writeback ? second_writeback_terminal(*out.paid_second_writeback)
        : SecondWritebackTerminal::invalid;
    const bool paid_native=terminal!=SecondWritebackTerminal::invalid;
    out.adapter_fault|=!(canceled || paid_native) || out.native_second_compute_commits!=unsigned(paid_native)
        || t.second_write_rsp_valid || t.second_tile_valid || t.second_compute_ready
        || t.second_compute_abort_ready || t.second_compute_cancel_pending
        || t.host_result_valid || (!canceled && t.protocol_fault)
        || (request_abort && (!canceled || !out.second_compute_abort_accepted));
}
#endif

#ifdef AIGPU_DXA_SECOND_RESULT_READBACK
void run_second_result_readback(Tile& t,backend::PhyMedia& media,RunResult& out,
                                unsigned hold_cycles,std::uint32_t budget) {
    const auto& write=*out.paid_second_writeback;
    const auto& import_rows=*out.paid_second_readback;
    // Unlike the result descriptor, a stock LD tag is a separate booked
    // class. 0x52 differs from all earlier fixed file-runner commands.
    constexpr std::uint8_t tag=0x52;
    std::optional<SecondResultReadbackReceipt> held;
    bool read_fault_seen=false;
    while(out.cycles<budget && !out.adapter_fault && !out.paid_second_result_readback) {
        t.clk=0; drive_command(t,{}); drive_responses(t,{});
        t.second_result_readback_valid=!out.second_result_readback_accepted;
        t.second_result_readback_epoch=write.epoch;
        t.second_result_readback_prepare_id=import_rows.prepare_id;
        t.second_result_readback_desc_id=write.desc; t.second_result_readback_tag=tag;
        t.second_result_readback_rsp_ready=out.held_second_result_readback_samples>=hold_cycles;
        drive_phy(t,media); t.eval();
        const auto pins=sample_phy(t,out);
        const bool take=t.second_result_readback_valid && t.second_result_readback_ready;
        std::optional<SecondResultReadbackReceipt> report;
        if(t.second_result_readback_rsp_valid)
            report=SecondResultReadbackReceipt{t.second_result_readback_rsp_epoch,
                t.second_result_readback_rsp_prepare_id,t.second_result_readback_rsp_desc_id,
                t.second_result_readback_rsp_tag,t.second_result_readback_rsp_status,
                t.second_result_readback_rsp_ld_status,bool(t.second_result_readback_rsp_paid),
                bool(t.second_result_readback_rsp_ce),bool(t.second_result_readback_rsp_ue),
                from_wire<std::array<std::uint8_t,64>>(t.second_result_readback_rsp_bytes)};
        const bool pay=report && t.second_result_readback_rsp_ready;
        const bool scope_fault=t.protocol_fault || !t.allocation_live || !t.second_stock_lease_confirmed
            || t.second_stock_lease_boot_id!=write.epoch || t.second_stock_lease_prepare_id!=import_rows.prepare_id;
        // Drive an accepted command to its exact terminal, even after it is
        // barred from success. Never open a fresh command on aggregate fault.
        read_fault_seen|=out.second_result_readback_accepted && scope_fault;
        const bool invalid=(scope_fault && !out.second_result_readback_accepted)
            || t.host_result_valid || t.published || t.dest_grant_live || t.source_open
            || t.second_write_rsp_valid || t.second_tile_valid || t.second_import_rsp_valid || t.second_readback_rsp_valid
            || (report && (!out.second_result_readback_accepted || report->epoch!=write.epoch
                || report->prepare_id!=import_rows.prepare_id || report->desc!=write.desc || report->tag!=tag))
            || (held && (!report || !(*report==*held)));
        t.clk=1; t.eval(); ++out.cycles;
        const bool phy_good=commit_phy(pins,media,out);
        const bool advanced=media.advance();
        out.accepted_commands+=unsigned(take);
        out.sampled_report_payments+=unsigned(pay);
        out.second_result_readback_accepted|=take;
        out.adapter_fault|=invalid || !phy_good || !advanced;
        if(pay && !out.adapter_fault)
            out.paid_second_result_readback=report;
        else if(report && !t.second_result_readback_rsp_ready) {
            held=report;
            ++out.held_second_result_readback_samples;
        }
    }
    out.second_result_readback_timed_out=!out.paid_second_result_readback && out.cycles>=budget && !out.adapter_fault;
    t.clk=0; t.second_result_readback_valid=0; t.second_result_readback_rsp_ready=0; t.eval();
    const auto& result=out.paid_second_result_readback;
    const bool read=result && result->status==0 && result->paid && !result->corrected && !result->uncorrectable
        && result->ld_status==0 && result->bytes==write.tile_data;
    const bool read_failure=result && (result->status==1 || result->status==2) && result->paid
        && result->bytes==std::array<std::uint8_t,64>{};
    const bool protocol_terminal=result && result->status==3 && result->bytes==std::array<std::uint8_t,64>{};
    out.second_result_readback_fault_retired=protocol_terminal;
    const bool fault_observed=read_fault_seen || t.protocol_fault;
    out.adapter_fault|=(!(read || read_failure || protocol_terminal)) || (fault_observed && !protocol_terminal)
        || t.second_result_readback_rsp_valid || t.second_result_readback_ready || t.second_write_rsp_valid
        || t.host_result_valid;
}
#endif

#ifdef AIGPU_DXA_SECOND_RESULT_WRITE_CLOSE
SecondVerifyCfgPayment read_write_cfg(const Tile& t) {
    return SecondVerifyCfgPayment{t.second_result_write_close_cfg_base,t.second_result_write_close_cfg_end,
        t.second_result_write_close_cfg_status,t.second_result_write_close_cfg_tag,
        bool(t.second_result_write_close_cfg_enable),bool(t.second_result_write_close_cfg_allow_read),
        bool(t.second_result_write_close_cfg_allow_write)};
}
#endif

#ifdef AIGPU_DXA_SECOND_RESULT_AUTH
void run_second_result_auth(Tile& t,backend::PhyMedia& media,RunResult& out,
                            unsigned hold_cycles,std::uint32_t budget) {
    const auto& row=*out.paid_second_result_readback;
    constexpr std::uint8_t auth_tag=0xb5;
    constexpr std::uint64_t base=0x340, end=0x380;
    std::optional<SecondResultAuthorizationReceipt> held;
    while(out.cycles<budget && !out.adapter_fault && !out.paid_second_result_auth) {
        t.clk=0; drive_command(t,{}); drive_responses(t,{});
        t.second_auth_valid=!out.second_result_auth_accepted;
        t.second_auth_epoch=row.epoch; t.second_auth_prepare_id=row.prepare_id;
        t.second_auth_desc=row.desc; t.second_auth_tag=auth_tag;
        t.second_auth_rsp_ready=out.held_second_result_auth_samples>=hold_cycles;
        drive_phy(t,media); t.eval();
        const auto pins=sample_phy(t,out);
        const bool take=t.second_auth_valid && t.second_auth_ready;
        std::optional<SecondResultAuthorizationReceipt> report;
        if(t.second_auth_rsp_valid)
            report=SecondResultAuthorizationReceipt{t.second_auth_rsp_epoch,t.second_auth_rsp_prepare_id,
                t.second_auth_rsp_desc,t.second_auth_rsp_tag,t.second_auth_rsp_status,t.second_auth_rsp_cfg_status,
                bool(t.second_auth_rsp_cfg_paid)};
        const bool pay=report && t.second_auth_rsp_ready;
        bool invalid=t.protocol_fault || t.dest_grant_live || t.second_dest_grant_live || !t.write_close_complete
            || t.host_result_valid || !t.allocation_live || !t.second_stock_lease_confirmed
            || t.second_stock_lease_boot_id!=row.epoch || t.second_stock_lease_prepare_id!=row.prepare_id
            || t.second_result_readback_rsp_valid || t.second_write_rsp_valid || t.second_tile_valid
            || (report && (!out.second_result_auth_accepted || report->epoch!=row.epoch
                || report->prepare_id!=row.prepare_id || report->desc!=row.desc || report->tag!=auth_tag))
            || (held && (!report || !(*report==*held)));
#ifdef AIGPU_DXA_SECOND_RESULT_WRITE_CLOSE
        invalid|=t.second_result_write_close_actual_revoke || t.second_result_write_close_fenced
            || t.second_result_write_close_complete || t.second_result_write_close_rsp_valid;
        if(t.second_result_write_close_cfg_paid) {
            const auto cfg=read_write_cfg(t);
            if(out.second_write_cfg_install || !out.second_result_auth_accepted || cfg.tag!=auth_tag
               || cfg.status!=0 || !cfg.enable || cfg.allow_read || !cfg.allow_write || cfg.base!=base || cfg.end!=end)
                invalid=true;
            else
                out.second_write_cfg_install=cfg;
        }
#endif
        t.clk=1; t.eval(); ++out.cycles;
        const bool phy_good=commit_phy(pins,media,out);
        const bool advanced=media.advance();
        out.accepted_commands+=unsigned(take);
        out.sampled_report_payments+=unsigned(pay);
        out.second_result_auth_accepted|=take;
        out.adapter_fault|=invalid || !phy_good || !advanced;
        if(pay && !out.adapter_fault)
            out.paid_second_result_auth=report;
        else if(report && !t.second_auth_rsp_ready) {
            held=report;
            ++out.held_second_result_auth_samples;
        }
    }
    out.second_result_auth_timed_out=!out.paid_second_result_auth && out.cycles>=budget && !out.adapter_fault;
    t.clk=0; t.second_auth_valid=0; t.second_auth_rsp_ready=0; t.eval();
    const auto& grant=out.paid_second_result_auth;
    out.adapter_fault|=!(grant && grant->status==0 && grant->cfg_paid && grant->cfg_status==0)
        || !t.second_dest_grant_live || t.second_dest_grant_epoch!=row.epoch
        || t.second_dest_grant_base!=base || t.second_dest_grant_end!=end
        || t.second_auth_ready || t.second_auth_rsp_valid || t.dest_grant_live || t.host_result_valid || t.protocol_fault;
#ifdef AIGPU_DXA_SECOND_RESULT_WRITE_CLOSE
    out.adapter_fault|=!out.second_write_cfg_install;
#endif
}
#endif

#ifdef AIGPU_DXA_SECOND_RESULT_WRITE
void run_second_result_write(Tile& t,backend::PhyMedia& media,RunResult& out,
                             MediaScenario scenario,unsigned hold_cycles,std::uint32_t budget) {
    const auto& grant=*out.paid_second_result_auth;
    constexpr std::uint8_t tag=0x62, window_ok=0, window_media_error=5;
    constexpr std::uint64_t address=secondary_destination, end=address+beat_bytes;
    std::optional<SecondGuardedWriteReceipt> held;
    bool fault_after_booking=false;
    bool healthy_terminal_already_visible=false;
    const bool probe_before=scenario==MediaScenario::stale_readback_at_write_booking;
    const bool probe_after=scenario==MediaScenario::stale_readback_after_write_phy;
    while(out.cycles<budget && !out.adapter_fault && !out.paid_second_guarded_write) {
        t.clk=0; drive_command(t,{}); drive_responses(t,{});
        // Both controls exercise real public pins: re-offer the already retired
        // P239 command on the exact P241 booking edge, or after an actual PHY WR.
        // It must never be accepted, and never supplies a synthetic lower reply.
        const bool probe=!out.second_write_scope_probe &&
            ((probe_before && !out.second_guarded_write_accepted) ||
             (probe_after && out.second_write_phy_codeword.has_value()));
        t.second_result_readback_valid=probe || out.second_write_scope_probe;
        t.second_result_write_valid=!out.second_guarded_write_accepted;
        t.second_result_write_epoch=grant.epoch; t.second_result_write_prepare_id=grant.prepare_id;
        t.second_result_write_desc=grant.desc; t.second_result_write_tag=tag;
        t.second_result_write_rsp_ready=0;
        drive_phy(t,media); t.eval();
        const bool take=t.second_result_write_valid && t.second_result_write_ready;
        std::optional<SecondGuardedWriteReceipt> report;
        if(t.second_result_write_rsp_valid)
            report=SecondGuardedWriteReceipt{t.second_result_write_rsp_epoch,t.second_result_write_rsp_prepare_id,
                t.second_result_write_rsp_destination,t.second_result_write_rsp_desc,t.second_result_write_rsp_tag,
                t.second_result_write_rsp_status,t.second_result_write_rsp_write_status,
                bool(t.second_result_write_rsp_paid)};
        const bool owner=report && out.second_guarded_write_accepted && report->epoch==grant.epoch
            && report->prepare_id==grant.prepare_id && report->desc==grant.desc
            && report->tag==tag && report->destination==address;
        const bool stored=owner && report->status==0 && report->write_paid && report->write_status==window_ok;
        const bool device=owner && report->status==1 && report->write_paid && report->write_status==window_media_error;
        // Before a lower offer, no window receipt can be owed. After a held or
        // accepted offer, the *actual* raw status (including a clean write) pays.
        const bool protocol=owner && report->status==2 && (report->write_paid || report->write_status==window_ok);
        const bool exact=stored || device || protocol;
        const bool restable=!held || (report && *report==*held);
        const bool scope_fault=t.protocol_fault || !t.second_dest_grant_live || t.second_dest_grant_epoch!=grant.epoch
            || t.second_dest_grant_base!=address || t.second_dest_grant_end!=end
            || !t.allocation_live || !t.second_stock_lease_confirmed || t.second_stock_lease_boot_id!=grant.epoch
            || t.second_stock_lease_prepare_id!=grant.prepare_id;
        // Fault or scope loss may be the reason this already booked command
        // owes a diagnostic. Stay within the caller's deadline, continue clocking
        // real media, and preserve an already offered immutable terminal.
        fault_after_booking|=out.second_guarded_write_accepted && scope_fault;
        healthy_terminal_already_visible|=(stored || device) && !fault_after_booking && !scope_fault;
        const bool invalid=(scope_fault && !out.second_guarded_write_accepted)
            || !t.write_close_complete || t.host_result_valid || t.dest_grant_live || t.second_auth_rsp_valid
            || t.second_result_readback_rsp_valid || t.second_write_rsp_valid || t.second_tile_valid
            || (t.second_result_readback_valid && t.second_result_readback_ready) || (probe && probe_before && !take)
            || (report && !exact) || !restable;
        t.second_result_write_rsp_ready=!invalid && exact && out.held_second_guarded_write_samples>=hold_cycles;
        t.eval();
        const auto pins=sample_phy(t,out);
        const bool pay=t.second_result_write_rsp_valid && t.second_result_write_rsp_ready;
        t.clk=1; t.eval(); ++out.cycles;
        const bool phy_good=commit_phy(pins,media,out);
        const bool advanced=media.advance();
        bool wrong_write=false;
        if(phy_good) {
            for(std::size_t lane=0;lane<pins.accepts.size();++lane) {
                const auto& pin=pins.accepts[lane];
                if(!pin || pin->op!=backend::PhyOp::write) continue;
                // Checked from actual accepted lane/bank/row/column; never infer
                // the address or payload from the public RTL command.
                const auto local=(std::uint32_t(pin->row)*8u+pin->bank)*64u+pin->column;
                const auto beat=local*std::uint32_t(pins.accepts.size())+std::uint32_t(lane);
                if(!out.second_guarded_write_accepted || out.second_write_phy_codeword || beat!=address/beat_bytes)
                    wrong_write=true;
                else {
                    out.second_write_phy_beat=beat;
                    out.second_write_phy_codeword=pin->write_codeword;
                }
            }
        }
        out.accepted_commands+=unsigned(take);
        out.sampled_report_payments+=unsigned(pay);
        out.second_guarded_write_accepted|=take;
        out.second_write_scope_probe|=probe;
        out.adapter_fault|=invalid || !phy_good || !advanced || wrong_write;
        if(pay && !out.adapter_fault) {
            out.paid_second_guarded_write=report;
            out.second_write_fault_retired=protocol || fault_after_booking;
            if((fault_after_booking && !protocol && !healthy_terminal_already_visible) ||
               (protocol && !fault_after_booking) ||
               ((stored || device) && !out.second_write_phy_codeword))
                out.adapter_fault=true;
        } else if(report && !t.second_result_write_rsp_ready && !out.adapter_fault) {
            held=report;
            ++out.held_second_guarded_write_samples;
        }
    }
    out.second_guarded_write_timed_out=!out.paid_second_guarded_write && out.cycles>=budget && !out.adapter_fault;
    // A deliberately refused stale offer stays stable through the final sample;
    // it was never booked and cannot become a second report obligation.
    t.clk=0; t.second_result_readback_valid=out.second_write_scope_probe;
    t.second_result_write_valid=0; t.second_result_write_rsp_ready=0; t.eval();
    out.adapter_fault|=!out.paid_second_guarded_write || t.second_result_write_ready || t.second_result_write_rsp_valid
        || t.dest_grant_live || t.host_result_valid || (t.protocol_fault && !out.second_write_fault_retired);
}
#endif

#ifdef AIGPU_DXA_SECOND_RESULT_VERIFY
constexpr std::uint8_t second_verify_tag=0x55;
constexpr std::uint64_t second_verify_addr=secondary_destination;
constexpr std::uint32_t second_verify_beat=secondary_destination/beat_bytes;

void drive_second_verify(Tile& t,const SecondGuardedWriteReceipt& write,
                         std::uint8_t tag,bool valid) {
    t.clk=0; drive_command(t,{}); drive_responses(t,{});
    t.host_result_ready=0;
    t.second_result_verify_valid=valid;
    t.second_result_verify_epoch=write.epoch;
    t.second_result_verify_prepare_id=write.prepare_id;
    t.second_result_verify_desc=write.desc;
    t.second_result_verify_write_tag=write.tag;
    t.second_result_verify_read_tag=tag;
    t.second_result_verify_rsp_ready=0;
}

bool second_verify_scope(const Tile& t,const SecondGuardedWriteReceipt& write) {
    return t.allocation_live && t.second_stock_lease_confirmed
        && t.second_stock_lease_boot_id==write.epoch && t.second_stock_lease_prepare_id==write.prepare_id
        && t.second_dest_grant_live && t.second_dest_grant_epoch==write.epoch
        && t.second_dest_grant_base==second_verify_addr && t.second_dest_grant_end==second_verify_addr+beat_bytes;
}

bool second_verify_prior_quiet(const Tile& t) {
    return t.write_close_complete && !t.dest_grant_live && !t.host_result_valid
        && !t.second_auth_rsp_valid && !t.second_result_write_ready && !t.second_result_write_rsp_valid
        && !t.second_result_readback_rsp_valid && !t.second_write_rsp_valid && !t.second_tile_valid;
}

void run_second_verify_alias(Tile& t,backend::PhyMedia& media,RunResult& out,std::uint32_t budget) {
    const auto& write=*out.paid_second_guarded_write;
    const auto tag=std::uint8_t(out.paid_second_result_readback->tag^0x80u);
    // Establish a healthy prior state: its own failure must not be mistaken
    // for the actually refused old TMEM read tag class on the verify pins.
    drive_second_verify(t,write,tag,false);
    drive_phy(t,media); t.eval();
    out.adapter_fault|=t.protocol_fault || t.second_result_verify_ready || !second_verify_scope(t,write)
        || !second_verify_prior_quiet(t) || out.paid_result_packets!=1 || !media.idle();
    for(unsigned sample=0;sample<4 && out.cycles<budget && !out.adapter_fault;++sample) {
        drive_second_verify(t,write,tag,true);
        drive_phy(t,media); t.eval();
        const auto pins=sample_phy(t,out);
        bool stray_data=false;
        for(const auto& cmd:pins.accepts)
            stray_data|=cmd && (cmd->op==backend::PhyOp::read || cmd->op==backend::PhyOp::write);
        for(const auto& payment:pins.payments)
            stray_data|=payment.has_value();
        out.adapter_fault|=t.second_result_verify_ready || t.second_result_verify_rsp_valid
            || t.second_result_verify_cfg_paid || !second_verify_prior_quiet(t) || stray_data;
        t.clk=1; t.eval(); ++out.cycles;
        const bool phy_good=commit_phy(pins,media,out);
        const bool advanced=media.advance();
        out.adapter_fault|=!phy_good || !advanced;
        if(t.protocol_fault && !out.adapter_fault) out.second_verify_alias_denied=true;
    }
    t.clk=0; t.eval();
    out.adapter_fault|=!out.second_verify_alias_denied || !t.protocol_fault || !media.idle()
        || t.second_result_verify_ready || t.second_result_verify_rsp_valid || t.second_result_verify_cfg_paid;
}

#ifdef AIGPU_DXA_SECOND_READ_FAILURE
// Reoffer the retired public result-row command after one stalled
// observation. Keep VALID and identity stable through the final tail.
void replay_result_row(Tile& t, RunResult& out) {
  auto& a = out.second_read_failure;
  const auto& row = *out.paid_second_result_readback;
  t.second_result_readback_epoch = row.epoch;
  t.second_result_readback_prepare_id = row.prepare_id;
  t.second_result_readback_desc_id = row.desc;
  t.second_result_readback_tag = row.tag;
  t.second_result_readback_valid = 1;
  a.replay_cycle = out.cycles + 1;
  a.replay_tag = row.tag;
}

void drive_failure_probe(Tile& t, RunResult& out, SecondReadFailureProbe boundary, bool held) {
  const auto& a = out.second_read_failure;
  if (!a.replay_cycle && held && a.probe == boundary) {
    replay_result_row(t, out);
  }
}

// Monitor independent public diagnostics at the edge being sampled.
// A dropped grant is a policy veto. Only a paid lower disable can
// demonstrate physical revocation.
bool sample_failure_faults(const Tile& t, RunResult& out) {
  auto& a = out.second_read_failure;
  const auto cycle = out.cycles + 1;
  if (t.second_tmem_replay_row_fault && t.protocol_fault && !a.row_fault_cycle) {
    a.row_fault_cycle = cycle;
  }
  if (t.second_read_failure_protocol_fault && !a.owner_fault_cycle) {
    a.owner_fault_cycle = cycle;
  }
  a.grant_live = t.second_dest_grant_live;
  a.write_revoked |= t.second_result_write_close_actual_revoke;
  a.lease_live = t.allocation_live && t.second_stock_lease_confirmed;
  a.reuse |= t.second_tmem_retire_reuse_witness;
  if ((a.owner_fault_cycle && !t.second_read_failure_protocol_fault) || a.write_revoked || a.reuse) {
    return false;
  }
  if (!a.replay_cycle) {
    return true;
  }
  const auto& row = *out.paid_second_result_readback;
  return t.second_result_readback_valid && !t.second_result_readback_ready && !t.second_result_readback_rsp_valid
      && t.second_result_readback_epoch == row.epoch && t.second_result_readback_prepare_id == row.prepare_id
      && t.second_result_readback_desc_id == row.desc && t.second_result_readback_tag == row.tag
      && !t.second_tmem_raw_access_active && t.second_read_failure_quarantined
      && (cycle == a.replay_cycle ? !t.protocol_fault && !t.second_tmem_replay_row_fault
                                  : t.protocol_fault && t.second_tmem_replay_row_fault);
}
#endif

void run_second_result_verify(Tile& t,backend::PhyMedia& media,RunResult& out,
                              bool inject_read,unsigned hold_cycles,std::uint32_t budget) {
    const auto& write=*out.paid_second_guarded_write;
    const auto& row=*out.paid_second_result_readback;
    const auto before=media.stats();
    constexpr std::uint8_t window_ok=0, window_media_error=5;
    std::optional<SecondGuardedVerifyReceipt> held;
    bool saw_fault=false, clean_terminal_already_visible=false;
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
    const bool diagnose = t.second_read_failure_enable && inject_read;
#endif
    out.adapter_fault|=before.window_traffic[2].committed_writes!=1 ||
        before.window_traffic[2].accepted_reads!=0 || before.window_traffic[2].paid_reads!=0 ||
        !out.second_write_phy_codeword || out.second_write_phy_beat!=second_verify_beat ||
        out.paid_result_packets!=1 || !media.idle();

    while(out.cycles<budget && !out.adapter_fault && !out.paid_second_guarded_verify) {
        drive_second_verify(t,write,second_verify_tag,!out.second_guarded_verify_accepted);
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
        if (diagnose) {
            drive_failure_probe(t, out, SecondReadFailureProbe::held_verify, held.has_value());
        }
#endif
        drive_phy(t,media); t.eval();
        const bool take=t.second_result_verify_valid && t.second_result_verify_ready;
        const bool fault=t.protocol_fault || !second_verify_scope(t,write);
        saw_fault|=fault && out.second_guarded_verify_accepted;
        bool invalid=(fault && !out.second_guarded_verify_accepted) || !second_verify_prior_quiet(t);
        if(t.second_result_verify_cfg_paid) {
            const SecondVerifyCfgPayment cfg{t.second_result_verify_cfg_base,t.second_result_verify_cfg_end,
                t.second_result_verify_cfg_status,t.second_result_verify_cfg_tag,bool(t.second_result_verify_cfg_enable),
                bool(t.second_result_verify_cfg_allow_read),bool(t.second_result_verify_cfg_allow_write)};
            if(!out.second_guarded_verify_accepted || t.second_result_verify_rsp_valid || cfg.allow_write)
                invalid=true;
            else if(cfg.status==0 && cfg.tag==(second_verify_tag^0x40u) && cfg.enable && cfg.allow_read
                    && cfg.base==second_verify_addr && cfg.end==second_verify_addr+beat_bytes
                    && !out.second_verify_cfg_install && !out.second_verify_phy_request && !out.second_verify_cfg_revoke)
                out.second_verify_cfg_install=cfg;
            else if(cfg.status==1 && cfg.tag==(second_verify_tag^0x20u) && !cfg.enable && !cfg.allow_read
                    && cfg.base==0 && cfg.end==0 && out.second_verify_cfg_install && !out.second_verify_cfg_revoke
                    && (out.second_verify_phy_return || (saw_fault && !out.second_verify_phy_request)))
                out.second_verify_cfg_revoke=cfg;
            else
                invalid=true;
        }

        std::optional<SecondGuardedVerifyReceipt> report;
        if(t.second_result_verify_rsp_valid)
            report=SecondGuardedVerifyReceipt{t.second_result_verify_rsp_epoch,t.second_result_verify_rsp_prepare_id,
                t.second_result_verify_rsp_destination,t.second_result_verify_rsp_desc,t.second_result_verify_rsp_write_tag,
                t.second_result_verify_rsp_read_tag,t.second_result_verify_rsp_status,t.second_result_verify_rsp_read_status,
                t.second_result_verify_rsp_verified_bytes,bool(t.second_result_verify_rsp_install_paid),
                bool(t.second_result_verify_rsp_read_paid),bool(t.second_result_verify_rsp_revoke_paid),
                bool(t.second_result_verify_rsp_read_corrected),from_wire<Beat>(t.second_result_verify_rsp_verified_payload)};
        const bool all_native=out.second_verify_cfg_install && out.second_verify_cfg_revoke
            && out.second_verify_phy_request && out.second_verify_phy_return;
        const bool exact=report && out.second_guarded_verify_accepted && report->epoch==write.epoch
            && report->prepare_id==write.prepare_id && report->desc==write.desc
            && report->write_tag==write.tag && report->read_tag==second_verify_tag && report->destination==second_verify_addr
            && report->install_paid==bool(out.second_verify_cfg_install) && report->read_paid==bool(out.second_verify_phy_return)
            && report->revoke_paid==bool(out.second_verify_cfg_revoke) && report->install_paid==report->revoke_paid
            && (!report->read_paid ? !report->corrected && report->read_status==0 : report->read_status<=7);
        const bool published=exact && all_native && report->status==0 && report->read_status==window_ok && !report->corrected
            && report->verified_bytes==beat_bytes && report->payload==row.bytes && !out.second_verify_phy_return->media_error
            && out.second_verify_phy_return->read_codeword==*out.second_write_phy_codeword;
        const bool no_bytes=exact && report->verified_bytes==0 && report->payload==Beat{};
        const bool device=no_bytes && all_native && report->status==1 &&
            ((report->read_status==window_media_error && !report->corrected && out.second_verify_phy_return->media_error
                && out.second_verify_phy_return->read_codeword==backend::Codeword{}) ||
             (report->read_status==window_ok && report->corrected && !out.second_verify_phy_return->media_error));
        const bool mismatch=no_bytes && all_native && report->status==2 && report->read_status==window_ok
            && !report->corrected && !out.second_verify_phy_return->media_error;
        const bool protocol=no_bytes && report->status==3 && saw_fault;
        clean_terminal_already_visible|=(published || device || mismatch) && !saw_fault;
        bool owned=protocol || ((published || device || mismatch) && clean_terminal_already_visible);
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
        // The verifier may already have frozen its device-error packet
        // when a separate fault first becomes visible to this observer.
        if (diagnose && device && report->read_status == window_media_error && t.second_read_failure_quarantined
            && t.second_read_failure_verify_owed == 1 && (t.protocol_fault || t.second_read_failure_protocol_fault)) {
            owned = true;
        }
#endif
        invalid|=(report && !owned) || (held && (!report || !(*held==*report)));
        t.second_result_verify_rsp_ready=!invalid && owned && out.held_second_guarded_verify_samples>=hold_cycles;
        t.eval();
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
        if (diagnose) {
            invalid |= !sample_failure_faults(t, out);
        }
#endif
        const auto pins=sample_phy(t,out);
        const bool pay=t.second_result_verify_rsp_valid && t.second_result_verify_rsp_ready;

        // Bind the modeled return to the exact already accepted physical
        // READ's lane/token. Capture what was really present on the tile pins.
        for(std::size_t lane=0;lane<pins.payments.size();++lane) {
            if(!pins.payments[lane]) continue;
            const auto mask=1u<<lane;
            if(!out.second_verify_phy_request || out.second_verify_phy_return
                || lane!=out.second_verify_phy_request->lane || *pins.payments[lane]!=out.second_verify_phy_request->token)
                invalid=true;
            else
                out.second_verify_phy_return=backend::PhyCompletion{t.phy_cpl_token[lane],
                    from_wire(t.phy_cpl_rcode[lane]),bool(t.phy_cpl_error&mask)};
        }
        for(std::size_t lane=0;lane<pins.accepts.size();++lane) {
            const auto& c=pins.accepts[lane];
            if(!c) continue;
            if(c->op==backend::PhyOp::write) { invalid=true; continue; }
            if(c->op!=backend::PhyOp::read) continue;
            const auto local=(std::uint32_t(c->row)*8u+c->bank)*64u+c->column;
            const auto beat=local*std::uint32_t(pins.accepts.size())+std::uint32_t(lane);
            if(!out.second_guarded_verify_accepted || !out.second_verify_cfg_install
                || out.second_verify_cfg_revoke || out.second_verify_phy_request || beat!=second_verify_beat)
                invalid=true;
            else
                out.second_verify_phy_request=SecondVerifyPhyRequest{beat,std::uint8_t(lane),c->bank,c->column,c->token,c->row};
        }

        t.clk=1; t.eval(); ++out.cycles;
        const bool phy_good=commit_phy(pins,media,out);
        const bool advanced=media.advance();
        out.accepted_commands+=unsigned(take);
        out.sampled_report_payments+=unsigned(pay);
        out.second_guarded_verify_accepted|=take;
        out.adapter_fault|=invalid || !phy_good || !advanced;
        if(pay && !out.adapter_fault) {
            out.paid_second_guarded_verify=report;
            out.second_verify_fault_retired=protocol || saw_fault;
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
            if (t.second_read_failure_enable && report->read_status == window_media_error) {
                out.second_read_failure.verify_cycle = out.cycles;
            }
#endif
        } else if(report && !out.adapter_fault) {
            held=report;
            ++out.held_second_guarded_verify_samples;
        }
    }
    out.second_guarded_verify_timed_out=!out.paid_second_guarded_verify && out.cycles>=budget && !out.adapter_fault;
    drive_second_verify(t,write,second_verify_tag,false);
    t.eval();
    const auto& after=media.stats();
    const auto issued=unsigned(out.second_verify_phy_request.has_value()), paid=unsigned(out.second_verify_phy_return.has_value());
    const auto& slot=after.window_traffic[2];
    const bool paid_read_error=out.second_verify_phy_return && out.second_verify_phy_return->media_error;
    bool injected_terminal = out.paid_second_guarded_verify && out.paid_second_guarded_verify->status == 1;
    bool fault_accounted = out.second_verify_fault_retired;
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
    if (diagnose && out.paid_second_guarded_verify && paid_read_error && t.second_read_failure_quarantined
        && out.paid_second_guarded_verify->read_status == window_media_error && !t.second_read_failure_verify_owed) {
        // A fault first visible after payment belongs to the independent
        // diagnostic. Keep the earlier public receipt as originally seen.
        fault_accounted |= t.protocol_fault;
        injected_terminal |= out.second_verify_fault_retired && out.paid_second_guarded_verify->status == 3
            && t.second_read_failure_protocol_fault;
    }
#endif
    out.adapter_fault|=!out.paid_second_guarded_verify || t.second_result_verify_ready || t.second_result_verify_rsp_valid
        || t.second_result_verify_cfg_paid || !second_verify_prior_quiet(t) || !media.idle() || issued!=paid
        || (t.protocol_fault && !fault_accounted) || (!fault_accounted && !second_verify_scope(t,write))
        || after.read_commands!=before.read_commands+issued || after.write_commands!=before.write_commands
        || after.paid_completions!=before.paid_completions+paid || after.committed_writes!=before.committed_writes
        || slot.accepted_reads!=issued || slot.paid_reads!=paid || slot.committed_writes!=1
        || slot.paid_errors!=unsigned(paid_read_error)
        || after.paid_injected_read_errors!=before.paid_injected_read_errors+unsigned(inject_read)
        || (inject_read && (!injected_terminal || !paid_read_error
            || out.paid_second_guarded_verify->read_status!=window_media_error));
}
#endif

#ifdef AIGPU_DXA_SECOND_RESULT_WRITE_CLOSE
bool second_close_allocation(const Tile& t,const SecondGuardedVerifyReceipt& verify) {
    return t.allocation_live && t.second_stock_lease_confirmed && t.second_stock_lease_boot_id==verify.epoch
        && t.second_stock_lease_prepare_id==verify.prepare_id;
}

void run_second_result_write_close(Tile& t,backend::PhyMedia& media,RunResult& out,
                                   bool request_probe,unsigned hold_cycles,std::uint32_t budget) {
    if(request_probe && !out.paid_second_result_readback) {
        out.adapter_fault=true;
        return;
    }
    const auto& verify=*out.paid_second_guarded_verify;
    const auto& grant=*out.paid_second_result_auth;
    const auto close_tag=std::uint8_t(grant.tag^0x3du);
    constexpr std::uint64_t base=secondary_destination, end=base+beat_bytes;
    const auto before=media.stats();
    const auto host_before=out.paid_result_packets;
    std::optional<SecondGuardedWriteCloseReceipt> held;
    bool saw_fault=false, prior_success=false;
    out.adapter_fault|=!media.idle() || host_before!=1 || !out.delivered_result || !out.second_write_cfg_install
        || !out.second_verify_cfg_revoke || out.second_verify_cfg_revoke->status!=1
        || out.second_verify_cfg_revoke->tag!=(verify.read_tag^0x20u)
        || out.second_verify_cfg_revoke->enable || out.second_verify_cfg_revoke->allow_read
        || out.second_verify_cfg_revoke->allow_write || out.second_verify_cfg_revoke->base || out.second_verify_cfg_revoke->end
        || grant.epoch!=verify.epoch || grant.prepare_id!=verify.prepare_id || grant.desc!=verify.desc;
    while(out.cycles<budget && !out.adapter_fault && !out.paid_second_write_close) {
        t.clk=0; drive_command(t,{}); drive_responses(t,{});
        t.host_result_ready=0;
        t.second_result_write_close_valid=!out.second_write_close_accepted;
        t.second_result_write_close_epoch=verify.epoch; t.second_result_write_close_prepare_id=verify.prepare_id;
        t.second_result_write_close_desc=verify.desc; t.second_result_write_close_install_tag=grant.tag;
        t.second_result_write_close_write_tag=verify.write_tag; t.second_result_write_close_read_tag=verify.read_tag;
        t.second_result_write_close_rsp_ready=0;
        // The native owner first qualifies a clean quiet cycle. Sample that
        // eligibility without the stale command before probing the actual
        // booking edge. Never force a raw CFG reply or an internal RTL net.
        t.second_result_readback_valid=out.second_write_close_probe;
        drive_phy(t,media); t.eval();
        const bool probe=request_probe && t.second_result_write_close_valid
            && t.second_result_write_close_ready;
        if(probe) {
            const auto& stale=*out.paid_second_result_readback;
            t.second_result_readback_epoch=stale.epoch;
            t.second_result_readback_prepare_id=stale.prepare_id;
            t.second_result_readback_desc_id=stale.desc;
            t.second_result_readback_tag=stale.tag;
            t.second_result_readback_valid=1;
            t.eval();
        }
        // After the denied booking-edge offer, hold the old command stable.
        const bool take=t.second_result_write_close_valid && t.second_result_write_close_ready;
        const bool booked=out.second_write_close_accepted;
        const bool allocation=second_close_allocation(t,verify);
        const bool fenced=t.second_result_write_close_fenced;
        const bool closed=t.second_result_write_close_complete;
        const bool raw=t.second_result_write_close_actual_revoke;
        const bool previously_revoked=out.second_write_cfg_revoke.has_value();
        const bool public_scope=(!booked && !fenced && t.second_dest_grant_live &&
             t.second_dest_grant_epoch==grant.epoch && t.second_dest_grant_base==base && t.second_dest_grant_end==end) ||
             (booked && fenced && !t.second_dest_grant_live && !t.second_dest_grant_epoch &&
              !t.second_dest_grant_base && !t.second_dest_grant_end);
        bool invalid=!public_scope || !allocation || !t.write_close_complete || t.dest_grant_live
            || t.host_result_valid || t.second_auth_rsp_valid || t.second_result_write_rsp_valid
            || t.second_result_readback_rsp_valid || t.second_result_verify_rsp_valid || t.second_result_verify_cfg_paid
            || t.second_tile_valid || t.second_write_rsp_valid || closed!=previously_revoked
            || (!booked && t.protocol_fault)
            || ((probe || out.second_write_close_probe) && t.second_result_readback_ready)
            || (probe && !take);
        saw_fault|=booked && t.protocol_fault;
        if(t.second_result_write_close_cfg_paid) {
            const auto cfg=read_write_cfg(t);
            if(!raw || !booked || previously_revoked || cfg.tag!=close_tag || cfg.status!=1 || cfg.enable
               || cfg.allow_read || cfg.allow_write || cfg.base || cfg.end || t.second_result_write_close_rsp_valid)
                invalid=true;
            else
                out.second_write_cfg_revoke=cfg;
        } else if(raw) invalid=true;

        std::optional<SecondGuardedWriteCloseReceipt> report;
        if(t.second_result_write_close_rsp_valid)
            report=SecondGuardedWriteCloseReceipt{t.second_result_write_close_rsp_epoch,t.second_result_write_close_rsp_prepare_id,
                t.second_result_write_close_rsp_base,t.second_result_write_close_rsp_end,t.second_result_write_close_rsp_desc,
                t.second_result_write_close_rsp_install_tag,t.second_result_write_close_rsp_write_tag,
                t.second_result_write_close_rsp_read_tag,t.second_result_write_close_rsp_close_tag,
                t.second_result_write_close_rsp_status,t.second_result_write_close_rsp_cfg_status,
                bool(t.second_result_write_close_rsp_cfg_paid)};
        const bool exact=report && booked && report->epoch==verify.epoch && report->prepare_id==verify.prepare_id
            && report->desc==verify.desc && report->install_tag==grant.tag && report->write_tag==verify.write_tag
            && report->read_tag==verify.read_tag && report->close_tag==close_tag && report->base==base && report->end==end
            && report->cfg_paid==previously_revoked && report->cfg_status==unsigned(previously_revoked);
        const bool clean=exact && report->status==0 && report->cfg_paid;
        const bool diagnostic=exact && report->status==2 && saw_fault;
        prior_success|=clean && !saw_fault;
        const bool owned=diagnostic || (clean && prior_success);
        invalid|=(report && !owned) || (held && (!report || !(*held==*report)));
        t.second_result_write_close_rsp_ready=owned && !invalid && out.held_second_write_close_samples>=hold_cycles;
        t.eval();
        const auto pins=sample_phy(t,out);
        const bool pay=t.second_result_write_close_rsp_valid && t.second_result_write_close_rsp_ready;
        for(std::size_t lane=0;lane<pins.accepts.size();++lane) {
            const auto& cmd=pins.accepts[lane];
            if(!cmd) continue;
            // CFG is local to the stock guard. Periodic PRE/REF bookkeeping
            // is independent; no physical data commands or new ACT may issue.
            if(cmd->op==backend::PhyOp::precharge || cmd->op==backend::PhyOp::refresh)
                ++out.second_write_close_audit.maintenance;
            else
                invalid=true;
        }
        for(const auto& paid:pins.payments) invalid|=paid.has_value();

        t.clk=1; t.eval(); ++out.cycles;
        const bool phy_good=commit_phy(pins,media,out);
        const bool advanced=media.advance();
        out.accepted_commands+=unsigned(take);
        out.sampled_report_payments+=unsigned(pay);
        out.second_write_close_accepted|=take;
        out.second_write_close_probe|=probe;
        out.adapter_fault|=invalid || !phy_good || !advanced;
        if(pay && !out.adapter_fault) {
            out.paid_second_write_close=report;
            out.second_write_close_fault_retired=diagnostic || saw_fault;
        } else if(report && !out.adapter_fault) {
            held=report;
            ++out.held_second_write_close_samples;
        }
    }
    out.second_write_close_timed_out=!out.paid_second_write_close && out.cycles>=budget && !out.adapter_fault;
    t.clk=0; t.second_result_write_close_valid=0; t.second_result_write_close_rsp_ready=0; t.eval();
    const auto& after=media.stats();
    auto& audit=out.second_write_close_audit;
    audit.phy_reads=after.read_commands-before.read_commands;
    audit.phy_writes=after.write_commands-before.write_commands;
    audit.phy_paid=after.paid_completions-before.paid_completions;
    audit.host_packets=out.paid_result_packets-host_before;
    audit.fenced=t.second_result_write_close_fenced;
    audit.closed=t.second_result_write_close_complete;
    audit.allocation_live=second_close_allocation(t,verify);
    const bool fault=out.second_write_close_fault_retired;
    out.adapter_fault|=!out.paid_second_write_close || !media.idle() || t.second_result_write_close_ready
        || t.second_result_write_close_rsp_valid || t.second_result_write_close_cfg_paid || t.second_result_write_close_actual_revoke
        || !audit.fenced || !audit.allocation_live || t.host_result_valid || t.dest_grant_live || t.second_dest_grant_live
        || audit.phy_reads || audit.phy_writes || audit.phy_paid || audit.host_packets
        || after.committed_writes!=before.committed_writes || audit.closed!=out.second_write_cfg_revoke.has_value()
        || (out.paid_second_write_close && audit.closed!=out.paid_second_write_close->cfg_paid)
        || (t.protocol_fault && !fault) || (!fault && !audit.closed)
        || (request_probe && (!out.second_write_close_probe || !fault || !audit.closed));
}
#endif

#ifdef AIGPU_DXA_SECOND_HOST_RESULT
void drive_second_host(Tile& t,const SecondGuardedWriteCloseReceipt& close,bool valid,
                       std::uint8_t presented_close_tag) {
    t.clk=0; drive_command(t,{}); drive_responses(t,{});
    t.host_result_ready=0;
    t.second_host_cmd_valid=valid; t.second_host_cmd_epoch=close.epoch;
    t.second_host_cmd_prepare_id=close.prepare_id; t.second_host_cmd_desc=close.desc;
    t.second_host_cmd_install_tag=close.install_tag; t.second_host_cmd_write_tag=close.write_tag;
    t.second_host_cmd_read_tag=close.read_tag; t.second_host_cmd_close_tag=presented_close_tag;
    t.second_host_result_ready=0;
}

bool second_host_scope(const Tile& t,const SecondGuardedWriteCloseReceipt& close) {
    return t.allocation_live && t.second_stock_lease_confirmed && t.second_stock_lease_boot_id==close.epoch
        && t.second_stock_lease_prepare_id==close.prepare_id && t.write_close_complete
        && t.second_result_write_close_fenced && t.second_result_write_close_complete
        && !t.dest_grant_live && !t.second_dest_grant_live;
}

bool second_host_prior_quiet(const Tile& t) {
    return !t.host_result_valid && !t.lease_retire_rsp_valid && !t.second_tile_valid
        && !t.second_write_rsp_valid && !t.second_result_readback_ready && !t.second_result_readback_rsp_valid
        && !t.second_auth_rsp_valid && !t.second_result_write_ready && !t.second_result_write_rsp_valid
        && !t.second_result_verify_ready && !t.second_result_verify_rsp_valid && !t.second_result_verify_cfg_paid
        && !t.second_result_write_close_ready && !t.second_result_write_close_rsp_valid
        && !t.second_result_write_close_actual_revoke && !t.second_result_write_close_cfg_paid;
}

bool no_data_pins(const PhyEdge& edge) {
    for(const auto& payment:edge.payments)
        if(payment) return false;
    for(const auto& cmd:edge.accepts)
        if(cmd && (cmd->op==backend::PhyOp::read || cmd->op==backend::PhyOp::write)) return false;
    return true;
}

void advance_host_edge(Tile& t,backend::PhyMedia& media,RunResult& out,const PhyEdge& edge) {
    t.clk=1; t.eval(); ++out.cycles;
    const bool good=commit_phy(edge,media,out);
    const bool advanced=media.advance();
    out.adapter_fault|=!good || !advanced || !no_data_pins(edge);
}

#ifdef AIGPU_DXA_SECOND_READ_FAILURE
SecondReadFailureReceipt failure_payload(const Tile& t) {
  return {t.second_read_failure_rsp_epoch, t.second_read_failure_rsp_prepare,
          t.second_read_failure_rsp_source_tag, t.second_read_failure_rsp_desc,
          t.second_read_failure_rsp_write_tag, t.second_read_failure_rsp_read_tag,
          t.second_read_failure_rsp_destination, t.second_read_failure_rsp_op,
          t.second_read_failure_rsp_read_status, t.second_read_failure_rsp_installed,
          t.second_read_failure_rsp_revoked, t.second_read_failure_rsp_cfg_owed,
          t.second_read_failure_rsp_guard_owed, t.second_read_failure_rsp_verify_owed,
          bool(t.second_read_failure_rsp_data_fenced), bool(t.second_read_failure_rsp_read_revoked),
          bool(t.second_read_failure_rsp_write_grant_live), bool(t.second_read_failure_rsp_host_visible),
          bool(t.second_read_failure_rsp_tmem_live), bool(t.second_read_failure_rsp_reuse),
          bool(t.second_read_failure_rsp_reset_required), bool(t.second_read_failure_rsp_ownership_known),
          bool(t.second_read_failure_rsp_cleanup_fault)};
}

bool second_read_error_confirmed(const RunResult& out, const backend::MediaStats& stats) {
  const auto& source = out.second_source;
  const auto& write = out.paid_second_guarded_write;
  const auto& verify = out.paid_second_guarded_verify;
  const auto& request = out.second_verify_phy_request;
  const auto& returned = out.second_verify_phy_return;
  const auto& target = stats.window_traffic[2];
  return source.enabled && source.install_paid && source.consume && source.handoff
      && source.raw_installed == 3 && !source.raw_rollback && !source.raw_revoked
      && !source.cfg_pending && !source.guard_pending && source.current == source.tracked
      && !source.invalid && !source.fault && source.last_cycle && source.terminal_cycle > source.last_cycle
      && source.terminal_tag == source.source_tag && !source.terminal_status && !source.terminal_corrected
      && source.terminal_bytes == source.expected_bytes && source.byte_count == source.expected_bytes
      && write && write->write_paid && !write->status && !write->write_status
      && write->destination == second_verify_addr && write->epoch == source.epoch
      && write->prepare_id == source.prepare && out.second_write_phy_codeword
      && out.second_write_phy_beat == second_verify_beat && verify
      && (verify->status == 1 || (verify->status == 3 && out.second_verify_fault_retired))
      && verify->read_status == 5 && !verify->corrected
      && verify->install_paid && verify->read_paid && verify->revoke_paid
      && verify->verified_bytes == 0 && verify->payload == Beat{}
      && out.second_verify_cfg_install && out.second_verify_cfg_revoke
      && request && request->beat == second_verify_beat && returned && returned->media_error
      && returned->token == request->token && returned->read_codeword == backend::Codeword{}
      && target.committed_writes == 1 && target.accepted_reads == 1 && target.paid_reads == 1
      && target.paid_errors == 1 && stats.paid_injected_read_errors == 1
      && out.paid_result_packets == 1 && !out.paid_second_host && !out.paid_second_write_close
      && !out.paid_second_tmem_retire;
}

bool quarantine_data_quiet(const Tile& t, const SecondGuardedWriteReceipt& write) {
  // The stock lease stays live even if the policy grant is masked.
  // Accept that independent veto only on a faulted path. Continue to
  // exclude C2 and C3 disables, readmission and consumer payment.
  const bool masked = t.protocol_fault && !t.second_dest_grant_live && !t.second_dest_grant_epoch
      && !t.second_dest_grant_base && !t.second_dest_grant_end && t.allocation_live
      && t.second_stock_lease_confirmed && t.second_stock_lease_boot_id == write.epoch
      && t.second_stock_lease_prepare_id == write.prepare_id;
  return (second_verify_scope(t, write) || masked) && second_verify_prior_quiet(t) && second_host_prior_quiet(t)
      && t.second_read_failure_quarantined
      && !t.second_read_failure_verify_owed && !t.second_result_write_close_fenced
      && !t.second_result_write_close_complete && !t.second_host_result_valid && !t.second_host_cmd_ready
      && !t.second_tmem_retire_cmd_ready && !t.second_tmem_retire_rsp_valid && !t.second_tmem_retire_fenced
      && !t.second_tmem_retire_stock_empty && !t.second_tmem_retire_reuse_witness
      && !native_second_stock_present(t) && !t.second_tmem_lower_cmd_take && !t.second_tmem_lower_rsp_take
      && !t.second_tmem_raw_access_active && !t.prepare_ready && !t.rearm_request_ready
      && !t.second_import_ready && !t.second_import_rsp_valid && !t.second_auth_ready
      && !t.second_readback_ready && !t.second_compute_ready && !t.second_compute_native_commit
      && t.second_source_cfg_close_selected && t.second_source_data_quiet && t.second_source_phy_quiet
      && !t.second_source_data_active && !t.second_source_feed_audit && !t.second_source_consumed
      && !t.second_source_guard_req_take && !t.second_source_guard_rsp_take
      && !t.second_source_install_cmd_ready && !t.second_source_install_rsp_valid
      && !t.second_source_close_cmd_ready && !t.second_source_close_rsp_valid
      && !t.second_source_closed && !t.second_source_close_ack;
}

bool quarantine_quiet(const Tile& t, const SecondGuardedWriteReceipt& write) {
  return quarantine_data_quiet(t, write) && !t.second_source_protocol_fault
      && !t.second_source_cfg_req_take && !t.second_source_cfg_rsp_valid && !t.second_source_cfg_rsp_take;
}

void run_second_read_failure(Tile& t, backend::PhyMedia& media, RunResult& out, bool deny,
                             unsigned hold, std::uint32_t budget) {
  constexpr unsigned denial_limit = 128;
  constexpr unsigned tail = 64;
  auto& a = out.second_read_failure;
  const auto before = media.stats();
  if (!second_read_error_confirmed(out, before) || !media.idle() || a.verify_cycle != out.cycles) {
    out.adapter_fault = true;
    return;
  }
  const auto& w = *out.paid_second_guarded_write;
  const auto& v = *out.paid_second_guarded_verify;
  const auto& s = out.second_source;
  const auto drive = [&]() {
    t.clk = 0;
    drive_command(t, {});
    drive_responses(t, {});
    t.second_read_failure_rsp_ready = 0;
    drive_failure_probe(t, out, SecondReadFailureProbe::held_failure, a.sampled.has_value());
    drive_phy(t, media);
    t.eval();
  };
  while (out.cycles < budget && !out.adapter_fault && !a.paid && (!deny || a.held < denial_limit)) {
    drive();
    const auto r = failure_payload(t);
    // The packet reports ownership at publication. A later independent
    // fault is visible on a separate sticky output and cannot edit it.
    const bool clean = r.data_fenced && r.write_grant_live && r.ownership_known && !r.cleanup_fault;
    const bool damaged = r.cleanup_fault && t.second_read_failure_protocol_fault
        && (!r.ownership_known || (r.write_grant_live && r.data_fenced));
    const bool exact = t.second_read_failure_rsp_valid && r.epoch == v.epoch && r.prepare_id == v.prepare_id
        && r.source_tag == s.source_tag && r.desc == v.desc && r.write_tag == v.write_tag
        && r.read_tag == v.read_tag && r.destination == v.destination && r.op == 0
        && r.read_status == v.read_status && r.installed == s.raw_installed && r.revoked == s.raw_revoked
        && r.cfg_owed == s.cfg_pending && r.guard_owed == s.guard_pending && r.verify_owed == 0
        && r.read_revoked && !r.host_visible && r.tmem_live && !r.reuse && r.reset_required
        && (damaged || (clean && (a.sampled || !t.second_read_failure_protocol_fault)));
    if (!exact || !quarantine_quiet(t, w) || (a.sampled && !(*a.sampled == r))) {
      out.adapter_fault = true;
      break;
    }
    t.second_read_failure_rsp_ready = !deny && a.held >= hold;
    t.eval();
    const bool pay = t.second_read_failure_rsp_valid && t.second_read_failure_rsp_ready;
    if (!t.second_read_failure_rsp_valid || !(failure_payload(t) == r) || !quarantine_quiet(t, w)
        || !sample_failure_faults(t, out)) {
      out.adapter_fault = true;
      break;
    }
    advance_host_edge(t, media, out, sample_phy(t, out));
    if (!a.sampled) {
      a.sampled = r;
      a.offer_cycle = out.cycles;
    }
    if (pay) {
      a.paid = true;
      a.paid_cycle = out.cycles;
    } else {
      ++a.held;
    }
  }
  while (a.paid && out.cycles < budget && !out.adapter_fault && a.quiet_tail_samples < tail) {
    drive();
    // Keep the consumer ready to expose any duplicate, even a one-edge pulse.
    t.second_read_failure_rsp_ready = 1;
    t.eval();
    if (t.second_read_failure_rsp_valid || !quarantine_quiet(t, w) || !sample_failure_faults(t, out)) {
      out.adapter_fault = true;
      break;
    }
    advance_host_edge(t, media, out, sample_phy(t, out));
    ++a.quiet_tail_samples;
  }
  drive();
  const auto& after = media.stats();
  a.timed_out = !out.adapter_fault && ((!a.paid && (out.cycles >= budget || (deny && a.held == denial_limit)))
      || (a.paid && a.quiet_tail_samples != tail && out.cycles >= budget));
  out.adapter_fault |= !quarantine_quiet(t, w) || !media.idle()
      || ((out.second_verify_fault_retired || t.protocol_fault) && !a.owner_fault_cycle)
      || bool(a.owner_fault_cycle) != bool(t.second_read_failure_protocol_fault)
      || after.read_commands != before.read_commands || after.write_commands != before.write_commands
      || after.paid_completions != before.paid_completions || after.committed_writes != before.committed_writes
      || !a.sampled || a.offer_cycle != a.verify_cycle + 1
      || (a.paid && (deny || a.held != hold || a.paid_cycle != a.offer_cycle + hold
          || t.second_read_failure_rsp_valid || a.quiet_tail_samples != tail))
      || (!a.paid && (!a.timed_out || !t.second_read_failure_rsp_valid || !(failure_payload(t) == *a.sampled)));
  if (a.probe != SecondReadFailureProbe::none) {
    const bool early = a.probe == SecondReadFailureProbe::held_verify;
    const auto first_stall = early ? a.verify_cycle - hold : a.offer_cycle;
    out.adapter_fault |= !a.paid || !a.sampled || a.replay_cycle != first_stall + 1
        || a.row_fault_cycle != a.replay_cycle + 1 || a.owner_fault_cycle != a.row_fault_cycle + 1
        || a.sampled->cleanup_fault != early || a.sampled->ownership_known == early
        || a.sampled->write_grant_live == early || out.second_verify_fault_retired != early
        || a.grant_live || a.write_revoked || !a.lease_live || a.reuse;
  }
}
#endif

#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
using SourceControl = SecondSourceErrorControl;

bool source_error_options(const SecondImportCase& request, MediaScenario scenario, unsigned hold) {
  if (request.source_error_revoke && (!request.source_windows || !request.read_failure
      || request.deny_read_failure || request.read_failure_probe != SecondReadFailureProbe::none)) {
    return false;
  }
  switch (request.source_error_control) {
    case SourceControl::none:
      return true;
    case SourceControl::replay_held:
      if (hold < 3) {
        return false;
      }
      [[fallthrough]];
    case SourceControl::replay_final_cfg:
    case SourceControl::deny_cfg0:
    case SourceControl::deny_cfg1:
    case SourceControl::deny_report:
      return request.source_error_revoke && scenario == MediaScenario::fail_second_destination_read;
  }
  return false;
}

SecondSourceErrorReceipt source_error_payload(const Tile& t) {
  return {t.second_source_error_rsp_epoch, t.second_source_error_rsp_prepare,
          t.second_source_error_rsp_source_tag, t.second_source_error_rsp_install_tag,
          t.second_source_error_rsp_revoke_tag, t.second_source_error_rsp_read_status,
          t.second_source_error_rsp_booked, t.second_source_error_rsp_known,
          t.second_source_error_rsp_revoked, bool(t.second_source_error_rsp_cleanup_fault)};
}

// Reconcile the live ownership outputs with actual commands and payments
// seen *before* this edge, then validate both native heads and the typed
// output. A second evaluation after changing READY must agree.
bool sample_source_error(const Tile& t, RunResult& out, unsigned allow, bool final_fault) {
  auto& a = out.second_source_error;
  const auto& s = out.second_source;
  const auto& original = out.second_read_failure;
  const bool active = a.cmd_cycle != 0;
  const bool issue = active && !s.raw_revoked && !s.cfg_pending;
  const bool offer = s.raw_revoked == 3 && !a.paid_cycle;
  const bool replayed = original.replay_cycle && out.cycles >= original.replay_cycle;
  a.booked = t.second_source_error_booked;
  a.cfg_owed = t.second_source_error_cfg_owed;
  a.known = t.second_source_error_known;
  a.revoked = t.second_source_error_revoked;
  a.protocol_fault = t.second_source_error_protocol_fault;
  if (!sample_failure_faults(t, out) || !quarantine_data_quiet(t, *out.paid_second_guarded_write)
      || t.second_read_failure_rsp_valid || bool(t.protocol_fault) != replayed
      || bool(t.second_source_protocol_fault) != replayed || a.protocol_fault != replayed
      || bool(t.second_source_error_active) != active || bool(t.second_source_error_cmd_ready) != !active
      || bool(t.second_source_error_rsp_valid) != offer || a.booked != (s.cfg_pending | s.raw_revoked)
      || a.known != (active ? 3 : 0) || a.revoked != s.raw_revoked || a.cfg_owed != s.cfg_pending
      || t.second_source_cfg_req_take != (issue ? 3 : 0) || t.second_source_cfg_rsp_valid != s.cfg_pending
      || t.second_source_cfg_rsp_take != allow || t.second_source_actual_revoke != allow
      || t.second_source_actual_install || t.second_source_actual_rollback) {
    return false;
  }
  for (unsigned lane = 0; lane < 2; ++lane) {
    if ((s.cfg_pending & (1u << lane)) && (std::uint8_t(t.second_source_cfg_rsp_tag >> (8 * lane))
        != s.cfg_pending_commands[lane].tag || ((t.second_source_cfg_rsp_status >> (2 * lane)) & 3u) != 1)) {
      return false;
    }
  }
  if (offer) {
    const auto r = source_error_payload(t);
    if (r.epoch != s.epoch || r.prepare_id != s.prepare || r.source_tag != s.source_tag
        || r.install_tag != s.install_tags || r.revoke_tag != a.revoke_tag
        || r.read_status != original.sampled->read_status || r.booked != a.booked
        || r.known != a.known || r.revoked != a.revoked || r.cleanup_fault != final_fault
        || (a.sampled && !(*a.sampled == r))) {
      return false;
    }
    if (!a.sampled) {
      a.sampled = r;
      a.offer_cycle = out.cycles + 1;
    }
  }
  return true;
}

void run_second_source_error(Tile& t, backend::PhyMedia& media, RunResult& out,
                             SourceControl control, unsigned hold, std::uint32_t budget) {
  constexpr unsigned denial_limit = 128;
  constexpr unsigned tail = 64;
  auto& a = out.second_source_error;
  const auto& original = out.second_read_failure;
  const auto& s = out.second_source;
  const auto before = media.stats();
  if (!original.paid || original.timed_out || !original.sampled || original.sampled->cleanup_fault
      || !original.sampled->ownership_known || original.owner_fault_cycle || original.quiet_tail_samples != tail
      || original.paid_cycle + tail != out.cycles || !second_read_error_confirmed(out, before)
      || !out.paid_second_result_readback || !media.idle() || !quarantine_quiet(t, *out.paid_second_guarded_write)) {
    out.adapter_fault = true;
    return;
  }
  const unsigned denied = control == SourceControl::deny_cfg0 ? 1 : control == SourceControl::deny_cfg1 ? 2 : 0;
  const bool deny_report = control == SourceControl::deny_report;
  const bool final_fault = control == SourceControl::replay_final_cfg;
  const bool held_fault = control == SourceControl::replay_held;
  const auto drive = [&]() {
    t.clk = 0;
    drive_command(t, {});
    drive_responses(t, {});
    t.second_read_failure_rsp_ready = 1;
    t.second_source_error_cmd_valid = !a.cmd_cycle;
    t.second_source_error_cmd_epoch = s.epoch;
    t.second_source_error_cmd_prepare = s.prepare;
    t.second_source_error_cmd_tag = s.source_tag;
    t.second_source_cfg_terminal_allow = 0;
    t.second_source_error_rsp_ready = 0;
    drive_phy(t, media);
    t.eval();
  };
  while (!out.adapter_fault && out.cycles < budget && !a.timed_out && a.quiet_tail_samples < tail) {
    drive();
    if (!sample_source_error(t, out, 0, final_fault)) {
      out.adapter_fault = true;
      break;
    }
    // Stall both native heads twice. Normally pay slot 1 first, hold
    // slot 0 independently, then pay it. Withhold only the chosen slot.
    unsigned allow = 0;
    if (s.cfg_pending == 3 && a.cfg_held[0] >= 2 && a.cfg_held[1] >= 2) {
      allow = denied == 2 ? 1 : 2;
    } else if (!denied && s.cfg_pending == 1 && a.cfg_held[0] >= 5) {
      allow = 1;
    }
    if (!original.replay_cycle && ((final_fault && allow == 1 && s.raw_revoked == 2)
        || (held_fault && a.held == 1))) {
      replay_result_row(t, out);
    }
    t.second_source_cfg_terminal_allow = allow;
    t.second_source_error_rsp_ready = !deny_report && (a.paid_cycle || (a.sampled && a.held >= hold));
    t.eval();
    if (!sample_source_error(t, out, allow, final_fault)) {
      out.adapter_fault = true;
      break;
    }
    const bool command = t.second_source_error_cmd_valid && t.second_source_error_cmd_ready;
    const bool offered = t.second_source_error_rsp_valid;
    const bool paid = offered && t.second_source_error_rsp_ready;
    const bool sealed = a.paid_cycle != 0;
    const unsigned stalled = t.second_source_cfg_rsp_valid & ~t.second_source_cfg_rsp_take;
    if (t.second_source_cfg_req_take == 3) {
      a.revoke_tag = t.second_source_cfg_tag;
    }
    advance_host_edge(t, media, out, sample_phy(t, out));
    if (command) {
      a.cmd_cycle = out.cycles;
      ++out.accepted_commands;
    }
    for (unsigned lane = 0; lane < 2; ++lane) {
      if (stalled & (1u << lane)) {
        ++a.cfg_held[lane];
        a.timed_out |= (denied & (1u << lane)) && a.cfg_held[lane] == denial_limit;
      }
    }
    if (paid) {
      a.paid_cycle = out.cycles;
      ++out.sampled_report_payments;
    } else if (offered) {
      ++a.held;
      a.timed_out |= deny_report && a.held == denial_limit;
    } else if (sealed) {
      ++a.quiet_tail_samples;
    }
  }
  drive();
  const auto& after = media.stats();
  const bool native_block = denied && s.cfg_pending == denied && !a.sampled && !a.held;
  const bool report_block = deny_report && a.sampled && a.held == denial_limit;
  const bool complete = a.sampled && a.paid_cycle && a.held == hold && a.paid_cycle == a.offer_cycle + hold
      && a.quiet_tail_samples == tail && !s.cfg_pending && s.raw_revoked == 3;
  a.timed_out |= !complete && out.cycles >= budget;
  out.adapter_fault |= !sample_source_error(t, out, 0, final_fault) || !media.idle()
      || a.cmd_cycle != original.paid_cycle + tail + 1 || !a.cmd_cycle || a.booked != 3
      || a.revoke_tag != std::uint16_t(s.install_tags ^ 0x3d3du) || s.raw_revoked != (3u ^ denied)
      || s.guard_pending || s.current != s.tracked || s.close_cmd || s.close_paid || s.ack || s.closed
      || s.fault != (final_fault || held_fault) || s.invalid
      || after.read_commands != before.read_commands || after.write_commands != before.write_commands
      || after.paid_completions != before.paid_completions || after.committed_writes != before.committed_writes
      || (a.timed_out ? (a.paid_cycle || a.quiet_tail_samples || !(native_block || report_block)) : !complete);
  if (final_fault || held_fault) {
    const auto event = final_fault ? a.offer_cycle - 1 : a.offer_cycle + 1;
    out.adapter_fault |= !complete || original.replay_cycle != event || original.row_fault_cycle != event + 1
        || original.owner_fault_cycle != event + 2 || original.grant_live || original.write_revoked
        || !original.lease_live || original.reuse || !a.protocol_fault;
  }
}
#endif

void run_second_host(Tile& t,backend::PhyMedia& media,RunResult& out,MediaScenario scenario,
                     unsigned hold_cycles,std::uint32_t budget) {
    const auto& close=*out.paid_second_write_close;
    const auto& verify=*out.paid_second_guarded_verify;
    const auto& row=*out.paid_second_result_readback;
    const auto before=media.stats();
    auto& audit=out.second_host_audit;
    // Independent runner bindings: check the actual preceding CFG payments
    // and native raw READ return before ever driving a second host request.
    const auto& read_close=out.second_verify_cfg_revoke;
    const auto& write_close=out.second_write_cfg_revoke;
    const auto& native_read=out.second_verify_phy_return;
    audit.read_revoke_paid=read_close && read_close->status==1 && read_close->tag==(verify.read_tag^0x20u)
        && !read_close->enable && !read_close->allow_read && !read_close->allow_write && !read_close->base && !read_close->end;
    audit.write_revoke_paid=write_close && write_close->status==1 && write_close->tag==close.close_tag
        && !write_close->enable && !write_close->allow_read && !write_close->allow_write && !write_close->base && !write_close->end;
    audit.write_close_paid=close.status==0 && close.cfg_paid && close.cfg_status==1
        && close.base==secondary_destination && close.end==secondary_destination+beat_bytes
        && close.close_tag==(close.install_tag^0x3du);
    out.adapter_fault|=!(audit.read_revoke_paid && audit.write_revoke_paid && audit.write_close_paid)
        || !out.second_write_close_audit.allocation_live || out.second_write_close_audit.host_packets!=0
        || !out.delivered_result || out.paid_result_packets!=1 || out.delivered_result->epoch==close.epoch
        || out.delivered_result->dst!=destination || !media.idle() || !native_read || native_read->media_error
        || !out.second_write_phy_codeword || native_read->read_codeword!=*out.second_write_phy_codeword
        || verify.epoch!=close.epoch || verify.prepare_id!=close.prepare_id || verify.desc!=close.desc
        || verify.write_tag!=close.write_tag || verify.read_tag!=close.read_tag || verify.destination!=close.base
        || verify.payload!=row.bytes || verify.verified_bytes!=beat_bytes || verify.corrected
        || !(verify.install_paid && verify.read_paid && verify.revoke_paid && verify.read_status==0 && verify.status==0);
    const SecondHostPacket expected{close.epoch,close.prepare_id,close.base,close.desc,close.install_tag,
                                   close.write_tag,close.read_tag,close.close_tag,verify.payload};
    const bool stale=scenario==MediaScenario::stale_second_host_tag;
    const bool probe=scenario==MediaScenario::stale_readback_while_second_host_held;
    const unsigned minimum_hold=probe && hold_cycles<4 ? 4u : hold_cycles;

    drive_second_host(t,close,false,close.close_tag); drive_phy(t,media); t.eval();
    out.adapter_fault|=!t.second_host_cmd_ready || t.second_host_result_valid || t.protocol_fault
        || t.second_host_result_protocol_fault || !second_host_scope(t,close) || !second_host_prior_quiet(t);
    if(stale) {
        const auto bad_tag=std::uint8_t(close.close_tag^0x80u);
        for(unsigned sample=0; sample<4 && out.cycles<budget && !out.adapter_fault;++sample) {
            drive_second_host(t,close,true,bad_tag);
            drive_phy(t,media);t.eval();
            out.adapter_fault|=t.second_host_cmd_ready || t.second_host_result_valid || !second_host_prior_quiet(t);
            advance_host_edge(t,media,out,sample_phy(t,out));
            if(t.second_host_result_protocol_fault && t.protocol_fault && !out.adapter_fault)
                out.second_host_alias_denied=true;
        }
        out.adapter_fault|=!out.second_host_alias_denied || t.second_host_result_valid;
    } else {
        bool observed_fault=false;
        while(out.cycles<budget && !out.adapter_fault && !out.paid_second_host) {
            drive_second_host(t,close,!out.second_host_accepted,close.close_tag);
            // Exercise a real retired public P239 owner once the dedicated
            // host VALID was seen stalled; no fake lower reply/fault pin.
            const bool late_probe=probe && out.sampled_second_host && !out.second_host_probe;
            t.second_result_readback_valid=late_probe || out.second_host_probe;
            t.second_result_readback_epoch=row.epoch; t.second_result_readback_prepare_id=row.prepare_id;
            t.second_result_readback_desc_id=row.desc; t.second_result_readback_tag=row.tag;
            drive_phy(t,media); t.eval();
            const bool take=t.second_host_cmd_valid && t.second_host_cmd_ready;
            const bool healthy_scope=second_host_scope(t,close);
            observed_fault|=out.second_host_accepted && (t.protocol_fault || !healthy_scope);
            bool invalid=(!out.second_host_accepted && (t.protocol_fault || !healthy_scope)) || !second_host_prior_quiet(t);
            std::optional<SecondHostPacket> packet;
            if(t.second_host_result_valid)
                packet=SecondHostPacket{t.second_host_result_epoch,t.second_host_result_prepare_id,
                    t.second_host_result_destination,t.second_host_result_desc,t.second_host_result_install_tag,
                    t.second_host_result_write_tag,t.second_host_result_read_tag,t.second_host_result_close_tag,
                    from_wire<Beat>(t.second_host_result_payload)};
            const bool exact=packet && out.second_host_accepted && *packet==expected;
            invalid|=(packet && !exact) || (out.sampled_second_host && (!packet || !(*packet==*out.sampled_second_host)));
            if(exact && !out.sampled_second_host && !invalid)
                out.sampled_second_host=packet;
            t.second_host_result_ready=exact && !invalid && out.held_second_host_samples>=minimum_hold
                && (!probe || (out.second_host_probe && observed_fault && t.second_host_result_protocol_fault));
            t.eval();
            const bool pay=t.second_host_result_valid && t.second_host_result_ready;
            const auto edge=sample_phy(t,out);
            out.adapter_fault|=invalid;
            advance_host_edge(t,media,out,edge);
            out.accepted_commands+=unsigned(take);
            out.sampled_report_payments+=unsigned(pay);
            out.second_host_accepted|=take;
            out.second_host_probe|=late_probe;
            if(pay && !out.adapter_fault) {
                out.paid_second_host=packet;
            out.second_host_paid_cycle=out.cycles;
                ++out.paid_second_host_packets;
                out.second_host_fault_retired=observed_fault;
            } else if(packet && !out.adapter_fault)
                ++out.held_second_host_samples;
        }
        out.second_host_timed_out=!out.paid_second_host && out.cycles>=budget && !out.adapter_fault;
        out.adapter_fault|=!out.paid_second_host || out.paid_second_host_packets!=1
            || (probe && (!out.second_host_probe || !out.second_host_fault_retired));
        // Present the same no-longer-eligible command again. No stale
        // residual data or third public packet may appear on either channel.
        for(unsigned sample=0; sample<4 && out.cycles<budget && !out.adapter_fault;++sample) {
            drive_second_host(t,close,true,close.close_tag);
            t.second_host_result_ready=1;
            drive_phy(t,media);t.eval();
            const bool quiet=!t.second_host_cmd_ready && !t.second_host_result_valid && second_host_prior_quiet(t)
                && from_wire<Beat>(t.second_host_result_payload)==Beat{};
            out.adapter_fault|=!quiet;
            advance_host_edge(t,media,out,sample_phy(t,out));
            if(quiet && !out.adapter_fault) ++audit.replay_blocked;
        }
        out.adapter_fault|=audit.replay_blocked!=4;
    }
    drive_second_host(t,close,false,close.close_tag); t.eval();
    const auto& after=media.stats();
    audit.phy_reads=after.read_commands-before.read_commands;
    audit.phy_writes=after.write_commands-before.write_commands;
    audit.phy_paid=after.paid_completions-before.paid_completions;
    audit.allocation_live=second_host_scope(t,close);
    const bool drained_fault=out.second_host_alias_denied || out.second_host_fault_retired;
    out.adapter_fault|=!audit.allocation_live || !second_host_prior_quiet(t) || !media.idle()
        || t.second_host_cmd_ready || t.second_host_result_valid || audit.phy_reads || audit.phy_writes || audit.phy_paid
        || after.committed_writes!=before.committed_writes
        || (t.protocol_fault && !drained_fault);
}
#endif

#ifdef AIGPU_DXA_SECOND_TMEM_LEASE_RETIRE
void drive_second_tmem_retire(Tile& t,const SecondHostPacket& paid,std::uint32_t cookie,bool valid) {
    t.clk=0; drive_command(t,{});drive_responses(t,{});
    t.host_result_ready=0; t.second_host_cmd_valid=0; t.second_host_result_ready=0;
    t.second_tmem_retire_cmd_valid=valid;
    t.second_tmem_retire_cmd_epoch=paid.epoch; t.second_tmem_retire_cmd_prepare_id=cookie;
    t.second_tmem_retire_cmd_desc=paid.desc; t.second_tmem_retire_cmd_region=1; t.second_tmem_retire_cmd_owner=2;
    t.second_tmem_retire_rsp_ready=0;
    t.second_result_readback_valid=0; t.second_result_readback_rsp_ready=0;
}

bool tmem_prior_quiet(const Tile& t) {
    return second_host_prior_quiet(t) && !t.second_host_cmd_ready && !t.second_host_result_valid
        && !t.dest_grant_live && !t.second_dest_grant_live && !t.prepare_rsp_valid && !t.import_ready
        && !t.second_import_ready && !t.second_import_rsp_valid && !t.second_readback_ready
        && !t.second_readback_rsp_valid && !t.second_compute_ready && !t.rearm_request_ready;
}

void run_second_tmem_retire(Tile& t,backend::PhyMedia& media,RunResult& out,MediaScenario scenario,
                            unsigned hold_cycles,std::uint32_t budget) {
    const auto& paid=*out.paid_second_host;
    const auto& earlier_row=*out.paid_second_result_readback;
    const auto old_cookie=out.paid_lease_retire->prepare_id;
    const auto before=media.stats();
    auto& audit=out.second_tmem_retire_audit;
    const bool alias=scenario==MediaScenario::stale_second_tmem_cookie;
    const bool request_probe=scenario==MediaScenario::stale_readback_after_second_tmem_booking;
    const auto observe_scope=[&] {
        audit.native_lease_fault_samples+=unsigned(bool(t.second_tmem_native_lease_fault));
        audit.raw_access_samples+=unsigned(bool(t.second_tmem_raw_access_active));
    };
    out.adapter_fault|=!media.idle() || audit.setup.size!=4
        || !audit.setup_cmd_cycle || !audit.setup_paid_cycle
        || !out.first_host_paid_cycle || !out.second_host_paid_cycle
        || !(out.first_host_paid_cycle<audit.setup_cmd_cycle && audit.setup_cmd_cycle<audit.setup.samples[0].cycle
             && audit.setup.samples[3].cycle<audit.setup_paid_cycle && audit.setup_paid_cycle<out.second_host_paid_cycle)
        || !out.paid_second_stock_lease || paid.prepare_id!=out.paid_second_stock_lease->id
        || old_cookie>=paid.prepare_id || paid.prepare_id==std::numeric_limits<std::uint32_t>::max()
        || out.paid_result_packets!=1 || out.paid_second_host_packets!=1
        || !out.second_host_audit.allocation_live || !out.second_host_audit.write_close_paid;

    if(alias) {
        // Prove the exact identity would be ready before submitting the
        // expired first cookie. It must not borrow the current lease.
        drive_second_tmem_retire(t,paid,paid.prepare_id,false);drive_phy(t,media);t.eval();observe_scope();
        audit.fresh_cookie_ready=t.second_tmem_retire_cmd_ready && !t.second_tmem_retire_cmd_valid
            && t.second_tmem_retire_cmd_prepare_id==paid.prepare_id;
        out.adapter_fault|=!audit.fresh_cookie_ready || t.protocol_fault || !t.allocation_live
            || !t.second_stock_lease_confirmed || !tmem_prior_quiet(t);
        for(unsigned i=0;i<4 && out.cycles<budget && !out.adapter_fault;++i) {
            drive_second_tmem_retire(t,paid,old_cookie,true);drive_phy(t,media);t.eval();observe_scope();
            const bool denied=t.second_tmem_retire_cmd_valid && !t.second_tmem_retire_cmd_ready
                && t.second_tmem_retire_cmd_prepare_id==old_cookie;
            out.adapter_fault|=!denied || t.second_tmem_retire_rsp_valid || t.second_tmem_replay_row_fault
                || t.second_tmem_retire_fenced || t.second_tmem_retire_stock_empty || t.second_tmem_retire_reuse_witness
                || !t.allocation_live || !t.second_stock_lease_confirmed || !tmem_prior_quiet(t)
                || native_second_stock_present(t) || t.second_tmem_lower_cmd_take || t.second_tmem_lower_rsp_take;
            advance_host_edge(t,media,out,sample_phy(t,out));
            if(denied && !out.adapter_fault) {
                ++audit.stale_cookie_denied; audit.stale_cookie=t.second_tmem_retire_cmd_prepare_id;
                if(t.protocol_fault) out.second_tmem_retire_alias_denied=true;
            }
        }
        out.adapter_fault|=!out.second_tmem_retire_alias_denied || audit.stale_cookie_denied!=4;
    } else {
        std::optional<SecondTmemRetireReceipt> held;
        bool saw_fault=false;
        while(out.cycles<budget && !out.adapter_fault && !out.paid_second_tmem_retire) {
            drive_second_tmem_retire(t,paid,paid.prepare_id,!out.second_tmem_retire_accepted);
            const bool probe_now=request_probe && audit.lower_cmd_cycle!=0 && !audit.replay_probe_cycle;
            // One retired P239 tuple, for one sampled edge. Its own
            // registered diagnosis must appear while native stock still
            // pays the independently owed release, not replace that debt.
            if(probe_now) {
                t.second_result_readback_valid=1;
                t.second_result_readback_epoch=earlier_row.epoch; t.second_result_readback_prepare_id=earlier_row.prepare_id;
                t.second_result_readback_desc_id=earlier_row.desc; t.second_result_readback_tag=earlier_row.tag;
            }
            drive_phy(t,media);t.eval();observe_scope();
            const bool take=t.second_tmem_retire_cmd_valid && t.second_tmem_retire_cmd_ready;
            const bool booked=out.second_tmem_retire_accepted;
            const bool lower_booked=audit.lower_cmd_cycle!=0;
            const auto cycle=out.cycles+1;
            const bool replay_denied=probe_now && t.second_result_readback_valid && !t.second_result_readback_ready
                && !t.second_result_readback_rsp_valid && !t.second_tmem_replay_row_fault && !t.protocol_fault
                && t.second_tmem_native_take && t.second_tmem_native_op==1;
            if(t.second_tmem_replay_row_fault && t.protocol_fault && !audit.row_fault_cycle)
                audit.row_fault_cycle=cycle;
            saw_fault|=booked && t.protocol_fault;
            bool invalid=(!booked && (t.protocol_fault || !t.allocation_live || !t.second_stock_lease_confirmed))
                || (probe_now && !replay_denied) || !tmem_prior_quiet(t) || t.second_tmem_retire_reuse_witness
                || bool(t.second_tmem_retire_fenced)!=booked || (booked && t.second_import_published)
                || (lower_booked && t.allocation_live);

            if(t.second_tmem_lower_cmd_take) {
                if(!booked || lower_booked || t.second_tmem_lower_cmd_id!=paid.prepare_id
                   || !t.allocation_live || audit.retire.size!=0) invalid=true;
                else {audit.lower_cmd_cycle=cycle; audit.lower_cmd_id=t.second_tmem_lower_cmd_id;}
            }
            if(native_second_stock_present(t)) {
                if(!lower_booked || t.allocation_live || t.second_tmem_lower_rsp_take
                   || !append_second_stock_sample(audit.retire,native_second_stock_sample(t,cycle),true)) invalid=true;
            }
            if(t.second_tmem_lower_rsp_take) {
                const auto seen=std::uint8_t(t.second_tmem_lower_rsp_stock_seen);
                const auto status=std::uint8_t(t.second_tmem_lower_rsp_status);
                const bool shaped=(status==0 && seen==3 && audit.retire.size==4)
                    || (status==3 && seen==(audit.retire.size==4 ? 3 : audit.retire.size>=2 ? 1 : 0));
                if(!lower_booked || audit.lower_paid_cycle || t.second_tmem_lower_rsp_id!=paid.prepare_id
                   || t.allocation_live || !shaped) invalid=true;
                else {
                    audit.lower_paid_cycle=cycle;audit.lower_rsp_id=t.second_tmem_lower_rsp_id;
                    audit.lower_status=status;audit.lower_stock_seen=seen;
                }
            }

            std::optional<SecondTmemRetireReceipt> report;
            if(t.second_tmem_retire_rsp_valid)
                report=SecondTmemRetireReceipt{t.second_tmem_retire_rsp_epoch,t.second_tmem_retire_rsp_prepare_id,
                    t.second_tmem_retire_rsp_desc,t.second_tmem_retire_rsp_region,t.second_tmem_retire_rsp_owner,
                    t.second_tmem_retire_rsp_status,t.second_tmem_retire_rsp_stock_seen,
                    bool(t.second_tmem_retire_rsp_lower_paid)};
            const auto seen=std::uint8_t(audit.retire.size==4 ? 3 : audit.retire.size>=2 ? 1 : 0);
            const bool same=report && booked && report->epoch==paid.epoch && report->prepare_id==paid.prepare_id
                && report->desc==paid.desc && report->region==1 && report->owner==2
                && report->stock_seen==seen && report->lower_paid==bool(audit.lower_paid_cycle)
                && (!audit.lower_paid_cycle || audit.lower_paid_cycle<cycle);
            const bool exact_ok=same && report->status==0 && audit.lower_paid_cycle && audit.lower_status==0
                && seen==3 && !t.allocation_live;
            const bool clean=exact_ok && t.second_tmem_retire_stock_empty && !saw_fault;
            // A later diagnosis cannot erase already exposed transport
            // debt. Pay the immutable report, never certify healthy output.
            const bool faulted=same && saw_fault && (report->status==3
                || (exact_ok && (held.has_value() || t.second_tmem_retire_stock_empty)));
            invalid|=(report && !(clean || faulted)) || (held && (!report || !(*held==*report)))
                || (t.second_tmem_retire_stock_empty && seen!=3);
            t.second_tmem_retire_rsp_ready=(clean || faulted) && !invalid && out.held_second_tmem_retire_samples>=hold_cycles;
            t.eval();
            const bool pay=t.second_tmem_retire_rsp_valid && t.second_tmem_retire_rsp_ready;
            out.adapter_fault|=invalid;
            advance_host_edge(t,media,out,sample_phy(t,out));
            out.accepted_commands+=unsigned(take); out.sampled_report_payments+=unsigned(pay);
            if(take) audit.cmd_cycle=cycle;
            out.second_tmem_retire_accepted|=take;
            if(replay_denied && !out.adapter_fault) {
                audit.replay_probe_cycle=cycle; ++audit.replay_denied;
                audit.replay_epoch=t.second_result_readback_epoch;
                audit.replay_prepare_id=t.second_result_readback_prepare_id;
                audit.replay_desc=t.second_result_readback_desc_id; audit.replay_tag=t.second_result_readback_tag;
                out.second_tmem_retire_probe=true;
            }
            if(pay && !out.adapter_fault) {
                out.paid_second_tmem_retire=report; audit.public_paid_cycle=cycle;
                out.second_tmem_retire_fault_retired=faulted || saw_fault;
            } else if(report && !out.adapter_fault) {
                held=report; ++out.held_second_tmem_retire_samples;
            }
        }
        out.second_tmem_retire_timed_out=!out.paid_second_tmem_retire && out.cycles>=budget && !out.adapter_fault;
        out.adapter_fault|=!out.paid_second_tmem_retire;
        // No third setup, host or repeat close, even after a settled empty
        // witness. Drive the real existing public channels with separate
        // ready held high so mere absence of a host pay cannot hide VALID.
        for(unsigned i=0;i<4 && out.cycles<budget && !out.adapter_fault;++i) {
            drive_second_tmem_retire(t,paid,paid.prepare_id,true);
            t.prepare_valid=1; t.prepare_id=paid.prepare_id+1;
            t.second_host_cmd_valid=1; t.second_host_result_ready=1;
            t.second_tmem_retire_rsp_ready=1;
            drive_phy(t,media);t.eval();observe_scope();
            if(t.second_tmem_retire_reuse_witness && !audit.reuse_cycle) audit.reuse_cycle=out.cycles+1;
            const bool no_setup=!t.prepare_ready && !t.prepare_rsp_valid && !t.allocation_live;
            const bool no_host=!t.host_result_valid && !t.second_host_result_valid && !t.second_host_cmd_ready;
            const bool no_close=!t.second_tmem_retire_cmd_ready && !t.second_tmem_retire_rsp_valid;
            out.adapter_fault|=!no_setup || !no_host || !no_close || !tmem_prior_quiet(t)
                || native_second_stock_present(t) || t.second_tmem_lower_cmd_take || t.second_tmem_lower_rsp_take;
            advance_host_edge(t,media,out,sample_phy(t,out));
            if(!out.adapter_fault) {
                ++audit.third_setup_blocked; ++audit.third_host_blocked; ++audit.repeat_retire_blocked;
            }
        }
        out.adapter_fault|=audit.repeat_retire_blocked!=4;
        if(request_probe) {
            out.adapter_fault|=!out.second_tmem_retire_probe || !out.second_tmem_retire_fault_retired
                || audit.replay_denied!=1 || audit.replay_probe_cycle<=audit.lower_cmd_cycle
                || audit.row_fault_cycle!=audit.replay_probe_cycle+1 || audit.retire.size!=4
                || audit.retire.samples[0].cycle!=audit.replay_probe_cycle
                || audit.retire.samples[1].cycle!=audit.row_fault_cycle
                || audit.lower_paid_cycle<=audit.retire.samples[3].cycle || audit.lower_status!=0
                || audit.lower_stock_seen!=3 || audit.public_paid_cycle<=audit.lower_paid_cycle;
        } else {
            out.adapter_fault|=audit.replay_probe_cycle || audit.replay_denied || audit.row_fault_cycle;
        }
    }

    drive_second_tmem_retire(t,paid,paid.prepare_id,false);t.eval();observe_scope();
    const auto& after=media.stats();
    audit.phy_reads=after.read_commands-before.read_commands;
    audit.phy_writes=after.write_commands-before.write_commands;
    audit.phy_paid=after.paid_completions-before.paid_completions;
    audit.fenced=t.second_tmem_retire_fenced; audit.stock_empty=t.second_tmem_retire_stock_empty;
    audit.reuse=t.second_tmem_retire_reuse_witness; audit.allocation_live=t.allocation_live;
    audit.lease_confirmed=t.second_stock_lease_confirmed;
    const bool fault=out.second_tmem_retire_fault_retired || out.second_tmem_retire_alias_denied;
    out.adapter_fault|=!media.idle() || !tmem_prior_quiet(t) || t.second_tmem_retire_cmd_ready || t.second_tmem_retire_rsp_valid
        || audit.phy_reads || audit.phy_writes || audit.phy_paid || after.committed_writes!=before.committed_writes
        || audit.raw_access_samples || audit.native_lease_fault_samples
        || (t.protocol_fault && !fault) || (fault && audit.reuse)
        || (audit.reuse && audit.reuse_cycle<=audit.public_paid_cycle)
        || (!fault && (!audit.fenced || !audit.stock_empty || !audit.reuse || audit.allocation_live || audit.lease_confirmed));
}
#endif

} // namespace

FrameCodec configured_frame_codec() {
    constexpr std::array<FrameCodec,3> profiles{FrameCodec::gzip,FrameCodec::lz4,FrameCodec::snappy};
    return profiles[AIGPU_DXA_RAW_PROFILE==3 ? 0 : AIGPU_DXA_RAW_PROFILE];
}

bool selectable_frame_codec() { return AIGPU_DXA_RAW_PROFILE==3; }

bool paid_lease_retire_enabled() {
#ifdef AIGPU_DXA_PAID_LEASE_RETIRE
    return true;
#else
    return false;
#endif
}

bool second_stock_lease_enabled() {
#ifdef AIGPU_DXA_SECOND_STOCK_LEASE
    return true;
#else
    return false;
#endif
}

bool paid_boot_rearm_enabled() {
#ifdef AIGPU_DXA_PAID_BOOT_REARM
    return true;
#else
    return false;
#endif
}

bool paid_source_retire_enabled() {
#ifdef AIGPU_DXA_PAID_SOURCE_RETIRE
    return true;
#else
    return false;
#endif
}

RunResult run_file_frame(const std::uint8_t* bytes,std::size_t length,
                         Identity id,unsigned hold_cycles,std::uint32_t budget,MediaScenario scenario,
                         DestinationSlot slot,FrameCheck check,std::optional<SecondImportCase> second) {
    RunResult out;
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
    if (second && !source_error_options(*second, scenario, hold_cycles)) {
        return out;
    }
#endif
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
    if (second && second->deny_read_failure
        && (!second->read_failure || scenario != MediaScenario::fail_second_destination_read)) {
        return out;
    }
    if (second && second->read_failure_probe != SecondReadFailureProbe::none) {
        if (!second->read_failure || second->deny_read_failure || hold_cycles < 3
            || scenario != MediaScenario::fail_second_destination_read
            || (second->read_failure_probe != SecondReadFailureProbe::held_verify
                && second->read_failure_probe != SecondReadFailureProbe::held_failure)) {
            return out;
        }
        out.second_read_failure.probe = second->read_failure_probe;
    }
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
    if(second && (!second->source_windows || !second->retire_tmem || second->use_retired_tag ||
       second->abort_compute || (scenario!=MediaScenario::clean && scenario!=MediaScenario::fail_second_destination_read)))
        return out;
    out.second_source.enabled=second && second->source_windows;
#else
    if(second && second->source_windows) return out;
#endif
#ifndef AIGPU_DXA_SECOND_IMPORT
    if(second) return out;
#else
    if(second && (!second->bytes || second->length==0 || second->length>max_frame_bytes ||
                 (second->check.codec!=FrameCodec::gzip)!=second->check.decoded_crc32.has_value()))
        return out;
#endif
#ifndef AIGPU_DXA_SECOND_READBACK
    if(second && second->readback) return out;
#endif
#ifndef AIGPU_DXA_SECOND_COMPUTE
    if(second && (second->compute || second->abort_compute)) return out;
#else
    if(second && ((second->compute && !second->readback) || (second->abort_compute && !second->compute)))
        return out;
#endif
#ifndef AIGPU_DXA_SECOND_WRITEBACK
    if(second && second->writeback) return out;
#else
    if(second && (second->writeback!=second->compute || (second->writeback && !second->readback)))
        return out;
#endif
#ifndef AIGPU_DXA_SECOND_RESULT_READBACK
    if(second && second->result_readback) return out;
#else
    if(second && second->result_readback && !second->writeback) return out;
#endif
#ifndef AIGPU_DXA_SECOND_RESULT_AUTH
    if(second && second->authorize_result) return out;
#else
    if(second && second->authorize_result && (!second->result_readback || slot!=DestinationSlot::primary)) return out;
#endif
    // The selected HDL codec is fixed at build time. Reject a different
    // descriptor before constructing any simulated endpoint or clock.
    if(!selectable_frame_codec() && check.codec!=configured_frame_codec()) return out;
    const bool tmem_probe=scenario==MediaScenario::stale_second_tmem_cookie
        || scenario==MediaScenario::stale_readback_after_second_tmem_booking;
#ifndef AIGPU_DXA_SECOND_TMEM_LEASE_RETIRE
    if(tmem_probe || (second && second->retire_tmem)) return out;
#else
    if((tmem_probe && (!second || !second->retire_tmem)) ||
       (second && second->retire_tmem && (!second->deliver_result || slot!=DestinationSlot::primary))) return out;
#endif
    const bool host_probe=scenario==MediaScenario::stale_second_host_tag ||
        scenario==MediaScenario::stale_readback_while_second_host_held;
#ifndef AIGPU_DXA_SECOND_HOST_RESULT
    if(host_probe || (second && second->deliver_result)) return out;
#else
    if((host_probe && (!second || !second->deliver_result)) ||
       (second && second->deliver_result && (!second->close_result_write || slot!=DestinationSlot::primary))) return out;
#endif
    const bool close_probe=scenario==MediaScenario::stale_readback_at_write_close;
#ifndef AIGPU_DXA_SECOND_RESULT_WRITE_CLOSE
    if(close_probe || (second && second->close_result_write)) return out;
#else
    if((close_probe && (!second || !second->close_result_write)) ||
       (second && second->close_result_write && (!second->verify_result || slot!=DestinationSlot::primary))) return out;
#endif
    const bool error_case=scenario==MediaScenario::fail_destination_write;
    const bool second_error=scenario==MediaScenario::fail_second_destination_write;
    const bool second_probe=scenario==MediaScenario::stale_readback_at_write_booking
        || scenario==MediaScenario::stale_readback_after_write_phy;
#ifndef AIGPU_DXA_SECOND_RESULT_WRITE
    if(second_error || second_probe || (second && second->write_result)) return out;
#else
    if(((second_error || second_probe) && (!second || !second->write_result)) ||
       (second && second->write_result && (!second->authorize_result || slot!=DestinationSlot::primary))) return out;
#endif
    const bool second_read_error=scenario==MediaScenario::fail_second_destination_read;
    const bool second_verify_alias=scenario==MediaScenario::stale_second_verify_tag;
#ifndef AIGPU_DXA_SECOND_RESULT_VERIFY
    if(second_read_error || second_verify_alias || (second && second->verify_result)) return out;
#else
    if(((second_read_error || second_verify_alias) && (!second || !second->verify_result)) ||
       (second && second->verify_result && (!second->write_result || slot!=DestinationSlot::primary))) return out;
#endif
#ifndef AIGPU_DXA_SECOND_SLOT
    if(slot!=DestinationSlot::primary) return out;
#endif
#ifdef AIGPU_DXA_STOCK_WRITE_ERROR_CLOSE
    const auto policy=WriteErrorPolicy::wait_for_stock_close;
#else
    if(error_case) return out;
    const auto policy=WriteErrorPolicy::stop_on_report;
#endif
#ifdef AIGPU_DXA_PAID_RESULT
    constexpr auto result_policy=ResultPolicy::require_paid_payload;
#else
    constexpr auto result_policy=ResultPolicy::metadata_only;
#endif
    auto client=Client::create(id,bytes,length,policy,result_policy,slot,check);
    if(!client || budget<8 || hold_cycles>budget/8) return out;
    backend::MediaConfig cfg;
    cfg.lanes=2;cfg.latency=8;
    cfg.windows[0]={source_begin,source_end,false,true};
    cfg.windows[1]={destination,destination+std::uint32_t(beat_bytes),false,true};
#if defined(AIGPU_DXA_SECOND_SLOT) || defined(AIGPU_DXA_SECOND_RESULT_WRITE)
    cfg.windows[2]={secondary_destination,secondary_destination+std::uint32_t(beat_bytes),false,true};
#endif
    if(error_case) cfg.one_shot_write_error=backend::WriteError{result_address(slot)};
    if(second_error) cfg.one_shot_write_error=backend::WriteError{secondary_destination};
    if(second_read_error) cfg.one_shot_read_error_after_commit=secondary_destination;
    backend::PhyMedia media(cfg);
    if(!media.good()) return out;
    Tile t;
    std::array<std::optional<Receipt>,7> held_receipts{};
    std::optional<ResultPacket> held_payload;
    t.host_result_ready=0;
    t.lease_retire_rsp_ready=0;
    t.source_retire_rsp_ready=0;
    t.rearm_request_valid=0;t.rearm_retired_id=0;
#ifdef AIGPU_DXA_SECOND_IMPORT
    t.second_import_valid=0; t.second_import_rsp_ready=0; t.second_import_tag=0;
    t.second_import_epoch=0; t.second_import_base=0; t.second_import_bytes=0;
    t.second_import_codec=0; t.second_import_crc_present=0; t.second_import_crc32=0;
#endif
#ifdef AIGPU_DXA_SECOND_READBACK
    t.second_readback_valid=0; t.second_readback_rsp_ready=0;
    t.second_readback_epoch=0; t.second_readback_prepare_id=0; t.second_readback_tag=0;
#endif
#ifdef AIGPU_DXA_SECOND_COMPUTE
    t.second_compute_valid=0; t.second_tile_ready=0;
    t.second_compute_epoch=0; t.second_compute_desc_id=0;
    t.second_compute_abort_valid=0; t.second_compute_abort_epoch=0; t.second_compute_abort_desc_id=0;
#endif
#ifdef AIGPU_DXA_SECOND_WRITEBACK
    t.second_result_store_tag=0; t.second_write_rsp_ready=0;
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_READBACK
    t.second_result_readback_valid=0; t.second_result_readback_epoch=0; t.second_result_readback_prepare_id=0;
    t.second_result_readback_desc_id=0; t.second_result_readback_tag=0; t.second_result_readback_rsp_ready=0;
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_AUTH
    t.second_auth_valid=0; t.second_auth_epoch=0; t.second_auth_prepare_id=0;
    t.second_auth_desc=0; t.second_auth_tag=0; t.second_auth_rsp_ready=0;
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_WRITE
    t.second_result_write_valid=0; t.second_result_write_epoch=0; t.second_result_write_prepare_id=0;
    t.second_result_write_desc=0; t.second_result_write_tag=0; t.second_result_write_rsp_ready=0;
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_VERIFY
    t.second_result_verify_valid=0; t.second_result_verify_epoch=0; t.second_result_verify_prepare_id=0;
    t.second_result_verify_desc=0; t.second_result_verify_write_tag=0; t.second_result_verify_read_tag=0;
    t.second_result_verify_rsp_ready=0;
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_WRITE_CLOSE
    t.second_result_write_close_valid=0; t.second_result_write_close_rsp_ready=0;
    t.second_result_write_close_epoch=0; t.second_result_write_close_prepare_id=0;
    t.second_result_write_close_desc=0; t.second_result_write_close_install_tag=0;
    t.second_result_write_close_write_tag=0; t.second_result_write_close_read_tag=0;
#endif
#ifdef AIGPU_DXA_SECOND_HOST_RESULT
    t.second_host_cmd_valid=0; t.second_host_cmd_epoch=0; t.second_host_cmd_prepare_id=0;
    t.second_host_cmd_desc=0; t.second_host_cmd_install_tag=0; t.second_host_cmd_write_tag=0;
    t.second_host_cmd_read_tag=0; t.second_host_cmd_close_tag=0; t.second_host_result_ready=0;
#endif
#ifdef AIGPU_DXA_SECOND_TMEM_LEASE_RETIRE
    t.second_tmem_retire_cmd_valid=0; t.second_tmem_retire_cmd_epoch=0; t.second_tmem_retire_cmd_prepare_id=0;
    t.second_tmem_retire_cmd_desc=0; t.second_tmem_retire_cmd_region=0; t.second_tmem_retire_cmd_owner=0;
    t.second_tmem_retire_rsp_ready=0;
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
    t.second_source_install_cmd_valid=0;t.second_source_install_rsp_ready=0;
    t.second_source_install_cmd_epoch=0;t.second_source_install_cmd_prepare=0;t.second_source_install_cmd_tag=0;
    t.second_source_close_cmd_valid=0;t.second_source_close_rsp_ready=0;
    t.second_source_close_cmd_epoch=0;t.second_source_close_cmd_prepare=0;t.second_source_close_cmd_tag=0;
    t.second_source_cfg_terminal_allow=0;
#endif
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
    t.second_read_failure_enable = second && second->read_failure;
    t.second_read_failure_rsp_ready = 0;
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
    t.second_source_error_cmd_valid = 0;
    t.second_source_error_cmd_epoch = 0;
    t.second_source_error_cmd_prepare = 0;
    t.second_source_error_cmd_tag = 0;
    t.second_source_error_rsp_ready = 0;
#endif
    // Reset both endpoint scopes together. Nothing drives a job, report
    // acceptance, or lower media transaction during these reset clocks.
    t.reset=1;t.phy_platform_ready=0;
    drive_command(t,{});
    drive_responses(t,{});
    drive_phy(t,media);
    for(int i=0;i<4;++i) {t.clk=0;t.eval();t.clk=1;t.eval();}
    t.reset=0;t.phy_platform_ready=1;
    bool drive_held_boot_data=false;
    bool retained_command=false;
    bool failed_write_close_owed=false;
    bool auth_taken=false;
#ifdef AIGPU_DXA_PAID_SOURCE_RETIRE
    bool source_opened=false;
#endif
#ifdef AIGPU_DXA_PAID_LEASE_RETIRE
    bool acquired_lease=false;
#endif
    while(client->outcome()==Outcome::running && out.cycles<budget) {
        t.clk=0;
        auto offer=client->present();
        const auto owed=client->response_ready();
        Ready ready{};
        if(owed) {
            const auto k=std::size_t(*owed);
            ready[k]=out.held_report_samples[k]>=hold_cycles;
        }
        drive_responses(t,ready);
        t.host_result_ready=client->result_ready() && out.held_result_samples>=hold_cycles;
        drive_phy(t,media);
        if(offer && std::holds_alternative<BootData>(offer->command) && !drive_held_boot_data) {
            // Fixed P218 stock readiness is independent of boot_data_valid.
            // Do not expose a younger beat while an older beat can still fail.
            drive_command(t,{});
            t.eval();
            if(!t.boot_data_ready || t.boot_rsp_valid || t.protocol_fault ||
               t.boot_next_addr!=std::get<BootData>(offer->command).address)
                offer.reset();
        }
        drive_command(t,offer);
        t.eval();

        const bool taken=offer && command_taken(t);
        const bool inactive_selector_changed=auth_taken && !t.auth_valid &&
            bool(t.auth_secondary_slot)!=(slot==DestinationSlot::secondary);
        const auto next=taken && std::holds_alternative<BootData>(offer->command)
            ? std::optional<std::uint32_t>(t.boot_next_addr) : std::nullopt;
        const auto phy=sample_phy(t,out);
        const auto visible=visible_responses(t);
        const bool payload_take=t.host_result_valid && t.host_result_ready;
        std::optional<ResultPacket> payload;
        if(t.host_result_valid) {
            payload=ResultPacket{t.host_result_epoch,t.host_result_dst,t.host_result_desc_id,
                t.host_result_export_tag,t.host_result_verify_tag,from_wire<Beat>(t.host_result_payload)};
        }
        const auto payload_fields=[](const ResultPacket& packet) {
            return std::tie(packet.epoch,packet.dst,packet.descriptor,packet.export_tag,packet.verify_tag,packet.bytes);
        };
        const bool broken_payload=held_payload &&
            (!payload || payload_fields(*payload)!=payload_fields(*held_payload));
        std::array<std::optional<Receipt>,7> sampled{};
        bool wrong_head=false;
        for(std::size_t k=0;k<visible.size();++k) {
            if(visible[k]) {
                sampled[k]=read_response(t,static_cast<ReportKind>(k));
                if(!owed || k!=std::size_t(*owed) ||
                   (held_receipts[k] && !same_receipt(*held_receipts[k],*sampled[k])))
                    wrong_head=true;
            } else if(held_receipts[k]) {
                wrong_head=true;
            }
        }
        const bool premature=(owed==ReportKind::prepare && t.allocation_live) ||
            (owed==ReportKind::boot && t.source_open) ||
            (owed==ReportKind::import_frame && t.published) ||
            (owed==ReportKind::authorize && t.dest_grant_live) ||
            ((owed==ReportKind::verify || owed==ReportKind::export_result) &&
             (!t.dest_grant_live || t.write_close_complete));
        Observations observed{bool(t.allocation_live),bool(t.source_open),bool(t.published),
            bool(t.dest_grant_live),bool(t.write_close_complete),
            bool(t.protocol_fault || t.host_result_protocol_fault),t.published_epoch};
        const bool premature_payload=payload && (!observed.write_close_complete ||
            observed.dest_grant_live || result_policy!=ResultPolicy::require_paid_payload);
#ifdef AIGPU_DXA_PAID_LEASE_RETIRE
        // Use actual live and VALID before the old payload's sampling edge.
        // For a rejected import the old actor exits without a close wait.
        acquired_lease|=bool(t.allocation_live);
        out.early_lease_departure|=bool(t.lease_retire_rsp_valid) ||
            (acquired_lease && !t.allocation_live) || (payload && !t.allocation_live);
        if(payload && t.allocation_live) ++out.live_lease_payload_samples;
#ifdef AIGPU_DXA_PAID_SOURCE_RETIRE
        source_opened|=bool(t.source_open);
        out.early_source_departure|=bool(t.source_retire_rsp_valid) || (source_opened && !t.source_open);
        observed.protocol_fault|=out.early_source_departure;
#endif
        observed.protocol_fault|=out.early_lease_departure;
#endif

        // None of the host or media accounting above may outlive an edge
        // which did not clock. Commit every independent sampled transfer.
        t.clk=1;t.eval();
        ++out.cycles;
        if(inactive_selector_changed) ++out.inactive_selector_changed_samples;
        const bool phy_good=commit_phy(phy,media,out);
        const bool advanced=media.advance();
        observed.protocol_fault|=wrong_head || premature || premature_payload ||
            broken_payload || !phy_good || !advanced;
        retained_command=offer.has_value() && !taken;
        drive_held_boot_data=retained_command && std::holds_alternative<BootData>(offer->command);
        if(taken) {
            ++out.accepted_commands;
            auth_taken|=std::holds_alternative<Authorize>(offer->command);
            if(std::holds_alternative<Verify>(offer->command)) ++out.accepted_verifier_commands;
            if(!client->accept(*offer,next)) out.adapter_fault=true;
        }
        // Use witnesses before processing any newly paid report. A live bit
        // on the old edge cannot qualify a phase just opened by that report.
        client->observe(observed,offer.has_value() && !taken);
        for(std::size_t k=0;k<sampled.size();++k) {
            if(!sampled[k]) continue;
            if(!ready[k]) {
                if(!held_receipts[k]) held_receipts[k]=sampled[k];
                ++out.held_report_samples[k];
                continue;
            }
            held_receipts[k].reset();
            ++out.sampled_report_payments;
            client->receive(*sampled[k]);
            failed_write_close_owed|=client->failed_write_close_owed();
            // Keep raw transfer count distinct from validated receipt content.
            if(client->last_report() && same_receipt(*client->last_report(),*sampled[k]))
                out.paid_reports[k]=client->last_report();
        }
        if(payload_take) {
            ++out.paid_result_packets;
            out.first_host_paid_cycle=out.cycles;
            held_payload.reset();
            if(client->receive_result(*payload)) out.delivered_result=payload;
        } else if(payload) {
            if(!held_payload) held_payload=payload;
            ++out.held_result_samples;
        }
        if(out.adapter_fault) break;
    }
#ifdef AIGPU_DXA_PAID_LEASE_RETIRE
    // Sample the original terminal boundary independently of whether the
    // old transaction succeeded, before driving any new terminal payment.
    t.clk=0;
    t.lease_retire_rsp_ready=0;
    t.eval();
    out.lease_live_at_result_boundary=bool(t.allocation_live);
#ifdef AIGPU_DXA_PAID_SOURCE_RETIRE
    out.early_source_departure|=bool(t.source_retire_rsp_valid) || (source_opened && !t.source_open);
    out.adapter_fault|=out.early_source_departure;
#endif
    out.early_lease_departure|=bool(t.lease_retire_rsp_valid) ||
        (acquired_lease && !out.lease_live_at_result_boundary);
    out.adapter_fault|=out.early_lease_departure;
    if(client->outcome()==Outcome::complete && out.delivered_result && !out.adapter_fault) {
        std::optional<LeaseRetireReceipt> held_retire;
        const auto fields=[](const LeaseRetireReceipt& receipt) {
            return std::tie(receipt.prepare_id,receipt.epoch,receipt.descriptor,receipt.status,receipt.stock_seen);
        };
        const LeaseRetireReceipt want{id.prepare_id,id.epoch,id.descriptor,0,3};
        while(out.cycles<budget && !out.paid_lease_retire && !out.adapter_fault) {
            t.clk=0;
            drive_command(t,{});
            drive_responses(t,{});
            t.host_result_ready=0;
            t.lease_retire_rsp_ready=out.held_lease_retire_samples>=hold_cycles;
            drive_phy(t,media);
            t.eval();
            const auto phy=sample_phy(t,out);
            std::optional<LeaseRetireReceipt> offered;
            if(t.lease_retire_rsp_valid) {
                offered=LeaseRetireReceipt{t.lease_retire_rsp_id,t.lease_retire_rsp_epoch,
                    t.lease_retire_rsp_desc,t.lease_retire_rsp_status,t.lease_retire_rsp_stock_seen};
            }
            const bool taken=offered && t.lease_retire_rsp_ready;
#ifdef AIGPU_DXA_PAID_SOURCE_RETIRE
            out.early_source_departure|=bool(t.source_retire_rsp_valid) || !t.source_open;
            if(taken && t.source_open) out.source_live_at_lease_boundary=true;
            out.adapter_fault|=out.early_source_departure;
#endif
            const bool incorrect=t.protocol_fault || t.host_result_valid || t.dest_grant_live ||
                !t.write_close_complete || (offered && (t.allocation_live || fields(*offered)!=fields(want))) ||
                (held_retire && (!offered || fields(*offered)!=fields(*held_retire)));
            t.clk=1;t.eval();++out.cycles;
            const bool phy_good=commit_phy(phy,media,out);
            const bool advanced=media.advance();
            out.adapter_fault|=incorrect || !phy_good || !advanced;
            if(taken && !out.adapter_fault)
                out.paid_lease_retire=offered;
            else if(offered) {
                held_retire=offered;
                ++out.held_lease_retire_samples;
            }
        }
        out.lease_close_timed_out=!out.paid_lease_retire && out.cycles>=budget && !out.adapter_fault;
        t.clk=0;t.lease_retire_rsp_ready=0;t.eval();
        out.adapter_fault|=!out.paid_lease_retire || t.lease_retire_rsp_valid ||
            t.allocation_live || t.protocol_fault;
    }
#endif
#ifdef AIGPU_DXA_PAID_SOURCE_RETIRE
    if(out.paid_lease_retire && !out.adapter_fault) {
        const auto& boot_receipt=out.paid_reports[1];
        const auto* boot=boot_receipt ? std::get_if<BootReport>(&*boot_receipt) : nullptr;
        if(!boot || boot->status!=0 || !out.source_live_at_lease_boundary)
            out.adapter_fault=true;
        std::optional<SourceRetireReceipt> held;
        while(!out.adapter_fault && !out.paid_source_retire && out.cycles<budget) {
            t.clk=0;
            t.source_retire_rsp_ready=out.held_source_retire_samples>=hold_cycles;
#ifdef AIGPU_DXA_PAID_BOOT_REARM
            // Present the exact old identity while the source close is
            // still unaccepted. The same offer is eligible only later.
            t.rearm_request_valid=1;t.rearm_retired_id=boot->id;
#endif
            drive_phy(t,media);t.eval();
            const auto phy=sample_phy(t,out);
            std::optional<SourceRetireReceipt> rsp;
            if(t.source_retire_rsp_valid)
                rsp=SourceRetireReceipt{t.source_retire_rsp_boot_id,t.source_retire_rsp_epoch};
            const bool paid=rsp && t.source_retire_rsp_ready;
            bool early_ready=false;
#ifdef AIGPU_DXA_PAID_BOOT_REARM
            early_ready=t.rearm_request_ready || t.second_boot_lifetime;
            if(rsp && !early_ready)
                ++out.blocked_early_rearm_samples;
#endif
            const bool invalid=early_ready || t.protocol_fault || t.allocation_live || t.host_result_valid ||
                t.lease_retire_rsp_valid || (rsp && (t.source_open || rsp->boot_id!=boot->id || rsp->epoch!=id.epoch)) ||
                (held && (!rsp || rsp->boot_id!=held->boot_id || rsp->epoch!=held->epoch));
            t.clk=1;t.eval();++out.cycles;
            const bool phy_good=commit_phy(phy,media,out);
            const bool advanced=media.advance();
            out.adapter_fault|=invalid || !phy_good || !advanced;
            if(paid && !out.adapter_fault) out.paid_source_retire=rsp;
            else if(rsp) { held=rsp; ++out.held_source_retire_samples; }
        }
        out.source_retire_timed_out=!out.paid_source_retire && out.cycles>=budget && !out.adapter_fault;
        t.clk=0;t.source_retire_rsp_ready=0;t.eval();
        out.adapter_fault|=!out.paid_source_retire || t.source_retire_rsp_valid || t.source_open || t.protocol_fault;
    }
#endif
#ifdef AIGPU_DXA_PAID_BOOT_REARM
    if(out.paid_source_retire && !out.adapter_fault)
        run_rearm(t,media,out,hold_cycles,budget,second ? &*second : nullptr);
#endif
#ifdef AIGPU_DXA_SECOND_STOCK_LEASE
    if(out.paid_rearmed_boot && out.paid_lease_retire && !out.adapter_fault)
        run_second_stock_lease(t,media,out,hold_cycles,budget,second && second->retire_tmem);
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
    if(second && second->source_windows && out.paid_rearmed_boot && out.paid_second_stock_lease && !out.adapter_fault)
        run_second_source_install(t,media,out,*second,id.import_tag,hold_cycles,budget);
#endif
#ifdef AIGPU_DXA_SECOND_IMPORT
    if(second && out.paid_second_stock_lease && !out.adapter_fault)
        run_second_import(t,media,out,*second,id.import_tag,hold_cycles,budget);
#endif
#ifdef AIGPU_DXA_SECOND_READBACK
    if(second && second->readback && out.paid_second_import && out.paid_second_import->status==0 && !out.adapter_fault)
        run_second_readback(t,media,out,hold_cycles,budget);
#endif
#ifdef AIGPU_DXA_SECOND_COMPUTE
    if(second && second->compute && !second->writeback && out.paid_second_readback
       && out.paid_second_readback->status==0 && !out.adapter_fault)
        run_second_compute(t,media,out,hold_cycles,budget,second->abort_compute);
#endif
#ifdef AIGPU_DXA_SECOND_WRITEBACK
    if(second && second->writeback && out.paid_second_readback && out.paid_second_readback->status==0 && !out.adapter_fault)
        run_second_writeback(t,media,out,hold_cycles,budget,second->abort_compute);
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_READBACK
    if(second && second->result_readback && out.paid_second_writeback && out.paid_second_writeback->status==0
       && !out.adapter_fault)
        run_second_result_readback(t,media,out,hold_cycles,budget);
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_AUTH
    if(second && second->authorize_result && out.paid_second_result_readback
       && out.paid_second_result_readback->status==0 && !out.adapter_fault)
        run_second_result_auth(t,media,out,hold_cycles,budget);
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_WRITE
    if(second && second->write_result && out.paid_second_result_auth
       && out.paid_second_result_auth->status==0 && !out.adapter_fault)
        run_second_result_write(t,media,out,scenario,hold_cycles,budget);
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_VERIFY
    if(second && second->verify_result && out.paid_second_guarded_write
       && out.paid_second_guarded_write->status==0 && out.paid_second_guarded_write->write_paid
       && out.paid_second_guarded_write->write_status==0 && !out.second_write_fault_retired && !out.adapter_fault) {
        if(second_verify_alias) run_second_verify_alias(t,media,out,budget);
        else run_second_result_verify(t,media,out,second_read_error,hold_cycles,budget);
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
        if (!out.adapter_fault && second->read_failure && second_read_error) {
            run_second_read_failure(t, media, out, second->deny_read_failure, hold_cycles, budget);
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
            if (second->source_error_revoke && !out.adapter_fault && out.second_read_failure.paid
                && !out.second_read_failure.owner_fault_cycle) {
                run_second_source_error(t, media, out, second->source_error_control, hold_cycles, budget);
            }
#endif
        } else if (!out.adapter_fault) {
            out.adapter_fault |= t.second_read_failure_rsp_valid || t.second_read_failure_quarantined
                || t.second_read_failure_protocol_fault || t.second_read_failure_verify_owed;
        }
#endif
    }
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_WRITE_CLOSE
    if(second && second->close_result_write && out.paid_second_guarded_verify && !out.adapter_fault
       && !out.second_verify_fault_retired && out.paid_second_guarded_verify->status==0
       && out.paid_second_guarded_verify->install_paid && out.paid_second_guarded_verify->read_paid
       && out.paid_second_guarded_verify->revoke_paid && out.paid_second_guarded_verify->read_status==0
       && !out.paid_second_guarded_verify->corrected && out.paid_second_guarded_verify->verified_bytes==beat_bytes)
        run_second_result_write_close(t,media,out,close_probe,hold_cycles,budget);
#endif
#ifdef AIGPU_DXA_SECOND_HOST_RESULT
    if(second && second->deliver_result && out.paid_second_write_close && out.paid_second_guarded_verify
       && out.paid_second_result_readback && !out.adapter_fault && !out.second_write_close_fault_retired
       && out.paid_second_write_close->status==0 && out.paid_second_write_close->cfg_paid
       && out.paid_second_write_close->cfg_status==1)
        run_second_host(t,media,out,scenario,hold_cycles,budget);
#endif
#ifdef AIGPU_DXA_SECOND_TMEM_LEASE_RETIRE
    if(second && second->retire_tmem && out.paid_second_host && out.paid_lease_retire && out.paid_second_result_readback
       && !out.second_host_fault_retired && !out.adapter_fault)
        run_second_tmem_retire(t,media,out,scenario,hold_cycles,budget);
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
    if(second && second->source_windows && out.paid_second_tmem_retire &&
       !out.second_tmem_retire_fault_retired && !out.second_tmem_retire_alias_denied && !out.adapter_fault)
        run_second_source_close(t,media,out,hold_cycles,budget);
    if(out.second_source.enabled) {
        bool error_transfer = false;
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
        error_transfer = out.second_source_error.cmd_cycle != 0;
        if (error_transfer) {
            out.adapter_fault |= !second || !second->source_error_revoke || !out.second_read_failure.paid
                || scenario != MediaScenario::fail_second_destination_read || !t.second_source_error_active
                || (out.second_source.cfg_pending && !out.second_source_error.timed_out);
        } else {
            out.adapter_fault |= t.second_source_error_active || t.second_source_error_rsp_valid
                || t.second_source_error_protocol_fault || t.second_source_error_cfg_owed;
        }
#endif
        out.adapter_fault |= out.second_source.invalid || out.second_source.guard_pending
            || (out.second_source.cfg_pending && !error_transfer);
        if(scenario==MediaScenario::fail_second_destination_read)
            out.adapter_fault|=!out.paid_second_guarded_verify || out.paid_second_guarded_verify->status==0 ||
                out.second_source.close_cmd || (out.second_source.raw_revoked && !error_transfer) || out.second_source.closed ||
                out.paid_second_tmem_retire.has_value() || t.second_tmem_retire_reuse_witness;
    }
#endif
    out.media=media.stats();
    out.media_idle=media.idle();
    out.write_closed=bool(t.write_close_complete) && !t.dest_grant_live;
    // Lower INSTALLED is real before the higher policy grant is allowed
    // to appear. A paid AUTH protocol report may preserve that lower debt
    // even when dest_grant_live was already masked by the independent fault.
    const auto& auth_receipt=out.paid_reports[4];
    const auto* auth=auth_receipt ? std::get_if<AuthorizeReport>(&*auth_receipt) : nullptr;
    const bool installed_write=auth && auth->config_paid && auth->config_status==0;
    out.undrained=client->response_ready().has_value() || client->result_ready() || held_payload ||
        retained_command || out.adapter_fault || !out.media_idle ||
        ((failed_write_close_owed || installed_write) && !out.write_closed);
    out.timed_out=(client->outcome()==Outcome::running && out.cycles>=budget) || out.lease_close_timed_out || out.source_retire_timed_out || out.boot_rearm_timed_out || out.second_stock_lease_timed_out || out.second_import_timed_out || out.second_readback_timed_out || out.second_compute_timed_out || out.second_writeback_timed_out || out.second_result_readback_timed_out || out.second_result_auth_timed_out || out.second_guarded_write_timed_out
        || out.second_guarded_verify_timed_out || out.second_write_close_timed_out || out.second_host_timed_out || out.second_tmem_retire_timed_out;
    out.outcome=client->outcome()==Outcome::running ? Outcome::protocol_fault : client->outcome();
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
    out.timed_out |= out.second_read_failure.timed_out;
    out.undrained |= out.second_read_failure.timed_out || t.second_read_failure_rsp_valid
        || t.second_read_failure_verify_owed;
    if (out.second_read_failure.owner_fault_cycle) {
        out.outcome = Outcome::protocol_fault;
    }
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
    out.timed_out |= out.second_source_error.timed_out;
    out.undrained |= out.second_source_error.timed_out || t.second_source_error_rsp_valid
        || t.second_source_error_cfg_owed;
    if (out.second_source_error.protocol_fault) {
        out.outcome = Outcome::protocol_fault;
    }
#endif
    if(out.adapter_fault || (out.outcome==Outcome::complete &&
       (!out.write_closed || out.undrained ||
        (result_policy==ResultPolicy::require_paid_payload && !out.delivered_result))))
        out.outcome=Outcome::protocol_fault;
#ifdef AIGPU_DXA_SECOND_IMPORT
    if(out.outcome==Outcome::complete && out.paid_second_import && out.paid_second_import->status==1)
        out.outcome=Outcome::device_failure;
#endif
#ifdef AIGPU_DXA_SECOND_READBACK
    if(out.outcome==Outcome::complete && out.paid_second_readback && out.paid_second_readback->status==1)
        out.outcome=Outcome::device_failure;
#endif
#ifdef AIGPU_DXA_SECOND_COMPUTE
    if(out.outcome==Outcome::complete && out.paid_second_compute && out.paid_second_compute->canceled)
        out.outcome=out.second_compute_fault_canceled ? Outcome::protocol_fault : Outcome::device_failure;
#endif
#ifdef AIGPU_DXA_SECOND_WRITEBACK
    if(out.outcome==Outcome::complete && out.paid_second_writeback &&
       second_writeback_terminal(*out.paid_second_writeback)==SecondWritebackTerminal::device_failure)
        out.outcome=Outcome::device_failure;
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_READBACK
    if(out.outcome==Outcome::complete && out.paid_second_result_readback && out.paid_second_result_readback->status!=0)
        out.outcome=out.second_result_readback_fault_retired ? Outcome::protocol_fault : Outcome::device_failure;
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_WRITE
    if(out.outcome==Outcome::complete && out.second_write_fault_retired)
        out.outcome=Outcome::protocol_fault;
    else if(out.outcome==Outcome::complete && out.paid_second_guarded_write && out.paid_second_guarded_write->status==1)
        out.outcome=Outcome::device_failure;
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_VERIFY
    if(out.outcome==Outcome::complete && (out.second_verify_fault_retired || out.second_verify_alias_denied))
        out.outcome=Outcome::protocol_fault;
    else if(out.outcome==Outcome::complete && out.paid_second_guarded_verify && out.paid_second_guarded_verify->status!=0)
        out.outcome=Outcome::device_failure;
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_WRITE_CLOSE
    if(out.outcome==Outcome::complete && out.second_write_close_fault_retired)
        out.outcome=Outcome::protocol_fault;
#endif
#ifdef AIGPU_DXA_SECOND_HOST_RESULT
    if(out.outcome==Outcome::complete && second && second->deliver_result &&
       (!out.paid_second_host || out.second_host_alias_denied || out.second_host_fault_retired))
        out.outcome=Outcome::protocol_fault;
#endif
#ifdef AIGPU_DXA_SECOND_TMEM_LEASE_RETIRE
    if(out.outcome==Outcome::complete && second && second->retire_tmem &&
       (!out.paid_second_tmem_retire || out.second_tmem_retire_alias_denied || out.second_tmem_retire_fault_retired))
        out.outcome=Outcome::protocol_fault;
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
    out.timed_out|=out.second_source.timeout;
    if(out.outcome==Outcome::complete && out.second_source.enabled && (!out.second_source.closed ||
        !out.second_source.ack || out.second_source.raw_revoked!=3 || out.second_source.fault))
        out.outcome=Outcome::protocol_fault;
#endif
    t.final();
    return out;
}
} // namespace vortex::dxa::cold_kpair::sim
