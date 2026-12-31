// SPDX-License-Identifier: Apache-2.0
#include "../drm/fixture.hpp"
#include "../native/args.hpp"
#include <aigpu/drm_native.hpp>
#include "paged.hpp"
#include "migration.hpp"

using namespace test;
namespace vx = b2::native;

namespace {

struct Fixture {
  explicit Fixture(const vx::Device& device)
    : device(device)
    , queue(device.queue())
    , stream(context.stream())
    , lease(reserve(FaultPolicy::system))
    , driver(stream, lease)
    , accelerator(stream, queue) {
  }

  vx::Device device;
  vx::Queue queue;
  b2::Context context;
  b2::Stream stream;
  Lease lease;
  Bridge driver;
  vx::Bridge accelerator;
};

void shapes(Fixture& f) {
  constexpr vx::Extent extent{17, 3, 4};
  constexpr vx::Pitches pitch{23, 88};
  auto storage = f.device.allocate(400);
  auto view = vx::Region(storage.slice(5, 360), extent, pitch);
  auto src = f.lease.allocate(view.bytes() + 1, Domain::local).slice(1, view.bytes());
  auto dst = f.lease.allocate(view.bytes(), Domain::system).map();
  VERIFY(view.bytes() == 204 && !view.contiguous());
  auto host = f.context.allocate(3 * 208 + 1);
  for (auto size : {7u, 17u, 41u, 94u, 102u, 208u}) {
    NativeRoute route(f.driver, f.accelerator, host, {3, size});
    auto send = route.send(view, src);
    auto recv = route.receive(dst, view);
    auto info = send.info();
    auto expected = size < 17 ? 36u : size == 17 ? 12u : size == 41 ? 8u : size == 94 ? 4u
                  : size == 102 ? 2u : 1u;
    VERIFY(info.pieces == expected && info.bytes == src.size());
    VERIFY(info.slot_bytes == size && info.slots == std::min(3u, expected));
    VERIFY(info.direction == Direction::to_native);
    VERIFY(recv.info().direction == Direction::from_native);
    VERIFY(info.native_rectangles == (size < 34 ? 0 : size == 41 ? 4 : expected));
    REJECT(Code::out_of_range, send.piece(info.pieces));
    auto input = data(src.size(), size + 119);
    write(src, input);
    fill(dst, 99);
    f.queue.fill(storage, 0xca).wait();
    std::size_t cursor = 0;
    for (std::size_t i = 0; i < expected; ++i) {
      auto piece = send.piece(i);
      VERIFY(piece.bytes > 0 && piece.bytes <= size && piece.driver_offset == cursor);
      VERIFY(piece.staging_offset == (i % 3) * size);
      VERIFY(piece.native_offset == (cursor / 51) * 88 + (cursor % 51 / 17) * 23 + cursor % 17);
      VERIFY(piece.bytes == piece.extent.width * piece.extent.rows * piece.extent.slices);
      VERIFY(piece.driver_offset == recv.piece(i).driver_offset);
      cursor += piece.bytes;
    }
    VERIFY(cursor == src.size());
    auto program = send.compile();
    VERIFY(program.info().stats.nodes == 2 * expected);
    VERIFY(program.launch(f.stream).wait().ok());
    Bytes raw(400, 0xca);
    for (std::size_t z = 0; z < 4; ++z) {
      for (std::size_t y = 0; y < 3; ++y) {
        std::copy_n(input.begin() + 51 * z + 17 * y, 17, raw.begin() + 5 + 88 * z + 23 * y);
      }
    }
    VERIFY(f.queue.read(storage).get() == raw);
    VERIFY(recv.compile().launch(f.stream).wait().ok());
    VERIFY(dst.read() == input);
  }
}

void restrictions(Fixture& f) {
  auto staging = f.context.allocate(8);
  auto storage = f.device.allocate(4096);
  auto source = f.lease.allocate(4096, Domain::local);
  auto other = reserve().allocate(4096, Domain::system);
  b2::Context context;
  auto outside = context.allocate(8);
  REJECT(Code::invalid_handle, NativeRoute(f.driver, f.accelerator, {}));
  REJECT(Code::invalid_argument, NativeRoute(f.driver, f.accelerator, staging, {0, 1}));
  REJECT(Code::invalid_argument, NativeRoute(f.driver, f.accelerator, staging, {9, 0}));
  REJECT(Code::out_of_range, NativeRoute(f.driver, f.accelerator, staging, {3, 3}));
  REJECT(Code::wrong_context, NativeRoute(f.driver, f.accelerator, outside));
  NativeRoute narrow(f.driver, f.accelerator, staging, {1, 1});
  REJECT(Code::out_of_range, narrow.send(storage, source));
  REJECT(Code::wrong_context, narrow.receive(other, storage));
  REJECT(Code::invalid_argument, narrow.send(storage, source.slice(0, 42)));
  auto only = narrow.send(storage.slice(0, 4), source.slice(4, 4));
  auto single = only.compile();
  VERIFY(single.info().stats.levels == 8);
  VERIFY(single.info().stats.distinct_bytes == 1);
  REJECT(Code::wrong_context, single.launch(context.stream()));
  b2::Graph graph;
  auto nodes = only.append(graph);
  VERIFY(nodes.reads.size() == 4 && nodes.writes.size() == 4);
  VERIFY(nodes.completion == nodes.writes.back());
  only.append(graph);
  REJECT(Code::invalid_argument, graph.instantiate());
  auto invalid = f.lease.allocate(12, Domain::local);
  auto normal = NativeRoute(f.driver, f.accelerator, staging);
  auto with_tail = normal.send(storage.slice(0, 12), invalid);
  VERIFY(with_tail.info().slot_bytes == 4 && with_tail.info().slots == 2);
  auto target = source.map(Mode::read);
  auto denied = normal.receive(target.slice(0, 4), storage.slice(0, 4));
  auto failed = denied.compile().launch(f.stream);
  VERIFY(failed.wait().cause == Code::access_denied);
  f.stream.reset();
}

vx::Launch affine(const vx::Module& module, const vx::Buffer& output, const vx::Buffer& input,
                  std::uint32_t scale, std::uint32_t bias) {
  auto params = vx::Params::copy(Affine{0, 0, 64, 1, 1, scale, bias, 0});
  params.bind(offsetof(Affine, source), input, Mode::read);
  params.bind(offsetof(Affine, destination), output, Mode::write);
  return vx::Launch(module.kernel("affine3"), vx::Geometry::cover({64}, {8}), std::move(params));
}

void dispatch(Fixture& f, const vx::Module& module) {
  auto x = f.device.allocate(256);
  auto y = f.device.allocate(256);
  auto scratch = f.context.allocate(2 * 39);
  auto host = f.context.allocate(256);
  auto lease = f.lease;
  auto source = lease.allocate(256, Domain::managed).map();
  auto intermediate = lease.allocate(256, Domain::local).map();
  auto output = lease.allocate(256, Domain::managed).map();
  auto flag = lease.allocate(8, Domain::system).map();
  NativeRoute route(f.driver, f.accelerator, scratch);
  Encoder before(lease);
  before.fill64(0, source, 0x7fdba192ff0173caULL);
  before.signal(0, flag, 5);
  Encoder after(lease);
  after.wait(1, flag, 5);
  after.copy(1, output, intermediate);
  after.signal(1, flag, 6);
  b2::Graph graph;
  auto prepare = graph.add(f.driver.execute(before.finish()));
  auto send = route.send(x, source).append(graph, {prepare});
  auto launch = graph.add(f.accelerator.launch(affine(module, y, x, 1, 0)), {send.completion});
  auto receive = route.receive(intermediate, y).append(graph, {launch});
  auto finish = graph.add(f.driver.execute(after.finish()), {receive.completion});
  auto readback = graph.add(f.driver.download(host, output), {finish});
  auto executable = graph.instantiate();
  VERIFY(executable.info().stats.nodes == 32 && !executable.info().stats.inferred_edges);
  VERIFY(send.reads.size() == 7 && receive.writes.size() == 7);
  auto initial = f.queue.stats();
  for (std::uint32_t scale : {1U, 33U, UINT32_MAX}) {
    auto patched = affine(module, y, x, scale, 941);
    executable.update(executable.generation(), {{launch, f.accelerator.launch(patched)}});
    auto run = executable.launch(f.stream);
    auto completion = run.wait();
    if (!completion.ok()) {
      std::fprintf(stderr, "native graph failed %s\n", b2::name(completion.cause));
    }
    VERIFY(completion.ok());
    VERIFY(run.ticket(launch).profile().kind == b2::Kind::native_launch);
    VERIFY(run.ticket(readback).profile().bytes_written == 256);
    VERIFY(run.ticket(send.completion).profile().kind == b2::Kind::native_upload);
    VERIFY(run.ticket(receive.reads[0]).profile().kind == b2::Kind::native_download);
    VERIFY(word(flag) == 6);
    auto packed = f.stream.download(host).get();
    for (std::uint32_t index = 0; index < 64; ++index) {
      auto initial = index % 2 ? 0x7fdba192U : 0xff0173caU;
      auto expected = initial * scale + 941;
      for (unsigned j = 0; j < 4; ++j) {
        VERIFY(packed[4 * index + j] == ((expected >> (8 * j)) & 255));
      }
    }
  }
  f.queue.finish();
  auto end = f.queue.stats();
  VERIFY(end.launches - initial.launches == 3);
  VERIFY(end.host_to_device - initial.host_to_device == 3 * x.size());
  VERIFY(end.device_to_host - initial.device_to_host == 3 * y.size());
  VERIFY(!end.failed && !end.in_flight);
  VERIFY(lease.statistics().programs == 6 && !lease.statistics().failures);
}

} // namespace

int main() {
  auto device = vx::Device::open("simx");
  auto module = device.load(vx::Image::read("kernel.vxbin"));
  Fixture fixture(device);
  shapes(fixture);
  restrictions(fixture);
  dispatch(fixture, module);
  paged(fixture.context, device, module);
  migrated(fixture.context, device, module);
  return pass("native staging, paging and migration + 6 RV64 launches");
}
