// SPDX-License-Identifier: Apache-2.0
// Native oracle for a real one-way/eight-row clean permission directory.
// The driver supplies only commands and result READY. The optional fault
// modes expect an independently compiled read-path control, never a fake
// ECC flag, a fixture write to stock RAM, or a forced publication.
#include "Vtb_l2_clean_paired_permission_dir_top.h"
#include "p2_golden_ref.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Word = std::uint64_t;
constexpr unsigned Sets = 8, Hold = 8, Never = std::numeric_limits<unsigned>::max();
constexpr Word A = 0x2000, U = A + 64, Collision = 0x2400;
constexpr unsigned Part = 1;
constexpr unsigned GetS = 0, PutS = 1, Inspect = 2;
constexpr unsigned Applied = 0, Already = 1, Bad = 2, NoVacancy = 3, NoLine = 4, WrongPart = 5,
                   NotReader = 6, Correctable = 7, Uncorrectable = 8, Integrity = 9,
                   Unverified = 10, Inspected = 11;

constexpr unsigned set_of(Word address) { return unsigned((address >> 7) & (Sets - 1)); }
constexpr unsigned half_mask(Word address) { return 1u << ((address >> 6) & 1u); }
constexpr Word row(Word address,unsigned partition,unsigned lower,unsigned upper) {
    if (!(lower | upper)) return 0;
    return ((address >> 7) << 9) | (Word(partition) << 6) |
           (Word(upper != 0) << 5) | (Word(lower != 0) << 4) | (Word(upper) << 2) | lower;
}
constexpr Word Low = row(A,Part,1,0), Both = row(A,Part,1,2), Upper = row(A,Part,0,2);
constexpr Word ImpossibleRow = 0x8050;
static_assert(Low==0x8051 && Both==0x8079 && Upper==0x8068);
static_assert(set_of(A)==0 && set_of(U)==0 && set_of(Collision)==0 && (A>>7)!=(Collision>>7));

struct Codeword {
    Word bits = 0;
    unsigned parity = 0;
    bool operator==(const Codeword& b) const { return bits==b.bits && parity==b.parity; }
};
Codeword encode(Word data) { return {data,p2_ref::hsiao_parity(data)}; }
template<class V> Codeword unpack(const V& value) {
    return {Word(value[0]) | (Word(value[1]) << 32),unsigned(value[2])};
}
bool canonical(Word data) {
    if (!data) return true;
    const unsigned lower = unsigned(data & 3), upper = unsigned((data >> 2) & 3);
    const unsigned live = unsigned((data >> 4) & 3);
    return (data >> 50)==0 && live!=0 && live==(unsigned(lower!=0) | (unsigned(upper!=0)<<1));
}

enum class Mode { Nominal, LookupCe, LookupUe, LookupShape, VerifyCe };
enum class Stage { New, Intake, LookupRead, LookupDecode, LookupResult, EncodeInput, EncodeResult,
                   Write, VerifyRead, VerifyDecode, VerifyResult, Paid };

struct Packet {
    unsigned op, id;
    Word addr;
    unsigned partition, reader, mask;
    bool operator==(const Packet& b) const {
        return op==b.op && id==b.id && addr==b.addr && partition==b.partition &&
               reader==b.reader && mask==b.mask;
    }
};
struct Reply {
    Packet echo;
    unsigned status, way, fault_way, syndrome;
    bool way_valid, verified, fault, ce, ue;
    Word before, after;
    bool operator==(const Reply& b) const {
        return echo==b.echo && status==b.status && way==b.way && fault_way==b.fault_way && syndrome==b.syndrome &&
               way_valid==b.way_valid && verified==b.verified && fault==b.fault && ce==b.ce && ue==b.ue &&
               before==b.before && after==b.after;
    }
};
struct Trial {
    const char* label;
    Packet command;
    unsigned status;
    Word before, after;
    Stage stage = Stage::New;
    unsigned since = Never, exposed = Never, paid = Never, blocked = 0, held = 0;
    std::optional<Reply> snapshot;

