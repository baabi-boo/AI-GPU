// SPDX-License-Identifier: Apache-2.0
#include "../check.hpp"
#include <aigpu/ccl/driver.hpp>
#include <aigpu/ccl/device_plan.hpp>
#include "../../../sw/ccl/device/compute.hpp"
#include "../../../sw/ccl/device/reports.hpp"

#include <algorithm>
#include <future>
#include <numeric>
#include <random>
#include <type_traits>

namespace {

using namespace suite;
using namespace std::chrono_literals;
using resident::RankPlan;
using resident::Side;
using transport::Program;
namespace abi = resident::abi;

void addresses(const TensorPlan& tensor, const RankPlan& projection, Side side) {
  const auto& plan = tensor.plan();
  const bool input = side == Side::input;
  const auto rank = projection.rank();
  const auto width = element_bytes(tensor.request().type);
  const auto wire = reduces(tensor.request().operation) ? 16 : width;
  const auto& layout = input ? tensor.input(rank) : tensor.output(rank);
  std::vector<bool> visited(layout.bytes() / width);
  for (const auto& slot : plan.local(rank).slots) {
    const auto& block = plan.segments()[slot.segment].extent;
    const auto owner = input ? block.source : block.destination;
    if (owner != every_rank && owner != rank) {
      continue;
    }
    const auto base = input ? block.input_offset : block.output_offset;
    for (std::size_t i = 0; i < block.elements; ++i) {
      const auto packed = base + i * width;
      const auto index = packed / width;
      CHECK(!visited.at(index));
      visited.at(index) = true;
      const auto actual = projection.locate(side, index);
      CHECK(actual.tensor == layout.locate(packed).offset);
      CHECK(actual.arena == slot.offset + i * wire);
      CHECK(actual.arena + wire <= projection.workspace().arena);
    }
  }
  CHECK(std::all_of(visited.begin(), visited.end(), [](bool item) { return item; }));
  FAILS(Code::invalid_shape, projection.locate(side, visited.size()));
}

void inspect(const TensorRequest& request, Rank ranks, Algorithm algorithm) {
  const auto tensor = TensorPlan::compile(network(ranks), request, {algorithm, 50});
  const auto program = Program::prepare(tensor);
  for (Rank rank = 0; rank < ranks; ++rank) {
    auto projection = RankPlan::compile(program, rank, {11});
    const auto& local = tensor.plan().local(rank);
    const auto& storage = projection.workspace();
    CHECK(projection.rank() == rank && projection.options().lanes == 11);
    CHECK(projection.program().agreement_bytes() == program.agreement_bytes());
    CHECK(storage.input == tensor.input(rank).bytes());
    CHECK(storage.output == tensor.output(rank).bytes());
    CHECK(storage.arena + storage.output == local.stats.workspace_bytes);
    CHECK(storage.mappings + storage.reports + storage.incoming + storage.arena <= storage.scratch);
    CHECK(storage.scratch + storage.output == storage.total);
    CHECK(storage.reports <= 11 * sizeof(abi::Report));
    const auto& work = projection.work();
    CHECK(work.upload_bytes == storage.mappings + local.stats.received_bytes);
    CHECK(work.download_bytes >= local.stats.sent_bytes);
    CHECK(work.send_packets == local.stats.sends);
    CHECK(work.receive_packets == local.stats.receives);
    CHECK(work.launches == bool(storage.input) + std::size_t(bool(storage.output))
                           + (reduces(request.operation) ? local.stats.receives : 0));
    addresses(tensor, projection, Side::input);
    addresses(tensor, projection, Side::output);
  }
}

void mapping() {
  for (Rank ranks : {1u, 2u, 3u, 5u}) {
    Shape lengths;
    Shape matrix;
    for (Rank rank = 0; rank < ranks; ++rank) {
      lengths.push_back((rank + 1) % 4);
      for (Rank peer = 0; peer < ranks; ++peer) {
        matrix.push_back((rank * 3 + peer + 1) % 5);
      }
    }
    const auto width = std::accumulate(lengths.begin(), lengths.end(), std::size_t(0));
    for (auto algorithm : algorithms) {
      auto request = TensorRequest::all_gather(Type::f32, {2, width, 7}, 1, lengths);
      for (auto operation : {Operation::all_gather, Operation::scatter, Operation::gather,
                             Operation::reduce_scatter}) {
        request.operation = operation;
        request.root = operation == Operation::scatter || operation == Operation::gather
                     ? ranks - 1 : 0;
        inspect(request, ranks, algorithm);
      }
      for (auto type : types) {
        inspect(TensorRequest::all_to_all_v(type, {4, 0, 3}, 1, matrix), ranks, algorithm);
        inspect(TensorRequest::all_reduce(type, {3, 4}), ranks, algorithm);
      }
      auto whole = TensorRequest{Operation::broadcast, Type::i8, {31, 4}};
      whole.root = ranks - 1;
      inspect(whole, ranks, algorithm);
      whole.operation = Operation::reduce;
      inspect(whole, ranks, algorithm);
      if (ranks > 1) {
        whole.operation = Operation::send_receive;
        inspect(whole, ranks, algorithm);
      }
      inspect(TensorRequest::all_reduce(Type::f32, {7, 0, 5}), ranks, algorithm);
    }
  }
}

void limits() {
  auto plan = TensorPlan::compile(network(3), TensorRequest::all_reduce(Type::f16, {13, 3}));
  const auto program = Program::prepare(plan);
  const auto projected = RankPlan::compile(program, 2);
  static_assert(std::is_same_v<decltype(projected.program()), const Program&>);
  static_assert(std::is_same_v<decltype(std::move(projected).program()), Program>);
  static_assert(std::is_same_v<decltype(std::move(projected).workspace()), resident::Workspace>);
  static_assert(std::is_same_v<decltype(std::move(projected).work()), resident::Work>);
  const auto& saved = RankPlan::compile(Program::prepare(plan), 2).program();
  const auto& usage = RankPlan::compile(saved, 2).workspace();
  const auto& work = RankPlan::compile(saved, 2).work();
  CHECK(saved.agreement_bytes() == program.agreement_bytes());
  CHECK(usage.total == projected.workspace().total);
  CHECK(work.launches == projected.work().launches);
  auto budget = projected.workspace().total;
  CHECK(RankPlan::compile(program, 2, {256, budget}).workspace().total == budget);
  FAILS(Code::resource_limit, RankPlan::compile(program, 2, {256, budget - 1}));
  FAILS(Code::invalid_rank, RankPlan::compile(program, 3));
  FAILS(Code::invalid_argument, RankPlan::compile(program, 1, {0}));
  FAILS(Code::invalid_argument, RankPlan::compile(program, 1, {65537}));
  FAILS(Code::invalid_argument, RankPlan::compile(program, 1, {1, 0}));
  FAILS(Code::invalid_argument, projected.locate(static_cast<Side>(5), 0));
  auto moved = RankPlan::compile(program, 1);
  auto active = std::move(moved);
  CHECK(active.rank() == 1);
  FAILS(Code::invalid_argument, moved.rank());
}

void products() {
  std::mt19937 random(894135);
  for (unsigned i = 0; i < 60000; ++i) {
    const auto a = static_cast<std::uint32_t>(random());
    const auto b = static_cast<std::uint32_t>(random());
    float x;
    float y;
    std::memcpy(&x, &a, 4);
    std::memcpy(&y, &b, 4);
    if (!std::isfinite(x) || !std::isfinite(y)) {
      continue;
    }
    auto left = wire::Accumulator::lift(x, Reduction::product);
    auto right = wire::Accumulator::lift(y, Reduction::product);
    CHECK(left.valid(Reduction::product) && right.valid(Reduction::product));
    int exponent = 0;
    const auto fraction = std::frexp(double(x), &exponent);
    CHECK(wire::bits(left.high) == wire::bits(fraction));
    CHECK(left.low == exponent);
    left.merge(Reduction::product, right);
    CHECK(left.valid(Reduction::product));
    const double product = double(x) * y;
    const auto expected = std::frexp(product, &exponent);
    CHECK(wire::bits(left.high) == wire::bits(expected));
    CHECK(left.low == exponent);
    auto answer = product;
    if (exponent < -149) {
      answer = std::copysign(0.0, product);
    } else if (exponent > 128) {
      answer = std::copysign(std::numeric_limits<double>::infinity(), product);
    }
    CHECK(wire::bits(left.value(Reduction::product, 2)) == wire::bits(answer));
  }
  for (float value : {-0.f, 0.f, 0x1p-149f, -0x1p-149f, 0x1.fffffep127f}) {
    const auto item = wire::Accumulator::lift(value, Reduction::product);
    CHECK(wire::bits(item.value(Reduction::product, 1)) == wire::bits(double(value)));
  }
}

void reports() {
  const abi::Mapping map{0, 0, 0, 0, 16, 20};
  Bytes input(40, 1);
  Bytes output(128, 255);
  abi::Dispatch job{};
  job.source = reinterpret_cast<std::uintptr_t>(input.data());
  job.destination = reinterpret_cast<std::uintptr_t>(output.data());
  job.source_bytes = input.size();
  job.destination_bytes = output.size();
  job.mapping = reinterpret_cast<std::uintptr_t>(&map);
  job.elements = 8;
  job.entries = 1;
  job.lanes = 3;
  job.stamp = 5;
  job.schema = abi::version;
  job.ranks = 2;
  job.type = Type::f32;
  job.arithmetic = 1;
  job.phase = abi::Phase::pack;
  auto run = [&] {
    Bytes bytes(job.lanes * sizeof(abi::Report));
    for (unsigned lane = 0; lane < job.lanes; ++lane) {
      const auto result = abi::compute(job, lane, 8);
      std::memcpy(bytes.data() + lane * sizeof(result), &result, sizeof(result));
    }
    return bytes;
  };
  auto valid = run();
  CHECK(resident::detail::inspect(job, valid) == 0);
  CHECK(abi::compute(job, 0, 2).issue == abi::Issue::bad_geometry);
  --job.stamp;
  FAILS(Code::corrupt_message, resident::detail::inspect(job, valid));
  ++job.stamp;
  auto short_row = valid;
  short_row.pop_back();
  FAILS(Code::corrupt_message, resident::detail::inspect(job, short_row));
  auto partial = valid;
  std::memset(partial.data(), 0, 8);
  FAILS(Code::corrupt_message, resident::detail::inspect(job, partial));
  auto extra = valid;
  std::memset(extra.data() + 8, 255, 8);
  FAILS(Code::corrupt_message, resident::detail::inspect(job, extra));
  job.type = static_cast<Type>(240);
  FAILS(Code::internal_error, resident::detail::inspect(job, run()));
  job.type = Type::f32;
  job.destination_bytes = 127;
  FAILS(Code::internal_error, resident::detail::inspect(job, run()));
  job.destination_bytes = 128;
  std::memset(input.data() + 24, 255, 8);
  FAILS(Code::non_finite, resident::detail::inspect(job, run()));
  job.entries = 0;
  job.mapping = 0;
  job.source_bytes = 128;
  Bytes packet(128, 0);
  job.source = reinterpret_cast<std::uintptr_t>(packet.data());
  job.phase = abi::Phase::combine;
  std::memset(packet.data() + 16, 255, 8);
  FAILS(Code::corrupt_message, resident::detail::inspect(job, run()));
  job.phase = abi::Phase::accept;
  FAILS(Code::corrupt_message, resident::detail::inspect(job, run()));
  job.phase = abi::Phase::publish;
  job.mapping = reinterpret_cast<std::uintptr_t>(&map);
  job.entries = 1;
  for (std::size_t i = 0; i < 8; ++i) {
    wire::Accumulator{1000.0, 0}.store_at(packet.data() + i * 16);
  }
  job.type = Type::i8;
  job.overflow = Overflow::reject;
  FAILS(Code::overflow, resident::detail::inspect(job, run()));
  job.overflow = Overflow::saturate;
  CHECK(resident::detail::inspect(job, run()) == 8);
  CHECK(std::all_of(output.begin(), output.begin() + 8, [](auto value) { return value == 127; }));
  abi::Address address{};
  for (auto invalid : {abi::Mapping{7, 0, 0, 0, 7, 7}, abi::Mapping{0, 0, 0, 0, 0, 1},
                       abi::Mapping{0, 100, 0, 0, 8, 8}, abi::Mapping{0, 0, 0, 8, 8, 8},
                       abi::Mapping{0, 0, 0, 7, 8, 8}, abi::Mapping{0, 0, 9, 0, 8, 8}}) {
    CHECK(!abi::locate(&invalid, 1, 0, 2, 16, 8, 16, address));
  }
}

class Fault final : public transport::PacketDriver {
public:
  enum class At { begin, count, null, receive, finish, saturations };

