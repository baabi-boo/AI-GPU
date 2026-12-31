// SPDX-License-Identifier: Apache-2.0
#include "fixture.hpp"

using namespace test;

namespace {

void ranges() {
  auto lease = reserve();
  auto alias = lease;
  REJECT(Code::invalid_argument, lease.allocate(0, Domain::local));
  REJECT(Code::invalid_argument, lease.allocate(16, Domain(7)));
  REJECT(Code::out_of_range, lease.allocate(SIZE_MAX, Domain::local));
  REJECT(Code::invalid_handle, Region().read());
  REJECT(Code::invalid_handle, Region().map());
  VERIFY(!Region().contains(Region()) && !Region().overlaps(Region()));
  VERIFY(!lease.owns({}) && !Region().size() && !Region().offset());
  auto root = lease.allocate(2 * page + 111, Domain::local);
  auto sub = root.slice(13, 2 * page).slice(101, page);
  VERIFY(sub.size() == page && sub.offset() == 114 && alias.owns(sub));
  VERIFY(!reserve().owns(root) && !Lease().owns(root));
  VERIFY(root.info().bytes == page * 3 && root.size() == 2 * page + 111);
  VERIFY(lease.memory().local_bytes == page * 3 && !lease.memory().virtual_bytes);
  auto adjacent = root.slice(page + 114, 1);
  VERIFY(root.contains(adjacent) && sub.contains(sub) && root.overlaps(sub));
  VERIFY(!sub.contains(adjacent) && !sub.overlaps(adjacent));
  VERIFY(!sub.overlaps(lease.allocate(page, Domain::system)));
  VERIFY(root.mode() == Mode::read_write && !sub.mapped());
  REJECT(Code::invalid_handle, root.address());
  REJECT(Code::invalid_handle, sub.protect(Mode::read));
  REJECT(Code::invalid_argument, sub.map());
  REJECT(Code::invalid_argument, sub.seal());
  REJECT(Code::invalid_argument, sub.slice(0, 0));
  REJECT(Code::invalid_argument, sub.pages());
  REJECT(Code::out_of_range, sub.slice(page, 1));
  REJECT(Code::out_of_range, sub.slice(SIZE_MAX, SIZE_MAX));
  REJECT(Code::invalid_argument, root.map(Mode(55)));
  VERIFY(sub.read() == Bytes(page));
  auto input = data(page);
  REJECT(Code::invalid_argument, sub.write(nullptr, sub.size()));
  REJECT(Code::invalid_argument, sub.write(input.data(), input.size() - 1));
  REJECT(Code::invalid_argument, sub.fill(nullptr, 8));
  REJECT(Code::invalid_argument, sub.fill(input.data(), 32));
  REJECT(Code::invalid_argument, sub.fill(input.data(), 3));
  REJECT(Code::invalid_argument, root.fill(input.data(), 2));
  auto guard = sub.info().version;
  sub.write(input.data(), input.size(), guard);
  VERIFY(sub.info().version == guard + page / DRM_AIGPU_IO_BYTES);
  VERIFY(sub.read() == input);
  DRIVER_ERROR(-ESTALE, root.read(guard));
  DRIVER_ERROR(-ESTALE, sub.fill(input.data(), 2, guard));
  DRIVER_ERROR(-ESTALE, sub.write(input.data(), input.size(), guard));
  for (unsigned width = 1; width <= 16; width *= 2) {
    sub.fill(input.data(), width, root.info().version);
    auto contents = root.read();
    for (std::size_t i = 0; i < contents.size(); ++i) {
      bool inside = i >= 114 && i - 114 < page;
      VERIFY(contents[i] == (inside ? input[(i - 114) % width] : 0));
    }
  }
  auto stats = lease.statistics();
  VERIFY(stats.host_read_bytes == 2 * page + 5 * root.size());
  VERIFY(stats.host_written_bytes == page);
}

void mappings() {
  auto board = device();
  auto file = board.open(100);
  auto lease = file.reserve(request());
  auto root = lease.allocate(page + 1, Domain::system);
  auto first = root.map(Mode::read);
  VERIFY(first.address() == DRM_AIGPU_VA_BEGIN);
  VERIFY(first.slice(page, 1).address() == first.address() + page);
  Placement options;
  options.begin = page * 10;
  options.end = page * 20;
  options.before = page;
  options.after = 2 * page;
  options.alignment = 4 * page;
  options.high = true;
  REJECT(Code::invalid_argument, first.map(Mode::write, options));
  auto second = first.map(Mode::read_write, options);
  VERIFY(second.address() == 16 * page);
  VERIFY(second.mode() == Mode::read_write && root.info().mapped_bytes == 4 * page);
  options.high = false;
  auto third = root.map(Mode::read, options);
  VERIFY(third.address() == 12 * page);
  DRIVER_ERROR(-ENOSPC, root.map(Mode::read, options));
  auto vm = lease.mappings();
  VERIFY(vm.memory.mappings == 3 && vm.memory.virtual_bytes == 6 * page);
  VERIFY(vm.mappings[1].address == third.address() && vm.mappings[2].address == second.address());
  VERIFY(first.contains(second) && second.overlaps(third));
  REJECT(Code::invalid_argument, second.protect(Mode::write));
  DRIVER_ERROR(-EACCES, fill(first, 11));
  auto input = data(root.size());
  auto version = first.info().version;
  second.write(input.data(), input.size(), version);
  DRIVER_ERROR(-ESTALE, first.read(version));
  VERIFY(first.read(root.info().version) == input && third.read() == root.read());
  DRIVER_ERROR(-EBUSY, root.seal());
  REJECT(Code::invalid_argument, second.slice(0, page).protect(Mode::read));
  auto slice = second.slice(2, 9);
  second.protect(Mode::read_write);
  VERIFY(slice.mode() == Mode::read_write);
  fill(slice, 19);
  VERIFY(first.slice(2, 9).read() == Bytes(9, 19));
  second.protect(Mode::read);
  first.seal();
  DRIVER_ERROR(-EACCES, second.protect(Mode::read_write));
  DRIVER_ERROR(-EACCES, root.map());
  DRIVER_ERROR(-EACCES, write(root, input));
  VERIFY(root.mode() == Mode::read && slice.mode() == Mode::read);
  second = {};
  VERIFY(!file.cleanup().mappings);
  slice = {};
  VERIFY(file.cleanup().mappings == 1);
  first = {};
  third = {};
  VERIFY(!lease.mappings().memory.mappings && !lease.memory().virtual_bytes);
  VERIFY(!root.info().mapped_bytes && !file.cleanup().errors);
  board.audit();
}

void manual() {
  auto lease = reserve();
  VERIFY(!lease.fault() && lease.policy() == FaultPolicy::manual);
  auto root = lease.allocate(2 * page + 13, Domain::managed);
  auto input = data(root.size());
  auto mapped = root.map();
  root.slice(0, page).prefetch(Domain::local);
  auto progress = DRIVER_ERROR(-EAGAIN, write(root, input));
  VERIFY(progress.completed == page && progress.guard == root.info().version);
  VERIFY(progress.guard == 1 + page / DRM_AIGPU_IO_BYTES);
  auto pending = lease.fault();
  VERIFY(pending && pending->object == mapped.info().handle && pending->page_offset == page);
  VERIFY(pending->access == DRM_AIGPU_ACCESS_WRITE);
  REJECT(Code::invalid_argument, lease.resolve(*pending, Domain::managed));
  auto wrong = *pending;
  wrong.context++;
  REJECT(Code::wrong_context, lease.resolve(wrong, Domain::local));
  wrong = *pending;
  wrong.ticket = 0;
  REJECT(Code::invalid_argument, lease.cancel(wrong));
  wrong = *pending;
  wrong.address++;
  DRIVER_ERROR(-ESTALE, lease.resolve(wrong, Domain::system));
  lease.resolve(*pending, Domain::system);
  DRIVER_ERROR(-ESTALE, lease.cancel(*pending));
  VERIFY(!lease.fault());
  auto tail = mapped.slice(page, page + 13);
  auto ptr = input.data() + page;
  progress = DRIVER_ERROR(-EAGAIN, tail.write(ptr, tail.size(), progress.guard));
  VERIFY(progress.completed == page && progress.guard == lease.memory().revision);
  pending = lease.fault();
  VERIFY(pending && pending->address == mapped.address() + 2 * page);
  lease.cancel(*pending);
  VERIFY(!lease.fault());
  progress = DRIVER_ERROR(-EAGAIN, mapped.read());
  VERIFY(progress.completed == 2 * page);
  VERIFY(lease.fault()->access == DRM_AIGPU_ACCESS_READ);
  lease.resolve(*lease.fault(), Domain::local);
  mapped.slice(2 * page, 13).write(ptr + page, 13);
  VERIFY(mapped.read() == input);
  auto stats = lease.statistics();
  VERIFY(stats.host_written_bytes == root.size() && stats.host_read_bytes == 2 * page + root.size());
  VERIFY(stats.resolved_local == 1 && stats.resolved_system == 1 && !stats.fallbacks);
  VERIFY(lease.memory().fault_count == 3);
}

void policy() {
  auto board = device();
  auto lease = board.open(101).reserve(request(1, page, 3 * page), FaultPolicy::prefer_local);
  auto mapped = lease.allocate(3 * page - 5, Domain::managed).map();
  REJECT(Code::invalid_argument, mapped.slice(0, 2).pages());
  REJECT(Code::invalid_argument, mapped.slice(1, page - 1).discard());
  REJECT(Code::invalid_argument, mapped.prefetch(Domain::managed));
  REJECT(Code::invalid_argument, lease.set_policy(FaultPolicy(42)));
  VERIFY(mapped.pages().size() == 3 && mapped.slice(2 * page, page - 5).pages().size() == 1);
  auto pages = mapped.pages();
  for (auto p : pages) {
    VERIFY(!p.domain && !p.marks);
  }
  fill(mapped, 73);
  VERIFY(mapped.read() == Bytes(mapped.size(), 73) && !lease.fault());
  VERIFY(lease.statistics().fallbacks == 2);
  pages = mapped.pages(true);
  VERIFY(pages[0].domain == DRM_AIGPU_DOMAIN_LOCAL);
  VERIFY(pages[1].domain == DRM_AIGPU_DOMAIN_SYSTEM && pages[2].domain == DRM_AIGPU_DOMAIN_SYSTEM);
  for (auto p : pages) {
    VERIFY(p.marks == (DRM_AIGPU_MARK_ACCESSED | DRM_AIGPU_MARK_DIRTY));
  }
  for (auto p : mapped.pages()) {
    VERIFY(!p.marks);
  }
  auto version = mapped.info().version;
  mapped.prefetch(Domain::system);
  VERIFY(lease.memory().migrated_bytes == page);
  VERIFY(mapped.read(version) == Bytes(mapped.size(), 73));
  DRIVER_ERROR(-ESTALE, mapped.discard(version + 1));
  mapped.slice(page, mapped.size() - page).discard(version);
  VERIFY(mapped.info().version == version + 1);
  lease.set_policy(FaultPolicy::local);
  auto progress = DRIVER_ERROR(-EDQUOT, mapped.read());
  VERIFY(progress.completed == 2 * page && lease.fault());
  lease.set_policy(FaultPolicy::prefer_system);
  auto output = mapped.read();
  for (std::size_t i = 0; i < output.size(); ++i) {
    VERIFY(output[i] == (i < page ? 73 : 0));
  }
  VERIFY(!lease.fault() && lease.memory().local_bytes == page);
  mapped.discard();
  lease.set_policy(FaultPolicy::system);
  VERIFY(mapped.read() == Bytes(mapped.size()));
  VERIFY(lease.memory().system_bytes == 3 * page && !lease.memory().local_bytes);
  board.audit();
}

void batched_pages() {
  constexpr auto count = DRM_AIGPU_RESIDENCY_PAGES + 1;
  auto lease = device().open(101).reserve(request(1, page, (count - 1) * page));
  auto root = lease.allocate(count * page, Domain::managed);
  auto partial = DRIVER_ERROR(-EDQUOT, root.prefetch(Domain::system));
  VERIFY(partial.completed == (count - 1) * page && partial.guard == root.info().version);
  root.slice((count - 1) * page, page).prefetch(Domain::local);
  auto marks = root.pages();
  VERIFY(marks.size() == count);
  for (std::size_t i = 0; i < count; ++i) {
    VERIFY(marks[i].domain == (i + 1 == count ? DRM_AIGPU_DOMAIN_LOCAL : DRM_AIGPU_DOMAIN_SYSTEM));
  }
  root.discard(partial.guard);
  for (auto page : root.pages()) {
    VERIFY(!page.domain && !page.marks);
  }
  VERIFY(root.info().version == partial.guard + 2);
}

} // namespace

int main() {
  ranges();
  mappings();
  manual();
  policy();
  batched_pages();
  return pass("region");
}
