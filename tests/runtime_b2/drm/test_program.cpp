// SPDX-License-Identifier: Apache-2.0
#include "fixture.hpp"

using namespace test;

namespace {

void record() {
  auto lease = reserve();
  auto root = lease.allocate(4 * page, Domain::system);
  auto a = root.map();
  auto b = root.map();
  auto flag = b.slice(0, 8);
  auto alien = reserve().allocate(8, Domain::local).map();
  REJECT(Code::invalid_handle, Encoder{Lease()});
  Encoder encoder(lease);
  REJECT(Code::invalid_argument, encoder.finish());
  REJECT(Code::invalid_argument, encoder.expect(root, 0));
  REJECT(Code::wrong_context, encoder.expect(alien, 1));
  REJECT(Code::wrong_context, encoder.signal(0, alien, 1));
  REJECT(Code::invalid_argument, encoder.copy(0, a, root));
  REJECT(Code::invalid_argument, encoder.copy(0, a, flag));
  REJECT(Code::invalid_argument, encoder.fill64(0, a.slice(1, 4), 9));
  REJECT(Code::invalid_argument, encoder.signal(0, b, 420));
  REJECT(Code::invalid_argument, encoder.wait(0, b.slice(1, 8), 420));
  REJECT(Code::invalid_argument, encoder.wait(0, flag, 33, Compare(4)));
  REJECT(Code::invalid_argument, encoder.fence(0, Scope(3)));
  REJECT(Code::invalid_argument, encoder.blit(0, {a, 2, 0}, {b, 3, 0}, 3, 1));
  REJECT(Code::invalid_argument, encoder.blit(0, {a, 2, 0}, {b, 3, 0}, 3, 2));
  REJECT(Code::invalid_argument, encoder.blit(0, {a, 4, 4}, {b, 3, 0}, 3, 2, 2));
  REJECT(Code::out_of_range, encoder.blit(0, {a, SIZE_MAX, 0}, {b, 3, 0}, 3, 2));
  REJECT(Code::out_of_range, encoder.blit(0, {flag, 6, 0}, {b, 3, 0}, 3, 2));
  REJECT(Code::access_denied, encoder.fence(4, Scope::dma));
  REJECT(Code::out_of_range, encoder.fence(64, Scope::gpu));
  REJECT(Code::invalid_argument, encoder.finish());
  encoder.signal(0, flag, 42);
  auto short_program = encoder.finish();
  encoder.signal(0, flag, 57);
  auto moved = std::move(encoder);
  REJECT(Code::invalid_handle, encoder.finish());
  auto long_program = moved.finish();
  VERIFY(short_program.cost().commands == 1 && long_program.cost().commands == 2);
  REJECT(Code::invalid_argument, long_program.run({0, 0, 0}));
  long_program.run().check();
  VERIFY(word(flag) == 57);
  short_program.run().check();
  VERIFY(word(flag) == 42);
  moved.expect(root, root.info().version);
  moved.expect(b, b.info().version);
  REJECT(Code::invalid_argument, moved.expect(a, 8));
  auto guarded = moved.finish();
  guarded.run().check();
  auto stale = guarded.run();
  DRIVER_ERROR(-ESTALE, stale.check());
  VERIFY(!stale.sweeps && !stale.completed && !stale.lanes.at(0).head);
  VERIFY(word(flag) == 57);
  VERIFY(lease.statistics().programs == 4 && lease.statistics().failures == 1);
}

void pipeline() {
  auto board = device();
  auto file = board.open(100);
  auto lease = file.reserve(request(3, page, page, 1ULL << 63));
  auto flag = lease.allocate(8, Domain::local).map();
  auto image = lease.allocate(1024, Domain::system).map();
  auto left = image.slice(0, 512);
  auto right = image.slice(512, 512);
  Encoder enc(lease);
  enc.wait(0, flag, 47);
  enc.copy(0, right, left);
  enc.signal(0, flag, 78);
  enc.wait(1, flag, 77, Compare::greater);
  enc.wait(1, flag, 78, Compare::at_least);
  enc.wait(1, flag, 77, Compare::different);
  enc.fence(1, Scope::gpu);
  enc.fill64(63, left, 0xffddee9988776633ULL);
  enc.fence(63, Scope::dma);
  enc.signal(63, flag, 47);
  auto program = enc.finish();
  auto cost = program.cost();
  VERIFY(cost.commands == 16 && cost.submissions == 3 && cost.lanes == ((1ULL << 63) | 3));
  VERIFY(cost.read_bytes == 512 + 504 + 32 && cost.written_bytes == 1024 + 16);
  VERIFY(cost.wire_bytes < cost.padded_bytes && cost.padded_bytes % 64 == 0);
  for (unsigned trial = 0; trial < 4; ++trial) {
    fill(image, std::uint8_t(trial));
    fill(flag, 0);
    auto report = program.run({100, 0, trial});
    report.check();
    VERIFY(report.completed == cost.commands && report.attempts > report.completed);
    VERIFY(report.read_bytes == cost.read_bytes + 8 * (report.attempts - report.completed));
    VERIFY(report.written_bytes == cost.written_bytes);
    VERIFY(report.lanes.size() == 3 && report.lanes.at(2).lane == 63);
    VERIFY(report.lanes.front().waits && report.lanes.at(1).waits && !report.lanes.back().waits);
    for (auto& lane : report.lanes) {
      VERIFY(lane.commands == lane.completed && !lane.error && !lane.head);
    }
    VERIFY(word(flag) == 78 && left.read() == right.read());
    auto bytes = image.read();
    for (std::size_t i = 0; i < bytes.size(); ++i) {
      VERIFY(bytes[i] == ((0xffddee9988776633ULL >> (8 * (i % 8))) & 255));
    }
    board.audit();
  }
  VERIFY(file.cleanup().queues == 12 && !file.cleanup().errors);
  VERIFY(lease.statistics().retired == 4 * cost.commands);
  auto revision = lease.memory().revision;
  flag.protect(Mode::read);
  auto denied = program.run();
  DRIVER_ERROR(-EACCES, denied.check());
  VERIFY(!denied.completed && denied.revision == revision + 1 && !denied.sweeps);
  VERIFY(file.cleanup().queues == 13);
  board.audit();
}

void repeated() {
  auto file = device().open(100);
  auto lease = file.reserve(request());
  auto flag = lease.allocate(8, Domain::system).map();
  Encoder enc(lease);
  for (unsigned i = 0; i < DRM_AIGPU_QUEUE_MAX; ++i) {
    enc.signal(3, flag, i + 1);
  }
  REJECT(Code::queue_full, enc.fence(3, Scope::gpu));
  auto program = enc.finish();
  auto cost = program.cost();
  VERIFY(cost.commands == DRM_AIGPU_QUEUE_MAX && cost.submissions == 6);
  VERIFY(cost.written_bytes == DRM_AIGPU_QUEUE_MAX * 8 && !cost.read_bytes);
  auto partial = program.run({1, 0, 0x821});
  DRIVER_ERROR(-ETIMEDOUT, partial.check());
  VERIFY(partial.completed == DRM_AIGPU_STEP_MAX && word(flag) == partial.completed);
  auto next = partial.lanes.at(0).head;
  VERIFY(next && next->sequence == DRM_AIGPU_STEP_MAX + 1 && next->cookie == 0x821);
  VERIFY(next->arg1 == DRM_AIGPU_STEP_MAX + 1 && next->opcode == DRM_AIGPU_CMD_SIGNAL);
  program.run().check();
  VERIFY(word(flag) == DRM_AIGPU_QUEUE_MAX);
  Encoder blocked(lease);
  blocked.signal(1, flag, 302);
  blocked.wait(1, flag, 303);
  blocked.signal(1, flag, 303);
  auto stalled = blocked.finish().run({100, 0, 0x9999});
  DRIVER_ERROR(-EINPROGRESS, stalled.check());
  VERIFY(word(flag) == 302 && stalled.completed == 1 && stalled.sweeps == 2);
  next = stalled.lanes.front().head;
  VERIFY(next && next->sequence == 2 && next->has_observation && next->observed == 302);
  VERIFY(next->arg1 == 303 && next->opcode == DRM_AIGPU_CMD_WAIT && next->cookie == 0x9999);
  VERIFY(file.cleanup().queues == 3 && !file.cleanup().errors);
}

void overlap() {
  auto lease = reserve();
  constexpr auto length = 2 * DRM_AIGPU_COPY_MAX + 79;
  auto buffer = lease.allocate(length + 103, Domain::system);
  auto lower = buffer.map();
  auto upper = lower.map();
  Encoder enc(lease);
  enc.copy(0, lower.slice(103, length), upper.slice(0, length));
  enc.copy(0, upper.slice(0, length), lower.slice(7, length));
  auto reference = data(buffer.size());
  write(buffer, reference);
  std::memmove(reference.data() + 103, reference.data(), length);
  std::memmove(reference.data(), reference.data() + 7, length);
  auto program = enc.finish();
  VERIFY(program.cost().commands == 6);
  program.run().check();
  VERIFY(buffer.read() == reference);
}

void blit() {
  auto lease = reserve();
  auto source = lease.allocate(4000, Domain::system).map();
  auto destination = lease.allocate(4000, Domain::local).map();
  auto input = data(4000, 33);
  write(source, input);
  Encoder enc(lease);
  enc.blit(1, {destination, 37, 551}, {source, 44, 501}, 34, 10, 7);
  auto program = enc.finish();
  VERIFY(program.cost().commands == 70 && program.cost().submissions == 3);
  program.run().check();
  Bytes output(4000);
  for (unsigned plane = 0; plane < 7; ++plane) {
    for (unsigned row = 0; row < 10; ++row) {
      std::copy_n(input.begin() + 501 * plane + 44 * row, 34,
                  output.begin() + 551 * plane + 37 * row);
    }
  }
  VERIFY(destination.read() == output);
  Encoder packed(lease);
  packed.blit(0, {destination, 5, 50}, {source, 5, 50}, 5, 10, 80);
  REJECT(Code::queue_full, packed.blit(0, {destination, 2, 0}, {source, 2, 0}, 1, 1000));
  VERIFY(packed.finish().cost().commands == 1);
  packed.finish().run().check();
  VERIFY(destination.read() == input);
}

void demand() {
  auto board = device();
  auto file = board.open(100);
  auto lease = file.reserve(request(2, page, 6 * page));
  auto src = lease.allocate(3 * page, Domain::managed).map();
  auto dst = lease.allocate(3 * page, Domain::managed).map();
  Encoder encoder(lease);
  encoder.fill64(0, src, 0x76543210abcdef01ULL);
  encoder.copy(0, dst, src);
  auto program = encoder.finish();
  auto first = program.run();
  VERIFY(first.status == -EAGAIN && !first.completed && !first.faults);
  VERIFY(first.lanes.front().misses == 1 && lease.fault());
  lease.resolve(*lease.fault(), Domain::local);
  lease.set_policy(FaultPolicy::prefer_local);
  auto partial = program.run({64, 1, 0});
  DRIVER_ERROR(-ETIMEDOUT, partial.check());
  VERIFY(partial.completed && partial.faults == 1 && lease.fault());
  auto again = program.run();
  again.check();
  VERIFY(again.faults == 4 && !lease.fault());
  VERIFY(lease.statistics().fallbacks == 5 && lease.statistics().failures == 2);
  VERIFY(word(dst) == 0x76543210abcdef01ULL && dst.read() == src.read());
  VERIFY(file.cleanup().queues == 3 && !file.cleanup().errors);
  auto admin = board.open(1, true);
  admin.control(1, 0, Control::reset);
  auto lost = program.run();
  DRIVER_ERROR(-EIO, lost.check());
  VERIFY(!lost.completed && !lost.attempts && file.cleanup().queues == 3);
  board.audit();
}

} // namespace

int main() {
  record();
  pipeline();
  repeated();
  overlap();
  blit();
  demand();
  return pass("program");
}
