// SPDX-License-Identifier: Apache-2.0
#include "dxa_cold_kpair_second_tmem_evidence.h"

#include <cstdio>
#include <cstdlib>

namespace {
using namespace vortex::dxa::cold_kpair::sim;
unsigned checks=0;
void ck(bool good,const char* why) {
    if(!good) {
        std::fprintf(stderr,"P245 native audit %u: %s\n",checks,why);
        std::exit(1);
    }
    ++checks;
}
std::array<NativeSecondStockSample,4> fixture(bool retire) {
    return {{
        {6,std::uint8_t(retire),true,false,retire?0x8800402002ull:0x0800402002ull,0,0},
        {7,0,false,false,0,0x810008000ull,0},
        {9,2,true,false,0x0800402002ull,0,0},
        {10,0,false,true,0,retire?0xd10000000ull:0x810008000ull,retire?0ull:0x104002010020003ull},
    }};
}
} // namespace

int main() {
    for(bool retire:{false,true}) {
        NativeSecondStockTrace trace;
        const auto expected=fixture(retire);
        for(const auto& sample:expected)
            ck(append_second_stock_sample(trace,sample,retire),"four exact separate raw operations and registered replies");
        ck(!append_second_stock_sample(trace,expected[3],retire),"duplicate or extra operation fails");
        for(unsigned index=0;index<4;++index)
            for(unsigned field=0;field<8;++field) {
                NativeSecondStockTrace test;
                for(unsigned p=0;p<index;++p)
                    ck(append_second_stock_sample(test,expected[p],retire),"only real earlier samples advance");
                auto mutated=expected[index];
                switch(field) {
                    case 0: mutated.cycle=index?expected[index-1].cycle:0;break;
                    case 1: mutated.command=!mutated.command;break;
                    case 2: mutated.op^=2;break;
                    case 3: mutated.request^=1;break;
                    case 4: mutated.response^=1;break;
                    case 5: mutated.query_valid=!mutated.query_valid;break;
                    case 6: mutated.query_entry^=1;break;
                    case 7:
                        if(index==0 || index==2) mutated.request^=1ull<<39;
                        else mutated.response^=1ull<<35;
                        break;
                    default: std::abort();
                }
                ck(!append_second_stock_sample(test,mutated,retire) && test.size==index,
                   "a stale, unknown-shaped or absent payment isn't evidence");
            }
    }
    std::printf("P245_NATIVE_STOCK_EVIDENCE_PASS checks=%u\n",checks);
}
