// SPDX-License-Identifier: Apache-2.0
#include "collective/run.h"
#include "collective/extension.h"
#include "noc/traffic.h"
#include "noc/wires.h"

#include <cmath>
#include <cstring>
#include <limits>

namespace {

using namespace vortex::b2::noc;

template <typename T>
void put(Block& data, unsigned index, T word) {
  for (unsigned i = 0; i < sizeof(T); ++i) {
    data.at(index * sizeof(T) + i) = static_cast<uint8_t>(word >> (i * 8));
  }
}

template <typename T>
T get(const Block& data, unsigned index) {
  T value = 0;
  for (unsigned i = 0; i < sizeof(T); ++i) {
    value |= static_cast<T>(data.at(index * sizeof(T) + i)) << (i * 8);
  }
  return value;
}

uint32_t sum(uint32_t left, uint32_t right) {
  static_assert(sizeof(float) == 4 && std::numeric_limits<float>::is_iec559);
  float first;
  float second;
  std::memcpy(&first, &left, 4);
  std::memcpy(&second, &right, 4);
  float result = first + second;
  if (std::isnan(result)) {
    return 0x7fc00000;
  }
  uint32_t bits;
  std::memcpy(&bits, &result, 4);
  return bits;
}

void arithmetic() {
  check::Random random(0x1259764);
  for (unsigned i = 0; i < 8192; ++i) {
    auto a = random.bytes<Block>();
    auto b = random.bytes<Block>();
    if (i % 3 == 1) {
      for (size_t j = 3; j < b.size(); j += 4) {
        b[j] = a[j] ^ 128;
      }
    }
    auto result = reduce(LaneType::fp32, Reduction::add, a, b);
    for (unsigned lane = 0; lane < 16; ++lane) {
      auto x = get<uint32_t>(a, lane);
      auto y = get<uint32_t>(b, lane);
      REQUIRE(get<uint32_t>(result, lane) == sum(x, y));
    }
  }
  Block a{};
  Block b{};
  for (unsigned i = 0; i < 65536; i += 32) {
    for (unsigned j = 0; j < 32; ++j) {
      put(a, j, static_cast<uint16_t>(i + j));
    }
    auto half = reduce(LaneType::fp16, Reduction::maximum, a, a);
    auto short_float = reduce(LaneType::bf16, Reduction::minimum, a, a);
    for (unsigned j = 0; j < 32; ++j) {
      auto magnitude = (i + j) & 0x7fff;
      auto expected = magnitude > 0x7c00 ? 0x7e00 : i + j;
      if (magnitude < 1024) {
        expected &= 0x8000;
      }
      REQUIRE(get<uint16_t>(half, j) == expected);
      REQUIRE(get<uint16_t>(short_float, j) == (magnitude > 0x7f80 ? 0x7fc0 : i + j));
    }
  }
  put(a, 0, uint32_t{0x80000000});
  put(a, 1, uint32_t{0x3f800001});
  put(a, 2, uint32_t{0x3f800000});
  put(a, 3, uint32_t{0x007fffff});
  put(a, 4, uint32_t{0x7f800000});
  put(a, 5, uint32_t{0x7f7fffff});
  put(b, 1, uint32_t{0x33800000});
  put(b, 2, uint32_t{0x33800000});
  put(b, 3, uint32_t{1});
  put(b, 4, uint32_t{0xff800000});
  put(b, 5, uint32_t{0x73000000});
  auto sum32 = reduce(LaneType::fp32, Reduction::add, a, b);
  REQUIRE(get<uint32_t>(sum32, 0) == 0);
  REQUIRE(get<uint32_t>(sum32, 1) == 0x3f800002);
  REQUIRE(get<uint32_t>(sum32, 2) == 0x3f800000);
  REQUIRE(get<uint32_t>(sum32, 3) == 0x00800000);
  REQUIRE(get<uint32_t>(sum32, 4) == 0x7fc00000);
  REQUIRE(get<uint32_t>(sum32, 5) == 0x7f800000);
  REQUIRE(has_nan(LaneType::fp32, sum32));
  REQUIRE(!has_nan(LaneType::int32, sum32));
  auto min32 = reduce(LaneType::fp32, Reduction::minimum, a, b);
  REQUIRE(get<uint32_t>(min32, 0) == 0x80000000);
  put(a, 1, uint64_t{1} << 63);
  put(b, 1, (uint64_t{1} << 63) - 1);
  auto imin = reduce(LaneType::int64, Reduction::minimum, a, b);
  auto imax = reduce(LaneType::int64, Reduction::maximum, a, b);
  REQUIRE(get<uint64_t>(imin, 1) == get<uint64_t>(a, 1));
  REQUIRE(get<uint64_t>(imax, 1) == get<uint64_t>(b, 1));
  put(a, 2, UINT64_MAX);
  put(b, 2, uint64_t{1});
  auto isum = reduce(LaneType::int64, Reduction::add, a, b);
  REQUIRE(get<uint64_t>(isum, 2) == 0);
  check::rejects([&] { reduce(static_cast<LaneType>(8), Reduction::minimum, a, b); });
  check::rejects([&] { reduce(LaneType::bf16, static_cast<Reduction>(4), a, b); });
  check::rejects([&] { has_nan(static_cast<LaneType>(8), a); });
}

void ordering() {
  Geometry geometry;
  Reorder order(geometry);
  Flit flit;
  OrderControl control;
  control.skip = true;
  control.timeout = 1;
  for (unsigned i = 0; i < 1024; ++i) {
    flit.header.sequence = i & 15;
    put(flit.payload, 0, uint32_t{i});
    auto decision = order.advance(flit, true, control);
    REQUIRE(decision.ready && decision.arrival == Arrival::head);
    REQUIRE(!order.state().output.valid);
    order.advance({}, true, control);
    REQUIRE(order.state().output.valid);
    REQUIRE(get<uint32_t>(order.state().output.held->payload, 0) == i);
  }
  REQUIRE(order.stream(0).epochs == 64);
  flit.header.sequence = 1;
  order.advance(flit, true, control);
  auto check = order.advance(flit, true, control);
  REQUIRE(check.arrival == Arrival::duplicate);
  REQUIRE(order.state().duplicate);
  flit.header.sequence = 0;
  REQUIRE(order.inspect(flit, true, control).skip_conflict);
  control.skip = false;
  order.advance(flit, true, control);
  REQUIRE(order.stream(0).fault);
  order.advance({}, true, control);
  REQUIRE(order.state().output.held->header.sequence == 0);
  order.advance({}, true, control);
  REQUIRE(order.state().output.held->header.sequence == 1);
  REQUIRE(!order.stream(0).valid);
  control.enabled = false;
  REQUIRE(!order.inspect(flit, false, control).fault);
  REQUIRE(!order.advance(flit, false, control).ready);
  order.reset();
  REQUIRE(order.counters().retired == 0);
  REQUIRE(!order.stream(0).epochs);
  control.flush = 16;
  check::rejects([&] { order.advance({}, true, control); });
  check::rejects<std::out_of_range>([&] { order.stream(4); });
  check::rejects<std::out_of_range>([&] { order.stream(0).present(16); });
}

void hazards() {
  Geometry geometry;
  Extension ext(geometry);
  ExtensionInput setup;
  auto& cfg = setup.configure.emplace();
  cfg.children = 6;
  cfg.root = true;
  setup.observed = Flit{};
  ext.advance(setup);

  ExtensionInput input;
  Flit first;
  first.header.source = geometry.point(1);
  first.header.operation = static_cast<unsigned>(Operation::tensor_reduction);
  first.header.form = Form::single;
  first.payload[0] = 1;
  input.observed = encode(first).flit;
  input.reorder_ready = false;
  auto decision = ext.advance(input);
  REQUIRE(!decision.order.ready && decision.collective);
  input.reorder_ready = true;
  REQUIRE(ext.advance(input).order.ready);
  first.header.source = geometry.point(2);
  input.observed = encode(first).flit;
  ext.advance(input);
  ext.advance({});
  auto& output = ext.collectives().output();
  REQUIRE(output.valid);
  REQUIRE(output.held->payload[0] == 3);
  REQUIRE(ext.collectives().counters().arrivals == 3);
  REQUIRE(ext.reorder().counters().retired == 3);
  ext.reset();
  REQUIRE(ext.performance().pack().words() == Performance{}.pack().words());

  Collectives engine(geometry);
  TreeInput tree;
  tree.configure = cfg;
  tree.configure->children = 2;
  tree.configure->timeout = 1;
  engine.advance(tree);
  tree.configure.reset();
  first.header.source = geometry.point(1);
  tree.local.emplace().payload[0] = 77;
  tree.network = encode(first).flit;
  engine.advance(tree);
  engine.advance({});
  REQUIRE(engine.output().valid && engine.output().held->payload[0] == 1);
  tree.local->group = 8;
  check::rejects([&] { engine.advance(tree); });
  REQUIRE(engine.flags().done == 1);
  input.observed.reset();
  input.trace.address = 64;
  check::rejects<std::out_of_range>([&] { ext.advance(input); });
  input.trace.address = 0;
  input.credits[0][4] = 32;
  check::rejects<std::out_of_range>([&] { ext.advance(input); });
  REQUIRE(ext.trace().state().cycle == 0);
  input.credits[0][4] = 0;
  input.rate = RateStep{static_cast<Quality>(4), 1, 2};
  check::rejects<std::out_of_range>([&] { ext.advance(input); });
}

void distribution() {
  wires::Session session;
  Geometry geometry(4, 4);
  Forest forest("tree", geometry, {1, 4, true});
  auto& platform = vortex::SimPlatform::instance();
  platform.reset();
  TreeBatch batch;
  for (unsigned i = 0; i < 8; ++i) {
    auto& task = batch.tasks.emplace_back();
    task.group = 7 - i;
    task.op = static_cast<Collective>(i % 4);
    task.root = i;
    task.participants = i < 4 ? 0xffff : 0xacff;
    task.radix = i % 5 + 2;
    task.slice = i;
    for (unsigned site = 0; site < 16; ++site) {
      for (unsigned j = 0; j < 16; ++j) {
        put(task.input[site], j, uint32_t{1000 * site + j});
      }
    }
  }
  uint64_t previous = 0;
  auto result = run(forest, batch, [&](uint64_t cycle, const Distribution& data) {
    REQUIRE(cycle > previous);
    REQUIRE(data.data.header.die);
    previous = cycle;
  });
  REQUIRE(platform.idle() && !forest.busy());
  REQUIRE(result.elapsed == platform.cycles());
  REQUIRE(result.posting_stalls > 0);
  REQUIRE(result.endpoint_stalls > 0);
  REQUIRE(result.blocked_sources > 0);
  unsigned copies = 0;
  for (const auto& task : batch.tasks) {
    auto& record = result.groups[task.group];
    REQUIRE(record.completed == task.participants);
    REQUIRE(!record.expired);
    auto& value = record.result->payload;
    Fanout tree(geometry, task, batch.timeout);
    REQUIRE(tree.member(task.root));
    unsigned peers = 0;
    Block expected{};
    for (unsigned n = 0; n < 16; ++n) {
      if (task.participants & (1u << n)) {
        peers += n != task.root;
        for (unsigned j = 0; j < 16; ++j) {
          auto total = get<uint32_t>(expected, j);
          put(expected, j, total + 1000 * n + j);
        }
      }
    }
    switch (task.op) {
    case Collective::allreduce:
      REQUIRE(value == expected);
      copies += 2 * peers;
      break;
    case Collective::broadcast:
      REQUIRE(value == task.input[task.root]);
      copies += peers;
      break;
    case Collective::reduce_scatter: {
      Block slice{};
      put(slice, 0, get<uint32_t>(expected, task.slice));
      REQUIRE(value == slice);
      copies += peers;
      break;
    }
    case Collective::barrier:
      REQUIRE(get<uint16_t>(value, 0) == tree.children(task.root));
      copies += 2 * peers;
      break;
    }
  }
  REQUIRE(result.copies == copies);
  std::cout << "Forest " << result.elapsed << " cycles " << result.transfers
            << " transfers " << copies << " copies " << result.endpoint_stalls
            << " endpoint stalls " << result.blocked_sources << " blocked sources\n";
  batch.timeout = 1;
  auto expired = run(forest, batch);
  REQUIRE(expired.elapsed >= expired.transfers);
  REQUIRE(expired.groups[7].expired);
  REQUIRE(expired.groups[7].result->payload == result.groups[7].result->payload);

  batch.tasks.resize(1);
  auto& task = batch.tasks.front();
  task.participants = 1;
  task.root = 0;
  auto single = run(forest, batch);
  REQUIRE(!single.copies && single.transfers == 1);
  REQUIRE(single.groups[7].result->payload == task.input[0]);
  task.participants = 0x7fff;
  task.radix = 1;
  check::rejects([&] { run(forest, batch); });
  task.participants = 0x03;
  Fanout tree(geometry, task, 12);
  check::rejects<std::out_of_range>([&] { tree.command(17); });
  task.root = 32;
  check::rejects([&] { run(forest, batch); });
  task.root = 0;
  batch.tasks.push_back(batch.tasks.front());
  check::rejects([&] { run(forest, batch); });
  REQUIRE(platform.idle());
  check::rejects([&] { TreeTiming{1, 0, false}.validate(); });
}

} // namespace

int main() {
  return check::run("NoC collectives native", [] {
    arithmetic();
    ordering();
    hazards();
    distribution();
  });
}