    bool write_expected() const { return status==Applied || status==Unverified; }
    bool slot_expected() const { return status==Applied || status==Already || status==Inspected; }
    bool fault_expected() const { return status>=Correctable && status<=Unverified; }
    bool park_expected() const { return status==Uncorrectable || status==Integrity || status==Unverified; }
};

struct Counters {
    unsigned cycles=0, checks=0, requested=0, paid=0, init_writes=0, lookups=0, verify_reads=0, encodes=0,
             writes=0, decode_results=0, bad_input=0, ce=0, ue=0, malformed_rows=0, hold_samples=0;
    std::array<unsigned,12> status{};
};

class Bench {
public:
    explicit Bench(VerilatedContext& ctx,Mode mode) : d_(&ctx), mode_(mode) {
        d_.clk=0;d_.reset=1;d_.rsp_ready=0;
        need(encode(0)==Codeword{} && encode(Low)==Codeword{0x8051,0x78} &&
             encode(Both)==Codeword{0x8079,0xd8} && encode(Upper)==Codeword{0x8068,0x9c} &&
             encode(ImpossibleRow)==Codeword{0x8050,0x7f} && !canonical(ImpossibleRow),
             "independent Hsiao/parity or packed-row anchor changed");
        for(unsigned i=0;i<4;++i)tick();
        d_.reset=0;drive();d_.eval();
    }

    void run();

private:
    Vtb_l2_clean_paired_permission_dir_top d_;
    Mode mode_;
    Counters n_{};
    std::array<std::optional<Codeword>,Sets> rows_{};
    std::deque<Trial> trials_;
    Trial* offer_ = nullptr;
    Trial* pending_ = nullptr;
    unsigned init_mask_=0, next_id_=0x48, refused_through_old_pay_=0, upper_after_lower_release_=0;
    unsigned first_write_at_=Never, first_verify_at_=Never, first_public_at_=Never;

    void need(bool okay,const char* message) {
        ++n_.checks;
        if(!okay)throw std::runtime_error("c"+std::to_string(n_.cycles)+" "+
            (pending_?pending_->label:offer_?offer_->label:"idle/init")+": "+message);
    }
    void advance(Trial& t,Stage old,Stage next,const char* why) {
        need(t.stage==old && t.since<n_.cycles,why);
        t.stage=next;t.since=n_.cycles;
    }
    Trial& active() {
        need(pending_!=nullptr,"actual SRAM/ECC/result activity had no accepted command");
        return *pending_;
    }
    Packet input() const {
        return {d_.cmd_op,d_.cmd_id,d_.cmd_addr,d_.cmd_partition,d_.cmd_requester,d_.cmd_sector_mask};
    }
    Reply output() const {
        return {{d_.rsp_op,d_.rsp_id,d_.rsp_addr,d_.rsp_partition,d_.rsp_requester,d_.rsp_sector_mask},
            d_.rsp_status,d_.rsp_way,d_.rsp_fault_way,d_.rsp_ecc_syndrome,
            bool(d_.rsp_way_valid),bool(d_.rsp_commit_verified),bool(d_.rsp_fault_valid),
            bool(d_.rsp_ecc_ce),bool(d_.rsp_ecc_ue),d_.rsp_before_row,d_.rsp_after_row};
    }
    void drive() {
        const Packet p=offer_?offer_->command:Packet{};
        d_.cmd_valid=offer_!=nullptr;
        d_.cmd_op=p.op;d_.cmd_id=p.id;d_.cmd_addr=p.addr;d_.cmd_partition=p.partition;
        d_.cmd_requester=p.reader;d_.cmd_sector_mask=p.mask;
    }
    void check_rows() {
        for(unsigned set=0;set<Sets;++set)if(rows_[set]) {
            need(unpack(d_.actual_ram_rows[set])==*rows_[set],
                 "actual stored 72-bit row changed outside witnessed physical write");
        }
    }
    void tick();
    void read_edges();
    void encoder_edges();
    void write_edges();
    void result_edges();
    Codeword effective_code(Codeword raw,bool verify) const {
        if(mode_==Mode::LookupCe && !verify) raw.bits^=1;
        if(mode_==Mode::LookupUe && !verify) raw.bits^=3;
        if(mode_==Mode::LookupShape && !verify) raw=encode(ImpossibleRow);
        if(mode_==Mode::VerifyCe && verify) raw.bits^=1;
        return raw;
    }
    Trial& present(const char* label,unsigned op,Word address,unsigned who,unsigned status,
                   Word before,Word after,unsigned partition=Part,unsigned mask=Never) {
        need(!offer_ && next_id_<256,"fixture attempted to overwrite a held request");
        trials_.push_back(Trial{label,{op,next_id_++,address,partition,who,mask==Never?half_mask(address):mask},
                               status,before,after,Stage::New,Never,Never,Never,0,0,std::nullopt});
        offer_=&trials_.back();drive();d_.eval();return *offer_;
    }
    template<class Cond> void until(Cond ready,const char* reason) {
        for(unsigned i=0;i<100&&!ready();++i)tick();
        need(ready(),reason);
    }
    void take(Trial& t,unsigned hold=2) {
        until([&]{return t.exposed!=Never;},"actual typed terminal never exposed");
        for(unsigned i=0;i<hold;++i) {
            need(t.snapshot&&d_.rsp_valid&&!d_.rsp_ready&&!d_.cmd_ready&&pending_==&t,
                 "held original result was lost before its actual public payment");
            tick();
        }
        need(t.paid==Never&&!d_.rsp_ready,"fixture attempted to repay an old result");
        d_.rsp_ready=1;d_.eval();tick();d_.rsp_ready=0;d_.eval();
        need(t.paid!=Never&&!pending_&&!d_.rsp_valid,"actual response acceptance did not settle the same terminal");
    }
    void native_good();
    void native_fault();
};

