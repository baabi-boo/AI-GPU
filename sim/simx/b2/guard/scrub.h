// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/access.h"

namespace vortex::b2::hbm {

struct Permit {
  bool enable;
  uint8_t ticket;
  uint32_t beat;
};

struct ScrubCommand {
  uint8_t tag;
  uint8_t ticket;
  uint32_t address;
};

enum class ScrubStatus : uint8_t {
  clean,
  repaired,
  bad_address,
  bad_permit,
  media_error,
  protocol
};

struct ScrubReceipt {
  ScrubCommand command;
  ScrubStatus status;
};

struct ScrubInput {
  std::optional<Permit> permit;
  std::optional<ScrubCommand> command;
  bool ready = false;
  bool admitted = false;
  std::optional<Result> result;
};

struct ScrubOutput {
  bool permit_ready;
  bool command_ready;
  bool result_ready;
  std::optional<Access> request;
  std::optional<ScrubReceipt> receipt;
};

struct ScrubStats {
  uint64_t grants = 0;
  uint64_t revocations = 0;
  uint64_t attempts = 0;
  uint64_t refused = 0;
  uint64_t unowned = 0;
  uint64_t request_stalls = 0;
  uint64_t response_stalls = 0;
};

/// A trusted controller can install or revoke an unused permit while
/// idle. The only authorized access is a scrub of the nominated beat.
class ScrubPort {
public:
  explicit ScrubPort(const Ownership& ownership);

  void reset();
  ScrubOutput outputs(const ScrubInput& in) const;
  void advance(const ScrubInput& in);

  /// Remains valid until the beat guard accepts this exact request.
  std::optional<Access> request() const;

  bool fault() const {
    return stats_.unowned != 0;
  }

  const ScrubStats& stats() const {
    return stats_;
  }

private:
  enum class State {
    idle,
    offer,
    waiting,
    local
  };

  bool matches(const Result& result) const;
  void accept(const ScrubCommand& command, bool foreign);

  uint32_t beats_;
  uint32_t tag_mask_;
  State state_ = State::idle;
  std::optional<Permit> permit_;
  ScrubCommand command_{};
  ScrubStatus refusal_ = ScrubStatus::bad_permit;
  uint32_t tag_ = 0;
  uint32_t owed_ = 0;
  bool poisoned_ = false;
  ScrubStats stats_{};
};

} // namespace vortex::b2::hbm