  explicit Fault(At at)
      : at_(at) {}

  void begin(const TensorPlan& plan, Rank rank) override {
    if (at_ == At::begin) {
      throw Error(Code::invalid_argument, "invalid source binding");
    }
    Bytes input(plan.input(rank).bytes());
    endpoint_.emplace(Participant::begin(plan, rank, {input.data(), input.size()}));
  }

  Input send(std::size_t event) override {
    auto payload = endpoint_->send(event);
    if (at_ == At::count) {
      --payload.bytes;
    } else if (at_ == At::null) {
      payload.data = nullptr;
    }
    return payload;
  }

  void receive(std::size_t event, Input packet) override {
    if (at_ == At::receive) {
      throw Error(Code::corrupt_message, "reject packet");
    }
    endpoint_->receive(event, packet);
  }

  std::size_t finish() override {
    if (at_ == At::finish) {
      throw Error(Code::overflow, "cannot stage result");
    }
    const auto result = endpoint_->finish();
    return at_ == At::saturations ? SIZE_MAX : result.saturated;
  }

private:
  At at_;
  std::optional<Participant> endpoint_;
};

void driver_errors() {
  using At = Fault::At;
  const std::pair<At, Code> errors[] = {
    {At::begin, Code::invalid_argument}, {At::count, Code::invalid_shape},
    {At::null, Code::invalid_argument}, {At::receive, Code::corrupt_message},
    {At::finish, Code::overflow}, {At::saturations, Code::corrupt_message}
  };
  const auto tensor = TensorPlan::compile(network(2), TensorRequest::all_reduce(Type::f16, {4}),
                                          {Algorithm::ring, 32});
  const auto program = Program::prepare(tensor);
  std::uint64_t epoch = 5;
  for (const auto& pair : errors) {
    auto world = transport::Communicator::local(2, ++epoch);
    Fault driver(pair.first);
    auto peer = std::async(std::launch::async, [&] {
      Bytes values(8, 0);
      FAILS(Code::transport_error, world[1].execute(program, {values.data(), 8}, {48, 5s}));
    });
    FAILS(pair.second, world[0].drive(program, driver, {48, 5s}));
    peer.get();
    CHECK(world[0].progress().aborted && world[1].progress().aborted);
  }
}

} // namespace

int main() {
  mapping();
  limits();
  products();
  reports();
  driver_errors();
  return suite::done("resident projection, numerical and status controls");
}
