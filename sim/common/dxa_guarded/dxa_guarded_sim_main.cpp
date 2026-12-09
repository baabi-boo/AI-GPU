// SPDX-License-Identifier: Apache-2.0
#include "dxa_guarded_sim_runner.h"

#include <charconv>
#include <exception>
#include <system_error>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <string_view>

namespace sim = vortex::dxa::sim;

namespace {

template<std::size_t N>
bool read_exact(const char* path, std::array<std::uint8_t,N>& out) {
    std::ifstream input(path,std::ios::binary);
    if (!input)
        return false;
    input.read(reinterpret_cast<char*>(out.data()),static_cast<std::streamsize>(N));
    if (input.gcount()!=static_cast<std::streamsize>(N) || !input)
        return false;
    const auto extra=input.peek();
    return extra==std::char_traits<char>::eof() && input.eof() && !input.bad();
}

std::optional<std::uint32_t> parse_unsigned(std::string_view text) noexcept {
    int base=10;
    if(text.size()>2 && text[0]=='0' && (text[1]=='x' || text[1]=='X')) {
        base=16;
        text.remove_prefix(2);
    }
    if(text.empty())return std::nullopt;
    std::uint32_t value=0;
    const auto end=text.data()+text.size();
    const auto result=std::from_chars(text.data(),end,value,base);
    if(result.ec!=std::errc{} || result.ptr!=end)return std::nullopt;
    return value;
}

const char* status(sim::SimulationStatus value) noexcept {
    switch(value) {
        case sim::SimulationStatus::complete: return "complete";
        case sim::SimulationStatus::rejected: return "rejected";
        case sim::SimulationStatus::malformed_input: return "malformed-input";
        case sim::SimulationStatus::poisoned: return "model-fault";
        case sim::SimulationStatus::cycle_limit: return "cycle-limit";
    }
    return "unknown";
}

int exit_status(sim::SimulationStatus value) noexcept {
    switch(value) {
        case sim::SimulationStatus::complete: return 0;
        case sim::SimulationStatus::rejected: return 3;
        case sim::SimulationStatus::malformed_input: return 2;
        case sim::SimulationStatus::poisoned: return 4;
        case sim::SimulationStatus::cycle_limit: return 5;
    }
    return 4;
}

void report(const sim::SimulationResult& r) {
    std::cout<<"SUMMARY result="<<status(r.status)<<" cycles="<<r.cycles
             <<" meta_write="<<r.metadata.write_commands<<" meta_committed="<<r.metadata.committed_writes
             <<" meta_read="<<r.metadata.read_commands<<" meta_error="<<r.metadata.paid_media_errors
             <<" device_read="<<r.device.read_commands<<" device_write="<<r.device.write_commands
             <<" device_committed="<<r.device.committed_writes<<" device_error="<<r.device.paid_media_errors
             <<" completion_b="<<r.paid_completion_writes<<" lsu_rows="<<r.paid_lsu_rows
             <<" staged="<<r.staged_tail<<" qualified="<<r.qualified_tail
             <<" retired="<<r.retired_tail<<" live="<<unsigned(r.live_slots)<<'\n';
    for(std::size_t i=0;i<r.reports.size();++i) {
        if(r.ingress[i]) {
            const auto& v=*r.ingress[i];
            std::cout<<"INGEST slot="<<i<<" ticket="<<v.identity.ticket<<" epoch="<<v.identity.epoch
                     <<" tag="<<unsigned(v.identity.tag)<<" status="<<unsigned(v.status)
                     <<" beats="<<unsigned(v.beats)<<" staged="<<v.stage_paid<<'\n';
        }
        if(r.reports[i]) {
            const auto& v=*r.reports[i];
            const auto& s=v.service;
            std::cout<<"REPORT slot="<<i<<" ticket="<<v.original.identity.ticket<<" epoch="<<v.original.identity.epoch
                     <<" tag="<<unsigned(v.original.identity.tag)<<" success="<<v.original.success
                     <<" b0="<<unsigned(v.original.first_response)<<" b1="<<unsigned(v.original.second_response)
                     <<" publish="<<unsigned(s.publish_status)<<" publish_bytes="<<unsigned(s.publish_committed_bytes)
                     <<" fetch_valid="<<s.fetch_valid<<" fetch="<<unsigned(s.fetch_status)
                     <<" beats="<<unsigned(s.fetch_meta_beats)<<" corrected="<<s.fetch_corrected
                     <<" child="<<s.child_valid<<" mask="<<unsigned(s.aggregate_cta_mask)
                     <<" notified="<<unsigned(s.aggregate_notified_mask)<<" outcome="<<unsigned(s.aggregate_outcome)
                     <<" status="<<unsigned(s.aggregate_status)<<" codec="<<unsigned(s.aggregate_codec_status)
                     <<" bytes="<<s.committed_bytes[0]<<','<<s.committed_bytes[1]<<','<<s.committed_bytes[2]
                     <<" lease_fault="<<s.lease_protocol_fault<<'\n';
        }
        for(std::size_t c=0;c<r.load[i].size();++c) {
            if(!r.load[i][c])
                continue;
            std::cout<<"READBACK slot="<<i<<" cta="<<2*c<<" bytes="<<std::hex<<std::setfill('0');
            const auto& load=*r.load[i][c];
            for(std::size_t byte=0;byte<load.size;++byte)
                std::cout<<std::setw(2)<<unsigned(load.bytes[byte]);
            std::cout<<std::dec<<std::setfill(' ')<<'\n';
        }
    }
}

} // namespace

