// SPDX-License-Identifier: Apache-2.0
#include "dxa_guarded_sim_runner.h"
#include "dxa_guarded_completion_store.h"
#include "VVX_dxa_guarded_sim_top.h"

#include <algorithm>
#include <stdexcept>

namespace vortex::dxa::sim {
namespace {

namespace client_api = transport_client;
namespace batch = guarded_batch;
constexpr std::uint64_t cycle_limit = 16'000;
constexpr std::array<std::uint32_t, 2> payload_base{0x200,0x480};
// These are the stock queue's two byte windows, not independent allocator state.
constexpr std::array<std::uint16_t, 2> destination{0x03c,0x13c};
#ifdef VX_DXA_WIDE_LMEM_WINDOW
constexpr std::array<std::uint16_t, 2> destination_end{0x09c,0x19c};
#else
constexpr std::array<std::uint16_t, 2> destination_end{0x060,0x160};
#endif
constexpr std::size_t lsu_row_bytes = 32;
constexpr auto max_lsu_rows = (destination[0]%lsu_row_bytes+max_result_bytes+lsu_row_bytes-1)/lsu_row_bytes;
static_assert(destination[0]%lsu_row_bytes==destination[1]%lsu_row_bytes);
static_assert(max_lsu_rows*4<=0x40);
static_assert(destination_end[0]-destination[0]==max_result_bytes
    && destination_end[1]-destination[1]==max_result_bytes);
static_assert(destination_end[0]<destination[1] && destination_end[1]<=4096);
constexpr std::array<unsigned, 2> selected_ctas{0,2};
constexpr auto selected_mask = (1u<<selected_ctas[0]) | (1u<<selected_ctas[1]);

MediaConfig metadata_layout() noexcept {
    MediaConfig layout{};
    layout.lanes = 4;
    layout.latency = 4;
    layout.windows[0] = {0x8000,0x8100,false,true};
    return layout;
}

MediaConfig device_layout(std::optional<std::uint32_t> read_error,std::optional<CodewordUpset> upset) noexcept {
    MediaConfig layout{};
    layout.lanes = 2;
    layout.latency = 3;
    layout.one_shot_read_error = read_error;
    layout.one_shot_codeword_upset = upset;
    layout.windows = {{{0x180,0x200,false,true},{0x200,0x380,true,false},
                       {0x400,0x480,false,true},{0x480,0x600,true,false}}};
    return layout;
}

bool profile_accepts(const le128::Descriptor& d) noexcept {
    // Eight-byte elements cannot start at either stock destination (both
    // are four-byte aligned). Leave source containment to the guarded RTL.
    if (d.rank == 0 || d.rank > d.axes.size() || d.element_log2 > 2 || d.swizzle
        || (d.compressed && d.rank!=1))
        return false;
    // im2col has five tile axes but four physical source axes. Keep the
    // absent physical shape/stride at the authoring profile's explicit zero.
    if (d.im2col && (d.rank != 5 || d.compressed || d.axes[4].shape || d.axes[4].stride))
        return false;
    auto bytes=std::uint32_t{1} << d.element_log2;
    for (unsigned axis=0;axis<d.rank;++axis) {
        // Each successful step is at most max_result_bytes; the next extent
        // fits in eight bits, so the product also fits before checking it.
        bytes*=d.axes[axis].extent;
        if (bytes==0 || bytes>max_result_bytes) return false;
    }
    if (d.expected_bytes!=bytes) return false;
    // This is a simulator profile limit only. Do not read or parse caller
    // input here: stock P32 still owns the compressed source span and the
    // actual modeled decompressor owns every stream result.
    if (!d.compressed) return true;
    switch (d.codec) {
        case le128::Codec::snappy_block:
        case le128::Codec::lz4_block:
        case le128::Codec::deflate_raw: return true;
        default: return false;
    }
}

template<std::size_t N, typename Wide>
std::array<std::uint8_t,N> unpack(const Wide& words) noexcept {
    std::array<std::uint8_t,N> bytes{};
    for (std::size_t i=0; i<N; ++i)
        bytes[i] = static_cast<std::uint8_t>(words[i/4] >> (8*(i%4)));
    return bytes;
}

template<std::size_t N, typename Wide>
void pack(Wide& words, const std::array<std::uint8_t,N>& bytes) noexcept {
    static_assert(N%4==0);
    for (std::size_t i=0; i<N/4; ++i) {
        std::uint32_t v = 0;
        for (std::size_t b=0; b<4; ++b)
            v |= std::uint32_t{bytes[i*4+b]} << (8*b);
        words[i] = v;
    }
}

template<std::size_t L>
struct MediaEdge {
    std::array<std::optional<PhyCommand>,L> take{};
    std::array<std::optional<std::uint8_t>,L> pay{};
};

template<std::size_t L, typename Op, typename Bank, typename Row, typename Col, typename Token, typename Code>
MediaEdge<L> capture_phy(unsigned cmd_valid, unsigned cmd_ready,
    const Op& op, const Bank& bank, const Row& row, const Col& col, const Token& token,
    const Code& write, unsigned cpl_valid, unsigned cpl_ready, const Token& output_token) noexcept {
    MediaEdge<L> r{};
    for (std::size_t lane=0;lane<L;++lane) {
        const unsigned bit=1u<<lane;
        if ((cmd_valid & cmd_ready & bit) != 0)
            r.take[lane] = PhyCommand{static_cast<PhyOp>(op[lane]),bank[lane],row[lane],col[lane],
                                      token[lane],unpack<codeword_size>(write[lane])};
        if ((cpl_valid & cpl_ready & bit) != 0)
            r.pay[lane] = output_token[lane];
    }
    return r;
}

template<std::size_t L, typename Mask, typename Token, typename Code>
void drive_phy(const PhyMedia& media, Mask& ready, Mask& valid, Mask& error, Token& token, Code& code) noexcept {
    unsigned seen_ready=0, offered=0, errors=0;
    for(std::size_t lane=0;lane<L;++lane) {
        if(media.ready(lane)) seen_ready|=1u<<lane;
        const auto r=media.completion(lane);
        if(r) {
            offered|=1u<<lane;
            if(r->media_error) errors|=1u<<lane;
            token[lane]=r->token;
            pack(code[lane],r->read_codeword);
        } else {
            token[lane]=0;
            pack(code[lane],Codeword{});
        }
    }
    ready=static_cast<Mask>(seen_ready);
    valid=static_cast<Mask>(offered);
    error=static_cast<Mask>(errors);
}

template<std::size_t L>
bool pay_phy(PhyMedia& media,const MediaEdge<L>& edge) noexcept {
    bool valid=true;
    for(std::size_t lane=0;lane<L;++lane) {
        if(edge.pay[lane] && !media.pay(lane,*edge.pay[lane])) valid=false;
        if(edge.take[lane] && !media.accept(lane,*edge.take[lane])) valid=false;
    }
    return media.advance() && valid;
}

struct LsuEdge {
    unsigned take=0;
    unsigned pay=0;
    std::array<std::uint8_t,3> tag{};
    std::array<std::uint8_t,3> mask{};
    std::array<std::array<std::uint8_t,32>,3> data{};
};
struct HostEdge {
    bool command_taken=false;
    std::optional<client_api::ManagementReceipt> disposition;
    std::optional<client_api::InitializationReceipt> setup;
    std::optional<client_api::BootReceipt> boot;
    std::optional<client_api::IngestReceipt> ingest;
    std::optional<client_api::PostReceipt> post;
    std::optional<client_api::DetailedCompletion> completion;
};

class Engine {
    VerilatedContext context_;
    VVX_dxa_guarded_sim_top dut_{&context_};
    PhyMedia metadata_{metadata_layout()};
    PhyMedia device_;
    CompletionStore host_memory_;
    client_api::Client client_;
    std::optional<client_api::Command> command_;
    bool command_owed_=false, boot_owed_=false, ingest_owed_=false, post_owed_=false;
    bool model_fault_=false;
    std::uint64_t cycles_=0;
    unsigned paid_lsu_rows_=0;
    LsuEdge lsu_{};
    struct PayloadDebt { std::uint32_t beat; std::uint8_t tag; };
    const std::optional<CodewordUpset> codeword_upset_;
    std::optional<PayloadDebt> payload_debt_;
    unsigned paid_payload_corrections_=0,paid_payload_guard_errors_=0;

