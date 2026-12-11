// SPDX-License-Identifier: Apache-2.0

#include "dxa_cold_kpair_sim_runner.h"

#include <cstdio>

using namespace vortex::dxa::cold_kpair::sim;

int main() {
    using T=SecondWritebackTerminal;
    constexpr SecondWritebackReceipt good{91,0x24,0,0,0xff,true,{}};
    constexpr SecondWritebackReceipt load_failed{91,0x24,1,0,0,false,{}};
    constexpr SecondWritebackReceipt store_failed{91,0x24,2,5,0,true,{}};
    static_assert(second_writeback_terminal(good)==T::stored);
    static_assert(second_writeback_terminal(load_failed)==T::device_failure);
    static_assert(second_writeback_terminal(store_failed)==T::device_failure);
    unsigned checks=0;
    for(unsigned status=0;status<4;++status)
        for(unsigned st_status=0;st_status<8;++st_status)
            for(unsigned paid=0;paid<2;++paid)
                for(unsigned mask=0;mask<256;++mask)
                    for(unsigned carries_data=0;carries_data<2;++carries_data) {
                        auto v=good;
                        v.status=static_cast<std::uint8_t>(status);
                        v.st_status=static_cast<std::uint8_t>(st_status);
                        v.st_paid=paid!=0; v.mask=static_cast<std::uint8_t>(mask);
                        v.tile_data[7]=static_cast<std::uint8_t>(carries_data);
                        auto want=T::invalid;
                        if(status==0 && st_status==0 && paid && mask==255) want=T::stored;
                        else if(mask==0 && !carries_data && ((status==1 && !paid && st_status==0) ||
                                (status==2 && paid && st_status==5))) want=T::device_failure;
                        if(second_writeback_terminal(v)!=want) return 1;
                        ++checks;
                    }
    std::printf("P238_TYPED_WRITEBACK_TERMINAL_PASS checks=%u\n",checks);
}
