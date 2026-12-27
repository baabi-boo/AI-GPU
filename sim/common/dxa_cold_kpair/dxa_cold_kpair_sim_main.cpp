// SPDX-License-Identifier: Apache-2.0
#include "dxa_cold_kpair_second_host_frame.h"

#include <array>
#include <charconv>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>

namespace {
using namespace vortex::dxa::cold_kpair;
const char* label(Outcome outcome) {
    switch(outcome) {
        case Outcome::running:return "running";
        case Outcome::complete:return "complete";
        case Outcome::device_failure:return "device_failure";
        case Outcome::protocol_fault:return "protocol_fault";
    }
    return "unknown";
}

#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
void emit_second_source(std::FILE* stream,const sim::SecondSourceAudit& a) {
    std::fprintf(stream,"DXA_COLD_KPAIR_SECOND_SOURCE install_cmd=%u install_paid=%u install_held=%u "
        "epoch=%u prepare_id=%u source_tag=%u consume=%u handoff=%u close_cmd=%u close_paid=%u close_held=%u "
        "ack=%u closed=%u fault=%u timeout=%u raw_installed=%u raw_revoked=%u raw_rollback=%u "
        "close_phy_reads=%llu close_phy_writes=%llu close_phy_paid=%llu quiet_tail_samples=%u\n",
        unsigned(a.install_cmd),unsigned(a.install_paid),a.install_held,unsigned(a.epoch),unsigned(a.prepare),
        unsigned(a.source_tag),unsigned(a.consume),unsigned(a.handoff),unsigned(a.close_cmd),unsigned(a.close_paid),
        a.close_held,unsigned(a.ack),unsigned(a.closed),unsigned(a.fault || a.invalid),unsigned(a.timeout),
        unsigned(a.raw_installed),unsigned(a.raw_revoked),unsigned(a.raw_rollback),
        static_cast<unsigned long long>(a.close_phy_reads),static_cast<unsigned long long>(a.close_phy_writes),
        static_cast<unsigned long long>(a.close_phy_paid),a.quiet_tail_samples);
    std::fprintf(stream,"DXA_COLD_KPAIR_SECOND_SOURCE_CFG count=%zu trace=",a.cfg_count);
    for(std::size_t i=0;i<a.cfg_count;++i) {
        const auto& x=a.cfg[i];
        std::fprintf(stream,"%s%u:%u:%u:%u:%u:%u:%u:%u:%u:%u:%u",i?",":"",unsigned(x.cycle),
            unsigned(x.lane),unsigned(x.kind),unsigned(x.tag),unsigned(x.status),unsigned(x.enable),
            unsigned(x.read),unsigned(x.write),unsigned(x.base),unsigned(x.end),unsigned(x.proof));
    }
    std::fputc('\n',stream);

    std::fprintf(stream,"DXA_COLD_KPAIR_SECOND_SOURCE_GUARD count=%zu trace=",a.guard_count);
    for(std::size_t i=0;i<a.guard_count;++i) {
        const auto& x=a.guard[i];
        std::fprintf(stream,"%s%u:%u:%u:%u:%u",i?",":"",unsigned(x.cycle),unsigned(x.lane),unsigned(x.kind),
            unsigned(x.tag),unsigned(x.beat));
    }
    const auto ledger=[&](const char* name,const auto& bits) {
        for(unsigned lane=0;lane<2;++lane) {
            std::fprintf(stream," %s%u=",name,lane);
            for(std::size_t i=bits[lane].size();i>0;--i)
                std::fprintf(stream,"%08x",unsigned(bits[lane][i-1]));
        }
    };
    ledger("retired",a.retired);ledger("current",a.current);std::fputc('\n',stream);
    std::fprintf(stream,"DXA_COLD_KPAIR_SECOND_SOURCE_FEED bytes=%zu hex=",a.byte_count);
    for(std::size_t i=0;i<a.byte_count;++i) std::fprintf(stream,"%02x",unsigned(a.bytes[i]));
    std::fprintf(stream," last_cycle=%u terminal_cycle=%u terminal_status=%u terminal_tag=%u "
        "terminal_bytes=%u terminal_corrected=%u\n",unsigned(a.last_cycle),unsigned(a.terminal_cycle),
        unsigned(a.terminal_status),unsigned(a.terminal_tag),unsigned(a.terminal_bytes),unsigned(a.terminal_corrected));

    std::fprintf(stream,"DXA_COLD_KPAIR_SECOND_SOURCE_PHY source_reads=%llu source_writes=%llu source_paid=%llu\n",
        static_cast<unsigned long long>(a.source_phy_reads),static_cast<unsigned long long>(a.source_phy_writes),
        static_cast<unsigned long long>(a.source_phy_paid));
}
#endif
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
void emit_second_read_failure(const sim::SecondReadFailureAudit& audit) {
  if (!audit.sampled) {
    return;
  }
  const auto& r = *audit.sampled;
  std::fprintf(stderr, "DXA_COLD_KPAIR_SECOND_READ_FAILURE epoch=%u prepare_id=%u source_tag=%u "
               "desc=%u write_tag=%u read_tag=%u dst=%llu op=%u read_status=%u installed=%u revoked=%u "
               "cfg_owed=%u guard_owed=%u verify_owed=%u data_fenced=%u read_revoked=%u write_grant_live=%u "
               "host_visible=%u tmem_live=%u reuse=%u reset_required=%u ownership_known=%u cleanup_fault=%u "
               "verify_cycle=%u offer_cycle=%u paid_cycle=%u held=%u paid=%u timeout=%u quiet_tail_samples=%u\n",
               unsigned(r.epoch), unsigned(r.prepare_id), unsigned(r.source_tag), unsigned(r.desc),
               unsigned(r.write_tag), unsigned(r.read_tag), static_cast<unsigned long long>(r.destination),
               unsigned(r.op), unsigned(r.read_status), unsigned(r.installed), unsigned(r.revoked),
               unsigned(r.cfg_owed), unsigned(r.guard_owed), unsigned(r.verify_owed), unsigned(r.data_fenced),
               unsigned(r.read_revoked), unsigned(r.write_grant_live), unsigned(r.host_visible),
               unsigned(r.tmem_live), unsigned(r.reuse), unsigned(r.reset_required), unsigned(r.ownership_known),
               unsigned(r.cleanup_fault), unsigned(audit.verify_cycle), unsigned(audit.offer_cycle),
               unsigned(audit.paid_cycle), audit.held, unsigned(audit.paid), unsigned(audit.timed_out),
               audit.quiet_tail_samples);
  if (audit.owner_fault_cycle || r.cleanup_fault) {
    std::fprintf(stderr, "DXA_COLD_KPAIR_SECOND_READ_FAILURE_FAULT replay_cycle=%u replay_tag=%u "
                 "row_fault_cycle=%u owner_fault_cycle=%u late=%u write_grant_live=%u write_revoked=%u "
                 "tmem_live=%u reuse=%u\n",
                 unsigned(audit.replay_cycle), unsigned(audit.replay_tag), unsigned(audit.row_fault_cycle),
                 unsigned(audit.owner_fault_cycle), unsigned(!r.cleanup_fault && audit.owner_fault_cycle),
                 unsigned(audit.grant_live), unsigned(audit.write_revoked),
                 unsigned(audit.lease_live), unsigned(audit.reuse));
  }
}
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
using ErrorControl = sim::SecondSourceErrorControl;

ErrorControl source_error_option(const char* token) {
  constexpr struct { const char* flag; ErrorControl value; } controls[] = {
      {"--second-source-error-deny-cfg0-control", ErrorControl::deny_cfg0},
      {"--second-source-error-deny-cfg1-control", ErrorControl::deny_cfg1},
      {"--second-source-error-deny-report-control", ErrorControl::deny_report},
      {"--second-source-error-final-fault-control", ErrorControl::replay_final_cfg},
      {"--second-source-error-held-fault-control", ErrorControl::replay_held},
  };
  for (const auto& option : controls) {
    if (std::strcmp(token, option.flag) == 0) {
      return option.value;
    }
  }
  return ErrorControl::none;
}

void emit_second_source_error(const sim::RunResult& result) {
  const auto& a = result.second_source_error;
  const auto& s = result.second_source;
  const auto& original = result.second_read_failure.sampled;
  if (!a.cmd_cycle || !original) {
    return;
  }
  // With native debt there is no typed packet. In that case the identity
  // comes from the accepted command, observed disables and prior payment.
  // offer_cycle and paid_cycle independently identify the two handshakes.
  const auto& r = a.sampled;
  std::fprintf(stderr, "DXA_COLD_KPAIR_SECOND_SOURCE_ERROR_REVOKE epoch=%u prepare_id=%u source_tag=%u "
               "install_tag=%u revoke_tag=%u read_status=%u cmd_cycle=%u booked=%u cfg_owed=%u known=%u "
               "revoked=%u cleanup_fault=%u protocol_fault=%u cfg_held0=%u cfg_held1=%u offer_cycle=%u "
               "held=%u paid_cycle=%u paid=%u timeout=%u quiet_tail_samples=%u\n",
               unsigned(r ? r->epoch : s.epoch), unsigned(r ? r->prepare_id : s.prepare),
               unsigned(r ? r->source_tag : s.source_tag), unsigned(r ? r->install_tag : s.install_tags),
               unsigned(r ? r->revoke_tag : a.revoke_tag), unsigned(r ? r->read_status : original->read_status),
               unsigned(a.cmd_cycle), unsigned(a.booked), unsigned(a.cfg_owed), unsigned(a.known),
               unsigned(a.revoked), unsigned(r && r->cleanup_fault), unsigned(a.protocol_fault),
               a.cfg_held[0], a.cfg_held[1], unsigned(a.offer_cycle), a.held, unsigned(a.paid_cycle),
               unsigned(a.paid_cycle != 0), unsigned(a.timed_out), a.quiet_tail_samples);
}
#endif
} // namespace