    void raw_clock() {
        dut_.clk=1;
        dut_.eval();
        context_.timeInc(1);
        dut_.clk=0;
        dut_.eval();
        context_.timeInc(1);
    }

    void load_payloads(const SimulationInput& input) {
        for(std::size_t job=0;job<input.payloads.size();++job) {
            for(std::size_t offset=0;offset<payload_width;offset+=64) {
                std::array<std::uint8_t,64> raw{};
                std::copy_n(input.payloads[job].data()+offset,64,raw.data());
                pack(dut_.preload_data,raw);
                dut_.eval(); // Combinational stock SECDED; no physical or host edge.
                const bool accepted=device_.preload(payload_base[job]+static_cast<std::uint32_t>(offset),
                                  unpack<codeword_size>(dut_.preload_code));
                if(!accepted) throw std::logic_error("fixed payload aperture rejected its own preload");
            }
        }
    }

    void drive_host() {
        if(!command_) command_=client_.pending_command();
        dut_.command_valid=bool(command_);
        const auto c=command_.value_or(client_api::Command{});
        dut_.command_kind=static_cast<std::uint8_t>(c.kind); dut_.command_token=c.token;
        dut_.command_ticket=c.ticket; dut_.command_epoch=c.epoch; dut_.command_tag=c.tag;
        dut_.command_index=c.seed_index; pack(dut_.command_data,c.seed);
        dut_.disposition_ready=dut_.initialization_ready=dut_.boot_result_ready=1;
        dut_.ingest_result_ready=dut_.post_result_ready=dut_.completion_ready=1;
        dut_.completion_awready=host_memory_.aw_ready();
        dut_.completion_wready=host_memory_.w_ready();
        const auto b=host_memory_.response();
        dut_.completion_bvalid=bool(b);
        dut_.completion_bid=b?b->id:0;
        dut_.completion_bresp=b?b->code:0;
    }

