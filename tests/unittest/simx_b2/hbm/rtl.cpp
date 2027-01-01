// SPDX-License-Identifier: Apache-2.0
#include "check.h"
#include "hbm/experiment.h"
#include "b2/secded.h"

#include <VController.h>
#include <algorithm>

namespace {

using namespace vortex::b2::hbm;

struct GeometryPair {
  Geometry geometry{};
  Timing timing{};

  GeometryPair() {
  #ifdef SHORT_TIMING
    geometry.channels = 1;
    geometry.banks = 4;
    geometry.groups = 2;
    geometry.slots = 3;
    geometry.generation_bits = 2;
    timing.refresh_period = 91;
    timing.age_limit = 5;
    timing.activate_to_column = 2;
    timing.row_active = 5;
    timing.precharge = 3;
    timing.four_activates = 13;
    timing.activate_short = 1;
    timing.activate_long = 3;
    timing.column_short = 1;
    timing.column_long = 2;
    timing.refresh_recovery = 9;
  #endif
  }
};

bool bit(uint32_t value, uint32_t index) {
  return (value >> index) & 1;
}

class Pair {
public:
  Pair()
      : model_(Layout(profile_.geometry), profile_.timing)
      , count_(profile_.geometry.channels)
      , queues_(count_)
      , feedback_(count_) {
    dut_.clk = 0;
    dut_.reset = 1;
    dut_.eval();
    reset();
  }

  ~Pair() {
    dut_.final();
  }

  void reset() {
    dut_.reset = 1;
    dut_.req_valid = 0;
    dut_.rsp_ready = 0;
    dut_.phy_cmd_ready = 0;
    dut_.phy_cpl_valid = 0;
    clock();
    model_.reset();
    for (auto& q : queues_) {
      q.clear();
    }
    held_ = false;
    dut_.reset = 0;
  }

  void run(uint32_t duration, bool block_commands = false, bool invalid = false) {
    for (uint32_t i = 0; i < duration; ++i) {
      ++check::cycle;
      if (!held_) {
        request_ = {random_.next() % 4096, random_.next() % 17, bool(random_.next() & 1),
                    random_.bytes<Beat>()};
      }
      bool valid = held_ || (random_.next() % 5 != 0);
      bool drain = random_.next() % 3 != 0;
      drive(request_, valid, drain);
      for (uint32_t c = 0; c < count_; ++c) {
        feed(c, block_commands, invalid && !c && !i);
      }
      dut_.eval();
      compare(model_, request_);
      held_ = valid && !dut_.req_ready;
      REQUIRE(model_.advance(valid ? &request_ : nullptr, drain, feedback_) == (valid && !held_));
      clock();
    }
  }

  void run_stack() {
    reset();
    auto& platform = vortex::SimPlatform::instance();
    REQUIRE(platform.initialize());
    StackConfig config;
    config.geometry = profile_.geometry;
    config.timing = profile_.timing;
    config.service.pending = 2;
    config.service.read = 18;
    config.service.write = 5;
    config.depth = 1;
    config.faults = {{0, Injection::read_upset, 0, Codeword{1}},
                     {3, Injection::cell_upset, 0, Codeword{3}},
                     {7, Injection::read_error}};
    Stack stack("differential", config);
    platform.reset();

    Traffic traffic;
    traffic.pauses = {{0, 130}, {200, 214}, {650, 732}};
    constexpr uint32_t size = 80;
    for (uint32_t i = 0; i < size; ++i) {
      traffic.submissions.push_back({{i, i % 13, true, random_.bytes<Beat>()}});
    }
    for (uint32_t i = 0; i < size; ++i) {
      traffic.submissions.push_back({{i, i % 7}, 0, i == 0});
    }

    const auto& view = stack.controller().view();
    auto report = simulate(stack, traffic, [&](const Sample& sample) {
      ++check::cycle;
      Request request = sample.request.value_or(Request{});
      drive(request, sample.request.has_value(), sample.response_ready);
      for (uint32_t c = 0; c < count_; ++c) {
        apply(c, sample.channels.at(c).input);
      }
      dut_.eval();
      compare(view, request);
      clock();
    });
    REQUIRE(platform.idle() && !stack.pending_data());
    REQUIRE(report.corrected == 1 && report.failed == 2);
    REQUIRE(report.ingress_stalls && report.sink_stalls && report.fence_stalls);
    REQUIRE(report.elapsed == view.stats().cycles);
    for (size_t i = 0; i < size; ++i) {
      const auto& returned = report.transfers.at(i + size).response;
      REQUIRE(returned.error == (i == 3 || i == 7));
      REQUIRE(returned.corrected == (i == 0));
      if (!returned.error) {
        REQUIRE(returned.data == traffic.submissions.at(i).request.data);
      }
    }
    std::cout << "Compared " << report.elapsed << " bounded stack edges\n";
    platform.finalize();
  }

  const Controller& model() const {
    return model_;
  }

private:
  void drive(const Request& request, bool valid, bool drain) {
    dut_.req_addr = request.address;
    dut_.req_tag = request.tag;
    dut_.req_write = request.write;
    dut_.req_valid = valid;
    check::write(dut_.req_wdata, request.data);
    dut_.rsp_ready = drain;
    dut_.phy_cmd_ready = 0;
    dut_.phy_cpl_valid = 0;
    dut_.phy_cpl_error = 0;
  }