int main(int argc,char** argv) {
    using namespace vortex::dxa::cold_kpair;
    bool inject=false, inject_second=false, want_payload=false, unknown_option=false;
    bool probe_before_write=false, probe_after_write=false, audit_write_pins=false;
    bool inject_second_read=false, stale_verify_tag=false, audit_verify_pins=false;
    bool probe_write_close=false;
    bool stale_host_tag=false, probe_host_hold=false, audit_host_pins=false, framed_results=false;
    bool stale_tmem_cookie=false, probe_tmem_booked=false;
    bool slot_audit=false;
    [[maybe_unused]] bool second_source_windows=false;
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
    bool read_failure = false, deny_read_failure = false;
    auto read_failure_probe = sim::SecondReadFailureProbe::none;
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
    bool source_error_revoke = false;
    auto source_error_control = ErrorControl::none;
#endif
    auto slot=DestinationSlot::primary;
    FrameCheck frame_check;
    frame_check.codec=sim::configured_frame_codec();
    bool explicitly_selected=false;
#ifdef AIGPU_DXA_SECOND_IMPORT
    const char* second_input=nullptr;
    bool second_retired_tag=false;
    bool readback=false;
    bool compute=false, abort_compute=false, writeback=false, result_readback=false;
    bool authorize_result=false, write_result=false, verify_result=false, close_result_write=false, deliver_result=false, retire_tmem=false;
#endif
    int i=1;
    for(;i<argc-1;++i) {
        const char* token=argv[i];
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
        if (!source_error_revoke && std::strcmp(token, "--second-source-error-revoke") == 0) {
            source_error_revoke = true;
            continue;
        }
        if (source_error_control == ErrorControl::none) {
            source_error_control = source_error_option(token);
            if (source_error_control != ErrorControl::none) {
                continue;
            }
        }
#endif
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
        if (!read_failure && std::strcmp(token, "--second-read-failure") == 0) {
            read_failure = true;
            continue;
        }
        if (!deny_read_failure && std::strcmp(token, "--second-read-failure-deny-control") == 0) {
            deny_read_failure = true;
            continue;
        }
        if (read_failure_probe == sim::SecondReadFailureProbe::none) {
            if (std::strcmp(token, "--second-read-failure-collateral-control") == 0) {
                read_failure_probe = sim::SecondReadFailureProbe::held_verify;
                continue;
            }
            if (std::strcmp(token, "--second-read-failure-held-fault-control") == 0) {
                read_failure_probe = sim::SecondReadFailureProbe::held_failure;
                continue;
            }
        }
#endif
#ifdef AIGPU_DXA_SECOND_IMPORT
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
        if(!second_source_windows && std::strcmp(token,"--second-source-windows")==0) {
            second_source_windows=true;retire_tmem=true;deliver_result=true;close_result_write=true;
            verify_result=true;write_result=true;authorize_result=true;result_readback=true;writeback=true;
            compute=true;readback=true;
            continue;
        }
#endif
#ifdef AIGPU_DXA_SECOND_TMEM_LEASE_RETIRE
        if(!retire_tmem && std::strcmp(token,"--second-tmem-lease-retire")==0) {
            retire_tmem=true; deliver_result=true; close_result_write=true; verify_result=true; write_result=true;
            authorize_result=true; result_readback=true; writeback=true; compute=true; readback=true;
            continue;
        }
        if(!stale_tmem_cookie && std::strcmp(token,"--second-tmem-retire-stale-cookie-control")==0) {
            stale_tmem_cookie=true; continue;
        }
        if(!probe_tmem_booked && std::strcmp(token,"--second-tmem-retire-booked-fault-control")==0) {
            probe_tmem_booked=true; continue;
        }
#endif
#ifdef AIGPU_DXA_SECOND_HOST_RESULT
        if(!deliver_result && std::strcmp(token,"--second-result-host")==0) {
            deliver_result=true; close_result_write=true; verify_result=true; write_result=true;
            authorize_result=true; result_readback=true; writeback=true; compute=true; readback=true;
            continue;
        }
        if(!framed_results && std::strcmp(token,"--framed-results")==0) {
            framed_results=true; continue;
        }
        if(!audit_host_pins && std::strcmp(token,"--audit-second-host-pins")==0) {
            audit_host_pins=true; continue;
        }
        if(!stale_host_tag && std::strcmp(token,"--second-host-stale-tag-control")==0) {
            stale_host_tag=true; continue;
        }
        if(!probe_host_hold && std::strcmp(token,"--second-host-held-fault-control")==0) {
            probe_host_hold=true; continue;
        }
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_WRITE_CLOSE
        if(!close_result_write && std::strcmp(token,"--second-result-write-close")==0) {
            close_result_write=true; verify_result=true; write_result=true; authorize_result=true; result_readback=true;
            writeback=true; compute=true; readback=true;
            continue;
        }
        if(!probe_write_close && std::strcmp(token,"--second-write-close-probe-control")==0) {
            probe_write_close=true; continue;
        }
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_VERIFY
        if(!verify_result && std::strcmp(token,"--second-result-verify")==0) {
            verify_result=true; write_result=true; authorize_result=true; result_readback=true;
            writeback=true; compute=true; readback=true;
            continue;
        }
        if(!audit_verify_pins && std::strcmp(token,"--audit-second-verify-pins")==0) {
            audit_verify_pins=true; continue;
        }
        if(!inject_second_read && std::strcmp(token,"--fail-second-result-read")==0) {
            inject_second_read=true; continue;
        }
        if(!stale_verify_tag && std::strcmp(token,"--second-verify-stale-tag-control")==0) {
            stale_verify_tag=true; continue;
        }
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_WRITE
        if(!write_result && std::strcmp(token,"--second-result-write")==0) {
            write_result=true; authorize_result=true; result_readback=true; writeback=true; compute=true; readback=true;
            continue;
        }
        if(!audit_write_pins && std::strcmp(token,"--audit-second-write-pins")==0) {
            audit_write_pins=true; continue;
        }
        if(!probe_before_write && std::strcmp(token,"--second-write-probe-before-offer")==0) {
            probe_before_write=true; continue;
        }
        if(!probe_after_write && std::strcmp(token,"--second-write-probe-after-phy")==0) {
            probe_after_write=true; continue;
        }
        if(!inject_second && std::strcmp(token,"--fail-second-result-write")==0) {
            inject_second=true; continue;
        }
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_AUTH
        if(!authorize_result && std::strcmp(token,"--second-result-auth")==0) {
            authorize_result=true; result_readback=true; writeback=true; compute=true; readback=true;
            continue;
        }
#endif
#ifdef AIGPU_DXA_SECOND_RESULT_READBACK
        if(!result_readback && std::strcmp(token,"--second-result-readback")==0) {
            result_readback=true; writeback=true; compute=true; readback=true;
            continue;
        }
#endif
#ifdef AIGPU_DXA_SECOND_WRITEBACK
        if(!writeback && std::strcmp(token,"--second-writeback")==0) {
            writeback=true; compute=true; readback=true;
            continue;
        }
#endif
#ifdef AIGPU_DXA_SECOND_COMPUTE
        if(!abort_compute && std::strcmp(token,"--second-compute-abort-control")==0) {
            abort_compute=true; continue;
        }
        if(!compute && std::strcmp(token,"--second-compute")==0) {
            compute=true; readback=true;
            continue;
        }
#endif
#ifdef AIGPU_DXA_SECOND_READBACK
        if(!readback && std::strcmp(token,"--second-readback")==0) {
            readback=true;
            continue;
        }
#endif
        if(!second_input && i+1<argc-1 && std::strcmp(token,"--second-gzip-input")==0) {
            second_input=argv[++i];
            continue;
        }
        if(!second_retired_tag && std::strcmp(token,"--second-retired-tag-control")==0) {
            second_retired_tag=true;
            continue;
        }
#endif
#ifdef AIGPU_DXA_STOCK_WRITE_ERROR_CLOSE
        if(!inject && std::strcmp(token,"--fail-destination-write")==0) {
            inject=true;
            continue;
        }
#endif
#ifdef AIGPU_DXA_PAID_RESULT
        if(!want_payload && std::strcmp(token,"--binary-result")==0) {
            want_payload=true;
            continue;
        }
#endif
#ifdef AIGPU_DXA_SECOND_SLOT
        if(slot==DestinationSlot::primary && std::strcmp(token,"--destination-secondary")==0) {
            slot=DestinationSlot::secondary;
            continue;
        }
        if(!slot_audit && std::strcmp(token,"--slot-audit")==0) {
            slot_audit=true;
            continue;
        }
#endif
        if(sim::selectable_frame_codec() && !explicitly_selected && i+1<argc-1 &&
           std::strcmp(token,"--codec")==0) {
            const auto* name=argv[++i];
            if(std::strcmp(name,"gzip")==0) frame_check.codec=FrameCodec::gzip;
            else if(std::strcmp(name,"lz4")==0) frame_check.codec=FrameCodec::lz4;
            else if(std::strcmp(name,"snappy")==0) frame_check.codec=FrameCodec::snappy;
            else { unknown_option=true; break; }
            explicitly_selected=true;
            continue;
        }
        if((sim::selectable_frame_codec() || frame_check.codec!=FrameCodec::gzip) &&
           !frame_check.decoded_crc32 && i+1<argc-1 && std::strcmp(token,"--expected-crc32")==0) {
            const auto* hex=argv[++i];
            const auto* end=hex+std::strlen(hex);
            std::uint32_t crc=0;
            const auto converted=std::from_chars(hex,end,crc,16);
            if(end-hex==8 && converted.ec==std::errc{} && converted.ptr==end) {
                frame_check.decoded_crc32=crc;
                continue;
            }
        }
        (void)token;
        unknown_option=true;
        break;
    }
    if(argc<2 || unknown_option ||
       ((frame_check.codec!=FrameCodec::gzip)!=frame_check.decoded_crc32.has_value())) {
        std::fprintf(stderr,"usage: dxa-cold-kpair-sim INPUT.gz\n");
#ifdef AIGPU_DXA_STOCK_WRITE_ERROR_CLOSE
        std::fprintf(stderr,"   or: dxa-cold-kpair-sim --fail-destination-write INPUT.gz\n");
#endif
#ifdef AIGPU_DXA_PAID_RESULT
        std::fprintf(stderr,"   or: dxa-cold-kpair-sim --binary-result INPUT.gz\n");
#endif
        if(sim::selectable_frame_codec())
            std::fprintf(stderr,"selectable profile: --codec gzip|lz4|snappy; raw codecs require --expected-crc32 HEX\n");
        else if(frame_check.codec!=FrameCodec::gzip)
            std::fprintf(stderr,"raw profile requires: --expected-crc32 EIGHT_HEX_DIGITS INPUT\n");
        return 1;
    }
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
    if(second_source_windows!=(second_input!=nullptr)) {
        std::fputs("second source windows build requires --second-source-windows with --second-gzip-input\n",stderr);
        return 1;
    }
#endif
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
    if (read_failure && (!second_source_windows || !second_input || !framed_results)) {
        std::fputs("second read failure reporting requires paired source windows and framed results\n", stderr);
        return 1;
    }
    if (deny_read_failure && (!read_failure || !inject_second_read)) {
        std::fputs("denial control requires the paired failure report and injected second read error\n", stderr);
        return 1;
    }
    if (read_failure_probe != sim::SecondReadFailureProbe::none
        && (!read_failure || !inject_second_read || deny_read_failure)) {
        std::fputs("fault control requires the paired failure report, injected second read error and enabled consumer\n", stderr);
        return 1;
    }
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
    if (source_error_revoke && (!read_failure || deny_read_failure
        || read_failure_probe != sim::SecondReadFailureProbe::none)) {
        std::fputs("source error revoke requires an enabled, uncontested second read failure report\n", stderr);
        return 1;
    }
    if (source_error_control != ErrorControl::none && (!source_error_revoke || !inject_second_read)) {
        std::fputs("source error control requires source error revoke and an injected second read error\n", stderr);
        return 1;
    }
#endif
    std::ifstream in(argv[i],std::ios::binary);
    std::array<std::uint8_t,max_frame_bytes+1> frame{};
    if(!in.is_open()) {
        std::fprintf(stderr,"could not open input file\n");
        return 1;
    }
    in.read(reinterpret_cast<char*>(frame.data()),static_cast<std::streamsize>(frame.size()));
    const auto length=in.gcount();
    if(in.bad() || length<1 || std::size_t(length)>max_frame_bytes) {
        std::fprintf(stderr,"expected a nonempty %s of at most %zu bytes\n",
                     frame_check.codec==FrameCodec::gzip ? "gzip frame" : "raw compressed block",max_frame_bytes);
        return 1;
    }
    constexpr Identity id{0x15e09031,0x1e2a0bea,0xe3,0x72,0x9b,0x87};
    if(unsigned(inject)+unsigned(inject_second)+unsigned(probe_before_write)+unsigned(probe_after_write)
       +unsigned(inject_second_read)+unsigned(stale_verify_tag)+unsigned(probe_write_close)
       +unsigned(stale_host_tag)+unsigned(probe_host_hold)+unsigned(stale_tmem_cookie)+unsigned(probe_tmem_booked)>1u || (want_payload && framed_results)) return 1;
    const auto scenario=stale_tmem_cookie ? sim::MediaScenario::stale_second_tmem_cookie
        : probe_tmem_booked ? sim::MediaScenario::stale_readback_after_second_tmem_booking
        : stale_host_tag ? sim::MediaScenario::stale_second_host_tag
        : probe_host_hold ? sim::MediaScenario::stale_readback_while_second_host_held
        : probe_write_close ? sim::MediaScenario::stale_readback_at_write_close
        : inject_second_read ? sim::MediaScenario::fail_second_destination_read
        : stale_verify_tag ? sim::MediaScenario::stale_second_verify_tag
        : inject_second ? sim::MediaScenario::fail_second_destination_write
        : probe_before_write ? sim::MediaScenario::stale_readback_at_write_booking
        : probe_after_write ? sim::MediaScenario::stale_readback_after_write_phy
        : inject ? sim::MediaScenario::fail_destination_write : sim::MediaScenario::clean;
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
    if(second_source_windows && (second_retired_tag || abort_compute ||
       (scenario!=sim::MediaScenario::clean && scenario!=sim::MediaScenario::fail_second_destination_read))) {
        std::fputs("second source windows support normal operation or the existing modeled read error\n",stderr);
        return 1;
    }
#endif
    std::optional<sim::SecondImportCase> second;
#ifdef AIGPU_DXA_SECOND_IMPORT
    if((abort_compute && (!compute || !second_input)) ||
       ((audit_write_pins || inject_second || probe_after_write || probe_before_write) && !write_result)
       || ((audit_verify_pins || inject_second_read || stale_verify_tag) && !verify_result)
       || (probe_write_close && !close_result_write)
       || ((stale_host_tag || probe_host_hold || audit_host_pins || framed_results) && !deliver_result)
       || ((stale_tmem_cookie || probe_tmem_booked) && !retire_tmem)) return 1;
    std::array<std::uint8_t,max_frame_bytes+1> next_frame{};
    if(second_input) {
        std::ifstream next(second_input,std::ios::binary);
        next.read(reinterpret_cast<char*>(next_frame.data()),static_cast<std::streamsize>(next_frame.size()));
        const auto count=next.gcount();
        if(!next.is_open() || next.bad() || count<1 || std::size_t(count)>max_frame_bytes) {
            std::fprintf(stderr,"expected a nonempty second gzip frame of at most %zu bytes\n",max_frame_bytes);
            return 1;
        }
        second=sim::SecondImportCase{next_frame.data(),std::size_t(count),FrameCheck{},second_retired_tag,readback,compute,abort_compute,writeback,result_readback,authorize_result,write_result,verify_result,close_result_write,deliver_result,retire_tmem,second_source_windows};
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
        second->read_failure = read_failure;
        second->deny_read_failure = deny_read_failure;
        second->read_failure_probe = read_failure_probe;
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
        second->source_error_revoke = source_error_revoke;
        second->source_error_control = source_error_control;
#endif
    } else if(second_retired_tag || readback) {
        std::fprintf(stderr,"second import controls require --second-gzip-input\n");
        return 1;
    }
#endif
    const auto result=sim::run_file_frame(frame.data(),std::size_t(length),id,11,20'000,scenario,slot,frame_check,second);
    const ImportReport* imported=result.paid_reports[2] ? std::get_if<ImportReport>(&*result.paid_reports[2]) : nullptr;
    const VerifyReport* verified=result.paid_reports[6] ? std::get_if<VerifyReport>(&*result.paid_reports[6]) : nullptr;
    auto* status_stream=(want_payload || framed_results) ? stderr : stdout;
    std::fprintf(status_stream,"DXA_COLD_KPAIR_SIM outcome=%s cycles=%u commands=%u phy_writes=%llu phy_reads=%llu "
                "phy_paid=%llu media_idle=%u host_paid=%u undrained=%u "
                "verified_bytes=%u write_closed=%u prepare_held=%u boot_held=%u verify_held=%u timed_out=%u\n",
                label(result.outcome),unsigned(result.cycles),result.accepted_commands,
                static_cast<unsigned long long>(result.media.committed_writes),
                static_cast<unsigned long long>(result.media.read_commands),
                static_cast<unsigned long long>(result.media.paid_completions),
                unsigned(result.media_idle),result.sampled_report_payments,unsigned(result.undrained),
                result.outcome==Outcome::complete && verified && verified->status==0 ? unsigned(verified->bytes):0u,unsigned(result.write_closed),
                unsigned(result.held_report_samples[0]),unsigned(result.held_report_samples[1]),
                unsigned(result.held_report_samples[6]),unsigned(result.timed_out));
    if(sim::paid_lease_retire_enabled()) {
        const auto receipt=result.paid_lease_retire.value_or(sim::LeaseRetireReceipt{});
        std::fprintf(status_stream,"DXA_COLD_KPAIR_LEASE_CLOSE paid=%u held=%u prepare_id=%u epoch=%u descriptor=%u status=%u stock_seen=%u "
                     "live_payload_samples=%u boundary_live=%u early_departure=%u close_timeout=%u\n",
                     unsigned(result.paid_lease_retire.has_value()),result.held_lease_retire_samples,
                     unsigned(receipt.prepare_id),unsigned(receipt.epoch),unsigned(receipt.descriptor),
                     unsigned(receipt.status),unsigned(receipt.stock_seen),result.live_lease_payload_samples,
                     unsigned(result.lease_live_at_result_boundary),unsigned(result.early_lease_departure),
                     unsigned(result.lease_close_timed_out));
    }
    if(sim::paid_source_retire_enabled()) {
        const auto receipt=result.paid_source_retire.value_or(sim::SourceRetireReceipt{});
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SOURCE_CLOSE paid=%u held=%u boot_id=%u epoch=%u "
                     "lease_boundary_live=%u early_departure=%u timeout=%u\n",
                     unsigned(result.paid_source_retire.has_value()),result.held_source_retire_samples,
                     unsigned(receipt.boot_id),unsigned(receipt.epoch),unsigned(result.source_live_at_lease_boundary),
                     unsigned(result.early_source_departure),unsigned(result.source_retire_timed_out));
    }
    if(sim::paid_boot_rearm_enabled()) {
        const auto proof=result.paid_rearmed_boot.value_or(BootReport{});
        const auto sampled=result.sampled_rearmed_boot.value_or(BootReport{});
        std::fprintf(status_stream,"DXA_COLD_KPAIR_BOOT_REARM accepted=%u paid=%u raw_paid=%u raw_boot_id=%u held=%u boot_id=%u "
                     "committed=%u verified=%u timeout=%u early_blocked=%u\n",
                     unsigned(result.accepted_boot_rearm),unsigned(result.paid_rearmed_boot.has_value()),
                     unsigned(result.sampled_rearmed_boot.has_value()),unsigned(sampled.id),
                     result.held_rearmed_boot_samples,unsigned(proof.id),unsigned(proof.committed),
                     unsigned(proof.verified),unsigned(result.boot_rearm_timed_out),
                     result.blocked_early_rearm_samples);
    }
    if(sim::second_stock_lease_enabled()) {
        const auto proof=result.paid_second_stock_lease.value_or(PrepareReport{});
        const auto sampled=result.sampled_second_stock_lease.value_or(PrepareReport{});
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_LEASE paid=%u raw_paid=%u raw_prepare_id=%u live=%u held=%u prepare_id=%u "
                     "status=%u stock_seen=%u alloc=%u query=%u timeout=%u\n",
                     unsigned(result.paid_second_stock_lease.has_value()),
                     unsigned(result.sampled_second_stock_lease.has_value()),unsigned(sampled.id),
                     unsigned(result.second_stock_lease_live),
                     result.held_second_stock_lease_samples,unsigned(proof.id),unsigned(proof.status),
                     unsigned(proof.stock_seen),unsigned(proof.alloc_status),unsigned(proof.query_status),
                     unsigned(result.second_stock_lease_timed_out));
    }
    if(second) {
        const auto proof=result.paid_second_import.value_or(sim::SecondImportReceipt{});
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_IMPORT accepted=%u paid=%u held=%u "
                    "epoch=%u tag=%u status=%u tmem_paid=%u write_mask=%u timeout=%u lease_live=%u\n",
                     unsigned(result.second_import_accepted),unsigned(result.paid_second_import.has_value()),
                     result.held_second_import_samples,unsigned(proof.epoch),unsigned(proof.tag),
                     unsigned(proof.status),unsigned(proof.paid),unsigned(proof.write_mask),
                     unsigned(result.second_import_timed_out),unsigned(result.second_import_lease_live));
    }
    if(second && second->readback) {
        const auto proof=result.paid_second_readback.value_or(sim::SecondReadbackReceipt{});
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_READBACK accepted=%u paid=%u held=%u "
            "epoch=%u prepare_id=%u tag=%u status=%u stock_paid=%u corrected=%u timeout=%u rows=",
            unsigned(result.second_readback_accepted),unsigned(result.paid_second_readback.has_value()),
            result.held_second_readback_samples,unsigned(proof.epoch),unsigned(proof.prepare_id),
            unsigned(proof.tag),unsigned(proof.status),unsigned(proof.paid),unsigned(proof.corrected),
            unsigned(result.second_readback_timed_out));
        if(result.paid_second_readback)
            for(const auto b:proof.rows) std::fprintf(status_stream,"%02x",unsigned(b));
        std::fprintf(status_stream,"\n");
    }
    if(second && second->compute && !second->writeback) {
        const auto proof=result.paid_second_compute.value_or(sim::SecondComputeReceipt{});
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_COMPUTE accepted=%u paid=%u held=%u "
            "epoch=%u desc=%u status=%u ld_paid=%u uop_paid=%u array_paid=%u timeout=%u tile=",
            unsigned(result.second_compute_accepted),unsigned(result.paid_second_compute.has_value()),
            result.held_second_compute_samples,unsigned(proof.epoch),unsigned(proof.desc),
            unsigned(proof.status),unsigned(proof.ld_paid),unsigned(proof.uop_paid),
            unsigned(proof.array_paid),unsigned(result.second_compute_timed_out));
        if(result.paid_second_compute && !proof.canceled)
            for(const auto b:proof.data) std::fprintf(status_stream,"%02x",unsigned(b));
        if(proof.canceled)
            std::fprintf(status_stream," canceled=1 abort_accepted=%u fault_canceled=%u native_commits=%u",
                unsigned(result.second_compute_abort_accepted),unsigned(result.second_compute_fault_canceled),
                result.native_second_compute_commits);
        std::fprintf(status_stream,"\n");
    }
    if(second && second->writeback && result.paid_second_compute && result.paid_second_compute->canceled) {
        const auto& cancellation=*result.paid_second_compute;
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_WRITEBACK_CANCEL epoch=%u desc=%u status=%u "
            "held=%u abort_accepted=%u fault_canceled=%u native_commits=%u\n",
            unsigned(cancellation.epoch),unsigned(cancellation.desc),unsigned(cancellation.status),
            result.held_second_compute_samples,unsigned(result.second_compute_abort_accepted),
            unsigned(result.second_compute_fault_canceled),result.native_second_compute_commits);
    }
    if(second && second->writeback) {
        const auto proof=result.paid_second_writeback.value_or(sim::SecondWritebackReceipt{});
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_WRITEBACK accepted=%u paid=%u held=%u "
            "epoch=%u desc=%u status=%u st_paid=%u st_status=%u mask=%u timeout=%u tile=",
            unsigned(result.second_writeback_compute_accepted),unsigned(result.paid_second_writeback.has_value()),
            result.held_second_writeback_samples,unsigned(proof.epoch),unsigned(proof.desc),
            unsigned(proof.status),unsigned(proof.st_paid),unsigned(proof.st_status),unsigned(proof.mask),
            unsigned(result.second_writeback_timed_out));
        if(result.paid_second_writeback)
            for(const auto b:proof.tile_data) std::fprintf(status_stream,"%02x",unsigned(b));
        std::fprintf(status_stream,"\n");
    }
    if(second && second->result_readback) {
        const auto proof=result.paid_second_result_readback.value_or(sim::SecondResultReadbackReceipt{});
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_RESULT_READBACK accepted=%u paid=%u held=%u "
            "epoch=%u prepare_id=%u desc=%u tag=%u status=%u ld_paid=%u ld_status=%u ce=%u ue=%u timeout=%u row=",
            unsigned(result.second_result_readback_accepted),unsigned(result.paid_second_result_readback.has_value()),
            result.held_second_result_readback_samples,unsigned(proof.epoch),unsigned(proof.prepare_id),
            unsigned(proof.desc),unsigned(proof.tag),unsigned(proof.status),unsigned(proof.paid),unsigned(proof.ld_status),
            unsigned(proof.corrected),unsigned(proof.uncorrectable),unsigned(result.second_result_readback_timed_out));
        if(result.paid_second_result_readback && proof.status==0)
            for(const auto byte:proof.bytes) std::fprintf(status_stream,"%02x",unsigned(byte));
        std::fprintf(status_stream,"\n");
    }
    if(second && second->authorize_result) {
        const auto proof=result.paid_second_result_auth.value_or(sim::SecondResultAuthorizationReceipt{});
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_RESULT_AUTH accepted=%u paid=%u held=%u "
            "epoch=%u prepare_id=%u desc=%u tag=%u status=%u cfg_paid=%u cfg_status=%u timeout=%u\n",
            unsigned(result.second_result_auth_accepted),unsigned(result.paid_second_result_auth.has_value()),
            result.held_second_result_auth_samples,unsigned(proof.epoch),unsigned(proof.prepare_id),
            unsigned(proof.desc),unsigned(proof.tag),unsigned(proof.status),unsigned(proof.cfg_paid),
            unsigned(proof.cfg_status),unsigned(result.second_result_auth_timed_out));
    }
    if(second && second->write_result) {
        const auto proof=result.paid_second_guarded_write.value_or(sim::SecondGuardedWriteReceipt{});
        if(audit_write_pins) {
            // Diagnostic stderr (when binary mode is active), never a second host payload.
            std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_RESULT_WRITE_PHY beat=%u captured=%u paid_writes=%llu "
                "paid_reads=%llu injected_write_errors=%llu scope_probe=%u fault_retired=%u codeword=",
                result.second_write_phy_beat,unsigned(result.second_write_phy_codeword.has_value()),
                static_cast<unsigned long long>(result.media.window_traffic[2].paid_writes),
                static_cast<unsigned long long>(result.media.window_traffic[2].paid_reads),
                static_cast<unsigned long long>(result.media.paid_injected_write_errors),
                unsigned(result.second_write_scope_probe),unsigned(result.second_write_fault_retired));
            if(result.second_write_phy_codeword)
                for(auto byte:*result.second_write_phy_codeword) std::fprintf(status_stream,"%02x",unsigned(byte));
            std::fputc('\n',status_stream);
        }
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_RESULT_WRITE accepted=%u paid=%u held=%u "
            "epoch=%u prepare_id=%u desc=%u tag=%u dst=%llu status=%u write_paid=%u write_status=%u timeout=%u "
            "primary_commits=%llu second_accepted=%llu second_commits=%llu second_errors=%llu\n",
            unsigned(result.second_guarded_write_accepted),unsigned(result.paid_second_guarded_write.has_value()),
            result.held_second_guarded_write_samples,unsigned(proof.epoch),unsigned(proof.prepare_id),
            unsigned(proof.desc),unsigned(proof.tag),static_cast<unsigned long long>(proof.destination),
            unsigned(proof.status),unsigned(proof.write_paid),unsigned(proof.write_status),
            unsigned(result.second_guarded_write_timed_out),
            static_cast<unsigned long long>(result.media.window_traffic[1].committed_writes),
            static_cast<unsigned long long>(result.media.window_traffic[2].accepted_writes),
            static_cast<unsigned long long>(result.media.window_traffic[2].committed_writes),
            static_cast<unsigned long long>(result.media.window_traffic[2].paid_errors));
    }
    if(second && second->verify_result) {
        const auto proof=result.paid_second_guarded_verify.value_or(sim::SecondGuardedVerifyReceipt{});
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_RESULT_VERIFY accepted=%u paid=%u held=%u "
            "epoch=%u prepare_id=%u desc=%u write_tag=%u read_tag=%u dst=%llu status=%u cfg_install_paid=%u "
            "read_paid=%u cfg_revoke_paid=%u read_status=%u corrected=%u verified_bytes=%u "
            "timeout=%u alias_denied=%u fault_retired=%u data=",
            unsigned(result.second_guarded_verify_accepted),unsigned(result.paid_second_guarded_verify.has_value()),
            result.held_second_guarded_verify_samples,unsigned(proof.epoch),unsigned(proof.prepare_id),
            unsigned(proof.desc),unsigned(proof.write_tag),unsigned(proof.read_tag),
            static_cast<unsigned long long>(proof.destination),unsigned(proof.status),unsigned(proof.install_paid),
            unsigned(proof.read_paid),unsigned(proof.revoke_paid),unsigned(proof.read_status),unsigned(proof.corrected),
            unsigned(proof.verified_bytes),unsigned(result.second_guarded_verify_timed_out),
            unsigned(result.second_verify_alias_denied),unsigned(result.second_verify_fault_retired));
        if(result.paid_second_guarded_verify && proof.verified_bytes==beat_bytes)
            for(const auto byte:proof.payload) std::fprintf(status_stream,"%02x",unsigned(byte));
        std::fputc('\n',status_stream);
        if(audit_verify_pins) {
            const auto cfg=[status_stream](const char* phase,const std::optional<sim::SecondVerifyCfgPayment>& entry) {
                const auto pins=entry.value_or(sim::SecondVerifyCfgPayment{});
                std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_VERIFY_%s paid=%u status=%u tag=%u "
                    "enable=%u read=%u write=%u base=%u end=%u\n",phase,unsigned(entry.has_value()),
                    unsigned(pins.status),unsigned(pins.tag),unsigned(pins.enable),unsigned(pins.allow_read),
                    unsigned(pins.allow_write),unsigned(pins.base),unsigned(pins.end));
            };
            cfg("INSTALL",result.second_verify_cfg_install);
            cfg("REVOKE",result.second_verify_cfg_revoke);
            const auto req=result.second_verify_phy_request.value_or(sim::SecondVerifyPhyRequest{});
            const auto returned=result.second_verify_phy_return.value_or(vortex::dxa::sim::PhyCompletion{});
            const auto& slot_counts=result.media.window_traffic[2];
            std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_VERIFY_PHY issued=%u paid=%u beat=%u lane=%u bank=%u "
                "row=%u column=%u token=%u return_token=%u read_error=%u accepted_reads=%llu paid_reads=%llu "
                "committed_writes=%llu injected_read_errors=%llu codeword=",
                unsigned(result.second_verify_phy_request.has_value()),unsigned(result.second_verify_phy_return.has_value()),
                unsigned(req.beat),unsigned(req.lane),unsigned(req.bank),unsigned(req.row),unsigned(req.column),unsigned(req.token),
                unsigned(returned.token),unsigned(returned.media_error),static_cast<unsigned long long>(slot_counts.accepted_reads),
                static_cast<unsigned long long>(slot_counts.paid_reads),static_cast<unsigned long long>(slot_counts.committed_writes),
                static_cast<unsigned long long>(result.media.paid_injected_read_errors));
            if(result.second_verify_phy_return)
                for(const auto byte:returned.read_codeword) std::fprintf(status_stream,"%02x",unsigned(byte));
            std::fputc('\n',status_stream);
        }
    }
    if(second && second->close_result_write) {
        const auto report=result.paid_second_write_close.value_or(sim::SecondGuardedWriteCloseReceipt{});
        const auto& audit=result.second_write_close_audit;
        const auto emit_cfg=[&](const char* name,const std::optional<sim::SecondVerifyCfgPayment>& payment) {
            const auto cfg=payment.value_or(sim::SecondVerifyCfgPayment{});
            std::fprintf(status_stream,"DXA_COLD_KPAIR_%s paid=%u status=%u tag=%u enable=%u read=%u write=%u base=%u end=%u\n",
                name,unsigned(payment.has_value()),unsigned(cfg.status),unsigned(cfg.tag),unsigned(cfg.enable),
                unsigned(cfg.allow_read),unsigned(cfg.allow_write),unsigned(cfg.base),unsigned(cfg.end));
        };
        emit_cfg("SECOND_WRITE_CLOSE_INSTALL",result.second_write_cfg_install);
        emit_cfg("SECOND_WRITE_CLOSE_REVOKE",result.second_write_cfg_revoke);
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_RESULT_WRITE_CLOSE accepted=%u paid=%u held=%u "
            "epoch=%u prepare_id=%u desc=%u install_tag=%u write_tag=%u read_tag=%u close_tag=%u base=%llu end=%llu "
            "status=%u cfg_paid=%u cfg_status=%u fenced=%u closed=%u allocation_live=%u fault_retired=%u probe=%u timeout=%u "
            "phy_reads=%llu phy_writes=%llu phy_paid=%llu maintenance=%llu host_packets=%u\n",
            unsigned(result.second_write_close_accepted),unsigned(result.paid_second_write_close.has_value()),
            result.held_second_write_close_samples,unsigned(report.epoch),unsigned(report.prepare_id),
            unsigned(report.desc),unsigned(report.install_tag),unsigned(report.write_tag),unsigned(report.read_tag),
            unsigned(report.close_tag),static_cast<unsigned long long>(report.base),static_cast<unsigned long long>(report.end),
            unsigned(report.status),unsigned(report.cfg_paid),unsigned(report.cfg_status),unsigned(audit.fenced),
            unsigned(audit.closed),unsigned(audit.allocation_live),unsigned(result.second_write_close_fault_retired),
            unsigned(result.second_write_close_probe),unsigned(result.second_write_close_timed_out),
            static_cast<unsigned long long>(audit.phy_reads),static_cast<unsigned long long>(audit.phy_writes),
            static_cast<unsigned long long>(audit.phy_paid),static_cast<unsigned long long>(audit.maintenance),audit.host_packets);
    }
    if(second && second->deliver_result) {
        const auto packet=result.paid_second_host.value_or(sim::SecondHostPacket{});
        const auto& audit=result.second_host_audit;
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_HOST accepted=%u visible=%u paid=%u held=%u "
            "epoch=%u prepare_id=%u desc=%u dst=%llu install_tag=%u write_tag=%u read_tag=%u close_tag=%u "
            "read_revoke_paid=%u write_revoke_paid=%u write_close_paid=%u allocation_live=%u "
            "phy_reads=%llu phy_writes=%llu phy_paid=%llu replay_blocked=%u alias_denied=%u probe=%u fault_retired=%u timeout=%u\n",
            unsigned(result.second_host_accepted),unsigned(result.sampled_second_host.has_value()),
            result.paid_second_host_packets,result.held_second_host_samples,unsigned(packet.epoch),unsigned(packet.prepare_id),
            unsigned(packet.desc),static_cast<unsigned long long>(packet.destination),unsigned(packet.install_tag),
            unsigned(packet.write_tag),unsigned(packet.read_tag),unsigned(packet.close_tag),unsigned(audit.read_revoke_paid),
            unsigned(audit.write_revoke_paid),unsigned(audit.write_close_paid),unsigned(audit.allocation_live),
            static_cast<unsigned long long>(audit.phy_reads),static_cast<unsigned long long>(audit.phy_writes),
            static_cast<unsigned long long>(audit.phy_paid),audit.replay_blocked,unsigned(result.second_host_alias_denied),
            unsigned(result.second_host_probe),unsigned(result.second_host_fault_retired),unsigned(result.second_host_timed_out));
        if(audit_host_pins) {
            std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_HOST_DATA visible=");
            if(result.sampled_second_host)
                for(auto byte:result.sampled_second_host->bytes) std::fprintf(status_stream,"%02x",unsigned(byte));
            std::fprintf(status_stream," paid=");
            if(result.paid_second_host)
                for(auto byte:result.paid_second_host->bytes) std::fprintf(status_stream,"%02x",unsigned(byte));
            std::fputc('\n',status_stream);
        }
    }
    if(second && second->retire_tmem) {
        const auto proof=result.paid_second_tmem_retire.value_or(sim::SecondTmemRetireReceipt{});
        const auto& a=result.second_tmem_retire_audit;
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_TMEM_LEASE_RETIRE accepted=%u paid=%u held=%u "
            "epoch=%u prepare_id=%u desc=%u region=%u owner=%u status=%u stock_seen=%u lower_paid=%u "
            "fenced=%u stock_empty=%u reuse=%u allocation_live=%u lease_confirmed=%u alias_denied=%u "
            "probe=%u fault_retired=%u timeout=%u phy_reads=%llu phy_writes=%llu phy_paid=%llu "
            "repeat_retire_blocked=%u third_setup_blocked=%u third_host_blocked=%u\n",
            unsigned(result.second_tmem_retire_accepted),unsigned(result.paid_second_tmem_retire.has_value()),
            result.held_second_tmem_retire_samples,unsigned(proof.epoch),unsigned(proof.prepare_id),unsigned(proof.desc),
            unsigned(proof.region),unsigned(proof.owner),unsigned(proof.status),unsigned(proof.stock_seen),unsigned(proof.lower_paid),
            unsigned(a.fenced),unsigned(a.stock_empty),unsigned(a.reuse),unsigned(a.allocation_live),unsigned(a.lease_confirmed),
            unsigned(result.second_tmem_retire_alias_denied),unsigned(result.second_tmem_retire_probe),
            unsigned(result.second_tmem_retire_fault_retired),unsigned(result.second_tmem_retire_timed_out),
            static_cast<unsigned long long>(a.phy_reads),static_cast<unsigned long long>(a.phy_writes),
            static_cast<unsigned long long>(a.phy_paid),a.repeat_retire_blocked,a.third_setup_blocked,a.third_host_blocked);
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SECOND_TMEM_STOCK first_host_cycle=%u setup_cmd_cycle=%u setup_paid_cycle=%u "
            "second_host_cycle=%u retire_cmd_cycle=%u lower_cmd_cycle=%u lower_cmd_id=%u lower_paid_cycle=%u lower_rsp_id=%u "
            "lower_status=%u lower_stock_seen=%u public_paid_cycle=%u reuse_cycle=%u "
            "replay_probe_cycle=%u row_fault_cycle=%u replay_denied=%u replay_epoch=%u replay_prepare_id=%u replay_desc=%u replay_tag=%u "
            "fresh_cookie_ready=%u stale_cookie=%u stale_cookie_denied=%u native_lease_fault_samples=%u raw_access_samples=%u setup=",
            unsigned(result.first_host_paid_cycle),unsigned(a.setup_cmd_cycle),unsigned(a.setup_paid_cycle),
            unsigned(result.second_host_paid_cycle),unsigned(a.cmd_cycle),unsigned(a.lower_cmd_cycle),unsigned(a.lower_cmd_id),
            unsigned(a.lower_paid_cycle),unsigned(a.lower_rsp_id),unsigned(a.lower_status),unsigned(a.lower_stock_seen),
            unsigned(a.public_paid_cycle),unsigned(a.reuse_cycle),unsigned(a.replay_probe_cycle),unsigned(a.row_fault_cycle),
            a.replay_denied,unsigned(a.replay_epoch),unsigned(a.replay_prepare_id),unsigned(a.replay_desc),unsigned(a.replay_tag),
            unsigned(a.fresh_cookie_ready),unsigned(a.stale_cookie),a.stale_cookie_denied,
            a.native_lease_fault_samples,a.raw_access_samples);
        const auto emit_native=[&](const sim::NativeSecondStockTrace& trace) {
            for(std::size_t i=0;i<trace.size;++i) {
                const auto& x=trace.samples[i];
                std::fprintf(status_stream,"%s%u:%u:%u:%llx:%llx:%u:%llx",i?",":"",
                    unsigned(x.cycle),unsigned(x.command),unsigned(x.op),
                    static_cast<unsigned long long>(x.request),static_cast<unsigned long long>(x.response),
                    unsigned(x.query_valid),static_cast<unsigned long long>(x.query_entry));
            }
        };
        emit_native(a.setup);std::fprintf(status_stream," retire=");emit_native(a.retire);std::fputc('\n',status_stream);
    }
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
    if(second_source_windows) emit_second_source(status_stream,result.second_source);