    HostEdge capture_host() const {
        HostEdge e{};
        e.command_taken=dut_.command_valid && dut_.command_ready;
        if(dut_.disposition_valid && dut_.disposition_ready)
            e.disposition=client_api::ManagementReceipt{static_cast<client_api::Disposition>(dut_.disposition_status),
                            static_cast<client_api::CommandKind>(dut_.disposition_kind),dut_.disposition_token};
        if(dut_.initialization_valid && dut_.initialization_ready)
            e.setup=client_api::InitializationReceipt{dut_.initialization_token,dut_.initialization_mask,
                     dut_.initialization_bresp,bool(dut_.initialization_interrupted)};
        if(dut_.boot_result_valid && dut_.boot_result_ready)
            e.boot=client_api::BootReceipt{dut_.boot_result_token,{dut_.boot_result_epoch,dut_.boot_result_status,
                    dut_.boot_result_mask,bool(dut_.boot_result_write_configured),bool(dut_.boot_result_read_configured)}};
        if(dut_.ingest_result_valid && dut_.ingest_result_ready)
            e.ingest=client_api::IngestReceipt{dut_.ingest_result_token,
                {{dut_.ingest_result_ticket,dut_.ingest_result_epoch,dut_.ingest_result_tag},dut_.ingest_result_status,
                  dut_.ingest_result_beats,bool(dut_.ingest_result_stage_paid)}};
        if(dut_.post_result_valid && dut_.post_result_ready)
            e.post=client_api::PostReceipt{dut_.post_result_token,bool(dut_.post_result_high_word),dut_.post_result_bresp};
        if(dut_.completion_valid && dut_.completion_ready)
            e.completion=client_api::DetailedCompletion{
                {{dut_.completion_ticket,dut_.completion_epoch,dut_.completion_tag},bool(dut_.completion_success),
                    dut_.completion_b0,dut_.completion_b1},
                {dut_.service_publish_status,dut_.service_publish_committed_bytes,bool(dut_.service_fetch_valid),
                    dut_.service_fetch_status,dut_.service_fetch_meta_beats,bool(dut_.service_fetch_corrected),
                    bool(dut_.service_child_valid),dut_.service_cta_mask,dut_.service_notified_mask,
                    dut_.service_aggregate_outcome,dut_.service_aggregate_status,dut_.service_codec_status,
                    {dut_.service_bytes[0],dut_.service_bytes[1],dut_.service_bytes[2]},bool(dut_.service_lease_fault)}};
        return e;
    }

