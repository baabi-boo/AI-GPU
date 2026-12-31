// SPDX-License-Identifier: Apache-2.0
#include "scenario.h"
#include "VTx.h"
#include "VRx.h"
#include "VPipe.h"

namespace wires {

namespace {

void transmit(VTx& dut, const Injection& input, const Transmission& expected) {
  dut.die_id = input.placement.die;
  dut.dual_die_en = input.placement.dual_die;
  drive(dut.niu_req_in, pack(input.host.request));
  drive(dut.niu_snp_in, pack(input.host.snoop));
  drive(dut.niu_rsp_in, pack(input.host.response));
  dut.local_out_credit_ret = input.credits;
  dut.ecc_inj_en = 1;
  dut.ecc_inj_mask = input.fault;
  dut.qos_cfg = input.policy.pack();
  dut.eval();
  REQUIRE(dut.niu_req_ready == expected.ready.request);
  REQUIRE(dut.niu_snp_ready == expected.ready.snoop);
  REQUIRE(dut.niu_rsp_ready == expected.ready.response);
  REQUIRE(dut.flits_injected_out == expected.injected);
  REQUIRE(dut.credit_stalls_out == expected.stalls);
  REQUIRE(dut.vc_credit_empty_out == expected.exhausted);
  compare(dut.local_out_flit, pack(expected.outgoing));
  check::edge(dut);
}

void receive(VRx& dut, const Ejection& input, const Reception& expected) {
  drive(dut.local_in_flit, pack(input.incoming));
  dut.niu_req_out_ready = input.ready.request;
  dut.niu_snp_out_ready = input.ready.snoop;
  dut.niu_rsp_out_ready = input.ready.response;
  dut.eval();
  REQUIRE(dut.local_in_credit_ret == expected.credits);
  REQUIRE(dut.ecc_ce_pulse == expected.corrected);
  REQUIRE(dut.ecc_ue_pulse == expected.uncorrectable);
  REQUIRE(dut.ecc_ue_alert == expected.alert);
  REQUIRE(dut.ecc_ce_count_out == expected.correctable_count);
  REQUIRE(dut.ecc_ue_count_out == expected.uncorrectable_count);
  REQUIRE(dut.flits_ejected_out == expected.ejected);
  REQUIRE(dut.fifo_overflow_err_out == expected.overflow);
  compare(dut.niu_req_out, pack(expected.host.request));
  compare(dut.niu_snp_out, pack(expected.host.snoop));
  compare(dut.niu_rsp_out, pack(expected.host.response));
  check::edge(dut);
}

void repeat_ack(bool serialized) {
  VTx dut;
  Transmitter tx(Geometry(3, 2), 4);
  check::reset(dut);
  Injection input;
  input.host.response.emplace().op = Reply::shared;
  std::vector<uint64_t> edges;
  size_t accepted = 0;
  for (check::cycle = 0; check::cycle < 12; ++check::cycle) {
    if (check::cycle == (serialized ? 2 : 1)) {
      input.host.response.emplace().op = Reply::ack;
      input.host.response->id = 2;
    }
    auto sent = tx.advance(input);
    transmit(dut, input, sent);
    accepted += input.host.response && input.host.response->id == 2 && sent.ready.response;
    consume(input.host, sent.ready);
    if (sent.outgoing && sent.outgoing->header.id == 2) {
      REQUIRE(sent.outgoing->header.network == Network::response);
      edges.push_back(check::cycle);
    }
  }
  REQUIRE(accepted == 1);
  REQUIRE(edges.size() == (serialized ? 1 : 2));
  REQUIRE(edges.front() == 4 && edges.back() == (serialized ? 4 : 5));
  REQUIRE(tx.stats().overlapping_responses == !serialized);
  std::cout << (serialized ? "Serialized" : "Streaming") << " ACK accepted " << accepted
            << " time, emitted on";
  for (auto cycle : edges) {
    std::cout << " " << cycle;
  }
  std::cout << "\n";
}

void escape_gap() {
  VRx dut;
  check::reset(dut);
  Geometry geometry(3, 2);
  Receiver rx(geometry);
  Formatter formatter(geometry, 4);
  Request escaped;
  escaped.id = 7;
  escaped.op = Operation::put_modified;
  escaped.data.fill(0xff);
  Request native;
  native.id = 8;
  native.op = Operation::get_shared;
  native.address = 0x80;
  auto head = formatter.first(escaped, {});
  auto tail = formatter.last(escaped, {});
  for (auto flit : {&head, &tail}) {
    flit->header.network = Network::escape;
    flit->header.route = Route::escape;
  }
  auto single = formatter.first(native, {});
  std::array<Link, 5> inputs = {encode(head).flit, encode(single).flit, encode(tail).flit,
                                std::nullopt, std::nullopt};
  std::array<uint8_t, 5> credits = {0, 16, 1, 16, 0};
  for (check::cycle = 0; check::cycle < inputs.size(); ++check::cycle) {
    Ejection input{inputs[check::cycle], {true, true, true}};
    auto expected = rx.advance(input);
    receive(dut, input, expected);
    REQUIRE(expected.credits == credits[check::cycle]);
    REQUIRE(expected.host.request.has_value() == (check::cycle == 2));
    if (expected.host.request) {
      const auto& combined = *expected.host.request;
      REQUIRE(combined.id == escaped.id && combined.op == escaped.op);
      REQUIRE(combined.data == single.payload && combined.data != escaped.data);
    }
  }
  REQUIRE(rx.malformed());
  std::cout << "Escape gap combined request 7 with the payload of request 8\n";
}

void raw() {
  Geometry geometry(3, 2);
  check::Random rng(0x43ca);
  VTx tx_dut;
  VRx rx_dut;
  Transmitter tx(geometry, 4);
  Receiver rx(geometry);
  check::reset(tx_dut);
  check::reset(rx_dut);
  Injection input;
  uint64_t escaped = 0;
  uint64_t dropped = 0;
  uint64_t exhausted = 0;
  uint64_t boosted = 0;
  uint64_t alerts = 0;
  for (check::cycle = 0; check::cycle < 16000; ++check::cycle) {
    if (check::cycle && check::cycle % 400 == 0) {
      check::reset(tx_dut);
      check::reset(rx_dut);
      tx.reset();
      rx.reset();
      input.host = {};
    }
    offer(input.host, rng);
    input.credits = (check::cycle % 400 < 80 ? 0 : rng.next() & 31);
    input.fault = rng.next();
    input.placement = {coin(rng), coin(rng)};
    for (auto& weight : input.policy.weight) {
      weight = rng.next() & 15;
    }
    input.policy.boost = rng.next() & 7;
    input.policy.strict = coin(rng);
    auto sent = tx.advance(input);
    transmit(tx_dut, input, sent);
    consume(input.host, sent.ready);
    exhausted += sent.exhausted != 0;

    Ejection arrival;
    if (rng.next() % 5) {
      auto raw = flit(rng);
      raw.header.network = static_cast<Network>(rng.next() % 6);
      raw.header.operation = rng.next() % 12;
      if (coin(rng)) {
        raw.header.form = Form::single;
      }
      arrival.incoming = encode(raw, rng.next()).flit;
    }
    if (check::cycle % 400 >= 70) {
      arrival.ready = ready(rng);
    }
    auto received = rx.advance(arrival);
    receive(rx_dut, arrival, received);
    alerts += received.alert;
    if (check::cycle % 400 == 399) {
      escaped += rx.stats().returned[4];
      for (auto count : rx.stats().dropped) {
        dropped += count;
      }
      boosted += tx.stats().boosted;
    }
  }
  REQUIRE(escaped > 100);
  REQUIRE(dropped > 500);
  REQUIRE(exhausted > 1000);
  REQUIRE(boosted > 100);
  REQUIRE(alerts > 1000);
  std::cout << "Raw NIUs matched " << check::cycle
            << " randomized edges with " << escaped << " escape pops, " << dropped << " drops\n";
}

class Forward {
public:
  Forward() {
    check::reset(tx_);
    check::reset(rx_);
    check::reset(pipe_);
  }