#endif
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
    if (read_failure) {
        emit_second_read_failure(result.second_read_failure);
    }
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
    if (source_error_revoke) {
        emit_second_source_error(result);
    }
#endif
    if(imported)
        std::fprintf(status_stream,"DXA_COLD_KPAIR_IMPORT status=%u de_status=%u gzip_status=%u tmem_paid=%u rows=%u\n",
                    unsigned(imported->status),unsigned(imported->de_status),unsigned(imported->gzip_status),
                    unsigned(imported->tmem_paid),unsigned(imported->row_qualified));
    if(imported && frame_check.codec!=FrameCodec::gzip) {
        std::fprintf(status_stream,"DXA_COLD_KPAIR_RAW codec=%s codec_paid=%u codec_status=%u "
                     "decoder_paid=%u decoder_status=%u\n",
                     frame_check.codec==FrameCodec::lz4 ? "lz4" : "snappy",
                     unsigned(imported->raw_codec_paid),unsigned(imported->raw_codec_status),
                     unsigned(imported->raw_decoder_paid),unsigned(imported->raw_decoder_status));
    }
    if(inject && result.paid_reports[5]) {
        const auto& failed=std::get<ExportReport>(*result.paid_reports[5]);
        std::fprintf(status_stream,"DXA_COLD_KPAIR_EXPORT epoch=%u descriptor=%u dst=%llu tag=%u status=%u "
                    "bytes=%u write_status=%u write_paid=%u write_error=%u corrected=%u "
                    "export_held=%u verifier_commands=%u issued_phy_writes=%llu injected_write_errors=%llu\n",
                    unsigned(failed.epoch),unsigned(failed.descriptor),static_cast<unsigned long long>(failed.dst),
                    unsigned(failed.tag),unsigned(failed.status),unsigned(failed.bytes),unsigned(failed.write_status),
                    unsigned(failed.write_paid),unsigned(failed.write_error),unsigned(failed.write_corrected),
                    unsigned(result.held_report_samples[5]),result.accepted_verifier_commands,
                    static_cast<unsigned long long>(result.media.write_commands),
                    static_cast<unsigned long long>(result.media.paid_injected_write_errors));
    }
    if(slot_audit) {
        std::fprintf(status_stream,"DXA_COLD_KPAIR_SELECTOR inactive_changed=%u\n",
                     result.inactive_selector_changed_samples);
        for(unsigned index=1;index<=2;++index) {
            const auto& entry=result.media.window_traffic[index];
            std::fprintf(status_stream,"DXA_COLD_KPAIR_SLOT index=%u accepted_reads=%llu accepted_writes=%llu "
                         "paid_reads=%llu paid_writes=%llu committed_writes=%llu paid_errors=%llu\n",
                         index,static_cast<unsigned long long>(entry.accepted_reads),
                         static_cast<unsigned long long>(entry.accepted_writes),
                         static_cast<unsigned long long>(entry.paid_reads),
                         static_cast<unsigned long long>(entry.paid_writes),
                         static_cast<unsigned long long>(entry.committed_writes),
                         static_cast<unsigned long long>(entry.paid_errors));
        }
    }
    if(want_payload || framed_results) {
        const auto* accepted=result.delivered_result ? &*result.delivered_result : nullptr;
        std::fprintf(stderr,"DXA_COLD_KPAIR_PAYLOAD paid=%u held=%u epoch=%u descriptor=%u dst=%llu "
                            "export_tag=%u verify_tag=%u\n",
                     result.paid_result_packets,result.held_result_samples,
                     accepted ? unsigned(accepted->epoch):0u,accepted ? unsigned(accepted->descriptor):0u,
                     accepted ? static_cast<unsigned long long>(accepted->dst):0ull,
                     accepted ? unsigned(accepted->export_tag):0u,accepted ? unsigned(accepted->verify_tag):0u);
        if(want_payload && result.outcome==Outcome::complete) {
            if(!accepted || std::fwrite(accepted->bytes.data(),1,accepted->bytes.size(),stdout)!=accepted->bytes.size() ||
               std::fflush(stdout)!=0)
                return 1;
        }
    }
    if(framed_results && result.outcome==Outcome::complete) {
        const auto framed=sim::make_second_host_frame(result);
        if(!framed || std::fwrite(framed->data(),1,framed->size(),stdout)!=framed->size() || std::fflush(stdout)!=0)
            return 1;
    }
    if(result.outcome==Outcome::complete) return 0;
    return result.outcome==Outcome::device_failure ? 2 : 1;
}
