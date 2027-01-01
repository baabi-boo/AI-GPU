// SPDX-License-Identifier: Apache-2.0
#include "scenario.h"

namespace wires {

namespace {

void fields() {
  check::Random rng(0xb41);
  Fields<133> bits;
  for (size_t first = 0; first < bits.bits; ++first) {
    for (unsigned width = 1; width <= 64 && first + width <= bits.bits; ++width) {
      auto value = number(rng) >> (64 - width);
      auto old = bits;
      bits.put(first, width, value);
      REQUIRE(bits.get(first, width) == value);
      auto leading = std::min<size_t>(64, first);
      auto trailing = std::min<size_t>(64, bits.bits - (first + width));
      if (leading) {
        auto start = first - leading;
        REQUIRE(bits.get(start, leading) == old.get(start, leading));
      }
      if (trailing) {
        REQUIRE(bits.get(first + width, trailing) == old.get(first + width, trailing));
      }
    }
  }
  check::rejects<std::out_of_range>([&] { bits.get(0, 0); });
  check::rejects<std::out_of_range>([&] { bits.put(0, 65, 0); });
  check::rejects<std::out_of_range>([&] { bits.put(0, 63, UINT64_MAX); });
  check::rejects<std::out_of_range>([&] { bits.get(70, 64); });
  check::rejects<std::out_of_range>([&] { bits.extract<8>(SIZE_MAX); });
  check::rejects<std::out_of_range>([&] { bits.insert(0, Block{}); });
  auto bad = bits.words();
  bad.back() |= 32;
  check::rejects([&] { Fields<133> invalid(bad); });
  REQUIRE(!unpack(Frame{}));
  REQUIRE(!unpack(RequestBits{}));
  REQUIRE(!unpack(SnoopBits{}));
  REQUIRE(!unpack(ResponseBits{}));
  for (size_t i = 0; i < 1000; ++i) {
    auto wire = pack(flit(rng));
    auto req = pack(request(rng));
    auto probe = pack(snoop(rng));
    auto reply = pack(response(rng));
    REQUIRE(pack(unpack(wire)).words() == wire.words());
    REQUIRE(pack(unpack(req)).words() == req.words());
    REQUIRE(pack(unpack(probe)).words() == probe.words());
    REQUIRE(pack(unpack(reply)).words() == reply.words());
  }
}

void integrity() {
  check::Random rng(1874);
  auto raw = flit(rng);
  raw.header.multicast = false;
  raw.header.receivers = 0;
  raw.header.poison = false;
  auto wire = encode(raw);
  for (size_t bit = 0; bit < 512; ++bit) {
    auto corrupt = wire.flit;
    corrupt.payload[bit / 8] ^= 1 << (bit % 8);
    auto repaired = decode(corrupt);
    REQUIRE(repaired.corrected && !repaired.uncorrectable);
    REQUIRE(repaired.location == bit);
    REQUIRE(repaired.flit.payload == raw.payload);
    REQUIRE(repaired.flit.header.body() == raw.header.body());
    for (size_t other = bit + 1; other < 512; ++other) {
      auto damaged = corrupt;
      damaged.payload[other / 8] ^= 1 << (other % 8);
      auto reply = decode(damaged);
      REQUIRE(reply.uncorrectable && reply.flit.header.poison);
      REQUIRE(!reply.corrected);
    }
  }
  for (unsigned i = 0; i < 61; ++i) {
    auto corrupt = wire.flit;
    auto body = corrupt.header.body() ^ (uint64_t{1} << i);
    corrupt.header = Header::unpack(body, corrupt.header.parity);
    auto watched = monitor(corrupt);
    REQUIRE(watched.error && !watched.multiple);
    auto fixed = decode(*watched.forwarded);
    REQUIRE(fixed.corrected && !fixed.uncorrectable);
    REQUIRE(fixed.location == 512 + i);
    REQUIRE(fixed.flit.header.body() == raw.header.body());
  }
  auto multiple = wire.flit;
  for (unsigned i = 0; i < 8; ++i) {
    multiple.payload[8 * i + i] ^= 1;
  }
  REQUIRE(decode(multiple, wire.sideband).flit.payload == raw.payload);
  raw.header.multicast = true;
  raw.header.receivers = 6;
  auto probe = encode(raw, 1);
  REQUIRE(decode(probe.flit).uncorrectable);
  REQUIRE(decode(probe.flit, probe.sideband).flit.payload == raw.payload);
  raw.payload.fill(0);
  auto short_packet = encode(raw, 1);
  REQUIRE(decode(short_packet.flit).corrected);
  raw.header.multicast = false;
  raw.header.receivers = 0;
  auto bad_header = encode(raw, 0x73);
  REQUIRE(monitor(bad_header.flit).multiple);
  REQUIRE(monitor(bad_header.flit).forwarded->header.poison);
}

void framing() {
  Geometry geometry(4, 4);
  Formatter formatter(geometry, 15);
  check::rejects([] { Geometry bad(5, 1); });
  check::rejects([] { Geometry bad(1, 0); });
  check::rejects([] { Geometry bad(1, 1, 17); });
  check::rejects<std::out_of_range>([&] { geometry.point(16); });
  check::rejects<std::out_of_range>([&] { geometry.index({3, 4}); });
  REQUIRE(geometry.index(geometry.point(15)) == 15);
  Request req;
  req.op = Operation::get_modified;
  check::rejects([&] { formatter.last(req, {}); });
  req.address = uint64_t{1} << 48;
  check::rejects<std::out_of_range>([&] { formatter.first(req, {}); });
  req.address = 512;
  REQUIRE(home(req.address, false) == 2);
  REQUIRE(home(req.address, true) == 1);
  req.source = 32;
  check::rejects<std::out_of_range>([&] { formatter.first(req, {}); });
  req.source = 17;
  req.op = Operation::put_modified;
  req.data[48] = 0xda;
  auto head = formatter.first(req, {});
  auto tail = formatter.last(req, {});
  REQUIRE(geometry.index(head.header.source) == 1);
  REQUIRE(geometry.index(head.header.destination) == 2);
  REQUIRE(tail.header.sequence == 1);
  Assembly assembly;
  Links links{};
  links[0] = tail;
  assembly.advance(links, {});
  REQUIRE(assembly.fault() && !assembly.partial());
  assembly.reset();
  links[0] = head;
  REQUIRE(assembly.advance(links, {}).accepted[0]);
  REQUIRE(!assembly.fault() && assembly.partial());
  links[0] = tail;
  links[0]->header.poison = true;
  auto stalled = assembly.advance(links, {});
  REQUIRE(stalled.messages.request && !stalled.accepted[0]);
  REQUIRE(stalled.messages.request->data == req.data);
  auto consumed = assembly.advance(links, {true, false, false});
  REQUIRE(consumed.accepted[0] && consumed.messages.request->poison);
  REQUIRE(!assembly.partial());

  Transmitter tx(geometry, 3);
  Injection input;
  input.credits = 32;
  check::rejects<std::out_of_range>([&] { tx.advance(input); });
  input.credits = 1;
  tx.advance(input);
  REQUIRE(tx.stats().excess_credits == 1);
  input.policy.weight[3] = 16;
  check::rejects<std::out_of_range>([&] { tx.advance(input); });
  tx.reset();
  REQUIRE(tx.credits(0) == geometry.depth());
  REQUIRE(!tx.stats().excess_credits);
}

void latency(uint32_t delay) {
  Session session;
  Duplex pair("wire", Geometry{}, {}, delay);
  auto& platform = vortex::SimPlatform::instance();
  platform.reset();
  Workload request;
  Request tx;
  tx.op = Operation::get_shared;
  request.transmit[0].requests.push_back({0, tx});
  uint64_t observed = 0;
  auto result = run(pair, request, [&](uint64_t cycle, const auto& sample) {
    REQUIRE(cycle == observed++);
    auto& source = sample[0];
    auto& target = sample[1];
    REQUIRE(source.input.host.request.has_value() == (cycle == 1));
    REQUIRE(source.transmitted.outgoing.has_value() == (cycle == 3));
    REQUIRE(target.arrivals.incoming.has_value() == (cycle == 3 + delay));
    REQUIRE(target.received.host.request.has_value() == (cycle == 4 + delay));
    REQUIRE(bool(source.input.credits) == (cycle == 4 + 2 * delay));
  });
  REQUIRE(result.ports[1].delivered.requests.at(0).cycle == 5 + delay);
  REQUIRE(result.elapsed == 5 + 2 * delay);
  REQUIRE(result.elapsed == observed);
  REQUIRE(platform.idle() && pair.balanced() && !pair.busy());
  REQUIRE(!run(pair, {}).elapsed);
  REQUIRE(run(pair, request).elapsed == result.elapsed);
  platform.reset();
  REQUIRE(!pair[0].link().flits);
  REQUIRE(!pair[0].tx().stats().sent[0]);
}

void compare_records(const Schedule& sent, const Schedule& received) {
  REQUIRE(sent.requests.size() == received.requests.size());
  REQUIRE(sent.snoops.size() == received.snoops.size());
  REQUIRE(sent.responses.size() == received.responses.size());
  for (size_t i = 0; i < sent.requests.size(); ++i) {
    auto want = sent.requests[i].packet;
    if (!carries_data(want.op)) {
      want.data.fill(0);
    }
    auto& actual = received.requests[i];
    REQUIRE(pack(want).words() == pack(actual.packet).words());
    REQUIRE(actual.cycle >= sent.requests[i].cycle + 6);
  }
  for (size_t i = 0; i < sent.snoops.size(); ++i) {
    auto& actual = received.snoops[i];
    REQUIRE(pack(sent.snoops[i].packet).words() == pack(actual.packet).words());
    REQUIRE(actual.cycle >= sent.snoops[i].cycle + 6);
  }
  // The two reply classes can reorder, with FIFO order within each.
  std::array<size_t, 2> next{};
  for (const auto& actual : received.responses) {
    bool data = carries_data(actual.packet.op);
    auto& cursor = next[data];
    while (cursor < sent.responses.size() && carries_data(sent.responses[cursor].packet.op) != data) {
      ++cursor;
    }
    REQUIRE(cursor < sent.responses.size());
    REQUIRE(actual.cycle >= sent.responses[cursor].cycle + 6);
    auto want = sent.responses[cursor++].packet;
    if (!data) {
      want.data.fill(0);
    }
    want.poison |= want.uncorrectable;
    want.uncorrectable = want.poison;
    REQUIRE(pack(want).words() == pack(actual.packet).words());
  }
}

void saturated(uint32_t depth, uint32_t delay, uint32_t capacity) {
  Session session;
  std::array<Setup, 2> nodes{};
  for (size_t i = 0; i < nodes.size(); ++i) {
    nodes[i].node = i;
    nodes[i].capacity = capacity;
    nodes[i].serialize_replies = true;
  }
  nodes[1].policy.strict = true;
  nodes[1].placement = {true, true};
  Duplex pair("pair", Geometry(2, 1, depth), nodes, delay);
  auto& platform = vortex::SimPlatform::instance();
  platform.reset();
  auto traffic = workload(425, 97 + delay * depth);
  auto report = run(pair, traffic);
  REQUIRE(report.elapsed > 1610);
  REQUIRE(platform.idle() && pair.balanced() && !pair.busy());
  for (size_t i = 0; i < 2; ++i) {
    const auto& item = report.ports[i];
    const auto& peer = report.ports[!i];
    compare_records(traffic.transmit[i], peer.delivered);
    REQUIRE(item.ingress == peer.egress);
    REQUIRE(item.egress == pair[i].link().flits);
    REQUIRE(!item.header_errors);
    REQUIRE(!item.corrected && !item.uncorrectable);
    REQUIRE(item.credit_stalls);
    REQUIRE(!pair[i].rx().malformed());
    REQUIRE(!pair[i].tx().stats().overlapping_responses);
    for (auto stream : {item.requests, item.snoops, item.responses}) {
      REQUIRE(stream.admitted == 425);
      REQUIRE(stream.offered == stream.admitted + stream.stalls);
      REQUIRE(stream.stalls && stream.withheld);
    }
    for (size_t c = 0; c < virtual_networks; ++c) {
      REQUIRE(pair[i].tx().stats().sent[c] == pair[!i].rx().stats().returned[c]);
      REQUIRE(!pair[i].rx().stats().dropped[c]);
    }
  }
}

void bind() {
  Session session;
  Duplex pair("bound", Geometry{}, {});
  auto& first = pair[0].egress;
  check::rejects([&] { first.bind(first); });
  check::rejects([&] { pair[0].outbound.connect(pair[0].outbound); });
  check::rejects<std::logic_error>([&] { pair[0].outbound.connect(pair[1].inbound); });
  first.bind(pair[0].ingress);
  check::rejects<std::logic_error>([&] { first.bind(pair[1].ingress); });
  auto& platform = vortex::SimPlatform::instance();
  platform.reset();
  check::rejects<std::logic_error>([&] { run(pair, {}); });
  Messages message;
  message.request.emplace().op = Operation::put_owned;
  message.request->data[0] = 0xb6;
  message.response.emplace().op = Reply::ack;
  message.snoop.emplace().op = Probe::unique;
  auto accepted = pair[1].ingress.send(message);
  REQUIRE(accepted.request && accepted.snoop && accepted.response);
  for (unsigned i = 0; i < 35; ++i) {
    platform.tick();
  }
  auto echoed = pair[1].egress.receive({true, true, true});
  REQUIRE(pack(echoed.request).words() == pack(message.request).words());
  REQUIRE(pack(echoed.snoop).words() == pack(message.snoop).words());
  REQUIRE(pack(echoed.response).words() == pack(message.response).words());
  REQUIRE(platform.idle() && pair.balanced() && !pair.busy());
}

void rejection() {
  Session session;
  auto geometry = Geometry{};
  check::rejects([&] { Duplex bad("wire", geometry, {}, 0); });
  check::rejects([&] { Duplex bad("wire", geometry, {}, 5); });
  check::rejects([&] { Duplex bad("wire", Geometry(2, 2, 5), {}); });
  std::array<Setup, 2> endpoints{};
  endpoints[1].capacity = 0;
  check::rejects([&] { Duplex bad("wire", geometry, endpoints); });
  Duplex pair("wire", geometry, {});
  auto& platform = vortex::SimPlatform::instance();
  platform.reset();
  auto traffic = workload(3, 0x6f);
  traffic.transmit[1].requests.back().cycle = 0;
  check::rejects([&] { run(pair, traffic); });
  traffic.transmit[1].requests.clear();
  traffic.backpressure[0].back().first = 0;
  check::rejects([&] { run(pair, traffic); });
  traffic.backpressure[0].clear();
  traffic.deadline = 0;
  check::rejects([&] { run(pair, traffic); });
  REQUIRE(platform.idle() && !platform.cycles());
  Workload late;
  late.deadline = 2;
  late.transmit[0].requests.emplace_back();
  check::rejects<std::runtime_error>([&] { run(pair, late); });
  REQUIRE(!platform.idle() || pair.busy());
  check::rejects<std::logic_error>([&] { run(pair, {}); });
}

void streaming() {
  Session session;
  Duplex pair("raw", Geometry{}, {});
  vortex::SimPlatform::instance().reset();
  Workload workload;
  Response data;
  data.op = Reply::shared;
  Response ack;
  ack.op = Reply::ack;
  workload.transmit[0].responses = {{0, data}, {1, ack}};
  check::rejects<std::logic_error>([&] { run(pair, workload); });
  REQUIRE(pair[0].tx().stats().overlapping_responses == 1);
}

void verify() {
  fields();
  integrity();
  framing();
  bind();
  rejection();
  streaming();
  for (unsigned delay = 1; delay <= 4; ++delay) {
    latency(delay);
    for (unsigned depth : {2, 3, 4, 8}) {
      saturated(depth, delay, 1 + depth % 3);
    }
  }
}

} // namespace

} // namespace wires

int main() {
  return check::run("NIU native", wires::verify);
}
