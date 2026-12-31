// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "device.h"
#include "b2/records.h"

namespace vortex::b2::hbm {

/// Common stack description shared by the full-beat and guarded
/// workload readers. Return only the boundary-specific records.
class Commands {
public:
  explicit Commands(std::istream& input)
      : fields(input) {}

  std::string_view next();
  uint64_t address();

  const Layout& layout() const {
    return layout_;
  }

  const StackConfig& config() const {
    return config_;
  }

  uint64_t deadline() const {
    return deadline_.value_or(1000000);
  }

  Records fields;

private:
  void geometry();
  void timing();
  void inject();

  Layout layout_;
  StackConfig config_;
  size_t count_ = 0;
  bool service_ = false;
  std::optional<uint64_t> deadline_;
};

/// Standalone executables own one isolated platform for a whole run,
/// including teardown if an observer or host check throws.
class Session {
public:
  Session();
  ~Session();
  Session(const Session&) = delete;
  Session& operator=(const Session&) = delete;
};

} // namespace vortex::b2::hbm
