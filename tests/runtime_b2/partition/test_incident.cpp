// SPDX-License-Identifier: Apache-2.0
#include "fixture.hpp"

namespace {

using namespace fixture;

void lifecycle() {
  Tenant one = account();
  one.limit.contexts = 1;
  Fabric fabric({device()}, {one});
  Slice empty;
  CHECK(empty.id() == 0);
  THROWS(Code::invalid_handle, empty.info());
  THROWS(Code::invalid_handle, empty.context());
  THROWS(Code::invalid_handle, empty.close());
  auto first = fabric.provision(1, {pick()})[0];
  const auto context = first.context();
  const auto stream = context->stream();
  auto data = context->allocate(32);
  auto ref = data.slice(1, 1);
  auto result = stream.fill(data, 64);
  context->close();
  CHECK(result.wait().ok());
  CHECK(first.info().phase == Phase::retained && first.info().reason == Stop::drain);
  CHECK(first.info().pool.live_bytes == 32 && first.info().pool.reserved_bytes == 256);
  THROWS(Code::closed, first.context());
  THROWS(Code::closed, context->allocate(1));
  THROWS(Code::closed, stream.marker());
  THROWS(Code::access_denied, fabric.provision(1, {pick()}));
  data = {};
  CHECK(fabric.inventory().tenants[0].used.contexts == 1);
  ref = {};
  CHECK(first.info().phase == Phase::released);
  first.close(true);
  CHECK(first.info().reason == Stop::drain && context->pool_stats().reserved_bytes == 0);
  const auto second = fabric.provision(1, {pick()})[0];
  CHECK(first.id() != second.id());
  auto replacement = second.context()->allocate(1);
  auto lane = second.context()->stream();
  verify(lane, replacement, 0);
  CHECK(lane.retire(replacement).wait().ok());
  CHECK(second.info().pool.idle_bytes == 256);
  second.close();
  CHECK(second.info().phase == Phase::released && second.info().pool.reserved_bytes == 0);
  CHECK(fabric.inventory().slices.empty());
  CHECK(!replacement.active());
  auto third = fabric.provision(1, {pick()})[0];
  auto own = third.context();
  auto detached = own->stream();
  third = {};
  CHECK(detached.marker().wait().ok() && fabric.inventory().slices.size() == 1);
  own.reset();
  THROWS(Code::closed, detached.marker());
  CHECK(fabric.inventory().slices.empty());
}

void callback() {
  auto fabric = pair();
  auto slice = fabric.provision(1, {pick(0)})[0];
  auto stream = slice.context()->stream();
  checks::Gate gate;
  auto last = stream.submit(Command::host("last owning slice", {}, [slice, &gate, &fabric](Arguments&) {
    gate.hold();
    THROWS(Code::would_deadlock, slice.close());
    THROWS(Code::would_deadlock, fabric.provision(1, {pick()}));
    THROWS(Code::would_deadlock, fabric.quarantine(0, device().capacity, 1));
    CHECK(fabric.inventory().slices.size() == 1);
  }));
  gate.wait();
  auto tail = stream.marker();
  slice = {};
  gate.open();
  CHECK(last.wait().ok() && tail.wait().ok());
  until([&] { return fabric.inventory().slices.empty(); });
  THROWS(Code::closed, stream.marker());
}

void quarantine() {
  auto fabric = pair();
  auto group = fabric.provision(1, {pick(0), pick(1), pick(0)});
  auto first = group[0].context();
  auto affected = group[0].info().assignment;
  auto last = group[2].context();
  auto mask = affected.masks;
  mask.queues |= group[2].info().assignment.masks.queues;
  auto lane = first->stream();
  auto stale = last->allocate(32);
  auto retired = first->allocate(128);
  checks::Gate gate;
  auto task = lane.submit(hold(gate));
  gate.wait();
  auto pending = lane.fill(retired, 17);
  auto retire = lane.retire(retired);
  auto fault = std::async(std::launch::async, [&] {
    return fabric.quarantine(0, mask, 32);
  });
  until([&] { return !fabric.inventory().incidents.empty(); });
  const auto snapshot = fabric.inventory();
  CHECK(snapshot.incidents.size() == 1 && snapshot.incidents[0].reason == 32);
  const auto id = snapshot.incidents[0].id;
  CHECK(group[0].info().phase == Phase::draining);
  CHECK(group[0].info().incident == id && group[0].info().reason == Stop::quarantine);
  CHECK(group[2].info().incident == id && group[2].info().reason == Stop::quarantine);
  THROWS(Code::busy, fabric.quarantine(0, mask, 8));
  THROWS(Code::busy, fabric.recover(id));
  THROWS(Code::closed, first->stream());
  THROWS(Code::closed, last->allocate(1));
  THROWS(Code::closed, group[0].context());
  auto healthy = group[1].context();
  auto stream = healthy->stream();
  auto storage = healthy->allocate(32);
  CHECK(stream.fill(storage, 17).wait_for(3s).ok());
  verify(stream, storage, 17);
  CHECK(fault.wait_for(0s) == std::future_status::timeout);
  gate.open();
  auto event = fault.get();
  CHECK(event.id == id && event.device == 0);
  CHECK(event.affected == std::vector<std::uint64_t>({first->id(), last->id()}));
  CHECK(task.wait().ok() && pending.wait().status == Code::cancelled);
  CHECK(retire.wait().status == Code::dependency_failed && !retired.active());
  CHECK(group[0].info().phase == Phase::released && group[2].info().phase == Phase::retained);
  CHECK(group[1].info().phase == Phase::active);
  CHECK(fabric.inventory().devices.front().quarantined.contains(mask));
  CHECK(!fabric.inventory().devices.front().free.overlaps(mask));
  auto exact = pick(0);
  exact.exact = affected.masks;
  THROWS(Code::busy, fabric.preview(1, {exact}));
  THROWS(Code::busy, fabric.recover(id));
  stale = {};
  CHECK(group[2].info().phase == Phase::released);
  THROWS(Code::busy, fabric.preview(1, {exact}));
  fabric.recover(id);
  CHECK(fabric.inventory().incidents.empty());
  THROWS(Code::invalid_handle, fabric.recover(id));
  auto restored = fabric.provision(1, {exact})[0];
  CHECK(restored.info().assignment.masks.contains(affected.masks));
  CHECK(restored.id() != first->id());
  auto clean = restored.context()->allocate(128);
  verify(restored.context()->stream(), clean, 0);
  verify(stream, storage, 17);
}

void invalid() {
  auto fabric = pair();
  const auto mask = device().capacity;
  THROWS(Code::invalid_argument, fabric.quarantine(0, {}, 1));
  THROWS(Code::invalid_argument, fabric.quarantine(0, mask, 0));
  THROWS(Code::invalid_argument, fabric.quarantine(0, {0x40}, 1));
  THROWS(Code::out_of_range, fabric.quarantine(2, mask, 1));
  THROWS(Code::invalid_handle, fabric.recover(0));
  auto event = fabric.quarantine(0, {mask.clusters}, 1);
  CHECK(event.id == 1 && event.affected.empty());
  auto other = fabric.quarantine(0, {0, mask.cache_ways}, 2);
  CHECK(other.id > event.id);
  CHECK(fabric.inventory().incidents.size() == 2);
  THROWS(Code::out_of_memory, fabric.preview(1, {pick(0)}));
  fabric.recover(other.id);
  CHECK(fabric.preview(1, {pick()}).assignments.front().device == 1);
  fabric.recover(event.id);
  CHECK(fabric.preview(1, {pick(0)}).assignments.front().device == 0);
}

void interrupt_peer() {
  for (bool failure : {false, true}) {
    auto fabric = pair(1, 128);
    auto group = fabric.provision(1, {pick(0), pick(1)});
    auto bridge = fabric.connect(group[0], group[1]);
    auto a = group[0].context();
    auto b = group[1].context();
    auto from = a->stream();
    auto to = b->stream();
    auto consumer = b->allocate(128);
    auto source = a->allocate(128);
    checks::Gate gate;
    auto task = from.submit(hold(gate));
    gate.wait();
    auto exchange = bridge.copy(from, source, to, consumer);
    auto done = to.retire(consumer);
    auto stop = std::async(std::launch::async, [&] {
      if (failure) {
        fabric.quarantine(1, device().capacity, 4);
      } else {
        group[1].close(true);
      }
    });
    CHECK(stop.wait_for(4s) == std::future_status::ready);
    stop.get();
    CHECK(exchange.consumer.query().status == Code::cancelled);
    CHECK(done.query().status == Code::dependency_failed);
    CHECK(group[1].info().phase == Phase::released);
    CHECK(group[1].info().reason == (failure ? Stop::quarantine : Stop::cancel));
    CHECK(exchange.producer.query().status == Code::pending);
    CHECK(bridge.route().in_flight == 1 && bridge.route().staged_bytes == 128);
    gate.open();
    CHECK(task.wait().ok() && exchange.producer.wait().ok());
    CHECK(!bridge.route().in_flight && bridge.route().discarded == 1);
  }
}

void orphan() {
  auto fabric = pair();
  auto owner = fabric.provision(1, {pick(0)})[0].context();
  std::weak_ptr<Context> reference = owner;
  auto stream = owner->stream();
  checks::Gate gate;
  auto held = stream.submit(hold(gate));
  gate.wait();
  auto pending = stream.marker();
  auto relinquish = std::async(std::launch::async, [owner = std::move(owner)]() mutable {
    owner.reset();
  });
  until([&] { return reference.expired(); });
  auto stop = std::async(std::launch::async, [&] {
    return fabric.quarantine(0, device().capacity, 16);
  });
  until([&] { return !fabric.inventory().incidents.empty(); });
  CHECK(stop.wait_for(0s) == std::future_status::timeout);
  gate.open();
  auto event = stop.get();
  relinquish.get();
  CHECK(held.wait().ok() && pending.wait().status == Code::cancelled);
  CHECK(fabric.inventory().slices.empty());
  fabric.recover(event.id);
}

void concurrent_close() {
  auto fabric = pair();
  for (unsigned round = 0; round < 12; ++round) {
    auto slice = fabric.provision(1, {pick(0)})[0];
    auto context = slice.context();
    checks::Gate gate;
    auto allocate = [&] {
      gate.hold();
      try {
        for (;;) {
          auto temporary = context->allocate(32);
          CHECK(temporary.active());
        }
      } catch (const Error& error) {
        CHECK(error.code() == Code::closed);
      }
    };
    auto first = std::async(std::launch::async, allocate);
    auto second = std::async(std::launch::async, allocate);
    gate.wait(2);
    gate.open();
    slice.close();
    first.get();
    second.get();
    CHECK(context->pool_stats().reserved_bytes == 0);
    CHECK(slice.info().phase == Phase::released);
  }
}

} // namespace

int main() {
  lifecycle();
  callback();
  quarantine();
  invalid();
  interrupt_peer();
  orphan();
  concurrent_close();
  std::puts("partition lifecycle, worker and orphan teardown, quarantine and recovery: PASS");
}
