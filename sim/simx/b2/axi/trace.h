// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "device.h"

namespace vortex::b2::axi {

const char* decision_name(Decision status);
const char* response_name(Response status);

/// Chronological five-channel offers, management decisions and
/// private window results for matching an external bus capture.
class Trace {
public:
  explicit Trace(std::ostream& output);
  void operator()(const Sample& sample);

private:
  std::ostream& output_;
  std::optional<uint64_t> previous_;
};

} // namespace vortex::b2::axi
