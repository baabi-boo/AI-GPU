// SPDX-License-Identifier: Apache-2.0
#include "cases.hpp"

#include <cstring>

namespace cases {
namespace {

using Words = std::vector<std::uint32_t>;

Words download(const b2::Stream& stream, const b2::Buffer& buffer) {
  Words result(buffer.size() / sizeof(std::uint32_t));
  auto read = stream.download(buffer).get();
  std::memcpy(result.data(), read.data(), read.size());
  return result;
}

void replay(const vx::Device& device, const vx::Module& module) {
  auto q = device.queue();
  auto r = device.queue();
  b2::Options options;
  options.trace_capacity = 128;
  options.staging_limit = 256;
  b2::Context context(options);
  auto stream = context.stream();
  auto worker = context.stream();
  vx::Bridge owner(stream, q);
  vx::Bridge peer(worker, r);
  auto host = context.allocate(256);
  auto output = context.allocate(256);
  auto x = device.allocate(256);
  auto y = device.allocate(256);
  auto z = device.allocate(256);
  auto first = affine(module, y, x, 9, 2, {64}, {8});
  auto next = affine(module, z, y, 3, 17, {64}, {8});
  auto again = affine(module, z, z, 7, 4, {64}, {8});
  b2::Graph graph;
  graph.add(owner.upload(x, host));
  auto multiply = graph.add(peer.launch(first));
  graph.add(owner.batch(vx::Batch({next, again})));
  graph.add(peer.copy(y, z));
  graph.add(owner.barrier());
  auto read = graph.add(peer.download(output, y));
  THROWS(Code::invalid_argument, graph.instantiate());
  auto program = graph.instantiate({b2::HazardPolicy::infer});
  CHECK(program.info().stats.max_staging_bytes == 256);
  CHECK(program.info().stats.levels == 6);
  CHECK(program.info().stats.read_bytes == 6 * 256);
  CHECK(program.info().stats.written_bytes == 6 * 256);
  for (std::uint32_t scale : {9, 3, 17}) {
    auto patch = affine(module, y, x, scale, 2, {64}, {8});
    program.update(program.generation(), {{multiply, owner.launch(patch)}});
    Words data(64);
    for (std::size_t i = 0; i < data.size(); ++i) {
      data[i] = i + scale;
    }
    stream.upload(host, data.data(), host.size());
    auto result = program.launch(stream);
    CHECK(result.wait().ok());
    CHECK(result.ticket(multiply).profile().bytes_read == 256);
    CHECK(result.ticket(multiply).profile().kind == b2::Kind::native_launch);
    CHECK(result.ticket(read).profile().kind == b2::Kind::native_download);
    CHECK(result.profile().critical_path.size() == 6);
    for (auto& n : data) {
      n = ((n * scale + 2) * 3 + 17) * 7 + 4;
    }
    CHECK(download(worker, output) == data);
  }
  auto different = affine(module, y, x.slice(0, 128), 7, 8, {32}, {8});
  THROWS(Code::invalid_argument, program.update(program.generation(),
                                              {{multiply, owner.launch(different)}}));
  THROWS(Code::invalid_argument, owner.upload(x, host.slice(0, 128)));
  THROWS(Code::invalid_argument, peer.download(host, y.slice(0, 128)));
  THROWS(Code::invalid_argument, peer.copy(z, z));
  b2::Context foreign;
  auto remote = foreign.stream();
  THROWS(Code::wrong_context, vx::Bridge(remote, q));
  THROWS(Code::wrong_context, program.launch(remote));
  CHECK(context.take_traces().size() == 24);
}

void domains(const vx::Device& device) {
  b2::Context context;
  auto first = context.stream();
  auto second = context.stream();
  auto q = device.queue();
  auto other = device.queue();
  vx::Bridge a(first, q);
  vx::Bridge b(second, other);
  auto words = device.allocate(64);
  auto storage = context.allocate(64);
  checks::Gate gate;
  auto hold = first.submit(a.exclusive("gate", {}, [&](auto, auto, auto&) { gate.hold(); }));
  gate.wait();
  auto write = second.submit(b.fill(words, 0x75));
  CHECK(write.query().status == Code::pending);
  gate.open();
  CHECK(write.wait().ok() && hold.wait().ok());
  CHECK(write.profile().hazards >= 1);
  CHECK(first.submit(a.download(storage, words)).wait().ok());
  CHECK(download(second, storage) == Words(16, 0x75757575));
  std::uint32_t pattern = 0x76543210;
  auto fill = b.fill(words, &pattern, sizeof(pattern));
  pattern = 0;
  CHECK(second.submit(fill).wait().ok());
  CHECK(first.submit(a.download(storage, words)).wait().ok());
  CHECK(download(first, storage) == Words(16, 0x76543210));
  auto bad = second.submit(b.exclusive("reject host writes", {{storage, Mode::write}},
                                       [](auto, auto, auto& args) {
    std::memset(args.write(0), 0, args.size(0));
    throw b2::Error(Code::malformed_data, "invalid external report");
  }));
  CHECK(bad.wait().status == Code::malformed_data);
  CHECK(download(first, storage) == Words(16, 0x76543210));
  second.reset();

  vx::Bridge tiny(first, device.queue({b2::Priority::normal, true, 1, 32}));
  CHECK(first.submit(tiny.download(storage, words)).wait().status == Code::queue_full);
  CHECK(download(second, storage) == Words(16, 0x76543210));
}

} // namespace

void bridge(const vx::Device& device, const vx::Module& module) {
  replay(device, module);
  domains(device);
}

} // namespace cases