    void consume_host(const HostEdge& e) {
        const auto mark=[this](batch::Event v) {
            if(v==batch::Event::unexpected) model_fault_=true;
        };
        if(e.command_taken) {
            if(!command_ || command_owed_) model_fault_=true;
            else {
                mark(client_.accept_capture(*command_));
                command_.reset();
                command_owed_=true;
            }
        }
        if(e.disposition) {
            const auto x=client_.accept_disposition(*e.disposition);
            mark(x);
            if(x!=batch::Event::unexpected) command_owed_=false;
            if(x==batch::Event::advanced) {
                using K=client_api::CommandKind;
                switch(e.disposition->kind) {
                    case K::boot: boot_owed_=true; break;
                    case K::ingest: ingest_owed_=true; break;
                    case K::post_low: case K::post_high: post_owed_=true; break;
                    default: break;
                }
            }
        }
        if(e.setup) {
            const auto x=client_.accept_initialization(*e.setup);
            mark(x);
            if(x!=batch::Event::unexpected) command_owed_=false;
        }
        if(e.boot) {
            const auto x=client_.accept_boot(*e.boot);
            mark(x);
            if(x!=batch::Event::unexpected) boot_owed_=false;
        }
        if(e.ingest) {
            const auto x=client_.accept_ingest(*e.ingest);
            mark(x);
            if(x!=batch::Event::unexpected) ingest_owed_=false;
        }
        if(e.post) {
            const auto x=client_.accept_post(*e.post);
            mark(x);
            if(x!=batch::Event::unexpected) post_owed_=false;
        }
        if(e.completion) mark(client_.accept_completion(*e.completion));
        if(client_.session().phase()==batch::Phase::activation && dut_.metadata_activated)
            mark(client_.observe_activation());
    }

    void observe_payload_read() {
        if(!codeword_upset_)return;
        // A stock guard can sink a foreign echo. Count only a matching
        // complete payment for an earlier accepted READ, not VALID alone.
        if(dut_.payload_guard_pay) {
            if(!payload_debt_ || dut_.payload_guard_rsp_op!=0 ||
               dut_.payload_guard_rsp_tag!=payload_debt_->tag ||
               (dut_.payload_guard_rsp_corrected && dut_.payload_guard_rsp_error)) {
                model_fault_=true;
            } else if(payload_debt_->beat==codeword_upset_->address/64) {
                if(dut_.payload_guard_rsp_corrected)++paid_payload_corrections_;
                if(dut_.payload_guard_rsp_error)++paid_payload_guard_errors_;
            }
            payload_debt_.reset();
        }
        if(dut_.payload_guard_take) {
            if(payload_debt_ || dut_.payload_guard_req_op!=0)model_fault_=true;
            else payload_debt_=PayloadDebt{dut_.payload_guard_req_beat,dut_.payload_guard_req_tag};
        }
    }

    void edge() {
        drive_phy<4>(metadata_,dut_.metadata_phy_cmd_ready,dut_.metadata_phy_cpl_valid,
                     dut_.metadata_phy_cpl_error,dut_.metadata_phy_cpl_token,dut_.metadata_phy_cpl_rcode);
        drive_phy<2>(device_,dut_.device_phy_cmd_ready,dut_.device_phy_cpl_valid,
                     dut_.device_phy_cpl_error,dut_.device_phy_cpl_token,dut_.device_phy_cpl_rcode);
        drive_host();
        dut_.eval();
        const auto metadata=capture_phy<4>(dut_.metadata_phy_cmd_valid,dut_.metadata_phy_cmd_ready,dut_.metadata_phy_cmd_op,
            dut_.metadata_phy_cmd_bank,dut_.metadata_phy_cmd_row,dut_.metadata_phy_cmd_col,dut_.metadata_phy_cmd_token,
            dut_.metadata_phy_cmd_wcode,dut_.metadata_phy_cpl_valid,dut_.metadata_phy_cpl_ready,dut_.metadata_phy_cpl_token);
        const auto payload=capture_phy<2>(dut_.device_phy_cmd_valid,dut_.device_phy_cmd_ready,dut_.device_phy_cmd_op,
            dut_.device_phy_cmd_bank,dut_.device_phy_cmd_row,dut_.device_phy_cmd_col,dut_.device_phy_cmd_token,
            dut_.device_phy_cmd_wcode,dut_.device_phy_cpl_valid,dut_.device_phy_cpl_ready,dut_.device_phy_cpl_token);
        observe_payload_read();
        const auto events=capture_host();
        const bool aw=dut_.completion_awvalid && dut_.completion_awready;
        const bool w=dut_.completion_wvalid && dut_.completion_wready;
        const bool b=dut_.completion_bvalid && dut_.completion_bready;
        const CompletionStore::Address address{dut_.completion_awaddr,dut_.completion_awid,dut_.completion_awlen,
            dut_.completion_awsize,dut_.completion_awburst};
        const CompletionStore::Write write{unpack<64>(dut_.completion_wdata),dut_.completion_wstrb,bool(dut_.completion_wlast)};
        const auto bid=dut_.completion_bid;
        lsu_.take=dut_.lsu_valid & dut_.lsu_ready;
        lsu_.pay=dut_.lsu_rsp_valid & dut_.lsu_rsp_ready;
        for(unsigned c=0;c<3;++c) if(lsu_.pay & (1u<<c)) {
            ++paid_lsu_rows_;
            lsu_.tag[c]=dut_.lsu_rsp_tag[c]; lsu_.mask[c]=dut_.lsu_rsp_mask[c];
            lsu_.data[c]=unpack<32>(dut_.lsu_rsp_data[c]);
        }
        const bool old_fault=dut_.fault;
        raw_clock();
        ++cycles_;

        // Original stable lower outputs were sampled before the edge.
        // Process each independent port even if a different one faults.
        const bool meta_ok=pay_phy(metadata_,metadata);
        const bool data_ok=pay_phy(device_,payload);
        if(!meta_ok || !data_ok) model_fault_=true;
        if(b && !host_memory_.pay(bid)) model_fault_=true;
        if(aw && !host_memory_.accept_address(address)) model_fault_=true;
        if(w && !host_memory_.accept_write(write)) model_fault_=true;
        if(!host_memory_.advance()) model_fault_=true;
        consume_host(events);
        // A permanent bridge park may strand an offer that was never
        // captured. Drop only that software offer; actual accepted command
        // and report debts still have to reach their independent edges.
        if(dut_.tr_parked && !events.command_taken) command_.reset();
        if(old_fault || dut_.fault || model_fault_) {
            model_fault_=true;
            client_.observe_transport_loss();
            dut_.stop_new=1;
        }
    }

