// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/axi.h"

namespace vortex::b2::axi {

enum class Writes {
  full,
  guarded
};

/// Five independent AXI streams share one registered memory offer.
/// Each direction owns one complete burst until its terminal receipt.
class Bridge {
public:
  explicit Bridge(Writes policy)
      : policy_(policy) {}

  void reset();
  Return signals() const;

  const std::optional<Access>& request() const {
    return request_;
  }

  bool fault() const {
    return fault_;
  }

  bool busy() const;

  /// Each supplied result is consumed, including unowned replies.
  /// A sink may return the matching result on the admission edge.
  void advance(const Offer& offer, bool ready, const std::optional<Result>& reply);

private:
  enum class Phase {
    idle,
    payload,
    issue,
    wait,
    respond
  };

  struct Burst {
    Phase phase = Phase::idle;
    uint64_t address = 0;
    uint8_t id = 0;
    uint8_t remaining = 0;
    Response status = Response::okay;
    Beat data{};
    uint64_t strobe = 0;

    void start(const Header& header, Phase next);
    bool next(Phase next);
  };

  void payload(const Payload& beat);
  void issue(bool accepted);
  void complete(const Result& reply, bool write_due, bool read_due);

  Writes policy_;
  bool fault_ = false;
  bool prefer_write_ = false;
  Burst write_{};
  Burst read_{};
  Response read_status_ = Response::okay;
  std::optional<Access> request_;
};

} // namespace vortex::b2::axi
