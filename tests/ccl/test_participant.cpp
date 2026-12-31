// SPDX-License-Identifier: Apache-2.0
#include "check.hpp"

#include <future>
#include <thread>

namespace {

using namespace suite;

void lifecycle() {
  const auto topology = network(2);
  auto plan = Plan::compile(topology, Request::broadcast(Type::i8, 7, 1));
  Bytes input{9, 59, 3, 4, 0, 255, 211};
  const auto expected = input;
  FAILS(Code::invalid_rank, Participant::begin(plan, 2, {}));
  FAILS(Code::invalid_shape, Participant::begin(plan, 1, {}));
  FAILS(Code::invalid_argument, Participant::begin(plan, 1, {nullptr, input.size()}));
  auto first = Participant::begin(plan, 0, {});
  auto original = Participant::begin(plan, 1, {input.data(), input.size()});
  input.clear();
  auto second = std::move(original);
  FAILS(Code::invalid_argument, original.next());
  CHECK(!first.ready() && !second.ready());
  CHECK(first.rank() == 0 && second.rank() == 1);
  CHECK(first.remaining() == 1 && second.remaining() == 1);
  CHECK(first.next() == 0 && second.next() == 0);
  FAILS(Code::invalid_order, first.finish());
  FAILS(Code::invalid_order, first.send(0));
  FAILS(Code::invalid_order, second.receive(0, {}));
  FAILS(Code::invalid_order, second.send(1));
  const auto packet = second.send(0);
  CHECK(second.ready() && packet.bytes == expected.size());
  FAILS(Code::invalid_order, second.next());
  FAILS(Code::invalid_shape, first.receive(0, {packet.data, packet.bytes - 1}));
  FAILS(Code::invalid_argument, first.receive(0, {nullptr, packet.bytes}));
  CHECK(first.remaining() == 1);
  first.receive(0, packet);
  CHECK(first.ready() && first.remaining() == 0);
  CHECK(first.finish().bytes == expected);
  CHECK(second.finish().bytes == expected);
  CHECK(!first.ready() && !second.ready());
  FAILS(Code::invalid_order, first.finish());
  FAILS(Code::invalid_order, second.send(0));

  plan = Plan::compile(topology, Request::all_reduce(Type::i8, 0));
  original = Participant::begin(plan, 0, {});
  CHECK(original.ready() && original.remaining() == 0);
  CHECK(original.finish().bytes.empty());
  plan = Plan::compile(topology, Request::all_gather(Type::i8, 7));
  auto producer = Participant::begin(plan, plan.transfers()[0].source,
                                     {expected.data(), expected.size()});
  auto outgoing = producer.send(0);
  FAILS(Code::invalid_argument, producer.receive(1, outgoing));
  CHECK(producer.remaining() == 1);
}

void malformed() {
  const auto topology = network(2);
  for (Reduction op : reductions) {
    auto plan = Plan::compile(topology, Request::all_reduce(Type::f32, 1, op));
    auto input = encode(Type::f32, {2});
    const auto& event = plan.transfers().front();
    auto sender = Participant::begin(plan, event.source, {input.data(), input.size()});
    auto receiver = Participant::begin(plan, event.destination, {input.data(), input.size()});
    auto packet = sender.send(0);
    CHECK(packet.bytes == 16);
    Bytes bytes(packet.bytes);
    std::memcpy(bytes.data(), packet.data, packet.bytes);
    if (op == Reduction::product) {
      // A valid frexp significand with a non-integral exponent of 0.5.
      std::fill(bytes.begin() + 8, bytes.end(), 0);
      bytes[14] = 224;
      bytes[15] = 63;
    } else {
      std::fill(bytes.begin(), bytes.begin() + 8, 255);
    }
    FAILS(Code::corrupt_message, receiver.receive(0, {bytes.data(), bytes.size()}));
    CHECK(!receiver.ready());
    FAILS(Code::aborted, receiver.receive(0, packet));
    FAILS(Code::aborted, receiver.next());
    FAILS(Code::aborted, receiver.finish());
  }
}

void publish() {
  const auto topology = network(2);
  auto plan = Plan::compile(topology, Request::reduce_scatter(Type::i8, 2, Reduction::sum,
                                                              Overflow::reject));
  Bytes values{1, 2, 3, 4, 5, 6, 7, 126, 8, 9};
  const auto original = values;
  std::vector<Binding> bindings{
    {{values.data(), 4}, {values.data() + 5, 2}},
    {{values.data() + 4, 4}, {values.data() + 3, 2}}
  };
  // The first rank succeeds. Only the second result overflows.
  FAILS(Code::overflow, execute(plan, bindings));
  CHECK(values == original);
  plan = Plan::compile(topology, Request::reduce_scatter(Type::i8, 2));
  auto invalid = bindings;
  invalid[1].output.data = values.data() + 6;
  FAILS(Code::invalid_argument, execute(plan, invalid));
  invalid[1].output.data = nullptr;
  FAILS(Code::invalid_argument, execute(plan, invalid));
  invalid[1].output.bytes = 0;
  FAILS(Code::invalid_shape, execute(plan, invalid));
  invalid.pop_back();
  FAILS(Code::invalid_shape, execute(plan, invalid));
  CHECK(values == original);
  const auto stats = execute(plan, bindings);
  CHECK(stats.saturated_elements == 1 && stats.combined_elements == 4);
  CHECK(values == Bytes{1, 2, 3, 10, 127, 6, 8, 126, 8, 9});

  plan = Plan::compile(topology, Request::all_reduce(Type::i8, 5));
  bindings = {{{values.data(), 5}, {values.data(), 5}},
              {{values.data() + 5, 5}, {values.data() + 5, 5}}};
  CHECK(execute(plan, bindings).saturated_elements == 4);
  CHECK(values == Bytes{7, 10, 127, 18, 127, 7, 10, 127, 18, 127});
}

void concurrent(const Plan& plan, const std::vector<Bytes>& inputs) {
  const auto outputs = execute(plan, inputs);
  std::vector<std::promise<Bytes>> inboxes(plan.transfers().size());
  std::vector<std::future<Bytes>> messages;
  for (auto& inbox : inboxes) {
    messages.push_back(inbox.get_future());
  }
  std::vector<std::thread> threads;
  for (Rank rank = 0; rank < inputs.size(); ++rank) {
    threads.emplace_back([&, rank] {
      const Bytes& input = inputs[rank];
      auto state = Participant::begin(plan, rank, {input.data(), input.size()});
      for (auto index : plan.local(rank).events) {
        CHECK(!state.ready() && state.next() == index);
        const auto& transfer = plan.transfers()[index];
        if (transfer.source == rank) {
          auto payload = state.send(index);
          const auto* data = static_cast<const std::uint8_t*>(payload.data);
          inboxes[index].set_value(Bytes(data, data + payload.bytes));
        } else {
          auto bytes = messages[index].get();
          state.receive(index, {bytes.data(), bytes.size()});
        }
      }
      CHECK(state.ready());
      const auto result = state.finish();
      CHECK(result.bytes == outputs[rank].bytes);
      CHECK(result.saturated == outputs[rank].saturated);
    });
  }
  for (auto& thread : threads) {
    thread.join();
  }
}

void threaded() {
  constexpr Rank ranks = 7;
  const auto topology = network(ranks);
  for (Algorithm algorithm : algorithms) {
    Options options;
    options.packet_bytes = 48;
    options.algorithm = algorithm;
    for (const auto& request : {Request::all_reduce(Type::f32, 122),
                                Request::all_gather(Type::i8, 137),
                                Request::all_to_all(Type::i8, 75)}) {
      auto plan = Plan::compile(topology, request, options);
      std::vector<Bytes> inputs;
      for (Rank rank = 0; rank < ranks; ++rank) {
        const auto count = plan.layout().at(rank).input_bytes / element_bytes(request.type);
        std::vector<float> data(count);
        for (std::size_t i = 0; i < data.size(); ++i) {
          data[i] = static_cast<int>((i * 51 + rank) % 256) - 128;
        }
        inputs.push_back(encode(request.type, data));
      }
      std::thread simultaneous([&] { concurrent(plan, inputs); });
      concurrent(plan, inputs);
      simultaneous.join();
    }
  }
}

} // namespace

int main() {
  lifecycle();
  malformed();
  publish();
  threaded();
  return suite::done("participant");
}