void Bench::read_edges() {
    need(bool(d_.actual_ram_read)==bool(d_.actual_lookup_read||d_.actual_verify_read) &&
         !(d_.actual_lookup_read&&d_.actual_verify_read) && !(d_.actual_ram_read&&d_.actual_ram_write),
         "actual RAM read is not exclusively one classified lookup or verify");
    if(d_.actual_ram_read) {
        auto& t=active();
        const bool verify=d_.actual_verify_read;
        const auto set=set_of(t.command.addr);
        need(d_.init_done&&d_.actual_ram_raddr==set&&rows_[set].has_value()&&
             (verify?t.write_expected():t.status!=Bad),
             "physical read renamed an owned row, skipped init, or escaped command validation");
        need(rows_[set]->bits==(verify?t.after:t.before),"actual addressed raw row does not carry the expected prior data");
        if(verify) {
            advance(t,Stage::Write,Stage::VerifyRead,"same-way verification read lacked earlier paid physical write");
            ++n_.verify_reads;
        } else {
            advance(t,Stage::Intake,Stage::LookupRead,"lookup read did not follow prior actual command intake");
            ++n_.lookups;
        }
    }
    if(d_.actual_decoder_input_valid) {
        auto& t=active();
        const bool verify=t.stage==Stage::VerifyRead;
        const auto raw=*rows_[set_of(t.command.addr)];
        need(unpack(d_.actual_ram_rcode)==raw && unpack(d_.actual_decoder_input_code)==effective_code(raw,verify),
             "actual registered SRAM return or exact controlled decoder input was substituted");
        advance(t,verify?Stage::VerifyRead:Stage::LookupRead,
                verify?Stage::VerifyDecode:Stage::LookupDecode,
                "codec input lacked a distinct preceding physical RAM read");
    }
    if(d_.actual_decoder_output_valid) {
        auto& t=active();
        const bool verify=t.stage==Stage::VerifyDecode;
        const auto raw=*rows_[set_of(t.command.addr)];
        const auto expected=effective_code(raw,verify);
        const auto golden=p2_ref::hsiao_decode(expected.bits,static_cast<std::uint8_t>(expected.parity));
        need(bool(d_.actual_decoder_ce)==golden.ce && bool(d_.actual_decoder_ue)==golden.ue &&
             d_.actual_decoder_syndrome==golden.syndrome &&
             (golden.ue || d_.actual_decoder_output_row==golden.corrected_data) &&
             bool(d_.actual_decoder_row_canonical)==(!golden.ue&&canonical(golden.corrected_data)),
             "actual Hsiao decode, syndrome or independent row canonicality differs from real input");
        if(verify) {
            need(bool(d_.actual_verify_exact)==(t.status==Applied),
                 "physical write ownership was incorrectly verified (or a true clean same-way re-read refused)");
        }
        n_.ce+=unsigned(golden.ce);n_.ue+=unsigned(golden.ue);
        n_.malformed_rows+=unsigned(!golden.ce&&!golden.ue&&!canonical(golden.corrected_data));
        ++n_.decode_results;
        advance(t,verify?Stage::VerifyDecode:Stage::LookupDecode,
                verify?Stage::VerifyResult:Stage::LookupResult,
                "decoder output did not follow the accepted actual encoded input");
        if(verify&&first_verify_at_==Never)first_verify_at_=n_.cycles;
    }
}