    bool quiescent() const noexcept {
        return !command_ && !command_owed_ && !boot_owed_ && !ingest_owed_ && !post_owed_
            && metadata_.idle() && device_.idle() && host_memory_.idle() && !payload_debt_;
    }

    std::optional<std::array<std::uint8_t,32>> read_row(unsigned c, std::uint8_t row, std::uint8_t tag) {
        const unsigned bit=1u<<c;
        dut_.lsu_valid=static_cast<std::uint8_t>(bit); dut_.lsu_row=row; dut_.lsu_tag=tag;
        dut_.lsu_rsp_ready=static_cast<std::uint8_t>(bit);
        bool accepted=false;
        for(unsigned waited=0;waited<128 && cycles_<cycle_limit && !model_fault_;++waited) {
            edge();
            if((lsu_.take & bit)!=0) {
                if(accepted) model_fault_=true;
                accepted=true; dut_.lsu_valid=0;
            }
            if((lsu_.pay & bit)!=0) {
                dut_.lsu_rsp_ready=0;
                if(!accepted || lsu_.tag[c]!=tag || lsu_.mask[c]!=15) {
                    model_fault_=true;
                    return std::nullopt;
                }
                return lsu_.data[c];
            }
        }
        dut_.lsu_valid=dut_.lsu_rsp_ready=0;
        return std::nullopt;
    }

    void copy_real_readback(SimulationResult& r,const std::array<batch::Job,2>& jobs) {
        decltype(r.load) load{};
        // Only expose a complete set of verified readbacks. The original
        // reports are retained separately even if this readout cannot finish.
        for(std::size_t j=0;j<jobs.size();++j) {
            const auto size=std::size_t{jobs[j].descriptor.expected_bytes};
            const auto& report=r.reports[j];
            if (!report || !report->original.success || !report->service.child_valid
                || report->service.aggregate_cta_mask!=selected_mask
                || report->service.aggregate_notified_mask!=selected_mask
                || report->service.committed_bytes[0]!=size || report->service.committed_bytes[1]!=0
                || report->service.committed_bytes[2]!=size) {
                model_fault_=true;
                return;
            }
            const std::size_t end=destination[j]+size;
            if (size==0 || size>max_result_bytes || end>destination_end[j]) {
                model_fault_=true;
                return;
            }
            for(std::size_t c=0;c<selected_ctas.size();++c) {
                auto current=std::size_t{destination[j]};
                auto tag=static_cast<std::uint8_t>(0xc0+max_lsu_rows*(2*j+c));
                Readback bytes{};
                while(current<end) {
                    const auto row=read_row(selected_ctas[c],static_cast<std::uint8_t>(current/lsu_row_bytes),tag++);
                    if (!row) {
                        r.status=model_fault_?SimulationStatus::poisoned:SimulationStatus::cycle_limit;
                        return;
                    }
                    const auto offset=current%lsu_row_bytes;
                    const auto take=std::min(end-current,lsu_row_bytes-offset);
                    std::copy_n(row->data()+offset,take,bytes.bytes.data()+bytes.size);
                    bytes.size+=take;
                    current+=take;
                }
                load[j][c]=bytes;
            }
        }
        r.load=load;
    }

public:
    Engine(std::optional<std::uint32_t> read_error,std::optional<unsigned> completion_error,
           std::optional<CodewordUpset> upset)
        : device_(device_layout(read_error,upset)),host_memory_(completion_error),codeword_upset_(upset) {}

