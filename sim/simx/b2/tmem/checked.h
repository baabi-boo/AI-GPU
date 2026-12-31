// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "bank.h"
#include "timed.h"

namespace vortex::b2::tmem {

enum class Access {
  Load,
  Store,
  Scrub,
};

struct Command {
  Access access = Access::Load;
  uint64_t tag = 0;
  uint16_t address = 0;
  uint64_t data = 0;
  uint8_t enable = 0xff;
  Injection injection{};

  void validate() const;
};

/// Status describes the old word, when consulted. A full replacement
/// needs no prior read. Only a successful load returns a data payload.
struct Completion {
  uint64_t tag = 0;
  Access access = Access::Load;
  uint64_t data = 0;
  bool written = false;
  bool injected = false;
  Integrity status = Integrity::Clean;
  uint8_t syndrome = 0;

  bool failed() const {
    return status == Integrity::Uncorrectable;
  }
};

struct CheckedEdge {
  bool accepted = false;
  BankRequest request;
};

/// Serialized access policy for a private bank. Preflight partial writes
/// through the regular read port before allowing the bank to merge bytes.
class CheckedBank {
public:
  enum class Phase {
    Idle,
    Load,
    Probe,
    Merge,
    Scrub,
    Repair,
  };

  Phase phase() const {
    return phase_;
  }

  const Bank& bank() const {
    return bank_;
  }

  bool valid() const {
    return valid_;
  }

  const Completion& result() const {
    return result_;
  }

  bool busy() const {
    return phase_ != Phase::Idle || valid_;
  }

  bool ready(bool accept_result) const {
    return phase_ == Phase::Idle && (!valid_ || accept_result);
  }

  /// Issue a command, retire a prior response, or progress a multicycle
  /// transfer. The returned request can also drive a second bank for replay.
  CheckedEdge advance(const Command* input, bool accept_result);
  void reset();

private:
  Bank bank_;
  Phase phase_ = Phase::Idle;
  Write deferred_;
  bool valid_ = false;
  Completion result_;

  void begin(const Command& input, BankRequest& request);
  void progress(const BankView& state, BankRequest& request);
  void record(const Decoded& read);
  void finish(bool written);
};

class CheckedStream : public SimObject<CheckedStream> {
public:
  CheckedStream(const SimContext& context, const std::string& name, uint32_t depth);

  SimChannel<Command> requests;
  SimChannel<Completion> results;

  const CheckedBank& view() const {
    return engine_;
  }

protected:
  void on_reset();
  void on_tick();
  friend class vortex::SimObject<CheckedStream>;

private:
  CheckedBank engine_;
};

} // namespace vortex::b2::tmem
