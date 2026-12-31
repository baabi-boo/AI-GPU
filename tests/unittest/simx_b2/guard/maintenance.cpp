// SPDX-License-Identifier: Apache-2.0
#include "pair.h"
#include "guard/patrol.h"

#include <VPatrol.h>
#include <VScrub.h>

namespace pair {
namespace {

class Echoes {
public:
  std::optional<Result> offer(check::Random& random) {
    if (!held_) {
      if (random.next() % 47 == 0) {
        Result bad{Kind::read};
        if (pending_) {
          bad = *pending_;
          bad.data.back() = 1;
        }
        held_ = bad;
      } else if (pending_ && random.next() % 3 == 0) {
        held_ = pending_;
        pending_.reset();
      }
    }
    return held_;
  }

  void advance(const std::optional<Access>& request, bool ready, bool accepted, check::Random& random) {
    if (ready) {
      held_.reset();
    }
    if (request && accepted) {
      REQUIRE(!pending_);
      bool error = random.next() % 13 == 0;
      pending_ = Result{Kind::scrub, request->tag, {}, !error && bool(random.next() & 1), error};
    }
  }

private:
  std::optional<Result> pending_;
  std::optional<Result> held_;
};

template <class Top, class Inputs>
void connect(Top& dut, const Inputs& in) {
  dut.guard_req_ready = in.admitted;
  dut.guard_rsp_valid = in.result.has_value();
  Result response = in.result.value_or(Result{});
  dut.guard_rsp_op = static_cast<unsigned>(response.kind);
  dut.guard_rsp_tag = response.tag;
  dut.guard_rsp_corrected = response.corrected;
  dut.guard_rsp_error = response.error;
  check::write(dut.guard_rsp_data, response.data);
  dut.rsp_ready = in.ready;
  dut.eval();
}

template <class Top>
void compare(const Top& dut, const std::optional<Access>& request) {
  REQUIRE(bool(dut.guard_req_valid) == request.has_value());
  if (request) {
    REQUIRE(dut.guard_req_beat == request->address);
    REQUIRE(dut.guard_req_tag == request->tag);
    REQUIRE(dut.guard_req_op == static_cast<unsigned>(request->kind));
    REQUIRE(dut.guard_req_strobe == request->strobe);
    REQUIRE(check::read<Beat>(dut.guard_req_data) == request->data);
  }
}

void scrub() {
  VScrub dut;
  reset(dut);
  ScrubPort model(Ownership(Layout{}, {}));
  check::Random random(7979);
  Echoes replies;
  std::array<uint32_t, 6> counts{};
  Permit next{};
  for (unsigned edge_index = 0; edge_index < 18000; ++edge_index) {
    ++check::cycle;
    ScrubInput input;
    if (random.next() % 3 == 0) {
      input.permit = Permit{random.next() % 5 != 0, static_cast<uint8_t>(random.next()),
                            random.next() % 512};
    }
    if (random.next() % 4 != 0) {
      ScrubCommand command{static_cast<uint8_t>(random.next()), next.ticket, next.beat * 64};
      switch (random.next() % 7) {
      case 0:
        ++command.address;
        break;
      case 1:
        ++command.ticket;
        break;
      case 2:
        command.address = 0x80000000;
        break;
      default:
        break;
      }
      input.command = command;
    }
    input.ready = random.next() % 3 != 0;
    input.admitted = bool(random.next() & 1);
    input.result = replies.offer(random);
    auto permit = input.permit.value_or(Permit{});
    auto command = input.command.value_or(ScrubCommand{});
    dut.permit_valid = input.permit.has_value();
    dut.permit_enable = permit.enable;
    dut.permit_ticket = permit.ticket;
    dut.permit_beat = permit.beat;
    dut.cmd_valid = input.command.has_value();
    dut.cmd_addr = command.address;
    dut.cmd_tag = command.tag;
    dut.cmd_ticket = command.ticket;
    connect(dut, input);

    auto out = model.outputs(input);
    REQUIRE(out.permit_ready == bool(dut.permit_ready));
    REQUIRE(out.command_ready == bool(dut.cmd_ready));
    REQUIRE(out.result_ready == bool(dut.guard_rsp_ready));
    REQUIRE(out.receipt.has_value() == bool(dut.rsp_valid));
    REQUIRE(model.fault() == bool(dut.protocol_fault));
    compare(dut, out.request);
    if (out.receipt) {
      auto& receipt = *out.receipt;
      REQUIRE(dut.rsp_status == static_cast<unsigned>(receipt.status));
      REQUIRE(dut.rsp_tag == receipt.command.tag);
      REQUIRE(dut.rsp_ticket == receipt.command.ticket);
      REQUIRE(dut.rsp_addr == receipt.command.address);
      counts.at(dut.rsp_status) += input.ready;
    }
    if (out.permit_ready && input.permit) {
      next = *input.permit;
    }
    replies.advance(out.request, out.result_ready, input.admitted, random);
    model.advance(input);
    edge(dut);
  }
  for (auto count : counts) {
    REQUIRE(count);
  }
  REQUIRE(model.stats().grants && model.stats().revocations && model.stats().attempts);
  REQUIRE(model.stats().unowned && model.stats().request_stalls && model.stats().response_stalls);
  dut.final();
}

void patrol() {
  VPatrol dut;
  reset(dut);
  Patrol model(Ownership(Layout{}, {}));
  check::Random random(183083);
  Echoes replies;
  std::array<uint32_t, 7> counts{};
  Sweep current{};
  for (unsigned edge_index = 0; edge_index < 42000; ++edge_index) {
    ++check::cycle;
    PatrolInput in;
    if (random.next() % 2) {
      uint32_t start = (random.next() % 256) * 64;
      Sweep sweep{static_cast<uint8_t>(random.next()), start, start + (1 + random.next() % 6) * 64,
                  1 + random.next() % 8, 1 + random.next() % 130,
                  static_cast<uint16_t>(random.next() % 9)};
      in.sweep = sweep;
    }
    if (random.next() % 13 == 0) {
      auto tag = static_cast<uint8_t>(current.tag + (random.next() % 3 == 0));
      in.control = Control{tag, static_cast<Action>(random.next() % 4)};
    }
    in.ready = random.next() % 3 == 0;
    in.foreground = random.next() % 5 == 0;
    in.admitted = random.next() % 4 != 0;
    in.result = replies.offer(random);
    Sweep run = in.sweep.value_or(Sweep{});
    auto control = in.control.value_or(Control{});
    dut.run_valid = in.sweep.has_value();
    dut.run_tag = run.tag;
    dut.run_start_addr = run.begin;
    dut.run_end_addr = run.end;
    dut.run_max_attempts = run.attempts;
    dut.run_max_cycles = run.cycles;
    dut.run_gap_cycles = run.gap;
    dut.foreground_busy = in.foreground;
    dut.ctrl_valid = in.control.has_value();
    dut.ctrl_op = static_cast<unsigned>(control.action);
    dut.ctrl_tag = control.tag;
    connect(dut, in);

    REQUIRE(bool(dut.run_ready) == !model.busy());
    REQUIRE(bool(dut.busy) == model.busy());
    REQUIRE(bool(dut.paused) == model.paused());
    REQUIRE(bool(dut.ctrl_ready) == model.control_ready());
    REQUIRE(bool(dut.control_fault) == bool(model.stats().bad_controls));
    REQUIRE(bool(dut.protocol_fault) == model.fault());
    REQUIRE(dut.guard_rsp_ready);
    auto request = model.port().request();
    compare(dut, request);
    auto result = model.result();
    REQUIRE(bool(dut.rsp_valid) == bool(result));
    if (result) {
      REQUIRE(dut.rsp_tag == result->tag);
      REQUIRE(dut.rsp_next_addr == result->next);
      REQUIRE(dut.rsp_status == static_cast<unsigned>(result->status));
      REQUIRE(dut.rsp_attempted == result->attempted);
      REQUIRE(dut.rsp_clean == result->clean);
      REQUIRE(dut.rsp_repaired == result->repaired);
      REQUIRE(dut.rsp_elapsed_cycles == result->elapsed);
      REQUIRE(bool(dut.rsp_failed_valid) == result->failure.has_value());
      REQUIRE(dut.rsp_failed_addr == (result->failure ? result->next : 0));
      REQUIRE(dut.rsp_port_status == static_cast<unsigned>(result->failure.value_or(ScrubStatus::clean)));
      counts.at(dut.rsp_status) += in.ready;
    }
    if (in.sweep && dut.run_ready) {
      current = *in.sweep;
    }
    replies.advance(request, true, in.admitted, random);
    model.advance(in);
    edge(dut);
  }
  for (auto count : counts) {
    REQUIRE(count > 0);
  }
  const auto& stats = model.stats();
  REQUIRE(stats.paused_cycles && stats.yielded_cycles && stats.gap_cycles && stats.summary_stalls);
  REQUIRE(model.port().stats().revocations > 0);
  std::cout << "Patrol " << stats.runs << " runs, " << stats.paused_cycles << " paused cycles, "
            << model.port().stats().revocations << " permits revoked\n";
  dut.final();
}

} // namespace

void maintenance() {
  scrub();
  patrol();
}

} // namespace pair
