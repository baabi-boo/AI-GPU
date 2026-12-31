// SPDX-License-Identifier: Apache-2.0
#include "fixture.hpp"
#include <aigpu/graph.hpp>

namespace {

using namespace fixture;

void access_control() {
  auto fabric = pair();
  const auto group = fabric.provision(1, {pick(0), pick(1), pick(0), pick(1)});
  const auto tenant = fabric.provision(2, {pick(1)});
  const auto foreign = pair().provision(1, {pick(0)});
  THROWS(Code::invalid_handle, fabric.connect({}, group[0]));
  THROWS(Code::invalid_argument, fabric.connect(group[0], group[0]));
  THROWS(Code::wrong_context, fabric.connect(group[0], foreign[0]));
  THROWS(Code::access_denied, fabric.connect(group[0], tenant[0]));
  THROWS(Code::access_denied, fabric.connect(group[0], group[2]));
  auto local = fabric.connect(group[1], group[3]);
  CHECK(local.fence(group[1].context()->stream(), group[3].context()->stream()).consumer.wait().ok());
  const auto a = group[0].context();
  const auto b = group[1].context();
  const auto from = a->stream();
  const auto to = b->stream();
  const auto input = a->allocate(32);
  const auto output = b->allocate(32);
  const auto peer = fabric.connect(group[0], group[1]);
  THROWS(Code::invalid_handle, Peer{}.route());
  THROWS(Code::wrong_context, peer.fence(to, from));
  THROWS(Code::wrong_context, peer.fence(from, from));
  THROWS(Code::wrong_context, peer.copy(from, output, to, input));
  THROWS(Code::wrong_context, peer.copy(from, input, to, input));
  THROWS(Code::invalid_argument, peer.copy(from, {}, to, {}));
  THROWS(Code::invalid_argument, peer.copy(from, input.slice(0, 1), to, output));
  THROWS(Code::wrong_context, to.copy(output, input));
  auto before = from.marker();
  THROWS(Code::wrong_context, to.wait(before));
  THROWS(Code::wrong_context, peer.fence(from, to, {{}, {before}}));
  THROWS(Code::wrong_context, peer.fence(from, to, {{to.marker()}, {}}));
  CHECK(a->queue_stats().submitted == 1 && b->queue_stats().submitted == 2);
  CHECK(to.retire(output).wait().ok());
  THROWS(Code::retired, peer.copy(from, input, to, output));
  CHECK(peer.route().submitted == 0 && peer.route().in_flight == 0);
  group[1].close();
  THROWS(Code::closed, peer.fence(from, to));
  THROWS(Code::closed, fabric.connect(group[0], group[1]));
  CHECK(a->queue_stats().submitted == 1);
}

void relay() {
  auto fabric = pair();
  const auto group = fabric.provision(1, {pick(0), pick(1)});
  const auto a = group[0].context();
  const auto b = group[1].context();
  auto input = a->allocate(64);
  auto output = b->allocate(64);
  auto result = b->allocate(64);
  auto from = a->stream();
  auto to = b->stream();
  auto other = b->stream();
  auto peer = fabric.connect(group[0], group[1]);
  CHECK(to.fill(output, 17).wait().ok());
  checks::Gate gate;
  Graph source;
  auto blocker = source.add(hold(gate));
  source.add(Command::fill(input, 81), {blocker});
  auto run = source.instantiate().launch(a->stream());
  gate.wait();
  auto ready = other.marker();
  auto edge = peer.copy(from, input.slice(2, 52), to, output.slice(7, 52),
                        {{run.completion()}, {ready}});
  auto rewrite = a->stream().fill(input, 0);
  auto probe = other.download(output);
  CHECK(edge.producer.profile().hazards == 1);
  CHECK(edge.producer.profile().dependency_count == 1);
  CHECK(edge.consumer.profile().dependency_count == 3);
  CHECK(edge.consumer.profile().bytes_written == 52);
  CHECK(edge.producer.profile().bytes_read == 52);
  CHECK(edge.producer.profile().label == "peer-read" && edge.consumer.profile().label == "peer-write");
  CHECK(probe.ticket().profile().hazards == 1);
  Graph destination;
  destination.add(Command::copy(result, output));
  auto published = destination.instantiate().launch(to);
  // An idle destination worker must not block on the foreign dependency.
  CHECK(b->stream().marker().wait_for(3s).ok());
  CHECK(published.completion().query().status == Code::pending);
  CHECK(probe.ticket().query().status == Code::pending);
  CHECK(b->queue_stats().dependencies >= 4);
  gate.open();
  CHECK(edge.consumer.wait().ok());
  CHECK(edge.producer.query().ok() && run.wait().ok() && published.wait().ok());
  CHECK(rewrite.wait().ok());
  verify(from, input, 0);
  std::vector<std::uint8_t> expected(64, 17);
  std::fill(expected.begin() + 7, expected.begin() + 59, 81);
  CHECK(probe.get() == expected && to.download(result).get() == expected);
  CHECK(a->queue_stats().dependencies == 0 && b->queue_stats().dependencies == 0);
  auto status = peer.route();
  CHECK(status.submitted == 1 && status.delivered == 1 && status.delivered_bytes == 52);
  CHECK(status.staged_bytes == 0 && status.peak_staged_bytes == 52 && status.peak_in_flight == 1);
  CHECK(status.in_flight == 0 && !status.counter_saturated && !status.discarded);
}

void limits() {
  for (int limit = 0; limit < 4; ++limit) {
    auto fabric = pair(2, 64);
    auto request = pick(1);
    if (limit == 0) {
      request.execution.queue_capacity = 1;
    } else if (limit == 1) {
      request.execution.dependency_budget = 1;
    } else if (limit == 2) {
      request.execution.staging_limit = 63;
    }
    auto group = fabric.provision(1, {pick(0), request});
    auto peer = fabric.connect(group[0], group[1]);
    const auto a = group[0].context();
    const auto b = group[1].context();
    auto from = a->stream();
    auto to = b->stream();
    auto size = limit == 3 ? 65 : 64;
    auto input = a->allocate(size);
    auto output = b->allocate(size);
    checks::Gate gate;
    auto held = to.submit(hold(gate));
    gate.wait();
    auto expected = limit < 2 ? Code::queue_full : Code::out_of_memory;
    THROWS(expected, peer.copy(from, input, to, output));
    CHECK(a->queue_stats().submitted == 0 && b->queue_stats().submitted == 1);
    CHECK(peer.route().submitted == 0 && peer.route().in_flight == 0);
    gate.open();
    CHECK(held.wait().ok());
    CHECK(peer.fence(from, b->stream()).consumer.wait().ok());
  }
}

void revocation() {
  for (auto packets : {1, 2}) {
    auto fabric = pair(packets, 62);
    auto group = fabric.provision(1, {pick(0), pick(1)});
    auto peer = fabric.connect(group[0], group[1]);
    auto alias = peer;
    auto independent = fabric.connect(group[0], group[1]);
    auto a = group[0].context();
    auto b = group[1].context();
    auto from = a->stream();
    auto to = b->stream();
    auto input = a->allocate(32);
    auto output = b->allocate(32);
    checks::Gate gate;
    auto held = from.submit(hold(gate));
    gate.wait();
    from.fill(input, 54);
    auto edge = peer.copy(from, input, to, output);
    alias.revoke();
    alias.revoke();
    CHECK(peer.revoked() && !independent.revoked());
    CHECK(independent.route().in_flight == 1 && independent.route().staged_bytes == 32);
    THROWS(Code::access_denied, peer.fence(from, to));
    auto expected = packets == 1 ? Code::queue_full : Code::out_of_memory;
    THROWS(expected, independent.copy(from, input, to, output));
    gate.open();
    CHECK(held.wait().ok() && edge.consumer.wait().ok());
    verify(to, output, 54);
    CHECK(independent.fence(from, to).consumer.wait().ok());
    const auto status = fabric.inventory().routes.front();
    CHECK(status.submitted == 2 && status.delivered == 2 && status.delivered_bytes == 32);
  }
}

void failure() {
  auto fabric = pair();
  auto group = fabric.provision(1, {pick(0), pick(1)});
  auto peer = fabric.connect(group[0], group[1]);
  auto a = group[0].context();
  auto b = group[1].context();
  auto input = a->allocate(32);
  auto output = b->allocate(32);
  auto from = a->stream();
  auto to = b->stream();
  CHECK(to.fill(output, 19).wait().ok());
  CHECK(from.fill(input, 27).wait().ok());
  auto fail = Command::host("failure", {}, [](Arguments&) {
    throw Error(Code::backend_error, "test error");
  });
  auto bad = a->stream().submit(fail);
  auto edge = peer.copy(from, input, to, output, {{bad}, {}});
  auto result = edge.consumer.wait();
  CHECK(edge.producer.query().status == Code::dependency_failed);
  CHECK(result.status == Code::dependency_failed && result.cause == Code::backend_error);
  CHECK(result.origin == bad.id() && !edge.consumer.profile().start_ns);
  CHECK(edge.consumer.message().find("context " + std::to_string(a->id())) != std::string::npos);
  auto back = fabric.connect(group[1], group[0]).fence(to, a->stream());
  CHECK(back.consumer.wait().origin == bad.id());
  CHECK(back.consumer.message().find("context " + std::to_string(a->id())) != std::string::npos);
  verify(b->stream(), output, 19);
  from.reset();
  to.reset();
  auto local = peer.copy(from, input, to, output, {{}, {b->stream().submit(fail)}});
  CHECK(local.consumer.wait().status == Code::dependency_failed && local.producer.query().ok());
  verify(b->stream(), output, 19);
  to.reset();
  for (bool producer : {false, true}) {
    checks::Gate gate;
    auto held = from.submit(hold(gate));
    gate.wait();
    auto cancelled = peer.copy(from, input, to, output);
    CHECK((producer ? cancelled.producer : cancelled.consumer).cancel());
    CHECK(cancelled.consumer.query().status == Code::pending);
    gate.open();
    CHECK(held.wait().ok());
    auto end = cancelled.consumer.wait();
    CHECK(end.status == (producer ? Code::dependency_failed : Code::cancelled));
    CHECK(end.cause == Code::cancelled && cancelled.producer.query().ok() != producer);
    verify(b->stream(), output, 19);
    from.reset();
    to.reset();
  }
  CHECK(peer.route().discarded == 4 && !peer.route().in_flight);
  CHECK(peer.copy(from, input, to, output).consumer.wait().ok());
  verify(to, output, 27);
}

void simultaneous() {
  auto fabric = pair();
  auto group = fabric.provision(1, {pick(0), pick(1)});
  auto transmit = [&](std::size_t source) {
    auto peer = fabric.connect(group[source], group[1 - source]);
    auto a = group[source].context();
    auto b = group[1 - source].context();
    auto from = a->stream();
    auto to = b->stream();
    auto input = a->allocate(512);
    auto output = b->allocate(512);
    for (unsigned count = 0; count < 256; ++count) {
      const auto value = static_cast<std::uint8_t>(count + 31 * source);
      from.fill(input, value);
      peer.copy(from, input, to, output);
      CHECK(peer.fence(from, to).consumer.wait().ok());
      verify(to, output, value);
    }
    const auto status = peer.route();
    CHECK(status.submitted == 512 && status.delivered == 512 && status.delivered_bytes == 256 * 512);
  };
  auto reverse = std::async(std::launch::async, transmit, 1);
  transmit(0);
  reverse.get();
}

} // namespace

int main() {
  access_control();
  relay();
  limits();
  revocation();
  failure();
  simultaneous();
  std::puts("partition peer copies, dependencies, cancellation and bidirectional stress: PASS");
}
