#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Extend frozen P159 checks with actual row-4 write and read retirement."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="0cdf6b464d7d14b5746a0482477d202b24bdd68bf5f462e83b84fc21f6ef86ac"

def project(raw):
    if sha256(raw).hexdigest()!=PIN: raise ValueError("not the exact P159 checker")
    text=raw.decode("ascii")
    edits=[]
    def sub(a,b,n=1):
        nonlocal text
        if text.count(a)!=n or a==b: raise ValueError(f"ambiguous exact C++ anchor {a[:55]}")
        text=text.replace(a,b,n); edits.append((b,a,n))
    sub("Vtb_p159_guarded_gzip128_tmem_kpair","Vtb_p160_guarded_gzip128_tmem_retired",2)
    sub("    bool bad_crc;",'''    bool bad_crc, bad_read;
    bool bank2_pending=false;
    unsigned bank2_result_return=0, write_result=0, read_command=0, read_result=0;
    unsigned write_hold=0, read_hold=0;''')
    sub("std::array<unsigned,2> masks{}, store_holds{}, ld_holds{};","std::array<unsigned,3> masks{}, store_holds{}, ld_holds{};")
    sub("std::array<unsigned,2> load_tags{};","std::array<unsigned,3> load_tags{};")
    sub('''    unsigned word_addr(unsigned row) const { return row ? 48 : 24; }
    unsigned row_addr(unsigned row) const { return row ? 6 : 3; }
    unsigned store_tag(unsigned row) const { return tag^(row ? 0x80 : 0); }''','''    unsigned word_addr(unsigned row) const { return row==2 ? 32 : (row ? 48 : 24); }
    unsigned row_addr(unsigned row) const { return row==2 ? 4 : (row ? 6 : 3); }
    unsigned store_tag(unsigned row) const { return tag^(row==2 ? 0x40 : (row ? 0x80 : 0)); }
    static std::uint64_t expected_transfer(unsigned row,unsigned i) {
        if(row<2) return p159::expected_word(row,i);
        return std::uint32_t(p159::expected_i32[i*2]) |
               (std::uint64_t(std::uint32_t(p159::expected_i32[i*2+1]))<<32);
    }''')
    sub("stores<2 && stores==acks &&","stores<3 && stores==acks &&")
    sub("(!stores || masks[0]==0xff) && d.st_row","(!stores || masks[0]==0xff) && (stores<2 || (masks[1]==0xff && final==1)) && d.st_row")
    sub("p159::expected_word(stores,i)","expected_transfer(stores,i)")
    sub("p159::expected_word(half,i)","expected_transfer(half,i)")
    sub("acks<2 && stores==acks+1","acks<3 && stores==acks+1")
    sub("loads==readbacks && loads<2 &&","loads==readbacks && loads<3 && (loads<2 || (write_result==1 && read_command==1)) &&")
    sub('''                if(loads) require(load_tags[0]!=load_tags[1],"load tag did not distinguish two rows");''',
        '''                for(unsigned i=0;i<loads;++i) require(load_tags[i]!=load_tags[loads],"load tag repeats within job");
                if(loads==2) require(d.ld_tag==(desc^0x40),"result read tag not exact");''')
    sub("readbacks<2 && loads==readbacks+1","readbacks<3 && loads==readbacks+1")
    sub('''                require(d.ld_words[i]==p159::expected_word(readbacks,i),"stock load data differs from committed record");''',
        '''                require(d.ld_words[i]==(expected_transfer(readbacks,i)^
                        std::uint64_t(bad_read && readbacks==2 && i==2)),"actual stock load data/control differs");''')
    sub("    void tick() {",'''    void observe_retirement() {
        require(!d.route_fault && !d.retirement_protocol_fault,"unexpected retirement protocol fault");
        if(!write_result)
            require(!d.read_cmd_ready && !d.readback_destination_route && !d.read_rsp_valid,
                    "output read enabled before the public write receipt paid");
        if(d.write_rsp_valid) {
            require(!bad_crc && final==1 && stores==3 && acks==3 && masks[2]==0xff &&
                    d.write_rsp_epoch==epoch && d.write_rsp_desc_id==desc && !d.write_rsp_status &&
                    d.write_rsp_tile_paid && !d.write_rsp_tile_status && !d.write_rsp_tile_flags &&
                    d.write_rsp_tile_ld_paid==3 && !d.write_rsp_tile_ld_status &&
                    !d.write_rsp_tile_ld_ecc_ce && !d.write_rsp_tile_ld_ecc_ue &&
                    d.write_rsp_tile_uop_paid==3 && d.write_rsp_tile_array_paid &&
                    d.write_rsp_st_paid && !d.write_rsp_st_status && d.write_rsp_write_mask==0xff,
                    "inexact full Kpair-to-write receipt");
            require(!d.read_cmd_ready && !d.read_rsp_valid && !d.write_retired,
                    "held successful write prematurely authorizes destination read");
            if(d.write_rsp_ready) require(++write_result==1,"duplicate write receipt");
            else ++write_hold;
        }
        if(d.read_cmd_valid && d.read_cmd_ready)
            require(!bad_crc && write_result==1 && d.write_retired && d.result_access &&
                    d.readback_destination_route && ++read_command==1,"read command without original grant");
        if(bank2_pending) {
            require(!d.bank2_read_bypass,"result decoder bypassed actual bank");
            const auto original=std::uint64_t(d.bank2_read_raw[0]) |
                (std::uint64_t(d.bank2_read_raw[1])<<32);
            const auto decoded=std::uint64_t(d.bank2_read_decoder[0]) |
                (std::uint64_t(d.bank2_read_decoder[1])<<32);
            require(original==expected_transfer(2,2) &&
                    decoded==(original^std::uint64_t(bad_read)),"selected real result bank decoder input");
            require(++bank2_result_return==1,"unexpected repeated selected bank read");
        }
        bank2_pending=d.bank2_read_en && d.bank2_read_word==32;
        if(bank2_pending)
            require(write_result==1 && read_command==1 && !bad_crc,"stock result bank read lacks approved command");
        if(d.read_rsp_valid) {
            require(!bad_crc && read_command==1 && readbacks==3 && bank2_result_return==1 &&
                    d.read_rsp_epoch==epoch && d.read_rsp_desc_id==desc && d.read_rsp_status==(bad_read?2:0) &&
                    d.read_rsp_ld_paid && !d.read_rsp_ld_status && d.read_rsp_ld_lane_mask==0xff &&
                    !d.read_rsp_ld_ecc_ce && !d.read_rsp_ld_ecc_ue,"incorrect typed public readback");
            for(unsigned i=0;i<8;++i)
                require(d.read_rsp_data[i]==(bad_read?0:expected_transfer(2,i)),"wrong public row4 data or mismatch leak");
            if(d.read_rsp_ready) require(++read_result==1,"duplicate public readback");
            else ++read_hold;
        }
    }
    void tick() {''')
    sub("            observe_compute();","            observe_compute();\n            observe_retirement();")
    sub("explicit Trial(bool corrupt):bad_crc(corrupt)","explicit Trial(bool corrupt,bool altered):bad_crc(corrupt),bad_read(altered)")
    sub('''        d.result_ready=0; d.tile_ready=0; d.phy_cmd_ready=3;''','''        d.result_ready=0; d.tile_gate=0; d.phy_cmd_ready=3;
        d.read_cmd_epoch=epoch; d.read_cmd_desc_id=desc; d.read_cmd_valid=0;
        d.write_rsp_ready=0; d.read_rsp_ready=0;
        d.write_store_terminal_allow=0; d.readback_terminal_allow=0;''')
    sub("while(bad_crc ? result==0 : final==0)","while(bad_crc ? result==0 : read_result==0)")
    sub('''            d.store_terminal_allow=acks<2 && store_holds[acks]>=hold;''','''            d.store_terminal_allow=acks<2 && store_holds[acks]>=hold;
            d.write_store_terminal_allow=acks==2 && store_holds[2]>=hold;''')
    sub('''            d.tile_ready=final_hold>=hold;''','''            d.tile_gate=final_hold>=hold;
            d.read_cmd_valid=read_command==0; // Pending throughout the write sequence.
            d.write_rsp_ready=write_hold>=hold;
            d.readback_terminal_allow=readbacks==2 && ld_holds[2]>=hold;
            d.read_rsp_ready=read_hold>=hold;''')
    sub('''                    !writes && !array && !final && !d.published,"CRC failure leaked destination work");''',
        '''                    !writes && !array && !final && !write_result && !read_command &&
                    !read_result && !d.published,"CRC failure leaked destination work");''')
    sub('''            require(stores==2 && acks==2 && readbacks==2 && loads==2 && compute==1 && uops==2 &&
                    writes==2 && array==1 && final==1 && store_holds[0]>=hold &&
                    store_holds[1]>=hold && ld_holds[0]>=hold && ld_holds[1]>=hold &&
                    array_hold>=hold && final_hold>=hold,"missing healthy held stock and final terminals");''',
        '''            require(stores==3 && acks==3 && readbacks==3 && loads==3 && compute==1 && uops==2 &&
                    writes==2 && array==1 && final==1 && store_holds[0]>=hold &&
                    store_holds[1]>=hold && store_holds[2]>=hold && ld_holds[0]>=hold &&
                    ld_holds[1]>=hold && ld_holds[2]>=hold && array_hold>=hold && final_hold>=hold &&
                    write_hold>=hold && read_hold>=hold && write_result==1 && read_command==1 &&
                    read_result==1 && bank2_result_return==1,"missing real result retirement/holds");''')
    sub('''        std::printf("PASS p159_gzip128_tmem_%s checks=%u cycles=%u native=%u phy=%u stores=%u loads=%u uops=%u wb=%u final=%u\\n",
                    bad_crc?"bad_crc":"kpair",checks,t,sum(native_pays),sum(phy_pays),stores,readbacks,uops,writes,final);''',
        '''        std::printf("PASS p160_tmem_retired_%s checks=%u cycles=%u native=%u phy=%u stores=%u loads=%u uops=%u wb=%u tile=%u write=%u read=%u bank2=%u\\n",
                    bad_crc?"bad_crc":(bad_read?"clean_mismatch":"readback"),checks,t,sum(native_pays),
                    sum(phy_pays),stores,readbacks,uops,writes,final,write_result,read_result,bank2_result_return);''')
    sub('''    if(argc>1&&!bad) return 2;
    try { Trial(bad).run(); return 0; }
    catch(const std::exception& ex) { std::fprintf(stderr,"FAIL p159 %s\\n",ex.what()); return 1; }''',
        '''    const bool altered=argc==2 && std::string(argv[1])=="clean-mismatch";
    if(argc>1&&!bad&&!altered) return 2;
    try { Trial(bad,altered).run(); return 0; }
    catch(const std::exception& ex) { std::fprintf(stderr,"FAIL p160 %s\\n",ex.what()); return 1; }''')
    back=text
    for b,a,n in reversed(edits):
        if back.count(b)!=n: raise ValueError(f"cannot reverse driver edit {b[:60]}")
        back=back.replace(b,a,n)
    if back.encode("ascii")!=raw: raise ValueError("lost exact reversible original")
    return text.encode("ascii")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    b=project(a.source.read_bytes())
    with a.out.open("xb") as f:f.write(b)
    print(sha256(b).hexdigest())
