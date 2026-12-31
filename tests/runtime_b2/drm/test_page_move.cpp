// SPDX-License-Identifier: Apache-2.0
#include "fixture.hpp"

#include <aigpu/drm_page_move.hpp>

#include <random>

using namespace test;

namespace {

unsigned pages(std::size_t begin, std::size_t bytes) {
  unsigned mask = 0;
  while (bytes) {
    auto count = std::min(bytes, page - begin % page);
    mask |= 1U << (begin / page);
    begin += count;
    bytes -= count;
  }
  return mask;
}

unsigned count_pages(unsigned bits) {
  unsigned n = 0;
  for (; bits; bits &= bits - 1) {
    ++n;
  }
  return n;
}

void exact_packets() {
  auto lease = reserve();
  auto source = lease.allocate(16 * page, Domain::managed).map();
  auto alias = source.map();
  auto separate = lease.allocate(16 * page, Domain::managed).map();
  auto resident = lease.allocate(16 * page, Domain::system).map();
  std::mt19937 random(449882);
  for (unsigned trial = 0; trial < 1400; ++trial) {
    auto length = random() % (9 * page) + 1;
    auto to = random() % (7 * page);
    auto from = random() % (7 * page);
    auto target = trial % 3 == 0 ? alias : trial % 3 == 1 ? separate : resident;
    PacketLimits limits;
    limits.pages = 2 + random() % 8;
    limits.bytes = page / 8 + random() % (12 * page);
    auto move = PageMove::copy(target.slice(to, length), source.slice(from, length), limits);
    auto cost = move.cost();
    bool reverse = trial % 3 == 0 && to > from && to - from < length;
    VERIFY(cost.reverse == reverse);
    VERIFY(cost.payload_bytes == length && cost.queue_read_bytes == length);
    VERIFY(cost.commands == cost.copies && !cost.signals && cost.peak_pages <= limits.pages);
    std::size_t done = 0, references = 0;
    for (std::size_t i = 0; i < cost.commands; ++i) {
      auto packet = move.packet(i);
      VERIFY(packet.kind == PacketKind::copy && packet.bytes <= limits.bytes);
      VERIFY(packet.bytes && done + packet.bytes <= length);
      auto offset = reverse ? length - done - packet.bytes : done;
      VERIFY(packet.source_offset == offset && packet.destination_offset == offset);
      auto a = pages(from + offset, packet.bytes);
      auto b = trial % 3 == 2 ? 0 : pages(to + offset, packet.bytes);
      auto shared = trial % 3 == 0 ? count_pages(a & b) : 0;
      VERIFY(packet.source_pages == count_pages(a));
      VERIFY(packet.destination_pages == count_pages(b) && packet.shared_pages == shared);
      VERIFY(packet.pages() == count_pages(a) + count_pages(b) - shared);
      VERIFY(packet.pages() <= limits.pages);
      if (done + packet.bytes < length && packet.bytes < limits.bytes) {
        // A greedy split stops only if even one extra byte would no
        // longer fit. Compare physical page unions for the longer span.
        auto extended = offset - (reverse ? 1 : 0);
        auto u = pages(from + extended, packet.bytes + 1);
        auto v = trial % 3 == 2 ? 0 : pages(to + extended, packet.bytes + 1);
        auto extra = trial % 3 == 0 ? count_pages(u | v) : count_pages(u) + count_pages(v);
        VERIFY(extra > limits.pages);
      }
      references += packet.pages();
      done += packet.bytes;
    }
    VERIFY(done == length && references == cost.page_references);
  }
}

void copy_aliases() {
  auto board = device();
  auto lease = board.open(9).reserve(request(2, page, page));
  PageCache cache(lease);
  cache.enable({Domain::system, Reclaim{}, true});
  auto source = lease.allocate(21 * page, Domain::managed).map();
  auto alias = source.map();
  auto expected = data(source.size());
  write(source, expected);
  for (unsigned step = 0; step < 4; ++step) {
    std::size_t from = 21 + (step & 1 ? 0 : 237);
    std::size_t to = 21 + (step & 1 ? 237 : 0);
    auto width = source.size() - 320;
    auto plan = PageMove::copy(alias.slice(to, width), source.slice(from, width), {2, 3001, 4096});
    auto batches = plan.batches(step % 2, 7);
    auto report = batches.run();
    report.check();
    VERIFY(report.complete == report.programs && report.programs == batches.size());
    VERIFY(report.retired == plan.cost().commands && report.reports.size() == report.programs);
    VERIFY(report.service_count && report.read_bytes == width && report.written_bytes == width);
    VERIFY(batches.cost().commands == report.retired);
    VERIFY(batches.cost().written_bytes == report.written_bytes);
    VERIFY(batches.cost().lanes == 1U << (step % 2));
    std::memmove(expected.data() + to, expected.data() + from, width);
    VERIFY(source.read() == expected && alias.read() == expected);
  }
  auto self = PageMove::copy(source, alias, {1});
  VERIFY(self.cost().copies == 21);
  Encoder encoder(lease);
  self.encode(encoder, 1);
  auto program = encoder.finish();
  VERIFY(program.cost().commands == 21 && program.cost().read_bytes == source.size());
  program.run().check();
  VERIFY(source.read() == expected);
  board.audit();
}

void fill_doubling() {
  auto lease = device().open(9).reserve(request(1, 0, page));
  PageCache cache(lease);
  cache.enable({Domain::system, Reclaim{}, false});
  auto region = lease.allocate(34 * page, Domain::managed).map();
  auto expected = data(region.size(), 621);
  write(region, expected);
  auto selection = region.slice(56, region.size() - 80);
  constexpr std::uint64_t pattern = 0xf51874c33ba21501ULL;
  auto plan = PageMove::fill64(selection, pattern, {1, 987, 1024});
  auto cost = plan.cost();
  VERIFY(cost.signals == 34 && cost.commands > DRM_AIGPU_QUEUE_MAX && cost.peak_pages == 1);
  VERIFY(cost.payload_bytes == selection.size() && cost.queue_read_bytes + 8 * 34 == selection.size());
  auto schedule = plan.batches(0);
  VERIFY(schedule.size() == (cost.commands + 255) / 256 && schedule.program(0).cost().commands == 256);
  REJECT(Code::out_of_range, plan.packet(cost.commands));
  REJECT(Code::out_of_range, schedule.program(schedule.size()));
  auto report = schedule.run();
  report.check();
  VERIFY(report.service_count == 34 && report.written_bytes == selection.size());
  for (std::size_t i = 0; i < selection.size(); ++i) {
    expected[selection.offset() + i] = static_cast<std::uint8_t>(pattern >> (8 * (i % 8)));
  }
  VERIFY(region.read() == expected);
  Encoder encoder(lease);
  encoder.fence(0, Scope::gpu);
  REJECT(Code::queue_full, plan.encode(encoder, 0));
  VERIFY(encoder.finish().cost().commands == 1);
  auto tiny = PageMove::fill64(region.slice(0, 8), 77, {1, 8, 1});
  VERIFY(tiny.packet(0).kind == PacketKind::signal && !tiny.packet(0).source_pages);
  tiny.batches(0).run().check();
  VERIFY(word(region) == 77);
}

void rectangles() {
  auto lease = device().open(9).reserve(request(1, page, 3 * page));
  PageCache cache(lease);
  cache.enable({{}, Reclaim{}, true});
  auto input = lease.allocate(19 * page, Domain::managed).map();
  auto output = lease.allocate(20 * page, Domain::managed).map();
  Box from{input.slice(2, input.size() - 2), page + 101, 5 * page};
  Box to{output.slice(5, output.size() - 5), page + 189, 5 * page + 23};
  auto source = data(input.size());
  auto expected = data(output.size());
  write(input, source);
  write(output, expected);
  constexpr auto width = page + 11;
  auto plan = PageMove::blit(to, from, width, 3, 4, {3, 3 * page, 128});
  auto batches = plan.batches(0, 5);
  auto result = batches.run();
  result.check();
  VERIFY(result.written_bytes == width * 3 * 4 && plan.cost().peak_pages == 3);
  for (unsigned z = 0; z < 4; ++z) {
    for (unsigned y = 0; y < 3; ++y) {
      auto a = from.region.offset() + from.row_stride * y + from.plane_stride * z;
      auto b = to.region.offset() + to.row_stride * y + to.plane_stride * z;
      std::copy_n(source.begin() + a, width, expected.begin() + b);
    }
  }
  VERIFY(output.read() == expected && input.read() == source);
  auto dense = PageMove::blit({output, 64, 256}, {input, 64, 256}, 64, 4, 8);
  VERIFY(dense.cost().commands == 1 && dense.packet(0).bytes == 2048);
  REJECT(Code::invalid_argument, PageMove::blit(to, to, width, 3, 4));
  REJECT(Code::invalid_argument, PageMove::blit(to, from, width + 128, 3, 4));
  REJECT(Code::out_of_range, PageMove::blit(to, from, width, 3, 5));
  REJECT(Code::out_of_range, PageMove::blit({output, SIZE_MAX, 0}, from, 1, 2));
}

void budgets() {
  auto lease = reserve();
  auto source = lease.allocate(8 * page, Domain::managed).map();
  auto destination = lease.allocate(8 * page, Domain::managed).map();
  auto foreign = reserve();
  auto outside = foreign.allocate(source.size(), Domain::managed).map();
  REJECT(Code::wrong_context, PageMove::copy(destination, outside));
  REJECT(Code::invalid_argument, PageMove::copy(destination, source.slice(0, 2)));
  REJECT(Code::invalid_argument, PageMove::copy(destination, lease.allocate(source.size(), Domain::managed)));
  REJECT(Code::invalid_argument, PageMove::copy(destination, source, {0}));
  REJECT(Code::invalid_argument, PageMove::copy(destination, source, {33}));
  REJECT(Code::invalid_argument, PageMove::copy(destination, source, {2, 0}));
  REJECT(Code::invalid_argument, PageMove::copy(destination, source, {2, 32, 65537}));
  REJECT(Code::invalid_argument, PageMove::fill64(destination.slice(1, 8), 1));
  REJECT(Code::invalid_argument, PageMove::fill64(destination, 1, {1, 7}));
  REJECT(Code::out_of_memory, PageMove::copy(destination, source, {1}));
  REJECT(Code::queue_full, PageMove::copy(destination, source, {2, 512, 2}));
  auto plan = PageMove::copy(destination, source, {2});
  Encoder encoder(foreign);
  REJECT(Code::wrong_context, plan.encode(encoder, 0));
  REJECT(Code::invalid_argument, plan.batches(0, 0));
  REJECT(Code::invalid_argument, plan.batches(0, 257));
  REJECT(Code::out_of_range, plan.batches(64));
  REJECT(Code::access_denied, plan.batches(7));
  auto batches = plan.batches(0, 2);
  REJECT(Code::invalid_argument, batches.run({0, 0, 0}));
  auto payload = data(source.size());
  source.prefetch(Domain::system);
  write(source, payload);
  destination.slice(0, 3 * page).prefetch(Domain::local);
  auto faulted = batches.run();
  VERIFY(faulted.status == -EAGAIN && faulted.retired == 3 && faulted.complete == 1);
  VERIFY(faulted.programs == 4 && faulted.reports.size() == 2);
  VERIFY(faulted.written_bytes == 3 * page && !faulted.service_count);
  DRIVER_ERROR(-EAGAIN, faulted.check());
  VERIFY(lease.fault()->page_offset == 3 * page);
  PageCache(lease).enable();
  auto limited = batches.run({100, 0, 0});
  VERIFY(limited.status == -ETIMEDOUT && limited.complete == 1 && !limited.service_count);
  auto success = batches.run();
  success.check();
  VERIFY(success.service_count == 5 && success.retired == 8);
  VERIFY(destination.read() == payload);
}

} // namespace

int main() {
  exact_packets();
  copy_aliases();
  fill_doubling();
  rectangles();
  budgets();
  return pass("paged packet geometry, alias-safe plans and bounded execution");
}
