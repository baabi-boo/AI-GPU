// SPDX-License-Identifier: Apache-2.0
#include "checkpoint.hpp"

using namespace test;

namespace {

void snapshot() {
  Snapshot fixture;
  auto& s = fixture;
  DRIVER_ERROR(-EAGAIN, s.input.slice(4 * page + 11, 1).read());
  auto pending = s.lease.fault().value();
  auto transfers = s.lease.statistics();
  auto initial = s.lease.memory();
  auto before = s.cache.info();
  auto survey = s.cache.survey({s.memory});
  auto image = s.capture();
  auto cost = image.totals();
  VERIFY(cost.bindings == 8 && cost.objects == 3 && cost.mappings == 3);
  VERIFY(cost.pages == 9 && cost.logical_bytes == 6 * page + 127);
  VERIFY(cost.storage_bytes == 9 * page && cost.virtual_bytes == 14 * page);
  VERIFY(cost.absent_bytes == page && cost.saved_bytes == 2 * page);
  VERIFY(cost.local_bytes == 4 * page && cost.system_bytes == 2 * page);
  VERIFY(cost.retained_bytes == page && cost.managed_bytes == 6 * page);
  VERIFY(cost.saved_encoded_bytes == page);
  VERIFY(Checkpoint::inspect(s.alias) == s.rhs && Checkpoint::inspect(s.local) == s.lhs);
  VERIFY(Checkpoint::inspect(s.scratch) == Bytes(41, 0x75));
  VERIFY(image.read("M") == s.rhs && image.read("W") == s.lhs);
  VERIFY(image.read("A") == Checkpoint::inspect(s.bindings()[2].region));
  VERIFY(image.read("hidden-0") == Bytes(s.rhs.begin() + 1, s.rhs.begin() + 7));
  for (std::size_t i = 1; i < s.rhs.size(); i += 37) {
    auto count = std::min(s.rhs.size() - i, page + 33);
    auto expected = Bytes(s.rhs.begin() + i, s.rhs.begin() + i + count);
    VERIFY(image.read("M", i, count) == expected);
    VERIFY(Checkpoint::inspect(s.alias.slice(i, count)) == expected);
  }
  auto after = s.cache.info();
  auto final = s.lease.memory();
  VERIFY(!std::memcmp(&before, &after, sizeof(before)));
  VERIFY(!std::memcmp(&initial, &final, sizeof(initial)));
  VERIFY(transfers.host_read_bytes == s.lease.statistics().host_read_bytes);
  VERIFY(s.lease.fault()->ticket == pending.ticket);
  VERIFY(!s.cache.survey({s.memory}).since(survey).changed);
  s.lease.cancel(pending);
  s.board.audit();
  auto copy = s.bindings();
  std::reverse(copy.begin(), copy.end());
  VERIFY(Checkpoint::capture(s.lease, copy).encode() == image.encode());
  fill(s.alias.slice(2 * page, page), 0x44);
  VERIFY(image.read("M") == s.rhs && s.capture().read("M") != s.rhs);
}

void describe() {
  auto image = Snapshot{}.capture();
  auto order = image.views();
  VERIFY(order.size() == 8);
  for (std::size_t i = 1; i < order.size(); ++i) {
    VERIFY(order[i - 1].name < order[i].name);
  }
  VERIFY(image.view("M").object == 0 && image.view("output").object == 0);
  VERIFY(image.view("W").object == 1 && image.view("bias").object == 2);
  VERIFY(!image.view("M").address && image.view("M").mode == Mode::read_write);
  VERIFY(image.view("W").mode == Mode::read && image.object(1).sealed);
  VERIFY(image.view("input").mode == Mode::read && !image.object(0).sealed);
  VERIFY(image.view("A").address == *image.view("input").address + page - 3);
  VERIFY(image.view("hidden-0").address == *image.view("output").address + 1);
  auto managed = image.object(0);
  VERIFY(managed.domain == Domain::managed && managed.logical_bytes == 5 * page + 77);
  VERIFY(managed.pages == 6 && managed.storage_bytes == 6 * page);
  std::array<Location, 6> expected{Location::saved, Location::saved, Location::local,
                                   Location::local, Location::absent, Location::system};
  for (std::size_t i = 0; i < expected.size(); ++i) {
    VERIFY(image.page(0, i).location == expected[i]);
    VERIFY(image.page(0, i).advice.retain == (i < 3));
  }
  VERIFY(image.page(0, 2).encoded_bytes == 256);
  VERIFY(!image.page(0, 1).encoded_bytes && !image.page(0, 3).encoded_bytes);
  VERIFY(image.page(0, 5).encoded_bytes == 68);
  VERIFY(image.page(1, 1).encoded_bytes == 64);
  REJECT(Code::out_of_range, image.object(3));
  REJECT(Code::out_of_range, image.page(0, 6));
  REJECT(Code::out_of_range, image.page(7, 0));
  REJECT(Code::invalid_argument, image.view("unknown"));
  REJECT(Code::invalid_argument, image.read("m"));
  REJECT(Code::invalid_argument, image.read("A", 1, 0));
  REJECT(Code::out_of_range, image.read("A", SIZE_MAX, 1));
  REJECT(Code::out_of_range, image.read("A", 1, SIZE_MAX));
}

void invalid() {
  auto lease = reserve();
  auto region = lease.allocate(page, Domain::system);
  auto mapped = region.map();
  auto small = mapped.slice(17, 188);
  auto other = reserve().allocate(1, Domain::local);
  auto version = small.info().version;
  auto bindings = std::vector<Binding>{{"_base-0", region, version}, {"K.1", small, version}};
  auto source = Checkpoint::capture(lease, bindings);
  VERIFY(Checkpoint::inspect(small, version) == Bytes(small.size(), 0));
  ImageLimits budget{page, source.size(), 2};
  VERIFY(Checkpoint::capture(lease, bindings, budget).encode() == source.encode());
  for (auto reduced : {ImageLimits{page - 1}, ImageLimits{page, source.size() - 1},
                       ImageLimits{page, source.size(), 1}}) {
    REJECT(Code::out_of_range, Checkpoint::capture(lease, bindings, reduced));
  }
  fill(region, 6);
  DRIVER_ERROR(-ESTALE, Checkpoint::capture(lease, bindings));
  DRIVER_ERROR(-ESTALE, Checkpoint::inspect(mapped, version));
  REJECT(Code::invalid_argument, Checkpoint::capture(lease, {}));
  REJECT(Code::invalid_argument, Checkpoint::capture(lease, {{"a", small}}));
  REJECT(Code::invalid_argument, Checkpoint::capture(lease, {{"a", mapped}, {"a", region}}));
  REJECT(Code::wrong_context, Checkpoint::capture(lease, {{"a", other}}));
  REJECT(Code::invalid_handle, Checkpoint::capture(lease, {{"a", Region{}}}));
  REJECT(Code::invalid_handle, Checkpoint::inspect(Region{}));
  for (const auto* name : {"", ".x", "-x", "a:b", "a/b", "a b", "\x7f", "x\n"}) {
    REJECT(Code::invalid_argument, Checkpoint::capture(lease, {{name, region}}));
  }
  REJECT(Code::invalid_argument, Checkpoint::capture(lease, {{std::string(64, 'x'), region}}));
  auto name = std::string(63, 'x');
  VERIFY(Checkpoint::capture(lease, {{name, region}}).read(name) == Bytes(page, 6));
}

void coherent() {
  auto lease = reserve();
  auto region = lease.allocate(2 * page + 17, Domain::system);
  auto alias = region.map();
  std::thread writer([alias] {
    for (int i = 1; i <= 90; ++i) {
      write(alias, Bytes(alias.size(), static_cast<std::uint8_t>(i)));
    }
  });
  for (unsigned i = 0; i < 80; ++i) {
    auto image = Checkpoint::capture(lease, {{"a", region}, {"b", alias}});
    auto bytes = image.read("a");
    VERIFY(bytes == image.read("b") && bytes == Bytes(bytes.size(), bytes[0]));
    VERIFY(bytes[0] <= 90);
  }
  writer.join();
  VERIFY(Checkpoint::inspect(region) == Bytes(region.size(), 90));
}

} // namespace

int main() {
  snapshot();
  describe();
  invalid();
  coherent();
  return pass("coherent sparse checkpoints and no-fault inspection");
}
