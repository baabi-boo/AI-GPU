#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive a real closed-loop PHY destination from the exact P161 scorer."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="06b4b5c424f8b2ffb75c91382a411bb566d89c0bd8704f0a1742fb8bedb4ad29"
TOP="tb_p162_guarded_gzip128_tmem_verify"

def project(raw):
    if sha256(raw).hexdigest()!=PIN:
        raise ValueError("not the exact P161 mounted driver")
    text=raw.decode("ascii")
    edits=[]
    def edit(old,new,count=1):
        nonlocal text
        if old==new or text.count(old)!=count:
            raise ValueError(f"stale exact driver anchor {old[:60]!r}")
        text=text.replace(old,new)
        edits.append((new,old,count))

    edit("tb_p161_guarded_gzip128_tmem_export",TOP,2)
    edit('#include "p159_gzip_kpair_fixture.hpp"', '#include "p159_gzip_kpair_fixture.hpp"\n#include "p162_paid_media_cell.hpp"')
    edit("unsigned token, beat, due;", "unsigned token, beat, due; bool write=false;")
    edit("    bool bad_crc, bad_read, media_error;", """    using Cell=p162::PaidMediaCell;
    using Mode=Cell::ReadMode;
    bool bad_crc, bad_read, media_error;
    Mode verify_mode;
    Cell stored{dstbeat};
    unsigned vcfg_take=0, vcfg_paid=0, vcfg_hold=0;
    unsigned verify_take=0, guard_read=0, guard_paid=0, verify_client_hold=0, verify_client_paid=0;
    unsigned verify_native=0, verify_native_paid=0, verify_phy=0, verify_phy_paid=0;
    unsigned verify_paid=0, verify_hold=0, verify_phy_cycle=0;
    constexpr static unsigned verify_tag=0x87;
    bool verify_eligible() const { return !bad_crc && !bad_read && !media_error; }""")
    edit("Code expected_write_code() const {", "Code expected_write_code(bool wrong=false) const {")
    edit("        return secded(data);","        if(wrong) data[19]^=0x04;\n        return secded(data);")
    edit("    void offer_completions() {", """    static void apply_read_perturbation(Code& mask, const Code& normal, const Code& altered) {
        for(unsigned i=0;i<mask.size();++i) mask[i]=normal[i]^altered[i];
    }
    void offer_completions() {
        Code perturbation{};
        if(verify_mode==Mode::ValidWrongCodeword && verify_phy)
            apply_read_perturbation(perturbation,expected_write_code(),expected_write_code(true));""")
    edit("""                    if(f.beat==dstbeat) {
                        if(media_error) d.phy_cpl_error|=1u<<c;
                    } else code=media[f.beat-first];""","""                    if(f.beat==dstbeat) {
                        if(f.write) {
                            if(media_error) d.phy_cpl_error|=1u<<c;
                        } else {
                            Cell::ReadReturn read{};
                            const auto key=Cell::Key{f.beat,c,f.token};
                            require(stored.offer_read_completion(key,verify_mode,perturbation,read)
                                    && read.key==key,"destination READ returned without the prior stored WRITE");
                            code=read.bytes;
                            if(read.media_error) d.phy_cpl_error|=1u<<c;
                        }
                    } else code=media[f.beat-first];""")
    edit('''            } else {
                require(beat>=first && beat<first+owned,"native read span/direction");''','''            } else if(beat==dstbeat) {
                require(verify_eligible() && guard_read==1 && export_paid==1,"native read appeared without original write and verify debt");
                if(d.native_req_ready) {
                    require(!native_owned[id] && ++verify_native==1,"duplicate native verify read");
                    native_owned[id]=beat;
                }
            } else {
                require(beat>=first && beat<first+owned,"native read span/direction");''')
    edit('''                if(f.beat==dstbeat)
                    require(bit(d.phy_cpl_error,c)==media_error && t-phy_write_cycle>=hold &&
                            ++phy_write_paid==1,"wrong original held PHY WRITE return");
                else ++phy_pays[f.beat-first];''','''                if(f.beat==dstbeat && f.write) {
                    require(bit(d.phy_cpl_error,c)==media_error && t-phy_write_cycle>=hold &&
                            stored.accept_write_completion({f.beat,c,f.token},media_error) &&
                            ++phy_write_paid==1,"wrong original held PHY WRITE return");
                } else if(f.beat==dstbeat) {
                    require(bit(d.phy_cpl_error,c)==(verify_mode==Mode::MediaError) &&
                            t-verify_phy_cycle>=hold &&
                            stored.accept_read_completion({f.beat,c,f.token}) && ++verify_phy_paid==1,
                            "wrong original modeled PHY READ return");
                } else ++phy_pays[f.beat-first];''')
    edit('                    else require(beat>=first && beat<first+owned,"PHY read outside exact source");',
'''                    else if(beat==dstbeat)
                        require(verify_eligible() && verify_native==1 && phy_write_paid==1,
                                "post-write PHY read outside distinct accepted verification debt");
                    else require(beat>=first && beat<first+owned,"PHY read outside exact source");''')
    edit('''                            for(unsigned b=0;b<72;++b)
                                require(Byte(d.phy_cmd_wcode[c][b/4]>>(8*(b%4)))==code[b],
                                        "exact signed tile SECDED physical WRITE payload");
                            phy_write_cycle=t;
                            return_queue[c].push_back({d.phy_cmd_token[c],beat,t+hold+3});
                        } else {''','''                            Code actual{};
                            for(unsigned b=0;b<72;++b) {
                                actual[b]=Byte(d.phy_cmd_wcode[c][b/4]>>(8*(b%4)));
                                require(actual[b]==code[b],"exact independent SECDED physical WRITE payload");
                            }
                            require(stored.begin_write({beat,c,d.phy_cmd_token[c]},actual),
                                    "storage accepted anything except one real WRITE");
                            phy_write_cycle=t;
                            return_queue[c].push_back({d.phy_cmd_token[c],beat,t+hold+3,true});
                        } else if(beat==dstbeat) {
                            require(++verify_phy==1 && stored.begin_read({beat,c,d.phy_cmd_token[c]}),
                                    "new READ did not book physically committed modeled data");
                            verify_phy_cycle=t;
                            return_queue[c].push_back({d.phy_cmd_token[c],beat,t+hold+5,false});
                        } else {''')
    edit('''            else {
                require(!d.native_rsp_error && beat>=first''',
'''            else if(beat==dstbeat) {
                require(verify_phy_paid==1 && d.native_rsp_error==(verify_mode==Mode::MediaError) &&
                        ++verify_native_paid==1,"wrong paid native verify read");
            } else {
                require(!d.native_rsp_error && beat>=first''')
    edit("    void tick() {",'''    void observe_verify() {
        require(!d.verify_fault,"unexpected passive-authority or dedicated-read protocol fault");
        if(!export_paid || d.export_rsp_valid || !verify_eligible())
            require(!d.verify_cmd_ready && !d.verify_mon_cfg_valid && !d.verify_mon_guard_valid &&
                    !d.verify_rsp_valid,"fresh read escaped before exact original paid success");
        if(d.verify_cmd_valid && d.verify_cmd_ready)
            require(verify_eligible() && export_paid==1 && ++verify_take==1,"verify command entered without old approval");
        if(d.verify_mon_cfg_valid && d.verify_mon_cfg_ready)
            require(verify_take==1 && ++vcfg_take==1,"stock read window wasn't independently authorized");
        if(d.verify_mon_cfg_rsp_valid) {
            require(vcfg_take==1 && !d.verify_mon_guard_valid,"read happened with stock cfg held");
            if(d.verify_mon_cfg_rsp_ready) require(++vcfg_paid==1,"duplicate verify cfg receipt");
            else ++vcfg_hold;
        }
        if(d.verify_mon_guard_valid) {
            require(vcfg_paid==1 && d.verify_mon_guard_op==0 && d.verify_mon_guard_beat==dstbeat &&
                    !d.verify_mon_guard_strobe,"fourth client issued a non-read or bad destination");
            if(d.verify_mon_guard_ready) require(++guard_read==1,"duplicate accepted stock guard read");
        }
        if(d.verify_mon_guard_rsp_valid && d.verify_mon_guard_rsp_ready)
            require(verify_native_paid==1 && ++guard_paid==1,"fourth stock guard paid before native terminal");
        if(d.verify_mon_client_rsp_valid) {
            require(guard_paid==1 && !d.verify_rsp_valid,"held original read-window terminal leaked as public result");
            if(d.verify_mon_client_rsp_ready) require(++verify_client_paid==1,"duplicate read-window terminal");
            else ++verify_client_hold;
        }
        if(d.verify_rsp_valid) {
            const unsigned status=verify_mode==Mode::Match?0:(verify_mode==Mode::ValidWrongCodeword?1:2);
            require(verify_eligible() && verify_client_paid==1 && d.verify_rsp_epoch==epoch &&
                    d.verify_rsp_desc_id==desc && d.verify_rsp_export_tag==export_tag && d.verify_rsp_tag==verify_tag &&
                    d.verify_rsp_dst==dst && d.verify_rsp_status==status &&
                    d.verify_rsp_verified_bytes==(status==0?64:0) &&
                    d.verify_rsp_cfg_paid && !d.verify_rsp_cfg_status && d.verify_rsp_read_paid &&
                    d.verify_rsp_read_status==(verify_mode==Mode::MediaError?5:0) &&
                    d.verify_rsp_read_error==(verify_mode==Mode::MediaError) && !d.verify_rsp_read_corrected,
                    "typed original paid read/final compare outcome");
            if(d.verify_rsp_ready) require(++verify_paid==1,"duplicate post-write verification report");
            else ++verify_hold;
        }
    }
    void tick() {''')
    edit("            observe_export();","            observe_export();\n            observe_verify();")
    edit("bool failed):bad_crc(corrupt),bad_read(altered),media_error(failed) {",
         "bool failed,Mode mode):bad_crc(corrupt),bad_read(altered),media_error(failed),verify_mode(mode) {")
    edit("        d.export_cmd_valid=0; d.export_rsp_ready=0; d.write_terminal_allow=0;",
'''        d.export_cmd_valid=0; d.export_rsp_ready=0; d.write_terminal_allow=0;
        d.verify_cmd_valid=0; d.verify_rsp_ready=0; d.verify_cfg_allow=0; d.verify_data_allow=0;
        d.verify_cmd_epoch=epoch; d.verify_cmd_desc_id=desc; d.verify_cmd_export_tag=export_tag;
        d.verify_cmd_tag=verify_tag; d.verify_cmd_dst=dst;''')
    edit("        while(bad_crc ? result==0 : export_paid==0) {",
         "        while(bad_crc ? result==0 : (verify_eligible() ? verify_paid==0 : export_paid==0)) {")
    edit("            d.export_rsp_ready=export_hold>=hold;",
'''            d.export_rsp_ready=export_hold>=hold;
            d.verify_cmd_valid=verify_take==0;
            d.verify_cfg_allow=vcfg_hold>=hold;
            d.verify_data_allow=verify_client_hold>=hold;
            d.verify_rsp_ready=verify_hold>=hold;''')
    i=text.index('        std::printf("PASS p161_tmem_export_%s')
    j=text.index("        d.final();",i)
    edit(text[i:j],'''        const unsigned reader=unsigned(verify_eligible());
        require(verify_take==reader && vcfg_take==reader && vcfg_paid==reader &&
                verify_native==reader && verify_native_paid==reader &&
                verify_phy==reader && verify_phy_paid==reader && guard_read==reader &&
                guard_paid==reader && verify_client_paid==reader && verify_paid==reader &&
                (!reader || (vcfg_hold>=hold && verify_client_hold>=hold && verify_hold>=hold)),
                "wrong final balance for independently checked post-WR read");
        const char* name=bad_crc?"bad_crc":(bad_read?"tmem_clean_mismatch":(media_error?"write_media":
            (verify_mode==Mode::ValidWrongCodeword?"read_clean_mismatch":
             (verify_mode==Mode::MediaError?"read_media":"match"))));
        std::printf("PASS p162_tmem_verify_%s checks=%u cycles=%u source_native=%u source_phy=%u writes=%u phy_writes=%u readbacks=%u phy_readbacks=%u reports=%u\\n",
                    name,checks,t,sum(native_pays),sum(phy_pays),native_write_paid,phy_write_paid,
                    verify_native_paid,verify_phy_paid,verify_paid);
''')
    edit('''    const bool media=argc==2 && std::string(argv[1])=="write-media";
    if(argc>1&&!bad&&!altered&&!media) return 2;
    try { Trial(bad,altered,media).run();''','''    const bool media=argc==2 && std::string(argv[1])=="write-media";
    const bool wrong=argc==2 && std::string(argv[1])=="read-clean-mismatch";
    const bool read_error=argc==2 && std::string(argv[1])=="read-media";
    if(argc>1&&!bad&&!altered&&!media&&!wrong&&!read_error) return 2;
    using Mode=p162::PaidMediaCell::ReadMode;
    try { Trial(bad,altered,media,wrong?Mode::ValidWrongCodeword:(read_error?Mode::MediaError:Mode::Match)).run();''')
    edit("FAIL p161 %s","FAIL p162 %s")

    back=text
    for new,old,count in reversed(edits):
        if back.count(new)!=count: raise ValueError(f"irreversible driver edit {new[:60]!r}")
        back=back.replace(new,old)
    if back.encode("ascii")!=raw: raise ValueError("cannot reproduce exact frozen P161 driver")
    return text.encode("ascii")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    got=project(a.source.read_bytes())
    with a.out.open("xb") as f:f.write(got)
    print(sha256(got).hexdigest())