  void match(const Sample& source, const Sample& sink) {
    transmit(tx_, source.input, source.transmitted);
    receive(rx_, sink.arrivals, sink.received);
    drive(pipe_.flit_in, pack(source.transmitted.outgoing));
    pipe_.credit_ret_in = sink.received.credits;
    pipe_.eval();
    compare(pipe_.flit_out, pack(sink.arrivals.incoming));
    REQUIRE(pipe_.credit_ret_out == source.input.credits);
    REQUIRE(pipe_.hdr_ecc_err_out == source.link.sticky);
    REQUIRE(pipe_.link_err_cnt_out == source.link.errors);
    REQUIRE(pipe_.link_flit_cnt_out == source.link.flits);
    REQUIRE(pipe_.link_active_out == (source.transmitted.outgoing || sink.arrivals.incoming));
    check::edge(pipe_);
  }

private:
  VTx tx_;
  VRx rx_;
  VPipe pipe_;
};

uint64_t connected(uint8_t fault) {
  Session session;
  std::array<Setup, 2> nodes{};
  nodes[0].serialize_replies = true;
  nodes[1].serialize_replies = true;
  nodes[0].node = 4;
  nodes[0].injection = fault;
  nodes[1].node = 4;
  nodes[1].capacity = 1;
  nodes[1].placement = {true, true};
  nodes[1].policy.boost = 3;
  Duplex pair("niu", Geometry(3, 2), nodes);
  vortex::SimPlatform::instance().reset();
  Forward forward;
  Forward backward;
  auto report = run(pair, workload(380, 4794), [&](uint64_t cycle, const auto& samples) {
    check::cycle = cycle;
    forward.match(samples[0], samples[1]);
    backward.match(samples[1], samples[0]);
  });
  REQUIRE(report.ports[0].credit_stalls);
  REQUIRE(report.ports[0].egress == report.ports[1].ingress);
  REQUIRE(!pair[0].tx().stats().overlapping_responses);
  REQUIRE(!pair[1].tx().stats().overlapping_responses);
  if (fault == 3) {
    REQUIRE(report.ports[1].uncorrectable);
  } else if (fault == 0x53) {
    REQUIRE(report.ports[0].header_errors);
  }
  return report.elapsed;
}

void verify() {
  protection();
  bridge();
  repeat_ack(false);
  repeat_ack(true);
  escape_gap();
  raw();
  uint64_t total = 0;
  for (uint8_t fault : {0, 1, 3, 0x53, 0x73}) {
    total += connected(fault);
  }
  std::cout << "Bidirectional TX, registered cable and RX matched " << total << " edges\n";
}

} // namespace

} // namespace wires

int main(int argc, char** argv) {
  if (argc == 1) {
    return check::run("NIU RTL", wires::verify);
  }
  if (argc == 2 && std::string(argv[1]) == "--streaming") {
    return check::run("NIU RTL streaming", [] { wires::repeat_ack(false); });
  }
  if (argc == 2 && std::string(argv[1]) == "--serialized") {
    return check::run("NIU RTL serialized", [] { wires::repeat_ack(true); });
  }
  if (argc == 2 && std::string(argv[1]) == "--escape-gap") {
    return check::run("NIU RTL escape gap", wires::escape_gap);
  }
  std::cerr << "Usage: niu_rtl [--streaming | --serialized | --escape-gap]\n";
  return 2;
}
