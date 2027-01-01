// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "axi/program.h"
#include "guard/pair.h"

namespace compare {

using namespace vortex::b2::axi;
using pair::bit;
using pair::edge;
using pair::reset;
using check::Random;

template <class Top>
void proposal(Top& dut, const std::optional<Proposal>& request, bool accept) {
  dut.cfg_valid = request.has_value();
  dut.cfg_rsp_ready = accept;
  if (request) {
    dut.cfg_enable = request->grant.enable;
    dut.cfg_allow_read = request->grant.read;
    dut.cfg_allow_write = request->grant.write;
    dut.cfg_window_base = request->grant.begin;
    dut.cfg_window_end = request->grant.end;
    dut.cfg_tag = request->tag;
  }
}

template <class Top>
void receipt(const Top& dut, bool ready, const std::optional<Receipt>& response) {
  REQUIRE(bool(dut.cfg_ready) == ready);
  REQUIRE(bool(dut.cfg_rsp_valid) == response.has_value());
  REQUIRE(dut.cfg_rsp_tag == (response ? response->tag : 0));
  REQUIRE(dut.cfg_rsp_status == (response ? static_cast<unsigned>(response->status) : 0));
}

template <class Top>
void management(Top& dut, const Management& input) {
  dut.cfg_target = input.proposal && input.proposal->target;
  proposal(dut, input.proposal ? std::optional<Proposal>{input.proposal->proposal} : std::nullopt,
           input.accept);
}

template <class Top>
void control(const Top& dut, const Control& out) {
  receipt(dut, out.ready, out.response ? std::optional<Receipt>{out.response->receipt} : std::nullopt);
  REQUIRE(bool(dut.cfg_busy) == !out.ready);
  REQUIRE(bool(dut.cfg_rsp_target) == (out.response && out.response->target));
  for (unsigned p = 0; p < 2; ++p) {
    REQUIRE(bit(dut.grant_active, p) == out.grants[p].enable);
    REQUIRE(bit(dut.grant_read, p) == out.grants[p].read);
    REQUIRE(bit(dut.grant_write, p) == out.grants[p].write);
    REQUIRE(uint32_t(dut.grant_window_base >> (32 * p)) == out.grants[p].begin);
    REQUIRE(uint32_t(dut.grant_window_end >> (32 * p)) == out.grants[p].end);
  }
}

template <class Top>
void result(Top& dut, bool ready, const std::optional<Result>& response) {
  dut.guard_req_ready = ready;
  dut.guard_rsp_valid = response.has_value();
  if (response) {
    dut.guard_rsp_tag = response->tag;
    dut.guard_rsp_op = static_cast<unsigned>(response->kind);
    dut.guard_rsp_corrected = response->corrected;
    dut.guard_rsp_error = response->error;
    check::write(dut.guard_rsp_data, response->data);
  }
}

template <class Top>
void request(const Top& dut, const std::optional<Access>& access) {
  REQUIRE(dut.guard_rsp_ready);
  REQUIRE(bool(dut.guard_req_valid) == access.has_value());
  REQUIRE(dut.guard_req_op == (access ? static_cast<unsigned>(access->kind) : 0));
  REQUIRE(dut.guard_req_beat == (access ? access->address : 0));
  REQUIRE(dut.guard_req_tag == (access ? access->tag : 0));
  REQUIRE(dut.guard_req_strobe == (access ? access->strobe : 0));
  REQUIRE(check::read<Beat>(dut.guard_req_data) == (access ? access->data : Beat{}));
}

inline Proposal candidate(Random& random) {
  Grant grant{0, 1024, true, true, true};
  switch (random.next() % 12) {
  case 0:
    grant.enable = false;
    break;
  case 1:
    grant.end = 1;
    break;
  case 2:
    grant.begin = grant.end;
    break;
  case 3:
    grant.end = aperture + 64;
    break;
  case 4:
    grant.read = false;
    grant.write = false;
    break;
  case 5:
    grant.begin = 128;
    grant.read = false;
    break;
  case 6:
    grant.end = aperture;
    grant.write = false;
    break;
  case 7:
    grant.begin = 4096;
    grant.end = 8192;
    break;
  default:
    break;
  }
  return {grant, static_cast<uint8_t>(random.next() % 5)};
}

/// A held request acquires a debt on the guard acceptance edge.
/// Independent bad echoes may arrive without paying that debt.
class GuardPeer {
public:
  std::optional<Result> reply(Random& random) {
    if (owed_ && (random.next() % 3 == 0)) {
      auto result = owed_;
      owed_.reset();
      return result;
    }
    if (random.next() % 29 == 0) {
      return Result{Kind::scrub, random.next() % 256, random.bytes<Beat>()};
    }
    return {};
  }

  void accept(Random& random, const std::optional<Access>& offer, bool ready) {
    if (!offer || !ready) {
      return;
    }
    REQUIRE(!owed_);
    owed_ = Result{offer->kind, offer->tag, {}, false, random.next() % 6 == 0};
    owed_->corrected = (random.next() % 3 == 0);
    if ((!owed_->error && offer->kind == Kind::read) || random.next() % 13 == 0) {
      owed_->data = random.bytes<Beat>();
    }
    ++accepted;
  }

  size_t accepted = 0;

private:
  std::optional<Result> owed_;
};

void protocol();
void system();

} // namespace compare
