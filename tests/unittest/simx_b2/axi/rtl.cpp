// SPDX-License-Identifier: Apache-2.0
#include "wires.h"

#include <VBridge.h>
#include <VDrain.h>
#include <deque>

namespace compare {

namespace {

template <class Top>
void drive(Top& dut, const Offer& input) {
  dut.s_awvalid = input.write.has_value();
  if (input.write) {
    dut.s_awaddr = input.write->address;
    dut.s_awid = input.write->id;
    dut.s_awlen = input.write->length;
    dut.s_awsize = input.write->size;
    dut.s_awburst = input.write->burst;
    dut.s_awlock = input.write->locked;
  }
  dut.s_arvalid = input.read.has_value();
  if (input.read) {
    dut.s_araddr = input.read->address;
    dut.s_arid = input.read->id;
    dut.s_arlen = input.read->length;
    dut.s_arsize = input.read->size;
    dut.s_arburst = input.read->burst;
    dut.s_arlock = input.read->locked;
  }
  dut.s_wvalid = input.data.has_value();
  if (input.data) {
    dut.s_wlast = input.data->last;
    dut.s_wstrb = input.data->strobe;
    check::write(dut.s_wdata, input.data->data);
  }
  dut.s_bready = input.accept_write;
  dut.s_rready = input.accept_read;
}

template <class Top>
void check_return(const Top& dut, const Return& bus) {
  REQUIRE(bool(dut.s_awready) == bus.write_ready);
  REQUIRE(bool(dut.s_arready) == bus.read_ready);
  REQUIRE(bool(dut.s_wready) == bus.data_ready);
  REQUIRE(bool(dut.s_bvalid) == bus.write.has_value());
  REQUIRE(bool(dut.s_rvalid) == bus.read.has_value());
  if (bus.write) {
    REQUIRE(dut.s_bid == bus.write->id);
    REQUIRE(dut.s_bresp == static_cast<unsigned>(bus.write->status));
  }
  if (bus.read) {
    REQUIRE(dut.s_rid == bus.read->id);
    REQUIRE(dut.s_rresp == static_cast<unsigned>(bus.read->status));
    REQUIRE(bool(dut.s_rlast) == bus.read->last);
    REQUIRE(check::read<Beat>(dut.s_rdata) == bus.read->data);
  }
}

Header address(Random& random) {
  Header header{(random.next() % 16) * width, static_cast<uint8_t>(random.next()),
                static_cast<uint8_t>(random.next() % 5)};
  switch (random.next() % 27) {
  case 0:
    header.locked = true;
    break;
  case 1:
    header.size = random.next() & 7;
    break;
  case 2:
    header.burst = random.next() & 3;
    break;
  case 3:
    header.address += 1;
    break;
  case 4:
    header.address += aperture;
    break;
  case 5:
    header.address = aperture - width;
    break;
  case 6:
    header.address = page - width;
    break;
  case 7:
    header.length = (random.next() % 10 == 0) ? 255 : 64;
    break;
  default:
    break;
  }
  return header;
}

class Producer {
public:
  Offer bus;

  void populate(Random& random) {
    if (!bus.write && random.next() % 4 != 0) {
      bus.write = address(random);
      pending_.push_back(bus.write->beats());
    }
    if (!bus.read && random.next() % 4 != 0) {
      bus.read = address(random);
    }
    if (!bus.data && !pending_.empty() && random.next() % 4 != 0) {
      auto choice = random.next() % 7;
      bool last = pending_.front() == 1;
      last ^= random.next() % 16 == 0;
      uint64_t strobe = choice == 0 ? 0 : choice == 1 ? random.next() : UINT64_MAX;
      bus.data = Payload{random.bytes<Beat>(), strobe, last};
    }
    bus.accept_read = random.next() % 3 == 0;
    bus.accept_write = random.next() % 5 == 0;
  }

  void consume(const Return& out) {
    if (out.write_ready) {
      bus.write.reset();
    }
    if (out.read_ready) {
      bus.read.reset();
    }
    if (bus.data && out.data_ready) {
      REQUIRE(!pending_.empty());
      if (!--pending_.front()) {
        pending_.pop_front();
      }
      bus.data.reset();
    }
    if (out.write && bus.accept_write) {
      ++writes.at(static_cast<size_t>(out.write->status));
    }
    if (out.read && bus.accept_read) {
      ++reads.at(static_cast<size_t>(out.read->status));
    }
  }