  void clock() {
    dut_.clk = 1;
    dut_.eval();
    dut_.clk = 0;
    dut_.eval();
  }

  Completion answer(const Command& command) {
    auto payload = encode(random_.bytes<Beat>());
    unsigned flips = random_.next() % 4;
    auto lane = random_.next() % 8;
    for (unsigned i = 0; i < flips; ++i) {
      auto index = random_.next() % 72;
      payload[lane * 9 + index / 8] ^= uint8_t(1u << (index % 8));
    }
    return {command.token, random_.next() % 13 == 0, payload};
  }

  void feed(uint32_t channel, bool blocked, bool invalid) {
    auto& in = feedback_[channel];
    in.ready = !blocked && (random_.next() % 5 != 0);
    in.completion.reset();
    auto& queue = queues_[channel];
    auto command = model_.command(channel);
    if (in.ready && command && transfers_data(command->op)) {
      queue.push_back(answer(*command));
    }
    if (invalid) {
      in.completion = Completion{profile_.geometry.slots == 3 ? 3u : 1u};
    } else if (!queue.empty() && random_.next() % 3 == 0) {
      auto selected = random_.next() % queue.size();
      in.completion = queue[selected];
      queue.erase(queue.begin() + selected);
    }
    apply(channel, in);
  }

  void apply(uint32_t channel, const Feedback& in) {
    unsigned mask = 1u << channel;
    if (in.ready) {
      dut_.phy_cmd_ready |= mask;
    }
    if (in.completion) {
      dut_.phy_cpl_valid |= mask;
      if (in.completion->error) {
        dut_.phy_cpl_error |= mask;
      }
      dut_.phy_cpl_token[channel] = in.completion->token;
      check::write(dut_.phy_cpl_rcode[channel], in.completion->payload);
    }
  }

  void compare(const Controller& model, const Request& request) const {
    REQUIRE(bool(dut_.req_ready) == (model.admission(request) == Admission::ready));
    const auto& response = model.response();
    REQUIRE(bool(dut_.rsp_valid) == response.has_value());
    if (response) {
      REQUIRE(response->write == bool(dut_.rsp_write));
      REQUIRE(response->tag == dut_.rsp_tag);
      REQUIRE(response->error == bool(dut_.rsp_error));
      REQUIRE(response->corrected == bool(dut_.rsp_corrected));
      REQUIRE(response->data == check::read<Beat>(dut_.rsp_rdata));
    }
    for (uint32_t c = 0; c < count_; ++c) {
      REQUIRE(model.refresh_overdue(c) == bit(dut_.refresh_overdue, c));
      REQUIRE(model.protocol_fault(c) == bit(dut_.phy_protocol_fault, c));
      REQUIRE(bit(dut_.phy_cpl_ready, c));
      auto cmd = model.command(c);
      REQUIRE(bit(dut_.phy_cmd_valid, c) == cmd.has_value());
      if (cmd) {
        REQUIRE(unsigned(cmd->op) == dut_.phy_cmd_op[c]);
        REQUIRE(cmd->location.bank == dut_.phy_cmd_bank[c]);
        REQUIRE(cmd->location.column == dut_.phy_cmd_col[c]);
        REQUIRE(cmd->location.row == dut_.phy_cmd_row[c]);
        REQUIRE(cmd->token == dut_.phy_cmd_token[c]);
        REQUIRE(cmd->payload == check::read<Codeword>(dut_.phy_cmd_wcode[c]));
      }
    }
  }

  GeometryPair profile_;
  VController dut_;
  Controller model_;
  uint32_t count_;
  std::vector<std::vector<Completion>> queues_;
  std::vector<Feedback> feedback_;
  check::Random random_{0x1987234567};
  Request request_{};
  bool held_ = false;
};

void verify() {
  Pair pair;
  pair.run(40000);
  const auto& model = pair.model();
  const auto& stats = model.port_stats(0);
  const auto& sc = model.command_stats(0);
  REQUIRE(!model.fault(0));
  REQUIRE(stats.accepted > 1000);
  REQUIRE(stats.media_errors && stats.uncorrectable_beats && stats.corrected_beats);
  REQUIRE(stats.coincident_completions && stats.failed_responses);
  REQUIRE(sc.stalled_commands && sc.reorders && sc.refresh_precharges);
  REQUIRE(sc.urgent_selections && sc.head_reservations && sc.waiting_cycles);
  REQUIRE(model.stats().duplicates && model.stats().response_stalls);
  for (uint64_t count : sc.commands) {
    REQUIRE(count != 0);
  }
  std::cout << "Normal traffic: " << stats.accepted << " channel-zero requests, "
            << sc.reorders << " reorders, " << sc.due_refreshes << " refresh ticks\n";
  pair.reset();
  pair.run(1200, true);
  REQUIRE(model.refresh_overdue(0));
  REQUIRE(!model.protocol_fault(0));
  pair.reset();
  pair.run(200, false, true);
  REQUIRE(model.protocol_fault(0));
  REQUIRE(model.port_stats(0).rejected_on_fault != 0);
  if (model.layout().geometry().channels > 1) {
    REQUIRE(!model.fault(1));
    REQUIRE(model.port_stats(1).delivered > 0);
  }
  for (uint32_t n = 1; n < 100; ++n) {
    pair.reset();
    pair.run(n);
  }
  pair.run_stack();
  std::cout << "Compared " << check::cycle << " rising edges\n";
}

} // namespace

int main() {
  return check::run("HBM differential", verify);
}
