#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Source-bound mounted DV for one owned clean paired-SRAM demand repair."""
import hashlib
import json
import os
from pathlib import Path
import sys

SOURCE = "tb_p2_clean_paired_sram_empty_way_top.cpp"
SOURCE_SHA = "6fd904a9e5fac6bbc99cf8367c45fb11fc5a820327f180a7297867f4f621d0b2"
SOURCE_GIT = "34073caed0bb5ad3da7efefb7b1c186beaa92948"
OUTPUT = "tb_p2_clean_paired_sram_demand_repair_top.cpp"


def hashes(data):
    return (hashlib.sha256(data).hexdigest(),
            hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest())


def project(data):
    if hashes(data) != (SOURCE_SHA, SOURCE_GIT):
        raise ValueError("not the exact corrected P141 mounted fixture")
    value = data.decode("utf-8")
    edits = []

    def edit(old, new, count=1):
        nonlocal value
        if not old or not new or value.count(old) != count:
            raise ValueError("lost exact source anchor " + repr(old[:95]))
        value = value.replace(old, new)
        edits.append((new, old, count))

    edit("""// Two distinct same-set clean lines coexist through the real P2 mesh, stock
// order, P132 ECC directory and actual paired data SRAM; only cold fills
// use the modeled RS backing. The same test must fail on frozen fixed way.""",
         """// Retain the P141 same-set A/B placement proof. A test-only cold upper install
// stores one bad bit in its real SRAM row. A later stock read repairs that
// owned word before paying; the next read needs neither repair nor backing.""")
    edit("Vtb_p2_clean_paired_sram_empty_way_top",
         "Vtb_p2_clean_paired_sram_demand_repair_top", 2)
    edit("constexpr unsigned CrossId = 0xad;",
         """constexpr unsigned CrossId = 0xad, CorrectId = 0xb2, RepeatId = 0xb4;
constexpr unsigned FaultWord = 2, FaultWordMask = 1u << FaultWord;
constexpr unsigned FaultCodeByte = 9 * FaultWord;
constexpr Byte FaultFlip = 0x80; // SRAM codeword bit 151, not an RS/PHY fault.""")
    edit("template <size_t N, class V> std::array<std::uint32_t, N> words(const V& v) {",
         """Code bad_upper_code(const Beat& data) {
    auto code=sram_code(data);
    code[FaultCodeByte]^=FaultFlip;
    return code;
}

template <size_t N, class V> std::array<std::uint32_t, N> words(const V& v) {""")
    edit("BankReq, BankAck, EndpointRsp, StorageRsp, DirCmd, LookupRead, LookupInput, LookupResult,",
         "BankReq, BankAck, DecodeBank, RepairWrite, RepairAck, EndpointRsp, StorageRsp, DirCmd,\n"
         "    LookupRead, LookupInput, LookupResult,")
    edit("unsigned phy_observed_lane=None, phy_observed_col=None;",
         """unsigned phy_observed_lane=None, phy_observed_col=None;
    unsigned decoded_ce_mask=0, decoded_ue_mask=0, repair_mask=0, repair_row=None;""")
    edit("    bool external_read() const { return kind==Kind::Fill; }",
         """    bool external_read() const { return kind==Kind::Fill; }
    bool fault_seed() const { return core==0&&addr==U&&packet_id==CrossId&&kind==Kind::Fill; }
    bool repaired_demand() const { return core==0&&addr==U&&packet_id==CorrectId&&kind==Kind::Hit; }
    bool repeated_demand() const { return core==0&&addr==U&&packet_id==RepeatId&&kind==Kind::Hit; }
    Code resident_code() const {
        return (fault_seed()||repaired_demand())?bad_upper_code(backing):sram_code(backing);
    }""")
    edit("unsigned bank_write=0, bank_read=0, bank_ack=0, refresh_mask=0;",
         """unsigned bank_write=0, bank_read=0, bank_ack=0, refresh_mask=0;
    unsigned fault_install=0, demand_decode=0, repair_writes=0, repair_acks=0;
    unsigned typed_ce=0, public_ce=0;""")
    edit("std::array<Trial*,Ports> offers_{},core_owned_{},slice_owned_{},awaiting_bank_{};",
         "std::array<Trial*,Ports> offers_{},core_owned_{},slice_owned_{},awaiting_bank_{},awaiting_repair_{};")
    edit("""        if(bit(d_.endpoint_rsp_valid&d_.endpoint_rsp_ready,s)) {
            auto& t=slice(s);
            need(d_.endpoint_rsp_status[s]==t.endpoint_status()&&""",
         """        if(bit(d_.endpoint_rsp_valid,s)) {
            auto& t=slice(s);
            if(t.repaired_demand()) {
                need(prior(t,DecodeBank)&&t.decoded_ce_mask==FaultWordMask&&!t.decoded_ue_mask&&
                     d_.endpoint_rsp_status[s]==EndpointHit,
                     "selected corrected endpoint offer did not follow a genuine owned data CE");
                need(prior(t,RepairAck),
                     "actual selected corrected READ_HIT offered before matching local scrub ACK");
            }
        }
        if(bit(d_.endpoint_rsp_valid&d_.endpoint_rsp_ready,s)) {
            auto& t=slice(s);
            need(d_.endpoint_rsp_status[s]==t.endpoint_status()&&""")
    edit("""                 !bit(d_.storage_rsp_dirty|d_.storage_rsp_ecc_ce|d_.storage_rsp_ecc_ue,s)&&
                 unpack<64>(d_.storage_rsp_data[s])==t.expected_data(),
                 "typed storage returned wrong original identity/status or fabricated SRAM ECC");
            if(bit(d_.storage_rsp_ready,s)) { mark(t,StorageRsp); ++n_.storage_results; }""",
         """                 !bit(d_.storage_rsp_dirty|d_.storage_rsp_ecc_ue,s)&&
                 bit(d_.storage_rsp_ecc_ce,s)==t.repaired_demand()&&
                 (!t.repaired_demand()||prior(t,RepairAck))&&
                 unpack<64>(d_.storage_rsp_data[s])==t.expected_data(),
                 "typed storage returned wrong identity/data or detached genuine SRAM CE from paid repair");
            if(bit(d_.storage_rsp_ready,s)) {
                mark(t,StorageRsp);++n_.storage_results;
                n_.typed_ce+=unsigned(bit(d_.storage_rsp_ecc_ce,s));
            }""")
    edit("""        auto* t=awaiting_bank_[s];
        need(d_.bank_rsp_valid[s]==(t?(1u<<bank(t->addr)):0u),
             "actual stock bank response did not acknowledge precisely the earlier bank");
        if(t) {
            const unsigned b=bank(t->addr);
            need(t->time[BankReq]+1==n_.cycles&&bool(bit(d_.bank_rsp_was_write[s],b))==(t->kind==Kind::Fill)&&
                 !d_.bank_rsp_was_scrub[s]&&d_.bank_rsp_set[s][b]==set(t->addr)&&
                 d_.bank_rsp_way[s][b]==t->bank_observed_way&&
                 t->bank_observed_way==encoded_way(t->addr)&&t->bank_observed_row==bank_row(t->addr)&&
                 (t->kind==Kind::Fill||unpack<72>(d_.bank_rsp_rdata_cw[s][b])==sram_code(t->backing)),
                 "actual widened bank response changed the selected way/type or clean read codeword");
            mark(*t,BankAck);
            awaiting_bank_[s]=nullptr;
            ++n_.bank_ack;
        }
        if(!d_.bank_req_valid[s]) {
            need(!bit(d_.commit_fire,s),"typed installation without an actual stock-bank write");
            continue;
        }""",
         """        auto* t=awaiting_bank_[s];
        auto* repair=awaiting_repair_[s];
        const auto* owner=t?t:repair;
        need(!(t&&repair)&&d_.bank_rsp_valid[s]==(owner?(1u<<bank(owner->addr)):0u),
             "actual bank ACK did not match precisely one earlier owned request");
        const bool decode=bit(d_.data_decode_valid,s);
        need(decode==bool(t&&t->kind==Kind::Hit),
             "stock data decoder VALID did not come from the owned demand-read SRAM ACK");
        if(t) {
            const unsigned b=bank(t->addr);
            need(t->time[BankReq]+1==n_.cycles&&bool(bit(d_.bank_rsp_was_write[s],b))==(t->kind==Kind::Fill)&&
                 !d_.bank_rsp_was_scrub[s]&&d_.bank_rsp_set[s][b]==set(t->addr)&&
                 d_.bank_rsp_way[s][b]==t->bank_observed_way&&
                 t->bank_observed_way==encoded_way(t->addr)&&t->bank_observed_row==bank_row(t->addr)&&
                 (!decode||unpack<72>(d_.bank_rsp_rdata_cw[s][b])==t->resident_code()),
                 "actual widened bank ACK changed its way/type or returned the wrong raw SRAM codeword");
            mark(*t,BankAck);
            if(decode) {
                t->decoded_ce_mask=d_.data_decode_ce_mask[s];
                t->decoded_ue_mask=d_.data_decode_ue_mask[s];
                need(!t->decoded_ue_mask&&t->decoded_ce_mask==(t->repaired_demand()?FaultWordMask:0u),
                     "stock data ECC did not decode precisely the injected correctable word or later clean row");
                mark(*t,DecodeBank);++n_.demand_decode;
            }
            awaiting_bank_[s]=nullptr;
            ++n_.bank_ack;
        }
        if(repair) {
            const unsigned b=bank(repair->addr);
            need(repair->repaired_demand()&&repair==slice_owned_[s]&&repair->repair_row==5&&
                 repair->time[RepairWrite]+1==n_.cycles&&d_.bank_rsp_was_write[s]==(1u<<b)&&
                 d_.bank_rsp_was_scrub[s]==(1u<<b)&&d_.bank_rsp_set[s][b]==set(repair->addr)&&
                 d_.bank_rsp_way[s][b]==encoded_way(repair->addr)&&
                 unpack<72>(d_.raw_codeword[0][1])==sram_code(data_u)&&!decode,
                 "repair ACK did not match the actual earlier selected word write or leave a clean physical row5");
            mark(*repair,RepairAck);
            awaiting_repair_[s]=nullptr;
            ++n_.repair_acks;
        }
        if(!d_.bank_req_valid[s]) {
            need(!bit(d_.commit_fire,s)&&!d_.bank_req_is_scrub[s],
                 "typed installation or scrub without an actual stock-bank write");
            continue;
        }""")
    edit("""        auto& current=slice(s);
        const unsigned b=bank(current.addr);
        const bool write=current.kind==Kind::Fill;""",
         """        auto& current=slice(s);
        const unsigned b=bank(current.addr);
        if(d_.bank_req_is_scrub[s]) {
            const auto clean=sram_code(data_u);
            const auto code=unpack<72>(d_.bank_req_wdata_cw[s][b]);
            const unsigned mask=d_.bank_req_word_en[s][b];
            const unsigned row=d_.bank_req_row[s][b];
            need(s==0&&b==0&&current.repaired_demand()&&!awaiting_bank_[s]&&!awaiting_repair_[s]&&
                 prior(current,DecodeBank)&&current.decoded_ce_mask==FaultWordMask&&!current.decoded_ue_mask&&
                 !current.seen(RepairWrite)&&!current.seen(EndpointRsp)&&!current.seen(P2Req)&&
                 d_.bank_req_valid[s]==1&&d_.bank_req_write[s]==1&&d_.bank_req_is_scrub[s]==1&&
                 !bit(d_.commit_fire,s)&&d_.bank_req_set[s][b]==0&&d_.bank_req_way[s][b]==5&&
                 row==5&&mask==FaultWordMask&&
                 std::equal(code.begin()+FaultCodeByte,code.begin()+FaultCodeByte+9,clean.begin()+FaultCodeByte)&&
                 actual_meta(0)==expected_meta(A,1,3)&&actual_empty_meta()==expected_meta(B,1,1)&&
                 unpack<72>(d_.raw_codeword[0][1])==bad_upper_code(data_u)&&
                 unpack<72>(d_.raw_codeword[0][0])==sram_code(data_a)&&
                 unpack<72>(d_.h0_empty_way_codeword)==sram_code(data_b),
                 "local repair was not a singly-owned masked clean data write to the actual damaged row5");
            // The bank's ordinary request pulse is its write edge; ACK is separate.
            // Its word enable, not the values on unselected bus lanes, preserves the rest.
            rows_[s][1]=clean;
            current.repair_mask=mask;
            current.repair_row=row;
            mark(current,RepairWrite);
            awaiting_repair_[s]=&current;
            ++n_.repair_writes;
            continue;
        }
        const bool write=current.kind==Kind::Fill;""")
    edit("unpack<72>(d_.raw_codeword[0][1])==sram_code(data_u)&&\n"
         "                 d_.bank_req_word_en[s][b]==255",
         "unpack<72>(d_.raw_codeword[0][1])==bad_upper_code(data_u)&&\n"
         "                 d_.bank_req_word_en[s][b]==255")
    edit("""        if(write) {
            const auto code=sram_code(current.backing);
            need(prior(current,TypedPay)&&!current.err()&&d_.bank_req_word_en[s][b]==255&&
                 unpack<72>(d_.bank_req_wdata_cw[s][b])==code,
                 "SRAM install was before actual matched media result or used the wrong complete codeword");""",
         """        if(write) {
            const auto code=current.resident_code();
            need(prior(current,TypedPay)&&!current.err()&&d_.bank_req_word_en[s][b]==255&&
                 unpack<72>(d_.bank_req_wdata_cw[s][b])==code,
                 "cold install did not carry the exact independently encoded test-only corruption or clean full row");
            if(current.fault_seed())++n_.fault_install;""")
    edit("bytes(r.data)==t->expected_data()&&!r.dirty&&!r.ecc_ce&&!r.ecc_ue&&r.poison==!t->legal(),",
         """bytes(r.data)==t->expected_data()&&!r.dirty&&!r.ecc_ue&&
             r.ecc_ce==t->repaired_demand()&&r.poison==!t->legal(), """.rstrip())
    edit("""            mark(*t,PublicPay);t->held.reset();++n_.core_out;
            n_.shared+=unsigned(t->real_bank());""",
         """            mark(*t,PublicPay);t->held.reset();++n_.core_out;
            n_.public_ce+=unsigned(r.ecc_ce);
            n_.shared+=unsigned(t->real_bank());""")
    edit("""    const auto a_pair_stays=[&] {
        return a.dir_way<4&&actual_meta(0)==expected_meta(A,1,3)&&
               unpack<72>(d_.raw_codeword[0][0])==a_low_code&&
               unpack<72>(d_.raw_codeword[0][1])==a_upper_code&&""",
         """    const auto a_upper_fault=bad_upper_code(data_u);
    const auto a_pair_stays=[&](const Code& expected_upper) {
        return a.dir_way<4&&actual_meta(0)==expected_meta(A,1,3)&&
               unpack<72>(d_.raw_codeword[0][0])==a_low_code&&
               unpack<72>(d_.raw_codeword[0][1])==expected_upper&&""")
    edit("prior(u,PhyPay)&&prior(u,VerifyResult)&&a_pair_stays()&&",
         "prior(u,PhyPay)&&prior(u,VerifyResult)&&a_pair_stays(a_upper_fault)&&n_.fault_install==1&&")
    edit("!b.seen(DirCmd)&&a_pair_stays()&&actual_empty_meta()==Meta{}&&",
         "!b.seen(DirCmd)&&a_pair_stays(a_upper_fault)&&actual_empty_meta()==Meta{}&&")
    edit("b.bank_observed_row==0&&a_pair_stays()&&b_stays(),",
         "b.bank_observed_row==0&&a_pair_stays(a_upper_fault)&&b_stays(),")

    left = "\n    phase_=\"all three warm reads require real SRAM and ALREADY without a new modeled READ\";\n"
    right = "\n             <<\" checks=\"<<n_.checks<<\" cycles=\"<<n_.cycles<<\" declarations=\"<<n_.declarations"
    if value.count(left) != 1 or value.count(right) != 1:
        raise ValueError("lost exact mounted warm-scenario boundary")
    edit(value[value.index(left):value.index(right)], WARM_SCENARIO)
    edit("""             <<" bank_installs="<<n_.bank_write<<" warm_bank_reads="<<n_.bank_read""",
         """             <<" bank_installs="<<n_.bank_write<<" warm_bank_reads="<<n_.bank_read
             <<" ordinary_bank_acks="<<n_.bank_ack<<" data_decodes="<<n_.demand_decode
             <<" seeded_install="<<n_.fault_install<<" scrub_writes="<<n_.repair_writes<<" scrub_acks="<<n_.repair_acks
             <<" corrected_ce_mask="<<wu.decoded_ce_mask<<" scrub_word_mask="<<wu.repair_mask
             <<" scrub_row="<<wu.repair_row<<" repeated_ce_mask="<<repeat.decoded_ce_mask
             <<" typed_ce="<<n_.typed_ce<<" public_ce="<<n_.public_ce""")
    edit("""             <<" last_warm_public_at="<<wb.time[PublicPay]<<'\\n';""",
         """             <<" corrupted_install_at="<<u.time[BankReq]<<" corrected_decode_at="<<wu.time[DecodeBank]
             <<" scrub_write_at="<<wu.time[RepairWrite]<<" scrub_ack_at="<<wu.time[RepairAck]
             <<" repaired_endpoint_pay_at="<<wu.time[EndpointRsp]
             <<" repaired_storage_pay_at="<<wu.time[StorageRsp]<<" repaired_dir_pay_at="<<wu.time[DirectoryPay]
             <<" repaired_public_pay_at="<<wu.time[PublicPay]<<" repeated_bank_at="<<repeat.time[BankReq]
             <<" repeated_decode_at="<<repeat.time[DecodeBank]<<" repeated_public_pay_at="<<repeat.time[PublicPay]
             <<" last_warm_public_at="<<wb.time[PublicPay]<<'\\n';""")
    edit('"FAIL p2_clean_paired_sram_empty_way "', '"FAIL p2_clean_paired_sram_demand_repair "')

    inverse = value
    for current, original, count in reversed(edits):
        if inverse.count(current) != count:
            raise ValueError("lost literal inverse " + repr(current[:95]))
        inverse = inverse.replace(current, original)
    if inverse.encode("utf-8") != data:
        raise ValueError("P141 did not restore byte for byte")
    return value.encode("utf-8"), len(edits)


