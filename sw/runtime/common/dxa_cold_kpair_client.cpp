// SPDX-License-Identifier: Apache-2.0
#include "experimental/dxa_cold_kpair_client.h"

#include <tuple>
#include <type_traits>
#include <utility>

namespace vortex::dxa::cold_kpair {
namespace {
template<class T> auto fields(const T& command) {
    if constexpr (std::is_same_v<T,Prepare> || std::is_same_v<T,BootStart>)
        return std::tie(command.id);
    else if constexpr (std::is_same_v<T,BootData>)
        return std::tie(command.id,command.address,command.bytes);
    else if constexpr (std::is_same_v<T,Import>)
        return std::tie(command.epoch,command.address,command.bytes,command.tag,command.decoded_crc32,
                        command.codec,command.crc_present);
    else if constexpr (std::is_same_v<T,Compute>)
        return std::tie(command.epoch,command.descriptor);
    else if constexpr (std::is_same_v<T,Authorize>)
        return std::tie(command.epoch,command.slot);
    else if constexpr (std::is_same_v<T,Export>)
        return std::tie(command.epoch,command.descriptor,command.tag);
    else
        return std::tie(command.epoch,command.descriptor,command.export_tag,command.tag);
}

bool matches(const Offer& a,const Offer& b) {
    if(a.generation!=b.generation || a.command.index()!=b.command.index()) return false;
    return std::visit([&](const auto& cmd) {
        using T=std::decay_t<decltype(cmd)>;
        return fields(cmd)==fields(std::get<T>(b.command));
    },a.command);
}
} // namespace


Client::Client(Client&& old) noexcept
    : id_(old.id_), bytes_(old.bytes_), payload_(std::move(old.payload_)),
      phase_(old.phase_), outcome_(old.outcome_), generation_(old.generation_),
      next_beat_(old.next_beat_), last_report_(std::move(old.last_report_)), stop_pending_(old.stop_pending_),
      write_error_policy_(old.write_error_policy_),result_policy_(old.result_policy_),slot_(old.slot_),frame_check_(old.frame_check_) {
    // Moving a live actor never leaves a second valid command producer.
    old.phase_=Phase::terminal;
    old.outcome_=Outcome::protocol_fault;
}

std::optional<Client> Client::create(Identity id,const std::uint8_t* frame,std::size_t bytes,
                                     WriteErrorPolicy policy,ResultPolicy result,DestinationSlot slot,FrameCheck check) {
    if(!frame || bytes==0 || bytes>max_frame_bytes || id.epoch==0 ||
       id.prepare_id==0 || id.prepare_id==id.epoch ||
       (slot!=DestinationSlot::primary && slot!=DestinationSlot::secondary))
        return {};
    const bool raw=check.codec==FrameCodec::lz4 || check.codec==FrameCodec::snappy;
    if((!raw && check.codec!=FrameCodec::gzip) || raw!=check.decoded_crc32.has_value())
        return {};
    Client candidate(id,bytes,policy,result,slot,check);
    constexpr auto offset=frame_begin-source_begin;
    for(std::size_t i=0;i<bytes;++i)
        candidate.payload_[(i+offset)/beat_bytes][(i+offset)%beat_bytes]=frame[i];
    return std::optional<Client>(std::move(candidate));
}

void Client::advance(Phase phase) {
    phase_=phase;
    ++generation_;
}

bool Client::fail(Outcome outcome) {
    if(outcome_==Outcome::running) {
        outcome_=outcome;
        advance(Phase::terminal);
    }
    return false;
}

std::optional<Offer> Client::present() const {
    switch(phase_) {
        case Phase::prepare_offer:return Offer{generation_,Prepare{id_.prepare_id}};
        case Phase::boot_offer:return Offer{generation_,BootStart{id_.epoch}};
        case Phase::boot_data:
            return Offer{generation_,BootData{id_.epoch,
                source_begin+static_cast<std::uint32_t>(beat_bytes*next_beat_),payload_[next_beat_]}};
        case Phase::import_offer:return Offer{generation_,
            Import{id_.epoch,frame_begin,static_cast<std::uint32_t>(bytes_),id_.import_tag,frame_check_.decoded_crc32.value_or(0),
                   frame_check_.codec,frame_check_.decoded_crc32.has_value()}};
        case Phase::compute_offer:return Offer{generation_,Compute{id_.epoch,id_.descriptor}};
        case Phase::authorize_offer:return Offer{generation_,Authorize{id_.epoch,slot_}};
        case Phase::export_offer:return Offer{generation_,Export{id_.epoch,id_.descriptor,id_.export_tag}};
        case Phase::verify_offer:return Offer{generation_,
            Verify{id_.epoch,id_.descriptor,id_.export_tag,id_.verify_tag}};
        default:return {};
    }
}

bool Client::accept(const Offer& taken,std::optional<std::uint32_t> boot_next_address) {
    const auto expected=present();
    if(outcome_!=Outcome::running || !expected || !matches(taken,*expected) ||
       (phase_!=Phase::boot_data && boot_next_address.has_value()))
        return fail(Outcome::protocol_fault);
    switch(phase_) {
        case Phase::prepare_offer:advance(Phase::prepare_response); break;
        case Phase::boot_offer:advance(stop_pending_?Phase::boot_response:Phase::boot_data); break;
        case Phase::boot_data:
            if(!boot_next_address || *boot_next_address!=source_begin+beat_bytes*next_beat_)
                return fail(Outcome::protocol_fault);
            ++next_beat_;
            advance((stop_pending_ || next_beat_==source_beats) ? Phase::boot_response : Phase::boot_data);
            break;
        case Phase::import_offer:advance(Phase::import_response); break;
        case Phase::compute_offer:advance(Phase::compute_response); break;
        case Phase::authorize_offer:advance(Phase::authorize_response); break;
        case Phase::export_offer:advance(Phase::export_response); break;
        case Phase::verify_offer:advance(Phase::verify_response); break;
        default:return fail(Outcome::protocol_fault);
    }
    return true;
}

std::optional<ReportKind> Client::response_ready() const {
    switch(phase_) {
        case Phase::prepare_response:return ReportKind::prepare;
        // A legitimate failed boot receipt can precede the next data take.
        case Phase::boot_data:
        case Phase::boot_response:return ReportKind::boot;
        case Phase::import_response:return ReportKind::import_frame;
        case Phase::compute_response:return ReportKind::compute;
        case Phase::authorize_response:return ReportKind::authorize;
        case Phase::export_response:return ReportKind::export_result;
        case Phase::verify_response:return ReportKind::verify;
        default:return {};
    }
}

bool Client::receive(const Receipt& receipt) {
    const auto owed=response_ready();
    if(!owed || receipt.index()!=static_cast<std::size_t>(*owed))
        return fail(Outcome::protocol_fault);
    // A legitimate paid device error has an original identity and report.
    // Impossible metadata is a local protocol failure, not a device success.
    const auto malformed=[this]{return fail(Outcome::protocol_fault);};
    const auto commit=[this,&receipt] {
        last_report_=receipt;
        return !stop_pending_ || fail(Outcome::protocol_fault);
    };
    const auto error=[this,&commit]{return commit() && fail(Outcome::device_failure);};
    switch(*owed) {
        case ReportKind::prepare: {
            const auto& r=std::get<PrepareReport>(receipt);
            if(r.id!=id_.prepare_id || r.status>3) return malformed();
            if(r.status==3) return commit() && malformed();
            if(r.status) return error();
            if(r.stock_seen!=3 || r.alloc_status || r.query_status) return malformed();
            if(!commit()) return false;
            advance(Phase::allocation_witness);
            break;
        }
        case ReportKind::boot: {
            const auto& r=std::get<BootReport>(receipt);
            if(r.id!=id_.epoch || r.status>7 || r.committed>next_beat_ ||
               r.verified>r.committed || (r.fault_address_valid &&
               (r.fault_address<source_begin || r.fault_address>=source_end || r.fault_address%beat_bytes)))
                return malformed();
            if(r.status==6) return commit() && malformed();
            if(r.status) return error();
            if(next_beat_!=source_beats || r.committed!=source_beats ||
               r.verified!=source_beats || r.fault_address_valid)
                return malformed();
            if(!commit()) return false;
            advance(Phase::source_witness);
            break;
        }
        case ReportKind::import_frame: {
            const auto& r=std::get<ImportReport>(receipt);
            if(r.epoch!=id_.epoch || r.tag!=id_.import_tag || r.record_codec!=frame_check_.codec) return malformed();
            const bool raw=frame_check_.codec!=FrameCodec::gzip;
            if((!r.raw_codec_paid && (r.raw_codec_status || r.raw_decoder_paid)) ||
               (!r.raw_decoder_paid && r.raw_decoder_status) ||
               (!raw && (r.raw_codec_paid || r.raw_decoder_paid)) || (raw && r.gzip_status))
                return malformed();
            if(r.status) return error();
            if(!r.de_paid || r.de_status || r.gzip_status || r.tmem_paid!=3 || r.row_qualified!=3 ||
               (raw && (!r.raw_codec_paid || !r.raw_decoder_paid || r.raw_codec_status || r.raw_decoder_status)))
                return malformed();
            if(!commit()) return false;
            advance(Phase::import_witness);
            break;
        }
        case ReportKind::compute: {
            const auto& r=std::get<ComputeReport>(receipt);
            if(r.epoch!=id_.epoch || r.descriptor!=id_.descriptor) return malformed();
            if(r.status) return error();
            if(!r.tile_paid || !r.array_paid || !r.store_paid || r.store_status || r.write_mask!=0xff)
                return malformed();
            if(!commit()) return false;
            advance(Phase::authorize_offer);
            break;
        }
        case ReportKind::authorize: {
            const auto& r=std::get<AuthorizeReport>(receipt);
            if(r.epoch!=id_.epoch || r.tag!=0x9d) return malformed();
            if(r.status) return error();
            if(!r.config_paid || r.config_status) return malformed();
            if(!commit()) return false;
            advance(Phase::grant_witness);
            break;
        }
        case ReportKind::export_result: {
            const auto& r=std::get<ExportReport>(receipt);
            if(r.epoch!=id_.epoch || r.descriptor!=id_.descriptor ||
               r.tag!=id_.export_tag || r.dst!=result_address(slot_)) return malformed();
            if(r.status==4 && write_error_policy_==WriteErrorPolicy::wait_for_stock_close) {
                // Same priced terminal as the stock optional close binder:
                // actual failing paid WRITE, not no-write or verifier work.
                if(r.bytes || !r.write_paid || r.write_status!=5 || !r.write_error || r.write_corrected)
                    return malformed();
                if(!commit()) return false;
                advance(Phase::failed_write_close);
                return true;
            }
            if(r.status) return error();
            if(r.bytes!=64 || !r.write_paid || r.write_status ||
               r.write_error || r.write_corrected)
                return malformed();
            if(!commit()) return false;
            advance(Phase::verify_offer);
            break;
        }
        case ReportKind::verify: {
            const auto& r=std::get<VerifyReport>(receipt);
            if(r.epoch!=id_.epoch || r.descriptor!=id_.descriptor ||
               r.export_tag!=id_.export_tag || r.tag!=id_.verify_tag || r.dst!=result_address(slot_))
                return malformed();
            if(r.status) return error();
            if(r.bytes!=64 || !r.config_paid || r.config_status || !r.read_paid ||
               r.read_status || r.read_error || r.read_corrected)
                return malformed();
            if(!commit()) return false;
            advance(Phase::close_witness);
            break;
        }
    }
    return true;
}

bool Client::receive_result(const ResultPacket& packet) {
    if(!result_ready() || packet.epoch!=id_.epoch || packet.descriptor!=id_.descriptor ||
       packet.dst!=result_address(slot_) || packet.export_tag!=id_.export_tag || packet.verify_tag!=id_.verify_tag ||
       stop_pending_)
        return fail(Outcome::protocol_fault);
    outcome_=Outcome::complete;
    advance(Phase::terminal);
    return true;
}

void Client::observe(const Observations& o,bool retained_offer) {
    if(outcome_!=Outcome::running) return;
    if(o.protocol_fault || stop_pending_) {
        // The adapter calls this after presenting and sampling the old
        // offer. Preserve that held offer or its owned receipt, but do
        // not use a later report to authorize another command.
        if(response_ready() || result_ready() || (retained_offer && present())) {
            stop_pending_=true;
            if(phase_==Phase::boot_data && !retained_offer)
                advance(Phase::boot_response);
        } else {
            fail(Outcome::protocol_fault);
        }
        return;
    }
    switch(phase_) {
        case Phase::allocation_witness:
            if(o.allocation_live) advance(Phase::boot_offer);
            break;
        case Phase::source_witness:
            if(o.source_open && o.allocation_live) advance(Phase::import_offer);
            break;
        case Phase::import_witness:
            if(o.published && o.published_epoch==id_.epoch) advance(Phase::compute_offer);
            else if(o.published) fail(Outcome::protocol_fault);
            break;
        case Phase::grant_witness:
            if(o.dest_grant_live) advance(Phase::export_offer);
            break;
        case Phase::close_witness:
        case Phase::failed_write_close:
            if(o.write_close_complete && !o.dest_grant_live) {
                if(phase_==Phase::close_witness && result_policy_==ResultPolicy::require_paid_payload) {
                    advance(Phase::result_response);
                } else {
                    outcome_=phase_==Phase::close_witness ? Outcome::complete : Outcome::device_failure;
                    advance(Phase::terminal);
                }
            }
            break;
        default:break;
    }
}

} // namespace vortex::dxa::cold_kpair