    SimulationResult run(const SimulationInput& input,const std::array<batch::Job,2>& jobs) {
        SimulationResult result{};
        if(!metadata_.good() || !device_.good()
            || client_.prepare(0x3165,jobs).status!=batch::Preparation::ready)
            throw std::logic_error("fixed simulator profile initialization failed");
        dut_.clk=0; dut_.reset=1; dut_.stop_new=0;
        dut_.lsu_valid=dut_.lsu_rsp_ready=dut_.lsu_row=dut_.lsu_tag=0;
        dut_.command_valid=0;
        load_payloads(input);
        for(unsigned i=0;i<4;++i)raw_clock();
        dut_.reset=0;

        result.status=SimulationStatus::cycle_limit;
        while(cycles_<cycle_limit) {
            edge();
            if(!quiescent()) continue;
            if(model_fault_ || client_.protocol_fault()) {
                result.status=SimulationStatus::poisoned;
                break;
            }
            if(client_.session().phase()==batch::Phase::finished || client_.stopped()) {
                const auto& reports=client_.completed();
                result.status=reports[0] && reports[1] && reports[0]->original.success && reports[1]->original.success
                    ? SimulationStatus::complete : SimulationStatus::rejected;
                break;
            }
        }
        result.reports=client_.completed();
        result.ingress=client_.session().staged();
        if(result.status==SimulationStatus::complete)copy_real_readback(result,jobs);
        if(model_fault_)result.status=SimulationStatus::poisoned;
        result.cycles=cycles_;
        result.metadata=metadata_.stats();
        result.device=device_.stats();
        result.paid_completion_writes=host_memory_.paid();
        result.paid_injected_completion_errors=host_memory_.paid_injected_errors();
        result.paid_lsu_rows=paid_lsu_rows_;
        result.paid_payload_corrections=paid_payload_corrections_;
        result.paid_payload_guard_errors=paid_payload_guard_errors_;
        result.staged_tail=dut_.staged_tail; result.qualified_tail=dut_.qualified_tail;
        result.retired_tail=dut_.retired_tail; result.live_slots=dut_.slot_live;
        dut_.final();
        return result;
    }
};

} // namespace

SimulationResult simulate_guarded(const SimulationInput& input) {
    const auto allowed_beat=[](std::uint32_t address) {
        return address%64==0 && std::any_of(payload_base.begin(),payload_base.end(),
            [address](auto base){return address>=base && address-base<payload_width;});
    };
    const auto& upset=input.model_codeword_upset;
    if((input.model_completion_error && (input.model_read_error || upset ||
                                         *input.model_completion_error==0 || *input.model_completion_error>4))
       || (input.model_read_error && (upset || !allowed_beat(*input.model_read_error)))
       || (upset && (!allowed_beat(upset->address) || (upset->bit_count!=1 && upset->bit_count!=2)))) {
        SimulationResult invalid{};
        invalid.status=SimulationStatus::malformed_input;
        return invalid;
    }
    std::array<batch::Job,2> jobs{};
    for(std::size_t i=0;i<jobs.size();++i) {
        auto& job=jobs[i];
        if(le128::decode(input.records[i],job.descriptor)!=le128::WireStatus::ok
            || !profile_accepts(job.descriptor)) {
            SimulationResult invalid{};
            invalid.status=SimulationStatus::malformed_input;
            return invalid;
        }
        job.epoch=0x124u+static_cast<std::uint32_t>(i);
        job.tag=0xa7;
    }
    return Engine{input.model_read_error,input.model_completion_error,upset}.run(input,jobs);
}

} // namespace vortex::dxa::sim