WARM_SCENARIO = r'''
    phase_="warm lower sibling remains correct and may not repair the upper word";
    auto& wa=offer(1,A,0xb1,Kind::Hit,data_a,Both,Both);take(wa);
    need(a_pair_stays(a_upper_fault)&&b_stays()&&!n_.repair_writes,
         "a warm read of the independent lower sibling changed the selected upper fault or B");
    phase_="upper demand corrects one actual SRAM word before any exact typed/public result";
    auto& wu=offer(0,U,CorrectId,Kind::Hit,data_u,Both,Both);take(wu);
    need(wu.repaired_demand()&&wu.bank_observed_row==5&&wu.seen(DecodeBank)&&
         wu.decoded_ce_mask==FaultWordMask&&!wu.decoded_ue_mask&&wu.repair_mask==FaultWordMask&&
         wu.prior(DecodeBank,wu.time[RepairWrite])&&wu.prior(RepairWrite,wu.time[RepairAck])&&
         wu.prior(RepairAck,wu.time[EndpointRsp])&&wu.prior(EndpointRsp,wu.time[StorageRsp])&&
         wu.prior(StorageRsp,wu.time[DirCmd])&&wu.prior(DirectoryPay,wu.time[PublicPay])&&wu.public_hold>=Hold&&
         n_.repair_writes==1&&n_.repair_acks==1&&n_.typed_ce==1&&n_.public_ce==1&&
         a_pair_stays(a_upper_code)&&b_stays()&&n_.phy_reads==cold_reads&&n_.phy_pay==cold_returns,
         "original corrected public result lacked paid SRAM repair or modified metadata, sibling or backing");

    phase_="fresh repeated upper reads the genuinely repaired raw row clean without another write";
    auto& repeat=offer(0,U,RepeatId,Kind::Hit,data_u,Both,Both);take(repeat);
    need(repeat.repeated_demand()&&wu.prior(PublicPay,repeat.time[Intake])&&repeat.seen(DecodeBank)&&
         !repeat.decoded_ce_mask&&!repeat.decoded_ue_mask&&!repeat.seen(RepairWrite)&&!repeat.seen(RepairAck)&&
         n_.repair_writes==1&&n_.repair_acks==1&&n_.public_ce==1&&a_pair_stays(a_upper_code),
         "a separate true warm repeat did not read the repaired real row clean");
    phase_="warm alternate B and all retained data still have no extra modeled READ or WRITE";
    auto& wb=offer(0,B,0xb3,Kind::Hit,data_b,Other,Other);take(wb);
    const auto saw_warm=[&](const Trial& t,const Trial& seed,unsigned row) {
        return t.bank_observed_row==row&&t.seen(BankAck)&&t.seen(DecodeBank)&&
               t.seen(StorageRsp)&&t.seen(DirectoryPay)&&
               t.dir_way==seed.dir_way&&!t.seen(P2Req)&&!t.seen(Cas)&&!t.seen(DirectoryWrite)&&!t.seen(VerifyRead);
    };
    step(Hold);
    need(saw_warm(wa,a,4)&&saw_warm(wu,u,5)&&saw_warm(repeat,u,5)&&saw_warm(wb,b,0)&&
         a_pair_stays(a_upper_code)&&b_stays()&&n_.phy_reads==cold_reads&&n_.phy_pay==cold_returns&&
         !offers_[0]&&!offers_[1]&&!core_owned_[0]&&!core_owned_[1]&&!slice_owned_[0]&&!slice_owned_[1]&&
         !awaiting_bank_[0]&&!awaiting_bank_[1]&&!awaiting_repair_[0]&&!awaiting_repair_[1]&&
         std::none_of(flights_.begin(),flights_.end(),[](const auto& f){return f.has_value();}),
         "independent warm A/B or repaired U data/authority did not retain the real rows without backing");
    need(init_rows_==std::array<unsigned,2>{8,8}&&order_retired_==std::array<unsigned,2>{7,0}&&
         n_.declarations==1&&n_.legal==7&&!n_.rejected&&n_.core_in==7&&n_.core_out==7&&
         n_.guard==7&&n_.mesh_in==7&&n_.mesh_out==7&&n_.slice_in==7&&n_.slice_out==7&&n_.eject==7&&
         n_.order_issue==7&&n_.order_alloc==7&&n_.order_retire==7&&n_.mesh_same_node==5&&
         n_.storage==7&&n_.storage_results==7&&n_.p2==3&&n_.backing==3&&n_.foreground==3&&n_.typed_read==3&&
         !n_.phy_errors&&!n_.phy_writes&&!n_.backing_writes&&n_.read_lane_mask==3&&
         n_.bank_write==3&&n_.bank_read==4&&n_.bank_ack==7&&n_.shared==7&&!n_.release_ack&&!n_.release_nack&&
         n_.fault_install==1&&n_.demand_decode==4&&n_.repair_writes==1&&n_.repair_acks==1&&
         n_.typed_ce==1&&n_.public_ce==1&&
         n_.dir_issue==7&&n_.dir_pay==7&&n_.lookup==7&&n_.lookup_words==28&&n_.verify_reads==3&&
         n_.verify_ok==3&&n_.dir_enc==3&&n_.dir_writes==3&&n_.dir_already==4&&!n_.dir_denied&&
         n_.closed_hold>=Hold&&n_.held_a_phy==Hold&&n_.held_b_phy==Hold&&n_.after_eject_hold==Hold,
         "actual P2, order, unchanged authority, local repair and no-backed-refill ledgers did not reconcile");
    std::cout<<"PASS p2_clean_paired_sram_demand_repair_mounted"'''


def main(argv):
    if len(argv) != 3:
        raise ValueError("usage: derive_p142_clean_paired_demand_repair_cpp.py <exact P141 R2 CPP> <new-dir|--check>")
    source = Path(argv[1])
    if source.name != SOURCE or source.is_symlink() or not source.is_file():
        raise ValueError("expected regular exact named P141 R2 source")
    data, edits = project(source.read_bytes())
    sha, git_blob = hashes(data)
    if argv[2] != "--check":
        out = Path(argv[2])
        if os.path.lexists(out) or out.parent.is_symlink() or not out.parent.is_dir():
            raise ValueError("output directory must be new below an existing non-symlink parent")
        out.mkdir(mode=0o700)
        with (out / OUTPUT).open("xb") as f:
            f.write(data)
    print(json.dumps({"bytes": len(data), "edits": edits, "filename": OUTPUT, "git_blob": git_blob,
                      "input_git_blob": SOURCE_GIT, "input_sha256": SOURCE_SHA,
                      "inverse_verified": True, "sha256": sha}, sort_keys=True))


if __name__ == "__main__":
    try:
        main(sys.argv)
    except (ValueError, OSError) as exc:
        print(f"p142 fixture: {exc}", file=sys.stderr)
        sys.exit(2)
