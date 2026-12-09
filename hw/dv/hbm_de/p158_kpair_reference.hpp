// SPDX-License-Identifier: Apache-2.0
#ifndef P158_KPAIR_REFERENCE_HPP
#define P158_KPAIR_REFERENCE_HPP

#include <array>
#include <cstdint>

namespace p158 {
constexpr unsigned rows=2, m=4, n=4, k=8, lanes=8;
constexpr std::array<unsigned,rows> address_rows{3,6};
constexpr std::array<unsigned,rows> bank_word{24,48};
using Row=std::array<std::uint64_t,lanes>;
using Operands=std::array<Row,rows>;
using Tile=std::array<std::array<std::int32_t,n>,m>;

constexpr std::uint8_t raw_byte(unsigned s, unsigned lane, unsigned kk) {
    const unsigned mix=(s+2u)*(lane+3u)*(kk+5u)+lane*lane*3u+kk*kk*7u
                       +s*(11u+3u*lane+kk*kk)+29u;
    return static_cast<std::uint8_t>(static_cast<int>(mix%23u)-11);
}

constexpr Operands build_inputs() {
    Operands a{};
    for(unsigned s=0;s<rows;++s)
        for(unsigned l=0;l<lanes;++l)
            for(unsigned kk=0;kk<k;++kk)
                a[s][l]|=std::uint64_t(raw_byte(s,l,kk))<<(8u*kk);
    return a;
}

constexpr int signed_lane(std::uint64_t bits,unsigned kk) {
    const unsigned x=unsigned(bits>>(8u*kk))&0xffu;
    return x<128u?static_cast<int>(x):static_cast<int>(x)-256;
}

// Score the byte stream from the two stock store operands. Independently
// unpack signed terms and sum without using modeled array partial results.
constexpr Tile evaluate(const Operands& p,unsigned start,unsigned end) {
    Tile out{};
    for(unsigned i=0;i<m;++i)
        for(unsigned j=0;j<n;++j)
            for(unsigned s=start;s<end;++s)
                for(unsigned kk=0;kk<k;++kk)
                    out[i][j]+=signed_lane(p[s][i],kk)*signed_lane(p[s][m+j],kk);
    return out;
}

constexpr auto operands=build_inputs();
constexpr auto expected=evaluate(operands,0,rows);
constexpr auto first_only=evaluate(operands,0,1);
constexpr auto second_only=evaluate(operands,1,2);
constexpr bool discriminates() {
    unsigned lower=0, upper=0, duplicated=0, negatives=0, positives=0;
    for(unsigned i=0;i<m;++i)
        for(unsigned j=0;j<n;++j) {
            lower+=expected[i][j]!=first_only[i][j];
            upper+=expected[i][j]!=second_only[i][j];
            duplicated+=expected[i][j]!=2*first_only[i][j];
            positives+=expected[i][j]>0;
            negatives+=expected[i][j]<0;
        }
    return lower>=12&&upper>=12&&duplicated>=12&&positives&&negatives;
}
static_assert(discriminates(),"fixture must distinguish K16 from partial and duplicated K8");

}
#endif