int main(int argc,char** argv) {
    constexpr const char* usage=
#ifdef VX_DXA_WIDE_LMEM_WINDOW
        "Usage: dxa-guarded-sim-wide A.le128 A.payload B.le128 B.payload\n"
#else
        "Usage: dxa-guarded-sim A.le128 A.payload B.le128 B.payload\n"
#endif
        "Provide two 128-byte canonical LE128 records and two 384-byte payload images.\n"
#ifdef VX_DXA_WIDE_LMEM_WINDOW
        "Scope: two records, plain rank 1-5, raw compressed rank 1 or plain rank-5 im2col; 1-96 result bytes each with 8-, 16- or 32-bit elements.\n"
#else
        "Scope: two records, plain rank 1-5, raw compressed rank 1 or plain rank-5 im2col; 1-36 result bytes each with 8-, 16- or 32-bit elements.\n"
#endif
        "Append --model-read-error ADDRESS to fail the first accepted read of one aligned payload beat.\n"
        "Or append --model-completion-error ORDINAL to fail one paid host-completion response (1-4).\n"
        "Or append --model-ecc-single ADDRESS or --model-ecc-double ADDRESS to corrupt one returned codeword.\n";
    if(argc==2 && std::string_view(argv[1])=="--help") {
        std::cout<<usage;
        return 0;
    }
    if(argc!=5 && argc!=7) {
        std::cerr<<usage;
        return 2;
    }
    sim::SimulationInput input{};
    if(argc==7) {
        const auto option=std::string_view(argv[5]);
        const auto value=parse_unsigned(argv[6]);
        if(option=="--model-read-error" && value) {
            input.model_read_error=value;
        } else if(option=="--model-completion-error" && value && *value>=1 && *value<=4) {
            input.model_completion_error=static_cast<unsigned>(*value);
        } else if(option=="--model-ecc-single" || option=="--model-ecc-double") {
            if(!value) {
                std::cerr<<"dxa-guarded-sim: invalid modeled ECC byte address\n";
                return 2;
            }
            input.model_codeword_upset=sim::CodewordUpset{*value,
                static_cast<std::uint8_t>(option=="--model-ecc-single"?1:2)};
        } else {
            std::cerr<<"dxa-guarded-sim: expected one modeled read-error address or completion-error ordinal 1-4\n";
            return 2;
        }
    }
    for(std::size_t i=0;i<input.records.size();++i) {
        if(!read_exact(argv[1+2*i],input.records[i]) || !read_exact(argv[2+2*i],input.payloads[i])) {
            std::cerr<<"dxa-guarded-sim: unreadable or wrong-sized input pair "<<i<<'\n';
            return 2;
        }
    }
    try {
        const auto result=sim::simulate_guarded(input);
        report(result);
        if(input.model_read_error && result.status!=sim::SimulationStatus::malformed_input)
            std::cout<<"FAULT address=0x"<<std::hex<<*input.model_read_error<<std::dec
                     <<" paid="<<result.device.paid_injected_read_errors<<'\n';
        if(input.model_completion_error && result.status!=sim::SimulationStatus::malformed_input)
            std::cout<<"FAULT completion_ordinal="<<*input.model_completion_error
                     <<" paid="<<result.paid_injected_completion_errors<<'\n';
        if(input.model_codeword_upset && result.status!=sim::SimulationStatus::malformed_input) {
            const auto& upset=*input.model_codeword_upset;
            std::cout<<"FAULT ecc_address=0x"<<std::hex<<upset.address<<std::dec
                     <<" bits="<<unsigned(upset.bit_count)
                     <<" paid="<<result.device.paid_injected_codewords
                     <<" corrected="<<result.paid_payload_corrections
                     <<" guard_error="<<result.paid_payload_guard_errors<<'\n';
        }
        return exit_status(result.status);
    } catch(const std::exception& e) {
        std::cerr<<"dxa-guarded-sim: "<<e.what()<<'\n';
        return 4;
    }
}