void Bench::encoder_edges() {
    if(d_.actual_encoder_input_valid) {
        auto& t=active();
        need(t.write_expected()&&d_.actual_encoder_input_row==t.after,
             "prepared permission row aliased the selected half, sibling, tag or partition");
        advance(t,Stage::LookupResult,Stage::EncodeInput,"prepared write lacked earlier decoded ownership");
        ++n_.encodes;
    }
    if(d_.actual_encoder_output_valid) {
        auto& t=active();
        need(t.write_expected()&&unpack(d_.actual_encoder_output_code)==encode(t.after),
             "actual encoder output does not match complete independently checked 72-bit row");
        advance(t,Stage::EncodeInput,Stage::EncodeResult,"real encoded write was not born after prepared input");
    }
}

void Bench::write_edges() {
    if(d_.actual_init) {
        const unsigned set=d_.actual_ram_waddr;
        need(!d_.init_done&&!d_.cmd_ready&&!d_.rsp_valid&&!d_.actual_ram_read&&d_.actual_ram_write&&
             set==n_.init_writes&&set<Sets&&!rows_[set]&&unpack(d_.actual_ram_wcode)==Codeword{},
             "cold init omitted, duplicated or corrupted a real whole-row zero write");
        rows_[set]=Codeword{};init_mask_|=1u<<set;++n_.init_writes;
        return;
    }
    if(!d_.actual_ram_write)return;
    auto& t=active();
    const unsigned set=set_of(t.command.addr);
    need(d_.init_done&&t.write_expected()&&!d_.rsp_valid&&d_.actual_ram_waddr==set&&
         rows_[set].has_value()&&*rows_[set]==encode(t.before)&&unpack(d_.actual_ram_wcode)==encode(t.after),
         "actual write changed the wrong metadata row or occurred without qualifying ownership/complete codeword");
    advance(t,Stage::EncodeResult,Stage::Write,"physical write preceded exact registered encoder result");
    rows_[set]=encode(t.after);++n_.writes;
    if(first_write_at_==Never)first_write_at_=n_.cycles;
}

