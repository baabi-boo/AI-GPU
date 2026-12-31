// SPDX-License-Identifier: Apache-2.0
#include "fixture.hpp"

using namespace test;

namespace {

void flow() {
  auto board = device();
  auto lease = board.open(100).reserve(request());
  b2::Context context;
  auto stream = context.stream();
  auto bridge = Bridge(stream, lease);
  auto source = lease.allocate(5024, Domain::managed).map();
  auto sink = lease.allocate(source.size(), Domain::local).map();
  auto input = context.allocate(source.size());
  auto output = context.allocate(sink.size());
  Encoder encoder(lease);
  encoder.copy(0, sink, source);
  encoder.fence(0, Scope::gpu);
  auto program = encoder.finish();
  std::uint8_t pattern[4] = {3, 5, 7, 9};
  b2::Graph graph;
  auto prefetch = graph.add(bridge.prefetch(source, Domain::local));
  auto fill_command = bridge.fill(sink, pattern, sizeof(pattern));
  pattern[2] = 96;
  auto wipe = graph.add(fill_command, {prefetch});
  auto upload = graph.add(bridge.upload(source, input), {wipe});
  auto submit = graph.add(bridge.execute(program), {upload});
  auto download = graph.add(bridge.download(output, sink), {submit});
  graph.add(bridge.discard(source), {download});
  auto executable = graph.instantiate();
  auto info = executable.info();
  VERIFY(info.stats.nodes == 6 && info.stats.levels == 6 && !info.stats.inferred_edges);
  VERIFY(info.stats.distinct_bytes == 2 * output.size() && info.stats.distinct_allocations == 2);
  VERIFY(info.stats.read_bytes == 3 * source.size() && info.stats.written_bytes == 4 * source.size());
  for (unsigned trial = 0; trial < 7; ++trial) {
    auto payload = data(input.size(), trial + 7);
    stream.upload(input, payload.data(), payload.size());
    auto run = executable.launch(stream);
    VERIFY(run.wait().ok());
    VERIFY(stream.download(output).get() == payload);
    VERIFY(sink.read() == payload && source.pages().front().domain == 0);
    auto profile = run.ticket(submit).profile();
    VERIFY(profile.kind == b2::Kind::host && profile.label == "DRM queue program");
    VERIFY(profile.bytes_read == source.size() && profile.bytes_written == sink.size());
    VERIFY(run.ticket(download).profile().bytes_read == source.size());
    VERIFY(run.ticket(prefetch).profile().bytes_read == 0);
    VERIFY(run.profile().nodes.size() == 6);
  }
  VERIFY(stream.submit(fill_command).wait().ok());
  VERIFY(sink.slice(0, 4).read() == Bytes({3, 5, 7, 9}));
  VERIFY(lease.statistics().retired == 14);
  board.audit();
}

void before_submission() {
  auto lease = reserve();
  b2::Context context;
  auto stream = context.stream();
  b2::Context other;
  auto outside = other.stream();
  auto bridge = Bridge(stream, lease);
  auto sibling = Bridge(context.stream(), lease);
  auto storage = lease.allocate(8, Domain::system).map();
  auto host = context.allocate(8);
  auto foreign = reserve();
  auto buffer = foreign.allocate(8, Domain::system);
  REJECT(Code::wrong_context, Bridge(outside, lease));
  REJECT(Code::wrong_context, bridge.upload(buffer, host));
  REJECT(Code::wrong_context, bridge.download(host, buffer));
  REJECT(Code::invalid_argument, bridge.upload(storage, host.slice(0, 7)));
  REJECT(Code::invalid_argument, bridge.download(host, storage.slice(1, 7)));
  REJECT(Code::invalid_argument, bridge.fill(storage, nullptr, 8));
  REJECT(Code::invalid_argument, bridge.prefetch(storage, Domain::local));
  REJECT(Code::wrong_context, stream.submit(bridge.download(other.allocate(8), storage)));
  REJECT(Code::wrong_context, outside.submit(bridge.download(host, storage)));
  Encoder encoder(foreign);
  encoder.fence(0, Scope::gpu);
  REJECT(Code::wrong_context, bridge.execute(encoder.finish()));
  b2::Graph graph;
  graph.add(bridge.upload(storage, host));
  graph.add(sibling.download(context.allocate(8), lease.allocate(8, Domain::system)));
  REJECT(Code::invalid_argument, graph.instantiate());
  auto executable = graph.instantiate({b2::HazardPolicy::infer});
  VERIFY(executable.info().stats.inferred_edges == 1);
  REJECT(Code::wrong_context, executable.launch(outside));
  VERIFY(executable.launch(stream).wait().ok());
}

void failed_download() {
  auto lease = reserve();
  b2::Context context;
  auto stream = context.stream();
  Bridge bridge(stream, lease);
  auto source = lease.allocate(2 * page, Domain::managed).map();
  source.slice(0, page).prefetch(Domain::system);
  fill(source.slice(0, page), 0x66);
  auto host = context.allocate(source.size());
  stream.fill(host, 0xaa);
  auto read = stream.submit(bridge.download(host, source));
  auto chained = stream.marker();
  VERIFY(read.wait().status == Code::busy);
  VERIFY(read.message().find("after 4096 bytes") != std::string::npos);
  auto skipped = chained.wait();
  VERIFY(skipped.status == Code::dependency_failed && skipped.cause == Code::busy);
  VERIFY(skipped.origin == read.id());
  stream.reset();
  VERIFY(stream.download(host).get() == Bytes(source.size(), 0xaa));
  VERIFY(lease.fault() && lease.statistics().host_read_bytes == page);
  lease.resolve(*lease.fault(), Domain::local);
  VERIFY(stream.submit(bridge.download(host, source)).wait().ok());
  VERIFY(stream.download(host).get() == source.read());
  auto guard = source.info().version;
  auto stale = bridge.upload(source, host, guard);
  fill(source, 0x12);
  VERIFY(stream.submit(stale).wait().status == Code::busy);
  stream.reset();
  VERIFY(source.read() == Bytes(source.size(), 0x12));
  source.protect(Mode::read);
  VERIFY(stream.submit(bridge.upload(source, host)).wait().status == Code::access_denied);
  stream.reset();
  Encoder enc(lease);
  enc.wait(2, source.slice(0, 8), 0);
  auto blocked = stream.submit(bridge.execute(enc.finish()));
  VERIFY(blocked.wait().status == Code::busy);
  stream.reset();
  Encoder slow(lease);
  for (unsigned i = 0; i <= DRM_AIGPU_STEP_MAX; ++i) {
    slow.fence(1, Scope::gpu);
  }
  auto exhausted = stream.submit(bridge.execute(slow.finish(), {1, 0, 0}));
  VERIFY(exhausted.wait().status == Code::callback_failed);
}

void ordering() {
  b2::Context context;
  auto a = context.stream();
  auto b = context.stream(b2::Priority::high);
  auto lease = reserve();
  auto source = lease.allocate(8, Domain::system);
  auto other = lease.allocate(8, Domain::system);
  Bridge left(a, lease);
  Bridge right(b, lease);
  auto host = context.allocate(8);
  auto lease2 = reserve();
  Bridge independent(b, lease2);
  auto scratch = lease2.allocate(8, Domain::local);
  checks::Gate gate;
  auto hold = a.submit(b2::Command::host("block", {}, [&](b2::Arguments&) { gate.hold(); }));
  gate.wait();
  std::uint8_t byte = 33;
  auto producer = a.submit(left.fill(source, &byte, 1));
  auto consumer = b.submit(right.download(host, source));
  auto cancelled = b.submit(right.fill(other, &byte, 1));
  auto high = context.stream();
  auto bypass = high.submit(independent.fill(scratch, &byte, 1));
  VERIFY(bypass.wait_for(std::chrono::seconds(5)).ok() && scratch.read() == Bytes(8, 33));
  VERIFY(producer.query().status == Code::pending && consumer.query().status == Code::pending);
  VERIFY(cancelled.cancel());
  gate.open();
  VERIFY(hold.wait().ok() && producer.wait().ok() && consumer.wait().ok());
  VERIFY(cancelled.wait().status == Code::cancelled);
  VERIFY(consumer.profile().hazards >= 1);
  VERIFY(other.read() == Bytes(8));
  VERIFY(a.download(host).get() == Bytes(8, 33));
}

b2::Executable retained(b2::Stream stream, File file, b2::Buffer destination) {
  auto lease = file.reserve(request());
  Bridge bridge(stream, lease);
  auto source = lease.allocate(8, Domain::local).map();
  Encoder encoder(lease);
  encoder.signal(0, source, 0x0123456789abcdefULL);
  b2::Graph graph;
  auto node = graph.add(bridge.execute(encoder.finish()));
  graph.add(bridge.download(destination, source), {node});
  return graph.instantiate();
}

void lifetime() {
  b2::Context context;
  auto file = device().open(100);
  auto host = context.allocate(8);
  auto stream = context.stream();
  {
    auto executable = retained(stream, file, host);
    VERIFY(!file.cleanup().leases);
    VERIFY(executable.launch(stream).wait().ok());
    auto result = stream.download(host).get();
    VERIFY(result == Bytes({0xef, 0xcd, 0xab, 0x89, 0x67, 0x45, 0x23, 0x01}));
    VERIFY(!file.cleanup().objects);
  }
  context.close();
  auto final = file.cleanup();
  VERIFY(final.leases == 1 && final.mappings == 1 && final.objects == 1 && final.queues == 1);
  VERIFY(!final.errors);
}

} // namespace

int main() {
  flow();
  before_submission();
  failed_download();
  ordering();
  lifetime();
  return pass("command");
}