  std::array<unsigned, 4> reads{};
  std::array<unsigned, 4> writes{};

private:
  std::deque<uint32_t> pending_;
};

void bridge() {
  VBridge dut;
  Bridge model(Writes::full);
  reset(dut);
  Producer source;
  Random random(333);
  std::vector<Result> scheduled;
  unsigned immediate = 0;
  for (unsigned i = 0; i < 45000; ++i) {
    ++check::cycle;
    source.populate(random);
    drive(dut, source.bus);
    auto memory = model.request();
    bool ready = random.next() % 3 == 0;
    dut.native_req_ready = ready;
    if (memory && ready) {
      auto kind = memory->kind;
      if (i > 1500 && random.next() % 28 == 0) {
        kind = kind == Kind::read ? Kind::write : Kind::read;
      }
      scheduled.push_back({kind, memory->tag, random.bytes<Beat>(), false, random.next() % 9 == 0});
    }
    std::optional<Result> reply;
    if (i == 1500) {
      reply = Result{Kind::read, 244};
    } else if (!scheduled.empty() && random.next() % 2 == 0) {
      auto index = random.next() % scheduled.size();
      reply = scheduled[index];
      scheduled.erase(scheduled.begin() + index);
      immediate += memory && ready && reply->tag == memory->tag;
    }
    dut.native_rsp_valid = reply.has_value();
    if (reply) {
      dut.native_rsp_tag = reply->tag;
      dut.native_rsp_write = reply->kind == Kind::write;
      dut.native_rsp_error = reply->error;
      check::write(dut.native_rsp_rdata, reply->data);
    }
    dut.eval();
    auto out = model.signals();
    check_return(dut, out);
    REQUIRE(bool(dut.native_protocol_fault) == model.fault());
    REQUIRE(model.fault() == (i > 1500));
    REQUIRE(dut.native_rsp_ready);
    REQUIRE(bool(dut.native_req_valid) == memory.has_value());
    if (memory) {
      REQUIRE(bool(dut.native_req_write) == (memory->kind == Kind::write));
      REQUIRE(dut.native_req_tag == memory->tag);
      REQUIRE(dut.native_req_addr == memory->address);
      REQUIRE(check::read<Beat>(dut.native_req_wdata) == memory->data);
    }
    model.advance(source.bus, ready, reply);
    source.consume(out);
    edge(dut);
  }
  REQUIRE(immediate > 100);
  for (unsigned index : {0, 2, 3}) {
    REQUIRE(source.reads[index] > 20);
    REQUIRE(source.writes[index] > 20);
  }
  model.reset();
  REQUIRE(!model.fault() && !model.busy());
  dut.final();
}

void drain() {
  VDrain dut;
  Drain model;
  reset(dut);
  Producer source;
  GuardPeer peer;
  Random random(8801);
  DrainInput input;
  unsigned locked = 0;
  unsigned accepted = 0;
  unsigned sideband = 0;
  for (unsigned i = 0; i < 50000; ++i) {
    ++check::cycle;
    source.populate(random);
    input.host = source.bus;
    if (!input.proposal && random.next() % 37 == 0) {
      input.proposal = candidate(random);
    }
    input.accept_receipt = random.next() % 5 == 0;
    input.guard_ready = random.next() % 3 == 0;
    input.result = peer.reply(random);
    drive(dut, input.host);
    proposal(dut, input.proposal, input.accept_receipt);
    result(dut, input.guard_ready, input.result);
    dut.eval();
    auto out = model.signals(input.proposal.has_value());
    check_return(dut, out.host);
    receipt(dut, out.ready, out.receipt);
    request(dut, out.request);
    REQUIRE(bool(dut.cfg_busy) == !out.ready);
    REQUIRE(bool(dut.window_open) == out.open);
    REQUIRE(bool(dut.axi_write_pending) == out.writing);
    REQUIRE(bool(dut.axi_read_pending) == out.reading);
    REQUIRE(bool(dut.axi_protocol_fault) == out.faults.bridge);
    REQUIRE(bool(dut.window_protocol_fault) == out.faults.window);
    REQUIRE(bool(dut.drain_protocol_fault) == out.faults.drain);
    REQUIRE(bool(dut.window_result_valid) == out.delivery.has_value());
    if (out.delivery) {
      ++sideband;
      auto& reply = out.delivery->result;
      REQUIRE(dut.window_result_tag == reply.tag);
      REQUIRE(dut.window_result_op == static_cast<unsigned>(reply.kind));
      REQUIRE(dut.window_result_status == static_cast<unsigned>(out.delivery->status));
      REQUIRE(bool(dut.window_result_corrected) == reply.corrected);
    }
    peer.accept(random, out.request, input.guard_ready);
    model.advance(input);
    source.consume(out.host);
    if (input.proposal && out.ready) {
      input.proposal.reset();
      ++accepted;
    }
    locked += !out.ready && out.reading && out.writing;
    edge(dut);
  }
  REQUIRE(accepted > 100);
  REQUIRE(sideband > 500);
  REQUIRE(locked > 200);
  REQUIRE(peer.accepted > 256);
  model.reset();
  REQUIRE(model.ready() && !model.busy());
  dut.final();
}

} // namespace

void run() {
  bridge();
  drain();
  protocol();
  system();
  std::cout << check::cycle << " AXI edges compared\n";
}

} // namespace compare

int main() {
  return check::run("AXI RTL differential", compare::run);
}
