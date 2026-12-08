#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive P106's demand-only source snapshot checker from exact P105 native C++."""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path

SOURCE = "tb_dxa_v2_rv64_guarded_role_pair_rs_resident_snappy_tile.cpp"
OUTPUT = "tb_dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile.cpp"
SOURCE_SHA256 = "f248fd9a967e80785a3a87d93966b5d477494df2a118328ab0ecb1a5f3aad398"
OUTPUT_SHA256 = "45059e1bd29c52ecd247b9eaf4dca30828b7ae79a324447fc792285cb6ca4d75"
OUTPUT_BYTES = 139958

# Keep original stock/board suppliers, confirmed AXI write credits, mailbox
# transactions, decoder words and LMEM observations. The bounded changes
# distinguish logical c6 receipts from actual lower guard/native/PHY work.
# Each exact anchor can be inverted to the original P105 input.
PATCHES = (
    ("// Two independently resident two-beat raw Snappy loans on one actual stock pair.\n", None, (
            "// Demand-only reuse for two independently resident raw Snappy loans on one actual stock pair.\n"
        )),
    ("#include \"Vtb_dxa_v2_rv64_guarded_role_pair_rs_resident_snappy_tile_top.h\"", None, (
            "#include \"Vtb_dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile_top.h\""
        )),
    ("    Vtb_dxa_v2_rv64_guarded_role_pair_rs_resident_snappy_tile_top d;", None, (
            "    Vtb_dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile_top d;"
        )),
    ("    std::cout<<\"PASS dxa_v2_rv64_guarded_role_pair_rs_resident_snappy_tile_\"", None, (
            "    std::cout<<\"PASS dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile_\""
        )),
    ("\"FAIL dxa_v2_rv64_guarded_role_pair_rs_resident_snappy_tile \"", None, (
            "\"FAIL dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile \""
        )),
    ("enum Mode { Good, UpperMedia, Wrong };", None, (
            "enum Mode { Good, UpperMedia, CorrectedFirst, Wrong };"
        )),
    ("constexpr unsigned okay=0, read=0, write=1, rs_format=1, fill_id=0x5a;", None, (
            "constexpr unsigned payload_client=6, payload_port=2;\n"
            "constexpr bool successful(Mode mode) {return mode==Good||mode==CorrectedFirst;}\n"
            "constexpr unsigned okay=0, read=0, write=1, rs_format=1, fill_id=0x5a;"
        )),
    ("template<std::size_t N> Quad le(", None, (
            "constexpr bool known_beat_partition() {\n"
            "    for(unsigned i=0;i<reads.size();++i) {\n"
            "        const unsigned first=24+reads[i].off, last=first+(1u<<reads[i].size)-1;\n"
            "        if(first/64!=unsigned(i>=first_upper)||last/64!=first/64) return false;\n"
            "    }\n"
            "    return injected_symbol==24&&injected_delta==1&&frame(0,0)==0x48;\n"
            "}\n"
            "static_assert(known_beat_partition());\n"
            "template<std::size_t N> Quad le("
        )),
    ("struct Media {Image image; unsigned client; bool wr;};", None, (
            "constexpr bool payload_read(Event x) {return !fill_write(x)&&stock_step(x)>=4;}\n"
            "constexpr unsigned payload_ordinal(Event x) {return stock_step(x)-4;}\n"
            "constexpr unsigned payload_half(Event x) {return unsigned(payload_ordinal(x)>=first_upper);}\n"
            "struct Media {Image image; unsigned client; bool wr;};"
        )),
    ("out[payload_event(j,k)]={src_image(s,k<5?0:1),6,false};", None, (
            "out[payload_event(j,k)]={src_image(s,payload_half(payload_event(j,k))),payload_client,false};"
        )),
    ("struct BHead {", None, (
            "// One ticket per exact original stock c6 handshake, even when no lower request exists.\n"
            "struct PayloadTicket {\n"
            "    std::optional<unsigned> tag;\n"
            "    std::optional<Event> clean_origin;\n"
            "    std::optional<unsigned> guard_paid_cycle;\n"
            "    unsigned accepted_cycle=0;\n"
            "    bool miss=false, paid=false;\n"
            "};\n"
            "struct BHead {"
        )),
    ("    bool release_first=false,release_upper=false;\n    std::array<unsigned,2> held_prefix{};", None, (
            "    bool release_first=false,release_upper=false,release_retry=false;\n"
            "    std::array<unsigned,2> held_prefix{};\n"
            "    std::array<PayloadTicket,reads.size()> payload{};\n"
            "    std::optional<unsigned> outstanding_payload;\n"
            "    unsigned payload_hits=0,payload_misses=0,payload_guard_pays=0,payload_fills=0;\n"
            "    unsigned payload_phy_reads=0,phy_corrected=0,guard_corrected=0,src_corrected=0,retry_hold=0;"
        )),
    ("    Job* active=nullptr;\n    std::array<Upload,2> upload{};", None, (
            "    Job* active=nullptr;\n"
            "    Job* snapshot_owner=nullptr;\n"
            "    std::array<std::optional<Event>,2> clean_origin{};\n"
            "    bool snapshot_failed=false;\n"
            "    std::array<Upload,2> upload{};"
        )),
    ("    bool upper_owed(const Job& j) const {", "    Beat event_data(Event x) const {", (
            "    bool upper_owed(const Job& j) const {\n"
            "        return has_phy(payload_event(j.index,first_upper))&&!j.release_upper;\n"
            "    }\n"
            "    bool media_failed(Event x) const {\n"
            "        return mode==UpperMedia&&x==payload_event(0,first_upper);\n"
            "    }\n"
            "    bool media_corrected(Event x) const {\n"
            "        return mode==CorrectedFirst&&x==payload_event(0,0);\n"
            "    }\n"
            "    bool wanted_original(Event x) const {\n"
            "        return mode!=Wrong&&(successful(mode)||fill_write(x)||\n"
            "                            (media_job(x)==0&&stock_step(x)<4+first_upper+1));\n"
            "    }\n"
            "    bool wanted_physical(Event x) const {\n"
            "        if(!wanted_original(x)) return false;\n"
            "        if(!payload_read(x)) return true;\n"
            "        const unsigned n=payload_ordinal(x);\n"
            "        return n==0||n==first_upper||(mode==CorrectedFirst&&x==payload_event(0,corrected_retry));\n"
            "    }\n"
            "    unsigned origin_mask() const {\n"
            "        return unsigned(bool(clean_origin[0]))|(unsigned(bool(clean_origin[1]))<<1);\n"
            "    }\n"
            "    bool original_paid(Event x) const {\n"
            "        return payload_read(x)?jobs[media_job(x)].payload[payload_ordinal(x)].paid:debt[x].upstream;\n"
            "    }\n"
            "    Code corrected_wire_code(Code code) const {\n"
            "        code[injected_symbol]^=injected_delta;\n"
            "        return code;\n"
            "    }\n"
        )),
    ("            if(!wanted(x))continue;", None, (
            "            if(!wanted_physical(x))continue;"
        )),
    ("        const std::array<unsigned,lanes> counts=mode==Good?std::array<unsigned,lanes>{8,8,8,8}:\n            mode==UpperMedia?std::array<unsigned,lanes>{3,3,6,2}:std::array<unsigned,lanes>{};", None, (
            "        const std::array<unsigned,lanes> counts=mode==Good?std::array<unsigned,lanes>{4,4,4,4}:\n"
            "            mode==UpperMedia?std::array<unsigned,lanes>{3,3,2,2}:\n"
            "            mode==CorrectedFirst?std::array<unsigned,lanes>{4,4,5,4}:std::array<unsigned,lanes>{};"
        )),
    ("                if((x==payload_event(j.index,0)&&!j.release_first)||\n                   (x==payload_event(j.index,5)&&!j.release_upper))continue;", None, (
            "                if((x==payload_event(j.index,0)&&!j.release_first)||\n"
            "                   (x==payload_event(j.index,first_upper)&&!j.release_upper)||\n"
            "                   (mode==CorrectedFirst&&x==payload_event(0,corrected_retry)&&!j.release_retry))continue;"
        )),
    ("                    need(wanted(x),\"actual PHY exposed demand outside the selected source or metadata tickets\");", None, (
            "                    need(wanted_physical(x),\"actual PHY exposed strobing or speculative demand without a real original miss\");"
        )),
    ("                    f.snapshot=m.wr?data:backing[m.image];\n                    if(m.wr)++phy_writes;else ++phy_reads;", None, (
            "                    f.snapshot=m.wr?data:backing[m.image];\n"
            "                    if(media_corrected(x)) {\n"
            "                        need(!m.wr&&m.image==BSrc0&&l==2&&f.snapshot==uploaded_code[BSrc0],\n"
            "                             \"correctable RS1 symbol did not belong to first genuine B lower READ\");\n"
            "                        f.snapshot=corrected_wire_code(f.snapshot);\n"
            "                    }\n"
            "                    if(m.wr) ++phy_writes;\n"
            "                    else {\n"
            "                        ++phy_reads;\n"
            "                        if(payload_read(x)) ++jobs[media_job(x)].payload_phy_reads;\n"
            "                    }"
        )),
    ("                    need(!m.wr&&x==payload_event(0,5)&&l==3&&backing[BSrc1]==uploaded_code[BSrc1],", None, (
            "                    need(!m.wr&&x==payload_event(0,first_upper)&&l==3&&backing[BSrc1]==uploaded_code[BSrc1],"
        )),
    ("                if(m.wr){need(backing[m.image]==initial_code[m.image],\"premature physical WRITE modification\");backing[m.image]=f.snapshot;}", None, (
            "                if(media_corrected(x)) {\n"
            "                    auto& j=jobs[0];\n"
            "                    const auto clean=uploaded_code[BSrc0];\n"
            "                    const auto wire=unpack<72>(d.phy_cpl_rcode[l]);\n"
            "                    unsigned differences=0;\n"
            "                    for(unsigned i=0;i<wire.size();++i) differences+=wire[i]!=clean[i];\n"
            "                    need(m.image==BSrc0&&!m.wr&&l==2&&!j.phy_corrected&&!media_failed(x)\n"
            "                         &&backing[BSrc0]==clean&&wire[injected_symbol]==(clean[injected_symbol]^injected_delta)\n"
            "                         &&differences==1,\n"
            "                         \"corrected mode did not return one real corrupted RS1 symbol on its owned PHY token\");\n"
            "                    ++j.phy_corrected;\n"
            "                }\n"
            "                if(m.wr){need(backing[m.image]==initial_code[m.image],\"premature physical WRITE modification\");backing[m.image]=f.snapshot;}"
        )),
    ("constexpr unsigned full_lower_prefix=(lower_literal_bytes/8)*8;\n", None, (
            "constexpr unsigned first_upper=5, corrected_retry=1, injected_symbol=24;\n"
            "constexpr Byte injected_delta=1;\n"
            "constexpr unsigned full_lower_prefix=(lower_literal_bytes/8)*8;\n"
        )),
    ("    void sample_stock_req(Job *j) {", "    Event route_for(unsigned c,bool request) {", (
            "    void snapshot_scope_edge(Job* j) {\n"
            "        const bool busy=snapshot_owner&&snapshot_owner->outstanding_payload.has_value();\n"
            "        need(bool(d.snapshot_scope_active)==bool(snapshot_owner)&&bool(d.snapshot_idle)==!busy\n"
            "             &&d.snapshot_valid_mask==origin_mask()&&bool(d.snapshot_media_error)==snapshot_failed\n"
            "             &&!d.snapshot_protocol_fault,\n"
            "             \"snapshot state or valid mask diverged from the actual matched clean-payment ledger\");\n"
            "        if(snapshot_owner)\n"
            "            need(j==snapshot_owner&&d.scope_live&&d.selected_slot==j->slot()&&\n"
            "                 d.selected_source_epoch==j->source_epoch()&&d.selected_group_epoch==j->epoch(),\n"
            "                 \"physical snapshot retained foreign scope or changed stock/source identity\");\n"
            "        if(d.route_joint_fire) {\n"
            "            need(j&&!j->host&&d.host_bind_fire&&d.tile_bind_fire&&d.loan_valid&&d.loan_ready\n"
            "                 &&!snapshot_owner&&!d.scope_live&&!d.scope_clear_fire\n"
            "                 &&!origin_mask()&&!snapshot_failed&&!busy&&!d.snapshot_demand_fire\n"
            "                 &&!bit(d.bridge_req_valid,payload_client)&&!bit(d.bridge_rsp_valid,payload_client),\n"
            "                 \"snapshot authority did not open atomically on the previously checked original joint grant\");\n"
            "            snapshot_owner=j;\n"
            "        }\n"
            "        if(d.scope_clear_fire) {\n"
            "            need(j&&snapshot_owner==j&&j->cleared==1&&!busy&&origin_mask()==3&&!snapshot_failed\n"
            "                 &&!d.snapshot_demand_fire&&!bit(d.bridge_req_valid,payload_client)\n"
            "                 &&!bit(d.bridge_rsp_valid,payload_client),\n"
            "                 \"snapshot authority closed without the matching checked source release or left real c6 debt\");\n"
            "            snapshot_owner=nullptr;\n"
            "            clean_origin={};\n"
            "        }\n"
            "    }\n"
            "    void sample_stock_req(Job *j) {\n"
            "        const bool admitted=bit(d.guard_req_valid&d.guard_req_ready,payload_port);\n"
            "        need(bool(d.snapshot_demand_fire)==admitted&&\n"
            "             bool(d.snapshot_hit_fire|d.snapshot_miss_fire)==admitted&&\n"
            "             !(d.snapshot_hit_fire&&d.snapshot_miss_fire),\n"
            "             \"demand hit/miss observation was not the actual original c6 intake\");\n"
            "        for(unsigned p=0;p<3;++p)if(bit(d.guard_req_valid,p)) {\n"
            "            need(j&&j->host==1&&j->launches==1&&j->guard<j->n_guard(),\"unowned stock guard request\");\n"
            "            const auto x=stock_event(j->index,j->guard);const auto &m=event[x];\n"
            "            const unsigned tag=j->guard<4?2*j->index+j->guard%2:0xd0;\n"
            "            need(d.scope_live&&d.selected_slot==j->slot()&&d.selected_source_epoch==j->source_epoch()\n"
            "                 &&d.selected_group_epoch==j->epoch()&&wanted_original(x),\n"
            "                 \"canonical metadata/payload offer lacked its independently retained selected scope\");\n"
            "            need(m.client==first_stock+p&&d.guard_beat[p]==(physical[m.image]>>6)&&\n"
            "                 d.guard_tag[p]==tag&&d.guard_op[p]==(m.wr?write:read)&&d.guard_strobe[p]==(m.wr?~Quad(0):0)&&\n"
            "                 unpack<64>(d.guard_data[p])==(m.wr?event_data(x):Beat{})&&\n"
            "                 (p!=payload_port||j->child==1)&&!debt[x].tag,\n"
            "                 \"real stock publisher/fetch/payload guard offered foreign low-pool beat/tag or data\");\n"
            "            if(p==payload_port) {\n"
            "                const unsigned n=payload_ordinal(x), half=payload_half(x);\n"
            "                auto& t=j->payload[n];\n"
            "                need(snapshot_owner==j&&!snapshot_failed&&!j->outstanding_payload&&!t.tag&&!t.paid\n"
            "                     &&j->requests==n+1&&j->returned==n\n"
            "                     &&addr(j->index)+reads[n].off>=physical[m.image]\n"
            "                     &&addr(j->index)+reads[n].off+(1u<<reads[n].size)<=physical[m.image]+64,\n"
            "                     \"snapshot did not receive exactly one originally requested aligned slice under the selected grant\");\n"
            "                if(admitted) {\n"
            "                    const auto origin=clean_origin[half];\n"
            "                    const bool miss=!origin;\n"
            "                    need(bool(d.snapshot_miss_fire)==miss&&bool(d.snapshot_hit_fire)==!miss\n"
            "                         &&wanted_physical(x)==miss&&!bit(d.bridge_req_valid,payload_client)\n"
            "                         &&!bit(d.bridge_rsp_valid,payload_client)&&!bit(d.guard_rsp_valid,payload_port),\n"
            "                         \"a miss bypassed registered ownership or a hit was not sourced by a matching earlier real clean return\");\n"
            "                    if(origin) {\n"
            "                        need(media_job(*origin)==j->index&&event[*origin].image==m.image&&\n"
            "                             payload_ordinal(*origin)<n&&debt[*origin].phy&&debt[*origin].returned\n"
            "                             &&j->payload[payload_ordinal(*origin)].paid&&!media_failed(*origin)&&!media_corrected(*origin),\n"
            "                             \"hit had no earlier paid clean image for this slot/source/group and beat\");\n"
            "                    } else debt[x].tag=tag; // Expected offer, not actual lower admission or payment.\n"
            "                    t.tag=tag;t.miss=miss;t.clean_origin=origin;t.accepted_cycle=cycles;\n"
            "                    j->outstanding_payload=n;\n"
            "                    if(miss)++j->payload_misses;else ++j->payload_hits;\n"
            "                }\n"
            "            } else if(bit(d.guard_req_ready,p)) debt[x].tag=tag;\n"
            "            if(bit(d.guard_req_ready,p)){++j->guard;++guard_transfers[p];}\n"
            "        }\n"
            "    }\n"
            "    void sample_stock_rsp(Job *j) {\n"
            "        for(unsigned p=0;p<3;++p)if(bit(d.guard_rsp_valid,p)) {\n"
            "            need(j&&j->guard_done<j->guard&&j->guard_done<j->n_guard(),\"unsolicited stock guard return\");\n"
            "            const auto x=stock_event(j->index,j->guard_done);const auto &m=event[x];\n"
            "            const bool corrected=media_corrected(x);\n"
            "            if(p==payload_port) {\n"
            "                const unsigned n=payload_ordinal(x);\n"
            "                need(m.client==payload_client&&snapshot_owner==j&&j->outstanding_payload==n&&n<j->n_reads(),\n"
            "                     \"snapshot returned a payload result without its exact outstanding original c6 request\");\n"
            "                auto& t=j->payload[n];\n"
            "                need(t.tag==unsigned(d.guard_rsp_tag[p])&&!t.paid&&cycles>t.accepted_cycle\n"
            "                     &&(t.miss?(debt[x].returned&&t.guard_paid_cycle&&cycles>*t.guard_paid_cycle):\n"
            "                        (t.clean_origin&&!t.guard_paid_cycle&&clean_origin[payload_half(x)]==t.clean_origin&&\n"
            "                         !debt[x].tag&&!bit(d.bridge_req_valid,payload_client)&&!bit(d.bridge_rsp_valid,payload_client)))\n"
            "                     &&bit(d.guard_rsp_corrected,p)==corrected,\n"
            "                     \"original c6 response spent the wrong debt, reused a bad correction, or created lower work on a hit\");\n"
            "                if(bit(d.guard_rsp_ready,p)) {\n"
            "                    t.paid=true;j->outstanding_payload.reset();\n"
            "                    if(corrected)++j->guard_corrected;\n"
            "                }\n"
            "            } else {\n"
            "                need(debt[x].tag==unsigned(d.guard_rsp_tag[p])&&debt[x].returned&&!debt[x].upstream&&\n"
            "                     !bit(d.guard_rsp_corrected,p),\n"
            "                     \"direct stock metadata return lost its existing exact physical payment\");\n"
            "                if(bit(d.guard_rsp_ready,p))debt[x].upstream=true;\n"
            "            }\n"
            "            need(m.client==first_stock+p&&d.guard_rsp_op[p]==(m.wr?write:read)&&\n"
            "                 bit(d.guard_rsp_error,p)==media_failed(x)&&unpack<64>(d.guard_rsp_data[p])==terminal_data(x),\n"
            "                 \"original stock return changed the entire typed image, opcode or modeled media error\");\n"
            "            if(bit(d.guard_rsp_ready,p)){++j->guard_done;++guard_returns[p];}\n"
            "        }\n"
            "    }\n"
        )),
    ("        for(unsigned c=0;c<first_patrol;++c) {\n            if(bit(d.bridge_req_valid,c)) {", None, (
            "        const bool actual_payload_pay=bit(d.bridge_rsp_fire,payload_client);\n"
            "        need(bool(d.snapshot_guard_pay_fire)==actual_payload_pay\n"
            "             &&(!d.snapshot_fill_fire||actual_payload_pay),\n"
            "             \"snapshot payment/fill did not correspond to an actual final lower return handshake\");\n"
            "        if(active&&active->outstanding_payload) {\n"
            "            const auto& t=active->payload[*active->outstanding_payload];\n"
            "            if(!t.miss)\n"
            "                need(!bit(d.bridge_req_valid|d.bridge_rsp_valid,payload_client)&&!d.snapshot_fill_fire,\n"
            "                     \"cached logical observation admitted a real speculative c6 command while its original reply was owed\");\n"
            "        }\n"
            "        for(unsigned c=0;c<first_patrol;++c) {\n"
            "            if(bit(d.bridge_req_valid,c)) {"
        )),
    ("                if(x==Events&&c>=first_stock&&!bit(d.bridge_req_fire,c))continue;", None, (
            "                if(x==Events&&c>=first_stock&&c!=payload_client&&!bit(d.bridge_req_fire,c))continue;"
        )),
    ("                if(bit(d.bridge_req_fire,c))debt[x].forwarded=true;", None, (
            "                if(c==payload_client) {\n"
            "                    need(active&&snapshot_owner==active&&active->index==media_job(x)\n"
            "                         &&active->outstanding_payload==payload_ordinal(x)&&!snapshot_failed,\n"
            "                         \"actual c6 guard offer did not follow the exact accepted original miss owner\");\n"
            "                    const auto& t=active->payload[payload_ordinal(x)];\n"
            "                    need(t.miss&&t.tag==debt[x].tag&&cycles>t.accepted_cycle&&!t.guard_paid_cycle,\n"
            "                         \"actual c6 physical request did not follow a previously sampled miss tuple\");\n"
            "                }\n"
            "                if(bit(d.bridge_req_fire,c))debt[x].forwarded=true;"
        )),
    ("                     !bit(d.bridge_rsp_corrected,c)&&bit(d.bridge_rsp_error,c)==media_failed(x)&&", None, (
            "                     bit(d.bridge_rsp_corrected,c)==media_corrected(x)&&bit(d.bridge_rsp_error,c)==media_failed(x)&&"
        )),
    ("                if(fill_write(x)){\n                    const auto s=fill_slot(x);", None, (
            "                if(c==payload_client) {\n"
            "                    need(active&&snapshot_owner==active&&media_job(x)==active->index&&\n"
            "                         active->outstanding_payload==payload_ordinal(x)&&!snapshot_failed\n"
            "                         &&!bit(d.guard_rsp_valid,payload_port),\n"
            "                         \"actual lower return did not own the exact prior registered c6 miss and reply boundary\");\n"
            "                    auto& j=*active;\n"
            "                    auto& t=j.payload[payload_ordinal(x)];\n"
            "                    const unsigned half=payload_half(x);\n"
            "                    const bool clean=!media_failed(x)&&!media_corrected(x);\n"
            "                    need(t.miss&&t.tag==debt[x].tag&&!t.guard_paid_cycle&&!t.clean_origin&&!clean_origin[half]\n"
            "                         &&bool(d.snapshot_fill_fire)==clean,\n"
            "                         \"snapshot allocated without one matching genuine clean uncorrected physical payment\");\n"
            "                    t.guard_paid_cycle=cycles;++j.payload_guard_pays;\n"
            "                    if(clean){clean_origin[half]=x;++j.payload_fills;}\n"
            "                    if(media_failed(x))snapshot_failed=true;\n"
            "                }\n"
            "                if(fill_write(x)){\n"
            "                    const auto s=fill_slot(x);"
        )),
    ("                     !bit(d.lane_native_rsp_corrected,l)&&bit(d.lane_native_rsp_error,l)==media_failed(x)&&", None, (
            "                     bit(d.lane_native_rsp_corrected,l)==media_corrected(x)&&bit(d.lane_native_rsp_error,l)==media_failed(x)&&"
        )),
    ("            const bool failed=j.media_error()&&j.returned==5;", None, (
            "            const auto x=payload_event(j.index,j.returned);\n"
            "            const bool failed=media_failed(x),corrected=media_corrected(x);"
        )),
    ("            need(bool(d.src_error)==failed&&!d.src_corrected&&d.src_value==expected&&\n                 (!failed||debt[payload_event(j.index,5)].upstream),\n                 \"raw Snappy input did not originate in the exact matching media slice/error\");\n            if(d.src_rsp_ready){++j.returned;if(!failed)j.read_bytes+=1u<<slice.size;}", None, (
            "            need(bool(d.src_error)==failed&&bool(d.src_corrected)==corrected&&d.src_value==expected&&original_paid(x),\n"
            "                 \"raw Snappy input did not originate in an actual matching original c6 response with its exact paid data/status\");\n"
            "            if(d.src_rsp_ready){\n"
            "                ++j.returned;\n"
            "                if(!failed)j.read_bytes+=1u<<slice.size;\n"
            "                if(corrected) {\n"
            "                    need(j.guard_corrected==1&&j.phy_corrected==1&&!j.src_corrected&&d.payload_corrected_pulse,\n"
            "                         \"corrected source fragment was not the exact earlier real physical/guard correction\");\n"
            "                    ++j.src_corrected;\n"
            "                }\n"
            "            }"
        )),
    ("        need(!d.feed_error||(j.media_error()&&debt[payload_event(j.index,5)].phy),", None, (
            "        need(!d.feed_error||(j.media_error()&&debt[payload_event(j.index,first_upper)].phy),"
        )),
    ("             !d.scope_valid&&!d.scope_live&&!d.scope_reserve_fire&&!d.route_joint_fire&&!d.scope_clear_fire,\n             \"cold format leaked hidden host, stock bind, actual loan/KMU or native demand\");", None, (
            "             !d.scope_valid&&!d.scope_live&&!d.scope_reserve_fire&&!d.route_joint_fire&&!d.scope_clear_fire&&\n"
            "             !d.snapshot_scope_active&&d.snapshot_idle&&!d.snapshot_valid_mask&&!d.snapshot_media_error&&\n"
            "             !d.snapshot_demand_fire&&!d.snapshot_hit_fire&&!d.snapshot_miss_fire&&!d.snapshot_guard_pay_fire&&\n"
            "             !d.snapshot_fill_fire&&!d.payload_corrected_pulse&&!snapshot_owner,\n"
            "             \"cold format leaked hidden host, stock bind, actual loan/KMU, snapshot or native demand\");"
        )),
    ("            if(!d.media_open)close_cold();", None, (
            "            need(bool(d.payload_corrected_pulse)==bool(d.src_rsp_valid&&d.src_rsp_ready&&d.src_corrected)\n"
            "                 &&(!d.payload_corrected_pulse||(mode==CorrectedFirst&&active==&jobs[0])),\n"
            "                 \"real original stock correction pulse was lost, moved, or spuriously derived from a hit\");\n"
            "            if(!d.media_open)close_cold();"
        )),
    ("            host_edges();observe_composition();\n            auto* j=active;", None, (
            "            host_edges();observe_composition();\n"
            "            auto* j=active;\n"
            "            snapshot_scope_edge(j);"
        )),
    ("    void verify_media_and_roles() {", "    void run_upper_read(Job& j) {", (
            "    void verify_media_and_roles() {\n"
            "        const bool good=successful(mode);\n"
            "        for(unsigned l=0;l<lanes;++l)need(!live[l]&&lane_cursor[l]==lane_count[l],\"unpaid or missing real striped native packet\");\n"
            "        for(unsigned k=0;k<Events;++k) {\n"
            "            const auto x=Event(k);\n"
            "            const bool lower=wanted_physical(x),original=wanted_original(x);\n"
            "            need(debt[x].tag.has_value()==lower&&debt[x].guard==lower&&debt[x].phy==lower&&\n"
            "                 debt[x].native==lower&&debt[x].forwarded==lower&&debt[x].returned==lower&&\n"
            "                 debt[x].upstream==(original&&!payload_read(x))&&debt[x].captured==fill_write(x),\n"
            "                 \"host upload, selected metadata or actual snapshot MISS did not close all real physical debts exactly\");\n"
            "            if(payload_read(x)){\n"
            "                const auto& t=jobs[media_job(x)].payload[payload_ordinal(x)];\n"
            "                need(t.tag.has_value()==original&&t.paid==original&&t.miss==lower&&\n"
            "                     t.clean_origin.has_value()==(original&&!lower)&&t.guard_paid_cycle.has_value()==lower,\n"
            "                     \"an original c6 hit was skipped, created physical work or falsely marked a missing lower response settled\");\n"
            "            }\n"
            "        }\n"
            "        const unsigned physical_reads=good?(mode==CorrectedFirst?9u:8u):4u;\n"
            "        const unsigned physical_writes=good?8u:6u;\n"
            "        need(!aw_offer&&!aw_live&&!held_b&&!held_loan&&d.exchange_filter_idle==15&&\n"
            "             guard_transfers==guard_returns&&guard_transfers==(good?std::array<unsigned,3>{4,4,20}:\n"
            "                                                                 std::array<unsigned,3>{2,2,6})&&\n"
            "             phy_reads==physical_reads&&phy_writes==physical_writes&&phy_errors==unsigned(!good)&&\n"
            "             native_retire==physical_reads+physical_writes&&guard_admits==native_retire&&contender_hold>=11&&\n"
            "             i_req==i_ret&&d_req==d_ret&&paid_backing_stores==(good?4u:2u)&&\n"
            "             retained_board_post==(good?32u:16u)&&refused_old_certificate==(good?8u:4u),\n"
            "             \"independent original logical, real per-client/stripe and physically paid totals did not reconcile\");\n"
            "        for(unsigned s=0;s<2;++s){\n"
            "            const auto& u=upload[s];\n"
            "            need(u.arms==1&&u.aw==1&&u.w==2&&u.b==1&&u.captures==2&&u.guard_req==2&&\n"
            "                 u.guard_rsp==2&&u.writer_rsp==2&&u.physical_hold[0]>=9&&u.physical_hold[1]>=9&&u.b_hold>=9&&\n"
            "                 u.loans==unsigned(good||s==1)&&u.release_req==unsigned(good)&&u.release_checks==unsigned(good),\n"
            "                 \"a nonselected upload gained a loan/release or selected actual slot lacked full accepted physical accounting\");\n"
            "            for(unsigned i=0;i<2;++i)\n"
            "                need(backing[src_image(s,i)]==uploaded_code[src_image(s,i)]&&\n"
            "                     backing[meta_image(s,i)]==(good||s==1?encode(descriptor(1-s,i)):initial_code[meta_image(s,i)]),\n"
            "                     \"selected job changed the wrong resident data or metadata backing\");\n"
            "        }\n"
            "        need(jobs[0].peer_resident_samples>=hold&&!d.span_busy&&!d.span_rsp_valid&&\n"
            "             (good?(pre_hold>=11&&pre_i_paid==1&&pre_d_paid==1&&pre_dcr_paid==1&&\n"
            "                    !snapshot_owner&&!origin_mask()&&!snapshot_failed&&!d.snapshot_scope_active):\n"
            "                   (!pre_hold&&!pre_i_paid&&!pre_d_paid&&!pre_dcr_paid&&!jobs[1].host&&!jobs[1].reserved&&!jobs[1].guard&&\n"
            "                    snapshot_owner==&jobs[0]&&snapshot_failed&&origin_mask()==1&&d.snapshot_scope_active&&\n"
            "                    d.snapshot_media_error&&d.snapshot_valid_mask==1)),\n"
            "             \"missing resident A witness, authentic restart governor or isolation of parked B snapshot\");\n"
            "    }\n"
            "    void run_corrected_retry(Job& j) {\n"
            "        const auto first=payload_event(j.index,0),retry=payload_event(j.index,corrected_retry);\n"
            "        const auto l=stripe(event[retry].image);\n"
            "        phase=\"corrected first B lower return did not allocate; hold real lower reissue\";\n"
            "        until([&]{return has_phy(retry)&&j.src_corrected==1;},\n"
            "              \"real second original lower demand did not cause its own matching accepted PHY READ after correction\");\n"
            "        const auto token=*live[l]->token;\n"
            "        auto& t=j.payload[corrected_retry];\n"
            "        for(unsigned n=0;n<hold;++n) {\n"
            "            need(l==2&&has_phy(retry)&&live[l]->token==token&&!j.release_retry&&snapshot_owner==&j\n"
            "                 &&d.snapshot_scope_active&&!d.snapshot_valid_mask&&!origin_mask()&&!d.snapshot_media_error\n"
            "                 &&!d.snapshot_fill_fire&&!bit(d.phy_cpl_valid,l)&&!d.phy_cpl_error\n"
            "                 &&j.phy_corrected==1&&j.guard_corrected==1&&j.src_corrected==1\n"
            "                 &&debt[first].phy&&debt[first].native&&debt[first].returned&&original_paid(first)\n"
            "                 &&debt[retry].guard&&!debt[retry].phy&&!debt[retry].returned&&t.miss&&!t.clean_origin&&!t.paid\n"
            "                 &&j.requests==2&&j.returned==1&&j.guard_done==5&&j.payload_misses==2&&!j.payload_hits\n"
            "                 &&j.payload_guard_pays==1&&!j.payload_fills&&j.read_bytes==8&&j.bytes_fed<=8&&j.decoded_bytes<=5\n"
            "                 &&!j.commits&&!j.n_banks&&!d.engine_terminal_fire&&!d.raw_valid&&!d.feed_error,\n"
            "                 \"held physical reissue leaked fabricated snapshot allocation, extra feed data or completion credit\");\n"
            "            ++j.retry_hold;tick();\n"
            "        }\n"
            "        phase=\"original second B lower demand pays real clean return and allocates\";\n"
            "        j.release_retry=true;\n"
            "        until([&]{return original_paid(retry)&&j.returned>=2;},\n"
            "              \"second B lower source fragment never received the paid clean reacquisition\");\n"
            "        need(debt[retry].phy&&debt[retry].native&&debt[retry].returned&&t.guard_paid_cycle\n"
            "             &&clean_origin[0]==retry&&!clean_origin[1]&&d.snapshot_valid_mask==1\n"
            "             &&j.payload_guard_pays==2&&j.payload_fills==1&&j.phy_corrected==1\n"
            "             &&j.guard_corrected==1&&j.src_corrected==1&&backing[BSrc0]==uploaded_code[BSrc0],\n"
            "             \"second real lower READ did not solely authorize the reusable clean original snapshot\");\n"
            "    }\n"
        )),
    ("        const auto upper_event=payload_event(j.index,5);", None, (
            "        const auto upper_event=payload_event(j.index,first_upper);"
        )),
    ("                 !debt[upper_event].phy&&!debt[upper_event].native&&!debt[upper_event].returned&&!debt[upper_event].upstream&&", None, (
            "                 !debt[upper_event].phy&&!debt[upper_event].native&&!debt[upper_event].returned&&!original_paid(upper_event)&&\n"
            "                 snapshot_owner==&j&&d.snapshot_valid_mask==1&&!d.snapshot_media_error&&!d.snapshot_fill_fire&&"
        )),
    ("                 debt[upper_event].returned&&debt[upper_event].upstream&&j.requests==6&&j.returned==6&&", None, (
            "                 debt[upper_event].returned&&original_paid(upper_event)&&j.requests==6&&j.returned==6&&\n"
            "                 snapshot_owner==&j&&snapshot_failed&&d.snapshot_media_error&&d.snapshot_valid_mask==1&&"
        )),
    ("        j.release_first=true;\n        run_upper_read(j);", None, (
            "        j.release_first=true;\n"
            "        const bool corrected=mode==CorrectedFirst&&j.index==0;\n"
            "        if(corrected)run_corrected_retry(j);\n"
            "        run_upper_read(j);"
        )),
    ("        if(!bad)active=nullptr; // A failed result still owns its held scope through process exit.", None, (
            "        const unsigned physical_payload=2+unsigned(corrected);\n"
            "        need(!j.outstanding_payload&&j.requests==j.n_reads()&&j.payload_misses==physical_payload\n"
            "             &&j.payload_hits==j.n_reads()-physical_payload&&j.payload_phy_reads==physical_payload\n"
            "             &&j.payload_guard_pays==physical_payload&&j.payload_fills==(bad?1u:2u)\n"
            "             &&j.phy_corrected==unsigned(corrected)&&j.guard_corrected==unsigned(corrected)\n"
            "             &&j.src_corrected==unsigned(corrected)&&j.retry_hold==(corrected?hold:0),\n"
            "             \"original payload demand, actual misses, corrected replay avoidance or snapshot retire did not reconcile\");\n"
            "        if(!bad)active=nullptr; // A failed result still owns its held scope through process exit."
        )),
    ("                 <<\" ref0=\"<<refs_closed[0]", None, (
            "\n"
            "                 <<\" hits_b=\"<<b.payload_hits<<\" hits_a=\"<<a.payload_hits\n"
            "                 <<\" misses_b=\"<<b.payload_misses<<\" misses_a=\"<<a.payload_misses\n"
            "                 <<\" fill_b=\"<<b.payload_fills<<\" fill_a=\"<<a.payload_fills\n"
            "                 <<\" c6_phy_b=\"<<b.payload_phy_reads<<\" c6_phy_a=\"<<a.payload_phy_reads\n"
            "                 <<\" c6_pay_b=\"<<b.payload_guard_pays<<\" c6_pay_a=\"<<a.payload_guard_pays\n"
            "                 <<\" phy_corrected=\"<<b.phy_corrected+a.phy_corrected\n"
            "                 <<\" original_guard_corrected=\"<<b.guard_corrected+a.guard_corrected\n"
            "                 <<\" source_corrected=\"<<b.src_corrected+a.src_corrected\n"
            "                 <<\" corrected_retry_hold=\"<<b.retry_hold+a.retry_hold\n"
            "                 <<\" ref0=\"<<refs_closed[0]"
        )),
    ("        if(mode==Good)run_job(jobs[1]);\n        verify_media_and_roles();\n        report(mode==Good?\"mounted\":\"upper_b_read_media_error\");", None, (
            "        if(successful(mode))run_job(jobs[1]);\n"
            "        verify_media_and_roles();\n"
            "        report(mode==Good?\"mounted\":mode==CorrectedFirst?\"corrected_first_b_read\":\"upper_b_read_media_error\");"
        )),
    ("        else if(flag==\"--wrong-first\")mode=Wrong;\n        else{std::cerr<<\"unknown P105 mode \"", None, (
            "        else if(flag==\"--corrected-first-b-read\")mode=CorrectedFirst;\n"
            "        else if(flag==\"--wrong-first\")mode=Wrong;\n"
            "        else{std::cerr<<\"unknown P106 mode \""
        )),
)