void Bench::result_edges() {
    if(!d_.rsp_valid) {
        need(!pending_||!pending_->snapshot,"previously exposed terminal was withdrawn while still unpaid");
        return;
    }
    auto& t=active();
    const Stage ready=t.status==Bad?Stage::Intake:t.write_expected()?Stage::VerifyResult:Stage::LookupResult;
    const bool ce=t.status==Correctable||t.status==Unverified, ue=t.status==Uncorrectable;
    const unsigned syndrome=ce?0x07u:ue?0x0cu:0u;
    const Reply expected={t.command,t.status,0,0,syndrome,t.slot_expected(),t.status==Applied,
         t.fault_expected(),ce,ue,t.slot_expected()?t.before:0,t.slot_expected()?t.after:0};
    const auto actual=output();
    need(!d_.cmd_ready&&!d_.actual_ram_write&&t.stage==ready&&t.since<n_.cycles,
         "terminal was exposed before the actual required read/verified write or overlapped another capability");
    need(actual==expected&&bool(d_.parked)==t.park_expected(),
         "whole held terminal lost its identity/status/rows/verified authority or actual ECC classification");
    if(t.snapshot)need(actual==*t.snapshot,"complete terminal changed while previously held");
    else {
        t.snapshot=actual;t.exposed=n_.cycles;
        if(first_public_at_==Never)first_public_at_=n_.cycles;
    }
    if(d_.rsp_ready) {
        need(t.exposed<n_.cycles&&t.paid==Never&&t.held!=0,
             "public pay was not the older actually observed terminal or attempted to repay it");
        t.paid=n_.cycles;t.stage=Stage::Paid;t.snapshot.reset();
        ++n_.paid;++n_.status[t.status];pending_=nullptr;
    } else {++t.held;++n_.hold_samples;}
}

void Bench::tick() {
    d_.clk=0;drive();d_.eval();
    if(!d_.reset) {
        need(n_.cycles<600&&d_.configuration_ok&&bool(d_.init_done)==(init_mask_==255)&&
             bool(d_.busy)==(!d_.init_done||pending_!=nullptr),
             "wrong real directory profile or unexpected pre-init/owner lifetime");
        check_rows();
        if(offer_) {
            need(d_.cmd_valid&&input()==offer_->command,"offered original typed request did not remain immutable");
            if(d_.cmd_ready) {
                need(!pending_&&d_.init_done&&!d_.parked&&!d_.rsp_valid,
                     "fresh command captured before actual init or while older terminal owned the controller");
                pending_=offer_;offer_=nullptr;pending_->stage=Stage::Intake;pending_->since=n_.cycles;
                ++n_.requested;n_.bad_input+=unsigned(pending_->status==Bad);
            } else ++offer_->blocked;
        } else {
            need(!d_.cmd_valid,"unexpected public request without fixture ownership");
        }
        read_edges();encoder_edges();write_edges();result_edges();
    }
    d_.clk=1;d_.eval();++n_.cycles;
    d_.clk=0;drive();d_.eval();
    if(!d_.reset)check_rows(); // Must observe the newly stored raw codeword after the actual rising edge.
}

