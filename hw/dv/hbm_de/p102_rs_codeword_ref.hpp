// SPDX-License-Identifier: Apache-2.0
// Independent RS reference from the exact P95 host-fill fixture.
template<class Wide,std::size_t N>
void pack(Wide& out,const std::array<Byte,N>& data) {
    static_assert(N%4==0);
    for(unsigned i=0;i<N;i+=4)
        out[i/4]=std::uint32_t(data[i]) | (std::uint32_t(data[i+1])<<8)
                | (std::uint32_t(data[i+2])<<16) | (std::uint32_t(data[i+3])<<24);
}
template<std::size_t N,class Wide>
std::array<Byte,N> unpack(const Wide& in) {
    std::array<Byte,N> data{};
    for(unsigned i=0;i<N;++i) data[i]=Byte(in[i/4]>>(8*(i%4)));
    return data;
}
Beat pattern(unsigned seed) {
    Beat d{};
    for(unsigned i=0;i<d.size();++i) d[i]=Byte((seed+0x57*i)^(i*i+3*(i>>2)));
    return d;
}
// Independent parity oracle: solve four zero-syndrome equations in GF(256)
// separately for the alternating bytes. This is not the RTL's generator
// shift register, and the expected encoding is never copied from DUT output.
Byte gf_mul(Byte a,Byte b) {
    unsigned x=a, y=b, v=0;
    while(y) { if (y&1) v^=x; y>>=1; x<<=1; if(x&0x100) x^=0x11d; }
    return Byte(v);
}
Byte power(Byte a,unsigned e) {
    Byte v=1;
    while(e) { if(e&1) v=gf_mul(v,a); a=gf_mul(a,a); e>>=1; }
    return v;
}
Code encode(const Beat& data) {
    Code code{};
    std::copy(data.begin(),data.end(),code.begin());
    for(unsigned lane=0;lane<2;++lane) {
        std::array<std::array<Byte,5>,4> m{};
        for(unsigned r=0;r<4;++r) {
            const Byte root=power(2,r+1);
            for(unsigned s=0;s<32;++s) m[r][4]^=gf_mul(data[2*s+lane],power(root,35-s));
            for(unsigned k=0;k<4;++k) m[r][k]=power(root,3-k);
        }
        for(unsigned col=0;col<4;++col) {
            unsigned pivot=col;
            while(pivot<4 && !m[pivot][col]) ++pivot;
            if(pivot==4) throw std::logic_error("singular parity oracle");
            std::swap(m[col],m[pivot]);
            const Byte inv=power(m[col][col],254);
            for(unsigned k=0;k<5;++k) m[col][k]=gf_mul(m[col][k],inv);
            for(unsigned r=0;r<4;++r) if(r!=col) {
                const Byte scale=m[r][col];
                for(unsigned k=0;k<5;++k) m[r][k]^=gf_mul(scale,m[col][k]);
            }
        }
        for(unsigned k=0;k<4;++k) code[64+2*k+lane]=m[k][4];
    }
    return code;
}
