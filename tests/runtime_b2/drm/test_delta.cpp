// SPDX-License-Identifier: Apache-2.0
#include "checkpoint.hpp"

using namespace test;

namespace {

void exercise(const Checkpoint& base, const Checkpoint& target) {
  auto delta = target.since(base);
  auto archive = delta.encode();
  VERIFY(archive.size() == delta.size());
  VERIFY(delta.base_checksum() == base.checksum() && delta.result_checksum() == target.checksum());
  VERIFY(changes(archive).encode() == archive);
  VERIFY(base.apply(changes(archive)).encode() == target.encode());
  VERIFY(target.apply(base.since(target)).encode() == base.encode());
  std::stringstream pair;
  base.save(pair);
  delta.save(pair);
  auto initial = Checkpoint::load(pair);
  auto update = Delta::load(pair);
  VERIFY(initial.apply(update).encode() == target.encode());
}

void sparse() {
  Snapshot source;
  auto start = source.capture();
  auto empty = start.since(start);
  VERIFY(empty.size() == 36 && !empty.totals().modified_pages);
  auto invalid = empty.encode();
  invalid[16] ^= 1;
  REJECT(Code::malformed_data, changes(resign(invalid)));
  exercise(start, start);

  auto zero = source.memory.slice(page, page);
  zero.prefetch(Domain::system);
  auto after = source.capture();
  auto delta = after.since(start);
  VERIFY(delta.size() == 48 && delta.totals().placement_changed == 1);
  VERIFY(!delta.totals().content_changed && !delta.totals().advice_changed);
  exercise(start, after);

  auto selection = source.memory.slice(page, 2 * page);
  source.cache.advise(selection, {2, Domain::system, false});
  auto configured = source.capture();
  VERIFY(configured.since(after).size() == 60);
  VERIFY(configured.since(after).totals().advice_changed == 2);
  exercise(after, configured);
  fill(zero, 9);
  source.cache.evict(zero);
  source.memory.slice(2 * page, page).discard();
  auto last = source.capture();
  auto patch = last.since(start);
  auto totals = patch.totals();
  VERIFY(totals.modified_pages == 2 && totals.content_changed == 2);
  VERIFY(totals.placement_changed == 1 && totals.advice_changed == 2);
  VERIFY(totals.encoded_bytes == 256 && patch.size() == 36 + 64 + 256);
  exercise(start, last);
  REJECT(Code::invalid_argument, after.apply(patch));
  REJECT(Code::invalid_argument, last.apply(patch));
  REJECT(Code::out_of_range, start.apply(patch, {8 * page}));
  REJECT(Code::out_of_range, start.apply(patch, {9 * page, start.size(), 7}));
  REJECT(Code::out_of_range, changes(patch.encode(), {9 * page, patch.size() - 1}));
  REJECT(Code::out_of_range, changes(patch.encode(), {8 * page}));
  auto bad = patch.encode();
  bad.back() ^= 0x42;
  REJECT(Code::malformed_data, changes(bad));
  bad = patch.encode();
  bad[20] ^= 1;
  REJECT(Code::malformed_data, start.apply(changes(resign(bad))));
}

void invalid_delta() {
  auto lease = reserve();
  auto m = lease.allocate(2 * page, Domain::managed);
  auto capture = [&] { return Checkpoint::capture(lease, {{"pages", m}}); };
  auto first = capture();
  m.prefetch(Domain::local);
  auto second = capture();
  auto delta = second.since(first).encode();
  VERIFY(delta.size() == 60 && delta[36] == 4 && delta[40] == 3 && delta[44] == 1);
  auto bad = [&](std::size_t position, unsigned value) {
    auto broken = delta;
    broken.at(position) = value;
    REJECT(Code::malformed_data, changes(resign(broken)));
  };
  bad(28, 3);
  bad(32, 2);
  bad(36, 0);
  bad(36, 0x80);
  bad(37, 1);
  bad(40, 4);
  bad(41, 1);
  bad(44, 0);
  bad(48, 1);
  auto no_change = delta;
  no_change[40] = 0;
  REJECT(Code::malformed_data, first.apply(changes(resign(no_change))));
  fill(m, 4);
  auto third = capture();
  auto payload = third.since(second).encode();
  auto broken = payload;
  broken[36] = 5;
  REJECT(Code::malformed_data, changes(resign(broken)));
  broken = payload;
  broken[48] = 1;
  REJECT(Code::malformed_data, changes(resign(broken)));
  auto compressed = third.since(second);
  REJECT(Code::out_of_range, second.apply(compressed, {2 * page, compressed.size()}));
  auto unchanged = third.since(third);
  REJECT(Code::out_of_range, third.apply(unchanged, {2 * page, third.size() - 1}));
  auto wrong = Checkpoint::capture(lease, {{"one", m}});
  REJECT(Code::invalid_argument, wrong.since(third));
  auto alias = m.map();
  auto alternate = Checkpoint::capture(lease, {{"pages", alias}});
  REJECT(Code::invalid_argument, alternate.since(third));
  alias.protect(Mode::read);
  auto protected_alias = Checkpoint::capture(lease, {{"pages", alias}});
  REJECT(Code::invalid_argument, protected_alias.since(alternate));
  m.seal();
  REJECT(Code::invalid_argument, capture().since(third));
}

void sequence() {
  auto lease = reserve();
  auto m = lease.allocate(7 * page + 1, Domain::managed);
  PageCache cache(lease);
  auto capture = [&] { return Checkpoint::capture(lease, {{"data", m}}); };
  auto image = capture();
  auto expected = Bytes(m.size(), 0);
  for (std::size_t step = 1; step <= 48; ++step) {
    auto offset = ((step * 3) % 8) * page;
    auto size = std::min(page, m.size() - offset);
    auto slice = m.slice(offset, size);
    if (step % 5 == 0) {
      slice.discard();
      std::fill_n(expected.begin() + offset, size, 0);
    } else {
      slice.prefetch(step % 2 ? Domain::local : Domain::system);
      auto values = data(size, step);
      write(slice, values);
      std::copy(values.begin(), values.end(), expected.begin() + offset);
      if (step % 3 == 0) {
        cache.evict(slice);
      }
    }
    auto next = capture();
    auto wire = next.since(image).encode();
    image = image.apply(changes(wire));
    VERIFY(image.encode() == next.encode());
    VERIFY(image.read("data") == expected);
  }
}

} // namespace

int main() {
  sparse();
  invalid_delta();
  sequence();
  return pass("incremental DRM checkpoint chains and malformed patch rejection");
}