void Bench::native_good() {
    auto& low=present("lower clean permission after real cold init",GetS,A,0,Applied,0,Low);
    until([&]{return low.exposed!=Never;},"first exact held applied result never appeared");
    need(low.blocked==Sets&&n_.init_writes==Sets&&init_mask_==255&&
         unpack(d_.actual_ram_rows[0])==encode(Low),"first original offer did not wait for full physical initialization");
    auto& upper=present("independent upper member waits for older public pay",GetS,U,1,Applied,Low,Both);
    take(low,Hold);
    need(upper.stage==Stage::New&&upper.blocked==Hold+1&&offer_==&upper&&n_.requested==1,
         "same physical row's second immutable command escaped old public payment edge");
    refused_through_old_pay_=upper.blocked;
    take(upper);
    need(low.paid<upper.exposed&&unpack(d_.actual_ram_rows[0])==encode(Both),
         "true same-line upper write failed to preserve the already acquired lower member");

    take(present("inspect both real reader sets without a mutation",Inspect,U,1,Inspected,Both,Both));
    take(present("duplicate lower acquisition carries only the exact unchanged row",GetS,A,0,Already,Both,Both));
    auto& wrong=present("lower owner cannot remove a different upper reader",PutS,U,0,NotReader,Both,Both);
    take(wrong,Hold);
    need(unpack(d_.actual_ram_rows[0])==encode(Both),
         "wrong-half nonreader obtained authority or changed the physical paired row");
    take(present("same full tag but foreign partition is not a new slot",GetS,U,1,WrongPart,Both,Both,6));
    take(present("no vacancy for distinct-tag lower request at occupied same row",GetS,Collision,0,NoVacancy,Both,Both));
    take(present("no-line release at exact other tag",PutS,Collision,0,NoLine,Both,Both));
    take(present("bad dual-sector command before RAM read",GetS,A,0,Bad,Both,Both,Part,3));
    take(present("bad exact exclusive window end before RAM read",GetS,0x3000,0,Bad,Both,Both));

    take(present("true last-lower release leaves upper member in the same complete row",PutS,A,0,Applied,Both,Upper));
    need(unpack(d_.actual_ram_rows[0])==encode(Upper),"selected lower removal cleared or rewrote the upper permission");
    take(present("actual lower-absent upper inspection reads exact unchanged row",Inspect,U,1,Inspected,Upper,Upper));
    ++upper_after_lower_release_;
    take(present("repeated lower release cannot fall back to live upper",PutS,A,0,NotReader,Upper,Upper));
    take(present("true last-upper release removes tag and partition from physical RAM",PutS,U,1,Applied,Upper,0));
    need(unpack(d_.actual_ram_rows[0])==Codeword{},"last reader removal left a stale ECC-protected tag/partition");
    take(present("vacant row is not retained authority for an old upper inspection",Inspect,U,1,NoLine,0,0));

    const Word rebound=row(Collision,Part,1,0);
    take(present("vacant row can now hold the different same-index full tag",GetS,Collision,0,Applied,0,rebound));
    take(present("separate new full tag releases without stale predecessor bits",PutS,Collision,0,Applied,rebound,0));
    need(unpack(d_.actual_ram_rows[0])==Codeword{} && !d_.parked && d_.cmd_ready &&
         n_.requested==17&&n_.paid==17&&n_.lookups==15&&n_.writes==6&&n_.verify_reads==6&&n_.encodes==6&&
         n_.status[Applied]==6&&n_.status[Already]==1&&n_.status[Bad]==2&&n_.status[NoVacancy]==1&&
         n_.status[NoLine]==2&&n_.status[WrongPart]==1&&n_.status[NotReader]==2&&n_.status[Inspected]==2&&
         !n_.ce&&!n_.ue&&!n_.malformed_rows&&first_write_at_<first_verify_at_&&first_verify_at_<first_public_at_,
         "real paired authority chronology or coverage ledger did not reconcile");
}

void Bench::native_fault() {
    const auto status=mode_==Mode::LookupCe?Correctable:mode_==Mode::LookupUe?Uncorrectable:
                      mode_==Mode::LookupShape?Integrity:Unverified;
    const bool verify=mode_==Mode::VerifyCe, ce=mode_==Mode::LookupCe||verify, ue=mode_==Mode::LookupUe;
    auto& first=present("exact controlled native encoded return",GetS,A,0,status,0,verify?Low:0);
    take(first,Hold);
    need(unpack(d_.actual_ram_rows[0])==(verify?encode(Low):Codeword{})&&
         n_.requested==1&&n_.paid==1&&n_.status[status]==1&&n_.lookups==1&&n_.writes==unsigned(verify)&&
         n_.verify_reads==unsigned(verify)&&n_.encodes==unsigned(verify)&&n_.ce==unsigned(ce)&&n_.ue==unsigned(ue)&&
         n_.malformed_rows==unsigned(mode_==Mode::LookupShape)&&
         (verify?(first_write_at_<first_verify_at_&&first_verify_at_<first_public_at_):first_write_at_==Never),
         "fault receipt conferred permission, moved the physical row twice, or omitted the true prior raw read/write");
    need(bool(d_.parked)==first.park_expected()&&bool(d_.cmd_ready)==!first.park_expected(),
         "terminal classification changed cold reuse versus sticky integrity park");
    if(first.park_expected()) {
        auto& retry=present("park denies immutable next legitimate permission request",GetS,U,1,Applied,0,Upper);
        for(unsigned i=0;i<Hold;++i) {
            need(!d_.cmd_ready&&!d_.rsp_valid&&d_.parked&&retry.stage==Stage::New,
                 "after paying a parked receipt, a later request acquired new authority");
            tick();
        }
        need(offer_==&retry&&!pending_&&retry.blocked==Hold&&n_.requested==1&&n_.paid==1,
             "park failed to preserve the held legitimate request without a new payment");
    }
}

