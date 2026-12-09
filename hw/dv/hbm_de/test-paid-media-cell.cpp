// SPDX-License-Identifier: Apache-2.0
#include "p162_paid_media_cell.hpp"
#include <cassert>
#include <cstdio>

int main() {
    using M = p162::PaidMediaCell;
    constexpr M::Key w{12,0,21}, read{12,0,9};
    M::Code from_bus{};
    for (unsigned i = 0; i < from_bus.size(); ++i) from_bus[i] = std::uint8_t(i*45+19);
    M::Code shifted=from_bus, delta{};
    shifted[13]^=1; delta[13]=1;
    M::ReadReturn out{};
    M ok(12);
    assert(!ok.begin_read(read));
    assert(!ok.begin_write({13,1,21}, from_bus));
    assert(!ok.begin_write({12,1,21}, from_bus));
    assert(ok.begin_write(w,from_bus));
    assert(!ok.begin_write(w,from_bus));
    assert(!ok.begin_read(read));
    assert(!ok.accept_write_completion({12,0,22},false));
    assert(!ok.begin_read(read));
    assert(ok.accept_write_completion(w,false));
    assert(!ok.accept_write_completion(w,false));
    assert(!ok.begin_read({13,1,9}));
    assert(ok.begin_read(read));
    assert(!ok.offer_read_completion({12,0,10},M::ReadMode::Match,delta,out));
    assert(ok.offer_read_completion(read,M::ReadMode::Match,delta,out));
    assert(out.key==read && out.bytes==from_bus && !out.media_error);
    assert(!ok.offer_read_completion(read,M::ReadMode::ValidWrongCodeword,M::Code{},out));
    assert(ok.offer_read_completion(read,M::ReadMode::ValidWrongCodeword,delta,out));
    assert(out.bytes==shifted && !out.media_error);
    assert(ok.offer_read_completion(read,M::ReadMode::MediaError,delta,out));
    assert(out.key==read && out.media_error && out.bytes==M::Code{});
    assert(ok.accept_read_completion(read));
    assert(!ok.accept_read_completion(read));
    assert(!ok.begin_write(w,from_bus));
    M failed(12);
    assert(failed.begin_write(w,from_bus));
    assert(failed.accept_write_completion(w,true));
    assert(!failed.begin_read(read));
    std::puts("PASS private P162 paid modeled media single-cell fixture");
}
