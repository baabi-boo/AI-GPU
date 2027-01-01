// SPDX-License-Identifier: Apache-2.0
#include "wires.h"

#include <VCfg.h>
#include <VWindow.h>

namespace compare {

namespace {

Control cycle(VCfg& dut, Coordinator& model, const Management& input, const PortsArray<Peer>& peers) {
  ++check::cycle;
  management(dut, input);
  dut.port_cfg_ready = 0;
  dut.port_cfg_rsp_valid = 0;
  dut.port_cfg_rsp_tag = 0;
  dut.port_cfg_rsp_status = 0;
  for (unsigned i = 0; i < 2; ++i) {
    auto& port = peers[i];
    dut.port_cfg_ready |= unsigned(port.ready) << i;
    dut.port_cfg_rsp_valid |= unsigned(port.valid) << i;
    dut.port_cfg_rsp_tag |= uint32_t{port.response.tag} << (8 * i);
    dut.port_cfg_rsp_status |= static_cast<unsigned>(port.response.status) << (2 * i);
  }
  dut.eval();
  auto out = model.signals(input.accept, peers);
  control(dut, out);
  REQUIRE(bool(dut.protocol_fault) == out.fault);
  for (unsigned i = 0; i < 2; ++i) {
    auto request = out.proposals[i].value_or(Proposal{});
    auto& grant = request.grant;
    REQUIRE(bit(dut.port_cfg_valid, i) == out.proposals[i].has_value());
    REQUIRE(bit(dut.port_cfg_rsp_ready, i) == out.accept[i]);
    REQUIRE(bit(dut.port_cfg_enable, i) == grant.enable);
    REQUIRE(bit(dut.port_cfg_allow_read, i) == grant.read);
    REQUIRE(bit(dut.port_cfg_allow_write, i) == grant.write);
    REQUIRE(uint32_t(dut.port_cfg_window_base >> (32 * i)) == grant.begin);
    REQUIRE(uint32_t(dut.port_cfg_window_end >> (32 * i)) == grant.end);
    REQUIRE(uint8_t(dut.port_cfg_tag >> (8 * i)) == request.tag);
  }
  model.advance(input, peers);
  edge(dut);
  return out;
}

void configure() {
  VCfg dut;
  reset(dut);
  Coordinator model;
  Management command;
  PortsArray<Peer> peers{};
  Random random(821);
  std::array<uint32_t, 5> counts{};
  for (unsigned i = 0; i < 18000; ++i) {
    command.accept = random.next() % 4 == 0;
    if (!command.proposal && (random.next() & 1)) {
      command.proposal = SetWindow{bool(random.next() & 1), candidate(random)};
    }
    for (auto& peer : peers) {
      peer.ready = random.next() % 3 != 0;
    }
    auto out = cycle(dut, model, command, peers);
    if (out.ready) {
      command.proposal.reset();
    }
    if (out.response && command.accept) {
      ++counts.at(static_cast<size_t>(out.response->receipt.status));
    }
    for (unsigned p = 0; p < 2; ++p) {
      if (out.accept[p]) {
        peers[p].valid = false;
      }
      auto request = out.proposals[p];
      if (request && peers[p].ready) {
        peers[p].valid = true;
        peers[p].response = {request->grant.decision(), request->tag};
      }
      if (!peers[p].valid) {
        peers[p].response = {static_cast<Decision>(random.next() % 4),
                             static_cast<uint8_t>(random.next() % 4)};
      }
    }
  }
  REQUIRE(!model.fault());
  for (auto count : counts) {
    REQUIRE(count > 50);
  }

  // A premature selected response blocks even a later matching
  // result. A foreign port sets the sticky fault without blocking.
  for (unsigned mode = 0; mode < 4; ++mode) {
    reset(dut);
    model.reset();
    SetWindow request{false, {{0, 512, true, true, true}, 7}};
    for (unsigned i = 0; i < 6; ++i) {
      peers = {};
      peers[0].ready = true;
      if (i >= 3 || (i == mode && mode < 3)) {
        peers[0].valid = true;
        peers[0].response = {Decision::installed, uint8_t(i < 3 ? 6 : 7)};
      }
      if (mode == 3 && i == 2) {
        peers[1].valid = true;
      }
      if (mode == 3 && i > 3) {
        peers[0].valid = false;
      }
      command = {};
      command.accept = true;
      if (i == 0) {
        command.proposal = request;
      }
      auto out = cycle(dut, model, command, peers);
      REQUIRE(bool(out.response) == (mode == 3 && i == 3));
    }
    REQUIRE(model.fault());
    REQUIRE(model.ready() == (mode == 3));
    REQUIRE(model.grant(0).enable == (mode == 3));
  }
  dut.final();
}

void filter() {
  VWindow dut;
  Window model;
  reset(dut);
  Random random(213);
  WindowInput input;
  GuardPeer peer;
  std::array<unsigned, 8> statuses{};
  for (unsigned i = 0; i < 35000; ++i) {
    ++check::cycle;
    if (!input.proposal && random.next() % 17 == 0) {
      input.proposal = candidate(random);
    }
    if (!input.access && random.next() % 4 != 0) {
      auto kind = static_cast<Kind>(random.next() % 4);
      uint64_t strobe = (kind == Kind::write || random.next() % 5 == 0) ? random.next() : 0;
      input.access = Access{kind, random.next() % 20, random.next() % 256,
                            random.bytes<Beat>(), strobe};
    }
    input.guard_ready = random.next() % 3 == 0;
    input.result = peer.reply(random);
    input.accept_delivery = random.next() % 3 == 0;
    input.accept_receipt = random.next() % 2 == 0;
    proposal(dut, input.proposal, input.accept_receipt);
    result(dut, input.guard_ready, input.result);
    dut.client_rsp_ready = input.accept_delivery;
    dut.client_req_valid = input.access.has_value();
    if (auto& access = input.access) {
      dut.client_req_op = static_cast<unsigned>(access->kind);
      dut.client_req_tag = access->tag;
      dut.client_req_beat = access->address;
      dut.client_req_strobe = access->strobe;
      check::write(dut.client_req_data, access->data);
    }
    dut.eval();
    receipt(dut, model.idle(), model.receipt());
    REQUIRE(bool(dut.client_req_ready) == (model.idle() && !input.proposal));
    REQUIRE(bool(dut.protocol_fault) == model.fault());
    request(dut, model.request());
    auto reply = model.delivery();
    REQUIRE(bool(dut.client_rsp_valid) == reply.has_value());
    if (reply) {
      auto& value = reply->result;
      REQUIRE(dut.client_rsp_status == static_cast<unsigned>(reply->status));
      REQUIRE(dut.client_rsp_op == static_cast<unsigned>(value.kind));
      REQUIRE(dut.client_rsp_tag == value.tag);
      REQUIRE(bool(dut.client_rsp_corrected) == value.corrected);
      REQUIRE(bool(dut.client_rsp_error) == value.error);
      REQUIRE(check::read<Beat>(dut.client_rsp_data) == value.data);
      if (input.accept_delivery) {
        ++statuses.at(static_cast<size_t>(reply->status));
      }
    }
    bool cfg = model.idle() && input.proposal;
    bool transfer = model.idle() && !input.proposal;
    peer.accept(random, model.request(), input.guard_ready);
    model.advance(input);
    if (cfg) {
      input.proposal.reset();
    }
    if (transfer) {
      input.access.reset();
    }
    edge(dut);
  }
  REQUIRE(peer.accepted > 512);
  REQUIRE(model.fault());
  for (auto count : statuses) {
    REQUIRE(count > 10);
  }
  model.reset();
  REQUIRE(!model.fault() && !model.grant().enable && model.idle());
  dut.final();
}

} // namespace

void protocol() {
  configure();
  filter();
}

} // namespace compare