void Bench::run() {
    if(mode_==Mode::Nominal)native_good();else native_fault();
    need(init_mask_==255&&n_.init_writes==Sets&&n_.decode_results==n_.lookups+n_.verify_reads&&
         !pending_&&bool(offer_)==bool(d_.parked),"final physical initialization or separately paid result was not completed");
    const char* suffix=mode_==Mode::Nominal?"nominal":mode_==Mode::LookupCe?"lookup_ce":
        mode_==Mode::LookupUe?"lookup_ue":mode_==Mode::LookupShape?"lookup_shape":"verify_ce";
    const auto visible_at=[](unsigned n){return n==Never?0u:n;};
    std::cout<<"PASS l2_clean_paired_permission_dir_"<<suffix
             <<" checks="<<n_.checks<<" cycles="<<n_.cycles<<" init_writes="<<n_.init_writes<<" init_mask="<<init_mask_
             <<" cmd="<<n_.requested<<" rsp="<<n_.paid<<" lookup_read="<<n_.lookups<<" verify_read="<<n_.verify_reads
             <<" codec_results="<<n_.decode_results<<" encode="<<n_.encodes<<" commit_write="<<n_.writes
             <<" applied="<<n_.status[Applied]<<" unchanged="<<n_.status[Already]<<" bad_command="<<n_.status[Bad]
             <<" no_vacancy="<<n_.status[NoVacancy]<<" no_line="<<n_.status[NoLine]
             <<" partition_conflict="<<n_.status[WrongPart]<<" not_reader="<<n_.status[NotReader]
             <<" ce_denied="<<n_.status[Correctable]<<" ue_park="<<n_.status[Uncorrectable]
             <<" integrity_park="<<n_.status[Integrity]<<" unverified_park="<<n_.status[Unverified]
             <<" inspected="<<n_.status[Inspected]<<" ce="<<n_.ce<<" ue="<<n_.ue<<" malformed_row="<<n_.malformed_rows
             <<" held_samples="<<n_.hold_samples<<" later_held_through_old_pay="<<refused_through_old_pay_
             <<" upper_after_last_lower="<<upper_after_lower_release_<<" parked="<<unsigned(d_.parked)
             <<" first_actual_write_at="<<visible_at(first_write_at_)<<" first_actual_verify_at="<<visible_at(first_verify_at_)
             <<" first_public_at="<<visible_at(first_public_at_)
             <<" final_physical_payload="<<unpack(d_.actual_ram_rows[0]).bits
             <<" final_physical_parity="<<unpack(d_.actual_ram_rows[0]).parity<<'\n';
    d_.final();
}
} // namespace

int main(int argc,char** argv) {
    Mode mode=Mode::Nominal;
    if(argc==2) {
        const std::string arg=argv[1];
        if(arg=="--lookup-ce")mode=Mode::LookupCe;
        else if(arg=="--lookup-ue")mode=Mode::LookupUe;
        else if(arg=="--lookup-shape")mode=Mode::LookupShape;
        else if(arg=="--verify-ce")mode=Mode::VerifyCe;
        else {std::cerr<<"unknown paired directory oracle mode "<<arg<<'\n';return 2;}
    } else if(argc!=1)return 2;
    try {
        VerilatedContext context;context.commandArgs(argc,argv);
        Bench bench(context,mode);bench.run();return 0;
    } catch(const std::exception& e) {
        std::cerr<<"FAIL l2_clean_paired_permission_dir "<<e.what()<<'\n';
        return 1;
    }
}