def only_at(data: bytes, anchor: bytes) -> int:
    at = data.find(anchor)
    if not anchor or at < 0 or data.find(anchor, at + len(anchor)) >= 0:
        raise ValueError(f"nonunique P105 C++ anchor {anchor[:80]!r}")
    return at


def project(raw: bytes) -> bytes:
    if sha256(raw).hexdigest() != SOURCE_SHA256:
        raise ValueError("wrong exact P105 generated C++ input")
    work = raw
    inverse = []
    for start, end, replacement in PATCHES:
        anchor = start.encode("ascii")
        first = only_at(work, anchor)
        last = first + len(anchor) if end is None else only_at(work, end.encode("ascii"))
        if last <= first:
            raise ValueError("reversed P105 fixture anchors")
        old = work[first:last]
        new = replacement.encode("ascii")
        inverse.append((first, old, new))
        work = work[:first] + new + work[last:]
    restore = work
    for first, old, new in reversed(inverse):
        after = first + len(new)
        if restore[first:after] != new:
            raise ValueError("P106 inverse could not identify its exact replacement")
        restore = restore[:first] + old + restore[after:]
    if restore != raw or len(work) != OUTPUT_BYTES or sha256(work).hexdigest() != OUTPUT_SHA256:
        raise ValueError("P106 driver output SHA/size or exact ancestor restoration changed")
    return work


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path, nargs="?")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check == (args.out is not None):
        parser.error("provide either --check or a fresh output directory")
    if args.source.name != SOURCE or args.source.is_symlink() or not args.source.is_file():
        parser.error("expected the exact regular P105 generated C++ input")
    try:
        output = project(args.source.read_bytes())
        if not args.check:
            args.out.mkdir()
            with (args.out / OUTPUT).open("xb") as stream:
                stream.write(output)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(OUTPUT_SHA256, len(output), OUTPUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
