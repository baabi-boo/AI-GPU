// SPDX-License-Identifier: Apache-2.0
#include "wires.h"
#include "VCoh.h"

namespace wires {

namespace {

class Match {
public:
  Match()
      : tx_(Geometry(3, 2), 4) {
    check::reset(dut_);
  }

  void cycle(const Messages& messages, Placement placement, const Available& space,
             const Links& links, Ready ready) {
    dut_.die_id = placement.die;
    dut_.dual_die_en = placement.dual_die;
    drive(dut_.tx_req_in, pack(messages.request));
    drive(dut_.tx_snp_in, pack(messages.snoop));
    drive(dut_.tx_rsp_in, pack(messages.response));
    dut_.tx_req_flit_ready = space[0];
    dut_.tx_snp_flit_ready = space[1];
    dut_.tx_rsp_flit_ready = space[2];
    dut_.tx_dat_flit_ready = space[3];
    drive(dut_.rx_req_flit_in, pack(links[0]));
    drive(dut_.rx_snp_flit_in, pack(links[1]));
    drive(dut_.rx_rsp_flit_in, pack(links[2]));
    drive(dut_.rx_dat_flit_in, pack(links[3]));
    dut_.rx_req_out_ready = ready.request;
    dut_.rx_snp_out_ready = ready.snoop;
    dut_.rx_rsp_out_ready = ready.response;
    dut_.eval();
    REQUIRE(dut_.tx_pkt_cnt_out == tx_.active_cycles());
    REQUIRE(dut_.rx_pkt_cnt_out == rx_.active_cycles());
    REQUIRE(dut_.proto_err_out == rx_.fault());

    sent = tx_.advance(messages, space, placement);
    REQUIRE(dut_.tx_req_ready == sent.acceptance.request);
    REQUIRE(dut_.tx_snp_ready == sent.acceptance.snoop);
    REQUIRE(dut_.tx_rsp_ready == sent.acceptance.response);
    compare(dut_.tx_req_flit_out, pack(sent.links[0]));
    compare(dut_.tx_snp_flit_out, pack(sent.links[1]));
    compare(dut_.tx_rsp_flit_out, pack(sent.links[2]));
    compare(dut_.tx_dat_flit_out, pack(sent.links[3]));

    arrived = rx_.advance(links, ready);
    REQUIRE(dut_.rx_req_flit_ready == arrived.accepted[0]);
    REQUIRE(dut_.rx_snp_flit_ready == arrived.accepted[1]);
    REQUIRE(dut_.rx_rsp_flit_ready == arrived.accepted[2]);
    REQUIRE(dut_.rx_dat_flit_ready == arrived.accepted[3]);
    compare(dut_.rx_req_out, pack(arrived.messages.request));
    compare(dut_.rx_snp_out, pack(arrived.messages.snoop));
    compare(dut_.rx_rsp_out, pack(arrived.messages.response));
    check::edge(dut_);
    ++check::cycle;
  }

  Encapsulation sent;
  Decapsulation arrived;

private:
  VCoh dut_;
  Packetizer tx_;
  Assembly rx_;
};

void overlap(Match& pair) {
  Messages packet;
  packet.response.emplace().op = Reply::modified;
  Available all{true, true, true, true};
  pair.cycle(packet, {}, all, {}, {});
  REQUIRE(pair.sent.acceptance.response && pair.sent.links[3]);
  packet.response->op = Reply::ack;
  packet.response->id = 4;
  pair.cycle(packet, {}, all, {}, {});
  REQUIRE(!pair.sent.acceptance.response);
  REQUIRE(pair.sent.links[3] && pair.sent.links[3]->header.form == Form::tail);
  auto duplicate = pair.sent.links[2];
  REQUIRE(duplicate && duplicate->header.id == 4);
  pair.cycle(packet, {}, all, {}, {});
  REQUIRE(pair.sent.acceptance.response);
  REQUIRE(pack(duplicate).words() == pack(pair.sent.links[2]).words());
}

} // namespace

void bridge() {
  Match pair;
  check::Random rng(0x9d33);
  check::cycle = 0;
  overlap(pair);
  Messages messages;
  Links links;
  for (size_t i = 0; i < 10000; ++i) {
    offer(messages, rng);
    Available space;
    for (size_t c = 0; c < links.size(); ++c) {
      space[c] = coin(rng);
      if (!links[c] && coin(rng)) {
        links[c] = flit(rng);
      }
    }
    Placement placement{coin(rng), coin(rng)};
    pair.cycle(messages, placement, space, links, ready(rng));
    consume(messages, pair.sent.acceptance);
    for (size_t c = 0; c < links.size(); ++c) {
      if (pair.arrived.accepted[c]) {
        links[c].reset();
      }
    }
  }
  std::cout << "Coherence bridge matched " << check::cycle << " edges\n";
}

} // namespace wires
